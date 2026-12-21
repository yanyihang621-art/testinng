"""mda_audit -- 行数守恒审计 + 检查点。

两件事：

A. 行数守恒账本（Ledger）
   对每个处理阶段强制记录：
       rows_in == rows_out + sum(dropped_by_reason)
   任何不守恒立即被标记为 violation（不会静默通过）。这是本题头号失败模式
   "静默丢数据"的机器化防线：清洗函数只能通过 ledger.drop() 丢行，丢行必须带
   原因和计数；直接改写行列表而不记账会在 check() 时报红。

B. 阶段检查点（Checkpoint）
   每个阶段成功后落一份 JSON 检查点（含阶段产物的关键摘要与哈希）。某阶段抛异常时：
   1) 记录 failed 事件（含异常类型、消息、traceback 尾行与最后成功检查点名）；
   2) 上层以降级模式继续跑后续阶段（已落盘的产物不回滚、不删除）；
   3) 该异常按 `unexpected_error` 以 degrading 级别登记进 anomalies，最终
      status 必须是 partial / blocked，并在报告与 summary 里写明 —— 绝不假装成功。
"""

from __future__ import annotations

import json
import os
import time
import traceback
from typing import Any, Dict, List, Optional


class AuditError(Exception):
    """行数守恒被破坏 / 审计不通过。"""


class RowLedger:
    """逐阶段行数账本。"""

    def __init__(self) -> None:
        self.stages: List[dict] = []
        self._open: Optional[dict] = None
        self.violations: List[dict] = []

    # -- 阶段生命周期 ---------------------------------------------------- #
    def begin(self, stage: str, rows_in: int, note: str = "",
              distribution_before: Optional[dict] = None) -> None:
        if self._open is not None:
            self.end()
        self._open = {
            "stage": stage,
            "note": note,
            "rows_in": int(rows_in),
            "rows_out": None,
            "dropped": [],
            "added": [],
            "distribution_before": distribution_before or {},
            "distribution_after": {},
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }

    def drop(self, reason: str, n: int, examples: Optional[List[Any]] = None,
             columns_affected: Optional[List[str]] = None, rule_id: str = "") -> None:
        if self._open is None:
            raise AuditError(f"未开启阶段就记录丢弃: {reason}")
        if n <= 0:
            return
        self._open["dropped"].append({
            "reason": reason,
            "count": int(n),
            "rule_id": rule_id,
            "columns_affected": columns_affected or [],
            "examples": (examples or [])[:3],
        })

    def add(self, reason: str, n: int, rule_id: str = "") -> None:
        """仅有明确规则的补行（例如按 key 补齐模板行）才允许，默认不用。"""
        if self._open is None:
            raise AuditError(f"未开启阶段就记录新增: {reason}")
        if n <= 0:
            return
        self._open["added"].append({"reason": reason, "count": int(n), "rule_id": rule_id})

    def end(self, rows_out: int, distribution_after: Optional[dict] = None) -> dict:
        if self._open is None:
            raise AuditError("没有开启中的阶段")
        st = self._open
        st["rows_out"] = int(rows_out)
        st["distribution_after"] = distribution_after or {}
        st["dropped_total"] = sum(d["count"] for d in st["dropped"])
        st["added_total"] = sum(d["count"] for d in st["added"])
        st["expected_rows_out"] = st["rows_in"] - st["dropped_total"] + st["added_total"]
        st["conserved"] = st["expected_rows_out"] == st["rows_out"]
        st["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        if not st["conserved"]:
            self.violations.append({
                "stage": st["stage"],
                "rows_in": st["rows_in"],
                "rows_out": st["rows_out"],
                "dropped_total": st["dropped_total"],
                "added_total": st["added_total"],
                "expected_rows_out": st["expected_rows_out"],
                "delta": st["rows_out"] - st["expected_rows_out"],
                "message": (
                    f"阶段 {st['stage']} 行数不守恒：输入 {st['rows_in']}，"
                    f"输出 {st['rows_out']}，显式丢弃 {st['dropped_total']}，"
                    f"差值 {st['rows_out'] - st['expected_rows_out']:+d}（疑似静默丢/加行）"
                ),
            })
        self.stages.append(st)
        self._open = None
        return st

    # -- 审计 ------------------------------------------------------------ #
    @property
    def conserved(self) -> bool:
        return not self.violations

    def check(self) -> None:
        if self._open is not None:
            raise AuditError(f"阶段 {self._open['stage']} 未收尾")
        if self.violations:
            raise AuditError("；".join(v["message"] for v in self.violations))

    def total_dropped(self) -> int:
        return sum(s["dropped_total"] for s in self.stages)

    def to_dict(self) -> dict:
        return {
            "stages": self.stages,
            "violations": self.violations,
            "conserved": self.conserved,
            "total_dropped": self.total_dropped(),
            "invariant": "rows_in == rows_out + dropped_total - added_total（逐阶段）",
        }


class CheckpointManager:
    """阶段检查点 + 失败事件登记（不撤销已落盘产物）。"""

    def __init__(self, ckpt_dir: str):
        self.dir = ckpt_dir
        os.makedirs(self.dir, exist_ok=True)
        self.events: List[dict] = []
        self._n = 0

    def _path(self, name: str) -> str:
        safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in name)
        return os.path.join(self.dir, f"{self._n:02d}_{safe}.json")

    def save(self, stage: str, payload: dict, rows: Optional[int] = None) -> str:
        self._n += 1
        path = self._path(stage)
        body = {
            "stage": stage,
            "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "rows": rows,
            "payload": payload,
        }
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(body, fh, ensure_ascii=False, indent=1, default=str)
        self.events.append({"stage": stage, "status": "ok", "checkpoint": path})
        return path

    def latest(self) -> Optional[dict]:
        files = sorted(f for f in os.listdir(self.dir) if f.endswith(".json"))
        if not files:
            return None
        with open(os.path.join(self.dir, files[-1]), "r", encoding="utf-8") as fh:
            return json.load(fh)

    def fail(self, stage: str, exc: BaseException, note: str = "") -> dict:
        """记录阶段失败，并锚定最后一个成功检查点（不撤销已落盘产物）。

        返回事件（进 result.json.anomalies）。字段 `last_ok_checkpoint` 只表示
        "失败前最后成功落盘的阶段"，`rollback_performed` 恒为 False —— 本包不
        做状态回滚，也不假装回滚过。
        """
        last = self.latest()
        ev = {
            "stage": stage,
            "status": "failed",
            "error_type": type(exc).__name__,
            "message": str(exc)[:500],
            "note": note,
            "last_ok_checkpoint": (last or {}).get("stage"),
            "rollback_performed": False,
            "traceback_tail": traceback.format_exc().strip().splitlines()[-3:],
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        self.events.append(ev)
        return ev

    def summary(self) -> dict:
        return {
            "directory": self.dir,
            "n_checkpoints": sum(1 for e in self.events if e["status"] == "ok"),
            "n_failures": sum(1 for e in self.events if e["status"] == "failed"),
            "events": self.events,
        }


def distribution_snapshot(rows: List[dict], columns: List[str]) -> dict:
    """轻量分布快照（均值/中位数/标准差/min/max/n），用于记录每步对分布的影响。"""
    out: Dict[str, Any] = {}
    for col in columns[:40]:
        vals = [r.get(col) for r in rows]
        nums = [v for v in vals if isinstance(v, (int, float))]
        if not nums:
            out[col] = {"n": len(vals), "non_numeric": len(vals) - len(nums)}
            continue
        srt = sorted(nums)
        n = len(srt)
        mean = sum(srt) / n
        var = sum((x - mean) ** 2 for x in srt) / (n - 1) if n > 1 else 0.0
        med = srt[n // 2] if n % 2 else (srt[n // 2 - 1] + srt[n // 2]) / 2
        out[col] = {
            "n": n,
            "mean": round(mean, 6),
            "median": round(med, 6),
            "sd": round(var ** 0.5, 6),
            "min": round(srt[0], 6),
            "max": round(srt[-1], 6),
        }
    return out

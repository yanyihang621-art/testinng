"""mda_guard -- 异常识别与降级登记。

题面点名要处理的七类情况，每一类在这里都有明确的识别点与处置动作：

  1 空表           读入时 rows==0 / 0 字节 / 只有表头      -> SourceError("empty_table")
  2 列缺失         声明的必需列不在表里                    -> detect_missing_columns
  3 类型不符       非空值无法解析为数字的比例超阈值         -> 读入层 issues + detect_type_issues
  4 除零           方差为 0 / 标准误为 0 / 分母为 0        -> safe_div + 统计层显式拒绝
  5 编码错误       所有候选编码都失败                       -> SourceError("encoding_error")
  6 数据库连接失败 .sqlite 打不开 / SQL 执行失败             -> SourceError("db_connect_failed"/"db_query_failed")
  7 权限不足       读文件无权限 / 写产物目录无权限           -> SourceError("permission_denied") / preflight

原则：**识别到就登记，登记就有处置，处置结果必须写进 result.json 的 anomalies**，
不允许"吞掉异常继续假装成功"。降级后 status 会变成 partial 或 blocked。
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Sequence

SEVERITY = {
    "empty_table": "blocking",
    "missing_column": "degrading",
    "type_mismatch": "degrading",
    "division_by_zero": "degrading",
    "encoding_error": "blocking",
    "db_connect_failed": "blocking",
    "db_query_failed": "degrading",
    "permission_denied": "blocking",
    "unsupported_format": "blocking",
    "parse_error": "blocking",
    "missing_input": "blocking",
    "domain_violation": "informational",
    "impute_impossible": "degrading",
    "outlier_detected": "informational",
    "constant_input": "informational",
    "contract_absent": "informational",
    "row_conservation_violation": "degrading",
    # 任何未预期异常都必须降级（不能以 informational 记完就当成功）
    "unexpected_error": "degrading",
    "chart_failed": "degrading",
    "report_placeholder_unresolved": "degrading",
    "self_check_failed": "degrading",
    # 快照未产出/未核（环境/路径）只记 soft，不把完整分析降成 partial；
    # 只有已复制快照与源哈希不一致才用 input_snapshot_failed 降级。
    "input_snapshot_unavailable": "informational",
    "input_snapshot_failed": "degrading",
    "serialization_error": "blocking",
    "duplicate_column_name": "degrading",
    "preamble_skipped": "informational",
    "encoding_fallback": "informational",
    "derived_group": "informational",
}

HANDLING = {
    "empty_table": "停止该数据源的后续步骤，输出空结果 + 明确说明，不用空表冒充完成",
    "missing_column": "在候选字段里找同义/近名列并记录映射；找不到则该项分析标记 not_applicable",
    "type_mismatch": "超过阈值的列降级为文本列；未超阈值的单元格按缺失处理并计入证据",
    "division_by_zero": "返回 None 并把'不可定义'写进结果，不返回 inf/nan 冒充数值",
    "encoding_error": "按 utf-8-sig→utf-8→gb18030→big5→cp1252→latin-1 顺序回退，全部失败则停止该源",
    "db_connect_failed": "捕获 sqlite3 错误，登记路径与错误原文，跳过该数据源",
    "db_query_failed": "保留失败的 SQL 原文，回退为整表读取（若可行），否则跳过",
    "permission_denied": "登记被拒路径与错误，不重试、不提权；产物目录不可写时降级为只报错",
    "unsupported_format": "登记为 blocking，给出可执行的转换建议（另存 CSV）",
    "parse_error": "登记错误原文与出错位置，跳过该文件",
    "missing_input": "登记缺失路径，其余数据源继续",
    "unexpected_error": "登记异常类型/消息/阶段并把状态降级为 partial（不得假装成功）；不撤销已落盘产物",
    "chart_failed": "记录失败图表与错误原文并降级；其余图表照常交付",
    "self_check_failed": "状态降级为 partial，并把失败项写进 summary、报告第 8 节与 result.json.checks",
    "input_snapshot_unavailable": "登记未产出/未核快照的路径与原因（soft）；在 result.raw_snapshot.verification/uncertainty 明示，不据此单独降 status",
    "input_snapshot_failed": "已复制快照与源哈希不一致：降级为 partial，并把失败项写入结果；不隐藏",
    "duplicate_column_name": "重复列名按唯一化规则改名（不改写数据），并登记到 anomalies",
    "preamble_skipped": "跳过前导说明/注释行后定位表头；跳过行数与实际表头行号记入 anomalies 与 datasets.json，原文件不改",
    "report_placeholder_unresolved": "报告存在未解析占位符，降级为 partial 并点名编号",
}


class Guard:
    """异常收集器：所有异常都到这里登记，最后进 result.json。"""

    def __init__(self) -> None:
        self.anomalies: List[dict] = []
        self._seen = set()

    def record(self, kind: str, message: str, column: Optional[str] = None,
               stage: Optional[str] = None, detail: Optional[dict] = None,
               handling: Optional[str] = None,
               severity: Optional[str] = None) -> dict:
        key = (kind, message, column, stage)
        if key in self._seen:
            return {}
        self._seen.add(key)
        rec = {
            "type": kind,
            "severity": severity or SEVERITY.get(kind, "informational"),
            "message": message,
            "column": column,
            "stage": stage,
            "detail": detail or {},
            "handling": handling or HANDLING.get(kind, "登记并继续"),
        }
        self.anomalies.append(rec)
        return rec

    def from_error(self, exc: BaseException, stage: Optional[str] = None) -> dict:
        kind = getattr(exc, "kind", "unexpected_error")
        detail = getattr(exc, "detail", {}) or {}
        return self.record(kind, str(exc), stage=stage, detail=detail)

    @property
    def blocking(self) -> List[dict]:
        return [a for a in self.anomalies if a["severity"] == "blocking"]

    @property
    def degrading(self) -> List[dict]:
        return [a for a in self.anomalies if a["severity"] == "degrading"]

    def status(self, default: str = "ok") -> str:
        if self.blocking:
            return "blocked"
        if self.degrading:
            return "partial"
        return default

    def to_list(self) -> List[dict]:
        return list(self.anomalies)


# --------------------------------------------------------------------------- #
# 七类检测器
# --------------------------------------------------------------------------- #
def detect_missing_columns(table, required: Sequence[str],
                           guard: Guard) -> dict:
    """列缺失检测 + 同义列救援。

    返回 {"present": [...], "missing": [...], "rescued": {req: actual}}
    """
    import mda_schema
    present = table.names()
    missing, rescued = [], {}
    for req in required:
        if not req:
            continue
        if req in present:
            continue
        sem = mda_schema.semantic_key(req)
        cand = None
        if sem:
            for c in present:
                if mda_schema.semantic_key(c) == sem:
                    cand = c
                    break
        if cand is None:
            norm = mda_schema.normalize_key(req)
            for c in present:
                if mda_schema.normalize_key(c) == norm:
                    cand = c
                    break
        if cand:
            rescued[req] = cand
            guard.record(
                "missing_column", f"必需列 {req} 缺失，按同义映射取用 {cand}",
                column=req,
                detail={"requested": req, "resolved_to": cand},
                handling="按同义/规范化映射救援，映射关系写入 field_dictionary 与 result.json")
        else:
            missing.append(req)
            guard.record("missing_column", f"必需列 {req} 缺失且无同义列可替换",
                         column=req,
                         detail={"requested": req,
                                 "available": present[:40]})
    return {"present": [p for p in present],
            "missing": missing, "rescued": rescued}


def detect_type_issues(table, guard: Guard, tolerance: float = 0.15) -> List[dict]:
    """类型不符检测。

    读入层已经统计了 n_coerce_fail / coerce_fail_rate。两类都要登记：
      * kind=numeric 且失败率 <= 容差：未超阈值的坏单元格按缺失处理，informational；
      * kind=numeric 且失败率 > 容差、或 kind=text 但本列曾解析出数字（>0 个 ok）：
        整列已降级为文本，属 degrading，必须进 anomalies。
    纯分类文本列（ok=0）不登记 type_mismatch，避免把正常分类列当成脏数据。
    """
    issues = []
    for c in table.columns:
        if not c.n_coerce_fail:
            continue
        rate = c.coerce_fail_rate
        if c.kind == "numeric":
            issues.append({"column": c.name, "n_fail": c.n_coerce_fail,
                           "rate": round(rate, 4)})
            guard.record(
                "type_mismatch",
                f"列 {c.name} 中 {c.n_coerce_fail} 个非空值无法解析为数字"
                f"（占非空值 {rate:.1%}），已按缺失处理",
                column=c.name,
                detail={"n_fail": c.n_coerce_fail,
                        "rate": round(rate, 4),
                        "tolerance": tolerance},
                severity=("informational" if rate <= tolerance
                          else "degrading"))
        elif c.kind == "text" and getattr(c, "n_numeric_ok", 0) > 0:
            issues.append({"column": c.name, "n_fail": c.n_coerce_fail,
                           "rate": round(rate, 4), "downgraded_to": "text"})
            guard.record(
                "type_mismatch",
                f"列 {c.name} 中 {c.n_coerce_fail} 个非空值无法解析为数字"
                f"（占非空值 {rate:.1%}，超过容差 {tolerance:.0%}），"
                f"整列降级为文本列（该列另有 {c.n_numeric_ok} 个值曾解析为数字）",
                column=c.name,
                detail={"n_fail": c.n_coerce_fail, "rate": round(rate, 4),
                        "tolerance": tolerance, "downgraded_to": "text",
                        "n_numeric_ok": c.n_numeric_ok},
                severity="degrading")
    return issues


def safe_div(numerator: Optional[float], denominator: Optional[float],
             label: str, guard: Optional[Guard] = None) -> Optional[float]:
    """除零守卫：分母为 0/None/非有限时返回 None 并登记，绝不返回 inf。"""
    try:
        if denominator is None or numerator is None:
            return None
        if denominator == 0:
            if guard:
                guard.record("division_by_zero", f"{label}: 分母为 0，结果不可定义",
                             detail={"label": label})
            return None
        val = float(numerator) / float(denominator)
        if val != val or val in (float("inf"), float("-inf")):
            if guard:
                guard.record("division_by_zero", f"{label}: 结果非有限，返回 None",
                             detail={"label": label})
            return None
        return val
    except (TypeError, ZeroDivisionError):
        if guard:
            guard.record("division_by_zero", f"{label}: 计算失败（非数值或除零）",
                         detail={"label": label})
        return None


def preflight_output(output_dir: str, guard: Guard) -> dict:
    """产物目录可写性预检（权限不足的第 7 类）。"""
    result = {"dir": output_dir, "exists": os.path.isdir(output_dir),
              "writable": False, "probe": None}
    try:
        os.makedirs(output_dir, exist_ok=True)
    except OSError as exc:
        guard.record("permission_denied", f"无法创建产物目录 {output_dir}: {exc}",
                     detail={"error": str(exc), "errno": getattr(exc, "errno", None)})
        return result
    probe = os.path.join(output_dir, ".write_probe")
    try:
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
        result["writable"] = True
        result["probe"] = "ok"
    except PermissionError as exc:
        guard.record("permission_denied", f"产物目录不可写 {output_dir}: {exc}",
                     detail={"error": str(exc), "errno": getattr(exc, "errno", None)})
    except OSError as exc:
        guard.record("permission_denied", f"产物目录写入失败 {output_dir}: {exc}",
                     detail={"error": str(exc), "errno": getattr(exc, "errno", None)})
    return result


def write_text(path: str, text: str, guard: Optional[Guard] = None) -> bool:
    """带权限处理的写文件。失败登记后返回 False（不抛给上层，除非无 guard）。"""
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        return True
    except OSError as exc:
        if guard is None:
            raise
        guard.record("permission_denied", f"写入失败 {path}: {exc}",
                     detail={"path": path, "error": str(exc)})
        return False


def write_json(path: str, obj: Any, guard: Optional[Guard] = None) -> bool:
    import json
    try:
        text = json.dumps(obj, ensure_ascii=False, indent=1, default=str)
    except (TypeError, ValueError) as exc:
        if guard:
            guard.record("serialization_error", f"JSON 序列化失败: {exc}",
                         detail={"path": path})
        return False
    return write_text(path, text, guard)

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""输入发现与角色判定 —— 不假设文件名，按**内容**认文件。

平台下发的输入目录里，表可能叫 `Table_3_transcribed.csv`，字典可能叫
`data_dictionary.json` 或 `dictionary.yaml`，工单可能夹在 `task.md` 里。
写死文件名 = 换个案例就崩。本脚本做：

1. 扫输入目录（递归一层），记录每个文件的大小/哈希/试读编码；
2. 按内容特征判定角色：table / dictionary / metric_rules / workorder / case / task / other；
3. 读 `case.json`（若有）里声明的文件映射与 `output_contract`，写进 `work/01_contract.json`；
4. 判不准的**如实标 low confidence**，交给 Agent 用 `--set role=path` 覆盖。

用法
----
    python scripts/discover_inputs.py --input /input --work /app/work
    python scripts/discover_inputs.py --input /input --work /app/work --set table=Table_3.csv
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cleanlib import probe_encoding, sha256, write_json  # noqa: E402

TABLE_EXT = {".csv", ".tsv", ".xlsx", ".xls", ".xlsm", ".txt", ".data"}
DB_EXT = {".sqlite", ".db", ".sqlite3"}
DOC_EXT = {".md", ".json", ".yaml", ".yml", ".txt"}

# 内容特征：命中越多越像
FEATURES = {
    "dictionary": ["unit", "units", "physical_bounds", "bounds", "字段", "单位",
                   "dictionary", "数据字典", "primary_key", "字段语义", "量纲",
                   "fields", "columns", "role", "range", "描述", "范围", "类型"],
    "metric_rules": ["qc_rules", "qc", "fault_tokens", "sentinel", "precision",
                     "metrics", "检出限", "哨兵", "规则", "tolerance", "round_on_convert",
                     "missing_sentinel", "nd_tokens", "lod_tokens"],
    "workorder": ["工单", "workorder", "work order", "任务项", "w1", "w2", "w3",
                  "deliverable", "交付", "验收"],
}


def _peek(path: str, n: int = 6000) -> str:
    enc = probe_encoding(path)
    try:
        with open(path, encoding=enc.get("encoding") or "utf-8", errors="replace") as fh:
            return fh.read(n).casefold()
    except OSError:
        return ""


def classify(path: str) -> tuple[str, float, str]:
    ext = os.path.splitext(path)[1].lower()
    base = os.path.basename(path).casefold()
    if base in ("case.json",):
        return "case", 1.0, "文件名"
    if base in ("task.md", "task_zh.md", "readme.md"):
        return "task", 0.9, "文件名"

    if ext in DB_EXT:
        return "database", 0.95, "扩展名"

    low = _peek(path) if ext in (DOC_EXT | TABLE_EXT) else ""
    scores = {}
    for role, kws in FEATURES.items():
        scores[role] = sum(1 for k in kws if k in low)

    if ext in TABLE_EXT:
        # 多行都出现同一分隔符（逗号/制表/分号/竖线）→ 更像表；小表（1 列除外）也认
        lines = [ln for ln in low.splitlines() if ln.strip()][:12]
        if len(lines) >= 2:
            best_d, best_n = None, 0
            for d in (",", "\t", ";", "|"):
                n = sum(1 for ln in lines if ln.count(d) >= 1)
                if n > best_n:
                    best_d, best_n = d, n
            if best_n >= 2 and scores["dictionary"] < 3 and scores["metric_rules"] < 3:
                return "table", 0.9, f"扩展名+多行行列结构(分隔符 {best_d!r} 出现 {best_n} 行)"

    best = max(scores, key=scores.get) if scores else "other"
    if scores.get(best, 0) >= 3:
        conf = min(0.95, 0.5 + 0.1 * scores[best])
        return best, conf, f"内容特征命中 {scores[best]} 条（{best}）"
    if ext in DOC_EXT and scores.get("workorder", 0) >= 1:
        return "workorder", 0.55, "弱特征：疑似工单，需人工确认"
    return "other", 0.2, "未识别角色"


def discover(input_dir: str, work: str, overrides: dict[str, str] | None = None) -> dict:
    overrides = overrides or {}
    files = []
    for base, dirs, names in os.walk(input_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("__pycache__",)]
        for n in sorted(names):
            p = os.path.join(base, n)
            if os.path.getsize(p) > 200 * 1024 * 1024:
                continue
            role, conf, why = classify(p)
            rec = {"path": os.path.relpath(p, input_dir).replace("\\", "/"),
                   "abs": os.path.abspath(p), "bytes": os.path.getsize(p),
                   "sha256": sha256(p), "role": role, "confidence": round(conf, 2), "why": why}
            if os.path.splitext(p)[1].lower() in DOC_EXT:
                rec["encoding"] = probe_encoding(p)
            files.append(rec)

    roles: dict[str, list[str]] = {}
    for f in files:
        roles.setdefault(f["role"], []).append(f["path"])
    for role, rel in overrides.items():
        for f in files:
            if f["path"] == rel:
                f["role"] = role
                f["confidence"] = 1.0
                f["why"] = "命令行 --set 指定"

    # 唯一性检查：同一角色多个候选时，取置信度最高的，其余标 ambiguous
    chosen: dict[str, str] = {}
    ambiguous: dict[str, list[str]] = {}
    for role in ("table", "dictionary", "metric_rules", "workorder", "case", "task", "database"):
        cands = [f for f in files if f["role"] == role]
        if not cands:
            continue
        cands.sort(key=lambda x: -x["confidence"])
        chosen[role] = cands[0]["abs"]
        if len(cands) > 1:
            ambiguous[role] = [c["path"] for c in cands]

    case_obj = {}
    if "case" in chosen:
        try:
            case_obj = json.load(open(chosen["case"], encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            case_obj = {"__error__": str(e)}

    # case.json 里声明的文件映射优先（相对输入目录解析）
    declared = {}
    files_decl = case_obj.get("files") if isinstance(case_obj.get("files"), dict) else {}
    for k, v in files_decl.items():
        if isinstance(v, str):
            p = v if os.path.isabs(v) else os.path.join(input_dir, v)
            if os.path.isfile(p):
                declared[str(k)] = os.path.abspath(p)
                aliasing = {"table": "table", "dictionary": "dictionary",
                            "metric_rules": "metric_rules", "rules": "metric_rules",
                            "workorder": "workorder"}
                if str(k).casefold() in aliasing:
                    chosen[aliasing[str(k).casefold()]] = os.path.abspath(p)

    contract = {}
    for k in ("output_contract", "outputContract", "result_contract", "required_outputs"):
        if isinstance(case_obj.get(k), (dict, list)) and case_obj.get(k):
            contract = case_obj[k]
            break

    manifest = {
        "input_dir": os.path.abspath(input_dir),
        "files": files,
        "roles": roles,
        "chosen": chosen,
        "ambiguous": ambiguous,
        "declared_files": declared,
        "case_id": case_obj.get("case_id") or case_obj.get("id"),
        "contract": contract,
        "contract_field_count": len(contract) if isinstance(contract, (dict, list)) else 0,
        "unknown_files": [f["path"] for f in files if f["confidence"] < 0.4],
        "note": "角色按内容判定；confidence<0.4 的文件需人工确认，不得默默忽略",
    }
    os.makedirs(work, exist_ok=True)
    write_json(os.path.join(work, "00_manifest.json"), manifest)
    write_json(os.path.join(work, "01_contract.json"),
               {"source": "case.json" if contract else "<未发现>",
                "case_id": manifest["case_id"], "contract": contract})
    return manifest


def main():
    ap = argparse.ArgumentParser(description="按内容发现输入文件与角色")
    ap.add_argument("--input", default="/input")
    ap.add_argument("--work", default="work")
    ap.add_argument("--set", nargs="*", default=[], metavar="ROLE=PATH",
                    help="人工指定角色，例如 table=Table_3.csv")
    a = ap.parse_args()
    if not os.path.isdir(a.input):
        print(f"错误：输入目录不存在 {a.input}", file=sys.stderr)
        sys.exit(2)
    overrides = {}
    for kv in a.set:
        if "=" in kv:
            k, v = kv.split("=", 1)
            overrides[k.strip()] = v.strip()
    m = discover(a.input, a.work, overrides)

    print(f"输入目录: {m['input_dir']}  共 {len(m['files'])} 个文件")
    for f in m["files"]:
        print(f"  {f['path']:<34} {f['bytes']:>8} B  role={f['role']:<12} "
              f"conf={f['confidence']:.2f}  {f['why']}")
    print("\n选中的角色：")
    for role, p in m["chosen"].items():
        print(f"  {role:<14} {os.path.basename(p)}")
    if m["ambiguous"]:
        print("\n一个角色多个候选（已取置信度最高，其余需确认）：")
        for role, paths in m["ambiguous"].items():
            print(f"  {role}: {paths}")
    if m["unknown_files"]:
        print(f"\n未识别文件（{len(m['unknown_files'])} 个）: {m['unknown_files']}")
    print(f"契约字段数: {m['contract_field_count']}")


if __name__ == "__main__":
    main()

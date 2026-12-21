#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""output_contract 适配器 —— 让 result.json 始终满足"本案例 output_contract 的全部字段"。

为什么需要它
------------
第二期 10 道题的题面都要求 `/app/output/result.json` 包含
"case_id + 本案例 output_contract 规定的全部输出字段"，
但 output_contract 的具体字段**只在评测容器里随 /input/case.json 下发**，
在本机拿不到（已核实：/api 无资源下载端点，task.md 也不含契约正文）。

所以不能把字段名写死在 Skill 里，必须运行时读取、动态对齐。
本脚本做三件事：
  1. 从 case.json / task.md 里**递归定位** output_contract（多种命名都认）；
  2. 把契约字段与"你的真实计算结果"合并，缺的字段按类型补默认值并**如实标注**；
  3. 输出合规 result.json + 一份 `_contract_report.json`（契约清单与缺口），
     并保证 case_id / status / sources / uncertainty / changes 这些题面硬性要求永远存在。

用法
----
    python contract_adapter.py --case /input/case.json --values values.json \
        --out /app/output/result.json \
        --artifacts /app/output/fig1.svg /app/output/fig1.png

    # values.json 就是你自己算出来的东西，键名尽量贴近契约字段名：
    # {"summary": "...", "metrics": {...}, "cleaned_table": "outputs/clean.csv", ...}

    python contract_adapter.py --demo        # 自测：伪造三种契约形态，检查都能对齐

退出码
------
  0  全部契约字段已填充（可能含按类型补的默认值，报告里会标明）
  3  有字段缺失且无法按类型补（result.json 仍会写出，status 标为 partial）
  1  参数/环境错误
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

# ---------------------------------------------------------------- 契约发现

CONTRACT_KEYS = (
    "output_contract", "outputContract", "output-contract",
    "required_outputs", "requiredOutputs", "result_contract", "resultContract",
)
# 视为"契约描述载体"的字段名，用于从 task.md 的 JSON 代码块里捞
FIELD_SPEC_KEYS = ("fields", "properties", "outputs", "required", "items", "schema")


def _iter_nodes(obj, depth=0):
    """深度优先遍历 (key_path, value)。"""
    if depth > 12:
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield (k, v)
            yield from _iter_nodes(v, depth + 1)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield (f"[{i}]", v)
            yield from _iter_nodes(v, depth + 1)


def find_contract(case: dict) -> tuple[dict | None, str]:
    """返回 (契约对象, 来源说明)。找不到返回 (None, '')。"""
    for k, v in _iter_nodes(case):
        if isinstance(k, str) and k in CONTRACT_KEYS and isinstance(v, (dict, list)) and v:
            return _normalize_contract(v), f"case.json:{k}"
    # 退路：task.md 中的 ```json 块里可能有 output_contract
    for cand in ("task.md", "task_zh.md"):
        p = os.path.join(os.path.dirname(os.path.abspath(case.get("__path__", "."))), cand)
        if not os.path.isfile(p):
            continue
        try:
            text = open(p, encoding="utf-8").read()
        except OSError:
            continue
        for block in re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S):
            try:
                obj = json.loads(block)
            except json.JSONDecodeError:
                continue
            for k, v in _iter_nodes(obj):
                if isinstance(k, str) and k in CONTRACT_KEYS and isinstance(v, (dict, list)) and v:
                    return _normalize_contract(v), f"{cand}:{k}"
    return None, ""


def _normalize_contract(raw) -> dict:
    """把契约统一成 {field_name: {"type":..., "required":..., "desc":...}}。"""
    out: dict[str, dict] = {}

    def add(name, spec):
        if not isinstance(name, str) or not name:
            return
        if isinstance(spec, dict):
            out[name] = {
                "type": spec.get("type") or spec.get("datatype") or _guess_type(spec),
                "required": bool(spec.get("required", True)),
                "desc": spec.get("description") or spec.get("desc") or "",
                "enum": spec.get("enum"),
            }
        else:
            out[name] = {"type": str(spec) if isinstance(spec, str) else _guess_type(spec),
                         "required": True, "desc": "", "enum": None}

    if isinstance(raw, dict):
        # JSON-Schema 风格：{"type":"object","properties":{...}} 或 {"schema":{...}}
        if isinstance(raw.get("properties"), dict) and raw["properties"]:
            out_props = _normalize_contract(raw["properties"])
            req = raw.get("required")
            if isinstance(req, list):
                for rk in req:
                    if isinstance(rk, str) and rk in out_props:
                        out_props[rk]["required"] = True
            return out_props
        if isinstance(raw.get("schema"), (dict, list)) and raw["schema"]:
            return _normalize_contract(raw["schema"])
        if isinstance(raw.get("items"), dict) and isinstance(raw["items"].get("properties"), dict):
            return _normalize_contract(raw["items"])
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                add(item, {})
            elif isinstance(item, dict):
                name = item.get("name") or item.get("field") or item.get("key") or item.get("id")
                add(name, item)
    elif isinstance(raw, dict):
        # 可能是 {"fields": {...}} 包装
        inner = None
        for k in FIELD_SPEC_KEYS:
            if isinstance(raw.get(k), (dict, list)):
                inner = raw[k]
                break
        if inner is not None and not any(k in raw for k in ("type", "required")):
            return _normalize_contract(inner)
        for name, spec in raw.items():
            add(name, spec)
    return out


def _guess_type(spec) -> str:
    if isinstance(spec, bool):
        return "boolean"
    if isinstance(spec, (int, float)):
        return "number"
    if isinstance(spec, list):
        return "array"
    if isinstance(spec, dict):
        for k in ("value", "default"):
            if k in spec:
                return _guess_type(spec[k])
        return "object"
    if isinstance(spec, str):
        s = spec.strip().lower()
        for t in ("string", "number", "integer", "boolean", "array", "object"):
            if t in s:
                return t
    return "unknown"


# ---------------------------------------------------------------- 填充

ALIASES = {
    "case_id": ("case_id", "caseId", "case", "task_id"),
    "status": ("status", "run_status", "state"),
    "summary": ("summary", "abstract", "conclusion", "answer"),
    "artifacts": ("artifacts", "files", "outputs", "deliverables"),
    "sources": ("sources", "evidence", "citations", "references", "locators"),
    "uncertainty": ("uncertainty", "uncertainties", "open_questions", "limitations"),
    "changes": ("changes", "change_log", "rules", "transform_log", "provenance"),
}


def _pick(name: str, values: dict):
    """按精确名 -> 别名字 -> 大小写无关 的顺序取值。"""
    if name in values:
        return values[name], True
    low = name.lower()
    for k, v in values.items():
        if k.lower() == low:
            return v, True
    for alias_group in ALIASES.values():
        if low in [a.lower() for a in alias_group]:
            for a in alias_group:
                if a in values:
                    return values[a], True
    return None, False


def _default_for(t: str):
    return {"string": "", "number": None, "integer": None, "boolean": False,
            "array": [], "object": {}}.get(t, None)


def build_result(case: dict, values: dict, artifacts: list[str], contract: dict) -> tuple[dict, dict]:
    result: dict = {}
    filled, missing, defaulted = [], [], []

    # 契约字段优先落位
    for name, spec in contract.items():
        val, ok = _pick(name, values)
        if ok:
            result[name] = val
            filled.append(name)
        else:
            d = _default_for(spec["type"])
            if d is None and spec["type"] == "unknown":
                missing.append(name)
            else:
                result[name] = d
                defaulted.append(name)

    # 契约之外的 values 也带上（不丢信息，评审可查）
    for k, v in values.items():
        if k not in result:
            result[k] = v

    # 题面硬性要求：这些永远补齐，且不覆盖作者已给的真实内容
    case_id = case.get("case_id") or case.get("id") or case.get("caseId") or values.get("case_id") or "unknown"
    result.setdefault("case_id", case_id)
    result.setdefault("status", "success" if not missing else "partial")
    result.setdefault("sources", [])
    result.setdefault("uncertainty", [])
    result.setdefault("changes", [])
    if artifacts:
        arts = [{"path": a, "type": os.path.splitext(a)[1].lstrip(".") or "unknown"} for a in artifacts]
        existing = result.get("artifacts")
        if not isinstance(existing, list) or not existing:
            result["artifacts"] = arts
    report = {
        "contract_source": case.get("__contract_source__", ""),
        "contract_fields": {k: v["type"] for k, v in contract.items()},
        "filled_from_values": sorted(filled),
        "defaulted_by_type": sorted(defaulted),
        "missing": sorted(missing),
        "note": "missing 中的字段无法按类型推断，必须在 Skill 里补齐后再交付；"
                "defaulted 中的字段是占位默认值，交付前应替换为真实结果。",
    }
    return result, report


# ---------------------------------------------------------------- 自测

def demo():
    cases = [
        ({}, {"case_id": "c1", "output_contract": {"summary": "string", "metrics": "object",
                                                   "figures": "array", "verdict": "boolean"}},
         {"summary": "均值 5.1cm", "metrics": {"n": 150}, "figures": ["f1.svg"], "verdict": True}),
        ({}, {"case": {"outputContract": {"fields": [
            {"name": "preflight", "type": "object", "required": True},
            {"name": "all_pass", "type": "boolean", "required": True}]}}},
         {"preflight": {"dpi": {"required": 300, "measured": 300, "pass": True}}, "all_pass": True}),
        ({}, {"output_contract": ["cleaned_table", "rules", "report"]},
         {"cleaned_table": "out/clean.csv", "rules": [{"field": "x", "action": "drop"}]}),
    ]
    ok = True
    for i, (case, caseobj, values) in enumerate(cases, 1):
        c = dict(case, **caseobj)
        contract, src = find_contract(c)
        result, report = build_result(c, values, [], contract or {})
        good = bool(contract) and "case_id" in result and not report["missing"]
        ok &= good
        print(f"[demo {i}] {'PASS' if good else 'FAIL'} 来源={src} 字段={list((contract or {}).keys())}")
        print("          result:", json.dumps({k: result[k] for k in list(result)[:6]}, ensure_ascii=False)[:180])
    print("自测结果:", "全部通过" if ok else "存在失败")
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser(description="把计算结果对齐到案例 output_contract")
    ap.add_argument("--case", help="/input/case.json 路径")
    ap.add_argument("--values", help="你算出的结果 JSON")
    ap.add_argument("--out", default="/app/output/result.json", help="输出 result.json")
    ap.add_argument("--artifacts", nargs="*", default=[], help="产物文件路径")
    ap.add_argument("--demo", action="store_true", help="运行自测")
    a = ap.parse_args()

    if a.demo:
        sys.exit(demo())
    if not a.case:
        ap.error("需要 --case")

    case_path = os.path.abspath(a.case)
    try:
        case = json.load(open(case_path, encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        sys.exit(f"无法读取 case.json: {e}")
    case["__path__"] = case_path

    values = {}
    if a.values:
        try:
            values = json.load(open(a.values, encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            sys.exit(f"无法读取 values.json: {e}")

    contract, src = find_contract(case)
    if contract is None:
        print("警告：未在 case.json/task.md 中找到 output_contract，将只写通用字段。", file=sys.stderr)
        contract = {}
    case["__contract_source__"] = src

    result, report = build_result(case, values, a.artifacts, contract)

    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    rp = os.path.join(os.path.dirname(os.path.abspath(a.out)), "_contract_report.json")
    with open(rp, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print(f"契约来源: {src or '<未发现>'}，字段 {len(contract)} 个")
    print(f"已填充 {len(report['filled_from_values'])}，默认 {len(report['defaulted_by_type'])}，"
          f"缺失 {len(report['missing'])}")
    if report["missing"]:
        print("缺失字段（必须补）:", ", ".join(report["missing"]))
    print(f"已写出: {a.out}\n契约报告: {rp}")
    sys.exit(3 if report["missing"] else 0)


if __name__ == "__main__":
    main()

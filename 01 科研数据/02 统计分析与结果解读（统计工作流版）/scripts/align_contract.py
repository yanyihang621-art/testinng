#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把统计分析结果按 output_contract 的**字段语义**落位到 result.json。

为什么不能写死字段名
--------------------
`output_contract` 随案例变化（descriptive / effect_size / ... 还是
summary_stats / effect / ci 只有在评测容器的 /input/case.json 里才知道）。
本脚本读取契约，对每个契约字段：
  1. 先精确/别名匹配 values；
  2. 再按字段名的语义（description/stat/effect/interval/interpret...）映射到真实结果；
  3. 仍映射不到的按类型补默认值并在 _contract_report.json 标 defaulted，status 降为 partial。

用法
----
    python scripts/align_contract.py --case /input/case.json --values work/values.json \
        --out /app/output/result.json --artifacts /app/output/clean_table.csv ...
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import contract_adapter as ca  # noqa: E402


def _norm(s: str) -> str:
    return "".join(ch for ch in str(s).lower() if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")


SEMANTIC = [
    (("summarystat", "summarystatistics", "descriptivestat", "descriptive"), ("descriptive", "descriptive_stats")),
    (("visuali", "figure", "chart", "plot", "图", "可视化"), ("figures", "visualizations")),
    (("dataquality", "quality", "cleaning", "清洗", "数据质量", "缺失"), ("data_quality", "cleaning_summary")),
    (("supplement", "补充", "exploratory"), ("supplementary",)),
    (("coefficient", "slope", "beta", "回归系数", "系数"), ("coefficients", "regression_coefficients", "results")),
    (("rsquared", "r2", "决定系数"), ("r_squared", "effect_size_value", "effect_size")),
    (("correlation", "corrcoef", "相关系数", "spearmanrho", "pearsonr"), ("correlation_coefficient", "effect_size_value", "effect_size")),
    (("effectvalue", "effectsizevalue", "effectscalar"), ("effect_size_value", "effect_size")),
    (("effectsize", "effect", "效应量"), ("effect_size", "effect_size_value")),
    (("confidencelower", "cilower", "lowerbound", "下界", "下限"), ("ci_lower", "confidence_interval")),
    (("confidenceupper", "ciupper", "upperbound", "上界", "上限"), ("ci_upper", "confidence_interval")),
    (("confidenceinterval", "confidence", "interval", "ci", "置信区间", "区间"), ("confidence_interval",)),
    (("sample", "样本量", "ntotal", "nrows", "样本数"), ("sample_size", "n_total", "row_accounting")),
    (("pvalue", "p值", "显著性", "pval"), ("p_value", "results")),
    (("teststatistic", "fstatistic", "statistic", "统计量"), ("test_statistic", "f_statistic", "results")),
    (("degreesoffreedom", "freedom", "自由度", "df"), ("degrees_of_freedom", "results")),
    (("method", "assumption", "design", "testused", "方法", "前提"), ("method",)),
    (("interpret", "narrat", "解读", "解释"), ("interpretation", "conclusion")),
    (("conclusion", "answer", "结论"), ("conclusion", "summary", "interpretation")),
    (("summary", "摘要"), ("summary", "conclusion", "interpretation")),
    (("cleanedtable", "cleantable", "cleaningtable", "清洗表"), ("cleaned_table",)),
    (("changelog", "changes", "change", "transformlog", "变更", "清洗记录"), ("changes",)),
    (("rowaccounting", "rows", "行数"), ("row_accounting", "sample_size")),
    (("artifact", "file", "outputfile", "deliverable", "产物", "文件"), ("artifacts",)),
    (("uncertain", "limitation", "caveat", "不确定", "限制"), ("uncertainty", "limitations")),
    (("source", "evidence", "locator", "citation", "来源", "证据"), ("sources",)),
    (("statsresult", "testresult", "results", "统计结果", "检验结果"), ("results", "method")),
    (("reproduc", "复现"), ("reproducibility", "verification")),
    (("verification", "verify", "复核"), ("verification", "reproducibility")),
    (("report", "报告"), ("analysis_report", "interpretation")),
    (("code", "script", "复现代码"), ("code_manifest",)),
    (("status", "状态"), ("status",)),
    (("seed", "random", "种子"), ("random_seed", "seed")),
    (("version", "依赖", "environment", "环境"), ("environment", "package_versions")),
    (("stats", "statistics", "统计"), ("descriptive", "results")),
]


def _type_of(val) -> str:
    if isinstance(val, bool):
        return "boolean"
    if isinstance(val, int):
        return "integer"
    if isinstance(val, float):
        return "number"
    if isinstance(val, str):
        return "string"
    if isinstance(val, dict):
        return "object"
    if isinstance(val, list):
        return "array"
    return "unknown"


def _type_ok(val, t: str) -> bool:
    t = (t or "unknown").lower()
    if t in ("unknown", "", "any"):
        return True
    vt = _type_of(val)
    if vt == "unknown" or val is None:
        return False
    if t in ("number", "numeric", "float", "double"):
        return vt in ("number", "integer")
    if t in ("integer", "int"):
        return vt == "integer"
    if t in ("string", "str", "text"):
        return vt == "string"
    if t in ("object", "dict", "map"):
        return vt == "object"
    if t in ("array", "list"):
        return vt == "array"
    if t in ("bool", "boolean"):
        return vt == "boolean"
    return True


def enrich_values(contract: dict, values: dict) -> dict:
    """为契约里出现的每个字段补上语义对应的真实值（优先类型匹配，避免拿对象去填标量字段）。"""
    out = dict(values)
    # 先补几个易推导的标量槽（不影响原 values 键）
    if "degrees_of_freedom" not in out:
        _m = out.get("method") if isinstance(out.get("method"), dict) else {}
        test = _m.get("test") if isinstance(_m.get("test"), dict) else {}
        if test.get("df2") is not None:
            out["degrees_of_freedom"] = f"({test.get('df1')}, {test.get('df2')})"
        elif test.get("df") is not None:
            out["degrees_of_freedom"] = test.get("df")
        elif test.get("df1") is not None:
            out["degrees_of_freedom"] = test.get("df1")
    if "effect_size_lower" not in out:
        es = out.get("effect_size") if isinstance(out.get("effect_size"), dict) else {}
        out["effect_size_lower"] = es.get("ci_lower")
        out["effect_size_upper"] = es.get("ci_upper")
    for name, spec in contract.items():
        if name in out:
            continue
        low = _norm(name)
        want_t = (spec or {}).get("type") if isinstance(spec, dict) else None
        if low in ("n", "nobs", "nobs", "ncount", "count", "量"):
            for t in ("sample_size", "n_total"):
                if t in out and _type_ok(out[t], want_t):
                    out[name] = out[t]
                    break
            if name in out:
                continue
        for keys, targets in SEMANTIC:
            if any(k in low for k in keys):
                picked = None
                fallback = None
                for t in targets:
                    if t in out and out[t] is not None:
                        if fallback is None:
                            fallback = out[t]
                        if _type_ok(out[t], want_t):
                            picked = out[t]
                            break
                if picked is not None:
                    out[name] = picked
                elif fallback is not None and (want_t in (None, "unknown")):
                    out[name] = fallback
                break
    return out


def align(case_path: str, values_path: str, out_path: str, artifacts: list[str],
          contract_report_path: str | None = None) -> tuple[dict, dict]:
    case = json.load(open(case_path, encoding="utf-8"))
    case["__path__"] = os.path.abspath(case_path)
    values = json.load(open(values_path, encoding="utf-8"))
    contract, src = ca.find_contract(case)
    contract = contract or {}
    values2 = enrich_values(contract, values)
    case["__contract_source__"] = src
    result, report = ca.build_result(case, values2, artifacts, contract)
    # 若存在按类型补的默认字段且无法确认真实值 → 诚实降级 partial
    if report.get("defaulted_by_type") and result.get("status") == "success":
        result["status"] = "partial"
        report["status_downgraded"] = "契约字段存在按类型默认值，已降级 partial，需人工补齐"
    if report.get("missing"):
        result["status"] = "partial"
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    if contract_report_path:
        os.makedirs(os.path.dirname(os.path.abspath(contract_report_path)) or ".", exist_ok=True)
        with open(contract_report_path, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
    return result, report


def main():
    ap = argparse.ArgumentParser(description="按 output_contract 语义写 result.json")
    ap.add_argument("--case", required=True)
    ap.add_argument("--values", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--artifacts", nargs="*", default=[])
    ap.add_argument("--report", help="_contract_report.json 输出路径（默认与 out 同目录）")
    a = ap.parse_args()
    rp = a.report or os.path.join(os.path.dirname(os.path.abspath(a.out)), "_contract_report.json")
    result, report = align(a.case, a.values, a.out, a.artifacts, rp)
    print(f"契约字段 {len(report['contract_fields'])} 个；来自 values/语义 {len(report['filled_from_values'])}，"
          f"默认 {len(report['defaulted_by_type'])}，缺失 {len(report['missing'])}")
    if report["defaulted_by_type"]:
        print("按类型补默认值（需换成真实值）:", ", ".join(report["defaulted_by_type"]))
    if report["missing"]:
        print("缺失字段:", ", ".join(report["missing"]))
    print(f"result.json: {a.out}  status={result.get('status')}")
    print(f"契约报告: {rp}")


if __name__ == "__main__":
    main()

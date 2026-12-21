#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Q2 统计分析与结果解读 · 端到端入口。

流程（一步命令完成）
--------------------
发现输入 → 读 case.json/output_contract → 读字典 → 按字典清洗（不插补、逐格留痕、
重复去重登记）→ 描述统计 → 识别设计 → 前提检验 → 自动选检验 → 效应量 + 95% CI
→ 事后比较(Holm) → 可读解释 → 写报告/表/使用说明 → 独立复核 → 契约落位 result.json
→ 可选第二遍运行逐字节比对（确定性）。

用法
----
    python scripts/run_case.py --input /input --work work --out output
    python scripts/run_case.py --input /input --spec my_design.json   # 显式指定设计
    python scripts/run_case.py --input /input --duplicate-policy flag_only
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import platform
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import numpy as np  # noqa: E402
import scipy  # noqa: E402

import align_contract  # noqa: E402
import contract_adapter  # noqa: E402
import stats_core as sc  # noqa: E402
import verify_stats  # noqa: E402
import viz  # noqa: E402

TABLE_EXT = (".csv", ".tsv", ".xlsx", ".xls", ".xlsm", ".json", ".sqlite", ".sqlite3", ".db")
DICT_EXT = (".json", ".yaml", ".yml")
DOC_EXT = (".md", ".txt")

RULE_DOC = [
    ("R01_row_width", "行宽不足补空/超长截断并登记"),
    ("R02_unit_suffix", "单元格数值带与字典一致的单位后缀 → 剥离并记录；未知/不匹配 → unit_unknown 排除并记不确定"),
    ("R03_physical_bounds", "数值越出字典物理可行域 → 不参与统计、不插补，登记 out_of_range"),
    ("R04_number_normalize", "数值规范写法（去千分位/全角等）并保持数值不变"),
    ("R05_sentinel_to_missing", "哨兵值(-999/-9999等) → 缺失状态 sentinel，保持空，不插补"),
    ("R06_blank_to_missing", "空白/NA/ND/<LOD 等 → 缺失状态登记并保持空，不插补"),
    ("R07_text_to_missing", "数值列中的不可解析文本 → 缺失状态 text 并登记"),
    ("R08_whitespace_normalize", "文本列首尾/重复空白归一（不改大小写与语义）"),
    ("R09_exact_duplicate", "清洗后整行完全相同的重复记录保留首条、其余删除并登记被删行 locator"),
]


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def versions() -> dict:
    import pandas as pd
    out = {"python": platform.python_version(), "platform": platform.platform(),
           "numpy": np.__version__, "scipy": scipy.__version__, "pandas": pd.__version__}
    try:
        import statsmodels
        out["statsmodels"] = statsmodels.__version__
    except Exception:
        out["statsmodels"] = None
    return out


# ---------------------------------------------------------------- 输入发现

def _is_dictionary_like(path: str) -> bool:
    if os.path.splitext(path)[1].lower() not in DICT_EXT:
        return False
    try:
        text = open(path, encoding="utf-8-sig", errors="replace").read(200000)
    except OSError:
        return False
    low = text.lower()
    return any(k in low for k in ("physical_bounds", "qc_rules", "units", "bounds",
                                  "fields", "columns", "dictionary", "missing_tokens"))


def extract_sql(input_dir: str, case_obj: dict, task_text: str) -> tuple[str, str]:
    """从 case.json 或 task.md / *.sql 提取只读 SQL 查询（若有）。"""
    for key in ("sql", "query", "sql_query", "database_query"):
        v = case_obj.get(key) if isinstance(case_obj, dict) else None
        if isinstance(v, str) and v.strip():
            return v.strip(), f"case.json:{key}"
    for base, dirs, names in os.walk(input_dir):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git")]
        for n in sorted(names):
            if n.lower().endswith(".sql"):
                try:
                    txt = open(os.path.join(base, n), encoding="utf-8", errors="replace").read().strip()
                except OSError:
                    continue
                if txt:
                    return txt, os.path.relpath(os.path.join(base, n), input_dir).replace("\\", "/")
    m = re.search(r"```sql\s*(.*?)```", task_text or "", re.S | re.I)
    if m:
        txt = m.group(1).strip()
        if txt and re.match(r"(?is)^(select|with)\b", txt):
            return txt, "task.md:sql_block"
    return "", ""


def discover_inputs(input_dir: str, case_obj: dict, overrides: dict | None = None) -> dict:
    overrides = overrides or {}
    files = []
    for base, dirs, names in os.walk(input_dir):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git")]
        for n in sorted(names):
            p = os.path.join(base, n)
            files.append({"rel": os.path.relpath(p, input_dir).replace("\\", "/"), "abs": os.path.abspath(p),
                          "bytes": os.path.getsize(p), "sha256": sha256(p)})
    by_rel = {f["rel"]: f for f in files}

    def resolve(v: str):
        if not v:
            return None
        cand = v if os.path.isabs(v) else os.path.join(input_dir, v)
        if os.path.isfile(cand):
            return os.path.abspath(cand)
        base = os.path.basename(v)
        for f in files:
            if os.path.basename(f["rel"]) == base:
                return f["abs"]
        return None

    roles: dict[str, list[str]] = {"table": [], "dictionary": [], "task": [], "case": []}
    for f in files:
        ext = os.path.splitext(f["rel"])[1].lower()
        bn = os.path.basename(f["rel"]).lower()
        if bn == "case.json":
            roles["case"].append(f["rel"])
        elif ext in DICT_EXT and bn not in ("case.json",) and _is_dictionary_like(f["abs"]) and \
                not bn.endswith((".template.json",)):
            roles["dictionary"].append(f["rel"])
        elif ext in DOC_EXT:
            roles["task"].append(f["rel"])
        elif ext in TABLE_EXT:
            roles["table"].append(f["rel"])
    # case.json files 声明优先
    declared = case_obj.get("files") if isinstance(case_obj.get("files"), dict) else {}
    for key, val in declared.items():
        if not isinstance(val, str):
            continue
        p = resolve(val)
        if not p:
            continue
        k = key.lower()
        rel = os.path.relpath(p, input_dir).replace("\\", "/")
        if any(t in k for t in ("table", "data", "csv")):
            roles["table"].insert(0, rel)
        elif any(t in k for t in ("dict", "schema", "meta")):
            roles["dictionary"].insert(0, rel)
        elif any(t in k for t in ("task", "question", "brief", "protocol")):
            roles["task"].insert(0, rel)
    for role, rel in overrides.items():
        if role in roles:
            roles[role].insert(0, rel)
    # 去重保序
    for k in roles:
        seen = set()
        roles[k] = [x for x in roles[k] if not (x in seen or seen.add(x))]
    chosen = {k: (v[0] if v else None) for k, v in roles.items()}
    chosen_abs = {k: (by_rel[v[0]]["abs"] if v and v[0] in by_rel else None)
                  for k, v in roles.items()}
    return {"input_dir": os.path.abspath(input_dir), "files": files, "roles": roles,
            "chosen": chosen, "chosen_abs": chosen_abs, "by_rel": by_rel}


# ---------------------------------------------------------------- 产出工具

def write_csv(path, header, rows):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        for r in rows:
            w.writerow(["" if v is None else v for v in r])


def write_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=False)


def write_text(path, text):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


# ---------------------------------------------------------------- 计划与报告

def build_uncertainty(clean: dict, design: dict, analysis: dict, dictionary: dict,
                       verification: dict | None = None) -> list[dict]:
    unc: list[dict] = []
    ra = clean["row_accounting"]
    miss = clean["missing_cells"]
    if miss:
        by_state: dict[str, int] = {}
        for m in miss:
            by_state[m["state"]] = by_state.get(m["state"], 0) + 1
        desc = "，".join(f"{sc.STATE_LABEL.get(k, k)} {v} 格" for k, v in sorted(by_state.items()))
        unc.append({"item": f"缺失/非法源值 {len(miss)} 格未插补（{desc}）",
                    "reason": "按数据字典与缺失状态规则保持为空，相关观测按可用性分析排除",
                    "action": "excluded_from_analysis_not_imputed",
                    "impact": f"描述统计各列 n 已扣减；回归/相关按完整观测对计算；不推断缺失机制"})
    if clean["dropped_rows"]:
        unc.append({"item": f"完全重复行 {len(clean['dropped_rows'])} 行保留首条删除其余（原始 {ra['raw_rows']} 行→{ra['kept_rows']} 行）",
                    "reason": "清洗后整行完全相同（含仅空白/数值写法差异）；若这些是独立重复实验而非重复导出，应保留",
                    "action": "duplicate_dropped_keep_first_logged",
                    "impact": "样本量相应减少；可用 --duplicate-policy flag_only 仅标记不删除"})
    if clean["out_of_bounds"]:
        unc.append({"item": f"越出字典物理可行域 {len(clean['out_of_bounds'])} 格已排除",
                    "reason": "超出物理可行域可能是录入/单位错误，未插补未改值",
                    "action": "flag_and_exclude", "impact": "见 out_of_bounds 记录"})
    _out_sum = clean.get("outliers_summary") or {}
    if _out_sum.get("n_flagged"):
        unc.append({"item": f"标记潜在异常值 {_out_sum['n_flagged']} 个（字段分布 {_out_sum.get('by_field')}）",
                    "reason": "稳健 z>3.5 且越过 Tukey 1.5×IQR 内篱笆、或 Tukey 3×IQR 远端点只标记不删除；"
                              "异常可能是真实极端观测",
                    "action": "flag_only_with_sensitivity",
                    "impact": "主结果保留全部有效观测；另给剔除标记行后的敏感性对照（见 method.sensitivity）"})
    for hm in clean.get("high_missing") or []:
        unc.append({"item": f"字段 {hm['field']} 缺失率 {100 * hm['missing_rate']:.1f}%（{hm['n_missing']}/{hm['n_rows']}，{hm['severity']}）",
                    "reason": hm.get("note"), "action": "reported_high_missing_rate",
                    "impact": "该列有效样本显著减少；缺失比例过高时仅可作探索性描述，不作强推断"})
    for note in dictionary.get("notes") or []:
        unc.append({"item": note, "reason": "数据字典/输入说明", "action": "reported_dictionary_note"})
    _dbp2 = (clean.get("meta") or {}).get("db_profile") or {}
    for _a in _dbp2.get("auxiliary") or []:
        if _a.get("role") == "auxiliary_unlinked":
            unc.append({"item": f"SQLite 辅助表 `{_a.get('table')}`（{_a.get('rows')} 行）未与主表建立可验证的键关联",
                        "reason": "辅助表字段未匹配到主表列名/无可验证主键，不猜测合并",
                        "action": "reported_unjoined_table",
                        "impact": "仅列在 db_profile.json/00_manifest.json，需人工确认是否应 JOIN 或另行分析"})
    if design.get("approach") == "fallback":
        unc.append({"item": "未识别到明确的统计设计，仅给描述统计",
                    "reason": "case.json/任务说明未声明分组/配对/相关设计且数据形态不足以判定",
                    "action": "descriptive_only_status_partial"})
    warnings = analysis.get("warnings") or []
    for w in warnings:
        unc.append({"item": w, "reason": "数据/设计约束", "action": "reported_in_analysis"})
    if analysis.get("status") == "success":
        n_eff = None
        ip = analysis.get("interpretation_inputs") or {}
        for k in ("n", "n1", "n_pairs", "n1"):
            if ip.get(k):
                n_eff = ip.get(k)
                break
        if n_eff is None and ip.get("group_ns"):
            n_eff = sum(ip["group_ns"].values())
        if n_eff is not None and n_eff < 30:
            unc.append({"item": f"有效样本量较小（n={n_eff}<30），区间估计不稳定",
                        "reason": "小样本下检验效能不足、CI 较宽", "action": "reported_small_sample_caveat"})
        unc.append({"item": "观测独立性依赖研究设计假设，数据本身无法检验；不能由本分析作因果推断",
                    "reason": "观察性数据与统计模型的固有边界", "action": "stated_in_limitations"})
    if verification and not verification.get("all_pass", True):
        bad = [c["id"] for c in verification.get("checks", []) if not c["pass"]]
        unc.append({"item": f"独立复核未全部通过：{bad}", "reason": "复算数字与主结果不一致",
                    "action": "status_downgraded_partial"})
    return unc


def write_outputs_files(out: str, work: str, clean: dict, design: dict, analysis: dict,
                        descriptive: dict, dictionary: dict, task_text: str,
                        table_rel: str) -> None:
    # 清洗表
    write_csv(os.path.join(out, "clean_table.csv"), clean["out_header"], clean["out_rows"])
    # 格子级变更日志
    ch_rows = [[c["row"], c.get("locator", ""), c["field"], c.get("old", ""), c.get("new", ""),
                c["rule_id"], c.get("action", "")] for c in clean["change_log"]]
    write_csv(os.path.join(out, "change_log.csv"),
              ["row", "locator", "field", "old", "new", "rule_id", "action"], ch_rows)
    # 被删重复行
    dr = [[d["row"], d["locator"], d["kept_row"], d["kept_locator"], d["rule_id"], d["reason"]]
          for d in clean["dropped_rows"]]
    write_csv(os.path.join(out, "dropped_rows.csv"),
              ["row", "locator", "kept_row", "kept_locator", "rule_id", "reason"], dr)
    # 缺失状态
    ms = [[m["row"], m["locator"], m["field"], m["raw"], m["state"]]
          for m in clean["missing_cells"]]
    write_csv(os.path.join(out, "missing_states.csv"),
              ["row", "locator", "field", "raw", "state"], ms)
    # 字段盘点
    fp_rows = []
    for f in clean["field_profile"]:
        st = "；".join(f"{k}={v}" for k, v in (f.get("states") or {}).items())
        fp_rows.append([f["field"], f["type"], f.get("unit") or "", f["n_rows"], f["n_valid"],
                        f["n_missing"], f.get("missing_rate"), f.get("n_outliers_flagged", 0), st])
    write_csv(os.path.join(out, "field_profile.csv"),
              ["field", "type", "unit", "n_rows", "n_valid", "n_missing", "missing_rate",
               "n_outliers_flagged", "states"], fp_rows)
    # 异常值标记（只标记不改值）
    of_rows = [[fl["row"], fl["locator"], fl["field"], fl["value"], ";".join(fl["methods"]),
                fl.get("robust_z"), fl.get("median"), fl.get("q1"), fl.get("q3")]
               for fl in (clean.get("outlier_flags") or [])]
    write_csv(os.path.join(out, "outlier_flags.csv"),
              ["row", "locator", "field", "value", "methods", "robust_z", "median", "q1", "q3"], of_rows)
    # 描述统计表
    ds_rows = []
    for col, d in descriptive["columns"].items():
        ds_rows.append([col, d.get("unit") or "", d.get("n"), d.get("n_missing"), d.get("mean"),
                        d.get("median"), d.get("sd"), d.get("se"), d.get("q1"), d.get("q3"),
                        d.get("min"), d.get("max"), d.get("skewness")])
    write_csv(os.path.join(out, "descriptive_stats.csv"),
              ["field", "unit", "n", "n_missing", "mean", "median", "sd", "se", "q1", "q3",
               "min", "max", "skewness"], ds_rows)
    # 前提检验表
    arows = []

    def add_assump(scope, name, obj):
        if not isinstance(obj, dict):
            return
        if "test" in obj and isinstance(obj.get("test"), str):
            arows.append([scope, name, obj.get("test"), obj.get("statistic"),
                          obj.get("p_value"), obj.get("pass"), obj.get("note", "")])
        else:
            for k, v in obj.items():
                if isinstance(v, dict):
                    if "statistic" in v or "p_value" in v:
                        arows.append([scope, f"{name}.{k}", v.get("test", name), v.get("statistic"),
                                      v.get("p_value"), v.get("pass"), v.get("note", "")])
                elif isinstance(v, str):
                    arows.append([scope, f"{name}.{k}", "", "", "", "", v])

    for k, v in (analysis.get("assumptions") or {}).items():
        add_assump(design.get("type", ""), k, v)
    write_csv(os.path.join(out, "assumption_checks.csv"),
              ["scope", "assumption", "test", "statistic", "p_value", "pass", "note"], arows)


def md_table(headers: list[str], rows: list[list]) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    for r in rows:
        out.append("| " + " | ".join("" if v is None else str(v) for v in r) + " |")
    return "\n".join(out)


def fmt_num(v, nd=4):
    if v is None:
        return "—"
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if f == int(f) and abs(f) < 1e9:
        return str(int(f))
    return f"{f:.{nd}g}"


def build_report(clean: dict, design: dict, analysis: dict, descriptive: dict, dictionary: dict,
                 interpretation: str, uncertainty: list, table_rel: str, contract_fields: list,
                 environment: dict, supplementary: dict | None = None,
                 fig_info: dict | None = None) -> str:
    L = []
    L.append("# 统计分析报告（由 Skill 运行时生成）")
    L.append("")
    _enc_meta = clean['meta'].get('encoding')
    _enc_txt = (_enc_meta.get('encoding') if isinstance(_enc_meta, dict) else _enc_meta) or '—'
    L.append(f"- 数据表：`{table_rel}`（sha256 `{(clean['meta'].get('sha256') or '')[:16]}…`，"
             f"编码 {_enc_txt}）")
    L.append(f"- 状态：**{analysis.get('status', 'partial')}**　设计：**{design.get('type')}**　"
             f"所选方法：{analysis.get('method_label') or '—'}")
    L.append(f"- 显著性水平 α={sc.ALPHA}；bootstrap 种子 {sc.SEED}；软件版本 "
             f"Python {environment.get('python')} / numpy {environment.get('numpy')} / "
             f"scipy {environment.get('scipy')} / pandas {environment.get('pandas')}")
    L.append("")
    L.append("## 1. 结果解读")
    L.append("")
    L.append(interpretation)
    L.append("")
    L.append("## 2. 数据与清洗")
    L.append("")
    ra = clean["row_accounting"]
    L.append(f"- 行数守恒：原始 {ra['raw_rows']} = 保留 {ra['kept_rows']} + 删除 {ra['dropped_rows']}："
             f"**{'守恒' if ra['conserved'] else '不守恒'}**")
    L.append(f"- 完全重复行删除 {ra['dropped_rows']} 行（保留首条并登记 locator，见 `dropped_rows.csv`）")
    L.append(f"- 缺失/非法单元格 {len(clean['missing_cells'])} 格（见 `missing_states.csv`）：**未插补**，"
             f"清洗表中保持空白；改动/登记 {len(clean['change_log'])} 条见 `change_log.csv`")
    if clean["out_of_bounds"]:
        L.append(f"- 物理可行域越界 {len(clean['out_of_bounds'])} 格已排除（不插补、不改值）")
    if clean.get("high_missing"):
        L.append("- 缺失率告警：" + "；".join(
            f"`{x['field']}` {100 * x['missing_rate']:.1f}%（{x['severity']}：{x.get('note')}）"
            for x in clean["high_missing"]))
    if clean["header_changes"]:
        L.append(f"- 表头规范化 {len(clean['header_changes'])} 列")
    L.append(f"- 数据字典：{dictionary.get('raw_path') or '未提供'}；单位/物理域见字段表")
    _dbp = (clean.get("meta") or {}).get("db_profile")
    if _dbp:
        L.append(f"- 输入为 SQLite 只读数据库：共 {len(_dbp.get('tables') or [])} 个表/视图，"
                 f"主表 `{_dbp.get('table_chosen')}`；表结构/行数/字段类型见 `db_profile.json`"
                 + ("；辅助表：" + "，".join(f"`{a.get('table')}`({a.get('role')})"
                                             for a in (_dbp.get("auxiliary") or [])) if _dbp.get("auxiliary") else ""))
    if (clean.get("meta") or {}).get("db_qc_limits"):
        L.append("- 数据库辅助表提供的字段单位/QC 限值：" + "；".join(
            f"`{k}` ∈ [{v.get('lower')}, {v.get('upper')}] {v.get('unit') or ''}"
            for k, v in ((clean.get("meta") or {}).get("db_qc_limits") or {}).items()) +
            "（作为字典单位/物理可行域参与清洗，见 `uncertainty` 与 `sources`）")
    L.append("")
    L.append("### 2.1 字段清洗规则（外置可复用）")
    L.append("")
    L.append(md_table(["规则", "含义"], [[a, b] for a, b in RULE_DOC]))
    L.append("")
    L.append("### 2.2 字段级盘点")
    L.append("")
    rows = []
    for f in clean["field_profile"]:
        st = "；".join(f"{k}={v}" for k, v in (f.get("states") or {}).items())
        rows.append([f["field"], f["type"], f.get("unit") or "未声明", f["n_valid"], f["n_missing"],
                     f"{100 * (f.get('missing_rate') or 0):.2f}%", f.get("n_outliers_flagged", 0), st])
    L.append(md_table(["字段", "类型", "单位", "有效 n", "缺失 n", "缺失率", "异常标记", "状态计数"], rows))
    L.append("")
    _os = clean.get("outliers_summary") or {}
    L.append("### 2.3 异常值识别（只标记不改值）")
    L.append("")
    L.append(f"- 判据：MAD 稳健 z（|z|>3.5 且越过 Tukey 1.5×IQR 内篱笆）与 Tukey 3×IQR 远端点；"
             f"共标记 **{_os.get('n_flagged', 0)}** 个，删除 0 个、盖帽 0 个（见 `outlier_flags.csv`）")
    if _os.get("by_field"):
        L.append("- 字段分布：" + "，".join(f"{k}={v}" for k, v in _os["by_field"].items()))
    if _os.get("sensitivity_without_outliers"):
        sw = _os["sensitivity_without_outliers"]
        L.append(f"- 敏感性对照（仅剔除标记行，n_removed={sw.get('n_flagged_rows')}）："
                 f"{sw.get('test', '—')} p={fmt_num(sw.get('p_value'), 6)}，"
                 f"效应量={fmt_num(sw.get('effect_size'), 6)}（不替代主结果）")
    L.append("")
    L.append("## 3. 描述统计（仅有效观测，不插补）")
    L.append("")
    rows = []
    for col, d in descriptive["columns"].items():
        mc = d.get("mean_ci95")
        mc_txt = f"[{fmt_num(mc[0], 6)}, {fmt_num(mc[1], 6)}]" if mc else "—"
        rows.append([col, d.get("unit") or "—", d.get("n"), d.get("n_missing"),
                     fmt_num(d.get("mean"), 6), mc_txt, fmt_num(d.get("median"), 6), fmt_num(d.get("sd"), 6),
                     fmt_num(d.get("q1"), 6), fmt_num(d.get("q3"), 6),
                     fmt_num(d.get("min"), 6), fmt_num(d.get("max"), 6), fmt_num(d.get("skewness"), 3)])
    L.append(md_table(["字段", "单位", "n", "缺失", "均值", "均值95%CI", "中位数", "SD", "Q1", "Q3",
                       "最小", "最大", "偏度"], rows))
    L.append("")
    if descriptive.get("categorical"):
        L.append("分类字段频数：")
        for col, info in descriptive["categorical"].items():
            L.append(f"- `{col}`（n={info['n']}）：" +
                     "，".join(f"{k}={v}" for k, v in info["levels"].items()))
        L.append("")
    # 分组描述
    if analysis.get("groups"):
        L.append("### 3.1 分组描述统计")
        L.append("")
        rows = []
        for lv, d in analysis["groups"].items():
            mc = d.get("mean_ci95")
            rows.append([lv, d.get("n"), fmt_num(d.get("mean"), 6),
                         f"[{fmt_num(mc[0], 6)}, {fmt_num(mc[1], 6)}]" if mc else "—",
                         fmt_num(d.get("median"), 6), fmt_num(d.get("sd"), 6),
                         fmt_num(d.get("min"), 6), fmt_num(d.get("max"), 6)])
        L.append(md_table(["组", "n", "均值", "均值95%CI", "中位数", "SD", "最小", "最大"], rows))
        L.append("")
    if analysis.get("descriptives"):
        L.append("### 3.1 配对变量描述")
        L.append("")
        rows = [[k, v.get("n"), fmt_num(v.get("mean"), 6), fmt_num(v.get("median"), 6),
                 fmt_num(v.get("sd"), 6)] for k, v in analysis["descriptives"].items()]
        L.append(md_table(["变量", "n", "均值", "中位数", "SD"], rows))
        L.append("")

    L.append("## 4. 前提检验与方法选择")
    L.append("")
    L.append(f"- **设计识别依据**：{design.get('rationale')}")
    L.append(f"- **方法选择**：{analysis.get('method_label')}（`{analysis.get('test_name') or 'not_tested'}`）")
    L.append(f"- **前提校验**：见 `assumption_checks.csv`（正态性 Shapiro-Wilk，方差齐性 Levene(median)，"
             f"独立性为设计假设）")
    L.append("")
    assumptions = analysis.get("assumptions") or {}
    arows = []
    for k, v in assumptions.items():
        if k == "alpha":
            continue
        if isinstance(v, dict) and "test" in v and isinstance(v.get("test"), str):
            arows.append([k, v.get("test"), fmt_num(v.get("statistic"), 6), fmt_num(v.get("p_value"), 6),
                          v.get("pass"), v.get("note", "")])
        elif isinstance(v, dict):
            for kk, vv in v.items():
                if isinstance(vv, dict) and ("p_value" in vv or "statistic" in vv):
                    arows.append([f"{k}:{kk}", vv.get("test", k), fmt_num(vv.get("statistic"), 6),
                                  fmt_num(vv.get("p_value"), 6), vv.get("pass"), vv.get("note", "")])
                elif isinstance(vv, dict):
                    # levene/bartlett 内层
                    arows.append([f"{k}:{kk}", vv.get("center", kk), fmt_num(vv.get("statistic"), 6),
                                  fmt_num(vv.get("p_value"), 6),
                                  (vv.get("p_value") >= sc.ALPHA) if vv.get("p_value") is not None else None,
                                  vv.get("error", "")])
                elif isinstance(vv, str):
                    arows.append([f"{k}:{kk}", "", "", "", "", vv])
    if arows:
        L.append(md_table(["前提", "检验", "统计量", "p 值", "通过", "说明"], arows))
        L.append("")
    L.append("## 5. 主要统计结果")
    L.append("")
    test = analysis.get("test") or {}
    eff = analysis.get("effect_size") or {}
    ci = analysis.get("confidence_interval") or {}
    rows = [
        ["主检验", analysis.get("method_label") or "—"],
        ["检验统计量", fmt_num(test.get("statistic"), 6)],
        ["自由度", f"({fmt_num(test.get('df1'))}, {fmt_num(test.get('df2'))})"
         if test.get("df2") is not None else fmt_num(test.get("df"))],
        ["p 值", fmt_num(test.get("p_value"), 6)],
        ["效应量", f"{eff.get('type')} = {fmt_num(eff.get('value'), 6)}"
         + (f"（95% CI [{fmt_num(eff.get('ci_lower'), 6)}, {fmt_num(eff.get('ci_upper'), 6)}]，"
            f"量级 {eff.get('magnitude')}）" if eff.get("ci_lower") is not None else "")],
        ["关键估计 95% CI", f"{fmt_num(ci.get('estimate'), 6)}；"
         f"[{fmt_num(ci.get('lower'), 6)}, {fmt_num(ci.get('upper'), 6)}]（{ci.get('method') or '—'}）"],
        ["多重比较", (analysis.get("multiple_comparison") or {}).get("note") or "—"],
    ]
    L.append(md_table(["项", "值"], rows))
    L.append("")
    sens = analysis.get("sensitivity") or {}
    if sens:
        L.append("**敏感性对照（预先规定，不用于挑选显著结果）：**")
        L.append("")
        L.append("```json")
        L.append(json.dumps(sens, ensure_ascii=False, indent=2))
        L.append("```")
        L.append("")
    if analysis.get("coefficients"):
        L.append("### 5.1 回归系数（OLS，含标准误、t、p、95% CI 与标准化 β）")
        L.append("")
        rows = []
        for c in analysis["coefficients"]:
            rows.append([c.get("term"), fmt_num(c.get("estimate"), 6), fmt_num(c.get("std_error"), 6),
                         fmt_num(c.get("statistic"), 4), fmt_num(c.get("p_value"), 6),
                         f"[{fmt_num(c.get('ci_lower'), 6)}, {fmt_num(c.get('ci_upper'), 6)}]",
                         fmt_num(c.get("standardized_beta"), 4)])
        L.append(md_table(["项", "系数 b", "标准误", "t", "p 值", "95% CI", "标准化 β"], rows))
        L.append("")
        L.append(f"- 模型诊断：残差 Shapiro p={fmt_num(analysis.get('assumptions', {}).get('residual_normality', {}).get('p_value'), 6)}；"
                 f"Breusch-Pagan p={fmt_num(analysis.get('assumptions', {}).get('homoscedasticity', {}).get('p_value'), 6)}；"
                 f"VIF={analysis.get('assumptions', {}).get('multicollinearity', {}).get('vif')}；"
                 f"Durbin-Watson={fmt_num(analysis.get('assumptions', {}).get('independence', {}).get('statistic'), 4)}。")
        L.append("")
    ph = analysis.get("posthoc") or {}
    if ph.get("performed") and ph.get("pairs"):
        L.append("### 5.1 事后两两比较（Holm 校正）")
        L.append("")
        rows = []
        for pr in ph["pairs"]:
            es = pr.get("effect_size") or {}
            rows.append([f"{pr['group_a']} vs {pr['group_b']}",
                         fmt_num(pr.get("mean_diff", pr.get("median_a")), 6),
                         fmt_num(pr.get("statistic", pr.get("U")), 6),
                         fmt_num(pr.get("p_raw"), 6), fmt_num(pr.get("p_adj_holm"), 6),
                         pr.get("significant_holm"),
                         f"{es.get('type')}={fmt_num(es.get('value'), 4)}"])
        L.append(md_table(["配对", "差值/中位数", "统计量", "原始 p", "Holm 校正 p", "校正后显著", "效应量"], rows))
        L.append("")

    if supplementary:
        L.append("## 5A. 补充分析（探索性，Holm 校正，不替代主分析）")
        L.append("")
        L.append(f"- {supplementary.get('note')}")
        if supplementary.get("correlation_matrix"):
            rows = [[r["x"], r["y"], r["n"], fmt_num(r["pearson_r"], 4), fmt_num(r["pearson_p_holm"], 4),
                     fmt_num(r["spearman_rho"], 4), fmt_num(r["spearman_p_holm"], 4),
                     "是" if r.get("spearman_significant_holm") else "否"]
                    for r in supplementary["correlation_matrix"]]
            L.append("")
            L.append("**连续变量相关矩阵（Pearson / Spearman，p 为 Holm 校正）**")
            L.append("")
            L.append(md_table(["变量 A", "变量 B", "n", "Pearson r", "Pearson p(Holm)", "Spearman ρ",
                               "Spearman p(Holm)", "Spearman 校正后显著"], rows))
        if supplementary.get("group_outcomes"):
            rows = [[o["outcome"], o.get("n"), o.get("test"), fmt_num(o.get("statistic"), 4),
                     fmt_num(o.get("p_value"), 6), fmt_num(o.get("p_holm"), 6),
                     "是" if o.get("significant_holm") else "否",
                     o.get("effect_type"), fmt_num(o.get("effect_value"), 4)]
                    for o in supplementary["group_outcomes"]]
            L.append("")
            L.append("**全指标组间总体检验（同一前提规则；p 为 Holm 校正）**")
            L.append("")
            L.append(md_table(["指标", "n", "检验", "统计量", "原始 p", "Holm p", "校正后显著", "效应量", "值"], rows))
        if supplementary.get("simple_models"):
            rows = [[m["predictor"], m["outcome"], m["n"], fmt_num(m["slope"], 6),
                     f"[{fmt_num(m['ci_lower'], 6)}, {fmt_num(m['ci_upper'], 6)}]",
                     fmt_num(m["r_squared"], 4), fmt_num(m["p_holm"], 6),
                     "是" if m.get("significant_holm") else "否"]
                    for m in supplementary["simple_models"]]
            L.append("")
            L.append("**单变量 OLS 对照（目标 ~ 单个预测变量；p 为 Holm 校正）**")
            L.append("")
            L.append(md_table(["预测变量", "目标", "n", "斜率", "斜率 95% CI", "R²", "Holm p", "显著"], rows))
        L.append("")
    if fig_info and fig_info.get("available") is not None:
        L.append("## 5B. 图表选择与可视化")
        L.append("")
        if fig_info.get("available") and (fig_info.get("figures") or []):
            for f in fig_info["figures"]:
                L.append(f"- `{f['file']}`（{f.get('chart_type')}）：{f.get('caption')}")
                L.append("")
                L.append(f"  ![ {f['file']} ]({f['file']})")
                L.append("")
            cs = (fig_info.get("chart_selection") or {}).get("principle") or []
            if cs:
                L.append("**图表选择原则**：")
                L.append("")
                for p in cs:
                    L.append(f"- {p}")
                L.append("")
        else:
            L.append(f"- 未生成图表：{fig_info.get('reason') or '不明'}")
            L.append("")
    L.append("## 6. 不确定性与不适用条件")
    L.append("")
    for u in uncertainty:
        L.append(f"- **{u.get('item')}**：{u.get('reason')}（处置：`{u.get('action')}`）")
    if not uncertainty:
        L.append("- 无额外未决项")
    L.append("")
    L.append("## 7. 来源定位与可核验性")
    L.append("")
    L.append(f"- 清洗表：`clean_table.csv`（{clean['row_accounting']['kept_rows']} 行，"
             f"表头 {len(clean['out_header'])} 列）")
    L.append(f"- 逐格变更：`change_log.csv`（{len(clean['change_log'])} 条，含源文件物理行号 locator）")
    L.append(f"- 删除重复行：`dropped_rows.csv`（{len(clean['dropped_rows'])} 条，含 kept_row 与 locator）")
    L.append("- 统计中间量：`stats_results.json`（design/analysis/descriptive 全量）")
    L.append("- 独立复核：`verification.json`（从 clean_table.csv 重算比对）")
    L.append(f"- `result.json` 已按本次 `output_contract` 对齐：{', '.join(contract_fields) or '（未发现契约）'}")
    L.append("")
    L.append("## 8. 复现命令（示例，路径按运行环境替换）")
    L.append("")
    L.append("```bash")
    L.append('SKILL_DIR="<SKILL.md 所在目录，通常 /skills/weekly-skill>"')
    L.append('python "$SKILL_DIR/scripts/run_case.py" --input /input --work /app/work --out /app/output')
    L.append('python "$SKILL_DIR/scripts/verify_stats.py" --out /app/output --work /app/work')
    L.append("```")
    L.append("")
    return "\n".join(L)


def build_usage(environment: dict, design: dict, analysis: dict, status: str) -> str:
    return f"""# 使用说明（本次运行生成；随产物保留，便于复核与移交）

## 适用

本 Skill 适用于科研表格数据的**描述统计—前提检验—推断统计—效应量—置信区间—结果解读**
全流程：两组/多组独立比较、配对比较、两连续变量关联、分类变量列联关联，以及仅有描述需求的数据。
输入为 CSV/TSV/XLSX/JSON/SQLite 表格 + 可选数据字典（单位/物理范围/QC 规则/字段角色）+ 任务说明。

## 限制

- 不插补缺失值、不改写/删减异常值（异常只标记并做敏感性对照）；
- 观察性数据只做关联，不作因果推断；独立性由研究设计保证，数据本身无法检验；
- 小样本（样本量不足，n<30）区间不稳定；方差不齐/非正态时自动退到 Welch 或非参数方法并如实说明；
- 异常值只用稳健判据标记并给剔除标记行后的敏感性对照，不替代主结果；
- 数据规模适应性：数十行小样本到数万行大样本均可运行（n>5000 时 Shapiro-Wilk 用确定性等距子样本并记偏度；
  n>20000 时 bootstrap 重采样次数自适应上限 500，仍固定种子）；缺失比例过高/整列缺失时该列不进入推断；
- 不负责实验设计、样本量估算与论文写作；超出数据取值范围的外推需人工确认；
- 本次运行设计为 `{design.get('type')}`，方法为 `{analysis.get('method_label')}`，状态 `{status}`；
  未识别设计时只交描述统计并标 `partial`。

## 依赖与版本

- Python {environment.get('python')}；numpy {environment.get('numpy')}；scipy {environment.get('scipy')}；
  pandas {environment.get('pandas')}；statsmodels {environment.get('statsmodels')}（可选）
- 随机种子 {sc.SEED}（bootstrap CI）；所有计算确定性，重复运行逐字节一致；
- 无网络依赖；无需额外安装（statsmodels 缺失不影响主流程）。

## 最小调用示例（示意，非平台评分）

```bash
SKILL_DIR="<SKILL.md 所在目录，通常 /skills/weekly-skill>"
python "$SKILL_DIR/scripts/run_case.py" --input /input --work work --out output
python "$SKILL_DIR/scripts/verify_stats.py" --out output --work work
python "$SKILL_DIR/scripts/selftest.py"          # 自测（夹具）
```

示意输出（示例，不是正式案例得分）：

```json
{{"case_id": "<案例ID>", "status": "partial",
 "descriptive": {{"columns": {{"<字段>": {{"n": 100, "mean": 12.3, "sd": 1.2}}}}}},
 "method": {{"design": "correlation", "test": {{"name": "spearman_rho", "p_value": 0.012}}}},
 "effect_size": {{"type": "spearman_rho", "value": 0.24}},
 "confidence_interval": {{"estimate": 0.24, "lower": 0.05, "upper": 0.41, "level": 0.95}},
 "interpretation": "..."}}
```

## 输出清单

`clean_table.csv`、`change_log.csv`、`dropped_rows.csv`、`missing_states.csv`、`field_profile.csv`、
`outlier_flags.csv`、`descriptive_stats.csv`、`assumption_checks.csv`、`stats_results.json`、
`supplementary.json`（相关矩阵/全指标组间比较/单变量 OLS）、`figures.json`、`chart_selection.json`、
`fig_*.png`（按设计生成的确定性配图）、`analysis_report.md`、`verification.json`、
`run_manifest.json`、`code/`（本次运行的脚本快照）、`result.json`；回归还会多出
`regression_coefficients.csv`，SQLite 输入多出 `db_profile.json` 与 `sql_evidence.json`。
异常值只标记不改值（`outlier_flags.csv` 与敏感性对照）；缺失不插补；组均值附 95% CI；
补充分析（相关矩阵/全指标比较/单变量 OLS）均为探索性并做 Holm 校正，不替代主分析。

## 失败处理与维护

- 空表/无表：`status=failed`，不产出假结果；文件损坏/编码异常：逐编码试读并记录实际编码；
- 样本量不足、方差为零、缺失比例过高、假设不成立：自动降级 `partial/failed` 并在 `uncertainty` 写明；
- 数据库连接失败（SQLite 损坏/无表/只读打开失败）：如实返回 `failed` 并报原因，不伪造查询结果；
- 字典缺失/单位不明：不猜测换算，登记 `unit_unknown` 并保留排除记录；
- 可复用模板与配置：Skill 的 `templates/analysis_spec.template.json`（显式设计声明）与 `templates/report-outline.md`；
- 维护：修改方法判定规则或阈值时，同步更新 `references/method-selection.md` 与 `scripts/selftest.py`，
  交付前运行 `selftest.py` 与 `verify_stats.py`。
"""


# ---------------------------------------------------------------- 主流程

def run_pipeline(input_dir: str, work: str, out: str, spec_path: str | None = None,
                 overrides: dict | None = None, duplicate_policy: str = "drop_exact") -> dict:
    os.makedirs(work, exist_ok=True)
    os.makedirs(out, exist_ok=True)

    # 1) case.json
    case_path = os.path.join(input_dir, "case.json")
    case_obj = {}
    if os.path.isfile(case_path):
        try:
            case_obj = json.load(open(case_path, encoding="utf-8"))
        except json.JSONDecodeError as e:
            case_obj = {"__error__": str(e)}
    contract, csrc = contract_adapter.find_contract(dict(case_obj, __path__=case_path)) \
        if case_obj else ({}, "")
    contract_fields = list(contract.keys()) if isinstance(contract, dict) else []

    disc = discover_inputs(input_dir, case_obj, overrides)
    write_json(os.path.join(work, "00_manifest.json"), disc)
    write_json(os.path.join(work, "01_contract.json"),
               {"source": csrc, "case_id": case_obj.get("case_id") or case_obj.get("id"),
                "contract": contract})

    # 2) 读字典与任务
    dictionary = sc.load_dictionary(disc["chosen_abs"].get("dictionary"))
    table_abs = disc["chosen_abs"].get("table")
    task_abs = disc["chosen_abs"].get("task")
    task_text = ""
    if task_abs:
        try:
            task_text = open(task_abs, encoding="utf-8", errors="replace").read()
        except OSError:
            task_text = ""
    if case_obj.get("question"):
        task_text += "\n" + str(case_obj.get("question"))
    if case_obj.get("task"):
        task_text += "\n" + str(case_obj.get("task"))
    write_text(os.path.join(work, "input_snapshot.md"),
               f"# 输入快照（任务说明原文）\n\n{task_text}\n")

    env = versions()
    base_result = {"case_id": case_obj.get("case_id") or case_obj.get("id") or "unknown",
                   "status": "failed", "environment": env}

    if not table_abs:
        # 没有可读表：如实失败，不造数据
        values = dict(base_result)
        values.update({"status": "failed", "summary": "输入目录未发现可读数据表",
                       "uncertainty": [{"item": "未发现表格文件", "reason": "输入目录无 CSV/TSV/XLSX/SQLite 表",
                                        "action": "failed"}],
                       "sources": [], "artifacts": [],
                       "descriptive": {}, "method": {}, "effect_size": {},
                       "confidence_interval": {}, "interpretation": "状态 failed：未发现可读数据表，未产生任何统计结果。"})
        write_json(os.path.join(work, "values.json"), values)
        if not os.path.isfile(case_path):
            case_path = os.path.join(work, "case.json")
            write_json(case_path, {"case_id": base_result["case_id"], "output_contract": {}})
        align_contract.align(case_path, os.path.join(work, "values.json"),
                             os.path.join(out, "result.json"), [],
                             os.path.join(work, "_contract_report.json"))
        return {"status": "failed", "reason": "no_table"}

    # 3) 清洗（读表失败 → 如实 failed/partial，不产生假表）
    table_rel = os.path.basename(table_abs)
    sql_text, sql_src = extract_sql(input_dir, case_obj, task_text)
    table_override = None
    sql_info: dict = {}
    if sql_text and os.path.splitext(table_abs)[1].lower() in (".sqlite", ".sqlite3", ".db"):
        try:
            table_override = sc.query_sqlite(table_abs, sql_text)
            write_csv(os.path.join(work, "query_result.csv"),
                      table_override["header"], table_override["rows"])
            sql_info = {"sql": sql_text, "source": sql_src, "executed": True,
                        "rows_returned": len(table_override.get("rows") or []),
                        "columns": table_override.get("header") or []}
            table_rel = f"{os.path.basename(table_abs)}::query"
        except Exception as e:
            sql_info = {"sql": sql_text, "source": sql_src, "executed": False, "error": str(e)}
            table_override = None
    try:
        clean = sc.clean_dataset(table_abs, dictionary, table_label=table_rel,
                                 duplicate_policy=duplicate_policy, table_override=table_override)
    except Exception as e:
        values = dict(base_result)
        values.update({"status": "failed",
                       "summary": f"读取/清洗表格失败：{e}",
                       "uncertainty": [{"item": f"表格无法读取: {e}", "reason": "文件损坏/编码/格式不支持",
                                        "action": "failed"}],
                       "sources": [], "artifacts": [],
                       "descriptive": {}, "method": {}, "effect_size": {},
                       "confidence_interval": {}, "interpretation": f"状态 failed：{e}，未产生统计结果。"})
        write_json(os.path.join(work, "values.json"), values)
        tmp_case = case_path if os.path.isfile(case_path) else os.path.join(work, "_fallback_case.json")
        if not os.path.isfile(tmp_case):
            write_json(tmp_case, {"case_id": base_result["case_id"], "output_contract": {}})
        align_contract.align(tmp_case, os.path.join(work, "values.json"),
                             os.path.join(out, "result.json"), [],
                             os.path.join(work, "_contract_report.json"))
        return {"status": "failed", "reason": str(e)}
    # 清洗时若从 SQLite 辅助表/字典合并出单位/范围，回写统一 dictionary（后续报告/来源用）
    if clean.get("dictionary"):
        dictionary = clean["dictionary"]
    if clean["row_accounting"]["kept_rows"] == 0:
        values = dict(base_result)
        values.update({"status": "failed", "summary": "表格无有效数据行（空表或全空行）",
                       "uncertainty": [{"item": "空表", "reason": "无数据行可分析", "action": "failed"}],
                       "sources": [], "artifacts": [],
                       "descriptive": {}, "method": {}, "effect_size": {},
                       "confidence_interval": {}, "interpretation": "状态 failed：输入表为空，未产生统计结果。"})
        write_json(os.path.join(work, "values.json"), values)
        align_contract.align(case_path, os.path.join(work, "values.json"),
                             os.path.join(out, "result.json"), [], os.path.join(work, "_contract_report.json"))
        return {"status": "failed", "reason": "empty_table"}

    # 4) 描述统计 + 设计识别 + 分析
    descriptive = sc.descriptive_all(clean)
    spec = None
    if spec_path and os.path.isfile(spec_path):
        try:
            spec = json.load(open(spec_path, encoding="utf-8"))
        except json.JSONDecodeError:
            spec = None
    design = sc.detect_design(clean, task_text, case_obj, spec)
    analysis = sc.run_analysis(clean, design)
    # 异常值：只标记 + 敏感性对照（不删除、不盖帽、不改值）
    outlier_flags = sc.detect_outliers(clean)
    out_summary = sc.outlier_summary(clean, outlier_flags)
    sens_wo = sc.add_outlier_sensitivity(clean, design, analysis, outlier_flags)
    if sens_wo is not None:
        if analysis.get("status") == "success":
            analysis.setdefault("sensitivity", {})["without_flagged_outliers"] = sens_wo
        out_summary["sensitivity_without_outliers"] = sens_wo
    clean["outlier_flags"] = outlier_flags
    clean["outliers_summary"] = out_summary
    clean["high_missing"] = sc.high_missing_fields(clean)
    # 字段盘点补异常计数
    for f in clean["field_profile"]:
        f["n_outliers_flagged"] = int(out_summary["by_field"].get(f["field"], 0))
    # 分组设计：把各组描述统计直接挂到 descriptive.by_group（契约 descriptive 字段更完整）
    if design.get("type") in ("two_group", "multi_group") and analysis.get("groups"):
        gc, vc = design["group_col"], design["value_col"]
        descriptive["by_group"] = {gc: {lv: {vc: dict(d)} for lv, d in analysis["groups"].items()}}
    # 补充分析：相关矩阵 / 全指标组间比较 / 单变量 OLS（探索性，Holm 校正，不替代主分析）
    try:
        supplementary = sc.supplementary_analyses(clean, design, analysis, descriptive)
    except Exception as e:
        supplementary = {"error": str(e), "correlation_matrix": [], "simple_models": [], "group_outcomes": []}
    # 配图（图表选择由设计/变量类型决定；matplotlib 缺失时降级记录）
    fig_info = viz.generate_figures(clean, design, analysis, descriptive, out, dictionary)

    # 5) 写中间产物
    write_outputs_files(out, work, clean, design, analysis, descriptive, dictionary, task_text, table_rel)
    write_json(os.path.join(out, "supplementary.json"), supplementary)
    if supplementary.get("correlation_matrix"):
        write_csv(os.path.join(out, "correlation_matrix.csv"),
                  ["x", "y", "n", "pearson_r", "pearson_p", "pearson_p_holm", "pearson_significant_holm",
                   "spearman_rho", "spearman_p", "spearman_p_holm", "spearman_significant_holm"],
                  [[r.get(k) for k in ("x", "y", "n", "pearson_r", "pearson_p", "pearson_p_holm",
                                       "pearson_significant_holm", "spearman_rho", "spearman_p",
                                       "spearman_p_holm", "spearman_significant_holm")]
                   for r in supplementary["correlation_matrix"]])
    if supplementary.get("simple_models"):
        write_csv(os.path.join(out, "supplementary_simple_models.csv"),
                  ["predictor", "outcome", "n", "slope", "std_error", "ci_lower", "ci_upper", "t",
                   "p_value", "p_holm", "significant_holm", "r_squared", "adj_r_squared"],
                  [[m.get(k) for k in ("predictor", "outcome", "n", "slope", "std_error", "ci_lower",
                                       "ci_upper", "t", "p_value", "p_holm", "significant_holm",
                                       "r_squared", "adj_r_squared")]
                   for m in supplementary["simple_models"]])
    if supplementary.get("group_outcomes"):
        write_csv(os.path.join(out, "group_outcomes.csv"),
                  ["outcome", "n", "test", "statistic", "df1", "df2", "p_value", "p_holm",
                   "significant_holm", "effect_type", "effect_value", "status"],
                  [[o.get(k) for k in ("outcome", "n", "test", "statistic", "df1", "df2", "p_value",
                                       "p_holm", "significant_holm", "effect_type", "effect_value",
                                       "status")]
                   for o in supplementary["group_outcomes"]])
    if analysis.get("coefficients"):
        write_csv(os.path.join(out, "regression_coefficients.csv"),
                  ["term", "estimate", "std_error", "statistic", "p_value", "ci_lower", "ci_upper",
                   "standardized_beta"],
                  [[c.get(k) for k in ("term", "estimate", "std_error", "statistic", "p_value",
                                       "ci_lower", "ci_upper", "standardized_beta")]
                   for c in analysis["coefficients"]])
    write_json(os.path.join(out, "figures.json"), fig_info)
    if fig_info.get("chart_selection") is not None:
        write_json(os.path.join(out, "chart_selection.json"),
                   {"chart_selection": fig_info.get("chart_selection"),
                    "figures_available": fig_info.get("available"),
                    "reason": fig_info.get("reason")})
    db_profile = (clean.get("meta") or {}).get("db_profile")
    if db_profile:
        write_json(os.path.join(out, "db_profile.json"),
                   {"db_profile": db_profile, "sql_query": sql_info or None,
                    "qc_limits_from_db": (clean.get("meta") or {}).get("db_qc_limits") or {}})
        _sql_ev = {"sql_query": sql_info or None, "db_profile": db_profile,
                   "sql_used": db_profile.get("sql_used")}
        write_json(os.path.join(work, "sql_evidence.json"), _sql_ev)
        write_json(os.path.join(out, "sql_evidence.json"), _sql_ev)

    # 缺失汇总（给 verify）
    missing_summary = {
        "total_missing_cells_logged": len(clean["missing_cells"]),
        "cells_in_numeric_cols": sum(1 for m in clean["missing_cells"]
                                     if clean["col_types"].get(m["field"]) == "numeric"),
        "by_state": {},
    }
    for m in clean["missing_cells"]:
        missing_summary["by_state"][m["state"]] = missing_summary["by_state"].get(m["state"], 0) + 1

    # 6) 不确定性 + 解读
    uncertainty = build_uncertainty(clean, design, analysis, dictionary, None)
    # 多表/多文件：只分析主表，其余如实提醒（不静默忽略）
    extra_tables = []
    _meta = clean.get("meta") or {}
    if isinstance(_meta.get("tables"), list) and len(_meta["tables"]) > 1:
        extra_tables += [t.get("table") for t in _meta["tables"] if t.get("table") != _meta.get("table_chosen")]
    _chosen_rel = disc["chosen"].get("table")
    extra_tables += [r for r in disc["roles"].get("table", []) if r != _chosen_rel]
    extra_tables = [x for x in dict.fromkeys(extra_tables) if x]
    if extra_tables:
        uncertainty.append({"item": f"输入含多个表，仅分析主表 {table_rel}；未纳入：{extra_tables}",
                            "reason": "多表未提供可靠主键映射/优先级依据", "action": "reported_unanalyzed_tables",
                            "impact": "其余表仅列在 work/00_manifest.json，需人工确认是否应合并或分别分析"})
    interpretation = sc.build_interpretation(design, analysis, descriptive, clean, uncertainty)
    try:
        _sup_note = sc.build_supplementary_note(supplementary, design)
        if _sup_note:
            interpretation = interpretation + "\n" + _sup_note
    except Exception:
        pass

    # 7) 输出 artifacts 清单 + 代码快照
    code_dir = os.path.join(out, "code")
    os.makedirs(code_dir, exist_ok=True)
    code_manifest = []
    for fn in ("cleanlib.py", "stats_core.py", "align_contract.py", "contract_adapter.py",
               "verify_stats.py", "run_case.py"):
        src = os.path.join(HERE, fn)
        if os.path.isfile(src):
            dst = os.path.join(code_dir, fn)
            shutil.copy2(src, dst)
            code_manifest.append({"path": f"code/{fn}", "sha256": sha256(dst)})

    # 8) stats_results.json（全量结构化结果，供复核）
    sources = []
    for col in clean["header"]:
        if clean["col_types"][col] == "numeric":
            sources.append({"locator": f"{table_rel}#column:{col}", "claim":
                            f"数值列 {col}（单位 {sc._dictionary_for_col(dictionary, col)[0] or '未声明'}）"})
        else:
            sources.append({"locator": f"{table_rel}#column:{col}", "claim": f"分类/文本列 {col}"})
    if design.get("approach") == "explicit_spec":
        sources.append({"locator": "case.json#analysis", "claim": "设计由案例显式声明"})
    else:
        sources.append({"locator": "task.md", "claim": f"研究问题与设计要求；设计识别依据：{design.get('rationale')}"})
    sources.append({"locator": "data_dictionary.json", "claim": "字段单位、物理可行域与 QC 规则"})
    sources.append({"locator": "clean_table.csv", "claim": f"清洗后分析表（{clean['row_accounting']['kept_rows']} 行）"})
    sources.append({"locator": "stats_results.json#analysis", "claim": "主检验/效应量/置信区间结构化数值"})
    sources.append({"locator": "stats_results.json#analysis.test", "claim": "主检验统计量、自由度与 p 值"})
    sources.append({"locator": "stats_results.json#analysis.effect_size", "claim": "效应量口径、数值、95% CI 与量级"})
    sources.append({"locator": "stats_results.json#analysis.confidence_interval", "claim": "关键估计点估计与 95% CI"})
    sources.append({"locator": "stats_results.json#analysis.sensitivity", "claim": "预先规定的敏感性对照（含剔除标记异常行）"})
    for _c in descriptive.get("columns", {}):
        sources.append({"locator": f"stats_results.json#descriptive.columns.{_c}",
                        "claim": f"{_c} 描述统计（n/均值/均值95%CI/中位数/SD/分位数/偏度，单位 "
                                 f"{descriptive['columns'][_c].get('unit') or '未声明'}）"})
    if clean.get("outlier_flags"):
        sources.append({"locator": "outlier_flags.csv", "claim": f"{len(clean['outlier_flags'])} 条异常值标记（只标记不改值）"})
    if clean.get("high_missing"):
        sources.append({"locator": "field_profile.csv#missing_rate", "claim":
                        "高缺失字段：" + ", ".join(f"{x['field']}({100 * x['missing_rate']:.1f}%)" for x in clean["high_missing"])})
    sources.append({"locator": "change_log.csv", "claim": f"{len(clean['change_log'])} 条逐格改动与缺失登记，含源文件行号"})
    if supplementary.get("correlation_matrix"):
        sources.append({"locator": "supplementary.json#correlation_matrix",
                        "claim": f"{len(supplementary['correlation_matrix'])} 对连续变量 Pearson/Spearman 相关（Holm 校正，探索性）"})
    if supplementary.get("group_outcomes"):
        sources.append({"locator": "supplementary.json#group_outcomes",
                        "claim": f"{len(supplementary['group_outcomes'])} 个数值指标的组间总体检验（Holm 校正）"})
    if supplementary.get("simple_models"):
        sources.append({"locator": "supplementary.json#simple_models",
                        "claim": f"{len(supplementary['simple_models'])} 个单变量 OLS 对照（Holm 校正）"})
    if analysis.get("coefficients"):
        sources.append({"locator": "regression_coefficients.csv",
                        "claim": "回归系数、标准误、t、p、95% CI 与标准化 β"})
    if fig_info.get("figures"):
        for _f in fig_info["figures"]:
            sources.append({"locator": _f["file"], "claim": f"图（{_f.get('chart_type')}）：{_f.get('caption')}"})
        sources.append({"locator": "chart_selection.json", "claim": "图表选择依据与误用规避说明"})
    if db_profile:
        sources.append({"locator": "db_profile.json", "claim":
                        f"SQLite 表结构/行数/字段类型；主表 {db_profile.get('table_chosen')}；" +
                        "辅助表 " + (", ".join(a.get("table") for a in (db_profile.get("auxiliary") or [])) or "无")})
    if sql_info:
        sources.append({"locator": "sql_evidence.json", "claim": f"只读 SQL 查询执行记录（source={sql_info.get('source')}）"})

    sr = {
        "case_id": base_result["case_id"],
        "design": design,
        "descriptive": descriptive,
        "analysis": analysis,
        "row_accounting": clean["row_accounting"],
        "missing_summary": missing_summary,
        "outliers_summary": out_summary,
        "supplementary": supplementary,
        "figures": fig_info.get("figures") or [],
        "chart_selection": fig_info.get("chart_selection"),
        "db_profile": db_profile,
        "sql_query": sql_info or None,
        "dictionary_units": dictionary.get("units"),
        "dictionary_bounds": dictionary.get("bounds"),
        "dictionary_notes": dictionary.get("notes"),
        "alpha": sc.ALPHA,
        "random_seed": sc.SEED,
        "environment": env,
    }
    write_json(os.path.join(out, "stats_results.json"), sr)
    write_json(os.path.join(out, "missing_states.json"),
               {"cells": clean["missing_cells"], "out_of_bounds": clean["out_of_bounds"],
                "summary": missing_summary})

    # 9) values.json + result.json + 报告 + 使用说明
    status = analysis.get("status", "partial")
    if design.get("type") == "descriptive_only":
        status = "success" if design.get("approach") == "task_intent_descriptive" else "partial"
    _ip = analysis.get("interpretation_inputs") or {}
    _n_eff = _ip.get("n") or _ip.get("n_pairs")
    if _n_eff is None and _ip.get("group_ns"):
        _n_eff = int(sum(_ip["group_ns"].values()))
    _test = analysis.get("test") or {}
    _eff = analysis.get("effect_size") or {}
    _ci = analysis.get("confidence_interval") or {}
    data_quality = {
        "row_accounting": clean["row_accounting"],
        "missing_summary": missing_summary,
        "missing_states": clean["missing_cells"],
        "out_of_bounds": clean["out_of_bounds"],
        "outliers_summary": out_summary,
        "high_missing_fields": clean.get("high_missing") or [],
        "field_profile": clean["field_profile"],
        "header_changes": clean["header_changes"],
        "qc_rules": dictionary.get("qc_rules") or [],
        "dictionary_notes": dictionary.get("notes") or [],
        "db_profile": db_profile,
        "sql_query": sql_info or None,
        "note": "清洗只做缺失状态登记/重复登记/单位与物理域校验/分类标签规范化；缺失不插补、异常只标记不删除不改值",
    }
    _art_names = [] if False else ["clean_table.csv", "change_log.csv", "dropped_rows.csv",
                 "missing_states.csv", "field_profile.csv", "outlier_flags.csv",
                 "descriptive_stats.csv", "assumption_checks.csv", "stats_results.json",
                 "missing_states.json", "supplementary.json", "figures.json", "chart_selection.json",
                 "analysis_report.md", "usage.md", "verification.json", "run_manifest.json",
                 "result.json"]
    for _cand in ("correlation_matrix.csv", "supplementary_simple_models.csv", "group_outcomes.csv",
                  "regression_coefficients.csv", "db_profile.json", "sql_evidence.json"):
        if os.path.isfile(os.path.join(out, _cand)):
            _art_names.append(_cand)
    for _fg in fig_info.get("figures") or []:
        _art_names.append(_fg["file"])
    values = {
        "case_id": base_result["case_id"],
        "status": status,
        "summary": interpretation.split("\n")[0] if interpretation else "",
        "conclusion": interpretation.split("\n")[0] if interpretation else "",
        "descriptive": descriptive,
        "method": {
            "design": design.get("type"),
            "design_detail": design,
            "name": analysis.get("test_name"),
            "test_name": analysis.get("test_name"),
            "test": analysis.get("test"),
            "label": analysis.get("method_label"),
            "method_label": analysis.get("method_label"),
            "rationale": design.get("rationale"),
            "selection_basis": "根据数据分布（正态性/方差齐性检验）、样本量与设计结构按预先规定规则自动选择；"
                               "同时报告敏感性对照，不反复换方法凑显著",
            "assumptions": analysis.get("assumptions"),
            "alpha": sc.ALPHA,
            "multiple_comparison": analysis.get("multiple_comparison"),
            "posthoc": analysis.get("posthoc"),
            "sensitivity": analysis.get("sensitivity"),
        },
        "effect_size": analysis.get("effect_size") or {},
        "confidence_interval": analysis.get("confidence_interval") or {},
        "interpretation": interpretation,
        "results": {
            "test": analysis.get("test"),
            "effect_size": analysis.get("effect_size"),
            "confidence_interval": analysis.get("confidence_interval"),
            "sensitivity": analysis.get("sensitivity"),
            "posthoc": analysis.get("posthoc"),
            "warnings": analysis.get("warnings"),
            "coefficients": analysis.get("coefficients"),
        },
        "descriptive_stats": descriptive,
        "cleaned_table": "clean_table.csv",
        "changes": clean["change_log"],
        "dropped_rows_count": len(clean["dropped_rows"]),
        "row_accounting": clean["row_accounting"],
        "missing_summary": missing_summary,
        "outliers": out_summary,
        "outlier_flags": outlier_flags,
        "sample_size": int(_n_eff) if _n_eff is not None else clean["row_accounting"]["kept_rows"],
        "n_total": int(_n_eff) if _n_eff is not None else clean["row_accounting"]["kept_rows"],
        "p_value": _test.get("p_value"),
        "test_statistic": _test.get("statistic"),
        "test_name": analysis.get("test_name"),
        "method_name": analysis.get("method_label"),
        "effect_size_value": _eff.get("value"),
        "effect_size_lower": _eff.get("ci_lower"),
        "effect_size_upper": _eff.get("ci_upper"),
        "coefficients": analysis.get("coefficients"),
        "regression_coefficients": analysis.get("coefficients"),
        "f_statistic": _test.get("statistic") if analysis.get("test_name") in ("multiple_linear_regression",) else None,
        "correlation_coefficient": _eff.get("value") if analysis.get("design") == "correlation" else None,
        "r_squared": _eff.get("r_squared") if isinstance(_eff, dict) else None,
        "ci_lower": _ci.get("lower"),
        "ci_upper": _ci.get("upper"),
        "ci_level": _ci.get("level", 0.95),
        "data_quality": data_quality,
        "cleaning_summary": {"row_accounting": clean["row_accounting"],
                             "n_change_log": len(clean["change_log"]),
                             "n_dropped_rows": len(clean["dropped_rows"]),
                             "n_missing_cells": len(clean["missing_cells"]),
                             "n_outliers_flagged": out_summary.get("n_flagged", 0),
                             "n_out_of_bounds": len(clean["out_of_bounds"])},
        "supplementary": supplementary,
        "visualizations": fig_info.get("figures") or [],
        "figures": fig_info.get("figures") or [],
        "chart_selection": fig_info.get("chart_selection"),
        "db_profile": db_profile,
        "sql_query": sql_info or None,
        "sources": sources,
        "uncertainty": uncertainty,
        "limitations": "观察性数据不能作因果推断；独立性为设计假设；显著不证明原假设为真；"
                       "小样本/非随机缺失/未测混杂会使结论不适用，需人工确认。",
        "random_seed": sc.SEED,
        "seed": sc.SEED,
        "environment": env,
        "package_versions": env,
        "code_manifest": code_manifest,
        "reproducibility": {"random_seed": sc.SEED, "alpha": sc.ALPHA,
                            "environment": env, "code_manifest": code_manifest,
                            "determinism": "同输入、同种子、同代码第二遍运行逐字节一致",
                            "verification": "verification.json（独立复核）"},
        "artifacts": _art_names,
    }
    write_json(os.path.join(work, "values.json"), values)

    # 运行清单（确定性：不含时间戳）
    files_meta = []
    _manifest_rel = ["clean_table.csv", "change_log.csv", "dropped_rows.csv", "missing_states.csv",
                     "field_profile.csv", "outlier_flags.csv", "descriptive_stats.csv",
                     "assumption_checks.csv", "stats_results.json", "supplementary.json",
                     "figures.json", "chart_selection.json",
                     "correlation_matrix.csv", "supplementary_simple_models.csv",
                     "group_outcomes.csv", "regression_coefficients.csv",
                     "db_profile.json", "sql_evidence.json"] + \
                    [f["file"] for f in (fig_info.get("figures") or [])]
    for rel in _manifest_rel:
        p = os.path.join(out, rel)
        if os.path.isfile(p):
            files_meta.append({"path": rel, "sha256": sha256(p), "bytes": os.path.getsize(p)})
    write_json(os.path.join(out, "run_manifest.json"), {
        "case_id": base_result["case_id"], "random_seed": sc.SEED, "alpha": sc.ALPHA,
        "environment": env, "code_manifest": code_manifest,
        "inputs": [{"rel": f["rel"], "sha256": f["sha256"], "bytes": f["bytes"]} for f in disc["files"]],
        "outputs": files_meta,
        "input_hashes": {"table": clean["meta"].get("sha256"),
                         "dictionary": sha256(dictionary["raw_path"]) if dictionary.get("raw_path") and os.path.isfile(dictionary["raw_path"]) else None},
    })

    # 先写初步 result.json，再独立复核 → 再定稿
    tmp_case = case_path if os.path.isfile(case_path) else os.path.join(work, "case.json")
    if not os.path.isfile(tmp_case):
        write_json(tmp_case, {"case_id": base_result["case_id"], "output_contract": {}})
    align_contract.align(tmp_case, os.path.join(work, "values.json"), os.path.join(out, "result.json"),
                         [a for a in values["artifacts"]], os.path.join(work, "_contract_report.json"))
    verification = verify_stats.verify(out, work)
    values["verification"] = {"all_pass": verification["all_pass"], "n_pass": verification["n_pass"],
                              "n_total": verification["n_total"]}
    # 复核不过或无有效推断 → 诚实降级 partial/failed
    if not verification["all_pass"]:
        values["status"] = "partial" if values["status"] == "success" else values["status"]
        uncertainty2 = build_uncertainty(clean, design, analysis, dictionary, verification)
        values["uncertainty"] = uncertainty2
        values["interpretation"] = interpretation  # 解释保持，不伪造复核通过
    write_json(os.path.join(work, "values.json"), values)

    report = build_report(clean, design, analysis, descriptive, dictionary,
                          values["interpretation"], values["uncertainty"], table_rel,
                          contract_fields, env, supplementary, fig_info)
    write_text(os.path.join(out, "analysis_report.md"), report)
    write_text(os.path.join(out, "usage.md"), build_usage(env, design, analysis, values["status"]))
    # 补 report/usage 的哈希进 manifest
    rm = json.load(open(os.path.join(out, "run_manifest.json"), encoding="utf-8"))
    for rel in ("analysis_report.md", "usage.md"):
        p = os.path.join(out, rel)
        rm["outputs"].append({"path": rel, "sha256": sha256(p), "bytes": os.path.getsize(p)})
    write_json(os.path.join(out, "run_manifest.json"), rm)

    # 定稿 result.json（带 verification 摘要与最终 status）
    final, crep = align_contract.align(tmp_case, os.path.join(work, "values.json"),
                                       os.path.join(out, "result.json"),
                                       [a for a in values["artifacts"]],
                                       os.path.join(work, "_contract_report.json"))
    # 最终 result.json 与契约核对
    final_status = final.get("status")
    write_json(os.path.join(work, "summary.json"), {
        "case_id": base_result["case_id"], "status": final_status,
        "design": design.get("type"), "test": analysis.get("test_name"),
        "verification_all_pass": verification["all_pass"],
        "verification": f"{verification['n_pass']}/{verification['n_total']}",
        "contract_fields": contract_fields,
        "contract_defaulted": crep.get("defaulted_by_type"),
        "contract_missing": crep.get("missing"),
        "row_accounting": clean["row_accounting"],
    })
    return {"status": final_status, "design": design.get("type"), "test": analysis.get("test_name"),
            "verification": verification, "contract_report": crep}


def main():
    ap = argparse.ArgumentParser(description="Q2 统计分析与结果解读 · 端到端运行")
    ap.add_argument("--input", default="/input")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--spec", default=None, help="显式设计 JSON（type/group_col/value_col/x/y）")
    ap.add_argument("--duplicate-policy", choices=["drop_exact", "flag_only"], default="drop_exact")
    ap.add_argument("--set", nargs="*", default=[], metavar="ROLE=REL", help="手动指定角色，如 table=Table_2.csv")
    ap.add_argument("--no-repeat", action="store_true", help="跳过第二遍确定性复跑比对")
    a = ap.parse_args()

    overrides = {}
    for kv in a.set:
        if "=" in kv:
            k, v = kv.split("=", 1)
            overrides[k.strip()] = v.strip()
    res = run_pipeline(a.input, a.work, a.out, a.spec, overrides, a.duplicate_policy)
    print(f"[Q2] status={res.get('status')} design={res.get('design')} test={res.get('test')}")
    ver = res.get("verification")
    if ver:
        print(f"[Q2] 独立复核 {ver['n_pass']}/{ver['n_total']} all_pass={ver['all_pass']}")
        for c in ver["checks"]:
            if not c["pass"]:
                print(f"     FAIL {c['id']}: {c['detail']}")
    ra = (res.get("contract_report") or {})
    if ra:
        print(f"[Q2] 契约字段 {len(ra.get('contract_fields') or {})}，"
              f"默认 {ra.get('defaulted_by_type')}，缺失 {ra.get('missing')}")

    # 第二遍复跑：逐字节比对（确定性证据）
    if not a.no_repeat and res.get("status") != "failed":
        rep_work = os.path.join(a.work, "_repeat_work")
        rep_out = os.path.join(a.work, "_repeat_out")
        for d in (rep_work, rep_out):
            if os.path.isdir(d):
                shutil.rmtree(d)
        res2 = run_pipeline(a.input, rep_work, rep_out, a.spec, overrides, a.duplicate_policy)
        keys = ["clean_table.csv", "change_log.csv", "dropped_rows.csv", "missing_states.csv",
                "field_profile.csv", "outlier_flags.csv", "descriptive_stats.csv",
                "assumption_checks.csv", "stats_results.json", "supplementary.json",
                "figures.json", "chart_selection.json", "analysis_report.md", "usage.md", "result.json"]
        for _cand in ("correlation_matrix.csv", "supplementary_simple_models.csv", "group_outcomes.csv",
                      "regression_coefficients.csv", "db_profile.json"):
            if os.path.isfile(os.path.join(a.out, _cand)):
                keys.append(_cand)
        # 图文件动态加入逐字节比对
        try:
            _figj = json.load(open(os.path.join(a.out, "figures.json"), encoding="utf-8"))
            keys += [f["file"] for f in (_figj.get("figures") or [])]
        except Exception:
            pass
        keys = tuple(keys)
        same, diff = True, []
        for k in keys:
            p1, p2 = os.path.join(a.out, k), os.path.join(rep_out, k)
            if os.path.isfile(p1) and os.path.isfile(p2):
                if sha256(p1) != sha256(p2):
                    same = False
                    diff.append(k)
        det = {"determinism_pass": same, "compared_files": list(keys), "differing_files": diff,
               "rule": "同输入、同种子、同代码第二遍运行逐字节一致"}
        write_json(os.path.join(a.work, "determinism.json"), det)
        print(f"[Q2] 第二遍复跑逐字节一致: {same}" + (f"；差异 {diff}" if diff else ""))
        if not same and os.path.isfile(os.path.join(a.out, "result.json")):
            # 不确定 → 降级 partial
            rj = json.load(open(os.path.join(a.out, "result.json"), encoding="utf-8"))
            if rj.get("status") == "success":
                rj["status"] = "partial"
                rj["determinism"] = det
                write_json(os.path.join(a.out, "result.json"), rj)


if __name__ == "__main__":
    main()

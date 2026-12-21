#!/usr/bin/env python3
"""run_analysis -- 多步骤科研数据分析编排入口。

用法：
    python scripts/run_analysis.py --input /input --output /app/output --work /app/work

阶段（每一步都有检查点，失败登记后以降级模式继续并如实降级）：
    S1 装载案例      case.json + task.md + 材料发现
    S2 读入          CSV/JSON/SQLite，编码/分隔符/类型推断/哈希
    S3 字段对齐      规范化、同义词映射、单位、目标/分组推断、跨表对齐
    S4 清洗          9 条优先级规则 + 行数守恒账本
    S5 统计          描述统计 + 前提校验 + 检验选择 + 效应量 + Holm 校正
    S6 可视化        选型理由 + SVG（+可选 PNG）
    S7 报告          数字登记簿回填 + 数字索引
    S8 自检          mda_verify 八项检查
    S9 落盘          manifest + result.json（含 output_contract 字段）

退出码：0 = 已写出 result.json（含 partial/blocked，状态在文件里如实标注）；
        1 = 在写出 result.json 之前就崩溃（几乎只在磁盘不可写时发生）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import mda_audit
import mda_case
import mda_clean
import mda_guard
import mda_io
import mda_manifest
import mda_report
import mda_schema
import mda_stats
import mda_verify
import mda_viz

MAX_COMPARISONS = 12
MAX_DESCRIPTIVE = 24
MAX_CORR_COLS = 10


def log(msg: str, lines: List[str]) -> None:
    stamp = time.strftime("%H:%M:%S")
    line = f"[{stamp}] {msg}"
    print(line)
    lines.append(line)


# --------------------------------------------------------------------------- #
# 写产物的小工具
# --------------------------------------------------------------------------- #
def write_cleaned_csv(path: str, columns: List[str], rows: List[dict]) -> None:
    import csv
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        wr = csv.writer(fh, lineterminator="\n")
        wr.writerow(columns)
        for r in rows:
            out = []
            for c in columns:
                v = r.get(c)
                if v is None:
                    out.append("")
                elif isinstance(v, float):
                    out.append(repr(v))
                else:
                    out.append(str(v))
            wr.writerow(out)


def json_default(o):
    if isinstance(o, float) and (o != o or o in (float("inf"), float("-inf"))):
        return None
    return str(o)


def _pick_main_table(tables, case: dict):
    """选主表：primary 声明 > 显式声明 > SQLite > 行数/列数；说明类文件降权。

    修复"按 n_rows 取最大"会把 readme/notes/附送 CSV 当主表的问题，同时不改变
    单表/同源表的选择顺序。
    """
    specs = {}
    for spec in case.get("datasets") or []:
        p = spec.get("path")
        if p:
            specs[os.path.normcase(os.path.abspath(p))] = spec

    def key(t):
        spec = specs.get(os.path.normcase(os.path.abspath(t.path or "")), {})
        role = str(spec.get("role") or "").strip().lower()
        score = 0.0
        if role in ("primary", "main", "target", "主表", "主要", "核心"):
            score += 1000.0
        elif spec.get("declared"):
            score += 500.0
        if t.source_kind == "sqlite":
            score += 200.0
        if mda_io.is_documentation_file(t.path or ""):
            score -= 2000.0
        score += min(t.n_rows, 200000) * 0.01
        score += min(t.n_cols, 100) * 0.5
        return score

    return max(tables, key=key)


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def run(input_dir: str, output_dir: str, work_dir: str,
        strict: bool = False, make_png: bool = True) -> dict:
    t0 = time.time()
    stage_times: Dict[str, float] = {}
    logs: List[str] = []
    guard = mda_guard.Guard()
    ledger = mda_audit.RowLedger()
    ckpt = mda_audit.CheckpointManager(os.path.join(work_dir, "checkpoints"))
    results_dir = os.path.join(output_dir, "results")
    figures_dir = os.path.join(output_dir, "figures")
    evidence_dir = os.path.join(output_dir, "evidence")
    for d in (output_dir, results_dir, figures_dir, evidence_dir, work_dir):
        try:
            os.makedirs(d, exist_ok=True)
        except OSError as exc:
            guard.record("permission_denied", f"无法创建目录 {d}: {exc}",
                         detail={"error": str(exc)})

    pre = mda_guard.preflight_output(output_dir, guard)
    log(f"产物目录 {output_dir} 可写={pre['writable']}", logs)

    ctx: Dict[str, Any] = {
        "case_id": "unknown", "status": "failed", "anomalies": [], "charts": [],
        "limitations": [], "n_final_rows": 0, "n_final_cols": 0,
        "cleaned_rel": "results/cleaned.csv", "rules": [], "columns_dropped": [],
        "plan": {}, "stats": {}, "table_summaries": [], "main_table_name": None,
        "numbers": mda_report.NumberRegistry(), "ledger": ledger.to_dict(),
        "manifest": {}, "primary_comparison": None, "title": None,
        "contract_status": "",
    }

    # ------------------- S1 装载 ------------------- #
    ts = time.time()
    case = mda_case.load_case(input_dir)
    ctx["case_id"] = case["case_id"]
    ctx["title"] = case["case_id"]
    for w in case["warnings"]:
        low = w.lower()
        is_contract = ("契约" in w) or ("output_contract" in low) or ("contract" in low)
        is_missing_file = ("不存在" in w or "缺失" in w) and ("数据文件" in w or "case.json" in low)
        kind = ("contract_absent" if is_contract else
                "missing_input" if is_missing_file else "informational")
        guard.record(kind, w, stage="S1")
    log(f"S1 案例 {case['case_id']}：数据源 {len(case['datasets'])} 个，"
        f"契约字段 {len(case['contract']['required_fields'])} 个，"
        f"task.md={'有' if case['task_md_present'] else '无'}", logs)
    ckpt.save("S1_case", {"case_id": case["case_id"],
                          "datasets": [d["path"] for d in case["datasets"]],
                          "required_fields": case["contract"]["required_fields"]})
    stage_times["S1_load"] = time.time() - ts

    # ------------------- S2 读入 ------------------- #
    ts = time.time()
    tables = []
    dataset_records = []
    input_paths = []
    for spec in case["datasets"]:
        p = spec["path"]
        input_paths.append(p)
        try:
            tbl = mda_io.load_any(p, spec={"table": spec.get("table"),
                                           "query": spec.get("query"),
                                           "name": spec.get("declared_name"),
                                           "delimiter": spec.get("delimiter"),
                                           "header": spec.get("header")})
            tables.append(tbl)
            dataset_records.append({
                "name": tbl.name, "path": p, "declared": spec.get("declared", False),
                "source_kind": tbl.source_kind, "rows": tbl.n_rows, "cols": tbl.n_cols,
                "encoding": tbl.encoding, "delimiter": tbl.delimiter,
                "sha256": (tbl.evidence or {}).get("sha256"),
                "bytes": (tbl.evidence or {}).get("bytes"),
                "status": "ok",
                "notes": tbl.notes,
                "read_issues": (tbl.evidence or {}).get("read_issues", []),
            })
            log(f"S2 读入 {os.path.basename(p)}：{tbl.n_rows} 行 × {tbl.n_cols} 列，"
                f"编码 {tbl.encoding}", logs)
            if tbl.encoding and tbl.encoding not in ("utf-8", "utf-8-sig"):
                guard.record("encoding_fallback",
                             f"{os.path.basename(p)} 不是 UTF-8，已按编码链回退为 "
                             f"{tbl.encoding} 解码（原始字节哈希已记录，可复核）",
                             stage="S2",
                             detail={"file": os.path.basename(p),
                                     "encoding_used": tbl.encoding})
            if getattr(tbl, "skipped_preamble", 0):
                guard.record(
                    "preamble_skipped",
                    f"{os.path.basename(p)} 跳过 {tbl.skipped_preamble} 行前导说明/注释后"
                    f"定位表头（第 {tbl.header_line_no} 行）；跳过行数与行号已登记，原文件未改动",
                    stage="S2",
                    detail={"file": os.path.basename(p),
                            "skipped_lines": tbl.skipped_preamble,
                            "header_line_no": tbl.header_line_no})
            mda_guard.detect_type_issues(tbl, guard)
            for iss in (tbl.evidence or {}).get("read_issues", []):
                if iss.get("type") == "duplicate_column_name":
                    guard.record("duplicate_column_name", iss.get("message", ""),
                                 column=iss.get("renamed_to"), stage="S2",
                                 detail=iss)
        except mda_io.SourceError as exc:
            guard.from_error(exc, stage="S2")
            dataset_records.append({
                "name": os.path.basename(p), "path": p,
                "declared": spec.get("declared", False),
                "status": "failed", "error": exc.as_dict(),
                "rows": 0, "cols": 0,
            })
            log(f"S2 读入失败 {os.path.basename(p)}：{exc.kind} - {exc.message}", logs)
        except Exception as exc:  # 任何未预期异常也不许吞
            guard.record("unexpected_error", f"{type(exc).__name__}: {exc}",
                         stage="S2", detail={"path": p})
            dataset_records.append({"name": os.path.basename(p), "path": p,
                                    "status": "failed",
                                    "error": {"type": "unexpected_error",
                                              "message": str(exc)}})
            log(f"S2 未预期异常 {os.path.basename(p)}：{exc}", logs)
    stage_times["S2_ingest"] = time.time() - ts

    if not tables:
        guard.record("empty_table",
                     "没有任何数据源可用，无法进入分析阶段（不生成编造数据）",
                     stage="S2",
                     detail={"attempted": [d["path"] for d in dataset_records]})
        ctx["status"] = "blocked"
        return finalize(ctx, case, guard, ledger, ckpt, output_dir, results_dir,
                        figures_dir, evidence_dir, work_dir, input_paths, logs,
                        stage_times, t0, dataset_records)

    # 主表：优先显式 primary > 显式声明 > SQLite > 行数/列数；说明/元数据文件降权
    main = _pick_main_table(tables, case)
    ctx["main_table_name"] = main.name
    ctx["main_table_path"] = main.path
    ctx["main_selection"] = {
        "name": main.name, "path": main.path, "source_kind": main.source_kind,
        "rows": main.n_rows, "cols": main.n_cols,
        "reason": ("按 primary 声明 > 显式声明 > SQLite > 行数/列数评分选择；"
                   "readme/task/notes 等说明文件不作为主表"),
    }
    ctx["table_summaries"] = [dict(t.summary(), evidence=(t.evidence or {}))
                              for t in tables]
    mda_guard.detect_type_issues(main, guard)

    # ------------------- S3 字段对齐 ------------------- #
    ts = time.time()
    try:
        declared_target = None
        declared_groups: List[str] = []
        for spec in case["datasets"]:
            if spec.get("path") == main.path:
                declared_target = spec.get("target") or declared_target
                g = spec.get("group_by")
                if isinstance(g, str):
                    declared_groups = [g]
                elif isinstance(g, list):
                    declared_groups = list(g)
        if not declared_target:
            dt = case["constraints"].get("target") if isinstance(case["constraints"], dict) else None
            declared_target = dt if isinstance(dt, str) else None
        plan = mda_schema.infer_analysis_plan(main, declared_target, declared_groups,
                                              task_text=case["task_text"])
        # 任务说明点名了哪些列？优先按它来定目标/分组，比"猜最后一列"更贴近意图
        focus = list(plan.get("task_focus") or
                     mda_schema.focus_columns(case["task_text"], main))
        plan["task_focus"] = focus
        group_names = set(plan.get("groups") or [])
        numeric_focus = [f for f in focus if main.column(f) and
                         main.column(f).kind == "numeric" and not _is_identifier(f)
                         and f not in group_names]
        text_focus = [f for f in focus if main.column(f) and
                      main.column(f).kind == "text"]
        if plan.get("target_method") != "declared" and numeric_focus:
            plan["target"] = numeric_focus[0]
            plan["target_method"] = "task_text"
            plan["target_confidence"] = 0.9
        if not plan.get("groups") and not declared_groups:
            cand = [g for g in text_focus
                    if 2 <= main.column(g).n_distinct <= 12][:1]
            if cand:
                plan["groups"] = cand
                plan["group_method"] = "task_focus"
        # 分组列默认不能同时充当目标（显式声明的 target 除外）
        if plan.get("target") in (plan.get("groups") or []) \
                and plan.get("target_method") != "declared":
            alt = [c["column"] for c in plan.get("target_candidates", [])
                   if c["column"] not in plan["groups"]]
            if alt:
                plan["target"] = alt[0]
                plan["target_method"] = "inferred"
                plan["target_confidence"] = 0.7
            else:
                alt_num = [c.name for c in main.columns if c.kind == "numeric"
                           and c.name not in plan["groups"]]
                if alt_num:
                    plan["target"] = alt_num[-1]
                    plan["target_method"] = "fallback_last_numeric"
                    plan["target_confidence"] = 0.4
        required = case["contract"]["required_fields"]
        # case 若用 task/constraints 点名了必需列，就在这里做列缺失检测与同义救援
        required_columns = []
        if isinstance(case["constraints"], dict):
            rc = case["constraints"].get("required_columns")
            if isinstance(rc, list):
                required_columns = [x for x in rc if isinstance(x, str)]
        ctx["column_check"] = (mda_guard.detect_missing_columns(main, required_columns, guard)
                               if required_columns else
                               {"present": main.names(), "missing": [], "rescued": {}})
        ctx["plan"] = plan
        ctx["alignment"] = mda_schema.reconcile_tables(tables)
        ctx["field_dictionary"] = mda_schema.build_field_dictionary(main)
        for t in tables:
            if t is not main:
                ctx.setdefault("aux_field_dictionaries", []).append(
                    {"table": t.name,
                     "fields": mda_schema.build_field_dictionary(t, "secondary")})
        log(f"S3 字段对齐：目标列 {plan['target']}（{plan['target_method']}），"
            f"分组列 {plan['groups']}，数值列 {len(plan['numeric_columns'])} 个", logs)
        ckpt.save("S3_schema", {"plan": plan, "n_fields": len(ctx["field_dictionary"])})
    except Exception as exc:
        ev = ckpt.fail("S3_schema", exc)
        guard.record("unexpected_error", f"S3 字段对齐失败: {exc}", stage="S3",
                     detail={"traceback": ev.get("traceback_tail")})
        ctx["plan"] = {"target": None, "groups": [], "numeric_columns": [],
                       "text_columns": [], "target_method": "none",
                       "target_confidence": 0.0}
        ctx["field_dictionary"] = []
    stage_times["S3_schema"] = time.time() - ts

    # ------------------- S4 清洗 ------------------- #
    ts = time.time()
    cleaned = {"rows": main.rows, "columns": main.columns, "rules": [],
               "columns_dropped": [], "anomalies": [], "flags": [],
               "outliers": {}, "impute": {}, "residual_missing": {}}
    domain = (case["constraints"].get("domain_rules")
              if isinstance(case["constraints"], dict) else None) or {}
    cfg = {}
    if isinstance(case["constraints"], dict):
        for k in ("duplicate_policy", "missing_target", "missing_group",
                  "max_missing_column_rate", "numeric_impute", "outlier_action",
                  "outlier_iqr_k", "outlier_mad_z"):
            if k in case["constraints"]:
                cfg[k] = case["constraints"][k]
        if "domain_rules" in case["constraints"]:
            domain = case["constraints"]["domain_rules"]
    cfg["domain_rules"] = domain
    key_cols = []
    if isinstance(case["constraints"], dict):
        kc = case["constraints"].get("key_columns")
        if isinstance(kc, list):
            key_cols = [x for x in kc if isinstance(x, str)]
    ctx["outlier_action"] = cfg.get("outlier_action", "flag")
    try:
        cleaner = mda_clean.Cleaner(cfg, target=ctx["plan"].get("target"),
                                    groups=ctx["plan"].get("groups"),
                                    key_columns=key_cols)
        cleaned = cleaner.run(main, ledger)
        for an in cleaned.get("anomalies", []):
            guard.record(an.get("type", "cleaning_issue"), an.get("message", ""),
                         column=an.get("column"), stage="S4",
                         detail=an.get("detail") or an.get("examples"))
        log(f"S4 清洗完成：{main.n_rows} → {len(cleaned['rows'])} 行，"
            f"规则 {len(cleaned['rules'])} 条，丢弃 {ledger.total_dropped()} 行", logs)
        ckpt.save("S4_clean", {"rows": len(cleaned["rows"]),
                               "rules": len(cleaned["rules"]),
                               "dropped": ledger.total_dropped()},
                  rows=len(cleaned["rows"]))
    except Exception as exc:
        ev = ckpt.fail("S4_clean", exc)
        guard.record("unexpected_error", f"S4 清洗失败: {exc}", stage="S4",
                     detail={"traceback": ev.get("traceback_tail")})
    stage_times["S4_clean"] = time.time() - ts

    rows = cleaned["rows"]
    columns = cleaned["columns"]
    # 没有类别分组列时，尝试构造一个显式派生的分层分组（不改变原始列）
    if rows and not [g for g in (ctx["plan"].get("groups") or []) if g in [c.name for c in columns]]:
        try:
            derived = derive_group(rows, columns, ctx["plan"].get("target"), guard,
                                   cleaned["rules"])
            if derived:
                ctx["plan"]["groups"] = [derived["column"]]
                ctx["plan"]["derived_group"] = derived
                ctx["field_dictionary"].append({
                    "field": derived["column"], "raw_name": derived["column"],
                    "semantic_key": None, "kind": "text", "unit": None,
                    "derived_type": "string", "declared_type": None,
                    "value_range": None,
                    "n_distinct": derived["n_levels"],
                    "missing": 0, "missing_rate": 0.0, "coerce_fail": 0,
                    "examples": [], "derived": True,
                    "derivation": {"source": derived["source"],
                                   "scheme": derived["scheme"],
                                   "bounds": derived["bounds"]},
                    "source": {"table": main.name, "path": main.path,
                               "column_position": None, "role": "derived"},
                })
                log(f"S4 派生分组列 {derived['column']}（源 {derived['source']}，"
                    f"{derived['scheme']}，{derived['n_levels']} 水平）", logs)
        except Exception as exc:
            guard.record("unexpected_error", f"派生分组失败: {exc}", stage="S4")
    col_names = [c.name for c in columns]
    ctx["col_names"] = col_names
    ctx["n_final_rows"] = len(rows)
    ctx["n_final_cols"] = len(col_names)
    ctx["rules"] = cleaned["rules"]
    ctx["columns_dropped"] = cleaned["columns_dropped"]
    ctx["ledger"] = ledger.to_dict()

    if rows:
        try:
            write_cleaned_csv(os.path.join(results_dir, "cleaned.csv"), col_names, rows)
            log(f"S4 已写出 results/cleaned.csv（{len(rows)} 行 × {len(col_names)} 列）", logs)
        except OSError as exc:
            guard.record("permission_denied", f"清洗表写出失败: {exc}", stage="S4")
    else:
        guard.record("empty_table", "清洗后没有任何行，后续统计与图表不适用",
                     stage="S4")

    # ------------------- S5 统计 ------------------- #
    ts = time.time()
    stats: Dict[str, Any] = {"descriptive": {}, "comparisons": [], "correlation": {}}
    if rows:
        groups = [g for g in ctx["plan"].get("groups", []) if g in col_names]
        numeric_cols = [c for c in col_names if main.column(c) and
                        main.column(c).kind == "numeric" and not _is_identifier(c)
                        and c not in groups]
        for c in numeric_cols[:MAX_DESCRIPTIVE]:
            stats["descriptive"][c] = mda_stats.describe([r.get(c) for r in rows])
        targets = []
        if ctx["plan"].get("target") in col_names:
            targets.append(ctx["plan"]["target"])
        for f in ctx["plan"].get("task_focus", []):
            if f in numeric_cols and f not in targets:
                targets.append(f)
        for c in numeric_cols:
            if c not in targets:
                targets.append(c)
        for g in groups[:2]:
            for c in targets[:8]:
                if len(stats["comparisons"]) >= MAX_COMPARISONS:
                    break
                if c == g:
                    continue
                try:
                    cmp = mda_stats.compare_groups(rows, c, g)
                    stats["comparisons"].append(cmp)
                    if cmp.get("p") is None:
                        guard.record(
                            "division_by_zero",
                            f"{c}×{g} 的检验不可定义：{cmp.get('reason') or cmp.get('note')}"
                            "（分母为 0 / 方差为 0，未返回 inf 冒充数值）",
                            column=c, stage="S5",
                            detail={"value": c, "group": g,
                                    "test": cmp.get("test"),
                                    "reason": cmp.get("reason") or cmp.get("note")})
                except Exception as exc:
                    guard.record("unexpected_error", f"比较 {c}×{g} 失败: {exc}",
                                 stage="S5")
        # Holm 校正（族：全部分组比较）
        ps = [cmp["p"] for cmp in stats["comparisons"] if cmp.get("p") is not None]
        if ps:
            adj = mda_stats.holm_adjust(ps)
            it = iter(adj)
            for cmp in stats["comparisons"]:
                if cmp.get("p") is not None:
                    cmp["p_holm"] = next(it)
        # 相关矩阵
        corr_cols = numeric_cols[:MAX_CORR_COLS]
        try:
            stats["correlation"] = mda_stats.correlation_matrix(rows, corr_cols)
        except Exception as exc:
            guard.record("unexpected_error", f"相关分析失败: {exc}", stage="S5")
        # 主比较：优先目标列 × 第一个分组列
        prim = None
        for cmp in stats["comparisons"]:
            if cmp.get("p") is not None and cmp["value"] == ctx["plan"].get("target"):
                prim = cmp
                break
        if prim is None:
            prim = next((c for c in stats["comparisons"] if c.get("p") is not None), None)
        ctx["primary_comparison"] = prim
        stats["cleaning"] = {"final_rows": len(rows), "final_cols": len(col_names),
                             "dropped_rows": ledger.total_dropped(),
                             "imputed": cleaned.get("impute", {}),
                             "outliers": cleaned.get("outliers", {}),
                             "outliers_flagged_iqr_total": sum(
                                 v.get("n_iqr", 0)
                                 for v in (cleaned.get("outliers") or {}).values())}
        log(f"S5 统计完成：描述统计 {len(stats['descriptive'])} 列，"
            f"分组比较 {len(stats['comparisons'])} 项，"
            f"相关 {stats['correlation'].get('n_pairs', 0)} 对", logs)
        ckpt.save("S5_stats", {"n_desc": len(stats["descriptive"]),
                               "n_cmp": len(stats["comparisons"]),
                               "primary": (prim or {}).get("value")})
    stage_times["S5_stats"] = time.time() - ts
    ctx["stats"] = stats

    # ------------------- S6 图表 ------------------- #
    ts = time.time()
    charts: List[dict] = []
    if rows:
        try:
            # 先构造清洗后视图（列=清洗后的 columns，行=清洗后的 rows），选图与渲染都基于它，
            # 避免把已被 P5/P6 丢弃的列仍选进图表。
            view = _TableView(main.name, main.path, columns, rows,
                              main.source_kind, main.evidence)
            cleaned_groups = [g for g in (ctx["plan"].get("groups") or [])
                              if g in col_names]
            cleaned_numeric = [c.name for c in columns
                               if c.kind == "numeric" and not _is_identifier(c.name)
                               and c.name not in cleaned_groups]
            specs = mda_viz.select_charts(view, ctx["plan"], cleaned_numeric,
                                          cleaned_groups)
            for spec in specs[:10]:
                rec = mda_viz.render(spec, view, figures_dir)
                rec["role"] = spec.get("role")
                if rec["status"] != "ok":
                    guard.record("chart_failed", f"图表 {spec['chart_id']} 渲染失败: "
                                 f"{rec.get('error')}", stage="S6")
                charts.append(rec)
                log(f"S6 图表 {spec['chart_id']}：{rec['status']}"
                    f"（{rec.get('engine')}）", logs)
            ckpt.save("S6_charts", {"n_charts": len(charts),
                                    "ok": sum(1 for c in charts if c["status"] == "ok")})
        except Exception as exc:
            ev = ckpt.fail("S6_charts", exc)
            guard.record("unexpected_error", f"S6 图表阶段失败: {exc}", stage="S6",
                         detail={"traceback": ev.get("traceback_tail")})
    ctx["charts"] = charts
    stage_times["S6_viz"] = time.time() - ts

    # ------------------- S7 报告 ------------------- #
    ts = time.time()
    ctx["status"] = guard.status("ok")
    ctx["manifest"] = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                       "rules_version": mda_manifest.RULES_VERSION,
                       "code_version": mda_manifest.CODE_VERSION,
                       "python": sys.version.split()[0],
                       "libraries": {"matplotlib": _lib_version("matplotlib")}}
    try:
        report_text, _ = _emit_report(ctx, case, guard, output_dir, results_dir,
                                      ledger, stats, status_override=ctx["status"])
        ctx["report_written"] = True
        reg = ctx["numbers"]
        log(f"S7 报告已写出：{len(report_text)} 字符，"
            f"{len(reg.items)} 个回填数字", logs)
        ckpt.save("S7_report", {"chars": len(report_text), "numbers": len(reg.items)})
    except Exception as exc:
        ev = ckpt.fail("S7_report", exc)
        guard.record("unexpected_error", f"S7 报告生成失败: {exc}", stage="S7",
                     detail={"traceback": ev.get("traceback_tail")})
        mda_guard.write_text(os.path.join(output_dir, "report.md"),
                             f"# 报告生成失败\n\n{type(exc).__name__}: {exc}\n\n"
                             f"其余产物仍已落盘，请查看 evidence/ 目录。\n", guard)
        ctx["report_written"] = False
    stage_times["S7_report"] = time.time() - ts

    return finalize(ctx, case, guard, ledger, ckpt, output_dir, results_dir,
                    figures_dir, evidence_dir, work_dir, input_paths, logs,
                    stage_times, t0, dataset_records, strict=strict)


class _TableView:
    """清洗后用行的视图：给 mda_viz 一个与 Table 同接口的轻量对象。"""

    def __init__(self, name, path, columns, rows, source_kind, evidence):
        self.name = name
        self.path = path
        self.columns = columns
        self.rows = rows
        self.source_kind = source_kind
        self.evidence = evidence or {}
        self.notes = []

    @property
    def n_rows(self):
        return len(self.rows)

    @property
    def n_cols(self):
        return len(self.columns)

    def column(self, name):
        for c in self.columns:
            if c.name == name:
                return c
        return None

    def names(self):
        return [c.name for c in self.columns]


def _lib_version(mod: str) -> Optional[str]:
    try:
        m = __import__(mod)
        return getattr(m, "__version__", "unknown")
    except Exception:
        return None


def _g(v: float) -> str:
    """分组标签里的数字：整数原样，其余保留 4 位有效数字。"""
    if v is None:
        return "NA"
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return f"{v:.6g}"


_ID_PAT = ("id", "sample_id", "key", "index", "no", "code", "序号", "编号",
           "样本", "样本号", "实验号", "记录号")


def _is_identifier(name: str) -> bool:
    """标识列（主键/序号）不参与统计——否则会把"编号"当成测量值算出虚假相关。"""
    low = (name or "").strip().lower()
    if low in _ID_PAT:
        return True
    return low.endswith("_id") or low.endswith("_no") or low.startswith("id_")


def derive_group(rows: List[dict], columns: List, target: Optional[str],
                 guard, rules: List[dict]) -> Optional[dict]:
    """没有类别分组列时，用数值列构造**显式的**分层分组。

    只用于"分层比较"，原列保留不动；分箱边界、依据与生成规则全部落盘。
    这是本包对 concrete 这类"全数值表"的兜底能力——没有它，报告只能给描述统计。
    """
    from mda_stats import quantile
    import mda_io as _io
    numeric = [c for c in columns if c.kind == "numeric" and c.name != target]
    best = None
    for c in numeric:
        uv = sorted({r.get(c.name) for r in rows if isinstance(r.get(c.name), (int, float))})
        if 3 <= len(uv) <= 40 and (best is None or len(uv) < best[0]):
            best = (len(uv), c, uv)
    if best is None:
        return None
    nd, col, uv = best
    vals = [r.get(col.name) for r in rows if isinstance(r.get(col.name), (int, float))]
    name = f"{col.name}_band"
    if nd <= 4:
        mapping = {v: _g(v) for v in uv}
        bounds = uv
        scheme = "raw_levels"
    else:
        q = [quantile(vals, 0.25), quantile(vals, 0.5), quantile(vals, 0.75)]
        mapping = {}
        for v in uv:
            if v <= q[0]:
                mapping[v] = f"Q1:≤{_g(q[0])}"
            elif v <= q[1]:
                mapping[v] = f"Q2:({_g(q[0])},{_g(q[1])}]"
            elif v <= q[2]:
                mapping[v] = f"Q3:({_g(q[1])},{_g(q[2])}]"
            else:
                mapping[v] = f"Q4:>{_g(q[2])}"
        bounds = [round(x, 6) for x in q]
        scheme = "quartile_bins"
    for r in rows:
        v = r.get(col.name)
        r[name] = mapping.get(v) if isinstance(v, (int, float)) else None
    levels = len({mapping[v] for v in uv})
    newcol = _io.Column(raw_name=name, name=name, kind="text", n_total=len(rows),
                        n_distinct=levels, examples=sorted(set(mapping.values()))[:5])
    columns.append(newcol)
    rule = {
        "rule_id": "derived_group", "priority": "P11", "column": name,
        "action": "derive_column",
        "params": {"source_column": col.name, "scheme": scheme, "bounds": bounds,
                   "n_levels": levels},
        "rows_affected": len(rows),
        "rationale": ("表中没有 2–12 水平的类别列，为完成分层比较，"
                      "用数值列按四分位分箱构造派生分组列；原列保留，分箱边界随证据落盘"),
        "evidence": {"scheme": scheme, "bounds": bounds},
    }
    rules.append(rule)
    guard.record("derived_group",
                 f"无类别分组列，已用 {col.name} 派生分组列 {name}（{scheme}，"
                 f"{levels} 个水平）；该分组是派生的，报告中已标注",
                 column=name,
                 detail={"source": col.name, "bounds": bounds, "scheme": scheme},
                 handling="派生列写入清洗表与字段字典，并标注 derived；原始列不被修改")
    return {"column": name, "source": col.name, "scheme": scheme,
            "bounds": bounds, "n_levels": levels}


def _unused_lib_version(mod: str) -> Optional[str]:
    try:
        m = __import__(mod)
        return getattr(m, "__version__", "unknown")
    except Exception:
        return None


def _limitations(ctx: dict, case: dict, guard, verification: Optional[dict] = None) -> List[str]:
    lim = []
    plan = ctx.get("plan") or {}
    if plan.get("target_method") == "fallback_last_numeric":
        lim.append("未识别到明确的目标列，退回最后一个数值列；该选择不确定性较高，需人工确认")
    if plan.get("target") and plan.get("target_confidence", 0) < 1:
        lim.append(f"分析目标为自动推断（置信度 {plan.get('target_confidence')}），"
                   "若与题目意图不符，请在 case.json 的 datasets[].target 中显式声明后重跑")
    if not case["task_md_present"]:
        lim.append("未读到 task.md，任务意图只能从 case.json 与数据结构推断")
    if not case["contract"]["required_fields"]:
        lim.append("case 未提供 output_contract，已输出完整超集；若平台契约另有字段，"
                   "会在 contract.unresolved 中登记而不是编造")
    for f in ctx.get("contract_unresolved") or []:
        lim.append(f"输出契约字段 `{f}` 未能从产物解析，result.json.contract 中按 null 登记为 "
                   "unresolved（未编造填充）")
    lim.append("正态性用偏度/峰度启发式判断（无 scipy），小样本或重尾分布可能误判；"
               "已同时给出秩检验结果作为稳健对照")
    ourliers = ctx.get("stats", {}).get("cleaning", {}).get("outliers") or {}
    flagged = sum(v.get("n_iqr", 0) for v in ourliers.values())
    if flagged:
        action = ctx.get("outlier_action") or "flag"
        if action == "drop":
            lim.append(f"检出 {flagged} 个 IQR 围栏外的观测；outlier_action=drop："
                       "IQR 与 MAD 双命中的强异常行已按规则删除（逐笔记入行数守恒账本）")
        elif action == "winsorize":
            lim.append(f"检出 {flagged} 个 IQR 围栏外的观测；outlier_action=winsorize："
                       "强异常值已缩尾到围栏边界（未删行）")
        else:
            lim.append(f"检出 {flagged} 个 IQR 围栏外的观测，默认只标记不删除，"
                       "因此极端值会保留在均值与图上")
    if guard.blocking:
        lim.append("存在 blocking 级异常，部分阶段未执行；结果不完整，见 anomalies")
    elif guard.degrading:
        kinds = sorted({a["type"] for a in guard.degrading})
        lim.append("存在降级级异常（" + "、".join(kinds) + "），相关阶段按降级模式完成；"
                   "详见 anomalies 与报告第 8 节")
    if verification is not None and verification.get("ok") is False:
        failed = [c.get("check") for c in verification.get("checks", [])
                  if c.get("status") == "fail"]
        detail = "；".join(str(x) for x in failed) if failed else str(verification.get("error") or "未知")
        lim.append("回算自检未全部通过：" + detail +
                   "。status 已按最终状态降级（或保持 blocked），本报告与 summary 已重写")
    return lim


def _emit_report(ctx: dict, case: dict, guard, output_dir: str, results_dir: str,
                 ledger, stats: dict, status_override: Optional[str] = None,
                 verification: Optional[dict] = None):
    """（重新）生成 report.md 与 results/numbers.json、ledger.json、statistics.json。

    每次调用都从零重建 NumberRegistry（确定性顺序相同、编号不变），因此 S8 自检
    结论出来后可以把最终 status / anomalies / limitations 原样写回报告，不会重复编号。
    """
    reg = ctx["numbers"]
    reg.items = []
    reg._idx = 0
    if status_override is not None:
        ctx["status"] = status_override
    else:
        ctx["status"] = guard.status("ok")
    ctx["anomalies"] = guard.to_list()
    ctx["limitations"] = _limitations(ctx, case, guard, verification)
    if not ctx.get("manifest"):
        ctx["manifest"] = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                           "rules_version": mda_manifest.RULES_VERSION,
                           "code_version": mda_manifest.CODE_VERSION,
                           "python": sys.version.split()[0],
                           "libraries": {"matplotlib": _lib_version("matplotlib")}}
    ctx["contract_status"] = ctx.get("contract_status") or (
        "契约字段 " + str(len(case["contract"]["required_fields"]))
        + ("，见 result.json.contract（未解析字段会置 null 并登记）"
           if case["contract"]["required_fields"]
           else "（case 未提供契约字段清单）"))
    body = mda_report.build_report(ctx)
    body += "\n" + mda_report.build_number_index(reg)
    renderer = mda_report.Renderer(reg)
    report_text = renderer.render(body)
    unresolved = renderer.unresolved(body)
    if unresolved:
        guard.record("report_placeholder_unresolved",
                     f"报告存在未解析数字占位符: {unresolved}", stage="S7")
    ok = mda_guard.write_text(os.path.join(output_dir, "report.md"), report_text, guard)
    mda_guard.write_json(os.path.join(results_dir, "numbers.json"),
                         reg.to_dict("results/numbers.json"), guard)
    mda_guard.write_json(os.path.join(results_dir, "ledger.json"),
                         ledger.to_dict(), guard)
    mda_guard.write_json(os.path.join(results_dir, "statistics.json"),
                         stats, guard)
    return report_text, ok


def _change_records(ctx: dict, guard) -> List[dict]:
    """变更记录（题面要求：honest status / sources / uncertainty / change records）。"""
    recs: List[dict] = []
    for r in ctx.get("rules") or []:
        recs.append({"kind": "cleaning_rule", "rule_id": r.get("rule_id"),
                     "priority": r.get("priority"), "column": r.get("column"),
                     "action": r.get("action"), "rows_affected": r.get("rows_affected"),
                     "params": r.get("params"), "evidence": r.get("evidence")})
    for st in (ctx.get("ledger") or {}).get("stages", []):
        if st.get("dropped_total"):
            recs.append({"kind": "rows_dropped", "stage": st.get("stage"),
                         "n": st.get("dropped_total"), "dropped": st.get("dropped")})
    for a in guard.to_list():
        if a.get("severity") in ("degrading", "blocking"):
            recs.append({"kind": "anomaly", "type": a.get("type"),
                         "severity": a.get("severity"), "stage": a.get("stage"),
                         "column": a.get("column"), "message": a.get("message")})
    return recs


# --------------------------------------------------------------------------- #
# 收尾：manifest + result.json
# --------------------------------------------------------------------------- #
def _build_sources(dataset_records: List[dict], case: dict, ctx: dict,
                   snapshots: Optional[List[dict]] = None) -> List[dict]:
    """顶层 sources：每个输入数据源的路径、哈希、行数、列名与 SQLite 选表依据。"""
    snap_by_source = {}
    for s in (snapshots or []):
        if s.get("source"):
            snap_by_source[os.path.normcase(os.path.abspath(s["source"]))] = s
    specs = {}
    for spec in case.get("datasets") or []:
        p = spec.get("path")
        if p:
            specs[os.path.normcase(os.path.abspath(p))] = spec
    summaries = {}
    for ts in ctx.get("table_summaries") or []:
        p = ts.get("path")
        if p:
            summaries[os.path.normcase(os.path.abspath(p))] = ts
    out: List[dict] = []
    for rec in dataset_records:
        p = rec.get("path") or ""
        key = os.path.normcase(os.path.abspath(p)) if p else ""
        spec = specs.get(key, {})
        ts = summaries.get(key, {})
        item: Dict[str, Any] = {
            "name": rec.get("name"),
            "path": p,
            "source_kind": rec.get("source_kind"),
            "status": rec.get("status"),
            "declared": rec.get("declared", spec.get("declared", False)),
            "declared_role": spec.get("role"),
            "rows": rec.get("rows"),
            "cols": rec.get("cols"),
            "sha256": rec.get("sha256"),
            "bytes": rec.get("bytes"),
        }
        if rec.get("encoding"):
            item["encoding"] = rec.get("encoding")
        if rec.get("delimiter"):
            item["delimiter"] = rec.get("delimiter")
        if ts:
            item["columns"] = [c.get("name") for c in (ts.get("columns") or [])]
            if ts.get("header_line_no") is not None:
                item["header_line_no"] = ts.get("header_line_no")
            if ts.get("notes"):
                item["notes"] = ts.get("notes")
            sm = ts.get("sqlite_meta") or {}
            if sm:
                item["sqlite"] = {
                    "selected_table": sm.get("target"),
                    "tables": [t.get("name") for t in (sm.get("tables") or [])],
                    "sql": sm.get("sql"),
                    "table_selection": sm.get("table_selection"),
                }
        if spec:
            if spec.get("table"):
                item["declared_table"] = spec.get("table")
            if spec.get("query"):
                item["declared_query"] = spec.get("query")
            if spec.get("target"):
                item["declared_target"] = spec.get("target")
            if spec.get("group_by"):
                item["declared_group_by"] = spec.get("group_by")
        if rec.get("error"):
            item["error"] = rec.get("error")
        snap = snap_by_source.get(key) if key else None
        if snap:
            item["snapshot"] = snap.get("snapshot")
            if snap.get("sha256"):
                item["snapshot_sha256"] = snap.get("sha256")
        out.append(item)
    return out


def _relative_output_files(output_dir: str, extra: Sequence[str] = ()) -> List[str]:
    found = set(extra or ())
    for root, dirs, files in os.walk(output_dir):
        dirs[:] = sorted(d for d in dirs if d not in ("__pycache__", ".git"))
        for fn in sorted(files):
            if fn.startswith("."):
                continue
            p = os.path.join(root, fn)
            try:
                rel = os.path.relpath(p, output_dir).replace("\\", "/")
            except ValueError:
                continue
            found.add(rel)
    return sorted(found)


def _summarize_snapshots(snapshots: List[dict]) -> dict:
    """区分：已复制且源一致 / 未产出未核（soft） / 已复制但哈希或源不符（hard）。"""
    produced: List[dict] = []
    unavailable: List[dict] = []
    failed: List[dict] = []
    for s in snapshots or []:
        if not isinstance(s, dict):
            unavailable.append({"source": None, "snapshot": None,
                                "error": "invalid snapshot record"})
            continue
        if s.get("error") or s.get("unavailable") or not s.get("snapshot"):
            unavailable.append(s)
        elif s.get("matches_source") is not True:
            failed.append(s)
        else:
            produced.append(s)
    if failed:
        verification = "failed"
        note = f"快照哈希/源一致性校验失败（{len(failed)} 个）"
    elif not produced:
        verification = "not_verified"
        note = "快照未核（soft）"
    elif unavailable:
        verification = "not_verified"
        note = f"部分快照未产出/未核（soft，{len(unavailable)} 个）"
    else:
        verification = "verified"
        note = None
    return {"verification": verification, "note": note,
            "produced": produced, "unavailable": unavailable, "failed": failed}


def _quality_report(status: str, verification: Optional[dict], row_counts: dict,
                    anomalies: List[dict], limitations: List[str]) -> dict:
    checks = (verification or {}).get("checks") or []
    return {
        "status": status,
        "verification_ok": (verification or {}).get("ok"),
        "n_checks": len(checks),
        "n_fail": sum(1 for c in checks if c.get("status") == "fail"),
        "checks": checks,
        "row_counts": row_counts,
        "anomalies_total": len(anomalies or []),
        "anomalies_by_severity": {
            sev: sum(1 for a in (anomalies or []) if a.get("severity") == sev)
            for sev in ("blocking", "degrading", "informational")
        },
        "limitations": limitations or [],
    }


def finalize(ctx, case, guard, ledger, ckpt, output_dir, results_dir, figures_dir,
             evidence_dir, work_dir, input_paths, logs, stage_times, t0,
             dataset_records, strict: bool = False) -> dict:
    # 日志落盘
    mda_guard.write_text(os.path.join(evidence_dir, "run.log"), "\n".join(logs) + "\n", guard)
    mda_guard.write_json(os.path.join(results_dir, "datasets.json"),
                         {"datasets": dataset_records,
                          "alignment": ctx.get("alignment")}, guard)

    # 原始快照：把输入原始字节复制到 output/evidence/inputs/，供独立复核。
    # 题面明确要求"原始快照"；只有 sha256 没有快照时，输入被覆盖/移动后无法复核。
    snapshot_paths = list(dict.fromkeys(input_paths))
    input_dir = case.get("input_dir")
    if input_dir:
        for fn in ("case.json", "task.md"):
            p = os.path.join(input_dir, fn)
            if os.path.isfile(p) and p not in snapshot_paths:
                snapshot_paths.append(p)
    try:
        snapshots = mda_manifest.snapshot_inputs(snapshot_paths, output_dir)
    except Exception as exc:  # 快照未产出不得静默，也不得让主流程崩溃
        snapshots = []
        guard.record("input_snapshot_unavailable",
                     f"原始快照未产出（soft）: {type(exc).__name__}", stage="S9",
                     detail={"type": type(exc).__name__, "message": str(exc)})
    for _s in snapshots:
        if not isinstance(_s, dict):
            guard.record("input_snapshot_unavailable",
                         "原始快照未产出（soft）: 非法记录", stage="S9")
            continue
        if _s.get("error") or _s.get("unavailable") or not _s.get("snapshot"):
            # 目录不可写 / 源缺失 / 复制失败：只记 soft，不据此把分析降 partial；
            # report 的 V4 数字审计会扫异常说明，因此 message 仅放脱敏后的文件名，
            # 完整路径与错误原文留在 detail / manifest 中。
            src_name = os.path.basename(str(_s.get("source") or "input"))
            safe_name = "".join("#" if ch.isdigit() else ch for ch in src_name) or "input"
            guard.record("input_snapshot_unavailable",
                         f"原始快照未产出（soft）: {safe_name}（原因见 detail）",
                         stage="S9", detail=dict(_s))
        elif _s.get("matches_source") is not True:
            # 已复制但哈希与源不一致：真实失败，保留 degrading
            src_name = os.path.basename(str(_s.get("source") or "input"))
            guard.record("input_snapshot_failed",
                         f"原始快照哈希/源不一致: {src_name}", stage="S9",
                         detail=dict(_s))
    snapshot_summary = _summarize_snapshots(snapshots)

    # 显式产出代码清单（证据链要求"代码"）
    code = [{"path": "scripts/" + fn,
             "sha256": mda_manifest.describe_file(os.path.join(HERE, fn)).get("sha256"),
             "role": _script_role(fn)}
            for fn in sorted(os.listdir(HERE)) if fn.endswith(".py")]

    figures_rel = []
    for ch in ctx.get("charts") or []:
        files = {}
        for kind, p in (ch.get("files") or {}).items():
            try:
                files[kind] = os.path.relpath(p, output_dir).replace("\\", "/")
            except ValueError:
                files[kind] = p
        figures_rel.append({
            "chart_id": ch["chart_id"], "type": ch["type"], "title": ch["title"],
            "reason": ch["reason"], "role": ch.get("role"),
            "status": ch["status"], "engine": ch.get("engine"),
            "files": files, "meta": ch.get("meta"), "error": ch.get("error"),
        })
    ctx["figures"] = figures_rel

    status = ctx.get("status") if ctx.get("status") in ("blocked", "failed") else guard.status("ok")
    if ledger.violations:
        status = "partial" if status == "ok" else status
        guard.record("row_conservation_violation",
                     "行数守恒审计不通过：" + "；".join(v["message"] for v in ledger.violations),
                     stage="audit",
                     detail={"violations": ledger.violations})

    # 早退路径（无可用数据 / 空表）也必须产出 report.md 与 results 文件；
    # 正常路径 S7 已生成报告，不重复。
    if not ctx.get("report_written"):
        try:
            _emit_report(ctx, case, guard, output_dir, results_dir, ledger,
                         ctx.get("stats") or {}, status_override=status)
            ctx["report_written"] = True
        except Exception as exc:
            guard.record("unexpected_error", f"最小报告生成失败: {exc}", stage="S7")
            if not os.path.exists(os.path.join(output_dir, "report.md")):
                mda_guard.write_text(
                    os.path.join(output_dir, "report.md"),
                    f"# 分析报告：{ctx.get('case_id')}\n\n- 运行状态：**{status}**\n\n"
                    f"数据不可用或为空，未能生成报告正文"
                    f"（{type(exc).__name__}: {exc}）。\n", guard)

    # 自检会在 result.json 落盘之后跑（V1/V6 需要它存在），因此先写一份初始 result.json
    verification: Dict[str, Any] = {"ok": None, "checks": [],
                                    "note": "自检将在 result.json 落盘后执行并回填"}
    summary = _summary(ctx, status)
    row_counts = {
        "input_rows": (ledger.stages[0]["rows_in"] if ledger.stages else 0),
        "output_rows": ctx.get("n_final_rows"),
        "dropped_rows": ledger.total_dropped(),
        "conserved": ledger.conserved,
        "ledger_stages": len(ledger.stages),
    }
    sources = _build_sources(dataset_records, case, ctx, snapshots)
    manifest_input_paths = list(snapshot_paths) if snapshot_paths else list(input_paths)
    output_files = _relative_output_files(output_dir, extra=("result.json",))
    anomalies_now = guard.to_list()
    quality_report = _quality_report(status, verification, row_counts,
                                     anomalies_now, ctx.get("limitations") or [])
    result = {
        "case_id": ctx.get("case_id"),
        "status": status,
        "schema": mda_manifest.SCHEMA_VERSION,
        "summary": summary,
        "analysis_goal": {
            "target": (ctx.get("plan") or {}).get("target"),
            "target_method": (ctx.get("plan") or {}).get("target_method"),
            "target_confidence": (ctx.get("plan") or {}).get("target_confidence"),
            "groups": (ctx.get("plan") or {}).get("groups"),
            "group_method": (ctx.get("plan") or {}).get("group_method"),
            "task_focus": (ctx.get("plan") or {}).get("task_focus", []),
            "main_table": ctx.get("main_table_name"),
            "candidates": (ctx.get("plan") or {}).get("target_candidates", [])[:5],
        },
        "input": {
            "dir": case["input_dir"],
            "case_json_present": bool(case.get("case_json")),
            "task_md_present": case["task_md_present"],
            "datasets": dataset_records,
            "snapshots": snapshots,
            "warnings": case["warnings"],
        },
        "datasets": dataset_records,
        "sources": sources,
        "raw_snapshot": {
            "dir": ("evidence/inputs" if snapshot_summary["produced"] else None),
            "n_files": len(snapshot_summary["produced"]),
            "n_attempted": len(snapshots),
            "all_match_source": bool(snapshot_summary["produced"])
            and not snapshot_summary["failed"]
            and not snapshot_summary["unavailable"],
            "verification": snapshot_summary["verification"],
            "note": snapshot_summary["note"],
            "files": snapshots,
        },
        "cleaned_table": {
            "path": ctx.get("cleaned_rel"),
            "rows": ctx.get("n_final_rows"),
            "columns": ctx.get("col_names") or [],
            "n_columns": ctx.get("n_final_cols"),
            "rules_applied": len(ctx.get("rules") or []),
            "dropped_columns": ctx.get("columns_dropped"),
        },
        "statistics": ctx.get("stats") or {},
        "figures": figures_rel,
        "output_files": output_files,
        "artifacts": output_files,
        "quality_report": quality_report,
        "report": {"path": "report.md",
                   "numbers_path": "results/numbers.json",
                   "n_numbers": len((ctx.get("numbers") or
                                     mda_report.NumberRegistry()).items)},
        "code": code,
        "rules": ctx.get("rules") or [],
        "log": "evidence/run.log",
        "evidence": {
            "manifest": "evidence/manifest.json",
            "input_sha256": {d.get("name"): d.get("sha256") for d in dataset_records},
            "input_snapshots": snapshots,
            "raw_snapshot_dir": ("evidence/inputs" if snapshot_summary["produced"] else None),
            "ledger": "results/ledger.json",
            "statistics": "results/statistics.json",
            "datasets": "results/datasets.json",
            "verification": verification,
            "checkpoints": ckpt.summary(),
        },
        "anomalies": anomalies_now,
        "uncertainty": {
            "limitations": ctx.get("limitations") or [],
            "target_inference_confidence": (ctx.get("plan") or {}).get("target_confidence"),
            "snapshot_verification": snapshot_summary["verification"],
            "snapshot_note": snapshot_summary["note"],
            "assumption_checks": "见 statistics.comparisons[].assumptions（偏度/峰度启发式 + Brown-Forsythe）",
        },
        "row_counts": row_counts,
        "field_dictionary": ctx.get("field_dictionary") or [],
        "alignment": ctx.get("alignment"),
        "change_records": _change_records(ctx, guard),
        "versions": {
            "code": mda_manifest.CODE_VERSION,
            "rules": mda_manifest.RULES_VERSION,
            "schema": mda_manifest.SCHEMA_VERSION,
            "python": sys.version.split()[0],
            "libraries": mda_manifest.library_versions(),
        },
        "checks": (verification or {}).get("checks", []),
        "contract": {"required": case["contract"]["required_fields"],
                     "fields": {}, "resolved": [], "unresolved": [],
                     "resolution": [], "source": case["contract"]["source"]},
    }

    bundle = dict(result)
    bundle.update({
        "results": ctx.get("stats"), "charts": figures_rel,
        "cleaned_data": result["cleaned_table"], "stats": result["statistics"],
        "sources": sources, "output_files": output_files,
        "artifacts": output_files, "quality_report": quality_report,
    })
    resolved = mda_case.resolve_contract(bundle, case["contract"]["required_fields"])
    result["contract"].update({
        "fields": resolved["fields"],
        "resolved": resolved["resolved"],
        "unresolved": resolved["unresolved"],
        "resolution": resolved["resolution"],
        "note": resolved["note"],
    })
    # 契约解析成功的字段同时提升到顶层（便于按字段名直接取用）
    for k, v in resolved["fields"].items():
        if v is not None and k not in result:
            result[k] = v

    # 契约未解析字段：写进报告与 limitations（不隐藏）
    ctx["contract_unresolved"] = list(resolved["unresolved"])
    n_req = len(case["contract"]["required_fields"])
    if n_req:
        unres = resolved["unresolved"]
        ctx["contract_status"] = (
            f"契约字段 {n_req} 个，已解析 {len(resolved['resolved'])} 个；"
            f"未解析 {len(unres)} 个"
            + (f"（{', '.join(unres)}）—— 已置 null 并登记在 result.json.contract.unresolved"
               if unres else "（全部解析）"))
    else:
        ctx["contract_status"] = "契约字段 0（case 未提供契约字段清单）"

    result_path = os.path.join(output_dir, "result.json")
    ok = mda_guard.write_json(result_path, result, guard)  # 初始版（自检需要它存在）

    # manifest：先于自检写（V8 要读它），自指的两个文件不做哈希
    manifest = mda_manifest.build_manifest(
        manifest_input_paths, output_dir, HERE, t0, stage_times,
        extra={"case_id": ctx.get("case_id"),
               "n_dataset_records": len(dataset_records),
               "checkpoints": ckpt.summary()},
        snapshots=snapshots)
    mda_guard.write_json(os.path.join(evidence_dir, "manifest.json"), manifest, guard)
    result["versions"]["libraries"] = manifest.get("libraries")

    # S8 自检：失败则状态降级，并把失败项写进 summary / 报告 / result.json.checks（不隐藏）
    try:
        verification = mda_verify.verify(output_dir)
    except Exception as exc:
        verification = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "checks": []}
    if not verification.get("ok", False):
        if status == "ok":
            status = "partial"
        failed = [c for c in verification.get("checks", []) if c.get("status") == "fail"]
        guard.record(
            "self_check_failed",
            "回算自检未全部通过：" + "；".join(c["check"] for c in failed) +
            (f"（{verification.get('error')}）" if verification.get("error") else ""),
            stage="S8", detail={"checks": failed[:5]},
            handling="状态降级为 partial（若原为 blocked 则保持），并在 result.json.checks、"
                     "summary 与报告第 8 节列出失败项；不隐藏")
    # 若 V8 在最终自检中失败（含复制后篡改/源变化），把快照层也标为 failed，保持结果一致
    v8_failed = any(c.get("check", "").startswith("V8") and c.get("status") == "fail"
                    for c in verification.get("checks", []))
    if v8_failed:
        snapshot_summary["verification"] = "failed"
        snapshot_summary["note"] = "快照哈希/源一致性校验失败（V8）"
        result["raw_snapshot"]["verification"] = "failed"
        result["raw_snapshot"]["all_match_source"] = False
        result["raw_snapshot"]["note"] = snapshot_summary["note"]
        result["uncertainty"]["snapshot_verification"] = "failed"
        result["uncertainty"]["snapshot_note"] = snapshot_summary["note"]

    # 用最终 status / anomalies / limitations / contract 状态重写报告（编号不变、无重复）
    ctx["status"] = status
    try:
        _emit_report(ctx, case, guard, output_dir, results_dir, ledger,
                     ctx.get("stats") or {}, status_override=status,
                     verification=verification)
    except Exception as exc:
        guard.record("unexpected_error", f"最终报告重渲染失败: {exc}", stage="S8")

    result["status"] = status
    result["summary"] = _summary(ctx, status)
    result["checks"] = verification.get("checks", [])
    result["evidence"]["verification"] = verification
    result["anomalies"] = guard.to_list()
    result["uncertainty"]["limitations"] = ctx.get("limitations") or []
    result["change_records"] = _change_records(ctx, guard)
    result["report"]["n_numbers"] = len(
        (ctx.get("numbers") or mda_report.NumberRegistry()).items)
    result["quality_report"] = _quality_report(
        status, verification, result["row_counts"], result["anomalies"],
        result["uncertainty"]["limitations"])
    out_files = _relative_output_files(output_dir, extra=("result.json",))
    result["output_files"] = out_files
    result["artifacts"] = out_files
    # 用最终产物重解一次契约（checks / quality_report / status 等已更新）
    bundle2 = dict(result)
    bundle2.update({
        "results": ctx.get("stats"), "charts": figures_rel,
        "cleaned_data": result["cleaned_table"], "stats": result["statistics"],
        "sources": result["sources"], "output_files": out_files,
        "artifacts": out_files, "quality_report": result["quality_report"],
    })
    resolved2 = mda_case.resolve_contract(bundle2, case["contract"]["required_fields"])
    result["contract"].update({
        "fields": resolved2["fields"], "resolved": resolved2["resolved"],
        "unresolved": resolved2["unresolved"], "resolution": resolved2["resolution"],
        "note": resolved2["note"],
    })
    for k, v in resolved2["fields"].items():
        if v is not None and k not in result:
            result[k] = v

    # manifest 在最终报告重写之后重建，保证 outputs 里 report.md 的哈希是最新版本
    manifest = mda_manifest.build_manifest(
        manifest_input_paths, output_dir, HERE, t0, stage_times,
        extra={"case_id": ctx.get("case_id"),
               "n_dataset_records": len(dataset_records),
               "checkpoints": ckpt.summary()},
        snapshots=snapshots)
    mda_guard.write_json(os.path.join(evidence_dir, "manifest.json"), manifest, guard)
    result["versions"]["libraries"] = manifest.get("libraries")

    ok = mda_guard.write_json(result_path, result, guard)
    print(f"[done] status={status} rows={ctx.get('n_final_rows')} "
          f"verify_ok={verification.get('ok')} result.json={'ok' if ok else 'FAILED'}")
    ctx["status"] = status
    return {"status": status, "result": result, "verification": verification,
            "output_dir": output_dir, "result_written": bool(ok)}


def _summary(ctx: dict, status: str) -> str:
    p = ctx.get("primary_comparison")
    pieces = [f"清洗后 {ctx.get('n_final_rows')} 行；状态 {status}。"]
    if p and p.get("p") is not None:
        pv = p["p"]
        ptxt = "<0.001" if pv < 0.001 else f"{pv:.4f}"
        pieces.append(f"主比较 {p['value']}×{p['group']}：{p['test']}，"
                      f"p={ptxt}，效应量={p.get('effect_size')}。")
    elif p:
        pieces.append(f"主比较 {p['value']}×{p['group']} 无法计算（{p.get('reason') or p.get('note')}）。")
    if ctx.get("ledger", {}).get("conserved") is False:
        pieces.append("行数守恒审计不通过。")
    return "".join(pieces)


def _script_role(fn: str) -> str:
    return {
        "run_analysis.py": "编排入口（S1–S9）",
        "mda_case.py": "案例装载与契约解析",
        "mda_io.py": "输入读取（CSV/JSON/SQLite）",
        "mda_schema.py": "字段对齐与字段字典",
        "mda_clean.py": "清洗规则引擎",
        "mda_audit.py": "行数守恒账本 + 检查点（失败事件登记，不撤销产物）",
        "mda_stats.py": "描述/推断统计",
        "mda_viz.py": "图表选型与渲染",
        "mda_report.py": "报告与数字回填",
        "mda_verify.py": "报告数字回算自检",
        "mda_manifest.py": "证据清单",
        "mda_guard.py": "异常识别与降级",
    }.get(fn, "辅助模块")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="多步骤科研数据分析 Agent Skill")
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--strict", action="store_true",
                    help="partial/blocked 时返回非零退出码（自检用）")
    ap.add_argument("--no-png", action="store_true", help="不导 PNG 预览")
    args = ap.parse_args(argv)
    try:
        out = run(args.input, args.output, args.work, strict=args.strict,
                  make_png=not args.no_png)
    except Exception as exc:
        print(f"[fatal] {type(exc).__name__}: {exc}", file=sys.stderr)
        traceback.print_exc()
        return 1
    if out.get("result_written") is False:
        print("[fatal] result.json 未能写盘（权限/磁盘错误），退出码 1", file=sys.stderr)
        return 1
    if args.strict and out.get("status") != "ok":
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

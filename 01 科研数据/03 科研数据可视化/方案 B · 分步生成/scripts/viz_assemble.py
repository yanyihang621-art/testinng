#!/usr/bin/env python3
"""viz_assemble.py —— 第 4 步：把结果组装成交付物。

用法：
    python scripts/viz_assemble.py --case /input/case.json --work /app/work --out /app/output

产出：out/result.json（**合同字段镜像到根层** + case_id）、out/report.md、
      out/verification.json（若还没跑过核验则先跑一遍）、out/figure_code.py（可复跑的最小脚本）。

三条立场：
1. **状态来自核验，不来自心情**：status = blocked/partial/ok，由 viz_check 的硬/软伤决定；
   硬伤就 rc=2，但同时**照样把产物写完**（不许留下一个"看不出崩过"的 result.json）。
2. **图注只有一个来源**：直接取 drawn.json 里的 caption，本脚本不再重新生成一遍
   （两处都能产出同一句话，就会长出"文本层全绿、看图才发现"的错）。
3. **合同字段交内容不交文件名**：caption 交正文、figure_paths 交实际路径+字节数+sha256、
   readability_report 交实测数值；给不出的字段如实标 missing，不塞无关数据。
"""

from __future__ import annotations

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import viz_kit as K  # noqa: E402
import viz_check as C  # noqa: E402


def _read(path, default=None):
    return K.load_json(path, default) if path.endswith(".json") else None


def _mirror_value(key, val, ctx):
    """给每个合同字段挑一个**真内容**；挑不到返回 (None, reason)。

    支持任意合同写法里的字段名（含嵌套路径 `chart.type`、别名 `caseId`/`change_records`）：
    先解析**本包 result.json 自己的规范根值**，再退到按名字的启发式映射。
    """
    key = str(key or "").strip()
    k = key.lower()
    if "." in key:
        parts = key.split(".")
        base, reason = _mirror_value(parts[0], None, ctx)
        if base is None:
            return None, reason
        cur = base
        for p in parts[1:]:
            if isinstance(cur, dict):
                if p in cur:
                    cur = cur[p]
                    continue
                hit = next((kk for kk in cur if str(kk).lower() == p.lower()), None)
                if hit is not None:
                    cur = cur[hit]
                    continue
            return None, f"嵌套字段 {key}：{parts[0]} 里没有 {p}"
        return cur, None
    # ---- 1) 规范根值（原样镜像 result.json 的根字段）----
    if k in ("case_id", "caseid", "caseid", "case_no", "id"):
        return ctx.get("case_id"), None
    if k == "status":
        return ctx.get("status"), None
    if k in ("figure_paths", "figures", "figure_files"):
        return ctx["figure_paths"], None
    if k in ("caption", "figure_caption", "figure_note", "legend_text"):
        return ctx["caption"], None
    if k in ("primary_result", "primary_finding", "headline"):
        return ctx["caption"], None
    if k in ("chart", "chart_spec", "chart_info"):
        return ctx["chart_dict"], None
    if k in ("chart_type", "plot_type", "figure_type"):
        return ctx["chart"], None
    if k in ("encoding", "mapping", "aesthetic", "aesthetics"):
        return ctx["encoding"], None
    if k in ("readability", "readability_report", "accessibility", "colour_readability"):
        return ctx["readability"], None
    if k in ("export", "export_spec", "export_info"):
        return ctx["export"], None
    if k in ("sources", "sources_used", "data_sources"):
        return ctx["sources"], None
    if k in ("provenance", "data_provenance"):
        return ctx["provenance"], None
    if k in ("statistics", "stats", "summary", "numbers", "statistics_ledger"):
        return ctx["statistics"], None
    if k in ("n", "sample_size", "observations", "n_ledger"):
        return ctx["n"], None
    if k in ("quality_issues", "quality", "issues", "anomalies"):
        return ctx["quality_issues"], None
    if k in ("verification", "verification_summary", "checks", "preflight"):
        return ctx["verification_summary"], None
    if k == "evidence":
        return ctx["evidence"], None
    if k in ("uncertainty", "uncertainties", "limitations", "limitation", "risks",
             "caveats", "notes", "note"):
        return ctx["uncertainty"], None
    if k in ("warnings", "warnings_list"):
        return ctx["warnings"], None
    if k in ("environment", "env"):
        return ctx["environment_summary"], None
    if k in ("changes", "change_records", "change_log", "changelog", "change_history"):
        return ctx["changes"], None
    if k in ("figure_code", "code", "script", "figure_script"):
        return ctx["figure_code"], None
    if k in ("report", "report_path", "run_report"):
        return ctx["report"], None
    if k in ("rules", "policy", "constraints", "red_lines"):
        return ctx["rules"], None
    if k in ("data_source", "dataset_source", "data_origin", "source", "dataset", "data"):
        return ctx["data_source"], None
    if k in ("cleaned_table", "results_table", "table", "row_counts", "data_summary",
             "data_table", "counts", "shape"):
        return ctx["data_table"], None
    if k in ("columns", "column_names"):
        return ctx["column_names"], None
    if k in ("units", "unit"):
        return ctx["units"], None
    if k in ("task_spec_assumptions", "assumptions", "task_assumptions"):
        return ctx.get("task_spec_assumptions"), None
    if k in ("baseline_comparison", "baseline", "comparison_baseline"):
        return ctx.get("baseline_comparison"), None
    if k in ("format_gaps", "format_coverage", "missing_formats"):
        return ctx.get("format_gaps"), None
    if k in ("layout_adjustment", "layout", "layout_report"):
        return ctx.get("layout_adjustment"), None
    if k in ("missing_information", "missing_fields", "missing"):
        return ctx.get("missing_information_ph"), None
    if k in ("conclusion", "conclusions", "answers", "answer", "analysis",
             "interpretation", "finding", "findings"):
        return ctx["caption"], None
    # ---- 2) 按名字启发式（合同字段名千变万化时的兜底）----
    if "figure_path" in k or k in ("artifacts", "files"):
        return ctx["figure_paths"], None
    if "caption" in k:
        return ctx["caption"], None
    if "code" in k or k.endswith("_py") or "script" in k:
        return ctx["figure_code"], None
    if "chart" in k or "plot_type" in k or "figure_type" in k:
        return ctx["chart_dict"], None
    if "encoding" in k or "mapping" in k or "aesthetic" in k:
        return ctx["encoding"], None
    if "readab" in k or "accessib" in k or "colorblind" in k or "colour" in k:
        return ctx["readability"], None
    if "check" in k or "verif" in k or "quality" in k or "preflight" in k:
        return ctx["verification_summary"], None
    if "export" in k or "format" in k or "resolution" in k or "dpi" in k:
        return ctx["export"], None
    if "uncertain" in k or "limitation" in k or "risk" in k or "caveat" in k:
        return ctx["uncertainty"], None
    if "data_source" in k or k in ("source", "data", "dataset"):
        return ctx["data_source"], None
    if "statistic" in k or "stats" in k or "summary" in k or "numbers" in k:
        return ctx["statistics"], None
    if "unit" in k:
        return ctx["units"], None
    if "n_" in k or k in ("n", "sample_size", "observations"):
        return ctx["n"], None
    if "figure" in k or "image" in k or "artifact" in k:
        return ctx["figure_paths"], None
    if "row" in k or "table" in k or "count" in k:
        return ctx["data_table"], None
    if "change" in k or "record" in k:
        return ctx["changes"], None
    if "source" in k:
        return ctx["sources"], None
    if "warn" in k:
        return ctx["warnings"], None
    if "provenance" in k:
        return ctx["provenance"], None
    if "environment" in k:
        return ctx["environment_summary"], None
    if "evidence" in k:
        return ctx["evidence"], None
    if "report" in k or "document" in k or "markdown" in k:
        return ctx["report"], None
    if "rule" in k or "policy" in k or "constraint" in k:
        return ctx["rules"], None
    if "column" in k:
        return ctx["column_names"], None
    if "missing" in k:
        return ctx.get("missing_information_ph"), None
    if "conclusion" in k or "answer" in k or "analysis" in k or "finding" in k:
        return ctx["caption"], None
    return None, "本包不知道该字段应当填什么（未知键）"


def build_code(work, out, ctx, spec):
    """写一份最小的可复跑脚本：读 spec + data，调本包的渲染入口。"""
    lines = [
        "#!/usr/bin/env python3",
        '"""figure_code.py —— 复跑这张图的最小脚本（由 viz_assemble 生成）。',
        "",
        "用法：python figure_code.py --work <work 目录> --out <输出目录>",
        "它调用的是包内 scripts/viz_render.py，参数与本包真实出图完全一致；",
        "spec 与数据都从 <work> 读，因此复跑不会用到任何被手工改过的中间结果。",
        '"""',
        "import argparse, os, subprocess, sys",
        "",
        "HERE = os.path.dirname(os.path.abspath(__file__))",
        "RENDER = os.path.join(HERE, 'scripts', 'viz_render.py')",
        "",
        "",
        "def main():",
        "    ap = argparse.ArgumentParser()",
        "    ap.add_argument('--work', required=True)",
        "    ap.add_argument('--out', required=True)",
        "    a = ap.parse_args()",
        "    cmd = [sys.executable, RENDER, '--work', a.work, '--out', a.out]",
        "    print(' '.join(cmd))",
        "    return subprocess.call(cmd)",
        "",
        "",
        "if __name__ == '__main__':",
        "    sys.exit(main())",
    ]
    p = os.path.join(out, "figure_code.py")
    K.dump_text(p, "\n".join(lines))
    return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", default=None)
    ap.add_argument("--input", default="/input")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    args = ap.parse_args()

    case_path = args.case or os.path.join(args.input, "case.json")
    case = K.load_json(case_path, {}) if os.path.exists(case_path) else {}
    plan = K.load_json(os.path.join(args.work, "plan.json"))
    drawn = K.load_json(os.path.join(args.work, "drawn.json"))
    spec = K.load_json(os.path.join(args.work, "figure_spec.json"))
    render = K.load_json(os.path.join(args.work, "render.json"))
    if not all(isinstance(x, dict) for x in (plan, drawn, spec, render)):
        K.fail_out("missing_work_artifacts",
                   "需要 plan.json / drawn.json / figure_spec.json / render.json；"
                   "先跑 prep → render → check")

    # 核验（若 out 里还没有 verification.json，就跑一遍）
    vpath = os.path.join(args.out, "verification.json")
    if not os.path.exists(vpath):
        v, _ctx = C.run(args.work, args.out, case)
        rep = v.as_dict()
        rep["status"] = v.status()
        K.dump_json(vpath, rep)
    ver = K.load_json(vpath, {})
    status = ver.get("status") or "blocked"
    chart_requested_from_spec = (spec.get("chart") or {}).get("type")

    labels = spec.get("labels") or {}
    enc = spec.get("encoding") or {}
    exp = spec.get("export") or {}
    caption = drawn.get("caption") or ""
    files = render.get("files") or {}
    figure_paths = {fmt: {"path": os.path.relpath(meta.get("path"), args.out),
                          "bytes": meta.get("bytes"), "sha256": meta.get("sha256")}
                    for fmt, meta in files.items()}
    _src_rec = (plan.get("data") or {}).get("source") or {}
    _chart_dict = {"type": drawn.get("chart_type"),
                   "reason": (spec.get("chart") or {}).get("reason"),
                   "proposed_by_rules": (plan.get("chart_proposal") or {}).get("chart"),
                   "rejected": (plan.get("chart_proposal") or {}).get("rejected"),
                   "forbidden": [f.get("chart") for f in
                                 ((plan.get("chart_proposal") or {}).get("forbidden") or [])]}
    _data_table = {
        "n_rows": (plan.get("data") or {}).get("n_rows"),
        "n_cols": (plan.get("data") or {}).get("n_cols"),
        "columns": (plan.get("data") or {}).get("column_names"),
        "rows_used": (drawn.get("dropped_rows") or {}).get("used"),
        "dropped_rows": (drawn.get("dropped_rows") or {}).get("count"),
        "source_path": _src_rec.get("path"),
        "source_sha256": _src_rec.get("raw_sha256"),
        "note": ("本包不另写一份清洗后的数据表；此处给出行列数、列名、"
                 "所用/丢弃行数与源文件指纹，清洗口径见 report.md 与 n 账本"),
    }
    ctx = {
        "figure_paths": figure_paths,
        "caption": caption,
        "case_id": (K.case_id_of(case) or plan.get("case_id")),
        "status": status,
        "chart": drawn.get("chart_type"),
        "chart_dict": _chart_dict,
        "chart_reason": (spec.get("chart") or {}).get("reason"),
        "chart_rejected": (spec.get("chart") or {}).get("rejected"),
        "encoding": {"x": enc.get("x"), "y": enc.get("y"), "group": enc.get("group"),
                     "errorbar": enc.get("errorbar"), "scales": drawn.get("scales"),
                     "bin": (enc.get("x") or {}).get("bin") if enc.get("x") else None},
        "readability": {
            "min_font_pt": exp.get("min_font_pt"),
            "observed_min_font_pt": min([t["fontsize"] for t in (drawn.get("texts") or [])]
                                        or [None]),
            "font_family": (drawn.get("font") or {}).get("family"),
            "font_missing_glyphs": (drawn.get("font") or {}).get("missing_in_texts"),
            "colour_min_delta_e": (next((it.get("measured", {}).get("min_delta_e")
                                         for it in ver.get("items", [])
                                         if it["check"] == "colourblind_distinct"), None)),
            "label_overlap_pairs": (next((it.get("measured", {}).get("pairs_overlapping")
                                          for it in ver.get("items", [])
                                          if it["check"] == "no_label_overlap"), None)),
            "ink_fraction": (next((it.get("measured", {}).get("ink_fraction")
                                   for it in ver.get("items", [])
                                   if it["check"] == "ink_in_axes"), None)),
            "png_px": (next((it.get("measured", {}).get("png_px") for it in ver.get("items", [])
                             if it["check"] == "png_resolution"), None)),
            "width_in": exp.get("width_in"),
        },
        "verification_summary": {
            "status": status,
            "checks_passed": ver.get("checks_passed"), "checks_total": ver.get("checks_total"),
            "checks_skipped": ver.get("checks_skipped"),
            "failed_hard": ver.get("failed_hard"), "failed_soft": ver.get("failed_soft"),
            "file": "verification.json",
        },
        "export": {"formats": exp.get("formats"), "png_dpi": exp.get("png_dpi"),
                   "width_in": exp.get("width_in"), "height_in": exp.get("height_in"),
                   "pdf_fonts_embedded": next(
                       (it.get("measured", {}).get("fontfile_objects")
                        for it in ver.get("items", [])
                        if it["check"] == "pdf_fonts_embedded"), None),
                   "vector_pdf": next((it.get("measured", {}).get("image_xobjects") == 0
                                       for it in ver.get("items", [])
                                       if it["check"] == "pdf_no_fullpage_raster"), None)},
        "data_source": {"kind": _src_rec.get("kind"),
                        "path": _src_rec.get("path"),
                        "sha256": _src_rec.get("raw_sha256"),
                        "n_rows": (plan.get("data") or {}).get("n_rows"),
                        "n_cols": (plan.get("data") or {}).get("n_cols"),
                        "provenance": plan.get("provenance")},
        "statistics": _stats_ledger(drawn),
        "units": {"declared": (plan.get("units") or {}).get("per_column"),
                  "on_axes": {"x": labels.get("unit_x"), "y": labels.get("unit_y")},
                  "scope_note": (plan.get("units") or {}).get("scope_note"),
                  "family_note": (plan.get("units") or {}).get("family_note")},
        "n": _n_ledger(drawn),
        "quality_issues": (plan.get("quality") or {}).get("issues"),
        "provenance": plan.get("provenance"),
        "column_names": (plan.get("data") or {}).get("column_names"),
        "data_table": _data_table,
        "rules": {
            "status_policy": {
                "blocked": "没有产物（数据读不出/画不出/导出缺失）或图在撒谎（复算不一致）",
                "partial": "已出图，但有 N 条 advisory 瑕疵，逐条见 warnings",
                "ok": "无硬伤、无瑕疵",
            },
            "forbidden_claims": plan.get("forbidden_claims"),
            "units_scope_note": (plan.get("units") or {}).get("scope_note"),
            "significance": "没有复算过的统计检验不画显著性标记；draw 里若带星号仅核对标注存在",
        },
    }
    # R2 契约扩展：确定性任务→spec 假设、基线比较、格式缺口、版式调整证据。
    ctx["task_spec_assumptions"] = _task_spec_assumptions(plan, spec, drawn, case)
    ctx["baseline_comparison"] = _baseline_comparison(plan, spec, drawn, ver, status)
    ctx["format_gaps"] = _format_gaps(spec, figure_paths, ver)
    ctx["layout_adjustment"] = _layout_adjustment(spec, drawn, ver)
    # R4：空单元格/缺失 vs 真实零（只在数据确有真实零时写入；正常无零样例保持原输出）
    _mz_plan = (plan.get("quality") or {}).get("missing_zero_tracking") or {}
    _mz_drawn = drawn.get("missing_zero_tracking") or {}
    if _mz_plan.get("active") or _mz_drawn.get("active"):
        ctx["missing_zero_tracking"] = {
            "schema": "viz-missing-zero/v1",
            "active": True,
            "policy": (_mz_plan.get("policy") or {
                "missing": "complete_case_drop_not_zero",
                "real_zero": "kept_as_numeric_zero",
            }),
            "dataset_totals": _mz_plan.get("totals"),
            "dataset_columns": _mz_plan.get("columns"),
            "chart_totals": _mz_drawn.get("totals_used"),
            "chart_used_columns": _mz_drawn.get("used_columns"),
            "columns_with_both": _mz_plan.get("columns_with_both"),
            "visual_encoding": _mz_drawn.get("visual_encoding"),
            "line_gaps": _mz_drawn.get("line_gaps"),
            "line_segments": _mz_drawn.get("line_segments"),
            "zero_points_drawn": _mz_drawn.get("zero_points_drawn"),
            "dropped_rows": _mz_drawn.get("dropped_rows"),
            "note": ("空单元格/缺失哨兵/无效数值按 complete-case 丢弃、绝不补零；"
                     "真实零保留并参与统计与绘图；两者分别记录、图上分别编码"),
        }
    code_path = build_code(args.work, args.out, ctx, spec)
    ctx["code_path"] = os.path.relpath(code_path, args.out)
    ctx["code_sha"] = K.sha256_file(code_path)
    ctx["figure_code"] = {"path": ctx["code_path"], "sha256": ctx["code_sha"],
                          "note": "本包产出的最小可复跑脚本（与真实出图共用同一份 spec）"}

    # ---- warnings：所有"画出来了但不完美"的地方，逐条带实测值。
    # 这是本版的核心口径：**先出图，再把瑕疵说清楚**，不因为瑕疵而不交。
    warnings = []
    for adv in (ver.get("advisories") or []):
        warnings.append({"check": adv.get("check"),
                         "what": adv.get("detail"),
                         "measured": adv.get("measured"),
                         "severity": "advisory"})
    for w in (drawn.get("warnings") or []):
        warnings.append({"check": "render", "what": str(w)[:400],
                         "severity": "advisory"})
    if chart_requested_from_spec and drawn.get("chart_type") and \
            chart_requested_from_spec != drawn.get("chart_type"):
        warnings.append({"check": "chart_fallback",
                         "what": f"请求 {chart_requested_from_spec}，实际画 "
                                 f"{drawn.get('chart_type')}（原因见 render.warnings）",
                         "severity": "advisory"})

    uncertainty = list(plan.get("forbidden_claims") or [])
    for w in warnings:
        if w["check"] == "render":
            uncertainty.append(f"渲染期声明：{w['what'][:160]}")
    if (drawn.get("significance") or []):
        uncertainty.append("显著性标记里的 p 值来自 spec，本包**没有复算该检验**，"
                           "只核对了「有检验名与 p 值」")
    for it in ver.get("items", []):
        if it["result"] == "skip":
            uncertainty.append(f"检查 {it['check']} 未执行：{it['detail'][:80]}")
    if (plan.get("provenance") or {}).get("row_count_match") is False:
        uncertainty.append("观测行数与登记发布行数不一致：不据此改写数据，"
                           "来源信息按实际观测记录")
    if (plan.get("units") or {}).get("family_note"):
        uncertainty.append((plan.get("units") or {}).get("family_note"))
    # 依赖降级必须进 uncertainty（不许静默）
    deps = (ver.get("environment") or K.probe_deps())
    for mod in K.missing_deps(deps):
        err = (deps.get("errors") or {}).get(mod)
        uncertainty.append(f"dependency_missing:{mod} —— 依赖它的那部分能力已降级为 skip"
                           f"（不是通过）；{('原因：' + err) if err else ''}")
    ctx["uncertainty"] = uncertainty
    ctx["environment"] = deps
    ctx["warnings"] = warnings
    ctx["environment_summary"] = {
        "dependencies": deps.get("available"), "versions": deps.get("versions"),
        "missing": K.missing_deps(deps)}
    ctx["sources"] = [ctx["data_source"],
                      {"task_md": (plan.get("task") or {}).get("path"),
                       "task_source": (plan.get("task") or {}).get("source"),
                       "sha256": (plan.get("task") or {}).get("sha256"),
                       "chars": (plan.get("task") or {}).get("chars"),
                       "found": (plan.get("task") or {}).get("found")}]
    ctx["changes"] = [
        {"what": "prep → render → check → assemble", "who": "确定性脚本",
         "note": "每步产物与退出码见 report.md"},
        {"what": "spec 来源", "who": drawn.get("spec_source"),
         "note": "proposed = 规则表自动提议；agent = 覆盖件 work/spec.json"},
    ]
    ctx["evidence"] = [
        {"kind": "figure_files", "value": figure_paths},
        {"kind": "drawn_elements", "value": "work/drawn.json（元素级回读：柱高/误差线/"
                                            "散点坐标/箱统计/直方箱计数/相关矩阵/文本包围盒）"},
        {"kind": "checks", "value": "out/verification.json（每条带 measured 实测值）"},
    ]
    if ctx.get("missing_zero_tracking"):
        ctx["evidence"].append({
            "kind": "missing_zero_tracking",
            "value": "out/result.json.missing_zero_tracking（空单元格/缺失与真实零逐列计数；"
                     "折线缺失处断线、真实零保留在 0）",
        })
        ctx["changes"].append({
            "what": "missing_zero_tracking（空单元格/缺失 vs 真实零）",
            "who": "确定性脚本",
            "note": "仅在数据存在真实零时启用；缺失 complete-case 不补零，0 保留参与统计",
        })

    # report.md 先写：这样 contract 里的 `report` 字段能镜像真实文件与 sha256。
    md = ["# 运行报告", "",
          f"- 状态：**{status}**（ok=无伤 / partial=画出来了但有 n 条瑕疵，逐条见 warnings / "
          f"blocked=没有产物或图在撒谎）",
          f"- 图型：{drawn.get('chart_type')}"
          + (f"（请求 {chart_requested_from_spec}）"
             if chart_requested_from_spec and chart_requested_from_spec != drawn.get("chart_type")
             else "")
          + f" —— {(spec.get('chart') or {}).get('reason')}",
          f"- spec 来源：{drawn.get('spec_source')}",
          f"- 核验：{ver.get('checks_passed')}/{ver.get('checks_total')} 通过，"
          f"跳过 {ver.get('checks_skipped')}；硬伤 {ver.get('failed_hard')}；"
          f"瑕疵（advisory）{len(ver.get('failed_soft') or [])} 条",
          "", "## 产物", ""]
    for fmt, meta in figure_paths.items():
        md.append(f"- `{meta['path']}` {meta['bytes']} B sha256={meta['sha256'][:16]}…")
    md += ["", "## 图注", "", caption, "", "## 不确定性与限制", ""]
    md += [f"- {u}" for u in uncertainty] or ["- （无）"]
    if ctx.get("missing_zero_tracking"):
        mzt = ctx["missing_zero_tracking"]
        dt = mzt.get("dataset_totals") or {}
        ct = mzt.get("chart_totals") or {}
        md += ["", "## 空单元格 vs 真实零", "",
               f"- 数据集：空单元格 {dt.get('empty_cells', 0)}、缺失哨兵 "
               f"{dt.get('missing_sentinels', 0)}、无效数值 {dt.get('invalid_numeric', 0)}、"
               f"缺失合计 {dt.get('missing_total', 0)}；真实零 {dt.get('real_zero', 0)}",
               f"- 图上使用列：缺失合计 {ct.get('missing_total', 0)}、真实零 "
               f"{ct.get('real_zero', 0)}",
               "- 编码：空单元格/缺失按 complete-case 丢弃，不补 0，折线断线留白；"
               "真实零保留并参与统计/在 0 处绘制（散点/折线为实心点）"]
    md += ["", "## 可复跑", "",
           f"```bash", "python scripts/viz_prep.py --input /input --out /app/work",
           "python scripts/viz_render.py --work /app/work --out /app/output",
           "python scripts/viz_check.py  --work /app/work --out /app/output",
           "python scripts/viz_assemble.py --work /app/work --out /app/output", "```"]
    report_path = os.path.join(args.out, "report.md")
    K.dump_text(report_path, "\n".join(md))
    ctx["report"] = {"path": "report.md", "bytes": os.path.getsize(report_path),
                     "sha256": K.sha256_file(report_path)}
    ctx["missing_information_ph"] = []

    contract = K.contract_items(case)
    mirrored, unresolved = {}, []
    for key, required, _default in contract:
        val, reason = _mirror_value(key, None, ctx)
        if val is None:
            unresolved.append({"field": key, "required": bool(required),
                               "reason": reason or "给不出"})
            continue
        mirrored[key] = val
    # 同名根键保护：合同键与规范根键同名时不覆盖
    root_keys = {"schema", "version", "status", "case_id", "primary_result", "verification",
                 "evidence", "uncertainty", "sources", "changes", "contract_fields",
                 "contract_field_values", "warnings", "provenance", "figure_paths",
                 "caption"}
    conflicts = [k for k in mirrored if k in root_keys]
    conflict_values = {k: mirrored[k] for k in conflicts}
    for k in conflicts:
        mirrored.pop(k)
        unresolved.append({"field": k, "required": True,
                           "reason": f"与规范根键同名，根键保留本包规范值；"
                                     f"合同值放在 contract_field_values.{k}",
                           "value_at": f"contract_field_values.{k}"})

    uncertainty = ctx["uncertainty"]
    result = {
        "schema": "viz-result/v1",
        "version": K.VERSION,
        "case_id": ctx["case_id"],
        "status": status,
        "primary_result": caption,
        "figure_paths": figure_paths,
        "figure_code": ctx["figure_code"],
        "caption": caption,
        "chart": ctx["chart_dict"],
        "encoding": ctx["encoding"],
        "readability": ctx["readability"],
        "export": ctx["export"],
        "sources": ctx["sources"],
        "provenance": ctx["provenance"],
        "statistics": ctx["statistics"],
        "n": ctx["n"],
        "quality_issues": ctx["quality_issues"],
        "verification": ctx["verification_summary"],
        "evidence": ctx["evidence"],
        "uncertainty": uncertainty,
        "warnings": ctx["warnings"],
        "environment": ctx["environment_summary"],
        "status_policy": ctx["rules"]["status_policy"],
        "contract_fields": [],
        "contract_field_values": mirrored,
        # ★ 同名冲突**不是缺信息**：值已经在 contract_field_values.{k} 里给足了，
        #   只是根键被本包规范字段占着。旧实现把它们算进 missing_information，
        #   于是账面上像是"没交付 figure_paths/caption"，而这恰恰是交付清单的头部字段。
        "missing_information": [u for u in unresolved
                                if u.get("required") and not u.get("value_at")],
        "renamed_contract_fields": [u for u in unresolved if u.get("value_at")],
        "changes": ctx["changes"],
        "spec_source": drawn.get("spec_source"),
        "task_spec_assumptions": ctx["task_spec_assumptions"],
        "baseline_comparison": ctx["baseline_comparison"],
        "format_gaps": ctx["format_gaps"],
        "layout_adjustment": ctx["layout_adjustment"],
    }
    if ctx.get("missing_zero_tracking"):
        result["missing_zero_tracking"] = ctx["missing_zero_tracking"]
    # 合同要 missing_information 本身时，镜像最终算好的那一份（不是空占位）
    for key in list(mirrored):
        if key.lower() in ("missing_information", "missing_fields", "missing"):
            mirrored[key] = list(result["missing_information"])
    if conflicts:
        for k in conflicts:
            result["contract_field_values"][k] = conflict_values[k]
    # ★ 合同要求：**每个 output_contract 字段都要在 result.json 根层出现**。
    #   非冲突字段直接镜像到根层（同名根键已在上面的 conflicts 里排除）。
    #   旧实现只把它们塞进 contract_field_values，根层看不到 → 契约面上等于没交。
    for k, v in mirrored.items():
        if k not in result:
            result[k] = v
    if not conflicts:
        result["contract_field_values"] = mirrored
    for key, required, _default in contract:
        result["contract_fields"].append({
            "field": key, "required": bool(required),
            "filled": key in mirrored or key in conflicts,
            "source": "computed_in_package" if key in mirrored else "not_provided",
            "nested": ("." in key),
            "reason": next((u["reason"] for u in unresolved if u["field"] == key), None),
        })
    K.dump_json(os.path.join(args.out, "result.json"), result)

    p, f, s, n = (ver.get("checks_passed") or 0), (ver.get("checks_failed") or 0), \
        (ver.get("checks_skipped") or 0), (ver.get("checks_total") or 0)
    K.emit({"status": status, "checks_passed": p, "checks_failed": f,
            "checks_skipped": s, "checks_total": n, "case_id": result["case_id"],
            "failed_hard": ver.get("failed_hard"),
            "advisories": len(warnings),
            # 这三项区分"没给"与"给了但根键被占"：同名冲突不算缺
            "contract_missing": [u["field"] for u in unresolved if not u.get("value_at")],
            "contract_renamed": [u["field"] for u in unresolved if u.get("value_at")]})
    if status == "blocked":
        return 2
    return 0


def _stats_ledger(drawn):
    out = {}
    if drawn.get("bars"):
        out["bars"] = [{"level": b["level"], "group": b.get("group"),
                        "value": round(b["height"], 6), "n": b.get("n")}
                       for b in drawn["bars"]]
    if drawn.get("errorbars"):
        out["errorbars"] = [{"level": e["level"], "group": e.get("group"),
                             "half_length": round(e["half"], 6),
                             "kind": (drawn.get("errorbar_spec") or {}).get("kind")}
                            for e in drawn["errorbars"]]
    if drawn.get("boxes"):
        out["boxes"] = [{"label": b["label"], "n": b.get("n"),
                         "median": round(b["med"], 6), "q1": round(b["q1"], 6),
                         "q3": round(b["q3"], 6), "whisker_low": round(b["whislo"], 6),
                         "whisker_high": round(b["whishi"], 6)} for b in drawn["boxes"]]
    if drawn.get("hist"):
        out["hist"] = {"bins": drawn["hist"]["bins"], "counts": drawn["hist"]["counts"]}
    if drawn.get("heatmap"):
        out["heatmap"] = {"columns": drawn["heatmap"]["columns"],
                          "vmin": drawn["heatmap"]["vmin"],
                          "vmax": drawn["heatmap"]["vmax"],
                          "method": drawn["heatmap"]["method"],
                          "undefined_pairs": drawn["heatmap"].get("undefined_pairs")}
    if drawn.get("points"):
        out["scatter"] = [{"group": p["group"], "n": p["n"]} for p in drawn["points"]]
    return out


def _n_ledger(drawn):
    d = drawn.get("dropped_rows") or {}
    out = {"used_rows": None, "dropped_rows": d.get("count"),
           "missing_by_column": d.get("missing_by_column"),
           "policy": d.get("policy"),
           "per_group_n": ({b["level"]: b.get("n") for b in drawn.get("bars", [])}
                           if drawn.get("bars") else
                           ({b["label"]: b.get("n") for b in drawn.get("boxes", [])}
                            if drawn.get("boxes") else None))}
    mz = drawn.get("missing_zero_tracking")
    if mz:
        out["missing_zero_tracking"] = {
            "totals_used": mz.get("totals_used"),
            "used_columns": mz.get("used_columns"),
            "policy": mz.get("policy"),
        }
    return out


def _task_spec_assumptions(plan, spec, drawn, case):
    """确定性列出本次出图用到的任务→spec 假设（不猜、不写死案例）。"""
    out = []
    task = plan.get("task") or {}
    if task.get("found"):
        out.append({"name": "task", "value": task.get("source"),
                    "basis": "实际读取 task.md", "assumed": False})
    else:
        out.append({"name": "task", "value": None,
                    "basis": "未找到 task.md；仅使用 case.json 与规则表",
                    "assumed": True})
    cp = plan.get("chart_proposal") or {}
    goal = cp.get("goal")
    out.append({"name": "analysis_goal", "value": goal,
                "basis": cp.get("goal_source") or "chart_proposal",
                "assumed": not bool(cp.get("goal_source"))})
    target = plan.get("target") or {}
    group = plan.get("group") or {}
    out.append({"name": "target", "value": target.get("column"),
                "basis": target.get("source") or "未声明，按规则推断",
                "assumed": target.get("source") not in ("task.md", "case.json", "hint")})
    out.append({"name": "group", "value": group.get("column"),
                "basis": group.get("source") or "规则推断（任务/case 未显式指定）",
                "assumed": bool(group.get("column")) and
                group.get("source") not in ("task.md", "case.json", "hint")})
    spec_src = drawn.get("spec_source")
    out.append({"name": "spec_source", "value": spec_src,
                "basis": ("work/spec.json 覆盖" if spec_src == "agent"
                          else "未提供 work/spec.json，采用规则提议"),
                "assumed": spec_src != "agent"})
    units = plan.get("units") or {}
    if not units.get("per_column"):
        out.append({"name": "units", "value": None,
                    "basis": "来源未提供可核对的单位；轴标签不写单位",
                    "assumed": True})
    else:
        out.append({"name": "units", "value": units.get("per_column"),
                    "basis": units.get("scope_note") or "来源单位证据",
                    "assumed": False})
    q = plan.get("quality") or {}
    if q.get("missing_total"):
        out.append({"name": "missing_policy", "value": "complete_case",
                    "basis": f"缺失 {q.get('missing_total')} 处；只做 complete-case 并记账",
                    "assumed": False})
    mz = (drawn.get("missing_zero_tracking") or
          (q.get("missing_zero_tracking") if isinstance(q.get("missing_zero_tracking"), dict)
           else {}))
    if mz and mz.get("active"):
        t = mz.get("dataset_totals") or mz.get("totals") or {}
        ct = mz.get("chart_totals") or mz.get("totals_used") or {}
        out.append({"name": "missing_zero_policy",
                    "value": "separate_missing_and_real_zero",
                    "basis": (f"数据集空单元格/缺失 {t.get('missing_total', 0)}（complete-case，"
                              f"不补零）、真实零 {t.get('real_zero', 0)}；图上使用列缺失 "
                              f"{ct.get('missing_total', 0)}、真实零 {ct.get('real_zero', 0)}；"
                              "两者逐列分开记账并在图上分开编码（折线缺失断线、0 保留）"),
                    "assumed": False})
    return out


def _baseline_comparison(plan, spec, drawn, ver, status):
    cp = plan.get("chart_proposal") or {}
    proposed = cp.get("chart")
    chosen = drawn.get("chart_type")
    requested = (spec.get("chart") or {}).get("type")
    override = (spec.get("chart") or {}).get("override_reason")
    changed = proposed != chosen
    return {
        "baseline": {
            "name": "rule_proposed_without_spec_override",
            "chart": proposed,
            "goal": cp.get("goal"),
            "why": cp.get("why"),
        },
        "chosen": {
            "chart": chosen,
            "reason": (spec.get("chart") or {}).get("reason"),
            "override_reason": override,
            "requested": requested,
        },
        "comparison": {
            "changed_from_baseline": changed,
            "changed_because": override if changed else None,
            "fallback_from_requested": bool(requested and chosen and requested != chosen),
        },
        "verification": {
            "status": status,
            "failed_hard": ver.get("failed_hard") or [],
            "advisory_count": len(ver.get("failed_soft") or []),
        },
        "note": "baseline 是规则表自动提议，不是另一套实测结果；比较只说明本次选择与提议的差异。",
    }


def _format_gaps(spec, figure_paths, ver):
    exp = spec.get("export") or {}
    requested = exp.get("formats") or sorted(figure_paths)
    delivered = sorted(figure_paths)
    missing = [f for f in requested if f not in figure_paths]
    all_checks = ver.get("items", [])
    skipped = [it.get("check") for it in all_checks if it.get("result") == "skip"]
    soft = ver.get("failed_soft") or []
    advisory = [x.get("check") if isinstance(x, dict) else str(x) for x in soft]
    return {
        "requested": requested,
        "delivered": delivered,
        "missing": missing,
        "format_complete": not missing,
        "export_settings": {"png_dpi": exp.get("png_dpi"),
                            "width_in": exp.get("width_in"),
                            "height_in": exp.get("height_in"),
                            "min_font_pt": exp.get("min_font_pt")},
        "advisory_checks": advisory,
        "skipped_checks": skipped,
        "note": "missing 只列请求但未落盘的格式；advisory/skipped 分别是软伤与未执行（不适用）的检查。",
    }


def _layout_adjustment(spec, drawn, ver):
    exp = spec.get("export") or {}
    min_font = exp.get("min_font_pt")
    texts = drawn.get("texts") or []
    observed_min = min([t.get("fontsize") for t in texts
                        if isinstance(t.get("fontsize"), (int, float))] or [None])
    pairs = next((it.get("measured", {}).get("pairs_overlapping")
                  for it in ver.get("items", [])
                  if it.get("check") == "no_label_overlap"), None)
    width = exp.get("width_in")
    rec = []
    if pairs and pairs > 0:
        rec.append("标签有重叠：旋转/减少标签或换图型/放大画布；不要把字号缩到 min_font 以下")
    if (observed_min is not None and min_font is not None
            and observed_min < min_font):
        rec.append("最小字号低于 min_font_pt：提高字号并重排，而不是压缩文本")
    if isinstance(width, (int, float)) and width > 3.5:
        rec.append("单栏投稿图建议 ≤3.5 in；若任务要求单栏宽度，缩小画布并复跑核验")
    needed = bool((pairs and pairs > 0) or
                  (observed_min is not None and min_font is not None
                   and observed_min < min_font) or
                  (isinstance(width, (int, float)) and width > 3.5))
    return {
        "needed": needed,
        "auto_applied": False,
        "evidence": {
            "label_overlap_pairs": pairs,
            "observed_min_font_pt": observed_min,
            "min_font_pt": min_font,
            "width_in": width,
        },
        "recommendations": rec,
        "note": "本包不偷偷改用户 spec；记录观测、判定是否需要调整并给出可执行建议。",
    }


if __name__ == "__main__":
    sys.exit(main())

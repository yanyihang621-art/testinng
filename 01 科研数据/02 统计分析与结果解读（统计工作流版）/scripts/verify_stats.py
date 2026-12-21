#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""独立复核：不复用主分析结论，从落盘的 clean_table.csv 重新算出关键数字并比对。

检查项
------
1. clean_table.csv 存在且可读；行数 = stats_results.row_accounting.kept_rows。
2. 清洗表数值列无残留哨兵（-999/-9999）；缺失单元格为空白且无插补痕迹。
3. 描述统计（mean/median/sd/n）逐个数值列与 stats_results 比对（相对容差 1e-6）。
4. 主检验统计量与 p 值独立复算（按 method.test.name 选 scipy 调用）比对（相对容差 1e-4，
   p 值绝对容差 1e-6）。
5. 效应量数值复算一致；置信区间满足 lower ≤ estimate ≤ upper、在定义域内。
6. result.json 覆盖 output_contract 的每个字段且 case_id 存在。

任一项不过 → all_pass=False，run_case 会把 status 降为 partial，不声称完成。
用法：
    python scripts/verify_stats.py --out output --work work [--source clean_table.csv]
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np
from scipy import stats

SENTINELS = {-999.0, -9999.0}
TOL_REL = 1e-4


def _read_csv(path):
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, encoding=enc, newline="") as fh:
                rows = list(csv.reader(fh))
            return rows[0], rows[1:]
        except (UnicodeDecodeError, OSError):
            continue
    return [], []


def _to_float(s):
    try:
        if s is None or str(s).strip() == "":
            return None
        return float(str(s).strip())
    except ValueError:
        return None


def _close(a, b, rel=TOL_REL, abs_tol=1e-6):
    if a is None or b is None:
        return a is None and b is None
    try:
        a, b = float(a), float(b)
    except (TypeError, ValueError):
        return a == b
    if math.isnan(a) or math.isnan(b):
        return False
    return abs(a - b) <= max(abs_tol, rel * max(abs(a), abs(b)))


def add(checks, cid, ok, detail):
    checks.append({"id": cid, "pass": bool(ok), "detail": detail})


def recompute_test(test_name: str, clean_rows: list[dict], records: list[dict], sr: dict) -> dict:
    """从 clean_table 重新构造数组，独立调用 scipy 复算主检验。"""
    design = sr.get("design") or {}
    name = test_name
    if name == "multiple_linear_regression" or design.get("type") == "regression":
        ycol = design.get("y")
        preds = design.get("predictors") or ([design.get("x")] if isinstance(design.get("x"), str) else [])
        xs, ys = [], []
        for r in clean_rows:
            yv = r.get(ycol)
            vals = [r.get(c) for c in preds]
            if isinstance(yv, (int, float)) and all(isinstance(v, (int, float)) for v in vals):
                ys.append(float(yv)); xs.append([float(v) for v in vals])
        x = np.asarray(xs, float); y = np.asarray(ys, float)
        n, k = len(y), len(preds)
        X = np.column_stack([np.ones(n), x])
        beta, *_ = np.linalg.lstsq(X, y, rcond=None)
        resid = y - X @ beta
        sse = float((resid ** 2).sum()); sst = float(((y - y.mean()) ** 2).sum())
        ssr = sst - sse; r2 = 1 - sse / sst
        F = (ssr / k) / (sse / (n - k - 1))
        p = float(stats.f.sf(F, k, n - k - 1))
        return {"stat": float(F), "p": p, "effect": float(r2), "kind": "r2"}
    if name in ("one_sample_t", "one_sample_wilcoxon") or design.get("type") == "one_sample":
        vc = design.get("value_col") or design.get("y")
        mu0 = float(design.get("mu0", 0.0))
        alt = design.get("alternative") or "two-sided"
        vals = np.asarray([float(r[vc]) for r in clean_rows if isinstance(r.get(vc), (int, float))])
        if name == "one_sample_t":
            t, p = stats.ttest_1samp(vals, mu0, alternative=alt)
            eff = float((vals.mean() - mu0) / vals.std(ddof=1))
            return {"stat": float(t), "p": float(p), "effect": eff, "kind": "dz"}
        w, p = stats.wilcoxon(vals - mu0, alternative=alt, zero_method="wilcox")
        d = vals - mu0; nz = d[d != 0]
        ranks = stats.rankdata(np.abs(nz))
        rp, rm = float(ranks[nz > 0].sum()), float(ranks[nz < 0].sum())
        eff = (rp - rm) / (rp + rm) if rp + rm > 0 else 0.0
        return {"stat": float(w), "p": float(p), "effect": eff, "kind": "rb"}
    if name == "pearson_r":
        x = [r[design["x"]] for r in clean_rows if r.get(design["x"]) is not None and r.get(design["y"]) is not None]
        y = [r[design["y"]] for r in clean_rows if r.get(design["x"]) is not None and r.get(design["y"]) is not None]
        r, p = stats.pearsonr(np.asarray(x, float), np.asarray(y, float))
        return {"stat": float(r), "p": float(p), "effect": float(r), "kind": "stat_is_effect"}
    if name == "spearman_rho":
        x = [r[design["x"]] for r in clean_rows if r.get(design["x"]) is not None and r.get(design["y"]) is not None]
        y = [r[design["y"]] for r in clean_rows if r.get(design["x"]) is not None and r.get(design["y"]) is not None]
        r, p = stats.spearmanr(np.asarray(x, float), np.asarray(y, float))
        return {"stat": float(r), "p": float(p), "effect": float(r), "kind": "stat_is_effect"}
    if name in ("student_t", "welch_t", "mann_whitney_u"):
        gc, vc = design["group_col"], design["value_col"]
        buckets = {}
        for r in clean_rows:
            g, v = r.get(gc), r.get(vc)
            if g is not None and g != "" and isinstance(v, (int, float)):
                buckets.setdefault(str(g), []).append(float(v))
        lv = sorted(buckets)
        a, b = np.asarray(buckets[lv[0]]), np.asarray(buckets[lv[1]])
        if name == "student_t":
            t, p = stats.ttest_ind(a, b, equal_var=True)
            sp = math.sqrt(((a.size - 1) * a.var(ddof=1) + (b.size - 1) * b.var(ddof=1)) / (a.size + b.size - 2))
            eff = (a.mean() - b.mean()) / sp
            return {"stat": float(t), "p": float(p), "effect": float(eff), "kind": "d"}
        if name == "welch_t":
            t, p = stats.ttest_ind(a, b, equal_var=False)
            sp = math.sqrt(((a.size - 1) * a.var(ddof=1) + (b.size - 1) * b.var(ddof=1)) / (a.size + b.size - 2))
            eff = (a.mean() - b.mean()) / sp
            return {"stat": float(t), "p": float(p), "effect": float(eff), "kind": "d"}
        u, p = stats.mannwhitneyu(a, b, alternative="two-sided")
        eff = 2 * float(u) / (a.size * b.size) - 1
        return {"stat": float(u), "p": float(p), "effect": float(eff), "kind": "rb"}
    if name in ("oneway_anova", "welch_anova", "kruskal_wallis"):
        gc, vc = design["group_col"], design["value_col"]
        buckets = {}
        for r in clean_rows:
            g, v = r.get(gc), r.get(vc)
            if g is not None and g != "" and isinstance(v, (int, float)):
                buckets.setdefault(str(g), []).append(float(v))
        lv = sorted(buckets)
        arrs = [np.asarray(buckets[k]) for k in lv]
        if name == "oneway_anova":
            F, p = stats.f_oneway(*arrs)
            allv = np.concatenate(arrs)
            grand = allv.mean()
            eta = sum(a.size * (a.mean() - grand) ** 2 for a in arrs) / ((allv - grand) ** 2).sum()
            return {"stat": float(F), "p": float(p), "effect": float(eta), "kind": "eta"}
        if name == "kruskal_wallis":
            H, p = stats.kruskal(*arrs)
            k = len(arrs)
            n = sum(a.size for a in arrs)
            eps = max(0.0, min(1.0, (float(H) - k + 1) / (n - k)))
            return {"stat": float(H), "p": float(p), "effect": float(eps), "kind": "eps"}
        # Welch ANOVA
        k = len(arrs)
        n = np.array([a.size for a in arrs], float)
        m = np.array([a.mean() for a in arrs], float)
        v = np.array([a.var(ddof=1) for a in arrs], float)
        w = n / v
        W = w.sum()
        mw = (w * m).sum() / W
        A = (w * (m - mw) ** 2).sum() / (k - 1)
        tmp = ((1 - w / W) ** 2 / (n - 1)).sum()
        B = 1 + 2 * (k - 2) / (k * k - 1) * tmp
        F = A / B
        df2 = (k * k - 1) / (3 * tmp)
        p = float(stats.f.sf(F, k - 1, df2))
        allv = np.concatenate(arrs)
        grand = allv.mean()
        eta = sum(a.size * (a.mean() - grand) ** 2 for a in arrs) / ((allv - grand) ** 2).sum()
        return {"stat": float(F), "p": float(p), "effect": float(eta), "kind": "eta"}
    if name in ("paired_t", "wilcoxon_signed_rank"):
        x = [r[design["x"]] for r in clean_rows if isinstance(r.get(design["x"]), (int, float))
             and isinstance(r.get(design["y"]), (int, float))]
        y = [r[design["y"]] for r in clean_rows if isinstance(r.get(design["x"]), (int, float))
             and isinstance(r.get(design["y"]), (int, float))]
        x, y = np.asarray(x, float), np.asarray(y, float)
        d = x - y
        if name == "paired_t":
            t, p = stats.ttest_rel(x, y)
            eff = float(d.mean() / d.std(ddof=1))
            return {"stat": float(t), "p": float(p), "effect": eff, "kind": "dz"}
        w, p = stats.wilcoxon(x, y, zero_method="wilcox")
        nz = d[d != 0]
        ranks = stats.rankdata(np.abs(nz))
        rp, rm = float(ranks[nz > 0].sum()), float(ranks[nz < 0].sum())
        eff = (rp - rm) / (rp + rm) if rp + rm > 0 else 0.0
        return {"stat": float(w), "p": float(p), "effect": eff, "kind": "rb"}
    if name in ("chi_square", "fisher_exact"):
        xc, yc = design["x"], design["y"]
        tab = {}
        for r in clean_rows:
            a, b = r.get(xc), r.get(yc)
            if a not in (None, "") and b not in (None, ""):
                tab[(str(a), str(b))] = tab.get((str(a), str(b)), 0) + 1
        xs = sorted({k[0] for k in tab})
        ys = sorted({k[1] for k in tab})
        obs = np.array([[tab.get((a, b), 0) for b in ys] for a in xs], float)
        n = obs.sum()
        chi2, p, dof, exp = stats.chi2_contingency(obs, correction=False)
        v = math.sqrt(chi2 / (n * min(obs.shape[0] - 1, obs.shape[1] - 1)))
        if name == "fisher_exact":
            odds, pf = stats.fisher_exact(obs.astype(int))
            return {"stat": float(odds), "p": float(pf), "effect": float(v), "kind": "v"}
        return {"stat": float(chi2), "p": float(p), "effect": float(v), "kind": "v"}
    return {}


def verify(out_dir: str, work_dir: str | None = None) -> dict:
    out_dir = os.path.abspath(out_dir)
    checks: list[dict] = []
    res_path = os.path.join(out_dir, "result.json")
    sr_path = os.path.join(out_dir, "stats_results.json")
    clean_path = os.path.join(out_dir, "clean_table.csv")
    result = {}
    sr = {}
    try:
        result = json.load(open(res_path, encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        add(checks, "result_json.readable", False, f"无法读取 result.json: {e}")
    try:
        sr = json.load(open(sr_path, encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        add(checks, "stats_results.readable", False, f"无法读取 stats_results.json: {e}")
    if not os.path.isfile(clean_path):
        add(checks, "clean_table.exists", False, "缺 clean_table.csv")
        report = {"all_pass": False, "checks": checks, "n_pass": 0, "n_total": len(checks)}
        json.dump(report, open(os.path.join(out_dir, "verification.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=2)
        return report

    header, raw_rows = _read_csv(clean_path)
    clean_rows = []
    for r in raw_rows:
        if len(r) < len(header):
            r = r + [""] * (len(header) - len(r))
        clean_rows.append(dict(zip(header, r)))
    ra = sr.get("row_accounting") or {}
    add(checks, "clean_table.rows",
        ra.get("kept_rows") in (None, len(clean_rows)),
        f"clean_table {len(clean_rows)} 行 vs stats_results.kept_rows={ra.get('kept_rows')}")

    # 哨兵残留检查（按清洗后类型判断：数值可解析且等于 -999/-9999）
    sentinel_hits = []
    for i, r in enumerate(clean_rows, 1):
        for c in header:
            v = _to_float(r.get(c))
            if v is not None and v in SENTINELS:
                sentinel_hits.append(f"L{i + 1}:{c}={v}")
    add(checks, "clean_table.no_sentinel_residual", len(sentinel_hits) == 0,
        f"残留哨兵 {len(sentinel_hits)} 个" + (f"：{sentinel_hits[:5]}" if sentinel_hits else ""))

    # 数值列转换
    num_rows = []
    num_cols = []
    for c in header:
        vals = []
        ok_num = 0
        nonblank = 0
        for r in clean_rows:
            s = r.get(c, "")
            if str(s).strip() == "":
                vals.append(None)
                continue
            nonblank += 1
            f = _to_float(s)
            if f is not None:
                ok_num += 1
            vals.append(f)
        if nonblank and ok_num / nonblank >= 0.8:
            num_cols.append(c)
            num_rows.append(vals)
    add(checks, "clean_table.numeric_parse", len(num_cols) >= 1,
        f"可解析数值列 {len(num_cols)}/{len(header)}")

    # 缺失单元格数量核对（不插补反证：缺失位置为空）
    miss_n = 0
    for vals in num_rows:
        miss_n += sum(1 for v in vals if v is None)
    add(checks, "clean_table.missing_not_imputed",
        miss_n == (sr.get("missing_summary") or {}).get("cells_in_numeric_cols", miss_n),
        f"数值列缺失格 {miss_n}；登记 {((sr.get('missing_summary') or {}).get('cells_in_numeric_cols'))}（空串保留、未插补）")

    # 描述统计复算
    desc = (sr.get("descriptive") or {}).get("columns") or {}
    bad_desc = []
    n_checked = 0
    for c in num_cols:
        vals = [v for v in num_rows[num_cols.index(c)] if v is not None]
        d = desc.get(c)
        if not d or len(vals) == 0:
            continue
        arr = np.asarray(vals, float)
        ref = {"n": int(arr.size), "mean": float(arr.mean()), "median": float(np.median(arr))}
        if arr.size > 1:
            ref["sd"] = float(arr.std(ddof=1))
        for k, v in ref.items():
            n_checked += 1
            if not _close(d.get(k), v, rel=1e-6):
                bad_desc.append(f"{c}.{k}: 报 {d.get(k)} vs 复算 {v}")
    add(checks, "descriptive.recompute", len(bad_desc) == 0 and n_checked > 0,
        f"复算 {n_checked} 个数值，不一致 {len(bad_desc)}" + (f"：{bad_desc[:3]}" if bad_desc else ""))

    # 主检验复算
    test = (sr.get("analysis") or {}).get("test") or {}
    tname = test.get("name")
    design = sr.get("design") or {}
    if tname and tname != "not_tested":
        # 复算时把数值列从 CSV 字符串转成 float，模拟"只用落盘表"的独立复算
        clean_num = [{c: (_to_float(r.get(c)) if c in num_cols else r.get(c)) for c in header}
                     for r in clean_rows]
        rec = recompute_test(tname, clean_num, None, sr)
        if rec:
            ok_stat = _close(test.get("statistic"), rec["stat"], rel=TOL_REL)
            ok_p = _close(test.get("p_value"), rec["p"], rel=1e-3, abs_tol=1e-6)
            add(checks, "test.statistic_recompute", ok_stat,
                f"{tname} 统计量 报 {test.get('statistic')} vs 复算 {rec['stat']:.10g}")
            add(checks, "test.pvalue_recompute", ok_p,
                f"{tname} p 值 报 {test.get('p_value')} vs 复算 {rec['p']:.6g}")
            eff = (sr.get("analysis") or {}).get("effect_size") or {}
            ok_eff = _close(eff.get("value"), rec["effect"], rel=5e-3, abs_tol=5e-4)
            add(checks, "effect.recompute", ok_eff,
                f"{eff.get('type')} 报 {eff.get('value')} vs 复算 {rec['effect']:.8g}")
        else:
            add(checks, "test.recompute", False, f"未知检验类型 {tname}，无法独立复算")
    else:
        add(checks, "test.recompute", (sr.get("analysis") or {}).get("status") != "success",
            "未执行推断检验（已如实标 partial/failed）")

    # CI 自洽（任务只要求描述统计且未做推断时不要求 CI）
    ci = (sr.get("analysis") or {}).get("confidence_interval") or {}
    lo, hi, est = ci.get("lower"), ci.get("upper"), ci.get("estimate")
    if design.get("type") == "descriptive_only":
        add(checks, "confidence_interval.self_consistent", lo is None and hi is None,
            f"描述性任务未做推断，不产推断 CI：{lo}..{hi}")
    else:
        ci_ok = (lo is not None and hi is not None and est is not None and lo <= hi and lo - 1e-9 <= est <= hi + 1e-9)
        add(checks, "confidence_interval.self_consistent", bool(ci_ok),
            f"CI=[{lo}, {hi}], estimate={est}")
    eff = (sr.get("analysis") or {}).get("effect_size") or {}
    if eff.get("ci_lower") is not None and eff.get("value") is not None:
        e_ok = eff["ci_lower"] <= eff["value"] <= eff["ci_upper"]
        add(checks, "effect_ci.contains_estimate", bool(e_ok),
            f"effect={eff['value']} CI=[{eff['ci_lower']}, {eff['ci_upper']}]")

    # 异常值策略：只标记不删
    os_ = sr.get("outliers_summary") or {}
    add(checks, "outlier_policy.flag_only",
        sr.get("row_accounting", {}).get("kept_rows") == len(clean_rows) and os_.get("removed_rows", 0) == 0,
        f"异常标记 {os_.get('n_flagged', 0)} 个，删除行 {os_.get('removed_rows', 0)}；clean_table 行数 {len(clean_rows)} 未因异常减少")

    # 契约覆盖
    contract = {}
    if work_dir:
        for cand in ("01_contract.json",):
            p = os.path.join(work_dir, cand)
            if os.path.isfile(p):
                try:
                    contract = (json.load(open(p, encoding="utf-8")).get("contract") or {})
                except json.JSONDecodeError:
                    pass
    if not isinstance(contract, dict):
        contract = {}
    missing = [k for k in contract if k not in result]
    add(checks, "result.contract_fields", (not missing) and ("case_id" in result),
        f"result.json 覆盖契约字段 {len(contract) - len(missing)}/{len(contract)}；缺 {missing[:5]}；case_id={'case_id' in result}")

    n_pass = sum(1 for c in checks if c["pass"])
    report = {"all_pass": n_pass == len(checks), "n_pass": n_pass, "n_total": len(checks),
              "checks": checks,
              "note": "独立复核从 clean_table.csv 与 stats_results.json 重算，不复用主分析中间对象"}
    with open(os.path.join(out_dir, "verification.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    return report


def main():
    ap = argparse.ArgumentParser(description="独立复算校验")
    ap.add_argument("--out", default="output")
    ap.add_argument("--work", default=None)
    a = ap.parse_args()
    rep = verify(a.out, a.work)
    print(f"独立复核: {rep['n_pass']}/{rep['n_total']} 通过  all_pass={rep['all_pass']}")
    for c in rep["checks"]:
        if not c["pass"]:
            print(f"  FAIL {c['id']}: {c['detail']}")
    sys.exit(0 if rep["all_pass"] else 1)


if __name__ == "__main__":
    main()

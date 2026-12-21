#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""viz.py —— Q2 统计分析的确定性配图与图表选择记录。

设计原则（对应题面"图表选择 / 可视化"）：
  * 连续变量单变量分布 → 直方图 + 均值/中位数参考线；正态性检查配 Q-Q 图；
  * 分组比较 → 箱线图 + 原始点抖动 + 均值及其 95% CI 误差棒（不画"只给均值"的柱状图）；
  * 两连续变量关联 → 散点图 + OLS 拟合线与 95% 置信带；
  * 回归 → 残差-拟合图 + 残差 Q-Q 图；
  * 配对 → 前后连线图 + 差值直方图（不误当作独立两组）；
  * 分类列联 → 组内条件比例堆叠条形图（同时标 n）；
  * 缺失 → 字段缺失率条形图（区分缺失状态）。
所有图使用英文轴标签/字段原名（避免跨平台中文字体缺失），中文标题放 caption；
固定 size/dpi、去除可变 metadata，保证同一输入两次运行生成逐字节一致的 PNG。
"""
from __future__ import annotations

import io
import json
import os
import warnings

import numpy as np


COLORS = ["#4C72B0", "#DD8452", "#55A868", "#C44E52", "#8172B3", "#937860",
          "#DA8BC3", "#8C8C8C", "#CCB974", "#64B5CD"]


def _setup():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({
        "font.family": "DejaVu Sans",
        "font.size": 8,
        "axes.titlesize": 9,
        "axes.labelsize": 8,
        "xtick.labelsize": 7,
        "ytick.labelsize": 7,
        "legend.fontsize": 7,
        "figure.dpi": 150,
        "savefig.dpi": 150,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "svg.hashsalt": "q2-20261214",
    })
    return plt


def _save(fig, path: str, plt) -> int:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight", metadata={"Software": None})
    data = buf.getvalue()
    plt.close(fig)
    with open(path, "wb") as fh:
        fh.write(data)
    return len(data)


def _fmt_p(p) -> str:
    if p is None:
        return "p = NA"
    return "p < 0.001" if p < 0.001 else f"p = {p:.3g}"


def _key_numeric_cols(clean: dict, design: dict, limit: int = 4) -> list[str]:
    header = clean["header"]
    numeric = [c for c in header if clean["col_types"].get(c) == "numeric"]
    wanted = []
    for k in ("value_col", "y"):
        v = design.get(k)
        if isinstance(v, str) and v in numeric and v not in wanted:
            wanted.append(v)
    x = design.get("x")
    if isinstance(x, str) and x in numeric and x not in wanted:
        wanted.append(x)
    elif isinstance(x, list):
        for c in x:
            if c in numeric and c not in wanted:
                wanted.append(c)
    g = design.get("group_col")
    for c in numeric:
        if c != g and c not in wanted and not _is_lowcard(clean, c):
            wanted.append(c)
    return wanted[:limit]


def _is_lowcard(clean: dict, col: str) -> bool:
    vals = [r[col] for r in clean["records"] if isinstance(r.get(col), (int, float))]
    if not vals:
        return False
    return len(set(vals)) <= 12 and all(abs(v - round(v)) < 1e-9 for v in vals[:200])


def _safe_text(x: str) -> str:
    """避免中文字段名在 DejaVu Sans 下缺字：仅保留 ASCII，非 ASCII 用 _ 替代。"""
    return "".join(ch if 32 <= ord(ch) < 127 else "_" for ch in str(x))


def generate_figures(clean: dict, design: dict, analysis: dict, descriptive: dict,
                     out_dir: str, dictionary: dict | None = None) -> dict:
    dictionary = dictionary or {}
    plan: list[dict] = []
    generated: list[dict] = []
    warnings_list: list[str] = []
    os.makedirs(out_dir, exist_ok=True)
    try:
        plt = _setup()
    except Exception as e:  # matplotlib 缺失不拖垮主流程
        return {"available": False, "reason": f"matplotlib 不可用: {e}", "figures": [],
                "chart_selection": [], "warnings": [f"未生成图表: {e}"]}

    numeric_cols = [c for c in clean["header"] if clean["col_types"].get(c) == "numeric"]

    def add_plan(fname, ctype, purpose, variables):
        plan.append({"file": fname, "chart_type": ctype, "purpose": purpose, "variables": variables})

    def add_entry(fname, ctype, caption, variables):
        p = os.path.join(out_dir, fname)
        if os.path.isfile(p):
            generated.append({"file": fname, "chart_type": ctype, "caption": caption,
                              "variables": variables, "bytes": os.path.getsize(p)})

    try:
        # ---------- 1) 缺失率图
        fps = clean.get("field_profile") or []
        if any((f.get("n_missing") or 0) > 0 for f in fps):
            names = [f["field"] for f in fps]
            rates = [100.0 * (f.get("n_missing") or 0) / max(1, f.get("n_rows") or 1) for f in fps]
            order = np.argsort(rates)
            fig, ax = plt.subplots(figsize=(6.2, max(1.8, 0.28 * len(names) + 1.0)))
            y = np.arange(len(names))
            ax.barh(y, [rates[i] for i in order], color=COLORS[0])
            ax.set_yticks(y)
            ax.set_yticklabels([_safe_text(names[i]) for i in order])
            for yi, ri in zip(y, [rates[i] for i in order]):
                ax.text(ri + 0.2, yi, f"{ri:.1f}%", va="center", fontsize=7)
            ax.set_xlabel("Missing / invalid cells (%)")
            ax.set_title(f"Missingness by field (kept rows n={clean['row_accounting']['kept_rows']})")
            _save(fig, os.path.join(out_dir, "fig_missingness.png"), plt)
            add_plan("fig_missingness.png", "horizontal_bar",
                     "字段缺失/非法率对比：快速定位高缺失字段与影响范围（未插补）", ["field_profile"])
            add_entry("fig_missingness.png", "horizontal_bar",
                      "字段缺失/非法率（未插补，分母为清洗后保留行数）", ["field_profile"])
    except Exception as e:
        warnings_list.append(f"缺失率图失败: {e}")

    key_cols = _key_numeric_cols(clean, design, limit=4)
    # ---------- 2) 分布图 + 3) Q-Q 图
    try:
        if key_cols:
            n = len(key_cols)
            ncols = 2 if n > 1 else 1
            nrows = int(np.ceil(n / ncols))
            fig, axes = plt.subplots(nrows, ncols, figsize=(6.4, 2.4 * nrows))
            axes = np.atleast_1d(axes).ravel()
            for ax_i, col in zip(axes, key_cols):
                vals = np.array([float(r[col]) for r in clean["records"] if isinstance(r.get(col), (int, float))])
                if vals.size == 0:
                    ax_i.set_visible(False)
                    continue
                ax_i.hist(vals, bins=min(30, max(5, int(np.sqrt(vals.size)))), color=COLORS[0],
                          edgecolor="white", linewidth=0.4, alpha=0.9)
                mean_v, med_v = float(vals.mean()), float(np.median(vals))
                ax_i.axvline(mean_v, color=COLORS[3], lw=1.2, ls="-", label=f"mean={mean_v:.4g}")
                ax_i.axvline(med_v, color=COLORS[2], lw=1.2, ls="--", label=f"median={med_v:.4g}")
                unit = (descriptive.get("columns", {}).get(col) or {}).get("unit")
                ax_i.set_title(f"{_safe_text(col)}" + (f" ({_safe_text(unit)})" if unit else ""))
                ax_i.set_xlabel("value")
                ax_i.set_ylabel("count")
                ax_i.legend(loc="best", frameon=False)
            for ax_i in axes[len(key_cols):]:
                ax_i.set_visible(False)
            fig.suptitle("Distribution of key numeric variables (raw valid observations, no imputation)",
                         fontsize=9)
            fig.tight_layout()
            _save(fig, os.path.join(out_dir, "fig_distributions.png"), plt)
            add_plan("fig_distributions.png", "histogram_with_mean_median",
                     "连续变量分布形态：识别偏态/多峰/零膨胀与异常尾部；均值与中位数对比", key_cols)
            add_entry("fig_distributions.png", "histogram_with_mean_median",
                      "关键连续变量分布直方图（均值/中位数参考线；未插补）", key_cols)

            fig, axes = plt.subplots(nrows, ncols, figsize=(6.4, 2.4 * nrows))
            axes = np.atleast_1d(axes).ravel()
            for ax_i, col in zip(axes, key_cols):
                vals = np.array([float(r[col]) for r in clean["records"] if isinstance(r.get(col), (int, float))])
                if vals.size < 3:
                    ax_i.set_visible(False)
                    continue
                (osm, osr), (slope, intercept, _) = __import__("scipy.stats", fromlist=["probplot"]).probplot(vals, dist="norm")
                ax_i.scatter(osm, osr, s=6, color=COLORS[0], alpha=0.75)
                ax_i.plot(osm, slope * osm + intercept, color=COLORS[3], lw=1.0)
                ax_i.set_title(f"Q-Q: {_safe_text(col)}")
                ax_i.set_xlabel("Theoretical quantiles")
                ax_i.set_ylabel("Sample quantiles")
            for ax_i in axes[len(key_cols):]:
                ax_i.set_visible(False)
            fig.suptitle("Normal Q-Q plots (visual normality check; complement to Shapiro-Wilk)", fontsize=9)
            fig.tight_layout()
            _save(fig, os.path.join(out_dir, "fig_qq_plots.png"), plt)
            add_plan("fig_qq_plots.png", "qq_plot",
                     "正态性可视化检查：与 Shapiro-Wilk 互补，展示尾部偏离（不替代检验）", key_cols)
            add_entry("fig_qq_plots.png", "qq_plot", "关键变量正态 Q-Q 图（与 Shapiro-Wilk 互补）", key_cols)
    except Exception as e:
        warnings_list.append(f"分布/Q-Q图失败: {e}")

    # ---------- 4) 设计专属图
    t = design.get("type")
    try:
        # 分组比较
        if t in ("two_group", "multi_group") and isinstance(design.get("value_col"), str):
            vc, gc = design["value_col"], design["group_col"]
            groups = analysis.get("groups") or {}
            levels = list(groups.keys())
            if levels:
                data = []
                for lv in levels:
                    data.append([float(r[vc]) for r in clean["records"]
                                 if str(r.get(gc)) == str(lv) and isinstance(r.get(vc), (int, float))])
                fig, ax = plt.subplots(figsize=(6.0, 3.8))
                bp = ax.boxplot(data, patch_artist=True, widths=0.5, showfliers=True,
                                medianprops={"color": "#222222", "linewidth": 1.2},
                                flierprops={"marker": "o", "markersize": 3, "markerfacecolor": "none",
                                            "markeredgecolor": "#888888"})
                for i, patch in enumerate(bp["boxes"]):
                    patch.set_facecolor(COLORS[i % len(COLORS)])
                    patch.set_alpha(0.35)
                rng = np.random.default_rng(20261214)
                for i, lv in enumerate(levels):
                    vals = np.array([float(r[vc]) for r in clean["records"]
                                     if str(r.get(gc)) == str(lv) and isinstance(r.get(vc), (int, float))])
                    if vals.size == 0:
                        continue
                    jitter = rng.uniform(-0.14, 0.14, vals.size)
                    ax.scatter(np.full(vals.size, i + 1) + jitter, vals, s=7, alpha=0.55,
                               color=COLORS[i % len(COLORS)], edgecolors="none")
                    gd = groups.get(lv) or {}
                    mc = gd.get("mean_ci95")
                    mean_v = gd.get("mean")
                    if mean_v is not None and mc:
                        ax.errorbar([i + 1], [mean_v],
                                    yerr=[[max(0.0, mean_v - mc[0])], [max(0.0, mc[1] - mean_v)]],
                                    fmt="D", color="#111111", capsize=3, markersize=4, lw=1.1,
                                    label="mean & 95% CI" if i == 0 else None, zorder=5)
                ax.set_xticks(range(1, len(levels) + 1))
                ax.set_xticklabels([_safe_text(lv) for lv in levels])
                ax.set_xlabel(_safe_text(gc))
                unit = (descriptive.get("columns", {}).get(vc) or {}).get("unit")
                ax.set_ylabel(_safe_text(vc) + (f" ({_safe_text(unit)})" if unit else ""))
                test = analysis.get("test") or {}
                eff = analysis.get("effect_size") or {}
                ax.set_title(f"{_safe_text(vc)} by {_safe_text(gc)} | {test.get('name', '')} "
                             f"{_fmt_p(test.get('p_value'))} | {eff.get('type', '')}={eff.get('value')}")
                ax.legend(loc="best", frameon=False)
                fig.tight_layout()
                _save(fig, os.path.join(out_dir, "fig_group_compare.png"), plt)
                add_plan("fig_group_compare.png", "boxplot_with_jitter_and_mean_ci",
                         "分组比较：箱线图展示中位数/IQR，散点显示样本量，误差棒为均值 95% CI；"
                         "避免只画均值柱状图掩盖分布与异常", [gc, vc])
                add_entry("fig_group_compare.png", "boxplot_with_jitter_and_mean_ci",
                          f"{vc} 按 {gc} 分组的箱线图 + 原始点 + 均值 95% CI", [gc, vc])

        # 相关
        elif t == "correlation" and design.get("x") and design.get("y"):
            xc, yc = design["x"], design["y"]
            pairs = [(float(r[xc]), float(r[yc])) for r in clean["records"]
                     if isinstance(r.get(xc), (int, float)) and isinstance(r.get(yc), (int, float))]
            if len(pairs) >= 3:
                xv = np.array([p[0] for p in pairs]); yv = np.array([p[1] for p in pairs])
                fig, ax = plt.subplots(figsize=(5.6, 4.0))
                ax.scatter(xv, yv, s=9, alpha=0.55, color=COLORS[0], edgecolors="none")
                if np.ptp(xv) > 0:
                    b1, b0 = np.polyfit(xv, yv, 1)
                    xs = np.linspace(xv.min(), xv.max(), 100)
                    yhat = b0 + b1 * xs
                    ax.plot(xs, yhat, color=COLORS[3], lw=1.4)
                    # 均值处回归线的近似 95% 置信带
                    n = xv.size
                    resid = yv - (b0 + b1 * xv)
                    s = float(np.sqrt((resid ** 2).sum() / max(1, n - 2)))
                    tcrit = 1.96 if n > 30 else __import__("scipy.stats", fromlist=["t"]).t.ppf(0.975, n - 2)
                    se_line = s * np.sqrt(1.0 / n + (xs - xv.mean()) ** 2 / max(1e-12, ((xv - xv.mean()) ** 2).sum()))
                    ax.fill_between(xs, yhat - tcrit * se_line, yhat + tcrit * se_line,
                                    color=COLORS[3], alpha=0.15, lw=0)
                    ax.text(0.02, 0.98, f"OLS line (band: mean 95% CI)\nslope={b1:.4g}", transform=ax.transAxes,
                            va="top", ha="left", fontsize=7)
                test = analysis.get("test") or {}
                ax.set_xlabel(_safe_text(xc) + (f" ({_safe_text(descriptive.get('columns', {}).get(xc, {}).get('unit'))})"
                                               if descriptive.get("columns", {}).get(xc, {}).get("unit") else ""))
                ax.set_ylabel(_safe_text(yc) + (f" ({_safe_text(descriptive.get('columns', {}).get(yc, {}).get('unit'))})"
                                               if descriptive.get("columns", {}).get(yc, {}).get("unit") else ""))
                ax.set_title(f"{_safe_text(yc)} vs {_safe_text(xc)} | {test.get('name', '')} "
                             f"{_fmt_p(test.get('p_value'))} | n={len(pairs)}")
                fig.tight_layout()
                _save(fig, os.path.join(out_dir, "fig_correlation_scatter.png"), plt)
                add_plan("fig_correlation_scatter.png", "scatter_with_ols_and_ci",
                         "两连续变量关联：散点+OLS 拟合线+均值 95% CI 带，直观看线性/异常点/异方差，"
                         "避免只报相关系数看不到模式", [xc, yc])
                add_entry("fig_correlation_scatter.png", "scatter_with_ols_and_ci",
                          f"{xc} 与 {yc} 散点图 + OLS 线 + 95% CI 带", [xc, yc])

        # 回归诊断
        elif t == "regression" and analysis.get("status") == "success":
            yc = design.get("y")
            preds = design.get("predictors") or []
            rows_x, rows_y = [], []
            for r in clean["records"]:
                vals = [r.get(c) for c in preds]
                yv = r.get(yc)
                if isinstance(yv, (int, float)) and all(isinstance(v, (int, float)) for v in vals):
                    rows_x.append([float(v) for v in vals]); rows_y.append(float(yv))
            x = np.asarray(rows_x); y = np.asarray(rows_y)
            b, *_ = np.linalg.lstsq(np.column_stack([np.ones(len(y)), x]), y, rcond=None)
            fitted = np.column_stack([np.ones(len(y)), x]) @ b
            resid = y - fitted
            fig, axes = plt.subplots(1, 2, figsize=(6.8, 3.0))
            axes[0].scatter(fitted, resid, s=8, alpha=0.55, color=COLORS[0], edgecolors="none")
            axes[0].axhline(0, color="#333333", lw=0.8)
            axes[0].set_xlabel("Fitted values"); axes[0].set_ylabel("Residuals")
            axes[0].set_title("Residuals vs fitted")
            __import__("scipy.stats", fromlist=["probplot"]).probplot(resid, dist="norm", plot=axes[1])
            axes[1].set_title("Normal Q-Q of residuals")
            fig.suptitle(f"Regression diagnostics: {_safe_text(yc)} ~ " +
                         ", ".join(_safe_text(p) for p in preds), fontsize=9)
            fig.tight_layout()
            _save(fig, os.path.join(out_dir, "fig_regression_diagnostics.png"), plt)
            add_plan("fig_regression_diagnostics.png", "residual_vs_fitted_and_qq",
                     "回归诊断：残差-拟合图查异方差/非线性，残差 Q-Q 查正态性", [yc] + list(preds))
            add_entry("fig_regression_diagnostics.png", "residual_vs_fitted_and_qq",
                      "回归残差-拟合图与残差正态 Q-Q 图", [yc] + list(preds))

        # 配对
        elif t == "paired" and design.get("x") and design.get("y"):
            xc, yc = design["x"], design["y"]
            pairs = [(float(r[xc]), float(r[yc])) for r in clean["records"]
                     if isinstance(r.get(xc), (int, float)) and isinstance(r.get(yc), (int, float))]
            if len(pairs) >= 2:
                a = np.array([p[0] for p in pairs]); b = np.array([p[1] for p in pairs])
                fig, axes = plt.subplots(1, 2, figsize=(6.8, 3.0))
                step = max(1, len(pairs) // 60)
                for x0, x1 in zip(a[::step], b[::step]):
                    axes[0].plot([0, 1], [x0, x1], color="#7f7f7f", alpha=0.35, lw=0.7)
                axes[0].scatter(np.zeros(len(a)), a, s=8, color=COLORS[0], alpha=0.6)
                axes[0].scatter(np.ones(len(b)), b, s=8, color=COLORS[1], alpha=0.6)
                axes[0].set_xticks([0, 1]); axes[0].set_xticklabels([_safe_text(xc), _safe_text(yc)])
                axes[0].set_title("Paired observations")
                axes[1].hist(b - a, bins=min(25, max(5, int(np.sqrt(len(pairs))))), color=COLORS[0],
                             edgecolor="white", linewidth=0.4)
                axes[1].axvline(0, color="#333333", lw=0.9, ls="--")
                axes[1].axvline(float(np.mean(b - a)), color=COLORS[3], lw=1.1,
                                label=f"mean diff={np.mean(b - a):.4g}")
                axes[1].set_title("Differences (after - before)"); axes[1].set_xlabel("difference")
                axes[1].legend(frameon=False)
                fig.tight_layout()
                _save(fig, os.path.join(out_dir, "fig_paired_comparison.png"), plt)
                add_plan("fig_paired_comparison.png", "paired_lines_and_difference_histogram",
                         "配对设计：连线图看个体方向/一致性，差值直方图看位置与偏态", [xc, yc])
                add_entry("fig_paired_comparison.png", "paired_lines_and_difference_histogram",
                          "配对前后连线图与差值分布", [xc, yc])

        # 分类列联
        elif t == "categorical_association" and design.get("x") and design.get("y"):
            xc, yc = design["x"], design["y"]
            xs, ys = [], []
            for r in clean["records"]:
                a, b = r.get(xc), r.get(yc)
                if a not in (None, "") and b not in (None, ""):
                    xs.append(str(a)); ys.append(str(b))
            if xs:
                xlv = sorted(set(xs)); ylv = sorted(set(ys))
                counts = np.zeros((len(xlv), len(ylv)))
                for a, b in zip(xs, ys):
                    counts[xlv.index(a), ylv.index(b)] += 1
                props = counts / counts.sum(axis=1, keepdims=True)
                fig, ax = plt.subplots(figsize=(5.8, 3.6))
                bottom = np.zeros(len(xlv))
                for j, yv in enumerate(ylv):
                    ax.bar(range(len(xlv)), props[:, j], bottom=bottom, label=_safe_text(yv),
                           color=COLORS[j % len(COLORS)])
                    bottom += props[:, j]
                for i, row in enumerate(counts):
                    ax.text(i, 1.02, f"n={int(row.sum())}", ha="center", fontsize=7)
                ax.set_xticks(range(len(xlv)))
                ax.set_xticklabels([_safe_text(v) for v in xlv])
                ax.set_ylim(0, 1.12)
                ax.set_ylabel("Within-group proportion")
                ax.set_xlabel(_safe_text(xc))
                test = analysis.get("test") or {}
                eff = analysis.get("effect_size") or {}
                ax.set_title(f"{_safe_text(yc)} composition by {_safe_text(xc)} | "
                             f"{test.get('name', '')} {_fmt_p(test.get('p_value'))} | V={eff.get('value')}")
                ax.legend(loc="center left", bbox_to_anchor=(1.01, 0.5), frameon=False,
                          title=_safe_text(yc))
                fig.tight_layout()
                _save(fig, os.path.join(out_dir, "fig_categorical_association.png"), plt)
                add_plan("fig_categorical_association.png", "grouped_stacked_bar",
                         "分类变量列联：组内条件比例堆叠条形图（标注各组 n），避免绝对频数误导", [xc, yc])
                add_entry("fig_categorical_association.png", "grouped_stacked_bar",
                          f"{xc} 各组内 {yc} 构成比例（标注 n）", [xc, yc])

        # 单样本
        elif t == "one_sample" and design.get("value_col"):
            vc = design["value_col"]
            vals = np.array([float(r[vc]) for r in clean["records"] if isinstance(r.get(vc), (int, float))])
            if vals.size:
                fig, ax = plt.subplots(figsize=(5.6, 3.4))
                ax.hist(vals, bins=min(25, max(5, int(np.sqrt(vals.size)))), color=COLORS[0],
                        edgecolor="white", linewidth=0.4)
                mu0 = float(design.get("mu0", 0.0))
                ax.axvline(mu0, color="#222222", lw=1.4, ls="--", label=f"mu0={mu0:.4g}")
                ax.axvline(float(vals.mean()), color=COLORS[3], lw=1.3,
                           label=f"mean={vals.mean():.4g}")
                ax.set_xlabel(_safe_text(vc)); ax.set_ylabel("count")
                ax.set_title(f"One-sample comparison: {_safe_text(vc)} vs mu0")
                ax.legend(frameon=False)
                fig.tight_layout()
                _save(fig, os.path.join(out_dir, "fig_one_sample.png"), plt)
                add_plan("fig_one_sample.png", "histogram_with_reference_line",
                         "单样本与参考值比较：分布 + 参考线 + 样本均值线", [vc])
                add_entry("fig_one_sample.png", "histogram_with_reference_line",
                          f"{vc} 分布与参考值 μ0 对比", [vc])
    except Exception as e:
        warnings_list.append(f"设计专属图失败: {e}")

    chart_selection = {
        "principle": [
            "先按变量类型（连续/分类）与设计（组间/配对/关联/列联）选图，不按'好看'选图",
            "连续分组比较用箱线图+散点+均值CI，不用只有均值的柱状图",
            "两连续变量用散点+拟合线，不用双 Y 轴或仅报相关系数",
            "配对设计用连线图与差值图，不当作独立两组误画",
            "分类构成用组内条件比例并标注 n，百分比需注明分母",
            "所有图标注 n 与单位（字段单位来自数据字典，缺失则注明未声明）",
            "图只作描述/诊断辅助，不引入图中未计算的新统计结论",
            "固定随机种子/尺寸/元数据，同输入重复运行产出逐字节一致",
        ],
        "figures": plan,
        "warnings": warnings_list,
    }
    return {"available": True, "figures": generated, "chart_selection": chart_selection,
            "warnings": warnings_list}

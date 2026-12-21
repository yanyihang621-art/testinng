#!/usr/bin/env python3
"""Publication-grade scientific visualization engine.

Reads a machine-readable visualization plan (JSON), loads tabular data (SQLite
or CSV), and produces publication-ready figures with correct axes, units, error
bars, significance marks, and captions. Exports vector (PDF/SVG) plus a 300-dpi
PNG preview, and writes result.json / report.md / provenance.json so every visual
element can be traced back to the source data.

Dependencies: numpy, scipy, matplotlib (scientific-python). Stdlib sqlite3/csv.
Deterministic: no random sampling; stable group ordering.
"""
import argparse
import csv
import datetime
import hashlib
import json
import math
import sqlite3
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy import stats

SCRIPT_VERSION = "1.0.0"

# Colorblind-safe + grayscale-distinguishable categorical palette (Okabe-Ito).
PALETTE = ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7", "#56B4E9",
           "#F0E442", "#999999"]

# CJK-capable font candidates, best-effort; falls back to DejaVu Sans.
_FONT_CANDIDATES = ["Noto Sans CJK SC", "Noto Sans CJK", "WenQuanYi Zen Hei",
                    "Source Han Sans SC", "Microsoft YaHei", "SimHei",
                    "Arial Unicode MS", "DejaVu Sans"]
for _f in _FONT_CANDIDATES:
    try:
        from matplotlib import font_manager
        if any(_f.lower() in x.name.lower() for x in font_manager.fontManager.ttflist):
            plt.rcParams["font.sans-serif"] = [_f] + list(plt.rcParams["font.sans-serif"])
            break
    except Exception:  # noqa: BLE001
        pass
plt.rcParams["axes.unicode_minus"] = False
plt.rcParams["font.size"] = 8
plt.rcParams["axes.labelsize"] = 9
plt.rcParams["axes.titlesize"] = 9
plt.rcParams["legend.fontsize"] = 7
plt.rcParams["xtick.labelsize"] = 7
plt.rcParams["ytick.labelsize"] = 7
plt.rcParams["axes.linewidth"] = 0.6
plt.rcParams["xtick.major.width"] = 0.6
plt.rcParams["ytick.major.width"] = 0.6
# Publication export: embed TrueType (Type 42) fonts, not Type 3 glyph programs.
plt.rcParams["pdf.fonttype"] = 42
plt.rcParams["ps.fonttype"] = 42


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def try_float(x):
    if x is None:
        return None
    s = str(x).strip()
    if s == "":
        return None
    try:
        return float(s)
    except ValueError:
        try:
            return float(s.replace(",", ""))
        except ValueError:
            return None


_DATE_FORMATS = ["%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S",
                 "%Y-%m-%dT%H:%M:%S", "%d.%m.%Y", "%m/%d/%Y"]


def try_datetime(x):
    """Parse a datetime/date string; return datetime.datetime or None."""
    if x is None:
        return None
    s = str(x).strip()
    if not s:
        return None
    for f in _DATE_FORMATS:
        try:
            return datetime.datetime.strptime(s, f)
        except ValueError:
            continue
    try:
        return datetime.datetime.fromisoformat(s)
    except ValueError:
        return None


def rel_luminance(hex_color):
    """sRGB relative luminance in [0,1] for grayscale-distinguishability checks."""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def grayscale_check(n_colors):
    """Adjacent-pair luminance gaps for the first n_colors of the palette."""
    pairs = []
    ok = True
    for i in range(min(n_colors, len(PALETTE)) - 1):
        gap = abs(rel_luminance(PALETTE[i]) - rel_luminance(PALETTE[i + 1]))
        pairs.append({"pair": [PALETTE[i], PALETTE[i + 1]], "luminance_gap": round(gap, 3)})
        if gap < 0.1:
            ok = False
    return {"grayscale_ok": ok, "luminance_gaps": pairs}


def fmt_p(p):
    if p is None:
        return "p=NA"
    if p < 0.0001:
        return "p<0.0001"
    return f"p={p:.4f}"


def stars(p):
    if p is None:
        return "ns"
    if p < 0.001:
        return "***"
    if p < 0.01:
        return "**"
    if p < 0.05:
        return "*"
    return "ns"


def load_data(cfg, work_dir: Path):
    kind = (cfg.get("kind") or "csv").lower()
    path = work_dir / cfg["path"]
    if kind in ("sqlite", "db", "sqlite3"):
        conn = sqlite3.connect(str(path))
        cur = conn.cursor()
        tables = [r[0] for r in cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()]
        table = cfg.get("table")
        if table not in tables:
            table = tables[0] if tables else None
        if table is None:
            conn.close()
            return [], [], None
        rows = cur.execute(f'SELECT * FROM "{table}"').fetchall()
        cols = [d[0] for d in cur.description]
        conn.close()
        return cols, [list(r) for r in rows], table
    text = path.read_text(encoding="utf-8", errors="replace")
    if text.startswith("\ufeff"):
        text = text[1:]
    first = text.splitlines()[0] if text.splitlines() else ""
    delim = cfg.get("delimiter") or ("," if "," in first else "\t")
    reader = csv.reader(text.splitlines(), delimiter=delim)
    raw = [r for r in reader]
    if not raw:
        return [], [], None
    cols = [c.strip() for c in raw[0]]
    return cols, raw[1:], None


def col_arrays(cols, rows):
    return {c: [r[i] if i < len(r) else "" for r in rows] for i, c in enumerate(cols)}


def summary(x, alpha=0.05):
    x = np.asarray([v for v in x if v is not None and not math.isnan(v)], dtype=float)
    n = len(x)
    if n == 0:
        return {"n": 0, "mean": None, "sd": None, "se": None, "ci": None}
    m = float(np.mean(x))
    sd = float(np.std(x, ddof=1)) if n > 1 else 0.0
    se = sd / math.sqrt(n) if n > 1 else None
    ci = None
    if n >= 2 and sd > 0:
        tcrit = stats.t.ppf(1 - alpha / 2, n - 1)
        ci = tcrit * se
    return {"n": int(n), "mean": m, "sd": sd, "se": se, "ci": ci}


def error_values(groups, errtype):
    if errtype == "sd":
        return [summary(g)["sd"] or 0 for g in groups]
    if errtype == "ci":
        return [summary(g)["ci"] or 0 for g in groups]
    return [summary(g)["se"] or 0 for g in groups]  # se default


def err_label(errtype):
    return {"sd": "SD", "se": "SEM", "ci": "95% CI"}.get(errtype, "SEM")


def group_significance(groups, order, alpha=0.05):
    """Return (overall_p, sig_pairs) with a sensible test choice.

    Never draws an undefined test: a group with n<3 makes normality
    unverifiable, so no significance test is run and the reason is stated.
    """
    if len(order) < 2:
        return None, []
    if any(len(g) < 3 for g in groups):
        return {"p": None, "method": "not run (a group has n<3; normality unverifiable)"}, []
    try:
        normal = all((stats.shapiro(g)[1] > alpha) for g in groups if len(g) >= 3)
        if len(order) == 2:
            a, b = groups[0], groups[1]
            lev = stats.levene(a, b)
            if normal:
                t = stats.ttest_ind(a, b, equal_var=(lev.pvalue > alpha))
                p = float(t.pvalue)
                method = "t-test" if lev.pvalue > alpha else "Welch t-test"
            else:
                u = stats.mannwhitneyu(a, b, alternative="two-sided")
                p = float(u.pvalue)
                method = "Mann-Whitney U"
            return {"p": p, "method": method}, [{"pair": [order[0], order[1]], "p": p}]
        lev = stats.levene(*groups)
        if normal and lev.pvalue > alpha:
            F = stats.f_oneway(*groups)
            overall = {"p": float(F.pvalue), "method": "one-way ANOVA"}
            pairs = []
            try:
                tuk = stats.tukey_hsd(*groups)
                for i in range(len(order)):
                    for j in range(i + 1, len(order)):
                        pairs.append({"pair": [order[i], order[j]],
                                      "p": float(tuk.pvalue[i, j])})
            except Exception:  # noqa: BLE001
                pairs = []
            return overall, pairs
        H = stats.kruskal(*groups)
        overall = {"p": float(H.pvalue), "method": "Kruskal-Wallis"}
        pairs = dunn_pairs(groups, order)
        return overall, pairs
    except Exception as e:  # noqa: BLE001
        return {"p": None, "method": f"not run ({e})"}, []


def dunn_pairs(groups, order):
    allv = []
    for g in groups:
        allv.extend(g)
    n = len(allv)
    ranks = stats.rankdata(allv)
    rm = {}
    idx = 0
    for i, g in enumerate(groups):
        rm[order[i]] = float(np.mean(ranks[idx:idx + len(g)]))
        idx += len(g)
    pairs = []
    for i in range(len(order)):
        for j in range(i + 1, len(order)):
            gi, gj = order[i], order[j]
            ni, nj = len(groups[i]), len(groups[j])
            denom = math.sqrt((n * (n + 1) / 12.0) * (1.0 / ni + 1.0 / nj))
            if denom == 0:
                continue
            z = (rm[gi] - rm[gj]) / denom
            p = 2 * (1 - stats.norm.cdf(abs(z)))
            pairs.append({"pair": [gi, gj], "p": float(p)})
    return pairs


# ---------------------------------------------------------------------------
# figure builders
# ---------------------------------------------------------------------------

def _setup_axes(ax, spec, x, y):
    if spec.get("xlabel"):
        xl = spec["xlabel"] + (f" ({spec['xunit']})" if spec.get("xunit") else "")
        ax.set_xlabel(xl)
    else:
        ax.set_xlabel(str(x) if x else "")
    if spec.get("ylabel"):
        yl = spec["ylabel"] + (f" ({spec['yunit']})" if spec.get("yunit") else "")
        ax.set_ylabel(yl)
    else:
        ax.set_ylabel(str(y) if y else "")
    if spec.get("log_x"):
        ax.set_xscale("log")
    if spec.get("log_y"):
        ax.set_yscale("log")


def plot_bar(fig, ax, ca, spec):
    x, y, hue = spec.get("x"), spec.get("y"), spec.get("hue")
    if hue:
        return _bar_hue(fig, ax, ca, spec)
    cats = sorted({str(v).strip() for v in ca[x] if str(v).strip() != ""})
    vals = {c: [try_float(v) for v, g in zip(ca[y], ca[x]) if str(g).strip() == c]
            for c in cats}
    groups = [[v for v in vals[c] if v is not None] for c in cats]
    means = [summary(g)["mean"] if g else None for g in groups]
    errs = [summary(g)[err_label_key(spec)] if g else None for g in groups]
    errtype = spec.get("errorbar", "sd")
    errs = error_values(groups, errtype)
    bars = ax.bar(cats, [m if m is not None else 0 for m in means],
                  yerr=errs, capsize=2.5, color=PALETTE[:len(cats)],
                  edgecolor="black", linewidth=0.5, error_kw={"linewidth": 0.7})
    ax.set_ylim(0, None)  # no truncated baseline for bars
    _setup_axes(ax, spec, x, y)
    rotated = False
    if len(cats) > 8:  # too many categories: rotate instead of cramming
        for lbl in ax.get_xticklabels():
            lbl.set_rotation(45)
            lbl.set_ha("right")
        rotated = True
    overall, pairs = group_significance(groups, cats)
    n_per = {c: summary(g)["n"] for c, g in zip(cats, groups)}
    annotate = draw_sig(ax, cats, means, errs, pairs) if pairs else ""
    return {"type": "bar", "groups": cats, "n_per_group": n_per,
            "means": {c: round(m, 4) for c, m in zip(cats, means) if m is not None},
            "errorbar": err_label(errtype), "overall_test": overall,
            "significant_pairs": [p for p in pairs if p["p"] is not None and p["p"] < 0.05],
            "annotate": annotate, "labels_rotated": rotated,
            "grayscale": grayscale_check(len(cats))}


def err_label_key(spec):
    return spec.get("errorbar", "sd")


def _bar_hue(fig, ax, ca, spec):
    x, y, hue = spec.get("x"), spec.get("y"), spec.get("hue")
    import collections
    cats = sorted({str(v).strip() for v in ca[x] if str(v).strip() != ""})
    hues = sorted({str(v).strip() for v in ca[hue] if str(v).strip() != ""})
    xpos = np.arange(len(cats))
    w = 0.8 / len(hues)
    for i, h in enumerate(hues):
        means = []
        errs = []
        for c in cats:
            g = [try_float(v) for v, a, b in zip(ca[y], ca[x], ca[hue])
                 if str(a).strip() == c and str(b).strip() == h]
            g = [v for v in g if v is not None]
            s = summary(g)
            means.append(s["mean"] if s["mean"] is not None else 0)
            errs.append(error_values([g], err_label_key(spec))[0])
        ax.bar(xpos + (i - (len(hues) - 1) / 2) * w, means, w, yerr=errs,
               capsize=2, label=h, color=PALETTE[i % len(PALETTE)],
               edgecolor="black", linewidth=0.5)
    ax.set_xticks(xpos)
    ax.set_xticklabels(cats)
    ax.set_ylim(0, None)
    ax.legend(title=hue, frameon=False)
    _setup_axes(ax, spec, x, y)
    return {"type": "bar", "hue": hue, "groups": cats, "hue_levels": hues}


def plot_box(fig, ax, ca, spec):
    x, y = spec.get("x"), spec.get("y")
    cats = sorted({str(v).strip() for v in ca[x] if str(v).strip() != ""})
    data = [[try_float(v) for v, g in zip(ca[y], ca[x]) if str(g).strip() == c]
            for c in cats]
    data = [[v for v in g if v is not None] for g in data]
    bp = ax.boxplot(data, tick_labels=cats, patch_artist=True,
                    medianprops=dict(color="black", linewidth=0.9))
    for patch, c in zip(bp["boxes"], PALETTE[:len(cats)]):
        patch.set_facecolor(c)
        patch.set_alpha(0.7)
    _setup_axes(ax, spec, x, y)
    overall, pairs = group_significance(data, cats)
    return {"type": "box", "groups": cats,
            "n_per_group": {c: len(g) for c, g in zip(cats, data)},
            "overall_test": overall,
            "significant_pairs": [p for p in pairs if p["p"] is not None and p["p"] < 0.05],
            "grayscale": grayscale_check(len(cats))}


def plot_violin(fig, ax, ca, spec):
    x, y = spec.get("x"), spec.get("y")
    cats = sorted({str(v).strip() for v in ca[x] if str(v).strip() != ""})
    data = [[try_float(v) for v, g in zip(ca[y], ca[x]) if str(g).strip() == c]
            for c in cats]
    data = [[v for v in g if v is not None] for g in data]
    parts = ax.violinplot(data, showmedians=True)
    for pc, c in zip(parts["bodies"], PALETTE[:len(cats)]):
        pc.set_facecolor(c)
        pc.set_alpha(0.6)
    ax.set_xticks(range(1, len(cats) + 1))
    ax.set_xticklabels(cats)
    _setup_axes(ax, spec, x, y)
    return {"type": "violin", "groups": cats,
            "n_per_group": {c: len(g) for c, g in zip(cats, data)}}


def plot_scatter(fig, ax, ca, spec):
    x, y, hue = spec.get("x"), spec.get("y"), spec.get("hue")
    xs = [try_float(v) for v in ca[x]]
    ys = [try_float(v) for v in ca[y]]
    pts = [(a, b) for a, b in zip(xs, ys) if a is not None and b is not None]
    if hue:
        cats = sorted({str(v).strip() for v in ca[hue] if str(v).strip() != ""})
        for i, c in enumerate(cats):
            px = [a for a, b, h in zip(xs, ys, ca[hue]) if b is not None
                  and str(h).strip() == c and a is not None]
            py = [b for a, b, h in zip(xs, ys, ca[hue]) if a is not None
                  and str(h).strip() == c and b is not None]
            ax.scatter(px, py, s=10, color=PALETTE[i % len(PALETTE)],
                       label=c, alpha=0.8, edgecolor="none")
        ax.legend(title=hue, frameon=False)
    else:
        ax.scatter([a for a, b in pts], [b for a, b in pts], s=10,
                   color=PALETTE[0], alpha=0.8, edgecolor="none")
    _setup_axes(ax, spec, x, y)
    if x is not None and y is not None:
        r, p = stats.pearsonr([a for a, b in pts], [b for a, b in pts])
        ax.text(0.03, 0.97, f"Pearson r={r:.2f}, {fmt_p(p)}",
                transform=ax.transAxes, va="top", ha="left", fontsize=7)
    return {"type": "scatter", "n_points": len(pts)}


def plot_line(fig, ax, ca, spec):
    x, y = spec.get("x"), spec.get("y")
    xs_num = [try_float(v) for v in ca[x]]
    ys = [try_float(v) for v in ca[y]]
    x_is_datetime = all(v is None for v in xs_num) and any(
        try_datetime(v) is not None for v in ca[x])
    if x_is_datetime:
        xs = [try_datetime(v) for v in ca[x]]
        pts = [(a, b) for a, b in zip(xs, ys) if a is not None and b is not None]
        pts.sort(key=lambda t: t[0])
        ax.plot([p[0] for p in pts], [p[1] for p in pts], marker="o",
                markersize=3, linewidth=0.9, color=PALETTE[0])
        fig.autofmt_xdate(rotation=30)
        ax.set_xlabel((spec.get("xlabel") or str(x)) +
                      (f" ({spec['xunit']})" if spec.get("xunit") else ""))
        yl = spec.get("ylabel") or str(y)
        ax.set_ylabel(yl + (f" ({spec['yunit']})" if spec.get("yunit") else ""))
        return {"type": "line", "x_kind": "datetime", "n_points": len(pts)}
    order = sorted(range(len(xs_num)), key=lambda i: (xs_num[i] is None, xs_num[i]))
    ax.plot([xs_num[i] for i in order], [ys[i] for i in order], marker="o",
            markersize=3, linewidth=0.9, color=PALETTE[0])
    _setup_axes(ax, spec, x, y)
    return {"type": "line", "x_kind": "numeric",
            "n_points": sum(1 for a in xs_num if a is not None)}


def plot_hist(fig, ax, ca, spec):
    x = spec.get("x")
    vals = [try_float(v) for v in ca[x]]
    vals = [v for v in vals if v is not None]
    ax.hist(vals, bins=spec.get("bins", 20), color=PALETTE[0], alpha=0.8,
            edgecolor="black", linewidth=0.4)
    _setup_axes(ax, spec, x, None)
    ax.set_ylabel("Count")
    return {"type": "histogram", "n": len(vals)}


def plot_heatmap(fig, ax, ca, spec):
    cols = spec.get("columns") or [c for c in ca if _is_numeric(ca[c])]
    cols = [c for c in cols if c in ca]
    mat = np.array([[try_float(v) for v in ca[c]] for c in cols], dtype=float).T
    mat = mat[~np.isnan(mat).any(axis=1)]
    cm = np.corrcoef(mat, rowvar=False)
    im = ax.imshow(cm, cmap="viridis", vmin=-1, vmax=1)
    ax.set_xticks(range(len(cols)))
    ax.set_yticks(range(len(cols)))
    ax.set_xticklabels(cols, rotation=45, ha="right")
    ax.set_yticklabels(cols)
    fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04, label="Pearson r")
    for i in range(len(cols)):
        for j in range(len(cols)):
            ax.text(j, i, f"{cm[i, j]:.2f}", ha="center", va="center", fontsize=5)
    return {"type": "heatmap", "columns": cols}


def _is_numeric(vals):
    n = 0
    for v in vals:
        if str(v).strip() == "":
            continue
        n += 1
        if try_float(v) is None:
            return False
    return n > 0


def data_quality(cols, rows):
    """Missing / exact-duplicate / outlier counts, stated so nothing is silent."""
    ca = col_arrays(cols, rows)
    seen = set()
    dup = 0
    for r in rows:
        key = tuple(r)
        if key in seen:
            dup += 1
        else:
            seen.add(key)
    missing = {c: sum(1 for v in ca[c] if str(v).strip() == "") for c in cols}
    outliers = {}
    for c in cols:
        if _is_numeric(ca[c]):
            x = np.asarray([v for v in (try_float(v) for v in ca[c]) if v is not None],
                           dtype=float)
            if len(x) >= 4:
                q1, q3 = np.percentile(x, [25, 75])
                iqr = q3 - q1
                outliers[c] = int(np.sum((x < q1 - 1.5 * iqr) | (x > q3 + 1.5 * iqr)))
    return {"n_rows": len(rows), "n_exact_duplicates": dup, "missing_per_column": missing,
            "outliers_iqr_per_column": outliers,
            "handling": "rows with non-numeric/missing values are dropped per figure only; "
                        "no row is deleted from the source; counts reported here"}


def classify_columns(cols, rows):
    """continuous / categorical / datetime / identifier per column."""
    ca = col_arrays(cols, rows)
    n = len(rows)
    out = {}
    for c in cols:
        vals = [str(v).strip() for v in ca[c]]
        nonempty = [v for v in vals if v != ""]
        distinct = len(set(nonempty))
        if nonempty and all(try_float(v) is not None for v in nonempty):
            # low-cardinality integers are likely group codes; otherwise treat
            # integer-valued measurements as continuous (conservative: <=5 levels)
            if distinct <= 5 and all(float(v).is_integer() for v in nonempty):
                out[c] = "categorical_numeric"
            else:
                out[c] = "continuous"
        elif nonempty and all(try_datetime(v) is not None for v in nonempty):
            out[c] = "datetime"
        elif n > 0 and distinct == n:
            out[c] = "identifier"
        else:
            out[c] = "categorical"
    return out


def recommend_charts(classified, purpose=None):
    """Chart recommendations from data structure x analysis purpose, with reasons."""
    cont = [c for c, t in classified.items() if t == "continuous"]
    cats = [c for c, t in classified.items() if t in ("categorical", "categorical_numeric")]
    dts = [c for c, t in classified.items() if t == "datetime"]
    recs = []
    if cats and cont:
        recs.append({"purpose": "comparison", "figure": "bar (mean±SD) or box",
                     "x": cats[0], "y": cont[0],
                     "reason": f"compare numeric '{cont[0]}' across '{cats[0]}' categories",
                     "avoid": "pie chart — angles mislead for unordered categories"})
    if len(cont) >= 2:
        recs.append({"purpose": "correlation", "figure": "scatter (+Pearson r)",
                     "x": cont[0], "y": cont[1],
                     "reason": "correlation between two continuous variables",
                     "avoid": "line chart — implies an ordering that does not exist"})
    if dts and cont:
        recs.append({"purpose": "trend", "figure": "line with markers",
                     "x": dts[0], "y": cont[0],
                     "reason": f"trend of '{cont[0]}' over time '{dts[0]}'",
                     "avoid": "parallel bars — breaks temporal continuity"})
    if cont:
        recs.append({"purpose": "distribution", "figure": "histogram",
                     "x": cont[0],
                     "reason": f"distribution shape of '{cont[0]}'",
                     "avoid": "bar of raw values — loses the distribution shape"})
    if len(cont) >= 3:
        recs.append({"purpose": "multivariate structure", "figure": "correlation heatmap",
                     "columns": cont[:8],
                     "reason": "pairwise correlation structure across variables",
                     "avoid": "cramming all pairs into one scatter"})
    if purpose:
        recs.sort(key=lambda r: 0 if purpose.lower() in r["purpose"] else 1)
    return {"column_types": classified, "purpose_requested": purpose,
            "recommendations": recs}


def draw_sig(ax, cats, means, errs, pairs):
    """Draw star brackets for significant pairs (bar plots)."""
    if not pairs:
        return ""
    sig = [(cats.index(p["pair"][0]), cats.index(p["pair"][1]))
           for p in pairs if p["p"] < 0.05]
    marks = []
    for a, b in sig:
        y = max(means[a] + errs[a] if means[a] is not None else 0,
                means[b] + errs[b] if means[b] is not None else 0)
        # avoid overlapping brackets with a simple stack offset
        h = 0.05 * (max([m for m in means if m is not None]) + 1e-9)
        ax.plot([a, a, b, b], [y + h, y + 2 * h, y + 2 * h, y + h],
                color="black", linewidth=0.6)
        pval = next(p["p"] for p in pairs if set(p["pair"]) == {cats[a], cats[b]})
        ax.text((a + b) / 2, y + 2.2 * h, stars(pval), ha="center", va="bottom",
                fontsize=7)
        marks.append(f"{cats[a]}-{cats[b]}:{stars(pval)}")
    return "; ".join(marks)


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

BUILDERS = {
    "bar": plot_bar, "box": plot_box, "violin": plot_violin,
    "scatter": plot_scatter, "line": plot_line, "histogram": plot_hist,
    "heatmap": plot_heatmap,
}


def build_caption(spec, info):
    lines = []
    if spec.get("title"):
        lines.append(spec["title"])
    t = info.get("type")
    if t in ("bar", "box", "violin"):
        err = info.get("errorbar")
        if info.get("n_per_group"):
            n = ", ".join(f"{k}={v}" for k, v in info["n_per_group"].items())
            lines.append(f"n per group: {n}.")
        if t == "bar" and err:
            lines.append(f"Bars show mean ± {err}.")
        ot = info.get("overall_test")
        if ot:
            lines.append(f"{ot['method']}: {fmt_p(ot['p'])}.")
        sp = info.get("significant_pairs")
        if sp:
            lines.append("Significant pairs: " + ", ".join(
                f"{p['pair'][0]} vs {p['pair'][1]} ({stars(p['p'])})" for p in sp) + ".")
    elif t == "scatter":
        lines.append(f"n = {info.get('n_points')} points.")
    elif t == "line":
        lines.append(f"n = {info.get('n_points')} points.")
    elif t == "histogram":
        lines.append(f"n = {info.get('n')}.")
    if spec.get("source"):
        lines.append(f"Source: {spec['source']}.")
    return " ".join(lines)


def main():
    ap = argparse.ArgumentParser(description="Publication-grade visualization engine")
    ap.add_argument("--plan", required=True)
    ap.add_argument("--work-dir", default=".")
    ap.add_argument("--out", required=True)
    ap.add_argument("--recommend", action="store_true",
                    help="only recommend chart types from data structure; no figures")
    ap.add_argument("--purpose", default="",
                    help="analysis purpose for --recommend (comparison|distribution|correlation|trend|composition)")
    args = ap.parse_args()

    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    work_dir = Path(args.work_dir)
    out_dir = Path(args.out)
    figs_dir = out_dir / "figures"
    figs_dir.mkdir(parents=True, exist_ok=True)

    data_cfg = plan.get("data") or {}
    cols, rows, table = load_data(data_cfg, work_dir)
    ca = col_arrays(cols, rows)
    dq = data_quality(cols, rows)

    if args.recommend:
        rec = recommend_charts(classify_columns(cols, rows),
                               args.purpose or plan.get("purpose"))
        rec["case_id"] = plan.get("case_id", "")
        rec["data_quality"] = dq
        (out_dir / "recommendation.json").write_text(
            json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(rec, ensure_ascii=False, indent=2))
        return

    export = plan.get("export") or {}
    dpi = int(export.get("dpi", 300))
    width_in = float(export.get("width_in", 3.5))
    height_in = float(export.get("height_in", 2.6))

    figures = []
    figure_errors = []
    specs = plan.get("figures", [])
    for idx, spec in enumerate(specs):
        ftype = spec.get("type", "bar")
        builder = BUILDERS.get(ftype)
        fig, ax = plt.subplots(figsize=(width_in, height_in), dpi=100)
        if builder is None:
            err = f"unknown type {ftype}"
            figures.append({"id": spec.get("id"), "error": err})
            figure_errors.append({"figure": spec.get("id"), "error": err})
            plt.close(fig)
            continue
        try:
            info = builder(fig, ax, ca, spec)
        except Exception as e:  # noqa: BLE001
            figures.append({"id": spec.get("id"), "error": str(e)})
            figure_errors.append({"figure": spec.get("id"), "error": str(e)})
            plt.close(fig)
            continue
        info["id"] = spec.get("id", f"fig{idx+1}")
        panel = spec.get("panel")
        if panel:  # panel numbering: bold letter at the top-left corner
            ax.text(-0.16, 1.04, panel, transform=ax.transAxes,
                    fontsize=10, fontweight="bold", va="top", ha="left")
            info["panel"] = panel
        info["caption"] = build_caption(spec, info)
        info["type"] = ftype
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        fig.tight_layout()
        fid = info["id"]
        fig.savefig(figs_dir / f"{fid}.pdf", format="pdf")
        fig.savefig(figs_dir / f"{fid}.png", dpi=dpi)
        if export.get("svg"):
            fig.savefig(figs_dir / f"{fid}.svg", format="svg")
        plt.close(fig)
        info["files"] = {"pdf": f"figures/{fid}.pdf", "png": f"figures/{fid}.png"}
        figures.append(info)

    prov = {"script_version": SCRIPT_VERSION, "plan": args.plan,
            "data": {"path": data_cfg.get("path"), "table": table,
                     "sha256": sha256_file(work_dir / data_cfg["path"]) if data_cfg.get("path") else None},
            "export": {"dpi": dpi, "width_in": width_in, "height_in": height_in,
                       "font_embedding": "Type 42 (TrueType)"}}

    n_ok = sum(1 for f in figures if "error" not in f)
    status = "success" if not figure_errors else ("partial" if n_ok else "failed")
    result = {"case_id": plan.get("case_id", ""), "status": status,
              "figures": figures, "data_quality": dq, "provenance": prov,
              "uncertainty": [f["error"] for f in figure_errors],
              "exceptions": figure_errors}

    (out_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "provenance.json").write_text(json.dumps(prov, ensure_ascii=False, indent=2), encoding="utf-8")

    md = ["# Figure Report", "", f"- case_id: {result['case_id']}",
          f"- rows: {len(rows)} (exact duplicates: {dq['n_exact_duplicates']})",
          f"- export: {dpi} dpi, {width_in}x{height_in} in, Type-42 embedded fonts",
          f"- status: {status}", ""]
    for i, f in enumerate(figures):
        letter = f.get("panel") or chr(ord("A") + i)
        if "error" in f:
            md += [f"## {letter}. {f.get('id', '')} — FAILED", f"error: {f['error']}", ""]
            continue
        md += [f"## {letter}. {f.get('id', '')} ({f.get('type','')})", "",
               f"caption: {f.get('caption','')}", "",
               f"files: {json.dumps(f.get('files', {}))}", ""]
    (out_dir / "report.md").write_text("\n".join(md), encoding="utf-8")

    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

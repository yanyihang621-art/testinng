"""mda_viz -- 图表选型与渲染。

两件事：

1. 选型（select_charts）：按数据形态与结论意图给每张图一个"为什么画它"的理由，
   并把该理由写进图表元数据，供报告与证据链引用。规则表：

     数值列 × 1                  -> 直方图（分布，含均值/中位线）
     数值列 × 类别分组(2..12)     -> 分组箱线图（比较中心与离散）
     数值列 × 数值列             -> 散点 + 线性趋势（关系；标注 r 与 n）
     多个数值列(>=3)             -> 相关热力图（两两关系全景）
     类别列(<=20 水平)           -> 条形图（构成，按计数降序）

2. 渲染（render）：**始终**用纯标准库写出 SVG（文本、可 diff、无字体依赖风险）；
   若环境有 matplotlib，额外导出一份 PNG 预览。两种引擎都记进 manifest，
   失败也如实记录，绝不因缺库而丢图。

坐标轴世界：SVG 使用像素坐标，y 轴向下，内部用线性映射换算。
"""

from __future__ import annotations

import math
import os
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from mda_stats import describe, pearson, quantile

# --------------------------------------------------------------------------- #
# 选型
# --------------------------------------------------------------------------- #
MAX_GROUP_LEVELS = 12
MAX_BAR_LEVELS = 20

# 数值编码的类别/分组列（如 Wine 的 class=1/2/3）不能按连续变量画直方图/散点/热力图
GROUP_LIKE_TOKENS = {
    "class", "classes", "species", "cultivar", "cultivars", "variety", "varieties",
    "category", "categories", "label", "labels", "group", "groups", "cluster",
    "clusters", "grade", "type", "code", "编码", "类别", "分组", "组别", "品种",
    "物种", "分类", "标签",
}


def is_encoded_group_column(name: str, group_cols: Sequence[str] = ()) -> bool:
    """判断列名是否为分组列或数值编码类别列（class/species/group/类别…）。"""
    low = (name or "").strip().lower()
    if low in {str(g).strip().lower() for g in (group_cols or [])}:
        return True
    tokens = set(t for t in re.split(r"[^0-9a-z\u4e00-\u9fff]+", low) if t)
    if tokens & GROUP_LIKE_TOKENS:
        return True
    if low.endswith(("_class", "_classes", "_label", "_group", "_category",
                     "_cluster", "_code", "_grade")):
        return True
    try:
        import mda_schema
        sem = mda_schema.semantic_key(low)
        if sem in ("species", "cultivar_class"):
            return True
    except Exception:
        pass
    return False


def select_charts(table, plan: dict, numeric_cols: Sequence[str],
                  group_cols: Sequence[str], max_scatter_pairs: int = 3) -> List[dict]:
    """按数据角色选图：目标/预测数值列、分组列、数值编码类别列分开对待。

    - 分组列与数值编码类别列（如 class）不进入直方图/散点/相关热力图；
    - 每张图带 role（target_distribution / predictor_distribution /
      group_comparison / correlation_overview / group_composition /
      relationship_with_target），供报告与证据链引用。
    """
    specs: List[dict] = []
    target = plan.get("target")
    plan_groups = [g for g in (plan.get("groups") or []) if g]
    group_list = list(dict.fromkeys(
        [g for g in (group_cols or []) if g] + plan_groups))
    group_set = set(group_list)
    usable_numeric: List[str] = []
    for c in numeric_cols:
        col = table.column(c)
        if col is None or col.kind != "numeric":
            continue
        if c in group_set:
            continue
        if is_encoded_group_column(c, group_set) and c != target:
            continue
        if c not in usable_numeric:
            usable_numeric.append(c)
    effective_groups = [g for g in group_list if table.column(g)]

    # 1) 主要数值列的直方图（优先目标列，其次预测变量；不含分组/编码列）
    focus = []
    if target and target in usable_numeric:
        focus.append(target)
    for c in usable_numeric:
        if c not in focus and len(focus) < 3:
            focus.append(c)
    for col in focus:
        unit = (table.column(col).unit or "")
        is_target = (col == target)
        specs.append({
            "chart_id": f"hist__{col}",
            "type": "histogram",
            "role": "target_distribution" if is_target else "predictor_distribution",
            "title": f"{col} 分布（n={table.n_rows}）",
            "reason": ("目标变量单变量分布：均值/中位数会掩盖双峰与长尾，直方图能直接看见形状"
                       if is_target else
                       "预测变量单变量分布：均值/中位数会掩盖双峰与长尾，直方图能直接看见形状"),
            "params": {"column": col, "unit": unit, "bins": "sturges"},
        })

    # 2) 分组箱线图（类别 × 数值；数值编码分组列也会按类别处理）
    for g in effective_groups:
        for col in focus[:3]:
            if col == g:
                continue
            specs.append({
                "chart_id": f"box__{col}__by__{g}",
                "type": "boxplot_by_group",
                "role": "group_comparison",
                "title": f"{col} 按 {g} 分组的箱线图",
                "reason": ("类别 × 数值：箱线图同屏给出中位数、四分位距与离群点，"
                           "比条形图更不易放大组间差异"),
                "params": {"column": col, "group": g},
            })

    # 3) 相关热力图（仅真实数值变量，排除分组/编码类别列）
    if len(usable_numeric) >= 3:
        specs.append({
            "chart_id": "corr_heatmap",
            "type": "heatmap_corr",
            "role": "correlation_overview",
            "title": f"数值变量相关矩阵（{len(usable_numeric)} 列）",
            "reason": "多变量全景：一次看清冗余与共线，避免逐对散点的选择偏差",
            "params": {"columns": usable_numeric[:12]},
        })

    # 4) 类别构成条形图（分组列；数值编码类别列也在此按类别展示）
    for g in effective_groups[:2]:
        col = table.column(g)
        if col and col.n_distinct <= MAX_BAR_LEVELS:
            specs.append({
                "chart_id": f"bar__{g}",
                "type": "bar_counts",
                "role": "group_composition",
                "title": f"{g} 的样本构成",
                "reason": "类别构成决定分组比较的样本量是否均衡，条形图最直接",
                "params": {"column": g},
            })

    # 5) 散点 + 趋势（目标 vs 真实数值预测列；分组/编码列不参与）
    if target in usable_numeric:
        others = [c for c in usable_numeric if c != target][:max_scatter_pairs]
        for c in others:
            specs.append({
                "chart_id": f"scatter__{c}__vs__{target}",
                "type": "scatter_fit",
                "role": "relationship_with_target",
                "title": f"{c} vs {target}（含线性趋势）",
                "reason": "两个数值变量之间的关系强度与方向，散点不会像拟合系数那样丢掉离群与非线性",
                "params": {"x": c, "y": target},
            })
    return specs


# --------------------------------------------------------------------------- #
# 极简 SVG 画布
# --------------------------------------------------------------------------- #
def _esc(text: Any) -> str:
    s = str(text)
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _fmt(v: float) -> str:
    if v is None or (isinstance(v, float) and (math.isnan(v) or math.isinf(v))):
        return "NA"
    av = abs(v)
    if av >= 1e4 or (av < 1e-3 and av > 0):
        return f"{v:.3e}"
    if av >= 100:
        return f"{v:.0f}"
    if av >= 1:
        return f"{v:.2f}"
    return f"{v:.3f}"


def _nice_ticks(lo: float, hi: float, n: int = 5) -> List[float]:
    if hi <= lo:
        hi = lo + 1.0
    span = hi - lo
    raw = span / max(1, n)
    mag = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1.0
    for mult in (1, 2, 2.5, 5, 10):
        step = mag * mult
        if span / step <= n * 1.6:
            break
    start = math.floor(lo / step) * step
    ticks = []
    v = start
    while v <= hi + step * 0.5:
        ticks.append(round(v, 10))
        v += step
    return ticks


class Svg:
    def __init__(self, width: int = 760, height: int = 460,
                 pad: Tuple[int, int, int, int] = (64, 24, 40, 64)):
        self.w, self.h = width, height
        self.pl, self.pt, self.pr, self.pb = pad
        self.parts: List[str] = []
        self.plot_w = width - self.pl - self.pr
        self.plot_h = height - self.pt - self.pb

    def add(self, s: str) -> None:
        self.parts.append(s)

    def rect(self, x, y, w, h, fill="none", stroke="#333", sw=1.0, opacity=None):
        op = f' fill-opacity="{opacity}"' if opacity is not None else ""
        self.add(f'<rect x="{x:.1f}" y="{y:.1f}" width="{max(0.1, w):.1f}" '
                 f'height="{max(0.1, h):.1f}" fill="{fill}" stroke="{stroke}" '
                 f'stroke-width="{sw}"{op}/>')

    def line(self, x1, y1, x2, y2, stroke="#333", sw=1.0, dash=None):
        d = f' stroke-dasharray="{dash}"' if dash else ""
        self.add(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
                 f'stroke="{stroke}" stroke-width="{sw}"{d}/>')

    def polyline(self, pts, stroke="#1f4e79", sw=1.6, fill="none"):
        p = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
        self.add(f'<polyline points="{p}" fill="{fill}" stroke="{stroke}" '
                 f'stroke-width="{sw}" stroke-linejoin="round"/>')

    def circle(self, cx, cy, r, fill="#1f4e79", stroke="none", opacity=None):
        op = f' fill-opacity="{opacity}"' if opacity is not None else ""
        self.add(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="{fill}" '
                 f'stroke="{stroke}"{op}/>')

    def text(self, x, y, s, size=11, anchor="start", fill="#222", weight="normal",
             rotate=None):
        tr = f' transform="rotate({rotate} {x:.1f} {y:.1f})"' if rotate is not None else ""
        self.add(f'<text x="{x:.1f}" y="{y:.1f}" font-family="Helvetica,Arial,\'Microsoft YaHei\',sans-serif" font-size="{size}" '
                 f'text-anchor="{anchor}" fill="{fill}" font-weight="{weight}"{tr}>'
                 f'{_esc(s)}</text>')

    def xmap(self, v, lo, hi):
        if hi == lo:
            return self.pl + self.plot_w / 2
        return self.pl + (v - lo) / (hi - lo) * self.plot_w

    def ymap(self, v, lo, hi):
        if hi == lo:
            return self.pt + self.plot_h / 2
        return self.pt + self.plot_h - (v - lo) / (hi - lo) * self.plot_h

    def axes(self, xlabel, ylabel, xticks=None, yticks=None,
             xlo=0.0, xhi=1.0, ylo=0.0, yhi=1.0, xfmt=_fmt, yfmt=_fmt):
        self.line(self.pl, self.pt + self.plot_h, self.pl + self.plot_w, self.pt + self.plot_h)
        self.line(self.pl, self.pt, self.pl, self.pt + self.plot_h)
        for t in (yticks or []):
            y = self.ymap(t, ylo, yhi)
            self.line(self.pl - 4, y, self.pl, y, stroke="#999", sw=0.7)
            self.line(self.pl, y, self.pl + self.plot_w, y, stroke="#eee", sw=0.7)
            self.text(self.pl - 7, y + 4, yfmt(t), size=10, anchor="end", fill="#555")
        for t in (xticks or []):
            x = self.xmap(t, xlo, xhi)
            self.line(x, self.pt + self.plot_h, x, self.pt + self.plot_h + 4,
                      stroke="#999", sw=0.7)
            self.text(x, self.pt + self.plot_h + 16, xfmt(t), size=10,
                      anchor="middle", fill="#555")
        self.text(self.pl + self.plot_w / 2, self.h - 12, xlabel, size=11,
                  anchor="middle", fill="#333")
        self.text(14, self.pt + self.plot_h / 2, ylabel, size=11, anchor="middle",
                  fill="#333", rotate=-90)

    def to_text(self, title: str, subtitle: str = "") -> str:
        head = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" '
                f'height="{self.h}" viewBox="0 0 {self.w} {self.h}">'
                f'<rect width="{self.w}" height="{self.h}" fill="#ffffff"/>')
        body = "".join(self.parts)
        txt = [head,
               f'<text x="{self.pl}" y="20" font-family="Helvetica,Arial,'
               f'\'Microsoft YaHei\',sans-serif" font-size="13" font-weight="bold" '
               f'fill="#111">{_esc(title)}</text>']
        if subtitle:
            txt.append(f'<text x="{self.pl}" y="36" font-family="Helvetica,Arial,'
                       f'\'Microsoft YaHei\',sans-serif" font-size="10" fill="#666">'
                       f'{_esc(subtitle)}</text>')
        return "".join(txt) + body + "</svg>"


# --------------------------------------------------------------------------- #
# 具体图表
# --------------------------------------------------------------------------- #
def _hist(spec: dict, table) -> Tuple[Svg, dict]:
    col = spec["params"]["column"]
    vals = [r.get(col) for r in table.rows if isinstance(r.get(col), (int, float))]
    vals = [float(v) for v in vals]
    d = describe(vals)
    if not vals:
        raise ValueError(f"列 {col} 没有数值，无法画直方图")
    n = len(vals)
    k = max(5, min(30, int(math.ceil(math.log2(n) + 1))))  # Sturges
    lo, hi = min(vals), max(vals)
    if hi == lo:
        lo, hi = lo - 0.5, hi + 0.5
    width = (hi - lo) / k
    counts = [0] * k
    for v in vals:
        idx = min(k - 1, int((v - lo) / width)) if width > 0 else 0
        counts[idx] += 1
    ymax = max(counts) or 1

    svg = Svg()
    svg.axes(f"{col}（{table.column(col).unit or 'unit 未标注'}）", "频数",
             xticks=_nice_ticks(lo, hi, 6), yticks=_nice_ticks(0, ymax, 4),
             xlo=lo, xhi=hi, ylo=0, yhi=ymax * 1.08)
    for i, c in enumerate(counts):
        x0 = svg.xmap(lo + i * width, lo, hi)
        x1 = svg.xmap(lo + (i + 1) * width, lo, hi)
        y0 = svg.ymap(c, 0, ymax * 1.08)
        y1 = svg.ymap(0, 0, ymax * 1.08)
        svg.rect(x0 + 0.5, y0, x1 - x0 - 1, y1 - y0, fill="#8ab4d8",
                 stroke="#4a7fb0", sw=0.6)
    # 均值/中位线
    xm = svg.xmap(d["mean"], lo, hi)
    svg.line(xm, svg.pt, xm, svg.pt + svg.plot_h, stroke="#c0392b", sw=1.4, dash="4,3")
    svg.text(xm + 4, svg.pt + 12, f"mean={_fmt(d['mean'])}", size=9, fill="#c0392b")
    xmed = svg.xmap(d["median"], lo, hi)
    svg.line(xmed, svg.pt, xmed, svg.pt + svg.plot_h, stroke="#1e8449", sw=1.2, dash="2,3")
    svg.text(xmed + 4, svg.pt + 26, f"median={_fmt(d['median'])}", size=9, fill="#1e8449")
    meta = {"type": "histogram", "column": col, "n": n, "bins": k,
            "bin_edges": [round(lo + i * width, 6) for i in range(k + 1)],
            "counts": counts, "mean": d["mean"], "median": d["median"],
            "sd": d["sd"], "x_range": [round(lo, 6), round(hi, 6)]}
    return svg, meta


def _box_by_group(spec: dict, table) -> Tuple[Svg, dict]:
    col, grp = spec["params"]["column"], spec["params"]["group"]
    buckets: Dict[str, List[float]] = {}
    for r in table.rows:
        g, v = r.get(grp), r.get(col)
        if g is None or not isinstance(v, (int, float)):
            continue
        buckets.setdefault(str(g), []).append(float(v))
    levels = sorted(buckets)
    if not levels:
        raise ValueError(f"{col} 在 {grp} 上没有可用数值")
    stats = {}
    allv = []
    for g in levels:
        v = sorted(buckets[g])
        allv.extend(v)
        stats[g] = {"n": len(v), "min": v[0], "max": v[-1],
                    "q1": quantile(v, 0.25), "med": quantile(v, 0.5),
                    "q3": quantile(v, 0.75)}
        iqr = stats[g]["q3"] - stats[g]["q1"]
        lo_f, hi_f = stats[g]["q1"] - 1.5 * iqr, stats[g]["q3"] + 1.5 * iqr
        stats[g]["whislo"] = min([x for x in v if x >= lo_f] or [v[0]])
        stats[g]["whishi"] = max([x for x in v if x <= hi_f] or [v[-1]])
        stats[g]["fliers"] = [x for x in v if x < lo_f or x > hi_f]
    lo = min(s["min"] for s in stats.values())
    hi = max(s["max"] for s in stats.values())
    pad = (hi - lo) * 0.06 or 1.0
    lo -= pad
    hi += pad

    svg = Svg()
    svg.axes(grp, f"{col}（{table.column(col).unit or 'unit 未标注'}）",
             xticks=[], yticks=_nice_ticks(lo, hi, 6), xlo=0, xhi=len(levels),
             ylo=lo, yhi=hi)
    slot = svg.plot_w / max(1, len(levels))
    for i, g in enumerate(levels):
        s = stats[g]
        cx = svg.pl + slot * (i + 0.5)
        bw = min(52.0, slot * 0.55)
        y_q1 = svg.ymap(s["q1"], lo, hi)
        y_q3 = svg.ymap(s["q3"], lo, hi)
        y_med = svg.ymap(s["med"], lo, hi)
        svg.rect(cx - bw / 2, y_q3, bw, y_q1 - y_q3, fill="#cfe3f3",
                 stroke="#2c5f8a", sw=1.0)
        svg.line(cx - bw / 2, y_med, cx + bw / 2, y_med, stroke="#c0392b", sw=2.0)
        svg.line(cx, svg.ymap(s["whislo"], lo, hi), cx, y_q1, stroke="#2c5f8a", sw=1.0)
        svg.line(cx, y_q3, cx, svg.ymap(s["whishi"], lo, hi), stroke="#2c5f8a", sw=1.0)
        for w in (s["whislo"], s["whishi"]):
            yw = svg.ymap(w, lo, hi)
            svg.line(cx - bw / 4, yw, cx + bw / 4, yw, stroke="#2c5f8a", sw=1.0)
        for f in s["fliers"][:60]:
            svg.circle(cx, svg.ymap(f, lo, hi), 2.2, fill="none", stroke="#888")
        svg.text(cx, svg.pt + svg.plot_h + 16, f"{g} (n={s['n']})", size=10,
                 anchor="middle", fill="#333")
    meta = {"type": "boxplot_by_group", "column": col, "group": grp,
            "levels": levels, "stats": {g: {k: round(v, 6) if isinstance(v, float) else v
                                            for k, v in s.items() if k != "fliers"}
                                        for g, s in stats.items()},
            "n_fliers": {g: len(s["fliers"]) for g, s in stats.items()},
            "y_range": [round(lo, 6), round(hi, 6)]}
    return svg, meta


def _scatter_fit(spec: dict, table) -> Tuple[Svg, dict]:
    xcol, ycol = spec["params"]["x"], spec["params"]["y"]
    xs, ys = [], []
    for r in table.rows:
        x, y = r.get(xcol), r.get(ycol)
        if isinstance(x, (int, float)) and isinstance(y, (int, float)):
            xs.append(float(x))
            ys.append(float(y))
    if len(xs) < 3:
        raise ValueError(f"{xcol} vs {ycol} 有效点不足 3 个")
    pr = pearson(xs, ys)
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    slope = sxy / sxx if sxx else 0.0
    intercept = my - slope * mx
    lo_x, hi_x = min(xs), max(xs)
    lo_y, hi_y = min(ys), max(ys)
    padx = (hi_x - lo_x) * 0.05 or 1.0
    pady = (hi_y - lo_y) * 0.06 or 1.0
    lo_x -= padx; hi_x += padx; lo_y -= pady; hi_y += pady

    svg = Svg()
    svg.axes(f"{xcol}", f"{ycol}", xticks=_nice_ticks(lo_x, hi_x, 6),
             yticks=_nice_ticks(lo_y, hi_y, 6), xlo=lo_x, xhi=hi_x,
             ylo=lo_y, yhi=hi_y)
    for x, y in zip(xs, ys):
        svg.circle(svg.xmap(x, lo_x, hi_x), svg.ymap(y, lo_y, hi_y), 2.4,
                   fill="#2c5f8a", opacity=0.55)
    x1, x2 = min(xs), max(xs)
    svg.line(svg.xmap(x1, lo_x, hi_x), svg.ymap(slope * x1 + intercept, lo_y, hi_y),
             svg.xmap(x2, lo_x, hi_x), svg.ymap(slope * x2 + intercept, lo_y, hi_y),
             stroke="#c0392b", sw=1.8)
    svg.text(svg.pl + 8, svg.pt + 14,
             f"r={_fmt(pr['r'])}  p={_fmt(pr['p'])}  n={n}  y={_fmt(slope)}x+{_fmt(intercept)}",
             size=10, fill="#333")
    meta = {"type": "scatter_fit", "x": xcol, "y": ycol, "n": n,
            "pearson_r": pr["r"], "p": pr["p"], "slope": round(slope, 6),
            "intercept": round(intercept, 6),
            "x_range": [round(min(xs), 6), round(max(xs), 6)],
            "y_range": [round(min(ys), 6), round(max(ys), 6)]}
    return svg, meta


def _heatmap(spec: dict, table) -> Tuple[Svg, dict]:
    from mda_stats import correlation_matrix
    cols = [c for c in spec["params"]["columns"] if table.column(c)]
    cm = correlation_matrix(table.rows, cols)
    k = len(cols)
    cell = max(18, min(46, int(320 / max(1, k))))
    w = 200 + cell * k
    h = 170 + cell * k
    svg = Svg(width=max(560, w), height=max(420, h), pad=(150, 60, 30, 110))
    svg.plot_w = cell * k
    svg.plot_h = cell * k
    for i, a in enumerate(cols):
        for j, b in enumerate(cols):
            r = cm["matrix"][a][b]
            x = 150 + j * cell
            y = 60 + i * cell
            if r is None:
                fill, op = "#dddddd", 1.0
            else:
                # 负相关红，正相关蓝，强度=|r|
                fill = "#2c5f8a" if r >= 0 else "#c0392b"
                op = 0.15 + 0.85 * abs(r)
            svg.add(f'<rect x="{x}" y="{y}" width="{cell}" height="{cell}" '
                    f'fill="{fill}" fill-opacity="{op:.3f}" stroke="#fff" stroke-width="0.6"/>')
            if r is not None and cell >= 26:
                svg.text(x + cell / 2, y + cell / 2 + 4, f"{r:.2f}", size=9,
                         anchor="middle",
                         fill="#fff" if abs(r) > 0.55 else "#333")
    for i, c in enumerate(cols):
        svg.text(146, 60 + i * cell + cell / 2 + 4, c[:16], size=9, anchor="end", fill="#333")
        svg.text(150 + i * cell + cell / 2, 54, c[:10], size=9, anchor="start",
                 fill="#333", rotate=-45)
    meta = {"type": "heatmap_corr", "columns": cols,
            "matrix": cm["matrix"], "n_pairs": cm["n_pairs"],
            "top_pairs": cm["pairs"][:8]}
    return svg, meta


def _bar_counts(spec: dict, table) -> Tuple[Svg, dict]:
    col = spec["params"]["column"]
    counts: Dict[str, int] = {}
    for r in table.rows:
        v = r.get(col)
        counts[str(v) if v is not None else "(missing)"] = \
            counts.get(str(v) if v is not None else "(missing)", 0) + 1
    items = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ymax = max(counts.values()) if counts else 1
    svg = Svg()
    svg.axes(col, "计数", xticks=[], yticks=_nice_ticks(0, ymax, 4),
             xlo=0, xhi=len(items), ylo=0, yhi=ymax * 1.1)
    slot = svg.plot_w / max(1, len(items))
    for i, (k, v) in enumerate(items):
        x0 = svg.pl + slot * i + slot * 0.15
        svg.rect(x0, svg.ymap(v, 0, ymax * 1.1), slot * 0.7,
                 svg.ymap(0, 0, ymax * 1.1) - svg.ymap(v, 0, ymax * 1.1),
                 fill="#9dc3a6", stroke="#4f7f5b", sw=0.7)
        svg.text(x0 + slot * 0.35, svg.pt + svg.plot_h + 16, k[:14], size=9,
                 anchor="middle", fill="#333")
        svg.text(x0 + slot * 0.35,
                 svg.ymap(v, 0, ymax * 1.1) - 4, str(v), size=9,
                 anchor="middle", fill="#333")
    meta = {"type": "bar_counts", "column": col,
            "counts": {k: v for k, v in items}}
    return svg, meta


RENDERERS = {
    "histogram": _hist,
    "boxplot_by_group": _box_by_group,
    "scatter_fit": _scatter_fit,
    "heatmap_corr": _heatmap,
    "bar_counts": _bar_counts,
}


# --------------------------------------------------------------------------- #
# 渲染入口
# --------------------------------------------------------------------------- #
def render(spec: dict, table, out_dir: str) -> dict:
    """渲染一张图：SVG 必出；matplotlib PNG 可选。返回图表元数据（含实际路径）。"""
    os.makedirs(out_dir, exist_ok=True)
    rec = {"chart_id": spec["chart_id"], "type": spec["type"],
           "title": spec["title"], "reason": spec["reason"],
           "params": spec["params"], "status": "failed", "engine": None,
           "files": {}, "meta": {}, "error": None}
    fn = RENDERERS.get(spec["type"])
    if fn is None:
        rec["error"] = f"未知图表类型 {spec['type']}"
        return rec
    try:
        svg, meta = fn(spec, table)
        svg_path = os.path.join(out_dir, spec["chart_id"] + ".svg")
        with open(svg_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(svg.to_text(spec["title"],
                                 f"生成器: mda_viz (SVG, 纯标准库) | 依据: {spec['reason'][:80]}"))
        rec["files"]["svg"] = svg_path
        rec["engine"] = "svg-stdlib"
        rec["meta"] = meta
        rec["status"] = "ok"
        # 可选 PNG 预览
        try:
            png_path = os.path.join(out_dir, spec["chart_id"] + ".png")
            ok, err = _matplotlib_png(spec, table, png_path)
            if ok:
                rec["files"]["png"] = png_path
                rec["engine"] = "svg-stdlib+matplotlib"
            else:
                rec["png_note"] = err
        except Exception as exc:  # matplotlib 任何异常都不影响 SVG 交付
            rec["png_note"] = f"{type(exc).__name__}: {exc}"
    except Exception as exc:
        rec["error"] = f"{type(exc).__name__}: {exc}"
    return rec


def _matplotlib_png(spec: dict, table, path: str) -> Tuple[bool, str]:
    """可选 PNG。失败返回 (False, 原因)，绝不抛给上层。"""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception as exc:
        return False, f"matplotlib 不可用（{type(exc).__name__}）；SVG 已交付"
    try:
        fig, ax = plt.subplots(figsize=(7.6, 4.6), dpi=110)
        if spec["type"] == "histogram":
            col = spec["params"]["column"]
            vals = [r.get(col) for r in table.rows if isinstance(r.get(col), (int, float))]
            ax.hist(vals, bins="sturges", color="#8ab4d8", edgecolor="#4a7fb0")
            ax.axvline(sum(vals) / len(vals), color="#c0392b", ls="--", lw=1.2)
        elif spec["type"] == "boxplot_by_group":
            col, grp = spec["params"]["column"], spec["params"]["group"]
            buckets: Dict[str, List[float]] = {}
            for r in table.rows:
                g, v = r.get(grp), r.get(col)
                if g is not None and isinstance(v, (int, float)):
                    buckets.setdefault(str(g), []).append(float(v))
            levels = sorted(buckets)
            ax.boxplot([buckets[g] for g in levels], labels=levels)
        elif spec["type"] == "scatter_fit":
            xc, yc = spec["params"]["x"], spec["params"]["y"]
            xs, ys = [], []
            for r in table.rows:
                x, y = r.get(xc), r.get(yc)
                if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                    xs.append(x); ys.append(y)
            ax.scatter(xs, ys, s=10, color="#2c5f8a", alpha=0.6)
        elif spec["type"] == "heatmap_corr":
            cols = spec["params"]["columns"]
            from mda_stats import correlation_matrix
            cm = correlation_matrix(table.rows, cols)
            m = [[0.0 if cm["matrix"][a][b] is None else cm["matrix"][a][b]
                  for b in cols] for a in cols]
            im = ax.imshow(m, cmap="RdBu_r", vmin=-1, vmax=1)
            ax.set_xticks(range(len(cols)))
            ax.set_xticklabels(cols, rotation=90, fontsize=7)
            ax.set_yticks(range(len(cols)))
            ax.set_yticklabels(cols, fontsize=7)
            fig.colorbar(im, ax=ax)
        elif spec["type"] == "bar_counts":
            col = spec["params"]["column"]
            counts: Dict[str, int] = {}
            for r in table.rows:
                k = str(r.get(col))
                counts[k] = counts.get(k, 0) + 1
            items = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
            ax.bar([k for k, _ in items], [v for _, v in items], color="#9dc3a6")
            ax.set_xticklabels([k for k, _ in items], rotation=30, fontsize=8)
        ax.set_title(spec["chart_id"], fontsize=9)
        fig.tight_layout()
        fig.savefig(path)
        plt.close(fig)
        return True, ""
    except Exception as exc:
        try:
            plt.close("all")
        except Exception:
            pass
        return False, f"matplotlib 渲染失败（{type(exc).__name__}: {exc}）；SVG 已交付"

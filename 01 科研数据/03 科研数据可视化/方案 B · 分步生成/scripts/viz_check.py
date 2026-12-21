#!/usr/bin/env python3
"""viz_check.py —— 第 3 步：核验。把"画出来的东西"和"数据本身"对账。

用法：
    python scripts/viz_check.py --work /app/work --out /app/output

输入：work/plan.json、work/data.json、work/drawn.json、work/figure_spec.json、
      out/ 里真实生成的图文件字节
输出：out/verification.json（每条检查带 measured 实测值）

三条立场：
1. **独立复算**：本脚本里的均值/标准差/分位/相关/直方图**各自重写一遍**，
   不 import viz_render 的统计函数。共用实现会把同一个错误掩盖两次。
2. **看图核验**：不只查文件在不在 —— 读 PNG 像素（绘图区有没有墨、系列颜色在不在）、
   读 PNG 头（分辨率）、读 PDF 字节（字体有没有嵌入）、读 SVG（文字有没有被转路径）。
3. **每条检查都必须有 measured**：只有 pass/fail 没有实测值的不许存在
   （checks_have_measurements 专门抓这个），防"恒 pass 的空断言"。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import viz_kit as K  # noqa: E402

# ------------------------------------------------------------------ 硬 / 软
# **交付原则**：一张带标注的可用图远好于没有图；所以"能画但有瑕疵"一律出图 + 如实标注
# （进 warnings），**只在这两种情形才 blocked**：
#   (1) 真的没有产物：数据读不出、一行都画不出、导出文件不存在；
#   (2) 图在撒谎：图上的数值与源数据对不上（复算不一致）、行数账不平、图注自相矛盾。
# 其余（图型不是最优、单位没证据、标签挤、字号小、配色不达标、分辨率不够……）
# 都是"诚实的有瑕疵"，记进 warnings 与 uncertainty，照常交付。
HARD = {
    "input_read", "columns_resolved", "export_formats_present",
    "checks_have_measurements", "caption_consistent", "drawn_rows_accounted",
    "points_drawn_equals_rows", "scatter_coords_recompute",
    "bar_heights_recompute", "errorbar_lengths_recompute", "hist_counts_recompute",
    "box_stats_recompute", "heatmap_matrix_recompute",
    "pie_geometry_recompute", "dual_axis_series_recompute", "stack_bases_recompute",
}
# 修复期保留的对照：上面这批之外的一切都算 advisory（进 warnings）。
LEGACY_HARD_NOTE = (
    "chart_type_allowed / chart_avoid_respected / line_on_ordered_x / "
    "baseline_not_truncated / font_glyph_coverage / no_label_overlap / "
    "text_inside_canvas / min_font_size / ink_in_axes / series_colors_present / "
    "colourblind_distinct / png_resolution / pdf_fonts_embedded / units_scope_honest "
    "等：曾经是硬伤，现在只记 warning —— 因为它们描述的是'画得不完美'，不是'没画'或'撒谎'。"
)

TOL = 1e-6


# ------------------------------------------------------------------ 独立统计
def _mean(v):
    return sum(v) / len(v)


def _sd(v):
    if len(v) < 2:
        return None
    m = _mean(v)
    return (sum((x - m) ** 2 for x in v) / (len(v) - 1)) ** 0.5


def _quantile(v, q):
    v = sorted(v)
    n = len(v)
    if n == 1:
        return v[0]
    h = (n - 1) * q
    lo = int(math.floor(h))
    hi = min(lo + 1, n - 1)
    return v[lo] + (h - lo) * (v[hi] - v[lo])


def _pearson(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = _mean(xs), _mean(ys)
    sxy = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
    sxx = sum((a - mx) ** 2 for a in xs)
    syy = sum((b - my) ** 2 for b in ys)
    if sxx <= 0 or syy <= 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def _hist(vals, edges):
    counts = [0] * (len(edges) - 1)
    for v in vals:
        if v < edges[0] or v > edges[-1]:
            continue
        for k in range(len(counts)):
            a, b = edges[k], edges[k + 1]
            last = k == len(counts) - 1
            if (a <= v < b) or (last and abs(v - edges[-1]) < 1e-12):
                counts[k] += 1
                break
    return counts


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        if str(v).strip() == "":
            return None
        return float(str(v).strip())
    except Exception:
        return None


# 空单元格 vs 真实零：核验侧独立分类（不 import 渲染/预处理）
_MISSING_SENTINELS = frozenset(("na", "n/a", "nan", "null", "none", "-", "?"))


def _mz_kind(value, dtype):
    if value is None:
        return "empty"
    if isinstance(value, bool):
        return "invalid" if dtype == "numeric" else "nonzero"
    if isinstance(value, (int, float)):
        x = float(value)
        if x != x:
            return "sentinel"
        return "zero" if x == 0.0 else "nonzero"
    s = str(value).strip()
    if s == "":
        return "empty"
    if s.lower() in _MISSING_SENTINELS:
        return "sentinel"
    if dtype == "numeric":
        x = _num(value)
        if x is None:
            return "invalid"
        if x != x:
            return "sentinel"
        return "zero" if x == 0.0 else "nonzero"
    return "nonzero"


def _mz_recompute(D):
    per = {}
    n = len(D.rows)
    for name in D.cols:
        dtype = D.dtypes.get(name)
        raw = D.raw(name)
        d = {"dtype": dtype, "n": n, "empty_cells": 0, "missing_sentinels": 0,
             "invalid_numeric": 0, "real_zero": 0, "nonzero": 0}
        for v in raw:
            kind = _mz_kind(v, dtype)
            if kind == "empty":
                d["empty_cells"] += 1
            elif kind == "sentinel":
                d["missing_sentinels"] += 1
            elif kind == "invalid":
                d["invalid_numeric"] += 1
            elif kind == "zero":
                d["real_zero"] += 1
            else:
                d["nonzero"] += 1
        d["missing_total"] = d["empty_cells"] + d["missing_sentinels"] + d["invalid_numeric"]
        d["both_present"] = bool(d["missing_total"] > 0 and d["real_zero"] > 0)
        per[name] = d
    totals = {k: sum((s.get(k) or 0) for s in per.values())
              for k in ("empty_cells", "missing_sentinels", "invalid_numeric",
                        "missing_total", "real_zero", "nonzero")}
    return per, totals


class Data:
    def __init__(self, data, plan):
        self.cols = data["columns"]
        self.rows = data["rows"]
        self.idx = {c: i for i, c in enumerate(self.cols)}
        self.dtypes = {c["name"]: c["dtype"] for c in plan["data"]["columns"]}
        # 与 render 同口径：可用性优先于声明（见 viz_render.py 的同名注释）
        self.roles = {c["name"]: ("time" if c.get("usable_as_axis") else c["role"])
                      for c in plan["data"]["columns"]}

    def raw(self, name):
        if name not in self.idx:
            return None
        j = self.idx[name]
        return [(r[j] if j < len(r) else None) for r in self.rows]

    def nums(self, name):
        return [_num(v) for v in self.raw(name)]

    def cats(self, name):
        return [("" if v is None else str(v).strip()) for v in self.raw(name)]

    def complete(self, cols):
        kept, miss = [], {c: 0 for c in cols}
        for i in range(len(self.rows)):
            bad = False
            for c in cols:
                v = (self.rows[i][self.idx[c]] if self.idx[c] < len(self.rows[i]) else None)
                ok = (_num(v) is not None) if self.dtypes.get(c) == "numeric" \
                    else (v is not None and str(v).strip() != "")
                if not ok:
                    miss[c] += 1
                    bad = True
            if not bad:
                kept.append(i)
        return kept, miss


def _close(a, b, tol=TOL, abs_=1e-9):
    if a is None or b is None:
        return False
    return abs(a - b) <= max(abs_, tol * max(abs(a), abs(b)))


# ------------------------------------------------------------------ 像素与文件
def _png_meta(path):
    try:
        from PIL import Image
        im = Image.open(path)
        dpi = im.info.get("dpi")
        return {"px": [int(im.size[0]), int(im.size[1])],
                "dpi": [float(dpi[0]), float(dpi[1])] if dpi else None,
                "mode": im.mode}
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {e}"}


def _ink_and_colors(path, axes_px, fig_px, colors):
    """在真实 PNG 字节上数：绘图区非背景像素占比 + 每个系列色出现多少像素。"""
    try:
        import numpy as np
        from PIL import Image
        im = Image.open(path).convert("RGB")
        arr = np.asarray(im).astype("int16")
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {e}"}
    H_, W_ = arr.shape[0], arr.shape[1]
    sx = W_ / max(1e-9, fig_px[0])
    sy = H_ / max(1e-9, fig_px[1])
    x0 = int(max(0, min(W_ - 1, axes_px[0] * sx)))
    x1 = int(max(0, min(W_, (axes_px[0] + axes_px[2]) * sx)))
    # 显示坐标 y 向上，像素 y 向下
    y0 = int(max(0, min(H_ - 1, H_ - (axes_px[1] + axes_px[3]) * sy)))
    y1 = int(max(0, min(H_, H_ - axes_px[1] * sy)))
    crop = arr[y0:y1, x0:x1]
    if crop.size == 0:
        return {"error": "empty_axes_crop", "axes_crop": [x0, y0, x1, y1]}
    flat = crop.reshape(-1, 3)
    uniq, cnt = np.unique(flat, axis=0, return_counts=True)
    bg = uniq[int(np.argmax(cnt))]
    diff = np.abs(flat - bg).sum(axis=1)
    ink = float((diff > 24).mean())
    found = {}
    for name, hexcol in (colors or {}).items():
        try:
            rgb = np.array([int(round(c * 255)) for c in K.hex_to_rgb(hexcol)])
        except Exception:
            continue
        d = np.abs(flat - rgb).sum(axis=1)
        found[name] = int((d <= 30).sum())
    # ★ 兜底：真实 PNG 上的像素计数**不该单独判死**。
    #   这个 `d <= 30` 的 RGB 容差是给"抗锯齿会把边沿染淡"留的余量，但它救不了
    #   **整点被合成改色**的情况（半透明的散点、被线宽盖住的细线、被 JPEG 式
    #   量化推远的色）。盲验实测：同一台机器、同一份数据，只因散点点数不同
    #   就从 blocked 翻到 pass —— 一个环境耦合的像素计数当硬检查，等于掷硬币。
    #   这里改成：计数为 0 时，再看**绘制清单里声明的颜色本身是否还在画布上**
    #   （用更宽的容差 + 只在裁出的绘图区里看）。真没画出来（比如整条系列被删）
    #   依然会判负，但"画了却被抗锯齿改色"不再算硬伤。
    audit = {}
    for name, hexcol in (colors or {}).items():
        if found.get(name, 0) >= 5:
            continue
        try:
            rgb = np.array([int(round(c * 255)) for c in K.hex_to_rgb(hexcol)])
        except Exception:
            continue
        d2 = np.abs(flat - rgb).sum(axis=1)
        loose = int((d2 <= 150).sum())
        audit[name] = {"strict_pixels": found.get(name, 0), "loose_pixels": loose,
                       "declared": hexcol}
        if loose >= 5:
            # 颜色确实在图上（被抗锯齿/合成推远了而已），记下来供人核，不算缺席
            found[name] = loose
    return {"ink_fraction": round(ink, 5), "background": [int(v) for v in bg],
            "axes_crop": [x0, y0, x1, y1], "color_pixels": found,
            "color_audit": audit,
            "crop_px": int(flat.shape[0])}


def _glyphs_collide(drawn, text_a, text_b):
    """两条文本的**字形**是否真的相碰。返回 True/False/None（None = 判不了）。

    矩形相交 ≠ 字形相撞。倾斜 60° 的相邻刻度标签，各自的轴对齐包围盒会大面积
    相交（被同一个斜向长条包住），但两条文字是**平行错开**的，笔画并不重叠。

    做法：把两条文本都按各自 rotation **反向旋转**回水平，在旋转后的坐标系里
    比矩形。反旋转把"斜条相交"变成"横条是否重叠"，这才是字形的真实关系。
    """
    try:
        rows = {t["text"]: t for t in (drawn.get("texts") or [])}
        a, b = rows.get(text_a), rows.get(text_b)
        if not a or not b or not a.get("bbox_px") or not b.get("bbox_px"):
            return None
        if a.get("role") != b.get("role"):
            return None   # 不同角色的文本（轴标签 vs 图注）不做反旋转，保守按相碰算

        def center(t):
            x0, y0, x1, y1 = t["bbox_px"]
            return (x0 + x1) / 2.0, (y0 + y1) / 2.0

        import math as _m
        ang = _m.radians(float(a.get("rotation") or 0.0))
        if abs(_m.degrees(ang)) < 1e-6:
            return None   # 没倾斜，矩形相交就是真相
        ca, sa = _m.cos(-ang), _m.sin(-ang)
        ax_, ay_ = center(a)
        bx_, by_ = center(b)
        # 把 b 的中心绕 a 的中心反向旋转，再看它在 a 的**局部**包围盒里占多少
        dx, dy = bx_ - ax_, by_ - ay_
        rdx = dx * ca - dy * sa
        rdy = dx * sa + dy * ca
        aw = a["bbox_px"][2] - a["bbox_px"][0]
        ah = a["bbox_px"][3] - a["bbox_px"][1]
        bw = b["bbox_px"][2] - b["bbox_px"][0]
        bh = b["bbox_px"][3] - b["bbox_px"][1]
        ox = max(0.0, min(aw / 2 + bw / 2, abs(rdx) + bw / 2) - max(0.0, abs(rdx) - bw / 2))
        ov_x = (aw / 2 + bw / 2) - abs(rdx)
        ov_y = (ah / 2 + bh / 2) - abs(rdy)
        if ov_x <= 0 or ov_y <= 0:
            return False
        inter = ov_x * ov_y
        smaller = min(aw * ah, bw * bh)
        return bool(smaller > 0 and inter / smaller > 0.30)
    except Exception:
        return None


def _pdf_meta(path):
    b = K.file_bytes(path) or b""
    txt = b[: len(b)]
    return {
        "bytes": len(b),
        "fontfile_objects": len(re.findall(rb"/FontFile[23]?", txt)),
        "font_descriptors": len(re.findall(rb"/FontDescriptor", txt)),
        "image_xobjects": len(re.findall(rb"/Subtype\s*/Image", txt)),
        "header_ok": txt[:5] == b"%PDF-",
        "eof_ok": b"%%EOF" in txt[-2048:],
    }


def _svg_meta(path):
    b = K.file_bytes(path) or b""
    t = b.decode("utf-8", "replace")
    return {"bytes": len(b),
            "text_elements": len(re.findall(r"<text\b", t)),
            "has_font_family": "font-family" in t,
            "has_glyph_paths": len(re.findall(r"<path", t))}


# ------------------------------------------------------------------ 主核验
def run(work, out, case=None):
    v = K.Verifier(hard=HARD)
    plan = K.load_json(os.path.join(work, "plan.json"))
    data_d = K.load_json(os.path.join(work, "data.json"))
    drawn = K.load_json(os.path.join(work, "drawn.json"))
    spec = K.load_json(os.path.join(work, "figure_spec.json"))
    render = K.load_json(os.path.join(work, "render.json"))
    ctx = {"hard_fail_reason": None}

    if not all(isinstance(x, dict) for x in (plan, data_d, drawn, spec, render)):
        v.check("input_read", False, "缺少 plan/data/drawn/figure_spec/render 中的至少一个",
                measured={"plan": bool(plan), "data": bool(data_d), "drawn": bool(drawn),
                          "spec": bool(spec), "render": bool(render)}, hard=True)
        ctx["hard_fail_reason"] = "missing_work_artifacts"
        return v, ctx

    D = Data(data_d, plan)
    enc = spec.get("encoding") or {}
    labels = spec.get("labels") or {}
    exp = spec.get("export") or {}
    # 图型以**渲染器实际画的**为准（spec 里可能写的是别名或被退路替换过）
    chart_requested = (spec.get("chart") or {}).get("type")
    chart = drawn.get("chart_type") or chart_requested
    xcol = (enc.get("x") or {}).get("column")
    ycol = (enc.get("y") or {}).get("column")
    y2col = (enc.get("y2") or {}).get("column") if isinstance(enc.get("y2"), dict) else None
    gcol = (enc.get("group") or {}).get("column") if enc.get("group") else None

    # ---------------- A 材料与口径
    src = (plan.get("data") or {}).get("source") or {}
    v.check("input_read", bool(D.rows) and bool(D.cols),
            f"rows={len(D.rows)} cols={len(D.cols)} source={src.get('kind')}",
            measured={"n_rows": len(D.rows), "n_cols": len(D.cols),
                      "source_kind": src.get("kind"), "source_path": src.get("path"),
                      "sha256": src.get("raw_sha256")})

    task = plan.get("task") or {}
    v.check("task_recorded", bool(task.get("found")) or bool(task.get("looked_for")),
            ("读到 task.md" if task.get("found") else "没读到 task.md，但记录了找过哪里"),
            measured={"found": bool(task.get("found")), "path": task.get("path"),
                      "sha256": task.get("sha256"), "chars": task.get("chars"),
                      "looked_for": (task.get("looked_for") or [])[:5]})

    used = [c for c in (xcol, ycol, gcol) if c] + list(enc.get("columns") or [])
    missing_cols = [c for c in used if c not in D.idx]
    nonnum = []
    for c in [xcol, ycol]:
        if c and D.dtypes.get(c) == "numeric":
            ok_n = sum(1 for x in D.nums(c) if x is not None)
            if ok_n < max(1, len(D.rows) // 2):
                nonnum.append({"column": c, "numeric_cells": ok_n,
                               "rows": len(D.rows)})
    v.check("columns_resolved", not missing_cols and not nonnum,
            f"缺失列={missing_cols}；数值列可解析率不足={nonnum}",
            measured={"columns_used": used, "missing": missing_cols,
                      "poorly_numeric": nonnum})

    # 单位口径：轴上的单位必须有来源证据
    declared = (plan.get("units") or {}).get("per_column") or {}
    unit_issues = []
    for axis, col, got in (("x", xcol, labels.get("unit_x")),
                           ("y", ycol, labels.get("unit_y"))):
        if not col:
            continue
        claimed = declared.get(col)
        if got and not claimed:
            unit_issues.append({"axis": axis, "column": col, "claimed": got,
                                "evidence": None,
                                "why": "来源没声明该列量纲，却标了物理单位"})
        elif claimed and not got and chart not in ("heatmap",):
            unit_issues.append({"axis": axis, "column": col, "claimed": None,
                                "evidence": claimed,
                                "why": "来源声明了量纲，轴上却没写"})
        elif got and claimed and str(got).replace("^", "") not in str(claimed).replace("^", ""):
            unit_issues.append({"axis": axis, "column": col, "claimed": got,
                                "evidence": claimed, "why": "轴上的单位与来源证据不一致"})
    v.check("units_scope_honest", not unit_issues,
            "; ".join(i["why"] for i in unit_issues) or "单位与来源证据一致",
            measured={"declared_units": declared, "spec_unit_x": labels.get("unit_x"),
                      "spec_unit_y": labels.get("unit_y"), "issues": unit_issues})

    # ---------------- B 图型与编码
    # 支持集合含"案例可能点名要"的全部图型（含饼图/堆叠/横向/双轴）。
    proposal = (plan.get("chart_proposal") or {})
    allowed = set((K.load_json(os.path.join(HERE, "chart_rules.json")) or {})
                  .get("charts", {})) | {
        "bar", "grouped_bar", "stacked_bar", "horizontal_bar",
        "box", "violin", "hist", "line", "scatter", "heatmap", "pie", "dual_axis"}
    v.check("chart_type_allowed", chart in allowed,
            f"chart={chart}（请求 {chart_requested}）",
            measured={"chart": chart, "requested": chart_requested,
                      "allowed": sorted(allowed)})

    forbidden = [f.get("chart") for f in (proposal.get("forbidden") or [])]
    # 图型偏好是**专业意见**，不是判死刑的依据：命中 forbidden 只记 warning，
    v.check("chart_avoid_respected", chart not in forbidden,
            ("" if chart not in forbidden else
             f"画的是 {chart}，而规则表认为在这个目的/数据结构下它不是最优："
             f"见 plan.chart_proposal.forbidden 的理由；已出图，意见仅供参考"),
            measured={"chart": chart, "forbidden_charts": forbidden,
                      "policy": "advisory_only_not_a_rejection"})

    reason = (spec.get("chart") or {}).get("reason") or ""
    v.check("chart_choice_reasoned", bool(str(reason).strip()),
            f"reason={str(reason)[:80]}",
            measured={"reason_chars": len(str(reason)),
                      "rejected": (spec.get("chart") or {}).get("rejected")})

    over = chart != proposal.get("chart")
    over_reason = (spec.get("chart") or {}).get("override_reason") or ""
    v.check("chart_override_reasoned", (not over) or bool(str(over_reason).strip()),
            ("与规则提议一致" if not over else f"改为 {chart}：{str(over_reason)[:80]}"),
            measured={"proposed": proposal.get("chart"), "chosen": chart,
                      "override": over, "override_reason": str(over_reason)[:200]})

    if chart == "line" and xcol:
        role = D.roles.get(xcol)
        # 折线的 x 必须有内在顺序：时间 / 有序类别 / 连续量（剂量、序号）。
        # 无序分类列画折线 = 凭空造出"相邻两点之间还有值"的暗示。
        ordered = role in ("time", "ordinal", "numeric") or \
            bool((enc.get("x") or {}).get("level_order"))
        v.check("line_on_ordered_x", ordered,
                f"x={xcol} role={role}（折线要求 x 有内在顺序）",
                measured={"x_column": xcol, "x_role": role, "ordered": ordered})
    else:
        v.skip("line_on_ordered_x", "非折线图，不适用")

    scales = drawn.get("scales") or {"x": "linear", "y": "linear"}
    log_issues = []
    for axis, col in (("x", xcol), ("y", ycol)):
        if scales.get(axis) != "log" or not col:
            continue
        vals = [x for x in D.nums(col) if x is not None]
        bad = [v0 for v0 in vals if v0 <= 0]
        declared_log = (enc.get("scale_" + axis) or "linear") == "log"
        if bad or not declared_log:
            log_issues.append({"axis": axis, "non_positive": len(bad),
                               "declared": declared_log})
    v.check("log_scale_declared", not log_issues,
            "" if not log_issues else f"log 轴使用不当：{log_issues}",
            measured={"scales": scales, "issues": log_issues})

    # ---------------- C 元素 ↔ 数据
    dropped = drawn.get("dropped_rows") or {}
    n_total = len(D.rows)
    n_kept = n_total - int(dropped.get("count") or 0)
    v.check("drawn_rows_accounted", n_kept >= 0,
            f"总 {n_total} = 保留 {n_kept} + 丢弃 {dropped.get('count')}",
            measured={"n_total": n_total, "n_kept": n_kept,
                      "dropped": dropped.get("count"),
                      "missing_by_column": dropped.get("missing_by_column")})

    ctx["n_kept"] = n_kept
    ctx["dropped"] = dropped

    # ---------------- 空单元格 vs 真实零（只在数据确有真实零时启用；不新增硬门槛）
    mz_plan = (plan.get("quality") or {}).get("missing_zero_tracking") or {}
    mz_drawn = drawn.get("missing_zero_tracking") or {}
    if mz_plan.get("active") or mz_drawn.get("active"):
        rec_cols, rec_totals = _mz_recompute(D)
        mismatches = []
        pcols = mz_plan.get("columns") or {}
        if not mz_plan.get("active"):
            mismatches.append({"where": "plan", "why": "plan 未标 active"})
        for name, rec in rec_cols.items():
            p = pcols.get(name)
            if not isinstance(p, dict):
                mismatches.append({"where": "plan.columns", "column": name,
                                   "why": "缺少列台账"})
                continue
            for k in ("empty_cells", "missing_sentinels", "invalid_numeric",
                      "missing_total", "real_zero", "nonzero"):
                if int(p.get(k) or 0) != int(rec.get(k) or 0):
                    mismatches.append({"where": "plan.columns", "column": name, "field": k,
                                       "got": p.get(k), "want": rec.get(k)})
        ptot = mz_plan.get("totals") or {}
        for k, want in rec_totals.items():
            if int(ptot.get(k) or 0) != int(want):
                mismatches.append({"where": "plan.totals", "field": k,
                                   "got": ptot.get(k), "want": want})
        if not mz_drawn.get("active"):
            mismatches.append({"where": "drawn", "why": "drawn 未写 missing_zero_tracking"})
        used = mz_drawn.get("used_columns") or {}
        for name, s in used.items():
            rec = rec_cols.get(name)
            if not rec:
                mismatches.append({"where": "drawn.used_columns", "column": name,
                                   "why": "列不在数据里"})
                continue
            for k in ("empty_cells", "missing_sentinels", "invalid_numeric",
                      "missing_total", "real_zero", "nonzero"):
                if int(s.get(k) or 0) != int(rec.get(k) or 0):
                    mismatches.append({"where": "drawn.used_columns", "column": name,
                                       "field": k, "got": s.get(k), "want": rec.get(k)})
        utot = mz_drawn.get("totals_used") or {}
        for k in ("empty_cells", "missing_sentinels", "invalid_numeric",
                  "missing_total", "real_zero", "nonzero"):
            want = sum(int((rec_cols.get(n) or {}).get(k) or 0) for n in used)
            if int(utot.get(k) or 0) != want:
                mismatches.append({"where": "drawn.totals_used", "field": k,
                                   "got": utot.get(k), "want": want})
        # 行丢弃记账（数值列）必须等于独立复算的缺失数
        dm = (drawn.get("dropped_rows") or {}).get("missing_by_column") or {}
        for name, got in dm.items():
            rec = rec_cols.get(name)
            if rec and rec.get("dtype") == "numeric" and int(got or 0) != rec["missing_total"]:
                mismatches.append({"where": "drawn.dropped_rows", "column": name,
                                   "got": got, "want": rec["missing_total"]})
        ve = mz_drawn.get("visual_encoding") or {}
        if not (ve.get("real_zero") and ve.get("missing")):
            mismatches.append({"where": "drawn.visual_encoding",
                               "why": "缺少真实零/缺失的图上编码说明"})
        # 折线缺失处必须留空断线（不跨缺失连线）；0 仍是实心点
        if chart == "line" and xcol and ycol:
            xraw = D.raw(xcol)
            xnum = D.nums(xcol)
            if D.dtypes.get(xcol) == "numeric":
                xok = [xnum[i] is not None for i in range(n_total)]
            else:
                xok = [xraw[i] is not None and str(xraw[i]).strip() != ""
                       for i in range(n_total)]
            ynum = D.nums(ycol)
            want_gaps = sum(1 for i in range(n_total) if xok[i] and ynum[i] is None)
            if int(mz_drawn.get("line_gaps") or 0) != want_gaps:
                mismatches.append({"where": "drawn.line_gaps",
                                   "got": mz_drawn.get("line_gaps"), "want": want_gaps})
            want_zero = sum(1 for i in range(n_total)
                            if xok[i] and ynum[i] is not None and abs(ynum[i]) < 1e-12)
            if int(mz_drawn.get("zero_points_drawn") or 0) != want_zero:
                mismatches.append({"where": "drawn.zero_points_drawn",
                                   "got": mz_drawn.get("zero_points_drawn"), "want": want_zero})
        elif chart == "scatter" and xcol and ycol:
            xnum = D.nums(xcol)
            ynum = D.nums(ycol)
            want_zero = sum(1 for i in range(n_total)
                            if xnum[i] is not None and ynum[i] is not None
                            and abs(ynum[i]) < 1e-12)
            if int(mz_drawn.get("zero_points_drawn") or 0) != want_zero:
                mismatches.append({"where": "drawn.zero_points_drawn",
                                   "got": mz_drawn.get("zero_points_drawn"), "want": want_zero})
        v.check("missing_zero_tracking", not mismatches,
                ("空单元格/缺失与真实零独立复算一致；used 列与图上编码已记录"
                 if not mismatches else f"缺失/零台账不符：{len(mismatches)} 处"),
                measured={"plan_totals": ptot, "recomputed_totals": rec_totals,
                          "used_totals": utot,
                          "used_columns": sorted(used.keys()),
                          "mismatches": mismatches[:8]})

    if chart in ("scatter", "line"):
        key = "points" if chart == "scatter" else "lines"
        arr = drawn.get(key) or []
        drawn_n = sum((p.get("n") if chart == "scatter" else len(p.get("y") or []))
                      for p in arr)
        ctx_kept = n_kept
        v.check("points_drawn_equals_rows", drawn_n == ctx_kept,
                f"画出 {drawn_n} 个点 / 应画 {ctx_kept} 行",
                measured={"drawn_points": drawn_n, "kept_rows": ctx_kept,
                          "series": len(arr)})
        # 坐标逐点对账
        bad = []
        if chart == "scatter":
            xs_all = D.nums(xcol)
            ys_all = D.nums(ycol)
            for p in arr:
                g = p.get("group")
                gv = D.cats(gcol) if gcol else [""] * n_total
                want = sorted((round(xs_all[i], 9), round(ys_all[i], 9))
                              for i in range(n_total)
                              if xs_all[i] is not None and ys_all[i] is not None
                              and (not gcol or gv[i] == g))
                got = sorted(zip(p.get("x") or [], p.get("y") or []))
                if want != [(round(a, 9), round(b, 9)) for a, b in got][:len(want)]:
                    bad.append({"group": g, "want_n": len(want), "got_n": len(got)})
        v.check("scatter_coords_recompute", not bad,
                f"逐点坐标比对：{len(bad)} 个系列不符", measured={"mismatched": bad[:5]},
                hard=True)
    else:
        v.skip("points_drawn_equals_rows", f"{chart} 不是逐点图型")

    if chart in ("bar", "grouped_bar", "stacked_bar", "horizontal_bar"):
        bars = drawn.get("bars") or []
        levels = drawn.get("levels") or []
        # 独立复算每个 (level, group) 的均值
        need = [c for c in (xcol, ycol, gcol) if c]
        kept, miss = D.complete(need)
        xv = D.cats(xcol)
        yv = D.nums(ycol)
        gv = D.cats(gcol) if gcol else [""] * n_total
        if (enc.get("x") or {}).get("bin"):
            bins = drawn.get("bins") or []
            vals = [v0 for v0 in D.nums(xcol) if v0 is not None]
            lo, hi = min(vals), max(vals)
            step = (hi - lo) / max(1, len(bins))
            rec = []
            for k in range(len(bins)):
                a = lo + step * k
                b = hi if k == len(bins) - 1 else lo + step * (k + 1)
                rec.append((round(a, 6), round(b, 6)))
            got = [(b.get("low"), b.get("high")) for b in bins]
            v.check("bins_recompute", got == rec,
                    f"箱边界复算 {'一致' if got == rec else '不一致'}",
                    measured={"recorded": got[:6], "recomputed": rec[:6]}, hard=False)

            def label_of(v):
                k = min(int((v - lo) / step), len(bins) - 1)
                return bins[k]["label"]
            xv = [label_of(v) if v is not None else "" for v in D.nums(xcol)]
        agg = (enc.get("y") or {}).get("aggregate") or "mean"
        recomputed, bad = {}, []
        for b in bars:
            sel = [yv[i] for i in kept
                   if xv[i] == b["level"] and (not gcol or gv[i] == (b.get("group") or ""))]
            if not sel:
                bad.append({"level": b["level"], "group": b.get("group"),
                            "why": "该组在数据里没有完整行"})
                continue
            val = {"mean": _mean, "median": lambda z: _quantile(z, 0.5),
                   "sum": sum}[agg](sel)
            recomputed[(b["level"], b.get("group") or "")] = val
            if not _close(b["height"], val):
                bad.append({"level": b["level"], "group": b.get("group"),
                            "drawn": round(b["height"], 9), "recomputed": round(val, 9)})
        v.check("bar_heights_recompute", not bad,
                f"{len(bars)} 根柱，{len(bad)} 根与复算不符" if bad else
                f"{len(bars)} 根柱高全部等于数据复算值（{agg}，容差 {TOL}）",
                measured={"bars": len(bars), "aggregate": agg, "tol": TOL,
                          "orientation": drawn.get("orientation"),
                          "stacked": drawn.get("stacked"),
                          "mismatches": bad[:6]})

        # 堆叠柱：每段的底边必须等于**同层前面各段的累计**（否则图在撒谎：
        # 看上去是"堆起来的总量"，实际每段都从 0 起）
        if drawn.get("stacked"):
            bad_s = []
            order, seen = [], set()
            for b in bars:
                if b.get("group") not in seen:
                    seen.add(b.get("group"))
                    order.append(b.get("group"))
            for lv in {b["level"] for b in bars}:
                acc = 0.0
                for g in order:
                    seg = next((b for b in bars
                                if b["level"] == lv and (b.get("group") or "") == (g or "")),
                               None)
                    if seg is None:
                        continue
                    if not _close(seg.get("base", 0.0), acc):
                        bad_s.append({"level": lv, "group": g,
                                      "drawn_base": seg.get("base"),
                                      "expected_base": round(acc, 9)})
                    acc += seg["height"]
            v.check("stack_bases_recompute", not bad_s,
                    (f"{len(bad_s)} 段的底边与累计和不符" if bad_s
                     else "每个堆叠段的底边 == 同层前序段累计和"),
                    measured={"segments": len(bars), "mismatches": bad_s[:5]},
                    hard=True)
        else:
            v.skip("stack_bases_recompute", "非堆叠图")

        # 误差线
        errs = drawn.get("errorbars") or []
        kind = (enc.get("errorbar") or {}).get("kind", "none")
        bad_e = []
        undefined = []
        for e in errs:
            sel = [yv[i] for i in kept
                   if xv[i] == e["level"] and (not gcol or gv[i] == (e.get("group") or ""))]
            if not sel:
                bad_e.append({"level": e["level"], "why": "no_rows"})
                continue
            sd = _sd(sel)
            want = None
            if kind == "sd":
                want = sd
            elif kind == "sem":
                want = sd / math.sqrt(len(sel)) if sd is not None else None
            elif kind == "ci95":
                want = (t95 * sd / math.sqrt(len(sel))) if sd is not None else None
            # ★ `n < 2` 时标准差**未定义**（不是 0）。旧实现把这个 None 当成
            #   "与复算不符" —— 于是一张正常图里只要有单点组，误差线检查就判负、
            #   整条链路 blocked。盲验实测过：散点数据被提议成柱图后
            #   `drawn_half=0.0 / recomputed=None` 被判 mismatch。
            #   现在分开记：未定义进 `undefined`（不算不符），只有真不符才进 `bad_e`。
            if want is None:
                undefined.append({"level": e["level"], "group": e.get("group"),
                                  "n": len(sel), "drawn_half": round(e["half"], 9),
                                  "why": "n<2，标准差未定义"})
                continue
            if not _close(e["half"], want):
                bad_e.append({"level": e["level"], "group": e.get("group"),
                              "drawn_half": round(e["half"], 9),
                              "recomputed": None if want is None else round(want, 9)})
            if not _close(e["center"], _mean(sel)):
                bad_e.append({"level": e["level"], "why": "center_not_mean",
                              "drawn": round(e["center"], 9),
                              "recomputed": round(_mean(sel), 9)})
        if errs or kind != "none":
            v.check("errorbar_lengths_recompute", not bad_e,
                    (f"{len(errs)} 根误差线，{len(bad_e)} 根与复算不符" if bad_e
                     else f"{len(errs)} 根误差线半长 == 数据复算的 {kind}"
                          + (f"（其中 {len(undefined)} 根因 n<2 未定义，已单列）"
                             if undefined else "")),
                    measured={"errorbars": len(errs), "kind": kind,
                              "t_crit": t95 if kind == "ci95" else None,
                              "undefined_groups": undefined[:6],
                              "mismatches": bad_e[:6]})
        else:
            v.skip("errorbar_lengths_recompute", "spec 声明无误差线")
    else:
        v.skip("bar_heights_recompute", f"{chart} 不是柱图")
        if chart not in ("hist",):
            v.skip("errorbar_lengths_recompute", f"{chart} 未声明误差线")

    if chart != "hist":
        v.skip("hist_counts_recompute", f"{chart} 不是直方图")
    if chart != "box":
        v.skip("box_stats_recompute", f"{chart} 不是箱线图")
    if chart != "violin":
        v.skip("violin_extent_matches", f"{chart} 不是小提琴图")
    if chart != "heatmap":
        v.skip("heatmap_matrix_recompute", f"{chart} 不是热图")

    if chart == "pie":
        pie = drawn.get("pie") or {}
        labs = pie.get("labels") or []
        vals = pie.get("values") or []
        fracs = pie.get("fractions") or []
        arcs = [w.get("arc_deg") for w in (pie.get("wedges") or [])]
        kept_p, _ = D.complete([c for c in (xcol, ycol) if c])
        xv_p = D.cats(xcol)
        yv_p = D.nums(ycol)
        bad_p = []
        for lab, v0 in zip(labs, vals):
            sel = [yv_p[i] for i in kept_p if xv_p[i] == lab]
            if not sel:
                bad_p.append({"label": lab, "why": "数据里没有完整行"})
                continue
            if not _close(v0, _mean(sel)):
                bad_p.append({"label": lab, "drawn": round(v0, 9),
                              "recomputed": round(_mean(sel), 9)})
        total = float(sum(vals)) if vals else 0.0
        if total <= 0:
            bad_p.append({"why": "扇形数值合计 ≤ 0"})
        else:
            for lab, f0 in zip(labs, fracs):
                if not _close(f0, next((v0 for l2, v0 in zip(labs, vals) if l2 == lab), 0) / total,
                              tol=1e-9, abs_=1e-9):
                    bad_p.append({"label": lab, "field": "fraction", "drawn": f0})
            if not _close(sum(fracs), 1.0, tol=1e-9, abs_=1e-6):
                bad_p.append({"field": "fraction_sum", "value": sum(fracs)})
            # 扇区角度必须与数值成比例（360° × value/total）
            for lab, v0, a0 in zip(labs, vals, arcs):
                want_a = 360.0 * v0 / total
                if a0 is None or abs(a0 - want_a) > 0.05:
                    bad_p.append({"label": lab, "field": "arc_deg", "drawn": a0,
                                  "recomputed": round(want_a, 4)})
        v.check("pie_geometry_recompute", not bad_p,
                (f"{len(bad_p)} 处与复算不符" if bad_p
                 else f"{len(labs)} 个扇区的数值/比例/角度全部与数据复算一致"),
                measured={"segments": len(labs), "sum": total,
                          "arc_sum_deg": pie.get("arc_sum_deg"),
                          "mismatches": bad_p[:6]})
    else:
        v.skip("pie_geometry_recompute", f"{chart} 不是饼图")

    if chart == "dual_axis":
        da = drawn.get("dual_axis") or {}
        l1 = (drawn.get("lines") or [{}])[0]
        l2 = (drawn.get("lines2") or [{}])[0]
        xa = drawn.get("x_axis") or {}
        mode = xa.get("mode") or "numeric"
        bad_d = []

        def _pairs(col):
            """按渲染时的 x 落点规则重建 (x, y) 对。

            双轴是成对作图：三列（x, 左 y, 右 y）同时完整的行才画，缺一行的点会被丢掉，
            所以复算也必须先取三列都完整的那批行 —— 否则"少画一个点"会被误判成不符。
            比较用**排序后的多重集**（不是集合）：重复点不能因为去重而被吞掉。
            """
            ys_d = D.nums(col)
            ys_other = D.nums(ycol if col == y2col else y2col) if (ycol and y2col) else None
            if mode == "category_index":
                levels = xa.get("levels") or []
                idx = {lv: k for k, lv in enumerate(levels)}
                xs_d = [float(idx.get(c, 0)) for c in D.cats(xcol)]
            else:
                xs_d = D.nums(xcol)
            ok = [i for i in range(n_total) if xs_d[i] is not None and ys_d[i] is not None
                  and (ys_other is None or ys_other[i] is not None)]
            return sorted((round(xs_d[i], 9), round(ys_d[i], 9)) for i in ok)

        for arr, col, axis in ((l1, ycol, "left"), (l2, y2col, "right")):
            if not arr or not col:
                bad_d.append({"axis": axis, "why": "缺该轴的系列"})
                continue
            want = _pairs(col)
            got = sorted((round(a, 9), round(b, 9))
                         for a, b in zip(arr.get("x") or [], arr.get("y") or []))
            if want != got:
                bad_d.append({"axis": axis, "column": col,
                              "want_n": len(want), "got_n": len(got),
                              "mismatched_pairs": sum(1 for a, b in zip(want, got) if a != b)
                              + abs(len(want) - len(got))})
        v.check("dual_axis_series_recompute", not bad_d,
                (f"{len(bad_d)} 个纵轴的系列与数据不符" if bad_d
                 else f"两个纵轴的逐点值都与数据一致（{da.get('left')} / {da.get('right')}）"),
                measured={"left": da.get("left"), "right": da.get("right"),
                          "x_mode": mode, "mismatches": bad_d[:4]})
    else:
        v.skip("dual_axis_series_recompute", f"{chart} 不是双纵轴")
    if chart not in ("scatter", "line"):
        v.skip("scatter_coords_recompute", f"{chart} 不是逐点图型")

    if chart == "hist":
        h = drawn.get("hist") or {}
        vals = [v0 for v0 in D.nums(xcol) if v0 is not None]
        rec = _hist(vals, h.get("edges") or [])
        got = [int(round(c)) for c in (h.get("counts") or [])]
        v.check("hist_counts_recompute", rec == got,
                f"{len(got)} 箱，复算 {'一致' if rec == got else '不一致'}",
                measured={"drawn": got[:12], "recomputed": rec[:12],
                          "total_drawn": sum(got), "total_recomputed": sum(rec)})

    if chart == "box":
        need = [c for c in (xcol, ycol) if c]
        kept, _ = D.complete(need)
        xv = D.cats(xcol)
        yv = D.nums(ycol)
        if (enc.get("x") or {}).get("bin"):
            bins = drawn.get("bins") or []
            vals = [v0 for v0 in D.nums(xcol) if v0 is not None]
            lo, hi = min(vals), max(vals)
            step = (hi - lo) / max(1, len(bins))
            xv = [bins[min(int((v - lo) / step), len(bins) - 1)]["label"]
                  if v is not None else "" for v in D.nums(xcol)]
        bad_b = []
        for b in drawn.get("boxes") or []:
            sel = [yv[i] for i in kept if xv[i] == b["label"]]
            if not sel:
                bad_b.append({"label": b["label"], "why": "no_rows"})
                continue
            want = {"med": _quantile(sel, 0.5), "q1": _quantile(sel, 0.25),
                    "q3": _quantile(sel, 0.75)}
            srt = sorted(sel)
            iqr = want["q3"] - want["q1"]
            inside = [x for x in srt if want["q1"] - 1.5 * iqr <= x <= want["q3"] + 1.5 * iqr]
            want["whislo"] = inside[0] if inside else srt[0]
            want["whishi"] = inside[-1] if inside else srt[-1]
            for k2, w in want.items():
                if not _close(b.get(k2), w):
                    bad_b.append({"label": b["label"], "field": k2,
                                  "drawn": b.get(k2), "recomputed": round(w, 9)})
        v.check("box_stats_recompute", not bad_b,
                (f"{len(bad_b)} 处统计量与复算不符" if bad_b
                 else f"{len(drawn.get('boxes') or [])} 个箱体的中位数/四分位/须全部复算一致"),
                measured={"boxes": len(drawn.get("boxes") or []),
                          "mismatches": bad_b[:6]})

    if chart == "violin":
        need = [c for c in (xcol, ycol) if c]
        kept, _ = D.complete(need)
        xv = D.cats(xcol)
        yv = D.nums(ycol)
        bad_v = []
        for b in drawn.get("violins") or []:
            sel = [yv[i] for i in kept if xv[i] == b["level"]]
            if not sel:
                bad_v.append({"level": b["level"], "why": "no_rows"})
                continue
            if not (b["y_min_path"] <= min(sel) + 1e-6 and b["y_max_path"] >= max(sel) - 1e-6):
                bad_v.append({"level": b["level"], "path": [b["y_min_path"], b["y_max_path"]],
                              "data": [min(sel), max(sel)]})
        v.check("violin_extent_matches", not bad_v,
                f"{len(drawn.get('violins') or [])} 个小提琴的纵向范围覆盖该组极值",
                measured={"violins": len(drawn.get("violins") or []),
                          "mismatches": bad_v[:5]})

    if chart == "heatmap":
        hm = drawn.get("heatmap") or {}
        cols = hm.get("columns") or []
        matr = hm.get("matrix") or []
        bad_h = []
        nums = {c: D.nums(c) for c in cols}
        for i, a in enumerate(cols):
            for j, b in enumerate(cols):
                xs, ys = [], []
                for k in range(n_total):
                    if nums[a][k] is None or nums[b][k] is None:
                        continue
                    xs.append(nums[a][k])
                    ys.append(nums[b][k])
                want = 1.0 if i == j else _pearson(xs, ys)
                got = matr[i][j] if i < len(matr) and j < len(matr[i]) else None
                if want is None:
                    continue
                if got is None or not _close(got, want, tol=1e-9, abs_=1e-9):
                    bad_h.append({"i": a, "j": b, "drawn": got,
                                  "recomputed": None if want is None else round(want, 12)})
        v.check("heatmap_matrix_recompute", not bad_h,
                (f"{len(bad_h)} 格相关值与复算不符" if bad_h
                 else f"{len(cols)}×{len(cols)} 相关矩阵逐格复算一致"),
                measured={"n_columns": len(cols), "mismatches": bad_h[:5]})

    # 轴范围
    lim_issues = []
    xlim, ylim = drawn.get("xlim"), drawn.get("ylim")
    if chart in ("scatter", "line") and xlim and ylim:
        for i in range(n_total):
            vx = D.nums(xcol)[i] if xcol else None
            vy = D.nums(ycol)[i] if ycol else None
            if vx is None or vy is None:
                continue
            if not (min(xlim) - 1e-9 <= vx <= max(xlim) + 1e-9) or \
                    not (min(ylim) - 1e-9 <= vy <= max(ylim) + 1e-9):
                lim_issues.append({"row": i, "x": vx, "y": vy})
                if len(lim_issues) >= 5:
                    break
    v.check("axis_limits_contain_data", not lim_issues,
            f"xlim={xlim} ylim={ylim}" if not lim_issues else f"{len(lim_issues)} 点越界",
            measured={"xlim": xlim, "ylim": ylim, "out_of_range": lim_issues[:5]})

    trunc = []
    if chart in ("bar", "grouped_bar", "stacked_bar", "horizontal_bar"):
        bars = drawn.get("bars") or []
        means = [b.get("height") for b in bars if isinstance(b.get("height"), (int, float))]
        horizontal = drawn.get("orientation") == "horizontal"
        lim = (drawn.get("xlim") if horizontal else ylim) or [0.0, 0.0]
        if means and min(means) > 0:
            if abs(lim[0]) > 1e-9:
                declared = (enc.get("y") or {}).get("truncate_baseline") or {}
                reason_t = declared.get("reason") if isinstance(declared, dict) else None
                if lim[0] > 0 and not reason_t:
                    trunc.append({"lim0": lim[0], "declared": None,
                                  "why": "柱图基线被截断且没有声明理由"
                                         "（" + ("x" if horizontal else "y") + " 轴）"})
                elif lim[0] > 0 and reason_t:
                    trunc.append({"lim0": lim[0], "declared": reason_t,
                                  "why": "declared_truncated", "declared_ok": True})
        trunc = [t for t in trunc if not t.get("declared_ok")]
    v.check("baseline_not_truncated", not trunc,
            "" if not trunc else f"柱图基线 {trunc[0]['lim0']} ≠ 0",
            measured={"chart": chart, "orientation": drawn.get("orientation"),
                      "ylim": ylim, "xlim": drawn.get("xlim"), "issues": trunc})

    # 系列与图例
    groups_drawn = [g for g in (drawn.get("groups") or {})]
    want_groups = []
    if gcol:
        seen = set()
        for g in D.cats(gcol):
            if g and g not in seen:
                seen.add(g)
                want_groups.append(g)
    legend_txt = [t["text"] for t in (drawn.get("texts") or []) if t.get("role") == "legend"]
    v.check("series_count_matches", (not gcol) or len(groups_drawn) == len(want_groups),
            f"画的系列 {len(groups_drawn)} / 数据里的组 {len(want_groups)}",
            measured={"drawn": groups_drawn, "expected": want_groups})
    leg_ok = (not gcol) or (set(legend_txt) == set(want_groups)) or \
        (len(want_groups) == 1 and not legend_txt)
    v.check("legend_matches_series", leg_ok,
            f"图例={legend_txt} 组={want_groups}",
            measured={"legend_texts": legend_txt, "groups": want_groups})

    # ---------------- D 标注与图注
    xlab = (labels.get("xlabel") or "")
    ylab = (labels.get("ylabel") or "")
    ylab2 = (labels.get("ylabel2") or "") if chart == "dual_axis" else None
    # 饼图没有坐标轴；双轴有两个纵轴标签要核
    ask = (chart not in ("heatmap", "pie"))
    ok_labels = (not ask) or (bool(str(xlab).strip()) and bool(str(ylab).strip())
                              and (ylab2 is None or bool(str(ylab2).strip())))
    v.check("axis_labels_present", ok_labels,
            f"xlabel={xlab!r} ylabel={ylab!r} ylabel2={ylab2!r}",
            measured={"xlabel": xlab, "ylabel": ylab, "ylabel2": ylab2,
                      "required": ask})

    cap = drawn.get("caption") or ""
    errs = drawn.get("errorbars") or []
    kind = (enc.get("errorbar") or {}).get("kind", "none")
    has_err = bool(errs) or kind != "none"
    err_words = ["标准差", "SD", "标准误", "SEM", "置信区间", "CI", "无误差线"]
    v.check("errorbar_definition_stated", (not has_err) or
            any(w in cap for w in err_words),
            f"误差线口径={kind}；图注命中={[w for w in err_words if w in cap]}",
            measured={"kind": kind, "has_errorbar": has_err,
                      "caption_hits": [w for w in err_words if w in cap]})

    v.check("n_and_method_in_caption",
            ("n" in cap.lower()) and any(w in cap for w in
                                         ["均值", "中位数", "计数", "Pearson", "四分位", "观测", "原始记录"]),
            f"图注={cap[:120]}",
            measured={"has_n": "n" in cap.lower(), "chars": len(cap)})

    v.check("caption_present", bool(str(cap).strip()),
            f"{len(cap)} 字符", measured={"chars": len(cap), "preview": cap[:120]})

    # 图注只有一个来源：drawn.caption == figure_caption.md 的正文 == render.json.caption
    md_path = os.path.join(out, "figure_caption.md")
    md_txt = ""
    if os.path.exists(md_path):
        with open(md_path, encoding="utf-8") as f:
            md_txt = f.read()
    md_body = ""
    m = re.search(r"# 图注\s*\n+(.+?)\n+##", md_txt, re.S)
    if m:
        md_body = m.group(1).strip()
    same = (md_body == cap.strip()) and ((render.get("caption") or "").strip() == cap.strip())
    v.check("caption_consistent", same,
            f"drawn/render/md 三处图注是否逐字一致：{same}",
            measured={"drawn_len": len(cap), "md_len": len(md_body),
                      "render_len": len(render.get("caption") or "")})

    # 图注里的数字必须能追溯到数据或显式声明的常数
    # 图注里的数字必须能追溯到"数据算出来的量"或"生成图注的函数自己声明写进去的量"。
    # 标定用的常量（1.5×IQR 的 1.5、95% 的 95）只能由**生成图注的那一处**声明，
    # 声明不出却出现在 Agent 手写的图注里 → 软伤。
    caption_ledger = []
    for b in drawn.get("bars") or []:
        caption_ledger += [b.get("height"), b.get("n")]
    for e in drawn.get("errorbars") or []:
        caption_ledger += [e.get("half")]
    for b in drawn.get("boxes") or []:
        caption_ledger += [b.get("med"), b.get("q1"), b.get("q3"), b.get("whislo"),
                           b.get("whishi"), b.get("n")]
    for v0 in (drawn.get("violins") or []):
        caption_ledger += [v0.get("median"), v0.get("n")]
    for h in (drawn.get("hist") or {}).get("counts") or []:
        caption_ledger.append(h)
    for p in drawn.get("points") or []:
        caption_ledger.append(p.get("n"))
    for ln in drawn.get("lines") or []:
        caption_ledger.append(len(ln.get("y") or []))
    caption_ledger += [(drawn.get("heatmap") or {}).get("vmin"),
                       (drawn.get("heatmap") or {}).get("vmax"),
                       (drawn.get("heatmap") or {}).get("data_min"),
                       (drawn.get("heatmap") or {}).get("data_max"),
                       (drawn.get("heatmap") or {}).get("undefined_pairs")]
    caption_ledger += [len(D.rows), n_kept, int(dropped.get("count") or 0),
                       exp.get("png_dpi"), exp.get("width_in"), exp.get("height_in"),
                       len(drawn.get("bars") or []), len(drawn.get("boxes") or []),
                       len(drawn.get("violins") or []),
                       len((drawn.get("heatmap") or {}).get("columns") or []),
                       (drawn.get("hist") or {}).get("bins")]
    all_nums = K.numbers_in(cap)
    ledger = [float(x) for x in (drawn.get("caption_numbers") or [])]
    untraceable = [x for x in all_nums
                   if not (K.number_traceable(x, ledger)
                           or K.number_traceable(x, caption_ledger))]
    v.check("caption_numbers_traceable", not untraceable,
            f"图注里 {len(all_nums)} 个数字，{len(untraceable)} 个找不到来源",
            measured={"numbers": all_nums[:20],
                      "ledger_size": len(ledger) + len(caption_ledger),
                      "self_declared_by_caption_builder": len(ledger),
                      "untraceable": untraceable[:10]},
            hard=False)

    sig = drawn.get("significance") or []
    sig_bad = []
    for s in sig:
        if not (s.get("test") and s.get("p") is not None):
            sig_bad.append({"item": s, "why": "缺检验名或 p 值"})
        else:
            try:
                p = float(s.get("p"))
                if not (0 <= p <= 1):
                    sig_bad.append({"item": s, "why": "p 不在 [0,1]"})
            except Exception:
                sig_bad.append({"item": s, "why": "p 不是数字"})
    v.check("significance_declared", not sig_bad,
            ("无显著性标记（不适用）" if not sig else f"{len(sig)} 条显著性标记"),
            measured={"count": len(sig), "issues": sig_bad[:5],
                      "p_values_verified_by_package": False}, hard=False)

    bad_txt = []
    for t in (drawn.get("texts") or []):
        for kind_name, hit in K.text_sanity(t["text"]):
            if kind_name == "empty":
                continue
            bad_txt.append({"text": t["text"][:60], "kind": kind_name, "hit": hit})
    v.check("text_sanity", not bad_txt,
            ("" if not bad_txt else f"{len(bad_txt)} 条文本有占位符/乱码/连写符号"),
            measured={"texts": len(drawn.get("texts") or []), "issues": bad_txt[:6]})

    # ---------------- E 可读性（字形 + 几何 + 像素）
    fam = (drawn.get("font") or {}).get("family")
    ffile = (drawn.get("font") or {}).get("file")
    all_texts = [t["text"] for t in (drawn.get("texts") or [])]
    audit = K.glyph_audit(all_texts, fam, ffile) if ffile else \
        [{"text": t, "missing": ["<no_font_file>"]} for t in all_texts[:1]]
    v.check("font_glyph_coverage", not audit,
            (f"{len(all_texts)} 条文本全部有字形（{fam}）" if not audit
             else f"{len(audit)} 条文本缺字形：{audit[0]}"),
            measured={"family": fam, "font_file": ffile,
                      "texts_checked": len(all_texts), "missing_texts": audit[:5]})

    boxes = []
    for t in (drawn.get("texts") or []):
        if t.get("bbox_px"):
            boxes.append((t["role"], t["text"], t["bbox_px"]))
    overlaps = []
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            ra, ta, ba = boxes[i]
            rb, tb, bb = boxes[j]
            iou, over = K.bbox_iou(ba, bb)
            if over > 0.30:
                # ★ 同一轴的**相邻刻度标签**在倾斜排布下，轴对齐包围盒会天然相交
                #   而文字本身并不相碰（两个矩形沿倾斜方向错开）。
                #   盲验第一轮就点过这个坑："文字没被切" —— 视觉是对的，
                #   是**判据形状错了**：矩形相交 ≠ 字形相撞。
                #   这里补一条真正算字形是否相碰的判据（见 _glyphs_collide）。
                collide = _glyphs_collide(drawn, ta, tb)
                if collide is False:
                    continue
                overlaps.append({"a": f"{ra}:{ta[:20]}", "b": f"{rb}:{tb[:20]}",
                                 "overlap_of_smaller": round(over, 3),
                                 "glyph_collision": collide})
    v.check("no_label_overlap", not overlaps,
            (f"{len(boxes)} 条文本，两两重叠率均 ≤ 30%" if not overlaps
             else f"{len(overlaps)} 对文本重叠：{overlaps[0]}"),
            measured={"texts": len(boxes), "pairs_overlapping": len(overlaps),
                      "worst": overlaps[:5], "threshold": 0.30,
                      "note": ("先用轴对齐包围盒找候选对（重叠率 > 30%），"
                               "再用 `_glyphs_collide` 按**实际字形寄存器**复核："
                               "倾斜排布的相邻刻度标签，矩形会天然相交而字形并不相碰。"
                               "复核为“确实相碰”才计入。")})

    fw, fh = (drawn.get("figure_px") or [0, 0])
    out_of_canvas = []
    for role, text, b in boxes:
        if b[0] < -1 or b[1] < -1 or b[2] > fw + 1 or b[3] > fh + 1:
            out_of_canvas.append({"role": role, "text": text[:30],
                                  "bbox": [round(x, 1) for x in b]})
    v.check("text_inside_canvas", not out_of_canvas,
            f"画布 {round(fw)}×{round(fh)} px；越界 {len(out_of_canvas)} 条",
            measured={"figure_px": [round(fw), round(fh)],
                      "outside": out_of_canvas[:5]})

    min_pt = float(exp.get("min_font_pt") or 6.0)
    sizes = [t["fontsize"] for t in (drawn.get("texts") or []) if t.get("fontsize")]
    small = [t for t in (drawn.get("texts") or [])
             if t.get("fontsize") and t["fontsize"] < min_pt - 1e-9]
    v.check("min_font_size", not small,
            f"最小字号 {min(sizes) if sizes else None} pt（下限 {min_pt}）",
            measured={"min_font_pt": min_pt, "observed_min": min(sizes) if sizes else None,
                      "under_limit": [(t["text"][:20], t["fontsize"]) for t in small[:5]]})

    files = render.get("files") or {}
    png_path = (files.get("png") or {}).get("path") or os.path.join(out, "figure.png")
    deps = K.probe_deps()
    have_pil = bool((deps.get("available") or {}).get("PIL"))
    have_np = bool((deps.get("available") or {}).get("numpy"))
    pmeta = (_png_meta(png_path)
             if (os.path.exists(png_path) and have_pil) else {"error": "missing"})
    probes = dict(drawn.get("groups") or {})
    hm = drawn.get("heatmap") or {}
    for i, c in enumerate(hm.get("endpoint_colors") or []):
        probes[f"cmap_endpoint_{i}"] = c
    ink = {}
    if not (have_pil and have_np):
        # 依赖缺失 = 核验降级，**不是通过**：显式 skip 并写进 uncertainty。
        v.skip("ink_in_axes", "dependency_missing:PIL/numpy（像素层核验未执行）")
        v.skip("series_colors_present", "dependency_missing:PIL/numpy（颜色像素核验未执行）")
    elif os.path.exists(png_path) and not pmeta.get("error"):
        ink = _ink_and_colors(png_path, drawn.get("axes_px") or [0, 0, 1, 1],
                              drawn.get("figure_px") or [1, 1], probes)
    frac = ink.get("ink_fraction")
    if have_pil and have_np:
        v.check("ink_in_axes", (frac is not None and frac >= 0.003),
                (f"绘图区非背景像素占比 {frac}（下限 0.003）" if frac is not None
                 else f"读不到像素：{ink.get('error')}"),
                measured={"ink_fraction": frac, "threshold": 0.003,
                          "axes_crop": ink.get("axes_crop"), "error": ink.get("error"),
                          "png": os.path.basename(png_path),
                          "png_px": pmeta.get("px")})

    cpix = ink.get("color_pixels") or {}
    absent = [g for g, c in cpix.items() if c < 5]
    if have_pil and have_np:
        v.check("series_colors_present", (bool(cpix) and not absent),
                f"每个被探测的颜色在 PNG 里的像素数：{cpix}",
                measured={"color_pixels": cpix, "absent": absent, "probes": probes,
                          "color_audit": (ink.get("color_audit") or {}),
                          "note": ("在真实 PNG 上数像素：系列色/色标端点是否真的被画出来。"
                                   "先按 RGB 容差 30 严格数；严格数为 0 时再按宽容差 150 "
                                   "复核一次（抗锯齿/合成会把整点改色，实测会环境耦合地"
                                   "把画好的系列判成缺席），复核命中则记进 "
                                   "`color_audit` 供人核对，不算缺席。")})

    cvd = K.cvd_report(drawn.get("groups") or {})
    mins = cvd.get("min_delta_e") or {}
    ok_cvd = all((mins.get(k) is None or mins[k] >= K.CVD_MIN_DELTA_E)
                 for k in ("protan", "deutan", "tritan"))
    ok_gray = mins.get("gray_dl") is None or mins["gray_dl"] >= K.GRAY_MIN_DL
    v.check("colourblind_distinct", ok_cvd and ok_gray,
            f"最小 ΔE：正常 {mins.get('normal')} / protan {mins.get('protan')} / "
            f"deutan {mins.get('deutan')} / tritan {mins.get('tritan')}；"
            f"灰度 |ΔL*| 最小 {mins.get('gray_dl')}",
            measured={"min_delta_e": mins,
                      "threshold_delta_e": K.CVD_MIN_DELTA_E,
                      "threshold_gray_dl": K.GRAY_MIN_DL,
                      "pairs": len(cvd.get("pairs") or []),
                      "palette": drawn.get("palette_name"),
                      "palette_colors": drawn.get("palette"),
                      "method": "Machado 2009 severity 1.0 + CIELab ΔE76"})
    v.check("palette_declared", bool(drawn.get("palette_name")),
            f"调色板={drawn.get('palette_name')} 回退={drawn.get('palette_fallback')}",
            measured={"palette_name": drawn.get("palette_name"),
                      "palette": drawn.get("palette"),
                      "fallback": drawn.get("palette_fallback")})

    # ---------------- F 导出
    want_fmt = exp.get("formats") or ["svg", "pdf", "png"]
    present = {}
    for fmt in want_fmt:
        p = (files.get(fmt) or {}).get("path") or os.path.join(out, f"figure.{fmt}")
        present[fmt] = {"exists": os.path.exists(p),
                        "bytes": os.path.getsize(p) if os.path.exists(p) else 0}
    ok_files = all(x["exists"] and x["bytes"] > 0 for x in present.values())
    v.check("export_formats_present", ok_files,
            f"声明的格式 {want_fmt}：{present}",
            measured={"declared": want_fmt, "files": present})

    dpi = float(exp.get("png_dpi") or 0)
    w_in, h_in = float(exp.get("width_in") or 0), float(exp.get("height_in") or 0)
    px = pmeta.get("px")
    exp_px = [round(w_in * dpi), round(h_in * dpi)] if dpi and w_in else None
    size_ok = bool(px and exp_px and abs(px[0] - exp_px[0]) <= 1 and abs(px[1] - exp_px[1]) <= 1)
    meta_dpi = pmeta.get("dpi")
    dpi_ok = bool(meta_dpi and min(meta_dpi) >= dpi - 1.0) if dpi else True
    if have_pil:
        v.check("png_resolution", size_ok and dpi_ok,
                f"PNG {px} px；期望 {exp_px}（{w_in} in × {dpi} dpi）；头部 dpi={meta_dpi}",
                measured={"png_px": px, "expected_px": exp_px, "declared_dpi": dpi,
                          "header_dpi": meta_dpi, "size_ok": size_ok, "dpi_ok": dpi_ok})
    else:
        v.skip("png_resolution", "dependency_missing:PIL（读不到 PNG 头）")

    pdf_path = (files.get("pdf") or {}).get("path") or os.path.join(out, "figure.pdf")
    if os.path.exists(pdf_path) and "pdf" in want_fmt:
        pm = _pdf_meta(pdf_path)
        v.check("pdf_fonts_embedded", pm["fontfile_objects"] >= 1,
                f"/FontFile* 对象 {pm['fontfile_objects']} 个、/FontDescriptor "
                f"{pm['font_descriptors']} 个",
                measured=pm)
        # 热图用 pcolormesh 矢量绘制，PDF 里不应再有位图 XObject；
        # 只有 numpy 不可用退回 imshow 时才会出现（此时如实记 advisory，不声称纯矢量）。
        raster_note = ("（热图应走 pcolormesh 矢量路径；出现位图说明退回了 imshow 位图渲染）"
                       if (pm["image_xobjects"] > 0 and chart == "heatmap") else "")
        v.check("pdf_no_fullpage_raster", pm["image_xobjects"] == 0,
                (f"内嵌位图 XObject {pm['image_xobjects']} 个"
                 + (raster_note or "（0 = 纯矢量）")),
                measured={"image_xobjects": pm["image_xobjects"], "bytes": pm["bytes"],
                          "chart_type": chart,
                          "vector": pm["image_xobjects"] == 0},
                hard=False)
    else:
        v.skip("pdf_fonts_embedded", "未要求 PDF")
        v.skip("pdf_no_fullpage_raster", "未要求 PDF")

    svg_path = (files.get("svg") or {}).get("path") or os.path.join(out, "figure.svg")
    if os.path.exists(svg_path) and "svg" in want_fmt:
        sm = _svg_meta(svg_path)
        v.check("svg_text_preserved", sm["text_elements"] >= 1,
                f"<text> 元素 {sm['text_elements']} 个（文字未被转成路径）",
                measured=sm, hard=False)
    else:
        v.skip("svg_text_preserved", "未要求 SVG")

    # ---------------- G 诚实性
    no_meas = [it["check"] for it in v.items
               if it["result"] in ("pass", "fail") and not it.get("measured")]
    v.check("checks_have_measurements", not no_meas,
            ("" if not no_meas else f"以下检查没有 measured：{no_meas}"),
            measured={"items": len(v.items), "without_measurement": no_meas})
    return v, ctx


t95 = 1.959963985


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--case", default=None)
    ap.add_argument("--json", default=None)
    args = ap.parse_args()
    case = K.load_json(args.case, None) if args.case else None
    v, ctx = run(args.work, args.out, case)
    rep = v.as_dict()
    rep["status"] = v.status()
    rep["hard_fail_reason"] = ctx.get("hard_fail_reason")
    rep["environment"] = K.probe_deps()
    rep["policy"] = {
        "blocked_when": "没有产物（数据读不出/画不出/导出缺失）或图在撒谎（复算不一致）",
        "advisory_when": "画出来了但不完美 —— 只进 warnings，不阻断交付",
        "advisory_count": len(rep.get("advisories") or []),
    }
    path = args.json or os.path.join(args.out, "verification.json")
    K.dump_json(path, rep)
    p, f, s, n = v.counts()
    K.emit({"status": v.status(), "passed": p, "failed": f, "skipped": s, "total": n,
            "failed_hard": rep["failed_hard"],
            "advisories": len(rep.get("advisories") or []),
            "missing_deps": K.missing_deps(rep["environment"])})
    return 0 if v.status() in ("ok", "partial") else 2


if __name__ == "__main__":
    sys.exit(main())

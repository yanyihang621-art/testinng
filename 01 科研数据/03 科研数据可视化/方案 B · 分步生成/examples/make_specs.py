#!/usr/bin/env python3
"""examples/make_specs.py —— 生成"改图型/改口径"的示例 spec（本地演练用）。

用法：python examples/make_specs.py --plan <work>/plan.json --out <dir>
产出 <dir>/<name>.json，可直接复制成 work/spec.json 用来看各种图型的行为。

命名约定：`ok_*` 是应当通过核验的配置，`neg_*` 是**故意做错**、核验必须抓到的配置。
这些都是示例配置，不是任何固定案例的答案。
"""

from __future__ import annotations

import argparse
import json
import os


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    plan = json.load(open(args.plan, encoding="utf-8"))
    base = plan["proposed_spec"]
    os.makedirs(args.out, exist_ok=True)

    units = dict((plan.get("units") or {}).get("per_column") or {})
    nums = [c["name"] for c in plan["data"]["columns"]
            if c["dtype"] == "numeric" and c["role"] != "identifier"]
    nums_v = [c["name"] for c in plan["data"]["columns"]
              if c["dtype"] == "numeric" and c["role"] != "identifier"
              and c["n_unique"] > 1]
    cats = [c["name"] for c in plan["data"]["columns"]
            if c["role"] in ("categorical", "ordinal")]

    def lab(col):
        u = units.get(col)
        return f"{col} ({u})" if u and u not in str(col) else col

    def set_labels(spec, xcol, ycol, ytext=None):
        spec["labels"]["xlabel"] = lab(xcol) if xcol else None
        spec["labels"]["ylabel"] = ytext or (lab(ycol) if ycol else None)
        spec["labels"]["unit_x"] = units.get(xcol) if xcol else None
        spec["labels"]["unit_y"] = units.get(ycol) if ycol else None
        spec["labels"]["caption"] = None

    variants = {}
    xcat = cats[0] if cats else None
    ynum = nums[-1] if nums else None

    for chart in ("bar", "box", "violin", "hist", "scatter", "heatmap"):
        spec = json.loads(json.dumps(base))
        spec["chart"]["type"] = chart
        spec["chart"]["reason"] = f"示例：显式指定 {chart} 以演示这条链的行为"
        if chart != plan["chart_proposal"]["chart"]:
            spec["chart"]["override_reason"] = (
                f"示例演示：换一种图型看核验行为（规则原提议 "
                f"{plan['chart_proposal']['chart']}）")
        enc = spec["encoding"]
        if chart in ("bar", "box", "violin"):
            enc["x"] = {"column": xcat, "level_order": None, "bin": None}
            enc["y"] = {"column": ynum, "aggregate": "mean"}
            enc["errorbar"] = {"kind": "sd" if chart == "bar" else "none"}
            set_labels(spec, xcat, ynum,
                       ytext=(f"Mean {lab(ynum)}" if chart == "bar" else lab(ynum)))
        elif chart == "hist":
            enc["x"] = {"column": ynum, "level_order": None,
                        "bin": {"method": "auto", "bins": 12}}
            enc["y"] = None
            enc["errorbar"] = {"kind": "none"}
            set_labels(spec, ynum, None, ytext="Count")
        elif chart == "scatter":
            enc["x"] = {"column": nums[0] if nums else None, "level_order": None, "bin": None}
            enc["y"] = {"column": ynum, "aggregate": "raw"}
            enc["errorbar"] = {"kind": "none"}
            set_labels(spec, nums[0] if nums else None, ynum)
        elif chart == "heatmap":
            enc["columns"] = nums_v
            enc["method"] = "pearson"
            enc["x"] = None
            enc["y"] = None
            enc["errorbar"] = {"kind": "none"}
            set_labels(spec, None, None, ytext=None)
        variants["ok_" + chart] = spec

    # 截断基线且不写理由 → 核验必须抓到
    bad = json.loads(json.dumps(variants.get("ok_bar") or base))
    bad["encoding"]["y"]["truncate_baseline"] = {"from": 20, "reason": ""}
    variants["neg_truncated_baseline"] = bad

    # 截断基线但写明理由 → 核验放行（证明不是"只要截断就死"）
    ok = json.loads(json.dumps(variants.get("ok_bar") or base))
    ok["encoding"]["y"]["truncate_baseline"] = {
        "from": 20, "reason": "示例：只关心 20 以上的组间差异，已在此声明"}
    variants["ok_declared_truncation"] = ok

    # 饼图：不在支持集合内，渲染器应当明确拒绝
    pie = json.loads(json.dumps(base))
    pie["chart"]["type"] = "pie"
    variants["neg_pie"] = pie

    # 无序分类 x 画折线 → 核验必须抓到
    if xcat:
        line = json.loads(json.dumps(base))
        line["chart"]["type"] = "line"
        line["chart"]["override_reason"] = "示例：故意用无序分类 x 画折线"
        line["encoding"]["x"] = {"column": xcat, "level_order": None, "bin": None}
        line["encoding"]["y"] = {"column": ynum, "aggregate": "raw"}
        line["encoding"]["errorbar"] = {"kind": "none"}
        set_labels(line, xcat, ynum)
        variants["neg_line_on_unordered_x"] = line

    # 凭空写一个来源没声明的单位 → 核验必须抓到
    if ynum:
        u = json.loads(json.dumps(variants.get("ok_bar") or base))
        u["labels"]["unit_y"] = "kN/m^2"
        u["labels"]["ylabel"] = f"Mean {ynum} (kN/m^2)"
        u["labels"]["caption"] = None
        variants["neg_bogus_unit"] = u

    # 图注里写一个数据里没有的数字 → 核验必须抓到
    c = json.loads(json.dumps(variants.get("ok_bar") or base))
    c["labels"]["caption"] = "柱高为均值，n = 987654，误差线为标准差（SD）。"
    variants["neg_fabricated_n"] = c

    for name, spec in variants.items():
        with open(os.path.join(args.out, f"{name}.json"), "w",
                  encoding="utf-8", newline="\n") as f:
            json.dump(spec, f, ensure_ascii=False, indent=2)
            f.write("\n")
    print(json.dumps({"written": sorted(variants)}, ensure_ascii=False))


if __name__ == "__main__":
    main()

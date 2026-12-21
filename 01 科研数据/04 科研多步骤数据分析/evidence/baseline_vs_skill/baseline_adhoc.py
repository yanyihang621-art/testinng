#!/usr/bin/env python3
"""baseline_adhoc -- 对照实验的"基础 Agent 条件"。

这份脚本刻意写成"一个 Agent 拿到一句需求后一次性写出的分析脚本"的典型形态：
单文件、直接读 CSV、缺失值直接丢行、均值填补、只算目标列的分组均值，
报告里的数字是 f-string 直接拼进去的，没有规则表、没有行数账本、没有证据清单、
没有可回算的数字登记。它**不是**为了贬低谁，而是给对照实验一个可复现的基线：

    python baseline_adhoc.py --input <dir> --output <dir>

对照实验（run_experiment.py）会把它和加载了 Skill 的管线放在**同一份输入、
同一台机器、同样只读输入权限**下各跑一遍，统计可度量的差异。
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import time


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args()

    os.makedirs(args.output, exist_ok=True)
    # 1) 找到第一个 CSV（不读 case.json 的数据集登记）
    csv_path = None
    for root, _dirs, files in os.walk(args.input):
        for fn in sorted(files):
            if fn.lower().endswith(".csv"):
                csv_path = os.path.join(root, fn)
                break
        if csv_path:
            break
    if csv_path is None:
        print("没有找到 CSV")
        return 1

    # 2) 读入（只用 utf-8，编码不对就崩）
    with open(csv_path, "r", encoding="utf-8", newline="") as fh:
        rd = csv.DictReader(fh)
        header = list(rd.fieldnames or [])
        rows = list(rd)

    # 3) "清洗"：任何字段缺失就整行丢掉（不记录丢了多少、为什么）
    def ok(v):
        return v is not None and str(v).strip() != ""

    clean = [r for r in rows if all(ok(r.get(h)) for h in header)]
    dropped = len(rows) - len(clean)

    # 4) 类型推断：能转 float 就当数值
    numeric = []
    for h in header:
        vals = []
        good = True
        for r in clean:
            try:
                vals.append(float(r[h]))
            except (TypeError, ValueError):
                good = False
                break
        if good and vals:
            numeric.append(h)
            for r in clean:
                r[h] = float(r[h])

    # 5) 分组列：第一个非数值列
    group = next((h for h in header if h not in numeric), None)
    target = numeric[-1] if numeric else None

    # 6) 分组均值
    group_means = {}
    if group and target:
        acc = {}
        for r in clean:
            acc.setdefault(r[group], []).append(r[target])
        group_means = {k: sum(v) / len(v) for k, v in sorted(acc.items())}

    # 7) 清洗表 + 报告（数字是硬编码进文本的）
    cleaned_path = os.path.join(args.output, "cleaned.csv")
    with open(cleaned_path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=header, lineterminator="\n")
        w.writeheader()
        w.writerows(clean)

    lines = ["# 分析报告", "",
             f"数据文件：{os.path.basename(csv_path)}",
             f"清洗后记录数：{len(clean)}",
             f"目标变量：{target}", f"分组变量：{group}", "",
             "## 分组均值", ""]
    for k, v in group_means.items():
        lines.append(f"- {k}: {v:.2f}")
    if target and clean:
        vals = [float(r[target]) for r in clean]
        mean = sum(vals) / len(vals)
        lines += ["", f"总体均值：{mean:.2f}",
                  f"最大值：{max(vals):.2f}", f"最小值：{min(vals):.2f}"]
    lines += ["", "## 结论", "",
              "各组均值如上表所示，最大组与最小组之间存在差异。"]

    # 8) 一张图（此环境没有 matplotlib 就跳过，不记录原因）
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        if group_means:
            fig, ax = plt.subplots()
            ax.bar(list(group_means), list(group_means.values()))
            fig.savefig(os.path.join(args.output, "chart.png"))
            plt.close(fig)
    except Exception:
        pass

    with open(os.path.join(args.output, "report.md"), "w", encoding="utf-8",
              newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")

    print(f"baseline done: {len(rows)} -> {len(clean)} rows, "
          f"未记录丢弃 {dropped} 行; artifacts: cleaned.csv, report.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

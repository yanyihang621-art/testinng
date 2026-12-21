"""生成演示/自检用的数据与案例目录（纯标准库，确定性）。

提交包里**不放任何数据文件**（题面红线：只收文本类文件；平台用固定案例自己跑）。
本脚本按需在本地合成与固定案例**同结构**的数据，用于：

  python examples/make_demo_data.py --out /tmp/mda_demo

生成：
  /tmp/mda_demo/demo/input/    一个最小可跑案例（90 行，含缺失/重复/类型混淆）
  /tmp/mda_demo/iris_like/     150 行 × 5 列的 iris 同结构数据
  /tmp/mda_demo/wine_like/     178 行 × 14 列的 wine 同结构数据（附 SQLite）
  /tmp/mda_demo/concrete_like/ 1030 行 × 10 列的 concrete 同结构数据

⚠️ 这些是**合成数据**，与 UCI 原始数值不同，仅用于演示接口与自检流程；
要复跑真实数据请自行下载 UCI Iris / Wine / Concrete 并替换 CSV（见 README）。
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import random
import sqlite3
from typing import List


def _write_csv(path: str, header: List[str], rows: List[List[str]]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)


def _write_case(dirpath: str, case: dict, task: str) -> None:
    os.makedirs(dirpath, exist_ok=True)
    with open(os.path.join(dirpath, "case.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(case, fh, ensure_ascii=False, indent=1)
    with open(os.path.join(dirpath, "task.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(task)


# --------------------------------------------------------------------------- #
# 最小演示案例：刻意做"脏"——缺失、重复、类型混淆、离群
# --------------------------------------------------------------------------- #
DEMO_HEADER = ["sample_id", "group", "length_mm", "width_mm", "mass_g", "note"]


def make_demo(out_dir: str) -> str:
    rng = random.Random(20241214)
    rows: List[List[str]] = []
    groups = ["A", "B", "C"]
    for i in range(90):
        g = groups[i % 3]
        base = {"A": 10.0, "B": 12.0, "C": 14.5}[g]
        length = base + rng.gauss(0, 1.2)
        width = 5.0 + 0.3 * (length - 10) + rng.gauss(0, 0.5)
        mass = 2.0 * length + rng.gauss(0, 2.0)
        rows.append([str(i + 1), g, f"{length:.3f}", f"{width:.3f}", f"{mass:.3f}", ""])
    # 缺失：3 个长度、2 个质量
    for idx in (7, 23, 61):
        rows[idx][2] = ""
    for idx in (11, 52):
        rows[idx][4] = ""
    # 类型混淆：质量列混进文本
    rows[31][4] = "n.a."
    rows[70][4] = "约 25"
    # 完全重复 2 行
    rows.append(list(rows[0]))
    rows.append(list(rows[1]))
    # 分组标签缺失 1 行
    rows[44][1] = ""
    # 离群 1 个
    rows[58][2] = "48.500"
    base = os.path.join(out_dir, "demo")
    _write_csv(os.path.join(base, "input", "measurements.csv"), DEMO_HEADER, rows)
    case = {
        "case_id": "demo-messy-92",
        "title": "演示用脏数据（90+2 行）",
        "task": ("对 measurements.csv 做清洗与分组比较：比较 A/B/C 三组在 length_mm 上的差异，"
                 "给出描述统计、检验前提、图表与可回算报告。"),
        "datasets": [{
            "name": "measurements",
            "path": "measurements.csv",
            "role": "primary",
            "target": "length_mm",
            "group_by": "group",
        }],
        "constraints": {
            "domain_rules": {"length_mm": {"min": 0}, "mass_g": {"min": 0}},
        },
        "output_contract": {
            "case_id": "案例编号",
            "cleaned_table": "清洗后的表",
            "statistics": "统计结果",
            "figures": "图表",
            "report": "报告",
            "rules": "清洗规则表",
            "evidence": "证据链",
            "anomalies": "异常说明",
            "uncertainty": "不确定性",
            "row_counts": "行数统计",
        },
    }
    _write_case(os.path.join(base, "input"), case,
                "# 演示案例\n\n1. 读入 measurements.csv\n2. 清洗并记录行数变化\n"
                "3. 比较三组 length_mm\n4. 出图与报告\n")
    return base


# --------------------------------------------------------------------------- #
# 与三个固定案例同结构的合成数据
# --------------------------------------------------------------------------- #
def make_iris_like(out_dir: str) -> str:
    rng = random.Random(1)
    specs = [("setosa", 5.0, 3.4, 1.46, 0.24), ("versicolor", 5.9, 2.77, 4.26, 1.33),
             ("virginica", 6.6, 2.97, 5.55, 2.03)]
    rows = []
    for name, sl, sw, pl, pw in specs:
        for _ in range(50):
            rows.append([f"{rng.gauss(sl, 0.35):.1f}", f"{rng.gauss(sw, 0.35):.1f}",
                         f"{rng.gauss(pl, 0.35):.2f}", f"{rng.gauss(pw, 0.20):.2f}",
                         name])
    base = os.path.join(out_dir, "iris_like")
    _write_csv(os.path.join(base, "input", "iris.csv"),
               ["sepal_length", "sepal_width", "petal_length", "petal_width", "species"],
               rows)
    _write_case(os.path.join(base, "input"), {
        "case_id": "iris-like-150",
        "task": "比较三物种 petal_length 差异，输出可复核报告。",
        "datasets": [{"path": "iris.csv", "target": "petal_length", "group_by": "species"}],
        "output_contract": ["case_id", "cleaned_table", "statistics", "figures",
                            "report", "evidence", "anomalies"],
    }, "# iris 同结构案例\n")
    return base


def make_wine_like(out_dir: str) -> str:
    rng = random.Random(2)
    header = ["class", "alcohol", "malic_acid", "ash", "alcalinity_of_ash", "magnesium",
              "total_phenols", "flavanoids", "nonflavanoid_phenols", "proanthocyanins",
              "color_intensity", "hue", "od280_od315_of_diluted_wines", "proline"]
    centers = {
        1: [13.7, 2.0, 2.45, 17.0, 106, 2.8, 2.98, 0.29, 1.9, 5.5, 1.06, 3.9, 1115],
        2: [12.3, 1.9, 2.25, 20.0, 94, 2.25, 2.08, 0.36, 1.6, 3.0, 1.06, 2.8, 520],
        3: [13.2, 3.3, 2.45, 21.5, 99, 1.68, 0.78, 0.45, 1.15, 7.4, 0.68, 1.68, 630],
    }
    rows = []
    for cls, n in ((1, 59), (2, 71), (3, 48)):
        c = centers[cls]
        for _ in range(n):
            vals = [str(cls)]
            for i, v in enumerate(c):
                scale = max(abs(v) * 0.08, 0.05)
                x = v + rng.gauss(0, scale)
                vals.append(str(int(round(x))) if i in (4,) else f"{x:.2f}")
            rows.append(vals)
    base = os.path.join(out_dir, "wine_like")
    _write_csv(os.path.join(base, "input", "wine.csv"), header, rows)
    db = os.path.join(base, "input", "wine.sqlite")
    if os.path.exists(db):
        os.remove(db)
    conn = sqlite3.connect(db)
    conn.execute('CREATE TABLE wine (%s)' % ", ".join('"%s"' % h for h in header))
    conn.executemany("INSERT INTO wine VALUES (%s)" % ",".join("?" * len(header)), rows)
    conn.commit()
    conn.close()
    _write_case(os.path.join(base, "input"), {
        "caseId": "wine-like-178",
        "task": "从 SQLite 读取 wine 表，按 class 比较 alcohol 与 flavanoids。",
        "data": {"wine.sqlite": {"role": "primary", "table": "wine",
                                 "group_by": ["class"]}},
        "output_contract": ["case_id", "cleaned_table", "statistics", "report",
                            "evidence", "row_counts"],
    }, "# wine 同结构案例（SQLite）\n")
    return base


def make_concrete_like(out_dir: str) -> str:
    rng = random.Random(3)
    header = ["sample_id", "cement", "slag", "fly_ash", "water", "superplasticizer",
              "coarse_aggregate", "fine_aggregate", "age", "compressive_strength"]
    rows = []
    ages = [1, 3, 7, 14, 28, 56, 90, 120, 180, 270, 360]
    for i in range(1030):
        cement = rng.uniform(120, 540)
        slag = rng.choice([0.0, 0.0, rng.uniform(20, 190)])
        fly = rng.choice([0.0, 0.0, rng.uniform(10, 160)])
        water = rng.uniform(120, 230)
        sp = rng.choice([0.0, rng.uniform(1, 15)])
        coarse = rng.uniform(800, 1050)
        fine = rng.uniform(590, 860)
        age = rng.choice(ages)
        strength = (0.03 * cement + 0.02 * slag + 0.01 * fly + 3.0 * (age ** 0.25)
                    - 0.05 * water + rng.gauss(0, 6))
        strength = max(1.0, strength)
        rows.append([str(i), f"{cement:.1f}", f"{slag:.1f}", f"{fly:.1f}",
                     f"{water:.1f}", f"{sp:.1f}", f"{coarse:.1f}", f"{fine:.1f}",
                     str(age), f"{strength:.2f}"])
    base = os.path.join(out_dir, "concrete_like")
    _write_csv(os.path.join(base, "input", "concrete.csv"), header, rows)
    _write_case(os.path.join(base, "input"), {
        "case_id": "concrete-like-1030",
        "task": "1030 条配合比记录：清洗、描述统计、相关分析、图表与报告。",
        "datasets": [{"path": "concrete.csv", "target": "compressive_strength"}],
        "constraints": {"domain_rules": {"age": {"min": 0, "exclusive_min": True}}},
    }, "# concrete 同结构案例\n")
    return base


def make_messy_encoding(out_dir: str) -> str:
    """GBK 编码 + 列名带单位 + 值里带单位的案例（编码回退与单位识别用）。"""
    base = os.path.join(out_dir, "gbk_case")
    os.makedirs(os.path.join(base, "input"), exist_ok=True)
    lines = ["样本编号,分组,长度(mm),质量(g)"]
    for i in range(30):
        lines.append(f"{i + 1},{'甲乙丙'[i % 3]},{10 + (i % 5) * 0.5:.1f},{20 + i * 0.3:.1f}")
    with open(os.path.join(base, "input", "gbk.csv"), "wb") as fh:
        fh.write("\n".join(lines).encode("gb18030"))
    _write_case(os.path.join(base, "input"), {
        "case_id": "gbk-30",
        "task": "读取 GBK 编码的测量表并做分组比较。",
        "datasets": [{"path": "gbk.csv", "target": "长度", "group_by": "分组"}],
    }, "# GBK 案例\n")
    return base


def main() -> int:
    ap = argparse.ArgumentParser(description="生成演示与自检数据")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "_generated"))
    args = ap.parse_args()
    made = [make_demo(args.out), make_iris_like(args.out), make_wine_like(args.out),
            make_concrete_like(args.out), make_messy_encoding(args.out)]
    for m in made:
        print(m)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

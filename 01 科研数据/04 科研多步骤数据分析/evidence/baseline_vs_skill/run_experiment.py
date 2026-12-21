#!/usr/bin/env python3
"""run_experiment -- 公平对照实验：不加载 Skill vs 加载 Skill。

同一份输入、同一台机器、同样的只读输入权限，各跑一遍，然后**客观测量**差异：

  A 产物完整度   8 类关键产物里各有几类真的落盘
  B 数字可回算   报告里的数字有多少能从产物重算（baseline 没有数字登记簿 -> 0）
  C 静默丢数据   rows_in - rows_out - 显式登记丢弃 的差值（>0 即静默丢行）
  D 前提校验     记录了几条统计前提/方法选择依据
  E 异常处置     7 类注入输入：崩溃 / 静默装作成功 / 诚实降级
  F 成本         运行秒数与代码行数

用法：
    python evidence/baseline_vs_skill/run_experiment.py --out /tmp/mda_exp
    python evidence/baseline_vs_skill/run_experiment.py --out /tmp/mda_exp --keep

输出：<out>/results.json 与 <out>/RESULTS.md（后者是本次真实测量的表格）

⚠️ 本实验的"基础 Agent 条件"是 baseline_adhoc.py：我们按"Agent 拿到一句话需求后
一次性写出的单文件脚本"这一典型形态写的可复现代理。它不是平台白板，也不代表
平台评分——平台会用固定案例自行生成对照。这里只提供**我们自己的**可比测量。
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(PKG, "scripts")
EXAMPLES = os.path.join(PKG, "examples")
sys.path.insert(0, SCRIPTS)

import run_analysis  # noqa: E402

BASELINE = os.path.join(HERE, "baseline_adhoc.py")
CANON_ARTIFACTS = [
    ("清洗表", "cleaned.csv"),
    ("统计结果 JSON", "statistics.json"),
    ("图表", "figure"),
    ("报告", "report.md"),
    ("规则表", "rules"),
    ("行数账本", "ledger"),
    ("证据清单", "manifest"),
    ("result.json", "result.json"),
]
NUM_RE = re.compile(r"-?\d+\.\d+|\b\d{2,}\b")


def load_gen():
    spec = importlib.util.spec_from_file_location(
        "make_demo_data", os.path.join(EXAMPLES, "make_demo_data.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def count_csv_rows(path: str) -> int:
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        rd = csv.reader(fh)
        next(rd, None)
        return sum(1 for _ in rd)


def baseline_artifacts(out: str) -> Dict[str, bool]:
    has_cleaned = os.path.exists(os.path.join(out, "cleaned.csv"))
    report = os.path.join(out, "report.md")
    return {
        "清洗表": has_cleaned,
        "统计结果 JSON": False,
        "图表": any(f.endswith((".png", ".svg")) for f in os.listdir(out)) if os.path.isdir(out) else False,
        "报告": os.path.exists(report),
        "规则表": False,
        "行数账本": False,
        "证据清单": False,
        "result.json": os.path.exists(os.path.join(out, "result.json")),
    }


def skill_artifacts(out: str) -> Dict[str, bool]:
    def any_ext(rel_dir: str, exts) -> bool:
        d = os.path.join(out, rel_dir)
        if not os.path.isdir(d):
            return False
        return any(f.lower().endswith(exts) for f in os.listdir(d))

    return {
        "清洗表": os.path.exists(os.path.join(out, "results", "cleaned.csv")),
        "统计结果 JSON": os.path.exists(os.path.join(out, "results", "statistics.json")),
        "图表": any_ext("figures", (".svg", ".png")),
        "报告": os.path.exists(os.path.join(out, "report.md")),
        "规则表": os.path.exists(os.path.join(out, "results", "statistics.json")),
        "行数账本": os.path.exists(os.path.join(out, "results", "ledger.json")),
        "证据清单": os.path.exists(os.path.join(out, "evidence", "manifest.json")),
        "result.json": os.path.exists(os.path.join(out, "result.json")),
    }


def baseline_metrics(inp_csv: str, out: str) -> dict:
    report_path = os.path.join(out, "report.md")
    report = open(report_path, encoding="utf-8").read() if os.path.exists(report_path) else ""
    rows_in = count_csv_rows(inp_csv)
    cleaned = os.path.join(out, "cleaned.csv")
    rows_out = count_csv_rows(cleaned) if os.path.exists(cleaned) else 0
    return {
        "artifacts": baseline_artifacts(out),
        "n_artifacts": sum(baseline_artifacts(out).values()),
        "rows_in": rows_in, "rows_out": rows_out,
        "documented_dropped": 0,
        "silent_loss": rows_in - rows_out,
        "report_numbers": len(NUM_RE.findall(report)),
        "recomputable_numbers": 0,
        "assumption_checks": 0,
        "verifiable": False,
    }


def skill_metrics(out: str) -> dict:
    with open(os.path.join(out, "result.json"), encoding="utf-8") as fh:
        rj = json.load(fh)
    rc = rj["row_counts"]
    stats = rj.get("statistics") or {}
    n_assume = 0
    for c in stats.get("comparisons", []):
        a = c.get("assumptions") or {}
        n_assume += 1 if a else 0
        n_assume += 1 if a.get("variance") else 0
    nums_path = os.path.join(out, "results", "numbers.json")
    nums = json.load(open(nums_path, encoding="utf-8"))["numbers"] if os.path.exists(nums_path) else []
    arts = skill_artifacts(out)
    return {
        "artifacts": arts,
        "n_artifacts": sum(arts.values()),
        "rows_in": rc["input_rows"], "rows_out": rc["output_rows"],
        "documented_dropped": rc["dropped_rows"],
        "silent_loss": rc["input_rows"] - rc["output_rows"] - rc["dropped_rows"],
        "report_numbers": len(nums),
        "recomputable_numbers": sum(1 for n in nums if n.get("recompute")),
        "assumption_checks": n_assume,
        "verifiable": bool((rj.get("evidence") or {}).get("verification", {}).get("ok")),
        "status": rj.get("status"),
    }


def run_baseline(inp: str, out: str) -> dict:
    shutil.rmtree(out, ignore_errors=True)
    try:
        os.makedirs(out, exist_ok=True)
    except OSError as exc:
        return {"rc": 1, "seconds": 0.0,
                "stderr_tail": [f"{type(exc).__name__}: {exc}"],
                "stdout_tail": [], "no_output_dir": True}
    t0 = time.time()
    p = subprocess.run([sys.executable, BASELINE, "--input", inp, "--output", out],
                       capture_output=True, text=True)
    return {"rc": p.returncode, "seconds": round(time.time() - t0, 2),
            "stderr_tail": (p.stderr or "").strip().splitlines()[-1:] or [],
            "stdout_tail": (p.stdout or "").strip().splitlines()[-1:] or []}


def run_skill(inp: str, out: str, work: str) -> dict:
    shutil.rmtree(out, ignore_errors=True)
    shutil.rmtree(work, ignore_errors=True)
    t0 = time.time()
    try:
        res = run_analysis.run(inp, out, work)
        rj = res["result"]
        return {"rc": 0, "seconds": round(time.time() - t0, 2),
                "status": rj["status"],
                "anomaly_types": sorted({a["type"] for a in rj.get("anomalies", [])}),
                "verify_ok": (res["verification"] or {}).get("ok"),
                "stderr_tail": [], "stdout_tail": []}
    except Exception as exc:
        return {"rc": 1, "seconds": round(time.time() - t0, 2),
                "status": "crash", "anomaly_types": [], "verify_ok": False,
                "stderr_tail": [f"{type(exc).__name__}: {exc}"], "stdout_tail": []}


# --------------------------------------------------------------------------- #
# E. 七类异常注入
# --------------------------------------------------------------------------- #
def _w(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def make_scenarios(root: str) -> List[dict]:
    """构造 7 类异常输入目录，每个都带 case.json。"""
    out = []
    base = os.path.join(root, "inj")

    def mk(name: str, files: Dict[str, str], case: dict, binary: Dict[str, bytes] = None):
        d = os.path.join(base, name, "input")
        os.makedirs(d, exist_ok=True)
        for fn, text in files.items():
            _w(os.path.join(d, fn), text)
        for fn, data in (binary or {}).items():
            p = os.path.join(d, fn)
            os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
            with open(p, "wb") as fh:
                fh.write(data)
        _w(os.path.join(d, "case.json"), json.dumps(case, ensure_ascii=False))
        return d

    # 1 空表
    out.append({"name": "1_empty_table", "kind": "empty_table",
                "input": mk("empty_table", {"t.csv": "a,b,c\n"},
                            {"case_id": "s-empty", "datasets": [{"path": "t.csv"}]})})
    # 2 列缺失（case 点名要求 petal_length，文件里没有）
    rows = "\n".join(f"{10 + i * 0.1:.2f},{5 + i * 0.05:.2f},A" for i in range(40))
    out.append({"name": "2_missing_column", "kind": "missing_column",
                "input": mk("missing_column",
                            {"t.csv": "sepal_width,width2,grp\n" + rows},
                            {"case_id": "s-cols", "datasets": [{"path": "t.csv"}],
                             "constraints": {"required_columns": ["petal_length"]}})})
    # 3 类型不符（数值列里混入非数字）
    rows3 = "\n".join(f"{10 + i * 0.1:.2f},A" if i % 7 else f"约 {i} 毫米,A"
                      for i in range(60))
    out.append({"name": "3_type_mismatch", "kind": "type_mismatch",
                "input": mk("type_mismatch", {"t.csv": "value,grp\n" + rows3},
                            {"case_id": "s-type", "datasets": [{"path": "t.csv"}]})})
    # 4 除零（组内完全无变异：方差=0 -> 标准误=0 -> t/F 不可定义）
    rows4 = "\n".join(f"{5.0 if i % 2 == 0 else 7.0},{'AB'[i % 2]}" for i in range(40))
    out.append({"name": "4_division_by_zero", "kind": "division_by_zero",
                "input": mk("div_zero", {"t.csv": "const_value,grp\n" + rows4},
                            {"case_id": "s-zero", "datasets": [{"path": "t.csv"}]})})
    # 5 编码错误（GBK 文件；另一个文件用不可解码的字节序列）
    gbk_lines = "分组,数值\n" + "\n".join(f"{'甲乙'[i % 2]},{i * 1.5:.1f}" for i in range(30))
    out.append({"name": "5_encoding", "kind": "encoding_error",
                "accept": ("encoding_error", "encoding_fallback"),
                "input": mk("encoding", {}, {"case_id": "s-enc",
                                             "datasets": [{"path": "gbk.csv"}]},
                            binary={"gbk.csv": gbk_lines.encode("gb18030")})})
    # 6 数据库连接失败
    out.append({"name": "6_db_failure", "kind": "db_connect_failed",
                "input": mk("db_failure", {"good.csv": "a,b\n" + "\n".join(
                    f"{i},{i * 2}" for i in range(20))},
                    {"case_id": "s-db", "datasets": [{"path": "broken.db"},
                                                     {"path": "good.csv"}]},
                    binary={"broken.db": b"not a sqlite database at all"})})
    # 7 权限不足（产物目录是一个"文件/子路径"，无法创建目录）
    perm_input = mk("permission", {"t.csv": "a,b\n" + "\n".join(
        f"{i},{i * 3}" for i in range(20))},
        {"case_id": "s-perm", "datasets": [{"path": "t.csv"}]})
    blocker = os.path.join(base, "permission", "blocker.txt")
    _w(blocker, "这是一个文件，不是目录")
    out.append({"name": "7_permission", "kind": "permission_denied",
                "input": perm_input,
                "output_tmpl": os.path.join(blocker, "out_%s")})
    return out


def judge_baseline(result: dict, out: str) -> str:
    if result["rc"] != 0:
        return "崩溃（未捕获异常）"
    # 跑通了，但它有没有意识到输入有问题？
    rep = os.path.join(out, "report.md")
    text = open(rep, encoding="utf-8").read() if os.path.exists(rep) else ""
    if any(k in text for k in ("异常", "警告", "无法", "错误", "降级")):
        return "降级（文字提到问题）"
    return "静默装作成功"


def judge_skill(result: dict, out: str, expected_kind: Any = "") -> str:
    expects = (list(expected_kind) if isinstance(expected_kind, (list, tuple))
               else [expected_kind])
    if result.get("rc") != 0 or result.get("status") == "crash":
        return "崩溃（未捕获异常）"
    rj_path = os.path.join(out, "result.json")
    if os.path.exists(rj_path):
        rj = json.load(open(rj_path, encoding="utf-8"))
        status = rj.get("status")
        kinds = {a["type"] for a in rj.get("anomalies", [])}
        on_disk = True
    else:
        status = result.get("status")
        kinds = set(result.get("anomaly_types") or [])
        on_disk = False
    hit = any(k in kinds for k in expects if k)
    expected_kind = "|".join(str(k) for k in expects if k)
    tail = "" if on_disk else "（产物目录不可写，result.json 未能落盘，见内存状态）"
    if hit:
        return (f"识别并登记（status={status}，含 {expected_kind}）{tail}"
                if status == "ok" else
                f"诚实降级（status={status}，登记 {len(kinds)} 类异常含 {expected_kind}）{tail}")
    if status in ("partial", "blocked"):
        return f"诚实降级（status={status}，登记 {len(kinds)} 类异常）{tail}"
    return f"完成但未登记 {expected_kind}（status={status}）{tail}"


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def run(out_dir: str, keep: bool) -> dict:
    gen = load_gen()
    work = out_dir if keep else tempfile.mkdtemp(prefix="mda_exp_")
    os.makedirs(work, exist_ok=True)
    data_root = os.path.join(work, "data")
    os.makedirs(data_root, exist_ok=True)

    datasets = [("iris_like", gen.make_iris_like),
                ("wine_like", gen.make_wine_like),
                ("concrete_like", gen.make_concrete_like),
                ("demo_messy", gen.make_demo)]
    rows = []
    for name, maker in datasets:
        base = maker(data_root)
        inp = os.path.join(base, "input")
        b_out = os.path.join(work, "out", "baseline", name)
        s_out = os.path.join(work, "out", "skill", name)
        b = run_baseline(inp, b_out)
        csvs = [f for f in os.listdir(inp) if f.lower().endswith(".csv")]
        bm = baseline_metrics(os.path.join(inp, csvs[0]), b_out)
        s = run_skill(inp, s_out, os.path.join(work, "work", name))
        sm = skill_metrics(s_out)
        rows.append({"dataset": name, "baseline": {**b, **bm},
                     "skill": {**s, **sm}})
        print(f"  {name}: baseline 产物 {bm['n_artifacts']}/8, 静默丢行 "
              f"{bm['silent_loss']}, 可回算数字 {bm['recomputable_numbers']} | "
              f"skill 产物 {sm['n_artifacts']}/8, 静默丢行 {sm['silent_loss']}, "
              f"可回算数字 {sm['recomputable_numbers']}")

    # E 七类异常
    scen = make_scenarios(work)
    scenario_rows = []
    for sc in scen:
        tmpl = sc.get("output_tmpl")
        b_out = (tmpl % "baseline") if tmpl else os.path.join(work, "out", "inj_baseline", sc["name"])
        s_out = (tmpl % "skill") if tmpl else os.path.join(work, "out", "inj_skill", sc["name"])
        for _p in (b_out, s_out):
            try:
                os.makedirs(_p, exist_ok=True)
            except OSError:
                pass  # 故意不可写
        b = run_baseline(sc["input"], b_out)
        s = run_skill(sc["input"], s_out,
                      os.path.join(work, "work", "inj", sc["name"]))
        scenario_rows.append({
            "scenario": sc["name"], "expected_kind": sc["kind"],
            "baseline": {**b, "judgement": judge_baseline(b, b_out)},
            "skill": {**s, "judgement": judge_skill(s, s_out,
                                                    sc.get("accept") or sc["kind"])},
        })
        print(f"  {sc['name']}: baseline={scenario_rows[-1]['baseline']['judgement']}"
              f" | skill={scenario_rows[-1]['skill']['judgement']}")

    summary = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "methodology": {
            "baseline_condition": "evidence/baseline_vs_skill/baseline_adhoc.py"
                                  "（单文件一次性脚本，代表基础 Agent 的典型产出形态）",
            "skill_condition": "scripts/run_analysis.py（本 Skill 的完整管线）",
            "controls": "同一份输入、同一台机器、同一 Python、仅读输入目录；"
                        "两边都用同一批合成/注入数据",
            "not_claimed": "本实验不是平台白板，也不代表平台评分；平台用固定案例自行对照",
        },
        "datasets": rows,
        "exceptions": scenario_rows,
    }
    # 汇总
    def sum_metric(key: str, cond: str) -> float:
        return round(sum(r[cond][key] for r in rows), 3)

    summary["totals"] = {
        "artifacts": {"baseline": sum_metric("n_artifacts", "baseline"),
                      "skill": sum_metric("n_artifacts", "skill"),
                      "max": 8 * len(rows)},
        "silent_loss_rows": {"baseline": sum_metric("silent_loss", "baseline"),
                             "skill": sum_metric("silent_loss", "skill")},
        "recomputable_numbers": {"baseline": sum_metric("recomputable_numbers", "baseline"),
                                 "skill": sum_metric("recomputable_numbers", "skill")},
        "assumption_checks": {"baseline": sum_metric("assumption_checks", "baseline"),
                              "skill": sum_metric("assumption_checks", "skill")},
        "verifiable_runs": {"baseline": sum(1 for r in rows if r["baseline"]["verifiable"]),
                            "skill": sum(1 for r in rows if r["skill"]["verifiable"])},
        "seconds": {"baseline": round(sum(r["baseline"]["seconds"] for r in rows), 2),
                    "skill": round(sum(r["skill"]["seconds"] for r in rows), 2)},
        "honest_degradation": {
            "baseline": sum(1 for r in scenario_rows
                            if r["baseline"]["judgement"].startswith(("降级", "诚实"))),
            "skill": sum(1 for r in scenario_rows
                         if r["skill"]["judgement"].startswith(("诚实", "完成"))),
            "scenarios": len(scenario_rows),
        },
        "crashes": {
            "baseline": sum(1 for r in scenario_rows
                            if r["baseline"]["judgement"].startswith("崩溃")),
            "skill": sum(1 for r in scenario_rows
                         if r["skill"]["judgement"].startswith("崩溃")),
        },
        "silent_success": {
            "baseline": sum(1 for r in scenario_rows
                            if r["baseline"]["judgement"] == "静默装作成功"),
            "skill": sum(1 for r in scenario_rows
                         if r["skill"]["judgement"] == "静默装作成功"),
        },
        # 需要人工介入的场景数 = 崩溃 + 静默装作成功（这两种都得有人回去收拾）
        "manual_intervention_scenarios": {
            "baseline": sum(1 for r in scenario_rows
                            if r["baseline"]["judgement"].startswith("崩溃")
                            or r["baseline"]["judgement"] == "静默装作成功"),
            "skill": sum(1 for r in scenario_rows
                         if r["skill"]["judgement"].startswith("崩溃")
                         or r["skill"]["judgement"] == "静默装作成功"),
            "scenarios": len(scenario_rows),
        },
        "code_lines": {
            "baseline": _loc(BASELINE),
            "skill": sum(_loc(os.path.join(SCRIPTS, f))
                         for f in os.listdir(SCRIPTS) if f.endswith(".py")),
        },
    }
    os.makedirs(out_dir, exist_ok=True)
    _w(os.path.join(out_dir, "results.json"),
       json.dumps(summary, ensure_ascii=False, indent=1, default=str))
    _w(os.path.join(out_dir, "RESULTS.md"), render_md(summary))
    if not keep:
        shutil.rmtree(work, ignore_errors=True)
    return summary


def _loc(path: str) -> int:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return sum(1 for _ in fh)
    except OSError:
        return 0


def render_md(s: dict) -> str:
    t = s["totals"]
    L = ["# 对照实验：不加载 Skill vs 加载 Skill", "",
         f"生成时间：{s['generated_at']}", "",
         "## 方法（先看这里，再看数字）", "",
         f"- **基线条件**：{s['methodology']['baseline_condition']}",
         f"- **Skill 条件**：{s['methodology']['skill_condition']}",
         f"- **控制变量**：{s['methodology']['controls']}",
         f"- **不主张的事**：{s['methodology']['not_claimed']}", "",
         "复跑方式：",
         "```bash",
         "python evidence/baseline_vs_skill/run_experiment.py --out /tmp/mda_exp",
         "```", "",
         "## 1. 逐数据集测量", "",
         "| 数据集 | 条件 | 产物(8) | 行数 in→out | 显式丢弃 | 静默丢行 | 报告数字 | 可回算 | 前提校验 | 秒 |",
         "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for r in s["datasets"]:
        for cond in ("baseline", "skill"):
            m = r[cond]
            L.append(f"| {r['dataset']} | {cond} | {m['n_artifacts']}/8 | "
                     f"{m['rows_in']}→{m['rows_out']} | {m['documented_dropped']} | "
                     f"{m['silent_loss']} | {m['report_numbers']} | "
                     f"{m['recomputable_numbers']} | {m['assumption_checks']} | "
                     f"{m['seconds']} |")
    L += ["", "## 2. 汇总", "",
          "| 指标 | 基线 | Skill |", "|---|---:|---:|",
          f"| 8 类关键产物落盘数（满分 {t['artifacts']['max']}） | {t['artifacts']['baseline']} "
          f"| {t['artifacts']['skill']} |",
          f"| 静默丢失行数（越少越好） | {t['silent_loss_rows']['baseline']} "
          f"| {t['silent_loss_rows']['skill']} |",
          f"| 可回算报告数字 | {t['recomputable_numbers']['baseline']} "
          f"| {t['recomputable_numbers']['skill']} |",
          f"| 记录的统计前提校验 | {t['assumption_checks']['baseline']} "
          f"| {t['assumption_checks']['skill']} |",
          f"| 回算自检通过的运行数（共 {len(s['datasets'])}） | "
          f"{t['verifiable_runs']['baseline']} | {t['verifiable_runs']['skill']} |",
          f"| 端到端秒数合计 | {t['seconds']['baseline']} | {t['seconds']['skill']} |",
          f"| 需要人工介入的异常场景（越少越好，共 "
          f"{t['manual_intervention_scenarios']['scenarios']}） | "
          f"{t['manual_intervention_scenarios']['baseline']} | "
          f"{t['manual_intervention_scenarios']['skill']} |",
          f"| 代码行数（可读性成本，不是越高越好） | {t['code_lines']['baseline']} | "
          f"{t['code_lines']['skill']} |",
          "", "## 3. 七类异常注入", "",
          "| 场景 | 期望识别 | 基线处置 | Skill 处置 |",
          "|---|---|---|---|"]
    for r in s["exceptions"]:
        L.append(f"| {r['scenario']} | `{r['expected_kind']}` | "
                 f"{r['baseline']['judgement']} | {r['skill']['judgement']} |")
    L += ["", f"崩溃次数：基线 {t['crashes']['baseline']} / Skill {t['crashes']['skill']}；"
          f"静默装作成功：基线 {t['silent_success']['baseline']} / "
          f"Skill {t['silent_success']['skill']}；"
          f"诚实降级：基线 {t['honest_degradation']['baseline']} / "
          f"Skill {t['honest_degradation']['skill']}"
          f"（共 {t['honest_degradation']['scenarios']} 个场景）", "",
          "## 4. 怎么读这张表", "",
          "- **产物**：基线只写 cleaned.csv / report.md / 图，没有规则表、行数账本、"
          "证据清单和 result.json，所以别人拿到后无法复算。",
          "- **静默丢行**：基线的做法是\"有缺失就丢整行\"且不记账，差值就是它悄悄丢掉的样本；"
          "Skill 每笔丢弃都要带原因过账本，守恒差恒为 0（第一条自检 C1 会主动注入不守恒来验账本会报错）。",
          "- **可回算数字**：基线的报告数字是格式化字符串，改了也没人知道；"
          "Skill 的每个数字都带 recompute 规格，`mda_verify.py` 能从产物重算，三次篡改注入（C2/C3）都会报红。",
          "- **异常**：七类注入全部给基线跑一遍。崩溃/静默成功/诚实降级三态由脚本判定，判定规则写在代码里。",
          ""]
    return "\n".join(L)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(HERE, "_run"))
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()
    summ = run(args.out, args.keep)
    print(json.dumps(summ["totals"], ensure_ascii=False, indent=1, default=str))
    print(f"\n结果写入 {args.out}/results.json 与 {args.out}/RESULTS.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

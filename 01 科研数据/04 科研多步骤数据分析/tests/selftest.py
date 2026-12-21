#!/usr/bin/env python3
"""mda selftest -- 端到端 + 负向注入自检。

    python tests/selftest.py            # 全部检查，打印结果并返回退出码
    python tests/selftest.py --keep     # 保留中间产物目录
    python tests/selftest.py --data-dir D:/uci  # 用真实 UCI 数据复跑（可选）

检查分组：
  A 端到端（4）：iris 同结构 / wine 同结构(SQLite) / concrete 同结构 / 脏数据演示
  B 可核验（4）：图表落盘、报告数字回算、结果确定性、契约字段齐全
  C 负向注入（11）：行数守恒被破坏能被抓 / 报告数字被改能被抓 /
                    空表 / 空文件 / 列缺失(可救援+不可救援) / 类型不符 / 除零 /
                    GBK 编码与编码链失败 / 数据库连接失败与查询失败 / 权限不足
  E 修复回归（P0 + 第 1/2 轮，37）：SVG 合法 XML / 异常进报告 / 未预期异常降级 /
                    自检失败状态一致 / Mann-Whitney 统计量 / 效应量 0.0 /
                    浮点边界 / 丢弃列不选图 / 超阈值类型不符降级 / 前导说明行 /
                    重复列名 / 空表报告与契约 / 反向数值审计 / JSONL+inf /
                    离群配置 / datasets 与 change_records 契约 / 中文两字列名 /
                    Holm 结论 / result.json 写失败退出码 / 检查点字段诚实 /
                    无表头 .data / SQLite 选表 / 任务解析(英中) / sources 与契约别名 /
                    图表排除编码分组列 / 端到端 Wine SQLite / 原始快照 /
                    显式 task_data.csv 读取 / 快照 soft 未核 / 快照篡改 hard fail /
                    figures[].role / 复制后源变化交叉核对
  D 包体（4）：文件数、单文件体积、总体积、纯文本 + 无 __pycache__

说明：本包**不含数据文件**，默认用 examples/make_demo_data.py 合成同结构数据；
真实 UCI 数据请在本地下载后用 --data-dir 指向包含 case_iris / case_wine /
case_concrete 的目录复跑（见 README「用真实固定案例复跑」）。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional

# 自检本身绝不能往包目录里写 __pycache__（D4 会失败、平台预检也会整单失败）
sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(HERE)
SCRIPTS = os.path.join(PKG, "scripts")
EXAMPLES = os.path.join(PKG, "examples")
sys.path.insert(0, SCRIPTS)

import mda_audit          # noqa: E402
import mda_clean          # noqa: E402
import mda_guard          # noqa: E402
import mda_io             # noqa: E402
import mda_report         # noqa: E402
import mda_schema         # noqa: E402
import mda_stats          # noqa: E402
import mda_verify         # noqa: E402
import mda_viz            # noqa: E402
import run_analysis       # noqa: E402


def _load_module(path: str, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GEN = _load_module(os.path.join(EXAMPLES, "make_demo_data.py"), "make_demo_data")

CHECKS: List[Dict[str, Any]] = []


def check(name: str, ok: bool, detail: str) -> bool:
    CHECKS.append({"check": name, "status": "pass" if ok else "fail", "detail": detail})
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    return ok


def skip(name: str, detail: str) -> None:
    CHECKS.append({"check": name, "status": "skip", "detail": detail})
    print(f"  [SKIP] {name}: {detail}")


def run_case(input_dir: str, out_dir: str, work_dir: str, strict: bool = False) -> dict:
    for d in (out_dir, work_dir):
        shutil.rmtree(d, ignore_errors=True)
    return run_analysis.run(input_dir, out_dir, work_dir, strict=strict)


def load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def write_csv(path: str, header: List[str], rows: List[List[str]]) -> None:
    write_text(path, "\n".join([",".join(header)] +
                               [",".join(r) for r in rows]) + "\n")


# --------------------------------------------------------------------------- #
# A. 端到端
# --------------------------------------------------------------------------- #
def group_a(root: str) -> None:
    print("\n[A] 端到端")
    cases = [("iris_like", GEN.make_iris_like),
             ("wine_like", GEN.make_wine_like),
             ("concrete_like", GEN.make_concrete_like),
             ("demo", GEN.make_demo)]
    for name, maker in cases:
        base = maker(root)
        inp = os.path.join(base, "input")
        out = os.path.join(root, "_out", name)
        res = run_case(inp, out, os.path.join(root, "_work", name))
        ver = res["verification"]
        rj = res["result"]
        ok = (rj["status"] == "ok" and ver.get("ok") is True
              and rj["row_counts"]["conserved"] is True
              and os.path.getsize(os.path.join(out, "report.md")) > 500)
        check(f"A 端到端 {name}", ok,
              f"status={rj['status']} 行={rj['row_counts']['input_rows']}→"
              f"{rj['row_counts']['output_rows']} 丢弃={rj['row_counts']['dropped_rows']} "
              f"图={len(rj['figures'])} 数字={rj['report']['n_numbers']} "
              f"自检={ver.get('n_pass')}pass/{ver.get('n_fail')}fail "
              f"报告字节={os.path.getsize(os.path.join(out, 'report.md'))}")


# --------------------------------------------------------------------------- #
# B. 可核验性
# --------------------------------------------------------------------------- #
def _scrub(obj, root: str, tokens: Optional[List[str]] = None):
    """把结果里出现的工作目录绝对/相对路径统一成占位符，便于跨目录比较。"""
    tokens = tokens or []
    if isinstance(obj, dict):
        return {k: _scrub(v, root, tokens) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_scrub(v, root, tokens) for v in obj]
    if isinstance(obj, str):
        out = obj
        for tok, rep in tokens:
            if tok and tok in out:
                out = out.replace(tok, rep)
        if root and root in out:
            out = out.replace(root, "<ROOT>")
        return out
    return obj


def group_b(root: str) -> None:
    print("\n[B] 可核验性")
    out = os.path.join(root, "_out", "demo")
    result = load_json(os.path.join(out, "result.json"))

    # B1 图表落盘（SVG 必出，PNG 可选）
    charts = result["figures"]
    svg_ok, png_ok, missing = 0, 0, []
    for ch in charts:
        for kind, rel in (ch.get("files") or {}).items():
            p = os.path.join(out, rel)
            if not os.path.exists(p) or os.path.getsize(p) == 0:
                missing.append(f"{ch['chart_id']}:{kind}")
            elif kind == "svg":
                svg_ok += 1
            elif kind == "png":
                png_ok += 1
    check("B1 图表落盘", bool(charts) and not missing and svg_ok == len(charts),
          f"{len(charts)} 张图：SVG {svg_ok} 个，PNG {png_ok} 个，缺失 {missing}")

    # B2 报告数字回算
    ver = mda_verify.verify(out)
    n_recompute = sum(1 for n in load_json(os.path.join(out, "results/numbers.json"))["numbers"]
                      if n.get("recompute"))
    check("B2 报告数字回算", ver["ok"] is True,
          f"{len(ver['checks'])} 项检查全过；其中 {n_recompute} 个数字带可回算规格")

    # B3 确定性：同输入两次运行产物逐字节一致
    inp = os.path.join(root, "demo", "input")
    out2 = os.path.join(root, "_out2", "demo")
    run_case(inp, out2, os.path.join(root, "_work2", "demo"))
    same = True
    detail = []
    for rel in ("results/cleaned.csv", "results/statistics.json", "results/ledger.json",
                "report.md", "result.json"):
        a = open(os.path.join(out, rel), "rb").read()
        b = open(os.path.join(out2, rel), "rb").read()
        if rel == "result.json":
            # 时间戳/manifest 哈希会变，比较除 generated 字段外的结构
            ja, jb = json.loads(a), json.loads(b)
            for j in (ja, jb):
                j.pop("versions", None)
                j.get("evidence", {}).pop("verification", None)
                j["evidence"].pop("manifest", None)
                j["evidence"].pop("checkpoints", None)
            toks = [(os.path.join(root, "_out2", "demo"), "<OUT>"),
                    (os.path.join(root, "_work2", "demo"), "<WORKDIR>"),
                    (os.path.join(root, "_out", "demo"), "<OUT>"),
                    (os.path.join(root, "_work", "demo"), "<WORKDIR>")]
            same = same and json.dumps(_scrub(ja, root, toks), sort_keys=True, default=str) == \
                json.dumps(_scrub(jb, root, toks), sort_keys=True, default=str)
        elif rel == "results/ledger.json":
            # 账本的 started_at/finished_at 是两个真实时间戳，比较时剥掉
            la, lb = json.loads(a), json.loads(b)
            for led in (la, lb):
                for st in led.get("stages", []):
                    st.pop("started_at", None)
                    st.pop("finished_at", None)
            same = same and json.dumps(la, sort_keys=True) == json.dumps(lb, sort_keys=True)
        elif rel == "report.md":
            # 报告含生成时间
            ta = "\n".join(l for l in a.decode().splitlines() if "生成时间" not in l)
            tb = "\n".join(l for l in b.decode().splitlines() if "生成时间" not in l)
            same = same and ta == tb
        else:
            same = same and a == b
        detail.append(f"{os.path.basename(rel)}={'同' if same else '异'}")
    check("B3 结果可复跑（确定性）", same, "、".join(detail))

    # B4 契约字段齐全
    contract = result["contract"]
    req = contract["required"]
    fields = contract["fields"]
    bad = [k for k, v in fields.items() if v is None]
    check("B4 契约字段齐全", bool(req) and not bad and bool(result["case_id"]),
          f"case_id={result['case_id']}；{len(req)} 个契约字段全部非空；"
          f"未解析={contract['unresolved']}")


# --------------------------------------------------------------------------- #
# C. 负向注入
# --------------------------------------------------------------------------- #
def group_c(root: str) -> None:
    print("\n[C] 负向注入")
    inj = os.path.join(root, "_inj")

    # C1 静默丢数据必须被账本抓住
    ledger = mda_audit.RowLedger()
    ledger.begin("clean:x", 100)
    try:
        # 模拟"直接改 rows 不记账"的缺陷代码
        rows_out = 97
        ledger.end(rows_out)
        violation = bool(ledger.violations)
        raised = False
        try:
            ledger.check()
        except mda_audit.AuditError:
            raised = True
        check("C1 静默丢数据被抓住", violation and raised,
              f"violations={len(ledger.violations)} 条；check() 抛 AuditError={raised}；"
              f"内容={ledger.violations[0]['message'] if ledger.violations else '-'}")
    except Exception as exc:
        check("C1 静默丢数据被抓住", False, f"异常 {type(exc).__name__}: {exc}")

    # C2/C3 报告与登记簿被手改必须报红
    src_out = os.path.join(root, "_out", "demo")
    for tag, target, mutate in (
            ("C2 报告数字被改能被抓", "report.md", "report"),
            ("C3 登记值被改能被抓", "results/numbers.json", "numbers")):
        tampered = os.path.join(root, f"_tamper_{mutate}")
        shutil.rmtree(tampered, ignore_errors=True)
        shutil.copytree(src_out, tampered)
        if mutate == "report":
            p = os.path.join(tampered, "report.md")
            text = open(p, encoding="utf-8").read()
            nums = load_json(os.path.join(tampered, "results/numbers.json"))["numbers"]
            cand = next((n for n in nums if n.get("recompute") and n.get("fmt") != "p"
                         and len(n["formatted"]) >= 3), None)
            if cand is None:
                skip(tag, "找不到可篡改的数字")
                continue
            text = text.replace(cand["formatted"], cand["formatted"][:-1] + "9")
            write_text(p, text)
            detail_expected = cand["id"]
        else:
            p = os.path.join(tampered, "results/numbers.json")
            obj = load_json(p)
            cand = next(n for n in obj["numbers"] if n.get("recompute") and n.get("fmt") != "p")
            old = cand["value"]
            cand["value"] = (float(old) if isinstance(old, (int, float)) else 0.0) + 12345.0
            write_text(p, json.dumps(obj, ensure_ascii=False, indent=1))
            detail_expected = cand["id"]
        rep = mda_verify.verify(tampered)
        failed = [c["check"] for c in rep["checks"] if c["status"] == "fail"]
        check(tag, rep["ok"] is False,
              f"篡改 {detail_expected} 后自检失败项={failed}")
        shutil.rmtree(tampered, ignore_errors=True)

    # C4 空表（只有表头）
    d = os.path.join(inj, "empty_header")
    write_csv(os.path.join(d, "input", "t.csv"), ["a", "b", "c"], [])
    write_text(os.path.join(d, "input", "case.json"),
               json.dumps({"case_id": "empty-header",
                           "datasets": [{"path": "t.csv"}]}, ensure_ascii=False))
    res = run_case(os.path.join(d, "input"), os.path.join(d, "out"), os.path.join(d, "work"))
    types = [a["type"] for a in res["result"]["anomalies"]]
    check("C4 空表降级", res["result"]["status"] == "blocked" and "empty_table" in types,
          f"status={res['result']['status']}；anomalies={types[:4]}；"
          f"result.json 仍写出={os.path.exists(os.path.join(d, 'out', 'result.json'))}")

    # C5 0 字节文件
    d = os.path.join(inj, "zero_bytes")
    write_text(os.path.join(d, "input", "t.csv"), "")
    write_text(os.path.join(d, "input", "case.json"),
               json.dumps({"case_id": "zero", "datasets": [{"path": "t.csv"}]},
                          ensure_ascii=False))
    res = run_case(os.path.join(d, "input"), os.path.join(d, "out"), os.path.join(d, "work"))
    types = [a["type"] for a in res["result"]["anomalies"]]
    check("C5 0 字节文件降级", res["result"]["status"] == "blocked"
          and "empty_table" in types, f"status={res['result']['status']}；{types[:3]}")

    # C6 列缺失：可救援（同义/规范化）+ 不可救援
    d = os.path.join(inj, "missing_column")
    rows = [[f"{10 + i * 0.5:.1f}", f"{5 + i * 0.2:.1f}"] for i in range(30)]
    write_csv(os.path.join(d, "input", "t.csv"), ["petal_length", "sepal_width"], rows)
    guard = mda_guard.Guard()
    tbl = mda_io.read_delimited(os.path.join(d, "input", "t.csv"))
    rescued = mda_guard.detect_missing_columns(tbl, ["petal length", "nonexistent_field"], guard)
    ok = rescued["rescued"].get("petal length") == "petal_length" \
        and "nonexistent_field" in rescued["missing"] \
        and any(a["type"] == "missing_column" for a in guard.to_list())
    check("C6 列缺失（救援 + 登记）", ok,
          f"rescued={rescued['rescued']} missing={rescued['missing']} "
          f"anomalies={[a['type'] for a in guard.to_list()]}")

    # C7 类型不符（7.5% 非法值，仍在容忍阈值内 -> 保留数值列 + 登记）
    d = os.path.join(inj, "type_mismatch")
    rows = [[f"{i * 0.7:.2f}"] for i in range(40)]
    for i in (3, 17, 29):
        rows[i] = ["约 5 毫米"]
    write_csv(os.path.join(d, "input", "t.csv"), ["value"], rows)
    guard7 = mda_guard.Guard()
    tbl7 = mda_io.read_delimited(os.path.join(d, "input", "t.csv"))
    issues = mda_guard.detect_type_issues(tbl7, guard7)
    check("C7 类型不符降级", tbl7.column("value").kind == "numeric"
          and tbl7.column("value").n_coerce_fail == 3 and bool(issues),
          f"kind={tbl7.column('value').kind} 非法值={tbl7.column('value').n_coerce_fail} "
          f"anomaly={[a['type'] for a in guard7.to_list()]}")

    # C8 除零：safe_div / 常数列 sd / 秩检验与 ANOVA 的零方差拒绝
    g = mda_guard.Guard()
    z = mda_guard.safe_div(1.0, 0.0, "test_ratio", g)
    desc = mda_stats.describe([5.0] * 10)
    pr = mda_stats.pearson([5.0] * 10, [1.0, 2, 3, 4, 5, 6, 7, 8, 9, 10])
    an = mda_stats.anova_oneway([[5.0] * 5, [5.0] * 5])
    ok = (z is None and any(a["type"] == "division_by_zero" for a in g.to_list())
          and desc["sd"] == 0 and pr["r"] is None and an.get("p") is None)
    check("C8 除零不外泄", ok,
          f"safe_div={z}；常数列 sd={desc['sd']}；相关 r={pr['r']}"
          f"（{pr.get('note')}）；ANOVA={an.get('reason')}")

    # C9 编码：GBK 回退成功 + 编码链全部失败时抛 encoding_error
    base = GEN.make_messy_encoding(root)
    tbl9 = mda_io.read_delimited(os.path.join(base, "input", "gbk.csv"))
    unit_ok = tbl9.column("长度").unit == "mm" and tbl9.column("质量").unit == "g"
    failed_kind = None
    try:
        mda_io.decode_bytes(b"\xff\xfe\x00\x41", "x.txt", chain=("ascii", "utf-8"))
    except mda_io.SourceError as exc:
        failed_kind = exc.kind
    check("C9 编码错误处理", tbl9.encoding == "gb18030" and unit_ok
          and failed_kind == "encoding_error",
          f"GBK 文件编码={tbl9.encoding} 单位识别={unit_ok}；"
          f"编码链失败 kind={failed_kind}")

    # C10 数据库连接失败 + 查询失败
    d = os.path.join(inj, "bad_db")
    write_text(os.path.join(d, "input", "broken.db"), "this is not a sqlite database")
    kind1 = None
    try:
        mda_io.read_sqlite(os.path.join(d, "input", "broken.db"))
    except mda_io.SourceError as exc:
        kind1 = exc.kind
    good = os.path.join(root, "wine_like", "input", "wine.sqlite")
    kind2 = None
    try:
        mda_io.read_sqlite(good, query="SELECT * FROM no_such_table")
    except mda_io.SourceError as exc:
        kind2 = exc.kind
    # 整个案例跑一遍：坏库 + 好 CSV，应当 blocked/partial 且仍产出 result.json
    write_csv(os.path.join(d, "input", "t.csv"), ["a", "b"],
              [[str(i), str(i * 2)] for i in range(20)])
    write_text(os.path.join(d, "input", "case.json"), json.dumps(
        {"case_id": "bad-db", "datasets": [{"path": "broken.db"}, {"path": "t.csv"}]},
        ensure_ascii=False))
    res = run_case(os.path.join(d, "input"), os.path.join(d, "out"), os.path.join(d, "work"))
    types = [a["type"] for a in res["result"]["anomalies"]]
    check("C10 数据库连接/查询失败降级",
          kind1 == "db_connect_failed" and kind2 == "db_query_failed"
          and "db_connect_failed" in types and os.path.exists(os.path.join(d, "out", "result.json")),
          f"连接失败 kind={kind1}；查询失败 kind={kind2}；"
          f"案例级 anomalies={types[:4]}；status={res['result']['status']}")

    # C11 权限不足（不可写目录 + 只读文件）
    g11 = mda_guard.Guard()
    bogus = os.path.join(inj, "permission", "afile.txt")
    write_text(bogus, "x")
    pre = mda_guard.preflight_output(os.path.join(bogus, "out"), g11)
    types11 = [a["type"] for a in g11.to_list()]
    ro = os.path.join(inj, "readonly.csv")
    write_csv(ro, ["a"], [["1"]])
    unreadable = False
    try:
        os.chmod(ro, 0o000)
        try:
            with open(ro, "rb") as fh:
                fh.read()
        except PermissionError:
            unreadable = True
    finally:
        try:
            os.chmod(ro, 0o644)
        except OSError:
            pass
    check("C11 权限不足被识别",
          pre["writable"] is False and "permission_denied" in types11,
          f"不可写目录 -> writable={pre['writable']} anomalies={types11}；"
          f"只读文件测试={'能触发 PermissionError' if unreadable else '本平台 chmod 000 仍可读（已记录，未伪造成失败）'}")


# --------------------------------------------------------------------------- #
# E. 修复回归（P0）
# --------------------------------------------------------------------------- #
def group_e(root: str) -> None:
    print("\n[E] 修复回归（P0）")
    import xml.etree.ElementTree as ET
    inj = os.path.join(root, "_e")
    demo_out = os.path.join(root, "_out", "demo")

    def mk(name: str, case: dict, files: Dict[str, str]):
        d = os.path.join(inj, name)
        for fn, text in files.items():
            write_text(os.path.join(d, "input", fn), text)
        write_text(os.path.join(d, "input", "case.json"),
                   json.dumps(case, ensure_ascii=False))
        res = run_case(os.path.join(d, "input"), os.path.join(d, "out"),
                       os.path.join(d, "work"))
        return d, res

    def read_report(d: str) -> str:
        p = os.path.join(d, "out", "report.md")
        return open(p, encoding="utf-8").read() if os.path.exists(p) else ""

    # E1 SVG 必须是合法 XML（font-family 引号等拼接错误会被抓）
    fdir = os.path.join(demo_out, "figures")
    svgs = sorted(f for f in os.listdir(fdir) if f.endswith(".svg")) if os.path.isdir(fdir) else []
    bad_xml = []
    for f in svgs:
        try:
            ET.parse(os.path.join(fdir, f))
        except Exception as exc:  # noqa: BLE001
            bad_xml.append(f"{f}:{exc}")
    check("E1 SVG 合法 XML", bool(svgs) and not bad_xml,
          f"{len(svgs)} 个 SVG 全部可被 XML 解析；失败={bad_xml[:2]}")

    # E2 报告第 8 节必须列出实际异常（不能永远写"未检出异常"）
    demo_rep = open(os.path.join(demo_out, "report.md"), encoding="utf-8").read()
    sec8 = demo_rep.split("## 8.")[-1].split("## 9.")[0] if "## 8." in demo_rep else ""
    ok2 = ("type_mismatch" in sec8) and ("未检出异常" not in sec8)
    check("E2 报告第 8 节列出异常", ok2,
          f"第 8 节含 type_mismatch={'type_mismatch' in sec8}；"
          f"未出现未检出异常={'未检出异常' not in sec8}")

    # E3 未预期异常必须 degrading + 进 anomalies + 进报告
    rows = "\n".join(f"{i},{i * 2}" for i in range(1, 31))
    d, res = mk("bad_domain",
                {"case_id": "bad-domain", "datasets": [{"path": "t.csv"}],
                 "constraints": {"domain_rules": {"a": {"min": "zero"}}}},
                {"t.csv": "a,b\n" + rows + "\n"})
    rj = res["result"]
    rep = read_report(d)
    anoms = [(a["type"], a.get("severity")) for a in rj["anomalies"]]
    ok3 = (rj["status"] == "partial" and ("unexpected_error", "degrading") in anoms
           and "unexpected_error" in rep)
    check("E3 未预期异常降级并写进报告", ok3,
          f"status={rj['status']}；anomalies={anoms[:4]}；报告含 unexpected_error="
          f"{'unexpected_error' in rep}")

    # E4 自检失败时：result.json / summary / 报告头部三处状态一致（partial）
    orig_verify = run_analysis.mda_verify.verify

    def fake_verify(_out):
        return {"ok": False, "n_pass": 7, "n_fail": 1, "error": None,
                "checks": [{"check": "V3 数字与产物一致", "status": "fail",
                            "detail": "注入失败"}]}

    run_analysis.mda_verify.verify = fake_verify
    try:
        d, res = mk("selfcheck_fail",
                    {"case_id": "sc-fail", "datasets": [{"path": "t.csv", "target": "a"}]},
                    {"t.csv": "a,b\n" + "\n".join(f"{i},{i * 2}" for i in range(1, 21)) + "\n"})
    finally:
        run_analysis.mda_verify.verify = orig_verify
    rj = res["result"]
    rep = read_report(d)
    has_sc = any(a["type"] == "self_check_failed" for a in rj["anomalies"])
    ok4 = (rj["status"] == "partial" and "partial" in rj["summary"]
           and "运行状态：**partial**" in rep and has_sc
           and "self_check_failed" in rep)
    check("E4 自检失败时状态三处一致", ok4,
          f"status={rj['status']}；summary含partial={'partial' in rj['summary']}；"
          f"报告头partial={'运行状态：**partial**' in rep}；anomaly={has_sc}")

    # E5 Mann-Whitney：小样本必须走到秩检验，statistic / effect_size 不能缺
    g1, g2 = [1, 2, 3, 4, 5], [6, 7, 8, 9, 10]
    csv = ("v,g\n" + "\n".join(f"{x},A" for x in g1) + "\n"
           + "\n".join(f"{x},B" for x in g2) + "\n")
    d, res = mk("mann_whitney",
                {"case_id": "mw", "datasets": [{"path": "t.csv", "target": "v"}]},
                {"t.csv": csv})
    rj = res["result"]
    cmp = rj["statistics"]["comparisons"][0]
    ok5 = (rj["status"] == "ok" and res["verification"].get("ok") is True
           and "Mann-Whitney" in str(cmp.get("test"))
           and cmp.get("statistic") is not None and cmp.get("effect_size") is not None)
    check("E5 Mann-Whitney 统计量/效应量齐全", ok5,
          f"test={cmp.get('test')} statistic={cmp.get('statistic')} "
          f"effect={cmp.get('effect_size')} status={rj['status']} "
          f"verify={res['verification'].get('ok')}")

    # E6 效应量 0.0 是合法值，不能被 `or` 链吞成 None
    vals = list(range(1, 9))
    csv = ("v,g\n" + "\n".join(f"{x},A" for x in vals) + "\n"
           + "\n".join(f"{x},B" for x in vals) + "\n")
    d, res = mk("zero_effect",
                {"case_id": "ze", "datasets": [{"path": "t.csv", "target": "v"}]},
                {"t.csv": csv})
    cmp = res["result"]["statistics"]["comparisons"][0]
    ok6 = (cmp.get("effect_size") == 0.0 and cmp.get("effect_kind") is not None
           and res["verification"].get("ok") is True)
    check("E6 效应量 0.0 不丢失", ok6,
          f"effect_size={cmp.get('effect_size')!r} kind={cmp.get('effect_kind')} "
          f"verify={res['verification'].get('ok')}")

    # E7 浮点边界：均值 14.2975 的 6 位/3 位格式化不能误报 V3
    csv = ("v,g\n14.2974,A\n14.2976,A\n14.2975,A\n14.2975,A\n"
           "10,B\n11,B\n12,B\n13,B\n")
    d, res = mk("float_boundary",
                {"case_id": "bd", "datasets": [{"path": "t.csv", "target": "v"}]},
                {"t.csv": csv})
    ok7 = (res["result"]["status"] == "ok" and res["verification"].get("ok") is True)
    failed7 = [c["check"] for c in res["result"]["checks"] if c["status"] == "fail"]
    check("E7 浮点边界不误报", ok7,
          f"status={res['result']['status']} verify={res['verification'].get('ok')} failed={failed7}")

    # E8 高缺失被丢弃的列不能进入选图/渲染
    lines = ["v,g,sparse"]
    for i in range(40):
        sp = "" if i % 5 else str(i)
        g = "A" if i % 2 else "B"
        lines.append(f"{i + (i % 3) * 0.5},{g},{sp}")
    d, res = mk("drop_col",
                {"case_id": "dc", "datasets": [{"path": "t.csv", "target": "v"}]},
                {"t.csv": "\n".join(lines) + "\n"})
    rj = res["result"]
    dropped = [c["column"] for c in (rj["cleaned_table"]["dropped_columns"] or [])]
    blob = " ".join((f["chart_id"] + " " + f["title"] + " " +
                     " ".join((f.get("files") or {}).values())) for f in rj["figures"])
    ok8 = ("sparse" in dropped and "sparse" not in blob
           and not any(a["type"] == "chart_failed" for a in rj["anomalies"])
           and rj["status"] == "ok")
    check("E8 丢弃列不参与选图", ok8,
          f"dropped={dropped}；图表引用 sparse={'sparse' in blob}；"
          f"chart_failed={any(a['type'] == 'chart_failed' for a in rj['anomalies'])}")

    # E9 超过 15% 的类型不符：整列降级为文本，并作为 degrading 异常登记
    vals9 = [f"{i * 0.5:.1f}" for i in range(1, 21)]
    for i in range(6):
        vals9[i] = "oops"
    csv = "v,grp\n" + "\n".join(
        f"{v},{'A' if i % 2 else 'B'}" for i, v in enumerate(vals9)) + "\n"
    d, res = mk("coerce_high", {"case_id": "ch", "datasets": [{"path": "t.csv"}]},
                {"t.csv": csv})
    rj = res["result"]
    fields9 = {f["field"]: f for f in rj["field_dictionary"]}
    rep = read_report(d)
    anoms9 = [(a["type"], a.get("severity"), a.get("column")) for a in rj["anomalies"]]
    ok9 = (fields9.get("v", {}).get("kind") == "text"
           and ("type_mismatch", "degrading", "v") in anoms9
           and rj["status"] == "partial" and res["verification"].get("ok") is True
           and "type_mismatch" in rep)
    check("E9 超阈值类型不符降级并登记", ok9,
          f"kind={fields9.get('v', {}).get('kind')} status={rj['status']} "
          f"anomalies={[a for a in anoms9 if a[0] == 'type_mismatch']} "
          f"verify={res['verification'].get('ok')}")

    # E10/E11 前导说明行跳过 + 重复列名唯一化且不覆盖数据
    csv11 = ("Growth trial at station 3\n"
             "Collected on 2026-01-02 by lab\n"
             "x,x,c\n"
             "1,10,A\n2,20,B\n3,30,A\n4,40,B\n5,50,A\n6,60,B\n")
    d, res = mk("preamble_dup",
                {"case_id": "pd", "datasets": [{"path": "t.csv", "target": "x"}]},
                {"t.csv": csv11})
    rj = res["result"]
    cl = open(os.path.join(d, "out", "results", "cleaned.csv"),
              encoding="utf-8").read().splitlines()
    ok10 = (cl[0] == "x,x_2,c" and len(cl) - 1 == 6
            and rj["row_counts"]["input_rows"] == 6 and cl[1].startswith("1.0,10.0"))
    check("E10 前导说明行被跳过", ok10,
          f"清洗表头={cl[0]}；数据行={len(cl) - 1}；input_rows={rj['row_counts']['input_rows']}")
    ok11 = (any(a["type"] == "duplicate_column_name" and a.get("severity") == "degrading"
                for a in rj["anomalies"]) and rj["status"] == "partial")
    check("E11 重复列名唯一化并登记", ok11,
          f"status={rj['status']}；anomalies="
          f"{[(a['type'], a.get('severity')) for a in rj['anomalies']]}")

    # E12/E13 空表：必须有 report.md；空产物对应的契约字段必须 unresolved
    d, res = mk("empty_contract",
                {"case_id": "empty-c", "datasets": [{"path": "t.csv"}],
                 "output_contract": ["summary", "statistics", "figures", "cleaned_table"]},
                {"t.csv": "a,b,c\n"})
    rj = res["result"]
    rep = read_report(d)
    ok12 = (os.path.exists(os.path.join(d, "out", "report.md")) and len(rep) > 200
            and "运行状态：**blocked**" in rep and rj["status"] == "blocked")
    check("E12 空表也写出报告", ok12,
          f"report.md 存在={os.path.exists(os.path.join(d, 'out', 'report.md'))} "
          f"长度={len(rep)} status={rj['status']}")
    cont = rj["contract"]
    ok13 = ("statistics" in cont["unresolved"]
            and cont["fields"].get("statistics") is None
            and cont["fields"].get("figures") == []
            and "未能从产物解析" in rep)
    check("E13 空产物契约字段不谎报 resolved", ok13,
          f"unresolved={cont['unresolved']}；fields.statistics={cont['fields'].get('statistics')!r}；"
          f"fields.figures={cont['fields'].get('figures')!r}；"
          f"报告含未解析说明={'未能从产物解析' in rep}")

    # E14 反向数值审计：正文凭空写的数字必须被抓
    tam = os.path.join(inj, "_tamper_bare")
    shutil.rmtree(tam, ignore_errors=True)
    shutil.copytree(demo_out, tam)
    rp = os.path.join(tam, "report.md")
    txt = open(rp, encoding="utf-8").read()
    txt = txt.replace("## 1. 结论摘要",
                      "## 1. 结论摘要\n\n额外补充：该批次纯度达到 123.456%。", 1)
    write_text(rp, txt)
    v = mda_verify.verify(tam)
    failed14 = [c["check"] for c in v["checks"] if c["status"] == "fail"]
    ok14 = v["ok"] is False and any(f.startswith("V4") for f in failed14)
    check("E14 反向审计抓正文凭空数字", ok14, f"注入 123.456 后失败项={failed14}")
    shutil.rmtree(tam, ignore_errors=True)

    # E15 JSONL 读取 + inf 被拒绝为坏值
    jl = "\n".join(json.dumps({"a": i, "b": (i * 2 if i != 3 else "inf")})
                   for i in range(1, 21)) + "\n"
    d, res = mk("jsonl",
                {"case_id": "jl", "datasets": [{"path": "t.jsonl", "target": "a"}]},
                {"t.jsonl": jl})
    rj = res["result"]
    fd15 = {f["field"]: f for f in rj["field_dictionary"]}
    ok15 = (rj["input"]["datasets"][0].get("rows") == 20
            and fd15.get("b", {}).get("coerce_fail") == 1
            and rj["status"] == "ok" and res["verification"].get("ok") is True)
    check("E15 JSONL 与 inf 处理", ok15,
          f"rows={rj['input']['datasets'][0].get('rows')} "
          f"b_coerce_fail={fd15.get('b', {}).get('coerce_fail')} "
          f"status={rj['status']} verify={res['verification'].get('ok')}")

    # E16 离群参数透传：outlier_iqr_k 生效 + outlier_action=drop 的措辞一致
    vals16 = [10 + i * 0.1 for i in range(1, 31)] + [500.0]
    csv = "v,g\n" + "\n".join(
        f"{x:.1f},{'A' if i % 2 else 'B'}" for i, x in enumerate(vals16)) + "\n"
    d, res = mk("outlier_cfg",
                {"case_id": "od", "datasets": [{"path": "t.csv", "target": "v"}],
                 "constraints": {"outlier_action": "drop", "outlier_iqr_k": 1.0}},
                {"t.csv": csv})
    rj = res["result"]
    rules16 = [r for r in rj["rules"] if "outlier" in r["rule_id"]]
    lim = " ".join(rj["uncertainty"]["limitations"])
    ok16 = (bool(rules16) and rules16[0]["params"].get("iqr_k") == 1.0
            and rules16[0]["action"] == "drop"
            and rj["cleaned_table"]["rows"] == 30 and "outlier_action=drop" in lim)
    check("E16 离群配置透传", ok16,
          f"rules={[(r['rule_id'], r['action'], r['params']) for r in rules16]} "
          f"rows={rj['cleaned_table']['rows']} lim含drop={'outlier_action=drop' in lim}")

    # E17 契约别名：datasets / change_records 可在顶层解析
    d, res = mk("contract_alias",
                {"case_id": "ca", "datasets": [{"path": "t.csv"}],
                 "output_contract": ["datasets", "change_records", "status", "summary"]},
                {"t.csv": "a,b\n" + "\n".join(f"{i},{i * 2}" for i in range(10)) + "\n"})
    cont = res["result"]["contract"]
    ok17 = (isinstance(cont["fields"].get("datasets"), list)
            and bool(cont["fields"].get("datasets"))
            and isinstance(cont["fields"].get("change_records"), list)
            and bool(cont["fields"].get("change_records"))
            and not cont["unresolved"])
    check("E17 datasets/change_records 契约解析", ok17,
          f"resolved={cont['resolved']} unresolved={cont['unresolved']}")

    # E18 中文两字列名可命中 + 样本识别为标识符
    cols18 = [mda_io.Column(raw_name=nm, name=nm) for nm in ("样本", "长度", "分组")]
    tbl18 = mda_io.Table(name="cn", path=None, source_kind="csv",
                         columns=cols18, rows=[])
    focus18 = mda_schema.focus_columns("比较分组间长度的差异，样本仅作标识", tbl18)
    ok18 = ("分组" in focus18 and "长度" in focus18
            and run_analysis._is_identifier("样本"))
    check("E18 中文两字列名与样本身份", ok18,
          f"focus={focus18}；样本是标识符={run_analysis._is_identifier('样本')}")

    # E19 Holm 校正结论：原始显著但校正后不显著，不能说成显著
    s1 = mda_report._conclusion({"p": 0.041, "p_holm": 0.41, "alpha": 0.05})
    s2 = mda_report._conclusion({"p": 0.001, "p_holm": 0.002, "alpha": 0.05})
    ok19 = ("差异不显著" in s1 and "差异显著" not in s1
            and "差异显著" in s2 and "不显著" not in s2 and "校正后" in s1)
    check("E19 Holm 后结论不误判", ok19, f"s1={s1}；s2={s2}")

    # E20 result.json 写失败 → main 返回 1
    orig_wj = run_analysis.mda_guard.write_json

    def fake_wj(path, obj, guard=None):
        if str(path).replace("\\", "/").endswith("result.json"):
            return False
        return orig_wj(path, obj, guard)

    d = os.path.join(inj, "write_fail")
    write_text(os.path.join(d, "input", "t.csv"),
               "a,b\n" + "\n".join(f"{i},{i * 2}" for i in range(1, 11)) + "\n")
    write_text(os.path.join(d, "input", "case.json"),
               json.dumps({"case_id": "wf", "datasets": [{"path": "t.csv"}]}))
    run_analysis.mda_guard.write_json = fake_wj
    try:
        rc = run_analysis.main(["--input", os.path.join(d, "input"),
                                "--output", os.path.join(d, "out"),
                                "--work", os.path.join(d, "work")])
    finally:
        run_analysis.mda_guard.write_json = orig_wj
    check("E20 result.json 写失败返回 1", rc == 1, f"main() 返回 {rc}")

    # E21 检查点失败字段诚实：记录最后成功点、不声称回滚
    cm = mda_audit.CheckpointManager(os.path.join(inj, "ckpt"))
    cm.save("S1_case", {"ok": True})
    ev = cm.fail("S2_read", ValueError("boom"))
    ok21 = (ev.get("last_ok_checkpoint") == "S1_case"
            and ev.get("rollback_performed") is False and "rolled_back_to" not in ev
            and ev.get("status") == "failed")
    check("E21 检查点失败字段诚实", ok21, f"event={ {k: ev.get(k) for k in ('stage','status','last_ok_checkpoint','rollback_performed')} }")

    # E22 未预期异常类事件的默认严重级别必须是 degrading
    need = ("unexpected_error", "chart_failed", "self_check_failed",
            "report_placeholder_unresolved", "duplicate_column_name")
    sev = {k: mda_guard.SEVERITY.get(k) for k in need}
    check("E22 异常默认严重级别", all(v == "degrading" for v in sev.values()),
          f"SEVERITY={sev}")

    # E23 describe 过滤非有限值
    desc23 = mda_stats.describe([1.0, 2.0, float("inf"), float("nan")])
    check("E23 describe 过滤 inf/nan", desc23["n"] == 2 and desc23["mean"] == 1.5,
          f"n={desc23['n']} mean={desc23['mean']}")

    # E24 反向审计覆盖表格：改动描述统计表里的原始数字也要红
    tam2 = os.path.join(inj, "_tamper_table")
    shutil.rmtree(tam2, ignore_errors=True)
    shutil.copytree(demo_out, tam2)
    stats24 = load_json(os.path.join(tam2, "results/statistics.json"))
    desc24 = stats24.get("descriptive") or {}
    col24 = next(iter(desc24))
    cand = str(desc24[col24].get("mean"))
    rp2 = os.path.join(tam2, "report.md")
    txt2 = open(rp2, encoding="utf-8").read()
    if cand in txt2:
        write_text(rp2, txt2.replace(cand, cand + "9", 1))
        v24 = mda_verify.verify(tam2)
        failed24 = [c["check"] for c in v24["checks"] if c["status"] == "fail"]
        ok24 = v24["ok"] is False and any(f.startswith("V4") for f in failed24)
        check("E24 反向审计覆盖表格数字", ok24,
              f"把描述统计表 {cand} 改为 {cand}9 后失败项={failed24}")
    else:
        skip("E24 反向审计覆盖表格数字", f"报告里找不到 {cand}")
    shutil.rmtree(tam2, ignore_errors=True)

    # E25 自检进程禁止写字节码（否则 D4/平台预检会失败）
    check("E25 自检不写 __pycache__", bool(sys.dont_write_bytecode),
          f"sys.dont_write_bytecode={sys.dont_write_bytecode}")

    # E26 无表头 UCI .data（Iris 5 / Wine 14 / Concrete 9）：保留全部行并合成列名；带表头不变
    e26 = os.path.join(inj, "headerless")
    iris_rows = [
        f"{5.0 + i * 0.01:.2f},{3.0 + (i % 5) * 0.1:.2f},1.4,0.2,"
        f"{'Iris-setosa' if i < 15 else ('Iris-versicolor' if i < 30 else 'Iris-virginica')}"
        for i in range(45)]
    p_iris = os.path.join(e26, "bezdekIris.data")
    write_text(p_iris, "\n".join(iris_rows) + "\n")
    t_iris = mda_io.read_delimited(p_iris)
    wine_rows = [
        f"{(i % 3) + 1},{13.0 + (i % 4) * 0.1:.2f},1.5,2.4,15.6,100,2.8,3.0,"
        f"0.28,2.2,5.0,1.0,3.2,{1000 + i}"
        for i in range(30)]
    p_wine = os.path.join(e26, "wine.data")
    write_text(p_wine, "\n".join(wine_rows) + "\n")
    t_wine = mda_io.read_delimited(p_wine)
    ages = [1, 3, 7, 14, 28, 56, 90, 100, 180, 270, 360, 365]
    conc_rows = [
        f"{300 + i},0,0,{160 + i % 20},3.0,1000,700,{ages[i % len(ages)]},{20 + i * 0.7:.2f}"
        for i in range(30)]
    p_conc = os.path.join(e26, "concrete.data")
    write_text(p_conc, "\n".join(conc_rows) + "\n")
    t_conc = mda_io.read_delimited(p_conc)
    p_headed = os.path.join(e26, "headed.csv")
    write_text(p_headed, "sepal_length,sepal_width,species\n5.0,3.4,setosa\n4.9,3.0,setosa\n")
    t_headed = mda_io.read_delimited(p_headed)
    ok26 = (t_iris.n_rows == 45 and t_iris.names() == mda_io.UCI_IRIS_COLUMNS
            and t_wine.n_rows == 30 and t_wine.names() == mda_io.UCI_WINE_COLUMNS
            and t_conc.n_rows == 30 and t_conc.names() == mda_io.UCI_CONCRETE_COLUMNS
            and t_headed.n_rows == 2
            and t_headed.names() == ["sepal_length", "sepal_width", "species"])
    check("E26 无表头 .data 保留全部行并合成列名", ok26,
          f"iris={t_iris.n_rows}行/{t_iris.names()[:2]}…；wine={t_wine.n_rows}行/首列={t_wine.names()[0]}；"
          f"concrete={t_conc.n_rows}行/末列={t_conc.names()[-1]}；headed={t_headed.n_rows}行")

    # E27 SQLite 自动选表：notes(1 行) vs wine(数值列多、行多) → wine；显式 table/query 仍优先
    e27 = os.path.join(inj, "sqlite_select")
    os.makedirs(e27, exist_ok=True)
    db27 = os.path.join(e27, "wine.sqlite")
    if os.path.exists(db27):
        os.remove(db27)
    conn = sqlite3.connect(db27)
    try:
        conn.execute("CREATE TABLE notes (k TEXT, v TEXT)")
        conn.execute("INSERT INTO notes VALUES ('dataset', 'uci')")
        conn.execute('CREATE TABLE wine ("class" INT, "alcohol" REAL, "flavanoids" REAL)')
        for i in range(24):
            conn.execute("INSERT INTO wine VALUES (?,?,?)",
                         ((i % 3) + 1, 12.0 + i * 0.1, 2.0 + (i % 5) * 0.1))
        conn.commit()
    finally:
        conn.close()
    t27 = mda_io.read_sqlite(db27)
    sel27 = (t27.sqlite_meta or {}).get("table_selection") or {}
    t27b = mda_io.read_sqlite(db27, table="notes")
    t27c = mda_io.read_sqlite(db27, query="SELECT class, alcohol FROM wine WHERE class = 1")
    ok27 = (t27.sqlite_meta.get("target") == "wine" and t27.n_rows == 24
            and sel27.get("strategy") == "scored" and "notes" in (sel27.get("reason") or "")
            and t27b.sqlite_meta.get("target") == "notes"
            and t27c.sqlite_meta.get("target") == "query" and t27c.n_rows == 8)
    check("E27 SQLite 自动选表跳过 notes、显式优先", ok27,
          f"自动选={t27.sqlite_meta.get('target')} rows={t27.n_rows} "
          f"strategy={sel27.get('strategy')}；显式 table={t27b.sqlite_meta.get('target')}；"
          f"query rows={t27c.n_rows}")

    # E28 Wine/Iris/Concrete 英文与中文任务字符串：focus 与计划（目标/分组）正确
    ti28 = mda_io.read_delimited(os.path.join(root, "iris_like", "input", "iris.csv"))
    tw28 = mda_io.read_sqlite(os.path.join(root, "wine_like", "input", "wine.sqlite"),
                              table="wine")
    tc28 = mda_io.read_delimited(os.path.join(root, "concrete_like", "input", "concrete.csv"))
    p_iris_en = mda_schema.infer_analysis_plan(
        ti28, task_text="Compare petal length across species and report differences.")
    p_iris_zh = mda_schema.infer_analysis_plan(
        ti28, task_text="比较三个物种在花瓣长度上的差异。")
    p_wine_en = mda_schema.infer_analysis_plan(
        tw28, task_text="Compare alcohol and flavanoids across class.")
    p_wine_zh = mda_schema.infer_analysis_plan(
        tw28, task_text="从 wine 表读取数据，比较三个 cultivar 类别在 alcohol 与 flavanoids 上的差异。")
    p_wine_def = mda_schema.infer_analysis_plan(tw28)
    p_conc_en = mda_schema.infer_analysis_plan(
        tc28, task_text="Analyze compressive strength with cement and age.")
    p_conc_zh = mda_schema.infer_analysis_plan(
        tc28, task_text="分析混凝土配合比与抗压强度的关系。")
    p_exp = mda_schema.infer_analysis_plan(
        ti28, declared_target="petal_width", declared_groups=["species"],
        task_text="petal length across species")
    f_iris_en = mda_schema.focus_columns("Compare petal length across species", ti28)
    f_wine_zh = mda_schema.focus_columns(
        "比较三个 cultivar 类别在 alcohol 与 flavanoids 上的差异", tw28)
    ok28 = (
        "petal_length" in f_iris_en and "species" in f_iris_en
        and "class" in f_wine_zh and "alcohol" in f_wine_zh and "flavanoids" in f_wine_zh
        and p_iris_en["target"] == "petal_length" and p_iris_en["groups"] == ["species"]
        and p_iris_zh["target"] == "petal_length" and p_iris_zh["groups"] == ["species"]
        and p_wine_en["target"] == "alcohol" and p_wine_en["groups"] == ["class"]
        and p_wine_zh["target"] == "alcohol" and p_wine_zh["groups"] == ["class"]
        and p_wine_def["groups"] == ["class"] and p_wine_def["target"] != "class"
        and p_conc_en["target"] == "compressive_strength"
        and p_conc_zh["target"] == "compressive_strength"
        and p_exp["target"] == "petal_width" and p_exp["target_method"] == "declared"
        and p_exp["groups"] == ["species"])
    check("E28 Wine/Iris/Concrete 任务解析（英/中）", ok28,
          f"iris EN={p_iris_en['target']}/{p_iris_en['groups']}，ZH={p_iris_zh['target']}/{p_iris_zh['groups']}；"
          f"wine EN={p_wine_en['target']}/{p_wine_en['groups']}，ZH={p_wine_zh['target']}/{p_wine_zh['groups']}，"
          f"默认={p_wine_def['target']}/{p_wine_def['groups']}；concrete={p_conc_en['target']}/{p_conc_zh['target']}；"
          f"显式保留={p_exp['target']}/{p_exp['groups']}")

    # E29 sources 根字段 + 契约别名 + data 字典字符串值 + readme/notes 跳过
    csv29 = "a,b\n" + "\n".join(f"{i},{i * 2}" for i in range(1, 21)) + "\n"
    d29, res29 = mk("sources_alias",
                    {"case_id": "src-alias",
                     "data": {"t.csv": "primary"},
                     "output_contract": ["sources", "cleaned_data", "stats", "charts",
                                         "output_files", "artifacts", "quality_report",
                                         "status", "summary"]},
                    {"t.csv": csv29, "README.txt": "readme noise\n",
                     "notes.json": '{"note": "meta"}\n'})
    rj29 = res29["result"]
    c29 = rj29["contract"]
    ds_paths = [os.path.basename(x["path"]) for x in rj29["datasets"]]
    ok29 = (ds_paths == ["t.csv"]
            and isinstance(rj29.get("sources"), list) and len(rj29["sources"]) == 1
            and rj29["sources"][0].get("rows") == 20
            and bool(rj29["sources"][0].get("sha256"))
            and not c29["unresolved"]
            and isinstance(c29["fields"].get("sources"), list)
            and isinstance(c29["fields"].get("cleaned_data"), dict)
            and isinstance(c29["fields"].get("stats"), dict)
            and isinstance(c29["fields"].get("charts"), list)
            and isinstance(c29["fields"].get("output_files"), list)
            and bool(c29["fields"].get("output_files"))
            and isinstance(c29["fields"].get("artifacts"), list)
            and isinstance(c29["fields"].get("quality_report"), dict)
            and rj29.get("status") == "ok")
    check("E29 sources 根字段与契约别名", ok29,
          f"datasets={ds_paths}；sources={len(rj29.get('sources') or [])}；"
          f"resolved={c29['resolved']}；unresolved={c29['unresolved']}")

    # E30 图表排除分组/数值编码类别列（class），并给出图表角色
    p30 = os.path.join(inj, "charts_role", "wine.csv")
    csv30 = "class,alcohol,malic_acid,ash,flavanoids\n" + "\n".join(
        f"{(i % 3) + 1},{12 + i * 0.1:.1f},{1 + (i % 4) * 0.2:.1f},"
        f"{2 + (i % 3) * 0.1:.1f},{2 + (i % 5) * 0.1:.1f}" for i in range(30)) + "\n"
    write_text(p30, csv30)
    t30 = mda_io.read_delimited(p30)
    specs30 = mda_viz.select_charts(t30, {"target": "alcohol", "groups": ["class"]},
                                    t30.numeric_columns(), ["class"])
    ids30 = [s["chart_id"] for s in specs30]
    heat30 = next((s for s in specs30 if s["type"] == "heatmap_corr"), None)
    roles30 = {s.get("role") for s in specs30}
    ok30 = (any(i == "hist__alcohol" for i in ids30)
            and not any(i == "hist__class" for i in ids30)
            and not any(i.startswith("scatter__class") for i in ids30)
            and not any(i.startswith("box__class") for i in ids30)
            and any(i == "bar__class" for i in ids30)
            and heat30 is not None and "class" not in heat30["params"]["columns"]
            and {"target_distribution", "group_comparison", "correlation_overview",
                 "group_composition", "relationship_with_target"} <= roles30)
    check("E30 图表排除分组/编码列并带角色", ok30,
          f"charts={ids30}；heatmap列={heat30['params']['columns'] if heat30 else None}；"
          f"roles={sorted(x for x in roles30 if x)}")

    # E31 端到端 Wine SQLite：默认分组 class、target 非 class、无 class 连续图、sources 记录选表
    wine_rj = load_json(os.path.join(root, "_out", "wine_like", "result.json"))
    fig_ids31 = [f["chart_id"] for f in wine_rj["figures"]]
    ok31 = (wine_rj["status"] == "ok"
            and wine_rj["analysis_goal"]["groups"] == ["class"]
            and wine_rj["analysis_goal"]["target"] != "class"
            and all(i != "hist__class" and not i.startswith("scatter__class")
                    for i in fig_ids31)
            and any(i == "bar__class" for i in fig_ids31)
            and wine_rj["sources"][0].get("sqlite", {}).get("selected_table") == "wine")
    check("E31 端到端 Wine SQLite 分组与选表", ok31,
          f"status={wine_rj['status']} target={wine_rj['analysis_goal']['target']} "
          f"groups={wine_rj['analysis_goal']['groups']} figs={fig_ids31[:5]}… "
          f"selected={wine_rj['sources'][0].get('sqlite', {}).get('selected_table')}")

    # E32 原始快照：output/evidence/inputs/ 必须有原始输入字节，逐字节哈希与源一致，
    # 并在 result.json（input/evidence/raw_snapshot/sources）与 manifest 中可定位。
    import hashlib as _hl32
    demo_out32 = os.path.join(root, "_out", "demo")
    demo_rj32 = load_json(os.path.join(demo_out32, "result.json"))
    rs32 = demo_rj32.get("raw_snapshot") or {}
    snaps32 = rs32.get("files") or []
    bad32 = []
    for s in snaps32:
        rel = s.get("snapshot")
        snap_path = os.path.join(demo_out32, rel) if rel else ""
        src_path = s.get("source") or ""
        if (s.get("error") or not rel or not os.path.isfile(snap_path)
                or not os.path.isfile(src_path)):
            bad32.append({"snapshot": rel, "why": "missing"})
            continue
        h_snap = _hl32.sha256(open(snap_path, "rb").read()).hexdigest()
        h_src = _hl32.sha256(open(src_path, "rb").read()).hexdigest()
        if h_snap != h_src or h_snap != s.get("sha256") or not s.get("matches_source"):
            bad32.append({"snapshot": rel, "why": "sha_mismatch"})
    man32 = load_json(os.path.join(demo_out32, "evidence", "manifest.json"))
    src_snap32 = [(x.get("snapshot"), x.get("snapshot_sha256"))
                  for x in (demo_rj32.get("sources") or [])]
    ev_snap32 = demo_rj32.get("evidence", {}).get("input_snapshots") or []
    ok32 = (bool(snaps32) and not bad32
            and rs32.get("dir") == "evidence/inputs"
            and rs32.get("all_match_source") is True
            and len(man32.get("input_snapshots") or []) == len(snaps32)
            and len(ev_snap32) == len(snaps32)
            and all(x[0] and x[1] for x in src_snap32)
            and any((x.get("original_name") == "measurements.csv") for x in snaps32))
    check("E32 原始快照逐字节落盘并可定位", ok32,
          f"snapshots={len(snaps32)} bad={bad32} dir={rs32.get('dir')} "
          f"manifest={len(man32.get('input_snapshots') or [])} "
          f"source_refs={len(src_snap32)}")

    # E33 显式声明的 task_data.csv 不再被说明文件过滤跳过
    csv33 = "sepal_length,sepal_width,petal_length,petal_width,species\n" + "\n".join(
        f"{4.5 + (i % 10) * 0.1:.1f},{3.0 + (i % 5) * 0.1:.1f},"
        f"{1.0 + (i % 2) * 2.0 + (i % 7) * 0.05:.2f},{0.2 + (i % 3) * 0.1:.1f},"
        f"{'setosa' if i % 2 == 0 else 'versicolor'}" for i in range(150)) + "\n"
    d33, res33 = mk("declared_docname_33",
                    {"case_id": "decl-doc",
                     "datasets": [{"path": "task_data.csv", "target": "petal_length",
                                   "group_by": "species"}],
                     "output_contract": ["status", "cleaned_table", "statistics",
                                         "figures", "report", "evidence"]},
                    {"task_data.csv": csv33,
                     "task.md": "Compare petal_length across species in task_data.csv."})
    rj33 = res33["result"]
    ok33 = (rj33["status"] == "ok"
            and rj33["row_counts"]["output_rows"] == 150
            and res33["verification"].get("ok") is True
            and any(os.path.basename(x.get("path", "")) == "task_data.csv"
                    for x in rj33.get("datasets") or [])
            and not any("跳过说明" in w for w in (rj33.get("input", {}).get("warnings") or [])))
    check("E33 显式声明的 task_data.csv 不被当说明文件跳过", ok33,
          f"status={rj33['status']} rows={rj33['row_counts']['output_rows']} "
          f"verify={res33['verification'].get('ok')} "
          f"datasets={[os.path.basename(x.get('path', '')) for x in rj33.get('datasets') or []]}")

    # E34 快照目录不可用：软未核（not_verified）不把 ok 拉成 partial
    base34 = os.path.join(inj, "snapshot_collision_34")
    in34 = os.path.join(base34, "input")
    out34 = os.path.join(base34, "out")
    write_text(os.path.join(in34, "case.json"),
               json.dumps({"case_id": "snap-unavail",
                           "datasets": [{"path": "t.csv", "target": "a"}],
                           "output_contract": ["status", "statistics", "report"]},
                          ensure_ascii=False))
    write_text(os.path.join(in34, "task.md"), "Analyze a in t.csv.")
    write_text(os.path.join(in34, "t.csv"),
               "a,b,g\n" + "\n".join(f"{i},{i * 2},{'X' if i % 2 else 'Y'}"
                                     for i in range(1, 31)) + "\n")
    os.makedirs(os.path.join(out34, "evidence"), exist_ok=True)
    write_text(os.path.join(out34, "evidence", "inputs"), "block this snapshot dir\n")
    res34 = run_analysis.run(in34, out34, os.path.join(base34, "work"))
    rj34 = res34["result"]
    rs34 = rj34.get("raw_snapshot") or {}
    v34 = mda_verify.verify(out34)
    v8_34 = next((c for c in (rj34.get("checks") or [])
                  if c.get("check", "").startswith("V8")), {})
    anom34 = [(a.get("type"), a.get("severity")) for a in (rj34.get("anomalies") or [])]
    ok34 = (rj34["status"] == "ok"
            and res34["verification"].get("ok") is True
            and v34.get("ok") is True
            and rs34.get("verification") == "not_verified"
            and rs34.get("n_files") == 0
            and rs34.get("all_match_source") is False
            and "soft" in str(rs34.get("note", ""))
            and v8_34.get("status") == "skip"
            and ("input_snapshot_unavailable", "informational") in anom34
            and not any(t == "input_snapshot_failed" for t, _ in anom34)
            and rj34.get("uncertainty", {}).get("snapshot_verification") == "not_verified")
    check("E34 快照未产出按 soft 未核处理", ok34,
          f"status={rj34['status']} verify={res34['verification'].get('ok')} "
          f"direct_verify={v34.get('ok')} raw_snapshot={rs34.get('verification')}/{rs34.get('n_files')} "
          f"V8={v8_34.get('status')} anomalies={anom34}")

    # E35 复制后篡改快照仍 hard fail（V8 + partial）
    orig_snap35 = run_analysis.mda_manifest.snapshot_inputs

    def tamper_snap35(paths, output_dir, *args, **kwargs):
        recs = orig_snap35(paths, output_dir, *args, **kwargs)
        for r in recs:
            if r.get("snapshot"):
                p = os.path.join(output_dir, *r["snapshot"].split("/"))
                with open(p, "ab") as fh:
                    fh.write(b"\n# tampered after copy\n")
                break
        return recs

    base35 = os.path.join(inj, "snapshot_tamper_35")
    in35, out35 = os.path.join(base35, "input"), os.path.join(base35, "out")
    write_text(os.path.join(in35, "case.json"),
               json.dumps({"case_id": "snap-tamper",
                           "datasets": [{"path": "t.csv", "target": "a"}]},
                          ensure_ascii=False))
    write_text(os.path.join(in35, "task.md"), "Analyze a in t.csv.")
    write_text(os.path.join(in35, "t.csv"),
               "a,b,g\n" + "\n".join(f"{i},{i * 2},{'X' if i % 2 else 'Y'}"
                                     for i in range(1, 31)) + "\n")
    run_analysis.mda_manifest.snapshot_inputs = tamper_snap35
    try:
        res35 = run_analysis.run(in35, out35, os.path.join(base35, "work"))
    finally:
        run_analysis.mda_manifest.snapshot_inputs = orig_snap35
    rj35 = res35["result"]
    v35 = res35["verification"]
    failed35 = [c["check"] for c in (v35.get("checks") or []) if c.get("status") == "fail"]
    ok35 = (rj35["status"] == "partial" and v35.get("ok") is False
            and any(c.startswith("V8") for c in failed35)
            and (rj35.get("raw_snapshot") or {}).get("verification") == "failed")
    check("E35 快照篡改仍 hard fail 并降 partial", ok35,
          f"status={rj35['status']} verify={v35.get('ok')} failed={failed35} "
          f"raw_snapshot={(rj35.get('raw_snapshot') or {}).get('verification')}")

    # E36 result.json.figures[] 真正带 role（48e774d 的 role 不再被 finalize 丢掉）
    figs36 = load_json(os.path.join(demo_out, "result.json")).get("figures") or []
    ok36 = bool(figs36) and all(f.get("role") for f in figs36)
    check("E36 result.json.figures[] 带角色", ok36,
          f"figures={len(figs36)} roles={[f.get('role') for f in figs36][:5]}")

    # E37 复制后源变化：V8 交叉核对 manifest.inputs.sha256 == snapshot_sha256，关闭假绿
    orig_snap37 = run_analysis.mda_manifest.snapshot_inputs

    def changed_source37(paths, output_dir, *args, **kwargs):
        recs = orig_snap37(paths, output_dir, *args, **kwargs)
        for r in recs:
            if r.get("snapshot") and str(r.get("source", "")).endswith("t.csv"):
                with open(r["source"], "ab") as fh:
                    fh.write(b"\n# source changed after copy\n")
                break
        return recs

    base37 = os.path.join(inj, "source_change_37")
    in37, out37 = os.path.join(base37, "input"), os.path.join(base37, "out")
    write_text(os.path.join(in37, "case.json"),
               json.dumps({"case_id": "source-change",
                           "datasets": [{"path": "t.csv", "target": "a"}]},
                          ensure_ascii=False))
    write_text(os.path.join(in37, "task.md"), "Analyze a in t.csv.")
    write_text(os.path.join(in37, "t.csv"),
               "a,b,g\n" + "\n".join(f"{i},{i * 2},{'X' if i % 2 else 'Y'}"
                                     for i in range(1, 31)) + "\n")
    run_analysis.mda_manifest.snapshot_inputs = changed_source37
    try:
        res37 = run_analysis.run(in37, out37, os.path.join(base37, "work"))
    finally:
        run_analysis.mda_manifest.snapshot_inputs = orig_snap37
    rj37 = res37["result"]
    v37 = res37["verification"]
    failed37 = [c["check"] for c in (v37.get("checks") or []) if c.get("status") == "fail"]
    man37 = load_json(os.path.join(out37, "evidence", "manifest.json"))
    cross37 = [i for i in (man37.get("inputs") or [])
               if i.get("snapshot_sha256") and i.get("sha256") != i.get("snapshot_sha256")]
    ok37 = (rj37["status"] == "partial" and v37.get("ok") is False
            and any(c.startswith("V8") for c in failed37) and bool(cross37))
    check("E37 复制后源变化被 V8 交叉核对抓住", ok37,
          f"status={rj37['status']} verify={v37.get('ok')} failed={failed37} "
          f"cross_bad={[(os.path.basename(i.get('path', '')), i.get('sha256') != i.get('snapshot_sha256')) for i in cross37]}")


# --------------------------------------------------------------------------- #
# D. 包体
# --------------------------------------------------------------------------- #
TEXT_EXT = {".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".csv", ".tex", ".py",
            ".sh", ".js", ".html", ".css", ".svg"}
BINARY_FORBIDDEN = {".pdf", ".docx", ".pptx", ".png", ".jpg", ".jpeg", ".xlsx",
                    ".xls", ".zip", ".gz"}


def group_d() -> None:
    print("\n[D] 包体")
    files, total, big, bad_ext, pycache = [], 0, [], [], []
    for root, dirs, names in os.walk(PKG):
        if "__pycache__" in dirs:
            pycache.append(os.path.join(root, "__pycache__"))
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for fn in names:
            p = os.path.join(root, fn)
            size = os.path.getsize(p)
            rel = os.path.relpath(p, PKG).replace("\\", "/")
            files.append(rel)
            total += size
            if size > 500 * 1024:
                big.append(f"{rel}({size // 1024}KB)")
            ext = os.path.splitext(fn)[1].lower()
            if ext in BINARY_FORBIDDEN:
                bad_ext.append(rel)
            elif ext not in TEXT_EXT and fn != "LICENSE":
                # 未登记扩展名：检查是否可解码为 UTF-8 文本
                try:
                    open(p, "rb").read().decode("utf-8")
                except (UnicodeDecodeError, OSError):
                    bad_ext.append(rel + "(非 UTF-8 文本)")
    check("D1 文件数 ≤ 50", len(files) <= 50, f"实际 {len(files)} 个文件")
    check("D2 单文件 ≤ 500KB", not big, f"超限 {big}" if big else "无超限文件")
    check("D3 总计 ≤ 2MB", total <= 2 * 1024 * 1024, f"总计 {total / 1024:.1f} KB")
    check("D4 纯文本且无 __pycache__", not bad_ext and not pycache,
          f"非法文件={bad_ext}；__pycache__={pycache}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="保留临时产物")
    ap.add_argument("--workdir", default="")
    ap.add_argument("--data-dir", default="",
                    help="真实 UCI 案例目录（可选；当前自检不自动消费该目录，仅供人工对照，见 README）")
    ap.add_argument("--report", default="")
    args = ap.parse_args()
    root = args.workdir or tempfile.mkdtemp(prefix="mda_selftest_")
    os.makedirs(root, exist_ok=True)
    t0 = time.time()
    print(f"mda selftest 工作目录: {root}")
    if args.data_dir:
        print(f"[提示] --data-dir={args.data_dir}：真实数据复跑请对照 README 手动执行；"
              "本自检默认走合成同结构数据")
    group_a(root)
    group_b(root)
    group_c(root)
    group_e(root)
    group_d()
    n_pass = sum(1 for c in CHECKS if c["status"] == "pass")
    n_fail = sum(1 for c in CHECKS if c["status"] == "fail")
    n_skip = sum(1 for c in CHECKS if c["status"] == "skip")
    print(f"\n共 {len(CHECKS)} 项：通过 {n_pass}，失败 {n_fail}，跳过 {n_skip}；"
          f"耗时 {time.time() - t0:.1f}s")
    if args.report:
        write_text(args.report, json.dumps(
            {"n_checks": len(CHECKS), "n_pass": n_pass, "n_fail": n_fail,
             "n_skip": n_skip, "seconds": round(time.time() - t0, 2),
             "workdir": root, "checks": CHECKS}, ensure_ascii=False, indent=1))
    if not args.keep and not args.workdir:
        shutil.rmtree(root, ignore_errors=True)
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

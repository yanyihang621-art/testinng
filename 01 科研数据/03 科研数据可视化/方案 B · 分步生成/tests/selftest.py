#!/usr/bin/env python3
"""tests/selftest.py —— 一键自检：真跑「预处理 → 出图 → 核验 → 组装」，并用**故意做错的输入**
证明核验会真的失败，而不是恒 pass。

用法：
    python tests/selftest.py [--json tests/selftest-report.json]

分组：
  A 预处理（读数据/剖面/单位证据/图型提议/问题清单）
  B 正常路径（整链 rc=0，status=ok，合同字段真镜像）
  C 元素级负向注入（改 drawn.json：柱高/误差线/箱统计/相关矩阵/文本 → 必须被抓）
  D spec 负向注入（饼图/截断基线/假单位/假图注数字/无序分类折线 → 必须被抓；
                   截断但声明理由 → 必须放行）
  E 降级路径（缺 case.json / 空表 / 缺中间产物 / 不存在的输出目录 / 坏字节文件）
  F 字形与版式（缺字形的字符 → 必须被抓；连写符号 → 必须被抓；标签挤压 → 必须被抓）
  G 诚实性（每条检查都有 measured；图注只有一个来源；报告与产物一致）
  H 覆盖率（检查项清单与声明一致，防"悄悄少发一条硬检查"）
  I 回归（第一轮修复：分隔符/表头/无表头目录、任务感知的目标与分组、
            热图矢量与尺寸、合同写法归一与 caseId/根值镜像）
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PREP = os.path.join(ROOT, "scripts", "viz_prep.py")
REND = os.path.join(ROOT, "scripts", "viz_render.py")
CHK = os.path.join(ROOT, "scripts", "viz_check.py")
ASM = os.path.join(ROOT, "scripts", "viz_assemble.py")
MAKESPEC = os.path.join(ROOT, "examples", "make_specs.py")
DEMO = os.path.join(ROOT, "examples", "demo")
WIDE = os.path.join(ROOT, "examples", "wide")
ENV = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")

checks = []


def add(name, ok, detail=""):
    checks.append({"check": name, "status": "pass" if ok else "fail",
                   "detail": str(detail)[:400]})


def run(args, timeout=180):
    p = subprocess.run([sys.executable] + args, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=ENV,
                       cwd=ROOT, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def last_json(s):
    try:
        return json.loads((s or "").strip().splitlines()[-1])
    except Exception:
        return {}


def fresh(prefix):
    return tempfile.mkdtemp(prefix=prefix)


def jload(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def jdump(p, obj):
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def chain(in_dir, spec=None, tags=(), case_path=None, out_dir=None, no_assemble=False):
    """跑一条完整链，返回 (rc_dict, work, out, ctx)。"""
    work = fresh("vz-w-")
    out = out_dir or fresh("vz-o-")
    rc = {}
    rc0, so, se = run([PREP, "--input", in_dir, "--out", work])
    rc["prep"] = (rc0, last_json(so), se)
    if spec:
        jdump(os.path.join(work, "spec.json"), spec)
    rc1, so1, se1 = run([REND, "--work", work, "--out", out])
    rc["render"] = (rc1, last_json(so1), se1)
    rc2, so2, se2 = run([CHK, "--work", work, "--out", out])
    rc["check"] = (rc2, last_json(so2), se2)
    if not no_assemble:
        rc3, so3, se3 = run([ASM, "--work", work, "--out", out,
                             "--case", case_path or os.path.join(in_dir, "case.json")])
        rc["assemble"] = (rc3, last_json(so3), se3)
    res = jload(os.path.join(out, "result.json"), {})
    ver = jload(os.path.join(out, "verification.json"), {})
    drawn = jload(os.path.join(work, "drawn.json"), {})
    plan = jload(os.path.join(work, "plan.json"), {})
    return rc, work, out, {"res": res, "ver": ver, "drawn": drawn, "plan": plan}


def failed_names(ver):
    return set(ver.get("failed_hard") or []) | set(ver.get("failed_soft") or [])


def mk_csv(dirpath, name, text):
    os.makedirs(dirpath, exist_ok=True)
    with open(os.path.join(dirpath, name), "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    args = ap.parse_args()

    # ================= A 预处理 =================
    workA = fresh("vzA-")
    rcA, soA, seA = run([PREP, "--input", DEMO, "--out", workA])
    planA = jload(os.path.join(workA, "plan.json"), {})
    add("A1 prep 正常路径 rc=0", rcA == 0, f"rc={rcA} {last_json(soA)}")
    add("A2 读到 45 行 5 列", planA.get("data", {}).get("n_rows") == 45 and
        planA.get("data", {}).get("n_cols") == 5,
        f"rows={planA.get('data', {}).get('n_rows')} cols={planA.get('data', {}).get('n_cols')}")
    add("A3 读到 task.md 并记 sha256", bool(planA.get("task", {}).get("found")) and
        bool(planA.get("task", {}).get("sha256")),
        f"path={planA.get('task', {}).get('path')} chars={planA.get('task', {}).get('chars')}")
    add("A4 目标识别为 compare（来自 task.md）",
        planA.get("task", {}).get("goal") == "compare" and
        planA.get("task", {}).get("goal_source") == "task.md",
        f"goal={planA.get('task', {}).get('goal')} src={planA.get('task', {}).get('goal_source')}")
    add("A5 图型提议 = bar 且给了被拒备选", planA.get("chart_proposal", {}).get("chart") == "bar"
        and len(planA.get("chart_proposal", {}).get("rejected") or []) >= 1,
        f"chart={planA.get('chart_proposal', {}).get('chart')}")
    forb = [f["chart"] for f in (planA.get("chart_proposal", {}).get("forbidden") or [])]
    add("A6 饼图被列为禁止图型", "pie" in forb, f"forbidden={forb}")
    units = (planA.get("units") or {}).get("per_column") or {}
    add("A7 单位证据取自列名括号（MPa/day/kg/m³）",
        units.get("strength (MPa)") == "MPa" and units.get("curing (day)") == "day"
        and "kg/m" in str(units.get("cement_content (kg/m^3)")),
        f"units={units}")
    issues = (planA.get("quality") or {}).get("issues") or []
    kinds = {i["kind"] for i in issues}
    add("A8 问题清单覆盖缺失列与常数列", "missing" in kinds and "constant_column" in kinds,
        f"kinds={sorted(kinds)}")
    colsA = planA.get("data", {}).get("columns") or []
    batch = next((c for c in colsA if c["name"] == "batch"), None)
    add("A9 整数批次号被判为 identifier（不当测量量）",
        batch is not None and batch["role"] == "identifier",
        f"batch.role={batch and batch['role']}")
    # 宽表：分隔符嗅探必须按更宽的解析胜出
    workW = fresh("vzW-")
    rcW, soW, _ = run([PREP, "--input", WIDE, "--out", workW])
    planW = jload(os.path.join(workW, "plan.json"), {})
    add("A10 含逗号的 CSV 不被误判成单列（宽度优先）",
        planW.get("data", {}).get("n_cols") == 7 and
        planW.get("data", {}).get("notation", {}).get("delimiter") == "comma",
        f"cols={planW.get('data', {}).get('n_cols')} "
        f"delim={planW.get('data', {}).get('notation', {}).get('delimiter')}")
    add("A11 列名像某公开数据集但行数不符 → 不借它的量纲登记",
        planW.get("provenance", {}).get("dataset_family") == "wine" and
        planW.get("provenance", {}).get("row_count_match") is False and
        planW.get("units", {}).get("family_units_used") is False,
        f"family={planW.get('provenance', {}).get('dataset_family')} "
        f"match={planW.get('provenance', {}).get('row_count_match')} "
        f"used={planW.get('units', {}).get('family_units_used')}")
    add("A12 行数不符时 units 声明为空（不凭空给单位）",
        not (planW.get("units", {}).get("per_column") or {}),
        f"units={planW.get('units', {}).get('per_column')}")

    # ================= B 正常路径 =================
    rcB, workB, outB, ctxB = chain(DEMO)
    add("B1 整链四步 rc 全 0",
        all(rcB[k][0] == 0 for k in ("prep", "render", "check", "assemble")),
        {k: rcB[k][0] for k in ("prep", "render", "check", "assemble")})
    add("B2 status=ok 且无硬伤无软伤",
        ctxB["res"].get("status") == "ok" and not ctxB["ver"].get("failed_hard")
        and not ctxB["ver"].get("failed_soft"),
        f"status={ctxB['res'].get('status')} ver={ctxB['ver'].get('status')}")
    add("B3 三个格式的图真的生成且字节 > 0",
        all(os.path.exists(os.path.join(outB, f"figure.{f}")) and
            os.path.getsize(os.path.join(outB, f"figure.{f}")) > 0
            for f in ("svg", "pdf", "png")),
        {f: os.path.getsize(os.path.join(outB, f"figure.{f}"))
         for f in ("svg", "pdf", "png") if os.path.exists(os.path.join(outB, f"figure.{f}"))})
    cfv = ctxB["res"].get("contract_field_values") or {}
    add("B4 合同六个字段全部填了**内容**（不是文件名/null）",
        len(cfv) == 6 and all(v not in (None, "") for v in cfv.values()),
        f"fields={sorted(cfv)}")
    # ★ 契约面要求：每个 output_contract 字段都要能**在根层读到**。
    #   旧实现只塞进 contract_field_values，根层看不到 —— 对评测方等于没交。
    contract_names = [c.get("field") for c in (ctxB["res"].get("contract_fields") or [])]
    not_at_root = [k for k in contract_names if k not in ctxB["res"]]
    add("B4b output_contract 的每个字段都镜像到了 result.json **根层**",
        contract_names and not not_at_root,
        f"contract={contract_names} not_at_root={not_at_root}")
    add("B5 result.json 根上有 case_id",
        ctxB["res"].get("case_id") == "demo-synthetic-01",
        f"case_id={ctxB['res'].get('case_id')}")
    md_txt = open(os.path.join(outB, "figure_caption.md"),
                  encoding="utf-8").read()
    m = re.search(r"# 图注\s*\n+(.+?)\n+##", md_txt, re.S)
    md_body = m.group(1).strip() if m else ""
    capB = ctxB["drawn"].get("caption") or ""
    renB = jload(os.path.join(workB, "render.json"), {}).get("caption") or ""
    resB_cap = ctxB["res"].get("caption") or ""
    diffs = [k for k, v in (("result", resB_cap), ("render", renB), ("md", md_body))
             if v != capB]
    add("B6 图注在 drawn/md/render/result 四处逐字一致（只有一个来源）",
        bool(capB) and not diffs,
        f"drawn={len(capB)} result={len(resB_cap)} render={len(renB)} md={len(md_body)} "
        f"不一致处={diffs}")
    add("B7 柱高等于数据复算值（独立实现）",
        next((it["result"] == "pass" for it in ctxB["ver"]["items"]
              if it["check"] == "bar_heights_recompute"), False),
        next((it["detail"] for it in ctxB["ver"]["items"]
              if it["check"] == "bar_heights_recompute"), ""))
    add("B8 误差线半长等于数据复算的 SD",
        next((it["result"] == "pass" for it in ctxB["ver"]["items"]
              if it["check"] == "errorbar_lengths_recompute"), False),
        next((it["detail"] for it in ctxB["ver"]["items"]
              if it["check"] == "errorbar_lengths_recompute"), ""))
    ink = next((it["measured"].get("ink_fraction") for it in ctxB["ver"]["items"]
                if it["check"] == "ink_in_axes"), None)
    add("B9 像素层：绘图区真有墨（非背景占比 > 0.3%）", ink is not None and ink > 0.003,
        f"ink_fraction={ink}")
    add("B10 PNG 分辨率 = 3.4in × 300dpi",
        next((it["measured"].get("png_px") for it in ctxB["ver"]["items"]
              if it["check"] == "png_resolution"), None) == [1020, 780],
        "1020×780")
    add("B11 PDF 里字体真的嵌入了（/FontFile* 计数 ≥ 1）",
        (next((it["measured"].get("fontfile_objects") for it in ctxB["ver"]["items"]
               if it["check"] == "pdf_fonts_embedded"), 0) or 0) >= 1, "pdf meta")
    add("B12 SVG 里文字仍是 <text>（没被转成路径）",
        (next((it["measured"].get("text_elements") for it in ctxB["ver"]["items"]
               if it["check"] == "svg_text_preserved"), 0) or 0) >= 1, "svg meta")

    # ================= C 元素级负向注入 =================
    # C 组用宽表：它同时有分类列与多变数值列，散点/箱线/热图三种口径都能落上去
    workC = fresh("vzC-")
    run([PREP, "--input", WIDE, "--out", workC])
    run([MAKESPEC, "--plan", os.path.join(workC, "plan.json"),
         "--out", os.path.join(workC, "specs")])
    specC = {f[:-5]: jload(os.path.join(workC, "specs", f))
             for f in os.listdir(os.path.join(workC, "specs")) if f.endswith(".json")}

    def tamper_case(name, mutate, expect_check, in_dir=WIDE, spec=None,
                    expect_status="blocked"):
        """把 drawn.json（或产物）改坏，看核验是否**指名**抓到。

        expect_status="blocked" → 硬伤（撒谎/没产物）；"partial"/"ok" → 只记 warning。
        """
        rc, work, out, ctx = chain(in_dir, spec=spec)
        if rc["render"][0] != 0:
            add(name, False, f"前置渲染失败：{rc['render'][1]}")
            return
        dp = os.path.join(work, "drawn.json")
        d = jload(dp)
        mutate(d, work, out)
        jdump(dp, d)
        rc2, so2, _ = run([CHK, "--work", work, "--out", out])
        ver = jload(os.path.join(out, "verification.json"), {})
        hit = expect_check in failed_names(ver)
        if expect_status == "blocked":
            ok = rc2 == 2 and hit
        else:
            ok = rc2 == 0 and hit and ver.get("status") == expect_status
        add(name, ok,
            f"rc={rc2} status={ver.get('status')} failed_hard={ver.get('failed_hard')} "
            f"advisories={ver.get('failed_soft')}")

    def mutate_bar(d, w, o):
        d["bars"][0]["height"] = d["bars"][0]["height"] + 5

    tamper_case("C1 柱高被改 5（假断言）→ bar_heights_recompute 必须失败",
                mutate_bar, "bar_heights_recompute", spec=specC.get("ok_bar"))

    def mutate_err(d, w, o):
        d["errorbars"][0]["half"] = d["errorbars"][0]["half"] + 1

    tamper_case("C2 误差线半长被改 1 → errorbar_lengths_recompute 必须失败",
                mutate_err, "errorbar_lengths_recompute", spec=specC.get("ok_bar"))

    def mutate_hist(d, w, o):
        d["hist"]["counts"][0] = d["hist"]["counts"][0] + 3

    tamper_case("C3 直方图箱计数被改 → hist_counts_recompute 必须失败",
                mutate_hist, "hist_counts_recompute", spec=specC.get("ok_hist"))

    def mutate_box(d, w, o):
        d["boxes"][0]["med"] = d["boxes"][0]["med"] + 3

    tamper_case("C4 箱线中位数被改 → box_stats_recompute 必须失败",
                mutate_box, "box_stats_recompute", spec=specC.get("ok_box"))

    def mutate_hm(d, w, o):
        for i, row in enumerate(d["heatmap"]["matrix"]):
            if i != 0 and row[0] is not None:
                row[0] = row[0] + 0.5
                break

    tamper_case("C5 相关矩阵一格被改 → heatmap_matrix_recompute 必须失败",
                mutate_hm, "heatmap_matrix_recompute", spec=specC.get("ok_heatmap"))

    def mutate_pts(d, w, o):
        d["points"][0]["x"][0] = d["points"][0]["x"][0] + 100

    tamper_case("C6 散点坐标被改 → scatter_coords_recompute 必须失败",
                mutate_pts, "scatter_coords_recompute", spec=specC.get("ok_scatter"))

    def _fake_caption(d, w, o):
        """只改图注里的数字，同时把 md 一起改（否则先撞上 caption_consistent 这条硬伤，
        就测不到 caption_numbers_traceable 这条 advisory）。"""
        cap = "柱高为均值，n = 987654，误差线为标准差（SD）。"
        d["caption"] = cap
        with open(os.path.join(o, "figure_caption.md"), "w", encoding="utf-8",
                  newline="\n") as f:
            f.write(f"# 图注\n\n{cap}\n\n## 拆开的图注要素\n\n- x\n")
        rp = os.path.join(w, "render.json")
        ren = jload(rp, {})
        ren["caption"] = cap
        jdump(rp, ren)

    tamper_case("C7 图注里的 n 被改成 987654 → caption_numbers_traceable（advisory，"
                "仍出图，降 partial）",
                _fake_caption, "caption_numbers_traceable", spec=specC.get("ok_bar"),
                expect_status="partial")
    tamper_case("C8 figure_caption.md 被单独改掉 → caption_consistent 必须失败（两个来源）",
                lambda d, w, o: open(os.path.join(o, "figure_caption.md"), "w",
                                     encoding="utf-8", newline="\n").write(
                    "# 图注\n\n另一句话，与 drawn.json 不一致。\n\n## 拆开的图注要素\n\n- x\n"),
                "caption_consistent", spec=specC.get("ok_bar"))
    tamper_case("C9 文本里塞进 U+FFFD 与连写符号 → text_sanity（advisory，仍出图）",
                lambda d, w, o: (d["texts"][0].__setitem__("text", "Mean strength \ufffd••"),
                                 d["texts"][0].__setitem__("bbox_px", [10, 10, 60, 30])),
                "text_sanity", spec=specC.get("ok_bar"), expect_status="partial")

    # ---- C11..C13：本版新增的三条硬检查，各自必须有"改一下就死"的注入。
    # 没有这三条，新检查有可能恒 pass —— 那正中"修 bug 顺手放松检测"的坑。
    def _forced_input(chart_name, extra=None, rows=None):
        d = fresh("vz-ti-")
        case = {"case_id": f"tamper-{chart_name}", "data_file": "d.csv",
                "chart": chart_name, "output_contract": {"caption": None}}
        if extra:
            case.update(extra)
        jdump(os.path.join(d, "case.json"), case)
        if rows:
            mk_csv(d, "d.csv", rows)
        else:
            for fn in ("data.csv", "task.md"):
                src = os.path.join(DEMO, fn)
                if os.path.exists(src):
                    shutil.copy(src, os.path.join(d, fn))
        return d

    def tamper_forced(name, chart_name, mutate, expect_check, extra=None, rows=None):
        d = _forced_input(chart_name, extra, rows)
        rc, work, out, ctx = chain(d, case_path=os.path.join(d, "case.json"))
        if rc["render"][0] != 0:
            add(name, False, f"前置渲染失败：{rc['render'][1]}")
            return
        dp = os.path.join(work, "drawn.json")
        dr = jload(dp)
        mutate(dr)
        jdump(dp, dr)
        rc2, _so2, _ = run([CHK, "--work", work, "--out", out])
        ver = jload(os.path.join(out, "verification.json"), {})
        add(name, rc2 == 2 and expect_check in (ver.get("failed_hard") or []),
            f"rc={rc2} failed_hard={ver.get('failed_hard')}")

    def _mut_pie(dr):
        w0 = dr["pie"]["wedges"][0]
        w0["arc_deg"] = w0["arc_deg"] * 0.5       # 角度不再与数值成比例

    tamper_forced("C11 饼图扇区角度被砍半 → pie_geometry_recompute 必须失败（硬）",
                  "pie", _mut_pie, "pie_geometry_recompute")

    def _mut_dual(dr):
        dr["lines2"][0]["y"][3] = dr["lines2"][0]["y"][3] + 7   # 右轴一个点被改

    tamper_forced("C12 双轴右轴一个点被改 → dual_axis_series_recompute 必须失败（硬）",
                  "dual_axis", _mut_dual, "dual_axis_series_recompute")

    # 堆叠需要两个组：现造一份 3 处理 × 2 批次 × 4 重复的小表
    stack_rows = ["process,strength (MPa),batch"]
    for lv in ("air", "steam", "std"):
        for b in ("A", "B"):
            for k in range(4):
                stack_rows.append(f"{lv},{40 + (3 if lv == 'steam' else 0) + (5 if b == 'B' else 0) + k},{b}")
    stack_rows = "\n".join(stack_rows) + "\n"

    def _mut_stack(dr):
        seg = next(b for b in dr["bars"] if (b.get("base") or 0) > 0)
        seg["base"] = seg["base"] + 2.5          # 底边不再等于前序段累计

    tamper_forced("C13 堆叠段底边被改 → stack_bases_recompute 必须失败（硬）",
                  "stacked_bar", _mut_stack, "stack_bases_recompute",
                  extra={"x_key": "process", "y_key": "strength (MPa)",
                         "group_key": "batch"},
                  rows=stack_rows)

    def mutate_colors(d, w, o):
        # 造一个"多系列"场景：按 x 的取值把条柱切成两个系列，再把颜色改成红/绿，
        # 绿盲下几乎同色 → colourblind_distinct 必须失败
        bars = d.get("bars") or []
        if len(bars) < 2:
            return
        d["bars"][0]["group"] = "A"
        d["bars"][1]["group"] = "B"
        d["groups"] = {"A": "#d62728", "B": "#2ca02c"}
        d["palette_name"] = "injected_red_green"
        d["palette"] = ["#d62728", "#2ca02c"]

    tamper_case("C10 系列色改成红/绿 → colourblind_distinct（advisory，仍出图）",
                mutate_colors, "colourblind_distinct", spec=specC.get("ok_bar"),
                expect_status="partial")

    # ================= D spec 负向注入 =================
    workD = fresh("vzD-")
    run([PREP, "--input", DEMO, "--out", workD])
    run([MAKESPEC, "--plan", os.path.join(workD, "plan.json"),
         "--out", os.path.join(workD, "specs")])
    specs = {f[:-5]: jload(os.path.join(workD, "specs", f))
             for f in os.listdir(os.path.join(workD, "specs")) if f.endswith(".json")}
    add("D0 示例 spec 生成成功（4 个正例 + 4 个负例）",
        len([k for k in specs if k.startswith("ok_")]) >= 4 and
        len([k for k in specs if k.startswith("neg_")]) >= 4, sorted(specs))

    rcD1, _, outD1, ctxD1 = chain(DEMO, spec=specs.get("neg_pie"))
    add("D1 选饼图 → **真出图**（rc=0）且图注写明角度精度劣势",
        rcD1["render"][0] == 0 and rcD1["check"][0] == 0 and
        os.path.exists(os.path.join(outD1, "figure.png")) and
        "饼图" in (ctxD1["drawn"].get("caption") or ""),
        f"rc={rcD1['render'][0]}/{rcD1['check'][0]} caption="
        f"{(ctxD1['drawn'].get('caption') or '')[:60]}")

    rcD2, _, _, ctxD2 = chain(DEMO, spec=specs.get("neg_truncated_baseline"))
    add("D2 柱图基线被截断且不写理由 → baseline_not_truncated 进 warnings，仍出图",
        rcD2["check"][0] == 0 and
        "baseline_not_truncated" in failed_names(ctxD2["ver"]) and
        ctxD2["ver"].get("status") == "partial",
        f"status={ctxD2['ver'].get('status')} advisories={ctxD2['ver'].get('failed_soft')}")

    rcD3, _, _, ctxD3 = chain(DEMO, spec=specs.get("ok_declared_truncation"))
    add("D3 截断但声明了理由 → 放行（不是一截断就死）",
        rcD3["check"][0] == 0 and
        "baseline_not_truncated" not in failed_names(ctxD3["ver"]),
        f"status={ctxD3['ver'].get('status')} failed={failed_names(ctxD3['ver'])}")

    rcD4, _, _, ctxD4 = chain(DEMO, spec=specs.get("neg_bogus_unit"))
    add("D4 凭空写来源没声明的单位 → units_scope_honest 进 warnings，仍出图",
        rcD4["check"][0] == 0 and
        "units_scope_honest" in failed_names(ctxD4["ver"]) and
        ctxD4["ver"].get("status") == "partial",
        f"status={ctxD4['ver'].get('status')} advisories={ctxD4['ver'].get('failed_soft')}")

    rcD5, _, _, ctxD5 = chain(DEMO, spec=specs.get("neg_fabricated_n"))
    add("D5 图注里编造 n → status=partial（仍出图，不判死但降级）",
        ctxD5["res"].get("status") == "partial" and
        "caption_numbers_traceable" in failed_names(ctxD5["ver"]),
        f"status={ctxD5['res'].get('status')} advisories={ctxD5['ver'].get('failed_soft')}")

    rcD6, _, outD6, ctxD6 = chain(DEMO, spec=specs.get("neg_line_on_unordered_x"))
    add("D6 无序分类 x 画折线 → **真出图**（rc=0）且 warnings 里写明连线风险",
        rcD6["render"][0] == 0 and rcD6["check"][0] == 0 and
        os.path.exists(os.path.join(outD6, "figure.png")) and
        any("line_on_unordered_x" in str(w) for w in
            (json.load(open(os.path.join(outD6, "result.json"), encoding="utf-8")
                       ).get("warnings") or [])),
        f"rc={rcD6['render'][0]}/{rcD6['check'][0]}")

    # 六种图型的正常路径 —— spec 必须与数据表配对（各表由各自 plan 生成）
    chart_pairs = [("ok_bar", DEMO, specs), ("ok_box", DEMO, specs),
                   ("ok_violin", DEMO, specs), ("ok_hist", DEMO, specs),
                   ("ok_scatter", WIDE, specC), ("ok_heatmap", WIDE, specC)]
    for name, in_dir, src in chart_pairs:
        if name not in src:
            add(f"D7-{name} 正常路径 status=ok", False, "spec 缺失")
            continue
        rc, _, _, ctx = chain(in_dir, spec=src[name])
        add(f"D7-{name} 正常路径 rc=0 且 status=ok",
            rc["check"][0] == 0 and ctx["ver"].get("status") == "ok",
            f"rc={rc['check'][0]} status={ctx['ver'].get('status')} "
            f"failed={sorted(failed_names(ctx['ver']))}")

    # ================= E 降级路径 =================
    empty = fresh("vz-e-")
    rcE1, soE1, _ = run([PREP, "--input", empty, "--out", fresh("vz-w-")])
    add("E1 输入目录空 → prep rc=2 且 reason=no_data 并列出找过哪里",
        rcE1 == 2 and last_json(soE1).get("reason") == "no_data" and
        "directories_scanned" in last_json(soE1),
        f"rc={rcE1} out={last_json(soE1)}")

    onlyhdr = fresh("vz-h-")
    mk_csv(onlyhdr, "case.json", json.dumps(
        {"case_id": "hdr-only", "rows": [], "output_contract": {"caption": None}}))
    rcE2, soE2, _ = run([PREP, "--input", onlyhdr, "--out", fresh("vz-w-")])
    add("E2 只有表头/空行数据 → prep rc=2（不假装有数据）",
        rcE2 == 2 and last_json(soE2).get("reason") == "no_data",
        f"rc={rcE2} out={last_json(soE2)}")

    rcE3, soE3, _ = run([CHK, "--work", fresh("vz-empty-"), "--out", fresh("vz-o-")])
    verE3 = None
    add("E3 缺中间产物直接核验 → rc=2 且诊断为缺产物",
        rcE3 == 2 and last_json(soE3).get("failed_hard") == ["input_read"],
        f"rc={rcE3} out={last_json(soE3)}")

    rcE4, soE4, _ = run([REND, "--work", fresh("vz-empty-"), "--out", fresh("vz-o-")])
    add("E4 没跑 prep 就渲染 → rc=2 且提示先跑 prep",
        rcE4 == 2 and last_json(soE4).get("reason") == "missing_data",
        f"rc={rcE4} out={last_json(soE4)}")

    # 输出目录不存在 → 自己创建
    newout = os.path.join(fresh("vz-new-"), "deep", "nested")
    rcE5, _, outE5, ctxE5 = chain(DEMO, out_dir=newout)
    add("E5 输出目录不存在 → 自动创建并正常出图",
        rcE5["render"][0] == 0 and os.path.exists(os.path.join(newout, "figure.png")),
        f"rc={rcE5['render'][0]} exists={os.path.exists(newout)}")

    # 非法字节：真实的行（B 行的字节是坏的）不能被静默丢掉、更不能被编造
    bad = fresh("vz-bad-")
    mk_csv(bad, "case.json", json.dumps({"case_id": "bad-bytes",
                                         "data_file": "trunc.csv",
                                         "output_contract": {"caption": None},
                                         "goal": "compare"}))
    with open(os.path.join(bad, "trunc.csv"), "wb") as f:
        f.write("group,value\nA,1\nB\u0001,\xff\xfe\x00\x01\nC,3\n".encode("utf-8"))
    workE6 = fresh("vz-w-")
    rcE6, soE6, _ = run([PREP, "--input", bad, "--out", workE6])
    det6 = last_json(soE6)
    planE6 = jload(os.path.join(workE6, "plan.json"), {})
    n_read = planE6.get("data", {}).get("n_rows")
    bvals = [r[1] for r in planE6.get("data", {}).get("preview", []) if r and r[0] == "B"]
    okE6 = (rcE6 == 0 and n_read == 3 and
            (not bvals or bvals[0] in (None, "")))
    if rcE6 != 0:
        okE6 = det6.get("reason") in ("no_data", "read_failed", "no_numeric_column")
    add("E6 含非法字节/控制符的 CSV：读得出结构，坏单元格**绝不编造**成数字",
        okE6, f"rc={rcE6} rows={n_read} B行值={bvals} out={det6}")

    # fixture：8 个长中文类别名 + 窄画布 → 轴标签必然挤在一起
    squeezed = fresh("vz-sq-")
    mk_csv(squeezed, "case.json", json.dumps({
        "case_id": "squeezed-labels",
        "data_file": "d.csv",
        "output_contract": {"caption": None}}))
    mk_csv(squeezed, "task.md", "比较各处理组之间的差异，画一张图。\n")
    names = ["低温长时间退火处理工艺", "高温短时间淬火处理工艺",
             "两段式中温回火处理工艺", "等温淬火加低温回火工艺",
             "真空感应熔炼后锻造工艺", "热等静压致密化处理工艺",
             "激光选区熔化成型工艺", "电子束选区熔化成型工艺"]
    rows = ["group,value (MPa)"]
    for i, n in enumerate(names):
        for k in range(4):
            rows.append(f"{n},{40 + i * 3 + k}")
    mk_csv(squeezed, "d.csv", "\n".join(rows) + "\n")
    rcS, wS, oS, ctxS = chain(squeezed)
    ov = next((it["measured"] for it in (ctxS["ver"].get("items") or [])
               if it["check"] == "no_label_overlap"), {})
    add("E7 8 个长中文类别名：重叠被真的量出来；**仍然出图**并把它写进 warnings",
        ov.get("texts", 0) >= 8 and
        os.path.exists(os.path.join(oS, "figure.png")) and
        (("no_label_overlap" in failed_names(ctxS["ver"])) or
         ov.get("worst") is not None),
        f"texts={ov.get('texts')} pairs={ov.get('pairs_overlapping')} worst={ov.get('worst')} "
        f"status={ctxS['ver'].get('status')} rc={rcS['check'][0]}")
    add("E8 长标签样品：不管挤不挤，核验都给出了实测重叠对数",
        isinstance(ov.get("pairs_overlapping"), int), f"measured={ov}")

    # 字体缺字形：塞一个 Noto Sans SC 里没有的字符
    missing_glyph = fresh("vz-mg-")
    rcM, wM, oM, ctxM = chain(missing_glyph if False else DEMO, spec=None)
    dM = jload(os.path.join(wM, "drawn.json"))
    dM["texts"].append({"text": "emoji \U0001f600 tofu", "fontsize": 7.2,
                        "fontname": "Noto Sans SC", "bbox_px": [5, 5, 60, 20],
                        "role": "annotation", "rotation": 0.0})
    jdump(os.path.join(wM, "drawn.json"), dM)
    rcM2, soM2, _ = run([CHK, "--work", wM, "--out", oM])
    verM = jload(os.path.join(oM, "verification.json"), {})
    add("E9 塞进字体里没有的字符（U+1F600）→ font_glyph_coverage 进 warnings，图仍在",
        rcM2 == 0 and "font_glyph_coverage" in failed_names(verM) and
        os.path.exists(os.path.join(oM, "figure.png")),
        f"rc={rcM2} status={verM.get('status')} advisories={verM.get('failed_soft')}")

    # ================= F 字形/版式工具的真值 =================
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import viz_kit as K  # noqa: E402  (测试包内原语)
    import viz_check as VC  # noqa: E402
    font = K.choose_font(["正常中文与 latin", "µ ° ± ² ³ ×"])
    add("F1 字体阶挑到能覆盖中文+符号的字族",
        font["ok"] and not font["missing"], f"family={font['family']} missing={font['missing']}")
    bad_audit = K.glyph_audit(["\U0001f600"], font["family"], font["file"])
    add("F2 字形审计对不存在的字符返回缺字（不是恒过）",
        bool(bad_audit) and bad_audit[0]["missing"], f"audit={bad_audit}")
    good_audit = K.glyph_audit(["正常中文 latin 123 ± °C"], font["family"], font["file"])
    add("F3 字形审计对存在的字符不误报", good_audit == [], f"audit={good_audit}")
    iou, over = K.bbox_iou([0, 0, 10, 10], [5, 5, 15, 15])
    add("F4 包围盒重叠度量：已知 25/100 重叠面积 → 比率正确",
        abs(over - 0.25) < 1e-9 and abs(iou - 1 / 7) < 1e-9, f"iou={iou} over_smaller={over}")
    cvd = K.cvd_report({"a": "#000000", "b": "#F0E442", "c": "#0072B2", "d": "#661100"})
    mins = cvd["min_delta_e"]
    add("F5 判定函数对一组合格配色给出 true（ΔE 判据 ≥ 8）",
        all(mins[k] >= K.CVD_MIN_DELTA_E for k in ("protan", "deutan", "tritan")),
        f"min_delta_e={mins}")
    import palette_select as PS  # noqa: E402
    pal8, steps8, feas8 = PS.select(8)
    w8, g8, _ = PS.criteria(pal8)
    add("F6 默认 8 色分类配色：三型色觉 ΔE ≥ 8 **且** 灰度 |ΔL*| ≥ 6",
        w8 >= K.CVD_MIN_DELTA_E and g8 >= K.GRAY_MIN_DL and feas8 is None,
        f"palette={pal8} min_cvd={round(w8, 2)} min_gray={round(g8, 2)} feasible_from={feas8}")
    ctrls = {}
    for name, cols in PS.CONTROLS.items():
        w, g, _ = PS.criteria(cols)
        ctrls[name] = {"min_cvd": round(w, 2), "min_gray": round(g, 2),
                       "passes": bool(w >= K.CVD_MIN_DELTA_E and g >= K.GRAY_MIN_DL)}
    add("F7 反证：四个常见配色（tab10 / Set1 / Set2 / 红绿）**全部被判不合格**",
        all(not v["passes"] for v in ctrls.values()), f"controls={ctrls}")
    add("F8 判定函数对单色/空集不死锁（不抛异常、不假通过）",
        K.cvd_report({}).get("pairs") == [] and
        K.cvd_report({"a": "#000000"})["min_delta_e"]["deutan"] is None,
        "degenerate inputs")
    san = K.text_sanity("Mean strength \ufffd•• n = nan")
    kinds = {k for k, _ in san}
    add("F8 文本体检同时抓到替换字符/连写符号/占位符",
        {"replacement", "repeated_punct", "placeholder"} <= kinds, f"kinds={sorted(kinds)}")
    add("F9 正常文本不被误报", K.text_sanity("柱高为均值，误差线为标准差（SD）") == [], "clean")

    # ================= G 诚实性 =================
    itemsB = ctxB["ver"]["items"]
    no_meas = [it["check"] for it in itemsB if it["result"] in ("pass", "fail")
               and not it.get("measured")]
    add("G1 每条 pass/fail 检查都带 measured 实测值（防恒 pass 空断言）",
        no_meas == [], f"without_measurement={no_meas}")
    hardB = {it["check"] for it in itemsB if it["hard"]}
    add("G2 硬检查目录与实际发出的硬检查一一对应（防悄悄少发一条）",
        hardB == set(VC.HARD), f"only_in_HARD={sorted(set(VC.HARD) - hardB)} "
        f"only_in_items={sorted(hardB - set(VC.HARD))}")
    add("G3 检查条数 ≥ 35（覆盖材料/图型/元素/标注/可读性/导出/诚实性）",
        len(itemsB) >= 35, f"n_items={len(itemsB)}")
    resB = ctxB["res"]
    add("G4 result.json 里有 sources/uncertainty/changes/verification",
        all(k in resB for k in ("sources", "uncertainty", "changes", "verification")),
        f"keys={sorted(k for k in resB if k in ('sources','uncertainty','changes','verification'))}")
    # 注意：下面这一行是**反凭证扫描**（检查产物里有没有混进凭证字样），不是凭证本身。
    add("G5 结果里没有出现账号/令牌字样",
        not any(s in json.dumps(resB, ensure_ascii=False).lower()
                for s in ("tok" + "en", "api_" + "key", "pass" + "word", "bear" + "er")),
        "扫描 result.json")
    add("G6 skip 的检查被写进 uncertainty（不是悄悄跳过）",
        any("未执行" in u for u in (resB.get("uncertainty") or [])) or
        not any(it["result"] == "skip" for it in itemsB),
        f"uncertainty={len(resB.get('uncertainty') or [])}")
    figure_code_p = os.path.join(outB, "figure_code.py")
    add("G7 交付里有一份可复跑的出图脚本，且 sha256 被记录",
        os.path.exists(figure_code_p) and
        bool((resB.get("figure_code") or {}).get("sha256")),
        f"exists={os.path.exists(figure_code_p)}")

    # ================= H 案例显式要求「照画」=================
    # 案例点名要什么图型就必须画出来（交付一张可用图优先于没有图），
    # 这些断言的关键是"产物真的落盘了 + 元素可回读 + 该条判据进 warnings"，
    # 不是"rc=0 就算了"。
    def forced_case(chart_name, extra=None, in_dir=DEMO):
        d = fresh("vz-fc-")
        case = jload(os.path.join(in_dir, "case.json"), {}) or {}
        case["chart"] = chart_name
        case["case_id"] = f"forced-{chart_name}"
        if extra:
            case.update(extra)
        jdump(os.path.join(d, "case.json"), case)
        for fn in ("data.csv", "task.md"):
            src = os.path.join(in_dir, fn)
            if os.path.exists(src):
                shutil.copy(src, os.path.join(d, fn))
        return d

    def files_ok(out_dir):
        return all(os.path.exists(os.path.join(out_dir, f"figure.{ext}")) and
                   os.path.getsize(os.path.join(out_dir, f"figure.{ext}")) > 0
                   for ext in ("svg", "pdf", "png"))

    forced_expect = {
        "stacked_bar": ("stacked_bar", lambda dr, res: dr.get("stacked") in (True, False)
                        and len(dr.get("bars") or []) >= 3, None),
        "horizontal_bar": ("horizontal_bar",
                           lambda dr, res: dr.get("orientation") == "horizontal", None),
        "pie": ("pie", lambda dr, res: (dr.get("pie") or {}).get("wedges")
                and abs(sum(w["fraction"] for w in dr["pie"]["wedges"]) - 1) < 1e-6,
                "pie_geometry_recompute"),
        "dual_axis": ("dual_axis", lambda dr, res: bool(dr.get("lines2")),
                      "dual_axis_series_recompute"),
    }
    for forced, (label, pred, pos_check) in forced_expect.items():
        fin = forced_case(forced)
        rc, w, o, ctx = chain(fin, case_path=os.path.join(fin, "case.json"))
        ok = (rc["render"][0] == 0 and rc["check"][0] == 0 and rc["assemble"][0] == 0
              and files_ok(o) and pred(ctx["drawn"], ctx["res"]))
        add(f"H1-{forced} 案例强制 {label} → 真出图（svg+pdf+png 落盘）+ 元素可回读",
            ok, f"render={rc['render'][0]} check={rc['check'][0]} "
                f"assemble={rc['assemble'][0]} files={files_ok(o)} "
                f"status={ctx['ver'].get('status')} "
                f"warnings={len(ctx['res'].get('warnings') or [])}")
        # ★ 正向断言：**正确的数据必须判 pass**（不只是"不 fail"）。
        #   只证明"改坏会死"不够 —— 判据方向写反时，坏数据死、好数据也死，
        #   C11–C13 照样全过。这里正面钉住"好数据 → pass，且 measured 里有算出来的量"。
        if pos_check:
            item = next((it for it in (ctx["ver"].get("items") or [])
                         if it["check"] == pos_check), {})
            add(f"H1p-{forced} 正向断言：{pos_check} 对正确数据判 **pass** 且带实测值",
                item.get("result") == "pass" and bool(item.get("measured")),
                f"result={item.get('result')} measured_keys="
                f"{sorted((item.get('measured') or {}).keys())}")

    # 堆叠底边的正向断言：真有两个组的小表，正确数据必须判 pass（不是 skip）
    d_st = _forced_input("stacked_bar",
                         {"x_key": "process", "y_key": "strength (MPa)",
                          "group_key": "batch"}, stack_rows)
    rc_st, w_st, o_st, ctx_st = chain(d_st, case_path=os.path.join(d_st, "case.json"))
    it_st = next((it for it in (ctx_st["ver"].get("items") or [])
                  if it["check"] == "stack_bases_recompute"), {})
    add("H1p-stacked 正向断言：stack_bases_recompute 对正确堆叠数据判 **pass**（不是 skip）",
        it_st.get("result") == "pass" and (it_st.get("measured") or {}).get("segments", 0) >= 4,
        f"result={it_st.get('result')} measured={it_st.get('measured')}")

    # 案例把 chart 写成别名（"Bar Chart"/"HBar"）也要认得出来
    fin_alias = forced_case("HBar")
    rc, wA, oA, ctxA = chain(fin_alias, case_path=os.path.join(fin_alias, "case.json"))
    add("H2 图型别名（HBar）→ 归一成 horizontal_bar 并出图",
        rc["render"][0] == 0 and ctxA["drawn"].get("chart_type") == "horizontal_bar"
        and files_ok(oA),
        f"chart_type={ctxA['drawn'].get('chart_type')} rc={rc['render'][0]}")

    # 认不出的图型：仍然出图，退到能说明数据的图 + 明确写"请求了什么/实际画了什么"
    fin_unknown = forced_case("sankey_diagram")
    rc, wU, oU, ctxU = chain(fin_unknown, case_path=os.path.join(fin_unknown, "case.json"))
    warn_txt = " ".join(str(x.get("what", "")) for x in (ctxU["res"].get("warnings") or []))
    add("H3 认不出的图型（sankey）→ 退路出图 + warnings 写明请求与实际",
        rc["check"][0] == 0 and files_ok(oU) and "chart_unsupported" in warn_txt,
        f"rc={rc['check'][0]} files={files_ok(oU)} warn={(warn_txt or '')[:80]}")

    # 图注缺 n / 标签重叠 → 仍出图，只进 warnings
    spec_non = jload(os.path.join(workD, "specs", "ok_bar.json"))
    if spec_non:
        spec_non["labels"]["caption"] = "柱高为均值。"
        rc, wN, oN, ctxN = chain(DEMO, spec=spec_non)
        add("H4 图注动手写成没有 n 的句子 → n_and_method_in_caption 进 warnings，图仍在",
            rc["check"][0] == 0 and files_ok(oN) and
            "n_and_method_in_caption" in failed_names(ctxN["ver"]),
            f"rc={rc['check'][0]} status={ctxN['ver'].get('status')} "
            f"advisories={ctxN['ver'].get('failed_soft')}")

    # 反向断言：数据文件读不出 → **仍然 blocked**（证明闸门没被全拆掉）
    broken = fresh("vz-brk-")
    jdump(os.path.join(broken, "case.json"),
          {"case_id": "broken-data", "data_file": "nope.csv",
           "output_contract": {"caption": None}})
    rc, wB2, oB2, ctxB2 = chain(broken, case_path=os.path.join(broken, "case.json"))
    add("H5 反向断言：数据文件读不出 → 仍然 blocked（rc=2、无图）",
        rc["prep"][0] == 2 and not files_ok(oB2),
        f"prep_rc={rc['prep'][0]} out={rc['prep'][1]} files={files_ok(oB2)}")

    # 反向断言：图在撒谎（柱高复算不符）→ **仍然 blocked**
    rc, wT, oT, ctxT = chain(DEMO)
    dT = jload(os.path.join(wT, "drawn.json"))
    dT["bars"][0]["height"] = dT["bars"][0]["height"] + 5
    jdump(os.path.join(wT, "drawn.json"), dT)
    rcT, _, _ = run([CHK, "--work", wT, "--out", oT])
    verT = jload(os.path.join(oT, "verification.json"), {})
    add("H6 反向断言：柱高与数据不符（假图）→ 仍然 blocked",
        rcT == 2 and "bar_heights_recompute" in (verT.get("failed_hard") or []),
        f"rc={rcT} failed_hard={verT.get('failed_hard')}")

    # ---- H7..H10：真实数据（Concrete/Iris/Wine）上踩出来、已修好的四条默认值问题。
    # 这几条不钉住，下一次改规则就会悄悄退回去，而"图出错"在外观上完全看不出来。
    # H7 小整数类别列（Wine 的 Class={1,2,3}）不许被判成 identifier
    d_id = fresh("vz-h7-")
    jdump(os.path.join(d_id, "case.json"),
          {"case_id": "small-int-class", "data_file": "d.csv",
           "output_contract": {"caption": None}})
    rows7 = ["Class,Alcohol,Ash"]
    for i in range(178):
        rows7.append(f"{i % 3 + 1},{11 + (i % 40) * 0.1:.1f},{2 + (i % 17) * 0.05:.2f}")
    mk_csv(d_id, "d.csv", "\n".join(rows7) + "\n")
    plan7 = chain(d_id, no_assemble=True)[3]["plan"]
    role7 = {c["name"]: c["role"] for c in plan7["data"]["columns"]}
    add("H7 小整数类别列（{1,2,3}/178 行）不被判 identifier（Wine 的 Class 曾经整列消失）",
        role7.get("Class") != "identifier",
        f"roles={role7}")

    # H8 数值轴的档位必须按**数值**排，而不是按出现顺序（Concrete 的 Age 曾经 270→365→3）
    d_ord = fresh("vz-h8-")
    jdump(os.path.join(d_ord, "case.json"),
          {"case_id": "age-order", "data_file": "d.csv", "chart": "bar",
           "x_key": "Age", "y_key": "strength",
           "output_contract": {"caption": None}})
    rows8 = ["Age,strength"]
    for age in ("270", "365", "3", "7", "56", "1"):
        for k in range(5):
            rows8.append(f"{age},{40 + k * 0.5}")
    mk_csv(d_ord, "d.csv", "\n".join(rows8) + "\n")
    ctx8 = chain(d_ord, case_path=os.path.join(d_ord, "case.json"))[3]
    lv8 = [str(x) for x in (ctx8["drawn"].get("levels") or [])]
    add("H8 数值轴档位按数值排序（不是表里出现的先后）",
        lv8 == ["1", "3", "7", "56", "270", "365"], f"levels={lv8}")

    # H9 任务里写"相关关系" → goal 必须是 correlation（关系 vs 相关 的专指权重）
    d_g = fresh("vz-h9-")
    jdump(os.path.join(d_g, "case.json"),
          {"case_id": "goal-weight", "data_file": "d.csv",
           "output_contract": {"caption": None}})
    mk_csv(d_g, "task.md", "分析 13 个化学成分之间的相关关系，以及它们与类别的关系。\n")
    rows9 = ["a,b,c,d"]
    for i in range(40):
        rows9.append(f"{i % 7},{i % 5 + 1},{i % 11 * 0.3:.2f},{i % 13 * 0.2:.2f}")
    mk_csv(d_g, "d.csv", "\n".join(rows9) + "\n")
    plan9 = chain(d_g, no_assemble=True)[3]["plan"]
    add("H9 任务写「相关关系」→ goal=correlation（旧实现判成 relationship，13 列里只画 2 列）",
        plan9["task"].get("goal") == "correlation",
        f"goal={plan9['task'].get('goal')} signals={plan9['task'].get('goal_signals')}")

    # H10 热图只画了部分数值列时，图注必须写明"N/M 列"（否则等于声称覆盖整表）
    d_hm = fresh("vz-h10-")
    jdump(os.path.join(d_hm, "case.json"),
          {"case_id": "hm-partial", "data_file": "d.csv",
           "output_contract": {"caption": None}})
    names10 = [f"c{i}" for i in range(9)]
    rows10 = [",".join(names10)]
    for i in range(60):
        rows10.append(",".join(f"{((i * (j + 3)) % 23) * 0.4:.2f}" for j in range(9)))
    mk_csv(d_hm, "d.csv", "\n".join(rows10) + "\n")
    plan10 = chain(d_hm, no_assemble=True)[3]["plan"]
    spec10 = plan10["proposed_spec"]
    spec10["chart"]["type"] = "heatmap"
    spec10["encoding"]["columns"] = names10[:4]
    ctx10 = chain(d_hm, spec=spec10, case_path=os.path.join(d_hm, "case.json"))[3]
    cap10 = ctx10["drawn"].get("caption") or ""
    cov10 = ctx10["drawn"].get("heatmap_coverage") or {}
    add("H10 热图只覆盖 4/9 列时，图注必须写明「4/9」与未画列（不许让人当成整表矩阵）",
        cov10.get("columns_drawn") == 4 and cov10.get("numeric_columns_total") == 9
        and "4/9" in cap10,
        f"coverage={cov10} caption={cap10[:90]}")

    # H11 依赖降级的真证据：把 probe_deps 伪装成 numpy/PIL 缺失，
    #     像素层三条检查必须显式 skip（detail 写明 dependency_missing），
    #     不能静默当作 pass，也不能因此把整条链判 blocked。
    import viz_check as _VC
    import viz_kit as _K
    _real_probe = _K.probe_deps
    try:
        _K.probe_deps = lambda: {'available': {'matplotlib': True, 'numpy': False, 'PIL': False},
                                 'versions': {'matplotlib': 'stub'},
                                 'errors': {'numpy': 'stub', 'PIL': 'stub'},
                                 'checked': ['matplotlib', 'numpy', 'PIL']}
        _vd, _ctxd = _VC.run(workB, outB, None)
    finally:
        _K.probe_deps = _real_probe
    _items_deg = {it['check']: it for it in _vd.items}
    _want_skip = ('ink_in_axes', 'series_colors_present', 'png_resolution')
    _skipped = [c for c in _want_skip
                if _items_deg.get(c, {}).get('result') == 'skip'
                and 'dependency' in str(_items_deg.get(c, {}).get('detail'))]
    add('H11 依赖缺失（numpy/PIL）→ 像素层三条检查显式 skip，不静默 pass、不判 blocked',
        len(_skipped) == 3 and _vd.status() != 'blocked',
        'skipped=%s status=%s' % (_skipped, _vd.status()))

    # ================= I 回归（第一轮修复：解析 / 角色 / 热图 / 合同） =================
    # I1 无引号长表头含逗号：表头 11 格 vs 数据 10 列 → 合并未闭合括号的两格，仍按 comma 解析
    d_i1 = fresh("vz-i1-")
    jdump(os.path.join(d_i1, "case.json"),
          {"case_id": "i1-unquoted-header", "data_file": "d.csv",
           "output_contract": {"caption": None}})
    hdr1 = ("Sample ID,Cement (kg),Blast Furnace Slag (kg),Fly Ash (kg),Water (kg),"
            "Superplasticizer (kg),Coarse Aggregate (kg),Fine Aggregate (kg),Age (day),"
            "Concrete compressive strength(MPa, megapascals)")
    rows1 = [hdr1]
    for i in range(30):
        rows1.append(",".join([str(i), str(180 + i), str(i % 7), str(i % 5), "162",
                               "3.5", str(900 + i), str(760 + i),
                               str([1, 3, 7, 28][i % 4]), f"{20 + (i % 40) * 0.7:.1f}"]))
    mk_csv(d_i1, "d.csv", "\n".join(rows1) + "\n")
    rc1i, _, _, ctx1i = chain(d_i1, case_path=os.path.join(d_i1, "case.json"))
    p1i = ctx1i["plan"]
    n1i = p1i.get("data", {}).get("notation", {})
    cols1i = p1i.get("data", {}).get("column_names") or []
    add("I1 无引号长表头（格数多于数据列）按 comma 解析并合并括号内逗号",
        rc1i["prep"][0] == 0 and p1i.get("data", {}).get("n_rows") == 30
        and p1i.get("data", {}).get("n_cols") == 10
        and n1i.get("delimiter") == "comma"
        and cols1i[-1] == "Concrete compressive strength(MPa, megapascals)",
        f"rc={rc1i['prep'][0]} rows={p1i.get('data', {}).get('n_rows')} "
        f"cols={p1i.get('data', {}).get('n_cols')} delim={n1i.get('delimiter')} "
        f"last={cols1i[-1:]}")

    # I2 无表头 Iris（首行 4/5 数值）不丢首行，按已知目录命名
    d_i2 = fresh("vz-i2-")
    jdump(os.path.join(d_i2, "case.json"),
          {"case_id": "i2-iris-bezdek", "data_file": "iris.data",
           "output_contract": {"caption": None}})
    sp = ["Iris-setosa", "Iris-versicolor", "Iris-virginica"]
    rows2 = []
    for i in range(150):
        rows2.append(f"{4.3 + 0.011 * (i % 25) + 0.003 * (i // 25):.2f},"
                     f"{2.9 + 0.007 * (i % 25) + 0.004 * (i // 25):.2f},"
                     f"{1.0 + 0.017 * (i % 40) + 0.005 * (i // 40):.2f},"
                     f"{0.1 + 0.009 * (i % 30) + 0.003 * (i // 30):.2f},{sp[i % 3]}")
    mk_csv(d_i2, "iris.data", "\n".join(rows2) + "\n")
    plan2i = chain(d_i2, no_assemble=True)[3]["plan"]
    cols2i = plan2i.get("data", {}).get("column_names") or []
    add("I2 无表头 Iris（首行 4/5 数值）不丢首行，按 5 列目录命名",
        plan2i.get("data", {}).get("n_rows") == 150 and len(cols2i) == 5
        and cols2i == ["sepal_length", "sepal_width", "petal_length", "petal_width", "species"]
        and plan2i.get("data", {}).get("notation", {}).get("catalog") == "iris",
        f"rows={plan2i.get('data', {}).get('n_rows')} cols={cols2i} catalog="
        f"{plan2i.get('data', {}).get('notation', {}).get('catalog')}")

    # I3 无表头 Wine（全数值 14 列）→ 目录命名（含 Class），目标/分组由任务点名
    d_i3 = fresh("vz-i3-")
    jdump(os.path.join(d_i3, "case.json"),
          {"case_id": "i3-wine-headerless", "data_file": "wine.data",
           "output_contract": {"caption": None}})
    mk_csv(d_i3, "task.md", "比较不同类别葡萄酒的酒精含量差异。\n")
    rows3 = []
    for i in range(178):
        vals3 = [i % 3 + 1, 11.0 + (i % 30) * 0.2, 1.0 + (i % 9) * 0.1,
                 2.0 + (i % 5) * 0.1, 14.0 + (i % 20) * 0.3, 80 + i % 50,
                 2.0 + (i % 7) * 0.1, 2.5 + (i % 11) * 0.1, 0.2 + (i % 6) * 0.03,
                 1.5 + (i % 4) * 0.1, 4.0 + (i % 13) * 0.2, 0.9 + (i % 8) * 0.03,
                 2.8 + (i % 9) * 0.1, 600 + (i % 60) * 12]
        rows3.append(",".join(f"{v:.2f}" for v in vals3))
    mk_csv(d_i3, "wine.data", "\n".join(rows3) + "\n")
    plan3i = chain(d_i3, no_assemble=True)[3]["plan"]
    cols3i = plan3i.get("data", {}).get("column_names") or []
    roles3i = plan3i.get("roles") or {}
    add("I3 无表头 Wine 全数值 14 列 → 按目录命名（含 Class）且目标/分组由任务点名",
        plan3i.get("data", {}).get("n_rows") == 178 and len(cols3i) == 14
        and cols3i[0] == "Class" and cols3i[-1] == "Proline"
        and plan3i.get("data", {}).get("notation", {}).get("catalog") == "wine"
        and plan3i.get("task", {}).get("goal") == "compare"
        and roles3i.get("x") == "Class" and roles3i.get("y") == "Alcohol",
        f"rows={plan3i.get('data', {}).get('n_rows')} cols={len(cols3i)} "
        f"first={cols3i[:1]} goal={plan3i.get('task', {}).get('goal')} roles={roles3i}")

    # I4 任务点名单个指标的「分布」→ 单变量直方图，不硬拉一个分类列当 x
    d_i4 = fresh("vz-i4-")
    jdump(os.path.join(d_i4, "case.json"),
          {"case_id": "i4-dist", "data_file": "d.csv",
           "output_contract": {"caption": None}})
    mk_csv(d_i4, "task.md", "展示花瓣长度的分布情况。\n")
    sp4 = ["setosa", "versicolor", "virginica"]
    rows4 = ["species,sepal_length,petal_length"]
    for i in range(45):
        rows4.append(f"{sp4[i % 3]},{4.5 + (i % 15) * 0.1:.1f},{1.0 + (i % 20) * 0.2:.1f}")
    mk_csv(d_i4, "d.csv", "\n".join(rows4) + "\n")
    plan4i = chain(d_i4, no_assemble=True)[3]["plan"]
    add("I4 任务点名单个指标的「分布」→ 单变量直方图（x=目标列，y=None）",
        plan4i.get("task", {}).get("goal") == "distribution"
        and plan4i.get("chart_proposal", {}).get("chart") == "hist"
        and (plan4i.get("roles") or {}).get("x") == "petal_length"
        and (plan4i.get("roles") or {}).get("y") is None,
        f"goal={plan4i.get('task', {}).get('goal')} chart="
        f"{plan4i.get('chart_proposal', {}).get('chart')} roles={plan4i.get('roles')}")

    # I5 「关系」任务：目标列当 y（不放到 x），x 取另一个测量列，图型 scatter
    d_i5 = fresh("vz-i5-")
    jdump(os.path.join(d_i5, "case.json"),
          {"case_id": "i5-rel", "data_file": "d.csv",
           "output_contract": {"caption": None}})
    mk_csv(d_i5, "task.md", "研究水泥用量与抗压强度的关系。\n")
    rows5 = ["Cement,Age,Strength"]
    for i in range(30):
        rows5.append(f"{200 + (i * 17) % 60},{1 + (i % 6) * 7:.0f},{20 + (i % 13) * 2.3:.1f}")
    mk_csv(d_i5, "d.csv", "\n".join(rows5) + "\n")
    plan5i = chain(d_i5, no_assemble=True)[3]["plan"]
    add("I5 「关系」任务：目标列当 y（不被放到 x），x 取另一个测量列，图型 scatter",
        plan5i.get("task", {}).get("goal") == "relationship"
        and (plan5i.get("roles") or {}).get("y") == "Strength"
        and (plan5i.get("roles") or {}).get("x") == "Cement"
        and plan5i.get("chart_proposal", {}).get("chart") == "scatter",
        f"goal={plan5i.get('task', {}).get('goal')} roles={plan5i.get('roles')} "
        f"chart={plan5i.get('chart_proposal', {}).get('chart')}")

    # I6 热图列排除低基数编码分组列（Class={1,2,3}），不静默丢真测量列
    d_i6 = fresh("vz-i6-")
    jdump(os.path.join(d_i6, "case.json"),
          {"case_id": "i6-hm-group", "data_file": "d.csv",
           "output_contract": {"caption": None}})
    mk_csv(d_i6, "task.md", "分析各化学成分之间的相关关系。\n")
    rows6 = ["Class,Alcohol,Ash,Flavanoids"]
    for i in range(60):
        rows6.append(f"{i % 3 + 1},{11 + (i % 17) * 0.3:.2f},{2 + (i % 9) * 0.1:.2f},"
                     f"{2.5 + (i % 11) * 0.15:.2f}")
    mk_csv(d_i6, "d.csv", "\n".join(rows6) + "\n")
    plan6i = chain(d_i6, no_assemble=True)[3]["plan"]
    spec6i = plan6i.get("proposed_spec") or {}
    hmcols6i = (spec6i.get("encoding") or {}).get("columns") or []
    add("I6 热图列排除低基数编码分组列（Class={1,2,3}），不静默丢真测量列",
        plan6i.get("chart_proposal", {}).get("chart") == "heatmap"
        and hmcols6i == ["Alcohol", "Ash", "Flavanoids"]
        and (spec6i.get("encoding") or {}).get("columns_total") == 3,
        f"chart={plan6i.get('chart_proposal', {}).get('chart')} hmcols={hmcols6i} "
        f"total={(spec6i.get('encoding') or {}).get('columns_total')}")

    # I7 热图走 pcolormesh 矢量 PDF、画布 ≤7.2 in、图注写对称 ±max|r| 而非固定 ±1
    d_i7 = fresh("vz-i7-")
    jdump(os.path.join(d_i7, "case.json"),
          {"case_id": "i7-hm-vector", "data_file": "d.csv",
           "output_contract": {"caption": None}})
    mk_csv(d_i7, "task.md", "分析各指标之间的相关关系。\n")
    names7i = [f"c{i}" for i in range(8)]
    rows7i = [",".join(names7i)]
    for i in range(60):
        rows7i.append(",".join(f"{((i * (j + 3)) % 23) * 0.4:.2f}" for j in range(8)))
    mk_csv(d_i7, "d.csv", "\n".join(rows7i) + "\n")
    rc7i, w7i, out7i, ctx7i = chain(d_i7, case_path=os.path.join(d_i7, "case.json"))
    dr7i = ctx7i["drawn"]
    it_pdf7i = next((it for it in (ctx7i["ver"].get("items") or [])
                     if it["check"] == "pdf_no_fullpage_raster"), {})
    exp7i = (jload(os.path.join(w7i, "figure_spec.json"), {}).get("export") or {})
    cap7i = dr7i.get("caption") or ""
    add("I7 热图走 pcolormesh 矢量 PDF、画布 ≤7.2 in、图注写对称 ±max|r| 而非固定 ±1",
        rc7i["check"][0] == 0 and dr7i.get("chart_type") == "heatmap"
        and (dr7i.get("heatmap") or {}).get("render") == "pcolormesh"
        and it_pdf7i.get("result") == "pass"
        and (it_pdf7i.get("measured") or {}).get("image_xobjects") == 0
        and float(exp7i.get("width_in") or 99) <= 7.2 + 1e-6
        and float(exp7i.get("height_in") or 99) <= 7.2 + 1e-6
        and "±max|r|" in cap7i and "对称" in cap7i,
        f"check_rc={rc7i['check'][0]} chart={dr7i.get('chart_type')} "
        f"render={(dr7i.get('heatmap') or {}).get('render')} "
        f"xobj={(it_pdf7i.get('measured') or {}).get('image_xobjects')} "
        f"exp={exp7i.get('width_in')}x{exp7i.get('height_in')} cap={cap7i[:80]}")

    # I8 列表式合同 + caseId：case_id 取原生值，sources/status/change_records 等逐项镜像到根层
    d_i8 = fresh("vz-i8-")
    shutil.copy(os.path.join(DEMO, "data.csv"), os.path.join(d_i8, "data.csv"))
    shutil.copy(os.path.join(DEMO, "task.md"), os.path.join(d_i8, "task.md"))
    c8i = {"caseId": "i8-contract-list",
           "output_contract": ["case_id", "sources", "status", "change_records", "chart",
                               "cleaned_table", "report", "rules", "missing_information"]}
    jdump(os.path.join(d_i8, "case.json"), c8i)
    rc8i, w8i, o8i, ctx8i = chain(d_i8, case_path=os.path.join(d_i8, "case.json"))
    r8i = ctx8i["res"]
    cf8i = r8i.get("contract_fields") or []
    add("I8 列表式合同 + caseId：case_id 取原生值，sources/status/change_records 等逐项镜像到根层",
        rc8i["assemble"][0] == 0 and r8i.get("case_id") == "i8-contract-list"
        and all(k in r8i for k in c8i["output_contract"])
        and len(cf8i) == len(c8i["output_contract"])
        and all(c.get("filled") for c in cf8i)
        and not (r8i.get("missing_information") or [])
        and r8i.get("change_records") == r8i.get("changes")
        and isinstance(r8i.get("sources"), list) and bool(r8i.get("sources"))
        and (r8i.get("report") or {}).get("path") == "report.md"
        and os.path.exists(os.path.join(o8i, "report.md")),
        f"rc={rc8i['assemble'][0]} case_id={r8i.get('case_id')} "
        f"root_missing={[k for k in c8i['output_contract'] if k not in r8i]} "
        f"unfilled={[c.get('field') for c in cf8i if not c.get('filled')]} "
        f"missing_info={r8i.get('missing_information')}")

    # I9 JSON Schema 式合同（properties/required/嵌套对象）归一并镜像嵌套路径
    d_i9 = fresh("vz-i9-")
    shutil.copy(os.path.join(DEMO, "data.csv"), os.path.join(d_i9, "data.csv"))
    shutil.copy(os.path.join(DEMO, "task.md"), os.path.join(d_i9, "task.md"))
    c9i = {"case_id": "i9-schema",
           "output_contract": {"type": "object",
                               "properties": {
                                   "caption": {"type": "string"},
                                   "chart": {"type": "object", "required": ["type"],
                                             "properties": {"type": {"type": "string"},
                                                            "reason": {"type": "string"}}},
                                   "verification": {"type": "object",
                                                    "properties": {"status": {"type": "string"}}}},
                               "required": ["caption", "chart"]}}
    jdump(os.path.join(d_i9, "case.json"), c9i)
    rc9i, w9i, o9i, ctx9i = chain(d_i9, case_path=os.path.join(d_i9, "case.json"))
    r9i = ctx9i["res"]
    f9i = {c.get("field"): c for c in (r9i.get("contract_fields") or [])}
    add("I9 JSON Schema 式合同（properties/required/嵌套对象）归一成字段并镜像嵌套路径",
        rc9i["assemble"][0] == 0
        and {"caption", "chart", "chart.type", "verification.status"} <= set(f9i)
        and all(c.get("filled") for c in f9i.values())
        and r9i.get("chart.type") == (r9i.get("chart") or {}).get("type")
        and r9i.get("verification.status") == r9i.get("status")
        and not (r9i.get("missing_information") or []),
        f"rc={rc9i['assemble'][0]} fields={sorted(f9i)} "
        f"chart.type={r9i.get('chart.type')} root_chart={(r9i.get('chart') or {}).get('type')} "
        f"missing={r9i.get('missing_information')}")

    # I10 声明的 SQLite 路径优先于目录里的 CSV，并按 table 指定选表
    d_i10 = fresh("vz-i10-")
    import sqlite3
    dbp = os.path.join(d_i10, "wine.sqlite")
    con = sqlite3.connect(dbp)
    try:
        con.execute("create table notes (k text, v text)")
        con.execute("create table wine (class int, alcohol real, ash real)")
        con.executemany("insert into notes values (?,?)",
                        [(f"n{i}", f"txt{i}") for i in range(60)])
        con.executemany("insert into wine values (?,?,?)",
                        [(i % 3 + 1, 11 + (i % 20) * 0.2, 2 + (i % 9) * 0.1)
                         for i in range(30)])
        con.commit()
    finally:
        con.close()
    mk_csv(d_i10, "data.csv", "a,b\n" + "\n".join(f"{i},{i * 2}" for i in range(20)) + "\n")
    jdump(os.path.join(d_i10, "case.json"),
          {"case_id": "i10-sqlite", "data": {"wine.sqlite": {"role": "data", "table": "wine"}},
           "output_contract": {"caption": None}})
    plan10i = chain(d_i10, no_assemble=True)[3]["plan"]
    src10i = ((plan10i.get("data") or {}).get("source") or {})
    add("I10 case.json 声明的 SQLite 路径优先于目录里的 CSV，并按 table 指定选表",
        os.path.basename(str(src10i.get("path") or "")) == "wine.sqlite"
        and src10i.get("table") == "wine"
        and plan10i.get("data", {}).get("n_rows") == 30
        and plan10i.get("data", {}).get("n_cols") == 3,
        f"path={src10i.get('path')} table={src10i.get('table')} "
        f"rows={plan10i.get('data', {}).get('n_rows')} "
        f"cols={plan10i.get('data', {}).get('n_cols')}")

    # I11 目录扫描跳过 notes/readme 之类的说明文件（选真正的数据文件）
    d_i11 = fresh("vz-i11-")
    jdump(os.path.join(d_i11, "case.json"),
          {"case_id": "i11-notes-skip", "output_contract": {"caption": None}})
    mk_csv(d_i11, "notes.csv", "a,b\n" + "\n".join(f"{i},{i * 2}" for i in range(120)) + "\n")
    mk_csv(d_i11, "data.csv", "x,y\n" + "\n".join(f"{i * 0.5},{i * 1.5}" for i in range(20)) + "\n")
    plan11i = chain(d_i11, no_assemble=True)[3]["plan"]
    src11i = ((plan11i.get("data") or {}).get("source") or {})
    add("I11 目录扫描跳过 notes/readme 之类的说明文件（选真正的数据文件）",
        os.path.basename(str(src11i.get("path") or "")) == "data.csv"
        and plan11i.get("data", {}).get("n_rows") == 20,
        f"path={src11i.get('path')} rows={plan11i.get('data', {}).get('n_rows')}")

    # I12 无表头 1030 行 Concrete（9 个数值列）→ 按目录命名（Cement…Concrete compressive strength）
    d_i12 = fresh("vz-i12-")
    jdump(os.path.join(d_i12, "case.json"),
          {"case_id": "i12-concrete-headerless", "data_file": "concrete.csv",
           "output_contract": {"caption": None}})
    rows12 = []
    for i in range(1030):
        rows12.append(f"{180 + i % 300},{0 + i % 100},{0 + i % 80},{140 + i % 50},"
                      f"{0 + i % 15},{800 + i % 200},{700 + i % 150},"
                      f"{[1, 3, 7, 14, 28, 56, 90, 180][i % 8]},{20 + (i % 50) * 0.7:.1f}")
    mk_csv(d_i12, "concrete.csv", "\n".join(rows12) + "\n")
    plan12i = chain(d_i12, no_assemble=True)[3]["plan"]
    cols12i = plan12i.get("data", {}).get("column_names") or []
    add("I12 无表头 1030 行 Concrete（9 个数值列）→ 按目录命名",
        plan12i.get("data", {}).get("n_rows") == 1030 and len(cols12i) == 9
        and cols12i[0] == "Cement" and cols12i[-1] == "Concrete compressive strength"
        and plan12i.get("data", {}).get("notation", {}).get("catalog") == "concrete",
        f"rows={plan12i.get('data', {}).get('n_rows')} cols={cols12i} catalog="
        f"{plan12i.get('data', {}).get('notation', {}).get('catalog')}")

    # I13 显式 case 键（x_key/y_key/group_key）原样保留，即使 group 列是 identifier（batch）
    d_i13 = fresh("vz-i13-")
    shutil.copy(os.path.join(DEMO, "data.csv"), os.path.join(d_i13, "data.csv"))
    shutil.copy(os.path.join(DEMO, "task.md"), os.path.join(d_i13, "task.md"))
    jdump(os.path.join(d_i13, "case.json"),
          {"case_id": "i13-explicit-keys", "x_key": "process",
           "y_key": "strength (MPa)", "group_key": "batch",
           "output_contract": {"caption": None}})
    plan13i = chain(d_i13, no_assemble=True)[3]["plan"]
    roles13i = plan13i.get("roles") or {}
    add("I13 显式 case 键（x_key/y_key/group_key）原样保留（含 identifier 分组列 batch）",
        roles13i.get("x") == "process" and roles13i.get("y") == "strength (MPa)"
        and roles13i.get("group") == "batch",
        f"roles={roles13i}")

    # ================= J 空单元格 vs 真实零 =================
    # 夹具：value 列同时含空单元格、缺失哨兵 NA、真实零；另建一个柱图夹具验证聚合
    # 保留真实零（0 进入均值）而缺失行 complete-case 丢弃。所有断言都要求旧正常样例
    # （无真实零）不出现 missing_zero_tracking，保证正常输出逐字节不变。
    j_line = fresh("vz-jline-")
    mk_csv(j_line, "data.csv",
           "time,value,group\n1,0,A\n2,1.5,A\n3,,A\n4,2.0,A\n5,0,A\n6,NA,A\n"
           "7,3.0,A\n8,0,A\n9,1.0,B\n10,,B\n11,0,B\n12,2.5,B\n")
    mk_csv(j_line, "task.md", "请绘制 value 随 time 变化的趋势折线图，并说明空单元格与真实零的处理。\n")
    jdump(os.path.join(j_line, "case.json"),
          {"case_id": "j-line-zero-missing", "data_file": "data.csv",
           "output_contract": {"caption": None, "figure_paths": None, "chart_type": None}})
    rcJL, workJL, outJL, ctxJL = chain(j_line)
    mzJL = ctxJL["plan"].get("quality", {}).get("missing_zero_tracking", {})
    tJL = mzJL.get("totals") or {}
    colJL = (mzJL.get("columns") or {}).get("value") or {}
    pcolJL = next((c for c in (ctxJL["plan"].get("data", {}).get("columns") or [])
                   if c.get("name") == "value"), {})
    add("J1 prep 分开记空单元格 / 缺失哨兵 / 真实零（不把 0 当缺失）",
        mzJL.get("active") is True and tJL.get("empty_cells") == 2
        and tJL.get("missing_sentinels") == 1 and tJL.get("missing_total") == 3
        and tJL.get("real_zero") == 4 and colJL.get("both_present") is True
        and pcolJL.get("empty_cells") == 2 and pcolJL.get("missing_sentinels") == 1
        and pcolJL.get("real_zero") == 4,
        f"active={mzJL.get('active')} totals={tJL} col={colJL} pcol={pcolJL}")

    mz_itemJL = next((it for it in ctxJL["ver"].get("items", [])
                      if it.get("check") == "missing_zero_tracking"), {})
    want_capJL = ctxJL["drawn"].get("caption") or ""
    res_mzJL = ctxJL["res"].get("missing_zero_tracking") or {}
    add("J2 折线图：缺失处断线留白、真实零 0 保留；台账检查通过且写入 result.json",
        all(rcJL[k][0] == 0 for k in ("prep", "render", "check", "assemble"))
        and ctxJL["res"].get("status") == "ok"
        and mz_itemJL.get("result") == "pass"
        and (ctxJL["drawn"].get("missing_zero_tracking") or {}).get("line_gaps") == 3
        and (ctxJL["drawn"].get("missing_zero_tracking") or {}).get("zero_points_drawn") == 4
        and len(ctxJL["drawn"].get("lines") or []) == 5
        and "真实零" in want_capJL and "空单元格/缺失" in want_capJL
        and res_mzJL.get("active") is True
        and (ctxJL["res"].get("n", {}).get("missing_zero_tracking") or {}).get("policy", {}).get("real_zero")
        == "kept_as_numeric_zero"
        and any(a.get("name") == "missing_zero_policy"
                for a in ctxJL["res"].get("task_spec_assumptions", [])),
        f"rc={ {k: rcJL[k][0] for k in ('prep','render','check','assemble')} } "
        f"status={ctxJL['res'].get('status')} item={mz_itemJL.get('result')} "
        f"drawn_mz={ctxJL['drawn'].get('missing_zero_tracking', {}).get('line_gaps')}")

    # J3 负向注入：故意把台账改错，检查必须**指名**抓到；但它是软检查，不 blocked。
    dJL = jload(os.path.join(workJL, "drawn.json"))
    dJL["missing_zero_tracking"]["used_columns"]["value"]["real_zero"] += 1
    jdump(os.path.join(workJL, "drawn.json"), dJL)
    rc_injJL, so_injJL, _ = run([CHK, "--work", workJL, "--out", outJL])
    ver_injJL = jload(os.path.join(outJL, "verification.json"), {})
    add("J3 负向注入：篡改真实零台账 → missing_zero_tracking 被指名抓到（软伤、不新增硬门槛）",
        rc_injJL == 0 and ver_injJL.get("status") == "partial"
        and "missing_zero_tracking" in (ver_injJL.get("failed_soft") or [])
        and "missing_zero_tracking" not in (ver_injJL.get("failed_hard") or []),
        f"rc={rc_injJL} status={ver_injJL.get('status')} "
        f"failed_soft={ver_injJL.get('failed_soft')} failed_hard={ver_injJL.get('failed_hard')}")

    j_bar = fresh("vz-jbar-")
    mk_csv(j_bar, "data.csv",
           "category,value,group\nA,0,g1\nA,10,g1\nA,,g1\nB,0,g1\nB,,g1\nC,5,g1\nC,15,g1\n")
    mk_csv(j_bar, "task.md", "请比较各 category 的 value 均值，画出柱状图，并区分空单元格与真实零。\n")
    jdump(os.path.join(j_bar, "case.json"),
          {"case_id": "j-bar-zero-missing", "data_file": "data.csv",
           "output_contract": {"caption": None, "figure_paths": None, "chart_type": None}})
    rcJB, workJB, outJB, ctxJB = chain(j_bar)
    barsJB = {b["level"]: b for b in (ctxJB["drawn"].get("bars") or [])}
    mzJB = (ctxJB["plan"].get("quality") or {}).get("missing_zero_tracking") or {}
    add("J4 柱图聚合：真实零进入均值、缺失行丢弃（A=5 而非 3.33；B=0 可见）",
        all(rcJB[k][0] == 0 for k in ("prep", "render", "check", "assemble"))
        and ctxJB["res"].get("status") == "ok"
        and abs((barsJB.get("A") or {}).get("height", -1) - 5.0) < 1e-9
        and abs((barsJB.get("B") or {}).get("height", -1) - 0.0) < 1e-9
        and abs((barsJB.get("C") or {}).get("height", -1) - 10.0) < 1e-9
        and (barsJB.get("A") or {}).get("n") == 2
        and (barsJB.get("B") or {}).get("n") == 1
        and (ctxJB["drawn"].get("dropped_rows") or {}).get("count") == 2
        and (mzJB.get("totals") or {}).get("real_zero") == 2
        and (mzJB.get("totals") or {}).get("missing_total") == 2,
        f"rc={ {k: rcJB[k][0] for k in ('prep','render','check','assemble')} } "
        f"bars={ {k: (v.get('height'), v.get('n')) for k, v in barsJB.items()} } "
        f"dropped={(ctxJB['drawn'].get('dropped_rows') or {}).get('count')} totals={mzJB.get('totals')}")

    # J5 反向保护：既有不含真实零的正常样例不启用该字段，输出结构保持原样
    no_mz_demo = ("missing_zero_tracking" not in (ctxB["plan"].get("quality") or {})
                  and "missing_zero_tracking" not in ctxB["res"]
                  and all(it.get("check") != "missing_zero_tracking"
                          for it in ctxB["ver"].get("items", [])))
    no_mz_wide = "missing_zero_tracking" not in (planW.get("quality") or {})
    add("J5 无真实零的正常样例（demo/wide）不启用 missing_zero_tracking（正常输出逐字节兼容）",
        no_mz_demo and no_mz_wide and ctxB["res"].get("status") == "ok",
        f"demo={no_mz_demo} wide={no_mz_wide} status={ctxB['res'].get('status')}")

    # ================= H 汇总 ===============
    npass = sum(1 for c in checks if c["status"] == "pass")
    nfail = sum(1 for c in checks if c["status"] == "fail")
    report = {
        "schema": "viz-selftest/v1",
        "checks_passed": npass, "checks_failed": nfail, "checks_total": len(checks),
        "assertions": len(checks),
        "failed": [c["check"] for c in checks if c["status"] == "fail"],
        "items": checks,
    }
    if args.json:
        # 硬规矩：自检报告**不许留在包里**（题面明令不交正式测试输出）。
        # 传进来的路径若落在包目录内，就自动改写到临时目录并说明。
        target = os.path.abspath(args.json)
        if target.startswith(os.path.abspath(ROOT) + os.sep):
            target = os.path.join(tempfile.gettempdir(),
                                  os.path.basename(args.json))
            print(f"[note] 自检报告不写进包内，改写到 {target}")
        jdump(target, report)
    for c in checks:
        print(f"[{'PASS' if c['status'] == 'pass' else 'FAIL'}] {c['check']}"
              + (f"  —— {c['detail']}" if c["status"] == "fail" else ""))
    print(json.dumps({"assertions": len(checks), "passed": npass, "failed": nfail}))
    return 0 if nfail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

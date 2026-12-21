#!/usr/bin/env python3
"""tests/check_skill_md.py —— 一致性核验：SKILL.md 点名的检查名必须在代码里真的存在。

这是"写不出验证方式的断言就别写"这条铁律的自动闸门：
SKILL.md 里凡是被反引号包起来、看起来像检查名的标识符，都必须能在
viz_check.HARD（硬检查）或代码里 hard=False 的软检查里找到；
反过来，HARD 里的每条检查也必须在 SKILL.md 的判据表里被点名。

用法：python tests/check_skill_md.py [--json report.json]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import viz_check as C  # noqa: E402

CHECK_RE = re.compile(r"^[a-z][a-z0-9_]{5,}$")


def code_check_names():
    """代码里**真的发出**的检查名（v.check / v.skip 的第一参数）。

    不靠 `hard=False` 字样来认软检查：绝大多数 advisory 检查是**默认软**
    （只有出现在 HARD 里的才是硬），所以这里直接从调用点抓名字。
    """
    src = open(os.path.join(ROOT, "scripts", "viz_check.py"), encoding="utf-8").read()
    names = set(re.findall(r'v\.(?:check|skip)\(\s*"([a-z][a-z0-9_]+)"', src))
    names |= set(re.findall(r'v\.(?:check|skip)\(\s*\n\s*f?"([a-z][a-z0-9_]+)"', src))
    return names


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    args = ap.parse_args()
    md = open(os.path.join(ROOT, "SKILL.md"), encoding="utf-8").read()

    checks = []

    def add(name, ok, detail=""):
        checks.append({"check": name, "status": "pass" if ok else "fail",
                       "detail": str(detail)[:400]})

    m = re.match(r"^---\n(.*?)\n---\n", md, re.S)
    add("frontmatter 存在且在最前面", bool(m),
        (m.group(1)[:120] if m else md[:80]))
    fm = m.group(1) if m else ""
    add("frontmatter 有 name", bool(re.search(r"^name:\s*\S", fm, re.M)),
        re.search(r"^name:.*$", fm, re.M).group(0) if re.search(r"^name:", fm, re.M) else "")
    desc = re.search(r"^description:\s*(.+)$", fm, re.M)
    add("frontmatter 有 description 且长度 ≥ 80 字符",
        bool(desc) and len(desc.group(1)) >= 80,
        f"len={len(desc.group(1)) if desc else 0}")
    if desc:
        triggers = ["可视化", "出图", "画图", "图注", "导出", "配色"]
        add("description 写明了触发场景（含多个触发词）",
            sum(1 for t in triggers if t in desc.group(1)) >= 4,
            f"hits={[t for t in triggers if t in desc.group(1)]}")

    hard = set(C.HARD)
    all_code = code_check_names()
    soft = all_code - hard
    known = hard | soft

    # 候选一：**"检查"列**里的名字（只有表头带「检查」两字的表才是判据表；
    # 只认这一列，避免把图型名/字段名/错误码当成检查名）。
    def tables(text):
        rows, cur = [], []
        for line in text.splitlines():
            s = line.strip()
            if s.startswith("|") and s.endswith("|"):
                cur.append([c.strip() for c in s.strip("|").split("|")])
            else:
                if cur:
                    rows.append(cur)
                cur = []
        if cur:
            rows.append(cur)
        return rows

    table_checks, seen_tables = set(), 0
    for tb in tables(md):
        if len(tb) < 3:
            continue
        header = tb[0]
        if "检查" not in header:
            continue
        seen_tables += 1
        idx = header.index("检查")
        for row in tb[2:]:
            if idx >= len(row):
                continue
            for tok in re.findall(r"`([a-z][a-z0-9_]+)`", row[idx]):
                if CHECK_RE.match(tok):
                    table_checks.add(tok)
    add("找到了判据表（表头含「检查」列）", seen_tables >= 1, f"tables={seen_tables}")
    unknown = sorted(t for t in table_checks if t not in known)
    add("判据表里点名的检查名全部在代码里存在（无凭空断言）", not unknown,
        f"unknown={unknown} n_table_checks={len(table_checks)}")

    not_documented = sorted(hard - table_checks)
    add("HARD 里的每条硬检查都在判据表里被点名过", not not_documented,
        f"missing_in_table={not_documented}")

    # 候选二：SKILL.md 里点名的**拒绝原因字符串**必须在渲染器里真的抛出来
    code_all = ""
    for fn in ("viz_prep.py", "viz_render.py", "viz_check.py", "viz_assemble.py"):
        code_all += open(os.path.join(ROOT, "scripts", fn), encoding="utf-8").read()
    reasons = sorted(t for t in set(re.findall(r"`([a-z][a-z0-9_]*_[a-z0-9_]+)`", md))
                     if t.endswith(("_x", "_bin", "_columns", "_rows", "_groups",
                                    "_failed", "_column", "_chart"))
                     and t not in known)
    missing_reason = [r for r in reasons if r not in code_all]
    add("SKILL.md 里点名的拒绝原因/错误码在代码里真的存在", not missing_reason,
        f"checked={reasons} missing={missing_reason}")

    tables = md.count("|---")
    add("SKILL.md 含判据表与失败模式表", tables >= 4 and "| 症状 | 动作 |" in md,
        f"tables={tables}")
    add("SKILL.md 写明三个状态与退出码",
        md.count("blocked") >= 2 and ("rc 2" in md or "退出码 2" in md)
        and "partial" in md and "status = ok" in md, "status section")
    add("SKILL.md 有明确的边界（不支持清单 + 不白卷的退路）",
        "不做" in md and ("双纵轴" in md or "双轴" in md) and "退到" in md,
        "boundary section")
    # ★ 本版核心口径必须在文档里被明说，否则读的人会以为"有瑕疵就该删图"
    add("SKILL.md 明写「案例点名要的图型一律画出来，绝不白卷」",
        "白卷" in md and "warnings" in md, "policy section")
    add("SKILL.md 的硬伤清单与代码 HARD 条数一致（防两边各说一套）",
        hard and len(hard) == len(table_checks & hard),
        f"hard={len(hard)} in_table={len(table_checks & hard)}")
    # ★ 文档诚实：不写应试/分数式口吻（构造模式串，避免检查器自身留下被禁字样）
    scored = ["33" + " 分", "33" + "分", "计分" + "事实", "直接" + "掉", "算" + "分"]
    doc_files = ["SKILL.md", "SUBMISSION.md", "README.md"]
    ref_dir = os.path.join(ROOT, "references")
    if os.path.isdir(ref_dir):
        doc_files += [os.path.join("references", f) for f in sorted(os.listdir(ref_dir))
                      if f.endswith(".md")]
    hits = []
    for rel in doc_files:
        p = os.path.join(ROOT, rel)
        if not os.path.exists(p):
            continue
        txt = open(p, encoding="utf-8").read()
        for pat in scored:
            if pat in txt:
                hits.append((rel, pat))
    add("文档不含应试口吻（分数暗示/掉分/算分等）", not hits, f"hits={hits}")

    rep = {"schema": "viz-skill-md-check/v1",
           "checks_passed": sum(1 for c in checks if c["status"] == "pass"),
           "checks_total": len(checks),
           "failed": [c["check"] for c in checks if c["status"] == "fail"],
           "hard_checks_in_code": len(hard), "soft_checks_in_code": len(soft),
           "items": checks}
    if args.json:
        with open(args.json, "w", encoding="utf-8", newline="\n") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
            f.write("\n")
    for c in checks:
        print(f"[{'PASS' if c['status'] == 'pass' else 'FAIL'}] {c['check']}"
              + (f"  —— {c['detail']}" if c["status"] == "fail" else ""))
    print(json.dumps({"passed": rep["checks_passed"], "total": rep["checks_total"],
                      "failed": rep["failed"]}))
    return 0 if not rep["failed"] else 1


if __name__ == "__main__":
    sys.exit(main())

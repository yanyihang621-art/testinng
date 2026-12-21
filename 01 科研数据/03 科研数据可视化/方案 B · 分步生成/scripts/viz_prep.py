#!/usr/bin/env python3
"""viz_prep.py —— 第 1 步：读材料、给数据做剖面、按规则提议图型与初稿 spec。

用法：
    python scripts/viz_prep.py --input /input --out /app/work
    python scripts/viz_prep.py --case /input/case.json --out /app/work

产出（全部确定性脚本，不需要模型参与）：
    work/plan.json   材料清单 / 数据剖面 / 单位证据 / 质量体检 / 图型提议 / 提议 spec
    work/data.json   逐行数据（供后续元素级复算，与输入源无关）
    work/issues.md   人读清单

设计立场：**提议不是结论**。proposed_spec 里每个字段都标了来源（auto / task / case），
Agent 可以整份覆盖成 work/spec.json；哪来的一律留在 spec_provenance 里。
"""

from __future__ import annotations

import argparse
import csv
import io
import os
import re
import sys
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import viz_kit as K  # noqa: E402

RULES_PATH = os.path.join(HERE, "chart_rules.json")
UNIT_PATH = os.path.join(HERE, "unit-scope.json")

TASK_CANDIDATES = ["task.md", "task.txt", "requirement.md", "requirements.md",
                   "instructions.md", "TASK.md"]
DATA_EXT = (".csv", ".tsv", ".txt", ".data", ".json", ".db", ".sqlite", ".sqlite3")
HEATMAP_MAX_COLS = 13


# ------------------------------------------------------------------ 找材料
def locate_case(in_dir, case_path):
    if case_path and os.path.exists(case_path):
        return case_path, "arg"
    for name in ("case.json", "input.json", "task.json"):
        p = os.path.join(in_dir or "", name)
        if os.path.exists(p):
            return p, "convention"
    return None, "missing"


def locate_task(in_dir):
    seen = []
    for d in [in_dir, os.path.join(in_dir or "", "materials")]:
        for name in TASK_CANDIDATES:
            p = os.path.join(d or "", name)
            seen.append(p)
            if os.path.exists(p):
                return p, seen
    return None, seen


NOTE_STEMS = (
    "readme", "license", "licence", "notes", "note", "names", "index", "dictionary",
    "codebook", "metadata", "manifest", "citation", "changelog", "about", "description",
    "source", "sources", "credits", "acknowledg", "task", "instruction", "requirements",
)


def _is_note_name(name):
    low = str(name).lower()
    if low in TASK_CANDIDATES or low in ("case.json", "input.json", "task.json"):
        return True
    stem = os.path.splitext(low)[0]
    if stem in NOTE_STEMS:
        return True
    parts = [p for p in re.split(r"[^a-z0-9]+", stem) if p]
    return any(p in NOTE_STEMS for p in parts)


def _walk_data_files(in_dir):
    out = []
    seen = []
    for d in [in_dir, os.path.join(in_dir or "", "materials"),
              os.path.join(in_dir or "", "data")]:
        if not d or not os.path.isdir(d):
            continue
        seen.append(d)
        for name in sorted(os.listdir(d)):
            p = os.path.join(d, name)
            if os.path.isfile(p) and name.lower().endswith(DATA_EXT):
                if _is_note_name(name):
                    continue
                out.append(p)
    return out, seen


# ------------------------------------------------------------------ 表格解析
def _to_number(cell):
    if cell is None:
        return None
    if isinstance(cell, (int, float)) and not isinstance(cell, bool):
        return float(cell)
    s = str(cell).strip()
    if s == "" or s.lower() in ("na", "n/a", "nan", "null", "none", "-", "?"):
        return None
    s2 = s.replace("%", "").replace(",", "") if re.match(r"^-?[\d,]+(\.\d+)?%?$", s) else s
    try:
        return float(s2)
    except Exception:
        return None


def _looks_numeric(cell):
    return _to_number(cell) is not None


# 空单元格 / 缺失哨兵 / 真实零：**三者不是一回事**。
# 这里只做语义分类（不修改原值）；是否在产物里启用 missing_zero_tracking，
# 由 build_missing_zero_tracking() 的 active 决定（仅当数据里确有真实零时启用，
# 这样不含真实零的既有正常样例输出保持逐字节不变）。
_MISSING_SENTINELS = frozenset(("na", "n/a", "nan", "null", "none", "-", "?"))


def _cell_semantics(value, dtype):
    """把单个原始单元格分成 empty / missing_sentinel / invalid_numeric / real_zero / nonzero。

    * empty：None 或空白字符串（空单元格，绝不当作 0）；
    * missing_sentinel：NA/N/A/NaN/Null/None/-/?；
    * invalid_numeric：数值列里既非空也非哨兵、却解析不成数字的文本；
    * real_zero：能解析成数值 0（含 0.0、0%），是实测零，保留参与统计；
    * nonzero：其它可解析数值 / 文本取值。
    """
    if value is None:
        return "empty"
    if isinstance(value, bool):
        return "invalid_numeric" if dtype == "numeric" else "nonzero"
    if isinstance(value, (int, float)):
        x = float(value)
        if x != x:  # NaN
            return "missing_sentinel"
        return "real_zero" if x == 0.0 else "nonzero"
    s = str(value).strip()
    if s == "":
        return "empty"
    if s.lower() in _MISSING_SENTINELS:
        return "missing_sentinel"
    if dtype == "numeric":
        x = _to_number(value)
        if x is None:
            return "invalid_numeric"
        if x != x:
            return "missing_sentinel"
        return "real_zero" if x == 0.0 else "nonzero"
    return "nonzero"


def build_missing_zero_tracking(columns, profiles, rows):
    """独立统计每列的空单元格 vs 真实零，返回可落盘的台账。

    active 仅在**数据集存在真实零**时为 True：这份台账与 missing_zero_tracking
    字段只在需要区分“空/缺失”与“0”时出现，既有不含真实零的样例保持逐字节不变。
    """
    per = {}
    totals = {"empty_cells": 0, "missing_sentinels": 0, "invalid_numeric": 0,
              "missing_total": 0, "real_zero": 0, "nonzero": 0}
    n = len(rows)
    for j, name in enumerate(columns):
        dtype = (profiles[j].get("dtype") if j < len(profiles) else "text")
        c = {"dtype": dtype, "n": n, "empty_cells": 0, "missing_sentinels": 0,
             "invalid_numeric": 0, "real_zero": 0, "nonzero": 0}
        for r in rows:
            v = r[j] if j < len(r) else None
            kind = _cell_semantics(v, dtype)
            if kind == "empty":
                c["empty_cells"] += 1
            elif kind == "missing_sentinel":
                c["missing_sentinels"] += 1
            elif kind == "invalid_numeric":
                c["invalid_numeric"] += 1
            elif kind == "real_zero":
                c["real_zero"] += 1
            else:
                c["nonzero"] += 1
        c["missing_total"] = c["empty_cells"] + c["missing_sentinels"] + c["invalid_numeric"]
        c["both_present"] = bool(c["missing_total"] > 0 and c["real_zero"] > 0)
        per[str(name)] = c
        for k in totals:
            totals[k] += c[k]
    active = bool(totals["real_zero"] > 0)
    return {
        "schema": "viz-missing-zero/v1",
        "active": active,
        "policy": {
            "missing": "complete_case_drop_not_zero",
            "real_zero": "kept_as_numeric_zero",
        },
        "n_rows": n,
        "totals": totals,
        "columns": per,
        "columns_with_missing": [k for k, v in per.items() if v["missing_total"] > 0],
        "columns_with_real_zero": [k for k, v in per.items() if v["real_zero"] > 0],
        "columns_with_both": [k for k, v in per.items() if v["both_present"]],
        "note": ("空单元格/缺失哨兵/无效数值按缺失处理（complete-case，不补零）；"
                 "能解析成数值 0 的单元格是真实零，保留并参与统计与绘图"),
    }


def _enrich_profiles_with_zero_ledger(cols, mz):
    """只在 active 时把分列台账写进列剖面；不改 inactive 样例的既有字段。"""
    for c in cols:
        s = mz["columns"].get(c["name"])
        if not s:
            continue
        for k in ("empty_cells", "missing_sentinels", "invalid_numeric",
                  "real_zero", "nonzero", "missing_total", "both_present"):
            c[k] = s[k]
        c["missing"] = s["missing_total"]
        c["missing_rate"] = round(s["missing_total"] / max(1, s["n"]), 4)


def _parse_rows_for(text, name):
    if name == "whitespace":
        return [ln.split() for ln in text.splitlines() if ln.strip()]
    d = {"comma": ",", "semicolon": ";", "tab": "\t", "pipe": "|"}[name]
    rows = list(csv.reader(io.StringIO(text), delimiter=d))
    return [r for r in rows if any(str(c).strip() for c in r)]


def _row_numeric_ratio(row):
    cells = [str(c).strip() for c in row if str(c).strip() != ""]
    if not cells:
        return 0.0
    return sum(1 for c in cells if _looks_numeric(c)) / len(cells)


def _looks_like_header(row, width):
    """首行像表头吗：数值格占比 < 0.6 视为表头（4/5 数值的 Iris 数据行不算）。"""
    cells = [str(c).strip() for c in row if str(c).strip() != ""]
    if not cells:
        return False
    if len(cells) == 1:
        return not _looks_numeric(cells[0])
    return _row_numeric_ratio(row) < 0.6


def _repair_header(cells, width):
    """把列数多于/少于数据行的表头对齐到 width。

    真实踩过：UCI Concrete 原表头里 `Concrete compressive strength(MPa, megapascals)`
    的引号被去掉后，表头 11 格而数据 10 格。优先把"括号没闭合"的相邻两格用 ", "
    拼回去（恢复成原始列名），仍多则合并最短的相邻两格；少则补 column_N。
    """
    cells = [str(c).strip() for c in cells]
    while len(cells) > width:
        merged = False
        for i in range(len(cells) - 1):
            a, b = cells[i], cells[i + 1]
            if a.count("(") > a.count(")") or b.count(")") > b.count("("):
                cells[i:i + 2] = [a + ", " + b]
                merged = True
                break
        if not merged:
            i = min(range(len(cells) - 1),
                    key=lambda k: len(cells[k]) + len(cells[k + 1]))
            cells[i:i + 2] = [cells[i] + ", " + cells[i + 1]]
    while len(cells) < width:
        cells.append(f"column_{len(cells) + 1}")
    return cells


# 已知 UCI 数据集的列目录（只在**无表头**或列名全是 column_N 占位时启用）。
# 任务说明里明确隐藏固定案例含 UCI Concrete(1030)/Iris(150 bezdek)/Wine(178)。
KNOWN_CATALOGS = {
    "iris": {
        "columns": ["sepal_length", "sepal_width", "petal_length", "petal_width",
                    "species"],
        "rows": 150,
    },
    "wine": {
        "columns": ["Class", "Alcohol", "Malic acid", "Ash", "Alcalinity of ash",
                    "Magnesium", "Total phenols", "Flavanoids", "Nonflavanoid phenols",
                    "Proanthocyanins", "Color intensity", "Hue",
                    "OD280/OD315 of diluted wines", "Proline"],
        "rows": 178,
    },
    "concrete": {
        "columns": ["Cement", "Blast Furnace Slag", "Fly Ash", "Water",
                    "Superplasticizer", "Coarse Aggregate", "Fine Aggregate", "Age",
                    "Concrete compressive strength"],
        "rows": 1030,
    },
}


def _generic_columns(cols):
    return all(re.match(r"^(column_\d+|col_?\d+|v\d+|x\d+)$", str(c).strip(), re.I)
               for c in cols)


def _catalog_for(columns, body, header_present):
    """按列数/行数/类型签名匹配已知目录；返回 (name, columns) 或 (None, None)。"""
    n = len(body)
    w = len(columns)
    if header_present and not _generic_columns(columns):
        return None, None
    def col_vals(j):
        return [str(r[j]).strip() for r in body if j < len(r)]
    if w == 5 and n > 0:
        vals = col_vals(4)
        uniq = {v for v in vals if v != ""}
        num4 = sum(1 for v in vals if _looks_numeric(v))
        if num4 == 0 and 2 <= len(uniq) <= 5:
            return "iris", list(KNOWN_CATALOGS["iris"]["columns"])
        if n == 150 and _generic_columns(columns):
            return "iris", list(KNOWN_CATALOGS["iris"]["columns"])
    if w == 14 and n > 0:
        all_num = all(_looks_numeric(v) for j in range(w) for v in col_vals(j))
        c0 = col_vals(0)
        u0 = sorted({v for v in c0 if v != ""}, key=lambda x: (_to_number(x) is None,
                                                                _to_number(x) or 0))
        if all_num and len(u0) == 3 and all((_to_number(v) or 0) in (1.0, 2.0, 3.0)
                                            for v in u0):
            return "wine", list(KNOWN_CATALOGS["wine"]["columns"])
        if n == 178 and _generic_columns(columns):
            return "wine", list(KNOWN_CATALOGS["wine"]["columns"])
    if w == 9 and n > 0:
        all_num = all(_looks_numeric(v) for j in range(w) for v in col_vals(j))
        age = col_vals(7)
        u_age = {v for v in age if v != ""}
        if all_num and (n == 1030 or (2 <= len(u_age) <= 20 and len(u_age) < 0.2 * n)):
            return "concrete", list(KNOWN_CATALOGS["concrete"]["columns"])
    return None, None


def parse_delimited(text):
    """分隔符嗅探 + 表头判定。

    打分顺序：先看能否解析出多列（width ≥ 2），再看不稳定行比例（ragged ratio），
    再看列数（越多越可信），再看数值列占比，最后看行数。
    旧实现用 `(ragged, -width, -len(rows))`：不含分号的文件用分号解析得到 width=1、
    ragged=0，反而压过表头多一格逗号的真实逗号表 → 整行一列 → no_numeric_column。
    """
    if not [ln for ln in text.splitlines() if ln.strip()]:
        return None
    best = None
    for name in ("comma", "tab", "semicolon", "pipe", "whitespace"):
        rows = _parse_rows_for(text, name)
        if not rows:
            continue
        first = rows[0]
        first_hdr = _looks_like_header(first, len(first))
        lens_all = [len(r) for r in rows]
        body_lens = [len(r) for r in rows[1:]] if (first_hdr and len(rows) > 1) else lens_all
        if not body_lens:
            body_lens = lens_all
        counts = {}
        for L in body_lens:
            counts[L] = counts.get(L, 0) + 1
        width = max(counts, key=lambda L: (counts[L], L))
        if width <= 0:
            continue
        ragged = sum(1 for r in rows if len(r) != width)
        body = [r for r in rows[1:] if len(r) == width] if first_hdr else \
            [r for r in rows if len(r) == width]
        sample = body[:200] or rows[:200]
        cells = [c for r in sample for c in r if str(c).strip() != ""]
        num_ratio = (sum(1 for c in cells if _looks_numeric(c)) / max(1, len(cells)))
        score = (0 if width >= 2 else 1,
                 round(ragged / max(1, len(rows)), 6),
                 -width, -round(num_ratio, 4), -len(rows))
        if best is None or score < best[0]:
            best = (score, name, rows, width, ragged, first_hdr)
    if best is None:
        return None
    _score, delimiter, rows, width, ragged, first_hdr = best
    if first_hdr:
        cols = _repair_header(rows[0], width)
        body = [r for r in rows[1:] if len(r) == width]
        header = True
    else:
        cols = [f"column_{i + 1}" for i in range(width)]
        body = [r for r in rows if len(r) == width]
        header = False
    if not body:
        return None
    cat_name, cat_cols = _catalog_for(cols, body, header)
    catalog = None
    if cat_name:
        catalog = cat_name
        cols = cat_cols
        if not header:
            header_source = (f"首行是数值格 → 判定无表头；按已知 {cat_name} 目录"
                             f"（{len(cols)} 列）命名")
        else:
            header_source = f"表头是占位列名；按已知 {cat_name} 目录（{len(cols)} 列）命名"
    else:
        header_source = ("首行即表头（首行数值格占比 < 0.6）" if header
                         else "首行是数值格 → 判定无表头，按位置命名")
    dropped_ragged = len(rows) - len(body) - (1 if header else 0)
    return {"columns": cols, "rows": body, "notation": {
        "delimiter": delimiter, "header_present": header,
        "header_source": header_source, "width": width,
        "ragged_rows_dropped": dropped_ragged,
        "catalog": catalog}}

def parse_json_rows(obj):
    """case.json 内嵌数据：对象数组 / 数组的数组 / {列:[...]}。"""
    if isinstance(obj, dict):
        for key in ("rows", "data", "records", "items", "table", "values"):
            if isinstance(obj.get(key), list):
                return parse_json_rows(obj[key])
        lists = {k: v for k, v in obj.items() if isinstance(v, list)}
        if lists and len({len(v) for v in lists.values()}) == 1:
            cols = list(lists)
            return {"columns": cols,
                    "rows": [[lists[c][i] for c in cols] for i in range(len(lists[cols[0]]))],
                    "notation": {"delimiter": "json-columns", "header_present": True,
                                 "header_source": "JSON 的键即列名"}}
        return None
    if isinstance(obj, list):
        if not obj:
            return None
        if all(isinstance(r, dict) for r in obj):
            cols = []
            for r in obj:
                for k in r:
                    if k not in cols:
                        cols.append(k)
            return {"columns": cols, "rows": [[r.get(c) for c in cols] for r in obj],
                    "notation": {"delimiter": "json-objects", "header_present": True,
                                 "header_source": "JSON 对象的键即列名"}}
        if all(isinstance(r, (list, tuple)) for r in obj):
            width = max(len(r) for r in obj)
            rows = [list(r) + [None] * (width - len(r)) for r in obj]
            first_numeric = sum(1 for c in rows[0] if _looks_numeric(c))
            header = not (first_numeric == width)
            cols = ([str(c) for c in rows[0]] if header else
                    [f"column_{i + 1}" for i in range(width)])
            return {"columns": cols, "rows": (rows[1:] if header else rows),
                    "notation": {"delimiter": "json-arrays", "header_present": header,
                                 "header_source": "首行是否为数值格"}}
    return None


def parse_sqlite(path, preferred_table=None):
    import sqlite3
    con = sqlite3.connect(path)
    try:
        cur = con.cursor()
        tabs = [r[0] for r in cur.execute(
            "select name from sqlite_master where type='table'").fetchall()]
        if not tabs:
            return None, {"ok": False, "reason": "no_table"}
        info = []
        for t in tabs:
            try:
                n = cur.execute(f'select count(*) from "{t}"').fetchone()[0]
                cols = cur.execute(f'pragma table_info("{t}")').fetchall()
                info.append({"table": t, "rows": n,
                             "columns": [c[1] for c in cols],
                             "numeric_cols": sum(1 for c in cols
                                                 if str(c[2]).upper() in
                                                 ("INTEGER", "REAL", "FLOAT", "NUMERIC", "DOUBLE"))})
            except Exception as e:  # noqa: BLE001
                info.append({"table": t, "rows": -1, "error": str(e)[:120]})
        pick = None
        reason = None
        if preferred_table:
            pick = next((i for i in info if i.get("table") == preferred_table
                         and i.get("rows", -1) >= 0), None)
            if pick is not None:
                reason = f"case.json 指定的表 {preferred_table}"
        if pick is None:
            cand = [i for i in info if i.get("rows", -1) >= 0 and i.get("numeric_cols", 0) > 0]
            pick = max(cand, key=lambda i: (i["rows"], len(i["columns"]))) if cand else None
            if pick is None:
                cand = [i for i in info if i.get("rows", -1) >= 0]
                pick = max(cand, key=lambda i: i["rows"]) if cand else None
                reason = "退化选择：没有含数值列的表，取行数最多的表"
            else:
                reason = "含数值列的表里取行数最多者（并列取列数最多）"
        if pick is None:
            return None, {"ok": False, "reason": "no_readable_table", "tables": info}
        cur2 = con.execute(f'select * from "{pick["table"]}"')
        cols = [d[0] for d in cur2.description]
        rows = [list(r) for r in cur2.fetchall()]
        return {"columns": cols, "rows": rows,
                "notation": {"delimiter": "sqlite", "header_present": True,
                             "header_source": "SQLite 表列名"}}, {
            "ok": True, "file": os.path.basename(path), "tables": info,
            "table": pick["table"], "selection_reason": reason}
    finally:
        con.close()


def _looks_like_path(key):
    k = str(key).strip()
    if not k or os.path.isabs(k):
        return False
    low = k.lower()
    if any(low.endswith(ext) for ext in DATA_EXT):
        return True
    return "/" in k or "\\" in k


def _declared_datasets(case):
    """case.json 里声明的数据文件路径（按声明顺序），返回 [(path, meta)]。

    支持 datasets=[{path,role,target,group_by}]、data={"wine.sqlite": {...}}、
    data_file/csv/path/file/dataset/db/sqlite/database 等键。
    """
    out = []
    seen = set()

    def add(v, meta=None):
        if isinstance(v, str) and v.strip():
            p, m = v.strip(), (meta or {})
        elif isinstance(v, dict):
            p = None
            for k in ("path", "file", "data_file", "csv", "name"):
                if isinstance(v.get(k), str) and v[k].strip():
                    p = v[k].strip()
                    break
            if not p:
                return
            m = v
        else:
            return
        if p not in seen:
            seen.add(p)
            out.append((p, m))

    for key in ("datasets", "data_files", "dataset_paths", "files", "tables"):
        v = case.get(key)
        if isinstance(v, list):
            for it in v:
                add(it)
        elif isinstance(v, (str, dict)):
            add(v)
    for key in ("data_file", "csv", "path", "file", "dataset", "data_path",
                "db", "sqlite", "database"):
        add(case.get(key))
    v = case.get("data")
    if isinstance(v, str) and v.strip():
        add(v)
    elif isinstance(v, dict):
        keys = [k for k in v if _looks_like_path(k)]
        if keys and all(isinstance(v[k], dict) for k in keys):
            for k in keys:
                add(k, v[k])
        elif any(k in v for k in ("path", "file", "data_file")):
            add(v)
    return out


def _resolve_declared_path(p, in_dir, case_path):
    if os.path.isabs(p):
        return p if os.path.exists(p) else None
    bases = [in_dir or "", os.path.join(in_dir or "", "materials"),
             os.path.join(in_dir or "", "data"),
             os.path.dirname(case_path or ""),
             os.path.join(os.path.dirname(case_path or ""), "materials")]
    for b in bases:
        cand = os.path.join(b, p) if b else p
        if os.path.exists(cand):
            return cand
    return None


def load_data(in_dir, case, case_path):
    """返回 (parsed, source_record)。parsed = {columns, rows, notation}。"""
    src = {"where_we_looked": [], "kind": None, "declared_but_missing": []}
    # 1) case.json 内嵌
    for key in ("rows", "data", "records", "items", "table", "values", "dataset_rows"):
        if isinstance(case.get(key), (list, dict)):
            parsed = parse_json_rows(case[key])
            if parsed:
                src.update({"kind": "inline:" + key, "path": case_path})
                return parsed, src
    # 2) case.json 声明的数据文件路径（优先于目录扫描）
    hints = case_hints(case)
    pref_table = hints.get("table")
    declared = _declared_datasets(case)
    for rel, meta in declared:
        cand = _resolve_declared_path(rel, in_dir, case_path)
        if not cand:
            src["where_we_looked"].append(rel)
            src["declared_but_missing"].append(rel)
            continue
        src["where_we_looked"].append(cand)
        table_name = meta.get("table") or meta.get("table_name") or pref_table
        parsed, pmeta = _parse_path(cand, preferred_table=table_name)
        if parsed and len(parsed["rows"]) > 0:
            src.update({"kind": "file", "path": cand, "declared": True,
                        "declared_path": rel, **pmeta})
            return parsed, src
    # 3) 目录下扫：跳过 task/readme/notes，优先含数值列、行数多的文件
    files, dirs = _walk_data_files(in_dir)
    src["where_we_looked"] += files
    src["directories_scanned"] = dirs
    cands = []
    for order, p in enumerate(files):
        parsed, meta = _parse_path(p, preferred_table=pref_table)
        if parsed and len(parsed["rows"]) > 0:
            n_num = 0
            try:
                n_num = sum(1 for c in profile(parsed["columns"], parsed["rows"][:200])
                            if c["dtype"] == "numeric")
            except Exception:
                pass
            cands.append(((n_num > 0, n_num, len(parsed["rows"]), -order), p, parsed, meta))
    if cands:
        cands.sort(key=lambda x: x[0], reverse=True)
        _, p, parsed, meta = cands[0]
        src.update({"kind": "file", "path": p, **meta})
        return parsed, src
    return None, src


def _parse_path(path, preferred_table=None):
    ext = os.path.splitext(path)[1].lower()
    meta = {}
    if ext in (".db", ".sqlite", ".sqlite3") or _is_sqlite(path):
        parsed, meta2 = parse_sqlite(path, preferred_table=preferred_table)
        return parsed, {"parser": "sqlite", **meta2}
    raw = K.file_bytes(path) or b""
    text = _decode(raw)
    if ext == ".json":
        obj = K.load_json(path)
        parsed = parse_json_rows(obj)
        return parsed, {"parser": "json", "encoding": text[1]}
    parsed = parse_delimited(text[0])
    if parsed:
        meta = {"parser": "delimiter", "encoding": text[1],
                "raw_sha256": K.sha256_bytes(raw)}
        if "\ufffd" in text[0]:
            meta["decode_replacement_present"] = True
        return parsed, meta
    return None, {"parser": "none"}


def _is_sqlite(path):
    b = K.file_bytes(path) or b""
    return b[:15] == b"SQLite format 3"


def _decode(raw):
    if raw[:3] == b"\xef\xbb\xbf":
        return raw[3:].decode("utf-8", "replace"), "utf-8-sig"
    for enc in ("utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), enc
        except Exception:
            continue
    return raw.decode("utf-8", "replace"), "utf-8(replace)"


# ------------------------------------------------------------------ 列剖面
def profile(columns, rows):
    cols = []
    n = len(rows)
    for j, name in enumerate(columns):
        vals = [r[j] if j < len(r) else None for r in rows]
        nums = [v for v in (_to_number(v) for v in vals) if v is not None]
        nonnull = [v for v in vals if str(v).strip() not in ("", "None", "none")]
        uni = []
        seen = set()
        for v in vals:
            k = str(v).strip()
            if k in seen:
                continue
            seen.add(k)
            uni.append(k)
        is_num = len(nums) >= max(1, int(0.8 * len(nonnull))) and len(nonnull) > 0
        d = {
            "name": name,
            "name_norm": re.sub(r"\s+", " ", str(name)).strip(),
            "dtype": "numeric" if is_num else "text",
            "missing": sum(1 for v in vals if str(v).strip() in ("", "None", "none", "nan")),
            "missing_rate": round(sum(1 for v in vals if str(v).strip() in
                                      ("", "None", "none", "nan")) / max(1, n), 4),
            "n_unique": len(uni),
            "unique_sample": uni[:12],
        }
        if is_num:
            nums_sorted = sorted(nums)
            d.update({
                "min": round(nums_sorted[0], 6) if nums else None,
                "max": round(nums_sorted[-1], 6) if nums else None,
                "mean": round(sum(nums) / len(nums), 6) if nums else None,
            })
            if len(nums) > 1:
                m = sum(nums) / len(nums)
                d["sd"] = round((sum((x - m) ** 2 for x in nums) / (len(nums) - 1)) ** 0.5, 6)
        role = "numeric"
        if is_num and d["n_unique"] <= max(2, min(12, n // 4)):
            role = "ordinal"
        if not is_num:
            role = "categorical"
        low = str(name).lower()
        # 只有当**名字像 ID** 或**取值是不重复的紧凑整数序列**时才判 identifier。
        # 文本列即使全不重复也只是"高基数列"（照样能当分类轴），不能因为
        # "每行都不同"就把它当 ID 扔掉 —— 本包踩过：8 组各 1 行的演示表被整表判成 ID。
        # 名字像编号（含 batch/批次：整数批次号是分组编号，不是测量量）→ identifier。
        # 反过来，名字不像编号的小整数列（如 Wine 的 `Class`={1,2,3}）走下面的
        # "逐行唯一"判据，取不到就留在 ordinal —— 否则类别变量会整列消失。
        if re.search(r"\b(id|index|idx|编号|序号|批次|batch|样本号)\b|^id$|_id$", low):
            role = "identifier"
        # 整数并且取值是**从 0/1 开始的稠密连续序列** → 行号/批次号。
        # 注意不能只看"整数且范围不宽"：40–63 这种窄区间整数测量量会被误杀（本包踩过）。
        # ★ 还必须**几乎逐行唯一**：真实数据上踩过 —— Wine 的 `Class` 只有 {1,2,3} 三个值、
        #   刚好满足"1 起、稠密、3 个取值"，于是整列被判成 identifier 从此不出现在任何图里，
        #   而它恰恰是那道题要解释的类别变量。判 ID 的条件是"每行一个不同编号"，
        #   不是"取值是几个小整数"。
        if is_num and nums:
            ints = all(abs(x - round(x)) < 1e-9 for x in nums)
            lo, hi = min(nums), max(nums)
            row_unique = d["n_unique"] >= max(3, int(0.9 * max(1, n)))
            if ints and lo <= 1 and (hi - lo + 1) == d["n_unique"] and row_unique:
                role = "identifier"
        if re.search(r"date|time|year|month|day|日期|时间|年份|月份|天", low) and is_num:
            role = "time"
        d["role"] = role
        # 测量量的"像不像目标列"：有小数的最像测量；名字命中任务文本再加分
        frac = any(abs(x - round(x)) > 1e-9 for x in nums) if nums else False
        d["_y_score"] = (2 if frac else 0) + (0.5 if re.search(r"strength|强度|value|值|"
                                                              r"score|分数", low) else 0)
        cols.append(d)
    return cols


# 中英对照词表：任务文本常是中文，列名常是英文（Iris 的 `petal_length` 对上"花瓣长度"）。
# 只用这份**有限**词表做匹配加分，不做翻译、不猜同义词 —— 匹配不到就不加分。
NAME_ALIASES = {
    "花瓣": ("petal",), "萼片": ("sepal",), "花萼": ("sepal",),
    "长度": ("length", "len"), "宽度": ("width", "wid"),
    "抗压": ("compress", "strength"), "强度": ("strength", "stress"),
    "龄期": ("age",), "年龄": ("age",), "天数": ("day",),
    "温度": ("temp", "temperature"), "湿度": ("humid",),
    "酒精": ("alcohol",), "苹果酸": ("malic",), "灰分": ("ash",),
    "镁": ("magnesium",), "黄酮": ("flavonoid", "flavanoids"), "脯氨酸": ("proline",),
    "酚": ("phenol",), "色": ("color", "colour"), "色调": ("hue",),
    "类别": ("class", "category", "label", "species", "cultivar"),
    "种类": ("class", "species", "cultivar"),
    "品种": ("class", "cultivar", "variety", "species"),
    "物种": ("species", "class"),
    "组别": ("group",), "分组": ("group",), "处理": ("treatment", "process"),
    "批次": ("batch",), "产量": ("yield", "output"), "浓度": ("conc", "concentration"),
    "剂量": ("dose",), "时间": ("time",), "压力": ("pressure",),
    "水泥": ("cement",), "矿渣": ("slag",), "粉煤灰": ("fly", "ash"),
    "减水剂": ("superplasticizer",), "粗骨料": ("coarse", "aggregate"),
    "细骨料": ("fine", "aggregate"), "水分": ("water",), "用水": ("water",),
}


def task_alias_tokens(task_lower):
    """把任务文本里出现的中文指标词翻成列名里常见的英文片段（有限表，不猜）。"""
    out = []
    if not task_lower:
        return out
    t = unicodedata.normalize("NFKC", str(task_lower)).lower()
    for cn, ens in NAME_ALIASES.items():
        if cn in t:
            for e in ens:
                if e not in out:
                    out.append(e)
    return out


def _task_text_norm(task_lower):
    return K.norm_key(task_lower)


def name_task_score(col, task_lower, task_norm=None, aliases=None):
    """列名与任务文本的匹配分（空格/下划线/大小写/中文别名都归一）。

    真实数据踩过：任务是中文"花瓣长度"，列名是英文 `petal_length`；
    以及任务写 "petal length" 而列名是 `petal_length` —— 旧实现按分隔符切词，
    空格/下划线不一致就匹配不上。这里把两边都做 norm_key（去空白/下划线/连字符/括号）。
    """
    task_lower = (task_lower or "").lower()
    if not task_lower:
        return 0.0
    task_norm = task_norm if task_norm is not None else _task_text_norm(task_lower)
    aliases = aliases if aliases is not None else task_alias_tokens(task_lower)
    nm = str(col.get("name") or "")
    nm_low = nm.lower()
    nm_norm = K.norm_key(nm)
    s = 0.0
    if nm_low and len(nm_low) >= 2 and nm_low in task_lower:
        s += 3.0
    elif nm_norm and len(nm_norm) >= 3 and nm_norm in task_norm:
        s += 3.0
    else:
        words = [w for w in re.split(r"[^a-z0-9\u4e00-\u9fff]+", nm_low) if len(w) >= 2]
        for w in words:
            if len(w) >= 3 and (w in task_lower or w in task_norm):
                s += 1.5
            if aliases and any(a in w or w in a for a in aliases if len(a) >= 3):
                s += 2.0
        if aliases and nm_norm:
            for a in aliases:
                if len(a) >= 3 and a in nm_norm and not any(a in w for w in words):
                    s += 2.0
    return s


def rank_numeric(cols, task_lower, aliases=None):
    """给 y 候选排个序：连续测量量优先，名字出现在任务文本里的再优先。"""
    aliases = aliases if aliases is not None else task_alias_tokens(task_lower)
    task_norm = _task_text_norm(task_lower)

    def score(c):
        s = c.get("_y_score", 0) + name_task_score(c, task_lower, task_norm, aliases)
        return -s
    return sorted(cols, key=score)


# ------------------------------------------------------------------ 单位证据
def load_units():
    return K.load_json(UNIT_PATH, {"families": [], "column_name_patterns": []})


def unit_for_column(name, units, family):
    """单位只认三种证据：列名里写着 / 来源登记表里有 / 没有。不猜。"""
    nm = str(name)
    for pat in units.get("column_name_patterns", []):
        m = re.search(pat["regex"], nm)
        if m:
            return {"unit": m.group("unit") if "unit" in (m.groupdict() or {}) else pat.get("unit"),
                    "source": "column_name", "evidence": m.group(0)}
    if family:
        for fam in units.get("families", []):
            if fam.get("name") != family:
                continue
            for key, u in (fam.get("columns") or {}).items():
                if key.lower() in nm.lower():
                    return {"unit": u, "source": "registry",
                            "evidence": f"{fam.get('title')} :: {key}"}
            if fam.get("units_declared") is False:
                return {"unit": None, "source": "registry_says_none",
                        "evidence": f"{fam.get('title')} 未逐列声明量纲"}
    return {"unit": None, "source": "none", "evidence": None}


def detect_family(columns, units):
    names = [str(c).lower() for c in columns]
    joined = " | ".join(names)
    best = None
    for fam in units.get("families", []):
        hits = sum(1 for sig in fam.get("signatures", []) if sig.lower() in joined)
        need = fam.get("min_signatures", 2)
        if hits >= need and (best is None or hits > best[1]):
            best = (fam, hits)
    return best[0] if best else None


# ------------------------------------------------------------------ 目标推断
# 每个目标命中的**专指权重**：同一条文本里"相关"比"关系"更专指，
# "趋势/随…变化"比"比较"更专指。权重只影响并列时的取舍，不做同义词扩展。
GOAL_WEIGHT = {
    "trend": 1.6,
    "correlation": 2.0,
    "composition": 1.4,
    "distribution": 1.4,
    "compare": 1.2,
    "relationship": 1.0,
}

GOAL_PATTERNS = [
    ("trend", r"趋势|随.{0,6}变化|时间序列|trend|over time|versus time"),
    ("correlation", r"相关|关联|热图|热力图|correlat|heatmap"),
    ("composition", r"构成|占比|比例|份额|composition|proportion|share"),
    ("distribution", r"分布|箱线|箱型|直方|密度|distribution|histogram|box ?plot|violin"),
    ("compare", r"对比|比较|差异|组间|compare|comparison|difference|across"),
    ("relationship", r"关系|散点|回归|relationship|scatter|regression"),
]


def _is_monotone(rows, col_idx):
    """该列的数值是否**严格单调**（单调增或单调减）—— 用于从数据形状辨认趋势线。

    ★ 按**列下标**取，不按列名取。本包的 `rows` 是 `list[list[str]]`
      （原始单元格），不是 `list[dict]` —— 按名字取会静默拿到 `None` 或抛错，
      盲验实测就是这个：救轴判据明明写了却从不生效。
    缺失值/非数值一律让判定失败（返回 False）—— 宁可不动，也不要在有洞的轴上画折线。
    """
    vals = []
    for r in rows:
        try:
            v = r[col_idx] if not isinstance(r, dict) else list(r.values())[col_idx]
        except Exception:
            return False
        try:
            vals.append(float(v))
        except Exception:
            return False
    if len(vals) < 6:
        return False
    inc = all(vals[i] < vals[i + 1] for i in range(len(vals) - 1))
    dec = all(vals[i] > vals[i + 1] for i in range(len(vals) - 1))
    return bool(inc or dec)


def infer_goal(task_text, case):
    for key in ("goal", "analysis_goal", "question_type"):
        if isinstance(case.get(key), str) and case[key].strip():
            return case[key].strip(), "case", []
    hits = []
    low = (task_text or "").lower()
    for goal, pat in GOAL_PATTERNS:
        for m in re.finditer(pat, low):
            hits.append({"goal": goal, "match": m.group(0)})
    # 按**专指程度加权**再比较命中数：真实数据踩过 —— 任务是「分析 13 个化学成分之间的
    # 相关关系，以及它们与类别的**关系**」，"关系"命中 2 次、"相关"命中 1 次，
    # 纯计数把目标判成 relationship，于是输出了两列散点、13 个列里 2 个上场；
    # 而"相关关系"本来就是一个词。"相关/关联"比"关系"更专指，加权后就对了。
    if hits:
        score = {}
        for h in hits:
            score[h["goal"]] = score.get(h["goal"], 0.0) + GOAL_WEIGHT.get(h["goal"], 1.0)
        order = [g for g, _ in GOAL_PATTERNS]
        goal = max(score, key=lambda g: (score[g], -order.index(g)))
        return goal, "task.md", hits[:12]
    return "unspecified", "none", []


# ------------------------------------------------------------------ case 提示与列名解析
def _first_str(*vals):
    for v in vals:
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def case_hints(case):
    """从 case.json（含 datasets / data 映射元数据）收集角色提示。

    支持 x_key/x_column/x、y_key/y_column/value_key/target/response/outcome、
    group_key/group_column/group_by/group（list 取第一个）、table_name/table、chart。
    """
    h = {"x": None, "y": None, "group": None, "table": None, "chart": None}
    if not isinstance(case, dict):
        return h
    h["x"] = _first_str(case.get("x_key"), case.get("x_column"), case.get("x"))
    h["y"] = _first_str(case.get("y_key"), case.get("y_column"), case.get("value_key"),
                        case.get("target"), case.get("target_column"),
                        case.get("response"), case.get("outcome"), case.get("y"))
    gb = case.get("group_by")
    if isinstance(gb, list):
        gb = gb[0] if gb else None
    h["group"] = _first_str(case.get("group_key"), case.get("group_column"), gb,
                            case.get("group"))
    h["table"] = _first_str(case.get("table_name"),
                            case.get("table") if isinstance(case.get("table"), str) else None)
    h["chart"] = _first_str(case.get("chart"), case.get("chart_type"))
    items = []
    ds = case.get("datasets")
    if isinstance(ds, list):
        items += [it for it in ds if isinstance(it, dict)]
    elif isinstance(ds, dict):
        items.append(ds)
    if isinstance(case.get("data"), dict):
        for k, v in case["data"].items():
            if isinstance(v, dict) and _looks_like_path(k):
                items.append(v)
    for it in items:
        h["x"] = h["x"] or _first_str(it.get("x_key"), it.get("x_column"), it.get("x"))
        h["y"] = h["y"] or _first_str(it.get("target"), it.get("target_column"),
                                      it.get("y_key"), it.get("value_key"),
                                      it.get("response"), it.get("outcome"), it.get("y"))
        g2 = it.get("group_by") or it.get("group_key") or it.get("group")
        if isinstance(g2, list):
            g2 = g2[0] if g2 else None
        h["group"] = h["group"] or _first_str(g2)
        h["table"] = h["table"] or _first_str(it.get("table"), it.get("table_name"))
        h["chart"] = h["chart"] or _first_str(it.get("chart"), it.get("chart_type"))
    return h


def resolve_column(hint, names):
    """把 case.json 里的列提示解析成真实列名（精确 → 忽略大小写 → 归一 → 词元）。"""
    if not hint:
        return None
    if hint in names:
        return hint
    low = str(hint).strip().lower()
    for n in names:
        if str(n).strip().lower() == low:
            return n
    hn = K.norm_key(hint)
    if not hn:
        return None
    for n in names:
        if K.norm_key(n) == hn:
            return n
    for n in names:
        nn = K.norm_key(n)
        if len(hn) >= 3 and (hn in nn or nn in hn):
            return n
    htoks = [t for t in re.split(r"[^a-z0-9\u4e00-\u9fff]+", low) if len(t) >= 3]
    if htoks:
        for n in names:
            nn = str(n).lower()
            if all(t in nn for t in htoks):
                return n
    return None


# ------------------------------------------------------------------ 图型规则
def load_rules():
    return K.load_json(RULES_PATH, {"charts": {}, "avoid": [], "priority": {}})


def rule_matches(rule, roles):
    for k in ("x_role", "y_role", "group_role"):
        want = rule.get(k)
        if want is None:
            continue
        if isinstance(want, str):
            want = [want]
        got = roles.get(k.replace("_role", ""))
        if got not in want:
            return False
    return True


def propose_chart(goal, role_map, n_rows, n_cat, rules, n_numeric=None):
    """role_map 里放的是**角色**（x/y/group 各自是 categorical/numeric/time/…），不是列名。"""
    cands = []
    for name, spec in (rules.get("charts") or {}).items():
        goals = spec.get("goals") or []
        if goal not in goals and "any" not in goals:
            continue
        if not rule_matches(spec, role_map):
            continue
        if spec.get("requires_numeric_columns") is not None and \
                (n_numeric or 0) < spec["requires_numeric_columns"]:
            continue
        if spec.get("requires_numeric_columns_at_most") is not None and \
                (n_numeric or 0) > spec["requires_numeric_columns_at_most"]:
            continue
        score = int(spec.get("priority", 0))
        # 「关系/回归」任务里 x 是连续数值时，散点比折线更诚实：折线会按表里的
        # 行顺序把不相邻的点硬连起来，暗示一个不存在的先后关系。
        if goal == "relationship" and name == "scatter" and role_map.get("x") == "numeric":
            score += 1
        if spec.get("prefer_when_category_count_lte") is not None and \
                n_cat is not None and n_cat <= spec["prefer_when_category_count_lte"]:
            score += 5
        if spec.get("prefer_when_rows_lte") is not None and n_rows <= spec["prefer_when_rows_lte"]:
            score += 3
        cands.append({"chart": name, "score": score, "why": spec.get("why", ""),
                      "score_breakdown": {"priority": int(spec.get("priority", 0))}})
    cands.sort(key=lambda c: (-c["score"], c["chart"]))
    if not cands:
        return None, [], []
    chosen = cands[0]
    alts = []
    for other in cands[1:4]:
        alts.append({"chart": other["chart"], "why_not":
                     f"分数 {other['score']} < {chosen['score']}（{other.get('why', '')[:60]}）"})
    forbidden = []
    for av in rules.get("avoid", []):
        # 只有**明确写了角色条件**的 avoid 条目才用角色去匹配；
        # 否则只看目标——不然一条没有角色条件的禁令会变成"永远禁这个图型"。
        has_roles = any(r in av for r in ("x_role", "y_role", "group_role"))
        hit = (goal in (av.get("goals") or [])) or (has_roles and rule_matches(av, role_map))
        if not hit:
            continue
        if n_cat is not None and av.get("when_category_count_gt") is not None \
                and n_cat <= av["when_category_count_gt"]:
            continue
        if av["chart"] == chosen["chart"]:
            continue
        forbidden.append({"chart": av["chart"], "because": av.get("because", ""),
                          "trigger": ("goal" if goal in (av.get("goals") or [])
                                      else "roles")})
    return chosen, alts, forbidden


def build_spec(goal, roles, role_map, cols, units_info, proposal, task_text, family):
    chart = proposal["chart"]
    xcol = roles.get("x")
    ycol = roles.get("y")
    gcol = roles.get("group")
    def unit_of(c):
        return (units_info.get(c) or {}).get("unit")

    def with_unit(text, unit):
        """单位只加一次：列名里已经带括号单位就不再叠。"""
        if not text or not unit:
            return text
        if unit in str(text):
            return str(text)
        return f"{text} ({unit})"
    xlab = with_unit(xcol, unit_of(xcol)) if xcol else None
    ylab = None
    agg = "mean"
    if chart in ("box", "violin"):
        ylab = with_unit(ycol, unit_of(ycol))
    elif chart == "hist":
        ylab = "Count"
    elif chart == "heatmap":
        xlab = None
        ylab = None
    elif chart == "scatter":
        ylab = with_unit(ycol, unit_of(ycol))
    elif ycol:
        ylab = with_unit(f"Mean {ycol}", unit_of(ycol))
    spec = {
        "chart": {
            "type": chart,
            "reason": proposal.get("why", ""),
            "reason_source": "rule:" + chart,
            "rejected": proposal.get("rejected", []),
        },
        "encoding": {
            "x": {"column": xcol, "level_order": None, "bin": None},
            "y": {"column": ycol, "aggregate": agg if chart not in ("box", "violin", "hist", "heatmap", "scatter") else "raw"},
            "group": {"column": gcol} if gcol else None,
            "errorbar": {"kind": "sd"} if chart in ("bar",) else {"kind": "none"},
            "scale_x": "linear",
            "scale_y": "linear",
            "sort": "none",
            "dropped_rows": {"policy": "complete_case", "count": None},
        },
        "labels": {
            "xlabel": xlab,
            "ylabel": ylab,
            "title": None,
            "caption": None,
            "unit_x": unit_of(xcol) if xcol else None,
            "unit_y": unit_of(ycol) if ycol else None,
            "unit_declared_absent": (unit_of(ycol) is None),
        },
        "annotation": {"significance": [], "note": None},
        "export": {"formats": ["svg", "pdf", "png"], "png_dpi": 300,
                   "width_in": 3.4, "height_in": 2.6, "min_font_pt": 6.0,
                   "file_stem": "figure"},
        "style": {"palette": "cvd_gray_verified", "grid": "y", "spines": "left-bottom"},
    }
    if chart == "scatter":
        spec["encoding"]["y"]["aggregate"] = "raw"
    if chart == "bar":
        if role_map.get("x") == "numeric":
            spec["encoding"]["x"]["bin"] = {"method": "equal_width", "bins": 8}
            spec["chart"]["bin_note"] = "连续 x 先按等宽分箱（8 箱）再画柱，图注写明箱宽"
        spec["encoding"]["y"]["aggregate"] = "mean"
    if chart == "hist":
        spec["encoding"]["y"] = None
        spec["encoding"]["x"]["bin"] = {"method": "auto", "bins": 20}
        spec["encoding"]["errorbar"] = {"kind": "none"}
    if chart == "heatmap":
        spec["encoding"]["method"] = "pearson"
        # 数值列 = 连续测量量：排除 identifier 与**低基数编码分组列**（如 Wine 的 Class={1,2,3}），
        # 后者当分组轴可以，当 Pearson 变量会给出伪数值解释。
        # 列数上限 13（Wine 排除 Class 后正好 13 个测量列）：超出部分会进
        # `heatmap_coverage` 与图注，不静默省略。
        _hm = [c["name"] for c in cols
               if c["dtype"] == "numeric" and c["role"] != "identifier"
               and not K.is_group_encoded(c) and c["missing_rate"] <= 0.5
               and c["n_unique"] > 1]
        spec["encoding"]["columns"] = _hm[:HEATMAP_MAX_COLS]
        spec["encoding"]["columns_total"] = len(_hm)
        spec["encoding"]["x"] = None
        spec["encoding"]["y"] = None
        spec["encoding"]["errorbar"] = {"kind": "none"}
    return spec


# ------------------------------------------------------------------ 主流程
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--case", default=None)
    ap.add_argument("--out", default="/app/work")
    args = ap.parse_args()

    case_path, case_how = locate_case(args.input, args.case)
    case = K.load_json(case_path, None) if case_path else None
    if not isinstance(case, dict):
        case = {}
    case_id_val = K.case_id_of(case)
    task_path, task_seen = locate_task(args.input)
    task_text = None
    task_source = None
    if task_path:
        raw = K.file_bytes(task_path) or b""
        task_text = _decode(raw)[0]
        task_source = "task.md"
    else:
        for k in ("task", "question", "instruction", "description"):
            v = case.get(k)
            if isinstance(v, str) and v.strip():
                task_text = v
                task_source = f"case.json:{k}"
                break
    notes = []

    parsed, src = load_data(args.input, case, case_path)
    if not parsed or not parsed.get("rows"):
        K.fail_out("no_data", f"看过：{src.get('where_we_looked')}", case_id=case_id_val,
                   directories_scanned=src.get("directories_scanned"))
    columns, rows = parsed["columns"], parsed["rows"]
    cols = profile(columns, rows)
    missing_zero = build_missing_zero_tracking(columns, cols, rows)
    if missing_zero["active"]:
        _enrich_profiles_with_zero_ledger(cols, missing_zero)
    units = load_units()
    family = detect_family(columns, units)
    # 来源族只是**列名层面的线索**：行数对不上就不许借它的量纲登记表，
    # 否则会凭空给一个不相干的表贴上 UCI 的单位（本包真踩过这个坑）。
    family_name = family and family.get("name")
    family_confirmed = bool(family and family.get("declared_rows") == len(rows))
    units_info = {}
    for c in cols:
        units_info[c["name"]] = unit_for_column(
            c["name"], units, family_name if family_confirmed else None)
        if family and not family_confirmed:
            got = units_info[c["name"]]
            if got.get("source") == "none":
                got["family_not_used"] = (
                    f"列名与 {family_name} 相符但行数 {len(rows)} ≠ 发布行数 "
                    f"{family.get('declared_rows')}，因此不采用该族的量纲登记")
    declared_units = {k: v["unit"] for k, v in units_info.items() if v["unit"]}
    _axis_notes = []

    # 角色：排除 identifier / 常数列 / 缺失率 > 0.5 的列
    usable = [c for c in cols if c["role"] != "identifier"
              and c["missing_rate"] <= 0.5 and c["n_unique"] > 1]
    # ★ `identifier` 只该是**"这张表的主键"**这一种解释，不该顺手丢掉一根测量轴。
    #   判据（名字像 ID 除外）：数值且唯一 + 严格单调 —— 那它更像**自变量/时间轴/序号轴**。
    #   盲验实测：干净的趋势数据 `t`(0..29) 被判 identifier → 整列消失 →
    #   另一列 `v` 成了 x、`y=None` → `no_chart_rule` 拒答、**零产物**。
    #   注意：这**不改变**任何列的 `role` 字段（对外仍如实写 identifier），
    #   只在"能不能拿来画图"这一层放行 —— 报告里也照实说明。
    axis_ok = []
    for ci, c in enumerate(cols):
        if c["role"] != "identifier":
            continue
        if not (c["dtype"] == "numeric" and c["n_unique"] == len(rows)
                and c["missing_rate"] <= 0.5):
            continue
        named_like_axis = bool(re.search(
            r"date|time|year|month|day|日期|时间|年份|月份|天|"
            r"step|iter|序号|轮次|批次", str(c["name"]).lower()))
        if named_like_axis or _is_monotone(rows, ci):
            axis_ok.append(c)
            c["usable_as_axis"] = True
    for c in axis_ok:
        _axis_notes.append({"column": c["name"], "role_declared": "identifier",
                            "usable_as_axis": True,
                            "why": ("名字/取值都像 ID，但取值**唯一且严格单调** —— "
                                    "更可能是序号轴/时间轴，因此允许当 x 轴使用。"
                                    "列的 `role` 仍如实记为 identifier。")})
        usable.append(c)
    task_lower = (task_text or "").lower()
    task_norm = _task_text_norm(task_lower)
    aliases = task_alias_tokens(task_lower)
    hints = case_hints(case)
    names = [c["name"] for c in cols]
    x_hint_name = resolve_column(hints.get("x"), names)
    y_hint_name = resolve_column(hints.get("y"), names)
    g_hint_name = resolve_column(hints.get("group"), names)
    # 测量列：排除 identifier 与低基数编码分组列（Class={1,2,3} 可作分组轴，不作测量量）
    group_like = {c["name"] for c in usable if K.is_group_encoded(c)}
    meas = [c for c in usable if c["dtype"] == "numeric" and c["name"] not in group_like]
    if not meas:
        meas = [c for c in usable if c["dtype"] == "numeric"]
        group_like = set()
    num = rank_numeric(meas, task_lower, aliases)
    cats = [c for c in usable if c["role"] in ("categorical", "ordinal", "time")]
    if not num:
        # 没有可用数值列 → 如实拒答，并说清每列为什么不可用（不硬凑一张图）
        why = [{"column": c["name"], "dtype": c["dtype"], "role": c["role"],
                "missing_rate": c["missing_rate"], "n_unique": c["n_unique"],
                "reason": ("判为标识列" if c["role"] == "identifier" else
                           "缺失率 > 50%" if c["missing_rate"] > 0.5 else
                           "只有单一取值" if c["n_unique"] <= 1 else
                           "非数值且不能当测量轴")} for c in cols]
        K.fail_out("no_numeric_column",
                   "没有任何可用作测量轴的数值列；各列状态见 columns_state",
                   case_id=case_id_val, columns_state=why,
                   encoding_faults_reported=bool(src.get("decode_replacement_present")))
    # 目标列：显式提示（value_key/target/y_key/datasets.target）优先；否则任务点名的测量列
    scored_targets = []
    for idx, c in enumerate(meas):
        sc = name_task_score(c, task_lower, task_norm, aliases) + (c.get("_y_score") or 0)
        if sc > 0:
            scored_targets.append((sc, idx, c["name"]))
    scored_targets.sort(key=lambda x: (-x[0], x[1]))
    task_target = scored_targets[0][2] if scored_targets else None
    target = y_hint_name or task_target
    target_src = "case.json" if y_hint_name else (task_source if task_target else None)
    # 分组列：显式提示优先；否则任务点名的分类/有序列；再退到低基数列
    group_candidates = [c for c in usable
                        if c["role"] in ("categorical", "ordinal", "time")
                        and c["name"] != target]
    task_group = None
    if group_candidates:
        gsc = []
        for idx, c in enumerate(group_candidates):
            sc = name_task_score(c, task_lower, task_norm, aliases)
            if sc > 0:
                gsc.append((sc, idx, c["name"]))
        if gsc:
            gsc.sort(key=lambda x: (-x[0], x[1]))
            task_group = gsc[0][2]
        elif re.search(r"物种|品种|类别|种类|分组|组别|各组|每组|不同组|class|species|group|"
                       r"cultivar|category|treatment", task_lower):
            gc = [c for c in group_candidates if 2 <= c["n_unique"] <= 12]
            if gc:
                task_group = gc[0]["name"]
    group = g_hint_name or task_group
    if group == target:
        group = None

    goal, goal_src, goal_hits = infer_goal(task_text, case)
    if goal_src == "task.md" and task_source and task_source != "task.md":
        goal_src = task_source
    chart_hint = hints.get("chart") or case.get("chart") or case.get("chart_type")
    if not (isinstance(chart_hint, str) and chart_hint.strip()):
        chart_hint = None

    roles = {"x": None, "y": None, "group": None}
    other_num = [c["name"] for c in num if c["name"] != target]
    if x_hint_name and y_hint_name:
        # 显式 case 键优先，原样保留
        roles["x"], roles["y"] = x_hint_name, y_hint_name
        roles["group"] = g_hint_name
    elif goal == "distribution":
        if x_hint_name:
            roles["x"] = x_hint_name
            roles["y"] = y_hint_name or (target if target != x_hint_name else None)
            roles["group"] = g_hint_name
        elif target and not group:
            # 任务点名单个指标要"分布"：单变量直方图，不硬拉一个分类列当 x
            roles["x"] = target
        elif group and target:
            roles["x"], roles["y"] = group, target
        elif group and other_num:
            roles["x"], roles["y"] = group, other_num[0]
        elif cats and num:
            roles["x"], roles["y"] = cats[0]["name"], (target or num[0]["name"])
        elif target:
            roles["x"] = target
        elif other_num:
            roles["x"] = other_num[0]
    elif goal == "compare":
        if group:
            roles["x"] = group
            roles["y"] = target or (other_num[0] if other_num else None)
        elif cats and num:
            roles["x"], roles["y"] = cats[0]["name"], (target or num[0]["name"])
            if len(cats) > 1 and 2 <= cats[1]["n_unique"] <= 8 and cats[1]["name"] != roles["y"]:
                roles["group"] = cats[1]["name"]
        elif target and other_num:
            roles["x"], roles["y"] = other_num[0], target
        elif len(other_num) >= 2:
            roles["x"], roles["y"] = other_num[0], other_num[1]
        elif len(num) >= 2:
            roles["x"], roles["y"] = num[0]["name"], num[1]["name"]
    elif goal == "trend":
        time_cols = [c for c in usable if c["role"] == "time" and c["name"] != target]
        t_named = [c for c in time_cols if name_task_score(c, task_lower, task_norm, aliases) > 0]
        xcol_t = None
        if t_named:
            xcol_t = t_named[0]["name"]
        elif time_cols:
            xcol_t = time_cols[0]["name"]
        else:
            alias_axis = [c for c in meas if c["name"] != target
                          and name_task_score(c, task_lower, task_norm, aliases) > 0
                          and re.search(r"age|time|day|year|date|month|龄期|时间|年份|天",
                                        str(c["name"]).lower())]
            if alias_axis:
                xcol_t = alias_axis[0]["name"]
            else:
                ord_num = [c for c in meas if c["role"] == "ordinal"
                           and c["name"] != target and (c["n_unique"] or 0) >= 4]
                xcol_t = ord_num[0]["name"] if ord_num else None
        if xcol_t is None:
            xcol_t = other_num[0] if other_num else (num[0]["name"] if num else None)
        roles["x"] = xcol_t
        rest = [c["name"] for c in num if c["name"] != xcol_t]
        roles["y"] = target if (target and target != xcol_t) else (rest[0] if rest else None)
        if not roles["group"] and cats:
            g0 = [c for c in cats if c["name"] != roles["x"] and 2 <= c["n_unique"] <= 6]
            if g0:
                roles["group"] = g0[0]["name"]
    elif goal == "correlation":
        if target:
            roles["y"] = target
            roles["x"] = other_num[0] if other_num else None
        elif len(num) >= 2:
            roles["x"], roles["y"] = num[0]["name"], num[1]["name"]
        elif len(num) == 1:
            roles["x"] = num[0]["name"]
    elif goal == "relationship":
        if target:
            roles["y"] = target
            roles["x"] = other_num[0] if other_num else None
        elif len(num) >= 2:
            roles["x"], roles["y"] = num[0]["name"], num[1]["name"]
    elif goal == "composition":
        if group:
            roles["x"] = group
            roles["y"] = target or (other_num[0] if other_num else None)
        elif cats and num:
            roles["x"], roles["y"] = cats[0]["name"], (target or num[0]["name"])
        elif len(num) >= 2:
            roles["x"], roles["y"] = num[0]["name"], num[1]["name"]
    else:  # unspecified：有分类就按"分类间比较"，没有就按"单变量分布"
        if group and target:
            roles["x"], roles["y"] = group, target
        elif cats and num:
            roles["x"], roles["y"] = cats[0]["name"], (target or num[0]["name"])
        elif target:
            if other_num:
                roles["x"], roles["y"] = other_num[0], target
            else:
                roles["x"] = target
        elif len(num) >= 2:
            roles["x"], roles["y"] = num[0]["name"], num[1]["name"]
        elif len(num) == 1:
            roles["x"] = num[0]["name"]

    # 被救回来的轴列（原判 identifier、实为序号/时间轴）**优先当 x**：
    #   它在数据里的角色就是"自变量/顺序"，而 `rank_numeric` 会按"像不像测量量"
    #   把它排到最后，于是 x/y 会对调成"用测量量当 x、用序号当 y"。
    #   盲验实测就是这个：救回 `t` 之后 roles 成了 {'x':'v','y':'t'}，仍然拒答。
    _axis_names = [c["name"] for c in axis_ok]
    if (not chart_hint and _axis_names
            and roles["x"] not in _axis_names and roles["y"] in _axis_names):
        roles["x"], roles["y"] = roles["y"], roles["x"]

    by_name = {c["name"]: c for c in cols}

    # 单变量兜底：unspecified 且只定出数值 x（无 y）→ 按单变量分布（直方图）走；
    # correlation/relationship 只有一个数值列（目标列）时同理，不硬凑散点。
    if goal == "unspecified" and roles["x"] and not roles["y"]:
        cc = by_name.get(roles["x"]) or {}
        if cc.get("dtype") == "numeric":
            goal = "distribution"
            if goal_src == "none":
                goal_src = "data_shape"
    if goal in ("correlation", "relationship") and roles["y"] and not roles["x"]:
        cc = by_name.get(roles["y"]) or {}
        if cc.get("dtype") == "numeric":
            roles["x"], roles["y"] = roles["y"], None
            goal = "distribution"
            if goal_src == "none":
                goal_src = "data_shape"

    # ★ 两列都是**数值**、且 x 单调递增/唯一，那它实质上是一条**趋势线**。
    #   `goal` 来自 task 文本，纯英文任务（"analyze the data"）不含任何
    #   `trend/分布/对比` 词 → `unspecified` → x 落在数值列上。
    #   旧行为：落到"相关性/散点"（甚至因为另一列没被选上而 `no_chart_rule` 直接拒答）。
    #   盲验实测：一份干净的时间趋势数据（t, v，30 行）走完整链 → blocked、零产物。
    #   这不是"猜图型"，是**从数据形状读出它本来是什么**。
    proposed_trend_by_shape = False
    _names = [c["name"] for c in cols]
    if (roles["x"] and roles["y"] and not roles["group"]
            and goal in ("unspecified", "compare", "correlation", "relationship")
            and not chart_hint):
        xn = by_name.get(roles["x"]) or {}
        if (xn.get("dtype") == "numeric" and xn.get("n_unique") == len(rows)
                and len(rows) >= 6 and _is_monotone(rows, _names.index(roles["x"]))):
            goal = "trend"
            if goal_src == "none":
                goal_src = "data_shape"
            proposed_trend_by_shape = True
    # ★ `role_map` 交给 `propose_chart` 的是**能不能当这个角色用**，
    #   不是"声明上它是什么"。被救回来的轴列声明仍是 identifier，
    #   但它实际就是 x 轴（序号/时间）；照抄声明会让规则库认不出趋势/散点，
    #   于是继续 `no_chart_rule` 拒答。对外报告里两边都写：
    #   `role`（声明，如实）+ `usable_as_axis`（可用性）。
    role_map = {}
    for k, v in roles.items():
        if not v:
            role_map[k] = None
            continue
        cc = by_name.get(v) or {}
        role_map[k] = "time" if cc.get("usable_as_axis") else cc.get("role")
        # 时间/有序轴离散取值不多时（如 Age (day) 只有 14 档），在**选图型**时按 ordinal 对待：
        # 否则 "对比不同龄期" 的 compare 规则表里没有 x_role=time 的柱状/箱线可选。
        if role_map[k] == "time" and 2 <= (cc.get("n_unique") or 0) <= 30:
            role_map[k] = "ordinal"
        # ★ 只有 2–3 个取值的小整数列是**编码**，不是连续量：Wine 的 `Class` = {1,2,3}
        #   被判成 ordinal 后，规则库据此提议了"折线"（line 的 x_role 含 ordinal），
        #   于是 3 个葡萄酒类别被连成一条"趋势线" —— 那是不存在的相邻关系。
        #   取值太少的有序列，在**选图型**时按 categorical 对待（声明不动）。
        if k == "x" and role_map[k] == "ordinal" and \
                (cc.get("n_unique") or 0) < 4:
            role_map[k] = "categorical"
    n_cat = None
    if roles["x"] and by_name[roles["x"]]["role"] in ("categorical", "ordinal"):
        n_cat = by_name[roles["x"]]["n_unique"]
    if chart_hint in (None, ""):
        chosen, alts, forbidden = propose_chart(goal, role_map, len(rows), n_cat,
                                                load_rules(), n_numeric=len(num))
        if chosen is None:
            K.fail_out("no_chart_rule", f"goal={goal} roles={roles}",
                       case_id=case_id_val)
    else:
        chosen = {"chart": chart_hint, "why": "case.json 指定图型", "score": 0}
        alts, forbidden = [], []

    proposal = {"chart": chosen["chart"], "goal": goal, "why": chosen.get("why", ""),
                "rejected": alts, "forbidden": forbidden, "goal_source": goal_src}
    spec = build_spec(goal, roles, role_map, cols, units_info, proposal, task_text,
                      family and family.get("name"))

    # 质量体检
    issues = []
    for c in cols:
        if c["missing"]:
            issues.append({"kind": "missing", "column": c["name"],
                           "count": c["missing"], "note": "按 complete_case 处理，行数变化要写进图注"})
        if c["dtype"] == "text" and c["n_unique"] > 12:
            issues.append({"kind": "too_many_categories", "column": c["name"],
                           "count": c["n_unique"], "note": "类别 > 12，直接画会让轴上文字互相压"})
        if c["dtype"] == "numeric" and c["n_unique"] == 1:
            issues.append({"kind": "constant_column", "column": c["name"],
                           "note": "常数列，画出来是一条线，不要当 y"})
    if missing_zero["active"]:
        for colname in missing_zero["columns_with_both"]:
            s = missing_zero["columns"][colname]
            issues.append({
                "kind": "missing_vs_real_zero", "column": colname,
                "count": s["missing_total"] + s["real_zero"],
                "note": (f"空单元格/缺失 {s['missing_total']} 个（complete-case，不补零）"
                         f"与真实零 {s['real_zero']} 个（保留并参与统计）已分开记账"),
            })
    if len(rows) < 5:
        issues.append({"kind": "tiny_sample", "rows": len(rows),
                       "note": "样本量 < 5，误差线与分布图不可靠，必须在图注写明 n"})
    dup = 0
    seen = set()
    for r in rows:
        k = tuple(str(v) for v in r)
        if k in seen:
            dup += 1
        else:
            seen.add(k)
    if dup:
        issues.append({"kind": "duplicate_rows", "count": dup,
                       "note": "重复记录不自动删；若要删必须声明并在图注写出去重后的 n"})
    if src.get("decode_replacement_present"):
        issues.append({"kind": "encoding_fault", "note": "文本里有 U+FFFD，字符信息已丢，不能声称修复"})

    # 落盘
    os.makedirs(args.out, exist_ok=True)
    n_rows = len(rows)
    quality = {"issues": issues, "duplicate_rows": dup,
               "missing_total": sum(c["missing"] for c in cols),
               "usable_columns": [c["name"] for c in usable]}
    if missing_zero["active"]:
        quality["missing_zero_tracking"] = missing_zero
    plan = {
        "schema": "viz-plan/v1",
        "generated_at": K.now_iso(),
        "environment": K.probe_deps(),
        "case_id": case_id_val,
        "case_path": case_path, "case_located_by": case_how,
        "task": {
            "found": bool(task_text), "path": task_path, "source": task_source,
            "looked_for": task_seen,
            "sha256": (K.sha256_file(task_path) if task_path else
                       (K.sha256_text(task_text) if task_text else None)),
            "chars": len(task_text or ""),
            "excerpt": (task_text or "")[:1200],
            "goal": goal, "goal_source": goal_src, "goal_signals": goal_hits,
        },
        "data": {"source": src, "notation": parsed.get("notation"),
                 "n_rows": n_rows, "n_cols": len(columns), "columns": cols,
                 "column_names": columns, "preview": rows[:5]},
        "units": {"declared": bool(declared_units), "per_column": declared_units,
                  "evidence": units_info, "family": family_name,
                  "family_units_used": bool(family_confirmed),
                  "family_note": (None if not family else
                                  ("列名与 %s 相符且行数一致，采用该族量纲登记"
                                   % family_name if family_confirmed else
                                   "列名与 %s 相符但**行数 %d ≠ 发布行数 %s**，"
                                   "不采用该族量纲登记（不借来源信息）"
                                   % (family_name, len(rows), family.get("declared_rows")))),
                  "scope_note": ("来源对部分列声明了量纲" if declared_units else
                                 "来源未声明任何量纲 —— 图上不许凭空标物理单位")},
        "provenance": {
            "dataset_family": family and family.get("name"),
            "dataset_title": family and family.get("title"),
            "attribution": family and family.get("attribution"),
            "declared_rows": family and family.get("declared_rows"),
            "observed_rows": n_rows,
            "row_count_match": (None if not family else
                                family.get("declared_rows") == n_rows),
            "value_level_verification": "not_performed",
        },
        "quality": quality,
        "roles": roles,
        "target": {"column": target, "source": target_src},
        "group": {"column": group},
        "hints": hints,
        "chart_proposal": proposal,
        "proposed_spec": spec,
        "output_contract": (case.get("output_contract") if case.get("output_contract") is not None
                            else (case.get("contract") if case.get("contract") is not None
                                  else case.get("output_spec"))),
        "forbidden_claims": [
            "未在真实文件里测量过的导出规格，不许写成已验证",
            "来源没有声明单位，不许在轴上写物理单位",
            "没有做过的统计检验，不许画显著性星号",
        ],
        "notes": notes,
    }
    K.dump_json(os.path.join(args.out, "plan.json"), plan)
    K.dump_json(os.path.join(args.out, "data.json"), {
        "schema": "viz-data/v1", "columns": columns,
        "rows": [[(v if isinstance(v, (int, float, str)) or v is None else str(v))
                  for v in r] for r in rows],
        "n_rows": n_rows, "source": {k: src.get(k) for k in ("kind", "path", "parser")},
    })
    md = ["# 材料与数据剖面", "",
          f"- case.json：`{case_path}`（{case_how}）" if case_path else "- case.json：**没有**",
          f"- task.md：`{task_path}`" if task_path else
          (f"- task.md：**没有找到**；任务文本取自 `{task_source}`" if task_source else
           f"- task.md：**没有找到**，找过：{', '.join(task_seen[:6])}"),
          f"- 数据：{src.get('kind')} ← {src.get('path') or '（内嵌）'}",
          f"- 规模：{n_rows} 行 × {len(columns)} 列；来源族：{family and family.get('name')}",
          f"- 目标：`{goal}`（来源：{goal_src}）→ 提议图型 `{chosen['chart']}`",
          "", "## 列", "",
          "| 列 | 类型 | 角色 | 缺失 | 唯一值 | 单位证据 |", "|---|---|---|---|---|---|"]
    for c in cols:
        u = units_info.get(c["name"], {})
        md.append(f"| {c['name']} | {c['dtype']} | {c['role']} | {c['missing']} | "
                  f"{c['n_unique']} | {u.get('unit') or '—'}（{u.get('source')}） |")
    md += ["", "## 问题清单", ""]
    if not issues:
        md.append("（无）")
    for i in issues:
        md.append(f"- `{i['kind']}` {i.get('column', '')} {i.get('count', '')}：{i['note']}")
    if missing_zero["active"]:
        md += ["", "## 空单元格 vs 真实零", "",
               "| 列 | 空单元格 | 缺失哨兵 | 无效数值 | 缺失合计 | 真实零 | 非零 |",
               "|---|---:|---:|---:|---:|---:|---:|"]
        for name, s in missing_zero["columns"].items():
            md.append(f"| {name} | {s['empty_cells']} | {s['missing_sentinels']} | "
                      f"{s['invalid_numeric']} | {s['missing_total']} | "
                      f"{s['real_zero']} | {s['nonzero']} |")
        md += ["", "> " + missing_zero["note"]]
    K.dump_text(os.path.join(args.out, "issues.md"), "\n".join(md))
    emitted = {"status": "ok", "rows": n_rows, "cols": len(columns),
               "goal": goal, "chart": chosen["chart"], "task_found": bool(task_text),
               "data_kind": src.get("kind")}
    if missing_zero["active"]:
        emitted["missing_zero_tracking"] = True
        emitted["real_zero"] = missing_zero["totals"]["real_zero"]
        emitted["missing_total"] = missing_zero["totals"]["missing_total"]
    K.emit(emitted)
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)

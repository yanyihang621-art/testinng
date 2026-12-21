#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""stats_core —— 统计分析与结果解读的核心库（确定性、无隐式插补）。

职责
----
1. 读表（CSV/TSV/XLSX/SQLite）与数据字典（JSON/YAML），按字典单位/物理域/QC 规则清洗：
   区分缺失状态、识别哨兵/空白/越界/重复，不插补，逐格留痕。
2. 识别分析设计（两组/多组/配对/相关/分类关联），按先验规则做前提检验后**自动选方法**，
   同时报告敏感性对照，避免"反复换方法凑显著"。
3. 计算描述统计、前提检验、检验统计量/自由度/p 值、效应量及其 95% CI、关键估计的 95% CI。
4. 生成结构化结果、可读解释、不确定性与数据来源定位。

约定
----
- 显著性水平 alpha=0.05；bootstrap 固定随机种子 SEED=20261214（可复跑）。
- 不填缺失、不删异常（异常只标记并在敏感性中说明）；完全重复行默认保留首条并登记。
- 所有输出均为 JSON 可序列化的 Python 基本类型（numpy 标量统一转 float/int）。
"""
from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import sys
import unicodedata

import numpy as np
from scipy import stats

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cleanlib as cl  # noqa: E402

SEED = 20261214
ALPHA = 0.05
BOOT_DEFAULT = 2000
Z_CRIT = 1.959963984540054

MISSING_STATES = ("sentinel", "blank", "nd", "lod", "text", "out_of_range", "unit_unknown")
STATE_LABEL = {
    "number": "数值", "true_zero": "真值0", "sentinel": "哨兵/非法值",
    "blank": "录入缺失(blank)", "nd": "未检测(ND)", "lod": "低于检出限(<LOD)",
    "text": "非数值文本", "out_of_range": "越出物理可行域", "unit_unknown": "单位未知/不匹配",
}


# ============================================================ 基础工具

def fnum(v, nd=None):
    """转成 JSON 友好的 float（None/NaN/Inf → None）。"""
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(x) or math.isinf(x):
        return None
    return round(x, nd) if nd is not None else x


def _clean_label(v) -> str:
    if v is None:
        return ""
    return cl.strip_text(str(v))


def _norm_key(s) -> str:
    return re.sub(r"[^a-z0-9]+", "_", unicodedata.normalize("NFKC", str(s)).strip().lower()).strip("_")


def _find_col(columns: list[str], name: str) -> str | None:
    if not name:
        return None
    if name in columns:
        return name
    low = _norm_key(name)
    for c in columns:
        if _norm_key(c) == low:
            return c
    for c in columns:
        if low and (low in _norm_key(c) or _norm_key(c) in low):
            return c
    return None


# ============================================================ 读入

def read_any_table(path: str) -> dict:
    """读 CSV/TSV/XLSX/JSON/SQLite，统一返回 {header, rows, line_numbers, meta}。"""
    ext = os.path.splitext(path)[1].lower()
    if ext in (".sqlite", ".sqlite3", ".db"):
        return read_sqlite(path)
    if ext in (".csv", ".tsv", ".txt", ".xlsx", ".xls", ".xlsm", ".json"):
        return cl.read_table(path)
    raise RuntimeError(f"不支持的表文件类型: {ext or '<无扩展名>'}")


def _sqlite_tables(cur) -> list[dict]:
    names = [r[0] for r in cur.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view') "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
    tables = []
    for n in names:
        try:
            cols = [{"name": r[1], "type": r[2], "pk": bool(r[5])}
                    for r in cur.execute(f'PRAGMA table_info("{n}")').fetchall()]
        except sqlite3.Error:
            cols = []
        try:
            cnt = int(cur.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0])
        except sqlite3.Error:
            cnt = -1
        tables.append({"table": n, "rows": cnt, "columns": cols})
    return tables


def _attach_aux_limits(cur, tables: list[dict], main_header: list[str]) -> tuple[dict, list[dict]]:
    """识别辅助 QC/限值表：含 lower/upper/unit 数值列且键值能对应主表字段名。

    返回 (limits_by_column, auxiliary_summary)。不修改任何数据，只把辅助表的
    上下限/单位作为字段约束交给清洗阶段记录/使用。
    """
    limits: dict[str, dict] = {}
    aux_summary = []
    norm = {_norm_key(c): c for c in main_header}

    def _find_named(cols, keys):
        for c in cols:
            nm = _norm_key(c["name"])
            if any(k == nm or k in nm for k in keys):
                return c["name"]
        return None

    for t in tables:
        cols = t.get("columns") or []
        if not cols:
            continue
        lowcol = _find_named(cols, ("lower", "lowerlimit", "min", "lo", "lcl", "下限"))
        upcol = _find_named(cols, ("upper", "upperlimit", "max", "hi", "ucl", "上限"))
        unitcol = _find_named(cols, ("unit", "units", "单位"))
        if not (lowcol and upcol):
            continue
        try:
            sample_rows = cur.execute(f'SELECT * FROM "{t["table"]}" LIMIT 200').fetchall()
        except sqlite3.Error:
            continue
        colnames = [d[0] for d in cur.description]
        idx = {name: colnames.index(name) for name in colnames}
        key_cols = [c for c in colnames if c not in (lowcol, upcol, unitcol)]
        matched = {}
        for kr in sample_rows:
            for kc in key_cols:
                val = kr[idx[kc]]
                if val is None:
                    continue
                m = norm.get(_norm_key(str(val)))
                if m and m not in matched:
                    lo = kr[idx[lowcol]]
                    hi = kr[idx[upcol]]
                    u = kr[idx[unitcol]] if unitcol else None
                    matched[m] = {"lower": fnum(lo), "upper": fnum(hi),
                                  "unit": str(u) if u is not None else None,
                                  "source_table": t["table"], "key": str(val)}
                    break
        if matched:
            limits.update(matched)
            aux_summary.append({"table": t["table"], "rows": t.get("rows"),
                                "columns": [c["name"] for c in cols],
                                "matched_columns": sorted(matched),
                                "role": "qc_limits_or_lookup"})
        else:
            aux_summary.append({"table": t["table"], "rows": t.get("rows"),
                                "columns": [c["name"] for c in cols], "role": "auxiliary_unlinked"})
    return limits, aux_summary


def read_sqlite(path: str) -> dict:
    """只读打开 SQLite：列全库表/字段类型，选主表，并识别辅助 QC 限值表。

    输出 meta.db_profile 供审计（表清单、行数、字段类型、所选表、辅助表与 SQL）。
    """
    uri = "file:" + os.path.abspath(path).replace("\\", "/") + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    try:
        cur = con.cursor()
        tables = _sqlite_tables(cur)
        if not tables:
            raise RuntimeError("SQLite 数据库里没有可读的表/视图")
        # 选主表：优先有最多行数的表；空的表/视图不会成为主表
        chosen_t = sorted(tables, key=lambda x: (-x["rows"], x["table"]))[0]
        chosen = chosen_t["table"]
        cur.execute(f'SELECT * FROM "{chosen}"')
        header = [d[0] for d in cur.description]
        raw_rows = cur.fetchall()
        rows = [["" if v is None else str(v) for v in r] for r in raw_rows]
        limits, aux = _attach_aux_limits(cur, [t for t in tables if t["table"] != chosen], header)
        if not aux:
            # 主表自身也可能带 lower/upper 列，不做猜测
            aux = []
        meta = {
            "path": os.path.abspath(path), "ext": ".sqlite", "sha256": cl.sha256(path),
            "bytes": os.path.getsize(path), "tables": [{"table": t["table"], "rows": t["rows"]} for t in tables],
            "table_chosen": chosen,
            "db_profile": {"path": os.path.abspath(path), "tables": tables,
                           "table_chosen": chosen, "auxiliary": aux,
                           "sql_used": [f'SELECT * FROM "{chosen}"']},
            "db_qc_limits": limits,
            "encoding": "sqlite-utf8", "header_line": 1, "preamble": [],
            "blank_rows_skipped": [], "null_to_blank": True,
        }
        return {"header": header, "rows": rows, "meta": meta,
                "line_numbers": list(range(1, len(rows) + 1))}
    finally:
        con.close()


def query_sqlite(path: str, sql: str) -> dict:
    """只读执行任务给出的 SELECT 查询，把结果作为表格返回（记录 SQL 供来源定位）。"""
    uri = "file:" + os.path.abspath(path).replace("\\", "/") + "?mode=ro"
    low = sql.strip().lower()
    if not (low.startswith("select") or low.startswith("with") or low.startswith("pragma")):
        raise ValueError("只允许只读 SELECT/WITH 查询，拒绝写入/管理语句")
    con = sqlite3.connect(uri, uri=True)
    try:
        cur = con.cursor()
        cur.execute(sql)
        header = [d[0] for d in cur.description] if cur.description else []
        raw_rows = cur.fetchall()
        rows = [["" if v is None else str(v) for v in r] for r in raw_rows]
        tables = _sqlite_tables(cur)
        chosen = "custom_query"
        meta = {
            "path": os.path.abspath(path), "ext": ".sqlite", "sha256": cl.sha256(path),
            "bytes": os.path.getsize(path), "tables": [{"table": t["table"], "rows": t["rows"]} for t in tables],
            "table_chosen": chosen,
            "db_profile": {"path": os.path.abspath(path), "tables": tables,
                           "table_chosen": chosen, "auxiliary": [], "sql_used": [sql],
                           "custom_query": True},
            "encoding": "sqlite-utf8", "header_line": 1, "preamble": [],
            "blank_rows_skipped": [], "null_to_blank": True,
        }
        return {"header": header, "rows": rows, "meta": meta,
                "line_numbers": list(range(1, len(rows) + 1))}
    finally:
        con.close()


# ============================================================ 字典

def _load_structured(path: str) -> dict:
    """读 JSON / YAML 字典；没有 PyYAML 时用内置缩进解析器兜底。"""
    ext = os.path.splitext(path)[1].lower()
    text = open(path, encoding="utf-8-sig", errors="replace").read()
    if ext == ".json":
        try:
            obj = json.loads(text)
            return obj if isinstance(obj, dict) else {"_value": obj}
        except json.JSONDecodeError:
            pass
    try:
        import yaml  # type: ignore
        obj = yaml.safe_load(text)
        return obj if isinstance(obj, dict) else {"_value": obj}
    except Exception:
        pass
    return _mini_yaml(text)


def _mini_yaml(text: str) -> dict:
    """极简缩进 YAML 解析：支持 key: value、嵌套缩进、行内 [a,b] 与 {k:v}、列表 '-'。"""
    root: dict = {}
    stack = [(-1, root)]

    def scalar(s):
        s = s.strip()
        if s in ("", "~", "null", "Null", "NULL"):
            return None
        if s.lower() in ("true", "false"):
            return s.lower() == "true"
        if (s.startswith("[") and s.endswith("]")) or (s.startswith("{") and s.endswith("}")):
            try:
                return json.loads(s.replace("'", '"'))
            except json.JSONDecodeError:
                inner = s[1:-1].strip()
                if s.startswith("["):
                    return [scalar(x) for x in inner.split(",")] if inner else []
                out = {}
                for kv in inner.split(","):
                    if ":" in kv:
                        k, v = kv.split(":", 1)
                        out[k.strip()] = scalar(v)
                return out
        if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
            return s[1:-1]
        try:
            return int(s)
        except ValueError:
            try:
                return float(s)
            except ValueError:
                return s

    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        line = raw.strip()
        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]
        if line.startswith("- "):
            item = line[2:].strip()
            if isinstance(parent, list):
                parent.append(scalar(item))
            continue
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        key = key.strip().strip('"').strip("'")
        val = val.strip()
        if val == "":
            # 看下一行决定 list / dict
            nxt = None
            lines = text.splitlines()
            idx = lines.index(raw)
            for ln in lines[idx + 1:]:
                if ln.strip():
                    nxt = ln.strip()
                    break
            child = [] if (nxt and nxt.startswith("- ")) else {}
            parent[key] = child
            stack.append((indent, child))
        else:
            parent[key] = scalar(val)
    return root


def load_dictionary(path: str | None) -> dict:
    """归一化数据字典：units / bounds / roles / tokens / primary_key / notes。"""
    out = {"raw_path": os.path.abspath(path) if path else None, "units": {},
           "bounds": {}, "roles": {}, "tokens": {}, "primary_key": None,
           "qc_rules": [], "notes": [], "fields_raw": {}}
    if not path or not os.path.isfile(path):
        out["notes"].append("未提供数据字典：单位/范围/角色未知，按内容推断并在 uncertainty 中标注")
        return out
    try:
        d = _load_structured(path)
    except Exception as e:  # 字典损坏不静默
        out["notes"].append(f"数据字典读取失败: {e}")
        return out

    # tokens（哨兵/空白/ND/LOD）
    for key in ("tokens", "fault_tokens", "missing_tokens"):
        if isinstance(d.get(key), dict):
            for k, v in d[key].items():
                if isinstance(v, list):
                    out["tokens"][str(k)] = [str(x) for x in v]

    if isinstance(d.get("units"), dict):
        for k, v in d["units"].items():
            if v is not None:
                out["units"][str(k)] = str(v)
    bounds = d.get("physical_bounds") or d.get("bounds") or d.get("ranges")
    if isinstance(bounds, dict):
        for k, v in bounds.items():
            if isinstance(v, (list, tuple)) and len(v) == 2:
                out["bounds"][str(k)] = [float(v[0]), float(v[1])]
            elif isinstance(v, dict):
                lo = v.get("min", v.get("lower", v.get("lo")))
                hi = v.get("max", v.get("upper", v.get("hi")))
                if lo is not None and hi is not None:
                    out["bounds"][str(k)] = [float(lo), float(hi)]
    if isinstance(d.get("roles"), dict):
        out["roles"].update({str(k): str(v) for k, v in d["roles"].items()})

    # 逐字段写法：fields / columns / variables
    fields = d.get("fields") or d.get("columns") or d.get("variables")
    if isinstance(fields, dict):
        items = fields.items()
    elif isinstance(fields, list):
        items = []
        for f in fields:
            if isinstance(f, dict):
                name = f.get("name") or f.get("field") or f.get("column") or f.get("id")
                if name:
                    items.append((name, f))
    else:
        items = []
    for name, spec in items:
        name = str(name)
        if not isinstance(spec, dict):
            continue
        out["fields_raw"][name] = spec
        if spec.get("unit") and name not in out["units"]:
            out["units"][name] = str(spec["unit"])
        if name not in out["bounds"]:
            rng = spec.get("bounds") or spec.get("range") or spec.get("domain")
            lo = spec.get("min", spec.get("minimum"))
            hi = spec.get("max", spec.get("maximum"))
            if isinstance(rng, (list, tuple)) and len(rng) == 2:
                out["bounds"][name] = [float(rng[0]), float(rng[1])]
            elif lo is not None and hi is not None:
                out["bounds"][name] = [float(lo), float(hi)]
        if spec.get("role") and name not in out["roles"]:
            out["roles"][name] = str(spec["role"])
        if spec.get("missing_tokens") and isinstance(spec["missing_tokens"], list):
            out["tokens"].setdefault("field_" + name, [str(x) for x in spec["missing_tokens"]])

    pk = d.get("primary_key")
    if isinstance(pk, str):
        low = pk.strip().lower()
        if pk.strip() and not any(w in low for w in ("无", "none", "没有")):
            # 只接受明确字段名/逗号分隔字段；描述性句子不当作主键
            parts = [p.strip() for p in re.split(r"[,，+/]", pk) if p.strip()]
            if parts and all(re.fullmatch(r"[A-Za-z_][\w]*", p) for p in parts):
                out["primary_key"] = parts
    elif isinstance(pk, list):
        out["primary_key"] = [str(x) for x in pk]

    if isinstance(d.get("qc_rules"), list):
        out["qc_rules"] = [r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)
                           for r in d["qc_rules"]]
    elif isinstance(d.get("qc_rules"), str):
        out["qc_rules"] = [d["qc_rules"]]
    out["dataset"] = d.get("dataset") or d.get("title") or d.get("name")
    return out


# ============================================================ 清洗

def _dictionary_for_col(dictionary: dict, col: str) -> tuple[str | None, list[float] | None, str | None]:
    """按列名找单位/物理范围/角色（支持大小写、下划线/空格差异）。"""
    def pick(mapping):
        if col in mapping:
            return mapping[col]
        low = _norm_key(col)
        for k, v in mapping.items():
            if _norm_key(k) == low:
                return v
        return None
    return pick(dictionary.get("units") or {}), pick(dictionary.get("bounds") or {}), \
        pick(dictionary.get("roles") or {})


def _looks_numeric(rows: list[list[str]], j: int) -> bool:
    vals = [cl.strip_text(r[j]) if j < len(r) else "" for r in rows]
    nonempty = [v for v in vals if v != "" and v.lower() not in
                ("na", "n/a", "null", "nan", "-", "—", "nd", "-999", "-9999")]
    if not nonempty:
        return False
    ok = 0
    for v in nonempty[:300]:
        dec, _ = cl.parse_number(v)
        if dec is not None:
            ok += 1
    return ok / max(1, len(nonempty)) >= 0.8


def clean_dataset(table_path: str, dictionary: dict, table_label: str | None = None,
                  duplicate_policy: str = "drop_exact", table_override: dict | None = None) -> dict:
    """按字典清洗表格并逐格留痕。返回清洗结果 + 大量审计字段。"""
    tbl = table_override if table_override is not None else read_any_table(table_path)
    # 数据库辅助表提供字段单位/QC 限值：只补充字典缺失项并记录来源，不改任何原始值
    _db_lim = (tbl.get("meta") or {}).get("db_qc_limits") or {}
    if _db_lim:
        dictionary = dict(dictionary or {})
        dictionary["units"] = dict(dictionary.get("units") or {})
        dictionary["bounds"] = {k: list(v) for k, v in (dictionary.get("bounds") or {}).items()}
        dictionary["notes"] = list(dictionary.get("notes") or [])
        _matched = []
        for _mcol, _spec in _db_lim.items():
            if _spec.get("unit") and not _dictionary_for_col(dictionary, _mcol)[0]:
                dictionary["units"][_mcol] = _spec["unit"]
            if _spec.get("lower") is not None and _spec.get("upper") is not None \
                    and not _dictionary_for_col(dictionary, _mcol)[1]:
                dictionary["bounds"][_mcol] = [float(_spec["lower"]), float(_spec["upper"])]
            _matched.append(f"{_mcol}[{_spec.get('lower')},{_spec.get('upper')}] {_spec.get('unit') or ''}".strip())
        dictionary["db_units_bounds"] = _db_lim
        dictionary["notes"] = [n for n in dictionary["notes"] if not str(n).startswith("未提供数据字典")]
        dictionary["notes"].append(
            "数据库辅助表提供字段单位/QC 限值：" +
            "；".join(_matched) + "；已作为字段单位/物理可行域参与清洗（无独立字典文件）")
    header = [cl.strip_text(h) for h in tbl["header"]]
    rows = tbl["rows"]
    line_numbers = tbl.get("line_numbers") or list(range(2, len(rows) + 2))
    table_label = table_label or os.path.basename(table_path)

    # 表头去重/空名
    seen: dict[str, int] = {}
    fixed_header = []
    header_changes = []
    for j, h in enumerate(header):
        name = h if h else f"col_{j + 1}"
        if name in seen:
            seen[name] += 1
            new = f"{name}_{seen[name]}"
            header_changes.append({"index": j, "old": h, "new": new, "rule": "header_dedup"})
            name = new
        else:
            seen[name] = 1
        fixed_header.append(name)
    header = fixed_header

    # 列类型判定
    col_types: dict[str, str] = {}
    for j, col in enumerate(header):
        unit, bounds, role = _dictionary_for_col(dictionary, col)
        is_num = unit is not None or bounds is not None or _looks_numeric(rows, j)
        if role and str(role).lower() in ("group", "class", "category", "label", "treatment", "arm"):
            # 字典明确说分类，且不是明显连续数值
            uniq = {cl.strip_text(r[j]) for r in rows if j < len(r) and cl.strip_text(r[j])}
            if len(uniq) <= 12:
                is_num = False
        col_types[col] = "numeric" if is_num else "category"

    # 分类标签规范化映射：同义的大小写/空白变体归到出现最多的规范写法（R10，可回查）
    cat_canon: dict[str, dict[str, str]] = {}
    for j, col in enumerate(header):
        if col_types[col] != "category":
            continue
        counts: dict[str, dict[str, int]] = {}
        first_pos: dict[str, dict[str, int]] = {}
        for k, r in enumerate(rows):
            s0 = cl.strip_text(r[j]) if j < len(r) else ""
            if s0 == "":
                continue
            low0 = s0.casefold()
            counts.setdefault(low0, {})
            counts[low0][s0] = counts[low0].get(s0, 0) + 1
            first_pos.setdefault(low0, {}).setdefault(s0, k)
        mapping: dict[str, str] = {}
        for low0, cnt in counts.items():
            # 出现次数最多者优先；并列取最早出现者
            canon0 = sorted(cnt.items(), key=lambda kv: (-kv[1], first_pos[low0][kv[0]]))[0][0]
            mapping[low0] = canon0
        cat_canon[col] = mapping

    tokens = cl.DEFAULT_TOKENS.copy()
    for k, v in (dictionary.get("tokens") or {}).items():
        kk = k.lower()
        if "sentinel" in kk:
            tokens["sentinel"] = v
        elif "blank" in kk or "missing" in kk:
            tokens["blank"] = v
        elif kk == "nd" or "nd_token" in kk:
            tokens["nd"] = v
        elif "lod" in kk:
            tokens["lod"] = v
    # 字典 qc_rules 文本里提到的哨兵值补进 token
    qc_text = " ".join(dictionary.get("qc_rules") or [])
    for m in re.findall(r"(?<![\w.])-9{3,}(?:\.0)?", qc_text):
        if m not in tokens["sentinel"]:
            tokens["sentinel"].append(m)

    change_log: list[dict] = []
    missing_cells: list[dict] = []
    out_of_bounds: list[dict] = []
    state_counts: dict[str, dict[str, int]] = {c: {} for c in header}
    parsed_rows: list[dict] = []
    field_decimals: dict[str, int] = {}

    for i, raw_row in enumerate(rows):
        # 补齐短行 / 截断长行（记录）
        if len(raw_row) < len(header):
            raw_row = list(raw_row) + [""] * (len(header) - len(raw_row))
            change_log.append({"row": i + 1, "locator": f"{table_label}#L{line_numbers[i]}",
                               "field": "<row>", "old": "<short row>", "new": "<padded blank>",
                               "rule_id": "R01_row_width", "action": "pad_blank"})
        elif len(raw_row) > len(header):
            raw_row = list(raw_row[:len(header)])
            change_log.append({"row": i + 1, "locator": f"{table_label}#L{line_numbers[i]}",
                               "field": "<row>", "old": "<extra cells>", "new": "<truncated>",
                               "rule_id": "R01_row_width", "action": "truncate"})
        row_obj: dict = {}
        locator = f"{table_label}#L{line_numbers[i]}"
        for j, col in enumerate(header):
            raw = raw_row[j] if j < len(raw_row) else ""
            ctype = col_types[col]
            if ctype == "numeric":
                state, dec, info = cl.classify_cell(raw, tokens, numeric_field=True)
                unit, bounds, _role = _dictionary_for_col(dictionary, col)
                if state in ("number", "true_zero"):
                    # 单位后缀：匹配目标单位则剥离；不匹配/未声明则拒绝并保留原值语义
                    if info.get("unit"):
                        suffix_key = cl.unit_key(info["unit"]) if hasattr(cl, "unit_key") else str(info["unit"]).lower()
                        target_key = cl.unit_key(unit) if (unit and hasattr(cl, "unit_key")) else str(unit or "").lower()
                        if unit and suffix_key == target_key:
                            change_log.append({"row": i + 1, "locator": locator, "field": col,
                                               "old": cl.strip_text(raw), "new": f"{dec} {unit}",
                                               "rule_id": "R02_unit_suffix", "action": "strip_redundant_unit"})
                        else:
                            state_counts[col]["unit_unknown"] = state_counts[col].get("unit_unknown", 0) + 1
                            missing_cells.append({"row": i + 1, "locator": locator, "field": col,
                                                  "raw": cl.strip_text(raw), "state": "unit_unknown"})
                            change_log.append({"row": i + 1, "locator": locator, "field": col,
                                               "old": cl.strip_text(raw), "new": "",
                                               "rule_id": "R02_unit_unknown", "action": "flag_and_exclude"})
                            row_obj[col] = None
                            continue
                    val = float(dec)
                    # 物理可行域：越界值不参与统计（不静默保留，也不插补）
                    if bounds is not None and not (bounds[0] <= val <= bounds[1]):
                        state_counts[col]["out_of_range"] = state_counts[col].get("out_of_range", 0) + 1
                        out_of_bounds.append({"row": i + 1, "locator": locator, "field": col,
                                              "value": val, "bounds": list(bounds),
                                              "rule": "physical_bounds"})
                        missing_cells.append({"row": i + 1, "locator": locator, "field": col,
                                              "raw": repr(val), "state": "out_of_range"})
                        change_log.append({"row": i + 1, "locator": locator, "field": col,
                                           "old": repr(val), "new": "",
                                           "rule_id": "R03_physical_bounds", "action": "flag_and_exclude"})
                        row_obj[col] = None
                        continue
                    canonical = cl.fmt_number(dec)
                    if cl.strip_text(raw) != canonical and not info.get("unit"):
                        change_log.append({"row": i + 1, "locator": locator, "field": col,
                                           "old": cl.strip_text(raw), "new": canonical,
                                           "rule_id": "R04_number_normalize", "action": "normalize_number"})
                    if state == "true_zero":
                        state_counts[col]["true_zero"] = state_counts[col].get("true_zero", 0) + 1
                    else:
                        state_counts[col]["number"] = state_counts[col].get("number", 0) + 1
                    if info.get("decimals") is not None:
                        field_decimals[col] = max(field_decimals.get(col, 0), int(info["decimals"]))
                    row_obj[col] = val
                else:
                    # 缺失/非法：登记状态，保持空，不插补
                    st = state if state in MISSING_STATES else "text"
                    state_counts[col][st] = state_counts[col].get(st, 0) + 1
                    missing_cells.append({"row": i + 1, "locator": locator, "field": col,
                                          "raw": cl.strip_text(raw), "state": st})
                    if cl.strip_text(raw) != "":
                        change_log.append({"row": i + 1, "locator": locator, "field": col,
                                           "old": cl.strip_text(raw), "new": "",
                                           "rule_id": {"sentinel": "R05_sentinel_to_missing",
                                                       "blank": "R06_blank_to_missing",
                                                       "nd": "R06_blank_to_missing",
                                                       "lod": "R06_blank_to_missing",
                                                       "text": "R07_text_to_missing"}.get(st, "R07_text_to_missing"),
                                           "action": f"set_missing:{st}"})
                    row_obj[col] = None
            else:
                s = cl.strip_text(raw)
                low = s.casefold()
                blank_tokens = {cl.strip_text(t).casefold() for t in tokens["blank"]}
                if s == "" or low in blank_tokens:
                    state_counts[col]["blank"] = state_counts[col].get("blank", 0) + 1
                    missing_cells.append({"row": i + 1, "locator": locator, "field": col,
                                          "raw": s, "state": "blank"})
                    if s != "":
                        change_log.append({"row": i + 1, "locator": locator, "field": col,
                                           "old": s, "new": "", "rule_id": "R06_blank_to_missing",
                                           "action": "set_missing:blank"})
                    row_obj[col] = None
                else:
                    if s != raw:
                        change_log.append({"row": i + 1, "locator": locator, "field": col,
                                           "old": str(raw), "new": s,
                                           "rule_id": "R08_whitespace_normalize",
                                           "action": "normalize_whitespace"})
                    canon = (cat_canon.get(col) or {}).get(s.casefold(), s)
                    if canon != s:
                        change_log.append({"row": i + 1, "locator": locator, "field": col,
                                           "old": s, "new": canon,
                                           "rule_id": "R10_category_canonicalize",
                                           "action": "canonicalize_label"})
                        s = canon
                    state_counts[col]["number"] = state_counts[col].get("number", 0) + 1
                    row_obj[col] = s
        row_obj["__locator__"] = locator
        row_obj["__row__"] = i + 1
        parsed_rows.append(row_obj)

    # ---- 完全重复行去重（按清洗后整行内容，不含 locator）
    dropped_rows: list[dict] = []
    kept_rows: list[dict] = []
    first_seen: dict[tuple, dict] = {}
    dup_groups = 0
    for r in parsed_rows:
        key = tuple(("" if r[c] is None else
                     (f"{r[c]:.12g}" if col_types[c] == "numeric" else str(r[c])))
                    for c in header)
        if key in first_seen and duplicate_policy == "drop_exact":
            first = first_seen[key]
            dropped_rows.append({"row": r["__row__"], "locator": r["__locator__"],
                                 "kept_row": first["__row__"], "kept_locator": first["__locator__"],
                                 "rule_id": "R09_exact_duplicate", "reason": "清洗后整行完全相同"})
            continue
        if key in first_seen:
            dup_groups += 1
            dropped_rows.append({"row": r["__row__"], "locator": r["__locator__"],
                                 "kept_row": first_seen[key]["__row__"],
                                 "kept_locator": first_seen[key]["__locator__"],
                                 "rule_id": "R09_exact_duplicate_flag_only", "reason": "重复但按 flag_only 保留"})
        else:
            first_seen[key] = r
            dup_groups += 1
        kept_rows.append(r)

    # ---- 物理范围/字段级盘点
    field_profile = []
    for col in header:
        vals = [r[col] for r in kept_rows if r[col] is not None] if col_types[col] == "numeric" else \
               [r[col] for r in kept_rows if r[col] is not None]
        n_total = len(kept_rows)
        n_missing = sum(count for st, count in state_counts[col].items()
                        if st in MISSING_STATES or st in ("sentinel", "blank", "nd", "lod", "text"))
        rec = {
            "field": col, "type": col_types[col],
            "unit": _dictionary_for_col(dictionary, col)[0],
            "n_rows": n_total, "n_valid": n_total - n_missing, "n_missing": n_missing,
            "missing_rate": round(n_missing / n_total, 6) if n_total else None,
            "states": dict(sorted(state_counts[col].items())),
        }
        if col_types[col] == "numeric" and vals:
            arr = np.asarray(vals, dtype=float)
            rec.update({
                "n": int(arr.size), "mean": fnum(arr.mean()), "median": fnum(np.median(arr)),
                "sd": fnum(arr.std(ddof=1)) if arr.size > 1 else None,
                "min": fnum(arr.min()), "max": fnum(arr.max()),
            })
        elif col_types[col] == "category":
            from collections import Counter
            cnt = Counter(vals)
            rec["n_levels"] = len(cnt)
            rec["levels_top"] = [{"level": k, "n": int(v)} for k, v in cnt.most_common(10)]
        field_profile.append(rec)

    # 清洗表输出（数值保留原始小数位；缺失写空）
    out_header = list(header)
    out_rows = []
    for r in kept_rows:
        row_out = []
        for col in header:
            v = r[col]
            if v is None:
                row_out.append("")
            elif col_types[col] == "numeric":
                d = field_decimals.get(col)
                if float(v).is_integer() and d == 0:
                    row_out.append(str(int(v)))
                elif d is not None and d <= 8:
                    row_out.append(f"{float(v):.{d}f}".rstrip("0").rstrip(".") if d > 0 else str(int(round(float(v)))))
                else:
                    row_out.append(f"{float(v):.12g}")
            else:
                row_out.append(str(v))
        out_rows.append(row_out)

    clean_records = []
    for r in kept_rows:
        rec = {c: r[c] for c in header}
        rec["_locator"] = r["__locator__"]
        clean_records.append(rec)

    return {
        "header": header, "col_types": col_types, "records": clean_records,
        "out_header": out_header, "out_rows": out_rows,
        "change_log": change_log, "missing_cells": missing_cells,
        "out_of_bounds": out_of_bounds, "header_changes": header_changes,
        "dropped_rows": dropped_rows, "field_profile": field_profile,
        "meta": tbl.get("meta", {}), "line_numbers": line_numbers,
        "row_accounting": {
            "raw_rows": len(rows), "kept_rows": len(kept_rows),
            "dropped_rows": len(dropped_rows), "conserved": len(rows) == len(kept_rows) + len(dropped_rows),
            "duplicate_groups": dup_groups,
            "blank_rows_skipped": len((tbl.get("meta") or {}).get("blank_rows_skipped") or []),
            "preamble_lines": len((tbl.get("meta") or {}).get("preamble") or []),
        },
        "table_label": table_label, "dictionary": dictionary,
        "source_path": os.path.abspath(table_path),
    }


def numeric_column(clean: dict, col: str) -> list[tuple[int, float]]:
    """返回 [(行号, 值)]，缺失行不出现（不插补）。"""
    out = []
    for i, r in enumerate(clean["records"], 1):
        v = r.get(col)
        if isinstance(v, (int, float)) and v == v:
            out.append((i, float(v)))
    return out


def categorical_column(clean: dict, col: str) -> list[tuple[int, str]]:
    out = []
    for i, r in enumerate(clean["records"], 1):
        v = r.get(col)
        if v is not None and v != "":
            out.append((i, str(v)))
    return out


# ============================================================ 描述统计

def describe_array(values, unit=None, total_n=None) -> dict:
    arr = np.asarray([v for v in values if v is not None and not (isinstance(v, float) and math.isnan(v))],
                     dtype=float)
    n = int(arr.size)
    rec = {"n": n, "n_missing": (int(total_n) - n) if total_n is not None else None,
           "unit": unit, "mean": None, "median": None, "sd": None, "se": None,
           "q1": None, "q3": None, "iqr": None, "min": None, "max": None,
           "skewness": None, "kurtosis_excess": None}
    if n == 0:
        return rec
    rec.update({
        "mean": fnum(arr.mean()),
        "median": fnum(np.median(arr)),
        "min": fnum(arr.min()), "max": fnum(arr.max()),
        "q1": fnum(np.percentile(arr, 25, method="linear")),
        "q3": fnum(np.percentile(arr, 75, method="linear")),
    })
    if n > 1:
        sd = float(arr.std(ddof=1))
        rec["sd"] = fnum(sd)
        rec["se"] = fnum(sd / math.sqrt(n))
        rec["iqr"] = fnum(rec["q3"] - rec["q1"])
        if sd > 0:
            _t = float(stats.t.ppf(0.975, n - 1))
            _me = _t * sd / math.sqrt(n)
            rec["mean_ci95"] = [fnum(float(arr.mean()) - _me), fnum(float(arr.mean()) + _me)]
        else:
            rec["mean_ci95"] = [fnum(float(arr.mean())), fnum(float(arr.mean()))]
    if n > 2:
        with np.errstate(all="ignore"):
            rec["skewness"] = fnum(stats.skew(arr, bias=False)) if np.ptp(arr) > 0 else None
        if n > 3 and np.ptp(arr) > 0:
            rec["kurtosis_excess"] = fnum(stats.kurtosis(arr, bias=False, fisher=True))
    return rec


def descriptive_all(clean: dict) -> dict:
    out = {"columns": {}, "categorical": {}, "notes": []}
    dic = clean["dictionary"]
    for col in clean["header"]:
        unit = _dictionary_for_col(dic, col)[0]
        if clean["col_types"][col] == "numeric":
            vals = [r[col] for r in clean["records"]]
            out["columns"][col] = describe_array([v for v in vals if v is not None], unit=unit,
                                                 total_n=len(clean["records"]))
        else:
            vc = categorical_column(clean, col)
            counts: dict[str, int] = {}
            for _, v in vc:
                counts[v] = counts.get(v, 0) + 1
            out["categorical"][col] = {"n": len(vc), "levels": counts,
                                       "proportion": {k: round(v / max(1, len(vc)), 6)
                                                      for k, v in counts.items()}}
    return out


# ============================================================ 前提检验

def normality_check(values) -> dict:
    arr = np.asarray(values, dtype=float)
    n = int(arr.size)
    n_unique = int(np.unique(arr).size)
    res = {"test": "Shapiro-Wilk", "n": n, "statistic": None, "p_value": None,
           "pass": None, "alpha": ALPHA, "skewness": None, "note": ""}
    if n < 3:
        res["note"] = "样本量不足(n<3)，无法检验正态性，不适用参数方法"
        res["pass"] = False
        return res
    if n_unique < 2:
        res["note"] = "方差为零（常数），正态性检验不适用"
        res["pass"] = False
        return res
    with np.errstate(all="ignore"):
        res["skewness"] = fnum(stats.skew(arr, bias=False))
    if n <= 5000:
        stat, p = stats.shapiro(arr)
        res.update({"statistic": fnum(stat), "p_value": fnum(p), "pass": bool(p >= ALPHA)})
    else:
        # 大样本：Shapiro 上限 5000，确定性等距子样本 + 说明
        idx = np.linspace(0, n - 1, 5000).astype(int)
        stat, p = stats.shapiro(arr[idx])
        res.update({"statistic": fnum(stat), "p_value": fnum(p), "pass": bool(p >= ALPHA),
                    "note": f"n={n}>5000，Shapiro-Wilk 用确定性等距子样本 n=5000；同时报告偏度"})
    return res


def variance_check(groups: list[np.ndarray], normal_all: bool | None = None) -> dict:
    res = {"levene": None, "bartlett": None, "equal_var": None, "note": ""}
    valid = [g for g in groups if g.size >= 2]
    if len(valid) < 2:
        res["note"] = "有效组不足 2 个，无法检验方差齐性"
        return res
    if all(np.ptp(g) == 0 for g in valid):
        res["note"] = "所有组方差为零（常数），方差齐性不适用"
        return res
    try:
        stat, p = stats.levene(*valid, center="median")
        res["levene"] = {"center": "median (Brown-Forsythe)", "statistic": fnum(stat),
                         "p_value": fnum(p), "df_num": len(valid) - 1,
                         "df_den": int(sum(g.size for g in valid) - len(valid))}
    except Exception as e:
        res["levene"] = {"error": str(e)}
    if normal_all and all(np.ptp(g) > 0 for g in valid):
        try:
            stat_b, p_b = stats.bartlett(*valid)
            res["bartlett"] = {"statistic": fnum(stat_b), "p_value": fnum(p_b)}
        except Exception as e:
            res["bartlett"] = {"error": str(e)}
    if res["levene"] and res["levene"].get("p_value") is not None:
        res["equal_var"] = bool(res["levene"]["p_value"] >= ALPHA)
    return res


# ============================================================ 效应量与区间工具

def _boot_indices(n: int, rng) -> np.ndarray:
    return rng.integers(0, n, n)


def bootstrap_ci(sample, stat_fn, seed=SEED, n_boot=BOOT_DEFAULT,
                 level: float = 0.95) -> dict:
    """百分位 bootstrap CI；保证点估计落在区间内。sample 可以是数组或数组列表。"""
    rng = np.random.default_rng(seed)
    point = stat_fn(sample)
    # 规模自适应：超大样本降低重采样次数以控制耗时，仍保持固定种子与确定性
    try:
        _total_n = sum(len(g) for g in sample) if (isinstance(sample, (list, tuple)) and sample and
                                                   isinstance(sample[0], (list, tuple, np.ndarray))) \
            else (sample.shape[0] if hasattr(sample, "shape") and getattr(sample, "ndim", 1) >= 1 else len(sample))
        if _total_n > 20000:
            n_boot = min(n_boot, 500)
    except Exception:
        pass
    if not np.isfinite(point):
        return {"estimate": None, "lower": None, "upper": None, "level": level,
                "method": "bootstrap_percentile", "n_boot": 0}
    vals = []
    if isinstance(sample, (list, tuple)) and sample and isinstance(sample[0], (list, tuple, np.ndarray)):
        groups = [np.asarray(g, dtype=float) for g in sample]
        for _ in range(n_boot):
            res = [g[rng.integers(0, g.size, g.size)] for g in groups]
            try:
                v = stat_fn(res)
            except Exception:
                v = np.nan
            if np.isfinite(v):
                vals.append(float(v))
    else:
        arr = np.asarray(sample, dtype=float)
        for _ in range(n_boot):
            if arr.ndim >= 2:      # 成对/整行重采样（保持配对结构）
                idx = rng.integers(0, arr.shape[0], arr.shape[0])
                res = arr[idx]
            else:
                res = arr[rng.integers(0, arr.size, arr.size)]
            try:
                v = stat_fn(res)
            except Exception:
                v = np.nan
            if np.isfinite(v):
                vals.append(float(v))
    if len(vals) < 10:
        return {"estimate": fnum(point), "lower": fnum(point), "upper": fnum(point),
                "level": level, "method": "bootstrap_percentile_degenerate", "n_boot": len(vals)}
    a = (1 - level) / 2 * 100
    lo = float(np.percentile(vals, a))
    hi = float(np.percentile(vals, 100 - a))
    lo, hi = min(lo, point), max(hi, point)
    return {"estimate": fnum(point), "lower": fnum(lo), "upper": fnum(hi),
            "level": level, "method": f"bootstrap_percentile(B={n_boot}, seed={seed})",
            "n_boot": len(vals)}


def cohen_d_ci(a: np.ndarray, b: np.ndarray, level: float = 0.95) -> dict:
    """Cohen's d（合并 SD）与 Hedges' g 及近似 95% CI（Hedges & Olkin）。"""
    n1, n2 = a.size, b.size
    if n1 < 2 or n2 < 2:
        return {"type": "hedges_g", "value": None, "ci_lower": None, "ci_upper": None}
    sp = math.sqrt(((n1 - 1) * a.var(ddof=1) + (n2 - 1) * b.var(ddof=1)) / (n1 + n2 - 2))
    diff = a.mean() - b.mean()
    if sp == 0:
        return {"type": "hedges_g", "cohens_d": None, "value": None,
                "ci_lower": None, "ci_upper": None, "note": "组内方差均为0，标准化效应量无定义"}
    d = diff / sp
    J = 1 - 3 / (4 * (n1 + n2) - 9)
    g = J * d
    se_d = math.sqrt((n1 + n2) / (n1 * n2) + d * d / (2 * (n1 + n2)))
    z = stats.norm.ppf(1 - (1 - level) / 2)
    d_lo, d_hi = d - z * se_d, d + z * se_d
    return {
        "type": "hedges_g", "cohens_d": fnum(d), "value": fnum(g),
        "ci_lower": fnum(J * d_lo), "ci_upper": fnum(J * d_hi),
        "level": level, "ci_method": "Hedges-Olkin 近似SE",
        "correction_J": fnum(J),
        "benchmark": "小|d|=0.2 中=0.5 大=0.8（仅作参照，需结合领域意义）",
    }


def rank_biserial_from_u(u: float, n1: int, n2: int) -> float:
    return 2.0 * u / (n1 * n2) - 1.0


def holm_adjust(pvals: list[float]) -> list[float]:
    m = len(pvals)
    order = sorted(range(m), key=lambda i: (pvals[i] if pvals[i] is not None else 1.0))
    adj = [None] * m
    running = 0.0
    for rank, i in enumerate(order):
        p = pvals[i] if pvals[i] is not None else 1.0
        val = min(1.0, (m - rank) * p)
        running = max(running, val)
        adj[i] = min(1.0, running)
    return adj


def magnitude_label(value: float | None, kind: str = "d") -> str:
    if value is None:
        return "无法判断"
    a = abs(value)
    if kind == "r":
        cuts = (0.1, 0.3, 0.5)
        names = ("可忽略", "小", "中等", "大")
    elif kind == "v":
        cuts = (0.1, 0.3, 0.5)
        names = ("可忽略", "小", "中等", "大")
    else:
        cuts = (0.2, 0.5, 0.8)
        names = ("可忽略", "小", "中等", "大")
    for c, nm in zip(cuts, names):
        if a < c:
            return nm
    return "大"


def sig_text(p) -> str:
    if p is None:
        return "p 不可用"
    if p < 0.001:
        return "p < 0.001"
    return f"p = {p:.4g}"


def high_missing_fields(clean: dict, warn: float = 0.2, severe: float = 0.5) -> list[dict]:
    """字段缺失率告警：>=warn(20%) 记 warn；>=severe(50%) 记 severe（不建议用于推断）。"""
    out = []
    for f in clean.get("field_profile") or []:
        rate = f.get("missing_rate")
        if rate is not None and rate >= warn:
            out.append({"field": f["field"], "missing_rate": round(float(rate), 6),
                        "n_missing": f.get("n_missing"), "n_rows": f.get("n_rows"),
                        "severity": "severe" if rate >= severe else "warn",
                        "note": "缺失率过高，不建议用于推断（仅可作探索性描述）" if rate >= severe
                                else "缺失率偏高，统计量代表性需谨慎"})
    return out


# ============================================================ 设计识别

GROUP_WORDS = ("组", "组间", "差异", "比较", "类别", "分组", "物种", "品种", "处理", "等级",
               "group", "groups", "compare", "comparison", "difference", "species", "class",
               "category", "treatment", "between", "anova", "多组", "两组")
CORR_WORDS = ("相关", "关联", "关系", "联系", "correlation", "association", "relationship",
              "correlate", "相关分析")
PAIRED_WORDS = ("配对", "paired", "前后", "pre-post", "before-after", "重复测量", "同体",
                "paired t", "wilcoxon")
CATASSOC_WORDS = ("列联", "卡方", "构成比", "比例差异", "chi-square", "chi square",
                  "contingency", "分类数据", "categorical association")
GROUP_NAME_HINTS = ("group", "class", "species", "type", "category", "treatment", "site",
                    "batch", "sex", "grade", "arm", "cohort", "label", "组", "类别", "分类")
ROLE_GROUP = ("group", "class", "category", "label", "treatment", "arm", "grouping")
ROLE_TARGET = ("target", "target_metric", "outcome", "response", "dependent", "value", "metric")


def _cardinality(clean: dict, col: str) -> tuple[int, float]:
    vals = [r[col] for r in clean["records"] if r[col] is not None and r[col] != ""]
    n = len(clean["records"])
    return (len(set(map(str, vals))), len(vals) / max(1, n))


DESC_WORDS = ("描述统计", "描述性统计", "概括", "汇总", "数据质量", "质量检查", "清洗", "缺失值", "异常值",
              "重复记录", "分布", "基本统计", "统计描述", "exploratory", "descriptive", "summary",
              "summarize", "data quality", "missing", "outlier", "duplicate", "distribution", "profile")
INFER_WORDS = ("检验", "差异", "比较", "显著", "相关", "关联", "关系", "影响", "预测", "回归", "效应",
               "置信区间", "高于", "低于", "不同", "分组", "组间", "配对", "列联", "卡方",
               "test", "compare", "difference", "significant", "correlation", "association",
               "relationship", "effect", "confidence interval", "predict", "regression", "group")
GROUP_WORDS_EXT = ("组间", "两组", "三组", "多组", "不同", "差异", "比较", "分组", "品种", "种类",
                   "类别", "类型", "species", "class", "group", "between", "compare", "difference",
                   "anova", "cultivar", "treatment")
CORR_WORDS_EXT = ("相关", "关联", "关系", "线性", "趋势", "correlation", "relationship",
                  "association", "pearson", "spearman", "correlate")
PAIRED_WORDS_EXT = ("配对", "前后", "治疗前", "治疗后", "同一", "自身对照", "pre", "post",
                    "before", "after", "paired", "repeated measure", "baseline")
CAT_WORDS_EXT = ("列联", "卡方", "分类变量", "频率", "占比", "比例", "构成", "交叉表",
                  "contingency", "chi-square", "chi square", "fisher", "proportion", "cross-tab")
REG_WORDS_EXT = ("回归", "预测", "解释变异", "解释力度", "影响因素", "贡献", "线性模型", "建模",
                 "regression", "predict", "ols", "linear model", "determinants", "influence")
ONE_WORDS_EXT = ("参考值", "标准值", "目标值", "已知均值", "是否等于", "是否高于", "是否低于",
                 "单样本", "one-sample", "one sample", "reference value", "mu0")


def _kw_hit(text: str, words) -> bool:
    """关键词命中：中文按子串；纯 ASCII 词按词边界匹配（避免 'pre' 命中 'compressive'）。"""
    for w in words:
        wl = str(w).lower()
        if not wl:
            continue
        if all(ord(ch) < 128 for ch in wl):
            if re.search(r"(?<![a-z0-9_])" + re.escape(wl) + r"(?![a-z0-9_])", text):
                return True
        elif wl in text:
            return True
    return False


def detect_design(clean: dict, task_text: str = "", case_dict: dict | None = None,
                  spec_override: dict | None = None) -> dict:
    """根据显式 spec / case 字段 / 任务说明 + 数据形态识别设计。

    先判断任务意图：只要"描述/清洗/概括"且没有任何推断/比较/关联/回归语义时，不强行做推断
    （返回 descriptive_only，status=partial 并说明）；有推断语义才按配对→分组→列联→回归/相关选设计。
    """
    case_dict = case_dict or {}
    task = (task_text or "").lower()
    task_present = bool(task.strip())
    cols = clean["header"]
    dic = clean["dictionary"]
    numeric_cols = [c for c in cols if clean["col_types"][c] == "numeric"]

    def col_in_task(c):
        return _norm_key(c) in _norm_key(task) or str(c).lower() in task

    def role_of(c):
        return str(_dictionary_for_col(dic, c)[2] or "").strip().lower()

    # 1) 显式 spec：--spec 或 case.json 的 analysis/design/stats
    explicit = None
    for cand in (spec_override,):
        if isinstance(cand, dict) and cand:
            explicit = cand
    if explicit is None:
        for key in ("analysis", "design", "stats", "analysis_spec", "statistical_design"):
            v = case_dict.get(key)
            if isinstance(v, dict) and (v.get("type") or v.get("design") or v.get("method")):
                explicit = v
                break
    if explicit:
        typ = str(explicit.get("type") or explicit.get("design") or "").lower()
        typ_map = {
            "two_group": "two_group", "two-sample": "two_group", "t_test": "two_group",
            "two_sample": "two_group", "independent_t": "two_group",
            "multi_group": "multi_group", "anova": "multi_group", "oneway_anova": "multi_group",
            "three_group": "multi_group", "group_comparison": "multi_group",
            "paired": "paired", "paired_t": "paired", "paired_test": "paired",
            "correlation": "correlation", "association": "correlation", "corr": "correlation",
            "categorical": "categorical_association", "chi_square": "categorical_association",
            "regression": "regression", "linear_regression": "regression", "ols": "regression",
            "one_sample": "one_sample", "one-sample": "one_sample", "one_sample_t": "one_sample",
            "descriptive": "descriptive_only", "descriptive_only": "descriptive_only",
        }
        typ = typ_map.get(typ, typ)
        gcol = _find_col(cols, explicit.get("group_col") or explicit.get("group") or "")
        vcol = _find_col(cols, explicit.get("value_col") or explicit.get("outcome") or
                         explicit.get("value") or explicit.get("target") or "")
        xcol = _find_col(cols, explicit.get("x") or explicit.get("predictor") or "")
        ycol = _find_col(cols, explicit.get("y") or explicit.get("outcome") or explicit.get("target") or "")
        design = {"type": typ, "group_col": gcol, "value_col": vcol,
                  "x": xcol, "y": ycol,
                  "approach": "explicit_spec", "rationale": "按 case/spec 显式声明的设计选择方法"}
        if typ == "regression":
            preds = explicit.get("predictors") or explicit.get("x") or []
            if isinstance(preds, str):
                preds = [preds]
            pcols = []
            for pd in preds:
                pc = _find_col(cols, pd)
                if pc and pc not in pcols:
                    pcols.append(pc)
            if not pcols:
                pcols = [c for c in numeric_cols if c != (ycol or vcol)]
            design["predictors"] = pcols
            design["x"] = pcols
            design["y"] = ycol or vcol
        if typ == "one_sample":
            design["value_col"] = vcol or ycol or (numeric_cols[0] if numeric_cols else None)
            mu0 = explicit.get("mu0") if explicit.get("mu0") is not None else explicit.get("mu")
            try:
                design["mu0"] = float(mu0) if mu0 is not None else 0.0
            except (TypeError, ValueError):
                design["mu0"] = 0.0
            design["alternative"] = str(explicit.get("alternative") or "two-sided")
            design["y"] = design["value_col"]
        if typ == "descriptive_only":
            design["rationale"] = "显式声明仅做描述统计/清洗"
        return design

    # 2) 字段评分
    def score_group_col(c):
        k, cover = _cardinality(clean, c)
        if k < 2 or k > 12 or cover < 0.7:
            return -1e9
        if clean["col_types"][c] == "numeric":
            vals = [r[c] for r in clean["records"] if isinstance(r[c], (int, float))]
            if vals and not all(abs(v - round(v)) < 1e-9 for v in vals[:200]):
                return -1e9
            if not (role_of(c) in ROLE_GROUP or col_in_task(c) or any(h in c.lower() for h in GROUP_NAME_HINTS)):
                return -1e9
        s = 0.0
        if clean["col_types"][c] == "category":
            s += 3
        if role_of(c) in ROLE_GROUP:
            s += 4
        if col_in_task(c):
            s += 4
        if any(h in c.lower() for h in GROUP_NAME_HINTS):
            s += 2
        if 2 <= k <= 6:
            s += 1
        return s

    def score_value_col(c):
        if clean["col_types"][c] != "numeric":
            return -1e9
        k, _ = _cardinality(clean, c)
        if k <= 2 and role_of(c) not in ROLE_TARGET:
            return -1e9
        s = 0.0
        if col_in_task(c):
            s += 5
        if role_of(c) in ROLE_TARGET:
            s += 4
        if _dictionary_for_col(dic, c)[0] or _dictionary_for_col(dic, c)[1]:
            s += 2
        if k > 12:
            s += 2
        return s

    group_scores = [(score_group_col(c), c) for c in cols]
    group_scores.sort(reverse=True)
    best_group_score, best_group = group_scores[0] if group_scores else (-1e9, None)

    value_scores = [(score_value_col(c), c) for c in numeric_cols if c != best_group]
    value_scores.sort(reverse=True)
    best_val_score, best_val = value_scores[0] if value_scores else (-1e9, None)

    # 先去掉明确否定的子句（"不要求推断检验/不做比较"），避免把否定词当成推断意图
    task_kw = re.sub(r"(?:不要求|不需要|无需|无须|不做|不用|不必)[^。；;，,\n]*", " ", task)
    has_group_word = _kw_hit(task_kw, GROUP_WORDS) or _kw_hit(task_kw, GROUP_WORDS_EXT)
    has_corr_word = _kw_hit(task_kw, CORR_WORDS) or _kw_hit(task_kw, CORR_WORDS_EXT)
    has_paired_word = _kw_hit(task_kw, PAIRED_WORDS) or _kw_hit(task_kw, PAIRED_WORDS_EXT)
    has_cat_word = _kw_hit(task_kw, CATASSOC_WORDS) or _kw_hit(task_kw, CAT_WORDS_EXT)
    has_reg_word = _kw_hit(task_kw, REG_WORDS_EXT)
    has_one_word = _kw_hit(task_kw, ONE_WORDS_EXT)

    has_desc_word = _kw_hit(task_kw, DESC_WORDS)
    has_infer_word = _kw_hit(task_kw, INFER_WORDS) or has_group_word or has_corr_word \
        or has_paired_word or has_cat_word or has_reg_word or has_one_word

    # 3) 任务只要求描述/清洗：不替用户做未经要求的推断
    if task_present and has_desc_word and not has_infer_word:
        return {"type": "descriptive_only", "approach": "task_intent_descriptive",
                "rationale": "任务说明只要求描述统计/数据质量/清洗汇总，未要求组间比较、关联或检验；"
                             "仅输出描述统计与质量证据（不强行做推断）"}

    # 4) 单样本参考值（仅当任务提到参考值/one-sample 且能解析出 mu0）
    if has_one_word and best_val:
        mu0 = None
        m = re.search(r"(?:参考值|标准值|目标值|已知均值|mu0|reference)\s*(?:=|为|是|:|：)?\s*([-+]?\d+(?:\.\d+)?)", task)
        if m:
            mu0 = float(m.group(1))
        if mu0 is None:
            for key in ("mu0", "reference_value", "target_value"):
                if isinstance(case_dict.get(key), (int, float)):
                    mu0 = float(case_dict[key])
                    break
        if mu0 is not None:
            alt = "two-sided"
            if _kw_hit(task, ("高于", "greater", "大于")):
                alt = "greater"
            elif _kw_hit(task, ("低于", "less", "小于")):
                alt = "less"
            return {"type": "one_sample", "value_col": best_val, "y": best_val, "mu0": mu0,
                    "alternative": alt, "approach": "task_text+data",
                    "rationale": f"单样本与参考值 μ0={mu0} 比较；按分布前提选单样本 t 或 Wilcoxon 符号秩"}

    # 5) 配对：两个数值列 + 配对词
    if has_paired_word and len(numeric_cols) >= 2:
        named = [c for c in numeric_cols if col_in_task(c)]
        if len(named) >= 2:
            return {"type": "paired", "x": named[0], "y": named[1],
                    "approach": "task_text+data", "rationale": "任务明确配对设计，比较两列配对差值"}
        return {"type": "paired", "x": numeric_cols[0], "y": numeric_cols[1],
                "approach": "task_text+data", "rationale": "任务含配对关键词，取前两个数值列为配对测量"}

    # 6) 分组比较：有分组列 +（任务含组词 或 字典角色=group 或 分组列被点名）
    group_evidence = (has_group_word or role_of(best_group or "") in ROLE_GROUP
                      or (best_group and col_in_task(best_group)))
    if best_group and best_val and group_evidence and best_group_score >= 3:
        k, _ = _cardinality(clean, best_group)
        design_type = "two_group" if k == 2 else "multi_group"
        return {"type": design_type, "group_col": best_group, "value_col": best_val,
                "n_levels": k, "approach": "task_text+data",
                "rationale": (f"分组变量 {best_group} 有 {k} 个水平且覆盖充分，"
                              f"观测指标 {best_val} 为连续数值 → "
                              f"{'两组独立比较' if k == 2 else '多组独立比较'}设计")}

    # 7) 分类关联
    if has_cat_word:
        cats = [c for c in cols if clean["col_types"][c] == "category"]
        if len(cats) >= 2:
            named = [c for c in cats if col_in_task(c)]
            use = (named + [c for c in cats if c not in named])[:2]
            return {"type": "categorical_association", "x": use[0], "y": use[1],
                    "approach": "task_text+data", "rationale": "分类变量 + 列联/卡方关键词 → 列联表关联强度"}

    # 8) 回归（任务明确要求回归/预测/解释变异/影响因素）
    if has_reg_word and best_val and best_val_score >= 3 and len(numeric_cols) >= 2:
        preds = []
        for c in numeric_cols:
            if c == best_val:
                continue
            k_c, _ = _cardinality(clean, c)
            if k_c <= 12 and all(isinstance(r.get(c), (int, float)) and abs(r[c] - round(r[c])) < 1e-9
                                 for r in clean["records"] if isinstance(r.get(c), (int, float))):
                continue  # 低基数整数列（如 class=1/2/3）不作为连续预测变量
            preds.append(c)
        if preds:
            return {"type": "regression", "predictors": preds, "x": preds, "y": best_val,
                    "approach": "task_text+data",
                    "rationale": (f"任务含回归/预测/影响因素语义，目标变量 {best_val}，"
                                  f"连续预测变量 {preds} → 多元线性回归（OLS），并做残差与共线性诊断")}

    # 9) 相关：两个数值列 +（相关词 或 字典 target_metric + 其它数值列）
    if len(numeric_cols) >= 2 and (has_corr_word or any(role_of(c) in ROLE_TARGET for c in numeric_cols)):
        target = best_val
        named = [c for c in numeric_cols if c != target and col_in_task(c)]
        xcol = named[0] if named else next((c for c in numeric_cols if c != target), None)
        if target and xcol:
            return {"type": "correlation", "x": xcol, "y": target,
                    "approach": "task_text+data",
                    "rationale": (f"两个连续变量 {xcol} 与 {target} 的关联问题；"
                                  f"先做分布/异常/线性检查，再在 Pearson 与 Spearman 间按前提选择；"
                                  f"其余数值变量见补充相关矩阵")}

    # 10) 退化：仅描述
    return {"type": "descriptive_only",
            "approach": "fallback",
            "rationale": "未识别到明确的组间/配对/相关设计；仅给出描述统计与前提记录，不做未经设计的推断"}


# ============================================================ 异常值标记与敏感性

def detect_outliers(clean: dict) -> list[dict]:
    """对每个数值列做两种稳健异常标记（只标记，不删除、不盖帽、不改值）：
    1) MAD 稳健 z：|x - median| / (1.4826*MAD) > 3.5；
    2) Tukey 远端点：x < Q1 - 3*IQR 或 x > Q3 + 3*IQR（IQR>0 时）。
    MAD=0 时退到 IQR/1.349 作尺度；n<5 的列不标记。"""
    flags = []
    for col in clean["header"]:
        if clean["col_types"][col] != "numeric":
            continue
        obs = [(i, r) for i, r in enumerate(clean["records"], 1) if isinstance(r.get(col), (int, float))]
        if len(obs) < 5:
            continue
        vals = np.asarray([float(r[col]) for _, r in obs], dtype=float)
        med = float(np.median(vals))
        mad = float(np.median(np.abs(vals - med)))
        q1, q3 = [float(x) for x in np.percentile(vals, [25, 75])]
        iqr = q3 - q1
        scale = 1.4826 * mad if mad > 0 else (iqr / 1.349 if iqr > 0 else 0.0)
        for (i, r), v in zip(obs, vals):
            methods = []
            rz = None
            if scale > 0:
                rz = abs(float(v) - med) / scale
            mild = bool(iqr > 0 and (v < q1 - 1.5 * iqr or v > q3 + 1.5 * iqr))
            far = bool(iqr > 0 and (v < q1 - 3 * iqr or v > q3 + 3 * iqr))
            # 稳健 z 必须同时越过 Tukey 内篱笆才算异常：避免在零膨胀/强偏态分布上
            # 把一大片正常上尾值都标成异常（只标记也会误导读者）
            if rz is not None and rz > 3.5 and (mild or far):
                methods.append("robust_z>3.5_and_beyond_tukey_fence")
            if far:
                methods.append("tukey_far_outside_3IQR")
            if methods:
                flags.append({"row": i, "locator": r.get("__locator__") or f"clean_row:{i}",
                              "field": col, "value": fnum(float(v)), "methods": methods,
                              "robust_z": fnum(rz), "median": fnum(med), "scale": fnum(scale),
                              "q1": fnum(q1), "q3": fnum(q3)})
    return flags


def outlier_summary(clean: dict, flags: list[dict]) -> dict:
    by: dict[str, int] = {}
    for fl in flags:
        by[fl["field"]] = by.get(fl["field"], 0) + 1
    return {
        "n_flagged": len(flags), "by_field": by, "removed_rows": 0,
        "policy": "flag_only_not_removed",
        "methods": {"robust_z": "|x - median| / (1.4826*MAD) > 3.5 且越过 Tukey 1.5×IQR 内篱笆（MAD=0 时尺度取 IQR/1.349）",
                    "tukey_far": "x < Q1 - 3*IQR 或 x > Q3 + 3*IQR（IQR>0 时，远端点）"},
        "note": "异常值只标记与做敏感性对照，不删除、不盖帽、不改值；主结果基于全部有效观测",
    }


def add_outlier_sensitivity(clean: dict, design: dict, analysis: dict, flags: list[dict]) -> dict | None:
    """主结果之外给一份'剔除被标记异常行后'的敏感性对照（不替代主结果）。"""
    if not flags or analysis.get("status") != "success":
        return None
    t = design.get("type")
    if t == "correlation":
        fields = {design.get("x"), design.get("y")}
    elif t in ("two_group", "multi_group"):
        fields = {design.get("value_col")}
    elif t == "paired":
        fields = {design.get("x"), design.get("y")}
    else:
        return None
    bad_rows = {fl["row"] for fl in flags if fl["field"] in fields}
    if not bad_rows or len(bad_rows) >= len(clean["records"]) - 5:
        return None
    recs = [r for i, r in enumerate(clean["records"], 1) if i not in bad_rows]
    sub = dict(clean)
    sub["records"] = recs
    try:
        a2 = run_analysis(sub, design)
    except Exception as e:  # 敏感性对照失败不拖垮主流程，如实登记
        return {"n_flagged_rows": len(bad_rows), "error": str(e)}
    if a2.get("status") != "success":
        return {"n_flagged_rows": len(bad_rows), "status": a2.get("status"),
                "note": "剔除标记异常行后样本不足/检验不可用"}
    ci2 = a2.get("confidence_interval") or {}
    return {
        "n_flagged_rows": len(bad_rows), "n_remaining": len(recs),
        "test": (a2.get("test") or {}).get("name"),
        "statistic": (a2.get("test") or {}).get("statistic"),
        "p_value": (a2.get("test") or {}).get("p_value"),
        "effect_size": (a2.get("effect_size") or {}).get("value"),
        "ci": {"estimate": ci2.get("estimate"), "lower": ci2.get("lower"), "upper": ci2.get("upper")},
        "note": "敏感性对照：仅剔除被标记异常值的行，不替代主结果；若方向/显著性改变需在解释中说明",
    }


# ============================================================ 各设计分析

def _group_arrays(clean: dict, group_col: str, value_col: str):
    buckets: dict[str, list[float]] = {}
    rows_by_group: dict[str, list[int]] = {}
    for i, r in enumerate(clean["records"], 1):
        g = r.get(group_col)
        v = r.get(value_col)
        if g is None or g == "" or not isinstance(v, (int, float)):
            continue
        key = str(g)
        buckets.setdefault(key, []).append(float(v))
        rows_by_group.setdefault(key, []).append(i)
    levels = sorted(buckets)
    return levels, {k: np.asarray(buckets[k], dtype=float) for k in levels}, rows_by_group


def analyze_two_group(clean: dict, design: dict) -> dict:
    gc, vc = design["group_col"], design["value_col"]
    levels, groups, rows_g = _group_arrays(clean, gc, vc)
    unit = _dictionary_for_col(clean["dictionary"], vc)[0]
    res: dict = {"design": "two_group", "group_col": gc, "value_col": vc, "unit": unit,
                 "groups": {}, "assumptions": {}, "warnings": [], "methods": {}}
    if len(levels) != 2:
        res["status"] = "failed"
        res["warnings"].append(f"分组列 {gc} 的水平数为 {len(levels)}，不是两组，无法做两组比较")
        return res
    a, b = groups[levels[0]], groups[levels[1]]
    for lv in levels:
        res["groups"][lv] = describe_array(groups[lv], unit=unit)
    res["group_levels"] = levels
    res["value_col"] = vc

    # 样本不足 / 零方差
    if a.size < 2 or b.size < 2:
        res["status"] = "partial"
        res["warnings"].append("样本量不足（某组 n<2）：无法进行稳定推断，仅给描述统计")
        res["test"] = {"name": "not_tested", "reason": "某组样本量不足"}
        res["effect_size"] = {"type": "hedges_g", "value": None}
        res["confidence_interval"] = {"estimate": None, "lower": None, "upper": None}
        return res

    diff = float(a.mean() - b.mean())
    if np.ptp(a) == 0 and np.ptp(b) == 0:
        res["status"] = "partial"
        res["warnings"].append("两组方差均为零（常数），差异检验不可定义；仅报告描述统计与原始差值")
        res["test"] = {"name": "not_tested", "reason": "两组均为常数，方差为零"}
        res["effect_size"] = {"type": "hedges_g", "value": None,
                              "note": "组内方差均为0，标准化效应量无定义"}
        res["confidence_interval"] = {"estimate": fnum(diff), "lower": fnum(diff),
                                      "upper": fnum(diff), "level": 0.95,
                                      "method": "常数差（无抽样不确定性）", "unit": unit}
        return res

    norm_a, norm_b = normality_check(a), normality_check(b)
    normal_ok = bool(norm_a["pass"] and norm_b["pass"])
    vcheck = variance_check([a, b], normal_ok)
    res["assumptions"] = {
        "normality": {levels[0]: norm_a, levels[1]: norm_b},
        "variance_homogeneity": vcheck,
        "independence": {"pass": None, "note": "独立性由研究设计保证，数据本身无法检验；"
                                                "默认两组为独立样本，如为配对/重复测量须改用配对设计"},
        "alpha": ALPHA,
    }

    n1, n2 = a.size, b.size
    diff = float(a.mean() - b.mean())
    used_t = True
    if normal_ok and (vcheck.get("equal_var") is True):
        method = "Student 独立样本 t 检验（等方差）"
        tstat, p = stats.ttest_ind(a, b, equal_var=True)
        df = n1 + n2 - 2
        sp2 = ((n1 - 1) * a.var(ddof=1) + (n2 - 1) * b.var(ddof=1)) / df
        se = math.sqrt(sp2 * (1 / n1 + 1 / n2))
        tcrit = stats.t.ppf(0.975, df)
        ci = {"estimate": fnum(diff), "lower": fnum(diff - tcrit * se),
              "upper": fnum(diff + tcrit * se), "level": 0.95, "method": "Student t 均值差 95% CI",
              "unit": unit, "se": fnum(se), "df": fnum(df)}
        test = {"name": "student_t", "label": method, "statistic": fnum(tstat), "df": fnum(df),
                "p_value": fnum(p), "alternative": "two-sided", "estimate": fnum(diff)}
    elif normal_ok and (vcheck.get("equal_var") is False):
        method = "Welch 独立样本 t 检验（方差不齐）"
        tstat, p = stats.ttest_ind(a, b, equal_var=False)
        s1, s2 = a.var(ddof=1), b.var(ddof=1)
        se = math.sqrt(s1 / n1 + s2 / n2)
        df = (s1 / n1 + s2 / n2) ** 2 / ((s1 / n1) ** 2 / (n1 - 1) + (s2 / n2) ** 2 / (n2 - 1))
        tcrit = stats.t.ppf(0.975, df)
        ci = {"estimate": fnum(diff), "lower": fnum(diff - tcrit * se),
              "upper": fnum(diff + tcrit * se), "level": 0.95, "method": "Welch t 均值差 95% CI",
              "unit": unit, "se": fnum(se), "df": fnum(df)}
        test = {"name": "welch_t", "label": method, "statistic": fnum(tstat), "df": fnum(df),
                "p_value": fnum(p), "alternative": "two-sided", "estimate": fnum(diff)}
    else:
        used_t = False
        method = "Mann-Whitney U 检验（非参数，正态性不满足/小样本）"
        u, p = stats.mannwhitneyu(a, b, alternative="two-sided")
        rb = rank_biserial_from_u(float(u), n1, n2)
        med_diff = float(np.median(a) - np.median(b))
        # Hodges-Lehmann 位置差估计：所有成对差的中位数（过大时确定性抽样）
        if n1 * n2 <= 400000:
            diffs = (a[:, None] - b[None, :]).ravel()
            hl = float(np.median(diffs))
        else:
            rng = np.random.default_rng(SEED)
            ia = rng.integers(0, n1, 100000)
            ib = rng.integers(0, n2, 100000)
            hl = float(np.median(a[ia] - b[ib]))
        ci_est = bootstrap_ci([a, b], lambda gs: float(np.median(gs[0]) - np.median(gs[1])),
                              seed=SEED, n_boot=BOOT_DEFAULT)
        ci = {"estimate": fnum(med_diff), "lower": ci_est["lower"], "upper": ci_est["upper"],
              "level": 0.95, "method": "bootstrap 中位数差 95% CI", "unit": unit,
              "hodges_lehmann": fnum(hl), "bootstrap": ci_est}
        test = {"name": "mann_whitney_u", "label": method, "statistic": fnum(u),
                "p_value": fnum(p), "alternative": "two-sided",
                "source": f"{vc} ~ {gc}（{levels[0]} n={n1} vs {levels[1]} n={n2}）"}
        u_ci = bootstrap_ci([a, b], lambda gs: rank_biserial_from_u(
            float(stats.mannwhitneyu(gs[0], gs[1], alternative="two-sided")[0]),
            gs[0].size, gs[1].size), seed=SEED + 1, n_boot=max(500, BOOT_DEFAULT // 2))
        eff = {"type": "rank_biserial_r", "value": fnum(rb), "ci_lower": u_ci["lower"],
               "ci_upper": u_ci["upper"], "level": 0.95,
               "direction": f"{levels[0]} 比 {levels[1]} " + ("更高" if rb > 0 else ("更低" if rb < 0 else "相同")),
               "magnitude": magnitude_label(rb, "d"),
               "ci_method": u_ci["method"]}

    if used_t:
        eff = cohen_d_ci(a, b)
        eff["direction"] = f"{levels[0]} - {levels[1]} " + ("为正" if diff > 0 else ("为负" if diff < 0 else "为零"))
        eff["magnitude"] = magnitude_label(eff.get("value"), "d")

    # 敏感性对照（预先规定，不用于挑显著）
    if used_t:
        u_s, p_s = stats.mannwhitneyu(a, b, alternative="two-sided")
        sens = {"mann_whitney_u": {"U": fnum(u_s), "p_value": fnum(p_s),
                                   "rank_biserial_r": fnum(rank_biserial_from_u(float(u_s), n1, n2))}}
        if test["name"] == "student_t":
            tw, pw = stats.ttest_ind(a, b, equal_var=False)
            sens["welch_t_sensitivity"] = {"statistic": fnum(tw), "p_value": fnum(pw)}
        else:
            ts, ps = stats.ttest_ind(a, b, equal_var=True)
            sens["student_t_sensitivity"] = {"statistic": fnum(ts), "p_value": fnum(ps)}
    else:
        ts, ps = stats.ttest_ind(a, b, equal_var=False)
        sens = {"welch_t_sensitivity": {"statistic": fnum(ts), "p_value": fnum(ps),
                                        "note": "仅作对照：主方法因正态性假定不满足选用非参数检验"}}

    res.update({
        "status": "success",
        "test": test,
        "test_name": test["name"],
        "method_label": method,
        "alternative": {"mann_whitney_u": sens.get("mann_whitney_u")} if used_t else None,
        "sensitivity": sens,
        "effect_size": eff,
        "confidence_interval": ci,
        "multiple_comparison": {"used": False,
                                "note": "仅一次两组比较，无需多重比较校正"},
        "interpretation_inputs": {
            "levels": levels, "diff": fnum(diff), "p": test["p_value"],
            "statistic": test["statistic"], "df": test.get("df"),
            "effect": eff.get("value"), "effect_lower": eff.get("ci_lower"),
            "effect_upper": eff.get("ci_upper"), "ci": ci, "unit": unit,
            "n1": n1, "n2": n2,
            "mean1": fnum(a.mean()), "mean2": fnum(b.mean()),
            "sd1": fnum(a.std(ddof=1)), "sd2": fnum(b.std(ddof=1)),
            "median1": fnum(np.median(a)), "median2": fnum(np.median(b)),
        },
    })
    return res


def _eta_squared(groups: list[np.ndarray]) -> float:
    allv = np.concatenate(groups)
    grand = allv.mean()
    ss_between = sum(g.size * (g.mean() - grand) ** 2 for g in groups)
    ss_total = float(((allv - grand) ** 2).sum())
    return float(ss_between / ss_total) if ss_total > 0 else 0.0


def _welch_anova(groups: list[np.ndarray]) -> dict:
    k = len(groups)
    n = np.array([g.size for g in groups], dtype=float)
    means = np.array([g.mean() for g in groups], dtype=float)
    vars_ = np.array([g.var(ddof=1) for g in groups], dtype=float)
    if np.any(vars_ <= 0):
        return {"error": "存在方差为零的组，Welch ANOVA 不适用"}
    w = n / vars_
    W = w.sum()
    xbar_w = (w * means).sum() / W
    A = (w * (means - xbar_w) ** 2).sum() / (k - 1)
    tmp = ((1 - w / W) ** 2 / (n - 1)).sum()
    B = 1 + 2 * (k - 2) / (k * k - 1) * tmp
    F = A / B
    df1 = k - 1
    df2 = (k * k - 1) / (3 * tmp) if tmp > 0 else np.nan
    p = float(stats.f.sf(F, df1, df2))
    return {"statistic": fnum(F), "df1": int(df1), "df2": fnum(df2), "p_value": fnum(p)}


def analyze_multi_group(clean: dict, design: dict) -> dict:
    gc, vc = design["group_col"], design["value_col"]
    levels, groups, rows_g = _group_arrays(clean, gc, vc)
    unit = _dictionary_for_col(clean["dictionary"], vc)[0]
    res: dict = {"design": "multi_group", "group_col": gc, "value_col": vc, "unit": unit,
                 "groups": {}, "assumptions": {}, "warnings": [], "group_levels": levels}
    valid_levels = [lv for lv in levels if groups[lv].size >= 2]
    for lv in levels:
        res["groups"][lv] = describe_array(groups[lv], unit=unit)
    if len(valid_levels) < 2:
        res["status"] = "partial"
        res["warnings"].append("有效组不足 2 个（某组 n<2），仅给描述统计")
        res["test"] = {"name": "not_tested", "reason": "有效组不足"}
        res["effect_size"] = {"type": "eta_squared", "value": None}
        res["confidence_interval"] = {"estimate": None, "lower": None, "upper": None}
        return res
    if len(valid_levels) < len(levels):
        res["warnings"].append(f"组 {[lv for lv in levels if lv not in valid_levels]} 因 n<2 未纳入检验")

    arrs = [groups[lv] for lv in valid_levels]
    k = len(arrs)
    n_total = int(sum(a.size for a in arrs))
    norm = {lv: normality_check(groups[lv]) for lv in valid_levels}
    normal_all = all(norm[lv]["pass"] for lv in valid_levels)
    vcheck = variance_check(arrs, normal_all)
    res["assumptions"] = {
        "normality": norm,
        "variance_homogeneity": vcheck,
        "independence": {"pass": None, "note": "独立性由抽样/实验设计保证，数据本身无法检验；"
                                                "若为重复测量/配对设计须改用配对或混合模型"},
        "alpha": ALPHA,
    }
    # 零方差守卫
    if all(np.ptp(a) == 0 for a in arrs):
        res["status"] = "failed"
        res["warnings"].append("所有组方差为零（常数），组间比较不可定义")
        res["test"] = {"name": "not_tested", "reason": "方差为零"}
        res["effect_size"] = {"type": "eta_squared", "value": None}
        res["confidence_interval"] = {"estimate": None, "lower": None, "upper": None}
        return res

    allv = np.concatenate(arrs)
    grand = allv.mean()
    ss_total = float(((allv - grand) ** 2).sum())
    ss_between = float(sum(a.size * (a.mean() - grand) ** 2 for a in arrs))
    ss_within = ss_total - ss_between
    df_b, df_w = k - 1, n_total - k
    ms_b, ms_w = ss_between / df_b, ss_within / df_w if df_w > 0 else np.nan

    if normal_all and vcheck.get("equal_var") is True:
        F, p = stats.f_oneway(*arrs)
        method = "单因素方差分析（One-way ANOVA，等方差）"
        test = {"name": "oneway_anova", "label": method, "statistic": fnum(F),
                "df1": df_b, "df2": df_w, "p_value": fnum(p), "alternative": "omnibus"}
        eta2 = _eta_squared(arrs)
        omega2 = (ss_between - df_b * ms_w) / (ss_total + ms_w) if (ss_total + ms_w) > 0 else None
        eff_ci = bootstrap_ci(arrs, _eta_squared, seed=SEED, n_boot=BOOT_DEFAULT)
        eff = {"type": "eta_squared", "value": fnum(eta2), "omega_squared": fnum(omega2),
               "ci_lower": eff_ci["lower"], "ci_upper": eff_ci["upper"], "level": 0.95,
               "ci_method": eff_ci["method"], "magnitude": magnitude_label(eta2, "r"),
               "benchmark": "小=0.01 中=0.06 大=0.14（方差解释比例，仅作参照）",
               "direction": "方差解释比例（无方向，η²≥0）"}
        ci = {"estimate": fnum(eta2), "lower": eff_ci["lower"], "upper": eff_ci["upper"],
              "level": 0.95, "method": "bootstrap 方差解释比例 η² 95% CI",
              "estimand": "eta_squared", "bootstrap": eff_ci}
        sens = {"kruskal_wallis": {"note": "非参数敏感性对照（主方法前提满足时不用于取代主方法）"}}
        H_s, p_s = stats.kruskal(*arrs)
        sens["kruskal_wallis"] = {"statistic": fnum(H_s), "p_value": fnum(p_s)}
    elif normal_all and vcheck.get("equal_var") is False:
        wa = _welch_anova(arrs)
        if "error" in wa:
            H, p = stats.kruskal(*arrs)
            return _kw_result(res, arrs, valid_levels, H, p, n_total, k, unit)
        method = "Welch 方差分析（方差不齐）"
        test = {"name": "welch_anova", "label": method, "statistic": wa["statistic"],
                "df1": wa["df1"], "df2": wa["df2"], "p_value": wa["p_value"],
                "alternative": "omnibus"}
        p = wa["p_value"]
        eta2 = _eta_squared(arrs)
        omega2 = (ss_between - df_b * ms_w) / (ss_total + ms_w) if (ss_total + ms_w) > 0 else None
        eff_ci = bootstrap_ci(arrs, _eta_squared, seed=SEED, n_boot=BOOT_DEFAULT)
        eff = {"type": "eta_squared", "value": fnum(eta2), "omega_squared": fnum(omega2),
               "ci_lower": eff_ci["lower"], "ci_upper": eff_ci["upper"], "level": 0.95,
               "ci_method": eff_ci["method"], "magnitude": magnitude_label(eta2, "r"),
               "benchmark": "小=0.01 中=0.06 大=0.14（方差解释比例，仅作参照）",
               "direction": "方差解释比例（无方向，η²≥0）"}
        ci = {"estimate": fnum(eta2), "lower": eff_ci["lower"], "upper": eff_ci["upper"],
              "level": 0.95, "method": "bootstrap 方差解释比例 η² 95% CI",
              "estimand": "eta_squared", "bootstrap": eff_ci}
        F_c, p_c = stats.f_oneway(*arrs)
        H_s, p_s = stats.kruskal(*arrs)
        sens = {"classic_anova_sensitivity": {"statistic": fnum(F_c), "p_value": fnum(p_c)},
                "kruskal_wallis": {"statistic": fnum(H_s), "p_value": fnum(p_s)}}
    else:
        H, p = stats.kruskal(*arrs)
        return _kw_result(res, arrs, valid_levels, H, p, n_total, k, unit)

    # 事后两两比较（仅当总体检验显著才做，避免数据挖掘）；Holm 校正
    posthoc = {"performed": False, "correction": "Holm", "alpha": ALPHA, "pairs": []}
    pairwise_raw = []
    use_welch = True
    for i in range(k):
        for j in range(i + 1, k):
            a, b = arrs[i], arrs[j]
            tt, pp = stats.ttest_ind(a, b, equal_var=not use_welch or False)
            # 统一采用 Welch 两两比较（方差不齐时更稳健）
            tt, pp = stats.ttest_ind(a, b, equal_var=False)
            s1, s2 = a.var(ddof=1), b.var(ddof=1)
            se = math.sqrt(s1 / a.size + s2 / b.size)
            dfp = (s1 / a.size + s2 / b.size) ** 2 / (
                (s1 / a.size) ** 2 / (a.size - 1) + (s2 / b.size) ** 2 / (b.size - 1)) \
                if (s1 > 0 or s2 > 0) else np.nan
            diffp = float(a.mean() - b.mean())
            tcrit = stats.t.ppf(0.975, dfp) if np.isfinite(dfp) else Z_CRIT
            pair = {"group_a": valid_levels[i], "group_b": valid_levels[j],
                    "mean_a": fnum(a.mean()), "mean_b": fnum(b.mean()),
                    "mean_diff": fnum(diffp), "diff_ci_lower": fnum(diffp - tcrit * se),
                    "diff_ci_upper": fnum(diffp + tcrit * se),
                    "statistic": fnum(tt), "df": fnum(dfp), "p_raw": fnum(pp)}
            effp = cohen_d_ci(a, b)
            pair["effect_size"] = {"type": "hedges_g", "value": effp.get("value"),
                                   "ci_lower": effp.get("ci_lower"),
                                   "ci_upper": effp.get("ci_upper"),
                                   "direction": (f"{valid_levels[i]} 高于 {valid_levels[j]}"
                                                 if diffp > 0 else
                                                 (f"{valid_levels[i]} 低于 {valid_levels[j]}"
                                                  if diffp < 0 else "无方向"))}
            pairwise_raw.append((pair, pp))

    if p is not None and p < ALPHA:
        adj = holm_adjust([pp for _, pp in pairwise_raw])
        for (pair, _), pa in zip(pairwise_raw, adj):
            pair["p_adj_holm"] = fnum(pa)
            pair["significant_holm"] = bool(pa is not None and pa < ALPHA)
            posthoc["pairs"].append(pair)
        posthoc["performed"] = True
    else:
        posthoc["note"] = "总体检验未达显著（p≥0.05），按预先规定不进行两两事后比较，避免多重比较膨胀"

    res.update({
        "status": "success",
        "test": test,
        "test_name": test["name"],
        "method_label": method,
        "sensitivity": sens,
        "effect_size": eff,
        "confidence_interval": ci,
        "posthoc": posthoc,
        "multiple_comparison": {"used": posthoc["performed"], "correction": "Holm",
                                "family_size": len(pairwise_raw),
                                "note": "仅总体显著时做全部两两比较并用 Holm 校正原始 p 值"},
        "interpretation_inputs": {
            "levels": valid_levels, "p": test["p_value"], "statistic": test["statistic"],
            "df1": test.get("df1"), "df2": test.get("df2"),
            "effect": eff.get("value"), "effect_lower": eff.get("ci_lower"),
            "effect_upper": eff.get("ci_upper"), "ci": ci, "unit": unit,
            "group_means": {lv: fnum(groups[lv].mean()) for lv in valid_levels},
            "group_sds": {lv: fnum(groups[lv].std(ddof=1)) if groups[lv].size > 1 else None
                          for lv in valid_levels},
            "group_ns": {lv: int(groups[lv].size) for lv in valid_levels},
            "significance": "omnibus",
        },
    })
    return res


def _kw_result(res, arrs, levels, H, p, n_total, k, unit) -> dict:
    eps2 = max(0.0, min(1.0, (float(H) - k + 1) / (n_total - k))) if n_total > k else 0.0
    eps_ci = bootstrap_ci(arrs, lambda gs: max(0.0, min(1.0, (
        float(stats.kruskal(*gs)[0]) - len(gs) + 1) / (sum(g.size for g in gs) - len(gs)))),
        seed=SEED, n_boot=max(500, BOOT_DEFAULT // 2))
    eff = {"type": "epsilon_squared", "value": fnum(eps2), "ci_lower": eps_ci["lower"],
           "ci_upper": eps_ci["upper"], "level": 0.95, "ci_method": eps_ci["method"],
           "magnitude": magnitude_label(eps2, "r"),
           "benchmark": "小=0.01 中=0.06 大=0.14（秩方差解释比例，仅作参照）",
           "direction": "总体秩差异比例（无方向，ε²≥0）；η²_H=(H-k+1)/(n-k) 口径"}
    ci = {"estimate": fnum(eps2), "lower": eps_ci["lower"], "upper": eps_ci["upper"],
          "level": 0.95, "method": "bootstrap ε² 95% CI", "estimand": "epsilon_squared",
          "bootstrap": eps_ci}
    # 事后：Mann-Whitney + Holm
    posthoc = {"performed": False, "correction": "Holm", "alpha": ALPHA, "pairs": []}
    raw = []
    for i in range(k):
        for j in range(i + 1, k):
            a, b = arrs[i], arrs[j]
            u, pp = stats.mannwhitneyu(a, b, alternative="two-sided")
            rb = rank_biserial_from_u(float(u), a.size, b.size)
            raw.append(({"group_a": levels[i], "group_b": levels[j],
                         "median_a": fnum(np.median(a)), "median_b": fnum(np.median(b)),
                         "U": fnum(u), "p_raw": fnum(pp),
                         "effect_size": {"type": "rank_biserial_r", "value": fnum(rb),
                                         "direction": (f"{levels[i]} 高于 {levels[j]}" if rb > 0 else
                                                       (f"{levels[i]} 低于 {levels[j]}" if rb < 0 else "无方向"))},
                         "n_a": int(a.size), "n_b": int(b.size)}, pp))
    if p is not None and p < ALPHA:
        adj = holm_adjust([pp for _, pp in raw])
        for (pair, _), pa in zip(raw, adj):
            pair["p_adj_holm"] = fnum(pa)
            pair["significant_holm"] = bool(pa is not None and pa < ALPHA)
            posthoc["pairs"].append(pair)
        posthoc["performed"] = True
    else:
        posthoc["note"] = "总体检验未达显著（p≥0.05），按预先规定不进行两两事后比较"
    # 敏感性：经典 ANOVA（若可用）
    sens = {}
    try:
        F_c, p_c = stats.f_oneway(*arrs)
        sens["classic_anova_sensitivity"] = {"statistic": fnum(F_c), "p_value": fnum(p_c),
                                             "note": "仅作对照：主方法因正态性假定不满足选用 Kruskal-Wallis"}
    except Exception:
        sens["classic_anova_sensitivity"] = {"note": "非正态/方差不齐，参数方差分析仅作有限对照"}
    res.update({
        "status": "success",
        "test": {"name": "kruskal_wallis", "label": "Kruskal-Wallis 秩和检验（非参数）",
                 "statistic": fnum(H), "df": k - 1, "p_value": fnum(p), "alternative": "omnibus"},
        "test_name": "kruskal_wallis",
        "method_label": "Kruskal-Wallis 秩和检验（非参数）",
        "sensitivity": sens,
        "effect_size": eff,
        "confidence_interval": ci,
        "posthoc": posthoc,
        "multiple_comparison": {"used": posthoc["performed"], "correction": "Holm",
                                "family_size": len(raw),
                                "note": "总体显著后做全部两两 Mann-Whitney，并用 Holm 校正原始 p 值"},
        "interpretation_inputs": {
            "levels": levels, "p": fnum(p), "statistic": fnum(H), "df": k - 1,
            "effect": fnum(eps2), "effect_lower": eps_ci["lower"], "effect_upper": eps_ci["upper"],
            "ci": ci, "unit": unit,
            "group_medians": {lv: fnum(np.median(g)) for lv, g in zip(levels, arrs)},
            "group_means": {lv: fnum(g.mean()) for lv, g in zip(levels, arrs)},
            "group_ns": {lv: int(g.size) for lv, g in zip(levels, arrs)},
            "significance": "omnibus",
        },
    })
    return res


def analyze_paired(clean: dict, design: dict) -> dict:
    xcol, ycol = design.get("x"), design.get("y")
    unit = _dictionary_for_col(clean["dictionary"], ycol)[0]
    pairs = []
    for r in clean["records"]:
        xv, yv = r.get(xcol), r.get(ycol)
        if isinstance(xv, (int, float)) and isinstance(yv, (int, float)):
            pairs.append((float(xv), float(yv)))
    res = {"design": "paired", "x": xcol, "y": ycol, "unit": unit, "assumptions": {},
           "warnings": []}
    if len(pairs) < 2:
        res["status"] = "partial"
        res["warnings"].append(f"配对完整对数不足（n={len(pairs)}），仅给描述统计")
        res["test"] = {"name": "not_tested", "reason": "配对样本不足"}
        res["effect_size"] = {"type": "cohens_dz", "value": None}
        res["confidence_interval"] = {"estimate": None, "lower": None, "upper": None}
        return res
    x = np.array([p[0] for p in pairs], dtype=float)
    y = np.array([p[1] for p in pairs], dtype=float)
    d = x - y
    n = d.size
    nd = normality_check(d)
    res["assumptions"] = {
        "normality_of_differences": nd,
        "independence_of_pairs": {"pass": None, "note": "配对间独立由设计保证，数据本身无法检验"},
        "alpha": ALPHA,
    }
    res["descriptives"] = {"x": describe_array(x, unit), "y": describe_array(y, unit),
                           "difference_x_minus_y": describe_array(d, unit)}
    diff_mean = float(d.mean())
    dsd = float(d.std(ddof=1)) if n > 1 else 0.0
    if np.ptp(d) == 0:
        res["status"] = "failed"
        res["warnings"].append("所有配对差值相同（方差为零），配对检验不可定义")
        res["test"] = {"name": "not_tested", "reason": "差值方差为零"}
        res["effect_size"] = {"type": "cohens_dz", "value": None}
        res["confidence_interval"] = {"estimate": fnum(diff_mean), "lower": fnum(diff_mean),
                                      "upper": fnum(diff_mean), "level": 0.95}
        return res
    if nd["pass"]:
        tstat, p = stats.ttest_rel(x, y)
        df = n - 1
        se = dsd / math.sqrt(n)
        tcrit = stats.t.ppf(0.975, df)
        ci = {"estimate": fnum(diff_mean), "lower": fnum(diff_mean - tcrit * se),
              "upper": fnum(diff_mean + tcrit * se), "level": 0.95,
              "method": "配对 t 差值均值 95% CI", "unit": unit, "df": df, "se": fnum(se)}
        dz = diff_mean / dsd
        se_dz = math.sqrt(1 / n + dz * dz / (2 * n))
        eff = {"type": "cohens_dz", "value": fnum(dz),
               "ci_lower": fnum(dz - Z_CRIT * se_dz), "ci_upper": fnum(dz + Z_CRIT * se_dz),
               "level": 0.95, "ci_method": "近似 SE (1/n + dz²/2n)^0.5",
               "cd_direction": "x - y", "magnitude": magnitude_label(dz, "d"),
               "benchmark": "小=0.2 中=0.5 大=0.8（仅作参照）"}
        w_stat, w_p = stats.wilcoxon(x, y, zero_method="wilcox")
        sens = {"wilcoxon_sensitivity": {"statistic": fnum(w_stat), "p_value": fnum(w_p)}}
        test = {"name": "paired_t", "label": "配对样本 t 检验", "statistic": fnum(tstat),
                "df": df, "p_value": fnum(p), "alternative": "two-sided"}
        method = test["label"]
    else:
        # Wilcoxon 符号秩（剔除零差值）
        nz = d[d != 0]
        if nz.size == 0:
            res["status"] = "failed"
            res["warnings"].append("所有配对差值均为 0，Wilcoxon 不可用")
            res["test"] = {"name": "not_tested", "reason": "差值全为0"}
            res["effect_size"] = {"type": "rank_biserial_r", "value": None}
            res["confidence_interval"] = {"estimate": 0.0, "lower": 0.0, "upper": 0.0, "level": 0.95}
            return res
        w_stat, p = stats.wilcoxon(x, y, zero_method="wilcox")
        n_eff = int(nz.size)
        # 秩双列相关：正秩和 - 负秩和 / 总秩和
        def _rb_signed(vals):
            vv = np.asarray(vals, dtype=float)
            nz2 = vv[vv != 0]
            if nz2.size == 0:
                return 0.0
            rk = stats.rankdata(np.abs(nz2))
            rp, rm = float(rk[nz2 > 0].sum()), float(rk[nz2 < 0].sum())
            return (rp - rm) / (rp + rm) if (rp + rm) > 0 else 0.0

        rb = _rb_signed(d)
        rb_ci = bootstrap_ci(d, _rb_signed, seed=SEED + 3, n_boot=min(1000, BOOT_DEFAULT))
        ci_est = bootstrap_ci(d, lambda a: float(np.median(a)), seed=SEED, n_boot=BOOT_DEFAULT)
        ci = {"estimate": fnum(np.median(d)), "lower": ci_est["lower"], "upper": ci_est["upper"],
              "level": 0.95, "method": "bootstrap 差值中位数 95% CI", "unit": unit,
              "bootstrap": ci_est}
        eff = {"type": "rank_biserial_r", "value": fnum(rb),
               "ci_lower": rb_ci["lower"], "ci_upper": rb_ci["upper"], "level": 0.95,
               "ci_method": rb_ci["method"],
               "direction": f"x - y " + ("偏正" if rb > 0 else ("偏负" if rb < 0 else "对称")),
               "magnitude": magnitude_label(rb, "d"),
               "note": f"零差值 {n - n_eff} 对已按 Wilcoxon 默认剔除，有效 n={n_eff}"}
        ts, ps = stats.ttest_rel(x, y)
        sens = {"paired_t_sensitivity": {"statistic": fnum(ts), "p_value": fnum(ps),
                                         "note": "仅作对照：差值正态性不满足，主方法用 Wilcoxon"}}
        test = {"name": "wilcoxon_signed_rank", "label": "Wilcoxon 符号秩检验（非参数）",
                "statistic": fnum(w_stat), "p_value": fnum(p), "alternative": "two-sided",
                "n_effective": n_eff}
        method = test["label"]

    res.update({
        "status": "success", "test": test, "test_name": test["name"], "method_label": method,
        "sensitivity": sens, "effect_size": eff, "confidence_interval": ci,
        "multiple_comparison": {"used": False, "note": "仅一次配对比较，无需多重比较校正"},
        "interpretation_inputs": {
            "n_pairs": n, "p": test["p_value"], "statistic": test["statistic"],
            "df": test.get("df"), "diff_mean": fnum(diff_mean), "effect": eff.get("value"),
            "effect_lower": eff.get("ci_lower"), "effect_upper": eff.get("ci_upper"),
            "ci": ci, "unit": unit, "x": xcol, "y": ycol,
            "mean_x": fnum(x.mean()), "mean_y": fnum(y.mean()),
            "sd_x": fnum(x.std(ddof=1)), "sd_y": fnum(y.std(ddof=1)),
        },
    })
    return res


def analyze_correlation(clean: dict, design: dict) -> dict:
    xcol, ycol = design.get("x"), design.get("y")
    unit_x = _dictionary_for_col(clean["dictionary"], xcol)[0]
    unit_y = _dictionary_for_col(clean["dictionary"], ycol)[0]
    pairs = []
    excluded = 0
    for r in clean["records"]:
        xv, yv = r.get(xcol), r.get(ycol)
        if isinstance(xv, (int, float)) and isinstance(yv, (int, float)):
            pairs.append((float(xv), float(yv)))
        else:
            excluded += 1
    res = {"design": "correlation", "x": xcol, "y": ycol, "units": {xcol: unit_x, ycol: unit_y},
           "assumptions": {}, "warnings": [], "n_complete_pairs": len(pairs),
           "n_excluded_incomplete": excluded}
    if len(pairs) < 3:
        res["status"] = "partial"
        res["warnings"].append(f"完整观测对不足（n={len(pairs)}<3），无法估计相关系数")
        res["test"] = {"name": "not_tested", "reason": "样本量不足"}
        res["effect_size"] = {"type": "spearman_rho", "value": None}
        res["confidence_interval"] = {"estimate": None, "lower": None, "upper": None}
        return res
    x = np.array([p[0] for p in pairs], dtype=float)
    y = np.array([p[1] for p in pairs], dtype=float)
    n = x.size
    if np.ptp(x) == 0 or np.ptp(y) == 0:
        res["status"] = "failed"
        res["warnings"].append("变量方差为零（常数），相关系数不可定义")
        res["test"] = {"name": "not_tested", "reason": "方差为零"}
        res["effect_size"] = {"type": "spearman_rho", "value": None}
        res["confidence_interval"] = {"estimate": None, "lower": None, "upper": None}
        return res

    nx, ny = normality_check(x), normality_check(y)
    # 稳健异常点标记（只标记，不删除；并在敏感性中报告去异常后的对照）
    def robust_outliers(v):
        med = np.median(v)
        mad = np.median(np.abs(v - med))
        scale = 1.4826 * mad if mad > 0 else (v.std(ddof=1) or 1.0)
        z = np.abs(v - med) / scale
        return z > 3.5
    out_mask = robust_outliers(x) | robust_outliers(y)
    n_out = int(out_mask.sum())
    normal_ok = bool(nx["pass"] and ny["pass"]) and n >= 10
    res["assumptions"] = {
        "normality_x": nx, "normality_y": ny,
        "linearity": {"note": "以 Spearman 秩相关与 Pearson 的差异作线性/单调性对照；"
                              "两者差异大提示非线性或受异常点影响"},
        "outliers": {"n_flagged_robust_z_gt_3.5": n_out,
                     "note": "稳健 z 只用于标记与敏感性对照，不删除观测"},
        "independence": {"pass": None, "note": "观测独立性由研究设计保证，数据本身无法检验"},
        "alpha": ALPHA,
    }
    r_p, p_p = stats.pearsonr(x, y)
    rho_s, p_s = stats.spearmanr(x, y)
    tau, p_tau = stats.kendalltau(x, y)

    # Pearson Fisher z CI
    if n > 3 and abs(r_p) < 1:
        zr = float(np.arctanh(r_p))
        se_z = 1 / math.sqrt(n - 3)
        lo_p, hi_p = float(np.tanh(zr - Z_CRIT * se_z)), float(np.tanh(zr + Z_CRIT * se_z))
        lo_p, hi_p = min(lo_p, r_p), max(hi_p, r_p)
    else:
        lo_p, hi_p = max(-1.0, r_p - Z_CRIT / math.sqrt(max(1, n - 3))), \
            min(1.0, r_p + Z_CRIT / math.sqrt(max(1, n - 3)))
    pearson = {"r": fnum(r_p), "p_value": fnum(p_p), "n": int(n),
               "ci_lower": fnum(lo_p), "ci_upper": fnum(hi_p), "level": 0.95,
               "ci_method": "Fisher z 变换 95% CI"}
    # Spearman bootstrap CI
    sp_boot = bootstrap_ci(np.column_stack([x, y]),
                           lambda arr: float(stats.spearmanr(arr[:, 0], arr[:, 1])[0]),
                           seed=SEED, n_boot=BOOT_DEFAULT)
    # 说明：二维数组按"成对整行"重采样，保持 x-y 配对结构
    spearman = {"rho": fnum(rho_s), "p_value": fnum(p_s), "n": int(n),
                "ci_lower": sp_boot["lower"], "ci_upper": sp_boot["upper"], "level": 0.95,
                "ci_method": sp_boot["method"]}

    if normal_ok:
        primary_name = "pearson"
        method = "Pearson 积矩相关（两变量正态性满足）"
        eff = {"type": "pearson_r", "value": fnum(r_p), "r_squared": fnum(r_p ** 2),
               "ci_lower": fnum(lo_p), "ci_upper": fnum(hi_p), "level": 0.95,
               "ci_method": "Fisher z 变换", "magnitude": magnitude_label(r_p, "r"),
               "direction": "正相关" if r_p > 0 else ("负相关" if r_p < 0 else "无线性方向"),
               "benchmark": "小=0.1 中=0.3 大=0.5（仅作参照，需结合领域意义）"}
        ci = {"estimate": fnum(r_p), "lower": fnum(lo_p), "upper": fnum(hi_p), "level": 0.95,
              "method": "Fisher z 变换 Pearson r 95% CI", "estimand": "pearson_r",
              "r_squared": fnum(r_p ** 2)}
        test = {"name": "pearson_r", "label": method, "statistic": fnum(r_p),
                "p_value": fnum(p_p), "df": n - 2, "alternative": "two-sided (r≠0)"}
        sens = {"spearman": spearman, "kendall_tau": {"tau": fnum(tau), "p_value": fnum(p_tau)}}
        tname = "pearson_r"
    else:
        primary_name = "spearman"
        method = ("Spearman 秩相关（正态性前提不满足" +
                  ("，n≥10" if n >= 10 else "，小样本") + "）")
        eff = {"type": "spearman_rho", "value": fnum(rho_s), "r_squared": fnum(rho_s ** 2),
               "ci_lower": sp_boot["lower"], "ci_upper": sp_boot["upper"], "level": 0.95,
               "ci_method": sp_boot["method"], "magnitude": magnitude_label(rho_s, "r"),
               "direction": "正单调相关" if rho_s > 0 else ("负单调相关" if rho_s < 0 else "无单调方向"),
               "benchmark": "小=0.1 中=0.3 大=0.5（仅作参照，需结合领域意义）"}
        ci = {"estimate": fnum(rho_s), "lower": sp_boot["lower"], "upper": sp_boot["upper"],
              "level": 0.95, "method": "bootstrap Spearman ρ 95% CI",
              "estimand": "spearman_rho", "r_squared": fnum(rho_s ** 2), "bootstrap": sp_boot}
        test = {"name": "spearman_rho", "label": method, "statistic": fnum(rho_s),
                "p_value": fnum(p_s), "alternative": "two-sided (ρ≠0)"}
        sens = {"pearson": pearson, "kendall_tau": {"tau": fnum(tau), "p_value": fnum(p_tau)}}

    # 异常点敏感性：剔除被标记点后的主方法重算（仅报告，不替换主结果）
    if n_out > 0 and n - n_out >= 3:
        keep = ~out_mask
        if primary_name == "pearson":
            rr, pp = stats.pearsonr(x[keep], y[keep])
            sens["without_flagged_outliers"] = {"n": int(keep.sum()), "pearson_r": fnum(rr),
                                                "p_value": fnum(pp)}
        else:
            rr, pp = stats.spearmanr(x[keep], y[keep])
            sens["without_flagged_outliers"] = {"n": int(keep.sum()), "spearman_rho": fnum(rr),
                                                "p_value": fnum(pp)}

    res.update({
        "status": "success", "test": test, "test_name": tname if False else test["name"],
        "method_label": method, "primary_method": primary_name,
        "pearson": pearson, "spearman": spearman, "kendall_tau": {"tau": fnum(tau), "p_value": fnum(p_tau)},
        "sensitivity": sens, "effect_size": eff, "confidence_interval": ci,
        "multiple_comparison": {"used": False, "note": "单一预先设定的关联假设，无需多重比较校正"},
        "interpretation_inputs": {
            "x": xcol, "y": ycol, "n": int(n), "p": test["p_value"], "statistic": test["statistic"],
            "method": primary_name, "effect": eff["value"], "effect_lower": eff["ci_lower"],
            "effect_upper": eff["ci_upper"], "ci": ci, "r_squared": eff.get("r_squared"),
            "units": {xcol: unit_x, ycol: unit_y}, "n_outliers": n_out,
            "excluded": excluded, "normal_x_p": nx.get("p_value"), "normal_y_p": ny.get("p_value"),
        },
    })
    return res


def analyze_categorical_assoc(clean: dict, design: dict) -> dict:
    xcol, ycol = design.get("x"), design.get("y")
    table: dict[tuple[str, str], int] = {}
    xs, ys = set(), set()
    n = 0
    for r in clean["records"]:
        xv, yv = r.get(xcol), r.get(ycol)
        if xv is None or yv is None or xv == "" or yv == "":
            continue
        table[(str(xv), str(yv))] = table.get((str(xv), str(yv)), 0) + 1
        xs.add(str(xv))
        ys.add(str(yv))
        n += 1
    res = {"design": "categorical_association", "x": xcol, "y": ycol, "assumptions": {},
           "warnings": []}
    if n < 5 or len(xs) < 2 or len(ys) < 2:
        res["status"] = "partial"
        res["warnings"].append("列联表有效样本或水平不足，无法做关联检验")
        res["test"] = {"name": "not_tested", "reason": "列联表不足"}
        res["effect_size"] = {"type": "cramers_v", "value": None}
        res["confidence_interval"] = {"estimate": None, "lower": None, "upper": None}
        return res
    xl, yl = sorted(xs), sorted(ys)
    obs = np.array([[table.get((a, b), 0) for b in yl] for a in xl], dtype=float)
    chi2, p, dof, expected = stats.chi2_contingency(obs, correction=False)
    min_exp = float(expected.min())
    use_fisher = bool(obs.shape == (2, 2) and min_exp < 5)
    if use_fisher:
        odds, p_f = stats.fisher_exact(obs.astype(int))
        test = {"name": "fisher_exact", "statistic": fnum(odds), "p_value": fnum(p_f),
                "note": f"2x2 表最小期望频数 {min_exp:.2f}<5，改用精确检验"}
        p_use = float(p_f)
    else:
        test = {"name": "chi_square", "statistic": fnum(chi2), "df": int(dof), "p_value": fnum(p),
                "min_expected": fnum(min_exp),
                "note": "Pearson 卡方（无连续性校正）" +
                        ("；最小期望频数<5，结果需谨慎" if min_exp < 5 else "")}
        p_use = float(p)
    v = math.sqrt(chi2 / (n * min(obs.shape[0] - 1, obs.shape[1] - 1))) if chi2 >= 0 else 0.0
    pairs_arr = []
    for i, r in enumerate(clean["records"]):
        if r.get(xcol) not in (None, "") and r.get(ycol) not in (None, ""):
            pairs_arr.append((str(r[xcol]), str(r[ycol])))

    def cramer_v_idx(idx):
        sub = [pairs_arr[k] for k in idx]
        a = sorted({u for u, _ in sub})
        b = sorted({v2 for _, v2 in sub})
        if len(a) < 2 or len(b) < 2:
            return 0.0
        mat = np.zeros((len(a), len(b)))
        ai = {u: i for i, u in enumerate(a)}
        bi = {u: i for i, u in enumerate(b)}
        for u, w in sub:
            mat[ai[u], bi[w]] += 1
        c2 = stats.chi2_contingency(mat, correction=False)[0]
        return math.sqrt(c2 / (len(sub) * min(len(a) - 1, len(b) - 1)))

    rng = np.random.default_rng(SEED)
    boot_v = []
    for _ in range(min(BOOT_DEFAULT, 1000)):
        idx = rng.integers(0, len(pairs_arr), len(pairs_arr))
        try:
            boot_v.append(cramer_v_idx(idx))
        except Exception:
            pass
    if boot_v:
        lo, hi = float(np.percentile(boot_v, 2.5)), float(np.percentile(boot_v, 97.5))
        lo, hi = min(lo, v), max(hi, v)
    else:
        lo = hi = v
    eff = {"type": "cramers_v", "value": fnum(v), "ci_lower": fnum(lo), "ci_upper": fnum(hi),
           "level": 0.95, "ci_method": f"bootstrap(B={min(BOOT_DEFAULT,1000)}, seed={SEED})",
           "magnitude": magnitude_label(v, "v"),
           "benchmark": "小=0.1 中=0.3 大=0.5（df_min=1 时；仅作参照）",
           "direction": "关联强度无方向（V≥0）"}
    ci = {"estimate": fnum(v), "lower": fnum(lo), "upper": fnum(hi), "level": 0.95,
          "method": "bootstrap Cramér's V 95% CI", "estimand": "cramers_v"}
    res.update({
        "status": "success", "table": {"rows": xl, "cols": yl, "counts": obs.astype(int).tolist()},
        "assumptions": {"expected_count": {"min_expected": fnum(min_exp),
                                           "rule": "2x2 且最小期望<5 → Fisher 精确检验",
                                           "pass": not use_fisher},
                        "independence": {"pass": None, "note": "观测独立性由设计保证"}},
        "test": test, "test_name": test["name"],
        "method_label": ("Fisher 精确检验" if use_fisher else "Pearson 卡方检验") + " + Cramér's V",
        "effect_size": eff, "confidence_interval": ci,
        "multiple_comparison": {"used": False, "note": "单一列联表关联检验"},
        "interpretation_inputs": {"x": xcol, "y": ycol, "n": n, "p": fnum(p_use), "effect": fnum(v),
                                  "effect_lower": fnum(lo), "effect_upper": fnum(hi),
                                  "ci": ci, "rows": xl, "cols": yl},
    })
    return res


# ============================================================ 回归 / 单样本 / 补充分析

def _ols_design(x: np.ndarray, y: np.ndarray, n: int, k: int) -> dict:
    X = np.column_stack([np.ones(n), x])
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    fitted = X @ beta
    resid = y - fitted
    sse = float((resid ** 2).sum())
    sst = float(((y - y.mean()) ** 2).sum())
    ssr = sst - sse
    r2 = 1 - sse / sst if sst > 0 else 0.0
    adj = 1 - (1 - r2) * (n - 1) / (n - k - 1) if n - k - 1 > 0 else None
    sigma2 = sse / (n - k - 1) if n - k - 1 > 0 else float("nan")
    try:
        cov = sigma2 * np.linalg.inv(X.T @ X)
        se = np.sqrt(np.diag(cov))
    except np.linalg.LinAlgError:
        se = np.full(k + 1, np.nan)
    f_stat = (ssr / k) / (sse / (n - k - 1)) if (k > 0 and n - k - 1 > 0 and sse > 0) else float("nan")
    p_f = float(stats.f.sf(f_stat, k, n - k - 1)) if np.isfinite(f_stat) else float("nan")
    return {"X": X, "beta": beta, "se": se, "fitted": fitted, "resid": resid,
            "sse": sse, "sst": sst, "ssr": ssr, "r2": r2, "adj_r2": adj,
            "sigma2": sigma2, "F": f_stat, "p_F": p_f, "df1": k, "df2": n - k - 1}


def analyze_regression(clean: dict, design: dict) -> dict:
    ycol = design.get("y")
    preds = design.get("predictors")
    if isinstance(preds, str):
        preds = [preds]
    preds = list(preds or ([design.get("x")] if isinstance(design.get("x"), str) else (design.get("x") or [])))
    preds = [c for c in preds if c and c != ycol and c in clean["header"]]
    res: dict = {"design": "regression", "y": ycol, "predictors": preds,
                 "x": preds[0] if len(preds) == 1 else preds, "assumptions": {},
                 "warnings": [], "units": {c: _dictionary_for_col(clean["dictionary"], c)[0]
                                           for c in ([ycol] + preds)}}
    rows_x, rows_y = [], []
    excluded = 0
    for r in clean["records"]:
        vals = [r.get(c) for c in preds]
        yv = r.get(ycol)
        if isinstance(yv, (int, float)) and all(isinstance(v, (int, float)) for v in vals):
            rows_y.append(float(yv))
            rows_x.append([float(v) for v in vals])
        else:
            excluded += 1
    n, k = len(rows_y), len(preds)
    res["n"] = n
    res["n_excluded_incomplete"] = excluded
    res["n_predictors"] = k
    if k == 0 or ycol is None:
        res["status"] = "failed"
        res["warnings"].append("未指定目标变量或连续预测变量，无法建立回归模型")
        res["test"] = {"name": "not_tested", "reason": "缺少变量"}
        res["effect_size"] = {"type": "r_squared", "value": None}
        res["confidence_interval"] = {"estimate": None, "lower": None, "upper": None}
        return res
    if n < k + 3:
        res["status"] = "partial"
        res["warnings"].append(f"完整观测 n={n} 相对预测变量数 k={k} 过少，模型自由度不足，仅可作探索")
        res["test"] = {"name": "not_tested", "reason": "样本量不足"}
        res["effect_size"] = {"type": "r_squared", "value": None}
        res["confidence_interval"] = {"estimate": None, "lower": None, "upper": None}
        return res
    x = np.asarray(rows_x, dtype=float)
    y = np.asarray(rows_y, dtype=float)
    if np.ptp(y) == 0:
        res["status"] = "failed"
        res["warnings"].append("目标变量方差为零（常数），回归不可定义")
        res["test"] = {"name": "not_tested", "reason": "方差为零"}
        res["effect_size"] = {"type": "r_squared", "value": None}
        res["confidence_interval"] = {"estimate": None, "lower": None, "upper": None}
        return res
    if np.linalg.matrix_rank(np.column_stack([np.ones(n), x])) < k + 1:
        res["status"] = "partial"
        res["warnings"].append("预测变量完全共线（设计矩阵秩亏），无法唯一估计回归系数")
        res["test"] = {"name": "not_tested", "reason": "设计矩阵秩亏"}
        res["effect_size"] = {"type": "r_squared", "value": None}
        res["confidence_interval"] = {"estimate": None, "lower": None, "upper": None}
        return res

    fit = _ols_design(x, y, n, k)
    tcrit = float(stats.t.ppf(0.975, fit["df2"]))
    coeffs = []
    # 标准化系数（连续变量）
    sd_y = float(np.std(y, ddof=1))
    for j, c in enumerate(preds):
        b = float(fit["beta"][j + 1])
        se = float(fit["se"][j + 1])
        tv = b / se if se and np.isfinite(se) and se > 0 else float("nan")
        pv = float(2 * stats.t.sf(abs(tv), fit["df2"])) if np.isfinite(tv) else float("nan")
        sd_x = float(np.std(x[:, j], ddof=1))
        coeffs.append({"term": c, "estimate": fnum(b), "std_error": fnum(se),
                       "statistic": fnum(tv), "p_value": fnum(pv),
                       "ci_lower": fnum(b - tcrit * se), "ci_upper": fnum(b + tcrit * se),
                       "standardized_beta": fnum(b * sd_x / sd_y) if sd_y > 0 else None})
    # 截距
    b0, se0 = float(fit["beta"][0]), float(fit["se"][0])
    coeffs.insert(0, {"term": "(intercept)", "estimate": fnum(b0), "std_error": fnum(se0),
                      "statistic": fnum(b0 / se0) if se0 and se0 > 0 else None,
                      "p_value": fnum(float(2 * stats.t.sf(abs(b0 / se0), fit["df2"])))
                      if se0 and se0 > 0 else None,
                      "ci_lower": fnum(b0 - tcrit * se0), "ci_upper": fnum(b0 + tcrit * se0),
                      "standardized_beta": None})
    # 标准化 beta 的 p 值/CI 同原系数 t 检验（标准化不改变 t）
    r2 = float(fit["r2"])
    adj_r2 = fnum(fit["adj_r2"])
    f_stat, p_f = fnum(fit["F"]), fnum(fit["p_F"])
    rmse = fnum(math.sqrt(fit["sse"] / n)) if n > 0 else None

    # 残差诊断
    resid = fit["resid"]
    sh = normality_check(resid)
    # Breusch-Pagan LM：e^2 对 X 回归
    aux = _ols_design(x, resid ** 2, n, k)
    bp_lm = n * float(aux["r2"])
    bp_p = float(stats.chi2.sf(bp_lm, k)) if np.isfinite(bp_lm) else float("nan")
    # Durbin-Watson
    dw = float(np.sum(np.diff(resid) ** 2) / np.sum(resid ** 2)) if np.sum(resid ** 2) > 0 else float("nan")
    # VIF
    vifs = {}
    for j, c in enumerate(preds):
        if k == 1:
            vifs[c] = 1.0
        else:
            others = np.delete(x, j, axis=1)
            r2_j = _ols_design(others, x[:, j], n, k - 1)["r2"]
            vifs[c] = fnum(1 / (1 - r2_j)) if r2_j < 1 else None
    cond = float(np.linalg.cond(np.column_stack([np.ones(n), x])))
    res["assumptions"] = {
        "residual_normality": sh,
        "homoscedasticity": {"test": "Breusch-Pagan LM", "statistic": fnum(bp_lm),
                             "p_value": fnum(bp_p), "df": k,
                             "pass": bool(np.isfinite(bp_p) and bp_p >= ALPHA),
                             "note": "残差平方对预测变量回归的 LM 检验；p<0.05 提示异方差，系数 CI 需谨慎"},
        "multicollinearity": {"vif": vifs, "condition_number": fnum(cond),
                              "note": "VIF>5 需关注、>10 提示严重共线；条件数>30 提示共线"},
        "independence": {"test": "Durbin-Watson", "statistic": fnum(dw),
                         "pass": bool(np.isfinite(dw) and 1.5 <= dw <= 2.5),
                         "note": "DW≈2 表示残差无一阶自相关；观察性/时序数据须结合设计判断"},
        "alpha": ALPHA,
    }
    # 效应量 R² 的 bootstrap CI
    def _r2_boot(idx):
        xb, yb = x[idx], y[idx]
        if np.ptp(yb) == 0:
            return np.nan
        return _ols_design(xb, yb, len(yb), k)["r2"]
    rng = np.random.default_rng(SEED)
    nb = 1000 if n <= 5000 else 300
    vals = []
    for _ in range(nb):
        idx = rng.integers(0, n, n)
        try:
            vv = _r2_boot(idx)
            if np.isfinite(vv) and -1 <= vv <= 1:
                vals.append(float(vv))
        except Exception:
            pass
    if len(vals) >= 10:
        lo = min(float(np.percentile(vals, 2.5)), r2)
        hi = max(float(np.percentile(vals, 97.5)), r2)
    else:
        lo = hi = r2
    eff = {"type": "r_squared", "value": fnum(r2), "adj_r_squared": adj_r2,
           "cohens_f2": fnum(r2 / (1 - r2)) if r2 < 1 else None,
           "ci_lower": fnum(lo), "ci_upper": fnum(hi), "level": 0.95,
           "ci_method": f"bootstrap R² (B={nb}, seed={SEED})",
           "magnitude": ("可忽略" if r2 < 0.02 else "小" if r2 < 0.13 else "中" if r2 < 0.26 else "大"),
           "benchmark": "R² 小=0.02 中=0.13 大=0.26（Cohen，仅作参照，需结合领域意义）",
           "direction": "解释的方差比例（无方向，R²≥0）"}
    ci = {"estimate": fnum(r2), "lower": fnum(lo), "upper": fnum(hi), "level": 0.95,
          "method": "bootstrap R² 95% CI", "estimand": "r_squared"}
    test = {"name": "multiple_linear_regression", "label": "多元线性回归（OLS）",
            "statistic": f_stat, "df1": k, "df2": fit["df2"], "p_value": p_f,
            "r_squared": fnum(r2), "adj_r_squared": adj_r2, "rmse": rmse,
            "alternative": "F 检验：至少一个斜率 ≠ 0"}
    warnings = []
    if np.isfinite(bp_p) and bp_p < ALPHA:
        warnings.append("Breusch-Pagan 提示残差异方差（p<0.05），系数标准误与 CI 可能偏窄，需谨慎解释")
    if len(vals) and 0.0 in (lo, hi) and r2 > 0:
        pass
    if any(v is not None and v > 10 for v in vifs.values()):
        warnings.append("存在 VIF>10 的预测变量，存在严重多重共线性，系数方向/大小不稳定")
    elif any(v is not None and v > 5 for v in vifs.values()):
        warnings.append("存在 VIF>5 的预测变量，需关注多重共线性")
    if sh.get("pass") is False:
        warnings.append("残差正态性检验不满足（Shapiro p<0.05），系数检验与 CI 依赖大样本近似")
    if dw < 1.5 or dw > 2.5:
        warnings.append(f"Durbin-Watson={dw:.2f} 偏离 2，残差可能存在自相关，需检查观测顺序/设计")

    res.update({
        "status": "success", "test": test, "test_name": "multiple_linear_regression",
        "method_label": "多元线性回归（OLS）",
        "coefficients": coeffs, "effect_size": eff, "confidence_interval": ci,
        "sensitivity": {"residual_diagnostics": {"shapiro_p": sh.get("p_value"),
                                                  "breusch_pagan_p": fnum(bp_p),
                                                  "durbin_watson": fnum(dw),
                                                  "max_vif": fnum(max([v for v in vifs.values() if v is not None], default=None))}},
        "multiple_comparison": {"used": False, "note": "回归系数为同一模型内估计，按模型整体 F 检验；不单独挑显著系数下结论"},
        "interpretation_inputs": {"y": ycol, "predictors": preds, "n": n, "k": k,
                                  "p": p_f, "statistic": f_stat, "r2": fnum(r2),
                                  "adj_r2": adj_r2, "effect": fnum(r2),
                                  "effect_lower": fnum(lo), "effect_upper": fnum(hi),
                                  "ci": ci, "coefficients": coeffs, "units": res["units"],
                                  "warnings": warnings},
    })
    res["warnings"] = warnings
    return res


def analyze_one_sample(clean: dict, design: dict) -> dict:
    col = design.get("value_col") or design.get("y")
    mu0 = float(design.get("mu0", 0.0) if design.get("mu0") is not None else 0.0)
    alt = str(design.get("alternative") or "two-sided")
    if alt not in ("two-sided", "greater", "less"):
        alt = "two-sided"
    unit = _dictionary_for_col(clean["dictionary"], col)[0]
    vals = [float(r[col]) for r in clean["records"] if isinstance(r.get(col), (int, float))]
    res = {"design": "one_sample", "value_col": col, "mu0": mu0, "alternative": alt,
           "unit": unit, "n": len(vals), "assumptions": {}, "warnings": []}
    if len(vals) < 3:
        res["status"] = "partial"
        res["warnings"].append("有效样本量不足（n<3），无法做单样本检验")
        res["test"] = {"name": "not_tested", "reason": "样本量不足"}
        res["effect_size"] = {"type": "cohens_dz", "value": None}
        res["confidence_interval"] = {"estimate": None, "lower": None, "upper": None}
        return res
    a = np.asarray(vals, dtype=float)
    if np.ptp(a) == 0:
        res["status"] = "partial"
        res["warnings"].append("样本方差为零（常数），单样本检验不可定义")
        res["test"] = {"name": "not_tested", "reason": "方差为零"}
        res["effect_size"] = {"type": "cohens_dz", "value": None}
        res["confidence_interval"] = {"estimate": fnum(a.mean() - mu0),
                                      "lower": fnum(a.mean() - mu0), "upper": fnum(a.mean() - mu0),
                                      "level": 0.95, "method": "常数差（无不确定性）", "unit": unit}
        return res
    n = a.size
    mean_v = float(a.mean())
    diff = mean_v - mu0
    sd = float(a.std(ddof=1))
    ci_t = stats.t.interval(0.95, n - 1, loc=mean_v, scale=sd / math.sqrt(n))
    norm = normality_check(a)
    res["assumptions"] = {"normality": norm,
                          "independence": {"pass": None, "note": "独立性由抽样设计保证，数据本身无法检验"},
                          "alpha": ALPHA}
    if norm.get("pass"):
        tstat, p = stats.ttest_1samp(a, mu0, alternative=alt)
        method = "单样本 t 检验（正态性满足）"
        eff_val = diff / sd
        # Cohen's dz 近似 CI（Hedges & Olkin SE）
        se_dz = math.sqrt(1 / n + eff_val ** 2 / (2 * n))
        se_dz_ci = Z_CRIT * se_dz
        eff = {"type": "cohens_dz", "value": fnum(eff_val),
               "ci_lower": fnum(eff_val - se_dz_ci), "ci_upper": fnum(eff_val + se_dz_ci),
               "level": 0.95, "ci_method": "Hedges-Olkin 近似SE", "magnitude": magnitude_label(eff_val, "d"),
               "direction": "高于 μ0" if eff_val > 0 else ("低于 μ0" if eff_val < 0 else "与 μ0 相同"),
               "benchmark": "小|d|=0.2 中=0.5 大=0.8（仅作参照）"}
        test = {"name": "one_sample_t", "label": method, "statistic": fnum(tstat), "df": n - 1,
                "p_value": fnum(p), "mu0": fnum(mu0), "alternative": alt,
                "estimate": fnum(mean_v)}
        ws, wp = stats.wilcoxon(a - mu0, alternative=alt, zero_method="wilcox")
        sens = {"wilcoxon_signed_rank": {"statistic": fnum(ws), "p_value": fnum(wp)}}
    else:
        diffs = a - mu0
        ws, p = stats.wilcoxon(diffs, alternative=alt, zero_method="wilcox")
        method = "Wilcoxon 符号秩检验（正态性不满足）"
        nz = diffs[diffs != 0]
        if nz.size:
            rk = stats.rankdata(np.abs(nz))
            rp, rm = float(rk[nz > 0].sum()), float(rk[nz < 0].sum())
            rb = (rp - rm) / (rp + rm) if (rp + rm) > 0 else 0.0
        else:
            rb = 0.0
        rb_ci = bootstrap_ci(diffs, lambda d: (lambda nz2: (0.0 if nz2.size == 0 else
                              (lambda rk2: (rk2[nz2 > 0].sum() - rk2[nz2 < 0].sum()) /
                               (rk2[nz2 > 0].sum() + rk2[nz2 < 0].sum()))(stats.rankdata(np.abs(nz2)))))(d[d != 0]),
                             seed=SEED + 2, n_boot=min(1000, BOOT_DEFAULT))
        eff = {"type": "rank_biserial_r", "value": fnum(rb), "ci_lower": rb_ci["lower"],
               "ci_upper": rb_ci["upper"], "level": 0.95, "ci_method": rb_ci["method"],
               "magnitude": magnitude_label(rb, "d"),
               "direction": "高于 μ0" if rb > 0 else ("低于 μ0" if rb < 0 else "对称")}
        test = {"name": "one_sample_wilcoxon", "label": method, "statistic": fnum(ws),
                "p_value": fnum(p), "mu0": fnum(mu0), "alternative": alt,
                "n_eff": int(nz.size)}
        sens = {"one_sample_t_sensitivity": {"statistic": fnum(stats.ttest_1samp(a, mu0, alternative=alt)[0]),
                                               "p_value": fnum(stats.ttest_1samp(a, mu0, alternative=alt)[1])}}
    # 均值差的 bootstrap CI（不依赖正态）
    boot = bootstrap_ci(a, lambda x: float(x.mean() - mu0), seed=SEED, n_boot=BOOT_DEFAULT)
    ci = {"estimate": fnum(diff), "lower": fnum(min(boot["lower"], diff)),
          "upper": fnum(max(boot["upper"], diff)), "level": 0.95,
          "method": "bootstrap 均值差(样本均值-μ0) 95% CI", "unit": unit,
          "parametric_ci": [fnum(float(ci_t[0] - mu0)), fnum(float(ci_t[1] - mu0))]}
    res.update({"status": "success", "test": test, "test_name": test["name"],
                "method_label": method, "effect_size": eff, "confidence_interval": ci,
                "sensitivity": sens,
                "multiple_comparison": {"used": False, "note": "单样本单一假设，无需多重比较校正"},
                "interpretation_inputs": {"value_col": col, "mu0": fnum(mu0), "n": n,
                                          "mean": fnum(mean_v), "sd": fnum(sd), "p": test["p_value"],
                                          "statistic": test["statistic"], "diff": fnum(diff),
                                          "effect": eff["value"], "effect_lower": eff["ci_lower"],
                                          "effect_upper": eff["ci_upper"], "ci": ci, "unit": unit}})
    return res


def _is_lowcard_integer(clean: dict, col: str) -> bool:
    vals = [r[col] for r in clean["records"] if isinstance(r.get(col), (int, float))]
    if not vals:
        return False
    k, _ = _cardinality(clean, col)
    return k <= 12 and all(abs(v - round(v)) < 1e-9 for v in vals[:300])


def _light_group_test(clean: dict, gc: str, vc: str) -> dict:
    """对单个指标做组间总体检验（与主分析同一前提规则），用于多指标补充比较。"""
    levels, groups, _ = _group_arrays(clean, gc, vc)
    valid = [lv for lv in levels if groups[lv].size >= 2]
    unit = _dictionary_for_col(clean["dictionary"], vc)[0]
    out = {"outcome": vc, "unit": unit, "group_ns": {lv: int(groups[lv].size) for lv in levels},
           "group_means": {lv: fnum(groups[lv].mean()) if groups[lv].size else None for lv in levels},
           "n": int(sum(groups[lv].size for lv in levels))}
    if len(valid) < 2:
        out.update({"status": "partial", "test": "not_tested", "p_value": None,
                    "reason": "有效组不足 2 个"})
        return out
    arrs = [groups[lv] for lv in valid]
    if all(np.ptp(a) == 0 for a in arrs):
        out.update({"status": "partial", "test": "not_tested", "p_value": None, "reason": "方差为零"})
        return out
    norm = [normality_check(a) for a in arrs]
    normal_all = all(x.get("pass") for x in norm)
    vcheck = variance_check(arrs, normal_all)
    try:
        if normal_all and vcheck.get("equal_var") is True:
            F, p = stats.f_oneway(*arrs)
            tname, stat, df1, df2 = "oneway_anova", float(F), len(arrs) - 1, sum(a.size for a in arrs) - len(arrs)
            effect_type, ev = "eta_squared", _eta_squared(arrs)
        elif normal_all and vcheck.get("equal_var") is False:
            wa = _welch_anova(arrs)
            if "error" in wa:
                H, p = stats.kruskal(*arrs)
                tname, stat, df1, df2 = "kruskal_wallis", float(H), len(arrs) - 1, None
                effect_type = "epsilon_squared"
                ev = max(0.0, min(1.0, (float(H) - len(arrs) + 1) / (sum(a.size for a in arrs) - len(arrs))))
            else:
                tname, stat, df1, df2 = "welch_anova", float(wa["statistic"]), wa["df1"], wa["df2"]
                p = float(wa["p_value"])
                effect_type, ev = "eta_squared", _eta_squared(arrs)
        else:
            H, p = stats.kruskal(*arrs)
            tname, stat, df1, df2 = "kruskal_wallis", float(H), len(arrs) - 1, None
            effect_type = "epsilon_squared"
            ev = max(0.0, min(1.0, (float(H) - len(arrs) + 1) / (sum(a.size for a in arrs) - len(arrs))))
        out.update({"status": "success", "test": tname, "statistic": fnum(stat), "df1": df1,
                    "df2": fnum(df2), "p_value": fnum(p), "effect_type": effect_type,
                    "effect_value": fnum(ev), "normality_all": bool(normal_all),
                    "equal_var": vcheck.get("equal_var")})
    except Exception as e:
        out.update({"status": "partial", "test": "not_tested", "p_value": None, "reason": str(e)})
    return out


def supplementary_analyses(clean: dict, design: dict, analysis: dict, descriptive: dict) -> dict:
    """补充分析（明确标注探索性、Holm 校正，不替代预先规定的主分析）：

    1. correlation_matrix：所有连续数值变量的 Pearson/Spearman 相关及 Holm 校正 p；
    2. simple_models：主相关/回归目标与各连续变量的单变量 OLS 斜率、R²、p（Holm）；
    3. group_outcomes：分组设计下所有连续指标与分组变量的总体检验（Holm）；
    4. 回归设计下额外报告共线性/残差已含于主分析 assumptions。
    """
    sup: dict = {"note": "补充分析仅作探索性证据（各 family 内 Holm 校正），不替代预先规定的主分析；"
                         "未经多重比较校正的单个显著结果不得单独作为结论。",
                 "correlation_matrix": [], "simple_models": [], "group_outcomes": []}
    header = clean["header"]
    numeric = [c for c in header if clean["col_types"][c] == "numeric"]
    gc = design.get("group_col")
    cont = [c for c in numeric if c != gc and not _is_lowcard_integer(clean, c)]
    # 1) 相关矩阵（至少两列连续变量）
    if len(cont) >= 2 and design.get("type") in ("correlation", "regression", "descriptive_only", "categorical_association"):
        pair_rows = []
        for i in range(len(cont)):
            for j in range(i + 1, len(cont)):
                a, b = cont[i], cont[j]
                pairs = [(float(r[a]), float(r[b])) for r in clean["records"]
                         if isinstance(r.get(a), (int, float)) and isinstance(r.get(b), (int, float))]
                n = len(pairs)
                if n < 3:
                    continue
                x = np.array([p[0] for p in pairs]); y = np.array([p[1] for p in pairs])
                if np.ptp(x) == 0 or np.ptp(y) == 0:
                    continue
                rp, pp = stats.pearsonr(x, y)
                rs, ps = stats.spearmanr(x, y)
                pair_rows.append({"x": a, "y": b, "n": n,
                                  "pearson_r": fnum(rp), "pearson_p": fnum(pp),
                                  "spearman_rho": fnum(rs), "spearman_p": fnum(ps)})
        if pair_rows:
            for key, pkey, skey in (("pearson_r", "pearson_p_holm", "pearson_significant_holm"),
                                    ("spearman_rho", "spearman_p_holm", "spearman_significant_holm")):
                adj = holm_adjust([p[pkey.replace("_holm", "")] for p in pair_rows])
                for p, pa in zip(pair_rows, adj):
                    p[pkey] = fnum(pa)
                    p[skey] = bool(pa is not None and pa < ALPHA)
            sup["correlation_matrix"] = pair_rows
    # 2) 单变量 OLS（主目标 vs 各连续变量）
    target = None
    if design.get("type") in ("correlation", "regression"):
        target = design.get("y")
    if target and target in numeric and len(cont) >= 2:
        models = []
        for xc in cont:
            if xc == target:
                continue
            pairs = [(float(r[xc]), float(r[target])) for r in clean["records"]
                     if isinstance(r.get(xc), (int, float)) and isinstance(r.get(target), (int, float))]
            n = len(pairs)
            if n < 4:
                continue
            xv = np.array([p[0] for p in pairs]); yv = np.array([p[1] for p in pairs])
            if np.ptp(xv) == 0 or np.ptp(yv) == 0:
                continue
            fit = _ols_design(xv.reshape(-1, 1), yv, n, 1)
            b, se = float(fit["beta"][1]), float(fit["se"][1])
            tcrit = float(stats.t.ppf(0.975, n - 2))
            tv = b / se if se > 0 else float("nan")
            pv = float(2 * stats.t.sf(abs(tv), n - 2)) if np.isfinite(tv) else float("nan")
            models.append({"predictor": xc, "outcome": target, "n": n,
                           "slope": fnum(b), "std_error": fnum(se),
                           "ci_lower": fnum(b - tcrit * se), "ci_upper": fnum(b + tcrit * se),
                           "t": fnum(tv), "p_value": fnum(pv),
                           "r_squared": fnum(fit["r2"]), "adj_r_squared": fnum(fit["adj_r2"])})
        if models:
            adj = holm_adjust([m["p_value"] for m in models])
            for m, pa in zip(models, adj):
                m["p_holm"] = fnum(pa)
                m["significant_holm"] = bool(pa is not None and pa < ALPHA)
            sup["simple_models"] = models
    # 3) 分组设计下所有连续指标
    if gc and design.get("type") in ("two_group", "multi_group"):
        outs = []
        for vc in numeric:
            if vc == gc:
                continue
            outs.append(_light_group_test(clean, gc, vc))
        good = [o for o in outs if o.get("status") == "success" and o.get("p_value") is not None]
        if good:
            adj = holm_adjust([o["p_value"] for o in good])
            for o, pa in zip(good, adj):
                o["p_holm"] = fnum(pa)
                o["significant_holm"] = bool(pa is not None and pa < ALPHA)
        for o in outs:
            if o not in good:
                o["p_holm"] = None
                o["significant_holm"] = False
        sup["group_outcomes"] = outs
    return sup


def build_supplementary_note(sup: dict, design: dict) -> str:
    parts = []
    cm = sup.get("correlation_matrix") or []
    if cm:
        sig = sorted([p for p in cm if p.get("spearman_significant_holm")],
                     key=lambda p: -abs(p.get("spearman_rho") or 0))[:5]
        parts.append(f"补充相关矩阵（{len(cm)} 对连续变量，Spearman/Pearson 均做 Holm 校正；探索性）：" +
                     ("Holm 校正后显著 " + "；".join(
                         f"{p['x']}–{p['y']} ρ={p['spearman_rho']:.3f}(校正p={p['spearman_p_holm']:.4g})"
                         for p in sig) if sig else "无 p<0.05 的显著对（校正后）"))
    sm = sup.get("simple_models") or []
    if sm:
        sig = [m for m in sm if m.get("significant_holm")]
        top = sorted(sm, key=lambda m: -(m.get("r_squared") or 0))[:3]
        parts.append(f"单变量 OLS 对照（目标 {sm[0]['outcome']}，{len(sm)} 个预测变量，Holm 校正）：" +
                     f"Holm 后显著 {len(sig)} 个；R² 最高：" +
                     "；".join(f"{m['predictor']} R²={m['r_squared']:.3f}, 斜率={m['slope']:.4g}" for m in top))
    go = sup.get("group_outcomes") or []
    if go:
        ok = [o for o in go if o.get("p_value") is not None]
        sig = [o for o in ok if o.get("significant_holm")]
        parts.append(f"全指标组间比较（{len(ok)} 个数值指标，Holm 校正）：" +
                     (("显著：" + "；".join(
                         f"{o['outcome']} {o['test']} p={o['p_value']:.4g}(校正p={o['p_holm']:.4g}) "
                         f"{o.get('effect_type')}={o.get('effect_value')}"
                         for o in sig)) if sig else "无校正后显著的指标"))
    return "【补充分析（探索性，不替代主分析）】" + "。".join(parts) if parts else ""


# ============================================================ 主分析入口

def run_analysis(clean: dict, design: dict) -> dict:
    t = design.get("type")
    if t == "two_group":
        return analyze_two_group(clean, design)
    if t == "multi_group":
        return analyze_multi_group(clean, design)
    if t == "paired":
        return analyze_paired(clean, design)
    if t == "correlation":
        return analyze_correlation(clean, design)
    if t == "categorical_association":
        return analyze_categorical_assoc(clean, design)
    if t == "regression":
        return analyze_regression(clean, design)
    if t == "one_sample":
        return analyze_one_sample(clean, design)
    return {"design": "descriptive_only", "status": "partial",
            "warnings": ["未识别到可推断的设计（两组/多组/配对/相关/列联）；仅输出描述统计"],
            "test": {"name": "not_tested", "reason": "未识别设计"}, "effect_size": {"type": None, "value": None},
            "confidence_interval": {"estimate": None, "lower": None, "upper": None},
            "method_label": "描述统计（未做推断）", "assumptions": {},
            "interpretation_inputs": {}}


# ============================================================ 解释生成

def _fmt_p(p) -> str:
    if p is None:
        return "p 不可用"
    if p < 0.001:
        return "p < 0.001"
    return f"p = {p:.4g}"


def build_interpretation(design: dict, analysis: dict, descriptive: dict, clean: dict,
                         uncertainty: list) -> str:
    """把统计结果翻译成可读段落：数字来自 analysis/descriptive，不另造数。"""
    t = design.get("type")
    name_map = {"two_group": "两组独立比较", "multi_group": "多组独立比较", "paired": "配对比较",
                "correlation": "两连续变量关联", "categorical_association": "分类变量列联关联",
                "regression": "多元线性回归", "one_sample": "单样本与参考值比较",
                "descriptive_only": "描述统计"}
    lines = []
    if t == "two_group" and analysis.get("status") == "success":
        ip = analysis["interpretation_inputs"]
        lv = ip["levels"]
        p, eff = ip["p"], ip["effect"]
        eff_name = analysis["effect_size"]["type"]
        sig = p is not None and p < ALPHA
        lines.append(
            f"【结论】{name_map[t]}（{design['group_col']}：{lv[0]} n={ip['n1']}，{lv[1]} n={ip['n2']}；"
            f"指标 {design['value_col']}，单位 {ip['unit'] or '未声明'}）："
            f"{lv[0]} 均值 {ip['mean1']:.4g}（SD {ip['sd1']:.4g}），{lv[1]} 均值 {ip['mean2']:.4g}"
            f"（SD {ip['sd2']:.4g}），均值差 {ip['diff']:.4g}。"
            f"按前提检验结果选用{analysis['method_label']}：统计量 {ip['statistic']:.4g}"
            + (f"，df={ip['df']:.4g}" if ip.get("df") is not None else "")
            + f"，{_fmt_p(p)}；效应量 {eff_name} = {eff:.3f}"
            f"（95% CI [{analysis['effect_size']['ci_lower']:.3f}, {analysis['effect_size']['ci_upper']:.3f}]，"
            f"量级：{analysis['effect_size'].get('magnitude')}）；"
            f"关键估计均值差 95% CI [{ip['ci']['lower']:.4g}, {ip['ci']['upper']:.4g}]。")
        if sig:
            if ip["ci"]["lower"] is not None and (ip["ci"]["lower"] > 0 or ip["ci"]["upper"] < 0):
                lines.append(
                    f"【解释】在 α=0.05 下差异有统计学意义，且 95% CI 不跨 0，方向为"
                    f"“{lv[0]} 高于 {lv[1]}”" if (ip["diff"] or 0) > 0 else
                    f"【解释】在 α=0.05 下差异有统计学意义，且 95% CI 不跨 0，方向为“{lv[1]} 高于 {lv[0]}”")
            else:
                lines.append("【解释】p<0.05 但均值差 95% CI 跨 0，证据不一致，需复核前提与样本量，不应急于下结论。")
            lines.append(
                f"【实际意义】统计显著不等于实际/工程上重要：标准化效应量绝对值 {abs(eff):.3f}"
                f"（{analysis['effect_size'].get('magnitude')}），需结合最小有意义差异与领域成本判断；"
                f"不能把“p<0.05”写成“证明有效”。")
        else:
            lines.append(
                f"【解释】在 α=0.05 下未检出统计学显著差异（{_fmt_p(p)}）；这不等于证明两组相同，"
                f"均值差 95% CI [{ip['ci']['lower']:.4g}, {ip['ci']['upper']:.4g}] 给出与数据相容的差异范围，"
                f"区间较宽时提示样本量/精度不足。")
    elif t == "multi_group" and analysis.get("status") == "success":
        ip = analysis["interpretation_inputs"]
        p, eff = ip["p"], ip["effect"]
        _sds = ip.get("group_sds") or {}
        gdesc = "；".join(
            f"{lv} n={ip['group_ns'][lv]} 均值 {ip['group_means'][lv]:.4g}"
            + (f"（SD {_sd:.4g}）" if (_sd := _sds.get(lv, (analysis.get("groups", {}).get(lv, {}) or {}).get("sd"))) is not None else "")
            for lv in ip["levels"])
        lines.append(
            f"【结论】{name_map[t]}（{design['group_col']} 共 {len(ip['levels'])} 组；指标 "
            f"{design['value_col']}，单位 {ip['unit'] or '未声明'}）：{gdesc}。"
            f"按前提检验结果选用{analysis['method_label']}：统计量 {ip['statistic']:.4g}"
            f"，{_fmt_p(p)}；效应量 {analysis['effect_size']['type']} = {eff:.4f}"
            f"（95% CI [{analysis['effect_size']['ci_lower']:.4f}, {analysis['effect_size']['ci_upper']:.4f}]，"
            f"量级：{analysis['effect_size'].get('magnitude')}，表示组别可解释的方差比例）。")
        sig = p is not None and p < ALPHA
        if sig:
            ph = analysis.get("posthoc") or {}
            if ph.get("performed") and ph.get("pairs"):
                sig_pairs = [pr for pr in ph["pairs"] if pr.get("significant_holm")]
                if sig_pairs:
                    _parts = []
                    for pr in sig_pairs:
                        if "mean_diff" in pr:
                            _dv = f"均值差 {pr['mean_diff']:.4g}"
                        elif "median_a" in pr and "median_b" in pr:
                            _dv = f"中位数差 {pr['median_a'] - pr['median_b']:.4g}"
                        else:
                            _dv = "—"
                        _es = pr.get("effect_size") or {}
                        _en = "Hedges' g" if _es.get("type") == "hedges_g" else "rank-biserial r"
                        _parts.append(f"{pr['group_a']} vs {pr['group_b']}：{_dv}，"
                                      f"p_raw={pr['p_raw']:.4g}，Holm 校正 p={pr['p_adj_holm']:.4g}"
                                      f"，{_en}={_es.get('value'):.3f}")
                    txt = "；".join(_parts)
                    lines.append(f"【事后比较】总体检验显著后做全部两两比较（Holm 校正，族大小 {ph['pairs']}）：{txt}。"
                                 f"未列出的配对在 Holm 校正后未达显著。")
                else:
                    lines.append("【事后比较】总体检验显著，但经 Holm 校正后没有两两配对的校正 p<0.05："
                                 "差异可能由组间整体格局或个别观测驱动，需谨慎解释并避免选择性报告。")
            lines.append(
                f"【实际意义】统计显著不等于实际重要：效应量 {eff:.4f}（{analysis['effect_size'].get('magnitude')}）"
                f"表示组别仅解释该指标 {eff * 100:.1f}% 的方差；是否重要需结合领域最小有意义差异判断。")
        else:
            lines.append(
                f"【解释】在 α=0.05 下未检出组间总体差异（{_fmt_p(p)}）；按预先规定未做事后两两比较以避免多重比较膨胀。"
                f"这不等于证明各组相同，尤其当置信区间较宽或样本量较小时。")
    elif t == "paired" and analysis.get("status") == "success":
        ip = analysis["interpretation_inputs"]
        eff = ip["effect"]
        lines.append(
            f"【结论】{name_map[t]}（{design['x']} vs {design['y']}，n={ip['n_pairs']} 对；"
            f"单位 {ip['unit'] or '未声明'}）：差值（x-y）均值 {ip['diff_mean']:.4g}，"
            f"95% CI [{ip['ci']['lower']:.4g}, {ip['ci']['upper']:.4g}]；"
            f"选用{analysis['method_label']}：统计量 {ip['statistic']:.4g}，{_fmt_p(ip['p'])}；"
            f"效应量 {analysis['effect_size']['type']} = {eff:.3f}"
            + (f"（95% CI [{ip['effect_lower']:.3f}, {ip['effect_upper']:.3f}]）" if ip.get('effect_lower') is not None else "")
            + f"，量级：{analysis['effect_size'].get('magnitude')}。")
        sig = ip["p"] is not None and ip["p"] < ALPHA
        lines.append(
            ("【解释】配对差异有统计学意义；" if sig else "【解释】配对差异未达统计学显著，不等于无差异；") +
            f"差值 95% CI [{ip['ci']['lower']:.4g}, {ip['ci']['upper']:.4g}] 给出与数据相容的位置差范围"
            + ("，不跨 0 与检验结论方向一致。" if sig and (ip['ci']['lower'] or 0) > 0 or sig and (ip['ci']['upper'] or 0) < 0 else "。") +
            "统计显著不等于实际重要，需结合最小有意义差异判断。")
    elif t == "correlation" and analysis.get("status") == "success":
        ip = analysis["interpretation_inputs"]
        eff = ip["effect"]
        pm, sm = analysis["pearson"], analysis["spearman"]
        lines.append(
            f"【结论】{name_map[t]}（{design['x']} vs {design['y']}，完整观测 n={ip['n']}；"
            f"单位：{design['x']}={ip['units'].get(design['x']) or '未声明'}，"
            f"{design['y']}={ip['units'].get(design['y']) or '未声明'}）。"
            f"按前提检验结果选用{analysis['method_label']}："
            f"{'ρ' if ip['method'] == 'spearman' else 'r'} = {eff:.4f}"
            f"（95% CI [{analysis['effect_size']['ci_lower']:.4f}, {analysis['effect_size']['ci_upper']:.4f}]，"
            f"方向：{analysis['effect_size'].get('direction')}，量级：{analysis['effect_size'].get('magnitude')}，"
            f"R²={analysis['effect_size'].get('r_squared', 0):.4f}），{_fmt_p(ip['p'])}。"
            f"敏感性对照：Pearson r={pm['r']:.4f}（95% CI [{pm['ci_lower']:.4f}, {pm['ci_upper']:.4f}]，"
            f"p={pm['p_value']:.4g}）；Spearman ρ={sm['rho']:.4f}（95% CI [{sm['ci_lower']:.4f}, {sm['ci_upper']:.4f}]，"
            f"p={sm['p_value']:.4g}）。")
        sig = ip["p"] is not None and ip["p"] < ALPHA
        if sig:
            ci = analysis["effect_size"]
            same_dir = (ci["ci_lower"] > 0) or (ci["ci_upper"] < 0)
            lines.append(
                "【解释】关联具有统计学意义" +
                ("，且主方法效应量 95% CI 不跨 0，方向一致。" if same_dir else
                 "，但效应量 95% CI 跨 0，证据不一致，需谨慎。") +
                f"R²={analysis['effect_size'].get('r_squared', 0):.3f} 表示两变量仅共享约 "
                f"{100 * (analysis['effect_size'].get('r_squared') or 0):.1f}% 的变异，不能据此做个体预测。")
        else:
            lines.append(
                f"【解释】未检出统计学显著的单调/线性关联（{_fmt_p(ip['p'])}）；"
                f"这不等于证明无关联，置信区间 [{analysis['effect_size']['ci_lower']:.4f}, "
                f"{analysis['effect_size']['ci_upper']:.4f}] 仍包含可能具有实际意义的关联强度。")
        lines.append(
            "【实际意义与因果】相关系数不是因果效应：本分析为观测数据关联，不能写成“提高/导致”，"
            "需结合领域机制、混杂控制或实验设计判断；统计显著也不等于工程上重要。")
    elif t == "categorical_association" and analysis.get("status") == "success":
        ip = analysis["interpretation_inputs"]
        lines.append(
            f"【结论】{name_map[t]}（{design['x']} × {design['y']}，n={ip['n']}）："
            f"选用{analysis['method_label']}：统计量 {analysis['test']['statistic']:.4g}，{_fmt_p(ip['p'])}；"
            f"效应量 Cramér's V = {ip['effect']:.3f}（95% CI [{ip['effect_lower']:.3f}, {ip['effect_upper']:.3f}]，"
            f"量级：{analysis['effect_size'].get('magnitude')}）。" +
            ("【解释】两分类变量存在统计学关联；" if ip["p"] is not None and ip["p"] < ALPHA
             else "【解释】未检出统计学关联，不等于独立；") +
            "关联强度需结合 V 与置信区间判断，不能推出因果方向。")
    elif t == "regression" and analysis.get("status") == "success":
        ip = analysis["interpretation_inputs"]
        eff = analysis["effect_size"]
        coefs = [c for c in analysis.get("coefficients", []) if c["term"] != "(intercept)"]
        coef_txt = "；".join(
            f"{c['term']}: b={c['estimate']:.4g}（95% CI [{c['ci_lower']:.4g}, {c['ci_upper']:.4g}]，"
            f"标准化 β={c['standardized_beta']:.3f}，p={c['p_value']:.4g}）"
            for c in coefs if c.get("estimate") is not None)
        lines.append(
            f"【结论】{name_map[t]}（目标 {ip['y']}，预测变量 {', '.join(ip['predictors'])}；"
            f"完整观测 n={ip['n']}，k={ip['k']}）：模型整体 F({ip['k']}, {analysis['test']['df2']}) = "
            f"{analysis['test']['statistic']:.4g}，{_fmt_p(ip['p'])}；"
            f"R² = {analysis['test']['r_squared']:.4f}（95% CI [{eff['ci_lower']:.4f}, {eff['ci_upper']:.4f}]），"
            f"调整 R² = {analysis['test']['adj_r_squared']}，量级：{eff.get('magnitude')}。"
            f"标准化斜率（方向与相对重要性，单位见数据字典）：{coef_txt}。")
        lines.append(
            "【解释】模型整体显著仅表示这些预测变量合起来解释了部分变异，不等于每个系数都重要，"
            "也不能据此作因果推断或个体精确预测；需看调整 R²、系数 CI 的宽度与领域最小有意义效应。"
            f"残差诊断：Shapiro p={analysis['assumptions']['residual_normality'].get('p_value')}，"
            f"Breusch-Pagan p={analysis['assumptions']['homoscedasticity'].get('p_value')}，"
            f"最大 VIF={analysis['sensitivity']['residual_diagnostics'].get('max_vif')}，"
            f"Durbin-Watson={analysis['sensitivity']['residual_diagnostics'].get('durbin_watson')}。")
    elif t == "one_sample" and analysis.get("status") == "success":
        ip = analysis["interpretation_inputs"]
        eff = analysis["effect_size"]
        lines.append(
            f"【结论】{name_map[t]}（{ip['value_col']}，单位 {ip['unit'] or '未声明'}，n={ip['n']}）："
            f"样本均值 {ip['mean']:.4g}（SD {ip['sd']:.4g}），与参考值 μ0={ip['mu0']:.4g} 的差为 {ip['diff']:.4g}"
            f"（95% CI [{ip['ci']['lower']:.4g}, {ip['ci']['upper']:.4g}]）。"
            f"按前提检验选用{analysis['method_label']}：统计量 {ip['statistic']:.4g}，{_fmt_p(ip['p'])}；"
            f"效应量 {analysis['effect_size']['type']}={eff['value']:.3f}"
            f"（95% CI [{eff['ci_lower']:.3f}, {eff['ci_upper']:.3f}]，量级：{eff.get('magnitude')}）。")
        sig = ip["p"] is not None and ip["p"] < ALPHA
        lines.append(
            ("【解释】差异有统计学意义；" if sig else "【解释】未检出统计学显著差异，不等于证明等于 μ0；") +
            f"差值的 95% CI [{ip['ci']['lower']:.4g}, {ip['ci']['upper']:.4g}] 给出与数据相容的偏离范围；"
            "统计显著不等于实际重要，需结合领域允许误差判断。")
    else:
        if t == "descriptive_only" and design.get("approach") == "task_intent_descriptive":
            lines.append("【状态】任务仅要求描述统计/数据质量，未要求推断检验；已给出描述统计与数据质量证据，"
                         "不做未经要求的显著性推断。")
        else:
            lines.append(
                f"【状态】{analysis.get('status', 'partial')}：未完成推断分析（{'; '.join(analysis.get('warnings') or [])}）；"
                "仅给出描述统计与数据质量记录，不给出未经设计的显著性结论。")

    # 异常值敏感性对照（只报告，不替代主结论）
    sw = (analysis.get("sensitivity") or {}).get("without_flagged_outliers")
    if sw and sw.get("p_value") is not None:
        main_p = (analysis.get("test") or {}).get("p_value")
        main_e = (analysis.get("effect_size") or {}).get("value")
        sw_e = sw.get("effect_size")
        sig_same = (main_p is not None and (main_p < ALPHA) == (sw.get("p_value") < ALPHA))
        sign_same = True
        if isinstance(main_e, (int, float)) and isinstance(sw_e, (int, float)):
            sign_same = (abs(main_e) < 1e-12) or (abs(sw_e) < 1e-12) or ((main_e > 0) == (sw_e > 0))
        consistent = bool(sig_same and sign_same)
        lines.append(
            f"【异常值与稳健性】数值列按稳健 z(>3.5) 与 Tukey 3×IQR 远端点只标记不删除；"
            f"剔除 {sw.get('n_flagged_rows')} 个被标记异常行后（剩余 n={sw.get('n_remaining')}），"
            f"同一方法 {sw.get('test')}：{_fmt_p(sw.get('p_value'))}，效应量 {sw.get('effect_size') if sw_e is None else round(sw_e, 4)}；"
            f"主结果：{_fmt_p(main_p)}，效应量 {main_e if main_e is None else round(main_e, 4)}。"
            + ("敏感性与主结果方向/显著性一致，结论对标记异常点不敏感。"
               if consistent else
               "敏感性对照下显著性/方向与主结果不一致，结论对标记异常点敏感，需人工复核后再引用。"))

    # 描述统计口径与限制
    lines.append(
        f"【口径与复算】描述统计基于清洗后表（保留 {clean['row_accounting']['kept_rows']} 行；"
        f"原始 {clean['row_accounting']['raw_rows']} 行，删除完全重复 {clean['row_accounting']['dropped_rows']} 行），"
        "缺失/哨兵/越界值按状态登记为空且**未做任何插补**；统计量单位来自数据字典，"
        "均值/SD 用样本标准差(ddof=1)，分位数用线性插值；检验显著性水平 α=0.05。"
        "所有数字由落盘表复算并写入 verification.json。")
    lines.append(
        "【不适用条件与限制】观察性数据不能作因果推断；独立性由设计假设、无法由数据检验；"
        "显著性检验不证明原假设为真；bootstrap/近似 CI 依赖重采样与分布假定；"
        "若存在未记录的混杂、测量误差、选择性缺失或分组由事后切分得到，结论不适用，需人工确认。"
        "结论仅适用于本数据覆盖的取值范围内，超出范围外推需谨慎。")
    if uncertainty:
        items = "；".join(str(u.get("item") if isinstance(u, dict) else u) for u in uncertainty[:6])
        lines.append(f"【剩余不确定性】{items}。")
    return "\n".join(lines)


def build_effect_ci_summary(analysis: dict) -> tuple[dict, dict]:
    eff = analysis.get("effect_size") or {}
    ci = analysis.get("confidence_interval") or {}
    return eff, ci

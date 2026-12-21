#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""cleanlib —— 科研表格清洗的共享底座（纯标准库优先，pandas/openpyxl 可选）。

设计原则
--------
1. **只读源文件，不改源文件**：所有输出写到 work/ 与 output/，源文件哈希入账。
2. **不猜**：解析失败、单位不认识、主键依据不足 → 记为 uncertainty，不静默处理。
3. **精度优先**：数值一律用 Decimal 承载，保留源文件小数位数；换算再做量化。
4. **确定性**：不使用随机数；输出按固定顺序排序；同一输入两次运行应得到相同字节。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import unicodedata
from decimal import Decimal, InvalidOperation, getcontext
from statistics import median

getcontext().prec = 28

# ---------------------------------------------------------------- 基础 IO

ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "cp936", "cp1252", "latin-1")
DELIMS = (",", "\t", ";", "|")


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def probe_encoding(path: str) -> dict:
    """逐编码试读，返回实际可用编码与替换字符数（乱码不是"猜一个能读的"就完事）。"""
    raw = open(path, "rb").read()
    tries = []
    for enc in ENCODINGS:
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError as e:
            tries.append({"encoding": enc, "ok": False, "error": str(e)[:80]})
            continue
        bad = text.count("\ufffd")
        tries.append({"encoding": enc, "ok": True, "replacement_chars": bad})
        if bad == 0:
            return {"encoding": enc, "replacement_chars": 0, "tried": tries}
    for t in tries:
        if t.get("ok"):
            return {"encoding": t["encoding"], "replacement_chars": t["replacement_chars"],
                    "tried": tries, "degraded": True}
    return {"encoding": "latin-1", "replacement_chars": None, "tried": tries, "degraded": True}


def _guess_delim(sample: str, default: str = ",") -> str:
    """在若干候选行上看哪个分隔符能切出稳定的多列（支持标题/说明行在前的情形）。"""
    lines = [ln for ln in sample.splitlines() if ln.strip()][:12]
    if not lines:
        return default
    counts = {d: max(ln.count(d) for ln in lines) for d in DELIMS}
    best = max(counts, key=counts.get)
    return best if counts[best] > 0 else default


def _nonempty(row) -> int:
    return sum(1 for c in row if strip_text(c) != "")


def _split_preamble(recs: list[list[str]], lines: list[int]) -> tuple[int, list[dict], int]:
    """识别表头前的标题/说明行：前面若干行只有 1 个非空单元格、后面出现多列结构。"""
    if not recs:
        return 0, [], 0
    max_cols = max(_nonempty(r) for r in recs[:10])
    h = 0
    if _nonempty(recs[0]) <= 1 and max_cols >= 2:
        for i, r in enumerate(recs[:10]):
            if _nonempty(r) >= 2:
                h = i
                break
    preamble = [{"line": lines[i], "text": " | ".join(strip_text(c) for c in recs[i] if strip_text(c))}
                for i in range(h)]
    return h, preamble, max_cols


def read_table(path: str) -> dict:
    """读 csv/tsv/xlsx/json，返回 {header, rows, meta}。rows 为原始字符串二维列表。

    额外保证：
    * `line_numbers`：每个数据行在源文件中的物理起始行号（1-based），
      用于 locator 回查；有标题说明行或空行也不会错位。
    * `meta.preamble` / `meta.blank_rows_skipped` / `meta.header_line`：说明与审计用。
    """
    ext = os.path.splitext(path)[1].lower()
    meta: dict = {"path": os.path.abspath(path), "ext": ext, "sha256": sha256(path),
                  "bytes": os.path.getsize(path)}
    if ext in (".csv", ".tsv", ".txt"):
        enc = probe_encoding(path)
        meta["encoding"] = enc
        with open(path, encoding=enc["encoding"], newline="") as fh:
            sample = fh.read(65536)
            fh.seek(0)
            delim = "\t" if ext == ".tsv" else _guess_delim(sample)
            meta["delimiter"] = "TAB" if delim == "\t" else delim
            reader = csv.reader(fh, delimiter=delim)
            recs, lines = [], []
            prev_line = 0
            for rec in reader:
                lines.append(prev_line + 1)
                prev_line = reader.line_num
                recs.append(rec)
        if not recs:
            return {"header": [], "rows": [], "meta": meta, "line_numbers": []}
        h, preamble, _ = _split_preamble(recs, lines)
        meta["header_line"] = lines[h]
        meta["preamble"] = preamble
        header = list(recs[h])
        body, body_lines, blank_lines = [], [], []
        for rec, ln in zip(recs[h + 1:], lines[h + 1:]):
            if _nonempty(rec) == 0:          # 完全空行不是数据行：记录后跳过，不进入行数守恒
                blank_lines.append(ln)
                continue
            body.append(rec)
            body_lines.append(ln)
        meta["blank_rows_skipped"] = blank_lines
        return {"header": header, "rows": body, "meta": meta, "line_numbers": body_lines}

    if ext in (".xlsx", ".xls", ".xlsm"):
        try:
            import pandas as pd
        except ImportError:
            meta["tool_missing"] = "pandas(openpyxl)"
            raise RuntimeError("需要 pandas/openpyxl 才能读 xlsx；请降级为 csv 或安装依赖")
        try:
            sheets = pd.read_excel(path, dtype=object, header=None, sheet_name=None)
        except Exception as e:  # 损坏文件要报出来，不要静默
            raise RuntimeError(f"xlsx 读取失败（可能损坏或加密）: {e}")
        info = []
        best_name, best_score = None, -1
        for name, df in sheets.items():
            n_rows, n_cols = int(df.shape[0]), int(df.shape[1])
            nonempty = int(df.notna().sum().sum()) if n_rows and n_cols else 0
            info.append({"sheet": str(name), "rows": n_rows, "cols": n_cols,
                         "nonempty_cells": nonempty})
            score = nonempty + (n_rows * n_cols) * 0.01
            if score > best_score:
                best_name, best_score = name, score
        meta["sheets"] = info
        meta["sheet_chosen"] = str(best_name) if best_name is not None else None
        df = sheets[best_name]
        recs = [[("" if (v is None or (isinstance(v, float) and v != v)) else str(v)) for v in rec]
                for rec in df.itertuples(index=False, name=None)]
        if not recs:
            return {"header": [], "rows": [], "meta": meta, "line_numbers": []}
        h, preamble, _ = _split_preamble(recs, list(range(1, len(recs) + 1)))
        meta["header_line"] = 1 + h
        meta["preamble"] = preamble
        header = recs[h]
        body, body_lines, blank_lines = [], [], []
        for k, rec in enumerate(recs[h + 1:], start=h + 2):
            if _nonempty(rec) == 0:
                blank_lines.append(k)
                continue
            body.append(rec)
            body_lines.append(k)
        meta["blank_rows_skipped"] = blank_lines
        meta["engine"] = "pandas.read_excel"
        return {"header": header, "rows": body, "meta": meta, "line_numbers": body_lines}

    if ext == ".json":
        data = json.load(open(path, encoding="utf-8"))
        if isinstance(data, list) and data and isinstance(data[0], dict):
            header = []
            for rec in data:
                for k in rec:
                    if k not in header:
                        header.append(k)
            rows = [[("" if rec.get(h) is None else str(rec.get(h))) for h in header] for rec in data]
            meta["encoding"] = {"encoding": "utf-8", "replacement_chars": 0}
            meta["header_line"] = 1
            meta["preamble"] = []
            meta["blank_rows_skipped"] = []
            return {"header": header, "rows": rows, "meta": meta,
                    "line_numbers": list(range(2, len(rows) + 2))}
        raise RuntimeError("json 输入不是记录数组，无法当表处理")

    raise RuntimeError(f"不支持的表扩展名: {ext}")


def write_csv(path: str, header: list, rows: list) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        for r in rows:
            w.writerow(r)
    return os.path.abspath(path)


def write_json(path: str, obj) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, default=str)
    return os.path.abspath(path)


def write_text(path: str, text: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return os.path.abspath(path)


# ---------------------------------------------------------------- 文本归一

SPACE_RE = re.compile(r"[\s\u00a0\u3000]+")
UNIT_SUFFIX_RE = re.compile(
    r"^(?P<num>[-+−]?\d[\d,，\s]*(?:\.[\d]+)?(?:[eE][-+]?\d+)?)\s*"
    r"(?P<unit>(?:mg|μg|µg|ug|ng|g|kg|mL|ml|L|dL|/|·|%|mol|mmol|μmol|day|d|h|s|MPa|kPa|Pa|℃|°C)"
    r"[A-Za-z0-9/·\.\-³³²]*)?$")


def strip_text(s: str) -> str:
    """去首尾空白（含全角/不换行空格）、压缩内部连续空白、NFKC 归一全角数字。"""
    if s is None:
        return ""
    t = unicodedata.normalize("NFKC", str(s))
    t = t.replace("\u00a0", " ").replace("\u3000", " ")
    t = SPACE_RE.sub(" ", t).strip()
    return t


def case_key(s: str) -> str:
    """比较用的键：大小写不敏感 + 空白归一（不动数值）。"""
    return strip_text(s).casefold()


PLAIN_NUM = re.compile(r"^[-+]?(?:\d+(?:\.\d*)?|\.\d+)$")
SCI_NUM = re.compile(r"^[-+]?(?:\d+(?:\.\d*)?|\.\d+)[eE][-+]?\d+$")
THOUSANDS = re.compile(r"^[-+]?\d{1,3}(?:[,， ]\d{3})+(?:\.\d+)?$")
DEC_COMMA = re.compile(r"^[-+]?\d+,\d+$")
NUM_UNIT = re.compile(r"^(?P<num>[-+]?(?:\d+(?:[.,]\d*)?|[.,]\d+))\s*(?P<unit>[A-Za-zµμ°%][\w/·\-\^³².]{0,14})$")


def parse_number(raw: str):
    """把单元格解析成 (Decimal|None, info)。info 记录单位后缀、千分位、科学计数、小数位。"""
    info = {"flags": [], "unit": None, "decimals": None}
    if raw is None:
        return None, info
    s = unicodedata.normalize("NFKC", str(raw)).replace("\u2212", "-").strip()
    if s == "":
        return None, info

    body, unit = s, None
    if not (PLAIN_NUM.match(s) or SCI_NUM.match(s) or THOUSANDS.match(s) or DEC_COMMA.match(s)):
        m = NUM_UNIT.match(s)
        if not m:
            return None, info
        body, unit = m.group("num"), m.group("unit")
        info["unit"] = unit
        info["flags"].append("unit_suffix")

    if THOUSANDS.match(body):
        body = re.sub(r"[,， ]", "", body)
        info["flags"].append("thousands_sep")
    elif DEC_COMMA.match(body):
        body = body.replace(",", ".")
        info["flags"].append("decimal_comma")
    if SCI_NUM.match(body):
        info["flags"].append("scientific")

    try:
        dec = Decimal(body)
    except InvalidOperation:
        return None, info
    if "." in body and not SCI_NUM.match(body):
        info["decimals"] = len(body.split(".", 1)[1])
    return dec, info


def fmt_number(dec: Decimal, decimals=None) -> str:
    """输出数值文本：给了小数位就按位补齐（保精度），否则输出最短等价形式，绝不写科学计数。"""
    if dec is None:
        return ""
    if decimals is not None:
        dec = dec.quantize(Decimal(1).scaleb(-decimals))
        return format(dec, "f")
    s = format(dec.normalize(), "f")
    return s


# ---------------------------------------------------------------- 四态缺失

DEFAULT_TOKENS = {
    "sentinel": ["-999", "-9999", "-9999.0", "-999.0", "-1e9"],
    "blank": ["", "NA", "N/A", "n/a", "null", "NULL", "NaN", "nan", "-", "--", "—", "无", "缺"],
    "nd": ["ND", "N.D.", "n.d.", "not detected", "未检测", "未测", "未检出"],
    "lod": ["<LOD", "<lod", "below lod", "低于检出限", "未检出(<LOD)"],
}
STATE_LABEL = {
    "true_zero": "真值0",
    "nd": "未检测(ND)",
    "lod": "低于检出限(<LOD)",
    "blank": "录入缺失(blank)",
    "sentinel": "哨兵/非法值",
    "text": "非数值文本",
}


def classify_cell(raw: str, tokens: dict | None = None, numeric_field: bool = True) -> tuple[str, Decimal | None, dict]:
    """返回 (状态, 数值, 解析信息)。状态 ∈ number/true_zero/nd/lod/blank/sentinel/text/empty。

    "empty" 只用于原本就为空且无 token 语义的列（例如文本列的空格）；数值列一律落到四态之一。
    """
    tk = DEFAULT_TOKENS if not tokens else {**DEFAULT_TOKENS, **tokens}
    s = strip_text(raw)
    if s == "":
        return "blank", None, {"flags": [], "unit": None, "decimals": None}

    low = s.casefold()
    if any(low == strip_text(t).casefold() for t in tk["sentinel"]):
        return "sentinel", None, {"flags": ["sentinel_token"], "unit": None, "decimals": None}
    if any(low == strip_text(t).casefold() for t in tk["nd"]):
        return "nd", None, {"flags": ["nd_token"], "unit": None, "decimals": None}
    if any(low == strip_text(t).casefold() for t in tk["lod"]) or s.startswith("<"):
        return "lod", None, {"flags": ["lod_token"], "unit": None, "decimals": None}
    if any(low == strip_text(t).casefold() for t in tk["blank"]):
        return "blank", None, {"flags": ["blank_token"], "unit": None, "decimals": None}

    dec, info = parse_number(s)
    if dec is None:
        return "text", None, info
    if dec in (Decimal("-999"), Decimal("-9999")) and "sentinel_token" not in info["flags"]:
        return "sentinel", None, {**info, "flags": info["flags"] + ["sentinel_numeric"]}
    if dec == 0:
        return "true_zero", dec, info
    return "number", dec, info


# ---------------------------------------------------------------- 稳健统计

def robust_stats(values: list[float]) -> dict:
    """中位数 + MAD 稳健尺度（不依赖正态假设；用于异常标记而非删除）。"""
    vals = [float(v) for v in values if v is not None]
    if len(vals) < 3:
        return {"n": len(vals), "median": None, "mad": None, "scale": None}
    med = float(median(vals))
    devs = [abs(v - med) for v in vals]
    mad = float(median(devs))
    scale = 1.4826 * mad if mad > 0 else None
    return {"n": len(vals), "median": med, "mad": mad, "scale": scale}


def robust_z(x: float, st: dict) -> float | None:
    if not st.get("scale"):
        return None
    return (float(x) - st["median"]) / st["scale"]


# ---------------------------------------------------------------- 单位换算

# 只登记"同一个量纲内、系数确定"的换算；跨量纲一律拒绝（避免静默错算）
UNIT_FACTORS = {
    # 质量浓度 → mg/L
    ("mg/L", "mg/L"): Decimal(1),
    ("µg/mL", "mg/L"): Decimal(1),      # 1 µg/mL = 1 mg/L
    ("μg/mL", "mg/L"): Decimal(1),
    ("ug/mL", "mg/L"): Decimal(1),
    ("ng/mL", "mg/L"): Decimal("0.001"),
    ("g/L", "mg/L"): Decimal(1000),
    ("kg/m3", "mg/L"): Decimal(1),      # 1 kg/m³ = 1 g/L = 1000 mg/L? 见 REFERENCE 说明
    # 质量分数
    ("%", "%"): Decimal(1),
    # 时间
    ("day", "day"): Decimal(1),
    ("d", "day"): Decimal(1),
    ("h", "day"): Decimal(1) / Decimal(24),
    ("week", "day"): Decimal(7),
    # 应力
    ("MPa", "MPa"): Decimal(1),
    ("kPa", "MPa"): Decimal("0.001"),
    ("Pa", "MPa"): Decimal("0.000001"),
}

# 上面 kg/m3→mg/L 容易误解：kg/m³ = 1000 g/m³ = 1 g/L = 1000 mg/L。
# 这里显式覆盖，避免沿用上面手写值造成 1000 倍误差（见 references/unit-conversion.md）。
UNIT_FACTORS[("kg/m3", "mg/L")] = Decimal(1000)


def unit_key(u: str) -> str:
    """单位比较键：统一微符号（μ/µ→u）、上标（³→3）、大小写与空格。

    例：`μg/mL`、`µg/mL`、`ug/mL` 都归一到 `ug/ml`；`kg/m³` → `kg/m3`。
    只用于查找已登记系数，不改变输出里展示的原始单位写法。
    """
    t = unicodedata.normalize("NFKC", strip_text(u))
    t = t.replace("μ", "u").replace("µ", "u").replace("³", "3").replace(" ", "")
    return t.casefold()


_UNIT_FACTORS_NORM: dict[tuple[str, str], Decimal] = {}
for (_s, _d), _f in UNIT_FACTORS.items():
    _UNIT_FACTORS_NORM[(unit_key(_s), unit_key(_d))] = _f


def unit_convert(value: Decimal, src_unit: str, dst_unit: str, decimals=None):
    """返回 (新值, 记录)。不可换算时返回 (None, {'status':'refused'})。"""
    key = (strip_text(src_unit), strip_text(dst_unit))
    if key[0] == "" or key[1] == "":
        return None, {"status": "unit_unknown", "src": key[0], "dst": key[1]}
    if key[0] == key[1] or unit_key(key[0]) == unit_key(key[1]):
        return value, {"status": "same_unit", "factor": "1", "src": key[0], "dst": key[1],
                       "inverse": "1"}
    factor = _UNIT_FACTORS_NORM.get((unit_key(key[0]), unit_key(key[1])))
    if factor is None:
        return None, {"status": "refused", "reason": "未登记换算关系（缺系数或跨量纲）",
                      "src": key[0], "dst": key[1]}
    new = value * factor
    if decimals is not None:
        new = new.quantize(Decimal(1).scaleb(-decimals))
    return new, {"status": "converted", "factor": str(factor), "src": key[0], "dst": key[1],
                 "inverse": str(Decimal(1) / factor)}


# ---------------------------------------------------------------- 日期/时间格式

DATE_RE = re.compile(
    r"^(?P<y>\d{4})[-/.](?P<m>\d{1,2})[-/.](?P<d>\d{1,2})"
    r"(?:[ T](?P<H>\d{1,2}):(?P<M>\d{2})(?::(?P<S>\d{2})(?:\.(?P<f>\d+))?)?)?"
    r"\s*(?P<tz>Z|[+-]\d{2}:?\d{2})?$")
CN_DATE_RE = re.compile(
    r"^(?P<y>\d{4})\s*年\s*(?P<m>\d{1,2})\s*月\s*(?P<d>\d{1,2})\s*日"
    r"(?:\s*(?P<H>\d{1,2}):(?P<M>\d{2})(?::(?P<S>\d{2}))?)?$")
AMBIG_DATE_RE = re.compile(r"^\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}(?:[ T].*)?$")


def normalize_datetime(raw: str):
    """把**无歧义**的日期/时间归一成 ISO 8601；有歧义或非法返回 (None, reason)。

    策略：
    * 只接受年在前（YYYY-MM-DD / YYYY/MM/DD / YYYY.MM.DD / 中文年月日）或 ISO 时间；
    * 不猜 DD/MM/YYYY 与 MM/DD/YYYY 谁在前 → 返回 ambiguous，保留原文；
    * 无时区就保持无时区（naive），**不假设时区**；带 Z / ±HH:MM 则保留并统一为 ±HH:MM。
    """
    s = strip_text(raw)
    if not s:
        return None, "empty"
    m = DATE_RE.match(s) or CN_DATE_RE.match(s)
    if not m:
        if AMBIG_DATE_RE.match(s):
            return None, "ambiguous_day_month_order"
        return None, "not_datetime"
    try:
        y, mo, d = int(m.group("y")), int(m.group("m")), int(m.group("d"))
        # 用标准库校验合法性（含闰年）
        import datetime as _dt
        _dt.date(y, mo, d)
        has_time = m.group("H") is not None
        out = f"{y:04d}-{mo:02d}-{d:02d}"
        if has_time:
            H, Mi = int(m.group("H")), int(m.group("M"))
            S = int(m.group("S")) if m.group("S") is not None else 0
            _dt.time(H, Mi, S)
            out += f"T{H:02d}:{Mi:02d}:{S:02d}"
            frac = m.groupdict().get("f")
            if frac:
                out += "." + frac
            tz = m.groupdict().get("tz")
            if tz:
                tz = tz.upper()
                if tz == "Z":
                    out += "+00:00"
                elif ":" not in tz:
                    out += tz[:3] + ":" + tz[3:]
                else:
                    out += tz
        return out, "ok"
    except (ValueError, OverflowError):
        return None, "invalid_calendar_date"


def looks_like_datetime(raw: str) -> bool:
    s = strip_text(raw)
    if not s:
        return False
    if DATE_RE.match(s) or CN_DATE_RE.match(s):
        return True
    return bool(AMBIG_DATE_RE.match(s))

"""mda_io -- 输入读取层（CSV / TSV / JSON / SQLite）。

设计约束：只依赖 Python 标准库（csv, json, sqlite3, hashlib, re）。
所有读取行为都必须留下证据：编码、分隔符、原始字节哈希、类型推断统计、
每一列的类型与强制转换失败数。任何读取失败抛 SourceError，由上层降级并如实登记，
绝不用空表或猜测值冒充成功。

字段命名约定（全包统一）：
  Column.raw_name   原始表头
  Column.name       规范化后的字段名（见 mda_schema.canonical_name）
  Column.kind       numeric | text | datetime | empty
  Column.unit       从表头括号/中缀里解析出的单位，未识别为 None
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import sqlite3
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# 自动发现只扫描"表格型"扩展名；.txt/.json 仅在被 case.json 显式声明时才读入，
# 避免把 README.txt / task 说明 / 数据字典 JSON 当成第二张数据表。
DATA_EXTS = {
    ".csv", ".tsv", ".dat", ".data", ".tab", ".jsonl",
    ".sqlite", ".sqlite3", ".db", ".xls", ".xlsx",
}
EXPLICIT_DATA_EXTS = DATA_EXTS | {".txt", ".json"}
SQLITE_EXTS = {".sqlite", ".sqlite3", ".db", ".sqlite3-journal"}

# 说明/元数据类文件名（自动发现与主表选择都跳过；显式声明的路径仍按声明读取）
_DOC_NAME_TOKENS = {
    "readme", "read", "license", "licence", "citation", "cite", "index", "names",
    "notes", "note", "metadata", "meta", "manifest", "dictionary", "codebook",
    "schema", "description", "about", "instruction", "instructions", "guide",
    "manual", "changelog", "task", "tasks", "prompt", "config", "settings",
}


def is_documentation_file(path: str) -> bool:
    """按文件名判断是否说明/元数据类文件（readme/task/notes/数据字典…）。"""
    base = os.path.basename(path or "").lower()
    ext = os.path.splitext(base)[1].lower()
    if ext in (".md", ".names", ".yaml", ".yml", ".toml", ".log", ".py", ".sh",
               ".rst", ".ini", ".cfg"):
        return True
    stem = os.path.splitext(base)[0]
    tokens = [t for t in re.split(r"[^0-9a-z\u4e00-\u9fff]+", stem) if t]
    if not tokens:
        return False
    return any(t in _DOC_NAME_TOKENS for t in tokens)

NA_TOKENS = {
    "", "na", "n/a", "n.a.", "nan", "null", "none", "nil", "missing",
    "-", "--", "?", "#n/a", "<na>", "未测", "无", "空", "n/a.",
}

# 编码尝试顺序：先无损 UTF-8，再 CJK 常见编码，最后 latin-1（永不失败，但打标记）
ENCODING_CHAIN = ("utf-8-sig", "utf-8", "gb18030", "big5", "cp1252", "latin-1")

NULL_TOKENS = {"null", "none", "nan", "na", "", "-"}


class SourceError(Exception):
    """输入层错误。kind 用于 result.json 的 anomalies[].type，二者必须一致。"""

    def __init__(self, kind: str, message: str, detail: Optional[dict] = None):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.detail = detail or {}

    def as_dict(self) -> dict:
        return {"type": self.kind, "message": self.message, "detail": self.detail}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def file_evidence(path: str) -> dict:
    """原始快照证据：路径、字节数、sha256、mtime。文件不存在也如实记录。"""
    ev = {"path": path, "exists": os.path.exists(path)}
    if not ev["exists"]:
        return ev
    try:
        ev["bytes"] = os.path.getsize(path)
        ev["sha256"] = sha256_file(path)
        ev["mtime"] = int(os.path.getmtime(path))
    except OSError as exc:  # 权限/占用
        ev["read_error"] = f"{type(exc).__name__}: {exc}"
    return ev


# --------------------------------------------------------------------------- #
# 数值解析
# --------------------------------------------------------------------------- #
_THOUSANDS = re.compile(r"^[+-]?\d{1,3}(,\d{3})+(\.\d+)?$")
_INT_RE = re.compile(r"^[+-]?\d+$")


def parse_number(text: Any) -> Tuple[Optional[float], str]:
    """把单元格文本解析成数字。

    返回 (value, status)，status ∈ {"ok", "na", "bad"}。
    不抛异常：解析失败是数据事实，由调用方计入 n_coerce_fail。
    """
    if text is None:
        return None, "na"
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        fv = float(text)
        if fv != fv or fv in (float("inf"), float("-inf")):
            return None, "bad"
        return fv, "ok"
    s = str(text).strip()
    if s.lower() in NA_TOKENS:
        return None, "na"
    s2 = s.replace("\u00a0", "").replace("\u2009", "").replace(" ", "")
    s2 = s2.replace("，", ",")           # 全角逗号
    if _THOUSANDS.match(s2):
        s2 = s2.replace(",", "")
    elif s2.count(",") == 1 and "." in s2:  # 欧洲小数逗号 1,5
        s2 = s2.replace(",", ".")
    # 去掉常见单位后缀（12.5 MPa / 30%）
    s3 = re.sub(r"(?<=[0-9])\s*(mpa|kg|g|mm|cm|m|d|day|days|%|°c)$", "", s2, flags=re.I)
    try:
        if _INT_RE.match(s3):
            return float(int(s3)), "ok"
        val = float(s3)
        if val != val or val in (float("inf"), float("-inf")):
            return None, "bad"
        return val, "ok"
    except ValueError:
        return None, "bad"


def looks_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and value.strip() == "":
        return True
    return False


# --------------------------------------------------------------------------- #
# 数据结构
# --------------------------------------------------------------------------- #
@dataclass
class Column:
    raw_name: str
    name: str
    kind: str = "text"
    unit: Optional[str] = None
    n_total: int = 0
    n_missing: int = 0
    n_coerce_fail: int = 0
    n_numeric_ok: int = 0
    n_distinct: int = 0
    examples: List[str] = field(default_factory=list)
    declared_type: Optional[str] = None

    @property
    def coerce_fail_rate(self) -> float:
        denom = self.n_total - self.n_missing
        return (self.n_coerce_fail / denom) if denom > 0 else 0.0

    def as_dict(self) -> dict:
        return {
            "raw_name": self.raw_name,
            "name": self.name,
            "kind": self.kind,
            "unit": self.unit,
            "n_total": self.n_total,
            "n_missing": self.n_missing,
            "missing_rate": round(self.n_missing / self.n_total, 6) if self.n_total else 0.0,
            "n_coerce_fail": self.n_coerce_fail,
            "n_numeric_ok": self.n_numeric_ok,
            "n_distinct": self.n_distinct,
            "examples": self.examples[:5],
        }


@dataclass
class Table:
    name: str
    path: Optional[str]
    source_kind: str                       # csv | tsv | json | sqlite
    columns: List[Column] = field(default_factory=list)
    rows: List[Dict[str, Any]] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    evidence: dict = field(default_factory=dict)
    encoding: Optional[str] = None
    delimiter: Optional[str] = None
    header_line_no: Optional[int] = None   # 1-based；前导注释行会记录
    skipped_preamble: int = 0
    sqlite_meta: dict = field(default_factory=dict)

    @property
    def n_rows(self) -> int:
        return len(self.rows)

    @property
    def n_cols(self) -> int:
        return len(self.columns)

    def names(self) -> List[str]:
        return [c.name for c in self.columns]

    def numeric_columns(self) -> List[str]:
        return [c.name for c in self.columns if c.kind == "numeric"]

    def text_columns(self) -> List[str]:
        return [c.name for c in self.columns if c.kind == "text"]

    def column(self, name: str) -> Optional[Column]:
        for c in self.columns:
            if c.name == name:
                return c
        return None

    def values(self, name: str) -> List[Any]:
        return [r.get(name) for r in self.rows]

    def summary(self) -> dict:
        return {
            "name": self.name,
            "source_kind": self.source_kind,
            "path": self.path,
            "encoding": self.encoding,
            "delimiter": self.delimiter,
            "header_line_no": self.header_line_no,
            "skipped_preamble": self.skipped_preamble,
            "n_rows": self.n_rows,
            "n_cols": self.n_cols,
            "columns": [c.as_dict() for c in self.columns],
            "notes": self.notes,
            "sqlite_meta": self.sqlite_meta,
        }


# --------------------------------------------------------------------------- #
# 编码 / 分隔符
# --------------------------------------------------------------------------- #
def decode_bytes(raw: bytes, path: str,
                 chain: Sequence[str] = ENCODING_CHAIN) -> Tuple[str, str, dict]:
    """按编码链解码，返回 (text, encoding_used, meta)。

    注意 latin-1 能把任意字节"解码成功"，所以解码成功不等于编码正确：
    解出来的文本如果含大量不可打印控制字符（>1%），说明这是一份二进制/错编码文件，
    继续尝试下一个编码，全部失败则抛 encoding_error —— 不用一屏乱码冒充数据。
    """
    errors = []
    for enc in chain:
        try:
            text = raw.decode(enc)
        except (UnicodeDecodeError, LookupError) as exc:
            errors.append({"encoding": enc, "error": str(exc)[:160]})
            continue
        ctrl = sum(1 for ch in text if ord(ch) < 32 and ch not in "\t\n\r")
        if text and ctrl / max(1, len(text)) > 0.01:
            errors.append({"encoding": enc,
                           "error": f"解码后不可打印字符占比 {ctrl / len(text):.1%}，判为编码不符"})
            continue
        meta = {"encoding_chain_tried": [e["encoding"] for e in errors] + [enc],
                "decode_errors": errors,
                "lossless_fallback": enc == "latin-1"}
        # 如果 utf-8 成功但含大量替换字符，仍接受（utf-8 是严格的，不会有替换符）
        return text, enc, meta
    raise SourceError("encoding_error",
                      f"所有候选编码均无法解码 {os.path.basename(path)}",
                      {"path": path, "attempts": errors})


def sniff_delimiter(sample_lines: Sequence[str]) -> Tuple[str, dict]:
    """在 , ; \\t | 之间按"首行出现次数最多且次行一致"的选择，并留下证据。"""
    candidates = [",", "\t", ";", "|"]
    scored = {}
    for d in candidates:
        counts = [line.count(d) for line in sample_lines[:5]]
        if not counts:
            continue
        non_zero = [c for c in counts if c > 0]
        if not non_zero:
            scored[d] = 0
            continue
        # 稳定 = 每行计数相同；不稳定要打折
        stable = len(set(non_zero)) == 1
        scored[d] = (max(counts) * (2 if stable else 1))
    best = max(candidates, key=lambda d: (scored.get(d, 0), -candidates.index(d)))
    if scored.get(best, 0) <= 0:
        best = ","
    return best, {"delimiter_scores": {repr(k): v for k, v in scored.items()}}


# --------------------------------------------------------------------------- #
# 表头与前导注释
# --------------------------------------------------------------------------- #
_HEADER_HINT = re.compile(r"[A-Za-z_\u4e00-\u9fff]")

# 已知 UCI 无表头快照的列名（仅当列数 + 数据画像同时吻合时启用，避免误命名普通无表头表）
UCI_IRIS_COLUMNS = ["sepal_length", "sepal_width", "petal_length", "petal_width", "species"]
UCI_WINE_COLUMNS = [
    "class", "alcohol", "malic_acid", "ash", "alcalinity_of_ash", "magnesium",
    "total_phenols", "flavanoids", "nonflavanoid_phenols", "proanthocyanins",
    "color_intensity", "hue", "od280_od315_of_diluted_wines", "proline",
]
UCI_CONCRETE_COLUMNS = [
    "cement", "blast_furnace_slag", "fly_ash", "water", "superplasticizer",
    "coarse_aggregate", "fine_aggregate", "age", "compressive_strength",
]
_CONCRETE_AGES = {1.0, 3.0, 7.0, 14.0, 28.0, 56.0, 90.0, 91.0, 100.0, 120.0,
                  180.0, 270.0, 360.0, 365.0}


def _csv_cells(line: str, delim: str) -> List[str]:
    try:
        return [str(c).strip() for c in next(csv.reader([line], delimiter=delim))]
    except Exception:
        return []


def _modal_width(rows: Sequence[Sequence[str]]) -> int:
    counts: Dict[int, int] = {}
    for r in rows:
        w = len(r)
        if w >= 2:
            counts[w] = counts.get(w, 0) + 1
    if not counts:
        return 0
    return max(counts, key=lambda k: (counts[k], -k))


def _numeric_counts(cells: Sequence[str]) -> Tuple[int, int]:
    non_empty = [c for c in cells if c is not None and str(c).strip() != ""]
    ok = 0
    for c in non_empty:
        _, status = parse_number(c)
        if status == "ok":
            ok += 1
    return ok, len(non_empty)


def _profile_iris(rows: Sequence[Sequence[str]]) -> bool:
    sample = rows[:400]
    if len(sample) < 10 or any(len(r) != 5 for r in sample[:50]):
        return False
    first4_ok = last_text = 0
    for r in sample:
        good = all(_numeric_counts([r[i]])[0] == 1 for i in range(4))
        if good:
            first4_ok += 1
        ok5, total5 = _numeric_counts([r[4]])
        if total5 == 1 and ok5 == 0:
            last_text += 1
    return first4_ok >= 0.9 * len(sample) and last_text >= 0.9 * len(sample)


def _profile_wine(rows: Sequence[Sequence[str]]) -> bool:
    sample = rows[:400]
    if len(sample) < 10 or any(len(r) != 14 for r in sample[:50]):
        return False
    ok_rows = 0
    cls = set()
    for r in sample:
        vals = []
        for cell in r:
            v, status = parse_number(cell)
            if status != "ok":
                break
            vals.append(v)
        if len(vals) == 14:
            ok_rows += 1
            cls.add(vals[0])
    return (ok_rows >= 0.95 * len(sample) and 2 <= len(cls) <= 3
            and all(abs(x - round(x)) < 1e-9 and 1 <= x <= 3 for x in cls))


def _profile_concrete(rows: Sequence[Sequence[str]], offset: int = 0) -> bool:
    sample = rows[:400]
    width = 9 + offset
    if len(sample) < 10 or any(len(r) != width for r in sample[:50]):
        return False
    ok_rows = strength_ok = 0
    ages = set()
    ids = set()
    for r in sample:
        vals = []
        for cell in r:
            v, status = parse_number(cell)
            if status != "ok":
                break
            vals.append(v)
        if len(vals) == width:
            ok_rows += 1
            ages.add(vals[7 + offset])
            if vals[8 + offset] > 0:
                strength_ok += 1
            if offset:
                ids.add(vals[0])
    if ok_rows < 0.95 * len(sample) or strength_ok < 0.9 * len(sample):
        return False
    if not ages or not ages <= _CONCRETE_AGES or len(ages) < 3:
        return False
    if offset:
        if len(ids) < 0.9 * ok_rows or any(x < 0 or abs(x - round(x)) > 1e-9 for x in ids):
            return False
    return True


def make_synthetic_header(width: int, rows: Sequence[Sequence[str]]) -> Tuple[List[str], str]:
    """为无表头文件生成列名：先按已知 UCI 数据画像匹配，否则 col_1..col_N。"""
    if width == 5 and _profile_iris(rows):
        return list(UCI_IRIS_COLUMNS), "known_uci_iris"
    if width == 14 and _profile_wine(rows):
        return list(UCI_WINE_COLUMNS), "known_uci_wine"
    if width == 9 and _profile_concrete(rows, 0):
        return list(UCI_CONCRETE_COLUMNS), "known_uci_concrete"
    if width == 10 and _profile_concrete(rows, 1):
        return ["sample_id"] + list(UCI_CONCRETE_COLUMNS), "known_uci_concrete_with_id"
    return [f"col_{i + 1}" for i in range(width)], "generic_headerless"


def detect_header(lines: Sequence[str]) -> dict:
    """定位表头：带表头 / 前导说明行 / 无表头 .data（合成列名，首行即数据）。

    判据：候选行按分隔符切出的字段数与后续数据行众数一致；若其中至少一半字段
    不是纯数字 -> 该行是表头；若字段数一致但以数字为主 -> 判为无表头，首行保留
    为数据行。单列表格等无法按宽度判定的情况沿用"首个非空行当表头"。
    """
    cands = [(idx, line) for idx, line in enumerate(lines[:30])
             if line.strip() and not line.lstrip().startswith("#")]
    if not cands:
        return {"header_index": None, "data_start": 0, "synthetic": True,
                "delimiter": ",", "width": 0, "source": "generic_headerless"}
    for pos, (idx, line) in enumerate(cands):
        window = [ln for _, ln in cands[pos:pos + 8]]
        try:
            delim, _ = sniff_delimiter(window)
        except Exception:
            delim = ","
        hdr = _csv_cells(line, delim)
        if len(hdr) < 2:
            continue
        rows = [_csv_cells(ln, delim) for ln in window[1:]]
        rows = [r for r in rows if any(c != "" for c in r)]
        if not rows:
            continue
        modal = _modal_width(rows)
        if modal and modal != len(hdr):
            continue  # 列数对不上：前导说明行
        non_numeric = 0
        for cell in hdr:
            if cell == "":
                continue
            _, status = parse_number(cell)
            if status != "ok":
                non_numeric += 1
        if non_numeric >= max(1, len(hdr) // 2):
            return {"header_index": idx, "data_start": idx + 1, "synthetic": False,
                    "delimiter": delim, "width": len(hdr), "source": "detected"}
        # 字段数与数据行一致但以数字为主：无表头，首行即数据（全部行保留）
        return {"header_index": None, "data_start": idx, "synthetic": True,
                "delimiter": delim, "width": len(hdr), "source": "auto"}
    first_idx = cands[0][0]
    return {"header_index": first_idx, "data_start": first_idx + 1,
            "synthetic": False, "delimiter": ",", "width": 0, "source": "fallback"}


def find_header_line(lines: Sequence[str]) -> int:
    """返回 0-based 表头行号；无表头（如 UCI .data 快照）返回 -1。

    带表头文件与前导注释的行为与旧版一致；无表头判定由 detect_header 完成。
    """
    det = detect_header(lines)
    if det.get("synthetic"):
        return -1
    return int(det.get("header_index") or 0)


# --------------------------------------------------------------------------- #
# 类型推断
# --------------------------------------------------------------------------- #
def infer_kind(raw_values: Sequence[Any], tolerance: float = 0.15) -> Tuple[str, dict]:
    """对一列做类型推断。

    返回 (kind, stats)。kind ∈ numeric | text | empty。
    tolerance：非空值里允许的可解析失败比例。超过阈值判为 text（并保留失败计数）。
    """
    total = len(raw_values)
    na = 0
    ok = 0
    bad_values = []
    for v in raw_values:
        val, status = parse_number(v)
        if status == "na":
            na += 1
        elif status == "ok":
            ok += 1
        else:
            bad_values.append(str(v)[:40])
    non_na = total - na
    if non_na == 0:
        return "empty", {"total": total, "na": na, "ok": 0, "bad": 0}
    bad = len(bad_values)
    if bad == 0:
        return "numeric", {"total": total, "na": na, "ok": ok, "bad": 0}
    if bad / non_na <= tolerance:
        return "numeric", {"total": total, "na": na, "ok": ok, "bad": bad,
                           "bad_examples": bad_values[:5]}
    return "text", {"total": total, "na": na, "ok": ok, "bad": bad,
                    "bad_examples": bad_values[:5]}


def build_columns(raw_header: Sequence[str], raw_rows: Sequence[Sequence[str]],
                  canon) -> Tuple[List[Column], List[Dict[str, Any]], List[dict]]:
    """由原始表头 + 原始字符串行 构建 Column 列表与解析后的行。

    canon: 名称规范化函数 (raw) -> (name, unit)。
    """
    columns: List[Column] = []
    issues: List[dict] = []
    if not raw_header:
        raise SourceError("empty_table", "表头为空，无法确定任何字段",
                          {"n_rows": len(raw_rows)})

    seen: Dict[str, int] = {}
    for pos, raw in enumerate(raw_header):
        name, unit = canon(raw)
        base_name = name
        if name in seen:
            k = seen.get(name, 1)
            while name in seen:
                k += 1
                name = f"{base_name}_{k}"
            seen[base_name] = k
            seen[name] = 1
            issues.append({"type": "duplicate_column_name", "raw_name": raw,
                           "renamed_to": name,
                           "message": f"字段名重复（{base_name}），已唯一化重命名为 {name}"})
        else:
            seen[name] = 1
        col = Column(raw_name=raw, name=name, unit=unit, n_total=len(raw_rows))
        columns.append(col)

    if len({c.name for c in columns}) != len(columns):
        raise SourceError("parse_error", "列名唯一化后仍有重复，已停止以避免静默覆盖",
                          {"header": list(raw_header)})

    # 逐列推断类型
    for idx, col in enumerate(columns):
        vals = [row[idx] if idx < len(row) else "" for row in raw_rows]
        kind, stats = infer_kind(vals)
        col.kind = kind
        col.n_missing = stats["na"]
        col.n_coerce_fail = stats.get("bad", 0)
        col.n_numeric_ok = stats.get("ok", 0)
        distinct = set()
        examples = []
        for v in vals:
            s = "" if v is None else str(v).strip()
            if s == "":
                continue
            if len(distinct) < 2000:
                distinct.add(s)
            if len(examples) < 5 and s not in examples:
                examples.append(s[:60])
        col.n_distinct = len(distinct)
        col.examples = examples
        # 只有"既有数字又有坏值"的混合列才算类型不符；纯分类文本列（ok=0）不报噪音
        if stats.get("bad", 0) and stats.get("ok", 0) > 0:
            issues.append({
                "type": "type_mismatch",
                "column": col.name,
                "raw_name": col.raw_name,
                "message": f"列 {col.raw_name} 有 {stats['bad']} 个非空值无法解析为数字"
                           f"（占比 {stats['bad'] / max(1, col.n_total - col.n_missing):.1%}）",
                "bad_examples": stats.get("bad_examples", []),
                "n_fail": stats["bad"],
            })

    # 解析行
    rows: List[Dict[str, Any]] = []
    for raw in raw_rows:
        rec: Dict[str, Any] = {}
        for idx, col in enumerate(columns):
            cell = raw[idx] if idx < len(raw) else ""
            if col.kind == "numeric":
                val, status = parse_number(cell)
                rec[col.name] = val if status == "ok" else None
            else:
                s = "" if cell is None else str(cell).strip()
                rec[col.name] = None if s.lower() in NA_TOKENS else s
        rows.append(rec)
    return columns, rows, issues


# --------------------------------------------------------------------------- #
# 读取器
# --------------------------------------------------------------------------- #
def read_delimited(path: str, name: Optional[str] = None, canon=None,
                   declared_header: Optional[Sequence[str]] = None,
                   forced_delimiter: Optional[str] = None) -> Table:
    """读取 CSV/TSV/TXT/DAT。自动编码、分隔符、前导注释。"""
    import mda_schema  # 局部导入避免循环

    canon = canon or mda_schema.canonical_name
    if not os.path.exists(path):
        raise SourceError("missing_input", f"输入文件不存在: {path}", {"path": path})
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except PermissionError as exc:
        raise SourceError("permission_denied", f"无读取权限: {path}",
                          {"path": path, "error": str(exc)})
    except OSError as exc:
        raise SourceError("missing_input", f"读取失败: {path}",
                          {"path": path, "error": str(exc)})

    if len(raw) == 0:
        raise SourceError("empty_table", f"文件为空（0 字节）: {os.path.basename(path)}",
                          {"path": path, "bytes": 0})

    text, encoding, enc_meta = decode_bytes(raw, path)
    lines = text.splitlines()
    if not lines:
        raise SourceError("empty_table", f"文件只有空行: {os.path.basename(path)}",
                          {"path": path, "bytes": len(raw)})

    # 表头定位：带表头 / 前导注释 / 无表头 .data（合成列名并保留全部数据行）
    declared_names: Optional[List[str]] = None
    hdr_idx: Optional[int] = None
    data_start = 0
    header_source = "detected"
    delim_hint: Optional[str] = None
    if isinstance(declared_header, (list, tuple)) and declared_header and \
            all(isinstance(x, str) for x in declared_header):
        declared_names = [str(x).strip() for x in declared_header]
        data_start = next((i for i, ln in enumerate(lines)
                           if ln.strip() and not ln.lstrip().startswith("#")), 0)
        header_source = "declared_names"
    elif declared_header is False:
        data_start = next((i for i, ln in enumerate(lines)
                           if ln.strip() and not ln.lstrip().startswith("#")), 0)
        header_source = "declared_headerless"
    elif declared_header is not None and not isinstance(declared_header, str):
        hdr_idx = next((i for i, ln in enumerate(lines)
                        if ln.strip() and not ln.lstrip().startswith("#")), 0)
        data_start = hdr_idx + 1
        header_source = "declared_headered"
    elif isinstance(declared_header, str) and declared_header.strip():
        declared_names = [x.strip() for x in declared_header.split(",") if x.strip()]
        data_start = next((i for i, ln in enumerate(lines)
                           if ln.strip() and not ln.lstrip().startswith("#")), 0)
        header_source = "declared_names"
    else:
        det = detect_header(lines)
        delim_hint = det.get("delimiter")
        if det.get("synthetic"):
            data_start = int(det.get("data_start") or 0)
            header_source = "synthetic"
        else:
            hdr_idx = int(det.get("header_index") or 0)
            data_start = hdr_idx + 1
            header_source = "detected"

    parse_start = hdr_idx if (hdr_idx is not None and not header_source.startswith(("declared_names", "declared_headerless"))) else data_start
    delim, delim_meta = sniff_delimiter(lines[parse_start:parse_start + 5])
    if delim_hint:
        delim = delim_hint
    if forced_delimiter:
        delim = forced_delimiter

    # 用 csv 模块解析（支持引号内换行）
    buf = io.StringIO("\n".join(lines[parse_start:]))
    try:
        records = list(csv.reader(buf, delimiter=delim))
    except csv.Error as exc:
        raise SourceError("parse_error", f"CSV 解析失败: {exc}",
                          {"path": path, "delimiter": delim, "encoding": encoding})

    if not records:
        raise SourceError("empty_table", f"没有可解析的行: {os.path.basename(path)}",
                          {"path": path})

    records = [r for r in records if any(str(c).strip() != "" for c in r)]
    if not records:
        raise SourceError("empty_table", f"没有可解析的行: {os.path.basename(path)}",
                          {"path": path})

    synthetic = False
    if header_source in ("synthetic", "declared_headerless"):
        synthetic = True
        width = max(2, len(records[0]))
        header, origin = make_synthetic_header(width, records[:400])
        header_source = origin
        body = records
    elif declared_names is not None:
        synthetic = True
        header = list(declared_names)
        body = records
        width = max([len(header)] + [len(r) for r in body[:200]])
        while len(header) < width:
            header.append(f"col_{len(header) + 1}")
    else:
        header = [str(c).strip() for c in records[0]]
        body = records[1:]

    # 去掉整行为空的记录与尾部全空列
    body = [r for r in body if any(str(c).strip() != "" for c in r)]
    while header and header[-1] == "":
        header.pop()
    body = [r[:len(header)] + [""] * max(0, len(header) - len(r)) for r in body]

    if not body:
        raise SourceError("empty_table",
                          f"表头之后没有数据行: {os.path.basename(path)}",
                          {"path": path, "n_header": len(header)})

    columns, rows, issues = build_columns(header, body, canon)
    table = Table(
        name=name or os.path.splitext(os.path.basename(path))[0],
        path=path,
        source_kind="tsv" if delim == "\t" else "csv",
        columns=columns,
        rows=rows,
        encoding=encoding,
        delimiter=delim,
        header_line_no=(hdr_idx + 1) if (hdr_idx is not None and not synthetic) else None,
        skipped_preamble=data_start if synthetic else (hdr_idx or 0),
        evidence=file_evidence(path),
    )
    table.notes.extend(
        [i["message"] for i in issues if i.get("message")]
    )
    table.evidence["read_issues"] = issues
    table.evidence["parse"] = {**enc_meta, **delim_meta}
    table.evidence["header"] = {
        "synthesized": synthetic,
        "source": header_source,
        "width": len(header),
        "header_line_no": table.header_line_no,
        "data_start_line": data_start + 1,
    }
    if synthetic:
        table.notes.append(
            f"未检测到表头行：已为 {len(header)} 列合成字段名（来源 {header_source}），"
            f"全部 {len(body)} 行数据保留（原始文件未改动）")
    if hdr_idx and not synthetic:
        table.notes.append(f"跳过 {hdr_idx} 行前导注释后定位表头（第 {hdr_idx + 1} 行）")
    if synthetic and data_start:
        table.notes.append(f"跳过 {data_start} 行前导说明后按无表头数据读取（第 {data_start + 1} 行起）")
    if encoding == "latin-1":
        table.notes.append("以 latin-1 兜底解码，非 ASCII 字符可能失真（已在编码链中记录）")
    return table


def read_json_rows(path: str, name: Optional[str] = None, canon=None) -> Table:
    """读取 JSON 数组/对象形式的表格数据。"""
    import mda_schema
    canon = canon or mda_schema.canonical_name
    if not os.path.exists(path):
        raise SourceError("missing_input", f"输入文件不存在: {path}", {"path": path})
    with open(path, "rb") as fh:
        raw = fh.read()
    if not raw.strip():
        raise SourceError("empty_table", f"JSON 文件为空: {os.path.basename(path)}",
                          {"path": path})
    ext = os.path.splitext(path)[1].lower()
    text = raw.decode("utf-8-sig")
    records = None
    if ext == ".jsonl":
        lines = [ln for ln in text.splitlines() if ln.strip()]
        try:
            records = [json.loads(ln) for ln in lines]
        except json.JSONDecodeError as exc:
            raise SourceError("parse_error", f"JSONL 解析失败: {exc}",
                              {"path": path, "error": str(exc)[:200]})
    else:
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as exc:
            # 扩展名不是 .jsonl 但内容逐行是 JSON（每行一个对象）时按 JSONL 读
            lines = [ln for ln in text.splitlines() if ln.strip()]
            if len(lines) > 1:
                try:
                    records = [json.loads(ln) for ln in lines]
                except json.JSONDecodeError:
                    raise SourceError("parse_error", f"JSON 解析失败: {exc}",
                                      {"path": path, "error": str(exc)[:200]})
            else:
                raise SourceError("parse_error", f"JSON 解析失败: {exc}",
                                  {"path": path, "error": str(exc)[:200]})
        if records is None:
            records = obj
            if isinstance(obj, dict):
                for key in ("rows", "data", "records", "items", "table"):
                    if isinstance(obj.get(key), list):
                        records = obj[key]
                        break
                else:
                    records = [obj]
    if not isinstance(records, list) or not records:
        raise SourceError("empty_table", "JSON 中没有记录数组", {"path": path})
    header: List[str] = []
    for rec in records:
        if isinstance(rec, dict):
            for k in rec:
                if k not in header:
                    header.append(str(k))
    if not header:
        raise SourceError("parse_error", "JSON 记录不是对象数组", {"path": path})
    body = [[("" if rec.get(h) is None else str(rec.get(h))) if isinstance(rec, dict) else ""
             for h in header] for rec in records]
    columns, rows, issues = build_columns(header, body, canon)
    table = Table(name=name or os.path.splitext(os.path.basename(path))[0],
                  path=path, source_kind="json", columns=columns, rows=rows,
                  encoding="utf-8", evidence=file_evidence(path))
    table.evidence["read_issues"] = issues
    table.notes.extend([i["message"] for i in issues if i.get("message")])
    return table


def sqlite_connect(path: str) -> sqlite3.Connection:
    """只读连接。失败分类：连接失败 / 权限不足。"""
    if not os.path.exists(path):
        raise SourceError("db_connect_failed", f"数据库文件不存在: {path}", {"path": path})
    try:
        uri = "file:" + path.replace("\\", "/") + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        conn.execute("SELECT 1").fetchone()
        return conn
    except sqlite3.OperationalError as exc:
        msg = str(exc).lower()
        kind = "permission_denied" if ("readonly" in msg or "permission" in msg
                                       or "unable to open" in msg) else "db_connect_failed"
        raise SourceError(kind, f"SQLite 连接失败: {exc}", {"path": path})
    except sqlite3.DatabaseError as exc:  # 不是数据库文件 / 文件损坏（OperationalError 的子类除外）
        raise SourceError("db_connect_failed",
                          f"不是可用的 SQLite 数据库（{type(exc).__name__}）: {exc}",
                          {"path": path})
    except sqlite3.Error as exc:
        raise SourceError("db_connect_failed", f"SQLite 连接失败: {exc}", {"path": path})


def sqlite_list_tables(path: str) -> List[dict]:
    conn = sqlite_connect(path)
    try:
        rows = conn.execute(
            "SELECT name, type FROM sqlite_master WHERE type IN ('table','view') "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        out = []
        for nm, typ in rows:
            try:
                cnt = conn.execute(f'SELECT COUNT(*) FROM "{nm}"').fetchone()[0]
            except sqlite3.Error:
                cnt = None
            out.append({"name": nm, "type": typ, "rows": cnt})
        return out
    finally:
        conn.close()


_SQLITE_META_TOKENS = {
    "notes", "note", "readme", "metadata", "meta", "description", "desc",
    "comment", "comments", "log", "logs", "changelog", "schema", "info",
    "about", "sqlite_sequence", "version",
}


def _sqlite_table_info(conn: sqlite3.Connection, t: dict, stem: str) -> dict:
    """给 SQLite 候选表打分：数值列数 ×10 + 行数 + 表名匹配，说明/元数据表降权。"""
    name = str(t.get("name") or "")
    rows = int(t.get("rows") or 0)
    low = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", name.lower()).strip("_")
    tokens = {x for x in low.split("_") if x}
    reasons: List[str] = []
    score = 0.0
    skipped = False
    if low in _SQLITE_META_TOKENS or (tokens & _SQLITE_META_TOKENS):
        skipped = True
        score -= 1000.0
        reasons.append("表名属于说明/元数据类（notes/readme/metadata 等），不作为主数据表")
    try:
        cols = conn.execute(f'PRAGMA table_info("{name}")').fetchall()
    except sqlite3.Error:
        cols = []
    n_cols = len(cols)
    n_numeric = 0
    if n_cols:
        try:
            sample = conn.execute(f'SELECT * FROM "{name}" LIMIT 100').fetchall()
        except sqlite3.Error:
            sample = []
        for idx in range(n_cols):
            vals = [rec[idx] for rec in sample]
            non_empty = [v for v in vals if v is not None and str(v).strip() != ""]
            if not non_empty:
                continue
            ok = sum(1 for v in non_empty if parse_number(v)[1] == "ok")
            if ok / len(non_empty) >= 0.6:
                n_numeric += 1
    score += n_numeric * 10.0
    if n_numeric:
        reasons.append(f"{n_numeric} 个数值列")
    score += min(max(rows, 0), 2000) * 0.05
    reasons.append(f"{rows} 行")
    if rows <= 0:
        score -= 200.0
        reasons.append("空表")
    if n_cols <= 2 and rows <= 5:
        score -= 50.0
        reasons.append("小型键值表，更像说明/元数据")
    stem_l = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", (stem or "").lower()).strip("_")
    if stem_l and (low == stem_l or low == stem_l.rstrip("s")
                   or stem_l in low or low in stem_l):
        score += 30.0
        reasons.append(f"表名与文件名 {stem} 匹配")
    if low in ("data", "main", "dataset", "table", "records", "observations", "samples"):
        score += 10.0
        reasons.append("通用数据表名")
    return {"name": name, "type": t.get("type", "table"), "rows": rows,
            "n_cols": n_cols, "numeric_cols": n_numeric,
            "score": round(score, 2), "reasons": reasons, "skipped": skipped}


def read_sqlite(path: str, table: Optional[str] = None, query: Optional[str] = None,
                name: Optional[str] = None, canon=None) -> Table:
    """读取 SQLite 表或查询结果。连接失败/权限不足都转成 SourceError。

    表选择优先级：显式 query > 显式 table > 自动评分（数值列数、行数、表名匹配；
    notes/readme/metadata 等说明表降权）。选择理由写入 sqlite_meta.table_selection。
    """
    import mda_schema
    canon = canon or mda_schema.canonical_name
    conn = sqlite_connect(path)
    try:
        tables = sqlite_list_tables(path)
        meta = {"tables": tables, "mode": "query" if query else "table"}
        selection: dict = {}
        if query:
            sql = query
            target = "query"
            selection = {"strategy": "explicit_query", "chosen": "query",
                         "reason": "case 显式提供了 SQL 查询，按查询结果读取"}
        else:
            if table is None:
                stem = os.path.splitext(os.path.basename(path))[0]
                infos = [_sqlite_table_info(conn, t, stem) for t in tables]
                usable = [i for i in infos if (i["rows"] or 0) > 0]
                ranked = [i for i in usable if not i["skipped"]] or usable
                if not ranked:
                    raise SourceError("empty_table",
                                      f"数据库 {os.path.basename(path)} 中没有非空表",
                                      {"path": path, "tables": tables})
                best = max(ranked, key=lambda i: (i["score"], i["rows"] or 0, i["name"]))
                table = best["name"]
                skipped_names = [i["name"] for i in infos if i["skipped"]]
                reason = (f"自动选表 {table}（得分 {best['score']}）："
                          + "；".join(best["reasons"]))
                if skipped_names:
                    reason += "；跳过说明/元数据表 " + ",".join(skipped_names)
                selection = {"strategy": "scored", "chosen": table,
                             "reason": reason, "candidates": infos}
            else:
                selection = {"strategy": "explicit_table", "chosen": table,
                             "reason": f"case 显式指定表名 {table}，优先于自动评分"}
            sql = f'SELECT * FROM "{table}"'
            target = table
        meta["target"] = target
        meta["table_selection"] = selection
        if selection.get("strategy") == "scored":
            meta["selection_reason"] = selection["reason"]
        try:
            cur = conn.execute(sql)
        except sqlite3.Error as exc:
            raise SourceError("db_query_failed", f"SQL 执行失败: {exc}",
                              {"path": path, "sql": sql[:300]})
        header = [d[0] for d in cur.description] if cur.description else []
        records = cur.fetchall()
        if not header:
            raise SourceError("empty_table", "查询没有返回列", {"path": path, "sql": sql[:300]})
        if not records:
            raise SourceError("empty_table", f"表 {target} 查询结果为 0 行",
                              {"path": path, "sql": sql[:300]})
        body = [[("" if v is None else str(v)) for v in rec] for rec in records]
        columns, rows, issues = build_columns(header, body, canon)
        # 用 SQLite 声明的类型作为 declared_type 参考
        try:
            declared = conn.execute(f'PRAGMA table_info("{target}")').fetchall()
            dmap = {r[1]: r[2] for r in declared}
            for col in columns:
                col.declared_type = dmap.get(col.raw_name)
        except sqlite3.Error:
            pass
        t = Table(name=name or (os.path.splitext(os.path.basename(path))[0] + ":" + str(target)),
                  path=path, source_kind="sqlite", columns=columns, rows=rows,
                  encoding="utf-8", evidence=file_evidence(path), sqlite_meta=meta)
        t.sqlite_meta["sql"] = sql[:1000]
        t.evidence["read_issues"] = issues
        t.notes.extend([i["message"] for i in issues if i.get("message")])
        if selection.get("strategy") == "scored":
            t.notes.append("SQLite " + selection["reason"])
        return t
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# 输入发现
# --------------------------------------------------------------------------- #
def discover_inputs(input_dir: str) -> List[str]:
    """递归列出候选数据文件（表格型扩展名；跳过隐藏/说明/元数据文件）。

    .txt/.json 不参与自动发现（避免 README/task/数据字典被当表）；若 case.json
    显式声明，仍可由 load_any 按扩展名读取。
    """
    found: List[str] = []
    if not os.path.isdir(input_dir):
        return found
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for fn in sorted(files):
            if fn.startswith("."):
                continue
            ext = os.path.splitext(fn)[1].lower()
            if ext in DATA_EXTS and not is_documentation_file(fn):
                found.append(os.path.join(root, fn))
    return found


def load_any(path: str, spec: Optional[dict] = None, canon=None) -> Table:
    """按扩展名分派读取器。spec 可携带 table/query/name/delimiter/header。"""
    spec = spec or {}
    ext = os.path.splitext(path)[1].lower()
    if ext in SQLITE_EXTS:
        return read_sqlite(path, table=spec.get("table"), query=spec.get("query"),
                           name=spec.get("name"), canon=canon)
    if ext in (".json", ".jsonl"):
        return read_json_rows(path, name=spec.get("name"), canon=canon)
    if ext in (".xls", ".xlsx"):
        raise SourceError(
            "unsupported_format",
            f"{os.path.basename(path)} 是 Excel 二进制格式，当前无 xlrd/openpyxl；"
            "请先转换为 CSV（pandas.to_csv）后重跑",
            {"path": path, "ext": ext})
    return read_delimited(path, name=spec.get("name"), canon=canon,
                          declared_header=spec.get("header"),
                          forced_delimiter=spec.get("delimiter"))

#!/usr/bin/env python3
"""viz_kit.py —— 科研绘图包的共用原语（只提供机制，不预设结论）。

本模块只做四件事，全部可被独立复算：

1. 读写与溯源：JSON 落盘统一 UTF-8 / LF / 无 BOM；文件与字节 sha256。
2. 字体字形覆盖（真·豆腐块检测）：对每个要画的字符串，逐字符查
   ``FT2Font.get_char_index``，返回**具体缺哪几个字符**；不靠"看起来还行"。
3. 色彩可辨性：sRGB→CIELab、ΔE76、三型色觉障碍（Machado 2009）模拟、
   灰度相对亮度。用**实际分配给各系列的颜色**算，不是用调色板名义值。
4. 核验器：每条检查必须带 measured（实测值），禁止"只有 bool 没有测量"的空断言。

依赖：标准库 + numpy（字体检查需要 matplotlib 的 ft2font，仅在调用时导入）。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import unicodedata

VERSION = "viz-kit/1.0"

# 可辨性阈值：**只有这一处定义**。调色板选择器（scripts/palette_select.py）
# 与核验脚本（scripts/viz_check.py 的 colourblind_distinct）都引用它，
# 所以"选出来的"和"验出来的"不会变成两套标准。
CVD_MIN_DELTA_E = 8.0      # 三型色觉障碍模拟后两两 CIELab ΔE76 的下限
GRAY_MIN_DL = 6.0          # 灰度相对亮度 |ΔL*| 的下限

# ------------------------------------------------------------------ 读写
def load_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def dump_json(path, data):
    """统一 LF、无 BOM、ensure_ascii=False。返回写入的 sha256。"""
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return sha256_text(text)


def dump_text(path, text):
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    if not text.endswith("\n"):
        text += "\n"
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return sha256_text(text)


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_text(s: str) -> str:
    return sha256_bytes(s.encode("utf-8"))


def sha256_file(path):
    try:
        with open(path, "rb") as f:
            return sha256_bytes(f.read())
    except Exception:
        return None


def file_bytes(path):
    try:
        return open(path, "rb").read()
    except Exception:
        return None


def now_iso():
    import datetime as _dt
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


# ------------------------------------------------------------------ 依赖体检
DEPENDENCIES = ("matplotlib", "numpy", "PIL")


def probe_deps():
    """探测第三方依赖，**不抛异常**：缺了就让上层如实降级并写进 uncertainty。"""
    avail, versions, errors = {}, {}, {}
    for mod in DEPENDENCIES:
        try:
            m = __import__(mod)
            avail[mod] = True
            versions[mod] = getattr(m, "__version__", None)
        except Exception as e:  # noqa: BLE001
            avail[mod] = False
            errors[mod] = f"{type(e).__name__}: {e}"[:160]
    return {"available": avail, "versions": versions, "errors": errors,
            "checked": list(DEPENDENCIES)}


def missing_deps(deps):
    return [k for k, ok in (deps.get("available") or {}).items() if not ok]


# ------------------------------------------------------------------ 合同
def norm_key(s):
    """列名/提示词归一：NFKC、小写、去掉空白与下划线/连字符/括号等分隔符。

    用于"任务文本点名了哪一列"的匹配：`petal_length` / `Petal Length` / `petal-length`
    归一到同一个键；不做翻译、不做同义词扩展（那由 viz_prep.NAME_ALIASES 有限表负责）。
    """
    s = unicodedata.normalize("NFKC", str(s or "")).lower()
    return re.sub(r"[\s_\-/\\()\[\]{}.,:;]+", "", s)


# 低基数编码分组列（例如 Wine 的 Class={1,2,3}、Iris 的 class 文本）：
# 它们可以当分组轴，但不该被当成连续测量量塞进 Pearson 相关矩阵或默认 y。
GROUP_NAME_RE = re.compile(
    r"(class|species|group|label|category|cultivar|variety|treatment|process|"
    r"site|batch|type|level|code|类别|种类|品种|物种|组别|分组|处理|批次|类型|等级)",
    re.I,
)


def is_group_encoded(col):
    """该列是否是"编码成分组标签的数值列"（可作分组轴，不作测量量）。"""
    if not isinstance(col, dict) or col.get("dtype") != "numeric":
        return False
    if col.get("role") != "ordinal":
        return False
    try:
        nu = int(col.get("n_unique") or 0)
    except Exception:
        nu = 0
    if nu <= 0 or nu > 4:
        return False
    return bool(GROUP_NAME_RE.search(str(col.get("name") or ""))) or nu <= 3


def case_id_of(case):
    """从 case.json 里取案例编号（兼容 case_id / caseId / caseID）。"""
    if not isinstance(case, dict):
        return None
    for k in ("case_id", "caseId", "caseID"):
        v = case.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


QUESTION_RE = re.compile(
    r"(caption|figure_note|note|explain|why\b|reason|rationale|summary|conclusion"
    r"|justify|recommend|comment|assessment|interpret)",
    re.I,
)
_FILENAME_RE = re.compile(
    r"^[\w.\-/\\ ]+\.(md|txt|json|jsonl|csv|tsv|pdf|tex|png|jpg|jpeg|svg|py|zip)$", re.I
)


def _contract_list_items(items):
    """列表写法：["caption", ...] 或 [{"name"/"field"/"key"/"id": ...}, ...]。"""
    out = []
    for it in items:
        if isinstance(it, str) and it.strip():
            out.append((it.strip(), True, None))
        elif isinstance(it, dict):
            name = None
            for k in ("name", "field", "key", "id", "column", "path"):
                if isinstance(it.get(k), str) and it[k].strip():
                    name = it[k].strip()
                    break
            if not name:
                continue
            req = it.get("required", True)
            out.append((name, bool(req), it.get("default")))
    return out


def _contract_dict_items(c):
    """映射写法 / JSON Schema / 嵌套字段，统一成 [(key, required, default)]。"""
    out = []
    # JSON Schema：{"type": "object", "properties": {...}, "required": [...]}
    if isinstance(c.get("properties"), dict):
        req = c.get("required")
        req_set = set(req) if isinstance(req, list) else None
        for key, spec in c["properties"].items():
            if isinstance(spec, dict):
                is_req = (key in req_set) if req_set is not None else bool(spec.get("required", True))
                if req_set is not None and spec.get("required") is False:
                    is_req = False
                out.append((str(key), bool(is_req), spec.get("default")))
                if isinstance(spec.get("properties"), dict):
                    sreq = spec.get("required")
                    sreq_set = set(sreq) if isinstance(sreq, list) else None
                    for sk, ss in spec["properties"].items():
                        sr = (sk in sreq_set) if sreq_set is not None else True
                        out.append((f"{key}.{sk}", bool(sr),
                                    ss.get("default") if isinstance(ss, dict) else None))
            else:
                out.append((str(key), True, None))
        return out
    # 包装写法：{"fields": [...]} / {"required_fields": [...]} / 嵌套 contract
    for wrap in ("output_contract", "contract", "output_spec", "result_contract",
                 "required_fields", "expected_fields"):
        if isinstance(c.get(wrap), (dict, list)):
            sub = _contract_any(c[wrap])
            if sub:
                return sub
    if isinstance(c.get("fields"), (dict, list)):
        sub = _contract_any(c["fields"])
        if sub:
            return sub
    for key, spec in c.items():
        if isinstance(spec, dict) and ("required" in spec or "default" in spec or "type" in spec):
            out.append((str(key), bool(spec.get("required", True)), spec.get("default")))
        elif isinstance(spec, dict) and isinstance(spec.get("properties"), dict):
            # 嵌套对象：保留父字段（值是一整个对象），再补上子字段的完整路径
            out.append((str(key), bool(spec.get("required", True)), spec.get("default")))
            req = spec.get("required")
            req_set = set(req) if isinstance(req, list) else None
            for sk, ss in spec["properties"].items():
                is_req = (sk in req_set) if req_set is not None else True
                out.append((f"{key}.{sk}", bool(is_req),
                            ss.get("default") if isinstance(ss, dict) else None))
        else:
            out.append((str(key), spec is None or bool(spec), spec))
    return out


def _contract_any(c):
    if isinstance(c, list):
        return _contract_list_items(c)
    if isinstance(c, dict):
        return _contract_dict_items(c)
    return []


def contract_items(case):
    """把各种合同写法统一成 [(key, required, default)]。

    支持：
    A) 映射写法：{"caption": null} / {"caption": "图注说明"}
    B) 规格写法：{"caption": {"required": true, "default": null, "type": "string"}}
    C) 列表写法：["case_id", "figure_paths", ...] / [{"name": ..., "required": ...}]
    D) JSON Schema：{"type": "object", "properties": {...}, "required": [...]}
    E) 嵌套写法：{"fields": ...} / 嵌套 properties（同时给出父字段与 `parent.child`）
    """
    if not isinstance(case, dict):
        return []
    c = None
    for k in ("output_contract", "contract", "output_spec", "result_contract",
              "required_fields", "expected_fields"):
        if case.get(k) is not None:
            c = case.get(k)
            break
    if c is None:
        return []
    return _contract_any(c)


def is_blank(v):
    if v is None:
        return True
    if isinstance(v, str):
        return not v.strip()
    if isinstance(v, (list, dict, tuple)):
        return len(v) == 0
    return False


def is_filename_like(v):
    return isinstance(v, str) and bool(_FILENAME_RE.match(v.strip()))


def norm_text(s):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(s or ""))).strip()


# ------------------------------------------------------------------ 核验器
class Verifier:
    """收集检查项。每条带 measured（实测值），防止"恒 pass 的空断言"。"""

    def __init__(self, hard=(), version=VERSION):
        self.hard = set(hard)
        self.items = []
        self.version = version

    def check(self, name, ok, detail="", measured=None, hard=None):
        is_hard = (name in self.hard) if hard is None else bool(hard)
        self.items.append({
            "check": name,
            "result": "pass" if ok else "fail",
            "hard": is_hard,
            "detail": str(detail)[:400],
            "measured": measured if measured is not None else {},
        })
        return bool(ok)

    def skip(self, name, reason, hard=None):
        is_hard = (name in self.hard) if hard is None else bool(hard)
        self.items.append({
            "check": name,
            "result": "skip",
            "hard": is_hard,
            "detail": str(reason)[:400],
            "measured": {"skipped": True, "reason": str(reason)[:200]},
        })
        return False

    def failed(self, only_hard=True):
        return [it for it in self.items
                if it["result"] == "fail" and (it["hard"] or not only_hard)]

    def advisories(self):
        """未通过但不阻断交付的检查（"画得不完美"），会被写进 warnings。"""
        return [it for it in self.items
                if it["result"] == "fail" and not it["hard"]]

    def counts(self):
        p = sum(1 for it in self.items if it["result"] == "pass")
        f = sum(1 for it in self.items if it["result"] == "fail")
        s = sum(1 for it in self.items if it["result"] == "skip")
        return p, f, s, len(self.items)

    def status(self):
        """blocked 只留给两类：真没产物 / 图在撒谎（见 viz_check.HARD 的注释）。

        - 有硬伤 → blocked
        - 只有 advisory（画得不完美）→ partial，照常交付并逐条写进 warnings
        - 都没有 → ok
        """
        if self.failed(only_hard=True):
            return "blocked"
        if self.failed(only_hard=False):
            return "partial"
        return "ok"

    def as_dict(self):
        p, f, s, n = self.counts()
        adv = self.advisories()
        return {
            "schema": "viz-verification/v1",
            "version": self.version,
            "checks_passed": p,
            "checks_failed": f,
            "checks_skipped": s,
            "checks_total": n,
            "failed_hard": [it["check"] for it in self.failed(only_hard=True)],
            "failed_soft": [it["check"] for it in adv],
            "advisories": [{"check": it["check"], "detail": it["detail"],
                            "measured": it.get("measured")} for it in adv],
            "items": self.items,
        }


# ------------------------------------------------------------------ 字体
# 阶梯：先中英通吃、再拉丁、最后必然存在的 DejaVu Sans。
FONT_LADDER = [
    "Noto Sans SC", "Source Han Sans SC", "Microsoft YaHei", "SimHei",
    "WenQuanYi Zen Hei", "WenQuanYi Micro Hei", "Droid Sans Fallback",
    "Arial Unicode MS", "DejaVu Sans",
]


def _font_files():
    """family -> 字体文件路径（取第一个）。"""
    try:
        from matplotlib import font_manager as fm
    except Exception:
        return {}
    out = {}
    for f in fm.fontManager.ttflist:
        out.setdefault(f.name, f.fname)
    return out


def _covers(path, chars):
    """返回缺字形字符列表（空格/控制符不算）。"""
    try:
        from matplotlib import ft2font
        face = ft2font.FT2Font(path)
        cmap = face.get_charmap()
    except Exception:
        return sorted(chars)
    missing = []
    for ch in chars:
        if ch in ("\n", "\t"):
            continue
        if ch.isspace():
            continue
        if cmap.get(ord(ch), 0) == 0:
            missing.append(ch)
    return sorted(set(missing))


def choose_font(required_texts, ladder=None):
    """挑一个能覆盖全部字符的字族；挑不出就返回缺字最少的那个并如实报缺。

    required_texts: 可迭代字符串（会被拼成字符集）
    """
    ladder = ladder or FONT_LADDER
    chars = set()
    for t in required_texts:
        chars.update(str(t or ""))
    has_nonascii = any(ord(c) > 127 for c in chars)
    files = _font_files()
    tried = []
    best = None
    for fam in ladder:
        path = files.get(fam)
        if not path:
            tried.append({"family": fam, "available": False})
            continue
        miss = _covers(path, chars)
        tried.append({"family": fam, "available": True, "missing": miss})
        if not miss:
            return {"family": fam, "file": path, "missing": [], "ok": True,
                    "has_nonascii": has_nonascii, "tried": tried,
                    "ladder": ladder}
        key = (len(miss),)
        if best is None or key < best[0]:
            best = (key, {"family": fam, "file": path, "missing": miss, "ok": False,
                          "has_nonascii": has_nonascii, "tried": tried,
                          "ladder": ladder})
    if best:
        return best[1]
    return {"family": None, "file": None, "missing": sorted(chars), "ok": False,
            "has_nonascii": has_nonascii, "tried": tried, "ladder": ladder}


def glyph_audit(texts, family, file):
    """逐条文本的字形审计：返回 [{text, missing}]（只列有缺的）。"""
    if not file:
        return [{"text": t, "missing": sorted(set(str(t or "")))} for t in texts if t]
    out = []
    for t in texts:
        miss = _covers(file, set(str(t or "")))
        if miss:
            out.append({"text": str(t)[:120], "missing": miss})
    return out


# ------------------------------------------------------------------ 颜色
def hex_to_rgb(h):
    h = str(h).strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        raise ValueError(f"bad hex: {h!r}")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def _lin(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _unlin(c):
    c = min(1.0, max(0.0, c))
    return 12.92 * c if c <= 0.0031308 else 1.055 * (c ** (1 / 2.4)) - 0.055


def rgb_to_lab(rgb):
    r, g, b = (_lin(c) for c in rgb)
    x = 0.4124564 * r + 0.3575761 * g + 0.1804375 * b
    y = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
    z = 0.0193339 * r + 0.1191920 * g + 0.9503041 * b
    xn, yn, zn = 0.95047, 1.0, 1.08883

    def f(t):
        return t ** (1 / 3) if t > 0.008856 else (7.787 * t + 16 / 116)

    fx, fy, fz = f(x / xn), f(y / yn), f(z / zn)
    return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))


def delta_e76(c1, c2):
    l1, l2 = rgb_to_lab(c1), rgb_to_lab(c2)
    return math.sqrt(sum((a - b) ** 2 for a, b in zip(l1, l2)))


# Machado et al. 2009, severity 1.0, 线性 RGB
CVD_MATRIX = {
    "protan": [[0.152286, 1.052583, -0.204868],
               [0.114503, 0.786281, 0.099216],
               [-0.003882, -0.048116, 1.051998]],
    "deutan": [[0.367322, 0.860646, -0.227968],
               [0.280085, 0.672501, 0.047413],
               [-0.011820, 0.042940, 0.968881]],
    "tritan": [[1.255528, -0.076749, -0.178779],
               [-0.078411, 0.930809, 0.147602],
               [0.004733, 0.691367, 0.303900]],
}


def simulate_cvd(rgb, kind):
    m = CVD_MATRIX[kind]
    lin = [_lin(c) for c in rgb]
    out = [sum(m[i][j] * lin[j] for j in range(3)) for i in range(3)]
    return tuple(_unlin(c) for c in out)


def gray_lstar(rgb):
    return rgb_to_lab(rgb)[0]


def cvd_report(colors):
    """colors: {series_label: '#rrggbb'} → 逐对最小可辨距离（正常/三型 CVD/灰度）。

    返回 {"pairs": [...], "min_delta_e": {...}, "min_gray_dl": float}
    """
    names = list(colors)
    rgbs = {n: hex_to_rgb(colors[n]) for n in names}
    pairs = []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = names[i], names[j]
            rec = {"a": a, "b": b,
                   "normal": round(delta_e76(rgbs[a], rgbs[b]), 2),
                   "gray_dl": round(abs(gray_lstar(rgbs[a]) - gray_lstar(rgbs[b])), 2)}
            for k in ("protan", "deutan", "tritan"):
                rec[k] = round(delta_e76(simulate_cvd(rgbs[a], k),
                                         simulate_cvd(rgbs[b], k)), 2)
            pairs.append(rec)
    mins = {}
    for k in ("normal", "protan", "deutan", "tritan", "gray_dl"):
        mins[k] = min((p[k] for p in pairs), default=None)
    return {"pairs": pairs, "min_delta_e": mins,
            "colors": {n: colors[n] for n in names}}


# ------------------------------------------------------------------ 几何
def bbox_iou(a, b):
    """a/b = (x0, y0, x1, y1)。返回 (iou, overlap_over_smaller)。"""
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    iw, ih = max(0.0, ix1 - ix0), max(0.0, iy1 - iy0)
    inter = iw * ih
    if inter <= 0:
        return 0.0, 0.0
    aa = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    bb = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    small = min(aa, bb) or 1e-9
    union = aa + bb - inter
    return inter / (union or 1e-9), inter / small


# ------------------------------------------------------------------ 文本体检
_REPEAT_PUNCT = re.compile(r"([^\w\s])\1{1,}")


def text_sanity(text):
    """抓四类"文字层全绿但图上看就是错的"问题。

    返回 [(kind, matched)]：
      replacement   U+FFFD（信息已丢）
      repeated_punct "• •" 之外的连写符号（例如 "••"、"---"）
      placeholder   None / nan / null / undefined / ?
      empty         该有内容却是空串
    """
    out = []
    s = str(text if text is not None else "")
    if "\ufffd" in s:
        out.append(("replacement", s[:80]))
    m = _REPEAT_PUNCT.search(s)
    if m:
        out.append(("repeated_punct", m.group(0)))
    if re.search(r"\b(nan|none|null|undefined|NaN|None)\b", s):
        out.append(("placeholder", s[:80]))
    if s.strip() in ("?", "??", "???"):
        out.append(("placeholder", s))
    if not s.strip():
        out.append(("empty", s))
    return out


NUM_RE = re.compile(r"(?<![\w.])[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def numbers_in(text):
    return [float(m.group(0)) for m in NUM_RE.finditer(str(text or ""))]


def number_traceable(val, ledger, rel=0.02, abs_=0.05):
    """val 是否能在 ledger（数值集合）里找到（相对/绝对容差）。"""
    for x in ledger:
        try:
            x = float(x)
        except Exception:
            continue
        if abs(x - val) <= max(abs_, rel * max(abs(x), abs(val))):
            return True
    return False


def except_guard(fn=None):
    """装饰器：把未捕获异常转成 {"status": "error"} 并返回 rc2 的形态由调用方决定。"""
    def wrap(*a, **kw):
        try:
            return fn(*a, **kw)
        except SystemExit:
            raise
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "error_type": type(e).__name__, "error": str(e)[:400]}
    return wrap


def emit(obj):
    """一行 JSON 到 stdout（便于上层用 last-json 解析）。"""
    import sys
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")


def fail_out(reason, detail="", code=2, **extra):
    """统一的降级出口：stdout 一行 JSON + 退出码。"""
    import sys
    payload = {"status": "blocked", "reason": reason, "detail": str(detail)[:400]}
    payload.update(extra)
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    raise SystemExit(code)

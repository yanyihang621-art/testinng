"""mda_schema -- 导入与字段对齐层。

职责（题面「数据导入与字段对齐」方向）：
1. 字段名规范化：原始表头 -> 稳定 slug + 从表头里抠出单位。
2. 别名/同义词归一：同一含义在不同来源里叫 strength / compressive_strength /
   抗压强度 / target，映射到同一语义键，并记录匹配方法与置信度。
3. 目标列与分组列的推断：给出候选与依据，不静默挑一个。
4. 跨表对齐：候选主键、行数、可连接性检查。
5. 字段字典（field dictionary）生成，供 references/field_dictionary.md 与
   result.json 的 field_dictionary 字段共用。

所有函数不修改输入，只返回带证据的结构。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

# --------------------------------------------------------------------------- #
# 单位
# --------------------------------------------------------------------------- #
# 表头里出现的单位写法 -> 规范单位
UNIT_PATTERNS = [
    (re.compile(r"mpa|megapascal", re.I), "MPa"),
    (re.compile(r"kg\s*(?:in|per|/)\s*(?:a\s*)?m\s*\^?\s*3|kg/m3|kg/m\^3", re.I), "kg/m^3"),
    (re.compile(r"\((?:day|days|d)\)|（天）", re.I), "day"),
    (re.compile(r"%"), "percent"),
    (re.compile(r"°c|℃|degc", re.I), "degC"),
    (re.compile(r"\bmm\b", re.I), "mm"),
    (re.compile(r"\bcm\b", re.I), "cm"),
    (re.compile(r"\bkg\b", re.I), "kg"),
    (re.compile(r"\bg\b"), "g"),
    (re.compile(r"\bml\b", re.I), "mL"),
    (re.compile(r"\bl\b"), "L"),
]

# 允许的单位换算（只在 case 明确要求目标单位时才应用，绝不静默换算）
UNIT_CONVERSIONS = {
    ("kg", "g"): 1000.0,
    ("g", "kg"): 0.001,
    ("MPa", "kPa"): 1000.0,
    ("kPa", "MPa"): 0.001,
    ("cm", "mm"): 10.0,
    ("mm", "cm"): 0.1,
    ("L", "mL"): 1000.0,
    ("percent", "fraction"): 0.01,
}


def extract_unit(raw_name: str) -> Optional[str]:
    for pat, unit in UNIT_PATTERNS:
        if pat.search(raw_name or ""):
            return unit
    return None


# --------------------------------------------------------------------------- #
# 名称规范化
# --------------------------------------------------------------------------- #
_NON_SLUG = re.compile(r"[^0-9a-zA-Z\u4e00-\u9fff]+")
_PAREN = re.compile(r"\([^)]*\)|（[^）]*）")


def normalize_key(name: str) -> str:
    """用于比较的键：小写、去括号内容、去标点、下划线归一。"""
    s = (name or "").strip().lower()
    s = _PAREN.sub(" ", s)
    s = _NON_SLUG.sub("_", s).strip("_")
    return s


def canonical_name(raw_name: str) -> Tuple[str, Optional[str]]:
    """原始表头 -> (字段 slug, 单位)。幂等：对已规范化名字再调用不改变结果。"""
    raw = (raw_name or "").strip().strip('"').strip("'")
    unit = extract_unit(raw)
    # 去掉括号里的单位与 "component N" 噪音，但保留有意义的括号内容
    s = _PAREN.sub(" ", raw)
    s = re.sub(r"\bcomponent\s*\d+\b", " ", s, flags=re.I)
    s = re.sub(r"\bkg\s*in\s*a\s*m\^?3\s*mixture\b", " ", s, flags=re.I)
    s = re.sub(r"\bper\b", " ", s, flags=re.I)
    s = _NON_SLUG.sub("_", s).strip("_").lower()
    if not s:
        s = "col"
    # 常见后缀噪音
    for junk in ("_in_a_m_3_mixture", "_mixture", "_megapascals", "_day"):
        if s.endswith(junk):
            s = s[: -len(junk)]
    if not s:
        s = "col"
    return s, unit


# --------------------------------------------------------------------------- #
# 语义同义词
# --------------------------------------------------------------------------- #
# 语义键 -> 归一化别名集合（比较前先 normalize_key）
SYNONYMS: Dict[str, Tuple[str, ...]] = {
    "target": ("target", "label", "y", "response", "outcome", "结果", "目标", "标签"),
    "compressive_strength": (
        "compressive_strength", "concrete_compressive_strength", "strength",
        "concrete_strength", "compressive strength", "concrete compressive strength",
        "抗压强度", "强度", "抗压",
    ),
    "cement": ("cement", "水泥"),
    "slag": ("blast_furnace_slag", "slag", "blast furnace slag", "矿渣", "高炉矿渣"),
    "fly_ash": ("fly_ash", "flyash", "fly ash", "粉煤灰"),
    "water": ("water", "水"),
    "superplasticizer": ("superplasticizer", "super_plasticizer", "super plasticizer", "减水剂"),
    "coarse_aggregate": ("coarse_aggregate", "coarse aggregate", "粗骨料"),
    "fine_aggregate": ("fine_aggregate", "fine aggregate", "细骨料"),
    "age": ("age", "龄期", "养护龄期", "年龄"),
    "species": ("species", "class", "classes", "variety", "cultivar", "cultivars",
                "cultivar_class", "品种", "类别", "类别标签", "种", "物种", "栽培品种", "酒类"),
    "cultivar_class": ("class", "classes", "class_label", "wine_class", "cultivar",
                       "cultivars", "酒类", "栽培品种"),
    "sepal_length": ("sepal_length", "sepal_length_cm", "sepal length",
                     "sepal length cm", "花萼长度", "萼片长度", "花萼长"),
    "sepal_width": ("sepal_width", "sepal_width_cm", "sepal width",
                    "sepal width cm", "花萼宽度", "萼片宽度", "花萼宽"),
    "petal_length": ("petal_length", "petal_length_cm", "petal length",
                     "petal length cm", "花瓣长度", "花瓣长"),
    "petal_width": ("petal_width", "petal_width_cm", "petal width",
                    "petal width cm", "花瓣宽度", "花瓣宽"),
    "alcohol": ("alcohol", "乙醇", "酒精度", "酒精", "酒精含量"),
    "malic_acid": ("malic_acid", "malic acid", "苹果酸"),
    "ash": ("ash", "灰分"),
    "alcalinity_of_ash": ("alcalinity_of_ash", "alcalinity", "alcalinity of ash", "灰分碱度"),
    "magnesium": ("magnesium", "镁"),
    "total_phenols": ("total_phenols", "phenols", "total phenols", "总酚"),
    "flavanoids": ("flavanoids", "flavanoid", "黄酮类", "类黄酮", "黄酮"),
    "nonflavanoid_phenols": ("nonflavanoid_phenols", "nonflavanoid phenols", "非黄酮类酚"),
    "proanthocyanins": ("proanthocyanins", "proanthocyanin", "原花青素"),
    "color_intensity": ("color_intensity", "color intensity", "色泽强度", "颜色强度"),
    "hue": ("hue", "色调"),
    "od280_od315": ("od280_od315_of_diluted_wines", "od280_od315", "od280 od315",
                    "od280/od315", "稀释酒吸光度"),
    "proline": ("proline", "脯氨酸"),
    "sample_id": ("sample_id", "id", "no", "index", "序号", "样本编号", "样本号"),
}

_ALIAS_TO_SEMANTIC: Dict[str, str] = {}
for _sem, _aliases in SYNONYMS.items():
    for _a in _aliases:
        _ALIAS_TO_SEMANTIC.setdefault(_a, _sem)
    _ALIAS_TO_SEMANTIC.setdefault(_sem, _sem)


def semantic_key(name: str) -> Optional[str]:
    """把字段名映射到语义键；映射不上返回 None（表示"未识别字段"，如实登记）。"""
    key = normalize_key(name)
    if key in _ALIAS_TO_SEMANTIC:
        return _ALIAS_TO_SEMANTIC[key]
    # 结尾匹配：xxx_compressive_strength
    for alias, sem in _ALIAS_TO_SEMANTIC.items():
        if len(alias) >= 4 and (key.endswith("_" + alias) or key.startswith(alias + "_")):
            return sem
    return None


def alias_candidates(name: str) -> List[str]:
    sem = semantic_key(name)
    if sem is None:
        return []
    return list(SYNONYMS.get(sem, ()))


# --------------------------------------------------------------------------- #
# 目标列 / 分组列推断
# --------------------------------------------------------------------------- #
TARGET_HINTS = ("target", "label", "y", "response", "outcome", "结果", "目标",
                "strength", "强度", "class")
NON_TARGET_HINTS = ("id", "index", "no", "序号", "key")
_IDENTIFIER_NAMES = {"id", "sample_id", "key", "index", "no", "code", "序号", "编号",
                     "样本", "样本号", "样本编号", "实验号", "记录号"}
_GROUP_NAME_TOKENS = {
    "class", "classes", "species", "cultivar", "cultivars", "variety", "varieties",
    "category", "categories", "label", "labels", "group", "groups", "cluster",
    "clusters", "grade", "type", "code", "编码", "类别", "分组", "组别", "品种",
    "物种", "分类", "标签",
}
_GROUP_HINT_RE = re.compile(
    r"(?<![a-z0-9])(across|by|group|groups|grouped|grouping|between|among|within|"
    r"compare|comparison|difference|differences|split|stratified)(?![a-z0-9])", re.I)
_GROUP_HINT_ZH = ("分组", "组间", "按", "组别", "类别", "品种", "各组", "比较", "差异", "分层")


def _hint_hit(name_low: str, hint: str) -> bool:
    """关键词命中：短词（≤2 字符，如 y / no / id）要求整词或下划线后缀，
    避免 "intensity" 里的 y 或 "nonflavanoid" 里的 no 误命中。"""
    if len(hint) <= 2:
        return (name_low == hint or name_low.endswith("_" + hint)
                or name_low.startswith(hint + "_") or f"_{hint}_" in name_low)
    return hint in name_low


def _norm_phrase(text: str) -> str:
    """任务文本/列名的匹配归一化：小写，空格/下划线/连字符/标点统一为单空格。"""
    s = (text or "").lower()
    s = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def column_match_terms(col: Any) -> List[str]:
    """字段名的匹配候选：原名、去下划线、去括号单位，以及同义词/中文别名。"""
    terms: List[str] = []
    seen = set()

    def add(x: Any) -> None:
        p = _norm_phrase(str(x or ""))
        if p and p not in seen:
            seen.add(p)
            terms.append(p)

    name = getattr(col, "name", "") or ""
    raw_name = getattr(col, "raw_name", "") or ""
    for base in (name, raw_name):
        if not base:
            continue
        add(base)
        add(str(base).replace("_", " "))
        add(re.sub(r"\([^)]*\)|（[^）]*）", " ", str(base)))
    nk = normalize_key(name)
    sem_keys = set()
    if nk:
        for syn, aliases in SYNONYMS.items():
            if nk == syn or any(normalize_key(a) == nk for a in aliases):
                sem_keys.add(syn)
    for sk in sem_keys:
        for alias in SYNONYMS.get(sk, ()):
            add(alias)
            add(str(alias).replace("_", " "))
    return terms


def _find_term_span(norm_text: str, term: str) -> Optional[Tuple[int, int]]:
    """在归一化 task 文本里定位候选短语；中文 ≥2 字按子串，英文按整词边界。"""
    if not term:
        return None
    if re.search(r"[\u4e00-\u9fff]", term):
        if len(term) < 2:
            return None
        pos = norm_text.find(term)
        return (pos, pos + len(term)) if pos >= 0 else None
    if len(term) < 3:
        return None
    pat = r"(?<![a-z0-9])" + re.escape(term) + r"s?(?![a-z0-9])"
    m = re.search(pat, norm_text)
    return (m.start(), m.end()) if m else None


def focus_columns(task_text: str, table) -> List[str]:
    """从 task.md 正文里识别"题目点名要分析的列"，按首次出现位置返回。

    支持：列名原样（petal_length）、自然语言写法（petal length / compressive
    strength）、大小写与空格/下划线差异、中文别名（花瓣长度 / 抗压强度 / 物种 /
    类别）与数值编码分组名（class / cultivar）。只返回确实存在于表里的列。
    """
    if not task_text:
        return []
    norm = _norm_phrase(task_text)
    if not norm:
        return []
    hits = []
    for order, c in enumerate(table.columns):
        best: Optional[Tuple[int, int]] = None
        for term in column_match_terms(c):
            span = _find_term_span(norm, term)
            if span is not None and (best is None or span[0] < best[0]):
                best = span
        if best is not None:
            hits.append((best[0], order, c.name))
    hits.sort()
    return [name for _, _, name in hits]


def _is_group_like_column(col: Any) -> bool:
    """class / species / cultivar / 类别 / 分组 等像类别标签的列。"""
    low = (getattr(col, "name", "") or "").lower()
    tokens = set(t for t in re.split(r"[^0-9a-z\u4e00-\u9fff]+", low) if t)
    if tokens & _GROUP_NAME_TOKENS:
        return True
    if low.endswith(("_class", "_classes", "_label", "_group", "_category",
                     "_cluster", "_code", "_grade")):
        return True
    sem = semantic_key(low) or semantic_key(getattr(col, "raw_name", "") or "")
    return sem in ("species", "cultivar_class")


def _looks_like_identifier(name: str) -> bool:
    low = (name or "").strip().lower()
    if low in _IDENTIFIER_NAMES:
        return True
    return low.endswith(("_id", "_no")) or low.startswith("id_")


def _task_mentions_grouping(task_text: str) -> bool:
    if not task_text:
        return False
    norm = _norm_phrase(task_text)
    if _GROUP_HINT_RE.search(norm):
        return True
    return any(w in norm for w in _GROUP_HINT_ZH)


def _mentioned_as_group(task_norm: str, col: Any) -> bool:
    """任务文本是否用 across/by/group/按…分组 等措辞点名该列为分组。"""
    if not task_norm:
        return False
    for term in column_match_terms(col):
        if re.search(r"[\u4e00-\u9fff]", term):
            for pat in (f"按{term}", f"按 {term}", f"{term}分组", f"{term} 分组",
                        f"{term}组", f"以{term}", f"{term}类别", f"{term} 类别"):
                if pat in task_norm:
                    return True
        else:
            esc = re.escape(term)
            if re.search(r"(?<![a-z0-9])(?:by|across|within|between|among|group by|"
                         r"grouped by)\s+" + esc + r"s?(?![a-z0-9])", task_norm):
                return True
            if re.search(r"按\s*" + esc + r"s?(?![a-z0-9])", task_norm):
                return True
            if re.search(r"(?<![a-z0-9])" + esc + r"s?\s*(?:分组|组)", task_norm):
                return True
            if re.search(r"(?<![a-z0-9])" + esc + r"s?\s+(?:group|groups|grouping|"
                         r"band|bands|bins?)(?![a-z0-9])", task_norm):
                return True
    return False


def resolve_column(table, name: Optional[str]):
    """把 case/task 里的列名解析到实际 Column（精确→大小写→slug→唯一语义键）。"""
    if name is None or not str(name).strip():
        return None
    raw = str(name).strip()
    col = table.column(raw)
    if col is not None:
        return col
    low = raw.lower()
    for c in table.columns:
        if (c.name or "").lower() == low or (c.raw_name or "").lower() == low:
            return c
    nk = normalize_key(raw)
    for c in table.columns:
        if normalize_key(c.name) == nk or normalize_key(c.raw_name or "") == nk:
            return c
    sem = semantic_key(raw)
    if sem:
        hits = [c for c in table.columns if semantic_key(c.name) == sem]
        if len(hits) == 1:
            return hits[0]
    return None


def rank_target_candidates(columns: Sequence[Any],
                           declared: Optional[Sequence[str]] = None) -> List[dict]:
    """给每一列一个"可能作为分析目标"的分数与理由（不选，只排序）。"""
    declared_set = set(declared or [])
    out = []
    for idx, col in enumerate(columns):
        name = getattr(col, "name", str(col))
        kind = getattr(col, "kind", "text")
        score = 0.0
        why: List[str] = []
        low = name.lower()
        if name in declared_set:
            score += 60
            why.append("case 显式声明")
        if any(_hint_hit(low, h) for h in TARGET_HINTS) and \
                not any(_hint_hit(low, n) for n in NON_TARGET_HINTS):
            score += 25
            why.append("字段名含目标类关键词")
        if any(_hint_hit(low, n) for n in NON_TARGET_HINTS):
            score -= 40
            why.append("疑似标识列")
        if _is_group_like_column(col):
            score -= 25
            why.append("疑似分组/类别标签列（默认不作目标）")
        if kind == "numeric":
            score += 8
            why.append("数值型")
        if getattr(col, "n_distinct", 0) and getattr(col, "n_total", 1):
            if getattr(col, "n_distinct", 0) <= 2:
                score -= 6
                why.append("取值过少，更像类别标签")
        score += idx * 0.05  # 数据表习惯：目标列常在右侧
        out.append({"column": name, "score": round(score, 3), "reasons": why,
                    "kind": kind})
    out.sort(key=lambda d: (-d["score"], d["column"]))
    return out


def rank_group_candidates(columns: Sequence[Any],
                          declared: Optional[Sequence[str]] = None) -> List[dict]:
    declared_set = set(declared or [])
    out = []
    for col in columns:
        name = getattr(col, "name", str(col))
        kind = getattr(col, "kind", "text")
        nd = getattr(col, "n_distinct", 0)
        score = 0.0
        why: List[str] = []
        if name in declared_set:
            score += 60
            why.append("case 显式声明")
        if kind == "text":
            score += 20
            why.append("类别型")
        if 2 <= nd <= 12:
            score += 12
            why.append(f"{nd} 个水平，适合分组")
        elif nd > 12:
            score -= 15
            why.append(f"{nd} 个水平，分组过碎")
        if nd <= 1:
            score -= 30
            why.append("只有一个水平，无法分组")
        if kind == "numeric" and 2 <= nd <= 12:
            if _is_group_like_column(col):
                score += 22
                why.append("低基数数值编码类别列（如 class=1/2/3），可作分组")
            else:
                score += 4
                why.append("低基数数值列（需任务 across/by/group 明确要求才作分组）")
        if any(n in name.lower() for n in NON_TARGET_HINTS):
            score -= 25
            why.append("疑似标识列")
        out.append({"column": name, "score": round(score, 3), "reasons": why,
                    "kind": kind, "n_levels": nd})
    out.sort(key=lambda d: (-d["score"], d["column"]))
    return out


# --------------------------------------------------------------------------- #
# 跨表对齐
# --------------------------------------------------------------------------- #
def reconcile_tables(tables: Sequence[Any]) -> dict:
    """多表/多来源的字段对齐证据。

    - 同名规范化字段：直接对齐，方法 exact
    - 语义键相同的不同名：别名对齐，方法 synonym
    - 只在单表出现的字段：登记为局部字段
    - 候选主键：跨表都出现且近唯一
    """
    if not tables:
        return {"tables": [], "aligned_fields": [], "local_only": [],
                "candidate_joins": [], "notes": ["没有可对齐的表"]}

    per_table: Dict[str, List[Any]] = {t.name: list(t.columns) for t in tables}
    all_names: Dict[str, List[str]] = {}
    for tname, cols in per_table.items():
        for c in cols:
            all_names.setdefault(c.name, []).append(tname)

    aligned = []
    for name, owners in sorted(all_names.items()):
        if len(owners) > 1:
            aligned.append({
                "field": name,
                "tables": owners,
                "method": "exact_normalized_name",
                "confidence": 1.0,
                "semantic_key": semantic_key(name),
            })

    local_only = []
    for tname, cols in per_table.items():
        for c in cols:
            if len(all_names.get(c.name, [])) == 1:
                local_only.append({"field": c.name, "table": tname,
                                   "semantic_key": semantic_key(c.name)})

    # 别名对齐：不同表里语义键相同但名字不同
    by_sem: Dict[str, List[dict]] = {}
    for tname, cols in per_table.items():
        for c in cols:
            sem = semantic_key(c.name)
            if sem:
                by_sem.setdefault(sem, []).append({"table": tname, "field": c.name})
    for sem, hits in sorted(by_sem.items()):
        distinct_fields = {h["field"] for h in hits}
        if len(distinct_fields) > 1:
            aligned.append({
                "field": sorted(distinct_fields)[0],
                "tables": sorted({h["table"] for h in hits}),
                "method": "semantic_alias",
                "confidence": 0.85,
                "semantic_key": sem,
                "variants": sorted(hits, key=lambda h: (h["table"], h["field"])),
            })

    # 候选主键
    joins = []
    for tname, cols in per_table.items():
        for c in cols:
            if c.n_total and c.n_distinct / max(1, c.n_total) > 0.95:
                if any(k in c.name.lower() for k in ("id", "key", "no", "index", "序号")):
                    joins.append({"table": tname, "key": c.name,
                                  "uniqueness": round(c.n_distinct / max(1, c.n_total), 4),
                                  "rows": c.n_total})
    notes = []
    if len(tables) > 1 and not joins:
        notes.append("多表但未找到高唯一性主键；跨表比对只能按语义字段，不能按行连接")
    return {"tables": [t.name for t in tables], "aligned_fields": aligned,
            "local_only": local_only[:200], "candidate_joins": joins, "notes": notes}


# --------------------------------------------------------------------------- #
# 字段字典
# --------------------------------------------------------------------------- #
def build_field_dictionary(table, table_role: str = "primary") -> List[dict]:
    """字段字典：语义、类型、取值范围、来源、缺失、单位、示例。"""
    out = []
    for c in table.columns:
        vals = None
        if c.kind == "numeric":
            dec = [r.get(c.name) for r in table.rows]
            dec = [v for v in dec if isinstance(v, (int, float))]
            if dec:
                vals = {"min": round(min(dec), 6), "max": round(max(dec), 6)}
        out.append({
            "field": c.name,
            "raw_name": c.raw_name,
            "semantic_key": semantic_key(c.name),
            "kind": c.kind,
            "unit": c.unit,
            "derived_type": "float" if c.kind == "numeric" else "string",
            "declared_type": c.declared_type,
            "value_range": vals,
            "n_distinct": c.n_distinct,
            "missing": c.n_missing,
            "missing_rate": round(c.n_missing / c.n_total, 6) if c.n_total else 0.0,
            "coerce_fail": c.n_coerce_fail,
            "examples": c.examples[:3],
            "source": {"table": table.name, "path": table.path,
                       "column_position": table.names().index(c.name),
                       "role": table_role},
        })
    return out


def infer_analysis_plan(table, declared_target: Optional[str] = None,
                        declared_groups: Optional[Sequence[str]] = None,
                        task_text: Optional[str] = None) -> dict:
    """推断分析计划：目标列、分组列、候选数值列，并给出依据与置信度。

    规则：
    - 显式声明的 target / groups 永远保留（名称按精确→slug→语义键解析到实际列）；
    - 分组列可为文本类别列，也可为低基数数值编码列（class/cultivar 等，或任务
      用 across/by/group/按…分组 点名的低基数数值列）；
    - 任务文本点名的数值列优先作目标；分组列默认不作为目标；
    - 绝不静默挑列：所有候选与其理由都进 evidence。
    """
    focus = focus_columns(task_text, table) if task_text else []
    task_norm = _norm_phrase(task_text or "")
    group_hint = _task_mentions_grouping(task_text or "")
    targets = rank_target_candidates(table.columns, [])
    groups = rank_group_candidates(table.columns, [])

    declared_target_col = resolve_column(table, declared_target) if declared_target else None
    declared_group_cols: List[str] = []
    for g in (declared_groups or []):
        col = resolve_column(table, g)
        if col is not None and col.name not in declared_group_cols:
            declared_group_cols.append(col.name)

    notes: List[str] = []
    if declared_target and declared_target_col is None:
        notes.append(f"case 声明的 target `{declared_target}` 未在表中找到，改由任务/数据推断")
    if declared_groups:
        missing_g = [g for g in declared_groups
                     if resolve_column(table, g) is None]
        if missing_g:
            notes.append("case 声明的 group_by 列未在表中找到：" + ", ".join(map(str, missing_g)))

    # 1) 先定分组列：显式 > task focus 中的分组候选 > 排行中的类别/编码组列
    chosen_groups: List[str] = list(declared_group_cols)
    group_method = "declared" if chosen_groups else "none"

    def _eligible_group(col) -> bool:
        if col is None:
            return False
        if declared_target_col is not None and col.name == declared_target_col.name:
            return False
        nd = getattr(col, "n_distinct", 0)
        if col.kind == "text":
            return 2 <= nd <= 12
        if col.kind == "numeric":
            if not (2 <= nd <= 12):
                return False
            return (_is_group_like_column(col)
                    or _mentioned_as_group(task_norm, col)
                    or (group_hint and _is_group_like_column(col)))
        return False

    if not chosen_groups:
        for f in focus:
            col = resolve_column(table, f)
            if _eligible_group(col):
                chosen_groups = [col.name]
                group_method = "task_focus"
                break
    if not chosen_groups:
        for cand in groups:
            col = table.column(cand["column"])
            if _eligible_group(col):
                chosen_groups = [col.name]
                group_method = "inferred"
                break

    # 2) 再定目标列：显式 > 任务点名数值列（排除分组/标识列）> 候选排序 > 最后数值列
    if declared_target_col is not None:
        chosen_target, method = declared_target_col.name, "declared"
    else:
        numeric_focus = []
        for f in focus:
            col = resolve_column(table, f)
            if col is None or col.name in chosen_groups:
                continue
            if col.kind == "numeric" and not _looks_like_identifier(col.name):
                numeric_focus.append(col.name)
        target_candidates = [c for c in targets if c["column"] not in chosen_groups]
        numeric_left = [c.name for c in table.columns
                        if c.kind == "numeric" and c.name not in chosen_groups]
        if numeric_focus:
            chosen_target, method = numeric_focus[0], "task_text"
        elif target_candidates and target_candidates[0]["score"] >= 8:
            chosen_target, method = target_candidates[0]["column"], "inferred"
        elif numeric_left:
            chosen_target, method = numeric_left[-1], "fallback_last_numeric"
        else:
            chosen_target, method = None, "none"

    if method == "fallback_last_numeric":
        notes.append("未识别到明确目标列，退回「最后一个数值列」，该选择不确定性较高")
    for g in chosen_groups:
        col = table.column(g)
        if col is not None and col.kind == "numeric":
            notes.append(f"分组列 {g} 为数值编码的类别标签（{col.n_distinct} 个水平），"
                         "按分组类别处理而不作为连续变量")

    confidence = {"declared": 1.0, "task_text": 0.9, "inferred": 0.7,
                  "fallback_last_numeric": 0.4, "none": 0.0}[method]
    return {
        "target": chosen_target,
        "target_method": method,
        "target_confidence": confidence,
        "target_candidates": targets[:8],
        "groups": chosen_groups,
        "group_method": group_method,
        "group_candidates": groups[:8],
        "numeric_columns": [c.name for c in table.columns if c.kind == "numeric"],
        "text_columns": [c.name for c in table.columns if c.kind == "text"],
        "task_focus": focus,
        "notes": notes,
    }

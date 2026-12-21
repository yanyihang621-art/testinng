"""mda_case -- 案例装载与输出契约解析。

平台运行时只有 /input/case.json + /input/task.md（外加案例自带的材料文件），
其 JSON 形状**不可预知**。本模块的职责是"不假设形状"地把可用信息抽出来：

  case_id      从 case.json 的 case_id / id / task_id 之一取，取不到就用目录名；
  task_text    优先读 /input/task.md，其次 case.json 里的 task/instruction/prompt；
  contract     输出契约：output_contract / outputContract / required_fields 等；
  datasets     case.json 里显式登记的数据文件，或 /input 下扫出来的数据文件；
  dictionary   字段字典/数据字典（若案例提供），与自动生成的字典合并；
  constraints  清洗/统计相关的约束（若提供）。

输出契约解析（resolve_contract）刻意做成"尽力而为 + 未解析如实登记"：
任何必需字段如果没有对应产物，就在 result.json 里给 null 并写入 contract.unresolved，
绝不用编造的值凑字段名。
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import mda_io

CASE_ID_KEYS = ("case_id", "caseId", "id", "task_id", "taskId", "case")
TASK_KEYS = ("task", "instruction", "prompt", "question", "requirement", "task_text")
CONTRACT_KEYS = ("output_contract", "outputContract", "contract", "required_fields",
                 "requiredFields", "outputs", "output_schema", "result_contract")
DATASET_KEYS = ("datasets", "data", "inputs", "files", "materials", "tables")
DICT_KEYS = ("data_dictionary", "dataDictionary", "field_dictionary", "fieldDictionary",
             "schema", "columns")
CONSTRAINT_KEYS = ("constraints", "rules", "cleaning", "config", "settings")

_PATH_RE = re.compile(r"[^\s\"',;]+\.(?:csv|tsv|txt|dat|data|tab|json|jsonl|sqlite|sqlite3|db|xls|xlsx)\b",
                      re.IGNORECASE)
_DATA_PATH_RE = re.compile(
    r"\.(?:csv|tsv|txt|dat|data|tab|json|jsonl|sqlite|sqlite3|db|xls|xlsx)(?:$|[?#])",
    re.IGNORECASE)
_ROLE_WORDS = {"primary", "main", "secondary", "aux", "auxiliary", "supplementary",
               "supporting", "主表", "主要", "次要", "辅助"}


def _looks_like_data_path(value: Any) -> bool:
    s = str(value or "").strip()
    if not s or "\n" in s or len(s) > 400:
        return False
    return bool(_DATA_PATH_RE.search(s))


def _resolve_input_path(path_str: str, input_dir: str) -> Optional[str]:
    """把 case 声明的路径解析到实际文件：绝对路径→相对 input_dir→basename→递归同名。"""
    s = str(path_str or "").strip().strip('"').strip("'")
    if not s:
        return None
    if os.path.isabs(s):
        return os.path.abspath(s) if os.path.exists(s) else None
    cand = os.path.join(input_dir, s)
    if os.path.exists(cand):
        return os.path.abspath(cand)
    base = os.path.basename(s.replace("\\", "/"))
    cand2 = os.path.join(input_dir, base)
    if os.path.exists(cand2):
        return os.path.abspath(cand2)
    if os.path.isdir(input_dir):
        for root, dirs, files in os.walk(input_dir):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            if base in files:
                return os.path.abspath(os.path.join(root, base))
    return None


def _entry_from_mapping(k: Any, v: Any) -> List[dict]:
    """把 data 字典里的单个键值对归一成候选 dataset 条目（支持字符串值）。"""
    out: List[dict] = []
    ks = str(k)
    k_path = _looks_like_data_path(ks) or os.path.sep in ks or "/" in ks
    if isinstance(v, dict):
        inner = dict(v)
        if k_path:
            inner.setdefault("path", ks)
        elif "path" not in inner and "file" not in inner and "uri" not in inner:
            if not any(x in inner for x in ("path", "file", "filename", "uri", "name")):
                return out
        out.append(inner)
    elif isinstance(v, str):
        vv = v.strip()
        if k_path:
            item = {"path": ks}
            if vv.lower() in _ROLE_WORDS:
                item["role"] = vv.lower()
            elif vv and len(vv) <= 240:
                item["description"] = vv
            out.append(item)
        elif ks.lower() in ("path", "file", "filename", "uri", "url") and vv:
            out.append({"path": vv})
        elif _looks_like_data_path(vv):
            item = {"path": vv}
            if ks.lower() in _ROLE_WORDS:
                item["role"] = ks.lower()
            out.append(item)
    elif isinstance(v, (list, tuple)):
        if k_path:
            out.append({"path": ks})
        else:
            for it in v:
                if isinstance(it, str):
                    out.append({"path": it})
                elif isinstance(it, dict):
                    out.append(dict(it))
    return out


def _entries_from_raw(raw: Any, input_dir: str, depth: int = 0) -> List[dict]:
    """把任意形状的 datasets/data 声明归一成条目列表。"""
    if depth > 4:
        return []
    entries: List[dict] = []
    if isinstance(raw, str):
        entries.append({"path": raw})
    elif isinstance(raw, (list, tuple)):
        for it in raw:
            if isinstance(it, str):
                entries.append({"path": it})
            elif isinstance(it, dict):
                if any(k in it for k in ("path", "file", "filename", "uri", "url")):
                    entries.append(dict(it))
                else:
                    got = []
                    for k, v in it.items():
                        got.extend(_entry_from_mapping(k, v))
                    entries.extend(got or [dict(it)])
    elif isinstance(raw, dict):
        # data 字典里显式用 path/file 等键：整体作为单个数据集 spec
        if any(isinstance(raw.get(k), str) and raw.get(k).strip()
               for k in ("path", "file", "filename", "uri", "url")):
            entries.append(dict(raw))
            return entries
        for nk in ("datasets", "files", "tables", "inputs", "items", "data"):
            if nk in raw and isinstance(raw[nk], (list, dict, tuple, str)):
                entries.extend(_entries_from_raw(raw[nk], input_dir, depth + 1))
                return entries
        for k, v in raw.items():
            entries.extend(_entry_from_mapping(k, v))
    return entries


def _extract_datasets(case: dict, input_dir: str, warnings: List[str],
                      aux_names: Sequence[str] = ()) -> List[dict]:
    """把 case.json 里的数据集登记与目录扫描结果合并成一个 uniform 列表。

    支持多种形状：字符串、字符串列表、对象列表、{文件: {选项}}、
    {标签: "文件路径"}、{文件: "primary"}、单条 spec（含 path/file/table…）。
    """
    raw = _find_first(case, DATASET_KEYS)
    entries = _entries_from_raw(raw, input_dir) if raw is not None else []
    # case.json / task.md / 辅助 JSON 是元数据，不是数据表；只跳过这些明确名字。
    # 显式声明的其它文件名即使含 task/notes/meta/schema 等 token，也按声明读取
    # （与 mda_io.is_documentation_file 的注释一致，不能再把它误当说明文件跳过）。
    meta_names = {"case.json", "task.md"} | {n.lower() for n in aux_names}

    out: List[dict] = []
    seen = set()
    for e in entries:
        if isinstance(e, str):
            e = {"path": e}
        if not isinstance(e, dict):
            continue
        raw_path = (e.get("path") or e.get("file") or e.get("filename")
                    or e.get("uri") or e.get("url"))
        if isinstance(raw_path, str) and not _looks_like_data_path(raw_path) \
                and not os.path.exists(os.path.join(input_dir, raw_path)):
            nm = e.get("name")
            if isinstance(nm, str) and _looks_like_data_path(nm):
                raw_path = nm
        if not isinstance(raw_path, str) or not raw_path.strip():
            nm = e.get("name")
            if isinstance(nm, str) and nm.strip() and not _looks_like_data_path(nm):
                hits = [p for p in mda_io.discover_inputs(input_dir)
                        if os.path.splitext(os.path.basename(p))[0].lower() == nm.strip().lower()]
                if len(hits) == 1:
                    raw_path = hits[0]
        if not isinstance(raw_path, str) or not raw_path.strip():
            continue
        cand = _resolve_input_path(raw_path, input_dir)
        if cand is None:
            warnings.append(f"case.json 登记的数据文件不存在: {raw_path}")
            continue
        base = os.path.basename(cand).lower()
        if base in meta_names:
            warnings.append(
                f"跳过元数据文件（不作为数据表）: {os.path.basename(cand)}")
            continue
        nk = os.path.normcase(cand)
        if nk in seen:
            continue
        seen.add(nk)
        role = e.get("role") or e.get("kind")
        table_v = e.get("table")
        query_v = e.get("query") or e.get("sql")
        target_v = e.get("target") or e.get("response") or e.get("y")
        gb = e.get("group_by") or e.get("groups") or e.get("by") or e.get("group")
        nm = e.get("name")
        out.append({
            "path": cand,
            "declared_name": nm if (isinstance(nm, str) and nm.strip()
                                    and not _looks_like_data_path(nm)) else None,
            "role": role if isinstance(role, str) else None,
            "table": table_v if isinstance(table_v, str) else None,
            "query": query_v if isinstance(query_v, str) else None,
            "target": target_v if isinstance(target_v, str) else None,
            "group_by": gb,
            "delimiter": e.get("delimiter") if isinstance(e.get("delimiter"), str) else None,
            "header": e.get("header"),
            "declared": True,
            "description": e.get("description") or e.get("desc"),
        })

    # 目录自动发现阶段仍跳过说明/元数据类文件（显式声明的数据文件已在上面按声明读取）
    def _is_meta(path: str) -> bool:
        base = os.path.basename(path).lower()
        return base in meta_names or mda_io.is_documentation_file(path)

    for p in mda_io.discover_inputs(input_dir):
        ap = os.path.abspath(p)
        if os.path.normcase(ap) in seen or _is_meta(p):
            continue
        seen.add(os.path.normcase(ap))
        out.append({"path": ap, "declared": False})

    # 排序：声明的优先，SQLite 次之，其余按体积降序（同体积按路径稳定排序）
    def key(d):
        try:
            size = os.path.getsize(d["path"])
        except OSError:
            size = 0
        return (0 if d.get("declared") else 1,
                0 if d["path"].lower().endswith((".sqlite", ".db", ".sqlite3")) else 1,
                -size, d["path"].lower())
    out.sort(key=key)
    return out


def _read_json(path: str) -> Optional[dict]:
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
        return json.loads(raw.decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def _read_text(path: str) -> Optional[str]:
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def _walk_strings(obj: Any, out: List[str], depth: int = 0) -> None:
    if depth > 6:
        return
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            _walk_strings(v, out, depth + 1)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _walk_strings(v, out, depth + 1)


def _find_first(obj: Any, keys: Sequence[str]) -> Any:
    if not isinstance(obj, dict):
        return None
    for k in keys:
        if k in obj and obj[k] not in (None, "", [], {}):
            return obj[k]
    # 大小写不敏感
    low = {str(k).lower(): v for k, v in obj.items()}
    for k in keys:
        if k.lower() in low and low[k.lower()] not in (None, "", [], {}):
            return low[k.lower()]
    return None


def load_case(input_dir: str, fallback_id: str = "case") -> dict:
    """装载案例。任何缺失都不抛异常，而是记进 warnings。"""
    warnings: List[str] = []
    case_json_path = os.path.join(input_dir, "case.json")
    case = _read_json(case_json_path) if os.path.exists(case_json_path) else None
    if case is None:
        warnings.append(f"{case_json_path} 不存在或不是合法 JSON")
        case = {}

    # 其它辅助 JSON（capability_scope / font_rules / constraints …）
    aux: Dict[str, dict] = {}
    for name in sorted(os.listdir(input_dir)) if os.path.isdir(input_dir) else []:
        if not name.lower().endswith(".json") or name == "case.json":
            continue
        obj = _read_json(os.path.join(input_dir, name))
        if isinstance(obj, dict):
            aux[name] = obj

    case_id = _find_first(case, CASE_ID_KEYS)
    if not case_id:
        for name, obj in aux.items():
            v = _find_first(obj, CASE_ID_KEYS)
            if v:
                case_id = v
                warnings.append(f"case_id 取自辅助文件 {name}")
                break
    if not case_id:
        case_id = os.path.basename(os.path.normpath(input_dir)) or fallback_id
        warnings.append(f"case.json 未提供 case_id，退回目录名 {case_id}")

    task_text = _read_text(os.path.join(input_dir, "task.md")) or ""
    if not task_text:
        t = _find_first(case, TASK_KEYS)
        task_text = t if isinstance(t, str) else ""
        if task_text:
            warnings.append("task.md 缺失，任务说明取自 case.json")

    contract_raw = _find_first(case, CONTRACT_KEYS)
    if contract_raw is None:
        for name, obj in aux.items():
            c = _find_first(obj, CONTRACT_KEYS)
            if c is not None:
                contract_raw = c
                warnings.append(f"输出契约取自辅助文件 {name}")
                break

    required = extract_required_fields(contract_raw)
    contract = {
        "raw": contract_raw,
        "required_fields": required,
        "present": contract_raw is not None,
        "source": "case.json" if _find_first(case, CONTRACT_KEYS) is not None else
                  ("aux" if contract_raw is not None else "none"),
    }
    if not required:
        warnings.append("未发现 output_contract 字段清单；将输出完整超集，并把 contract 标记为 absent")

    dictionary = _find_first(case, DICT_KEYS)
    if not isinstance(dictionary, dict):
        dictionary = None

    constraints = _find_first(case, CONSTRAINT_KEYS)
    if not isinstance(constraints, dict):
        constraints = {}

    datasets = _extract_datasets(case, input_dir, warnings, list(aux.keys()))

    return {
        "case_id": str(case_id),
        "task_text": task_text,
        "task_md_present": bool(task_text),
        "contract": contract,
        "dictionary": dictionary,
        "constraints": constraints,
        "datasets": datasets,
        "aux": aux,
        "case_json": case,
        "warnings": warnings,
        "input_dir": input_dir,
    }


# --------------------------------------------------------------------------- #
# 契约字段抽取
# --------------------------------------------------------------------------- #
def extract_required_fields(contract_raw: Any) -> List[str]:
    """从各种可能的契约形状里抽出"必需字段名"列表。"""
    if contract_raw is None:
        return []
    if isinstance(contract_raw, str):
        return [contract_raw]
    if isinstance(contract_raw, (list, tuple)):
        out = []
        for it in contract_raw:
            if isinstance(it, str):
                out.append(it)
            elif isinstance(it, dict):
                for k in ("name", "field", "key", "id"):
                    if isinstance(it.get(k), str):
                        out.append(it[k])
                        break
        return out
    if isinstance(contract_raw, dict):
        for key in ("fields", "required", "properties", "items", "schema"):
            sub = contract_raw.get(key)
            if isinstance(sub, dict):
                return list(sub.keys())
            if isinstance(sub, list):
                return extract_required_fields(sub)
        keys = [k for k in contract_raw.keys() if k not in ("version", "notes", "description")]
        return keys
    return []


# 产物 bundle 中每个条目的匹配关键词（小写、去下划线后做子串匹配）
_CONTRACT_ALIASES: Dict[str, Tuple[str, ...]] = {
    "case_id": ("caseid", "case", "taskid", "id", "案例", "编号"),
    "status": ("status", "state", "runstatus", "状态"),
    "summary": ("summary", "abstract", "conclusion", "mainresult", "结论", "摘要"),
    "cleaned_table": ("cleaned", "clean", "cleanedtable", "cleaneddata", "cleaned_table",
                      "cleandata", "清洗表", "cleaned_dataset", "清洗数据",
                      "清洗后数据", "清洗后的表", "processed", "table"),
    "statistics": ("statistic", "stats", "stat", "analysis", "results", "descriptive",
                   "inference", "统计", "统计结果", "结果", "分析"),
    "figures": ("figure", "chart", "charts", "figs", "plot", "visual", "image", "图", "图表"),
    "report": ("report", "markdown", "writeup", "narration", "报告"),
    "code": ("code", "script", "program", "source", "代码"),
    "rules": ("rule", "policy", "decision", "规则"),
    "log": ("log", "trace", "日志"),
    "evidence": ("evidence", "provenance", "manifest", "snapshot", "hash", "证据", "来源"),
    "anomalies": ("anomal", "issue", "warning", "error", "exception", "quality",
                  "异常", "缺失", "质量"),
    "uncertainty": ("uncertain", "limitation", "caveat", "confidence", "不确定", "限制"),
    "row_counts": ("row", "count", "nrow", "rowcount", "行"),
    "versions": ("version", "env", "dependenc", "版本"),
    "field_dictionary": ("fielddictionary", "dictionary", "schemadict", "字段字典", "字段"),
    "datasets": ("dataset", "input", "source", "数据源", "输入"),
    "sources": ("sources", "source", "datasource", "inputs", "provenance",
                "数据来源", "来源", "数据源"),
    "contract": ("contract", "schema", "output", "契约"),
    "checks": ("check", "validation", "audit", "quality", "检查", "校验"),
    "change_records": ("changerecord", "changelog", "changes", "revision", "变更记录",
                       "变更", "修改记录"),
    "output_files": ("outputfiles", "outputfile", "files", "outputs", "outputpath",
                     "产物文件", "输出文件", "产物清单"),
    "artifacts": ("artifacts", "artifact", "deliverables", "deliverable", "产物"),
    "quality_report": ("qualityreport", "qualitycheck", "quality", "validationreport",
                       "质量报告", "质量检查"),
}


def _is_empty_value(v: Any) -> bool:
    """空 dict / 空串 / None 不算"已解析"（避免空表早退时契约字段谎报 resolved）。

    空 list 视为合法值（例如"无异常"时 anomalies=[]、空表时 figures=[] 都是
    如实回答，而不是没解析出来）。
    """
    if v is None:
        return True
    if isinstance(v, (dict, str)) and len(v) == 0:
        return True
    return False


def _norm_field(name: str) -> str:
    s = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", name.lower())
    return s


def resolve_contract(bundle: Dict[str, Any], required: Sequence[str]) -> dict:
    """把契约字段名映射到 bundle 值。

    返回 {"fields": {name: value}, "resolved": [...], "unresolved": [...],
          "resolution": [{field, target, method}]}
    """
    fields: Dict[str, Any] = {}
    resolved, unresolved, resolution = [], [], []
    for req in required:
        norm = _norm_field(req)
        best, best_score = None, 0.0
        for target, aliases in _CONTRACT_ALIASES.items():
            if target not in bundle:
                continue
            score = 0.0
            for al in aliases:
                if norm == al:
                    score = max(score, 1.0)
                elif al in norm or norm in al:
                    score = max(score, 0.75)
                elif len(al) >= 4 and al in norm:
                    score = max(score, 0.6)
            if score > best_score:
                best, best_score = target, score
        if best is not None and best_score >= 0.6 and not _is_empty_value(bundle[best]):
            fields[req] = bundle[best]
            resolved.append(req)
            resolution.append({"field": req, "target": best,
                               "method": "alias", "score": round(best_score, 2)})
        else:
            fields[req] = None
            unresolved.append(req)
            resolution.append({"field": req, "target": best if best else None,
                               "method": ("unresolved_empty" if best else "unresolved"),
                               "score": round(best_score, 2) if best else 0})
    return {"fields": fields, "resolved": resolved, "unresolved": unresolved,
            "resolution": resolution,
            "note": ("契约字段全部解析" if not unresolved else
                     "存在未解析的契约字段，已置 null 并在此登记，未编造填充")}

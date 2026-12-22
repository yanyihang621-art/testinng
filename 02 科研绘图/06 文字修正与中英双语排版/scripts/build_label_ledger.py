#!/usr/bin/env python3
"""Phase 1: Build a normalized Label Ledger from case inputs, terms.json, and agent-located edits.

Automatically extracts scientific symbol alerts, generates spelling breakdowns for tricky acronyms
and formulas, enforces capability_scope / language locks, and recommends edit strategy.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPT_DIR.parent
SYMBOLS_CHECKLIST_PATH = SKILL_ROOT / "templates" / "scientific_symbols_checklist.json"


def load_json(path: Path) -> Optional[Any]:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def load_text(path: Path) -> str:
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8", errors="replace")


def load_symbols_checklist() -> Dict[str, Any]:
    return load_json(SYMBOLS_CHECKLIST_PATH) or {}


def normalize_terms_json(terms_raw: Any) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Flexibly parse diverse terms.json formats into (entries, keep_verbatim_tokens)."""
    entries: List[Dict[str, Any]] = []
    keep_tokens: List[str] = []

    if terms_raw is None:
        return entries, keep_tokens

    def add_entry(src: str, tgt: str, op: str = "translate", region: str = "", notes: str = "") -> None:
        src_s = str(src).strip()
        tgt_s = str(tgt).strip()
        if not src_s and not tgt_s:
            return
        if src_s == tgt_s and op == "translate":
            keep_tokens.append(src_s)
            entries.append(
                {
                    "operation": "preserve",
                    "priority": "anchor",
                    "region_hint": region,
                    "source_text": src_s,
                    "expected_text": tgt_s,
                    "notes": notes or "Locked verbatim in terms.json",
                }
            )
        else:
            entries.append(
                {
                    "operation": op,
                    "priority": "critical",
                    "region_hint": region,
                    "source_text": src_s,
                    "expected_text": tgt_s,
                    "notes": notes,
                }
            )

    if isinstance(terms_raw, dict):
        # Extract explicit keep lists if present
        for k_keep in ("keep_verbatim", "keep", "preserve", "untranslated", "verbatim", "do_not_translate"):
            val = terms_raw.get(k_keep)
            if isinstance(val, list):
                keep_tokens.extend(str(x).strip() for x in val if str(x).strip())

        # Check wrapper list/dict keys
        wrapped = False
        for k_list in ("terms", "glossary", "mappings", "replacements", "entries", "labels", "items"):
            val = terms_raw.get(k_list)
            if isinstance(val, list):
                wrapped = True
                sub_entries, sub_keep = normalize_terms_json(val)
                entries.extend(sub_entries)
                keep_tokens.extend(sub_keep)
            elif isinstance(val, dict):
                wrapped = True
                for s, t in val.items():
                    if isinstance(t, (str, int, float)):
                        add_entry(str(s), str(t))
                    elif isinstance(t, dict):
                        tgt = (
                            t.get("target")
                            or t.get("zh")
                            or t.get("to")
                            or t.get("replacement")
                            or t.get("en")
                            or ""
                        )
                        op = "preserve" if t.get("keep") or t.get("preserve") else "translate"
                        add_entry(str(s), str(tgt), op=op, region=str(t.get("location", "")), notes=str(t.get("notes", "")))

        if not wrapped:
            # Treat flat string->string dict as direct mapping
            meta_keys = {
                "schema_version", "case_id", "target_language", "source_language",
                "notes", "description", "keep_verbatim", "keep", "preserve",
                "untranslated", "verbatim", "do_not_translate",
            }
            for k, v in terms_raw.items():
                if k in meta_keys:
                    continue
                if isinstance(v, (str, int, float)):
                    add_entry(str(k), str(v))
    elif isinstance(terms_raw, list):
        for item in terms_raw:
            if not isinstance(item, dict):
                continue
            src = (
                item.get("source")
                or item.get("source_text")
                or item.get("from")
                or item.get("original")
                or item.get("en")
                or item.get("term")
                or ""
            )
            tgt = (
                item.get("target")
                or item.get("target_text")
                or item.get("expected_text")
                or item.get("to")
                or item.get("replacement")
                or item.get("zh")
                or item.get("bilingual")
                or ""
            )
            if item.get("keep") or item.get("preserve") or item.get("verbatim"):
                tok = str(src or tgt).strip()
                if tok:
                    keep_tokens.append(tok)
                    add_entry(tok, tok, op="preserve", region=str(item.get("location", item.get("region_hint", ""))))
                continue
            op = str(item.get("operation", "translate"))
            region = str(item.get("location", item.get("region_hint", item.get("region", ""))))
            notes = str(item.get("notes", item.get("note", "")))
            add_entry(str(src), str(tgt), op=op, region=region, notes=notes)

    dedup_keep = list(dict.fromkeys(k for k in keep_tokens if k))
    return entries, dedup_keep


def infer_target_language(
    explicit_lang: Optional[str],
    capability_scope: Optional[Dict[str, Any]],
    task_md: str,
    title: str,
    terms_present: bool,
) -> str:
    if explicit_lang:
        return explicit_lang

    # Inspect capability_scope first
    scope_text = json.dumps(capability_scope or {}, ensure_ascii=False).lower()
    for key in ("target_language", "output_language", "required_language", "language"):
        if isinstance(capability_scope, dict) and key in capability_scope:
            val = str(capability_scope[key]).strip().lower()
            if any(tok in val for tok in ("bilingual", "双语", "zh+en", "en+zh", "zh_en", "en_zh")):
                return "bilingual_en_zh" if ("en_zh" in val or "英中" in val) else "bilingual_zh_en"
            if val in ("zh", "zh-cn", "chinese", "中文", "简体中文"):
                return "zh"
            if val in ("en", "en-us", "english", "英文", "英语"):
                return "en"

    combined = f"{title}\n{task_md}\n{scope_text}"
    if any(tok in combined for tok in ("中英双语", "双语版本", "双语排版", "bilingual")):
        if "英中" in combined or "英文在上" in combined or "english first" in combined.lower():
            return "bilingual_en_zh"
        return "bilingual_zh_en"
    if any(tok in combined for tok in ("转中文", "转为中文", "中文版本", "全部改为中文", "翻译为中文", "输出中文")):
        return "zh"
    if any(tok in combined for tok in ("保持英文", "英文版本", "english only", "保持原语言", "keep english")):
        return "en"
    if terms_present:
        return "zh"
    return "en"


def analyze_symbols_and_spelling(text: str, checklist: Dict[str, Any]) -> Tuple[List[str], str]:
    """Identify high-risk symbols/units/formulas and generate explicit spelling breakdown."""
    if not text:
        return [], ""

    alerts: List[str] = []
    greek = checklist.get("greek_letters", {})
    ops = checklist.get("operators_and_signs", {})
    subs = checklist.get("subscripts", {})
    sups = checklist.get("superscripts", {})
    confusables = checklist.get("high_risk_confusables", [])

    for ch in text:
        if ch in greek:
            alerts.append(f"Greek letter: {greek[ch]}")
        elif ch in ops:
            alerts.append(f"Scientific sign: {ops[ch]}")
        elif ch in subs:
            alerts.append(f"Subscript glyph '{ch}': {subs[ch]}")
        elif ch in sups:
            alerts.append(f"Superscript glyph '{ch}': {sups[ch]}")

    for item in confusables:
        pat = item.get("pattern", "")
        if pat and pat in text:
            alerts.append(f"Confusable '{pat}': {item.get('prompt_hint', item.get('risk', ''))}")

    # Detect ASCII subscript/superscript style formulas like CO2, H2O, x_i, 10^-3, R^2
    if re.search(r"[A-Za-z][_^][A-Za-z0-9+-]+", text):
        alerts.append("Contains explicit _/^ formula notation — verify proper subscript/superscript rendering.")

    # Generate explicit character breakdown for short Latin/mixed-case acronyms or formulas
    breakdown_parts: List[str] = []
    tokens = re.findall(r"[A-Za-z0-9α-ωΑ-Ω₀₁₂₃₄₅₆₇₈₉ᵢⱼₙₓ⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻°±×−≥≤≈→⇌/_.-]+", text)
    for tok in tokens:
        has_mixed_case = any(c.isupper() for c in tok) and any(c.islower() for c in tok)
        has_special = any(c in greek or c in ops or c in subs or c in sups for c in tok)
        is_short_acronym = tok.isupper() and 2 <= len(tok) <= 6
        if (has_mixed_case and len(tok) <= 10) or has_special or is_short_acronym:
            chars = []
            for c in tok:
                if c in greek:
                    chars.append(greek[c])
                elif c in ops:
                    chars.append(ops[c])
                elif c in subs:
                    chars.append(subs[c])
                elif c in sups:
                    chars.append(sups[c])
                elif c.isupper():
                    chars.append(f"uppercase {c}")
                elif c.islower():
                    chars.append(f"lowercase {c}")
                elif c.isdigit():
                    chars.append(f"digit {c}")
                else:
                    chars.append(f"'{c}'")
            breakdown_parts.append(f"'{tok}' = " + ", ".join(chars))

    dedup_alerts = list(dict.fromkeys(alerts))
    breakdown = "; ".join(breakdown_parts[:6])
    return dedup_alerts, breakdown


def choose_edit_strategy(labels: List[Dict[str, Any]], img_info: Dict[str, Any], target_lang: str) -> Dict[str, Any]:
    active_edits = [lb for lb in labels if lb.get("operation") != "preserve"]
    n_edits = len(active_edits)
    wide_alert = bool(img_info.get("wide_banner_alert"))
    width = int(img_info.get("width") or 0)
    height = int(img_info.get("height") or 0)
    high_res = max(width, height) >= 1600

    if n_edits <= 5 and target_lang == "en" and not any(lb.get("operation") == "translate" for lb in active_edits):
        coverage = "low (<15%)"
        mode = "localized_crop_or_full"
        notes = (
            "Few localized edits detected. Prefer high-res context-crop editing + aligned feather composite "
            "when target labels are small or image is wide/high-res; verify seam strip visually. "
            "Otherwise run full-image edit with strict aspect-ratio lock and non-target diff audit."
        )
    elif n_edits > 8 or target_lang in ("zh", "bilingual_zh_en", "bilingual_en_zh"):
        coverage = "high (>40%)" if n_edits > 12 else "medium (15-40%)"
        mode = "full_image_then_crop_repair"
        notes = (
            "Broad translation/bilingual conversion detected. Run Pass 1 full-image edit with exhaustive "
            "region-grouped mapping and exact aspect ratio; then audit tiled crops and repair only failing "
            "boxes via high-res context-crop editing + composite."
        )
    else:
        coverage = "low (<15%)" if n_edits <= 4 else "medium (15-40%)"
        mode = "localized_crop_or_full"
        notes = "Moderate localized edits; lock aspect ratio and inspect every edit region at 3x zoom."

    if wide_alert:
        notes += " [WIDE BANNER ALERT: enforce exact aspect ratio or use square/4:3 context crops per target region.]"
    if high_res and mode == "localized_crop_or_full":
        notes += f" [HIGH-RES INPUT {width}x{height}: context-crop editing preserves 100% crispness outside edited boxes.]"

    return {
        "mode": mode,
        "active_edit_count": n_edits,
        "estimated_edit_coverage": coverage,
        "preserve_aspect_ratio": True,
        "notes": notes,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build normalized G04 label_ledger.json.")
    parser.add_argument("--input-dir", default="/input", help="Input directory")
    parser.add_argument("--work-dir", default="/app/work", help="Working directory")
    parser.add_argument("--edits-json", default=None, help="Optional JSON file with agent-located edits & anchors")
    parser.add_argument(
        "--target-language",
        default=None,
        choices=["en", "zh", "bilingual_zh_en", "bilingual_en_zh"],
        help="Explicitly specify target output language mode",
    )
    args = parser.parse_args()

    input_dir = Path(args.input_dir)
    work_dir = Path(args.work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    runtime_report = load_json(work_dir / "runtime_report.json") or {}
    case_data = load_json(input_dir / "case.json") or runtime_report.get("case") or {}
    task_md = load_text(input_dir / "task.md") or (runtime_report.get("task_md") or "")
    capability_scope = load_json(input_dir / "capability_scope.json")
    font_rules = load_json(input_dir / "font_rules.json")
    terms_raw = load_json(input_dir / "terms.json")
    checklist = load_symbols_checklist()

    img_info = runtime_report.get("original_image") or {
        "path": str(input_dir / "original.png"),
        "width": 0,
        "height": 0,
        "aspect_ratio": 1.0,
        "orientation": "unknown",
    }

    target_lang = infer_target_language(
        args.target_language,
        capability_scope,
        task_md,
        str(case_data.get("title", "")),
        terms_raw is not None,
    )

    labels: List[Dict[str, Any]] = []
    global_locks: List[str] = []

    # 1. Load terms.json if present
    term_entries, term_keeps = normalize_terms_json(terms_raw)
    global_locks.extend(term_keeps)

    # 2. Merge optional agent-authored edits_json (takes priority / enriches coordinates)
    edits_override = load_json(Path(args.edits_json)) if args.edits_json else None
    if isinstance(edits_override, dict):
        if edits_override.get("target_language") and not args.target_language:
            target_lang = str(edits_override["target_language"])
        if isinstance(edits_override.get("global_preserve_locks"), list):
            global_locks.extend(str(x) for x in edits_override["global_preserve_locks"] if str(x).strip())
        raw_labels = edits_override.get("labels", [])
    elif isinstance(edits_override, list):
        raw_labels = edits_override
    else:
        raw_labels = []

    # Combine term entries + explicit edits without duplicating exact (source, expected) pairs
    seen_pairs = set()
    combined_raw: List[Dict[str, Any]] = []
    for item in raw_labels:
        if isinstance(item, dict):
            key = (str(item.get("source_text", "")).strip(), str(item.get("expected_text", "")).strip())
            seen_pairs.add(key)
            combined_raw.append(item)
    for item in term_entries:
        key = (str(item.get("source_text", "")).strip(), str(item.get("expected_text", "")).strip())
        if key not in seen_pairs:
            seen_pairs.add(key)
            combined_raw.append(item)

    for idx, item in enumerate(combined_raw, start=1):
        op = str(item.get("operation", "replace")).strip()
        src = str(item.get("source_text", "")).strip()
        exp = "" if op == "delete" else str(item.get("expected_text", "")).strip()
        alerts, breakdown = analyze_symbols_and_spelling(exp if op != "delete" else src, checklist)

        default_bilingual = "none"
        if target_lang == "bilingual_zh_en" and op in ("bilingual", "translate", "replace"):
            default_bilingual = "stacked_zh_top"
        elif target_lang == "bilingual_en_zh" and op in ("bilingual", "translate", "replace"):
            default_bilingual = "stacked_en_top"

        label_rec: Dict[str, Any] = {
            "label_id": str(item.get("label_id") or f"L{idx:02d}"),
            "operation": op,
            "priority": str(item.get("priority") or ("anchor" if op == "preserve" else "critical")),
            "region_hint": str(item.get("region_hint") or item.get("location") or ""),
            "bbox_norm": item.get("bbox_norm") or [0.0, 0.0, 0.0, 0.0],
            "source_text": src,
            "expected_text": exp,
            "bilingual_layout": str(item.get("bilingual_layout") or default_bilingual),
            "planned_lines": item.get("planned_lines") or ([exp] if exp else []),
            "symbol_alerts": alerts,
            "spelling_breakdown": str(item.get("spelling_breakdown") or breakdown),
            "keep_verbatim_tokens": list(item.get("keep_verbatim_tokens") or []),
            "font_hint": str(item.get("font_hint") or ""),
            "notes": str(item.get("notes") or ""),
        }
        labels.append(label_rec)
        if op == "preserve" and src:
            global_locks.append(src)

    prompt_lang = "en" if target_lang == "en" else ("zh" if target_lang == "zh" else "bilingual")

    ledger: Dict[str, Any] = {
        "schema_version": "g04-label-ledger/v1",
        "case_id": case_data.get("case_id", "UNKNOWN"),
        "topic_id": case_data.get("topic_id", "G04"),
        "title": case_data.get("title", ""),
        "source_image": {
            "path": img_info.get("path", str(input_dir / "original.png")),
            "width": img_info.get("width", 0),
            "height": img_info.get("height", 0),
            "aspect_ratio": img_info.get("aspect_ratio", 1.0),
            "orientation": img_info.get("orientation", "unknown"),
            "closest_standard_aspect": img_info.get("closest_standard_aspect", "1:1"),
            "wide_banner_alert": bool(img_info.get("wide_banner_alert", False)),
        },
        "language_policy": {
            "required_language": target_lang,
            "prompt_language_for_model": prompt_lang,
            "forbid_unrequested_language_variants": True,
            "forbid_self_translation": True,
            "forbid_qualifier_omission": True,
        },
        "font_rules": {
            "source_file": str(input_dir / "font_rules.json"),
            "raw": font_rules if font_rules is not None else {},
        },
        "capability_scope": {
            "source_file": str(input_dir / "capability_scope.json"),
            "raw": capability_scope if capability_scope is not None else {},
        },
        "edit_strategy": choose_edit_strategy(labels, img_info, target_lang),
        "labels": labels,
        "global_preserve_locks": list(dict.fromkeys(global_locks)),
    }

    out_path = work_dir / "label_ledger.json"
    out_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")

    n_active = sum(1 for lb in labels if lb["operation"] != "preserve")
    n_anchors = sum(1 for lb in labels if lb["operation"] == "preserve")
    n_alerts = sum(len(lb["symbol_alerts"]) for lb in labels)
    print(f"Label ledger saved to: {out_path}")
    print(
        f"Case={ledger['case_id']} | target_lang={target_lang} | prompt_lang={prompt_lang} "
        f"| active_edits={n_active} | preserved_anchors={n_anchors} | symbol_alerts={n_alerts}"
    )
    print(f"Recommended strategy: {ledger['edit_strategy']['mode']} ({ledger['edit_strategy']['estimated_edit_coverage']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

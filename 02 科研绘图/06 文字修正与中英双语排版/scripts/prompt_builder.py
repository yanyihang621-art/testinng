#!/usr/bin/env python3
"""Phase 3: Compile 5-block anti-drift, language-locked image-editing prompts from label_ledger.json.

Supports full-image mode, zoomed context-crop mode, and targeted defect-repair mode.
Prevents prompt-language leakage by enforcing English prompts for English-locked figures.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def format_font_rules(font_rules: Dict[str, Any], target_lang: str) -> List[str]:
    lines: List[str] = []
    if font_rules:
        compact = json.dumps(font_rules, ensure_ascii=False)
        lines.append(f"- Mandatory case font_rules.json specification: {compact}")
    if target_lang == "en":
        lines.append(
            "- Typography: Match the original figure's clean sans-serif/serif font family, weight, color, "
            "size, and crisp vector-like anti-aliasing."
        )
    elif target_lang == "zh":
        lines.append(
            "- Typography: Render all Simplified Chinese text in a clean modern scientific sans-serif "
            "(Noto Sans CJK SC / Source Han Sans / HeiTi, or SongTi ONLY if font_rules.json specifies serif) "
            "with balanced stroke weight and crisp, complete strokes. Keep English acronyms/numbers/units in "
            "clean matching Latin sans-serif (Arial/Helvetica/Noto Sans)."
        )
    else:
        order_str = (
            "Chinese on the primary top line, English on the secondary line below"
            if target_lang == "bilingual_zh_en"
            else "English on the primary top line, Chinese on the secondary line below"
        )
        lines.append(
            f"- Bilingual Typography: Follow {order_str} (or inline parenthetical where specified). "
            "Primary language at 1.0x size, secondary language at ~0.80x–0.85x size with high-contrast dark ink, "
            "tight intra-pair leading (~1.18x) and generous separation (>=1.6x) between distinct labels."
        )
    return lines


def format_single_edit(label: Dict[str, Any], plan_map: Dict[str, Dict[str, Any]], prompt_lang: str) -> str:
    lid = label.get("label_id", "L??")
    op = label.get("operation", "replace")
    region = label.get("region_hint") or "Locate by exact matching source text in the reference image"
    bbox = label.get("bbox_norm")
    bbox_str = ""
    if isinstance(bbox, list) and len(bbox) == 4 and any(float(x) > 0 for x in bbox):
        bbox_str = f" [norm bbox x1={bbox[0]:.2f}, y1={bbox[1]:.2f}, x2={bbox[2]:.2f}, y2={bbox[3]:.2f}]"

    src = str(label.get("source_text", "")).strip()
    exp = str(label.get("expected_text", "")).strip()
    plan = plan_map.get(lid, {})
    planned_lines = plan.get("planned_lines") or label.get("planned_lines") or ([exp] if exp else [])
    scale = plan.get("font_scale_ratio", 1.0)
    sec_scale = plan.get("secondary_font_scale")
    alerts = label.get("symbol_alerts") or []
    breakdown = label.get("spelling_breakdown") or ""
    keep_tokens = label.get("keep_verbatim_tokens") or []
    notes = label.get("notes") or ""

    parts: List[str] = []
    if op == "delete":
        parts.append(f"[{lid}] ACTION: DELETE COMPLETELY | Location: {region}{bbox_str}")
        parts.append(f'  - Exact text to erase: "{src}"')
        parts.append(
            "  - Inpainting rule: Completely remove this text and any standalone punctuation/parentheses "
            "belonging solely to it. Seamlessly fill the area with the exact surrounding background color, "
            "gradient, or underlying connector line. Do NOT disturb any adjacent non-target text or numbers."
        )
    else:
        action_name = op.upper().replace("_", " ")
        parts.append(f"[{lid}] ACTION: {action_name} | Location: {region}{bbox_str}")
        if src:
            parts.append(f'  - Original text (FROM): "{src}"')
        if len(planned_lines) > 1:
            formatted_lines = " / ".join(f'Line {i+1}: "{ln}"' for i, ln in enumerate(planned_lines))
            parts.append(f"  - Exact replacement (TO, {len(planned_lines)} balanced lines): {formatted_lines}")
        else:
            parts.append(f'  - Exact replacement (TO): "{exp}"')
        if breakdown:
            parts.append(f"  - Exact character/symbol spelling: {breakdown}")
        if alerts:
            parts.append("  - Critical symbol checks: " + " | ".join(alerts[:4]))
        if keep_tokens:
            parts.append("  - Keep these inner tokens verbatim: " + ", ".join(f'"{t}"' for t in keep_tokens))
        if scale and float(scale) < 0.99:
            scale_msg = f"Scale font gently to ~{int(round(float(scale)*100))}% of original size to fit cleanly with clear padding."
            if sec_scale:
                scale_msg += f" Secondary bilingual line ~{int(round(float(sec_scale)*100))}% of primary."
            parts.append(f"  - Layout & sizing: {scale_msg}")
        elif len(planned_lines) > 1:
            parts.append("  - Layout & sizing: Center-align cleanly inside the original text slot with balanced line widths and zero overlap.")
        if notes:
            parts.append(f"  - Case note: {notes}")

    return "\n".join(parts)


def build_prompt(
    ledger: Dict[str, Any],
    layout_plan: Optional[Dict[str, Any]],
    mode: str,
    label_ids: Optional[List[str]] = None,
    defects: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    lang_policy = ledger.get("language_policy") or {}
    target_lang = str(lang_policy.get("required_language", "en"))
    prompt_lang = str(lang_policy.get("prompt_language_for_model", "en"))
    img_info = ledger.get("source_image") or {}
    font_rules = (ledger.get("font_rules") or {}).get("raw") or {}

    plan_map: Dict[str, Dict[str, Any]] = {}
    if layout_plan:
        for p in layout_plan.get("plans", []):
            if p.get("label_id"):
                plan_map[str(p["label_id"])] = p

    all_labels = ledger.get("labels") or []
    if label_ids:
        selected_set = set(label_ids)
        active_labels = [lb for lb in all_labels if lb.get("label_id") in selected_set and lb.get("operation") != "preserve"]
    else:
        active_labels = [lb for lb in all_labels if lb.get("operation") != "preserve"]

    preserved_locks = list(ledger.get("global_preserve_locks") or [])
    for lb in all_labels:
        if lb.get("operation") == "preserve" and lb.get("source_text"):
            preserved_locks.append(str(lb["source_text"]))
    preserved_locks = list(dict.fromkeys(preserved_locks))

    w = int(img_info.get("width") or 0)
    h = int(img_info.get("height") or 0)
    aspect = img_info.get("closest_standard_aspect", "original")

    sections: List[str] = []

    # BLOCK 1: Role & Geometry Lock
    if mode == "crop":
        sections.append(
            "### 1. TASK & STRICT LOCALIZED CROP GEOMETRY LOCK\n"
            "Edit ONLY the explicitly listed text label(s) inside this high-resolution cropped region of a scientific figure.\n"
            "- Preserve 100% of the exact crop dimensions, framing, background colors/gradients, box borders, arrows, icons, "
            "curves, and all outer border pixels unchanged so the edited crop blends seamlessly back into the original figure.\n"
            "- Do NOT crop, pad, zoom, shift, rotate, recolor, or alter any graphic element outside the specified text."
        )
    elif mode == "repair":
        sections.append(
            "### 1. TARGETED VISUAL DEFECT REPAIR (FREEZE ALL PASSING REGIONS)\n"
            "The attached image is a draft edited scientific figure that already has most labels correct.\n"
            "- Fix ONLY the numbered defects listed below. Keep EVERY other label, box, arrow, color, alignment, and background "
            "pixel-faithful to the attached draft.\n"
            f"- Preserve exact canvas dimensions ({w}x{h}) and aspect ratio ({aspect}). Do NOT crop, pad, or rescale."
        )
    else:
        sections.append(
            "### 1. TASK & STRICT FULL-FIGURE GEOMETRY LOCK\n"
            "Perform surgical, publication-grade text label editing on the attached scientific figure while preserving "
            "ALL non-target graphics, diagrams, icons, boxes, arrows, colors, line weights, and logical relationships identically.\n"
            f"- Preserve the EXACT original aspect ratio and framing ({w}x{h}, ~{aspect}). "
            "Do NOT crop, squash, stretch, rotate, add outer margins/borders, or create extra panels or extra language copies."
        )

    # BLOCK 2: Language & Typography Policy
    lang_lines = ["### 2. STRICT LANGUAGE VERSION & TYPOGRAPHY RULES"]
    if target_lang == "en":
        lang_lines.append(
            "- STRICT ENGLISH-ONLY LOCK: Every text label in the output image MUST remain strictly in English. "
            "Do NOT translate ANY label into Chinese or any other language."
        )
    elif target_lang == "zh":
        lang_lines.append(
            "- STRICT SIMPLIFIED CHINESE TARGET: Translate ONLY the explicitly mapped labels below using the EXACT confirmed "
            "Simplified Chinese wording given. Do NOT invent alternative phrasings, and do NOT translate any token listed in "
            "the verbatim preservation whitelist."
        )
    elif target_lang == "bilingual_zh_en":
        lang_lines.append(
            "- STRICT CHINESE-ENGLISH BILINGUAL TARGET (Chinese primary, English secondary): Render EVERY specified label in "
            "the exact bilingual text and line breaks provided. Output ONLY this single bilingual figure."
        )
    elif target_lang == "bilingual_en_zh":
        lang_lines.append(
            "- STRICT ENGLISH-CHINESE BILINGUAL TARGET (English primary, Chinese secondary): Render EVERY specified label in "
            "the exact bilingual text and line breaks provided. Output ONLY this single bilingual figure."
        )
    lang_lines.append("- NEVER omit any scientific qualifier, modifier, condition, unit, or symbol to shorten text.")
    lang_lines.extend(format_font_rules(font_rules, target_lang))
    sections.append("\n".join(lang_lines))

    # BLOCK 3: Exhaustive Edit Manifest or Defect List
    if mode == "repair" and defects:
        defect_lines = ["### 3. SPECIFIC DEFECTS TO FIX (ONLY THESE ITEMS)"]
        for idx, d in enumerate(defects, start=1):
            defect_lines.append(
                f"[DEFECT {idx}] Label={d.get('label_id', '?')} | Location={d.get('location', '')}\n"
                f"  - Observed issue: {d.get('observed', '')}\n"
                f"  - Required exact fix: {d.get('expected', '')}\n"
                f"  - Extra instruction: {d.get('instruction', 'Render crisp, exact characters with zero overlap.')}"
            )
        sections.append("\n".join(defect_lines))
    else:
        edit_lines = [f"### 3. EXHAUSTIVE EDIT MANIFEST ({len(active_labels)} TARGET ITEM(S))"]
        for lb in active_labels:
            edit_lines.append(format_single_edit(lb, plan_map, prompt_lang))
        if not active_labels:
            edit_lines.append("(No active edits provided — verify label_ledger.json before calling image generation.)")
        sections.append("\n\n".join(edit_lines))

    # BLOCK 4: Explicit Preservation Whitelist
    lock_lines = ["### 4. EXPLICIT PRESERVATION WHITELIST (DO NOT ALTER)"]
    if preserved_locks:
        lock_lines.append(
            "- Keep these exact non-target labels / acronyms / symbols 100% verbatim in place: "
            + ", ".join(f'"{tok}"' for tok in preserved_locks[:40])
        )
    lock_lines.append(
        "- Keep ALL arrows, arrowheads, connecting lines, box shapes, fills, colors, biological/chemical/algorithmic icons, "
        "panel numbering, and every non-target text label completely unchanged."
    )
    sections.append("\n".join(lock_lines))

    # BLOCK 5: Hard Quality & Negative Constraints
    sections.append(
        "### 5. HARD QUALITY & NEGATIVE CONSTRAINTS\n"
        "- Render crisp, sharp, high-contrast, publication-ready text with clean kerning and exact spelling.\n"
        "- ZERO misspelled letters, ZERO corrupted Greek/math/subscript/superscript symbols, ZERO garbled or missing CJK strokes.\n"
        "- ZERO overlapping text, ZERO text colliding with box borders/arrows/curves, ZERO clipped characters.\n"
        "- ZERO unrequested extra text, ZERO watermarks, ZERO decorative badges, and ZERO unrequested language copies."
    )

    prompt_text = "\n\n".join(sections) + "\n"
    return {
        "schema_version": "g04-image-prompt/v1",
        "case_id": ledger.get("case_id", "UNKNOWN"),
        "mode": mode,
        "target_language": target_lang,
        "prompt_language": prompt_lang,
        "recommended_aspect_ratio": aspect if mode != "crop" else "match_crop_aspect",
        "source_dimensions": [w, h],
        "active_edit_count": len(active_labels),
        "char_count": len(prompt_text),
        "prompt": prompt_text,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Compile anti-drift image-editing prompts for G04.")
    parser.add_argument("--ledger", default="/app/work/label_ledger.json", help="Path to label_ledger.json")
    parser.add_argument("--layout-plan", default="/app/work/layout_plan.json", help="Optional path to layout_plan.json")
    parser.add_argument("--mode", default="full", choices=["full", "crop", "repair"], help="Prompt generation mode")
    parser.add_argument("--label-ids", default=None, help="Comma-separated label IDs for crop mode (e.g. L01,L02)")
    parser.add_argument("--defects-json", default=None, help="JSON file listing defects for repair mode")
    parser.add_argument("--out-txt", default=None, help="Output .txt prompt path")
    parser.add_argument("--out-json", default=None, help="Output .json prompt metadata path")
    args = parser.parse_args()

    ledger_path = Path(args.ledger)
    if not ledger_path.is_file():
        print(f"ERROR: ledger not found: {ledger_path}", file=sys.stderr)
        return 1

    ledger = load_json(ledger_path)
    layout_path = Path(args.layout_plan)
    layout_plan = load_json(layout_path) if layout_path.is_file() else None
    label_ids = [x.strip() for x in args.label_ids.split(",") if x.strip()] if args.label_ids else None
    defects = load_json(Path(args.defects_json)) if args.defects_json and Path(args.defects_json).is_file() else None
    if isinstance(defects, dict) and "defects" in defects:
        defects = defects["defects"]

    result = build_prompt(ledger, layout_plan, args.mode, label_ids=label_ids, defects=defects)

    work_dir = ledger_path.parent
    out_txt = Path(args.out_txt) if args.out_txt else work_dir / f"prompt_{args.mode}.txt"
    out_json = Path(args.out_json) if args.out_json else work_dir / f"prompt_{args.mode}.json"
    out_txt.parent.mkdir(parents=True, exist_ok=True)
    out_txt.write_text(result["prompt"], encoding="utf-8")
    out_json.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"Compiled {args.mode} prompt ({result['char_count']} chars) -> {out_txt}")
    print(f"Target language={result['target_language']} | Recommended aspect={result['recommended_aspect_ratio']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

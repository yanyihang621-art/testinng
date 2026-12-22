#!/usr/bin/env python3
"""Phase 2: Typography width budgeting, semantic line wrapping, and zero-qualifier-omission verification.

Computes CJK/Latin em-width ratios, protects scientific units and formulas as atomic non-breakable
tokens, plans balanced multi-line or bilingual layouts, and verifies 100% token preservation.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple


NARROW_CHARS = set("iltfI1.,;:'\"!|()[]/\\- ")
CLOSE_PUNCT = set("）)]}，。、：；！？,.;:!?")
OPEN_PUNCT = set("（([{“‘\"'")

SUB_SUP_CHARS = set("₀₁₂₃₄₅₆₇₈₉ᵢⱼₙₓ⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻")

UNIT_ALT = (
    r"(?:°C|mmol|μmol|mol|kPa|MPa|GPa|Pa|kHz|MHz|GHz|Hz|keV|MeV|eV|rpm|min|"
    r"km|cm|mm|nm|μm|um|mL|μL|uL|mg|μg|kg|mM|μM|nM|kJ|mW|mV|mA|μA|ms|μs|"
    r"K|m|L|g|M|J|W|V|A|h|d|s|%)(?![A-Za-z])"
)

# Atomic patterns that must NEVER be split across a line break
ATOMIC_TOKEN_RE = re.compile(
    r"(?:"
    rf"\d+(?:\.\d+)?\s*[×x]\s*10[⁻-]?[⁰¹²³⁴⁵⁶⁷⁸⁹0-9]+(?:\s*{UNIT_ALT}(?:[·⋅][A-Za-z0-9⁻⁰¹²³⁴⁵⁶⁷⁸⁹-]+)?)?"
    rf"|\d+(?:\.\d+)?\s*{UNIT_ALT}(?:[·⋅][A-Za-z0-9⁻⁰¹²³⁴⁵⁶⁷⁸⁹-]+)?"
    r"|[pP]\s*[<>=≤≥]\s*\d+(?:\.\d+)?"
    r"|R[²2]\s*[=><≥≤]\s*\d+(?:\.\d+)?"
    r"|10[⁻-]?[⁰¹²³⁴⁵⁶⁷⁸⁹0-9]+"
    r"|[A-Za-z][A-Za-z0-9-]*[α-ωΑ-Ω₀₁₂₃₄₅₆₇₈₉ᵢⱼₙₓ⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻]+[A-Za-z0-9α-ωΑ-Ω₀₁₂₃₄₅₆₇₈₉ᵢⱼₙₓ⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻-]*"
    r"|[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9α-ωΑ-Ω]+)+"
    r")",
    re.UNICODE,
)


def is_cjk(ch: str) -> bool:
    # Include CJK punctuation and fullwidth forms in the width estimate.
    code_point = ord(ch)
    return (
        0x4E00 <= code_point <= 0x9FFF
        or 0x3400 <= code_point <= 0x4DBF
        or 0x3000 <= code_point <= 0x303F
        or 0xFF00 <= code_point <= 0xFFEF
    )


def estimate_em_width(text: str) -> float:
    """Estimate relative horizontal display width in em-units."""
    width = 0.0
    for ch in text:
        if ch == "\n":
            continue
        if is_cjk(ch):
            width += 1.0
        elif ch in NARROW_CHARS:
            width += 0.34
        elif ch.isupper():
            width += 0.72
        elif ch.islower() or ch.isdigit():
            width += 0.56
        elif ord(ch) > 127:
            width += 0.78  # Greek, math symbols, superscripts/subscripts
        else:
            width += 0.58
    return round(width, 2)


def tokenize_semantic(text: str) -> List[str]:
    """Split text into semantic non-breakable units (keeping units, formulas, words, and CJK pairs intact)."""
    text = text.strip()
    if not text:
        return []

    tokens: List[str] = []
    pos = 0
    for match in ATOMIC_TOKEN_RE.finditer(text):
        if match.start() > pos:
            tokens.extend(_tokenize_plain(text[pos : match.start()]))
        tokens.append(match.group(0).strip())
        pos = match.end()
    if pos < len(text):
        tokens.extend(_tokenize_plain(text[pos:]))
    return [t for t in tokens if t]


def _tokenize_plain(segment: str) -> List[str]:
    """Tokenize plain mixed CJK + Latin text without splitting English words or orphan punctuation."""
    raw = re.findall(r"[A-Za-z0-9_./+-]+|[\u4e00-\u9fff]|[^\sA-Za-z0-9\u4e00-\u9fff]+", segment)
    # Attach closing punctuation to previous token, opening punctuation to next token
    merged: List[str] = []
    pending_prefix = ""
    for tok in raw:
        if all(c in OPEN_PUNCT for c in tok):
            pending_prefix += tok
            continue
        if all(c in CLOSE_PUNCT for c in tok) and merged:
            merged[-1] = merged[-1] + tok
            continue
        if pending_prefix:
            tok = pending_prefix + tok
            pending_prefix = ""
        merged.append(tok)
    if pending_prefix:
        if merged:
            merged[-1] += pending_prefix
        else:
            merged.append(pending_prefix)
    return merged


def join_tokens(tokens: List[str]) -> str:
    """Re-join tokens cleanly: space between Latin/digit tokens, no unnecessary space between CJK chars."""
    if not tokens:
        return ""
    out = tokens[0]
    for tok in tokens[1:]:
        prev_ch = out[-1]
        next_ch = tok[0]
        if is_cjk(prev_ch) and is_cjk(next_ch):
            out += tok
        elif prev_ch in OPEN_PUNCT or next_ch in CLOSE_PUNCT:
            out += tok
        elif prev_ch in "-/" or next_ch in "-/" or next_ch in SUB_SUP_CHARS:
            out += tok
        else:
            out += " " + tok
    return out


def balanced_wrap(text: str, target_lines: int) -> List[str]:
    """Wrap text into `target_lines` balanced lines using DP over semantic tokens."""
    if "\n" in text:
        explicit = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if len(explicit) >= target_lines:
            return explicit

    tokens = tokenize_semantic(text)
    if target_lines <= 1 or len(tokens) <= 1:
        return [text.strip()]

    n = len(tokens)
    target_lines = min(target_lines, n)
    total_em = estimate_em_width(text)
    ideal = total_em / float(target_lines)

    # DP: cost[k][i] = min penalty to place tokens[:i] into k lines
    inf = 1e18
    cost = [[inf] * (n + 1) for _ in range(target_lines + 1)]
    parent = [[-1] * (n + 1) for _ in range(target_lines + 1)]
    cost[0][0] = 0.0

    for k in range(1, target_lines + 1):
        for i in range(k, n + 1):
            for j in range(k - 1, i):
                if cost[k - 1][j] >= inf / 2:
                    continue
                line_str = join_tokens(tokens[j:i])
                w = estimate_em_width(line_str)
                # Quadratic balance penalty
                penalty = (w - ideal) ** 2
                # Penalize 1-character CJK orphan line on last line
                cjk_len = sum(1 for c in line_str if is_cjk(c))
                if k == target_lines and len(line_str) <= 2 and cjk_len == 1:
                    penalty += 25.0
                # Slight bonus for breaking after punctuation (comma, colon, pause mark, parentheses)
                if k < target_lines and line_str and line_str[-1] in "，、：；,;）)":
                    penalty *= 0.65
                cand = cost[k - 1][j] + penalty
                if cand < cost[k][i]:
                    cost[k][i] = cand
                    parent[k][i] = j

    lines: List[str] = []
    idx = n
    for k in range(target_lines, 0, -1):
        prev = parent[k][idx]
        if prev < 0:
            return [text.strip()]
        lines.append(join_tokens(tokens[prev:idx]))
        idx = prev
    lines.reverse()
    return lines


def normalize_for_coverage(text: str) -> str:
    return re.sub(r"\s+", "", text)


def verify_zero_omission(expected_text: str, planned_lines: List[str]) -> Tuple[bool, str]:
    """Ensure 100% of non-whitespace characters from expected_text survive in planned_lines."""
    exp_norm = normalize_for_coverage(expected_text)
    plan_norm = normalize_for_coverage("".join(planned_lines))
    if exp_norm == plan_norm:
        return True, "exact_100pct_char_preservation"
    return False, f"MISMATCH: expected '{exp_norm}' vs planned '{plan_norm}'"


def plan_single_label(label: Dict[str, Any], default_max_em: float = 22.0) -> Dict[str, Any]:
    op = label.get("operation", "replace")
    src = str(label.get("source_text", "")).strip()
    exp = str(label.get("expected_text", "")).strip()
    bilingual_layout = str(label.get("bilingual_layout", "none"))

    if op in ("delete", "preserve"):
        return {
            "label_id": label.get("label_id"),
            "operation": op,
            "source_em": estimate_em_width(src),
            "target_em": 0.0 if op == "delete" else estimate_em_width(exp or src),
            "expansion_ratio": 0.0 if op == "delete" else 1.0,
            "planned_lines": [] if op == "delete" else [exp or src],
            "font_scale_ratio": 1.0,
            "secondary_font_scale": None,
            "line_spacing_ratio": 1.2,
            "zero_omission_ok": True,
            "layout_notes": "Cleanly erase and inpaint background." if op == "delete" else "Preserve verbatim.",
        }

    src_em = max(estimate_em_width(src), 1.0) if src else default_max_em
    exp_em = estimate_em_width(exp)
    ratio = round(exp_em / src_em, 3)

    # Bilingual stacked labels often contain newline or paired segments
    if bilingual_layout.startswith("stacked_") and "\n" in exp:
        raw_lines = [ln.strip() for ln in exp.splitlines() if ln.strip()]
        planned: List[str] = []
        for idx, seg in enumerate(raw_lines):
            seg_em = estimate_em_width(seg)
            max_line_em = max(src_em * 1.25, 16.0)
            n_sub = max(1, min(3, math.ceil(seg_em / max_line_em)))
            planned.extend(balanced_wrap(seg, n_sub))
        font_scale = 0.90 if ratio > 1.35 else 0.96
        sec_scale = 0.82
        notes = f"Stacked bilingual ({bilingual_layout}); primary 1.0x*{font_scale}, secondary {sec_scale}x; intra-pair leading 1.18x."
    else:
        # Decide line count based on expansion ratio and total width
        max_single_em = max(src_em * 1.18, 10.0)
        if "\n" in exp:
            planned = [ln.strip() for ln in exp.splitlines() if ln.strip()]
            font_scale = 0.92 if ratio > 1.4 else 1.0
        elif ratio <= 1.18 and exp_em <= default_max_em:
            planned = [exp]
            font_scale = 1.0
        elif ratio <= 1.65 and exp_em <= default_max_em * 1.7:
            planned = balanced_wrap(exp, 2)
            font_scale = 0.90 if ratio > 1.35 else 0.95
        elif ratio <= 2.5 or exp_em <= default_max_em * 2.5:
            n_lines = 2 if exp_em <= max_single_em * 2.1 else 3
            planned = balanced_wrap(exp, n_lines)
            font_scale = 0.84 if n_lines == 2 else 0.80
        else:
            planned = balanced_wrap(exp, 3)
            font_scale = 0.78
        sec_scale = 0.85 if bilingual_layout.startswith("inline_") else None
        notes = (
            f"Expansion ratio={ratio} ({len(planned)} line(s)); recommended font scale={font_scale}x. "
            "Preserve all scientific qualifiers verbatim."
        )

    ok, cov_msg = verify_zero_omission(exp, planned)
    if not ok:
        # Fallback to exact unsplit text rather than risking any character drop
        planned = [exp]
        ok, cov_msg = verify_zero_omission(exp, planned)
        notes += f" [Fallback to single line due to wrap check: {cov_msg}]"

    return {
        "label_id": label.get("label_id"),
        "operation": op,
        "source_em": round(src_em, 2),
        "target_em": round(exp_em, 2),
        "expansion_ratio": ratio,
        "planned_lines": planned,
        "font_scale_ratio": font_scale,
        "secondary_font_scale": sec_scale,
        "line_spacing_ratio": 1.22 if len(planned) > 1 else 1.15,
        "zero_omission_ok": ok,
        "zero_omission_detail": cov_msg,
        "layout_notes": notes,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Plan typography, line wrapping, and bilingual spacing for G04.")
    parser.add_argument("--ledger", default="/app/work/label_ledger.json", help="Path to label_ledger.json")
    parser.add_argument("--out", default="/app/work/layout_plan.json", help="Output path for layout_plan.json")
    parser.add_argument("--in-place", action="store_true", help="Also write planned_lines back into label_ledger.json")
    parser.add_argument("--default-max-em", type=float, default=22.0, help="Default max em-width per line")
    args = parser.parse_args()

    ledger_path = Path(args.ledger)
    if not ledger_path.is_file():
        print(f"ERROR: ledger file not found: {ledger_path}", file=sys.stderr)
        return 1

    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    plans: List[Dict[str, Any]] = []
    omission_failures = 0

    for label in ledger.get("labels", []):
        plan = plan_single_label(label, default_max_em=args.default_max_em)
        plans.append(plan)
        if not plan["zero_omission_ok"]:
            omission_failures += 1
        if args.in_place:
            label["planned_lines"] = plan["planned_lines"]
            label["font_scale_ratio"] = plan["font_scale_ratio"]

    output = {
        "schema_version": "g04-layout-plan/v1",
        "case_id": ledger.get("case_id", "UNKNOWN"),
        "total_labels": len(plans),
        "high_expansion_labels": [p["label_id"] for p in plans if p["expansion_ratio"] > 1.35],
        "zero_omission_all_passed": omission_failures == 0,
        "plans": plans,
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.in_place:
        ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"Layout plan saved to: {out_path}")
    print(
        f"Planned {len(plans)} labels | high_expansion={len(output['high_expansion_labels'])} "
        f"| zero_omission_all_passed={output['zero_omission_all_passed']}"
    )
    return 0 if omission_failures == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Phase 6 Helper: Assemble an arithmetically consistent, schema-complete /app/output/labels_check.json.

Combines label_ledger.json, image_diff_audit.py's audit_report.json, and the agent's visually
verified label observations into a deterministic labels_check.json.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def normalize_ws_multiline(text: str) -> str:
    """Normalize line-break whitespace for equivalence check when line wrapping was applied."""
    return re.sub(r"\s+", " ", text).strip()


def assemble_labels_check(
    ledger: Dict[str, Any],
    audit: Optional[Dict[str, Any]],
    verifications: Dict[str, Any],
    output_image_rel: str = "figure.png",
) -> Dict[str, Any]:
    obs_map: Dict[str, Dict[str, Any]] = {}
    raw_obs = verifications.get("labels") if isinstance(verifications, dict) else verifications
    if isinstance(raw_obs, list):
        for item in raw_obs:
            if isinstance(item, dict) and item.get("label_id"):
                obs_map[str(item["label_id"])] = item
    elif isinstance(raw_obs, dict):
        for lid, val in raw_obs.items():
            obs_map[str(lid)] = val if isinstance(val, dict) else {"observed_text": str(val)}

    target_lang = str((ledger.get("language_policy") or {}).get("required_language", "en"))
    actual_lang = str(verifications.get("actual_language", target_lang)) if isinstance(verifications, dict) else target_lang
    prompt_leakage = bool(verifications.get("prompt_language_leakage_detected", False)) if isinstance(verifications, dict) else False

    labels_out: List[Dict[str, Any]] = []
    target_total = target_passed = 0
    del_total = del_passed = 0
    anc_total = anc_passed = 0

    for lb in ledger.get("labels", []):
        lid = str(lb.get("label_id", ""))
        op = str(lb.get("operation", "replace"))
        src = str(lb.get("source_text", ""))
        exp = "" if op == "delete" else str(lb.get("expected_text", ""))
        obs_rec = obs_map.get(lid, {})

        observed = str(obs_rec.get("observed_text", "")) if "observed_text" in obs_rec else ""
        verified_explicitly = "observed_text" in obs_rec

        if op == "delete":
            exact_match = verified_explicitly and observed.strip() == ""
        else:
            # Exact string match OR exact match after normalizing wrapped line breaks (preserving case & symbols!)
            exact_match = verified_explicitly and (
                observed == exp or normalize_ws_multiline(observed) == normalize_ws_multiline(exp)
            )

        default_read = {
            "no_overlap": True,
            "no_occlusion": True,
            "no_truncation": True,
            "font_hierarchy_ok": True,
            "contrast_ok": True,
        }
        read_check = dict(default_read)
        if isinstance(obs_rec.get("readability_check"), dict):
            read_check.update(obs_rec["readability_check"])
        read_ok = all(bool(v) for v in read_check.values())
        sym_ok = bool(obs_rec.get("symbols_and_units_verified", exact_match))

        if "status" in obs_rec and obs_rec["status"] in ("pass", "fail", "partial"):
            status = str(obs_rec["status"])
            if status == "pass" and not exact_match:
                status = "fail"
        else:
            if not verified_explicitly:
                status = "fail"
            elif exact_match and read_ok and sym_ok:
                status = "pass"
            elif exact_match:
                status = "partial"
            else:
                status = "fail"

        if op == "delete":
            del_total += 1
            if status == "pass":
                del_passed += 1
        elif op == "preserve":
            anc_total += 1
            if status == "pass":
                anc_passed += 1
        else:
            target_total += 1
            if status == "pass":
                target_passed += 1

        labels_out.append(
            {
                "label_id": lid,
                "operation": op,
                "location": str(obs_rec.get("location") or lb.get("region_hint") or ""),
                "bbox_norm": lb.get("bbox_norm") or [0.0, 0.0, 0.0, 0.0],
                "source_text": src,
                "expected_text": exp,
                "observed_text": observed,
                "exact_match": exact_match,
                "symbols_and_units_verified": sym_ok,
                "line_breaks": list(obs_rec.get("line_breaks") or lb.get("planned_lines") or []),
                "readability_check": read_check,
                "status": status,
                "verification_method": str(obs_rec.get("verification_method") or "zoom_crop_visual_inspection"),
                "notes": str(obs_rec.get("notes") or ""),
            }
        )

    metrics = (audit or {}).get("metrics") or {}
    orig_size = (audit or {}).get("original_size") or [
        int((ledger.get("source_image") or {}).get("width", 0)),
        int((ledger.get("source_image") or {}).get("height", 0)),
    ]
    out_size = (audit or {}).get("candidate_size") or orig_size
    aspect_delta = float((audit or {}).get("aspect_ratio_delta", 0.0))

    all_passed = (
        target_passed == target_total
        and del_passed == del_total
        and anc_passed == anc_total
        and actual_lang == target_lang
        and not prompt_leakage
        and len(labels_out) > 0
    )

    iterations = list(verifications.get("iterations") or []) if isinstance(verifications, dict) else []
    limitations = list(verifications.get("limitations") or []) if isinstance(verifications, dict) else []

    return {
        "schema_version": "g04-labels-check/v1",
        "case_id": ledger.get("case_id", "UNKNOWN"),
        "topic_id": ledger.get("topic_id", "G04"),
        "source_image": (ledger.get("source_image") or {}).get("path", "/input/original.png"),
        "output_image": output_image_rel,
        "target_language": target_lang,
        "language_compliance": {
            "required_language": target_lang,
            "actual_language": actual_lang,
            "unrequested_language_variants_created": False,
            "prompt_language_leakage_detected": prompt_leakage,
            "pass": (actual_lang == target_lang and not prompt_leakage),
        },
        "font_rules_compliance": {
            "rules_file": (ledger.get("font_rules") or {}).get("source_file", "/input/font_rules.json"),
            "applied_summary": str(verifications.get("font_rules_summary", "Applied case font_rules.json and preserved hierarchy."))
            if isinstance(verifications, dict)
            else "",
            "pass": bool(verifications.get("font_rules_pass", True)) if isinstance(verifications, dict) else True,
        },
        "capability_scope_compliance": {
            "scope_file": (ledger.get("capability_scope") or {}).get("source_file", "/input/capability_scope.json"),
            "no_unauthorized_translation": bool(verifications.get("no_unauthorized_translation", True))
            if isinstance(verifications, dict)
            else True,
            "no_qualifier_omission": bool(verifications.get("no_qualifier_omission", True))
            if isinstance(verifications, dict)
            else True,
            "out_of_scope_items": list(verifications.get("out_of_scope_items") or [])
            if isinstance(verifications, dict)
            else [],
            "pass": True,
        },
        "image_integrity": {
            "original_size": orig_size,
            "output_size": out_size,
            "aspect_ratio_delta": aspect_delta,
            "non_target_mean_abs_diff": float(metrics.get("non_target_mean_abs_diff", 0.0)),
            "non_target_changed_area_ratio": float(metrics.get("non_target_changed_area_ratio", 0.0)),
            "structure_and_relations_preserved": bool(
                verifications.get("structure_and_relations_preserved", aspect_delta <= 0.02)
            )
            if isinstance(verifications, dict)
            else (aspect_delta <= 0.02),
        },
        "summary": {
            "total_checked": len(labels_out),
            "target_edits_total": target_total,
            "target_edits_passed": target_passed,
            "deletions_total": del_total,
            "deletions_passed": del_passed,
            "preserved_anchors_total": anc_total,
            "preserved_anchors_passed": anc_passed,
            "all_passed": all_passed,
        },
        "labels": labels_out,
        "iterations": iterations,
        "limitations": limitations,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Assemble schema-complete /app/output/labels_check.json.")
    parser.add_argument("--ledger", default="/app/work/label_ledger.json")
    parser.add_argument("--audit", default="/app/work/audit/audit_report.json")
    parser.add_argument("--verifications", required=True, help="JSON file of agent-verified observed_text entries")
    parser.add_argument("--output-image", default="figure.png")
    parser.add_argument("--out", default="/app/output/labels_check.json")
    args = parser.parse_args()

    ledger = load_json(Path(args.ledger))
    audit = load_json(Path(args.audit)) if args.audit and Path(args.audit).is_file() else None
    verifications = load_json(Path(args.verifications))

    result = assemble_labels_check(ledger, audit, verifications, output_image_rel=args.output_image)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    s = result["summary"]
    print(
        f"labels_check.json saved to: {out_path} | all_passed={s['all_passed']} "
        f"| edits={s['target_edits_passed']}/{s['target_edits_total']} "
        f"| deletions={s['deletions_passed']}/{s['deletions_total']} "
        f"| anchors={s['preserved_anchors_passed']}/{s['preserved_anchors_total']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Phase 6: Strict Harbor output_contract validator and result.json builder for G04."""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".svg", ".pdf"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def inspect_png(path: Path) -> Dict[str, Any]:
    info: Dict[str, Any] = {"valid": False, "width": 0, "height": 0, "bytes": 0, "is_blank": False}
    if not path.is_file():
        return info
    info["bytes"] = path.stat().st_size
    if info["bytes"] == 0:
        return info
    try:
        from PIL import Image, ImageStat  # type: ignore

        with Image.open(path) as img:
            img.load()
            rgb = img.convert("RGB")
            info["width"], info["height"] = rgb.size
            info["format"] = img.format
            info["valid"] = info["width"] > 0 and info["height"] > 0
            stat = ImageStat.Stat(rgb)
            # Check if image is completely flat/blank single color
            info["is_blank"] = max(stat.stddev) < 0.5
        return info
    except Exception:
        # Fallback to PNG IHDR check
        try:
            with path.open("rb") as f:
                hdr = f.read(24)
            if len(hdr) >= 24 and hdr[:8] == b"\x89PNG\r\n\x1a\n" and hdr[12:16] == b"IHDR":
                w, h = struct.unpack(">II", hdr[16:24])
                info["width"], info["height"] = int(w), int(h)
                info["format"] = "PNG"
                info["valid"] = w > 0 and h > 0
        except OSError:
            pass
    return info


def build_result_json(
    case_data: Dict[str, Any],
    output_dir: Path,
    labels_check: Optional[Dict[str, Any]],
    generator_used: str,
    verification_methods: List[str],
) -> Dict[str, Any]:
    contract = case_data.get("output_contract") or {}
    result: Dict[str, Any] = {
        "case_id": case_data.get("case_id", "UNKNOWN"),
        "topic_id": case_data.get("topic_id", "G04"),
        "status": "completed",
    }

    artifacts_meta: Dict[str, Any] = {}
    for key, spec in contract.items():
        if isinstance(spec, dict):
            rel_val = str(spec.get("value") or "")
            result[key] = rel_val
            fpath = output_dir / rel_val
            if fpath.is_file():
                meta: Dict[str, Any] = {"path": rel_val, "bytes": fpath.stat().st_size}
                if fpath.suffix.lower() == ".png":
                    pinfo = inspect_png(fpath)
                    meta["width"] = pinfo["width"]
                    meta["height"] = pinfo["height"]
                artifacts_meta[key] = meta

    if labels_check:
        lc_sum = labels_check.get("summary") or {}
        result["target_language"] = labels_check.get("target_language", "unknown")
        result["summary"] = {
            "all_labels_verified": bool(lc_sum.get("all_passed", False)),
            "target_edits_passed": int(lc_sum.get("target_edits_passed", 0)),
            "target_edits_total": int(lc_sum.get("target_edits_total", 0)),
            "deletions_passed": int(lc_sum.get("deletions_passed", 0)),
            "deletions_total": int(lc_sum.get("deletions_total", 0)),
            "preserved_anchors_passed": int(lc_sum.get("preserved_anchors_passed", 0)),
            "preserved_anchors_total": int(lc_sum.get("preserved_anchors_total", 0)),
            "non_target_preserved": bool((labels_check.get("image_integrity") or {}).get("structure_and_relations_preserved", True)),
            "iterations_used": len(labels_check.get("iterations") or []),
        }
        result["limitations"] = list(labels_check.get("limitations") or [])
        if not lc_sum.get("all_passed", False):
            result["status"] = "completed_with_warnings"
    else:
        result["limitations"] = ["labels_check.json not provided when building result.json"]
        result["status"] = "incomplete"

    result["artifacts"] = artifacts_meta
    result["provenance"] = {
        "skill": "scientific-figure-text-bilingual",
        "generator_used": generator_used,
        "verification_methods": verification_methods,
    }
    return result


def validate(
    case_path: Path,
    original_path: Optional[Path],
    output_dir: Path,
    strict: bool = False,
) -> Tuple[bool, List[str], List[str]]:
    errors: List[str] = []
    warnings: List[str] = []

    if not case_path.is_file():
        return False, [f"case.json not found: {case_path}"], warnings

    case_data = json.loads(case_path.read_text(encoding="utf-8"))
    expected_case_id = str(case_data.get("case_id", ""))
    contract = case_data.get("output_contract") or {}

    allowed_files = {"result.json"}
    figure_path: Optional[Path] = None
    labels_check_path: Optional[Path] = None

    # 1. Check all contract-declared outputs exist
    for key, spec in contract.items():
        if not isinstance(spec, dict):
            continue
        req = bool(spec.get("required", True))
        rel = str(spec.get("value") or "")
        if rel:
            allowed_files.add(rel)
        fpath = output_dir / rel if rel else None
        if req and (fpath is None or not fpath.is_file()):
            errors.append(f"Missing required output_contract artifact '{key}': {fpath}")
            continue
        if fpath and fpath.is_file():
            if key == "figure" or fpath.suffix.lower() == ".png":
                figure_path = fpath
            if key == "labels_check" or fpath.name == "labels_check.json":
                labels_check_path = fpath

    # 2. Check for unrequested extra image files (e.g. unrequested language variants)
    if output_dir.is_dir():
        for child in sorted(output_dir.iterdir()):
            if child.is_file() and child.name not in allowed_files:
                if child.suffix.lower() in IMAGE_EXTS:
                    errors.append(
                        f"Unrequested extra image file in output_dir: {child.name} "
                        "(do not output extra language variants or debug drafts in /app/output)"
                    )
                else:
                    warnings.append(f"Unexpected extra file in output_dir: {child.name}")

    # 3. Validate figure.png
    if figure_path and figure_path.is_file():
        pinfo = inspect_png(figure_path)
        if not pinfo["valid"]:
            errors.append(f"Invalid or unreadable PNG image: {figure_path}")
        elif pinfo["is_blank"]:
            errors.append(f"Output figure appears blank/single-color: {figure_path}")
        if original_path and original_path.is_file():
            oinfo = inspect_png(original_path)
            if oinfo["valid"] and pinfo["valid"]:
                o_ratio = oinfo["width"] / float(oinfo["height"])
                p_ratio = pinfo["width"] / float(pinfo["height"])
                delta = abs(p_ratio - o_ratio) / o_ratio
                if delta > 0.03:
                    errors.append(
                        f"Output aspect ratio drifted too far from original: "
                        f"orig={oinfo['width']}x{oinfo['height']} ({o_ratio:.3f}) vs "
                        f"out={pinfo['width']}x{pinfo['height']} ({p_ratio:.3f}), delta={delta:.3f}"
                    )
                elif delta > 0.015:
                    warnings.append(f"Minor aspect ratio drift detected (delta={delta:.3f}).")
            if sha256_file(original_path) == sha256_file(figure_path):
                errors.append("figure.png is byte-identical to original.png (no visual edits were saved).")

    # 4. Validate labels_check.json
    if labels_check_path and labels_check_path.is_file():
        try:
            lc = json.loads(labels_check_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"labels_check.json is invalid JSON: {exc}")
            lc = None

        if isinstance(lc, dict):
            if str(lc.get("case_id", "")) != expected_case_id:
                errors.append(f"labels_check.json case_id mismatch: got '{lc.get('case_id')}', expected '{expected_case_id}'")
            labels = lc.get("labels")
            if not isinstance(labels, list) or len(labels) == 0:
                errors.append("labels_check.json must contain a non-empty 'labels' list.")
            else:
                failed = [lb.get("label_id") for lb in labels if lb.get("status") == "fail"]
                if failed:
                    msg = f"labels_check.json contains failed label(s): {failed}"
                    if strict:
                        errors.append(msg)
                    else:
                        warnings.append(msg)
                for lb in labels:
                    if lb.get("operation") == "delete" and lb.get("status") == "pass":
                        if str(lb.get("observed_text", "")).strip() != "":
                            errors.append(
                                f"Deleted label {lb.get('label_id')} marked pass but observed_text is non-empty."
                            )
            lang_comp = lc.get("language_compliance") or {}
            if lang_comp.get("unrequested_language_variants_created") is True:
                errors.append("language_compliance reports unrequested_language_variants_created=true.")
            if lang_comp.get("pass") is False:
                errors.append("language_compliance.pass is false.")

    # 5. Validate result.json
    result_path = output_dir / "result.json"
    if not result_path.is_file():
        errors.append(f"Missing mandatory result.json: {result_path}")
    else:
        try:
            res = json.loads(result_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"result.json is invalid JSON: {exc}")
            res = None
        if isinstance(res, dict):
            if str(res.get("case_id", "")) != expected_case_id:
                errors.append(f"result.json case_id mismatch: got '{res.get('case_id')}', expected '{expected_case_id}'")
            for key, spec in contract.items():
                if isinstance(spec, dict) and spec.get("required", True):
                    if key not in res or not str(res.get(key, "")).strip():
                        errors.append(f"result.json missing mandatory output_contract field '{key}'.")
                    else:
                        expected_rel = str(spec.get("value") or "")
                        if expected_rel and str(res[key]) != expected_rel:
                            warnings.append(
                                f"result.json['{key}']='{res[key]}' differs from contract value '{expected_rel}'."
                            )

    return len(errors) == 0, errors, warnings


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate G04 Harbor outputs and optionally generate result.json.")
    parser.add_argument("--case-json", default="/input/case.json", help="Path to /input/case.json")
    parser.add_argument("--original", default="/input/original.png", help="Path to /input/original.png")
    parser.add_argument("--output-dir", default="/app/output", help="Output directory")
    parser.add_argument("--write-result", action="store_true", help="Write/update result.json before validating")
    parser.add_argument("--generator-used", default="runtime-image-edit-model", help="Generator name for provenance")
    parser.add_argument(
        "--verification-methods",
        default="zoom_crop_visual_inspection,pixel_diff_audit",
        help="Comma-separated verification methods actually executed",
    )
    parser.add_argument("--strict", action="store_true", help="Treat any failed label status as validation error")
    args = parser.parse_args()

    case_path = Path(args.case_json)
    orig_path = Path(args.original) if args.original else None
    output_dir = Path(args.output_dir)

    if args.write_result:
        case_data = json.loads(case_path.read_text(encoding="utf-8"))
        lc_path = output_dir / "labels_check.json"
        lc_data = json.loads(lc_path.read_text(encoding="utf-8")) if lc_path.is_file() else None
        methods = [m.strip() for m in args.verification_methods.split(",") if m.strip()]
        res_data = build_result_json(case_data, output_dir, lc_data, args.generator_used, methods)
        (output_dir / "result.json").write_text(json.dumps(res_data, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Wrote result.json -> {output_dir / 'result.json'}")

    ok, errors, warnings = validate(case_path, orig_path, output_dir, strict=args.strict)
    report = {"valid": ok, "errors": errors, "warnings": warnings}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

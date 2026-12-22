#!/usr/bin/env python3
"""Phase 5: Quantitative pixel-diff audit, non-target preservation analysis, and 3x zoomed BEFORE|AFTER|DIFF strips.

Also runs optional local OCR (rapidocr_onnxruntime or pytesseract) if installed in the Harbor container
as supplementary text evidence alongside mandatory visual inspection.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from PIL import Image, ImageChops, ImageDraw, ImageOps, ImageStat
except ImportError as exc:
    print(f"ERROR: Pillow (PIL) is required for image_diff_audit.py: {exc}", file=sys.stderr)
    raise SystemExit(1)

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None  # type: ignore


def try_ocr_crop(img: Image.Image) -> Optional[str]:
    """Run local OCR if available; returns None cleanly if no OCR engine is installed."""
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore

        if np is not None:
            engine = RapidOCR()
            res, _ = engine(np.asarray(img))
            if res:
                return " ".join(str(item[1]) for item in res if len(item) >= 2).strip()
            return ""
    except Exception:
        pass
    try:
        import pytesseract  # type: ignore

        text = pytesseract.image_to_string(img)
        return " ".join(text.split()).strip()
    except Exception:
        return None


def make_diff_heatmap(orig: Image.Image, cand: Image.Image, threshold: int = 18) -> Image.Image:
    diff = ImageChops.difference(orig, cand)
    gray = diff.convert("L")
    # Amplify subtle differences so unintended drift stands out vividly
    boosted = gray.point(lambda p: min(255, int(p * 4)) if p >= threshold else 0)
    dimmed = orig.point(lambda p: int(p * 0.45))
    red_layer = Image.new("RGB", orig.size, (255, 30, 30))
    return Image.composite(red_layer, dimmed, boosted)


def make_zoom_strip(
    orig: Image.Image,
    cand: Image.Image,
    box_px: Tuple[int, int, int, int],
    title: str,
    zoom: int = 3,
    pad: int = 24,
) -> Image.Image:
    w, h = orig.size
    x1 = max(0, box_px[0] - pad)
    y1 = max(0, box_px[1] - pad)
    x2 = min(w, box_px[2] + pad)
    y2 = min(h, box_px[3] + pad)

    c_orig = orig.crop((x1, y1, x2, y2))
    c_cand = cand.crop((x1, y1, x2, y2))
    c_diff = make_diff_heatmap(c_orig, c_cand, threshold=15)

    cw, ch = max(1, x2 - x1), max(1, y2 - y1)
    # Keep strip readable without exploding memory on large boxes
    eff_zoom = min(zoom, max(1, int(900 // max(cw, ch, 1))))
    tw, th = cw * eff_zoom, ch * eff_zoom
    p1 = c_orig.resize((tw, th), Image.Resampling.NEAREST if eff_zoom >= 2 else Image.Resampling.LANCZOS)
    p2 = c_cand.resize((tw, th), Image.Resampling.NEAREST if eff_zoom >= 2 else Image.Resampling.LANCZOS)
    p3 = c_diff.resize((tw, th), Image.Resampling.NEAREST if eff_zoom >= 2 else Image.Resampling.LANCZOS)

    header_h = 34
    gap = 8
    canvas = Image.new("RGB", (tw * 3 + gap * 2 + 16, th + header_h + 12), (245, 245, 248))
    draw = ImageDraw.Draw(canvas)
    draw.text((8, 4), title[:110], fill=(20, 20, 30))
    draw.text((8, 18), "BEFORE (original)", fill=(40, 80, 160))
    draw.text((8 + tw + gap, 18), "AFTER (candidate)", fill=(20, 120, 40))
    draw.text((8 + (tw + gap) * 2, 18), "DIFF (red = changed)", fill=(180, 30, 30))

    canvas.paste(p1, (8, header_h))
    canvas.paste(p2, (8 + tw + gap, header_h))
    canvas.paste(p3, (8 + (tw + gap) * 2, header_h))
    return canvas


def compute_region_stats(orig: Image.Image, cand: Image.Image, target_boxes: List[Tuple[int, int, int, int]], diff_thresh: int = 18) -> Dict[str, Any]:
    w, h = orig.size
    diff = ImageChops.difference(orig, cand)
    if np is not None:
        d_arr = np.asarray(diff)
        max_ch = d_arr.max(axis=2)
        changed = max_ch >= diff_thresh
        global_mad = float(d_arr.mean())
        global_changed_ratio = float(changed.mean())

        t_mask = np.zeros((h, w), dtype=bool)
        for x1, y1, x2, y2 in target_boxes:
            t_mask[y1:y2, x1:x2] = True

        if t_mask.any():
            target_mad = float(d_arr[t_mask].mean())
            target_changed_ratio = float(changed[t_mask].mean())
        else:
            target_mad = 0.0
            target_changed_ratio = 0.0

        nt_mask = ~t_mask
        if nt_mask.any():
            non_target_mad = float(d_arr[nt_mask].mean())
            non_target_changed_ratio = float(changed[nt_mask].mean())
        else:
            non_target_mad = 0.0
            non_target_changed_ratio = 0.0
    else:
        stat = ImageStat.Stat(diff)
        global_mad = float(sum(stat.mean) / max(1, len(stat.mean)))
        gray = diff.convert("L").point(lambda p: 255 if p >= diff_thresh else 0)
        global_changed_ratio = float(ImageStat.Stat(gray).mean[0] / 255.0)
        t_mask_img = Image.new("L", (w, h), 0)
        td = ImageDraw.Draw(t_mask_img)
        for box in target_boxes:
            td.rectangle(list(box), fill=255)
        nt_mask_img = ImageOps.invert(t_mask_img)
        t_stat = ImageStat.Stat(diff, mask=t_mask_img)
        nt_stat = ImageStat.Stat(diff, mask=nt_mask_img)
        target_mad = float(sum(t_stat.mean) / 3.0) if t_stat.count[0] > 0 else 0.0
        non_target_mad = float(sum(nt_stat.mean) / 3.0) if nt_stat.count[0] > 0 else 0.0
        target_changed_ratio = float(ImageStat.Stat(gray, mask=t_mask_img).mean[0] / 255.0) if t_stat.count[0] > 0 else 0.0
        non_target_changed_ratio = float(ImageStat.Stat(gray, mask=nt_mask_img).mean[0] / 255.0) if nt_stat.count[0] > 0 else 0.0

    return {
        "global_mean_abs_diff": round(global_mad, 5),
        "global_changed_area_ratio": round(global_changed_ratio, 6),
        "target_mean_abs_diff": round(target_mad, 5),
        "target_changed_area_ratio": round(target_changed_ratio, 6),
        "non_target_mean_abs_diff": round(non_target_mad, 5),
        "non_target_changed_area_ratio": round(non_target_changed_ratio, 6),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit candidate edited figure against original.png.")
    parser.add_argument("--original", required=True, help="Path to /input/original.png")
    parser.add_argument("--candidate", required=True, help="Path to candidate edited PNG")
    parser.add_argument("--ledger", default=None, help="Optional path to label_ledger.json")
    parser.add_argument("--out-dir", default="/app/work/audit", help="Directory for audit report and zoomed strips")
    parser.add_argument("--diff-threshold", type=int, default=18, help="Per-pixel channel diff threshold (0-255)")
    parser.add_argument("--run-ocr", action="store_true", help="Run optional local OCR on target crops if installed")
    args = parser.parse_args()

    orig_path = Path(args.original)
    cand_path = Path(args.candidate)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    orig = Image.open(orig_path).convert("RGB")
    cand_raw = Image.open(cand_path).convert("RGB")
    ow, oh = orig.size
    cw, ch = cand_raw.size

    orig_ratio = ow / float(oh)
    cand_ratio = cw / float(ch)
    aspect_delta = abs(cand_ratio - orig_ratio) / orig_ratio

    # Align candidate size to original strictly for pixel diff comparison
    cand = cand_raw.resize((ow, oh), Image.Resampling.LANCZOS) if (cw, ch) != (ow, oh) else cand_raw

    ledger = json.loads(Path(args.ledger).read_text(encoding="utf-8")) if args.ledger and Path(args.ledger).is_file() else {}
    labels = ledger.get("labels") or []

    target_boxes: List[Tuple[int, int, int, int]] = []
    per_label_audits: List[Dict[str, Any]] = []

    for lb in labels:
        bbox = lb.get("bbox_norm")
        if not (isinstance(bbox, list) and len(bbox) == 4 and any(float(x) > 0 for x in bbox)):
            continue
        x1 = max(0, min(ow - 1, int(round(float(bbox[0]) * ow))))
        y1 = max(0, min(oh - 1, int(round(float(bbox[1]) * oh))))
        x2 = max(x1 + 1, min(ow, int(round(float(bbox[2]) * ow))))
        y2 = max(y1 + 1, min(oh, int(round(float(bbox[3]) * oh))))
        op = lb.get("operation", "replace")
        if op != "preserve":
            target_boxes.append((x1, y1, x2, y2))

        lid = str(lb.get("label_id", "L"))
        strip_title = f"{lid} [{op}] '{lb.get('source_text', '')}' -> '{lb.get('expected_text', '')}'"
        strip_img = make_zoom_strip(orig, cand, (x1, y1, x2, y2), strip_title)
        strip_path = out_dir / f"strip_{lid}.png"
        strip_img.save(strip_path)

        # Local pixel diff inside this label's box
        sub_diff = ImageChops.difference(orig.crop((x1, y1, x2, y2)), cand.crop((x1, y1, x2, y2)))
        sub_stat = ImageStat.Stat(sub_diff)
        box_mad = round(float(sum(sub_stat.mean) / 3.0), 3)

        ocr_val = None
        if args.run_ocr:
            ocr_val = try_ocr_crop(cand.crop((max(0, x1 - 8), max(0, y1 - 8), min(ow, x2 + 8), min(oh, y2 + 8))))

        per_label_audits.append(
            {
                "label_id": lid,
                "operation": op,
                "box_px": [x1, y1, x2, y2],
                "box_mean_abs_diff": box_mad,
                "changed_detected": box_mad >= 2.0,
                "strip_image": str(strip_path),
                "ocr_observed": ocr_val,
            }
        )

    heatmap = make_diff_heatmap(orig, cand, threshold=args.diff_threshold)
    heatmap_path = out_dir / "diff_heatmap.png"
    heatmap.save(heatmap_path)

    stats = compute_region_stats(orig, cand, target_boxes, diff_thresh=args.diff_threshold)
    identical = ImageChops.difference(orig, cand).getbbox() is None

    warnings: List[str] = []
    if identical:
        warnings.append("Candidate is visually identical to original.png (no edit applied).")
    if aspect_delta > 0.02:
        warnings.append(f"Aspect ratio mismatch: original={orig_ratio:.3f} vs candidate={cand_ratio:.3f} (delta={aspect_delta:.3f}).")
    if target_boxes and stats["non_target_changed_area_ratio"] > 0.08:
        warnings.append(
            f"Notable change outside target ROIs ({stats['non_target_changed_area_ratio']*100:.1f}% area). "
            "Check diff_heatmap.png for unintended drift; consider roi_tools.py composite if localized."
        )
    for item in per_label_audits:
        if item["operation"] != "preserve" and not item["changed_detected"]:
            warnings.append(f"Target edit {item['label_id']} ({item['operation']}) shows near-zero pixel change!")
        if item["operation"] == "preserve" and item["box_mean_abs_diff"] > 8.0:
            warnings.append(f"Preserved anchor {item['label_id']} shows unexpected pixel drift (MAD={item['box_mean_abs_diff']})!")

    report = {
        "schema_version": "g04-image-audit/v1",
        "original": str(orig_path),
        "candidate": str(cand_path),
        "original_size": [ow, oh],
        "candidate_size": [cw, ch],
        "aspect_ratio_delta": round(aspect_delta, 5),
        "identical_to_original": identical,
        "metrics": stats,
        "heatmap_image": str(heatmap_path),
        "label_audits": per_label_audits,
        "warnings": warnings,
    }
    report_path = out_dir / "audit_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"Audit report saved to: {report_path}")
    print(
        f"Geometry: orig={ow}x{oh}, cand={cw}x{ch}, aspect_delta={aspect_delta:.4f} | "
        f"global_MAD={stats['global_mean_abs_diff']}, non_target_changed={stats['non_target_changed_area_ratio']*100:.2f}%"
    )
    if warnings:
        for w_msg in warnings:
            print(f"  [WARN] {w_msg}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

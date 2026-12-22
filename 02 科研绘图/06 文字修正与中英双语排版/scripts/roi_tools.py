#!/usr/bin/env python3
"""Phase 4 Helper: Coordinate grid overlay, high-res context crops, inspection tiles, and aligned feather compositing.

Requires Pillow (and optional NumPy for fast alignment/seam computation, with pure-Pillow fallback).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageStat
except ImportError as exc:
    print(f"ERROR: Pillow (PIL) is required for roi_tools.py: {exc}", file=sys.stderr)
    raise SystemExit(1)

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None  # type: ignore


def parse_bbox(bbox_str: str) -> Tuple[float, float, float, float]:
    parts = [float(x.strip()) for x in bbox_str.split(",")]
    if len(parts) != 4:
        raise ValueError(f"Expected 4 comma-separated normalized coords x1,y1,x2,y2; got: {bbox_str}")
    x1, y1, x2, y2 = parts
    x1 = max(0.0, min(1.0, x1))
    y1 = max(0.0, min(1.0, y1))
    x2 = max(0.0, min(1.0, x2))
    y2 = max(0.0, min(1.0, y2))
    if x2 <= x1 or y2 <= y1:
        raise ValueError(f"Invalid bbox (must satisfy x2>x1 and y2>y1): {bbox_str}")
    return x1, y1, x2, y2


def cmd_grid(args: argparse.Namespace) -> int:
    img = Image.open(args.image).convert("RGBA")
    w, h = img.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    step = args.step

    i = 1
    while round(i * step, 4) < 1.0:
        frac = round(i * step, 2)
        x = int(round(frac * w))
        y = int(round(frac * h))
        line_color = (220, 40, 40, 120) if i % 2 == 0 else (40, 100, 220, 90)
        draw.line([(x, 0), (x, h)], fill=line_color, width=max(1, w // 900))
        draw.line([(0, y), (w, y)], fill=line_color, width=max(1, h // 900))
        # Draw clean coordinate tags along top & left edges
        label_x = f"{frac:.1f}"
        draw.rectangle([x + 2, 2, x + 36, 18], fill=(255, 255, 255, 210))
        draw.text((x + 4, 4), label_x, fill=(180, 0, 0, 255))
        draw.rectangle([2, y + 2, 36, y + 18], fill=(255, 255, 255, 210))
        draw.text((4, y + 4), label_x, fill=(0, 60, 180, 255))
        i += 1

    out = Image.alpha_composite(img, overlay).convert("RGB")
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out.save(out_path)
    print(f"Grid overlay ({w}x{h}, step={step}) saved to: {out_path}")
    return 0


def cmd_crop(args: argparse.Namespace) -> int:
    img = Image.open(args.image).convert("RGB")
    w, h = img.size
    tx1, ty1, tx2, ty2 = parse_bbox(args.bbox)

    # Pixel bounds of target box
    tpx1, tpy1 = int(round(tx1 * w)), int(round(ty1 * h))
    tpx2, tpy2 = int(round(tx2 * w)), int(round(ty2 * h))
    tw, th = max(1, tpx2 - tpx1), max(1, tpy2 - tpy1)

    # Generous padding for context around target box
    pad_x = max(int(round(tw * args.pad_ratio)), args.min_pad_px)
    pad_y = max(int(round(th * args.pad_ratio)), args.min_pad_px)
    cx1 = max(0, tpx1 - pad_x)
    cy1 = max(0, tpy1 - pad_y)
    cx2 = min(w, tpx2 + pad_x)
    cy2 = min(h, tpy2 + pad_y)

    # Optional snap toward near-square/4:3 aspect so image-gen models don't distort narrow strips
    if args.square_ish:
        cw, ch = cx2 - cx1, cy2 - cy1
        max_ratio = 1.5
        if cw > ch * max_ratio:
            needed_h = int(math.ceil(cw / max_ratio))
            extra = (needed_h - ch) // 2
            cy1 = max(0, cy1 - extra)
            cy2 = min(h, cy2 + extra)
        elif ch > cw * max_ratio:
            needed_w = int(math.ceil(ch / max_ratio))
            extra = (needed_w - cw) // 2
            cx1 = max(0, cx1 - extra)
            cx2 = min(w, cx2 + extra)

    crop = img.crop((cx1, cy1, cx2, cy2))
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    crop.save(out_path)

    meta = {
        "schema_version": "g04-crop-meta/v1",
        "source_image": str(args.image),
        "source_size": [w, h],
        "crop_image": str(out_path),
        "crop_box_px": [cx1, cy1, cx2, cy2],
        "crop_size": [cx2 - cx1, cy2 - cy1],
        "target_box_norm": [tx1, ty1, tx2, ty2],
        "target_box_px_in_source": [tpx1, tpy1, tpx2, tpy2],
        "target_box_px_in_crop": [tpx1 - cx1, tpy1 - cy1, tpx2 - cx1, tpy2 - cy1],
    }
    meta_path = Path(args.meta) if args.meta else out_path.with_suffix(".meta.json")
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"Context crop ({cx2 - cx1}x{cy2 - cy1}) saved to: {out_path}")
    print(f"Crop metadata saved to: {meta_path}")
    return 0


def cmd_tiles(args: argparse.Namespace) -> int:
    img = Image.open(args.image).convert("RGB")
    w, h = img.size
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    cols, rows = args.cols, args.rows
    overlap = args.overlap
    manifest: List[Dict[str, Any]] = []

    for r in range(rows):
        for c in range(cols):
            x1 = max(0, int(round((c / cols - (overlap if c > 0 else 0.0)) * w)))
            x2 = min(w, int(round(((c + 1) / cols + (overlap if c < cols - 1 else 0.0)) * w)))
            y1 = max(0, int(round((r / rows - (overlap if r > 0 else 0.0)) * h)))
            y2 = min(h, int(round(((r + 1) / rows + (overlap if r < rows - 1 else 0.0)) * h)))
            tile = img.crop((x1, y1, x2, y2))
            tile_path = out_dir / f"tile_r{r+1}_c{c+1}.png"
            tile.save(tile_path)
            manifest.append(
                {
                    "tile": tile_path.name,
                    "row": r + 1,
                    "col": c + 1,
                    "box_px": [x1, y1, x2, y2],
                    "box_norm": [round(x1 / w, 4), round(y1 / h, 4), round(x2 / w, 4), round(y2 / h, 4)],
                }
            )

    (out_dir / "tiles_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Generated {len(manifest)} inspection tiles ({rows}x{cols}) in: {out_dir}")
    return 0


def estimate_shift_np(base_arr: Any, cand_arr: Any, inner_mask: Any, max_shift: int = 8) -> Tuple[int, int]:
    """Find best integer (dx, dy) alignment minimizing MAE on the unchanged outer border ring."""
    h, w, _ = base_arr.shape
    ring = ~inner_mask
    if ring.sum() < 200:
        return 0, 0

    best_score = float("inf")
    best_dx, best_dy = 0, 0
    # Downsample by stride 2 for fast search
    stride = 2 if min(h, w) > 250 else 1
    b_sub = base_arr[::stride, ::stride].astype(np.float32)
    c_sub = cand_arr[::stride, ::stride].astype(np.float32)
    r_sub = ring[::stride, ::stride]
    sh, sw = r_sub.shape
    m = max(1, max_shift // stride)

    for dy in range(-m, m + 1):
        for dx in range(-m, m + 1):
            y1_b, y2_b = max(0, dy), min(sh, sh + dy)
            x1_b, x2_b = max(0, dx), min(sw, sw + dx)
            y1_c, y2_c = max(0, -dy), min(sh, sh - dy)
            x1_c, x2_c = max(0, -dx), min(sw, sw - dx)
            sub_ring = r_sub[y1_b:y2_b, x1_b:x2_b]
            if sub_ring.sum() < 50:
                continue
            diff = np.abs(b_sub[y1_b:y2_b, x1_b:x2_b] - c_sub[y1_c:y2_c, x1_c:x2_c])
            score = float(diff[sub_ring].mean())
            if score < best_score:
                best_score = score
                best_dx, best_dy = dx * stride, dy * stride
    return best_dx, best_dy


def shift_image(img: Image.Image, dx: int, dy: int) -> Image.Image:
    if dx == 0 and dy == 0:
        return img
    return ImageChops.offset(img, dx, dy)


def cmd_composite(args: argparse.Namespace) -> int:
    base = Image.open(args.base).convert("RGB")
    edited = Image.open(args.edited).convert("RGB")
    bw, bh = base.size

    if args.crop_meta:
        meta = json.loads(Path(args.crop_meta).read_text(encoding="utf-8"))
        cx1, cy1, cx2, cy2 = [int(v) for v in meta["crop_box_px"]]
        cw, ch = cx2 - cx1, cy2 - cy1
        edited_resized = edited.resize((cw, ch), Image.Resampling.LANCZOS) if edited.size != (cw, ch) else edited
        base_patch = base.crop((cx1, cy1, cx2, cy2))

        if args.mask_bbox:
            mx1, my1, mx2, my2 = parse_bbox(args.mask_bbox)
            inner = [
                max(0, int(round(mx1 * bw)) - cx1),
                max(0, int(round(my1 * bh)) - cy1),
                min(cw, int(round(mx2 * bw)) - cx1),
                min(ch, int(round(my2 * bh)) - cy1),
            ]
        else:
            inner = [int(v) for v in meta["target_box_px_in_crop"]]
            # Expand slightly around target text box while staying inside crop borders
            margin = max(6, args.feather_px)
            inner = [
                max(margin, inner[0] - margin),
                max(margin, inner[1] - margin),
                min(cw - margin, inner[2] + margin),
                min(ch - margin, inner[3] + margin),
            ]
        if inner[2] <= inner[0] or inner[3] <= inner[1]:
            inner = [args.feather_px, args.feather_px, cw - args.feather_px, ch - args.feather_px]

        dx = dy = 0
        if args.align and np is not None:
            b_arr = np.asarray(base_patch)
            e_arr = np.asarray(edited_resized)
            imask = np.zeros((ch, cw), dtype=bool)
            imask[inner[1] : inner[3], inner[0] : inner[2]] = True
            dx, dy = estimate_shift_np(b_arr, e_arr, imask, max_shift=args.max_shift)
            if dx != 0 or dy != 0:
                edited_resized = shift_image(edited_resized, dx, dy)

        # Build feathered mask strictly inside crop
        mask = Image.new("L", (cw, ch), 0)
        ImageDraw.Draw(mask).rectangle(inner, fill=255)
        if args.feather_px > 0:
            mask = mask.filter(ImageFilter.GaussianBlur(radius=args.feather_px / 2.0))

        blended_patch = Image.composite(edited_resized, base_patch, mask)
        out_img = base.copy()
        out_img.paste(blended_patch, (cx1, cy1))

        # Measure seam delta along the outer edge of inner box
        seam_delta = compute_seam_delta(base_patch, edited_resized, inner, band=max(4, args.feather_px // 2))
        report = {
            "mode": "crop_composite",
            "crop_box_px": [cx1, cy1, cx2, cy2],
            "inner_mask_px": inner,
            "alignment_shift_px": [dx, dy],
            "feather_px": args.feather_px,
            "seam_mean_abs_diff": round(seam_delta, 3),
            "seam_warning": seam_delta > 12.0,
        }
    else:
        if not args.mask_bbox:
            print("ERROR: either --crop-meta or --mask-bbox is required for composite.", file=sys.stderr)
            return 1
        edited_resized = edited.resize((bw, bh), Image.Resampling.LANCZOS) if edited.size != (bw, bh) else edited
        mask = Image.new("L", (bw, bh), 0)
        draw = ImageDraw.Draw(mask)
        seam_scores: List[float] = []
        boxes_px: List[List[int]] = []
        for raw_box in args.mask_bbox.split(";"):
            raw_box = raw_box.strip()
            if not raw_box:
                continue
            x1, y1, x2, y2 = parse_bbox(raw_box)
            px = [int(round(x1 * bw)), int(round(y1 * bh)), int(round(x2 * bw)), int(round(y2 * bh))]
            boxes_px.append(px)
            draw.rectangle(px, fill=255)
            seam_scores.append(compute_seam_delta(base, edited_resized, px, band=max(4, args.feather_px // 2)))
        if args.feather_px > 0:
            mask = mask.filter(ImageFilter.GaussianBlur(radius=args.feather_px / 2.0))
        out_img = Image.composite(edited_resized, base, mask)
        seam_delta = max(seam_scores) if seam_scores else 0.0
        report = {
            "mode": "full_roi_composite",
            "mask_boxes_px": boxes_px,
            "feather_px": args.feather_px,
            "seam_mean_abs_diff": round(seam_delta, 3),
            "seam_warning": seam_delta > 12.0,
        }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_img.save(out_path)
    report["output"] = str(out_path)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["seam_warning"]:
        print(
            "[WARNING] Elevated seam delta detected along composite boundary! "
            "Inspect zoomed BEFORE|AFTER strip visually; reject composite if any seam is visible.",
            file=sys.stderr,
        )
    return 0


def compute_seam_delta(base: Image.Image, cand: Image.Image, inner: List[int], band: int = 5) -> float:
    w, h = base.size
    x1, y1, x2, y2 = inner
    ox1, oy1 = max(0, x1 - band), max(0, y1 - band)
    ox2, oy2 = min(w, x2 + band), min(h, y2 + band)
    ring_mask = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(ring_mask)
    d.rectangle([ox1, oy1, ox2, oy2], fill=255)
    d.rectangle([x1, y1, x2, y2], fill=0)
    diff = ImageChops.difference(base, cand)
    stat = ImageStat.Stat(diff, mask=ring_mask)
    return float(sum(stat.mean) / max(1, len(stat.mean))) if stat.count and stat.count[0] > 0 else 0.0


def main() -> int:
    parser = argparse.ArgumentParser(description="ROI grid, crop, tile, and feather-composite tools for G04.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_grid = sub.add_parser("grid", help="Generate normalized coordinate grid overlay")
    p_grid.add_argument("--image", required=True)
    p_grid.add_argument("--out", required=True)
    p_grid.add_argument("--step", type=float, default=0.1)
    p_grid.set_defaults(func=cmd_grid)

    p_crop = sub.add_parser("crop", help="Extract padded high-res context crop around normalized bbox")
    p_crop.add_argument("--image", required=True)
    p_crop.add_argument("--bbox", required=True, help="Normalized x1,y1,x2,y2")
    p_crop.add_argument("--out", required=True)
    p_crop.add_argument("--meta", default=None)
    p_crop.add_argument("--pad-ratio", type=float, default=0.45)
    p_crop.add_argument("--min-pad-px", type=int, default=48)
    p_crop.add_argument("--square-ish", action="store_true", help="Pad narrow strip toward <=1.5:1 aspect")
    p_crop.set_defaults(func=cmd_crop)

    p_tiles = sub.add_parser("tiles", help="Slice dense figure into overlapping inspection tiles")
    p_tiles.add_argument("--image", required=True)
    p_tiles.add_argument("--out-dir", required=True)
    p_tiles.add_argument("--cols", type=int, default=2)
    p_tiles.add_argument("--rows", type=int, default=2)
    p_tiles.add_argument("--overlap", type=float, default=0.06)
    p_tiles.set_defaults(func=cmd_tiles)

    p_comp = sub.add_parser("composite", help="Feather-blend edited crop or ROI onto base image")
    p_comp.add_argument("--base", required=True)
    p_comp.add_argument("--edited", required=True)
    p_comp.add_argument("--out", required=True)
    p_comp.add_argument("--crop-meta", default=None, help="Metadata JSON from roi_tools.py crop")
    p_comp.add_argument("--mask-bbox", default=None, help="Semicolon-separated normalized x1,y1,x2,y2 mask boxes")
    p_comp.add_argument("--feather-px", type=int, default=12)
    p_comp.add_argument("--align", action="store_true", help="Run integer border-ring alignment before blending")
    p_comp.add_argument("--max-shift", type=int, default=8)
    p_comp.set_defaults(func=cmd_composite)

    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

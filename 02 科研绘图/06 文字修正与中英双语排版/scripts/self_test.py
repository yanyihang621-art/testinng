#!/usr/bin/env python3
"""End-to-end synthetic regression test suite & Harbor submission package checker for G04 Skill.

Creates temporary synthetic scientific figures outside the submission directory, exercises every
helper script across all 5 G04 archetypes + negative failure cases, and checks Harbor package limits.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

from PIL import Image, ImageDraw


SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPT_DIR.parent
FIXTURES_PATH = SKILL_ROOT / "examples" / "synthetic_cases.json"

FORBIDDEN_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf", ".docx", ".pptx", ".xlsx", ".zip", ".exe", ".dll", ".so"}
SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"asp_[A-Za-z0-9]{20,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{30,}"),
]


def run_py(script_name: str, args: List[str], expect_ok: bool = True) -> subprocess.CompletedProcess[str]:
    cmd = [sys.executable, str(SCRIPT_DIR / script_name)] + args
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if expect_ok and proc.returncode != 0:
        raise AssertionError(
            f"Command failed ({proc.returncode}): {' '.join(cmd)}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    if not expect_ok and proc.returncode == 0:
        raise AssertionError(f"Expected non-zero exit for: {' '.join(cmd)}\nSTDOUT:\n{proc.stdout}")
    return proc


def render_synthetic_diagram(size: Tuple[int, int], labels: List[Dict[str, Any]], use_expected: bool = False) -> Image.Image:
    w, h = size
    img = Image.new("RGB", (w, h), (250, 251, 253))
    draw = ImageDraw.Draw(img)
    # Draw structural flowchart boxes & connecting arrows (unchanged between original and edited!)
    draw.rectangle([16, 16, w - 16, h - 16], outline=(180, 190, 205), width=3)
    draw.line([(int(w * 0.25), int(h * 0.45)), (int(w * 0.30), int(h * 0.45))], fill=(70, 90, 120), width=4)
    draw.line([(int(w * 0.55), int(h * 0.45)), (int(w * 0.62), int(h * 0.45))], fill=(70, 90, 120), width=4)

    for lb in labels:
        x1, y1, x2, y2 = lb["bbox_norm"]
        px = [int(x1 * w), int(y1 * h), int(x2 * w), int(y2 * h)]
        bg = (232, 240, 252) if lb["operation"] != "delete" else (246, 246, 248)
        draw.rectangle(px, fill=bg, outline=(90, 120, 165), width=2)
        text = lb["expected_text"] if use_expected else lb["source_text"]
        if text:
            # Render simple ASCII-safe proxy representation for pixel-diff verification
            safe = text.encode("ascii", errors="replace").decode("ascii")
            draw.text((px[0] + 12, px[1] + max(8, (px[3] - px[1]) // 3)), safe[:48], fill=(25, 30, 40))
    return img


def test_single_archetype(case_spec: Dict[str, Any], tmp_root: Path) -> Dict[str, Any]:
    cid = case_spec["id"]
    cdir = tmp_root / cid
    in_dir = cdir / "input"
    work_dir = cdir / "work"
    out_dir = cdir / "output"
    in_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    # Write synthetic input files
    (in_dir / "case.json").write_text(json.dumps(case_spec["case_json"], ensure_ascii=False, indent=2), encoding="utf-8")
    (in_dir / "task.md").write_text(case_spec["task_md"], encoding="utf-8")
    (in_dir / "capability_scope.json").write_text(json.dumps(case_spec["capability_scope"], ensure_ascii=False, indent=2), encoding="utf-8")
    (in_dir / "font_rules.json").write_text(json.dumps(case_spec["font_rules"], ensure_ascii=False, indent=2), encoding="utf-8")
    if "terms_json" in case_spec:
        (in_dir / "terms.json").write_text(json.dumps(case_spec["terms_json"], ensure_ascii=False, indent=2), encoding="utf-8")

    size = tuple(case_spec["image_size"])
    orig_img = render_synthetic_diagram(size, case_spec["edits"], use_expected=False)
    orig_img.save(in_dir / "original.png")

    edits_path = work_dir / "edits.json"
    edits_path.write_text(json.dumps({"labels": case_spec["edits"]}, ensure_ascii=False, indent=2), encoding="utf-8")

    # Phase 0: inspect_runtime
    run_py("inspect_runtime.py", ["--input-dir", str(in_dir), "--output-dir", str(out_dir), "--work-dir", str(work_dir)])
    runtime_rep = json.loads((work_dir / "runtime_report.json").read_text(encoding="utf-8"))
    assert runtime_rep["original_image"]["width"] == size[0]
    assert runtime_rep["original_image"]["height"] == size[1]

    # Phase 1: build_label_ledger
    run_py("build_label_ledger.py", ["--input-dir", str(in_dir), "--work-dir", str(work_dir), "--edits-json", str(edits_path)])
    ledger = json.loads((work_dir / "label_ledger.json").read_text(encoding="utf-8"))
    assert ledger["language_policy"]["required_language"] == case_spec["capability_scope"]["target_language"]

    # Phase 2: layout_planner (zero-qualifier-omission verification!)
    run_py("layout_planner.py", ["--ledger", str(work_dir / "label_ledger.json"), "--out", str(work_dir / "layout_plan.json"), "--in-place"])
    layout_plan = json.loads((work_dir / "layout_plan.json").read_text(encoding="utf-8"))
    assert layout_plan["zero_omission_all_passed"] is True

    # Phase 3: prompt_builder (full + crop modes)
    run_py("prompt_builder.py", ["--ledger", str(work_dir / "label_ledger.json"), "--layout-plan", str(work_dir / "layout_plan.json"), "--mode", "full"])
    prompt_full = (work_dir / "prompt_full.txt").read_text(encoding="utf-8")
    if case_spec["capability_scope"]["target_language"] == "en":
        assert "STRICT ENGLISH-ONLY LOCK" in prompt_full

    # Phase 4: roi_tools (grid, crop, tiles, aligned feather composite)
    run_py("roi_tools.py", ["grid", "--image", str(in_dir / "original.png"), "--out", str(work_dir / "grid.png")])
    assert (work_dir / "grid.png").is_file()

    # Simulate edited image & test crop+composite on first active edit
    full_edited = render_synthetic_diagram(size, case_spec["edits"], use_expected=True)
    first_active = next(lb for lb in case_spec["edits"] if lb["operation"] != "preserve")
    bbox_str = ",".join(str(x) for x in first_active["bbox_norm"])
    run_py(
        "roi_tools.py",
        ["crop", "--image", str(in_dir / "original.png"), "--bbox", bbox_str, "--square-ish", "--out", str(work_dir / "crop_L01.png")],
    )
    meta = json.loads((work_dir / "crop_L01.meta.json").read_text(encoding="utf-8"))
    cx1, cy1, cx2, cy2 = meta["crop_box_px"]
    full_edited.crop((cx1, cy1, cx2, cy2)).save(work_dir / "crop_L01_edited.png")

    # Test composite on localized cases, full edited on multi-edit cases
    if len([lb for lb in case_spec["edits"] if lb["operation"] != "preserve"]) == 1:
        run_py(
            "roi_tools.py",
            [
                "composite",
                "--base",
                str(in_dir / "original.png"),
                "--edited",
                str(work_dir / "crop_L01_edited.png"),
                "--crop-meta",
                str(work_dir / "crop_L01.meta.json"),
                "--align",
                "--feather-px",
                "10",
                "--out",
                str(work_dir / "candidate_r1.png"),
            ],
        )
    else:
        full_edited.save(work_dir / "candidate_r1.png")

    run_py("roi_tools.py", ["tiles", "--image", str(work_dir / "candidate_r1.png"), "--out-dir", str(work_dir / "tiles"), "--cols", "2", "--rows", "2"])
    assert (work_dir / "tiles" / "tile_r1_c1.png").is_file()

    # Phase 5: image_diff_audit
    run_py(
        "image_diff_audit.py",
        [
            "--original",
            str(in_dir / "original.png"),
            "--candidate",
            str(work_dir / "candidate_r1.png"),
            "--ledger",
            str(work_dir / "label_ledger.json"),
            "--out-dir",
            str(work_dir / "audit"),
        ],
    )
    audit = json.loads((work_dir / "audit" / "audit_report.json").read_text(encoding="utf-8"))
    assert audit["identical_to_original"] is False
    assert audit["aspect_ratio_delta"] == 0.0
    assert audit["metrics"]["non_target_changed_area_ratio"] < 0.01

    # Phase 6: Promote figure, build labels_check.json, write & strictly validate result.json
    Image.open(work_dir / "candidate_r1.png").save(out_dir / "figure.png")
    verif = {
        "actual_language": case_spec["capability_scope"]["target_language"],
        "prompt_language_leakage_detected": False,
        "labels": [
            {
                "label_id": lb["label_id"],
                "observed_text": "" if lb["operation"] == "delete" else lb["expected_text"],
                "verification_method": "synthetic_regression_test",
            }
            for lb in ledger["labels"]
        ],
        "iterations": [{"round": 1, "strategy": ledger["edit_strategy"]["mode"], "generator_used": "synthetic_fixture", "issues_found": [], "action_taken": "accepted"}],
        "limitations": [],
    }
    verif_path = work_dir / "verified_labels.json"
    verif_path.write_text(json.dumps(verif, ensure_ascii=False, indent=2), encoding="utf-8")

    run_py(
        "build_labels_check.py",
        [
            "--ledger",
            str(work_dir / "label_ledger.json"),
            "--audit",
            str(work_dir / "audit" / "audit_report.json"),
            "--verifications",
            str(verif_path),
            "--out",
            str(out_dir / "labels_check.json"),
        ],
    )
    run_py(
        "validate_outputs.py",
        [
            "--case-json",
            str(in_dir / "case.json"),
            "--original",
            str(in_dir / "original.png"),
            "--output-dir",
            str(out_dir),
            "--write-result",
            "--generator-used",
            "synthetic_fixture",
            "--strict",
        ],
    )

    lc = json.loads((out_dir / "labels_check.json").read_text(encoding="utf-8"))
    res = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
    assert lc["summary"]["all_passed"] is True
    assert res["case_id"] == cid
    assert res["figure"] == "figure.png"
    assert res["labels_check"] == "labels_check.json"

    return {
        "case_id": cid,
        "archetype": case_spec["archetype"],
        "status": "PASS",
        "non_target_changed_ratio": audit["metrics"]["non_target_changed_area_ratio"],
        "labels_checked": lc["summary"]["total_checked"],
    }


def test_negative_gates(tmp_root: Path) -> List[str]:
    """Verify validate_outputs.py catches common Harbor failures cleanly."""
    passed_checks: List[str] = []
    base = tmp_root / "SYN-R01"
    case_json = base / "input" / "case.json"
    orig_png = base / "input" / "original.png"

    # Neg 1: Extra unrequested language variant PNG in output_dir
    neg1 = tmp_root / "neg_extra_img"
    neg1.mkdir(parents=True)
    for name in ("figure.png", "labels_check.json", "result.json"):
        (neg1 / name).write_bytes((base / "output" / name).read_bytes())
    (neg1 / "figure_zh.png").write_bytes((base / "output" / "figure.png").read_bytes())
    proc = run_py("validate_outputs.py", ["--case-json", str(case_json), "--original", str(orig_png), "--output-dir", str(neg1)], expect_ok=False)
    assert "Unrequested extra image file" in proc.stdout
    passed_checks.append("catches_unrequested_extra_language_figure")

    # Neg 2: Byte-identical unmodified original.png copied as figure.png
    neg2 = tmp_root / "neg_unmodified"
    neg2.mkdir(parents=True)
    (neg2 / "figure.png").write_bytes(orig_png.read_bytes())
    for name in ("labels_check.json", "result.json"):
        (neg2 / name).write_bytes((base / "output" / name).read_bytes())
    proc = run_py("validate_outputs.py", ["--case-json", str(case_json), "--original", str(orig_png), "--output-dir", str(neg2)], expect_ok=False)
    assert "byte-identical" in proc.stdout
    passed_checks.append("catches_unmodified_original_copy")

    # Neg 3: Aspect-ratio distorted output (squashed square instead of 16:10)
    neg3 = tmp_root / "neg_aspect"
    neg3.mkdir(parents=True)
    Image.open(base / "output" / "figure.png").resize((800, 800)).save(neg3 / "figure.png")
    for name in ("labels_check.json", "result.json"):
        (neg3 / name).write_bytes((base / "output" / name).read_bytes())
    proc = run_py("validate_outputs.py", ["--case-json", str(case_json), "--original", str(orig_png), "--output-dir", str(neg3)], expect_ok=False)
    assert "aspect ratio drifted" in proc.stdout
    passed_checks.append("catches_aspect_ratio_distortion")

    # Neg 4: Deleted label still has non-empty observed_text
    neg4 = tmp_root / "neg_bad_delete"
    neg4.mkdir(parents=True)
    r4 = tmp_root / "SYN-R04"
    for name in ("figure.png", "result.json"):
        (neg4 / name).write_bytes((r4 / "output" / name).read_bytes())
    bad_lc = json.loads((r4 / "output" / "labels_check.json").read_text(encoding="utf-8"))
    for lb in bad_lc["labels"]:
        if lb["operation"] == "delete":
            lb["observed_text"] = "R² > 0.85"
            lb["status"] = "pass"
    (neg4 / "labels_check.json").write_text(json.dumps(bad_lc, ensure_ascii=False, indent=2), encoding="utf-8")
    proc = run_py(
        "validate_outputs.py",
        ["--case-json", str(r4 / "input" / "case.json"), "--original", str(r4 / "input" / "original.png"), "--output-dir", str(neg4)],
        expect_ok=False,
    )
    assert "observed_text is non-empty" in proc.stdout
    passed_checks.append("catches_failed_deletion_claim")

    return passed_checks


def audit_skill_package(root: Path) -> Dict[str, Any]:
    """Verify Harbor packaging constraints on the Skill package itself."""
    files: List[Path] = []
    errors: List[str] = []
    total_bytes = 0

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in {".git", "__pycache__", ".venv"}]
        for fname in filenames:
            p = Path(dirpath) / fname
            if p.is_symlink():
                errors.append(f"Symlink forbidden: {p}")
                continue
            files.append(p)
            size = p.stat().st_size
            total_bytes += size
            if size > 500 * 1024:
                errors.append(f"File exceeds 500 KB: {p} ({size} bytes)")
            if p.suffix.lower() in FORBIDDEN_EXTS:
                errors.append(f"Binary/forbidden file type in Skill package: {p}")
            try:
                text = p.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                errors.append(f"Non-UTF-8 file detected: {p}")
                continue
            for pat in SECRET_PATTERNS:
                if pat.search(text):
                    errors.append(f"Potential secret/token pattern matched in {p}")

    if len(files) > 50:
        errors.append(f"Too many files ({len(files)} > 50)")
    if total_bytes > 2 * 1024 * 1024:
        errors.append(f"Total package size exceeds 2 MB ({total_bytes} bytes)")

    for req in ("SKILL.md", "SUBMISSION.md"):
        if not (root / req).is_file():
            errors.append(f"Missing required root file: {req}")

    if (root / "SKILL.md").is_file():
        sk = (root / "SKILL.md").read_text(encoding="utf-8")
        if not (sk.startswith("---\n") and "name:" in sk[:500] and "description:" in sk[:800]):
            errors.append("SKILL.md missing valid YAML frontmatter (name, description)")

    return {
        "file_count": len(files),
        "total_bytes": total_bytes,
        "package_valid": len(errors) == 0,
        "errors": errors,
    }


def main() -> int:
    fixtures = json.loads(FIXTURES_PATH.read_text(encoding="utf-8"))
    results: List[Dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="g04_selftest_") as td:
        tmp_root = Path(td)
        for case_spec in fixtures["cases"]:
            results.append(test_single_archetype(case_spec, tmp_root))
        neg_passed = test_negative_gates(tmp_root)

    pkg_audit = audit_skill_package(SKILL_ROOT)
    summary = {
        "archetype_tests": results,
        "negative_gate_tests": neg_passed,
        "package_audit": pkg_audit,
        "all_passed": all(r["status"] == "PASS" for r in results) and len(neg_passed) == 4 and pkg_audit["package_valid"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

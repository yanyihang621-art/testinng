#!/usr/bin/env python3
"""Phase 0: Discover Harbor runtime inputs, environment/resources.yaml, image specs, and tools.

Read-only diagnostic script. Never prints secret values of environment variables.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


COMMON_IMAGE_ENV_VARS = [
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "OPENAI_API_BASE",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "ARK_API_KEY",
    "DASHSCOPE_API_KEY",
    "IMAGE_API_KEY",
    "IMAGE_API_BASE",
    "IMAGE_GEN_API_KEY",
    "IMAGE_GEN_BASE_URL",
    "IMAGE_MODEL",
    "VISION_MODEL",
    "VLM_API_KEY",
    "VLM_BASE_URL",
    "BOHR_API_KEY",
    "BOHRIUM_API_KEY",
    "NANOBANANA_API_KEY",
]

PACKAGES_TO_CHECK = [
    "PIL",
    "numpy",
    "cv2",
    "scipy",
    "skimage",
    "matplotlib",
    "rapidocr_onnxruntime",
    "pytesseract",
    "easyocr",
    "openai",
    "google.genai",
    "requests",
    "httpx",
    "yaml",
]

STANDARD_ASPECT_RATIOS: List[Tuple[str, float]] = [
    ("1:1", 1.0),
    ("4:3", 4.0 / 3.0),
    ("3:2", 3.0 / 2.0),
    ("16:9", 16.0 / 9.0),
    ("21:9", 21.0 / 9.0),
    ("3:1", 3.0),
    ("3:4", 3.0 / 4.0),
    ("2:3", 2.0 / 3.0),
    ("9:16", 9.0 / 16.0),
]


def read_text_safe(path: Path, max_chars: int = 30000) -> Optional[str]:
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        return text[:max_chars]
    except OSError:
        return None


def read_json_safe(path: Path) -> Optional[Any]:
    text = read_text_safe(path, max_chars=200000)
    if text is None:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def parse_png_dimensions_stdlib(path: Path) -> Optional[Tuple[int, int]]:
    """Fallback PNG IHDR parser using Python stdlib only."""
    try:
        with path.open("rb") as f:
            header = f.read(24)
        if len(header) >= 24 and header[:8] == b"\x89PNG\r\n\x1a\n" and header[12:16] == b"IHDR":
            width, height = struct.unpack(">II", header[16:24])
            return int(width), int(height)
    except OSError:
        return None
    return None


def inspect_image(path: Path) -> Dict[str, Any]:
    info: Dict[str, Any] = {
        "path": str(path),
        "exists": path.is_file(),
        "bytes": path.stat().st_size if path.is_file() else 0,
    }
    if not path.is_file():
        return info

    width = height = 0
    mode = None
    fmt = None
    dpi = None
    try:
        from PIL import Image  # type: ignore

        with Image.open(path) as img:
            width, height = img.size
            mode = img.mode
            fmt = img.format
            raw_dpi = img.info.get("dpi")
            if raw_dpi and isinstance(raw_dpi, (tuple, list)) and len(raw_dpi) >= 2:
                dpi = [round(float(raw_dpi[0]), 2), round(float(raw_dpi[1]), 2)]
    except Exception:
        dims = parse_png_dimensions_stdlib(path)
        if dims:
            width, height = dims
            fmt = "PNG"

    info["width"] = width
    info["height"] = height
    info["mode"] = mode
    info["format"] = fmt
    info["dpi"] = dpi

    if width > 0 and height > 0:
        ratio = width / float(height)
        info["aspect_ratio"] = round(ratio, 4)
        if ratio >= 1.8:
            orientation = "wide_horizontal"
        elif ratio > 1.15:
            orientation = "landscape"
        elif ratio < 0.87:
            orientation = "portrait"
        else:
            orientation = "square"
        info["orientation"] = orientation
        closest_label, closest_val = min(
            STANDARD_ASPECT_RATIOS, key=lambda item: abs(item[1] - ratio)
        )
        info["closest_standard_aspect"] = closest_label
        info["aspect_delta_to_standard"] = round(abs(closest_val - ratio) / ratio, 4)
        info["wide_banner_alert"] = ratio >= 1.8 or ratio <= 0.55
    return info


def discover_resources_yaml(input_dir: Path, work_dir: Path) -> Optional[Dict[str, Any]]:
    script_dir = Path(__file__).resolve().parent
    candidates = [
        Path("/app/environment/resources.yaml"),
        Path("/environment/resources.yaml"),
        input_dir / "environment" / "resources.yaml",
        input_dir.parent / "environment" / "resources.yaml",
        work_dir.parent / "environment" / "resources.yaml",
        Path.cwd() / "environment" / "resources.yaml",
        script_dir.parent / "environment" / "resources.yaml",
    ]
    seen = set()
    for cand in candidates:
        resolved = str(cand)
        if resolved in seen:
            continue
        seen.add(resolved)
        if cand.is_file():
            content = read_text_safe(cand, max_chars=25000)
            return {"path": str(cand), "content": content}
    return None


def detect_packages() -> Dict[str, bool]:
    available: Dict[str, bool] = {}
    for pkg in PACKAGES_TO_CHECK:
        try:
            available[pkg] = importlib.util.find_spec(pkg) is not None
        except (ImportError, ModuleNotFoundError, ValueError):
            available[pkg] = False
    return available


def detect_env_presence() -> Dict[str, bool]:
    """Return ONLY boolean presence of known API env vars — never values."""
    present: Dict[str, bool] = {}
    for key in COMMON_IMAGE_ENV_VARS:
        val = os.environ.get(key)
        present[key] = bool(val and val.strip())
    # Also surface any custom IMAGE_* or GENAI_* variable names (boolean only)
    for key, val in os.environ.items():
        upper = key.upper()
        if any(tok in upper for tok in ("IMAGE", "GENAI", "VISION", "VLM", "DRAW", "SEEDREAM", "NANO")):
            if key not in present:
                present[key] = bool(val and val.strip())
    return present


def detect_fonts() -> Dict[str, Any]:
    result: Dict[str, Any] = {"cjk_fonts_sample": [], "latin_fonts_sample": [], "fc_list_available": False}
    fc_list = shutil.which("fc-list")
    if fc_list:
        result["fc_list_available"] = True
        try:
            proc_zh = subprocess.run(
                [fc_list, ":lang=zh", "family"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            cjk = sorted({line.strip() for line in proc_zh.stdout.splitlines() if line.strip()})
            result["cjk_fonts_sample"] = cjk[:15]
            proc_en = subprocess.run(
                [fc_list, ":lang=en", "family"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            latin = sorted({line.strip() for line in proc_en.stdout.splitlines() if line.strip()})
            result["latin_fonts_sample"] = latin[:15]
        except Exception:
            pass
    return result


def detect_helper_tools() -> List[str]:
    found: List[str] = []
    search_dirs = [Path("/app/tools"), Path("/tools"), Path("/opt/tools")]
    for directory in search_dirs:
        if directory.is_dir():
            try:
                for child in sorted(directory.iterdir()):
                    found.append(str(child))
            except OSError:
                pass
    for cmd in ("tesseract", "convert", "magick", "rsvg-convert"):
        path = shutil.which(cmd)
        if path:
            found.append(f"{cmd} -> {path}")
    return found


def build_runtime_report(input_dir: Path, output_dir: Path, work_dir: Path) -> Dict[str, Any]:
    case_path = input_dir / "case.json"
    case_data = read_json_safe(case_path) or {}
    task_md_path = Path(case_data.get("task_file", input_dir / "task.md"))
    if not task_md_path.is_file():
        task_md_path = input_dir / "task.md"

    input_files_status: List[Dict[str, Any]] = []
    discovered_paths: List[Path] = []
    for entry in case_data.get("input_files", []):
        p = Path(entry["path"]) if isinstance(entry, dict) and "path" in entry else Path(str(entry))
        if not p.is_file():
            alt = input_dir / p.name
            if alt.is_file():
                p = alt
        discovered_paths.append(p)
        input_files_status.append(
            {
                "declared": entry.get("path") if isinstance(entry, dict) else str(entry),
                "resolved": str(p),
                "exists": p.is_file(),
                "bytes": p.stat().st_size if p.is_file() else 0,
            }
        )

    # Also include any extra files directly inside input_dir
    if input_dir.is_dir():
        known_names = {p.name for p in discovered_paths}
        for child in sorted(input_dir.iterdir()):
            if child.is_file() and child.name not in known_names:
                input_files_status.append(
                    {
                        "declared": None,
                        "resolved": str(child),
                        "exists": True,
                        "bytes": child.stat().st_size,
                    }
                )

    original_img = input_dir / "original.png"
    if not original_img.is_file():
        for item in input_files_status:
            p = Path(item["resolved"])
            if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"} and p.is_file():
                original_img = p
                break

    report: Dict[str, Any] = {
        "schema_version": "g04-runtime-report/v1",
        "python_version": sys.version.split()[0],
        "paths": {
            "input_dir": str(input_dir),
            "output_dir": str(output_dir),
            "work_dir": str(work_dir),
        },
        "case": case_data,
        "output_contract": case_data.get("output_contract", {}),
        "task_md_path": str(task_md_path) if task_md_path.is_file() else None,
        "task_md": read_text_safe(task_md_path),
        "capability_scope": read_json_safe(input_dir / "capability_scope.json"),
        "font_rules": read_json_safe(input_dir / "font_rules.json"),
        "terms_present": (input_dir / "terms.json").is_file(),
        "terms_preview": read_json_safe(input_dir / "terms.json"),
        "input_files": input_files_status,
        "original_image": inspect_image(original_img),
        "resources_yaml": discover_resources_yaml(input_dir, work_dir),
        "packages": detect_packages(),
        "env_var_presence": detect_env_presence(),
        "fonts": detect_fonts(),
        "helper_tools": detect_helper_tools(),
    }
    return report


def print_summary(report: Dict[str, Any]) -> None:
    case = report.get("case") or {}
    img = report.get("original_image") or {}
    print("=== G04 RUNTIME DISCOVERY SUMMARY ===")
    print(f"Case ID       : {case.get('case_id', '<unknown>')} | Title: {case.get('title', '<none>')}")
    print(f"Output Root   : {case.get('output_root', report['paths']['output_dir'])}")
    print(f"Output Keys   : {list((report.get('output_contract') or {}).keys())}")
    print(
        f"Original Image: {img.get('path')} | {img.get('width', 0)}x{img.get('height', 0)} "
        f"| ratio={img.get('aspect_ratio')} ({img.get('orientation')}, closest={img.get('closest_standard_aspect')})"
    )
    if img.get("wide_banner_alert"):
        print("  [ALERT] Extreme/wide aspect ratio detected! Lock aspect ratio or use high-res context-crop editing.")
    print(f"Terms JSON    : {'PRESENT' if report.get('terms_present') else 'absent'}")
    print(f"Font Rules    : {'PRESENT' if report.get('font_rules') is not None else 'absent'}")
    print(f"Cap. Scope    : {'PRESENT' if report.get('capability_scope') is not None else 'absent'}")
    res = report.get("resources_yaml")
    print(f"resources.yaml: {res['path'] if res else 'not found in standard paths'}")
    active_pkgs = [k for k, v in (report.get("packages") or {}).items() if v]
    print(f"Python Pkgs   : {', '.join(active_pkgs) if active_pkgs else 'stdlib only'}")
    active_envs = [k for k, v in (report.get("env_var_presence") or {}).items() if v]
    print(f"Env Vars Set  : {', '.join(active_envs) if active_envs else 'none matched'}")
    if report.get("helper_tools"):
        print(f"Helper Tools  : {', '.join(report['helper_tools'])}")
    print("=====================================")


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect G04 Harbor runtime inputs and environment.")
    parser.add_argument("--input-dir", default="/input", help="Input directory containing case.json and original.png")
    parser.add_argument("--output-dir", default="/app/output", help="Output directory for final deliverables")
    parser.add_argument("--work-dir", default="/app/work", help="Working directory for intermediate files")
    parser.add_argument("--print-full-json", action="store_true", help="Print complete JSON report to stdout")
    args = parser.parse_args()

    input_dir = Path(args.input_dir)
    output_dir = Path(args.output_dir)
    work_dir = Path(args.work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    report = build_runtime_report(input_dir, output_dir, work_dir)
    out_path = work_dir / "runtime_report.json"
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print_summary(report)
    print(f"Full runtime report saved to: {out_path}")
    if args.print_full_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

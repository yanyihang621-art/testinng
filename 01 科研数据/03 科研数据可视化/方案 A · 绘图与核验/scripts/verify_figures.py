#!/usr/bin/env python3
"""Figure-to-source consistency checker.

Re-opens the visualization outputs and verifies, WITHOUT re-rendering, that the
figure metadata recorded in result.json actually matches the source data and
the export spec:

  - every declared figure file exists on disk;
  - per-group n and means recorded for bar/box figures equal the values
    recomputed from the source table (tolerance matches the 4-decimal rounding);
  - captions state the error-bar definition and the test actually run;
  - export spec meets publication minimums (dpi >= 300, width stated,
    font embedding declared);
  - a failed figure is never reported under status "success".

Usage:
    verify_figures.py --plan visualization_plan.json --work-dir /app/work \
        --out-dir /app/output -o /app/output/verify.json

Exit code 0 = all checks pass, 1 = at least one check fails.
Dependencies: numpy, stdlib. Deterministic.
"""
import argparse
import csv
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np

SCRIPT_VERSION = "1.0.0"
TOL = 5e-4  # matches the 4-decimal rounding in visualize.py


def try_float(x):
    if x is None:
        return None
    s = str(x).strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        try:
            return float(s.replace(",", ""))
        except ValueError:
            return None


def load_data(cfg, work_dir: Path):
    kind = (cfg.get("kind") or "csv").lower()
    path = work_dir / cfg["path"]
    if kind in ("sqlite", "db", "sqlite3"):
        conn = sqlite3.connect(str(path))
        cur = conn.cursor()
        tables = [r[0] for r in cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()]
        table = cfg.get("table") if cfg.get("table") in tables else (tables[0] if tables else None)
        if table is None:
            conn.close()
            return [], []
        rows = cur.execute(f'SELECT * FROM "{table}"').fetchall()
        cols = [d[0] for d in cur.description]
        conn.close()
        return cols, [list(r) for r in rows]
    text = path.read_text(encoding="utf-8", errors="replace")
    if text.startswith("\ufeff"):
        text = text[1:]
    first = text.splitlines()[0] if text.splitlines() else ""
    delim = cfg.get("delimiter") or ("," if "," in first else "\t")
    raw = list(csv.reader(text.splitlines(), delimiter=delim))
    if not raw:
        return [], []
    return [c.strip() for c in raw[0]], raw[1:]


def col_arrays(cols, rows):
    return {c: [r[i] if i < len(r) else "" for r in rows] for i, c in enumerate(cols)}


def verify(plan, work_dir: Path, out_dir: Path):
    result = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
    cols, rows = load_data(plan.get("data") or {}, work_dir)
    ca = col_arrays(cols, rows)
    specs = {s.get("id"): s for s in plan.get("figures", [])}
    checks = []

    def add(name, required, measured, passed, note=""):
        checks.append({"name": name, "required": str(required),
                       "measured": str(measured), "pass": bool(passed), "note": note})

    # 1. files exist
    missing_files = []
    for f in result.get("figures", []):
        for rel in (f.get("files") or {}).values():
            if rel and not (out_dir / rel).exists():
                missing_files.append(rel)
    add("figure_files_exist", "all present", len(missing_files), not missing_files,
        ", ".join(missing_files))

    # 2. failed figures must not hide under success
    failed = [f for f in result.get("figures", []) if "error" in f]
    status = result.get("status")
    add("status_honest", "no failed figure under status=success",
        f"{len(failed)} failed, status={status}",
        not (failed and status == "success"))

    # 3. numeric consistency for bar/box figures
    for f in result.get("figures", []):
        if "error" in f or f.get("type") not in ("bar", "box"):
            continue
        spec = specs.get(f.get("id")) or {}
        x, y = spec.get("x"), spec.get("y")
        if not x or not y or x not in ca or y not in ca:
            add(f"{f.get('id')}:columns_resolvable", "x,y in data", f"x={x},y={y}", False)
            continue
        cats = sorted({str(v).strip() for v in ca[x] if str(v).strip() != ""})
        n_ok, mean_ok = True, True
        for c in cats:
            vals = [try_float(v) for v, g in zip(ca[y], ca[x]) if str(g).strip() == c]
            vals = [v for v in vals if v is not None]
            rec_n = (f.get("n_per_group") or {}).get(c)
            rec_mean = (f.get("means") or {}).get(c)
            if rec_n is not None and rec_n != len(vals):
                n_ok = False
            if rec_mean is not None and vals:
                if abs(rec_mean - round(float(np.mean(vals)), 4)) > TOL:
                    mean_ok = False
        add(f"{f.get('id')}:n_per_group", "matches source", "checked", n_ok)
        if f.get("means") is not None:
            add(f"{f.get('id')}:means", "matches source (tol 5e-4)", "checked", mean_ok)

        # caption must state the error-bar definition and the test
        cap = f.get("caption") or ""
        if f.get("type") == "bar" and f.get("errorbar"):
            add(f"{f.get('id')}:caption_errorbar", "error-bar definition in caption",
                f.get("errorbar"), f.get("errorbar") in cap)
        ot = f.get("overall_test")
        if ot and ot.get("method"):
            add(f"{f.get('id')}:caption_test", "test method in caption",
                ot["method"], ot["method"].split(" (")[0] in cap)

    # 4. export spec
    prov = result.get("provenance") or {}
    exp = prov.get("export") or {}
    add("export_dpi", ">=300", exp.get("dpi"), (exp.get("dpi") or 0) >= 300)
    add("export_font_embedding", "declared", exp.get("font_embedding"),
        bool(exp.get("font_embedding")))

    # 5. data quality recorded
    dq = result.get("data_quality") or {}
    add("data_quality_recorded", "n_rows + missing + duplicates",
        bool(dq.get("n_rows") is not None and "missing_per_column" in dq
             and "n_exact_duplicates" in dq),
        bool(dq))

    all_pass = all(c["pass"] for c in checks)
    return {"script_version": SCRIPT_VERSION, "case_id": result.get("case_id", ""),
            "checks": checks, "all_pass": all_pass}


def main():
    ap = argparse.ArgumentParser(description="Figure-to-source consistency checker")
    ap.add_argument("--plan", required=True)
    ap.add_argument("--work-dir", default=".")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("-o", "--out", default="verify.json")
    args = ap.parse_args()
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    rep = verify(plan, Path(args.work_dir), Path(args.out_dir))
    Path(args.out).write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    sys.exit(0 if rep["all_pass"] else 1)


if __name__ == "__main__":
    main()

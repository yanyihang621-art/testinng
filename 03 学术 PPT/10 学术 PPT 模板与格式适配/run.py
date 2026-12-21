#!/usr/bin/env python3
"""One-case template adaptation: prepare → evidence-backed pages → build/render → review."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
import traceback
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from lib.adapt import adapt_deck
from lib.caseio import choose_presentations, expected_type, load_case, read_json, write_json
from lib.content import (ROLE_KEYWORDS, _collect_candidates, make_auto_pages, make_starting_pages,
                         normalize_pages, outline_from_pages)
from lib.evidence import verify_page_evidence
from lib.exporter import export_deck
from lib.independent import run_independent_audit
from lib.ooxml import inspect_deck
from lib.result import initial_result, write_result
from lib.sources import extract_materials, probe_environment, resolve_visual
from lib.template import inspect_template, layout_map_for_output
from lib.verify import verify_and_write


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", default="auto", choices=("auto", "prepare", "build", "review"))
    parser.add_argument("--case", required=True, help="Path to exactly one case.json")
    parser.add_argument("--out", required=True, help="Final directory, normally /app/output")
    parser.add_argument("--work", help="Intermediate directory, normally /app/work")
    parser.add_argument("--pages", "--plan", dest="pages", help="Agent-curated pages.json; the only final content source")
    parser.add_argument("--review-note", help="Factual note after opening every final rendered page")
    parser.add_argument("--issues", action="append", default=[], help="Unresolved visual issue; repeat as needed")
    return parser.parse_args()


def _sha256(path: str | Path) -> str | None:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def _curated_contract(work: Path, pages_path: str | None) -> dict[str, Any]:
    candidates = [work / "contract_values.json"]
    if pages_path:
        candidates.append(Path(pages_path).resolve().parent / "contract_values.json")
    for candidate in candidates:
        value = read_json(candidate, None)
        if isinstance(value, dict):
            values = value.get("values", value)
            if isinstance(values, dict):
                return {key: item for key, item in values.items() if not key.startswith("_") and item is not None}
    return {}


def _candidate_catalog(case_data: dict[str, Any], source_index: dict[str, Any], work: Path, out: Path) -> None:
    candidates = _collect_candidates(source_index)
    buckets: dict[str, list[dict[str, Any]]] = {}
    numeric = []
    for position, candidate in enumerate(candidates):
        quote = candidate["quote"]
        base = {"source_id": candidate["source"]["id"], "source": candidate["source"]["path"],
                "page": candidate["page"], "quote": quote}
        if any(character.isdigit() for character in quote):
            numeric.append(base)
        lowered = quote.casefold()
        for role, keywords in ROLE_KEYWORDS.items():
            score = sum(1 for keyword in keywords if keyword.casefold() in lowered)
            if score:
                buckets.setdefault(role, []).append((score, position, base))
    selected = {}
    for role, rows in buckets.items():
        rows.sort(key=lambda item: (-item[0], item[1]))
        selected[role] = [item[2] for item in rows[:12]]
    catalog = {"case_id": case_data["case_id"],
               "derivation": "Exact source sentences grouped by retrieval keywords; role labels are aids, not conclusions. Verify context in the cited full extracted page.",
               "roles": selected, "numeric_facts": numeric[:80],
               "visual_candidates": [item for source in source_index.get("sources", []) for item in source.get("visual_candidates", [])]}
    write_json(work / "evidence_candidates.json", catalog)
    write_json(out / "evidence_candidates.json", catalog)
    write_json(work / "visual_catalog.json", {"items": catalog["visual_candidates"],
                                             "rule": "Open the actual source-page preview before choosing a normalized bbox; a candidate is not permission to invent a crop."})


def _prepare(case_data: dict[str, Any], case_path: Path, out: Path, work: Path) -> dict[str, Any]:
    started = time.monotonic()
    source_index, extraction_missing = extract_materials(case_data.get("materials", []), work, out)
    missing = list(case_data.get("missing_information", [])) + extraction_missing
    template_path, starting_path = choose_presentations(case_data.get("materials", []), case_data.get("task_text", ""))
    if template_path:
        try:
            template_info = inspect_template(template_path)
            if not template_info.get("layouts"):
                raise ValueError("no resolvable layouts")
        except Exception as exc:
            template_info = {"status": "failed", "path": template_path, "layouts": [], "masters": [], "error": str(exc)}
            missing.append({"field": "template", "reason": str(exc)})
    else:
        template_info = {"status": "missing", "path": None, "layouts": [], "masters": []}
        missing.append({"field": "template", "reason": "No target PPTX template/master was found in the actual inputs"})
    write_json(work / "template_map.json", template_info)
    write_json(out / "template_map.json", layout_map_for_output(template_info))
    write_json(out / "layout_map.json", layout_map_for_output(template_info))
    if starting_path:
        try:
            starting_inspection = inspect_deck(starting_path)
            starting_inspection.update({"status": "ok", "path": starting_path, "sha256": _sha256(starting_path)})
            auto_document = make_starting_pages(case_data, starting_path, source_index)
            starting_inspection["editable_pages"] = auto_document["pages"]
            starting_inspection["edit_guidance"] = "Keep unchanged science with content_mode=keep. For final title/body changes set content_mode=edit; slots maps target placeholder idx to replacement paragraph text. Choose target layouts by id, name, part, global index, or [master_index,layout_index]."
        except Exception as exc:
            starting_inspection = {"status": "failed", "path": starting_path, "error": str(exc), "slides": []}
            auto_document = make_auto_pages(case_data, source_index)
            missing.append({"field": "starting_deck", "reason": str(exc)})
    else:
        starting_inspection = {"status": "not_provided", "path": None, "slides": []}
        auto_document = make_auto_pages(case_data, source_index)
    write_json(work / "starting_deck.json", starting_inspection)
    write_json(out / "starting_deck.json", starting_inspection)
    auto_document = normalize_pages(auto_document, case_data)
    write_json(work / "pages.json", auto_document)
    write_json(work / "outline.json", outline_from_pages(auto_document))
    contract_skeleton = work / "contract_values.json"
    if not contract_skeleton.exists():
        write_json(contract_skeleton, {"_instructions": "Map exact output_contract keys only to verified values; never invent semantics or use blank placeholders.", "values": {}})
    _candidate_catalog(case_data, source_index, work, out)
    brief = {"case_id": case_data["case_id"], "one_case_only": True,
             "requested_slide_count": case_data.get("requested_slide_count"),
             "slide_count_source": case_data.get("slide_count_source"),
             "requested_duration": case_data.get("requested_duration"),
             "duration_source": case_data.get("duration_source"),
             "output_contract": case_data.get("contract"), "contract_fields": case_data.get("contract_fields"),
             "template": template_path, "starting_deck": starting_path,
             "missing_information": missing,
             "pages_source_of_truth": str(work / "pages.json"),
             "agent_next": "Read source_digest.md and cited full pages, template_map.json/layout_map.json, starting_deck.json and visual candidates. Replace fallback claims/notes/evidence as needed; preserve fixed count/time; then run build with --pages.",
             "runtime_policy": "No network, no pip, no generated scientific figures; prepare once, build once, inspect every final PNG, review once."}
    write_json(work / "brief.json", brief)
    write_json(out / "brief.json", brief)
    write_json(out / "requirements.json", {"slide_count": case_data.get("requested_slide_count"),
                                          "duration_seconds": case_data.get("requested_duration"),
                                          "output_contract_fields": case_data.get("contract_fields"),
                                          "task_path": case_data.get("task_path")})
    result = read_json(out / "result.json", {}) or initial_result(case_data, out)
    result["case_status"] = "blocked" if missing else "incomplete"
    result["missing_information"] = missing
    result["uncertainty"] = ["Preparation is not completion. Scientific curation, rendering and final visual review have not yet run."]
    result["verification"] = [{"check": "source and template preparation", "result": "pass",
                               "detail": "source_index, detailed layout map, starting-deck model and editable pages.json saved"}]
    result["run"] = {"prepare_seconds": round(time.monotonic() - started, 3)}
    auto_document["prepare_seconds"] = result["run"]["prepare_seconds"]
    write_json(work / "pages.json", auto_document)
    write_result(out, result)
    return {"source_index": source_index, "missing": missing, "template": template_path,
            "starting": starting_path, "template_info": template_info, "document": auto_document, "brief": brief}


def _build(case_data: dict[str, Any], out: Path, work: Path, pages_path: str | None,
           prepared: dict[str, Any] | None, started: float) -> dict[str, Any]:
    if prepared is None:
        source_index = read_json(work / "source_index.json", None)
        brief = read_json(work / "brief.json", None)
        if not isinstance(source_index, dict) or not isinstance(brief, dict):
            prepared = _prepare(case_data, Path(case_data["case_path"]), out, work)
        else:
            template_path = brief.get("template")
            template_info = inspect_template(template_path) if template_path else {"status": "missing", "layouts": [], "masters": []}
            prior_missing = brief.get("missing_information", case_data.get("missing_information", []))
            prepared = {"source_index": source_index, "missing": list(prior_missing),
                        "template": template_path, "starting": brief.get("starting_deck"),
                        "template_info": template_info, "brief": brief}
    source_index = prepared["source_index"]
    missing = list(prepared.get("missing", []))
    candidate_path = Path(pages_path).resolve() if pages_path else work / "pages.json"
    raw_document = read_json(candidate_path, None)
    if not isinstance(raw_document, dict):
        raise ValueError("Valid pages.json is required: " + str(candidate_path))
    document = normalize_pages(raw_document, case_data)
    if pages_path:
        document.setdefault("curation", {})["status"] = "curated"
    write_json(out / "pages.json", document)
    write_json(out / "outline.json", outline_from_pages(document))
    visuals: dict[str, str] = {}
    for page in document["pages"]:
        resolved, error = resolve_visual(page, case_data.get("materials", []), work)
        if resolved:
            visuals[page["id"]] = resolved
        if error:
            missing.append({"field": "visual:" + str(page["id"]), "reason": error.get("reason", "visual extraction failed"), "detail": error})
    deck_path = out / "deck.pptx"
    build_started = time.monotonic()
    build = adapt_deck(prepared.get("template"), prepared.get("starting"), document["pages"], visuals, deck_path, work)
    build["build_seconds"] = round(time.monotonic() - build_started, 3)
    write_json(out / "build_report.json", build)
    # Save a technically inspectable checkpoint before the slower export step.
    checkpoint = read_json(out / "result.json", {}) or initial_result(case_data, out)
    checkpoint["case_status"] = "incomplete"
    checkpoint["artifact"] = {"editable_source": "deck.pptx", "exports": [], "preview": None}
    checkpoint["verification"] = [{"check": "editable deck checkpoint", "result": "pass",
                                   "detail": {"slides": len(build.get("slides", [])), "bytes": deck_path.stat().st_size}}]
    write_result(out, checkpoint)
    export = export_deck(deck_path, out)
    evidence, evidence_checks = verify_page_evidence(document, source_index)
    write_json(out / "evidence.json", evidence)
    if not prepared.get("template") and build.get("template_base") and Path(build["template_base"]).is_file():
        prepared["template_info"] = inspect_template(build["template_base"])
    submission = SCRIPT_DIR / "SUBMISSION.md"
    if submission.is_file():
        shutil.copyfile(submission, out / "SUBMISSION.md")
    change_log = [{"file": "deck.pptx", "slide": item.get("slide"),
                   "change": "source slide %s → target layout %s" % (item.get("source_slide") or "new", item.get("layout")),
                   "reason": "preserve editable scientific content while applying the organizer master/layout/placeholder structure"}
                  for item in build.get("slides", [])]
    change_log.append({"file": "result.json", "change": "contract, evidence, rendering and verification records synchronized",
                       "reason": "final status is derived from executed checks"})
    uncertainty = ["Text fit uses deterministic Unicode/font-size estimates; the final rendered-page review is authoritative.",
                   "LibreOffice rendering can differ from desktop PowerPoint; PDF/PNG and native PPTX records are both retained.",
                   "Source media/chart payloads are hash-preserved, but animations, SmartArt behavior and third-party embedded-object semantics may require native Office inspection."]
    if document.get("curation", {}).get("status") == "fallback":
        uncertainty.append("Conservative fallback draft: generic role titles/source-extract bullets require Agent curation for final scientific narrative quality.")
    if any(source.get("ocr_recommended") for source in source_index.get("sources", [])):
        uncertainty.append("At least one PDF has sparse extracted text; unread visual content is not treated as verified text evidence.")
    review_template = {"reviewer": "harness_agent", "status": "fail", "all_pages_opened": False,
                       "deck_sha256": _sha256(deck_path),
                       "instructions": "Open every final page-XX.png and native notes/placeholders. Run run.py review only after that inspection; use --issues for unresolved defects.",
                       "pages": [{"page": index, "inspected": False, "issues": []} for index in range(1, len(document["pages"]) + 1)]}
    write_json(out / "review.template.json", review_template)
    result = verify_and_write(case_data, out, document, source_index, evidence, evidence_checks, build, export,
                              change_log, missing, uncertainty, _curated_contract(work, pages_path), deck_path,
                              prepared.get("template"), prepared.get("template_info", {}))
    result["run"] = {"total_script_seconds_before_review": round(time.monotonic() - started, 3),
                     "build_seconds": build.get("build_seconds"), "prepare_seconds": (prepared.get("document") or {}).get("prepare_seconds"),
                     "pages_sha256": _sha256(out / "pages.json"), "deck_sha256": _sha256(deck_path),
                     "scope": "Measured script time only; excludes Harness Agent reading, reasoning and visual inspection."}
    write_result(out, result)
    write_json(out / "run_log.json", {"case_id": case_data["case_id"], "one_case_only": True,
                                     "events": [{"stage": "build", "seconds": build.get("build_seconds"),
                                                 "slides": len(build.get("slides", [])), "errors": build.get("errors", [])},
                                                {"stage": "export", "pdf": export.get("pdf"),
                                                 "previews": len(export.get("previews", [])), "errors": export.get("errors", [])}],
                                     "total_script_seconds_before_review": result["run"]["total_script_seconds_before_review"],
                                     "case_status": result["case_status"]})
    return result


def _review(case_data: dict[str, Any], out: Path, work: Path, note: str | None, issues: list[str], started: float) -> dict[str, Any]:
    result = read_json(out / "result.json", None)
    export = read_json(out / "export_report.json", {})
    deck = out / "deck.pptx"
    if not isinstance(result, dict) or not deck.is_file():
        raise ValueError("Build must produce deck.pptx and result.json before review")
    current_hash = _sha256(deck)
    if not export.get("previews") or export.get("deck_sha256") != current_hash:
        raise ValueError("Final deck hash does not match the rendered export; rebuild and rerender before review")
    pages = [{"page": index, "inspected": True, "issues": []} for index in range(1, len(export["previews"]) + 1)]
    review = {"reviewer": "harness_agent", "status": "fail" if issues else "pass",
              "all_pages_opened": True, "deck_sha256": current_hash,
              "method": note or "Opened every final rendered page and native notes/placeholders; checked clipping, overlap, glyphs, figures, legends, citations, footer and page-number consistency.",
              "pages": pages, "unresolved_issues": issues,
              "attestation_scope": "The invoking Agent reports that it opened every final page before running this command."}
    write_json(out / "visual_review.json", review)
    checks = read_json(out / "verification.json", {}).get("checks", [])
    found = False
    for item in checks:
        if item.get("check") == "agent opened every final rendered page":
            item.update({"result": review["status"], "detail": review, "critical": True})
            found = True
    if not found:
        checks.append({"check": "agent opened every final rendered page", "result": review["status"],
                       "detail": review, "critical": True})
    checks = [item for item in checks if item.get("check") != "independent fresh-source and rerender audit"]
    for field in case_data.get("contract_fields", []):
        folded = field.casefold().replace("-", "_")
        if "independent" in folded and "audit" in folded:
            schema = case_data.get("contract_schemas", {}).get(field)
            result[field] = "independent_audit.json" if expected_type(schema) == "string" else {"status": "pending", "reason": "Independent audit is executing"}
    write_result(out, result)
    audit = {"status": "fail", "critical_failures": ["Independent audit did not complete"]}
    try:
        brief = read_json(work / "brief.json", {})
        template_path = brief.get("template")
        if not template_path:
            template_path, _ = choose_presentations(case_data.get("materials", []), case_data.get("task_text", ""))
        audit = run_independent_audit(case_data, out, work, template_path)
        checks.append({"check": "independent fresh-source and rerender audit",
                       "result": "pass" if audit.get("status") == "pass" else "fail",
                       "detail": {"status": audit.get("status"), "critical_failures": audit.get("critical_failures", []),
                                  "report": "independent_audit.json"}, "critical": True})
        if "independent_audit" in set(case_data.get("contract_fields", [])):
            schema = case_data.get("contract_schemas", {}).get("independent_audit")
            result["independent_audit"] = "independent_audit.json" if expected_type(schema) == "string" else audit
        else:
            result["independent_audit"] = "independent_audit.json"
        result.setdefault("artifact", {})["independent_audit"] = "independent_audit.json"
    except Exception as exc:
        checks.append({"check": "independent fresh-source and rerender audit", "result": "fail",
                       "detail": str(exc), "critical": True})
    result["verification"] = checks
    result["review_record"] = review
    if "visual_review" not in set(case_data.get("contract_fields", [])):
        result["visual_review"] = review
    for field in case_data.get("contract_fields", []):
        folded = field.casefold().replace("-", "_")
        if folded in ("status", "case_status", "completion_status"):
            result[field] = result["case_status"]
        elif "independent" in folded and "audit" in folded:
            schema = case_data.get("contract_schemas", {}).get(field)
            result[field] = "independent_audit.json" if expected_type(schema) == "string" else audit
        elif "visual" in folded and "review" in folded:
            result[field] = "visual_review.json" if isinstance(result.get(field), str) else review
        elif any(word in folded for word in ("verification", "validation", "checks")):
            result[field] = "verification.json" if isinstance(result.get(field), str) else checks
    required_missing = [field for field in case_data.get("required_fields", []) if result.get(field) in (None, "", [], {})]
    retained_missing = []
    for item in result.get("missing_information", []):
        is_contract_item = isinstance(item, dict) and str(item.get("reason", "")).startswith("Required output_contract field")
        if is_contract_item and item.get("field") not in required_missing:
            continue
        retained_missing.append(item)
    recorded_missing = {item.get("field") for item in retained_missing if isinstance(item, dict) and str(item.get("reason", "")).startswith("Required output_contract field")}
    for field in required_missing:
        if field not in recorded_missing:
            retained_missing.append({"field": field, "reason": "Required output_contract field has no verified value after review"})
    result["missing_information"] = retained_missing
    contract_check_found = False
    for item in checks:
        if item.get("check") == "output_contract required fields":
            item.update({"result": "fail" if required_missing else "pass",
                         "detail": required_missing or "Every required key has a non-empty value after review", "critical": True})
            contract_check_found = True
    if not contract_check_found:
        checks.append({"check": "output_contract required fields", "result": "fail" if required_missing else "pass",
                       "detail": required_missing or "Every required key has a non-empty value after review", "critical": True})
    critical = [item for item in checks if item.get("result") == "fail" and item.get("critical", True)]
    result["summary"] = {"checks_passed": sum(item.get("result") == "pass" for item in checks),
                         "checks_failed": sum(item.get("result") == "fail" for item in checks),
                         "critical_failures": [item.get("check") for item in critical]}
    if critical or result.get("missing_information"):
        result["case_status"] = "blocked" if result.get("parse", {}).get("status") == "failed" else "incomplete"
    else:
        result["case_status"] = "complete"
    for field in case_data.get("contract_fields", []):
        if field.casefold().replace("-", "_") in ("status", "case_status", "completion_status"):
            result[field] = result["case_status"]
    result.setdefault("run", {})["review_seconds"] = round(time.monotonic() - started, 3)
    result["run"]["reviewed_deck_sha256"] = current_hash
    write_json(out / "verification.json", {"checks": checks, "summary": result["summary"]})
    write_result(out, result)
    log = read_json(out / "run_log.json", {})
    log["review"] = {"status": review["status"], "issues": issues, "deck_sha256": current_hash}
    log["case_status"] = result["case_status"]
    write_json(out / "run_log.json", log)
    return result


def main() -> int:
    args = arguments()
    started = time.monotonic()
    out = Path(args.out).resolve()
    work = Path(args.work).resolve() if args.work else (Path("/app/work") if Path("/app").is_dir() else out.parent / (out.name + "_work"))
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    case_data = load_case(args.case)
    if args.command in ("auto", "prepare") or not (out / "result.json").is_file():
        initial_result(case_data, out)
    probe_environment(out)
    try:
        if case_data.get("parse", {}).get("status") == "failed" and args.command != "prepare":
            if args.command == "auto":
                _prepare(case_data, Path(args.case).resolve(), out, work)
            result = read_json(out / "result.json", {}) or initial_result(case_data, out)
            result["case_status"] = "failed"
            write_result(out, result)
        elif args.command == "prepare":
            prepared = _prepare(case_data, Path(args.case).resolve(), out, work)
            result = read_json(out / "result.json", {})
        elif args.command == "review":
            result = _review(case_data, out, work, args.review_note, args.issues, started)
        elif args.command == "build":
            result = _build(case_data, out, work, args.pages, None, started)
        else:
            prepared = _prepare(case_data, Path(args.case).resolve(), out, work)
            result = _build(case_data, out, work, args.pages, prepared, started)
        print(json.dumps({"case_id": result.get("case_id"), "case_status": result.get("case_status"),
                          "summary": result.get("summary"), "output": str(out)}, ensure_ascii=False))
        return 0
    except Exception as exc:
        result = read_json(out / "result.json", None) or initial_result(case_data, out)
        result["case_status"] = "failed" if case_data.get("parse", {}).get("status") == "failed" else "incomplete"
        result.setdefault("missing_information", []).append({"field": "runtime", "reason": str(exc)})
        result.setdefault("verification", []).append({"check": "pipeline completed", "result": "fail", "detail": str(exc), "critical": True})
        result.setdefault("uncertainty", []).append("Partial artifacts, if present, are retained; see the recorded exception.")
        result["exception"] = traceback.format_exc()[-6000:]
        write_result(out, result)
        print(json.dumps({"case_id": case_data.get("case_id"), "case_status": result["case_status"],
                          "error": str(exc), "output": str(out)}, ensure_ascii=False))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

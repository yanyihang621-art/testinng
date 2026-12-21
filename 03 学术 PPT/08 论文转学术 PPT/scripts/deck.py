"""Inspect a layout or starting deck, compile an evidence plan, or check a case result."""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile

import pptx
from pptx import Presentation

from objects import describe, insert, revise, sha
from staging import staging_dir


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf-8")


def snapshot(slide):
    notes = slide.notes_slide.notes_text_frame if slide.has_notes_slide else None
    return {"layout": slide.slide_layout.name, "layout_part": str(slide.slide_layout.part.partname),
            "hidden": slide._element.get("show") in {"0", "false"}, "objects": [describe(s) for s in slide.shapes],
            "notes": notes.text if notes is not None else ""}


def inspect(deck):
    prs = Presentation(deck)
    layouts = []
    for mi, master in enumerate(prs.slide_masters):
        for li, layout in enumerate(master.slide_layouts):
            layouts.append({"master": mi, "layout": li, "name": layout.name, "part": str(layout.part.partname),
                            "slots": [describe(s) for s in layout.placeholders]})
    return {"size_inches": [v/914400 for v in (prs.slide_width,prs.slide_height)],
            "layouts": layouts, "slides": [snapshot(s) for s in prs.slides]}


def diff(old, new):
    a = {s["id"]: s for s in old.get("objects", [])}
    b = {s["id"]: s for s in new.get("objects", [])}
    changed = [{"id": i, "before": a.get(i), "after": b.get(i)}
               for i in sorted(a.keys() | b.keys()) if a.get(i) != b.get(i)]
    return {"object_changes": changed, "notes_changed": old.get("notes", "") != new.get("notes", ""),
            "notes_before": old.get("notes", ""), "notes_after": new["notes"]}


def sources(plan, base):
    result = {}
    for key, spec in plan["sources"].items():
        path = (base / spec["file"]).resolve()
        digest = sha(path.read_bytes())
        if "sha256" in spec and spec["sha256"] != digest:
            raise ValueError(f"source version mismatch: {key}")
        if not spec["locator"].strip():
            raise ValueError(f"source needs a page, section, figure or row range: {key}")
        result[key] = {**spec, "file": str(path), "sha256": digest}
    return result


def select_refs(obj, known, fallback=None):
    refs = obj.get("refs", fallback)
    if not isinstance(refs, list) or not refs or set(refs)-known.keys():
        raise ValueError(f"missing or unresolved source references: {refs}")
    return refs


def index(value, length, label):
    if type(value) is not int or not 0 <= value < length:
        raise ValueError(f"{label} index out of range: {value}")
    return value


def process(plan, base, stage):
    if "template" in plan and "starting_deck" in plan:
        raise ValueError("build from the master template OR edit the starting deck; see template transfer guidance")
    path = plan.get("starting_deck") or plan.get("template")
    path = (base / path).resolve() if path else None
    source_hash = sha(path.read_bytes()) if path else None
    if "base_sha256" in plan and source_hash != plan["base_sha256"]:
        raise ValueError("starting deck/template hash mismatch")
    refs = sources(plan, base)
    prs = Presentation(path)
    originals = list(prs.slides)
    before = [snapshot(s) for s in originals] if "starting_deck" in plan else []
    pages = plan["slides"]
    if not pages or len(pages) != plan.get("slide_count",len(pages)):
        raise ValueError("planned pages do not match the requested slide count")
    timed = [page.get("seconds") for page in pages if "seconds" in page]
    if timed and (len(timed) != len(pages) or any(type(value) is not int or value < 0 for value in timed)):
        raise ValueError("provide a nonnegative integer seconds on every slide when planning timings")
    size = (prs.slide_width, prs.slide_height)
    existing = [p["existing"] for p in pages if "existing" in p]
    if "starting_deck" in plan:
        drop = plan.get("drop", [])
        selected = existing + drop
        if any(type(i) is not int for i in selected) or sorted(selected) != list(range(1,len(originals)+1)):
            raise ValueError("list each starting page exactly once as existing or drop")
    elif existing:
        raise ValueError("existing slide requires starting_deck")
    page_records, changes, final_slides = [], [], []
    for n, page in enumerate(pages, 1):
        try:
            page_refs = select_refs(page, refs)
            for field in ("role","claim"):
                if not page[field].strip():
                    raise ValueError(f"missing {field}")
            orig = page.get("existing")
            old = {}
            if orig is not None:
                slide = originals[orig-1]
                old = before[orig-1]
            else:
                mi = index(page.get("master",0), len(prs.slide_masters), "master")
                layouts = prs.slide_masters[mi].slide_layouts
                slide = prs.slides.add_slide(layouts[index(page["layout"],len(layouts),"layout")])
                if page.get("edits"):
                    raise ValueError("edits require an existing page")
            bindings = []
            occupied = set()
            for link in page.get("links",[]):
                shape = next((s for s in slide.shapes if s.shape_id == link["id"]),None)
                if shape is None:
                    raise ValueError(f"source link targets missing object {link['id']}")
                bindings.append({"object_id":shape.shape_id,"name":shape.name,"kind":"retained",
                                 "refs":select_refs(link,refs), "detail":link.get("detail","")})
            for item in page.get("edits",[]):
                rec = revise(slide, item, base)
                bindings.append({**rec,"refs": select_refs(item, refs, page_refs)})
            for item in page.get("objects",[]):
                if "slot" in item:
                    if item["slot"] in occupied:
                        raise ValueError(f"duplicate slot {item['slot']}")
                    occupied.add(item["slot"])
                rec = insert(slide, item, base, size)
                bindings.append({**rec,"refs": select_refs(item, refs, page_refs)})
            page_refs = list(dict.fromkeys([*page_refs,*(key for b in bindings for key in b["refs"])]))
            if "notes" in page:
                if not page["notes"].strip():
                    raise ValueError("empty speaker notes")
                locations = [f"[{key}] {Path(refs[key]['file']).name} · {refs[key]['locator']}" for key in page_refs]
                frame = slide.notes_slide.notes_text_frame
                if frame is None:
                    raise ValueError("notes master has no BODY placeholder")
                frame.text = page["notes"].rstrip()+"\n\n"+"\n".join(locations)
            elif not old.get("notes"):
                raise ValueError("provide speaker notes for this slide")
            fresh = snapshot(slide)
            page_records.append({"page": n, "starting_page": orig, "role": page["role"], "claim": page["claim"],
                                 "seconds": page.get("seconds"), "layout": fresh["layout"],
                                 "layout_part": fresh["layout_part"], "hidden": fresh["hidden"],
                                 "refs": page_refs, "bindings": bindings,
                                 "notes": fresh["notes"], "uncertainty": page.get("uncertainty",[])})
            changes.append({"page":n,"starting_page":orig, "reason":page.get("reason",page["role"]),
                            **diff(old,fresh)})
            final_slides.append(slide)
        except (ValueError,KeyError,IndexError,AttributeError) as exc:
            raise ValueError(f"slide {n}: {exc}") from exc
    ids = prs.slides._sldIdLst
    by_id = {x.id:x for x in ids}
    keep = [by_id[s.slide_id] for s in final_slides]
    for elem in list(ids):
        if elem not in keep:
            prs.part.drop_rel(elem.rId)
        ids.remove(elem)
    for elem in keep:
        ids.append(elem)
    for original, page in zip(final_slides,pages):
        if "existing" in page and not any(page.get(k) for k in ("edits","objects","notes")):
            if snapshot(original) != before[page["existing"]-1]:
                raise ValueError("an untargeted page changed; inspect shared chart or other reused parts")
    pptfile = stage / "deck.pptx"
    prs.save(pptfile)
    with ZipFile(pptfile) as z:
        if z.testzip():
            raise ValueError("invalid output PPTX")
    reopened = Presentation(pptfile)
    if len(reopened.slides) != len(pages):
        raise ValueError("saved page order/count mismatch")
    for slide, expected in zip(reopened.slides, final_slides):
        if snapshot(slide) != snapshot(expected):
            raise ValueError("slide content changed on save/reopen")
    digest = sha(pptfile.read_bytes())
    write(stage/"evidence.json", {"case_id":plan["case_id"], "audience":plan.get("audience"),
          "duration_minutes":plan.get("duration_minutes"), "planned_seconds":sum(timed) if timed else None,
          "sources":refs,"pages":page_records})
    template_parts = []
    if path:
        with ZipFile(path) as old_zip, ZipFile(pptfile) as new_zip:
            for part in sorted(old_zip.namelist()):
                if part.startswith(("ppt/slideMasters/","ppt/slideLayouts/","ppt/theme/")):
                    old_hash = sha(old_zip.read(part))
                    new_hash = sha(new_zip.read(part)) if part in new_zip.namelist() else None
                    template_parts.append({"part":part,"before":old_hash,"after":new_hash})
    write(stage/"changes.json", {"base_file":str(path) if path else None, "base_sha256":source_hash,
          "deck_sha256":digest, "dropped_starting_pages":plan.get("drop",[]),
          "template_parts":template_parts,"pages":changes})
    write(stage/"run.json", {"case_id":plan["case_id"],"build":"completed","render":"pending",
          "utc":datetime.now(timezone.utc).isoformat(),"python_pptx":pptx.__version__,
          "slide_count":len(pages),"size_inches":[v/914400 for v in size],"deck_sha256":digest})


def build(plan_path, output, starting_deck=None):
    if output.exists():
        raise FileExistsError(f"choose a new version directory: {output}")
    with staging_dir(output.parent) as folder:
        stage = folder / "ready"
        stage.mkdir()
        plan = read(plan_path)
        if starting_deck is not None:
            plan["starting_deck"] = str(starting_deck.resolve())
        process(plan,plan_path.resolve().parent,stage)
        # Keep an executable plan next to this version. Resolve only actual input path fields.
        def resolve_files(obj):
            if isinstance(obj, list):
                for item in obj:
                    resolve_files(item)
            elif isinstance(obj, dict):
                for key, value in obj.items():
                    if key in {"starting_deck","template","file","csv"} and isinstance(value,str):
                        obj[key] = str((plan_path.resolve().parent/value).resolve())
                    else:
                        resolve_files(value)
        resolve_files(plan)
        write(stage/"plan.used.json",plan)
        run = read(stage/"run.json")
        write(stage/"run.json", {**run, "plan":str(plan_path.resolve()), "plan_sha256":sha(plan_path.read_bytes())})
        stage.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest="command", required=True)
    sub = cmds.add_parser("inspect")
    sub.add_argument("deck", type=Path, nargs="?")
    sub.add_argument("--out", type=Path)
    sub = cmds.add_parser("build")
    sub.add_argument("plan", type=Path)
    sub.add_argument("output", type=Path)
    sub.add_argument("--starting-deck",type=Path)
    sub = cmds.add_parser("check-result")
    sub.add_argument("case",type=Path)
    sub.add_argument("result",type=Path)
    args = parser.parse_args()
    if args.command == "inspect":
        obj = inspect(args.deck)
        if args.out:
            write(args.out, obj)
        else:
            print(json.dumps(obj,ensure_ascii=False,indent=2))
    elif args.command == "build":
        build(args.plan,args.output,args.starting_deck)
        print(args.output/"deck.pptx")
    else:
        from result_contract import json_equal, validate
        case, result = read(args.case),read(args.result)
        if not isinstance(result, dict) or "case_id" not in case or "case_id" not in result or not json_equal(result["case_id"], case["case_id"]):
            raise ValueError("case_id mismatch")
        errors, gaps = validate(result,case.get("output_contract"))
        for msg in errors+gaps:
            print(msg,file=sys.stderr)
        return 1 if errors else (2 if gaps else 0)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        sys.exit(f"{type(exc).__name__}: {exc}")

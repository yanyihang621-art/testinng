#!/usr/bin/env python3
"""pptkit self-test without any binary fixture: blank template -> build -> check -> extract -> edit (keep/set/replace/delete/insert) -> diff -> verify.
Usage: python3 tests/selftest.py   (LibreOffice optional: render is tested only when soffice exists)"""
import json, os, shutil, subprocess, sys, tempfile, zipfile
HERE = os.path.dirname(os.path.abspath(__file__))
P = os.path.join(HERE, "..", "scripts", "pptkit.py")
EX = os.path.join(HERE, "..", "examples")
fails = 0

def run(*args):
    return subprocess.run([sys.executable, P] + list(args), capture_output=True, text=True)

def check(name, cond, detail=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + (" " + str(detail)[:200] if detail and not cond else ""))
    fails += 0 if cond else 1

with tempfile.TemporaryDirectory() as d:
    t = os.path.join(d, "t.pptx")
    run("blank-template", "--out", t)
    check("blank template is a zip with 6 layouts", zipfile.is_zipfile(t) and len([n for n in zipfile.ZipFile(t).namelist() if n.startswith("ppt/slideLayouts/slideLayout")]) == 6)
    out = os.path.join(d, "deck.pptx")
    r = run("build", "--template", t, "--plan", os.path.join(EX, "example_plan.json"), "--out", out)
    check("build 4 slides", "4 slides" in r.stdout, r.stdout + r.stderr)
    rep = json.load(open(os.path.join(d, "deck_build.json")))
    check("table slide recorded", any(s.get("table") for s in rep["slides"]))
    r = run("check", out, "--template", t, "--slides", "4", "--require-notes", "--out", os.path.join(d, "c.json"))
    c = json.load(open(os.path.join(d, "c.json")))
    check("check pass (layouts, inheritance, notes, theme)", c["pass"], [x for x in c["checks"] if not x["pass"]])
    check("no explicit placeholder geometry", all(s.get("explicit_geometry_placeholders", 0) == 0 for s in c["slides"]))
    # edit the built deck
    plan2 = {"slides": [{"keep": 1}, {"keep": 3, "replace": {"25.03": "25.03"}, "notes": "new note"},
                        {"layout": "Title and Content", "title": "Inserted", "body": ["new point"], "notes": "n"}, {"keep": 2, "set": {"title": "Edited title"}}]}
    pj = os.path.join(d, "p2.json"); json.dump(plan2, open(pj, "w"))
    out2 = os.path.join(d, "deck2.pptx")
    r = run("build", "--template", t, "--base", out, "--plan", pj, "--out", out2)
    check("edit build", os.path.exists(out2), r.stdout + r.stderr)
    r = run("diff", out, out2, "--build-report", os.path.join(d, "deck2_build.json"), "--out", os.path.join(d, "diff.json"))
    df = json.load(open(os.path.join(d, "diff.json")))
    check("diff: 1 new, 1 deleted (slide 4), moved slides", df["summary"]["new"] == 1 and df["deleted_before_slides"] == [4] and df["summary"]["moved"] >= 2, df["summary"])
    r = run("extract", out2, "--out", os.path.join(d, "x.json"))
    x = json.load(open(os.path.join(d, "x.json")))
    check("edited title present", any(s.get("title") == "Edited title" for s in x["slides"]))
    check("notes replaced", any(s["notes"] == "new note" for s in x["slides"]))
    r = run("check", out2, "--template", t, "--out", os.path.join(d, "c2.json"))
    check("edited deck still passes check", json.load(open(os.path.join(d, "c2.json")))["pass"])
    run("material", os.path.join(EX, "example_source.md"), "--out", os.path.join(d, "corpus.json"))
    run("verify", "--plan", os.path.join(EX, "example_plan.json"), "--corpus", os.path.join(d, "corpus.json"), "--pptx", out, "--out", os.path.join(d, "cm.json"))
    cm = json.load(open(os.path.join(d, "cm.json")))
    check("verify: all numbers supported", cm["summary"]["unsupported_numbers"] == 0, cm["summary"])
    bad = json.load(open(os.path.join(EX, "example_plan.json")))
    bad["slides"][2]["table"]["rows"][2][1] = "24.99"
    bj = os.path.join(d, "bad.json"); json.dump(bad, open(bj, "w"))
    run("verify", "--plan", bj, "--corpus", os.path.join(d, "corpus.json"), "--out", os.path.join(d, "cm2.json"))
    cm2 = json.load(open(os.path.join(d, "cm2.json")))
    check("verify flags an invented number", cm2["summary"]["unsupported_numbers"] >= 1)
    if shutil.which("soffice") or shutil.which("libreoffice"):
        r = run("render", out, "--outdir", os.path.join(d, "r"))
        rj = json.load(open(os.path.join(d, "r", "render.json")))
        check("LibreOffice render: PDF pages = 4", rj.get("pdf_pages") == 4, rj)
    else:
        print("SKIP render (no LibreOffice)")
print("FAILURES:", fails)
sys.exit(1 if fails else 0)

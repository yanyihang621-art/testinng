#!/usr/bin/env python3
"""pptkit - editable academic PPTX from a real template, standard library only (no python-pptx).

  inspect T.pptx [--out F.json]                 masters, layouts, placeholders (type/idx/box/font size), theme, slides
  extract DECK.pptx [--out plan.json] [--media DIR]  text/placeholders/tables/pictures/notes per slide as a plan you can edit
  build --template T.pptx --plan plan.json --out deck.pptx [--base START.pptx]
                                                 new slides on the template's own layouts (placeholders inherit geometry,
                                                 fonts, colours); keep / reorder / edit slides of a starting deck
  render deck.pptx --outdir D [--png]            LibreOffice PDF export (+ PNG pages via pdftoppm); records the renderer
  check deck.pptx [--plan plan.json] [--pdf F.pdf] [--template T.pptx] [--out F.json]
                                                 package integrity, layout inheritance, overflow estimate, min font,
                                                 notes, picture aspect/bounds, PDF page count/text, slide-count target
  material /input [more paths] --out corpus.json  flatten JSON(any shape)/PDF/MD/PPTX into located segments (+ corpus.md)
  verify --plan plan.json --corpus corpus.json --pptx deck.pptx --out content_map.json   numbers/quotes on slides vs sources
  retemplate START.pptx --template T.pptx --out plan.json   map every old slide onto the new template's layouts (+ _layout_map.csv)
  blank-template --out T.pptx                     minimal 16:9 template (only when no template is supplied; say so)
  result --case /input/case.json --base draft.json --out /app/output/result.json   contract-complete result + path check
  pdftext PAPER.pdf --out F.json                 page-tagged text of a paper (pdftotext / PyMuPDF / pypdf), figure & table captions
  pdffigs PAPER.pdf --outdir D [--pages 3,5]     extract embedded images / render pages for figure reuse (provenance logged)
  figcrop-all PAPER.pdf --outdir D               crop every captioned figure/table at once (+ figures_index.json with sanity)
  locate --corpus corpus.json --query "phrase" [--query "25.03"]   locator + exact snippet for sources/quotes
  figcrop PAPER.pdf --page 5 --label "Figure 4" --out fig4.png   render page + crop the figure above its caption (tables: below)
  crop IMG --box x0,y0,x1,y1 --out F.png         crop a rendered page to one figure (fractions or pixels)
  diff BEFORE.pptx AFTER.pptx [--build-report F] --out diff.json   slide-by-slide change record (+ diff.md)

Plan JSON (see references/plan-schema.md):
{"slides": [
  {"layout": "Title Slide", "title": "...", "subtitle": "...", "notes": "...", "source": "paper p1"},
  {"layout": "Title and Content", "title": "...", "body": ["point", ["sub-point"], "point"], "notes": "...",
   "image": {"path": "fig2.png", "caption": "Fig. 2 (paper p.5)"}, "table": {"rows": [["h1","h2"],["a","b"]]},
   "sources": ["p.3 Sec 2.1", "Fig. 2"]},
  {"keep": 3, "set": {"title": "new title"}, "replace": {"old": "new"}, "notes": "..."}   # slide 3 of --base
]}
"""
import argparse, copy, json, math, os, re, shutil, struct, subprocess, sys, tempfile, time, zipfile
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

VERSION = "1.0.0"
NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    "ct": "http://schemas.openxmlformats.org/package/2006/content-types",
}
for k, v in NS.items():
    if k not in ("rel", "ct"):
        ET.register_namespace(k, v)
RT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
CT_SLIDE = "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"
CT_NOTES = "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"
CT_NOTESMASTER = "application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml"
CT_THEME = "application/vnd.openxmlformats-officedocument.theme+xml"
EMU_IN = 914400
EMU_PT = 12700
A = "{%s}" % NS["a"]
P = "{%s}" % NS["p"]
R = "{%s}" % NS["r"]


def q(tag):
    pre, t = tag.split(":")
    return "{%s}%s" % (NS[pre], t)


# ----------------------------------------------------------------- package
class Pkg:
    """In-memory OPC package: parts dict name->bytes, rels and content types helpers."""

    def __init__(self, path):
        self.path = path
        z = zipfile.ZipFile(path)
        self.parts = {n: z.read(n) for n in z.namelist() if not n.endswith("/")}
        z.close()

    def xml(self, name):
        return ET.fromstring(self.parts[name])

    def put_xml(self, name, root):
        self.parts[name] = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + ET.tostring(root)

    @staticmethod
    def rels_name(part):
        d, f = os.path.split(part)
        return (d + "/" if d else "") + "_rels/" + f + ".rels"

    def rels(self, part):
        n = self.rels_name(part)
        if n not in self.parts:
            return []
        root = ET.fromstring(self.parts[n])
        out = []
        for r in root:
            out.append({"Id": r.get("Id"), "Type": r.get("Type"), "Target": r.get("Target"), "TargetMode": r.get("TargetMode")})
        return out

    def write_rels(self, part, rels):
        root = ET.Element("{%s}Relationships" % NS["rel"])
        for r in rels:
            e = ET.SubElement(root, "{%s}Relationship" % NS["rel"], Id=r["Id"], Type=r["Type"], Target=r["Target"])
            if r.get("TargetMode"):
                e.set("TargetMode", r["TargetMode"])
        self.parts[self.rels_name(part)] = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + ET.tostring(root, default_namespace=NS["rel"]) if False else \
            b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + _rels_xml(rels)

    @staticmethod
    def resolve(part, target):
        if target.startswith("/"):
            return target.lstrip("/")
        base = os.path.dirname(part)
        return os.path.normpath(os.path.join(base, target)).replace("\\", "/")

    def rel_target(self, part, rtype_suffix):
        for r in self.rels(part):
            if r["Type"].endswith("/" + rtype_suffix):
                return self.resolve(part, r["Target"])
        return None

    def content_types(self):
        root = ET.fromstring(self.parts["[Content_Types].xml"])
        d, o = {}, {}
        for e in root:
            if e.tag.endswith("Default"):
                d[e.get("Extension").lower()] = e.get("ContentType")
            else:
                o[e.get("PartName")] = e.get("ContentType")
        return d, o

    def set_content_types(self, d, o):
        s = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">']
        for k, v in sorted(d.items()):
            s.append('<Default Extension="%s" ContentType="%s"/>' % (k, v))
        for k, v in sorted(o.items()):
            if k.lstrip("/") in self.parts:
                s.append('<Override PartName="%s" ContentType="%s"/>' % (k, v))
        s.append("</Types>")
        self.parts["[Content_Types].xml"] = "".join(s).encode("utf-8")

    def save(self, out):
        os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
        tmp = out + ".tmp"
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            order = ["[Content_Types].xml", "_rels/.rels"] + sorted(n for n in self.parts if n not in ("[Content_Types].xml", "_rels/.rels"))
            for n in order:
                if n in self.parts:
                    z.writestr(n, self.parts[n])
        os.replace(tmp, out)


def _rels_xml(rels):
    s = ['<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
    for r in rels:
        s.append('<Relationship Id="%s" Type="%s" Target="%s"%s/>' % (r["Id"], r["Type"], escape(r["Target"], {'"': "&quot;"}),
                                                                       ' TargetMode="%s"' % r["TargetMode"] if r.get("TargetMode") else ""))
    s.append("</Relationships>")
    return "".join(s).encode("utf-8")


def next_rid(rels):
    n = 1
    ids = {r["Id"] for r in rels}
    while "rId%d" % n in ids:
        n += 1
    return "rId%d" % n


# ----------------------------------------------------------------- reading
def pres_info(pkg):
    pres = pkg.xml("ppt/presentation.xml")
    sz = pres.find(q("p:sldSz"))
    cx, cy = int(sz.get("cx")), int(sz.get("cy"))
    rels = {r["Id"]: r for r in pkg.rels("ppt/presentation.xml")}
    slides = []
    lst = pres.find(q("p:sldIdLst"))
    if lst is not None:
        for s in lst:
            rid = s.get(R + "id")
            slides.append({"id": s.get("id"), "rid": rid, "part": pkg.resolve("ppt/presentation.xml", rels[rid]["Target"])})
    masters = []
    ml = pres.find(q("p:sldMasterIdLst"))
    for m in (ml if ml is not None else []):
        masters.append(pkg.resolve("ppt/presentation.xml", rels[m.get(R + "id")]["Target"]))
    return {"cx": cx, "cy": cy, "slides": slides, "masters": masters}


def _xfrm(sp):
    x = sp.find(".//" + A + "xfrm")
    if x is None:
        x = sp.find(".//" + P + "xfrm")
    if x is None:
        return None
    off, ext = x.find(A + "off"), x.find(A + "ext")
    if off is None or ext is None:
        return None
    return [int(off.get("x")), int(off.get("y")), int(ext.get("cx")), int(ext.get("cy"))]


def _ph(sp):
    ph = sp.find(".//" + P + "nvPr/" + P + "ph")
    if ph is None:
        return None
    return {"type": ph.get("type", "obj"), "idx": ph.get("idx", "0"), "orient": ph.get("orient"), "sz": ph.get("sz"),
            "attrs": {k: v for k, v in ph.attrib.items() if k in ("type", "idx", "orient", "sz")}}


def _lvl1_size(el):
    if el is None:
        return None
    d = el.find(".//" + A + "lvl1pPr/" + A + "defRPr")
    if d is not None and d.get("sz"):
        return int(d.get("sz")) / 100
    return None


def _text_of(sp):
    paras = []
    for p in sp.iter(A + "p"):
        t = "".join((r.text or "") for r in p.iter(A + "t"))
        lvl = p.find(A + "pPr")
        paras.append({"text": t, "lvl": int(lvl.get("lvl", "0")) if lvl is not None else 0})
    return paras


def master_info(pkg, master):
    m = pkg.xml(master)
    tx = m.find(q("p:txStyles"))
    sizes = {}
    if tx is not None:
        for k, tag in (("title", "p:titleStyle"), ("body", "p:bodyStyle"), ("other", "p:otherStyle")):
            sizes[k] = _lvl1_size(tx.find(q(tag)))
    phs = {}
    for sp in m.iter(P + "sp"):
        ph = _ph(sp)
        if ph:
            phs[ph["type"]] = {"box": _xfrm(sp), "font_pt": _lvl1_size(sp.find(P + "txBody")), **ph}
    theme = pkg.rel_target(master, "theme")
    fonts, colors = {}, {}
    if theme and theme in pkg.parts:
        th = pkg.xml(theme)
        for k in ("majorFont", "minorFont"):
            f = th.find(".//" + A + k)
            if f is not None:
                fonts[k] = {"latin": f.find(A + "latin").get("typeface") if f.find(A + "latin") is not None else None,
                            "ea": f.find(A + "ea").get("typeface") if f.find(A + "ea") is not None else None}
                for s in f.findall(A + "font"):
                    if s.get("script") in ("Hans", "Hant", "Jpan"):
                        fonts[k]["script_" + s.get("script")] = s.get("typeface")
        cs = th.find(".//" + A + "clrScheme")
        if cs is not None:
            for c in cs:
                v = c.find(A + "srgbClr")
                sysc = c.find(A + "sysClr")
                colors[c.tag.split("}")[1]] = v.get("val") if v is not None else (sysc.get("lastClr") if sysc is not None else None)
    return {"part": master, "text_sizes_pt": sizes, "placeholders": phs, "theme": theme, "fonts": fonts, "colors": colors}


def layout_info(pkg, layout, minfo):
    L = pkg.xml(layout)
    cSld = L.find(q("p:cSld"))
    name = cSld.get("name") if cSld is not None else os.path.basename(layout)
    phs = []
    for sp in L.iter(P + "sp"):
        ph = _ph(sp)
        if not ph:
            continue
        box = _xfrm(sp) or (minfo["placeholders"].get(ph["type"], {}) or {}).get("box")
        if box is None and ph["type"] in ("ctrTitle",):
            box = minfo["placeholders"].get("title", {}).get("box")
        if box is None and ph["type"] in ("obj", "subTitle", "pic", "tbl", "chart", "body", "dgm", "media"):
            box = minfo["placeholders"].get("body", {}).get("box")
        size = _lvl1_size(sp.find(P + "txBody"))
        if size is None and ph["type"] in ("dt", "ftr", "sldNum"):
            size = (minfo["placeholders"].get(ph["type"], {}) or {}).get("font_pt") or 12
        if size is None:
            size = minfo["text_sizes_pt"].get("title" if ph["type"] in ("title", "ctrTitle") else "body")
        nm = sp.find(".//" + P + "cNvPr")
        phs.append({"type": ph["type"], "idx": ph["idx"], "attrs": ph["attrs"], "name": nm.get("name") if nm is not None else "", "box": box, "font_pt": size,
                    "text": " / ".join(x["text"] for x in _text_of(sp) if x["text"])[:80]})
    for pic in L.iter(P + "pic"):
        ph = _ph(pic)
        if ph:
            phs.append({"type": ph["type"], "idx": ph["idx"], "attrs": ph["attrs"], "name": "picture", "box": _xfrm(pic) or minfo["placeholders"].get("body", {}).get("box"), "font_pt": None})
    return {"part": layout, "name": name, "type": L.get("type"), "placeholders": phs}


def template_info(pkg):
    pi = pres_info(pkg)
    out = {"slide_size_emu": [pi["cx"], pi["cy"]], "slide_size_in": [round(pi["cx"] / EMU_IN, 3), round(pi["cy"] / EMU_IN, 3)],
           "aspect": "16:9" if abs(pi["cx"] / pi["cy"] - 16 / 9) < 0.02 else "4:3" if abs(pi["cx"] / pi["cy"] - 4 / 3) < 0.02 else "%.3f" % (pi["cx"] / pi["cy"]),
           "masters": [], "layouts": [], "slides": []}
    for m in pi["masters"]:
        mi = master_info(pkg, m)
        out["masters"].append(mi)
        for r in pkg.rels(m):
            if r["Type"].endswith("/slideLayout"):
                lp = pkg.resolve(m, r["Target"])
                li = layout_info(pkg, lp, mi)
                li["master"] = m
                out["layouts"].append(li)
    for i, s in enumerate(pi["slides"], 1):
        out["slides"].append(slide_summary(pkg, s["part"], i))
    nm = [r for r in pkg.rels("ppt/presentation.xml") if r["Type"].endswith("/notesMaster")]
    out["has_notes_master"] = bool(nm)
    return out


def slide_summary(pkg, part, i):
    S = pkg.xml(part)
    lay = pkg.rel_target(part, "slideLayout")
    shapes = []
    for sp in S.iter():
        if sp.tag in (P + "sp", P + "pic", P + "graphicFrame"):
            nm = sp.find(".//" + P + "cNvPr")
            ph = _ph(sp)
            kind = sp.tag.split("}")[1]
            if kind == "graphicFrame":
                kind = "table" if sp.find(".//" + A + "tbl") is not None else "graphicFrame"
            txt = " | ".join(x["text"] for x in _text_of(sp) if x["text"]) if kind in ("sp", "table") else ""
            shapes.append({"name": nm.get("name") if nm is not None else "", "kind": kind, "ph": ph, "box": _xfrm(sp), "text": txt[:300]})
    notes = ""
    np_ = pkg.rel_target(part, "notesSlide")
    if np_ and np_ in pkg.parts:
        N = pkg.xml(np_)
        for sp in N.iter(P + "sp"):
            ph = _ph(sp)
            if ph and ph["type"] == "body":
                notes = "\n".join(x["text"] for x in _text_of(sp))
    lname = None
    if lay and lay in pkg.parts:
        c = pkg.xml(lay).find(q("p:cSld"))
        lname = c.get("name") if c is not None else None
    return {"n": i, "part": part, "layout": lname, "layout_part": lay, "shapes": shapes, "notes": notes}


# ----------------------------------------------------------------- inspect / extract
def cmd_inspect(a):
    pkg = Pkg(a.pptx)
    info = template_info(pkg)
    info["file"] = a.pptx
    if a.out:
        json.dump(info, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("slide size %s in (%s); masters %d; layouts %d; slides %d; notes master %s" % (
        info["slide_size_in"], info["aspect"], len(info["masters"]), len(info["layouts"]), len(info["slides"]), info["has_notes_master"]))
    for m in info["masters"]:
        print("master %s fonts=%s title_pt=%s body_pt=%s colors=%s" % (m["part"], m["fonts"], m["text_sizes_pt"].get("title"), m["text_sizes_pt"].get("body"),
                                                                       {k: v for k, v in list(m["colors"].items())[:6]}))
    for i, l in enumerate(info["layouts"]):
        print("  layout[%d] %-32s type=%-10s ph=%s" % (i, '"%s"' % l["name"], l["type"], ["%s#%s%s" % (p["type"], p["idx"], "@%dpt" % p["font_pt"] if p.get("font_pt") else "") for p in l["placeholders"]]))
    for s in info["slides"]:
        t = [sh["text"][:60] for sh in s["shapes"] if sh["ph"] and sh["ph"]["type"] in ("title", "ctrTitle")]
        print("  slide %d layout=%s title=%s shapes=%d notes=%d chars" % (s["n"], s["layout"], t[:1], len(s["shapes"]), len(s["notes"])))
    if a.out:
        print("written:", a.out)


def cmd_extract(a):
    pkg = Pkg(a.pptx)
    pi = pres_info(pkg)
    plan = {"source_deck": a.pptx, "slide_size_in": [round(pi["cx"] / EMU_IN, 3), round(pi["cy"] / EMU_IN, 3)], "slides": []}
    if a.media:
        os.makedirs(a.media, exist_ok=True)
    for i, s in enumerate(pi["slides"], 1):
        S = pkg.xml(s["part"])
        summ = slide_summary(pkg, s["part"], i)
        e = {"n": i, "layout": summ["layout"], "notes": summ["notes"], "placeholders": [], "other_text": [], "tables": [], "pictures": []}
        rels = {r["Id"]: r for r in pkg.rels(s["part"])}
        for sp in S.iter(P + "sp"):
            ph = _ph(sp)
            paras = [x for x in _text_of(sp) if x["text"].strip()]
            nm = sp.find(".//" + P + "cNvPr").get("name")
            if ph:
                if ph["type"] in ("sldNum", "dt", "ftr"):
                    continue
                e["placeholders"].append({"type": ph["type"], "idx": ph["idx"], "name": nm, "paragraphs": paras})
                if ph["type"] in ("title", "ctrTitle"):
                    e["title"] = " ".join(x["text"] for x in paras)
                elif ph["type"] == "subTitle":
                    e["subtitle"] = " ".join(x["text"] for x in paras)
                elif "body" not in e and paras:
                    e["body"] = _paras_to_body(paras)
            elif paras:
                e["other_text"].append({"name": nm, "box": _xfrm(sp), "paragraphs": paras})
        for gf in S.iter(P + "graphicFrame"):
            tbl = gf.find(".//" + A + "tbl")
            if tbl is not None:
                rows = [["".join(t.text or "" for t in tc.iter(A + "t")) for tc in tr.findall(A + "tc")] for tr in tbl.findall(A + "tr")]
                e["tables"].append({"rows": rows, "box": _xfrm(gf)})
        for pic in S.iter(P + "pic"):
            blip = pic.find(".//" + A + "blip")
            rid = blip.get(R + "embed") if blip is not None else None
            if rid and rid in rels:
                tgt = pkg.resolve(s["part"], rels[rid]["Target"])
                rec = {"media": tgt, "box": _xfrm(pic), "name": pic.find(".//" + P + "cNvPr").get("name"), "descr": pic.find(".//" + P + "cNvPr").get("descr")}
                if a.media and tgt in pkg.parts:
                    fn = os.path.join(a.media, "s%02d_%s" % (i, os.path.basename(tgt)))
                    open(fn, "wb").write(pkg.parts[tgt])
                    rec["file"] = fn
                e["pictures"].append(rec)
        plan["slides"].append(e)
    if a.out:
        json.dump(plan, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    for e in plan["slides"]:
        print("slide %d [%s] %s | body=%s | tables=%d pics=%d other=%d notes=%d" % (e["n"], e["layout"], (e.get("title") or "")[:60],
              json.dumps(e.get("body", []), ensure_ascii=False)[:160], len(e["tables"]), len(e["pictures"]), len(e["other_text"]), len(e["notes"])))
    if a.out:
        print("written:", a.out)


def _paras_to_body(paras):
    out = []
    for p in paras:
        if p["lvl"] > 0:
            if out and isinstance(out[-1], list):
                out[-1].append(p["text"])
            else:
                out.append([p["text"]])
        else:
            out.append(p["text"])
    return out


# ----------------------------------------------------------------- building
def _img_size(data):
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", data[16:24])
    if data[:2] == b"\xff\xd8":
        i = 2
        while i < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            m = data[i + 1]
            if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                h, w = struct.unpack(">HH", data[i + 5:i + 9])
                return w, h
            ln = struct.unpack(">H", data[i + 2:i + 4])[0]
            i += 2 + ln
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return struct.unpack("<HH", data[6:10])
    return None


def _run_xml(text, lang, size=None, bold=None, color=None):
    attrs = ' lang="%s" altLang="en-US" dirty="0"' % lang
    if size:
        attrs += ' sz="%d"' % int(size * 100)
    if bold:
        attrs += ' b="1"'
    inner = '<a:solidFill><a:srgbClr val="%s"/></a:solidFill>' % color if color else ""
    return '<a:r><a:rPr%s>%s</a:rPr><a:t>%s</a:t></a:r>' % (attrs, inner, escape(text))


def _lang(text):
    return "zh-CN" if re.search(r"[㐀-鿿]", text or "") else "en-US"


def _runs(text, size=None, color=None):
    """**bold** markup -> runs."""
    out = []
    parts = re.split(r"(\*\*[^*]+\*\*)", text)
    for p in parts:
        if not p:
            continue
        if p.startswith("**") and p.endswith("**"):
            out.append(_run_xml(p[2:-2], _lang(p), size, True, color))
        else:
            out.append(_run_xml(p, _lang(p), size, None, color))
    return "".join(out) or _run_xml("", "en-US", size)


def _paragraphs(items, size=None, lvl=0, plain=False):
    """items: str | list (sub-level) | {"text","lvl","bold"}"""
    xml = []
    if isinstance(items, str):
        items = [items]
    for it in items:
        if isinstance(it, list):
            xml.append(_paragraphs(it, size, lvl + 1, plain))
            continue
        if isinstance(it, dict):
            t, l = it.get("text", ""), it.get("lvl", lvl)
        else:
            t, l = str(it), lvl
        ppr = '<a:pPr lvl="%d"/>' % l if l else ""
        if plain:
            ppr = '<a:pPr marL="0" indent="0"><a:buNone/></a:pPr>'
        xml.append("<a:p>%s%s<a:endParaRPr lang=\"%s\" dirty=\"0\"/></a:p>" % (ppr, _runs(t, size), _lang(t)))
    return "".join(xml)


def _flat(items, lvl=0):
    out = []
    if isinstance(items, str):
        return [(items, lvl)]
    for it in items or []:
        if isinstance(it, list):
            out += _flat(it, lvl + 1)
        elif isinstance(it, dict):
            out.append((it.get("text", ""), it.get("lvl", lvl)))
        else:
            out.append((str(it), lvl))
    return out


def text_width_pt(text, size):
    w = 0.0
    for ch in text:
        o = ord(ch)
        if o >= 0x2E80:
            w += 1.0
        elif ch in "il.,:;'|!":
            w += 0.28
        elif ch.isupper() or ch in "mwMW@%":
            w += 0.68
        elif ch == " ":
            w += 0.28
        else:
            w += 0.52
    return w * size


def estimate_fit(items, box, size, indent_pt=27, line=1.2, para_space=0.25, inset_pt=7.2):
    """Return (needed_height_pt, available_height_pt, lines)."""
    if not box or not size:
        return None
    wpt = box[2] / EMU_PT - 2 * inset_pt
    hpt = box[3] / EMU_PT - 2 * 3.6
    lines = 0
    h = 0
    for t, lvl in _flat(items):
        s = size * (0.9 ** lvl)
        avail = max(wpt - indent_pt * (lvl + (1 if lvl or True else 0)) * 0.6, 20)
        n = max(1, math.ceil(text_width_pt(t, s) / avail))
        lines += n
        h += n * s * line + s * para_space
    return h, hpt, lines


def fit_size(items, box, size, min_pt):
    """Largest size <= size (0.5pt steps) that fits; None if fits at template size."""
    est = estimate_fit(items, box, size)
    if est is None or est[0] <= est[1]:
        return None, est
    s = size
    while s > min_pt:
        s -= 0.5
        e = estimate_fit(items, box, s)
        if e[0] <= e[1]:
            return s, e
    return min_pt, estimate_fit(items, box, min_pt)


class Builder:
    def __init__(self, template, base=None):
        self.pkg = Pkg(base or template)
        self.tpl = Pkg(template) if base else self.pkg
        self.info = template_info(self.pkg)
        self.layouts = self.info["layouts"]
        self.log = []
        self.media_n = 0
        self.slide_n = 0
        pi = pres_info(self.pkg)
        self.cx, self.cy = pi["cx"], pi["cy"]
        self.orig_slides = pi["slides"]
        existing = [int(re.search(r"(\d+)", os.path.basename(n)).group(1)) for n in self.pkg.parts if re.match(r"ppt/slides/slide\d+\.xml$", n)]
        self.slide_n = max(existing or [0])
        notes = [int(re.search(r"(\d+)", os.path.basename(n)).group(1)) for n in self.pkg.parts if re.match(r"ppt/notesSlides/notesSlide\d+\.xml$", n)]
        self.notes_n = max(notes or [0])
        media = [n for n in self.pkg.parts if n.startswith("ppt/media/")]
        self.media_n = len(media) + 1

    # --- layout lookup
    def find_layout(self, want):
        if isinstance(want, int):
            return self.layouts[want]
        w = str(want).strip().lower()
        for l in self.layouts:
            if l["name"].strip().lower() == w:
                return l
        for l in self.layouts:
            if (l["type"] or "").lower() == w:
                return l
        for l in self.layouts:
            if w in l["name"].strip().lower():
                return l
        aliases = {"title": ["title", "ctrTitle"], "title slide": ["title"], "content": ["obj", "titleAndContent"], "title and content": ["obj"],
                   "section": ["secHead"], "two content": ["twoObj"], "comparison": ["twoTxTwoObj"], "title only": ["titleOnly"], "blank": ["blank"],
                   "picture": ["picTx"], "标题幻灯片": ["title"], "标题和内容": ["obj"], "节标题": ["secHead"], "两栏内容": ["twoObj"], "仅标题": ["titleOnly"], "空白": ["blank"]}
        for t in aliases.get(w, []):
            for l in self.layouts:
                if (l["type"] or "") == t:
                    return l
        raise KeyError("layout %r not found; available: %s" % (want, [l["name"] for l in self.layouts]))

    def ph(self, layout, roles):
        for role in roles:
            for p in layout["placeholders"]:
                if p["type"] == role:
                    return p
        return None

    def body_phs(self, layout):
        return [p for p in layout["placeholders"] if p["type"] in ("body", "obj", "tbl", "chart", "dgm", "media", "clipArt") and p["idx"] not in ("0",)] or \
               [p for p in layout["placeholders"] if p["type"] in ("body", "obj")]

    # --- shapes
    def sp_xml(self, sid, name, ph, inner_paras, size_override=None, bodypr=""):
        attrs = ph.get("attrs") or {"type": ph["type"], "idx": ph["idx"]}
        phattr = "".join(' %s="%s"' % (k, attrs[k]) for k in ("type", "orient", "sz", "idx") if k in attrs)
        return ('<p:sp><p:nvSpPr><p:cNvPr id="%d" name="%s"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph%s/></p:nvPr></p:nvSpPr>'
                '<p:spPr/><p:txBody><a:bodyPr%s/><a:lstStyle/>%s</p:txBody></p:sp>') % (sid, escape(name), phattr, bodypr, inner_paras)

    def add_media(self, slide_part, rels, data, ext):
        ext = ext.lower().lstrip(".")
        if ext == "jpg":
            ext = "jpeg"
        name = "ppt/media/pptkit_image%d.%s" % (self.media_n, ext)
        while name in self.pkg.parts:
            self.media_n += 1
            name = "ppt/media/pptkit_image%d.%s" % (self.media_n, ext)
        self.media_n += 1
        self.pkg.parts[name] = data
        rid = next_rid(rels)
        rels.append({"Id": rid, "Type": RT + "image", "Target": "../media/" + os.path.basename(name)})
        d, o = self.pkg.content_types()
        if ext not in d:
            d[ext] = {"png": "image/png", "jpeg": "image/jpeg", "gif": "image/gif", "svg": "image/svg+xml", "emf": "image/x-emf", "wmf": "image/x-wmf"}.get(ext, "image/" + ext)
            self.pkg.set_content_types(d, o)
        return rid, name

    def pic_xml(self, sid, rid, box, name, descr):
        x, y, w, h = [int(v) for v in box]
        return ('<p:pic><p:nvPicPr><p:cNvPr id="%d" name="%s" descr="%s"/><p:cNvPicPr><a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr/></p:nvPicPr>'
                '<p:blipFill><a:blip r:embed="%s"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
                '<p:spPr><a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>') % (
            sid, escape(name), escape(descr or "", {'"': "&quot;"}), rid, x, y, w, h)

    def textbox_xml(self, sid, name, box, text, size, align="ctr", italic=False, color=None):
        x, y, w, h = [int(v) for v in box]
        r = _run_xml(text, _lang(text), size, None, color)
        if italic:
            r = r.replace("<a:rPr ", '<a:rPr i="1" ', 1)
        return ('<p:sp><p:nvSpPr><p:cNvPr id="%d" name="%s"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
                '<p:spPr><a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/></p:spPr>'
                '<p:txBody><a:bodyPr wrap="square" lIns="0" rIns="0" tIns="0" bIns="0"><a:normAutofit/></a:bodyPr><a:lstStyle/><a:p><a:pPr algn="%s"/>%s</a:p></p:txBody></p:sp>') % (
            sid, escape(name), x, y, w, h, align, r)

    def table_xml(self, sid, box, rows, size, header=True, col_widths=None):
        x, y, w, h = [int(v) for v in box]
        ncol = max(len(r) for r in rows)
        widths = col_widths or [w // ncol] * ncol
        rh = int(min(h / max(len(rows), 1), size * 2.2 * EMU_PT))
        grid = "".join('<a:gridCol w="%d"/>' % cw for cw in widths)
        trs = []
        for ri, r in enumerate(rows):
            tcs = []
            for ci in range(ncol):
                t = str(r[ci]) if ci < len(r) else ""
                tcs.append('<a:tc><a:txBody><a:bodyPr/><a:lstStyle/><a:p>%s</a:p></a:txBody><a:tcPr marL="45720" marR="45720" marT="22860" marB="22860"/></a:tc>' % (
                    _run_xml(t, _lang(t), size, ri == 0 and header)))
            trs.append('<a:tr h="%d">%s</a:tr>' % (rh, "".join(tcs)))
        return ('<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="%d" name="Table %d"/><p:cNvGraphicFramePr><a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr><p:nvPr/></p:nvGraphicFramePr>'
                '<p:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></p:xfrm><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
                '<a:tbl><a:tblPr firstRow="%d" bandRow="1"><a:tableStyleId>{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}</a:tableStyleId></a:tblPr><a:tblGrid>%s</a:tblGrid>%s</a:tbl></a:graphicData></a:graphic></p:graphicFrame>') % (
            sid, sid, x, y, sum(widths), rh * len(rows), 1 if header else 0, grid, "".join(trs))

    # --- slide creation
    def new_slide(self, spec, idx_in_deck):
        lay = self.find_layout(spec.get("layout", "Title and Content"))
        switched = None
        if (spec.get("image") or spec.get("table")) and spec.get("body") is not None and spec.get("body2") is None \
                and not self.ph(lay, ["pic"]) and len(self.body_phs(lay)) < 2 and spec.get("auto_layout", True):
            two = [l for l in self.layouts if len([p for p in l["placeholders"] if p["type"] in ("obj", "body") and p["idx"] != "0"]) == 2
                   and any(p["type"] in ("title",) for p in l["placeholders"]) and (l["type"] in ("twoObj", None) or "two" in l["name"].lower() or "两" in l["name"])]
            if two:
                switched = (lay["name"], two[0]["name"])
                lay = two[0]
        rels = [{"Id": "rId1", "Type": RT + "slideLayout", "Target": "../slideLayouts/" + os.path.basename(lay["part"])}]
        self.slide_n += 1
        part = "ppt/slides/slide%d.xml" % self.slide_n
        shapes = []
        sid = 2
        rec = {"slide": idx_in_deck, "part": part, "layout": lay["name"], "placeholders_used": [], "font_adjustments": [], "warnings": []}
        if switched:
            rec["layout_switched"] = {"requested": switched[0], "used": switched[1], "reason": "text + visual need two content areas; requested layout has one"}
        min_pt = float(spec.get("min_font_pt", self.min_font))
        title_ph = self.ph(lay, ["title", "ctrTitle"])
        if spec.get("title") is not None:
            if title_ph:
                size, est = fit_size([spec["title"]], title_ph["box"], title_ph.get("font_pt") or 32, max(min_pt + 4, 20))
                paras = _paragraphs([spec["title"]], size)
                shapes.append(self.sp_xml(sid, "Title %d" % sid, title_ph, paras))
                rec["placeholders_used"].append({"role": "title", "type": title_ph["type"], "idx": title_ph["idx"]})
                if size:
                    rec["font_adjustments"].append({"role": "title", "from_pt": title_ph.get("font_pt"), "to_pt": size})
                sid += 1
            else:
                rec["warnings"].append("layout has no title placeholder; title placed as text box")
                shapes.append(self.textbox_xml(sid, "Title %d" % sid, [457200, 274320, self.cx - 914400, 914400], spec["title"], 28, "l"))
                sid += 1
        sub_ph = self.ph(lay, ["subTitle"])
        if spec.get("subtitle") is not None:
            ph = sub_ph or (self.body_phs(lay)[0] if self.body_phs(lay) else None)
            if ph:
                shapes.append(self.sp_xml(sid, "Subtitle %d" % sid, ph, _paragraphs(_lines(spec["subtitle"]), None, plain=False)))
                rec["placeholders_used"].append({"role": "subtitle", "type": ph["type"], "idx": ph["idx"]})
                sid += 1
        bodies = [p for p in self.body_phs(lay) if not (sub_ph and p is sub_ph)]
        contents = []
        if spec.get("body") is not None:
            contents.append(("body", spec["body"]))
        if spec.get("body2") is not None:
            contents.append(("body2", spec["body2"]))
        visual_box = None
        used_ph = set()
        for (role, items), ph in zip(contents, bodies):
            size, est = fit_size(items, ph["box"], ph.get("font_pt") or 24, min_pt)
            shapes.append(self.sp_xml(sid, "Content %d" % sid, ph, _paragraphs(items, size)))
            rec["placeholders_used"].append({"role": role, "type": ph["type"], "idx": ph["idx"]})
            used_ph.add(id(ph))
            if size:
                rec["font_adjustments"].append({"role": role, "from_pt": ph.get("font_pt"), "to_pt": size, "estimated_lines": est[2] if est else None})
                if est and est[0] > est[1] * 1.02:
                    rec["warnings"].append("%s likely overflows even at %spt (need ~%.0fpt of %.0fpt): split the slide or shorten" % (role, size, est[0], est[1]))
            sid += 1
        if len(contents) > len(bodies):
            rec["warnings"].append("layout %r has %d body placeholders but %d text blocks given" % (lay["name"], len(bodies), len(contents)))
        free = [p for p in bodies if id(p) not in used_ph]
        pic_ph = self.ph(lay, ["pic"])
        visual = spec.get("image") or spec.get("table")
        if visual:
            if pic_ph:
                visual_box = pic_ph["box"]
            elif free:
                visual_box = free[0]["box"]
            elif spec.get("image_box"):
                b = spec["image_box"]
                visual_box = [int(b[0] * self.cx), int(b[1] * self.cy), int(b[2] * self.cx), int(b[3] * self.cy)]
            elif bodies and contents:
                bb = bodies[0]["box"]
                # body occupies the left half; visual goes right
                visual_box = [bb[0] + bb[2] // 2 + 91440, bb[1], bb[2] // 2 - 91440, bb[3]]
                rec["warnings"].append("no free placeholder for the visual: body text and visual share the content area (check overlap in the render)")
                # shrink the text placeholder by writing an explicit xfrm? keep inheritance; instead note it
            elif bodies:
                visual_box = bodies[0]["box"]
            else:
                visual_box = [457200, int(self.cy * 0.22), self.cx - 914400, int(self.cy * 0.68)]
        if spec.get("image") and not os.path.exists(spec["image"].get("path", "")):
            rec["warnings"].append("image file not found, slide built without it: %s" % spec["image"].get("path"))
            rec["missing_image"] = spec["image"].get("path")
            spec = dict(spec, image=None)
        if spec.get("image"):
            im = spec["image"]
            data = open(im["path"], "rb").read()
            wh = _img_size(data)
            cap_h = int(0.35 * EMU_IN) if im.get("caption") else 0
            bx = [visual_box[0], visual_box[1], visual_box[2], visual_box[3] - cap_h]
            if wh:
                sc = min(bx[2] / wh[0], bx[3] / wh[1])
                w, h = int(wh[0] * sc), int(wh[1] * sc)
                x, y = bx[0] + (bx[2] - w) // 2, bx[1] + (bx[3] - h) // 2
            else:
                x, y, w, h = bx
                rec["warnings"].append("image size unknown; stretched to box")
            rid, mname = self.add_media(part, rels, data, os.path.splitext(im["path"])[1])
            shapes.append(self.pic_xml(sid, rid, [x, y, w, h], "Picture %d" % sid, im.get("alt") or im.get("caption") or os.path.basename(im["path"])))
            rec["picture"] = {"file": im["path"], "media": mname, "px": wh, "box_emu": [x, y, w, h], "aspect_preserved": bool(wh)}
            sid += 1
            if im.get("caption"):
                shapes.append(self.textbox_xml(sid, "Caption %d" % sid, [visual_box[0], y + h + 45720, visual_box[2], cap_h - 45720], im["caption"], float(im.get("caption_pt", max(min_pt - 2, 10))), "ctr", True))
                sid += 1
        if spec.get("table"):
            tb = spec["table"]
            rows = tb["rows"]
            size = float(tb.get("font_pt", 14 if len(rows) <= 6 else 12))
            shapes.append(self.table_xml(sid, visual_box, rows, size, tb.get("header", True)))
            rec["table"] = {"rows": len(rows), "cols": max(len(r) for r in rows), "font_pt": size}
            if size * 2.2 * len(rows) > visual_box[3] / EMU_PT:
                rec["warnings"].append("table may be taller than its area (%d rows at %spt)" % (len(rows), size))
            sid += 1
            if tb.get("caption"):
                th = int(min(visual_box[3] / max(len(rows), 1), size * 2.2 * EMU_PT)) * len(rows)
                cy = min(visual_box[1] + th + 91440, visual_box[1] + visual_box[3] - 274320)
                shapes.append(self.textbox_xml(sid, "Caption %d" % sid, [visual_box[0], cy, visual_box[2], 274320], tb["caption"], max(min_pt - 2, 10), "ctr", True))
                sid += 1
        for tb in spec.get("textboxes", []):
            b = tb["box"]
            shapes.append(self.textbox_xml(sid, "Text %d" % sid, [int(b[0] * self.cx), int(b[1] * self.cy), int(b[2] * self.cx), int(b[3] * self.cy)], tb["text"], float(tb.get("font_pt", 14)), tb.get("align", "l")))
            sid += 1
        if spec.get("footer", self.footer):
            for t in ("sldNum", "ftr", "dt"):
                fp = self.ph(lay, [t])
                if fp:
                    if t == "sldNum":
                        inner = '<a:p><a:fld id="{B6F15528-21DE-4FAA-801E-634DDDAF4B2B}" type="slidenum"><a:rPr lang="en-US"/><a:t>%d</a:t></a:fld></a:p>' % idx_in_deck
                    elif t == "ftr":
                        txt = spec.get("footer_text") if isinstance(spec.get("footer_text"), str) else (self.footer if isinstance(self.footer, str) else fp.get("text", ""))
                        if not txt:
                            continue
                        inner = _paragraphs([txt])
                    else:
                        continue
                    shapes.append(self.sp_xml(sid, "%s %d" % (t, sid), fp, inner))
                    sid += 1
        xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<p:sld xmlns:a="%s" xmlns:r="%s" xmlns:p="%s"><p:cSld><p:spTree>'
               '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
               '%s</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>') % (NS["a"], NS["r"], NS["p"], "".join(shapes))
        self.pkg.parts[part] = xml.encode("utf-8")
        if spec.get("notes"):
            self.add_notes(part, rels, spec["notes"])
            rec["notes_chars"] = len(spec["notes"])
        self.pkg.parts[Pkg.rels_name(part)] = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + _rels_xml(rels)
        d, o = self.pkg.content_types()
        o["/" + part] = CT_SLIDE
        self.pkg.set_content_types(d, o)
        rec["sources"] = spec.get("sources") or spec.get("source")
        return part, rec

    def ensure_notes_master(self):
        for r in self.pkg.rels("ppt/presentation.xml"):
            if r["Type"].endswith("/notesMaster"):
                return self.pkg.resolve("ppt/presentation.xml", r["Target"])
        # create a minimal notes master with its own theme copy
        theme_src = self.info["masters"][0]["theme"]
        tn = 1
        while "ppt/theme/theme%d.xml" % tn in self.pkg.parts:
            tn += 1
        tpart = "ppt/theme/theme%d.xml" % tn
        self.pkg.parts[tpart] = self.pkg.parts[theme_src]
        nm = "ppt/notesMasters/notesMaster1.xml"
        self.pkg.parts[nm] = (NOTES_MASTER_XML % (NS["a"], NS["r"], NS["p"], self.cx, self.cy)).encode("utf-8") if False else NOTES_MASTER_XML.encode("utf-8")
        self.pkg.parts[Pkg.rels_name(nm)] = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + _rels_xml([{"Id": "rId1", "Type": RT + "theme", "Target": "../theme/" + os.path.basename(tpart)}])
        prels = self.pkg.rels("ppt/presentation.xml")
        rid = next_rid(prels)
        prels.append({"Id": rid, "Type": RT + "notesMaster", "Target": "notesMasters/notesMaster1.xml"})
        self.pkg.parts[Pkg.rels_name("ppt/presentation.xml")] = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + _rels_xml(prels)
        pres = self.pkg.xml("ppt/presentation.xml")
        lst = ET.Element(q("p:notesMasterIdLst"))
        e = ET.SubElement(lst, q("p:notesMasterId"))
        e.set(R + "id", rid)
        sm = pres.find(q("p:sldMasterIdLst"))
        children = list(pres)
        pres.insert(children.index(sm) + 1, lst)
        self.pkg.put_xml("ppt/presentation.xml", pres)
        d, o = self.pkg.content_types()
        o["/" + nm] = CT_NOTESMASTER
        o["/" + tpart] = CT_THEME
        self.pkg.set_content_types(d, o)
        self.log.append("created minimal notes master (template had none)")
        return nm

    def add_notes(self, slide_part, rels, text):
        nm = self.ensure_notes_master()
        self.notes_n += 1
        npart = "ppt/notesSlides/notesSlide%d.xml" % self.notes_n
        paras = "".join('<a:p>%s</a:p>' % _run_xml(l, _lang(l)) for l in str(text).split("\n"))
        self.pkg.parts[npart] = (NOTES_XML % paras).encode("utf-8")
        self.pkg.parts[Pkg.rels_name(npart)] = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + _rels_xml([
            {"Id": "rId1", "Type": RT + "notesMaster", "Target": "../notesMasters/" + os.path.basename(nm)},
            {"Id": "rId2", "Type": RT + "slide", "Target": "../slides/" + os.path.basename(slide_part)}])
        rels[:] = [r for r in rels if not r["Type"].endswith("/notesSlide")]
        rels.append({"Id": next_rid(rels), "Type": RT + "notesSlide", "Target": "../notesSlides/" + os.path.basename(npart)})
        d, o = self.pkg.content_types()
        o["/" + npart] = CT_NOTES
        self.pkg.set_content_types(d, o)

    def edit_kept(self, part, spec, idx_in_deck):
        """Apply set/replace/notes to an existing slide part in place."""
        rec = {"slide": idx_in_deck, "part": part, "kept_from": spec["keep"], "edits": []}
        S = self.pkg.xml(part)
        for old, new in (spec.get("replace") or {}).items():
            n = 0
            for t in S.iter(A + "t"):
                if t.text and old in t.text:
                    t.text = t.text.replace(old, new)
                    n += 1
            rec["edits"].append({"replace": old, "with": new, "runs_changed": n})
            if n == 0:
                rec.setdefault("warnings", []).append("text %r not found in a single run" % old)
        for role, val in (spec.get("set") or {}).items():
            target = None
            for sp in S.iter(P + "sp"):
                ph = _ph(sp)
                nm = sp.find(".//" + P + "cNvPr").get("name")
                if (role == "title" and ph and ph["type"] in ("title", "ctrTitle")) or (role == "subtitle" and ph and ph["type"] == "subTitle") or \
                        (role == "body" and ph and ph["type"] in ("body", "obj") and ph["idx"] != "0") or nm == role:
                    target = sp
                    break
            if target is None:
                rec.setdefault("warnings", []).append("no shape for role %r" % role)
                continue
            tx = target.find(P + "txBody")
            old_paras = tx.findall(A + "p")
            keep_rpr = None
            r0 = target.find(".//" + A + "rPr")
            for p in old_paras:
                tx.remove(p)
            frag = ET.fromstring('<x xmlns:a="%s">%s</x>' % (NS["a"], _paragraphs(_lines(val) if role != "body" else val)))
            for p in frag:
                tx.append(p)
            rec["edits"].append({"set": role, "paragraphs": len(list(frag))})
        self.pkg.put_xml(part, S)
        if spec.get("notes") is not None:
            rels = self.pkg.rels(part)
            old = self.pkg.rel_target(part, "notesSlide")
            if old and old in self.pkg.parts:
                N = self.pkg.xml(old)
                for sp in N.iter(P + "sp"):
                    ph = _ph(sp)
                    if ph and ph["type"] == "body":
                        tx = sp.find(P + "txBody")
                        for p in tx.findall(A + "p"):
                            tx.remove(p)
                        for l in str(spec["notes"]).split("\n"):
                            tx.append(ET.fromstring('<a:p xmlns:a="%s">%s</a:p>' % (NS["a"], _run_xml(l, _lang(l)))))
                self.pkg.put_xml(old, N)
            else:
                self.add_notes(part, rels, spec["notes"])
                self.pkg.parts[Pkg.rels_name(part)] = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + _rels_xml(rels)
            rec["edits"].append({"notes": len(spec["notes"])})
        return rec

    def build(self, plan, keep_unlisted=False):
        slides = plan["slides"]
        self.min_font = float(plan.get("min_font_pt", 14))
        self.footer = plan.get("footer", False)
        new_list = []
        records = []
        kept_parts = set()
        for i, spec in enumerate(slides, 1):
            if "keep" in spec:
                k = int(spec["keep"])
                if k < 1 or k > len(self.orig_slides):
                    records.append({"slide": i, "error": "keep %d out of range (base has %d slides)" % (k, len(self.orig_slides))})
                    continue
                part = self.orig_slides[k - 1]["part"]
                if part in kept_parts:
                    part = self.duplicate_slide(part)
                kept_parts.add(part)
                rec = self.edit_kept(part, spec, i)
                new_list.append(part)
                records.append(rec)
            else:
                part, rec = self.new_slide(spec, i)
                new_list.append(part)
                records.append(rec)
        # rebuild sldIdLst
        pres = self.pkg.xml("ppt/presentation.xml")
        prels = self.pkg.rels("ppt/presentation.xml")
        old_slide_rels = {r["Id"]: r for r in prels if r["Type"].endswith("/slide")}
        prels = [r for r in prels if not r["Type"].endswith("/slide")]
        lst = pres.find(q("p:sldIdLst"))
        if lst is None:
            lst = ET.Element(q("p:sldIdLst"))
            sm = pres.find(q("p:notesMasterIdLst"))
            sm = sm if sm is not None else pres.find(q("p:sldMasterIdLst"))
            pres.insert(list(pres).index(sm) + 1, lst)
        for c in list(lst):
            lst.remove(c)
        nid = 256
        for part in new_list:
            rid = next_rid(prels)
            prels.append({"Id": rid, "Type": RT + "slide", "Target": "slides/" + os.path.basename(part)})
            e = ET.SubElement(lst, q("p:sldId"))
            e.set("id", str(nid))
            e.set(R + "id", rid)
            nid += 1
        self.pkg.put_xml("ppt/presentation.xml", pres)
        self.pkg.parts[Pkg.rels_name("ppt/presentation.xml")] = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + _rels_xml(prels)
        # drop unreferenced original slides (+ their notes)
        removed = []
        for s in self.orig_slides:
            if s["part"] not in new_list:
                removed.append(s["part"])
                self.drop_slide_part(s["part"])
        self.update_app_xml(len(new_list))
        return records, removed

    def duplicate_slide(self, part):
        self.slide_n += 1
        np_ = "ppt/slides/slide%d.xml" % self.slide_n
        self.pkg.parts[np_] = self.pkg.parts[part]
        rels = [r for r in self.pkg.rels(part) if not r["Type"].endswith("/notesSlide")]
        self.pkg.parts[Pkg.rels_name(np_)] = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + _rels_xml(rels)
        d, o = self.pkg.content_types()
        o["/" + np_] = CT_SLIDE
        self.pkg.set_content_types(d, o)
        return np_

    def drop_slide_part(self, part):
        notes = self.pkg.rel_target(part, "notesSlide")
        for n in (part, Pkg.rels_name(part)):
            self.pkg.parts.pop(n, None)
        if notes:
            self.pkg.parts.pop(notes, None)
            self.pkg.parts.pop(Pkg.rels_name(notes), None)
        d, o = self.pkg.content_types()
        self.pkg.set_content_types(d, o)

    def update_app_xml(self, n):
        if "docProps/app.xml" in self.pkg.parts:
            s = self.pkg.parts["docProps/app.xml"].decode("utf-8", "replace")
            s = re.sub(r"<Slides>\d+</Slides>", "<Slides>%d</Slides>" % n, s)
            self.pkg.parts["docProps/app.xml"] = s.encode("utf-8")


def _lines(v):
    if isinstance(v, list):
        return v
    return str(v).split("\n")


NOTES_XML = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<p:notes xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
             'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
             '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
             '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Slide Image Placeholder 1"/><p:cNvSpPr><a:spLocks noGrp="1" noRot="1" noChangeAspect="1"/></p:cNvSpPr><p:nvPr><p:ph type="sldImg"/></p:nvPr></p:nvSpPr><p:spPr/></p:sp>'
             '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Notes Placeholder 2"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr><p:spPr/>'
             '<p:txBody><a:bodyPr/><a:lstStyle/>%s</p:txBody></p:sp></p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:notes>')

NOTES_MASTER_XML = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<p:notesMaster xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                    '<p:cSld><p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/></p:bgRef></p:bg><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
                    '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Slide Image Placeholder 1"/><p:cNvSpPr><a:spLocks noGrp="1" noRot="1" noChangeAspect="1"/></p:cNvSpPr><p:nvPr><p:ph type="sldImg" idx="2"/></p:nvPr></p:nvSpPr>'
                    '<p:spPr><a:xfrm><a:off x="381000" y="685800"/><a:ext cx="6096000" cy="3429000"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/><a:ln w="12700"><a:solidFill><a:prstClr val="black"/></a:solidFill></a:ln></p:spPr></p:sp>'
                    '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Notes Placeholder 2"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph type="body" sz="quarter" idx="3"/></p:nvPr></p:nvSpPr>'
                    '<p:spPr><a:xfrm><a:off x="685800" y="4400550"/><a:ext cx="5486400" cy="3600450"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
                    '<p:txBody><a:bodyPr vert="horz" lIns="91440" tIns="45720" rIns="91440" bIns="45720" rtlCol="0"/><a:lstStyle/><a:p><a:pPr lvl="0"/><a:r><a:rPr lang="en-US"/><a:t>Notes</a:t></a:r></a:p></p:txBody></p:sp>'
                    '</p:spTree></p:cSld><p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
                    '<p:notesStyle><a:lvl1pPr marL="0" algn="l" defTabSz="914400" rtl="0" eaLnBrk="1" latinLnBrk="0" hangingPunct="1"><a:defRPr sz="1200" kern="1200"><a:solidFill><a:schemeClr val="tx1"/></a:solidFill>'
                    '<a:latin typeface="+mn-lt"/><a:ea typeface="+mn-ea"/><a:cs typeface="+mn-cs"/></a:defRPr></a:lvl1pPr></p:notesStyle></p:notesMaster>')


def cmd_build(a):
    plan = json.load(open(a.plan, encoding="utf-8"))
    base_dir = os.path.dirname(os.path.abspath(a.plan))
    for s in plan["slides"]:
        im = s.get("image")
        if im and not os.path.isabs(im["path"]):
            im["path"] = os.path.join(base_dir, im["path"])
    b = Builder(a.template, a.base)
    if a.base:
        # verify the base deck uses the template's masters (by layout names)
        tl = {l["name"] for l in template_info(Pkg(a.template))["layouts"]}
        bl = {l["name"] for l in b.layouts}
        b.log.append("base deck layouts %s template layouts" % ("match" if tl <= bl else "DIFFER from"))
    t0 = time.time()
    try:
        records, removed = b.build(plan)
    except KeyError as e:
        print("ERROR", e)
        return
    b.pkg.save(a.out)
    rep = {"tool": "pptkit build %s" % VERSION, "template": a.template, "base": a.base, "plan": a.plan, "out": a.out, "slides": records,
           "removed_original_slides": removed, "log": b.log, "seconds": round(time.time() - t0, 3), "time": time.strftime("%Y-%m-%dT%H:%M:%S")}
    rp = a.report or os.path.splitext(a.out)[0] + "_build.json"
    json.dump(rep, open(rp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("built %s: %d slides (removed %d template/base slides)" % (a.out, len(records), len(removed)))
    for r in records:
        w = r.get("warnings") or []
        fa = r.get("font_adjustments") or []
        print("  %2d %-28s %s%s%s%s" % (r.get("slide", 0), (r.get("layout") or ("keep %s" % r.get("kept_from")))[:28], "(switched from %s) " % r["layout_switched"]["requested"] if r.get("layout_switched") else "",
                                     "fonts %s " % [(x["role"], x["to_pt"]) for x in fa] if fa else "", ("WARN " + "; ".join(w)) if w else "", r.get("error", "")))
    for l in b.log:
        print("  note:", l)
    print("build report:", rp)


# ----------------------------------------------------------------- render
def find_soffice():
    for c in ("soffice", "libreoffice", "/usr/bin/soffice", "/usr/lib/libreoffice/program/soffice", "/opt/libreoffice/program/soffice", "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
        p = shutil.which(c) if not os.path.isabs(c) else (c if os.path.exists(c) else None)
        if p:
            return p
    import glob
    g = glob.glob("/opt/libreoffice*/program/soffice")
    return g[0] if g else None


def cmd_render(a):
    os.makedirs(a.outdir, exist_ok=True)
    rec = {"input": a.pptx, "time": time.strftime("%Y-%m-%dT%H:%M:%S")}
    so = find_soffice()
    pdf = os.path.join(a.outdir, os.path.splitext(os.path.basename(a.pptx))[0] + ".pdf")
    if so:
        prof = tempfile.mkdtemp(prefix="lo_profile_")
        cmd = [so, "-env:UserInstallation=file://" + prof, "--headless", "--norestore", "--convert-to", "pdf", "--outdir", a.outdir, a.pptx]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=a.timeout, env=dict(os.environ, HOME=prof))
            rec.update(renderer="LibreOffice", soffice=so, returncode=r.returncode, stderr=r.stderr[-800:])
            try:
                v = subprocess.run([so, "--version"], capture_output=True, text=True, timeout=30)
                rec["renderer_version"] = v.stdout.strip()[:120]
            except Exception:
                pass
        except subprocess.TimeoutExpired:
            rec.update(renderer="LibreOffice", error="timeout after %ss" % a.timeout)
        shutil.rmtree(prof, ignore_errors=True)
    else:
        rec["renderer"] = None
        rec["error"] = "LibreOffice (soffice) not found: no real render possible"
    if os.path.exists(pdf):
        rec["pdf"] = pdf
        rec["pdf_pages"] = pdf_pages(pdf)
    elif a.fallback:
        fb = os.path.join(a.outdir, os.path.splitext(os.path.basename(a.pptx))[0] + "_TEXT_PREVIEW_NOT_RENDER.pdf")
        text_pdf(a.pptx, fb)
        rec["fallback_pdf"] = fb
        rec["fallback_note"] = "text-only outline PDF written by pptkit (NOT a visual render; layout/fonts not represented)"
    if a.png and rec.get("pdf"):
        pp = shutil.which("pdftoppm")
        if pp:
            pre = os.path.join(a.outdir, "page")
            subprocess.run([pp, "-png", "-r", str(a.dpi), rec["pdf"], pre], capture_output=True, timeout=a.timeout)
            rec["png"] = sorted(os.path.join(a.outdir, f) for f in os.listdir(a.outdir) if f.startswith("page") and f.endswith(".png"))
        else:
            try:
                import fitz
                doc = fitz.open(rec["pdf"])
                rec["png"] = []
                for i, pg in enumerate(doc, 1):
                    f = os.path.join(a.outdir, "page-%02d.png" % i)
                    pg.get_pixmap(dpi=a.dpi).save(f)
                    rec["png"].append(f)
            except Exception as e:
                rec["png_error"] = "no pdftoppm / PyMuPDF: %s" % e
        if a.contact and rec.get("png"):
            rec["contact_sheet"] = contact_sheet(rec["png"], os.path.join(a.outdir, "contact_sheet.png"))
    json.dump(rec, open(os.path.join(a.outdir, "render.json"), "w"), ensure_ascii=False, indent=2)
    print(json.dumps({k: (v if k != "png" else "%d pages" % len(v)) for k, v in rec.items() if k != "stderr"}, ensure_ascii=False))


def contact_sheet(pngs, out, cols=4, width=1600):
    try:
        from PIL import Image
    except Exception:
        return None
    ims = [Image.open(p) for p in pngs]
    w = width // cols
    h = int(w * ims[0].height / ims[0].width)
    rows = math.ceil(len(ims) / cols)
    sheet = Image.new("RGB", (cols * w, rows * h), "white")
    for i, im in enumerate(ims):
        sheet.paste(im.convert("RGB").resize((w - 4, h - 4)), ((i % cols) * w + 2, (i // cols) * h + 2))
    sheet.save(out)
    return out


def pdf_pages(pdf):
    try:
        out = subprocess.run(["pdfinfo", pdf], capture_output=True, text=True, timeout=60).stdout
        m = re.search(r"Pages:\s+(\d+)", out)
        if m:
            return int(m.group(1))
    except Exception:
        pass
    data = open(pdf, "rb").read()
    return len(re.findall(rb"/Type\s*/Page[^s]", data))


def text_pdf(pptx, out):
    """Minimal text-only PDF (Helvetica, ASCII-safe) so a reviewer still gets per-slide text when no renderer exists."""
    pkg = Pkg(pptx)
    pi = pres_info(pkg)
    pages = []
    for i, s in enumerate(pi["slides"], 1):
        summ = slide_summary(pkg, s["part"], i)
        lines = ["Slide %d (layout: %s) - TEXT PREVIEW, NOT A RENDER" % (i, summ["layout"])]
        for sh in summ["shapes"]:
            if sh["text"]:
                lines += [sh["text"][k:k + 95] for k in range(0, len(sh["text"]), 95)]
        pages.append(lines)
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for lines in pages:
        content = "BT /F1 11 Tf 40 560 Td 14 TL " + " ".join("(%s) '" % l.encode("latin-1", "replace").decode("latin-1").replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for l in lines[:38]) + " ET"
        objs.append("<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content))
        objs.append("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % (len(objs)))
        kids.append(len(objs))
    objs[1] = "<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join("%d 0 R" % k for k in kids), len(kids))
    s = "%PDF-1.4\n"
    offs = []
    for i, o in enumerate(objs, 1):
        offs.append(len(s.encode("latin-1")))
        s += "%d 0 obj\n%s\nendobj\n" % (i, o)
    x = len(s.encode("latin-1"))
    s += "xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + "".join("%010d 00000 n \n" % o for o in offs)
    s += "trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, x)
    open(out, "wb").write(s.encode("latin-1", "replace"))


# ----------------------------------------------------------------- check
def cmd_check(a):
    res = {"deck": a.pptx, "checks": [], "slides": [], "time": time.strftime("%Y-%m-%dT%H:%M:%S")}

    def add(name, ok, detail=None, level="error"):
        res["checks"].append({"check": name, "pass": bool(ok), "detail": detail, "level": level})
    try:
        z = zipfile.ZipFile(a.pptx)
        bad = z.testzip()
        add("zip integrity", bad is None, bad)
        pkg = Pkg(a.pptx)
    except Exception as e:
        add("zip opens", False, str(e))
        _finish_check(res, a)
        return
    d, o = pkg.content_types()
    missing_ct = [n for n in pkg.parts if not n.endswith(".rels") and n != "[Content_Types].xml" and "/" + n not in o and os.path.splitext(n)[1].lstrip(".").lower() not in d]
    add("every part has a content type", not missing_ct, missing_ct[:10])
    broken = []
    for n in pkg.parts:
        if n.endswith(".rels"):
            src = n.replace("_rels/", "").rsplit(".rels", 1)[0]
            for r in pkg.rels(src):
                if r.get("TargetMode") == "External":
                    continue
                t = pkg.resolve(src, r["Target"])
                if t not in pkg.parts:
                    broken.append("%s -> %s" % (src, r["Target"]))
    add("all internal relationships resolve", not broken, broken[:10])
    bad_xml = []
    for n, b in pkg.parts.items():
        if n.endswith(".xml") or n.endswith(".rels"):
            try:
                ET.fromstring(b)
            except ET.ParseError as e:
                bad_xml.append("%s: %s" % (n, e))
    add("all XML parts parse", not bad_xml, bad_xml[:5])
    info = template_info(pkg)
    pi = pres_info(pkg)
    n = len(pi["slides"])
    res["n_slides"] = n
    if a.slides:
        lo, _, hi = a.slides.partition("-")
        lo = int(lo)
        hi = int(hi or lo)
        add("slide count %d within target %s" % (n, a.slides), lo <= n <= hi)
    lay_by_part = {l["part"]: l for l in info["layouts"]}
    plan = json.load(open(a.plan, encoding="utf-8")) if a.plan else None
    tlay = None
    if a.template:
        tinfo = template_info(Pkg(a.template))
        tlay = {l["name"] for l in tinfo["layouts"]}
        tm = tinfo["masters"][0]
        dm = info["masters"][0]
        add("deck master theme fonts equal template", tm["fonts"] == dm["fonts"], {"template": tm["fonts"], "deck": dm["fonts"]})
        add("deck theme colours equal template", tm["colors"] == dm["colors"])
        add("deck slide size equals template", tinfo["slide_size_emu"] == info["slide_size_emu"], {"template": tinfo["slide_size_in"], "deck": info["slide_size_in"]})
        import hashlib
        tp = Pkg(a.template)
        ident = []
        for n in sorted(x for x in tp.parts if re.match(r"ppt/(slideMasters/slideMaster|slideLayouts/slideLayout|theme/theme)\d+\.xml$", x)):
            h1 = hashlib.sha256(tp.parts[n]).hexdigest()
            h2 = hashlib.sha256(pkg.parts[n]).hexdigest() if n in pkg.parts else None
            ident.append({"part": n, "template_sha256": h1[:16], "deck_sha256": (h2 or "")[:16], "identical": h1 == h2})
        res["template_part_identity"] = ident
        add("master/layout/theme parts byte-identical to the template", all(x["identical"] for x in ident), [x["part"] for x in ident if not x["identical"]])
    min_font = float(a.min_font)
    no_notes = []
    for i, s in enumerate(info["slides"], 1):
        srec = {"n": i, "layout": s["layout"], "issues": []}
        lay = lay_by_part.get(s["layout_part"])
        if lay is None:
            srec["issues"].append("slide has no valid layout relationship")
        else:
            if tlay is not None and lay["name"] not in tlay:
                srec["issues"].append("layout %r not from the template" % lay["name"])
            lay_idx = {(p["type"], p["idx"]) for p in lay["placeholders"]} | {("idx", p["idx"]) for p in lay["placeholders"]}
            S = pkg.xml(s["part"])
            explicit_geom = 0
            for sp in S.iter(P + "sp"):
                ph = _ph(sp)
                if not ph:
                    continue
                if ph["type"] in ("dt", "ftr", "sldNum"):
                    continue
                if ph["type"] in ("title", "ctrTitle"):
                    ok = any(p["type"] in ("title", "ctrTitle") for p in lay["placeholders"])
                else:
                    ok = ("idx", ph["idx"]) in lay_idx
                if not ok:
                    srec["issues"].append("placeholder %s idx=%s has no counterpart in layout %r (inheritance broken)" % (ph["type"], ph["idx"], lay["name"]))
                if sp.find(P + "spPr/" + A + "xfrm") is not None:
                    explicit_geom += 1
                for rpr in sp.iter(A + "rPr"):
                    if rpr.get("sz") and int(rpr.get("sz")) / 100 < min_font:
                        srec["issues"].append("explicit font %.1fpt < %.1fpt in %s" % (int(rpr.get("sz")) / 100, min_font, ph["type"]))
                        break
                # overflow estimate with inherited size
                lp = next((p for p in lay["placeholders"] if (p["type"] == ph["type"] and ph["type"] in ("title", "ctrTitle", "subTitle")) or p["idx"] == ph["idx"]), None)
                if lp and lp.get("box") and lp.get("font_pt"):
                    paras = [(x["text"], x["lvl"]) for x in _text_of(sp) if x["text"].strip()]
                    rsz = [int(r.get("sz")) / 100 for r in sp.iter(A + "rPr") if r.get("sz")]
                    size = min(rsz) if rsz else lp["font_pt"]
                    box = _xfrm(sp) or lp["box"]
                    est = estimate_fit([{"text": t, "lvl": l} for t, l in paras], box, size)
                    if est and est[0] > est[1] * 1.08:
                        srec["issues"].append("possible text overflow in %s (est. %.0fpt needed / %.0fpt box at %spt)" % (ph["type"], est[0], est[1], size))
            srec["explicit_geometry_placeholders"] = explicit_geom
        for sh in s["shapes"]:
            if sh["kind"] == "pic" and sh["box"]:
                x, y, w, h = sh["box"]
                if x < 0 or y < 0 or x + w > pi["cx"] + 1 or y + h > pi["cy"] + 1:
                    srec["issues"].append("picture %s extends beyond the slide" % sh["name"])
        if not s["notes"].strip():
            no_notes.append(i)
        srec["notes_chars"] = len(s["notes"])
        srec["title"] = next((sh["text"] for sh in s["shapes"] if sh["ph"] and sh["ph"]["type"] in ("title", "ctrTitle")), "")
        res["slides"].append(srec)
    add("no slide-level issues", not any(s["issues"] for s in res["slides"]), [("slide %d" % s["n"], s["issues"]) for s in res["slides"] if s["issues"]][:20])
    if a.require_notes:
        add("every slide has speaker notes", not no_notes, no_notes)
    else:
        add("speaker notes present", not no_notes, no_notes, level="warning")
    titles = [s["title"] for s in res["slides"]]
    dup = sorted({t for t in titles if t and titles.count(t) > 1})
    add("slide titles unique", not dup, dup, level="warning")
    # pictures aspect
    if a.pdf:
        if os.path.exists(a.pdf):
            pp = pdf_pages(a.pdf)
            add("PDF page count == slide count", pp == n, {"pdf_pages": pp, "slides": n})
            txt = pdf_text(a.pdf)
            if txt is not None:
                missing = []
                for s in res["slides"]:
                    t = re.sub(r"\s+", "", s["title"] or "")[:20]
                    if t and t not in re.sub(r"\s+", "", txt):
                        missing.append(s["n"])
                add("each slide title found in PDF text (font/glyph sanity)", not missing, missing)
            fonts = pdf_fonts(a.pdf)
            if fonts is not None:
                res["pdf_fonts"] = fonts
                notemb = [f for f in fonts if not f.get("embedded")]
                add("all PDF fonts embedded", not notemb, notemb[:5], level="warning")
        else:
            add("PDF exists", False, a.pdf)
    _finish_check(res, a)


def _finish_check(res, a):
    res["pass"] = all(c["pass"] for c in res["checks"] if c["level"] == "error")
    if a.out:
        json.dump(res, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("check %s: pass=%s slides=%s" % (res["deck"], res["pass"], res.get("n_slides")))
    for c in res["checks"]:
        print("  [%s] %s%s" % ("ok" if c["pass"] else ("WARN" if c["level"] == "warning" else "FAIL"), c["check"], "" if c["pass"] else "  -> %s" % json.dumps(c["detail"], ensure_ascii=False)[:400]))
    if a.out:
        print("written:", a.out)


def pdf_text(pdf):
    if shutil.which("pdftotext"):
        r = subprocess.run(["pdftotext", "-layout", pdf, "-"], capture_output=True, text=True, timeout=120)
        return r.stdout
    try:
        import fitz
        return "\n".join(p.get_text() for p in fitz.open(pdf))
    except Exception:
        pass
    try:
        import pypdf
        return "\n".join(p.extract_text() or "" for p in pypdf.PdfReader(pdf).pages)
    except Exception:
        return None


def pdf_fonts(pdf):
    if shutil.which("pdffonts"):
        out = subprocess.run(["pdffonts", pdf], capture_output=True, text=True, timeout=60).stdout.splitlines()[2:]
        fonts = []
        for l in out:
            parts = l.split()
            if len(parts) >= 5:
                emb = [x for x in parts if x in ("yes", "no")]
                fonts.append({"name": parts[0], "embedded": emb[0] == "yes" if emb else None})
        return fonts
    return None


# ----------------------------------------------------------------- paper tools
def cmd_pdftext(a):
    pages = []
    how = None
    if shutil.which("pdftotext"):
        n = pdf_pages(a.pdf)
        for i in range(1, n + 1):
            r = subprocess.run(["pdftotext", "-layout", "-f", str(i), "-l", str(i), a.pdf, "-"], capture_output=True, text=True, timeout=120)
            pages.append(r.stdout)
        how = "pdftotext -layout"
    else:
        try:
            import fitz
            pages = [p.get_text() for p in fitz.open(a.pdf)]
            how = "PyMuPDF"
        except Exception:
            try:
                import pypdf
                pages = [p.extract_text() or "" for p in pypdf.PdfReader(a.pdf).pages]
                how = "pypdf"
            except Exception as e:
                print("ERROR no PDF text tool:", e)
                return
    caps = []
    for i, t in enumerate(pages, 1):
        for m in re.finditer(r"^\s*((?:Fig(?:ure)?\.?|Table|Scheme|图|表)\s*S?\d+[A-Za-z]?[.:|]?)\s*(.{0,200})", t, re.M):
            caps.append({"page": i, "label": re.sub(r"\s+", " ", m.group(1)).strip(), "text": m.group(2).strip()})
    heads = []
    for i, t in enumerate(pages, 1):
        for m in re.finditer(r"^\s*((?:\d+(?:\.\d+)*\.?|[IVX]+\.)\s+[A-Z][^\n]{2,80}|(?:Abstract|Introduction|Methods?|Materials and Methods|Results(?: and Discussion)?|Discussion|Conclusions?|References|Acknowledg\w+|摘要|引言|方法|结果|讨论|结论|参考文献))\s*$", t, re.M):
            heads.append({"page": i, "heading": m.group(1).strip()})
    low_text = [i for i, t in enumerate(pages, 1) if len(t.strip()) < 200]
    out = {"pdf": a.pdf, "tool": how, "n_pages": len(pages), "pages": [{"page": i, "chars": len(t), "text": t} for i, t in enumerate(pages, 1)],
           "captions": caps, "headings": heads, "low_text_pages": low_text,
           "note": "low_text_pages may be scanned/image-only: OCR (tesseract) needed before quoting them" if low_text else None}
    json.dump(out, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("pdftext via %s: %d pages, %d chars; %d captions; %d headings; low-text pages %s -> %s" % (
        how, len(pages), sum(len(p) for p in pages), len(caps), len(heads), low_text, a.out))
    for c in caps[:40]:
        print("  p%d %s %s" % (c["page"], c["label"], c["text"][:90]))
    for h in heads[:40]:
        print("  p%d # %s" % (h["page"], h["heading"]))


def cmd_pdffigs(a):
    os.makedirs(a.outdir, exist_ok=True)
    rec = {"pdf": a.pdf, "images": [], "pages": []}
    if shutil.which("pdfimages"):
        lst = subprocess.run(["pdfimages", "-list", a.pdf], capture_output=True, text=True, timeout=120).stdout.splitlines()[2:]
        subprocess.run(["pdfimages", "-png", "-p", a.pdf, os.path.join(a.outdir, "img")], capture_output=True, timeout=300)
        files = sorted(f for f in os.listdir(a.outdir) if f.startswith("img"))
        for f in files:
            m = re.match(r"img-(\d+)-(\d+)\.png", f)
            p = os.path.join(a.outdir, f)
            wh = _img_size(open(p, "rb").read()[:64]) if f.endswith(".png") else None
            if wh and (wh[0] < a.min_px or wh[1] < a.min_px):
                os.remove(p)
                continue
            rec["images"].append({"file": p, "page": int(m.group(1)) if m else None, "px": wh})
        rec["image_tool"] = "pdfimages"
    pages = [int(x) for x in a.pages.split(",")] if a.pages else []
    for pg in pages:
        if shutil.which("pdftoppm"):
            pre = os.path.join(a.outdir, "page%03d" % pg)
            subprocess.run(["pdftoppm", "-png", "-r", str(a.dpi), "-f", str(pg), "-l", str(pg), "-singlefile", a.pdf, pre], capture_output=True, timeout=300)
            rec["pages"].append({"page": pg, "file": pre + ".png"})
        else:
            try:
                import fitz
                f = os.path.join(a.outdir, "page%03d.png" % pg)
                fitz.open(a.pdf)[pg - 1].get_pixmap(dpi=a.dpi).save(f)
                rec["pages"].append({"page": pg, "file": f})
            except Exception as e:
                rec.setdefault("errors", []).append("render page %d: %s" % (pg, e))
    json.dump(rec, open(os.path.join(a.outdir, "figures.json"), "w"), ensure_ascii=False, indent=2)
    print("embedded images kept: %d; page renders: %d -> %s/figures.json" % (len(rec["images"]), len(rec["pages"]), a.outdir))
    for i in rec["images"][:30]:
        print("  p%s %s %s" % (i["page"], os.path.basename(i["file"]), i["px"]))


def _bbox_lines(pdf, page):
    r = subprocess.run(["pdftotext", "-bbox-layout", "-f", str(page), "-l", str(page), pdf, "-"], capture_output=True, text=True, timeout=120)
    t = r.stdout
    m = re.search(r'<page width="([\d.]+)" height="([\d.]+)"', t)
    W, H = float(m.group(1)), float(m.group(2))
    lines = []
    for blk in re.findall(r"<block[^>]*>(.*?)</block>", t, re.S):
        bl = re.findall(r'<line xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</line>', blk, re.S)
        for x0, y0, x1, y1, body in bl:
            words = re.findall(r"<word[^>]*>(.*?)</word>", body, re.S)
            txt = " ".join(words).replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
            lines.append({"x0": float(x0), "y0": float(y0), "x1": float(x1), "y1": float(y1), "text": txt, "block_lines": len(bl)})
    return W, H, lines


def figure_box(pdf, page, label):
    """Heuristic: region above (Figure) or below (Table) the caption line, bounded by the nearest paragraph-like text line."""
    W, H, lines = _bbox_lines(pdf, page)
    num = re.search(r"\d+", label).group(0)
    is_table = label.lower().startswith(("table", "表"))
    cap = None
    cands = [l for l in lines if re.match(r"^\s*(Fig(?:ure)?\.?|Table|Tab\.|图|表)\s*%s\b" % num, l["text"]) and (l["text"].lower().startswith("tab") == is_table or l["text"][:1] in "图表")]
    strong = [l for l in cands if re.match(r"^\s*\S+\s*%s\s*[.:|：。]" % num, l["text"])]
    cap = (strong or cands or [None])[0]
    if not cap:
        return None
    widths = sorted(l["x1"] - l["x0"] for l in lines if len(l["text"]) > 40)
    single_col = bool(widths) and widths[len(widths) // 2] > 0.6 * W
    full = single_col or (cap["x1"] - cap["x0"]) > 0.55 * W or (cap["x0"] < 0.3 * W and cap["x1"] > 0.7 * W)
    if full:
        cx0, cx1 = 0.04 * W, 0.96 * W
    elif cap["x0"] < W / 2:
        cx0, cx1 = 0.04 * W, 0.5 * W
    else:
        cx0, cx1 = 0.5 * W, 0.96 * W
    colw = cx1 - cx0
    def numeric_frac(l):
        toks = l["text"].split()
        return sum(1 for t in toks if re.search(r"\d", t)) / max(len(toks), 1)

    def para_like(l):
        return (l["x1"] - l["x0"]) > 0.7 * colw and l["block_lines"] >= 3 and len(l["text"]) > 40 and numeric_frac(l) < 0.3
    inside = [l for l in lines if l["x1"] > cx0 and l["x0"] < cx1 and l is not cap]
    if is_table:
        # caption may sit above (most journals) or below (CVPR/IEEE) the table: pick the side with numeric rows next to it
        def side_score(cands):
            n = 0
            for l in cands[:8]:
                if para_like(l):
                    break
                n += numeric_frac(l) >= 0.3
            return n
        above = sorted([l for l in inside if l["y1"] <= cap["y0"] + 1], key=lambda l: -l["y1"])
        below = sorted([l for l in inside if l["y0"] >= cap["y1"] - 1], key=lambda l: l["y0"])
        if side_score(above) > side_score(below):
            is_table = False  # crop above, like a figure
    if not is_table:
        above = sorted([l for l in inside if l["y1"] <= cap["y0"] + 1], key=lambda l: -l["y1"])
        top = 0.04 * H
        for l in above:
            if para_like(l):
                top = l["y1"] + 2
                break
        box = [cx0, top, cx1, cap["y0"] - 1]
    else:
        below = sorted([l for l in inside if l["y0"] >= cap["y1"] - 1], key=lambda l: l["y0"])
        bot = 0.96 * H
        for l in below:
            if para_like(l):
                bot = l["y0"] - 2
                break
        box = [cx0, cap["y0"] - 1, cx1, bot]
    return {"page": page, "box_frac": [box[0] / W, box[1] / H, box[2] / W, box[3] / H], "caption": cap["text"], "full_width": full}


def cmd_figcrop(a):
    """Render the page and crop one figure/table by its caption: figcrop PAPER.pdf --page 5 --label "Figure 4" --out fig4.png"""
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    fb = figure_box(a.pdf, a.page, a.label) if shutil.which("pdftotext") else None
    tmp = tempfile.mkdtemp()
    pre = os.path.join(tmp, "pg")
    if shutil.which("pdftoppm"):
        subprocess.run(["pdftoppm", "-png", "-r", str(a.dpi), "-f", str(a.page), "-l", str(a.page), "-singlefile", a.pdf, pre], capture_output=True, timeout=300)
    else:
        import fitz
        fitz.open(a.pdf)[a.page - 1].get_pixmap(dpi=a.dpi).save(pre + ".png")
    from PIL import Image
    im = Image.open(pre + ".png")
    Wp, Hp = im.size
    rec = {"pdf": a.pdf, "page": a.page, "label": a.label, "dpi": a.dpi}
    if a.box:
        b = [float(v) for v in a.box.split(",")]
        rec["method"] = "manual box"
    elif fb:
        b = fb["box_frac"]
        rec.update(method="caption-anchored heuristic (pdftotext -bbox-layout)", caption_line=fb["caption"])
    else:
        b = [0, 0, 1, 1]
        rec["method"] = "caption not found: whole page"
    crop = im.crop((int(b[0] * Wp), int(b[1] * Hp), int(b[2] * Wp), int(b[3] * Hp)))
    # trim white margins
    try:
        from PIL import ImageChops
        bg = Image.new(crop.mode, crop.size, (255, 255, 255) if crop.mode == "RGB" else 255)
        bb = ImageChops.difference(crop.convert(bg.mode), bg).getbbox()
        if bb:
            crop = crop.crop((max(bb[0] - 6, 0), max(bb[1] - 6, 0), min(bb[2] + 6, crop.width), min(bb[3] + 6, crop.height)))
    except Exception:
        pass
    crop.save(a.out)
    rec.update(box_frac=[round(x, 4) for x in b], out=a.out, px=crop.size)
    shutil.rmtree(tmp, ignore_errors=True)
    json.dump(rec, open(os.path.splitext(a.out)[0] + "_crop.json", "w"), ensure_ascii=False, indent=2)
    print(json.dumps(rec, ensure_ascii=False))


def cmd_figcrop_all(a):
    """Crop every captioned figure/table of a paper in one call; sanity-check each crop (size, ink, caption found)."""
    os.makedirs(a.outdir, exist_ok=True)
    caps = []
    n = pdf_pages(a.pdf)
    seen = set()
    for pg in range(1, n + 1):
        try:
            W, H, lines = _bbox_lines(a.pdf, pg)
        except Exception:
            continue
        for l in lines:
            m = re.match(r"^\s*(Fig(?:ure)?\.?|Table|Tab\.|图|表)\s*(S?\d+)\s*[.:|：。]", l["text"])
            if m:
                kind = "Table" if m.group(1).lower().startswith("tab") or m.group(1) == "表" else "Figure"
                key = (kind, m.group(2))
                if key in seen:
                    continue
                seen.add(key)
                caps.append({"page": pg, "label": "%s %s" % (kind, m.group(2)), "caption": l["text"][:200]})
    out = []
    from PIL import Image, ImageChops
    for c in caps:
        fn = os.path.join(a.outdir, "%s%s.png" % ("fig" if c["label"].startswith("Figure") else "tab", c["label"].split()[1]))
        b = argparse.Namespace(pdf=a.pdf, page=c["page"], label=c["label"], out=fn, dpi=a.dpi, box=None)
        import io, contextlib
        with contextlib.redirect_stdout(io.StringIO()):
            try:
                cmd_figcrop(b)
            except Exception as e:
                c["error"] = str(e)
                out.append(c)
                continue
        meta = json.load(open(os.path.splitext(fn)[0] + "_crop.json"))
        im = Image.open(fn).convert("L")
        ink = sum(1 for v in im.resize((min(200, im.width), min(200, im.height))).getdata() if v < 200) / float(min(200, im.width) * min(200, im.height))
        frac_h = meta["box_frac"][3] - meta["box_frac"][1]
        ok = im.width >= 150 and im.height >= 60 and ink > 0.01 and frac_h > 0.04
        c.update(file=fn, px=list(im.size), box_frac=meta["box_frac"], method=meta.get("method"), ink_fraction=round(ink, 3),
                 sanity="ok" if ok else "suspect (tiny/empty crop: use figcrop --box or skip this figure)")
        out.append(c)
    json.dump({"pdf": a.pdf, "figures": out}, open(os.path.join(a.outdir, "figures_index.json"), "w"), ensure_ascii=False, indent=1)
    print("figcrop --all: %d captions -> %s/figures_index.json" % (len(out), a.outdir))
    for c in out:
        print("  p%-2d %-10s %-9s %s | %s" % (c["page"], c["label"], c.get("sanity", c.get("error", ""))[:9], os.path.basename(c.get("file", "-")), c["caption"][:80]))


def cmd_locate(a):
    """Find where phrases/numbers occur in the corpus: prints locator + exact snippet (use as source/quote)."""
    corpus = json.load(open(a.corpus, encoding="utf-8"))["corpus"]
    qs = list(a.query or [])
    if a.file:
        qs += [l.strip() for l in open(a.file, encoding="utf-8") if l.strip()]
    res = []
    for q in qs:
        qn = re.sub(r"\s+", " ", q).strip().lower()
        hits = []
        for c in corpus:
            t = re.sub(r"\s+", " ", c["text"])
            k = t.lower().find(qn)
            if k >= 0:
                hits.append({"loc": "%s#%s" % (c["src"], c["loc"]), "quote": t[max(0, k - 60):k + len(q) + 60]})
        if not hits:  # token overlap fallback
            toks = set(re.findall(r"[\w.%]+", qn))
            best = sorted(corpus, key=lambda c: -len(toks & set(re.findall(r"[\w.%]+", c["text"].lower()))))[:2]
            hits = [{"loc": "%s#%s" % (c["src"], c["loc"]), "quote": re.sub(r"\s+", " ", c["text"])[:200], "approximate": True} for c in best]
        res.append({"query": q, "hits": hits[:a.max]})
    if a.out:
        json.dump(res, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for r in res:
        print("Q: %s" % r["query"])
        for h in r["hits"]:
            print("   %s%s | ...%s..." % (h["loc"], " (approx)" if h.get("approximate") else "", h["quote"][:220]))


def cmd_crop(a):
    from PIL import Image
    im = Image.open(a.image)
    W, H = im.size
    x0, y0, x1, y1 = [float(v) for v in a.box.split(",")]
    box = (int(x0 * W), int(y0 * H), int(x1 * W), int(y1 * H)) if max(x0, y0, x1, y1) <= 1 else (int(x0), int(y0), int(x1), int(y1))
    im.crop(box).save(a.out)
    print("cropped %s %s -> %s %s" % (a.image, box, a.out, im.crop(box).size))


def _slide_texts(path):
    pkg = Pkg(path)
    out = []
    for i, s in enumerate(pres_info(pkg)["slides"], 1):
        summ = slide_summary(pkg, s["part"], i)
        paras = []
        for sh in summ["shapes"]:
            if sh["text"] and not (sh["ph"] and sh["ph"]["type"] in ("dt", "ftr", "sldNum")):
                paras += [x for x in sh["text"].split(" | ") if x]
        title = next((sh["text"] for sh in summ["shapes"] if sh["ph"] and sh["ph"]["type"] in ("title", "ctrTitle")), "")
        pics = sum(1 for sh in summ["shapes"] if sh["kind"] == "pic")
        S = pkg.xml(s["part"])
        sizes = sorted({int(r.get("sz")) / 100 for r in S.iter(A + "rPr") if r.get("sz")})
        geo = sum(1 for sp in S.iter(P + "sp") if _ph(sp) and sp.find(P + "spPr/" + A + "xfrm") is not None)
        out.append({"n": i, "title": title, "layout": summ["layout"], "paras": paras, "notes": summ["notes"], "pictures": pics, "part": s["part"],
                    "placeholders": sum(1 for sh in summ["shapes"] if sh["ph"]), "free_shapes": sum(1 for sh in summ["shapes"] if not sh["ph"]),
                    "tables": sum(1 for sh in summ["shapes"] if sh["kind"] == "table"), "explicit_font_pt": sizes, "explicit_geometry_placeholders": geo})
    return out


def cmd_diff(a):
    import difflib
    A_, B_ = _slide_texts(a.before), _slide_texts(a.after)
    mapping = {}
    if a.build_report and os.path.exists(a.build_report):
        rep = json.load(open(a.build_report, encoding="utf-8"))
        for r in rep.get("slides", []):
            if r.get("kept_from"):
                mapping[r["slide"]] = r["kept_from"]
    used = set(mapping.values())
    rows = []
    for b in B_:
        src = mapping.get(b["n"])
        if src is None and not mapping:
            # match by title similarity
            best = max(A_, key=lambda x: difflib.SequenceMatcher(None, x["title"], b["title"]).ratio(), default=None)
            if best and difflib.SequenceMatcher(None, best["title"], b["title"]).ratio() > 0.8 and best["n"] not in used:
                src = best["n"]
                used.add(src)
        if src is None:
            rows.append({"after": b["n"], "before": None, "status": "new", "title_after": b["title"], "layout": b["layout"]})
            continue
        a0 = A_[src - 1]
        d = [l for l in difflib.unified_diff(a0["paras"], b["paras"], lineterm="", n=0) if not l.startswith(("---", "+++", "@@"))]
        nd = a0["notes"] != b["notes"]
        st = "unchanged" if not d and not nd and a0["layout"] == b["layout"] and a0["pictures"] == b["pictures"] else "edited"
        rows.append({"after": b["n"], "before": src, "status": st, "moved": src != b["n"], "title_before": a0["title"], "title_after": b["title"],
                     "layout_before": a0["layout"], "layout_after": b["layout"], "text_diff": d, "notes_changed": nd,
                     "format": {k: {"before": a0[k], "after": b[k]} for k in ("placeholders", "free_shapes", "pictures", "tables", "explicit_font_pt", "explicit_geometry_placeholders")},
                     "notes_chars": {"before": len(a0["notes"] or ""), "after": len(b["notes"] or "")}})
    deleted = [x["n"] for x in A_ if x["n"] not in {r["before"] for r in rows if r["before"]}]
    res = {"before": a.before, "after": a.after, "slides": rows, "deleted_before_slides": deleted,
           "summary": {"new": sum(r["status"] == "new" for r in rows), "edited": sum(r["status"] == "edited" for r in rows),
                       "unchanged": sum(r["status"] == "unchanged" for r in rows), "deleted": len(deleted), "moved": sum(1 for r in rows if r.get("moved"))}}
    if a.out:
        json.dump(res, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        md = ["# Slide-by-slide diff", "", "before: `%s`  after: `%s`" % (a.before, a.after), "", "| after | before | status | title | changes |", "|---|---|---|---|---|"]
        for r in rows:
            ch = "; ".join(r.get("text_diff", []))[:300].replace("|", "/")
            if r.get("notes_changed"):
                ch += " [notes changed]"
            if r.get("layout_before") and r.get("layout_before") != r.get("layout_after"):
                ch += " [layout %s -> %s]" % (r["layout_before"], r["layout_after"])
            for k, v in (r.get("format") or {}).items():
                if v["before"] != v["after"]:
                    ch += " [%s %s -> %s]" % (k, v["before"], v["after"])
            md.append("| %s | %s | %s%s | %s | %s |" % (r["after"], r["before"] or "-", r["status"], " (moved)" if r.get("moved") else "", (r.get("title_after") or "").replace("|", "/"), ch or "-"))
        md.append("")
        md.append("Deleted slides of the original: %s" % (deleted or "none"))
        open(os.path.splitext(a.out)[0] + ".md", "w", encoding="utf-8").write("\n".join(md) + "\n")
    print("diff:", res["summary"], "deleted:", deleted)
    for r in rows:
        print("  after %s <- before %s: %s %s" % (r["after"], r["before"], r["status"], ("; ".join(r.get("text_diff", [])))[:160]))


def cmd_result(a):
    case = json.load(open(a.case, encoding="utf-8")) if a.case and os.path.exists(a.case) else {}
    res = json.load(open(a.base, encoding="utf-8")) if a.base and os.path.exists(a.base) else {}
    contract = case.get("output_contract")
    if isinstance(contract, list):
        fields = [c if isinstance(c, str) else c.get("name") or c.get("field") for c in contract]
    elif isinstance(contract, dict):
        fields = list(contract.get("required_fields") or contract.get("fields") or contract.keys())
    elif isinstance(contract, str):
        fields = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", contract)
    else:
        fields = []
    res["case_id"] = case.get("case_id", res.get("case_id"))
    for kv in a.set or []:
        k, _, v = kv.partition("=")
        try:
            res[k] = json.loads(v)
        except ValueError:
            res[k] = v
    for kv in a.set_json or []:
        k, _, pth = kv.partition("=")
        res[k] = json.load(open(pth, encoding="utf-8"))
    missing = []
    for f in fields:
        if f and f not in res:
            spec = contract.get(f) if isinstance(contract, dict) else None
            if isinstance(spec, dict) and spec.get("type") == "path" and spec.get("value"):
                res[f] = spec["value"]
            else:
                res[f] = None
                missing.append(f)
    res.setdefault("status", "partial")
    broken = []

    def walk(o):
        if isinstance(o, str) and (o.startswith("/app/") or re.match(r"^[\w./-]+\.(pptx|pdf|png|json|md|csv|txt|svg)$", o)):
            pth = o if o.startswith("/") else os.path.join(os.path.dirname(os.path.abspath(a.out)), o)
            if not os.path.exists(pth):
                broken.append(o)
        elif isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(res)
    res["_contract_check"] = {"contract_fields": fields, "unfilled_fields": missing, "broken_paths": broken, "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    json.dump(res, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("result.json: case_id=%s fields=%s unfilled=%s broken_paths=%s status=%s" % (res["case_id"], fields, missing, broken, res.get("status")))


def _layout_kind(layout_type, n_body, has_title, has_sub, has_pic):
    t = (layout_type or "").lower()
    if t in ("title", "ctrtitle") or (has_sub and n_body == 0):
        return "title"
    if t == "sechead":
        return "section"
    if t in ("twoobj", "twotxtwoobj", "objtx") or n_body >= 2:
        return "two"
    if t in ("pictx",) or has_pic:
        return "picture"
    if t == "titleonly" or (has_title and n_body == 0):
        return "title_only"
    if t == "blank" or not has_title:
        return "blank"
    return "content"


def cmd_retemplate(a):
    """Map every slide of a starting deck onto the target template's layouts and write an editable plan + layout map."""
    src = Pkg(a.start)
    tgt = template_info(Pkg(a.template))
    sinfo = template_info(src)
    os.makedirs(a.media, exist_ok=True)
    tl = []
    for i, l in enumerate(tgt["layouts"]):
        nb = len([p for p in l["placeholders"] if p["type"] in ("body", "obj") and p["idx"] != "0"])
        k = _layout_kind(l["type"], nb, any(p["type"] in ("title", "ctrTitle") for p in l["placeholders"]),
                         any(p["type"] == "subTitle" for p in l["placeholders"]), any(p["type"] == "pic" for p in l["placeholders"]))
        tl.append((k, l["name"], i))
    by_kind = {}
    for k, n, i in tl:
        by_kind.setdefault(k, n)
    plan = {"source_deck": a.start, "target_template": a.template, "min_font_pt": a.min_font, "footer": True, "slides": []}
    rows = []
    pi = pres_info(src)
    for i, sl in enumerate(pi["slides"], 1):
        S = src.xml(sl["part"])
        summ = slide_summary(src, sl["part"], i)
        rels = {r["Id"]: r for r in src.rels(sl["part"])}
        title, sub, bodies, other, tables, pics = None, None, [], [], [], []
        for sp in S.iter(P + "sp"):
            ph = _ph(sp)
            paras = [x for x in _text_of(sp) if x["text"].strip()]
            if not paras:
                continue
            if ph and ph["type"] in ("title", "ctrTitle"):
                title = " ".join(x["text"] for x in paras)
            elif ph and ph["type"] == "subTitle":
                sub = "\n".join(x["text"] for x in paras)
            elif ph and ph["type"] in ("dt", "ftr", "sldNum"):
                continue
            elif ph:
                bodies.append(_paras_to_body(paras))
            else:
                other.append({"text": "\n".join(x["text"] for x in paras), "box": _xfrm(sp)})
        for gf in S.iter(P + "graphicFrame"):
            tbl = gf.find(".//" + A + "tbl")
            if tbl is not None:
                tables.append([["".join(t.text or "" for t in tc.iter(A + "t")) for tc in tr.findall(A + "tc")] for tr in tbl.findall(A + "tr")])
        for pic in S.iter(P + "pic"):
            blip = pic.find(".//" + A + "blip")
            rid = blip.get(R + "embed") if blip is not None else None
            if rid in rels:
                t = src.resolve(sl["part"], rels[rid]["Target"])
                if t in src.parts:
                    fn = os.path.join(a.media, "s%02d_%s" % (i, os.path.basename(t)))
                    open(fn, "wb").write(src.parts[t])
                    nm = pic.find(".//" + P + "cNvPr")
                    pics.append({"path": fn, "alt": nm.get("descr") or nm.get("name")})
        # title-less slides: promote the first short text box
        if title is None and other and len(other[0]["text"]) < 90:
            title = other.pop(0)["text"].replace("\n", " ")
        # free text boxes become body text (keeps content; geometry from template)
        if other:
            extra = [o["text"] for o in other]
            if bodies:
                bodies[-1] = bodies[-1] + extra
            else:
                bodies.append(extra)
        src_layout = summ["layout"] or ""
        lname = src_layout.lower()
        if i == 1 and (sub is not None or not bodies) or "title slide" in lname or "封面" in lname:
            kind = "title"
        elif (not bodies and not pics and not tables and title) and ("section" in lname or "节" in lname or "章" in lname or len(title or "") < 40):
            kind = "section" if not (i == len(pi["slides"])) else "title_only"
        elif (bodies and (pics or tables)) or len(bodies) >= 2:
            kind = "two"
        elif pics or tables:
            kind = "title_only"
        else:
            kind = "content"
        layout = by_kind.get(kind) or by_kind.get("content") or tgt["layouts"][0]["name"]
        spec = {"layout": layout, "title": title or "", "notes": summ["notes"] or None, "sources": ["starting deck slide %d" % i], "origin_slide": i}
        if kind == "title":
            spec["subtitle"] = sub or ("\n".join(b if isinstance(b, str) else " ".join(b) for b in bodies[0]) if bodies else "")
        else:
            if sub:
                bodies.insert(0, [sub])
            if bodies:
                spec["body"] = bodies[0]
            if len(bodies) > 1:
                spec["body2"] = [x for b in bodies[1:] for x in b]
            if pics:
                spec["image"] = {"path": pics[0]["path"], "alt": pics[0]["alt"]}
            if tables:
                spec["table"] = {"rows": tables[0]}
        lost = []
        if len(pics) > 1:
            lost.append("%d extra pictures not placed (only one visual per slide): %s" % (len(pics) - 1, [p["path"] for p in pics[1:]]))
        if len(tables) > 1:
            lost.append("%d extra tables not placed" % (len(tables) - 1))
        if pics and tables:
            lost.append("slide has both picture and table: table kept, picture in media only")
            spec.pop("image", None)
        if spec.get("notes") is None:
            spec.pop("notes")
        plan["slides"].append(spec)
        rows.append({"slide": i, "source_layout": src_layout, "kind": kind, "target_layout": layout, "title": (title or "")[:60],
                     "n_text_blocks": len(bodies), "pictures": len(pics), "tables": len(tables), "notes": bool(summ["notes"]), "not_carried": lost})
    json.dump(plan, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    mp = os.path.splitext(a.out)[0] + "_layout_map.csv"
    import csv as _csv
    with open(mp, "w", newline="", encoding="utf-8") as f:
        w = _csv.writer(f)
        w.writerow(["slide", "source_layout", "kind", "target_layout", "title", "text_blocks", "pictures", "tables", "notes", "not_carried"])
        for r in rows:
            w.writerow([r["slide"], r["source_layout"], r["kind"], r["target_layout"], r["title"], r["n_text_blocks"], r["pictures"], r["tables"], r["notes"], "; ".join(r["not_carried"])])
    print("retemplate: %d slides -> plan %s, map %s" % (len(rows), a.out, mp))
    print("target layouts by kind:", by_kind)
    for r in rows:
        print("  %2d %-22s -> %-18s %-11s %s%s" % (r["slide"], r["source_layout"][:22], r["target_layout"][:18], r["kind"], r["title"][:40], (" NOT CARRIED: " + "; ".join(r["not_carried"])) if r["not_carried"] else ""))



def _sp_ph(id_, name, attrs, box=None, lst=""):
    x = '<p:sp><p:nvSpPr><p:cNvPr id="%d" name="%s"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph%s/></p:nvPr></p:nvSpPr>' % (id_, name, attrs)
    x += '<p:spPr>%s</p:spPr>' % ('<a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm>' % tuple(box) if box else "")
    para = '<a:p><a:fld id="{B6F15528-21DE-4FAA-801E-634DDDAF4B2B}" type="slidenum"><a:rPr lang="en-US"/><a:t>&#8249;#&#8250;</a:t></a:fld></a:p>' if 'type="sldNum"' in attrs else '<a:p><a:endParaRPr lang="en-US"/></a:p>'
    x += '<p:txBody><a:bodyPr/><a:lstStyle>%s</a:lstStyle>%s</p:txBody></p:sp>' % (lst, para)
    return x


def blank_template(out, title_font="Arial", body_font="Arial", ea_font="Noto Sans CJK SC", accent="1F4E79"):
    """Write a minimal but complete 16:9 template: 1 master, 6 layouts, theme, no slides."""
    W, H = 12192000, 6858000
    NSD = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
    hdr = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    grp = '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
    T = [609600, 365760, 10972800, 1143000]
    B = [609600, 1645920, 10972800, 4572000]
    foot = [[609600, 6355080, 2743200, 365760], [4038600, 6355080, 4114800, 365760], [8839200, 6355080, 2743200, 365760]]
    def lvl(n, sz, bullet=True):
        bu = '<a:buFont typeface="Arial"/><a:buChar char="&#8226;"/>' if bullet else "<a:buNone/>"
        return '<a:lvl%dpPr marL="%d" indent="-228600">%s<a:defRPr sz="%d"><a:solidFill><a:schemeClr val="tx1"/></a:solidFill><a:latin typeface="+mn-lt"/><a:ea typeface="+mn-ea"/></a:defRPr></a:lvl%dpPr>' % (n, 228600 * n + 114300, bu, sz, n)
    master = hdr + '<p:sldMaster %s><p:cSld><p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/></p:bgRef></p:bg><p:spTree>%s' % (NSD, grp)
    master += '<p:sp><p:nvSpPr><p:cNvPr id="20" name="Accent bar"/><p:cNvSpPr/><p:nvPr userDrawn="1"/></p:nvSpPr><p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="%d" cy="137160"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:solidFill><a:schemeClr val="accent1"/></a:solidFill><a:ln><a:noFill/></a:ln></p:spPr></p:sp>' % W
    master += _sp_ph(2, "Title Placeholder 1", ' type="title"', T) + _sp_ph(3, "Text Placeholder 2", ' type="body" idx="1"', B)
    master += _sp_ph(4, "Date Placeholder 3", ' type="dt" sz="half" idx="2"', foot[0]) + _sp_ph(5, "Footer Placeholder 4", ' type="ftr" sz="quarter" idx="3"', foot[1])
    master += _sp_ph(6, "Slide Number Placeholder 5", ' type="sldNum" sz="quarter" idx="4"', foot[2], '<a:lvl1pPr algn="r"><a:defRPr sz="1200"/></a:lvl1pPr>')
    master += '</p:spTree></p:cSld><p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
    master += '<p:sldLayoutIdLst>%s</p:sldLayoutIdLst>' % "".join('<p:sldLayoutId id="%d" r:id="rId%d"/>' % (2147483649 + i, i + 1) for i in range(6))
    master += ('<p:txStyles><p:titleStyle><a:lvl1pPr algn="l"><a:defRPr sz="3600" b="1"><a:solidFill><a:schemeClr val="accent1"/></a:solidFill><a:latin typeface="+mj-lt"/><a:ea typeface="+mj-ea"/></a:defRPr></a:lvl1pPr></p:titleStyle>'
               '<p:bodyStyle>%s%s%s</p:bodyStyle><p:otherStyle><a:lvl1pPr><a:defRPr sz="1800"/></a:lvl1pPr></p:otherStyle></p:txStyles></p:sldMaster>') % (lvl(1, 2400), lvl(2, 2000), lvl(3, 1800))
    def layout(name, typ, shapes):
        return hdr + '<p:sldLayout %s type="%s" preserve="1"><p:cSld name="%s"><p:spTree>%s%s</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>' % (NSD, typ, name, grp, shapes)
    ft = _sp_ph(10, "Date 9", ' type="dt" sz="half" idx="10"', foot[0]) + _sp_ph(11, "Footer 10", ' type="ftr" sz="quarter" idx="11"', foot[1]) + \
        _sp_ph(12, "Slide Number 11", ' type="sldNum" sz="quarter" idx="12"', foot[2], '<a:lvl1pPr algn="r"><a:defRPr sz="1200"/></a:lvl1pPr>')
    half = B[2] // 2 - 152400
    lays = [
        ("Title Slide", "title", _sp_ph(2, "Title 1", ' type="ctrTitle"', [914400, 2130552, 10363200, 1470025], '<a:lvl1pPr algn="ctr"><a:defRPr sz="4000"/></a:lvl1pPr>') +
         _sp_ph(3, "Subtitle 2", ' type="subTitle" idx="1"', [1828800, 3886200, 8534400, 1752600], '<a:lvl1pPr marL="0" indent="0" algn="ctr"><a:buNone/><a:defRPr sz="2000"/></a:lvl1pPr>') + ft),
        ("Title and Content", "obj", _sp_ph(2, "Title 1", ' type="title"') + _sp_ph(3, "Content Placeholder 2", ' idx="1"') + ft),
        ("Section Header", "secHead", _sp_ph(2, "Title 1", ' type="title"', [831850, 1709738, 10515600, 2852737], '<a:lvl1pPr><a:defRPr sz="4000"/></a:lvl1pPr>') +
         _sp_ph(3, "Text 2", ' type="body" idx="1"', [831850, 4589463, 10515600, 1500187], '<a:lvl1pPr marL="0" indent="0"><a:buNone/><a:defRPr sz="2000"/></a:lvl1pPr>') + ft),
        ("Two Content", "twoObj", _sp_ph(2, "Title 1", ' type="title"') + _sp_ph(3, "Content 2", ' sz="half" idx="1"', [B[0], B[1], half, B[3]]) +
         _sp_ph(4, "Content 3", ' sz="half" idx="2"', [B[0] + half + 304800, B[1], half, B[3]]) + ft),
        ("Title Only", "titleOnly", _sp_ph(2, "Title 1", ' type="title"') + ft),
        ("Blank", "blank", ft)]
    theme = hdr + ('<a:theme %s name="pptkit"><a:themeElements><a:clrScheme name="pptkit"><a:dk1><a:srgbClr val="1A1A1A"/></a:dk1><a:lt1><a:srgbClr val="FFFFFF"/></a:lt1>'
                   '<a:dk2><a:srgbClr val="1F2937"/></a:dk2><a:lt2><a:srgbClr val="F3F4F6"/></a:lt2><a:accent1><a:srgbClr val="%s"/></a:accent1><a:accent2><a:srgbClr val="E69F00"/></a:accent2>'
                   '<a:accent3><a:srgbClr val="009E73"/></a:accent3><a:accent4><a:srgbClr val="D55E00"/></a:accent4><a:accent5><a:srgbClr val="CC79A7"/></a:accent5><a:accent6><a:srgbClr val="56B4E9"/></a:accent6>'
                   '<a:hlink><a:srgbClr val="0563C1"/></a:hlink><a:folHlink><a:srgbClr val="954F72"/></a:folHlink></a:clrScheme>'
                   '<a:fontScheme name="pptkit"><a:majorFont><a:latin typeface="%s"/><a:ea typeface="%s"/><a:cs typeface=""/></a:majorFont><a:minorFont><a:latin typeface="%s"/><a:ea typeface="%s"/><a:cs typeface=""/></a:minorFont></a:fontScheme>'
                   '<a:fmtScheme name="pptkit"><a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst>'
                   '<a:lnStyleLst><a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln><a:ln w="25400"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln><a:ln w="38100"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst>'
                   '<a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst>'
                   '<a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst></a:fmtScheme>'
                   '</a:themeElements></a:theme>') % (NSD.split(" ")[0], accent, title_font, ea_font, body_font, ea_font)
    pres = hdr + ('<p:presentation %s saveSubsetFonts="1"><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
                  '<p:sldSz cx="%d" cy="%d"/><p:notesSz cx="6858000" cy="9144000"/><p:defaultTextStyle><a:lvl1pPr><a:defRPr sz="1800"/></a:lvl1pPr></p:defaultTextStyle></p:presentation>') % (NSD, W, H)
    parts = {"ppt/presentation.xml": pres, "ppt/slideMasters/slideMaster1.xml": master, "ppt/theme/theme1.xml": theme}
    RTp = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
    for i, (nm, typ, shp) in enumerate(lays, 1):
        parts["ppt/slideLayouts/slideLayout%d.xml" % i] = layout(nm, typ, shp)
        parts["ppt/slideLayouts/_rels/slideLayout%d.xml.rels" % i] = hdr + _rels_xml([{"Id": "rId1", "Type": RTp + "slideMaster", "Target": "../slideMasters/slideMaster1.xml"}]).decode()
    parts["ppt/slideMasters/_rels/slideMaster1.xml.rels"] = hdr + _rels_xml([{"Id": "rId%d" % i, "Type": RTp + "slideLayout", "Target": "../slideLayouts/slideLayout%d.xml" % i} for i in range(1, 7)] +
                                                                            [{"Id": "rId7", "Type": RTp + "theme", "Target": "../theme/theme1.xml"}]).decode()
    parts["ppt/_rels/presentation.xml.rels"] = hdr + _rels_xml([{"Id": "rId1", "Type": RTp + "slideMaster", "Target": "slideMasters/slideMaster1.xml"},
                                                                {"Id": "rId2", "Type": RTp + "theme", "Target": "theme/theme1.xml"}]).decode()
    parts["_rels/.rels"] = hdr + _rels_xml([{"Id": "rId1", "Type": RTp + "officeDocument", "Target": "ppt/presentation.xml"}]).decode()
    ct = hdr + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
    ct += '<Default Extension="png" ContentType="image/png"/><Default Extension="jpeg" ContentType="image/jpeg"/>'
    ct += '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
    ct += '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>'
    ct += '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>'
    ct += "".join('<Override PartName="/ppt/slideLayouts/slideLayout%d.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>' % i for i in range(1, 7))
    ct += "</Types>"
    parts["[Content_Types].xml"] = ct
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for n in ["[Content_Types].xml", "_rels/.rels"] + sorted(k for k in parts if k not in ("[Content_Types].xml", "_rels/.rels")):
            z.writestr(n, parts[n])
    return out


def cmd_blank_template(a):
    blank_template(a.out, a.title_font, a.body_font, a.ea_font, a.accent)
    print("minimal 16:9 template written:", a.out, "(layouts: Title Slide, Title and Content, Section Header, Two Content, Title Only, Blank)")


# ----------------------------------------------------------------- material corpus + verification
def _walk_json(o, path, out):
    if isinstance(o, dict):
        for k, v in o.items():
            _walk_json(v, "%s.%s" % (path, k) if path else str(k), out)
    elif isinstance(o, list):
        for i, v in enumerate(o):
            idv = v.get("id") or v.get("paragraph_id") or v.get("pid") or v.get("label") if isinstance(v, dict) else None
            _walk_json(v, "%s[%s]" % (path, idv if idv is not None else i), out)
    elif isinstance(o, str) and o.strip():
        out.append({"loc": path, "text": o})


def cmd_material(a):
    """Flatten every readable input (JSON of any shape, PDF, MD/TXT, PPTX) into a located text corpus."""
    corpus = []
    files = []
    for root in a.inputs:
        if os.path.isdir(root):
            for dp, dn, fn in os.walk(root):
                dn.sort()
                files += [os.path.join(dp, f) for f in sorted(fn)]
        else:
            files.append(root)
    inv = []
    for f in files:
        ext = os.path.splitext(f)[1].lower()
        rec = {"file": f, "bytes": os.path.getsize(f), "kind": ext.lstrip(".")}
        try:
            if ext == ".json":
                d = json.load(open(f, encoding="utf-8"))
                out = []
                _walk_json(d, "", out)
                for o in out:
                    corpus.append({"src": os.path.basename(f), "loc": o["loc"], "text": o["text"]})
                rec["strings"] = len(out)
                refs = sorted({o["text"] for o in out if re.search(r"\.(pdf|pptx|potx|png|jpe?g|svg|csv|xlsx|docx|md|tex|json)$", o["text"].strip(), re.I)})
                if refs:
                    rec["referenced_files"] = refs[:50]
            elif ext == ".pdf":
                txt = []
                if shutil.which("pdftotext"):
                    n = pdf_pages(f)
                    for i in range(1, n + 1):  # reading order (columns separated), better for verbatim quotes than -layout
                        r = subprocess.run(["pdftotext", "-f", str(i), "-l", str(i), f, "-"], capture_output=True, text=True, timeout=120)
                        txt.append(r.stdout)
                else:
                    try:
                        import fitz
                        txt = [p.get_text() for p in fitz.open(f)]
                    except Exception:
                        import pypdf
                        txt = [p.extract_text() or "" for p in pypdf.PdfReader(f).pages]
                for i, t in enumerate(txt, 1):
                    for j, para in enumerate([x for x in re.split(r"\n\s*\n", t) if x.strip()], 1):
                        para = re.sub(r"(\w)-\n(\w)", r"\1\2", para.strip())  # de-hyphenate line breaks
                        corpus.append({"src": os.path.basename(f), "loc": "p%d.%d" % (i, j), "text": re.sub(r"\s+", " ", para)})
                rec["pages"] = len(txt)
                rec["low_text_pages"] = [i for i, t in enumerate(txt, 1) if len(t.strip()) < 200]
            elif ext in (".md", ".txt", ".tex", ".csv", ".yaml", ".yml"):
                t = open(f, encoding="utf-8", errors="replace").read()
                for j, para in enumerate([x for x in re.split(r"\n\s*\n", t) if x.strip()], 1):
                    corpus.append({"src": os.path.basename(f), "loc": "para%d" % j, "text": para.strip()})
                rec["paragraphs"] = j if t.strip() else 0
            elif ext in (".pptx", ".potx"):
                pkg = Pkg(f)
                for i, sl in enumerate(pres_info(pkg)["slides"], 1):
                    sm = slide_summary(pkg, sl["part"], i)
                    for sh in sm["shapes"]:
                        if sh["text"]:
                            corpus.append({"src": os.path.basename(f), "loc": "slide%d/%s" % (i, sh["name"]), "text": sh["text"]})
                    if sm["notes"]:
                        corpus.append({"src": os.path.basename(f), "loc": "slide%d/notes" % i, "text": sm["notes"]})
                rec["slides"] = len(pres_info(pkg)["slides"])
        except Exception as e:
            rec["error"] = "%s: %s" % (type(e).__name__, e)
        inv.append(rec)
    out = {"files": inv, "n_segments": len(corpus), "chars": sum(len(c["text"]) for c in corpus), "corpus": corpus}
    json.dump(out, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    md = os.path.splitext(a.out)[0] + ".md"
    with open(md, "w", encoding="utf-8") as fh:
        for c in corpus:
            fh.write("[%s#%s] %s\n\n" % (c["src"], c["loc"], c["text"]))
    print("material: %d files, %d located segments, %d chars -> %s (+ %s for reading with locators)" % (len(inv), len(corpus), out["chars"], a.out, md))
    for r in inv:
        print("  %s %s" % (r["file"], {k: v for k, v in r.items() if k not in ("file",)}))


NUM_RX = re.compile(r"(?<![\w.])[-−+]?\d+(?:[.,]\d+)?(?:\s?%|‰)?")


def _nums(t):
    out = []
    for m in NUM_RX.finditer(t or ""):
        v = m.group(0).replace("−", "-").replace(" ", "")
        out.append(v)
    return out


def _norm_num(v):
    v = v.rstrip("%‰").replace(",", ".")
    try:
        return float(v)
    except ValueError:
        return None


def cmd_verify(a):
    """Check every number on every slide (title, body, table, caption, notes) against the source corpus; build content_map."""
    corpus = json.load(open(a.corpus, encoding="utf-8"))["corpus"]
    src_nums = {}
    for c in corpus:
        for v in _nums(c["text"]):
            f = _norm_num(v)
            if f is not None:
                src_nums.setdefault(round(f, 6), []).append("%s#%s" % (c["src"], c["loc"]))
    plan = json.load(open(a.plan, encoding="utf-8"))
    pkg = Pkg(a.pptx) if a.pptx else None
    deck = []
    if pkg:
        for i, sl in enumerate(pres_info(pkg)["slides"], 1):
            sm = slide_summary(pkg, sl["part"], i)
            deck.append({"n": i, "text": " ".join(sh["text"] for sh in sm["shapes"] if sh["text"]), "notes": sm["notes"],
                         "title": next((sh["text"] for sh in sm["shapes"] if sh["ph"] and sh["ph"]["type"] in ("title", "ctrTitle")), "")})
    allow = set(float(x) for x in (a.allow or "").split(",") if x.strip())
    rows = []
    for i, spec in enumerate(plan["slides"], 1):
        on_slide = deck[i - 1]["text"] if i <= len(deck) else json.dumps({k: spec.get(k) for k in ("title", "subtitle", "body", "body2", "table")}, ensure_ascii=False)
        notes = deck[i - 1]["notes"] if i <= len(deck) else spec.get("notes", "")
        unsupported, supported = [], []
        for where, txt in (("slide", on_slide), ("notes", re.sub(r"\d+(\.\d+)?\s*(s|sec|seconds?|min|minutes?|秒|分钟|分)\b", " ", notes or ""))):
            for v in _nums(txt):
                f = _norm_num(v)
                if f is None or f in allow:
                    continue
                if abs(f) < 10 and float(f).is_integer() and not v.endswith("%"):
                    continue  # list numbers, small counts, section numbers
                if 1900 <= f <= 2100 and float(f).is_integer():
                    continue  # years
                hit = src_nums.get(round(f, 6)) or src_nums.get(round(f / 100, 6)) if v.endswith("%") else src_nums.get(round(f, 6))
                (supported if hit else unsupported).append({"value": v, "where": where, "found_in": (hit or [])[:3]})
        srcs = spec.get("sources") or spec.get("source") or []
        if isinstance(srcs, str):
            srcs = [srcs]
        claims = spec.get("claims") or []
        quote_fail = []
        for cl in claims:
            q = (cl.get("quote") or "").strip()
            if q and not any(re.sub(r"\s+", " ", q)[:80] in re.sub(r"\s+", " ", c["text"]) for c in corpus):
                quote_fail.append(q[:80])
        rows.append({"slide": i, "title": spec.get("title") or (deck[i - 1]["title"] if i <= len(deck) else ""), "role": spec.get("role"),
                     "sources": srcs, "claims": claims, "numbers_supported": supported, "numbers_unsupported": unsupported,
                     "quotes_not_found": quote_fail, "has_notes": bool((notes or "").strip()),
                     "status": "ok" if not unsupported and not quote_fail and (srcs or spec.get("role") in ("title", "agenda", "section", "thanks", "qa", "closing") or spec.get("keep")) else "check"})
    for r, spec in zip(rows, plan["slides"]):
        r["seconds"] = spec.get("seconds")
    secs = [r["seconds"] for r in rows if isinstance(r.get("seconds"), (int, float))]
    res = {"plan": a.plan, "pptx": a.pptx, "corpus": a.corpus, "slides": rows,
           "time_plan": {"total_seconds": sum(secs), "minutes": round(sum(secs) / 60, 2), "slides_with_timing": len(secs),
                         "target_minutes": plan.get("minutes"),
                         "matches_target": (abs(sum(secs) - 60 * plan["minutes"]) <= max(15, 0.03 * 60 * plan["minutes"])) if plan.get("minutes") and secs else None,
                         "note": "per-slide seconds should add up to the required talk length (within 3 %)"},
           "summary": {"slides": len(rows), "ok": sum(r["status"] == "ok" for r in rows), "check": sum(r["status"] == "check" for r in rows),
                       "unsupported_numbers": sum(len(r["numbers_unsupported"]) for r in rows), "slides_without_sources": [r["slide"] for r in rows if not r["sources"]]}}
    json.dump(res, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    md = ["# Content map (slide -> claims -> source locators)", "", "| slide | title | sources | numbers verified | unsupported numbers | status |", "|---|---|---|---|---|---|"]
    for r in rows:
        md.append("| %d | %s | %s | %s | %s | %s |" % (r["slide"], (r["title"] or "").replace("|", "/")[:60], "; ".join(map(str, r["sources"]))[:120].replace("|", "/"),
                                                    ", ".join(x["value"] for x in r["numbers_supported"])[:80] or "-", ", ".join(x["value"] for x in r["numbers_unsupported"]) or "-", r["status"]))
    open(os.path.splitext(a.out)[0] + ".md", "w", encoding="utf-8").write("\n".join(md) + "\n")
    print("verify:", res["summary"], "| time plan: %s s for target %s min (matches=%s)" % (res["time_plan"]["total_seconds"], res["time_plan"]["target_minutes"], res["time_plan"]["matches_target"]))
    for r in rows:
        if r["status"] != "ok":
            print("  slide %d %s: unsupported=%s quotes_not_found=%s sources=%s" % (r["slide"], (r["title"] or "")[:40], [x["value"] for x in r["numbers_unsupported"]], r["quotes_not_found"], r["sources"]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd")
    p = sp.add_parser("inspect"); p.add_argument("pptx"); p.add_argument("--out")
    p = sp.add_parser("extract"); p.add_argument("pptx"); p.add_argument("--out"); p.add_argument("--media")
    p = sp.add_parser("build"); p.add_argument("--template", required=True); p.add_argument("--plan", required=True); p.add_argument("--out", required=True)
    p.add_argument("--base", help="starting deck whose slides can be kept/edited with {\"keep\": n}"); p.add_argument("--report")
    p = sp.add_parser("render"); p.add_argument("pptx"); p.add_argument("--outdir", required=True); p.add_argument("--png", action="store_true")
    p.add_argument("--dpi", type=int, default=80); p.add_argument("--timeout", type=int, default=240); p.add_argument("--contact", action="store_true")
    p.add_argument("--no-fallback", dest="fallback", action="store_false")
    p = sp.add_parser("check"); p.add_argument("pptx"); p.add_argument("--plan"); p.add_argument("--pdf"); p.add_argument("--template"); p.add_argument("--out")
    p.add_argument("--slides", help="target count or range, e.g. 12 or 10-12"); p.add_argument("--min-font", default="12"); p.add_argument("--require-notes", action="store_true")
    p = sp.add_parser("pdftext"); p.add_argument("pdf"); p.add_argument("--out", required=True)
    p = sp.add_parser("pdffigs"); p.add_argument("pdf"); p.add_argument("--outdir", required=True); p.add_argument("--pages"); p.add_argument("--dpi", type=int, default=200)
    p.add_argument("--min-px", type=int, default=120)
    p = sp.add_parser("figcrop-all"); p.add_argument("pdf"); p.add_argument("--outdir", required=True); p.add_argument("--dpi", type=int, default=200)
    p = sp.add_parser("locate"); p.add_argument("--corpus", required=True); p.add_argument("--query", action="append"); p.add_argument("--file"); p.add_argument("--max", type=int, default=2); p.add_argument("--out")
    p = sp.add_parser("figcrop"); p.add_argument("pdf"); p.add_argument("--page", type=int, required=True); p.add_argument("--label", required=True)
    p.add_argument("--out", required=True); p.add_argument("--dpi", type=int, default=200); p.add_argument("--box", help="manual x0,y0,x1,y1 fractions")
    p = sp.add_parser("material"); p.add_argument("inputs", nargs="+"); p.add_argument("--out", required=True)
    p = sp.add_parser("verify"); p.add_argument("--plan", required=True); p.add_argument("--corpus", required=True); p.add_argument("--pptx"); p.add_argument("--out", required=True)
    p.add_argument("--allow", help="numbers stated by the task itself (slide count, minutes, date parts)")
    p = sp.add_parser("result"); p.add_argument("--case", default="/input/case.json"); p.add_argument("--base"); p.add_argument("--set", action="append")
    p.add_argument("--set-json", action="append"); p.add_argument("--out", default="/app/output/result.json")
    p = sp.add_parser("retemplate"); p.add_argument("start"); p.add_argument("--template", required=True); p.add_argument("--out", required=True)
    p.add_argument("--media", default="/app/work/media"); p.add_argument("--min-font", type=float, default=16)
    p = sp.add_parser("blank-template"); p.add_argument("--out", required=True); p.add_argument("--title-font", default="Arial"); p.add_argument("--body-font", default="Arial")
    p.add_argument("--ea-font", default="Noto Sans CJK SC"); p.add_argument("--accent", default="1F4E79")
    p = sp.add_parser("diff"); p.add_argument("before"); p.add_argument("after"); p.add_argument("--build-report"); p.add_argument("--out")
    p = sp.add_parser("crop"); p.add_argument("image"); p.add_argument("--box", required=True, help="x0,y0,x1,y1 as fractions (0-1) or pixels"); p.add_argument("--out", required=True)
    a = ap.parse_args()
    if not a.cmd:
        ap.print_help()
        return
    try:
        globals()["cmd_" + a.cmd.replace("-", "_")](a)
    except Exception as e:
        import traceback
        print("ERROR %s: %s" % (type(e).__name__, e))
        traceback.print_exc(limit=4)


if __name__ == "__main__":
    main()

"""Index the text layer of an actual research PDF and optionally render source pages."""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

import pymupdf

from staging import staging_dir


LABEL = re.compile(
    r"^\s*(?:fig(?:ure)?\.?|table|scheme|图|表)\s*(?:S\s*)?\d+[a-z]?(?![a-z0-9])",
    re.IGNORECASE,
)


def index_paper(pdf, output, render_pages):
    if output.exists():
        raise FileExistsError(f"choose a new index directory: {output}")
    with staging_dir(output.parent) as folder:
        stage = folder / "ready"
        stage.mkdir()
        raw = pdf.read_bytes()
        with pymupdf.open(stream=raw, filetype="pdf") as document:
            if not document.is_pdf:
                raise ValueError("the source is not a PDF")
            if document.needs_pass:
                raise ValueError("PDF requires a password; use an authorized unlocked copy")
            if any(number < 1 or number > len(document) for number in render_pages):
                raise ValueError(f"requested preview page outside 1–{len(document)}")

            pages = []
            for number, page in enumerate(document, 1):
                text = page.get_text(sort=True)
                text_file = f"page-{number:03d}.txt"
                (stage / text_file).write_text(text, encoding="utf-8")
                record = {
                    "pdf_page": number,
                    "pdf_label": page.get_label() or None,
                    "width_pt": page.rect.width,
                    "height_pt": page.rect.height,
                    "text_file": text_file,
                    "text_layer": "present" if text.strip() else "empty",
                    "candidate_labels": [line.strip() for line in text.splitlines() if LABEL.match(line)],
                }
                if number in render_pages:
                    preview = f"page-{number:03d}.png"
                    page.get_pixmap(dpi=150, alpha=False).save(stage / preview)
                    record["preview"] = preview
                pages.append(record)

        index = {"source": str(pdf.resolve()), "sha256": hashlib.sha256(raw).hexdigest(), "pages": pages}
        (stage / "paper.json").write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        stage.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--render-page", type=int, action="append", default=[], help="one-based PDF page number; repeat as needed")
    args = parser.parse_args()
    index_paper(args.pdf, args.out, set(args.render_page))
    print(args.out / "paper.json")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as exc:
        sys.exit(f"{type(exc).__name__}: {exc}")

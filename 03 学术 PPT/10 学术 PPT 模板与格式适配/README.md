# Source-bound Template Adapter

A reusable Skill for applying a real academic PPTX template/master to a paper or an actual starting deck while retaining editable scientific content, page-level evidence and reproducible rendering checks.

## Runtime

Python 3.10+; the PPTX reader/writer and adaptation layer use only the standard library. Poppler (`pdftotext`, `pdfinfo`, `pdftoppm`, `pdftohtml`, `pdffonts`) supports source extraction and render audits. LibreOffice/`soffice` produces the real PDF. `fc-list` adds font discovery. Optional Pillow enables decoded-pixel comparison during independent rerender; without it the audit explicitly limits itself to visible text and geometry. Missing tools and available versions are reported in `probe.json`; the package never installs software or calls external APIs during a case.

## Invocation

```bash
S=/skills/weekly-skill
python3 "$S/run.py" prepare --case /input/case.json --out /app/output --work /app/work
# Read actual source pages and maps, then curate /app/work/pages.json.
python3 "$S/run.py" build --case /input/case.json --out /app/output --work /app/work --pages /app/work/pages.json
# Open every final PNG and native notes/placeholders first.
python3 "$S/run.py" review --case /input/case.json --out /app/output --work /app/work \
  --review-note "Opened every final page and native notes; no unresolved issue"
```

`python3 run.py --case case.json --out output` runs the conservative automatic fallback and leaves an honest incomplete result pending curation/review. Each invocation handles exactly one case.

A third party can rerun the recomputed audit without rebuilding the deck:

```bash
python3 audit.py --case /input/case.json --out /app/output --template /input/template.pptx
```

The standalone command exits nonzero on a critical failure and writes `independent_audit.json`. It requires the original case materials and rendering tools; it does not turn a failed visual review into a pass.

## Adaptation method

The target template is the OPC package base. Its master, layout and theme parts are never rewritten. For each starting slide, the importer copies the editable slide tree and related media/charts/objects into newly allocated parts, preserving relationship IDs and payload hashes. The slide-layout relationship is rebound to a selected target layout. Source placeholders are mapped by type/index; mapped title/body geometry and direct theme overrides are removed so inheritance is real. Pictures and unmapped object groups use uniform contain scaling. Notes are native notesSlide parts linked to the target notes master.

`layout_map.json` records master/layout indices, layout parts, placeholder idx/type/expected role, inherited geometry, font-size estimates and each applied slide mapping. Where a template lacks a footer, page-number or adequate content slot, the fallback is explicit, editable and reported rather than silently presented as inheritance.

Text fitting disables AutoFit, uses deterministic Unicode/font-size estimates, and permits at most four 1-pt reductions above role-specific floors. Remaining overflow fails verification; it is not clipped or hidden. The geometry audit resolves inherited placeholder positions and checks title/footer/page-number consistency with a 2 px tolerance at 110 dpi. Footer/page-number placeholders repeat their inherited geometry explicitly because LibreOffice may otherwise suppress them during export; small 9-pt source text is checked as visible PDF text, not merely extracted from a hidden text layer. A body reflow required by extra visuals must have an explicit fallback record and remains subject to visual review.

## Evidence and status

`pages.json` is the sole final content model. Each page binds verbatim source quotes to a physical page/slide/row/field; numeric tokens in visible text and notes must occur in matched same-page evidence. For starting decks, preparation also retrieves exact original-material sentences using recorded lexical, numeric and figure-label features. These are context-review candidates, not automatic proof of semantic equivalence; unlinked pages remain `starting_deck_only`. Figure suggestions likewise require source-page inspection before any crop is assigned. `keep` mode checks that source scientific text is unchanged; `edit` mode applies final title/body or exact placeholder `slots`. Native speaker notes are mandatory.

`result.json` mirrors all organizer `output_contract` keys at root, includes `case_id`, separates `parse.status` from `case_status`, and lists evidence, verification, input provenance, changes, uncertainty and missing information. A build remains incomplete until the Agent opens every final rendered page and runs `review` against the same deck/export SHA-256.

Review then runs an independent audit: it re-extracts the actual sources, rechecks evidence and OOXML relationships/hashes without relying on `build_report.json`, rerenders the current PPTX in a separate work directory, and compares PDF visible text plus decoded PNG pixels when Pillow is available. PDF bytes may differ because of metadata; the audit compares page content rather than requiring identical PDF hashes. Any critical failure keeps the case incomplete.

## Main outputs

`deck.pptx`, `deck.pdf`, `page-XX.png`, `pages.json`, `outline.json`, `evidence.json`, `template.json`, `layout_map.json`, `template_integrity.json`, `geometry_report.json`, `content_diff.json`, `preservation.json`, `page_report.json`, `page_gold.json`, `citation_audit.json`, `export_report.json`, `visual_review.json`, `independent_audit.json`, `verification.json`, `probe.json`, `run_log.json` and `result.json`.

## Limits

Text-fit estimates are not a renderer. LibreOffice can differ from desktop PowerPoint. Sparse/scanned PDFs require direct visual inspection or OCR and explicit uncertainty. Media/chart payloads are hash-preserved, but animations, SmartArt behavior, equations with missing fonts and third-party embedded objects may still require native Office inspection. The skill does not create research data or replace scientific judgment.

## Synthetic example

`examples/make_demo.py` creates a small target template, starting deck and source file in a temporary directory, then runs preparation and building. All generated material is labeled as a synthetic interface example; no binary example or prepared formal answer is included in this package.

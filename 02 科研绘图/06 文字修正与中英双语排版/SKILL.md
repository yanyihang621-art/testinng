---
name: scientific-figure-text-bilingual
description: Reusable scientific figure text correction and Chinese-English bilingual typesetting skill for Harbor (G04). Guides an AI agent to discover runtime image-editing models, audit typography/symbols/formulas/glossaries, plan zero-omission semantic line breaks and bilingual hierarchy, run anti-drift full-image or high-res context-crop image editing, verify every label at 3x zoom with pixel-diff checks, and emit compliant Harbor artifacts (figure.png, labels_check.json, result.json).
---

# Scientific Figure Text Correction & Chinese-English Bilingual Typesetting (`G04`)

Use this Skill when you need to edit, correct, translate (with a confirmed glossary), apply bilingual Chinese-English typesetting, wrap long titles, or cleanly delete labels/thresholds on an existing scientific figure while keeping all non-target graphics, colors, arrows, and scientific relationships intact.

---

## Non-Negotiable Rules (Read Before Doing Anything)

1. **Honor Every Input Contract File First**: Always read `/input/case.json`, `/input/task.md`, `/input/capability_scope.json`, `/input/font_rules.json`, `/input/terms.json` (if present), and `environment/resources.yaml` before planning edits. Case-specific instructions in `/input/task.md` or `/input/font_rules.json` override defaults.
2. **Strict Single-Language Lock**: Output **ONLY** the exact language version requested (`en`, `zh`, `bilingual_zh_en`, or `bilingual_en_zh`).
   - **Never let Chinese task prompts leak into English figures**: if the target language is `en`, keep ALL text strictly in English and write the image-editing prompt in English!
   - **Never generate unrequested extra language files** in `/app/output/`.
3. **Zero Self-Translation & Zero Qualifier Omission**:
   - Use ONLY the given accurate replacement text or confirmed `/input/terms.json` mappings. Never invent translations for scientific terms, and keep every explicitly preserved acronym/variable/symbol verbatim.
   - Never shorten a long label or title by deleting scientific qualifiers, experimental conditions, species, or units. Solve space constraints via **semantic line wrapping** and **controlled font scaling**.
4. **Actually Invoke the Runtime Image-Editing Model**: Never output suggestions only and never copy `/input/original.png` unmodified as `/app/output/figure.png`. Always attach `/input/original.png` (or a high-res context crop of it) as reference image in image-to-image editing mode.
5. **Mandatory Zoomed Visual Verification**: Never declare a label `"pass"` without actually inspecting the edited output at 2×–4× zoom (`BEFORE | AFTER | DIFF` strips). Image-editing models commonly misspell single characters (`MAPs` vs `MMPs`), drop degree/Greek/subscript symbols (`°C`, `μm`, `CO₂`), or garble CJK strokes.
6. **Clean `/app/output/` Hygiene & Strict Truthfulness**: Keep all intermediate drafts, crops, grids, tiles, and audit files inside `/app/work/`. Place ONLY the `output_contract` artifacts plus `result.json` in `/app/output/`. Report any residual issue honestly in `labels_check.json` and `result.json`.

---

## Resource Map (`/skills/weekly-skill`)

- **Scripts**:
  - `scripts/inspect_runtime.py` — Phase 0: discovers inputs, `environment/resources.yaml`, image geometry/aspect ratio, installed packages/fonts, and API env var presence (names only, never values).
  - `scripts/build_label_ledger.py` — Phase 1: merges `terms.json` + located edits into `work/label_ledger.json`, detects Greek/subscript/unit confusables, generates spelling breakdowns, and selects edit strategy.
  - `scripts/layout_planner.py` — Phase 2: computes CJK/Latin em-width expansion ratios, plans balanced semantic line breaks protecting atomic units/formulas, and verifies **100% zero qualifier omission**.
  - `scripts/prompt_builder.py` — Phase 3: compiles 5-block anti-drift, language-locked image-editing prompts (`full`, `crop`, and `repair` modes).
  - `scripts/roi_tools.py` — Phase 4 helper: coordinate grid overlay (`grid`), padded high-res context crop (`crop`), dense inspection tiling (`tiles`), and border-aligned feather compositing (`composite`).
  - `scripts/image_diff_audit.py` — Phase 5: computes target vs non-target pixel diff metrics, aspect-ratio drift, diff heatmap, 3× zoomed `BEFORE | AFTER | DIFF` verification strips, and optional local OCR.
  - `scripts/build_labels_check.py` — Phase 6 helper: assembles arithmetically consistent, schema-complete `/app/output/labels_check.json`.
  - `scripts/validate_outputs.py` — Phase 6 gate: builds `/app/output/result.json` (`--write-result`) and validates all Harbor contract & anti-leakage checks (`--strict`).
- **References** (read as needed for edge cases):
  - `references/typography_and_bilingual_rules.md` — bilingual layout patterns, font pairing, line-break prohibitions, deletion hygiene.
  - `references/prompt_engineering_playbook.md` — anti-drift, anti-language-leakage, formula spelling, and repair prompt patterns.
  - `references/image_gen_dispatch.md` — discovering and invoking runtime image-gen/vision tools, crop-vs-full decision matrix, and budget pacing (64 requests / 900 s).
  - `references/output_contract_and_qc.md` — six hard QC pass/fail gates and Harbor schema contract.
- **Templates**: `templates/scientific_symbols_checklist.json`, `templates/label_ledger_schema.json`, `templates/labels_check_template.json`, `templates/result_contract_template.json`.

---

## End-to-End Execution Workflow (Phases 0–6)

### Phase 0 — Runtime, Input & Geometry Discovery
Run once immediately:
```bash
python3 /skills/weekly-skill/scripts/inspect_runtime.py \
  --input-dir /input \
  --output-dir /app/output \
  --work-dir /app/work
```
Inspect `/app/work/runtime_report.json` along with `/input/task.md`, `/input/capability_scope.json`, `/input/font_rules.json`, `/input/terms.json` (if present), and `environment/resources.yaml`. Confirm:
- Exact `case_id` and `output_contract` filenames;
- Exact `original.png` dimensions (`W×H`), aspect ratio, and whether `wide_banner_alert` is triggered (`W/H ≥ 1.8`);
- Exact image-editing tool / CLI / API model and vision inspection tool available in this Harbor container (see `references/image_gen_dispatch.md`).

### Phase 1 — Inspect `original.png`, Locate All Occurrences & Build Label Ledger
1. Inspect `/input/original.png` visually (and generate `/app/work/grid_overlay.png` via `roi_tools.py grid` if locating exact boxes):
   ```bash
   python3 /skills/weekly-skill/scripts/roi_tools.py grid \
     --image /input/original.png \
     --out /app/work/grid_overlay.png
   ```
2. Scan the **entire** figure systematically (top-to-bottom, left-to-right, quadrant-by-quadrant) to find **every** occurrence of target labels (avoid missing a second duplicate typo!), every label to delete, and **4–8 key non-target anchor labels** (especially labels near edit zones and labels containing tricky symbols) to monitor against drift.
3. Save your located edits + anchor labels to `/app/work/edits.json` with `label_id`, `operation` (`replace`, `formula_fix`, `translate`, `bilingual`, `wrap_long`, `delete`, `preserve`), `region_hint`, `bbox_norm` (`[x1, y1, x2, y2]`), `source_text`, and `expected_text` (`""` for `delete`).
4. Build the normalized ledger (auto-merging `/input/terms.json` if present and flagging all Greek/subscript/unit confusables):
   ```bash
   python3 /skills/weekly-skill/scripts/build_label_ledger.py \
     --input-dir /input \
     --work-dir /app/work \
     --edits-json /app/work/edits.json \
     --target-language <en|zh|bilingual_zh_en|bilingual_en_zh>
   ```

### Phase 2 — Typography Budgeting & Zero-Omission Layout Planning
```bash
python3 /skills/weekly-skill/scripts/layout_planner.py \
  --ledger /app/work/label_ledger.json \
  --out /app/work/layout_plan.json \
  --in-place
```
Verify `"zero_omission_all_passed": true`. Review `high_expansion_labels` (long titles, expanded translations, bilingual stacks) and adjust `planned_lines` manually only if a domain-specific phrase boundary can be made even cleaner (never breaking inside units like `25 °C`, formulas like `CO₂` / `10⁻³`, or 2-character Chinese words; never leaving a 1-character CJK orphan line). See `references/typography_and_bilingual_rules.md`.

### Phase 3 — Choose Strategy & Compile Anti-Drift Prompt
Select execution strategy from `label_ledger.json["edit_strategy"]` (details in `references/image_gen_dispatch.md`):

- **Strategy A — Localized High-Res Context-Crop + Seamless Composite** (ideal for 1–5 localized fixes, tiny formula edits, threshold deletions, or wide horizontal banners `W/H ≥ 1.8` where full-image generation loses glyph pixels or drifts non-target regions):
  1. For each target region (or tight cluster), extract a padded near-square/4:3 context crop:
     ```bash
     python3 /skills/weekly-skill/scripts/roi_tools.py crop \
       --image /input/original.png \
       --bbox x1,y1,x2,y2 \
       --square-ish \
       --out /app/work/crop_L01.png
     ```
  2. Compile crop-specific prompt:
     ```bash
     python3 /skills/weekly-skill/scripts/prompt_builder.py \
       --ledger /app/work/label_ledger.json \
       --layout-plan /app/work/layout_plan.json \
       --mode crop \
       --label-ids L01 \
       --out-txt /app/work/prompt_crop_L01.txt
     ```
  3. Call the runtime image-editing model with `crop_L01.png` + `prompt_crop_L01.txt` → save to `/app/work/crop_L01_edited.png`.
  4. Visually verify `crop_L01_edited.png` first; then feather-composite onto `/input/original.png` (chaining cleanly for multiple localized edits):
     ```bash
     python3 /skills/weekly-skill/scripts/roi_tools.py composite \
       --base /input/original.png \
       --edited /app/work/crop_L01_edited.png \
       --crop-meta /app/work/crop_L01.meta.json \
       --align \
       --feather-px 12 \
       --out /app/work/candidate_r1.png
     ```
  5. **Seam Safety Check**: If `seam_warning` is true or ANY boundary seam/shade shift is visible in the zoomed strip, widen the crop to clean solid-background borders OR switch to Strategy B (full-image edit).

- **Strategy B — Full-Image Edit + Tiled Audit + Surgical Crop Repair** (ideal for glossary-driven full Chinese conversion like `terms.json`, dense bilingual typesetting, or full-width layout-shifting long titles):
  1. Compile full-figure prompt (all terms, spelling breakdowns, and verbatim keep-locks embedded verbatim):
     ```bash
     python3 /skills/weekly-skill/scripts/prompt_builder.py \
       --ledger /app/work/label_ledger.json \
       --layout-plan /app/work/layout_plan.json \
       --mode full
     ```
  2. Call the runtime image-editing model with `/input/original.png` + `/app/work/prompt_full.txt`, explicitly passing the closest matching aspect ratio / highest supported resolution → save to `/app/work/candidate_r1.png`.
  3. For dense figures, also slice into readable overlapping tiles:
     ```bash
     python3 /skills/weekly-skill/scripts/roi_tools.py tiles \
       --image /app/work/candidate_r1.png \
       --out-dir /app/work/tiles_r1 --cols 2 --rows 2
     ```

### Phase 4 & 5 — Quantitative Diff Audit, 3× Zoomed Visual QC & Bounded Repair Loop
Run the automated audit on every candidate round:
```bash
python3 /skills/weekly-skill/scripts/image_diff_audit.py \
  --original /input/original.png \
  --candidate /app/work/candidate_r1.png \
  --ledger /app/work/label_ledger.json \
  --out-dir /app/work/audit_r1 \
  --run-ocr
```
Inspect EVERY `/app/work/audit_r1/strip_<label_id>.png`, `/app/work/audit_r1/diff_heatmap.png`, and the full candidate image against all 6 QC gates (`references/output_contract_and_qc.md`):
- **Text/Symbol/Formula accuracy**: exact character-by-character match (`MMPs`, `CO₂`, `μm`, `°C`, `×10⁻³`, crisp CJK strokes, zero dropped qualifiers).
- **Language compliance**: exact target language, zero prompt-language leakage, all `terms.json` items exact, all verbatim keep-tokens untouched.
- **Clean deletions**: deleted thresholds 100% gone with seamless background/line restoration and intact neighboring labels.
- **Typography & readability**: balanced line breaks, no overlap/occlusion/clipping, clear visual & bilingual hierarchy.
- **Structural fidelity**: aspect ratio delta ≤ 0.02, arrows/boxes/colors/icons/non-target anchors preserved.

**If ANY gate fails (up to 3–4 rounds max within budget)**:
- If only 1–4 discrete labels/boxes failed on an otherwise great full-figure candidate → **do NOT regenerate the whole figure from scratch**. Extract zoomed crops of ONLY the failing boxes from `candidate_r1.png`, edit those zoomed crops via the image-editing model (4× higher pixel density per glyph!), verify them, and feather-composite onto `candidate_r1.png`.
- If global layout, title clearance, or multiple regions failed → write `/app/work/defects_r1.json`, run `prompt_builder.py --mode repair --defects-json /app/work/defects_r1.json`, and run Round 2.

### Phase 6 — Deliver Verified Outputs & Run Strict Gate 6 Validator
1. Copy the winning verified image to `/app/output/figure.png` (or the exact filename in `case.json["output_contract"]`). Confirm NO draft/extra-language images exist in `/app/output/`.
2. Write `/app/work/verified_labels.json` containing the **honestly observed text** for EVERY target edit, EVERY deletion (`observed_text: ""` when verified gone), and EVERY preserved anchor, plus iteration logs and any residual limitations.
3. Assemble `/app/output/labels_check.json`:
   ```bash
   python3 /skills/weekly-skill/scripts/build_labels_check.py \
     --ledger /app/work/label_ledger.json \
     --audit /app/work/audit_final/audit_report.json \
     --verifications /app/work/verified_labels.json \
     --out /app/output/labels_check.json
   ```
4. Generate `/app/output/result.json` and run strict contract validation:
   ```bash
   python3 /skills/weekly-skill/scripts/validate_outputs.py \
     --case-json /input/case.json \
     --original /input/original.png \
     --output-dir /app/output \
     --write-result \
     --generator-used "<actual_runtime_image_model_name>" \
     --verification-methods "zoom_crop_visual_inspection,pixel_diff_audit" \
     --strict
   ```
5. Do NOT finish until `validate_outputs.py` prints `"valid": true` and exits with code `0` (or, if an unrecoverable runtime failure occurred after retries, all partial results and exact limitations are honestly recorded).

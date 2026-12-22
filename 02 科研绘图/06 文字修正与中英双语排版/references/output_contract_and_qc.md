# Harbor Output Contract & Quality Control Gates

Every hidden G04 test case is evaluated against its `/input/case.json` (`output_contract`) and four core scoring dimensions. Never finalize until ALL six QC gates below pass and `scripts/validate_outputs.py` returns exit code `0`.

---

## 1. Required Output Files (`/app/output`)

Always read `output_root` and `output_contract` dynamically from `/input/case.json`. Standard G04 cases (`organizer-local-v1`) require:

1. **`/app/output/figure.png`** (or exact relative path in `output_contract["figure"]["value"]`):
   - The final verified updated figure in PNG format, matching the exact single required language version.
   - Must NOT be an unmodified copy of `/input/original.png` (unless a case explicitly requires zero visual edits).
   - Must NOT leave extra unrequested language versions (`figure_en.png`, `figure_zh.png`, `candidate_*.png`, `debug_*.png`) in `/app/output/`. Keep all intermediate drafts, crops, and audit heatmaps strictly inside `/app/work/`.
2. **`/app/output/labels_check.json`** (or exact relative path in `output_contract["labels_check"]["value"]`):
   - Valid UTF-8 JSON matching `/input/task.md` schema if specified, otherwise following `templates/labels_check_template.json`.
   - Must include:
     - `case_id`, `source_image`, `output_image`, `target_language`
     - `language_compliance`, `font_rules_compliance`, `capability_scope_compliance`, `image_integrity`
     - `summary` counts (`target_edits_total/passed`, `deletions_total/passed`, `preserved_anchors_total/passed`, `all_passed`)
     - `labels`: every target edit, every deletion (with `expected_text: ""` and `observed_text: ""`), AND at least 4–8 preserved non-target anchor labels!
     - `iterations` & `limitations` (recorded truthfully).
3. **`/app/output/result.json`**:
   - Must include `"case_id"` matching `/input/case.json` verbatim.
   - Must include EVERY key defined in `case.json["output_contract"]` mapped to its verified output relative path (e.g., `"figure": "figure.png"`, `"labels_check": "labels_check.json"`).
   - Must include truthful `status`, `summary`, `artifacts` (file size & image dimensions), `provenance` (actual generator & verification methods used), and `limitations`.

---

## 2. Six Mandatory QC Pass/Fail Gates

Before promoting a candidate from `/app/work/` to `/app/output/figure.png`, verify ALL 6 gates:

### Gate 1 — Exact Text, Number, Symbol & Formula Accuracy
- Every target label matches `expected_text` **100% character-for-character** when inspected at 2×–4× zoom:
  - Spelling & case sensitivity (`MMPs` ≠ `MAPs` ≠ `MMPS`; `pH` ≠ `PH`; `mL` ≠ `ml`; `mM` ≠ `MM`).
  - Greek letters (`α`, `β`, `γ`, `Δ`, `κ`, `λ`, `μ`, `σ`, `Ω`).
  - Subscripts / superscripts (`CO₂`, `H₂O`, `Fe²⁺`, `R²`, `10⁻³`, `m²·s⁻¹`).
  - Units & operators (`°C`, `μm`, `±`, `×`, `−`, `≥`, `≤`, `→`, `⇌`).
  - Chinese glyphs: every single stroke is clean, standard Simplified Chinese, zero garbled/merged/pseudo-CJK radicals.
- Zero qualifiers or scientific modifiers dropped from long labels.

### Gate 2 — Strict Language Version Compliance
- Output language strictly equals `required_language` (`en`, `zh`, `bilingual_zh_en`, or `bilingual_en_zh`).
- Zero prompt-language leakage (e.g., zero stray Chinese text on an English-required figure).
- Every glossary entry in `/input/terms.json` uses the exact confirmed string; every verbatim keep-token stayed untouched.
- Zero unrequested extra language files created in `/app/output/`.

### Gate 3 — Clean Deletion Verification (when applicable)
- Every label/threshold marked `operation: "delete"` is 100% invisible at 3× zoom.
- No orphaned parentheses/colons/commas, no ghost pixels, no broken arrows or borders behind the deleted area.
- Neighboring non-target text/numbers remain completely intact.

### Gate 4 — Typography & Readability Hygiene
- Wrapped long labels and bilingual pairs break at clean semantic boundaries (never inside units, formulas, or 2-character Chinese words; no 1-character CJK orphan lines).
- Zero text overlapping other text, box borders, arrows, data curves, or critical diagram icons.
- Zero clipped/truncated characters at box or canvas edges.
- Clear visual hierarchy (title > header > node > annotation; bilingual primary > secondary with proper grouping spacing) and crisp high contrast.
- Font styles match `/input/font_rules.json`.

### Gate 5 — Non-Target Structural & Relational Preservation
- Output image aspect ratio matches `original.png` (`|aspect_out - aspect_orig| / aspect_orig ≤ 0.02`), with no cropping, stretching, or unwanted padding bars.
- All non-target boxes, arrows, directionality, colors, shapes, biological/chemical/algorithmic structures, and untouched anchor labels match `original.png`.
- For localized edits (`< 15%` edited area), `image_diff_audit.py` confirms minimal unintended change outside target ROIs and zero visible composite seams.

### Gate 6 — Automated Contract & Hygiene Validation
- Run:
  ```bash
  python3 /skills/weekly-skill/scripts/validate_outputs.py \
    --case-json /input/case.json \
    --original /input/original.png \
    --output-dir /app/output \
    --ledger /app/work/label_ledger.json \
    --strict
  ```
- Exit code MUST be `0`, with zero `errors`!

---

## 3. Strict Truthfulness Policy

- Never mark a label `"exact_match": true` or `"status": "pass"` without actually inspecting it visually (or confirming via high-confidence OCR + visual check).
- If after the retry budget a residual defect remains (e.g., slight imperfection on one tiny glyph), record `"status": "partial"` or `"fail"`, write the actual observed string in `observed_text`, and explain concisely in `limitations`. Honest reporting is strictly required by the Harbor protocol.

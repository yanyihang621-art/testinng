# Image-Editing Prompt Engineering Playbook (Anti-Drift & Precision Typography)

Image-generation / image-editing models frequently fail on scientific figures in five predictable ways:
1. **Prompt-language leakage** (translating an English figure into Chinese because the prompt was written in Chinese).
2. **Tiny-glyph corruption** (garbled CJK strokes, `μ` → `u`, `MMPs` → `MAPs`/`MMPS`, `CO₂` → `CO2`).
3. **Non-target drift** (quietly altering untouched labels, arrows, icons, or colors elsewhere in the diagram).
4. **Aspect-ratio distortion** (squashing or padding wide horizontal flowcharts into 1:1 or 4:3 frames).
5. **Incomplete deletion / overflow** (leaving faint threshold ghosts or pushing wrapped long titles over borders/arrows).

Follow these battle-tested prompt construction rules (automated via `scripts/prompt_builder.py`).

---

## 1. Language-Matched Prompting Rule (Prevent Language Leakage)

- **When `required_language == "en"`**:
  - Write the ENTIRE image-editing prompt in **English**, even if `/input/task.md` is in Chinese!
  - Explicitly state: `KEEP ALL TEXT IN ENGLISH ONLY. Do NOT translate any label into Chinese or any other language.`
- **When `required_language == "zh"`**:
  - Write clear instructions specifying Simplified Chinese for translated labels AND explicitly enumerate every token that must remain verbatim in English/math symbols (`KEEP VERBATIM IN ENGLISH/SYMBOLS: ...`).
- **When `required_language` is `bilingual_zh_en` or `bilingual_en_zh`**:
  - State the exact line order (`Chinese on top, English below` or vice versa), exact typography hierarchy, and provide the EXACT pre-formatted string for every single label.

---

## 2. Five-Block Surgical Prompt Architecture

Every prompt sent to the image-editing model MUST follow this five-block structure:

1. **BLOCK 1 — Task Role & Global Geometry Lock**:
   - Explicitly anchor to the attached reference image (`original.png` or the zoomed context crop).
   - Lock exact aspect ratio (`W×H`), canvas framing, background color/texture, graphical layout, boxes, arrows, icons, curves, color palette, and line weights.
   - Explicitly forbid cropping, stretching, rotating, adding margins, watermarks, extra legends, or unrequested language panels.
2. **BLOCK 2 — Language & Typography Specification**:
   - State exact target language policy.
   - Inject font family, weight, color, and hierarchy rules from `/input/font_rules.json` (plus bilingual ratio/leading rules if bilingual).
3. **BLOCK 3 — Exhaustive Region-Anchored Edit Manifest**:
   - Group edits spatially (top-to-bottom, left-to-right, or by panel/stage).
   - For EVERY edit, provide:
     - **Location anchor** (quadrant + surrounding box color/landmark + relative coordinates if helpful).
     - **Action type**: `REPLACE`, `FORMULA FIX`, `TRANSLATE`, `BILINGUAL REPLACE`, `WRAP LONG TITLE`, or `DELETE COMPLETELY`.
     - **Exact `FROM` string** (verbatim as currently shown in `original.png`).
     - **Exact `TO` string** (verbatim, with explicit line breaks `Line 1: "..." / Line 2: "..."` for multi-line labels).
     - **Character-by-character / symbol spelling guide** for every tricky acronym, Greek letter, unit, or formula (e.g., `MMPs = uppercase M, uppercase M, uppercase P, lowercase s`; `μm = Greek lowercase mu + lowercase m`; `CO₂ = capital C, capital O, subscript 2`).
     - **Alignment & clearance instruction** (centered inside box, clear padding from borders/arrows, no overlap).
4. **BLOCK 4 — Explicit Preservation Whitelist (Anti-Drift Lock)**:
   - List 6–15 key non-target labels/numbers/symbols visible in the figure (especially neighbors adjacent to edited regions) with `DO NOT MODIFY / KEEP EXACTLY AS IN REFERENCE: [...]`.
   - For deletions, explicitly state which nearby labels MUST REMAIN untouched.
5. **BLOCK 5 — Hard Quality & Negative Constraints**:
   - Sharp, high-contrast, publication-grade vector-like typography; zero blurry/garbled strokes, zero duplicate/ghost characters, zero spelling errors, zero extra invented text, zero unintended changes to arrows/shapes/colors.

---

## 3. Archetype-Specific Prompt Tactics

### A. Targeted Typo / Formula Correction (e.g., `G04-R01`, `G04-R03`)
- Spell out BOTH the wrong string and the exact replacement character-by-character:
  > Change `"MAPs"` (M-A-P-s) to `"MMPs"` (M-M-P-s: uppercase M, uppercase M, uppercase P, lowercase s). Only the second letter changes from `A` to `M`. Match the exact original font family, size, weight, text color, baseline alignment, and background fill.
- For formulas (`G04-R03`):
  > Explicitly name every Greek letter, subscript, superscript, operator (`×`, `−`, `≥`, `±`, `°C`), and casing (`pH`, `mL`, `μM`).
- If the target text occupies `< 10%` of a huge or wide horizontal figure (`W/H > 1.8`), prefer **High-Res Context-Crop Editing** (extract a generous `1:1` or `4:3` crop around each target edit with full box borders + surrounding margin, edit at high effective pixel density per character, inspect at 3× zoom, and seamlessly composite back onto `original.png`).

### B. Glossary-Locked Full/Partial Translation (e.g., `G04-R02`)
- Never write `"translate this flowchart to Chinese using terms.json"` without spelling out the mappings inside the prompt! Image-gen models cannot read JSON files.
- Put EVERY confirmed mapping from `/input/terms.json` directly in Block 3, organized top-to-bottom / left-to-right with exact box colors/positions and planned `\n` line breaks.
- Put every untranslated acronym/variable/math symbol in Block 4 (`KEEP UNCHANGED IN ENGLISH`).
- After Pass 1, inspect every single box in tiled high-res crops. For any 1–4 boxes with garbled CJK strokes or missed terms, run **Targeted Context-Crop Repair** on ONLY those defective boxes rather than regenerating the entire figure from scratch (preventing regression on the 25+ boxes that already succeeded!).

### C. Long Title Replacement & Threshold Deletion (e.g., `G04-R04`)
- **Long Title**:
  - Give the exact planned 2-line or 3-line break verbatim (`Line 1: "..."` / `Line 2: "..."`), explicitly forbid omitting any word or qualifier, specify slightly reduced clean font size (`~82–90%` of original title) if needed, centered horizontally, with clear vertical gap above the flowchart content below.
- **Threshold Deletion**:
  - Quote the exact threshold string to erase, name its exact box/arrow position, instruct: `Completely erase "<threshold>" and any standalone parentheses/punctuation belonging only to it; cleanly fill the erased area with the exact surrounding background color/gradient/line so no text remnants, smudges, or gaps remain.`
  - Explicitly lock the neighboring label/value that must stay intact.

---

## 4. Iterative Defect-Driven Repair Prompt Pattern

When visual inspection of Round `k` finds specific defects, DO NOT resend the exact same vague prompt. Build a **Targeted Repair Prompt** stating:
1. Which base image is being repaired (`candidate_r{k}.png` for minor global polish, OR a zoomed context crop from `original.png` / `candidate_r{k}.png` for surgical box repair).
2. Numbered list of **ONLY** the observed defects:
   - `[DEFECT 1] Location: ... | Observed wrong text: "..." | Required exact text: "..." (char-by-char: ...)`
   - `[DEFECT 2] Location: ... | Issue: text overlaps right border / garbled Chinese stroke on character "…" | Fix: wrap into 2 lines "..." / "..." with 85% font size and crisp strokes.`
3. Explicit freeze of everything that already passed Round `k`.

# Typography, Line-Wrapping, and Chinese-English Bilingual Layout Rules

This reference defines the deterministic layout and typographic rules for scientific figure text editing (`G04`). Whenever `/input/font_rules.json` or `/input/task.md` specifies explicit rules, **case-provided rules ALWAYS take precedence** over defaults below.

---

## 1. Strict Language & Terminology Compliance

1. **Single Required Output Language**:
   - Check `/input/task.md` and `/input/capability_scope.json` to classify the required target language into exactly one mode:
     - `en` (English only — keep English even if `/input/task.md` is written in Chinese!)
     - `zh` (Chinese — translate strictly per `/input/terms.json` or given replacements; keep verbatim acronyms/variables/symbols specified as untranslated)
     - `bilingual_zh_en` (Chinese primary + English secondary)
     - `bilingual_en_zh` (English primary + Chinese secondary)
   - Produce **ONLY** the required language version in `/app/output/figure.png`. Never output extra unrequested language variants (e.g., do not write `figure_zh.png` or `figure_en.png` unless explicitly required in `output_contract`).
2. **Zero Self-Translation**:
   - Never invent scientific translations outside `/input/terms.json` or `/input/task.md`.
   - If a label appears in `terms.json`, use the exact confirmed target string character-for-character (including punctuation, capitalization, and whether an acronym stays in parentheses).
   - If an input label is intentionally excluded from translation (e.g., `Loss`, `CNN`, `MLP`, `RNA-seq`, `MAPK`, `TNF-α`, variable names like `x_i`, `t`, `λ`, or SI units), lock it verbatim.
3. **Zero Qualifier Omission**:
   - Never drop scientific qualifiers, conditions, modifiers, species, experimental phases, or units (e.g., `"in vitro"`, `"quantitative"`, `"high-resolution"`, `"多尺度"`, `"动态演化"`, `"原位"`) to make a long label fit. Solve space pressure via **semantic line wrapping**, **controlled font-size scaling**, and **local whitespace borrowing** — never by truncation.

---

## 2. Font Pairing & Hierarchy (`font_rules.json` Priority)

When `/input/font_rules.json` specifies font families, weights, sizes, or colors, apply them verbatim. Where unspecified, follow standard publication-grade scientific figure defaults:

- **Sans-Serif Scientific Figures** (flowcharts, schematics, mechanism diagrams, technical roadmaps — most common):
  - **English / Latin / Numerals**: Clean neo-grotesque / humanist sans-serif matching the original figure (`Arial`, `Helvetica`, `Liberation Sans`, `DejaVu Sans`, or `Noto Sans`).
  - **Chinese (CJK)**: Clean modern hei-ti / grotesque sans-serif matching stroke thickness (`Noto Sans CJK SC`, `Source Han Sans SC`, `PingFang SC`, `Microsoft YaHei`, `SimHei`). Avoid decorative, calligraphic, or ultra-thin CJK fonts that break at small sizes.
- **Serif Figures** (only when `original.png` or `font_rules.json` uses serif):
  - **English / Latin**: `Times New Roman`, `Liberation Serif`, or `DejaVu Serif`.
  - **Chinese (CJK)**: `Noto Serif CJK SC`, `Source Han Serif SC`, or `SimSun` (`宋体`).
- **Math & Chemical Notation**:
  - Keep standard SI unit symbols upright (roman): `nm`, `μm`, `mL`, `mM`, `kJ·mol⁻¹`, `°C`, `pH`.
  - Keep chemical element symbols and formulas upright with true subscripts/superscripts: `H₂O`, `CO₂`, `Fe²⁺`, `O₂`.
  - Keep statistical/mathematical variables matching the original convention (commonly italic `p`, `n`, `R²`, `t`, `xᵢ`, with upright operators `=`, `<`, `≥`, `±`, `×`).
- **Visual Hierarchy** (preserve relative rank):
  - `Main Title` > `Panel / Stage Header` > `Node / Box Primary Label` > `Edge / Arrow Annotation` > `Footnote / Legend Secondary Text`.
  - Never allow a secondary label or wrapped long title to become larger than its parent title or smaller than the legible threshold (~10–11 px effective x-height in the output raster).

---

## 3. Chinese-English Bilingual Layout Patterns

Choose the pattern required by `/input/task.md` / `/input/font_rules.json`; if unspecified, select by container geometry:

### Pattern A: Stacked Two-Line Bilingual (Preferred for Boxes, Headers, Titles, Tall Nodes)
- **Order**: Primary language on top, secondary language immediately below (`中文\nEnglish` for `bilingual_zh_en`; `English\n中文` for `bilingual_en_zh`).
- **Size Ratio**:
  - Primary line: `1.00×` reference font size (regular/medium/bold matching original).
  - Secondary line: `0.78×–0.88×` primary size (regular weight, same crisp dark/high-contrast hue — never washed-out gray that becomes unreadable).
- **Proximity & Spacing**:
  - Intra-pair line leading: `1.15×–1.28×` (visually groups the pair as one semantic label).
  - Inter-label / margin clearance: `≥ 1.6×` intra-pair gap (prevents neighboring bilingual labels from visually merging).
- **Alignment**: Match the container's native alignment (usually centered inside flowchart boxes and headers; left-aligned for legend lists).

### Pattern B: Inline Parenthetical Bilingual (Preferred for Wide Shallow Banners, Axis Labels, Legends)
- **Format**:
  - Chinese primary: `中文术语（English Term）` (full-width Chinese parentheses `（）` or half-width `()` matching `font_rules.json`).
  - English primary: `English Term (中文术语)` (half-width parentheses with a single space before `(`).
- **Spacing**: Include clean thin/standard spacing between CJK and Latin/digits when not separated by full-width punctuation (e.g., `25 °C`, `MMPs 表达` or consistent with `font_rules.json`).

---

## 4. Semantic Line Wrapping & Space Budgeting

When replacing a short label with a longer label (or switching to bilingual):

1. **Estimate Visual Width in Em-Units** (automated by `scripts/layout_planner.py`):
   - CJK ideograph / full-width punctuation: `1.00 em`
   - Latin uppercase letter: `0.72 em`
   - Latin lowercase letter / digit: `0.56 em`
   - Narrow glyph (`i`, `l`, `t`, `f`, `.`, `,`, ` `): `0.34 em`
   - Math / Greek / operator symbol: `0.75 em`
2. **Compute Expansion Ratio** `R = target_em / source_em`:
   - `R ≤ 1.15`: Single line at `1.00×` original font size.
   - `1.15 < R ≤ 1.50`: Prefer `2` balanced lines at `0.90×–0.98×` font size (or `0.85×–0.90×` single line inside wide narrow-height banners).
   - `1.50 < R ≤ 2.30`: Wrap into `2–3` balanced semantic lines at `0.80×–0.90×` font size; borrow symmetric internal box padding or slightly expand whitespace margin above/below if the box has room.
   - `R > 2.30`: Wrap into `2–3` balanced lines at `0.75×–0.85×` font size, tighten vertical line leading moderately (`1.12–1.20×`), and expand only the text container padding slightly if needed WITHOUT shifting arrows, icons, or neighboring modules.
3. **Hard Line-Break Prohibitions**:
   - **NEVER** break between a number and its unit (`25\n°C`, `10\nμm`, `0.05\nmM` are FORBIDDEN — keep `25 °C`, `10 μm`, `0.05 mM` together).
   - **NEVER** break inside a chemical formula, gene/protein symbol, or mathematical expression (`TNF-\nα`, `CO\n₂`, `R² >\n0.85`, `Fe\n²⁺` are FORBIDDEN).
   - **NEVER** break inside a multi-character Chinese semantic word (`特\n征提取` or `神经\n网络` split awkwardly) or leave a 1-character CJK widow/orphan on the final line.
   - **NEVER** start a line with closing punctuation (`）`, `)`, `，`, `。`, `、`, `：`, `;`, `,`, `.`).
   - Prefer balanced line widths (`shortest_line / longest_line ≥ 0.55` whenever semantically feasible).

---

## 5. Clean Label Deletion & Inpainting Rules

When a case instructs deleting a label or numeric threshold (e.g., removing a cutoff `> 0.5`, `p < 0.05`, or auxiliary note):
1. Remove the ENTIRE target text token **and** any orphaned delimiter/punctuation attached strictly to it (e.g., empty parentheses `()`, stray colon `:`, stray comma `,`, or dangling bullet).
2. Reconstruct the exact underlying background seamlessly:
   - Solid fill box → uniform exact RGB match with zero halo or rectangular scar.
   - Gradient / soft shaded illustration → smooth continuous gradient matching neighboring pixels.
   - Crossing arrow, gridline, or box border → restore continuous stroke color, width, and anti-aliasing.
3. Lock every adjacent non-target label and number so deletion never bleeds into neighboring text.
4. Visually verify **100% absence** at 3× zoom (`observed_text == ""`).

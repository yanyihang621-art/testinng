---
name: scientific-visualization
description: >-
  Publication-grade scientific data visualization: chooses the right chart for
  the data type and analysis purpose, applies correct visual encoding (position,
  length, color, facets), generates axis labels with units, legends, error-bar
  definitions, significance marks and captions, and exports vector plus 300-dpi
  figures sized for a journal column. Trigger on: visualize data, make a figure,
  plot, chart, bar plot, box plot, scatter, heatmap, error bars, significance
  marks, figure caption, publication figure, export figure, colorblind-safe.
---

# Scientific Data Visualization

Turns a raw research table (SQLite database or CSV) into a publication-ready
figure whose every visual element can be traced back to the source data. The
deliverable is not "a pretty picture" but a chain — data definition, statistical
assumptions, chart choice, visual encoding, labels and caption, then
publication-grade export — that another person can rerun and check item by item.

## When to use

- The case provides tabular data plus a data dictionary and an analysis purpose
  (compare, show distribution, correlation, trend, composition).
- The task asks for a figure, plot, chart, or visualization with captions and a
  specified export format/resolution.

## Hard rules (do not violate)

1. Read the actual data files and dictionary. Never assume structure from labels.
2. Match the chart to the data and purpose; never use a pie chart for unordered
   categorical comparison, nor parallel columns for a time series.
3. Never truncate the baseline of a bar/column chart. Log axes only when the
   domain is multiplicative; label the scale explicitly.
4. State the error-bar definition (SD, SEM, or CI) and the sample size.
5. Add significance marks only from an actual test; state the test and alpha.
6. Use a colorblind-safe and grayscale-distinguishable palette; never rely on
   hue alone to carry the only distinction.
7. Every axis has a label with its unit; the caption must be readable alone.
8. Export vector (PDF/SVG) plus a raster preview at >= 300 dpi, at the target
   column width, with fonts embedded and CJK/special characters intact.
9. Record the pipeline: input hash, script version, cleaning/statistics choices,
   so the figure is reproducible. Never fabricate data or state.
10. Do not overwrite the original input; work on a copy.

## Inputs (read at start)

- `/input/case.json` — `case_id`, task, data source paths, the data dictionary,
  and the `output_contract` (if present).
- `/input/task.md` — the case task.
- Data: SQLite (`.db`/`.sqlite`) and/or CSV/TSV; a dictionary with field names,
  semantics, units, types, and roles (group vs measurement vs time vs target).

## Workflow

### Phase 0 — Inventory and snapshot
List inputs with size and SHA-256; copy them under `/app/work/raw/`.

### Phase 1 — Read and decide
Read the dictionary. Classify every column: continuous, categorical (nominal or
ordinal), datetime, or identifier. Identify the analysis purpose: distribution,
comparison, correlation, trend, or composition.

Get a machine-generated recommendation first — it classifies the columns from
the actual data and proposes charts with reasons and rejected alternatives:

```bash
python3 scripts/visualize.py --plan visualization_plan.json --work-dir /app/work \
  --out /app/work --recommend --purpose comparison
```

Compare the recommendation against the case task and the dictionary; the
dictionary wins when they disagree (a low-cardinality integer column is a group
only if the dictionary says so). Write the chosen figures into
`visualization_plan.json`.

### Phase 2 — Data definition
Count missing, outliers (1.5×IQR), and exact-duplicate rows; state how each is
handled. Reuse the statistics Skill's assumption checks (normality, equal
variance) when an inference is shown on the figure.

### Phase 3 — Chart selection (data × purpose)

| purpose | recommended | avoid and why |
|---|---|---|
| compare groups (categorical x, numeric y) | bar (mean±error) or box/violin | pie (angles mislead for unordered categories) |
| distribution | histogram / violin | bar (loses shape) |
| correlation (two numeric) | scatter (+ regression line) | line chart (implies order) |
| trend over time / ordered x | line with markers | parallel columns (breaks continuity) |
| composition | stacked bar (only when parts sum to a whole) | pie with many slices |

Record the recommendation AND the reason the alternatives were rejected.

### Phase 4 — Encoding and axes
- Position/length encode the main comparison; use color only for grouping or a
  third variable, shape only for a second categorical channel.
- Start bars at zero; for scatter/line let the range include the data.
- Log-scale only with a stated reason (e.g., orders of magnitude); annotate the
  scale. Never treat a log axis as linear.
- Many categories → sort by value, rotate labels, or facet; do not cram all into
  one hue.

### Phase 5 — Labels, errors, significance, caption
- Axis label = name + unit, e.g. `Strength (MPa)`.
- Error bars: choose SD / SEM / 95% CI and say which in the caption.
- Significance: run the right test (t/Welch/Mann-Whitney; ANOVA+Tukey or
  Kruskal-Wallis+Dunn); draw `*`/`**`/`***` marks with the test and alpha stated.
- Caption: what is plotted, n, error-bar definition, test and p, source. The
  caption must stand alone.

### Phase 6 — Readability
Font size >= 7 pt after scaling to a single column (about 3.3–3.5 in); remove
top/right spines; light grid only where it helps; colorblind-safe palette
(Okabe-Ito for categories, viridis for magnitude). The engine records a
per-figure `grayscale` check (adjacent-pair luminance gaps). More than 8
categories → labels are rotated automatically; consider faceting or sorting by
value. Multi-panel figures carry a bold panel letter (A, B, …) via `panel`.

### Phase 7 — Export
- Vector: PDF (and SVG when requested) with Type-42 (TrueType) embedded fonts.
- Raster preview: PNG at >= 300 dpi.
- Size to the target column width; state the width/dpi in provenance.

### Phase 8 — Verify and report
Run the figure-to-source consistency checker — it re-opens the outputs and
verifies, without re-rendering, that figure files exist, recorded per-group n
and means match the source table, captions state the error-bar definition and
the test, the export spec meets publication minimums, and no failed figure
hides under `status: success`:

```bash
python3 scripts/verify_figures.py --plan visualization_plan.json \
  --work-dir /app/work --out-dir /app/output -o /app/output/verify.json
```

Fix cheap violations; record the rest in `result.json.exceptions`. Write under
`/app/output`:

- `result.json` — `case_id` + `output_contract` fields, `figures`,
  `data_quality` (missing/duplicates/outliers + handling), `provenance`,
  `uncertainty`, `exceptions`. A failed figure makes `status: partial` — never
  `success`.
- `report.md` — panel-lettered report with captions and file locations.
- `provenance.json` — input hash, script version, export spec (dpi, size,
  font embedding), run command.
- `verify.json` — the consistency-check report.
- `figures/` — the PDF/PNG (and SVG) files.

## Output contract

`result.json` must include `case_id` and every field the case's `output_contract`
declares. When no contract is declared, use:

```json
{
  "case_id": "…",
  "status": "success | partial | failed",
  "figures": [],
  "provenance": {},
  "uncertainty": [],
  "exceptions": []
}
```

## Exception handling

- **Missing/outlier/duplicate** → counted in `data_quality` with the handling
  statement; never silently treat missing as zero.
- **Too few samples for a test (a group has n<3)** → plot descriptive only; the
  figure records `not run` with the reason instead of an undefined test.
- **Assumptions fail** → use the non-parametric test and say so in the caption.
- **Too many categories** → labels rotate automatically; state when you facet,
  sort, or aggregate instead.
- **Datetime x axis** → parsed and sorted automatically; label the axis with the
  time unit.
- **A figure fails to build** → `status: partial`, the failing figure and error
  are named in `exceptions`/`uncertainty`; other figures still deliver.
- **Missing CJK font / font embedding failure** → record it; fall back to an
  embedded-font PDF and note the limitation.
- **Export failure / permission denied** → keep partial outputs and report.

## Using the bundled scripts

`scripts/visualize.py` renders the whole pipeline from a `visualization_plan.json`
(data source, figure list with type/x/y/units/errorbar/panel, export spec), and
`scripts/verify_figures.py` audits the result against the source data:

```bash
python3 scripts/visualize.py --plan visualization_plan.json --work-dir /app/work --out /app/output
python3 scripts/visualize.py --plan visualization_plan.json --work-dir /app/work \
  --out /app/work --recommend --purpose comparison      # chart recommendation only
python3 scripts/verify_figures.py --plan visualization_plan.json --work-dir /app/work \
  --out-dir /app/output -o /app/output/verify.json      # consistency audit
```

See `examples/minimal_example.md` for a complete call and illustrative output.

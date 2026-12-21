# Minimal call example (illustrative)

> Synthetic example showing the interface and the full flow. It is NOT a formal
> test-case result; real results are produced by the evaluator on the platform's
> fixed cases.

## 1. Input data (`raw/groups.csv`)

Three groups with a numeric outcome:

```
group,value
A,2
A,3
A,4
A,5
B,8
B,9
B,10
B,9
C,4
C,5
C,6
C,5
```

## 2. Dictionary (excerpt)

- `group`: categorical factor, 3 levels (A/B/C).
- `value`: numeric outcome, unit `a.u.`; higher is "more".

## 3. Visualization plan (`visualization_plan.json`)

```json
{
  "schema_version": "1.0",
  "case_id": "example-case",
  "data": {"kind": "csv", "path": "raw/groups.csv"},
  "figures": [
    {"id": "bar_group", "type": "bar", "x": "group", "y": "value",
     "xlabel": "Group", "ylabel": "Value", "yunit": "a.u.",
     "errorbar": "sd", "source": "synthetic groups"}
  ],
  "export": {"dpi": 300, "width_in": 3.5, "height_in": 2.6, "svg": true}
}
```

## 4. Recommend, render, verify

```bash
# (optional) chart recommendation from the actual data structure
python3 scripts/visualize.py --plan visualization_plan.json --work-dir /app/work \
  --out /app/work --recommend --purpose comparison

python3 scripts/visualize.py --plan visualization_plan.json --work-dir /app/work --out /app/output

# consistency audit: figure metadata vs source data, export spec, honest status
python3 scripts/verify_figures.py --plan visualization_plan.json --work-dir /app/work \
  --out-dir /app/output -o /app/output/verify.json
```

## 5. Illustrative output (excerpt)

- Figures under `/app/output/figures/`: `bar_group.pdf` (vector, Type-42 embedded
  fonts), `bar_group.png` (300 dpi), `bar_group.svg`.
- Bar chart: y-axis `Value (a.u.)`, baseline at 0, mean ± SD error bars with the
  definition in the caption, colorblind-safe palette, and significance brackets
  (`***` / `*`) from one-way ANOVA + Tukey HSD.
- Caption (standalone): "n per group: A=8, B=8, C=8. Bars show mean ± SD.
  one-way ANOVA: p<0.0001. Significant pairs: A vs B (***), A vs C (*), B vs C
  (***). Source: synthetic groups."
- `result.json` carries `case_id`, `figures` (type, n per group, means, error-bar
  definition, overall test, significant pairs, grayscale check, caption, file
  paths), `data_quality` (missing/duplicates/outliers + handling), `provenance`
  (input SHA-256, script version, export spec), `uncertainty`, `exceptions`.
- `verify.json`: every check passes — files exist, n and means match the source
  table, captions state error-bar definition and test, dpi ≥ 300, font embedding
  declared, and no failed figure hides under `status: success`.

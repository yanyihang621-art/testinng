# `scientific-figure-text-bilingual` (G04 Skill)

A reusable Harbor Skill for **Scientific Figure Text Correction & Chinese-English Bilingual Typesetting** (`challenge-f2630d48` / `G04`).

It guides an AI agent (such as the official DeepSeek Harness) through a deterministic, verification-first workflow to call a runtime image-editing model, correct typos/symbols/formulas/units, apply confirmed bilingual glossaries (`terms.json`), wrap long titles without omitting scientific qualifiers, cleanly delete unwanted labels/thresholds, preserve all non-target scientific graphics and relationships, and emit Harbor-compliant outputs (`/app/output/figure.png`, `/app/output/labels_check.json`, `/app/output/result.json`).

---

## Core Capabilities & Scope

- **Supported Tasks**:
  1. Targeted spelling, acronym, unit, Greek letter, and formula fixes (e.g., `MAPs → MMPs`, `CO2 → CO₂`, `10 um → 10 μm`, `1.5×10⁻³ mM`, `°C`, `pH`) while strictly locking the original figure language.
  2. Glossary-driven English ↔ Chinese conversion strictly honoring `/input/terms.json` and verbatim keep-lists (acronyms, mathematical variables, SI units).
  3. Chinese-English bilingual typesetting (stacked two-line or inline parenthetical) with clear primary/secondary typographic hierarchy and proximity spacing.
  4. Short-to-long title/label expansion via DP-balanced semantic line wrapping (zero scientific qualifier omission) and controlled font scaling.
  5. Clean threshold/label deletion with seamless background/connector restoration and negative absence verification.
- **Explicit Out-of-Scope Boundaries**:
  - Does not invent unauthorized scientific translations outside case-provided text or `terms.json`.
  - Does not drop scientific qualifiers or units to fit tighter boxes.
  - Does not generate unrequested extra language versions alongside the required output.
  - Does not alter non-target diagram structure, arrows, icons, curves, or color semantics.

---

## Package Structure

```text
scientific-figure-text-bilingual/
├── SKILL.md                                # Entry Skill with YAML frontmatter & 7-phase operational workflow
├── SUBMISSION.md                           # Structured submission report (好任务 / 好作品 / 好效果)
├── README.md                               # Usage, architecture, and verification overview
├── references/
│   ├── typography_and_bilingual_rules.md   # CJK/Latin font pairing, bilingual layout, wrapping & deletion rules
│   ├── prompt_engineering_playbook.md      # Anti-drift, anti-language-leakage & formula-spelling prompt tactics
│   ├── image_gen_dispatch.md               # Runtime discovery, crop-vs-full strategy & budget management
│   └── output_contract_and_qc.md           # Harbor /app/output schema & 6 hard QC gates
├── templates/
│   ├── scientific_symbols_checklist.json   # Greek letters, sub/superscripts, SI units & confusables
│   ├── label_ledger_schema.json            # Normalized label ledger schema
│   ├── labels_check_template.json          # Standard labels_check.json schema
│   └── result_contract_template.json       # Standard result.json schema
├── scripts/
│   ├── __init__.py
│   ├── inspect_runtime.py                  # Phase 0: Discover inputs, resources.yaml, image geometry & tools
│   ├── build_label_ledger.py               # Phase 1: Parse terms.json/edits, flag confusables & pick strategy
│   ├── layout_planner.py                   # Phase 2: Em-width budgeting, semantic wrapping & zero-omission check
│   ├── prompt_builder.py                   # Phase 3: Compile 5-block anti-drift prompts (full/crop/repair)
│   ├── roi_tools.py                        # Phase 4: Grid overlay, padded context crops, tiles & feather composite
│   ├── image_diff_audit.py                 # Phase 5: Non-target diff audit, 3x zoomed BEFORE|AFTER|DIFF strips & OCR
│   ├── build_labels_check.py               # Phase 6: Assemble arithmetically consistent labels_check.json
│   ├── validate_outputs.py                 # Phase 6: Build result.json & enforce strict Harbor contract gates
│   └── self_test.py                        # Synthetic regression test suite + Harbor package checker
└── examples/
    ├── synthetic_cases.json                # Text-only synthetic fixtures covering all 5 G04 archetypes
    └── minimal_walkthrough.md              # Concrete command-by-command execution walkthrough
```

---

## Local Verification

Run the synthetic regression suite and Harbor package audit (requires Python 3.9+ and Pillow; NumPy optional for faster alignment/diff):

```bash
python3 scripts/self_test.py
```

All temporary synthetic PNGs are created inside an isolated OS temp directory and cleaned up automatically, keeping the Skill package 100% pure UTF-8 text.

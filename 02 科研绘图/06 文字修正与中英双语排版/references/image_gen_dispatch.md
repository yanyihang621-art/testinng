# Runtime-Adaptive Image Generation & Visual Inspection Dispatch Guide

Because Harbor test environments may expose image-editing and vision-inspection capabilities through different interfaces across runtime images, NEVER hardcode a single vendor URL or tool name. Always execute **Runtime Discovery** (`scripts/inspect_runtime.py`) first, then select the highest-priority working path.

---

## 1. Discovering Available Image-Generation & Vision Capabilities

Run once at the start of every case:
```bash
python3 /skills/weekly-skill/scripts/inspect_runtime.py \
  --input-dir /input \
  --output-dir /app/output \
  --work-dir /app/work
```

Review its JSON report (`work/runtime_report.json`) and your available agent tool declarations for:
1. **`environment/resources.yaml`**: Check declared image-generation models, image-editing endpoints, vision/VLM models, helper CLIs, API env var names, and installed font paths.
2. **Native Harness / MCP Tools**: Check your active tool definitions for image editing/generation (e.g., `generate_image`, `edit_image`, `image_edit`, `nanobanana`, `gemini_image`, etc.) and image reading/inspection (e.g., `read_file` on PNG, `view_image`, `look`, `inspect_image`, VLM tool).
3. **Pre-installed CLI / SDK / HTTP Endpoints**: Check helper scripts in `/app`, `/tools`, `/usr/local/bin`, or API environment variables discovered in `runtime_report.json` (names only — never echo or log secret values!).

---

## 2. Image-Editing Invocation Priority

Always use the **image-to-image (reference image editing)** mode with `/input/original.png` (or a high-res context crop of it) attached as input — NEVER use text-to-image from scratch, which destroys original graphics, colors, and structure!

- **Priority 1 — Harness Built-in / MCP Image-Edit Tool or `resources.yaml`-Specified Command**:
  - Pass the reference image path, the compiled prompt from `scripts/prompt_builder.py`, and **explicit aspect-ratio / resolution parameters** matching `original.png` (or matching the crop aspect ratio when doing zoomed crop repair).
- **Priority 2 — Pre-installed Provider SDK / HTTP Image-Edit API (as configured in `environment/resources.yaml`)**:
  - Follow the exact endpoint, model ID, request schema, and auth header environment variable documented in `environment/resources.yaml`.
  - Match output dimensions / aspect ratio to the input image (e.g., `aspect_ratio` / `size` parameter).
  - Always save raw outputs into `/app/work/candidates/round_<N>_<tag>.png` before auditing — never overwrite `/app/output/figure.png` with an unverified draft!
- **Priority 3 — Failure / Retry Hygiene**:
  - If an API call returns a transient timeout/429/5xx, retry with short backoff (max 2 retries per call) and log transparently.
  - Never fabricate a fake image or copy `original.png` unmodified as `figure.png` when edits are required. If every configured image-generation path is genuinely unavailable or fails after retries, report the exact failure truthfully in `labels_check.json` and `result.json`.

---

## 3. Strategy Selection: Full-Image Edit vs. Zoomed Context-Crop + Composite

Choose the execution strategy based on edit scope and image geometry:

| Case Profile | Recommended Strategy | Why |
|---|---|---|
| **Localized edits** (`1–5` discrete labels, `< 15%` area, e.g., `MAPs→MMPs`, 3 formula fixes, threshold deletion) on a **high-res (>1600 px)** or **wide horizontal (`W/H > 1.8`)** figure | **Option A (Preferred for tiny text / wide banners)**: Extract generous `1:1`–`4:3` context crop(s) via `roi_tools.py crop`, edit each crop with the image-gen model at high effective resolution, verify at 3× zoom, then feather-composite onto `original.png` via `roi_tools.py composite` + verify full figure & seam strip.<br>**Option B**: Full-image edit with exact aspect ratio; if target passes but non-target areas blurred/drifted, use `roi_tools.py composite` (aligned target ROI transfer onto `original.png`) and inspect seam strip! | Gives the image-gen model 4×–8× more pixels per glyph/formula, avoids aspect-ratio squashing on wide banners, and keeps 95%+ of `original.png` 100% pixel-identical. |
| **Global translation or dense bilingual conversion** (`> 25%` of labels changed, e.g., `terms.json` EN→ZH flowchart, full bilingual figure) | **Pass 1**: Full-image edit with exact aspect ratio & highest resolution.<br>**Pass 2+ (if 1–5 boxes still have garbled CJK/typos)**: Do **NOT** regenerate the whole figure from scratch (risking regressions on passing boxes). Use `roi_tools.py crop` on ONLY the failing boxes → image-gen edit those zoomed crops → `roi_tools.py composite` back onto the best Pass 1 candidate! | Preserves global style consistency in Pass 1 while fixing stubborn CJK characters or formulas surgically without regressions. |
| **Layout-shifting long title / header expansion** | **Pass 1**: Full-image edit (or generous top-banner crop if clearly separated by solid margin from the diagram below) so the header spacing adapts cleanly without overlapping sub-boxes. | Ensures balanced vertical breathing room and centering across the full title span. |

### Safety Gate for Any ROI Composite
NEVER accept a composited image blindly! After running `roi_tools.py composite`:
1. Check `roi_tools.py` alignment report (`scale_ratio`, `seam_delta_mean`).
2. Inspect the generated 3× zoomed `BEFORE | CANDIDATE | COMPOSITE | DIFF` strip visually.
3. If ANY visible rectangular seam, background shade shift, or arrow misalignment appears at the feather edge: **reject the composite** and either widen the crop to include a clean solid-background boundary OR use a clean full-image edit round!

---

## 4. Visual Verification Dispatch (Mandatory Before Finalizing)

Never rely on guessing whether the image-gen model followed your prompt — image-gen models routinely misspell 1 letter or garble 1 CJK radical!
1. Run `scripts/image_diff_audit.py` after EVERY generation round to produce:
   - Automated geometry & non-target pixel-diff metrics (`audit.json`),
   - Side-by-side 3× zoomed `BEFORE | AFTER | DIFF` crops for EVERY target edit & deletion region,
   - Labeled full-image tile strips (for dense full-figure translations like `G04-R02`),
   - Optional local OCR text extraction (if `rapidocr_onnxruntime` or `pytesseract` is installed).
2. Visually inspect EVERY zoomed crop strip (and the full final `figure.png`) using the runtime's vision/image-reading tool (`read_file` / `view_image` / `look` / VLM tool from `resources.yaml`).
3. Verify each label character-by-character against `expected_text` in `work/label_ledger.json`. Record the **actual observed text** honestly into `labels_check.json`.

---

## 5. Budget Management (64 Requests / 900 Seconds)

- Keep inspection & planning crisp: **~4–6 turns** for discovery, grid/image inspection, ledger & prompt building.
- Target **1–3 image-generation rounds** (hard cap at 4 rounds per case so you never exhaust time or request budget).
- Reserve the final **3–4 turns** for final full-figure visual check, `labels_check.json` assembly, `result.json` generation, and running `scripts/validate_outputs.py`.

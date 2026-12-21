# Slide rules: storyline, page structure, evidence, notes, template, export

## 1. Storyline from the paper (not paragraph order)
Extract five things first, each with a locator: research question / gap, core method (the one idea), key evidence (2-4 results with figure/table numbers), conclusion as the authors state it, limitations (stated by authors; mark anything you add as "presenter's note").
Typical academic sequence (adapt to slide count and audience):

| Talk length / slides | Structure |
|---|---|
| 5-8 slides (5 min) | title, problem+gap, method, 2 key results, conclusion+limitations |
| 10-14 slides (10-15 min) | title, outline, background, gap/question, method (1-2), setup/data, results (3-4), discussion/limitations, conclusion, Q&A/backup |
| 15-20 slides (20 min+) | add related work, ablations, backup slides with extra tables |

Rule of thumb: about 1 slide per minute; never exceed the required slide count; if the count is fixed, every slide gets a role.

## 2. Page structure
- One claim per slide; the title is that claim as a sentence (or a short noun phrase on title/section slides), <= 2 lines.
- 3-5 bullets, <= 2 levels, each bullet <= ~12 English words / 25 Chinese characters; numbers keep units and the source precision.
- A result slide shows the evidence (figure or table) and says what to look at; caption with figure/table number and page.
- Long text: split into two slides or move detail to notes; do not let the builder shrink below `min_font_pt` (body 16-18 pt minimum for projection; 14 pt only for captions/tables).

## 3. Evidence and figures
- Every number on a slide must exist in the source (`pptkit verify` flags missing ones); do not round differently from the paper unless the slide says "~".
- Figures: crop the real figure (`figcrop`) and keep its number; schematic figures are labelled as schematic, not data. A chart redrawn from a table states "redrawn from Table N"; never invent data points.
- Keep "this paper's result" separate from cited prior work ("[Ref] reported ...").
- Uncertainty: if a value or figure cannot be extracted (scanned page, image-only equation), say so in notes and in result.json `exceptions`.

## 4. Speaker notes
For each slide 40-120 words (or 80-200 Chinese characters): the message in one sentence, what to point at, the key number with its source, the transition to the next slide, and one likely question with a short answer. Notes must not repeat bullets verbatim.

## 5. Template constraints
- Use the template's layouts (inspect first): title slide layout for the cover, section header for parts, title+content for text, two-content for text+figure, title-only for full-width tables/figures.
- Do not change theme fonts, colours, master graphics, footers; do not add free-floating text boxes over the title area. Footers/slide numbers only through the template's placeholders (`"footer": true`).
- `check --template` must show layouts from the template, theme fonts/colours and slide size equal, placeholder inheritance intact.

## 6. Export and verification
- Render with LibreOffice (`render`), look at `contact_sheet.png` page renders when a vision-capable reviewer is available; otherwise rely on `check`: PDF page count = slide count, every title found in PDF text (no missing glyphs), fonts embedded, no overflow warnings.
- Record the renderer and version; if no renderer exists, say "PDF is a text-only preview" and set status partial.

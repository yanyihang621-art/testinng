# plan.json schema (input of `pptkit build` and `pptkit verify`)

```json
{
  "deck_title": "...", "audience": "group meeting / committee / peers", "minutes": 10, "language": "zh-CN | en",
  "min_font_pt": 16,
  "footer": true,
  "slides": [
    {"role": "title", "layout": "Title Slide", "title": "Paper title (short form)", "subtitle": "Authors · Venue Year\nPresenter · Date",
     "notes": "What to say in 30 s; transition sentence.", "sources": ["paper p1 title block"]},
    {"role": "problem", "layout": "Title and Content", "title": "One-sentence claim of this slide",
     "body": ["Key point 1 (<= 12 words)", ["supporting detail"], "Key point 2"],
     "notes": "Speaker notes: why it matters, transition, likely question + answer.",
     "sources": ["paper.pdf#p1.3", "Sec. 1"],
     "claims": [{"text": "Deeper plain nets have higher training error", "source": "paper.pdf#p1.4", "quote": "deeper network has higher training error"}]},
    {"role": "result", "layout": "Title and Content", "title": "ResNet-34 cuts top-1 error from 28.54% to 25.03%",
     "body": ["18 → 34 layers: plain net gets worse, ResNet gets better"],
     "image": {"path": "/app/work/fig/tab2.png", "caption": "Table 2 (paper p.5) · reproduced from the paper", "alt": "Top-1 error table"},
     "sources": ["Table 2, p.5"]},
    {"role": "data", "layout": "Title Only", "title": "...",
     "table": {"rows": [["Model", "Top-1 err. (%)"], ["plain-34", "28.54"], ["ResNet-34", "25.03"]], "caption": "Values from Table 2, p.5", "font_pt": 16},
     "sources": ["Table 2, p.5"]},
    {"keep": 4, "set": {"title": "New title"}, "replace": {"old phrase": "new phrase"}, "notes": "replaced notes", "sources": ["starting deck slide 4"]}
  ]
}
```

Field rules
- `layout`: exact layout name from `pptkit inspect` (or index, or a type such as `title`, `obj`, `secHead`, `twoObj`, `titleOnly`). Use the template's own names, including Chinese ones (`封面`, `标题和内容`).
- `body` / `body2`: list of strings; a nested list is the next bullet level; `**bold**` marks emphasis. `body2` fills the second content placeholder of two-content layouts.
- `image.path`: a real file (cropped from the paper with `figcrop`, or drawn from real data with matplotlib). Never fabricate a chart; label redrawn charts "redrawn from Table X data".
- `table.rows`: first row is the header; values copied from the source with units.
- `notes`: speaker notes that add what the slide does not show (why, transition, numbers to say aloud, likely question), not a copy of the bullets.
- `sources`: locators from `corpus.md` (`file#loc`), page/section/figure/table numbers. `claims[].quote` must be verbatim text from the source (checked by `verify`).
- `role`: title / agenda / section / problem / method / result / discussion / limitation / conclusion / thanks / qa / backup (roles title/agenda/section/thanks/qa/closing do not need sources).
- `keep`: 1-based slide number in the `--base` deck; combine with `set` (title/subtitle/body or a shape name), `replace` (text in runs), `notes`. Slides of the base deck not listed are deleted; order follows the plan.
- `textboxes`: rare extra text with `box` as slide fractions `[x, y, w, h]`.

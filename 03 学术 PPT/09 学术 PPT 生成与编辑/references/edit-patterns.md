# Edit patterns (plan.json snippets for `pptkit build --base start.pptx`)

| Request | Plan entry | Check |
|---|---|---|
| Keep slide 3 unchanged | `{"keep": 3}` | diff: unchanged |
| Fix one number on slide 5 | `{"keep": 5, "replace": {"22.1%": "22.4%"}, "sources": ["Table 2, p.6"]}` | verify finds 22.4 in source |
| Rewrite title / body of slide 4 | `{"keep": 4, "set": {"title": "...", "body": ["...", ["..."]]}}` | inherits layout fonts; overflow check |
| New speaker notes | `{"keep": 2, "notes": "..."}` | check: notes on every slide |
| Insert a new slide after 2 | put a new-slide object between `{"keep": 2}` and `{"keep": 3}` with a template `layout` | diff: new |
| Delete slide 6 | omit `{"keep": 6}` | diff: deleted [6] |
| Reorder | list keeps in the new order | diff: moved |
| Duplicate slide 4 then change the copy | `{"keep": 4}`, `{"keep": 4, "set": {...}}` | second copy is a new part |
| Shorten for a 5-min version | fewer slides; move details to notes; keep claims and numbers | time_plan total |
| Change audience (advisor -> reviewers) | titles state the contribution and evidence; remove lab jargon; add limitation slide | notes mention the expected questions |
| Translate (zh <-> en) | `set` all text; keep symbols, units, variable names, figure numbers; terms from the paper | verify numbers unchanged |

Version log line (append to `/app/output/change_log.md` at every rebuild):

```
## v2 - 2026-12-14T10:32 - fixed overflow on slide 6, replaced 22.1% with 22.4% on slide 5 (Table 2 p.6)
file: versions/v2.pptx; check: pass; verify: 0 unsupported; diff: 5 edited, 1 new, 1 deleted
```

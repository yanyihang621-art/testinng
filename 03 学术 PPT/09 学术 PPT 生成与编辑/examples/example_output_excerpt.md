# EXAMPLE output excerpt (from `sh run_example.sh`; illustrative only)

```
built presentation.pptx: 4 slides (removed 0 template/base slides)
  note: created minimal notes master (template had none)
check presentation.pptx: pass=True slides=4
  [ok] zip integrity / content types / relationships / XML parse
  [ok] slide count 4 within target 4
  [ok] deck master theme fonts equal template / theme colours / slide size
  [ok] no slide-level issues (layouts from template, placeholder inheritance, no overflow)
  [ok] every slide has speaker notes
  [ok] PDF page count == slide count; each slide title found in PDF text; fonts embedded
verify: {'slides': 4, 'ok': 4, 'check': 0, 'unsupported_numbers': 0}
```
`3.51` appears in notes and is supported because the source states the difference; a number not in the source would be listed as unsupported.

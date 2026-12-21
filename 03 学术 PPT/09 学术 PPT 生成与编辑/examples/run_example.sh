#!/bin/sh
# Minimal end-to-end example (EXAMPLE content). Usage: sh run_example.sh [outdir]
set -e
HERE=$(cd "$(dirname "$0")" && pwd); P="$HERE/../scripts/pptkit.py"; O=${1:-/tmp/pptkit_example}; mkdir -p "$O"
python3 "$P" blank-template --out "$O/template.pptx"
python3 "$P" inspect "$O/template.pptx" --out "$O/template.json"
python3 "$P" material "$HERE/example_source.md" --out "$O/corpus.json"
python3 "$P" build --template "$O/template.pptx" --plan "$HERE/example_plan.json" --out "$O/presentation.pptx"
python3 "$P" render "$O/presentation.pptx" --outdir "$O/render" --png
python3 "$P" check "$O/presentation.pptx" --template "$O/template.pptx" --pdf "$O/render/presentation.pdf" --slides 4 --require-notes --out "$O/checks.json"
python3 "$P" verify --plan "$HERE/example_plan.json" --corpus "$O/corpus.json" --pptx "$O/presentation.pptx" --out "$O/content_map.json"
echo "example outputs in $O"

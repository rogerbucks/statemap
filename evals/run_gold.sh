#!/bin/sh
# Run the deterministic half of statemap on the shop fixture's gold fragments and score it.
# Usage: evals/run_gold.sh [OUT_DIR]   (default: a fresh temp folder)
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$HERE")
OUT=${1:-$(mktemp -d "${TMPDIR:-/tmp}/statemap-gold.XXXXXX")}
# A function, not a string, so paths with spaces stay one argument each.
sm() { python3 "$ROOT/skill/statemap/scripts/statemap.py" --out "$OUT" "$@"; }
FIX="$HERE/fixtures/shop"

sm init "$FIX/repo" --name shop --force
sm inventory
mkdir -p "$OUT/fragments"
cp "$FIX"/gold/fragments/*.json "$OUT/fragments/"
sm validate > /dev/null
sm build
sm analyse
sm render
sm eval "$FIX/expected.json"
echo "output: $OUT"

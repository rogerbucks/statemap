#!/bin/sh
# Run the deterministic half of statemap on the notes fixture (a small UI with planted UX
# gaps) and score the experience checks.
# Usage: evals/run_ui_gold.sh [OUT_DIR]   (default: a fresh temp folder)
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$HERE")
OUT=${1:-$(mktemp -d "${TMPDIR:-/tmp}/statemap-ui-gold.XXXXXX")}
SM="python3 $ROOT/skill/statemap/scripts/statemap.py --out $OUT"
FIX="$HERE/fixtures/notes"

$SM init "$FIX/repo" --name notes --force
$SM inventory
mkdir -p "$OUT/fragments"
cp "$FIX"/gold/fragments/*.json "$OUT/fragments/"
cp "$FIX/mission.json" "$FIX/expectations.json" "$OUT/"
$SM validate > /dev/null
$SM build
$SM analyse
$SM render
$SM eval "$FIX/expected.json"
echo "output: $OUT"

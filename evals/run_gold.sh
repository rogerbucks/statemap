#!/bin/sh
# Run the deterministic half of statemap on the shop fixture's gold fragments and score it.
# Usage: evals/run_gold.sh [OUT_DIR]   (default: a fresh temp folder)
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$HERE")
OUT=${1:-$(mktemp -d "${TMPDIR:-/tmp}/statemap-gold.XXXXXX")}
SM="python3 $ROOT/skill/statemap/scripts/statemap.py --out $OUT"
FIX="$HERE/fixtures/shop"

$SM init "$FIX/repo" --name shop --force
$SM inventory
mkdir -p "$OUT/fragments"
cp "$FIX"/gold/fragments/*.json "$OUT/fragments/"
$SM validate > /dev/null
$SM build
$SM analyse
$SM render
$SM eval "$FIX/expected.json"
echo "output: $OUT"

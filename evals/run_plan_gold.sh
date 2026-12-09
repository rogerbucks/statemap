#!/bin/sh
# Run feature planning on the tasks fixture (one unmet capability) and score it: the gold
# plan must give two milestones with no design findings, and the flawed plan must be caught.
# Usage: evals/run_plan_gold.sh [OUT_DIR]   (default: a fresh temp folder)
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$HERE")
OUT=${1:-$(mktemp -d "${TMPDIR:-/tmp}/statemap-plan-gold.XXXXXX")}
SM="python3 $ROOT/skill/statemap/scripts/statemap.py --out $OUT"
FIX="$HERE/fixtures/tasks"

$SM init "$FIX/repo" --name tasks --force
$SM inventory
mkdir -p "$OUT/fragments" "$OUT/planned"
cp "$FIX"/gold/fragments/*.json "$OUT/fragments/"
cp "$FIX/mission.json" "$FIX/expectations.json" "$OUT/"
cp "$FIX"/plans/*.json "$OUT/planned/"
$SM validate > /dev/null
$SM validate --planned
$SM build --with-planned
$SM analyse
$SM plan status
$SM plan status --json > "$OUT/plan-status.json"
$SM render
python3 "$FIX/score_plans.py" "$OUT/plan-status.json" "$OUT/tasks.statemap.json"
echo "output: $OUT"

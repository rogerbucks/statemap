#!/bin/sh
# Run the deterministic half of statemap on the edge fixture's gold fragments and score it: the planted
# deployment findings, the quiet controls and the join itself (every exposure matched to its handler).
# Usage: evals/run_deploy_gold.sh [OUT_DIR]   (default: a fresh temp folder)
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$HERE")
OUT=${1:-$(mktemp -d "${TMPDIR:-/tmp}/statemap-deploy-gold.XXXXXX")}
# A function, not a string, so paths with spaces stay one argument each.
sm() { python3 "$ROOT/skill/statemap/scripts/statemap.py" --out "$OUT" "$@"; }
FIX="$HERE/fixtures/edge"

sm init "$FIX/repo" --name edge --force
sm inventory
mkdir -p "$OUT/fragments"
# The trailing /. copies dot files too (.env.example has a fragment).
cp -R "$FIX/gold/fragments/." "$OUT/fragments/"
sm validate > /dev/null
sm build
sm analyse
sm deploy list
sm eval "$FIX/expected.json"
echo "output: $OUT"

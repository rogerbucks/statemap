#!/bin/sh
# Run the deterministic half of statemap on the deployment fixtures' gold fragments and score each: the planted
# deployment findings, the quiet controls and the join itself (every exposure matched to its handler).
# The fixtures: edge (compose, nginx, Dockerfile, Procfile, one Ingress) and cluster (Kubernetes, Helm, Terraform,
# serverless, fly.toml, vercel.json, Caddy, Traefik, Procfile, app.yaml).
# Usage: evals/run_deploy_gold.sh [OUT_DIR]   (default: a fresh temp folder; each fixture gets its own folder inside)
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$HERE")
BASE=${1:-$(mktemp -d "${TMPDIR:-/tmp}/statemap-deploy-gold.XXXXXX")}
mkdir -p "$BASE"

for NAME in edge cluster; do
  OUT="$BASE/$NAME"
  # A function, not a string, so paths with spaces stay one argument each.
  sm() { python3 "$ROOT/skill/statemap/scripts/statemap.py" --out "$OUT" "$@"; }
  FIX="$HERE/fixtures/$NAME"
  echo "== $NAME"
  sm init "$FIX/repo" --name "$NAME" --force
  sm inventory
  mkdir -p "$OUT/fragments"
  # The trailing /. copies dot files too (.env.example has a fragment).
  cp -R "$FIX/gold/fragments/." "$OUT/fragments/"
  sm validate > /dev/null
  sm build
  sm analyse
  sm deploy list
  sm eval "$FIX/expected.json"
done
echo "output: $BASE"

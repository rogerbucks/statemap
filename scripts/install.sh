#!/bin/sh
# Install the statemap skill as a generated, read-only copy of this repo's skill/statemap.
# The repo is the only source: edit here, then re-run `make install`.
# Usage: scripts/install.sh [SKILLS_DIR]   (default: ~/.claude/skills)
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
DEST_DIR=${1:-"$HOME/.claude/skills"}
DEST="$DEST_DIR/statemap"
SRC="$ROOT/skill/statemap"

if [ -e "$DEST" ] && [ ! -f "$DEST/GENERATED.md" ]; then
  echo "install: $DEST exists and is not a statemap install; refusing to overwrite it" >&2
  exit 1
fi
if [ -e "$DEST" ]; then
  chmod -R u+w "$DEST"
  rm -r "$DEST"
fi
mkdir -p "$DEST_DIR"
cp -R "$SRC" "$DEST"
find "$DEST" -name __pycache__ -type d -prune -exec rm -r {} +
COMMIT=$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo "uncommitted")
cat > "$DEST/GENERATED.md" <<EOF
# Generated copy: do not edit

This folder is a read-only copy of \`skill/statemap\` from the statemap repo
(\`$ROOT\`, commit $COMMIT). Edit the repo and run \`make install\` there.
EOF
chmod -R a-w "$DEST"
echo "installed statemap ($COMMIT) to $DEST"

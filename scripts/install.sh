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
mkdir -p "$DEST_DIR"

# Build the new copy beside the old one and swap it in at the end, so a failure part-way
# never leaves a half-installed folder that the next run would refuse to replace.
STAGE=$(mktemp -d "$DEST_DIR/.statemap-install.XXXXXX")
OLD=""
# On any exit path the stage goes, and so does the aside folder if nothing was moved into it
# (rmdir only removes an empty folder, so a previous install parked there is never deleted).
trap 'chmod -R u+w "$STAGE" 2>/dev/null; rm -rf "$STAGE"; if [ -n "$OLD" ]; then rmdir "$OLD" 2>/dev/null || true; fi' EXIT
cp -R "$SRC/." "$STAGE/"
find "$STAGE" -name __pycache__ -type d -prune -exec rm -r {} +
COMMIT=$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo "uncommitted")
cat > "$STAGE/GENERATED.md" <<EOF
# Generated copy: do not edit

This folder is a read-only copy of \`skill/statemap\` from the statemap repo
(\`$ROOT\`, commit $COMMIT). Edit the repo and run \`make install\` there.
EOF
chmod -R a-w "$STAGE"
chmod u+w "$STAGE"

# Move the old copy aside, put the new one in place, and only then delete the old one, so a
# failed move leaves the previous install working rather than nothing.
if [ -e "$DEST" ]; then
  OLD=$(mktemp -d "$DEST_DIR/.statemap-old.XXXXXX")
  chmod u+w "$DEST"
  mv "$DEST" "$OLD/statemap"
fi
if ! mv "$STAGE" "$DEST"; then
  if [ -z "$OLD" ]; then
    echo "install: could not move the new copy into place; nothing was installed" >&2
  elif mv "$OLD/statemap" "$DEST"; then
    rmdir "$OLD" 2>/dev/null || true
    echo "install: could not move the new copy into place; the previous install is unchanged" >&2
  else
    echo "install: could not move the new copy into place, and the previous install could not be put back: it is in $OLD/statemap" >&2
  fi
  exit 1
fi
trap - EXIT
chmod a-w "$DEST"
if [ -n "$OLD" ]; then
  chmod -R u+w "$OLD"
  rm -rf "$OLD"
fi
echo "installed statemap ($COMMIT) to $DEST"

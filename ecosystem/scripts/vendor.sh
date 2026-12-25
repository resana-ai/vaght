#!/usr/bin/env bash
# Copy this bundle into the other repositories' ecosystem/ directories (keep them identical):
#   scripts/vendor.sh ../../pazira-temp ../../moaref-temp ...
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
for repo in "$@"; do
  target="$(cd "$repo" && pwd)/ecosystem"
  [[ "$target" == "$HERE" ]] && continue
  rm -rf "$target"
  cp -a "$HERE" "$target"
  find "$target" -name __pycache__ -type d -prune -exec rm -rf {} +
  rm -f "$target/.env"
  echo "vendored ecosystem $(cat "$HERE/VERSION") into $repo"
done

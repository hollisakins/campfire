#!/usr/bin/env bash
# build-client-dists.sh OUTDIR — build the sdists and wheels of campfire-layout
# and campfire-jwst (the client) into OUTDIR and check their metadata, as the
# release-tag and testpypi workflows publish them. Run from any checkout.
#
# The two packages are released together at one version (the client pins
# campfire-layout exactly), so the build refuses versions that differ.

set -euo pipefail

out="${1:?usage: scripts/build-client-dists.sh OUTDIR}"
cd "$(git rev-parse --show-toplevel)"
mkdir -p "$out"
out=$(cd "$out" && pwd)

version() {  # version PYPROJECT: [project] version
  awk '/^\[project\]/ { f = 1; next } /^\[/ { f = 0 } f && /^version *= *"/ { sub(/^version *= *"/, ""); sub(/".*/, ""); print }' "$1"
}
client=$(version python/pyproject.toml)
layout=$(version layout/pyproject.toml)
pin=$(sed -n 's/^ *"campfire-layout==\(.*\)",$/\1/p' python/pyproject.toml)
if [[ "$client" != "$layout" || "$pin" != "$client" ]]; then
  echo "versions differ: client $client, campfire-layout $layout, pin $pin" >&2
  exit 1
fi

python -m pip install --quiet --upgrade build twine
python -m build --outdir "$out" layout
python -m build --outdir "$out" python
python -m twine check --strict "$out"/*
ls -l "$out"

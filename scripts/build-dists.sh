#!/usr/bin/env bash
# build-dists.sh client|pipeline OUTDIR [VERSION] — build the sdists and wheels
# that release-tag.yml publishes to PyPI into OUTDIR, and check their metadata.
#
#   client    campfire-layout and campfire-jwst. They are released together at
#             one version (the client pins campfire-layout exactly), so the
#             build refuses versions that differ.
#   pipeline  campfire-pipeline. Its version comes from the pipeline-v* tag
#             (setuptools-scm), so build it from the tagged commit with tags
#             fetched; anything else gets a .dev version PyPI won't take.
#
# With VERSION, the build fails unless it produced exactly that version.

set -euo pipefail

what="${1:-}"
out="${2:-}"
expect="${3:-}"
[[ "$what" == client || "$what" == pipeline ]] && [[ -n "$out" ]] \
  || { echo "usage: scripts/build-dists.sh client|pipeline OUTDIR [VERSION]" >&2; exit 1; }
cd "$(git rev-parse --show-toplevel)"
mkdir -p "$out"
out=$(cd "$out" && pwd)

version() {  # version PYPROJECT: [project] version
  awk '/^\[project\]/ { f = 1; next } /^\[/ { f = 0 } f && /^version *= *"/ { sub(/^version *= *"/, ""); sub(/".*/, ""); print }' "$1"
}

python -m pip install --quiet --upgrade build twine
if [[ "$what" == client ]]; then
  client=$(version python/pyproject.toml)
  layout=$(version layout/pyproject.toml)
  pin=$(sed -n 's/^ *"campfire-layout==\(.*\)",$/\1/p' python/pyproject.toml)
  if [[ "$client" != "$layout" || "$pin" != "$client" ]]; then
    echo "versions differ: client $client, campfire-layout $layout, pin $pin" >&2
    exit 1
  fi
  python -m build --outdir "$out" layout
  python -m build --outdir "$out" python
  wheels=("$out/campfire_jwst-$client-py3-none-any.whl")
  built="$client"
else
  python -m build --outdir "$out" pipeline
  wheels=("$out"/campfire_pipeline-*.whl)
  built=$(basename "${wheels[0]}" | sed 's/^campfire_pipeline-\([^-]*\)-.*/\1/')
fi
python -m twine check --strict "$out"/*
if [[ -n "$expect" && "$built" != "$expect" ]]; then
  echo "built version $built, expected $expect" >&2
  exit 1
fi
ls -l "$out"

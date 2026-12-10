#!/usr/bin/env bash
# release-tag.sh — tag what a release brought to main. Run by
# .github/workflows/release-tag.yml on pushes to main; `--dry-run` prints the
# actions instead of taking them (for testing in a clone).
#
# For each package, the newest `## vX.Y.Z` heading of its changelog names
# its version:
#   pipeline/CHANGELOG.md  ->  pipeline-vX.Y.Z   (GitHub Release "pipeline vX.Y.Z")
#   python/CHANGELOG.md    ->  campfire-vX.Y.Z   (GitHub Release "campfire vX.Y.Z")
# If that tag doesn't exist, the commit that added the heading (the release
# commit made by scripts/release-pr.sh) is tagged and the Release created,
# with that changelog section as notes. For the client, the commit's version
# strings (client, campfire-layout and its pin, /api/v1/version's latest) must
# all equal the heading. The workflow then publishes each released version to
# PyPI from its tag (campfire-jwst and campfire-layout; campfire-pipeline). Then dev is fast-forwarded to the
# newest tagged commit, so dev contains the tags too; if dev moved on in the
# meantime it can't be, and the run fails with what to do.
#
# Re-running is safe: existing tags and Releases are left alone, and a dev
# that already contains the commit is not touched. The version numbers are
# the releaser's choice; only an existing tag or one not newer than the
# latest tag of its kind is refused.

set -euo pipefail

DRY_RUN=false
[[ "${1:-}" == --dry-run ]] && DRY_RUN=true
run() { if $DRY_RUN; then echo "would run: $*"; else "$@"; fi; }
err() { echo "::error::$*"; exit 1; }

cd "$(git rev-parse --show-toplevel)"

# Readers consume their whole input, so `git show | ...` never dies of
# SIGPIPE under pipefail.
first_version() {  # first_version REF FILE
  git show "$1:$2" 2>/dev/null \
    | awk '!found && /^## v[0-9]+\.[0-9]+\.[0-9]+[[:space:]]/ { sub(/^## v/, ""); print $1; found = 1 }'
}
has_heading() {  # has_heading REF FILE VERSION
  git show "$1:$2" 2>/dev/null | grep -F "## v$3 " >/dev/null
}
newer() {  # newer A B: B > A
  [[ "$1" != "$2" && "$(printf '%s\n%s\n' "$1" "$2" | sort -V | tail -1)" == "$2" ]]
}
project_version() {  # project_version REF PYPROJECT: [project] version
  git show "$1:$2" \
    | awk '/^\[project\]/ { f = 1; next } /^\[/ { f = 0 } f && /^version *= *"/ { sub(/^version *= *"/, ""); sub(/".*/, ""); print }'
}
client_versions() {  # the client's version strings at REF, one per line
  git show "$1:python/campfire/_version.py" | sed -n 's/^__version__ = "\(.*\)"$/\1/p'
  project_version "$1" python/pyproject.toml
  git show "$1:python/pyproject.toml" | sed -n 's/^ *"campfire-layout==\(.*\)",$/\1/p'
  project_version "$1" layout/pyproject.toml
  git show "$1:web/app/api/v1/version/route.ts" | sed -n "s/^ *latest: '\(.*\)',$/\1/p"
}

section() {  # section REF FILE VERSION: the body under `## vVERSION ...`
  git show "$1:$2" \
    | awk -v h="## v$3 " 'index($0, h) == 1 { f = 1; next } /^## / { f = 0 } f'
}

TAGGED=""  # commits holding this run's tags, for the dev fast-forward

release() {  # release CHANGELOG TAG_PREFIX TITLE_NAME
  local changelog="$1" prefix="$2" title="$3" ver tag sha="" last c notes
  ver=$(first_version HEAD "$changelog")
  if [[ -z "$ver" ]]; then
    echo "$changelog: no version heading"
    return 0
  fi
  tag="${prefix}${ver}"
  if git rev-parse -q --verify "refs/tags/$tag" >/dev/null; then
    sha=$(git rev-list -n 1 "$tag")
    echo "$tag already exists at ${sha:0:8}"
  else
    # The oldest non-merge commit that adds the heading.
    for c in $(git log --reverse --no-merges --format=%H -S "## v$ver " -- "$changelog"); do
      if has_heading "$c" "$changelog" "$ver" && ! has_heading "$c^1" "$changelog" "$ver"; then
        sha="$c"; break
      fi
    done
    [[ -n "$sha" ]] || err "no commit adds the heading v$ver to $changelog"
    last=$(git tag -l "${prefix}*" | sed "s/^${prefix}//" | sort -V | tail -1)
    [[ -z "$last" ]] || newer "$last" "$ver" \
      || err "v$ver in $changelog is not newer than the latest tag, ${prefix}${last}"
    if [[ "$prefix" == campfire-v ]]; then
      [[ "$(client_versions "$sha" | sort -u)" == "$ver" ]] \
        || err "client version strings at ${sha:0:8} don't all equal $ver: $(client_versions "$sha" | tr '\n' ' ')"
    fi
    notes=$(mktemp)
    section "$sha" "$changelog" "$ver" > "$notes"
    # --cleanup=verbatim keeps `### ...` headings in the tag message.
    { printf '%s v%s\n\n' "$title" "$ver"; cat "$notes"; } > "$notes.tag"
    run git tag -a "$tag" "$sha" --cleanup=verbatim -F "$notes.tag"
    run git push origin "refs/tags/$tag"
    echo "tagged $tag at ${sha:0:8}"
  fi
  if gh release view "$tag" >/dev/null 2>&1; then
    echo "release $tag already exists"
  else
    [[ -n "${notes:-}" ]] || { notes=$(mktemp)
      section "$sha" "$changelog" "$ver" > "$notes"; }
    run gh release create "$tag" --verify-tag --title "$title v$ver" --notes-file "$notes"
  fi
  TAGGED+="$sha "
  # The release-tag workflow publishes these versions to PyPI.
  if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
    case "$prefix" in
      campfire-v) echo "client_version=$ver" >> "$GITHUB_OUTPUT" ;;
      pipeline-v) echo "pipeline_version=$ver" >> "$GITHUB_OUTPUT" ;;
    esac
  fi
}

release pipeline/CHANGELOG.md pipeline-v pipeline
release python/CHANGELOG.md campfire-v campfire

# --- fast-forward dev ----------------------------------------------------------

TARGET=""
for t in $TAGGED; do
  ok=true
  for o in $TAGGED; do git merge-base --is-ancestor "$o" "$t" || ok=false; done
  if $ok; then TARGET="$t"; fi
done
if [[ -z "$TAGGED" ]]; then
  exit 0
fi
[[ -n "$TARGET" ]] || err "the tagged commits ($TAGGED) are not on one line; bring main into dev with a PR"

git fetch --quiet origin dev
if git merge-base --is-ancestor "$TARGET" origin/dev; then
  echo "dev already contains ${TARGET:0:8}"
elif git merge-base --is-ancestor origin/dev "$TARGET"; then
  run gh api -X PATCH "repos/${GITHUB_REPOSITORY:?}/git/refs/heads/dev" -F force=false -f sha="$TARGET"
  echo "dev fast-forwarded to ${TARGET:0:8}"
else
  err "dev moved while the release was open, so it can't be fast-forwarded to ${TARGET:0:8}. Open a PR from main into dev (merge commit) to bring the tags and changelogs back."
fi

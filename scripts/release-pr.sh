#!/usr/bin/env bash
# release-pr.sh — open the release PR into main: everything on dev now,
# optionally released as pipeline vX.Y.Z.
#
# Usage:
#   scripts/release-pr.sh                    # PR main <- dev
#   scripts/release-pr.sh X.Y.Z              # PR main <- release/vX.Y.Z
#   scripts/release-pr.sh [X.Y.Z] --dry-run  # print the PR, change nothing
#
# With a version, the script branches release/vX.Y.Z from the tip of
# origin/dev, adds one commit renaming `## Unreleased` in
# pipeline/CHANGELOG.md to `## vX.Y.Z — <today>` (with a fresh empty
# Unreleased above), pushes the branch and opens the PR. When that PR merges,
# .github/workflows/release-tag.yml tags the release commit pipeline-vX.Y.Z,
# creates the GitHub Release and fast-forwards dev to it. The version is the
# caller's choice; the script only refuses a tag that exists or is not newer
# than the latest pipeline tag.
#
# The body is filled in from git: the PRs merged into dev since main, the
# migrations that will run on production, the pipeline version and what
# staging runs. Edit "Manual steps" and tick the staging boxes on GitHub
# before merging. Merge with a merge commit, never squash or rebase.
#
# Your checkout is never touched: the release commit is made in a temporary
# worktree. The outward actions are pushing release/vX.Y.Z and `gh pr create`.

set -euo pipefail

err() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
usage() { echo "Usage: $0 [X.Y.Z] [--dry-run]" >&2; exit 1; }

DRY_RUN=false
VERSION=""
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=true ;;
    [0-9]*.[0-9]*.[0-9]*)
      [[ -z "$VERSION" && "$arg" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || usage
      VERSION="$arg" ;;
    *) usage ;;
  esac
done

cd "$(git rev-parse --show-toplevel)"
command -v gh >/dev/null || err "gh (GitHub CLI) is required"

git fetch --quiet --tags origin main dev
BASE=origin/main
DEV=origin/dev
DEV_SHA=$(git rev-parse "$DEV")
TODAY=$(date -u +%Y-%m-%d)
CHANGELOG=pipeline/CHANGELOG.md

[[ -n "$(git rev-list "$BASE..$DEV")" ]] || err "dev has nothing that main lacks"

OPEN=$(gh pr list --base main --state open --json headRefName,url \
  -q '.[] | select(.headRefName == "dev" or (.headRefName | startswith("release/"))) | .url')
[[ -z "$OPEN" ]] || err "a release PR is already open: $OPEN"

# --- pipeline version: checks and the renamed changelog ---------------------

if [[ -n "$VERSION" ]]; then
  TAG="pipeline-v${VERSION}"
  BRANCH="release/v${VERSION}"
  git rev-parse -q --verify "refs/tags/$TAG" >/dev/null && err "$TAG already exists"
  [[ -z "$(git ls-remote --heads origin "$BRANCH")" ]] || err "branch $BRANCH already exists on origin"
  LAST_TAG=$(git tag -l 'pipeline-v*' | sed 's/^pipeline-v//' | sort -V | tail -1)
  if [[ -n "$LAST_TAG" ]]; then
    [[ "$(printf '%s\n%s\n' "$LAST_TAG" "$VERSION" | sort -V | tail -1)" == "$VERSION" ]] \
      || err "$VERSION is not newer than the latest tag, pipeline-v${LAST_TAG}"
  fi
  CURRENT=$(git show "$DEV:$CHANGELOG")
  grep -q '^## Unreleased[[:space:]]*$' <<<"$CURRENT" || err "no '## Unreleased' heading in $CHANGELOG on dev"
  UNRELEASED=$(awk '/^## Unreleased[[:space:]]*$/ {f=1; next} /^## / && f {exit} f' <<<"$CURRENT")
  grep -qE '^[[:space:]]*-[[:space:]]+[^[:space:]]' <<<"$UNRELEASED" \
    || err "the Unreleased section of $CHANGELOG on dev has no entries"
  RENAMED=$(awk -v ver="$VERSION" -v date="$TODAY" '
    /^## Unreleased[[:space:]]*$/ && !done { print "## Unreleased"; print ""; print "## v" ver " — " date; done = 1; next }
    { print }' <<<"$CURRENT")
  HEAD_REF="$BRANCH"
  TITLE="Release ${TODAY} · pipeline v${VERSION}"
  PIPELINE="v${VERSION} (previous: v${LAST_TAG:-none}), from the last commit of \`${BRANCH}\`, which renames \`## Unreleased\`. When this merges, \`release-tag.yml\` tags that commit \`${TAG}\`, creates the GitHub Release from its changelog section, and fast-forwards \`dev\` to it."
else
  HEAD_REF=dev
  TITLE="Release ${TODAY}"
  PIPELINE="No new version."
fi

# --- included PRs: dev's first-parent history since main --------------------

INCLUDED=""
while IFS=$'\t' read -r sha subject; do
  if [[ "$subject" =~ ^Merge\ pull\ request\ \#([0-9]+) ]]; then
    n="${BASH_REMATCH[1]}"
    line=$(gh pr view "$n" --json number,title,author \
      -q '"- #\(.number) \(.title) (@\(.author.login))"' 2>/dev/null) \
      || line="- #$n"
  else
    line="- ${sha:0:8} $subject (no PR)"
  fi
  INCLUDED+="${line}"$'\n'
done < <(git log --first-parent --reverse --format=$'%H\t%s' "$BASE..$DEV")
[[ -z "$VERSION" ]] || INCLUDED+="- the release commit: \`release(pipeline): v${VERSION}\`"$'\n'

# --- migrations: files dev added or changed since it branched from main ----

MIGRATIONS=$(git diff --name-status "$BASE...$DEV" -- supabase/migrations/ \
  | awk '$1 == "A" { printf "- `%s`\n", $2; next }
         { printf "- **%s (not an addition: applied migrations must never change)** `%s`\n", $1, $NF }')
[[ -n "$MIGRATIONS" ]] || MIGRATIONS="None."

# --- staging -----------------------------------------------------------------

STAGING_SHA=$(curl -fsS --max-time 10 https://dev.campfire-jwst.org/api/health 2>/dev/null \
  | sed -n 's/.*"sha":"\([0-9a-f]*\)".*/\1/p' || true)
if [[ -z "$STAGING_SHA" ]]; then
  STAGING="staging health check did not answer"
elif [[ "$STAGING_SHA" == "$DEV_SHA" ]]; then
  STAGING="staging runs \`${DEV_SHA:0:8}\`, the tip of \`dev\`"
elif git cat-file -e "${STAGING_SHA}^{commit}" 2>/dev/null \
     && git diff --quiet "$STAGING_SHA" "$DEV_SHA" -- web supabase/migrations ops .github/workflows/deploy-staging.yml; then
  # deploy-staging.yml only runs for these paths, so a lag is expected.
  STAGING="staging runs \`${STAGING_SHA:0:8}\`; nothing it deploys changed between that and the tip of \`dev\` (\`${DEV_SHA:0:8}\`)"
else
  STAGING="**staging runs \`${STAGING_SHA:0:8}\`, not the tip of \`dev\` (\`${DEV_SHA:0:8}\`)**: a web or migration change may not have deployed yet"
fi

BODY="Release of \`dev\` (\`${DEV_SHA:0:8}\`) to production. Merge with a merge commit.

## Included

${INCLUDED}
## Migrations (run on production at deploy)

${MIGRATIONS}

## Pipeline

${PIPELINE}

## Manual steps

None.

## Checked on staging

- [ ] ${STAGING}
- [ ] last night's refresh green (\`cat /srv/campfire/dev/last-dev-refresh\`, healthchecks.io)
- [ ] changed pages clicked through on dev.campfire-jwst.org"

if $DRY_RUN; then
  printf '%s\n\n%s\n' "$TITLE" "$BODY"
  if [[ -n "$VERSION" ]]; then
    printf '\n--- %s on %s would become:\n' "$CHANGELOG" "$BRANCH"
    diff <(printf '%s\n' "$CURRENT") <(printf '%s\n' "$RENAMED") || true
  fi
  exit 0
fi

# --- release branch ------------------------------------------------------------

if [[ -n "$VERSION" ]]; then
  WT=$(mktemp -d)
  trap 'git worktree remove --force "$WT" >/dev/null 2>&1 || true; rm -rf "$WT"' EXIT
  git worktree add --quiet --detach "$WT" "$DEV_SHA"
  printf '%s\n' "$RENAMED" > "$WT/$CHANGELOG"
  git -C "$WT" commit --quiet -m "release(pipeline): v${VERSION}" -- "$CHANGELOG"
  git -C "$WT" push --quiet origin "HEAD:refs/heads/${BRANCH}"
  echo "pushed ${BRANCH} ($(git -C "$WT" rev-parse --short HEAD))"
fi

gh pr create --base main --head "$HEAD_REF" --title "$TITLE" --body "$BODY"

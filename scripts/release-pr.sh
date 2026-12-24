#!/usr/bin/env bash
# release-pr.sh — open the release PR into main: everything on dev now,
# optionally releasing new pipeline and/or client versions.
#
# Usage:
#   scripts/release-pr.sh [--pipeline X.Y.Z] [--client A.B.C [--enforce-floor]] [--dry-run]
#
# With no version the PR is main <- dev. With a version, the script branches
# release/<date> from the tip of origin/dev and adds one release commit:
#   --pipeline X.Y.Z  renames `## Unreleased` in pipeline/CHANGELOG.md to
#                     `## vX.Y.Z — <today>` (a fresh empty Unreleased above)
#                     and sets the pipeline's campfire-layout floor to the
#                     layout version the release leaves on main;
#   --client A.B.C    does the same in python/CHANGELOG.md and writes A.B.C
#                     into python/pyproject.toml (version and the
#                     campfire-layout pin), layout/pyproject.toml,
#                     python/campfire/_version.py and `latest` in
#                     web/app/api/v1/version/route.ts;
#   --enforce-floor   (with --client) also writes A.B.C as ENFORCED_CLIENT_FLOOR
#                     in web/lib/api-client-floor.ts: every older client is then
#                     refused with 426. Only for a release older clients cannot
#                     run against (2.0.0: the renamed keys).
#                     It belongs in the release commit, not a PR: until then the
#                     dev branch's own client still reports the previous version.
# When the PR merges, .github/workflows/release-tag.yml (scripts/release-tag.sh)
# tags that commit pipeline-vX.Y.Z / campfire-vA.B.C, creates the GitHub
# Releases from the changelog sections and fast-forwards dev to it.
#
# The versions are the caller's choice. The script refuses only mechanical
# problems: a tag that exists or isn't newer than the latest of its kind, a
# client version older than the one on dev, an empty Unreleased section, a
# pipeline release that needs a campfire-layout no release has published.
#
# The body is filled in from git and GitHub: the PRs merged into dev since main,
# the open issues labeled `on dev` (`Closes #N`, so the merge closes them), the
# migrations that will run on production, the versions and what staging runs.
# It cannot tell which steps a person must take by hand: replace the TODO under
# "Manual steps" with those of the included PRs (.claude/skills/release/SKILL.md,
# step 2), and tick the staging boxes on GitHub before merging.
# Merge with a merge commit, never squash or rebase. `--dry-run` prints the
# PR and the release commit's diff and changes nothing.
#
# Your checkout is never touched: the release commit is made in a temporary
# worktree. The outward actions are pushing release/<date> and `gh pr create`.

set -euo pipefail

err() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
usage() { echo "Usage: $0 [--pipeline X.Y.Z] [--client A.B.C [--enforce-floor]] [--dry-run]" >&2; exit 1; }
is_version() { [[ "$1" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; }
newer() {  # newer A B: B > A
  [[ "$1" != "$2" && "$(printf '%s\n%s\n' "$1" "$2" | sort -V | tail -1)" == "$2" ]]
}

DRY_RUN=false
PIPELINE_VER=""
CLIENT_VER=""
ENFORCE_FLOOR=false
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=true; shift ;;
    --enforce-floor) ENFORCE_FLOOR=true; shift ;;
    --pipeline) [[ $# -ge 2 ]] && is_version "$2" || usage; PIPELINE_VER="$2"; shift 2 ;;
    --client) [[ $# -ge 2 ]] && is_version "$2" || usage; CLIENT_VER="$2"; shift 2 ;;
    *) usage ;;
  esac
done
! $ENFORCE_FLOOR || [[ -n "$CLIENT_VER" ]] || err "--enforce-floor goes with --client"

cd "$(git rev-parse --show-toplevel)"
command -v gh >/dev/null || err "gh (GitHub CLI) is required"

git fetch --quiet --tags origin main dev
BASE=origin/main
DEV=origin/dev
DEV_SHA=$(git rev-parse "$DEV")
TODAY=$(date -u +%Y-%m-%d)

[[ -n "$(git rev-list "$BASE..$DEV")" ]] || err "dev has nothing that main lacks"

OPEN=$(gh pr list --base main --state open --json headRefName,url \
  -q '.[] | select(.headRefName == "dev" or (.headRefName | startswith("release/"))) | .url')
[[ -z "$OPEN" ]] || err "a release PR is already open: $OPEN"

# --- version checks ------------------------------------------------------------

check_tag() {  # check_tag PREFIX VERSION -> prints the latest existing version
  local prefix="$1" ver="$2" last
  git rev-parse -q --verify "refs/tags/${prefix}${ver}" >/dev/null && err "${prefix}${ver} already exists"
  last=$(git tag -l "${prefix}*" | sed "s/^${prefix}//" | sort -V | tail -1)
  [[ -z "$last" ]] || newer "$last" "$ver" || err "$ver is not newer than the latest tag, ${prefix}${last}"
  echo "$last"
}
check_unreleased() {  # check_unreleased CHANGELOG
  local text
  text=$(git show "$DEV:$1" 2>/dev/null) || err "$1 not found on dev"
  grep -q '^## Unreleased[[:space:]]*$' <<<"$text" || err "no '## Unreleased' heading in $1 on dev"
  awk '/^## Unreleased[[:space:]]*$/ {f=1; next} /^## / {f=0} f' <<<"$text" \
    | grep -E '^[[:space:]]*-[[:space:]]+[^[:space:]]' >/dev/null || err "the Unreleased section of $1 on dev has no entries"
}

VERSIONS=""
TITLE="Release ${TODAY}"
COMMIT_MSG=""
if [[ -n "$PIPELINE_VER" ]]; then
  last=$(check_tag pipeline-v "$PIPELINE_VER")
  check_unreleased pipeline/CHANGELOG.md
  TITLE+=" · pipeline v${PIPELINE_VER}"
  COMMIT_MSG+="pipeline v${PIPELINE_VER}, "
  VERSIONS+="- pipeline v${PIPELINE_VER} (previous: ${last:+v}${last:-none}) → tag \`pipeline-v${PIPELINE_VER}\`"$'\n'
fi
if [[ -n "$CLIENT_VER" ]]; then
  last=$(check_tag campfire-v "$CLIENT_VER")
  current=$(git show "$DEV:python/campfire/_version.py" | sed -n 's/^__version__ = "\(.*\)"$/\1/p')
  [[ "$current" == "$CLIENT_VER" ]] || newer "$current" "$CLIENT_VER" \
    || err "client $CLIENT_VER is older than the version on dev, $current"
  check_unreleased python/CHANGELOG.md
  TITLE+=" · client v${CLIENT_VER}"
  COMMIT_MSG+="client v${CLIENT_VER}, "
  VERSIONS+="- client (\`campfire\`) v${CLIENT_VER} (on dev: v${current}; latest tag: ${last:+v}${last:-none}) → tag \`campfire-v${CLIENT_VER}\`"$'\n'
  if $ENFORCE_FLOOR; then
    VERSIONS+="- enforced client floor raised to v${CLIENT_VER}: older clients get 426"$'\n'
  fi
fi
# A PR that raised the floor set `minimum` to the version that carries its
# change; production must not floor clients above the version it ships.
FLOOR=$(git show "$DEV:web/app/api/v1/version/route.ts" | sed -n "s/^ *minimum: '\(.*\)',$/\1/p")
SHIPPED="${CLIENT_VER:-$(git show "$DEV:python/campfire/_version.py" | sed -n 's/^__version__ = "\(.*\)"$/\1/p')}"
if [[ -n "$FLOOR" ]] && newer "$SHIPPED" "$FLOOR"; then
  err "minimum on dev is $FLOOR but this release ships client $SHIPPED; pass --client $FLOOR or higher"
fi
# campfire-layout reaches PyPI only with client releases, and the published
# pipeline requires the layout version this release leaves on main. So a
# pipeline release whose layout no client release has published needs --client.
LAYOUT_VER="${CLIENT_VER:-$(git show "$DEV:layout/pyproject.toml" \
  | awk '/^\[project\]/ { f = 1; next } /^\[/ { f = 0 } f && /^version *= *"/ { sub(/^version *= *"/, ""); sub(/".*/, ""); print }')}"
if [[ -n "$PIPELINE_VER" && -z "$CLIENT_VER" ]]; then
  last_client=$(git tag -l 'campfire-v*' | sed 's/^campfire-v//' | sort -V | tail -1)
  [[ -n "$last_client" ]] \
    || err "campfire-layout has never been published, and the pipeline needs it; add --client"
  git diff --quiet "campfire-v$last_client" "$DEV" -- layout/campfire_layout \
    || err "layout/ changed since campfire-v$last_client, so the pipeline would need an unpublished campfire-layout; add --client"
fi

if [[ -n "$VERSIONS" ]]; then
  COMMIT_MSG="release: ${COMMIT_MSG%, }"
  BRANCH="release/${TODAY}"
  n=2
  while [[ -n "$(git ls-remote --heads origin "$BRANCH")" ]]; do BRANCH="release/${TODAY}-${n}"; n=$((n + 1)); done
  HEAD_REF="$BRANCH"
  VERSIONS+=$'\n'"Set by the last commit of \`${BRANCH}\` (\`${COMMIT_MSG}\`). When this merges, \`release-tag.yml\` tags that commit, creates the GitHub Releases from the changelog sections, and fast-forwards \`dev\` to it."
else
  HEAD_REF=dev
  VERSIONS="No new versions."
fi

# --- issues: GitHub closes them when this PR merges ----------------------------
# Labeled by .github/workflows/on-dev-label.yml after a merge into dev. So if dev
# has not moved once they are read, every one of them is fixed in DEV_SHA. The
# titles lose their `#`s, so that only the `Closes` of a line can name an issue.

CLOSES=$(gh issue list --state open --label "on dev" --limit 500 --json number,title \
  -q 'sort_by(.number) | .[] | "- Closes #\(.number) \(.title | gsub("#"; ""))"')
[[ -n "$CLOSES" ]] || CLOSES="None."
[[ "$(git ls-remote origin refs/heads/dev)" == "$DEV_SHA"$'\t'* ]] \
  || err "dev moved while this ran; run it again"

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
[[ -z "$COMMIT_MSG" ]] || INCLUDED+="- the release commit: \`${COMMIT_MSG}\`"$'\n'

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
## Issues closed

${CLOSES}

## Migrations (run on production at deploy)

${MIGRATIONS}

## Versions

${VERSIONS}

## Manual steps

- [ ] **TODO before merging:** replace this line with the before and after steps from the descriptions of all PRs merged since the last release, and the last release PR's unticked boxes (\`.claude/skills/release/SKILL.md\`, step 2)

## Checked on staging

- [ ] ${STAGING}
- [ ] last night's refresh green (\`cat /srv/campfire/dev/last-dev-refresh\`, healthchecks.io)
- [ ] changed pages clicked through on dev.campfire-jwst.org"

# --- release commit ------------------------------------------------------------

rename_unreleased() {  # rename_unreleased FILE VERSION
  local tmp
  tmp=$(mktemp)
  awk -v ver="$2" -v date="$TODAY" '
    /^## Unreleased[[:space:]]*$/ && !done { print "## Unreleased"; print ""; print "## v" ver " — " date; done = 1; next }
    { print }' "$1" > "$tmp"
  mv "$tmp" "$1"
}
set_version() {  # set_version FILE SED_EXPR: must change exactly one line
  local before
  before=$(cat "$1")
  sed -i.bak "$2" "$1" && rm -f "$1.bak"
  [[ "$(diff <(printf '%s\n' "$before") "$1" | grep -c '^>')" == 1 ]] || err "expected one version line to change in $1"
}

if [[ -n "$COMMIT_MSG" ]]; then
  WT=$(mktemp -d)
  trap 'git worktree remove --force "$WT" >/dev/null 2>&1 || true; rm -rf "$WT"' EXIT
  git worktree add --quiet --detach "$WT" "$DEV_SHA"
  if [[ -n "$PIPELINE_VER" ]]; then
    rename_unreleased "$WT/pipeline/CHANGELOG.md" "$PIPELINE_VER"
    if ! grep -F "\"campfire-layout>=${LAYOUT_VER}\"," "$WT/pipeline/pyproject.toml" >/dev/null; then
      set_version "$WT/pipeline/pyproject.toml" "s/^\( *\"campfire-layout>=\).*\(\",\)$/\1${LAYOUT_VER}\2/"
    fi
  fi
  if [[ -n "$CLIENT_VER" && "$CLIENT_VER" != "$current" ]]; then
    set_version "$WT/python/campfire/_version.py" "s/^__version__ = \".*\"$/__version__ = \"${CLIENT_VER}\"/"
    set_version "$WT/python/pyproject.toml" "/^\[project\]/,/^\[/s/^version = \".*\"$/version = \"${CLIENT_VER}\"/"
    set_version "$WT/python/pyproject.toml" "s/^\( *\"campfire-layout==\).*\(\",\)$/\1${CLIENT_VER}\2/"
    set_version "$WT/layout/pyproject.toml" "/^\[project\]/,/^\[/s/^version = \".*\"$/version = \"${CLIENT_VER}\"/"
    set_version "$WT/web/app/api/v1/version/route.ts" "s/^\( *latest: '\).*\(',\)$/\1${CLIENT_VER}\2/"
  fi
  if $ENFORCE_FLOOR; then
    set_version "$WT/web/lib/api-client-floor.ts" \
      "s/^\(export const ENFORCED_CLIENT_FLOOR = '\).*\(';\)$/\1${CLIENT_VER}\2/"
  fi
  if [[ -n "$CLIENT_VER" ]]; then
    rename_unreleased "$WT/python/CHANGELOG.md" "$CLIENT_VER"
  fi
fi

if $DRY_RUN; then
  printf '%s\n\n%s\n' "$TITLE" "$BODY"
  if [[ -n "$COMMIT_MSG" ]]; then
    printf '\n--- release commit on %s (%s):\n' "$BRANCH" "$COMMIT_MSG"
    git -C "$WT" --no-pager diff --stat
    git -C "$WT" --no-pager diff -U1
  fi
  exit 0
fi

if [[ -n "$COMMIT_MSG" ]]; then
  git -C "$WT" commit --quiet -a -m "$COMMIT_MSG"
  git -C "$WT" push --quiet origin "HEAD:refs/heads/${BRANCH}"
  echo "pushed ${BRANCH} ($(git -C "$WT" rev-parse --short HEAD))"
fi

gh pr create --base main --head "$HEAD_REF" --title "$TITLE" --body "$BODY"

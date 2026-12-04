#!/usr/bin/env bash
# release-pr.sh — open the release PR, dev -> main.
#
# Usage:
#   scripts/release-pr.sh            # open the PR (base main, head dev)
#   scripts/release-pr.sh --dry-run  # print the title and body only
#
# The body is filled in from git: the PRs merged into dev since main, the
# migrations that will run on production, the pipeline version if the
# changelog gained one (with the commands to tag it after the merge), and
# what staging is running. Edit "Manual steps" and tick the staging boxes on
# GitHub before merging. Merge with a merge commit, never squash or rebase.
#
# Read-only apart from `gh pr create`: it fetches, but never commits, pushes,
# tags or edits anything.

set -euo pipefail

err() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

DRY_RUN=false
case "${1:-}" in
  "") ;;
  --dry-run) DRY_RUN=true ;;
  *) echo "Usage: $0 [--dry-run]" >&2; exit 1 ;;
esac

cd "$(git rev-parse --show-toplevel)"
command -v gh >/dev/null || err "gh (GitHub CLI) is required"

git fetch --quiet --tags origin main dev
BASE=origin/main
HEAD=origin/dev
HEAD_SHA=$(git rev-parse "$HEAD")

[[ -n "$(git rev-list "$BASE..$HEAD")" ]] || err "dev has nothing that main lacks"

OPEN=$(gh pr list --base main --head dev --state open --json number,url -q '.[0].url')
[[ -z "$OPEN" ]] || err "a release PR is already open: $OPEN"

TODAY=$(date -u +%Y-%m-%d)
CHANGELOG=pipeline/CHANGELOG.md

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
done < <(git log --first-parent --reverse --format=$'%H\t%s' "$BASE..$HEAD")

# --- migrations: files dev added or changed since it branched from main ----

MIGRATIONS=$(git diff --name-status "$BASE...$HEAD" -- supabase/migrations/ \
  | awk '$1 == "A" { printf "- `%s`\n", $2; next }
         { printf "- **%s (not an addition: applied migrations must never change)** `%s`\n", $1, $NF }')
[[ -n "$MIGRATIONS" ]] || MIGRATIONS="None."

# --- pipeline version --------------------------------------------------------

# Readers consume their whole input (no `head`, `grep -q`), so pipefail never
# sees a SIGPIPE from `git show`.
first_version() {  # first "## vX.Y.Z" heading of the changelog at a ref
  git show "$1:$CHANGELOG" 2>/dev/null \
    | awk '!found && /^## v[0-9][0-9.]*[[:space:]]/ { sub(/^## v/, ""); print $1; found = 1 }'
}
has_version() {  # has_version REF VERSION
  git show "$1:$CHANGELOG" 2>/dev/null | grep "^## v${2//./\\.}[[:space:]]" >/dev/null
}
NEW_VER=$(first_version "$HEAD")
OLD_VER=$(first_version "$BASE")
PIPELINE="No new version."
TITLE="Release ${TODAY}"
if [[ -n "$NEW_VER" && "$NEW_VER" != "$OLD_VER" ]]; then
  TAG="pipeline-v${NEW_VER}"
  git rev-parse -q --verify "refs/tags/$TAG" >/dev/null && err "$TAG already exists"
  # The commit on dev's first-parent line that added the version heading:
  # the merge commit of the changelog PR. The tag goes there, so both dev and
  # main contain it.
  TAG_SHA=""
  while read -r c; do
    if has_version "$c" "$NEW_VER" && ! has_version "$c^1" "$NEW_VER"; then
      TAG_SHA="$c"; break
    fi
  done < <(git rev-list --first-parent "$BASE..$HEAD")
  [[ -n "$TAG_SHA" ]] || err "could not find the commit on dev that added ## v${NEW_VER}"
  TITLE+=" · pipeline v${NEW_VER}"
  PIPELINE="v${NEW_VER} (previous: v${OLD_VER:-none}). After this PR merges, tag \`${TAG_SHA:0:8}\`, the commit on \`dev\` that added the version heading:

\`\`\`bash
git fetch origin && git show ${TAG_SHA}:${CHANGELOG} \\
  | awk '/^## v${NEW_VER//./\\.}[[:space:]]/{f=1; print \"pipeline v${NEW_VER}\"; print \"\"; next} /^## /&&f{exit} f' > /tmp/${TAG}.md
git tag -a ${TAG} ${TAG_SHA} --cleanup=verbatim -F /tmp/${TAG}.md
git push origin ${TAG}
gh release create ${TAG} --verify-tag --title \"pipeline v${NEW_VER}\" --notes-file /tmp/${TAG}.md
\`\`\`"
fi

# --- staging -----------------------------------------------------------------

STAGING_SHA=$(curl -fsS --max-time 10 https://dev.campfire-jwst.org/api/health 2>/dev/null \
  | sed -n 's/.*"sha":"\([0-9a-f]*\)".*/\1/p' || true)
if [[ -z "$STAGING_SHA" ]]; then
  STAGING="staging health check did not answer"
elif [[ "$STAGING_SHA" == "$HEAD_SHA" ]]; then
  STAGING="staging runs \`${HEAD_SHA:0:8}\`, the tip of \`dev\`"
elif git cat-file -e "${STAGING_SHA}^{commit}" 2>/dev/null \
     && git diff --quiet "$STAGING_SHA" "$HEAD_SHA" -- web supabase/migrations ops .github/workflows/deploy-staging.yml; then
  # deploy-staging.yml only runs for these paths, so a lag is expected.
  STAGING="staging runs \`${STAGING_SHA:0:8}\`; nothing it deploys changed between that and the tip of \`dev\` (\`${HEAD_SHA:0:8}\`)"
else
  STAGING="**staging runs \`${STAGING_SHA:0:8}\`, not the tip of \`dev\` (\`${HEAD_SHA:0:8}\`)**: a web or migration change may not have deployed yet"
fi

BODY="Release of \`dev\` (\`${HEAD_SHA:0:8}\`) to production. Merge with a merge commit.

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
else
  gh pr create --base main --head dev --title "$TITLE" --body "$BODY"
fi

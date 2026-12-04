---
name: pipeline-release
description: Release everything on dev to main as campfire-pipeline vX.Y.Z, by opening the release PR with scripts/release-pr.sh. The tag is created when the PR merges.
argument-hint: "X.Y.Z"
disable-model-invocation: true
allowed-tools: Bash(git:*), Bash(gh:*), Bash(bash scripts/release-pr.sh:*), Bash(scripts/release-pr.sh:*), Read
---

# Pipeline release

`scripts/release-pr.sh X.Y.Z` does the release: checks, a `release/vX.Y.Z`
branch off `dev` with the changelog renamed, and the PR into `main`. When the
PR merges, `.github/workflows/release-tag.yml` tags `pipeline-vX.Y.Z`, creates
the GitHub Release from the changelog section and fast-forwards `dev`.

Version: **$ARGUMENTS**. The version is the user's decision. If none was given,
ask for one; never propose or second-guess a number.

1. **Dry run**: `scripts/release-pr.sh X.Y.Z --dry-run`. If it errors, report
   the error and stop; don't work around it.
2. **Show** the user the title, the Included and Migrations sections, the
   staging line, and the changelog diff, briefly. Wait for a yes.
3. **Open it**: `scripts/release-pr.sh X.Y.Z`. Report the PR URL.
4. **Remind the user**: merge with a merge commit once CI passes and the
   staging boxes are ticked; after the merge, check the release-tag run and
   reinstall `cfpipe` from the tag for clean provenance.

Never push a tag or a branch by hand, and never merge the PR yourself.

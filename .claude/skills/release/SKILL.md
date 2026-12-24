---
name: release
description: Release everything on dev to main, optionally as new pipeline and/or client versions, by opening the release PR with scripts/release-pr.sh. Tags are created when the PR merges.
argument-hint: "[--pipeline X.Y.Z] [--client A.B.C [--enforce-floor]]"
disable-model-invocation: true
allowed-tools: Bash(git:*), Bash(gh:*), Bash(bash scripts/release-pr.sh:*), Bash(scripts/release-pr.sh:*), Read
---

# Release

`scripts/release-pr.sh [--pipeline X.Y.Z] [--client A.B.C]` does the release:
checks, a `release/<date>` branch off `dev` with the release commit (changelogs
renamed, client version written), and the PR into `main`. When the PR merges,
`.github/workflows/release-tag.yml` tags `pipeline-vX.Y.Z` / `campfire-vA.B.C`,
creates the GitHub Releases from the changelog sections and fast-forwards `dev`.

A client release that older clients cannot run against (2.0.0, the renamed
keys) also takes `--enforce-floor`, which writes the version as
`ENFORCED_CLIENT_FLOOR` (older clients get 426). A web test fails a release
of 2.0.0 or later without it.

Arguments: **$ARGUMENTS**. Version numbers are the user's decision. Use the
ones given; if the user wants a version but gave none, ask. Never propose or
second-guess a number.

1. **Dry run**: `scripts/release-pr.sh <args> --dry-run`. If it errors, report
   the error and stop; don't work around it.
2. **Show** the user the title, the Included, Issues closed, Migrations and
   Versions sections, the staging line, and the release commit's diff, briefly.
   Wait for a yes.
3. **Open it**: `scripts/release-pr.sh <args>`. Report the PR URL.
4. **Remind the user**: merge with a merge commit once CI passes and the
   staging boxes are ticked; after the merge, check the release-tag run, and
   reinstall `cfpipe` from the tag for clean provenance if the pipeline was
   released.

Never push a tag or a branch by hand, and never merge the PR yourself.

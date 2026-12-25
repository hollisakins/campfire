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
2. **Collect the manual steps**: what a person must do before the release PR
   merges, or once it is on production. The script can't find them; it leaves a
   TODO.
   - Read the description of **every** PR merged since the last release, in
     full. Don't search for headings or keywords: `## Before the release` and
     `## After the release` are the rule, but steps also sit under "Rollout",
     "To know before merging" or in one sentence of a paragraph. List them
     from GitHub, because "Included" leaves out PRs merged into another PR's
     branch (page on until a page is empty):
     `gh api "repos/hollisakins/campfire/pulls?state=closed&sort=updated&direction=desc&per_page=100&page=1" --jq '.[] | select(.merged_at > "<when the last release PR merged>") | "=== #\(.number) into \(.base.ref): \(.title)\n\(.body)"'`
   - Read the last release PR's "Manual steps" too: an unticked box is still
     owed.
   - A step is anything the merge doesn't do by itself (it applies the
     migrations, swaps the web image, tags and publishes the versions):
     backfills, SQL, checks that must pass first, settings on the VM, storage
     to clean up, config to push, machines to update, data to deploy again,
     people to tell, a flag this script needs.
   - Drop a step that a later PR did or made obsolete. If you can't tell
     whether it is still needed, keep it and say so.
   - Write two checklists, before and after, in the order to do them, each
     step with its PR number and exact command.
3. **Show** the user the title, the Included, Issues closed, Migrations and
   Versions sections, the staging line, the release commit's diff, briefly, and
   the manual steps in full. Ask which are already done. Wait for a yes.
4. **Open it**: `scripts/release-pr.sh <args>`, then replace the TODO under
   "Manual steps" in the PR's description with the two checklists ("None." only
   if step 2 found nothing). Report the PR URL.
5. **Remind the user**: merge with a merge commit once CI passes and the
   staging boxes and every "before" step are ticked; after the merge, check the
   release-tag run, and reinstall `cfpipe` from the tag for clean provenance if
   the pipeline was released. Then go through the "after" steps with them: the
   release is finished when those boxes are ticked.

Never push a tag or a branch by hand, and never merge the PR yourself.

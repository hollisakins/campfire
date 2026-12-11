# Implementation plan: public releases and collaboration snapshots

Status: **stages 0 to 7 are built and merged to `dev` (December 2026). Stages 8.1 and 8.2 are
built on `feat/dr-lifecycle` (PR against `dev`, 2026-12-07); 8.3 to 8.5 and stages 9 to 11 are
not started.** The design is `design-public-releases-and-snapshots.md`; how the branch was brought
onto the instrument-aware `dev` is `plan-releases-onto-dev.md`.

## Resume here

**What is in `dev`.** A release is one scope: the NIRSpec catalog, or one imaging field with
every instrument that has published mosaics. `campfire dr release` freezes, copies the bytes,
exports, drafts the page and builds the bundle (tables as ECSV and FITS, file list with
checksums, `download.sh`). A spectroscopy release has its own database schema (`rel_<tag>`) and
a snapshot for members (`snap_<tag>`); the portal browses a release at
`/releases/<tag>/browse`, a snapshot at `/snapshots/<tag>`, with the live pages' read features.
The old `?dr=` path is gone (stage 7). The release pages are off in production
(`NEXT_PUBLIC_DR_PAGES` unset).

**Do not publish a real release before stages 8 and 9.** Publishing works, but there is no DOI
gate, and four spectroscopy tables (`programs`, `observations`, `pointings`, `shutters`) are
read when the bundle is built, not at the freeze.

**Stage 8, in the order to build it** (section 3 has the original wording):

1. *Freeze what is still read at bundle time:* **done.** `dr_programs`, `dr_observations`
   (with their pointings) and `dr_shutters` are written by the freeze; the bundle's tables and
   the snapshot (which gains a `shutters` table) are built from them.
2. *Publishing as a resumable sequence tied to one DOI:* **built and run on the sandbox.** `campfire dr publish` (`python/campfire/dr_deposit.py`, `zenodo.py`; record in
   `dr_deposits` / `dr_deposit_series`; gate in `dr_publish`): reserve the DOI, build the
   bundle once with the DOI and the planned date, record the checks, deposit and publish the
   record, activate. A re-run goes on from the first step not done; the draft and the DOI are
   written once; the deposited bundle is the served one and is not replaced. `dr doi` sets a
   DOI on a release that is out; `dr deposit umbrella` makes the record every release is part
   of; `dr authors --suggest` drafts the author list. Tested against an in-process stand-in
   for Zenodo (`scripts/dr_rehearsal/fake_zenodo.py`), also end to end on the local stack
   (`rehearse.py run --deposit`: each publication interrupted and resumed).

   **As built by 2026-12-07 (owner's decisions on the sandbox):** a record holds the archive and
   nothing beside it (Zenodo previews the first text file at full size and a default preview
   it cannot render is ignored); releases are named "NIRSpec release X" / "FIELD imaging
   release X"; the default release page and the Zenodo description are templates per scope
   in `python/campfire/data/`, every number its own placeholder, and tests use templates of
   their own. Run on the sandbox: an imaging series of four versions under an umbrella
   record. Not yet run there: `dr deposit update`, a spectroscopy release, a draft discard.

   **The record's words (owner, 2026-12-06), built.** (Changed 2026-12-07: the record no
   longer quotes the page. It has a template per scope, `zenodo_description_spectroscopy.md` /
   `_imaging.md`, with its own prose and the same placeholders as the default release page,
   itself a template now, `release_page_*.md`; an imaging record names the program IDs of its
   mosaics' exposures, recorded in `bundle.tables.mosaic_inputs.program_ids` at the bundle
   build.) The description was the release's own
   page set in an editable template, `python/campfire/data/zenodo_description.md` (summary
   with the public numbers, the page, getting the data, citing with the JWST program IDs,
   links; `{{name}}` placeholders listed in its header, an empty one drops its paragraph),
   converted to HTML by a small converter in `dr_record.py` (links made absolute on the
   portal, page figures left out); the umbrella has `zenodo_umbrella.md`. A **review step**
   sits between the checks and the deposit: `dr publish` writes `description.md`,
   `record.json` (editable: title, creators, keywords; fixed: DOI, version, license, date,
   related identifiers incl. the umbrella, community, rehearsal) and `preview.html` to
   `./<tag>-zenodo/`, stops, and on the next run checks the folder and saves the approved
   record in `dr_deposits.record_metadata` (step `reviewed`; the server refuses a deposit
   without it, and a bundle rebuilt with other bytes is reviewed again); the deposit sends
   exactly that. `--no-review` approves the proposal (tests, `rehearse.py`; `rehearse.py
   sandbox --review` stops). `dr deposit preview` writes the folder at any time (placeholder
   DOI before the reservation); `dr deposit update` sends edited metadata to a published
   record (`Zenodo.update_published_metadata`, step `metadata_updated`, allowed after
   publication) and finishes an edit left open. Stage 8.3 marks a withdrawn release's record
   with the same call. Not yet run on the sandbox: the review step and `actions/edit`.

   **Run on sandbox.zenodo.org, 2026-12-06** (`rehearse.py sandbox`, token injected by
   `op run`): an umbrella record, then `a2744-v0.1` and `a2744-v0.2` as two versions of one
   series, each stopped after the reservation once and resumed onto the same draft. What the
   run showed that the documentation does not say, now handled and tested:
   - A sandbox draft reports its reserved DOI as `10.5281/zenodo.<id>` and is published as
     `10.5072/zenodo.<id>`. The client gives a sandbox draft's DOI with the sandbox prefix,
     and the deposit compares it with the published one.
   - Naming a community in the metadata opens an inclusion request; the record is not in the
     community until it is accepted. After publishing, the client accepts the request when
     the account may curate the community (`Zenodo.ensure_in_community`), and says so when
     it may not. Accepting one version brought the series in.
   - The rest held as written: draft creation with a title, uploads and md5s, the metadata
     (related identifiers, license, version, notes), `newversion` with a new reserved DOI
     and the concept DOI shared, the record page public at once.
   Not exercised on the sandbox: `actions/edit` on a published record (`dr deposit update`), deleting
   a draft (`dr deposit discard`), a spectroscopy release, and the real site, where
   activation also waits for `https://doi.org/<doi>` to resolve.
3. *Retirement and withdrawal:* **built (2026-12-07).** A withdrawn release's page is a notice
   (`dr_release_notice`: name, dates, DOI, reason, what is affected, replacement; no errata, owner 2026-12-08,
   citation) while its row stays hidden; `dr withdraw --reason --affects --replaced-by` stores
   them and marks the published Zenodo record withdrawn (title and notice, from the fixed
   values; recorded in `dr_deposits.withdrawal_marked_at`, resumed by running again,
   taken off when published again). A superseded release names its successor (the
   replacement, else the next readable release of its collection). Dated errata
   (`dr_errata`, `dr erratum add|list|remove`) replace `known_issues`, which the migration
   moved into errata and a trigger now keeps as a mirror of them (older readers still take it).
   The DOI record's marking is compared with what was last sent (`dr_deposits.withdrawal_sent`),
   with the intent recorded before the send, so any later run finishes or corrects it. `dr retire` states the guideline (a year old, or two newer versions)
   from `dr_retire_facts` and asks. `dr purge` empties `dr/<tag>/` and fails on a file left;
   the browse button of a spectroscopy release shows only while its schema is sealed.
   **Deferred (owner, 2026-12-07):** spectroscopy retirement, and with it counting the files
   a snapshot still points at.
4. *A scheduled integrity check:* **deferred (owner, 2026-12-08).** Public files are stored
   under their own checksum and are write-once; only retire and purge delete them, behind
   guards; `download.sh` verifies every file it fetches; and `scripts/verify_release_tree.py`
   and `campfire verify --cloud` check by hand. A scheduled job on the VM was judged not worth
   its upkeep before a release is out. If it is built later: stored files against the
   manifest (all by size, a rotating sample by hash) and, the one thing nothing else does,
   the file list's checksum against the DOI record.
5. *Exit:* **built.** `scripts/dr_rehearsal/rehearse.py run --deposit --lifecycle` on a fresh
   `db reset`: every seed release published through the sequence with its publication
   interrupted and resumed, then an erratum, a withdrawal (the DOI record marked, the
   replacement named), a withdrawn release published again (the marking off) and a retirement
   that deletes the files only that release held, after which the field's newest release is
   downloaded and verified again. The database is left in that state for the dev server.

**Decisions taken for stage 8 (owner, 2026-12-06):** the deposit is the bundle only (the
data files stay on CAMPFIRE; the bundle's file list gives each file's address and checksum);
one Zenodo version series per collection (NIRSpec, each imaging field), the version DOI cited
and the concept DOI shown as "all versions"; everything in a `campfire` community; an umbrella
record ("CAMPFIRE data releases") that each release is part of; the records belong to the
owner's own Zenodo account, the token read from `CAMPFIRE_ZENODO_TOKEN`; creators are the
release's `authors`, proposed from deploy and inspection records and confirmed by the owner,
with ORCID iD and affiliation when given; CC BY 4.0; a withdrawn release's record stays and
is marked; sandbox first. Still open: the terms of the external photometry (owner to settle
before a spectroscopy release is deposited); reducing the twelve internal states to five
(suggested: not now).

**Stage 9 (Python client):** read a public release with no account, from the files
(`/api/v1/dr/<tag>/files` already answers with no key where the release pages are public; the
client still sends one); pull a snapshot; citation with authors; remove the per-program merge
from the release store. Moves the client version and possibly the API floor, which ride on a
`scripts/release-pr.sh` release.

**Stage 10 (docs and cleanup)** and **stage 11 (readiness rehearsal, then the first real
release)** are as in section 3. Stage 10 deletes these three documents.

**Review still owed, before the first real release.** The PR was too large for the GitHub
reviewers; it had two local rounds instead. Those read everything that takes effect on merge,
but not, closely, the release-only SQL: the bodies of `dr_freeze_job`, `dr_export_rows` and
`dr_enqueue_freeze`, and the pool and retirement decisions (`dr_member_pool`, `dr_bytes_mark`,
`dr_retire_archive_plan`, the archive collection functions). Review them at the start of
stage 8, which reworks freeze and publish anyway.
*Done 2026-12-06:* the review found no leak into the public pool and no unsafe delete, and
three defects, fixed with stage 8.1: the release row's counts covered proprietary programs
(now the public programs' only; totals in the admin-only `dr_release_totals`); an archived,
not yet exported release derived `frozen` and could be re-frozen; a re-freeze kept the
previous freeze's snapshot. Still only in the CLI, for the publish gate of 8.2: "a release in
which nothing changed is refused" and the schema-2 manifest rule.

**Small leftovers, none blocking:**

- A field release that drops an instrument its previous release had: printed by the CLI, not
  stored by `dr_set_changes`.
- `dr_filter_options` and the `(tag, ...)` indexes on `dr_spectra` / `dr_targets` /
  `dr_objects` may be unused since stage 7.
- No MIRI reduction page under `web/lib/docs/content/reduction/`, so a field release with MIRI
  copies none (the MIRI session writes it; no MIRI release is planned soon).
- Roman WFI has no `romanwfi_mosaic_manifest` / `romanwfi_align_catalog` layout kinds; it
  needs them, and its instrument token in the database, before it can be deployed or released.
- Wanted later: the imaging tables downloadable outside the bundle, and the individual
  exposures behind a mosaic (`mosaic_inputs`) reachable through the API with their files.
- Before a field's first release: its mosaics re-combined (manifest schema 2 is required);
  existing MIRI reductions need `--allow-unhashed` until reprocessed.
- `supabase/seed.sql` was edited by hand to match the generator; regenerate it once `dev` is
  released to production (the generator reads production).

**Local rehearsal.** `scripts/dr_rehearsal/` reruns the byte-backed rehearsal of the seed
releases after a `db reset` (synthetic files behind every member, then the real byte pass,
export, bundle, index, snapshot, download and verify), and serves the result for the dev
server; its README has the commands. Stage 8's exit test extends it with an interrupted
publish, a retirement and a withdrawal.

## 1. Starting point

- **Production** already has the October release machinery (shared `dr_*` tables, `cat_*`
  views, the request-header hook, `?dr=` browsing, the client's release store). The release
  pages are switched off by a build flag and no release has been frozen, so there is no
  published data to migrate.
- **The branch** (30 release commits, six unapplied migrations, not pushed) adds one scope per
  release, field versioning and diffs, retirement, the written page and docs, the bundle, the
  ECSV writer, and the proprietary seed programs. It also adds things the design removes: the
  public export partition, the web table merge and the TypeScript ECSV writer.
- **Other branches.** The HST branch renames the shared frozen mosaic table. Under this plan
  that part of it disappears (stage 7). Whichever lands second rebases; see section 5.

## 2. Approach

Three rules shape the order:

1. **Add the new path first, remove the old path last.** The live site reads through the
   `cat_*` views today, so removing them rewrites live queries. That is the riskiest step and
   comes after the new release path works end to end.
2. **Reuse the freeze as it is.** The single-statement freeze into the shared `dr_*` tables is
   kept, and those tables become a **staging area**: admin-only, holding a freeze only between
   "freeze" and "sealed". The public file tree, the snapshot schema and the release schema are
   all produced from staging, and staging rows are deleted once the release is sealed. The
   column-parity guard then protects only a transient copy, so live schema changes can never
   touch published data. This avoids rewriting the freeze.
3. **Every stage ends with the branch working and the result visible on the dev server** with
   the seed users (anonymous, `viewer@`, `user@`, `admin@`).

Checks at every stage: the SQL guards on a clean reset with no schema drift, the Python tests,
web typecheck, tests and lint. The web production build and bundle budget at stages 4, 6
and 7.

Migrations: the branch's six are unapplied, so they are collapsed and regenerated as the work
proceeds, ending as a small number of migrations in a deliberate order (additive ones before
the removal of stage 7).

## 3. Stages

### Stage 0. Checks before building

Short investigations whose answers change later stages.

- **OSN: nothing is requested from OSN** (2026-12-01; changes there are hard to get). Public
  downloads use the existing path minus the login check: a route in the web app signs a
  short-lived URL for a file in the public pool and redirects to the download Worker, which
  caches it. Protection against loss is done in our own code (write-once writes, one deletion
  path, the scheduled check against manifests). Optional, with our own key and no request to
  OSN: test whether the bucket accepts a policy allowing anonymous reads of the public prefix;
  if it does, downloads stop depending on the web app.
- **Filter engine:** confirm the predicate-tree builder can target a named schema. It selects
  its tables through one prefix string today (`public.` or `public.cat_`), which suggests a
  small change. Establish what the release browser needs beyond it for fetching rows, since the
  older paginated queries are not carried over.
- **Sizes:** total size and file count of the public 1D spectra (for the deferred Zenodo
  question and for the manifest).
- **License:** CC BY 4.0 (decided 2026-12-01).
- **External photometry:** deferred by the owner. Until decided, stage 3 builds the photometry
  table behind a switch so a release can be built with or without it; it must be settled
  before the first real release.

### Stage 1. Trim the branch

Remove what the design drops, before building on top of it.

- Web: the table merge (`dr-merge.ts`), the TypeScript ECSV writer, its fixture and schema
  mirror, the merging in `/api/dr/table`, the unused `/api/dr/file`, the "additional
  proprietary data" line and per-program downloads on the release page.
- Database and client: the `public` export partition and per-program partitions as reader
  products, the per-caller roster, `dr_public_programs` as an access notion.
- Keep: the Python ECSV writer and column declarations, the citation wording, the proprietary
  seed programs, field versioning, retirement, the page and docs tooling.

Exit: the release page shows a public-only release with prebuilt table downloads; a member
sees the same page as everyone else.

### Stage 2. The public projection

Compute, from a staged freeze, exactly what the public release contains.

- Public programs only (public at the freeze).
- The objects table under the evidence rule: the three cases, the grade mapping, "Impossible"
  kept, the evidence column, the corroborating spectrum, totals over public spectra only.
- The line-fit rule: a fit is included only when its redshift equals the published one.
- Counts and the JWST program list from public rows only.
- Guard tests for each case, driven by seed objects built for them (mixed objects in each of
  the three cases, a Tentative case 2, an "Impossible", a sign-off with no recorded set, an
  uninspected mixed object).

Exit: on the seed, the public tables match hand-computed expectations for every case.

### Stage 3. The sealed file tree

Build the release as files.

- **Data model:** extend the column declarations with a description, unit, null meaning and
  join keys for every column; name and version each data model (`msa-catalog/1`,
  `imaging-field/1`); generate the data-model documents; fail the build on an undocumented
  column. Fix the known table defects here (join-key names, line-flux units).
- **Tables** as FITS and ECSV; an imaging release gains a mosaics table and the small static
  file its browser will read.
- **Manifest** with release-relative path, direct URL, size and checksum of the bytes as
  delivered (fixing the compressed-mosaic checksum), plus `SHA256SUMS`.
- `release.json`, citation files, license, and a `download.sh` that needs only `curl`.
- **Byte pass:** public files into the public pool, proprietary files into the private pool;
  spectra stamped as today, mosaics not; multipart copy for files over 5 GB.
- Built into a staging prefix first; activation is stage 8.
- The first **golden fixture**: a tiny release of each data model, checked into the repository.

Exit: `campfire dr build` produces a complete tree for the seed release; an independent
script verifies every checksum and reads every table with astropy.

### Stage 4. Public access

- Storage access for the public pool: a signed-out redirect route in the web app, restricted
  to the public pool, in front of the existing download Worker.
- A public route group in the web app: `/releases`, `/releases/<tag>` and release docs
  rendered for signed-out visitors, with a lint rule that the group cannot import the
  signed-in database client.
- The landing page: downloads and citation above the write-up, license, retired and withdrawn
  states, successor link, errata.
- Search indexing and dataset metadata on release pages.

Exit: signed out, on the dev server, the release page loads and a table and a spectrum
download with `curl`.

### Stage 5. Index schemas

- The **loader**: release files into a `rel_*` schema for spectroscopy releases.
- The **snapshot schema** `snap_*`, created from staging, with membership rules keyed on a
  stable program identifier, and the internal full dump that can restore it.
- The registry table; read-only serving roles; write-rejecting triggers; grants for the
  public SQL reader, replacing its current views over the shared tables.
- The query package for `msa-catalog/1`, taking the schema name explicitly.
- A rebuild test: drop a release schema and rebuild it from the files.

Exit: SQL as the public reader against the seed release schema returns the public tables;
the snapshot schema returns the right rows for `viewer@` and `user@`.

### Stage 6. The browser

The largest stage.

- Define the data source interface and its capabilities; implement the live source over the
  existing queries.
- Convert the table, filters, object page, spectrum viewer and metadata pages to take a
  source, replacing the read-only conditionals.
- Release source and routes (`/releases/<tag>/browse/...`), snapshot source and routes
  (`/snapshots/<tag>/...`), the adapter for `msa-catalog/1`, and the static imaging browser.
- The version selector navigates between live, release and snapshot addresses; the member
  toggle goes to the snapshot.
- Snapshot downloads as per-reader exports.
- Tests: each source against the golden fixture; a test that nothing under the release routes
  can reach a live source.

Exit: on the dev server, a signed-out visitor browses the seed release; `user@` toggles to
the snapshot and sees the proprietary seed programs; `viewer@` does not.

### Stage 7. Remove the old read path

Only after stage 6 works.

- Web: the `?dr=` handling (middleware, release path list, header forwarding, link helpers,
  hooks) and the old `/api/dr` and `?dr=` API branches.
- Database: the `cat_*` views, the request hook, reader policies on the shared `dr_*` tables
  (now admin-only staging), and the release branches inside live queries, which return to
  reading live tables directly.
- Performance: compare query plans for the live catalog queries before and after on a
  production-size copy, since this changes every live read.

Exit: the live site behaves as before with the release machinery gone from its read path;
plans are no worse.

### Stage 8. Lifecycle

- The reduced states and the resumable publish sequence: reserve the DOI, build and check in
  staging, deposit, activate, seal, delete the staging rows.
- The deposit script (Zenodo sandbox first), and the manifest checksum recorded in the deposit.
- The publish gate; setting a DOI without withdrawing.
- Retirement with the guideline as a warning, counting snapshot references; the withdrawal
  page; purge cleaning up everything, including bundle files.
- A scheduled check of stored files against manifests.

Exit: a full local rehearsal from freeze to published, an interrupted publish resumed, a
retirement and a withdrawal, all visible on the dev server.

### Stage 9. The Python client

- Reading a public release with no account, directly from the files, keyed by data model and
  independent of the live mirror's local schema; reopening offline after an upgrade.
- Pulling a snapshot (authenticated export plus signed downloads).
- Citation including authors; a pinned install line; client version bump and the server's
  minimum version.
- Remove the per-program merge from the release store.

Exit: on a machine with no login, the client lists, downloads, verifies and opens the seed
release.

### Stage 10. Documentation and cleanup

- Replace `python/dr-format-v1.md` with the data-model documents and a short format contract.
- Update the public SQL documentation, the user docs, and the `AGENTS.md` rules (including
  "a new live feature is absent from releases unless added").
- Move remaining rationale into docstrings; delete the superseded design docs.

### Stage 11. Readiness rehearsal

The test from the design: one spectroscopy release with a mixed-program object and one
imaging field, first locally, then on production with a throwaway tag. An astronomer outside
the team follows the citation signed out. Then the first real release.

## 4. Sizes and dependencies

| Stage | Relative size | Depends on |
|---|---|---|
| 0 Checks | Small | Owner (license) |
| 1 Trim | Small | none |
| 2 Public projection | Medium | 1 |
| 3 File tree | Large | 2 |
| 4 Public access | Medium | 0, 3 |
| 5 Index schemas | Medium | 3 |
| 6 Browser | Large | 5 |
| 7 Remove old path | Medium, highest risk | 6 |
| 8 Lifecycle | Medium | 3, 4 |
| 9 Python client | Medium | 3, 4 |
| 10 Docs | Small | all |
| 11 Rehearsal | Small | all |

Stages 4, 5, 8 and 9 are largely independent of each other once stage 3 is done.

## 5. Risks and open points

- **Stage 7 changes every live read.** It is the one step that can regress the live site, and
  it runs on production at merge. It needs the plan comparison on production-size data.
- **Public downloads depend on the web app being up**, since it signs each URL. The landing
  page has the same dependency, and the DOI deposit holds the tables independently.
- **The large files have one copy, with no storage-level protection** against a mistaken
  delete by our own key. A second copy of the public spectra elsewhere (about 100 GB) is the
  remedy if wanted; it is tied to the deferred deposit question.
- **One branch, one merge.** Kept as requested. The branch will be large. Each stage boundary
  leaves it working, and the release pages are off in production, so merging at a stage
  boundary is possible if review size becomes a problem.
- **The HST branch.** If it merges first, this branch rebases over its rename of the shared
  frozen table, which then becomes a staging table. If this merges first, the HST branch drops
  its changes to frozen tables and adds the instrument to the `imaging-field` data model.
- **The NIRSpec pipeline overhaul** changes the spectroscopy tables. The first real release
  should follow it, or the overhaul becomes `msa-catalog/2`.
- **Seed coverage.** Every stage adds the seed cases it needs, so each state is visible
  locally.
- **Deferred by the owner:** whether public 1D spectra are deposited with the DOI.

## 6. Progress log

**Stage 1, done 2026-12-01 (bf38e2d2).** Per-program export files, the per-caller roster, the
web merge, the TypeScript ECSV writer and its mirror, and `/api/dr/file` are removed. The
release page, `/api/dr/table` and `/api/v1/dr/<tag>/files` give every reader the same files.
Not yet removed: the old `?dr=` browse still shows a member their proprietary frozen rows
(stages 6 and 7), and the Python client's merge code is still present but has nothing to merge
(stage 9).

**Stage 2, done 2026-12-01 (335a85e1, a8bacc17).** `dr_public_overrides` and
`dr_public_omitted_fits` compute the evidence rule from the staged freeze; the export applies
it. Guard: `check_dr_public_projection.sql`. The seed has one object per case. Choices made
while building it:

- **Line fits:** a fit is left out when its object's published redshift differs from the
  frozen one. Comparing the fit's own redshift to the published one would also have dropped
  ordinary stale fits of public-only objects.
- **A corroborated object** keeps its grade (revised 2026-12-01; first built as one grade
  lower), and its line fit is published as it is.
- **The automatic redshift** of a mixed object is recomputed over public spectra only when its
  anchor spectrum is proprietary.
- **A withheld object** is published with grade 0 and no inspection date or inspector.

Open from stage 2: the seed does not yet show an omitted line fit (no public line fit sits on
a seed object in a field that has proprietary targets); the guard covers it.

**Stage 0 checks, 2026-12-01.**

- **Sizes (production, read-only).** Public programs hold 81,822 published spectra by the
  spectra table (69 GB of FITS). The storage registry lists, for public programs, about
  299,000 release files and 99 GB: spectrum FITS 62 GB, spectrum JSON 21 GB, redshift-fit
  files 12 GB, 1D JSON 3 GB, line-fit FITS and JSON under 2 GB. (The registry counts 66,894
  spectrum FITS for public programs against 81,822 in the spectra table; the difference is
  not yet explained.) The FITS alone exceed Zenodo's default 50 GB and fit its one-time
  200 GB; everything needs packing into at most 100 archives.
- **Filter engine.** The predicate-tree engine returns matching IDs and can target any
  relation prefix. Fetching, sorting, paging and shaping the rows is done by the older
  paginated queries (`get_filtered_objects_paginated` and its spectra counterpart), which
  carry viewer scoping, lists, comments and unpublished rows. A release schema needs its own,
  much smaller row-fetch functions (objects page, spectra page, adjacent objects), written per
  data model in stage 5.

**Review of draft 3 (Codex), 2026-12-01.** Three defects in the stage 2 rule, all fixed:
the automatic redshift could be published with a value its named anchor does not carry; an
object could keep an inspection after the proprietary spectrum it rested on left it; and fit
eligibility compared object redshifts instead of the fit's own. A fourth is recorded as a
blocker for the first real release: the public SQL reader still reads the frozen staging
rows, bypassing the projection (stage 5 replaces its grants). The Antigravity review could
not be run headless. Inputs for stage 3 are listed in section 7.

**Data model review, round 1 (2026-12-01; `85a681a2`, `13b5e683`).** Column naming settled:
in every release table `_id` is a number and `_name` a name (`object_id` / `object_name`,
`spectrum_id` / `spectrum_name`, `target_name`, `match_id`, `redshift_auto_spectrum_id`).
Objects gain `filters` and `last_inspected_by` (the inspector's name); `needs_review`,
`version` and `line_fits.object_version` are left out, and the freeze refuses while an
object with a public spectrum needs review (11 in production on 2026-12-01). On the live
side `objects.last_inspected_by` is now the name and `last_inspected_by_uuid` the account,
both stamped by a trigger; `scripts/backfill_inspector_names.py` must run once after the
deploy. Owner's review of the descriptions stopped at `spectra.target_id`; the rest of the
spectra, line_fits, lines, photometry and files descriptions are still unreviewed.

**Data model review, round 2 (2026-12-01; `51d4a14e`).** The owner finished the review. The
spectra and line-fit descriptions take the reviewed wording. A bitmask's bits are listed under
the table in the data-model document instead of in the column description; `dq_flags` now
declares its bits; a test holds both bit lists to the client's flag enums.

**Stage 3, in progress (2026-12-01).**

- **Done (`1f956683`):** each table as FITS beside its ECSV (`dr_fits.py`); the files table is
  the reader's file list (`path`, `url`, `size_bytes`, `sha256` first, then product, spectrum,
  program, field, component, science hash, `stamped`); `download.sh` needs only curl and a
  sha256 tool, reads that list, verifies, resumes and takes a subset; `LICENSE.txt`
  (CC BY 4.0 by reference; photometry excluded), `SHA256SUMS` over the bundle's own files,
  `docs/data-model.json`, and `license` / `data_model` / `files` in `release.json`.
- **Done (`2cffedf6`):** the byte pass records `delivered_hash` / `delivered_size_bytes` on the
  manifest row (the stored `.gz` of a mosaic, the stamped copy of a FITS), so every file in
  the list has a checksum that verifies the download.
- **Byte-backed rehearsal, passed locally:** scratch scripts (`rehearsal.sh`,
  `byte_rehearsal.py`, `verify_tree.py` in the session scratchpad) put small real files behind
  every seed member, run the real byte pass (163 stamped, 519 copied), rebuild exports and
  bundles, serve the bucket over local HTTP, download both releases with `download.sh`
  (556 + 11 files) and verify every checksum and both table formats with astropy alone.
  Not yet a checked-in fixture.
- **Done (`mosaics` commit after `2cffedf6`):** an imaging release has a `mosaics` table, one
  row per mosaic with the path of each image, built from the file list (a mosaic's manifest
  export row carries tile, filter, pixel scale, extension and epoch). Facility, instrument and
  footprint columns and the `mosaic_inputs` table are not built.
- **Done (`710b40ee` and the commit after):** a server-side copy over 5 GB is a multipart
  upload of range copies bound to the verified ETag (tested against the fake S3 only, not
  against OSN); `scripts/verify_release_tree.py` is the independent check of a downloaded
  tree (standard library and astropy); an imaging release has `mosaic_inputs`, one row per
  exposure of each mosaic, read at bundle time from the release's copy of each mosaic
  manifest file.
- **URLs:** `<download base>/<key in the public pool>`, base `https://download.campfire-jwst.org`
  (`CAMPFIRE_DR_DOWNLOAD_BASE` overrides).
- **Done (pool commit, 2026-12-01; the owner confirmed the layout):** the archive has a public
  pool `public/<sha256>/<relpath>` beside `archive/`. `dr_member_pool` decides per member
  (a program public at the freeze, or a file with no program, i.e. imaging);
  `dr_bytes_pending` names the pool, the byte pass writes there, and `dr_bytes_mark` refuses
  a proprietary file under `public/` and a public file anywhere else. A file archived while
  proprietary is copied into `public/` byte for byte when it is public (a stamped FITS keeps
  its stamp); a proprietary member never points at a public copy (changed 2026-12-06: it gets
  its own copy under `archive/`). Registry rows keep
  `root = 'archive'`, so references and collection work unchanged. The file list gives an
  address only to a key under `public/`. Rehearsal: 567 files under `public/`, 115 under
  `archive/`, a proprietary key refused by a server that serves only `public/`.
- **Stage 3 exit met (2026-12-01).** Left over, not blocking: facility / instrument /
  footprint and pipeline-version columns of `mosaics`; program and observation metadata
  frozen with the release (the bundle reads them live).

**Stage 4, built locally (2026-12-01).**

- **Files signed out, with no OSN change:** `download.campfire-jwst.org/public/<sha256>/<relpath>`
  (the Worker, a new route answering only keys of that shape) redirects to the portal's
  `/api/dr/file/<key>`, which answers only a well-formed `public/` key and redirects to a
  one-hour presigned OSN link. The Worker holds no storage credentials and fetches nothing.
  If OSN later allows anonymous reads of `public/`, only the Worker's redirect target changes.
- **Pages signed out:** `NEXT_PUBLIC_DR_PAGES=public` (new mode). A signed-out visitor reads
  through the service client, scoped in code to published and retired releases and to what
  every reader sees (`ReleaseViewer.publicOnly`, `getReadableRelease`). No table is granted
  to the anon role. Chosen over a separate public route group: the same pages serve both, so
  the planned lint rule (the group cannot import the signed-in client) was not added.
- **Landing page:** downloads and citation above the write-up; CC BY 4.0 link; schema.org
  Dataset JSON-LD, canonical URL and `index, follow` for a published release (the rest of
  the portal stays `noindex`); the browse button is hidden signed out until stage 6.
- **Checked on the dev server, signed out:** list and release pages 200; table and bundle
  redirect; an unpublished release, a private-pool key, a live key and a malformed key 404;
  a whole release downloaded with `download.sh` through the portal route and verified.
- **To do at deploy, by the owner:** deploy the Worker (`wrangler deploy`, new
  `PUBLIC_FILE_ORIGIN` var); set `NEXT_PUBLIC_DR_PAGES=public` when the first release is
  ready. Not done: withdrawn-release tombstone, successor link, errata (stage 8).
- **Done (golden commit):** `python/tests/data/golden/<model>/`, a three-object spectroscopy
  release and a two-mosaic imaging release as unpacked bundles, built by the real builder from
  `inputs.json` (rows cut from the rehearsed seed releases); `test_golden_release.py` fails on
  any byte the builder no longer makes and checks the joins a reader makes.
- **Left in stage 3:** facility / instrument / footprint and
  pipeline-version columns of `mosaics`; program and observation metadata frozen with the
  release. `campfire dr release` already runs freeze, byte pass, export, page and bundle in
  one command. The deploy gate's retain-on-supersede copy still stops at 5 GB.

**Stage 4 follow-up, 2026-12-02 (`7150f723`).** Signed-out pages read as `anon` under the
database policies, not through the service client: `anon` is granted `dr_releases`, `dr_docs`,
`dr_nircam_images` and the program-less rows of `dr_manifest`. The frozen catalog tables stay
closed to `anon`.

**Stage 5, started 2026-12-02 (`8a86ce72`).**

- **Done: the release schema and its loader.** `rel_<tag>` per spectroscopy release, created
  by `dr_index_begin` / `load` / `seal` / `drop` and filled by `campfire/dr_index.py` from the
  bundle alone (`campfire dr index`; `dr release` and `dr bundle` call it). Sealed: write
  triggers, owner `campfire_release_owner` (no login), SELECT to `anon`, `authenticated`,
  `service_role`, `campfire_reader`. Registry: `dr_index_schemas` (admin) and the public view
  `public.releases`. A purge drops the schema.
- **Done: the rebuild test.** `test_dr_index.py` loads the golden release into a local
  database, reads it as the reader, drops the schema and rebuilds the same rows.
- **Done: the public SQL reader moved.** Its grants on the frozen catalog tables and
  `reader.dr_objects` are gone; it reads `rel_*` schemas and the registry rows.
  `supabase/reader-role.md` rewritten.
- **Choices made:** the schema name comes from the tag (`nirspec-v1.0` gives
  `rel_nirspec_v1_0`), not from collection and version; list columns are `text[]`; dates stay
  text as in the files; a rebuilt bundle with unchanged tables keeps its index.
- **Done: the snapshot schema (`f1b4d2eb`).** `snap_<tag>`, copied from the frozen rows by
  `dr_snapshot_build` (ten tables with live names, no `tag`), sealed, SELECT to `authenticated`
  and `service_role`, one policy per table: the live read rule, evaluated at the request. Its
  dump (`dr/<tag>/snapshot/`, JSON Lines per table, `dump.json` at a fixed key) and restore
  (`campfire dr snapshot --restore`). Guard `check_dr_snapshot.sql`: each seed account reads in
  the snapshot what the frozen tables' policies show it.
- **Done: the query package (`b57d1b87`).** `release_query(tag,
  table, tree, sort, direction, limit, after, count)`: the live predicate tree compiled against
  the release schema's own columns, keyset-paged, callable by `anon`. Joins per data model in
  `release_query_correlations`. Guard `check_release_query.sql`.
- **Stage 5 exit met:** SQL as the public reader against `rel_dr_seed` returns the public
  tables; `snap_dr_seed` returns 163 spectra to `user@` and 138 to `viewer@`.
- **Left for stage 6:** the snapshot has no query function yet (its objects table carries
  member aggregates over every program, so it needs the per-viewer recompute, not
  `release_query`); distinct-value lists for filter menus; program and observation tables
  inside the public release.
- **To do at deploy, by the owner:** nothing new by hand: the role migration creates
  `campfire_release_owner`. `campfire dr index TAG` after the first real bundle.

**Stage 6, 2026-12-02 (`a931316f` and the commit after it).**

- **Done: the source of a page is its address.** `/nirspec` is the live catalog,
  `/releases/<tag>/browse` a release, `/snapshots/<tag>` its snapshot (`web/lib/sources`).
  Components ask the source for capabilities, links and reads; only the live catalog can be
  edited. The read hooks fetch the live route's path, which a release or snapshot serves
  under `/api/catalog/<kind>/<tag>/` in the live route's response shape.
- **Done: the server side.** `web/lib/server/sources`: a reader over `release_query` /
  `snapshot_query` and their summaries, an adapter for `spectroscopy/1` (release) and one for
  `workspace/1` (snapshot). The portal's filter tree is translated to the release's tables
  and columns; what a release cannot answer (lists, comments, review state, a band's S/N) is
  refused with a sentence.
- **Done: the pages.** List (objects and spectra views, filters, sort, numbered pages), object
  page with the spectrum viewer, emission lines, SED and nearby objects, the program and
  observation pages. Left out as decided: the map. The object page's cutout is the live map's
  and needs an account.
- **Done: imaging.** `/releases/<tag>/browse` of an imaging release is a static table of its
  mosaics with a link per image.
- **Done: version selector and member toggle.** The selector moves between addresses, keeping
  the object or program and the filters. A signed-in viewer of a release with a snapshot gets
  "Public | All programs".
- **Done: per-reader export.** The filtered list as CSV from either source
  (`/api/catalog/.../export`); a snapshot's holds the rows that account may read. Single FITS
  files download from both.
- **Done: database.** `dr_schema_query` (shared), `release_query` with an offset,
  `snapshot_query` (SECURITY INVOKER), `release_summary` / `snapshot_summary`,
  `public.releases.has_snapshot`. A snapshot's filterable columns are the live whitelist's.
- **Done: programs and observations tables in the release.** `spectroscopy/1` gains
  `programs` and `observations` (built by `dr_draft.program_tables` from the records of the
  release's public spectra), so a public program page shows name, PI, cycle and JWST numbers.
- **Done: tests.** Adapters against the golden release and a small snapshot; the filter
  translation; hooks held to the source's routes; an import walk proving no release or
  snapshot server code reaches a live catalog reader; guards for the new functions.
- **Stage 6 exit met on the dev server:** a signed-out visitor browses `DR-seed`, filters by
  program and plots a spectrum; `user@` switches to the snapshot and sees C3PO and SPURS (10
  objects, 163 spectra); `viewer@` sees none of them (138 spectra). The mixed object
  J001402.86-302218.7 shows 4 spectra to `user@` in the snapshot and 1 in the release.
- **Choices made:** addresses use the tag; object pages are addressed by object name; the
  same page components serve all three sources; `?dr=` keeps working until stage 7.
- **Not done, for later stages or a decision:**
  - A signed-out visitor gets no cutout image (the cutout route needs an account and looks
    the object up in the live catalog). A public cutout needs a decision on which imagery is
    public.
  - Previous / next on a release object page works within the list page it was opened from,
    not across pages.
  - The release's table columns for a line's S/N and a band's magnitude are not shown.
  - Bulk FITS download of a filtered list from a release or snapshot (single files and the
    CSV work; a release's whole file list is in its bundle).
  - The snapshot's program and observation records are today's, not frozen.

**Stage 6, second pass after the owner's review, 2026-12-02.** The owner asked for feature
parity between the release browsers and the live one, public cutouts and slit overlays, the
written page before the downloads, and the toggle worded "Include proprietary data".

- **Imaging:** the release browser is the field page itself (`/releases/<tag>/browse/mosaics`),
  loaded from the release's own rows, with direct links and a no-account download script.
  `anon` reads `dr_fields` of a published release.
- **Cutouts and overlays:** the cutout route answers a position without an account. A release
  carries a `shutters` table (bundle-time, like programs and observations) and draws its own
  overlay and region file.
- **Parity added:** previous / next across the whole list (`release_neighbors` /
  `snapshot_neighbors`), the Line S/N and band magnitude columns, the filter modal's running
  count, zipped FITS for an object and for a filtered list, CSV.
- **Still different from live:** sorting by a line's S/N or a band's magnitude; the P(z) panel
  (the P(z) file is not a release member); "copy as SQL"; a snapshot's shutters and program
  records are today's. The programs, observations and shutters tables are read at bundle
  time, not frozen: fold into the freeze in stage 8.

**Stage 6, third pass, 2026-12-02.** Sorting by a line's S/N or a band's magnitude works on
release and snapshot lists (`dr_schema_sort_sql`: a sort by a related table's value, offset
paging only). A snapshot page draws only the shutters of the members shown on it. P(z) is
not released as files: `spectroscopy/1` gains `photometry_pz` (curve and best-fit template per
match, resampled to at most 256 and 400 points, lists of numbers) and `photometry_bands` (the
wavelength of each band), both built at bundle time. The release object page's Photometry
section (SED, template, P(z)) reads them; it showed nothing before, because the wide
photometry table has no wavelengths. Measured on production (read-only): 13,169 matches have
a P(z) today (EGS, GOODS-N, GOODS-S); files hold 1,751 to 2,001 curve points and 2,417 to
11,237 template points. At about 7 kB per row in ECSV and 13 kB in FITS, the table is about
90 MB and 170 MB for all of them. COSMOS has 12,505 P(z) files registered but its matches say
`has_pz = false`: a data inconsistency to look at.

## 7. Stage 3 inputs from the review

To decide or adopt before building stage 3:

1. **Stable addresses.** `release.json` at a permanent address; the manifest carries stable
   unsigned URLs that redirect, since a signed URL expires.
2. **Checksum chain.** The manifest hashes the payload files; `SHA256SUMS` also hashes the
   manifest; the DOI deposit anchors the manifest's hash.
3. **`download.sh`** supports a subset, follows redirects, fails on HTTP errors and resumes.
4. **Mosaics** are saved as the delivered `.fits.gz` so the published checksum verifies the
   file on disk.
5. **Eligibility and ownership per file.** An omitted line fit of a public program belongs to
   the private pool. Release and snapshot references must outlive the staging rows, since
   garbage collection and stamp reuse read the manifest today.
6. **A machine-readable contract per data model** inside the tree: required and optional
   tables, row grain, keys, nulls, flags, units, product roles, FITS extensions. Program and
   observation metadata are frozen in the same transaction (the bundle reads them live today).
7. **Imaging tables:** one `mosaics` row per mosaic (facility, instrument, filter, tile,
   epoch, pixel scale, footprint) and a `mosaic_inputs` table of contributing exposures.
8. **IFU:** a cube may cover several objects; extracted spectra link back to it.
9. **Line fits as a long table** (one row per fit and line) instead of the wide table whose
   columns depend on the lines present. **Decided and built 2026-12-01:** `line_fits` has one
   row per fit and a new `lines` table one row per fit and line, joined on `spectrum_id`.
10. **A byte-backed rehearsal at the start of stage 3:** the seed has ledger rows but no
    downloadable bytes; start with a mixed object with a withheld fit and a small compressed
    mosaic, served over local HTTP.

**Stage 2 replaced, 2026-12-01.** The owner decided against changing what the database stores
for the public release. A release now publishes each object's redshift and grade as frozen and
adds `redshift_source` (a release spectrum's name, `manual`, or `external`). The withholding,
regrading, recomputation and line-fit omission are removed (`dr_public_overrides`,
`dr_public_omitted_fits`, the `redshift_evidence` columns); `dr_object_redshift_source`
replaces them, with the guard `check_dr_redshift_source.sql`. The sign-off trigger now stamps
only the spectra the signing-off user can access. The Codex finding about the public SQL reader
bypassing the projection no longer applies to redshifts; the reader's view still needs to
leave out proprietary program names and sign-off IDs (stage 5).

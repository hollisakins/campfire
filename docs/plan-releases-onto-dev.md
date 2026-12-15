# Plan: bringing the release branch onto `dev`

Written 2026-12-05. Temporary, like everything in `docs/`. It covers the merge of
`origin/dev` into `feat/field-releases` and the design changes that come with it. The
remaining stages of `plan-public-releases-and-snapshots.md` (7 to 11) follow afterwards and
are only adjusted here.

Nothing in this plan has been started. An earlier attempt at the merge was undone.

## 1. Where things stand

- The branch: 65 commits, +39k lines, local only, 117 commits behind `dev`. Stages 1 to 6 of
  the release plan are built.
- `dev` since the fork point (Nov 30): the instrument-agnostic imaging overhaul and MIRI,
  page-first catalog queries and tree-only selection, retired programs hidden, pointings per
  visit, epoch aliases, program renames, the `dev` / staging / release-PR workflow, the
  client on PyPI as `campfire-jwst` with an API floor of 1.0.0.
- A trial merge gives 37 conflicted files: 19 mechanical, 10 moderate, 8 structural. Seven
  database functions changed on both sides; each takes dev's body plus a small branch delta.
- The spectroscopy half of the branch (data model, projection, file tree, release and
  snapshot schemas, browsers) is not restructured by dev. The imaging half is.

## 2. Decisions taken

| Decision | By |
|---|---|
| A field release covers every instrument of the field; tag stays `<field>-<version>` | owner |
| `dr_releases.scope` is `nirspec` or `imaging` (was `nircam`) | owner |
| One merge of `dev` into the branch, not a rebase; the branch's 23 migrations are dropped and regenerated on top of dev | owner agreed |
| `extraction-v2` lands after the first NIRSpec release and becomes `spectroscopy/2` | owner |
| The jwst 3.0.0 re-reduction does not block | owner |

## 3. Design changes

### 3.1 Imaging release: scope, freeze, version

- **The server expands the field.** The client sends `imaging/<field>`;
  `dr_parse_components` expands it to `<instrument>/<field>` for every instrument with
  published mosaics, and the release stores the expanded list. An explicit instrument list is
  refused unless it is the full set, so no client can cut a partial release.
- **One version per field**, shared by its instruments. The unique index
  `(scope, field, version_label)` is unchanged.
- **Drafts.** An instrument with published mosaics and newer drafts is frozen as published
  (dev's rule). An instrument with drafts only: see open decision A.
- **Leases.** Dev deploys a field's instruments one after another under one field lease, and
  the freeze refuses while any lease is live. No change needed.
- **Major version.** A change of pixel grid or alignment catalog in any instrument is a major
  version of the field, since the version is the field's. The rule is evaluated per
  instrument.
- **Retire** gives up every instrument's mosaics and exposure maps; the product list is
  derived from the vocabulary, not a literal.
- **Provenance** per component reads `deployments.instrument`.

### 3.2 Changelog: "only MIRI changed"

- The comparison with the previous release is grouped by component and prints a line per
  instrument, including "NIRCam: unchanged (N files)". The per-instrument summary is stored
  in the release's counts so the release page can state it in one line.
- Release notes are seeded per instrument from `deployments.changelog` (a deployment is
  already one instrument on dev). `campfire deploy --field F --changelog` passes the text to
  each instrument's deployment, or takes one per instrument.
- Unchanged detection is the content hash. An unchanged file resolves to the same object in
  the pool, so a release in which only MIRI changed copies no NIRCam bytes.
- **Trap:** a mosaic manifest's bytes change on every rebuild (its timestamp). The verdict
  "changed" must come from the mosaics, with manifests compared on their content without the
  timestamp or left out of the verdict.

### 3.3 Imaging data model (unpublished, so free to change)

- `instrument` in `mosaics`, `mosaic_inputs` and `files`, and in the keys of the first two.
- Mosaics are the product types ending `_mosaic`, not the literal `nircam_mosaic`.
- **Epoch aliases (#732).** An epoch identical to the full mosaic is a second `mosaics` row on
  the same stored file. The release keeps both rows, one `files` row, and the alias's own
  `mosaic_inputs`. The branch builds `mosaics` from the file list today, which would lose the
  alias: it must read the frozen mosaic rows. The golden release gets an alias case.
- Reduction docs frozen with the release: one per instrument present.
- Label "COSMOS imaging: Release v1.3"; the citation lists software per instrument and names
  the package `campfire-jwst`.
- JWST-specific column names: see open decision D.

### 3.4 Pipeline and layout

- **A plain merge breaks MIRI combine.** MIRI runs NIRCam's align and combine, so the
  branch's config check would ask a MIRI status object for NIRCam keys and raise, and would
  refuse MIRI exposures for having no hash cards. This must be handled in the merge whatever
  is decided in open decision C.
- Shared code (`imaging/manifest.py`, `imaging/flags.py`, `common/cfp.py`) takes manifest
  schema 2, the exposure identity, the hash cards, with the key set passed in. The table of
  hashed steps is per instrument.
- The manifest gains a top-level `instrument`. Its per-input keys (`program`, `cal_ver`,
  `crds_ctx`) stay, defined generally (reference context null when there is none), so HST
  and Roman need no schema 3.
- **Product kinds.** Manifests and alignment catalogs get their own kind, not `mosaics`:
  otherwise dev's derived lists make them mirrored finals and drop the alignment catalog
  under `--tile`. They are pulled with mosaics; the manifest narrows by tile, the catalog
  never does.
- **MIRI members.** Register `miri_mosaic_manifest` and `miri_align_catalog` (layout, the
  `storage_objects` check, `dr_field_product_types()`, retain-on-supersede, both mirrors), so
  a MIRI component has `mosaic_inputs` rows and its files are protected between freeze and
  archive. One alignment-catalog product per instrument; identical bytes de-duplicate in the
  pool.
- Deploy: the manifest send rule, manifest and catalog discovery and catalog supersede move
  onto dev's per-instrument profile. An alias manifest pairs with the full mosaic's keys;
  that needs a test.
- No science output changes. Entries go under `## Unreleased` in `pipeline/CHANGELOG.md`.

### 3.5 Database

- The seven functions changed on both sides: dev's body, plus the branch's needs-review
  refusal, inspector columns, public counts, authors seed, retired state, index drop. The CSV
  export pair selects the inspector's name directly and drops dev's join on the old column.
- Old table names (`dr_nircam_images` and others) in branch-added functions, policies, grants,
  fixtures and seven guards are renamed; `dr_export_rows` carries `instrument`.
- **Migrations, four files dated after dev's newest:**
  1. the release owner role (hand-written);
  2. the inspector column rename (hand-written);
  3. one generated migration for everything else, hand-edited so the three widened checks on
     `storage_objects` and `dr_manifest` are added NOT VALID, with the scope backfill
     appended and every generated GRANT / REVOKE read;
  4. the three VALIDATEs.
  This also fixes a defect in the branch's current migrations: one re-adds a check on
  `storage_objects` validated in the same transaction, which would scan the table under an
  exclusive lock.
- Inspector names are filled by the existing script after deploy, not in a migration.
- Verification: local reset and all guards; the four files applied to a database at dev's
  head with production-shaped data, validates timed; then staging at merge.

### 3.6 Spectroscopy browser

- Both release adapters switch to dev's `selectionNodes`, so a line or band filter selects
  the same objects in a release as live. Unknown until tried: whether `release_query`
  compiles the negated exists form over `lines` and `photometry`.
- Re-check on release and snapshot lists: "grating: none of", and the program-filtered CSV.
- Plot zoom arrives through the shared components.
- Retired programs stay listed in a release that contains them.
- A program renamed on live after a release: the version selector's jump from the release's
  program page to live must not 404.
- Pointings on a release's observation page: see open decision E.

### 3.7 Client and workflow

- Take dev's version (0.8.0) and API floor (1.0.0). Entries under `## Unreleased` in
  `python/CHANGELOG.md`; versions are written only by the release script.
- The bundle's install line becomes `pip install campfire-jwst==X.Y.Z`, with X.Y.Z fixed per
  data model (the first client that reads it), so golden bundles do not change at each client
  release.
- The PR targets `dev`. One PR, as before. Release pages stay off in staging and production
  until the owner sets the build variable.
- Staging can rehearse the migrations on production data, a freeze (run inline, its cron is
  off), the snapshot schema, the query functions and plan comparisons. It cannot rehearse the
  byte pass or bundle upload (read-only storage key), and its database is replaced nightly.

### 3.8 Seed

- A MIRI deployment, two mosaics and their registry rows on one seeded field.
- A seeded field release with both instruments, and a second version in which only MIRI
  changed, so the multi-instrument release page and its changelog line are visible locally.
- An epoch-alias mosaic in a seeded release.
- `generate_seed.py` is merged by hand and `seed.sql` regenerated, never hand-merged.

## 4. Order of work

Each step ends with its tests passing; commits are local, per step.

1. **Merge, mechanical.** Start the merge; resolve the 19 mechanical and 10 moderate files;
   take dev's renames everywhere. Not yet buildable.
2. **Pipeline and layout** (3.4): shared modules, key sets, product kinds, MIRI members,
   mirrors regenerated. Pipeline and layout tests.
3. **Database** (3.1, 3.5): schema files, guards, seed generator; local reset; the four
   migrations generated last. All guards.
4. **Python release code** (3.1 to 3.3, 3.7): scope, expansion, comparison per instrument,
   data model, bundle, draft, citation, deploy profile. Golden trees regenerated. Python
   suite.
5. **Web** (3.3, 3.6): field page release view on dev's multi-instrument page, imaging
   source, release pages, adapters. Typecheck, tests, build.
6. **Seed and browser check** (3.8): rebuild the local releases; check each page signed out,
   as `user@` and as `viewer@`.
7. **Commit the merge**, then the migration check against production-shaped data.

Estimate: 6 to 9 working days. The first report's 5 to 7 did not include MIRI members and
hashes, the alias rule, the per-instrument changelog or the selection change.

Afterwards, unchanged in order: stage 7 (now larger: dev's page-first functions read the
`cat_*` views in more places; plans compared on staging), then 8 to 11.

## 5. Unknowns the merge will settle

- What the alignment record holds for a MIRI filter that borrows another filter's solution,
  and whether the alignment catalog copy is written into MIRI's products directory.
- Whether the widened `storage_objects` product-type check merges textually, and what the
  generator emits for the view drops around dev's renames.
- Whether dev's MIRI case in `check_dr_freeze` freezes a set the one-field rule refuses.
- Whether the seed's omitted-line-fit case survives dev's line-fit scope trigger.
- Whether any of the branch's 18 test files that set `CAMPFIRE_ROOT` conflicts with dev's
  per-test fixture.
- Whether dev's field summary shape can be rebuilt from frozen rows alone
  (`dr_fields.instrument_coverage` suggests so).
- Not inspected on dev: #745, #747, #749.

## 6. Upstream still moving

- #769 (MIRI exposure maps) touches two files that conflict and adds products to the same
  lists as 3.4. Easiest if it merges to `dev` before this merge starts.
- #772 (Roman) is pipeline and layout only; it regenerates the layout mirrors.
- `hst-feasibility` is mostly superseded by dev; nothing here depends on it.

## 7. Decisions

Answered by the owner, 2026-12-05:

- **A. An instrument with drafts only** (never published) is left out of the release, with a
  warning before the freeze.
- **B. Schema-2 manifests are required** for a field's first release: readiness refuses a
  field whose manifests are schema 1, so each field is re-combined first.
- **C. MIRI gets config hashes, and the hash system is generalized**, not copied. On dev the
  shared pieces (manifest, flags, drizzle, background) are in `imaging/`, but the align and
  combine entry points are still `nircam.orchestrate.run_align` / `run_combine`, which MIRI
  calls with its own field and config; they take no instrument. So the hash system takes the
  instrument's key set, its table of hashed steps and its config section as inputs, and the
  combine check reads them from the field it is given. NIRCam and MIRI each supply a table;
  nothing in the shared code names an instrument.
- **D. `mosaic_inputs` columns are renamed:** `jwst_program_id` to `program_id`,
  `crds_context` to `calibration_context`, `cal_ver` to `calibration_software_version`;
  `mosaics` gains `telescope`.

- **E. Pointings: yes.** A `pointings` table in `spectroscopy/1`, as a step after the merge and
  before the first release.
- **#769 (MIRI exposure maps) merged to `dev`** on 2026-12-06 (`bf03c8f9`), so the merge takes
  it in. Its Codex review left one finding for this work: the PR adds MIRI exposure maps and
  layouts to release membership (`dr_field_product_types()`) with no guard. In step 3,
  `check_dr_freeze.sql` gets MIRI fixtures asserting those products freeze under the MIRI
  component and are left out for an unpublished deployment, and the field-query guards cover
  the MIRI layout fallback.
- **Merge go-ahead given** 2026-12-05.

Original wording of E:

- **E. Pointings in `spectroscopy/1`:** add a `pointings` table so a release's observation
  page shows what live shows? Recommended: yes, before the first release; it can follow the
  merge.

## 8. Progress

**2026-12-05, merge committed locally (`07b950f4`), not pushed.** Steps 1 to 5 and the seed of
step 6 are done.

- Tests on the merged tree: SQL guards 58 of 58; schema files and migrations agree; Python
  1,618 passed, 2 skipped; web 916 passed, typecheck clean; layout conformance passes;
  pipeline 1,091 passed, 24 failed. The 24 are background-subtraction tests whose code and
  tests are identical to dev's: the installed photutils 3.0.0 breaks them, on dev too.
- Migrations: `release_owner_role`, `inspector_uuid_rename`, `releases_public` (generated,
  hand-edited as planned), `releases_public_validate`.
- Added beyond the plan: `dr_set_changes` (records the per-instrument comparison);
  guard `check_dr_field_release.sql`; the seed's field has NIRCam and MIRI and three
  releases, the third with only MIRI changed.
- Deviation: `seed.sql` was edited to match the generator's updated release fixture, not
  regenerated. The generator reads `mosaics` from production, which has that table only once
  dev is released.
- Unknowns settled: a borrowed MIRI filter's manifest now records the donor's catalogs; the
  alias manifest lists its own files; dev's guards that freeze one instrument of a field now
  call the freeze job directly, and the enqueue's refusal is tested beside them; the
  omitted-line-fit seed case and the `CAMPFIRE_ROOT` fixture needed no change.

**Checked on the dev server, signed out:** the release list (a field release reads "NIRCam +
MIRI"), the three field release pages (v0.3: "NIRCam unchanged · MIRI updated").

**Not done yet:**
- Browser check of the client-rendered pages: the mosaics browser of a two-instrument
  release, the live field page, the spectroscopy release and snapshot browsers with the new
  selection form (needs the local bundle and index rebuilt; the scratch tooling for both was
  cleared), each as signed out, `user@` and `viewer@`.
- `npm run build` and the bundle budget.
- The four migrations applied to a database at dev's head with production-shaped data.
- The MIRI reduction doc: there is none under `web/lib/docs/content/reduction/`, so a MIRI
  component freezes no reduction page.
- A component the previous release had and the new one lacks is printed as changed but not
  stored (`dr_set_changes` takes current components only).
- The release page offers no download of the imaging tables outside the bundle (predates
  the merge).
- Pointings table (decision E).

**2026-12-06, after the merge (`98f4eb2b`, `810b72b1`, `16e59749`; local, not pushed).**

- Browser check done, signed out and as `user@` / `viewer@`: all pages pass.
- Old-style filter links (`?gratings=PRISM`) hung on the live list (dev has the same code):
  fixed by writing the address to the history entry.
- `/api/v1/dr/<tag>/files` answers with no key where the release pages are public.
- Seed: the MIRI epoch alias has its own manifest; `mosaic_inputs` lists its exposures.
- `npm run build` and the bundle budget pass (61 routes within budget).
- Pointings table (decision E) built: `pointings` in `spectroscopy/1`, `release_summary`,
  web adapter. The generated migration was regenerated (`20261206182718_releases_public`).

**Still open:**
- The migrations on production-shaped data: happens on staging when the branch merges to
  `dev` (owner's call when).
- MIRI reduction doc: the MIRI session writes it; no MIRI release is planned soon.
- A dropped instrument is not recorded by `dr_set_changes`.
- Later, wanted by the owner: the imaging tables outside the bundle, and the individual
  exposures behind a mosaic (`mosaic_inputs`) reachable through the API with their files.
- Stages 7 to 11 of the release plan.

**2026-12-06, stage 7 done locally (`b63ddbbf`, not pushed).** The old read path is removed:
`?dr=` on pages, the release header, the request hook, the 10 `cat_*` views, the release
branches in 33 functions; the frozen spectroscopy tables are admin-only. The bearer file
routes (`storage/presign`, `storage/download`) keep `dr`. Live functions return the same
results as before for the three seed users (273 calls compared).

Left for staging (merge to `dev`): query plans of the live catalog queries before and after
on production-sized data; the deploy window (migrations apply before the image swap, so the
old image briefly reads dropped views, and would after an image rollback).

Possibly unused now, not dropped: `dr_filter_options`, the `(tag, ...)` indexes on
`dr_spectra` / `dr_targets` / `dr_objects`.

**2026-12-06, before the PR.** `dev` merged again (`65475b22`: Roman WFI, tag-editing API,
migration-order check); Roman has its own hashed-step table. The local rehearsal is a script
(`scripts/dr_rehearsal/`). A three-way review (database, web, Python and pipeline) found six
defects, fixed in `69c6a627`. Migrations as they go to `dev`: `20261206200200_release_owner_role`,
`20261206200400_dr_request_hook_off`, `20261206204939_releases_public` (generated; the
inspector column rename is folded into its top), `20261206204940_releases_public_validate`.
What remains is in "Resume here" at the top of `plan-public-releases-and-snapshots.md`.

# supabase/ — database schema

The commands (start the native stack, generate a migration, run the guards,
regenerate the seed) are in `README.md`. This file holds the rules.

## Source of truth

- **`supabase/schemas/` defines the whole database**: tables, functions,
  triggers, views, indexes, policies, in that file order (`schema_paths` in
  `config.toml`), then `catalog.sql`, which `scripts/sync_model.py` generates
  from `model/model.json` (never edit it by hand). Read the schema files, never
  the migrations, to learn the current definition of anything.
- **Migrations are the deployment mechanism.** Generate them from the schema
  files with pg-delta (`supabase db schema declarative sync -f <name> --no-apply`)
  and commit both together. `ops/scripts/deploy-dev.sh` applies them to staging
  (a nightly copy of production's database) when the PR merges to `dev`, and
  `ops/scripts/deploy.sh` to production when the release reaches `main`.
- **Generate a branch's migrations last**, just before the PR merges: merge
  `dev`, delete the branch's generated migrations and regenerate them from the
  merged schema files (re-stamp hand-written ones). Each must sort after the
  newest migration on `dev` (CI checks; `db push` refuses an older one), and a
  regenerated function body then carries every merged change instead of
  reverting another branch's.
- Every new migration starts with exactly these two lines (CI checks the first two
  non-comment lines):
  ```sql
  SET lock_timeout = '5s';
  SET statement_timeout = '60s';
  ```
- **Never edit an applied migration.** Fix forward with a new one.
- **No bulk backfills in migrations** over `spectra`, `objects` or
  `storage_objects`. A backfill is a resumable script under `scripts/`
  (template: `scripts/backfill_zfit_scalars.py`). The rule is about rewriting
  those tables. Filling a new derived table that readers depend on from the
  moment it exists (`object_program_aggregates`) is done in the migration that
  creates it, so no reader sees it empty.
- Not declarative (write a plain migration under `supabase/migrations/`): casts,
  operators, text-search objects, DML, role settings (`roles.sql` holds the
  local copy), comments on a view's columns (for `catalog.sql`,
  `python scripts/sync_model.py --column-comments` prints the migration), and
  **renames**. pg-delta turns a rename
  into DROP + CREATE, so rename with a hand-written `ALTER … RENAME` migration,
  then generate a second migration for the function bodies and comments that change with it.
- A CHECK widened on a large table (`storage_objects`, `dr_manifest`) is
  hand-edited in the generated migration to `NOT VALID`, with its
  `VALIDATE CONSTRAINT` in a second migration file. A migration is one
  transaction, so a VALIDATE in the same file scans while the table is still
  locked.
- Read generated migrations before committing: pg-delta may emit `GRANT` / `REVOKE`
  lines from default privileges that you did not write.
- If a migration adds, removes or renames a seeded column or table, regenerate
  `seed.sql` (`scripts/generate_seed.py`, then `scripts/check_seed_privacy.py`).
  `seed_admin_fixtures.sql` is hand-maintained and builds on the rows `seed.sql` inserts.

- **Imaging tables carry an instrument.** `exposures` (the per-exposure review
  table) and `mosaics` (the mosaic index; frozen twin `dr_mosaics`) hold every imaging instrument, with `instrument` in the row
  identity; a field deployment has `deployments.instrument`. A query for one
  instrument's rows of a field filters on it. A new instrument's token goes
  into the instrument CHECKs and its product types into the `storage_objects`
  CHECK together with its layout.
## Catalog model version

`catalog_model_version()` is the version of the live catalog's tables, as
`(major, minor)`; `catalog.model_version` reports the same to a SQL query.
Both are generated from `catalog_version` in `model/model.json`. Clients
compare the major with the one they were written for (`GET /api/v1/version`
reports it; `begin_deploy_scope` refuses a writer that states another, or
states none). A change that renames or removes a catalog column or table, or
changes what one means or a key, raises the major in the model file, in the
same PR, and the client (`python/campfire/catalog_model.py`) moves with it;
one that only adds a column or a table raises the minor. Guards:
`check_catalog_model.sql`, `check_catalog_contract.sql`.

## Release schemas

The live catalog queries read the live tables only. There is no request
header, pre-request hook or view that swaps them for a release's rows: a
release is read from its own schema, as below. The frozen spectroscopy tables
(`dr_spectra`, `dr_objects`, ...) are the source of a release's exports, index
schema and snapshot, and are admin-only; the frozen rows a release page reads
directly (`dr_releases`, `dr_docs`, `dr_manifest`, `dr_mosaics`, `dr_fields`)
keep their reader policies. Guard: `check_no_release_read_path.sql`.

A published spectroscopy release has a schema of its own, `rel_<tag>`, created
by the `dr_index_*` functions from the release's files (`campfire dr index`).
These schemas are not in `supabase/schemas/` and never get a migration: each
keeps the columns of its day. They are sealed (a trigger rejects writes, the
owner is `campfire_release_owner`, a role without login) and granted SELECT to
`anon`, `authenticated`, `service_role` and `campfire_reader`, with no
row-level rules: a release is the same for every reader (`anon` reaches it
only through `release_query`, below). Never join a live table from a query
over one, never alter one in place (drop and rebuild it with
`campfire dr index TAG --rebuild`), and never expose one through PostgREST
(`config.toml` `schemas`). Guard: `check_dr_index.sql`.

A release's snapshot, `snap_<tag>`, is the other kind: the whole frozen catalog,
proprietary programs included, copied from the frozen rows by
`dr_snapshot_build`. It is sealed the same way but granted to `authenticated`
and `service_role` only, and every table carries one policy, the live table's
read rule (`dr_snapshot_seal_internal`), with one difference: an object is
read by the programs of its frozen spectra (`evidence_programs`), not by every
program its live row named. A snapshot keeps the visibility of its freeze:
the seal records the programs public and proprietary at the freeze in its
registry row (`dr_index_schemas.public_programs` / `proprietary_programs`),
the one copy; its policies read it through `dr_snapshot_program_slugs`
(`readable_program_slugs` over that public set), so a program proprietary then
stays readable by its members only (membership and admins as the live rules
read them, at the request; a program made public has no members left, so then
an admin alone reads it there), and one public then
stays public there among the accounts it is for. A snapshot is only for an
admin or, while its release is published or retired, an account that reads
(live membership) at least one program proprietary at its freeze: everyone else, a signed-in account with public
programs only included, reads nothing of it, shutters included.
`dr_snapshot_readable(tag)` is that one gate: every policy written at the
seal starts with it, `dr_snapshot_schema` (so `snapshot_query`,
`snapshot_summary`, `snapshot_neighbors`) answers NULL without it, and the
portal asks it before offering the snapshot (`public.releases.has_snapshot`
only says one is sealed). Never decide it in TypeScript or Python, and never
add a snapshot policy without it; a registry row without the recorded sets
(a snapshot sealed before them) is no snapshot until it is rebuilt. A
snapshot's objects are read as the live lists read them (below): the seal
freezes their per-program rows and mismatches into the schema
(`object_program_aggregates`, `object_aggregate_mismatches`, from the
snapshot's own targets and spectra) and builds `snap_<tag>.objects_scoped`
around a copy of the live `object_aggregate_exceptions` (the seal stops if
that body changes shape), with the spectrum identifiers cut to what the
reader reads. Every snapshot query of objects reads that view
(`dr_schema_from_sql`, and the correlations), so sorts, filters, search,
cursors and rows carry the reader's values. authenticated cannot select the
stored columns (`dr_snapshot_scoped_columns`) from `snap_<tag>.objects`
(column privileges, set at the seal). Never re-scope them in TypeScript or Python. A
release's file list follows the same rule
(`select_dr_manifest` through `dr_readable_release_programs`), and the
bearer file routes read it as the caller (`callerClient`), never with the
caller's live program set. Never make a snapshot rule or a release-file rule
read today's `programs.is_public` (`accessible_program_slugs`). When a live read policy on `spectra`,
`targets`, `objects`, `line_fits`, `lines`, `programs`, `observations` or
`shutters` changes, change the snapshot's rule with it (all nine are copied
from the rows frozen with the release, `dr_*`, never from a live table; a
release carries no photometry, so the live photometry tables and the objects'
photometry columns have no frozen copy, `check_dr_parity.sql`); the
guard `check_dr_snapshot.sql` compares what each account reads in a snapshot
with the frozen tables' policies. Never grant a snapshot schema to `anon` or
`campfire_reader`.

The portal reads a release schema through `release_query(tag, table, tree,
sort, …)`, `release_neighbors` (previous / next of a row in that order) and
`release_summary(tag)` only: the live catalog's predicate tree
compiled against the release's own columns (the whitelist is read from the
schema), keyset- or offset-paged, and the counts its menus and program pages
show. They are the catalog functions `anon` may execute, and they are
SECURITY DEFINER: keep them reading nothing but the sealed schema of a
release `public.releases` lists, found through `release_data_schema(tag)`
only, which answers `anon` only while `release_data_signed_out()`.

**A release's data needs an account.** `release_data_signed_out()` (false)
is the one switch for what a signed-out caller reads of a release: its page
(`dr_releases`, `dr_docs`, `dr_errata`, `public.releases`,
`dr_release_notice`, `dr_imaging_shapes`' counts, the page's figures and a
field's layout figure in `dr_manifest`) always; its rows (`release_query`,
`release_neighbors`, `release_summary`, `dr_mosaics`, `dr_fields`, the rest
of the program-less `dr_manifest`) only while it is true. The anon policies
(`anon_select_dr_*`) read it; those of the SQL
endpoint's role (`reader_select_dr_*`, TO `campfire_reader` alone) do not. Reopening is that function's body and its
migration; never add a second switch, a per-table flag or a grant that
follows it. The web reads the same function. Guard:
`check_release_account_gate.sql` (both values). How a data model's tables join is
`release_query_correlations`; a new data-model version adds its entry there.
Guard: `check_release_query.sql`.

A snapshot is read through `snapshot_query` / `snapshot_neighbors` /
`snapshot_summary`: the same queries (`dr_schema_query`,
`dr_schema_neighbors`, shared by both entry points) run SECURITY INVOKER,
so the snapshot's row rules apply to the caller. Never make them SECURITY
DEFINER. A snapshot's whitelist is the live one (`catalog_query_whitelist`)
cut to its columns, plus `n_targets`, `n_spectra` and `search_text` on
`objects` (the live list's sort keys and search). Guard: `check_dr_snapshot.sql` (4b, 4d).

## Publishing a release

`dr_publish` is the publish gate: a ready release goes out only with a
publish record (`dr_deposits`, written through the `dr_deposit_*` RPCs and
`dr_publish_checks_set`) whose checks passed for its current bundle and, with
a DOI record, once that record is published. An identity in the record (the
draft, the DOI) is written once; a deposited bundle is not replaced
(`dr_bundle_set`); a sandbox DOI (prefix `10.5072`) publishes only as a
rehearsal and is flagged on the release row (`doi_rehearsal`). `dr_deposits`
and `dr_deposit_series` are admin-only: the release row carries the DOIs.
Don't add a way to publish around the gate; a fixture that needs a published
release records the choice (`dr_deposit_begin(tag, 'none')` and its checks)
and gives it page text. A ready release goes out only with its page written:
some text and no placeholder line (`dr_page_has_placeholder`, the same rule as
the client's `dr_page.PLACEHOLDER_RE`). Guards: `check_dr_deposit.sql`,
`check_dr_page_text.sql`.

A withdrawn release's row stays readable by admins only. What anyone may
read of it is `dr_release_notice` (SECURITY DEFINER, executable by `anon`):
its fixed list of keys, and the replacement only while that release is
readable. Never add a column of the row to it, and never widen the
`dr_releases` policies for a withdrawn state. `dr_errata` is read like
`dr_docs`; a withdrawn release's errata are not in the notice (its page
shows none). Guard: `check_dr_withdrawal.sql`.

## Tests

- `supabase/tests/check_*.sql` are self-contained guards (`BEGIN … ROLLBACK`)
  that CI runs after `db reset`. Each guards one invariant. When you change
  something a guard covers (its name says which: `check_reader_role`,
  `check_catalog_query`, `check_is_public_scoping`, …), update the guard in the
  same PR. A new invariant gets a new guard.
- The Python SQL harnesses (`python/tests/sql/`, `python/tests/test_*_rls.py`)
  are seed-anchored and need `CAMPFIRE_LOCAL_DB_URL`. They skip silently without
  a local database or without `psql` on `PATH`, so a green local run doesn't prove they ran.
- Test users: `admin@campfire.dev`, `user@campfire.dev`, `viewer@campfire.dev`, password `password123`.

## Access-control invariants

Access to catalog rows follows program membership: a row is visible when its
program is public or the viewer holds access to it. When adding or changing tables:

- **The live catalog can be closed to accounts that are not internal.**
  `live_needs_internal()` is the switch (`false`: any account reads public
  programs), `can_read_live()` the test, and `user_profiles.is_internal` who
  passes it, besides admins and share links. Every live table has the
  restrictive policy `live_is_internal`; a table any account may read goes into
  the list of `check_live_internal.sql` instead. `readable_program_slugs` does
  not test it: release and snapshot rules call that one.
- **A program grant is for a proprietary program**, and makes its account
  internal for good. Triggers keep `user_program_access` free of public
  programs, so read access as granted *or* public, and in a test grant again
  after flipping a program public and back.
- **An internal account may comment and tag** (`account_may_comment()`, mirrored
  by `mayComment()` in `web/lib/auth/may-comment.ts`); inspecting is a separate
  right. A group login or a share link is read-only: what a shared login writes
  has no author.
- **Trigger-maintained columns are never written by hand**: the `is_public`
  copies on `objects` / `targets` / `spectra`, `lines.object_id`,
  `photometry.object_id`, `line_fits.stale_redshift`. A client-supplied value is
  recomputed away. `lines` / `photometry` rows are written only through
  `line_fits_upsert` / `catalog_matches_upsert`, which replace a parent's rows wholesale.
  `object_program_aggregates` and `object_aggregate_mismatches` are written
  only by `refresh_object_program_aggregates` (statement triggers on targets,
  spectra and objects); a snapshot's frozen copies only by its seal. A
  function that gives targets an object takes
  `lock_object_aggregate_targets(names, false)` before its first write, as
  `apply_object_reconciliation` and `bulk_set_target_object_fks` do
  (`python/tests/test_object_aggregates_race.py`).
- **An object's aggregate columns are read as the reader's.** `programs`,
  `gratings`, `observations`, `n_targets`, `n_spectra`, `max_snr`,
  `max_exposure_time` and `search_text` on `objects` cover every member. A
  live catalog read that sorts, filters, searches, pages or shows them goes
  through `objects_scoped` / `objects_scoped_with` (lists) or `object_scoped_aggregates` (one row),
  never the stored columns; the tree compiles `max_snr` /
  `max_exposure_time` the same way. Guard: `check_object_program_aggregates.sql`.
- **A new program-gated catalog table** gets the same shape as `spectra`: a
  trigger-maintained `is_public` column and a read policy of the form
  `(NOT is_link_account() AND is_public) OR <scope array>`. Then extend
  `check_is_public_scoping.sql`. A table whose rows belong to one row of a
  gated table (`line_fits` and `lines` to a spectrum, `pointings` to an
  observation) instead reads through its parent: `EXISTS (SELECT 1 FROM
  <parent> WHERE <key>)`, which runs under the caller's own policy on the
  parent. Add it to `check_access_matrix.sql`.
- **`campfire_reader` runs callers' SQL** (`POST /api/v1/sql`,
  `web/lib/server/sql.ts`): it reads the views of schema `catalog`, the
  registry rows of published releases and the release schemas, and no live
  table. The views run as their owner, under no RLS, so each states its own
  row predicate, over `sql_reader_programs()`: the programs the service role
  recorded for the connection (`sql_session_open`), none when it recorded
  nothing. Never take an identity from a setting there: the SQL can change
  any setting. A table or column it should read goes into `model/model.json`
  on the catalog surface, with the view's SQL and that predicate, aggregates
  over the same members; then regenerate. Give the new view's row rule a line
  in the reference list of `check_reader_role.sql` (3b). A function a view
  calls needs a grant to `campfire_reader` and a place in that guard's
  allowlist.
- **SECURITY DEFINER functions scope their own rows.** Several filter helpers
  (`object_line_values`, `object_band_values`, `identify_files`, …) bypass RLS for
  performance. They take explicit `p_program_slugs` / `p_include_unpublished`
  arguments, because the bearer API routes call them as service role with no
  `auth.uid()`. When there is a user identity, they also apply a verbatim copy
  of the `select_objects_by_access` predicate. Keep those copies in step with the
  policy, and extend the matching `check_*_scoping.sql` guard.
- **New catalog filter dimensions are whitelist entries** in
  `catalog_query_whitelist()` (and `catalog_query_correlations()` for a child
  table), not new RPC parameters. Identifiers come only from the whitelist;
  values are always literals.
- Every trigger that copies a parent value onto a row reads the parent `FOR SHARE`
  (`python/tests/test_target_scope_race.py` checks this with two sessions).
- The sync RPCs run with `statement_timeout = 120s`; service role otherwise
  inherits the authenticator's 8 s.

## Local stack

- `supabase start --runtime native` runs Postgres and the services as host
  processes without Docker (Linux, Apple-silicon macOS; pin the CLI version CI
  uses, `npx -y supabase@2.120.0 …`). `pg_cron` jobs don't run natively.
- Each git branch is its own local project with its own data and ports.
- A state the portal shows is in the seed (`seed_admin_fixtures.sql` for
  hand-written ones), never a throwaway fixture. Two things a reset cannot
  hold come from `scripts/dr_rehearsal/rehearse.py` (local stack only):
  `sidecars` writes synthetic spectrum and P(z) files into local storage, and
  `run --tags DR-seed` builds the seed release's files and its `rel_<tag>`
  schema, which only the bundle builder fills.

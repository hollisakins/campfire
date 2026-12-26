# python/ — `campfire` client, CLI and deploy tools

One package with three roles: the read-side client (`Campfire`, `campfire sync` / `pull`), the storage and config planes (`push`, `verify`, `config`), and publication (`campfire deploy`, `campfire dr`). User-facing usage is in `README.md`; each subsystem's rationale is in its module docstring (see Pointers).

```bash
pip install -e ./layout && pip install -e ./python     # base client (science stack included)
pip install -e "./python[deploy]"                       # deploy machines; also pulls in campfire-pipeline
CAMPFIRE_ROOT=<scratch dir> pytest python -q            # what CI's `python` check runs
```

## Where things are

| Path | What |
|---|---|
| `campfire/client.py`, `models.py`, `api/` | `Campfire` client, object and spectrum models, HTTP layer |
| `campfire/cli.py`, `modality.py` | The `campfire` CLI; `pull` / `push` / `verify` take a modality (`spec` / `im`) first |
| `campfire/sync.py`, `snapshot.py`, `db/store.py` | Catalog mirror (`$CAMPFIRE_ROOT/meta/campfire.db`) and snapshot bootstrap |
| `campfire/storage/`, `deploy/push.py` | The transfer engine shared by `push`, `pull` and `deploy` |
| `campfire/deploy/` | `campfire deploy`, config plane (`config_sync.py`, `config_cli.py`), NIRSpec flag sync (`nirspec_flags.py`), leases, retain gate |
| `campfire/dr*.py`, `archive.py`, `identify.py`, `cite.py`, `provenance.py` | Data releases: freeze/export/archive, the local release store, identify / cite / provenance |
| `campfire/transient.py` | Retry policy for idempotent requests |

## Rules

**Renaming a path helper.** Tests patch path helpers by name, so after a rename,
grep the tests for the old name before running them. A missed patch writes into
whatever `CAMPFIRE_ROOT` resolves to (another reason to run them against a scratch root).

**Deploy auth mode is explicit, never inferred.**
- `login` is the default (device-flow OAuth via `campfire login`). It runs under
  RLS and uploads through presigned URLs only, with no silent boto3 fallback.
- `service-role` needs `--service-role` or `CAMPFIRE_DEPLOY_MODE=service-role`.
  A service-role key merely present in the environment must not win.
- `local` targets the local Supabase stack.
- Object-store credentials (`CAMPFIRE_S3_*`) resolve separately. In login mode
  they're needed only by the direct-boto3 maintenance paths (bucket LIST / HEAD /
  DELETE / cross-bucket COPY). Resolution lives in `deploy/backend.py`.

**Every deploy command that writes runs under a scope lease.** A data-release
freeze refuses while any lease is live, and a lease refuses while a freeze runs,
so a freeze never snapshots a half-written multi-request catalog write. A command
that writes, over several requests, anything the freeze reads (spectra, objects,
line fits, photometry, shutters, registry rows of release members, `mosaics`) goes
through `_under_scope_lease` (`deploy/cli.py`). `tests/test_deploy_freeze_contract.py`
classifies every deploy command, so a new command fails it until you classify it.

**Retry only what is idempotent.** `campfire/transient.py` retries transport
errors (three attempts, backoff). It never retries an answer such as a
precondition failure or a refusal. It never retries a call bound to a claim the
call itself takes (a new archive claim, an export's per-file marks), because a
resend after a lost answer would be refused as another run's.

**Storage plane invariants.**
- All data products live on OSN; map tiles are the only R2 exception.
- Dedup is by content identity: whole-file hash, except imaging exposures, which
  need `sci_dq_hash`, `wcs_hash` and `err_hash` to match (`align` moves astrometry
  and `bkg` refits the variances without touching a SCI or DQ pixel).
- The registry only holds hashes of bytes that were uploaded, though `cfpipe` may
  rewrite a file meanwhile: `drop-local` deletes on that hash. An upload of files
  from the products tree passes `guard=plan.sending` (`storage/plan.py`).
- A pull never replaces a file changed on this machine. `storage/pull_plan.py`
  decides three-way, from the file's actual hash, the server's and the base of the
  last download or push (`synced_hash`); a size or date match proves nothing.
  New code that writes into the live `products/` tree uses it, or sets the file
  it replaces aside.
- `campfire push` moves bytes only (no catalog writes, no publication) and fetches
  live registry rows itself. Never make it depend on the local mirror being complete:
  the mirror holds finals only.
- New instruments are vocabulary entries in `modality.py`, not new CLI flags.
  An imaging instrument is two entries and nothing else: its vocabulary in
  `modality.IMAGING` and an `ImagingProfile` in `deploy/nircam.py`
  (`IMAGING_PROFILES`), plus its layout kinds in `campfire_layout`. Field
  deploys, `push im`, the review loop (`deploy/nircam_review.py`) and the
  product-type lists all loop over those registries; don't name an instrument
  anywhere else. Rows of `exposures`, `mosaics` and field `deployments` carry
  the instrument, and it is part of their identity.

**The local index may be shared by several hosts** over a network drive.
`LocalStore` is open read-only; whatever writes is a method marked `@writes` or runs
inside `with store.writing():`, one transaction under a lock file. Never open
`campfire.db` for writing any other way, never set WAL mode, and keep slow work
(hashing, the network) outside `writing()`.

**The local mirror schema is versioned.** Bumping `SCHEMA_VERSION` in
`db/store.py` forces every user into a full resync, so batch shape changes into one bump.

**Config plane: the cloud is the source of truth, and nothing is deleted by
inference.** `campfire config push/pull` reconciles three-way per section against
the last-synced hash. Push refuses to clobber a cloud change and pull refuses to
clobber a local edit unless forced. Rows are never deleted: removal is an explicit
`campfire config retire`. A section missing locally never means "delete".

**NIRSpec stuck-shutter / background-override lists** sync per entry (one channel
of one exposure root × source), not per file:
- A person's entry (`# hand` / `# web`) always beats an auto detection (`# auto`).
- A pull restores a person's entry that a file lost, and a missing file is not an empty list.
- A removal travels only on an explicit yes (`--prune`). `--force` / `--theirs` are not a yes.
- `12345 = []` is a real entry: vetted, none stuck.
- Every write goes through the guarded `nirspec_review_apply` RPC, which carries
  the value the writer read.
- The table is admin-only, so check `can_sync()` first: zero rows must never read
  as "the cloud has no entries".

These rules exist because a pull once wiped hand-set overrides. Read the module
docstring of `deploy/nirspec_flags.py` before changing it;
`tests/test_nirspec_flags.py` holds the rules as pure-function tests.

**Data releases.**
- Never build user-facing sentences in SQL. RPCs return facts, and Python
  phrases them (`identify.py`, `cite.py`).
- Never store per-program rosters on `dr_releases`, nor a number that covers
  proprietary programs: every account and signed-out
  visitors read that table whole. Its `counts` are the public programs'
  (`dr_release_counts_public`); what the freeze held over every program is in
  the admin-only `dr_release_totals` (`fetch_release(..., totals=True)`).
- Import the pipeline's `science_hash` (`campfire_pipeline.metadata`); never copy it.
- A release has one scope: the NIRSpec catalog (`nirspec`), or one imaging
  field with every instrument that has published mosaics of it (`imaging`).
  Its stored tag is `<field>-<version>` / `nirspec-<version>`, with no
  instrument in it; name it from `scope` / `field` / `version_label`
  (`dr.release_label`), never by parsing the tag. The client sends
  `imaging/<field>` and the server expands it to one `<instrument>/<field>`
  component per instrument; never freeze, compare or bundle one instrument of
  a field alone. What is per instrument (the comparison with the previous
  release, the notes seeded from the deploy changelog, the software lines,
  the reduction doc copied) loops over the release's components; the
  instruments a release can name are `dr.IMAGING_INSTRUMENTS`.
- A field release is compared with the field's previous one per component, on
  content hashes, mosaic manifests left out (`dr.compare_components`): what
  changed per instrument is stored on the release (`dr_set_changes`), and an
  unchanged instrument's files resolve to the copies the archive already
  holds. A release in which nothing changed is refused.
- The archive has two pools, `public/<sha256>/…` and `archive/<sha256>/…`.
  `public/` is served at public addresses (`/api/dr/file`, by key, to any
  account, and signed out while the database serves a release's data signed
  out, `release_data_signed_out()`): only the byte pass writes there, only a file
  public at the freeze (`dr_member_pool`; `dr_bytes_mark` refuses anything
  else), and a public file's copy is nowhere else. Never write under `public/`
  from another path, and never move a file out of it. A member that is not
  public at its freeze never points into `public/`, even when an earlier
  release left the same bytes there: the byte pass makes it a private copy.
- A mosaic manifest is never uploaded on its own hash (its timestamp changes on
  every rebuild): `deploy/nircam.py::_manifests_to_send` holds the rule. For
  the same reason it never decides whether a release changed. A field is
  released only when every published mosaic of every instrument has a manifest
  of schema 2 or later (`dr.mosaics_without_manifest`, checked by `dr release`
  before the freeze): `mosaic_inputs` is read from the manifests.
- `dr retire` collects archive objects with no tag. Passing the tag would leave
  the release `purging`. The retirement guideline (a year old, or two newer
  versions of the collection) warns and asks, never refuses: the facts come
  from `dr_retire_facts`, the words from `dr.retire_guideline_unmet`.
- What changes after publication without changing the data is a dated
  erratum (`dr erratum`, `dr_errata`), outside the bundle. `known_issues` is
  a mirror of the errata kept by a trigger (for the list pages, `/api/v1/dr`
  and the client's README, which still read it): never write it, and read
  `dr_errata` in new code.
- A release freezes data, not words. Its written page, its own copy of the docs
  and its author list stay editable after publication (`dr page push`,
  `dr authors`); never add a check that refuses them for a published release
  (the one exception: its page never gets a TODO line back).
  What a release contains is said in its page (drafted by `dr release`,
  `dr_draft.py`), not in new fields on the release row. The default page's
  words, headings and order are the templates `campfire/data/release_page_*.md`
  (placeholders in each header comment): `dr_draft.py` supplies values only.
  What the reducer still has to write is a line that begins with `TODO`
  (`dr_page.PLACEHOLDER_RE`, the database's `dr_page_has_placeholder`; keep
  both the same): a release is not published with one, or with no page text.
- An account that reads the releases only (`reads_live: false` in
  `/auth/whoami`; absent means live) gets the newest release wherever it names
  none: `Campfire()`, `campfire sync`, `campfire pull`. A command that opens
  the live mirror for a user asks first (`cli._reads_live`), since opening
  creates it, and the client's messages never send a release reader to the
  live catalog.
- A release's data needs an account; reading a release already pulled needs
  none, and no network (`Campfire(dr=tag)`). The client never decides it: a
  signed-out request is answered or refused (401) by the server, and the
  commands then say to log in (`dr_store.NOT_LOGGED_IN_RELEASES`). A
  signed-in pull fetches every file through the release-aware presign
  (`ReleaseFiles`); the publish checks fetch public files as a signed-in
  reader (`dr_deposit.signed_in_fetch`).
- A release is published and cited as its **public** data: the programs public
  at the freeze (`dr_public_programs`). Everything prebuilt or cited (the
  `public` export files, the bundle of `dr_bundle.py`, the counts on the
  release page, the citation) holds those and nothing of a proprietary
  program. A proprietary program frozen with a release is read by its members
  only, named "<program> <version>", and added by the client or the page on
  request; never put its rows in a prebuilt artifact.
- A reader's tables are ECSV and FITS (`dr_ecsv.py`, `dr_fits.py`, tables and
  columns from the data model, `model/model.json` read through
  `campfire.model`); the JSON Lines export files are for the API, and the
  client reads the bundle (`dr_store.py`). These are the only writers: the web app redirects to the tables built
  here. The bundle has no download script: the data files need an
  account, and its README gives the client commands (`dr_bundle.files_note`).
- `model/model.json` is the release's data model (edit it there and
  regenerate with `scripts/sync_model.py`). Every release column needs a
  description and an explicit `unit` (`null` when dimensionless); a test and
  the bundle build fail otherwise. So does an export key the model neither
  reads nor drops (`release.drop`): describe or drop it in the model. Once a release of a data model is
  published, changing what a column means, a key, or a table's row grain is a
  new data-model version, not an edit. The imaging tables name nothing after
  one telescope (`program_id`, `calibration_context`): keep it so.
- The bundle's install line names a fixed client version per data model
  (`dr_bundle.CLIENT_VERSION`: the first that reads it), never the version of
  the client building the bundle, so a bundle's bytes do not change with a
  client release.
- A release carries no photometry (the photometric catalogs are not
  CAMPFIRE's own product): no cross-match, band or P(z) table or file, and
  no photometry column on its objects, in the bundle, the export, `rel_<tag>`,
  `snap_<tag>` or a pull; they stay in the live catalog and its mirror. A
  catalog column a release must not carry is narrowed to `surfaces:
  ["catalog"]` in the model; the release builders read the release surface.
- Four tables of a spectroscopy release have no export stream (their
  `release.builder` in the model). `programs`, `observations`, `pointings`
  and `shutters` are built from the records frozen with the release
  (`dr_programs`, `dr_observations`, `dr_shutters`;
  `dr_draft.program_tables`, `dr_draft.shutter_rows`), never from the live
  tables: a release frozen before those existed is re-frozen; so is the
  `fields` table of a field release (`dr_fields`, `dr_bundle.field_rows`).
- `tests/data/golden/<model>/` is a tiny release of each data model as files,
  built by the real builder (`tests/golden.py`). A test fails when the builder
  no longer makes those bytes: after a deliberate change to what a release's
  files hold, run `python -m tests.golden --write` from `python/` and commit
  the trees. Never edit them by hand.
- A spectroscopy release's database schema (`rel_<tag>`) is loaded by
  `dr_index.py` from the release bundle and nothing else: the columns come
  from each ECSV's header, keys and list columns from the bundle's
  `docs/data-model.json` (which also fills the schema's `model_tables` and
  `model_columns`). Never fill it from live or frozen rows, and never read
  today's `model.json` there: an old release must load with the columns of
  its day, and the schema must rebuild from the files alone.
- A release's snapshot (`snap_<tag>`, `dr_snapshot.py`) is the frozen catalog
  of every program, for signed-in members. It is the one release artifact
  that holds proprietary rows: its dump lives under `dr/<tag>/snapshot/`,
  never under `public/`, and nothing built for the public release (bundle,
  tables, index schema) may read it.
- The bundle carries the page, the docs and the citation: rebuild it
  (`dr bundle`) whenever one of them changes, until it is deposited.
- **Publishing is a recorded sequence tied to one DOI** (`dr_deposit.py`,
  `zenodo.py`; record in `dr_deposits`): reserve, build, check, review,
  deposit, activate. Every step writes what it established and a re-run goes
  on from the first step not done. Rules:
  - A release never gets a second DOI. The draft's id and DOI are written
    once (the server refuses another value). Never add a path that makes a
    draft without first reading the record and looking for the draft of a
    lost answer (`Zenodo.find_draft`), and never resend a call that makes
    something (create, new version, publish) after a lost answer: read what
    exists.
  - The deposited bundle is the served bundle. It is built before the
    deposit with the DOI and the date `dr_publish` will stamp
    (`dr_deposits.planned_published_at`), uploaded as the bytes the bucket
    holds, and never built again: `dr_bundle_set` refuses to replace it. A
    page edited after publication shows on the site only.
  - `dr_publish` is the gate, not the client: it refuses a release with no
    page text or a TODO line in it, no publish record, failed or stale
    checks, an unpublished DOI record or a bundle that changed. The client
    checks the page first (`dr_page.page_problem`), before the DOI is
    reserved: the page goes into the bundle. A new check is added to `dr_deposit.run_checks`
    and recorded; never publish around the gate. Without a DOI the record
    says so (provider `none`).
  - The Zenodo token comes from `CAMPFIRE_ZENODO_TOKEN` in the environment,
    never from a file, and is never printed, logged or put in an error.
  - A sandbox deposit is a rehearsal: its DOI (prefix `10.5072`) is not
    registered. It is marked wherever it is stored (`doi_rehearsal`) or
    shown, never cited or linked as a real DOI, and a release carries one
    only when published with `--sandbox`. Never test against the real site.
  - The record's creators are proposed from the release's `authors`
    (`dr authors --suggest` proposes and never sets) and confirmed at the
    review.
  - The deposit sends the record approved at the review
    (`dr_deposits.record_metadata`, `dr_record.py`) and nothing else: never
    render the description again after the review, and never deposit
    without one (the server refuses). The rehearsal marking is added when
    the metadata is sent, never written into the editable text; so is the
    withdrawal marking (`fixed['withdrawn']`, `dr_record.withdrawal_facts`),
    sent by `dr_deposit.mark_withdrawal` and recorded in
    `withdrawal_marked_at` so `dr withdraw` / `dr publish` resume it. A
    record is never deleted. The words
    of a record live in the templates `campfire/data/zenodo_*.md` (one
    per scope; the record does not quote the release's page) and in what
    the owner writes at the review; code supplies values only
    (`dr_draft.page_values`, shared with the page templates). Don't build
    description text in code, and don't add a Markdown dependency (the
    converter covers what pages use).
    A template's placeholders are listed in its header comment.
  - A withdrawn release's record carries a marking (title, notice). One
    rule decides what a record needs (`dr_deposit.withdrawal_pending`),
    from what it was last sent (`dr_deposits.withdrawal_marked_at`,
    `withdrawal_sent`), never from what a command just did; every path
    that sends the marking says so first (`_announce_marking`); and one
    command finishes it, `dr deposit sync`. Don't add another flag for
    this state, and name `dr deposit sync` in any retry hint (never a
    command that takes the reason).
  - A review folder is never overwritten where the owner edited it
    (`dr_record.edited_files`); a fixed key changed there is an error.
- To run a release end to end locally with files behind it (byte pass to a
  verified download of the seed releases): `scripts/dr_rehearsal/` (local stack only).

**API compatibility.** The server floors the client at the version in
`/api/v1/version` (`minimum`). A client change that needs a new endpoint shape must
keep working against the deployed server, or move the floor deliberately: the PR
sets `minimum` to the version that will carry the change, and the release must
then pass that version to `release-pr.sh --client` (the script refuses a floor
above the released version).

**Versions are set at release, not in PRs.** A PR that changes the client adds an
entry under `## Unreleased` in `CHANGELOG.md` and leaves the version strings
alone: `pyproject.toml` (version and the `campfire-layout==` pin),
`layout/pyproject.toml`, `campfire/_version.py` and `latest` in
`/api/v1/version`. `scripts/release-pr.sh --client X.Y.Z` writes them all, and
the merged release is published to PyPI (`campfire-jwst`, `campfire-layout`).

**Nothing the client's metadata names may be missing from PyPI.** The package
is published as `campfire-jwst`, so every dependency and extra must resolve
there: no git URLs (PyPI refuses them) and no unpublished names such as
`campfire-pipeline` (anyone could register one). A self-reference is
`campfire-jwst[...]`, never `campfire[...]`, which on PyPI is an unrelated
2013 package.

## Pointers

- Transfer engine and dedup: `campfire/storage/plan.py`, `deploy/push.py`
- Sync and snapshot bootstrap: `campfire/snapshot.py`, `_bootstrap_from_snapshot` in `sync.py`
- Config plane and NIRSpec flag lists: `deploy/config_sync.py`, `deploy/nirspec_flags.py`
- Retain-on-supersede and archive collection: `deploy/retain.py`, `archive.py`
- Release store: `dr_store.py`; release file format: `dr-format-v1.md` (this directory)

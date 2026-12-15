# Public releases and collaboration snapshots

Status: **draft 3, 2026-12-01** (after reviews of draft 1 by Codex and Antigravity; evidence rule
revised and partly built since, see `plan-public-releases-and-snapshots.md` section 6). A redesign of the data release system, written after three
independent read-only reviews of the system as it stands on `feat/field-releases`. Nothing here
is implemented. It supersedes parts of `design-data-releases.md` and
`design-nircam-field-releases.md` (listed in section 12).

Items marked **OPEN** are undecided. Section 2 says which decisions are given and which are
open to challenge.

## 1. Why change

Today a release is a mode of the live service: its rows sit in tables shared with every other
release and forced to match the live columns, it is read through live queries and live
components, access is decided by today's memberships, and its files sit behind one-hour signed
URLs issued to accounts. The consequences the reviews found:

- **Not public.** Release pages, downloads and files all need an account. Only the SQL reader
  role serves public frozen rows anonymously.
- **Coupled to the live schema.** A guard test forces the frozen tables to follow the live ones
  column for column, so dropping a live column drops it from every published release. The HST
  and extraction branches already alter frozen tables.
- **Coupled to the live interface.** Release mode is about 30 read-only conditionals in live
  components and branches in about 12 routes. Several things already show live data under a
  release (filter count, shutters, comments, program names, observation list).
- **Proprietary data inside releases** is the reason for per-program export partitions,
  read-time access rules, the per-caller roster, the table merge in two languages and the
  second ECSV writer. The portal and the exports disagree on what "public" means after a
  program's embargo ends.
- **Durability by convention.** No protection against rewriting frozen rows or release files;
  the deposited bundle can be rebuilt and replaced; no second copy of the data bucket.

## 2. What is fixed and what is open to challenge

**For reviewers.** Section 2.1 lists requirements and judgment calls made by the project owner
(Hollis), on 2026-12-01. They are inputs to the design: please do not re-argue them. If one of
them makes the design unworkable or contradicts another, say so, but treat them otherwise as
given. Section 2.2 lists the design choices made to meet them. Those are open: challenge
whether they meet the requirements, whether something simpler would, and what is missing.

### 2.1 Requirements and owner's judgments (given)

Requirements:

1. A release must be genuinely citable, and must include everything a reader needs to use it.
2. A release is public: readable signed out, and the same files and values for everyone.
3. Proprietary data must be archived in lockstep with each public release.
4. Releases must stay stable while the live schema, the interface and the pipeline keep
   changing. Planned: HST and MIRI imaging, NIRSpec IFU cubes, a NIRSpec pipeline overhaul.
   Live tables may be renamed or reshaped freely.
5. The release browser stays, integrated in the site people already use.
6. The division between the public and the signed-in views is explicit in the code.
7. Infrastructure: one OSN bucket (no separate public bucket), one database VM, a small team.

Judgment calls:

8. **Snapshots are a convenience tier.** A snapshot is the workspace as it was at the freeze
   and behaves for each member as the live site did then, including what they download. It
   leans on the public release for documentation and citability, has no DOI, and is cited as a
   supplement ("We use the CAMPFIRE NIRSpec release v1.0, supplemented by EMBER data reduced
   the same way"). No separate access policy for snapshots.
9. **Signed-in members can include their programs while browsing a release**, through a toggle
   that switches to the snapshot.
10. **Browsing an old release, and a snapshot, are best-effort:** the last few releases of a
    collection. The landing page, files and DOI are the guarantee. Depending on the database
    being up, for browsing, is acceptable.
11. **Retirement stays, for imaging and spectroscopy.** Large products of an old release may be
    deleted. Guideline, not a hard rule: a release is kept for about one year, or until two
    newer versions supersede it.
12. **A mosaic that contains proprietary exposures is public.**
13. **A release publishes the collaboration's redshift and grade unchanged** (section 10),
    including one that rests on a proprietary spectrum, and marks where it comes from in
    `redshift_source`: a release spectrum's name, `manual`, or `external`. Nothing is
    withheld, regraded or recomputed, and every line fit is published. (Revised 2026-12-01;
    an earlier decision withheld or marked such redshifts. The owner prefers not to change
    what the database stores for the public release.)
14. **Spectra carry a header stamp naming the freeze**, written at release. Mosaics are
    exempt, as today, and are identified by checksum.
14a. **The license is CC BY 4.0.**
15. **Collections are instrument-agnostic:** one imaging collection per field (NIRCam, HST and
    MIRI together) and one spectroscopy collection, which IFU cubes join. Existing tags are
    not renamed.
16. **A program whose embargo ends enters the next release.** It never changes an existing one.

### 2.2 Design choices (open to challenge)

- The files are the release; the database copy is an index built from them (section 4, 6).
- One Postgres schema per release and per snapshot, sealed, with no joins to live tables
  (section 6). The owner preferred this over querying files directly, but the mechanism is open.
- Files stored once by checksum in a public pool and a private pool of the one bucket, with
  the download Worker serving the public pool signed out (section 4).
- The stamp means "first frozen in", so a file is stamped once and reused across versions and
  across the private-to-public move (section 4).
- Named, versioned data models stored in the release, separate from collection, version and
  pipeline version (section 5).
- Interface components take a data source; capabilities are opt-in; releases live under their
  own path; one adapter per data-model version (section 7).
- A snapshot download is a per-reader export from the snapshot schema; an internal full dump
  allows restoring one (section 8).
- The reduced set of lifecycle states, sealing at publish, and what stays editable (section 9).
- How `redshift_source` is determined (matching a spectrum at six decimals, the 1% agreement
  test, what counts as spectra outside the release in view) (section 10).
- The durability mechanisms: sealed schemas, write-once files, the external anchor, the
  preservation copy, golden fixtures, the publish gate (section 11).
- What is removed from and kept of the current system (section 12).
- The readiness test (section 14).

## 3. Three things with three lifetimes

| | What it is | Access | Lifetime |
|---|---|---|---|
| Workspace | The live catalog, reductions and inspections | Login and program membership | Changes continuously |
| Snapshot | The workspace as it was at a freeze | Login and program membership, as on the live site | Fixed; best-effort, until its programs are public |
| Public release | The public part of the same freeze, documented and reviewed | Anyone | Fixed; DOI; retention rule of section 9 |

One freeze produces a snapshot and, from it, a public release. A program whose embargo ends
enters the next release. It never enlarges an existing one.

## 4. The public release is a sealed file tree

The files are the release. Everything else (database index, browser, Python client) reads them
or is built from them.

Contents, all readable signed out over plain HTTPS:

- `README` (the release page text), figures, documentation.
- `CITATION`, `LICENSE`, `release.json` (identity, version, dates, DOI, data-model version,
  JWST program IDs, pipeline and calibration versions, predecessor and successor).
- **Tables**, one per kind of thing in the release. No merging happens anywhere, so the format
  is free: FITS and ECSV for astronomers, and optionally Parquet. Line fits are two tables
  (decided 2026-12-01): `line_fits`, one row per fit, and `lines`, one row per fit and
  emission line, so the columns do not depend on which lines a release holds.
- **A data-model document** per table: every column with description, unit, null meaning, flag
  bits and join keys. Publication is refused if a column lacks one.
- **A manifest** of every file: release-relative path, URL, size and checksum of the bytes as
  delivered, product role, instrument, field or observation.
- `SHA256SUMS` and a `download.sh` that needs only `curl`.
- The data files themselves (spectra, mosaics, sidecars).

**License: CC BY 4.0** (decided 2026-12-01). Attribution is through the release DOI. The
software stays MIT. The JWST program acknowledgment is a request in the documentation, not a
license term.

**External photometry. OPEN, deferred by the owner (2026-12-01):** the photometry table and
the alignment reference catalogs come from external catalogs, which CAMPFIRE cannot relicense.
Options: publish them under their sources' terms and citations once those are confirmed;
publish only the match (catalog and source ID); or leave photometry out of public releases.

**Access with one bucket.** A public prefix of the existing bucket is served anonymously
through the existing download Worker. The Worker's allowlist is that prefix and nothing else,
and the one function that writes under it refuses any file not public at the freeze.

**Layout of the bytes (proposed, to confirm).** Files are stored once, keyed by checksum, as
in today's `archive/`, and each release's manifest points at them. A file unchanged between
versions is not copied again, and retirement frees only files no other release lists (the
existing reference-based collection). The store is split in two prefixes of the one bucket: a
public pool the Worker serves signed out, and the private pool for snapshots. A file lives in
the public pool once any public release lists it; a snapshot's manifest points into the public
pool for public files. When an embargo ends, the next release copies the file into the public
pool, byte for byte.

The manifest and `download.sh` carry each file's direct URL and its release-relative path, so
a download lands in a clean folder layout without any lookup. Per-release folder URLs
(`/releases/<collection>/<version>/<path>`) are optional; a spectroscopy release has about
358,000 files, so a single index file is too large for the Worker and it would need a sharded
index or a redirect route.

**To check with OSN:** how the public pool is read signed out. The Worker holds no storage
credentials today. In order of preference: a bucket policy allowing anonymous reads of the
public prefix; a read-only key scoped to that prefix; a redirect route in the web app. Never a
bucket-wide credential in the Worker.

The alternative, a full folder copy per release, would recopy every unchanged mosaic of a
field at each version and is not proposed.

**The `CMPFRDR` header stamp is kept** (decided 2026-12-01). It names the freeze in which the
file first appeared, as today ("the first release to archive a file owns its stamp"). A
snapshot and its release share one freeze name, so a proprietary file is stamped once and its
bytes do not change when it later becomes public.

**Mosaics are not stamped** (decided 2026-12-01, after review). They are gzip files of up to
about 4 GB; a gzip file cannot be patched in place, so stamping means a full download,
recompress and upload, and the changed checksum would need a mapping to keep sharing across
versions. A possible later route: write mosaics as two gzip segments (a small first one with
the header, the rest unchanged) so that only the first is rewritten and the rest is copied
server-side. It needs a pipeline change, a check that common FITS readers accept two-segment
gzip, and still one full read per new mosaic to compute its checksum.

## 5. Collections, versions and data models

Names like `cosmos-v1.3` and `nirspec-v1.0` become ambiguous once COSMOS has HST and JWST
mosaics and NIRSpec has both MSA and IFU data. Four things are kept separate:

- **Collection:** a stable identity for one independently released thing. Collections are
  instrument-agnostic, following the site's split into imaging and spectroscopy (decided
  2026-12-01): one **imaging collection per field**, which may hold NIRCam, HST and MIRI
  mosaics together, and a **spectroscopy** collection. The instrument is a column of the
  tables, not part of the name.
- **Version:** `v1.0`, `v1.1` within a collection.
- **Data model:** the named, versioned definition of a collection's tables and files, for
  example `msa-catalog/1`, `imaging-field/1`. Stored inside the release.
- **Pipeline version:** recorded per file, as today.

A new instrument joins an existing collection and is usually a new data-model version of it. A
pipeline overhaul that changes what a column means is also a new data-model version. Neither
touches an existing release.

Decided 2026-12-01:

- **IFU cubes join the spectroscopy collection**, seen through the same objects and spectra
  view as a new kind of data product. That is a new data-model version of the collection, not
  a new collection.
- **Existing tags are not renamed** (`nirspec-v1.0`, `<field>-v1.3`). A tag is an identifier
  and is never parsed; the collection and the display name are stored beside it.
- **Live tables may be renamed or reshaped freely** (for example the HST branch's
  instrument-neutral mosaic table). A published release keeps the table names and columns of
  its day in its own schema. The cost lands in one place: the browser's adapter for that
  data-model version, which is either kept working or explicitly dropped (section 7, section
  11 "golden fixtures").

## 6. The database index

At freeze the loader fills one schema per spectroscopy release from the release's files:

- `rel_<collection>_<version>.*` for the public release. No access rules; readable by the
  anonymous role and the SQL reader.
- `snap_<collection>_<version>.*` for the snapshot. Login required; rows filtered by program
  membership, keyed on a stable program ID. Its catalog tables join nothing live, but its
  access rules consult today's memberships (section 8).

**Imaging releases have no schema** (decided 2026-12-01). A field release is 50 to 200 mosaic
rows; its browser reads a small static file from the release.

A small public registry table lists each release's tag, collection, version, schema name, data
model, state and DOI, so SQL readers can find schemas. Release schemas are created by the
loader, not by the declarative schema files, and are excluded from schema diffing.

Properties:

- Each schema has the columns of its day and its own copies of program, observation and field
  metadata. No release query joins a live table.
- A schema is rebuildable from the files and can be dropped without losing the release.
- The shared `dr_*` tables, the column-parity guard, the `cat_*` union views and the
  `X-Campfire-DR` request hook go away.

**Querying.** One small query package per data-model version takes the validated schema name
explicitly and builds its SQL from it, reusing the predicate-tree builder. It is deleted with
that data model's adapter. Release schemas are not exposed through PostgREST one by one, and
the schema is never chosen through the session search path. The older paginated queries are
not carried over to releases.

## 7. The browser

- **Components take a data source.** The table, filters, object page and spectrum viewer
  receive a source object and never ask whether they are in release mode. Sources: live,
  release, snapshot.
- **Capabilities are opt-in.** Inspection, comments, lists, editing and bulk actions are
  capabilities of the live source only. A new live feature is absent from releases unless
  someone adds it.
- **Path, not parameter.** `/releases/<collection>/<version>/browse/...` replaces `?dr=`.
  Nothing under that path can construct a live source.
- **Public and signed-in route groups.** Release pages, documentation and downloads live in a
  public group that cannot import the signed-in database client (lint rule).
- **Including proprietary programs.** A signed-in member sees a toggle in the version selector.
  It navigates to a separate signed-in address, `/snapshots/<collection>/<version>/...`, which
  reads the snapshot schema: the public programs plus the member's own, as the live site
  showed them at the freeze. A `/releases/...` address always shows the public values, to
  everyone including a program's PI, and never reads a session. Copied links, second tabs and
  exports therefore keep which dataset was in use.
- **One adapter per data-model version** maps a release's tables to what the browser needs. A
  column an old release lacks shows as empty.

## 8. Snapshots

Decided 2026-12-01. **A snapshot is the workspace as it was at the freeze, and it behaves for
each member exactly as the live site did at that moment.** It is a convenience for the
collaboration and leans on the public release for documentation and citability. The public
release is held to the higher standard of access and provenance; the snapshot is not.

- Written by the same freeze as the release, so object identities line up, and named after it.
- A sealed copy of the full catalog in its own schema, behind login. No new access policy:
  browsing and downloading use the live site's behavior (totals scoped to the member's
  programs through the existing per-viewer recompute; the collaboration's shared redshift and
  grade as recorded). The public release publishes the same redshift and grade (section 10).
- **A download is a per-reader export from the snapshot schema**, the same kind of export the
  live catalog offers. There are no static per-program table files, no merging of files, and
  no web-side table writer. Nothing leaves the site that a live export did not already allow.
- The data files themselves (spectra, sidecars) are fixed, stamped and checksummed in the
  private pool, so the data behind a paper stays identifiable by hash.
- **Best-effort, like browsing.** A snapshot depends on the database and on the adapter for
  its data-model version. A proprietary period lasts about a year, after which the program
  enters a public release. An internal full dump is kept so a snapshot can be restored.
- **The data is frozen; access is decided when it is requested.** A member added later sees
  their program in an old snapshot; a removed member does not; after an embargo ends the
  program is readable by any signed-in account there, and is in the next public release.
- An export carries the freeze name and the programs it included, so "supplemented by EMBER"
  has an exact referent.
- Retirement counts a retained snapshot's references before deleting a shared file.
- No DOI, no public page, never listed under `/releases`.
- **Citation:** the paper cites the public release and names the supplement, for example "We
  use the CAMPFIRE NIRSpec release v1.0, supplemented by EMBER data reduced the same way"
  (with the pipeline versions, as `campfire cite` words it today).

Considered and dropped: per-program file sets with an objects supplement evaluated for "public
plus this program" (and for each pair of programs). It made a member's download differ from
what the live site showed them, and needed a second access policy. Production count behind
that discussion: 10,426 objects have a proprietary spectrum; 40 span two proprietary programs.

Note: the live site scopes totals per viewer but not the redshift, so a member sees an
inspected redshift that may rest on another program's spectrum. Snapshots and public releases
do the same (section 10).

## 9. Lifecycle, retention and withdrawal

States reduce to: building, ready, published, retired, withdrawn.

- **Publish** seals the release, in a resumable sequence tied to one DOI and one manifest
  checksum: (1) reserve the DOI; (2) build the tree in a staging prefix with the DOI in its
  citation files, and run the checks; (3) deposit and publish the DOI record; (4) activate the
  public files, confirm a signed-out fetch and that the DOI resolves, seal the schema, mark it
  published. A failure at any step is resumed, never rebuilt under a second DOI. Nothing in
  the sealed tree changes afterwards. Page text, known issues, current availability and the
  successor link live on the landing page, outside the sealed tree, with a dated errata
  record. A correction that changes values is a new version.
- **Retire** deletes a release's large products only (mosaics, exposure maps). The landing
  page, tables, manifest, documentation and DOI record remain, and the page names the
  successor. Guideline (decided 2026-12-01; a guideline, so the command warns and does not
  refuse): a release is retired only when it is at least one year old **or** at least two
  newer versions of the same collection are published. Spectroscopy releases can be retired
  too.
- **Withdraw** leaves a public page stating the reason, what is affected and the replacement.
- **Browse support ends** separately and earlier: drop the schema; everything else remains.

What is promised, by kind of product:

| Product | Deposited with the DOI | Served by CAMPFIRE | After retirement |
|---|---|---|---|
| Landing page, documentation, citation | Yes | Always | Remains |
| Tables, data-model documents, manifest, checksums | Yes | Always | Remains |
| Spectra and sidecars | **OPEN** | Until retirement | Gone unless deposited |
| IFU cubes (future) | No | Until retirement | Gone |
| Mosaics and exposure maps | No | Until retirement | Gone |

**OPEN, deferred by the owner (2026-12-01):** whether public 1D spectra are deposited. Zenodo documents 50 GB and 100 files per
record, with a one-time increase to 200 GB; the public spectra need measuring, and would have
to be packed into archives to fit the file count. MAST is a possible long-term home for large
products.


## 10. Values that rest on proprietary evidence

**Decided 2026-12-01 (final form).** The release publishes each object's redshift, grade and
inspection exactly as the workspace held them at the freeze, whichever spectra they rest on.
It does not withhold, regrade or recompute. The release, the snapshot and the workspace
therefore show the same redshift for the same object, and every line fit is published as it
is. A column says whether the release holds the evidence:

| `redshift_source` | Meaning |
|---|---|
| A spectrum's name | The redshift is that spectrum's automatic redshift, and the spectrum is in the release |
| `manual` | An inspector set it |
| `external` | It cannot be traced to a spectrum in the release |

`external` covers two cases: the automatic redshift of a proprietary spectrum, and a redshift
an inspector set with spectra outside the release in view when no release spectrum's automatic
redshift agrees within 1% in (1+z). An accepted automatic value that no current spectrum still
carries (the spectrum was reprocessed) counts as set by an inspector.

**What still describes only the release:** program lists, counts of spectra, gratings,
observations, the sign-off set, and the automatic redshift's source spectrum ID (empty when
that spectrum is proprietary). These are membership, not judgments.

**The cost, accepted by the owner:** a redshift that rests only on a proprietary spectrum is
public while the program is still proprietary. On production (2026-12-01) that is at most 27
mixed objects, plus one of the 20 objects whose sign-off set names a spectrum that has since
left them.

**The sign-off record.** `reviewed_spectrum_ids` used to be stamped with every published
spectrum of the object, including ones the inspector could not access. It now stamps only what
the signing-off user can access, so the set is what that inspector could see. A partial-access
sign-off leaves the object badged for review, which is intended. On production, 1 of 150 mixed
sign-offs was by an inspector without access to the proprietary program (10 have no recorded
inspector).

**History of this section.** Earlier the same day the design withheld a redshift with no public
support, first lowering and then keeping the grade of a corroborated one, and omitted line fits
made at a withheld redshift. That was built (stage 2) and then replaced by the above.

**Imaging (decided 2026-12-01):** a mosaic that contains proprietary exposures is public. An
imaging release needs no per-exposure access check.

## 11. Durability enforced in code

- **Sealed schemas:** triggers reject writes; the owner is a role with no login; serving roles
  are read-only. An event trigger against `ALTER` and `DROP` is deferred until a failure calls
  for it. The recovery promise is tested instead by a rehearsal that drops an index and
  rebuilds it from the deposited files.
- **Write-once files:** every write under the public prefix goes through one function that
  refuses to overwrite. Deletion exists only in the retirement path, behind the rule of
  section 9. **To ask OSN:** whether object lock or versioning is available.
- **An external anchor:** the manifest's own checksum is recorded in the DOI deposit. A
  scheduled job re-checks stored files against the manifest.
- **A preservation copy:** tables, documentation and manifest are deposited with the DOI
  (Zenodo). The large files have one copy, on OSN (section 9 table).
- **Golden fixtures:** one tiny release per supported data-model version lives in the
  repository. CI runs the loader, the browser adapter and the Python reader against each.
  Ending browse support for a version deletes its adapter, query package and schemas; the
  file fixture stays, so the Python reader keeps being tested against old releases.
- **A publish gate:** refuses unless the DOI is set, checksums match, every column is
  documented, and a signed-out fetch of sample files succeeds.
- **Type-level separation:** release and snapshot sources have no write methods.

## 11a. The Python client

- **Public release:** read over plain HTTPS with no account. The client fetches `release.json`
  and the tables and reads them directly, keyed by data model, without the live mirror's
  SQLite schema. A downloaded release reopens offline after any client upgrade.
- **Snapshot:** an authenticated export from the snapshot schema, plus signed downloads from
  the private pool.

**OPEN:** the exact commands and whether the release reader keeps a local index.

## 12. What this replaces and what it keeps

**Reversed decisions** (from `design-data-releases.md`, October 2026): access at read time
within a release; no public projection; one release holding public and proprietary programs;
the `?dr=` browsing mode over shared source views.

**Removed:** per-program export partitions and the `public` partition; the roster; the
TypeScript merge and ECSV writer; `/api/dr/table` merging; shared `dr_*` catalog tables; the
parity guard; `cat_*` views; the request-header hook; release conditionals in live components.

**Kept:** the single-statement freeze; the manifest and hashes; the byte pass; the science
hash; deploy coordination; page drafts and documentation tooling; the column declarations; the
citation wording; `campfire identify` and provenance files; field-release diffs and versioning.

## 13. Known defects to carry into the new design

Found by the reviews; some not yet verified. Bundle built before the DOI exists; no way to set
a DOI after publishing; purge leaves bundle files behind; `authors` missing from a pulled
release; 5 GB copy ceiling with no multipart fallback; a mosaic's listed checksum is of the
uncompressed bytes; inconsistent join-key names across tables; line fluxes without units; no
license; release pages marked no-index; client install with no version pin; a pulled release
cannot be reopened offline after a client upgrade.

## 14. Readiness test

Rehearse one NIRSpec release containing a mixed-program object and one imaging field. An
astronomer outside the team should be able to: follow the citation signed out and download the
same bytes a member gets; trace a redshift to its spectrum and a mosaic to its exposures;
understand units and flags without asking; retrieve and verify a subset after the live schema
has changed; and find the explanation after a retirement or withdrawal.

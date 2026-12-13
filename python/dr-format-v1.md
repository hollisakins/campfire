# Data-release export format, version 1

The on-disk shape of a CAMPFIRE data release (DR), as written by `campfire dr
export` (on the admin's machine, `python/campfire/dr_export.py`), from which the
release's bundle is built; `campfire pull --dr` and `Campfire(dr=...)` read the
bundle (see Local store). `dr_releases.dr_format_version`
records which version a release was exported with; a reader refuses versions it
does not know.

## Files

```
dr/<tag>/exports/<stream>/<scope>.<sha16>.<claim8>.jsonl.gz
```

on the private data bucket (OSN). One file per (stream, scope); the scope is
`public`, or a field-level component for the manifest. Each line is one JSON
object; the file is gzip bytes (content type `application/gzip`, not
`Content-Encoding`), hashed as stored. The same rows always give the same bytes.

`<sha16>` is the first 16 hex digits of the file's sha256 and `<claim8>` the
first 8 hex digits of the build's claim token: every build has its own key, so a
rebuild never overwrites the file a reader was handed, and an export run that
lost its build claim can only write its own key. The ledger (`dr_exports`)
records the key of the ready file; readers use the url they are given and never
construct keys. A build that loses its claim deletes its own upload; an export
run that finds every file ready deletes the other keys under the prefix the
ledger does not name (superseded builds). A release is only visible to readers
once it is published, and a published release's ledger never changes, so no
reader ever holds a url to a superseded file. Nothing else may be written under
`dr/<tag>/exports/`. `campfire dr purge` (refused while a build claim is live)
deletes the whole prefix (never with `--local`, whose database is local but
whose bucket is the shared one; `dr export --local` is refused for the same
reason).

The keys are **not layout products**: never registered in `storage_objects`,
never presignable through the storage routes. Readers obtain presigned urls from
`/api/v1/dr/<tag>/files`, which returns the release's files, each with
`stream`, `scope`, `sha256`, `size` and `rows` to verify against. They are the
same for every caller, and the route needs no key where the release pages are
public.

`<scope>` in the key is the scope name when it is already key-safe
(`[A-Za-z0-9._-]+`, as `public` is); any other name (component names carry
`/`, catalog names spaces) is sanitised to that alphabet **and suffixed with
`-` plus the first 8 hex digits of its md5**, so names that sanitise alike
(`CAT v1` / `CAT_v1`) still get distinct keys. The files route carries the
real name alongside the url, so a reader never inverts the mapping.

## Streams and scopes

A release is public. It holds the programs that were **public when the release
was frozen** (a program all of whose frozen spectra are public;
`dr_public_programs`), in one file per table with the scope `public`. A
proprietary program frozen at the same time is not exported with the release.

| stream | scope | rows |
|---|---|---|
| `objects` | `public` | every frozen object with a spectrum in a public program |
| `spectra` | `public` | frozen published spectra of the public programs |
| `line_fits` | `public` | frozen line fits of those spectra |
| `catalog_matches` | `public` | frozen cross-matches of those objects to external photometric catalogs, each with its photometry |
| `manifest` | `public` | NIRSpec finals + sidecars of the public programs |
| `manifest` | `<instrument>/<field>` | the published mosaics and field products of one imaging component: one instrument of the field. A field release holds every instrument of its field, so it has one such file per instrument (`nircam/<field>`, `miri/<field>`), and they make one `files` table |

P(z) sidecars are not in the manifest (they are key-only products the layout cannot
archive; the `catalog_matches` rows carry the catalog values).

A file is produced only when it has rows. Every file is visible to every
account that can read the release. Share-link accounts get nothing (the
`/api/v1` bearer routes refuse them).

One row per key. An object's program lists and aggregates (`n_targets`,
`n_spectra`, `gratings`, `observations`, `max_snr`, `max_exposure_time`) cover
its public programs only, as the live scoped sync returns to a caller holding
exactly those programs (`supabase/tests/check_dr_exports.sql`). Nothing names
a proprietary program or one of its spectra: `programs` and
`evidence_programs` list public programs, `reviewed_spectrum_ids` keeps public
spectra, and `redshift_auto_spectrum_id` is null when the spectrum the automatic redshift
was taken from is proprietary. The set of public programs is fixed at the freeze: a later change
of a program's access does not move it in or out. `public` is a reserved scope
name (the export refuses a release with a program slugged so).

A release frozen before this rule may carry per-program files in its ledger;
the files route no longer offers them.

Within a file rows are ordered by the stream's cursor (`objects`:
`object_name`; `spectra`: `spectrum_name`; `line_fits`: `spectrum_id`;
`catalog_matches`: `match_id`; `manifest`: `storage_key`), the order
`dr_export_rows` pages in.

## What a reader downloads: ECSV and FITS tables

The export files above are the format the API reads. A reader
downloading a table gets it as ECSV instead (`campfire/dr_ecsv.py`), built
once with the release; the release page redirects to that file. The bundle
holds each table a second time as a FITS binary table (`campfire/dr_fits.py`):
the same columns, units and descriptions (`TUNITn`, `TCOMMn`), a missing float
as NaN, a missing integer as `TNULLn` (-2^63), a missing boolean as the FITS
null of a logical. The tables and their columns are the release's **data
model**, `model/model.json` (shipped as `campfire/model.json` and read
through `campfire.model`): every column's type, unit and description, each
table's key, and how its rows are made (from an export stream, possibly
exploded, grouped or widened, or by a builder). A release carries it as
`docs/data-model.md` (`dr_ecsv.data_model_markdown`) and
`docs/data-model.json`, each ECSV column carries its unit and description,
and each table's header names the model (`spectroscopy/1`,
`imaging-field/1`). A release is not built while a column lacks a
description. Columns are named the same way in the export rows and in every
table: `<thing>_id` is a number and `<thing>_name` a name. The tables leave
out `needs_review`, `version` and `object_version`: a release is frozen only
when no object with a public spectrum needs review, and a fit's
`stale_redshift` says what the counters would. In the tables:

- a list column is a comma-separated string of its values (a list of numbers,
  `list<int64>` / `list<float64>` in the model, too); a timestamp is its ISO
  8601 text with the UTC offset;
- the line fits are two tables: `line_fits`, one row per fit, and `lines`,
  one row per fit and emission line with every per-line field (`spectrum_id`,
  `spectrum_name`, `fit_object_name`, `object_id`, `line`, then flux,
  equivalent width, continuum, kinematics, flags, blend and tie fields), a
  fit's lines in order of rest wavelength. They join on `spectrum_id`. The
  table's columns do not depend on which lines a release holds;
- the cross-matches are three tables, all from the `catalog_matches` stream:
  `catalog_matches`, one row per match; `photometry`, one row per match and
  band (`flux`, `flux_err`, `snr`, `mag`), in order of the band's wavelength;
  and `photometry_wide`, one row per match with `<band>_flux` and
  `<band>_flux_err` per band. Fluxes are in uJy: the export row's
  `flux_unit` is in no table. `photometry_bands` (each catalog's bands and
  their wavelengths) and `photometry_pz` (the P(z) curves) are built with the
  bundle;
- a missing value is an empty field. A key of an export row that the data
  model neither reads nor drops stops the build, naming the stream and the
  key: a new key is documented in the model (or dropped there) first;
- `files` is the file list a reader acts on, not the manifest's export row:
  `path` (the file's place in the release, the storage key without
  `data/products/`), `url` (`<download base>/<the release's copy's key>`, a
  key of the archive's public pool, `public/<sha256>/<relpath>`; a copy
  outside that pool has no address; the download host redirects that address
  to the portal's signed-out `/api/dr/file/<key>`, which redirects to a
  short-lived link in the object store),
  and `size_bytes` and `sha256` (hex) of the bytes as they download: the
  stamped copy of a stamped FITS, the stored `.gz` of a mosaic (the byte pass
  records both on the manifest row, `delivered_hash` / `delivered_size_bytes`,
  which the export row carries). A file whose copy is not made has neither
  address nor checksum;
- every file names its `instrument` (`nirspec`, or the imaging instrument of
  its component);
- a field release also has `mosaics`, one row per mosaic (instrument,
  telescope, field, tile, filter, pixel scale, epoch) with the path of each of
  its images (`sci_path`, `err_path`, `wht_path`, `srcmask_path`), built from
  the file list: a mosaic's manifest export row carries `mosaics`, a list of
  `{instrument, tile, filter, pixel_scale, extension, epoch}`. A list, because
  an epoch whose mosaic is the mosaic of all epochs is a second mosaic on the
  same file: it has its own row in `mosaics`, naming the same paths, and the
  file is in `files` once;
- a field release also has `mosaic_inputs`, one row per exposure that went
  into a mosaic (exposure name, visit, detector, date, `program_id`,
  `calibration_software_version`, `calibration_context`: for JWST the program
  number, the calibration pipeline's version and the CRDS context; the context
  is empty for a telescope whose calibration records none). It has no export
  stream: `campfire dr bundle` reads the release's copy of each mosaic
  manifest file (`<instrument>_mosaic_manifest`), checked against its sha256.
  A field is released only when every mosaic has a manifest of schema 2 or
  later, the first that names these;
- a field release also has `fields`, the field's record as it was frozen
  with the release (`dr_fields`): its center, filters, tiles, epochs, JWST
  programs and covered area.

`campfire dr bundle` writes each table of the data model this way into the
bundle (`tables/<table>.ecsv`, `tables/<table>.fits`) and uploads the ECSV on
its own (`dr/<tag>/bundle/<sha16>/<tag>_<table>.ecsv.gz`, recorded in
`dr_releases.bundle.tables`). The release page redirects every reader to that
file.

Beside the tables the bundle holds `release.json` (the release's facts; its
`install` is the client that opens the release, `pip install
campfire-jwst==X.Y.Z` with the first version that reads the data model, and a
field release's `contents` are keyed by component), the citation,
`LICENSE.txt` (CC BY 4.0), the data model as `docs/data-model.md` and
`docs/data-model.json`, `download.sh` and `SHA256SUMS`. `download.sh` needs
`curl` and a sha256 tool, nothing of CAMPFIRE: it reads the first four columns
of `tables/files.ecsv` (`path`, `url`, `size_bytes`, `sha256`, which must stay
the first four), saves each file at its path, verifies it, resumes, and takes
a shell pattern for a subset. `SHA256SUMS` covers every other file of the
bundle, the file list among them, so the bundle's own hash anchors every
product.

## Row shapes

Rows mirror the live `/api/v1/sync/*` rows of the same stream where a field
exists on both sides, so the client's sqlite loader applies with few changes.
Frozen-only fields are added; live-only operational fields (`updated_at`,
`created_at`, `lists`, tombstones) are absent.

### objects

`object_id` (the live `objects.object_id` at the freeze), `object_name` (the
public name), `field`, `ra`, `dec`, `programs`, `evidence_programs` (the file program),
`observations`, `gratings`, `filters` (the filters of those spectra),
`n_targets`, `n_spectra`,
`max_snr`, `max_exposure_time` (these aggregates scoped to the file program),
`photo_z`, `photo_z_err_lo`, `photo_z_err_hi`, `has_photometry`,
`redshift_auto_spectrum_id` (the automatic redshift's source spectrum, when it is one of
the release's; empty when it is a spectrum outside the release),
`redshift_auto`, `redshift_inspected`, `redshift`, `redshift_quality`,
`inspected_used_auto`, `redshift_source`,
`last_inspected_at`, `last_inspected_by` (the inspector's name), `version`, `is_active` (always
true), `needs_review`, `reviewed_spectrum_ids` (the public spectra among the
review state at the freeze). `photo_z*` / `has_photometry` are the live
cross-match fields as they stood at the freeze.

**Redshift, grade and where they come from.** An object's `redshift`,
`redshift_inspected`, `redshift_auto`, `redshift_quality` and inspection
fields are the collaboration's, exactly as they stood at the freeze, whichever
spectra they rest on, including spectra of programs the release does not hold.
`redshift_source` says whether the release holds the evidence
(`dr_object_redshift_source`, `supabase/tests/check_dr_redshift_source.sql`):

| `redshift_source` | meaning |
|---|---|
| a spectrum's name (`spectra.spectrum_name`) | the redshift is that spectrum's automatic redshift, and the spectrum is in the release |
| `manual` | an inspector set it (typed it, or accepted an automatic value that no current spectrum still carries) |
| `external` | it cannot be traced to a spectrum in the release: it is the automatic redshift of a spectrum outside the release, or an inspector set it with spectra outside the release in view and no release spectrum's automatic redshift agrees within 1% in (1+z) |
| empty | the object has no redshift |

"Spectra outside the release in view" means the sign-off set names a spectrum
that is not one of the object's spectra in the release, or no set is recorded
and the object has spectra of other programs. A reader who wants only
redshifts they can check against the release's own spectra leaves out
`external`.

The program lists, the aggregates, `reviewed_spectrum_ids` and
`redshift_auto_spectrum_id` describe what is in the release and name its spectra
only. Every line fit of a public program is published as it stood at the
freeze.

### spectra

`spectrum_id` (live `spectra.spectrum_id`), `spectrum_name` (the text key),
`target_name`, `object_id` and `object_name` (the object's number and public
name, null when the spectrum's target had no active object), `grating`,
`filter` (the NIRSpec filter, #683;
null in releases frozen before the column was backfilled), `fits_path`, `file_hash`,
`science_hash`, `file_size`, `signal_to_noise`, `exposure_time`,
`cfpipe_version`, `crds_context`, `jwst_version`, `date_obs`, `reduced_at`,
`redshift_auto`, `chi2_min`, `confidence`, `dq_flags`, `program_slug`,
`observation`, `field`.

### line_fits

`spectrum_id` (live `spectra.spectrum_id`), `spectrum_name` (the text key),
`target_name`, `grating`, `program_slug`, `observation`, `fit_object_name`
(the name of the object the fit's redshift came from), `object_version`,
`z_used`, `z_source`, `z_quality`, `z_fit`, `z_fit_err`, `dv`, `dv_err`,
`sigma_v`, `sigma_v_err`, `kin_source`, `n_lines`, `n_detected`, `n_broad`,
`chi2`, `dof`, `lines`, `fit_version`, `cfpipe_version`, `f_lsf`,
`spectrum_hash`, `spectrum_science_hash`, `fitted_at`, `stale_redshift`,
`stale_spectrum` (both evaluated at the freeze). `lines` is
`{line: record}`, each record the line's fields and its `object_id` (the
object of the fitted spectrum).

### catalog_matches

`match_id` (live `catalog_matches.match_id`), `object_id` (live
`objects.object_id`), `programs` (`[<file program>]`, as on the objects
stream), `field`, `catalog_name`, `catalog_id`, `ra`, `dec`,
`match_distance_arcsec`, `photometry` (`{flux_unit: "uJy", bands: {band:
{flux, flux_err, snr, mag, wav, wav_min, wav_max}}}`, the wavelengths only
where the band has one), `photo_z`, `photo_z_err_lo`, `photo_z_err_hi`,
`has_pz`.

### manifest

`storage_key` (the live key at the freeze), `component`, `program_slug`,
`field`, `product_type`, `spectrum_name` (null for field-level rows),
`backend`, `bucket`, `content_hash`, `science_hash`, `size_bytes`,
`archive_key` (the content-addressed archive copy, set by the byte pass),
`byte_state` (`pending` | `copied` | `stamped` | `failed`), `stamped_hash`
(whole-file hash of the stamped archive bytes). A reader downloads
`archive_key` when `byte_state` is `copied` or `stamped`, else the live key.
Field-level components also carry the field's exposure maps, their renders, the
layout plot, the mosaic thumbnails / quick-looks, each mosaic's manifest and
the alignment catalog (product types `<instrument>_expmap`,
`<instrument>_expmap_plot`, `<instrument>_layout`,
`<instrument>_mosaic_thumbnail`, `<instrument>_mosaic_quicklook`,
`<instrument>_mosaic_manifest`, `<instrument>_align_catalog`). A mosaic's
file also carries `mosaics`: which mosaics it is (see `mosaics` above). The
release page document's figures
(`dr_manifest` component `page`, product type `dr_page_asset`, content-addressed
under `dr/<tag>/page/<first 16 hex of the sha256>/<name>`, never overwritten) are
not exported: they belong to the release page, not the catalog.

## Ledger and lifecycle

`dr_exports` holds one row per (tag, stream, partition = scope): `storage_key`,
`sha256` ("sha256:<hex>" of the gzip bytes), `size_bytes`, `rows`, `state`
(`pending` | `building` | `ready` | `failed`), `built_at`, `error`. The builder
is resumable: a run rebuilds only rows that are not `ready`.

The release state is derived from the ledger and the member byte states after
every write (`dr_derive_state`): `frozen` (nothing built) → `exporting` (files
pending) → `exported` (every file ready) → `copying` (byte pass under way) →
`ready` (every file ready **and** every manifest entry copied or stamped). The
normal order is freeze → archive (`campfire dr archive`, the byte pass) → export
(`campfire dr build` runs the three), so the manifest files are built once,
already carrying the archive keys. A byte pass run after an export changes
manifest rows (`archive_key`, `byte_state`, `stamped_hash`), so it invalidates
the `manifest` files it touches (`dr_export_invalidate`) and the next `campfire
dr export` rebuilds exactly those; a release is published only from `ready`, so
a reader of a published release always sees manifest files that carry the
archive keys. The files route's `complete`
flag is false while any file is pending.

## Local store (the reader's side, P5-1)

`campfire pull --dr <tag>` (`campfire.dr_store.load_release`) lands a release under
`$CAMPFIRE_ROOT/dr/<tag>/`:

```
release.json                    the files route's answer and the bundle's release.json (authors, DOI, data
                                model), the bundle kept (sha256), held_programs, loaded_at, store_layout
README.md                       the citation sentence and the facts behind it (rewritten on every load)
bundle/campfire-<tag>.tar.gz    the release bundle as fetched
meta/campfire.db                the release store, built from the kept bundle
products/<relpath>              the bytes, placed by the layout contract from the storage key
```

A release is its public tables, and the bundle carries them. The reader asks
`/api/v1/dr/<tag>/files` for the release's record, signed out where the release
pages are public, with the caller's credentials when this machine holds some;
its `bundle` (`url`, `sha256`, `size_bytes`) names the bundle to whoever the
route answers. With a server that does not answer it, the reader follows
`/api/dr/bundle?tag=<tag>`, whose redirect's key names the first 16 hex digits
of the bundle's sha256. A kept bundle that matches is not fetched again, a
fetched one is checked against the hash, and every member is checked against
`SHA256SUMS`. A release of an export format or a data
model the client does not read is refused before anything is written, naming
the release's data model and the client's.

The store is derived from the kept bundle and nothing else. Its tables are the
bundle's `tables/*.ecsv` with the columns and types of the bundle's
`docs/data-model.json` (the release's data model, never today's), plus, on the
six tables the client's queries read, the live mirror's own columns, filled
from the release's tables (an object's target names, a fit's field, a match's
object name, a band's wavelength). The `files` table becomes `storage_objects`
(the byte pull's plan; `content_hash` is the sha256 of the bytes a reader
downloads; for a gzipped file, which lands decompressed, the frozen hash of
the decompressed file, `files.decompressed_sha256`) and
`release_manifest` (address, stamp state, frozen and stamped hashes; read by the
byte pull, `campfire identify` and `campfire provenance check`). A store built
with another layout (another client) is rebuilt from the kept bundle when it is
opened, with no network, the `storage_objects.local_*` columns (what is on disk)
carried across. The live mirror's purge, tombstone and schema-mismatch logic
never touch a release store.

`Campfire(dr=tag)` reads this store and nothing else (design §4.7: it fails
closed, `DRModeError`, on every live branch).

The bytes (`campfire pull --dr <tag> --obs ... | --program ... | --field ... | --all`,
P5-2) go through the same download engine as a live pull, planned from the
release store's `storage_objects`, fetched from the addresses the release's file
list gives (its public pool, served signed out; no presign, no account),
verified against the hash the store carries and recorded on the release store,
so an interrupted pull resumes at file granularity. A file the list gives no
address is skipped and reported. The live tree and the live mirror are never
touched. `GET /api/v1/dr` lists the releases a caller may read (`campfire dr
list`); `POST /api/v1/identify` answers what the archive knows about a file's
bytes (`campfire identify`, `identify_files`).


## The proprietary data of a pulled release

A signed-in pull (`campfire.dr_member`) also fetches the release's proprietary
data: the programs the caller has access to that were proprietary at the
freeze, as that account reads them. The routes are
`GET /api/v1/dr/<tag>/snapshot` (`snapshot_summary`) and
`GET /api/v1/dr/<tag>/snapshot/<table>` (keyset pages of `snapshot_query`).
Both run as the caller under the row rules of the release's proprietary data,
and return the rows the portal shows with "Include proprietary data". The
proprietary data of a release is only for an admin or a user with access to a
program proprietary at its freeze; to anyone else the routes answer 404, as
for a release with none. It keeps the visibility of its freeze: a program
proprietary then remains visible only to users with access, even once it is
public in the live archive. Access is as it is today, not as it was at the
freeze.

The programs fetched are those of the summary that are not public programs of
the release. Then come the rows of `programs`, `observations`, `spectra`,
`targets` and `manifest` of those programs, the `objects` of those targets, the
`line_fits` / `lines` of those spectra, the `catalog_matches` / `photometry` of
those objects and the `shutters` of those targets. They are kept as fetched:

```
proprietary/<table>.jsonl.gz    the rows fetched, one file per table
proprietary/fetched.json        fetched_at, programs, rows and sha256 per file, the summary's totals
meta/campfire-proprietary.db    the release's store with these rows added
```

The rows are mapped onto the release's tables as the builder maps the frozen
rows (joins as in `dr_export_rows`, columns read where `campfire.model` reads
them, the file list through `dr_bundle.file_rows`); every table that takes rows
gets `release_part` (`public` / `proprietary`). The `objects` rows come scoped
by the server to what the caller reads (lists, counts, S/N and exposure over
the public spectra and the caller's own; spectrum identifiers the caller
cannot read are masked; the search text, also the caller's, is not kept). An
object the release holds takes the fetched row; a row of any other table the
release holds stays the release's. The proprietary data has no
`objects.filters`, `objects.redshift_source`, `photometry_bands`,
`photometry_wide` or `photometry_pz`. These rows have no public checksum:
`fetched.json` records what was received, and a rebuild checks the kept files
against it. A pull signed out, or with `--public-only`, leaves proprietary data
pulled earlier as it is.

## Citation and provenance files (P5-3)

`GET /api/v1/dr` and `/dr/<tag>/files` answer a per-program roster as `programs`:
`{slug: {is_public, spectra, cfpipe_versions, crds_contexts}}` for the programs
public at the freeze (the set the DOI record holds) plus the caller's own, from
`dr_program_roster(tag, slugs)` under the principal's program set. It is computed
per call and never stored on the release row, which every account and the public
reader role read whole. `campfire cite TAG` /
`Campfire(dr=TAG).cite()` (`campfire/cite.py`) build the sentence of design §4.5
from the release record, the programs the reader holds (those of the pulled release's tables,
`held_programs`; else the `spectra` stream's scopes of the files route's
answer) and that roster: public programs are cited
through the DOI, the others described with the pipeline versions they were
reduced with (exact from the pulled store's `spectra`, else the roster's union).
A live client answers "generate a provenance file".

A provenance file (`campfire provenance`, `campfire/provenance.py`, format
`campfire-provenance/2`) is JSON:

```
format, created_at, client_version, base_url, channel ("live"), latest_dr, last_synced_at,
selection: {lists, observations, programs, objects},
objects: [{object_name, version, redshift, redshift_auto, redshift_inspected, redshift_quality,
           field, programs, last_inspected_at, last_data_change_at}],
files:   [{storage_key, spectrum_name, object_name, observation, program_slug, field, grating,
           cfpipe_version, crds_context, reduced_at, server_hash, science_hash, size_bytes,
           local_path, sha256, local_science_hash, in_releases}],
summary: {objects, files, files_on_disk}
```

`sha256` is the hash of the bytes on the author's disk at writing time (null when
the file is not there), `server_hash` the registry's; `in_releases` the pulled
releases on that machine holding those bytes or that science. Nothing is sent
anywhere. Version 2 renamed `spectrum_id` / `object_id` (they held names) to
`spectrum_name` / `object_name`; a version-1 file is read under the new keys. `campfire provenance check FILE [--dr TAG] [--offline]` re-hashes the
files (`ok` / `modified` / `missing` / `not-recorded`), asks `identify` about the
recorded bytes (the archive's sentence per file), compares the science hashes
against a pulled release's `release_manifest`, and reports objects whose version
or redshift moved in the live mirror.

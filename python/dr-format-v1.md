# Data-release export format, version 1

The on-disk shape of a CAMPFIRE data release (DR), as written by `campfire dr
export` (on the admin's machine, `python/campfire/dr_export.py`) and read by
`campfire pull --dr` and `Campfire(dr=...)`. `dr_releases.dr_format_version`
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
same for every caller.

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
| `photometry` | `public` | frozen photometry rows of those objects |
| `manifest` | `public` | NIRSpec finals + sidecars of the public programs |
| `manifest` | `nircam/<field>` | the published mosaics of the field component |

P(z) sidecars are not in the manifest (they are key-only products the layout cannot
archive; the `photometry` rows carry the catalog values).

A file is produced only when it has rows. Every file is visible to every
account that can read the release. Share-link accounts get nothing (the
`/api/v1` bearer routes refuse them).

One row per id. An object's program lists and aggregates (`n_targets`,
`n_spectra`, `gratings`, `observations`, `max_snr`, `max_exposure_time`) cover
its public programs only, as the live scoped sync returns to a caller holding
exactly those programs (`supabase/tests/check_dr_exports.sql`). Nothing names
a proprietary program or one of its spectra: `programs` and
`evidence_programs` list public programs, `reviewed_spectrum_ids` keeps public
spectra, and `z_source_spectrum_id` is null when the anchor spectrum is
proprietary. The set of public programs is fixed at the freeze: a later change
of a program's access does not move it in or out. `public` is a reserved scope
name (the export refuses a release with a program slugged so).

A release frozen before this rule may carry per-program files in its ledger;
the files route no longer offers them.

Within a file rows are ordered by the stream's key (`objects`: `object_id`
name; `spectra`: `spectrum_id`; `line_fits`: `spectrum_id`; `photometry`: `id`;
`manifest`: `storage_key`), the order `dr_export_rows` pages in.

## What a reader downloads: ECSV

The export files above are the format the client and the API read. A reader
downloading a table gets it as ECSV instead (`campfire/dr_ecsv.py`), built
once with the release; the release page redirects to that file. The columns
are declared in `campfire/dr_tables.json`:

- a list column is a comma-separated string;
- `line_fits` has one set of columns per emission line (`<line>_flux`,
  `_flux_err`, `_snr`, `_ew_rest`, `_ew_rest_err`, `_cont`, `_cont_err`, `_dv`,
  `_dv_err`, `_sigma_v`, `_sigma_v_err`, `_wave_obs`, `_flags`), lines in order
  of rest wavelength; the remaining per-line fields stay in the export file;
- `photometry` has `<band>_flux` and `<band>_flux_err` per band and a
  `flux_unit` column;
- a missing value is an empty field; a column the declaration does not know
  is kept after the declared ones.

`campfire dr bundle` writes each table of the `public` files this way into the
bundle (`tables/<table>.ecsv`) and uploads it on its own
(`dr/<tag>/bundle/<sha16>/<tag>_<table>.ecsv.gz`, recorded in
`dr_releases.bundle.tables`). The release page redirects a reader of public
data to that file, and builds the same table on request for a reader who also
holds proprietary programs, from the merged rows.

## Row shapes

Rows mirror the live `/api/v1/sync/*` rows of the same stream where a field
exists on both sides, so the client's sqlite loader applies with few changes.
Frozen-only fields are added; live-only operational fields (`updated_at`,
`created_at`, `lists`, tombstones) are absent.

### objects

`id` (the live `objects.id` at the freeze), `object_id` (the public name),
`field`, `ra`, `dec`, `programs`, `evidence_programs` (the file program),
`observations`, `gratings`, `n_targets`, `n_spectra`,
`max_snr`, `max_exposure_time` (the six scoped to the file program),
`photo_z`, `photo_z_err_lo`, `photo_z_err_hi`, `has_photometry`,
`z_source_spectrum_id` (the redshift anchor among the object's public spectra),
`redshift_auto`, `redshift_inspected`, `redshift`, `redshift_quality`,
`inspected_used_auto`, `redshift_evidence`, `redshift_evidence_spectrum_id`,
`last_inspected_at`, `last_inspected_by`, `version`, `is_active` (always
true), `needs_review`, `reviewed_spectrum_ids` (the public spectra among the
review state at the freeze). `photo_z*` / `has_photometry` are the live
cross-match fields as they stood at the freeze.

**Objects whose inspection may rest on spectra outside the release.** An
object is published as it stood at the freeze, with `redshift_evidence` =
`public` when it carries a grade, unless it is *judged*: it also has spectra
from a proprietary program, or its sign-off set names a spectrum that is not
one of its public spectra in the release (a proprietary or revoked spectrum
that has since left the object). A judged object is published under the
evidence rule (`dr_public_overrides`,
`supabase/tests/check_dr_public_projection.sql`): the release does not publish
a redshift whose evidence is not in it.

| `redshift_evidence` | when | what the row carries |
|---|---|---|
| `public` | every spectrum in view at sign-off is one of its public spectra | the inspected redshift and grade, unchanged |
| `corroborated` | otherwise, and a public spectrum's automatic redshift agrees within 1% in (1+z) | the inspected redshift and grade, unchanged; `redshift_evidence_spectrum_id` names the agreeing spectrum |
| `withheld` | neither | no inspected redshift, grade 0, the automatic redshift of its public spectra |
| null | not inspected | the automatic redshift of its public spectra |

A grade of 1 (no redshift can be determined) is always kept. A sign-off set
that is missing or empty is not the first case. For a judged object
`redshift_auto` and `z_source_spectrum_id` are the automatic-redshift rule
over its public spectra, so the value is always that of the named anchor.

**Line fits follow the published redshift.** A line fit records the redshift
it was made at (`z_used`; `ZUSED` in its file, to six decimals). For a judged
object a fit is published only when that redshift is the one the release
publishes for the object: a fit made at a withheld or an earlier redshift is
left out of `line_fits`, and its files out of `manifest`; a fit already made
at the published redshift stays. Fits of every other object are published as
frozen.

### spectra

`id` (live `spectra.id`), `spectrum_id` (the text key), `target_id`,
`object_id` (the object's public name, null when the spectrum's target had no
active object), `object_db_id`, `grating`, `filter` (the NIRSpec filter, #683;
null in releases frozen before the column was backfilled), `fits_path`, `file_hash`,
`science_hash`, `file_size`, `signal_to_noise`, `exposure_time`,
`cfpipe_version`, `crds_context`, `jwst_version`, `date_obs`, `reduced_at`,
`redshift_auto`, `chi2_min`, `confidence`, `dq_flags`, `program_slug`,
`observation`, `field`.

### line_fits

`spectrum_id` (live `spectra.id`), `spectrum_name` (the text key), `target_id`,
`grating`, `program_slug`, `observation`, `object_id` (name), `object_version`,
`z_used`, `z_source`, `z_quality`, `z_fit`, `z_fit_err`, `dv`, `dv_err`,
`sigma_v`, `sigma_v_err`, `kin_source`, `n_lines`, `n_detected`, `n_broad`,
`chi2`, `dof`, `lines`, `fit_version`, `cfpipe_version`, `f_lsf`,
`spectrum_hash`, `spectrum_science_hash`, `fitted_at`, `stale_redshift`,
`stale_spectrum` (both evaluated inside the freeze snapshot).

### photometry

`id` (live `catalog_matches.id`), `object_id` (live `objects.id`),
`programs` (`[<file program>]`, as on the objects stream), `field`, `catalog_name`, `catalog_id`,
`ra`, `dec`, `match_distance_arcsec`, `photometry`, `photo_z`,
`photo_z_err_lo`, `photo_z_err_hi`, `has_pz`.

### manifest

`storage_key` (the live key at the freeze), `component`, `program_slug`,
`field`, `product_type`, `spectrum_id` (text key; null for field-level rows),
`backend`, `bucket`, `content_hash`, `science_hash`, `size_bytes`,
`archive_key` (the content-addressed archive copy, set by the byte pass),
`byte_state` (`pending` | `copied` | `stamped` | `failed`), `stamped_hash`
(whole-file hash of the stamped archive bytes). A reader downloads
`archive_key` when `byte_state` is `copied` or `stamped`, else the live key.
Field-level components also carry the field's exposure maps, their renders, the
layout plot and the mosaic thumbnails / quick-looks (product types
`nircam_expmap`, `nircam_expmap_plot`, `nircam_layout`, `nircam_mosaic_thumbnail`,
`nircam_mosaic_quicklook`; P6b-3). The release page document's figures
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
release.json                       the files route's answer + loaded_at, schema_version, the files
README.md                          the citation sentence and the facts behind it (rewritten on every load)
exports/<stream>/<scope>.jsonl.gz  the export files as fetched (scope named by the key rule above)
meta/campfire.db                   a LocalStore (the live mirror's DDL) + release_manifest
products/<relpath>                 the bytes, placed by the layout contract from the live storage_key
```

A file already on disk that verifies (sha256 + size from the files route) is kept;
one that does not is fetched again. The store is derived from the kept files and
nothing else: it is rebuilt from them whenever the set of files changes (a program
granted or lost) or the client's `SCHEMA_VERSION` moved, with the
`storage_objects.local_*` columns (what is on disk) carried across. The live
mirror's purge, tombstone and schema-mismatch-delete logic never touch a release
store. A release of a format version the client does not know is refused before
anything is written.

Merging a stream's files into one table:

- **objects**: one row per `id`; `programs` / `evidence_programs` /
  `reviewed_spectrum_ids` unioned, `z_source_spectrum_id` the non-null copy; the
  six scoped aggregates plus `member_target_ids` recomputed over the `spectra` rows
  held (the reader holds every published spectrum of its programs, so the result
  describes exactly its view of the release).
- **spectra**, **line_fits**: one row per id; a fit takes the `field` of its
  spectrum.
- **photometry**: one row per `id`, keyed by the object's name (the live stream's
  key), `programs` dropped.
- **manifest**: kept whole in `release_manifest` (archive key, byte state, stamped
  hash, for the byte pull), and mirrored into `storage_objects` so the live-shaped
  code (`get_spectrum`, `find_local_path`) resolves a spectrum's file: there
  `content_hash` is the hash of the bytes a reader of the release gets, the
  `stamped_hash` of a stamped member, the live `content_hash` otherwise.

`Campfire(dr=tag)` reads this store and nothing else (design §4.7: it fails
closed, `DRModeError`, on every live branch).

The bytes (`campfire pull --dr <tag> --obs ... | --program ... | --field ... | --all`,
P5-2) go through the same download engine as a live pull, planned from the
release store's `storage_objects`, presigned with `?dr=<tag>` (the storage
presign route answers with the release's archived copies, members the release
does not hold archived omitted), verified against the hash the store carries
(the stamped bytes' hash for a stamped member) and recorded on the release
store, so an interrupted pull resumes at file granularity. The live tree and
the live mirror are never touched. `GET /api/v1/dr` lists the releases a caller
may read (`campfire dr list`); `POST /api/v1/identify` answers what the archive
knows about a file's bytes (`campfire identify`, `identify_files`).


## Citation and provenance files (P5-3)

`GET /api/v1/dr` and `/dr/<tag>/files` answer a per-program roster as `programs`:
`{slug: {is_public, spectra, cfpipe_versions, crds_contexts}}` for the programs
public at the freeze (the set the DOI record holds) plus the caller's own, from
`dr_program_roster(tag, slugs)` under the principal's program set. It is computed
per call and never stored on the release row, which every account and the public
reader role read whole. `campfire cite TAG` /
`Campfire(dr=TAG).cite()` (`campfire/cite.py`) build the sentence of design §4.5
from the release record, the programs the reader holds (the `spectra` stream's
scopes of the files route's answer) and that roster: public programs are cited
through the DOI, the others described with the pipeline versions they were
reduced with (exact from the pulled store's `spectra`, else the roster's union).
A live client answers "generate a provenance file".

A provenance file (`campfire provenance`, `campfire/provenance.py`, format
`campfire-provenance/1`) is JSON:

```
format, created_at, client_version, base_url, channel ("live"), latest_dr, last_synced_at,
selection: {lists, observations, programs, objects},
objects: [{object_id, version, redshift, redshift_auto, redshift_inspected, redshift_quality,
           field, programs, last_inspected_at, last_data_change_at}],
files:   [{storage_key, spectrum_id, object_id, observation, program_slug, field, grating,
           cfpipe_version, crds_context, reduced_at, server_hash, science_hash, size_bytes,
           local_path, sha256, local_science_hash, in_releases}],
summary: {objects, files, files_on_disk}
```

`sha256` is the hash of the bytes on the author's disk at writing time (null when
the file is not there), `server_hash` the registry's; `in_releases` the pulled
releases on that machine holding those bytes or that science. Nothing is sent
anywhere. `campfire provenance check FILE [--dr TAG] [--offline]` re-hashes the
files (`ok` / `modified` / `missing` / `not-recorded`), asks `identify` about the
recorded bytes (the archive's sentence per file), compares the science hashes
against a pulled release's `release_manifest`, and reports objects whose version
or redshift moved in the live mirror.

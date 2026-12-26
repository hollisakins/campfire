# CAMPFIRE client changelog

Changes to the `campfire` Python client and CLI (`python/`) that users notice:
new commands and options, changed behavior, fixes, and when an upgrade is
required.

Versions are git tags of the form `campfire-vX.Y.Z`. A PR that changes the
client adds an entry under `## Unreleased` and leaves the version alone;
`scripts/release-pr.sh --client X.Y.Z` writes the version and renames the
section when the release goes to `main`. When that PR merges, the tag is
created and the release is published to PyPI as `campfire-jwst` (with
`campfire-layout` at the same version). Install a specific release:

```
pip install campfire-jwst==X.Y.Z
```

## Unreleased

- **SQL from the client.** `campfire sql "SELECT ..."` (`--csv`, `--json`, `-`
  for standard input) and `Campfire.sql(query)` run one `SELECT` on the server
  and return its rows, up to 50,000. They read what your account can read,
  proprietary programs included. This replaces the passwordless Postgres login
  at `db.campfire-jwst.org`, which is retired.
- **Which exposures cover a position, and their WCS.** `cf.query_exposures(ra,
  dec, radius=..., fields=..., filters=..., instruments=...)` lists the
  calibrated imaging exposures there, and `cf.exposure_wcs(row)` makes an
  astropy WCS of one without downloading it. Both read the new SQL tables
  `exposures` and `wcs_lookup_tables`. Deploys of imaging record the WCS and
  exposure time of every exposure (#309).
- **What each mosaic was built from, with the WCS of every exposure.** The new
  SQL table `mosaic_inputs` lists the exposures of each live mosaic and the WCS
  each was drizzled with; an imaging release's `mosaic_inputs` table has the
  same columns. `cf.exposure_wcs(row)` takes a row of either. Deploys of imaging
  record it (#562).
- **An account that reads the data releases gets the newest one by default.**
  `campfire sync` fetches its catalog, `campfire pull` takes its files (for
  imaging, each field's newest release), and `Campfire()` reads it and prints
  its tag. Accounts that read the live catalog see no change. Name the release
  (`Campfire(dr=tag)`, `--dr`) in work you publish: the newest one changes. A
  live route that refuses such an account raises `ReleasesOnly` (an
  `AuthenticationError`).
- **A first sync that fails no longer looks like an empty catalog.**
  `Campfire()` reads the local catalog once a sync has filled it, and
  `Campfire(data_dir=...).sync()` writes there instead of the default directory.
- **On a data release, `get_object()` and `get_spectrum()` return `None` for a
  name it does not hold**, as the documentation says. A `tags` filter raises
  `DRModeError` instead of returning nothing, and the errors say what a release
  lacks.
- **`campfire status` lists the data releases on the machine.**
- **`campfire pull` with an API key no longer ends in an error** about a browser
  login after the download succeeded.
- **A release's copy of the docs leaves out what is about the live catalog**
  (`campfire dr release`).
- **The data-quality flags are replaced by one mark, `do_not_use`.** An
  inspector sets it on a spectrum that should not be used for measurements,
  whatever its redshift quality. `query_spectra(do_not_use=False)` leaves the
  marked spectra out, `True` returns only those; `query_objects` takes it too.
  `DQFlags`, `FlagQuery`, `list_flags`, `decode_flags`, `encode_flags`, the
  `dq_flags` argument and the `dq_flags` column are gone (#50).
- **Every spectrum says what it covers and how it was made**: `wave_min` and
  `wave_max`, the detector gap (`gap_min`, `gap_max`), `extraction`, and
  whether a shutter was stuck closed or the background nods were set by hand
  (`has_stuck_shutter`, `has_bkg_override`), in `query_spectra`, on `Spectrum`
  and in `meta/spectra.csv` (#50).
- **This client reads catalog model 3.** The local catalog is rebuilt at the
  next `campfire sync`; downloaded files stay.
- **Tags can be created, edited and deleted from Python.** `cf.create_tag`,
  `cf.edit_tag` and `cf.delete_tag`, and `campfire tag create | edit | delete`,
  work on tags you created. A new tag is private. `edit_tag` changes the name,
  description and visibility; color, icon, slug and sharing stay in the portal.
  `delete_tag` refuses a tag that still holds objects without `force=True`, and
  the command asks first (#61). They need a server with the new routes.
- **`campfire sync` works after a tag's short name is changed in the portal.** It
  stopped with `UNIQUE constraint failed: object_lists.id` on every machine that
  already had the tag. The tag's objects now follow it to the new name.
- **A deleted tag leaves the local catalog at the next sync**, as does one that
  was made private. `cf.get_tags()` listed it forever. A tag that was made
  public or shared with you now arrives with its objects, where it was empty
  until those objects changed or `campfire sync --full`.
- **The old R2 data bucket is gone from the client.** Data files have lived on
  OSN since July. The settings of the bucket before it (`CAMPFIRE_S3_*`,
  `CAMPFIRE_R2_*` and the `[r2]` block of `deploy.toml`) are no longer read:
  a machine with its own write keys sets `CAMPFIRE_S3_OSN_*` or `[r2_osn]`.
  The map tiles' settings (`CAMPFIRE_S3_TILES_*`, `[r2_tiles]`) are unchanged.
  `campfire deploy remove` no longer needs R2 keys, `campfire verify --cloud`
  checks the OSN bucket only, and `drop-local` counts only files on OSN as
  safe to delete (#371).
- **Several machines can use one `$CAMPFIRE_ROOT` at the same time.** Two
  `campfire` commands on different hosts of a shared network drive could corrupt
  the local index (`meta/campfire.db`), or lose what one of them recorded. The
  index no longer uses SQLite's WAL mode, which works on one host only, and
  processes take turns writing with a lock file (`campfire.db.lock`), held for
  one transaction (#575). An existing index is converted the first time it is
  opened. Update the client on every machine that shares it: an older one
  switches it back.
- **`Campfire()` opens an index you may only read.** The client no longer needs
  write permission on `$CAMPFIRE_ROOT/meta` to answer queries.
- **`push` and `deploy` leave out excluded sources.** An observation can now
  exclude sources from its reduction (`exclude_source_ids` and `source_ids` in
  `observations.toml`). Files an earlier run made of them are not published,
  even if they are still on disk and in the summary.
- **`campfire deploy objects rebuild` keeps deleted comments with their object**,
  so they can still be restored (#923).
- **`campfire deploy objects rebuild` keeps every comment of a large field.**
  In a field with more objects than the server returns in one response (5,000),
  the comments on the others lost their object and disappeared.
- **`campfire fitsgl build` no longer points to `/prototype/fitsgl`**, a portal
  page that is gone. `fitsgl serve` shows the dataset.
- **A FitsGL dataset with no RGB view opens north up.** `campfire fitsgl
  build` switched north-up off for a field with fewer than three RGB bands;
  it now leaves the orientation to the viewer, as for every other field
  (#815). A dataset already deployed changes when it is rebuilt and deployed
  again.
- **`push` and `deploy` upload exposures whose errors alone changed.** An
  exposure with new variances but the same pixels, DQ and WCS counted as
  unchanged, so the archive kept the old ones. The `ERR` and `VAR_*` arrays are
  now compared too. The first push of each field reads every exposure once,
  and uploads those re-saved since their upload: it cannot tell whether their
  errors changed. The check is stored in a new database column
  (`storage_objects.err_hash`); until a server has it, each machine relies on
  its own record.
- **`push` and `deploy` notice files rewritten while they run.** If `cfpipe`
  replaced a file during a push, the new version could be recorded as uploaded
  when the archive had the old one, so it was never sent, and `drop-local`
  could delete the only copy. Such a file now fails ("rewritten on disk ...
  push again") or, if it was rewritten after its upload, is sent by the next
  push.
- **`drop-local` keeps files that changed since their last deploy.** It deleted
  a local file once *any* version of it had been deployed, so a new local
  reduction could be lost. It now hashes every file and deletes only those
  identical to their cloud copy, which makes a large field slower. An exposure
  re-saved since its deploy is kept even when its pixels and WCS are the same,
  since its variance arrays may differ. `--verify` is still accepted and has no
  effect. The restore hint shows the current `campfire pull` syntax.
- **`drop-local` clears large fields and observations completely.** It read
  only as many registered files as the server returns in one response (5,000),
  and left the rest on disk without a word (#929).
- **`campfire pull` keeps files changed on this machine.** A pull replaced any
  file that differed from the server's, so a new local reduction was
  overwritten by the older deployed one, with no copy kept: by `pull --stale`,
  and by a plain `campfire pull` of the observation. The client now records the
  version each file was last downloaded or pushed as, and replaces a file only
  if it still is that version. It checks the file's contents before replacing
  it, not its size or date. Files changed here are kept and listed; `--force`
  (`cf.download(force=True)`) takes the archive's version and moves yours to
  `.superseded/`. `pull --stale` fetches only the files the server updated, no
  longer everything in their observations. `sync` and `status` count files
  updated on the server and files modified here separately, and
  `campfire verify` reports `changed` in place of `mismatched`. The local
  database is rebuilt once, keeping the record of downloaded and pushed files,
  and the next sync is a full one. A file already out of date at that point
  has no recorded version, so it is kept until a pull with `--force`.
- **Deploy: redeploying over a revoked deployment publishes its spectra.** The
  deployment was recorded as published while spectra that existed before kept
  their `revoked` (or `draft`) status and stayed hidden. A normal deploy now
  publishes every spectrum it writes, and the plan says how many were hidden.
  Revoked spectra that are not in the new reduction stay revoked.
- **Deploy: a prune that cannot delete files no longer stops the deploy.** A
  login-mode deploy has no OSN write keys, so it crashed at the prune and
  skipped the shutters, the object reconcile and completion. The files are now
  left and reported, and the next deploy from a machine with the keys removes
  them. When the bucket refuses a delete during a prune, the message no longer
  suggests `campfire deploy remove`, which deletes the whole observation.
- **Sync: rows deleted on the server leave the local catalog.** An incremental
  `campfire sync` kept spectra, files, photometry and line fits that `deploy
  remove` or a redeploy's prune had deleted, and `campfire pull` then listed
  the files as "no access". It now reads the server's deletion journal. The
  journal reaches back a few days: a sync after a longer gap, and the first
  one with this version, is a full one.
- **`deploy lines` works on pulled observations.** It needed the
  `_summary.ecsv` that only a local reduction has. Without one it publishes
  the `_lines.fits` products on disk (`--source-ids` still narrows them),
  under the program the catalog has for the observation.
- **An API-key login says why it cannot deploy.** `campfire deploy` and
  `campfire config` answered "Not logged in" to someone signed in with an API
  key. They now say that these commands need a browser login, which also works
  from a machine without a browser (`campfire login --browser`).
- **Deploy: NIRSpec IFU observations.** `campfire deploy --obs` deploys an IFU
  observation's spectra like an MSA one's. The 2D spectrum of the spectrum
  JSON is the file's pseudo-slit (`P2D_SCI`, offsets in spaxels), and the JSON
  carries an `ifu` block: the cube's white-light image (as S/N), source mask, aperture
  weights, WCS, slit, the target's aperture and whether the fluxes include the
  aperture correction; both JSONs carry
  `mode: 'ifu'`, which the portal's cube viewer keys on. A file reduced before the pseudo-slit is refused
  ("rerun cfpipe nirspec stage3"). `spectra.mode` (`msa`, `fixed_slit`,
  `ifu`) and `shutters.shape` (`rect`, `ellipse`) are new catalog columns,
  carried into data releases; spectra deployed before keep `mode = 'msa'`
  until redeployed. The data model is catalog version 2.1.
- **Shutter overlays draw IFU apertures.** `plot_cutout` draws an IFU
  extraction aperture as its ellipse and the cube's field as an outline;
  `shutters_to_ds9_region` writes each region at its own size (fixed slits
  were written at the MSA shutter size) and an IFU aperture as an `ellipse`.
- **Sync: spectra carry their fit's `chi2_min` and `confidence`.** The sync
  stream left them out, so a mirrored catalog held NULL for both. The next
  `campfire sync` fills them only for spectra that changed since the last
  sync; `campfire sync --full` fills them all.
- **Deploy: local mode stays on this machine.** With `--local` /
  `CAMPFIRE_DEPLOY_MODE=local`, files went to whatever bucket the deploy
  config named (on a deploy machine, production's) while rows went to the
  local database. Storage now comes only from `CAMPFIRE_LOCAL_S3_*` (set by
  `scripts/localdev/localdev.py env`), any URL off this machine is refused,
  and the deploy no longer writes local rows into the mirror under
  `$CAMPFIRE_ROOT`.
- **Deploy: a redeploy prunes stale targets that were only inspected.** The
  prune step counted the target-level `redshift_quality` / `redshift_inspected`
  rows in the flag history (left from before inspection moved to objects) as
  user state, so a target the new reduction dropped (e.g. all shutters stuck
  closed) stayed live with its old spectrum if anyone had ever inspected it.
  Comments, a do-not-use mark and flag history still keep a row.
- **Reducers: a field's map holds bands at different pixel scales.**
  `campfire fitsgl build` takes each filter at its own scale: one with no
  mosaic at `--pixel-scale` (MIRI and WFC3/IR are combined at 60 mas) joins at
  the finest scale it has that is 2, 4, ... times coarser, and the map
  composites it with the 30 mas bands. Nothing is resampled and each band's
  tiles stay at its own scale. A multi-tile band whose tiles are not on one
  pixel lattice is left out with a warning. Needs `fitsgl` 0.6.0 or later
  (the `[fitsgl]` extra now requires it), and a `campfire fitsgl deploy` from
  this version needs the portal's database at the release that adds
  `fitsgl_datasets.band_scales`.
- **A field's named regions and the outline of its coverage are pushed with
  it.** `[[<field>.regions]]` of `fields.toml` goes to the cloud with the rest
  of the field's config (`campfire config push`, and every imaging deploy),
  and an imaging deploy records the outline of the instrument's coverage from
  `<field>_layout.json`, for the coverage panel of the field's page. The
  per-filter exposure-map PNG it uploads is now the map itself; rerun
  `cfpipe <instrument> expmap` before deploying to get it.

- **`jwst_version` is now `cal_version`.** The column holds the version of
  the calibration software, which is no longer only the `jwst` package. It is
  renamed in the catalog (`spectra`, the public SQL view), the API, the local
  mirror, a release's tables and the models (`Spectrum.cal_version`,
  `SpectrumList.cal_version`, `ProvenanceSummary.cal_versions`), and in the
  page and Zenodo template placeholders (`{{cal_versions}}`,
  `{{<instrument>_cal_version}}`). The catalog model is now 2: this client
  and the server move together, and a local mirror is rebuilt on the first
  sync. `campfire deploy` still reads a summary written with the old name.

- **A field's program numbers cover every instrument.** `jwst_program_ids`
  now includes MIRI's programs (it was read from NIRCam's file globs only),
  and `hst_program_ids` and `roman_program_ids` are new columns of the
  `fields` table, in the catalog and in a field release. HST's are read from
  the field's exposures on the machine that pushes the config or deploys. A
  field's `filters`, `epochs` and file globs are likewise those of every
  instrument, not NIRCam's alone.

- **HST imaging (ACS/WFC, WFC3/IR) is deployed, pushed, pulled and synced
  like NIRCam and MIRI.** `--instrument acswfc` and `--instrument wfc3ir` are
  accepted wherever an imaging instrument is, and a field's HST products are
  found on disk without it. The catalog sync mirrors HST mosaics; an existing
  local index walks them once on its next `campfire sync`.
- Reducers: `campfire push` and `campfire deploy` publish as spectrum
  exposures only files named as the layout names them
  (`{root}_nrs[12]_<source id>.fits`). Before, any `*_nrs[12]_*.fits` but a
  rate file was taken, so the calibrated frames of a NIRSpec IFU reduction
  (`_cal.fits`) beside them would have been pushed as exposures.
- **`campfire dr release` leaves unwritten documentation pages out of a
  draft.** A docs page that is empty, a stub of under 60 words, or still says
  "coming soon", "work in progress" or "lorem ipsum" is not copied into the
  release's `docs/`, and the command names each page it left out and why.
- **Reducers: `fields.toml` is version 2** (with `campfire-pipeline`'s change
  of the same name). The deploy commands, `campfire config` and
  `campfire fitsgl build` read a file that opens with `config_version = 2`:
  tiles in grids under `[<field>.tiling]`, and NIRCam's settings under
  `[<field>.nircam]`. A version 1 file is refused. The map composite is made
  of the default grid's tiles; `fiducial_tiles` is gone. `campfire config
  pull` skips a field whose cloud config is still version 1: convert it
  locally and push it.
- **Reducers: grids by rule.** The deploy commands, `campfire config` and
  `campfire fitsgl build` read a grid made by rule (`scheme = 1`) and a grid
  of one tile given directly (`[<field>.tiling.<grid>.30mas]`). A deploy keeps
  the mosaics of a rule grid's tiles (`<grid>x50y50`). Which of them exist
  comes from the pipeline's record,
  `$CAMPFIRE_ROOT/reference/fields/<field>/tiling.toml`: the map composite of
  a rule default grid is the tiles built on it, and so are the `fields`
  table's tile columns. `campfire config push` from a machine without that
  record leaves those two columns as they are in the cloud.
- A deploy of MIRI or Roman mosaics keeps that instrument's own epochs
  (`[<field>.<instrument>.epochs]`); before, only NIRCam's were recognized.
- `query_lines()` on a release read with proprietary data has the
  `release_part` column, as `query_spectra()` and `query_objects()` do.
- `Campfire.sync()` checks the server's catalog model before it rebuilds an
  older local catalog, and a rebuild stops if the old database cannot be read.
- Data releases carry no photometry. The matches of objects to photometric
  catalogs, their fluxes and photometric redshifts, and the P(z) curves are
  not CAMPFIRE's own products: they stay in the live catalog (`campfire sync`,
  `cf.get_object(name).photometry`), and neither a release's tables nor its
  proprietary data hold them. On `Campfire(dr=TAG)` an object has no
  photometry and a `has_photometry` filter is refused. Admins:
  `campfire dr freeze`, `dr build` and `dr release` no longer take
  `--photometry`.

- A data release can be pulled with its proprietary data. Signed in,
  `campfire pull spec --dr TAG` also fetches the programs you have access to
  that were proprietary when the release was frozen: the same rows the portal
  shows with "Include proprietary data". In that release they remain visible
  only to users with access, even after the programs become public. An
  account with no such program gets the public release only. The proprietary
  data is named on its own line and kept beside the release, and
  `--public-only` pulls the public release only. `Campfire(dr=TAG)` reads
  both, with a `release_part` column (`public` or `proprietary`) on every
  row; `Campfire(dr=TAG, public_only=True)` reads the public release only.
  `cite()` names the proprietary programs on a line of their own. An expired
  login or a failed answer stops the pull and keeps the proprietary data
  fetched before.

- Data releases need a CAMPFIRE account:
  `campfire pull spec --dr TAG` and `campfire dr list` need `campfire login`
  and say so when you are not logged in. A release already pulled is opened
  and cited with no login and no network. `campfire pull spec --dr TAG` now
  downloads the release's bundle (its tables, data model and checksums,
  verified file by file) instead of per-table export files.
  A pulled release keeps the tables and columns of its own data model:
  `Campfire(dr=TAG)` opens it after a client upgrade with no network,
  rebuilding its local store from the kept bundle, and a release of a data
  model the client does not read is refused with both versions named. A
  pulled release now cites with its authors, offline. The release itself
  holds only its public tables; proprietary data is kept beside it (see
  above). A release pulled with an earlier client needs one
  `campfire pull spec --dr TAG` to be read.

- A release bundle no longer carries `download.sh`. Its `README.md` ends with
  the commands that fetch the data files with an account: `pip install
  campfire-jwst`, `campfire login`, then `campfire pull spec --dr TAG --all`
  (or `campfire pull im --dr TAG --all` for an imaging release).

- Data releases (admins): a release is not published while its page has no
  text or still has a TODO line of the draft. `campfire dr release` and
  `campfire dr publish` stop before the DOI is reserved and say to run
  `campfire dr page push TAG DIR`; the database refuses it too. The page of a
  published release can still be edited, but not back to a TODO line.

- The client now knows which version of the catalog's tables it was written
  for. `campfire sync` compares it with the one the server serves and stops,
  before touching the local catalog, when they differ, saying whether to
  upgrade; `campfire deploy` declares it when it takes its lease, so the
  database refuses a client built for other tables before anything is
  written. When the server refuses a client as too old, every command now
  says so in one message with the upgrade command, instead of an HTTP error,
  and login and token refresh now report the real client version (they sent
  `0.1.0`).
- Deploy (admins): `campfire deploy` writes the renamed catalog tables and
  needs a database that has them. `campfire deploy slits` is gone (the slit
  table no longer exists). `campfire deploy objects split --move` takes
  target names, and `--object` / `--into` take an object's name or its
  integer key. `campfire deploy remove` refuses when spectra of the
  observation were inspected (reviewed at the last inspection, marked do-not-use,
  an unpublished spectrum that existed when its object was last inspected,
  or any spectrum of an inspected object with no record of what its
  inspection covered) unless `--force`.
- Removed: `campfire deploy zfit`. A re-run redshift fit reaches the catalog
  with the observation's full deploy (`campfire deploy --obs OBS`), which
  also recomputes the objects' redshifts.

- **Breaking: the client follows the catalog's renamed keys.** `<thing>_id`
  is now always the integer key and `<thing>_name` the text name; there are no
  aliases for the old names, whose meaning changed. `Object.object_id` is the
  integer and `Object.object_name` the name; `Spectrum` has `spectrum_id`
  (integer), `spectrum_name`, `object_id` (integer), `object_name` and
  `target_name` (was `target_id`); `SpectrumCollection` adds `spectrum_name`,
  `object_name` and `target_name` (was `target_id`); `SpectrumData.spectrum_id`
  is now `spectrum_name` (`from_fits(spectrum_name=...)`); `Photometry.flux_unit`
  is gone (fluxes are uJy). `get_object`, `get_spectrum`, `open_spectrum`,
  `get_spectrum_data`, `get_redshift_fit_data`, `get_cutout`, `get_shutters`,
  `get_shutters_region` and `plot_cutout` take the name (`object_name=` /
  `spectrum_name=` by keyword). `query_lines` takes `target_names=` and
  `object_names=` (the object the fitted redshift came from). `stack_spectra`
  and `calibrate_and_stack` take `object_name=`, and a stack is named
  `stack:<object_name>:<grating>`. `tag_objects` / `untag_objects` take object
  names, or a table with an `object_name` column. `query_objects` and
  `query_spectra` sort by `object_name` / `spectrum_name` by default, and their
  tables, like `meta/*.csv` and `query_lines`, carry the new column names
  (`object_id`, `object_name`, `spectrum_id`, `spectrum_name`, `target_name`,
  `member_target_names`, `fit_object_name`); `objects.csv` no longer has
  `observations`, `member_target_ids` or `staleness_reason`. In
  `campfire.imaging`, `plot_cutout(target_names=...)` and
  `shutters_to_ds9_region(target_names=..., object_name=...)` take the
  object's member target names (what a shutter names) in place of
  `object_id=` / `target_object_id=`, and shutter positions are `ra` / `dec`.
  `campfire tag add|remove SLUG OBJECT_NAMES`. A provenance file is now
  `campfire-provenance/2` (`spectrum_name`, `object_name`); files written by
  earlier clients still load. Requires the server release with the renamed
  `/api/v1`.
- The local catalog (`meta/campfire.db`) is rebuilt on the first sync after
  upgrading: the record of downloaded and pushed files is kept, and the sync
  is a full one. A local catalog of another version is no longer deleted.
  Emission lines and photometry bands are tables of their own in it (`lines`,
  `photometry`).
- A corrupt or cut-short gzipped download (a mosaic) is reported as a failed
  download, and no partial file is left behind.
- **The catalog that shutter positions are corrected to is named in
  `fields.toml`.** Set `shutter_catalog` in `[<field>.nircam]` to a file in
  `reference/nircam/<field>/astrom_cats/` (FITS or ECSV). The
  `reference_catalog` of `imaging.toml` is no longer read, and that file has no
  use left: move the setting before the next deploy (#811). When only one of
  this catalog and the observation's `<obs>_msacat.csv` is there, or too few
  sources match, the positions in the database now stay as they are, where raw
  ones used to replace them; the plan says why. `--skip-astrometry` still writes
  raw positions.
- **Shutters outside the shutter catalog's coverage are no longer moved by an
  extrapolated fit**, which could be wrong by tenths of an arcsecond when the
  catalog covers part of an observation. They take the correction of the
  nearest matched source.
- **The shutter correction no longer loses precision in some fields.** The fit
  was done in RA and Dec themselves, and rounding moved the result by up to
  about 0.04" at the RA and Dec of EGS. The formula is the same.
- **`campfire deploy tiles` is gone.** The portal's map and cutouts come from
  FitsGL datasets only (`campfire fitsgl build` / `deploy`). The RGB weights of a
  dataset's default view are read from `[<field>.nircam.rgb]` in `fields.toml`
  only, no longer from `imaging.toml`: move them there before rebuilding a
  field that has them in the old file. The client no longer installs
  `reproject` or `Pillow` itself.

## v1.0.0 — 2026-12-10

- `campfire pull spec --products rates` fetches the archive's stage-1 rate
  files; they were push-only until now. Like exposures, rates are indexed on
  demand for the selection and placed under `products/nirspec/<obs>/`.
- `campfire sync` no longer misses file updates that another reducer deployed
  between your last sync and your own next `campfire deploy`. The storage walk
  used the newest row in the local mirror as its cursor, and a deploy writes
  its own rows there, so the cursor skipped everything published in between
  (and `pull --stale` could not see those updates). The walk now keeps its own
  cursor. The first sync after upgrading walks the file registry in full once,
  which also repairs an affected mirror. A spectrum with no file row no longer
  makes `campfire sync` fail at the catalog export.
- Data releases (admins): `campfire dr withdraw TAG --reason ... [--affects ...]
  [--replaced-by TAG]` stores what the release's public withdrawal page shows
  and marks the release's published Zenodo record as withdrawn (title and
  notice; the record is never deleted). Without `CAMPFIRE_ZENODO_TOKEN` the
  release is withdrawn and the command says how to finish; running it again
  marks the record, and `dr publish` of a withdrawn release takes the marking
  off. `dr deposit status` shows the marking, and `campfire dr deposit sync TAG`
  finishes it whenever a command could not (no token, Zenodo failed): it sends
  the record so that it says what the release is, and changes nothing else. New `campfire dr erratum
  add|list|remove` for dated errata on a release's page; `--known-issues` now
  records an erratum. `dr retire` states when a release does not meet the
  retirement guideline (a year old, or two newer versions) and asks; `--yes`
  goes on. `dr purge` now deletes everything under `dr/<tag>/` and fails when
  a file could not be deleted. Requires the server release that adds
  `dr_release_notice` and `dr_errata`.

- `campfire deploy --obs` now prunes what a re-reduction no longer has: targets
  missing from the new summary (e.g. sources whose shutters are all stuck
  closed, which earlier pipeline versions let through), and spectra for
  gratings a target lost, along with their files. Before, a redeploy only
  added and updated, so those stayed live with their old spectra. The plan
  lists the pruned rows. A target or spectrum carrying comments, DQ flags or
  flag history is kept, with a warning. Nothing is pruned with
  `--source-ids`, and a summary that drops more than 20% of an observation's
  targets is refused as likely truncated. `--supabase-only` prunes catalog
  rows but no files, and a file a data release still needs is left until a
  later deploy.
- A re-reduction deployed under a new observation name (a rename or split,
  before `deploy rename-migrate`) no longer fails with
  `idx_storage_objects_product_exposure_active` while the old observation is
  still live: it takes over the old observation's exposure files in the
  registry. `deploy remove` of the old observation still deletes their bytes.
  An exposure a data release still needs is refused with a clear message.

- Tag objects from Python and the command line: `cf.tag_objects(tag, objects)`,
  `cf.untag_objects(tag, objects)` and `campfire tag add|remove SLUG ID...`
  (`--from-file` for a list of ids). Only tags you created can be edited this
  way; shared and community tags are still edited in the portal, where tags
  are also created. The local catalog follows the edit at once. Requires the
  portal release that adds `POST /api/v1/lists/members`; against an older
  server the call says so.
- `campfire deploy --obs ... --dry-run` no longer builds the spectrum JSON and
  redshift-fit sidecars only to delete them: it lists how many the deploy will
  build, without sizes, and compares only the files on disk with the cloud. A
  dry run of a few hundred spectra takes seconds instead of minutes. The
  deploy itself is unchanged.

- **Published on PyPI as `campfire-jwst`:** `pip install campfire-jwst`
  (`pip install -U campfire-jwst` to upgrade). The command and the Python
  package are still `campfire`; `campfire-layout` comes along at the same
  version. The `[fitsgl]` extra installs `fitsgl` from PyPI, and `[deploy]` no
  longer lists `campfire-pipeline` (deploy machines install it from a
  checkout, as `install.py` does).

- Imaging commands are no longer NIRCam-only. `campfire deploy --field` runs
  one deploy per imaging instrument with products on disk, and `deploy publish`
  / `deploy revoke --field` cover every instrument's deployments; `--instrument`
  narrows each. `push im --instrument` now narrows the push (it was ignored).
  Reviewer masks and triage status sync per instrument, under
  `reference/<instrument>/<field>/`. Nothing changes for an existing NIRCam
  field. Requires the portal release that
  renames the imaging tables (`exposures`, `mosaics`), and that release raises
  the minimum client to 1.0.0: an older client cannot deploy a field or sync
  review state.
- MIRI imaging is deployed and reviewed like NIRCam. `campfire deploy --field`
  covers a field's MIRI exposures, previews and mosaics (`--instrument miri` for
  those alone), `push im` / `pull im` take `--instrument miri`, and
  `config pull|push|diff --masks` syncs MIRI masks and triage status under
  `reference/miri/<field>/`, where `cfpipe miri` reads them. The alignment check
  before a deploy uses `[<field>.miri.align]` and the field's NIRCam catalogs.
  A local catalog picks up the MIRI mosaics on its next `campfire sync`.
- MIRI exposure maps and the field layout plot (`cfpipe miri expmap`) deploy
  with the field: `expmaps` is a MIRI product of `campfire deploy --field`,
  `push im` and `pull im`, and the deploy records MIRI's sky coverage.

- `campfire deploy --field F --changelog "..."` records what changed in a
  deploy; without it, a deploy that changes mosaics asks (`--no-changelog`
  skips). The entry is one instrument's: one `--changelog` over several
  instruments is recorded on each instrument the run changes. The field page
  lists the entries since the field's latest release, and the next release's
  notes start from them.
- A field deploy uploads each mosaic's manifest (what it was built from) and
  the alignment catalog the mosaics used, for every imaging instrument.
  `campfire pull im` fetches them with the mosaics; `--tile` narrows the
  manifests and keeps the alignment catalog. `campfire sync` does not mirror
  them.
- Data releases: a release is one scope, the NIRSpec catalog or one imaging
  field with every instrument that has published mosaics; `campfire dr release`
  runs the freeze, the byte pass, the export, the page draft and the bundle in
  one command. A published release is its public data, readable with no
  account: tables as ECSV and FITS, a file list with checksums, and a
  curl-only download script in the bundle. A spectroscopy release also gets a
  database schema of its own (`campfire dr index`) and a snapshot for members
  (`campfire dr snapshot`), and a `pointings` table: each MSA pointing of its
  observations, with the outline of the quadrants on the sky. For a field, `dr release --field F` takes the field
  name alone, names any instrument left out for having drafts only, and refuses
  while a published mosaic has no manifest that lists its inputs (re-combine
  the field first). The comparison with the field's previous release is per
  instrument ("NIRCam: unchanged"), and the release records which instruments
  changed.

- `campfire dr publish` gives a release its DOI: a record on Zenodo
  (`CAMPFIRE_ZENODO_TOKEN` in the environment; `--sandbox` for a rehearsal
  with a test DOI), reserved before the bundle is built so the bundle carries
  it, then checked, deposited and published. Each step is recorded: an
  interrupted publish goes on where it stopped and never takes a second DOI,
  and the bundle that was deposited is the one served. `--no-doi` publishes
  without one, `--doi` names one minted elsewhere. New: `campfire dr deposit
  status|umbrella|discard`, `campfire dr doi`, `campfire dr authors --suggest`
  and `--file` (authors with an ORCID iD and affiliation). `campfire dr
  release` ends with the same sequence and takes `--sandbox`, `--no-doi` and
  `--community`. Every bundle's README now ends with where the data files are
  served from. A publish without a publish record is refused by the server.
  Before the deposit the publish stops for a review of the Zenodo record: the
  proposed description (written from the template
  `campfire/data/zenodo_description_spectroscopy.md` or `..._imaging.md`,
  which name the release's numbers as placeholders) and metadata are written to
  `./<tag>-zenodo/` (`--review-dir`) to edit, and the next run deposits what
  the folder holds, saved with the release (`--no-review` skips the stop).
  `campfire dr deposit preview` writes the record to read at any time, with
  `preview.html`; `campfire dr deposit update` edits a published record's
  description, title, creators and keywords. The umbrella record's
  description is a template too (`zenodo_umbrella.md`).

- The page `campfire dr release` drafts is a Markdown template per scope
  (`campfire/data/release_page_spectroscopy.md`, `release_page_imaging.md`).
  A spectroscopy draft now describes the release in prose (spectra, objects,
  programs, gratings, inspected redshifts) with no table of programs; what
  changed sits under what the release holds, known limitations under the
  reduction. An imaging release's record names the program IDs of the
  exposures behind its mosaics (recorded when the bundle is built).

- `campfire dr status` shows what a freeze held over every program
  (admins) beside the release's public numbers. The numbers a release
  carries publicly (`campfire dr list`, `/api/v1/dr`) now count its public
  programs only; they used to cover proprietary ones too. A release whose
  files are archived and not yet exported reads `copying`, and can no longer
  be re-frozen out from under its archive; `campfire dr snapshot` replaces a
  snapshot left over from an earlier freeze of the tag.

- A spectroscopy release's `programs`, `observations`, `pointings` and
  `shutters` tables are the records frozen with it: editing a program or
  re-deploying shutters after the freeze no longer changes what the bundle or
  the snapshot holds. A release frozen before this is re-frozen before its
  bundle is built. `campfire deploy shutters` now takes the observation's
  deploy lease, like the other writers a freeze reads.

## Before tags (0.5.0 – 0.8.0)

These versions were bumped in feature PRs and have no `campfire-v*` tag.

- **0.8.0** (2026-11-17): `campfire pull` / `push` take a modality first
  (`spec` / `im`) with `--products`, `--instrument` and `--tile`; the old flag
  syntax is answered with the new command.
- **0.7.0** (2026-10-29): data releases on the client: `campfire pull --dr`,
  `Campfire(dr=)`, `identify`, `cite`, `provenance`, and the sync tail's
  release and access notices.
- **0.6.1** (2026-09-24): `/sync/lines` is read in pages of 250 rows; upgrade
  if `sync --full` fails on line fits.
- **0.6.0** (2026-09-24): a first-time sync bootstraps from the nightly catalog
  snapshot instead of walking every stream.
- **0.5.0** (2026-09-05): keyset pagination for every list and sync walk.
  Required: older clients are refused by the sync endpoints.

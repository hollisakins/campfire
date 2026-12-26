# CLI Reference

The `campfire` command is installed with the Python package (`pip install campfire-jwst`). It downloads data releases, spectra and mosaics, queries the catalog, and writes citations.

Most commands need a free account (`campfire login`). These work without one: `campfire verify`, and `campfire cite` for a release already downloaded. Data of proprietary programs need an account with access to them; see [Getting Started](/docs/getting-started).

## Quick start

```bash
campfire login                          # authenticate
campfire sync                           # the catalog, metadata only
campfire pull spec --obs ceers1         # the spectra of one observation
campfire status                         # credentials, catalog and downloads
```

---

## Authentication

```bash
campfire login              # asks for the method
campfire login --browser    # opens the browser (also works over SSH: open the printed address on any machine)
campfire login --api-key    # paste an API key, for machines without a browser
campfire whoami             # the current account, and the latest data release
campfire logout             # remove the stored credentials
```

API keys are generated at [/profile/api-keys](/profile/api-keys) and start with `sk_`. Credentials are stored in `~/.campfire/credentials` and are used by the CLI, the Python client and the REST API.

---

<!-- live -->

## Catalog sync

### `campfire sync`

Copies the catalog of every program your account can read into the local catalog (`meta/campfire.db`) and writes the CSV tables under `meta/`. Metadata only: no data files.

```bash
campfire sync
campfire sync --full           # a complete sync instead of only what changed
campfire sync --full --no-snapshot
```

| Option | Description |
|---|---|
| `--full` | Sync the whole catalog instead of only what changed since the last sync |
| `--no-snapshot` | With a full sync, read every row from the API instead of starting from the server's nightly copy of the catalog |

The first sync is a full one, and so is the next one after a few days without a sync. A sync also checks the downloaded files against the catalog, and reports files that were replaced on the server since you downloaded them:

```
Syncing catalog (updating existing)...
✓ Incremental sync complete: 146 observations, 212 objects, 530 spectra updated.

⚠ 3 local file(s) updated on the server. Run: campfire pull --stale
```

Files you changed on your machine are counted on their own line. The sync also names the latest data release, and says when your program access has changed since the last full sync (run `campfire sync --full` then).

---

<!-- /live -->

## Querying in SQL

### `campfire sql QUERY`

Runs one `SELECT` on the server's catalog and prints the rows. The tables and limits are under [SQL Access](/docs/api/sql).

```bash
campfire sql "SELECT object_name, redshift FROM objects WHERE redshift > 9"
campfire sql --csv "SELECT * FROM spectra WHERE grating = 'G395M'" > g395m.csv
campfire sql --json - < query.sql       # the query from standard input
```

---

<!-- live -->

## Downloading files

### `campfire pull`

Downloads data files into the local data directory. Choose a modality, then what to download. `pull` syncs the catalog first. `campfire download` is the same command.

```bash
campfire pull spectroscopy ...   # or: campfire pull spec ...
campfire pull imaging ...        # or: campfire pull im ...
```

**Spectroscopy** (spectra and the exposures they were extracted from):

```bash
campfire pull spec --obs ceers1                        # one observation
campfire pull spec --program capers                    # one program
campfire pull spec --field cosmos --grating PRISM      # one field, one grating
campfire pull spec --obs ceers1 --products spectra,exposures
campfire pull spec --all                               # every observation you can read
campfire pull spec --obs ceers1 --dry-run              # show what would be downloaded
```

**Imaging** (mosaics, exposures and exposure maps):

```bash
campfire pull im --field cosmos                        # the mosaics of a field
campfire pull im --field cosmos --filters f277w f444w --tile A1
campfire pull im --field cosmos --products exposures,expmaps
```

**Any modality:**

```bash
campfire pull --stale                          # files replaced on the server since you downloaded them
campfire pull --provenance paper.campfire.json # the files a provenance file records
```

| Option | Applies to | Description |
|---|---|---|
| `--obs NAME` | spec | Observations |
| `--program NAME` | spec | Programs (slugs) |
| `--field NAME` | spec, im | Fields |
| `--all` | spec, im | Everything you can read |
| `--products A,B` | spec, im | spec: `spectra` (default), `exposures`, `rates`; im: `mosaics` (default), `exposures`, `expmaps` |
| `--instrument NAME` | spec, im | Only these instruments (default: all) |
| `--grating NAME` | spec | Only spectra of these gratings |
| `--filters NAME` | im | Only these filters |
| `--tile NAME` | im | Only mosaics of these tiles |
| `--dr TAG` | spec, im | From a data release (see [Data releases](#data-releases)) |
| `--force` | all but `--dr`, `--provenance` | Also replace files changed on your machine |
| `--workers N` | all | Parallel downloads (default 4) |
| `--yes` | all | Do not ask for confirmation |
| `--dry-run` | all | Show what would be downloaded, without downloading |

An option that takes names accepts several, separated by spaces or by repeating the option. A narrowing option that matches nothing is an error that lists what is available. Only new or changed files are downloaded, and each is checked against its sha256.

A file you changed since it was downloaded or deployed, such as your own reduction, is kept and listed. `--force` replaces it with the archive's version and moves yours to `.superseded/` in the same folder.

```
Checking files...
  ceers1: 12 new (48.2 MB)
  rubies_uds_p13: up to date

Download 12 files (48.2 MB)?
Proceed? [Y/n]: y

✓ Download complete
  Files downloaded: 12
  Total size: 48.2 MB
```

### Listing what is available

`campfire pull spec` or `campfire pull im` with nothing selected lists what you can download and how much of it is already on disk:

```bash
campfire pull spec
```

```
Available observations (3 total):

  OBSERVATION               PROGRAM         FIELD       SPECTRA   LOCAL
  capers_cosmos_p1          capers          cosmos          960   480/960
  ceers1                    ceers           egs             312   312 (complete)
  rubies_uds_p13            rubies          uds             598
```

---

<!-- /live -->

## Data releases

A data release is downloaded into its own directory, `$CAMPFIRE_ROOT/dr/<tag>/`. See [Data Releases](/docs/releases) for what a release is.

### `campfire dr list`

The releases you can read, with their name, tag, state, dates, number of spectra and DOI. `--json` prints them as JSON.

### `campfire sync` and `campfire pull` without a tag

These take the newest release: `campfire sync` fetches the catalog of the newest NIRSpec release, `campfire pull spec` its spectra, and `campfire pull im --field cosmos` the mosaics of the field's newest imaging release. `campfire pull im` alone lists the fields. The command prints the release it reads.

<!-- live -->

An account with the live archive, such as yours, gets that instead, as described above.

<!-- /live -->

### `campfire pull ... --dr TAG`

```bash
campfire pull spec --dr nirspec-26.12                      # the release's catalog; lists its observations
campfire pull spec --dr nirspec-26.12 --program capers     # and the spectra of a program
campfire pull spec --dr nirspec-26.12 --all
campfire pull im --dr cosmos-27.01 --field cosmos --filters f444w
```

It takes the selection options `--obs`, `--program`, `--field`, `--all` and `--grating` for spectroscopy, `--field`, `--all`, `--filters` and `--tile` for imaging, and `--instrument`, `--workers`, `--yes` and `--dry-run` for both. A release holds final products only: spectra, or mosaics. Every file is checked against the release's sha256, and a pull that stops resumes where it left off.

If you have access to a program that was proprietary when the release was frozen (even if it is public now), the pull also gives its data beside the release, named on its own line. `campfire pull spec --dr TAG --public-only` leaves it out.

The release's directory holds:

```
dr/<tag>/
├── README.md            # the release's citation, and how to open it
├── release.json         # the release's record
├── bundle/              # the release's archive, as downloaded
├── meta/campfire.db     # the release's catalog, read by Campfire(dr=tag)
└── products/            # the data files
```

### `campfire cite TAG`

Prints the release's citation. It reads a downloaded release without contacting the server; otherwise it asks the server (which needs an account).

| Option | Description |
|---|---|
| `--program SLUG` | Cite the release as read through these programs only |
| `--obs NAME` | Through the programs of these observations (needs the downloaded release) |
| `--json` | The tag, DOI, programs and citation as JSON |

---

<!-- live -->

## Provenance and identification

### `campfire provenance`

Writes a provenance file for work done from the live archive: the objects of a selection as they are now (redshift, redshift quality) and, for each of their spectra, the sha256 of the file on your disk beside the archive's, with its pipeline version and CRDS context. It is built from the local catalog (run `campfire sync` first) and is not sent anywhere.

```bash
campfire provenance --obs ceers1 -o paper.campfire.json
campfire provenance --list yourname/high-z --object J141934.14+525238.7 -o paper.campfire.json
```

| Option | Description |
|---|---|
| `--list SLUG` | The objects of a tag |
| `--obs NAME` | The objects of an observation |
| `--program SLUG` | The objects of a program |
| `--object NAME` | One object |
| `-o, --output FILE` | Write the file here (default: print it) |

### `campfire provenance check FILE`

Reads a provenance file again: whether each file on disk is still the bytes recorded, what the archive says about it now, and whether each object's redshift has changed. It exits with status 1 when a file was modified or can no longer be found in the archive.

| Option | Description |
|---|---|
| `--dr TAG` | Also say whether this downloaded release holds the same data for each file |
| `--offline` | Use only the catalogs on this machine |
| `--json` | Machine-readable output |

`campfire pull --provenance FILE` downloads the recorded files again: from the live archive while it still holds those bytes, otherwise from a release that holds them.

### `campfire identify FILE...`

Says what the archive knows about files you have, from their bytes: whether a file is in a release and still current in the live archive, in a release but replaced in the live archive since (with the date), in the live archive only, or unknown. It looks in the catalogs on your machine first, then asks the server; without an account it uses only the catalogs on your machine.

```bash
campfire identify ~/campfire/products/nirspec/ceers1/*_spec.fits
```

| Option | Description |
|---|---|
| `--offline` | Use only the catalogs on this machine |
| `--json` | The hashes, every match and the sentence, as JSON |

---

## Tags

### `campfire tag`

Creates, edits and deletes your own tags, and adds objects to them or removes them:

```bash
campfire tag create "High z" --slug yourname/high-z --description "z > 6 candidates"
campfire tag add yourname/high-z J141934.14+525238.7 J100023.14+021530.8
campfire tag add yourname/high-z --from-file names.txt    # one object name per line
campfire tag remove yourname/high-z J100023.14+021530.8
campfire tag edit yourname/high-z --visibility public_read
campfire tag delete yourname/high-z
```

| Option | Description |
|---|---|
| `--from-file FILE` | `add`, `remove`: read object names from a file, one per line (`-` for standard input, `#` starts a comment) |
| `--slug SLUG` | `create`: the tag's short name (default: `yourname/name`) |
| `--name NAME` | `edit`: the new name |
| `--description TEXT` | `create`, `edit`: the description (`''` clears it) |
| `--visibility` | `create`, `edit`: `private` (the default), `public_read` or `public_edit` |
| `--yes` | `delete`: skip the confirmation prompt |
| `--json` | Print the result as JSON (not for `delete`) |

Shared and community tags are edited in the [portal](/nirspec/tags), and so are a tag's color, icon, slug and sharing. Creating a tag and changing the objects on it need an account that may comment; a group account cannot create tags.

---

## Status and verification

### `campfire status`

Checks the credentials, the local catalog and the downloaded files.

```
✓ Credentials valid
  User: you@example.org

Data directory: /Users/you/campfire
Catalog: 146 observations (last synced 2026-12-01 14:30)

  OBSERVATION               FINALS       INTERMEDIATES   SIZE
  capers_cosmos_p1          480/960      —               750.0 MB
  ceers1                    312/312      —               118.4 MB

⚠ 3 local file(s) updated on the server. Run: campfire pull --stale

Disk usage: 868.4 MB
```

`FINALS` counts the downloaded spectra against those available.

<!-- /live -->

## Verification

### `campfire verify`

Checks the local data directory against the local catalog: files that have disappeared, changed, or are present but not yet recorded. It reads no file contents unless asked.

```bash
campfire verify                       # the whole data directory
campfire verify spec --obs ceers1     # the spectra and exposures of observations
campfire verify im --field cosmos     # the mosaics, exposures and exposure maps of fields
campfire verify --deep                # also compute the sha256 of changed and new files
```

`--json` prints the result as JSON.

---

## Local data layout

The data directory is `$CAMPFIRE_ROOT`, or `~/campfire` when it is not set. It has the same layout as the CAMPFIRE pipeline's, so spectra reduced there are not downloaded again.

```
$CAMPFIRE_ROOT/
├── meta/
│   ├── campfire.db                  # the local catalog, with what is downloaded
│   ├── objects.csv
│   ├── spectra.csv
│   ├── photometry.csv
│   └── lines.csv
├── products/
│   ├── nirspec/
│   │   └── ceers1/
│   │       ├── ceers1_prism_clear_1027_spec.fits
│   │       └── ...
│   └── nircam/
│       └── cosmos/
│           └── f444w/
│               └── mosaic_..._sci.fits
├── cutouts/                         # cutouts and shutter outlines, cached by the Python client
└── dr/<tag>/                        # downloaded data releases
```

Credentials are stored in `~/.campfire/credentials`.

<!-- live -->

### CSV tables

The CSV tables are written again on every `campfire sync`:

```python
from astropy.table import Table

objects = Table.read('~/campfire/meta/objects.csv')
spectra = Table.read('~/campfire/meta/spectra.csv')

high_z = objects[objects['redshift'] > 3.0]
```

**objects.csv**, one row per object:

| Column | Type | Description |
|---|---|---|
| `object_id` | int | Numeric identifier of the object |
| `object_name` | str | Object name, from its coordinates |
| `field` | str | Field (cosmos, uds, egs, ...) |
| `ra`, `dec` | float | Coordinates (ICRS, degrees) |
| `redshift` | float | Adopted redshift: the inspected one when there is one, else the automatic one |
| `redshift_auto` | float | Automatic (template-fit) redshift |
| `redshift_inspected` | float | Redshift set at visual inspection |
| `redshift_quality` | int | 0 (not inspected), 1 (impossible to determine), 2 (tentative), 3 (probable), 4 (secure) |
| `n_targets`, `n_spectra` | int | Numbers of targets and spectra |
| `programs`, `gratings` | str | Lists, separated by semicolons |
| `member_target_names` | str | Target names, separated by semicolons |
| `max_snr`, `max_exposure_time` | float | Highest S/N and longest exposure time (s) among the spectra |
| `has_photometry` | bool | Whether the object is matched to a photometric catalog |
| `photo_z`, `photo_z_err_lo`, `photo_z_err_hi` | float | Photometric redshift of the match |
| `last_inspected_at`, `last_inspected_by` | str | Time of the last inspection and the inspector's name |
| `needs_review` | bool | An object of quality 1–3 whose spectra changed since its last inspection, or one with a reprocessed spectrum marked do not use |
| `last_data_change_at` | str | Bookkeeping column, no longer filled |

Tags are not in `objects.csv`: use `cf.query_objects(tags=[...])` or `cf.get_tags()` in Python.

**spectra.csv**, one row per spectrum:

| Column | Type | Description |
|---|---|---|
| `spectrum_id` | int | Numeric identifier of the spectrum |
| `spectrum_name` | str | Spectrum name: observation, grating, filter and MSA ID |
| `target_name` | str | Target name: observation and MSA ID |
| `object_id` | int | Numeric identifier of the object |
| `object_name` | str | The object's name |
| `grating` | str | Grating (PRISM, G140M, G235M, G395M, ...) |
| `filter` | str | NIRSpec filter (CLEAR, F070LP, F100LP, F170LP, F290LP) |
| `fits_path` | str | The file's storage key |
| `file_hash`, `science_hash`, `file_size` | | sha256 of the file and of its science content, size in bytes |
| `signal_to_noise`, `exposure_time` | float | S/N, and exposure time (s) |
| `cfpipe_version` | str | CAMPFIRE pipeline version (FITS `CMPFRVER`) |
| `crds_context`, `cal_version` | str | CRDS context and `jwst` version of the calibration |
| `date_obs`, `reduced_at` | str | Observation date and reduction time (FITS `CMPFRTIM`) |
| `redshift_auto` | float | Automatic redshift of this spectrum |
| `do_not_use` | bool | An inspector marked the spectrum as one [not to use](/docs/inspection/flags) for measurements |
| `wave_min`, `wave_max` | float | First and last wavelength with valid data (µm) |
| `gap_min`, `gap_max` | float | The detector gap (µm), empty when there is none |
| `extraction` | str | `optimal`, `boxcar-3px` or `aperture` (FITS `CMPFROPT`) |
| `has_stuck_shutter`, `has_bkg_override` | bool | In at least one exposure, a shutter was stuck closed, or the background exposures were chosen by hand; empty when the exposures are not recorded |
| `program_slug`, `observation`, `field` | str | Program, observation and field |
| `local_path` | str | Path of the downloaded file under `products/`, if downloaded |

**photometry.csv** has one row per object and photometric catalog: `object_id`, `object_name`, `field`, `catalog_name`, `catalog_id`, `match_distance_arcsec`, `photo_z`, `photo_z_err_lo`, `photo_z_err_hi`, then `f_<band>` and `e_<band>` for each band, in µJy.

**lines.csv** has one row per fitted spectrum: the fit's redshift, kinematics and versions, then `f_<line>`, `e_<line>` (flux and uncertainty, erg s⁻¹ cm⁻²), `ew_<line>`, `ewe_<line>` (rest-frame equivalent width and uncertainty, Å) and `flag_<line>` for each line.

<!-- /live -->

---

## Common options

Commands that contact the server take `--base-url URL` to use another API address; `CAMPFIRE_API_URL` sets it for every command. `campfire --version` prints the version, and `campfire COMMAND --help` lists a command's options.

The `campfire` command also has commands for the archive's maintainers (publishing reductions and releases); they are not documented here.

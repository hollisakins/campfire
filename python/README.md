# CAMPFIRE Python Client

Python package for querying, downloading, and analyzing NIRSpec spectroscopic data from the CAMPFIRE archive. Includes a **CLI** for catalog sync and bulk downloads, and a **Python client** for interactive analysis.

## Installation

```bash
pip install campfire-jwst               # client, CLI, cutouts, calibration, stacking
pip install "campfire-jwst[plotting]"   # with interactive Plotly figures
pip install "campfire-jwst[all]"        # Plotly + specutils
```

The package is `campfire-jwst` on PyPI; it installs the `campfire` command and
the `campfire` Python package. It depends on `campfire-layout`, a
zero-dependency package from the same repository, released with it. See
[Getting Started](https://campfire-jwst.org/docs/api/getting-started).

### From a checkout

The repo-root installer handles ordering, extras and the conda environment:
`python3 install.py` (see the top-level README). Manually, install
`campfire-layout` first so the editable copy satisfies the client's pin:

```bash
pip install -e ./layout
pip install -e ./python            # or "./python[all]"
```

### Deploy machines (`[deploy]`)

The `deploy` extra covers publication workflows (`campfire deploy`, the
annotation round-trips in `campfire pull`). Deploy machines also need
`campfire-pipeline`, since several deploy paths reuse pipeline code directly
(the stuck-shutter TOML reader and writer that `campfire config push / pull`
sync the lists with, the `Field` skip-glob loader, jwst-based WCS for mask
imports). The pipeline isn't on PyPI, so the extra doesn't list it; install it
editable from a checkout:

```bash
pip install -e ./layout -e ./pipeline -e "./python[deploy]"
```

(`install.py --profiles deploy` does exactly this, in this order.)

### FitsGL producer (`[fitsgl]`)

The `fitsgl` extra pulls in [FitsGL](https://github.com/hollisakins/fitsgl)'s
`fitsgl-py` producer (`fitsgl` on PyPI), used by the map/cutout tile-pyramid
deploy path (epic #337):

```bash
pip install -e "./python[fitsgl]"
```

**Local co-development (recommended when editing FitsGL too):** check both repos
out side by side and install `fitsgl-py` editable *first*, then the base client —
pip then treats the `fitsgl` requirement as already satisfied and never fetches
it from PyPI, so your local edits stay live:

```
parent/
├── campfire/          # this repo
└── fitsgl/            # https://github.com/hollisakins/fitsgl
    └── fitsgl-py/
```

```bash
pip install -e ../fitsgl/fitsgl-py[deploy]   # editable, from the sibling checkout
pip install -e .                             # base client (leaves fitsgl untouched)
```

Confirm the library imports resolve:

```python
from fitsgl.build import build_dataset
from fitsgl.build_pyramid import build_pyramid
from fitsgl.deploy import deploy_dataset
```

## Authentication

```bash
campfire login              # Browser-based OAuth (recommended)
campfire login --api-key    # Paste an API key (sync, pull and the client; not deploy or config)
```

## CLI Workflow

### 1. Sync the catalog

```bash
campfire sync               # Pulls full object/spectra metadata (~seconds)
```

This downloads the complete catalog into a local SQLite database and exports `objects.csv` + `spectra.csv`. No FITS files are downloaded. Safe to run often — refreshes inspection results, redshifts, and flags. After the first run a sync is incremental: only rows changed since the last sync are fetched, and rows removed on the server (regrouped objects, revoked spectra) are deleted locally. The file index covers the final products the client can download; a pull that asks for `--products exposures` (or `expmaps`) indexes them for its selection on demand. `campfire sync --full` re-walks everything. The tail of a sync names the newest published data release (`DR2026.1 published 2026-11-01; you are on live`) and, when your program access changed since your last full sync, asks for `campfire sync --full` (an incremental sync keys on what changed on the server, and a grant changes nothing there).

An account that reads the data releases gets the newest one wherever it names none: `campfire sync` fetches its catalog into `dr/<tag>/`, `campfire pull` takes its files (for imaging, each field's newest release), and `Campfire()` reads it. `campfire sync` also fetches the next release once it is published.

### 2. Download data

`campfire pull` takes a modality first: `spectroscopy` (`spec`) or `imaging` (`im`).

```bash
campfire pull spec --obs ember_uds_p4                     # spectra of an observation
campfire pull spec --program EMBER-UDS                    # ... of a program
campfire pull spec --field cosmos --grating PRISM         # ... of a field, one grating
campfire pull spec --obs ember_uds_p4 --products spectra,exposures
campfire pull im --field cosmos --filters f444w --tile A1 # mosaics
campfire pull im --field nep --products exposures,expmaps # inputs for your own mosaics
campfire pull --stale                                     # replace files reprocessed on the server, any modality
```

`--products` defaults to the finals (`spectra` / `mosaics`); `--instrument` defaults to every
instrument of the modality. A narrower (`--grating`, `--filters`, `--tile`) that matches nothing
is an error listing what is available. `campfire push spec|im` takes the same options.

A pull never replaces a file changed on this machine since it was downloaded or deployed, such
as a new reduction: it keeps the file and lists it. `--force` takes the archive's version and
moves yours to `.superseded/` beside it.

### 2b. Publish emission-line fits (deploy machines)

```bash
campfire pull spec --obs ember_uds_p4            # also writes reference/nirspec/<obs>/redshifts.toml
cfpipe nirspec linefit --obs ember_uds_p4   # pipeline: fits at the inspected redshifts
campfire deploy lines --obs ember_uds_p4    # line_fits rows (+ _lines.fits on OSN)
```

A NIRSpec deploy can move the MSA shutter positions into the frame of the field's NIRCam mosaics,
so that they sit right on the map. It needs two files:

- a catalog in the frame of the mosaics (FITS or ECSV), such as sources extracted from them. Put it
  in `reference/nircam/<field>/astrom_cats/` and name it in `fields.toml`:
  ```toml
  [uds.nircam]
  shutter_catalog = "<file>"
  ```
- the catalog the MSA was planned with, `products/nirspec/<obs>/<obs>_msacat.csv`. Export it by
  hand from APT, as a CSV with `RA` and `DEC` columns in degrees.

An observation with neither deploys the raw positions. With only one of the two, or when too few
sources match, the deploy says so and keeps the positions that are already in the database.
`--skip-astrometry` writes the raw ones.

### 2c. Pull a data release

```bash
campfire dr list                                  # the releases you may read
campfire pull spec --dr DR2026.1                  # the release's catalog into dr/DR2026.1/, then a listing
campfire pull spec --dr DR2026.1 --obs ember_uds_p4  # its frozen spectra for a selection (--program / --field / --all)
campfire pull im --dr DR2026.1 --field cosmos     # its frozen mosaics
campfire pull spec --dr DR2026.1 --public-only    # the public release only, without proprietary data
campfire identify spectra/*.fits                  # what each file is: "in DR2026.1, still current", ...
campfire cite DR2026.1 [--obs X | --program P]    # the citation sentence for the release as you read it
```

A release pull never touches the live tree or the live mirror: the catalog
goes to `dr/<tag>/meta/campfire.db` (built from the release's bundle, verified
against its checksums) and the bytes to `dr/<tag>/products/`, verified against
the release's file list and resumable at file granularity. The data of a
release needs a CAMPFIRE account: run `campfire login`
first (any account reads a published release; `campfire dr list` and
`campfire pull --dr` say so when you are not logged in). A release already
pulled is read with no login and no network. The pull also
fetches the release's proprietary data: the programs you have access to that
were proprietary when the release was frozen, as the portal shows them to you.
In that release they remain visible only to users with access, even after the
programs become public. They are named on their own line and kept beside the
release in `dr/<tag>/proprietary/`; they are not part of the public release.
`campfire identify` hashes a file (whole-file
sha256, plus the science hash when the pipeline is installed), looks the hashes
up in every store on this machine and then on the server under your program
scope, and answers in one line per file; `--offline` skips the server.

`campfire cite TAG` prints the sentence to put in a paper: the release's DOI,
plus the proprietary programs among those you hold (or `--program` / `--obs`
select) described with the pipeline version and CRDS context they were
reduced with, as the release records them; public programs are covered by
the DOI. It reads the pulled release when there is one (no network) and the
server otherwise; every pulled release carries the same sentence in
`dr/<tag>/README.md`.

### 2c-bis. Publish a data release (admins)

`campfire dr release` cuts a release end to end; its last step, also run on its
own as `campfire dr publish TAG`, gives the release its DOI and makes it visible:

```bash
campfire dr publish nirspec-v1.0             # a DOI record on Zenodo, then published
campfire dr publish nirspec-v1.0 --sandbox   # a rehearsal on sandbox.zenodo.org (test DOI, 10.5072/...)
campfire dr publish nirspec-v1.0 --no-doi    # without a DOI (--doi DOI: one minted elsewhere)
campfire dr deposit status nirspec-v1.0      # how far the publication is
campfire dr deposit preview nirspec-v1.0     # the Zenodo record as it would be proposed, to read (preview.html)
campfire dr deposit update nirspec-v1.0      # edit the metadata of a published record
campfire dr deposit umbrella [--sandbox]     # once: the record every release is part of
campfire dr authors nirspec-v1.0 --suggest   # a draft author list (deployers, inspectors); sets nothing
campfire dr doi nirspec-v1.0 [DOI]           # show, or set / correct on a release that is out
```

Publishing is a sequence (reserve the DOI, build the bundle with it, check,
review, deposit, activate), recorded step by step: stopped anywhere, the same
command goes on from the first step that is not done, and a release never gets
a second DOI. It starts only once the release's page is written: some text,
and no TODO line of the draft left (`campfire dr page push TAG DIR`).

At the review the command stops and writes the proposed Zenodo record to
`./<tag>-zenodo/` (`--review-dir DIR`): `description.md`, the description in
Markdown, and `record.json`, whose `editable` keys (title, creators, keywords)
may be changed and whose `fixed` keys may not; `preview.html` shows the result.
Edit them, then run the same command again: what the folder holds is checked,
saved with the release and deposited, from whichever machine goes on.
`--no-review` deposits the proposal without stopping. The description is written
from a template per kind of release, `campfire/data/zenodo_description_spectroscopy.md`
and `zenodo_description_imaging.md` (what the release holds, with its numbers
as placeholders, how to get the data, how to cite it); edit a template to
change what every record says. The default release page `dr release` drafts
is a template too (`campfire/data/release_page_*.md`). A published record's
description, title, creators and keywords are changed with `dr deposit update`
(run once to get the folder, edit, run again to send); its files and DOI stay. The Zenodo token is read from `CAMPFIRE_ZENODO_TOKEN` in the environment of
that one command (for example `op run --env-file zenodo.env -- campfire dr
publish ...`); it is never read from a file or printed. The real site and the
sandbox are separate, with separate accounts and tokens.

After publication:

```bash
campfire dr erratum add nirspec-v1.0 "Text" [--date YYYY-MM-DD]   # a dated erratum on the release's page
campfire dr erratum list nirspec-v1.0                             # with their ids
campfire dr erratum remove ID [--yes]
campfire dr withdraw nirspec-v1.0 --reason "..." [--affects "..."] [--replaced-by TAG]
campfire dr retire cosmos-v1.2                                    # a field release gives up its mosaics
```

Errata are shown on the release's page, newest first; they are not part of its
data and do not change its bundle. A withdrawn release's page says why, what is
affected and what replaces it (`--replaced-by`, else the next release of its
collection), and nothing of its data; its Zenodo record is marked withdrawn
(title and a notice above the description), never deleted. The marking needs
`CAMPFIRE_ZENODO_TOKEN`: without it the release is withdrawn and the command
says the record is not marked yet; running it again finishes, and also
replaces the reason when you give another one. `dr publish` of a withdrawn
release takes the marking off the same way. `dr retire` says when a release
does not meet the retirement guideline (a year old, or two newer versions of
its field published) and asks before going on.

### 2d. Record what you used from live

```bash
campfire provenance --obs ember_uds_p4 -o paper.campfire.json     # or --list SLUG, --program P, --object NAME
campfire provenance check paper.campfire.json [--dr DR2026.1] [--offline]
campfire pull --provenance paper.campfire.json                     # the recorded bytes, from wherever still holds them
```

Work from live has no citation until a release freezes it. A provenance file
records, from the local ledgers only, the objects of a selection as they are
now (version, redshift, quality) and every spectrum's file with the sha256 of
the bytes on your disk beside the registry's, the pipeline version, and the
releases on this machine already holding it. `check` re-hashes the files,
asks the archive what it knows about the recorded bytes (`identify`), and with
`--dr` says whether that pulled release holds the same science for each file.
It exits 1 when a file was modified or no longer resolves. `pull --provenance`
fetches the recorded bytes back: into the live tree while live still carries
exactly those bytes, otherwise from the release holding them (into
`dr/<tag>/products/`, after loading that release's catalog), preferring exact
bytes over the same science under a stamp; a file on disk with other bytes is
set aside under `.superseded/` first, and a file nothing holds any more is
reported (exit 1).

### 3. Check status

```bash
campfire status             # Credentials, catalog stats, downloads, disk usage
campfire pull spec           # List available observations and download status (pull im: fields)
```

### CSV-only workflow

After `campfire sync`, the CSV catalogs are ready for pandas/astropy:

```python
from astropy.table import Table
objects = Table.read('~/campfire/meta/objects.csv')
high_z = objects[objects['redshift'] > 3.0]
```

## Python Client

The `Campfire` class queries the local catalog when available, falling back to the remote API. For an account that reads the data releases, `Campfire()` reads the newest release on the machine and prints its tag; name the release (`Campfire(dr=tag)`) in work you publish.

```python
from campfire import Campfire

cf = Campfire()

# Sync the catalog (same as CLI)
cf.sync()

# Query objects (one row per sky position; inspection state lives here)
objects = cf.query_objects(
    redshift_range=(3.0, 6.0),
    redshift_quality=[2, 3],
    inspected_only=True,
)

# Query spectra (flat, one row per spectrum)
spectra = cf.query_spectra(gratings=['PRISM'])

# Filter by tags (object-level)
lrds = cf.query_objects(tags=['lrd', 'blagn'])

# Make a tag of your own (private unless you say otherwise) and put objects on it
cf.create_tag('High z', slug='yourname/high-z')
cf.tag_objects('yourname/high-z', objects)      # a table, a list of names, or one name
cf.untag_objects('yourname/high-z', ['CAMPFIRE-J095850.12+021234.5'])
cf.edit_tag('yourname/high-z', visibility='public_read')
cf.delete_tag('yourname/high-z', force=True)    # without force, only a tag with no objects

# Download FITS files
cf.download(observations=['ember_uds_p4'], gratings=['PRISM'])

# Open a spectrum by its name (local FITS if downloaded, API fallback otherwise)
spec = cf.open_spectrum('ember_uds_p4_prism_clear_123456')
print(spec.wavelength.shape, spec.fnu.shape)

# Iterate over all matching objects (cursor pagination — flat cost per page)
for obj in cf.iter_objects(tags=['lrd']):
    print(obj['object_name'], obj['redshift'])

# Or page by hand: the table's meta carries the next cursor
page = cf.query_objects(fields=['cosmos'], limit=500, remote=True)
nxt = page.meta['pagination']['next_cursor']       # None on the last page
```

### Working with objects

`cf.get_object()` returns a typed `Object` dataclass with spectra and photometry attached:

```python
obj = cf.get_object('ember_uds_p4_123456')

print(obj)
# Object(ember_uds_p4_123456, z=3.4210, cosmos)
#   3 spectra (G140M, G395M, PRISM)
#   tags: lrd
#   Photometry(8 bands, UVCANDELS, photo_z=3.51)

# SpectrumCollection — numpy-style filtering
prism = obj.spectra[obj.spectra.grating == 'PRISM']
spec = prism[0].open()          # SpectrumData

# Photometry
obj.photometry.bands            # ['f115w', 'f150w', ...]
obj.photometry['f444w'].flux    # μJy
obj.photometry.to_table()       # astropy Table
```

### Spectra view

`query_spectra` is the flat per-spectrum query. Each row has
`spectrum_id`, `spectrum_name`, `target_name`, `object_id`, `object_name`, `grating`, `fits_path`,
and `redshift_auto`, and:

- `do_not_use`: an inspector marked the spectrum as one not to use for
  measurements (contamination, an overlapping spectrum, ...). It says nothing
  about the redshift, which can still be good.
- `wave_min`, `wave_max`: first and last wavelength with valid data (μm).
  `gap_min`, `gap_max`: the detector gap, empty when there is none.
- `extraction`: how the 1D spectrum was extracted.
- `has_stuck_shutter`, `has_bkg_override`: a shutter was stuck closed, or the
  background nods were set by hand, in at least one exposure. The `EXPOSURES`
  table of the FITS file says which. Empty when the exposures are not recorded.

Inspection filters (`redshift_range`, `redshift_quality`, `inspected_only`)
join through the parent object.

```python
# PRISM spectra with inspected redshifts, without those marked do-not-use
good = cf.query_spectra(
    gratings=['PRISM'],
    inspected_only=True,
    do_not_use=False,
)

# Those that cover 4.5 μm
covered = good[(good['wave_min'] < 4.5) & (good['wave_max'] > 4.5)]

# Open one
spec = cf.open_spectrum(good[0]['spectrum_name'])
```

### Spectrum Access

```python
from campfire import SpectrumData

spec = cf.open_spectrum('ember_uds_p4_prism_clear_123456')
spec.wavelength   # np.ndarray, microns
spec.fnu          # np.ndarray, microjansky (f_ν)
spec.fnu_err      # np.ndarray
spec.flam         # np.ndarray, erg/s/cm²/Å (auto-computed from fnu if not in FITS)
spec.flam_err     # np.ndarray
spec.header       # FITS header as dict

spec.plot()                     # quick-look f_ν plot (matplotlib)
spec.plot(flux_unit='flam')     # or in f_λ

# Or open any FITS file directly
spec = SpectrumData.from_fits('/path/to/file.fits')
```

### Emission-line catalog

`campfire sync` also pulls the emission-line fits (`meta/lines.csv`, one row per
spectrum with `f_<line>` / `e_<line>` / `ew_<line>` / `ewe_<line>` / `flag_<line>`
columns per line; fluxes in erg/s/cm², rest-frame EW in Å, flags per
`campfire.flags.LineFlags`). They are measured by the pipeline **at the inspected
redshift only**:

```python
t = cf.query_lines(observations=["ember_uds_p4"], min_quality=4, exclude_stale=True)
t["spectrum_name", "z_used", "f_Halpha", "e_Halpha", "ew_OIII5007", "flag_Halpha"]
cf.query_lines(wide=False)   # nested per-line dicts in a `lines` column
```

`z_used` / `z_quality` say which redshift the fluxes were fit at; `stale_redshift` /
`stale_spectrum` flag fits whose inspected redshift or spectrum changed since.

### SQL

`cf.sql("SELECT ...")` and `campfire sql "SELECT ..."` run one `SELECT` on the
server's catalog (`POST /api/v1/sql`), not on the local one: up to 50,000 rows,
30 s. The tables: https://campfire-jwst.org/docs/api/sql.

### Staleness Detection

When spectra are reprocessed on the server, `sync()` detects the change:

```python
result = cf.sync()
if result['stale_count'] > 0:
    print(f"{result['stale_count']} files updated on server")
    cf.download(stale_only=True)
```

### Data releases

A data release is a frozen, citable copy of the published catalog
(format: `python/dr-format-v1.md`). Once pulled (`campfire pull spec --dr DR2026.1`,
which lands the release under `$CAMPFIRE_ROOT/dr/DR2026.1/`), a client opened on
it reads that store and nothing else: no login, no network, no silent fallback to
the live catalog. Anything only the live service answers (`remote=True`, a
predicate tree `q=`, `sync()`, `download()`, cutouts) raises `DRModeError`.
A name the release does not hold is `None` (`get_object`, `get_spectrum`), as on live.

```python
from campfire import Campfire
dr = Campfire(dr="DR2026.1")
dr.release["doi"], dr.release["frozen_at"]
dr.cite()                                    # the release's citation: authors, date, name, DOI
t = dr.query_objects(redshift_range=(5, 7))
t.meta["channel"], t.meta["release"]        # "dr", "DR2026.1" (a live table says "live")
dr.query_lines()                             # stale fits dropped by default on a release
dr.open_spectrum("rubies_uds3_prism_12345")  # from dr/DR2026.1/products/, never the API
```

A release holds its public tables, with the columns of its own data model. It
carries no photometry and no tags: these stay in the live catalog, so on a
release `get_object()` gives an object neither, and a `has_photometry` or
`tags` filter raises `DRModeError`.
`files.sha256` is the hash of the file the release hands out (the stamped copy
when there is one), and `spectra.file_hash` the hash of the file as reduced.
`campfire.dr_store.load_release(session, tag)` is the
loader `pull --dr` runs: it keeps the bundle, verifies it against the server's
hash and its `SHA256SUMS`, and builds the store from it. A store built by
another client version is rebuilt from the kept bundle when it is opened, with
no network. When the release's proprietary data has been pulled to this machine
(`campfire.dr_member`), the client reads it beside the public release, each row
saying which it is from (`release_part`: `public` or `proprietary`), and
`cite()` names those programs on a line of their own;
`Campfire(dr="DR2026.1", public_only=True)` opens the public release only.

### Plotting

```python
from campfire import plot_spectrum, plot_redshift_fit

data = cf.get_spectrum_data('ember_uds_p4_prism_clear_123456')
fig = plot_spectrum(data, redshift=2.5, show_emission_lines=True)
fig.show()
```

### NIRCam Cutouts

Generate publication-quality RGB cutout images with vector shutter overlays. Cutout images and shutter geometry are cached locally after the first fetch.

```python
import matplotlib.pyplot as plt

fig, ax = plt.subplots(figsize=(5, 5))
cf.plot_cutout('ember_uds_p4_123456', fov=3.2, ax=ax)
fig.savefig('cutout.pdf')  # vector shutter overlay in PDF
```

Control which shutters are shown:

```python
cf.plot_cutout('obj_name', fov=3.2, shutters='target', ax=ax)  # target only
cf.plot_cutout('obj_name', fov=3.2, shutters=False, ax=ax)     # no shutters
```

Customize shutter style — use `"box"` (default) or `"corners"` (JADES-style L-shaped marks):

```python
cf.plot_cutout('obj_name', fov=3.2, ax=ax, shutter_style={
    "target": {"marker": "corners", "edgecolor": "cyan"},
    "other": {"marker": "corners", "edgecolor": "white", "linewidth": 0.5},
})
```

For full control, fetch data separately and use `plot_cutout` directly:

```python
from campfire.imaging import plot_cutout

path = cf.get_cutout('obj_name', fov=3.2)       # cached PNG
data = cf.get_shutters('obj_name', fov=3.2)     # cached JSON
plot_cutout(path, shutters=data, target_names=cf.get_object('obj_name').spectra.target_name, fov=3.2, ax=ax)
```

### Calibration & stacking

Flux-calibrate spectra against broadband photometry and stack multiple
spectra onto a common wavelength grid.

```python
from campfire import calibrate_to_photometry, stack_spectra, calibrate_and_stack

obj = cf.get_object('ember_uds_p4_123456')
prism = obj.spectra[obj.spectra.grating == 'PRISM']

# Calibrate a single spectrum to match photometry
result = calibrate_to_photometry(prism[0], obj.photometry, method='chebyshev')
result.plot()                  # diagnostic plot

# Stack already-loaded SpectrumData
stacked = stack_spectra([s.open() for s in prism], method='weighted_mean',
                        object_name=obj.object_name)

# Combined: per-spectrum calibrate → resample → stack
combined = calibrate_and_stack(prism, photometry=obj.photometry,
                               method='chebyshev', stacking_method='weighted_mean',
                               object_name=obj.object_name)
combined.plot()
```

See the [docs site](https://campfire-jwst.org/docs/api/python-client#calibration--stacking) for the full reference.

## Architecture

```
campfire sync       → pulls full catalog into SQLite + CSVs (no FITS)
campfire pull spec|im → downloads data products by modality (obs/program/field, filter/tile)

Campfire.sync()          → same as campfire sync
Campfire.download()      → same as campfire pull spec
Campfire.query_objects() → one row per sky position (inspection state, tags)
Campfire.query_spectra() → one row per spectrum (fits_path, do_not_use)
Campfire.iter_objects()  → cursor-paginated stream of matching objects
Campfire.iter_spectra()  → cursor-paginated stream of matching spectra
Campfire.get_object()    → Object dataclass with .spectra + .photometry
Campfire.open_spectrum() → opens local FITS by spectrum_name (or downloads on demand)
Campfire.plot_cutout()   → NIRCam RGB cutout with vector shutter overlay
Campfire.get_cutout()    → cached PNG cutout
Campfire.get_shutters()  → cached shutter geometry JSON
```

## Full Documentation

See the [CAMPFIRE docs](https://campfire-jwst.org/docs/api) for the complete reference.

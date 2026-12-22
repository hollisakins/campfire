# CAMPFIRE Pipeline

JWST data reduction pipeline for NIRSpec MSA spectroscopy, NIRCam imaging and MIRI imaging. 
Essentially a wrapper around the official STScI [`jwst`](https://github.com/spacetelescope/jwst) calibration pipeline,
but with several custom stages for improved background subtraction, 1/f noise subtraction, spectral extraction, and redshift fitting.

## Installation

```bash
pip install campfire-pipeline            # the latest release
pip install campfire-pipeline==X.Y.Z     # a specific one (see CHANGELOG.md)
```

This installs the `cfpipe` command. Each release pins its `jwst` stack exactly
(another version is another calibration), so give it its own environment.

From a checkout, install `campfire-layout` (a zero-dependency sibling package)
first, then the pipeline, both editable; or use the repo-root `install.py`:

```bash
pip install -e ./layout -e ./pipeline
```

Requires Python 3.12+ and the following environment:
- A [CRDS](https://jwst-crds.stsci.edu/) cache (`CRDS_PATH` and `CRDS_SERVER_URL` env vars)
- Raw JWST data downloaded from MAST

Key dependencies: `jwst`, `astropy`, `numpy`, `scipy`, `matplotlib`, `click`
- For redshift fitting: `numba`, `spectres`. The template grids are downloaded on first use; building them yourself (`cfpipe nirspec make-templates`) needs the [bagpipes fork](https://github.com/hollisakins/bagpipes) (branch `custom`) with the BPASS stellar grids, which is not installed with the pipeline
- For NIRCam processing: `snowblind`, `photutils`

## CLI Usage

The pipeline installs a unified `cfpipe` CLI with subcommands for each instrument:

### NIRSpec

```bash
# Full reduction (all stages)
cfpipe nirspec run --obs <observation_name> --all --processes 4

# Individual stages
cfpipe nirspec stage1        --obs <obs> --processes 4    # Detector-level calibration
cfpipe nirspec stage2a       --obs <obs>                   # WCS assignment + pathloss
cfpipe nirspec stage2b       --obs <obs>                   # Nodded background subtraction
cfpipe nirspec stage3        --obs <obs> --processes 4     # Extraction + combination
cfpipe nirspec zfit          --obs <obs>                   # Redshift fitting
cfpipe nirspec summary       --obs <obs>                   # Generate metadata summary
cfpipe nirspec linefit       --obs <obs> --processes 4     # Emission-line fluxes at the INSPECTED redshift
cfpipe nirspec detect-stuck  --obs <obs> --processes 4     # Auto-detect stuck shutters

# Manual masks for shorts/artifacts on rate files (DS9 polygons → DQ DO_NOT_USE)
cfpipe nirspec mask edit     --obs <obs>                   # Draw polygons in DS9 (saves to observations.toml)
cfpipe nirspec mask apply    --obs <obs>                   # Restore + re-bkgsub with current masks
cfpipe nirspec mask validate --obs <obs>                   # Parse and report pixel counts
cfpipe nirspec mask clear    --obs <obs> --exposure <basename>  # Remove a mask entry

# Build missing or stale redshift-fitting template grids (zfit also does this itself)
cfpipe nirspec make-templates
```

NIRSpec IFU observations (`mode = "ifu"` in `observations.toml`) run through the same command group, with their own stage 2 and stage 3:

```bash
cfpipe nirspec run --obs <obs> --all --processes 4           # stage1, stage2, stage3, summary, zfit
cfpipe nirspec stage2 --obs <obs> --processes 4              # Calibration, masks, source mask and astrometry, per-slice background
cfpipe nirspec stage3 --obs <obs> --processes 4              # Outlier rejection, cube, background, extraction
```

`zfit`, `linefit` and `summary` work on an IFU observation as on an MSA one. The products are one `<obs>_<grating>_<filter>_<id>_spec.fits` per target and grating/filter: the target's 1D spectrum (`SPEC1D`, as for MSA, plus `apcorr`: the point-source aperture correction for circular apertures of 0.10–0.50", applied only to targets with `point_source = true`) and the background-subtracted cube it came from (`SCI`, `ERR`, ...; the layout is in `nirspec/ifu/spectrum.py`). The cube's WCS is tied to the field's NIRCam imaging when there is any. Working files beside them: the cube `<obs>_<grating>_<filter>_s3d.fits`, the source mask `<obs>_srcmask.fits`, and the QA plots (`_srcmask.pdf`, `_slicebg.pdf`, `_cube.pdf`, `_spec.pdf`). Targets are prior positions written into the observation, each with its extraction aperture:

```toml
[my_ifu_obs]
field = "a2744"
program = "blackthunder"
data_subdir = "5015"
mode = "ifu"
files = ["jw05015022001*"]

[[my_ifu_obs.targets]]
id = 1                      # integer, unique in the observation
ra = 3.5798375
dec = -30.4015722
radius = 0.3                # aperture radius, arcsec (default 0.25); or a, b (arcsec), pa (deg E of N)
point_source = true         # apply the point-source aperture correction to the fluxes (default false)
```

Stage 3 extracts again from an existing cube, so an aperture can be changed without rebuilding it. When the IFU data correlate too poorly with the imaging for the registration to be trusted (the log says it was rejected), set the IFU WCS's offset from the imaging by hand, e.g. from a line's peak in the cube against the source's imaging position: `[<obs>.stage2.source_mask] offset = [east, north]` (arcsec), then rerun `stage2` and `stage3 --overwrite`. Settings are `[nirspec.ifu.stage1]` (differences from `[nirspec.stage1]`), `[nirspec.ifu.stage2]` and `[nirspec.ifu.stage3]`; per observation, `[<obs>.stage2]` etc.


Every reduction command (`run`, `stage1`–`stage3`, `zfit`, `linefit`, `detect-stuck`)
takes `--grating` and `--filter` to process only exposures of those settings, e.g.
`cfpipe nirspec run --obs <obs> --all --grating g395m` or `--grating g140m --filter f100lp`
(G140M/G140H come with two filters). Values are case-insensitive; several values of one
flag are OR'd, the two flags AND'd, and they combine with `--source-ids`. A selection that
matches nothing in the observation is an error that lists the settings present. `summary`
always covers every product on disk.

#### Emission-line fluxes (post-inspection)

`linefit` is not part of `run --all`: it needs the redshifts that inspectors set on
the portal *after* a deploy. `campfire pull spec --obs <obs>` materializes them to
`reference/nirspec/<obs>/redshifts.toml`; `linefit` then fits every spectrum whose
object is at or above `[nirspec.line_fitting].min_quality` (default 3, probable),
skips the rest, and writes `<base>_lines.fits` (+ a QA PDF) next to the spectrum.
Re-running refits only spectra whose redshift, quality or bytes changed.
`linefit` needs only the observation name (its inputs sit at layout-derived
paths), so it runs on any machine that has done the pull — `observations.toml`
is optional and only supplies `[<obs>.line_fitting]` overrides.
Close free-ratio doublets (CIII], [OII], [SII], MgII, CIV, OIII], NV) are reported
both per component and as a total under the doublet's own name (`CIII1908`,
`OII3727`, `SII6725`, ...) that means the same thing whether or not the grating
resolves the pair — select on the total, not on a component.
`campfire deploy lines --obs <obs>` (or a full deploy) publishes the rows to the
`line_fits` catalog. `--allow-auto` falls back to the `zfit` redshift for
QA runs; those products are stamped `ZSRC=auto` and are refused by deploy unless
`--allow-auto-z`.

```bash
campfire pull spec --obs ember_uds_p4
cfpipe nirspec linefit --obs ember_uds_p4 -p 8
campfire deploy lines --obs ember_uds_p4
```

#### Manual masks

Some NIRSpec exposures show mild detector-level artifacts (shorts, etc.) that
are easy to spot on rate files but not in the bkg-subtracted spectra. Draw
polygon regions around them in DS9 (image coords); they are stored inline in
`observations.toml` and OR'd as `DO_NOT_USE` into the rate file DQ array
before stage1 background subtraction.

```toml
[my_obs.masks]
"jw01234001001_nrs1" = """
image
polygon(120,540,180,540,180,610,120,610)
"""
```

DS9 is a soft dependency: `mask edit` falls back to manual instructions if
`ds9`/`xpaset` aren't on PATH. Stage 2a auto-detects stale masks (via the
`CFMASKSH` header sentinel) and re-applies them transparently.

##### Rate file state (CFBKG / CFBKGMASK / CFDQMASK extensions)

Stage 1 background subtraction stores all of its state inside the rate file
itself, not as separate sidecar files:

| Artifact | Location | Purpose |
| --- | --- | --- |
| `CFBKGSUB` (primary header) | rate file | Boolean: bkg sub has run |
| `CFBKGRMS`, `CFBKGDT` | rate file | `var_rnoise` rescale factor + timestamp |
| `CFBKG` (ImageHDU) | rate file | The 2D background that was subtracted |
| `CFBKGMASK` (ImageHDU) | rate file | Mask used by the bkg fit |
| `CFMASKSH`, `CFMASKDT`, `CFMASKN` | rate file | Manual-mask sentinel + stats |
| `CFDQMASK` (ImageHDU) | rate file | Pixels whose DQ DNU bit a manual mask flipped |

Pre-2026-05 rate files (which carried `_bkg.fits`, `_mask.fits`,
`_manual_dq.fits` as separate files alongside the rate) are not compatible
with the new code path — re-run `cfpipe nirspec stage1 --obs <obs> --overwrite`
from uncal to migrate. There is no upgrade tool by design: the old
disk-sidecar layout had no atomic guarantee with the rate file's SCI/DQ
arrays, which is the exact desync hazard this change exists to remove.

### NIRCam

*Somewhat under construction*

```bash
# Full reduction
cfpipe nircam run --field <field_name> --all --processes 4

# Individual stages
cfpipe nircam stage1 --field <field> --filters f444w f150w --processes 4
cfpipe nircam stage2 --field <field> --filters f444w --processes 4
cfpipe nircam stage3 --field <field> --filters f444w
```

### MIRI

Full-frame MIRI imaging, with the phases of the NIRCam arm. A field's MIRI
filters go in `[<field>.miri]` of `fields.toml`; settings are `[miri.*]`.

```bash
# Full reduction
cfpipe miri run --field <field_name> --all --processes 8

# One phase, or one step
cfpipe miri process --field <field> --filters f770w f2100w --processes 8
cfpipe miri align   --field <field>
cfpipe miri combine --field <field> --filters f770w
cfpipe miri superbg --field <field> --filters f770w --overwrite
cfpipe miri status  --field <field>
```

`process` is `detector1 -> image2 -> edge -> superbg -> bkg -> preview`.
`superbg` works on all of a filter's exposures at once, so it waits until
every exposure of the filter has reached it. Once it has run, it rebuilds
only the visits whose pools change (a new, skipped or remade exposure, a new
`.reg` mask or mask file), and `bkg` runs again on those.

The masks `superbg` finds miss faint sources the finished mosaic shows. To
mask them too, once the mosaics are made and their source masks checked:

```bash
cfpipe miri srcmask --field <field> --filters f770w
```

writes the tiles' masks to `<masks>/srcmask/f770w/`, to be named in
`[<field>.miri.superbg.by_filter.f770w]` as
`mask_file = "srcmask/f770w/*.fits"`; the next `process` rebuilds the visits
they touch.

Each visit's template needs about a dozen dithered exposures taken within a
few days. A field with a single pointing does not have them; `superbg` warns,
and other MIRI imaging from the same days can fill in:

```bash
cfpipe miri auxiliary --field <field>     # list what the archive has
cfpipe download --program 2732 --instrument miri --obs-id 2 --filters f770w
```

List the chosen exposures as `auxiliary = ["jw02732002*"]` in
`[<field>.miri]`. They are reduced through `superbg` only, under
`products/miri_work/`, and never reach the mosaics.

This is experimental: reduce the field with and without them and compare.
Exposures of a blank field with large dithers helped slightly at F770W;
exposures of bright extended targets, or with a background level 10% away at
F1800W, made the mosaic worse. The `spread` column of the search (how far an
observation's pointings move) is the first thing to look at.

### Roman WFI

Roman WFI imaging, from the Level 2 exposures (`*_cal.asdf`) the Science
Operations Center calibrates. A field's Roman filters go in
`[<field>.romanwfi]` of `fields.toml`; settings are `[romanwfi.*]`.

```bash
# Level 2 files of a program, from MAST's Roman mission search; --target keeps
# the detectors that touch a Roman sky cell, or a cone ("RA Dec" and --radius)
# → $CAMPFIRE_ROOT/raw/romanwfi/{PID}/{filter}/*_cal.asdf
cfpipe download --instrument romanwfi --program 1049 --filters f158 \
    --target 149p03x33y40 --dry-run

# A field's files, brought up to date: the programs its `files` name (or, for
# files = ["*"], that it has on disk), within its region; new files are
# downloaded and files MAST has reprocessed since are replaced, wherever they
# sit under raw/romanwfi/
cfpipe romanwfi download --field nep --dry-run
# Which programs have imaging within 60 arcmin of the field's tangent point,
# and the `files` line that would add them (a slow search, minutes)
cfpipe romanwfi discover --field nep --radius 60

# A cell name read off an archive coadd made before romancal 1.2.0 is in the
# version 1 sky map, a different cell: say so (mosaics are always version 2)
cfpipe download --instrument romanwfi --program 1028 \
    --target 261p72x68y60 --skycell-version 1 --dry-run

# Full reduction (align runs only for a field that enables it)
cfpipe romanwfi run --field <field> --all --processes 3

# A Roman sky cell is a tile of any field (always 55 mas), for any instrument
cfpipe romanwfi combine --field <field> --tiles 149p03x33y40
# On a field with `region = "261p72"`: cell 261p72x68y60, then a 3x3 block
cfpipe romanwfi combine --field nep --tiles x68y60
cfpipe romanwfi combine --field nep --tiles x67-69y59-61

# One phase, or one step
cfpipe romanwfi process --field <field> --filters f087 --processes 3
cfpipe romanwfi align   --field <field>
cfpipe romanwfi combine --field <field>
cfpipe romanwfi bkg     --field <field> --overwrite
cfpipe romanwfi status  --field <field>
```

`process` is `ingest -> bkg -> detect -> preview`. `ingest` writes one FITS
file per detector under `products/romanwfi/exposures/<PID>/<filter>/`, shared
by every field whose Level 2 files include it, in MJy/sr, with the Level 2
WCS; the ASDF file under `raw/` is only read, and `romancal` is not needed.
`bkg` removes the readout pattern (a level per amplifier, per column and per
row), the sky, and puts the variances in the form the combine weights by. It
works on full detectors in double precision: allow about 4 GB per process. It
also detects the sources (`[romanwfi.detect]`) and stores them with the
exposure; `detect` runs on its own only when those settings change. Process
steps are shared, so a field cannot override them.

A run can be cut into jobs with `--shard K/N` on `process` and `combine`:
job K of N does every N-th unit of the work, starting at the K-th, so the N
jobs share nothing and can run at once (a scheduler array of N tasks, each
with its own K). Run the process shards, then `align` once, then the combine
shards. The units of `process` are the exposures. Those of `combine` are,
for a field on a projection region (`region = "270p65"`), its blocks of sky
cells, each combined in a work directory of its own; `cfpipe romanwfi status
--field <field> --by tile` lists them in the order the shards count them,
with the cells that are current. A combine shard only reads exposures: it
stops, naming them, when one it needs is not processed or not aligned, and
it gives the cells a single combine of the field would. It skips a block
whose cells are all current: each cell's manifest records what it was made
from, which is compared with the Level 2 files, maps, masks and config of
now, without the exposures. To redo one block, name it: `combine --tiles
x67-69y59-61`.

For a field of tiles (NIRCam, MIRI) the units of `combine --shard` are the
tiles. Those shards share the field's flag files and write none of them:
run the flag steps once for the field first (`cfpipe <instrument> outlier
--field <field>`), and a shard stops if an exposure has no current flag
file or, on its tiles, no current outlier flags. NIRCam's and MIRI's
`process` takes no `--shard`: steps of theirs work on a whole filter at
once. A Roman field of tiles (on a JWST field) has no combine shards.

A sky cell is written as `_sci`, `_err`, `_wht`, `_srcmask` and `_exp`
files, without the `_i2d.fits` they are cut from or the copy from before
the background subtraction (`[romanwfi.resample] keep_i2d` /
`keep_pre_bkgsub = true` keep them; a field's own tiles keep both unless
set to false). Combining a region field without `--tiles` makes its sky
cells with coverage.

With `CAMPFIRE_SCRATCH` set the exposures are working files there, made
again by `process` when a purge takes them. The detections are also kept in
a small file per exposure under `$CAMPFIRE_ROOT`
(`products/romanwfi/exposures/<PID>/<filter>/<exposure>_cat.fits`), so
`align` and `status` work without the exposures. `status --summary` prints
the counts per stage only. After a download, the first command reads each
new Level 2 file's header into the index; `status` and `plan` take `-p`
for that.

`align` checks every exposure against Gaia, and is on unless a field sets
`[<field>.romanwfi.align] enabled = false`. Its catalog is made by
`cfpipe romanwfi refcat --field <field>`, which queries Gaia DR4 over the
field's Level 2 files and so needs the network: on a cluster, run it on a
login node before the jobs. It does nothing while the catalog covers the
field, and align stops with that command when it does not. A field can name
a catalog of its own instead (`absolute = "<file>"`). Each detector of each exposure is fitted on its own
to the catalog's stars at its epoch, from the Level 2 WCS: a shift and a
2 x 2 matrix, or a shift alone with few stars. A Level 2 WCS that is wrong by
up to an arcsecond is found, corrected and reported. An exposure that cannot
be fitted keeps its Level 2 WCS, with a warning at align and at every combine.
`method = "tie"` ties the exposures of a filter to each other instead. The
maps are written to
`reference/romanwfi/<field>/align/<field>_<filter>_maps.ecsv`
(one row per exposure, with its star count, scatter and how far the Level 2
WCS was from the catalog), never to the exposures, and the combine applies
them. `combine` is NIRCam's
(masks, outlier flags, drizzle, mosaic background); mosaics are
`mosaic_romanwfi_<filter>_<field>_55mas_<tile>` under
`products/romanwfi/<field>/<filter>/`.

`process` runs the steps an exposure still needs in one pass: the Level 2
file is read once and the canonical written once (`roman/steps/chain.py`).
Working files the pipeline can make again can live on fast storage that
is purged: set `CAMPFIRE_SCRATCH`, and the Roman canonical exposures and
their previews go under it (same layout), as do the outlier step's temporary
files (`$CAMPFIRE_SCRATCH/tmp`). The Level 2 files, flag files, tie maps and
mosaics stay under `CAMPFIRE_ROOT`. Roman canonical exposures are not
published. On TACC, for example:

```bash
export CAMPFIRE_ROOT=/corral/projects/<project>/campfire   # Level 2, mosaics
export CAMPFIRE_SCRATCH=$SCRATCH/campfire                  # working files
cfpipe romanwfi run --field <field> --all --processes 8
```

A purged exposure is made again by the next `process`. Measured per WFI
detector: process reads 136 MB of the Level 2 file and writes the 351 MB
canonical; the combine reads each canonical about three times (two drizzles
for the outlier flags, one per tile, one hash) and writes only flag files and
mosaics. A Roman field's user masks go to its flag files, not the exposures.

Files already on disk go under `raw/romanwfi/{PID}/{filter}/` with their
Level 2 names, the program number without leading zeros.

### HST (ACS/WFC, WFC3/IR)

HST imaging is being built: each detector is an instrument (`cfpipe acswfc`,
`cfpipe wfc3ir`), and so far `process` calibrates RAW exposures. It needs the
`hst` extra and conda-forge's `hstcal` (`python install.py --hst`).

```bash
# RAW files go under $CAMPFIRE_ROOT/raw/acswfc/{program code}/{filter}/, the
# code being characters 2-4 of the rootname (jczgn1biq_raw.fits -> czg)
cfpipe acswfc process --field rxcj2211 --processes 4
cfpipe acswfc status --field rxcj2211
```

A field selects exposures by rootname globs that start with the instrument
letter and the program code:

```toml
[rxcj2211.acswfc]
filters = ["f814w"]
files = ["jczgn*"]
```

`calibrate` runs `calacs.e` / `calwf3.e` under the HST CRDS context of
`[<instrument>.calibrate].crds_context`, writes the distortion model, and
writes one canonical file per detector: `<rootname>_wfc1.fits` and
`<rootname>_wfc2.fits` for ACS/WFC, `<rootname>_ir.fits` for WFC3/IR, in
MJy/sr with variance planes and a JWST-convention `DQ`. An ACS
exposure takes about ten minutes on one thread (the charge-transfer
correction).

### General Commands

```bash
cfpipe config                                         # Print default config
cfpipe config > my_config.toml                        # Export for customization
cfpipe info                                           # Show paths, CRDS, versions

# NIRSpec → $CAMPFIRE_ROOT/raw/{PID}/*_uncal.fits
cfpipe download --program 6585 --instrument nirspec

# NIRSpec: just the MSA metafiles, no uncal files
cfpipe download --program 6585 --instrument nirspec --msa-only

# NIRCam  → $CAMPFIRE_ROOT/raw/nircam/{PID}/{filter}/*_uncal.fits
#           (plus manifest.ecsv per PID directory)
cfpipe download --program 1727 --instrument nircam
cfpipe download --program 1727 --instrument nircam --filters f444w --filters f150w
cfpipe download --program 1727 --instrument nircam --obs-id 1 --obs-id 2

# MIRI imaging → $CAMPFIRE_ROOT/raw/miri/{PID}/{filter}/*_uncal.fits
#           (plus manifest.ecsv per PID directory)
cfpipe download --program 1207 --instrument miri --filters f770w

# Files are found through MAST's CAOM TAP catalog (one query, seconds). The
# JWST Search API path is kept as a fallback; --target always uses it.
cfpipe download --program 1727 --instrument nircam --backend search
```

Direct instrument entry points are also available: `campfire-nirspec`, `campfire-nircam`.

## Data Directory (`$CAMPFIRE_ROOT`)

The pipeline separates source code from data. All raw data, intermediate products, configuration, and 
outputs live under a single root directory set by the `$CAMPFIRE_ROOT` environment variable. 
This keeps large data files (often hundreds of GB) out of the repository.

A typical layout:

```
$CAMPFIRE_ROOT/
├── config/
│   ├── config.toml          # Pipeline configuration overrides
│   ├── observations.toml    # NIRSpec observation definitions
│   └── fields.toml          # Imaging field definitions (NIRCam, MIRI, Roman WFI)
├── raw/                     # Raw uncalibrated FITS from MAST
│   ├── {PID}/               #   NIRSpec: flat per-PID
│   ├── nircam/{PID}/{filter}/   #   NIRCam: per-PID + per-filter, plus manifest.ecsv
│   ├── miri/{PID}/{filter}/     #   MIRI imaging: same shape as NIRCam
│   └── romanwfi/{PID}/{filter}/ #   Roman WFI: Level 2 *_cal.asdf
├── products/                # Pipeline outputs (per-observation/field)
└── cache/                   # Cached pipeline data
    ├── crds/                # CRDS cache, set by $CRDS_PATH
    └── templates/           # Cached grids for redshift fitting
```

### Observations

An **observation** is the fundamental unit of NIRSpec reduction — a group of exposures that will be reduced 
together and stacked into final 1D/2D spectral products. Critically, all exposures included in an observation 
must have been planned using the same MSA catalog, or else mismatched IDs may be stacked. Each observation is 
defined as an entry in `observations.toml` with a glob pattern pointing to raw data and any observation-specific 
reduction configuration. A single JWST program may produce multiple observations (e.g., different pointings).

NIRCam uses **fields** as the analogous, though somewhat less compilcated, concept — a defined region with 
associated filters and tile geometry, defined in `fields.toml`. MIRI imaging of the same region is part of the
same field: its filters and files go in a `[<field>.miri]` table, and the tangent point and tiles are shared.
Roman WFI imaging works the same way, in `[<field>.romanwfi]`.

See `observations.example.toml` and `fields.example.toml` in the `pipeline/` directory for the format.

## Configuration

Defaults are shipped as package data (`campfire_pipeline/data/config_default.toml`). No config file is required. Export and customize with `cfpipe config > my_config.toml`.

**Resolution order** (later wins):
1. Package defaults
2. User config: `--config` flag, or auto-discovered at `$CAMPFIRE_ROOT/config/config.toml`
3. Per-observation/field overrides (from `observations.toml` / `fields.toml`)

Config sections are namespaced by instrument: `[nirspec.stage1]`, `[nirspec.stage2]`, `[nircam.stage1.snowball]`, etc. Config controls *how* stages run (parameters, thresholds), never *whether* they run — that's determined by CLI flags and output detection.

### Calibration Data

The package ships with calibration reference data in `campfire_pipeline/data/`:
- `config_default.toml` — default pipeline configuration
- NIRSpec grating dispersion tables (FITS)
- `inoue14_igm.hdf5` — IGM absorption model (Inoue+14)
- `jades_dr4_empirical_wavecorr.asdf` — empirical wavelength correction
- `extended_jwst_nirspec_photom_0015.fits` — SPURS-derived calibration for the
  extended-wavelength reduction (`[nirspec.stage2].extend_g140m_g235m`, on by default),
  which extracts G140M/F100LP and G235M/F170LP out to 5.3 um. `Generate_Extended_Cals.py`
  is the maintainer-only tool for re-deriving this calibration if the CRDS flats change
  (see `docs/extended-wavelength-integration.md`).

## Package Structure

```
campfire_pipeline/
├── cli.py                  # cfpipe unified CLI (mounts nirspec, nircam, miri, romanwfi, acswfc, wfc3ir)
├── config.py               # Config loading, env setup
├── common/                 # Instrument-agnostic utilities
│   ├── io.py               #   Logging, file discovery
│   ├── wcs.py              #   Bounding box + DQ helpers
│   ├── spectral.py         #   Wavelength math, resampling, LSF
│   ├── query.py            #   MAST API download
│   ├── igm.py              #   IGM absorption (Inoue+14)
│   └── parallel.py         #   Parallel job dispatch
├── nirspec/                # NIRSpec spectroscopy
│   ├── cli.py              #   Click CLI
│   ├── engine.py           #   ReductionEngine orchestrator
│   ├── observation.py      #   Observation dataclass
│   ├── metafile.py         #   MSA metadata handling
│   ├── constants.py        #   Grating wavelength limits, defaults
│   ├── stage1.py           #   Detector1Pipeline + background
│   ├── stage2.py           #   WCS + nodded background subtraction
│   ├── stage3.py           #   Spec3Pipeline + optimal extraction
│   ├── extraction.py       #   Profile fitting + 1D combination
│   ├── redshift_fitting.py #   Template-based chi-squared fitting
│   ├── templates.py        #   Template grid generation
│   ├── slits.py            #   MSA slit geometry
│   ├── stuck_shutters.py   #   Stuck shutter auto-detection
│   └── plots.py            #   Stage-specific QA plots
├── nircam/                 # NIRCam imaging
│   ├── cli.py              #   Click CLI
│   ├── orchestrate.py      #   Process phase; align/combine per filter
│   ├── field.py            #   NircamField ([<field>.nircam] of fields.toml)
│   ├── constants.py        #   Filter lists, detector geometry
│   ├── oneoverf.py         #   1/f striping fit
│   ├── refcat/             #   `cfpipe nircam refcat` commands
│   └── steps/              #   detector1, persistence, wisp, image2, edge, bkg, ...
├── miri/                   # MIRI imaging
│   ├── cli.py              #   Click CLI
│   ├── orchestrate.py      #   Process phase; align/combine per filter
│   ├── field.py            #   MiriField ([<field>.miri] of fields.toml)
│   ├── constants.py        #   Filters, PSF widths, detector regions
│   ├── superbg.py          #   Super-background templates (numerics)
│   ├── readout.py          #   Row and column medians
│   ├── masks.py            #   Source-mask scaling
│   └── steps/              #   detector1, image2, edge, superbg, bkg
├── roman/                  # Roman WFI imaging from Level 2 exposures
│   ├── cli.py              #   Click CLI
│   ├── orchestrate.py      #   Process, align and combine phases
│   ├── align.py            #   Per-detector fit to the catalog's stars
│   ├── plan.py             #   Combine blocks of sky cells
│   └── steps/              #   ingest, detect, bkg
├── hst/                    # HST imaging (ACS/WFC, WFC3/IR)
│   ├── cli.py              #   Click CLIs for acswfc and wfc3ir
│   ├── instrument.py       #   Instrument descriptions
│   ├── orchestrate.py      #   Process, align and combine phases
│   └── steps/              #   calibrate, persist, crreject, trails, bkg, align
├── imaging/                # Shared by every imaging instrument
│   ├── orchestrate.py      #   What every orchestrator shares
│   ├── grid.py             #   Tile WCS as plain FITS
│   ├── outlier.py          #   Outlier flags
│   ├── geometry.py         #   Footprint and tile overlap
│   ├── drizzle.py          #   Tile drizzle
│   ├── flags.py            #   Combine flag files
│   ├── manifest.py         #   Mosaic manifests, staleness, naming
│   ├── mosaic_exp.py       #   Exposure-time and count maps
│   ├── bkgsub.py           #   Tiered background subtraction
│   ├── bkg_chain.py        #   Per-exposure background loop
│   ├── refcat/             #   Reference catalogs (query, extract, merge)
│   └── align/              #   Source detection, footprint clip, matcher
└── metadata/               # Product metadata
    ├── reader.py           #   FITS metadata extraction
    ├── summary.py          #   Observation summary tables (ECSV)
    └── shutters.py         #   MSA shutter state tables (ECSV)
```

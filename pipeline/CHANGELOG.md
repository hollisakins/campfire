# CAMPFIRE Pipeline Changelog

All notable changes to `campfire-pipeline` are recorded here. The format is
loosely based on [Keep a Changelog](https://keepachangelog.com/), categorized
by scientific impact:

- **Calibration** — changes that alter pixel/flux values for the same input
  (CRDS context bumps, `jwst` upgrades, calibration defaults, reference data).
  Triggers a **MINOR** version bump.
- **Algorithm** — changes that alter output structure or behavior, not
  necessarily values. Triggers **MINOR** (additive) or **MAJOR** (breaking)
  depending on backwards compatibility.
- **Infrastructure** — no scientific impact (CLI ergonomics, plots, perf,
  internal refactors, tests). Triggers a **PATCH** bump.

Versions are git tags of the form `pipeline-vX.Y.Z` (resolved by
`setuptools-scm`), and each is published to PyPI. Install a specific release:

```
pip install campfire-pipeline==X.Y.Z
```

Release procedure: entries accumulate under `## Unreleased` below; run
`scripts/release-pr.sh --pipeline X.Y.Z` (or the `/release` slash command) to
release them with everything on `dev`. The tag is created and the release
published to PyPI when that PR merges.

## Unreleased

### Calibration

- **IFU: row offsets are removed, and with them the stripes along the
  slices.** Detector rows of the grating exposures sit at slightly different
  levels, different in every exposure: odd and even rows (by amplifier), and
  a drift over tens of rows, both strongest on NRS2. In the cube they were
  stripes along the slices that the per-slice background could not follow,
  up to 5% of the Cliff's flux (DD 9433) beside the target. Stage 2 now
  measures them, under the sources too, by comparing the dithers, and
  subtracts them before the per-slice background (`nirspec/ifu/rowoffset.py`;
  `row_offsets = false` in `[<obs>.stage2]` switches it off). At most about 0.5% of
  the flux of sources injected into three programs' frames is moved. Rerunning
  `cfpipe nirspec stage2`, then `stage3 --overwrite`, corrects an existing
  reduction without rerunning `Spec2Pipeline`.
- **One outlier pass for every instrument; NIRCam and MIRI outlier flags
  change.** NIRCam and MIRI now run the block pass Roman runs
  (`imaging/outlier.py`): each exposure drizzled once onto a north-up grid
  at the detector's scale, a median, and a test against the noise expected
  at the median's value, scaled to the scatter measured on the exposure. The
  per-visit and per-filter passes, `scope`, `cross_program_overlap` and the
  per-visit outlier manifests are gone (a config that still sets `scope` to
  anything but `"block"`, or `cross_program_overlap`, is refused with what
  to set instead). `compare` says what an exposure is compared with:
  `"observation"` by default for NIRCam and MIRI, `"program"` for Roman.
  The first `combine` after this flags every NIRCam and MIRI exposure again
  and rebuilds the mosaics whose flags changed. Measured on RXCJ2211
  against the per-visit pass: 0.06% of pixels flagged where it flagged
  0.25% (F444W; two thirds of those were below the model); the same pixels
  at 8 sigma and above off sources; 76% (F444W) and 85% (F200W) of the 5
  to 8 sigma ones where it found 97% and 88%; none in the cores of bright
  stars; and a region `grow_large_regions` grew in production (25 pixels,
  grown by 498) is flagged in pieces too small to grow. Pixels within
  about three pixels of the outer edge of a stack are not tested.
- **Outlier flags belong to a selection: an epoch has its own.**
  `combine --epoch <name>` (and `outlier --epoch`) flags the epoch's
  exposures against each other only, so a source that varies between
  epochs is not rejected, and writes those flags to
  `<rootname>_flags_<epoch>.fits` beside the exposure's flag file; the
  epoch's mosaics are drizzled with them. The full field's flags are no
  longer overwritten by an epoch run, nor an epoch's by a full one.
- **`--tiles` and `--grid` no longer change outlier flags.** They choose
  which exposures are flagged and which mosaics are built; an exposure is
  compared with every overlapping exposure of the selection whatever the
  run builds, so an exposure at a tile's edge gets the same flags
  whichever tiles are named.
- **Extended wavelength coverage for G140M and G235M is on by default**
  (`[nirspec.stage2].extend_g140m_g235m = true`, was `false`). G140M/F070LP,
  G140M/F100LP and G235M/F170LP spectra are extracted past their nominal red
  limits unless a config sets it to `false`. The CRDS guard is unchanged: the
  extension refuses to run when the flats or the photometric calibration
  resolve to versions other than those it was derived against.
- **NIRCam `VAR_RNOISE` is a line in the read variance, not one factor on
  it.** The background step wrote `factor * read variance`, the factor set
  so block sums of it matched the sky's. It now writes `a * read variance +
  b`, fitted per exposure to the sigma-clipped scatter of sky pixels grouped
  by read variance (`imaging/bkg_chain.py:variance_model`); `CFP_BKG`
  records `var_factor` (`a`) and `var_add` (`b`). Where the sky dominates,
  one factor scaled the read-noise pattern up with the sky: on RXCJ2211
  F444W it stated 1.3 to 2.0 times the measured sigma for pixels above
  twice the typical read variance (5% of pixels), where the line is within
  16%. **Drizzle weights and the mosaics' error arrays change**: such
  pixels gain weight (more than 1.25 times on 8.5% of an F444W exposure's
  pixels, 2.3% of an F200W one's), and the sigma stated for a typical pixel
  falls 12% (F444W) to 22% (F200W), to the pixel-to-pixel scatter the block
  sums overstated. The step's config hash changes, so exposures take the
  bkg step again. `[nircam.bkg.variance] model = "scale"` keeps the factor.
  MIRI and Roman are unchanged.
- **The block outlier pass counts `snr` in measured sigma.** Part of step 6
  of the imaging restructure. The background noise the test compares
  against is each exposure's stated background variance scaled to the
  pixel-to-pixel scatter measured on the exposure
  (`imaging/outlier.py:noise_scale`), so `snr` means the same for every
  instrument. On NIRCam the stated read-noise variance ran 12% (F444W) and
  22% (F200W) above the scatter on RXCJ2211, and the pass flagged half as
  many pixels as it does now. **Roman WFI outlier flags change**: every
  exposure is flagged again at the next combine. NIRCam and MIRI are
  unchanged unless `scope = "block"` is set. The block pass also takes
  `grow_large_regions` (and its `grow_*` settings) and `plot`, as the
  per-visit pass does; `CFP_OUT` records what was grown.
- **The block outlier pass protects stars that moved.** Brought from the
  HST work. A star of the catalog the field is aligned to is not flagged
  inside `protect_radius` (0.4 arcsec) of its position on each exposure's
  date, when its proper motion carries it `protect_min_motion` (0.15 native
  pixel) or more between the first and last exposure of its comparison
  group that contain it. The motion is the only gate, so exposures taken
  within days protect nothing; `protect_stars = false` turns it off. Both
  values were measured on HST, not on NIRCam, MIRI or Roman, and the rule
  protects a star's core, not its diffraction spikes. The catalog and the
  two values enter an exposure's `OUTSET` digest. For every instrument
  on the block pass: **Roman WFI is protected too**, from the field's own
  catalog (`RomanField.align_catalog`), so a Roman star that moved that far
  within its program keeps the core pixels the pass used to flag. NIRCam
  and MIRI only with `scope = "block"`.

### Algorithm

- **A faint source beside a brighter one keeps its own position.** The two
  centering passes of source detection (`refcat/extract.py`) could walk a
  deblended source up its neighbor's profile, so both got the neighbor's
  position: 14% of the rows extracted for a NEP reference catalog. A pass
  is now undone for a source it leaves less than twice as near its own
  detection as any other. Only such sources move; the rows, their fluxes and
  every other position are unchanged. Applies to `refcat build` and to the
  detections align makes on every instrument's exposures. Detections stored
  in the exposures are made again the next time align solves them (Roman:
  the next `process`). A reference catalog changes when it is built again.
  Measured on NEP: 10,120 of the catalog's 69,073 extracted rows shared a
  position, now none; in 40 F444W and 16 F200W visits every exposure stays
  aligned, and with the same catalog no pixel moves by more than 2.2 mas.
- **NIRSpec: two sources with the same light in one MSA shutter give one
  spectrum.** Two catalog sources less than 0.2" apart along the slit in the
  same shutter were both extracted, so the same light was published twice,
  calibrated for two places in the shutter and often with two redshifts (#835).
  Now only one of them is: the APT primary, else the source nearer the
  shutter's center, else the lowest ID. Where APT makes one the primary for the
  prism and the other for a grating, both spectra go to the one nearer the
  center. Sources farther apart along the slit are both extracted as before:
  their extraction windows share less than half their pixels, and some are two
  galaxies with their own lines. So are sources in one fixed slit, and a source
  that has a shutter of its own in another mask. One source listed under two IDs
  (< 0.1") still keeps the lowest ID. In 17 public visits of 5 programs this
  drops 0 to 3 sources per visit. A rerun of stages 2a and 3 with `--overwrite`
  removes the dropped sources' earlier products; without it stage 2a names them
  in a warning. `scripts/list_duplicate_sources.py` lists the ones already
  deployed.

- **An MSA observation can name the sources to reduce.** Two optional keys in
  `observations.toml`: `source_ids`, the only ones to reduce, and
  `exclude_source_ids`, those to leave out. Each is a list of IDs, a range such
  as `{ min = 99000 }`, or a list of ranges (#806). They hold for stages 2a, 2b
  and 3, zfit, linefit, detect-stuck and the summary; `--source-ids` picks among
  the sources they allow, and fails if it names only excluded ones. A target
  that shares its light with an excluded source is extracted, not dropped as its
  duplicate; if an earlier run dropped it, stage 2a needs `--overwrite`. Files
  already made of an excluded source stay on disk, but are left out of the summary
  and not published by `campfire push` or `deploy`. Observations without the keys are reduced as before.

- **Align counts a saturated star once.** The matcher's offset histogram
  counted detections, and a saturated star is detected in many pieces: against
  a sparse star catalog two of them could outvote every real match, and the
  visit was fitted to those two (#734). It now counts reference sources. The two
  NEP F200W visits that failed align on 16 and 15 of 16 detectors. For 40 other
  NEP visits fitted to LS DR9, the median distance from the solution on a dense
  catalog drops from 100 to 71 mas and the largest from 241 to 125 mas, with 653
  detectors aligned where 624 were. On the dense catalog itself no solution
  moves by more than 0.1 mas.

- **Align rejects a solution that the FITS header cannot hold, and the WCS hash
  covers ACS lookup tables.** When the SIP fit of a new solution failed, align
  wrote the solution and left the header with the WCS before it, so the file
  said two things. It now leaves the WCS as it was and stamps the exposure
  NOT_ALIGNED. The WCS hash of an ACS exposure now includes its `WCSDVARR` and
  `D2IMARR` tables: ACS mosaics are rebuilt and ACS exposures sent again once.
  Hashes of other instruments are unchanged (#309).
- **Align rejects a fit that stretches the field, and one exposure no longer
  stops a run.** A visit's fit (`visit_fitgeom = "general"`) whose matches do
  not constrain scale and skew, such as the same two stars in every dither,
  could come out stretched or squashed onto a line and still be stamped
  SOLVED. A fit that changes the scale by more than 0.2% in any direction is
  now no solution: the visit's exposures are fitted one by one, and those that
  fail are NOT_ALIGNED (#734). An exposure the visit tie cannot be applied to
  gets its pre-align WCS back, is stamped NOT_ALIGNED and is listed at the end,
  where it used to abort the align run (#735). Exposures already aligned are
  not checked again; `--overwrite` refits them.

- **IFU: the WCS offset from the imaging can be set by hand.**
  `offset = [east, north]` (arcsec) in `[<obs>.stage2.source_mask]` replaces
  the registration, for an observation whose quick image correlates too
  poorly with the imaging to be trusted (the Cliff, DD 9433: 0.28, rejected,
  where its Halpha peak is 0.17" south of its imaging position). It is the
  offset of the frames as calibrated, so re-running gives the same
  correction, and a mask made with another correction is rebuilt.

- **MIRI `superbg` can match its templates to the ramp length.** With
  `length_match` (pixels, off unless set), a template made from a pool of
  mixed ramp lengths gets the smoothed difference between the donors of the
  exposure's own length and the whole pool (`superbg.length_term`). On CEERS
  F2100W (program 1345, ramps of 20 and 36 groups) this removes the
  concentric arcs and the step in the Lyot field that was masked as a source
  in every 36-group exposure; leftover pattern in detector-frame stacks falls
  by about 40%, and the recovered flux of injected sources is unchanged or
  higher.
- **MIRI `superbg` rebuilds only the visits whose pools changed.** `bkg` now
  keeps what it subtracted (`BKGCORR`), the pixels it flagged (`BKGDQ`) and
  its variance factor (`BKGVARF`), so `superbg` reads every exposure back to
  the frame it first saw, without its uncal file. `superbg` keeps each
  exposure's final source mask (`SBKGMASK`) and records each visit's pool in
  `reference/miri/<field>/superbg/pools_<filter>.json`. A later `process`
  rebuilds only the visits whose pool holds a new, skipped, remade or
  newly masked exposure (a `.reg` or the mask file), or whose pool by time
  changed, and with them every visit whose template took pixels from all
  the others (`fill_pool`); the other exposures are donors with the masks
  they kept, and
  `bkg` and `preview` run again on the rebuilt ones. A changed `.reg` no
  longer reprocesses the filter from its uncal files, unless it was made
  before this release. A filter `superbg` already ran on under an earlier
  release has no record of its pools and is left as it is until it is
  reprocessed whole (`process --overwrite`); that first run is a full one.
  `reset --from superbg` now puts the frames back before `bkg` too.
- **`cfpipe miri srcmask`** writes the source masks of a filter's mosaic
  tiles to `<masks>/srcmask/<filter>/` for `superbg`'s `mask_file`, which
  now takes a list or a glob of files. It is run by hand, once the mosaics'
  masks are checked.

- **The exposure map's web image is now the map itself, not a figure of it.**
  `expmap` wrote two plots of each filter's map: a light PDF and a dark PNG
  for the web. The PNG, at the same path, is now data that the portal draws:
  the map at no more than 1024 pixels on a side, the exposure time of each
  pixel in whole seconds stored in its colour, with its place on the sky in a
  text chunk of the file. `<field>_layout.json` gains the outline of the
  covered area (`footprint`) and the colour range the filters share
  (`texp_range_s`). The PDF, the layout plot and the FITS map are unchanged,
  and the `uncal` quick-look no longer writes a PNG. NIRCam, MIRI, ACS/WFC
  and WFC3/IR alike. A field shows the new image on the portal once `expmap`
  has been rerun and it is redeployed.

- **A field can name regions of the sky.** `[[<field>.regions]]` tables in
  `fields.toml` give a `name` with a circle (`center`, `radius_arcmin`) or a
  `polygon` of `[ra, dec]` corners. The pipeline checks them when the field
  loads and does nothing else with them; the portal draws them on the
  field's coverage panel.

- **The observation summary's `jwst_version` is now `cal_version`.** The
  column and the metadata key of `<obs>_summary.ecsv` hold the version of the
  calibration software (`CAL_VER`), under a name that does not say which
  telescope's. Summaries already on disk are still read by `campfire deploy`;
  anything else that reads the column by name needs the new one.

- **NIRSpec IFU reduction.** An observation with `mode = "ifu"` in
  `observations.toml` is reduced by `cfpipe nirspec run --all` / `stage1` /
  `stage2` / `stage3`, through to one spectrum file per target, and `zfit`,
  `linefit` and `summary` run on it as on an MSA observation. MSA and
  fixed-slit outputs are unchanged.
  - *Stage 1* is the MSA's, with the slices masked for the flicker-noise fit
    (`[nirspec.ifu.stage1]` holds the differences).
  - *Stage 2* calibrates each exposure (skipping the prism on NRS2, which
    gets no light); masks failed-open shutters and slice edges; builds a
    source mask from the field's NIRCam mosaics and the observation's targets;
    measures the offset of the IFU WCS from the imaging and corrects every
    calibrated frame's WCS by it (`CFWCSDX`/`CFWCSDY`; 0.24" on GS-3073); and
    subtracts a per-slice background with sources masked: a fixed pattern per
    disperser and detector, then each exposure's own offset.
  - *Stage 3* rejects outliers by comparing each exposure with a cube built
    from all dithers, builds one cube per grating/filter (the gratings on
    `cube_build`'s linear wavelength grid, the prism on its non-linear one,
    about the MSA spectra's sampling: 367 channels for 941), subtracts a sky
    spectrum and a smooth 2D background, and checks ERR against the scatter
    of blank sky. It then sums the cube over each target's aperture, a
    circle or ellipse set per target in `[[<obs>.targets]]` (default
    r = 0.25"), at the target's position, correcting channels with missing
    spaxels from the white-light profile.
  - *The product* is `<obs>_<grating>_<filter>_<id>_spec.fits`: the MSA
    file's name, primary header and `SPEC1D`, followed by the cube (`SCI`,
    `ERR`, `DQ`, `WMAP`, `BKG`, `SRCMASK`), the aperture weights, the
    per-channel error ratio, `EXPOSURES` and, for the prism, `WCS-TABLE`
    (the wavelengths its SCI header refers to). `EXP_TYPE = 'NRS_IFU'` tells
    it apart. Each target carries its own copy of the cube.
  - *QA plots* (`plot = true` in `[nirspec.ifu.stage2]` and `.stage3`): the
    source mask, the per-slice pattern, one per cube and one per spectrum.
  - *Readers of `_spec.fits`* find `EXPOSURES` by name, not index 7
    (`slits.py`, `metadata/shutters.py`); `metadata/reader.py` takes
    `SRCRA`/`SRCDEC` from the primary header when there is no 2D `SCI`
    header to read; `summary` writes no pointings for an IFU observation.

- **IFU spectra carry a pseudo-slit, and the summary records their
  apertures.** For `campfire deploy` and the portal.
  - Stage 3 records the slice direction of each cube (`CFSLCPA`, degrees E
    of N; stamped on existing cubes without rebuilding them), and the
    spectrum file gains `P2D_SCI` / `P2D_ERR` (after `APERTURE`): a 2D
    spectrum in µJy along a slit through the target, along the slices, as
    wide as the aperture across them, in bins one spaxel long
    (`CFP2DPA`, `CFP2DHW`, `CFP2DBIN`), and `P2D_PROF`, the position of
    each bin and the aperture's spaxel area in it.
  - The shutters table of an IFU observation has two rows per target:
    the extraction aperture (`aperture_name = 'IFU'`, `shutter_state =
    'source'`) and the field of the cube (`'IFU_FOV'`, `'field'`, the
    smallest rectangle along the slices that bounds the footprint). A new
    `shape` column says `ellipse` or `rect`.
  - The summary gains `mode`: `msa`, `fixed_slit` or `ifu`.

- **IFU spectra carry a point-source aperture correction, applied on request.**
  `SPEC1D` gains `apcorr`: the factor from the flux in the target's aperture
  to that within 1.0", per channel, to multiply fluxes and errors by when
  the target is a point source. One set of curves for every grating and the
  prism, measured on standard-star cubes made by this pipeline (PID 6645,
  all nine grating/filter settings), good to about 1% at r = 0.15" (up to 3%
  for a single setting) and 0.4% at 0.25"; circular apertures of 0.10" to
  0.50" only, NaN otherwise (`nirspec/ifu/apcorr.py`). A target with
  `point_source = true` in `[[<obs>.targets]]` has it applied to its fluxes
  and errors (`CFAPCORR = True`), which the redshift and line fits then use;
  other targets' fluxes are unchanged (`CFAPCORR = False`). The portal's
  cube viewer corrects a drawn circle with the same curves. `cfpipe nirspec stage3` adds the column to spectra
  from existing cubes without rebuilding them.

- **IFU stage 2 no longer loses exposures silently.** It started its workers
  without downloading the CRDS references first, so on a new grating they
  downloaded the same flat at once, some failed, and the cube was built from
  the rest. The references are now downloaded once beforehand
  (`common/crds_prefetch.py`, which takes the list from `Spec2Pipeline`
  itself), and `stage2` stops with an error naming any exposure that fails,
  after calibrating the others; running it again retries only those. Stage 3
  logs the rate files that have no calibrated frame.

- **One route into the mosaic drizzle: NIRCam and MIRI mosaics change at
  rounding level.** The drizzle read JWST files as datamodels and mapped them
  through a `gwcs` of the tile, and Roman files through the exposure adapter
  onto the tile's plain FITS grid. Every instrument now takes the adapter
  route (`imaging/jwstdetector.py` for JWST files, as the outlier pass already
  did); the datamodel preparation is removed. The mosaic file is written as
  before, with the inputs' headers blended. On RXCJ2211 F444W (24 exposures,
  an 8554 x 12684 tile at 30 mas) the two routes cover the same pixels, the
  exposure maps are identical, and SCI differs by at most 1.2e-4 of a
  pixel's error (9e-5 MJy/sr), ERR and WHT by at most 7e-5 of their value.
  One stated difference: a pixel with a non-finite value that is not flagged
  now has no weight. The golden mosaic reference is regenerated.

- **`--shard K/N` cuts a run into jobs; Roman's `plan`, `--block`,
  `--part`, `--process-jobs` and `--all-blocks` are removed.** Job K of N
  does every N-th unit of the work (`imaging/shard.py`), so N jobs with the
  same N can run at once. `cfpipe romanwfi process --shard` replaces
  `--part`. `combine --shard` is new for every instrument: its units are a
  Roman region field's blocks of sky cells (it replaces `--block`; a block
  whose cells are all current is skipped), and otherwise the field's tiles.
  The shards of a field of tiles (NIRCam, MIRI) share its flag files and
  write none: such a shard drizzles only, and stops when an exposure has no
  current flag file or, on its tiles, no current outlier flags (run
  `outlier` once for the field first). A Roman field of tiles has none.
  What `plan` listed is under `cfpipe romanwfi status --by tile`: the
  blocks, in the order the shards count them, with the cells that are
  current. To redo one block, `combine --tiles <block>`. No output changes.

- **`--tiles` is an option of the combine only.** `process` and the
  per-step commands of the process phase (`detector1`, `bkg`, ...) no
  longer take `--tiles`, for NIRCam, MIRI and Roman, and `run --process
  --tiles` processes the whole field and builds the named tiles: the
  ensemble steps of the process phase (persistence, the super-background)
  work on the whole selection, so a run narrowed to a tile gave them a
  partial one. To process part of a field, narrow `files` or `--filters`
  (Roman: `--part`).

- **`fields.toml` is version 2 (breaking).** The file opens with
  `config_version = 2`. A field's tiles are in named grids under
  `[<field>.tiling.<grid>]`, each one tangent plane (`tangent_point`,
  `rotation`, `tiles.<tile>`), or a grid on the Roman sky map
  (`skymap = "roman"`, `region`); with more than one grid, `default` names
  the main one. NIRCam's filters, files, skip, epochs, rgb, wcs_shift and step
  overrides move to `[<field>.nircam]`, like MIRI's and Roman's.
  `fiducial_tiles` and per-tile `fiducial`, `tangent_point` and `rotation` are
  gone: the default grid's tiles are the composite set, and a tile on another
  plane is another grid. A version 1 file is refused with notes on converting
  it by hand; unknown keys in a field table are errors. Mosaics and config
  hashes are unchanged.
- **A grid can be made by rule.** `[<field>.tiling.<grid>]` with `scheme = 1`,
  a `tangent_point`, `pixel_scale`, `naxis` and `overlap` places tiles
  `<grid>x<ix>y<iy>` a fixed step apart, `x50y50` centered on the tangent
  point (`imaging/gridrule.py`). A tile exists when it is named:
  `--tiles cosx50y50`, or a block `cosx49-51y49-51`. Half a tile and the step
  must be multiples of 4 pixels, so the tiles at 2 and 4 times the pixel scale
  are exact binnings; a pixel scale at which the tiles would not sit on whole
  pixels is refused. A grid of one tile can give the tile's numbers directly
  (`[<field>.tiling.<grid>.30mas]`); the tile takes the grid's name. For a
  grid by list, `resample` now warns when its tiles are not whole pixels
  apart at the scale being drizzled (COSMOS `A6`–`B10` and EGS at 60 mas);
  those mosaics are unchanged. New tiles only.
- **A field keeps a record of its resolved tiling.** `resample` writes each
  grid's definition and the numbers of every tile it builds to
  `$CAMPFIRE_ROOT/reference/fields/<field>/tiling.toml`
  (`imaging/tilingrecord.py`) and holds later runs against it. If a grid by
  rule or on the Roman sky map, or one of their tiles, no longer resolves to
  what was recorded, the run stops before anything is built: the tile's name
  would otherwise come to mean other pixels. An edit to a grid by list in
  `fields.toml` is followed and reported. No mosaic changes.
- **`combine` builds the default grid; `--grid` builds another.** With no
  tile named, `combine`, `run`, `resample`, `check` and `rgb` act on the tiles
  of the field's default grid, where they used to take every tile the field
  declares. `--grid <grid>` (on `combine`, `run` and `resample`) stands for
  another grid's tiles and scopes the run as `--tiles` with those names does.
  A grid by rule has the tiles built on it before, so its first tiles are
  named with `--tiles`. **Command change** for a field with more than one
  grid (COSMOS `primer`): its other grids are built with `--grid` or
  `--tiles`. No mosaic changes.
- **A grid by rule takes its tiles from the data.** With no tile named,
  `combine` on a grid by rule builds the tiles its selected exposures on disk
  touch, after the ones built before; step 4 needed them named. Which tiles
  an exposure touches comes from the new inventory (`imaging/inventory.py`):
  one row per exposure of a field's instrument, from the download manifests'
  `s_region` (NIRCam, MIRI) or the Level 2 index (Roman), saying whether the
  field selects it and whether it is on disk. `tiling.toml` now lists a tile
  once it has exposures, not when it is named. New tiles only.
- **`cfpipe <instrument> status --by tile`** shows a field tile by tile:
  for each tile of the default grid (`--grid` for another) and each filter,
  how many selected exposures touch it and how far they have come (`not on
  disk`, `raw only`, `to build`, `built`), then the command to run next.
  `--check` also tests each built mosaic against the current exposures and
  config, marks it `stale` and says why (slow); `--epoch` shows an epoch's
  exposures and mosaics. `status` without `--by tile` is unchanged.
- **`cfpipe nircam check` is removed.** `cfpipe nircam status --by tile
  --check` reports the stale mosaics, their reasons, and the exposures
  processed under a different config.
- **`cfpipe <instrument> discover --field <field> --radius <arcmin>`**, for
  NIRCam, MIRI and Roman: a cone search of the archive (`--center RA DEC`;
  default the tangent point of the field's default grid). It lists the
  programs with imaging there (filters, exposures, first date), says which
  the field's `files` take, marks a program not in the last search `NEW`,
  and prints the `files` line that would take the rest. It works before any
  file is downloaded and changes nothing. The last search is kept in
  `reference/fields/<field>/discover.json`, and `discover --field <field>`
  alone repeats it.
- **`cfpipe <instrument> download --field <field>`**, for NIRCam, MIRI and
  Roman: downloads the raw files the field's `files` select (less `skip`,
  in its filters) that are not on disk, program by program, and updates the
  download manifests. `cfpipe download` is by `--program` only now:
  **`cfpipe download --field`, `--discover` and `--download-discovered`
  (Roman) are removed**; use `cfpipe romanwfi download --field` and
  `cfpipe romanwfi discover`. A Roman field whose `files` name no program
  downloads the programs it has on disk and those its last `discover`
  found.

### Infrastructure
- **The NIRSpec summary records what each spectrum covers and how it was
  made.** New columns, read from the `_spec.fits` files: `wave_min` and
  `wave_max` of the valid pixels, the detector gap (`gap_min`, `gap_max`),
  `extraction`, and `exposures`, one entry per exposure with its exposure
  time, the nods subtracted as background, whether a person chose them, and
  its stuck-closed shutters. `cfpipe nirspec summary` adds them to an
  existing reduction; no spectrum changes (#50).
- **The version lookup waits for a slow git.** Git's first access on a fresh
  node can outlast 30 s on NFS, and the run's products were then stamped
  `+unresolved`. It is now tried again, for up to 5 minutes in all (#576).
- **MSA shutter outlines no longer require an N-shutter nod pattern.**
  `slits.get_exposure_table` refused exposures whose `nod_type` was not
  `N-SHUTTER-SLITLET`, so observations that nod across separate MSA
  configurations (`nod_type` NONE, e.g. GO 8317) got no shutters ECSV and no
  cutout outlines. The geometry only reads each row's `shutter_state`, so the
  check now asks that every row mark the source shutter instead. No change for
  existing observations.

- **HST imaging starts: `cfpipe acswfc` and `cfpipe wfc3ir` calibrate from
  RAW.** Each HST detector is an imaging instrument with a config tree, a
  table in a field (`[<field>.acswfc]`, `[<field>.wfc3ir]`: `filters`, and
  `files` as rootname globs) and directories of its own. `process` so far is
  one step, `calibrate`: `calacs.e` or `calwf3.e` under a pinned HST CRDS
  context (`[<instrument>.calibrate].crds_context`, hashed), the distortion
  model from `stwcs.updatewcs` with the archive's astrometry database off,
  and one canonical file per detector, so an ACS/WFC exposure becomes
  `<rootname>_wfc1.fits` and `<rootname>_wfc2.fits` and WFC3/IR
  `<rootname>_ir.fits`. The file has the layout of Roman's canonical file
  (`SCI` in MJy/sr, `ERR`, `VAR_RNOISE` / `VAR_POISSON`, a JWST-convention
  `DQ`), with HST's own WCS and its 16-bit `DQ` kept as `DQ_HST`, and maps
  pixels to the sky exactly as the two-detector file does. The raw tree is kept by the program code of
  the rootname (`raw/acswfc/czg/<filter>/`), and HST's reference files have
  a cache of their own (`cache/crds_hst`). The software is the `hst` extra
  and conda-forge's `hstcal` (`python install.py --hst`). Shared code opens
  a canonical HST file through the exposure adapter (`hst/exposure.py`), so
  the shared drizzle reads it. `crreject` flags cosmic rays by comparing the
  exposures of a visit (AstroDrizzle's rejection sequence, run on copies in
  electrons; an ACS/WFC exposure alone in its visit is cleaned with
  L.A.Cosmic; where at most `thin_depth` = 2 exposures of a visit cover a
  pixel, the dither's edges and the chip gap, L.A.Cosmic's flags are added
  to the comparison's). `bkg` runs the shared background chain per detector file,
  with a level per ACS/WFC amplifier, and fits `VAR_RNOISE` to the measured
  sky scatter. `trails` finds satellite trails (the STScI finder; on
  WFC3/IR also bands of pixels that lost ramp time) and writes them as
  region files beside the field's masks. `preview` writes the review PNGs
  with flagged pixels blanked. On WFC3/IR, `persist` flags persistence
  before `bkg`: the pixels the field's earlier exposures saturated (STScI's
  persistence predictions are not used: the archive no longer serves them). `cfpipe <instrument>
  align` fits each visit to the field's reference catalog (the one NIRCam
  uses): the visit's exposures to each other first, then to the catalog with
  a shift, rotation and, where the matches can hold it, scale and skew; it
  corrects `CRVAL` and the `CD` matrix and keeps the archive's values.
  `combine` and `run` are every instrument's (apply_mask, outlier,
  resample), with NIRCam's settings where `[acswfc.*]` / `[wfc3ir.*]` name
  none: an HST mosaic is on the field's tiles, ACS/WFC at 30 mas (pixel for
  pixel NIRCam's) and WFC3/IR at 60 mas. The outlier pass compares an exposure with those of its
  program. `cfpipe <instrument> expmap` builds the exposure maps and
  field layout, as for MIRI; a mosaic's manifest names each HST input's
  chip, visit and proposal. `discover` lists the HST exposures on a field by proposal and proposes
  the globs of the visits it found (an HST program can be a survey of many
  targets), and
  `download --field` fetches the raw files the field's `files` select.

- **The exposure adapter is called `Detector`.** `Chip`, `ChipArrays`,
  `JwstChip`, `RomanChip`, `open_chips`, `chip_weight` and
  `flag_chips_block` become `Detector`, `DetectorArrays`, `JwstDetector`,
  `RomanDetector`, `open_detectors`, `detector_weight` and
  `flag_detectors_block`; `imaging/jwstchip.py` becomes
  `imaging/jwstdetector.py`. Names only; no output changes.
- **The block outlier pass runs on NIRCam and MIRI, on request.** Part of
  step 6 of the imaging restructure; the default is unchanged, so no output
  changes. With `[<instrument>.outlier] scope = "block"` the pass Roman uses
  stacks on one north-up grid of the field at the detector's pixel scale
  (`Field.outlier_grid`; 31 and 63 mas for NIRCam, 110 mas for MIRI), each
  exposure drizzled once. `compare = "all" | "program" | "observation" |
  "visit"` says what an exposure is compared with; without it
  `cross_program_overlap` decides as before. Roman's pass and flags are
  unchanged.
- **A detector adapter for NIRCam and MIRI files, for the outlier pass.**
  First part of step 6 of the imaging restructure; nothing uses it yet, so no
  output changes. `imaging/jwstdetector.py::JwstDetector` hands a JWST datamodel file
  to the shared outlier code as the drizzle's JWST route reads it: the same
  pixels, sky mapping and weights (tested against
  `_prepare_drizzle_input`), with the combine's flags and the flag file's
  astrometric correction. `open_detectors(..., jwst=True)` returns it; without
  the argument a JWST file still takes the datamodel route.
- **The phase and per-step commands are built once, for every imaging
  instrument.** Closes the second step of the imaging restructure; no
  output changes. `imaging/cli.py::add_commands` makes `process`, `align`,
  `combine`, `run` and one command per step; the three `cli.py` modules
  keep their help text and their own commands (`status`, `reset`, `rgb`,
  `auxiliary`, `plan`, `refcat`; Roman also keeps `process` and `combine`,
  for `--part` and `--block`). **Command change:** every
  `cfpipe nircam <step>` command now takes `--tiles` and `--epoch`, as
  MIRI's and Roman's already did. `--tiles` scopes the step to the
  exposures overlapping the tiles; `--epoch` only acts on `resample`.
- **`get_step_config` replaces `get_nircam_step_config`.** Last part of the
  second step of the imaging restructure; no output changes. The getter was
  already instrument-neutral; it is renamed (the old name stays as an
  alias). The rule that MIRI and Roman take their `align` defaults from
  `[nircam.align]` was written into the getter; each instrument's
  description now declares it (`config_from`).
- **MIRI and Roman import nothing from NIRCam.** Part of the second step of
  the imaging restructure; no output or command changes. The command-line
  options every imaging command takes (`--field`, `--filters`, `--tiles`,
  `--epoch`, the config-check overrides) move from `nircam/cli.py` to
  `imaging/cli.py`. A test now holds that neither `miri/` nor `roman/`
  imports `nircam/`.
- **The JWST align phase is in `imaging/align/run.py`.** Part of the second
  step of the imaging restructure; no output changes. `run_align`, the
  per-visit fit and the tie between visits move out of
  `nircam/orchestrate.py` (which keeps the names). MIRI no longer imports
  NIRCam's orchestrator; MIRI and Roman now import NIRCam only for the
  command-line helpers.
- **One combine phase for every imaging instrument.** Second part of the
  second step of the imaging restructure. `run_combine`, the run of a single
  step, and the `apply_mask`, `outlier` and `resample` runners (with the
  manifest's alignment record) move from `nircam/orchestrate.py` to
  `imaging/orchestrate.py` and read the chain from the field's instrument
  description. MIRI and Roman ran NIRCam's combine chain with `spike_mask`
  and `bad_pixel` switched off; they now run their own (`outlier`,
  `resample`; Roman also `apply_mask`). Roman no longer imports NIRCam's
  orchestrator. No output changes, with one edge: a MIRI combine no longer
  re-runs `apply_mask`, which only did anything for an exposure that never
  went through `superbg` and was combined with `--allow-unhashed` (a mask
  changed after `superbg` is refused, as before).
- **Each imaging instrument is one description.** First part of the second
  step of the imaging restructure; no output changes and no config hash
  changes. `nircam/instrument.py`, `miri/instrument.py` and
  `roman/instrument.py` each list the instrument's steps in order, and for
  each step its header card, whether it is hashed, whether a config can
  switch it off, the other sections its hash covers and whether it reads
  CRDS. The step lists of the three orchestrators and the hashed-step tables
  in `config.py` are now read off those descriptions, not written out a
  second time.
- **The rest of the shared align and catalog code is in `imaging/`.** Fifth
  step of the imaging restructure; no output changes. `nircam/align/apply.py`
  and `borrow.py`, `nircam/refcat/reference.py`, `nircam/prefetch.py` and
  `nircam/expmap.py` move to `imaging/` (the old paths are aliases). MIRI and
  Roman now import NIRCam for two things only, the functions that run a step
  chain and the command-line helpers, and a test holds that list.
- **The orchestrators' shared helpers are in `imaging/orchestrate.py`.**
  Fourth step of the imaging restructure; no output changes. The config
  check (which exposures and flag files were made under the current
  settings, which are reprocessed or held, whether a combine may use them),
  the pending-work filters, the status scan and the worker dispatch move
  out of `nircam/orchestrate.py` under public names. MIRI and Roman call
  them there, not as private functions of NIRCam's orchestrator. The step
  chains and `run_process` / `run_combine` / `run_step` / `run_align` stay
  with each instrument; MIRI and Roman still call NIRCam's `run_combine`
  and `run_step`.
- **The RGB modules' documentation no longer refers to the retired PNG map
  tiles** (`nircam/rgb.py`, `nircam/trilogy.py`), and `fields.example.toml`
  lists `shutter_catalog`, a key of `[<field>.nircam]` that only
  `campfire deploy` reads. No change to any reduction.
- **`cfpipe download --msa-only` fetches just the NIRSpec MSA metadata
  files, leaving the uncal files on MAST.** Useful when a reduction already
  has its rate products and the raw tree is missing a metafile: the MAST
  query is unchanged (it finds both in one request), only the download list
  shrinks. `--obs-id` still scopes the search. Other instruments reject the
  flag.
### Calibration
- **MIRI `detector1` runs with the CRDS parameters at every filter**
  (`[miri.detector1] shower_filters = []`, was F560W, F770W, F1000W). The
  stronger cosmic-ray shower settings flagged jumps on 99% of pixels (35%
  with CRDS), made mosaics no deeper on SMILES and up to 23% shallower in some
  Abell 2744 visits at F1000W, and took 22% of one COSMOS-3D source's F1000W
  flux. With CRDS parameters the frames match the archive's.

### Algorithm
- **The mosaic background's trough correction no longer spikes at
  low-weight pixels** (`imaging/bkgsub.py`, NIRCam, MIRI and Roman with
  `bg_guard`). The correction is found on the noise-equalized residual and was
  converted back to flux with each pixel's own noise, `s/√WHT`; at drizzle
  slivers (WHT 1e-14 to 1e-7) that is orders of magnitude above the
  neighbours', and a trough became single-pixel spikes in the background map,
  up to 1e5 MJy/sr (about 1,000 pixels per COSMOS F2100W tile, 12,000 in
  A2744 F444W). It now converts with `1/⟨1/σ⟩` over the same kernel and
  weights the trough was measured with. On a COSMOS F2100W tile every spike is
  gone and the other pixels move by at most 0.2σ. Tiles change on recombine.
- **MIRI exposure masks reach the super-background and background fits**
  (`miri/orchestrate.py`, `miri/steps/superbg.py`, `miri/steps/bkg.py`).
  `apply_mask` (an exposure's `.reg` in `reference/miri/<field>/masks/<filter>/`
  rasterized into `CFMASK`) moves from the combine to the process phase, after
  `edge`, and `superbg` and `bkg` fit with the mask as DO_NOT_USE, in memory,
  as the combine does: a masked artifact enters no donor's template, where it
  printed a negative copy into the other exposures of its pool. A `.reg` added
  or edited after `superbg` ran makes the next `process` reprocess the
  filter from its uncal files; `superbg` and the combine refuse the filter
  until then. `process` refuses it instead, before changing anything, when
  some of the filter's exposures have no uncal file on disk to remake them
  from.
- **MIRI alignment detects sources on pixels flagged SATURATED**
  (`imaging/align/detect.py`); it masks only DO_NOT_USE, as for Roman. A
  ramp that saturates partway keeps a rate fitted from the groups before.
  The four F2100W exposures of Abell 2744 program 6761 (150 groups in one
  integration, sky saturated by about group 45) were 99% SATURATED, gave no
  detections and were left out of the mosaic as NOT_ALIGNED; they now give
  15-17 sources each. Other MIRI exposures, about 1% SATURATED, keep the
  same detections in the cases checked.
- **MIRI super-background: pools, masks and templates** (`miri/superbg.py`,
  `miri/steps/superbg.py`, `miri/visitmask.py`). Depth below is the scatter of
  0.3" apertures on blank sky, ours over the reference's.
  - `pool = "auto"` (default; `"time"` keeps the nearest-in-time pools)
    searches per visit for a pool of whole visits, runs the best candidates
    and the time pool through the template, the flags and the `bkg` step, and
    scores each by aperture scatter in the visit's mosaic. A candidate
    replaces the time pool only if it is more than `auto_margin = 0.02` better
    at `auto_confidence = 0.975` over bootstrap draws, and never if it leaves
    uncovered any part of the visit the time pool covers (aperture scatter
    cannot see a hole). Abell 2744: 0.4-0.7% deeper at F770W, F1000W, F1280W
    and F1800W, a few visits ~10% deeper, no filter shallower.
  - Masks: each pass also detects sources in the mosaic of each visit
    (`visit_masks = true`, dilation `[miri.superbg.visit_mask]`); on Abell
    2744 F770W faint injected sources were caught 67-100% of the time against
    ~20% and kept 93-98% of their flux against 78-88%, mosaic 6% deeper. The
    template's masks take half the `bkg` step's dilation
    (`[miri.superbg.mask]`): 0.5-5% deeper on SMILES and Abell 2744, source
    fluxes within 0.05% to F1800W (0.5% at F2100W/F2550W). A field can add a
    sky mask (`mask_file` in `[<field>.miri.superbg]`).
  - Template holes (pixels masked in every donor) are flagged `DO_NOT_USE`
    and filled by the mosaic (`hole_fill = 0`); `hole_fill > 0` interpolates
    them, which spread warm pixels into negative blobs (Abell 2744 F560W: 5%
    noisier). Inside a visit's holes, warm pixels (above 4x every neighbor on
    the stack) are flagged: in program 7078 F560W ~200 of them outnumbered the
    real sources and left six of eight exposures unaligned.
  - `donor_match = 16`: before the donors are combined, each pool member's
    smooth deviation from the pool median (16 px block-median mesh) is
    removed, so a pixel with only some of the pool as donors gets the
    template the whole pool would give. Noise at masked fake-source sites
    4-5% lower, same recovered flux, mosaics 0.2-1.1% deeper; it removed
    disks of light around sources in small-dither visits.
  - `fill_pool = 16`: where every other exposure of a visit masks a pixel
    (a small-dither visit around a bright source), its template there is the
    median of all other visits' exposures, offset to the rest of its template.
    The few frames of the pool's other visit had left haloes (Abell 2744
    F1000W visit 4530001001: light 2.5-3" from its brightest star 0.023
    MJy/sr, now 0.009). Depth unchanged or up to 0.5% deeper over nine
    filters; fluxes and under-mask recovery unchanged.
  - F2100W/F2550W add their visit's fine structure only where the exposure
    has at least `min_pool` donors: from a few siblings it made Abell 2744's
    mosaics 1.5x (F2550W) and 1.12x (F2100W) noisier.
  - The superbg config hash now covers the whole `[miri.bkg]` section (it
    covered `[miri.bkg.mask]`), since the pool search scores through the
    `bkg` step: changing any `bkg` setting remakes the templates.
  - `[miri.superbg.by_filter.<filter>]` replaces any key for one filter, and
    `max_days = 0` means no limit. Per-pixel medians over a stack take one
    sort (0.3 s instead of ~20 s for 48 full frames).
- **MIRI `bkg`: windowed rows and columns, and inverse-variance weights.**
  After the full-length row and column medians, the levels left along each
  row and column in 256 px windows are removed (`[miri.bkg.striping]
  row_window`, `column_window`; `readout.windowed_term`), each scaled by
  n / (n + `window_shrink` = 64) for its n unmasked pixels so it fades to 0
  under a mask; this removes detector-aligned spikes and striping that drifts
  along the row. A source the mask misses loses a share of its flux to it:
  on Abell 2744 F1000W, injected sources at unmasked sites kept 0.98x their
  flux (S/N 0.98x; 0.93x with 128 px windows), masked sources and bright
  fluxes are unchanged. The variance rescaled to the measured sky scatter is
  written into `VAR_RNOISE`, as NIRCam's step does, so the drizzle's `ivm`
  weights are inverse variances: with read noise alone the sky ran 12-35x
  sqrt(`VAR_RNOISE`) by visit, visits were mis-weighted and the mosaic
  background lifted one visit's sky by 0.2 sigma; mosaics 1-6% deeper at
  F770W and F1000W.
- **MIRI `edge` flags no rows by default** (`rows = 0`, was 16): after
  `superbg` only the top 4-12 rows at F1500W-F2550W keep structure, and 16
  rows made every mosaic 0.5-1.4% shallower and left seams between SMILES
  pointings. `lyot_rows` / `lyot_columns` flag the Lyot field's margin alone,
  for a field whose top Lyot rows a donor visit spoils (Abell 2744 F1500W:
  16 rows removed a glow at 0.0-0.4% of depth).
- **MIRI mosaic background masks take NIRCam's dilation at its angular
  scale** (`[miri.resample] tier_dilate_size = [17, 13, 11, 9]`, half the
  pixel count at 60 mas), removing more diffuse light around bright galaxies
  and stars.
- **Checks.** SMILES against DR1, scatter of 0.33" apertures, before
  `donor_match`, `fill_pool` and the windowed terms: 0.99-1.015 of DR1's from
  F560W to F1800W, 0.90-0.93 at F2100W and F2550W. Abell 2744 against the
  UNCOVER v0.1 mosaics (`lyot_rows = 16` for that field), before the windowed
  terms: 1.08-1.14 from F560W to F1800W, 1.47-1.53 at F2100W and F2550W; the
  256 px windows were measured at F1000W only.
- **A sky cell with too little usable sky is left without files instead of
  stopping its block.** After the drizzle, a cell is counted in boxes of the
  background's ring-median fit (`ring_clip_box_size`, 100 pixels): a box
  counts when at least 10% of it is usable (finite, nonzero, WHT > 0), the
  share that fit asks of a box. A cell with fewer than `min_sky_boxes`
  (`[romanwfi.resample]`, default 25, 1% of a cell; 0 keeps every cell)
  gets no files, and its manifest records `empty` with the counts. It is
  current for `plan`, which names the empty cells, and is revisited only when
  its inputs change. NEP x64y66 (8 and 21 usable pixels in F129 and F087)
  had none; a cell half empty has about 1,250. Separately, a cell that
  cannot be finished no longer leaves the rest of its block unfinished: the
  others are finished, then the block fails naming it.
- **Roman mosaics on a field's own tiles default to 60 mas** (was 55), so
  each pixel is 2 x 2 NIRCam 30 mas pixels; set
  `[<field>.romanwfi.resample].pixel_scale` to change it. Sky cells stay at
  55 mas. Download by field now keeps only files touching the field's tiles
  when it has no region (it took whole programs). Roman mosaics carry
  `MJD-BEG` / `MJD-AVG` / `MJD-END` in their SCI header (and so in the split
  `_sci.fits`), as NIRCam's do; an exposure whose Level 2 file has no
  `mid_time` takes its mid-time halfway between start and end.
- **Roman sky cells are drizzled in blocks** (`imaging/blocks.py`): up to
  `[romanwfi.resample].block_cells` x `block_cells` cells (default 4) as one
  array, cut into the cells. A detector falls on four to nine cells and was
  read and mapped once for each; now once per block. On 32 NEP F158 cells,
  4 x 4 blocks took 168 s against 435 s cell by cell (40 detector reads
  against 143; peak memory 16 GiB against 5). Cells and blocks are windows
  of one pixel grid per projection region, so a cell is the same whatever
  block made it: bit-identical at `pixfrac = 1` (all 32 cells, block sizes 1
  to 6), to float rounding below it. Two things changed in the pixels to
  get there. The drizzle library clips an input that is partly on the
  output array along straight lines between its corners, and distortion
  bows a WFI detector's edges by up to 4.5 pixels, so a sliver along the
  edges was lost, a different one on each array: **the outer 6 pixels of
  every detector now get no weight in a sky cell** (0.6% of its area). And a
  block reaches 16 pixels beyond its cells, so a cell's outer pixels no
  longer lack weight. Tiles of a field, for every instrument, are drizzled
  as before and still lose both. Sky cells no longer carry a context image
  (`CON`): a cell's `INPUTS` table lists the exposures that put weight on
  it, and its manifest every exposure within 16 pixels of it.
- **Roman align is a fit per detector to Gaia, on by default**
  (`[romanwfi.align] method = "detector"`, `enabled = true`). Each detector
  of each exposure is fitted on its own to the field's catalog stars at its
  epoch, from the Level 2 WCS (a shift and a 2 x 2 matrix with 20 stars or
  more, a shift alone down to 5), so an exposure's map depends on nothing
  but itself. Measured on NEP F158 (49 detectors, 8 visits, 38 to 68 stars
  each): the Level 2 WCS is 7.0 mas from Gaia DR4 (median; 10.5 at most), by
  an offset fixed per detector; detectors of different visits disagree by
  10.5 mas (median; 15.5 at the 90th percentile) as delivered and 1.2 mas
  (2.9) after the fit, on unsaturated sources above S/N 200. A Level 2 WCS
  wrong by up to 1 arcsec is found, corrected and reported; an exposure that
  cannot be fitted keeps its Level 2 WCS, with a warning at align and at
  every combine. The tie between visits is kept as `method = "tie"`: it is
  solved from every source above S/N 50, and fainter and extended sources
  give offsets that differ from the stars' by 3 to 5 mas, so it left bright
  stars 3 mas apart. **A Roman field now needs a catalog**, or `enabled = false` to use the
  Level 2 WCS unchecked: the new `cfpipe romanwfi refcat --field <field>`
  queries Gaia DR4 over the field's Level 2 files (in cones of 1 degree at
  most) and writes `<field>_gaia_dr4.ecsv`. It is the only step that needs
  the network; align stops with that command when the catalog is missing or
  does not cover an exposure. The detections gain a `sat` column (a saturated or
  unusable pixel in the core; such sources are not fitted), so `process`
  detects again on existing exposures; mosaics of aligned fields are rebuilt.
- **Roman outlier detection runs in blocks** (`[romanwfi.outlier] scope =
  "block"`, the new default; `block_cells = 8`). The pass ran on one grid
  per program covering every exposure, which a survey region cannot hold
  (105,000 pixels across) and which cannot be split between jobs. It now
  runs on windows of the projection region's grid at the detector's scale
  (110 mas, 2 x 2 pixels of a sky cell), a block of exposures at a time.
  Three changes make an exposure's flags the same whatever the block: each
  exposure is drizzled by itself onto a window holding it whole; an
  exposure is compared with every exposure of its program that overlaps
  it, also outside the tiles a run is for; and its flags are derived
  without its own earlier outlier flags and replace them (they were added
  to). Each flag file records what its flags were derived from (`OUTSET`),
  so an exposure is flagged again only when it or an exposure it overlaps
  changes, is added or removed; the per-visit outlier manifests are not
  written in this scope. A flag file whose flags come out unchanged keeps
  its token, so no mosaic is rebuilt for it. Existing Roman flags are
  derived again on the next combine (the config hash changed), and their
  mosaics rebuilt.
  Existing cell mosaics are not rebuilt by this change alone.

### Infrastructure
- **One shared field class, and an instrument's own on top.** Third step of
  the imaging restructure; no output changes. `nircam/field.py` becomes
  `imaging/field.py`, holding what a field is for any instrument (file globs,
  tiles, epochs, exposure and flag files). NIRCam's `Field` is now a subclass
  with what only NIRCam has: its table being the field table, its reference
  directories (bad-pixel masks, wisp templates, flats), and its two channels.
  `MiriField` and `RomanField` extend the shared class, not NIRCam's.
  `nircam/status.py` moves to `imaging/status.py` (the old path is an alias).
- **The shared combine steps live in `imaging/steps/`.** Second step of the
  imaging restructure; no output changes. `apply_masks`, `outlier`, `resample`
  and `preview` move from `nircam/steps/`, and the per-visit outlier pass from
  `nircam/outlier_detect.py` to `imaging/outlier_detect.py`. MIRI and Roman
  import them from there, not from NIRCam. The old paths are aliases of the
  same modules.
- **`imaging/` no longer imports NIRCam.** First step of the imaging
  restructure; no output changes. The exposure association
  (`nircam/association.py`), the diagnostic plots (`nircam/steps/_plots.py`,
  now `imaging/plots.py`) and the alignment solver, velocity-aberration
  correction, visit tie and tie map (`nircam/align/{solve,dva,tie,tiemap}.py`)
  move to `imaging/`. The old paths are aliases of the same modules. A test
  reads every import in `imaging/` and `common/` and fails on one that names
  an imaging instrument's package. Another holds a tile's output WCS equal on
  the two routes into the drizzle (the `stcal` gwcs and `TileGrid`), which
  agree to 8e-9 pixel on every tile of a production `fields.toml`.
- **Deep Roman blocks combine on the node, not on one core.** Measured on
  a NEP F184 block of 2,576 inputs (4,630 exposures compared), which took
  57 min before its first step, 8.2 h in the outlier pass and 10.5 h in
  the drizzle. No cell changes: the drizzle and the median are held bit
  for bit by tests.
  - *Drizzle.* With `-p` above one a block's inputs are prepared (read,
    pixel map, weights) on that many worker processes and added to each
    cell's sums on as many more, in the same order as before
    (`imaging/blocks.py`). On real exposures and a 4 x 4 block: 4.4 s an
    input before, 0.7 s at `-p 8`. It needs shared memory (`/dev/shm`) for
    the block's sums and two batches of inputs, about 17 GB for a 4 x 4
    block at `-p 8`, and falls back to one process without it.
  - *Flag files.* A new flag file needs a digest of its exposure, a full
    read. Every block job read every exposure it compares, one at a time:
    that was the 57 min. The digests are now computed on the combine's
    worker processes and kept in the field's work directory
    (`<filter>/digests/`), so an exposure is read once per filter, not
    once per block that compares it, and never on a rerun. The mosaic
    manifests' input hashes are kept there too. A flag file's header is
    read once per version of the file, not eight times per run.
  - *Outlier median.* `np.nanmedian` calls a Python function per pixel
    (1.1 h on a 3,661-chip stack, and threads did not share it); a sort
    per pixel gives the same bits 4x faster and runs on all the pass's
    threads.
  - *Outlier single drizzles.* The passes of a block job (one per
    program, region and square of cells) each drizzled every exposure of
    their stack, so an exposure near a square's edge was drizzled several
    times: 7,425 single drizzles for 4,630 exposures in that block. A
    single drizzle is now kept until the last pass on its region that
    needs it (`imaging/outlier.py:SingleStore`). The flags are the same.
  - `bad_pixel` asks whether it is enabled before it lists exposures.
- **MAST search drops MRS detector files filed under MIRI imaging.** With
  `--backend search` (and `--target`), imaging taken alongside MRS listed the
  two spectrograph detectors' files of each exposure under the imaging filter
  (programs 4530 and 7078 on Abell 2744: 105 files, 36 GB). The default
  backend was not affected.
- **Three gaps in how a Roman sky cell is counted done.**
  - A cell gets its plan token only when its block's exposures are all
    processed (and in the map table when the field aligns). A plain
    `combine` after a scratch purge and a partial `process` builds a cell
    from what it finds; with no token, `plan` keeps listing it until it is
    built from all of them. Block jobs already stopped on a missing exposure.
  - With `keep_i2d = false`, a cell counts as built when its `_sci`, `_err`
    and `_wht` are all there, not `_sci` alone: one missing, with no i2d to
    cut it from, is drizzled again (it used to log `up-to-date` and stay
    stale for `plan`).
  - An epoch holding every input of a sky cell links to the cell's files
    even though the cell keeps no `_i2d.fits` (it used to skip, asking for a
    full-field combine that could not help).
- **A Roman field's map tables are kept in `reference/romanwfi/<field>/align/`**
  (`<field>_<filter>_maps.ecsv`; new layout kind `romanwfi_align`), not in
  the field's NIRCam catalog directory under `tie/` with a `_tie_maps` name.
  The catalog itself stays shared. A table in the old place is moved on first
  use, unchanged, so an aligned field is not fitted again and its cells stay
  current.
- **The Roman Level 2 index is built in parallel from `status` and
  `plan`** (`-p`), reports how far it is, and is saved every 500 files, so
  a scan that is stopped keeps what it read. Each writer saves through a
  temporary file of its own, so jobs that start together do not write into
  each other's. It was one process, silent,
  and saved only at the end (5,598 new files on a network file system took
  more than six minutes).
- **A Roman region field can be run as many jobs.** `cfpipe romanwfi plan`
  lists the field's sky cells with coverage and their blocks from the Level
  2 index alone (`roman/plan.py`), and with `--out` writes two job lists:
  `process --part K/N`, which share no exposure, and `combine --block
  <block>`, one block of cells each. A block job combines on a view of the
  field that holds the block's exposures alone (its inputs and every
  exposure the outlier pass compares them with) and keeps its flag files in
  a directory of its own (`products/romanwfi_work/<field>/<filter>/blocks/
  <block>/`), so jobs running at once write no file in common. It only
  reads exposures, and stops when one it needs is not processed or not in
  the map table. On NEP F158 (49 detectors, 86 cells, 10 blocks) two block
  jobs run at once gave the same 14 cells as one combine of them: all 56
  sci/err/wht/srcmask planes and the 12 outlier planes bit-identical.
  `plan` leaves out blocks whose cells are all current: a cell's manifest
  records a `plan_token`, a digest of the Level 2 identity, map and mask of
  each input and of each exposure it is compared with, and of the config,
  which the plan recomputes without opening an exposure. A cell counts
  only when it was finished: its manifest lists the science, error and
  weight files and each is on disk at the recorded size; a resample that
  finds a manifest listing no files writes the separate files again. A
  block job holds the exposures it compares to the process config, as it
  does its inputs. Combining a
  region field without `--tiles` makes its covered sky cells.
- **A Roman sky cell keeps its separate files only** (`_sci`, `_err`,
  `_wht`, `_srcmask`, `_exp`): the `_i2d.fits` is removed once they are
  written, and no pre-background copy is made. New key
  `[<instrument>.resample] keep_i2d`; unset, it and `keep_pre_bkgsub` are
  true for a field's own tiles (as before, for every instrument) and false
  for a sky cell. A cell then has no `_bkgsub.png` plot, which is drawn
  from the copy.
- **A Roman exposure's detections outlive a scratch purge.** `process`
  also writes them to a small file per exposure under `$CAMPFIRE_ROOT`
  (`products/romanwfi/exposures/<PID>/<filter>/<exposure>_cat.fits`, about
  110 kB; `romanwfi_exposure_sources` in the layout), and `align` reads that
  file, not the exposure. A field whose exposures were purged is aligned as
  before, and an exposure made again with the same detections keeps its
  fit: on NEP F158 (49 detectors), deleting the exposures, aligning and
  processing again left the detections files untouched and the map table
  byte-identical. An exposure processed before this gets its file at the
  next align. Detections made from another version of a Level 2 file (it
  was reprocessed and replaced) are not used: the exposure counts as not
  processed until `process` makes it again. `cfpipe romanwfi status` starts with counts per stage (Level
  2 files, processed, on disk, fitted, on their Level 2 WCS) taken from
  those records, and `--summary` prints only them. `align.maps_for` gives a
  job on part of a field its maps without writing the field's table, so
  jobs running at once share no file they write. Fixed: an empty note in
  the map table came back as `0.0` after a second align.
- **Roman process and combine read and write far less** (for TACC, where the
  Level 2 files sit on storage that reads about 100 MB/s). `process` runs
  the steps an exposure needs in one pass: per WFI detector, 136 MB read and
  351 MB written, against 1.2 GB read and 1.4 GB written step by step (each
  save also wrote the file twice; a Roman exposure is now saved in one
  write). Output is identical. A new `CAMPFIRE_SCRATCH` (optional, for every
  instrument) holds working files that can be made again: the Roman
  canonical exposures and previews, which are no longer meant for publishing
  (layout: `scratch=True`, regenerable), and the outlier step's temporary
  files. `process` makes again whatever was purged. A combine flag file now
  records a digest of its exposure (pixels, noise arrays, WCS, masks), so an exposure
  rewritten with the same content (made again after a purge, or re-saved)
  keeps its outlier and bad-pixel flags and its mosaics are not rebuilt; any
  real change still resets them. In the combine, manifests hash each input once per run instead of
  once per manifest (the outlier pass wrote a manifest per visit, each
  hashing every exposure of the program), and a Roman field's user masks go
  to its flag files, so the combine never writes the shared exposures. On 25
  exposures the combine read 27 GB instead of 93 GB and wrote 8.8 GB less.
- **The tie (`align/tie.py`, NIRCam and Roman) scales to tens of thousands
  of exposures.** The source positions and stars' proper-motion errors are
  eliminated exactly before the factorization, sources are linked against
  the nearby ones only, and only the stars that can reach a visit are moved
  to its epoch. Results are unchanged (program 1084: maps equal to 1e-13
  mas). On synthetic Roman fields, 4,000 exposures took 1.8 s instead of 7.5
  minutes, and 40,000 exposures 52 s in 3.7 GB.

### Algorithm
- **Roman exposures are shared by every field, and a field's alignment is
  its own.** A canonical Roman exposure is made once, under
  `products/romanwfi/exposures/<PID>/<filter>/`, and belongs to every field
  whose Level 2 files include it; a field's directory keeps only its mosaics.
  Process steps are shared, so a field can no longer override `ingest`, `bkg`,
  `detect` or `preview`. `bkg` now also detects the sources
  (`[romanwfi.detect]`, stored as `ALGNCAT`, card `CFP_SRC`). `cfpipe romanwfi
  align` no longer fits exposures to the catalog or rewrites them: it ties the
  field's exposures from their Level 2 WCS (a linear map per visit and a shift
  per detector, against the catalog's stars and the shared sources), writes
  the maps to the field's `astrom_cats/tie/`, and the combine applies them;
  exposures the tie did not reach are left out of the mosaic. On program 1084
  (25 F158 exposures, Gaia DR4), the median offset between overlapping
  exposures of different visits went from 6.5 mas (Level 2 WCS) to 1.3 mas,
  90th percentile 12.9 to 4.2 mas. Canonical exposures in a field's own
  directory, from before, are no longer read; process names them.

## v1.0.8 — 2026-12-14

### Algorithm
- **The fixed-slit optimal-extraction profile is bounded to the target's own
  light.** Since #260 the fixed-slit profile used the whole cross-dispersion
  cut, so a brighter source sharing the slit took over the extraction: GO 6954's
  z ≈ 13.5 target came out as the spectrum of a z ≈ 1.04 neighbour 17 px away.
  The profile now keeps the contiguous region around the target's expected
  position: seeded in the nominal aperture, moved up to the peak it belongs to,
  and grown outward until the light turns non-positive or rises again
  (`extraction.contiguous_source_mask`). It is never narrower than the nominal
  aperture, so extended sources keep their wings. Optimal `fnu`/`flam` of
  fixed-slit sources change; boxcar extractions and MSA sources do not.

## v1.0.7 — 2026-12-14

### Algorithm
- **Fixed-slit nodding with sub-pixel dithers is reduced** (e.g. GO 2426:
  `2-POINT-NOD` with a 4-point sub-pixel pattern, 8 exposures). Stage 2a's file
  grouping raised `NotImplementedError` for any `*-NOD` pattern with sub-pixel
  points. APT numbers the positions nod-major, so position *p* is sub-pixel
  point ((*p* − 1) mod *n*) + 1, and each point's exposures (one per nod) are
  each other's background in stage 2b, as in the plain nod case. No change to
  any pattern that reduced before.

## v1.0.6 — 2026-12-10

### Calibration
- **Gaia queries use DR4 (`gaiadr4.gaia_source`, epoch 2017.5), not DR3.**
  `refcat.query_gaia` serves `cfpipe nircam refcat query --backend gaia`, the
  Gaia stars of `ls_dr10` catalogs (`--stars gaia`) and `refcat add-gaia`. DR4
  proper motions are about three times more precise at G 18–20 (median error
  0.17 against 0.51 mas/yr), and more stars have one. Catalogs already on disk
  don't change; ones queried from now on do. Spike masks stay on DR3, which
  alone has the archive's 2MASS and AllWISE cross-matches.

- **The empirical NIRSpec wavelength zero-point correction is on by default**
  (`[nirspec.stage2].empirical_wavecorr = true`, was `false`): the JADES DR4
  correction of Scholtz et al. 2025 is added to the CRDS `wavecorr` reference in
  stage 2. Wavelengths change for spectra reduced from stage 2 on with this
  default; spectra reduced before it used the plain CRDS file unless an
  observation set the option. The file a spectrum was reduced with is in its
  `R_WAVCOR` header keyword.

### Algorithm
- **`cfpipe romanwfi align` works on romancal Level 2 WCSs.** tweakwcs
  refused to refine the tangent-plane correction romancal's tweakreg leaves in
  the gwcs (it carries a Roman name, not JWST's), so every exposure came out
  NOT_ALIGNED; align now picks the corrector of the matching name. Source
  detection on Roman files masks only DO_NOT_USE, not SATURATED: romancal fits
  a saturated pixel from its unsaturated reads, and those star cores still
  centroid to under 10 mas, so masking them dropped most Gaia stars brighter
  than G ~ 18 and left residuals over the 0.1" gate. On program 1084 (25 F158
  exposures, Gaia DR4) the Level 2 WCSs sit about 3 mas from Gaia, 9 mas at
  worst; aligned and tied, under 1 mas.
- **NIRCam mosaics no longer carry the drizzle context extension by default**
  (`[nircam.resample].write_context = false`, was `true`).
- **NIRCam fields are always aligned by `align`; the `jhat` step is retired.**
  `[nircam.align]` has no `enabled` switch any more: every NIRCam field runs the
  align phase and must name its catalog in `[<field>.align]` (a field that names
  none gets an error from `cfpipe nircam align`). `jhat` is no longer a process
  step or a command; its module is kept, marked deprecated. No pixel changes for a
  field that already had `enabled = true`. A field that was still aligned by `jhat`
  must be aligned again before it can be combined: combine leaves out exposures
  with no align solution (`--include-unaligned` overrides). `[miri.align]` and
  `[romanwfi.align]` keep their `enabled` switch.
- **Fixed-slit stage 2a honours `set_stellarity`.** Standalone fixed-slit exposures have
  no MSA metafile, so `set_stellarity` was never applied and jwst's `srctype` fell back to
  the APT source type. An APT `EXTENDED` target got the uniform path-loss correction,
  `fix_units` then marked every exposure `SRCFLUX=F`, and stage 2b skipped the source,
  leaving no spectrum (GO 2285). `set_stellarity` now maps to the `srctype` step's
  `source_type` override with jwst's MSA threshold (> 0.75 or negative → `POINT`, else
  `EXTENDED`), so with the default 1.0 fixed-slit targets are reduced as point sources
  like MSA sources. Fixed-slit targets that APT already marks `POINT` are unchanged.
- **Step config hashes for the imaging instruments, and mosaic manifest schema 2.** No
  pixel changes for the same input and config; categorized Algorithm (not Infrastructure)
  because `combine` can now refuse and `process` can now reprocess.
  - *Per instrument.* Which steps are hashed is a table per instrument
    (`config.HASHED_STEPS`); the hashing, the checks and the manifest read the table, the
    config section and the key chain of the field they are given. NIRCam's table is the
    list below. MIRI's is detector1, image2, edge, superbg (with the source mask of
    `[miri.bkg]` it runs with), bkg and outlier, so `cfpipe miri process` stamps and
    reprocesses, and `cfpipe miri combine` / `resample` / `run` check, with the same
    `--allow-unhashed` / `--allow-config-mismatch` overrides. **Every existing MIRI
    reduction needs `--allow-unhashed` until it is reprocessed**, like NIRCam's.
    Roman WFI's is ingest (no parameters today), bkg and outlier: `cfpipe romanwfi
    process` stamps them and, when the config of a step changed, ingests the exposure
    again from its Level 2 file so bkg never runs twice on the same pixels;
    `cfpipe romanwfi combine` / `resample` / `run` check, with the same overrides. A Roman
    reduction made before this needs `--allow-unhashed` until it is reprocessed.
  - *Config hashes.* Each pixel-affecting step (detector1, jackknife, persistence, wisp,
    image2, edge, bkg, diag_striping, spike_mask, bad_pixel, outlier) writes a 12-character
    hash of its resolved config beside its step card (`CFH_<step>` next to `CFP_<step>`).
    `plot` keys and outlier's `in_memory` are excluded; everything else in the step's
    section counts
    (`config.step_config_hashes`, classification pinned by
    `tests/test_nircam_config_hash.py`). The astrometry steps (wcs_shift, jhat, align) keep
    their existing mechanisms (the WCS hash and the align card's catalog hash); resample
    keeps its manifest `config_hash`. The cards are written by `cfp.format`, so no step
    module changed.
  - *`combine` / `resample` refuse* input exposures whose process-step hashes differ from
    the current config (`--allow-config-mismatch` overrides) or that carry none because
    they were processed before the hashes existed (`--allow-unhashed`). **Every existing
    reduction needs `--allow-unhashed` until it is reprocessed.**
    On an align-enabled field, exposures without a completed alignment are not checked
    (combine keeps them out of the mosaic) unless `--include-unaligned` puts them back.
    An exposure that went past a step the config has since switched on (jackknife,
    diag_striping) counts as mismatched too; likewise combine flags made with bad_pixel
    off are derived again once it is switched on.
  - *`process` (without `--overwrite`) reprocesses* a mismatched exposure from its uncal
    file, so after a refused combine `cfpipe nircam process` redoes exactly what the config
    change touched. An exposure whose uncal is not on disk, or that carries no hashes, is
    left as it is. `cfpipe nircam check` reports both groups per filter. A step that
    works on a whole batch (NIRCam persistence; MIRI superbg, which takes the whole
    filter whatever `--tiles` says) uses such an exposure as context and does not rewrite
    it: rewritten, it would carry the current hash over pixels the later steps had
    already changed, and pass the combine check.
  - *Within combine*, a spike mask from a different config is recomputed. The combine
    flag files (`nircam/flags.py`) record the bad_pixel / outlier config hash beside each
    stamp, and flags made under another config are reset so those steps run again. The
    per-detector bad-pixel masks carry the bad_pixel hash too and are rebuilt under a new
    one (once for masks that predate it). A spike mask or flags with no hash at all (made
    before the hashes existed) are derived again once too, with or without
    `--allow-unhashed`: these steps are the combine's own, and the manifest records the
    current config for them. A standalone `cfpipe nircam resample` runs none of them, so
    it does not reset flag files (it would drop their outlier stamps without redoing
    outlier) and it checks what they left: the flags' hashes, the spike mask's, and the
    spike-mask setting the flags were made with. It refuses and points at `combine`, or
    resamples them as they are with `--allow-config-mismatch` (another config) or
    `--allow-unhashed` (no hash). A `--tiles` / `--epoch` run resets only the flag files of
    its own exposures; the rest keep their stamps until the combine that covers them.
  - *Mixed CRDS contexts or `jwst` versions* among a combine's inputs are reported as a
    warning, never refused, and neither is part of the config hashes: whether a difference
    matters for NIRCam imaging is the reducer's call. The manifest records both per input.
  - *Manifest schema 2* (additive; `"schema": 2`), the same for every imaging
    instrument, which it names (`instrument`). A filter aligned with another filter's
    visit corrections records that filter's catalogs and `alignment.borrowed_from`. An
    epoch alias's manifest lists its own files and its epoch definition. Per input: the exposure identity the
    deploy uses (`canonical_hash`, SCI+DQ+CFMASK+CFSPIKE; `file_hash` stays SCI+DQ),
    `program`, `cal_ver`, `crds_ctx`, and `detector` from the exposure's header (it was
    read from a fixed place in the file name: `nrcalong.fits` for JWST, empty for Roman).
    The resample `config_hash` now covers the drizzle's `weight_type` and `good_bits`
    when they are set away from their defaults (no existing tile goes stale). Per
    mosaic: `excluded` (reviewer exclusions and the field `skip` list), the one resolved
    `config` of the instrument and its `config_hashes`, `tile_def` (the fields.toml tile and the WCS
    it was drizzled onto), `software` versions, the `alignment` catalogs (name, sha256
    and, for align, `role`: the `reference` catalog when the field names one, and the
    `absolute` one; the solved-against catalog is the one that mosaic's own input
    exposures say, which is not always the one configured now),
    `outputs` (file names and sizes, recorded after bkgsub and the split), the combine
    `flags`, and an `identity` hash over inputs, config hashes and tile WCS. Every schema-1
    key keeps its name and meaning, so no tile goes stale and schema-1 manifests still
    load. `pipeline_version` now honours the `[pipeline].version` override, like
    `CMPFRVER`. Manifests are written atomically, through a hidden temporary file that
    is not read as a product if a crash leaves it behind.
- **MIRI imaging reduction: `cfpipe miri`.** A new arm for full-frame MIRI
  imaging, with the same three phases and the same per-exposure files as
  NIRCam. A field's MIRI filters live in `[<field>.miri]` of `fields.toml`
  (tangent point and tiles are the field's, shared with NIRCam) and its
  settings in `[miri.*]`.
  - *process*: `detector1` and `image2` (stock, with cosmic-ray showers
    corrected at F560W to F1000W), `edge` (flags everything outside the imager
    and Lyot fields, the LRS slit included, and a configurable margin of
    rows), `superbg`, `bkg`, `preview`.
  - `superbg` is the step with no NIRCam counterpart: per filter, the median
    of the field's own exposures with sources masked and the exposure itself
    left out, subtracted from each exposure and stored with it. Each visit's
    template uses the exposures nearest to it in time (`max_days = 5`, up to
    `max_pool = 48`), because the detector pattern changes over days; a visit
    with fewer than `min_pool = 12` takes the nearest 12 anyway and is
    reported. Pixels that stand out of a visit's stack are flagged. F2100W
    and F2550W add the fine structure of the exposure's own visit.
  - A field with too few exposures of its own can borrow from others:
    `auxiliary = [...]` in `[<field>.miri]` lists exposures taken elsewhere
    within a few days, which are reduced through `superbg` only (under
    `products/miri_work/`) and join the pools inside the time limit only.
    `cfpipe miri auxiliary` lists the candidates in the archive. Experimental:
    it helped slightly in one test (SMILES F770W with PRIMER-COSMOS) and hurt
    with extended targets or mismatched background levels.
  - `bkg` runs the shared background chain with a level per region (imager,
    Lyot), a 2-D mesh and one median per column and per row, and rescales all
    three variance arrays.
  - *align* and *combine* are NIRCam's, run one filter at a time so that
    matching radii and the mosaic background settings scale with the PSF.
    `[<field>.miri.align.reference_by_filter]` gives a filter a reference
    catalog of its own, and `[<field>.miri.align.borrow]` lets a filter with
    too few sources (F2550W) take the per-visit corrections of another filter
    (`nircam/align/borrow.py`).
  - Mosaics are `mosaic_miri_<filter>_<field>_60mas_<tile>`; `campfire-layout`
    gains the MIRI exposure, mosaic, mask and super-background products.
  - Checked on SMILES (PID 1207, eight filters) against the SMILES DR1
    mosaics on the same pixel grid: 5-sigma depth 0.87 to 0.99 of SMILES',
    5-arcsec sky scatter 0.63 to 0.79 of SMILES', bright-source fluxes within
    3%. Not yet handled: persistence, subarrays beyond their own level and
    template, publishing (`campfire deploy` does not read `[<field>.miri]`).
  - NIRCam output is unchanged. Shared code that became instrument-aware:
    `Field` (an `instrument` and its table of `fields.toml`), the step-config
    getter, `StepStatus` (a keyset), the exposure association (`MIR_IMAGE`,
    `mirimage`) and the tile-overlap test (array shape from the header).
- **Roman WFI imaging reduction: `cfpipe romanwfi`.** A new arm that starts
  from the Level 2 exposures (`*_cal.asdf`) and runs the same three phases as
  NIRCam and MIRI. A field's Roman filters live in `[<field>.romanwfi]` of
  `fields.toml` (tangent point and tiles are the field's) and its settings in
  `[romanwfi.*]`. `romancal` and `roman_datamodels` are not needed.
  - `cfpipe download --instrument romanwfi` downloads a program's Level 2
    imaging into `raw/romanwfi/<pid>/<filter>/`, found through MAST's Roman
    mission search (the CAOM catalog listed one visit of a program whose
    every exposure the mission search had). `--filters` applies, and
    `--target` / `--radius` keep the detectors whose footprint touches the
    cone.
  - *process*: `ingest`, `bkg`, `preview`. `ingest` writes one FITS file per
    detector, `<exposure>_wfiNN.fits`, in MJy/sr, with the data quality flags
    remapped to the JWST bit convention, the Level 2 gwcs (and a TAN-SIP
    approximation of it) and, where the Level 2 file has none, a read-noise
    variance derived from `err**2 - var_poisson`. The ASDF file is only read.
  - `bkg` runs the shared background chain with the WFI's readout terms: a
    level per amplifier (32), a 2-D mesh, a level per column and a level per
    row common to the detector, which is where the 1/f noise of an H4RG read
    through 32 amplifiers at once sits. `striping.per_amp` adds each
    amplifier's own slow drift (off: it also takes real sky structure). The
    variances then take the form the combine reads: `VAR_RNOISE` becomes the
    background-limited variance (read noise plus the Poisson noise of the
    subtracted background, from the smooth model, scaled to the measured sky
    scatter) and `VAR_POISSON` what is above it.
  - *align* is NIRCam's and off by default: a Level 2 WCS is already tied to
    Gaia and is used as delivered. `[<field>.romanwfi.align]` turns it on and
    names the catalog; each exposure is then fitted on its own
    (`pool = "exposure"`). Borrowing another filter's solution is not
    supported.
  - *combine* is NIRCam's. Roman files reach the drizzle and the outlier pass
    as chips through an adapter seam (`imaging/exposure.py`, ported from the
    HST work with `imaging/grid.py`, `mosaic_io.py` and `outlier.py`): a
    canonical file names its instrument in `CFINSTR`, and files without it
    take the JWST datamodel path as before. The outlier pass flags a visit's
    chips in groups that lie on top of each other, against whatever overlaps
    them. Mosaics are `mosaic_romanwfi_<filter>_<field>_55mas_<tile>`;
    `campfire-layout` gains the Roman exposure, mosaic, mask and raw
    products.
  - Checked on the simulated High Latitude survey exposures (program 342,
    F087, four detectors of one visit): the reduction runs from the Level 2
    files to the mosaic. With a readout pattern measured on thermal-vacuum
    darks added to one detector, `bkg` leaves row medians at 1.15x and
    column medians at 1.15x the white-noise floor (from 11.8x and 4.6x) and
    4.4-arcsec means at 1.5x (from 6.5x); in the mosaic the pattern's 4.4-arcsec scatter drops to
    a third of what it is without the row and column terms. With each
    exposure's WCS moved by 0.3 to 0.6 arcsec (a shift and a roll of up to 80
    arcsec), `align` returns it to within 2 mas of where aligning the unmoved
    exposures to the same catalog puts them.
    Not yet handled: real 1/f in Level 2 data (the simulations have none, and
    the pattern added is the raw one, before any reference-pixel correction),
    persistence and saturation flags beyond the Level 2 ones, the web side
    and publishing.
  - NIRCam and MIRI output is unchanged. Shared code that became
    instrument-aware: `Field` (how a file glob names its program, the raw
    suffix), the exposure association (`WFI_IMAGE`, `wfi01`-`wfi18`), and the
    places align, masks and previews open an exposure (`model_io`).
- **A Roman sky cell is a tile of every field, for every imaging instrument.**
  `--tiles 149p03x33y40` builds the mosaic on that cell of the Roman sky map
  (CRDS `roman_wfi_skycells_0002`): its tangent point, north up, 5000 x 5000
  pixels of 55 mas. A sky cell is always drizzled at 55 mas, whatever the
  instrument's `pixel_scale`, so NIRCam and MIRI mosaics can be made on the
  same grid as Roman's, and as the archive's Level 3 products. Only named
  cells are built; a field's own tile of the same name takes precedence. The
  grid follows from the cell's name and its projection region, so the package
  carries only the region table (`data/roman_skycells.json`, from
  `scripts/sync_roman_skycells.py`). `cfpipe download --instrument romanwfi
  --target <cell>` downloads the detectors that touch a cell.
- **Sky-cell names in both versions of the Roman sky map.** CRDS
  `roman_wfi_skycells_0001` and `_0002` share their projection regions but lay
  a named cell out differently: version 1 swaps the cell's indices and puts
  east to the right, so `261p72x68y60` is about 2 degrees from its version 2
  namesake. MAST holds coadds of both (romancal before 1.2.0: version 1), so a
  name read off an older coadd found no files. `cfpipe download --instrument
  romanwfi --target <cell> --skycell-version 1` reads the name in version 1;
  mosaics are still made on version 2 grids only. `sync_roman_skycells.py
  --check` now compares centres and corners of every cell of 15 regions in
  both maps (before, only the reference pixel).
- **A grid whose tangent point is the north pole is no longer turned by 180
  degrees.** astropy's default `LONPOLE` is 0 there (180 everywhere else);
  tile grids and sky cells now set 180, as gwcs and the sky map do. Only the
  sky cells of region `135p90` change.
- **Roman's outlier pass drizzles each exposure once (`scope = "filter"`).**
  The per-visit pass builds a grid for each group of a visit (one detector's
  dithers) and drizzles onto it every exposure that can reach the group. A
  Roman detector is larger than a sky cell, so every exposure near a cell
  reached every group and was drizzled tens of times over (a 179-exposure
  F158 cell: about 7,600 single drizzles, 2.5 h). The new pass drizzles each
  exposure once onto a grid covering all of them, builds one median, and tests
  every exposure against it, one pass per program, in `--processes` workers.
  The flags stay whole-chip and in the shared work directory, so every tile
  reuses them, and each visit keeps its manifest. On the COSMOS cell
  149p03x33y40 (24 exposures): 1.5 min instead of 6, 96% of the per-visit
  pass's flags found again; the rest are rims and near-threshold groups, as
  many found only by the new pass. It is the Roman default; NIRCam and MIRI
  keep the per-visit pass. `[romanwfi.outlier].scratch_dir` moves the
  temporary files (default: the work directory). The changed setting marks
  existing Roman outlier flags stale, so the next combine flags again.
- **A pointing folded from visits either side of PA 0 gets the right angle.**
  Its `pa_aper` was the plain mean, so a mask observed at 359.9 and 0.1 degrees
  got 180 and an upside-down footprint. It's now averaged across 0 (0.0 there);
  angles that don't straddle 0 keep their previous values.

### Infrastructure
- **A Roman exposure is ingested again when its Level 2 file changes.**
  Ingest records the Level 2 file's `file_date` and size in the canonical
  header (`L2DATE`, `L2SIZE`, beside `L2FILE`), and the process phase compares
  them with the file on disk: when MAST reprocessed a file and the download
  replaced it, the exposure is ingested again and every later step follows.
  Exposures ingested before these cards existed are reported and left as
  they are (`--overwrite` ingests them again); one whose Level 2 file is gone
  from disk is kept. The cards are read by the status scan that already
  opens every header. Ingest now takes the filter from the file name, so a
  Level 2 file in a moved or merged directory lands in its filter's
  directory. `cfpipe download --field` says why a program has nothing in the
  field: its search rows counted by the first test each fails (not science
  imaging, by exposure type; other filters; outside the region; `files` or
  `skip`).
- **The Roman download retry wait is read when the retry runs**, not bound as
  a default argument, so a test that sets `RETRY_WAIT_S` takes effect. Downloads
  still wait 30 s before retrying; the two retry tests drop from 30 s to under
  0.1 s each.
- **Roman files are found by name, a field's are chosen by globs and
  footprint, and `cfpipe download --instrument romanwfi --field` keeps them up
  to date.** Every `*_cal.asdf` under `raw/romanwfi/` is found wherever it sits
  (moved or merged directories work; a name on disk twice is an error), with
  its `file_date`, versions, exposure type and footprint read from the file and
  cached in `raw/romanwfi/index.ecsv`, which is checked against each file's
  size and modification time and safe to delete. A field's files are those
  matching its `files` globs and no `skip` glob, science imaging only
  (wavefront-sensing files already on disk drop out), and touching its region,
  padded by one cell, from the box each region has in the sky map (now in
  `data/roman_skycells.json`). A glob need not name a program; `files = ["*"]`
  needs a region. `--field` refreshes the programs the globs name (or, for
  `*`, those on disk) with one search each, and downloads new files and those
  MAST reprocessed since: its `filedate` later than the file's `file_date`, or
  a different size (on 231 files the two always agreed; 4 had been reprocessed
  under the same romancal and CRDS context). A stale file is replaced where it
  sits; files MAST no longer lists are kept. `--discover` searches the region
  (one coordinate range, the narrower; the mission search fails on both
  together) and reports its programs; `--download-discovered` fetches those the
  globs admit. `--program` downloads skip files already current anywhere on
  disk and replace stale ones too. `--target <region>` is a region. A download
  that ends short of the listed size is a failure, never put in place (for
  JWST too); files that fail are tried once more after the whole download,
  those that fail again are listed, and the command exits 1. `process` warns
  about unreadable Level 2 files rather than leaving them out quietly. The
  index stats files in threads, for network file systems: a scan of 30,000
  files with 1 ms per operation takes 2 s, not 46.
- **A field can sit on a Roman sky map region, and `--tiles` names its cells
  relatively.** `region = "261p72"` in a field's table (or a field named after
  the region) makes `--tiles x68y60` sky cell `261p72x68y60` and `--tiles
  x66-70y58-62` the 25 cells of that block, for every instrument's commands;
  full cell names, and full names with ranges, work in any field. The tangent
  point defaults to the region's, so such a field needs no `tangent_point`.
  Mosaics are named with the full cell name, however the tile was typed.
- **`cfpipe download --instrument romanwfi` downloads science imaging only**
  (`exposure_type` WFI_IMAGE in the mission search). Wavefront-sensing
  exposures (WFI_WFSC), taken through the imaging filters in commissioning and
  not aligned to Gaia by romancal, were downloaded with them; they are now
  skipped with a count per type. Files already on disk are not touched.
- **Faster test suite in CI.** Tests that take more than ~5 s on their own are
  marked `slow` (13 tests); PRs run the rest in parallel (`-n auto -m "not slow"`),
  and the whole suite runs on each merge to `dev` (`pipeline-full.yml`). The align
  tests build their synthetic stars on stamps instead of over the whole detector
  (bit-identical images). No pipeline code changed.
- **`cfpipe download --instrument romanwfi` lists products in batches and
  checks the answer.** Product lists come from the Roman `list_products` in
  parallel batches of 25 with retries, as for JWST, instead of one request for
  every selected detector, which hung on large selections. File sets a batch
  leaves out are asked for again, and the download stops with an error if any
  is still missing; file sets MAST lists without a `_cal.asdf` (not calibrated
  yet, only an `_uncal.asdf`) are skipped with a count.
- **The per-exposure `bkg` chain holds less memory, with identical output.**
  Each round frees its full-frame terms before the next allocates its own; the
  Roman row and column terms are views of their 1-D profiles; on one thread the
  disk dilation runs in row bands and the biweight statistics take their
  chunked path (both already used on several threads, and bit-identical). On a
  Roman detector: 5.0 to 3.5 GB peak, 17 to 14 s. NIRCam and MIRI outputs are
  unchanged.
- **`lz4` is a dependency:** Roman Level 2 files store their arrays as
  lz4-compressed ASDF blocks.
- **Alignment catalog copy in the products tree.** When a mosaic is built, the astrometric
  catalogs its exposures were aligned to (the align step's `reference` and `absolute`
  catalogs, or jhat's) are each
  copied into the field's products root as `astrom_cat_<sha12>_<catalog filename>` (the
  first 12 hex digits of its content hash, so a catalog edited in place gets a new copy and
  the one earlier mosaics name is kept; new layout kinds
  `nircam_align_catalog` / `miri_align_catalog`, each in its instrument's own products
  tree; rewritten only when missing or different), and the mosaic
  manifest's `alignment.catalogs[]` entry names it (`copy`). The catalog in the reference
  tree stays the input and is never deployed; the copy is what `campfire deploy --field`
  uploads and a field release freezes. The mosaic manifest is now its own layout kind
  (`nircam_mosaic_manifest` / `miri_mosaic_manifest`; it used to parse as the mosaic).
  Manifests and catalog copies form a product kind of their own (`provenance`), which the
  client pulls with mosaics and does not mirror. No pixel changes.
- **`cfpipe miri expmap`.** Per-filter exposure maps, the field layout plot and
  its coverage summary for a MIRI field, under `products/miri/<field>/`. It is
  NIRCam's command and code, with one difference: the footprint of a
  calibrated exposure is its science pixels (not flagged `NON_SCIENCE`,
  `NO_FLAT_FIELD` or `REFERENCE_PIXEL`, inside the imager and Lyot fields less
  the `edge` margin), placed through the exposure's WCS (`miri/footprint.py`).
  The `S_REGION` outline of the whole array overstated exposure time × area by
  about 50% on SMACS 0723; the pixel footprint agrees with the mosaics'
  exposure-time planes to under 0.3% there. Maps carry a `FOOTPRNT` card
  (`sregion` or `pixels`); NIRCam maps are unchanged apart from that card.
- **A mosaic's pixel-scale label is rounded, not truncated.** A numeric
  `pixel_scale` such as 0.0599894 was labelled `59mas` in file names and tile
  keys; it is now `60mas`. Scales that are whole numbers of mas are unchanged.
- **`scripts/release-pr.sh` takes `--pipeline X.Y.Z`** (and `--client A.B.C`
  for the Python client) instead of a bare version; the release branch is
  `release/<date>`.
- **zfit downloads its template grids instead of building them.** The
  default grids are published as GitHub Release assets and fetched on first
  use, checked against SHA-256 sums shipped in the package
  (`data/template_grids.json`); a machine builds a grid only when none with
  its fingerprint is published. bagpipes and pyneb are no longer
  dependencies: building needs the hollisakins/bagpipes fork with its BPASS
  stellar grids, and refuses a bagpipes configured with other stellar models,
  which before silently built different templates. The stellar grid file is
  now part of the fingerprint, so existing grids are replaced once, by
  identical ones (checked: the published grids equal those built before).
- **Releases are published to PyPI:** `pip install campfire-pipeline==X.Y.Z`
  installs a tagged release with `cfpipe`, replacing installs from git URLs.
  The pipeline requires `campfire-layout` at least at the version its release
  leaves on `main`.

## v1.0.5 — 2026-12-04

### Calibration
- **The per-exposure bkg source mask uses seeded detection by default**
  (`[nircam.bkg.mask].tier_seed_nsigma = [1.5, 1.5, 1.5, 1.5]`, was `[]`).
  Each tier still cuts at 0.5 sigma but keeps only regions that hold a
  1.5-sigma seed. On MACS0647 (16 exposures beside bright stars, all bkg
  settings otherwise equal), compared with the 0.5-sigma single cut it leaves
  about a third as many amp-row streaks (rows above 5 sigma: 118 vs 394 SW,
  21 vs 62 LW) and a flatter large-scale background; compared with the
  pre-2026-11 1.5-sigma mask it leaves fewer troughs beside diffraction spikes
  (6% vs 28% of SW star-exposures with a trough deeper than the 0.5-sigma
  mask's). Troughs remain beside the extended halos of the brightest stars.
  Changes SCI of every reprocessed exposure; set `tier_seed_nsigma = []` for
  the previous mask.

### Algorithm
- **The NIRSpec pointings table has one row per MSA mask.**
  `{obs}_pointings.ecsv` grouped exposures by MSAMETID alone, but each visit's
  MSA metafile numbers its configurations from 1, so a multi-visit observation
  merged masks at different positions into one row whose center and footprint
  were the average of positions never observed (program 8018 obs 001: two masks
  6' apart became one row between them), while one mask observed again (a
  repeat, or another grating) appeared as several rows. Exposures are now
  grouped by (VISIT_ID, MSAMETID), and groups that are the same mask (the same
  open shutters in the original MSA metafiles, at the same pointing) fold into
  one row, across visits too; without a visit's metafile nothing is folded.
  Rows gain a `visit_ids` column; `msametid` is the smallest of a folded group.
  Spectra and shutters are unchanged. `scripts/backfill_pointings.py` rebuilds
  deployed observations' pointings.
- **An epoch mosaic with the full-field mosaic's inputs links to it instead
  of duplicating it.** When `combine --epoch <name>` finds that a tile's epoch
  exposures are exactly those of the current full-field mosaic (for example a
  filter only one program observed), it writes the epoch's files as symlinks to
  the full mosaic's and an epoch manifest with `alias_of`, rather than drizzling
  identical pixels a second time. The full-field mosaic has to be combined
  first; if it is missing or stale the tile is skipped with a message. Once the
  epoch's inputs differ, the links are removed and the epoch is drizzled as
  before. `campfire deploy` indexes an alias as its own epoch row on the full
  mosaic's stored object, so the epoch stays listed without a second upload.
- **Seeded detection for the bkg source mask** (`[nircam.bkg.mask]`
  `tier_seed_nsigma`, `tier_grow_max_factor`). The 0.5-sigma single cut
  introduced in 2026-11 masks faint amp-row 1/f stripes as sources, so the
  1/f fit never removes them and they reach the mosaic as streaks. With a seed
  threshold, a tier keeps only the low-threshold regions that contain a real
  source. On by default at 1.5 sigma (see Calibration).

### Infrastructure
- **Releases are cut with `scripts/release-pr.sh X.Y.Z`.** It opens one PR
  into `main` with everything on `dev` and the renamed changelog; when it merges,
  `release-tag.yml` creates the `pipeline-vX.Y.Z` tag and GitHub Release.
  `scripts/release-pipeline.sh` is removed.
- **The per-exposure background loop moved to `imaging/bkg_chain.py`.** The
  NIRCam `bkg` step now hands its pedestal and 1/f estimators to a shared
  `run_chain`, so another imaging instrument can run the same loop with its own
  regions and readout terms. NIRCam output is unchanged (checked bit-identical
  on a synthetic exposure for the default, `subtract_2d` and median arms).
- **`cfpipe download --instrument miri` fetches MIRI imaging.** Uncal files of
  `MIR_IMAGE` exposures go to `raw/miri/{PID}/{filter}/` with a `manifest.ecsv`
  per program, as for NIRCam; `--filters` and `--obs-id` apply. `campfire-layout`
  gains the `miri` instrument and the `raw_miri` product. Download only: there
  is no MIRI reduction yet.
- **zfit never uses a missing or out-of-date template grid** (#746). Each grid
  file now records a fingerprint of the code and config that built it (the
  continuum SEDs, `dv`, the redshift range and bins, and `SFHZ_GRID_VERSION`).
  `zfit` checks every grid it needs before fitting anything and rebuilds one
  that is missing or stale; if the rebuild fails, the run stops with the cause.
  Before, a missing grid was logged and skipped while the command still
  succeeded, and a grid built by older code (for example, without the
  post-starburst template) was used as is. Grids built before this change carry
  no fingerprint and are rebuilt on first use. `make-templates` now skips
  current grids (`--overwrite` rebuilds them), writes each grid atomically so a
  failed build leaves the old file in place, and reports a missing bagpipes or
  missing bagpipes stellar grids directly rather than as an `AttributeError`.
  `pyneb`, which the bagpipes fork imports but doesn't declare, is now a
  pipeline dependency. The unused observed-frame ("legacy") template generator
  is removed.
- **Golden-pixel test of the combine path.** A synthetic four-exposure scene
  goes through the per-visit outlier step and the tile drizzle and is compared
  with a stored reference (`tests/test_nircam_mosaic_golden.py`): within
  tolerance on any platform, bit-identical on the platform that wrote it.
  `scripts/mosaic_baseline.py` snapshots and compares the arrays of real
  combine runs. Both guard the move of the mosaic machinery into a package
  shared by other imaging instruments.
- **New `campfire_pipeline.imaging` package for instrument-neutral imaging
  code.** `geometry`, `manifest`, `mosaic_exp`, `bkgsub` (with
  `_bkg_kernels`), `flags`, `drizzle`, the `refcat` library and
  `align/{detect,footprint,histmatch}` move out of `nircam/` unchanged. Each
  old `campfire_pipeline.nircam.<name>` path stays importable as an alias of
  the same module object. No logic change: the golden-pixel test is
  bit-identical. The refcat CLI, `refcat/reference.py` and
  `align/{solve,apply,dva,tie,tiemap}` stay under `nircam/`.
- **`refcat query --backend ls_dr10 --ls-source bricks` reads the DR10 brick
  files instead of Data Lab.** NOIRLab Data Lab's TAP service has been
  accepting queries without running them, so `ls_dr10` queries hung. The new
  source downloads the per-brick tractor files from NERSC (through astropy's
  cache) and applies the same cuts locally; it rebuilds the A2744 catalog row
  for row. `tap` stays the default. `--ls-source bricks-dr9-north` reads
  DR9's northern (BASS/MzLS) bricks the same way, for fields north of the
  DECam footprint that DR10 does not cover (NEP); it has no i band, so use
  `--mag-band z`. `--star-snr-min` sets the S/N above which a point source
  with no proper motion is dropped as a star (default 20).
- `cfpipe version` prints the version string stamped into output headers (bare, for
  scripting).
- The `[pipeline].version` config override is removed: the stamped version always
  comes from the git tag, and a config that still sets it now fails to load with a
  message. Use `clean-version-string` (below) to relabel products from an unreleased
  commit.
- Hidden `cfpipe nirspec clean-version-string --obs X --to 1.0.5 [--apply]` rewrites
  `+dev`/`+local` `CMPFRVER` cards on spectra and line fits to a tagged release,
  keeps line fits in sync with their edited spectra (no refit) and regenerates the
  summary. `cfpipe nircam clean-version-string --field F` does the same for
  exposure and mosaic headers and mosaic manifests. Dry run unless `--apply`; 
  refuses to relabel real releases or products newer than the target. For products 
  whose reduction the unreleased changes did not affect.
  exposure and mosaic headers and mosaic manifests. Dry run unless `--apply`. A
  product can be relabeled to the release it was built from or a later one
  (`1.0.5.dev14+g…` is 1.0.4 plus 14 commits, so `--to 1.0.4` or `--to 1.0.5`),
  never to an older one; real releases are never relabeled. For products whose
  reduction the unreleased changes did not affect.
- Stage 2a no longer crashes when the stuck-shutter re-run turns a source into a
  nodata marker (every usable shutter stuck): the final `CFEXPGRP` stamping now
  rediscovers the canonicals after the re-run instead of opening the deleted file.
  Output unchanged.

## v1.0.4 — 2026-12-01

### Algorithm
- **Reference catalogs take their stars from Gaia, so they hold at any epoch.**
  A catalog extracted from a mosaic, or queried from Legacy Surveys, lists each
  star where it was at the date of that imaging; an exposure from another date
  aligned to it is pulled toward positions the stars no longer have. Three
  `cfpipe nircam refcat` commands now build catalogs by one rule
  (`nircam/refcat/motion.py::use_gaia_for_stars`): a source matched to a Gaia star
  with a proper motion takes Gaia's position, epoch and proper motion (the align
  step already moves such stars to each exposure's date); a point source without
  a proper motion is dropped, since it moves by an unknown amount; extended
  sources stay where they are listed.
  - `refcat extract`: `--stars gaia` is the new default (`--stars keep` gives the
    previous catalog). Compact means as small as the matched Gaia stars in the
    new `rhalf` column (half-light radius, arcsec). Gaia is queried unless
    `--gaia-catalog` names a table on disk. Measured on `pg004` across nine
    years: galaxies landed 25 mas from their catalog positions with the catalog
    as extracted and 4 mas with the new one.
  - `refcat query --backend ls_dr10`: `--stars gaia` is the new default. DR10
    lists the stars it takes from Gaia at their 2016.0 positions; the query now
    fetches their proper motions. Dropped: Gaia point sources without a motion,
    and `PSF` sources Gaia does not list with a signal-to-noise of 20 or more in
    the band (`star_snr_min`); fainter `PSF` sources stay, since at that depth
    they sit with the galaxies. Measured in COSMOS against COSMOS2025: Gaia stars
    moved to the date scatter 10 to 15 mas, against 35 mas at their listed
    positions.
  - New `refcat add-gaia`: the same for a catalog that already exists (a survey
    catalog, an older reference catalog), from any table file astropy reads, with
    `--size-column` naming its size column.

  Existing catalogs and the align step are unchanged: a field's alignment changes
  only when its catalog is rebuilt. `tests/test_refcat_motion.py`,
  `tests/test_refcat_query.py`, `tests/test_refcat_add_gaia.py`.
- **NIRCam: align is a phase of its own, and it ties the visits of a field
  to each other.** The phases are now process, align, combine (`run --all`
  runs all three; `cfpipe nircam align`, `run --align`). Process no longer
  aligns an align-enabled field; `jhat` fields are unchanged. One filter at a
  time, over the whole field (`--tiles` does not apply to align): (1) each
  visit is fitted to the catalog on its own, as before; (2) new, on by default
  (`[nircam.align].tie_visits`): the filter's visits are tied to each other on
  the sources they share and each takes one linear map
  (`nircam/align/tie.py`, `tiemap.py`). No visit is the reference and no
  geometry is shared between filters or modules; catalog stars enter at each
  visit's epoch (one solved proper-motion error per star, held by the
  catalog's errors); the stationary catalog rows place the field; a visit that
  shares few sources with the rest is still solved and reported as weak.
  Previously each visit was aligned to the catalog independently, so visits
  agreed where they overlap only as well as the catalog allowed: with Legacy
  Surveys, epoch-to-epoch offsets of 15 mas at the 90th percentile of 12
  arcsec cells on Abell 2744 F444W, against 3 mas with the tie and the
  centroid below. The tie is redone whenever a filter's set of exposures
  (after the skip list and reviewer exclusions), the catalog or the tie
  settings change; an exposure is rewritten only if its visit's map changed by
  more than `[nircam.align.tie].tolerance` (0.1 mas). `tie_visits = false`
  restores the previous behaviour. **Existing align-enabled fields are
  re-aligned on their next `align`**, so their exposures and mosaics change.
  Design notes: `nircam/align/DESIGN.md` sections 11 and 12.
- **NIRCam visit tie: a shift per short-wavelength detector.** On top of its
  visit's map each short-wavelength detector takes a shift of its own, solved
  in the same tie from the sources it shares with other visits
  (`[nircam.align.tie].detector_shift = "sw"`, the default; `"all"` adds the
  long-wavelength modules, `"none"` is one map per visit). One map per visit
  cannot express offsets between detectors, and on Abell 2744 those reach 9
  mas in F162M, 7 in F070W and 4 in F090W. Held out (half the sources withheld
  from the solve; visit-against-visits offsets of that half in 1-arcmin cells,
  rms per axis): F162M 4.3 to 1.4 mas, F070W 2.2 to 0.9, F090W 1.7 to 0.8,
  F115W to F210M 0.9 to 1.3 down to 0.7 to 1.0. For the long-wavelength
  filters `"all"` makes no measurable difference. The solve is staged so that
  junk cannot capture a detector, and a detector with fewer than
  `min_detector_ties` ties on shared sources takes no shift. The shifts are
  recorded in `<astrom_cats>/tie/<field>_<filter>_tie_detectors.ecsv`.
- **NIRCam visit tie: visits without dithers are tied.** A source had to be
  seen by two exposures of a visit to be used, which left a visit with one
  exposure per detector (or one per module) with no ties at all, resting on
  its own fit to the catalog: 13 of 26 F182M visits on Abell 2744. The rule
  now applies only where a detector was exposed more than once in the visit.
- **NIRCam visit tie: one object counts once per exposure.** Detections of
  an exposure within 20 mas of each other are one object (a saturated star is
  deblended into many objects whose centroids converge on one peak).
- **NIRCam: two catalogs per field, and `cfpipe nircam refcat build`.**
  `[<field>.align].absolute` (`refcat` is the older name) is the external
  catalog that places the field; `[<field>.align].reference` is an optional
  denser catalog in the same frame. Align uses the reference catalog when the
  config names one, else the absolute one; a named file that is missing is an
  error. `cfpipe nircam refcat build` makes a reference catalog from the
  field's own deepest bands (`[nircam.align.build].filters`, default F277W /
  F356W / F444W), which must already be aligned: their visits are tied jointly
  across the filters, they are drizzled with that solution one fiducial tile
  at a time, stacked with inverse-variance weights, and the extracted sources
  merged with the absolute catalog into `<field>_reference.ecsv` (Gaia stars
  keep their catalog position and proper motion; absolute rows fill in outside
  the mosaics). The build writes nothing to the exposures and copies none: its
  WCS solution and its bad-pixel and outlier flags live in scratch files. It
  is explicit, never triggered by a phase, and prints the config line that
  names the new catalog.
- **NIRCam refcat format: optional per-row position error (`pos_err`, mas).**
  The visit tie weights each stationary catalog row by it; a catalog without
  the column takes `[nircam.align.tie].sig_catalog` (60 mas, Legacy Surveys).
  A built catalog carries it per row (`[nircam.align.build].sig_extracted`,
  5 mas, for the extracted rows). A catalog row is now clipped at 2.5 times
  its error or 4 times the scatter of the rows, whichever is larger.
- **NIRCam align reuses stored detections.** The `ALGNCAT` table of an aligned
  exposure is its detection list, with a fingerprint of the pixels (process
  step stamps) and detection settings it was made from; a re-solve reuses it
  when they match. `x` / `y` are now stored as float64. Re-aligning a field
  (a new catalog, exposures added or excluded) costs the fits, not the
  detection.
- **NIRCam align: pooling over a visit (`[nircam.align].pool = "visit"`, now the default).**
  The exposures of a visit are fitted to each other on their common sources, then
  to the reference catalog as one body (`visit_fitgeom`: `rshift` / `rscale` /
  `general`), with one fit per detector shared by the visit (`visit_fine_fitgeom`,
  `"none"` to switch it off) and, with `exposure_fits`, a per-exposure fit on top.
  Falls back to the per-exposure fit for a visit of one exposure, an exposure
  that shares fewer than `tie_min_matched` sources, or a failed joint fit. Brought
  over from the `hst-feasibility` branch. The defaults are now the recipe
  validated with the visit tie on Abell 2744 LW broadbands: `pool = "visit"`,
  `visit_fitgeom = "general"`, `visit_fine_fitgeom = "none"`,
  `exposure_fits = false`. Short-wavelength filters are untested with it (one
  map per visit cannot express offsets between their eight detectors).
- **NIRCam align: fixed-window centroid (`[nircam.align].centroid_sigma`, now 1.5 by default).**
  With a value > 0 a detection's position is a windowed centroid on the science
  image with that fixed Gaussian sigma (pixels) instead of the adaptive window on
  the S/N map. On Abell 2744 LW broadbands a 1.5 px window, with the visit tie,
  took epoch-to-epoch offsets of the mosaics in 12 arcsec cells from 15 mas to
  3 mas at the 90th percentile (52% to 1% of cells above 5 mas). 0 is the
  adaptive window. Not measured on SW.
- **NIRCam align: the gross-shift stage counts distinct sources.** A bin of the
  gross offset histogram, and the tight-pair vet, count distinct reference
  sources, so a pile of detections beside one catalog source is one vote, not
  many (it could win the histogram on a sparse star catalog and leave every pool
  NOT_ALIGNED). On dense catalogs the two counts differ by a few percent and the
  solutions are the same to 0.1 mas. Brought over from `hst-feasibility`.

### Infrastructure
- **macOS: pool workers run on jemalloc when the environment has it**
  (`common/parallel.py`; conda-forge `jemalloc`, added by the installer on
  macOS). The system allocator made half of each worker's CPU time kernel
  time at 24 workers; the NIRCam `bkg` step goes from 38 s to 23 s per
  exposure. No change to outputs. `CAMPFIRE_JEMALLOC=0` turns it off.
- **NIRCam combine no longer copies the exposures.** `bad_pixel` and `outlier`
  used to work on a full copy of every exposure under `products/nircam_work/`
  (as large as the exposures themselves). They now read the canonical exposure
  and write what they add, the flags and their `CFP_BPIX` / `CFP_OUT` stamps,
  to one small flag file per exposure in the same directory
  (`<rootname>_flags.fits`, `nircam/flags.py`); the drizzle reads the exposure
  with its masks and those flags. A flag file is reset when its exposure has
  been rewritten, and a mosaic's manifest records each input's flag-file
  token. Mosaics are rebuilt once on the next combine (their manifests
  recorded the copies). Old copies under `products/nircam_work/` are not used
  any more and can be deleted.
- **The `jwst` (Image3Pipeline) outlier and resample engines are retired.**
  They needed complete files; the CAMPFIRE engines are the only ones.
  `[nircam.outlier].implementation = "jwst"` or
  `[nircam.resample].implementation = "jwst"` (the previous package default)
  is now an error; remove the key.
- **Stage 2a plotting no longer crashes on sources without a canonical file.** Sources skipped
  as nodata or all-shutters-stuck (or excluded by the grating/filter selection) were still
  handed to `plot_stage2a_results` with an empty table, tripping its "Can't plot multiple
  sources" assertion. They are now dropped from the plot inputs (stage 2a and the
  stuck-shutter detection plots in `cli.py`).

## v1.0.3 — 2026-11-23

### Algorithm
- **Stage 2a keeps the part of a split slitlet that holds the source.** Some RUBIES slitlets
  are laid out by APT as columns 170-171 at the edge of one MSA quadrant plus column 1 of the
  next: two physical slits on either side of the quadrant gap. Detached-shutter pruning
  rightly keeps only one of them, but it chose the first column group with any row carrying
  the source ID. RUBIES metafiles write the dither's source ID on every row of the slitlet,
  including the detached shutter with no position, so a source in columns 170-171 kept the
  empty column-1 shutter. It then had no shutter of its own and was skipped as all-stuck,
  with no failure reported. The group is now chosen from the rows that give the source's
  position in the shutter (finite x >= 0); the ID-only match is the fallback when no row has
  a position.
  - Additive: no existing spectrum changes; 7 RUBIES sources (22242, 129302, 147838, 30079,
    20942, 21573, 20099) get spectra again. Example: `rubies_uds_p11` 22242 is extracted
    from columns 170-171 (a 22-row 2D, source in the shutter at dither 3 only). The v0.3
    spectrum, from before pruning, spanned the whole column range (866 rows).
  - No other program on disk has a slitlet across two quadrants.

## v1.0.2 — 2026-11-23

### Algorithm
- **Which sources get a spectrum: a source at a shutter's edge is extracted, a source with
  every one of its own shutters stuck is not.** Additive (MINOR): no pixel or flux value of an
  existing spectrum changes, but the set of spectra does. Both fixes are in stage 2a.
  - A source at intra-shutter x = 0.0 (the shutter's edge, a real position on the
    continuous [0, 1] range) was never marked primary (`x > 0`), so it got no spectrum. Any
    finite x >= 0 is now a position; NaN or masked x (rows that do not hold the source) still
    is not. Example: `capers_uds_p2` source 148172 (slitlet 105, dither 3, x = 0.0) now gets a
    spectrum. This is the part that adds science output, hence Algorithm.
  - When stuck-shutter removal left the slitlet some shutters but none of the source's own
    (no `primary_source == 'Y'` row at any dither), stage 2a still ran Spec2. Spec2 then wrote
    canonicals of a neighbour's or the background's light with SRCFLUX=F, and stuck-shutter
    detection and background triage treated those canonicals as the source. Such a source is
    now handled like the all-stuck case: `<prod>_nodata` (`AllShuttersStuck`), stale
    canonicals removed, and stage 3 `--overwrite --source-ids` removes the orphaned final.
    A source with one open dither is still extracted. Example: `zenith_p3` source 20040588,
    in shutter 3 of slitlet 99 only, which is listed stuck. On its own this part would be
    Infrastructure (it changes which products exist, not their values).
- **NIRCam `apply_mask` no longer skips masks drawn after the first combine (#478).** The
  step skipped any exposure that already had `CFP_MASK`. An exposure first combined
  without a `.reg` is stamped `CFP_MASK = 'no .reg file'`, so a mask pulled from the
  portal later was never applied unless you ran with `--overwrite`, and the mosaic left
  out pixels the reviewer had masked. Nothing was reported.
  - `CFP_MASK` now records what it was built from: `<timestamp> reg=<sha256[:12]>`, a hash
    of the `.reg` file's region lines. Comment lines are left out, so the generation
    header a pull writes doesn't count as a change.
  - The step and the combine dispatcher re-run an exposure whose `.reg` appeared, changed
    or was removed since the stamp, and log why. A removed `.reg` drops `CFMASK`.
  - A changed mask also clears `CFP_SPKE`, so spike_mask recomputes the filter.
  - The rewritten canonical refreshes its work copy, and bad_pixel / outlier re-run on it.
  - Stamps written before this change (a bare timestamp) are compared with the `.reg`
    mtime instead, so upgrading doesn't re-apply every mask.
  - Algorithm, because a mosaic's pixels can change when masks that used to be skipped are
    applied. The output for a fresh run of the same inputs doesn't change.

### Infrastructure
- **`cfpipe download` fetches NIRSpec MSA and fixed-slit data by default (#259).** NIRSpec
  downloads used to fetch only `NRS_MSASPEC`, so fixed-slit exposures needed a second run
  with `--exp-type NRS_FIXEDSLIT`. Both types are now fetched by default. `--exp-type` can
  be repeated to choose specific types, and the Python API's `exp_type` accepts a list.
- **The NIRCam CRDS warm-up now fetches every reference the run will use (#700).** It used
  to look up one uncal per `(DETECTOR, READPATT, SUBARRAY)` / `(DETECTOR, FILTER, PUPIL)`,
  which missed references selected by observation date (`USEAFTER`, e.g. the newer darks)
  and the `pars-*` step parameter references, so workers downloaded them concurrently and
  one failed download aborted the whole process phase. It now asks CRDS
  (`getrecommendations`, no download) what every pending exposure uses, groups exposures
  by that exact set and downloads each distinct set once. No change to which references a
  step selects.
- **Documentation cleanup.** Comments and docstrings no longer point at removed
  design docs and handoffs; the emission-line fitter's rationale moved into the
  `linefit_stage.py` docstring. No code or output changes.
- **NIRCam align records the code that wrote each WCS (#566).** A new `ALGNVER` card
  holds the pipeline version of the align run that solved or rejected the exposure. This
  matters because `CMPFRVER` is stamped by `process`, and align is often re-run long
  after it.
  - `ALGNVER` is written on every outcome: solved, rejected, or a solve that raised.
    Like the other `ALGN*` diagnostics, it is cleared by `wcs_shift`.
  - The orchestration resolves the version once per run and hands it to every worker,
    so workers don't call git themselves. A `[pipeline].version` override applies here
    as it does to `CMPFRVER`.
  - No solution changes.
- **NIRCam masks and exclusions now come from `campfire config pull --masks` (#709).**
  Docstrings name the new command instead of the retired `campfire deploy nircam pull`.
  `exposures.json` gains an `approved` list beside `excluded`; the pipeline still reads
  only `excluded`. No code or output changes.
- **`cfpipe nircam refcat` paths follow the field.** A relative `--out` is written
  into the field's `astrom_cats/` directory (where `[<field>.align].refcat` looks),
  and relative input catalogs for `merge` / `compare` are looked up there first,
  then in the current directory. Absolute paths are unchanged.

## v1.0.1 — 2026-11-22

### Infrastructure
- **Fully stuck sources no longer leave stale products behind.** No pixel changes for a
  source that still has data, but this changes **which spectra exist**: finals built from
  exposures that are now masked are removed instead of surviving a re-run.
  - When every shutter of a source is stuck, stage 2a with `--overwrite` used to skip the
    source and keep the canonical from the earlier, unmasked run. Stages 2b and 3 then used
    that canonical as current. Stage 2a now removes the canonical and writes
    `<prod>_nodata` (`AllShuttersStuck`).
  - The same now happens when `NoDataOnDetectorError` hits a product that still had a
    canonical from an earlier run. The marker says `NoDataOnDetectorError`, as before.
  - `detect_stuck_shutters` returns `{}` on an empty files table. It used to raise
    `TypeError`, which made `detect-stuck` and stage 2a's detection exit rc=1 when every
    canonical of the selection was nodata.
  - `stage3 --overwrite --source-ids …` deletes the files of a requested source × grating
    that has nodata markers but no canonicals left: `_spec` / `_s2d` / `_x1d` / PDFs /
    zfit / lines and the per-exposure-group parts. A final with no marker behind it is
    never touched, and runs without `--overwrite` or without `--source-ids` behave as
    before. Infrastructure and not Algorithm because nothing a surviving source produces
    changes; flag it at release time if you read "which spectra exist" as Algorithm.
- **`cfpipe nirspec detect-stuck --overwrite` no longer discards hand and web entries.** It
  replaced the whole `stuck_closed_shutters.toml` with fresh detections, silently dropping
  every entry a person had written, and with `--source-ids` (or a grating filter) every entry
  of the sources it did not look at. It now refreshes only the entries tagged `# auto` of the
  sources analysed in that run (replaced, or dropped when no longer detected, including when
  nothing is detected at all); `# hand`, `# web` and untagged entries are kept, and an empty
  `12345 = []` stays a veto that keeps the detector from re-adding the source
  (`refresh_auto_entries`). New `read_stuck_shutters` returns the tagged entries with the
  values `toml.load` reads, the reader `campfire config push / pull` uses now that the list
  and its tags are carried on the config plane. The tag parser is stricter about what a
  tag is, since a mis-read tag now decides what a refresh may drop: the tag is the first
  word of the trailing comment (`# hand: auto-detect missed 2` read as `auto`), a table
  header with a trailing comment starts a new root (its entries were filed under the
  previous one), and negative source ids keep their tag (`-7 = [1]  # auto` read back as
  `hand`). A source whose files could not be measured counts as not analysed, so its
  earlier detection is kept. `write_stuck_shutters_toml` takes `quiet=True`. No change to
  science output: the same file produces the same reduction.

## v1.0.0 — 2026-11-21

### Infrastructure
- **NIRCam `apply_mask` no longer crashes on exposures that have a mask file.** The step
  called `DataModel.get_fits_wcs()`, removed in stdatamodels 6 (the jwst 3.0 stack), so
  the combine phase failed with `AttributeError: No attribute 'get_fits_wcs'` on the first
  exposure with a reviewer `.reg` file; exposures without one never reached the call. The
  WCS (used only to project sky-coordinate regions; portal masks are pixel regions) now
  comes from the exposure's SCI header.

### Algorithm
- **NIRCam `spike_mask` combine step (beta, opt-in).** New ensemble step between
  `apply_mask` and `bad_pixel`, disabled by default (`[nircam.spike_mask].enabled`), so
  existing reductions are unchanged. For each Gaia DR3 star an arm profile is scaled by the
  star's predicted in-band flux (nothing is fitted to the exposure, so off-detector stars
  are handled) and placed on every exposure at the telescope roll. Pixels whose predicted
  arm surface brightness exceeds `threshold_sigma` (0.3) times the exposure noise are spike
  pixels; one is masked only where another roll angle sees the same sky with less predicted
  spike light (where two spikes cross, the brighter is masked), so a spike is never traded
  for a hole. Recorded as a `CFSPIKE` extension + `CFP_SPKE` on the canonical exposure
  (SCI/DQ untouched) and fused into the working copy's DQ as DO_NOT_USE; the working copy
  records whether it was fused (`SPKFUSED`) so switching the step on or off refreshes it.
  Core in `nircam/spike_mask.py`.
  - *Arm profile* (`model = "measured"`, default): measured from six isolated
    G = 8.0-10.2 stars in F070W-F480M (public programs 1433, 1727, 1837, 3293, 3990, 5398,
    5893, 6882, 7814), on exposures taken through the standard process phase, so after the
    per-exposure background step (which removes the faintest wings beside an arm). Two
    measured facts set its form (`data/nircam_spike_profile_v2.fits`): along an arm, the
    axis brightness x wavelength^2 / star flux is one curve for every filter and star
    against distance / wavelength; across an arm, the cross-section as a fraction of the
    axis value is the same in every filter against the offset in arcsec (against offset /
    wavelength the filters spread apart by a factor of several). A cell is the median of
    the star-filter cross-sections sensitive enough to see it (non-detections included),
    zero where that is under 3x its uncertainty. The six segment arms are detected to ~117
    arcsec/um (slope -2.15, continued as a power law); the two strut arms to ~28 arcsec/um
    and are absent from 39 outward; the table starts 0.6 arcsec/um from the star.
    `model = "preflight"` keeps the published WebbPSF-based models (with `width_scale` /
    `width_scale_lw`), which over-predict the arms by 1.5-5x depending on filter and
    distance. Both are evaluated as per-arm tables that fall monotonically from the axis
    and with distance, so mask edges are smooth strips.
  - *Star brightness*: an SED interpolated through Gaia G, RP and the 2MASS / AllWISE
    magnitudes of the Gaia archive's cross-match; colour relations fitted to ~900 stars
    stand in where there is no match. Against aperture photometry of 1400 unsaturated
    stars the median error is within 0.06 mag with 2MASS / WISE, ~0.13 mag from Gaia alone.
  - On MACS0647: the model axis is the telescope V3 (no detector rotation). Its G = 8 star
    is one of the six profile stars and the only one constraining the arms far from a
    star, so the field is not an independent test of the profile. Checked by eye with
    every predicted spike masked in all seven filters; the predicted axis brightness of
    that star is 10-45% low (worst in F115W).
  - `mag_limit` (now AB 19) only bounds run time: whether a star's arms are masked is
    decided by the profile against `threshold_sigma`. The cached star list is reused by
    every filter of a field (a cached cone that contains the needed one).
  - *Growth and crossings*: each star's footprint is grown by `grow` (2 px) plus
    `grow_per_mag_arcsec` (0.07") for each magnitude it is brighter than `grow_ref_mag`
    (AB 18), because the measured profile is too narrow at the faint level a mosaic shows
    (MACS0647 F200W: excess ~0.7" beyond the ungrown mask for the AB 7.8 star; the slope
    rests on that star, the faint end is poorly constrained). Grown pixels are ranked by
    predicted brightness when the two angles are compared, and a pixel is compared against
    the other angle's worst value in the surrounding 3x3 cells, so where the mask hands
    over between angles a strip ~1 cell wide is left unmasked in both rather than the
    seam pixels of the mosaic being left with no exposure.
  **Beta:** coverage rule tested in one field at two roll angles; the profile comes from
  six saturated stars spanning two magnitudes, the far field from one of them; the coverage grid is held in memory (not yet
  sized for very large fields). `require_other_angle = false` masks every predicted spike
  pixel, for inspecting footprints. The G0 harness (`experiments/spike_g0_footprint`) is
  added, with `--dtheta` / `--pad-arcsec`.

### Calibration
- **`jwst` 1.20.2 -> 3.0.0, CRDS context `jwst_1481.pmap` -> `jwst_1614.pmap`.** The
  3.0.0 build context is `jwst_1584`; `jwst_1614` (2026-11-18) is adopted on top of it for
  the NIRSpec MOS F-flat redelivery below. STScI does not test contexts past 1584 with
  jwst 3.0.0: the references that change for MSA and NIRCam imaging between the two were
  checked for format (same `fflat` layout, no new reference types, `filteroffset` values
  unchanged). `jwst` and `stcal` are now pinned exactly (`jwst==3.0.0`,
  `stcal==1.21.0`): jwst 3.0.0 accepts any stcal from 1.19.1, and stcal holds the ramp-fit,
  jump and saturation numerics. Every rate changes: the ramp-fit slope no longer uses the
  Poisson variance in its weights (stcal 1.19), and saturation / snowball flagging for
  group-averaged (IRS2) data changed (stcal 1.16-1.21). For NIRSpec MOS and fixed slit
  `sflat`, `dflat`, `photom`, `pathloss` and `wavelengthrange` are the same files as under
  `jwst_1481`; `dark`, `superbias`, `mask` and `msaoper` gained new deliveries.
- **NIRSpec MOS flux calibration changes with `jwst_1614`: new F-flats for all nine
  settings** (`fflat_0193`-`0201`; gratings re-derived from white-dwarf standards, program
  6643). Flux new/old from the fast-variation tables: G140M/F100LP -5 to -9% at 1.1-1.3 um
  and ~-1% redward of 1.4 um; G140M/F070LP +3% (0.77 um) to -7% (1.2 um); G235M -1 to -2%;
  G395M +1.6% (3.2 um) to -2% (5 um); the H gratings within ~+-2-3%; PRISM within ~+-1%.
  `pars-extract1dstep_0002` (`use_source_posn = True` for MOS) is a no-op at the default
  `set_stellarity = 1.0`, where sources are already extracted at the source position.
- **Extended-wavelength calibration re-derived against `jwst_1614`, and extended to
  G140M/F070LP.** The committed `extended_jwst_nirspec_photom_0014/0015.fits` are
  re-derived (Anthony Taylor, `data/Generate_Extended_Cals.py`); the G140M correction now
  applies to the F070LP rows too, and its relresponse ends at 3.15 um (the entries beyond,
  previously `inf`, are zeroed and outside `nelem`, so jwst's photom returns NaN there
  instead of infinite flux). `EXTENDED_CALIBRATION_CONTEXT` and the guard baseline pin
  `fflat_0196` (G140M/F070LP), `fflat_0200` (G140M/F100LP) and `fflat_0193` (G235M/F170LP);
  S-flat and photom baselines are unchanged. The G235M/F170LP flat is now held from
  3.15 um (was 3.17): the new F-flats are NaN at the red edge (G235M from 3.153 um,
  G140M/F100LP from 1.884 um, G140M/F070LP from 1.261 um).
- **`extend_g140m_g235m` covers G140M/F070LP** (Algorithm). The live extension
  (`nirspec/extended_wavelength.py`) is a port of the script's construction, kept nearly
  verbatim and checked byte-identical against it on the `jwst_1614` references for all six
  detector / filter configs: F100LP / F170LP flats continued on a 1 nm grid with the value
  nearest the hold wavelength held (an S-flat table's zero padding dropped, its *last*
  plane moved to 5.3 um; the live code used to write `FLAT_05` on the 12-plane S-flats);
  G140M/F070LP flats with the extended F100LP flats (same quadrant / detector) stitched on
  and the seam smoothed (non-finite samples dropped first, so the F070LP F-flat's NaN tail
  from 1.261 um cannot blank the seam window). A held sample that is NaN now raises
  instead of blanking the extension. The guard also checks the F100LP flats behind an F070LP reduction. Cached
  extended files are named `extended_v2_*` (a stitched flat also carries its source's
  version), so files built by the previous construction are never reused.
- **NIRCam under `jwst_1614`:** full-frame `superbias` redelivered for all ten detectors,
  `photom` for NRCA2 / NRCA4 (not yet quantified), new `mask` files for data after
  2026-09-29.
- **NIRCam flux calibration changes with `jwst_1584`.** The imaging `photom` references
  were redelivered for every detector: e.g. F444W -2.7% (module A) / -1.6% (B), F200W
  -1.9% (NRCA1), F115W -1.2% (NRCA1), F356W +0.5%. Flats and distortion are unchanged;
  darks, superbias and masks gained new deliveries. Mosaics and photometry move accordingly.
- **NIRCam persistence follows the new stack.** jwst 3.0 replaced its in-ramp trap-model
  persistence step (which CAMPFIRE ran with `flag_pers_cutoff = 40`) by one that flags the
  groups following a saturation. Detector1 now runs that step
  (`[nircam.detector1].in_ramp_persistence`, `persistence_dnu = True`): it acts within an
  exposure, so only multi-integration exposures change; a single integration merely gains
  the PERSISTENCE bit on pixels that are already SATURATED. Cross-exposure flagging stays
  with `snowblind`, now 1.4.1: saturation is read from the rate DQ (identical to the
  jump-product mask under stcal 1.21) rather than from `_jump.fits`, the window runs from
  the end of the saturated exposure to the middle of the later one, and its length is
  snowblind's measured per-detector time (`[nircam.persistence].time = "packaged"`: 2238 s
  for NRCA1 up to 12602 s for NRCB4; was a flat 2500 s). Both steps use the same time. On
  432 NEP F444W exposures the longer window adds ~25% more flags on NRCALONG and none on
  NRCBLONG (about 0.01% of pixels either way). The `_jump.fits` sidecar is still written,
  for the jackknife step; the persistence step no longer needs it and only removes it.
- **`drizzle` 2.1 -> 3.0.0 and `snowblind` 0.2.1 -> 1.4.1, both pinned.** drizzle is
  bit-identical for the square kernel; jwst outlier detection + resample on three NEP F444W
  exposures agree with 1.20.2 on ~21,000 outlier flags per exposure (4 dropped, 19-44
  added) and the mosaic differs only at those pixels (0.09%).

### Infrastructure
- **Datamodel calls updated for `stdatamodels` 6.** `memmap=` is no longer passed to
  datamodel constructors (it has been ignored since stdatamodels 4 and is now a
  `TypeError`), and HISTORY entries are written with `model.add_history_entry(...)` in place
  of the deprecated `model.history.append(...)`. No change to outputs.

### Algorithm
- **Stage 1 background mask follows the fixed slits' traces instead of blanking a band
  of rows.** `subtract_background_from_rate_file` used to exclude detector rows 924-1124
  wholesale. Those rows therefore got no row 1/f correction and only an extrapolated
  per-quarter picture-frame fit, which left row-to-row residuals of ~0.1 sigma there.
  `mask_slits` now masks each of the five fixed slits by its own footprint, through the
  same WCS path and `[nirspec.stage1.override_wavelength_range]` extension as the MSA
  slitlets (grown by `FIXED_SLIT_MASK_GROW_PX` = 3 px), and the rest of the band is used
  as background. Measured on ZENITH PRISM first exposures: band row residual 0.09-0.11 ->
  0.015-0.02 sigma; background elsewhere on the detector changes by ~0.02 sigma rms.
  Changes rate pixel values (MINOR).
- **In-ramp `clean_flicker_noise` is masked with CAMPFIRE's own trace mask.** Stage 1 now
  builds the `mask_slits` mask from the uncal's metadata before `Detector1Pipeline` runs and
  passes it to the step as `user_mask`, in place of the step's own nominal-range
  `mask_science_regions` mask; if the mask cannot be built the step masks for itself as
  before. The step's `fit_method`, `background_method` and `n_sigma` are passed explicitly
  (`[nirspec.stage1].flicker_*`), so the values CRDS delivers from `jwst_1584` on cannot
  change them unnoticed; `flicker_n_sigma` adopts the CRDS value, 1.5 (was the step default,
  2.0). The stock `picture_frame` step (jwst >= 2.0) is skipped explicitly: the picture frame
  stays with the rate-level pass. Measured on ZENITH PRISM: background and faint-trace pixels
  are unchanged (~0.1% of the pixel noise); trace pixels brighter than ~0.2 DN/s move by
  0.02-0.03 sigma rms. Changes rate pixel values (MINOR).
- **Stage 1 recovers when `clean_flicker_noise` reports FAILED (#681 under jwst 3.0).** jwst
  3.0 no longer raises `NoDataOnDetectorError` out of the step; it marks itself FAILED and
  returns the ramp uncorrected. Stage 1 now reads `S_CLNFNS` from the rate and reruns
  without the science mask, as it already did for the exception on older jwst.
- **`override_wavelength_range` gains a PRISM default, `[0.50, 5.6]`.** PRISM light
  reaches ~30 px (blue) and ~40 px (red) past the nominal 0.6-5.3 um footprint; the
  background mask now covers it, for MSA slitlets and fixed slits alike. Changes rate
  pixel values (MINOR).

### Infrastructure
- **Hints name the new `campfire pull spec` syntax.** `cfpipe nirspec linefit`'s
  "no inspected redshifts" messages and the redshift-reference docs now say
  `campfire pull spec --obs <obs>` (the campfire client 0.8.0 takes a modality
  first). Text only; no output changes.
- **Mosaic background subtraction runs on the coverage and updates the guard
  incrementally.** `SubtractBackground.compute` works on the bounding box of the
  tile's coverage, padded by 12 of the largest mesh boxes and aligned so every
  Background2D grid and the ring-median block grid land where they do on the full
  image (the ring-median zoom still runs at the full image's extent, since its
  corner-aligned sampling depends on the image size), and pastes the result back.
  The negativity guard's trough pass smooths the weight once per scale and, each
  iteration, recomputes the smoothed residual only around the gated pixels, bit for
  bit the from-scratch loop; `Background2D.background` (re-interpolated by photutils
  on every access) is evaluated once. The heavy kernels run on `--processes` threads
  (`nircam/_bkg_kernels.py`: gaussian / median filters, dilations, spline zoom, robust
  statistics, segmentation, and the photutils mesh median filter vectorized instead of
  one Python callback per cell), each the single-threaded library result bit for bit.
  NEXUS f444w tile E: 19.3 → 2.6 min at `-p 12` (10.4 min on one thread), peak RSS
  79 → 43 GB, SRCMASK identical, 42 pixels differing by ≤ 5e-10. No pixel setting
  changed, so tiles are not marked stale; `crop_to_coverage = false` restores the
  full-image path.
- **`--grating` / `--filter` on the NIRSpec reduction commands (#446).** `cfpipe nirspec
  run`, `stage1`, `stage2a`, `stage2b`, `stage3`, `zfit`, `linefit` and `detect-stuck` can be
  restricted to one or more grating/filter settings of an observation (case-insensitive,
  OR within a flag, AND across the two, combinable with `--source-ids`). The selection
  lives on the `Observation` (`select_modes`) and filters `rate_files`, the raw uncals and
  `discover_files` by their `GRATING` / `FILTER` headers, so the stuck-shutter re-run and
  the mask checks inside stage 2a follow it too; zfit and linefit filter on the product
  name. A selection matching nothing present is a usage error naming what is there; the
  summary still covers every product. `fit_redshifts` resolves each grating's spectra
  (after `--grating` / `--filter`) before any template work and skips gratings left with
  none, so a selected setting never loads, or fails on, an excluded grating's template
  grid. Outputs for a given setting are unchanged.
- **Summary redshift consensus keeps both filters of a grating (#683).** `cfpipe nirspec
  summary` keyed its per-source zfit inputs by grating, so a source observed in G140M/F070LP
  and G140M/F100LP fed only the last one read into `redshift_best`. They are now keyed by
  grating + filter (PRISM unchanged). Pixel and flux values are untouched; `redshift_best`
  can move only for sources with two filters of one grating (rare; filed as Infrastructure,
  arguably Algorithm).
- **Catalog table names in docstrings.** `linefit` docstrings and the README now name the
  portal tables `line_fits` and `lines` (renamed from `spectrum_line_fits` / `spectrum_lines`
  in Catalog Read Model phase 2b, and `lines` rows the source of truth since 2c); no code change.
- **Tests run in CI.** `.github/workflows/python.yml` runs `pipeline/tests` on PRs that
  touch `pipeline/` or `layout/` (informational until its CI runtime is known) and the
  layout golden fixture on every client change; `[tool.pytest.ini_options] testpaths =
  ["tests"]` so a bare `pytest` no longer collects `experiments/` and `scripts/`.
- **`cfpipe download` finds files through MAST's CAOM TAP service by default.** One
  ADQL query returns every uncal (and NIRSpec MSA) file of a program or observation,
  with its URI, size, md5 and the detector's own `EXP_TYPE` / `FILTER` / `PUPIL`, in
  seconds. The JWST Search API's `/search` + batched `/list_products` took 53 s and
  then timed out at 600 s for program 9263 obs 1. Files are downloaded from MAST's
  `Download/file` endpoint (first byte in 0.1 s vs ~30 s from `/retrieve_product`).
  Each NIRCam detector's filter now comes from its own keywords, and exposures of
  another `EXP_TYPE` (e.g. WFSS grism detectors in a fileset that also has imaging)
  are no longer downloaded and then purged. `--backend search` keeps the old path;
  `--target` cone searches always use it.

### Algorithm
- **NIRCam per-exposure background: deeper source mask, less growth.**
  `[nircam.bkg.mask]` defaults change from `tier_nsigma = 1.5` to `0.5` in every tier and
  `tier_dilate_size` from `[33, 25, 21, 19]` to `[17, 13, 11, 9]`. The 1.5-sigma mask left
  the faint outskirts of sources and of diffraction spikes in the background fit, which
  over-subtracted beside them (negative troughs along spikes on MACS0647); detecting
  deeper covers them where growing the mask did not. Changes pixel values of every
  exposure reprocessed from the `bkg` step. Chosen by eye on per-exposure masks and test
  mosaics of one field (MACS0647, F200W and F277W); not yet checked on a blank field. The
  mosaic-level mask settings in `[nircam.resample]` are unchanged. To keep the previous
  behaviour set the two lists back in `[nircam.bkg.mask]` or per field.
- **A post-starburst continuum template for redshift fitting.** Galaxies with a strong Balmer
  break and blue rest-optical colours (a faint, red rest-UV and an unreddened optical/NIR) had
  no continuum template that matched them, so the fitter reproduced the break with emission
  lines, often at the wrong redshift (z ≈ 0.6–1.8 for galaxies at z ≈ 2.3–4). The sfhz grid
  gains a 17th continuum template, `psb_tq0.03_av0.5_steep`: constant star formation for 50 Myr
  that stopped 30 Myr ago, half-solar metallicity, Salim attenuation with Av = 0.5 and
  δ = −1.0, the same in every z-bin (clipped to the age of the universe) and never scaled by
  `boost_av`. `make_sfhz_template_grid` takes such truncated-SFH entries in
  `_SFHZ_CONTINUUM_PARAMS` (`sfh: 'truncated'`). The template pickles must be regenerated
  (`cfpipe nirspec make-templates`). On 719 PRISM spectra of quality ≥ 3 objects in six
  observations, correct auto-redshifts (|Δz|/(1+z) < 0.05) go from 679 to 691 (15 fixed, 3
  broken, all three at S/N ≤ 11 with Δχ² < 7 between the peaks); with Hα masked at the
  inspected redshift, from 629 to 658.
- **The redshift fitter no longer has a HeI λ5876 template.** The `HeI5876` emission-line
  template carried the line alone, so NNLS could put a faint noise feature at any redshift
  down as HeI with nothing else predicted, and many spectra were fit that way. The template is
  removed from `EMISSION_LINES`. In bright emitters, HeI's flux (a few percent of Hα) is now
  left in the residual instead of being modeled. Rerunning `cfpipe nirspec zfit` can change
  `ZBEST` / `ZQUAL` for spectra whose best fit leaned on HeI. No template pickle needs
  rebuilding: the line templates are built from `EMISSION_LINES` at fit time. `linefit` still
  measures HeI λ5876.
- **NIRCam exposure maps are on one grid per field.** The canonical maps of `cfpipe nircam
  expmap` used a grid centered on the footprints of the filters of one run, so a run of some
  filters put its maps on a different grid from the field's other maps. The grid is now the
  field's: a north-up TAN projection with the field's `tangent_point` at a pixel center,
  windowed to enclose the calibrated exposures of every filter of the field on the machine.
  Maps of any filter from any run are on the same pixels. A map on disk is reused only when
  its grid, its number of exposures and their summed time are the current ones (it was reused
  whenever the file existed), and `<field>_layout.json` records the grid. A field's maps move
  onto the new lattice the next time they are built (by less than one 0.5" pixel; on macs0647
  the coverage area is 16.5192 arcmin² against 16.5189 before). The `uncal` quick-look keeps
  the per-run grid. No mosaic or exposure pixel changes.
- **`align`: the gross shift is refined before it is vetted, so a correct one is no
  longer declined for the histogram's bin error.** The gross-shift guard
  (`gross_min_keep_frac`) counts tight 1-NN pairs (2.5 px: 0.078" SW / 0.157" LW) before
  and after the candidate shift, but the raw histogram proposal is only good to
  ~0.1-0.25" (it snaps to a 0.25" bin centre), so a CORRECT shift kept almost none and
  passed only through the `n_before == 0` bypass. One coincidental tight pair at the input
  WCS closed it: the shift was declined, the fallback around the input WCS cannot reach
  past `d2d_max` (1.5"), and a pool with a larger pointing error rejected to NOT_ALIGNED.
  On an SW fixture with a 1.8" offset and one chance pair, the raw proposal matched 0 of
  60 sources; refined, 60 of 60. The proposal is now moved to the median 1-NN offset inside
  its own +-2-bin peak (`histmatch._refine_gross_shift`) and that is what the guard vets.
  The window cannot leave the chosen peak, so a false peak is still declined (synthetic
  mis-lock sweep: 355 / 800 false peaks adopted before and after). Expected effects on real
  data, **not yet re-measured** on the pools the guard was validated against (EGS
  F470N/F460M, COSMOS `jw06368013001_09201_00003`, EGS `jw06368060001`): pools with a
  >1.5" pointing error that were NOT_ALIGNED can now solve; `ALGNGKR` rises towards 1 on
  clean pools (median 0.119 over 1,624 EGS F115W pools before), where adopting rather than
  declining the prior was a measured no-op. Also: a rejected exposure's header now carries
  that attempt's own scalar diagnostics (`ALGNGTB` / `ALGNGTA` / `ALGNGKR`, the detection
  and refcat counts) instead of `UNDEF`, and coarse pass 0's gross-stage numbers are kept
  when that pass fails, so a declined shift is visible from the header. Fixes the 7
  `test_align_apply.py` failures the pipeline CI job has shown since it was added.
- **Stage 1 finishes an exposure with no open shutter on the detector (#681).** `jwst`
  raises `NoDataOnDetectorError` when nothing projects onto a detector (e.g. NRS2 of
  `jw01747017001_03101`). `clean_flicker_noise` with `mask_science_regions = true` hit
  it and no rate file was written, which then broke stage 2a; the background-subtraction
  reference pre-fetch and slit mask hit it again. Detector1 is now re-run for that
  exposure with `mask_science_regions = false` (there are no source traces to mask),
  the pre-fetch carries on, and the background fit masks the failed-open shutters only
  (their WCS reference files are resolved from CRDS directly, since `assign_wcs` records none).
  Adds rate files for exposures that used to fail; every other exposure is unchanged.
  Stage 2a already skipped such a detector.
- **A catalog source with MSA ID 0 is now reduced (#568).** Stage 2 skipped every
  `source_id <= 0`, so a genuine source 0 (PID 2750's `2750_0`) was never extracted.
  ID 0 is also the metafile's value for empty background shutters, so it now counts as
  a source only on `background == 'N'` rows (`metafile._source_rows`): source 0 gets a
  one-slitlet metafile, and observations without one gain no spurious source 0. Adds
  new products; other sources' per-source metafiles are unchanged (checked on
  `jw02750002001_01_msa.fits` and `jw01345062001_01_msa.fits`).
- **Products record which nods were subtracted as background.** Stage 2b stamps each
  canonical spectrum-exposure with `BKGNODS` (the nod numbers subtracted, or `excluded`)
  and `BKGOVR` (whether a nodded-background override chose them), cleared again by
  `restore_pre_bkgsub`; stage 3 copies them into the `_spec.fits` `EXPOSURES` table as
  `bkg_nods` / `bkg_override` (`N/A` for canonicals from before this change). Additive
  output columns; no pixel values change. Motivated by a pull that wiped the local
  override files: the products carried no record of which overrides had been applied.
- **`resample` now writes a per-tile exposure map, `<mosaic>_exp.fits`, next to
  the split `_sci/_err/_wht`.** It is the full-resolution, per-tile member of the
  `exp` family; the field-wide `expmap_<field>_<filter>.fits` is the coarse member.
  The first image, `EXPTIME`, is the summed `XPOSURE` in seconds, the same quantity
  as the field expmap. The second, `NEXP`, is the number of contributing inputs, an
  int16 that catalog noise models stratify on. Both cover exactly the pixels where
  an input put non-zero drizzle weight: chip gaps and masks are exact, and both
  are 0 wherever SCI is NaN. The field expmap stacks S_REGION footprints instead,
  so the two agree in units but not in masking. The file is an empty primary plus
  two GZIP_2 images on the SCI WCS (EXPTIME stored losslessly), a few MB per tile,
  with `EXPSRC` / `NINPUTS` / `NUSED` cards. The i2d carries the same two
  extensions, and deploy ships `_exp.fits` as mosaic extension `exp`.
  - The campfire backend counts both planes while drizzling, from the weight
    change each input makes inside its bbox. It costs two planes instead of
    `ceil(n/32)` int32 planes, so it is produced with `write_context = false`
    too. It matches the context cube except where an input's weight on a pixel
    is below float32 resolution of the running weight sum: that contribution
    changes neither WHT nor SCI, so it is not counted, while cdriz still sets
    its context bit. On a real COSMOS A1 f444w sub-tile this was 14 of 2.25M
    pixels, one input lower each.
  - The jwst backend derives both from its CON, weighting each bit by its
    `HDRTAB` row's `XPOSURE`.
  - `cfpipe nircam mosaic-exp --field F` backfills existing mosaics without
    touching them. It uses the i2d / `_aux` CON + HDRTAB when CON is real, and
    otherwise the detector footprints of the manifest inputs (`EXPSRC =
    footprint`, which ignores per-pixel masks inside a detector).
  - Additive only: no existing pixel, extension or file name changes.
- **`align`: the coarse gross-shift histogram now bins at 0.25", not 0.5".** At
  0.5" a genuine arcsec-scale pointing error is smeared across the same cell
  scale as the random-coincidence floor, so the true peak has no contrast to win
  with and the `argmax` can land anywhere inside `coarse_searchrad`. Found on
  EGS visit `jw06368060001`, which carries a 1.37" pointing error confirmed
  independently in both channels: at 0.5" the coarse solve returned **69.38"**
  (SW, 0/8 detectors accepted) and 0.63"/0.81" (LW, 0/2 accepted); at 0.25" all
  three pools recover the true 1.37-1.92" and accept 8/8 and 2/2. Healthy pools
  are **bit-identical** at 0.5 / 0.25 / 0.10 / 0.05 - same `n_matched`, same
  coarse shift, same astrometry - so the change acts only where the coarser bin
  was already failing. Memory is bounded by `(2*searchrad/bin)^2` floats
  (320 kB at the 70" default).

  What the finer bin does *not* do is systematically lift the
  `gross_min_keep_frac` keep ratio on real data. Measured over the 1,624 EGS
  F115W pools re-solved at 0.25": median `ALGNGKR` 0.119, with 1,368 pools still
  declining the prior and 256 keeping it. That is the expected behaviour - a
  proposal that is *correct* to within a bin still displaces tight pairs, and
  declining costs only a redundant translation prior - but it means the guard
  keeps firing on clean pools, not only on harmful shifts. (The synthetic
  fixture in `test_align_histmatch.py` does go 0.01 -> 0.997 at the finer bin;
  that fixture is far cleaner than real sky and its ratio does not generalize.)
- **`align`: the coarse gross shift must now earn its keep
  (`gross_min_keep_frac`, default 0.8).** The gross-translation stage
  (`histmatch._gross_shift`) picks the tallest bin of a 2-D pairwise-offset
  histogram over `coarse_searchrad` and, until now, that peak was adopted with
  no check of any kind. It is an argmax over a huge search volume whose risk
  grows as the fraction of true counterparts falls, and **nothing downstream
  could catch a wrong pick**: the 1-NN re-pairing happens at the shifted
  positions, `d2d_max` confines the survivors to the false offset, and the
  fit's `rmse` is measured on those same pairs, so a WCS tens of arcsec wrong
  reports convergence. On EGS F470N — ~26 true refcat counterparts per detector
  against several hundred detections — every pool locked onto a
  clustering-scale peak and was dragged 6.0-62.9" off a raw WCS that was
  already good to 24.8 mas, reporting `rmse` 0.0-0.2"; only the
  `max_residual_arcsec` backstop caught it, at the cost of the whole filter.
  The candidate shift is now vetted on the one thing the stage exists to do —
  make the true counterpart *be* the nearest neighbour: image sources with a
  reference inside the consensus rough-cut radius (2.5 px, ~0.157" LW /
  0.078" SW) are counted with and without it, and the shift is adopted only if
  it retains `gross_min_keep_frac` of them. The test is relative, so there is
  no per-filter value to set or to forget to restore. Validated read-only on
  real pools: all 10 F470N pools and all 6 F460M pools (F460M was mis-locking
  too — it is **not** the known-good band it was taken for) go from *every
  detector NOT_ALIGNED* to *every detector accepted*, landing at 8.5-20.4 mas
  against a 11.9-38.3 mas raw WCS; the COSMOS acquisition failure
  (`jw06368013001_09201_00003`) still recovers its 44.7" bit-for-bit; and two
  clean COSMOS pools are unchanged to the milliarcsecond. `coarse_searchrad`
  stays 70" and `max_residual_arcsec` stays 0.1". Declining costs only
  a redundant translation prior — the matcher falls back to its
  `searchrad=None` path, the one every iterate pass already runs. The ratio is
  recorded per pool (`gross_keep_ratio`) and stamped as `ALGNGKR` (with
  `ALGNGTB` / `ALGNGTA`), so a silently mis-locked exposure is a header grep
  rather than a re-reduction. `gross_min_keep_frac = 0` restores the previous
  behaviour for A/B work.
- **`linefit`: doublet totals and honest blend centres (`LFITVER` 2).** Close
  doublets with a free ratio (NV, CIV, OIII], CIII], MgII, [OII], [SII];
  `linelist.DOUBLETS`) are now also reported as a *total* under the doublet's
  own catalog name (`CIII1908`, `OII3727`, `SII6725`, ...; `component =
  'doublet'`): the covariance-propagated sum of the two components where the
  grating resolves them (new flag `resolved` = 2048), the single blended
  measurement where it does not — so a catalog selection on the total means
  the same thing in every grating, while the components keep their own rows.
  A member absorbed by a line outside the doublet leaves the total `blended`
  with `blend_into` naming the carrier. Unresolved blends are now modelled at
  the `Line.weight`-averaged wavelength of the pair instead of the primary's
  rest wavelength (negligible for Hα+[NII], honest for [OII]). Every existing
  `_lines.fits` refits on the next run (version change); no other fluxes change.
- **New product: emission-line fluxes at the inspected redshift** (`cfpipe nirspec
  linefit`, docs/design-emission-line-fitting.md). Reads the portal's inspected
  redshifts from `reference/nirspec/<obs>/redshifts.toml` (materialized by
  `campfire pull`; writer + reader in `nirspec/redshift_reference.py`) and fits
  every `*_spec.fits` whose object meets `[nirspec.line_fitting].min_quality`
  (default 3 = probable) — never at the auto redshift unless `--allow-auto`,
  which stamps `ZSRC=auto`. Model (`nirspec/linefit.py`): pixel-integrated
  Gaussians per line complex on a local polynomial continuum, LSF from the
  grating R-curve × the same `f_LSF_<grating>` as `zfit`, tied doublet ratios
  ([OIII], [NII], [OI]), unresolvable pairs reported as one blend, two-pass
  kinematics (free per anchor complex, then fixed global `dv`/`σ_v` for faint
  lines), optional broad component on permitted lines by Δχ², Jacobian errors.
  Line catalog in `nirspec/linelist.py` (43 vacuum rest wavelengths). Output
  `<base>_lines.fits` (LINES / MODEL / COMPLEXES + provenance header incl.
  `LFITVER`, `SPECHASH`, `OBJVER`) and a per-spectrum QA PDF; products are
  refit only when their inputs change. New config section
  `[nirspec.line_fitting]`, `cfpipe nirspec run --linefit` (deliberately not
  part of `--all`), layout kinds `nirspec_lines` / `nirspec_redshifts`.
- **Fixed a SEP `theta` round-trip that could abort source detection for an
  entire align pool.** `sep.extract` emits `theta` as float32 while
  `sep.sum_ellipse` validates `|theta| <= pi/2` in float64 — and
  `float32(pi/2) = 1.5707964` falls *outside* that interval. A perfectly
  vertical source therefore round-trips out of `extract` and straight into
  `Exception: invalid aperture parameters`, killing detection for the whole
  detector; because align solves per pool, every detector in the pool is then
  stamped `NOT_ALIGNED` and quarantined from the mosaic. The pre-existing guard
  (`theta[theta > pi/2] -= pi`) only ever covered the positive side, so the
  `-pi/2` case survived to the aperture call. `edge` does not protect against
  it either — that cut is applied to the returned catalogue, after photometry.
  Observed on pg004 f444w: one 51-px edge sliver at x=2043 cost a whole dither
  (2 of 8 LW detectors). Latent and data-dependent — any pixel-level change can
  nudge a sliver onto the boundary. Categorized **Algorithm** rather than
  Infrastructure because it changes scientific output: exposures that were
  silently quarantined now contribute to their mosaics.

### Infrastructure
- **Layout goldens: foreign roots, sibling round-trips, compressed keys.** `pipeline/tests/test_layout.py` pins the key contract against three new golden sections (`foreign_root_keys`, `sibling_roundtrips`, `compressed_keys`) shared with the TypeScript mirror, whose `PRODUCTS` table is now generated from `products.py` (`scripts/sync_layout_products.py`; CI fails on drift). No pipeline output changes.
- **Science-content hash (P0b).** New `campfire_pipeline.metadata.science_hash`:
  sha256 over every HDU's data block plus the header minus the volatile cards
  (`CMPFRTIM`, `CMPFRDR`, `DATE`, `CHECKSUM`, `DATASUM`), version 1, with golden tests.
  The summary reader emits it as `science_hash` beside `file_hash` and the
  observation summary ECSV gains a `science_hash` column after `file_hash` (what
  `campfire deploy` writes to `spectra.science_hash`); `cfpipe nirspec
  linefit` writes it as `SCIHASH` and refits on it (older products without the card
  keep comparing `SPECHASH`), so a rerun that only rewrites `CMPFRTIM` no longer
  triggers a refit. A value-less header card hashes to a fixed token, so the hash
  is the same in every process. No pixel or flux value changes.
- **`[nircam.resample].write_context` — opt out of the drizzle context cube.**
  `CON` is one int32 plane per 32 inputs at FULL tile size, held in RAM for
  the whole drizzle: COSMOS f200w `primer` (1.15 Gpix, 3,903 inputs after
  JELS) needs 122 planes = 521 GiB and OOMs on every 512 GB node, against
  ~18 GiB for the SCI/WHT/variance accumulators. Nothing in the pipeline reads
  `CON` (`split_extensions` emits sci/err/wht/srcmask only; bkgsub does not
  touch it), so with `write_context = false` the science drizzle runs with
  `disable_ctx=True` (the variance drizzle's existing path), the cube is never
  allocated, and the i2d carries a 1x1x1 `CON` placeholder stamped
  `CFNOCTX = T` in the primary header so it is distinguishable from an empty
  context. campfire backend only; not in the manifest config hash, so flipping
  it never marks tiles stale. Default `true`: existing products unchanged.
  Cherry-picked from the unmerged PR #487 (8555c823, e07002fc) without the
  tile scheduler.
- `cfpipe nirspec linefit` no longer requires `observations.toml`: its inputs
  (products, `redshifts.toml`) sit at layout-derived paths, so the stage now
  resolves the observation from its name alone and uses the TOML only when
  present (for `[<obs>.line_fitting]` overrides). A laptop that has run
  `campfire pull --obs X` can fit without `campfire config pull`.

## v0.6.0 — 2026-08-18

### Calibration
- **`[nircam.bkg.bkg2d]` mesh retuned to `box_size = 32` / `filter_size = 3`
  (was 64 / 5) — removes common-mode row banding that was costing mosaic
  depth.** Delivered SW exposures carried coherent horizontal banding at ~128-row
  scales: row-median rms 1.76x the pure-noise expectation (median over 6 COSMOS
  f150w frames, worst frame 2.42x), correlated across all four amps (pairwise
  0.80-0.90) and coherent out past 600 rows. Because it differs between
  exposures, stacking un-sky-matched frames adds variance that never averages
  down, so the loss is in mosaic DEPTH; the mosaic-level bkgsub removing the
  mean structure afterwards cannot recover it. Root cause: `filter_size` is a
  median filter over the LOW-RESOLUTION MESH in units of MESH CELLS, so 5 x 64 px
  gave a ~320 px (~10") footprint — far too coarse for ~4" structure — while the
  fit-only conditioning detrend (96 rows, `filter_size = [1, 5]`, i.e. full row
  resolution) *can* represent it, absorbs it into a model that is never
  subtracted, and leaves the amp-row GP nothing to fit. This is the trade
  already documented under `[nircam.bkg.detrend]` ("common-mode row structure at
  ~50-150 rows may be conditioned away and underfit by h"), now measured on real
  data. Retuning the applied mesh takes banding to 0.57x noise (a 10x drop in
  coherence, 0.258 -> 0.023) at unchanged pixel sigma (0.998 of production) and
  aperture-flux changes of +0.24% compact / -0.05% intermediate / -0.01% large.
  Validated by five arms re-run from uncal through the real pipeline on 6 frames
  spanning the banding distribution, with a deliberately-too-coarse 256/5
  control that confirms the metrics move in the physically correct direction.
  Known cost: DIFFRACTION-SPIKE FLUX. The finer mesh removes ~1% of the flux in
  a bright star's diffraction spike (-1.03% over 4,832 px; verified as a spike by
  radial alignment — two segments 1,530 and 1,745 px from the star, major axes
  9.0 and 7.9 deg from the star-centroid position angle, sharing PA -29.3 deg).
  This is REAL PSF FLUX, not contamination, so it is relevant to PSF modelling
  and to bright-star photometry in large apertures. Compact sources in the same
  frame change by -0.03% and the intermediate (-0.05%) / large (-0.01%) bins are
  flat, so the loss is confined to the extended PSF, not to source photometry
  generally. Measured on one star in one frame. Expect all NIRCam
  exposures to need reprocessing from uncal to pick this up (`bkg` is
  SCI-mutating and has no backup, so `reset --from bkg` is refused).
- **New NIRCam `jackknife` step: re-zeros jump-segmented ramp fits against the
  exposure's frame-common ramp curvature** (`[nircam.jackknife]`, enabled by
  default; runs between `detector1` and `persistence`). The mean calibrated
  ramp retains a frame-wide, exposure-dependent nonlinearity in time
  (surviving superbias/refpix/linearity/dark; e.g. jw01345064001_07201_00002
  NRCA1 clean-sky group diffs +8.2, −2.7, +9.9, +7.2, +7.8, +8.7, +7.6, +8.5
  DN/group), so pixels whose jump/snowball flags change their ramp-fit segment
  pattern read a different zero-point than their full-ramp neighbours:
  coherent ±10–25%-of-sky disks at snowball footprints (the SNR-preview
  "circles", both light and dark polarities depending on event timing) and an
  incoherent ~−0.16 DN/group CR speckle. The step measures each observed flag
  pattern's offset per exposure by re-flagging clean pixels and rerunning the
  production `RampFitStep` once (~+10 s, +0.95 GB per worker), then subtracts
  it (per amp × detector-half zone, frame-global fallback). Measured on the
  reference exposure: single-jump bias table flattens (+1.30 → +0.06, −0.81 →
  −0.20 DN/group), worst snowball circle deficits −1.09 → −0.27 and −1.13 →
  −0.19 DN/group (~70–80% suppression; the residual is jump-*selection* bias
  plus an amplitude-proportional charge deficit on event cores, both outside
  a zero-point model's reach). Curvature amplitude varies ~9× between
  consecutive exposures of one detector, so the calibration is strictly
  per-exposure; benign exposures measure ≈0 and are unharmed. Pixels carrying
  SAT/DO_NOT_USE group flags are excluded (different segment semantics; owned
  by downstream masking), NINTS>1 / NGROUPS∉[4,16] / legacy exposures without
  the `_jump.fits` sidecar are sentinel-stamped `skipped`, and `persistence`
  now retains the sidecar for exposures the enabled step hasn't stamped yet.
  Provenance: `CFP_JACK` summary card + full δ table with per-cell errors and
  a split-half null diagnostic in `<rootname>_jackknife.json`. Expect small
  downstream shifts in `var_factor` and `meta.background.level` on
  reprocessed exposures — a consequence of the corrected flagged-pixel
  zero-points, not a regression. Already-reduced trees need a detector1
  re-reduction (`reset --uncal`) to gain the correction; `reset --from`
  refuses to cross the step (SCI-mutating). Readout-pattern generality
  validated on public NRCA1 exposures: DEEP8/NGROUPS=7 (JADES
  jw01180016001, mild curvature — single-jump bias rms 0.174 → 0.085
  DN/group) and SHALLOW4/NGROUPS=5 (COSMOS-Web jw01727167001, near-linear
  ramp — deltas correctly ≈0, no harm, 100% coverage). The SHALLOW4 run
  exposed a separate, pre-existing effect outside this step's scope: on
  5-group ramps the jump-detection *selection* bias reaches −1 to −2.6
  DN/group on single-jump-flagged sky pixels (incoherent speckle, not
  circles); tracked as follow-up work on the jump thresholds for short
  ramps.
- **The NMF wisp source mask is now iterated (`[nircam.wisp].mask_iterations
  = 5`), so a bright wisp can no longer mask its own fit region.** The mask was
  built once, from the frame that still contained the wisp, so
  `detect_sources(nsigma=3, dilate=8)` treated the wisp itself as a source and
  removed the very pixels the amplitude solve scores. The bias scales with wisp
  brightness and is self-defeating at the bright end: on A2744/F200W
  `jw02561001004_06101_00005_nrcb4` the wisp core sits 7.6σ above sky against a
  3σ detection threshold (0.095 vs 0.045 DN/s), 97.6% of `t50` is detected,
  dilation takes the rest, and `t50 & ~mask` collapses to **zero** usable pixels
  against the `50 × ncomp` = 150 threshold. The solve then fell back to the full
  `MASK_hSNR` region — ~90% background, the exact failure the `t50` default
  exists to avoid — and answered with a spurious broad third component
  (`W = 2.08, 4.47, 1.56`) that dug a −0.006…−0.014 MJy/sr bowl over the wisp
  footprint, peaking at 0.024 MJy/sr of flux removed in error. Re-detecting on
  the wisp-subtracted frame and re-fitting until the model settles (within 1% of
  its peak) converges in 2–4 passes and is seed-independent: starting from the
  bad hSNR fallback and from a `t30` fit land within 2% of each other. On the
  pathological frame the fit returns to `region=t50` (`W = 2.03, 5.24, 0`) and
  its residual profile joins the other detectors'. Healthy frames move too —
  the same self-masking under-subtracts every bright wisp — but only slightly:
  across 4 wisp detectors × 2 A2744 exposures, six frames improve toward zero
  residual (worst case `nrca3`, +0.0068 → +0.0018 MJy/sr at `t40`), two are
  unchanged, none degrade. `CFP_WISP` now records `passes=N`. Set
  `mask_iterations = 1` for the previous single-pass behaviour. Costs ~1 s per
  extra pass per exposure.

### Algorithm
- **New opt-in `[nircam.bkg.bkg2d].fit_order = "first"` targets the amp-blocky
  halo oversubtraction around bright multi-amp galaxies** when `subtract_2d`
  is on — but was **rejected on real frames** and stays `"last"` (see the
  follow-up at the end of this entry; the synthetic result below is retained
  for the mechanism analysis, which still holds). With the legacy order (`"last"`, still the default), the amp-row 1/f
  terms are fit before the applied 2-D background ever sees the frame:
  unmasked halo/wing flux — structurally invisible to the source mask, whose
  ring-median pre-filter removes structure broader than its radius before
  tier detection — leaks into the clipped amp-row medians, the GP follows it
  (smooth structure slower than ρ is exactly its model), and the offset is
  broadcast across each amp's full width: oversubtracted amp-height blocks
  with hard edges at columns 512/1024/1536 and at the source's top/bottom
  rows. The 2-D fit then runs on the post-1/f residual and can never reclaim
  that flux; iterating makes it *worse* (synthetic amp-spanning-halo scene:
  row-ledger halo leak grows 1.42 → 1.92 over 3 iterations). `"first"` fits
  the 2-D model on the pedestal-subtracted residual with the halo intact and
  conditions the 1/f measurement on its output — same components, same
  accumulation, different attribution — cutting the leak ~2x at shipped
  settings (to ~0, i.e. the full artifact, when the 2-D model is exact; the
  remainder is the fit's deficit inside the `extra_dilate` holes). CAUTION:
  pair `"first"` with `reject = false` — the background-map outlier reject
  flags the halo bump in the first-order map as leaked source flux and refits
  it away, cancelling the benefit (measured; the step logs a warning on the
  combination). Regression-pinned in
  `tests/test_nircam_bkg.py::test_b2d_fit_order_first_starves_amprow_of_halo`;
  real-frame A/B instructions in `docs/handoff-bkg2d-fit-order.md`.
  Additionally (both orders, all fields): the amp-row GP's self-adapting
  kernel amplitude is now measured on the **pre-detrend** residual
  (`amplitude_data`, restoring the rj0911 f444w calibration contract recorded
  in `gp_amprow_offsets` — the retired striping step honored it; the unified
  step had regressed to measuring on the conditioned residual, which
  under-estimates the amplitude and over-regularizes the interpolation across
  wide masked gaps). `CFP_BKG` now records `bkg2d_order` when `subtract_2d`
  is on. Pixel values change wherever the detrend is enabled (everywhere, by
  default) → MINOR.
  *Follow-up (same session series):* the real-frame A/B **rejected the
  reorder** (sometimes better, often worse, judged by eye); the knob remains
  for reference but stays `"last"`. The mitigation search moved to a second
  opt-in lever, **`[nircam.bkg.striping].extra_dilate`** (default 0 = no
  behavior change): grow the source tiers by N angular px (channel-scaled)
  for the **1/f fit mask only** — the amp-row/column anchors move off
  bright-galaxy halos, which the mask tiers structurally cannot reach (the
  ring-median pre-filter erases structure broader than its radius before
  detection), and the GP bridges the widened gaps as designed. Recorded as
  `strp_dilate` in `CFP_BKG` when nonzero. Evaluated on the new eye-first
  synthetic harness `experiments/amprow_halo` (brightfield scene: bright
  amp-spanning ellipticals with halo envelopes + complex smooth sky +
  injected 1/f, run through the real `bkg_step`, judged from PNGs) — where
  the mask-growth levers were also rejected (global growth injects
  row/column noise; selective growth cannot out-run halos broader than the
  push). The surviving candidate is the **anisotropic conditioning
  detrend**: with `[nircam.bkg.detrend].box_size_x > 0`, `box_size` becomes
  the y (row) box and `box_size_x` a finer x box (evaluated at 96×32,
  `filter_size = [1, 5]`). Banding is fine in y and constant in x within an
  amp while halo structure is smooth in both, so a y-coarse/x-fine fit-only
  mesh is banding-blind by construction (~4% pass-through of a ρ≈20 pattern
  at 96 rows) yet follows halo column profiles, and, fit full-width and
  smooth in x, cannot represent amp-dependent banding at any scale. On the
  harness (standard + giant-BCG stress scenes) it removed the amp-row
  misattribution nearly completely with no visible banding absorption;
  provenance records `detrend=boxYxX`. Default `box_size_x = 0` (square
  legacy box — no behavior change); real-frame validation instructions in
  `docs/handoff-aniso-detrend.md`.
  *Real-frame validation (2026-08-14):* three-arm A/B on **32 A2744 exposures
  rebuilt from uncal** (24 SW F200W + 8 LW F444W), `bkg` re-run per arm on
  copies, judged by eye on post-bkg SCI at a stretch held common across arms —
  **`box_size_x = 32` with `reject = false` was preferred over production**.
  The artifact was first confirmed to exist on those frames (5 of 32 showed a
  strong single-amp excursion in the amp-row ledger, all SW; on real data the
  driver is bright *stars'* PSF wings rather than galaxy halos), and the
  `fit_order` reorder was rejected on the same data. LW arms used
  `box_size = 192` so the ×0.5 channel scaling leaves ~96 rows;
  `box_size_x` is not doubled. Full write-up with the failure modes and the
  discarded metrics: `docs/findings-aniso-detrend-a2744.md`.
- **Defaults flipped for the NIRCam background step** on the strength of that
  validation. Pixel values change on every NIRCam field → MINOR.
  - `[nircam.bkg].subtract_2d`: `false` → **`true`**. This aligns the package
    with the practice it was written for — the reduction config in use has set
    it true for every field, blank and cluster alike, for the life of the
    unified step, so the `false` default was the path nothing ran on. The
    trade is unchanged and deliberate: a fine-box applied fit removes ICL and
    bright-galaxy wings by construction, bounded by the `bkg2d` box_size /
    extra_dilate pair (chosen for zero median aperture-flux loss on compact,
    extended and bright galaxies simultaneously). Set false to leave the
    astrophysical sky for the mosaic.
  - `[nircam.bkg.detrend]`: `box_size` `256` → **`96`**, `box_size_x` `0` →
    **`32`**, `filter_size` `3` → **`[1, 5]`** — the validated anisotropic
    conditioning mesh, on by default.
  - `[nircam.bkg.bkg2d].reject`: `true` → **`false`** — the arm preferred on
    real frames; the reject re-flags extended halo/wing bumps in the
    background map as leaked source flux and refits away part of what the
    conditioning buys. Only affects `subtract_2d` fields. Set true to restore
    the leaked-compact-source guard.
  - **The detrend y box is now scale-exempt in anisotropic mode** (a code
    change, not just a default): ρ is a readout property in native ROWS, so
    the banding attenuation a y box buys depends on rows spanned, not angle
    subtended. Channel-scaling it would hand LW half the rows (96 → 48) and
    half the attenuation — not the configuration validated on real frames,
    which ran 96 rows in BOTH channels. The x box is still channel-scaled (it
    tracks the halo's angular column profile), and legacy square mode
    (`box_size_x = 0`) keeps the old scaled behavior untouched (256 → 128 LW).
    Verified by running the shipped defaults against the stored validation arm
    on real SW and LW frames.
- **Mosaic background subtraction is now recorded by a `CFP_BKGS` stamp on the
  i2d primary header, making `_i2d_before_bkgsub.fits` deletable** (issue
  #427). Previously the snapshot's *existence on disk* was the only
  bkgsub-done record, so deleting one of these full-size copies (~7.5 TB
  pinned across the products tree) made the next up-to-date `resample` run
  silently subtract the background a **second time**, in place — and then
  re-snapshot the corrupted data, concealing the damage. The stamp (written
  onto the subtracted output before it is renamed into place, so pixels and
  record land atomically) now drives the skip decision; its value carries the
  bkgsub algorithm version and a hash of the pixel-affecting settings for
  provenance. Legacy mosaics stamped before this change fall back to the
  snapshot's existence and get the stamp **backfilled** on their next
  up-to-date run — so run the pipeline once over a field before deleting its
  snapshots. The backfill is gated on the i2d carrying the `SRCMASK`
  extension (which `SubtractBackground` always appends and the snapshot
  never has), so a rollback that *copies* the snapshot over the i2d is
  recognized as restored pre-bkgsub data and re-subtracted rather than
  wrongly stamped as done. New `[nircam.resample].keep_pre_bkgsub` (default `true`) skips
  writing the snapshot entirely (cost: no rollback copy, no `_bkgsub.png`
  before/after plot). Regression-tested against the double-subtraction
  (`tests/test_nircam_resample_bkgsub_stamp.py`; the test measurably fails on
  the pre-fix code). Pixels are unchanged for every correctly-skipped or
  rebuilt tile — the only behavior removed is the corruption path — but the
  new header keyword is an (additive) output-structure change.

- **The NMF wisp amplitude solve now lives in campfire, and `CFP_WISP` records
  what the fit decided.** `_fit_nmf` previously called `nmfwisp.fit_wisp`, which
  hardcodes both the fit region (the template's `MASK_hSNR`) and the pixel
  weighting (the ERR array) — neither reachable through its public API, and both
  since measured to bias the amplitude low. The new `_nmf_amplitudes` does the
  same solve with those two exposed as `[nircam.wisp].nmf_fit_region`
  (`hsnr` | `tNN`, pixels above NN% of the template peak) and `nmf_fit_sigma`
  (`ivar` | `flat`). `nmfwisp` remains the template provider; no private
  function is imported. **Defaults (`hsnr`/`ivar`) reproduce
  `estimate_wisp_standard` bit-for-bit** — verified against the production path
  on four A2744 F200W detectors spanning 1- and 3-component templates: max
  relative amplitude difference `1.4e-12`, max model difference `5e-16` of the
  pixel noise. Pixel values are **unchanged** until a config opts in — this is
  Algorithm rather than Calibration because it is the `CFP_WISP` output
  structure that changes, additively, not the pixels (same basis as the
  `CFP_BKGS` entry above); the default flip that *does* move pixels is the
  separate Calibration entry below. `CFP_WISP` grows from `nmf <ver>` to
  `nmf <ver> region=<r> sigma=<s> W=<a1>,<a2>,...`, which (a) makes an otherwise
  destructive in-place step invertible, since the model is exactly
  `W . templates` over versioned reference data, and (b) is the only way to tell
  an old-fit product from a new-fit one — the `nmfwisp` version string does not
  change when the fit configuration does. The `nmf_correct_1f=True` path still
  delegates to `fit_wisp`, as the 1/f correction has no campfire equivalent.
### Calibration
- **The NMF wisp fit now scores only pixels above 50% of the template peak
  (`[nircam.wisp].nmf_fit_region` `"hsnr"` -> `"t50"`). SW wisp-detector pixel
  values change.** `nmfwisp` fits over the template's `MASK_hSNR` extension,
  which is misnamed: on A2744 F200W nrcb4 it is ~511k pixels of which ~90% lie
  below 20% of the template peak, and a mirrored-model null test recovers as
  much signal from those as from the real ones — they measure large-scale
  background, not wisp. Being ~200x more numerous they set the fit, and NNLS
  responds by zeroing the components that carry the filament: `W=[0.54,0,0]`.
  At `t50` the same exposure gives `W=[0.84,0.70,0.75]`, all three components
  live, and the filament clears.
  **Validated on the delivered frame, not just the rate frame**: both arms were
  run through the identical `wisp -> image2 -> edge -> bkg` chain (with
  `subtract_2d`) on 12 exposures spanning 4 detectors, 5 filters, 1/2/3-
  component templates and two fields. Under `hsnr` the filament **survives
  `bkg` into the delivered product** — a 64 px background mesh cannot follow a
  narrow filament — and under `t50` it does not. Diffuse over/under-subtraction
  is not part of this: `bkg`'s applied 2-D background already absorbs it (79%
  of a wisp-shaped signal at box 64), which is why the region, not the source
  mask or a background term, is the lever that matters.
  `nmf_fit_sigma` stays `"ivar"`: `"flat"` removes a real ERR-correlation bias
  but over-subtracts across the matrix (mean core residual -0.38 sigma, worst
  -1.54) and has blown up to `W=16` on low-wisp frames.
  Amplitudes are recorded in `CFP_WISP`, so old- and new-fit products are
  distinguishable and the subtraction stays invertible.

### Infrastructure
- `cfpipe download` no longer silently drops filesets when MAST's
  `/list_products` returns an empty `200`. Under load (large programs whose
  product lists take ~30s to build), MAST intermittently answers `200` with an
  empty `products` array instead of a 429/5xx; the batch was counted as a
  success, so the run either exited claiming "No matching files found" or —
  the commoner case, since the failure is per-request and a large program is
  split into many batches — downloaded a *subset* and reported success while
  the affected filesets' uncals were silently absent. An empty `200` for a
  non-empty batch is now treated exactly like a 429: retried with backoff
  in-request, then isolated and retried across rounds, and if it never fills
  in the run fails with a re-run hint instead of returning a partial product
  list. The two transient MAST failures (this and the pre-existing "batches
  kept timing out") now raise a dedicated `MastTransientError`, which the
  `download` CLI catches to print cleanly — a narrow catch, so every other
  `RuntimeError` under `download_jwst_data` keeps its traceback rather than
  being mislabelled a MAST hiccup.
- **A git timeout can no longer masquerade as a version answer (#463).**
  `CMPFRVER` resolution shells out to `git`, and under NFS contention any of
  those calls can time out; each timeout previously fell into a different
  silent fallback, so one reduction from one pinned commit could stamp three
  different strings — including a bare release string (`0.5.1` with distance
  and sha silently dropped) that `campfire deploy`'s non-release warning waved
  through. `_run_git` now distinguishes "git answered no" (nonzero exit) from
  "git could not answer" (timeout / missing binary, raised as
  `_GitUnavailable`), and any resolution touched by the latter keeps whatever
  was reliably determined but always carries a local segment ending in
  `unresolved` (with the HEAD sha whenever obtainable, e.g.
  `0.5.1+g066d8ab.unresolved`) — so it can never match deploy's
  `_is_release_version()` and always trips the warn-and-confirm path. A
  timed-out dirty check likewise marks the string unresolved instead of
  stamping the tree clean, a garbage `rev-list` answer is no longer collapsed
  to distance 0, and a degraded resolution logs a warning. The git time
  allowance is raised 5 s-per-call → 30 s, but as a **single wall-clock
  budget shared by all probes of one resolution** (a deadline, not a
  per-call timeout — once a hung git exhausts it, remaining probes fail
  instantly), so worst-case startup stall is 30 s total: resolution is
  `lru_cache`d per process, so this is a once-per-run cap, and a blown
  budget now permanently degrades that process's stamped provenance.
  Version strings from fully-answering git are byte-identical to before;
  no scientific output changes.
- **Spike-model packaging (M2 of the diffraction-spike masking plan,
  `docs/design-nircam-spike-masking.md` §6.1).** New
  `scripts/build_spike_models.py` repacks the raw WebbPSF PSF+scattered-light
  model set (16 NIRCam anchors, 0.6–4.4 µm; the raw set's 5.0 µm file is MIRI
  and is skipped) into a two-grade published set — full-resolution float32
  `photometric` and block-**max**-downsampled `mask` (×4 both channels, a
  4-native-px cell: 0.124″ SW / 0.252″ LW) — and generates the committed
  `campfire_pipeline/data/spike_model_manifest.toml` (checksums + per-entry
  channel/λ/grade metadata). Block-max was chosen over block-mean after
  `experiments/spike_model_grade/` measured mean-pooling silently dropping
  whole narrow arm segments at threshold (miss drift 140–1600 px at every
  factor); max-pooling makes the mask-grade threshold footprint a strict
  superset of the full-res one at every isophote level. Hosting flow in
  `pipeline/SPIKE_MODEL_HOSTING.md` (deltas from the wisp-template flow).
  No pipeline code consumes the models yet (that lands with M3); no
  scientific output changes.
- **Generic reference-data cache engine (`common/ref_cache.py`)** — M1 of the
  spike-masking build plan (`docs/design-nircam-spike-masking.md` §6.1). The
  manifest-driven fetch+cache core (load, `ensure()`, atomic verified
  download, per-file locking, fail-loud semantics) is extracted from
  `nircam/wisp_cache.py` into a shared `RefCache` engine parameterized by
  (cache kind, manifest, error class); `wisp_cache` is now a thin wrapper with
  an unchanged public surface (`test_wisp_cache.py` passes unmodified).
  `campfire-layout` gains one cache kind (`spike_models` →
  `cache/spike_models/`) for the M3 consumer. Pure refactor; no behavior or
  output changes.
- The drizzle **CONTEXT extension is now written tile-compressed** (GZIP_1,
  lossless), controlled by `[nircam.resample].compress_context` (default
  `true`) and applied on **both** `implementation` backends. `CON` carries one
  `int32` plane per 32 inputs, each at *full tile size*, so its cost scales as
  `tile_area x n_inputs/32` and it dominates the i2d: an A2744 1.26 Gpix tile
  with 534 inputs needs 17 planes = **80 GiB**, against 14 GiB for SCI+ERR+WHT
  combined. Because a pixel is touched by a handful of inputs rather than
  hundreds, almost every bit is zero and the array is spatially coherent, so it
  compresses well. **Measured on a real A2744 f444w combine (534 inputs, 17
  planes): the i2d went from a would-be 94.9 GiB to 15.4 GiB, 6.2x smaller**,
  with the run itself completing in 1h25m. `hdul['CON'].data` reads back
  bit-identical through `astropy.io.fits`; verified against an uncompressed
  reference written from the same array, with SCI/ERR/WHT and the extension
  order unchanged, and the resulting mosaic's coverage (128.4 arcmin^2) matches
  the independent expmap prediction for that filter (129.8) to 1%.
  Note this saves DISK, not RAM: materialising the full CON still needs ~80 GiB
  either way, so large arrays should be read via `hdu.section[...]`.
  **Backend cost differs.** On `implementation = "campfire"` the model is saved
  with a `1x1x1` CON placeholder and the compressed extension swapped in, so
  the uncompressed array never reaches the disk. On `implementation = "jwst"`
  (the default) the write happens inside jwst's own resample step, so the
  uncompressed CON lands first and the i2d is then rewritten compressed — one
  extra read+write per tile. Peak RSS is unchanged on either path: the rewrite
  streams CON back through the memmap tile-by-tile (verified: +9 MB RSS while
  recompressing a 400 MB CON).
  **Compatibility:** a non-astropy reader sees a compressed-image BinTable
  rather than a plain `ImageHDU`. Nothing in this repository reads `CON` (the
  only references are the writes in `drizzle.py`), so this is a note rather
  than a breakage; set `compress_context = false` to restore the old layout.
  Existing mosaics are unaffected until they are rebuilt.
  *Category note (AGENTS.md bump policy):* filed **Infrastructure / PATCH**
  because pixel and flux values are unchanged — `CON` round-trips bit-identical
  and SCI/ERR/WHT are untouched, so there is no scientific-output impact. The
  arguable alternative is **Algorithm / MAJOR** on the grounds that
  `ImageHDU` → `CompImageHDU` is a FITS-schema change; that reading was
  rejected because `CompImageHDU` is a standard FITS construct that astropy
  reads transparently under the same `CON` name, and because no reader in this
  repository touches the extension at all.

### Algorithm
- Mosaic-level background subtraction gains a **negativity guard**
  (`bg_guard`, default **on** for the mosaic stage): the final background
  map is constrained so the subtracted mosaic carries no statistically
  significant negative structure (physical prior: true flux ≥ 0 makes the
  observed flux floor an upper bound on the background, even under the
  source mask). Two data-side corrections after the existing fit — a
  maskless one-sided **ceiling** capping the background mesh (multi-scale
  min over box 32/64/128, self-calibrated per image on quiet sky, 2σ
  slack, noise model `s/sqrt(WHT)`), then a detection-gated iterated
  **trough pass** lifting coherent negative residual regions to the −2σ
  floor. Blank fields are a near-no-op by construction of the gate.
  Validated on A2744 F444W 120″ cutouts: cluster-core negative structure
  159k px → 1.3k px, offcluster 186k px → 2k px, at unchanged
  empty-aperture medians. See `experiments/bkg_nonneg/README.md`.
- The mosaic mask's **tier-0 giant-galaxy pre-tier is removed** (100σ /
  30k px core, 600 px dilation; tier lists shrink 5 → 4 entries, so
  `SRCMASK` tier-bit meanings shift down by one). The A/B on the field
  that tripped it showed the fit inside the tier-0 hole is pure
  extrapolation — ~3× more significant negative area than without the
  tier, ~9× more even after guard cleanup — while the tier never fired on
  the envelope-dominated BCGs it was meant to protect. The guard subsumes
  its purpose (the oversubtraction bowl is exactly the failure mode it
  removes) and works under masks, so no protective hole is needed.
  Rollout: the tile config hash (`nircam/manifest.py`) now folds in every
  pixel-affecting bkgsub setting plus a bkgsub algorithm version, so all
  existing mosaic manifests hash stale and their tiles rerun background
  subtraction on the next resample pass — previously the hash covered
  none of these, and the resample step's skip logic would have kept the
  old subtraction on existing tiles indefinitely.

### Calibration
- Per-exposure background: `[nircam.bkg.mask].mask_aggressive_dq_max_frac`
  lowered **0.85 → 0.50**, fixing a case where the per-amp-row 1/f fit
  *injected* row/column structure instead of removing it. `mask_aggressive_dq`
  folds `JUMP_DET`/`SATURATED`/`PERSISTENCE` into the background **fit** mask,
  and the guard that drops a runaway bit only triggered on near-total blankets.
  A2744 f444w `jw03073008001_03201` carries `JUMP_DET` on 79–81 % of every LW
  detector, missing the 0.85 guard by ~4 points; folding it in left **11.4 % of
  pixels usable and a median of 58 unmasked pixels per amp-row** (a healthy
  frame has 279). The GP then estimates each row offset from ~58 pixels, its
  self-adapting amplitude clamps to the noise floor `σ/√n` (inflated by the
  small `n`: 1.59e-3 vs a healthy 4.95e-4), and those noise-dominated offsets
  are applied to **all** pixels — including the 81 % the fit never saw.
  Measured on that exposure with a fixed mask, masked row σ goes 0.00050 (no
  1/f) → 0.00084 (1/f at 0.85) → **0.00011 at 0.50**, i.e. the fit finally lands
  *below* its own no-1/f floor. A depth-matched healthy control is **unchanged**
  (0.00013 either way), so only frames the guard should always have caught are
  affected. Across a2744 f444w (540 detectors) 8 fall in the newly-caught
  50–85 % band while the population median `JUMP_DET` is 8.7 %. Exposures
  already reduced through the old threshold need re-processing (`bkg` is
  SCI-mutating, so use `reset --from image2` or a full re-process — a bare
  `bkg --overwrite` double-subtracts). The underlying failure condition is
  really "too few pixels per amp-row survive to fit"; a guard on the resulting
  usable fraction would generalise better and is left as follow-up.

### Algorithm
- **NIRCam manifest change detection now sees a re-alignment.** `manifest`
  entries gain a `wcs_hash` — a SHA-256 over the WCS-defining header cards —
  alongside the existing SCI+DQ `file_hash`, and `file_unchanged` compares
  both. `align` and `wcs_shift` rewrite an exposure's WCS *without touching a
  science pixel*, so a re-solved input hashed identically to its pre-alignment
  self: a CRF regenerated with corrected astrometry read as unchanged, and the
  outlier visit / mosaic tile that consumed it stayed on its stale product.
  The outlier up-to-date check (`orchestrate.py`) now routes through
  `file_unchanged` rather than comparing `file_hash` inline, so it picks the
  same comparison up. The new digest is compared **only when the stored entry
  carries one**, so pre-existing manifests keep their current verdicts instead
  of invalidating en masse and re-drizzling every tile of every field on the
  next run; they gain the digest the next time they are rewritten (or force it
  with `--overwrite`). Categorized Algorithm rather than Infrastructure because
  it changes which products are considered stale — mosaics that should have
  rebuilt after a re-alignment now do. Mirrors the client-side fix to the
  deploy dedup identity (`campfire.storage.hashing.wcs_hash`), which had the
  same blind spot; the two recipes are written out separately (the client must
  not import the pipeline) and pinned equal by a test.
- Mosaic background subtraction gains a **large-extended-source pre-tier**
  (tier 0) in `[nircam.resample]`, fixing a galaxy-shaped over-subtraction bowl.
  A galaxy far larger than `bg_box_size` is over-subtracted *even when fully
  masked at the pixel level*: `Background2D` keeps mesh cells masked out to
  `bg_exclude_percentile` at the galaxy edge, samples its outskirts there, and
  `BkgZoomInterpolator` extrapolates that gradient inward — a galaxy-shaped
  `+30..90e-3 MJy/sr` bowl, 4–11σ of sky. The mechanism is the **mesh boundary**,
  not the pixel mask, so making the source mask deeper does not help; tier 0
  instead masks the bright core plus a heavy dilation (600 px) so the mesh
  boundary lands on true sky. Selectivity is what keeps it safe: `nsigma = 100`
  with `npixels = 30000` admits only objects with a ≥30k-pixel core above 100σ —
  ~4 per COSMOS 30 mas tile, versus ~120 at 5σ — so the normal aggressive
  flattening of ordinary galaxy wings is unchanged everywhere else, and it is a
  strict no-op on tiles with no such object. Verified over a full 152-mosaic
  COSMOS LW campaign (11 filters, restored from `_i2d_before_bkgsub`): 152/152
  succeeded, tier 0 fired on 50 tiles and no-opped on the other 102, and in the
  four LW bands covering the extreme galaxy the 10–21″ annulus went from a
  `+0.25` bowl to `+2.98e-3` against `σ_sky ~ 7e-3`. Deliberately **not** applied
  to the per-exposure `[nircam.bkg.mask]` tiers: 30k px / 600 px are sized for a
  30 mas mosaic tile, not a 2048² frame. Affected mosaics need `--overwrite` to
  pick up the fix.
- NIRCam `align` now **pools both modules into one coarse fit by default**
  (`[nircam.align].pool_modules`, flipped `false` → `true`). Pooling was off
  because a spurious per-module SIAF offset could cross-contaminate the shared
  fit; the offset that motivated that caution is **not** SIAF — it is
  differential velocity aberration, a scale no pooled `rshift` can express, now
  removed deterministically by `dva_repivot` (below). With that fix plus
  significance-based fine-fit acceptance, a pooled solve leaves no per-module
  systematic: on f410m the module-to-module offset against the reference catalog
  is 0.26 mas with 93.3% of detectors carrying their own fine fit, and no new
  NOT_ALIGNED. Pooling is established **safe**; its **benefit is not
  quantified** — under the previous acceptance test it was a wash on f410m
  (0.215 vs 0.210 mas), and no matched non-pooled arm was run under the new one.
  It is enabled because a shared coarse fit is better conditioned (twice the
  sources for LW, where a per-module pool is a single detector), which should
  help sparse / low-match exposures — the regime that remains untested. Set
  `pool_modules = false` to restore per-module fits.
- NIRCam `align` now accepts the **per-detector fine fit on the significance of
  the shift it applies**, not on a residual improvement
  (`[nircam.align].fine_min_significance`, default 1.4). The choice between the
  pooled coarse attitude and a detector's own fit is a bias/variance trade-off:
  the pool averages ~M times more pairs, so keeping it is right when the
  detector has no offset of its own, and taking the individual fit is right when
  that offset exceeds the noise of estimating it — i.e. when
  `|shift| > k·σ/√n`. The previous test (`new_resid < resid`) could not express
  this: it judged the fit on a **re-matched** sample rather than the one the fit
  minimized, so with no offset present it was a coin flip. Measured on COSMOS
  f410m (2-detector pools) and f210m (8-detector pools) with the fine fit
  disabled, so per-detector offsets were observed **unbiased** — in a normal run
  accepted detectors have the offset fitted away and rejected ones are selected
  for having a small one: median `t` = 3.1 / 3.4 against a null expectation of
  1.18 (real offsets of 3.0 / 5.0 mas versus 1.0 / 1.4 mas of fit noise). The old
  test behaved like `t > 3`, accepting only 44% / 59% and leaving 1.69 / 1.96 mas
  of per-detector positional error; `k = 1.4` leaves 0.94 / 1.39 mas — a 44% /
  29% reduction. Theory agrees independently: minimum MSE sits at
  `√(2 − 1/M)` = 1.22 (M=2) to 1.41 (M=8), and the empirical optimum landed on
  exactly those values; the optimum is flat over 1.0–1.5. A fit whose residual
  degrades by more than 25% is still rejected however significant its shift, and
  the ladder floors, coverage gate and `max_residual_arcsec` backstop are
  unchanged. The statistic is **normalized for the fit geometry**: a richer
  geometry moves sources further on noise alone (mean squared noise displacement
  `(p/2)·σ²/n` for a `p`-parameter fit), so the standard error carries a
  `√(p/2)` factor — 1.0 `shift`, 1.22 `rshift`, 1.41 `rscale`, 1.73 `general`.
  Without it a noise-only `general` fit would score ~1.7× too high and clear the
  gate on variance alone; with it `t` is ~Rayleigh(1) under the null for every
  geometry, so one threshold keeps the same false-accept rate throughout. On
  COSMOS the practical effect is small (matched 40-exposure f410m subset:
  97.5% → 96.2% accepted, identical 0.501 mas refcat differential), because the
  default ceiling is `rshift` and the observed `t` sits well above the
  threshold; it matters for the richer geometries. The 93.3% / 91.0% figures
  above were measured before this normalization and are ~1 point high.
  **Output changes for every NIRCam exposure** (more detectors now carry their
  individual fit). `fine_min_significance = 0` accepts every non-degrading fit.
- NIRCam `align` now **re-references the differential velocity aberration (DVA)
  correction to a pool-common pivot** before solving
  (`[nircam.align].dva_repivot`, default on; `dva_pivot = "pool" | "boresight"`).
  `jwst.assign_wcs` corrects DVA per detector, scaling about *that detector's
  own* aperture reference (`dva_corr_model` builds
  `v' = v_ref + va_scale*(v - v_ref)`), so each reference point never moves and
  the separation between two detectors' reference points keeps the full
  uncorrected aberration, `(1 - va_scale) * |Δv_ref|`. For the NIRCam LW pair
  (|Δv_ref| = 175.34″) at COSMOS's |1 − va_scale| ~ 1e-4 that is ~13 mas —
  measured on 3258 COSMOS LW exposures as a module-to-module differential
  matching the prediction in sign and magnitude (ratio 0.92 / 1.10 in the
  field's two visibility windows, where `VA_SCALE` straddles 1; the residual
  lies entirely along the module baseline, perpendicular component
  +0.14 ± 3.62 mas). The residual is a pure *scale* about a point outside each
  detector, which a pooled `rshift` cannot express — it is what makes
  `pool_modules` lossy. Re-referencing applies a per-detector shift of
  `(va_scale - 1) * (v_ref - v_pivot)`, rebuilt with jwst's own
  `dva_corr_model`. A strict no-op for a single-detector pool (LW with
  `pool_modules = false`); **SW output changes**, since a module's four
  detectors span ~130″ and currently carry up to ~5 mas of the same error that
  the pooled fit must absorb as residual. Rejected pools and residual-gated
  detectors still hand back the untouched on-disk WCS. Set
  `dva_repivot = false` to restore the previous behaviour.
- Mosaic-level background subtraction is now **depth-aware**
  (`[nircam.resample].wht_aware`, default on). The `SubtractBackground` source
  mask — tier detection and the ring-clip ceiling — is evaluated on the
  noise-equalized image `SCI*sqrt(WHT)`, whose noise is spatially uniform, so
  the single global RMS threshold is valid at every depth; masked/clipped
  pixels are filled with the local smooth background instead of one global
  mean. Previously the flux-space threshold was pinned to the deepest
  coverage: on variable-depth tiles it mass-flagged shallow-region noise as
  sources (synthetic 85/15 deep/shallow scene at 5× depth contrast: 100% of
  the shallow strip masked), the 2-D fit had no data there and extrapolated
  the deep zone's sky, and the shallow region's own sky level survived
  subtraction as a background step along depth boundaries (1% of a
  0.6σ_local offset removed; 99% with the fix — seen in practice as
  background structure appearing in the shallow areas of depth-varied COSMOS
  tiles). Uniform-depth tiles are unaffected (the thresholds scale out), and
  the per-exposure `bkg` step passes no weight map so its masks are
  unchanged. Existing tile manifests keep their hash — rerun affected fields
  with `--overwrite` to pick up the fix; `wht_aware = false` restores the
  flux-space thresholds and hashes distinctly.
- NIRCam `align` redesigned as a **coarse-per-module + gated per-detector fine**
  step and moved **into the process loop** (it replaces `jhat`; `wcs_shift` is
  kept for manual offsets). Opt-in per field (`[<field>.align].enabled`,
  default off), so existing jhat reductions are unchanged. Per filter (= per
  channel), each exposure is split into module pools (`pool_modules`, default
  per-module); each pool is footprint-clipped and tied to the field's shared
  Gaia-tied refcat with one rigid `rshift` matched by the **JHAT-ported
  offset-histogram matcher** (`align/histmatch.py`): a 2-D-histogram
  gross-shift stage (recovers acquisition offsets to tens of arcsec), then
  unbounded 1-NN pairing whose true correspondences are selected by JHAT's
  per-axis offset-histogram consensus (rotation-slope scan + sigma clip),
  iterated to convergence. The consensus matcher replaces `tweakwcs.XYXYMatch`
  in the coarse path: XYXYMatch's pair *enumeration* sizes output by the
  detection count and died with `MatchSourceConfusionError` on clustered
  extragalactic catalogs — 39% of COSMOS LW exposures (48/124 in tile A1
  f444w) that JHAT solved at 100%. Pooling is preserved and strengthened:
  all of a pool's detectors accumulate into one shared offset histogram. The
  pool is gated to `NOT_ALIGNED` unless enough one-to-one matches span enough
  sky to condition a rotation, then EVERY detector with enough verified
  matches gets a fine fit down a `general→rshift→shift→coarse` ladder
  (default ceiling `rshift`, = jhat's per-detector geometry; jhat fits every
  detector, always, so `tolerance` is a QA flag, not a gate — a sub-tolerance
  systematic SIAF offset no longer survives), fit on its own mutual-NN pairs
  as a pre-matched list (`match=None` — jhat's `already_matched` design; no
  `XYXYMatch` remains anywhere in align; `fine_min_shift` floor = jhat's
  `minobj` = 3, the guard against noise-chasing per-detector fits).
  Detection magnitudes are calibrated AB whenever the frame carries
  `BUNIT=MJy/sr` + `PIXAR_SR` (Kron photometry + jhat's zeropoint
  convention; see the SEP-detection entry below), making jhat's `objmag_lim`
  and pair-level `delta_mag_lim` cuts available with their COSMOS values
  (`[19, 28]` / `[-3, 4]`; both default-off, `objmag_lim` is skipped loudly
  on zeropoint-less frames instead of cutting on instrumental mags). Retires
  the pooled cross-filter joint
  solve, the bootstrap triangle matcher, and the **`tristars` dependency**
  (`matcher.py` removed). `CFP_ALGN` now records the refcat content hash
  (`rc=`) so a changed refcat re-solves instead of silently keeping a stale
  WCS. `campfire_pipeline/nircam/align/`, `association.py`, `orchestrate.py`,
  `config_default.toml`.
- NIRCam `align` per-exposure detection swapped from point-source
  (`DAOStarFinder`) to **SEP segmentation of the SNR map**, sharing the refcat
  build's exact recipe (`refcat/extract.py::sep_extract_sources`, factored out
  as a common core) so image-side detections correspond to refcat entries by
  construction. Fixes the COSMOS A2/A3 f277w misregistration: over a bright
  extended galaxy the point-source finder returned thousands of bright
  substructure peaks tracing the same galaxy clustering as the refcat, and the
  coarse gross-shift 2-D offset histogram locked onto a clustering-scale peak
  ~37" from the true offset, dragging 13 well-pointed exposures 25–40"
  (doubled sources in the A2/A3 mosaics). Validated on all 13 affected + 10
  clean exposures (`scripts/claude/repro_batch.py`): 13/13 recover (0,0),
  10/10 unchanged, refcat-match fraction up in every case (22–31% → 87–91% on
  the bad ones). Detection knobs change accordingly
  (`snr_thresh`/`minarea`/`deblend_*`/`fwhm` = matched-filter kernel;
  `snr_min` is now the integrated flux SNR; calibrated mags are Kron-based,
  `aper_radius_px` is gone). Also adds a **residual backstop**
  (`max_residual_arcsec`, default 0.1"): any detector whose final one-to-one
  residual exceeds it is individually rejected to `NOT_ALIGNED` (WCS
  preserved, quarantined from combine), so a plausible-but-wrong solution can
  never reach a mosaic again — the healthy population sits at ~0.02–0.03",
  the A2/A3 failures sat at 0.20–0.24". `campfire_pipeline/nircam/align/`,
  `refcat/extract.py`, `config_default.toml`.
- NIRCam `wcs_shift` now invalidates downstream alignment state whenever it
  rewrites a WCS: the `CFP_JHAT`/`CFP_ALGN` stamps and align's `ALGN_BAK`
  baseline are scrubbed in the same atomic write, so re-applying a retuned
  manual offset forces jhat/align to re-solve on the next run. Previously the
  stale stamp survived the rewrite and read as a current solution — the skip
  checks and the combine quarantine would trust it and drizzle the exposure
  with an unaligned WCS, silently. `campfire_pipeline/nircam/steps/wcs_shift.py`.

### Calibration
- NIRCam align refcat robustness: proper-motion propagation now reads masked
  columns as NaN (a masked fill sentinel could otherwise propagate a filler row
  off-sky), rejects an out-of-range `ref_epoch` loudly (an MJD / wrong-unit
  epoch is no longer silently read as a Julian year), and warns when a merge
  discards proper motions because the PM catalog wasn't listed first.
  `campfire_pipeline/nircam/refcat/{motion,merge}.py`.
- NIRCam wisp subtraction now defaults to the multi-component non-negative
  matrix factorization model of Wu et al. 2026 (JADES DR5, arXiv:2601.15958),
  via the new `nmfwisp` dependency (templates ship in the wheel). Per-exposure
  wisps are fit as a non-negative linear combination of filter/detector-specific
  components (NNLS, inverse-variance weighted, sources masked) rather than a
  single scaled STScI template, capturing exposure-to-exposure morphology.
  Controlled by `[nircam.wisp].method` (`"nmf"` default, `"template"` for the
  legacy path); `"nmf"` falls back to the template method for any
  `(detector, filter)` nmfwisp ships no template for (e.g. F140M, F162M). The
  method used is recorded per exposure in `CFP_WISP` (`nmf <version>`). Changes
  wisp-region pixel values for the same input. The shared source mask used by
  the fit (both methods) now grows source footprints — `[nircam.wisp].mask_nsigma`
  (default 3) and `mask_dilate` (default 8, binary-dilation iterations) — so
  faint source wings past the detection isophote aren't fit as wisp flux; an
  nsigma x dilate sweep showed the old (5.5-sigma, no-dilate) mask inflated the
  fitted wisp amplitude by ~20% where a bright source overlapped the wisp region.
- Two-fit 2-D background architecture in the unified `bkg` step (adapted
  from R. Endsley's cluster reduction; validated on synthetic scenes +
  rj0911 F444W). (1) A **conditioning detrend** (`[nircam.bkg.detrend]`,
  on by default): a fit-only, zero-median coarse-box `Background2D` model
  subtracted from the measurement copies so the pedestal and per-amp-row
  1/f terms never see sky gradients or diffuse scattered-light structure —
  which they otherwise absorb per-amp-asymmetrically, imprinting seams at
  the amp boundaries (the real-exposure flatness sweep's headline finding).
  Never subtracted from SCI. (2) An opt-in **applied** subtraction
  (`[nircam.bkg].subtract_2d`, per-field — lensing clusters): a smooth
  `Background2D` (`[nircam.bkg.bkg2d]`: box 64 px SW ≈ 2", source tiers
  grown by `extra_dilate = 20`, background-map outlier reject via the new
  `SubtractBackground.bg_reject*` guard) for sky-matching / ICL removal,
  with parameters set by flux conservation (zero median aperture loss in
  the synthetic cluster sweep). Pedestal `scope = "auto"` resolves to the
  incumbent per-amp (safe under gradients once conditioned); a full-frame
  fallback covers the detrend-off escape hatch. **Calibration (MINOR): the
  default-on conditioning detrend changes 1/f/pedestal solutions (and hence
  pixel values) for all NIRCam exposures**, materially where frames carry
  gradients or diffuse artifacts. The applied subtraction stays opt-in
  (default `subtract_2d = false`), and the mosaic path defaults
  `bg_reject = false` (wired under `[nircam.resample]` with the tile
  config-hash extended only when enabled, so existing tiles keep their
  hash). Validated by a synthetic harness
  (`experiments/bkg2d_synthetic/`): layered truth scenes (galaxies vs ICL
  as separate planes) driven through the real `bkg_step`, with
  aperture-to-aperture flux-conservation metrics on the correction-error
  map, plus a real-exposure amp-seam flatness sweep.

### Algorithm
- Waterfall growth of large OUTLIER DQ regions (opt-in,
  `[nircam.outlier].grow_large_regions`, default off). Detector-fixed
  artifacts (scattered-light arcs/glints) move on-sky between dithers, so
  outlier detection flags their bright cores while the sub-threshold wings
  drizzle into the mosaic. Connected OUTLIER components above
  `grow_min_area` seed a hysteresis expansion through connected pixels of
  the smoothed residual above `grow_expand_nsigma`·σ (SExtractor-isophote
  style, following the artifact's actual morphology), with a
  `grow_max_factor` growth cap that falls back to plain dilation when a
  seed floods a bright star's own PSF halo. Cosmic-ray hits and
  galaxy-core speckles are untouched by construction (rj0911 F444W: ~5
  large vs ~13000 small components per frame; <1% of frame masked; the
  mosaic A/B shows arc contributions removed at their per-dither sky
  positions with only local one-dither depth cost). Wired in both outlier
  implementations; growth stats stamped into `CFP_OUT`. Additive: default
  off leaves existing outputs unchanged. Two follow-up guards (both on by
  default when growth is enabled): **deblend release**
  (`grow_deblend`) — each expanded region is photutils-deblended
  (multi-threshold watershed on the smoothed residual) and children that
  contain no seed pixels *and* peak >2x above the seeded artifact are
  released, so a neighbouring galaxy whose isophotes touch the artifact's
  wings keeps its depth (the peak-ratio criterion keeps the artifact's own
  noise-split wing chunks masked); and **negative growth**
  (`grow_negative`) — seeds sitting on negative residuals (oversubtracted
  wisp/background regions; the base detection thresholds `|sci − blot|`,
  so both signs seed) expand through connected pixels *below*
  −`grow_expand_nsigma`·σ instead of above, rejecting oversubtraction
  wings the same way positive artifact wings are. Self-limiting: if every
  dither is oversubtracted identically the median matches them and no
  seed forms. Additionally, growth seeds now form only from
  weight-carrying pixels: OUTLIER pixels that were already DO_NOT_USE
  before detection (exposure-edge trim) are excluded from seeding —
  detection flags near-contiguous strips along the trimmed frame edges
  (blot/median mismatch), and on rj0911 f200w those weightless strips
  were seeding floods into real galaxies touching the exposure edges.
  A geometric companion guard, `grow_edge_buffer` (default 50 px),
  additionally stops any OUTLIER pixel that close to the frame edge from
  seeding — saturated star cores falling near the edge are
  detection-flagged on weight-carrying pixels and would otherwise flood
  the star's own PSF wings (per-pixel exclusion, so a large artifact
  reaching the edge still seeds from its deeper interior part).
  The `*_outlier.pdf` diagnostics now draw waterfall-grown
  pixels as a separate magenta overlay (detections stay yellow) with both
  counts in the panel title — the campfire implementation previously
  omitted grown pixels from the plot entirely.

### Infrastructure
- **NIRSpec manual masks: editing or clearing a mask no longer corrupts the rate
  file.** `masks.py` dropped the `CFDQMASK` / `CFBKG` / `CFBKGMASK` extensions
  with `fits.open(mode="update")` immediately before reopening the file as an
  `ImageModel`. Those HDUs carry no asdf ref when first appended with astropy,
  but any subsequent `ImageModel.save()` — in the real flow, stage 1's
  background subtraction — promotes them into `extra_fits` and *does* record
  one. Deleting the HDU then left a dangling `extra_fits.<NAME>` entry in the
  embedded ASDF tree, so the next open died with
  `KeyError: Extension ('CFDQMASK', 1) not found`. The failure mode was nasty:
  `cfpipe nirspec mask apply` aborted partway, leaving the rate file with
  `DO_NOT_USE` still set, the `CFMASKSH`/`CFMASKN` sentinels still stamped, and
  the `CFDQMASK` record of *which* pixels to revert destroyed — i.e. the mask
  became unrevertable and the file unopenable by any datamodel, recoverable
  only by re-running stage 1 from `uncal`. Triggered by the ordinary workflow
  of removing a `.reg` and re-applying. Fixed by dropping extensions *through
  the datamodel* (`_drop_extra_fits`, replacing `_drop_extensions_if_present`)
  so the FITS and the ASDF tree stay consistent across the save; applied to all
  three call sites, including the latent instance in `restore_pre_bkgsub`.
  Regression test reproduces the exact sequence (apply → intervening
  `model.save()` → clear); the pre-existing round-trip test missed it because
  nothing saved the model in between. No change to pixel or flux values.
- NIRCam `align` now writes **diagnostics for independent validation** of every
  solve. Its self-reported residual is circular — measured on the very sample the
  matcher selected — so a solution locked onto the wrong sources reports a small
  residual just as happily as a right one. Two new outputs make an outside check
  possible. (1) An `ALGNCAT` binary table per aligned detector: one row per
  detection with `x`/`y`, the `ra`/`dec` the file's own corrected WCS gives, the
  Kron photometry the solve selected on, and the match outcome (`matched`,
  `sep_arcsec`, and `ref_ra`/`ref_dec` as *values* — reference indices would point
  into a per-solve footprint-clipped catalog nothing downstream can reconstruct),
  so overlapping exposures can be cross-checked source-by-source without
  resampling anything. (2) `ALGN*` primary-header keywords: the detection /
  one-to-one-match / in-footprint-refcat counts, plus the offset-histogram
  matcher's own peak confidences — gross 2-D-histogram peak, runner-up, contrast
  and neighbourhood mass, the per-axis consensus peak heights / FWHMs /
  contrasts, and the histogram bin size as actually executed — which *do*
  separate a decisive lock from an ambiguous one. Nothing is read back by the
  pipeline: no gate, WCS, or pixel value changes. `ALGNCAT` rides the existing
  replace-or-append path so `--overwrite` re-solves swap it in place (verified
  byte-stable over five consecutive re-solves), and a `NOT_ALIGNED` re-run flags
  a leftover catalog with `ALGNSTAL = T` rather than deleting the HDU, which
  would dangle the datamodel's `extra_fits` reference. Cost is ~40–46 kB per
  ~117 MB canonical (~440–510 rows).
- NIRCam `bkg` gains a **DQ pathology guard** so a broken upstream calibration
  step can no longer hard-fail the whole `process` phase. When an aggressive-DQ
  class (`JUMP_DET` / `SATURATED` / `PERSISTENCE`) blankets more than
  `[nircam.bkg.mask].mask_aggressive_dq_max_frac` (default 0.85) of a frame, it is
  spurious over-flagging, not real transients — folding it into the fit mask left
  the conditioning-detrend `Background2D` with no box above `exclude_percentile`
  and raised `All boxes contain <= N unmasked pixels`, killing the step. The
  offending bit is now dropped from that exposure's fit mask (with a log line);
  the underlying pixels are kept as good sky. Observed on COSMOS f356w exposures
  where `jwst` jump detection flagged ~97% of the frame on low-`NGROUPS` ramps
  (field baseline is ~6%). Independent of `subtract_2d` (the detrend runs
  regardless). Categorized Infrastructure: normal exposures are unaffected (guard
  triggers only on pathological frames), and the affected path previously raised
  rather than producing values. Drizzle already keeps these pixels
  (`good_bits='~DO_NOT_USE'`; `JUMP_DET` is not promoted), so recovered exposures
  contribute normally to the coadd.
- Work around an `nmfwisp` <= 1.1.4 bug that made NMF wisp subtraction fail for
  **every SW detector/filter on a case-sensitive filesystem**. Upstream's
  `estimate_wisp_standard` uppercases `filter_name` for its validation list and
  then passes that same string to `load_wisp_templates`, which builds the
  template *filename* from it — so it looks for `nrcb4_F200W_wisp.fits.gz` while
  the shipped file is `nrcb4_f200w_wisp.fits.gz`. The lookup misses,
  `load_wisp_templates` returns `None` rather than raising, and the `None`
  surfaces three frames later as an opaque `np.any((mask, None), axis=0)`
  ValueError. macOS's case-insensitive filesystem hides the bug entirely.
  `campfire`'s own `_nmf_supports` gate probes the correct (lowercase) name, so
  the two disagreed: campfire dispatched to NMF for pairs upstream then could
  not load, crashing the whole `process` phase. The step now builds a cache-
  resident tree of uppercase-named symlinks (`$CAMPFIRE_ROOT/cache/wisps/
  _nmfwisp_case_shim`) and passes it as `wisp_path`. Verified by injection:
  templates recover at ratio 0.995-1.000 with residual/injected <= 0.006. The
  shim is **self-removing** — it probes the installed `nmfwisp` and returns
  `None` once the upstream lookup resolves, so a fixed release disables it with
  no code change. Categorized Infrastructure because no scientific output
  changes: the affected path previously raised rather than producing values.
  Delete the block in `steps/wisp.py` when a fixed `nmfwisp` is pinned.
- The conditioning detrend's in-code `box_size` fallback in the NIRCam `bkg`
  step was 32 px while `config_default.toml` ships 256 — an 8x finer mesh for
  any caller that builds `step_config` without the packaged TOML, which would
  let the detrend absorb the banding/amp-DC detail the per-amp terms are meant
  to fit. Fallback now mirrors the TOML (256 px SW -> 128 px LW). No change to
  normal `cfpipe` runs, where the TOML value always wins. The module docstring
  also had `fine`/`coarse` inverted between the two fits (it described the
  detrend as the fine box and the applied fit as the coarse one, the opposite
  of the shipped 256 vs 64); corrected, with the rj0911 A/B rationale noted.
- Dependency declarations now match actual imports (#330): added `requests`,
  `h5py`, and `Pillow` (previously satisfied only transitively) plus the
  directly-imported JWST-stack packages (`crds`, `asdf`, `stdatamodels`,
  `stcal`, `drizzle`, `gwcs` — versions still ride the `jwst` pin); dropped the
  never-imported `tomlkit`. No change to resolved environments in practice —
  every added package was already installed via `jwst`. Ships alongside the new
  repo-root `install.py` interactive installer.
- NIRCam expmap plots gain tile footprints + a squared, in-ticked panel: the
  per-filter maps (`expmap_*.png`/`.pdf`) now overlay the same tile outlines as
  `<field>_layout.png`, so a single filter's coverage reads against the tile
  grid; the main panel of every expmap/layout plot is forced square (predictable
  web layout, WCS aspect preserved so a non-square field pads rather than
  stretches), its tick marks point inward (colorbar unchanged), and the imshow
  sits behind the axes so grid, ticks, and outlines render on top. Plots only;
  no change to FITS pixel values or filenames (`nircam/expmap.py`).
- NIRCam mosaics now get a size-capped **thumbnail pair** instead of one
  fixed-/4-downsampled PNG: `<base>_thumb.png` (long side ≤
  `thumbnail_max_dim`, default 500 px — the web table rendition) and a new
  `<base>_quicklook.png` (long side ≤ `quicklook_max_dim`, default 4096 px —
  the click-to-enlarge popup). The fixed /4 factor scaled with the mosaic (a
  wide 30 mas strip produced a ~10k-px, tens-of-MB "thumbnail"); the caps
  bound both renditions regardless of field geometry, and mosaics smaller
  than a cap are saved at native size. Named `quicklook` (not
  `_preview`/`_full`) because those suffixes already mean the per-exposure
  triage PNGs in the same directory. Display PNGs only, no change to FITS
  pixel values (`nircam/steps/_plots.py`, `nircam/steps/resample.py`,
  `data/config_default.toml`; layout contract + deploy + `storage_objects`
  CHECK gain the `nircam_mosaic_quicklook` product type).
- NIRCam expmap/layout plot styling: the deployable dark PNGs (per-filter
  `expmap_*.png` and `<field>_layout.png`) no longer carry a title — the web
  page embedding them already labels field/filter, so it was duplicated
  information. The light per-filter PDF keeps its title but drops the
  `canonical` stage label (the fiducial map is undecorated, matching the
  filename convention; `uncal` quick-looks still label their stage). Tile
  outlines and labels on the layout plot are heavier/larger and stroked with
  the background colour so they stay legible over both the bright and dark
  ends of the colormap. Plots only; no change to FITS pixel values or
  filenames (`nircam/expmap.py`).
- NIRCam per-exposure triage previews (`{rootname}_preview.png` /
  `{rootname}_full.png`) now render per-pixel **SNR** (`SCI/ERR`) instead of raw
  SCI (still ZScale-stretched). The `jump` step drops snowball/cosmic-ray groups
  from the ramp fit, inflating `VAR_RNOISE`→`ERR` on those pixels, so an SNR view
  sinks a correctly error-weighted snowball back into the noise floor while
  leaving residuals the error model under-weights visibly significant —
  surfacing the pixels that actually warrant a hand mask rather than every
  bright-but-already-downweighted artifact. Quick-look only; no change to FITS
  pixel values, DQ, or the `_preview.png`/`_full.png` filenames the web mask
  editor consumes. Existing reductions upgrade automatically: `CFP_PREV` now
  records a render-format marker (`snr`) and the skip check requires it, so a
  normal `cfpipe nircam process` re-renders exposures whose stamp predates this
  change without needing `--overwrite` (`nircam/steps/preview.py`,
  `data/config_default.toml`).
- NIRCam fields gain an optional field-level `fiducial_tiles = ["A1", "A2", …]`
  declaration in `fields.toml` — the subset of a field's tiles that share a
  tangent point + rotation and span the field, forming the FitsGL field-composite
  map view (epic #337). `Field.load` parses and validates the names against the
  declared tiles, and a new `Field.fiducial_tile_set()` returns the set (honoring a
  per-tile `fiducial = true` fallback) after asserting the tiles co-grid (shared
  `crval`/rotation), so an off-grid tile mistakenly included fails fast. Additive
  and opt-in — fields without the key are unchanged; no effect on pixel values
  (`nircam/field.py`).
- Install docs: `pip install` instructions now pull the unpublished
  `campfire-layout` sibling package from the monorepo alongside the pipeline, so
  a fresh `pip install "git+…#subdirectory=pipeline"` (and `conda env create`)
  resolves instead of failing on the missing `campfire-layout` dependency. The
  post-release "Install with" hint printed by `scripts/release-pipeline.sh` is
  fixed the same way. Docs only — no code or output change (`CHANGELOG.md`,
  `README.md`, `environment.yml`, `scripts/release-pipeline.sh`).
- NIRCam exposure maps: the fiducial (`canonical`-stage) per-filter map is now
  written with an **undecorated filename** — `expmap_<field>_<filter>.fits`
  (previously `expmap_<field>_<filter>_canonical.fits`) — so it presents to users
  simply as *the* exposure map rather than one stage among several. The
  reducer-only `uncal` quick-look keeps its explicit `_uncal` suffix (and its
  matching PDF / `footprints.reg` follow the same rule), so the two never collide.
  The FITS `STAGE` header keyword is unchanged (kept as provenance). `cfpipe nircam
  expmap` and its `--stage` options are otherwise unchanged. Deploy ships only the
  fiducial map (the `_uncal`/legacy `_canonical` variants are skipped) and it is now
  surfaced for download on the web NIRCam page. Pure output-file naming change with
  no effect on pixel values (`nircam/expmap.py`).
- NIRCam exposure maps now emit web-ready plots + a coverage summary (for the
  NIRCam page redesign). Each per-filter map gains a **dark PNG**
  (`expmap_<field>_<filter>[_uncal].png`) beside the existing light PDF —
  rendered on a dark plot well to match CAMPFIRE's data surfaces (map/spectrum
  wells stay dark in both app themes); the PDF is kept as the local diagnostic.
  A new **field layout** plot (`<field>_layout[_uncal].png`) stacks every
  per-filter expmap (total exposure across filters) with tile-footprint
  outlines + axes + colorbar so it stands alone as a coverage/tiling product,
  and a companion `<field>_layout.json` records the **exact survey area**
  (non-zero pixels of the stack × pixel area) + per-filter areas for the
  deploy/DB layer. Each per-filter expmap FITS also gains an `AREA` header
  (covered arcmin²). The layout + coverage summary is written only on full-field
  runs: a `cfpipe nircam expmap --filters <subset>` rerun skips it so a partial
  stack never overwrites the complete survey area, and a cached expmap FITS
  predating the `AREA` header has its per-filter area recomputed from the array
  rather than reported as zero. Plots + metadata only — no change to expmap pixel
  values (`nircam/expmap.py`, `nircam/cli.py`).
- NIRCam wisp templates are now fetched from a public HTTPS host into
  `$CAMPFIRE_ROOT/cache/wisps/` against a checksummed manifest shipped with the
  package (`data/wisp_manifest.toml`), instead of being manually copied into the
  user-supplied `reference/nircam/shared/wisps/` tree. A single-process preflight
  in `run_process` warms every needed template before the parallel fan-out
  (`nircam/wisp_cache.py`, `orchestrate._prefetch_wisp_templates`), downloads are
  sha256-verified and written atomically, and the fetch path is fully independent
  of the campfire CLI/auth (plain `urllib`, no login, no cloud credentials). The
  step now resolves templates cache→legacy-dir→fetch, so machines that already
  have templates in the legacy dir are unaffected. Manifests are (re)generated
  with `scripts/build_wisp_manifest.py`; hosting is documented in
  `WISP_TEMPLATE_HOSTING.md`.
  **Behavioral change / categorization note:** the wisp step no longer *silently*
  skips when a template is absent. A `(detector, filter)` the manifest lists but
  that can't be found or fetched is now a hard error; one the manifest does not
  list stamps `CFP_WISP='skipped (no template)'` (visible, not silent). This
  fixes the failure mode where a machine missing templates produced mosaics with
  no wisp subtraction and no record of it. Output on a correctly-provisioned
  machine is unchanged (Infrastructure/PATCH); a machine that was previously
  *silently* skipping will now subtract (different pixels) or fail — a releaser
  may judge that worth escalating to Calibration/MINOR.

### Calibration
- **NIRCam `align` refcat gains an epoch / proper-motion contract** and
  propagates reference positions to each exposure's mid-time. The refcat schema
  grows optional columns — `source_id, ref_epoch, pmra, pmdec, parallax` (+
  `pmra_err`/`pmdec_err`) — alongside the required `RA/DEC/mag/mag_err`;
  `query_gaia` now populates them (Gaia DR3), while galaxy backends (LS/HSC) omit
  them. When a refcat carries proper motions, the align worker moves each star to
  the exposure mid-time (`EXPMID`) via `astropy` `apply_space_motion` **before**
  the footprint clip and match (`refcat/motion.py`), so a fast Gaia star is
  matched where it actually was, not where the catalog recorded it years earlier.
  **Fully backward-compatible**: a catalog without the columns — or a row with a
  non-finite proper motion — is treated as stationary (the prior zero-motion
  behavior), so today's galaxy-anchored refcats are a strict no-op. This changes
  the fitted WCS only when a motion-bearing catalog is used. `refcat/{io,query,
  motion}.py`, `align/apply.py`; covered by `tests/test_refcat_motion.py`.
- NIRCam `apply_masks` now reads web-defined masks instead of crashing on them.
  Masks drawn in the web editor materialize (via `campfire deploy pull-masks`)
  as DS9 **image**-coordinate `.reg` files, which `Regions.read` parses back as
  `PolygonPixelRegion`s. The step called `reg.to_pixel(wcs)` unconditionally —
  a method only sky regions have — so every web-defined mask aborted the combine
  phase with `AttributeError: 'PolygonPixelRegion' object has no attribute
  'to_pixel'`. Pixel regions are now rasterized directly and only sky regions
  (legacy FK5/ICRS hand-drawn masks) are projected through the exposure WCS,
  matching the guard the deploy-side `import-masks` already used. Regions whose
  footprint falls entirely off the frame (`to_image` → `None`) are now skipped
  rather than crashing on `None.astype`. Net effect: web-defined masks reach the
  mosaic (excluding masked pixels) where they previously produced no output.
- NIRCam manual masks now actually reach the mosaic, and uncovered pixels are
  `NaN` (epic #261, N7). The `apply_mask` step painted user region masks as DQ
  bit `1024` (`DEAD`), which `good_bits='~DO_NOT_USE'` **ignores** — so a mask
  had no effect on the mosaic unless the (default-off) `mask_set_nan` knob was
  set. Masks are now honored via `DO_NOT_USE` (fused onto the combine working
  copy), so masked pixels are correctly dropped from outlier detection and
  resample. Separately, both drizzle backends now use `fillval='NaN'`, so mosaic
  pixels with no coverage — or masked in every overlapping exposure — read as
  `NaN` instead of `0`, retiring the post-drizzle "SCI=NaN where WHT=0" pass
  (`bkgsub` is NaN-safe, so covered pixels are unchanged). Both change mosaic
  pixel values. The `[nircam.apply_mask]` `mask_flag` / `mask_set_nan` config
  knobs are removed — the mask now lives purely in the DQ contract.
- NIRCam `striping` now runs **after** `image2`, on flat-fielded, flux-
  calibrated cal-stage data, and fits *and applies* the 1/f correction in that
  same frame. Process order is now detector1 → persistence → wisp → image2 →
  striping → edge → sky → … Previously striping fit on a flat-fielded *copy*
  but subtracted the correction from the *un-flat* rate SCI, which image2 then
  re-divided by the per-amp-structured flat — leaving a coherent per-amp DC
  step at the amplifier boundaries (`≈ N/g·(1−1/g)`, a ~10–30σ residual
  amp-to-amp offset in the column background, verified to reproduce at
  r=0.9997). Fitting and subtracting in the cal frame removes that leak.
  Consequences: striping measures its pedestal with the scale-free `fit_sky_tot`
  Gaussian sky-peak fit rather than the rate-tuned `fit_pedestal`;
  `[nircam.striping]` no longer takes `apply_flat` / `use_custom_flat` and no
  longer resolves a flat (dropped from CRDS prefetch). `subtract_background` is
  now a **fit-only** 2D detrend (default **on**, `box=32` / `filter=3`): it
  removes the field's large-scale structure (e.g. cluster ICL / scattered
  light) from the working copy so the per-amp-row/per-column medians estimate
  the 1/f rather than the background, but the model is **never** subtracted from
  the output SCI — so it cannot leave negative wings around sources (unlike the
  fine-box mosaic bkgsub) and the ICL is retained for mosaic-level removal.
  Without it, a smooth gradient that per-amp-row constants cannot represent gets
  imprinted as amp-boundary steps. `wisp` is unchanged (still rate-frame); its
  analogous flat round-trip is a separate, SW-only follow-up.

- Opt-in extended-wavelength reduction for G140M/F100LP and G235M/F170LP
  (`[nirspec.stage2].extend_g140m_g235m`, default off). The F100LP/F170LP
  long-pass filters pass light redward of the nominal grating cutoffs; when
  enabled, spec2 extracts the redder 1st-order light out to 5.3 um. Ships a
  SPURS-derived calibrated `photom` reference (`extended_jwst_nirspec_photom_0015.fits`,
  PR #163) and generates extended `fflat`/`sflat`/`wavelengthrange` references on
  the fly (cached under `$CAMPFIRE_ROOT/cache`). Stage 1's background-subtraction
  mask auto-widens for these gratings so the extended-order flux is not subtracted
  as background; the R-curve is linearly extrapolated past the tabulated range for
  redshift fitting. A CRDS-compatibility guard refuses to run if the active context
  resolves the flats/photom to versions newer than the calibration baseline
  (re-derive with `data/Generate_Extended_Cals.py`). Only those two grating/filter
  combos are affected; every other config is unchanged.
- Extended-wavelength reduction now handles NIRSpec fixed-slit sources, which
  require a separately-calibrated `photom` reference
  (`extended_jwst_nirspec_photom_0014.fits`) than MSA sources (v0015). Fixed-slit
  sources are detected per-source from the `fixed_slit` column of the MSA metafile
  in `run_stage2a_single_rate`, the correct extended photom is selected, and the
  status is recorded in the product header (`CFFXSLT`). Previously the extended
  feature failed for fixed-slit sources.

### Algorithm
- **NIRCam `striping` + `sky` + `variance` are unified into one `bkg` step**
  (`CFP_BKG`), replacing three per-exposure steps and their two independent
  source maskers with one. Process order is now detector1 → persistence → wisp →
  image2 → **edge → bkg** → diag_striping → … (`edge` moved before `bkg` so edge
  DQ feeds the mask). The step builds a single source mask via
  `SubtractBackground` (mask only — **no** 2-D background subtraction; the
  astrophysical sky is left for the mosaic) at mosaic-like depth with per-channel
  pixel-scaling (LW ×0.5), then runs an iterative per-amp chain — **per-amp
  pedestal → column median → amp-row GP ρ≈5 → amp-row GP ρ≈20** — that removes
  the per-amp DC steps and the amp-*dependent* ~100 px banding the old chain left
  behind (the striping fit-only 2-D background, which was restored into the
  output, is dropped). The per-amp pedestal owns the per-exposure DC, preserving
  the no-skymatch invariant (masked-background median ≈ 0 per exposure). Pixel
  and flux values change; `VAR_RNOISE` rescaling is folded in and now uses the
  shared, deeper mask (correction factor shifts slightly). New `[nircam.bkg]`
  config replaces `[nircam.striping]` / `[nircam.sky]` / `[nircam.variance]`.
  Provenance keys `CFP_1F` / `CFP_SKY` / `CFP_VAR` are retired in favor of
  `CFP_BKG` (deploy stage tracking + the `nircam_reduction_progress` view and web
  columns updated in lockstep). `diag_striping` now rebuilds its source mask via
  `SubtractBackground`. The shared 1/f/pedestal/variance numerics move to a new
  `campfire_pipeline.nircam.oneoverf` module. See
  `docs/design-nircam-unified-background.md`. (Note: the offline research scripts
  under `pipeline/experiments/oneoverf_gp/` still import the retired striping
  internals and need updating before they run again.)
- **NIRCam epoch mosaics** — `cfpipe nircam combine`/`resample`/`run`/`check` take
  a new `--epoch <name>` flag that builds a mosaic from a *subset* of a field's
  exposures (e.g. one program or one observing season), **additive and default-off**
  so a run without `--epoch` is byte-for-byte unchanged. Epochs are defined per
  field in fields.toml under `[<field>.epochs.<name>]` by an optional `files` glob
  list and/or an inclusive `date_range` (matched against `DATE-OBS`); the subset
  scopes the *whole* combine phase (apply_mask → bad_pixel → outlier → resample,
  like `--tiles`), so the epoch mosaic is a distinct reduction from only those
  exposures. The epoch name is appended as a trailing filename segment
  (`mosaic_nircam_<filter>_<field>_<scale>_<tile>_<epoch>_i2d.fits`), stamped as
  `CFEPOCH` in the mosaic header, and recorded in the manifest; deploy indexes
  epoch mosaics on the portal as a new `epoch` axis (`nircam_images.epoch`, `''` =
  full field) alongside full-field mosaics. Category is Algorithm (new science
  product / naming), though it's arguably Infrastructure since it changes no
  existing output.
- **NIRCam field-level astrometric `align` phase is now runnable** (`cfpipe nircam
  align` / `run --align`), **opt-in and default-off** so existing reductions are
  unchanged. When a field sets `[<field>.align].enabled = true` (and names its
  Gaia-tied `campfire-refcat-v1` catalog via `[<field>.align].refcat`), a bespoke
  field-level phase runs between `process` and `combine`: it groups all detectors of
  each exposure across the SW+LW filter dirs, triangle-matches a pooled source catalog
  to the reference (no prior on the offset), fits one shared shift+rotation per exposure
  via `tweakwcs` (`fitgeom='rshift'`, SIAF distortion fixed) with an adaptive
  per-detector shift, and writes the corrected gwcs back with a `CFP_ALGN` stamp
  (or a `NOT_ALIGNED` sentinel). The process phase then skips `jhat`+`wcs_shift` for that
  field — exactly one alignment path. Replaces the JHAT-based alignment for opt-in
  fields; JHAT remains the default and coexists during validation. New `[nircam.align]`
  config block; covered by `tests/test_align_run.py`.
- **NIRCam field-level `align` phase — matcher / solve / detection / combine
  hardening (S1–S3a).** Opt-in and default-off, so no existing (JHAT) reduction
  changes; for align-enabled fields it changes which sources match and thus the
  fitted WCS. One PR, four parts:
    - *Refcat footprint + all-source refine.* The full field refcat (~550k rows
      for COSMOS) used to reach the matcher, so the brightest-N vertex cap kept
      globally-brightest, mostly off-frame sources — and that same cap gated the
      final fit (~17–30 pairs). The shared solve now clips the refcat to the
      exposure's detector-union footprint + `ref_border_arcmin` margin (default
      0.5′, local gnomonic tangent plane, `align/footprint.py`), runs
      `TriangleMatch` as a bounded **bootstrap** only (`brightest` →
      `bootstrap_max`), then refines on **all** sources with a one-to-one
      `tweakwcs.XYXYMatch` pass (`fitgeom='rshift'`, σ-clip, `refine_niter`, no
      2-D-histogram re-acquisition) — the fit rests on every matched source, not
      the capped vertices. Per-detector residuals and the reject gate use
      mutual-NN (one-to-one) matching; the translation-invariant matcher still
      drives the adaptive per-detector refit (recovers offsets up to
      `match_radius`). Also folds in the earlier pooled-catalog starvation fix
      (the `create_group_catalog` `mag`-strip bug): the bootstrap cap spreads
      vertices evenly across the pooled catalog when the ranking column is absent.
    - *Quality-selected detection.* `detect.py` adds a peak-SNR floor (`snr_min`)
      and an (uncalibrated) DAO-magnitude range trim (`objmag_lim`), masks
      `SATURATED` + `NO_LIN_CORR` DQ (not only `DO_NOT_USE`), keys the detection
      PSF FWHM per filter (`psf_fwhm_by_filter`, F070W→F480M), and drops the fixed
      `brightest` count cap so the whole quality-cut catalog reaches the refine.
    - *`NOT_ALIGNED` is never silent.* An exposure the solve can't tie to the
      reference — **or any solver/refine/detection exception, which now degrades
      instead of crashing the align worker** — is stamped `CFP_ALGN = NOT_ALIGNED`
      (raw WCS preserved) and quarantined from combine by `Field.materialize_work`
      (the single ensemble gate; the outlier pre-scan now also re-runs a visit
      whose membership shrank, so surviving frames don't reuse CR masks computed
      with the dropped exposure). For an align-enabled field, combine likewise
      quarantines exposures carrying **no** `CFP_ALGN` at all (align enabled but
      never solved them → raw WCS), each surfaced with its own fix rather than
      silently drizzled. `run_align` reports every failure in a loud
      end-of-command banner (failed files + how to fix) and **re-attempts**
      `NOT_ALIGNED` exposures on a normal re-run (no `--overwrite`), while
      already-solved exposures are skipped. `--include-unaligned` forces
      inclusion. Sentinel centralized as `cfp.NOT_ALIGNED`; new `cfp.step_value`.
  New `[nircam.align]` knobs (`ref_border_arcmin`, `bootstrap_max`,
  `refine_searchrad`/`refine_tolerance`/`refine_niter`, `snr_min`,
  `psf_fwhm_by_filter`); `brightest` removed. Touches
  `align/{footprint,solve,matcher,detect,apply}.py`, `field.py`, `orchestrate.py`,
  `cli.py`, `common/cfp.py`; covered by `tests/test_align_*`,
  `tests/test_nircam_work_tree.py`, `tests/test_cfp.py`.
- NIRCam `combine` now honors per-exposure reviewer exclusions (epic #261, N6 /
  D10). `Field.setup_workspace` reads `reference/<field>/exposures.json`
  (materialized by `campfire deploy nircam pull` from the portal's
  `review_status='excluded'` flags) and folds the listed rootnames into the skip
  set in `get_exposure_files` / `get_uncal_files` — so a flagged exposure drops
  from **both** resample and outlier detection (it can no longer pollute the
  outlier median for its visit-mates). Additive + reversible: an absent or empty
  file is exactly today's behavior, and un-excluding in the portal + re-pulling
  re-includes the exposure on the next combine. No change to any exposure's
  pixel values.
- **NIRCam combine no longer mutates the canonical per-exposure FITS** (epic
  #261, N7). `bad_pixel`, `outlier`, and `resample` now run on disposable
  working copies under `products/nircam_work/<field>/<filter>/`, materialized
  from the frozen canonical by `Field.materialize_work` (copy where stale + fuse
  `CFMASK` → `DO_NOT_USE`). Only `apply_mask` still writes the canonical, and
  only its `CFMASK` extension — the canonical's SCI/DQ stay byte-identical to the
  process-phase output. This is what lets a mosaic re-deploy leave the pristine
  exposure in OSN untouched (instead of overwriting it with outlier-rejected
  bytes) and lets a restored exposure re-combine from a clean input. The working
  tree is local-only and never deployed; combine stays incremental because the
  working copies retain their `CFP_OUT` stamps across runs (re-copied only when
  the canonical is re-processed or its mask changes). `campfire deploy`
  additionally hard-refuses to upload a canonical carrying combine-phase CFP
  stamps (`CFP_BPIX`/`CFP_OUT`) — a field reduced by the old in-place combine
  must be re-run through `cfpipe nircam process` before it can deploy.
- **BREAKING (MAJOR):** the NIRCam mosaic `version` axis is retired (epic #261,
  N2 / D3). Mosaic products are now named `mosaic_nircam_<filter>_<field>_<scale>_<tile>_<ext>.fits`
  with **no** `_<version>_` segment — one canonical mosaic per
  `(field, filter, tile, pixel_scale, extension)`, overwritten in place on
  re-combine. The `[nircam.resample].version` config key and the `--version`
  option on `cfpipe nircam refcat extract` are removed; the `_latest_` symlink
  farm is gone (the canonical name *is* the latest). The `version` key is dropped
  from mosaic manifests. **Consequence:** existing `..._v0_1_..._i2d.fits` mosaics
  become orphaned vs the new name, so the first post-upgrade `combine` rebuilds
  every tile fresh — intended (the portal re-serves mosaics from OSN per field/
  filter as they are re-reduced; see #261 N3). Readers (`rgb`, `refcat`) resolve
  the direct version-free name and intentionally do **not** fall back to a stale
  versioned/`_latest_` file.
- NIRSpec optimal extraction no longer bounds the cross-dispersion profile to
  the nominal aperture for fixed-slit sources. The aperture bounding in
  `optext_profile` exists to keep the profile from picking up flux from
  neighbouring shutters across the bars in MSA slitlets; NIRSpec fixed slits
  have no such bars, so the full cross-dispersion cut is a valid spatial
  profile. Fixed-slit sources (detected from the `fixed_slit` column of the
  s2d `EXPOSURES` table / `CFFXSLT` header, covering both standalone
  `NRS_FIXEDSLIT` and fixed-slit-in-MSA sources) now extract with
  `bounded=False`, changing the optimally-extracted `fnu`/`flam` for those
  sources. MSA sources are unchanged (still bounded), and the boxcar
  extractions are unaffected.
- **NIRSpec canonical spectrum-exposure + instrument-parity layout (issue #212).
  BREAKING file-naming/structure change — a pipeline MAJOR.** The four NIRSpec
  intermediate files per `(exposure, detector, source)` (`_cal` / `_cal_bkgsub` /
  `_s2d` / `_s2d_bkgsub`) collapse into **one bare canonical `MultiSlitModel`
  file** (`{root}_{config}_{nod}_{detector}_{source}.fits`, NIRCam-parity naming),
  mutated in place across stage2→3: the live slit SCI/ERR/var hold the current
  state (calibrated → background-subtracted), the pre-bkgsub arrays are stashed as
  `PRE_BKGSUB_*` extensions (reversible via `restore_pre_bkgsub`), the rectified
  views are cached as `S2D_*`/`S2D_BKGSUB_*` extensions, and a per-instrument
  `CFP_CAL→CFP_BKG→CFP_S2D` provenance chain (`common/cfp.py` keysets) records
  reduction depth. The three stage3 exclusions, previously realized by
  file-absence, become explicit `CFP_BKG` state markers (`skipped:nods=N` /
  `excluded:override`) plus the existing `SRCFLUX` filter. **Science is
  bit-identical** — verified byte-for-byte on a real `ember_egs_p1` reduction
  (PRISM MOS, 4 sources incl. a `NoDataOnDetector` slit): `_spec`/`_x1d`/`_s2d`
  arrays `worst|d| = 0.000e+00` vs the four-file flow; the MAJOR is purely the
  naming/structure break. Layout also moves to instrument parity:
  `products/nirspec/<obs>/`, `raw/nirspec/<subdir>/`,
  `reference/nirspec/<obs>/{stuck_shutters, bkg_overrides}`, and NIRCam custom
  flats / wisp templates hoist to the shared (de-fielded)
  `reference/nircam/shared/{flats,wisps}`. **Adopting requires a one-time data
  move** to the new tree (the pipeline reads/writes the new locations only).
  Path config is collapsed to a single root: `[paths].data_dir` /
  `products_dir` overrides are removed (they were unused, half-wired — deploy
  ignored them — and the source of a NIRSpec/NIRCam `reference/` divergence);
  `raw/`, `products/`, and `reference/` now derive uniformly from
  `$CAMPFIRE_ROOT`. Relocate the whole tree via `$CAMPFIRE_ROOT`, or symlink an
  individual subdir. The one-time adoption move is scripted:
  `pipeline/scripts/migrate_layout_212.py` (dry-run by default; `--apply` to
  execute; idempotent, never clobbers, writes a JSONL audit manifest).
- NIRSpec fixed-slit: fixed the summary/deploy source position. Fixed-slit
  products carry no catalog `SRCRA`/`SRCDEC` in the SCI header (those are
  MSA-only), so the summary reader recorded `(0, 0)` for every fixed-slit
  target — which collapsed all of them into a single object at the origin during
  friends-of-friends clustering at deploy. The reader now falls back to the
  EXPOSURES-table `source_ra`/`source_dec` (the target position), and stage3
  writes `SRCRA`/`SRCDEC` into the `_spec.fits` SCI header from that table so the
  product is self-describing. Existing fixed-slit products only need a `summary`
  re-run (no re-reduction); MSA products are unaffected.
- NIRSpec standalone **fixed-slit** (`NRS_FIXEDSLIT`) reduction is now supported
  end-to-end (stage1→3). Previously only MSA exposures (`NRS_MSASPEC`) and the
  fixed-slit-in-MSA hybrid were handled, because both describe their slits in the
  MSA metadata file (`*_msa.fits`); standalone fixed-slit exposures carry no such
  file. The pipeline now detects `NRS_FIXEDSLIT` from the exposure header and
  routes around the MSA-metafile machinery, letting jwst's native fixed-slit path
  (`assign_wcs.get_open_fixed_slits` → `extract_2d` selecting the primary slit by
  name) build the WCS and extract the spectrum. Specifically: `Observation.glob`
  accepts `NRS_FIXEDSLIT` uncals; a new `_run_stage2a_fixedslit` runs
  `Spec2Pipeline` with `extract_2d.slit_names=[FXD_SLIT]` and emits a product keyed
  on jwst's primary-slit `source_id=1` (`{root}_{nod}_{detector}_1`), so the
  mode-agnostic nodded background subtraction (2b) and combination (3) consume it
  unchanged; `group_files` handles fixed-slit along-slit nod patterns
  (`*-NOD`, e.g. `3-POINT-NOD`); and the stage3 provenance table + Spec3 output
  renaming tolerate the fixed-slit header set (no MSA `SHUTSTA`; slit-level
  `SRCRA`/`SRCDEC` fall back to the target position) and slit-name-embedded Spec3
  product names. stage1 (Detector1 + background subtraction) needed no changes —
  the science region is already protected by the hardcoded fixed-slit detector
  band. MSA reductions are byte-for-byte unaffected. Validated on program 1967
  (z≈6 quasar census, S200A2/G395M-F290LP): full 2.85–5.29 µm spectra recovered.
- NIRSpec fixed-slit provenance + slit-overlay geometry now propagate to the
  deliverables. The stage-3 `EXPOSURES` HDU gains `fixed_slit` / `slit_name`
  columns and the final `_spec.fits` primary header carries `CFFXSLT` /
  `CFFSSLIT`, so a fixed-slit source is identifiable downstream (this also flags
  fixed-slit sources observed *inside* MSA exposures, via the metafile
  `fixed_slit` column). The shutters ECSV becomes self-describing: each row
  carries `aperture_name`, `aperture_width_arcsec`, and `aperture_height_arcsec`,
  and fixed-slit sources export a single aperture rectangle sized to the slit
  (e.g. S200A2 = 0.2"x3.2") instead of MSA shutter geometry — which `slits.py`'s
  `get_exposure_table` would have rejected outright. MSA rows keep their geometry
  and now carry the existing 0.22"x0.46" dimensions explicitly. Aperture sizes
  live in `nirspec/constants.py` (`FIXED_SLIT_SIZE_ARCSEC`,
  `MSA_SHUTTER_SIZE_ARCSEC`). Consumed by the web/Python slit overlays (DB
  column, `get_nearby_shutters`/`get_field_shutters` RPCs, deploy, and the
  SVG/canvas/matplotlib renderers updated in lockstep).
- NIRCam `striping`: new opt-in per-amp-row 1/f offset estimator selectable via
  `[nircam.striping].estimator` (default **`"median"`** — the production
  2σ-clipped median with full-row fallback, byte-for-byte unchanged). The new
  `"gp"` estimator fits a 1-D Gaussian Process (celerite2 `SHOTerm`,
  `Q = 1/sqrt(2)`, CPU O(n)) along the slow (row) axis *per amplifier*, with
  each amp-row weighted by its sampling error `sigma_r ≈ 1.25·MAD/sqrt(N_r)`
  and carrying its own DC mean term. It interpolates the offset across
  source-masked rows using clean rows of the *same* amplifier instead of
  substituting the cross-amp full-row median, removing the amp-boundary +
  slow-axis "box" of striping artifacts around bright/extended sources. The
  per-column (vertical) step is untouched. Only the length scale `rho` (in
  rows) is a frozen hyperparameter — a detector readout property, independent
  of filter and flux units (calibrate with `scripts/calibrate_gp_striping.py`).
  A single channel-agnostic `rho = 5.0` is used: it was measured stable across
  five filters spanning both channels on rj0911 (LW f277w/f356w/f444w =
  4.51/4.44/5.03, SW f200w/f150w = 4.10/4.11 rows — one cluster inside its
  broad flat optimum), so no SW/LW split is needed. The kernel **amplitude
  self-adapts per
  exposure** (the marginal `mad_std` of the clean per-amp-row medians,
  measured on the pre-2D-bg frame — a deterministic robust statistic, not a
  per-exposure fit), so it tracks the cal-stage flux units that vary ~3× by
  filter instead of carrying a frozen absolute number. Nothing is optimized
  per exposure. An aggressive
  masking variant (`mask_aggressive`) dilates the source mask and folds in
  JUMP/SATURATED/PERSISTENCE DQ — over-masking only inflates `sigma_r` (the GP
  interpolates across), whereas under-masking biases the median and the GP
  would oversubtract. A third value, `estimator = "none"`, builds/writes the
  `SRCMASK` and runs the rest of the pipeline but applies no campfire 1/f
  (for comparison runs against JWST's own ramp-stage `clean_flicker_noise`).
  Default config reproduces the current pipeline exactly; no change unless
  `estimator` is set away from `"median"`. A/B testbed in
  `experiments/oneoverf_gp/`, which also evaluates `clean_flicker_noise`: on a
  cluster field the GP beats the median by ~14% on the amp-row 1/f residual
  (clean *and* source rows, photometry conserved, slightly faster), while
  `clean_flicker_noise` is not adopted — its `fit_method="fft"` is NIRSpec-only
  (skipped for `NRC_IMAGE`) and its `"median"` mode underperforms our amp-row
  estimators and introduces per-amp DC steps.
- NIRCam campfire-native drizzle (`resample.implementation = "campfire"`): the
  ERR map no longer fills with `inf`/`nan`. The variance pass summed the three
  variance components before drizzling, so a single input pixel with a
  non-finite or negative component (e.g. `var_poisson = inf` at a pixel that is
  not flagged `DO_NOT_USE`) poisoned `var_total`, and cdriz spread it across
  every output pixel its kernel touched — `inf` is sticky in the running
  weighted mean, so one bad input pixel blew up the ERR for all co-located
  inputs and could dominate a tile. Each variance component is now masked
  independently with `(var >= 0) & isfinite(var)` before the sum (matching the
  per-component masking stcal applies in `resample_variance_arrays`): a bad
  component drops only its own term, so a component that is bad across many
  inputs (e.g. a flat-field column) degrades gracefully to the surviving terms
  instead of leaving a NaN hole. A pixel is dropped entirely only where no
  component is valid, and dropped pixels are excluded from both the variance
  numerator and its normalizing weight (`outvarw`, now used in place of the SCI
  weight) so there is no dilution bias. The SCI/WHT pass is unchanged; ERR is
  bit-identical to before at pixels with no masked components, and only
  previously-`inf`/`nan` pixels change. The default `jwst` implementation was
  never affected.

### Infrastructure
- NIRCam combine no longer crashes on interrupted-save debris. A killed
  `atomic_save` (e.g. a combine worker that dies mid-write) stages to
  `<name>.tmp.fits` — `.tmp` inserted *before* the extension so the datamodel's
  format dispatch still sees `.fits`. `Field.get_exposure_files` filtered
  sidecars with `base.endswith('.tmp')`, which never matches that name, so the
  truncated fragment (no ASDF/WCS extension) was pulled in as a phantom input
  and blew up outlier detection with `AttributeError: No attribute 'wcs'` plus
  an astropy truncation warning. The enumeration guard now also drops
  `*.tmp.fits`, and `atomic_save` removes its staging file if the save raises so
  it doesn't leave debris in the first place. No scientific-output change.
- **NIRCam `align` closes the cross-filter dependency and gates observing mode.**
  Two correctness fixes to the align orchestration (opt-in, default-off):
    - *Cross-filter closure.* `run_align` now pools each physical exposure across
      **all** field filters, even when `--filters`/`--tiles` selects a subset — so
      `align --filters f200w` still sees its paired F444W (LW) complement for the
      shared solve, and a tile gate can't split a dither at a tile edge. The
      selection then just chooses **which** exposures to process; each is solved
      and its corrected gwcs written across its full SW+LW complement (one
      attitude corrects the whole dither), so `--filters f200w` now also stamps
      the paired f444w canonicals — a deliberate behavior change that keeps an
      exposure from ending up half-aligned. Status is scanned over all filters to
      match.
    - *Observing-mode gating.* Align now reads `EXP_TYPE`/`SUBARRAY` per exposure
      and **hard-stops** with a clear, listed error if any exposure in scope is in
      an unsupported mode (subarray / coronagraph / TSO / WFSS), rather than
      silently feeding it through generic full-frame-imaging logic. The user must
      exclude it (fields.toml `skip` / reviewer exclusions) or select a supported
      subset. Missing metadata is treated leniently. `orchestrate.py`,
      `association.py`; covered by `tests/test_align_run.py`, `test_association.py`.
- **NIRCam `--tiles` now pre-filters the exposure set for `process`/`align`/`combine`,
  not just `resample`.** Previously `--tiles` scoped only which mosaics were drizzled;
  every earlier step ran over the whole field, so building one tile meant processing
  all of it. `--tiles` now restricts each phase to exposures overlapping the named
  tile(s): `detector1` gates on the uncal `S_REGION` footprint (present before any WCS
  is assigned), and the canonical-stage steps + `align` groups inherit the subset. The
  overlap gate lives in `nircam/geometry.py` (`select_overlapping_by_sregion` +
  `filter_exposures_to_tiles`, exposure-union so a straddling dither keeps its full
  detector complement; the tile polygon is buffered ~11″ to stay a conservative
  superset of resample's precise SCI-WCS selection; missing/blank `S_REGION` fails
  open). This makes a single-tile reduction cheap — e.g. an `align`-vs-`jhat` A/B on one
  COSMOS tile (`scripts/nircam_ab_astrometry.py` compares the two mosaics' extracted
  catalogs to each other and to the reference). **Default (no `--tiles`) runs are
  byte-identical.** A tile-scoped run restricts `outlier`/`bad_pixel` to the overlapping
  subset, so tile-edge pixels may differ from a full-field pass — expected, since a
  tile-scoped run is a distinct input set. *(Categorized Infrastructure because the
  canonical full-field reduction is unchanged; noting the tile-scoped caveat.)* Covered
  by `tests/test_tile_filter.py` + `tests/test_ab_astrometry.py`.
- **NIRCam `--tiles` overlap scan is ~10× faster (cold-NFS + per-phase memo).** The
  `S_REGION` footprint gate (`read_sregion_polygon`) was the silent multi-minute stall
  at the start of a tile-scoped `process` on a cold NFS mount. Two fixes: (1) it now
  reaches the `SCI` header by name instead of slicing `hdul[1:]`, which forced astropy
  to enumerate every extension — seeking past all ~9 data units (~24 NFS round-trips/file
  vs ~6), ~8× fewer round-trips cold (~348→~43 ms/file); no pixel data was ever read,
  the cost was purely `lseek`-triggered 1 MB readahead. (2) `run_process` runs the gate
  once per step (~10 `get_exposure_files(tiles=)` calls), so results are now memoized by
  path for the phase (`reset_sregion_cache` at phase entry) — the scan runs once instead
  of once per step. Net: a 1600-file tile scan drops from ~13 min/phase to ~1.3 min.
  Footprint results are byte-identical (verified against the prior implementation on real
  exposures); no scientific output change. Also removes a stale test that asserted the
  pre-`5059e87` `run --process --tiles` rejection (superseded by
  `test_cli_run_tiles_allowed_with_process`).
- **NIRCam `align` phase — exposure I/O + `CFP_ALGN` stamp.** New
  `nircam/align/apply.py` (`align_exposure_group`) is the FITS layer: it reads each
  detector's gwcs and detects sources, runs the in-memory solve, and writes the
  corrected gwcs back onto the canonical (`model.meta.wcs` + `update_fits_wcsinfo`,
  re-attaching `SRCMASK`, via `atomic_save`) with a per-detector `CFP_ALGN` provenance
  value (`dof`/residual/match-count) — or a `NOT_ALIGNED` sentinel when the exposure
  can't be tied to the reference (WCS preserved, never retried). The original
  (un-aligned) gwcs is stashed in a `WCS_BAK` extension so an `overwrite` re-run solves
  from the original and never double-corrects (mirrors the `wcs_shift` contract).
  Right-sizes the `CFP_ALGN` card comment set in the earlier scaffolding so the value +
  comment fit one 80-char FITS card. Still not wired into any run; covered by
  `tests/test_align_apply.py` (persistable-gwcs canonical round-trip). No behavior change.
- **NIRCam `align` phase — per-exposure solve core.** New `nircam/align/solve.py`
  (`solve_exposure_group`) fits ONE shared shift+rotation per exposure via
  `tweakwcs.align_wcs` (`fitgeom='rshift'`, SIAF distortion untouched) against the
  static Gaia-tied reference catalog: one `JWSTWCSCorrector` per detector, all sharing
  the exposure's `group_id` (the pooling constraint made mechanical); distinct
  per-exposure group_ids + `expand_refcat=False` keep exposures independent (no global
  collapse). Per-detector residuals are recomputed directly (`det_to_world` vs matched
  reference positions), and a detector whose residual exceeds tolerance gets an adaptive
  shift-only refit against a distractor-free local reference subset (accepted only if it
  improves). A `SUCCESS` fit that matches too few sources is rejected to a NOT_ALIGNED
  identity fallback (reject-to-identity). Returns corrected gwcs + diagnostics per
  detector; no FITS I/O yet. Prototype-validated (2″ offset → 0.036 mas); covered by
  `tests/test_align_solve.py` with a CRDS-free mock gwcs. No behavior change.
- **NIRCam `align` phase — centroid-only source detection.** New
  `nircam/align/detect.py` (`detect_star_centroids` / `detect_in_exposure`) finds
  point-source centroids on a detector's SCI image with `photutils.DAOStarFinder` —
  **centroids only, no aperture photometry**, so it structurally avoids JHAT's `-99.99`
  sky-annulus sentinel (which floods the matcher with fake constant-magnitude sources
  on CAMPFIRE's sky-subtracted frames). Returns `x, y` (0-indexed detector pixels) plus
  a PSF-fit brightness proxy (`flux`/`mag`), masking `DO_NOT_USE` DQ and off-detector
  pixels. WCS-free and `jwst`-free (reads SCI/ERR/DQ via `astropy.io.fits`). Standalone
  library module for the forthcoming align solve — not yet wired in; covered by
  `tests/test_align_detect.py`. No behavior change.
- **NIRCam `align` phase — triangle/asterism matcher.** New `nircam/align/` subpackage
  with `TriangleMatch`, a `tweakwcs` `MatchCatalogs` subclass that matches source
  catalogs by triangle *shape* (side ratios) — invariant to translation/rotation/scale,
  so it recovers correspondences with no prior on the WCS offset (the regime where the
  default 2d-histogram + nearest-neighbour matcher silently mis-aligns). Wraps
  `tristars.match_catalog_tri` (correspondence path only; the fit stays `tweakwcs`'s
  job). Color-free — magnitude is used only to cap each catalog to its brightest-N
  triangle vertices, never as a match constraint. Standalone library module for the
  forthcoming align solve — not yet wired in; covered by `tests/test_align_matcher.py`.
  No behavior change.
- **NIRCam `align` phase — exposure-association layer.** New `nircam/association.py`
  groups canonical exposure files into per-exposure `ExposureGroup`s keyed on the
  exposure token (`rootname.rsplit('_',1)[0]`), pooling every detector of one dither
  across the SW and LW filter directories (they share the token). Reuses
  `Field.get_exposure_files` so per-filter effective-skip (field `skip` + reviewer
  `excluded_exposures` + caller skip) is honored; classifies module/channel from the
  detector token; is imaging-only (grism is gated upstream) and reads filenames only
  (never opens a FITS). Standalone library module for the forthcoming `align` phase —
  not yet wired into orchestration; covered by `tests/test_association.py`. No behavior
  change.
- **NIRCam `align` phase — foundation scaffolding (no behavior change).** Registers
  the `CFP_ALGN` provenance keyword in the `NIRCAM` CFP keyset (immediately after
  `CFP_JHAT`, so `reset --from jhat` / `--from wcs_shift` also clears it — both mutate
  the WCS), opens the `[<field>.align]` per-field config namespace (`known_steps`), and
  declares the two dependencies the forthcoming adaptive astrometric align step will
  import (`tweakwcs>=0.8`, previously only transitive via `jwst`; `tristars==0.1`, the
  triangle/asterism catalog matcher). Nothing new runs yet — this is the pipeline-side
  foundation for the field-level `align` phase that will replace the JHAT-based
  `jhat`/`wcs_shift` alignment. No change to any output values.
- **NIRCam resample tile selection moved from config to a `--tiles` CLI flag.**
  Which mosaic tiles get drizzled is a runtime choice, not a processing
  parameter, so the undocumented `[nircam.resample].tile` config key is retired
  in favor of `--tiles` on `cfpipe nircam {resample,combine,run,check}` (variadic,
  e.g. `--tiles A1 A2`; default: all tiles in the field). The flag scopes the
  resample step *only* — the exposure/visit-level combine steps (`apply_mask`,
  `bad_pixel`, `outlier`) still run over the full field, so a tile built from a
  subset run is bit-identical to the same tile from a whole-field run (truncating
  outlier's cross-visit median pool would change edge pixels). `run` rejects
  `--tiles` unless the combine phase is selected. Covered by
  `tests/test_nircam_resample_tiles.py`. CLI ergonomics only; no change to mosaic
  pixel values.
- **NIRCam `jhat` accepts a single `refcat` in addition to `refcat_dict`.** A
  field that aligns every filter to the same reference catalog can now set
  `[<field>.jhat].refcat = "<file>"` instead of repeating that filename across a
  `[<field>.jhat.refcat_dict]` block. When both are given, `refcat_dict` entries
  win per-filter and `refcat` is the fallback for any filter it doesn't list.
  Resolution moved into a small `_resolve_refcat` helper (covered by
  `tests/test_nircam_jhat_refcat.py`). Config ergonomics only — for a given
  configuration the same catalog is passed to JHAT as before, so no change to
  aligned WCS or pixel values.
- **NIRSpec `stuck_closed_shutters.toml` entries now carry a `# hand` / `# web` /
  `# auto` provenance tag.** `write_stuck_shutters_toml` preserves the tag of each
  existing entry (via a new `provenance` arg) instead of collapsing it to untagged,
  and a new `load_stuck_shutters_tagged` reads the tags back out (the reader
  `toml.load` still ignores them). The stage2a / detect-stuck auto-detect callsites
  now thread tags through the rewrite, tagging freshly auto-detected entries `# auto`.
  This lets the new `campfire deploy nirspec pull-stuck-shutters` authority merge
  (`hand > web > auto`) survive an auto-detect rewrite — preserving hand entries,
  refreshing web entries from the DB, and letting auto fill gaps. Pure provenance
  plumbing: no change to which shutters are detected or dropped, or to extracted flux.
  (NIRSpec review loop, P7.)
- **NIRSpec canonical spectrum-exposure FITS now carry a `CFEXPGRP` primary-header
  card** recording the pipeline-computed `exp_group` (the sub-pixel-dither grouping
  id from `Observation.group_files`). Stamped by a final pass at the end of
  `run_stage2a`/`run_stage2b` (via `canonical.append_extras`, so it's additive and
  survives stage2b's MultiSlitModel re-save like `CFSCHEMA`). `exp_group` is not
  derivable from a single filename — it depends on the whole exposure set's dither
  pattern — so the stamp lets `campfire deploy` populate the web nods-renderer grid
  (`spectrum_exposures`) with the exact pipeline grouping. Additive provenance only:
  no change to pixel/flux values or file layout. (NIRSpec review loop, P4.)
- **NIRSpec rate-mask region strings now come from
  `reference/nirspec/<obs>/masks/*.reg`, not `observations.toml`.** The NIRSpec
  web review loop (design §3.5). `Observation.setup_workspace_directory` populates
  `manual_masks` by reading `.reg` files (one per `<exposure_root>_<detector>.reg`,
  DS9 image coords) from the observation's reference `masks/` dir, materialized by
  the new `campfire deploy nirspec pull-rate-masks` from the web editor's DB rows.
  The `observations.toml [<obs>.masks]` read path and the `workspace_dir/
  manual_masks/` mirror (`materialize_reg_files`) are removed; the local `mask
  edit` / `mask clear` writers now target the same reference `.reg` store. Only the
  *source* of the region string changes — the `apply_mask_dq` / `CFDQMASK`
  reversible DQ OR, `CFMASKSH` staleness, and `bkgsub_with_masks` / `ensure_fresh`
  auto-re-apply are unchanged, so a web-edited mask with a changed canonical hash
  still re-applies before bkg sub. No change to pixel/flux values for the same
  regions.
- **NIRCam expmaps now live in the canonical filter directory.** `cfpipe nircam
  expmap` writes each per-filter coverage map to
  `products/nircam/<field>/<filter>/expmap_<field>_<filter>_<stage>.fits` (with
  its diagnostic `.pdf` alongside) instead of a shared `<field>/expmaps/` dir;
  the combined `footprints_<stage>.reg` and metadata cache now sit at the field
  products root. This puts the expmap under the same `<field>/<filter>/` key
  shape as every other per-filter NIRCam product, so the deployed coverage map
  carries a real `filter` in the storage registry. Breaking file-location change
  for the expmap product only; pixel/flux values are unchanged (the `--out-dir`
  override now names the *base* products dir under which `<filter>/` subdirs are
  created). Categorized Infrastructure — no scientific-output change — though it
  does move where a product file lands.
- **NIRCam canonical exposures now carry `CMPFRVER` provenance.** `detector1`
  stamps the CAMPFIRE reduction version (+ `CMPFRTIM`) on each canonical
  exposure's primary header at creation, mirroring the mosaic stamp in
  `resample.py` (jwst already writes `CAL_VER` / `CRDS_CTX`, but not the
  CAMPFIRE version). This lets `campfire deploy` record real pipeline-version
  provenance for a mid-reduction `--draft` exposure deploy — before any mosaic
  exists — instead of leaving `deployments.cfpipe_version` NULL (admin audit
  2026-07-03, B2). Additive header card only; no pixel/flux change.
- **`cfpipe download --target` accepts comma-separated coordinates.** MAST's
  JWST search API resolves the top-level `target` field as either an object
  name or a *space*-separated `"RA Dec"` pair in decimal degrees (matching
  astroquery's `MastMissions`, which sends `f"{ra.deg} {dec.deg}"`). A
  comma-separated pair such as `--target 215.0,52.9` is not a valid name, so
  the resolver raised server-side and the whole search failed with an opaque
  `HTTPError: 500 Server Error` traceback. The download tool now folds an exact
  `"num,num"` coordinate pair into the space-separated form before querying
  (object names and already-spaced coords are untouched), MAST error bodies are
  surfaced instead of discarded by `raise_for_status`, and the `download`
  command catches `HTTPError` to print an actionable `--target`-format hint
  rather than a stack trace. **No change to scientific output** (download CLI
  ergonomics only).
- **`migrate_layout_212.py` now delegates to a shared migrator (#244).** The
  one-time `$CAMPFIRE_ROOT` re-org logic moved verbatim into the zero-dependency
  `campfire_layout.migrate` core, so the operator script and `campfire sync` run
  the exact same code (no drift between the two migration paths). The script is
  now a thin wrapper that keeps its pipeline-specific parts — root resolution,
  `observations.toml` loading, and the stale-`[paths]` warning — and its CLI
  (`--apply` / `--clean-intermediates` / `--root`), dry-run default, crash-safe
  JSONL manifest, and idempotent no-clobber behavior are unchanged. Enables
  `campfire sync` to detect the old layout and offer to migrate it in place.
  **No change to scientific output** (a filesystem/CLI refactor only).
- **Canonical format-version keyword (`CFSCHEMA`, epic #210 B-track prereq).**
  Every NIRSpec canonical spectrum-exposure now carries an integer `CFSCHEMA`
  card (value `1`) stamped at birth in `_finalize_canonical`, self-identifying
  the on-disk layout so a future format migrator can locate old-layout files. It
  is deliberately *not* a `CFP_*` provenance card — it tags the file format, not a
  processing step, so `cfpipe nirspec reset` never strips it, and it rides through
  stage2b's `MultiSlitModel` re-save via the jwst `extra_fits` round-trip. A file
  with no `CFSCHEMA` is byte-format identical to a `v1` file, so
  `canonical.read_schema_version` reads "absent" back as `1`; the keyword only
  discriminates once it increments. **No change to scientific output** (a header
  keyword only). Bumped only when the canonical layout itself changes.
- **Layout & key contract (`campfire_layout`, #213, PR-2 of epic #210).** The
  `$CAMPFIRE_ROOT/` directory tree — previously a three-way contract re-derived
  independently in the pipeline, the deploy/download client, and the web portal —
  is now owned by one tested, zero-dependency package (`layout/campfire_layout/`,
  mirrored in TypeScript at `web/lib/layout.ts`). It is the single authority for
  every product's local path, its storage key, the key↔path bijection, and a
  per-tree lifecycle class; a shared golden fixture
  (`layout/conformance/layout_golden.json`) keeps the python and TS arms in
  lockstep. Pipeline workspace/raw/reference/cache path construction
  (`config.resolve_paths`, `Observation.setup_workspace_directory`,
  `Field.setup_workspace`, `common.query._output_path_for`) now routes through
  the module. **No change to scientific output**; the local tree shape is
  unchanged (it encodes the #212 PR-4 layout). Fixes two latent bugs the swaps
  surfaced: the download/sync client wrote/read `products/<obs>/` without the
  PR-4 `nirspec/` segment, and the raw-NIRSpec download writer and the
  Observation reader are now single-sourced on one partition key. `campfire-layout`
  is a new dependency — install it first (`pip install -e ./layout`).
- Provenance is now carried verbatim from the FITS primary header through to the
  catalog and Python client, fixing four ways it was dropped or distorted
  (closes #202). (1) `cfpipe_version` is the single pipeline-version string,
  read from `CMPFRVER` — it replaces the redundant `reduction_version` column
  (collapsed in both `spectra` and `deployments`), so a `[pipeline].version`
  override now reaches the catalog instead of being recomputed from a
  config-less package `__version__`. (2) `CMPFRTIM` is stamped as UTC ISO-8601
  (was naive local time) and read into a new per-spectrum `spectra.reduced_at`;
  `deployments.reduced_at` is the **earliest** `CMPFRTIM` across an observation's
  products, so re-running `summary` on unchanged pixels no longer advances it to
  "now". (3) `get_spectra_for_sync`, the local SQLite store, and the `Spectrum`
  model now carry `cfpipe_version` / `crds_context` / `jwst_version` / `date_obs`
  / `reduced_at`, with new `query_spectra(crds_context=, cfpipe_version=,
  reduced_after=)` filters and a `SpectrumCollection.provenance()` lens that
  flags calibration-heterogeneous samples. (4) `deploy` warns when one
  observation ships mixed CRDS contexts. **Output-format note for the release
  manager:** the summary ECSV schema changed (`reduction_version` → `cfpipe_version`,
  new `reduced_at` column; deploy reads old ECSVs via a fallback), and the local
  client store `SCHEMA_VERSION` bumped 4→5 (forces a one-time delete + re-sync).
  No pixel/flux values change. Tests: `pipeline/tests/test_provenance_reader.py`,
  `python/tests/test_provenance.py`, plus store/deploy round-trip coverage.
- NIRCam `skyfit.fit_sky` now takes `box_size` / `filter_size` (the striping
  2D-background detrend exposes them via `subtract_background_box` /
  `subtract_background_filter`), and a byte-order guard prevents a corruption
  bug: the bottleneck-accelerated path used to `byteswap(inplace=True)` then
  re-`view` the input, which corrupted native-byte-order arrays in place (the
  cal-frame `fitdata` is native) and produced garbage background → ±100s in the
  output SCI. It now casts a copy to native order only when needed. Regression
  test in `tests/test_nircam_skyfit.py`.
- NIRCam `detector1` exposes `clean_flicker_noise_opts` — a passthrough merged
  over the JWST `clean_flicker_noise` step defaults (e.g. `fit_method`,
  `background_method`), used only when `clean_flicker_noise = true`. Enables the
  cfn comparison arms; no effect on the default config (cfn off).
- NFS cache tier for the NIRCam pipeline (PR 1 of
  `docs/design-nircam-exposure-major.md`; findings H4/H5/M2/M9 of
  `docs/nfs_audit.md`). No change to pixel values or reference selection —
  verified by the parity/equivalence checks noted below.
  - Per-worker reference-data caches: wisp templates are read once per worker
    instead of 5x per exposure (`wisp._load_template`, lru, NaN-cleaning in
    the cache, exposure-specific masking on a copy); flat references are
    cached as pristine `FlatModel`s with a deep copy handed to each
    `do_correction` call (jwst mutates the flat it is given, so the cache
    never exposes a mutated model); per-detector bad-pixel masks are read
    once per worker (`bad_pixel._load_fl_mask`). Caches die with each step's
    worker pool, so rebuilt references are always re-read on the next step.
  - Detector-major dispatch ordering for per-exposure steps
    (`orchestrate._detector_sorted`): `Pool.map` chunks become
    detector-contiguous so the per-detector caches hit instead of thrash.
    Tasks are independent; only log ordering changes.
  - CRDS cold-fetch races are closed at the source rather than avoided. The
    two direct `crds.getreferences` calls outside stpipe — the in-memory flat
    lookup in `steps/_flat.resolve_flat` and the prefetch warm-up — now take
    the global `crds.cache` lock, the same lock stpipe holds for its own
    lookups. A worker that hits a cold reference downloads it once while the
    others block and then find it already cached (CRDS double-checks existence
    inside the lock). The serial prefetch is therefore a pure warm-up, not a
    correctness requirement: it reads each uncal header once (both the
    detector1 and image2 dedup keys come from one `getheader`) and skips
    exposures whose detector1/image2 output already exists, so re-running a
    finished field no longer pays the multi-minute NFS header scan. Reference
    selection is unchanged.
  - `memmap=False` on FITS opens that read whole arrays or only headers
    (steps, drizzle/outlier inputs, manifest hashing, CFP/status header
    probes, geometry/S_REGION scans): NFS serves one sequential read far
    better than memmap's page-faulted small reads. Hash values are unchanged
    (`do_not_scale_image_data` still reads raw stored bytes).
  - `cfpipe --version` is resolved lazily: the four git subprocesses
    (including a `git status` walk of the pipeline subtree on NFS) no longer
    run at module import on every cfpipe invocation.
- NIRCam CLI startup is now proportional to the work being run, not to the
  whole step catalog. `orchestrate.py` previously imported all 14 step modules
  at module top, so every `cfpipe nircam` invocation — including `--help` and a
  `combine` run that touches none of the process-phase steps — eagerly imported
  `photutils.segmentation` (via `wisp`/`striping`) and `matplotlib` (via
  `outlier`). On cluster NFS that was ~140s for photutils + ~40s for matplotlib
  of pure startup latency before the first log line. Step workers are now
  imported lazily inside their runner functions (only when a phase actually
  dispatches the step), and the headless matplotlib backend is selected via
  `MPLBACKEND=Agg` in `_thread_caps` instead of an eager
  `import matplotlib; matplotlib.use('Agg')` in each CLI module. No change to
  outputs or step behavior; `import campfire_pipeline.nircam.cli` now loads zero
  step modules and zero heavy scientific deps.
- NIRCam `resample` now recovers split-extension files after an interrupted
  run. Previously the `_sci/_err/_wht/_srcmask` split was gated solely on
  `needs_rebuild`, which only checks for the `_i2d.fits` mosaic. If a prior run
  produced the i2d but crashed before splitting, a re-run found the i2d present
  and inputs unchanged, took the up-to-date branch, and skipped splitting — so
  the extension files (and their `_latest_` symlinks) were never created
  without a manual `--overwrite`. The step now detects missing extension files
  for an otherwise up-to-date tile and re-splits from the existing i2d (no
  re-drizzle, no bkgsub redo). SRCMASK is only re-split when the i2d actually
  carries that extension.
- NIRCam `jhat` WCS-alignment step no longer aborts the entire `process` run
  on exposures near/over the edge of the reference-catalog footprint. Two
  distinct jhat crash modes were taking down the whole run (one bad exposure
  killed the other 1600+):
  - *Zero refcat overlap.* When no refcat sources land on the detector, jhat
    skips its matching steps leaving `refcat_xcol` unset, then indexes
    `phot.t[None]` and raises a bare `KeyError(None)`. `jhat_step` now catches
    that specific signature, leaves the input WCS untouched, and stamps
    `CFP_JHAT=NO_REFCAT_OVERLAP` so the exposure reads as
    intentionally-not-aligned and isn't retried every run.
  - *Degenerate diagnostic plot.* jhat's dx/dy plotters compute a NaN axis
    limit from a degenerate best-match panel (few matches, common at the
    footprint edge) and raise `ValueError: Axis limits cannot be NaN or Inf` —
    sometimes *after* a perfectly good WCS solution has already been written,
    so the crash discarded a valid alignment. The plots are diagnostic-only,
    but jhat gates them on several independent flags not all reachable through
    `align_wcs`, so the `saveplots` config flag alone can't suppress them.
    Diagnostic plotting now defaults to off and is enforced by no-op'ing jhat's
    plot functions at the source; the affected exposures align normally. Plots
    re-enable per-field with `[<field>.jhat].saveplots = true` (restoring the
    crash risk on edge exposures).
  Net effect: the `process` run completes, edge exposures with real refcat
  coverage are aligned and included, and only the truly-uncoverable ones are
  skipped (and recorded as such). Genuine alignment errors still propagate.
- `Observation.load` now validates the observations.toml `program` field
  against `programs.toml` (when present): if the value is not a known program
  *slug* it raises immediately, with a hint when the value matches a program
  *name* instead. Previously a slug/name mix-up was silently baked into the
  ECSV `program_slug` metadata and only surfaced much later at deploy time as
  a cryptic Supabase row-level-security error.
- NIRCam campfire-native drizzle (`resample.implementation = "campfire"`): a
  tile no longer aborts with `ValueError: No or too few valid pixels in the
  pixel map` when a selected exposure only partially overlaps it. The pixmap
  was built with `output_wcs.invert(ra, dec)` at its default
  `with_bounding_box=True`, which returns NaN for every input pixel mapping
  outside the output WCS bounding box. cdriz (`drizzle` 2.x) raises on *any*
  NaN in the pixmap, so an exposure that merely grazes a (rotated) tile — e.g.
  a COSMOS exposure overlapping tile `B2` by ~2 pixels at a corner — crashed
  the entire drizzle. The inverse is now called with `with_bounding_box=False`,
  producing a finite, geometrically-continuous pixmap; cdriz drops off-frame
  pixels through its normal output-bounds clipping while keeping correct kernel
  geometry at the tile edge, and overlap detection (`_output_bbox_in_tile`) now
  keys off pixels mapping *inside* the frame rather than finite ones. Replacing
  the NaNs with an out-of-frame sentinel was rejected: cdriz derives each
  pixel's drizzle footprint from neighbouring pixmap entries, so a sentinel
  poisons the geometry and silently zeroes the whole exposure's contribution.
  Output for tiles that already built is unchanged (any exposure that
  previously succeeded had an all-finite pixmap, computed identically here).
  The default `jwst` implementation was never affected.
- NIRCam campfire-native drizzle (`resample.implementation = "campfire"`): the
  output mosaic i2d now carries the same header metadata as a jwst
  `Image3Pipeline` product. Previously `_write_i2d_fits` built a blank
  `ImageModel` and set only the WCS + exposure time, so the i2d (and the
  split `_sci/_err/_wht` files derived from its SCI header) were missing
  `BUNIT`, `PIXAR_SR`/`PIXAR_A2`, `PHOTMJSR`/`PHOTUJA2`, all instrument/program/
  target identity, exposure timing, and the HDRTAB provenance table — 220
  PRIMARY and 39 SCI keywords absent vs. the jwst path on real rj0911 data.
  The drizzle now feeds each contributing input through
  `jwst.model_blender.ModelBlender` (reusing the open already done per input)
  and `_apply_output_metadata` finalizes the blend into the output model.
  `PIXAR_SR`/`PIXAR_A2` are recomputed for the output pixel scale (copying the
  native value would bias MJy/sr → Jy/pixel by the scale ratio squared, ~4× at
  30 mas); `BUNIT`/`PHOTMJSR`/`PHOTUJA2` are per-steradian and ride along
  unchanged; `WCSAXES`/`CUNIT`, `NDRIZ`, `PXSCLRT`, and `S_REGION` are set for
  the resampled grid. SCI/ERR header parity with jwst is now complete except
  for `VELOSYS` (a radial-velocity keyword irrelevant to imaging); `S_OUTLIR`/
  `S_SKYMAT` are intentionally left unset because campfire runs its own outlier
  and background steps rather than jwst's. Pixel/flux/ERR array values are
  unchanged. Controlled by the new `resample.blendheaders` knob (default true);
  the `jwst` implementation is unaffected.
- `cfpipe --version` now reports the same live, git-derived version as
  `cfpipe info` (via `get_reduction_version()`) instead of the package
  metadata frozen at install time. Previously the two could diverge in a
  checkout — `--version` showed the last-installed tag (e.g. `0.5.1`) while
  `info` showed the live `0.5.2.devN+g<sha>`. The version stamped into output
  FITS headers is unchanged; only the `--version` display source moved.
- Multiprocessing start method is now platform-aware: `forkserver` on Linux,
  `spawn` on macOS. The earlier blanket `forkserver` switch (added to fix
  `ENOMEM`-at-fork on candide) also forced macOS off its safe `spawn` default,
  and `forkserver` still `fork()`s its workers — unsafe on macOS, where Apple's
  threaded frameworks and cv2's `parallel_for_` pool deadlock in the child. The
  symptom was the NIRSpec stage-1 jump step hanging (`S` / 0% CPU) at "Flagging
  Snowballs", since stcal's snowball flagging calls into cv2. macOS has no
  `ENOMEM`-at-fork concern, so `spawn` is both safe and sufficient there;
  candide keeps `forkserver` and its preload list unchanged.
- `cfpipe download` no longer aborts the whole run when a single MAST
  `/list_products` batch exhausts its retries. `list_products_batched`
  previously called `fut.result()` directly inside `as_completed`, so one
  batch that timed out after its per-request retries propagated the
  exception and discarded every batch that had already succeeded — on a large
  NIRCam program (e.g. 5893, 1521 filesets / 61 batches) a single slow
  response near the end threw away ~30 minutes of completed work, and the
  re-run started from scratch. Failed batches are now isolated per-future and
  retried in up to `max_rounds=3` successive rounds; only if batches still
  fail after the last round does it raise a descriptive `RuntimeError`
  (reporting the failed batch/fileset counts) instead of a raw `ReadTimeout`.
  Per-request backoff sleeps also gained ±1s of jitter so the parallel
  workers don't retry in lockstep against an overloaded endpoint. No change
  to which products are returned on success.
- NIRSpec file ingest no longer crashes with `KeyError: 'NOD_TYPE'` on
  programs whose exposures omit the `NOD_TYPE` primary-header keyword (seen in
  some Cycle 1 programs). `Observation` table building (`observation.py`) and
  the stage-3 exposures table (`stage3.py`) now read it through a shared
  `read_nod_type` helper that falls back to `3-SHUTTER-SLITLET` (the canonical
  `N-SHUTTER-SLITLET` form for a 3-shutter slitlet) and logs a warning naming
  the offending file. Files that already carry `NOD_TYPE` are unaffected.
- NIRSpec `discover_files` no longer crashes with `KeyError: 'PRIDTPTS'` /
  `KeyError: 'SUBPXPTS'` on programs whose exposures omit the dither
  point-count keywords (issue #415, seen in program 1210 — the same Cycle 1
  blind spot as `NOD_TYPE` above). The failure hit stage2a before unit fixing,
  so the observation never got off the ground. Both keywords now go through
  `read_primary_dither_points` / `read_subpixel_dither_points`, which default
  to 1 (no dithering beyond the nod pattern) and log a warning naming the file;
  `stage3.py`'s exposures table uses the same helper. Two robustness details
  copied from the jwst association rules, which have handled these keywords
  defensively since JP-1802: `SUBPXPTS` falls back to the pre-2021 spelling
  `SUBPXPNS` (renamed in jwst 0.18.2, PR #5618) before defaulting, and a value
  of `0` is rejected rather than trusted (SDP wrote `SUBPXPTS = 0` for some
  NIRSpec modes until Build 9.0 / SDP 2022.4). Files carrying usable values are
  unaffected — no change to grouping, background pairing, or pixel values.

## v0.5.1 — 2026-05-27

### Infrastructure
- Pipeline version resolution (`campfire_pipeline.common.version`) now
  recounts the distance from the last `pipeline-v*.*.*` tag using
  `git rev-list <tag>..HEAD --count -- pipeline`, so the version stamped
  onto reduced data (`CMPFRVER`, `spectra.cfpipe_version`) reflects only
  commits that touched `pipeline/`. Previously the distance came from
  `git describe --long`, which counts every commit on the branch — any
  `web/`, `python/`, `supabase/`, or `scripts/` activity bumped a
  bit-identical reduction from `0.5.0` to `0.5.1.devN+gSHA`, tripping
  the `campfire deploy` warn-and-confirm prompt for "unreleased" data.
  The dirty flag was already pipeline-scoped (issue #135); this closes
  the matching gap for the distance counter. The `setuptools-scm`
  configuration in `pyproject.toml` is unchanged — it only feeds the
  build-time stamp in `_version.py`, which the runtime resolver only
  reads as a last-resort fallback.

## v0.5.0 — 2026-05-21

### Calibration
- NIRCam stage 1 no longer runs `snowblind.SnowblindStep` after `Detector1Pipeline`.
  The jump step is already configured with `expand_large_events=True`,
  `sat_required_snowball=False`, `expand_factor=2.2`, `sat_expand=2`, and
  `mask_snowball_core_next_int=True` (4000 s), which detects and dilates large
  cosmic-ray clusters at the groupdq level — covering the same cases as
  `SnowblindStep` (and more aggressively, since groupdq flags exclude affected
  groups from the ramp fit and propagate flagging across integrations). The
  `remove_snowballs` orchestrator step and the `[nircam.stage1.remove_snowball]`
  config block are removed. `snowblind` remains a dependency for
  `PersistenceFlagStep` in the persistence step.

### Algorithm
- NIRCam ``striping``, ``diag_striping``, and ``sky`` steps — fit/sample
  masks now use only the ``DO_NOT_USE`` bit instead of ``dq > 0``.
  Informational DQ bits (``JUMP_DET``, ``UNRELIABLE_BIAS``, ``NO_LIN_CORR``)
  flag pixels that have already been corrected and are still usable for
  background and striping estimation. On most exposures this reduces the
  fit mask from ~20% to ~3% of pixels; on rare anomalous frames where
  jump detection flags >97% of pixels (e.g. some MEDIUM8/NGROUPS=9 bright-
  target MSATA parallels) the previous behavior masked the entire frame
  and the 2D ``Background2D`` fit raised. Fixed sites: ``striping.py``
  (per-amp horizontal/vertical fit mask), ``diag_striping.py`` (diagonal
  stripe fit mask, applied at iter-1, after srcmask filter, and after
  per-iter SRCMASK rebuild), ``sky.py`` (sky pedestal Gaussian sample).
- NIRCam ``diag_striping`` step — substantial rewrite of the iteration,
  amplitude estimator, and angle metric:
  - **Column blending bug fix**: ``_column_weights`` now ramps each
    strip's weight across the *full* overlap region (previously only
    over ``overlap // 2`` on each side). Adjacent strips' weights are
    now complementary, giving a constant unit weight sum across the
    overlap (a true partition of unity). The old behavior produced a
    kink at the strip boundary when adjacent per-bin amplitudes
    differed — visible as residual edges at strip seams when amplitude
    varied sharply (e.g. near a bright off-axis source).
  - **Global per-bin median fallback** in
    ``diagonal_stripe_model_blended``: when every strip covering a
    pixel has too few unmasked values in that pixel's bin (below
    ``min_pixels``), the model falls back to the global per-bin median
    (computed across all strips combined) instead of silently emitting
    zero. The previous behavior left stripes untouched at exactly the
    rows where SRCMASK had eaten the brightest pixels — a
    self-reinforcing trap once iteration started rebuilding the mask
    on the (still-bright) residual.
  - **Strip-blended applied every iteration**, not just iter 2+. The
    earlier global-only iter 1 was a guard against the SRCMASK-eats-
    stripe-peaks trap, but the global per-bin median fallback inside
    ``diagonal_stripe_model_blended`` already covers that case
    (pixels whose every covering strip lacks ``min_pixels`` in a bin
    get the global estimate). A global-only first pass meanwhile
    under-corrects when scattered-light amplitude varies across
    strips — exactly the regime the strip-blended model was added to
    handle. Under ``n_iterations >= 2``, iter 2+ rebuilds SRCMASK on
    the running residual (default when ``n_iterations > 1``) so
    stripe peaks initially flagged as sources are released as the
    amplitude bleeds into the running model. θ stays fixed at iter
    1's optimum: re-scoring on a cleaned residual gives a flat score
    landscape, so argmin walks rather than locks. Per-iteration
    diagonal and H+V contributions accumulate into single cumulative
    models.
  - **Angle metric**: scoring switched from ``MAD²(residual)`` of a
    global per-bin median to ``-Var(M(θ))`` on the strip-blended model
    image. Same argmin by total-variance decomposition
    (``Var(D) = Var(M) + Var(D−M)`` with the residual-cross-term
    independent of θ for fixed mask), but the score is the captured
    signal itself — sharper minimum and decoupled from the θ-
    independent un-modeled-source-residual floor. The score model now
    matches the applied model (strip-blended with the configured
    ``column_width``/``overlap``/``max_strip_delta_ratio``), so the
    angle search rewards exactly the model the pipeline will subtract.
  - **Robust per-bin clip**: ``_per_bin_clipped_median`` now uses an
    inlined ``mad_std = 1.4826 * MAD`` threshold instead of bespoke
    ``np.std``-based clipping. Non-robust ``np.std`` is inflated by
    the very SRCMASK leakers the iteration is meant to reject — for
    small per-bin N, a few stripe-peak leakers float the clip
    threshold above themselves, defeating the rejection. Inlined
    rather than calling ``astropy.stats.sigma_clipped_stats`` per bin:
    that helper has ~50–100 µs of per-call machinery overhead and we
    call it ~500 K times per exposure (n_bins × n_strips × n_angles).
  - **``maxiters`` threaded** from ``[nircam.diag_striping].maxiters``
    all the way through ``diagonal_stripe_model{,_blended}`` →
    ``_per_bin_clipped_median`` (previously hardcoded to 2 in the
    helper, so the config knob only affected the H+V residual fit).
  - **Scoring perf**: angle scoring (a) skips the global per-bin
    median fallback (``compute_fallback=False``) since NaN model
    pixels are filtered from the score anyway; (b) skips the
    cross-strip regularizer (``regularize=False``) since it
    compresses ``Var(M)`` slightly without shifting argmax; (c)
    reuses the output buffer as the ``np.divide`` target instead of
    allocating a (H, W) ``float64`` copy per call; (d) hoists the
    θ-independent masking pass (``np.where(mask | ~isfinite(data))``)
    out of the angle loop in ``_coarse_fine_search`` so it runs once
    instead of once per angle.
  - **NaN preservation**: pre-existing NaN pixels in the input SCI now
    propagate through to the corrected output unchanged (with the
    DO_NOT_USE bit still set). The previous behavior overwrote them
    with 0, silently changing pixel values relative to the post-sky
    upstream snapshot.
  - **Skip-condition gating** (new, default on via ``skip_abs_range``):
    after the angle search, exposures whose -Var(M(θ)) curve provides
    no meaningful stripe signal skip the subtraction entirely. Two-tier
    OR (empirically derived from the F356W UDS audit of 306 exposures
    in ``scripts/diag_striping_score_audit.py``):
      - ``abs_range < skip_abs_range`` (default 1e-7): the score curve
        is essentially flat at any θ — no real stripe geometry to fit.
      - ``abs_range < skip_abs_range_at_edge`` (default 2e-7) AND the
        optimum θ within ``skip_boundary_dist`` (default 0.3°) of the
        search-range boundary: the search hit a wall with no interior
        minimum. The flat-tier alone would let these through.
    Skipped exposures write ``CFP_DIAG = 'SKIPPED: <reason>; would-be
    theta=..., range=[...]'`` so the decision is auditable, and the
    diagnostic PDF still renders with a ``[SKIPPED]`` title annotation
    showing the flat or boundary-walked score curve. The canonical
    SCI is bit-identical to the post-sky input on skip (apart from
    the CFP_DIAG header and any new DO_NOT_USE flagging for NaN). Set
    ``skip_abs_range = 0`` (and the at-edge pair) to disable. Reapply
    on a different field requires re-auditing — defaults are tuned to
    UDS data character, not universal.
  - **Stripe-aware SRCMASK filter** (new, default on via
    ``unmask_stripe_aligned``): after θ is determined, connected
    components in the SRCMASK whose principal axis lies within
    ``stripe_angle_tol_deg`` of θ and whose aspect ratio exceeds
    ``stripe_aspect_min`` are unmasked before the per-bin median fit
    (and after every iter 2+ SRCMASK rebuild). The ``striping``
    masking pass uses a 25-px Gaussian smooth after a 40-px ring-
    median that occasionally connects a bright scattered-light
    stripe into a "source"; once masked, the diagonal bin running
    along that stripe loses every unmasked pixel, the per-bin
    median collapses to the (also-empty) global-median fallback,
    and the stripe survives the subtraction intact. The filter
    targets that failure mode without releasing genuine compact
    sources (round components fail the aspect test) or off-axis
    elongated galaxies (axis-orientation gating). Provenance:
    ``unmask_aligned=1(ar=...,tol=...)`` in ``CFP_DIAG``.
  - Provenance recorded as ``niter=N`` in ``CFP_DIAG``.
- NIRCam ``wcs_shift`` step (new, opt-in): applies a per-rule bulk
  astrometric shift to the GWCS via ``jwst.tweakreg.utils.adjust_wcs``
  before ``jhat``, for visits whose pipeline astrometry lands outside
  JHAT's source-matching radius. Rules live as an array of tables under
  ``[[<field>.wcs_shift]]`` in ``fields.toml`` (``files`` rootname globs,
  optional ``filters``, ``delta_ra``/``delta_dec``/``delta_roll``/``scale``).
  The original GWCS is stashed in a ``WCS_BAK`` FITS extension on first
  apply and restored before re-applying on ``--overwrite``, so the step
  is declarative — config specifies the desired shift, on-disk state is
  brought into agreement. Provenance recorded in ``CFP_SHFT`` between
  ``CFP_VAR`` and ``CFP_JHAT``. No-op for fields without rules.
- NIRCam ``diag_striping`` step (new, opt-in): subtracts scattered-light
  diagonal stripe artifacts caused by off-axis bright stars. Runs after
  ``sky`` (so the data is flat-corrected and pedestal-subtracted, which
  the cross-strip ``max_strip_delta_ratio`` regularization needs to be
  meaningful — a fractional constraint against a non-zero pedestal is
  effectively unconstrained), before ``variance``. Reads the source mask
  from the ``SRCMASK`` extension that ``striping`` writes and that
  ``image2``/``edge``/``sky`` carry through. Coarse + fine grid search over θ scored by the
  residual MAD² of a global per-bin median; applies a strip-blended
  per-bin median at the optimal θ to capture spatial amplitude variation;
  re-fits horizontal + vertical 1/f residuals via a new
  ``fit_residual_striping`` helper extracted from ``striping`` (pure
  refactor — no change to ``striping`` behaviour). Provenance recorded
  in ``CFP_DIAG``. Disabled by default; enable per field with
  ``[field.diag_striping].enabled = true`` and tune
  ``theta_min``/``theta_max`` to the field's scattered-light geometry.
- NIRCam ``diag_striping``: default ``column_width`` raised from 256 to
  512 so each strip is one NIRCam amplifier (4 strips per SCA), with
  ``column_overlap`` defaulted to 0 (no inter-strip blending — strips
  align cleanly with amp boundaries). New ``max_strip_delta_ratio`` knob
  (default 0.3) regularizes the per-bin amplitude across adjacent amps
  via iterative pair projection — caps ``|M[k+1,b] - M[k,b]| ≤ ratio ·
  max(|M[k,b]|, |M[k+1,b]|)`` per diagonal bin so the spatial amplitude
  variation across amps stays smooth without letting any single amp's
  per-bin median run wild from a single bright source. Bin indices are
  now computed once on the full image rather than per-strip so bin ``b``
  refers to the same diagonal in every strip — required for the
  cross-strip constraint to be meaningful. Set
  ``max_strip_delta_ratio = 0`` to disable.
- NIRCam ``bad_pixel`` step: now disabled by default, only stacks the
  DO_NOT_USE bit (not all DQ bits), and defaults to a stricter
  ``threshold = 0.8``. The previous behaviour — flagging any pixel
  with *any* nonzero DQ bit in ≥20% of exposures as permanently bad
  — was adapted from a many-exposure COSMOS-Web reduction and
  over-rejected in the small-N regime: transient flags like JUMP_DET
  (cosmic rays, ~4–5%/exposure), SATURATED, and PERSISTENCE were
  promoted to permanent DO_NOT_USE, producing per-cal NaN fractions
  of ~20% in fields with only a handful of exposures per filter.
  Behaviour now: (1) the orchestrator skips the step unless
  ``[nircam.bad_pixel].enabled = true`` (intended to be opted in
  for COSMOS-style fields); (2) only the DO_NOT_USE bit (bit 0) is
  considered when stacking, so transients can no longer accumulate;
  (3) the threshold is normalised by the count of contributing
  exposures (was ``np.max(arr)``), making the threshold a true
  exposure fraction. Existing static defects are already covered by
  CRDS DQ in cal files, so disabling this step does not regress
  bad-pixel rejection — it only removes the over-counting.
- NIRCam tile WCS: ``Field.get_tile_wcs`` now converts the ``crpix``
  declared in ``fields.toml`` (FITS 1-indexed, the natural convention —
  ``(NAXIS+1)/2`` lands at array centre) to 0-indexed before returning.
  Both ``stcal.alignment.util.wcs_from_sregions`` (campfire-native
  drizzle) and ``jwst.resample.resample_step`` (jwst-path drizzle)
  document their ``crpix`` argument as 0-indexed; the previous
  pass-through introduced a constant +1-pixel astrometric offset on
  every mosaic. ``ResampleImage.update_fits_wcsinfo`` adds the +1 back
  when serialising to FITS-WCS, so the published ``CRPIX`` matches the
  user's intent and existing reference mosaics for the same tile. All
  mosaics produced before this fix carry a one-pixel sky offset
  relative to their declared ``crval`` and need to be re-drizzled.
- NIRCam mosaic resample now sets SCI=NaN at WHT=0 pixels in the final i2d
  before extension splitting (`steps/resample.py`), matching the ERR
  convention. The drizzle output already initialises SCI=0 at uncovered
  pixels, but `bkgsub` subtracts a smooth background everywhere, leaving
  small nonzero residuals there; the explicit NaN-fill makes the
  "no coverage ⇒ no signal" state unambiguous in the published
  `_sci.fits` and `_i2d.fits`, and matches ERR=NaN at the same pixels.
- NIRCam campfire-native drizzle (`drizzle.drizzle_tile` →
  `_write_i2d_fits`) now calls
  `jwst.resample.resample.ResampleImage.update_fits_wcsinfo(model)`
  before `model.save()`, populating `model.meta.wcsinfo` (CRPIX/CRVAL/
  CDELT/PC/CTYPE) directly from the gwcs's forward-transform parameters.
  `model.save` then serialises those into the SCI extension header in
  the standard PC+CDELT form a jwst i2d carries. Previously the campfire
  path wrote the gwcs only into the asdf-in-fits extension and left the
  SCI header without any legacy FITS-WCS keys, so DS9 (and astropy.wcs)
  saw no celestial WCS at all on campfire-path mosaics. Using the
  canonical jwst helper (rather than re-deriving keys ourselves)
  guarantees byte-equivalent encoding to a reference jwst pipeline
  i2d for the same geometry.
- NIRCam outlier detection's cross-visit overlap padding is now
  scoped to the same JWST program by default. The previous behavior
  (any spatially-overlapping exposure regardless of program) is
  available behind `[nircam.outlier].cross_program_overlap = true`.
  Motivation: in heavily-observed footprints (e.g. COSMOS-Web center
  in F200W where many programs dither over the same area), the
  cross-program padding caused each CRF to be drizzled once for its
  own visit plus once for every other program's visit it overlapped,
  driving an N²-ish redundant-drizzle cost. Intra-program scoping
  removes that scaling problem; CR statistics within the program
  (the only median pool that contributes to that program's
  exposures) are unchanged.

- NIRCam outlier detection has an opt-in campfire-native drizzle path
  (`[nircam.outlier].implementation = "campfire"`) in
  `nircam/outlier_detect.py:outlier_detect_for_visit`. Same per-visit
  grouping, intra-program scoping, manifest conventions, and
  `CFP_OUT` semantic as the jwst path; the drizzle/median/blot
  routine routes through campfire's bbox-sliced
  `drizzle.drizzle_tile_singles` + `stcal.MedianComputer` instead of
  `Image3Pipeline`'s stcal Resample. The per-visit intermediate WCS
  is built via `wcs_from_sregions` with `pscale=None`, `rotation=None`
  (input native scale, ref-input rotation — the same convention
  `jwst.outlier_detection` uses internally), so the drizzle/blot
  roundtrip preserves PSF cores rather than smearing them through a
  fixed-rotation tile grid. CR flagging still goes through the
  upstream `flag_resampled_model_crs` two-pass SNR scheme. Default
  stays `"jwst"` until COSMOS-scale validation confirms the speed and
  flagging-quality trade.

  Replaces the dead-end per-tile path that briefly lived under
  `outlier_step_per_tile` / `outlier_detect_for_tile` — the per-tile
  framing forced the median onto the science tile WCS, which both
  inflated per-input drizzle scaffolding (full-tile output buffers
  per input) and degraded PSF-core preservation in the blot
  roundtrip due to rotation/pscale mismatch with the inputs. The
  per-visit framing fixes both. The bbox-sliced `drizzle_tile_singles`
  primitive that came out of that work is retained and reused.

  Helpers extracted to `nircam/geometry.py:select_overlapping_files`
  (deduplicated from `steps/resample.py` and `manifest.py`) and
  `nircam/drizzle.py:_prepare_drizzle_input` /
  `_add_image_kwargs` (shared between `drizzle_tile` and
  `drizzle_tile_singles`).
- NIRCam stage-3 resample now has an opt-in campfire-native drizzle path
  (`[nircam.resample].implementation = "campfire"`) that replaces
  `jwst.pipeline.calwebb_image3.Image3Pipeline` with a direct
  `drizzle.resample.Drizzle` loop in `nircam/drizzle.py`. The structural
  win over `stcal.resample.resample.Resample` is the **variance trick** —
  a single persistent accumulator is filled by drizzling
  `var_total · wht` weighted by `wht`, with the final ERR computed as
  `sqrt(outvar / outwht)`. This replaces stcal's three transient
  per-component variance drizzles plus full-tile Python masked
  accumulator updates (the `wsum[mask] = ...` loops at COSMOS-Web tile
  size were the dominant per-tile cost).

  The output WCS is built via `stcal.alignment.util.wcs_from_sregions`
  using the campfire-supplied `(crpix, crval, shape, rotation,
  pixel_scale)` from `Field.get_tile_wcs`. The i2d FITS is written
  through `stdatamodels.jwst.datamodels.ImageModel` so the
  `SCI`/`ERR`/`WHT`/`CON` HDU layout matches what `bkgsub` and the
  extension splitter consume; per-component `VAR_*` extensions are
  intentionally not written (nothing in pipeline/, python/, or web/
  reads them from i2d files).

  Validation on rj0911 venus f277w (60mas, 8 inputs, 23 MP): SCI, WHT,
  and coverage are bit-exact (modulo float32 accumulation order). ERR
  is systematically ~5% larger than stcal's ERR at the median because
  the trick computes the canonical kernel-weighted estimator
  `V = (Σᵢ kᵢ wᵢ² varᵢ_total) / (Σᵢ kᵢ wᵢ)²` while stcal computes a
  per-component sum `Σ_xx wsum_xx / (wt² · pixel_scale_ratio²)` after
  drizzling each `sqrt(varᵢ)` separately. The bias is concentrated at
  low-coverage edges (1.13× at p25 WHT) and uniform at ~1.03× in
  well-covered regions; nearly zero correlation with var_poisson /
  var_rnoise (Spearman 0.008) so it's a geometry/kernel artifact, not
  a noise-model artifact. Wall-time speedup on the validation tile is
  4.4× (28.4 s vs 125.9 s); expected to grow at COSMOS-Web tile sizes
  where stcal's per-input full-tile bookkeeping dominates. Default
  stays `"jwst"` until COSMOS-Web spot-checks confirm the bias is
  acceptable for downstream catalog use.
- NIRCam combine phase no longer runs `skymatch`. The step has been removed
  from `COMBINE_STEPS` (and dropped from `STEP_NAMES`, `_SCI_MUTATING_STEPS`,
  `_STEP_LABELS`, and the `CFP_*` provenance keys), along with the
  `nircam/steps/skymatch.py` module and the `[nircam.skymatch]` config block.
  The step had been a silent no-op since it was wired through
  `Image3Pipeline` with every other substep skipped — `Image3Pipeline.process`
  only propagates `save_results` to `outlier_detection`/`resample`/
  `source_catalog`, so the modified models were never written to disk and
  the in-place SCI subtraction was discarded. Per-exposure background
  subtraction (the `sky` step, `CFP_SKY`) and the resample-time 2-D source-
  masked background (`SubtractBackground` inside `resample_step`) cover the
  remaining background work; existing reductions have effectively been
  running this two-pass setup all along, so this changelog entry records
  the removal of plumbing that wasn't doing anything rather than a change
  in pixel values. `outlier_step` and `resample_step` still pass
  `'skymatch': {'skip': True}` to their JWST `Image3Pipeline` calls — that
  keeps JWST's own skymatch substep disabled inside those calls and is
  unrelated to the orchestrator-level step we removed.

### Infrastructure
- NIRCam preview step: pass `format='png'` explicitly to `plt.imsave`.
  The `.tmp` suffix on the temp path made newer Pillow raise
  `KeyError: 'TMP'` during format sniffing.
- NIRCam preview step now writes a second native-resolution PNG
  (`{rootname}_full.png`) alongside the existing downsampled
  `{rootname}_preview.png`. Same ZScale stretch (computed on the
  downsampled array, reused for both), same `origin='lower'` orientation,
  no SCI/DQ mutation. The full-res PNG is uploaded to R2 by `campfire
  deploy nircam` and consumed by the in-browser polygon mask editor at
  `/admin/nircam/[id]`. SCI pixel data is unchanged.
- NIRCam: dedup + perf pass on the step-based pipeline.
  - `outlier.py`: O(N²) → O(N) overlap scan (replaced `filter_files.index(f)`
    in the per-visit loop with a `{path: sregion}` dict); extracted
    `_compute_overlap_inputs`, `_visit_is_up_to_date`, and
    `_write_outlier_manifest` to collapse ~100 lines of byte-identical
    preamble/epilogue between `outlier_step` and `outlier_step_campfire`.
  - `common/parallel.py`: removed the unconditional `sleep(1)` before every
    parallel dispatch (accumulated to >1 minute of pure wait per full run
    across 12+ per-exposure steps × N filters).
  - `nircam/manifest.py`: added `(size, mtime_ns)` fast-path to the input
    change-detection so up-to-date manifests skip the SHA-256 hash of
    SCI+DQ. Per-tile up-to-date checks no longer re-read ~4 GB of input
    data on a 200-input mosaic. Backward-compatible: missing prefilter
    fields fall back to hashing. Manifest writers (`create_manifest`,
    `_write_outlier_manifest`) now record size and mtime alongside hash
    via a shared `input_entry` helper.
  - `nircam/steps/resample.py`: collapsed 4 separate `fits.getdata` /
    `fits.getheader` calls plus a redundant SCI re-read into one
    `fits.open` block shared between the split-extensions and thumbnail
    paths.
  - `nircam/steps/diag_striping.py`: cached the `(y, x)` pixel-index grids
    in `_bin_indices` via `lru_cache(maxsize=4)` on a new `_pixel_grid(shape)`
    helper. The grids are shape-only (independent of θ) so the ~130
    angle-search calls per exposure each save ~32 MB of array allocation.
  - `nircam/steps/_flat.py`: new shared module with `resolve_flat` and
    `apply_flat_with_retry`. Removes a copy-paste pair between `wisp.py`
    and `striping.py` whose retry delays had accidentally diverged
    (`(0,5,5)` in striping vs `(0,3,10)` in wisp); settled on `(0,3,10)`
    with `delays` as a parameter for callers that want different timing.
  - `common/cfp.py`: new `cfp.should_skip(exposure_file, key, rootname,
    step_name, status, overwrite)` helper. Replaced the repeated
    `if not overwrite: already_done = (status.has(...) if status is not
    None else cfp.has_step(...)); if already_done: log(...); return`
    block across 12 per-exposure step modules (`detector1`, `wisp`,
    `striping`, `image2`, `edge`, `sky`, `variance`, `diag_striping`,
    `bad_pixel`, `apply_masks`, `jhat`, `preview`).
  - Trimmed narration comments in `orchestrate.py` and `outlier.py` that
    restated the next 1-2 lines of code.
  - Net `-127` lines across 18 files; new `_flat.py` helper.
- NIRCam: new `preview` per-exposure step, inserted as the penultimate
  process step (after `wcs_shift`, before `jhat`). Renders a downsampled
  ZScale-stretched grayscale PNG of the canonical SCI to
  ``{filter_dir}/{rootname}_preview.png`` for the web admin triage UI.
  Read-only — no SCI/DQ/ERR mutation. New `CFP_PREV` provenance key
  registered in the dependency chain so `cfpipe nircam reset --from <step>`
  invalidates the preview alongside any upstream re-run. Configurable via
  `[nircam.preview].max_dim` (default 1024) and `cmap` (default "Greys").
- NIRCam: removed `Field.get_excluded_exposures` (read from a deploy-
  generated ``reference/nircam/{field}/exposures.json`` contract) and the
  matching ``campfire deploy nircam pull`` subcommand. Nothing in the
  pipeline consumed the contract — exclusion was effectively a dead path.
  Reviewer-set exclusions in the web admin UI are now surfaced as a
  copy-paste list for the field's ``skip = [...]`` block in fields.toml,
  keeping fields.toml as the single source of truth for what the pipeline
  processes.
- NIRCam: `cfpipe nircam refcat query --backend hsc_ssp` is now a real
  query (previously raised `NotImplementedError`). Implements a thin
  stdlib client against the HSC SSP PDR3 async catalog_jobs API:
  submit/poll/download/cancel, credentials resolved from CLI flags →
  `HSC_SSP_USER`/`HSC_SSP_PASSWORD` env vars → `~/.netrc` machine
  `hsc-release.mtk.nao.ac.jp`, and stripped from the ECSV provenance
  block. New `--hsc-release {auto,wide,dud}` flag: `auto` (default)
  uses a coordinate-based check against hard-coded DUD field bounding
  boxes (COSMOS / DEEP2-3 / ELAIS-N1 / XMM-LSS), routing the cone to
  `pdr3_dud_rev.summary` and/or `pdr3_wide.summary` and vstacking when
  it straddles a DUD edge. DUD queries pre-filter with `tractSearch`
  using the field's known tract envelope; Wide queries rely on
  `coneSearch` alone. Output uses cmodel mags (`{band}_cmodel_mag`,
  default `i`); `--no-point-sources` toggles the
  `{band}_extendedness_value < 0.5` stellar cut.
- NIRCam: reject WFSS/TSGRISM exposures from the imaging pipeline at
  three layers. The MAST downloader (`cfpipe download --instrument
  nircam`) now filters uncal products by their *per-product* `exp_type`
  (JWST visits regularly bundle imaging + WFSS exposures into a shared
  MAST fileset, so the search-level fileset condition isn't enough), and
  a belt-and-suspenders post-download pass reads `EXP_TYPE` from the
  FITS primary header of every newly-fetched and previously-present
  uncal and unlinks anything that doesn't match `--exp-type`. The kept
  `exp_type` is recorded in `manifest.ecsv`. The orchestrator's
  `_run_detector1` and `image2_step` read `EXP_TYPE` and skip
  `NRC_WFSS` / `NRC_TSGRISM` exposures so a stale grism canonical
  doesn't reach `Image2Pipeline`. Without this, routing grism through
  the imaging pipeline raised a cryptic `MatchFitsTableRowError` from
  `photom.find_row` because NIRCam's photom table has one row per
  `(filter, pupil, order)` for grism but the imaging branch matches
  only `filter+pupil`.
- NIRCam: new `cfpipe nircam expmap` command. Builds per-filter exposure
  maps by stacking each input's `S_REGION` polygon weighted by `XPOSURE`
  into an auto-sized TAN WCS (no tile dependency, no drizzling — exposure
  time is a scalar per-exposure property, so polygon-mask × XPOSURE is the
  correct accumulator). Outputs `expmap_{filter}_{stage}.fits` (BUNIT='s',
  WCS in header), a matching diagnostic PDF with RA/Dec gridlines, and a
  combined `footprints_{stage}.reg` ds9 file color-coded by filter.
  Supports `--stage uncal` (raw quick-look) and `--stage canonical`
  (post-jhat). Default pixel scale 0.5"/pix; per-filter parallelism via
  `-p`.
- NIRCam `expmap` polish:
  - **Shared WCS across filters**: the auto-WCS is now sized to enclose
    the union of S_REGION polygons across *every* filter in the
    invocation (rather than per-filter), so per-filter expmaps are
    pixel-registered and can be stacked or differenced directly.
  - **Shared colorbar (vmin/vmax) across filters**: PDFs are now
    rendered with a single LogNorm computed from the union of nonzero
    pixels across every filter, so the diagnostic plots are visually
    identical apart from the data — flip through them to compare.
    PDFs are always regenerated (the shared norm is invocation-
    dependent); FITS files keep their up-to-date short-circuit. The
    `ΣXPOSURE` line is dropped from the plot title.
  - **Field name in output filenames**: now
    `expmap_{field}_{filter}_{stage}.{fits,pdf}` (was
    `expmap_{filter}_{stage}.{fits,pdf}`).
  - **Header-scan progress**: per-filter `tqdm` bar while reading
    XPOSURE/S_REGION headers in phase 1 (previously silent).
  - **Threaded header scan + persistent metadata cache**: phase-1 header
    reads are now dispatched through an 8-way `ThreadPoolExecutor`
    (header I/O is GIL-friendly and IOPS-bound, so threads give
    near-linear speedup on network FS like CANDIDE). Per-file metadata
    (XPOSURE + parsed S_REGION) is cached to
    `{out_dir}/.expmap_cache.json`, keyed by `(abspath, mtime_ns, size)`
    so the cache self-invalidates on rsync or pipeline re-reduction.
    Cache hits skip the FITS open entirely; repeat invocations of
    `cfpipe nircam expmap` complete near-instantly.
  - **PDF colormap**: switched from `Greys` (lowest-exposure pixels
    indistinguishable from white background) to `magma` with zeros
    masked, and dropped `vmin` from the 5th percentile to the actual
    nonzero minimum. Low-exposure edges are now clearly visible against
    the off-footprint background.
- NIRCam `resample` step (campfire-native drizzle path): log a
  `[i/N] drizzled <basename>` line per input exposure, mirroring the
  per-exposure progress the JWST `Image3Pipeline` path already prints.
  Inputs that don't overlap the tile log `[i/N] <basename>: no tile
  overlap, skipping` in place of the prior batched summary.
- NIRCam `outlier` step: keep stcal's on-disk median scratch out of the
  user's home directory. `MedianComputer` creates its temp dir via
  `tempfile.TemporaryDirectory(dir=tempdir)`, where the stcal default
  `tempdir=""` resolves against the **current working directory**
  (not `$TMPDIR`). On networked-FS clusters like CANDIDE, CWD is the
  user's home, so every visit's median buffer (`tmpXXXX/N.bin` per
  section) accumulated against the home quota. Both outlier paths are
  fixed: the campfire path (`outlier_detect_for_visit`) now passes
  `tempdir=tempfile.gettempdir()` when no explicit tempdir is given,
  and the jwst path (`outlier_step`) `chdir`s into its `outlier-*`
  scratch (which already lives under `$TMPDIR` and is auto-cleaned)
  for the duration of `Image3Pipeline.call`, so the implicit CWD-rooted
  scratch lands inside the scratch dir.
- NIRCam orchestrator: skip the `_scan_status` pre-scan when
  `--overwrite` is set, returning an empty `StepStatus` instead. With
  `--overwrite`, every step runs regardless of prior state, so the
  pre-scan's only product (cached "this CFP key is already present"
  decisions) is unused for skip purposes. But `StepStatus.mark_all`
  only adds keys to the cache and never removes them, so the
  pre-scanned snapshot went stale mid-phase whenever a fresh-model
  step (`detector1`, `image2`) stripped prior CFP_* keys and
  non-schema extensions like `WCS_BAK` from disk on its rerun. The
  symptom was a `wcs_shift` `RuntimeError` during a `process
  --overwrite` rerun ("CFP_SHFT is set but WCS_BAK extension is
  missing"): the cache lied that `CFP_SHFT` was still present after
  `image2` had wiped both it and `WCS_BAK` from disk, so `wcs_shift`
  took the restore-and-reapply branch and found the backup gone.
  With an empty cache, `StepStatus.has` falls back to a live
  `cfp.has_step` read for any path not yet seen, so in-step checks
  match disk reality at the moment they fire.
- NIRCam `outlier` step: dispatch one visit per worker via
  `common.parallel.dispatch` so the combine phase honors `--processes N`
  past `apply_mask`/`bad_pixel`. Previously visits ran sequentially and
  `n_processes` was silently dropped past those two steps. Each visit
  writes only to its own canonical files (atomic_save); cross-visit
  overlap files are read-only inputs and outlier_detection only adds
  DQ bits, so parallel runs cannot crash. The only semantic difference
  vs. serial is that a worker may read an overlap file's DQ before the
  visit owning that file has stamped its new outlier bits — a small
  median bias in those overlap pixels. Intra-program overlap scoping
  (the default) keeps the affected footprint small. Use `--processes 1`
  for a strictly ordering-stable run.
- NIRCam `jhat` step: stage the JHAT-aligned exposure to a sibling `.tmp`
  on the products filesystem before the atomic rename, instead of
  `os.replace`-ing directly out of the `tempfile.TemporaryDirectory`
  scratch area. On networked-FS clusters where `TMPDIR` is node-local
  (e.g. CANDIDE: `/tmp` per compute node, products on `/n23data2/...`),
  the direct rename failed with `OSError: [Errno 18] Invalid cross-device
  link`. Copying into `<canonical>.tmp.fits` first puts the rename within
  the products device, preserving atomicity, and keeps JHAT's many
  intermediate writes on fast local scratch.
- Cap BLAS/OpenMP thread counts to 1 by default for all `cfpipe` runs
  (`OPENBLAS_NUM_THREADS`, `MKL_NUM_THREADS`, `OMP_NUM_THREADS`,
  `NUMEXPR_NUM_THREADS`, `VECLIB_MAXIMUM_THREADS`, `BLIS_NUM_THREADS`),
  set only when not already in the environment. Pipeline stages
  parallelize via fork-pool processes; without this, each worker spawns
  one BLAS thread per visible core and on high-core HPC nodes (e.g.
  candide, 64 cores) the collective thread count exhausts
  `RLIMIT_NPROC`. Symptom on candide was JHAT failing mid-run with
  cascading `OpenBLAS blas_thread_init: pthread_create failed for
  thread N of 64: Resource temporarily unavailable` warnings followed
  by spurious `KeyboardInterrupt` tracebacks inside
  `astropy.modeling.core` (workers losing a thread-spawn race during
  the `world_to_detector` transform on the full reference catalog in
  `jhat/simple_jwst_phot.py`). Implemented as a tiny
  `campfire_pipeline._thread_caps` shim imported as the first thing in
  every CLI entry point (before `matplotlib`/`numpy`), with the same
  defaults applied in `setup_environment` for the programmatic-import
  path. Override per-run via `[environment].OPENBLAS_NUM_THREADS = "N"`
  in your config or by exporting the variable before `cfpipe`.
  Numba-parallel hot paths (NIRSpec redshift fitting,
  `common.spectral` LSF resampling) are unaffected — they use
  `numba.set_num_threads(ncores)` against `NUMBA_NUM_THREADS`, which we
  do not pin.
- Switch `common.parallel.dispatch` from the platform-default multiprocessing
  start method (`fork` on Linux, `spawn` on macOS) to an explicit `forkserver`
  context. Forking 32 workers from a multi-GB parent — the state after
  `persistence` even with batch-by-detector cleanup, since glibc malloc
  doesn't return arena memory to the OS — was failing on candide with
  `OSError: [Errno 12] Cannot allocate memory` at `os.fork()` because Linux
  commit accounting requires `parent_RSS × n_workers` of committable memory
  upfront, regardless of copy-on-write. Forkserver launches a small helper
  early in the run; subsequent worker forks come from that ~tens-of-MB helper
  rather than the bloated main process. Heavy scientific imports (`numpy`,
  `scipy`, `astropy.io.fits/wcs/table`, `jwst`, `jwst.datamodels`,
  `stdatamodels`, `stcal`, `crds`, `snowblind`, plus campfire common
  modules) are listed in `set_forkserver_preload` so workers inherit them
  COW from the helper instead of re-importing per pool. `jhat` and
  `tweakreg` are intentionally not preloaded (they touch the CRDS singleton
  in a way that locks the context — see `feedback_lazy_jwst_imports`); they
  remain lazy imports inside the worker functions that need them. Behaviour
  is unchanged on macOS (already used `spawn`-equivalent semantics by
  default); the change is the cross-platform consistency and the Linux
  ENOMEM fix.
- NIRCam `persistence` step: hand snowblind one detector at a time instead of
  the whole filter. Snowblind's `process()` does `results = images.copy()`,
  deep-copying every model's SCI/ERR/DQ; with a full SW filter that doubled
  the working set into multi-GB territory and leaked into the next step.
  Per-detector batching caps peak at `exposures_per_detector × 2` (≈8× win
  for SW, 2× for LW). Also explicitly closes input models after each batch
  (snowblind copies them, so the originals are independent objects whose
  asdf-backed arrays don't always release on refcount alone) and
  `gc.collect()`s between detectors so the parent process is lean before
  wisp/striping dispatch.
- Fix CRDS serverless-mode lock-in on machines without `CRDS_SERVER_URL` set
  in the shell. The `jhat` step's `from jhat import align_wcs_batch` ran at
  module load and transitively imported `stpipe → crds` before
  `setup_environment()` populated `CRDS_SERVER_URL`, locking CRDS's module-
  level proxy into serverless mode for the rest of the process. Moved the
  import into `jhat_step()` so it fires after env setup. Symptom was
  `CrdsNetworkError: Failed downloading cache config from: JSON RPC service
  at 'https://crds-serverless-mode.stsci.edu'` even with a reachable server
  and `cfpipe info` showing the correct URL.
- `cfpipe download` accepts a positional filter: `--target` (object name or
  `"RA Dec"` decimal-degree string, repeatable) plus `--radius` /
  `--radius-units` (default 3 arcmin; server cap 30 arcmin). Forwarded to the
  MAST JWST search API's native `target`/`radius` fields, so spatial pruning
  happens server-side and returns only filesets within the cone.
- `cfpipe download`: parallelized the MAST `/list_products` step. Batches
  (still 25 filesets each — bigger batches push past the server's per-request
  budget and time out) are dispatched concurrently via a ThreadPoolExecutor
  with workers from `--processes` (default 4), and each request retries on
  429 / 5xx / transient network errors with exponential backoff that honours
  the `Retry-After` header. Cuts the product-listing phase ~`workers`×.
- New `cfpipe nircam rgb --field <name>` subcommand: combines per-filter
  per-tile mosaics produced by `cfpipe nircam combine` into trilogy-style
  RGB PNGs (one native-resolution PNG plus one downsampled preview per
  tile, written next to the per-filter products under
  `products/nircam/<field>/<tile>_<pixscale>_rgb[_preview].png`). Filter
  channel weights and stretch tunables (`noisesig`, `noiselum`,
  `satpercent`) come from a new optional `[<field>.rgb]` block in
  `fields.toml`; pixel scale defaults to `[nircam.resample].pixel_scale`
  and is overridable via `--pixel-scale`. The trilogy stretch core lives
  in `nircam/trilogy.py` (small, dependency-light copy of the algorithm
  in `python/campfire/deploy/tiles_engine.py` — to be consolidated when
  the deploy-side tile generator is rewired to read from NIRCam outputs
  directly). Pipeline-only; produces no FITS, does not build a tile
  pyramid.
- NIRCam striping: removed the unused `find_optimal_threshold` maskparam
  sweep (an 11-point per-exposure search that was dead code under the default
  asymmetry-based fallback) and the legacy mask-fraction code path
  (`CAMPFIRE_STRIPING_METHOD` env var, `maskparam` config key). The
  asymmetry-based per-row fallback introduced in `bb348f4` is now the only
  behavior. CFP_1F header is now stamped with the asymmetry/prefilter
  thresholds instead of the (always-overwritten) maskparam.
- NIRCam now serializes a CRDS reference-file pre-fetch pass before parallel
  `detector1` / `wisp` / `striping` / `image2` dispatch. Mirrors the existing
  NIRSpec pattern (`nirspec/stage1.py`, `nirspec/stage2.py`): one
  `crds.getreferences()` call per unique `(DETECTOR, READPATT, SUBARRAY)` for
  Detector1Pipeline reftypes and one per `(DETECTOR, FILTER, PUPIL)` for
  Image2Pipeline reftypes (covers the `flat` lookup used by wisp/striping
  too). Fixes "empty or corrupt FITS" / "no SIMPLE card found" failures
  caused by multiple workers racing to download the same reference file on
  cold-cache runs. No-op when `--processes 1`. Wired in
  `nircam/orchestrate.py::run_process` and (for CRDS-touching steps only)
  `run_step`; new module at `nircam/prefetch.py`.
- NIRCam `fields.toml` now supports bash-style brace expansion in `files`
  patterns (e.g. `'jw01727{001,002,003}*'` → three patterns), and a
  field-wide top-level `skip = [...]` exclude list that applies to every step
  resolving exposures via `Field.get_uncal_files` / `get_exposure_files`.
  Both lists go through the same `_expand_braces` pre-filter; per-step
  `files_to_skip` (e.g. under `[field.resample]`) stacks on top of the
  field-wide list. Skip patterns must start with `jwNNNNN` like `files`.
- `cfpipe download` now writes raw uncal files to a PID directory named with
  the unpadded integer program ID (e.g. `raw/1727/...` and
  `raw/nircam/1727/{filter}/...`), instead of the 5-digit zero-padded form
  (`raw/01727/...`). The NIRCam field-config PID extractor strips leading
  zeros from `jwNNNNN*` patterns to match. Existing downloads under
  `raw/0NNNN/` need to be renamed (or re-downloaded) to the unpadded form.
- NIRCam diagnostic plots extended across the per-exposure and mosaic
  steps. Previously only `striping` and `wisp` produced diagnostic PDFs.
  Adds: `<rootname>_sky.pdf` (histogram of the masked sky-pixel
  distribution with the fitted Gaussian and pedestal overlaid, plus
  before/after SCI stamps); `<rootname>_outlier.pdf` (SCI snapshot plus
  newly flagged OUTLIER pixels — works for both
  `[nircam.outlier].implementation = "jwst"` and `"campfire"` paths);
  `<mosaic>_thumb.png` (block-mean-downsampled ZScale render of the
  final i2d, default 4× downsample, axis-free PNG); and
  `<mosaic>_bkgsub.png` (three-panel PNG: pre-bkgsub, post-bkgsub,
  background model, with shared SCI ZScale on the first two and a
  symmetric diverging colormap on the model panel — diagnostic for
  over-subtraction of extended sources). Each is gated behind a
  `plot = true` flag in the corresponding config block
  (`[nircam.sky]`, `[nircam.outlier]`, `[nircam.resample]`); mosaic
  downsample factor is configurable via
  `[nircam.resample].plot_downsample`. `fit_sky_tot` gains a
  `return_diagnostics=True` mode that returns the full Gaussian
  `popt` alongside the fitted mean so the histogram overlay aligns
  without re-fitting.
- NIRCam products directory is now flat per (field, filter). The previous
  layout nested outputs under `products/nircam/<field>/exposures/<filter>/`
  (canonical FITS, plus `diagnostics/` and `manifests/` subdirs) and
  `products/nircam/<field>/mosaics/<filter>/` (i2d files, plus
  `extensions/` and `manifests/` subdirs); everything now lives directly
  in `products/nircam/<field>/<filter>/`. `Field.exposures_dir` and
  `Field.mosaic_dir` are removed; the new `Field.filter_dir(filter_name)`
  returns the single per-filter directory used by every step (detector1,
  wisp/striping/jhat diagnostics, outlier and mosaic manifests, mosaic
  i2d + split extensions). The `jw*` field globs naturally exclude
  `mosaic_*` outputs from `get_exposure_files`. No change to filenames
  or FITS contents; existing reductions need to be re-run (or relocated)
  to populate the new layout.
- NIRCam: new `cfpipe nircam refcat {query,extract,merge,compare}` utility
  for building and managing astrometric reference catalogs. ``query``
  pulls from Gaia DR3 (astroquery) or Legacy Surveys DR10 (NOIRLab TAP);
  ``extract`` runs SEP-on-SNR detection + Kron/circle photometry on a
  mosaic to bootstrap relative-alignment refcats from an absolutely-aligned
  filter; ``merge`` stacks catalogs with positional dedup (first wins);
  ``compare`` reports ΔRA/ΔDec residuals between two catalogs with a 2D
  histogram diagnostic. Output schema (`RA`, `DEC`, `mag`, `mag_err` ECSV)
  matches what `[<field>.jhat.refcat_dict]` already consumes. Adds `sep`,
  `astroquery`, and `pyvo` to the pipeline dependencies. (`nircam/refcat/`)
- NIRCam mosaic-level background subtraction (`nircam/bkgsub.py`) is now
  ~10–50× faster on COSMOS-Web-scale tiles. The dominant cost — the
  ring-median filter at `radius=80, width=4` — now runs on a block-reduced
  copy of the SCI array (configurable via `[nircam.stage3].ring_downsample`,
  default `4`); the result is bilinearly zoomed back to full resolution
  before subtraction. The ring-median is by construction a smooth
  large-scale estimator, so this is equivalent to within sampling noise.
  Per-tier dilation in `tier_mask` switches from `binary_dilation` with a
  large `circular_footprint` to `scipy.ndimage.distance_transform_edt`
  thresholded at the dilate radius (O(N) instead of O(N×footprint), and
  bit-identical for integer radii since `circular_footprint` is itself an
  integer Euclidean disk). Tier convolution moves from
  `astropy.convolution.convolve_fft` to `scipy.ndimage.gaussian_filter`
  (separable, C-optimized, no full-image FFT). The biweight scale/location
  used by every tier is hoisted out of the tier loop in `mask_sources`
  (single pass over the unmasked image instead of four), as is the
  filled-image array fed to the smoothing kernel. `np.choose` is replaced
  by `np.where` throughout. No CRDS / pipeline / output-format change;
  default behaviour for the per-exposure variance step is unchanged
  (`ring_downsample` defaults to `1` in the dataclass and is only enabled
  in `[nircam.stage3]`).
- NIRCam `resample_step` extracts its per-tile drizzle body into
  `_drizzle_tile_via_jwst(selected_files, output_path, *, crpix, crval, shape,
  rotation, pixel_scale, resample_cfg, reduction_version)`. The function
  builds the ASN, runs `Image3Pipeline` with every substep but `resample`
  skipped, and stamps `CMPFRTIM` / `CMPFRVER` on the i2d primary header.
  No behavior change — sets up a clean swap point for the upcoming
  campfire-native drizzle (issue #138).
- NIRCam tile `corners` are now optional in `fields.toml`. If omitted, the
  pipeline derives the tile sky polygon from the first `<scale>mas`
  subsection (`crpix` + `naxis`) plus the tile/field `tangent_point` and
  `rotation`, so a tile that already specifies its WCS doesn't need to
  duplicate the same information as a hand-typed corner list. Existing
  `corners` entries continue to override the WCS-derived polygon.
- NIRCam tiles only need to declare `crpix`/`naxis` at one pixel scale.
  `Field.get_tile_wcs(tile, pixel_scale=...)` now rescales `crpix` and
  `naxis` from any defined subsection to the requested pixel scale (the
  tile covers the same sky region at every scale); explicit `[<scale>mas]`
  blocks still take precedence when present. Resampling at `60mas` no
  longer requires duplicating a `30mas` definition (or vice-versa).
- `compute_file_hash` (NIRCam mosaic manifests) now opens FITS with
  `do_not_scale_image_data=True` so memmap stays available on extensions
  that carry `BZERO`/`BSCALE`/`BLANK` keywords. The previous behavior
  raised `ValueError: Cannot load a memory-mapped image` on the first
  manifest write for a visit whose CRF outputs were stored with integer
  scaling (jwst 1.20.x).
- Pin `pandas<3` to keep `jhat` 0.3.6 working. pandas 3.0 removed the
  `delim_whitespace` keyword that `jhat/pdastro.py` still passes to
  `pd.read_csv` / `pd.read_table` when loading reference catalogs, which
  caused the jhat WCS-alignment step to crash on every exposure under
  pandas 3.x. Lift this pin once a pandas-3-compatible `jhat` release is
  available on PyPI.
- NIRCam orchestrator pre-scans every canonical exposure's primary header
  once at the top of `run_process` / `run_combine` / `run_step` and caches
  the set of present `CFP_*` keys in a `StepStatus` object
  (`nircam/status.py`). Each per-exposure step now filters out
  already-stamped files *before* spinning up the multiprocessing pool, so
  no-op passes on a finished field skip the worker spin-up entirely
  (worker processes use `spawn` on macOS, so each one re-imports
  astropy/jwst — that overhead used to be paid once per step regardless
  of whether any work needed to happen). Skymatch and outlier likewise
  short-circuit whole visits whose every member is already up-to-date.
  No change to outputs; `cfp.has_step` remains the fallback path for
  ad-hoc/CLI callers (`status`, `reset`, standalone scripts) and as a
  defensive check inside each step.
- NIRCam `Detector1Pipeline` no longer writes `_rateints.fits`, `_output_pers.fits`,
  `_trapsfilled.fits`, or `_persistence.fits` intermediates. Pipeline-level
  `save_results` is now `False` and the returned rate model is saved explicitly;
  `persistence.save_persistence` and `persistence.save_results` are likewise
  `False`. `_jump.fits` is still written (the jump substep keeps
  `save_results=True`) because `PersistenceFlagStep` reads `groupdq` from it,
  and is removed by the persistence step's cleanup. No change to pixel values
  or `_rate.fits` contents.
- `cfpipe download --instrument nircam` now resolves the per-detector filter
  from MAST's `opticalElements` field (e.g. `"F090W;CLEAR, F410M;CLEAR"`)
  instead of using the fileset's top-level `filter`. Previously a request for
  a single filter pulled in all 10 detectors of every matching fileset and
  tagged them all with the searched filter — so SW detectors landed under
  the LW filter directory (and vice versa) with bogus filter metadata that
  then propagated into `manifest.ecsv` and downstream stages. Pupil-mounted
  narrowbands (`F150W2;F162M`-style) are also handled. Files whose actual
  filter isn't in `--filters` are dropped with a count printed.
- Foundation pieces for the upcoming NIRCam canonical-exposure restructure:
  `common.io.atomic_save` (tmp+rename with optional primary-header updates
  applied in the same atomic operation), the `common.cfp` provenance module
  (ordered `CFP_KEYS`, plus `format`/`has_step`/`get_steps`/`clear_from`),
  and additive `Field.exposures_dir` / `get_exposure_files` /
  `get_exposure_path` getters. Existing stage dirs and getters are
  unchanged; the current pipeline is unaffected.
- Per-step modules `nircam/steps/detector1.py` and `nircam/steps/persistence.py`
  rewritten against the canonical exposures layout (one file per exposure,
  CFP_DET1 / CFP_PERS stamped via `atomic_save`). Not yet wired into a CLI;
  legacy `stage1.py` orchestrator continues to drive the pipeline. The new
  persistence step also moves earlier in the sequence (right after
  detector1) so the 1/f striping source-mask construction sees persistence
  DQ flags — this becomes a real behavior change when the new orchestrator
  lands.
- Per-step modules `nircam/steps/wisp.py` and `nircam/steps/striping.py`
  also written against the canonical layout. Wisp drops the
  `_rate_without_wisps_sub.fits` backup (PDFs generated inline with the
  in-memory before/after arrays). Striping replaces the
  `_rate_1fmask.fits` sidecar with a `SRCMASK` extension on the canonical
  file, written atomically alongside the SCI mutation via the new
  `atomic_save(..., extra_hdus=...)` parameter. Diagnostic PDFs land in
  `exposures/<filter>/diagnostics/`. A small shared
  `nircam/steps/_plots.py` carries the `plot_two` helper so the new
  modules don't import from `stage1.py`.
- Per-step modules `nircam/steps/{image2,edge,sky,variance}.py` round out
  the calibrate-phase per-exposure rewrites. image2 runs
  `Image2Pipeline.call(input, save_results=False)` and atomic-saves the
  returned cal-stage model to the canonical path, re-attaching the
  `SRCMASK` extension that the JWST pipeline doesn't carry through. sky
  reads `SRCMASK` from the canonical file's extension instead of the
  former `_rate_1fmask.fits` sidecar in `stage1_dir`. variance uses a new
  `SubtractBackground.compute()` method that performs the source-rejection
  + background fit in memory only — the legacy `_cal_bkgsub.fits` scratch
  file is no longer written. `SubtractBackground.call()` is refactored as
  a thin wrapper around `compute()` plus the existing FITS write so the
  mosaic-level usage in stage3 is unaffected.
- Per-step module `nircam/steps/jhat.py` finishes the calibrate-phase
  rewrites. Runs `jhat.align_wcs_batch` against a private scratch dir
  (one `TemporaryDirectory` per worker), stamps `CFP_JHAT` with the
  refcat name on the scratch output, then atomic-replaces the canonical
  file. JHAT preserves all FITS extensions through its WCS update so the
  `SRCMASK` extension carries through unchanged. Diagnostic PDFs and
  photometry tables are copied from the scratch dir to
  `exposures/<filter>/diagnostics/` before the scratch dir is cleaned up.
- Mosaic-phase per-step modules
  `nircam/steps/{apply_masks,bad_pixel,skymatch,outlier,resample}.py`.
  apply_masks rebuilds a `CFMASK` extension from the user `.reg` files
  on every run (replaces any existing CFMASK; OR's into DQ — DQ is
  cumulative, so mask removal requires `--reset-from apply_masks`).
  bad_pixel splits into a `build_bad_pixel_masks` ensemble step (writes
  `fl_pixels_<filter>_<detector>.fits` reference products) and a
  per-exposure `bad_pixel_step` that ORs the per-detector mask into DQ.
  skymatch and outlier both run JWST `Image3Pipeline` in a private
  scratch dir per visit, stamp `CFP_SMAT` / `CFP_OUT` on the scratch
  outputs, and atomic-replace the canonicals (with belt-and-suspenders
  capture/restore of `SRCMASK`/`CFMASK`). Outlier manifests now live in
  `exposures/<filter>/manifests/`. resample switches input source to
  `field.get_exposure_files(filter, with_step='CFP_OUT')` so only
  outlier-detection-finished exposures are eligible to be drizzled;
  mosaic outputs and the manifest format are unchanged. `CFP_SMAT` is
  added to `common.cfp.CFP_KEYS` between `CFP_BPIX` and `CFP_OUT`.

### Infrastructure (continued)
- `cfpipe nircam status --field <name>` reads CFP_* keywords across all
  canonical exposures and prints a per-step completion table plus a
  per-step summary (done / skipped / total). Reads each FITS primary
  header once via `cfp.get_steps`.
- `cfpipe nircam reset --field <name>` for clearing pipeline state.
  `--from <step>` clears the named CFP key and every later one on each
  canonical exposure (header-only, atomic via tmp+rename); refused for
  SCI-mutating steps (wisp, striping, image2, sky, variance, skymatch)
  since re-running them on already-mutated data would compound the
  effect. `--uncal` deletes every canonical exposure file (and any
  ``_jump.fits`` sidecars) for the selected filters; reference products
  (`bad_pixel_dir`, `refcat`, mask `.reg` files) and diagnostic PDFs
  are kept. Both modes prompt for confirmation; pass `--yes` to skip.

### Infrastructure (cleanup)
- Removed the legacy NIRCam stage modules (`stage1.py`, `stage2.py`,
  `stage3.py`) and the `engine.py` `ReductionEngine` wrapper. Their
  numerical helpers (`fit_pedestal`, `fit_sky`, `fit_sky_tot`,
  `collapse_image`, `find_optimal_threshold`,
  `measure_fullimage_striping`) move to a new `nircam/skyfit.py` module
  which `steps/striping.py` and `steps/sky.py` now import from.
  `Field.stage{1,2,3}_dir`, `Field.stage_overrides`, and the
  `get_rate_files` / `get_cal_files` / `get_jhat_files` /
  `get_all_jhat_files` / `get_crf_files` / `get_files` getters are
  removed; `Field.exposures_dir` and `get_exposure_files` /
  `get_exposure_path` are the single source of truth for per-exposure
  paths. `manifest.get_stale_tiles` switches its CRF glob to
  `field.get_exposure_files(filter, with_step='CFP_OUT')`. The
  `get_nircam_stage_config` helper is dropped from `config.py` (only
  `get_nircam_step_config` remains).

### Algorithm
- NIRCam pipeline restructured into a two-phase canonical-exposure flow.
  `cfpipe nircam process` runs the per-exposure work (detector1 →
  persistence → wisp → striping → image2 → edge → sky → variance →
  jhat) into a single canonical FITS file per exposure at
  `products/nircam/<field>/exposures/<filter>/<rootname>.fits`. User
  intervention (region masks in `mask_dir/<filter>/<rootname>.reg`,
  exclusion contract) sits between the two phases. `cfpipe nircam
  combine` runs the ensemble work (apply_mask → bad_pixel → skymatch →
  outlier → resample), promoting per-visit Image3Pipeline outputs back
  to the canonical paths via atomic_save. Persistence moves earlier in
  the sequence (immediately after detector1 instead of last in the
  per-exposure flow), so the 1/f striping source-mask construction now
  sees persistence DQ flags — small calibration delta. Snowblind's
  `jumpify` expects a `_rate.fits` filename, so the persistence step
  temporarily munges `meta.filename` around the call. Single canonical
  file per exposure replaces the old rate/cal/jhat/crf chain and the
  `_rate_orig`/`_rate_without_wisps_sub`/`_rate_1fmask`/`_cal_bkgsub`
  scratch files. NIRCam config namespace flattens from
  `[nircam.stage{1,2,3}.<step>]` to `[nircam.<step>]`. Per-field
  overrides in `fields.toml` use the matching flat layout
  (`[<field>.<step>]`). Legacy `cfpipe nircam stage{1,2,3}` CLI
  commands are removed; the new CLI is `process` / `combine` /
  `<step>` / `run` / `check` (status and reset land next). The
  `Image2Pipeline` round-trip drops custom extensions, so image2 and
  the Image3Pipeline-driven steps capture/restore `SRCMASK` / `CFMASK`
  via `atomic_save(extra_hdus=...)`.

## v0.4.0 — 2026-05-04

### Algorithm
- NIRSpec now includes an optional masking step between stage1 and stage2, 
  to mask specific regions contaminated by artifacts (e.g., shorts) which
  then get set as DQ `DO_NOT_USE`. 
- NIRSpec optimal extraction now falls back to a 3-pixel boxcar when the
  in-aperture collapsed cross-dispersion profile is corrupted (fewer than
  3 finite positive pixels, or positive flux / total |flux| below 0.5),
  e.g. due to background over-subtraction. Previously such cases produced
  a near-delta-function profile from the single surviving positive pixel
  and a degenerate optimal extraction. The chosen extraction method is
  recorded in the new `CMPFROPT` primary-header keyword (`'optimal'` or
  `'boxcar-3px'`); the QA profile plot is relabeled accordingly when the
  fallback triggers.

### Infrastructure
- Switched version resolution to `setuptools-scm` with a `pipeline-v*` tag
  prefix, scoping releases to the pipeline subpackage rather than the monorepo
  HEAD. The reduction version embedded in FITS (`CMPFRVER`) is now PEP 440 —
  e.g. `0.4.0` for releases, `0.4.1.dev3+g7f4e2c1.d20260504` for dev builds —
  rather than a raw monorepo git short SHA.
- Added `scripts/release-pipeline.sh` and the `/pipeline-release` Claude Code
  slash command to drive the tag-and-push workflow.
- Scoped the `CMPFRVER` dirty-flag check to `pipeline/`, so edits in `web/`,
  `python/`, `supabase/`, etc. no longer flip `+dDATE` on the pipeline
  version string (#135). `git describe --dirty` checks the whole working
  tree; we now call `git describe` (no `--dirty`) and pair it with a
  pipeline-scoped `git status --porcelain -- pipeline`.

## v0.3.0 — legacy

Initial unified `cfpipe` package version, prior to this changelog format and
prior to setuptools-scm. See `git log -- pipeline/` for the change history up
to this point.

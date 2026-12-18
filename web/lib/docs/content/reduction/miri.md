# MIRI Pipeline

The CAMPFIRE MIRI pipeline reduces raw JWST/MIRI imaging exposures into aligned, background-subtracted mosaics. It runs the same three phases as the [NIRCam pipeline](/docs/reduction/nircam) and shares its alignment and mosaicking; what differs most is how the background is removed. This page covers those steps, and what a user of the mosaics should know.

## Phases

The reduction runs in three phases, each one CLI command:

| Phase | Command | What it does |
|-------|---------|--------------|
| **Process** | `cfpipe miri process` | Everything that runs per exposure or per filter: ramp fitting, flat-fielding, super-background subtraction, and background and striping removal |
| **Align** | `cfpipe miri align` | Astrometric alignment of every exposure of a filter, over the whole field |
| **Combine** | `cfpipe miri combine` | Outlier detection, drizzling, and a final mosaic-level background subtraction pass |

Align and combine are NIRCam's, run one filter at a time so that their settings scale with each filter's PSF. Each phase skips work that is already done, so a phase can be re-run if interrupted.

Two parts of the full array see the sky through the imaging filters: the imager field and the Lyot coronagraph field. Both are reduced and mosaicked, each with its own background level. The rest of the array (the four-quadrant coronagraph fields and the LRS slit) is flagged and left out.

## Process

The process phase runs `detector1`, `image2`, `edge`, `superbg`, `bkg` and `preview`, in that order.

### Detector and Calibration Stages

`detector1` and `image2` are the standard JWST stages, with the parameters CRDS delivers, as the published MIRI survey reductions use. CRDS already corrects cosmic-ray showers from F560W to F1500W. Stronger shower settings flagged jumps on 99% of pixels (35% with CRDS) and made mosaics no deeper, so they are not used. The background subtraction and resampling of `image2` are off; the steps below do both.

### Edge

`edge` flags every pixel outside the imager and Lyot fields. It can also flag a margin of rows and columns at the edges of each field, but flags none by default: after the super-background, only the top few rows at the longest wavelengths keep any structure, and they add more coverage than noise. A field can flag the top rows of the Lyot field alone, where a donor visit spoils them (Abell 2744 F1500W).

### Super-Background

A MIRI exposure carries a pattern fixed to the detector (dark and reset residuals, and flat-field error times the thermal background). At long wavelengths it is far above the sky noise, and the calibration reference files do not remove it. Following the SMILES reduction (Alberts et al. 2024), `superbg` subtracts a super-background from each exposure: the median of other exposures in the same filter, with sources masked, which the dithers and pointings turn into an image of the detector alone. An exposure is always left out of its own template, so its sources cannot subtract themselves.

Because an exposure's template depends on the other exposures, `superbg` runs on all of a filter's exposures at once, and adding exposures to a field changes the templates of those already there. A later run rebuilds only the visits whose pools changed: a new, skipped or remade exposure, or a new mask. A filter with fewer than four exposures gets no template.

#### Pools

The exposures that build a template are its pool, one pool per visit. The detector pattern changes over days: on PRIMER-COSMOS, visits up to about 6 days apart differ no more than two taken the same day, and visits months apart differ 10 to 30 times more. The starting pool of a visit is therefore the exposures nearest to it in time: within 5 days, up to 48. A visit with fewer than 12 exposures in that window takes the nearest 12 regardless, and is reported.

Each visit's pool is then chosen automatically. Pools of other whole visits are tried as candidates, each run through the template and the background step and scored by aperture scatter in the visit's mosaic. A candidate replaces the time pool only if it is more than 2% better at 97.5% confidence, and never if it leaves uncovered any part of the visit the time pool covers. On Abell 2744 this made mosaics 0.4 to 0.7% deeper at F770W, F1000W, F1280W and F1800W, a few visits about 10% deeper, and no filter shallower.

Before the donors are combined, each pool member's smooth deviation from the pool's median (on a 16-pixel mesh) is removed, so that a pixel covered by only part of the pool gets the template the whole pool would give.

#### Source Masks

Sources are masked over two rounds of template, subtraction and detection. Each round detects sources in every exposure and in the mosaic of each visit, which is about twice as deep as a single exposure. On Abell 2744 F770W, with the visit masks, faint injected sources were caught 67 to 100% of the time (17 to 25% without) and kept 93 to 98% of their flux (78 to 88% without), and the mosaic came out 6% deeper. The template's masks are dilated half as much as the background step's: a median over many donors already rejects most source light, and every masked pixel is a donor lost. A field can add a mask of its own, such as a segmentation map from deeper imaging or the source mask of its own finished mosaic. Artifacts in single exposures, such as scattered light and satellite trails, are masked by hand, and those pixels are left out of every template and background fit.

#### F2100W and F2550W

At the two longest wavelengths the pattern already changes between visits hours apart. The template there also takes the fine structure (scales below 25 pixels) of the exposure's own visit, but only for an exposure with at least 12 donors: built from only a few, it made the Abell 2744 mosaics 1.12x (F2100W) and 1.5x (F2550W) noisier.

#### Holes and Warm Pixels

A pixel masked in every donor has no template. It is flagged, and the mosaic fills it from other exposures. Where every other exposure of a visit masks a pixel (a visit with small dithers around a bright source), the template there is taken from the exposures of all other visits, offset to match the rest of the template.

Pixels more than 5 sigma out of a pool's stack are flagged as warm in every exposure of the visit. They are warm in every exposure, so outlier rejection across dithers cannot find them.

Each exposure keeps the template subtracted from it, in its `SUPERBG` extension.

### Background

`bkg` removes what is left that differs from one exposure to the next. It runs the same iterative chain as NIRCam's background step, with the source mask rebuilt on each of three iterations:

- **Pedestal**: one level each for the imager and Lyot fields.
- **2-D background**: a smooth model on a 32-pixel (3.5") mesh, for sky gradients and what cosmic-ray showers leave behind. It is fitted before the row and column terms, so extended light is taken by the smooth model rather than spread along rows.
- **Rows and columns**: a masked median per column (the four interleaved readout channels) and per row (mostly an even/odd row difference). Rows are measured over the imager field and applied to the whole row, the Lyot field included.
- **Windowed rows and columns**: the levels still left along each row and column, in 256-pixel windows. This removes detector-aligned spikes and striping that drifts along a row. Each window's level is scaled by n / (n + 64), where n is the number of unmasked pixels it has, so it fades to zero under a source mask instead of resting on the few pixels left.

The variance and error arrays are then rescaled to match the measured sky scatter. The calibrated errors are within 4% from F560W to F1800W on SMILES, but 16% low at F2100W and 37% low at F2550W. The drizzle weights by the rescaled variance, so visits are weighted by their actual noise; this made mosaics 1 to 6% deeper at F770W and F1000W.

### Auxiliary Exposures

A visit's template needs about a dozen dithered exposures taken within a few days. A field observed as a single pointing does not have them. Other MIRI imaging in the same filter, taken in the same days, can fill its pools; those exposures are reduced up to `superbg` only and never reach the mosaics.

This is experimental. Exposures of a blank field with large dithers helped slightly at F770W (SMILES with PRIMER-COSMOS). Exposures of bright extended targets, or with a background level 10% away (F1800W), made the mosaic worse.

### Configuration

Process settings live in `config.toml` under `[miri.*]`, and can be overridden per field in `fields.toml`. The ones most often changed:

| Setting | Default | Meaning |
|---------|---------|---------|
| `superbg.pool` | `"auto"` | Pool choice. `"time"` keeps the pools nearest in time |
| `superbg.max_days` | `5.0` | Furthest a donor may be from the visit, in days |
| `superbg.min_pool` | `12` | Exposures a visit needs within `max_days` |
| `superbg.two_scale_filters` | `["f2100w", "f2550w"]` | Filters whose template adds the visit's own fine structure |
| `bkg.striping.row_window`, `column_window` | `256` | Window length (pixels) of the windowed row and column terms; `0` turns them off |
| `edge.lyot_rows` | `0` | Rows flagged at the top and bottom of the Lyot field |

## Astrometric Alignment

MIRI uses [NIRCam's alignment](/docs/reduction/nircam#astrometric-alignment): each visit is fitted to the field's catalog, then all visits are solved jointly. A field's catalogs are shared between NIRCam and MIRI. What differs:

- Matching radii and position errors are sized for the F770W PSF, and scaled by FWHM / FWHM(F770W) for the longer filters.
- A MIRI exposure has few sources (on SMILES, 13 per exposure at F1800W and F2100W with NIRCam's detection threshold), so detection goes down to S/N 2, and exposures of a visit are tied on as few as 8 shared sources.
- There is one detector, so there are no per-detector shifts.
- Pixels flagged as saturated are kept for detection: a ramp that saturates partway still has a rate fitted from the groups before.
- A filter can be given a reference catalog of its own, for instance one extracted from a shorter filter's mosaic.
- A filter with too few sources to be fitted (on SMILES, F2550W has about one detection per exposure) can borrow the per-visit corrections of another filter taken in the same visits. A visit the donor has no solution for stays not aligned.

The catalogs and borrowing are given per field in `fields.toml`:

```toml
[myfield.miri.align]
enabled   = true
absolute  = "myfield_ls_dr10_refcat.ecsv"
reference = "myfield_reference.ecsv"

[myfield.miri.align.borrow]
f2550w = "f770w"
```

## Combine

Combine is NIRCam's, run one filter at a time: outlier detection within each observation with the standard JWST thresholds, drizzling onto the field's tiles at 60 mas (the scale SMILES and other surveys use), and a mosaic-level background subtraction. The mosaic background step uses NIRCam's recipe, with its lengths scaled to each filter's PSF and its source masks dilated by the same angle on the sky as NIRCam's.

### Mosaics

Mosaics are named `mosaic_miri_<filter>_<field>_60mas_<tile>`. Each comes as separate science (`_sci`), error (`_err`) and weight (`_wht`) images, with its source mask (`_srcmask`) and exposure map (`_exp`).

## Known Limitations

- **Small dithers.** The super-background needs dithers large enough to move sources off a pixel. Imaging taken alongside MRS spectroscopy (Abell 2744 program 7078 F560W: eight 6000 s exposures within 2.5") leaves half the imager masked in every exposure of the visit, so its template there comes from exposures of other visits, or from none. A field can leave such a program out.
- **Faint unmasked sources.** The windowed row and column terms take a share of the flux of a source the mask misses: on Abell 2744 F1000W, injected sources at unmasked positions kept 0.98x their flux (and S/N). Masked sources and bright sources are unchanged.
- **Extended light around sources.** The mosaic background step's source masks are dilated at NIRCam's angular scale, so it removes diffuse light around bright galaxies and stars with the background, and part of the faint outskirts of smaller sources: on one faint COSMOS-3D source at F1000W, 6% of the flux within 0.3" and 19% within 0.5".
- **F2100W and F2550W positions.** Borrowed corrections carry only the visit's pointing, not a constant offset between filters that the reference files do not include. On SMILES the visit corrections of F560W to F1500W agree to about 10 mas, while F2100W sits about 60 mas from them, as Alberts et al. 2024 also report.
- **Ramps saturated on the sky.** Long ramps at the longest wavelengths can saturate on the sky itself (Abell 2744 program 6761 F2100W: 150 groups in one integration, saturated by about group 45). Their rates come from the groups before saturation, so these exposures are shallower than their exposure time says.
- **Persistence** is not corrected.

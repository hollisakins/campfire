# NIRCam Pipeline

The CAMPFIRE NIRCam pipeline reduces raw JWST/NIRCam imaging into aligned, background-subtracted mosaics. This page covers how the reduction is organized and, in detail, how exposures are astrometrically aligned. Documentation of the per-exposure processing steps is coming soon.

## Phases

The reduction runs in three phases, each one command:

| Phase | Command | What it does |
|-------|---------|--------------|
| **Process** | `cfpipe nircam process` | Per-exposure reduction: detector processing, flat-fielding, and the CAMPFIRE background, wisp and striping corrections |
| **Align** | `cfpipe nircam align` | Astrometric alignment of every exposure of a filter, over the whole field |
| **Combine** | `cfpipe nircam combine` | Masking, outlier detection, drizzling and mosaic background subtraction |

`cfpipe nircam run --all` runs the three in order. Each phase skips work that is already done, so a phase can be re-run after adding data or changing a setting.

## Astrometric Alignment

Alignment has two goals. Exposures must land in the right place on the sky (*absolute* astrometry), and exposures that overlap must agree with each other (*relative* astrometry). The second matters most for anything that compares images: a mosaic built from visits that disagree by a few milliarcseconds has a broadened PSF, and difference imaging between epochs shows residuals at every bright source.

Fitting each visit to an external catalog on its own gives good absolute astrometry but leaves visits agreeing only as well as the catalog allows. The pipeline therefore aligns in two stages.

### Stage 1: Each Visit to the Catalog

Sources are detected on every exposure and centroided in a fixed Gaussian window (sigma of 1.5 pixels), so a source is measured the same way in every exposure. The exposures of a visit are first fitted to each other on the sources they share, then the visit as a whole is fitted to the catalog with one linear transformation.

An exposure that cannot be fitted (too few matched sources, or a residual above the configured limit) is marked as not aligned. It keeps its original WCS, is left out of mosaics, and is still shown for inspection.

### Stage 2: Visits to Each Other

All visits of a filter are then solved together, in one least-squares fit over the whole field:

- **Shared sources tie the visits.** A source seen by two or more visits must land at one position. Each visit takes one linear map (shift, rotation, scale and shear) to make that so.
- **No visit is the reference.** Every visit is solved for at once. No instrument geometry, dither pattern or relation between filters is assumed.
- **The catalog places the field.** Stationary catalog sources hold the solution to the sky, weighted by their position errors, so the visits cannot drift as a group.
- **Stars are used at the right epoch.** Catalog stars with proper motions are propagated to the date of each visit.
- **Short-wavelength detectors take their own shift.** A NIRCam short-wavelength visit covers the sky with eight detectors, and offsets between them of several milliarcseconds are not captured by one map per visit. Each short-wavelength detector therefore takes a small shift on top of its visit's map, solved in the same fit. A detector with too few shared sources takes no shift.

A visit that shares few sources with the rest of the field is still solved and is reported as weakly tied.

The tie is redone whenever a filter's set of exposures, the catalog, or the tie settings change. An exposure is rewritten only if its solution moved by more than 0.1 mas, so unchanged visits and the mosaics built from them stay as they are.

### Catalogs

A field names up to two catalogs:

- The **absolute** catalog is an external catalog that fixes the field on the sky (for example Legacy Surveys DR10, or Gaia).
- The **reference** catalog is optional: a denser catalog in the same frame, built from the field's own deepest filters with `cfpipe nircam refcat build`. Extracted sources are far more numerous and more precise than those of an external catalog, which matters for shallow or narrow filters with few bright sources.

Align uses the reference catalog when the field names one, and the absolute catalog otherwise. The usual sequence for a new field is to align the deep long-wavelength filters to the absolute catalog, build the reference catalog from them, and then align every filter to it.

### Configuration

The catalogs are named per field in `fields.toml`:

```toml
[myfield.align]
enabled   = true
absolute  = "myfield_ls_dr10_refcat.ecsv"
reference = "myfield_reference.ecsv"
```

Alignment settings live in the pipeline configuration under `[nircam.align]`, and the tie's under `[nircam.align.tie]`. The ones most often changed:

| Setting | Default | Meaning |
|---------|---------|---------|
| `tie_visits` | `true` | Run stage 2. `false` leaves each visit on its own catalog fit |
| `tie.detector_shift` | `"sw"` | Which detectors take their own shift: `"sw"`, `"all"` or `"none"` |
| `tie.min_detector_ties` | `15` | Shared-source ties a detector needs before it takes a shift |
| `tie.tolerance` | `0.1` | Change (mas) below which an exposure is not rewritten |
| `max_residual_arcsec` | `0.1` | Stage 1 residual above which an exposure is marked not aligned |

### What Is Recorded

Each aligned exposure carries its solution in its header (`CFP_ALGN`, with the catalog it was aligned to, and `ALGN*` diagnostic keywords), the WCS it had before alignment, and the table of detections used. The tie writes one table per filter with each visit's map, and one with each detector's shift, beside the field's catalogs.

### Performance

Measured on Abell 2744 (20 filters, eight epochs) by comparing source positions between mosaics of different epochs, as median offsets in 1-arcmin cells:

| Filters | Typical cell offset | 90% of cells below |
|---------|--------------------|--------------------|
| Long-wavelength | 0.7 to 1.1 mas | 2.3 mas |
| Short-wavelength | 0.8 to 1.1 mas | 2.6 mas |

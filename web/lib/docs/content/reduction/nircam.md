# NIRCam Pipeline

The CAMPFIRE NIRCam pipeline reduces raw JWST/NIRCam exposures (`_uncal.fits` files from MAST) into aligned, background-subtracted mosaics. It runs the STScI [JWST calibration pipeline](https://jwst-pipeline.readthedocs.io/) for detector processing, flat-fielding and flux calibration, and adds its own steps for artifacts, backgrounds, detector noise, astrometry, outlier rejection and drizzling. This page describes each step in order, with its default settings.

Settings can differ from the defaults per field. A data release records, for each instrument, the versions of `campfire-pipeline`, `jwst` and the CRDS context it was reduced with, and, for each mosaic, the exposures it was built from (the `mosaic_inputs` table). The manifest file of each mosaic holds the full record: its inputs, the configuration of every step, the software versions and the astrometric catalog.

## Phases

The reduction runs in three phases, each one command:

| Phase | Command | What it does |
|-------|---------|--------------|
| **Process** | `cfpipe nircam process` | Every step that runs on one exposure: detector processing, snowball correction, persistence flagging, wisp subtraction, flat-fielding and flux calibration, edge flagging, and background and 1/f noise subtraction |
| **Align** | `cfpipe nircam align` | Astrometric alignment of every exposure of a filter, over the whole field |
| **Combine** | `cfpipe nircam combine` | Masks, outlier rejection, drizzling onto the tiles of the field, and background subtraction of each mosaic |

Each phase skips work that is already done, so a phase can be re-run if interrupted.

## Process

The process phase runs the following steps on every exposure, in this order. Each exposure is one detector of one JWST exposure, and stays a single file that each step updates.

### Detector processing

The JWST `Detector1Pipeline` turns the ramps into a count-rate image. The pipeline runs it with group scaling, data-quality initialization, saturation flagging (grown by one pixel), IPC, superbias, reference-pixel correction, RSCD, first- and last-frame rejection, linearity, dark subtraction, reset, persistence, jump detection and ramp fitting. Jump detection uses a 4σ rejection threshold and flags snowballs: large jump events are expanded as ellipses and also masked in the following integration. The in-ramp persistence step flags, within one exposure, the groups that follow a saturation; it acts on exposures with more than one integration. Charge migration, EMI correction and `clean_flicker_noise` are not run; 1/f noise is removed later, in the background step.

### Jump-flag bias

Ramp fitting assumes a linear ramp, but the mean ramp of a NIRCam exposure carries a small frame-wide curvature that survives the calibration. A pixel whose ramp was split by a jump flag then reads a slightly different count rate from the same curved baseline than its neighbors. Inside a snowball, where thousands of contiguous pixels share one flag pattern, this offset shows as a disk on the sky.

The pipeline measures the offset directly. For each pattern of flagged groups, it applies the same pattern to unflagged pixels, refits their ramps with the same ramp fitter, and takes the difference from their original rates as the bias of that pattern, per detector zone (amplifier column and detector half). It then subtracts the bias from the flagged pixels. The error and data-quality arrays are not changed. Exposures with more than one integration or more than 16 groups are skipped.

### Persistence

A pixel saturated in one exposure is flagged `DO_NOT_USE` and `PERSISTENCE` in the later exposures of the same detector whose midpoint falls within a set time of the end of that exposure. The time is the one measured for each detector by the `snowblind` package (from 2238 s for NRCA1 to 12602 s for NRCB4).

### Wisps

Wisps are scattered-light features fixed to the detectors, significant on the short-wavelength detectors A3, A4, B3 and B4. The pipeline fits and subtracts them in the count-rate image, before flat-fielding.

By default it uses the non-negative matrix factorization (NMF) templates of Wu et al. (2026, arXiv:2601.15958): a small basis of wisp components per detector and filter is fitted to each exposure by non-negative least squares, so the wisp model can change shape from one exposure to the next. The fit uses the pixels above 50% of the template's peak. Sources are masked at 3σ, dilated by 8 pixels, and the mask is rebuilt on the wisp-subtracted image up to five times, so that a bright wisp is not masked as a source. For a detector and filter with no NMF template, the pipeline instead subtracts the STScI wisp template, scaled to the exposure.

### Flat-fielding and flux calibration

The JWST `Image2Pipeline` assigns the WCS and applies the flat field and the photometric calibration, from the CRDS reference files of the context in use. Its background subtraction and resampling are not run. After this step the science and error arrays are in MJy/sr. CAMPFIRE applies no further photometric correction.

### Detector edges

The outer rows and columns of each detector are flagged `DO_NOT_USE`, working inward from each edge until the absolute mean of a row or column falls below the scatter of the row or column means.

### Background and 1/f noise

One step removes the background level, 1/f noise and the smooth sky from each exposure. It works on the flux-calibrated image and repeats three times, rebuilding the source mask on the corrected image each time:

1. **Source mask.** Sources are detected in four tiers, from a heavily smoothed image to a nearly unsmoothed one. A tier keeps the regions above 0.5σ that contain at least a few connected pixels above 1.5σ, so the faint outskirts of real sources are masked but faint stripes are not. Each region is then dilated. Pixels flagged as jumps, saturated or persistent are kept out of the fits. Mask sizes are angular: lengths in pixels are halved for the long-wavelength detectors, whose pixels are twice as large.
2. **Conditioning model.** A coarse two-dimensional model of the residual (96 rows by 32 columns per box on the short-wavelength detectors) is fitted and taken out of the image the following terms are measured on, so that sky gradients and diffuse scattered light do not leak into the per-amplifier terms. It is not subtracted from the data.
3. **Pedestal.** The background level of each of the four amplifiers, as a 3σ-clipped median.
4. **Column pattern.** The clipped median of each column.
5. **Row pattern (1/f noise).** For each amplifier, the offsets of its rows are modeled as a Gaussian process along the row index, at two correlation lengths (5 and 20 rows), so heavily masked rows are interpolated from their neighbors on the same amplifier rather than measured from a few pixels.
6. **Smooth sky.** A two-dimensional background (photutils `Background2D`, boxes of about 1 arcsec, 32 pixels on the short-wavelength detectors, median-filtered over 3 × 3 boxes) is fitted with the source mask grown by a further 0.6 arcsec, and subtracted.

The step then rescales the read-noise variance of the exposure so that it matches the variance measured on the masked, background-subtracted sky (in blocks of 7 × 7 pixels). The drizzle weights and the mosaic error map are built from this variance.

### Optional steps

Two further process steps act only where a field asks for them:

- **Diagonal stripes.** Scattered light from an off-axis bright star can leave straight diagonal stripes across an exposure. For fields where this was seen, the pipeline searches a given range of angles for the stripe direction and subtracts the stripe pattern per amplifier, skipping exposures where no stripe signal is found.
- **Manual offsets.** An exposure whose recorded pointing is too far off for alignment to recover is given a fixed offset in position (and optionally rotation and scale) before alignment.

## Astrometric alignment

CAMPFIRE aligns exposures to external reference catalogs (for absolute astrometry) and to each other (for relative astrometry). The method below is the `align` phase. It is off by default and enabled for each field. In fields where it is not enabled, each exposure is aligned during the process phase with JHAT, which fits each detector of each exposure to a reference catalog with a shift and a rotation. The manifest of each mosaic records which of the two methods was used and the catalog its exposures were aligned to, and the catalog is distributed with the release.

The `align` phase is optimized for relative astrometry, while the external reference catalog fixes the field on the sky. It works one filter at a time and operates in two stages.

### Stage 1: Each Visit to the Catalog

Alignment first proceeds on a visit-by-visit basis, to ensure optimal relative astrometry across dithers. Sources are detected in every exposure (on the signal-to-noise image, at 3σ over at least 15 pixels, keeping sources with integrated S/N above 10) and centroided in a fixed Gaussian window with a sigma of 1.5 pixels, so a source is measured the same way in every exposure. Within each visit, the WCS of the exposures are fit to each other on the sources they share (where dithers overlap). Then the visit as a whole is fit to the reference catalog with a linear transformation.

An exposure that cannot be fit (too few matched sources, or a residual above 0.1 arcsec) is marked as not aligned and keeps its original WCS. Such exposures are left out of mosaics.

### Stage 2: Visits to Each Other

Second, all visits of the filter are solved jointly, in one least-squares fit over the whole field. The fit uses the reference catalog to place the field and ties overlapping visits to each other through the sources they share. Each visit takes one linear map (shift, rotation, scale and shear). Each short-wavelength detector of a visit is allowed a small shift of its own on top of the visit's map, solved in the same fit, when it has at least 15 ties to sources shared with other visits and detectors.

A visit that shares few sources with the rest of the field is still solved, though its astrometry then rests mostly on the reference catalog.

The joint solve is redone whenever a filter's set of exposures, the catalog or the settings change. An exposure is rewritten only if its solution moved by more than 0.1 mas, so unchanged visits and the mosaics built from them stay as they are.

### Catalogs

Alignment uses one of two catalogs:

- The **absolute** catalog is an external catalog that fixes the field on the sky (for example Legacy Surveys DR10, or Gaia).
- The **reference** catalog is optional: a denser catalog in the same frame, built from the field's own deepest filters. Its sources are far more numerous and more precise than those of an external catalog, which matters for aligning shallower exposures with few detections.

Alignment uses the reference catalog when the field has one, and the absolute catalog otherwise. The usual sequence for a new field is to align the deep long-wavelength filters to the absolute catalog, build the reference catalog from them, and then align every filter to it.

In either catalog, stars with a proper motion (for example from Gaia) are moved to the date of each visit.

The reference catalog is built by tying the visits of its filters (by default F277W, F356W and F444W) jointly against the absolute catalog, drizzling them, stacking them with inverse-variance weights and extracting their sources. Sources of the absolute catalog with a proper motion keep their catalog position and motion.

### Performance

Measured on Abell 2744 (20 filters, eight epochs) by comparing source positions between mosaics of different epochs, as median offsets in 1-arcmin cells:

| Filters | Typical cell offset | 90% of cells below |
|---------|--------------------|--------------------|
| Long-wavelength | 0.7 to 1.1 mas | 2.3 mas |
| Short-wavelength | 0.8 to 1.1 mas | 2.6 mas |

## Combine

The combine phase builds the mosaics of a field one filter at a time. Only exposures that completed the process phase and, where the align phase is enabled, alignment are used.

### Masks and exclusions

Exposures can be inspected and artifacts (residual wisps, claws, scattered light) masked by hand, or a whole exposure excluded. A drawn mask is stored alongside the exposure and applied when the mosaic is built, so it can be changed without reprocessing. Two further masks are optional and set per field: a diffraction-spike mask, which masks the predicted spikes of Gaia stars where another roll angle covers the same sky, and a mask of pixels that are flagged in most exposures of a detector. Every masked pixel is excluded from outlier rejection and from the drizzle. The manifest of each mosaic lists the excluded exposures.

### Outlier rejection

Cosmic rays and other transients missed by jump detection are found visit by visit. All exposures of the same program that overlap the visit are drizzled onto a common frame at the native pixel scale, their median is computed, and the median is mapped back onto each exposure. A pixel is flagged where it departs from the median by more than 3σ, or 2σ next to a flagged pixel (the criteria of the JWST outlier-detection step, with derivative scale factors of 1.2 and 0.7). Optionally, set per field, a large connected region of flagged pixels (a detector-fixed artifact whose core was caught) is grown through its connected faint wings, sparing neighboring galaxies, so the wings do not reach the mosaic. The flags are kept beside each exposure and do not change it.

### Drizzle

The exposures are drizzled onto each tile of the field with a square kernel and a pixfrac of 1.0. Each input pixel is weighted by the inverse of its read-noise variance (`ivm` weighting), and pixels flagged `DO_NOT_USE` (including masked pixels and outliers) are left out. The default output pixel scale is 30 mas for every filter; the pixel scale is part of each mosaic's name. The error map is the square root of the drizzled total variance (read noise, Poisson noise and flat-field noise). Pixels with no data are NaN in the science image.

A **tile** is the output grid of a mosaic: a gnomonic (TAN) projection with its own size and rotation. A small field has one tile; a large field is divided into overlapping tiles that share one tangent point and rotation. An exposure goes into every tile its footprint overlaps.

An **epoch** is a subset of a field's exposures, chosen by date range or by file name, drizzled into mosaics of its own. Where an epoch holds all of a tile's exposures, its mosaic is the mosaic of the whole field.

### Mosaic background subtraction

Each mosaic is then background-subtracted once more, to remove what the per-exposure step left. The method is adapted from `nircamx`:

1. A clipped ring-median filter (inner radius 80 pixels, width 4 pixels) removes large-scale structure before source detection.
2. Sources are detected in four tiers of decreasing smoothing (kernels of 25, 15, 5 and 2 pixels), each at 1.5σ, and dilated by 33, 25, 21 and 19 pixels. Detection runs on the science image multiplied by the square root of the weight map, so one threshold holds at every depth of the mosaic.
3. A two-dimensional background (photutils `Background2D`, 10-pixel boxes, 3σ clipping, biweight location, median-filtered over 5 × 5 boxes) is fitted to the unmasked pixels.
4. A negativity guard then limits the background so that the subtracted mosaic has no significant negative structure. Since the true flux is not negative, the observed flux floor bounds the background from above, even under the source mask: the background is capped by the lower envelope of the data, estimated without a source mask in boxes of 32, 64 and 128 pixels (the lowest of the three, plus a margin set on empty sky), and coherent negative regions that remain are raised to 2σ below zero.

Pixel sizes above are mosaic pixels (30 mas by default). The mask of this step is the mosaic's source mask product.

## Products

The pipeline writes, for each filter, tile, pixel scale and epoch, a set of files named `mosaic_nircam_<filter>_<field>_<pixel scale>_<tile>` (followed by `_<epoch>` for an epoch mosaic) and a suffix:

| File | Contents | Units |
|------|----------|-------|
| `_sci.fits` | Background-subtracted science image; NaN where there are no data | MJy/sr |
| `_err.fits` | 1σ uncertainty per pixel, from the drizzled variance | MJy/sr |
| `_wht.fits` | Drizzle weight: the sum of the input weights, proportional to inverse variance | |
| `_srcmask.fits` | Mask of the mosaic background fit, as bits: bit 0 for pixels with no data, bits 1 to 4 for the four detection tiers | |
| `_exp.fits` | Exposure map on the mosaic grid: `EXPTIME`, the summed exposure time of the inputs that contribute to each pixel, and `NEXP`, their number | s, count |
| `_manifest.json` | What the mosaic was built from: each input exposure with its hash, program, date, calibration software version and CRDS context; the excluded exposures; the configuration of every step; the tile; the software versions; the alignment catalog | |

The science header carries `PIXAR_SR`, the area of an output pixel in steradians: multiply by it to convert MJy/sr to MJy per pixel. The image files are distributed gzipped (`.fits.gz`). The pipeline version is recorded in the manifest and in the release's tables, not in the headers of the image files.

Each field also has an exposure map per filter, `expmap_<field>_<filter>.fits`: a north-up map of the summed exposure time (in s, at 0.5 arcsec per pixel by default) built from the footprints of the exposures, which does not account for masked pixels. A layout plot of the field, thumbnails and quick-look images of each mosaic, and the astrometric catalog the field was aligned to (`astrom_cat_<hash>_<name>`) complete the set.

See [Data Products](/docs/data-products) for how the files are distributed and versioned.

## Heritage

The NIRCam pipeline is largely based on the CEERS and COSMOS-Web pipelines developed by M. Bagley and M. Franco, respectively. The mosaic background subtraction is adapted from `nircamx` (H. C. Ferguson). Wisp subtraction uses the `nmfwisp` templates of Wu et al. (2026), and persistence flagging uses the `snowblind` package.

## Known limitations

- **Extended emission.** The per-exposure smooth-sky fit (boxes of about 1 arcsec) and the mosaic background subtraction remove structure that is not masked as part of a source. Intracluster light and the faint outskirts of large galaxies are partly removed with the background.
- **Diffraction spikes.** The per-exposure sky fit removes a small part of the light in the diffraction spikes of bright stars (about 1% in the one case measured). Shallow negative troughs can remain beside the extended halos of the brightest stars.
- **Correlated noise.** Drizzling correlates the noise of neighboring output pixels, most strongly for the long-wavelength filters, whose native pixels (63 mas) are twice the default output scale. The error map does not include this correlation; the noise in an aperture is larger than the error map implies.
- **Error estimate.** The error map is computed with a kernel-weighted variance estimator. On the one tile compared, it is about 3% larger than the estimate of the JWST pipeline's resampling in well-covered regions and up to about 13% larger at the edges of the coverage.
- **Wisps and artifacts.** Wisp templates do not exist for every detector and filter (for example F140M); those exposures are corrected with a single scaled template. Claws, scattered light and residual wisps are removed only where they were masked by hand, and not every exposure has been inspected.
- **Alignment method.** Fields aligned with JHAT are fitted exposure by exposure to the catalog, without the joint solve across visits, so overlapping visits agree only as well as the catalog allows: several mas or more with an external catalog such as Legacy Surveys.

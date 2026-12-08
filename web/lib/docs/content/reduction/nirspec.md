# NIRSpec Pipeline

This page describes how CAMPFIRE reduces JWST/NIRSpec multi-object (MSA) and fixed-slit spectroscopy, from the raw exposures to the extracted spectra, the automatic redshift fit and the emission-line fit. The reduction wraps the STScI [JWST calibration pipeline](https://jwst-pipeline.readthedocs.io/) (`jwst`) and replaces or adds steps where the CAMPFIRE pipeline (`campfire-pipeline`, `cfpipe`) departs from it. The defaults described here are those of the current pipeline; where a setting can be changed per observation, this page says so.

The files a release holds, and every column in them, are described in the [file reference](/docs/data-products/fits-columns).

## Software versions

Since pipeline version 1.0.0, the pipeline runs `jwst` 3.0.0 with the CRDS context `jwst_1614.pmap`. Spectra reduced with earlier versions keep the versions they were reduced with. A release records them for every spectrum, in the `cfpipe_version`, `jwst_version` and `crds_context` columns of its `spectra` table; the same values are in the primary header of each spectrum file (`CMPFRVER`, `CAL_VER`, `CRDS_CTX`), with the name of every reference file used.

## Overview

| Step | What it does |
|---|---|
| Detector processing | `jwst` `Detector1Pipeline` with in-ramp 1/f cleaning, then an iterative background and 1/f correction of each count-rate image |
| Calibration | `jwst` `Spec2Pipeline` run separately for each source in each exposure, assuming a point source |
| Stuck-closed shutters | Automatic detection and hand flags; flagged shutters are removed and the source recalibrated |
| Nodded background | Each exposure minus the other nod positions of the same MSA configuration |
| Combination and extraction | `jwst` `Spec3Pipeline` combines the exposures in 2D; CAMPFIRE extracts the 1D spectrum (optimal and boxcar) |
| Redshift fitting | Template fit on a velocity-spaced redshift grid |
| Emission-line fitting | Line fluxes, equivalent widths and kinematics at the inspected redshift, after visual inspection |

A spectrum is produced for every source the MSA metadata file places in a shutter (sources with negative IDs, which the metadata file uses for virtual sources, are skipped). Each grating and filter combination is reduced, extracted and fit as a separate spectrum: spectra of the same source in different gratings are never combined.

## Detector processing

### Ramp fitting and in-ramp 1/f cleaning

Each raw (`uncal`) exposure is processed with the `jwst` `Detector1Pipeline`. The pipeline enables the jump step's large-event (snowball) flagging, which dilates the flagged region around large cosmic-ray events; the other jump parameters are the `jwst` and CRDS defaults. The `jwst` picture-frame step is always skipped, because the picture frame is removed later from the count-rate image.

The `jwst` `clean_flicker_noise` step is on by default. It removes 1/f noise from each group image before the ramp fit, using median statistics and 1.5σ clipping. The step is given CAMPFIRE's own mask of the spectral traces rather than the one it builds itself (see below). If that mask cannot be built, the step builds its own; if the step cannot mask science regions at all (for example, when no open shutter falls on a detector), the exposure is processed again without science masking.

### Background and 1/f correction

The pipeline then subtracts a background model from each count-rate image, built iteratively (five passes). Each pass fits these components, in order, to what the previous passes left:

1. **Picture frame.** The STScI picture-frame reference file from CRDS, a pattern of elevated signal toward the detector edges, is fit in four horizontal bands of 512 rows, each band with its own scale factor and constant offset.
2. **Smooth 2D background.** Off by default. When enabled, a sigma-clipped median background in boxes of 64 × 64 pixels.
3. **Column 1/f.** For each detector column, a scale factor times the picture-frame template plus a constant, fit with outlier rejection. Where no picture-frame reference is available, or a column of the template is flat, the median of the column is used instead.
4. **Row 1/f.** The median of each row. PRISM data only.

The fits use only background pixels. The mask excludes the traces of every MSA slitlet (following the curvature of each trace from the slitlet's WCS), the failed-open shutters, the five fixed slits (grown by 3 pixels in the cross-dispersion direction), and pixels with any data-quality flag. The traces are masked over a wavelength range wider than the nominal one, to cover light beyond the nominal limits: 0.50–5.6 µm for PRISM, 0.70–2.5 µm for G140M and G140H, 1.66–4.0 µm for G235M and G235H, and 2.87–5.5 µm for G395M and G395H. At each pass, pixels more than 2σ above the background level are also clipped. Regions of an exposure can be masked by hand (for example, an artifact); those pixels are flagged as unusable, so they are left out of both the background fit and the spectrum.

After the subtraction, the read-noise variance (`VAR_RNOISE`) is rescaled so that the background pixels, divided by their read-noise sigma, have unit variance (sigma-clipped). Only the read-noise variance is rescaled; the Poisson and flat-field variances are not changed.

## Calibration

### Source-by-source calibration

The `jwst` `Spec2Pipeline` is run once for each source in each exposure. For each source the pipeline writes an MSA metadata file that contains only that source's slitlet, removes background shutters that are not contiguous with the source's slitlet, and removes any shutter flagged as stuck closed. The `Spec2Pipeline` steps are the `jwst` defaults, except that its background subtraction, bar-shadow correction, 2D resampling and 1D extraction are skipped; background subtraction and extraction are done by CAMPFIRE's own steps described below.

Every source is treated as a point source: its stellarity in the MSA metadata is set to 1. The `jwst` path-loss correction for a point source, at the source's position within the shutter, is therefore applied to every spectrum, and the `jwst` wavelength zero-point correction for the position in the shutter is applied as for a point source. The SCI extensions of the spectrum file record this (`SRCTYPE`, `STLARITY`, `PTHLOSS`).

When `jwst` treats a slitlet as holding no source (for example, when the source's shutter is stuck closed in that exposure), it calibrates the slitlet as uniformly illuminated. The pipeline rescales such exposures to consistent units, marks them as having no source flux, and leaves them out of the combined spectrum.

### Empirical wavelength correction

An empirical wavelength zero-point correction from JADES DR4 ([Scholtz et al. 2025](https://arxiv.org/abs/2510.01034)), which depends on wavelength and on the source's position in the shutter, can be added to the CRDS `wavecorr` reference file. It is off by default and can be enabled per observation.

### Extended wavelength coverage for G140M and G235M

The F070LP, F100LP and F170LP filters pass light redward of the nominal red limits of G140M and G235M, but the CRDS flat-field and wavelength-range reference files stop at the nominal limit. For G140M/F070LP, G140M/F100LP and G235M/F170LP, the pipeline can extend the reduction to 5.3 µm. It builds extended flat fields (for F100LP and F170LP, the measured flat held constant beyond its last measured wavelength; for F070LP, the extended F100LP flat joined onto the F070LP flat) and an extended wavelength range, and uses a CAMPFIRE flux calibration of the extended range. The background mask of the detector step is widened to the same red limit, so that this light is not subtracted as background. The pipeline refuses to run the extension if the CRDS context resolves the flats or the photometric calibration to versions other than those the extended calibration was derived against.

The extension is off by default and is enabled per observation. The H gratings are never extended.

### Stuck-closed shutters

Some MSA shutters fail to open. The pipeline detects stuck-closed shutters automatically from the rectified 2D spectrum of each exposure: it divides the slitlet into the regions of its shutters and, in each, counts the fraction of pixels whose signal is below twice the read-noise sigma (a metric adapted from msaexp). A shutter is flagged when that fraction exceeds a threshold in every exposure of the source: 0.5 for PRISM and 0.9 for the gratings. Detection is on for PRISM and off by default for the gratings, where it can be enabled per observation.

Shutters can also be flagged by hand, including from the portal's inspection pages. Where a source has a hand-made entry, it takes precedence over the automatic detection for that source.

Flagged shutters are removed from the source's MSA metadata and the source is calibrated again, so the stuck shutter is treated as closed. A source whose own shutters are stuck closed in every exposure gets no spectrum. The shutters removed for each exposure are recorded in the spectrum file's `EXPOSURES` table.

### Nodded background subtraction

The background is removed by subtracting exposures taken at the other nod positions. Exposures are grouped by source, MSA configuration, detector and (for patterns with sub-pixel dithers) sub-pixel position; within a group, each exposure is the science exposure in turn and the others are its background. Groups of two, three or five exposures are supported. For each science exposure the pipeline:

1. inverts the path-loss correction of the science and background exposures, since the source sits at a different position in the shutter at each nod;
2. subtracts the per-pixel mean of the background exposures after 3σ clipping, using the `jwst` background step;
3. re-applies the path-loss correction to the result.

The `jwst` background step subtracts the background from the data but does not add its uncertainty to the error and variance arrays (see Known limitations). An exposure with no nod partner is not background-subtracted and is left out of the spectrum.

The background exposures can be chosen by hand per observation, when some exposures are compromised; an exposure can also be excluded from the combination this way. The background exposures used for each exposure, and whether they were chosen by hand, are recorded in the spectrum file's `EXPOSURES` table.

## Combination and extraction

### Combining exposures

By default the background-subtracted exposures of a source in one grating are combined in 2D: the `jwst` `Spec3Pipeline` rejects outliers and resamples all exposures, from both detectors, onto a common rectified grid. The 1D spectrum is then extracted from this combined 2D spectrum.

The pipeline can instead extract each exposure group separately and combine the 1D spectra. The spectra are resampled onto the wavelength grid of the combined 2D spectrum (with `spectres`), averaged per pixel with exposure-time weights, and, where three or more spectra contribute, cleaned with 3σ clipping (five iterations). A file made this way records it in its primary header (`CMPFRSTG = 'stage3-1d'`, with the number of spectra combined in `NCOMBINE`) and carries an `n_combined` column. Its 2D extensions still hold the combined 2D spectrum of all exposures.

### Optimal and boxcar extraction

The 1D spectrum is extracted from the combined 2D spectrum in four ways, all stored in the spectrum file:

| Extraction | Weights | Columns |
|---|---|---|
| Optimal | Spatial profile measured from the data, inverse-variance weighted ([Horne 1986](https://ui.adsabs.harvard.edu/abs/1986PASP...98..609H)) | `fnu`, `flam` |
| 3-pixel boxcar | Uniform, ±1.5 pixels | `fnu_3px`, `flam_3px` |
| 4-pixel boxcar | Uniform, ±2.0 pixels | `fnu_4px`, `flam_4px` |
| 5-pixel boxcar | Uniform, ±2.5 pixels | `fnu_5px`, `flam_5px` |

The extraction aperture and its center are those of the `jwst` 1D extraction of the combined spectrum, centered on the expected position of the source. For the optimal extraction, the 2D spectrum is collapsed along the wavelength axis (median) into one spatial profile; the profile is restricted to the extraction aperture, negative values are set to zero, and it is normalized to unit sum. The same profile is used at every wavelength. For a fixed-slit spectrum the profile is not restricted to the aperture, since there are no MSA bars and neighboring shutters to exclude. The boxcar apertures are centered on the center of the extraction aperture, with fractional weights at their edges. Pixels with zero resampling weight are excluded.

If the profile inside the aperture is unusable (fewer than three positive pixels, or positive flux less than half of the total absolute flux, which happens for example after over-subtraction of the background), the optimal extraction falls back to the 3-pixel boxcar profile. The primary header keyword `CMPFROPT` records which was used: `optimal` or `boxcar-3px`. The release tables do not carry this keyword; it is read from the file.

The optimal extraction is the one shown on the portal and the one used by the redshift and emission-line fits.

## Redshift fitting

Every spectrum is fit for a redshift automatically. The result is a starting point: objects are then [visually inspected](/docs/inspection), and the inspected redshift and its quality grade are what the catalog reports as the redshift of an object. Each grating is fit separately.

### Templates

At each trial redshift the spectrum is fit with a non-negative linear combination of 45 templates:

- **17 continuum templates**, stellar population models made with `bagpipes` ([Carnall et al. 2018](https://ui.adsabs.harvard.edu/abs/2018MNRAS.480.4379C)) from the BPASS v2.2.1 binary-star models (initial mass function `imf135_300`), with the Salim et al. (2018) attenuation law. Sixteen have delayed-τ star-formation histories, with an age of 10 Myr or of 20%, 50%, 80% or 95% of the age of the universe at the redshift, and one is a post-starburst template: constant star formation for 50 Myr that stopped 30 Myr earlier, behind steep dust. The templates evolve with redshift: the metallicity of the delayed-τ templates decreases linearly by a factor of 2 from z = 0 to z = 10, and most of them have their attenuation boosted by up to a factor of 4 around z ≈ 2.8 (a Gaussian in redshift with σ = 2). The continuum templates are computed in redshift bins (bin edges at z = 0, 0.5, 1, 2, 3, 4, 5, 7, 9, 12, 15 and 20), at the physical parameters of each bin's midpoint.
- **20 emission-line templates**, from Lyα to Paα. Several lines are grouped in one template with fixed ratios (for example, the [OIII]λλ4959,5007 doublet at 1:2.98, and Hβ together with Hα at 1:2.86).
- **4 broad-line templates**: Hα and Hβ, each with Gaussian full widths at half maximum of 1500 and 3000 km/s.
- **3 blackbodies** (500, 2500 and 5000 K, set to zero blueward of Lyα) and **1 modified blackbody**.

All templates are attenuated by the intergalactic medium ([Inoue et al. 2014](https://ui.adsabs.harvard.edu/abs/2014MNRAS.442.1805I)) and convolved to the resolution of the grating. The line-spread function comes from the grating's nominal resolving-power curve, scaled by 1.3 for PRISM and 1.5 for the gratings, since the spectra of compact sources are sharper than the uniformly illuminated slit the nominal curve describes.

### Fit

The fit uses the optimal extraction (`fnu`). The first and last five valid pixels are excluded, and the uncertainties are given two floors: 10% of the absolute flux, and the running median of the uncertainties over 15 pixels.

The redshift grid is evenly spaced in velocity. A coarse pass covers the full range; a fine pass then covers ±3000 km/s around the best coarse redshift.

| Grating | Redshift range | Coarse spacing | Fine spacing |
|---|---|---|---|
| PRISM | 0–20 | 500 km/s | 30 km/s |
| G140M, G235M, G395M | 0–15 | 100 km/s | 10 km/s |
| G140H, G235H, G395H | 0–15 | 30 km/s | 5 km/s |

At each redshift, the template coefficients are found by non-negative least squares (Lawson–Hanson). The best-fit redshift is the minimum of χ² over the merged coarse and fine grids; it is the spectrum's `redshift_auto`, and the minimum is `chi2_min`.

### Confidence

The confidence is computed from the χ² curve as

p(z) = exp[−(χ²(z) − χ²_min)],

summed over the grid points within |z − z_best| ≤ 0.03 and divided by the sum over all grid points. It is given in percent, in the `confidence` column of the `spectra` table. A high value means one isolated minimum; a low value means competing solutions.

## Emission-line fitting

Emission lines are fit only after inspection, at the redshift of the object as inspected. By default only objects whose redshift quality is probable or secure are fit. Every spectrum of such an object, in every grating, is fit at the object's redshift. The fit is made again when the inspected redshift, its quality or the spectrum changes.

### Lines

The line list holds 43 lines from Lyα to Paα, with rest-frame vacuum wavelengths. Three doublets have fixed flux ratios: [OIII]λ4959 = [OIII]λ5007 / 2.98, [NII]λ6548 = [NII]λ6583 / 2.94, and [OI]λ6363 = [OI]λ6300 / 3.03 (Storey & Zeippen 2000). Seven close doublets with free ratios (NV, CIV, OIII], CIII], MgII, [OII] and [SII]) are also reported as a total under the doublet's own name (for example `OII3727`): the sum of the two components, with their covariance, where the grating resolves them, and the single blended measurement where it does not. The total means the same thing in every grating, so selections should use it.

### Method

The optimal 1D spectrum is converted to f_λ. Every line that falls on the valid wavelength range gets a window of ±4σ (plus the allowed velocity offset) around its expected wavelength; overlapping windows are merged into complexes, and each complex is fit independently with 8 pixels of continuum on each side and the other complexes' lines masked. Within a complex, each line is a Gaussian integrated over each pixel, with width σ² = σ²_LSF + (σ_v λ / c)², where σ_LSF comes from the same resolution curve and scaling as the redshift fit. The continuum is a first-order polynomial. Lines closer than 2σ are reported as one blend, under the line that is typically the stronger of the two.

The kinematics are fit in two passes. In the first, each complex has its own velocity offset (within ±1000 km/s for the gratings and ±2500 km/s for PRISM) and intrinsic dispersion (10–600 km/s). Complexes with a line detected at S/N ≥ 5 set the spectrum's global velocity offset and dispersion, as their inverse-variance-weighted mean. In the second pass every other complex is refit with its kinematics fixed to these global values. When no complex qualifies, the offset is fixed to 0 and the dispersion to 100 km/s, and this is flagged.

On the gratings (never PRISM), a broad Gaussian component (σ of 800–5000 km/s) is tried on the permitted lines, and kept when it improves χ² by at least 25 and its flux has S/N ≥ 3.

Uncertainties come from the covariance of the final least-squares fit, without rescaling by χ². Fluxes may be negative, so a non-detection carries a flux and its uncertainty from which a limit can be formed. A line counts as detected at S/N ≥ 3. The rest-frame equivalent width is the flux divided by the continuum at the line and by (1 + z); it is left empty when the continuum is not detected at the line.

### Outputs

Each fit is written to a line-fit file next to the spectrum (described in the [file reference](/docs/data-products/fits-columns)). In a release, the global results of each fit (the redshift it was made at and where it came from, the redshift from the global velocity, the global kinematics, counts of lines, χ², and the versions) are a row of the `line_fits` table, and each line, broad component and doublet total is a row of the `lines` table. Both join to `spectra` on `spectrum_id`. A fit made before the object's redshift or the spectrum last changed is marked in `line_fits` (`stale_redshift`, `stale_spectrum`).

## Fixed-slit spectra

Fixed-slit exposures go through the same steps. Only the primary slit of the exposure is extracted, as source ID 1, and the nods along the slit are subtracted from each other as for the MSA. Sources placed in a fixed slit within an MSA observation are handled as MSA sources, except for the unrestricted extraction profile. The spectrum file records a fixed-slit source and the slit (`CFFXSLT`, `CFFSSLIT`).

## Units

| Quantity | Unit |
|---|---|
| Wavelength | µm (vacuum) |
| 1D flux density, `fnu` columns | µJy |
| 1D flux density, `flam` columns | erg s⁻¹ cm⁻² Å⁻¹ |
| 2D spectrum and its uncertainty (`SCI`, `ERR`) | MJy per pixel, as written by `jwst`; the extensions carry no `BUNIT` keyword |
| Line flux | erg s⁻¹ cm⁻² |
| Equivalent width, rest wavelength of a line | Å |
| Velocities | km s⁻¹ |

The 1D extraction converts the 2D values from MJy to µJy (a factor of 10¹²). f_λ is computed from f_ν as f_λ = f_ν c / λ².

## Heritage

The CAMPFIRE NIRSpec reduction is largely based on the CAPERS pipeline.

## Known limitations

- **Point-source slit losses.** Every source is calibrated as a point source. For an extended source the path-loss correction is too small, and the flux is underestimated by an amount that depends on the source's size and on wavelength.
- **Boxcar fluxes are not aperture-corrected.** The boxcar columns hold the flux within the boxcar only.
- **One spatial profile at all wavelengths.** The optimal extraction uses a single profile, while the instrument's point-spread function broadens with wavelength. Where the true profile differs from the median one, the optimal flux can differ from the total flux, most for PRISM, which spans the widest wavelength range.
- **Uncertainties omit the nodded background.** The uncertainty of the subtracted background is not added to the error arrays, so the 1D and 2D uncertainties, and the line-flux uncertainties derived from them, are underestimated. For a three-point nod, the background term of the noise is low by a factor of about √1.5 (√2 for two nods).
- **Self-subtraction.** Light from the source, or from another source, that falls in a shutter used as background at another nod position is subtracted, which can leave negative traces and lower the flux of sources that are extended along the slit.
- **Stuck shutters on the gratings.** Automatic detection is off by default for the gratings, so a stuck-closed shutter is caught there only if it was flagged by hand.
- **Wavelength zero point.** The empirical correction for the source's position in the shutter is off by default; residual offsets of the size measured by JADES are then not corrected.
- **Extended wavelength range.** In the extended range of G140M and G235M, second-order light from shorter wavelengths overlaps the first-order spectrum and is not removed, and the flat field beyond its last measured wavelength is held constant.
- **Automatic redshifts.** The automatic redshift is wrong for a fraction of spectra. Use the inspected redshift and its quality grade. The confidence is a ranking aid rather than a calibrated probability: it uses exp(−Δχ²) rather than exp(−Δχ²/2), the χ² uses floored uncertainties, and the sum runs over grid points that are 6 to 17 times denser within ±3000 km/s of the best fit.

# NIRSpec Pipeline

This page describes how CAMPFIRE reduces JWST/NIRSpec multi-object (MSA) and fixed-slit spectroscopy, from the raw exposures to the extracted spectra, the automatic redshift fit and the emission-line fit. The CAMPFIRE pipeline (`campfire-pipeline`, `cfpipe`) wraps the STScI [JWST calibration pipeline](https://jwst-pipeline.readthedocs.io/) (`jwst`) and replaces or adds steps where the default processing is insufficient.

The spectrum and line-fit files, and every column in them, are described in the [file reference](/docs/data-products/fits-columns).

## Software versions

Since pipeline version 1.0.0, the pipeline runs `jwst` 3.0.0 with the CRDS context `jwst_1614.pmap`. These versions are recorded for every spectrum, in the `cfpipe_version`, `jwst_version` and `crds_context` columns of the `spectra` table; the same values are in the primary header of each spectrum file (`CMPFRVER`, `CAL_VER`, `CRDS_CTX`), with the name of every reference file used.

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

A spectrum is produced for every source on a shutter, according to the MSA metadata files. Dedicated background shutters or other "virtual sources" are skipped.

## Detector processing

### Ramp fitting and in-ramp 1/f cleaning

Each raw (`uncal`) exposure is processed with the `jwst` `Detector1Pipeline`. The pipeline enables the jump step's large-event (snowball) flagging, which dilates the flagged region around large cosmic-ray events; the other jump parameters are the `jwst` and CRDS defaults. The `jwst` picture-frame step is always skipped, because the picture frame is removed later from the count-rate image.

The `jwst` `clean_flicker_noise` step is on by default. It removes 1/f noise from each group image before the ramp fit, using median statistics and 1.5σ clipping. The step is given CAMPFIRE's own mask of the spectral traces rather than the one it builds itself (see below). If that mask cannot be built, the step builds its own; if the step cannot mask science regions at all (for example, when no open shutter falls on a detector), the exposure is processed again without science masking.

### Background and 1/f correction

The pipeline then subtracts a background model from each count-rate image, built iteratively (five passes). This detector background is distinct from the sky background in the individual slitlets, which is removed via nod-subtraction. The detector is first masked to exclude the traces of every MSA slitlet (using the slitlet WCS to model the curvature of each trace), the failed-open shutters, the five fixed slits, and any pixels with significant flux above the background. Traces are masked over a wavelength range wider than their nominal science range, as the traces extend beyond their calibrated range. 

Each iteration then fits four components in order:

1. **Picture frame.** The "picture frame" pattern of excess signal in the center of the detector can introduce unexpected background gradients for spectra at the edges of the MSA frame. The STScI picture-frame reference file from CRDS, is scaled and subtracted from the rate image in four horizontal bands of 512 rows, each band with its own scale factor and constant offset.
2. **Smooth 2D background.** Off by default, but can be enabled to subtract a sigma-clipped median background in boxes of 64 × 64 pixels, i.e. if there are substantial gradients beyond the pictureframe. 
3. **Column 1/f.** A constant model is subtracted from each detector column, scaled by the picture-frame template at that column, which was found empirically to be necessary to clean the frames. Where no picture-frame reference is available, the median of the column is used instead.
4. **Row 1/f.** The median of each row is subtracted, though this is only enabled for PRISM data.

After the subtraction, the read-noise variance (`VAR_RNOISE`) extension is rescaled to match the detector background.

![A PRISM count-rate image before the correction, the picture-frame and 1/f model, and the image after the model is subtracted.](/docs/nirspec-1f.png)

## Calibration

### Source-by-source calibration

The `jwst` `Spec2Pipeline` is run once for each source in each exposure, largely adopting the `jwst` defaults, but with background subtraction, bar-shadow correction, and 1D extraction skipped. 
Every source is treated as a point source, assigned stellarity of 1 in the MSA metafile. 
The `jwst` path-loss correction for a point source, at the source's position within the shutter, is therefore applied to every spectrum, and the `jwst` wavelength zero-point correction for the position in the shutter is applied as for a point source. 
A slitlet with no known source in it (for example, when the source's shutter is stuck closed), the `jwst` pipeline treats it as a background slitlet and treats it as a uniform source. The CAMPFIRE pipeline rescales those exposures to consistent units, and uses them for nodded background subtraction, but leaves them out of the combined spectrum.

### Empirical wavelength correction

An empirical wavelength zero-point correction from JADES DR4 ([Scholtz et al. 2025](https://arxiv.org/abs/2510.01034)), which depends on wavelength and on the source's position in the shutter, can be added to the CRDS `wavecorr` reference file. It is on by default.

### Extended wavelength coverage for G140M and G235M

The long-pass NIRSpec filters transmit light redward of the nominal limits for each filter/grating pair. The red end in particular is set by the second-order contamination from each object's own trace. However, the sensitivity remains high far beyond the nominal limits, making it potentially useful to extract this extended region. 

CAMPFIRE enables extended wavelength coverage for G140M/F070LP, G140M/F100LP, and G235M/F170LP. The red grating (G395M/F290LP) and PRISM are not included, as they are not straightforward to calibrate beyond the limits of the NIRSpec detector itself. 

The extension is performed by extending the CRDS flat-field, wavelength-range, and photometric calibration reference files. Flats are extended to 5.3 µm with a constant value (for G140M/F070LP, with the extended F100LP flat), and the flux calibration is applied using tabulated measurements from a reduction of SPURS (GO#9214), a deep G140M+G235M+G395M program, using these constant flats. The extended calibration is based on line flux measurements (which are robust to second-order contamination) and applied to the `photom` file. The pipeline refuses to run the extension if the CRDS context resolves the flats or the photometric calibration to versions other than those the extended calibration was derived against. The extension is on by default for G140M and G235M. The H gratings are not extended, as their traces usually span the entire detector. 

![The three medium-resolution gratings for one object. The hatched bars mark the wavelengths beyond each grating's nominal range.](/docs/nirspec-extended.png)

### Stuck-closed shutters

In any given observation, some shutters on the MSA will be unexpectedly stuck closed. The CAMPFIRE pipeline detects stuck-closed shutters automatically from the rectified 2D spectrum of each exposure. It identifies the trace corresponding to each shutter in the slitlet and counts the fraction of pixels whose signal is less than twice the read-noise. A shutter is flagged when that fraction exceeds a threshold in every exposure: 0.5 for PRISM and 0.9 for the gratings. Detection is on for PRISM and off by default for the gratings, though it can be enabled per observation.

Shutters can also be flagged by hand, in case the automatic method is insufficient. Where a source has a hand-made entry, it takes precedence over the automatic detection for that source.

Flagged shutters are removed from the source's MSA metadata and the source is calibrated again, so the stuck shutter is treated as closed. A source whose own shutters are stuck closed in every exposure gets no spectrum. The stuck shutter flags for each exposure are recorded in the `EXPOSURES` table in the final spectrum file.

### Nodded background subtraction

Background is removed by subtracting exposures taken at the other nod positions. Exposures are grouped by source, MSA configuration, detector and (for patterns with sub-pixel dithers) sub-pixel position; within a group, each exposure is the science exposure in turn and the others are its background. Groups of two, three or five exposures are supported. The `jwst` background step subtracts the background from the data but does not add its uncertainty to the error and variance arrays, though this ends up being largely a wash with the variance rescaling done at the detector level. 

The choice of which exposures to use as background for a given science exposure may also be chosen by hand per source, for example when some nods are contaminated by a bright neighbor that would be subtracted from the science target. The background exposures used for each exposure, and whether they were chosen by hand, are recorded in the spectrum file's `EXPOSURES` table.

## Combination and extraction

### Combining exposures

By default the background-subtracted exposures of a source in one grating are combined in 2D: the `jwst` `Spec3Pipeline` rejects outliers and resamples all exposures, from both detectors, onto a common rectified grid. The 1D spectrum is then extracted from this combined 2D spectrum. This works even for more than one exposure group (i.e., more than 3 exposures in a 3-shutter-slitlet). However, in certain configurations (i.e., observations with small dithers that place the source at different positions in the shutter), it can be beneficial to combine each exposure group first, in 2D, then extract their 1D spectra individually, and produce the final spectrum as a 1D combination. This can be enabled per-observation. If set, the spectra are resampled onto the wavelength grid of the combined 2D spectrum (with `spectres`), averaged per pixel with exposure-time weights, and, where three or more spectra contribute, cleaned with clipping. This is recorded in the primary header (`CMPFRSTG = 'stage3-1d'`, with the number of spectra combined in `NCOMBINE`). Its 2D extensions still hold the combined 2D spectrum of all exposures, though this does not correspond exactly to the 1D extraction. 

### Optimal and boxcar extraction

The 1D spectrum is extracted from the combined 2D spectrum in four ways, all stored in the spectrum file:

| Extraction | Weights | Columns |
|---|---|---|
| Optimal | Spatial profile measured from the data, inverse-variance weighted ([Horne 1986](https://ui.adsabs.harvard.edu/abs/1986PASP...98..609H)) | `fnu`, `flam` |
| 3-pixel boxcar | Uniform, ±1.5 pixels | `fnu_3px`, `flam_3px` |
| 4-pixel boxcar | Uniform, ±2.0 pixels | `fnu_4px`, `flam_4px` |
| 5-pixel boxcar | Uniform, ±2.5 pixels | `fnu_5px`, `flam_5px` |

The extraction aperture is centered on the expected position of the source. For the optimal extraction, the 2D spectrum is collapsed along the wavelength axis (median) into one spatial profile; the profile is restricted to the extraction aperture, negative values are set to zero, and it is normalized to unit sum. The same profile is used at every wavelength. For a fixed-slit spectrum the profile is not restricted to the aperture, since there are no MSA bars and neighboring shutters to exclude. If the profile inside the aperture is unusable (fewer than three positive pixels, or positive flux less than half of the total absolute flux, which happens for example after over-subtraction of the background), the optimal extraction falls back to the 3-pixel boxcar profile. 

The optimal extraction is the one shown on the portal and the one used by the redshift and emission-line fits.

## Redshift fitting

Every spectrum is fit for a redshift automatically. The result is a starting point: objects are then [visually inspected](/docs/inspection), and the inspected redshift and its quality grade are what the catalog reports as the redshift of an object. Each grating is fit separately.

### Templates

At each trial redshift the spectrum is fit with a non-negative linear combination of 45 templates:

- **17 continuum templates**, stellar population models made with `bagpipes` ([Carnall et al. 2018](https://ui.adsabs.harvard.edu/abs/2018MNRAS.480.4379C)) from the BPASS v2.2.1 binary-star models, with a variety of star-formation histories and dust attenuation. 
- **20 emission-line templates**, from Lyα to Paα. Several lines are grouped in one template with fixed ratios (for example, the [OIII]λλ4959,5007 doublet at 1:2.98) or one-sided bounds (i.e., Hα is included in the Hβ template at 2.86 times the flux, so the fitter can never include Hβ without a corresponding Hα).
- **4 broad-line templates**: Hα and Hβ, each with Gaussian full widths at half maximum of 1500 and 3000 km/s.
- **3 blackbodies** (500, 2500 and 5000 K, set to zero blueward of Lyα) and **1 modified blackbody**.

All templates are attenuated by the intergalactic medium and convolved to the resolution of the grating. The line-spread function comes from the grating's nominal resolving-power curve, scaled by 1.3 for PRISM and 1.5 for the gratings, since the spectra of compact sources are sharper than the uniformly illuminated slit the nominal curve describes.

### Fit

The redshift grid is evenly spaced in velocity. A coarse pass covers the full range; a fine pass then covers ±3000 km/s around the best coarse redshift.

| Grating | Redshift range | Coarse spacing | Fine spacing |
|---|---|---|---|
| PRISM | 0–20 | 500 km/s | 30 km/s |
| G140M, G235M, G395M | 0–15 | 100 km/s | 10 km/s |
| G140H, G235H, G395H | 0–15 | 30 km/s | 5 km/s |

At each redshift, the template coefficients are found by non-negative least squares (Lawson–Hanson). The best-fit redshift is the minimum of χ² over the merged coarse and fine grids; it is the spectrum's `redshift_auto`, and the minimum is `chi2_min`. The "confidence" is computed from the χ² curve as the summed probability within |z − z_best| ≤ 0.03 and divided by the total.

![A PRISM spectrum with its best-fit template, and χ² against redshift.](/docs/nirspec-zfit.png)

## Emission-line fitting

Emission lines are fit only after inspection, at the redshift of the object as inspected. By default only objects whose redshift quality is probable or secure are fit. Every spectrum of such an object, in every grating, is fit at the object's redshift. 

### Lines

The line list holds 43 lines from Lyα to Paα, with rest-frame vacuum wavelengths. Three doublets have fixed flux ratios: [OIII]λ4959 = [OIII]λ5007 / 2.98, [NII]λ6548 = [NII]λ6583 / 2.94, and [OI]λ6363 = [OI]λ6300 / 3.03 (Storey & Zeippen 2000). Seven close doublets with free ratios (NV, CIV, OIII], CIII], MgII, [OII] and [SII]) are also reported as a total under the doublet's own name (for example `OII3727`): the sum of the two components, with their covariance, where the grating resolves them, and the single blended measurement where it does not. 

### Method

The optimal 1D spectrum is converted to f_λ. Every line that falls on the valid wavelength range gets a window of ±4σ (plus the allowed velocity offset) around its expected wavelength; overlapping windows are merged into complexes, and each complex is fit independently with 8 pixels of continuum on each side and the other complexes' lines masked. Within a complex, each line is a Gaussian integrated over each pixel, with width σ² = σ²_LSF + (σ_v λ / c)², where σ_LSF comes from the same resolution curve and scaling as the redshift fit. The continuum is a first-order polynomial. Lines closer than 2σ are reported as one blend, under the line that is typically the stronger of the two.

The kinematics are fit in two passes. In the first, each complex has its own velocity offset (within ±1000 km/s for the gratings and ±2500 km/s for PRISM) and intrinsic dispersion (10–600 km/s). Complexes with a line detected at S/N ≥ 5 set the spectrum's global velocity offset and dispersion, as their inverse-variance-weighted mean. In the second pass every other complex is refit with its kinematics fixed to these global values. When no complex qualifies, the offset is fixed to 0 and the dispersion to 100 km/s, and this is flagged.

On the gratings (never PRISM), a broad Gaussian component (σ of 800–5000 km/s) is tried on the permitted lines, and kept when it improves χ² by at least 25 and its flux has S/N ≥ 3.

Uncertainties come from the covariance of the final least-squares fit, without rescaling by χ². Fluxes may be negative, so a non-detection carries a flux and its uncertainty from which a limit can be formed. A line counts as detected at S/N ≥ 3. The rest-frame equivalent width is the flux divided by the continuum at the line and by (1 + z); it is left empty when the continuum is not detected at the line.

### Outputs

Each fit is written to a line-fit file next to the spectrum (described in the [file reference](/docs/data-products/fits-columns)). In the catalog, the global results of each fit (the redshift it was made at and where it came from, the redshift from the global velocity, the global kinematics, counts of lines, χ², and the versions) are a row of the `line_fits` table, and each line, broad component and doublet total is a row of the `lines` table. Both join to `spectra` on `spectrum_id`. A fit made before the object's redshift or the spectrum last changed is marked in `line_fits` (`stale_redshift`, `stale_spectrum`).

## Fixed-slit spectra

Fixed-slit exposures go through the same steps. Only the primary slit of the exposure is extracted, as source ID 1, and the nods along the slit are subtracted from each other as for the MSA. Sources placed in a fixed slit within an MSA observation are handled as MSA sources, except for the unrestricted extraction profile. The spectrum file records a fixed-slit source and the slit (`CFFXSLT`, `CFFSSLIT`).

## Units

| Quantity | Unit |
|---|---|
| Wavelength | µm (vacuum) |
| 1D flux density, `fnu` columns | µJy |
| 1D flux density, `flam` columns | erg s⁻¹ cm⁻² Å⁻¹ |
| 2D spectrum and its uncertainty (`SCI`, `ERR`) | MJy per pixel |
| Line flux | erg s⁻¹ cm⁻² |
| Equivalent width, rest wavelength of a line | Å |
| Velocities | km s⁻¹ |

## Heritage

The CAMPFIRE NIRSpec reduction is largely based on the CAPERS pipeline, developed by A. Taylor and P. Arrabal-Haro.
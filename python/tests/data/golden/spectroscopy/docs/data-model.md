# Data model: spectroscopy/1

Every table of the release, as ECSV and FITS (`tables/<table>.ecsv`, `tables/<table>.fits`). In the ECSV an empty field is a missing value; in the FITS a missing float is NaN, a missing integer the column's TNULL, a missing boolean the null of a FITS logical. A list is a comma-separated string of its values, and a timestamp an ISO 8601 date and time with its UTC offset. Tables join on the columns named in each description.

## objects

One row per object: a sky position observed by one or more spectra, with the collaboration's redshift for it.

Key: `object_id`.

| Column | Type | Unit | Description |
|---|---|---|---|
| `object_id` | int64 |  | Numeric identifier: the key of this table. spectra.object_id, lines.object_id, catalog_matches.object_id and photometry.object_id refer to it. Only valid within this catalog; not intended for long-term reference. |
| `object_name` | string |  | Coordinate-based object name. spectra.object_name, line_fits.fit_object_name and lines.fit_object_name refer to it. |
| `field` | string |  | Field the object is in. |
| `ra` | float64 | deg | Right ascension (ICRS). |
| `dec` | float64 | deg | Declination (ICRS). |
| `programs` | list of string |  | CAMPFIRE programs with a spectrum of this object in this catalog. |
| `observations` | list of string |  | Observations with a spectrum of this object in this catalog. |
| `gratings` | list of string |  | Gratings of the object's spectra in this catalog (see filters for the filter of each). |
| `filters` | list of string |  | Filters of the object's spectra in this catalog. Together with gratings: one grating observed with two filters shows once there and twice here. |
| `n_targets` | int64 |  | Number of targets (one per observation that placed a shutter on the object) with a spectrum in this catalog. |
| `n_spectra` | int64 |  | Number of spectra of this object in this catalog. |
| `max_snr` | float64 |  | Highest signal_to_noise among the object's spectra in this catalog. |
| `max_exposure_time` | float64 | s | Longest exposure_time among the object's spectra in this catalog. |
| `has_photometry` | bool |  | Whether the object is matched to a source of a photometric catalog (see the photometry table). |
| `photo_z` | float64 |  | Photometric redshift of the matched catalog source. |
| `photo_z_err_lo` | float64 |  | Lower uncertainty of photo_z. |
| `photo_z_err_hi` | float64 |  | Upper uncertainty of photo_z. |
| `redshift` | float64 |  | The object's best available redshift: redshift_inspected when an inspector set one, else redshift_auto. Empty when redshift_quality is 1 (impossible to determine). |
| `redshift_quality` | int64 |  | Visual inspection grade of the redshift. Values: 0 = not inspected; 1 = impossible to determine; 2 = tentative; 3 = probable; 4 = secure. |
| `redshift_source` | string |  | Where the redshift comes from. A spectrum name (spectra.spectrum_name): it is that spectrum's automatic redshift, and the spectrum is in this catalog. 'manual': an inspector set it. 'external': it comes from outside this catalog, likely proprietary spectra. Empty when the object has no redshift. |
| `redshift_inspected` | float64 |  | Redshift set at inspection (typed, or the automatic redshift accepted at inspection). Empty when not inspected. |
| `inspected_used_auto` | bool |  | True when redshift_inspected is the automatic redshift (accepted at inspection), false when an inspector overrode it manually. |
| `redshift_auto` | float64 |  | Automatic redshift: the template-fit redshift of the object's best spectrum (PRISM preferred, then the medium and high-resolution gratings; a grating redshift that agrees with the PRISM one replaces it). |
| `redshift_auto_spectrum_id` | int64 |  | Numeric identifier (spectra.spectrum_id) of the spectrum redshift_auto was taken from. Empty when that spectrum is not in this catalog. |
| `last_inspected_at` | timestamp |  | Time of the last inspection (UTC, ISO 8601). |
| `last_inspected_by` | string |  | Name of the inspector at the last inspection. |
| `reviewed_spectrum_ids` | list of int64 |  | Numeric identifiers (spectra.spectrum_id) of the spectra of this catalog that were available to the inspector at the last inspection. |

## spectra

One row per spectrum: one target observed with one grating in one observation.

Key: `spectrum_id`.

| Column | Type | Unit | Description |
|---|---|---|---|
| `spectrum_id` | int64 |  | Numeric identifier: the key of this table. line_fits.spectrum_id and lines.spectrum_id refer to it. Only valid within this catalog; not intended for long-term reference. |
| `spectrum_name` | string |  | Spectrum name: observation, grating, filter and MSA ID. files.spectrum_name, line_fits.spectrum_name and lines.spectrum_name refer to it. |
| `target_name` | string |  | Target name: the observation and MSA ID. |
| `object_id` | int64 |  | Numeric identifier of the object this spectrum belongs to (objects.object_id). Empty if the target has no object. |
| `object_name` | string |  | Name of that object (objects.object_name). |
| `program_slug` | string |  | Program the spectrum comes from. |
| `observation` | string |  | Observation the spectrum comes from. |
| `field` | string |  | Field of the target. |
| `grating` | string |  | NIRSpec disperser. |
| `filter` | string |  | NIRSpec filter. |
| `signal_to_noise` | float64 |  | Peak signal-to-noise of the extracted 1D spectrum. |
| `exposure_time` | float64 | s | Effective exposure time (FITS keyword EFFEXPTM). |
| `redshift_auto` | float64 |  | Redshift derived from automatic template-fitting of this spectrum. |
| `chi2_min` | float64 |  | Chi-squared of the best template fit. |
| `confidence` | float64 |  | Confidence of the template-fit redshift. |
| `dq_flags` | int64 |  | Data quality flags of the spectrum (bitmask; the bits are listed in model_columns and a release's docs/data-model.md). |
| `date_obs` | string |  | Date of the observation. |
| `reduced_at` | timestamp |  | Time the spectrum was reduced (UTC). |
| `cfpipe_version` | string |  | Version of the CAMPFIRE pipeline that reduced it. |
| `jwst_version` | string |  | Version of the jwst calibration package. |
| `crds_context` | string |  | CRDS calibration context. |
| `file_size` | int64 | byte | Size of the spec.fits file. |
| `file_hash` | string |  | sha256 of the spec.fits as reduced (including all header info). |
| `science_hash` | string |  | sha256 of the science content within spec.fits (extensions with data, science-relevant header keywords). |

### Bits of `spectra.dq_flags`

| Value | Meaning |
|---|---|
| 1 | chip_gap: spectrum affected by a detector chip gap |
| 2 | contamination: contamination from a nearby source or open shutter |
| 4 | stuck_shutter: possible stuck closed shutter |
| 8 | multiple_sources: multiple sources in the slitlet |
| 16 | no_detection: no source detected in the spectrum |
| 32 | low_snr: low signal-to-noise ratio |
| 64 | spectral_overlap: spectral overlap in a grating spectrum |
| 128 | prism_corrupted: PRISM data corrupted or unusable |
| 256 | grating_corrupted: grating data corrupted or unusable |

## line_fits

One row per emission-line fit of a spectrum: the redshift it was made at and its global results. The lines themselves are in the lines table. Joins to spectra on spectrum_id.

Key: `spectrum_id`.

| Column | Type | Unit | Description |
|---|---|---|---|
| `spectrum_id` | int64 |  | Numeric identifier of the fitted spectrum (spectra.spectrum_id): the key of this table. |
| `spectrum_name` | string |  | Name of the fitted spectrum (spectra.spectrum_name). |
| `target_name` | string |  | Target of the fitted spectrum (spectra.target_name). |
| `fit_object_name` | string |  | Name of the object the redshift was taken from (objects.object_name). |
| `program_slug` | string |  | Program the spectrum comes from. |
| `observation` | string |  | Observation the spectrum comes from. |
| `grating` | string |  | NIRSpec disperser. |
| `z_used` | float64 |  | Redshift the lines were fit at. |
| `z_source` | string |  | Where z_used came from: 'inspected' (the object's redshift at the time) or 'auto' (the spectrum's template-fit redshift). |
| `z_quality` | int64 |  | Inspection grade of the object when the fit was made. Values: 0 = not inspected; 1 = impossible to determine; 2 = tentative; 3 = probable; 4 = secure. |
| `z_fit` | float64 |  | Redshift from the global line velocity. |
| `z_fit_err` | float64 |  | Uncertainty of z_fit. |
| `dv` | float64 | km / s | Global velocity offset of the lines relative to z_used. |
| `dv_err` | float64 | km / s | Uncertainty of dv. |
| `sigma_v` | float64 | km / s | Global intrinsic velocity dispersion of the lines. |
| `sigma_v_err` | float64 | km / s | Uncertainty of sigma_v. |
| `kin_source` | string |  | How the global kinematics were set: 'anchor' (from the strongest line complexes), 'default', or 'none'. |
| `n_lines` | int64 |  | Number of lines with a flux measurement. |
| `n_detected` | int64 |  | Number of lines above the detection threshold. |
| `n_broad` | int64 |  | Number of accepted broad components. |
| `chi2` | float64 |  | Chi-squared summed over the fitted windows. |
| `dof` | int64 |  | Degrees of freedom summed over the fitted windows. |
| `f_lsf` | float64 |  | Scale applied to the nominal resolution curve for the line-spread function. |
| `fit_version` | string |  | Version of the line-fit algorithm. |
| `cfpipe_version` | string |  | Version of the CAMPFIRE pipeline that made the fit. |
| `fitted_at` | timestamp |  | Time of the fit (UTC). |
| `spectrum_hash` | string |  | sha256 of the spectrum file the fit was made on. |
| `spectrum_science_hash` | string |  | Science-content sha256 of that spectrum file. |
| `stale_redshift` | bool |  | True when the object's redshift or grade has changed since the fit. |
| `stale_spectrum` | bool |  | True when the spectrum has been re-reduced since the fit. |

## lines

One row per emission line of a line fit. Joins to line_fits and to spectra on spectrum_id.

Key: `spectrum_id`, `line`.

| Column | Type | Unit | Description |
|---|---|---|---|
| `spectrum_id` | int64 |  | Numeric identifier of the fitted spectrum (spectra.spectrum_id, line_fits.spectrum_id). |
| `spectrum_name` | string |  | Name of the fitted spectrum (spectra.spectrum_name). |
| `fit_object_name` | string |  | Name of the object the fit's redshift was taken from (objects.object_name). |
| `object_id` | int64 |  | Numeric identifier of the object the fitted spectrum belongs to (objects.object_id). |
| `line` | string |  | Line name (e.g. OIII5007). A doublet total has its own name. |
| `label` | string |  | Display label of the line. |
| `component` | string |  | 'narrow', 'broad' or 'doublet'. |
| `wave_rest` | float64 | Angstrom | Rest wavelength (vacuum). |
| `wave_obs` | float64 | um | Observed wavelength of the fitted line. |
| `flux` | float64 | erg / (s cm2) | Line flux. |
| `flux_err` | float64 | erg / (s cm2) | Uncertainty of flux. |
| `snr` | float64 |  | flux / flux_err. |
| `ew_rest` | float64 | Angstrom | Rest-frame equivalent width. Empty when the continuum is undetected (flags bit 128). |
| `ew_rest_err` | float64 | Angstrom | Uncertainty of ew_rest. |
| `cont` | float64 | erg / (s cm2 Angstrom) | Continuum flux density at the line. |
| `cont_err` | float64 | erg / (s cm2 Angstrom) | Uncertainty of cont. |
| `dv` | float64 | km / s | Velocity offset of the line relative to the fit's z_used. |
| `dv_err` | float64 | km / s | Uncertainty of dv. Empty when dv was fixed. |
| `sigma_v` | float64 | km / s | Intrinsic velocity dispersion of the line. |
| `sigma_v_err` | float64 | km / s | Uncertainty of sigma_v. Empty when sigma_v was fixed. |
| `sigma_lsf_kms` | float64 | km / s | Instrumental dispersion (line-spread function) at the line. |
| `flags` | int64 |  | Bitmask describing how the line was fit (the bits are listed in model_columns and a release's docs/data-model.md). |
| `complex` | int64 |  | Index of the group of lines fitted together that this line belongs to, within its spectrum's fit. |
| `blend_into` | string |  | Name of the line this one is folded into when unresolved (flags bit 2). |
| `tied_to` | string |  | Name of the line this one's kinematics are tied to. |
| `members` | list of string |  | For a doublet total: the two lines it was built from. |
| `chi2` | float64 |  | Chi-squared of the line's complex (repeats on every line of the complex). |
| `dof` | int64 |  | Degrees of freedom of the line's complex. |
| `npix` | int64 |  | Number of pixels in the line's complex. |

### Bits of `lines.flags`

| Value | Meaning |
|---|---|
| 1 | tied: flux is ratio-tied to its doublet primary |
| 2 | blended: unresolved, folded into a blend primary; no flux of its own |
| 4 | blend: this line's flux includes blended companions |
| 8 | edge: fit window truncated by the valid wavelength range |
| 16 | kin_global: velocity offset and width fixed to the spectrum's global kinematics |
| 32 | kin_default: velocity offset and width fixed to defaults (no anchoring complex) |
| 64 | broad: a broad component was accepted on this line |
| 128 | no_continuum: continuum undetected at the line; no equivalent width |
| 256 | fit_failed: nonlinear refinement failed; the grid/linear solution is kept |
| 512 | masked: more than 30% of the window pixels were masked |
| 1024 | sigma_unresolved: intrinsic width not constrained by the line-spread function |
| 2048 | resolved: doublet total whose members were fit as separate components |

## catalog_matches

One row per match of an object to a source of an external photometric catalog. Its fluxes are in the photometry table, one row per band.

Key: `match_id`.

| Column | Type | Unit | Description |
|---|---|---|---|
| `match_id` | int64 |  | Match number: the key of this table. |
| `object_id` | int64 |  | Numeric identifier of the matched object (objects.object_id). |
| `programs` | list of string |  | CAMPFIRE programs with a spectrum of the object in this catalog. |
| `field` | string |  | Field of the catalog. |
| `catalog_name` | string |  | Name and version of the photometric catalog. |
| `catalog_id` | string |  | Source identifier in that catalog. |
| `ra` | float64 | deg | Right ascension of the catalog source (ICRS). |
| `dec` | float64 | deg | Declination of the catalog source (ICRS). |
| `match_distance_arcsec` | float64 | arcsec | Separation between the object and the catalog source. |
| `photo_z` | float64 |  | Photometric redshift from the catalog. |
| `photo_z_err_lo` | float64 |  | Lower uncertainty of photo_z. |
| `photo_z_err_hi` | float64 |  | Upper uncertainty of photo_z. |
| `has_pz` | bool |  | Whether the catalog provides a redshift probability distribution for the source. |

## photometry

One row per band of each match of an object to a source of an external photometric catalog: that catalog's flux in the band. Joins to catalog_matches on match_id; the band's wavelengths are in photometry_bands (catalog_matches.catalog_name, band).

Key: `match_id`, `band`.

| Column | Type | Unit | Description |
|---|---|---|---|
| `match_id` | int64 |  | Match number (catalog_matches.match_id). |
| `object_id` | int64 |  | Numeric identifier of the matched object (objects.object_id). |
| `band` | string |  | Band, as the catalog names it (photometry_bands.band). |
| `flux` | float64 | uJy | Flux density in the band. Empty where the catalog has no measurement. |
| `flux_err` | float64 | uJy | Uncertainty of flux. |
| `snr` | float64 |  | flux / flux_err; empty when flux_err is missing or not positive. |
| `mag` | float64 | mag(AB) | AB magnitude, 23.9 - 2.5 log10(flux / uJy); empty for a flux that is not positive. |

## photometry_bands

One row per band of each photometric catalog in this catalog: the wavelength its fluxes (photometry.band; in a release, also the <band>_flux columns of photometry_wide) are measured at. Joins to catalog_matches on catalog_name.

Key: `catalog_name`, `band`.

| Column | Type | Unit | Description |
|---|---|---|---|
| `catalog_name` | string |  | Photometric catalog, with its version (catalog_matches.catalog_name). |
| `band` | string |  | Band (photometry.band). In a release, also the prefix of its <band>_flux and <band>_flux_err columns in the photometry_wide table. |
| `wav` | float64 | um | Effective wavelength of the band. |
| `wav_min` | float64 | um | Short-wavelength edge of the band. |
| `wav_max` | float64 | um | Long-wavelength edge of the band. |

## photometry_wide

One row per match of an object to a source of an external photometric catalog, with that catalog's photometry.

Key: `match_id`.

| Column | Type | Unit | Description |
|---|---|---|---|
| `match_id` | int64 |  | Match number: the key of this table. |
| `object_id` | int64 |  | Numeric identifier of the matched object (objects.object_id). |
| `programs` | list of string |  | CAMPFIRE programs with a spectrum of the object in the release. |
| `field` | string |  | Field of the catalog. |
| `catalog_name` | string |  | Name and version of the photometric catalog. |
| `catalog_id` | string |  | Source identifier in that catalog. |
| `ra` | float64 | deg | Right ascension of the catalog source (ICRS). |
| `dec` | float64 | deg | Declination of the catalog source (ICRS). |
| `match_distance_arcsec` | float64 | arcsec | Separation between the object and the catalog source. |
| `photo_z` | float64 |  | Photometric redshift from the catalog. |
| `photo_z_err_lo` | float64 |  | Lower uncertainty of photo_z. |
| `photo_z_err_hi` | float64 |  | Upper uncertainty of photo_z. |
| `has_pz` | bool |  | Whether the catalog provides a redshift probability distribution for the source. |
| `<band>_flux` | float64 | uJy | Flux density in the band. Empty where the catalog has no measurement. |
| `<band>_flux_err` | float64 | uJy | Uncertainty of the band's flux. |

## photometry_pz

One row per photometry match that has a photometric-redshift fit from its catalog: the probability curve P(z) and the best-fit template at a fixed resolution. Joins to catalog_matches on match_id. The two list columns hold numbers, comma-separated.

Key: `match_id`.

| Column | Type | Unit | Description |
|---|---|---|---|
| `match_id` | int64 |  | Match number (catalog_matches.match_id): the key of this table. |
| `object_id` | int64 |  | Numeric identifier of the object (objects.object_id). |
| `object_name` | string |  | Coordinate-based name of the object (objects.object_name). |
| `catalog_name` | string |  | Photometric catalog the fit comes from, with its version. |
| `z_best` | float64 |  | Best-fit photometric redshift of the catalog. |
| `chi2` | float64 |  | Chi-squared of the best fit. |
| `z_grid_min` | float64 |  | Redshift of the first value of pz. Value i (from 0) is at z_grid_min + i * z_grid_step. |
| `z_grid_step` | float64 |  | Redshift step between the values of pz. |
| `pz` | list of float64 |  | P(z) on evenly spaced redshifts over the range holding all but 0.0001 of the probability on each side, at most 256 values, on the scale of the catalog (not renormalized after resampling). |
| `template_wav_min` | float64 | um | Observed wavelength of the first value of template_flux. Value i (from 0) is at template_wav_min * exp(i / template_resolution). |
| `template_resolution` | float64 |  | Resolution of the template: wavelength over the spacing of its values. |
| `template_flux` | list of float64 | uJy | Flux density of the best-fit template, averaged over each wavelength bin, covering rest wavelengths 0.09 to 10 microns at z_best where the catalog's template has them. |

## programs

One row per program with a spectrum in this catalog: its name, principal investigator and JWST program numbers. Joins to spectra on program_slug.

Key: `program_slug`.

| Column | Type | Unit | Description |
|---|---|---|---|
| `program_slug` | string |  | CAMPFIRE identifier of the program: the key of this table. spectra.program_slug and observations.program_slug refer to it. |
| `program_name` | string |  | Name of the program. |
| `pi_name` | string |  | Principal investigator(s) of the program. |
| `cycle` | int64 |  | JWST cycle of the program. |
| `jwst_program_ids` | list of int64 |  | JWST program numbers (STScI) of the program's observations in this catalog. |
| `description` | string |  | Short description of the program. |

## observations

One row per observation with a spectrum in this catalog: a set of NIRSpec MSA pointings of one program in one field, reduced together. Joins to spectra on observation.

Key: `observation`.

| Column | Type | Unit | Description |
|---|---|---|---|
| `observation` | string |  | CAMPFIRE identifier of the observation: the key of this table. spectra.observation refers to it. |
| `program_slug` | string |  | Program of the observation (programs.program_slug). |
| `field` | string |  | Field the observation is in. |
| `jwst_program_id` | int64 |  | JWST program number (STScI) of the observation. |
| `n_pointings` | int64 |  | Number of MSA pointings of the observation. |

## pointings

One row per NIRSpec MSA pointing of an observation in this catalog: one mask configuration observed in one visit, with where the instrument pointed, what was taken and the outline of the four MSA quadrants on the sky. Joins to observations on observation.

Key: `observation`, `pointing_id`.

| Column | Type | Unit | Description |
|---|---|---|---|
| `observation` | string |  | Observation the pointing belongs to (observations.observation). |
| `pointing_id` | int64 |  | Number of the pointing within its observation, from 1: with observation, the key of this table. Only valid within this catalog. |
| `msa_metadata_id` | int64 |  | MSA metadata ID of the mask configuration (MSAMETID; the smallest, when the pointing's exposures carry several). |
| `msa_metadata_file` | string |  | Name of the MSA metadata file of the mask (MSAMETFL). |
| `visit_ids` | list of string |  | JWST visit identifiers of the pointing. Empty for a pointing recorded by its mask alone. |
| `jwst_program_id` | int64 |  | JWST program number (STScI) the pointing was observed under. |
| `jwst_observation_ids` | list of string |  | JWST observation numbers of the pointing within its program. |
| `ra` | float64 | deg | Right ascension of the center of the MSA (ICRS). |
| `dec` | float64 | deg | Declination of the center of the MSA (ICRS). |
| `position_angle` | float64 | deg | Position angle of the aperture, east of north. |
| `gratings` | list of string |  | Dispersers observed at the pointing. |
| `filters` | list of string |  | Filters observed at the pointing. |
| `n_exposures` | int64 |  | Number of exposures taken at the pointing. |
| `n_dithers` | int64 |  | Number of dither (nod) positions. |
| `exposure_time` | float64 | s | Total exposure time of the pointing, all dispersers together. |
| `date_obs_start` | string |  | UTC start of the first exposure (ISO 8601). |
| `date_obs_end` | string |  | UTC start of the last exposure (ISO 8601). |
| `footprint` | list of float64 | deg | Outline of the four MSA quadrants on the sky: 32 numbers, the right ascension and declination of the four corners of quadrant 1, then of quadrants 2, 3 and 4. |

## shutters

One row per aperture placed on a target of this catalog: an MSA shutter of its slitlet at one nod position, or a fixed slit. Joins to spectra on target_name.

Key: `shutter_id`.

| Column | Type | Unit | Description |
|---|---|---|---|
| `shutter_id` | int64 |  | Numeric identifier: the key of this table. Only valid within this catalog. |
| `target_name` | string |  | Target the aperture was placed for (spectra.target_name). |
| `observation` | string |  | Observation of the target (observations.observation). |
| `field` | string |  | Field of the observation. |
| `source_id` | int64 |  | Source number of the target in the MSA configuration. |
| `ra` | float64 | deg | Right ascension of the aperture center (ICRS). |
| `dec` | float64 | deg | Declination of the aperture center (ICRS). |
| `position_angle` | float64 | deg | Position angle of the aperture on the sky, east of north. |
| `shutter_idx` | int64 |  | Index of the shutter within its slitlet. |
| `dither_id` | int64 |  | Nod position the row belongs to. |
| `shutter_state` | string |  | Role of the shutter. Values: source = holds the target; open = open, on sky; stuck_closed = failed closed. |
| `aperture_name` | string |  | Aperture: MSA for a micro-shutter, else the fixed slit (for example S200A2). |
| `aperture_width_arcsec` | float64 | arcsec | Extent of the aperture across the slit (dispersion direction). |
| `aperture_height_arcsec` | float64 | arcsec | Extent of the aperture along the slit (spatial direction). |

## files

One row per file of the release: where it is, how large, and the sha256 that verifies it.

Key: `path`.

| Column | Type | Unit | Description |
|---|---|---|---|
| `path` | string |  | Path of the file within the release: the key of this table. download.sh saves the file there. |
| `url` | string |  | Address the file downloads from, signed out. Empty while the release's copy is not made. |
| `size_bytes` | int64 | byte | Size of the file as it downloads. |
| `sha256` | string |  | sha256 (hex) of the file as it downloads. Empty for a compressed mosaic whose download checksum is not recorded. |
| `product_type` | string |  | Kind of product (e.g. nirspec_spec: the spectrum FITS file; nirspec_lines: the line-fit FITS file; <instrument>_mosaic: a mosaic; <instrument>_mosaic_manifest: what a mosaic was built from). |
| `instrument` | string |  | Instrument the file is from: nirspec, or the imaging instrument (nircam, miri, ...). Empty for a file of no instrument. |
| `spectrum_name` | string |  | Name of the spectrum the file belongs to (spectra.spectrum_name). Empty for field-level files. |
| `program_slug` | string |  | Program the file comes from. Empty for field-level files. |
| `field` | string |  | Field of the file, for imaging products. |
| `component` | string |  | Part of the release the file belongs to (nirspec, or <instrument>/<field> for an imaging instrument's files of the field). |
| `science_hash` | string |  | sha256 of the science content, for spectrum and line-fit FITS files (spectra.science_hash). |
| `stamped` | bool |  | True when the file's FITS header carries the release name (CMPFRDR); its bytes then differ from the file as reduced (spectra.file_hash) by that one header card. |
| `decompressed_sha256` | string |  | sha256 (hex) of the file once decompressed, for a file stored gzipped (a mosaic): the hash fixed when the release was frozen, against which the decompressed file is verified. Empty for a file that is not stored gzipped. |


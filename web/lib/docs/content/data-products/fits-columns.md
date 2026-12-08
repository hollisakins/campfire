# Spectroscopy Release Files

This page describes the files a CAMPFIRE NIRSpec release holds for each spectrum: the spectrum file, the emission-line fit file, and the JSON files made from them. How the data were reduced is described in the [NIRSpec reduction documentation](/docs/reduction/nirspec). The release's tables (`spectra`, `line_fits`, `lines`, `files` and the others) are described column by column in the release's own data model, `docs/data-model.md` in the release archive.

## File names

A spectrum is one source observed with one grating and filter in one observation. Its name, the `spectrum_name` column of the release's tables, is

```
<observation>_<grating>_<filter>_<source ID>
```

in lower case, where the source ID is the source's ID in the MSA metadata (1 for a fixed-slit exposure). For example, `ceers2_prism_clear_80041` is source 80041 observed with PRISM/CLEAR in the observation `ceers2`. Every file of the spectrum is named by appending a suffix:

| File | Product type | Contents |
|---|---|---|
| `<spectrum_name>_spec.fits` | `nirspec_spec` | The spectrum: 1D and 2D |
| `<spectrum_name>_lines.fits` | `nirspec_lines` | The emission-line fit, when the spectrum has one |
| `<spectrum_name>_spec.json` | `spectrum_json` | JSON copy of the spectrum for plotting |
| `<spectrum_name>_spec_1d.json` | `spectrum_1d_json` | The same without the 2D spectrum |
| `<spectrum_name>_zfit.json` | `zfit` | The automatic redshift fit |
| `<spectrum_name>_lines.json` | `nirspec_lines_json` | Summary of the emission-line fit for plotting |

Within a release, each file's path is `nirspec/<observation>/<file name>`.

## Files and tables

The release's `files` table lists every file: its path, the address it downloads from, its size, its sha256, its `product_type` (above) and the `spectrum_name` it belongs to. `spectrum_name` joins it to the `spectra` table, which has one row per spectrum, and through `spectrum_id` to the `line_fits` and `lines` tables. `download.sh` in the release archive fetches every file and checks it against its sha256.

When a spectrum file or a line-fit file is archived for a release, the keyword `CMPFRDR` is added to its primary header, holding the tag of the release (the `tag` in the archive's `release.json`). The keyword names the release that first archived the file: a file a later release takes over unchanged keeps the earlier release's tag. The added card is the only difference from the file as reduced, so the file's sha256 in the `files` table (`sha256`) differs from the one in the `spectra` table (`file_hash`, the file as reduced); `stamped` in the `files` table says which files carry the keyword. The `science_hash` columns, a hash of the data and of every header keyword except comments, history and a few keywords that change without the science changing (`CMPFRDR`, the reduction time `CMPFRTIM`, `DATE`, `CHECKSUM`, `DATASUM`), are the same for both.

## Spectrum file (`*_spec.fits`)

| HDU | Name | Type | Contents |
|---|---|---|---|
| 0 | `PRIMARY` | header only | Observation, calibration and reduction keywords |
| 1 | `SPEC1D` | binary table | The 1D spectrum: wavelength and the optimal and boxcar extractions |
| 2 | `SCI` | image | The combined 2D spectrum |
| 3 | `ERR` | image | Uncertainty of `SCI` |
| 4 | `WAVELENGTH` | image | Wavelength of each pixel of the 2D spectrum |
| 5 | `WHT` | image | Resampling weight of each pixel of the 2D spectrum |
| 6 | `PROF1D` | binary table | The spatial weights of each extraction |
| 7 | `EXPOSURES` | binary table | One row per exposure combined into the spectrum |

### Primary header

The primary header carries keywords copied from the `jwst` products, where present, and keywords written by the CAMPFIRE pipeline.

| Keyword | Meaning |
|---|---|
| `PROGRAM`, `OBSERVTN`, `VISIT_ID`, `PI_NAME`, `CATEGORY`, `TARGPROP`, `TARGNAME` | JWST program, observation and visit |
| `DATE-OBS`, `TIME-OBS` | Date and time of the observation |
| `FILTER`, `GRATING`, `EXP_TYPE`, `READPATT` | Instrument setup |
| `MSAMETFL`, `MSAMETID`, `MSACONID` | MSA metadata file, metadata ID and configuration ID |
| `EFFEXPTM` | Effective exposure time (s), as `jwst` records it for the combined spectrum; the `exposure_time` column of the `spectra` table |
| `CAL_VER`, `CAL_VCS` | `jwst` version; the `jwst_version` column of the `spectra` table |
| `CRDS_CTX`, `CRDS_VER` | CRDS context (the `crds_context` column) and CRDS software version |
| `R_*` | Name of each CRDS reference file used (for example `R_FLAT`, `R_PHOTOM`, `R_PTHLOS`) |
| `S_*` | Status of each `jwst` step (`COMPLETE` or `SKIPPED`) |
| `NDRIZ`, `RESWHT`, `PIXFRAC`, `PXSCLRT` | Parameters of the `jwst` 2D resampling |
| `CMPFRVER` | CAMPFIRE pipeline version (PEP 440); the `cfpipe_version` column |
| `CMPFRTIM` | Time of the CAMPFIRE reduction (UTC, ISO 8601); the `reduced_at` column |
| `CMPFROPT` | Extraction in the optimal columns: `optimal`, or `boxcar-3px` when the optimal extraction fell back to a 3-pixel boxcar profile |
| `CFFXSLT`, `CFFSSLIT` | Whether the source was observed through a fixed slit, and which slit |
| `CMPFRSTG`, `NCOMBINE` | Present only when the 1D spectrum was made by combining per-group 1D spectra: `stage3-1d`, and the number of spectra combined |
| `CMPFRDR` | Tag of the release that first archived the file (see above); absent from files not archived for a release |

### `SPEC1D`: the 1D spectrum

| Column | Unit | Meaning |
|---|---|---|
| `wave` | µm | Wavelength (vacuum) |
| `fnu` | µJy | Optimally extracted flux density (or the fallback recorded in `CMPFROPT`) |
| `fnu_err` | µJy | Uncertainty of `fnu` |
| `flam` | erg s⁻¹ cm⁻² Å⁻¹ | `fnu` as f_λ |
| `flam_err` | erg s⁻¹ cm⁻² Å⁻¹ | Uncertainty of `flam` |
| `fnu_3px`, `fnu_3px_err` | µJy | 3-pixel boxcar flux density and its uncertainty |
| `flam_3px`, `flam_3px_err` | erg s⁻¹ cm⁻² Å⁻¹ | The same as f_λ |
| `fnu_4px`, `fnu_4px_err` | µJy | 4-pixel boxcar flux density and its uncertainty |
| `flam_4px`, `flam_4px_err` | erg s⁻¹ cm⁻² Å⁻¹ | The same as f_λ |
| `fnu_5px`, `fnu_5px_err` | µJy | 5-pixel boxcar flux density and its uncertainty |
| `flam_5px`, `flam_5px_err` | erg s⁻¹ cm⁻² Å⁻¹ | The same as f_λ |
| `n_combined` | | Number of spectra combined at each pixel; present only in a file made by combining 1D spectra |

f_λ is computed as f_ν c / λ². Pixels with no valid data are NaN. The boxcar fluxes are not aperture-corrected.

### `SCI`, `ERR`, `WAVELENGTH` and `WHT`: the 2D spectrum

The four 2D extensions have the same shape: spatial position along the rows, wavelength along the columns, on the rectified grid of the `jwst` 2D resampling of all exposures.

| Extension | Unit | Meaning |
|---|---|---|
| `SCI` | MJy per pixel | Combined, background-subtracted 2D spectrum, as written by `jwst` |
| `ERR` | MJy per pixel | Its uncertainty |
| `WAVELENGTH` | µm | Wavelength of each pixel |
| `WHT` | | Resampling weight; 0 where no exposure contributes |

`SCI` and `ERR` carry no `BUNIT` keyword. Their values are in MJy per pixel; multiplying by 10¹² gives µJy, the unit of the 1D columns. The extensions carry no WCS: the wavelength of each pixel is in `WAVELENGTH`.

Each 2D extension's header carries these keywords from `jwst`, where present: `SRCTYPE` (source type used in the calibration; `POINT` by default), `STLARITY` (stellarity; 1.0 by default), `PTHLOSS` (path-loss correction applied), `SOURCEID` (source ID), `SRCRA` and `SRCDEC` (source position, degrees), and `XPOSURE`, `PHOTMJSR`, `PHOTUJA2`, `PIXAR_SR`, `PIXAR_A2`, `DISPAXIS`, `SPORDER`, `WAVECOR`. For a fixed-slit source without a catalog position, `SRCRA` and `SRCDEC` are the median target position of the exposures.

### `PROF1D`: extraction weights

One row per spatial row of the 2D spectrum.

| Column | Meaning |
|---|---|
| `ypos` | Spatial position in pixels (pixel center; the first row is at 0.5) |
| `opt` | Profile of the optimal extraction, normalized to unit sum (the 3-pixel boxcar weights when `CMPFROPT` is `boxcar-3px`) |
| `3px`, `4px`, `5px` | Weights of the boxcar extractions (1 inside, fractional at the edges) |

### `EXPOSURES`: the exposures combined

One row per exposure that went into the spectrum.

| Column | Unit | Meaning |
|---|---|---|
| `filename` | | Calibrated exposure of this source (`<exposure>_<detector>_<source ID>.fits`) |
| `dither_type` | | Dither pattern type (`PATTTYPE`) |
| `nod_type` | | Nod pattern (for example `3-SHUTTER-SLITLET`) |
| `nod_number` | | Number of primary dither (nod) positions of the pattern (`PRIDTPTS`), not the position of this exposure |
| `dither_number` | | Position of this exposure in the dither pattern (`PATT_NUM`) |
| `exptime` | s | Effective exposure time (`EFFEXPTM`) |
| `stuck_shutter_list` | | Shutters of the slitlet removed as stuck closed, numbered from 1, or `N/A` |
| `bkg_nods` | | Exposure numbers subtracted from this exposure as background, or `excluded` |
| `bkg_override` | | Whether the background exposures were chosen by hand |
| `shutter_state` | | Shutter states of the slitlet (`SHUTSTA`); `N/A` for a fixed slit |
| `source_ra`, `source_dec` | deg | Source position |
| `source_xpos`, `source_ypos` | | Position of the source within the shutter (`SRCXPOS`, `SRCYPOS`) |
| `v3pa` | deg | Position angle of the telescope V3 axis (`PA_V3`) |
| `fixed_slit` | | Whether the source was observed through a fixed slit |
| `slit_name` | | Name of the fixed slit, if any |

## Line-fit file (`*_lines.fits`)

A spectrum has a line-fit file when its object has been inspected and its redshift graded probable or secure (the default threshold). A fit made at the automatic redshift instead is recorded as such (`ZSRC = 'auto'`).

| HDU | Name | Type | Contents |
|---|---|---|---|
| 0 | `PRIMARY` | header only | The redshift of the fit and its global results |
| 1 | `LINES` | binary table | One row per line, broad component and doublet total |
| 2 | `MODEL` | binary table | The fitted model on the spectrum's wavelength grid |
| 3 | `COMPLEXES` | binary table | The groups of lines fitted together |

### Primary header

The header holds what the release's `line_fits` table holds for the fit.

| Keyword | `line_fits` column | Meaning |
|---|---|---|
| `ZUSED` | `z_used` | Redshift the lines were fit at |
| `ZSRC` | `z_source` | `inspected` (the object's inspected redshift) or `auto` (the spectrum's automatic redshift) |
| `ZQUAL` | `z_quality` | Inspection grade of the object when the fit was made (0–4) |
| `OBJID`, `OBJVER`, `ZINSPAT` | | Object the redshift came from, its version and the time of its inspection |
| `ZFIT`, `ZFITERR` | `z_fit`, `z_fit_err` | Redshift from the global velocity offset, and its uncertainty |
| `DVGLOB`, `DVGLOBE` | `dv`, `dv_err` | Global velocity offset relative to `ZUSED` (km/s) |
| `SIGGLOB`, `SIGGLOBE` | `sigma_v`, `sigma_v_err` | Global intrinsic velocity dispersion (km/s) |
| `KINSRC`, `NANCHOR` | `kin_source` | How the global kinematics were set, and the number of line complexes they came from |
| `CHI2`, `DOF` | `chi2`, `dof` | χ² and degrees of freedom summed over the fitted windows |
| `NLINES`, `NDETECT` | `n_lines`, `n_detected` | Lines with a flux measurement, and those with S/N ≥ 3 |
| `NBROAD`, `NDOUBLET`, `NCOMPLEX` | `n_broad` | Accepted broad components, doublet totals with a flux, and fitted complexes |
| `FLSF` | `f_lsf` | Scale applied to the nominal resolution curve |
| `LFITVER` | `fit_version` | Version of the line-fit algorithm |
| `CMPFRVER` | `cfpipe_version` | CAMPFIRE pipeline version |
| `CMPFRTIM` | `fitted_at` | Time of the fit (UTC, ISO 8601) |
| `SPECFILE`, `SPECHASH`, `SCIHASH` | `spectrum_hash`, `spectrum_science_hash` | Spectrum file fitted, and its sha256 and science hash |
| `GRATING`, `FILTER`, `SRCID`, `TARGETID` | | Grating, filter, source ID and target of the spectrum |
| `CMPFRDR` | | Tag of the release that first archived the file |

### `LINES`

One row per line of the line list that the spectrum covers, per accepted broad component (named `<line>_broad`) and per doublet total, in order of rest wavelength. These are the rows of the release's `lines` table.

| Column | Unit | Meaning |
|---|---|---|
| `name` | | Line name, for example `OIII5007`; a doublet total has the doublet's name, for example `OII3727` |
| `component` | | `narrow`, `broad` or `doublet` (a doublet total) |
| `wave_rest` | Å | Rest wavelength (vacuum) |
| `wave_obs` | µm | Observed wavelength of the fitted line |
| `flux`, `flux_err` | erg s⁻¹ cm⁻² | Line flux and its uncertainty; may be negative |
| `snr` | | `flux / flux_err` |
| `ew_rest`, `ew_rest_err` | Å | Rest-frame equivalent width; NaN when the continuum is not detected |
| `cont`, `cont_err` | erg s⁻¹ cm⁻² Å⁻¹ | Continuum at the line |
| `dv`, `dv_err` | km/s | Velocity offset relative to `ZUSED` |
| `sigma_v`, `sigma_v_err` | km/s | Intrinsic velocity dispersion |
| `sigma_lsf_kms` | km/s | Instrumental dispersion at the line |
| `complex` | | Index of the complex the line was fitted in |
| `chi2`, `dof`, `npix` | | χ², degrees of freedom and number of pixels of that complex |
| `flags` | | Bitmask describing how the line was fit |
| `blend_into` | | Line this one is folded into when unresolved |
| `tied_to` | | Line whose flux this one is tied to by a fixed ratio |

| Bit | Name | Meaning |
|---|---|---|
| 1 | `tied` | Flux is tied to its doublet partner by a fixed ratio |
| 2 | `blended` | Unresolved; folded into another line, with no flux of its own |
| 4 | `blend` | This line's flux includes unresolved companions |
| 8 | `edge` | Fit window truncated by the edge of the valid wavelength range |
| 16 | `kin_global` | Velocity offset and dispersion fixed to the spectrum's global values |
| 32 | `kin_default` | Velocity offset and dispersion fixed to defaults |
| 64 | `broad` | A broad component was accepted on this line |
| 128 | `no_continuum` | Continuum not detected at the line; no equivalent width |
| 256 | `fit_failed` | Nonlinear refinement failed; the linear solution is kept |
| 512 | `masked` | More than 30% of the window's pixels were masked |
| 1024 | `sigma_unresolved` | Intrinsic width not constrained beyond the instrumental resolution |
| 2048 | `resolved` | Doublet total whose members were fit as separate components |

### `MODEL`

| Column | Unit | Meaning |
|---|---|---|
| `wave` | µm | Wavelength, the grid of the spectrum |
| `model` | erg s⁻¹ cm⁻² Å⁻¹ | Fitted model, lines plus continuum; NaN outside the fitted windows |
| `cont` | erg s⁻¹ cm⁻² Å⁻¹ | Fitted continuum; NaN outside the fitted windows |

### `COMPLEXES`

| Column | Meaning |
|---|---|
| `index` | Index of the complex (the `complex` column of `LINES`) |
| `lines` | Lines in the complex, comma-separated |
| `lo_idx`, `hi_idx` | First and last-plus-one pixel of the fitted window in the spectrum |
| `chi2`, `dof` | χ² and degrees of freedom of the complex |
| `anchor` | Whether the complex set the global kinematics |
| `broad` | Whether a broad component was accepted in the complex |

## JSON files

The JSON files are made from the FITS files for the portal's plots. They hold no information that is not in the FITS files, except the redshift fit, whose only product is its JSON file. Non-finite values are written as `null`.

| File | Contents |
|---|---|
| `*_spec.json` | `wave` (µm), `fnu` and `fnu_err` (µJy) from the optimal extraction; `snr_2d`, the 2D signal-to-noise (`SCI / ERR`); the shape of the 2D spectrum; the median spatial profile and the optimal-extraction profile, each normalized to a peak of 1, and the spatial offset of each row from the profile's centroid (pixels) |
| `*_spec_1d.json` | The same without `snr_2d` |
| `*_zfit.json` | The automatic redshift fit: `redshift`, `chi2_min`, `confidence` (percent), the χ² curve (`z_grid`, `chi2_grid`) and the best-fit model (`model_wave` in µm, `model_fnu` in µJy) |
| `*_lines.json` | The redshift and global results of the line fit, the model and continuum in µJy on the spectrum's wavelength grid, and for each line its name, component, observed wavelength, flux, uncertainty, S/N, flags and the line it is blended into |

## Data model

Every table of a release, with the type, unit and description of each column, the meaning of each flag bit and how the tables join, is documented in the release archive as `docs/data-model.md`, frozen with the release.

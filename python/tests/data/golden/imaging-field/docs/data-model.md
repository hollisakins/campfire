# Data model: imaging-field/1

Every table of the release, as ECSV and FITS (`tables/<table>.ecsv`, `tables/<table>.fits`). In the ECSV an empty field is a missing value; in the FITS a missing float is NaN, a missing integer the column's TNULL, a missing boolean the null of a FITS logical. A list is a comma-separated string of its values, and a timestamp an ISO 8601 date and time with its UTC offset. Tables join on the columns named in each description.

## files

One row per file of the release: where it is, how large, and the sha256 that verifies it.

Key: `path`.

| Column | Type | Unit | Description |
|---|---|---|---|
| `path` | string |  | Path of the file within the release: the key of this table. |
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

## mosaics

One row per mosaic: one filter of one instrument on one tile at one pixel scale (and epoch), with the path of each of its images (in a release, a path of the files table). An epoch whose mosaic is the mosaic of all epochs has a row of its own that names the same files.

Key: `instrument`, `field`, `tile`, `filter`, `pixel_scale`, `epoch`.

| Column | Type | Unit | Description |
|---|---|---|---|
| `instrument` | string |  | Instrument of the mosaic (nircam, miri, ...). |
| `telescope` | string |  | Telescope the instrument is on (JWST, HST). |
| `field` | string |  | Field of the mosaic. |
| `tile` | string |  | Tile of the field the mosaic covers ('full': the whole field). |
| `filter` | string |  | Filter of the mosaic. |
| `pixel_scale` | string |  | Pixel scale of the mosaic (e.g. 30mas). |
| `epoch` | string |  | Epoch of a single-epoch mosaic. Empty for the mosaic of all epochs. |
| `sci_path` | string |  | Path of the science image (in a release, files.path). |
| `err_path` | string |  | Path of the uncertainty image (in a release, files.path). |
| `wht_path` | string |  | Path of the weight image (in a release, files.path). |
| `srcmask_path` | string |  | Path of the source mask (in a release, files.path). |
| `size_bytes` | int64 | byte | Size of the mosaic's files together, as they download. |

## mosaic_inputs

One row per exposure that went into a mosaic, from the mosaic's manifest file. The exposures are not files of the release; their names are the pipeline's, which start with the archive's exposure name.

Key: `instrument`, `field`, `tile`, `filter`, `pixel_scale`, `epoch`, `exposure`.

| Column | Type | Unit | Description |
|---|---|---|---|
| `instrument` | string |  | Instrument of the mosaic (mosaics.instrument). |
| `field` | string |  | Field of the mosaic (mosaics.field). |
| `tile` | string |  | Tile of the mosaic (mosaics.tile). |
| `filter` | string |  | Filter of the mosaic (mosaics.filter). |
| `pixel_scale` | string |  | Pixel scale of the mosaic (mosaics.pixel_scale). |
| `epoch` | string |  | Epoch of the mosaic (mosaics.epoch). Empty for the mosaic of all epochs. |
| `exposure` | string |  | File name of the calibrated exposure that was drizzled into the mosaic. |
| `visit` | string |  | Visit of the exposure (for JWST, the first part of its name: program, observation, visit). Empty when the telescope has no such unit. |
| `detector` | string |  | Detector of the exposure. |
| `date_obs` | string |  | Date of the exposure (UTC), from its header. |
| `program_id` | string |  | Program of the exposure as its archive numbers it (a JWST or HST program ID), from its header. |
| `calibration_software_version` | string |  | Version of the observatory's calibration software the exposure was processed with. |
| `calibration_context` | string |  | Reference-file context the exposure was calibrated with (for JWST, the CRDS context). Empty when the calibration records none. |
| `mosaic_pipeline_version` | string |  | CAMPFIRE pipeline version that built the mosaic. |
| `manifest_path` | string |  | Path of the mosaic's manifest file, which holds the full record (files.path). |

## fields

One row per imaging field with a published mosaic: its center and the filters, tiles and epochs of its mosaics. Joins to mosaics on field.

Key: `field`.

| Column | Type | Unit | Description |
|---|---|---|---|
| `field` | string |  | Field name: the key of this table. mosaics.field refers to it. |
| `display_name` | string |  | Display name of the field. |
| `ra` | float64 | deg | Right ascension of the field center (ICRS). |
| `dec` | float64 | deg | Declination of the field center (ICRS). |
| `filters` | list of string |  | Filters of the field's mosaics. |
| `tiles` | list of string |  | Tiles of the field (mosaics.tile). |
| `epochs` | list of string |  | Epochs of the field (mosaics.epoch). |
| `jwst_program_ids` | list of int64 |  | JWST program numbers (STScI) of the field's imaging. |
| `hst_program_ids` | list of int64 |  | HST proposal numbers (STScI) of the field's imaging. |
| `roman_program_ids` | list of int64 |  | Roman program numbers of the field's imaging. |
| `coverage_area_arcmin2` | float64 | arcmin2 | Area of the sky the field's mosaics cover. |


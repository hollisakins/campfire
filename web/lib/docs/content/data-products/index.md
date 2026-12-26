# Data Products

CAMPFIRE distributes science-ready NIRSpec spectra, NIRCam and MIRI mosaics, and various metadata tables. The spectroscopic database is made up of tables of objects (unique on-sky) and spectra (each individual observation of an object), with their redshift fits, inspections and emission-line fits.

## Spectroscopy

Each NIRSpec spectrum is a set of files in the directory of its observation (`nirspec/<observation>/`), named after the spectrum:

| File | What it is |
|------|------------|
| `<spectrum>_spec.fits` | The spectrum: the 1D extraction and the 2D spectrum, with their uncertainties |
| `<spectrum>_spec.json` | The 1D and 2D spectrum as JSON, as the portal plots it |
| `<spectrum>_spec_1d.json` | The 1D spectrum alone, as JSON |
| `<spectrum>_zfit.json` | The automated redshift fit: χ² as a function of redshift and the best-fit model |
| `<spectrum>_lines.fits` | The emission-line fit at the object's inspected redshift: fluxes, equivalent widths and kinematics of each line, and the model |
| `<spectrum>_lines.json` | The line-fit model and a summary of the lines, as JSON |

A spectrum has line-fit files only once its object has been inspected and given a redshift of sufficient quality (probable or secure, by default). The [FITS File Reference](/docs/data-products/fits-columns) describes the FITS files, and the [NIRSpec Pipeline](/docs/reduction/nirspec) how they are made.

## Imaging

Mosaics are made per instrument, filter, tile, pixel scale and, for a subset of the exposures taken at one time, epoch. Each mosaic is a set of files in the directory of its field and filter (`nircam/<field>/<filter>/`, `miri/<field>/<filter>/`), named `mosaic_<instrument>_<filter>_<field>_<pixel scale>_<tile>`, followed by `_<epoch>` for an epoch mosaic, and a suffix:

| File | What it is |
|------|------------|
| `_sci.fits` | Science image, background-subtracted, in MJy/sr |
| `_err.fits` | 1σ uncertainty of each pixel, in MJy/sr |
| `_wht.fits` | Drizzle weight map |
| `_srcmask.fits` | Source mask of the mosaic background fit |
| `_exp.fits` | Exposure time and number of exposures at each pixel |
| `_manifest.json` | What the mosaic was built from: its input exposures, the settings of every step and the software versions |
| `_thumb.png`, `_quicklook.png` | Small and large preview images |

The FITS images are distributed gzipped (`.fits.gz`). Each field also has an exposure map per filter (`expmap_<field>_<filter>.fits`, with a PNG rendering), a layout plot of its coverage (`<field>_layout.png`) and the astrometric catalog its exposures were aligned to (`astrom_cat_<hash>_<name>`). The [NIRCam Pipeline](/docs/reduction/nircam) describes each image, its units and how it is made.

## Tables

The spectroscopic catalog is a set of tables:

| Table | One row per |
|-------|-------------|
| `objects` | object: a sky position observed by one or more spectra, with its redshift and redshift quality |
| `spectra` | spectrum: one target observed with one grating in one observation |
| `line_fits` | emission-line fit of a spectrum, with the redshift it was made at and its global results |
| `lines` | emission line of a line fit |
| `programs` | program, with its principal investigator and JWST program numbers |
| `observations` | observation: a set of MSA pointings of one program in one field, reduced together |
| `pointings` | MSA pointing of an observation, with its position and the outline of the MSA quadrants |
| `shutters` | aperture placed on a target: an MSA shutter at one nod position, or a fixed slit |

The imaging tables are `mosaics` (one row per filter of one instrument on one tile at one pixel scale and epoch, with the path of each of its images) and `fields` (one row per field: its center, filters, tiles, epochs, JWST programs and covered area).

<!-- live -->

The live archive also has the photometry of the objects, which a data release does not:

| Table | One row per |
|-------|-------------|
| `catalog_matches` | match of an object to a source of an external photometric catalog |
| `photometry` | band of a match, with its flux |

<!-- /live -->

`campfire sync` copies the catalog to your machine.

A [data release](/docs/releases) holds these tables as they were on the date it was frozen, and adds a `files` table listing every data file with its checksum.

<!-- live -->

### Tables exported from the portal

The catalog page exports a filtered selection as a CSV file, with one row per object or per spectrum. A CSV file does not carry units. The columns that have one are:

| Column | Unit |
|--------|------|
| `ra`, `dec`, `distance_degrees` | degrees (ICRS) |
| `exposure_time`, `max_exposure_time` | s |
| `f_<band>`, `e_<band>` (flux density and its uncertainty) | µJy |
| `mag_<band>` | AB magnitude |
| `flux_<line>` | erg s⁻¹ cm⁻² |

<!-- /live -->

## Versions

Each product records the software it was made with. For a spectrum, the `spectra` table gives the version of `campfire-pipeline` (`cfpipe_version`), the version of the JWST calibration pipeline (`cal_version`) and the CRDS context of its reference files (`crds_context`); the same version of `campfire-pipeline` is in the FITS header as `CMPFRVER`. For a mosaic, the manifest gives the `campfire-pipeline` version that built it and, for each input exposure, the calibration software version and the CRDS context. These change when data are reduced again.

## Getting the data

[Programmatic Access](/docs/api) describes the ways to get the data: the portal, the Python client and command-line tool, and the REST API.

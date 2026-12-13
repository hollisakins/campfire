# Data Products

CAMPFIRE distributes science-ready NIRSpec spectra, NIRCam and MIRI mosaics, and various metadata tables. The spectroscopic database is made up of tables of objects (unique on-sky) and spectra (each individual observation of an object), and their associated redshift fitting, inspection, emission line fitting, and photometric information are available in the archive. 

%TODO this page really shouldn't be about releases at all. this is about the data products. the tables can be part of that. but as i've written above, the tables are a component of the nirspec database, not specifically a feature of the "release" -- users can already get the live tables via campfire sync. 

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

## What a data release contains

A data release is published with a DOI and holds the programs that were public when it was frozen. Its data files are served by CAMPFIRE and need a CAMPFIRE account. Its archive (the bundle) holds everything else:

- **Tables**, each as ECSV and as a FITS binary table, with the unit and description of every column.
- **The file list** (`tables/files.ecsv`): the path, download address, size and sha256 checksum of every data file of the release.
- **The commands that fetch the data files** with the CAMPFIRE client, at the end of `README.md`: `pip install campfire-jwst`, `campfire login`, then `campfire pull spec --dr TAG --all` (`campfire pull im` for an imaging release).
- **Documentation**: the release page (`README.md`), the reduction documentation as it stood at the release (`docs/`), and the data model (`docs/data-model.md`, and the same in machine-readable form as `docs/data-model.json`), which describes every table and column.
- **The citation** (`CITATION.txt`, `CITATION.bib`), the license (`LICENSE.txt`, CC BY 4.0), the facts of the release (`release.json`) and the checksum of every file of the bundle (`SHA256SUMS`).

A NIRSpec release has these tables:

| Table | One row per |
|-------|-------------|
| `objects` | object: a sky position observed by one or more spectra, with the collaboration's redshift and its quality |
| `spectra` | spectrum: one target observed with one grating in one observation |
| `line_fits` | emission-line fit of a spectrum, with the redshift it was made at and its global results |
| `lines` | emission line of a line fit |
| `programs` | program, with its principal investigator and JWST program numbers |
| `observations` | observation: a set of MSA pointings of one program in one field, reduced together |
| `pointings` | MSA pointing of an observation, with its position and the outline of the MSA quadrants |
| `shutters` | aperture placed on a target: an MSA shutter at one nod position, or a fixed slit |
| `files` | data file of the release |

A release carries no photometry. The matches of objects to external photometric catalogs, their photometry and photometric redshifts are in the live archive only.

An imaging release covers one field, with every instrument that has mosaics of it, and has these tables:

| Table | One row per |
|-------|-------------|
| `mosaics` | mosaic: one filter of one instrument on one tile at one pixel scale (and epoch), with the path of each of its images |
| `mosaic_inputs` | exposure that went into a mosaic, with its program, date, calibration software version and CRDS context |
| `fields` | the field: its center, filters, tiles, epochs, JWST programs and covered area |
| `files` | data file of the release |

The spectrum and line-fit FITS files of a release carry the release's name in their primary header (`CMPFRDR`); this one header card is the only difference from the files as reduced. The large files of an old release may be retired from download; its tables, documentation and checksums remain.

## Versions

A release has a version label of the form YY.MM, for the year and month of the release, as in "CAMPFIRE NIRSpec release 26.12" or "CAMPFIRE COSMOS imaging release 27.01". Each release has its own DOI.

Each product also records the software it was made with. For a spectrum, the `spectra` table gives the version of `campfire-pipeline` (`cfpipe_version`), the version of the JWST calibration pipeline (`jwst_version`) and the CRDS context of its reference files (`crds_context`); the same version of `campfire-pipeline` is in the FITS header as `CMPFRVER`. For a mosaic, the `mosaic_inputs` table gives the `campfire-pipeline` version that built it and, for each input exposure, the calibration software version and the CRDS context, and the mosaic's manifest holds the versions of every package involved. The release page states these versions for each instrument. Products in the live archive record the same information, and change when data are reduced again.

## Getting the data

[Programmatic Access](/docs/api) describes the ways to get the data: the portal, the Python client and command-line tool, the REST API and the SQL login.

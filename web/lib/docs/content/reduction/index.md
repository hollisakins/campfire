# Data Reduction Overview

The CAMPFIRE pipeline wraps the standard STScI [JWST calibration pipeline](https://jwst-pipeline.readthedocs.io/) with custom processing steps to better handle backgrounds, detector noise, artifacts, astrometry and spectral extraction. It runs automatically, from the raw exposures in MAST to the products CAMPFIRE distributes. Spectra are then [inspected visually](/docs/inspection) over time: an inspector assigns each object's redshift a quality, and a redshift that has not been inspected yet has quality 0 ([Redshift Quality](/docs/inspection/redshift-quality)).

## Instruments

- **NIRSpec** multi-object spectroscopy: detector processing through 1D extraction, redshift fitting and emission-line fitting. [NIRSpec Pipeline](/docs/reduction/nirspec)
- **NIRCam** imaging: per-exposure processing, astrometric alignment and mosaicking. [NIRCam Pipeline](/docs/reduction/nircam)
- **MIRI** imaging: reduced with its own per-exposure steps and the same alignment and mosaicking as NIRCam.

## Pipeline Architecture

| Stage | NIRSpec |
|-------|---------|
| **Stage 1** | Detector processing + background subtraction |
| **Stage 2** | WCS assignment (2a), stuck shutter masking, nodded background subtraction (2b) |
| **Stage 3** | Spectral extraction + 1D combination |
| **Redshift fitting** | Template-based chi-squared fitting |
| **Emission-line fitting** | Line fluxes and kinematics, measured at the inspected redshift once an object is inspected |

| Phase | NIRCam |
|-------|--------|
| **Process** | Detector processing, jump-flag bias correction, persistence flagging, wisp subtraction, flat-fielding and flux calibration, edge flagging, background and 1/f noise subtraction |
| **Align** | Astrometric alignment of every exposure of a filter over the whole field |
| **Combine** | Masks, outlier rejection, drizzling onto tiles, mosaic background subtraction |

## Heritage

The CAMPFIRE pipeline builds on the work of several teams:

- **NIRSpec** — Largely based on the CAPERS pipeline developed by A. Taylor and P. Arrabal-Haro
- **NIRCam** — Largely based on the CEERS and COSMOS-Web pipelines developed by M. Bagley and M. Franco, respectively

## Data Products

What the pipeline produces, and how it is distributed and versioned, is described in [Data Products](/docs/data-products). The spectrum files are described column by column in the [FITS File Reference](/docs/data-products/fits-columns).

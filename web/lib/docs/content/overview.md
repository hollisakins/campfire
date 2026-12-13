# CAMPFIRE Documentation

CAMPFIRE, the COSMOS Archive of Multi-Program, multi-Field, multi-Instrument Reductions & Extractions, is a web platform for distributing reduced JWST imaging and spectroscopy in extragalactic deep fields. It began primarily to serve data in the COSMOS field, but has grown to cover several fields and programs, public and proprietary, reduced uniformly with one pipeline.

## What CAMPFIRE provides

- **NIRSpec spectroscopy.** One- and two-dimensional spectra from the micro-shutter assembly, with automated redshift fits, emission-line measurements, and redshifts assessed by visual inspection. Repeat observations of the same object are automatically deduplicated to provide science-ready catalogs.
- **NIRCam imaging.** Mosaics in each filter, with error, weight and exposure maps, organized by field.
- **A web portal.** Search and filtering of the spectroscopic database, interactive spectrum plots, imaging browsers, and a sky map.
- **Programmatic access.** A Python client and command-line tool, a REST API, and a read-only SQL login for the public data.
- **Data releases.** Frozen, versioned and citable snapshots of the public data, each with its own DOI, documentation and data model. See [Data Releases](/docs/releases).

## Public and proprietary data

Each JWST program in CAMPFIRE is either public or proprietary. Public data and the data releases can be browsed with a free account, and the pages of the data releases can be read without one. Proprietary data, from programs still in their exclusive access period, are visible only to accounts that have been given access to that program. A data release contains public programs only.

## Getting help

Questions and problems can be reported as [GitHub issues](https://github.com/hollisakins/campfire/issues). 
Users may also join the CAMPFIRE [slack](TBD), for faster responses to questions and to receive updates on new developments. 

CAMPFIRE is developed and maintained by Hollis Akins (Princeton) and Anthony Taylor (UT Austin).

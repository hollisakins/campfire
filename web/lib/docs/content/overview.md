# CAMPFIRE Documentation

CAMPFIRE, the COSMOS Archive of Multi-Program, multi-Field, multi-Instrument Reductions & Extractions, is a platform distributing reduced JWST imaging and spectroscopy in extragalactic deep fields. It began with spectroscopy in the COSMOS field and now covers several fields and programs, public and proprietary, reduced uniformly with one pipeline.

## What CAMPFIRE provides

- **NIRSpec spectroscopy.** One- and two-dimensional spectra from the micro-shutter assembly, with automated redshift fits, emission-line measurements, and redshifts assessed by visual inspection.
- **NIRCam imaging.** Mosaics in each filter, with error, weight and exposure maps, organized by field.
- **Data releases.** Frozen, versioned and citable sets of the public data, each with its own DOI, documentation and data model.
- **A web portal.** Search and filtering of the spectroscopic database, interactive spectrum plots, imaging browsers and a sky map.
- **Programmatic access.** A Python client and command-line tool, a REST API, and a read-only SQL login for the public data.

## Where to start

| If you want to | Read |
|---|---|
| Download or cite a data release | [Data Releases](/docs/api/releases) |
| Create an account and find your way around the portal | [Getting Started](/docs/getting-started) |
| Know how the data were reduced | [Data Reduction](/docs/reduction) |
| Know what the files and tables contain | [Data Products](/docs/data-products) |
| Understand redshift quality and flags | [Visual Inspection](/docs/inspection) |
| Query the data from Python, the command line, HTTP or SQL | [Programmatic Access](/docs/api) |
| Know how to cite CAMPFIRE and what is expected of users | [Usage Guidelines](/docs/usage) |

## Data releases and the live archive

CAMPFIRE holds two things, and it is worth knowing which one you are looking at.

The **live archive** is the working database. New reductions are added to it, and redshift quality, flags and comments change as objects are inspected. It is what the portal shows under NIRSpec and Imaging.

A **data release** is a copy of the public data frozen on a given date. Its spectra, mosaics and tables do not change after publication, and it has a DOI. Use a release for published work, so that the data you cite can be retrieved again exactly.

## Public and proprietary data

Each JWST program in CAMPFIRE is either public or proprietary. Public data can be browsed with a free account, and the data releases can be read without one. Proprietary data, from programs still in their exclusive access period, are visible only to accounts that have been given access to that program. A data release contains public programs only.

## Getting help

Questions and problems can be reported as [GitHub issues](https://github.com/hollisakins/campfire/issues). Members of the collaboration can also ask in the CAMPFIRE Slack.

CAMPFIRE is developed and maintained by Hollis Akins.

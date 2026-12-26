# Design: the WCS of every exposure, and of every mosaic input

For #562 (the WCS of all frames that built a mosaic) and #309 (which exposures
cover a position). Temporary: delete it when step 2 lands, and move what is
still needed into docstrings.

## The idea

Each WCS an exposure has had is stored once. Two tables show it:

| Table | One row per | WCS shown | Where |
|---|---|---|---|
| `exposures` | exposure in the cloud | that of the file you download | live only |
| `mosaic_inputs` | mosaic × exposure | the one it was drizzled with | live, and frozen in releases |

The manifest a user downloads is an ECSV export of a mosaic's `mosaic_inputs`
rows. The JSON manifest stays the pipeline's own record.

## Storage

`exposure_wcs`: rows are written once and never changed. The key is the
exposure (instrument, field, filter, filename) and `wcs_hash`, the digest the
file registry already keeps. A re-aligned exposure gets a new row.

- `exposures` joins on the `wcs_hash` of the exposure's registry row, so the
  WCS shown is always that of the file in the cloud. There is no "current"
  pointer to keep in step.
- `mosaic_inputs` (step 2) joins on the `wcs_hash` the manifest recorded.

Columns: image size, CTYPE, CRPIX, CRVAL, the CD matrix, the SIP order and
coefficients, the footprint (32 points around the edge). SIP coefficients are arrays: the
coefficient of u^p v^q is element `p * (order + 1) + q`, from 0.

The header WCS is enough. On 18 aligned NIRCam and MIRI exposures it matches
the file's full WCS (gwcs) to 5e-7 px. Align must therefore never leave a stale
one: a failed refresh is an error, no longer a log line.

ACS also has lookup tables, worth up to 0.06 px (measured in an earlier
session, not repeated here). `wcs_lookup_tables` holds each distinct table once,
keyed by its content; `exposure_wcs` names the tables it uses. `wcs_hash` covers
their content too, for files that have them, so JWST hashes do not change.

## Who reads it

Whoever may download the exposure's file: it is in the registry under a
published field deployment, and the account reads the live catalog. The tables
themselves are admin-only; everyone else reads the catalog views, which leave
out `notes` and the review bookkeeping. Masks and the exclusion are shown.

## Finding exposures

`footprint_distance(footprint, ra, dec)` is the distance in degrees from a
position to a footprint, 0 inside it. It works in any query on either table, and
in a release. There is no spatial index: the function is cheap next to the
number of exposures.

    SELECT filename FROM exposures WHERE footprint_distance(footprint, 34.5, -5.2) = 0

## Not included

- Outlier flags: part of the combine step, not metadata.
- Per-exposure weight: the drizzle weight is per pixel.
- `drizzle_psf()`: possible later on top of this.

## Known gap

An exposure re-aligned after its mosaic was built, and before either was
deployed, has lost the WCS it was drizzled with. Its `mosaic_inputs` row then
has no WCS, and the deploy says so. The newer WCS is never filled in.

## Steps

1. Storage, `exposures`, the position query, the client method, a backfill for
   exposures already deployed. Closes #309.
2. Live `mosaic_inputs`, the ECSV download, the WCS columns in releases.
   Closes #562.

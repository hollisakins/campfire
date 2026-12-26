# SQL Access

The CAMPFIRE catalog can be queried in SQL with the credentials of your account, from the command line, from Python or over HTTP. A query reads what your account can read, including the tables of each NIRSpec [data release](/docs/releases).

## Running a query

From the command line, after `campfire login`:

```bash
campfire sql "SELECT object_name, redshift FROM objects WHERE redshift > 9 ORDER BY redshift DESC"
campfire sql --csv "SELECT * FROM objects WHERE field = 'uds'" > uds.csv
campfire sql --json - < query.sql
```

From Python, as an astropy table:

```python
from campfire import Campfire

cf = Campfire()
t = cf.sql("SELECT object_id, ra, dec, redshift, redshift_quality FROM objects WHERE redshift > 6")
df = t.to_pandas()
```

Over HTTP, with an [API key](/profile/api-keys) and any client:

```bash
curl -H "Authorization: Bearer sk_your_api_key" -H "Content-Type: application/json" \
  -d '{"sql": "SELECT count(*) FROM spectra"}' \
  https://campfire-jwst.org/api/v1/sql
```

```json
{"catalog": "nirspec-26.12", "columns": [{"name": "count", "type": "bigint"}], "rows": [[76891]], "truncated": false}
```

`catalog` names what a table without a schema was read from. When that is a data release, it is the newest NIRSpec release, and the same query reads the next one once that is published: for results that must not change, name the release's [schema](#data-releases). An AI agent can use any of the three: give it this page and an API key, or a machine where `campfire login` was run.

## Limits

- One `SELECT` (or `WITH ... SELECT`) per request, read-only.
- 30 s per query.
- 50,000 rows and 16 MB per answer. `truncated` is true when more rows matched; see [Paging](#paging-through-a-large-result).
- 2 queries at a time per account.

The language is that of Postgres 17. A mistake in a query is answered with Postgres's message.

## What can be read

<!-- live -->

### The live catalog

These tables hold every program your account can read. A table named without a schema is one of them, and the answer's `catalog` is `live`.

| Table | One row per |
|---|---|
| `programs` | Program |
| `observations` | Observation |
| `objects` | Object (an astrophysical source) with a published spectrum. `programs`, `observations` and `gratings` are arrays, and `n_spectra`, `max_snr` and the other aggregates count the published spectra you can read |
| `pointings` | NIRSpec MSA pointing of an observation |
| `spectra` | Published spectrum |
| `line_fits` | Emission-line fit of a spectrum, with `z_used`, `stale_redshift` and the versions |
| `lines` | Emission line of a fit (`line`, `component`, `flux`, `snr`, `ew_rest`, kinematics); `object_id` is the owning object's `objects.object_id` |
| `shutters` | MSA shutter placed on a target |
| `catalog_matches` | Photometric catalog match of an object |
| `photometry` | Band of a match (`band`, `flux` and `flux_err` in µJy, `mag`, `snr`); `object_id` is the owning object's `objects.object_id` |
| `photometry_bands` | Band of a photometric catalog, with its wavelengths in µm |
| `mosaics` | Published mosaic of any imaging instrument (one row per instrument, field, tile, filter, pixel scale and epoch; `sci_path`, `err_path`, `wht_path` and `srcmask_path` are the paths of its images) |
| `fields` | Field with a published mosaic |
| `exposures` | Calibrated imaging exposure (one detector) that can be downloaded, with its WCS: the FITS keywords (`crpix1`, `cd1_1`, ...), the SIP coefficients as arrays (`sip_a`, `sip_b`) and `footprint`, its outline on the sky |
| `mosaic_inputs` | Exposure that went into a mosaic (one row per mosaic and exposure), with the WCS it was drizzled with, in the same columns as `exposures`. They are empty where that WCS was not recorded |
| `wcs_lookup_tables` | Distortion lookup table named by the WCS of an HST ACS exposure |

<!-- /live -->

### Data releases

The `releases` table lists the published and retired releases: `tag`, `collection` (`spectroscopy` or `imaging`), `field`, `version`, `state`, `doi` (this version's), `concept_doi` (every version of the collection), `doi_rehearsal` (true for a test DOI that does not resolve), `published_at`, and for a NIRSpec release `data_model` and `schema_name`.

```sql
SELECT tag, collection, field, version, state, doi, schema_name
FROM releases
ORDER BY published_at DESC;
```

Each NIRSpec release has a schema of its own, named in `schema_name`: `rel_nirspec_26_12` for CAMPFIRE NIRSpec release 26.12 (tag `nirspec-26.12`). It holds the release's tables exactly as in its archive (`objects`, `spectra`, `line_fits`, `lines`, `programs`, `observations`, `files` and the others described under [Data Releases](/docs/releases#the-tables)), with the columns, units and descriptions of the release's data model. In these tables `object_id` and `spectrum_id` are numbers, and `object_name` and `spectrum_name` are names. The tables never change: a query against a release returns the same rows for as long as the release exists. The schema can be read while the release is published or retired; a withdrawn release has none.

An imaging release has no schema of its own: its mosaics are in `dr_mosaics`, its field in `dr_fields` and its files in `dr_manifest`, each with a `tag` column. `dr_releases` and `dr_docs` hold the releases' page text and documentation, and `dr_errata` their dated errata.

Columns worth knowing:

- `objects.redshift` is the adopted redshift: the inspected one when there is one, else the automatic one. `redshift_inspected` and `redshift_auto` are the two sources, and `redshift_quality` is 0 (not inspected) to 4 (secure), as described under [Visual Inspection](/docs/inspection).
- Array columns are tested with `ANY` or `&&`: `'PRISM' = ANY(gratings)`, `programs && ARRAY['capers']`.
- `lines.line` follows the pipeline's line list (`Halpha`, `OIII5007`, and doublet totals such as `OII3727` and `CIII1908`); `component` is `narrow`, `broad` or `doublet`. A fit is `line_fits.stale_redshift` when the object's redshift has changed since the fit.

<!-- live -->

- `photometry.mag` is the AB magnitude, 23.9 − 2.5 log10(flux / µJy), and is empty for a flux that is not positive.
- `footprint_distance(footprint, ra, dec)` is the distance in degrees from a position to an exposure, and 0 inside it.
- `exposures.excluded` marks the exposures left out of the mosaics.
- `SELECT table_name, column_name, unit, description FROM catalog.model_columns WHERE 'catalog' = ANY(surfaces)` lists every column with its description and unit.

<!-- /live -->

## Paging through a large result

Page with a condition on the key, not with `OFFSET`, which reads and discards every earlier row:

```sql
SELECT object_id, object_name, ra, dec, redshift, redshift_quality
FROM objects
WHERE object_id > 0         -- then the last object_id of the previous page
ORDER BY object_id
LIMIT 10000;
```

In a release schema, page on the table's key (`object_id` in `objects`, `spectrum_id` in `spectra`).

## Examples

Objects at z > 6 with a secure redshift and a PRISM spectrum:

```sql
SELECT object_id, field, ra, dec, redshift
FROM objects
WHERE redshift > 6
  AND redshift_quality = 4
  AND 'PRISM' = ANY(gratings)
ORDER BY redshift DESC;
```

Objects above z = 4.9 observed with PRISM or G395M, with C III] detected at S/N ≥ 5 and [O III] λ5007 at S/N ≥ 3:

```sql
SELECT o.object_id, o.redshift, o.redshift_quality
FROM objects o
WHERE o.redshift >= 4.9
  AND o.gratings && ARRAY['PRISM', 'G395M']
  AND EXISTS (SELECT 1 FROM lines l WHERE l.object_id = o.object_id AND l.line = 'CIII1908' AND l.snr >= 5)
  AND EXISTS (SELECT 1 FROM lines l WHERE l.object_id = o.object_id AND l.line = 'OIII5007' AND l.snr >= 3)
ORDER BY o.redshift DESC;
```

Hα fluxes of objects with a probable or secure redshift, from a release:

```sql
SELECT o.object_name, o.redshift, s.spectrum_name, s.grating, l.flux, l.flux_err
FROM rel_nirspec_26_12.lines l
JOIN rel_nirspec_26_12.spectra s ON s.spectrum_id = l.spectrum_id
JOIN rel_nirspec_26_12.objects o ON o.object_id = s.object_id
WHERE l.line = 'Halpha'
  AND l.component = 'narrow'
  AND l.snr >= 10
  AND o.redshift_quality >= 3
ORDER BY o.redshift;
```

Line fluxes are in erg s⁻¹ cm⁻².

<!-- live -->

F444W exposures that cover a position or come within 2″ of it:

```sql
SELECT instrument, field, exposure, path, date_obs, exposure_time
FROM exposures
WHERE filter = 'f444w'
  AND NOT excluded
  AND footprint_distance(footprint, 34.5, -5.2) <= 2 / 3600.0;
```

## Reproducible results

The live tables change as the archive is updated. For results that must be reproducible, query a release's schema.

<!-- /live -->

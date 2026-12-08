# SQL Access

The public CAMPFIRE catalog can be queried directly in SQL with a read-only Postgres login. It reads the same tables as the portal, as they are seen without an account: the public programs, and the tables of each NIRSpec data release. No account and no password are needed.

## Connecting

| | |
|---|---|
| Host | `db.campfire-jwst.org` |
| Port | 5432 |
| Database | `postgres` |
| User | `campfire_reader` |
| Password | none (a client that requires one takes an empty password) |

```bash
psql -h db.campfire-jwst.org -U campfire_reader postgres
psql postgresql://campfire_reader@db.campfire-jwst.org/postgres
```

The connection is encrypted with TLS, which libpq negotiates by default (`sslmode=prefer`); plaintext connections are refused. The server presents a self-signed certificate, so `sslmode=verify-full` fails.

An entry in `~/.pg_service.conf` shortens this to `psql service=campfire`, and other libpq clients read the same file:

```ini
[campfire]
host=db.campfire-jwst.org
dbname=postgres
user=campfire_reader
```

From Python, with pandas:

```python
import pandas as pd
import sqlalchemy as sa

eng = sa.create_engine("postgresql://campfire_reader@db.campfire-jwst.org/postgres")
df = pd.read_sql("SELECT object_id, ra, dec, redshift, redshift_quality FROM objects WHERE redshift > 6", eng)
```

With DuckDB:

```python
import duckdb

con = duckdb.connect()
con.sql("INSTALL postgres; LOAD postgres;")
con.sql("ATTACH 'dbname=postgres user=campfire_reader host=db.campfire-jwst.org' AS cf (TYPE postgres, READ_ONLY)")
con.sql("SELECT count(*) FROM cf.public.spectra").show()
```

TOPCAT, DBeaver and similar tools take the values of the table above.

## Limits

- 30 s per statement, and 60 s idle within a transaction.
- Transactions are read-only.
- 20 connections in all, shared by every reader, through a transaction-mode connection pooler (PgBouncer).

There is no limit on the number of rows a query returns; the statement timeout bounds a query instead. Because the pooler resets the connection after every transaction, nothing set in a session outlives its transaction: no `SET` across transactions, no temporary tables, no prepared statements across statements, no `LISTEN`.

## What can be read

### The live catalog

These tables hold the public programs, as a signed-out visitor of the portal sees them:

| Table | One row per |
|---|---|
| `programs` | Public program |
| `observations` | Observation of a public program |
| `objects` | Object (an astrophysical source) with a published spectrum. `programs`, `observations` and `gratings` are arrays, and `n_spectra`, `max_snr` and the other aggregates count the public published spectra only |
| `targets` | MSA target of an observation with a published spectrum |
| `spectra` | Published spectrum (`fits_path` is the file's storage key) |
| `line_fits` | Emission-line fit of a visible spectrum, with `z_used`, `stale_redshift` and the versions |
| `lines` | Emission line of a fit (`line`, `component`, `flux`, `snr`, `ew_rest`, kinematics); `object_id` is the owning object's `objects.id` |
| `catalog_matches` | Photometric catalog match of an object |
| `photometry` | Band of a match (`band`, `flux` and `flux_err` in µJy, `mag`, `snr`); `object_id` is the owning object's `objects.id` |
| `mosaics` | Published mosaic of any imaging instrument (one row per instrument, field, tile, filter, pixel scale, extension and epoch; `file_path` is the file's storage key) |
| `fields` | Field with a published mosaic |

Columns worth knowing:

- `objects.redshift` is the adopted redshift: the inspected one when there is one, else the automatic one. `redshift_inspected` and `redshift_auto` are the two sources, and `redshift_quality` is 0 (not inspected) to 4 (secure), as described under [Visual Inspection](/docs/inspection).
- Array columns are tested with `ANY` or `&&`: `'PRISM' = ANY(gratings)`, `programs && ARRAY['capers']`.
- `lines.line` follows the pipeline's line list (`Halpha`, `OIII5007`, and doublet totals such as `OII3727` and `CIII1908`); `component` is `narrow`, `broad` or `doublet`. A fit is `line_fits.stale_redshift` when the object's redshift has changed since the fit.
- `photometry.mag` is the AB magnitude, 23.9 − 2.5 log10(flux / µJy), and is empty for a flux that is not positive.
- `version`, `staleness_reason`, `search_text` and `reviewed_spectrum_ids` are bookkeeping columns and may change meaning.
- `SELECT * FROM objects` works, but `SELECT * FROM public.objects` is refused: `objects` resolves to a view that recomputes the aggregates over the public spectra.

### Data releases

The `releases` table lists the published and retired releases: `tag`, `collection` (`spectroscopy` or `imaging`), `field`, `version`, `state`, `doi` (this version's), `concept_doi` (every version of the collection), `doi_rehearsal` (a test DOI that does not resolve), `published_at`, and for a NIRSpec release `data_model` and `schema_name`.

```sql
SELECT tag, collection, field, version, state, doi, schema_name
FROM releases
ORDER BY published_at DESC;
```

Each NIRSpec release has a schema of its own, named in `schema_name`: `rel_nirspec_26_12` for CAMPFIRE NIRSpec release 26.12 (tag `nirspec-26.12`). It holds the release's tables exactly as in its archive (`objects`, `spectra`, `line_fits`, `lines`, `photometry`, `programs`, `observations`, `files` and the others described under [Data Releases](/docs/api/releases#the-tables)), with the columns, units and descriptions of the release's data model; `\d+ rel_nirspec_26_12.objects` shows them. In these tables `object_id` and `spectrum_id` are numbers, and `object_name` and `spectrum_name` are names. The tables never change: a query against a release returns the same rows for as long as the release exists. The schema can be read while the release is published or retired; a withdrawn release has none.

An imaging release has no schema of its own: its mosaics are in `dr_mosaics`, its field in `dr_fields` and its files in `dr_manifest`, each with a `tag` column. `dr_releases` and `dr_docs` hold the releases' page text and documentation, and `dr_errata` their dated errata.

## Paging through a large result

Page with a condition on the key, not with `OFFSET`, which reads and discards every earlier row:

```sql
SELECT id, object_id, ra, dec, redshift, redshift_quality
FROM objects
WHERE id > 0                -- then the last id of the previous page
ORDER BY id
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
  AND EXISTS (SELECT 1 FROM lines l WHERE l.object_id = o.id AND l.line = 'CIII1908' AND l.snr >= 5)
  AND EXISTS (SELECT 1 FROM lines l WHERE l.object_id = o.id AND l.line = 'OIII5007' AND l.snr >= 3)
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

Line fluxes are in erg s⁻¹ cm⁻² in both the live tables and the releases.

## What it does not offer

- No proprietary data. Proprietary programs are read through the CLI, the Python client or the REST API with an account that has access to them.
- No writes.
- No data files. `spectra.fits_path` and `mosaics.file_path` are storage keys; the files are downloaded with a release's `download.sh`, the CLI or the REST API.

## Known limitations

- The login is shared by every reader, with 20 connections in all; a long query holds one of them for up to 30 s.
- The certificate is self-signed, so a client cannot verify the server's identity.
- The live tables change as the archive is updated. For results that must be reproducible, query a release's schema.

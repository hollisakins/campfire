# Direct SQL access to the public catalog (`campfire_reader`)

A read-only Postgres login for the public CAMPFIRE catalog: the catalog the
portal and the Python client read, as SQL, for psql, pandas, DuckDB or
TOPCAT. The tables are the contract; the role sees what an anonymous reader
of the portal could see, and nothing else.

## Connecting

```
postgresql://campfire_reader@db.campfire-jwst.org/postgres
```

No password, default port: the data is public and the role is read-only, so
the credential is the name alone. The connection is TLS-encrypted (the pooler
refuses plaintext; libpq's default `sslmode=prefer` negotiates it). The server
presents a self-signed certificate, so `sslmode=verify-full` fails until a
publicly trusted certificate is wired to the pooler; a client that insists on
a password takes an empty one.

```bash
psql -h db.campfire-jwst.org -U campfire_reader postgres
psql postgresql://campfire_reader@db.campfire-jwst.org/postgres
```

A `~/.pg_service.conf` entry makes it `psql service=campfire` (libpq clients,
pandas through SQLAlchemy included, read the same file):

```ini
[campfire]
host=db.campfire-jwst.org
dbname=postgres
user=campfire_reader
```

```python
import pandas as pd, sqlalchemy as sa
eng = sa.create_engine("postgresql://campfire_reader@db.campfire-jwst.org/postgres")
df = pd.read_sql("SELECT object_id, ra, dec, redshift, redshift_quality FROM objects WHERE redshift > 6", eng)
```

```python
import duckdb
con = duckdb.connect()
con.sql("INSTALL postgres; LOAD postgres;")
con.sql("ATTACH 'dbname=postgres user=campfire_reader host=db.campfire-jwst.org' AS cf (TYPE postgres, READ_ONLY)")
con.sql("SELECT count(*) FROM cf.catalog.spectra").show()
```

TOPCAT, DBeaver and the like take the same values as fields: host
`db.campfire-jwst.org`, port 5432, database `postgres`, user `campfire_reader`,
password empty.

Limits, set on the role: 30 s per statement, 60 s idle in a transaction,
read-only transactions, 20 connections in all through a transaction-mode
pooler (PgBouncer). Postgres has no per-query row cap; the statement timeout
and `work_mem` bound a query instead. Page a large pull with keyset
predicates (`WHERE object_id > :last ORDER BY object_id LIMIT 10000`), not `OFFSET`.
Session state does not survive a transaction in a transaction-mode pooler,
and the pooler resets the server connection after every transaction
(`DISCARD ALL`): no `SET` that outlives a transaction, no temp tables, no
prepared statements across statements, no `LISTEN`. Every reader shares the
one role, so nothing you do in a session is visible to another reader.

Every reader runs as the one role, and Postgres cannot stop a role from
changing its own password (`SET TRANSACTION READ WRITE` lifts the read-only
default for that transaction). The password is the pooler's own login to the
database, not yours, so doing that only breaks the pooler's next server
connection; a timer on the host re-applies it within two minutes. A nuisance,
not a way in. Please do not.

## What the role sees

Live catalog, the rows a signed-out reader of the portal sees, as the views
of schema `catalog` (the role's `search_path` is `catalog, public`, so
`objects` is `catalog.objects`):

| table | rows |
|---|---|
| `programs` | public programs |
| `observations` | observations of public programs |
| `pointings` | the NIRSpec MSA pointings of each visible observation (one row per observation and `pointing_id`: where the instrument pointed, what was taken, the outline of the four MSA quadrants) |
| `objects` | active, with a public published spectrum (one row per astrophysical source); the member aggregates (`programs`, `observations`, `gratings`, `filters`, `n_targets`, `n_spectra`, `max_snr`, `max_exposure_time`) count public published spectra only; `redshift_auto_spectrum_id` and `reviewed_spectrum_ids` name public published spectra only |
| `spectra` | public and published (one row per reduced spectrum, with its target, field and object) |
| `line_fits` | the fit run of each visible spectrum (provenance: `z_used`, `stale_redshift`, `stale_spectrum`, versions) |
| `lines` | one row per visible spectrum × line (`line`, `component`, `flux`, `snr`, `ew_rest`, kinematics); `object_id` is the owning object |
| `catalog_matches` | the photometric-catalog match of each visible object |
| `photometry` | one row per match × band (`band`, `flux`, `flux_err` in µJy, `mag`, `snr`); `object_id` is the owning object |
| `photometry_bands` | one row per catalog and band: its wavelengths (`wav`, `wav_min`, `wav_max` in µm) |
| `shutters` | the MSA shutters (or fixed slit) placed on each visible target |
| `mosaics` | published mosaics of every imaging instrument (one row per instrument, field, tile, filter, pixel scale and epoch; `sci_path`, `err_path`, `wht_path`, `srcmask_path` are the storage keys of its images) |
| `fields` | fields with a published mosaic |

The names and columns are the data model's. Every column carries its
description and unit as a comment (`\d+ catalog.objects`);
`catalog.model_tables` and `catalog.model_columns` list the model's tables
and columns, a release's too, and `catalog.model_version` is the version of
these tables as `(major, minor)`. The views compute their rows and aggregates
from the catalog's own tables, which this login cannot read.

## Data releases

`releases` lists the published releases: `tag`, `collection` (`spectroscopy`
or `imaging`), `field`, `version`, `state`, `doi` (this version's; `concept_doi`
is the DOI of every version of its collection, and `doi_rehearsal` marks a test
DOI that does not resolve), and for a spectroscopy release `data_model` and
`schema_name`.

A spectroscopy release has a schema of its own, named in `schema_name`
(`rel_nirspec_v1_0` for `nirspec-v1.0`). It holds the release's tables exactly
as published in its files: `objects`, `spectra`, `line_fits`, `lines`,
`programs`, `observations`, `pointings`, `shutters` and `files`, with the
columns, units and descriptions of the release's data model
(`\d+ rel_nirspec_v1_0.objects` shows them). A release carries no
photometry: `catalog_matches`, `photometry` and `photometry_bands`, and the
objects' `photo_z` and `has_photometry`, are in the live catalog views only.
The tables are read-only, the same for every reader, and never change: a query against a
release schema returns the same rows for as long as the release exists. The
schema can be read while the release is published or retired; a release that
is withdrawn, or not yet published, has none this login can open.

An imaging release has no schema. Its mosaics are in `dr_mosaics` (one row per
instrument, tile, filter, pixel scale, extension and epoch), its
field in `dr_fields` and its files in `dr_manifest`, each keyed by `tag`.
`dr_releases` and `dr_docs` hold a release's page text and documentation;
`dr_errata` its dated errata.

Nothing else: no live table, no user tables, no storage registry, no
function beyond the two pure ones the views call, no unpublished or proprietary
row under any query (`supabase/tests/check_reader_role.sql` is the guard; the
views are generated from `model/model.json` into `supabase/schemas/catalog.sql`,
the registry policies are `reader_select_dr_*` in `policies.sql`). Proprietary
data stays behind the API, where the JWT is.

## Columns worth knowing

- `objects.programs`, `observations`, `gratings`, `filters` are arrays:
  `'PRISM' = ANY(gratings)`, `programs && ARRAY['rubies']`.
- `objects.redshift` is the adopted redshift (inspected when there is one, else
  the automatic one); `redshift_quality` 1–4; `redshift_auto`, `redshift_inspected`
  are the two sources. `redshift_source` says where it comes from: the name of
  the spectrum whose automatic redshift it is, `manual`, or `external` (not
  traceable to a spectrum this login can read).
- `lines.line` names follow the pipeline line list (`Halpha`, `OIII5007`, the
  doublet totals `OII3727`, `CIII1908`, …); `component` is `narrow`, `broad`
  or `doublet`. A fit is `line_fits.stale_redshift` when the object's redshift
  moved since; join it when you care.
- `photometry.mag` is AB (`23.9 - 2.5 log10(flux[µJy])`), NULL for a
  non-positive flux.
- `last_inspected_by` is the inspector's name.

## The example query

Objects above z = 4.9 observed with PRISM or G395M with both C III] and
[O III] detected (the design doc's Figure 5):

```sql
SELECT o.object_id, o.redshift, o.redshift_quality
FROM objects o
WHERE o.redshift >= 4.9
  AND o.gratings && ARRAY['PRISM', 'G395M']
  AND EXISTS (SELECT 1 FROM lines l WHERE l.object_id = o.object_id AND l.line = 'CIII1908' AND l.snr >= 5)
  AND EXISTS (SELECT 1 FROM lines l WHERE l.object_id = o.object_id AND l.line = 'OIII5007' AND l.snr >= 3)
ORDER BY o.redshift DESC;
```

The same against a release, in the release's own columns:

```sql
SELECT o.object_name, o.redshift
FROM rel_nirspec_v1_0.objects o
WHERE o.redshift >= 4.9
  AND EXISTS (SELECT 1 FROM rel_nirspec_v1_0.lines l
              JOIN rel_nirspec_v1_0.spectra s ON s.spectrum_id = l.spectrum_id
              WHERE s.object_id = o.object_id AND l.line = 'CIII1908' AND l.snr >= 5);
```

The portal's Advanced Filters modal copies a query as the same JSON tree the
API takes; the SQL it compiles to runs here unchanged.

## For the operator

`ops/README.md`, "Public read-only SQL": the pooler is a compose profile
(`reader`) with `auth_type = trust` over a one-name userlist, so readers need
no password and no other name reaches the database; `ops/scripts/reader-setup.sh`
sets the role's password (the pooler's own login), writes the userlist, makes
the certificate and starts the pooler; the security group admits 5432;
`db.campfire-jwst.org` is a DNS-only record. The role itself comes from the migration chain
(`20261028193000_phase4_reader_role.sql`); locally `supabase/roles.sql`
creates it for the stack and the shadow database.

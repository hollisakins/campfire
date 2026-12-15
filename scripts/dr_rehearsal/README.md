# Local rehearsal of the seed releases

**Local only.** After `supabase db reset` the seed holds published data releases
as rows with no files behind them. This tool puts a small synthetic file behind
every member and takes each release through the real release code
(`python/campfire`): byte pass, export, bundle, and for a spectroscopy release
its index schema (`rel_<tag>`) and snapshot (`snap_<tag>`). It then downloads
the files of each bundle from the addresses in its `tables/files.ecsv` (the
local stand-in serves the public pool with no account) and checks the tree
with `scripts/verify_release_tree.py --complete`.

It rewrites release states and file hashes with triggers disabled, so it
refuses any database, API or object store that is not on this machine. It
reads the stack's addresses and keys from `supabase status --env` at run time
and takes nothing from the shell's `CAMPFIRE_*` / `SUPABASE_*` variables.

## Run

```bash
supabase start --runtime native        # once (supabase/README.md)
npx -y supabase@2.120.0 db reset --yes
conda run -n campfire python scripts/dr_rehearsal/rehearse.py run
```

`psql` must be on `PATH`; the native stack's own
(`~/.supabase/cache/stack/slim-services/postgres/*/*/bin/psql`) is used when it is not.

Options: `--tags TAG ...` (default: `DR-seed a2744-v0.1 a2744-v0.2 a2744-v0.3`),
`--out DIR` (bundles and downloaded trees; default a new temporary directory),
`--serve-port N` (the bucket stand-in server, default 8792), `--deposit`
(below).

`--deposit` publishes the releases through the real publish sequence
(`python/campfire/dr_deposit.py`: DOI reserved, bundle built with it, checks,
deposit, activation through `dr_publish`) against `fake_zenodo.py`, a stand-in
for Zenodo's deposit API that runs in this process: no network, no account,
test DOIs (`10.5072/...`). The umbrella record is made first; each release's
publication is then lost once (the record is published and the answer never
arrives) and resumed, and the run fails unless every release ends as exactly
one record holding the very bundle it serves, with the releases of a field as
versions of one series. The records are deposited as proposed (no stop for
their review). The releases are left published with rehearsal DOIs.

## After publication

```bash
conda run -n campfire python scripts/dr_rehearsal/rehearse.py run --deposit --lifecycle
```

After the releases are out, the same run adds an erratum, withdraws a release
(its DOI record is marked and names its replacement), withdraws another and
publishes it again (the marking comes off), and retires a field's middle
release: the files only it held are deleted, and the field's newest release
is downloaded and verified again. The database is left in that state, to look
at on the dev server (`/releases/<tag>`). Start from a fresh `supabase db
reset`.

## On the Zenodo sandbox

```bash
CAMPFIRE_ZENODO_TOKEN=... conda run -n campfire python scripts/dr_rehearsal/rehearse.py sandbox
```

The one command here that leaves this machine, and only to
sandbox.zenodo.org (never the real site): after a `run`, it publishes releases
of the local database (default `a2744-v0.1` then `a2744-v0.2`) through the
same sequence on the sandbox account the token belongs to. It makes real
records there: the umbrella record ("CAMPFIRE data releases") once, and one
per release, the second as a new version of the first one's series. They
carry test DOIs (`10.5072/...`) and say they are a rehearsal. `--stop-after
STEP` stops each publication early; the same command goes on. `--review` stops
each one at the review of its record, written to `./<tag>-zenodo/` as
`campfire dr publish` does; run again to deposit it. Give the token
for that one command (for example through `op run`); it is never read from a
file or printed.

A pass ends with exit code 0 and, per release, the lines of the verifier:

```
bundle: 14 files checked against SHA256SUMS
  files             22 rows   12 columns
  ...
products: 22 verified (0 stamped), 0 not downloaded, 0 without a checksum
rehearsal passed: 4 releases downloaded and verified (...)
```

## Browse the result

```bash
conda run -n campfire python scripts/dr_rehearsal/rehearse.py serve          # public files and map tiles, port 8792
conda run -n campfire python scripts/dr_rehearsal/rehearse.py web-env --write-env ~/campfire-local.env
(cd web && source ~/campfire-local.env && npm run dev)
```

For the live catalog's spectrum plots on a plain `db reset` (no rehearsal),
`rehearse.py sidecars` writes synthetic sidecars (spectrum, 1-D spectrum,
redshift fit, line fit) for every seed spectrum, and the P(z) files of the
seed's photometry matches, into the local bucket. It writes no database row.

`web-env` writes the local stack's keys to a file to `source`; it refuses a
path inside the repository. Sign in as `admin@`, `user@` or `viewer@campfire.dev`
(`password123`); the release pages are public (`/releases`).

## Limits

- The rehearsed database fails several SQL guards (published states, archived
  files): `db reset` before running `supabase/tests/check_*.sql` again.
- The files are synthetic: sizes, plots and spectra mean nothing.
- The local object store rejects multi-object deletes; the tool deletes one key at a time.
- Map tiles are stand-ins added by `fixtures.sql` (the seed has its own shutters). The map layers
  point at the port given to `run`.

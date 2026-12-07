# Local rehearsal of the seed releases

**Local only.** After `supabase db reset` the seed holds published data releases
as rows with no files behind them. This tool puts a small synthetic file behind
every member and takes each release through the real release code
(`python/campfire`): byte pass, export, bundle, and for a spectroscopy release
its index schema (`rel_<tag>`) and snapshot (`snap_<tag>`). It then downloads
each bundle with the bundle's own `download.sh` and checks the tree with
`scripts/verify_release_tree.py --complete`.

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
`--serve-port N` (the bucket stand-in server, default 8792).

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

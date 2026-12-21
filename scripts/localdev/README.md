# Local stack

A local database and bucket for the portal, and a target for test deploys, so
a change can be seen before it reaches staging or production. Local only:
nothing here writes off this machine.

```bash
python scripts/localdev/localdev.py up            # --reset reloads the seed
cd web && npm run dev                             # http://localhost:3000, admin@campfire.dev / password123
```

`up` starts the native Supabase stack if needed (`supabase/README.md`), makes
the local `data` and `tiles` buckets, starts the store proxy (`proxy.py`) and
writes `web/.env.development.local`. Next.js reads that file ahead of
`web/.env.local`, so every database and storage setting of `npm run dev` points
here. `down` stops the proxy and removes the file (`--stop-db` also stops the
database).

**Files.** The seed's registry rows name files that only production holds. The
proxy answers from the local bucket and, for a file it does not hold, reads
production's data bucket (read-only, with the key in your deploy config:
`CAMPFIRE_S3_OSN_*` or `[r2_osn]` in `deploy.toml`). Responses carry
`x-campfire-source: local | production`. A seed row whose file production no
longer has (the seed predates a re-reduction) 404s; `scripts/generate_seed.py`
refreshes the seed.

## Deploy into it

```bash
eval "$(python scripts/localdev/localdev.py env)"
campfire deploy ...                               # rows to the local database, files to the local bucket
```

`env` sets `CAMPFIRE_DEPLOY_MODE=local` and the `CAMPFIRE_LOCAL_*` addresses.
In local mode the client takes storage from those alone and refuses any URL
off this machine, whatever else the shell exports, and leaves the mirror under
`$CAMPFIRE_ROOT` alone. A deploy over a seeded product writes the new file
locally; the page then shows it in place of production's.

## Limits

- Bulk downloads go through the download Worker (`localhost:8787`), which is
  not started here.
- `campfire dr` commands still refuse `--local` where they would write the
  bucket.
- `up --reset` empties the local bucket with the database: deploy again after it.

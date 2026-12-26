# web/ — portal and REST API

Next.js (App Router) + Supabase + Tailwind + TanStack Query. Setup and env vars
are in `README.md`.

```bash
npm install && npm run dev                       # needs .env.local
npm run typecheck && npm run db-check && npm test && npm run build   # what CI's `web` check runs (+ npm run budget)
```

## Where things are

| Path | What |
|---|---|
| `app/` | Pages and route handlers; `app/api/v1/` is the bearer-token REST API the Python client uses |
| `lib/actions/` | Server actions (`"use server"`), for mutations only |
| `lib/server/` | Server-only shared logic (`import 'server-only'`) used by routes and actions |
| `lib/auth/` | Identity resolution (`identity.ts`) and the per-user access memo (`access-context.ts`) |
| `lib/types.ts`, `lib/actions/spectra-types.ts` | DB row types; sort columns |
| `lib/flags.ts` | The emission-line flags and the redshift-quality enum |
| `lib/catalog-query/` | The catalog predicate tree and its filter vocabulary |
| `components/filters/` | Filter bar, chips, Advanced Filters modal |
| `components/spectra/plotting-utils.ts` | Spectrum plotting helpers |
| `lib/contexts/` | `useAuth()`, `useTheme()`, `usePreferences()` |
| `workers/download-worker/` | Cloudflare Worker that serves immutable products (`/o/<key>`) |
| `lib/docs/content/`, `lib/updates/content/` | User docs and the Updates feed, as Markdown (`/new-update` writes the latter) |

## Rules

**Copy.** Pages carry as little text as possible: avoid explanatory microcopy,
backend or implementation details (hashes, formats, snapshot semantics), and CLI
hints (those can live under `/admin`). A header gets one short line; sections show
numbers in cards or badges; longer detail goes behind a collapsible or in `/docs`.
Write in American English.

**Reads go through GET routes; server actions are mutations only.** Next
serializes server-action POSTs per client, so a read written as an action queues
behind every other action on the page and can't be aborted or cached. The pattern:
- The route under `app/api/` resolves identity with `getRequestIdentity()` /
  `getRequestPrincipal()`, queries under RLS, and exports its response type.
- It sets `Cache-Control: private, …`, never `public`. Add `Vary: Cookie` if the
  response is browser-cached longer than a session, because sign-out doesn't clear the HTTP cache.
- The client calls it with `fetchJson()` (`lib/fetch-json.ts`) inside a
  `useQuery`. The query key names *what* is fetched, never the viewer; the
  QueryClient is cleared on sign-out.
- Examples: `/api/shutters`, `/api/objects/adjacent`, `/api/filter-options`,
  `/api/metadata/*`, `/api/lists/membership`.

**The database clients are typed.** `createClient()` and `createServiceClient()`
return `SupabaseClient<Database>`; type a helper's client parameter the same way,
never bare `SupabaseClient` or `any`. The typechecker then rejects an unknown
table, RPC or RPC parameter and a read of a field a select did not return;
`npm run db-check` checks what it lets through (the column names given to
filters and sorts, and each select string). Keep a select a single string
literal, or its columns are not checked. An RPC that returns `jsonb` is typed
`Json`: cast it once, where it is called, to the shape the code reads. Don't
widen a value to make a type fit (`?? false`): cast, so the same value is sent.

**A caller's own SQL runs only through `lib/server/sql.ts`**, on a connection of
its own as `campfire_reader`. Never pass it to PostgREST or an RPC: those
sessions hold the JWT secret as a setting, which any SQL can read.

**Auth.**
- Server: resolve identity once per request with `getRequestIdentity()` /
  `getRequestPrincipal()` / `requireAdmin()` from `lib/auth/identity.ts` (the cookie
  session is verified locally against `SUPABASE_JWT_SECRET`; `middleware.ts`
  refreshes it), and `getAccessContext(userId)` for the admin flag and accessible programs.
- `/api/v1` bearer routes use `validateAuth()` / `authenticateApiRequest()` from `lib/api-auth.ts`.
  One that serves live data first calls `refuseNonInternal()` (`live-routes.test.ts`).
- An account may read the releases only (`AccessContext.canReadLive`; `liveAccess`
  from `useAuth()` in the browser). Its menus and pages offer the releases and
  never say that anything is withheld; a live page is a plain 404 (`LiveGate`). What the docs and the Updates feed say
  about the live catalog is marked live (`lib/docs/live.ts`, `live: true` in an
  update) and shown only to who can read it. A link or section of the live
  catalog in a page everyone gets carries `data-live`: it is not seen until the
  answer is known.
- Never call `supabase.auth.getUser()` or read `SUPABASE_SERVICE_ROLE_KEY`
  directly; ESLint rejects both. Use `createServiceClient()` from
  `lib/supabase/service.ts`, and only where the code scopes rows itself.
- Client: `useAuth()`.
- A page belongs to the account it was loaded for (`AuthContext`). What changes
  the account leaves with `window.location`, never the router, or the next page
  shows what the server rendered for the previous one.

**Two hostnames, one portal.** `campfire.hollisakins.com` serves the same
container as `campfire-jwst.org`, because some networks block one domain or the
other. A visitor on an alias must never be sent to the primary host, so every
absolute URL the browser follows goes through `lib/host-aliases.ts`:
- `browserUrl()` in client code;
- `localizeUrl(url, request.headers.get('host'))` in route handlers;
- `urlForRequest()` (`lib/server/request-host.ts`) elsewhere on the server.

Server-to-server URLs and canonical ones (`metadataBase`, citations) stay
primary. Prefer relative links. The alias map is the build-time `NEXT_PUBLIC_HOST_ALIASES`.

**Bulk bytes don't stream through the app.** Sidecar JSON and NIRCam PNG/FITS
are served by the Cloudflare Worker. A route authorizes the read, then mints a
content-addressed URL with `frontUrlFor()` / `frontUrlsFor()`
(`lib/server/cdn-front.ts`), and falls back to streaming when that returns null
(the CDN front isn't configured). The header of `cdn-front.ts` explains the token and cache rules.

**Catalog filters are a predicate tree.** The filter state is `conditions:
TreeNode[]`, carried in the URL as `?q=` JSON and compiled in SQL by
`catalog_tree_sql`. Every server boundary calls `normalizeFilters(filters, root)`.
A new filter dimension is a whitelist entry in the database plus a vocabulary
entry in `lib/catalog-query/vocabulary.ts`, not a new RPC parameter. Read the
headers of `lib/catalog-query/tree.ts` and `vocabulary.ts` before changing anything
in `lib/catalog-query/` or `components/filters/`.

**Every consumer selects through the tree.** The table, inspection queue, map,
CSV exports, prev/next and the `/api/v1` lists get their rows from the tree of
the whole filter state (`lib/server/catalog-query.ts`; the API's query
parameters become tree nodes in `lib/catalog-query/api-params.ts`). Never send
a filter parameter (`p_fields`, `p_gratings`, ...) to a catalog RPC: send the
ids, the scope and searches (`selectionParams`) and the display knobs
(`displayParams`, or `sortParams` for a consumer that shows no measurement
column). Measurement columns (`p_line_columns` / `p_band_columns`) are derived
from the tree with `columnKeys`, never stored separately.

**Plot layouts describe the home view.** Plotly writes user edits into the
objects it is given and only remembers the ranges of its first draw, so the
spectrum plots keep the zoom in React (`components/plot/usePlotView.ts`, applied
by `ResizablePlot`). Don't put `uirevision` on an axis or handle zoom in
`onRelayout`. After changing plot interaction, run `npm run plot-check`
(`prototypes/plot-harness/`: the real components in headless Chrome, synthetic data).

**API pagination is keyset.** `/api/v1/objects` and `/api/v1/spectra/list` return
an opaque cursor (`lib/api-cursor.ts`, fingerprinted against the filter + sort). The
`/api/v1/sync/*` routes reject `offset>0`. Don't add offset paging. Keep RPC
parameters that deployed clients still send until the client floor
(`/api/v1/version`) moves past them, because migrations and the web image don't
land atomically.

**Catalog sources.** The catalog a page reads is its address, never a
parameter (`lib/sources/source.ts`): `/nirspec/...` is the live catalog,
`/releases/<tag>/browse/...` a release (public data, the same for every
account; signed out only while a release's data is served signed out, below),
`/snapshots/<tag>/...` its snapshot (the frozen catalog
of every program, for signed-in members, scoped by the database to the
programs they may read).
- The three share one set of page components. A component never asks which
  kind of source it is on: it takes `useCatalogSource()` /
  `useReadOnly()` / `useCatalogLinks()` / `useSourceAccess()`
  (`lib/sources/client.tsx`), offers a feature by a capability (only the live
  catalog can be edited), and builds links from the source's base.
- A read hook fetches with `useSourceReads().get('/api/<live path>')` and puts
  its `key` in the query key. For a release or snapshot the same path is
  served under `/api/catalog/<kind>/<tag>/`, in the live route's response
  shape. So a read a release page needs is a path in
  `app/api/catalog/[kind]/[tag]/[...path]/route.ts` and a method on the
  adapters, never a branch in a live route.
- `lib/server/sources/` is the only code that reads a release or snapshot:
  through `release_query` / `snapshot_query` and their summaries
  (`reader.ts`), with one adapter per data-model version (`spectroscopy1.ts`
  for a release, `workspace1.ts` for a snapshot) turning the release's own
  tables into the shapes the components take. A new data-model version is a
  new adapter. Nothing reachable from there may read a live catalog table:
  `isolation.test.ts` walks the imports, and `lib/hooks/source-reads.test.tsx`
  holds the hooks to the source's routes.
- **The map** (`app/map/MapView.tsx`) draws one catalog over public imagery.
  `/map` is open to everyone, signed out too, and draws the viewer's catalog,
  chosen by `mapSource()` (`lib/server/newest-release.ts`) and pinned with
  `CatalogSourceProvider`: the live catalog, the newest NIRSpec release, or
  nothing (`overlays` is then false). `/releases/<tag>/browse/map` draws that
  release. Its reads are `/api/map/*` and the release's `map/*`. Link to a
  map with `source.map` / `mapObjectHref`, never `/map`, from a page that has
  a source.
- **What a release can be filtered by is declared once**, in
  `lib/catalog-query/release-columns.ts`: its adapter translates and refuses
  by it, and pages pass filters that arrive from an address or the clipboard
  through `filtersFor(source.capabilities, …)`, which drops what only the live
  catalog has.
- **The same page in another catalog** (the version menu, an outside account
  on a live link) is `lib/sources/same-page.ts` for the address and
  `GET /api/catalog/page` for whether that catalog has the object or program.
- **Parity.** A release or snapshot page offers every read feature its live
  page has (cutouts, slit overlays, previous / next, measurement columns,
  downloads, exports): leave out only what writes, and photometry (a release
  carries none: `capabilities.photometry` hides it). A feature the live page
  gains is added to the adapters in the same change; a gap is a defect, not
  scope. An imaging release's browser is the field page itself
  (`/releases/<tag>/browse/mosaics`), loaded by the server from the release's
  own rows (`lib/server/sources/imaging.ts`).
- Cutouts on a release or snapshot page are asked for by position
  (`/api/tile-thumbnail?field&ra&dec`), which needs no account once the pages
  are public (map tiles are public) and renders public imagery only; never
  name a live catalog row there. A release and
  a snapshot each draw their own shutters (their `shutters` table, frozen with
  the release), never the live overlay.
- A snapshot object's counts, programs and gratings are recomputed from the
  member rows the viewer can read (`workspace1.ts`), as on the live object
  page: the stored aggregates cover every program.

**Data releases.**
- A release is browsed only at its own address (the catalog sources above).
  The live pages and routes read the live tables and take no release: a `dr`
  parameter on a page means nothing, the live `/api/v1` routes refuse it, and
  only the bearer file routes (`storage/presign`, `storage/download`) serve a
  release's files for `dr=<tag>` (`lib/server/bearer-release.ts`).
- Test whether readers can see a release with `releaseReadable()`
  (`lib/dr-releases.ts`), not `state === 'published'`: a retired field release
  stays readable.
- Name a release with `releaseLabel()` / `releaseCiteName()`, never the raw tag.
- The release pages and `/api/dr/*` take a `ReleaseViewer`
  (`lib/server/dr-releases.ts`), never a principal. Under
  `NEXT_PUBLIC_DR_PAGES=public` a signed-out visitor is one, reading as
  `anon`: the database policies decide what they see, never the service
  client.
- **A release's page is public; its data needs an account.** The page (row,
  written page, docs, errata, counts, citation, DOI) shows signed out; the
  data (the browser and object pages, `/api/catalog/release/*`, the tables,
  the bundle, every file, `/api/v1/dr/*`) needs a signed-in account (any
  account reads a release's public data). The one switch is the database's
  `release_data_signed_out()` (false): its anon policies and `release_query`
  read it, and the web reads it through `lib/server/release-data.ts`
  (`releaseDataReadable`, `releaseDataViewer` in `app/releases/gate.ts`,
  `requestReleaseDataViewer`). Never decide it with an env var or a second
  flag; a new release data route asks `releaseDataReadable`. Signed out, a
  page that shows data renders the sign-in prompt and loads nothing; a data
  route answers 401. Guard: `check_release_account_gate.sql`.
- `/api/dr/file/<key>` hands out any key under `public/` with no database
  read of the file. That is safe only because nothing but the byte pass
  writes there (`python/AGENTS.md`); never widen it to another prefix. It
  follows the pages flag (before the pages are public it answers only the
  accounts the pages admit) and then the switch above; it takes a cookie
  session or a bearer credential.
- A release names its files by their public address (`files.url`, on the
  download host). That address is for a person or `curl`: it redirects, and
  the object store sends no CORS header. What the page itself fetches (a
  spectrum's JSON files, the files of a zipped download) is addressed by the
  public key behind it: the delivery front (`publicFrontUrls`) or a signed
  link for the Worker's proxy (`sources/bulk.ts`).
- Show a release's DOIs through `releaseDois()` (`lib/dr-releases.ts`): the
  version DOI is the one cited and linked, the concept DOI is "All versions",
  and a rehearsal DOI (a sandbox deposit, prefix `10.5072`) is labelled and
  never linked, cited or put in structured data.
- Never write "bytes" in public copy about a retired release: "Data is no
  longer available for download."
- A withdrawn release's page is built from `dr_release_notice` alone
  (`getReleaseNotice`, as the viewer), for admins too: never read its row
  for readers or show its counts, files, bundle, browser or JSON-LD. Its
  replacement and a superseded release's successor come from
  `releaseSuccessor()`; errata from `dr_errata` (a withdrawn release's page shows none).
- A spectroscopy release's browse links show only while `public.releases`
  names its sealed schema (`releaseBrowsable`).
- **Published releases stay browsable.** A release freezes data, not the
  site, and old releases are browsed with today's pages. So a page that can be
  browsed under a release branches on the data it is given: a field or table a
  newer release format adds may be absent from an older release, and the page
  then hides that feature for it. Never make a release-browsable page require
  something an already published release lacks.
- A release is the same for every reader. Its tables are built
  once with the release (`python/campfire/dr_ecsv.py`); the web app only
  redirects to them (`/api/dr/table`). Never build, merge or filter a
  release's tables per viewer here.
- The imaging field list (`/imaging`) is always live: an imaging release is
  one field's.

## Generated files

Don't hand-edit these; regenerate them (CI fails on drift):
- `lib/linelist.json`: from `pipeline/.../nirspec/linelist.py` via `scripts/sync_linelist.py`.
- `lib/cube/apcorr.json`: from `pipeline/.../nirspec/ifu/apcorr.py` via `scripts/sync_apcorr.py`.
- `lib/layout-products.json`: from `layout/` via `scripts/sync_layout_products.py`.
- `public/etc/models/`: a verbatim copy of `etc/campfire_etc/models/` via `npm run etc-models`.
- `lib/supabase/database.types.ts`: the database schema as TypeScript, via
  `bash scripts/sync_db_types.sh` after a `supabase db reset`.
- `components/plot/plotly-loadable-ids.json`: hand-maintained, but `npm run budget`
  fails if its ids no longer exist in the build's loadable manifest.

## NIRSpec ETC page

`/nirspec/etc` is unlisted on purpose: don't add it to the navbar. `lib/etc/model.ts`
ports `etc/campfire_etc/model.py`, and `model.test.ts` pins the same reference
numbers as `etc/tests/test_model.py`. The tables and caveats are generated from
the model file, so a new model version needs no prose edits.

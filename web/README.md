# CAMPFIRE Web Portal

Interactive web frontend for browsing, inspecting, and downloading JWST spectroscopic and 
imaging data products. Built with Next.js, Supabase, and Tailwind CSS.
Requires Supabase and object-storage credentials.

## Setup

```bash
npm install
npm run dev     # http://localhost:3000
```

### Environment Variables

Create a `.env.local` file with the following:

```bash
NEXT_PUBLIC_SUPABASE_URL=       # Supabase project URL
NEXT_PUBLIC_SUPABASE_ANON_KEY=  # Supabase anon/public key
SUPABASE_SERVICE_ROLE_KEY=      # Supabase service role key (server-only)
SUPABASE_JWT_SECRET=            # Project JWT secret: verifies session cookies locally, signs deploy-CLI tokens
JWT_SECRET=                     # HS256 secret for campfire-issued API access tokens
SLACK_INVITE_URL=               # optional: where /slack redirects (the Slack invite); unset, /slack is a 404

# Object storage: the data store (OSN; every data product)
S3_OSN_ACCESS_KEY_ID=           # read-only key
S3_OSN_SECRET_ACCESS_KEY=
S3_OSN_BUCKET_NAME=
S3_OSN_ENDPOINT=
S3_OSN_REGION=
S3_OSN_FORCE_PATH_STYLE=true
# S3_OSN_RW_ACCESS_KEY_ID=      # read-write key: only to sign deploy uploads and write snapshots
# S3_OSN_RW_SECRET_ACCESS_KEY=
```

The map **tiles** bucket is separate, on Cloudflare R2 (for the CDN edge cache):
`S3_TILES_*` (alias `R2_TILES_*`), listed in `.env.example`.

### Local stack

To run the portal against a local database and bucket instead of production
(the seed, plus anything you deploy with `campfire deploy` in local mode):

```bash
python scripts/localdev/localdev.py up      # from the repo root; writes web/.env.development.local
npm run dev
```

See `scripts/localdev/README.md`.

## Features

- **Spectra catalog** — Filterable, sortable table of spectroscopic objects with server-side pagination
- **Spectrum viewer** — Interactive 1D/2D spectrum display with emission line overlays
- **Inspection mode** — Keyboard-driven workflow for rapid redshift quality assessment
- **NIRCam imaging** — FitsGL map of the deep field mosaics, rendered in the browser from FITS tiles
- **Cone search** — Coordinate-based spatial queries (decimal degrees or HMS/DMS)
- **Bulk download** — Batch FITS file downloads via presigned URLs
- **Auth + access control** — Supabase Auth with program-level access codes for proprietary data
- **Admin panel** — User management, invite system, activity tracking

## Project Structure

```
app/                    # Next.js App Router pages and API routes
components/             # React components
  ├── spectra/          #   Spectrum viewer, table, filters
  │   └── inspection/   #   Inspection mode components
  ├── nircam/           #   NIRCam tile viewer
  └── ui/               #   Shared UI primitives
lib/                    # Core logic
  ├── actions/          #   Server actions (data fetching)
  ├── contexts/         #   React contexts (auth, theme, preferences)
  ├── hooks/            #   Custom React hooks
  ├── supabase/         #   Supabase client setup (browser + server)
  ├── auth/             #   Authentication helpers
  ├── utils/            #   Coordinate parsing, URL params, WCS, tile compositing
  ├── email/            #   Email templates (Resend)
  ├── docs/             #   Documentation content (MDX)
  ├── providers/        #   React context providers
  ├── flags.ts          #   Bitmask flag definitions
  ├── types.ts          #   TypeScript type definitions
  └── r2.ts             #   Presigned data downloads
workers/                # Cloudflare Workers (tile serving, batch downloads)
```

## Build

```bash
npm run build           # Production build (catches TS/ESLint errors)
npm run lint            # ESLint only
```

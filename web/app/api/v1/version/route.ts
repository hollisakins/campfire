import { NextResponse } from 'next/server';

/**
 * GET /api/v1/version
 *
 * Returns the minimum recommended Python client version.
 * No authentication required. Heavily cached.
 *
 * `latest` is written by `scripts/release-pr.sh --client X.Y.Z` (with
 * python/campfire/_version.py); don't bump it in a PR. Client history is in
 * python/CHANGELOG.md.
 * Bump `minimum` in the PR that breaks older clients (e.g., API changes), to
 * the version the release will give that change.
 *
 * 0.5.0 (perf T2-F, #511): the /api/v1/sync/* endpoints refuse offset
 * pagination, so every client that predates the keyset sync walk (#103) is
 * below the floor (SYNC_CLIENT_FLOOR in lib/api-sync-pagination.ts, which
 * those endpoints enforce).
 *
 * 0.6.0 (latest only): a first-time sync bootstraps from the nightly
 * catalog snapshot (/api/v1/sync/snapshot) instead of walking every stream.
 * Older clients still walk live, so the floor stays.
 *
 * 0.6.1: /sync/lines pages at 250 rows (line-fit rows are ~11 KB of JSON; a
 * 5000-row page timed out at Cloudflare). A server-side cap cannot protect
 * older clients -- they stop paging at the first short page -- so upgrading
 * is the fix for a `sync --full` that fails on line fits.
 *
 * 0.7.0 (latest only, P5): data releases on the client -- `campfire pull
 * --dr`, `Campfire(dr=)`, `identify`, `cite`, `provenance`, the sync tail's
 * release and access notices (read from /auth/whoami). Older clients lose
 * nothing they had (decision D-P5-1: no floor bump).
 * 0.8.0 (latest only): `campfire pull` / `push` take a modality first
 * (`spec` / `im`) with `--products`, `--instrument` and `--tile`; the old flag
 * syntax is answered with the new command. CLI only: no API change, no floor bump.
 * 1.0.0 (floor): the imaging tables are `exposures` and `mosaics`, with an
 * instrument in their row identity, and a field deployment records its
 * instrument. A client from before cannot deploy a field or sync review
 * state (it names the old tables), so the floor moves with the rename. The
 * sync endpoints themselves did not change: SYNC_CLIENT_FLOOR stays 0.5.0.
 */
export async function GET() {
  const response = NextResponse.json({
    latest: '0.8.0',
    minimum: '1.0.0',
  });

  // Cache for 1 hour — version changes are infrequent
  response.headers.set('Cache-Control', 'public, max-age=3600, stale-while-revalidate=600');

  return response;
}

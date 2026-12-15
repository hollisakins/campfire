import { NextResponse } from 'next/server';
import { ENFORCED_CLIENT_FLOOR } from '@/lib/api-client-floor';
import { createServiceClient } from '@/lib/supabase/service';

/**
 * GET /api/v1/version
 *
 * Returns the latest and minimum recommended Python client versions, the
 * enforced floor, and the catalog model the live database serves.
 * No authentication required, and never refused for an old client.
 *
 * `enforced_minimum` (ENFORCED_CLIENT_FLOOR, lib/api-client-floor.ts): every
 * other /api/v1 route answers a Python client below it with 426.
 * `catalog_model` ({ major, minor }, from `catalog_model_version()`): the
 * version of the catalog tables; major 0 is the tables as they were before
 * the primary data model. It is omitted when the database cannot be read.
 * Cached for 5 minutes, not longer: the model version changes with a
 * migration, and clients must learn it promptly.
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
 * 2.0.0 (floor): the catalog's renamed keys (`<thing>_id` is the integer key,
 * `<thing>_name` the name) and the bundle format of the primary data model. A
 * 1.x client reads names where keys now are and corrupts its mirror, so the
 * enforced floor moves too, in the release commit (`release-pr.sh --client
 * 2.0.0 --enforce-floor`): before it the branch's own client reports 1.0.0.
 */

// Read the database on each request. Without this the route is rendered once
// at build time, where there is no database, and would never report the model.
export const dynamic = 'force-dynamic';
export async function GET() {
  const catalogModel = await readCatalogModel();
  const response = NextResponse.json({
    latest: '1.0.0',
    minimum: '2.0.0',
    enforced_minimum: ENFORCED_CLIENT_FLOOR,
    ...(catalogModel ? { catalog_model: catalogModel } : {}),
  });

  response.headers.set('Cache-Control', 'public, max-age=300, stale-while-revalidate=60');

  return response;
}

interface CatalogModel {
  major: number;
  minor: number;
}

async function readCatalogModel(): Promise<CatalogModel | null> {
  try {
    const { data, error } = await createServiceClient().rpc('catalog_model_version');
    const row = data?.[0];
    if (error || !row || !Number.isInteger(row.major) || !Number.isInteger(row.minor)) return null;
    return { major: row.major, minor: row.minor };
  } catch {
    return null;
  }
}

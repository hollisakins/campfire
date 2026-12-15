/**
 * Legacy OFFSET retirement for the /api/v1/sync/* catalog endpoints (perf
 * T2-F, #511, decision D-F).
 *
 * The four sync RPCs have been keyset-only (`after=`) on the client side since
 * #103 (July 2026), but the server kept honouring `offset=` for clients that
 * predate it — behind a 120 s statement_timeout exemption, because a deep
 * OFFSET page re-reads everything before it. That path is closed here: a
 * request that still asks for a positional page is answered with 400 and an
 * upgrade pointer instead of a silently wrong first page. (The RPCs briefly
 * lost the 120 s statement_timeout too, but it was never only an OFFSET
 * relic: every stream's first page runs catalog-wide COUNTs, the client
 * fires all five first pages at once, and service_role inherits
 * authenticator's 8 s default — syncs died on /sync/spectra. It is back; see
 * get_objects_for_sync in supabase/schemas/functions.sql.) `p_offset` stayed on the RPC signatures for one
 * release (the previous route build sent it on every call, and the migration
 * and the Vercel deploy land independently on merge) and was dropped once no
 * deployed route could send it. `offset=0` (what an old client sends for page one) is harmless
 * and ignored, so the failure lands on page two with a clear message rather
 * than on the very first call.
 */
import { NextResponse } from 'next/server';
import { ENFORCED_CLIENT_FLOOR } from '@/lib/api-client-floor';

/**
 * Minimum Python client release whose sync walk is keyset-only. It is the
 * enforced floor itself (lib/api-client-floor.ts), so the two cannot drift.
 */
export const SYNC_CLIENT_FLOOR = ENFORCED_CLIENT_FLOOR;

export function rejectLegacyOffset(searchParams: URLSearchParams): NextResponse | null {
  const raw = searchParams.get('offset');
  if (raw === null) return null;
  const offset = parseInt(raw, 10);
  if (!Number.isFinite(offset) || offset <= 0) return null;
  if (searchParams.get('after')) return null; // keyset client that also echoed offset
  return NextResponse.json(
    {
      error: 'offset pagination is no longer supported on /api/v1/sync/*',
      details:
        `Page with after=<last row's cursor> instead. The campfire Python client does this ` +
        `automatically from v${SYNC_CLIENT_FLOOR}: upgrade with "git pull && python3 install.py" ` +
        `(repo checkout) or "pip install -U campfire-jwst".`,
      minimum_client_version: SYNC_CLIENT_FLOOR,
    },
    { status: 400, headers: { 'X-Campfire-Minimum-Client': SYNC_CLIENT_FLOOR } },
  );
}

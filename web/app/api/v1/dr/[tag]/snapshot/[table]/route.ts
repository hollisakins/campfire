import { NextRequest, NextResponse } from 'next/server';
import { authenticateApiRequest } from '@/lib/api-auth';
import { parseDrTag } from '@/lib/dr/tag';
import { callerClient } from '@/lib/server/caller-client';
import { rejectReleaseParam } from '@/lib/server/bearer-release';

/**
 * GET /api/v1/dr/<tag>/snapshot/<table>?q=<tree>&after=<cursor>&limit=<n>
 * (bearer; `campfire pull spec --dr`, the member's part of a release)
 *
 * One keyset page of one table of the release's snapshot, through
 * `snapshot_query` run as the caller: the snapshot's row rules decide which
 * rows come back, the same rows the snapshot browser shows this account.
 * `q` is a predicate tree over the table (JSON), `after` the `next` of the
 * previous page (JSON). Rows come in key order. A snapshot needs an account:
 * no credential is a 401. 404 when the release has no sealed snapshot or is
 * not published; 400 for a table, column or tree the snapshot does not allow.
 *
 * Response: { rows: [...], next: <cursor> | null }
 */

/** The tables of a snapshot (`dr_snapshot_build`). */
const TABLES = new Set([
  'objects', 'targets', 'spectra', 'line_fits', 'lines', 'catalog_matches', 'photometry',
  'manifest', 'programs', 'observations', 'shutters',
]);
const MAX_LIMIT = 1000;

function json(text: string | null): { ok: true; value: unknown } | { ok: false } {
  if (text === null || text === '') return { ok: true, value: null };
  try {
    return { ok: true, value: JSON.parse(text) };
  } catch {
    return { ok: false };
  }
}

export async function GET(request: NextRequest, context: { params: Promise<{ tag: string; table: string }> }) {
  const q = request.nextUrl.searchParams;
  const dr400 = rejectReleaseParam(q);
  if (dr400) return dr400;
  const noStore = { 'Cache-Control': 'private, no-store' };
  const fail = (status: number, error: string, code?: string) =>
    NextResponse.json(code ? { error, code } : { error }, { status, headers: noStore });
  const notFound = () => fail(404, 'No proprietary data found for this release', 'not_found');

  const principal = await authenticateApiRequest(request);
  if (!principal) return fail(401, 'Invalid or missing authentication');
  const params = await context.params;
  const tag = parseDrTag(params.tag);
  if (!tag) return notFound();
  if (!TABLES.has(params.table)) return fail(400, `Unknown table: ${params.table}`);
  const tree = json(q.get('q'));
  const after = json(q.get('after'));
  if (!tree.ok || !after.ok) return fail(400, 'The q and after parameters must be valid JSON');
  const limit = q.has('limit') ? Number(q.get('limit')) : MAX_LIMIT;
  if (!Number.isInteger(limit) || limit < 1 || limit > MAX_LIMIT) {
    return fail(400, `limit must be an integer between 1 and ${MAX_LIMIT}`);
  }

  try {
    const supabase = await callerClient(principal.userId);
    const { data, error } = await supabase.rpc('snapshot_query', {
      p_tag: tag, p_table: params.table, p_tree: tree.value as never, p_sort: undefined, p_direction: 'asc',
      p_limit: limit, p_after: after.value as never, p_count: false, p_offset: 0,
    });
    if (error) {
      if (error.code === '22023') return fail(400, error.message);
      throw new Error(error.message);
    }
    if (data == null) return notFound();
    const page = data as { rows?: unknown[]; next?: unknown };
    return NextResponse.json({ rows: page.rows ?? [], next: page.next ?? null }, { headers: noStore });
  } catch (error) {
    console.error(`Error in GET /api/v1/dr/${tag}/snapshot/${params.table}:`, error);
    return fail(500, 'Internal server error');
  }
}

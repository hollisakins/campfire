import { NextRequest } from 'next/server';
import { getRequestPrincipal } from '@/lib/auth/identity';
import { parseFiltersFromURL, parseSortingFromURL } from '@/lib/utils/url-params';
import { normalizeFilters } from '@/lib/catalog-query/legacy';
import { resolveSelection } from '@/lib/server/catalog-query';
import { sortParams } from '@/lib/catalog-query/selection';
import type { Database } from '@/lib/supabase/database.types';

export interface AdjacentObjectsResponse {
  prev: string | null;
  next: string | null;
  /** 1-based position in the filtered, sorted catalog; 0 when unknown. */
  currentIndex: number;
  total: number;
}

const EMPTY: AdjacentObjectsResponse = { prev: null, next: null, currentIndex: 0, total: 0 };
const NO_STORE = { 'Cache-Control': 'private, no-store' };

/**
 * GET /api/objects/adjacent?object_name=<object_name>&<list filter + sort params>
 *
 * Prev/next object names and position for the object page's navigation arrows.
 * The filter and sort parameters are the list page's own URL parameters
 * (lib/utils/url-params.ts) — the object page forwards them verbatim — so
 * the arrows walk exactly the sequence the table showed. The client consults
 * its sessionStorage navigation cache first and only calls this on a miss or
 * at a page boundary.
 *
 * A GET route rather than a server action (perf T2-C, #506): as an action
 * this queued behind the page's other actions and could not be aborted when
 * the user moved on. Backed by get_adjacent_objects, which runs under the
 * caller's RLS session, selecting with the table's tree (resolveSelection).
 */
export async function GET(request: NextRequest) {
  const principal = await getRequestPrincipal();
  if (!principal) return Response.json({ error: 'Unauthorized' }, { status: 401 });

  const sp = request.nextUrl.searchParams;
  // `id` is the parameter's old name (it always took the name)
  const objectName = sp.get('object_name') || sp.get('id');
  if (!objectName) return Response.json({ error: 'Missing object_name' }, { status: 400 });

  const slugs = principal.access.accessibleSlugs;
  if (slugs.length === 0) return Response.json(EMPTY, { headers: NO_STORE });

  const filters = normalizeFilters(parseFiltersFromURL(sp, 'objects'), 'objects');
  const { sortColumn, sortDirection } = parseSortingFromURL(sp, 'objects');

  try {
    const selection = await resolveSelection(principal.supabase, 'objects', filters, slugs, principal.user.id);
    if (selection.error) return Response.json({ error: selection.error }, { status: 400 });
    const { data, error } = await principal.supabase.rpc('get_adjacent_objects', {
      p_current_object_name: objectName,
      ...selection.params,
      ...sortParams(filters, 'objects', sortColumn),
      p_sort_column: sortColumn,
      p_sort_direction: sortDirection,
      p_object_ids: selection.ids,
    } as Database['public']['Functions']['get_adjacent_objects']['Args']);
    if (error) {
      console.error('adjacent objects error:', error);
      return Response.json({ error: error.message }, { status: 500 });
    }
    const row = data?.[0];
    const body: AdjacentObjectsResponse = row
      ? {
          prev: row.prev_object_name || null,
          next: row.next_object_name || null,
          currentIndex: Number(row.current_index) || 0,
          total: Number(row.total_count) || 0,
        }
      : EMPTY;
    return Response.json(body, { headers: NO_STORE });
  } catch (err) {
    console.error('adjacent objects error:', err);
    return Response.json({ error: 'Failed to load navigation' }, { status: 500 });
  }
}

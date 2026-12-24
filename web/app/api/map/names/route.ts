import { NextRequest } from 'next/server';
import { getRequestPrincipal } from '@/lib/auth/identity';
import { normalizeFilters } from '@/lib/catalog-query/legacy';
import type { MapNamesResponse } from '@/lib/map-reads';
import { resolveSelection } from '@/lib/server/catalog-query';
import { paginateRpc } from '@/lib/supabase/paginate';
import { parseFiltersFromURL } from '@/lib/utils/url-params';

const NO_STORE = { 'Cache-Control': 'private, no-store' };

/**
 * GET /api/map/names?<the list page's own filter parameters>
 *
 * The names of the objects a filter state selects, for filtering the map's
 * markers. The programs are the caller's (accessible_program_slugs(), through
 * the access context), and the read runs under their RLS session.
 */
export async function GET(request: NextRequest) {
  const principal = await getRequestPrincipal();
  if (!principal) return Response.json({ error: 'Unauthorized' }, { status: 401 });
  const { user, supabase, access } = principal;
  const answer = (body: MapNamesResponse) => Response.json(body, { headers: NO_STORE });
  if (access.accessibleSlugs.length === 0) return answer({ objectIds: [] });

  const filters = normalizeFilters(parseFiltersFromURL(request.nextUrl.searchParams), 'objects');
  const selection = await resolveSelection(supabase, 'objects', filters, access.accessibleSlugs, user.id);
  if (selection.error) return answer({ objectIds: [], error: selection.error });

  const { data, error } = await paginateRpc<{ object_name: string }>(
    supabase, 'get_filtered_object_ids', { ...selection.params, p_object_ids: selection.ids },
  );
  if (error) {
    console.error('map names error:', error);
    return Response.json({ error: 'Failed to filter the objects' }, { status: 500 });
  }
  return answer({ objectIds: data.map((row) => row.object_name) });
}

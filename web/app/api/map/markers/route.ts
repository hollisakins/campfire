import { NextRequest } from 'next/server';
import { getRequestIdentity } from '@/lib/auth/identity';
import { paginateRpcKeyset } from '@/lib/supabase/paginate';
import type { MapObjectMarker } from '@/lib/actions/map';
import type { MapMarkersResponse } from '@/lib/map-reads';

/**
 * GET /api/map/markers?field=<field>
 *
 * Every object of a field with its member target names (the bridge from a
 * filtered object to its shutters), under the caller's RLS session.
 * Keyset-paged inside get_field_object_markers on object_name, so each page
 * is one bounded scan (perf T1-6, #502). Not cached: an inspection changes a
 * marker's color.
 */
export async function GET(request: NextRequest) {
  const { user, supabase } = await getRequestIdentity();
  if (!user) return Response.json({ error: 'Unauthorized' }, { status: 401 });
  const field = request.nextUrl.searchParams.get('field');
  if (!field) return Response.json({ error: 'field is required' }, { status: 400 });

  const { data, error } = await paginateRpcKeyset<MapObjectMarker>(
    supabase, 'get_field_object_markers', { p_field: field },
    { cursorParam: 'p_cursor', getCursor: (row) => row.object_name },
  );
  if (error) {
    console.error('map markers error:', error);
    return Response.json({ error: 'Failed to load the objects' }, { status: 500 });
  }
  const body: MapMarkersResponse = { markers: data };
  return Response.json(body, { headers: { 'Cache-Control': 'private, no-store' } });
}

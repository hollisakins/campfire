import { NextRequest } from 'next/server';
import { getRequestIdentity } from '@/lib/auth/identity';
import { paginateRpcKeyset } from '@/lib/supabase/paginate';
import type { Shutter } from '@/lib/actions/map';
import { BAD_BOX, parseBox, type MapShuttersResponse } from '@/lib/map-reads';

/**
 * GET /api/map/shutters?field=<field>[&box=<ra_min>,<ra_max>,<dec_min>,<dec_max>]
 *
 * A field's shutters, optionally only those in a box so the map pulls what
 * its view shows; under the caller's RLS session. Keyset-paged inside
 * get_field_shutters on the shutter id (perf T1-6, #502).
 */
export async function GET(request: NextRequest) {
  const { user, supabase } = await getRequestIdentity();
  if (!user) return Response.json({ error: 'Unauthorized' }, { status: 401 });
  const field = request.nextUrl.searchParams.get('field');
  if (!field) return Response.json({ error: 'field is required' }, { status: 400 });
  const box = parseBox(request.nextUrl.searchParams.get('box'));
  if (box === undefined) return Response.json({ error: BAD_BOX }, { status: 400 });

  const { data, error } = await paginateRpcKeyset<Shutter>(
    supabase, 'get_field_shutters', {
      p_field: field,
      p_ra_min: box?.raMin ?? null,
      p_ra_max: box?.raMax ?? null,
      p_dec_min: box?.decMin ?? null,
      p_dec_max: box?.decMax ?? null,
    },
    { cursorParam: 'p_cursor', getCursor: (row) => row.shutter_id },
  );
  if (error) {
    console.error('map shutters error:', error);
    return Response.json({ error: 'Failed to load the shutters' }, { status: 500 });
  }
  const body: MapShuttersResponse = { shutters: data };
  return Response.json(body, { headers: { 'Cache-Control': 'private, no-store' } });
}

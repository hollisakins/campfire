import { NextRequest } from 'next/server';
import { getRequestPrincipal } from '@/lib/auth/identity';
import { MAX_CATALOG_ROWS, MAX_MATCH_RADIUS_ARCSEC, type PositionMatch } from '@/lib/catalog-match';

export interface ObjectMatchRequest {
  ra: number[];
  dec: number[];
  /** Arcseconds. */
  radius: number;
  /** object_lists.id: which matches are on this list already. */
  list?: number;
}

export interface ObjectMatchResponse {
  matches: PositionMatch[];
}

const numbersWithin = (value: unknown, min: number, max: number): value is number[] =>
  Array.isArray(value) && value.every((v) => typeof v === 'number' && v >= min && v <= max);

/**
 * POST /api/objects/match  { ra: [...], dec: [...], radius, list? }
 *
 * The visible objects within `radius` arcseconds of each position, for tagging
 * the matches of a catalog (components/lists/AddFromCatalogDialog.tsx). A read
 * that is a POST because the positions do not fit in a URL. They are not
 * stored. RLS gates the rows; see match_objects_to_positions.
 */
export async function POST(request: NextRequest) {
  const principal = await getRequestPrincipal();
  if (!principal) return Response.json({ error: 'Unauthorized' }, { status: 401 });

  const body = (await request.json().catch(() => null)) as Partial<ObjectMatchRequest> | null;
  const { ra, dec, radius, list } = body ?? {};
  if (
    !numbersWithin(ra, 0, 360) || !numbersWithin(dec, -90, 90) ||
    ra.length === 0 || ra.length !== dec.length || ra.length > MAX_CATALOG_ROWS ||
    typeof radius !== 'number' || !(radius > 0 && radius <= MAX_MATCH_RADIUS_ARCSEC) ||
    (list !== undefined && !Number.isInteger(list))
  ) {
    return Response.json({ error: 'Invalid parameters' }, { status: 400 });
  }

  const { data, error } = await principal.supabase.rpc('match_objects_to_positions', {
    p_ra: ra,
    p_dec: dec,
    p_radius_arcsec: radius,
    p_program_slugs: principal.access.accessibleSlugs,
    p_list_id: list,
  });
  if (error) {
    console.error('objects match error:', error);
    return Response.json({ error: 'Failed to match the catalog' }, { status: 500 });
  }
  const response: ObjectMatchResponse = { matches: (data ?? []) as unknown as PositionMatch[] };
  return Response.json(response, { headers: { 'Cache-Control': 'private, no-store' } });
}

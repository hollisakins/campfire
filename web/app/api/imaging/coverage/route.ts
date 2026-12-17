import { NextRequest, NextResponse } from 'next/server';
import { getRequestIdentity } from '@/lib/auth/identity';

const NAME = /^[a-z0-9][a-z0-9_-]{0,63}$/;

export interface FieldCoverageOverlays {
  /** `fields.footprints`: per instrument, the outline of its coverage. */
  footprints: unknown;
  /** `fields.regions`: the field's named regions. */
  regions: unknown;
}

/**
 * GET /api/imaging/coverage?field=<field>
 *
 * What the coverage panel of a live field's page draws over an exposure map:
 * each instrument's footprint and the field's named regions, as the fields
 * row holds them (read as the caller; lib/expmap-depth.ts checks their
 * shape). Empty for a field the caller cannot see. A release's page gets its
 * frozen copy with the rest of the release (lib/server/sources/imaging.ts).
 */
export async function GET(request: NextRequest) {
  const { user, supabase } = await getRequestIdentity();
  if (!user) return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });
  const field = request.nextUrl.searchParams.get('field') ?? '';
  if (!NAME.test(field)) return NextResponse.json({ error: 'Invalid field' }, { status: 400 });

  const { data, error } = await supabase.from('fields').select('footprints, regions').eq('field', field).maybeSingle();
  if (error) {
    console.error('field coverage overlays:', error);
    return NextResponse.json({ error: 'Failed to read the field' }, { status: 500 });
  }
  const body: FieldCoverageOverlays = { footprints: data?.footprints ?? {}, regions: data?.regions ?? [] };
  return NextResponse.json(body, { headers: { 'Cache-Control': 'private, max-age=60', Vary: 'Cookie' } });
}

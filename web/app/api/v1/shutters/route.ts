import { NextRequest, NextResponse } from 'next/server';
import { rejectReleaseParam } from '@/lib/server/bearer-release';
import { createServiceClient } from '@/lib/supabase/service';
import { validateAuth, refuseNonInternal } from '@/lib/api-auth';
import { getAccessiblePrograms, isAdminUser } from '@/lib/api-helpers';
import {
  SHUTTER_WIDTH_ARCSEC,
  SHUTTER_HEIGHT_ARCSEC,
} from '@/lib/utils/shutter-overlay';

/**
 * GET /api/v1/shutters?object_name=<name>&fov=<arcsec>
 *
 * Returns nearby NIRSpec shutter geometry as JSON for client-side rendering.
 * Looks up the object's position and field, then queries for nearby shutters.
 *
 * Query parameters:
 * - object_name (required): the object's name (objects.object_name). The old
 *   parameter name `object_id` is accepted, and always read as the name.
 * - fov (optional, default 5): Search radius in arcseconds, clamped to 1–30
 */
export async function GET(request: NextRequest) {
  // Live-only by contract (P6c-2): a `dr` parameter is refused, not ignored.
  const dr400 = rejectReleaseParam(request.nextUrl.searchParams);
  if (dr400) return dr400;
  const refused = await refuseNonInternal(request);
  if (refused) return refused;
  const userId = await validateAuth(request);

  if (!userId) {
    return NextResponse.json(
      { error: 'Invalid or missing API key' },
      { status: 401 }
    );
  }

  try {
    const supabase = createServiceClient();

    // Access control
    const accessibleProgramSlugs = await getAccessiblePrograms(userId);
    if (accessibleProgramSlugs.length === 0) {
      return NextResponse.json(
        { error: 'No accessible programs' },
        { status: 403 }
      );
    }

    const params = request.nextUrl.searchParams;
    // `object_id` is the parameter's old name (it always took the name).
    const objectName = params.get('object_name') || params.get('object_id');

    if (!objectName) {
      return NextResponse.json(
        { error: 'Missing required parameter: object_name' },
        { status: 400 }
      );
    }

    const parsedFov = parseFloat(params.get('fov') || '5');
    if (!Number.isFinite(parsedFov)) {
      return NextResponse.json(
        { error: 'Invalid parameter: fov must be a finite number' },
        { status: 400 }
      );
    }
    const radiusArcsec = Math.min(30, Math.max(1, parsedFov));

    // Look up object. Service-role read bypasses RLS, so gate object existence
    // on has_published_spectrum unless admin — an unpublished object must not be
    // confirmable via its shutter geometry. No-op in B1.
    const isAdmin = await isAdminUser(userId);
    let objQuery = supabase
      .from('objects')
      .select('ra, dec, field, programs')
      .eq('object_name', objectName);
    if (!isAdmin) {
      objQuery = objQuery.eq('has_published_spectrum', true);
    }
    const { data: obj, error: objErr } = await objQuery.single();

    if (objErr || !obj) {
      return NextResponse.json(
        { error: 'Object not found' },
        { status: 404 }
      );
    }

    const objectPrograms: string[] = obj.programs ?? [];
    if (!objectPrograms.some(p => accessibleProgramSlugs.includes(p))) {
      return NextResponse.json(
        { error: 'Access denied to this object' },
        { status: 403 }
      );
    }

    // Fetch nearby shutters
    const { data: shutterData, error: shutterErr } = await supabase.rpc('get_nearby_shutters', {
      p_ra: obj.ra,
      p_dec: obj.dec,
      p_radius_arcsec: radiusArcsec,
      p_field: obj.field,
    });

    if (shutterErr) {
      console.error('Error fetching shutters:', shutterErr);
      return NextResponse.json(
        { error: 'Failed to fetch shutter data' },
        { status: 500 }
      );
    }

    return NextResponse.json({
      shutters: shutterData || [],
      meta: {
        shutter_width_arcsec: SHUTTER_WIDTH_ARCSEC,
        shutter_height_arcsec: SHUTTER_HEIGHT_ARCSEC,
        center_ra: obj.ra,
        center_dec: obj.dec,
        radius_arcsec: radiusArcsec,
        field: obj.field,
      },
    });
  } catch (error) {
    console.error('Error in API /v1/shutters:', error);
    return NextResponse.json(
      { error: 'Internal server error' },
      { status: 500 }
    );
  }
}

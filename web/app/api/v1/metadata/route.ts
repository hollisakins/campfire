import { NextRequest, NextResponse } from 'next/server';
import { createServiceClient } from '@/lib/supabase/service';
import { authenticateApiRequest, refuseNonInternal } from '@/lib/api-auth';
import { rejectReleaseParam } from '@/lib/server/bearer-release';
import { getAccessiblePrograms } from '@/lib/api-helpers';

/**
 * GET /api/v1/metadata
 *
 * Returns available filter options for the authenticated user.
 * Includes programs, fields, gratings, and observations the user has access to.
 *
 * Response:
 * {
 *   programs: [{ program_slug, program_name, pi_name, is_public }],
 *   fields: ["COSMOS", "UDS", ...],
 *   gratings: ["PRISM", "G395M", ...],
 *   observations: ["ember_uds_p4", ...]
 * }
 */
export async function GET(request: NextRequest) {
  // Live-only by contract: a `dr` parameter is refused, not ignored.
  const dr400 = rejectReleaseParam(request.nextUrl.searchParams);
  if (dr400) return dr400;
  const refused = await refuseNonInternal(request);
  if (refused) return refused;
  // Validate authentication (API key or JWT)
  const principal = await authenticateApiRequest(request);
  const userId = principal?.userId ?? null;

  if (!userId) {
    return NextResponse.json(
      { error: 'Invalid or missing authentication' },
      { status: 401 }
    );
  }

  try {
    // Create Supabase client with service role
    const supabase = createServiceClient();

    // Get accessible programs for this user
    const accessibleProgramSlugs = await getAccessiblePrograms(userId);

    if (accessibleProgramSlugs.length === 0) {
      return NextResponse.json({
        programs: [],
        fields: [],
        gratings: [],
        observations: [],
      });
    }

    // Fetch programs with full metadata
    // Retired programs (renamed or removed) are skipped.
    const { data: programs, error: programsError } = await supabase
      .from('programs')
      .select('program_slug, program_name, pi_name, is_public')
      .in('program_slug', accessibleProgramSlugs)
      .is('retired_at', null)
      .order('program_slug');

    if (programsError) {
      console.error('Error fetching programs:', programsError);
      return NextResponse.json(
        { error: 'Failed to fetch programs' },
        { status: 500 }
      );
    }

    // Fields, observations and gratings from the materialized view, its
    // observations cut to this user's programs (get_filter_options).
    const { data: filterData, error: filterError } = await supabase
      .rpc('get_filter_options', { p_program_slugs: accessibleProgramSlugs })
      .single();

    if (filterError) {
      console.error('Error fetching filter options:', filterError);
      // Continue with empty arrays if materialized view fails
    }

    const response = NextResponse.json({
      programs: programs || [],
      fields: filterData?.fields || [],
      gratings: filterData?.gratings || [],
      observations: filterData?.observations || [],
    });

    // Cache for 5 minutes - filter options only change on data deployments
    // Per-user (accessible programs) and bearer-authenticated: never shared (#497).
    response.headers.set('Cache-Control', 'private, max-age=300, stale-while-revalidate=60');

    return response;
  } catch (error) {
    console.error('Error in API /v1/metadata:', error);
    return NextResponse.json(
      { error: 'Internal server error' },
      { status: 500 }
    );
  }
}

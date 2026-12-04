import { NextRequest, NextResponse } from 'next/server';
import { createServiceClient } from '@/lib/supabase/service';
import { authenticateApiRequest } from '@/lib/api-auth';
import { assertBearerReleaseAccess } from '@/lib/server/bearer-release';
import { getAccessiblePrograms } from '@/lib/api-helpers';

/**
 * GET /api/v1/metadata
 *
 * Returns available filter options for the authenticated user.
 * Includes programs, fields, gratings, and observations the user has access to.
 *
 * Response:
 * {
 *   programs: [{ slug, program_name, pi_name, is_public }],
 *   fields: ["COSMOS", "UDS", ...],
 *   gratings: ["PRISM", "G395M", ...],
 *   observations: ["ember_uds_p4", ...]
 * }
 */
export async function GET(request: NextRequest) {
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
    // `dr=<tag>`: browse a data release (P6c-2), gated against the caller's
    // own visibility before the header is forwarded.
    const release = await assertBearerReleaseAccess(request, principal!);
    if (release.response) return release.response;
    const supabase = createServiceClient({ dr: release.tag });

    // Get accessible programs for this user; under a release, only those the
    // release holds spectra of (`programs` has no frozen counterpart, P6c-2).
    let accessibleProgramSlugs = await getAccessiblePrograms(userId);
    if (release.tag) {
      const { data: held, error: heldError } = await supabase.rpc('cat_program_slugs');
      if (heldError) {
        console.error('Error fetching release programs:', heldError);
        return NextResponse.json({ error: 'Failed to fetch programs' }, { status: 500 });
      }
      const inRelease = new Set<string>((held as string[] | null) ?? []);
      accessibleProgramSlugs = accessibleProgramSlugs.filter((s) => inRelease.has(s));
    }

    if (accessibleProgramSlugs.length === 0) {
      return NextResponse.json({
        programs: [],
        fields: [],
        gratings: [],
        observations: [],
      });
    }

    // Fetch programs with full metadata
    // Live: skip retired programs (renamed or removed). A release keeps them,
    // since its frozen rows still carry the old slug.
    let programsQuery = supabase
      .from('programs')
      .select('slug, program_name, pi_name, is_public')
      .in('slug', accessibleProgramSlugs);
    if (!release.tag) programsQuery = programsQuery.is('retired_at', null);
    const { data: programs, error: programsError } = await programsQuery.order('slug');

    if (programsError) {
      console.error('Error fetching programs:', programsError);
      return NextResponse.json(
        { error: 'Failed to fetch programs' },
        { status: 500 }
      );
    }

    // Fetch fields, observations, and gratings from materialized view
    // This is much more efficient than querying the spectra table directly
    const { data: filterData, error: filterError } = await supabase
      .from('cat_filter_options')
      .select('fields, observations, gratings')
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

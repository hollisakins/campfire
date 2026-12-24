import { NextRequest, NextResponse } from 'next/server';
import { createServiceClient } from '@/lib/supabase/service';
import { authenticateApiRequest, refuseNonInternal } from '@/lib/api-auth';
import { rejectReleaseParam } from '@/lib/server/bearer-release';
import { getAccessiblePrograms, isAdminUser } from '@/lib/api-helpers';
import { streamSidecar } from '@/lib/server/sidecar-stream';
import { deriveSibling } from '@/lib/layout';

// Non-finite values in the deploy-side FITS arrays are serialized as JSON
// null (see python/campfire/deploy/generate.py); scalars are null when the
// chi2 grid has no finite minimum. Consumers must guard before arithmetic.
export interface RedshiftFitData {
  redshift: number | null;
  chi2_min: number | null;
  confidence: number | null;
  z_grid: number[];
  chi2_grid: (number | null)[];
  model_wave: (number | null)[];
  model_fnu: (number | null)[];
}

/**
 * GET /api/v1/redshift-fit?target_name=X&grating=Y
 * GET /api/v1/redshift-fit?path=<fits_path>
 *
 * Fetches the redshift fitting results for a spectrum.
 * Requires API key authentication.
 *
 * Query parameters:
 * - target_name: the target's name (targets.target_name). The old parameter
 *   name `target_id` is accepted, and always read as the name.
 * - grating: Grating type (e.g., PRISM, G395M)
 * - filter: optional NIRSpec filter (e.g., F070LP); needed only when the
 *   target has the grating with two filters (#683)
 * OR
 * - path: Direct FITS path (from query results)
 */
export async function GET(request: NextRequest) {
  // Live-only by contract: a `dr` parameter is refused, not ignored.
  const dr400 = rejectReleaseParam(request.nextUrl.searchParams);
  if (dr400) return dr400;
  const refused = await refuseNonInternal(request);
  if (refused) return refused;
  // Validate API key
  const principal = await authenticateApiRequest(request);
  const userId = principal?.userId ?? null;

  if (!userId) {
    return NextResponse.json(
      { error: 'Invalid or missing API key' },
      { status: 401 }
    );
  }

  try {
    const supabase = createServiceClient();

    // Get accessible programs for this user
    const accessibleProgramSlugs = await getAccessiblePrograms(userId);

    if (accessibleProgramSlugs.length === 0) {
      return NextResponse.json(
        { error: 'No accessible programs' },
        { status: 403 }
      );
    }

    // Service-role read bypasses RLS, so gate unpublished spectra here: a
    // non-admin must never receive zfit JSON for an draft/revoked spectrum,
    // whether resolved by (target_name, grating) or by fits_path. No-op in B1.
    const isAdmin = await isAdminUser(userId);

    // Parse query parameters
    const searchParams = request.nextUrl.searchParams;
    const targetName = searchParams.get('target_name') || searchParams.get('target_id');
    const grating = searchParams.get('grating');
    const filter = searchParams.get('filter');
    let fitsPath = searchParams.get('path');

    // If target_name and grating provided, look up the fits_path
    if (targetName && grating && !fitsPath) {
      // First verify the target exists and user has access
      const { data: targetData, error: targetError } = await supabase
        .from('targets')
        .select('program_slug')
        .eq('target_name', targetName)
        .single();

      if (targetError || !targetData) {
        return NextResponse.json(
          { error: 'Object not found' },
          { status: 404 }
        );
      }

      if (!accessibleProgramSlugs.includes(targetData.program_slug)) {
        return NextResponse.json(
          { error: 'Access denied to this object' },
          { status: 403 }
        );
      }

      // Look up the spectrum
      let spectrumLookup = supabase
        .from('spectra')
        .select('fits_path')
        .eq('target_name', targetName)
        .eq('grating', grating.toUpperCase());
      if (filter) {
        spectrumLookup = spectrumLookup.eq('filter', filter.toUpperCase());
      }
      if (!isAdmin) {
        spectrumLookup = spectrumLookup.eq('deploy_status', 'published');
      }
      const { data: spectrumRows, error: spectrumError } = await spectrumLookup.limit(2);

      if (spectrumError || !spectrumRows || spectrumRows.length === 0) {
        return NextResponse.json(
          { error: `No ${grating} spectrum found for ${targetName}` },
          { status: 404 }
        );
      }
      if (spectrumRows.length > 1) {
        return NextResponse.json(
          { error: `${targetName} has ${grating} with more than one filter: pass filter= or path=` },
          { status: 400 }
        );
      }

      fitsPath = spectrumRows[0].fits_path;
    }

    if (!fitsPath) {
      return NextResponse.json(
        { error: 'Missing required parameters: either (target_name, grating) or path' },
        { status: 400 }
      );
    }

    // Verify user has access to this file via the spectra table
    let spectrumQuery = supabase
      .from('spectra')
      .select('spectrum_id, target_name, program_slug')
      .eq('fits_path', fitsPath);
    if (!isAdmin) {
      spectrumQuery = spectrumQuery.eq('deploy_status', 'published');
    }
    const { data: spectrum, error: spectrumError } = await spectrumQuery.single();

    if (spectrumError || !spectrum) {
      return NextResponse.json(
        { error: 'Spectrum not found' },
        { status: 404 }
      );
    }

    // Verify access to the spectrum's program (the row's own scope)
    if (!spectrum.program_slug || !accessibleProgramSlugs.includes(spectrum.program_slug)) {
      return NextResponse.json(
        { error: 'Access denied' },
        { status: 403 }
      );
    }

    // Derive the zfit-JSON sibling key via the shared layout contract.
    const zfitJsonPath = deriveSibling(fitsPath, 'zfit');

    // Stream the sidecar through untouched (perf T2-D2, #508).
    const sidecar = await streamSidecar(zfitJsonPath, 'private, max-age=86400, stale-while-revalidate=3600', 'Authorization');
    if (sidecar.status === 'ok') return sidecar.response;
    if (sidecar.status === 'missing') {
      return NextResponse.json(
        { error: 'Redshift fit data not available for this spectrum' },
        { status: 404 }
      );
    }
    console.error('Failed to fetch zfit JSON:', sidecar.upstreamStatus);
    return NextResponse.json(
      { error: 'Failed to fetch redshift fit data' },
      { status: 502 }
    );
  } catch (error) {
    console.error('Error in API /v1/redshift-fit:', error);
    return NextResponse.json(
      { error: 'Internal server error' },
      { status: 500 }
    );
  }
}

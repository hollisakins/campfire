import { NextRequest, NextResponse } from 'next/server';
import { createServiceClient } from '@/lib/supabase/service';
import { authenticateApiRequest, refuseNonInternal } from '@/lib/api-auth';
import { rejectReleaseParam } from '@/lib/server/bearer-release';
import { getAccessiblePrograms, isAdminUser } from '@/lib/api-helpers';
import { generateDownloadUrls } from '@/lib/r2';

/**
 * GET /api/v1/observations/{obs_name}/manifest
 *
 * Generate a download manifest for an observation, including signed URLs
 * for all FITS files. Used by the CLI sync system.
 *
 * Signed URLs expire after 6 hours to allow time for slow connections.
 */
export async function GET(
  request: NextRequest,
  { params }: { params: Promise<{ obs_name: string }> }
) {
  // Live-only by contract: a `dr` parameter is refused, not ignored.
  const dr400 = rejectReleaseParam(request.nextUrl.searchParams);
  if (dr400) return dr400;
  const refused = await refuseNonInternal(request);
  if (refused) return refused;
  const principal = await authenticateApiRequest(request);
  const userId = principal?.userId ?? null;

  if (!userId) {
    return NextResponse.json(
      { error: 'Invalid or missing authentication' },
      { status: 401 }
    );
  }

  try {
    const { obs_name } = await params;
    const accessibleProgramSlugs = await getAccessiblePrograms(userId);

    if (accessibleProgramSlugs.length === 0) {
      return NextResponse.json(
        { error: 'Observation not found or access denied' },
        { status: 404 }
      );
    }

    const supabase = createServiceClient();

    // Admins syncing an observation need its full manifest, including
    // draft spectra; non-admins only ever see published rows. No-op in B1.
    const includeUnpublished = await isAdminUser(userId);

    // Get all spectra for this observation (the main payload)
    const { data: spectra, error: spectraError } = await supabase.rpc('get_observation_manifest', {
      p_obs_name: obs_name,
      p_program_slugs: accessibleProgramSlugs,
      p_include_unpublished: includeUnpublished,
    });

    if (spectraError) {
      console.error('Error fetching manifest:', spectraError);
      return NextResponse.json(
        { error: 'Failed to fetch spectra data' },
        { status: 500 }
      );
    }

    const spectraList = spectra || [];

    if (spectraList.length === 0) {
      return NextResponse.json(
        { error: 'Observation not found or access denied' },
        { status: 404 }
      );
    }

    // Derive observation metadata from manifest results (avoids expensive all-obs aggregation)
    const targetNames = [...new Set(spectraList.map((s: { target_name: string }) => s.target_name))];
    const totalSizeBytes = spectraList.reduce((sum: number, s: { file_size: number | null }) => sum + (s.file_size || 0), 0);

    // Lightweight query for program/field info (single row, indexed).
    const { data: obsTarget } = await supabase
      .from('targets')
      .select('program_slug, field')
      .eq('observation', obs_name)
      .in('program_slug', accessibleProgramSlugs)
      .limit(1)
      .maybeSingle();
    let programName: string | null = null;
    if (obsTarget?.program_slug) {
      const { data: prog } = await supabase
        .from('programs')
        .select('program_name')
        .eq('program_slug', obsTarget.program_slug)
        .maybeSingle();
      programName = prog?.program_name ?? null;
    }

    // Generate signed URLs (6-hour expiry = 21600 seconds). Batched so the keys
    // resolve in a single registry query (not one per spectrum).
    const urlExpiresAt = new Date(Date.now() + 21600 * 1000).toISOString();
    const paths = spectraList.map((s: { fits_path: string }) => s.fits_path);
    const signedUrls = await generateDownloadUrls(paths, 21600);

    // Build response with download URLs
    const spectraWithUrls = spectraList.map(
      (s: {
        spectrum_id: number;
        spectrum_name: string;
        target_name: string;
        grating: string;
        fits_path: string;
        file_hash: string | null;
        file_size: number | null;
        signal_to_noise: number | null;
        cfpipe_version: string | null;
      }, i: number) => ({
        spectrum_id: s.spectrum_id,
        spectrum_name: s.spectrum_name,
        target_name: s.target_name,
        grating: s.grating,
        fits_path: s.fits_path,
        file_hash: s.file_hash,
        file_size: s.file_size,
        signal_to_noise: s.signal_to_noise,
        cfpipe_version: s.cfpipe_version,
        download_url: signedUrls[i],
      })
    );

    // Track download (fire-and-forget)
    supabase
      .from('download_log')
      .insert({
        user_id: userId,
        download_type: 'fits_sync',
        target_ids: targetNames,
        target_count: targetNames.length,
        file_count: spectraList.length,
        filter_snapshot: { observation: obs_name },
        ip_address: request.headers.get('x-forwarded-for')?.split(',')[0]?.trim()
          || request.headers.get('x-real-ip')
          || null,
        user_agent: request.headers.get('user-agent') || null,
      })
      .then(
        () => {},
        (err) => console.error('Failed to track sync download:', err)
      );

    return NextResponse.json({
      observation: obs_name,
      program_slug: obsTarget?.program_slug || null,
      program_name: programName,
      field: obsTarget?.field || null,
      target_count: targetNames.length,
      spectrum_count: spectraList.length,
      total_size_bytes: totalSizeBytes,
      url_expires_at: urlExpiresAt,
      spectra: spectraWithUrls,
    });
  } catch (error) {
    console.error('Error in GET /api/v1/observations/[obs_name]/manifest:', error);
    return NextResponse.json(
      { error: 'Internal server error' },
      { status: 500 }
    );
  }
}

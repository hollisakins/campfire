import { NextRequest, NextResponse } from 'next/server';
import { getRequestIdentity, getRequestPrincipal } from '@/lib/auth/identity';
import { linkMayDownload } from '@/lib/auth/access-context';
import { frontUrlFor } from '@/lib/server/cdn-front';
import { streamObjectRange } from '@/lib/server/object-range';

export const runtime = 'nodejs';

/**
 * GET /api/spectrum/fits?path=<fits_path>[&resolve=1]
 *
 * The bytes of a spectrum's own FITS for the in-browser reader (the IFU cube
 * viewer reads the cube's SCI and ERR out of the published `_spec.fits` by
 * range). `resolve=1` answers `{ url }`: the delivery-front url (Range-capable,
 * CORS-readable), or null when the front is off, in which case the reader
 * range-fetches this route itself. Authorized on the `spectra` row (RLS), as
 * the download route is; a share link without downloads reads no bytes.
 */
export async function GET(request: NextRequest) {
  const { user, supabase } = await getRequestIdentity();
  if (!user) return NextResponse.json({ error: 'Authentication required' }, { status: 401 });
  const principal = await getRequestPrincipal();
  if (principal?.access.isLinkAccount && !linkMayDownload(principal.access)) {
    return NextResponse.json({ error: 'This shared link does not permit file downloads' }, { status: 403 });
  }

  const fitsPath = request.nextUrl.searchParams.get('path');
  if (!fitsPath) return NextResponse.json({ error: 'Missing path parameter' }, { status: 400 });

  const { data: spectrum, error } = await supabase
    .from('spectra')
    .select('spectrum_id')
    .eq('fits_path', fitsPath)
    .maybeSingle();
  if (error || !spectrum) {
    return NextResponse.json({ error: 'File not found or access denied' }, { status: 404 });
  }

  if (request.nextUrl.searchParams.get('resolve') === '1') {
    return NextResponse.json(
      { url: await frontUrlFor(fitsPath) },
      { headers: { 'Cache-Control': 'private, max-age=3600', Vary: 'Cookie' } },
    );
  }
  try {
    return await streamObjectRange(fitsPath, request.headers.get('range'), 'private, max-age=3600');
  } catch (err) {
    console.error('spectrum fits range error:', err);
    return NextResponse.json({ error: 'Failed to read the file' }, { status: 500 });
  }
}

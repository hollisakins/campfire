import { NextRequest } from 'next/server';
import { getRequestPrincipal } from '@/lib/auth/identity';
import { loadFieldReleases, type FieldReleasesResponse } from '@/lib/server/field-releases';

export type { FieldLiveChange, FieldRelease, FieldReleasesResponse } from '@/lib/server/field-releases';

const FIELD_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
const TAG_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$/;

/**
 * GET /api/nircam/releases?field=<field>[&tag=<release tag>]
 *
 * The releases of one NIRCam field, newest first, with their notes, and for
 * `tag` (default: the newest) the release in which each of its files last
 * changed, plus the live changelog: what the field's deploys said changed
 * since its latest release. For the field page. RLS decides what exists for
 * the viewer.
 *
 * A live route: it reads the release tables directly, so it takes the release
 * as `tag`, never through the `dr` browsing parameter.
 */
export async function GET(request: NextRequest) {
  const principal = await getRequestPrincipal();
  if (!principal) return Response.json({ error: 'Unauthorized' }, { status: 401 });

  const sp = request.nextUrl.searchParams;
  const field = sp.get('field') ?? '';
  const tag = sp.get('tag');
  if (!FIELD_RE.test(field) || (tag !== null && !TAG_RE.test(tag))) {
    return Response.json({ error: 'Invalid parameters' }, { status: 400 });
  }

  try {
    const body: FieldReleasesResponse = await loadFieldReleases(principal.supabase, field, tag);
    // A release is immutable, but a new one can appear at any time.
    return Response.json(body, { headers: { 'Cache-Control': 'private, max-age=60', Vary: 'Cookie' } });
  } catch (error) {
    console.error('Error in GET /api/nircam/releases:', error);
    return Response.json({ error: 'Internal server error' }, { status: 500 });
  }
}

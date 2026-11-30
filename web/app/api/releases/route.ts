import { getRequestPrincipal } from '@/lib/auth/identity';

/** One release as the selectors and the navigation need it. */
export interface ReleaseOption {
  tag: string;
  scope: 'nirspec' | 'nircam' | null;
  field: string | null;
  version_label: string | null;
  state: string;
  /** When it was published, else frozen. */
  date: string | null;
}

export interface ReleasesResponse {
  /** Newest first. */
  releases: ReleaseOption[];
}

/**
 * GET /api/releases
 *
 * The releases this viewer can browse, newest first: published ones, and for
 * admins every state past the freeze (RLS decides). For the release selectors
 * and for naming a release the page was navigated into.
 *
 * A live route: it never takes the `dr` browsing parameter.
 */
export async function GET() {
  const principal = await getRequestPrincipal();
  if (!principal) return Response.json({ error: 'Unauthorized' }, { status: 401 });

  const { data, error } = await principal.supabase
    .from('dr_releases')
    .select('tag, scope, field, version_label, state, published_at, frozen_at')
    .not('frozen_at', 'is', null);
  if (error) {
    console.error('Error in GET /api/releases:', error);
    return Response.json({ error: 'Internal server error' }, { status: 500 });
  }
  type Row = {
    tag: string; scope: string | null; field: string | null; version_label: string | null;
    state: string; published_at: string | null; frozen_at: string | null;
  };
  const releases: ReleaseOption[] = ((data as Row[] | null) ?? [])
    .map((r): ReleaseOption => ({
      tag: r.tag,
      scope: r.scope === 'nirspec' || r.scope === 'nircam' ? r.scope : null,
      field: r.field,
      version_label: r.version_label,
      state: r.state,
      date: r.published_at ?? r.frozen_at,
    }))
    .sort((a, b) => (b.date ?? '').localeCompare(a.date ?? ''));
  const body: ReleasesResponse = { releases };
  // A release is immutable, but a new one can appear at any time.
  return Response.json(body, { headers: { 'Cache-Control': 'private, max-age=60', Vary: 'Cookie' } });
}

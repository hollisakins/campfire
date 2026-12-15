import { getRequestPrincipal } from '@/lib/auth/identity';

/** One release as the selectors and the navigation need it. */
export interface ReleaseOption {
  tag: string;
  scope: 'nirspec' | 'imaging' | null;
  field: string | null;
  version_label: string | null;
  state: string;
  /** When it was published, else frozen. */
  date: string | null;
  /** Whether this viewer can browse the release's snapshot (every program, frozen): an admin, or a member of a program proprietary at its freeze. */
  has_snapshot: boolean;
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
 */
export async function GET() {
  const principal = await getRequestPrincipal();
  if (!principal) return Response.json({ error: 'Unauthorized' }, { status: 401 });

  const [{ data, error }, registry] = await Promise.all([
    principal.supabase
      .from('dr_releases')
      .select('tag, scope, field, version_label, state, published_at, frozen_at')
      .not('frozen_at', 'is', null),
    principal.supabase.from('releases').select('tag, has_snapshot'),
  ]);
  const failed = (e: unknown) => {
    console.error('Error in GET /api/releases:', e);
    return Response.json({ error: 'Internal server error' }, { status: 500 });
  };
  if (error) return failed(error);
  if (registry.error) return failed(registry.error);
  // a snapshot is offered only to the accounts it is for (admins, members of a
  // program proprietary at its freeze): the database decides (dr_snapshot_readable)
  const sealed = ((registry.data as { tag: string; has_snapshot: boolean }[] | null) ?? []).filter((r) => r.has_snapshot).map((r) => r.tag);
  const readable = await Promise.all(sealed.map(async (tag) => {
    const { data: ok, error: rpcError } = await principal.supabase.rpc('dr_snapshot_readable', { p_tag: tag });
    return rpcError ? { rpcError } : { tag: ok === true ? tag : null };
  }));
  const rpcFailure = readable.find((r) => 'rpcError' in r);
  if (rpcFailure) return failed(rpcFailure.rpcError);
  const withSnapshot = new Set(readable.map((r) => ('tag' in r ? r.tag : null)).filter((t): t is string => t !== null));
  type Row = {
    tag: string; scope: string | null; field: string | null; version_label: string | null;
    state: string; published_at: string | null; frozen_at: string | null;
  };
  const releases: ReleaseOption[] = ((data as Row[] | null) ?? [])
    .map((r): ReleaseOption => ({
      tag: r.tag,
      scope: r.scope === 'nirspec' || r.scope === 'imaging' ? r.scope : null,
      field: r.field,
      version_label: r.version_label,
      state: r.state,
      date: r.published_at ?? r.frozen_at,
      has_snapshot: withSnapshot.has(r.tag),
    }))
    .sort((a, b) => (b.date ?? '').localeCompare(a.date ?? ''));
  const body: ReleasesResponse = { releases };
  // A release is immutable, but a new one can appear at any time.
  return Response.json(body, { headers: { 'Cache-Control': 'private, max-age=60', Vary: 'Cookie' } });
}

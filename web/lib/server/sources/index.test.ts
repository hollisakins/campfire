// openCatalog('snapshot', tag): a snapshot exists only for the accounts the
// database says may read it (dr_snapshot_readable); for anyone else
// /snapshots/<tag> is a 404, as for a release with no snapshot.
import { describe, it, expect, vi } from 'vitest';

vi.mock('server-only', () => ({}));

let readable = false;
const supabase = {
  from: () => ({ select: () => ({ eq: () => ({ maybeSingle: async () => ({ data: { data_model: 'spectroscopy/1', schema_name: 'rel_x', has_snapshot: true }, error: null }) }) }) }),
  rpc: async (fn: string, args: { p_tag: string }) => {
    expect(fn).toBe('dr_snapshot_readable');
    expect(args.p_tag).toBe('nirspec-v1.0');
    return { data: readable, error: null };
  },
};
vi.mock('./reader', () => ({
  openReader: async (kind: string) => ({ ok: true, reader: { kind }, supabase }),
}));
vi.mock('./workspace1', () => ({ workspace1: () => ({ marker: 'workspace1' }) }));
vi.mock('./spectroscopy1', () => ({ spectroscopy1: () => ({ marker: 'spectroscopy1' }) }));

import { openCatalog } from './index';

describe('openCatalog', () => {
  it('a sealed snapshot is a 404 for an account it is not for, and opens for one it is', async () => {
    readable = false;
    expect(await openCatalog('snapshot', 'nirspec-v1.0')).toEqual({ ok: false, status: 404 });
    readable = true;
    const got = await openCatalog('snapshot', 'nirspec-v1.0');
    expect(got.ok && got.catalog.kind).toBe('snapshot');
  });

  it('the release itself is not gated by it', async () => {
    readable = false;
    const got = await openCatalog('release', 'nirspec-v1.0');
    expect(got.ok && got.catalog.kind).toBe('release');
  });
});

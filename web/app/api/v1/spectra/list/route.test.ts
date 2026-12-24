// GET /api/v1/spectra/list: one flat row per spectrum, named by the
// database's keys; old sort and tree column names read as the new ones.
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));

vi.mock('@/lib/api-auth', () => ({
  refuseNonInternal: async () => null,
  authenticateApiRequest: async () => ({ userId: 'user-uuid', method: 'api_key', access: { isAdmin: false, isLinkAccount: false, accessibleSlugs: ['pub'] } }),
}));
vi.mock('@/lib/server/bearer-release', () => ({ rejectReleaseParam: () => null }));
vi.mock('@/lib/api-helpers', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api-helpers')>('@/lib/api-helpers');
  return { ...actual, getAccessiblePrograms: async () => ['pub'], isAdminUser: async () => false };
});

let rpcCalls: Record<string, unknown>[] = [];
const row = {
  target_id: 42, target_name: 't1', parent_object_name: 'O-1', program_slug: 'pub',
  spectra: [{ spectrum_id: 7, spectrum_name: 't1_prism_clear', target_name: 't1', grating: 'PRISM' }],
};
vi.mock('@/lib/supabase/server', () => ({
  createServiceClient: () => ({
    rpc: async (name: string, params: Record<string, unknown>) => {
      rpcCalls.push({ __rpc: name, ...params });
      return { data: [{ targets: [row], total_count: 1, has_more: false }], error: null };
    },
  }),
}));

import { GET } from './route';

const get = (qs = '') => GET(new NextRequest(`http://x/api/v1/spectra/list${qs}`, { headers: { authorization: 'Bearer sk_t' } }));

beforeEach(() => {
  rpcCalls = [];
});

describe('GET /api/v1/spectra/list', () => {
  it("hoists the spectrum into a flat row with the database's names", async () => {
    const res = await get();
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.data).toEqual([{
      spectrum_id: 7, spectrum_name: 't1_prism_clear', target_name: 't1', parent_object_name: 'O-1', program_slug: 'pub', grating: 'PRISM',
    }]);
  });

  it('sorts by spectrum_name by default and reads the old sort names as the new ones', async () => {
    await get();
    await get('?sort=target_id');
    await get('?sort=spectrum_id');
    expect(rpcCalls.map((c) => c.p_sort_column)).toEqual(['spectrum_name', 'target_name', 'spectrum_name']);
  });

  it('filters each spectrum by its do-not-use mark', async () => {
    const res = await get('?do_not_use=false');
    expect(res.status).toBe(200);
    expect(rpcCalls[0].p_tree).toEqual({ v: 1, and: [{ col: 'do_not_use', op: 'eq', v: false }] });
  });

  it('reads old column names in q as the new ones', async () => {
    const q = { and: [{ col: 'spectrum_id', op: 'eq', v: 't1_prism_clear' }, { col: 'target_id', op: 'eq', v: 't1' }, { col: 'id', op: 'eq', v: 7 }] };
    const res = await get(`?q=${encodeURIComponent(JSON.stringify(q))}`);
    expect(res.status).toBe(200);
    expect(rpcCalls[0].__rpc).toBe('catalog_query_spectra');
    expect(rpcCalls[0].p_tree).toEqual({ and: [
      { col: 'spectrum_name', op: 'eq', v: 't1_prism_clear' },
      { col: 'target_name', op: 'eq', v: 't1' },
      { col: 'spectrum_id', op: 'eq', v: 7 },
    ] });
  });
});

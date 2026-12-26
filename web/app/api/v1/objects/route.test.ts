// GET /api/v1/objects runs the objects RPC on the service-role client, so RLS
// does not scope each object's `lists`: the RPC does, from p_viewer_id. Guards
// that the key's user is passed, and that every filter parameter selects
// through the tree (never as an RPC filter parameter).
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));

const USER = 'user-uuid';
vi.mock('@/lib/api-auth', () => ({
  refuseNonInternal: async () => null,
  authenticateApiRequest: async () => ({ userId: USER, method: 'api_key', access: { isAdmin: false, isLinkAccount: false, accessibleSlugs: ['pub'] } }),
}));
vi.mock('@/lib/server/bearer-release', () => ({ rejectReleaseParam: () => null }));
vi.mock('@/lib/api-helpers', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api-helpers')>('@/lib/api-helpers');
  return {
    ...actual,
    getAccessiblePrograms: async () => ['pub'],
    isAdminUser: async () => false,
  };
});

type RpcResult = { data: unknown; error: { code: string; message: string } | null };
let rpcCalls: Record<string, unknown>[] = [];
let rpcResults: RpcResult[] = [];
vi.mock('@/lib/supabase/server', () => ({
  createServiceClient: () => ({
    rpc: async (name: string, params: Record<string, unknown>) => {
      rpcCalls.push({ __rpc: name, ...params });
      return rpcResults.shift();
    },
  }),
}));

import { GET } from './route';

const privateList = { id: 7, name: 'Theirs', slug: 'theirs', icon: null, color: null };
const page = (lists: unknown[]) => ({
  data: [{ targets: [{ object_id: 1, object_name: 'O-1', lists }], total_count: 1, has_more: false }],
  error: null,
});

function get() {
  return GET(new NextRequest('http://x/api/v1/objects', { headers: { authorization: 'Bearer sk_t' } }));
}

beforeEach(() => {
  rpcCalls = [];
  rpcResults = [];
});

describe('GET /api/v1/objects lists scoping', () => {
  it("passes the key's user as p_viewer_id and returns the RPC's lists", async () => {
    rpcResults = [page([privateList])];
    const res = await get();
    expect(res.status).toBe(200);
    expect(rpcCalls).toHaveLength(1);
    expect(rpcCalls[0].p_viewer_id).toBe(USER);
    const body = await res.json();
    expect(body.data[0].lists).toEqual([privateList]);
  });

  it('does not retry on other errors', async () => {
    rpcResults = [{ data: null, error: { code: '57014', message: 'statement timeout' } }];
    const res = await get();
    expect(res.status).toBe(500);
    expect(rpcCalls).toHaveLength(1);
  });
});

// `q=` (Catalog Read Model phase 3): a predicate tree goes to
// catalog_query_objects, ANDed with the filter parameters' nodes; the
// database's whitelist refusal (22023) is a 400 that says what was refused.
describe('GET /api/v1/objects with a predicate tree', () => {
  const tree = { and: [{ col: 'redshift', op: 'gt', v: 4.9 }, { exists: 'lines', where: [{ col: 'line', op: 'eq', v: 'CIII1908' }] }] };
  const getQ = (q: string) =>
    GET(new NextRequest(`http://x/api/v1/objects?q=${encodeURIComponent(q)}&sort=redshift&sort_dir=desc`, { headers: { authorization: 'Bearer sk_t' } }));

  it('selects through catalog_query_objects with the tree, the sort and the viewer', async () => {
    rpcResults = [page([])];
    const res = await getQ(JSON.stringify(tree));
    expect(res.status).toBe(200);
    expect(rpcCalls).toHaveLength(1);
    expect(rpcCalls[0].__rpc).toBe('catalog_query_objects');
    expect(rpcCalls[0].p_tree).toEqual(tree);
    expect(rpcCalls[0].p_program_slugs).toEqual(['pub']);
    expect(rpcCalls[0].p_sort_column).toBe('redshift');
    expect(rpcCalls[0].p_viewer_id).toBe(USER);
    expect(rpcCalls[0]).not.toHaveProperty('p_fields');
  });

  it('passes ra / dec as the distance reference for a tree query', async () => {
    rpcResults = [page([])];
    const res = await GET(new NextRequest(`http://x/api/v1/objects?q=${encodeURIComponent(JSON.stringify(tree))}&ra=150.1&dec=2.2&sort=distance`, { headers: { authorization: 'Bearer sk_t' } }));
    expect(res.status).toBe(200);
    expect(rpcCalls[0].__rpc).toBe('catalog_query_objects');
    expect(rpcCalls[0].p_coord_ra).toBe(150.1);
    expect(rpcCalls[0].p_coord_dec).toBe(2.2);
    expect(rpcCalls[0].p_sort_column).toBe('distance');
  });

  it('rejects a q that is not a JSON object before any RPC', async () => {
    for (const bad of ['{not json', '[1,2]', '"x"']) {
      const res = await getQ(bad);
      expect(res.status).toBe(400);
    }
    expect(rpcCalls).toHaveLength(0);
  });

  it("turns the database's whitelist refusal into a 400 with its message", async () => {
    rpcResults = [{ data: null, error: { code: '22023', message: 'catalog_query: objects has no column passwd' } }];
    const res = await getQ(JSON.stringify({ col: 'passwd', op: 'eq', v: 1 }));
    expect(res.status).toBe(400);
    expect((await res.json()).error).toBe('catalog_query: objects has no column passwd');
    expect(rpcCalls).toHaveLength(1);
  });

  it('ANDs the filter parameters with q, as tree nodes', async () => {
    rpcResults = [page([])];
    const res = await GET(new NextRequest(`http://x/api/v1/objects?q=${encodeURIComponent(JSON.stringify({ v: 1, ...tree }))}&fields=cosmos&photo_z_min=5`, { headers: { authorization: 'Bearer sk_t' } }));
    expect(res.status).toBe(200);
    expect(rpcCalls[0].p_tree).toEqual({ v: 1, and: [{ col: 'field', op: 'in', v: ['cosmos'] }, { col: 'photo_z', op: 'gte', v: 5 }, tree] });
  });

  it('reads old column names in q as the new ones', async () => {
    rpcResults = [page([])];
    const old = { and: [{ col: 'object_id', op: 'eq', v: 'O-1' }, { col: 'id', op: 'eq', v: 7 }] };
    const res = await getQ(JSON.stringify(old));
    expect(res.status).toBe(200);
    expect(rpcCalls[0].p_tree).toEqual({ and: [{ col: 'object_name', op: 'eq', v: 'O-1' }, { col: 'object_id', op: 'eq', v: 7 }] });
  });

  it('refuses an unknown tree version alongside filter parameters', async () => {
    const res = await GET(new NextRequest(`http://x/api/v1/objects?q=${encodeURIComponent(JSON.stringify({ v: 2, ...tree }))}&fields=cosmos`, { headers: { authorization: 'Bearer sk_t' } }));
    expect(res.status).toBe(400);
    expect(rpcCalls).toHaveLength(0);
  });
});

// The filter parameters keep working, through the tree.
describe('GET /api/v1/objects filter parameters', () => {
  const getP = (qs: string) => GET(new NextRequest(`http://x/api/v1/objects?${qs}`, { headers: { authorization: 'Bearer sk_t' } }));
  const FILTER_PARAMS = ['p_filter_programs', 'p_fields', 'p_gratings', 'p_observations', 'p_redshift_quality', 'p_redshift_min',
    'p_redshift_max', 'p_max_snr_min', 'p_max_exposure_time_min', 'p_list_ids', 'p_inspected_only', 'p_needs_review',
    'p_has_photometry', 'p_photo_z_min', 'p_photo_z_max', 'p_radius_degrees'];

  it('sends them as a tree to catalog_query_objects, never as RPC filters', async () => {
    rpcResults = [page([])];
    const res = await getP('programs=pub,secret&fields=cosmos&gratings=PRISM&redshift_min=5&redshift_quality=3,4&inspected_only=true&photo_z_max=8&ra=150&dec=2&radius=36&line=OIII5007&line_snr_min=5');
    expect(res.status).toBe(200);
    const call = rpcCalls[0];
    expect(call.__rpc).toBe('catalog_query_objects');
    for (const k of FILTER_PARAMS) expect(call).not.toHaveProperty(k);
    expect(call.p_tree).toEqual({ v: 1, and: [
      // a program outside the key's is dropped before it reaches the tree
      { exists: 'targets', where: [{ col: 'program_slug', op: 'in', v: ['pub'] }] },
      { col: 'field', op: 'in', v: ['cosmos'] },
      { col: 'redshift_quality', op: 'in', v: [3, 4] },
      { col: 'redshift', op: 'gte', v: 5 },
      { col: 'redshift_quality', op: 'gt', v: 0 },
      { exists: 'spectra', where: [{ col: 'grating', op: 'in', v: ['PRISM'] }] },
      { cone: { ra: 150, dec: 2, radius: 0.01 } },
      { exists: 'lines', where: [{ col: 'line', op: 'eq', v: 'OIII5007' }, { col: 'snr', op: 'gte', v: 5 }, { exists: 'line_fits', where: [{ col: 'stale_redshift', op: 'eq', v: false }] }] },
      { col: 'photo_z', op: 'lte', v: 8 },
    ] });
    // the line stays a display column, the position the distance reference
    expect(call.p_line).toBe('OIII5007');
    expect(call.p_coord_ra).toBe(150);
  });

  it('selects objects by the do-not-use mark of their spectra', async () => {
    rpcResults = [page([]), page([])];
    await getP('do_not_use=true');
    await getP('do_not_use=false');
    expect(rpcCalls.map((c) => c.p_tree)).toEqual([true, false].map((v) => (
      { v: 1, and: [{ exists: 'spectra', where: [{ col: 'do_not_use', op: 'eq', v }] }] })));
  });

  it('refuses the retired quality-flag parameters instead of ignoring them', async () => {
    const res = await getP('dq_flags_exclude=2');
    expect(res.status).toBe(400);
    expect((await res.json()).error).toContain('do_not_use');
    expect(rpcCalls).toHaveLength(0);
  });

  it('lists everything in scope through the list RPC when nothing selects', async () => {
    rpcResults = [page([])];
    const res = await getP('redshift_min=abc&sort=redshift');
    expect(res.status).toBe(200);
    expect(rpcCalls[0].__rpc).toBe('get_filtered_objects_paginated');
    for (const k of FILTER_PARAMS) expect(rpcCalls[0]).not.toHaveProperty(k);
    expect(rpcCalls[0].p_sort_column).toBe('redshift');
  });

  it('sorts by object_name by default and reads the old sort name object_id as it', async () => {
    rpcResults = [page([]), page([])];
    await getP('');
    await getP('sort=object_id');
    expect(rpcCalls[0].p_sort_column).toBe('object_name');
    expect(rpcCalls[1].p_sort_column).toBe('object_name');
  });
});

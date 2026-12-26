// @vitest-environment node
// GET /api/map/markers | shutters | names: the live catalog's overlays, under
// the caller's own session.
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));
let signedIn: boolean;
let slugs: string[];
let refusal: string | undefined;
const calls: { fn: string; args: Record<string, unknown> }[] = [];
const rows: Record<string, unknown[]> = {
  get_field_object_markers: [{ object_name: 'J1' }], get_field_shutters: [{ shutter_id: 7 }], get_filtered_object_ids: [{ object_name: 'J1' }, { object_name: 'J2' }],
};
vi.mock('@/lib/auth/identity', () => ({
  getRequestIdentity: async () => ({ user: signedIn ? { id: 'u' } : null, supabase: {} }),
  getRequestPrincipal: async () => (signedIn ? { user: { id: 'u' }, supabase: {}, access: { accessibleSlugs: slugs } } : null),
}));
vi.mock('@/lib/supabase/paginate', () => {
  const page = async (_: unknown, fn: string, args: Record<string, unknown>) => { calls.push({ fn, args }); return { data: rows[fn], error: null }; };
  return { paginateRpc: page, paginateRpcKeyset: page };
});
const selected: unknown[][] = [];
vi.mock('@/lib/server/catalog-query', () => ({
  resolveSelection: async (...a: unknown[]) => { selected.push(a); return refusal ? { error: refusal } : { params: { p_program_slugs: a[3] }, ids: [1, 2] }; },
}));

import { GET as markers } from './markers/route';
import { GET as names } from './names/route';
import { GET as shutters } from './shutters/route';

const req = (path: string) => new NextRequest(`http://x/api/map/${path}`);
beforeEach(() => { signedIn = true; slugs = ['glass']; refusal = undefined; calls.length = 0; selected.length = 0; });

describe('the map overlays of the live catalog', () => {
  it('need an account and a field', async () => {
    for (const get of [() => markers(req('markers')), () => shutters(req('shutters'))]) expect((await get()).status).toBe(400);
    signedIn = false;
    for (const res of [await markers(req('markers?field=a')), await shutters(req('shutters?field=a')), await names(req('names'))]) expect(res.status).toBe(401);
    expect(calls).toEqual([]);
  });

  it('answer the field, and are not kept by the browser', async () => {
    const m = await markers(req('markers?field=a2744'));
    expect(await m.json()).toEqual({ markers: [{ object_name: 'J1' }] });
    expect(m.headers.get('Cache-Control')).toBe('private, no-store');
    expect(calls).toEqual([{ fn: 'get_field_object_markers', args: { p_field: 'a2744' } }]);
  });

  it('take a box of shutters, or the whole field', async () => {
    expect(await (await shutters(req('shutters?field=a&box=3.5,3.6,-30.4,-30.3'))).json()).toEqual({ shutters: [{ shutter_id: 7 }] });
    await shutters(req('shutters?field=a'));
    expect(calls.map((c) => [c.args.p_ra_min, c.args.p_ra_max, c.args.p_dec_min, c.args.p_dec_max])).toEqual([[3.5, 3.6, -30.4, -30.3], [null, null, null, null]]);
    for (const box of ['1,2,3', '1,2,3,x', '1,2,,4', '']) expect((await shutters(req(`shutters?field=a&box=${box}`))).status, box).toBe(400);
  });

  it('name the objects a filter state selects, within the programs of the account', async () => {
    expect(await (await names(req('names?search=abc'))).json()).toEqual({ objectIds: ['J1', 'J2'] });
    expect(selected[0].slice(1)).toEqual(['objects', expect.objectContaining({ search: 'abc' }), ['glass'], 'u']);
    refusal = 'not a filter';
    expect(await (await names(req('names'))).json()).toEqual({ objectIds: [], error: 'not a filter' });
    slugs = [];
    expect(await (await names(req('names'))).json()).toEqual({ objectIds: [] });
    expect(calls).toHaveLength(1);
  });
});

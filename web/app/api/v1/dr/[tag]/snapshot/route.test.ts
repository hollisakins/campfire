// GET /api/v1/dr/<tag>/snapshot and /snapshot/<table> -- a member's view of a
// release's snapshot, read as the caller (the snapshot's row rules decide):
// bearer only (a snapshot needs an account), never the service role.
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));

type Principal = { userId: string; access: { isAdmin: boolean } } | null;
let principal: Principal = null;
vi.mock('@/lib/api-auth', () => ({ authenticateApiRequest: async () => principal }));

const calls: { user: string; fn: string; args: Record<string, unknown> }[] = [];
let answer: { data: unknown; error: { code?: string; message: string } | null } = { data: null, error: null };
vi.mock('@/lib/server/caller-client', () => ({
  callerClient: async (user: string) => ({
    rpc: async (fn: string, args: Record<string, unknown>) => {
      calls.push({ user, fn, args });
      return answer;
    },
  }),
}));
vi.mock('@/lib/supabase/service', () => ({
  createServiceClient: () => { throw new Error('the service role must not read a snapshot for a caller'); },
}));

import { GET as summary } from './route';
import { GET as page } from './[table]/route';

function req(path: string, auth = true) {
  return new NextRequest(`http://x/api/v1/dr/${path}`, { headers: auth ? { authorization: 'Bearer t' } : {} });
}
const sum = (tag: string, auth = true) => summary(req(`${tag}/snapshot`, auth), { params: Promise.resolve({ tag }) });
const tbl = (tag: string, table: string, query = '', auth = true) =>
  page(req(`${tag}/snapshot/${table}${query}`, auth), { params: Promise.resolve({ tag, table }) });

beforeEach(() => {
  principal = { userId: 'u-1', access: { isAdmin: false } };
  calls.length = 0;
  answer = { data: null, error: null };
  vi.unstubAllEnvs();
});

describe('snapshot summary', () => {
  it('401 without a credential, even where release pages are public', async () => {
    vi.stubEnv('NEXT_PUBLIC_DR_PAGES', 'public');
    principal = null;
    expect((await sum('DR-t', false)).status).toBe(401);
    expect(calls).toEqual([]);
  });

  it('runs snapshot_summary as the caller; 404 when the release has no snapshot', async () => {
    answer = { data: { programs: [{ slug: 'c3po' }], totals: { n_spectra: 3 } }, error: null };
    const res = await sum('DR-t');
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ tag: 'DR-t', programs: [{ slug: 'c3po' }], totals: { n_spectra: 3 } });
    expect(calls).toEqual([{ user: 'u-1', fn: 'snapshot_summary', args: { p_tag: 'DR-t' } }]);
    answer = { data: null, error: null };
    const none = await sum('DR-t');
    expect(none.status).toBe(404);
    expect(await none.json()).toEqual({ error: 'No proprietary data found for this release', code: 'not_found' });
    expect((await sum('no spaces')).status).toBe(404);
  });
});

describe('snapshot table pages', () => {
  it('401 without a credential', async () => {
    principal = null;
    expect((await tbl('DR-t', 'spectra', '', false)).status).toBe(401);
    expect(calls).toEqual([]);
  });

  it('pages snapshot_query as the caller with the tree and the cursor given', async () => {
    answer = { data: { rows: [{ spectrum_id: 1 }], next: { k: [1], s: 1 } }, error: null };
    const q = encodeURIComponent(JSON.stringify({ col: 'program_slug', op: 'in', v: ['c3po'] }));
    const after = encodeURIComponent(JSON.stringify({ k: [0], s: 0 }));
    const res = await tbl('DR-t', 'spectra', `?q=${q}&after=${after}&limit=500`);
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ rows: [{ spectrum_id: 1 }], next: { k: [1], s: 1 } });
    expect(calls).toHaveLength(1);
    expect(calls[0].user).toBe('u-1');
    expect(calls[0].fn).toBe('snapshot_query');
    expect(calls[0].args).toMatchObject({
      p_tag: 'DR-t', p_table: 'spectra', p_tree: { col: 'program_slug', op: 'in', v: ['c3po'] },
      p_after: { k: [0], s: 0 }, p_limit: 500, p_direction: 'asc', p_count: false, p_offset: 0,
    });
    // the last page
    answer = { data: { rows: [], next: null }, error: null };
    expect(await (await tbl('DR-t', 'spectra')).json()).toEqual({ rows: [], next: null });
    expect(calls[1].args).toMatchObject({ p_tree: null, p_after: null, p_limit: 1000 });
  });

  it('refuses what the snapshot does not allow, before or by the database', async () => {
    const table = await tbl('DR-t', 'user_profiles');
    expect(table.status).toBe(400);
    expect((await table.json()).error).toBe('Unknown table: user_profiles');
    const tree = await tbl('DR-t', 'spectra', '?q=not-json');
    expect(tree.status).toBe(400);
    expect((await tree.json()).error).toBe('The q and after parameters must be valid JSON');
    const limit = await tbl('DR-t', 'spectra', '?limit=5000');
    expect(limit.status).toBe(400);
    expect((await limit.json()).error).toBe('limit must be an integer between 1 and 1000');
    expect(calls).toEqual([]);
    answer = { data: null, error: { code: '22023', message: 'catalog_query: objects has no column x' } };
    const res = await tbl('DR-t', 'objects');
    expect(res.status).toBe(400);
    expect((await res.json()).error).toContain('has no column');
  });

  it('404 when the release has no sealed snapshot (or is not published)', async () => {
    answer = { data: null, error: null };
    expect((await tbl('DR-t', 'spectra')).status).toBe(404);
  });
});

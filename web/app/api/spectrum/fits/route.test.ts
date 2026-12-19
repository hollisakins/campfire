// @vitest-environment node
// GET /api/spectrum/fits: a spectrum file's bytes for the in-browser reader,
// for a spectrum the caller can read (the `spectra` row, under RLS).
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));

const A = 'spectra/obs/t1_prism_1_spec.fits';
const state = vi.hoisted(() => ({ user: true as boolean, link: false, linkDownloads: false, front: null as string | null }));
const supabase = {
  from: (table: string) => {
    if (table !== 'spectra') throw new Error(`unexpected table ${table}`);
    let key = '';
    const chain = {
      select: () => chain,
      eq: (_c: string, v: string) => { key = v; return chain; },
      maybeSingle: async () => ({ data: key === A ? { spectrum_id: 1 } : null, error: null }),
    };
    return chain;
  },
};
vi.mock('@/lib/auth/identity', () => ({
  getRequestIdentity: async () => ({ user: state.user ? { id: 'u1' } : null, supabase }),
  getRequestPrincipal: async () => ({ access: { isLinkAccount: state.link } }),
}));
vi.mock('@/lib/auth/access-context', () => ({ linkMayDownload: () => state.linkDownloads }));
vi.mock('@/lib/server/cdn-front', () => ({ frontUrlFor: async (key: string) => (state.front ? `${state.front}/o/${key}` : null) }));
const streamed = vi.hoisted(() => [] as Array<[string, string | null]>);
vi.mock('@/lib/server/object-range', () => ({
  streamObjectRange: async (key: string, range: string | null) => {
    streamed.push([key, range]);
    return new Response('bytes', { status: 206 });
  },
}));

import { GET } from './route';

const get = (query: string, headers?: Record<string, string>) =>
  GET(new NextRequest(`http://x/api/spectrum/fits${query}`, { headers }));

beforeEach(() => {
  Object.assign(state, { user: true, link: false, linkDownloads: false, front: null });
  streamed.length = 0;
});

describe('GET /api/spectrum/fits', () => {
  it('streams the requested range of a readable spectrum', async () => {
    const res = await get(`?path=${encodeURIComponent(A)}`, { Range: 'bytes=0-2879' });
    expect(res.status).toBe(206);
    expect(streamed).toEqual([[A, 'bytes=0-2879']]);
  });

  it('names the delivery front, or none, on resolve', async () => {
    expect(await (await get(`?path=${encodeURIComponent(A)}&resolve=1`)).json()).toEqual({ url: null });
    state.front = 'https://front';
    const res = await get(`?path=${encodeURIComponent(A)}&resolve=1`);
    expect(await res.json()).toEqual({ url: `https://front/o/${A}` });
    expect(res.headers.get('Cache-Control')).toMatch(/^private/);
  });

  it('reads nothing for a spectrum the caller cannot read, nobody, or a link without downloads', async () => {
    expect((await get('?path=spectra/obs/other_spec.fits')).status).toBe(404);
    expect((await get('')).status).toBe(400);
    state.link = true;
    expect((await get(`?path=${encodeURIComponent(A)}`)).status).toBe(403);
    state.linkDownloads = true;
    expect((await get(`?path=${encodeURIComponent(A)}`)).status).toBe(206);
    state.user = false;
    expect((await get(`?path=${encodeURIComponent(A)}`)).status).toBe(401);
    expect(streamed).toHaveLength(1);
  });
});

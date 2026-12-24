// GET /api/v1/observations/<obs>/manifest: the live spectrum list with a
// presigned url per file. Live-only: a `dr` parameter is refused.
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));

const USER = 'user-uuid';
vi.mock('@/lib/api-auth', () => ({
  refuseNonInternal: async () => null,
  authenticateApiRequest: async () => ({ userId: USER, method: 'api_key', access: { isAdmin: false, isLinkAccount: false, accessibleSlugs: ['pub'] } }),
}));
vi.mock('@/lib/api-helpers', () => ({ getAccessiblePrograms: async () => ['pub'], isAdminUser: async () => false }));

const A = 'spectra/obs1/t1_prism_spec.fits';
const B = 'spectra/obs1/t2_prism_spec.fits';
const manifestRows = [
  { spectrum_id: 1, spectrum_name: 't1_prism', target_name: 't1', grating: 'PRISM', fits_path: A, file_hash: 'h1', file_size: 10, signal_to_noise: 5, cfpipe_version: '1' },
  { spectrum_id: 2, spectrum_name: 't2_prism', target_name: 't2', grating: 'PRISM', fits_path: B, file_hash: 'h2', file_size: 20, signal_to_noise: 6, cfpipe_version: '1' },
];
const tables: string[] = [];
vi.mock('@/lib/supabase/service', () => ({
  createServiceClient: () => {
    return {
      rpc: async () => ({ data: manifestRows, error: null }),
      from: (t: string) => {
        tables.push(t);
        const chain = {
          select: () => chain, eq: () => chain, in: () => chain, limit: () => chain, insert: () => chain,
          maybeSingle: async () => ({ data: t === 'targets' ? { program_slug: 'pub', field: 'f' } : { program_name: 'Pub' }, error: null }),
          then: (res: (v: unknown) => unknown) => Promise.resolve({ data: null, error: null }).then(res),
        };
        return chain;
      },
    };
  },
}));

const liveSigned = vi.fn(async (keys: string[]) => keys.map((k) => `https://live.example/${k}`));
vi.mock('@/lib/r2', () => ({ generateDownloadUrls: (keys: string[]) => liveSigned(keys) }));

import { GET } from './route';

function get(qs = '') {
  return GET(new NextRequest(`http://x/api/v1/observations/obs1/manifest${qs}`, { headers: { authorization: 'Bearer sk_t' } }),
    { params: Promise.resolve({ obs_name: 'obs1' }) });
}

beforeEach(() => {
  tables.length = 0;
  liveSigned.mockClear();
});

describe('GET /api/v1/observations/<obs>/manifest', () => {
  it('presigns the live keys', async () => {
    const res = await get();
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.spectra.map((s: { download_url: string }) => s.download_url)).toEqual([`https://live.example/${A}`, `https://live.example/${B}`]);
    expect(body.dr).toBeUndefined();
    expect(tables).toContain('targets');
  });

  it("names each spectrum by the database's keys", async () => {
    const body = await (await get()).json();
    expect(body.spectra[0]).toMatchObject({ spectrum_id: 1, spectrum_name: 't1_prism', target_name: 't1' });
    expect(body.spectra[0]).not.toHaveProperty('spectra_id');
    expect(body.spectra[0]).not.toHaveProperty('target_id');
    expect(body.target_count).toBe(2);
  });

  it('refuses a `dr` parameter before anything is read', async () => {
    const res = await get('?dr=DR-t');
    expect(res.status).toBe(400);
    expect((await res.json()).error).toBe('dr not supported');
    expect(tables).toEqual([]);
    expect(liveSigned).not.toHaveBeenCalled();
  });
});

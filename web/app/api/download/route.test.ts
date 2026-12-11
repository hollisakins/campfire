// GET/POST /api/download: the live file of a spectrum the caller can read
// (the `spectra` row, under RLS), and nothing for one they cannot.
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));

const rows: Record<string, { spectrum_id: number; target_name: string; fits_path: string }> = {
  'spectra/obs/t1_prism_spec.fits': { spectrum_id: 1, target_name: 't1', fits_path: 'spectra/obs/t1_prism_spec.fits' },
  'spectra/obs/t2_prism_spec.fits': { spectrum_id: 2, target_name: 't2', fits_path: 'spectra/obs/t2_prism_spec.fits' },
};
const supabase = {
  from: (table: string) => {
    if (table !== 'spectra') throw new Error(`unexpected table ${table}`);
    let keys: string[] = [];
    const chain = {
      select: () => chain,
      eq: (_c: string, v: string) => { keys = [v]; return chain; },
      in: (_c: string, vs: string[]) => { keys = vs; return chain; },
      single: async () => (rows[keys[0]] ? { data: rows[keys[0]], error: null } : { data: null, error: { message: 'none' } }),
      then: (res: (v: unknown) => unknown) => Promise.resolve({ data: keys.filter((k) => rows[k]).map((k) => rows[k]), error: null }).then(res),
    };
    return chain;
  },
};
vi.mock('@/lib/auth/identity', () => ({
  getRequestIdentity: async () => ({ user: { id: 'u1' }, supabase }),
  getRequestPrincipal: async () => ({ user: { id: 'u1' }, supabase, access: { isLinkAccount: false } }),
}));

const liveSigned = vi.fn(async (key: string) => `https://live.example/${key}`);
vi.mock('@/lib/r2', () => ({
  generateDownloadUrl: (key: string) => liveSigned(key),
  generateDownloadUrls: async (keys: string[]) => Promise.all(keys.map((k) => liveSigned(k))),
}));

const tracked: unknown[] = [];
vi.mock('@/lib/actions/download-tracking', () => ({
  trackDownload: async (p: unknown) => { tracked.push(p); },
  extractTargetIdFromFitsPath: async (p: string) => p.split('/').pop()?.split('_')[0] ?? null,
}));

import { GET, POST } from './route';

const A = 'spectra/obs/t1_prism_spec.fits';
const B = 'spectra/obs/t2_prism_spec.fits';

beforeEach(() => {
  liveSigned.mockClear();
  tracked.length = 0;
});

describe('GET /api/download', () => {
  it('presigns the live key of a spectrum the caller can read', async () => {
    const res = await GET(new NextRequest(`http://x/api/download?path=${encodeURIComponent(A)}`));
    expect(res.status).toBe(200);
    expect((await res.json()).url).toBe(`https://live.example/${A}`);
    expect(tracked).toHaveLength(1);
  });

  it('answers 404 for a path with no readable spectrum, and presigns nothing', async () => {
    const res = await GET(new NextRequest('http://x/api/download?path=spectra/obs/none_spec.fits'));
    expect(res.status).toBe(404);
    expect(liveSigned).not.toHaveBeenCalled();
    expect(tracked).toHaveLength(0);
  });

  it('ignores a `dr` parameter: the file is the live one', async () => {
    const res = await GET(new NextRequest(`http://x/api/download?path=${encodeURIComponent(A)}&dr=DR-t`));
    expect((await res.json()).url).toBe(`https://live.example/${A}`);
  });
});

describe('POST /api/download', () => {
  const post = (paths: string[]) =>
    POST(new NextRequest('http://x/api/download', { method: 'POST', body: JSON.stringify({ paths }), headers: { 'content-type': 'application/json' } }));

  it('presigns every requested file the caller can read', async () => {
    const res = await post([A, B]);
    expect(res.status).toBe(200);
    const { urls } = await res.json();
    expect(urls).toEqual({ [A]: `https://live.example/${A}`, [B]: `https://live.example/${B}` });
    expect(tracked[0]).toMatchObject({ fileCount: 2 });
  });

  it('is a 403 when any requested file is not readable', async () => {
    const res = await post([A, 'spectra/obs/none_spec.fits']);
    expect(res.status).toBe(403);
    expect(liveSigned).not.toHaveBeenCalled();
  });
});

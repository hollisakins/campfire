// @vitest-environment node
// GET /api/catalog/<kind>/<tag>/...: a release and its proprietary data carry
// no photometry, so the routes serve none (no P(z) path, no bands).
import path from 'node:path';
import { describe, expect, it, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));
vi.mock('@/lib/r2', () => ({ generateDownloadUrl: async () => 'https://signed' }));
vi.mock('@/lib/server/sidecar-stream', () => ({ streamSidecar: async () => ({ status: 'missing' }) }));
vi.mock('@/lib/server/cdn-front', () => ({ cdnFrontBase: () => null, frontUrlFor: async (k: string) => `https://front/o/${k}` }));
const ranges = vi.hoisted(() => [] as string[]);
vi.mock('@/lib/server/object-range', () => ({
  streamObjectRange: async (key: string, range: string | null) => { ranges.push(`key ${key} ${range}`); return new Response('', { status: 206 }); },
}));
vi.mock('@/lib/server/dr-files', () => ({
  publicFrontUrls: async (keys: string[]) => new Map(keys.map((k) => [k, `https://front/o/${k}`])), releaseFrontUrls: async () => new Map(),
  archivedMember: () => null, canonicalOrNull: (k: string) => k,
}));

const opened = vi.hoisted(() => ({ catalog: null as unknown }));
vi.mock('@/lib/server/sources', () => ({ openCatalog: async () => ({ ok: true, catalog: opened.catalog }) }));

import { fakeReader, goldenTables } from '@/lib/server/sources/fake-reader';
import { spectroscopy1 } from '@/lib/server/sources/spectroscopy1';
import { workspace1 } from '@/lib/server/sources/workspace1';
import { GET } from './route';

const GOLDEN = path.resolve(__dirname, '../../../../../../../python/tests/data/golden/spectroscopy');

function get(kind: 'release' | 'snapshot', route: string, query = '') {
  return GET(new NextRequest(`http://x/api/catalog/${kind}/DR-t/${route}${query}`), {
    params: Promise.resolve({ kind, tag: 'DR-t', path: route.split('/') }),
  });
}

describe('the catalog routes of a release and its proprietary data', () => {
  for (const kind of ['release', 'snapshot'] as const) {
    it(`${kind}: no P(z) path, and no bands among the filter options`, async () => {
      const reader = kind === 'release' ? fakeReader('release', goldenTables(GOLDEN)) : fakeReader('snapshot', {});
      opened.catalog = { kind, tag: 'DR-t', reader, adapter: kind === 'release' ? spectroscopy1(reader) : workspace1(reader), hasSnapshot: false };
      const pz = await get(kind, 'photometry-pz', '?object_name=J1');
      expect(pz.status).toBe(404);
      const options = await get(kind, 'filter-options');
      expect(options.status).toBe(200);
      expect((await options.json()).photometry_bands).toEqual([]);
      expect(reader.calls).toEqual([]);
    });
  }
});

describe('a spectrum file for the in-browser reader', () => {
  const PUB = `public/${'a'.repeat(64)}/pub_spec.fits`;
  const files: Record<string, { url: string } | { key: string }> = {
    'pub_spec.fits': { url: `https://download.example/${PUB}` },     // a release's public download address
    'odd_spec.fits': { url: 'https://elsewhere.example/odd_spec.fits' },
    'own_spec.fits': { key: 'spectra/own_spec.fits' },
  };
  const fitsOf = async (p: string) => files[p] ?? null;
  const getFits = (query: string, range?: string) =>
    GET(new NextRequest(`http://x/api/catalog/release/DR-t/spectrum/fits${query}`, { headers: range ? { Range: range } : {} }), {
      params: Promise.resolve({ kind: 'release', tag: 'DR-t', path: ['spectrum', 'fits'] }),
    });

  it('reads the stored object: a front url to read, and the range streamed as the fallback', async () => {
    opened.catalog = { kind: 'release', tag: 'DR-t', reader: {}, adapter: { fits: fitsOf }, hasSnapshot: false };
    // never the public download address, which redirects through a signed-in route
    expect(await (await getFits('?path=pub_spec.fits&resolve=1')).json()).toEqual({ url: `https://front/o/${PUB}` });
    expect(await (await getFits('?path=own_spec.fits&resolve=1')).json()).toEqual({ url: 'https://front/o/spectra/own_spec.fits' });
    ranges.length = 0;
    expect((await getFits('?path=pub_spec.fits', 'bytes=0-9')).status).toBe(206);
    expect((await getFits('?path=own_spec.fits', 'bytes=5-9')).status).toBe(206);
    expect(ranges).toEqual([`key ${PUB} bytes=0-9`, 'key spectra/own_spec.fits bytes=5-9']);
    expect((await getFits('?path=odd_spec.fits&resolve=1')).status).toBe(404);
    expect((await getFits('?path=none_spec.fits')).status).toBe(404);
  });
});

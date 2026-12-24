// @vitest-environment node
// GET /api/tile-thumbnail: the answers around the render. A field without a
// visible map has no cutout; one whose map cannot be read now is a temporary
// error that nothing may cache, unless the cutout is already stored.
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));

const V = '2026-09-04T00:00:00+00:00';
const state = vi.hoisted(() => ({
  resolved: { source: null, failed: false } as { source: null | { isPublic: boolean; datasetVersion: string }; failed: boolean },
  stored: false,
  renderFails: false,
}));
const written = vi.hoisted(() => [] as string[]);

const supabase = {
  from: () => {
    const chain = {
      select: () => chain,
      eq: () => chain,
      maybeSingle: async () => ({ data: { ra: 150.1, dec: 2.2, field: 'cosmos', programs: ['open'] }, error: null }),
    };
    return chain;
  },
};
vi.mock('@/lib/auth/identity', () => ({ getRequestIdentity: async () => ({ user: { id: 'u1' }, supabase }) }));
vi.mock('@/lib/supabase/service', () => ({ createServiceClient: () => supabase }));
vi.mock('@/lib/server/public-programs', () => ({
  publicProgramSlugs: async () => ['open'],
  catalogIsPublic: () => true,
}));
vi.mock('@/lib/asset-version', () => ({
  getAssetVersions: async () => ({ byField: { cosmos: 'abc' }, fitsglDatasetVersions: { cosmos: V }, global: 'g' }),
}));
vi.mock('@/lib/cutout/source', async (original) => ({
  ...(await original<typeof import('@/lib/cutout/source')>()),
  resolveFieldCutoutSourceResult: async () => state.resolved,
}));
vi.mock('@/lib/cutout/display', () => ({
  renderDisplayCutoutPng: async () => {
    if (state.renderFails) throw new Error('tile host down');
    return Buffer.from('png');
  },
}));
vi.mock('@/lib/cutout/store', () => ({
  snapFov: (f: number) => f,
  storeSizeFor: (s: number) => s,
  cutoutStoreFor: () => ({ key: 'cutouts/k.png', url: 'https://tiles.example/cutouts/k.png' }),
  cutoutStoreHas: async () => state.stored,
  storeCutoutInBackground: (key: string) => { written.push(key); },
}));

import { GET } from './route';

const get = () => GET(new NextRequest('http://x/api/tile-thumbnail?object_name=o1&size=64&fov=5'));

beforeEach(() => {
  Object.assign(state, { resolved: { source: { isPublic: true, datasetVersion: V }, failed: false }, stored: false, renderFails: false });
  written.length = 0;
  vi.spyOn(console, 'error').mockImplementation(() => {});
});

describe('GET /api/tile-thumbnail', () => {
  it('renders and stores a cutout of a public map', async () => {
    const res = await get();
    expect(res.status).toBe(200);
    expect(res.headers.get('Cache-Control')).toMatch(/^private, max-age=/);
    expect(written).toEqual(['cutouts/k.png']);
  });

  it('answers 404 for a field without a visible map', async () => {
    state.resolved = { source: null, failed: false };
    expect((await get()).status).toBe(404);
    expect(written).toEqual([]);
  });

  it('serves a stored cutout while the map cannot be read, else a 503 no cache keeps', async () => {
    state.resolved = { source: null, failed: true };
    const missing = await get();
    expect(missing.status).toBe(503);
    expect(missing.headers.get('Cache-Control')).toBe('no-store');

    state.stored = true;
    const stored = await get();
    expect(stored.status).toBe(302);
    expect(stored.headers.get('Location')).toBe('https://tiles.example/cutouts/k.png');
  });

  it('stores nothing from a failed render, a draft map, or a map deployed since the version was read', async () => {
    state.renderFails = true;
    const failed = await get();
    expect(failed.status).toBe(500);
    expect(failed.headers.get('Cache-Control')).toBe('no-store');

    state.renderFails = false;
    state.resolved = { source: { isPublic: false, datasetVersion: V }, failed: false };
    expect((await get()).headers.get('Cache-Control')).toBe('private, no-store');

    state.resolved = { source: { isPublic: true, datasetVersion: 'newer' }, failed: false };
    expect((await get()).status).toBe(200);
    expect(written).toEqual([]);
  });
});

// @vitest-environment node
// GET /api/catalog/<kind>/<tag>/...: a release and its proprietary data carry
// no photometry, so the routes serve none (no P(z) path, no bands).
import path from 'node:path';
import { describe, expect, it, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));
vi.mock('@/lib/r2', () => ({ generateDownloadUrl: async () => 'https://signed' }));
vi.mock('@/lib/server/sidecar-stream', () => ({ streamSidecar: async () => ({ status: 'missing' }) }));
vi.mock('@/lib/server/cdn-front', () => ({ cdnFrontBase: () => null }));
vi.mock('@/lib/server/dr-files', () => ({
  publicFrontUrls: async () => new Map(), releaseFrontUrls: async () => new Map(),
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

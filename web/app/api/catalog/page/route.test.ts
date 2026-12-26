// @vitest-environment node
import { NextRequest } from 'next/server';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { releaseSource } from '@/lib/sources/source';

vi.mock('server-only', () => ({}));
let access: { canReadLive: boolean } | null;
vi.mock('@/lib/auth/identity', () => ({ getRequestPrincipal: async () => (access ? { access } : null) }));
vi.mock('@/lib/server/newest-release', () => ({
  newestRelease: async (of?: { field: string }) => (of ? (of.field === 'cosmos' ? releaseSource('cosmos-v1') : null) : releaseSource('nirspec-v2')),
}));
vi.mock('@/lib/server/objects', () => ({ loadObjectMetadata: async (name: string) => (name === 'live-only' || name === 'both' ? {} : null) }));
vi.mock('@/lib/server/programs', () => ({ getProgramsOverview: async () => ({ programs: [{ program_slug: 'glass' }] }) }));
vi.mock('@/lib/server/sources', () => ({
  openCatalog: async (_kind: string, tag: string) => (tag === 'gone' ? { ok: false, status: 404 } : {
    ok: true,
    catalog: { reader: {
      query: async (_table: string, { tree }: { tree: { v: string } }) => ({ rows: tree.v === 'both' ? [{ object_name: 'both' }] : [] }),
      summary: async () => ({ programs: [{ slug: 'glass-old' }] }),
    } },
  }),
}));

import { GET } from './route';

const ask = async (to: string, path: string, query = '') => {
  const res = await GET(new NextRequest(`http://x/api/catalog/page?${new URLSearchParams({ to, path, query })}`));
  return res.ok ? (await res.json()).href : res.status;
};
beforeEach(() => { access = { canReadLive: false }; });

describe('GET /api/catalog/page', () => {
  it('needs an account and a catalog it knows', async () => {
    expect(await ask('release:../x', '/nirspec')).toBe(400);
    access = null;
    expect(await ask('live', '/nirspec')).toBe(401);
  });

  it('is the page where the other catalog has it, and null where it does not', async () => {
    expect(await ask('release:t-1', '/nirspec/objects/both', 'sort=ra')).toBe('/releases/t-1/browse/objects/both?sort=ra');
    expect(await ask('release:t-1', '/nirspec/objects/live-only')).toBeNull();
    expect(await ask('release:gone', '/nirspec/objects/both')).toBeNull();
    expect(await ask('live', '/releases/t-1/browse/objects/live-only')).toBe('/nirspec/objects/live-only');
    expect(await ask('live', '/releases/t-1/browse/metadata/programs/glass-old')).toBeNull();
    expect(await ask('live', '/releases/t-1/browse/metadata/programs/glass')).toBe('/nirspec/metadata/programs/glass');
    expect(await ask('snapshot:t-1', '/releases/t-1/browse/metadata/programs/glass-old')).toBe('/snapshots/t-1/metadata/programs/glass-old');
  });

  it('is the newest release for an account that does not read live, and nothing for one that does', async () => {
    expect(await ask('newest', '/nirspec', 'q=1')).toBe('/releases/nirspec-v2/browse?q=1');
    expect(await ask('newest', '/nirspec/objects/both')).toBe('/releases/nirspec-v2/browse/objects/both');
    expect(await ask('newest', '/nirspec/objects/live-only')).toBeNull();
    expect(await ask('newest', '/imaging/cosmos')).toBe('/releases/cosmos-v1/browse');
    expect(await ask('newest', '/imaging/uds')).toBeNull();
    for (const p of ['/nirspec/tags', '/inspect', '/imaging', 'https://elsewhere.org']) expect(await ask('newest', p), p).toBeNull();
    access = { canReadLive: true };
    expect(await ask('newest', '/nirspec')).toBeNull();
  });
});

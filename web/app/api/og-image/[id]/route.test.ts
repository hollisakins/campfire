// Link previews go to anybody who asks: the image and the page's tags describe
// published objects of public programs, and nothing while the live catalog is
// kept to internal accounts.
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));
vi.mock('@/lib/auth/identity', () => ({ getRequestIdentity: async () => ({ user: null, supabase: null }) }));
vi.mock('@/lib/auth/access-context', () => ({ getAccessContext: async () => ({ accessibleSlugs: [] }) }));
vi.mock('@/lib/cutout/source', () => ({ resolveFieldCutoutSourceResult: async () => ({ source: {}, failed: false }), sourceMatchesDatasetVersion: () => true }));
vi.mock('@/lib/cutout/display', () => ({ renderDisplayCutoutPng: async () => Buffer.from('png') }));
vi.mock('@/lib/asset-version', () => ({ getAssetVersions: async () => ({ byField: {}, fitsglDatasetVersions: {} }) }));
vi.mock('@/lib/cutout/store', () => ({ cutoutStoreFor: () => null, cutoutStoreRead: async () => null, storeCutoutInBackground: () => {} }));

let restricted: { data: boolean | null; error: unknown };
const objects = [
  { object_name: 'PUBLIC', programs: ['pub', 'secret'], redshift: 5, field: 'uds', ra: 1, dec: 1 },
  { object_name: 'SECRET', programs: ['secret'], redshift: 9, field: 'uds', ra: 1, dec: 1 },
];
function from(table: string) {
  let rows: Record<string, unknown>[] = table === 'programs' ? [{ program_slug: 'pub' }] : table === 'objects' ? objects : [];
  const one = async () => ({ data: rows[0] ?? null, error: null });
  const q = {
    select: () => q,
    is: () => q,
    in: () => q,
    eq: (col: string, v: unknown) => { if (col === 'object_name') rows = rows.filter((r) => r[col] === v); return q; },
    overlaps: (col: string, v: string[]) => { rows = rows.filter((r) => (r[col] as string[]).some((x) => v.includes(x))); return q; },
    single: one,
    maybeSingle: one,
    then: (done: (r: unknown) => unknown) => Promise.resolve({ data: rows, error: null }).then(done),
  };
  return q;
}
vi.mock('@/lib/supabase/service', () => ({ createServiceClient: () => ({ from, rpc: async () => restricted }) }));

import { GET } from './route';
import { loadObjectMetadata } from '@/lib/server/objects';

const image = async (name: string) =>
  (await GET(new NextRequest(`http://localhost/api/og-image/${name}?kind=object`), { params: Promise.resolve({ id: name }) })).status;

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
  restricted = { data: false, error: null };
});

describe('link previews', () => {
  it('describe an object of a public program', async () => {
    expect(await image('PUBLIC')).toBe(200);
    expect(await loadObjectMetadata('PUBLIC')).toEqual({ object_name: 'PUBLIC', redshift: 5, field: 'uds' });
  });

  it('say nothing of a proprietary object', async () => {
    expect(await image('SECRET')).toBe(404);
    expect(await loadObjectMetadata('SECRET')).toBeNull();
  });

  it('say nothing of any object while the live catalog is kept to internal accounts', async () => {
    restricted = { data: true, error: null };
    expect(await image('PUBLIC')).toBe(404);
    expect(await loadObjectMetadata('PUBLIC')).toBeNull();
  });

  it('say nothing when the switch cannot be read', async () => {
    restricted = { data: null, error: { message: 'down' } };
    expect(await image('PUBLIC')).toBe(503);
    expect(await loadObjectMetadata('PUBLIC')).toBeNull();
  });
});

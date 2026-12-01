// /api/dr/file: one export file of a release for a signed-in browser. Same
// visibility rule as the bearer files route; anything else is a 404.
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));
vi.mock('@/lib/dr-pages', () => ({ drPagesMode: () => 'all', drPagesAccess: (_m: string, v: { signedIn: boolean }) => (v.signedIn ? 'show' : 'not-found') }));

let signedIn = true;
vi.mock('@/lib/auth/identity', () => ({
  getRequestPrincipal: async () => (signedIn
    ? { user: { id: 'u1' }, supabase: {}, access: { isAdmin: false, isLinkAccount: false, accessibleSlugs: ['glass'] } }
    : null),
}));
vi.mock('@/lib/supabase/service', () => ({ createServiceClient: () => ({}) }));

let visible = true;
vi.mock('@/lib/server/dr-releases', () => ({
  getRelease: async () => (visible ? { tag: 'nirspec-v1.0', components: ['nirspec'] } : null),
}));

type Row = { stream: string; partition: string; storage_key: string | null; state: string };
let ledger: Row[] = [];
vi.mock('@/lib/server/dr-exports', async (orig) => ({
  ...(await orig<typeof import('@/lib/server/dr-exports')>()),
  fetchLedger: async () => ledger,
}));
vi.mock('@/lib/storage', () => ({ getS3ClientForBackend: () => ({}), getBucketNameForBackend: () => 'campfire-data' }));
vi.mock('@aws-sdk/s3-request-presigner', () => ({
  getSignedUrl: async (_c: unknown, cmd: { input: { Key: string; ResponseContentDisposition: string } }) =>
    `https://osn.example/${cmd.input.Key}?cd=${encodeURIComponent(cmd.input.ResponseContentDisposition)}`,
}));
vi.mock('@aws-sdk/client-s3', () => ({ GetObjectCommand: class { input: unknown; constructor(input: unknown) { this.input = input; } } }));

import { exportDownloadName } from '@/lib/dr-releases';
import { GET } from './route';

const url = (stream: string, scope: string, tag = 'nirspec-v1.0') =>
  new NextRequest(`http://x/api/dr/file?tag=${tag}&stream=${stream}&scope=${encodeURIComponent(scope)}`);

beforeEach(() => {
  signedIn = true;
  visible = true;
  ledger = [
    { stream: 'spectra', partition: 'glass', storage_key: 'dr/nirspec-v1.0/export/spectra/glass.parquet', state: 'ready' },
    { stream: 'spectra', partition: 'secret', storage_key: 'dr/nirspec-v1.0/export/spectra/secret.parquet', state: 'ready' },
    { stream: 'objects', partition: 'glass', storage_key: null, state: 'building' },
  ];
});

describe('GET /api/dr/file', () => {
  it('redirects to a named, presigned copy of a file the viewer may read', async () => {
    const res = await GET(url('spectra', 'glass'));
    expect(res.status).toBe(302);
    const location = res.headers.get('location') ?? '';
    expect(location).toContain('dr/nirspec-v1.0/export/spectra/glass.parquet');
    expect(decodeURIComponent(location)).toContain('filename="nirspec-v1.0_spectra_glass.parquet"');
    expect(res.headers.get('cache-control')).toContain('private');
  });
  it('is a 404 for another program, a file not built, an unknown file, a hidden release, or no session', async () => {
    expect((await GET(url('spectra', 'secret'))).status).toBe(404);
    expect((await GET(url('objects', 'glass'))).status).toBe(404);
    expect((await GET(url('lines', 'glass'))).status).toBe(404);
    expect((await GET(url('spectra', 'glass', '..'))).status).toBe(404);
    visible = false;
    expect((await GET(url('spectra', 'glass'))).status).toBe(404);
    visible = true;
    signedIn = false;
    expect((await GET(url('spectra', 'glass'))).status).toBe(404);
  });
  it('names the download after the release, table and scope', () => {
    expect(exportDownloadName('cosmos-v1.3', 'nircam_images', 'nircam/cosmos', 'dr/x/y.parquet'))
      .toBe('cosmos-v1.3_nircam_images_nircam-cosmos.parquet');
  });
});

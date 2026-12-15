// /api/dr/bundle: the release bundle, redirected to the archive the release recorded. It is the
// release's data: any account (a cookie session or a bearer key), signed out only while the
// database serves a release's data signed out (release_data_signed_out).
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));
let mode = 'public';
vi.mock('@/lib/dr-pages', async () => ({
  ...(await vi.importActual<typeof import('@/lib/dr-pages')>('@/lib/dr-pages')),
  drPagesMode: () => mode,
}));
let signedOutOpen = false;
vi.mock('@/lib/supabase/service', () => ({
  createServiceClient: () => ({ rpc: async () => ({ data: signedOutOpen, error: null }) }),
}));
vi.mock('@/lib/api-auth', () => ({
  authenticateApiRequest: async (req: NextRequest) => (req.headers.get('authorization') === 'Bearer sk_ok'
    ? { userId: 'u2', access: { isAdmin: false, isLinkAccount: false } }
    : null),
}));
vi.mock('@/lib/server/caller-client', () => ({ callerClient: async () => ({}) }));
let signedIn = false;
vi.mock('@/lib/auth/identity', () => ({
  getRequestPrincipal: async () => (signedIn ? { supabase: {}, access: { isAdmin: false, isLinkAccount: false } } : null),
}));
const SHA = 'ab'.repeat(32);
vi.mock('@/lib/server/dr-releases', () => ({
  releaseViewer: async (p: unknown) => ({ supabase: {}, signedIn: p !== null }),
  getReadableRelease: async () => ({
    tag: 'nirspec-v1.0', state: 'published',
    bundle: { storage_key: `dr/nirspec-v1.0/bundle/${SHA.slice(0, 16)}/campfire-nirspec-v1.0.tar.gz`, sha256: `sha256:${SHA}`, size_bytes: 10 },
  }),
}));
vi.mock('@aws-sdk/s3-request-presigner', () => ({
  getSignedUrl: async (_c: unknown, cmd: { input: { Key: string } }) => `https://osn.example/${cmd.input.Key}`,
}));
vi.mock('@/lib/storage', () => ({ getBucketNameForBackend: () => 'data', getS3ClientForBackend: () => ({}) }));
vi.mock('@aws-sdk/client-s3', () => ({ GetObjectCommand: class { input: unknown; constructor(input: unknown) { this.input = input; } } }));

import { GET } from './route';
import { resetReleaseDataMemo } from '@/lib/server/release-data';

const get = (token?: string) =>
  GET(new NextRequest('http://x/api/dr/bundle?tag=nirspec-v1.0', { headers: token ? { authorization: `Bearer ${token}` } : {} }));

beforeEach(() => {
  mode = 'public';
  signedIn = false;
  signedOutOpen = false;
  resetReleaseDataMemo();
});

describe('GET /api/dr/bundle', () => {
  it('signed out, a 401 while a release\'s data needs an account', async () => {
    const res = await get();
    expect(res.status).toBe(401);
    expect((await res.json()).error).toBe('Sign in to access the data of this release.');
  });

  it('any account gets the bundle: a cookie session or a bearer key', async () => {
    signedIn = true;
    let res = await get();
    expect(res.status).toBe(302);
    expect(res.headers.get('location')).toContain('campfire-nirspec-v1.0.tar.gz');
    signedIn = false;
    res = await get('sk_ok');
    expect(res.status).toBe(302);
    expect((await get('sk_bad')).status).toBe(401);
  });

  it('the switch open, signed out where the pages are public', async () => {
    signedOutOpen = true;
    expect((await get()).status).toBe(302);
    mode = 'all';
    expect((await get()).status).toBe(404);
  });
});

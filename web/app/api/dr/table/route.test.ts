// /api/dr/table: one table of a release, redirected to the file built with it.
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));
let mode = 'all';
vi.mock('@/lib/dr-pages', async (original) => ({
  ...(await original<typeof import('@/lib/dr-pages')>()),
  drPagesMode: () => mode,
  drPagesAccess: (m: string, v: { signedIn: boolean }) => (m === 'public' || v.signedIn ? 'show' : 'not-found'),
}));

// the database's switch (release_data_signed_out), read by lib/server/release-data
let signedOutOpen = false;
vi.mock('@/lib/supabase/service', () => ({
  createServiceClient: () => ({ rpc: async () => ({ data: signedOutOpen, error: null }) }),
}));

// a bearer credential (a script): valid for `sk_ok`, read as that account
vi.mock('@/lib/api-auth', () => ({
  authenticateApiRequest: async (req: NextRequest) => (req.headers.get('authorization') === 'Bearer sk_ok'
    ? { userId: 'u2', access: { isAdmin: false, isLinkAccount: false } }
    : null),
}));
vi.mock('@/lib/server/caller-client', () => ({ callerClient: async () => ({ caller: true }) }));

let signedIn = true;
vi.mock('@/lib/auth/identity', () => ({
  getRequestPrincipal: async () => (signedIn
    ? { user: { id: 'u1' }, supabase: {}, access: { isAdmin: false, isLinkAccount: false, accessibleSlugs: ['glass', 'jades'] } }
    : null),
}));
let release: unknown = null;
vi.mock('@/lib/server/dr-releases', () => ({
  releaseViewer: async (p: unknown) => ({ supabase: {}, signedIn: p !== null }),
  // as the policies: a signed-out visitor reads a published or retired release only
  getReadableRelease: async (viewer: { signedIn: boolean }) => {
    const state = (release as { state?: string } | null)?.state;
    return !viewer.signedIn && state !== 'published' && state !== 'retired' ? null : release;
  },
}));
vi.mock('@aws-sdk/s3-request-presigner', () => ({
  getSignedUrl: async (_c: unknown, cmd: { input: { Key: string; ResponseContentDisposition: string } }) =>
    `https://osn.example/${cmd.input.Key}?cd=${encodeURIComponent(cmd.input.ResponseContentDisposition)}`,
}));
const read: string[] = [];
vi.mock('@/lib/storage', () => ({
  getDataBucket: () => 'data',
  getDataClient: () => ({ send: async (cmd: { input: { Key: string } }) => { read.push(cmd.input.Key); return {}; } }),
}));
vi.mock('@aws-sdk/client-s3', () => ({ GetObjectCommand: class { input: unknown; constructor(input: unknown) { this.input = input; } } }));

import { GET } from './route';
import { resetReleaseDataMemo } from '@/lib/server/release-data';

const SHA = 'ab'.repeat(8);
const table = (name: string) => ({ storage_key: `dr/nirspec-v1.0/bundle/${SHA}/nirspec-v1.0_${name}.ecsv.gz`, size_bytes: 10, rows: 2 });
const get = (query: string, token?: string) =>
  GET(new NextRequest(`http://x/api/dr/table?${query}`, { headers: token ? { authorization: `Bearer ${token}` } : {} }));

beforeEach(() => {
  signedIn = true;
  mode = 'all';
  signedOutOpen = false;
  resetReleaseDataMemo();
  read.length = 0;
  release = { tag: 'nirspec-v1.0', state: 'published', components: ['nirspec'], bundle: { tables: { objects: table('objects'), files: table('files') } } };
});

describe('GET /api/dr/table', () => {
  it('redirects to the table built with the release, named for the release', async () => {
    const res = await get('tag=nirspec-v1.0&stream=objects');
    expect(res.status).toBe(302);
    const to = res.headers.get('location') ?? '';
    expect(to).toContain(`dr/nirspec-v1.0/bundle/${SHA}/nirspec-v1.0_objects.ecsv.gz`);
    expect(decodeURIComponent(to)).toContain('filename="nirspec-v1.0_objects.ecsv.gz"');
    expect(res.headers.get('cache-control')).toBe('private, no-store');
    // nothing is read or built here
    expect(read).toEqual([]);
  });

  it('the file list answers to its table name and to its stream name', async () => {
    for (const name of ['files', 'manifest']) {
      const res = await get(`tag=nirspec-v1.0&stream=${name}`);
      expect(res.headers.get('location')).toContain('nirspec-v1.0_files.ecsv.gz');
    }
  });

  it('the emission lines are their own table', async () => {
    release = { tag: 'nirspec-v1.0', components: ['nirspec'], bundle: { tables: { lines: table('lines') } } };
    const res = await get('tag=nirspec-v1.0&stream=lines');
    expect(res.headers.get('location')).toContain('nirspec-v1.0_lines.ecsv.gz');
  });

  it("an observation's pointings and a field release's mosaic tables are tables too", async () => {
    release = { tag: 'nirspec-v1.0', components: ['nirspec'], bundle: { tables: {
      pointings: table('pointings'), mosaics: table('mosaics'), mosaic_inputs: table('mosaic_inputs') } } };
    for (const name of ['pointings', 'mosaics', 'mosaic_inputs']) {
      const res = await get(`tag=nirspec-v1.0&stream=${name}`);
      expect(res.status, name).toBe(302);
      expect(res.headers.get('location')).toContain(`nirspec-v1.0_${name}.ecsv.gz`);
    }
  });

  it('is not found for a table the release was not built with, an unknown table, a bad tag or a hidden release', async () => {
    expect((await get('tag=nirspec-v1.0&stream=spectra')).status).toBe(404);
    expect((await get('tag=nirspec-v1.0&stream=nope')).status).toBe(404);
    expect((await get('tag=..&stream=objects')).status).toBe(404);
    release = null;
    expect((await get('tag=nirspec-v1.0&stream=objects')).status).toBe(404);
  });

  it('takes no scope: there is one file per table', async () => {
    const res = await get('tag=nirspec-v1.0&stream=objects&scope=spurs');
    expect(res.headers.get('location')).toContain('nirspec-v1.0_objects.ecsv.gz');
  });

  it('is not found signed out', async () => {
    signedIn = false;
    expect((await get('tag=nirspec-v1.0&stream=objects')).status).toBe(404);
  });

  it('the pages public, a signed-out visitor is asked to sign in while a release\'s data needs an account', async () => {
    signedIn = false;
    mode = 'public';
    const res = await get('tag=nirspec-v1.0&stream=objects');
    expect(res.status).toBe(401);
    expect(res.headers.get('cache-control')).toBe('private, no-store');
    expect((await res.json()).error).toBe('Sign in to access the data of this release.');
    signedIn = true;
    expect((await get('tag=nirspec-v1.0&stream=objects')).status).toBe(302);
    // a script's bearer key is an account; a bad one is a 401
    signedIn = false;
    expect((await get('tag=nirspec-v1.0&stream=objects', 'sk_ok')).status).toBe(302);
    expect((await get('tag=nirspec-v1.0&stream=objects', 'sk_bad')).status).toBe(401);
  });

  it('the switch open and the pages public, a signed-out visitor gets a published release\'s table and nothing unpublished', async () => {
    signedOutOpen = true;
    signedIn = false;
    expect((await get('tag=nirspec-v1.0&stream=objects')).status).toBe(404);      // pages still need an account
    mode = 'public';
    expect((await get('tag=nirspec-v1.0&stream=objects')).status).toBe(302);
    release = { ...(release as object), state: 'ready' };
    expect((await get('tag=nirspec-v1.0&stream=objects')).status).toBe(404);
    signedIn = true;                                                                // an admin's own read still decides for them
    expect((await get('tag=nirspec-v1.0&stream=objects')).status).toBe(302);
  });
});

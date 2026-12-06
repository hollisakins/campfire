// /api/dr/file/<key>: a file of the archive's public pool, signed out.
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { NextRequest } from 'next/server';

let mode = 'public';
vi.mock('@/lib/dr-pages', async () => ({
  ...(await vi.importActual<typeof import('@/lib/dr-pages')>('@/lib/dr-pages')),
  drPagesMode: () => mode,
}));
type Principal = { access: { isAdmin: boolean; isLinkAccount: boolean } } | null;
let principal: Principal = null;
let principalReads = 0;
vi.mock('@/lib/auth/identity', () => ({ getRequestPrincipal: async () => { principalReads += 1; return principal; } }));
const signed: string[] = [];
const methods: string[] = [];
vi.mock('@aws-sdk/s3-request-presigner', () => ({
  getSignedUrl: async (_c: unknown, cmd: { method: string; input: { Bucket: string; Key: string } }) => {
    signed.push(cmd.input.Key);
    methods.push(cmd.method);
    return `https://osn.example/${cmd.input.Bucket}/${cmd.input.Key}?sig=${cmd.method}`;
  },
}));
vi.mock('@/lib/storage', () => ({ getBucketNameForBackend: () => 'data', getS3ClientForBackend: () => ({}) }));
vi.mock('@aws-sdk/client-s3', () => {
  const command = (method: string) => class { method = method; input: unknown; constructor(input: unknown) { this.input = input; } };
  return { GetObjectCommand: command('GET'), HeadObjectCommand: command('HEAD') };
});

import { GET, HEAD } from './route';

const HEX = 'ab'.repeat(32);
const REL = 'products/nirspec/ceers1/ceers1_prism_clear_7_spec.fits';
// GET and HEAD are one handler: the request's method tells them apart
const call = (key: string, method: 'GET' | 'HEAD' = 'GET') =>
  (method === 'HEAD' ? HEAD : GET)(new NextRequest(`http://x/api/dr/file/${key}`, { method }),
    { params: Promise.resolve({ key: key.split('/') }) });

beforeEach(() => {
  mode = 'public';
  principal = null;
  principalReads = 0;
  signed.length = 0;
  methods.length = 0;
});

describe('GET /api/dr/file', () => {
  it('redirects a public-pool key to a link in the object store, with no account', async () => {
    for (const method of ['GET', 'HEAD'] as const) {
      const res = await call(`public/${HEX}/${REL}`, method);
      expect(res.status).toBe(302);
      // the link is signed for the method that will follow it
      expect(res.headers.get('location')).toBe(`https://osn.example/data/public/${HEX}/${REL}?sig=${method}`);
      expect(res.headers.get('cache-control')).toBe('public, max-age=300');
    }
    expect(methods).toEqual(['GET', 'HEAD']);
    expect(principalReads).toBe(0);      // public: the key decides, no account is looked at
  });

  it('answers no other key: the private pool, a live key, a malformed one', async () => {
    for (const key of [
      `archive/${HEX}/${REL}`,                         // the private pool
      `data/${REL}`,                                   // a live object
      `public/${HEX}`,                                 // no file
      `public/short/${REL}`,                           // not a sha256
      `public/${HEX}/products/nirspec/../../x`,        // traversal
      `public/${HEX}/not/a/product.bin`,               // not a release product
      `dr/nirspec-v1.0/bundle/${HEX.slice(0, 16)}/x.tar.gz`,
    ]) {
      const res = await call(key);
      expect(res.status, key).toBe(404);
    }
    expect(signed).toEqual([]);
  });

  it('before the pages are public, answers only the accounts the pages admit, uncached', async () => {
    const admin = { access: { isAdmin: true, isLinkAccount: false } };
    const member = { access: { isAdmin: false, isLinkAccount: false } };
    const link = { access: { isAdmin: false, isLinkAccount: true } };
    const cases: [string, Principal, number][] = [
      ['off', admin, 404], ['off', null, 404],
      ['admin', null, 404], ['admin', member, 404], ['admin', admin, 302],
      ['all', null, 404], ['all', link, 404], ['all', member, 302], ['all', admin, 302],
    ];
    for (const [m, who, status] of cases) {
      mode = m;
      principal = who;
      const res = await call(`public/${HEX}/${REL}`);
      expect(res.status, `${m} ${JSON.stringify(who)}`).toBe(status);
      if (status === 302) expect(res.headers.get('cache-control')).toBe('private, no-store');
    }
    expect(signed).toHaveLength(3);
    // the private pool stays closed to an admitted account too
    mode = 'admin';
    principal = admin;
    expect((await call(`archive/${HEX}/${REL}`)).status).toBe(404);
  });
});

// /api/dr/file/<key>: a file of the archive's public pool, signed out.
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { NextRequest } from 'next/server';

let mode = 'public';
vi.mock('@/lib/dr-pages', () => ({ drPagesMode: () => mode }));
const signed: string[] = [];
vi.mock('@aws-sdk/s3-request-presigner', () => ({
  getSignedUrl: async (_c: unknown, cmd: { input: { Bucket: string; Key: string } }) => {
    signed.push(cmd.input.Key);
    return `https://osn.example/${cmd.input.Bucket}/${cmd.input.Key}?sig=1`;
  },
}));
vi.mock('@/lib/storage', () => ({ getBucketNameForBackend: () => 'data', getS3ClientForBackend: () => ({}) }));
vi.mock('@aws-sdk/client-s3', () => ({ GetObjectCommand: class { input: unknown; constructor(input: unknown) { this.input = input; } } }));

import { GET, HEAD } from './route';

const HEX = 'ab'.repeat(32);
const REL = 'products/nirspec/ceers1/ceers1_prism_clear_7_spec.fits';
const call = (key: string, handler = GET) =>
  handler(new NextRequest(`http://x/api/dr/file/${key}`), { params: Promise.resolve({ key: key.split('/') }) });

beforeEach(() => {
  mode = 'public';
  signed.length = 0;
});

describe('GET /api/dr/file', () => {
  it('redirects a public-pool key to a link in the object store, with no account', async () => {
    for (const handler of [GET, HEAD]) {
      const res = await call(`public/${HEX}/${REL}`, handler);
      expect(res.status).toBe(302);
      expect(res.headers.get('location')).toBe(`https://osn.example/data/public/${HEX}/${REL}?sig=1`);
      expect(res.headers.get('cache-control')).toBe('public, max-age=300');
    }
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

  it('is off until the release pages are public', async () => {
    for (mode of ['off', 'admin', 'all']) {
      expect((await call(`public/${HEX}/${REL}`)).status).toBe(404);
    }
    expect(signed).toEqual([]);
  });
});

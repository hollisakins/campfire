// A bulk download hands the page links the download Worker's proxy will
// fetch. The proxy fetches object-store hosts only and follows no redirect,
// so a release's public address (a redirect on the download host) must be
// signed as its object-store key, like a snapshot's archived copy.
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('server-only', () => ({}));

const presigned: string[][] = [];
vi.mock('@/lib/r2', () => ({
  generateDownloadUrls: async (keys: string[]) => {
    presigned.push(keys);
    return keys.map((k) => `https://uaz1.osn.mghpcc.org/data/${k}?X-Amz-Signature=s`);
  },
}));
vi.mock('@/lib/server/request-host', () => ({ urlForRequest: async (u: string) => u }));
vi.mock('@/lib/server/worker-token', () => ({ hmacBase64Url: async (v: string) => `sig(${v.length})` }));

import { bulkDownload, publicPoolKey } from './bulk';

const SHA = 'a'.repeat(64);
const PUBLIC_URL = `https://download.campfire-jwst.org/public/${SHA}/products/nirspec/ceers1/ceers1_prism_1_spec.fits`;

beforeEach(() => {
  presigned.length = 0;
  vi.stubEnv('WORKER_JWT_SECRET', 'secret');
});

describe('publicPoolKey', () => {
  it('is the key of a public address and nothing else', () => {
    expect(publicPoolKey(PUBLIC_URL)).toBe(`public/${SHA}/products/nirspec/ceers1/ceers1_prism_1_spec.fits`);
    expect(publicPoolKey(`https://download.campfire-jwst.org/archive/${SHA}/products/nirspec/x_spec.fits`)).toBeNull();
    expect(publicPoolKey('https://example.org/elsewhere.fits')).toBeNull();
    expect(publicPoolKey('not a url')).toBeNull();
  });
});

describe('bulkDownload', () => {
  it("signs a release's public file by its object-store key, never the redirect address", async () => {
    const out = await bulkDownload([{ path: 'nirspec/ceers1/ceers1_prism_1_spec.fits', url: PUBLIC_URL }], 'x.zip');
    expect(presigned).toEqual([[`public/${SHA}/products/nirspec/ceers1/ceers1_prism_1_spec.fits`]]);
    const proxied = new URL(out.files![0].proxyUrl).searchParams.get('url')!;
    expect(new URL(proxied).host).toBe('uaz1.osn.mghpcc.org');
    expect(proxied).not.toContain('download.campfire-jwst.org');
    expect(out.files![0].filename).toBe('ceers1_prism_1_spec.fits');
  });

  it("signs a snapshot's archived copy by its key and leaves another address as given", async () => {
    const out = await bulkDownload([
      { path: 'a_spec.fits', key: `archive/${SHA}/products/nirspec/a_spec.fits` },
      { path: 'b_spec.fits', url: 'https://uaz1.osn.mghpcc.org/data/b_spec.fits?sig=1' },
    ], 'x.zip');
    expect(presigned).toEqual([[`archive/${SHA}/products/nirspec/a_spec.fits`]]);
    expect(new URL(out.files![1].proxyUrl).searchParams.get('url')).toBe('https://uaz1.osn.mghpcc.org/data/b_spec.fits?sig=1');
  });

  it('refuses an empty or oversized list', async () => {
    expect((await bulkDownload([], 'x.zip')).error).toBe('No FITS files found');
    const many = Array.from({ length: 501 }, (_, i) => ({ path: `${i}.fits`, key: `archive/${SHA}/${i}.fits` }));
    expect((await bulkDownload(many, 'x.zip')).error).toMatch(/Too many files/);
  });
});

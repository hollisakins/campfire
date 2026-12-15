// GET/HEAD /public/<sha256>/<relpath>: the stable address of a public release
// file. A redirect to the portal's signed-out file route, for keys of exactly
// that shape and nothing else; no token, no upstream fetch.
import { describe, it, expect, vi, afterEach } from 'vitest';
import worker from './index';

const ENV = {
  JWT_SECRET: 'test-shared-secret',
  ALLOWED_ORIGINS: 'https://campfire-jwst.org',
  ALLOWED_FETCH_HOSTS: 'uaz1.osn.mghpcc.org',
};
const HEX = 'a'.repeat(64);
const get = (path: string, method = 'GET') => new Request(`https://download.campfire-jwst.org${path}`, { method });

describe('public pool', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('redirects a public key to the portal file route without fetching', async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal('fetch', fetchSpy);
    const path = `/public/${HEX}/products/nirspec/ceers1/ceers1_prism_clear_7_spec.fits`;
    for (const method of ['GET', 'HEAD']) {
      const res = await worker.fetch(get(path, method), ENV);
      expect(res.status).toBe(302);
      expect(res.headers.get('Location')).toBe(`https://campfire-jwst.org/api/dr/file${path}`);
    }
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('uses the configured portal origin', async () => {
    const res = await worker.fetch(get(`/public/${HEX}/products/a.json`), { ...ENV, PUBLIC_FILE_ORIGIN: 'http://localhost:3000/' });
    expect(res.headers.get('Location')).toBe(`http://localhost:3000/api/dr/file/public/${HEX}/products/a.json`);
  });

  it('sends a request on an alias hostname to the portal alias', async () => {
    const env = { ...ENV, PUBLIC_FILE_ORIGIN_ALIASES: 'campfire-download.hollisakins.com=https://campfire.hollisakins.com/' };
    const path = `/public/${HEX}/products/a.json`;
    const onAlias = await worker.fetch(new Request(`https://campfire-download.hollisakins.com${path}`), env);
    expect(onAlias.headers.get('Location')).toBe(`https://campfire.hollisakins.com/api/dr/file${path}`);
    expect((await worker.fetch(get(path), env)).headers.get('Location')).toBe(`https://campfire-jwst.org/api/dr/file${path}`);
  });

  it('answers nothing but a well-formed public key', async () => {
    for (const path of [
      `/public/${HEX}`,                                    // no file
      `/public/${HEX}/`,
      `/public/short/products/a.json`,                     // not a sha256
      `/public/${HEX.toUpperCase()}/products/a.json`,
      `/public/${HEX}/products/../../archive/x`,           // traversal
      `/public/${HEX}/products/.hidden`,
      `/public/${HEX}/products//a.json`,
      `/public/${HEX}/products/a%2Fb.json`,
    ]) {
      const res = await worker.fetch(get(path), ENV);
      expect(res.status, path).toBe(404);
    }
    // the private pool has no route at all
    expect((await worker.fetch(get(`/archive/${HEX}/products/a.json`), ENV)).status).toBe(404);
    expect((await worker.fetch(get(`/public/${HEX}/products/a.json`, 'POST'), ENV)).status).toBe(405);
  });
});

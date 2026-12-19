// @vitest-environment node
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('server-only', () => ({}));
vi.mock('@/lib/r2', () => ({ generateDownloadUrl: async (key: string) => `https://signed/${key}` }));

import { streamObjectRange, streamUrlRange } from './object-range';

afterEach(() => vi.unstubAllGlobals());

function upstream(status: number, body: string | null, headers: Record<string, string> = {}) {
  const fetch = vi.fn(async () => new Response(body, { status, headers }));
  vi.stubGlobal('fetch', fetch);
  return fetch;
}

describe('streamObjectRange', () => {
  it('asks for the range of the presigned object and passes the part through', async () => {
    const fetch = upstream(206, 'abcd', { 'Content-Range': 'bytes 10-13/100', 'Content-Length': '4' });
    const res = await streamObjectRange('spectra/x_spec.fits', 'bytes=10-13', 'private, max-age=1');
    expect(fetch).toHaveBeenCalledWith('https://signed/spectra/x_spec.fits', { headers: { Range: 'bytes=10-13' } });
    expect(res.status).toBe(206);
    expect(res.headers.get('Content-Range')).toBe('bytes 10-13/100');
    expect(res.headers.get('Content-Length')).toBe('4');
    expect(res.headers.get('Cache-Control')).toBe('private, max-age=1');
    expect(await res.text()).toBe('abcd');
  });

  it('passes a whole file through without a range', async () => {
    const fetch = upstream(200, 'whole');
    const res = await streamUrlRange('https://public/x.fits', null, 'c');
    expect(fetch).toHaveBeenCalledWith('https://public/x.fits', { headers: undefined });
    expect(res.status).toBe(200);
  });

  it('keeps 404 and 416 and turns any other failure into 502', async () => {
    upstream(404, 'gone');
    expect((await streamUrlRange('u', null, 'c')).status).toBe(404);
    upstream(416, '');
    expect((await streamUrlRange('u', 'bytes=9-9', 'c')).status).toBe(416);
    upstream(403, 'denied');
    expect((await streamUrlRange('u', null, 'c')).status).toBe(502);
  });
});

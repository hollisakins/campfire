// Stream a byte range of a stored file through a route: the fallback for
// in-browser FITS reads (the cube viewer) when the delivery front
// (lib/server/cdn-front.ts) is not configured, or its url cannot be read
// from the page.
import 'server-only';

import { generateDownloadUrl } from '@/lib/r2';

/**
 * GET the requested `Range` (or the whole file) of `url` and pass the body
 * through with its status (206 or 200), Content-Range and length.
 * Authorization is the caller's.
 */
export async function streamUrlRange(url: string, range: string | null, cacheControl: string): Promise<Response> {
  const upstream = await fetch(url, { headers: range ? { Range: range } : undefined });
  if (!(upstream.status === 200 || upstream.status === 206) || !upstream.body) {
    upstream.body?.cancel().catch(() => {});
    const status = upstream.status === 404 || upstream.status === 416 ? upstream.status : 502;
    return new Response(status === 502 ? 'Failed to read the file' : '', { status });
  }
  const headers = new Headers({
    'Content-Type': 'application/fits',
    'Accept-Ranges': 'bytes',
    'Cache-Control': cacheControl,
    Vary: 'Cookie',
  });
  for (const h of ['Content-Range', 'Content-Length']) {
    const v = upstream.headers.get(h);
    if (v) headers.set(h, v);
  }
  return new Response(upstream.body, { status: upstream.status, headers });
}

/** `streamUrlRange` of a stored object, by its key. */
export async function streamObjectRange(key: string, range: string | null, cacheControl: string): Promise<Response> {
  return streamUrlRange(await generateDownloadUrl(key, 3600), range, cacheControl);
}

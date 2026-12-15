import 'server-only';

import { archivePool, PUBLIC_ROOT } from '@/lib/layout';
import { generateDownloadUrls } from '@/lib/r2';
import { urlForRequest } from '@/lib/server/request-host';
import { hmacBase64Url } from '@/lib/server/worker-token';

/**
 * Several FITS files of a release or snapshot as one browser download: the
 * same hand-off the live catalog uses. Each file is given a signed link to
 * its copy in the object store, and that link is HMAC-signed for the download
 * Worker's proxy, which fetches only what was signed here and supplies CORS,
 * so the page can fetch every file and zip them.
 *
 * A release names its files by their public address
 * (`<download host>/public/<sha256>/...`). The proxy fetches object-store
 * hosts only and follows no redirect, and that address is a redirect on
 * another host, so it is turned into its key and signed like a snapshot's.
 */

const WORKER_URL = process.env.NEXT_PUBLIC_WORKER_DOWNLOAD_URL || 'http://localhost:8787';
const PRESIGN_TTL_SECONDS = 21600;

/** The most spectra one bulk download holds (the live catalog's cap). */
export const BULK_FILE_LIMIT = 500;

export type FitsRef = { path: string } & ({ url: string } | { key: string });

export interface BulkDownload {
  files: { proxyUrl: string; filename: string }[] | null;
  zipFilename: string | null;
  error?: string;
}

/** The object-store key behind a public file address, or null when the address is not one. */
export function publicPoolKey(url: string): string | null {
  try {
    const key = decodeURIComponent(new URL(url).pathname).replace(/^\/+/, '');
    return archivePool(key) === PUBLIC_ROOT ? key : null;
  } catch {
    return null;
  }
}

export async function bulkDownload(given: FitsRef[], zipFilename: string): Promise<BulkDownload> {
  const refs: FitsRef[] = given.map((r) => {
    const key = 'url' in r ? publicPoolKey(r.url) : null;
    return key ? { path: r.path, key } : r;
  });
  if (refs.length === 0) return { files: null, zipFilename: null, error: 'No FITS files found' };
  if (refs.length > BULK_FILE_LIMIT) {
    return { files: null, zipFilename: null, error: `Too many files (${refs.length}); at most ${BULK_FILE_LIMIT} at a time` };
  }
  const keyed = refs.filter((r): r is { path: string; key: string } => 'key' in r);
  const signed = keyed.length ? await generateDownloadUrls(keyed.map((r) => r.key), PRESIGN_TTL_SECONDS) : [];
  const urlOfKey = new Map(keyed.map((r, i) => [r.key, signed[i]]));
  const worker = await urlForRequest(WORKER_URL);
  const secret = process.env.WORKER_JWT_SECRET;
  if (!secret) return { files: null, zipFilename: null, error: 'Downloads are not configured' };
  const files = await Promise.all(refs.map(async (r) => {
    const url = 'url' in r ? r.url : (urlOfKey.get(r.key) as string);
    const sig = await hmacBase64Url(url, secret);
    return { proxyUrl: `${worker}/proxy?url=${encodeURIComponent(url)}&sig=${sig}`, filename: r.path.split('/').pop() || r.path };
  }));
  return { files, zipFilename };
}

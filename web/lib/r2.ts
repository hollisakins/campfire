// Signed download links for the data store (OSN): spectra, mosaics, exposures,
// sidecars, archive copies.
//
// A caller names a file by its storage key, in either spelling: canonical
// (`data/products/…`, how the files are stored) or the older bare form that
// catalog rows such as `spectra.fits_path` hold (`spectra/<obs>/<file>`). The
// key is made canonical here, and its registry row (storage_objects) supplies
// the content identity the delivery front caches on. The registry never
// decides where a file is read from: without a row, or when the lookup fails,
// the canonical key is signed all the same, with no content identity.

import { GetObjectCommand } from '@aws-sdk/client-s3';
import { getSignedUrl } from '@aws-sdk/s3-request-presigner';
import { getDataBucket, getDataClient } from './storage';
import { toCanonicalKey } from './layout';
import { createServiceClient } from './supabase/server';

// Max keys per storage_objects lookup. The `.in()` list rides in the request URL,
// and canonical keys are ~70+ chars (URL-encoded ~110), so this is kept small to
// stay well under the PostgREST/Kong URI limit — overflowing it yields a bare
// 400 'Bad Request'. A large observation manifest is split across several queries.
const LOOKUP_CHUNK = 50;

/** The canonical form of a key (an archive copy's key is its own), or null for
 * one the layout does not know (a release's page figure), which is signed as
 * given and has no registry row to look up. */
function canonicalOrNull(key: string): string | null {
  try {
    return toCanonicalKey(key);
  } catch {
    return null;
  }
}

/** The key to sign for a requested key, plus the registry's content identity
 * (null when unregistered, or when the lookup failed) — what the delivery
 * front keys its cache on. */
export interface ResolvedObject {
  key: string;
  contentHash: string | null;
  /** When the registry row was last (re)registered — storage_objects.updated_at
   * as unix seconds; bumps on every re-deploy, after the bytes landed. The
   * delivery front binds it into the object token so the Worker can tell an
   * in-place overwrite (upstream Last-Modified newer than this) from the
   * bytes the hash names. For an archive row (root = 'archive', write-once)
   * it is archived_at, stamped after the server-side copy completed. null
   * when the key has no active / archived row. */
  registeredAt: number | null;
}

// ---------------------------------------------------------------------------
// Registry memo (perf T2-D1, #507 / audit CA-16). Every presign used to cost a
// storage_objects round trip; the routes that mint delivery-front urls do it
// per request. A canonical key's content_hash changes only on a re-deploy, and
// the deploy invariant is "bytes land before the new hash is registered", so a
// 60 s-stale row can at worst serve the previous, still valid product once
// more. Negative results are NOT memoized: a key that has no row yet (deploy in
// flight) must resolve live on the next request.
// ---------------------------------------------------------------------------

const REGISTRY_MEMO_TTL_MS = 60_000;
const REGISTRY_MEMO_MAX = 4096;

interface RegistryEntry {
  contentHash: string;
  registeredAt: number | null;
  at: number;
}

const registryMemo = new Map<string, RegistryEntry>();

function memoGet(canonical: string): RegistryEntry | undefined {
  const e = registryMemo.get(canonical);
  if (!e) return undefined;
  if (Date.now() - e.at > REGISTRY_MEMO_TTL_MS) {
    registryMemo.delete(canonical);
    return undefined;
  }
  return e;
}

function memoSet(canonical: string, entry: RegistryEntry): void {
  if (registryMemo.size >= REGISTRY_MEMO_MAX) {
    const oldest = registryMemo.keys().next().value;
    if (oldest !== undefined) registryMemo.delete(oldest);
  }
  registryMemo.set(canonical, entry);
}

/** Test hook: forget every memoized registry row. */
export function _resetRegistryMemo(): void {
  registryMemo.clear();
}

/** The registry rows of a set of canonical keys, by key (memoized). */
async function registryRows(keys: string[]): Promise<Map<string, RegistryEntry>> {
  const rows = new Map<string, RegistryEntry>();
  const toLookup: string[] = [];
  for (const k of new Set(keys)) {
    const memo = memoGet(k);
    if (memo) rows.set(k, memo);
    else toLookup.push(k);
  }
  if (toLookup.length === 0) return rows;

  const supabase = createServiceClient();
  // Chunked so the `.in()` list never overflows the request URL; the chunks
  // are independent point lookups, so they run concurrently (perf T2-F, #511 —
  // a 500-key manifest used to pay ten sequential round trips here).
  const chunks: string[][] = [];
  for (let i = 0; i < toLookup.length; i += LOOKUP_CHUNK) {
    chunks.push(toLookup.slice(i, i + LOOKUP_CHUNK));
  }
  const results = await Promise.all(
    chunks.map((chunk) =>
      supabase
        .from('storage_objects')
        .select('storage_key, content_hash, updated_at, root, archived_at')
        .in('storage_key', chunk)
        // a key is unique per backend: only the data store's row describes it
        .eq('backend', 'osn')
        // live pointers and retained copies; never 'collected' (no bytes)
        .in('status', ['active', 'archived']),
    ),
  );
  for (const { data, error } of results) {
    if (error) throw error;
    for (const row of data ?? []) {
      // An archive object is registered when its copy completed
      // (archived_at); a live one when its row was last upserted.
      const stamp = row.root === 'archive' ? row.archived_at : row.updated_at;
      const registeredMs = stamp ? Date.parse(String(stamp)) : NaN;
      const entry: RegistryEntry = {
        contentHash: String(row.content_hash),
        registeredAt: Number.isFinite(registeredMs) ? Math.floor(registeredMs / 1000) : null,
        at: Date.now(),
      };
      rows.set(row.storage_key as string, entry);
      memoSet(row.storage_key as string, entry);
    }
  }
  return rows;
}

/**
 * Resolve each requested key to the key it is stored under and its content
 * identity, in input order (one registry query per 50 keys). Never throws: a
 * registry failure costs the content identity, not the download.
 */
export async function resolveObjects(keys: string[]): Promise<ResolvedObject[]> {
  const canonical = keys.map(canonicalOrNull);
  let rows = new Map<string, RegistryEntry>();
  try {
    rows = await registryRows(canonical.filter((k): k is string => k !== null));
  } catch (err) {
    console.error('registry lookup failed; signing without content identity:', err);
  }
  return keys.map((input, i) => {
    const key = canonical[i] ?? input;
    const row = rows.get(key);
    return { key, contentHash: row?.contentHash ?? null, registeredAt: row?.registeredAt ?? null };
  });
}

/**
 * Attachment filename for a key: its basename, restricted to a safe charset by
 * construction (canonical keys already are; this guards header syntax anyway).
 */
function attachmentFilename(key: string): string {
  const base = key.split('/').pop() || key;
  return base.replace(/[^\w.+-]/g, '_');
}

/** Presign a GET of a resolved object. When `attachmentName` is set, a signed
 * `response-content-disposition` override makes the object store answer with
 * `attachment; filename="…"` — required for browser-navigation downloads,
 * where the anchor `download` attribute is ignored cross-origin and the proxy
 * Worker's URL path would otherwise name every file "proxy". */
async function presignResolved(
  o: ResolvedObject,
  expiresIn: number,
  attachmentName?: string,
  signingDate?: Date,
): Promise<string> {
  const command = new GetObjectCommand({
    Bucket: getDataBucket(),
    Key: o.key,
    ...(attachmentName
      ? { ResponseContentDisposition: `attachment; filename="${attachmentName}"` }
      : {}),
  });
  try {
    return await getSignedUrl(getDataClient(), command, {
      expiresIn,
      ...(signingDate ? { signingDate } : {}),
    });
  } catch (error) {
    console.error(`Failed to sign download URL for "${o.key}":`, error);
    throw new Error(`Failed to generate download URL for ${o.key}`);
  }
}

// ---------------------------------------------------------------------------
// Stable presigns (perf T2-D1, #507). A SigV4 presigned url embeds its signing
// time, so two mints seconds apart are different urls and no browser or CDN
// cache ever hits across page loads. Signing on a fixed time window instead
// (signingDate = the window start, validity = two windows) makes every mint
// within a window byte-identical, and a url minted at the very end of a
// window still lives a full window more. OSN (Ceph RGW) accepts a signing
// date that far in the past — verified 2026-09-04 with a 5 h 55 min-old
// signature against the 6 h window.
// ---------------------------------------------------------------------------

export const STABLE_PRESIGN_WINDOW_SECONDS = 6 * 3600;

/** The current stable window: its start (unix s) and the expiry a url signed
 * on it gets (two windows out). */
export function stablePresignWindow(nowMs: number = Date.now()): { start: number; exp: number } {
  const w = STABLE_PRESIGN_WINDOW_SECONDS;
  const start = Math.floor(nowMs / 1000 / w) * w;
  return { start, exp: start + 2 * w };
}

/** Presign a resolved object on the current stable window. Same inputs within
 * a window => the same url; `exp` is when it stops being valid. */
export async function presignResolvedStable(o: ResolvedObject): Promise<{ url: string; exp: number }> {
  const { start, exp } = stablePresignWindow();
  const url = await presignResolved(o, 2 * STABLE_PRESIGN_WINDOW_SECONDS, undefined, new Date(start * 1000));
  return { url, exp };
}

/**
 * Generate a signed URL for downloading a file from the data store.
 * @param fitsPath - Object key (e.g., "spectra/obs_name/file.fits")
 * @param expiresIn - URL expiration time in seconds (default: 1 hour)
 * @throws if signing fails — surfaced loudly so a missing or wrong storage
 *   setting is diagnosable rather than silently masked.
 */
export async function generateDownloadUrl(
  fitsPath: string,
  expiresIn: number = 3600
): Promise<string> {
  const [resolved] = await resolveObjects([fitsPath]);
  return presignResolved(resolved, expiresIn);
}

/**
 * Batched presign: resolves every key in one pass over the registry, then
 * signs in parallel. Use this for routes that presign many keys at once
 * (manifest, batch download, the client's storage presign) to avoid one DB
 * round-trip per key.
 *
 * Pass `attachment: true` for URLs a browser will NAVIGATE to (per-row
 * downloads): the store then answers with `attachment; filename="<basename>"`
 * and the proxy forwards it, so the save dialog gets the real product name.
 * Leave it off for programmatic fetches (zip, JSON, <img> sources).
 * `attachmentName` maps the key's basename to the name to save under.
 */
export async function generateDownloadUrls(
  keys: string[],
  expiresIn: number = 3600,
  opts: { attachment?: boolean; attachmentName?: (basename: string) => string } = {}
): Promise<string[]> {
  const resolved = await resolveObjects(keys);
  // `attachmentName` renames the download (a release's files carry its
  // version); the result is restricted to the same safe charset.
  const nameOf = (key: string) => {
    const base = attachmentFilename(key);
    return opts.attachmentName ? attachmentFilename(opts.attachmentName(base)) : base;
  };
  return Promise.all(
    resolved.map((o) =>
      presignResolved(o, expiresIn, opts.attachment ? nameOf(o.key) : undefined),
    ),
  );
}

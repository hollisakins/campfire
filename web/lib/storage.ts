// S3 clients of the portal's two object stores (web side).
//
//   data   every data product, on OSN. Read with S3_OSN_*; deploy uploads and
//          archive copies are signed with a second, write-scoped key pair
//          (S3_OSN_RW_*) on the same endpoint and bucket.
//   tiles  map tiles and stored cutouts, on Cloudflare R2 (public, CDN-fronted):
//          S3_TILES_* (alias R2_TILES_*).
//
// Resolution is lazy (on first call) so importing this module — or building
// the app without credentials — never throws.

import { S3Client } from '@aws-sdk/client-s3';

export interface StoreConfig {
  endpoint: string;
  region: string;
  bucket: string;
  accessKeyId: string;
  secretAccessKey: string;
  forcePathStyle: boolean;
  publicUrlBase?: string;
}

/** First non-empty value among the given env var names (canonical first). */
function env(...names: string[]): string | undefined {
  for (const name of names) {
    const val = process.env[name];
    if (val) return val;
  }
  return undefined;
}

function coerceBool(val: string | undefined): boolean {
  if (!val) return false;
  return ['1', 'true', 'yes', 'on'].includes(val.trim().toLowerCase());
}

/** One S3 client per store, built on first use. */
function lazyClient(resolve: () => StoreConfig): () => S3Client {
  let client: S3Client | null = null;
  return () => {
    if (client) return client;
    const cfg = resolve();
    client = new S3Client({
      region: cfg.region,
      endpoint: cfg.endpoint,
      forcePathStyle: cfg.forcePathStyle,
      credentials: { accessKeyId: cfg.accessKeyId, secretAccessKey: cfg.secretAccessKey },
    });
    return client;
  };
}

// ---------------------------------------------------------------------------
// Data (OSN), read
// ---------------------------------------------------------------------------

function resolveDataStore(): StoreConfig {
  const accessKeyId = env('S3_OSN_ACCESS_KEY_ID');
  const secretAccessKey = env('S3_OSN_SECRET_ACCESS_KEY');
  const bucket = env('S3_OSN_BUCKET_NAME');
  const endpoint = env('S3_OSN_ENDPOINT');

  if (!accessKeyId || !secretAccessKey || !bucket || !endpoint) {
    throw new Error('Data storage credentials not configured (set S3_OSN_*)');
  }
  return {
    endpoint: endpoint.replace(/\/+$/, ''),
    region: env('S3_OSN_REGION') || 'auto',
    bucket,
    accessKeyId,
    secretAccessKey,
    forcePathStyle: coerceBool(env('S3_OSN_FORCE_PATH_STYLE')),
  };
}

/** S3 client that reads the data store. */
export const getDataClient = lazyClient(resolveDataStore);

/** Bucket of the data store. */
export function getDataBucket(): string {
  return resolveDataStore().bucket;
}

// ---------------------------------------------------------------------------
// Data (OSN), write
//
// Kept apart from the read keys (least privilege). Only server code that
// writes uses it: the admin-gated deploy presign route with its archive
// copies, and the sync-snapshot cron. Never shipped to the browser, never
// used for reads.
// ---------------------------------------------------------------------------

function resolveOsnWriteStore(): StoreConfig {
  const accessKeyId = env('S3_OSN_RW_ACCESS_KEY_ID');
  const secretAccessKey = env('S3_OSN_RW_SECRET_ACCESS_KEY');
  const bucket = env('S3_OSN_BUCKET_NAME');
  const endpoint = env('S3_OSN_ENDPOINT');

  if (!accessKeyId || !secretAccessKey || !bucket || !endpoint) {
    throw new Error(
      'OSN write credentials not configured (set S3_OSN_RW_ACCESS_KEY_ID / ' +
        'S3_OSN_RW_SECRET_ACCESS_KEY plus the shared S3_OSN_ENDPOINT / S3_OSN_BUCKET_NAME)',
    );
  }
  return {
    endpoint: endpoint.replace(/\/+$/, ''),
    region: env('S3_OSN_REGION') || 'auto',
    bucket,
    accessKeyId,
    secretAccessKey,
    forcePathStyle: coerceBool(env('S3_OSN_FORCE_PATH_STYLE')),
  };
}

/** S3 client with OSN *write* creds, for presigning deploy PutObject URLs. */
export const getOsnWriteClient = lazyClient(resolveOsnWriteStore);

/** OSN bucket name for deploy writes. */
export function getOsnWriteBucket(): string {
  return resolveOsnWriteStore().bucket;
}

// ---------------------------------------------------------------------------
// Tiles (R2)
// ---------------------------------------------------------------------------

/** Configuration of the tiles store. Throws, naming what is missing, when it
 * is not configured. */
export function resolveTilesStore(): StoreConfig {
  const tiles = (name: string) => env(`S3_TILES_${name}`, `R2_TILES_${name}`);
  const accessKeyId = tiles('ACCESS_KEY_ID');
  const secretAccessKey = tiles('SECRET_ACCESS_KEY');
  const bucket = tiles('BUCKET_NAME');

  if (!accessKeyId || !secretAccessKey || !bucket) {
    throw new Error('Tiles storage credentials not configured (set S3_TILES_*)');
  }

  const accountId = tiles('ACCOUNT_ID');
  const endpoint =
    tiles('ENDPOINT')?.replace(/\/+$/, '') ??
    (accountId ? `https://${accountId}.r2.cloudflarestorage.com` : undefined);
  if (!endpoint) {
    throw new Error(
      'Cannot resolve the tiles storage endpoint: set either S3_TILES_ENDPOINT or S3_TILES_ACCOUNT_ID.',
    );
  }

  return {
    endpoint,
    region: tiles('REGION') || 'auto',
    bucket,
    accessKeyId,
    secretAccessKey,
    forcePathStyle: coerceBool(tiles('FORCE_PATH_STYLE')),
    publicUrlBase: tiles('PUBLIC_URL_BASE') ?? env('R2_TILES_PUBLIC_URL'),
  };
}

/** S3 client of the tiles store. */
export const getTilesClient = lazyClient(resolveTilesStore);

/** Bucket of the tiles store. */
export function getTilesBucket(): string {
  return resolveTilesStore().bucket;
}

/** Public URL base of the tiles store, if configured. */
export function getTilesPublicUrlBase(): string | undefined {
  return resolveTilesStore().publicUrlBase;
}

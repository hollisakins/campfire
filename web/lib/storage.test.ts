// The real environment-variable resolution and client caching of storage.ts,
// which every other test mocks out. Modules are reset per test so the cached
// clients don't leak across cases.

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

function setOsnEnv() {
  vi.stubEnv('S3_OSN_ACCESS_KEY_ID', 'oak');
  vi.stubEnv('S3_OSN_SECRET_ACCESS_KEY', 'osk');
  vi.stubEnv('S3_OSN_BUCKET_NAME', 'campfire-jwst');
  vi.stubEnv('S3_OSN_ENDPOINT', 'https://uaz1.osn.mghpcc.org/');
  vi.stubEnv('S3_OSN_REGION', 'us-east-1');
  vi.stubEnv('S3_OSN_FORCE_PATH_STYLE', 'true');
}

// The write keys reuse the shared S3_OSN_* endpoint and bucket.
function setOsnWriteEnv() {
  setOsnEnv();
  vi.stubEnv('S3_OSN_RW_ACCESS_KEY_ID', 'rwak');
  vi.stubEnv('S3_OSN_RW_SECRET_ACCESS_KEY', 'rwsk');
}

function setTilesEnv(prefix = 'S3_TILES_') {
  vi.stubEnv(`${prefix}ACCESS_KEY_ID`, 'tak');
  vi.stubEnv(`${prefix}SECRET_ACCESS_KEY`, 'tsk');
  vi.stubEnv(`${prefix}BUCKET_NAME`, 'campfire-tiles');
  vi.stubEnv(`${prefix}ACCOUNT_ID`, 'acct');
}

beforeEach(() => vi.resetModules());
afterEach(() => vi.unstubAllEnvs());

describe('the data store', () => {
  it('is configured by S3_OSN_*', async () => {
    setOsnEnv();
    const { getDataBucket, getDataClient } = await import('./storage');
    expect(getDataBucket()).toBe('campfire-jwst');
    const { config } = getDataClient();
    expect(await config.region()).toBe('us-east-1');
    expect(config.forcePathStyle).toBe(true);
    expect((await config.credentials()).accessKeyId).toBe('oak');
    expect(getDataClient()).toBe(getDataClient()); // cached
  });

  it('throws when the settings are incomplete, whatever the retired S3_* names hold', async () => {
    vi.stubEnv('S3_OSN_ACCESS_KEY_ID', 'oak'); // missing secret / bucket / endpoint
    vi.stubEnv('S3_ACCESS_KEY_ID', 'ak');
    vi.stubEnv('S3_SECRET_ACCESS_KEY', 'sk');
    vi.stubEnv('S3_BUCKET_NAME', 'campfire');
    vi.stubEnv('S3_ACCOUNT_ID', 'acct');
    const { getDataBucket, getDataClient } = await import('./storage');
    expect(() => getDataBucket()).toThrow(/S3_OSN_/);
    expect(() => getDataClient()).toThrow(/S3_OSN_/);
  });
});

describe('the data store, for writes', () => {
  it('takes its keys from S3_OSN_RW_* and the rest from S3_OSN_*', async () => {
    setOsnWriteEnv();
    const { getDataClient, getOsnWriteBucket, getOsnWriteClient } = await import('./storage');
    expect(getOsnWriteBucket()).toBe('campfire-jwst');
    expect((await getOsnWriteClient().config.credentials()).accessKeyId).toBe('rwak');
    expect(getOsnWriteClient()).toBe(getOsnWriteClient()); // cached
    expect(getOsnWriteClient()).not.toBe(getDataClient()); // the read client is separate
  });

  it('throws when the write keys are missing even if the read keys are present', async () => {
    setOsnEnv();
    const { getOsnWriteClient } = await import('./storage');
    expect(() => getOsnWriteClient()).toThrow(/write credentials/i);
  });
});

describe('the tiles store', () => {
  it('derives the R2 endpoint from the account, or takes an explicit one', async () => {
    setTilesEnv();
    const { getTilesBucket, resolveTilesStore } = await import('./storage');
    expect(getTilesBucket()).toBe('campfire-tiles');
    expect(resolveTilesStore()).toMatchObject({ endpoint: 'https://acct.r2.cloudflarestorage.com', region: 'auto', forcePathStyle: false });
    vi.stubEnv('S3_TILES_ENDPOINT', 'http://127.0.0.1:9000/');
    expect(resolveTilesStore().endpoint).toBe('http://127.0.0.1:9000');
  });

  it('accepts the older R2_TILES_* names, the public url included', async () => {
    setTilesEnv('R2_TILES_');
    vi.stubEnv('R2_TILES_PUBLIC_URL', 'https://tiles.example');
    const { getTilesBucket, getTilesPublicUrlBase } = await import('./storage');
    expect(getTilesBucket()).toBe('campfire-tiles');
    expect(getTilesPublicUrlBase()).toBe('https://tiles.example');
  });

  it('names what is missing', async () => {
    const { resolveTilesStore } = await import('./storage');
    expect(() => resolveTilesStore()).toThrow(/credentials not configured/);
    setTilesEnv();
    vi.stubEnv('S3_TILES_ACCOUNT_ID', '');
    expect(() => resolveTilesStore()).toThrow(/S3_TILES_ENDPOINT/);
  });
});

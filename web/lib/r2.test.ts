// Key resolution (resolveObjects) and link signing, with the registry, the
// storage client and the presigner mocked. Uses the REAL ./layout so the
// canonical form of a key is the production one.

import { describe, it, expect, beforeEach, vi } from 'vitest';

// --- registry (service-role client) -----------------------------------------
let dbRows: Array<{ storage_key: string; content_hash: string; updated_at?: string; root?: string; archived_at?: string | null }> = [];
let dbError: unknown = null;
let dbCalls = 0;
let looked: string[] = [];
let filters: Array<[string, unknown]> = [];

vi.mock('./supabase/server', () => ({
  createServiceClient: () => {
    const b: Record<string, unknown> = {
      from: () => {
        dbCalls += 1;
        return b;
      },
      select: () => b,
      in: (column: string, values: string[]) => {
        if (column === 'storage_key') looked.push(...values);
        else filters.push([column, values]);
        return b;
      },
      eq: (column: string, value: unknown) => {
        filters.push([column, value]);
        return b;
      },
      then: (resolve: (v: { data: unknown; error: unknown }) => unknown) =>
        resolve({ data: dbError ? null : dbRows, error: dbError }),
    };
    return b;
  },
}));

vi.mock('./storage', () => ({
  getDataClient: () => ({}),
  getDataBucket: () => 'campfire-jwst',
}));

// --- AWS SDK -----------------------------------------------------------------
vi.mock('@aws-sdk/client-s3', () => ({
  GetObjectCommand: class {
    input: { Bucket: string; Key: string };
    constructor(input: { Bucket: string; Key: string }) {
      this.input = input;
    }
  },
}));
let signCalls: Array<{ expiresIn?: number; signingDate?: Date }> = [];
vi.mock('@aws-sdk/s3-request-presigner', () => ({
  getSignedUrl: (
    _client: unknown,
    command: { input: { Bucket: string; Key: string } },
    options?: { expiresIn?: number; signingDate?: Date },
  ) => {
    signCalls.push({ expiresIn: options?.expiresIn, signingDate: options?.signingDate });
    const date = options?.signingDate ? `?X-Amz-Date=${options.signingDate.toISOString()}` : '';
    return Promise.resolve(`signed://${command.input.Bucket}/${command.input.Key}${date}`);
  },
}));

import {
  resolveObjects,
  generateDownloadUrls,
  presignResolvedStable,
  _resetRegistryMemo,
  stablePresignWindow,
  STABLE_PRESIGN_WINDOW_SECONDS,
} from './r2';

const LEGACY = 'spectra/ember_egs_p1/ember_egs_p1_101_spec.fits';
const CANON = 'data/products/nirspec/ember_egs_p1/ember_egs_p1_101_spec.fits';
const ARCHIVE = `archive/${'a'.repeat(64)}/products/nirspec/ember_egs_p1/ember_egs_p1_101_spec.fits`;

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
  dbRows = [];
  dbError = null;
  dbCalls = 0;
  looked = [];
  filters = [];
  signCalls = [];
  _resetRegistryMemo();
});

describe('resolveObjects', () => {
  it('answers the canonical key and the registry identity, for either spelling of a key', async () => {
    dbRows = [{ storage_key: CANON, content_hash: 'sha256:aa' }];
    const row = { key: CANON, contentHash: 'sha256:aa', registeredAt: null };
    expect(await resolveObjects([LEGACY, CANON])).toEqual([row, row]);
    expect(looked).toEqual([CANON]);
    expect(dbCalls).toBe(1);
  });

  it('reads the data store\'s rows only, live or archived', async () => {
    await resolveObjects([CANON]);
    expect(filters).toEqual([['backend', 'osn'], ['status', ['active', 'archived']]]);
  });

  it('no registry row => the canonical key, without content identity', async () => {
    expect(await resolveObjects([LEGACY])).toEqual([{ key: CANON, contentHash: null, registeredAt: null }]);
  });

  it('live row: registeredAt is updated_at (unix seconds)', async () => {
    dbRows = [{ storage_key: CANON, content_hash: 'sha256:aa', root: 'live',
                updated_at: '2026-10-11T12:00:00.000Z', archived_at: null }];
    const out = await resolveObjects([CANON]);
    expect(out[0].registeredAt).toBe(Date.parse('2026-10-11T12:00:00Z') / 1000);
  });

  it('archive row (P2): resolves under its own key with registeredAt = archived_at, not updated_at', async () => {
    dbRows = [{ storage_key: ARCHIVE, content_hash: 'sha256:' + 'a'.repeat(64), root: 'archive',
                updated_at: '2026-10-11T12:00:05.000Z', archived_at: '2026-10-11T12:00:00.000Z' }];
    expect(await resolveObjects([ARCHIVE])).toEqual([
      { key: ARCHIVE, contentHash: 'sha256:' + 'a'.repeat(64), registeredAt: Date.parse('2026-10-11T12:00:00Z') / 1000 },
    ]);
  });

  it('an archive key is never collapsed onto the live key, row or no row', async () => {
    expect(await resolveObjects([ARCHIVE])).toEqual([{ key: ARCHIVE, contentHash: null, registeredAt: null }]);
    dbError = new Error('boom');
    expect(await resolveObjects([ARCHIVE])).toEqual([{ key: ARCHIVE, contentHash: null, registeredAt: null }]);
  });

  it('registry error => every key still resolves, without content identity', async () => {
    dbError = new Error('supabase down');
    expect(await resolveObjects([LEGACY, CANON])).toEqual([
      { key: CANON, contentHash: null, registeredAt: null },
      { key: CANON, contentHash: null, registeredAt: null },
    ]);
  });

  it('chunks the registry lookup for large key sets', async () => {
    const N = 250; // > LOOKUP_CHUNK (50) => multiple queries
    const keys = Array.from({ length: N }, (_, i) => `spectra/ember_egs_p1/ember_egs_p1_${i}_spec.fits`);
    const canon = (i: number) => `data/products/nirspec/ember_egs_p1/ember_egs_p1_${i}_spec.fits`;
    dbRows = [{ storage_key: canon(123), content_hash: 'sha256:cc' }];

    const out = await resolveObjects(keys);

    expect(out[123]).toEqual({ key: canon(123), contentHash: 'sha256:cc', registeredAt: null });
    expect(out[0]).toEqual({ key: canon(0), contentHash: null, registeredAt: null });
    expect(dbCalls).toBe(5); // not one URL-overflowing .in()
  });

  it('a key the layout does not know is used as given and not looked up; the others still resolve', async () => {
    const FIGURE = 'dr/DR-t/page/0123456789abcdef/nz.png';
    dbRows = [{ storage_key: CANON, content_hash: 'sha256:aa' }];
    expect(await resolveObjects([FIGURE, LEGACY])).toEqual([
      { key: FIGURE, contentHash: null, registeredAt: null },
      { key: CANON, contentHash: 'sha256:aa', registeredAt: null },
    ]);
    expect(looked).toEqual([CANON]);
  });
});

describe('generateDownloadUrls — presign wiring', () => {
  it('signs the data bucket under the canonical key, registered or not', async () => {
    const OTHER = 'spectra/ember_egs_p1/ember_egs_p1_999_spec.fits';
    dbRows = [{ storage_key: CANON, content_hash: 'sha256:aa' }];
    expect(await generateDownloadUrls([LEGACY, OTHER])).toEqual([
      `signed://campfire-jwst/${CANON}`,
      'signed://campfire-jwst/data/products/nirspec/ember_egs_p1/ember_egs_p1_999_spec.fits',
    ]);
  });
});

describe('resolveObjects — registry memo (perf T2-D1)', () => {
  it('a second resolution of a registered key within the TTL makes no DB query', async () => {
    dbRows = [{ storage_key: CANON, content_hash: 'sha256:aa' }];
    await resolveObjects([LEGACY]);
    expect(dbCalls).toBe(1);
    const out = await resolveObjects([CANON]);
    expect(out).toEqual([{ key: CANON, contentHash: 'sha256:aa', registeredAt: null }]);
    expect(dbCalls).toBe(1);
  });

  it('a miss (no row) is not memoized — a deploy in flight resolves live next time', async () => {
    await resolveObjects([LEGACY]);
    dbRows = [{ storage_key: CANON, content_hash: 'sha256:aa' }];
    const out = await resolveObjects([LEGACY]);
    expect(out).toEqual([{ key: CANON, contentHash: 'sha256:aa', registeredAt: null }]);
    expect(dbCalls).toBe(2);
  });

  it('memo expires after the TTL', async () => {
    vi.useFakeTimers();
    try {
      dbRows = [{ storage_key: CANON, content_hash: 'sha256:aa' }];
      await resolveObjects([LEGACY]);
      vi.advanceTimersByTime(61_000);
      await resolveObjects([LEGACY]);
      expect(dbCalls).toBe(2);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('stablePresignWindow', () => {
  it('aligns to the window and expires two windows out', () => {
    const w = STABLE_PRESIGN_WINDOW_SECONDS;
    const t = 1_757_000_123_000; // arbitrary ms
    const { start, exp } = stablePresignWindow(t);
    expect(start % w).toBe(0);
    expect(start).toBeLessThanOrEqual(t / 1000);
    expect(t / 1000 - start).toBeLessThan(w);
    expect(exp - start).toBe(2 * w);
  });

  it('two instants in the same window share a start', () => {
    const w = STABLE_PRESIGN_WINDOW_SECONDS * 1000;
    const base = Math.floor(1_757_000_123_000 / w) * w;
    expect(stablePresignWindow(base + 1000).start).toBe(stablePresignWindow(base + w - 1000).start);
    expect(stablePresignWindow(base + w).start).not.toBe(stablePresignWindow(base).start);
  });
});

describe('presignResolvedStable', () => {
  it('signs on the window start with a two-window validity, so mints within a window are byte-identical', async () => {
    const w = STABLE_PRESIGN_WINDOW_SECONDS * 1000;
    const base = Math.floor(1_757_000_123_000 / w) * w;
    const object = { key: CANON, contentHash: 'sha256:aa', registeredAt: null };
    vi.useFakeTimers();
    try {
      vi.setSystemTime(base + 1000);
      const a = await presignResolvedStable(object);
      vi.setSystemTime(base + w - 1000);
      const b = await presignResolvedStable(object);
      expect(a.url).toBe(b.url);
      expect(a.exp).toBe(b.exp);
      expect(a.exp).toBe(base / 1000 + 2 * STABLE_PRESIGN_WINDOW_SECONDS);
      expect(signCalls).toHaveLength(2);
      for (const call of signCalls) {
        expect(call.signingDate?.getTime()).toBe(base);
        expect(call.expiresIn).toBe(2 * STABLE_PRESIGN_WINDOW_SECONDS);
      }

      // The next window is a different url: the signing date moved.
      vi.setSystemTime(base + w + 1000);
      const c = await presignResolvedStable(object);
      expect(c.url).not.toBe(a.url);
    } finally {
      vi.useRealTimers();
    }
  });
});

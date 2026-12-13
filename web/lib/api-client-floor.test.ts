// @vitest-environment node
import { describe, expect, it } from 'vitest';
import {
  ENFORCED_CLIENT_FLOOR,
  compareRelease,
  isGatedApiPath,
  parseRelease,
  pythonClientVersion,
  rejectOldClient,
} from './api-client-floor';
import { SYNC_CLIENT_FLOOR } from './api-sync-pagination';

const ua = (userAgent?: string) =>
  new Request('http://localhost/api/v1/objects', { headers: userAgent ? { 'user-agent': userAgent } : {} });

/** A release just below and one above the floor, whatever the floor is. */
const [M, m, p] = parseRelease(ENFORCED_CLIENT_FLOOR)!;
const BELOW_FLOOR = (p > 0 ? [M, m, p - 1] : m > 0 ? [M, m - 1, 99] : [M - 1, 99, 99]).join('.');
const ABOVE_FLOOR = [M, m + 1, 0].join('.');

describe('parseRelease / compareRelease', () => {
  it('reads three numeric parts and ignores pre-release, dev and local suffixes', () => {
    expect(parseRelease('1.2.3')).toEqual([1, 2, 3]);
    expect(parseRelease('1.0.1.dev3+g1234')).toEqual([1, 0, 1]);
    expect(parseRelease('0.4.9rc1')).toEqual([0, 4, 9]);
    expect(parseRelease('10.20.30-beta')).toEqual([10, 20, 30]);
  });

  it('rejects malformed versions', () => {
    for (const v of ['', '1.0', 'abc', 'v1.0.0', '1.x.0', '.1.2.3']) expect(parseRelease(v), v).toBeNull();
  });

  it('compares numerically, not lexically', () => {
    expect(compareRelease([0, 10, 0], [0, 9, 0])).toBeGreaterThan(0);
    expect(compareRelease([0, 4, 99], [0, 5, 0])).toBeLessThan(0);
    expect(compareRelease([1, 0, 0], [1, 0, 0])).toBe(0);
    expect(compareRelease(parseRelease('0.5.0.dev3+g1')!, parseRelease('0.5.0')!)).toBe(0);
  });
});

describe('pythonClientVersion', () => {
  it('reads the Python client version', () => {
    expect(pythonClientVersion('campfire-python/1.0.0')).toEqual([1, 0, 0]);
    expect(pythonClientVersion('campfire-python/0.4.2.dev3+g1234')).toEqual([0, 4, 2]);
    expect(pythonClientVersion('python-requests/2.31 campfire-python/0.3.0')).toEqual([0, 3, 0]);
  });

  it('is null for other agents, a missing header and malformed versions', () => {
    for (const h of [
      null, undefined, '', 'Mozilla/5.0 (Macintosh)', 'curl/8.4.0', 'python-requests/2.31.0',
      'campfire-python/', 'campfire-python/abc', 'campfire-python/0.1', 'xcampfire-python/0.1.0',
    ]) expect(pythonClientVersion(h), String(h)).toBeNull();
  });
});

describe('rejectOldClient', () => {
  it('refuses a Python client below the floor with 426', async () => {
    const res = rejectOldClient(ua('campfire-python/0.4.9'));
    expect(res?.status).toBe(426);
    expect(res?.headers.get('X-Campfire-Minimum-Client')).toBe(ENFORCED_CLIENT_FLOOR);
    const body = await res!.json();
    expect(body.minimum_client_version).toBe(ENFORCED_CLIENT_FLOOR);
    expect(body.error).toContain('0.4.9');
    expect(body.details).toContain('pip install -U campfire-jwst');
    expect(body.details).toContain('git pull && python3 install.py');
  });

  it('refuses a dev build of an old release', () => {
    expect(rejectOldClient(ua('campfire-python/0.4.9.dev3+g1234'))?.status).toBe(426);
  });

  it('serves a client at or above the floor', () => {
    expect(rejectOldClient(ua(`campfire-python/${ENFORCED_CLIENT_FLOOR}`))).toBeNull();
    expect(rejectOldClient(ua(`campfire-python/${ENFORCED_CLIENT_FLOOR}.dev1+gabc`))).toBeNull();
    expect(rejectOldClient(ua(`campfire-python/${ABOVE_FLOOR}`))).toBeNull();
  });

  it('refuses the release just below the floor', () => {
    expect(rejectOldClient(ua(`campfire-python/${BELOW_FLOOR}`))?.status).toBe(426);
  });

  it('never refuses another agent, no header or a malformed version', () => {
    for (const h of [undefined, 'Mozilla/5.0', 'curl/8.4.0', 'campfire-python/junk', 'campfire-python/0.1']) {
      expect(rejectOldClient(ua(h)), String(h)).toBeNull();
    }
  });

  it('shares one definition with the sync floor', () => {
    expect(SYNC_CLIENT_FLOOR).toBe(ENFORCED_CLIENT_FLOOR);
  });
});

describe('isGatedApiPath', () => {
  it('gates /api/v1 routes except version and the auth routes', () => {
    for (const p of ['/api/v1/objects', '/api/v1/sync/spectra', '/api/v1/auth/whoami', '/api/v1']) {
      expect(isGatedApiPath(p), p).toBe(true);
    }
    for (const p of [
      '/api/v1/version', '/api/v1/version/', '/api/v1/auth/device', '/api/v1/auth/device/token',
      '/api/v1/auth/refresh', '/api/objects', '/nirspec', '/api/v10/objects',
    ]) {
      expect(isGatedApiPath(p), p).toBe(false);
    }
  });
});

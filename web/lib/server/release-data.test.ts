// The data of a release needs an account unless the database's switch
// (release_data_signed_out) serves it signed out, where the release pages are
// public. The switch is read once a minute; a failed read is "needs an account".
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

vi.mock('server-only', () => ({}));
let answer: { data: unknown; error: { message: string } | null } = { data: false, error: null };
const calls: string[] = [];
vi.mock('@/lib/supabase/service', () => ({
  createServiceClient: () => ({ rpc: async (fn: string) => { calls.push(fn); return answer; } }),
}));

import { releaseDataReadable, releaseDataSignedOut, resetReleaseDataMemo } from './release-data';

beforeEach(() => {
  answer = { data: false, error: null };
  calls.length = 0;
  resetReleaseDataMemo();
  vi.stubEnv('NEXT_PUBLIC_DR_PAGES', 'public');
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.useRealTimers();
});

describe('release data access', () => {
  it('any account reads the data; signed out only with the switch open and the pages public', async () => {
    expect(await releaseDataReadable(true)).toBe(true);
    expect(calls).toEqual([]);                         // an account never asks
    expect(await releaseDataReadable(false)).toBe(false);
    answer = { data: true, error: null };
    resetReleaseDataMemo();
    expect(await releaseDataReadable(false)).toBe(true);
    vi.stubEnv('NEXT_PUBLIC_DR_PAGES', 'all');
    expect(await releaseDataReadable(false)).toBe(false);
  });

  it('reads the switch from the database once a minute', async () => {
    vi.useFakeTimers();
    answer = { data: true, error: null };
    expect(await releaseDataSignedOut()).toBe(true);
    answer = { data: false, error: null };
    expect(await releaseDataSignedOut()).toBe(true);   // memoized
    expect(calls).toEqual(['release_data_signed_out']);
    vi.advanceTimersByTime(61_000);
    expect(await releaseDataSignedOut()).toBe(false);
    expect(calls).toHaveLength(2);
  });

  it('a failed read is "needs an account", and is not kept', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    answer = { data: null, error: { message: 'down' } };
    expect(await releaseDataSignedOut()).toBe(false);
    answer = { data: true, error: null };
    expect(await releaseDataSignedOut()).toBe(true);
  });
});

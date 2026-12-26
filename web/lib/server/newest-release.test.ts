// The catalog the map draws, by account: live for whoever reads live, the
// newest browsable NIRSpec release for whoever reads release data, else none.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('server-only', () => ({}));
let access: { canReadLive: boolean; isLinkAccount: boolean } | null;
let signedOutData: boolean;
let releases: { tag: string; scope: string; state: string; field?: string }[];
let browsable: string[];
vi.mock('@/lib/auth/identity', () => ({
  getRequestIdentity: async () => ({ supabase: {} }),
  getRequestPrincipal: async () => (access ? { access } : null),
}));
vi.mock('@/lib/server/release-data', () => ({ releaseDataReadable: async (signedIn: boolean) => signedIn || signedOutData }));
vi.mock('@/lib/server/dr-releases', () => ({
  listReleases: async () => { if (!releases.length) throw new Error('down'); return releases; },
  releaseBrowsable: async (_: unknown, tag: string) => browsable.includes(tag),
}));

import { mapSource, newestRelease } from './newest-release';

const OUTSIDE = { canReadLive: false, isLinkAccount: false };
beforeEach(() => {
  access = OUTSIDE;
  signedOutData = false;
  releases = [
    { tag: 'a2744-v1', scope: 'imaging', state: 'published', field: 'a2744' },
    { tag: 'nirspec-v3', scope: 'nirspec', state: 'retired' },
    { tag: 'nirspec-v2', scope: 'nirspec', state: 'published' },
    { tag: 'nirspec-v1', scope: 'nirspec', state: 'published' },
  ];
  browsable = ['nirspec-v3', 'nirspec-v2', 'nirspec-v1'];
  vi.stubEnv('NEXT_PUBLIC_DR_PAGES', 'public');
});
afterEach(() => vi.unstubAllEnvs());
const tag = async () => { const s = await mapSource(); return s && (s.tag ?? s.kind); };

describe('mapSource', () => {
  it('is live for an account that reads live, a share link included', async () => {
    access = { canReadLive: true, isLinkAccount: false };
    expect(await tag()).toBe('live');
    access = { canReadLive: true, isLinkAccount: true };
    expect(await tag()).toBe('live');
  });

  it('is the newest published NIRSpec release that can be browsed for any other account', async () => {
    expect(await tag()).toBe('nirspec-v2');
    browsable = ['nirspec-v1'];
    expect(await tag()).toBe('nirspec-v1');
    browsable = [];
    expect(await tag()).toBeNull();
  });

  it('follows the release pages flag', async () => {
    vi.stubEnv('NEXT_PUBLIC_DR_PAGES', 'admin');
    expect(await tag()).toBeNull();
    vi.stubEnv('NEXT_PUBLIC_DR_PAGES', 'all');
    expect(await tag()).toBe('nirspec-v2');
  });

  it('is nothing signed out, unless release data is served signed out', async () => {
    access = null;
    expect(await tag()).toBeNull();
    signedOutData = true;
    expect(await tag()).toBe('nirspec-v2');
  });

  it('is nothing for a revoked share link, or when the releases cannot be read', async () => {
    access = { canReadLive: false, isLinkAccount: true };
    expect(await tag()).toBeNull();
    access = OUTSIDE;
    releases = [];
    const log = vi.spyOn(console, 'error').mockImplementation(() => {});
    expect(await tag()).toBeNull();
    log.mockRestore();
  });
});

describe("a field's newest imaging release", () => {
  it('is the published one of that field', async () => {
    expect((await newestRelease({ field: 'a2744' }))?.tag).toBe('a2744-v1');
    expect(await newestRelease({ field: 'cosmos' })).toBeNull();
    releases[0].state = 'retired';
    expect(await newestRelease({ field: 'a2744' })).toBeNull();
  });
});

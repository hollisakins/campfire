// openReader('release', tag): a release's data needs an account. A signed-out
// visitor is a 401 (the browser's sign-in prompt) unless the release pages are
// public and the database serves a release's data signed out; a snapshot
// always needs an account.
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

vi.mock('server-only', () => ({}));
let signedOutOpen = false;
vi.mock('@/lib/supabase/service', () => ({
  createServiceClient: () => ({ rpc: async () => ({ data: signedOutOpen, error: null }) }),
}));
const anonClient = { marker: 'anon' };
vi.mock('@/lib/supabase/server', () => ({ createClient: async () => anonClient }));
type Principal = { supabase: { marker: string }; access: { isAdmin: boolean; isLinkAccount: boolean } } | null;
let principal: Principal = null;
vi.mock('@/lib/auth/identity', () => ({ getRequestPrincipal: async () => principal }));

import { openReader } from './reader';
import { resetReleaseDataMemo } from '@/lib/server/release-data';

beforeEach(() => {
  signedOutOpen = false;
  principal = null;
  resetReleaseDataMemo();
  vi.stubEnv('NEXT_PUBLIC_DR_PAGES', 'public');
});
afterEach(() => vi.unstubAllEnvs());

describe('openReader', () => {
  it('signed out, a release is a 401 while its data needs an account', async () => {
    expect(await openReader('release', 'nirspec-v1.0')).toEqual({ ok: false, status: 401 });
    expect(await openReader('snapshot', 'nirspec-v1.0')).toEqual({ ok: false, status: 401 });
  });

  it('any account reads it as itself', async () => {
    principal = { supabase: { marker: 'user' }, access: { isAdmin: false, isLinkAccount: false } };
    const got = await openReader('release', 'nirspec-v1.0');
    expect(got.ok && got.supabase).toEqual({ marker: 'user' });
  });

  it('the switch open, a signed-out visitor reads it as anon where the pages are public', async () => {
    signedOutOpen = true;
    const got = await openReader('release', 'nirspec-v1.0');
    expect(got.ok && got.supabase).toBe(anonClient);
    vi.stubEnv('NEXT_PUBLIC_DR_PAGES', 'all');
    expect(await openReader('release', 'nirspec-v1.0')).toEqual({ ok: false, status: 401 });
    // a snapshot is never signed out
    vi.stubEnv('NEXT_PUBLIC_DR_PAGES', 'public');
    expect(await openReader('snapshot', 'nirspec-v1.0')).toEqual({ ok: false, status: 401 });
  });

  it('a share link reads as signed out: neither a release\'s data nor a snapshot', async () => {
    principal = { supabase: { marker: 'link' }, access: { isAdmin: false, isLinkAccount: true } };
    expect(await openReader('release', 'nirspec-v1.0')).toEqual({ ok: false, status: 401 });
    expect(await openReader('snapshot', 'nirspec-v1.0')).toEqual({ ok: false, status: 401 });
  });
});

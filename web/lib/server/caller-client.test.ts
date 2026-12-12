// callerClient: the anon key plus a session token minted for the authenticated
// user, so row-level security reads as that account (never the service role).
import { describe, it, expect, vi } from 'vitest';

vi.mock('server-only', () => ({}));
const made: { url: string; key: string; opts: { global: { headers: Record<string, string> } } }[] = [];
vi.mock('@supabase/supabase-js', () => ({
  createClient: (url: string, key: string, opts: never) => { made.push({ url, key, opts }); return { marker: 'client' }; },
}));
vi.mock('@/lib/auth/tokens', () => ({ generateSupabaseToken: async (user: string) => ({ token: `jwt-for-${user}`, expiresIn: 3600 }) }));

import { callerClient } from './caller-client';

describe('callerClient', () => {
  it('acts as the given user with the anon key', async () => {
    vi.stubEnv('NEXT_PUBLIC_SUPABASE_URL', 'http://sb');
    vi.stubEnv('NEXT_PUBLIC_SUPABASE_ANON_KEY', 'anon-key');
    vi.stubEnv('SUPABASE_URL', '');
    await callerClient('u-1');
    expect(made).toHaveLength(1);
    expect(made[0].url).toBe('http://sb');
    expect(made[0].key).toBe('anon-key');
    expect(made[0].opts.global.headers.Authorization).toBe('Bearer jwt-for-u-1');
    vi.unstubAllEnvs();
  });
});

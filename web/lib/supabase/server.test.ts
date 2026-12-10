import { describe, expect, it, vi } from 'vitest';

const calls: string[] = [];
vi.mock('next/headers', () => ({
  cookies: async () => ({ getAll: () => [], set: () => {} }),
  headers: async () => new Headers({ 'x-campfire-dr': 'DR-forged' }),
}));
vi.mock('@supabase/ssr', () => ({
  createServerClient: (_url: string, _key: string, opts: { global?: { headers?: Record<string, string> } }) => ({
    headers: opts.global?.headers ?? {},
    rpc: async (name: string) => { calls.push(`rpc:${name}`); return { data: null, error: null }; },
  }),
}));

import { createClient } from './server';

describe('createClient', () => {
  it('forwards no request header to the database and makes no call of its own', async () => {
    const c = (await createClient()) as unknown as { headers: Record<string, string> };
    expect(c.headers).toEqual({});
    expect(calls).toEqual([]);
  });
});

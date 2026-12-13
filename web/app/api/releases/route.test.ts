// GET /api/releases -- what the release selectors and the "Include proprietary
// data" switch read. has_snapshot is the database's answer for THIS viewer
// (dr_snapshot_readable): a sealed snapshot is offered only to an admin or a
// member of a program proprietary at its freeze.
import { describe, it, expect, beforeEach, vi } from 'vitest';

vi.mock('server-only', () => ({}));

let readableFor: Record<string, boolean> = {};
let registryError: { message: string } | null = null;
let rpcError: { message: string } | null = null;
const asked: string[] = [];
const rows = [
  { tag: 'nirspec-v1.0', scope: 'nirspec', field: null, version_label: 'v1.0', state: 'published', published_at: '2026-12-02T00:00:00Z', frozen_at: '2026-12-01T00:00:00Z' },
  { tag: 'nirspec-v0.9', scope: 'nirspec', field: null, version_label: 'v0.9', state: 'published', published_at: '2026-11-02T00:00:00Z', frozen_at: '2026-11-01T00:00:00Z' },
];
let principal: unknown = null;
const client = {
  from: (table: string) => {
    if (table === 'dr_releases') return { select: () => ({ not: async () => ({ data: rows, error: null }) }) };
    // the registry: both releases have a sealed snapshot
    return {
      select: async () => (registryError
        ? { data: null, error: registryError }
        : { data: rows.map((r) => ({ tag: r.tag, has_snapshot: true })), error: null }),
    };
  },
  rpc: async (fn: string, args: { p_tag: string }) => {
    expect(fn).toBe('dr_snapshot_readable');
    asked.push(args.p_tag);
    return rpcError ? { data: null, error: rpcError } : { data: readableFor[args.p_tag] === true, error: null };
  },
};
vi.mock('@/lib/auth/identity', () => ({ getRequestPrincipal: async () => principal }));

import { GET } from './route';

beforeEach(() => {
  asked.length = 0;
  registryError = null;
  rpcError = null;
  principal = { supabase: client };
});

describe('GET /api/releases', () => {
  it('offers a snapshot only where the database says this viewer may read it', async () => {
    readableFor = {};                                   // public programs only
    let body = await (await GET()).json();
    expect(body.releases.map((r: { tag: string; has_snapshot: boolean }) => [r.tag, r.has_snapshot]))
      .toEqual([['nirspec-v1.0', false], ['nirspec-v0.9', false]]);
    expect(asked.sort()).toEqual(['nirspec-v0.9', 'nirspec-v1.0']);
    readableFor = { 'nirspec-v1.0': true };             // a member of a program proprietary in that freeze
    body = await (await GET()).json();
    expect(body.releases.map((r: { tag: string; has_snapshot: boolean }) => [r.tag, r.has_snapshot]))
      .toEqual([['nirspec-v1.0', true], ['nirspec-v0.9', false]]);
  });

  it('a failed registry read or snapshot check is a JSON 500, never has_snapshot: false', async () => {
    const err = vi.spyOn(console, 'error').mockImplementation(() => {});
    registryError = { message: 'registry down' };
    let res = await GET();
    expect(res.status).toBe(500);
    expect(await res.json()).toEqual({ error: 'Internal server error' });
    registryError = null;
    rpcError = { message: 'rpc down' };
    res = await GET();
    expect(res.status).toBe(500);
    expect(await res.json()).toEqual({ error: 'Internal server error' });
    err.mockRestore();
  });

  it('401 signed out', async () => {
    principal = null;
    expect((await GET()).status).toBe(401);
  });
});

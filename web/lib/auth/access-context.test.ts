import { describe, it, expect, beforeEach, vi } from 'vitest';
import type { SupabaseClient } from '@supabase/supabase-js';
import type { Database } from "@/lib/supabase/database.types";
import {
  getAccessContext,
  invalidateAccessContext,
  linkMayDownload,
  ACCESS_CONTEXT_TTL_MS,
  DEAD_LINK_SCOPE,
  type AccessContext,
} from './access-context';

// ---------------------------------------------------------------------------
// A minimal fake of the PostgREST query builder: enough for the reads
// computeAccessContext() performs. Each table returns canned rows filtered by
// the .eq() calls it saw; `errors` forces a failure for a table.
// ---------------------------------------------------------------------------
type Row = Record<string, unknown>;
interface Fixture {
  user_profiles?: Row[];
  user_program_access?: Row[];
  programs?: Row[];
  share_links?: Row[];
  observations?: Row[];
  /** live_needs_internal(); off as in the database */
  liveNeedsInternal?: boolean;
  errors?: Partial<Record<string, { message: string }>>;
}

function fakeDb(fx: Fixture, calls: string[] = []): SupabaseClient<Database> {
  const from = (table: string) => {
    calls.push(table);
    const filters: [string, unknown][] = [];
    const rows = () => {
      const all = (fx[table as keyof Fixture] as Row[] | undefined) ?? [];
      return all.filter(r => filters.every(([k, v]) => r[k] === v));
    };
    const result = (data: unknown) =>
      Promise.resolve(fx.errors?.[table] ? { data: null, error: fx.errors[table] } : { data, error: null });
    const builder = {
      select: () => builder,
      eq: (k: string, v: unknown) => {
        filters.push([k, v]);
        return builder;
      },
      maybeSingle: () => result(rows()[0] ?? null),
      single: () => result(rows()[0] ?? null),
      then: (onOk: (v: unknown) => unknown, onErr?: (e: unknown) => unknown) =>
        result(rows()).then(onOk, onErr),
    };
    return builder;
  };
  const rpc = (name: string) =>
    Promise.resolve(fx.errors?.[name] ? { data: null, error: fx.errors[name] } : { data: fx.liveNeedsInternal ?? false, error: null });
  return { from, rpc } as unknown as SupabaseClient<Database>;
}

const U = '00000000-0000-0000-0000-00000000000a';
const programs = [
  { program_slug: 'pub1', is_public: true },
  { program_slug: 'pub2', is_public: true },
  { program_slug: 'priv1', is_public: false },
  { program_slug: 'priv2', is_public: false },
];

beforeEach(() => {
  invalidateAccessContext();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe('getAccessContext — mirrors accessible_program_slugs()', () => {
  it('ordinary user: grants ∪ public, not admin, no link scope', async () => {
    const ctx = await getAccessContext(
      U,
      fakeDb({
        user_profiles: [{ user_id: U, is_admin: false, is_link_account: false, can_comment: true, can_inspect: false }],
        user_program_access: [{ user_id: U, program_slug: 'priv1' }, { user_id: 'someone-else', program_slug: 'priv2' }],
        programs,
      })
    );
    expect(ctx.isAdmin).toBe(false);
    expect(ctx.isLinkAccount).toBe(false);
    expect(ctx.linkScope).toBeNull();
    expect(ctx.canComment).toBe(true);
    expect(ctx.canInspect).toBe(false);
    expect(ctx.hasProfile).toBe(true);
    expect([...ctx.accessibleSlugs].sort()).toEqual(['priv1', 'pub1', 'pub2']);
    expect(ctx.grantedSlugs).toEqual(['priv1']);
  });

  it('user without a profile row is an ordinary user with public access only', async () => {
    const ctx = await getAccessContext(U, fakeDb({ user_profiles: [], user_program_access: [], programs }));
    expect(ctx.hasProfile).toBe(false);
    expect(ctx.isLinkAccount).toBe(false);
    expect([...ctx.accessibleSlugs].sort()).toEqual(['pub1', 'pub2']);
  });

  it('admin: every program', async () => {
    const ctx = await getAccessContext(
      U,
      fakeDb({
        user_profiles: [{ user_id: U, is_admin: true, is_link_account: false }],
        user_program_access: [],
        programs,
      })
    );
    expect(ctx.isAdmin).toBe(true);
    expect([...ctx.accessibleSlugs].sort()).toEqual(['priv1', 'priv2', 'pub1', 'pub2']);
  });

  it('active observation-scoped link: only that observation’s program, no public union', async () => {
    const ctx = await getAccessContext(
      U,
      fakeDb({
        user_profiles: [{ user_id: U, is_admin: true /* ignored for links */, is_link_account: true }],
        user_program_access: [{ user_id: U, program_slug: 'priv2' }], // ignored for links
        programs,
        share_links: [
          { link_user_id: U, observation: 'obs-1', field: null, allow_download: true, include_drafts: false, revoked_at: null, expires_at: null },
        ],
        observations: [{ observation: 'obs-1', program_slug: 'priv1' }],
      })
    );
    expect(ctx.isAdmin).toBe(false);
    expect(ctx.isLinkAccount).toBe(true);
    expect(ctx.linkScope).toEqual({ active: true, observation: 'obs-1', field: null, allowDownload: true, includeDrafts: false, expiresAt: null });
    expect(ctx.accessibleSlugs).toEqual(['priv1']);
  });

  it('active field-scoped link: no program slugs at all', async () => {
    const ctx = await getAccessContext(
      U,
      fakeDb({
        user_profiles: [{ user_id: U, is_link_account: true }],
        programs,
        share_links: [{ link_user_id: U, observation: null, field: 'cosmos', allow_download: false, include_drafts: true, revoked_at: null, expires_at: null }],
      })
    );
    expect(ctx.linkScope?.active).toBe(true);
    expect(ctx.linkScope?.field).toBe('cosmos');
    expect(ctx.accessibleSlugs).toEqual([]);
  });

  it('revoked or expired link: dead scope, sees nothing', async () => {
    for (const link of [
      { revoked_at: '2026-01-01T00:00:00Z', expires_at: null },
      { revoked_at: null, expires_at: '2020-01-01T00:00:00Z' },
    ]) {
      invalidateAccessContext();
      const ctx = await getAccessContext(
        U,
        fakeDb({
          user_profiles: [{ user_id: U, is_link_account: true }],
          programs,
          share_links: [{ link_user_id: U, observation: 'obs-1', field: null, ...link }],
          observations: [{ observation: 'obs-1', program_slug: 'priv1' }],
        })
      );
      expect(ctx.linkScope).toEqual(DEAD_LINK_SCOPE);
      expect(ctx.accessibleSlugs).toEqual([]);
    }
  });

  // can_read_live(): guarded in SQL by supabase/tests/check_live_internal.sql.
  it('the live catalog, by the switch and the account', async () => {
    const link = { link_user_id: U, observation: 'obs-1', field: null, allow_download: true, include_drafts: false, revoked_at: null, expires_at: null };
    const read = async (profile: Row, liveNeedsInternal: boolean) => {
      invalidateAccessContext();
      const ctx = await getAccessContext(U, fakeDb({
        user_profiles: [{ user_id: U, ...profile }], user_program_access: [], programs, liveNeedsInternal,
        share_links: [link], observations: [{ observation: 'obs-1', program_slug: 'priv1' }],
      }));
      return [ctx.canReadLive, ctx.accessibleSlugs.length];
    };
    expect(await read({ is_internal: false }, false)).toEqual([true, 2]);
    expect(await read({ is_internal: false }, true)).toEqual([false, 0]);
    expect(await read({ is_internal: true }, true)).toEqual([true, 2]);
    expect(await read({ is_internal: false, is_admin: true }, true)).toEqual([true, 4]);
    expect(await read({ is_internal: false, is_link_account: true }, true)).toEqual([true, 1]);
  });

  it('fails closed when the switch cannot be read', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const ctx = await getAccessContext(U, fakeDb({
      user_profiles: [{ user_id: U, is_internal: true }], programs, errors: { live_needs_internal: { message: 'boom' } },
    }));
    expect([ctx.canReadLive, ctx.accessibleSlugs.length]).toEqual([false, 0]);
  });

  it('fails closed on a query error and does not cache the failure', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const calls: string[] = [];
    const broken = fakeDb({ programs, errors: { user_profiles: { message: 'boom' } } }, calls);
    const ctx = await getAccessContext(U, broken);
    expect(ctx.isAdmin).toBe(false);
    expect(ctx.isLinkAccount).toBe(true);
    expect(ctx.linkScope).toEqual(DEAD_LINK_SCOPE);
    expect(ctx.accessibleSlugs).toEqual([]);

    // Next call recomputes (the failure was not memoized).
    const calls2: string[] = [];
    const ok = await getAccessContext(U, fakeDb({ user_profiles: [], programs }, calls2));
    expect(calls2.length).toBeGreaterThan(0);
    expect([...ok.accessibleSlugs].sort()).toEqual(['pub1', 'pub2']);
  });
});

describe('getAccessContext — memo', () => {
  const fx: Fixture = { user_profiles: [{ user_id: U, is_admin: false, is_link_account: false }], user_program_access: [], programs };

  it('computes once per user within the TTL and shares in-flight work', async () => {
    const calls: string[] = [];
    const db = fakeDb(fx, calls);
    const [a, b] = await Promise.all([getAccessContext(U, db), getAccessContext(U, db)]);
    expect(a).toBe(b);
    const after = calls.length;
    await getAccessContext(U, db);
    expect(calls.length).toBe(after); // hit
    expect(after).toBe(3); // profile + grants + programs, one wave
  });

  it('recomputes after the TTL and after invalidation', async () => {
    vi.useFakeTimers();
    const calls: string[] = [];
    const db = fakeDb(fx, calls);
    await getAccessContext(U, db);
    const n = calls.length;
    vi.advanceTimersByTime(ACCESS_CONTEXT_TTL_MS + 1);
    await getAccessContext(U, db);
    expect(calls.length).toBe(2 * n);
    invalidateAccessContext(U);
    await getAccessContext(U, db);
    expect(calls.length).toBe(3 * n);
  });

  it('does not memoize link accounts beyond the in-flight computation', async () => {
    const calls: string[] = [];
    const db = fakeDb(
      {
        user_profiles: [{ user_id: U, is_admin: false, is_link_account: true, can_comment: false, can_inspect: false }],
        share_links: [{ link_user_id: U, observation: null, field: 'cosmos', allow_download: true, include_drafts: false, revoked_at: null, expires_at: null }],
        programs,
      },
      calls
    );
    const [a, b] = await Promise.all([getAccessContext(U, db), getAccessContext(U, db)]);
    expect(a).toBe(b);
    expect(a.isLinkAccount).toBe(true);
    const after = calls.length;
    // A revocation stamped elsewhere is visible on the very next call.
    const revokedDb = fakeDb({
      user_profiles: [{ user_id: U, is_admin: false, is_link_account: true, can_comment: false, can_inspect: false }],
      share_links: [{ link_user_id: U, observation: null, field: 'cosmos', allow_download: true, include_drafts: false, revoked_at: '2026-01-01T00:00:00Z', expires_at: null }],
      programs,
    });
    const c = await getAccessContext(U, revokedDb);
    expect(calls.length).toBe(after);
    expect(c.linkScope).toEqual(DEAD_LINK_SCOPE);
  });

  it('keys by user', async () => {
    const calls: string[] = [];
    const db = fakeDb(fx, calls);
    await getAccessContext(U, db);
    await getAccessContext('00000000-0000-0000-0000-00000000000b', db);
    expect(calls.length).toBe(6);
  });
});

// ---------------------------------------------------------------------------
// linkMayDownload: the mirror of link_allows_download() that the two
// service-role bulk-download paths consult (minting the script's credential
// and spending it). It must say yes to exactly one shape — a live, scoped
// link with allow_download — because nothing downstream re-derives it.
// ---------------------------------------------------------------------------
describe('linkMayDownload', () => {
  const ctx = (linkScope: AccessContext['linkScope']): AccessContext =>
    ({ linkScope } as AccessContext);
  const live = { active: true, observation: null, field: 'cosmos', allowDownload: true, includeDrafts: false, expiresAt: null };

  it('yes for a live scoped link that permits downloads, on either axis', () => {
    expect(linkMayDownload(ctx(live))).toBe(true);
    expect(linkMayDownload(ctx({ ...live, observation: 'obs-1', field: null }))).toBe(true);
  });

  it('no for downloads off, revoked/expired, unscoped, or an ordinary user', () => {
    expect(linkMayDownload(ctx({ ...live, allowDownload: false }))).toBe(false);
    expect(linkMayDownload(ctx({ ...live, active: false }))).toBe(false);
    expect(linkMayDownload(ctx(DEAD_LINK_SCOPE))).toBe(false);
    expect(linkMayDownload(ctx({ ...live, field: null }))).toBe(false);
    expect(linkMayDownload(ctx(null))).toBe(false);
  });
});

// Per-user access context with a short-TTL memo (perf T2-B, #505).
//
// One object answers every "what may this user see" question the server
// asks — admin flag, share-link scope, accessible program slugs — computed
// once per user per instance per TTL instead of once per server action /
// route handler. It generalizes the memo that #412 added for the /sync/*
// fan-out to every server entry point.
//
// SEMANTICS mirror the SQL authority `accessible_program_slugs()`
// (supabase/schemas/functions.sql), which every program-gated RLS policy
// routes through, for every principal shape:
//   - ordinary user: grants (user_program_access) ∪ public programs
//   - admin: every program (the single point where operators inherit access)
//   - link account: ONLY its scoped observation's program; no is_public
//     union, no grants; a field-scoped
//     link gets '{}' (NIRCam narrows on the field axis instead)
//   - revoked / expired link, or an unreadable profile: nothing (fail-closed)
//   - an account that may not read the live catalog (can_read_live(): the
//     switch live_needs_internal() is on and the account is not internal):
//     nothing here; it reads the data releases, which have their own rules
// Keep the two in lock-step; lib/auth/access-context.test.ts pins them.
//
// STALENESS. A grant, revocation, promotion or link revocation can lag by up
// to ACCESS_CONTEXT_TTL_MS on a warm instance (the same window the sync memo
// already accepted). Where the caller queries through the user's own
// cookie session, RLS still enforces the real answer at the database — a
// stale, wider slug list cannot leak rows, a stale narrower one only hides
// newly granted data for the window. The bearer /api/v1 routes authorize with
// the service role and rely on this set, so the window is real there.
// Mutation paths call invalidateAccessContext() so the instance that handled
// the change answers freshly at once. Link accounts are exempt from the memo
// altogether: their scope is enforced by service-role routes with no RLS
// backstop, and link traffic is negligible.

import type { SupabaseClient } from '@supabase/supabase-js';
import type { Database } from "@/lib/supabase/database.types";
import { createServiceClient } from '@/lib/supabase/service';

/**
 * The share-link scope for a link account, or null for an ordinary user.
 * An inactive (revoked or expired) link resolves to active: false, which
 * callers must treat as "sees nothing" — never as "ordinary user".
 */
export interface LinkScope {
  active: boolean;
  observation: string | null;
  field: string | null;
  allowDownload: boolean;
  includeDrafts: boolean;
  /** share_links.expires_at, or null when the link never expires. Callers
   *  minting a credential for the link cap it here (lib/auth/tokens.ts). */
  expiresAt: string | null;
}

export const DEAD_LINK_SCOPE: LinkScope = Object.freeze({
  active: false, observation: null, field: null, allowDownload: false, includeDrafts: false,
  expiresAt: null,
});

/**
 * Whether a link account's scope permits downloading bytes at all: the link
 * must be live (not revoked, not expired), carry a scope, and have
 * allow_download set. The SQL authority is link_allows_download(), ANDed into
 * the storage_objects SELECT policy; this is the mirror for the service-role
 * paths that do not run under RLS — minting a bulk-download credential
 * (lib/actions/download-token.ts) and spending one (the storage download
 * route). False for an ordinary user, who has no link scope at all: callers
 * ask it only after checking isLinkAccount.
 */
export function linkMayDownload(access: AccessContext): boolean {
  const scope = access.linkScope;
  return (
    !!scope &&
    scope.active &&
    scope.allowDownload &&
    (scope.observation !== null || scope.field !== null)
  );
}

export interface AccessContext {
  userId: string;
  /** user_profiles.is_admin — NEVER inferred from program slugs. */
  isAdmin: boolean;
  canComment: boolean;
  canInspect: boolean;
  /** True when the account was minted by a share link (or its profile is unreadable). */
  isLinkAccount: boolean;
  /** null for ordinary users; DEAD_LINK_SCOPE for a revoked/expired link. */
  linkScope: LinkScope | null;
  /** Program slugs this user may read, per accessible_program_slugs(). */
  accessibleSlugs: string[];
  /** Explicit grants only (user_program_access), for the access-code prompt. */
  grantedSlugs: string[];
  /** Whether a user_profiles row exists (invited accounts may not have one yet). */
  hasProfile: boolean;
  /** May read the live catalog at all, per can_read_live(). Imaging and other
   *  rows no program owns have no other test: check it wherever the service
   *  role reads live rows for a user. */
  canReadLive: boolean;
}

export const ACCESS_CONTEXT_TTL_MS = 60_000;
const ACCESS_CONTEXT_CACHE_MAX = 1000;

type Entry = { promise: Promise<AccessContext>; expiresAt: number };
const cache = new Map<string, Entry>();

/** Fail-closed context: sees nothing, may do nothing. Never cached. */
function deadContext(userId: string): AccessContext {
  return {
    userId,
    isAdmin: false,
    canComment: false,
    canInspect: false,
    isLinkAccount: true,
    linkScope: DEAD_LINK_SCOPE,
    accessibleSlugs: [],
    grantedSlugs: [],
    hasProfile: false,
    canReadLive: false,
  };
}

async function computeAccessContext(userId: string, db: SupabaseClient<Database>): Promise<AccessContext> {
  // One wall-clock hop: the independent reads in parallel.
  const [profileRes, grantsRes, programsRes, switchRes] = await Promise.all([
    db
      .from('user_profiles')
      .select('is_admin, is_link_account, can_comment, can_inspect, is_internal')
      .eq('user_id', userId)
      .maybeSingle(),
    db.from('user_program_access').select('program_slug').eq('user_id', userId),
    db.from('programs').select('program_slug, is_public'),
    db.rpc('live_needs_internal'),
  ]);

  if (profileRes.error || grantsRes.error || programsRes.error || switchRes.error) {
    throw profileRes.error ?? grantsRes.error ?? programsRes.error ?? switchRes.error;
  }

  // maybeSingle: an authenticated user with NO profile row is a real,
  // pre-existing state (invited accounts before /welcome creates it) and must
  // resolve as an ordinary user with no grants — not as a dead link.
  const profile = profileRes.data as
    | { is_admin: boolean | null; is_link_account: boolean | null; can_comment: boolean | null; can_inspect: boolean | null; is_internal: boolean }
    | null;
  const grantedSlugs = (grantsRes.data ?? []).map((r: { program_slug: string }) => r.program_slug);
  const programs = (programsRes.data ?? []) as { program_slug: string; is_public: boolean | null }[];

  const base = {
    userId,
    isAdmin: profile?.is_admin === true,
    canComment: profile?.can_comment === true,
    canInspect: profile?.can_inspect === true,
    hasProfile: profile !== null,
    grantedSlugs,
  };

  if (profile?.is_link_account === true) {
    const { data: link, error: linkErr } = await db
      .from('share_links')
      .select('observation, field, allow_download, include_drafts, revoked_at, expires_at')
      .eq('link_user_id', userId)
      .maybeSingle();
    if (linkErr) throw linkErr;

    const active =
      !!link &&
      link.revoked_at === null &&
      (link.expires_at === null || new Date(link.expires_at) > new Date());
    if (!active) {
      return { ...base, isAdmin: false, isLinkAccount: true, linkScope: DEAD_LINK_SCOPE, accessibleSlugs: [], canReadLive: false };
    }

    const linkScope: LinkScope = {
      active: true,
      observation: link.observation ?? null,
      field: link.field ?? null,
      allowDownload: link.allow_download === true,
      includeDrafts: link.include_drafts === true,
      expiresAt: link.expires_at ?? null,
    };

    let accessibleSlugs: string[] = [];
    if (linkScope.observation) {
      const { data: obs, error: obsErr } = await db
        .from('observations')
        .select('program_slug')
        .eq('observation', linkScope.observation)
        .maybeSingle();
      if (obsErr) throw obsErr;
      if (obs?.program_slug) accessibleSlugs = [obs.program_slug];
    }
    // A link account is never an admin for authorization purposes, whatever
    // the profile row says — the SQL side has no admin union for links either.
    return { ...base, isAdmin: false, isLinkAccount: true, linkScope, accessibleSlugs, canReadLive: true };
  }

  // can_read_live(); only an explicit false opens it to everyone
  const canReadLive = switchRes.data === false || base.isAdmin || profile?.is_internal === true;
  const accessibleSlugs = !canReadLive ? [] : base.isAdmin
    ? programs.map(p => p.program_slug)
    : [...new Set([...programs.filter(p => p.is_public === true).map(p => p.program_slug), ...grantedSlugs])];

  return { ...base, isLinkAccount: false, linkScope: null, accessibleSlugs, canReadLive };
}

function sweep(now: number): void {
  if (cache.size < ACCESS_CONTEXT_CACHE_MAX) return;
  for (const [k, v] of cache) {
    if (v.expiresAt <= now) cache.delete(k);
  }
}

/**
 * The user's access context, memoized per instance for ACCESS_CONTEXT_TTL_MS.
 * Concurrent callers for the same user share one in-flight computation. A
 * failed computation is never cached and resolves to the fail-closed dead
 * context, so a transient error costs one request, not a minute of lockout.
 * Link accounts are not memoized either (see below).
 *
 * `db` is injectable for tests; production callers omit it.
 */
export function getAccessContext(userId: string, db?: SupabaseClient<Database>): Promise<AccessContext> {
  const now = Date.now();
  const hit = cache.get(userId);
  if (hit && hit.expiresAt > now) return hit.promise;

  sweep(now);
  // Built in two steps so the settle handlers can compare against the entry.
  const entry = { expiresAt: now + ACCESS_CONTEXT_TTL_MS } as Entry;
  entry.promise = computeAccessContext(userId, db ?? createServiceClient())
    .then(ctx => {
      // Link accounts are never memoized beyond the in-flight dedup: the
      // cookie-capable cutout routes authorize them with the service role
      // (no RLS backstop), so a revocation on another instance or a passed
      // expires_at must bite on the very next request, as it did before
      // #505. Link traffic is a rounding error, so this costs nothing.
      if (ctx.isLinkAccount && cache.get(userId) === entry) cache.delete(userId);
      return ctx;
    })
    .catch(err => {
      console.error('Failed to resolve access context; failing closed:', err);
      if (cache.get(userId) === entry) cache.delete(userId);
      return deadContext(userId);
    });
  cache.set(userId, entry);
  return entry.promise;
}

/**
 * Drop the memoized context for one user (or everyone) on this instance.
 * Call after a grant / revocation / promotion / link revocation so the
 * instance that handled the mutation answers freshly on the next request.
 */
export function invalidateAccessContext(userId?: string): void {
  if (userId === undefined) cache.clear();
  else cache.delete(userId);
}

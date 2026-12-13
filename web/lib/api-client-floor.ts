/**
 * The enforced Python client floor for /api/v1.
 *
 * `minimum` in /api/v1/version is advisory: a client below it prints a
 * warning and carries on. ENFORCED_CLIENT_FLOOR is the hard one: middleware
 * answers every /api/v1 request from a Python client older than it with 426,
 * except /api/v1/version (so an old client can still learn the floor) and
 * the auth routes below.
 *
 * Only the Python client is ever refused, recognized by the User-Agent it
 * sends (`campfire-python/X.Y.Z`, python/campfire/api/session.py). A browser,
 * curl, or a header that does not parse is never refused.
 *
 * The edge-safe imports (no `server-only`, no database) are deliberate:
 * middleware imports this module.
 */
import { NextResponse } from 'next/server';

/**
 * Lowest Python client release the API serves (also SYNC_CLIENT_FLOOR,
 * lib/api-sync-pagination.ts). 0.5.0 is where the sync walk became
 * keyset-only; 2.0.0 (the renamed keys) is set by the release commit,
 * `scripts/release-pr.sh --client 2.0.0 --enforce-floor`, never by a PR: the
 * dev branch's own client reports the previous release until then.
 */
export const ENFORCED_CLIENT_FLOOR = '0.5.0';

/**
 * Routes that never refuse a client. `version` must answer an old client.
 * The auth routes are exempt because the client's device-flow and token
 * modules (python/campfire/auth/device_flow.py, tokens.py) send a fixed
 * `campfire-python/0.1.0` whatever the installed release, so gating them
 * would lock every client out of sign-in and token refresh. An old client is
 * still refused at its first data request. Drop the auth entries once those
 * modules send the real version and the floor is at or above that release.
 */
const EXEMPT_PATHS = new Set([
  '/api/v1/version',
  '/api/v1/auth/device',
  '/api/v1/auth/device/token',
  '/api/v1/auth/refresh',
]);

export type ReleaseVersion = readonly [number, number, number];

/**
 * The numeric release `X.Y.Z` at the start of a version string, ignoring any
 * pre-release, dev or local suffix (`1.0.1.dev3+g1234` -> [1, 0, 1]); null
 * when the string does not start with three numeric parts.
 */
export function parseRelease(version: string): ReleaseVersion | null {
  const m = /^(\d+)\.(\d+)\.(\d+)(?![\d])/.exec(version);
  if (!m) return null;
  return [Number(m[1]), Number(m[2]), Number(m[3])];
}

/** Negative, zero or positive as release `a` is below, equal to or above `b`. */
export function compareRelease(a: ReleaseVersion, b: ReleaseVersion): number {
  for (let i = 0; i < 3; i++) {
    if (a[i] !== b[i]) return a[i] - b[i];
  }
  return 0;
}

/**
 * The Python client's release from a User-Agent header, or null when the
 * request is not from the Python client or its version does not parse.
 */
export function pythonClientVersion(userAgent: string | null | undefined): ReleaseVersion | null {
  if (!userAgent) return null;
  const m = /(?:^|\s)campfire-python\/(\S+)/.exec(userAgent);
  return m ? parseRelease(m[1]) : null;
}

/** True for a path that the floor applies to. */
export function isGatedApiPath(pathname: string): boolean {
  const path = pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname;
  if (path !== '/api/v1' && !path.startsWith('/api/v1/')) return false;
  return !EXEMPT_PATHS.has(path);
}

/** 426 for a Python client below the enforced floor; null otherwise. */
export function rejectOldClient(request: Request): NextResponse | null {
  const version = pythonClientVersion(request.headers.get('user-agent'));
  if (!version) return null;
  const floor = parseRelease(ENFORCED_CLIENT_FLOOR)!;
  if (compareRelease(version, floor) >= 0) return null;
  return NextResponse.json(
    {
      error: `campfire Python client v${version.join('.')} is no longer supported`,
      details:
        `The API requires the campfire Python client v${ENFORCED_CLIENT_FLOOR} or later: upgrade ` +
        `with "git pull && python3 install.py" (repo checkout) or "pip install -U campfire-jwst".`,
      minimum_client_version: ENFORCED_CLIENT_FLOOR,
    },
    { status: 426, headers: { 'X-Campfire-Minimum-Client': ENFORCED_CLIENT_FLOOR } },
  );
}

import 'server-only';

import type { NextRequest } from 'next/server';
import { authenticateApiRequest } from '@/lib/api-auth';
import { getRequestPrincipal } from '@/lib/auth/identity';
import { drPagesAccess, drPagesMode } from '@/lib/dr-pages';
import { releaseViewer, type ReleaseViewer } from '@/lib/server/dr-releases';
import { callerClient } from '@/lib/server/caller-client';
import { releaseDataReadable } from '@/lib/server/release-data';

/**
 * The viewer of a release route (`/api/dr/*`), or null when the pages flag
 * does not admit this request (flag off, a link account, signed out while
 * the pages need an account). Signed out under `NEXT_PUBLIC_DR_PAGES=public`
 * it reads as `anon`, under the policies.
 */
export async function requestReleaseViewer(): Promise<ReleaseViewer | null> {
  const principal = await getRequestPrincipal();
  const access = drPagesAccess(drPagesMode(), {
    signedIn: principal !== null,
    isAdmin: principal?.access.isAdmin ?? false,
    isLinkAccount: principal?.access.isLinkAccount ?? false,
  });
  return access === 'show' ? await releaseViewer(principal) : null;
}

/**
 * The viewer of a release data route (`/api/dr/bundle`, `/api/dr/table`):
 * the release route's viewer when they may read the release's data
 * (`releaseDataReadable`: any account, signed out only while the database
 * serves it signed out). An account is the cookie session or, for a script,
 * a bearer credential (`authenticateApiRequest`, read as that account by
 * `callerClient`); a credential that is sent must be valid. 401 for a
 * signed-out request the pages admit, or a bad credential; 404 where the
 * pages do not admit the caller.
 */
export async function requestReleaseDataViewer(request: NextRequest): Promise<{ viewer: ReleaseViewer } | { status: 401 | 404 }> {
  if (request.headers.get('authorization')) {
    const principal = await authenticateApiRequest(request);
    if (!principal) return { status: 401 };
    const access = drPagesAccess(drPagesMode(), { signedIn: true, isAdmin: principal.access.isAdmin, isLinkAccount: false });
    if (access !== 'show') return { status: 404 };
    return { viewer: { supabase: await callerClient(principal.userId), signedIn: true } };
  }
  const viewer = await requestReleaseViewer();
  if (!viewer) return { status: 404 };
  return (await releaseDataReadable(viewer.signedIn)) ? { viewer } : { status: 401 };
}

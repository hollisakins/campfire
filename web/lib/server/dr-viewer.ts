import 'server-only';

import { getRequestPrincipal } from '@/lib/auth/identity';
import { drPagesAccess, drPagesMode } from '@/lib/dr-pages';
import { releaseViewer, type ReleaseViewer } from '@/lib/server/dr-releases';

/**
 * The viewer of a release route (`/api/dr/*`), or null when the pages flag
 * does not admit this request (flag off, a link account, signed out while
 * the pages need an account). Signed out under `NEXT_PUBLIC_DR_PAGES=public`
 * it is the scoped public read (`ReleaseViewer.publicOnly`).
 */
export async function requestReleaseViewer(): Promise<ReleaseViewer | null> {
  const principal = await getRequestPrincipal();
  const access = drPagesAccess(drPagesMode(), {
    signedIn: principal !== null,
    isAdmin: principal?.access.isAdmin ?? false,
    isLinkAccount: principal?.access.isLinkAccount ?? false,
  });
  return access === 'show' ? releaseViewer(principal) : null;
}

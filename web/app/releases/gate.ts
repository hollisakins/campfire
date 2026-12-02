import 'server-only';

import { notFound } from 'next/navigation';
import { getRequestPrincipal, type RequestPrincipal } from '@/lib/auth/identity';
import { drPagesAccess, drPagesMode } from '@/lib/dr-pages';
import { releaseViewer, type ReleaseViewer } from '@/lib/server/dr-releases';

/**
 * The NEXT_PUBLIC_DR_PAGES gate shared by the /releases pages: the viewer's
 * principal when the pages show, null when a sign-in prompt should render,
 * and a 404 otherwise (flag off, admin mode for a non-admin, link accounts).
 */
export async function releasePagesPrincipal(): Promise<RequestPrincipal | null> {
  const principal = await getRequestPrincipal();
  const access = drPagesAccess(drPagesMode(), {
    signedIn: principal !== null,
    isAdmin: principal?.access.isAdmin ?? false,
    isLinkAccount: principal?.access.isLinkAccount ?? false,
  });
  if (access === 'not-found') notFound();
  return access === 'show' ? principal : null;
}

/**
 * Who reads the /releases pages: the viewer (their own client, or the
 * anonymous one for a signed-out visitor when the flag is `public`), null when
 * a sign-in prompt should render, and a 404 otherwise.
 */
export async function releasePagesViewer(): Promise<ReleaseViewer | null> {
  const principal = await getRequestPrincipal();
  const access = drPagesAccess(drPagesMode(), {
    signedIn: principal !== null,
    isAdmin: principal?.access.isAdmin ?? false,
    isLinkAccount: principal?.access.isLinkAccount ?? false,
  });
  if (access === 'not-found') notFound();
  return access === 'show' ? await releaseViewer(principal) : null;
}

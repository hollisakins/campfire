import 'server-only';

import { notFound } from 'next/navigation';
import { getRequestPrincipal } from '@/lib/auth/identity';
import { drPagesAccess, drPagesMode, drPagesViewer } from '@/lib/dr-pages';
import { releaseLabel } from '@/lib/dr-releases';
import { getRelease, releaseViewer, type ReleaseViewer } from '@/lib/server/dr-releases';
import { releaseDataReadable } from '@/lib/server/release-data';

/**
 * Who reads the /releases pages (the NEXT_PUBLIC_DR_PAGES gate): the viewer (their own client, or the
 * anonymous one for a signed-out visitor when the flag is `public`), null when
 * a sign-in prompt should render, and a 404 otherwise.
 */
export async function releasePagesViewer(): Promise<ReleaseViewer | null> {
  const principal = await getRequestPrincipal();
  const access = drPagesAccess(drPagesMode(), drPagesViewer(principal?.access));
  if (access === 'not-found') notFound();
  return access === 'show' ? await releaseViewer(principal) : null;
}

/**
 * Who reads a release's data on the /releases/<tag>/browse pages: the
 * viewer of the release pages when they may read the data
 * (`releaseDataReadable`: any account; signed out only while the database's
 * switch is open), null when a sign-in prompt should render, and a 404
 * where the pages are not shown.
 */
export async function releaseDataViewer(): Promise<ReleaseViewer | null> {
  const viewer = await releasePagesViewer();
  if (!viewer) return null;
  return (await releaseDataReadable(viewer.signedIn)) ? viewer : null;
}

/** A release's name for a browser title; signed out, or where the account may not read the release, the
 *  tag, as in the address. Never a 404: whether the page shows is the page's to decide. */
export async function releaseTitle(tag: string): Promise<string> {
  const principal = await getRequestPrincipal();
  const release = principal && (await getRelease(principal.supabase, tag).catch(() => null));
  return release ? releaseLabel(release, 'list') : tag;
}

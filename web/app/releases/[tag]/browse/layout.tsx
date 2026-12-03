import { notFound } from 'next/navigation';
import { SignInPrompt } from '@/components/sources/SignInPrompt';
import { releaseReadable } from '@/lib/dr-releases';
import { getReadableRelease } from '@/lib/server/dr-releases';
import { releasePagesViewer } from '../../gate';

export const dynamic = 'force-dynamic';

const TAG_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$/;

/**
 * /releases/<tag>/browse: a release's own browser. The address names the
 * release (lib/sources/source.ts); the pages below read it through
 * /api/catalog/release/<tag> and never the live catalog. Who may open it is
 * the release pages' rule (NEXT_PUBLIC_DR_PAGES): signed out when the flag
 * is `public`.
 */
export default async function ReleaseBrowseLayout({
  children, params,
}: {
  children: React.ReactNode;
  params: Promise<{ tag: string }>;
}) {
  const tag = decodeURIComponent((await params).tag);
  if (!TAG_RE.test(tag)) notFound();
  const viewer = await releasePagesViewer();
  if (!viewer) return <SignInPrompt title="Sign in to browse this release" />;
  const release = await getReadableRelease(viewer, tag);
  if (!release || !releaseReadable(release.state)) notFound();
  return children;
}

import type { Metadata } from 'next';
import { notFound } from 'next/navigation';
import { SignInPrompt } from '@/components/sources/SignInPrompt';
import { releaseReadable } from '@/lib/dr-releases';
import { getReadableRelease } from '@/lib/server/dr-releases';
import { releaseDataViewer, releaseTitle } from '../../gate';

export const dynamic = 'force-dynamic';

const TAG_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$/;

export async function generateMetadata({ params }: { params: Promise<{ tag: string }> }): Promise<Metadata> {
  return { title: `${await releaseTitle(decodeURIComponent((await params).tag))} - CAMPFIRE` };
}

/**
 * /releases/<tag>/browse: a release's own browser. The address names the
 * release (lib/sources/source.ts); the pages below read it through
 * /api/catalog/release/<tag> and never the live catalog. Its data needs an
 * account (`releaseDataViewer`): a signed-out visitor gets the sign-in
 * prompt, and the page's data is not loaded, unless the database's switch
 * (`release_data_signed_out()`) is open and the pages are public.
 */
export default async function ReleaseBrowseLayout({
  children, params,
}: {
  children: React.ReactNode;
  params: Promise<{ tag: string }>;
}) {
  const tag = decodeURIComponent((await params).tag);
  if (!TAG_RE.test(tag)) notFound();
  const viewer = await releaseDataViewer();
  if (!viewer) return <SignInPrompt title="Sign in to browse this release" />;
  const release = await getReadableRelease(viewer, tag);
  if (!release || !releaseReadable(release.state)) notFound();
  return children;
}

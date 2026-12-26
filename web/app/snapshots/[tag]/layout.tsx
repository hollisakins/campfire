import type { Metadata } from 'next';
import { releaseTitle } from '@/app/releases/gate';
import { notFound } from 'next/navigation';
import { SignInPrompt } from '@/components/sources/SignInPrompt';
import { openCatalog } from '@/lib/server/sources';

export const dynamic = 'force-dynamic';

export async function generateMetadata({ params }: { params: Promise<{ tag: string }> }): Promise<Metadata> {
  return { title: `${await releaseTitle(decodeURIComponent((await params).tag))} snapshot - CAMPFIRE` };
}

/**
 * /snapshots/<tag>: a release's snapshot, the frozen catalog of every
 * program, for signed-in members. The pages below read it through
 * /api/catalog/snapshot/<tag> as the viewer, so each account sees the
 * programs it may read today; never the live catalog.
 */
export default async function SnapshotLayout({
  children, params,
}: {
  children: React.ReactNode;
  params: Promise<{ tag: string }>;
}) {
  const tag = decodeURIComponent((await params).tag);
  const opened = await openCatalog('snapshot', tag);
  if (!opened.ok) {
    if (opened.status === 401) return <SignInPrompt title="Sign in to browse proprietary data" />;
    notFound();
  }
  return children;
}

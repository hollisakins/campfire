import { notFound } from 'next/navigation';
import SpectraPage from '@/app/nirspec/page';
import { ImagingBrowser } from '@/components/sources/ImagingBrowser';
import { releaseReadable, releaseScope } from '@/lib/dr-releases';
import { getReadableRelease } from '@/lib/server/dr-releases';
import { openCatalog } from '@/lib/server/sources';
import { releasePagesViewer } from '../../gate';

export const dynamic = 'force-dynamic';

/**
 * The release's list page: the catalog browser for a spectroscopy release
 * (the live list page's component, reading this address's source), the
 * mosaic table for an imaging one.
 */
export default async function ReleaseBrowsePage({ params }: { params: Promise<{ tag: string }> }) {
  const tag = decodeURIComponent((await params).tag);
  const viewer = await releasePagesViewer();
  if (!viewer) return null; // the layout shows the prompt
  const release = await getReadableRelease(viewer, tag);
  if (!release || !releaseReadable(release.state)) notFound();
  if (releaseScope(release) === 'nircam') return <ImagingBrowser supabase={viewer.supabase} release={release} />;
  const opened = await openCatalog('release', tag);
  if (!opened.ok) notFound();
  return <SpectraPage />;
}

import { notFound, redirect } from 'next/navigation';
import SpectraPage from '@/app/nirspec/page';
import { releaseReadable, releaseScope } from '@/lib/dr-releases';
import { getReadableRelease } from '@/lib/server/dr-releases';
import { openCatalog } from '@/lib/server/sources';
import { releasePagesViewer } from '../../gate';

export const dynamic = 'force-dynamic';

/**
 * The release's browser: the catalog list for a spectroscopy release (the
 * live list page's component, reading this address's source). An imaging
 * release's is its field page, one level down (its own route, so neither
 * browser loads the other's code).
 */
export default async function ReleaseBrowsePage({ params }: { params: Promise<{ tag: string }> }) {
  const tag = decodeURIComponent((await params).tag);
  const viewer = await releasePagesViewer();
  if (!viewer) return null; // the layout shows the prompt
  const release = await getReadableRelease(viewer, tag);
  if (!release || !releaseReadable(release.state)) notFound();
  if (releaseScope(release) === 'imaging') redirect(`/releases/${encodeURIComponent(tag)}/browse/mosaics`);
  const opened = await openCatalog('release', tag);
  if (!opened.ok) notFound();
  return <SpectraPage />;
}

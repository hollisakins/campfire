import { notFound } from 'next/navigation';
import { MapView, type MapSearchParams } from '@/app/map/MapView';
import { openCatalog } from '@/lib/server/sources';
import { releaseSource } from '@/lib/sources/source';
import { releaseDataViewer } from '../../../gate';

export const dynamic = 'force-dynamic';

/**
 * A spectroscopy release's map: the map page, drawing this release's objects
 * and slits over the public imagery. An imaging release has none (the map
 * shows the current tiles, not a release's mosaics).
 */
export default async function ReleaseMapPage({ params, searchParams }: {
  params: Promise<{ tag: string }>;
  searchParams: Promise<MapSearchParams>;
}) {
  const tag = decodeURIComponent((await params).tag);
  if (!(await releaseDataViewer())) return null; // the layout shows the prompt
  const opened = await openCatalog('release', tag);
  if (!opened.ok) notFound();
  const source = releaseSource(tag);
  return <MapView source={source} searchParams={await searchParams} back={{ href: source.base, label: tag }} />;
}

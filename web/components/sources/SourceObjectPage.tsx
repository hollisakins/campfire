import Link from 'next/link';
import { preload } from 'react-dom';
import { notFound } from 'next/navigation';
import { HydrationBoundary } from '@tanstack/react-query';
import { Breadcrumbs } from '@/components/ui/Breadcrumbs';
import { ObjectNavigation } from '@/components/spectra/ObjectNavigation';
import { UnifiedObjectPage } from '@/components/spectra/UnifiedObjectPage';
import { PlotlyPreload } from '@/components/plot/PlotlyPreload';
import { SignInPrompt } from '@/components/sources/SignInPrompt';
import { openCatalog } from '@/lib/server/sources';
import { SourceNotFound } from '@/lib/server/sources/reader';
import type { ObjectPayload } from '@/lib/server/sources/adapter';
import { dehydrateSidecarUrls } from '@/lib/server/spectrum-sidecars';
import { sourceOf, sourceUrl } from '@/lib/sources/source';
import { spectrum1dSources } from '@/lib/spectrum-sidecars';
import { parseSortingFromURL } from '@/lib/utils/url-params';

/** How many member spectra get a 1-D preload hint from the HTML (as on the live page). */
const PRELOAD_1D_MAX = 8;
/** A release carries no photometry (`capabilities.photometry`). */
const NO_PHOTOMETRY = Promise.resolve(null);

/**
 * The object page of a release or snapshot: the live page's client tree
 * (UnifiedObjectPage), rendered from the source's own tables
 * (lib/server/sources). Nothing here reads the live catalog; what the
 * source cannot offer (inspection, comments, lists, photometry) the tree leaves out by
 * the source's capabilities.
 */
export async function SourceObjectPage({
  kind, tag, name, searchParams,
}: {
  kind: 'release' | 'snapshot';
  tag: string;
  name: string;
  searchParams: Record<string, string | string[] | undefined>;
}) {
  const source = sourceOf(kind, tag);
  if (!source) notFound();
  const opened = await openCatalog(kind, tag);
  if (!opened.ok) {
    if (opened.status === 401) return <SignInPrompt title="Sign in to view this object" />;
    notFound();
  }
  let payload: ObjectPayload | null;
  try {
    payload = await opened.catalog.adapter.object(name);
  } catch (err) {
    if (err instanceof SourceNotFound) notFound();
    throw err;
  }
  if (!payload) notFound();
  const { object, sidecars, plottable, downloadable } = payload;

  // The list's filters and sort ride on the address, for the way back and
  // for the previous / next arrows.
  const urlParams = new URLSearchParams();
  urlParams.set('view', 'objects');
  for (const [key, value] of Object.entries(searchParams)) {
    if (value && key !== 'view' && key !== 'tab' && key !== 'grating' && key !== 'spectrum') {
      urlParams.set(key, Array.isArray(value) ? value.join(',') : value);
    }
  }
  const filterStr = urlParams.toString();
  const backHref = `${source.base}?${filterStr}`;
  const { sortColumn, sortDirection } = parseSortingFromURL(urlParams, 'objects');

  const address = { key: source.key, route: (livePath: string) => sourceUrl(source, livePath) };
  for (const fitsPath of plottable.slice(0, PRELOAD_1D_MAX)) {
    const { front, route } = spectrum1dSources(sidecars[fitsPath], fitsPath, address);
    preload(front ?? route, { as: 'fetch', crossOrigin: 'anonymous' });
  }

  return (
    <div className="container mx-auto px-4 py-8">
      {plottable.length > 0 && <PlotlyPreload />}
      <Breadcrumbs
        items={[
          { label: 'CAMPFIRE', href: '/' },
          { label: 'Releases', href: '/releases' },
          { label: tag, href: `/releases/${encodeURIComponent(tag)}` },
          { label: 'Objects', href: backHref },
          { label: object.object_name },
        ]}
        className="mb-3"
      />
      <div className="mb-6 flex items-center justify-between">
        <Link href={backHref} className="flex items-center gap-1 text-sm text-primary hover:text-primary-hover">
          &larr; Back to List
        </Link>
        <ObjectNavigation targetId={object.object_name} sortColumn={sortColumn} sortDirection={sortDirection} filterStr={filterStr} />
      </div>
      <HydrationBoundary state={dehydrateSidecarUrls(new Map(Object.entries(sidecars)), source.key)}>
        <UnifiedObjectPage
          object={object}
          photometry={NO_PHOTOMETRY}
          releaseFiles={{ plottable, downloadable }}
        />
      </HydrationBoundary>
    </div>
  );
}

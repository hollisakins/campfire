import { preload } from 'react-dom';
import { HydrationBoundary } from '@tanstack/react-query';
import { notFound } from 'next/navigation';
import { Metadata } from 'next';
import { SignInPrompt } from '@/components/sources/SignInPrompt';
import { ObjectPageFrame } from '@/components/spectra/ObjectPageFrame';
import { UnifiedObjectPage } from '@/components/spectra/UnifiedObjectPage';
import { PlotlyPreload } from '@/components/plot/PlotlyPreload';
import { loadObjectHeader, loadObjectMetadata, loadObjectPhotometry } from '@/lib/server/objects';
import { dehydrateSidecarUrls, resolveSpectrumSidecars } from '@/lib/server/spectrum-sidecars';
import { spectrum1dSources } from '@/lib/spectrum-sidecars';
import { LIVE_SOURCE } from '@/lib/sources/source';
import { getAssetVersions, assetVersionFor } from '@/lib/asset-version';

interface ObjectDetailPageProps {
  params: Promise<{ id: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}

/**
 * How many member spectra get a 1-D preload hint from the HTML. The
 * comparison plot fetches every visible spectrum regardless; the cap keeps a
 * many-spectra object from queueing its whole set ahead of the page's own
 * scripts.
 */
const PRELOAD_1D_MAX = 8;

export async function generateMetadata({ params }: ObjectDetailPageProps): Promise<Metadata> {
  const { id } = await params;
  const objectId = decodeURIComponent(id);

  // Shares the page body's row lookup (request-memoized) for a signed-in
  // viewer; for everyone else, what a link preview may show anybody. The
  // title alone is the address the visitor already has.
  const metadata = await loadObjectMetadata(objectId);

  if (!metadata) {
    return { title: `${objectId} - CAMPFIRE` };
  }

  const redshiftText = metadata.redshift !== null
    ? `z = ${Number(metadata.redshift).toFixed(4)}`
    : 'z = unknown';

  return {
    title: `${objectId} - CAMPFIRE`,
    description: `${objectId} | ${redshiftText} | ${metadata.field}`,
    openGraph: {
      title: objectId,
      description: `${redshiftText} | ${metadata.field}`,
      images: [{
        // kind + asset version: see /api/og-image and lib/asset-version.ts (#497)
        url: `/api/og-image/${encodeURIComponent(objectId)}?kind=object&v=${assetVersionFor(await getAssetVersions(), metadata.field)}`,
        width: 300,
        height: 300,
        alt: `RGB thumbnail for ${objectId}`,
      }],
    },
    twitter: {
      card: 'summary',
      title: objectId,
      description: `${redshiftText} | ${metadata.field}`,
    },
  };
}

/**
 * The object page (perf T2-E, #510). The HTML is rendered from the header
 * alone — the object row and its member targets/spectra — and carries what
 * the first plotted trace needs: preload hints for the Plotly chunks and for
 * each member spectrum's 1-D payload, plus the resolved sidecar urls seeded
 * into the client query cache. Photometry streams in behind a Suspense
 * boundary; comments, nearby objects and the SED's P(z) fetch when they
 * scroll into view; the 2-D S/N arrays load only for expanded spectrum
 * cards, after their 1-D trace.
 */
export default async function ObjectDetailPage({ params, searchParams }: ObjectDetailPageProps) {
  const { id } = await params;
  const objectId = decodeURIComponent(id);

  const { object, isAuthenticated } = await loadObjectHeader(objectId);

  if (!isAuthenticated) return <SignInPrompt title="Sign in to view this object" />;

  if (!object) {
    notFound();
  }

  // Photometry is not awaited: the promise crosses to the client tree and
  // settles behind a Suspense boundary in UnifiedObjectPage. It never
  // rejects (loadObjectPhotometry answers null on any failure).
  const photometry = object.has_photometry ? loadObjectPhotometry(object.object_id) : Promise.resolve(null);

  // Sidecar urls for every member spectrum: one registry resolution here,
  // seeded into the client cache below, so no /api/spectrum/sidecars round
  // trip stands between hydration and the first 1-D fetch — and the 1-D
  // payloads themselves are preloaded from the HTML, so the browser has
  // them in flight before any script runs. `crossOrigin` matches fetch()'s
  // default mode and credentials (cors, same-origin) so the browser pairs
  // the preload with the client's fetch of the same url; an as=fetch preload
  // without it is a no-cors request nothing matches.
  const allFitsPaths = object.member_targets.flatMap(m => m.spectra.map(s => s.fits_path));
  const sidecars = await resolveSpectrumSidecars(allFitsPaths);
  const preloadPaths = allFitsPaths;
  for (const fitsPath of preloadPaths.slice(0, PRELOAD_1D_MAX)) {
    const { front, route } = spectrum1dSources(sidecars.get(fitsPath), fitsPath);
    preload(front ?? route, { as: 'fetch', crossOrigin: 'anonymous' });
  }

  return (
    <ObjectPageFrame source={LIVE_SOURCE} objectName={object.object_name} searchParams={await searchParams}>
      {preloadPaths.length > 0 && <PlotlyPreload />}

      {/* Header + cutout + sidebar + panel (all client-managed). The
          hydration boundary hands the resolved sidecar urls to every
          spectrum query in the tree. */}
      <HydrationBoundary state={dehydrateSidecarUrls(sidecars)}>
        <UnifiedObjectPage object={object} photometry={photometry} />
      </HydrationBoundary>
    </ObjectPageFrame>
  );
}

import { getFitsglDatasets } from '@/lib/actions/map';
import { mapSource } from '@/lib/server/map-source';
import { CatalogSourceProvider } from '@/lib/sources/client';
import { LIVE_SOURCE } from '@/lib/sources/source';
import { MapPageContent } from './MapPageContent';
import { parseTargetParam } from '@/lib/utils/map-target';

export const dynamic = 'force-dynamic';

interface MapPageProps {
  searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}

export default async function MapPage({ searchParams }: MapPageProps) {
  const params = await searchParams;

  // Parse map-specific query params
  const field = typeof params.field === 'string' ? params.field : undefined;
  const filter = typeof params.filter === 'string' ? params.filter : undefined;
  const ra = typeof params.ra === 'string' ? parseFloat(params.ra) : undefined;
  const dec = typeof params.dec === 'string' ? parseFloat(params.dec) : undefined;
  const zoomRaw = typeof params.z === 'string' ? params.z : typeof params.zoom === 'string' ? params.zoom : undefined;
  // parseFloat (not parseInt): the map writes fractional zoom (e.g. 0.43).
  const zoomParsed = zoomRaw !== undefined ? parseFloat(zoomRaw) : undefined;
  const zoom = zoomParsed !== undefined && Number.isFinite(zoomParsed) ? zoomParsed : undefined;
  const highlight = typeof params.highlight === 'string' ? params.highlight : undefined;
  // The pinned go-to crosshair — its own param, since ra/dec mean the view centre
  // and are rewritten on every pan. Malformed values degrade to no pin.
  const target = parseTargetParam(params.target);

  const initialCenter = ra !== undefined && dec !== undefined ? { ra, dec } : undefined;

  // the catalog drawn over the imagery (null: imagery only), and the datasets
  // the viewer may see (RLS keeps draft-backed ones admin-only)
  const [source, fitsglDatasets] = await Promise.all([mapSource(), getFitsglDatasets()]);

  return (
    <CatalogSourceProvider source={source ?? LIVE_SOURCE}>
      <MapPageContent
        overlays={source !== null}
        fitsglDatasets={fitsglDatasets}
        initialField={field}
        initialFilter={filter}
        initialCenter={initialCenter}
        initialZoom={zoom}
        initialTarget={target}
        highlightObjectId={highlight}
      />
    </CatalogSourceProvider>
  );
}

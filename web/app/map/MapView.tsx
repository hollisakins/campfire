import { getFitsglDatasets } from '@/lib/actions/map';
import { openCatalog } from '@/lib/server/sources';
import { CatalogSourceProvider } from '@/lib/sources/client';
import { LIVE_SOURCE, type CatalogSource } from '@/lib/sources/source';
import { mapFields } from '@/lib/utils/map-fields';
import { parseTargetParam } from '@/lib/utils/map-target';
import { MapPageContent } from './MapPageContent';

export type MapSearchParams = Record<string, string | string[] | undefined>;

/**
 * The map: the public imagery, with `source`'s catalog drawn over it (null:
 * imagery only). `/map` draws the catalog of whoever is looking
 * (`mapSource`); `/releases/<tag>/browse/map` draws that release.
 */
export async function MapView({ source, searchParams: params, back }: {
  source: CatalogSource | null;
  searchParams: MapSearchParams;
  /** Where the map's own way back leads (a release's map has no other). */
  back?: { href: string; label: string };
}) {
  const text = (key: string) => (typeof params[key] === 'string' ? params[key] : undefined);
  // parseFloat (not parseInt): the map writes fractional zoom (e.g. 0.43)
  const number = (key: string) => {
    const n = parseFloat(text(key) ?? '');
    return Number.isFinite(n) ? n : undefined;
  };
  const ra = number('ra'), dec = number('dec');

  // the datasets the viewer may see (RLS keeps draft-backed ones admin-only)
  const fitsglDatasets = await getFitsglDatasets();
  const field = text('field') ?? (source?.kind === 'release' ? await firstField(source.tag!, mapFields(fitsglDatasets)) : undefined);

  return (
    <CatalogSourceProvider source={source ?? LIVE_SOURCE}>
      <MapPageContent
        overlays={source !== null}
        fitsglDatasets={fitsglDatasets}
        initialField={field}
        initialFilter={text('filter')}
        initialCenter={ra !== undefined && dec !== undefined ? { ra, dec } : undefined}
        initialZoom={number('z') ?? number('zoom')}
        // its own parameter: ra/dec mean the view centre and are rewritten on every pan
        initialTarget={parseTargetParam(params.target)}
        highlightObjectId={text('highlight')}
        back={back}
      />
    </CatalogSourceProvider>
  );
}

/** The first field with a map that the release has objects in; the map's own default otherwise. */
async function firstField(tag: string, fields: string[]): Promise<string | undefined> {
  try {
    const opened = await openCatalog('release', tag);
    if (!opened.ok) return undefined;
    const inRelease = new Set((await opened.catalog.reader.summary()).fields);
    return fields.find((f) => inRelease.has(f));
  } catch (err) {
    console.error('map field:', err); // the imagery still shows
    return undefined;
  }
}

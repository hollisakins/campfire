// @vitest-environment node
// Under a release or snapshot source every read hook goes to the source's
// own routes (/api/catalog/<kind>/<tag>/...), never a live route and never
// the live list action; on the live catalog nothing changes.
import React from 'react';
import { renderToString } from 'react-dom/server';
import { beforeEach, describe, expect, it, vi } from 'vitest';

type Options = { queryKey: unknown[]; queryFn?: (ctx: { signal?: AbortSignal }) => Promise<unknown>; enabled?: boolean };
const captured: Options[] = [];
vi.mock('@tanstack/react-query', () => ({
  useQuery: (o: Options) => { captured.push(o); return { data: undefined, isFetching: false, isSuccess: false, isPending: true, status: 'pending', dataUpdatedAt: 0 }; },
  useQueries: ({ queries }: { queries: Options[] }) => queries.map((o) => { captured.push(o); return { data: undefined, isSuccess: false, isPending: true, isError: false, status: 'pending', dataUpdatedAt: 0 }; }),
  useQueryClient: () => ({
    getQueryData: () => undefined, setQueryData: () => {}, prefetchQuery: () => {},
    fetchQuery: (o: Options) => o.queryFn?.({}),
    getQueryCache: () => ({ findAll: () => [] }), removeQueries: () => {},
  }),
  keepPreviousData: (x: unknown) => x,
}));
const getSpectra = vi.fn(async () => ({ spectra: [], total: 0, page: 1, pageSize: 25, totalPages: 0, isComplete: true, isAuthenticated: true }));
vi.mock('@/lib/actions/spectra', () => ({ getSpectra: (...a: unknown[]) => getSpectra(...(a as [])) }));
vi.mock('@/lib/contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'u' }, loading: false }) }));

import { CatalogSourceProvider } from '@/lib/sources/client';
import { LIVE_SOURCE, releaseSource, snapshotSource, type CatalogSource } from '@/lib/sources/source';
import { useSpectraQuery } from './useSpectraQuery';
import { useFilterOptionsQuery } from './useFilterOptionsQuery';
import { useObjectLinesQuery } from './useObjectLinesQuery';
import { useNearbyObjectsQuery } from './useNearbyObjectsQuery';
import { useDatabaseOverviewQuery, useObservationsOverviewQuery, useProgramDetailQuery, useProgramsOverviewQuery } from './useProgramsQuery';
import { useAdjacentObjectsQuery } from './useAdjacentObjectsQuery';
import { useAvailableListsQuery } from './useAvailableListsQuery';
import { useFieldObjectMarkers } from './useFieldObjectMarkers';
import { useFilteredObjectIds } from './useFilteredObjectIds';
import { DEFAULT_FILTERS } from '@/lib/actions/filter-params';
import { useLineFit, useRedshiftFit, useSpectrum1d, useSpectrumJson, useSpectrumSidecarUrls } from './useSpectrumJson';

const FITS = 'nirspec/glass/glass_prism_clear_1_spec.fits';

function Probe() {
  useSpectraQuery({ filters: { programs: ['glass'] }, page: 2, pageSize: 25, sortColumn: 'redshift', sortDirection: 'desc', viewMode: 'objects' });
  useFilterOptionsQuery();
  useObjectLinesQuery([3, 1]);
  useNearbyObjectsQuery({ ra: 1, dec: 2, radiusArcsec: 5, limit: 3 });
  useProgramsOverviewQuery();
  useObservationsOverviewQuery();
  useDatabaseOverviewQuery();
  useProgramDetailQuery('glass');
  useSpectrumSidecarUrls(FITS);
  useSpectrum1d(FITS);
  useSpectrumJson(FITS);
  useRedshiftFit(FITS);
  useLineFit(FITS);
  useAdjacentObjectsQuery('J1', 'sort=ra');
  useAvailableListsQuery();
  useFieldObjectMarkers('a2744');
  useFilteredObjectIds(DEFAULT_FILTERS, true);
  return null;
}

/** Render the hooks under a source, run every enabled query, and return the URLs fetched. */
async function fetched(source: CatalogSource): Promise<string[]> {
  captured.length = 0;
  const urls: string[] = [];
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    urls.push(String(url));
    // "no front": the spectrum hooks then use the source's streaming routes
    return new Response(JSON.stringify({ front: false, has_1d: null, has_zfit: null, has_lines: null }), { status: 200 });
  }));
  renderToString(<CatalogSourceProvider source={source}><Probe /></CatalogSourceProvider>);
  for (const q of captured) {
    if (q.enabled !== false) await q.queryFn?.({});
  }
  return urls;
}

describe('read hooks under a source', () => {
  beforeEach(() => getSpectra.mockClear());

  for (const source of [releaseSource('DR-x'), snapshotSource('DR-x')]) {
    it(`a ${source.kind} reads its own routes only`, async () => {
      const urls = await fetched(source);
      expect(urls.length).toBeGreaterThanOrEqual(12);
      for (const url of urls) expect(url.startsWith(`${source.api}/`), url).toBe(true);
      expect(getSpectra).not.toHaveBeenCalled();
      const paths = new Set(urls.map((u) => u.slice(source.api!.length).split('?')[0]));
      expect(paths).toEqual(new Set([
        '/spectra', '/filter-options', '/objects/lines', '/objects/near', '/objects/adjacent', '/metadata/programs', '/metadata/observations',
        '/metadata/overview', '/metadata/programs/glass', '/spectrum/sidecars', '/spectrum', '/redshift-fit', '/line-fit',
        '/map/markers', '/map/names',
      ]));
      // the list request spells the page, the sort and the view
      const listUrl = new URL(urls.find((u) => u.includes('/spectra?')) as string, 'http://x');
      expect(Object.fromEntries(listUrl.searchParams)).toMatchObject({ view: 'objects', page: '2', pageSize: '25', sort: 'redshift' });
      // the cache key of everything it reads names the source
      for (const q of captured.filter((c) => c.enabled !== false)) expect(JSON.stringify(q.queryKey), JSON.stringify(q.queryKey)).toContain(source.key);
    });

    it(`a ${source.kind} never asks for lists`, async () => {
      await fetched(source);
      const off = captured.filter((q) => q.enabled === false).map((q) => q.queryKey[0]);
      expect(off).toEqual(['availableLists']);
    });
  }

  it('the live catalog reads the live routes and the list action', async () => {
    const urls = await fetched(LIVE_SOURCE);
    for (const url of urls) expect(url.startsWith('/api/catalog/'), url).toBe(false);
    expect(urls).toEqual(expect.arrayContaining(['/api/filter-options', '/api/metadata/programs', '/api/lists/available', '/api/map/markers?field=a2744']));
    expect(getSpectra).toHaveBeenCalledTimes(1);
  });
});

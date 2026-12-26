import { NextRequest, NextResponse } from 'next/server';
import { localizeUrl } from '@/lib/host-aliases';
import { BAD_BOX, parseBox } from '@/lib/map-reads';
import { generateDownloadUrl } from '@/lib/r2';
import { openCatalog, type OpenCatalog } from '@/lib/server/sources';
import {
  filterOptionsOf, observationStatsOf, observationsOf, overviewOf, programsOf, type SidecarKind,
} from '@/lib/server/sources/adapter';
import { BULK_FILE_LIMIT, bulkDownload, publicPoolKey, type FitsRef } from '@/lib/server/sources/bulk';
import { publicFrontUrls } from '@/lib/server/dr-files';
import { exportList } from '@/lib/server/sources/export';
import { SourceNotFound } from '@/lib/server/sources/reader';
import { streamSidecar } from '@/lib/server/sidecar-stream';
import { frontUrlFor } from '@/lib/server/cdn-front';
import { streamObjectRange } from '@/lib/server/object-range';
import { NO_FRONT } from '@/lib/spectrum-sidecars';
import {
  parseFiltersFromURL, parsePaginationFromURL, parseSortingFromURL, parseViewModeFromURL,
} from '@/lib/utils/url-params';
import { rootOf } from '@/lib/catalog-query/legacy';
import { filtersFor } from '@/lib/catalog-query/release-columns';

export const runtime = 'nodejs';

/**
 * GET /api/catalog/<release|snapshot>/<tag>/...
 *
 * The reads of a release or snapshot (lib/sources/source.ts). The paths
 * below mirror the live routes' and answer in the same shapes, so a hook
 * only changes its prefix:
 *
 *   spectra                       the list page (filters, sort, page as the page URL carries them)
 *   export                        the same list, every page, as CSV (a snapshot's is the reader's own)
 *   filter-options                programs, fields, observations (no bands: a release has no photometry)
 *   objects/lines?spectra=        emission-line fits of some spectra
 *   objects/near?ra&dec&radius    nearby objects
 *   objects/adjacent?object_name= the previous and next object in the filtered, sorted list
 *   catalog-query/count           how many rows a filter state selects
 *   shutters?ra&dec&field&fov     the slit overlay of a cutout (a release's own shutters)
 *   map/markers?field=  map/shutters?field=[&box=]  map/names?<filters>  what the map draws (a release only)
 *   spectrum/sidecars?path=       where a spectrum's JSON files are served from
 *   spectrum?path=[&include=1d]   the spectrum JSON itself (when the file host cannot be read directly)
 *   redshift-fit?path=  line-fit?path=
 *   download?path=                the spectrum's FITS (a redirect)
 *   spectrum/fits?path=[&resolve=1] the spectrum's FITS by range, for the cube viewer
 *   download/bundle?path=&path=   several spectra, as links for one zipped download
 *   download/list                 the FITS of the filtered list, likewise
 *   metadata/overview | programs | programs/<slug> | observations
 *
 * Everything is read through the release's own schema
 * (lib/server/sources): never a live table. Responses vary by cookie: a
 * snapshot is scoped to the viewer, and a release's data needs an account:
 * signed out it is a 401 unless the database serves it signed out
 * (`openReader`, `releaseDataReadable`).
 */

const SHORT = { 'Cache-Control': 'private, max-age=60', Vary: 'Cookie' };
const LONG = { 'Cache-Control': 'private, max-age=600', Vary: 'Cookie' };
const SIDECAR_CACHE = 'private, max-age=86400, stale-while-revalidate=3600';
const MAX_LINE_IDS = 50;

function json(body: unknown, headers: Record<string, string> = SHORT, status = 200) {
  return NextResponse.json(body, { status, headers });
}

function fail(status: number, error: string) {
  return NextResponse.json({ error }, { status, headers: { 'Cache-Control': 'private, no-store' } });
}

/** The filters an address carries, less what only the live catalog has: the same reading the page made of them. */
function filtersOf(q: URLSearchParams, view: 'objects' | 'spectra') {
  return filtersFor({ liveFilters: false }, parseFiltersFromURL(q, rootOf(view)), view);
}

async function stream(catalog: OpenCatalog, path: string | null, kind: SidecarKind) {
  if (!path) return fail(400, 'path is required');
  const key = await catalog.adapter.sidecarKey(path, kind);
  if (!key) return fail(404, 'Not found');
  const out = await streamSidecar(key, SIDECAR_CACHE);
  if (out.status === 'ok' && out.response) return out.response;
  return fail(out.status === 'missing' ? 404 : 502, out.status === 'missing' ? 'Not found' : 'Failed to load the file');
}

async function respond(catalog: OpenCatalog, path: string[], request: NextRequest): Promise<Response> {
  const q = request.nextUrl.searchParams;
  const route = path.join('/');
  const { adapter, reader } = catalog;

  switch (route) {
    case 'spectra': {
      const viewMode = parseViewModeFromURL(q);
      const { page, pageSize } = parsePaginationFromURL(q);
      const { sortColumn, sortDirection } = parseSortingFromURL(q, viewMode);
      const result = await adapter.list({
        filters: filtersOf(q, viewMode),
        page, pageSize, sortColumn, sortDirection, viewMode,
        includeCount: q.get('count') !== '0',
      });
      return json(result);
    }
    case 'export': {
      const viewMode = parseViewModeFromURL(q);
      const { sortColumn, sortDirection } = parseSortingFromURL(q, viewMode);
      const out = await exportList(adapter, { filters: filtersOf(q, viewMode), sortColumn, sortDirection, viewMode });
      if ('error' in out) return fail(400, out.error);
      return new Response(out.csv, {
        headers: {
          'Content-Type': 'text/csv; charset=utf-8',
          'Content-Disposition': `attachment; filename="campfire-${catalog.tag}-${catalog.kind === 'snapshot' ? 'proprietary-' : ''}${viewMode}.csv"`,
          'Cache-Control': 'private, no-store',
        },
      });
    }
    case 'filter-options':
      return json(filterOptionsOf(await reader.summary()), LONG);
    case 'objects/lines': {
      const ids = (q.get('spectra') ?? '').split(',').map((s) => Number(s)).filter((n) => Number.isInteger(n) && n > 0);
      if (ids.length === 0 || ids.length > MAX_LINE_IDS) return fail(400, `spectra takes 1 to ${MAX_LINE_IDS} ids`);
      return json(await adapter.lines(ids));
    }
    case 'objects/adjacent': {
      // `id` is the parameter's old name (it always took the name)
      const id = q.get('object_name') || q.get('id');
      if (!id) return fail(400, 'Missing object_name');
      const { sortColumn, sortDirection } = parseSortingFromURL(q, 'objects');
      return json(await adapter.adjacent(id, { filters: filtersOf(q, 'objects'), sortColumn, sortDirection }));
    }
    case 'catalog-query/count': {
      const viewMode = parseViewModeFromURL(q);
      const result = await adapter.list({
        filters: filtersOf(q, viewMode), page: 1, pageSize: 1,
        sortColumn: viewMode === 'spectra' ? 'spectrum_name' : 'object_name', sortDirection: 'asc', viewMode, includeCount: true,
      });
      return json({ total: result.error ? -1 : result.total, view: viewMode });
    }
    case 'objects/near': {
      const [ra, dec, radius] = ['ra', 'dec', 'radius'].map((k) => Number(q.get(k)));
      const limit = Math.min(Math.max(1, Number(q.get('limit') ?? 10) || 10), 50);
      if (![ra, dec, radius].every(Number.isFinite) || radius <= 0 || radius > 600) return fail(400, 'ra, dec and radius (arcsec, at most 600) are required');
      return json({ objects: await adapter.near(ra, dec, radius, limit, q.get('exclude')) });
    }
    case 'shutters': {
      const [ra, dec, fov] = ['ra', 'dec', 'fov'].map((k) => Number(q.get(k) ?? (k === 'fov' ? '5' : NaN)));
      const field = q.get('field');
      if (!field || ![ra, dec, fov].every(Number.isFinite) || fov <= 0 || fov > 60) return fail(400, 'ra, dec, field and fov (arcsec, at most 60) are required');
      return json({ shutters: await adapter.shutters(field, ra, dec, fov) }, LONG);
    }
    case 'map/markers': {
      const field = q.get('field');
      if (!adapter.map) return fail(404, 'Not found');
      if (!field) return fail(400, 'field is required');
      return json({ markers: await adapter.map.markers(field) }, LONG);
    }
    case 'map/names': {
      if (!adapter.map) return fail(404, 'Not found');
      return json(await adapter.map.names(filtersOf(q, 'objects')));
    }
    case 'map/shutters': {
      const field = q.get('field');
      if (!adapter.map) return fail(404, 'Not found');
      if (!field) return fail(400, 'field is required');
      const box = parseBox(q.get('box'));
      if (box === undefined) return fail(400, BAD_BOX);
      return json({ shutters: await adapter.map.shutters(field, box) }, LONG);
    }
    case 'spectrum/sidecars': {
      const p = q.get('path');
      if (!p) return fail(400, 'path is required');
      // a spectrum the source does not hold answers like "no front": the
      // streaming paths then decide, and they answer 404
      return json((await adapter.sidecars(p)) ?? { ...NO_FRONT, has_spectrum: false, has_1d: false, has_zfit: false, has_lines: false }, LONG);
    }
    case 'spectrum':
      return stream(catalog, q.get('path'), q.get('include') === '1d' ? 'spectrum_1d' : 'spectrum');
    case 'redshift-fit':
      return stream(catalog, q.get('path'), 'zfit');
    case 'line-fit':
      return stream(catalog, q.get('path'), 'lines');
    case 'download/list': {
      // the FITS of a filtered list, for one zipped download
      const viewMode = parseViewModeFromURL(q);
      const { sortColumn, sortDirection } = parseSortingFromURL(q, viewMode);
      const listed = await adapter.listFits({ filters: filtersOf(q, viewMode), viewMode, sortColumn, sortDirection }, BULK_FILE_LIMIT);
      if ('error' in listed) return json({ files: null, zipFilename: null, error: listed.error });
      if (listed.total > BULK_FILE_LIMIT) {
        return json({ files: null, zipFilename: null, error: `Too many spectra (${listed.total}); narrow the filters to at most ${BULK_FILE_LIMIT}` });
      }
      return json(await bulkDownload(listed.files, `campfire-${catalog.tag}-spectra.zip`), { 'Cache-Control': 'private, no-store' });
    }
    case 'download/bundle': {
      // several named spectra (an object's), for one zipped download
      const paths = q.getAll('path').slice(0, BULK_FILE_LIMIT);
      const refs: FitsRef[] = [];
      for (const p of paths) {
        const fits = await adapter.fits(p);
        if (fits) refs.push({ path: p, ...fits });
      }
      return json(await bulkDownload(refs, `${q.get('name') ?? catalog.tag}_spectra.zip`.replace(/[^A-Za-z0-9._+-]/g, '_')), { 'Cache-Control': 'private, no-store' });
    }
    case 'spectrum/fits': {
      // the in-browser FITS reader (the cube viewer), as /api/spectrum/fits:
      // `resolve=1` names a front url the page may range-read itself, else
      // this streams the range (the page's fallback when that url fails it).
      // A release file's address is its public download address, which
      // redirects through the download route: read its stored object instead.
      const p = q.get('path');
      if (!p) return fail(400, 'path is required');
      const fits = await adapter.fits(p);
      const key = !fits ? null : 'url' in fits ? publicPoolKey(fits.url) : fits.key;
      if (!fits || !key) return fail(404, 'Not found');
      if (q.get('resolve') === '1') {
        const url = 'url' in fits ? (await publicFrontUrls([key])).get(key) ?? null : await frontUrlFor(key);
        return json({ url }, LONG);
      }
      return streamObjectRange(key, request.headers.get('range'), LONG['Cache-Control']);
    }
    case 'download': {
      const p = q.get('path');
      if (!p) return fail(400, 'path is required');
      const fits = await adapter.fits(p);
      if (!fits) return fail(404, 'Not found');
      // a release's public address is on the download host: a visitor on an
      // alias hostname is sent to that host's alias
      const url = 'url' in fits ? localizeUrl(fits.url, request.headers.get('host')) : await generateDownloadUrl(fits.key, 3600);
      return NextResponse.redirect(url, { status: 302, headers: { 'Cache-Control': 'private, no-store' } });
    }
    case 'metadata/overview':
      return json({ overview: overviewOf(await reader.summary()), isAuthenticated: true }, LONG);
    case 'metadata/programs':
      return json({ programs: programsOf(await reader.summary()), isAuthenticated: true }, LONG);
    case 'metadata/observations':
      return json({ observations: observationsOf(await reader.summary()), isAuthenticated: true }, LONG);
    default:
      break;
  }
  if (path.length === 3 && path[0] === 'metadata' && path[1] === 'programs') {
    const summary = await reader.summary();
    const program = programsOf(summary).find((p) => p.program_slug === path[2]) ?? null;
    if (!program) return json({ program: null, observations: [], error: 'Program not found', isAuthenticated: true });
    return json({ program, observations: observationStatsOf(summary, program.program_slug), isAuthenticated: true }, LONG);
  }
  return fail(404, 'Not found');
}

export async function GET(
  request: NextRequest,
  ctx: { params: Promise<{ kind: string; tag: string; path: string[] }> },
) {
  const { kind, tag, path } = await ctx.params;
  try {
    const opened = await openCatalog(kind, tag);
    if (!opened.ok) return fail(opened.status, opened.status === 401 ? 'Unauthorized' : 'Not found');
    return await respond(opened.catalog, path, request);
  } catch (err) {
    if (err instanceof SourceNotFound) return fail(404, 'Not found');
    console.error(`catalog ${kind}/${tag}/${path.join('/')} error:`, err);
    return fail(500, 'Failed to read the catalog');
  }
}

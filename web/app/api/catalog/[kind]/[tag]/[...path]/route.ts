import { NextRequest, NextResponse } from 'next/server';
import { generateDownloadUrl } from '@/lib/r2';
import { openCatalog, type OpenCatalog } from '@/lib/server/sources';
import {
  filterOptionsOf, observationStatsOf, observationsOf, overviewOf, programsOf, type SidecarKind,
} from '@/lib/server/sources/adapter';
import { exportList } from '@/lib/server/sources/export';
import { SourceNotFound } from '@/lib/server/sources/reader';
import { streamSidecar } from '@/lib/server/sidecar-stream';
import { NO_FRONT } from '@/lib/spectrum-sidecars';
import {
  parseFiltersFromURL, parsePaginationFromURL, parseSortingFromURL, parseViewModeFromURL,
} from '@/lib/utils/url-params';
import { rootOf } from '@/lib/catalog-query/legacy';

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
 *   filter-options                programs, fields, observations, bands
 *   objects/lines?spectra=        emission-line fits of some spectra
 *   objects/near?ra&dec&radius    nearby objects
 *   shutters?ra&dec&field&fov     the slit overlay of a cutout (a release's own shutters)
 *   spectrum/sidecars?path=       where a spectrum's JSON files are served from
 *   spectrum?path=[&include=1d]   the spectrum JSON itself (when the file host cannot be read directly)
 *   redshift-fit?path=  line-fit?path=
 *   download?path=                the spectrum's FITS (a redirect)
 *   metadata/overview | programs | programs/<slug> | observations
 *
 * Everything is read through the release's own schema
 * (lib/server/sources): never a live table. Responses vary by cookie: a
 * snapshot is scoped to the viewer, and whether a release is readable signed
 * out follows NEXT_PUBLIC_DR_PAGES.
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
        filters: parseFiltersFromURL(q, rootOf(viewMode)),
        page, pageSize, sortColumn, sortDirection, viewMode,
        includeCount: q.get('count') !== '0',
      });
      return json(result);
    }
    case 'export': {
      const viewMode = parseViewModeFromURL(q);
      const { sortColumn, sortDirection } = parseSortingFromURL(q, viewMode);
      const out = await exportList(adapter, { filters: parseFiltersFromURL(q, rootOf(viewMode)), sortColumn, sortDirection, viewMode });
      if ('error' in out) return fail(400, out.error);
      return new Response(out.csv, {
        headers: {
          'Content-Type': 'text/csv; charset=utf-8',
          'Content-Disposition': `attachment; filename="campfire-${catalog.tag}-${catalog.kind === 'snapshot' ? 'snapshot-' : ''}${viewMode}.csv"`,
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
    case 'download': {
      const p = q.get('path');
      if (!p) return fail(400, 'path is required');
      const fits = await adapter.fits(p);
      if (!fits) return fail(404, 'Not found');
      const url = 'url' in fits ? fits.url : await generateDownloadUrl(fits.key, 3600);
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
    const program = programsOf(summary).find((p) => p.slug === path[2]) ?? null;
    if (!program) return json({ program: null, observations: [], error: 'Program not found', isAuthenticated: true });
    return json({ program, observations: observationStatsOf(summary, program.slug), isAuthenticated: true }, LONG);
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

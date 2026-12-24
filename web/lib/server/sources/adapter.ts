import 'server-only';

import type { FilterOptions } from '@/lib/actions/filter-params';
import type { PaginatedSpectraResult } from '@/lib/actions/spectra';
import { measurementSort, type SortColumn, type SortDirection, type ViewMode } from '@/lib/actions/spectra-types';
import type { FilterOptionsResult } from '@/app/api/filter-options/route';
import type { ObjectLinesResponse } from '@/app/api/objects/lines/route';
import type { NearbyObject } from '@/app/api/objects/near/route';
import type { MapObjectMarker, Shutter, SkyBbox } from '@/lib/actions/map';
import type { MapNamesResponse } from '@/lib/map-reads';
import type {
  DatabaseOverview, ObservationOverview, ObservationStat, ProgramOverview,
} from '@/lib/server/programs';
import { isAnd, isExists, isOr, isPredicate, type TreeNode } from '@/lib/catalog-query/tree';
import type { SpectrumSidecarUrls } from '@/lib/spectrum-sidecars';
import type { ObjectHeader, Pointing, SpectrumTarget } from '@/lib/types';
import type { Row, SchemaReader, SourceSummary } from './reader';
import type { FitsRef } from './bulk';

/**
 * One adapter per data-model version: it reads a release's (or snapshot's)
 * own tables through a SchemaReader and answers in the shapes the portal's
 * components already take from the live catalog. A new data-model version
 * is a new adapter, and the pages do not change.
 */

export interface ListArgs {
  filters: Partial<FilterOptions> | undefined;
  page: number;
  pageSize: number;
  sortColumn: SortColumn;
  sortDirection: SortDirection;
  viewMode: ViewMode;
  includeCount: boolean;
}

/** Which sidecar of a spectrum a streaming fallback asks for. */
export type SidecarKind = 'spectrum' | 'spectrum_1d' | 'zfit' | 'lines';

/**
 * What the object page renders from. A release (and its proprietary data)
 * carries no photometry: the header's photometry fields are empty and the
 * page offers none (`capabilities.photometry`).
 */
export interface ObjectPayload {
  object: ObjectHeader;
  /** fits_path -> where its sidecars are served from. */
  sidecars: Record<string, SpectrumSidecarUrls>;
  /** fits_paths with a plot payload, and with the FITS itself. */
  plottable: string[];
  downloadable: string[];
  /** fits_path -> a link to the FITS, where the source has a public one. */
  downloads: Record<string, string>;
}

/** The photometry fields of an object header from a source without photometry. */
export const NO_PHOTOMETRY_HEADER: Pick<ObjectHeader, 'photo_z' | 'photo_z_err_lo' | 'photo_z_err_hi' | 'has_photometry'> = {
  photo_z: null, photo_z_err_lo: null, photo_z_err_hi: null, has_photometry: false,
};

export interface CatalogAdapter {
  list(args: ListArgs): Promise<PaginatedSpectraResult>;
  filterOptions(): Promise<FilterOptionsResult>;
  object(name: string): Promise<ObjectPayload | null>;
  sidecars(fitsPath: string): Promise<SpectrumSidecarUrls | null>;
  /** The storage key the streaming fallback serves for one sidecar, or null. */
  sidecarKey(fitsPath: string, kind: SidecarKind): Promise<string | null>;
  /** The FITS of a spectrum: its public address, or the storage key of its archived copy. */
  fits(fitsPath: string): Promise<{ url: string } | { key: string } | null>;
  lines(spectrumIds: number[]): Promise<ObjectLinesResponse>;
  /** The FITS of every spectrum a filtered list selects (objects view: of its objects), up to `limit` spectra. */
  listFits(args: Pick<ListArgs, 'filters' | 'viewMode' | 'sortColumn' | 'sortDirection'>, limit: number): Promise<{ files: FitsRef[]; total: number } | { error: string }>;
  /** The FITS file names of each object's spectra, sorted, by the object's key. */
  spectrumFileNames(objectIds: number[]): Promise<Map<number, string[]>>;
  /** The object before and after `name` in the filtered, sorted objects list. */
  adjacent(name: string, args: Pick<ListArgs, 'filters' | 'sortColumn' | 'sortDirection'>): Promise<{ prev: string | null; next: string | null; currentIndex: number; total: number }>;
  /** The apertures within `radiusArcsec` of a position (the cutout's slit overlay). */
  shutters(field: string, ra: number, dec: number, radiusArcsec: number): Promise<Shutter[]>;
  near(ra: number, dec: number, radiusArcsec: number, limit: number, exclude: string | null): Promise<NearbyObject[]>;
  /** What the map draws over a field's imagery. Absent on a snapshot: the map draws the live catalog or a release. */
  map?: MapReads;
}

export interface MapReads {
  markers(field: string): Promise<MapObjectMarker[]>;
  /** The names of the objects a filter state selects. */
  names(filters: FilterOptions): Promise<MapNamesResponse>;
  /** The apertures in an RA/Dec box (null: the whole field). */
  shutters(field: string, box: SkyBbox | null): Promise<Shutter[]>;
}

export const MAX_PAGE_SIZE = 500;
const IN_CHUNK = 400;

/** Rows of `table` whose `col` is one of `values` (chunked under the compiler's array cap). */
export async function rowsIn<T = Row>(
  reader: SchemaReader, table: string, col: string, values: (string | number)[], extra: TreeNode[] = [],
): Promise<T[]> {
  const unique = [...new Set(values)];
  const out: T[] = [];
  for (let i = 0; i < unique.length; i += IN_CHUNK) {
    const node: TreeNode = { col, op: 'in', v: unique.slice(i, i + IN_CHUNK) };
    out.push(...(await reader.all<T>(table, extra.length ? { and: [node, ...extra] } : node)));
  }
  return out;
}

/** `%text%` for ILIKE, with the pattern characters of `text` escaped. */
export function containsPattern(text: string): string {
  return `%${text.replace(/[\\%_]/g, (c) => `\\${c}`)}%`;
}

/** Angular separation in degrees (Haversine). */
export function separationDeg(ra1: number, dec1: number, ra2: number, dec2: number): number {
  const rad = Math.PI / 180;
  const a = Math.sin(((dec2 - dec1) * rad) / 2) ** 2
    + Math.cos(dec1 * rad) * Math.cos(dec2 * rad) * Math.sin(((ra2 - ra1) * rad) / 2) ** 2;
  return (2 * Math.asin(Math.min(1, Math.sqrt(a)))) / rad;
}

export function num(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
}
export function str(v: unknown): string | null {
  return typeof v === 'string' ? v : null;
}
export function strings(v: unknown): string[] {
  return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [];
}

/** The lines whose measurements the table shows: the filtered one and the shown ones. (A release has no bands.) */
export function measurementsWanted(filters: Partial<FilterOptions>): { lines: string[] } {
  const uniq = (values: (string | null | undefined)[]) => [...new Set(values.map((v) => v?.trim()).filter((v): v is string => !!v))];
  return { lines: uniq([filters.line, ...(filters.show_lines ?? [])]) };
}

type LineCell = { snr: number | null; flux: number | null };

/**
 * The line columns of one list row, as the live list RPCs give them: each
 * shown line's S/N and flux (the best of the row's spectra), and the
 * filtered line's on its own.
 */
export function measurementColumns(
  filters: Partial<FilterOptions>,
  lines: Map<string, LineCell>,
): Pick<SpectrumTarget, 'line_snr' | 'line_columns'> {
  const wanted = measurementsWanted(filters);
  const line = filters.line?.trim();
  return {
    line_snr: line ? lines.get(line)?.snr ?? null : null,
    line_columns: wanted.lines.length ? Object.fromEntries(wanted.lines.map((l) => [l, lines.get(l) ?? { snr: null, flux: null }])) : null,
  };
}

/**
 * The refusal of a filter or sort on photometry: a release carries none. The
 * page offers no such control (`capabilities.photometry`); this answers an
 * address that names one anyway.
 */
export const NO_PHOTOMETRY = 'A release has no photometry.';

/**
 * The source's sort for a line column (`line_snr:<line>`, or `line_snr` with
 * the filtered line): the row's best S/N in that line. Null for any other
 * column, a band's among them (a release has none).
 */
export function lineSort(sortColumn: string, filteredLine: string | null | undefined): string | null {
  const m = measurementSort(sortColumn);
  const key = m ? (m.kind === 'line_snr' ? m.key : null) : sortColumn === 'line_snr' ? filteredLine?.trim() || null : null;
  return key && /^[A-Za-z0-9_.+-]{1,60}$/.test(key) ? `max:lines.snr:line=${key}` : null;
}

const PHOTOMETRY_TABLES =new Set(['photometry', 'catalog_matches']);
const PHOTOMETRY_COLUMNS = new Set(['photo_z', 'photo_z_err_lo', 'photo_z_err_hi', 'has_photometry']);

/** Whether a filter tree (in the live vocabulary) asks for photometry: a band, a match, Photo-z, Has photometry. */
export function asksForPhotometry(node: TreeNode | null | undefined): boolean {
  if (!node) return false;
  if (isAnd(node)) return node.and.some(asksForPhotometry);
  if (isOr(node)) return node.or.some(asksForPhotometry);
  if (isExists(node)) return PHOTOMETRY_TABLES.has(node.exists as string) || (node.where ?? []).some(asksForPhotometry);
  if (isPredicate(node)) {
    const col = node.col.includes('.') ? node.col.slice(node.col.indexOf('.') + 1) : node.col;
    return PHOTOMETRY_COLUMNS.has(col);
  }
  return false;
}

/** The best (highest S/N) measurement of each line among some line rows. */
export function bestLines(rows: Row[]): Map<string, LineCell> {
  const out = new Map<string, LineCell>();
  for (const l of rows) {
    const name = String(l.line);
    const snr = num(l.snr);
    const have = out.get(name);
    if (!have || (snr ?? -Infinity) > (have.snr ?? -Infinity)) out.set(name, { snr, flux: num(l.flux) });
  }
  return out;
}

/** An empty page carrying a message the table shows. */
export function listError(args: ListArgs, message: string): PaginatedSpectraResult {
  return {
    spectra: [], total: 0, page: args.page, pageSize: args.pageSize, totalPages: 0,
    isComplete: true, error: message, isAuthenticated: true,
  };
}

// ---------------------------------------------------------------------------
// The program and observation pages, from the source's summary. The summary
// has one shape for every data model (release_summary / snapshot_summary).
// ---------------------------------------------------------------------------

function intOr0(v: unknown): number {
  const n = Number(v);
  return Number.isFinite(n) ? n : 0;
}

export function programsOf(summary: SourceSummary): ProgramOverview[] {
  return summary.programs.map((p) => ({
    program_slug: p.slug,
    program_name: str(p.program_name),
    pi_name: str(p.pi_name),
    description: str(p.description),
    is_public: typeof p.is_public === 'boolean' ? p.is_public : true,
    cycle: num(p.cycle),
    target_count: intOr0(p.target_count),
    gratings: strings(p.gratings),
    fields: strings(p.fields),
    observations: strings(p.observations),
    jwst_pids: Array.isArray(p.jwst_program_ids) ? p.jwst_program_ids.map(Number).filter(Number.isFinite) : [],
    n_observations: intOr0(p.n_observations),
    last_reduced_at: str(p.last_reduced_at),
  }));
}

const NO_DEPLOYMENT = {
  deployed_at: null, deployed_by_username: null, deployed_by_full_name: null,
  n_patches_since_full: 0, last_patch_at: null,
};

/**
 * A pointing as the pages take it. A snapshot's is the live record, as it is.
 * A release's is a row of its `pointings` table (spectroscopy/1): its own
 * column names, and the quadrant outlines as 32 numbers in a row.
 */
function pointingOf(row: unknown): Pointing {
  const r = row as Record<string, unknown>;
  if (!('pointing_id' in r)) return row as Pointing;
  const flat = Array.isArray(r.footprint) ? r.footprint.map(Number) : [];
  const footprint = flat.length === 32 && flat.every(Number.isFinite)
    ? [0, 1, 2, 3].map((q) => [0, 1, 2, 3].map((c) => [flat[q * 8 + c * 2], flat[q * 8 + c * 2 + 1]]))
    : [];
  const visits = strings(r.visit_ids);
  return {
    msametid: Number(r.msa_metadata_id),
    msametfl: str(r.msa_metadata_file) ?? '',
    ...(visits.length ? { visit_ids: visits } : {}),
    ra_center: Number(r.ra),
    dec_center: Number(r.dec),
    pa_aper: Number(r.position_angle),
    gratings: strings(r.gratings),
    filters: strings(r.filters),
    jwst_program: Number(r.jwst_program_id),
    jwst_obs_ids: strings(r.jwst_observation_ids),
    n_exposures: intOr0(r.n_exposures),
    n_dithers: intOr0(r.n_dithers),
    exptime_total: Number(r.exposure_time),
    date_obs_start: str(r.date_obs_start) ?? '',
    date_obs_end: str(r.date_obs_end) ?? '',
    footprint,
  };
}

export function observationsOf(summary: SourceSummary): ObservationOverview[] {
  const programs = new Map(programsOf(summary).map((p) => [p.program_slug, p]));
  return summary.observations.map((o) => {
    // a release from before the pointings table has only their number
    const pointings = Array.isArray(o.pointings) ? o.pointings.map(pointingOf) : null;
    return {
      observation: o.observation,
      program_slug: o.program_slug,
      program_name: programs.get(o.program_slug)?.program_name ?? null,
      field: str(o.field) ?? '',
      cycle: programs.get(o.program_slug)?.cycle ?? null,
      gratings: strings(o.gratings),
      pointing_count: pointings?.length ?? intOr0(o.n_pointings),
      pointings,
      target_count: intOr0(o.target_count),
      spectrum_count: intOr0(o.spectrum_count),
      total_size_bytes: intOr0(o.total_size_bytes),
      crds_context: str(o.crds_context),
      cfpipe_version: str(o.cfpipe_version),
      cal_version: str(o.cal_version),
      reduced_at: str(o.reduced_at),
      ...NO_DEPLOYMENT,
    };
  });
}

export function observationStatsOf(summary: SourceSummary, programSlug: string): ObservationStat[] {
  return observationsOf(summary)
    .filter((o) => o.program_slug === programSlug)
    .map((o) => ({
      observation: o.observation, program_slug: o.program_slug, program_name: o.program_name ?? o.program_slug,
      field: o.field, target_count: o.target_count, spectrum_count: o.spectrum_count,
      total_size_bytes: o.total_size_bytes, pointings: o.pointings,
      crds_context: o.crds_context, cfpipe_version: o.cfpipe_version, cal_version: o.cal_version,
      reduced_at: o.reduced_at, ...NO_DEPLOYMENT,
    }));
}

export function overviewOf(summary: SourceSummary): DatabaseOverview {
  const t = summary.totals;
  return {
    n_programs: intOr0(t.n_programs),
    n_observations: intOr0(t.n_observations),
    n_pointings: observationsOf(summary).reduce((n, o) => n + o.pointing_count, 0),
    n_targets: intOr0(t.n_targets),
    n_spectra: intOr0(t.n_spectra),
    total_size_bytes: intOr0(t.total_size_bytes),
    latest_deployed_at: null,
    latest_cfpipe_version: str(t.latest_cfpipe_version),
  };
}

/** The filter menus: programs, fields and observations of the source (no bands: a release has no photometry). */
export function filterOptionsOf(summary: SourceSummary): FilterOptionsResult {
  return {
    programs: programsOf(summary).map((p) => ({
      program_slug: p.program_slug, program_name: p.program_name ?? p.program_slug, pi_name: p.pi_name, description: p.description,
      is_public: p.is_public, cycle: p.cycle, jwst_pids: p.jwst_pids, created_at: '',
    })),
    fields: [...summary.fields].sort(),
    observations: summary.observations.map((o) => o.observation).sort(),
    photometry_bands: [],
  };
}

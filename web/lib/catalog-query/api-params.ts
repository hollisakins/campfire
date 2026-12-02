/**
 * The v1 list endpoints' filter query parameters (`fields=`, `gratings=`,
 * `line=`, `photo_z_min=`, ...) as predicate-tree nodes, so the REST API
 * selects through the same tree as the portal (lib/server/catalog-query.ts).
 * Each parameter keeps the meaning it had as an RPC parameter: the nodes are
 * the pills' tree forms (legacyNodes), which check_catalog_query.sql proves
 * at parity with those parameters. `q=` is ANDed with them.
 */
import { DEFAULT_FILTERS, type FilterMode, type FilterOptions } from '@/lib/actions/filter-params';
import { aggregateForm, legacyNodes } from './legacy';
import { isGroup, type TreeNode, type TreeRoot } from './tree';

function csv(value: string | null): string[] {
  return (value ?? '').split(',').map((s) => s.trim()).filter(Boolean);
}

function ints(value: string | null): number[] {
  return csv(value).map((s) => parseInt(s, 10)).filter(Number.isFinite);
}

/** A number parameter; absent, empty or not a number is no bound (as the RPC parameters read them). */
function num(sp: URLSearchParams, key: string): number | null {
  const raw = sp.get(key);
  if (raw === null || raw.trim() === '') return null;
  const v = parseFloat(raw);
  return Number.isFinite(v) ? v : null;
}

function bool(sp: URLSearchParams, key: string): boolean | null {
  const raw = sp.get(key);
  return raw ? raw.toLowerCase() === 'true' : null;
}

function mode(raw: string | null): FilterMode {
  return raw === 'all' || raw === 'none' ? raw : 'any';
}

function between(col: string, lo: number | null, hi: number | null): TreeNode | null {
  if (lo === null && hi === null) return null;
  if (hi === null) return { col, op: 'gte', v: lo };
  if (lo === null) return { col, op: 'lte', v: hi };
  return { col, op: 'between', v: [lo, hi] };
}

/**
 * The DQ flag parameters of the spectra list: `dq_flags_include_all`, else
 * `dq_flags_exclude`, else `dq_flags_include_any` (or bare `dq_flags`), each
 * a bitmask.
 */
function dqNode(sp: URLSearchParams): TreeNode | null {
  const mask = (key: string) => {
    const raw = sp.get(key);
    if (!raw) return null;
    const v = parseInt(raw, 10);
    return Number.isFinite(v) ? v : null;
  };
  const all = mask('dq_flags_include_all');
  if (all !== null) return { col: 'dq_flags', op: 'allbits', v: all };
  const none = mask('dq_flags_exclude');
  if (none !== null) return { col: 'dq_flags', op: 'nobits', v: none };
  const any = mask('dq_flags_include_any') ?? mask('dq_flags');
  return any !== null ? { col: 'dq_flags', op: 'anybits', v: any } : null;
}

/**
 * The filter query parameters of a v1 list request as tree nodes against
 * `root`. `programs` is what the caller already intersected with the key's
 * programs, `listIds` the visible lists the `lists=` slugs resolved to; an
 * empty array of either selects nothing more, as the RPC parameter did.
 */
export function apiFilterNodes(
  sp: URLSearchParams,
  root: TreeRoot,
  resolved: { programs: string[] | null; listIds: number[] | null },
): TreeNode[] {
  const ra = num(sp, 'ra'), dec = num(sp, 'dec'), radius = num(sp, 'radius');
  const filters: Partial<FilterOptions> = {
    ...DEFAULT_FILTERS,
    programs: resolved.programs ?? [],
    fields: csv(sp.get('fields')),
    gratings: csv(sp.get('gratings')),
    gratings_mode: mode(sp.get('gratings_mode')),
    observations: csv(sp.get('observations')),
    redshift_quality: ints(sp.get('redshift_quality')),
    redshift_min: num(sp, 'redshift_min'),
    redshift_max: num(sp, 'redshift_max'),
    max_snr_min: num(sp, 'max_snr_min'),
    max_snr_max: num(sp, 'max_snr_max'),
    max_exposure_time_min: num(sp, 'max_exposure_time_min'),
    max_exposure_time_max: num(sp, 'max_exposure_time_max'),
    list_ids: resolved.listIds ?? [],
    list_ids_mode: mode(sp.get('list_ids_mode')),
    inspected_only: bool(sp, 'inspected_only'),
    needs_review: bool(sp, 'needs_review'),
    has_photometry: bool(sp, 'has_photometry'),
    coordinate_search: ra !== null && dec !== null && radius !== null
      ? { ra, dec, radius, radius_unit: 'arcsec' }
      : null,
    line: sp.get('line')?.trim() || null,
    line_snr_min: num(sp, 'line_snr_min'),
    line_snr_max: num(sp, 'line_snr_max'),
    line_include_stale: sp.get('line_include_stale') === 'true',
    band: sp.get('band')?.trim() || null,
    band_mag_min: num(sp, 'band_mag_min'),
    band_mag_max: num(sp, 'band_mag_max'),
    band_snr_min: num(sp, 'band_snr_min'),
    band_snr_max: num(sp, 'band_snr_max'),
  };
  // the line / band parameters bound the object's aggregates, as before
  const nodes = legacyNodes(filters, root).flatMap(aggregateForm);
  if (root === 'objects') {
    // the objects list's own parameter (the portal has no photo-z pill)
    const photoZ = between('photo_z', num(sp, 'photo_z_min'), num(sp, 'photo_z_max'));
    if (photoZ) nodes.push(photoZ);
  } else {
    // the spectra list takes the DQ flags as bitmasks, not the pill's flag list
    const dq = dqNode(sp);
    if (dq) nodes.push(dq);
  }
  return nodes;
}

/**
 * The tree a v1 list request selects with: its filter parameters' nodes
 * ANDed with `q=`. Null when neither selects anything (the list RPC then
 * lists everything in scope). A `q=` sent alone goes through unchanged.
 */
export function apiFilterTree(
  sp: URLSearchParams,
  root: TreeRoot,
  q: Record<string, unknown> | null,
  resolved: { programs: string[] | null; listIds: number[] | null },
): { tree: Record<string, unknown> | null; error?: string } {
  const nodes = apiFilterNodes(sp, root, resolved);
  if (nodes.length === 0) return { tree: q };
  if (!q) return { tree: { v: 1, and: nodes } };
  // a group carries the tree version at its root only
  const { v, ...inner } = q;
  if (v !== undefined && v !== 1 && isGroup(inner as unknown as TreeNode)) {
    return { tree: null, error: `unknown tree version ${JSON.stringify(v)}` };
  }
  return { tree: { v: 1, and: [...nodes, isGroup(inner as unknown as TreeNode) ? inner : q] } };
}

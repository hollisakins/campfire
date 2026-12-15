/**
 * The parameters a catalog RPC takes besides the rows' ids (see
 * lib/server/catalog-query.ts, the one selection path): what the predicate
 * tree does not express. No filter parameter is ever built here.
 */
import type { FilterOptions } from '@/lib/actions/filter-params';
import { isFilterableLine } from '@/lib/linelist';
import { distanceReferenceOf, measurementColumnParams } from './legacy';
import type { TreeRoot } from './tree';

/** The parameters every catalog RPC takes that the tree does not carry. */
export interface SelectionParams {
  p_program_slugs: string[];
  p_search: string | null;
  p_comment_search: string | null;
  p_comment_search_scope: string | null;
  p_comment_user_id: string | null;
}

/** The access scope and the searches of a filter state. */
export function selectionParams(
  filters: Partial<FilterOptions> | undefined,
  programSlugs: string[],
  userId: string | null,
): SelectionParams {
  const text = filters?.search?.trim() || null;
  const scope = filters?.search_scope ?? 'target_name';
  const comments = scope === 'my_comments' || scope === 'all_comments';
  return {
    p_program_slugs: programSlugs,
    p_search: comments ? null : text,
    p_comment_search: comments ? text : null,
    p_comment_search_scope: comments ? (scope === 'my_comments' ? 'just_me' : 'everyone') : null,
    p_comment_user_id: comments ? userId : null,
  };
}

/**
 * The display knobs of a filter state: the line / band pill's scalar column
 * (`line_snr`, `band_mag`, `band_snr` and their sorts), the shown lines' and
 * bands' column maps, and the position the `distance` column measures from.
 *
 * None of them may narrow what the tree selected. The list RPCs take them
 * with `p_measurements_display_only`; for the others the pill's line / band
 * window re-applies a condition the tree already ANDs at its top level (the
 * pills are top-level nodes, see `filterNodes`), and the radius is the whole
 * sky.
 */
export function displayParams(filters: Partial<FilterOptions> | undefined, root: TreeRoot): Record<string, unknown> {
  const line = filters?.line?.trim() || null;
  const band = filters?.band?.trim() || null;
  const reference = distanceReferenceOf(filters, root);
  return {
    ...(line && isFilterableLine(line) ? {
      p_line: line,
      p_line_snr_min: filters?.line_snr_min ?? null,
      p_line_snr_max: filters?.line_snr_max ?? null,
      p_line_include_stale: filters?.line_include_stale ?? false,
    } : {}),
    ...(band ? {
      p_band: band,
      p_band_mag_min: filters?.band_mag_min ?? null,
      p_band_mag_max: filters?.band_mag_max ?? null,
      p_band_snr_min: filters?.band_snr_min ?? null,
      p_band_snr_max: filters?.band_snr_max ?? null,
    } : {}),
    ...(reference ? { p_coord_ra: reference.ra, p_coord_dec: reference.dec, p_radius_degrees: 180 } : {}),
    ...measurementColumnParams(filters, root),
  };
}

const PILL_LINE = ['p_line', 'p_line_snr_min', 'p_line_snr_max', 'p_line_include_stale'];
const PILL_BAND = ['p_band', 'p_band_mag_min', 'p_band_mag_max', 'p_band_snr_min', 'p_band_snr_max'];
const SORT_KEYS: Record<string, string[]> = {
  line_snr: PILL_LINE,
  band_mag: PILL_BAND,
  band_snr: PILL_BAND,
};
// always sent: with a reference position the RPCs turn the default order
// into distance, as the table does
const REFERENCE = ['p_coord_ra', 'p_coord_dec', 'p_radius_degrees'];

/**
 * The display knobs a consumer that shows no measurement column needs for
 * its order alone (the inspection queue, prev / next): the reference
 * position and the ones `sortColumn` reads, nothing else. Sending the line /
 * band window otherwise only makes the RPC re-run a filter the ids already
 * applied.
 */
export function sortParams(filters: Partial<FilterOptions> | undefined, root: TreeRoot, sortColumn: string): Record<string, unknown> {
  const prefix = /^(line_snr|band_mag|band_snr):/.exec(sortColumn)?.[1];
  const keys = [...REFERENCE, ...(prefix === 'line_snr' ? ['p_line_columns', 'p_line_include_stale']
    : prefix ? ['p_band_columns']
    : SORT_KEYS[sortColumn] ?? [])];
  return Object.fromEntries(Object.entries(displayParams(filters, root)).filter(([k]) => keys.includes(k)));
}

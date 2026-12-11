/**
 * The portal's filter state. Every consumer selects its rows from it through
 * one path, the predicate tree of the whole state (lib/server/catalog-query.ts),
 * so a new filter needs only a tree form (lib/catalog-query/legacy.ts).
 */

import type { CoordinateSearchValue } from '@/components/ui/CoordinateSearchChip';
import type { TreeNode } from '@/lib/catalog-query/tree';

// Canonical filter mode type for any/all/none filtering
export type FilterMode = 'any' | 'all' | 'none';

// Search scope type for the search bar
export type SearchScope = 'target_name' | 'my_comments' | 'all_comments';

/**
 * Canonical filter options type used across the entire app.
 * All fields are required with sensible defaults (see DEFAULT_FILTERS).
 * Consumers that accept partial filters should use Partial<FilterOptions>.
 */
export interface FilterOptions {
  programs: string[];
  fields: string[];
  gratings: string[];
  observations: string[];
  redshift_quality: number[];
  coordinate_search: CoordinateSearchValue | null;
  redshift_min: number | null;
  redshift_max: number | null;
  max_snr_min: number | null;
  max_snr_max: number | null;
  max_exposure_time_min: number | null;
  max_exposure_time_max: number | null;
  /** Emission-line filter: catalog line name (a doublet total such as
   *  CIII1908, or a stand-alone line — see lib/linelist.ts) or null. The S/N
   *  bounds and the stale toggle apply only while a line is set. */
  line: string | null;
  line_snr_min: number | null;
  line_snr_max: number | null;
  /** Count fits whose inspected redshift has moved since the fit (default off). */
  line_include_stale: boolean;
  /** Photometry band filter: a catalog band name as it appears in the
   *  photometry payload (e.g. f444w; the list comes from /api/filter-options,
   *  since bands are per-field catalog config rather than a fixed enum), or
   *  null. The magnitude and S/N windows apply only while a band is set. */
  band: string | null;
  /** AB magnitude window. Remember magnitudes run backwards: band_mag_max is
   *  the FAINTEST magnitude admitted, band_mag_min the brightest. */
  band_mag_min: number | null;
  band_mag_max: number | null;
  band_snr_min: number | null;
  band_snr_max: number | null;
  list_ids: number[];
  dq_flags: number[];
  inspected_only: boolean | null;
  needs_review: boolean | null;
  has_photometry: boolean | null;
  search: string;
  search_scope: SearchScope;
  gratings_mode: FilterMode;
  dq_flags_mode: FilterMode;
  list_ids_mode: FilterMode;
  /** Free conditions of the predicate tree (Catalog Read Model phase 3b),
   *  ANDed with every pill above: what the Advanced modal's conditions zone
   *  edits and `?q=` carries. While any is set the whole state is evaluated
   *  as one tree (lib/catalog-query/legacy.ts); otherwise the legacy RPC
   *  parameters below carry it unchanged. */
  conditions: TreeNode[];
  /** The lines whose S/N and the bands whose magnitude and S/N the table
   *  shows (phase 3c, #660): derived from the tree, every line and band
   *  filtered on that every selected row is sure to have. Display only;
   *  nothing is filtered by them. */
  show_lines: string[];
  show_bands: string[];
}

export const DEFAULT_FILTERS: FilterOptions = {
  programs: [],
  fields: [],
  gratings: [],
  observations: [],
  redshift_quality: [],
  coordinate_search: null,
  redshift_min: null,
  redshift_max: null,
  max_snr_min: null,
  max_snr_max: null,
  max_exposure_time_min: null,
  max_exposure_time_max: null,
  line: null,
  line_snr_min: null,
  line_snr_max: null,
  line_include_stale: false,
  band: null,
  band_mag_min: null,
  band_mag_max: null,
  band_snr_min: null,
  band_snr_max: null,
  list_ids: [],
  dq_flags: [],
  inspected_only: null,
  needs_review: null,
  has_photometry: null,
  search: '',
  search_scope: 'target_name',
  gratings_mode: 'any',
  dq_flags_mode: 'any',
  list_ids_mode: 'any',
  conditions: [],
  show_lines: [],
  show_bands: [],
};

/** True when every filter is at its default (nothing selects). */
export function isDefaultFilters(filters: Partial<FilterOptions> | undefined): boolean {
  if (!filters) return true;
  return !(Object.keys(filters) as (keyof FilterOptions)[]).some((key) => {
    const value = filters[key];
    const fallback = DEFAULT_FILTERS[key];
    if (Array.isArray(value)) return value.length > 0;
    if (value === null || value === undefined) return false;
    return value !== fallback;
  });
}

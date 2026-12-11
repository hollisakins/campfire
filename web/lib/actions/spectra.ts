'use server';

import { getAccessContext } from '@/lib/auth/access-context';
import { loadObjectHeader, loadObjectPhotometryOf } from '@/lib/server/objects';
import { getRequestIdentity } from '@/lib/auth/identity';
import { paginateRpc } from '@/lib/supabase/paginate';
import type { SpectrumTarget, Spectrum, ObjectDetail, PinnedObjectMetadata } from '@/lib/types';
import { spectrumFromDb } from '@/lib/row-keys';
import { filterNodes, normalizeFilters, rootOf } from '@/lib/catalog-query/legacy';
import { filterTree, resolveSelection, treeRejection } from '@/lib/server/catalog-query';
import { displayParams, selectionParams, sortParams } from '@/lib/catalog-query/selection';
import { treeReadsColumn } from '@/lib/catalog-query/vocabulary';
import type { FilterOptions } from './filter-params';
import type { Database } from '@/lib/supabase/database.types';
export type { FilterOptions, FilterMode } from './filter-params';

export interface SpectraResult {
  spectra: SpectrumTarget[];
  total: number;
  error?: string;
  isAuthenticated: boolean;
}

export interface PaginatedSpectraResult {
  spectra: SpectrumTarget[];
  total: number;
  page: number;
  pageSize: number;
  totalPages: number;
  isComplete: boolean; // true if all matching rows were returned (enables client-side sorting)
  error?: string;
  isAuthenticated: boolean;
}

// Re-export types from separate file (can't define non-async exports in "use server" file)
export type { SortDirection, SortColumn, ViewMode } from './spectra-types';
import type { SortColumn, SortDirection, ViewMode } from './spectra-types';


/**
 * Fetch spectra with optional filters, sorting, and server-side pagination.
 * Returns empty array if user is not authenticated.
 * Filters to programs that are public OR user has explicit access.
 *
 * All filtering (including bitmask filters and grating filters) is done
 * server-side via an RPC function for accurate counts and true pagination.
 *
 * Supports adaptive sorting: when pageSize is large enough to fetch all results,
 * returns isComplete=true so the client can sort locally for better UX.
 */
export async function getSpectra(
  filters?: Partial<FilterOptions>,
  page: number = 1,
  pageSize: number = 50,
  sortColumn: SortColumn = 'object_name',
  sortDirection: SortDirection = 'asc',
  viewMode: ViewMode = 'objects',
  options: {
    /**
     * Ask the RPC for the exact total (a second full pass over the filter).
     * The list hook passes false once it knows the count for a filter set;
     * the result then carries total = -1 / totalPages = -1 (#501).
     */
    includeCount?: boolean;
  } = {}
): Promise<PaginatedSpectraResult> {
  const includeCount = options.includeCount ?? true;
  const { user, supabase } = await getRequestIdentity();

  if (!user) {
    return {
      spectra: [],
      total: 0,
      page,
      pageSize,
      totalPages: 0,
      isComplete: true,
      isAuthenticated: false,
    };
  }

  try {
    // Which programs can this user access? One RPC to the SQL authority
    // (accessible_program_slugs) rather than a hand-rolled grants + public
    // union: the union is wrong for link accounts (scoped program only, no
    // is_public) and admins (every program). See web/lib/auth/access-context.ts.
    const accessibleProgramSlugs = (await getAccessContext(user.id)).accessibleSlugs;

    if (accessibleProgramSlugs.length === 0) {
      return {
        spectra: [],
        total: 0,
        page,
        pageSize,
        totalPages: 0,
        isComplete: true,
        isAuthenticated: true,
      };
    }

    // One selection path (see lib/server/catalog-query.ts): the tree of the
    // whole state selects the rows. A state with nothing to select on lists
    // everything in scope through the list RPC itself.
    const root = rootOf(viewMode);
    filters = normalizeFilters(filters, root);
    const tree = filterTree(filters, root);
    const rpcName = tree
      ? (viewMode === 'spectra' ? 'catalog_query_spectra' : 'catalog_query_objects')
      : (viewMode === 'spectra' ? 'get_filtered_spectra_paginated' : 'get_filtered_objects_paginated');
    const callParams: Record<string, unknown> = {
      ...selectionParams(filters, accessibleProgramSlugs, user.id),
      ...displayParams(filters, root),
      ...(tree ? { p_tree: tree, p_viewer_id: user.id } : {}),
      p_sort_column: sortColumn,
      p_sort_direction: sortDirection,
      p_page: page,
      p_page_size: pageSize,
      p_include_count: includeCount,
      ...(viewMode === 'spectra' ? { p_include_thumbnails: true } : {}),
    };
    // the wrappers take the reference position alone (they never filter by it)
    if (tree) delete callParams.p_radius_degrees;

    // Call the RPC function for server-side filtering, sorting, and pagination
    const { data, error } = await supabase.rpc(
      rpcName,
      callParams as Database['public']['Functions'][typeof rpcName]['Args'],
    );

    if (error) {
      console.error('Error fetching spectra:', error);
      return {
        spectra: [],
        total: 0,
        page,
        pageSize,
        totalPages: 0,
        isComplete: true,
        error: treeRejection(error) ?? error.message,
        isAuthenticated: true,
      };
    }

    // The RPC returns a single row with targets array and total_count
    const result = data?.[0] || { targets: [], total_count: 0 };
    const targets = (result.targets || []) as unknown[];
    // -1 = count skipped (p_include_count false); the caller fills it in.
    const rawCount = Number(result.total_count);
    const totalCount = Number.isFinite(rawCount) ? rawCount : 0;

    // Transform the JSONB targets to SpectrumTarget format
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const spectraTargets: SpectrumTarget[] = targets.map((obj: any) => {
      if (viewMode === 'objects') {
        // Objects mode: map object fields into SpectrumTarget shape
        return {
          target_key_tmp: obj.object_id,
          target_name: obj.object_name, // display the object name in the ID column
          field: obj.field,
          ra: obj.ra,
          dec: obj.dec,
          redshift: obj.redshift,
          redshift_quality: obj.redshift_quality ?? 0,
          redshift_inspected: obj.redshift_inspected ?? null,
          distance: obj.distance ?? null,
          max_snr: obj.max_snr ?? undefined,
          max_exposure_time: obj.max_exposure_time ?? undefined,
          line_snr: obj.line_snr ?? null,
          band_mag: obj.band_mag ?? null,
          band_snr: obj.band_snr ?? null,
          line_columns: obj.line_columns ?? null,
          band_columns: obj.band_columns ?? null,
          created_at: obj.created_at,
          spectra: [],
          // Objects-specific fields
          n_targets: obj.n_targets,
          n_spectra: obj.n_spectra,
          programs: obj.programs,
          gratings: obj.gratings,
          photo_z: obj.photo_z ?? null,
          has_photometry: obj.has_photometry ?? false,
          member_targets: obj.member_targets,
          lists: obj.lists,
          num_gratings: obj.gratings?.length ?? 0,
          last_inspected_at: obj.last_inspected_at ?? null,
          last_inspected_by: obj.last_inspected_by ?? null,
          last_data_change_at: obj.last_data_change_at ?? null,
          needs_review: obj.needs_review ?? false,
          // Fields not applicable in objects mode
          program_slug: obj.programs?.[0] ?? '',
          program_name: undefined,
          observation: '',
          redshift_auto: obj.redshift_auto ?? null,
          updated_at: '',
        } as unknown as SpectrumTarget;
      }

      const spectra: Spectrum[] = (obj.spectra || []).map(
        (sp: Omit<Spectrum, 'spectrum_key_tmp'> & { spectrum_id: number }) => spectrumFromDb(sp),
      );

      return {
        target_key_tmp: obj.target_id,
        target_name: obj.target_name,
        parent_object_name: obj.parent_object_name ?? undefined,
        program_slug: obj.program_slug,
        program_name: obj.program_name || null,
        field: obj.field,
        observation: obj.observation,
        ra: obj.ra,
        dec: obj.dec,
        redshift: obj.redshift,
        redshift_auto: obj.redshift_auto,
        redshift_inspected: obj.redshift_inspected,
        redshift_quality: obj.redshift_quality,
        last_inspected_at: obj.last_inspected_at,
        last_inspected_by: obj.last_inspected_by,
        created_at: obj.created_at,
        updated_at: obj.updated_at,
        distance: obj.distance ?? null,
        spectra: spectra,
        max_snr: obj.max_snr ?? undefined,
        max_exposure_time: obj.max_exposure_time ?? undefined,
        line_snr: obj.line_snr ?? null,
        band_mag: obj.band_mag ?? null,
        band_snr: obj.band_snr ?? null,
        line_columns: obj.line_columns ?? null,
        band_columns: obj.band_columns ?? null,
        num_gratings: spectra.length,
      } as SpectrumTarget;
    });

    // Determine if we have the complete dataset (all matching rows fit in one page)
    const countKnown = totalCount >= 0;
    const isComplete = countKnown && totalCount <= pageSize;

    return {
      spectra: spectraTargets,
      total: countKnown ? totalCount : -1,
      page,
      pageSize,
      totalPages: countKnown ? Math.ceil(totalCount / pageSize) : -1,
      isComplete,
      isAuthenticated: true,
    };
  } catch (err) {
    console.error('Unexpected error fetching spectra:', err);
    return {
      spectra: [],
      total: 0,
      page,
      pageSize,
      totalPages: 0,
      isComplete: true,
      error: 'An unexpected error occurred',
      isAuthenticated: true,
    };
  }
}

/**
 * Fetch a single object by name with full member targets, their spectra
 * and the object's photometry, as one payload. The object page no longer
 * calls this: it renders from loadObjectHeader and streams photometry behind
 * a Suspense boundary (perf T2-E, #510; both in lib/server/objects.ts).
 * Inspection mode (useObjectNavigation, /inspect) still wants the joined
 * shape from a client-side call, which is what this action provides.
 */
export async function getObjectById(objectName: string): Promise<{
  object: ObjectDetail | null;
  error?: string;
  isAuthenticated: boolean;
}> {
  // Members and photometry in parallel behind one (memoized) row lookup.
  const [{ object, error, isAuthenticated }, photometry] = await Promise.all([
    loadObjectHeader(objectName),
    loadObjectPhotometryOf(objectName),
  ]);
  if (!object) return { object: null, error, isAuthenticated };
  return { object: { ...object, photometry }, isAuthenticated };
}

/**
 * Resolve display metadata (field, redshift, quality) for the user's pinned
 * objects. Pins are stored in user_profiles.preferences as bare references
 * (id + route) because that column is readable by all authenticated users;
 * this action resolves the metadata under the caller's own RLS scope, so
 * pins pointing at programs the caller can't access simply don't resolve.
 */
export async function getPinnedObjectsMetadata(
  pins: { target_id: string; route: 'objects' | 'targets' }[]
): Promise<{ metadata: Record<string, PinnedObjectMetadata>; isAuthenticated: boolean }> {
  const { user, supabase } = await getRequestIdentity();
  if (!user) {
    return { metadata: {}, isAuthenticated: false };
  }

  // Defensive cap — the UI limits pins to MAX_PINNED_OBJECTS, but the action
  // shouldn't trust its input size. A pin's `target_id` holds the object or
  // target NAME: it is a key of the JSON saved in user_profiles.preferences,
  // kept under its old spelling so saved pins still resolve.
  const bounded = pins.slice(0, 50);
  const objectNames = bounded.filter(p => p.route === 'objects').map(p => p.target_id);
  const targetNames = bounded.filter(p => p.route === 'targets').map(p => p.target_id);

  const metadata: Record<string, PinnedObjectMetadata> = {};

  try {
    const [objectsRes, targetsRes] = await Promise.all([
      objectNames.length > 0
        ? supabase
            .from('objects')
            .select('object_name, field, redshift, redshift_quality')
            .in('object_name', objectNames)
        : Promise.resolve({ data: [] as { object_name: string; field: string; redshift: number | null; redshift_quality: number }[], error: null }),
      // Targets carry no redshift of their own: inspection state lives on the
      // parent object (none for a target pinned from a parent-less row).
      targetNames.length > 0
        ? supabase
            .from('targets')
            .select('target_name, field, parent_object:object_id (redshift, redshift_quality)')
            .in('target_name', targetNames)
        : Promise.resolve({ data: [] as { target_name: string; field: string; parent_object: { redshift: number | null; redshift_quality: number } | null }[], error: null }),
    ]);

    for (const row of objectsRes.data || []) {
      metadata[row.object_name] = {
        field: row.field,
        redshift: row.redshift,
        redshift_quality: row.redshift_quality,
      };
    }
    for (const row of targetsRes.data || []) {
      metadata[row.target_name] = {
        field: row.field,
        redshift: row.parent_object?.redshift ?? null,
        redshift_quality: row.parent_object?.redshift_quality ?? 0,
      };
    }

    return { metadata, isAuthenticated: true };
  } catch {
    return { metadata: {}, isAuthenticated: true };
  }
}

/**
 * Fetch the names (IAU) of all matching objects for the inspection queue.
 * Returns a stable snapshot ordered by the requested sort column (defaulting
 * to object_name ascending) so inspection mode steps through targets in the
 * same order as the table view it was launched from.
 * If the filter state says nothing about the redshift quality, implicitly
 * filters to quality=0 (uninspected).
 *
 * Selects with the table's tree (resolveSelection), then orders through
 * `get_filtered_object_ids`.
 */
export async function getInspectionQueueIds(
  filters?: Partial<FilterOptions>,
  sortColumn: SortColumn = 'object_name',
  sortDirection: SortDirection = 'asc',
): Promise<{ ids: string[]; error?: string }> {
  const { user, supabase } = await getRequestIdentity();

  if (!user) {
    return { ids: [], error: 'Not authenticated' };
  }

  try {
    // Which programs can this user access? One RPC to the SQL authority
    // (accessible_program_slugs) rather than a hand-rolled grants + public
    // union: the union is wrong for link accounts (scoped program only, no
    // is_public) and admins (every program). See web/lib/auth/access-context.ts.
    const accessibleProgramSlugs = (await getAccessContext(user.id)).accessibleSlugs;

    if (accessibleProgramSlugs.length === 0) {
      return { ids: [] };
    }

    filters = normalizeFilters(filters, 'objects');
    // the queue is the uninspected by default, unless the state says which
    // qualities it wants (the quality or inspected pill, or any quality
    // predicate): the tree then applies it
    const statesQuality = treeReadsColumn(filterNodes(filters, 'objects'), 'objects', 'objects', 'redshift_quality');
    const qualityFilter = statesQuality ? null : [0];

    const selection = await resolveSelection(supabase, 'objects', filters, accessibleProgramSlugs, user.id);
    if (selection.error) return { ids: [], error: selection.error };

    const { data: allRows, error: rpcError } = await paginateRpc<{ object_name: string }>(
      supabase,
      'get_filtered_object_ids',
      {
        ...selection.params,
        ...sortParams(filters, 'objects', sortColumn),
        // the queue's own default (the uninspected), not a filter of the state
        p_redshift_quality: qualityFilter,
        p_sort_column: sortColumn,
        p_sort_direction: sortDirection,
        p_object_ids: selection.ids,
      },
    );

    if (rpcError) {
      console.error('Error fetching inspection queue:', rpcError);
      return { ids: [], error: rpcError.message };
    }

    const ids = allRows.map(row => row.object_name);
    return { ids };
  } catch (err) {
    console.error('Unexpected error fetching inspection queue:', err);
    return { ids: [], error: 'An unexpected error occurred' };
  }
}

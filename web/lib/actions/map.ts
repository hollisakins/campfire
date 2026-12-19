'use server';

import { createClient } from '@/lib/supabase/server';
import { getAccessContext } from '@/lib/auth/access-context';
import { getRequestIdentity } from '@/lib/auth/identity';
import { paginateRpc, paginateRpcKeyset } from '@/lib/supabase/paginate';
import type { WCSParams } from '@/lib/utils/wcs';
import type { ApertureShape, ShutterState } from '@/lib/utils/shutter-overlay';
import type { FilterOptions } from './filter-params';
import { normalizeFilters } from '@/lib/catalog-query/legacy';
import { resolveSelection } from '@/lib/server/catalog-query';

// ============================================
// Types
// ============================================

export interface MapLayer {
  id: number;
  field: string;
  filter: string;
  tile_base_url: string;
  min_zoom: number;
  max_zoom: number;
  tile_size: number;
  ra_min: number;
  ra_max: number;
  dec_min: number;
  dec_max: number;
  wcs_params: WCSParams;
  image_width: number;
  image_height: number;
  total_tiles: number | null;
  total_size_bytes: number | null;
  tile_version: number;
  is_default: boolean;
  created_at: string;
}

export interface MapObjectMarker {
  object_name: string;
  ra: number;
  dec: number;
  redshift: number | null;
  redshift_quality: number;
  field: string;
  n_targets: number;
  n_spectra: number;
  programs: string[];
  member_target_names: string[];
}

export interface MapLayersResult {
  layers: MapLayer[];
  error?: string;
  isAuthenticated: boolean;
}

// FitsGL tile-pyramid dataset (epic #337, Phase 4). The thin per-field/tile
// pointer the FitsGL map surface reads; row visibility is RLS-derived from the
// backing mosaics' deploy_status (non-admins only see published-backed rows).
export interface FitsglDataset {
  prefix: string;
  field: string;
  kind: 'field' | 'tile';
  tile: string | null;
  pixel_scale: string;
  fitsgl_json_url: string;
  bands: string[];
  is_default: boolean;
}

export interface MapObjectMarkersResult {
  markers: MapObjectMarker[];
  error?: string;
}

/** An RA/Dec box in degrees (no wrap handling — CAMPFIRE fields sit well
 *  away from RA = 0). */
export interface SkyBbox {
  raMin: number;
  raMax: number;
  decMin: number;
  decMax: number;
}

export interface Shutter {
  /** shutters.shutter_id; the keyset cursor for get_field_shutters. */
  shutter_id: number;
  /** The name of the target the shutter observed (shutters.target_name). */
  target_name: string;
  source_id: number;
  ra: number;
  dec: number;
  position_angle: number;
  shutter_idx: number;
  dither_id: number;
  shutter_state: ShutterState;
  observation: string;
  /** Aperture name (e.g. 'MSA', 'S200A2', 'IFU'). May be absent on legacy rows. */
  aperture_name?: string;
  /** Outline; absent on rows from before the column (rectangles). */
  shape?: ApertureShape;
  /** Across-slit (dispersion) extent in arcsec; falls back to the MSA shutter width. */
  aperture_width_arcsec?: number;
  /** Along-slit (spatial) extent in arcsec; falls back to the MSA shutter height. */
  aperture_height_arcsec?: number;
}

export interface ShuttersResult {
  shutters: Shutter[];
  error?: string;
}

// ============================================
// Server Actions
// ============================================

/**
 * Fetch all map layers, optionally filtered by field.
 */
export async function getMapLayers(
  field?: string
): Promise<MapLayersResult> {
  const { user, supabase } = await getRequestIdentity();

  if (!user) {
    return { layers: [], isAuthenticated: false };
  }

  let query = supabase
    .from('map_layers')
    .select('*')
    .order('field')
    .order('filter');

  if (field) {
    query = query.eq('field', field);
  }

  const { data, error } = await query;

  if (error) {
    return { layers: [], error: error.message, isAuthenticated: true };
  }

  return { layers: (data || []) as unknown as MapLayer[], isAuthenticated: true };
}

/**
 * Fetch the FitsGL datasets the caller may see (epic #337, Phase 4). RLS on
 * `fitsgl_datasets` derives visibility from the backing mosaics' deploy_status,
 * so this returns only datasets whose mosaics are published (plus everything for
 * admins). The map picks the FitsGL surface for a field that has a `kind='field'`
 * dataset; otherwise it falls back to Leaflet PNG tiles.
 */
export async function getFitsglDatasets(field?: string): Promise<FitsglDataset[]> {
  const { user, supabase } = await getRequestIdentity();
  if (!user) return [];

  let query = supabase
    .from('fitsgl_datasets')
    .select('prefix, field, kind, tile, pixel_scale, fitsgl_json_url, bands, is_default')
    .order('field');
  if (field) query = query.eq('field', field);

  const { data, error } = await query;
  if (error) return [];
  return (data as FitsglDataset[]) || [];
}

/**
 * Fetch all objects for a field with member target names (for slit filter bridge).
 *
 * Uses get_field_object_markers RPC, paged at 5000 rows (PostgREST's
 * configured max_rows cap — see supabase/config.toml). Replaces the old
 * paginated PostgREST select that fired N×1000-row pages and embedded
 * targets(target_id), which made COSMOS take ~2-3 minutes. The RPC
 * aggregates member_target_names server-side and returns inspection-driven
 * `redshift` / `redshift_quality` (not the legacy deploy-time `best_*`
 * columns, which never reflected user inspections).
 */
export async function getFieldObjectMarkers(
  field: string
): Promise<MapObjectMarkersResult> {
  const supabase = await createClient();

  // Keyset (perf T1-6 / #502): the RPC pages inside the query on object_name,
  // so each page is one bounded scan instead of a re-run of the whole field.
  const { data, error } = await paginateRpcKeyset<MapObjectMarker>(
    supabase, 'get_field_object_markers', { p_field: field },
    { cursorParam: 'p_cursor', getCursor: (row) => row.object_name },
  );

  if (error) {
    return { markers: [], error: error.message };
  }

  return { markers: data };
}

/**
 * Fetch the names of the objects matching the given filters (for map marker filtering).
 * Object-level counterpart of getFilteredTargetIds.
 */
export async function getFilteredObjectIds(
  filters: FilterOptions
): Promise<{ objectIds: string[]; error?: string }> {
  const { user, supabase } = await getRequestIdentity();

  if (!user) {
    return { objectIds: [], error: 'Not authenticated' };
  }

  try {
    // Which programs can this user access? One RPC to the SQL authority
    // (accessible_program_slugs) rather than a hand-rolled grants + public
    // union: the union is wrong for link accounts (scoped program only, no
    // is_public) and admins (every program). See web/lib/auth/access-context.ts.
    const accessibleProgramSlugs = (await getAccessContext(user.id)).accessibleSlugs;

    if (accessibleProgramSlugs.length === 0) {
      return { objectIds: [] };
    }

    filters = normalizeFilters(filters, 'objects');
    const selection = await resolveSelection(supabase, 'objects', filters, accessibleProgramSlugs, user.id);
    if (selection.error) return { objectIds: [], error: selection.error };

    const { data: allRows, error: rpcError } = await paginateRpc<{ object_name: string }>(
      supabase, 'get_filtered_object_ids', { ...selection.params, p_object_ids: selection.ids },
    );

    if (rpcError) {
      console.error('Error fetching filtered object IDs:', rpcError);
      return { objectIds: [], error: rpcError.message };
    }

    return { objectIds: allRows.map(row => row.object_name) };
  } catch (err) {
    console.error('Unexpected error fetching filtered object IDs:', err);
    return { objectIds: [], error: 'An unexpected error occurred' };
  }
}

/**
 * Fetch a field's shutters via RPC — keyset-paged inside the query on the
 * shutter id (perf T1-6 / #502), optionally restricted to an RA/Dec box so
 * the map only pulls what its viewport shows. Used by the full map viewer.
 */
export async function getFieldShutters(
  field: string,
  bbox?: SkyBbox | null,
): Promise<ShuttersResult> {
  const supabase = await createClient();

  const { data, error } = await paginateRpcKeyset<Shutter>(
    supabase, 'get_field_shutters', {
      p_field: field,
      p_ra_min: bbox?.raMin ?? null,
      p_ra_max: bbox?.raMax ?? null,
      p_dec_min: bbox?.decMin ?? null,
      p_dec_max: bbox?.decMax ?? null,
    },
    { cursorParam: 'p_cursor', getCursor: (row) => row.shutter_id },
  );

  if (error) {
    return { shutters: [], error: error.message };
  }

  return { shutters: data };
}

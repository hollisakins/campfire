'use server';

import { getRequestIdentity } from '@/lib/auth/identity';
import type { ApertureShape, ShutterState } from '@/lib/utils/shutter-overlay';

// ============================================
// Types
// ============================================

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

// ============================================
// Server Actions
// ============================================

/**
 * Fetch the FitsGL datasets the caller may see (epic #337, Phase 4). RLS on
 * `fitsgl_datasets` derives visibility from the backing mosaics' deploy_status,
 * so this returns only datasets whose mosaics are published (plus everything for
 * admins). A field has a map when it has a `kind='field'` dataset.
 */
export async function getFitsglDatasets(field?: string): Promise<FitsglDataset[]> {
  // no sign-in: the imagery is public, and the policies show anon the published datasets
  const { supabase } = await getRequestIdentity();

  let query = supabase
    .from('fitsgl_datasets')
    .select('prefix, field, kind, tile, pixel_scale, fitsgl_json_url, bands, is_default')
    .order('field');
  if (field) query = query.eq('field', field);

  const { data, error } = await query;
  if (error) return [];
  return (data as FitsglDataset[]) || [];
}

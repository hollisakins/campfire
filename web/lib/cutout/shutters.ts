// NIRSpec shutter footprints for the cutout figure overlay (epic #337, Phase 5).
// The figure routes authorize through service-role queries, so the shutters
// table's RLS is not in play here and its gate is mirrored explicitly (the same
// arrangement as /api/v1/shutters): non-admins see only shutters whose target
// has a published spectrum, and share-link accounts — whose policy narrows to
// one observation the figure routes refuse anyway — get no overlay at all.

import type { SupabaseClient } from '@supabase/supabase-js';
import type { Database } from "@/lib/supabase/database.types";
import type { ApertureShape, ShutterState } from '@/lib/utils/shutter-overlay';

/** Widest field of view (arcsec) the shutter overlay is drawn for. Beyond
 *  this a 0.2″ shutter is well under a pixel on a default panel, and the
 *  search box would approach the whole-field scans the shutter RPCs cap
 *  (perf T1-6 / #502: ~65k rows in COSMOS). Matches /api/shutters' extent. */
export const SHUTTER_OVERLAY_MAX_FOV_ARCSEC = 120;
/** Row cap for one overlay query — a deterministic backstop (the query is
 *  ordered) far above what a 120″ box holds in the densest MSA fields. */
export const SHUTTER_OVERLAY_MAX_ROWS = 4000;

export interface FigureShutter {
  target_name: string;
  observation: string;
  ra: number;
  dec: number;
  position_angle: number;
  shutter_state: ShutterState;
  aperture_width_arcsec: number;
  aperture_height_arcsec: number;
  shape: ApertureShape;
}

/**
 * Shutters whose centre falls within `halfArcsec` of `(ra, dec)` on each axis
 * (an RA/Dec box, widened by 1/cos(dec) in RA — the same box the
 * get_nearby_shutters RPC uses). `halfArcsec` is clamped to the overlay's
 * maximum extent and the rows are capped, so one request can never scan a
 * field; ordered so the overlay is stable between renders.
 */
export async function fetchShuttersInBox(
  supabase: SupabaseClient<Database>,
  args: { field: string; ra: number; dec: number; halfArcsec: number; includeUnpublished: boolean },
): Promise<FigureShutter[]> {
  const { field, ra, dec, includeUnpublished } = args;
  const halfArcsec = Math.min(args.halfArcsec, SHUTTER_OVERLAY_MAX_FOV_ARCSEC * 0.75);
  const dDec = halfArcsec / 3600;
  const dRa = dDec / (Math.cos((dec * Math.PI) / 180) || 1e-8);
  let query = supabase
    .from('shutters')
    .select(
      'target_name, observation, ra, dec, position_angle, shutter_state, aperture_width_arcsec, aperture_height_arcsec, shape',
    )
    .eq('field', field)
    .gte('ra', ra - dRa)
    .lte('ra', ra + dRa)
    .gte('dec', dec - dDec)
    .lte('dec', dec + dDec)
    .order('observation')
    .order('target_name')
    .order('shutter_idx')
    .limit(SHUTTER_OVERLAY_MAX_ROWS);
  if (!includeUnpublished) query = query.eq('has_published_spectrum', true);
  const { data, error } = await query;
  if (error) throw new Error(`shutters query failed for field ${field}: ${error.message}`);
  return (data ?? []) as unknown as FigureShutter[];
}

/**
 * The field's observation names (active `observations` rows, sorted) — the
 * palette index space for the overlay, so an observation keeps its colour
 * whatever else happens to share the field of view. Falls back to the
 * in-view set when the registry has no rows for the field.
 */
export async function fetchFieldObservations(supabase: SupabaseClient<Database>, field: string): Promise<string[]> {
  const { data, error } = await supabase
    .from('observations')
    .select('observation')
    .eq('field', field)
    .is('retired_at', null)
    .order('observation');
  if (error) throw new Error(`observations query failed for field ${field}: ${error.message}`);
  return (data ?? []).map((r) => r.observation);
}

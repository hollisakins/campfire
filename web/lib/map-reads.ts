import type { MapObjectMarker, Shutter, SkyBbox } from '@/lib/actions/map';

/**
 * What the map draws over its imagery, in the shapes both `/api/map/*` (the
 * live catalog) and `/api/catalog/release/<tag>/map/*` (a release) answer in.
 * No directive: the routes and the hooks import this.
 */
export interface MapMarkersResponse {
  markers: MapObjectMarker[];
}

export interface MapNamesResponse {
  /** `object_name` of every object the filter state selects. */
  objectIds: string[];
  /** Why the filter state was refused; `objectIds` is then empty. */
  error?: string;
}

export interface MapShuttersResponse {
  shutters: Shutter[];
}

/** `&box=` of a shutter read; empty for the whole field. */
export function boxParam(box: SkyBbox | null): string {
  return box ? `&box=${[box.raMin, box.raMax, box.decMin, box.decMax].join(',')}` : '';
}

/** The box a request names: null for none (the whole field), undefined for a malformed one. */
export function parseBox(value: string | null): SkyBbox | null | undefined {
  if (value === null) return null;
  const parts = value.split(',');
  const n = parts.map(Number);
  if (parts.length !== 4 || parts.some((p) => p.trim() === '') || !n.every(Number.isFinite)) return undefined;
  return { raMin: n[0], raMax: n[1], decMin: n[2], decMax: n[3] };
}

export const BAD_BOX = 'box is ra_min,ra_max,dec_min,dec_max in degrees';

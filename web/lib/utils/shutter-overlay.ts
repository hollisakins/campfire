/**
 * Client-side shutter overlay computation.
 *
 * Converts shutter geometry (RA/Dec/PA) into pixel-space rectangles
 * for rendering as an SVG overlay on top of a cutout image.
 *
 * Uses small-angle arcsecond offsets from the cutout center — valid
 * for the FOVs used in practice (1–30 arcsec).
 */

/** Fallback MSA shutter width in arcseconds (used when a row omits aperture dims) */
export const SHUTTER_WIDTH_ARCSEC = 0.22;
/** Fallback MSA shutter height in arcseconds (used when a row omits aperture dims) */
export const SHUTTER_HEIGHT_ARCSEC = 0.46;

export interface ShutterGeometry {
  /** The name of the target the shutter observed (shutters.target_name). */
  target_name: string;
  ra: number;
  dec: number;
  position_angle: number;
  shutter_state: 'source' | 'open' | 'stuck_closed';
  /** Aperture name (e.g. 'MSA', 'S200A2'); informational */
  aperture_name?: string;
  /** Across-slit (dispersion) extent in arcsec. Falls back to the MSA shutter width. */
  aperture_width_arcsec?: number;
  /** Along-slit (spatial) extent in arcsec. Falls back to the MSA shutter height. */
  aperture_height_arcsec?: number;
}

/**
 * The four sky corners (ICRS deg) of a shutter, from its centre + position angle +
 * full angular extents. Worked in a local tangent plane of (East, North) arcsec
 * offsets: the along-slit (height) axis points `paDeg` East of North, the across-slit
 * (width) axis is perpendicular; East offsets divide by cos(dec) to become ΔRA.
 * Returned CCW, non-self-intersecting. Shared by the FitsGL map surface (sky-polygon
 * regions) and the server cutout figure (SVG polygons projected through the panel WCS).
 */
export function shutterCorners(
  ra: number,
  dec: number,
  paDeg: number,
  widthArcsec: number,
  heightArcsec: number,
): Array<{ ra: number; dec: number }> {
  const pa = (paDeg * Math.PI) / 180;
  const sinPa = Math.sin(pa);
  const cosPa = Math.cos(pa);
  const hw = widthArcsec / 2;
  const hh = heightArcsec / 2;
  const cosDec = Math.cos((dec * Math.PI) / 180) || 1e-8;
  // width axis û_w = (cosPa, -sinPa); height axis û_h = (sinPa, cosPa) in (East, North).
  return [
    [-1, -1],
    [1, -1],
    [1, 1],
    [-1, 1],
  ].map(([i, j]) => {
    const dEast = i * hw * cosPa + j * hh * sinPa;
    const dNorth = -i * hw * sinPa + j * hh * cosPa;
    return { ra: ra + dEast / 3600 / cosDec, dec: dec + dNorth / 3600 };
  });
}

export interface ShutterRect {
  /** Center X in output pixels */
  x: number;
  /** Center Y in output pixels */
  y: number;
  /** Width in output pixels */
  width: number;
  /** Height in output pixels */
  height: number;
  /** Rotation angle in degrees (for SVG transform) */
  rotation: number;
  /** Fill color */
  fill: string;
  fillOpacity: number;
  /** Stroke color */
  stroke: string;
  strokeOpacity: number;
  strokeWidth: number;
  /** Optional dash array for dashed outlines */
  strokeDasharray?: string;
}

/**
 * Compute SVG rectangle descriptors for shutter overlays.
 *
 * @param shutters - Array of shutter geometry from the server
 * @param centerRa - RA of the cutout center (degrees)
 * @param centerDec - Dec of the cutout center (degrees)
 * @param fovArcsec - Field of view of the cutout (arcseconds)
 * @param displaySize - CSS display size of the image (pixels)
 * @param targetName - Current target's name (highlighted in green when no memberColors)
 * @param memberColors - Optional map of target name → hex color for multi-target coloring
 */
export function computeShutterRects(
  shutters: ShutterGeometry[],
  centerRa: number,
  centerDec: number,
  fovArcsec: number,
  displaySize: number,
  targetName: string,
  memberColors?: Record<string, string>,
): ShutterRect[] {
  const pxPerArcsec = displaySize / fovArcsec;
  const cosDecFactor = Math.cos(centerDec * Math.PI / 180);
  const halfSize = displaySize / 2;

  const rects: ShutterRect[] = [];

  for (const shutter of shutters) {
    // Per-aperture dimensions in pixels: fixed slits (e.g. S200A2 = 0.2"x3.2")
    // and MSA shutters carry their own size; fall back to the MSA shutter
    // dimensions for rows that predate the aperture columns.
    const wPx = (shutter.aperture_width_arcsec ?? SHUTTER_WIDTH_ARCSEC) * pxPerArcsec;
    const hPx = (shutter.aperture_height_arcsec ?? SHUTTER_HEIGHT_ARCSEC) * pxPerArcsec;

    // Offset from center in arcseconds
    // RA increases to the left in sky coords, but in our image E is left
    // so positive dRA = negative pixel X offset (standard astronomical convention)
    const dra = (shutter.ra - centerRa) * cosDecFactor * 3600;
    const ddec = (shutter.dec - centerDec) * 3600;

    // Convert to pixel coordinates (image: +X = East = -RA, +Y = down = -Dec)
    const x = halfSize - dra * pxPerArcsec;
    const y = halfSize - ddec * pxPerArcsec;

    // Skip if outside bounds (with padding)
    const pad = 20;
    if (x < -pad || x > displaySize + pad || y < -pad || y > displaySize + pad) continue;

    const isStuck = shutter.shutter_state === 'stuck_closed';
    const memberColor = memberColors?.[shutter.target_name];
    const isCurrentObject = !memberColors && shutter.target_name === targetName;

    // When memberColors is provided, skip shutters that don't belong to a listed member
    if (memberColors && !memberColor && !isStuck) continue;

    let rect: ShutterRect;

    if (isStuck) {
      rect = {
        x, y, width: wPx, height: hPx,
        rotation: -shutter.position_angle,
        fill: 'none', fillOpacity: 0,
        stroke: '#ef4444', strokeOpacity: 1, strokeWidth: 1.5,
        strokeDasharray: '3,2',
      };
    } else if (memberColor) {
      // Multi-target coloring: use assigned member color
      rect = {
        x, y, width: wPx, height: hPx,
        rotation: -shutter.position_angle,
        fill: memberColor, fillOpacity: 0.25,
        stroke: memberColor, strokeOpacity: 1, strokeWidth: 1,
      };
    } else if (isCurrentObject) {
      rect = {
        x, y, width: wPx, height: hPx,
        rotation: -shutter.position_angle,
        fill: '#00ff00', fillOpacity: 0.2,
        stroke: '#00ff00', strokeOpacity: 1, strokeWidth: 1,
      };
    } else {
      rect = {
        x, y, width: wPx, height: hPx,
        rotation: -shutter.position_angle,
        fill: '#aaaaaa', fillOpacity: 0.15,
        stroke: '#cccccc', strokeOpacity: 0.65, strokeWidth: 0.8,
      };
    }

    rects.push(rect);
  }

  return rects;
}

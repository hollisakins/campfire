/**
 * The celestial WCS of an IFU cube's spatial plane (TAN, full CD matrix: the
 * cube is not north-up). Pixel coordinates are 0-based with the spaxel's
 * centre at the integer, as numpy indexes the arrays; `crpix` is FITS 1-based.
 */

const D2R = Math.PI / 180;
const R2D = 180 / Math.PI;

export interface CubeWcs {
  crval: [number, number];
  crpix: [number, number];
  /** deg per spaxel, [[cd1_1, cd1_2], [cd2_1, cd2_2]] */
  cd: [[number, number], [number, number]];
}

/** Tangent-plane offsets (arcsec east, north of crval) of a pixel position. */
export function pixToPlane(w: CubeWcs, x: number, y: number): [number, number] {
  const dx = x + 1 - w.crpix[0];
  const dy = y + 1 - w.crpix[1];
  return [(w.cd[0][0] * dx + w.cd[0][1] * dy) * 3600, (w.cd[1][0] * dx + w.cd[1][1] * dy) * 3600];
}

export function planeToPix(w: CubeWcs, east: number, north: number): [number, number] {
  const [[a, b], [c, d]] = w.cd;
  const det = a * d - b * c;
  const xi = east / 3600;
  const eta = north / 3600;
  return [(d * xi - b * eta) / det + w.crpix[0] - 1, (-c * xi + a * eta) / det + w.crpix[1] - 1];
}

export function pixToSky(w: CubeWcs, x: number, y: number): { ra: number; dec: number } {
  const [e, n] = pixToPlane(w, x, y);
  const xi = (e / 3600) * D2R;
  const eta = (n / 3600) * D2R;
  const ra0 = w.crval[0] * D2R;
  const dec0 = w.crval[1] * D2R;
  const den = Math.cos(dec0) - eta * Math.sin(dec0);
  const ra = ra0 + Math.atan2(xi, den);
  const dec = Math.atan2((Math.sin(dec0) + eta * Math.cos(dec0)) * Math.cos(ra - ra0), den);
  return { ra: (((ra * R2D) % 360) + 360) % 360, dec: dec * R2D };
}

export function skyToPix(w: CubeWcs, ra: number, dec: number): [number, number] {
  const r = ra * D2R;
  const d = dec * D2R;
  const ra0 = w.crval[0] * D2R;
  const dec0 = w.crval[1] * D2R;
  const cosc = Math.sin(d) * Math.sin(dec0) + Math.cos(d) * Math.cos(dec0) * Math.cos(r - ra0);
  const xi = (Math.cos(d) * Math.sin(r - ra0)) / cosc;
  const eta = (Math.sin(d) * Math.cos(dec0) - Math.cos(d) * Math.sin(dec0) * Math.cos(r - ra0)) / cosc;
  return planeToPix(w, xi * R2D * 3600, eta * R2D * 3600);
}

/** Spaxel side, arcsec. */
export function spaxelScale(w: CubeWcs): number {
  const [[a, b], [c, d]] = w.cd;
  return Math.sqrt(Math.abs(a * d - b * c)) * 3600;
}

/** The unit pixel step that points along a sky position angle (deg E of N). */
export function pixelDirection(w: CubeWcs, paDeg: number): [number, number] {
  const t = paDeg * D2R;
  const [x0, y0] = planeToPix(w, 0, 0);
  const [x1, y1] = planeToPix(w, Math.sin(t), Math.cos(t));
  const len = Math.hypot(x1 - x0, y1 - y0) || 1;
  return [(x1 - x0) / len, (y1 - y0) / len];
}

/** Position angle (deg E of N, in [0, 360)) of a pixel step. */
export function positionAngle(w: CubeWcs, dx: number, dy: number): number {
  const [e0, n0] = pixToPlane(w, 0, 0);
  const [e1, n1] = pixToPlane(w, dx, dy);
  return ((Math.atan2(e1 - e0, n1 - n0) * R2D) % 360 + 360) % 360;
}

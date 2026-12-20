/** Display helpers for the cube viewer's image: painting, outlines and exports. */

import { pixelDirection, pixToSky, spaxelScale, type CubeWcs } from './wcs';
import type { Spectrum1d } from './cube';

/** An image's RGBA pixels (for ImageData), linear from `vmin` to `vmax`
 *  through a colormap LUT (colorscaleLut), FITS row 0 at the bottom;
 *  non-finite pixels transparent. */
export function paintLinear(
  data: Float32Array, nx: number, ny: number, vmin: number, vmax: number, lut: Uint8ClampedArray,
): Uint8ClampedArray<ArrayBuffer> {
  const size = lut.length / 3;
  const span = vmax > vmin ? vmax - vmin : 1;
  const out = new Uint8ClampedArray(nx * ny * 4);
  for (let y = 0; y < ny; y++) {
    for (let x = 0; x < nx; x++) {
      const v = data[y * nx + x]!;
      const o = ((ny - 1 - y) * nx + x) * 4;
      if (!Number.isFinite(v)) continue;
      const k = Math.min(size - 1, Math.max(0, Math.round(((v - vmin) / span) * (size - 1)))) * 3;
      out[o] = lut[k]!; out[o + 1] = lut[k + 1]!; out[o + 2] = lut[k + 2]!; out[o + 3] = 255;
    }
  }
  return out;
}

/** The four corners (pixel coordinates) of a slit through (cx, cy) at `pa`,
 *  `halfWidth` arcsec each side, `halfLength` spaxels each way. */
export function slitOutline(
  wcs: CubeWcs, cx: number, cy: number, pa: number, halfWidth: number, halfLength: number,
): Array<[number, number]> {
  const [ux, uy] = pixelDirection(wcs, pa);
  const [vx, vy] = pixelDirection(wcs, pa + 90);
  const w = halfWidth / spaxelScale(wcs);
  return [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([i, j]) => [
    cx + j! * halfLength * ux + i! * w * vx,
    cy + j! * halfLength * uy + i! * w * vy,
  ]);
}

/** A spectrum as CSV: wavelength (µm), fν and its error (µJy), blank for no value. */
export function spectrumCsv(wave: ArrayLike<number>, s: Spectrum1d, comment: string[]): string {
  const cell = (v: number) => (Number.isFinite(v) ? String(Number(v.toPrecision(7))) : '');
  const rows = Array.from({ length: wave.length }, (_, i) => `${wave[i]},${cell(s.fnu[i]!)},${cell(s.err[i]!)}`);
  return [...comment.map((c) => `# ${c}`), 'wave_um,fnu_ujy,fnu_err_ujy', ...rows, ''].join('\n');
}

/** A circular aperture (pixel centre, radius in spaxels) as a DS9 region. */
export function apertureRegion(wcs: CubeWcs, cx: number, cy: number, r: number): string {
  const { ra, dec } = pixToSky(wcs, cx, cy);
  const rad = Number((r * spaxelScale(wcs)).toFixed(4));
  return [
    '# Region file format: DS9 version 4.1',
    'fk5',
    `circle(${ra.toFixed(7)},${dec.toFixed(7)},${rad}") # text={cube aperture}`,
    '',
  ].join('\n');
}

/**
 * The boundary of a region of spaxels (`inside(p)` for pixel index y·nx + x)
 * as unit-length edges in the image's pixel frame (spaxel x spans x−0.5 to
 * x+0.5): the edges between a spaxel inside and one outside or off the grid.
 */
export function regionEdges(
  nx: number, ny: number, inside: (p: number) => boolean,
): Array<[number, number, number, number]> {
  const at = (x: number, y: number) => x >= 0 && y >= 0 && x < nx && y < ny && inside(y * nx + x);
  const edges: Array<[number, number, number, number]> = [];
  for (let y = 0; y < ny; y++) {
    for (let x = 0; x < nx; x++) {
      if (!at(x, y)) continue;
      if (!at(x - 1, y)) edges.push([x - 0.5, y - 0.5, x - 0.5, y + 0.5]);
      if (!at(x + 1, y)) edges.push([x + 0.5, y - 0.5, x + 0.5, y + 0.5]);
      if (!at(x, y - 1)) edges.push([x - 0.5, y - 0.5, x + 0.5, y - 0.5]);
      if (!at(x, y + 1)) edges.push([x - 0.5, y + 0.5, x + 0.5, y + 0.5]);
    }
  }
  return edges;
}

/** Pin colors, clear of the drawn aperture's amber. */
const PIN_PALETTE = ['#ef4444', '#2563eb', '#10b981', '#a855f7', '#ec4899', '#0891b2', '#78716c'];
const PINS_MAX = 5;

function hue(hex: string): number | null {
  const n = parseInt(hex.replace('#', ''), 16);
  if (!Number.isFinite(n)) return null;
  const [r, g, b] = [(n >> 16) & 255, (n >> 8) & 255, n & 255].map((v) => v / 255);
  const max = Math.max(r!, g!, b!);
  const d = max - Math.min(r!, g!, b!);
  if (d < 0.15) return null;   // grey: no hue to clash with
  const h = max === r ? ((g! - b!) / d) % 6 : max === g ? (b! - r!) / d + 2 : (r! - g!) / d + 4;
  return (h * 60 + 360) % 360;
}

/** The pin colors for a spectrum drawn in `accent`: none within 40° of its hue. */
export function pinColors(accent: string): string[] {
  const a = hue(accent);
  return PIN_PALETTE.filter((c) => {
    const h = hue(c);
    return a === null || h === null || Math.min(Math.abs(h - a), 360 - Math.abs(h - a)) > 40;
  }).slice(0, PINS_MAX);
}

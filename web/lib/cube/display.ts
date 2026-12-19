/** Display helpers for the cube viewer's image: limits and exports. */

import { zscaleLimits } from '@/lib/fits/zscale';
import { pixelDirection, pixToSky, spaxelScale, type CubeWcs } from './wcs';
import type { Spectrum1d } from './cube';

export type RangeMode = 'zscale' | 'p99' | 'minmax';
export const RANGE_MODES: Array<{ id: RangeMode; label: string }> = [
  { id: 'p99', label: '99.5%' },
  { id: 'zscale', label: 'zscale' },
  { id: 'minmax', label: 'min–max' },
];

function quantile(sorted: Float32Array, q: number): number {
  const i = (sorted.length - 1) * q;
  const lo = Math.floor(i);
  const hi = Math.ceil(i);
  return sorted[lo]! + (sorted[hi]! - sorted[lo]!) * (i - lo);
}

/** [vmin, vmax] of the finite values for a range mode; null when there are none. */
export function displayLimits(data: Float32Array, mode: RangeMode): [number, number] | null {
  let n = 0;
  for (let i = 0; i < data.length; i++) if (Number.isFinite(data[i]!)) n++;
  if (n === 0) return null;
  let lims: [number, number] | null;
  if (mode === 'zscale') {
    lims = zscaleLimits(data);
  } else {
    const finite = new Float32Array(n);
    let k = 0;
    for (let i = 0; i < data.length; i++) if (Number.isFinite(data[i]!)) finite[k++] = data[i]!;
    finite.sort();
    lims = mode === 'minmax' ? [finite[0]!, finite[n - 1]!] : [quantile(finite, 0.005), quantile(finite, 0.995)];
  }
  if (!lims) return null;
  // a flat image still needs an interval
  return lims[1] > lims[0] ? lims : [lims[0] - 1, lims[0] + 1];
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

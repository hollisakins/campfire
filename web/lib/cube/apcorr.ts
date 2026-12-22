/**
 * The point-source aperture correction of a circle on an IFU cube, as the
 * pipeline computes it (pipeline/campfire_pipeline/nirspec/ifu/apcorr.py):
 * the same curves (apcorr.json, mirrored by scripts/sync_apcorr.py) and the
 * same monotone cubic (PCHIP) between the measured radii. It assumes the
 * circle is centred on the source.
 */

import type { Spectrum1d } from './cube';
import curves from './apcorr.json';

const RADII = curves.radii;
const LAST = RADII.length - 1;

/** Whether a circle of radius `r` (arcsec) has a correction. */
export const hasApcorr = (r: number) => r >= RADII[0]! - 1e-6 && r <= RADII[LAST]! + 1e-6;

/** PCHIP's slope at an end point (three-point, kept monotone). */
function endSlope(h0: number, h1: number, m0: number, m1: number): number {
  const d = ((2 * h0 + h1) * m0 - h0 * m1) / (h0 + h1);
  if (Math.sign(d) !== Math.sign(m0)) return 0;
  return Math.sign(m0) !== Math.sign(m1) && Math.abs(d) > 3 * Math.abs(m0) ? 3 * m0 : d;
}

function pchip(x: number[], y: number[], at: number): number {
  const h = (i: number) => x[i + 1]! - x[i]!;
  const m = (i: number) => (y[i + 1]! - y[i]!) / h(i);
  const n = x.length - 1;
  const slope = (i: number) => {
    if (i === 0) return endSlope(h(0), h(1), m(0), m(1));
    if (i === n) return endSlope(h(n - 1), h(n - 2), m(n - 1), m(n - 2));
    const [a, b] = [m(i - 1), m(i)];
    if (a * b <= 0) return 0;
    const w1 = 2 * h(i) + h(i - 1);
    const w2 = h(i) + 2 * h(i - 1);
    return (w1 + w2) / (w1 / a + w2 / b);
  };
  let k = 0;
  while (k < n - 1 && at > x[k + 1]!) k++;
  const t = (at - x[k]!) / h(k);
  const [t2, t3] = [t * t, t * t * t];
  return (2 * t3 - 3 * t2 + 1) * y[k]! + (t3 - 2 * t2 + t) * h(k) * slope(k)
    + (3 * t2 - 2 * t3) * y[k + 1]! + (t3 - t2) * h(k) * slope(k + 1);
}

/** The factor for each wavelength (µm); NaN outside the curves' range. */
export function apertureCorrection(wave: ArrayLike<number>, r: number): Float64Array {
  const out = new Float64Array(wave.length).fill(NaN);
  if (!hasApcorr(r)) return out;
  const at = Math.min(RADII[LAST]!, Math.max(RADII[0]!, r));
  const [lo, hi] = curves.wave_range as [number, number];
  for (let i = 0; i < out.length; i++) {
    const l = wave[i]!;
    if (l < lo - 1e-3 || l > hi + 1e-3) continue;
    out[i] = 1 / pchip(RADII, curves.fraction.map((c) => c.reduce((s, q) => s * l + q, 0)), at);
  }
  return out;
}

/** A circle's spectrum with the correction applied to flux and error. */
export function corrected(s: Spectrum1d, wave: ArrayLike<number>, r: number): Spectrum1d {
  const f = apertureCorrection(wave, r);
  return { fnu: s.fnu.map((v, i) => v * f[i]!), err: s.err.map((v, i) => v * f[i]!) };
}

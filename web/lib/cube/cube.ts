/**
 * Arithmetic on an IFU cube in the browser: the images the cube viewer
 * paints and the spectra it overlays. Plain loops over typed arrays: a G395H
 * cube is 3610 × 51 × 55 values, and a full pass takes milliseconds.
 *
 * The extracted spectra follow the pipeline's definitions
 * (`pipeline/.../nirspec/ifu/extract.py`): a weighted sum over the spaxels
 * with data in each channel, divided by the fraction of the weight they
 * cover, NaN below `minCoverage`; errors in quadrature without covariance.
 * They are display-grade, not the published extraction: no correction of
 * missing spaxels from the source profile, no aperture correction.
 *
 * Channels need not be equally wide (the prism's grid follows its
 * dispersion), so a band's mean and S/N weight each channel by its width:
 * the mean is Σ v Δλ / Σ Δλ and the S/N that of Σ v Δλ.
 */

import type { CubeArrays } from './fits';
import { pixToPlane, spaxelScale, type CubeWcs } from './wcs';

export interface Cube extends CubeArrays {
  /** Wavelength of each channel, µm (the spectrum's `wave`; channel i is SPEC1D row i). */
  wave: number[];
  /** Width of each channel, µm: between the midpoints to its neighbors. */
  dw: Float64Array;
  wcs: CubeWcs;
  /** MJy/sr to µJy in one spaxel. */
  toUjy: number;
}

/** A cube from the file's arrays and the spectrum payload's wavelengths and WCS. */
export function makeCube(arrays: CubeArrays, wave: number[], wcs: CubeWcs): Cube {
  if (wave.length !== arrays.nw) {
    throw new Error(`The cube has ${arrays.nw} channels and the spectrum ${wave.length}`);
  }
  if (arrays.bunit.replace(/\s/g, '').toLowerCase() !== 'mjy/sr' || !arrays.pixarSr) {
    throw new Error(`Unsupported cube units: ${arrays.bunit || 'none'}${arrays.pixarSr ? '' : ', no PIXAR_SR'}`);
  }
  return { ...arrays, wave, dw: channelWidths(wave), wcs, toUjy: arrays.pixarSr * 1e12 };
}

/** Each channel's width (µm): half the distance to each neighbor, the end
 * channels taking their one neighbor's spacing on both sides. */
export function channelWidths(wave: ArrayLike<number>): Float64Array {
  const n = wave.length;
  const out = new Float64Array(n);
  if (n < 2) return out.fill(1);
  for (let i = 0; i < n; i++) {
    const lo = i > 0 ? (wave[i]! - wave[i - 1]!) / 2 : (wave[1]! - wave[0]!) / 2;
    const hi = i < n - 1 ? (wave[i + 1]! - wave[i]!) / 2 : (wave[n - 1]! - wave[n - 2]!) / 2;
    out[i] = lo + hi;
  }
  return out;
}

/** Channel range [i0, i1] (inclusive), clipped to the cube. */
export type Band = [number, number];

function clip(c: Cube, [i0, i1]: Band): Band {
  const lo = Math.max(0, Math.min(i0, i1));
  const hi = Math.min(c.nw - 1, Math.max(i0, i1));
  return [lo, hi];
}

/** Width-weighted mean of SCI over a band, per spaxel (MJy/sr); NaN where the band has no data. */
export function bandMean(c: Cube, band: Band): Float32Array {
  const [i0, i1] = clip(c, band);
  const np = c.nx * c.ny;
  const sum = new Float64Array(np);
  const wsum = new Float64Array(np);
  for (let w = i0; w <= i1; w++) {
    const base = w * np;
    const dw = c.dw[w]!;
    for (let p = 0; p < np; p++) {
      const v = c.sci[base + p]!;
      if (Number.isFinite(v)) { sum[p] += v * dw; wsum[p] += dw; }
    }
  }
  const out = new Float32Array(np);
  for (let p = 0; p < np; p++) out[p] = wsum[p]! > 0 ? sum[p]! / wsum[p]! : NaN;
  return out;
}

/** S/N of a band's integral, per spaxel: Σ sci Δλ / √Σ (err Δλ)², over channels with both. */
export function bandSnr(c: Cube, band: Band): Float32Array {
  const [i0, i1] = clip(c, band);
  const np = c.nx * c.ny;
  const s = new Float64Array(np);
  const v = new Float64Array(np);
  const n = new Uint32Array(np);
  for (let w = i0; w <= i1; w++) {
    const base = w * np;
    const dw = c.dw[w]!;
    for (let p = 0; p < np; p++) {
      const a = c.sci[base + p]!;
      const e = c.err[base + p]!;
      if (Number.isFinite(a) && Number.isFinite(e)) { s[p] += a * dw; v[p] += e * e * dw * dw; n[p]++; }
    }
  }
  const out = new Float32Array(np);
  for (let p = 0; p < np; p++) out[p] = n[p] && v[p]! > 0 ? s[p]! / Math.sqrt(v[p]!) : NaN;
  return out;
}

/** The side bands of a band: `width` channels each side, `gap` channels away. */
export function sideBands(c: Cube, band: Band, gap: number, width: number): [Band, Band] {
  const [i0, i1] = clip(c, band);
  return [clip(c, [i0 - gap - width, i0 - gap - 1]), clip(c, [i1 + gap + 1, i1 + gap + width])];
}

/** A band's mean minus the continuum: the mean of its two side bands (MJy/sr). */
export function bandMinusContinuum(c: Cube, band: Band, gap: number, width: number): Float32Array {
  const line = bandMean(c, band);
  const [lo, hi] = sideBands(c, band, gap, width);
  const [i0, i1] = clip(c, band);
  // a side band that falls off the cube is empty: leave it out
  const sides = [lo, hi].filter(([a, b]) => b >= a && (b < i0 || a > i1)).map((b) => bandMean(c, b));
  const out = new Float32Array(line.length);
  for (let p = 0; p < out.length; p++) {
    const vals = sides.map((s) => s[p]!).filter(Number.isFinite);
    out[p] = vals.length ? line[p]! - vals.reduce((a, b) => a + b, 0) / vals.length : NaN;
  }
  return out;
}

/** A band's width-weighted mean per spaxel and that mean's variance, over channels with SCI and ERR. */
function bandMeanVar(c: Cube, band: Band): { mean: Float64Array; varr: Float64Array } {
  const [i0, i1] = clip(c, band);
  const np = c.nx * c.ny;
  const s = new Float64Array(np);
  const v = new Float64Array(np);
  const wsum = new Float64Array(np);
  for (let w = i0; w <= i1; w++) {
    const base = w * np;
    const dw = c.dw[w]!;
    for (let p = 0; p < np; p++) {
      const a = c.sci[base + p]!;
      const e = c.err[base + p]!;
      if (Number.isFinite(a) && Number.isFinite(e)) { s[p] += a * dw; v[p] += e * e * dw * dw; wsum[p] += dw; }
    }
  }
  for (let p = 0; p < np; p++) {
    const W = wsum[p]!;
    s[p] = W > 0 ? s[p]! / W : NaN;
    v[p] = W > 0 ? v[p]! / (W * W) : NaN;
  }
  return { mean: s, varr: v };
}

/** S/N of a band's mean minus the continuum (bandMinusContinuum), the
 * continuum's error included: (line − cont) / √(σ²_line + Σ σ²_side / k²). */
export function bandMinusContinuumSnr(c: Cube, band: Band, gap: number, width: number): Float32Array {
  const line = bandMeanVar(c, band);
  const [lo, hi] = sideBands(c, band, gap, width);
  const [i0, i1] = clip(c, band);
  const sides = [lo, hi].filter(([a, b]) => b >= a && (b < i0 || a > i1)).map((b) => bandMeanVar(c, b));
  const out = new Float32Array(line.mean.length);
  for (let p = 0; p < out.length; p++) {
    let cont = 0;
    let varc = 0;
    let k = 0;
    for (const sd of sides) {
      if (Number.isFinite(sd.mean[p]!)) { cont += sd.mean[p]!; varc += sd.varr[p]!; k++; }
    }
    const varr = line.varr[p]! + (k ? varc / (k * k) : 0);
    out[p] = k && varr > 0 ? (line.mean[p]! - cont / k) / Math.sqrt(varr) : NaN;
  }
  return out;
}

export interface Spectrum1d {
  /** µJy, NaN where there is no value */
  fnu: Float64Array;
  err: Float64Array;
}

/** One spaxel's spectrum in µJy. */
export function spaxelSpectrum(c: Cube, x: number, y: number): Spectrum1d {
  const np = c.nx * c.ny;
  const p = y * c.nx + x;
  const fnu = new Float64Array(c.nw);
  const err = new Float64Array(c.nw);
  for (let w = 0; w < c.nw; w++) {
    const a = c.sci[w * np + p]!;
    const e = c.err[w * np + p]!;
    const ok = Number.isFinite(a) && Number.isFinite(e);
    fnu[w] = ok ? a * c.toUjy : NaN;
    err[w] = ok ? e * c.toUjy : NaN;
  }
  return { fnu, err };
}

/**
 * The cube summed over spaxel `weights` (ny·nx, fraction of each spaxel), as
 * the pipeline's `extract_spectrum` / `pseudo_slit_spectrum` sum it.
 */
export function weightedSpectrum(c: Cube, weights: Float32Array | Float64Array, minCoverage = 0.8): Spectrum1d {
  const np = c.nx * c.ny;
  const idx: number[] = [];
  let total = 0;
  for (let p = 0; p < np; p++) if (weights[p]! > 0) { idx.push(p); total += weights[p]!; }
  const fnu = new Float64Array(c.nw).fill(NaN);
  const err = new Float64Array(c.nw).fill(NaN);
  if (total <= 0) return { fnu, err };
  for (let w = 0; w < c.nw; w++) {
    const base = w * np;
    let covered = 0;
    let s = 0;
    let v = 0;
    for (const p of idx) {
      const a = c.sci[base + p]!;
      const e = c.err[base + p]!;
      if (!Number.isFinite(a) || !Number.isFinite(e)) continue;
      const wt = weights[p]!;
      covered += wt; s += wt * a; v += wt * wt * e * e;
    }
    const frac = covered / total;
    if (frac >= minCoverage) {
      fnu[w] = (s / frac) * c.toUjy;
      err[w] = (Math.sqrt(v) / frac) * c.toUjy;
    }
  }
  return { fnu, err };
}

/** Fraction of each spaxel inside a circle (pixel centre, radius in spaxels). */
export function circleWeights(nx: number, ny: number, cx: number, cy: number, r: number, oversample = 8): Float32Array {
  const out = new Float32Array(nx * ny);
  const sub = Array.from({ length: oversample }, (_, i) => (i + 0.5) / oversample - 0.5);
  const r2 = r * r;
  const x0 = Math.max(0, Math.floor(cx - r - 1));
  const x1 = Math.min(nx - 1, Math.ceil(cx + r + 1));
  const y0 = Math.max(0, Math.floor(cy - r - 1));
  const y1 = Math.min(ny - 1, Math.ceil(cy + r + 1));
  for (let y = y0; y <= y1; y++) {
    for (let x = x0; x <= x1; x++) {
      let n = 0;
      for (const sy of sub) for (const sx of sub) {
        const dx = x + sx - cx;
        const dy = y + sy - cy;
        if (dx * dx + dy * dy <= r2) n++;
      }
      out[y * nx + x] = n / (oversample * oversample);
    }
  }
  return out;
}

export interface SlitBins {
  /** centre of each bin along the slit, arcsec, positive toward `pa` */
  pos: number[];
  /** per bin, the fraction of each spaxel's area in it (ny·nx) */
  weights: Float32Array[];
  pa: number;
  halfWidth: number;
}

/**
 * The bins of a pseudo-slit through pixel position (cx, cy) at position angle
 * `pa` (deg E of N), `halfWidth` arcsec each side: one spaxel long, the middle
 * one centred on the point, as far as the grid runs. The pipeline's
 * `pseudo_slit_weights`, in the cube's tangent plane.
 */
export function slitBins(
  nx: number, ny: number, wcs: CubeWcs, cx: number, cy: number, pa: number, halfWidth: number, oversample = 8,
): SlitBins {
  const scale = spaxelScale(wcs);
  const t = (pa * Math.PI) / 180;
  const [e0, n0] = pixToPlane(wcs, cx, cy);
  const sub = Array.from({ length: oversample }, (_, i) => (i + 0.5) / oversample - 0.5);
  const area = 1 / (oversample * oversample);
  const hits: Array<[number, number]> = [];   // (bin k, spaxel)
  let k0 = Infinity;
  let k1 = -Infinity;
  for (let y = 0; y < ny; y++) {
    for (let x = 0; x < nx; x++) {
      for (const sy of sub) for (const sx of sub) {
        const [e, n] = pixToPlane(wcs, x + sx, y + sy);
        const east = e - e0;
        const north = n - n0;
        const across = east * Math.cos(t) - north * Math.sin(t);
        if (Math.abs(across) > halfWidth) continue;
        const k = Math.floor((east * Math.sin(t) + north * Math.cos(t)) / scale + 0.5);
        hits.push([k, y * nx + x]);
        if (k < k0) k0 = k;
        if (k > k1) k1 = k;
      }
    }
  }
  if (hits.length === 0) return { pos: [], weights: [], pa, halfWidth };
  const weights = Array.from({ length: k1 - k0 + 1 }, () => new Float32Array(nx * ny));
  for (const [k, p] of hits) weights[k - k0]![p] += area;
  return { pos: weights.map((_, i) => (k0 + i) * scale), weights, pa, halfWidth };
}

/** What the 2-D panel draws: the shape of the deploy's spectrum payload (`snr_2d`, profiles). */
export interface Pseudo2d {
  snr_2d: number[][];
  profile: number[];
  profile_fit: number[];
  profile_pix: number[];
}

function median(values: number[]): number {
  if (values.length === 0) return NaN;
  const s = [...values].sort((a, b) => a - b);
  const m = s.length >> 1;
  return s.length % 2 ? s[m]! : (s[m - 1]! + s[m]!) / 2;
}

/**
 * A pseudo-slit as the 2-D panel draws it, built the way the deploy builds an
 * IFU file's (`campfire.deploy.generate`): S/N per bin and channel; the
 * profile, each bin's median flux normalised to the largest among the bins
 * the `aperture` (spaxel weights of the target's extraction) reaches; the
 * aperture's area in each bin as the extraction weight; positions in spaxels
 * from the aperture's centroid.
 */
export function pseudo2d(c: Cube, bins: SlitBins, aperture: ArrayLike<number> | null): Pseudo2d {
  const scale = spaxelScale(c.wcs);
  const rows = bins.weights.map((w) => weightedSpectrum(c, w));
  const snr_2d = rows.map(({ fnu, err }) => Array.from(fnu, (f, i) => {
    const s = f / err[i]!;
    return Number.isFinite(s) ? Math.round(s * 100) / 100 : 0;
  }));
  const collapsed = rows.map(({ fnu }) => median(Array.from(fnu).filter(Number.isFinite)));
  const overlap = bins.weights.map((w) => {
    if (!aperture) return 0;
    let s = 0;
    for (let p = 0; p < w.length; p++) s += w[p]! * (aperture[p] ?? 0);
    return s;
  });
  const ypos = bins.pos.map((p) => p / scale);
  const valid = overlap.map((o) => o > 0);
  const wsum = overlap.reduce((a, b) => a + b, 0);
  const cen = wsum > 0 ? overlap.reduce((a, o, i) => a + o * ypos[i]!, 0) / wsum : median(ypos);
  const peak = Math.max(0, ...collapsed.filter((v, i) => valid[i] && Number.isFinite(v)).map(Math.abs));
  const omax = Math.max(0, ...overlap);
  const fin = (v: number) => (Number.isFinite(v) ? v : 0);
  return {
    snr_2d,
    profile: collapsed.map((v) => fin(peak > 0 ? v / peak : v)),
    profile_fit: overlap.map((o) => (omax > 0 ? o / omax : 0)),
    profile_pix: ypos.map((y) => Math.round((y - cen) * 100) / 100),
  };
}

/** Channel nearest a wavelength (µm). */
export function channelOf(wave: ArrayLike<number>, um: number): number {
  let best = 0;
  let d = Infinity;
  for (let i = 0; i < wave.length; i++) {
    const di = Math.abs(wave[i]! - um);
    if (di < d) { d = di; best = i; }
  }
  return best;
}

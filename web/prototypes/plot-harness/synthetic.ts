// Deterministic synthetic NIRSpec-like payloads for the plot harness.
import type { SpectrumData } from '@/app/api/spectrum/route';
import type { RedshiftFitData } from '@/app/api/redshift-fit/route';
import { EMISSION_LINES } from '@/components/spectra/plotting-utils';

function rng(seed: number) {
  let s = seed >>> 0;
  return () => {
    s = (s + 0x6d2b79f5) >>> 0;
    let t = s;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export const Z_TRUE = 2.2;

function hash(s: string) {
  let h = 7;
  for (const c of s) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return h;
}

function modelAt(w: number): number {
  let f = 0.8 + 0.25 * w; // μJy continuum
  for (const line of EMISSION_LINES) {
    const c = line.wave * (1 + Z_TRUE);
    const sig = 0.012;
    const amp = line.name === 'Hα' ? 12 : line.name.startsWith('[OIII]') ? 7 : line.name === 'Hβ' ? 3 : 0.6;
    f += amp * Math.exp(-0.5 * ((w - c) / sig) ** 2);
  }
  return f;
}

const cache = new Map<string, SpectrumData>();

export function spectrum(fitsPath: string): SpectrumData {
  const hit = cache.get(fitsPath);
  if (hit) return hit;
  const rand = rng(hash(fitsPath));
  const gauss = () => Math.sqrt(-2 * Math.log(rand() + 1e-12)) * Math.cos(2 * Math.PI * rand());
  const n = 420;
  const [w0, w1] = fitsPath.includes('g395') ? [2.9, 5.2] : [0.6, 5.3];
  const wave: number[] = [];
  const fnu: (number | null)[] = [];
  const fnu_err: (number | null)[] = [];
  for (let i = 0; i < n; i++) {
    const w = w0 + ((w1 - w0) * i) / (n - 1);
    wave.push(w);
    const edge = i < 12 || i > n - 12;
    const err = edge ? 4 : 0.15;
    // A chip gap, and wild edge pixels that Plotly autorange would chase.
    if (i > 200 && i < 206) { fnu.push(null); fnu_err.push(null); continue; }
    fnu.push(modelAt(w) + gauss() * err + (edge ? 30 * (rand() - 0.5) : 0));
    fnu_err.push(err);
  }
  const nSpatial = 21;
  const profile_pix = Array.from({ length: nSpatial }, (_, j) => j - 10);
  const profile = profile_pix.map(p => Math.exp(-0.5 * (p / 1.6) ** 2));
  const profile_fit = profile_pix.map(p => Math.exp(-0.5 * (p / 1.3) ** 2));
  const snr_2d = profile_pix.map((p, j) =>
    wave.map((w) => (modelAt(w) / 0.15) * 0.2 * profile[j] + gauss()));
  const data: SpectrumData = {
    wave, fnu, fnu_err, n_spatial: nSpatial, n_wave: n, profile, profile_fit, profile_pix, snr_2d,
  };
  cache.set(fitsPath, data);
  return data;
}

const fitCache = new Map<string, RedshiftFitData>();

export function redshiftFit(fitsPath: string): RedshiftFitData {
  const hit = fitCache.get(fitsPath);
  if (hit) return hit;
  const d = spectrum(fitsPath);
  const z_grid = Array.from({ length: 200 }, (_, i) => i * 0.05);
  const fit: RedshiftFitData = {
    redshift: Z_TRUE, chi2_min: 310.2, confidence: 97.5,
    z_grid, chi2_grid: z_grid.map(z => 310 + 900 * (1 - Math.exp(-((z - Z_TRUE) ** 2) / 0.02))),
    model_wave: d.wave, model_fnu: d.wave.map(modelAt),
  };
  fitCache.set(fitsPath, fit);
  return fit;
}

const lineCache = new Map<string, ReturnType<typeof makeLineFit>>();

function makeLineFit(fitsPath: string) {
  const d = spectrum(fitsPath);
  const inWindow = (w: number) =>
    Math.abs(w - 0.6564635 * (1 + Z_TRUE)) < 0.15 || Math.abs(w - 0.5 * (1 + Z_TRUE)) < 0.15;
  return {
    fit_version: 'harness', z_used: Z_TRUE, z_source: 'inspected', z_quality: 3,
    object_id: null, object_version: null, spectrum_hash: null, fitted_at: null, z_fit: Z_TRUE, dv: 0, sigma_v: 100,
    wave: d.wave,
    model_fnu: d.wave.map(w => (inWindow(w) ? modelAt(w) : null)),
    cont_fnu: d.wave.map(w => (inWindow(w) ? 0.8 + 0.25 * w : null)),
  };
}

export function lineFit(fitsPath: string) {
  let hit = lineCache.get(fitsPath);
  if (!hit) lineCache.set(fitsPath, (hit = makeLineFit(fitsPath)));
  return hit;
}

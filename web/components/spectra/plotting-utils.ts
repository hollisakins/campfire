/**
 * Shared utilities for spectrum plotting components
 */

// Flux unit type — canonical definition lives in lib/types; re-exported here
// so plotting code can import everything plot-related from one module.
export type { FluxUnit } from '@/lib/types';
import type { FluxUnit } from '@/lib/types';

// Plot color type
export interface PlotColors {
  bg: string;
  paper: string;
  grid: string;
  text: string;
  textSecondary: string;
  /** panel borders and tick marks */
  frame: string;
}

/**
 * Get Plotly colors from CSS variables for theme-aware charts
 */
export function getPlotColors(): PlotColors {
  if (typeof window === 'undefined') {
    return { bg: '#ffffff', paper: '#f8fafc', grid: '#e2e8f0', text: '#0f172a', textSecondary: '#64748b', frame: '#d7cbb9' };
  }
  const style = getComputedStyle(document.documentElement);
  return {
    bg: style.getPropertyValue('--plot-bg').trim() || '#ffffff',
    paper: style.getPropertyValue('--plot-paper').trim() || '#f8fafc',
    grid: style.getPropertyValue('--plot-grid').trim() || '#e2e8f0',
    text: style.getPropertyValue('--plot-text').trim() || '#0f172a',
    textSecondary: style.getPropertyValue('--plot-text-secondary').trim() || '#64748b',
    frame: style.getPropertyValue('--border-strong').trim() || '#d7cbb9',
  };
}

/** A log flux axis's ticks: 1, 2, 5 per decade, labelled in full (0.5, not Plotly's bare 5). */
export const LOG_TICKS = Array.from({ length: 13 }, (_, k) => 10 ** (k - 6)).flatMap((d) => [d, 2 * d, 5 * d]);

/** A log axis's auto range (log10 units): the linear range's top, and a floor
 *  under the positive flux (its 1st percentile, edges trimmed as Auto-y does)
 *  rather than the linear range's bottom, which sits at or below zero. */
export const logRange = ([, hi]: [number, number], flux: number[], edgeTrim = 20): [number, number] => {
  const pos = flux.slice(edgeTrim, flux.length - edgeTrim).filter((v) => Number.isFinite(v) && v > 0).sort((a, b) => a - b);
  const p1 = pos.length > 0 ? pos[Math.floor(0.01 * (pos.length - 1))]! : hi / 30;
  return [Math.log10(Math.max(hi / 1e3, Math.min(p1 / 1.5, hi / 2))), Math.log10(hi)];
};

/** A log flux axis's minor ticks: 1–9 per decade. Plotly's own pick, on an
 *  axis with array major ticks, can run to hundreds of thousands of marks
 *  and seconds per redraw. */
const LOG_MINOR = Array.from({ length: 13 }, (_, k) => 10 ** (k - 6)).flatMap((d) => [1, 2, 3, 4, 5, 6, 7, 8, 9].map((m) => m * d));

/** A log flux axis: ticks at 1, 2, 5 per decade, minor ticks at 1–9 (spread after axisTicks). */
export function logAxis(colors: PlotColors) {
  return {
    type: 'log' as const,
    tickvals: LOG_TICKS,
    tickformat: '~g',
    minor: { tickmode: 'array' as const, tickvals: LOG_MINOR, ticks: 'outside' as const, ticklen: 3, tickcolor: colors.frame, showgrid: false },
  };
}

/** Outside tick marks, with minor ticks between them, for a framed panel's axis. */
export function axisTicks(colors: PlotColors) {
  return {
    ticks: 'outside' as const,
    ticklen: 5,
    tickcolor: colors.frame,
    minor: { ticks: 'outside' as const, ticklen: 3, tickcolor: colors.frame, showgrid: false },
  };
}

/** A thin border around the panel of axes `x` and `y` (e.g. 'x', 'y2'), as a
 *  shape in their domains: it holds still under zoom, and frames a panel
 *  whose axes run along only two of its sides. */
export function panelFrame(x: string, y: string, colors: PlotColors) {
  return {
    type: 'rect' as const,
    xref: `${x} domain`,
    yref: `${y} domain`,
    x0: 0, x1: 1, y0: 0, y1: 1,
    line: { color: colors.frame, width: 1 },
    fillcolor: 'rgba(0,0,0,0)',
    layer: 'above' as const,
  };
}

// Common emission lines with rest wavelengths in microns
// Colors assigned as rainbow from blue (short λ) to red (long λ)
// Rest wavelengths in vacuum (microns), matching pipeline templates.py.
// JWST measures in vacuum — optical/NIR lines converted from air via SDSS formula.
// gratingOnly: if true, only shown for non-PRISM gratings (blended with neighbor at PRISM resolution)
export const EMISSION_LINES = [
  { name: 'Lyα',      wave: 0.1215670, color: '#6366f1' },                     // indigo-500 (shortest)
  { name: 'NV₁',      wave: 0.1238821, color: '#818cf8', gratingOnly: true },  // indigo-400
  { name: 'NV₂',      wave: 0.1242804, color: '#818cf8', gratingOnly: true },  // indigo-400
  { name: 'SiII₁',    wave: 0.1260422, color: '#a78bfa', gratingOnly: true },  // violet-400
  { name: 'SiII₂',    wave: 0.1264730, color: '#a78bfa', gratingOnly: true },  // violet-400
  { name: 'SiIV₁',    wave: 0.1393755, color: '#7c3aed', gratingOnly: true },  // violet-700
  { name: 'OIV]₁',    wave: 0.1397232, color: '#6d28d9', gratingOnly: true },  // violet-800
  { name: 'OIV]₂',    wave: 0.1399780, color: '#6d28d9', gratingOnly: true },  // violet-800
  { name: 'SiIV₂',    wave: 0.1402770, color: '#7c3aed', gratingOnly: true },  // violet-700
  { name: 'NIV]',     wave: 0.1486496, color: '#5b21b6', gratingOnly: true },  // violet-900
  { name: 'CIV₁',     wave: 0.1548187, color: '#4f46e5', gratingOnly: true },  // indigo-600
  { name: 'CIV',      wave: 0.1549480, color: '#4f46e5' },                     // indigo-600 (centroid)
  { name: 'CIV₂',     wave: 0.1550772, color: '#4f46e5', gratingOnly: true },  // indigo-600
  { name: 'OIII]₁',   wave: 0.1660809, color: '#3730a3', gratingOnly: true },  // indigo-800
  { name: 'OIII]₂',   wave: 0.1666150, color: '#3730a3', gratingOnly: true },  // indigo-800
  { name: 'NIII]₁',   wave: 0.1746823, color: '#1e40af', gratingOnly: true },  // blue-800
  { name: 'NIII]₂',   wave: 0.1748656, color: '#1e40af', gratingOnly: true },  // blue-800
  { name: 'AlIII₁',   wave: 0.1854716, color: '#1e3a8a', gratingOnly: true },  // blue-900
  { name: 'AlIII₂',   wave: 0.1862790, color: '#1e3a8a', gratingOnly: true },  // blue-900
  { name: 'SiIII]',   wave: 0.1892030, color: '#1d4ed8', gratingOnly: true },  // blue-700
  { name: 'CIII]',    wave: 0.1908734, color: '#4338ca' },                     // indigo-700
  { name: 'MgII',     wave: 0.2799942, color: '#2563eb' },                     // blue-600
  { name: '[NeV]',    wave: 0.3426440, color: '#1d4ed8', gratingOnly: true },  // blue-700
  { name: '[OII]',    wave: 0.3728484, color: '#0ea5e9' },                     // sky-500
  { name: '[NeIII]₁', wave: 0.3869860, color: '#0284c7', gratingOnly: true },  // sky-600
  { name: '[NeIII]₂', wave: 0.3968593, color: '#0284c7', gratingOnly: true },  // sky-600 (λ3967)
  { name: 'Hε',       wave: 0.3971200, color: '#0891b2', gratingOnly: true },  // cyan-600
  { name: 'Hδ',       wave: 0.4102892, color: '#06b6d4' },                     // cyan-500
  { name: 'Hγ',       wave: 0.4341692, color: '#14b8a6' },                     // teal-500
  { name: '[OIII]',   wave: 0.4364437, color: '#0d9488' },                     // teal-600 (auroral; 22Å from Hγ)
  { name: 'HeII',     wave: 0.4686000, color: '#059669', gratingOnly: true },  // emerald-600
  { name: 'Hβ',       wave: 0.4862692, color: '#10b981' },                     // emerald-500
  { name: '[OIII]₁',  wave: 0.4960296, color: '#22c55e' },                     // green-500
  { name: '[OIII]₂',  wave: 0.5008241, color: '#84cc16' },                     // lime-500
  { name: 'HeI',      wave: 0.5877255, color: '#a3e635' },                     // lime-400
  { name: '[OI]',     wave: 0.6302050, color: '#ca8a04', gratingOnly: true },  // yellow-600
  { name: '[NII]',    wave: 0.6549860, color: '#facc15', gratingOnly: true },  // yellow-400 (λ6549)
  { name: 'Hα',       wave: 0.6564635, color: '#eab308' },                     // yellow-500
  { name: '[NII]',    wave: 0.6585282, color: '#f59e0b', gratingOnly: true },  // amber-500 (λ6585; 20Å from Hα)
  { name: '[SII]₁',   wave: 0.6718298, color: '#f97316' },                     // orange-500
  { name: '[SII]₂',   wave: 0.6732671, color: '#ef4444', gratingOnly: true },  // red-500 (15Å from [SII]₁)
  { name: '[ArIII]',  wave: 0.7137770, color: '#c2410c', gratingOnly: true },  // orange-700
  { name: '[SIII]₁',  wave: 0.9071095, color: '#e11d48' },                     // rose-600
  { name: '[SIII]₂',  wave: 0.9533721, color: '#be123c' },                     // rose-700
  { name: 'Paδ',      wave: 1.0049700, color: '#9d174d', gratingOnly: true },  // rose-800
  { name: 'HeI',      wave: 1.0833315, color: '#a21caf' },                     // fuchsia-700
  { name: 'Paγ',      wave: 1.0941090, color: '#c026d3' },                     // fuchsia-600 (108Å from HeI)
  { name: 'Paβ',      wave: 1.2821600, color: '#dc2626' },                     // red-600
  { name: 'Paα',      wave: 1.8756100, color: '#b91c1c' },                     // red-700 (longest)
];

/**
 * Convert f_nu to f_lambda
 *
 * f_λ = f_ν * c / λ²
 *
 * Where:
 * - f_nu is in μJy (1 μJy = 10^-29 erg/s/cm²/Hz)
 * - wavelength is in μm
 * - f_λ is in erg/s/cm²/Å
 *
 * With c = 2.998e10 cm/s and λ in μm (1 μm = 10^-4 cm):
 * f_λ = f_ν * 10^-29 * 2.998e10 / (λ_μm * 10^-4)² / 10^8 (to convert /cm to /Å)
 * f_λ = f_ν * 2.998e-19 / λ_μm²
 *
 * @param fnuValue - Flux in μJy
 * @param wavelength - Wavelength in μm
 * @returns Flux in erg/s/cm²/Å
 */
export function convertToFlambda(fnuValue: number, wavelength: number): number {
  return fnuValue * 2.998e-19 / (wavelength * wavelength);
}

/**
 * Get flux label for plot axis based on unit
 */
export function getFluxLabel(unit: FluxUnit): string {
  return unit === 'fnu' ? 'fν (μJy)' : 'fλ (erg/s/cm²/Å)';
}

const SUPERSCRIPT: Record<string, string> = {
  '-': '⁻', '0': '⁰', '1': '¹', '2': '²', '3': '³', '4': '⁴', '5': '⁵', '6': '⁶', '7': '⁷', '8': '⁸', '9': '⁹',
};

/**
 * The power of ten an fλ axis is labelled in, so its ticks read 1–10 rather
 * than 3e-19: from the 99th percentile of |fλ|, which a few noise spikes don't move.
 */
export function flambdaExponent(values: ArrayLike<number | null>): number {
  const abs: number[] = [];
  for (let i = 0; i < values.length; i++) {
    const v = values[i];
    if (v !== null && Number.isFinite(v) && v !== 0) abs.push(Math.abs(v));
  }
  if (abs.length === 0) return -20;
  abs.sort((a, b) => a - b);
  return Math.floor(Math.log10(abs[Math.min(abs.length - 1, Math.floor(0.99 * abs.length))]));
}

/** The 1-D flux axis's label; fλ carries its power of ten (flambdaExponent). */
export function fluxAxisLabel(unit: FluxUnit, exponent: number): string {
  if (unit === 'fnu') return 'fν [μJy]';
  const power = String(exponent).split('').map((c) => SUPERSCRIPT[c] ?? c).join('');
  return `fλ [10${power} erg s⁻¹ cm⁻² Å⁻¹]`;
}

/**
 * Get hover label for flux based on unit
 */
export function getHoverLabel(unit: FluxUnit): string {
  return unit === 'fnu' ? 'fν' : 'fλ';
}

/** Force a #RRGGBB color to a specific HSL lightness, preserving hue + saturation. */
export function withLightness(hex: string, lightness: number): string {
  const m = /^#([0-9a-f]{6})$/i.exec(hex);
  if (!m) return hex;
  const n = parseInt(m[1], 16);
  const r = ((n >> 16) & 0xff) / 255;
  const g = ((n >> 8) & 0xff) / 255;
  const b = (n & 0xff) / 255;
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const l0 = (max + min) / 2;
  let h = 0;
  let s = 0;
  if (max !== min) {
    const d = max - min;
    s = l0 > 0.5 ? d / (2 - max - min) : d / (max + min);
    switch (max) {
      case r: h = ((g - b) / d + (g < b ? 6 : 0)); break;
      case g: h = (b - r) / d + 2; break;
      case b: h = (r - g) / d + 4; break;
    }
    h /= 6;
  }
  const l = Math.max(0, Math.min(1, lightness));
  const hue2rgb = (p: number, q: number, t: number) => {
    if (t < 0) t += 1;
    if (t > 1) t -= 1;
    if (t < 1 / 6) return p + (q - p) * 6 * t;
    if (t < 1 / 2) return q;
    if (t < 2 / 3) return p + (q - p) * (2 / 3 - t) * 6;
    return p;
  };
  const q = l < 0.5 ? l * (1 + s) : l + s - l * s;
  const p = 2 * l - q;
  const nr = Math.round(hue2rgb(p, q, h + 1 / 3) * 255);
  const ng = Math.round(hue2rgb(p, q, h) * 255);
  const nb = Math.round(hue2rgb(p, q, h - 1 / 3) * 255);
  const hexByte = (c: number) => c.toString(16).padStart(2, '0');
  return `#${hexByte(nr)}${hexByte(ng)}${hexByte(nb)}`;
}

/**
 * Format an exposure time in seconds as a short human-readable string.
 * Thresholds pick the coarsest useful unit: hours for ≥1h, minutes for ≥1m.
 */
export function formatExposureTime(seconds: number | null | undefined): string {
  if (seconds == null) return '—';
  if (seconds >= 3600) return `${(seconds / 3600).toFixed(1)}hr`;
  if (seconds >= 60) return `${Math.round(seconds / 60)}min`;
  return `${Math.round(seconds)}s`;
}

/** Per-spectrum lightness rungs around the target color. Index 0 = base color
 *  unmodified; subsequent rungs alternate lighter / darker so siblings stay
 *  visually distinct against any background. Used by the sidebar checkboxes
 *  AND the comparison-plot trace colors so they line up as a true legend. */
const SPECTRUM_LIGHTNESS_RUNGS: (number | null)[] = [null, 0.68, 0.32, 0.82, 0.18, 0.55, 0.42];

export function getSpectrumShade(targetColor: string, index: number): string {
  const rung = SPECTRUM_LIGHTNESS_RUNGS[
    Math.min(index, SPECTRUM_LIGHTNESS_RUNGS.length - 1)
  ];
  return rung == null ? targetColor : withLightness(targetColor, rung);
}

/**
 * Calculate observed wavelengths for emission lines at given redshift
 * and filter to visible range. For PRISM, grating-only lines are excluded.
 */
export function getVisibleEmissionLines(
  redshift: number,
  waveMin: number,
  waveMax: number,
  grating?: string
) {
  const isPrism = !grating || grating === 'PRISM';
  return EMISSION_LINES
    .filter(line => !isPrism || !line.gratingOnly)
    .map(line => ({
      ...line,
      observedWave: line.wave * (1 + redshift),
    }))
    .filter(line => line.observedWave >= waveMin && line.observedWave <= waveMax);
}

/** Samples left out at each end by computeYRange; divide by the bin size of a binned spectrum. */
export const EDGE_TRIM = 20;

/**
 * Compute a smart y-axis range for spectrum plots.
 *
 * Uses model (if available) or high-SNR data points to determine
 * a range that highlights real spectral features rather than noisy outliers.
 *
 * @returns A [yMin, yMax] tuple, or undefined to let Plotly auto-scale.
 */
export function computeYRange(
  flux: number[],
  fluxErr: (number | null)[],
  options?: {
    modelFlux?: (number | null)[] | null;
    modelWave?: (number | null)[] | null;
    dataWave?: number[];
    edgeTrim?: number;
  }
): [number, number] | undefined {
  const edgeTrim = options?.edgeTrim ?? EDGE_TRIM;

  // Edge trimming
  const start = edgeTrim;
  const end = flux.length - edgeTrim;
  if (end - start < 10) return undefined;

  let rangeMin: number;
  let rangeMax: number;

  const modelFlux = options?.modelFlux;
  const modelWave = options?.modelWave;
  const dataWave = options?.dataWave;

  if (modelFlux && modelWave && modelFlux.length > 0 && dataWave) {
    // Path A: Model available — use model points within trimmed data wavelength range
    const trimmedWaveMin = dataWave[start];
    const trimmedWaveMax = dataWave[end - 1];

    const filteredModelFlux: number[] = [];
    for (let i = 0; i < modelWave.length; i++) {
      const w = modelWave[i];
      const f = modelFlux[i];
      // Null samples (non-finite in the FITS) carry no range information —
      // comparing them would coerce null to 0 and drag the range to zero.
      if (w !== null && f !== null && w >= trimmedWaveMin && w <= trimmedWaveMax) {
        filteredModelFlux.push(f);
      }
    }

    if (filteredModelFlux.length === 0) return undefined;

    rangeMin = filteredModelFlux[0];
    rangeMax = filteredModelFlux[0];
    for (let i = 1; i < filteredModelFlux.length; i++) {
      if (filteredModelFlux[i] < rangeMin) rangeMin = filteredModelFlux[i];
      if (filteredModelFlux[i] > rangeMax) rangeMax = filteredModelFlux[i];
    }
  } else {
    // Path B: Data only — use high-SNR pixels or percentile fallback
    const hasErrors = fluxErr.slice(start, end).some(e => e !== null && e > 0);

    if (hasErrors) {
      // Collect valid errors to compute median
      const validErrors: number[] = [];
      for (let i = start; i < end; i++) {
        const err = fluxErr[i];
        if (err !== null && err > 0) validErrors.push(err);
      }

      if (validErrors.length < 5) return undefined;

      validErrors.sort((a, b) => a - b);
      const medianErr = validErrors[Math.floor(validErrors.length / 2)];

      // Keep pixels with reasonable errors (reject bad detector regions),
      // but don't filter by SNR — low-flux regions are legitimate
      const reliableFlux: number[] = [];
      for (let i = start; i < end; i++) {
        const err = fluxErr[i];
        if (err !== null && err > 0 && err < 3 * medianErr && isFinite(flux[i])) {
          reliableFlux.push(flux[i]);
        }
      }

      if (reliableFlux.length < 5) return undefined;

      reliableFlux.sort((a, b) => a - b);

      // MAD-based bounds: tight around the median, robust to noise
      const median = reliableFlux[Math.floor(reliableFlux.length / 2)];
      const deviations = reliableFlux.map(v => Math.abs(v - median));
      deviations.sort((a, b) => a - b);
      const mad = deviations[Math.floor(deviations.length / 2)];
      const madMin = median - 5 * mad;
      const madMax = median + 5 * mad;

      // Percentile bounds: safety net for bright features
      const pLow = reliableFlux[Math.floor(reliableFlux.length * 0.005)];
      const pHigh = reliableFlux[Math.floor(reliableFlux.length * 0.995)];

      // Hybrid: take the wider bound at each end
      rangeMin = Math.min(madMin, pLow);
      rangeMax = Math.max(madMax, pHigh);
    } else {
      // Fallback: 5th–95th percentile of trimmed flux
      const trimmedFlux = flux.slice(start, end).filter(v => isFinite(v));
      if (trimmedFlux.length < 5) return undefined;

      trimmedFlux.sort((a, b) => a - b);
      const p5 = trimmedFlux[Math.floor(trimmedFlux.length * 0.05)];
      const p95 = trimmedFlux[Math.floor(trimmedFlux.length * 0.95)];
      rangeMin = p5;
      rangeMax = p95;
    }
  }

  // Safety: degenerate or invalid range
  if (!isFinite(rangeMin) || !isFinite(rangeMax)) return undefined;
  const totalRange = rangeMax - rangeMin;
  if (totalRange <= 0) return undefined;

  // Additive padding (20% each side)
  return [rangeMin - 0.2 * totalRange, rangeMax + 0.2 * totalRange];
}

/**
 * Compute nicely-spaced rest-frame wavelength tick values (in Å)
 * for a given observed wavelength range (in μm).
 *
 * @param obsMin - Minimum observed wavelength in μm
 * @param obsMax - Maximum observed wavelength in μm
 * @param factor - Conversion factor: 10000 / (1 + z)
 * @param targetCount - Desired number of ticks (default 6)
 * @returns Array of nice round rest-frame wavelength values in Å
 */
export function computeNiceRestTicks(
  obsMin: number,
  obsMax: number,
  factor: number,
  targetCount = 6
): number[] {
  const restMin = obsMin * factor;
  const restMax = obsMax * factor;
  const range = restMax - restMin;
  if (range <= 0) return [];

  const roughStep = range / targetCount;
  const mag = Math.pow(10, Math.floor(Math.log10(roughStep)));
  const residual = roughStep / mag;
  let niceStep: number;
  if (residual <= 1.5) niceStep = mag;
  else if (residual <= 3.5) niceStep = 2 * mag;
  else if (residual <= 7.5) niceStep = 5 * mag;
  else niceStep = 10 * mag;

  const ticks: number[] = [];
  const start = Math.ceil(restMin / niceStep) * niceStep;
  for (let t = start; t <= restMax; t += niceStep) {
    ticks.push(parseFloat(t.toFixed(6)));
  }
  return ticks;
}

/**
 * Build the rest-frame wavelength (Å) axis: an overlay on the primary
 * observed-wavelength axis (`matches: 'x'`) whose array ticks relabel the
 * observed μm coordinates into rest-frame Å at the given redshift.
 */
export function buildRestFrameAxis(options: {
  redshift: number;
  /** Current observed-wavelength view in μm (zoomed or full range). */
  obsMin: number;
  obsMax: number;
  colors: PlotColors;
  domain?: [number, number];
  anchor?: string;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
}): any {
  const { redshift, obsMin, obsMax, colors, domain, anchor } = options;
  const factor = 10000 / (1 + redshift);
  const ticks = computeNiceRestTicks(obsMin, obsMax, factor);
  // minor ticks: fifths of the major step, quarters of a 2×10ⁿ one
  const minor: number[] = [];
  if (ticks.length >= 2) {
    const step = ticks[1]! - ticks[0]!;
    const lead = Math.round(step / Math.pow(10, Math.floor(Math.log10(step))));
    const m = step / (lead === 2 ? 4 : 5);
    for (let t = Math.ceil((obsMin * factor) / m) * m; t <= obsMax * factor; t += m) minor.push(t / factor);
  }
  return {
    overlaying: 'x' as const,
    side: 'top' as const,
    matches: 'x' as const, // range always slaved to the primary axis
    tickmode: 'array' as const,
    tickvals: ticks.map(å => å / factor),
    ticktext: ticks.map(å => `${parseFloat(å.toFixed(1))} Å`),
    ticks: 'outside' as const,
    ticklen: 5,
    tickcolor: colors.frame,
    minor: { tickmode: 'array' as const, tickvals: minor, ticks: 'outside' as const, ticklen: 3, tickcolor: colors.frame, showgrid: false },
    tickfont: { size: 11, color: colors.textSecondary },
    showgrid: false,
    zeroline: false,
    gridcolor: 'transparent',
    zerolinecolor: 'transparent',
    ...(domain ? { domain } : {}),
    ...(anchor ? { anchor } : {}),
  };
}

/**
 * Plotly only renders an axis referenced by at least one trace — this
 * invisible marker keeps the rest-frame overlay axis alive. Anchor it to a
 * fixed-range overlay y-axis (e.g. the emission-line axis) so it can never
 * influence autoscaling of the data axis.
 */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function buildRestFrameAxisActivationTrace(x0: number, xaxis: string, yaxis: string): any {
  return {
    x: [x0],
    y: [0],
    type: 'scatter' as const,
    mode: 'markers' as const,
    marker: { size: 0.1, opacity: 0 },
    hoverinfo: 'skip' as const,
    showlegend: false,
    xaxis,
    yaxis,
  };
}

/**
 * Create emission-line marker traces. Lines span the fixed [0, 1] range of a
 * hidden overlay y-axis (see buildEmissionLineOverlayAxis) so they never
 * affect autoscaling or double-click reset of the data axis.
 */
export function buildEmissionLineTraces(
  redshift: number,
  waveMin: number,
  waveMax: number,
  options: {
    /** Overlay y-axis id the lines are drawn on (e.g. 'y2', 'y4'). */
    yaxis: string;
    xaxis?: string;
    grating?: string;
    showlegend?: boolean;
  }
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
): any[] {
  const visibleLines = getVisibleEmissionLines(redshift, waveMin, waveMax, options.grating);
  return visibleLines.map(line => ({
    x: [line.observedWave, line.observedWave],
    y: [0, 1],
    type: 'scatter' as const,
    mode: 'lines' as const,
    name: line.name,
    // Keeps a legend choice across redshift changes. Plotly puts uids in CSS
    // selectors, so only [A-Za-z0-9_-] is safe.
    uid: `eline-${Math.round(line.wave * 1e7)}`,
    line: { color: line.color, width: 1.5, dash: 'dash' },
    hovertemplate: `${line.name}<br>λ_rest: ${line.wave.toFixed(4)} μm<br>λ_obs: ${line.observedWave.toFixed(4)} μm<extra></extra>`,
    showlegend: options.showlegend ?? false,
    legendgroup: 'emission_lines',
    ...(options.xaxis ? { xaxis: options.xaxis } : {}),
    yaxis: options.yaxis,
  }));
}

/** Hidden fixed-range [0, 1] overlay axis hosting emission-line traces. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function buildEmissionLineOverlayAxis(overlaying = 'y'): any {
  return {
    overlaying,
    range: [0, 1],
    autorange: false,
    fixedrange: true,
    showgrid: false,
    showticklabels: false,
    visible: false,
    zeroline: false,
  };
}


/**
 * The outline of a filled band (`fill: 'toself'`) between `upper` and `lower`:
 * one closed loop per run of finite samples, the loops separated by NaN,
 * which Plotly fills one by one. A single loop over the whole spectrum would
 * fill a wedge across every gap.
 */
export function bandOutline(
  x: number[],
  upper: number[],
  lower: number[],
): { x: number[]; y: number[] } {
  const ox: number[] = [];
  const oy: number[] = [];
  let start = -1;
  const close = (end: number) => {
    if (start < 0) return;
    if (ox.length) { ox.push(NaN); oy.push(NaN); }
    for (let i = start; i < end; i++) { ox.push(x[i]); oy.push(upper[i]); }
    for (let i = end - 1; i >= start; i--) { ox.push(x[i]); oy.push(lower[i]); }
    start = -1;
  };
  for (let i = 0; i < x.length; i++) {
    const ok = Number.isFinite(upper[i]) && Number.isFinite(lower[i]);
    if (ok && start < 0) start = i;
    if (!ok) close(i);
  }
  close(x.length);
  return { x: ox, y: oy };
}

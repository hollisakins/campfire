// The exposure map as the coverage panel draws it: reading a depth image
// (`expmap_<field>_<filter>.png`, written by `cfpipe <instrument> expmap`) and
// placing it, and a field's footprints and regions, on one tangent plane.
//
// A depth image is a PNG whose pixels are exposure times, in whole seconds,
// packed into the colour (R << 16 | G << 8 | B), rows north first. A `campfire`
// text chunk holds JSON that places it on the sky: `crval` (the tangent point,
// degrees), `crpix` (that point in the image's pixels, FITS convention:
// 1-based, y counted from the southern row) and `scale_arcsec`. A PNG without
// the chunk is a figure from an older pipeline, which is shown as an image.
//
// The panel's axes are tangent-plane offsets from `crval` in arcseconds:
// x east (so it is drawn reversed), y north.

export interface DepthMeta {
  version: number;
  crval: [number, number];
  crpix: [number, number];
  scale_arcsec: number;
  unit: string;
  texp_max_s?: number;
}

const PNG_SIGNATURE = [137, 80, 78, 71, 13, 10, 26, 10];
const CHUNK_KEYWORD = 'campfire';

/** The text of a PNG's `tEXt` chunk named `keyword`, or null when the bytes
 *  are not a PNG or have no such chunk. */
export function readPngText(bytes: Uint8Array, keyword: string): string | null {
  if (bytes.length < 8 || PNG_SIGNATURE.some((b, i) => bytes[i] !== b)) return null;
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  let at = 8;
  while (at + 12 <= bytes.length) {
    const length = view.getUint32(at);
    const type = String.fromCharCode(bytes[at + 4], bytes[at + 5], bytes[at + 6], bytes[at + 7]);
    const start = at + 8;
    if (start + length > bytes.length) return null;
    if (type === 'tEXt') {
      const body = bytes.subarray(start, start + length);
      const nul = body.indexOf(0);
      if (nul > 0 && latin1(body.subarray(0, nul)) === keyword) return latin1(body.subarray(nul + 1));
    }
    if (type === 'IDAT' || type === 'IEND') return null;   // text chunks come before the image
    at = start + length + 4;
  }
  return null;
}

function latin1(bytes: Uint8Array): string {
  let s = '';
  for (let i = 0; i < bytes.length; i++) s += String.fromCharCode(bytes[i]);
  return s;
}

/** Where a depth image sits on the sky, or null when the PNG is not one. */
export function readDepthMeta(bytes: Uint8Array): DepthMeta | null {
  const text = readPngText(bytes, CHUNK_KEYWORD);
  if (!text) return null;
  try {
    const m = JSON.parse(text) as Partial<DepthMeta>;
    const pair = (v: unknown): v is [number, number] =>
      Array.isArray(v) && v.length === 2 && v.every((x) => typeof x === 'number' && Number.isFinite(x));
    if (!pair(m.crval) || !pair(m.crpix) || typeof m.scale_arcsec !== 'number' || !(m.scale_arcsec > 0)) return null;
    return { version: m.version ?? 1, crval: m.crval, crpix: m.crpix, scale_arcsec: m.scale_arcsec, unit: m.unit ?? 's', texp_max_s: m.texp_max_s };
  } catch {
    return null;
  }
}

export interface DepthImage {
  meta: DepthMeta;
  width: number;
  height: number;
  /** Seconds per pixel, rows north first (as the image is stored). */
  seconds: Uint32Array;
}

/** Exposure times from the decoded RGBA pixels of a depth image. */
export function unpackSeconds(rgba: Uint8ClampedArray | Uint8Array, width: number, height: number): Uint32Array {
  const out = new Uint32Array(width * height);
  for (let i = 0, j = 0; i < out.length; i++, j += 4) out[i] = (rgba[j] << 16) | (rgba[j + 1] << 8) | rgba[j + 2];
  return out;
}

/** The heatmap of a depth image: log10 seconds, rows south first, null where
 *  there is no exposure, and the axis origin and step in arcseconds. */
export function depthHeatmap(img: DepthImage): { z: (number | null)[][]; x0: number; dx: number; y0: number; dy: number } {
  const { width: w, height: h, seconds, meta } = img;
  const z: (number | null)[][] = new Array(h);
  for (let j = 0; j < h; j++) {
    const row: (number | null)[] = new Array(w);
    const o = (h - 1 - j) * w;
    for (let i = 0; i < w; i++) { const v = seconds[o + i]; row[i] = v > 0 ? Math.log10(v) : null; }
    z[j] = row;
  }
  const s = meta.scale_arcsec;
  return { z, x0: -(1 - meta.crpix[0]) * s, dx: -s, y0: (1 - meta.crpix[1]) * s, dy: s };
}

/** Exposure time (s) of a depth image at a tangent-plane offset (arcsec, x east). */
export function secondsAt(img: DepthImage, x: number, y: number): number {
  const s = img.meta.scale_arcsec;
  const i = Math.round(-x / s + img.meta.crpix[0] - 1);
  const j = Math.round(y / s + img.meta.crpix[1] - 1);
  if (i < 0 || j < 0 || i >= img.width || j >= img.height) return 0;
  return img.seconds[(img.height - 1 - j) * img.width + i];
}

/** The offsets (arcsec) a depth image spans: [xmin, xmax, ymin, ymax]. */
export function depthExtent(img: DepthImage): [number, number, number, number] {
  const s = img.meta.scale_arcsec;
  const xa = -(0.5 - img.meta.crpix[0]) * s, xb = -(img.width + 0.5 - img.meta.crpix[0]) * s;
  return [Math.min(xa, xb), Math.max(xa, xb), (0.5 - img.meta.crpix[1]) * s, (img.height + 0.5 - img.meta.crpix[1]) * s];
}

const RAD = Math.PI / 180;
const ARCSEC = 3600 / RAD;

/** Gnomonic projection: [x east, y north] in arcseconds from the tangent point. */
export function skyToOffset(ra: number, dec: number, crval: readonly [number, number]): [number, number] {
  const d0 = crval[1] * RAD, d = dec * RAD, da = (ra - crval[0]) * RAD;
  const c = Math.sin(d0) * Math.sin(d) + Math.cos(d0) * Math.cos(d) * Math.cos(da);
  return [
    (Math.cos(d) * Math.sin(da) / c) * ARCSEC,
    ((Math.cos(d0) * Math.sin(d) - Math.sin(d0) * Math.cos(d) * Math.cos(da)) / c) * ARCSEC,
  ];
}

/** Inverse of skyToOffset: [ra, dec] in degrees. */
export function offsetToSky(x: number, y: number, crval: readonly [number, number]): [number, number] {
  const xi = x / ARCSEC, eta = y / ARCSEC, d0 = crval[1] * RAD;
  const den = Math.cos(d0) - eta * Math.sin(d0);
  const da = Math.atan2(xi, den);
  const ra = ((crval[0] + da / RAD) % 360 + 360) % 360;
  return [ra, Math.atan2((Math.sin(d0) + eta * Math.cos(d0)) * Math.cos(da), den) / RAD];
}

export type FieldRegion =
  | { name: string; center: [number, number]; radius_arcmin: number }
  | { name: string; polygon: [number, number][] };

/** A region's outline as a closed ring of offsets (arcsec). */
export function regionRing(region: FieldRegion, crval: readonly [number, number]): [number, number][] {
  if ('polygon' in region) {
    const ring = region.polygon.map(([ra, dec]) => skyToOffset(ra, dec, crval));
    return ring.length > 0 ? [...ring, ring[0]] : ring;
  }
  const [cx, cy] = skyToOffset(region.center[0], region.center[1], crval);
  const r = region.radius_arcmin * 60;
  const ring: [number, number][] = [];
  for (let k = 0; k <= 72; k++) { const a = (k / 72) * 2 * Math.PI; ring.push([cx + r * Math.cos(a), cy + r * Math.sin(a)]); }
  return ring;
}

/** The regions a `fields.regions` value holds, dropping anything malformed. */
export function parseRegions(value: unknown): FieldRegion[] {
  if (!Array.isArray(value)) return [];
  const pair = (v: unknown): v is [number, number] =>
    Array.isArray(v) && v.length === 2 && v.every((x) => typeof x === 'number' && Number.isFinite(x));
  const out: FieldRegion[] = [];
  for (const r of value as Record<string, unknown>[]) {
    if (!r || typeof r.name !== 'string') continue;
    if (pair(r.center) && typeof r.radius_arcmin === 'number' && r.radius_arcmin > 0) {
      out.push({ name: r.name, center: r.center, radius_arcmin: r.radius_arcmin });
    } else if (Array.isArray(r.polygon) && r.polygon.length >= 3 && r.polygon.every(pair)) {
      out.push({ name: r.name, polygon: r.polygon as [number, number][] });
    }
  }
  return out;
}

export interface InstrumentFootprint {
  /** Rings of [ra, dec] (degrees) outlining the instrument's coverage. */
  rings: [number, number][][];
  /** The colour range (s) the instrument's exposure maps share. */
  texpRange: [number, number] | null;
}

/** `fields.footprints`, per instrument token, dropping anything malformed. */
export function parseFootprints(value: unknown): Record<string, InstrumentFootprint> {
  const out: Record<string, InstrumentFootprint> = {};
  if (!value || typeof value !== 'object') return out;
  const pair = (v: unknown): v is [number, number] =>
    Array.isArray(v) && v.length === 2 && v.every((x) => typeof x === 'number' && Number.isFinite(x));
  for (const [instrument, raw] of Object.entries(value as Record<string, unknown>)) {
    const rec = raw as { rings?: unknown; texp_range_s?: unknown } | null;
    if (!rec || !Array.isArray(rec.rings)) continue;
    const rings = (rec.rings as unknown[]).filter((ring): ring is [number, number][] => Array.isArray(ring) && ring.length >= 3 && ring.every(pair));
    if (rings.length === 0) continue;
    const range = pair(rec.texp_range_s) && rec.texp_range_s[0] > 0 && rec.texp_range_s[1] > rec.texp_range_s[0] ? rec.texp_range_s : null;
    out[instrument] = { rings, texpRange: range };
  }
  return out;
}

/** An exposure time for people: `620 s`, `3.74 ks`, `125 ks`. */
export function formatExposure(seconds: number): string {
  if (!(seconds > 0)) return '–';
  if (seconds < 1000) return `${Math.round(seconds)} s`;
  const ks = seconds / 1000;
  return `${Number(ks.toPrecision(ks < 100 ? 3 : 4))} ks`;
}

/** Sexagesimal `hh:mm:ss.ss` (hours) or `±dd:mm:ss.s` (degrees). */
export function sexagesimal(degrees: number, hours: boolean, decimals: number): string {
  const negative = degrees < 0;
  const p = 10 ** decimals;
  const total = Math.round(Math.abs(hours ? degrees / 15 : degrees) * 3600 * p) / p;
  const a = Math.floor(total / 3600), m = Math.floor((total - a * 3600) / 60), s = total - a * 3600 - m * 60;
  const pad = (n: number) => String(n).padStart(2, '0');
  const sec = decimals > 0 ? s.toFixed(decimals).padStart(decimals + 3, '0') : pad(Math.round(s));
  return `${hours ? '' : negative ? '−' : '+'}${pad(a)}:${pad(m)}:${sec}`;
}

/** Tick positions (offsets, arcsec) and labels for one axis of the view. RA
 *  ticks step in seconds of time, Dec ticks in arcseconds; both are placed by
 *  the tangent point's local scale, which holds across a field. The step
 *  suits [lo, hi]; `margin` (a fraction of that span) carries the ticks on
 *  past each end, for a plot that may draw more than it was asked to. */
export function axisTicks(lo: number, hi: number, crval: readonly [number, number], axis: 'ra' | 'dec', margin = 0): { tickvals: number[]; ticktext: string[] } {
  const cosd = Math.cos(crval[1] * RAD);
  const toDeg = axis === 'ra' ? (x: number) => crval[0] + x / 3600 / cosd : (y: number) => crval[1] + y / 3600;
  const toOffset = axis === 'ra' ? (ra: number) => (ra - crval[0]) * 3600 * cosd : (dec: number) => (dec - crval[1]) * 3600;
  const steps = axis === 'ra'
    ? [0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 30, 60, 120, 300, 600].map((s) => s * 15)
    : [1, 2, 5, 10, 20, 30, 60, 120, 300, 600, 1200, 1800, 3600];
  const a = toDeg(Math.min(lo, hi)), b = toDeg(Math.max(lo, hi));
  const span = Math.abs(b - a) * 3600;
  const step = steps.find((s) => span / s <= 6) ?? steps[steps.length - 1];
  const decimals = axis === 'ra' && step < 15 ? 1 : 0;
  const tickvals: number[] = [], ticktext: string[] = [];
  const extra = Math.abs(b - a) * margin;
  for (let k = Math.ceil((Math.min(a, b) - extra) * 3600 / step); k <= Math.floor((Math.max(a, b) + extra) * 3600 / step); k++) {
    const v = (k * step) / 3600;
    tickvals.push(toOffset(v));
    ticktext.push(sexagesimal(v, axis === 'ra', decimals));
  }
  return { tickvals, ticktext };
}

/** Colour-bar ticks (log10 seconds) at 1, 2, 5 steps inside a range. */
export function exposureTicks(lo: number, hi: number): { tickvals: number[]; ticktext: string[] } {
  const tickvals: number[] = [], ticktext: string[] = [];
  for (let e = 0; e <= 7; e++) for (const m of [1, 2, 5]) {
    const v = m * 10 ** e, l = Math.log10(v);
    if (l >= lo - 1e-9 && l <= hi + 1e-9) { tickvals.push(l); ticktext.push(formatExposure(v)); }
  }
  return { tickvals, ticktext };
}

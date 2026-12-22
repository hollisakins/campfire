// A synthetic IFU spectrum for the plot harness: a disc whose line emission
// rotates (one side redshifted), on a turned grid with an unexposed corner,
// and its cube as a FITS file served by a patched `fetch` that honours Range,
// so the cube viewer reads it the way it reads a published file.
import type { SpectrumData } from '@/app/api/spectrum/route';
import { circleWeights } from '@/lib/cube/cube';

export const IFU_PATH = 'ifu_prism';
const NX = 25;
const NY = 23;
const NW = 420;
const SCALE = 0.1 / 3600;
const PA = 30;
const t = (PA * Math.PI) / 180;
const WCS = {
  crval: [150.1, 2.2] as [number, number],
  crpix: [13, 12] as [number, number],
  cd: [[-SCALE * Math.cos(t), SCALE * Math.sin(t)], [SCALE * Math.sin(t), SCALE * Math.cos(t)]] as [[number, number], [number, number]],
};
const PIXAR = 2.35e-13;
const UJY = PIXAR * 1e12;
const LINE = 0.6564635 * 3.2;   // Hα at z = 2.2

const wave = Array.from({ length: NW }, (_, i) => 0.6 + (4.7 * i) / (NW - 1));
const offFootprint = (x: number, y: number) => x + y < 6;

function value(w: number, y: number, x: number): number {
  if (offFootprint(x, y)) return NaN;
  const dx = x - 12;
  const dy = y - 11;
  const r2 = dx * dx + dy * dy;
  const cont = 0.02 * Math.exp(-r2 / 8) * (1 + 0.2 * wave[w]!);
  // rotation along +x: ±0.02 µm across the disc
  const centre = LINE * (1 + 0.004 * Math.tanh(dx / 3));
  const line = 0.6 * Math.exp(-r2 / 18) * Math.exp(-0.5 * ((wave[w]! - centre) / 0.015) ** 2);
  return cont + line;
}

let cubeCache: { sci: Float32Array; err: Float32Array } | null = null;
function cube() {
  if (cubeCache) return cubeCache;
  const sci = new Float32Array(NX * NY * NW);
  const err = new Float32Array(NX * NY * NW);
  let s = 12345;
  const rand = () => ((s = (s * 1103515245 + 12345) >>> 0) / 4294967296) - 0.5;
  for (let w = 0; w < NW; w++) for (let y = 0; y < NY; y++) for (let x = 0; x < NX; x++) {
    const i = (w * NY + y) * NX + x;
    const v = value(w, y, x);
    sci[i] = Number.isNaN(v) ? NaN : v + 0.004 * rand();
    err[i] = Number.isNaN(v) ? NaN : 0.002;
  }
  return (cubeCache = { sci, err });
}

const aperture = circleWeights(NX, NY, 12, 11, 2.5);

let spectrumCache: SpectrumData | null = null;
export function ifuSpectrum(): SpectrumData {
  return (spectrumCache ??= makeSpectrum());
}

function makeSpectrum(): SpectrumData {
  const { sci } = cube();
  const np = NX * NY;
  const fnu = wave.map((_, w) => {
    let f = 0;
    for (let p = 0; p < np; p++) if (aperture[p]! > 0) f += aperture[p]! * (Number.isNaN(sci[w * np + p]!) ? 0 : sci[w * np + p]!);
    return f * UJY;
  });
  const rows = <T,>(f: (x: number, y: number) => T) => Array.from({ length: NY }, (_, y) => Array.from({ length: NX }, (_, x) => f(x, y)));
  // white light as S/N: the grid is even, so Σ sci / (err √n)
  const white_snr = rows((x, y) => {
    if (offFootprint(x, y)) return null;
    let f = 0;
    for (let w = 0; w < NW; w++) f += sci[w * np + y * NX + x]!;
    return f / (0.002 * Math.sqrt(NW));
  });
  const npos = 21;
  const profile_pix = Array.from({ length: npos }, (_, j) => j - 10);
  return {
    mode: 'ifu',
    wave, fnu, fnu_err: wave.map(() => 0.01), n_spatial: npos, n_wave: NW,
    profile: profile_pix.map((p) => Math.exp(-0.5 * (p / 2) ** 2)),
    profile_fit: profile_pix.map((p) => (Math.abs(p) <= 2 ? 1 : 0)),
    profile_pix,
    snr_2d: profile_pix.map((p) => wave.map((w) => 30 * Math.exp(-0.5 * (p / 2) ** 2) * (1 + 10 * Math.exp(-0.5 * ((w - LINE) / 0.015) ** 2)))),
    ifu: {
      shape: [NY, NX], wcs: WCS, white_snr,
      srcmask: rows((x, y) => (offFootprint(x, y) ? 255 : (x - 12) ** 2 + (y - 11) ** 2 < 16 ? 1 : 0)),
      aperture: rows((x, y) => aperture[y * NX + x]!),
      slit: { pa: PA, half_width: 0.25, bin: 0.1 },
      target: { ra: WCS.crval[0], dec: WCS.crval[1], a: 0.25, b: 0.25, pa: 0 },
      aperture_corrected: false,
    },
  };
}

/** The spectrum file: PRIMARY, SCI and ERR, big-endian, 2880-byte blocks. */
function fitsFile(): Uint8Array {
  const card = (k: string, v: string | number) => `${k.padEnd(8)}= ${String(v).padStart(20)}`.padEnd(80);
  const header = (cards: string[]) => {
    const text = [...cards, 'END'.padEnd(80)].join('');
    return new TextEncoder().encode(text.padEnd(Math.ceil(text.length / 2880) * 2880));
  };
  const cubeHeader = (name: string) => header([
    card('XTENSION', "'IMAGE   '"), card('BITPIX', -32), card('NAXIS', 3), card('NAXIS1', NX), card('NAXIS2', NY),
    card('NAXIS3', NW), card('PCOUNT', 0), card('GCOUNT', 1), card('EXTNAME', `'${name.padEnd(8)}'`),
    card('BUNIT', "'MJy/sr  '"), card('PIXAR_SR', PIXAR),
  ]);
  const data = (a: Float32Array) => {
    const out = new Uint8Array(Math.ceil((a.length * 4) / 2880) * 2880);
    const dv = new DataView(out.buffer);
    a.forEach((v, i) => dv.setFloat32(i * 4, v, false));
    return out;
  };
  const { sci, err } = cube();
  const parts = [header([card('SIMPLE', 'T'), card('BITPIX', 8), card('NAXIS', 0)]), cubeHeader('SCI'), data(sci), cubeHeader('ERR'), data(err)];
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let o = 0;
  for (const p of parts) { out.set(p, o); o += p.length; }
  return out;
}

/** Serve the cube at /api/spectrum/fits (`resolve=1`: no delivery front). */
export function mockCubeRoute(delay = 0) {
  const real = window.fetch.bind(window);
  let file: Uint8Array | null = null;
  window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input instanceof Request ? input.url : input);
    if (!url.includes('/api/spectrum/fits')) return real(input, init);
    if (url.includes('resolve=1')) return new Response(JSON.stringify({ url: null }), { headers: { 'Content-Type': 'application/json' } });
    file ??= fitsFile();
    const bytes = file;
    const m = /bytes=(\d+)-(\d+)/.exec(new Headers(init?.headers).get('Range') ?? '');
    if (!m) return new Response(bytes.slice(), { status: 200 });
    const body = bytes.slice(Number(m[1]), Math.min(bytes.length, Number(m[2]) + 1));
    // in pieces, so the progress bar moves
    const stream = new ReadableStream<Uint8Array>({
      async start(ctl) {
        const step = 1 << 18;
        for (let i = 0; i < body.length; i += step) {
          if (delay) await new Promise((r) => setTimeout(r, delay));
          ctl.enqueue(body.slice(i, i + step));
        }
        ctl.close();
      },
    });
    return new Response(stream, { status: 206 });
  };
}

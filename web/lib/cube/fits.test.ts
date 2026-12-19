import { describe, it, expect, vi, afterEach } from 'vitest';
import { fetchCube, dataUnitBytes } from './fits';
import { parseFitsHeader } from '@/lib/fits/fits-header';

/** One header of `cards` (key → raw value), END-terminated, padded to 2880. */
function header(cards: Record<string, string | number>): Uint8Array {
  const lines = Object.entries(cards).map(([k, v]) => `${k.padEnd(8)}= ${String(v).padStart(20)}`.padEnd(80));
  lines.push('END'.padEnd(80));
  const text = lines.join('').padEnd(Math.ceil(lines.length / 36) * 2880);
  return new TextEncoder().encode(text);
}

function pad(bytes: Uint8Array): Uint8Array {
  const out = new Uint8Array(Math.ceil(bytes.length / 2880) * 2880);
  out.set(bytes);
  return out;
}

function bigEndian(values: number[]): Uint8Array {
  const out = new Uint8Array(values.length * 4);
  const dv = new DataView(out.buffer);
  values.forEach((v, i) => dv.setFloat32(i * 4, v, false));
  return out;
}

/** PRIMARY, SPEC1D (a table), SCI and ERR (2 × 2 × 3 cubes), DQ. */
function specFile(): { bytes: Uint8Array; sci: number[]; err: number[] } {
  const n = 2 * 2 * 3;
  const sci = Array.from({ length: n }, (_, i) => (i === 5 ? NaN : i * 1.5 - 3));
  const err = Array.from({ length: n }, (_, i) => 0.1 * (i + 1));
  const cube = (name: string, unit = "'MJy/sr  '") => header({
    XTENSION: "'IMAGE   '", BITPIX: -32, NAXIS: 3, NAXIS1: 2, NAXIS2: 2, NAXIS3: 3, PCOUNT: 0, GCOUNT: 1,
    EXTNAME: `'${name}'`, BUNIT: unit, PIXAR_SR: 2.35e-13,
  });
  const parts = [
    header({ SIMPLE: 'T', BITPIX: 8, NAXIS: 0 }),
    header({ XTENSION: "'BINTABLE'", BITPIX: 8, NAXIS: 2, NAXIS1: 16, NAXIS2: 3, PCOUNT: 0, GCOUNT: 1, EXTNAME: "'SPEC1D  '" }),
    pad(new Uint8Array(48).fill(7)),
    cube('SCI     '), pad(bigEndian(sci)),
    cube('ERR     '), pad(bigEndian(err)),
    header({ XTENSION: "'IMAGE   '", BITPIX: 32, NAXIS: 3, NAXIS1: 2, NAXIS2: 2, NAXIS3: 3, EXTNAME: "'DQ      '" }),
  ];
  const bytes = new Uint8Array(parts.reduce((a, p) => a + p.length, 0));
  let off = 0;
  for (const p of parts) { bytes.set(p, off); off += p.length; }
  return { bytes, sci, err };
}

/** A fetch that serves byte ranges of `bytes`, in small chunks. */
function rangeServer(bytes: Uint8Array, honourRange = true) {
  return vi.fn(async (_url: string, init?: RequestInit) => {
    const range = new Headers(init?.headers).get('Range');
    const m = range && /bytes=(\d+)-(\d+)/.exec(range);
    if (!m || !honourRange) return new Response(bytes.slice(), { status: 200 });
    const start = Number(m[1]);
    const end = Math.min(Number(m[2]), bytes.length - 1);
    const body = bytes.slice(start, end + 1);
    const stream = new ReadableStream({
      start(ctl) {
        for (let i = 0; i < body.length; i += 1000) ctl.enqueue(body.slice(i, i + 1000));
        ctl.close();
      },
    });
    return new Response(stream, { status: 206 });
  });
}

afterEach(() => vi.unstubAllGlobals());

describe('fetchCube', () => {
  it('reads SCI and ERR by range, with progress, values bit for bit', async () => {
    const { bytes, sci, err } = specFile();
    vi.stubGlobal('fetch', rangeServer(bytes));
    const progress: number[] = [];
    const c = await fetchCube('https://x/spec.fits', { onProgress: (l, t) => progress.push(l / t) });
    expect([c.nx, c.ny, c.nw, c.bunit, c.pixarSr]).toEqual([2, 2, 3, 'MJy/sr', 2.35e-13]);
    expect(Array.from(c.sci).map((v) => (Number.isNaN(v) ? 'nan' : v))).toEqual(
      sci.map((v) => (Number.isNaN(v) ? 'nan' : Math.fround(v))));
    expect(Array.from(c.err)).toEqual(err.map(Math.fround));
    expect(progress.at(-1)).toBe(1);
  });

  it('refuses a server that ignores the range for the data', async () => {
    const { bytes } = specFile();
    vi.stubGlobal('fetch', rangeServer(bytes, false));
    await expect(fetchCube('https://x/spec.fits')).rejects.toThrow(/ignored the byte range/);
  });
});

it('sizes a table HDU with its heap', () => {
  const h = parseFitsHeader(header({ XTENSION: "'BINTABLE'", BITPIX: 8, NAXIS: 2, NAXIS1: 16, NAXIS2: 3, PCOUNT: 100, GCOUNT: 1 }), 0);
  expect(dataUnitBytes(h)).toBe(148);
});

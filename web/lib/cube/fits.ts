/**
 * Read an IFU cube's `SCI` and `ERR` out of a published spectrum file
 * (`<obs>_<grating>_<filter>_<id>_spec.fits`, written by the pipeline's
 * `nirspec/ifu/spectrum.py`) by HTTP range, without the rest of the file.
 *
 * Headers are walked HDU by HDU from small windows (PRIMARY, SPEC1D, SCI,
 * then ERR's header behind SCI's data); the two data blocks, which sit next
 * to each other with only ERR's header between them, then come in one range
 * request, streamed so the caller can show progress. FITS float32 is
 * big-endian: each block is byte-swapped in place. The values are the file's,
 * NaN included; nothing is rescaled.
 */

import { parseFitsHeader, IncompleteHeaderError, padToBlock, type FitsHeader } from '@/lib/fits/fits-header';

export interface CubeArrays {
  /** SCI, row-major (channel, y, x), in the file's units (`bunit`). */
  sci: Float32Array;
  err: Float32Array;
  nx: number;
  ny: number;
  nw: number;
  bunit: string;
  /** Solid angle of a spaxel (sr), from `PIXAR_SR`; null when absent. */
  pixarSr: number | null;
}

interface Hdu {
  header: FitsHeader;
  extname: string | undefined;
  /** absolute byte offsets */
  dataStart: number;
  dataBytes: number;
  next: number;
}

const WINDOW = 64 * 1024;
const MAX_WINDOW = 4 * 1024 * 1024;
const MAX_HDUS = 16;

/** Bytes of an HDU's data unit (FITS 4.0 §4.4.1.1, with PCOUNT and GCOUNT). */
export function dataUnitBytes(header: FitsHeader): number {
  const naxis = header.getInt('NAXIS') ?? 0;
  if (naxis === 0) return 0;
  let n = 1;
  for (let a = 1; a <= naxis; a++) n *= header.getInt(`NAXIS${a}`) ?? 0;
  const bitpix = Math.abs(header.getInt('BITPIX') ?? 0);
  return (bitpix / 8) * (header.getInt('GCOUNT') ?? 1) * ((header.getInt('PCOUNT') ?? 0) + n);
}

async function rangeBytes(url: string, start: number, end: number, signal?: AbortSignal): Promise<Uint8Array> {
  const resp = await fetch(url, { headers: { Range: `bytes=${start}-${end}` }, signal });
  if (!(resp.status === 206 || resp.status === 200)) {
    throw new Error(`FITS range fetch failed: HTTP ${resp.status}`);
  }
  const buf = new Uint8Array(await resp.arrayBuffer());
  // a server that ignores Range answers 200 with the whole file
  return resp.status === 200 ? buf.subarray(start, end + 1) : buf;
}

async function hduAt(url: string, offset: number, signal?: AbortSignal): Promise<Hdu> {
  for (let bytes = WINDOW; ; bytes *= 4) {
    const win = await rangeBytes(url, offset, offset + bytes - 1, signal);
    try {
      const header = parseFitsHeader(win, 0);
      const dataBytes = dataUnitBytes(header);
      const dataStart = offset + header.dataStart;
      return { header, extname: header.getString('EXTNAME'), dataStart, dataBytes, next: dataStart + padToBlock(dataBytes) };
    } catch (e) {
      // a short window: grow it, unless the file itself ended
      if (e instanceof IncompleteHeaderError && bytes < MAX_WINDOW && win.length === bytes) continue;
      throw e;
    }
  }
}

/** Byte-swap a big-endian float32 block in place and view it as Float32Array. */
export function bigEndianFloat32(bytes: Uint8Array): Float32Array {
  for (let i = 0; i + 3 < bytes.length; i += 4) {
    const b0 = bytes[i]!;
    const b1 = bytes[i + 1]!;
    bytes[i] = bytes[i + 3]!;
    bytes[i + 1] = bytes[i + 2]!;
    bytes[i + 2] = b1;
    bytes[i + 3] = b0;
  }
  return new Float32Array(bytes.buffer, bytes.byteOffset, bytes.length / 4);
}

function cubeShape(h: Hdu, name: string): [number, number, number] {
  const header = h.header;
  if (header.getInt('BITPIX') !== -32 || header.getInt('NAXIS') !== 3 || header.has('ZIMAGE')) {
    throw new Error(`${name} is not an uncompressed float32 cube`);
  }
  return [header.requireInt('NAXIS1'), header.requireInt('NAXIS2'), header.requireInt('NAXIS3')];
}

/** Read `length` bytes of a streamed response into one buffer, reporting progress. */
async function readStream(resp: Response, length: number, onProgress?: (loaded: number) => void): Promise<Uint8Array> {
  const out = new Uint8Array(length);
  if (!resp.body) {
    out.set(new Uint8Array(await resp.arrayBuffer()).subarray(0, length));
    onProgress?.(length);
    return out;
  }
  const reader = resp.body.getReader();
  let off = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    const take = Math.min(value.length, length - off);
    out.set(value.subarray(0, take), off);
    off += take;
    onProgress?.(off);
    if (off >= length) {
      await reader.cancel().catch(() => {});
      break;
    }
  }
  if (off < length) throw new Error(`Short cube read: got ${off} of ${length} bytes`);
  return out;
}

/**
 * Fetch SCI and ERR from the spectrum file at `url` (a Range-capable,
 * CORS-readable address). `onProgress(loaded, total)` follows the data
 * transfer, the bulk of the bytes.
 */
export async function fetchCube(
  url: string,
  opts: { signal?: AbortSignal; onProgress?: (loaded: number, total: number) => void } = {},
): Promise<CubeArrays> {
  const { signal, onProgress } = opts;
  let off = 0;
  let sci: Hdu | null = null;
  for (let i = 0; i < MAX_HDUS && !sci; i++) {
    const hdu = await hduAt(url, off, signal);
    if (hdu.extname === 'SCI') sci = hdu;
    off = hdu.next;
  }
  if (!sci) throw new Error('No SCI extension in the spectrum file');
  const err = await hduAt(url, sci.next, signal);
  if (err.extname !== 'ERR') throw new Error(`Expected ERR after SCI, found ${err.extname ?? 'an unnamed HDU'}`);
  const [nx, ny, nw] = cubeShape(sci, 'SCI');
  const errShape = cubeShape(err, 'ERR');
  if (errShape.join() !== [nx, ny, nw].join()) throw new Error('SCI and ERR differ in shape');

  const start = sci.dataStart;
  const end = err.dataStart + err.dataBytes - 1;
  const total = end - start + 1;
  const resp = await fetch(url, { headers: { Range: `bytes=${start}-${end}` }, signal });
  if (resp.status !== 206) {
    resp.body?.cancel().catch(() => {});
    throw new Error(resp.status === 200 ? 'The file server ignored the byte range' : `Cube fetch failed: HTTP ${resp.status}`);
  }
  const bytes = await readStream(resp, total, (loaded) => onProgress?.(loaded, total));
  const n = nx * ny * nw * 4;
  return {
    sci: bigEndianFloat32(bytes.subarray(0, n)),
    err: bigEndianFloat32(bytes.subarray(err.dataStart - start, err.dataStart - start + n)),
    nx, ny, nw,
    bunit: sci.header.getString('BUNIT') ?? '',
    pixarSr: sci.header.getFloat('PIXAR_SR') ?? null,
  };
}

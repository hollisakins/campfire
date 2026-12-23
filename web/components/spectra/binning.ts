/**
 * Binning of a drawn 1-D spectrum. Display only: downloads, the 2-D panel,
 * the fits and everything measured stay at the native sampling.
 *
 * Bins are fixed groups of `size` samples of the spectrum's own grid, so two
 * spectra on one grid bin alike. Each is the inverse-variance weighted mean of
 * its valid samples in fν, with that mean's error; samples without an error
 * count only in a bin that has no errors at all (a plain mean, no error). A
 * bin with no valid sample is a gap.
 */

export const BIN_SIZES = [1, 2, 4, 8, 16] as const;
export type BinSize = (typeof BIN_SIZES)[number];

export interface Samples {
  wave: number[];
  fnu: (number | null)[];
  err: (number | null)[];
}

const valid = (v: number | null | undefined): v is number => v !== null && v !== undefined && Number.isFinite(v);

export function binSpectrum(wave: number[], fnu: (number | null)[], err: (number | null)[] | null, size: BinSize): Samples {
  if (size === 1) return { wave, fnu, err: err ?? fnu.map(() => null) };
  const out: Samples = { wave: [], fnu: [], err: [] };
  const push = (w: number, f: number | null, e: number | null) => { out.wave.push(w); out.fnu.push(f); out.err.push(e); };

  // The bin before, while it holds data: its last sample's wavelength and its values.
  let open: { end: number; f: number; e: number | null } | null = null;
  // A run of bins is drawn from its first sample to its last, not from the
  // first bin's center to the last one's, which would cut half a bin off.
  const close = () => { if (open) push(open.end, open.f, open.e); open = null; };

  for (let start = 0; start < wave.length; start += size) {
    const used: number[] = [];
    let weighted = false;
    for (let i = start; i < Math.min(start + size, wave.length); i++) {
      if (!valid(fnu[i])) continue;
      const e = err?.[i];
      const hasError = valid(e) && e > 0;
      if (hasError && !weighted) { weighted = true; used.length = 0; }
      if (hasError || !weighted) used.push(i);
    }
    if (used.length === 0) {
      close();
      push(wave[start], null, null);
      continue;
    }
    let sumW = 0;
    let sumWF = 0;
    let sumWave = 0;
    for (const i of used) {
      const w = weighted ? 1 / err![i]! ** 2 : 1;
      sumW += w;
      sumWF += w * fnu[i]!;
      sumWave += wave[i];
    }
    const f = sumWF / sumW;
    const e = weighted ? 1 / Math.sqrt(sumW) : null;
    if (!open) push(wave[used[0]], f, e);
    push(sumWave / used.length, f, e);
    open = { end: wave[used[used.length - 1]], f, e };
  }
  close();
  return out;
}

/**
 * Binning of a drawn 1-D spectrum. Display only: downloads, the 2-D panel,
 * the fits and everything measured stay at the native sampling.
 *
 * Bins are fixed groups of `size` samples of the spectrum's own grid, so two
 * spectra on one grid bin alike. Each is the inverse-variance weighted mean of
 * its samples in fν, with that mean's error; samples without an error count
 * only in a bin that has no errors at all (a plain mean, no error).
 *
 * Missing samples stay a gap at every bin size, however few they are: a bin
 * ends at one and another starts after it, so flux is never averaged or drawn
 * across a gap the unbinned plot shows.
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

  let i = 0;
  while (i < wave.length) {
    if (!valid(fnu[i])) {
      close();
      push(wave[i], null, null);
      while (i < wave.length && !valid(fnu[i])) i++;
      continue;
    }
    const samples: number[] = [];
    const end = (Math.floor(i / size) + 1) * size;
    for (; i < Math.min(end, wave.length) && valid(fnu[i]); i++) samples.push(i);
    const withError = samples.filter((j) => { const e = err?.[j]; return valid(e) && e > 0; });
    const weighted = withError.length > 0;
    const used = weighted ? withError : samples;
    let sumW = 0;
    let sumWF = 0;
    let sumWave = 0;
    for (const j of used) {
      const w = weighted ? 1 / err![j]! ** 2 : 1;
      sumW += w;
      sumWF += w * fnu[j]!;
      sumWave += wave[j];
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

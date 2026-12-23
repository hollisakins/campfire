import { describe, expect, it } from 'vitest';
import { binSpectrum } from './binning';

describe('binSpectrum', () => {
  it('leaves the native sampling alone', () => {
    const wave = [1, 2, 3];
    const fnu = [1, null, 3];
    const err = [1, null, 1];
    expect(binSpectrum(wave, fnu, err, 1)).toEqual({ wave, fnu, err });
  });

  it('weights by inverse variance and carries the error of the mean', () => {
    // weights 1 and 1/4: (1*2 + 7/4) / 1.25 = 3, error sqrt(1 / 1.25)
    const s = binSpectrum([1, 2], [2, 7], [1, 2], 2);
    expect(s.fnu).toEqual([3, 3, 3]);
    expect(s.err[1]).toBeCloseTo(Math.sqrt(0.8), 12);
  });

  it('beats the noise down by the square root of the bin size', () => {
    const n = 16;
    const s = binSpectrum(Array.from({ length: n }, (_, i) => i), Array(n).fill(5), Array(n).fill(0.4), 16);
    expect(s.fnu[1]).toBeCloseTo(5, 12);
    expect(s.err[1]).toBeCloseTo(0.1, 12);
  });

  it('draws a run from its first sample to its last, whatever the bin size', () => {
    const wave = Array.from({ length: 10 }, (_, i) => 1 + i / 10);
    const s = binSpectrum(wave, wave.map((w) => w * 2), wave.map(() => 1), 4);
    expect(s.wave[0]).toBe(wave[0]);
    expect(s.wave[s.wave.length - 1]).toBe(wave[9]);
    expect(s.wave).toEqual([...s.wave].sort((a, b) => a - b));
  });

  it('keeps a gap, and does not let it into the bins beside it', () => {
    //            |--- bin ---|  |-- empty --|  |--- bin ---|
    const fnu = [1, 1, null, null, null, null, null, null, 9, 9, 9, 9];
    const err = fnu.map((f) => (f === null ? null : 1));
    const s = binSpectrum(fnu.map((_, i) => i), fnu, err, 4);
    expect(s.fnu.filter((f) => f === null)).toHaveLength(1);
    expect(new Set(s.fnu)).toEqual(new Set([1, null, 9]));
    // two samples in the first bin, four in the last
    expect(s.err[0]).toBeCloseTo(1 / Math.sqrt(2), 12);
    expect(s.err[s.err.length - 1]).toBeCloseTo(0.5, 12);
    // the first bin ends at its last sample, not where its missing ones were
    expect(s.wave[s.fnu.indexOf(null) - 1]).toBe(1);
  });

  it('keeps a gap narrower than a bin, and averages nothing across it', () => {
    const one = binSpectrum([1, 2, 3, 4], [1, null, null, 9], [1, null, null, 1], 4);
    expect(one.fnu).toEqual([1, 1, 1, null, 9, 9, 9]);
    expect(one.wave).toEqual([1, 1, 1, 2, 4, 4, 4]);

    // a gap across the edge of two bins, filling neither
    const fnu = [1, 1, 1, null, null, 9, 9, 9];
    const two = binSpectrum(fnu.map((_, i) => i), fnu, fnu.map((f) => (f === null ? null : 1)), 4);
    expect(two.fnu.filter((f) => f === null)).toHaveLength(1);
    expect(new Set(two.fnu)).toEqual(new Set([1, null, 9]));
    expect(two.err[0]).toBeCloseTo(1 / Math.sqrt(3), 12);
  });

  it('ignores a sample without an error beside samples that have one', () => {
    const s = binSpectrum([1, 2, 3, 4], [100, 2, 2, NaN], [null, 1, 1, 1], 4);
    expect(s.fnu[1]).toBe(2);
    expect(s.wave[1]).toBe(2.5);
  });

  it('takes a plain mean, with no error, of a spectrum without errors', () => {
    const s = binSpectrum([1, 2], [1, 3], null, 2);
    expect(s.fnu).toEqual([2, 2, 2]);
    expect(s.err).toEqual([null, null, null]);
  });
});

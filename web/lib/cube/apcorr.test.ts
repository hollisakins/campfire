import { describe, expect, it } from 'vitest';
import { apertureCorrection, corrected, hasApcorr } from './apcorr';

// aperture_correction([0.6, 1.8, 2.9, 5.3], r) from the pipeline
// (pipeline/campfire_pipeline/nirspec/ifu/apcorr.py). If its curves change,
// regenerate apcorr.json (scripts/sync_apcorr.py) and these.
const PIPELINE: Record<string, number[]> = {"0.1": [2.23246543, 2.14616975, 2.33606145, 3.00350783], "0.11": [2.0217957, 1.92867133, 2.08132182, 2.61714511], "0.15": [1.50309389, 1.36859257, 1.47728904, 1.76360094], "0.19": [1.31624073, 1.21587077, 1.27464896, 1.45596679], "0.25": [1.20331933, 1.13572022, 1.15509462, 1.28210939], "0.33": [1.13418922, 1.09175961, 1.09825808, 1.15646396], "0.47": [1.05962002, 1.0525718, 1.05375604, 1.05980572], "0.5": [1.04874917, 1.04711034, 1.0469135, 1.05642053]};

describe('apertureCorrection', () => {
  it.each(Object.entries(PIPELINE))('is the pipeline\'s at r = %s', (r, want) => {
    const got = apertureCorrection([0.6, 1.8, 2.9, 5.3], Number(r));
    want.forEach((v, i) => expect(got[i]).toBeCloseTo(v, 6));
  });

  it('has no value off the curves', () => {
    expect(hasApcorr(0.09) || hasApcorr(0.51)).toBe(false);
    expect(Array.from(apertureCorrection([2], 0.6))).toEqual([NaN]);
    expect(Array.from(apertureCorrection([0.5, 5.4], 0.25))).toEqual([NaN, NaN]);
  });

  it('scales flux and error alike', () => {
    const s = corrected({ fnu: Float64Array.from([2, NaN]), err: Float64Array.from([1, NaN]) }, [1.8, 2.9], 0.25);
    expect(s.fnu[0]! / s.err[0]!).toBeCloseTo(2);
    expect(s.fnu[0]).toBeGreaterThan(2);
    expect(s.fnu[1]).toBeNaN();
  });
});

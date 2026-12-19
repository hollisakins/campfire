import { describe, it, expect } from 'vitest';
import { apertureRegion, displayLimits, slitOutline, spectrumCsv } from './display';
import { pixToSky, spaxelScale, type CubeWcs } from './wcs';

const S = 0.1 / 3600;
const northUp: CubeWcs = { crval: [53, -27], crpix: [1, 1], cd: [[-S, 0], [0, S]] };

describe('displayLimits', () => {
  const data = Float32Array.from({ length: 1001 }, (_, i) => (i === 7 ? NaN : i));
  it('takes percentiles, extremes or zscale of the finite values', () => {
    expect(displayLimits(data, 'minmax')).toEqual([0, 1000]);
    const [lo, hi] = displayLimits(data, 'p99')!;
    expect(lo).toBeCloseTo(5, 0);
    expect(hi).toBeCloseTo(995, 0);
    expect(displayLimits(data, 'zscale')).not.toBeNull();
  });
  it('widens a flat image and gives up on an empty one', () => {
    expect(displayLimits(new Float32Array([2, 2]), 'minmax')).toEqual([1, 3]);
    expect(displayLimits(new Float32Array([NaN]), 'p99')).toBeNull();
  });
});

it('outlines a slit along the position angle', () => {
  // PA 0 runs north: +y in a north-up frame
  const c = slitOutline(northUp, 5, 5, 0, 0.1, 4);
  const xs = c.map((p) => p[0]);
  const ys = c.map((p) => p[1]);
  expect(Math.max(...ys) - Math.min(...ys)).toBeCloseTo(8);
  expect(Math.max(...xs) - Math.min(...xs)).toBeCloseTo(2);
});

it('writes a spectrum as CSV and an aperture as a region', () => {
  const csv = spectrumCsv([1, 2], { fnu: Float64Array.from([1.5, NaN]), err: Float64Array.from([0.25, NaN]) }, ['note']);
  expect(csv.split('\n')).toEqual(['# note', 'wave_um,fnu_ujy,fnu_err_ujy', '1,1.5,0.25', '2,,', '']);
  const reg = apertureRegion(northUp, 3, 4, 2.5);
  const { ra, dec } = pixToSky(northUp, 3, 4);
  expect(reg).toContain(`circle(${ra.toFixed(7)},${dec.toFixed(7)},${Number((2.5 * spaxelScale(northUp)).toFixed(4))}")`);
});

it('outlines a region of spaxels', async () => {
  const { regionEdges } = await import('./display');
  // a 2 × 1 block: 6 edges, none between the two
  const e = regionEdges(3, 3, (p) => p === 4 || p === 5);
  expect(e.length).toBe(6);
  expect(e).not.toContainEqual([1.5, 0.5, 1.5, 1.5]);
});

it('keeps pin colors clear of the spectrum accent', async () => {
  const { pinColors } = await import('./display');
  const orange = pinColors('#e2581d');
  expect(orange).not.toContain('#ef4444');
  expect(orange).toHaveLength(5);
  expect(pinColors('#2563eb')).not.toContain('#2563eb');
  expect(pinColors('#2563eb')).toContain('#ef4444');
});

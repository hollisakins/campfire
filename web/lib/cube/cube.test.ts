import { describe, it, expect } from 'vitest';
import {
  bandMean, bandMinusContinuum, bandMinusContinuumSnr, bandSnr, channelOf, channelWidths, circleWeights, makeCube, pseudo2d, sideBands,
  slitBins, spaxelSpectrum, weightedSpectrum, type Cube,
} from './cube';
import { pixToSky, skyToPix, positionAngle, pixelDirection, spaxelScale, type CubeWcs } from './wcs';

const SCALE = 0.1 / 3600;
/** 30° east of north along +y: the cube is turned, as a real one is. */
function turned(pa = 30): CubeWcs {
  const t = (pa * Math.PI) / 180;
  // pixel +x points to PA+90 (east-ish turned), +y to PA; RA axis flips sign
  return {
    crval: [53.1, -27.8], crpix: [6, 6],
    cd: [[-SCALE * Math.cos(t), SCALE * Math.sin(t)], [SCALE * Math.sin(t), SCALE * Math.cos(t)]],
  };
}

function cube(
  nx: number, ny: number, nw: number, f: (w: number, y: number, x: number) => number, e = 1, wcs = turned(),
  wave = Array.from({ length: nw }, (_, i) => 1 + i * 0.01),
): Cube {
  const sci = new Float32Array(nx * ny * nw);
  const err = new Float32Array(nx * ny * nw).fill(e);
  for (let w = 0; w < nw; w++) for (let y = 0; y < ny; y++) for (let x = 0; x < nx; x++) sci[(w * ny + y) * nx + x] = f(w, y, x);
  return makeCube({ sci, err, nx, ny, nw, bunit: 'MJy/sr', pixarSr: 1e-12 }, wave, wcs);
}

describe('wcs', () => {
  it('round-trips pixels through the sky and knows its orientation', () => {
    const w = turned(30);
    const s = pixToSky(w, 2.3, 7.9);
    const [x, y] = skyToPix(w, s.ra, s.dec);
    expect(x).toBeCloseTo(2.3, 6);
    expect(y).toBeCloseTo(7.9, 6);
    expect(spaxelScale(w)).toBeCloseTo(0.1, 9);
    expect(positionAngle(w, 0, 1)).toBeCloseTo(30, 6);
    const [dx, dy] = pixelDirection(w, 30);
    expect(dx).toBeCloseTo(0, 6);
    expect(dy).toBeCloseTo(1, 6);
  });
});

describe('cube images', () => {
  const c = cube(4, 3, 10, (w, y, x) => (w >= 4 && w <= 5 ? 10 : 1) + x, 0.5);

  it('averages a band and gives its S/N', () => {
    expect(bandMean(c, [4, 5])[1 * 4 + 2]).toBeCloseTo(12);
    expect(bandMean(c, [0, 9])[0]).toBeCloseTo((2 * 10 + 8) / 10);
    // two channels of 11: 22 / sqrt(2 · 0.25)
    expect(bandSnr(c, [4, 5])[1]).toBeCloseTo(22 / Math.sqrt(0.5));
  });

  it('weights channels by their width on an uneven grid', () => {
    // channels that widen, as the prism's do from 0.6 to 1.5 µm
    const wave = [1.0, 1.15, 1.45];
    expect(Array.from(channelWidths(wave))).toEqual([0.15, 0.225, 0.3].map((v) => expect.closeTo(v, 12)));
    const u = cube(1, 1, 3, (w) => [1, 2, 4][w]!, 1, turned(), wave);
    const dw = channelWidths(wave);
    const integral = 1 * dw[0]! + 2 * dw[1]! + 4 * dw[2]!;
    expect(bandMean(u, [0, 2])[0]).toBeCloseTo(integral / (dw[0]! + dw[1]! + dw[2]!));
    expect(bandSnr(u, [0, 2])[0]).toBeCloseTo(integral / Math.hypot(dw[0]!, dw[1]!, dw[2]!));
  });

  it('subtracts the continuum of the side bands, clipped to the cube', () => {
    expect(sideBands(c, [4, 5], 1, 2)).toEqual([[1, 2], [7, 8]]);
    expect(bandMinusContinuum(c, [4, 5], 1, 2)[3]).toBeCloseTo(9);
    // at the edge only one side band is left
    expect(bandMinusContinuum(c, [0, 1], 0, 2)[0]).toBeCloseTo(0);

    // its S/N carries the continuum's error: σ² = 0.5²/2 (line) + (0.5²/2 + 0.5²/2) / 2² (two side bands)
    expect(bandMinusContinuumSnr(c, [4, 5], 1, 2)[3]).toBeCloseTo(9 / (0.5 * Math.sqrt(0.75)));
  });

  it('skips missing values', () => {
    const holed = cube(2, 1, 3, (w) => (w === 1 ? NaN : 3));
    expect(bandMean(holed, [0, 2])[0]).toBe(3);
    expect(Number.isNaN(bandMean(holed, [1, 1])[0]!)).toBe(true);
  });
});

describe('cube spectra', () => {
  it('reads a spaxel in µJy', () => {
    const c = cube(3, 3, 2, (w, y, x) => x + 10 * y + 100 * w);
    const s = spaxelSpectrum(c, 1, 2);
    expect(Array.from(s.fnu)).toEqual([21, 121]);
    expect(Array.from(s.err)).toEqual([1, 1]);
  });

  it('sums weights with the coverage correction and cut, errors in quadrature', () => {
    const c = cube(2, 1, 3, (w, _y, x) => (w === 1 && x === 1 ? NaN : 2));
    const wts = new Float32Array([1, 1]);
    const s = weightedSpectrum(c, wts, 0.5);
    expect(s.fnu[0]).toBeCloseTo(4);
    expect(s.err[0]).toBeCloseTo(Math.SQRT2);
    // half the weight left: scaled up by 2
    expect(s.fnu[1]).toBeCloseTo(4);
    expect(s.err[1]).toBeCloseTo(2);
    expect(Number.isNaN(weightedSpectrum(c, wts, 0.8).fnu[1])).toBe(true);
  });

  it('weights a circle by its area', () => {
    const w = circleWeights(21, 21, 10, 10, 5, 16);
    expect(w.reduce((a, b) => a + b, 0)).toBeCloseTo(Math.PI * 25, 0);
    expect(w[10 * 21 + 10]).toBe(1);
    expect(w[0]).toBe(0);
  });
});

describe('pseudo-slit', () => {
  it('bins along the position angle, one spaxel long, centred on the point', () => {
    const w = turned(30);
    // along PA 30 is +y in this frame: bins are the rows, the slit one spaxel wide
    const bins = slitBins(11, 11, w, 5, 5, 30, 0.05);
    expect(bins.pos.length).toBe(11);
    expect(bins.pos[5]).toBeCloseTo(0);
    expect(bins.pos[6]! - bins.pos[5]!).toBeCloseTo(0.1);
    const mid = bins.weights[5]!;
    expect(mid.reduce((a, b) => a + b, 0)).toBeCloseTo(1);
    expect(mid[5 * 11 + 5]).toBeCloseTo(1);
    // the bin one step toward the PA is the next row up
    expect(bins.weights[6]![6 * 11 + 5]).toBeCloseTo(1);
  });

  it('draws a flat cube as a flat 2-D spectrum and centres on the aperture', () => {
    const c = cube(11, 11, 5, () => 1, 0.5);
    const bins = slitBins(11, 11, c.wcs, 5, 5, 30, 0.15);
    const ap = circleWeights(11, 11, 5, 5, 1.5);
    const p = pseudo2d(c, bins, ap);
    expect(p.snr_2d.length).toBe(bins.pos.length);
    // a bin 3 spaxels wide: 3 / sqrt(3 · 0.25)
    expect(p.snr_2d[5]![0]).toBeCloseTo(3 / Math.sqrt(0.75), 1);
    expect(p.profile_pix[5]).toBeCloseTo(0);
    expect(Math.max(...p.profile_fit)).toBe(1);
    expect(p.profile_fit[0]).toBe(0);
  });
});

it('finds the channel nearest a wavelength', () => {
  expect(channelOf([1, 1.1, 1.2], 1.14)).toBe(1);
});

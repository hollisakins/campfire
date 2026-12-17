import { describe, expect, it } from 'vitest';
import {
  axisTicks, depthExtent, depthHeatmap, exposureTicks, formatExposure, offsetToSky, parseFootprints,
  parseRegions, readDepthMeta, readPngText, regionRing, secondsAt, sexagesimal, skyToOffset, unpackSeconds,
  type DepthImage,
} from './expmap-depth';

/** A PNG's bytes as far as the reader goes: the signature, text chunks, IEND. */
function png(texts: Record<string, string>): Uint8Array {
  const parts: number[] = [137, 80, 78, 71, 13, 10, 26, 10];
  const chunk = (type: string, body: number[]) => {
    parts.push((body.length >>> 24) & 255, (body.length >>> 16) & 255, (body.length >>> 8) & 255, body.length & 255);
    parts.push(...[...type].map((c) => c.charCodeAt(0)), ...body, 0, 0, 0, 0);
  };
  chunk('IHDR', new Array(13).fill(0));
  for (const [k, v] of Object.entries(texts)) chunk('tEXt', [...[...k].map((c) => c.charCodeAt(0)), 0, ...[...v].map((c) => c.charCodeAt(0))]);
  chunk('IEND', []);
  return new Uint8Array(parts);
}

const META = { version: 1, unit: 's', crval: [332.9366, -3.8258], crpix: [3, 2], scale_arcsec: 2 };

describe('a depth image', () => {
  it('names its place on the sky in a text chunk', () => {
    const bytes = png({ Software: 'x', campfire: JSON.stringify(META) });
    expect(readPngText(bytes, 'campfire')).toBe(JSON.stringify(META));
    expect(readDepthMeta(bytes)).toMatchObject({ crval: [332.9366, -3.8258], crpix: [3, 2], scale_arcsec: 2 });
  });

  it('is told from a figure, which has no such chunk', () => {
    expect(readDepthMeta(png({ Software: 'matplotlib' }))).toBeNull();
    expect(readDepthMeta(new Uint8Array([1, 2, 3]))).toBeNull();
    expect(readDepthMeta(png({ campfire: '{"crval":[1,2]}' }))).toBeNull();
    expect(readDepthMeta(png({ campfire: 'not json' }))).toBeNull();
  });

  // 4 x 3 pixels, rows north first; the tangent point is pixel (3, 2) in FITS
  // terms: the third column, the second row from the south.
  const seconds = unpackSeconds(new Uint8Array([
    0, 0, 0, 255, 0, 0, 0, 255, 0, 0, 9, 255, 0, 0, 0, 255,        // north row
    0, 0, 0, 255, 0, 3, 232, 255, 1, 0, 0, 255, 0, 0, 0, 255,      // middle: 1000 s, 65536 s
    0, 0, 7, 255, 0, 0, 0, 255, 0, 0, 0, 255, 0, 0, 0, 255,        // south row
  ]), 4, 3);
  const img: DepthImage = { meta: { ...META, crval: [332.9366, -3.8258], crpix: [3, 2] }, width: 4, height: 3, seconds };

  it('holds whole seconds in its colour', () => {
    expect([...seconds]).toEqual([0, 0, 9, 0, 0, 1000, 65536, 0, 7, 0, 0, 0]);
  });

  it('is read at an offset from the tangent point, east to the left', () => {
    expect(secondsAt(img, 0, 0)).toBe(65536);       // the tangent point
    expect(secondsAt(img, 2, 0)).toBe(1000);        // one pixel east
    expect(secondsAt(img, 0, 2)).toBe(9);           // one pixel north
    expect(secondsAt(img, 4, -2)).toBe(7);          // south-east corner
    expect(secondsAt(img, 40, 0)).toBe(0);          // off the image
  });

  it('becomes a heatmap with the south row first and no value where there is no exposure', () => {
    const h = depthHeatmap(img);
    expect(h.z[0][0]).toBeCloseTo(Math.log10(7));
    expect(h.z[1][1]).toBeCloseTo(3);
    expect(h.z[2][2]).toBeCloseTo(Math.log10(9));
    expect(h.z[0][1]).toBeNull();
    // pixel centres: column i at x0 + i dx, row j at y0 + j dy
    expect(h.x0 + 2 * h.dx).toBeCloseTo(0);
    expect(h.y0 + 1 * h.dy).toBeCloseTo(0);
    expect(depthExtent(img)).toEqual([-3, 5, -3, 3]);
  });
});

describe('the tangent plane', () => {
  const crval: [number, number] = [150.1, 2.2];

  it('puts east at positive x and north at positive y, in arcseconds', () => {
    const [x, y] = skyToOffset(150.1 + 1 / 3600 / Math.cos(2.2 * Math.PI / 180), 2.2 + 2 / 3600, crval);
    expect(x).toBeCloseTo(1, 3);
    expect(y).toBeCloseTo(2, 3);
  });

  it('inverts', () => {
    const [ra, dec] = offsetToSky(...skyToOffset(150.4, 2.05, crval), crval);
    expect(ra).toBeCloseTo(150.4, 9);
    expect(dec).toBeCloseTo(2.05, 9);
  });

  it('draws a circle region at its radius and closes a polygon', () => {
    const ring = regionRing({ name: 'c', center: [150.1, 2.2], radius_arcmin: 1 }, crval);
    for (const [x, y] of ring) expect(Math.hypot(x, y)).toBeCloseTo(60, 6);
    const poly = regionRing({ name: 'p', polygon: [[150.1, 2.2], [150.2, 2.2], [150.2, 2.3]] }, crval);
    expect(poly).toHaveLength(4);
    expect(poly[3]).toEqual(poly[0]);
  });

  it('labels axes in sexagesimal at even steps', () => {
    const dec = axisTicks(-300, 300, [150.1, 2.0], 'dec');
    expect(dec.ticktext).toContain('+02:00:00');
    expect(dec.tickvals[dec.ticktext.indexOf('+02:00:00')]).toBeCloseTo(0);
    expect(dec.tickvals.length).toBeGreaterThanOrEqual(3);
    expect(dec.tickvals.length).toBeLessThanOrEqual(7);
    const ra = axisTicks(-300, 300, [150.0, 0], 'ra');
    expect(ra.ticktext).toContain('10:00:00');
    expect(sexagesimal(-3.8258, false, 1)).toBe('−03:49:32.9');
    expect(sexagesimal(332.9366, true, 2)).toBe('22:11:44.78');
  });
});

describe('what the database holds', () => {
  it('keeps well-formed regions and footprints and drops the rest', () => {
    expect(parseRegions([
      { name: 'a', center: [1, 2], radius_arcmin: 3 },
      { name: 'b', polygon: [[1, 1], [2, 1], [2, 2]] },
      { name: 'c', polygon: [[1, 1]] }, { center: [1, 2], radius_arcmin: 3 }, null,
    ])).toEqual([
      { name: 'a', center: [1, 2], radius_arcmin: 3 },
      { name: 'b', polygon: [[1, 1], [2, 1], [2, 2]] },
    ]);
    expect(parseRegions(null)).toEqual([]);
    expect(parseFootprints({
      nircam: { rings: [[[1, 1], [2, 1], [2, 2]]], texp_range_s: [400, 3300] },
      miri: { rings: [[[1, 1]]] }, acswfc: { rings: 'x' }, wfc3ir: null,
    })).toEqual({ nircam: { rings: [[[1, 1], [2, 1], [2, 2]]], texpRange: [400, 3300] } });
    expect(parseFootprints(undefined)).toEqual({});
  });
});

describe('exposure times', () => {
  it('read as seconds or kiloseconds', () => {
    expect(formatExposure(620.4)).toBe('620 s');
    expect(formatExposure(3736)).toBe('3.74 ks');
    expect(formatExposure(20000)).toBe('20 ks');
    expect(formatExposure(125400)).toBe('125.4 ks');
    expect(formatExposure(0)).toBe('–');
  });

  it('tick the colour bar at 1, 2 and 5', () => {
    expect(exposureTicks(Math.log10(400), Math.log10(3301)).ticktext).toEqual(['500 s', '1 ks', '2 ks']);
  });
});

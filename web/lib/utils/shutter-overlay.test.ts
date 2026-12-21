import { describe, it, expect } from 'vitest';
import { computeShutterRects, shutterCorners, shutterOutline, type ShutterGeometry } from './shutter-overlay';

const RA = 53.1;
const DEC = -27.8;
const cosDec = Math.cos((DEC * Math.PI) / 180);
/** (East, North) arcsec offsets of a sky point from (RA, DEC). */
const offset = (p: { ra: number; dec: number }) => [(p.ra - RA) * 3600 * cosDec, (p.dec - DEC) * 3600];

describe('shutterOutline', () => {
  it('is the four corners of a rectangle', () => {
    expect(shutterOutline(RA, DEC, 30, 0.2, 0.46)).toEqual(shutterCorners(RA, DEC, 30, 0.2, 0.46));
  });

  it('puts the height diameter of an ellipse along the position angle', () => {
    const pa = 70;
    const pts = shutterOutline(RA, DEC, pa, 0.4, 0.8, 'ellipse').map(offset);
    expect(pts).toHaveLength(64);
    const along = [Math.sin((pa * Math.PI) / 180), Math.cos((pa * Math.PI) / 180)];
    const across = [along[1], -along[0]];
    for (const [e, n] of pts) {
      const u = (e * across[0] + n * across[1]) / 0.2;
      const v = (e * along[0] + n * along[1]) / 0.4;
      expect(u * u + v * v).toBeCloseTo(1, 9);
    }
    // the farthest point lies 0.4" along the position angle
    const far = pts.reduce((a, p) => (Math.hypot(...p) > Math.hypot(...a) ? p : a));
    expect(Math.abs(far[0] * along[0] + far[1] * along[1])).toBeCloseTo(0.4, 3);
  });
});

describe('computeShutterRects', () => {
  const row = (over: Partial<ShutterGeometry>): ShutterGeometry => ({
    target_name: 'obs_1', ra: RA, dec: DEC, position_angle: 70, shutter_state: 'source', ...over,
  });

  it('carries the shape and leaves an IFU field unfilled', () => {
    const rects = computeShutterRects(
      [
        row({ shape: 'ellipse', aperture_width_arcsec: 0.4, aperture_height_arcsec: 0.8 }),
        row({ shutter_state: 'field', aperture_width_arcsec: 3.9, aperture_height_arcsec: 4 }),
        row({ shutter_state: 'open' }),
      ],
      RA, DEC, 3.2, 320, 'obs_1',
    );
    expect(rects.map((r) => r.shape)).toEqual(['ellipse', 'rect', 'rect']);
    expect(rects[0]).toMatchObject({ width: 40, height: 80, rotation: -70, fill: '#00ff00' });
    expect(rects[1]).toMatchObject({ fill: 'none', fillOpacity: 0, stroke: '#00ff00' });
    expect(rects[2].fillOpacity).toBeGreaterThan(0);
  });
});

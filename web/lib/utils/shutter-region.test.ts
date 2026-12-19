import { describe, it, expect } from 'vitest';
import { formatDs9Region, type ShutterRow } from './shutter-region';

const row = (over: Partial<ShutterRow>): ShutterRow => ({
  target_name: 'obs_g_1', source_id: 1, ra: 53, dec: -30, position_angle: 45, shutter_idx: 1,
  dither_id: 0, shutter_state: 'open', observation: 'obs_g', ...over,
});

describe('formatDs9Region', () => {
  // the same rows and lines as python/tests/test_imaging.py
  it('writes each row at its own size, an IFU aperture as an ellipse', () => {
    const text = formatDs9Region(
      [
        row({ shutter_idx: 0, shutter_state: 'source', shape: 'ellipse', aperture_width_arcsec: 0.4, aperture_height_arcsec: 0.8 }),
        row({ shutter_state: 'field', shape: 'rect', aperture_width_arcsec: 3.93, aperture_height_arcsec: 4.0273 }),
        row({ target_name: 'obs_b_7', source_id: 7, observation: 'obs_b', ra: 3.5001 }),
      ],
      'obs_g_1',
    );
    const regions = text.split('\n').filter((l) => /^(box|ellipse)\(/.test(l)).map((l) => l.split(' #')[0]);
    expect(regions).toEqual([
      'ellipse(53.0000000,-30.0000000,0.2",0.4",45.0000)',
      'box(53.0000000,-30.0000000,3.93",4.0273",45.0000)',
      'box(3.5001000,-30.0000000,0.22",0.46",45.0000)',
    ]);
    expect(text).not.toContain('Shutter dimensions');
  });
});

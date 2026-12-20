import { describe, expect, it } from 'vitest';
import { colorscaleLut } from './colorscale2d';

describe('colorscaleLut', () => {
  it('runs from the first stop to the last', () => {
    const lut = colorscaleLut('Viridis');
    expect(Array.from(lut.slice(0, 3))).toEqual([0x44, 0x01, 0x54]);
    expect(Array.from(lut.slice(-3))).toEqual([0xfd, 0xe7, 0x25]);
  });

  it('interpolates between stops, rgb() stops too', () => {
    const lut = colorscaleLut('Greys', 3);
    expect(Array.from(lut)).toEqual([0, 0, 0, 128, 128, 128, 255, 255, 255]);
  });
});

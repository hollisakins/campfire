import { describe, expect, it } from 'vitest';
import { bandOutline } from './plotting-utils';

describe('bandOutline', () => {
  it('closes one loop per finite run, separated by NaN', () => {
    const { x, y } = bandOutline([1, 2, 3, 4, 5], [2, 3, NaN, 5, 6], [0, 1, NaN, 3, 4]);
    expect(x).toEqual([1, 2, 2, 1, NaN, 4, 5, 5, 4]);
    expect(y).toEqual([2, 3, 1, 0, NaN, 5, 6, 4, 3]);
  });
});

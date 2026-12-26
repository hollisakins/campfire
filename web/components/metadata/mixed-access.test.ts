import { describe, expect, it } from 'vitest';
import { mixedAccess } from './mixed-access';

describe('mixedAccess', () => {
  it('is true only where both kinds of program are listed', () => {
    const pub = { is_public: true };
    const priv = { is_public: false };
    expect(mixedAccess([pub, priv])).toBe(true);
    expect(mixedAccess([pub, pub])).toBe(false);
    expect(mixedAccess([priv])).toBe(false);
    expect(mixedAccess([])).toBe(false);
  });
});

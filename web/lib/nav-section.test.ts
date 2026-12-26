import { describe, expect, it } from 'vitest';
import { navSection, releaseTagOf } from './nav-section';

describe('navSection', () => {
  it('reads the live pages from the address', () => {
    expect(navSection('/nirspec/objects/J1', null)).toBe('nirspec');
    expect(navSection('/imaging/cosmos', null)).toBe('imaging');
    expect(navSection('/docs/api/sql', null)).toBe('docs');
    expect(navSection('/profile', null)).toBeNull();
  });

  it('puts a release in the section of its scope', () => {
    expect(navSection('/releases', 'imaging')).toBe('imaging');
    expect(navSection('/releases', null)).toBeNull();
    expect(navSection('/releases/cosmos-v1.3/browse/mosaics', null, 'imaging')).toBe('imaging');
    expect(navSection('/releases/nirspec-v1.0', 'imaging', 'nirspec')).toBe('nirspec');
    expect(navSection('/releases/nirspec-v1.0/browse/map', null, 'nirspec')).toBe('map');
    expect(navSection('/releases/nirspec-v1.0', null)).toBeNull();
  });

  it('names the release of an address', () => {
    expect(releaseTagOf('/releases/nirspec-v1.0/browse')).toBe('nirspec-v1.0');
    expect(releaseTagOf('/releases')).toBeNull();
    expect(releaseTagOf('/releases/%E0%A4%A')).toBeNull();
  });
});

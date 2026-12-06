import { describe, expect, it } from 'vitest';
import { LIVE_SOURCE, releaseSource, snapshotSource } from '@/lib/sources/source';
import { samePageIn } from './PageVersionSelector';

describe('the same page in another source', () => {
  const rel = releaseSource('nirspec-v1.0');
  const snap = snapshotSource('nirspec-v1.0');

  it('keeps the object, the program and the filters', () => {
    expect(samePageIn('/nirspec/objects/J1%2B2', 'sort=ra', LIVE_SOURCE, rel)).toBe('/releases/nirspec-v1.0/browse/objects/J1%2B2?sort=ra');
    expect(samePageIn('/releases/nirspec-v1.0/browse/objects/J1%2B2', '', rel, snap)).toBe('/snapshots/nirspec-v1.0/objects/J1%2B2');
    expect(samePageIn('/snapshots/nirspec-v1.0/metadata/programs/glass', '', snap, LIVE_SOURCE)).toBe('/nirspec/metadata/programs/glass');
    expect(samePageIn('/releases/nirspec-v1.0/browse', 'programs=glass&view=spectra', rel, releaseSource('nirspec-v1.1')))
      .toBe('/releases/nirspec-v1.1/browse?programs=glass&view=spectra');
  });

  it('falls back to the list where the other source has no such page', () => {
    expect(samePageIn('/nirspec/tags/my-list', '', LIVE_SOURCE, rel)).toBe('/releases/nirspec-v1.0/browse');
    expect(samePageIn('/nirspec/etc', '', LIVE_SOURCE, rel)).toBe('/releases/nirspec-v1.0/browse');
  });

  it('goes to the program list when the other source has no such program', () => {
    // a program frozen under one name and live under another
    const live = new Set(['glass-1324']);
    expect(samePageIn('/releases/nirspec-v1.0/browse/metadata/programs/glass', 'x=1', rel, LIVE_SOURCE, live)).toBe('/nirspec/metadata?x=1');
    expect(samePageIn('/releases/nirspec-v1.0/browse/metadata/programs/glass-1324', '', rel, LIVE_SOURCE, live)).toBe('/nirspec/metadata/programs/glass-1324');
    // not known yet: the program page, which says when it has none
    expect(samePageIn('/releases/nirspec-v1.0/browse/metadata/programs/glass', '', rel, LIVE_SOURCE, null)).toBe('/nirspec/metadata/programs/glass');
  });

  it('never carries the old dr parameter to an address that names its release', () => {
    expect(samePageIn('/nirspec', 'dr=DR-old&sort=ra', LIVE_SOURCE, rel)).toBe('/releases/nirspec-v1.0/browse?sort=ra');
  });
});

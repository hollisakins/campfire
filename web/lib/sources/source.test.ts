import { describe, expect, it } from 'vitest';
import { LIVE_SOURCE, hiddenFilterKeys, hiddenListColumns, mapObjectHref, metadataHref, objectHref, releaseSource, snapshotSource, sourceOf, sourceOfPath, sourceUrl } from './source';

describe('the source a page address reads', () => {
  it('is the live catalog everywhere but the release and snapshot addresses', () => {
    for (const p of ['/', '/nirspec', '/nirspec/objects/J1', '/releases', '/releases/nirspec-v1.0', '/releases/nirspec-v1.0/docs/x', null, undefined]) {
      expect(sourceOfPath(p).kind).toBe('live');
    }
  });

  it('names the release from the path, never a parameter', () => {
    const s = sourceOfPath('/releases/nirspec-v1.0/browse/objects/J141855.81%2B524529.1');
    expect(s).toMatchObject({ kind: 'release', tag: 'nirspec-v1.0', base: '/releases/nirspec-v1.0/browse', api: '/api/catalog/release/nirspec-v1.0' });
    expect(sourceOfPath('/snapshots/nirspec-v1.0/metadata')).toMatchObject({ kind: 'snapshot', tag: 'nirspec-v1.0', base: '/snapshots/nirspec-v1.0' });
  });

  it('refuses a malformed tag', () => {
    expect(sourceOf('release', '../x')).toBeNull();
    expect(sourceOf('live', 'nirspec-v1.0')).toBeNull();
    expect(sourceOfPath('/releases/%E0%A4%A/browse').kind).toBe('live');
    expect(sourceOfPath('/snapshots/a b').kind).toBe('live');
  });

  it('only the live catalog can be edited', () => {
    expect(LIVE_SOURCE.capabilities.edit).toBe(true);
    for (const s of [releaseSource('t-1'), snapshotSource('t-1')]) {
      expect(s.capabilities.edit).toBe(false);
      expect(s.capabilities.liveFilters).toBe(false);
      // reading features are every source's
      expect(s.capabilities.navigation).toBe(true);
    }
  });

  it('only the live catalog has photometry, tags and review state: the others leave out their filters and columns', () => {
    expect(LIVE_SOURCE.capabilities.photometry).toBe(true);
    expect(hiddenFilterKeys(LIVE_SOURCE.capabilities)).toEqual([]);
    expect(hiddenListColumns(LIVE_SOURCE.capabilities)).toEqual([]);
    for (const s of [releaseSource('t-1'), snapshotSource('t-1')]) {
      expect(s.capabilities.photometry).toBe(false);
      expect(hiddenFilterKeys(s.capabilities).sort()).toEqual(['band', 'has_photometry', 'needs_review', 'photo_z', 'tag']);
      expect(hiddenListColumns(s.capabilities).sort()).toEqual(['obj_lists', 'photo_z', 'staleness']);
    }
  });

  it('a release has a map of its own; a snapshot links to the live one', () => {
    const at = { field: 'cosmos', ra: 150.1, dec: 2.2, name: 'J1+2' };
    expect(mapObjectHref(LIVE_SOURCE, at)).toBe('/map?field=cosmos&ra=150.1&dec=2.2&z=8&highlight=J1%2B2');
    expect(mapObjectHref(releaseSource('t-1'), at)).toMatch(/^\/releases\/t-1\/browse\/map\?field=cosmos&/);
    expect(sourceOfPath(releaseSource('t-1').map)).toMatchObject({ kind: 'release', tag: 't-1' });
    expect(snapshotSource('t-1')).toMatchObject({ map: '/map', capabilities: { map: false } });
  });

  it('gives each source its own cache key', () => {
    expect(new Set([LIVE_SOURCE.key, releaseSource('t-1').key, snapshotSource('t-1').key, releaseSource('t-2').key]).size).toBe(4);
  });
});

describe('where a read goes', () => {
  it('the live route for the live catalog, the same path under the prefix otherwise', () => {
    expect(sourceUrl(LIVE_SOURCE, '/api/objects/lines?spectra=1')).toBe('/api/objects/lines?spectra=1');
    expect(sourceUrl(releaseSource('t-1'), '/api/objects/lines?spectra=1')).toBe('/api/catalog/release/t-1/objects/lines?spectra=1');
    expect(sourceUrl(snapshotSource('t-1'), '/api/spectrum?path=a/b')).toBe('/api/catalog/snapshot/t-1/spectrum?path=a/b');
    expect(() => sourceUrl(releaseSource('t-1'), '/nirspec')).toThrow();
  });

  it('links stay inside the source', () => {
    expect(objectHref(LIVE_SOURCE, 'J1+2')).toBe('/nirspec/objects/J1%2B2');
    expect(objectHref(releaseSource('t-1'), 'J1+2', 'sort=ra')).toBe('/releases/t-1/browse/objects/J1%2B2?sort=ra');
    expect(metadataHref(snapshotSource('t-1'), 'glass')).toBe('/snapshots/t-1/metadata/programs/glass');
    expect(metadataHref(LIVE_SOURCE)).toBe('/nirspec/metadata');
  });
});

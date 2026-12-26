import { describe, expect, it } from 'vitest';
import { catalogPage, imagingField, listHref, listQuery, pageHref, pageRequest } from './same-page';
import { LIVE_SOURCE, releaseSource, snapshotSource, type CatalogSource } from './source';

const rel = releaseSource('nirspec-v1.0');
const snap = snapshotSource('nirspec-v1.0');
const same = (path: string, query: string, to: CatalogSource) => pageHref(to, catalogPage(path)!, query);

describe('the same page in another source', () => {
  it('keeps the object, the program and the filters', () => {
    expect(same('/nirspec/objects/J1%2B2', 'sort=ra', rel)).toBe('/releases/nirspec-v1.0/browse/objects/J1%2B2?sort=ra');
    expect(same('/releases/nirspec-v1.0/browse/objects/J1%2B2', '', snap)).toBe('/snapshots/nirspec-v1.0/objects/J1%2B2');
    expect(same('/snapshots/nirspec-v1.0/metadata/programs/glass', '', LIVE_SOURCE)).toBe('/nirspec/metadata/programs/glass');
    expect(same('/nirspec/metadata/', '', rel)).toBe('/releases/nirspec-v1.0/browse/metadata');
    expect(same('/releases/nirspec-v1.0/browse', 'q=x&view=spectra', releaseSource('nirspec-v1.1'))).toBe('/releases/nirspec-v1.1/browse?q=x&view=spectra');
  });

  it('is nothing for a page only one source has', () => {
    for (const p of ['/nirspec/tags', '/nirspec/tags/mine', '/nirspec/etc', '/nirspecx', '/imaging', '/inspect', '/releases/nirspec-v1.0/browse/map', '/nirspec/objects/%E0%A4%A']) {
      expect(catalogPage(p), p).toBeNull();
    }
  });

  it('falls back to the list the page belongs to, without what belonged to the page', () => {
    expect(listHref(rel, { page: 'object', name: 'J1' }, 'view=spectra&spectrum=a_prism&grating=PRISM&dr=old')).toBe('/releases/nirspec-v1.0/browse?view=spectra');
    expect(listHref(LIVE_SOURCE, { page: 'program', slug: 'glass' })).toBe('/nirspec/metadata');
    expect(listHref(rel, null, 'sort=ra')).toBe('/releases/nirspec-v1.0/browse?sort=ra');
  });

  it('never carries the old dr parameter to an address that names its release', () => {
    expect(same('/nirspec', 'dr=DR-old&sort=ra', rel)).toBe('/releases/nirspec-v1.0/browse?sort=ra');
    expect(same('/nirspec/objects/J1', 'dr=DR-old&spectrum=a', rel)).toBe('/releases/nirspec-v1.0/browse/objects/J1?spectrum=a');
  });

  it('asks the server with the whole address', () => {
    const url = new URL(pageRequest(rel, '/nirspec/objects/J1%2B2', '?q=%7B%7D&sort=ra'), 'http://x');
    expect(Object.fromEntries(url.searchParams)).toEqual({ to: 'release:nirspec-v1.0', path: '/nirspec/objects/J1%2B2', query: 'q=%7B%7D&sort=ra' });
  });
});

it("an object page's own parameters are not the list's", () => {
  expect(listQuery('view=spectra&page=3&tab=fits&spectrum=a&grating=PRISM')).toBe('view=spectra&page=3');
});

it('the imaging page of one field, not the list or the cutout tool', () => {
  expect(imagingField('/imaging/cosmos')).toBe('cosmos');
  for (const p of ['/imaging', '/imaging/cosmos/cutouts', '/nirspec']) expect(imagingField(p)).toBeNull();
});

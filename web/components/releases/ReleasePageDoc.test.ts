import { describe, expect, it, vi } from 'vitest';

vi.mock('server-only', () => ({}));

import { imageSource, pageAssetHref, releaseBrowseHref, releaseDocHref } from './ReleasePageDoc';
import { pageAssetName } from '@/lib/server/dr-releases';

describe('page document assets', () => {
  it('maps a bare or ./ figure name to the asset route and refuses anything else', () => {
    expect(pageAssetHref('DR-t', 'nz.png')).toBe('/api/dr/page-asset?tag=DR-t&name=nz.png');
    expect(pageAssetHref('DR-t', './fig 1.png')).toBeNull();
    expect(pageAssetHref('DR-t', '../x.png')).toBeNull();
  });
  it('reads the asset name off the content-addressed key only', () => {
    expect(pageAssetName('dr/DR-t/page/0123456789abcdef/nz.png')).toBe('nz.png');
    expect(pageAssetName('dr/DR-t/page/nz.png')).toBe('');
    expect(pageAssetName('data/products/nircam/f/f_layout.png')).toBe('');
  });
});

describe('page document image sources', () => {
  const assets = new Set(['nz.png']);
  it('allows page assets and absolute https only', () => {
    expect(imageSource('DR-t', 'nz.png', assets)).toBe('/api/dr/page-asset?tag=DR-t&name=nz.png');
    expect(imageSource('DR-t', './nz.png', assets)).toBe('/api/dr/page-asset?tag=DR-t&name=nz.png');
    expect(imageSource('DR-t', 'https://example.org/fig.png', assets)).toBe('https://example.org/fig.png');
  });
  it('drops site-relative, protocol-relative, http, data and unknown sources', () => {
    for (const src of ['/api/download?path=x', '//evil.example/p.png', 'http://example.org/fig.png', 'data:image/png;base64,AAAA', 'other.png', 'javascript:alert(1)']) {
      expect(imageSource('DR-t', src, assets), src).toBeNull();
    }
  });
});


describe('releaseDocHref', () => {
  it('points a docs/ link of the page at the release\'s own docs', () => {
    expect(releaseDocHref('cosmos-v1.3', 'docs/reduction')).toBe('/releases/cosmos-v1.3/docs/reduction');
    expect(releaseDocHref('cosmos-v1.3', './docs/01-reduction.md#align')).toBe('/releases/cosmos-v1.3/docs/reduction#align');
    expect(releaseDocHref('cosmos-v1.3', 'docs/Files_and columns.md')).toBeNull();     // not a link we can read
    expect(releaseDocHref('cosmos-v1.3', 'docs/files-and-columns')).toBe('/releases/cosmos-v1.3/docs/files-and-columns');
  });
  it('leaves every other link alone', () => {
    for (const href of ['/docs/reduction/nircam', 'https://example.org/docs/x', 'figure.png', 'docs/', '../docs/x']) {
      expect(releaseDocHref('cosmos-v1.3', href), href).toBeNull();
    }
  });
});

describe('links of the old form, to a live page with ?dr=', () => {
  it("go to the release's own address, keeping the page, the query and the hash", () => {
    expect(releaseBrowseHref('nirspec-v1.0', '/nirspec?dr=nirspec-v1.0')).toBe('/releases/nirspec-v1.0/browse');
    expect(releaseBrowseHref('nirspec-v1.0', '/nirspec/metadata?dr=nirspec-v1.0')).toBe('/releases/nirspec-v1.0/browse/metadata');
    expect(releaseBrowseHref('nirspec-v1.0', '/nirspec/metadata/programs/glass?dr=nirspec-v1.0#obs'))
      .toBe('/releases/nirspec-v1.0/browse/metadata/programs/glass#obs');
    expect(releaseBrowseHref('nirspec-v1.0', '/nirspec/objects/J1%2B2?sort=ra&dr=nirspec-v1.0'))
      .toBe('/releases/nirspec-v1.0/browse/objects/J1%2B2?sort=ra');
    expect(releaseBrowseHref('cosmos-v1.3', '/imaging/cosmos?dr=cosmos-v1.3')).toBe('/releases/cosmos-v1.3/browse');
  });
  it('follow the tag the link names, and the page\'s own when it names none it can read', () => {
    expect(releaseBrowseHref('nirspec-v1.1', '/nirspec?dr=nirspec-v1.0')).toBe('/releases/nirspec-v1.0/browse');
    expect(releaseBrowseHref('nirspec-v1.1', '/nirspec?dr=..%2Fx')).toBe('/releases/nirspec-v1.1/browse');
  });
  it('fall back to the list for a page a release does not have, and leave every other link alone', () => {
    expect(releaseBrowseHref('nirspec-v1.0', '/nirspec/tags/mine?dr=nirspec-v1.0')).toBe('/releases/nirspec-v1.0/browse');
    for (const href of ['/nirspec', '/nirspec/metadata', '/map?dr=nirspec-v1.0', '/imaging?dr=x-v1', 'https://example.org/?dr=x', '//evil.example/nirspec?dr=x', 'docs/01-data']) {
      expect(releaseBrowseHref('nirspec-v1.0', href), href).toBeNull();
    }
  });
});

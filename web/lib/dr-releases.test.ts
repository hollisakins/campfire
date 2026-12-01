import { describe, expect, it } from 'vitest';
import { releaseBundle, releaseCitationWithPrograms, supplementLabel, formatArea, formatBytes, parseReleaseComponents, releaseCitation, releaseCiteName, releaseCount, releaseLabel, releaseNextStep, releaseReadable, releaseScope, releaseStateBadge, releaseSummary, versionedFilename, changedInVersions } from './dr-releases';

describe('releaseStateBadge', () => {
  it('labels the lifecycle', () => {
    expect(releaseStateBadge('published')).toEqual({ label: 'Published', tone: 'published' });
    expect(releaseStateBadge('withdrawn').tone).toBe('withdrawn');
    expect(releaseStateBadge('retired')).toEqual({ label: 'Retired', tone: 'withdrawn' });
    expect(['published', 'retired', 'withdrawn', 'ready', null].map(releaseReadable)).toEqual([true, true, false, false, false]);
    expect(releaseStateBadge('failed').tone).toBe('failed');
    expect(releaseStateBadge('ready')).toEqual({ label: 'Ready', tone: 'pending' });
    expect(releaseStateBadge('frozen').label).toBe('Frozen');
  });
});

describe('parseReleaseComponents', () => {
  it('names each component kind', () => {
    expect(parseReleaseComponents(['nirspec', 'nircam/cosmos', 'photometry/cosmos/COSMOS v1.2'])).toEqual([
      { kind: 'nirspec', label: 'NIRSpec', raw: 'nirspec' },
      { kind: 'nircam', label: 'NIRCam · cosmos', raw: 'nircam/cosmos' },
      { kind: 'photometry', label: 'Photometry · cosmos · COSMOS v1.2', raw: 'photometry/cosmos/COSMOS v1.2' },
    ]);
  });
  it('tolerates a malformed value', () => {
    expect(parseReleaseComponents(null)).toEqual([]);
    expect(parseReleaseComponents(['nirspec', 3])).toHaveLength(1);
  });
});

describe('releaseCount', () => {
  it('reads numbers only', () => {
    expect(releaseCount({ spectra: 12 }, 'spectra')).toBe(12);
    expect(releaseCount({ spectra: '12' }, 'spectra')).toBeNull();
    expect(releaseCount(null, 'spectra')).toBeNull();
  });
});

describe('releaseCitation', () => {
  const base = { tag: 'DR2026.1', doi: null, published_at: '2026-11-02T10:00:00Z', frozen_at: '2026-10-30T10:00:00Z' };

  it('cites the tag and link without a DOI', () => {
    const c = releaseCitation(base, 'https://campfire.example/');
    expect(c.text).toBe('CAMPFIRE Data Release DR2026.1 (November 2026). https://campfire.example/releases/DR2026.1');
    expect(c.bibtex).not.toContain('author');          // no collective author to invent
    expect(c.bibtex).toContain('month        = nov,');
    expect(c.bibtex).toContain('@misc{campfire_DR2026_1,');
    expect(c.bibtex).not.toContain('doi');
  });
  it('cites the DOI once deposited', () => {
    const c = releaseCitation({ ...base, doi: '10.5281/zenodo.1' }, 'https://campfire.example');
    expect(c.text).toMatch(/doi:10\.5281\/zenodo\.1$/);
    expect(c.bibtex).toContain('doi          = {10.5281/zenodo.1},');
  });
  it('falls back to the freeze year, then n.d.', () => {
    expect(releaseCitation({ ...base, published_at: null }, 'x').text).toContain('(October 2026)');
    const undated = releaseCitation({ ...base, published_at: null, frozen_at: null }, 'x');
    expect(undated.text).toContain('(n.d.)');
    expect(undated.bibtex).not.toContain('month');
  });
  it('adds the reader\'s proprietary programs by name and version, after the release\'s own citation', () => {
    const r = { ...base, tag: 'nirspec-v1.0', scope: 'nirspec' as const, version_label: 'v1.0', doi: '10.5281/zenodo.1' };
    expect(releaseCitationWithPrograms(r, 'x', [])).toBeNull();
    const ember = { slug: 'ember', name: 'EMBER', spectra: 412 };
    expect(supplementLabel(ember, r)).toBe('EMBER v1.0');
    expect(releaseCitationWithPrograms(r, 'x', [{ slug: 'zeta', name: 'ZETA', spectra: 1 }, ember]))
      .toBe('CAMPFIRE NIRSpec data release v1.0 (November 2026). doi:10.5281/zenodo.1 With EMBER v1.0 and ZETA v1.0 (proprietary).');
  });
  it('names the authors of the release, in its order', () => {
    const c = releaseCitation({ ...base, doi: '10.5281/zenodo.1', authors: [{ name: 'Ada Lovelace' }, { name: ' Grace Hopper ' }, { nope: 1 }] }, 'x');
    expect(c.text).toBe('Ada Lovelace, Grace Hopper (November 2026). CAMPFIRE Data Release DR2026.1. doi:10.5281/zenodo.1');
    expect(c.bibtex).toContain('author       = {Ada Lovelace and Grace Hopper},');
  });
});

describe('releaseBundle', () => {
  it('reads a bundle recorded under the release\'s own prefix, and nothing else', () => {
    const key = 'dr/cosmos-v1.3/bundle/0123456789abcdef/campfire-cosmos-v1.3.tar.gz';
    expect(releaseBundle({ storage_key: key, size_bytes: 1234 }, 'cosmos-v1.3'))
      .toEqual({ storageKey: key, name: 'campfire-cosmos-v1.3.tar.gz', size: 1234 });
    expect(releaseBundle({ storage_key: key }, 'other-v1.0')).toBeNull();            // another release's key
    expect(releaseBundle({ storage_key: 'data/products/x.fits' }, 'cosmos-v1.3')).toBeNull();
    expect(releaseBundle(null, 'cosmos-v1.3')).toBeNull();
  });
});

describe('formatBytes', () => {
  it('scales by 1000', () => {
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(1_234_000)).toBe('1.2 MB');
    // powers of 1024, like the NIRCam pages: one size reads the same everywhere
    expect(formatBytes(32_718_585_600)).toBe('30.5 GB');
    expect(formatBytes(1536)).toBe('1.5 KB');
    expect(formatBytes(null)).toBe('—');
  });
});

describe('releaseNextStep', () => {
  it('names the CLI step per state', () => {
    expect(releaseNextStep('frozen', 'DR1')).toBe('campfire dr archive --tag DR1');
    expect(releaseNextStep('ready', 'DR1')).toBe('campfire dr publish DR1');
    expect(releaseNextStep('published', 'DR1')).toBeNull();
  });
});

describe('releaseSummary', () => {
  const counts = {
    spectra: 163, objects: 101, nirspec_programs: 31, nirspec_fields: 14,
    by_component: { nirspec: { files: 671, bytes: 235_222_115 }, 'nircam/a2744': { files: 11, mosaics: 8, bytes: 32_718_585_600, area_arcmin2: 148.4 }, 'nircam/cosmos': { files: 2, bytes: 1000 } },
  };
  it('rolls components and counts up per instrument', () => {
    const s = releaseSummary(['nirspec', 'nircam/cosmos', 'nircam/a2744'], counts);
    expect(s.nirspec).toEqual({ spectra: 163, objects: 101, programs: 31, fields: 14, bytes: 235_222_115 });
    expect(s.nircam?.fields.map((f) => f.field)).toEqual(['a2744', 'cosmos']);
    expect(s.nircam?.mosaics).toBe(10); // 8 mosaics + a pre-P6b-3 component counted by files
    expect(s.nircam?.bytes).toBe(32_718_586_600);
    // cosmos has no recorded area: the total is unknown, never the partial sum
    expect(s.nircam?.area_arcmin2).toBeNull();
    expect(s.nircam?.fields.find((f) => f.field === 'a2744')?.area_arcmin2).toBe(148.4);
    expect(s.photometry).toBeNull();
  });
  it('totals the sky area only when every field has one', () => {
    const s = releaseSummary(['nircam/a2744', 'nircam/cosmos'], {
      by_component: { 'nircam/a2744': { files: 8, bytes: 10, area_arcmin2: 148.4 }, 'nircam/cosmos': { files: 2, bytes: 5, area_arcmin2: 1.6 } },
    });
    expect(s.nircam?.area_arcmin2).toBeCloseTo(150);
    expect(s.nircam?.mosaics).toBe(10);
  });
  it('leaves out absent components and tolerates missing sizes', () => {
    const s = releaseSummary(['nircam/a2744'], { spectra: 5 });
    expect(s.nirspec).toBeNull();
    expect(s.nircam).toEqual({ fields: [{ field: 'a2744', mosaics: null, bytes: null, area_arcmin2: null }], mosaics: null, bytes: null, area_arcmin2: null });
  });
  it('lists photometry catalogs', () => {
    const s = releaseSummary(['nirspec', 'photometry/cosmos/COSMOS v1.2'], { photometry: 7 });
    expect(s.photometry).toEqual({ catalogs: [{ field: 'cosmos', catalog: 'COSMOS v1.2' }], rows: 7 });
  });
});

describe('formatArea', () => {
  it('switches units like the NIRCam pages', () => {
    expect(formatArea(148.36)).toBe('148 arcmin²');
    expect(formatArea(1959.5)).toBe('0.54 deg²');
    expect(formatArea(null)).toBe('—');
  });
});

describe('release names', () => {
  const field = { tag: 'goods-n-v1.3', scope: 'nircam', field: 'goods-n', version_label: 'v1.3' };
  const nirspec = { tag: 'nirspec-v1.0', scope: 'nirspec', field: null, version_label: 'v1.0' };

  it('names a release by its scope and version, never a bare version', () => {
    expect(releaseLabel(field)).toBe('NIRCam / GOODS-N: Release v1.3');
    expect(releaseLabel(field, 'list')).toBe('GOODS-N-v1.3');
    expect(releaseLabel(nirspec)).toBe('NIRSpec data release v1.0');
    expect(releaseLabel(nirspec, 'list')).toBe('NIRSpec-v1.0');
  });
  it('falls back to the tag for a release that predates the labels', () => {
    expect(releaseLabel({ tag: 'DR2026.1', scope: 'nirspec' })).toBe('DR2026.1');
    expect(releaseLabel({ tag: 'DR2026.1' }, 'list')).toBe('DR2026.1');
  });
  it('cites by scope and version', () => {
    expect(releaseCiteName(nirspec)).toBe('NIRSpec data release v1.0');
    expect(releaseCiteName(field)).toBe('GOODS-N imaging v1.3');
    const c = releaseCitation({ ...field, doi: null, published_at: '2027-01-02T00:00:00Z', frozen_at: null }, 'https://campfire.example');
    expect(c.text).toBe('CAMPFIRE GOODS-N imaging v1.3 (January 2027). https://campfire.example/releases/goods-n-v1.3');
    expect(c.bibtex).toContain('title        = {{CAMPFIRE GOODS-N imaging v1.3}},');
  });
  it('groups by the scope column, or the components of an older row', () => {
    expect(releaseScope(field)).toBe('nircam');
    expect(releaseScope({ tag: 'x', components: ['nirspec', 'photometry/a/b'] })).toBe('nirspec');
    expect(releaseScope({ tag: 'x', components: ['nircam/cosmos'] })).toBe('nircam');
  });
});

describe('versionedFilename', () => {
  it('puts the version in front of the product token', () => {
    expect(versionedFilename('mosaic_nircam_f444w_cosmos_30mas_A1_sci.fits.gz', 'v1.3'))
      .toBe('mosaic_nircam_f444w_cosmos_30mas_A1_v1.3_sci.fits.gz');
    expect(versionedFilename('mosaic_nircam_f444w_cosmos_30mas_A1_thumb.png', 'v1.3'))
      .toBe('mosaic_nircam_f444w_cosmos_30mas_A1_v1.3_thumb.png');
    expect(versionedFilename('ember_egs_p1_prism_clear_15182_spec.fits', 'v1.0'))
      .toBe('ember_egs_p1_prism_clear_15182_v1.0_spec.fits');
    // an epoch mosaic keeps its epoch segment before the version
    expect(versionedFilename('mosaic_nircam_f444w_cosmos_30mas_A1_ep2_wht.fits.gz', 'v2.0'))
      .toBe('mosaic_nircam_f444w_cosmos_30mas_A1_ep2_v2.0_wht.fits.gz');
  });
  it('appends it before the extension when there is no product token', () => {
    expect(versionedFilename('expmap_cosmos_f444w.fits', 'v1.3')).toBe('expmap_cosmos_f444w_v1.3.fits');
    expect(versionedFilename('cosmos_layout.png', 'v1.3')).toBe('cosmos_layout_v1.3.png');
  });
  it('leaves the name alone without a version, and keeps the version header-safe', () => {
    expect(versionedFilename('a_sci.fits', null)).toBe('a_sci.fits');
    expect(versionedFilename('a_sci.fits', 'v1"x')).toBe('a_v1_x_sci.fits');
  });
});

describe('changedInVersions', () => {
  const ordered = [
    { tag: 'cosmos-v1.1', version_label: 'v1.1' },
    { tag: 'cosmos-v1.2', version_label: 'v1.2' },
    { tag: 'cosmos-v1.3', version_label: 'v1.3' },
  ];
  const row = (tag: string, storage_key: string, content_hash: string) => ({ tag, storage_key, content_hash });

  it('names the release each file of the last release last changed in', () => {
    const rows = [
      row('cosmos-v1.1', 'f444w', 'a'), row('cosmos-v1.1', 'f115w', 'a'),
      row('cosmos-v1.2', 'f444w', 'a'), row('cosmos-v1.2', 'f115w', 'b'),            // F115W fixed in v1.2
      row('cosmos-v1.3', 'f444w', 'a'), row('cosmos-v1.3', 'f115w', 'b'), row('cosmos-v1.3', 'f410m', 'c'),
    ];
    expect(changedInVersions(ordered, rows)).toEqual({ f444w: 'v1.1', f115w: 'v1.2', f410m: 'v1.3' });
  });
  it('a file absent from a release in between counts as changed when it returns', () => {
    const rows = [row('cosmos-v1.1', 'f444w', 'a'), row('cosmos-v1.3', 'f444w', 'a')];
    expect(changedInVersions(ordered, rows)).toEqual({ f444w: 'v1.3' });
  });
  it('describes the last release only, and falls back to the tag without a label', () => {
    expect(changedInVersions(ordered.slice(0, 2), [row('cosmos-v1.1', 'x', 'a'), row('cosmos-v1.2', 'y', 'b')]))
      .toEqual({ y: 'v1.2' });
    expect(changedInVersions([{ tag: 'DR-old' }], [row('DR-old', 'x', 'a')])).toEqual({ x: 'DR-old' });
    expect(changedInVersions([], [])).toEqual({});
  });
});

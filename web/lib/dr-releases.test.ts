import { describe, expect, it } from 'vitest';
import { releaseBundle, formatArea, formatBytes, parseReleaseComponents, parseReleaseNotice, releaseErrata, releaseSuccessor, releaseChanges, releaseCitation, releaseCiteName, releaseCount, releaseDois, releaseLabel, releaseNextStep, releaseProvenanceByInstrument, releaseReadable, releaseScope, releaseStateBadge, releaseSummary, versionedFilename, changedInVersions } from './dr-releases';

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
  it('names each component kind (a release has no photometry component)', () => {
    expect(parseReleaseComponents(['nirspec', 'nircam/cosmos', 'photometry/cosmos/COSMOS v1.2'])).toEqual([
      { kind: 'nirspec', label: 'NIRSpec', raw: 'nirspec' },
      { kind: 'imaging', label: 'NIRCam · cosmos', raw: 'nircam/cosmos', instrument: 'nircam' },
      { kind: 'other', label: 'photometry/cosmos/COSMOS v1.2', raw: 'photometry/cosmos/COSMOS v1.2' },
    ]);
  });
  it('names every imaging component by instrument', () => {
    expect(parseReleaseComponents(['acswfc/cosmos', 'wfc3ir/goods-n', 'miri/cosmos', 'niriss/cosmos', 'acswfc/'])).toEqual([
      { kind: 'imaging', label: 'ACS/WFC · cosmos', raw: 'acswfc/cosmos', instrument: 'acswfc' },
      { kind: 'imaging', label: 'WFC3/IR · goods-n', raw: 'wfc3ir/goods-n', instrument: 'wfc3ir' },
      { kind: 'imaging', label: 'MIRI · cosmos', raw: 'miri/cosmos', instrument: 'miri' },
      { kind: 'other', label: 'niriss/cosmos', raw: 'niriss/cosmos' },
      { kind: 'other', label: 'acswfc/', raw: 'acswfc/' },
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
  it('never cites a rehearsal DOI as a real one', () => {
    // a sandbox deposit: by its flag, and by its prefix alone
    for (const r of [{ ...base, doi: '10.5072/zenodo.9', doi_rehearsal: true }, { ...base, doi: '10.5072/zenodo.9' }]) {
      const c = releaseCitation(r, 'https://campfire.example');
      expect(c.text).toMatch(/doi:10\.5072\/zenodo\.9 \(rehearsal DOI, not registered\)$/);
      expect(c.bibtex).not.toContain('doi          =');
      expect(c.bibtex).toContain('note         = {rehearsal DOI 10.5072/zenodo.9, not registered},');
    }
  });
  it('shows the version DOI as the one cited and the concept DOI as all versions', () => {
    expect(releaseDois({ doi: '10.5281/zenodo.11', concept_doi: '10.5281/zenodo.10' }))
      .toEqual({ doi: '10.5281/zenodo.11', conceptDoi: '10.5281/zenodo.10', rehearsal: false, citable: '10.5281/zenodo.11' });
    // a rehearsal: shown, never linked or given out; its series is not offered either
    expect(releaseDois({ doi: '10.5072/zenodo.11', concept_doi: '10.5072/zenodo.10', doi_rehearsal: true }))
      .toEqual({ doi: '10.5072/zenodo.11', conceptDoi: null, rehearsal: true, citable: null });
    expect(releaseDois({ doi: null })).toEqual({ doi: null, conceptDoi: null, rehearsal: false, citable: null });
  });
  it('falls back to the freeze year, then n.d.', () => {
    expect(releaseCitation({ ...base, published_at: null }, 'x').text).toContain('(October 2026)');
    const undated = releaseCitation({ ...base, published_at: null, frozen_at: null }, 'x');
    expect(undated.text).toContain('(n.d.)');
    expect(undated.bibtex).not.toContain('month');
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
  const nircamOf = (x: ReturnType<typeof releaseSummary>) => x.imaging.find((i) => i.instrument === 'nircam');
  it('rolls components and counts up per instrument', () => {
    const s = releaseSummary(['nirspec', 'nircam/cosmos', 'nircam/a2744'], counts);
    expect(s.nirspec).toEqual({ spectra: 163, objects: 101, programs: 31, fields: 14, bytes: 235_222_115 });
    expect(s.imaging.map((i) => i.instrument)).toEqual(['nircam']);
    const nircam = nircamOf(s);
    expect(nircam?.label).toBe('NIRCam');
    expect(nircam?.fields.map((f) => f.field)).toEqual(['a2744', 'cosmos']);
    expect(nircam?.mosaics).toBe(10); // 8 mosaics + a pre-P6b-3 component counted by files
    expect(nircam?.bytes).toBe(32_718_586_600);
    // cosmos has no recorded area: the total is unknown, never the partial sum
    expect(nircam?.area_arcmin2).toBeNull();
    expect(nircam?.fields.find((f) => f.field === 'a2744')?.area_arcmin2).toBe(148.4);
  });
  it('shows what the row carries: the public numbers, top-level and under `public` alike', () => {
    // the row a signed-out visitor reads after the freeze: every number is
    // the public programs' (the freeze keeps its totals elsewhere, for admins)
    const row = {
      spectra: 138, objects: 91, nirspec_programs: 29, nirspec_fields: 12, manifest: 556,
      public: { spectra: 138, objects: 91, programs: 29, bytes: 183_005_268 },
      by_component: { nirspec: { files: 556, bytes: 183_005_268 } },
    };
    const s = releaseSummary(['nirspec'], row).nirspec;
    expect(s).toEqual({ spectra: 138, objects: 91, programs: 29, fields: 12, bytes: 183_005_268 });
    // the same whichever keys it reads: the top-level fallback agrees with `public`
    const { public: _public, ...topLevel } = row;
    expect(releaseSummary(['nirspec'], topLevel).nirspec).toEqual(s);
  });
  it('totals the sky area only when every field has one', () => {
    const s = releaseSummary(['nircam/a2744', 'nircam/cosmos'], {
      by_component: { 'nircam/a2744': { files: 8, bytes: 10, area_arcmin2: 148.4 }, 'nircam/cosmos': { files: 2, bytes: 5, area_arcmin2: 1.6 } },
    });
    expect(nircamOf(s)?.area_arcmin2).toBeCloseTo(150);
    expect(nircamOf(s)?.mosaics).toBe(10);
  });
  it('keeps the instruments apart, in display order, one component per instrument and field', () => {
    const s = releaseSummary(['wfc3ir/cosmos', 'acswfc/egs', 'miri/cosmos', 'nircam/cosmos', 'acswfc/cosmos'], {
      by_component: {
        'nircam/cosmos': { files: 4, mosaics: 3, bytes: 100 },
        'miri/cosmos': { files: 5, mosaics: 4, bytes: 40, area_arcmin2: 12 },
        'acswfc/cosmos': { files: 7, mosaics: 5, bytes: 50 },
        'wfc3ir/cosmos': { files: 3, mosaics: 2, bytes: 20 },
        'acswfc/egs': { files: 6, mosaics: 5, bytes: 30 },
      },
    });
    expect(s.imaging.map((i) => i.label)).toEqual(['NIRCam', 'MIRI', 'ACS/WFC', 'WFC3/IR']);
    // NIRCam's card counts NIRCam alone
    expect(nircamOf(s)?.fields.map((f) => f.field)).toEqual(['cosmos']);
    expect(nircamOf(s)?.mosaics).toBe(3);
    const [, miri, acs] = s.imaging;
    expect(miri).toEqual({
      instrument: 'miri', label: 'MIRI', mosaics: 4, bytes: 40, area_arcmin2: 12,
      fields: [{ field: 'cosmos', mosaics: 4, bytes: 40, area_arcmin2: 12 }],
    });
    expect(acs.fields.map((f) => f.field)).toEqual(['cosmos', 'egs']);
    expect(acs.mosaics).toBe(10);
    expect(acs.bytes).toBe(80);
    // a token that is no imaging instrument is not taken for an imaging component
    expect(releaseSummary(['niriss/cosmos'], {}).imaging).toEqual([]);
    expect(releaseSummary(['nirspec'], {}).imaging).toEqual([]);
  });
  it('leaves out absent components and tolerates missing sizes', () => {
    const s = releaseSummary(['nircam/a2744'], { spectra: 5 });
    expect(s.nirspec).toBeNull();
    expect(s.imaging).toEqual([{ instrument: 'nircam', label: 'NIRCam', fields: [{ field: 'a2744', mosaics: null, bytes: null, area_arcmin2: null }], mosaics: null, bytes: null, area_arcmin2: null }]);
  });
  it('has no photometry part: a release carries none', () => {
    const s = releaseSummary(['nirspec', 'photometry/cosmos/COSMOS v1.2'], { photometry: 7 });
    expect(Object.keys(s).sort()).toEqual(['imaging', 'nirspec']);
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
  const field = { tag: 'goods-n-v1.3', scope: 'imaging', field: 'goods-n', version_label: 'v1.3' };
  const nirspec = { tag: 'nirspec-v1.0', scope: 'nirspec', field: null, version_label: 'v1.0' };

  it('names a release by its scope and version, never a bare version', () => {
    expect(releaseLabel(field)).toBe('GOODS-N imaging release v1.3');
    expect(releaseLabel(field, 'list')).toBe('GOODS-N-v1.3');
    expect(releaseLabel(nirspec)).toBe('NIRSpec release v1.0');
    expect(releaseLabel(nirspec, 'list')).toBe('NIRSpec-v1.0');
  });
  it('falls back to the tag for a release that predates the labels', () => {
    expect(releaseLabel({ tag: 'DR2026.1', scope: 'nirspec' })).toBe('DR2026.1');
    expect(releaseLabel({ tag: 'DR2026.1' }, 'list')).toBe('DR2026.1');
  });
  it('cites by scope and version', () => {
    expect(releaseCiteName(nirspec)).toBe('NIRSpec release v1.0');
    expect(releaseCiteName(field)).toBe('GOODS-N imaging release v1.3');
    const c = releaseCitation({ ...field, doi: null, published_at: '2027-01-02T00:00:00Z', frozen_at: null }, 'https://campfire.example');
    expect(c.text).toBe('CAMPFIRE GOODS-N imaging release v1.3 (January 2027). https://campfire.example/releases/goods-n-v1.3');
    expect(c.bibtex).toContain('title        = {{CAMPFIRE GOODS-N imaging release v1.3}},');
  });
  it('groups by the scope column, or the components of an older row', () => {
    expect(releaseScope(field)).toBe('imaging');
    expect(releaseScope({ tag: 'x', components: ['nirspec', 'photometry/a/b'] })).toBe('nirspec');
    expect(releaseScope({ tag: 'x', components: ['nircam/cosmos', 'miri/cosmos'] })).toBe('imaging');
  });
  it('says per instrument what changed since the previous release, in display order', () => {
    const counts = { changes: {
      'miri/cosmos': { changed: true, added: 2, removed: 0, modified: 1, unchanged: 0 },
      'nircam/cosmos': { changed: false, added: 0, removed: 0, modified: 0, unchanged: 40 },
      nirspec: { changed: true },
    } };
    expect(releaseChanges(counts)).toEqual([
      { instrument: 'nircam', label: 'NIRCam', changed: false },
      { instrument: 'miri', label: 'MIRI', changed: true },
    ]);
    // a first release, or one frozen before the comparison was recorded
    expect(releaseChanges({})).toEqual([]);
    expect(releaseChanges(null)).toEqual([]);
  });
  it('reads each instrument\'s reduction software from the freeze\'s record of its component', () => {
    const counts = { by_component: {
      'nircam/cosmos': { files: 3, cfpipe_version: '1.0.5', cal_version: '2.0.1', crds_context: 'jwst_1500.pmap' },
      'miri/cosmos': { files: 2, cfpipe_version: '1.0.6' },
      'miri/egs': { cfpipe_version: '9' },
      'acswfc/cosmos': { files: 1 },
    } };
    expect(releaseProvenanceByInstrument(counts, 'cosmos')).toEqual({
      nircam: { cfpipe_version: '1.0.5', cal_version: '2.0.1', crds_context: 'jwst_1500.pmap' },
      miri: { cfpipe_version: '1.0.6', cal_version: null, crds_context: null },
    });
  });
  it('reads the calibration version of a release frozen before the column was renamed', () => {
    const counts = { by_component: { 'nircam/cosmos': { cfpipe_version: '1.0.5', jwst_version: '2.0.1' } } };
    expect(releaseProvenanceByInstrument(counts, 'cosmos').nircam.cal_version).toBe('2.0.1');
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

describe('releaseSuccessor', () => {
  const r = (tag: string, published_at: string | null, extra: Record<string, unknown> = {}) => ({
    tag, state: 'published', scope: 'imaging', field: 'a2744', version_label: tag.split('-')[1], published_at, ...extra,
  });
  const v1 = r('a2744-v0.1', '2026-01-01T00:00:00Z');
  const v2 = r('a2744-v0.2', '2026-03-01T00:00:00Z');
  const v3 = r('a2744-v0.3', '2026-06-01T00:00:00Z', { state: 'retired' });
  const other = r('cosmos-v1.0', '2026-02-01T00:00:00Z', { field: 'cosmos' });
  const spec = { tag: 'nirspec-v1.0', state: 'published', scope: 'nirspec', field: null, version_label: 'v1.0', published_at: '2026-02-15T00:00:00Z' };

  it('is the next readable release of the same collection', () => {
    expect(releaseSuccessor(v1, [v3, v2, v1, other, spec])?.tag).toBe('a2744-v0.2');
    expect(releaseSuccessor(v2, [v3, v2, v1, other, spec])?.tag).toBe('a2744-v0.3');      // a retired one counts
    expect(releaseSuccessor(v3, [v3, v2, v1, other, spec])).toBeNull();
    expect(releaseSuccessor(other, [v3, v2, v1, other, spec])).toBeNull();                // another field
    // published in the same instant: ordered by tag, so each still has one successor and the last has none
    const same = [r('a2744-v0.1', '2026-01-01T00:00:00Z'), r('a2744-v0.2', '2026-01-01T00:00:00Z'), r('a2744-v0.3', '2026-01-01T00:00:00Z')];
    expect(same.map((x) => releaseSuccessor(x, same)?.tag ?? null)).toEqual(['a2744-v0.2', 'a2744-v0.3', null]);
    expect(releaseSuccessor({ ...spec, tag: 'nirspec-v0.9', published_at: '2026-01-01T00:00:00Z' }, [v2, spec])?.tag).toBe('nirspec-v1.0');
  });
  it('skips what the viewer cannot read and a release with no date', () => {
    expect(releaseSuccessor(v1, [{ ...v2, state: 'withdrawn' }, v3])?.tag).toBe('a2744-v0.3');
    expect(releaseSuccessor({ ...v1, published_at: null }, [v2])).toBeNull();
  });
  it('takes the explicit replacement when it is readable', () => {
    expect(releaseSuccessor({ ...v1, replaced_by: 'a2744-v0.3' }, [v2, v3])?.tag).toBe('a2744-v0.3');
    expect(releaseSuccessor({ ...v1, replaced_by: 'cosmos-v1.0' }, [v2, other])?.tag).toBe('cosmos-v1.0');
    expect(releaseSuccessor({ ...v1, replaced_by: 'gone' }, [v2])?.tag).toBe('a2744-v0.2');
  });
});

describe('parseReleaseNotice', () => {
  it('reads the notice of a withdrawn release and nothing else', () => {
    expect(parseReleaseNotice(null)).toBeNull();
    expect(parseReleaseNotice({ scope: 'imaging' })).toBeNull();
    const n = parseReleaseNotice({
      tag: 'a2744-v0.2', scope: 'imaging', field: 'a2744', version_label: 'v0.2', published_at: '2026-03-01T00:00:00Z',
      withdrawn_at: '2026-04-01T00:00:00Z', doi: '10.5072/zenodo.9', concept_doi: null, doi_rehearsal: true,
      authors: [{ name: 'A' }], withdrawn_reason: 'Astrometry off', withdrawn_affects: '', replaced_by: 'a2744-v0.3',
      errata: [{ dated: '2026-01-02', body: 'older' }, { dated: '2026-03-04', body: 'newer' }, { dated: 'x' }],
      counts: { spectra: 1 },
    });
    expect(n?.withdrawn_affects).toBeNull();
    expect(n && 'errata' in n).toBe(false);      // a withdrawn release's page shows no errata
    expect(n && 'counts' in n).toBe(false);
    expect(releaseLabel(n!)).toBe('A2744 imaging release v0.2');
    expect(releaseDois(n!).citable).toBeNull();
  });
});

describe('releaseErrata', () => {
  it('keeps well-formed entries, newest first', () => {
    expect(releaseErrata([{ dated: '2026-01-02', body: 'a' }, { dated: '2026-05-02', body: 'b' }, { dated: '2026-06-01', body: '  ' }, 4]))
      .toEqual([{ dated: '2026-05-02', body: 'b' }, { dated: '2026-01-02', body: 'a' }]);
    expect(releaseErrata(undefined)).toEqual([]);
  });
});

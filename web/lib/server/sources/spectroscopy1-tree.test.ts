import { describe, expect, it } from 'vitest';
import { legacyNodes, selectionNodes } from '@/lib/catalog-query/legacy';
import { treeOf, type TreeNode } from '@/lib/catalog-query/tree';
import { DEFAULT_FILTERS } from '@/lib/actions/filter-params';
import { UnsupportedFilter, releaseTree } from './spectroscopy1-tree';

const pills = (filters: Partial<typeof DEFAULT_FILTERS>, root: 'objects' | 'spectra') =>
  releaseTree(treeOf(legacyNodes({ ...DEFAULT_FILTERS, ...filters }, root)) as TreeNode | null, root);

describe('the portal filters over a spectroscopy/1 release', () => {
  it('selects everything without a filter', () => {
    expect(releaseTree(null, 'objects')).toBeNull();
    expect(pills({}, 'objects')).toBeNull();
  });

  it('moves a target condition onto the spectrum', () => {
    expect(pills({ programs: ['glass'] }, 'objects')).toEqual({
      and: [{ exists: 'spectra', where: [{ col: 'program_slug', op: 'in', v: ['glass'] }] }],
    });
    // from a spectrum, its target is the spectrum itself
    expect(pills({ fields: ['uds'] }, 'spectra')).toEqual({ and: [{ and: [{ col: 'field', op: 'in', v: ['uds'] }] }] });
  });

  it('renames identifiers: a number is <thing>_id, a name is <thing>_name', () => {
    expect(releaseTree({ col: 'object_name', op: 'eq', v: 'J1' }, 'objects')).toEqual({ col: 'object_name', op: 'eq', v: 'J1' });
    expect(releaseTree({ col: 'object_id', op: 'eq', v: 4 }, 'objects')).toEqual({ col: 'object_id', op: 'eq', v: 4 });
    expect(releaseTree({ col: 'spectrum_name', op: 'eq', v: 'a_prism' }, 'spectra')).toEqual({ col: 'spectrum_name', op: 'eq', v: 'a_prism' });
    expect(releaseTree({ col: 'target_name', op: 'ilike', v: 'glass%' }, 'spectra')).toEqual({ col: 'target_name', op: 'ilike', v: 'glass%' });
    // a fit names the object its redshift came from as the release does
    expect(releaseTree({ exists: 'lines', where: [{ exists: 'line_fits', where: [{ col: 'fit_object_name', op: 'eq', v: 'J1' }] }] }, 'objects'))
      .toEqual({ exists: 'lines', where: [{ exists: 'line_fits', where: [{ col: 'fit_object_name', op: 'eq', v: 'J1' }] }] });
  });

  it('refuses photometry: a release carries none', () => {
    for (const tree of [
      { exists: 'catalog_matches', where: [{ col: 'photo_z', op: 'gt', v: 6 }] },
      { exists: 'photometry', where: [{ col: 'band', op: 'eq', v: 'f444w' }] },
      { col: 'photo_z', op: 'gte', v: 2 },
      { col: 'has_photometry', op: 'eq', v: true },
      pillsNode({ band: 'f444w', band_mag_max: 26 }),
    ] as TreeNode[]) {
      expect(() => releaseTree(tree, 'objects')).toThrow('A release cannot be filtered by photometry.');
    }
  });

  it('keeps redshift, quality, gratings and lines as they are', () => {
    const tree = pills({ redshift_min: 2, redshift_max: 3, redshift_quality: [3], gratings: ['PRISM'], line: 'Halpha', line_snr_min: 5 }, 'objects');
    expect(tree).toEqual({
      and: [
        { col: 'redshift_quality', op: 'in', v: [3] },
        { col: 'redshift', op: 'between', v: [2, 3] },
        { exists: 'spectra', where: [{ col: 'grating', op: 'in', v: ['PRISM'] }] },
        {
          exists: 'lines',
          where: [
            { col: 'line', op: 'eq', v: 'Halpha' },
            { col: 'snr', op: 'gte', v: 5 },
            { exists: 'line_fits', where: [{ col: 'stale_redshift', op: 'eq', v: false }] },
          ],
        },
      ],
    });
  });

  it('puts a position on the object', () => {
    const cone = { cone: { ra: 150, dec: 2, radius: 0.01 } };
    expect(releaseTree(cone, 'objects')).toEqual(cone);
    expect(releaseTree({ exists: 'targets', where: [cone] }, 'spectra')).toEqual({ and: [{ exists: 'objects', where: [cone] }] });
  });

  it('bounds a line pill by the row\'s best value, as the live catalog selects', () => {
    const selected = (filters: Partial<typeof DEFAULT_FILTERS>) =>
      (releaseTree(treeOf(selectionNodes({ ...DEFAULT_FILTERS, ...filters }, 'objects')) as TreeNode | null, 'objects') as { and: TreeNode[] }).and;
    // S/N at most 10: a line inside the window, and none above it
    const fresh = { exists: 'line_fits', where: [{ col: 'stale_redshift', op: 'eq', v: false }] };
    expect(selected({ line: 'Halpha', line_snr_max: 10 })).toEqual([
      { exists: 'lines', where: [{ col: 'line', op: 'eq', v: 'Halpha' }, { col: 'snr', op: 'lte', v: 10 }, fresh] },
      { exists: 'lines', not: true, where: [{ col: 'line', op: 'eq', v: 'Halpha' }, fresh, { col: 'snr', op: 'gt', v: 10 }] },
    ]);
    // a lower S/N bound alone needs no second condition
    expect(selected({ line: 'Halpha', line_snr_min: 5 })).toHaveLength(1);
  });

  it('drops conditions that every row of a release meets, and empties the opposite', () => {
    expect(releaseTree({ and: [{ col: 'is_active', op: 'eq', v: true }, { col: 'redshift', op: 'gt', v: 1 }] }, 'objects'))
      .toEqual({ and: [{ col: 'redshift', op: 'gt', v: 1 }] });
    expect(releaseTree({ col: 'is_active', op: 'eq', v: false }, 'objects')).toEqual({ col: 'object_id', op: 'is_null' });
    expect(releaseTree({ or: [{ col: 'is_public', op: 'eq', v: true }, { col: 'redshift', op: 'gt', v: 1 }] }, 'objects')).toBeNull();
  });

  it('refuses what a release cannot answer, in words', () => {
    for (const tree of [
      pillsNode({ list_ids: [3] }),
      { col: 'needs_review', op: 'eq', v: true },
      { col: 'no_such_column', op: 'eq', v: 1 },
    ] as TreeNode[]) {
      expect(() => releaseTree(tree, 'objects')).toThrow(UnsupportedFilter);
    }
    expect(() => releaseTree({ col: 'needs_review', op: 'eq', v: true }, 'objects')).toThrow(/review state/);
  });
});

function pillsNode(filters: Partial<typeof DEFAULT_FILTERS>): TreeNode {
  return treeOf(legacyNodes({ ...DEFAULT_FILTERS, ...filters }, 'objects')) as TreeNode;
}

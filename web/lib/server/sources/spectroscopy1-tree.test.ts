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

  it('reads a cross-match condition from the release\'s catalog_matches table', () => {
    expect(releaseTree({ exists: 'catalog_matches', where: [{ col: 'photo_z', op: 'gt', v: 6 }] }, 'objects'))
      .toEqual({ exists: 'catalog_matches', where: [{ col: 'photo_z', op: 'gt', v: 6 }] });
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

  it('turns a band magnitude window into a flux window on the wide table', () => {
    const tree = (pills({ band: 'f444w', band_mag_max: 26 }, 'objects') as { and: unknown[] }).and[0] as { exists: string; where: { col: string; op: string; v?: unknown }[] };
    expect(tree.exists).toBe('photometry_wide');
    expect(tree.where[0]).toEqual({ col: 'f444w_flux', op: 'not_null' });
    // a release's fluxes are uJy: no unit column to test
    expect(tree.where.some((n) => n.col === 'flux_unit')).toBe(false);
    // fainter than 26 is excluded: flux at least that of mag 26
    const flux = tree.where.find((n) => n.col === 'f444w_flux' && n.op === 'gte');
    expect(flux?.v as number).toBeCloseTo(10 ** ((23.9 - 26) / 2.5), 9);
  });

  it('bounds a line or band pill by the row\'s best value, as the live catalog selects', () => {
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
    // fainter than 24: a match inside the window, and no match brighter than 24
    const [inside, none] = selected({ band: 'f444w', band_mag_min: 24, band_mag_max: 26 }) as { exists: string; not?: boolean; where: { col: string; op: string; v?: unknown }[] }[];
    expect(inside.not).toBeUndefined();
    expect(none.exists).toBe('photometry_wide');
    expect(none.not).toBe(true);
    const brighter = none.where.find((n) => n.col === 'f444w_flux' && n.op === 'gt');
    expect(brighter?.v as number).toBeCloseTo(10 ** ((23.9 - 24) / 2.5), 9);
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
      { exists: 'photometry', where: [{ col: 'band', op: 'eq', v: 'f444w' }, { col: 'snr', op: 'gte', v: 5 }] },
      { exists: 'photometry', where: [{ col: 'mag', op: 'lt', v: 25 }] },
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

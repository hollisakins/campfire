// Old bookmarks (column names from before the key/name rename) resolve to the
// same query as before, at the three places the portal parses them.
import { describe, expect, it } from 'vitest';
import { upgradeSearchScope, upgradeSortColumn, upgradeTree } from './column-aliases';
import { parseConditions } from './catalog-query/tree';
import { parseFiltersFromURL, parseSortingFromURL } from './utils/url-params';

const q = (tree: unknown, root: 'objects' | 'spectra' | 'targets' = 'objects') => parseConditions(JSON.stringify(tree), root);

describe('?q= trees with old column names', () => {
  it('reads the old key columns as the new keys', () => {
    expect(q({ col: 'id', op: 'in', v: [1, 2] })).toEqual([{ col: 'object_id', op: 'in', v: [1, 2] }]);
    expect(q({ col: 'objects.id', op: 'eq', v: 7 })).toEqual([{ col: 'object_id', op: 'eq', v: 7 }]);
    expect(q({ col: 'id', op: 'eq', v: 3 }, 'spectra')).toEqual([{ col: 'spectrum_id', op: 'eq', v: 3 }]);
    expect(q({ col: 'id', op: 'gt', v: 3 }, 'targets')).toEqual([{ col: 'target_id', op: 'gt', v: 3 }]);
    expect(q({ exists: 'catalog_matches', where: [{ col: 'id', op: 'eq', v: 5 }] })).toEqual([
      { exists: 'catalog_matches', where: [{ col: 'match_id', op: 'eq', v: 5 }] },
    ]);
  });

  it('reads an old name column with a text value as the name column', () => {
    expect(q({ col: 'object_id', op: 'eq', v: 'cosmos_123' })).toEqual([{ col: 'object_name', op: 'eq', v: 'cosmos_123' }]);
    expect(q({ col: 'objects.object_id', op: 'in', v: ['a', 'b'] })).toEqual([{ col: 'object_name', op: 'in', v: ['a', 'b'] }]);
    expect(q({ col: 'spectrum_id', op: 'ilike', v: '%prism%' }, 'spectra')).toEqual([{ col: 'spectrum_name', op: 'ilike', v: '%prism%' }]);
    expect(q({ col: 'target_id', op: 'eq', v: 'glass_1' }, 'spectra')).toEqual([{ col: 'target_name', op: 'eq', v: 'glass_1' }]);
    expect(q({ exists: 'targets', where: [{ col: 'target_id', op: 'ilike', v: 'glass%' }] })).toEqual([
      { exists: 'targets', where: [{ col: 'target_name', op: 'ilike', v: 'glass%' }] },
    ]);
    expect(q({ exists: 'line_fits', where: [{ col: 'object_id', op: 'eq', v: 'J1' }] })).toEqual([
      { exists: 'line_fits', where: [{ col: 'fit_object_name', op: 'eq', v: 'J1' }] },
    ]);
  });

  it('keeps a number on an ambiguous column as the new key', () => {
    expect(q({ col: 'object_id', op: 'eq', v: 42 })).toEqual([{ col: 'object_id', op: 'eq', v: 42 }]);
    expect(q({ exists: 'spectra', where: [{ col: 'spectrum_id', op: 'in', v: [1, 2] }] })).toEqual([
      { exists: 'spectra', where: [{ col: 'spectrum_id', op: 'in', v: [1, 2] }] },
    ]);
    // the targets' own object_id was always the integer key: never a name
    expect(q({ exists: 'targets', where: [{ col: 'object_id', op: 'eq', v: 9 }] })).toEqual([
      { exists: 'targets', where: [{ col: 'object_id', op: 'eq', v: 9 }] },
    ]);
  });

  it('keeps a valueless operator on the key (both columns are NOT NULL: the same rows)', () => {
    expect(q({ col: 'object_id', op: 'not_null' })).toEqual([{ col: 'object_id', op: 'not_null' }]);
  });

  it("reads the dropped line_fits.target_id as the fit's spectrum's target name", () => {
    expect(q({ exists: 'line_fits', where: [{ col: 'target_id', op: 'eq', v: 'glass_1' }] })).toEqual([
      { exists: 'line_fits', where: [{ exists: 'spectra', where: [{ col: 'target_name', op: 'eq', v: 'glass_1' }] }] },
    ]);
  });

  it('upgrades inside groups, wheres and a versioned root', () => {
    const tree = { v: 1, and: [
      { or: [{ col: 'object_id', op: 'eq', v: 'a' }, { col: 'id', op: 'eq', v: 1 }] },
      { exists: 'spectra', not: true, where: [{ col: 'target_id', op: 'in', v: ['t'] }] },
    ] };
    expect(q(tree)).toEqual([
      { or: [{ col: 'object_name', op: 'eq', v: 'a' }, { col: 'object_id', op: 'eq', v: 1 }] },
      { exists: 'spectra', not: true, where: [{ col: 'target_name', op: 'in', v: ['t'] }] },
    ]);
  });

  it('leaves new names and junk alone', () => {
    const tree = { and: [{ col: 'object_name', op: 'eq', v: 'a' }, { col: 'field', op: 'eq', v: 'cosmos' }] };
    expect(upgradeTree(tree, 'objects')).toEqual(tree);
    expect(upgradeTree('x', 'objects')).toBe('x');
    expect(upgradeTree({ col: 'spectra.id', op: 'eq', v: 1 }, 'objects')).toEqual({ col: 'spectra.id', op: 'eq', v: 1 });
    // a dropped column with no equivalent is still refused
    expect(q({ exists: 'targets', where: [{ col: 'redshift_auto', op: 'gt', v: 1 }] })).toBeNull();
  });
});

describe('?sort= and ?scope= with old names', () => {
  it('reads the old name sorts as the name columns', () => {
    expect(upgradeSortColumn('object_id')).toBe('object_name');
    expect(upgradeSortColumn('redshift')).toBe('redshift');
    expect(parseSortingFromURL(new URLSearchParams('sort=object_id&dir=desc'), 'objects'))
      .toEqual({ sortColumn: 'object_name', sortDirection: 'desc' });
    expect(parseSortingFromURL(new URLSearchParams('view=spectra&sort=target_id'), 'spectra').sortColumn).toBe('target_name');
    expect(parseSortingFromURL(new URLSearchParams('view=spectra&sort=spectrum_id'), 'spectra').sortColumn).toBe('spectrum_name');
    expect(parseSortingFromURL(new URLSearchParams('sort=line_snr:Halpha'), 'objects').sortColumn).toBe('line_snr:Halpha');
  });

  it('reads the old name search scope as the new one', () => {
    expect(upgradeSearchScope('target_id')).toBe('target_name');
    expect(upgradeSearchScope('my_comments')).toBe('my_comments');
    expect(parseFiltersFromURL(new URLSearchParams('search=abc&scope=target_id')).search_scope).toBe('target_name');
    expect(parseFiltersFromURL(new URLSearchParams('search=abc&scope=all_comments')).search_scope).toBe('all_comments');
  });

  it('reads an old tree in a whole URL', () => {
    const sp = new URLSearchParams({ q: JSON.stringify({ col: 'objects.object_id', op: 'eq', v: 'cosmos_1' }) });
    expect(parseFiltersFromURL(sp).conditions).toEqual([{ col: 'object_name', op: 'eq', v: 'cosmos_1' }]);
  });
});

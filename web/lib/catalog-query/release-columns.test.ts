// What a release can be filtered by is declared once: the filters a page
// hides, the conditions it drops from a link and the ones the release's
// adapter refuses are the same set.
import { describe, expect, it } from 'vitest';
import { DEFAULT_FILTERS } from '@/lib/actions/filter-params';
import { UnsupportedFilter, releaseTree } from '@/lib/server/sources/spectroscopy1-tree';
import { LIVE_SOURCE, hiddenFilterKeys, releaseSource, snapshotSource } from '@/lib/sources/source';
import { parseFiltersFromURL } from '@/lib/utils/url-params';
import { CATALOGUE, CORRELATIONS, TREE_TABLES } from './catalogue';
import { filtersFor, releaseAnswers } from './release-columns';
import type { TreeNode } from './tree';
import { PROPERTIES } from './vocabulary';

const RELEASE = releaseSource('t-1').capabilities;
const kept = (conditions: TreeNode[], root: 'objects' | 'spectra' = 'objects') =>
  filtersFor(RELEASE, { ...DEFAULT_FILTERS, conditions }, root).conditions;
const refused = (node: TreeNode, root: 'objects' | 'spectra') => {
  try { releaseTree(node, root); return false; } catch (err) {
    if (err instanceof UnsupportedFilter) return true;
    throw err;
  }
};

describe('what a release can be filtered by', () => {
  it('is the same for the page and the adapter, for every column of every table', () => {
    for (const root of ['objects', 'spectra'] as const) {
      for (const table of TREE_TABLES) {
        if (table !== root && !CORRELATIONS[root].includes(table)) continue;
        for (const col of Object.keys(CATALOGUE[table])) {
          const leaf: TreeNode = { col, op: 'is_null' };
          const node: TreeNode = table === root ? leaf : { exists: table, where: [leaf] };
          expect(kept([node], root).length === 0, `${root} > ${table}.${col}`).toBe(refused(node, root));
        }
      }
    }
  });

  it('hides exactly the properties it cannot answer', () => {
    const missing = new Set<string>();
    for (const def of PROPERTIES) {
      if (def.scope !== 'object' && def.scope !== 'spectrum') continue;
      for (const [from, shape] of Object.entries(def.shapes)) {
        const table = shape.via.at(-1) ?? from;
        if (shape.col && !releaseAnswers(table, shape.col)) missing.add(def.key);
      }
    }
    // 'band' is not a property: it is the Photometry table
    expect([...missing, 'band'].sort()).toEqual(hiddenFilterKeys(RELEASE).sort());
  });
});

describe('the filters an address brings to a source', () => {
  const z: TreeNode = { col: 'redshift', op: 'gte', v: 3 };
  const review: TreeNode = { col: 'needs_review', op: 'eq', v: true };
  const tag: TreeNode = { exists: 'object_list_members', where: [{ col: 'list_id', op: 'in', v: [4] }] };

  it('are all kept on the live catalog', () => {
    const filters = { ...DEFAULT_FILTERS, conditions: [z, review, tag], search: 'odd', search_scope: 'all_comments' as const };
    expect(filtersFor(LIVE_SOURCE.capabilities, filters, 'objects')).toBe(filters);
  });

  it('lose what only the live catalog has on a release or snapshot, and keep the rest', () => {
    for (const s of [releaseSource('t-1'), snapshotSource('t-1')]) {
      expect(filtersFor(s.capabilities, { ...DEFAULT_FILTERS, conditions: [z, review, tag] }, 'objects').conditions).toEqual([z]);
    }
    expect(kept([{ exists: 'objects', where: [review] }, { col: 'grating', op: 'eq', v: 'PRISM' }], 'spectra')).toEqual([{ col: 'grating', op: 'eq', v: 'PRISM' }]);
    // one alternative of a group it cannot answer: the whole group goes
    expect(kept([{ or: [z, review] }])).toEqual([]);
    expect(kept([{ exists: 'photometry', where: [{ col: 'band', op: 'eq', v: 'f444w' }] }])).toEqual([]);
  });

  it('lose a comment search, text and scope, and keep a name search', () => {
    expect(filtersFor(RELEASE, { ...DEFAULT_FILTERS, search: 'odd', search_scope: 'all_comments' }, 'objects')).toMatchObject({ search: '', search_scope: 'target_name' });
    expect(filtersFor(RELEASE, { ...DEFAULT_FILTERS, search: 'J1' }, 'objects').search).toBe('J1');
  });

  it('includes the old parameters of a saved link', () => {
    const q = new URLSearchParams('needs_review=true&tags=4&fields=cosmos');
    const filters = parseFiltersFromURL(q, 'objects');
    expect(filters.conditions.length).toBeGreaterThan(1);
    expect(filtersFor(RELEASE, filters, 'objects').conditions).toEqual([{ col: 'field', op: 'in', v: ['cosmos'] }]);
  });
});

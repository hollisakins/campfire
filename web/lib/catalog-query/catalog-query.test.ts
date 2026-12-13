// The predicate tree's web side (Catalog Read Model phase 3b): the leaf
// catalogue mirrors the database whitelist, the pills' tree shapes are the
// ones the SQL guard proves at parity, and a `?q=` round-trips.
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { CATALOGUE, CORRELATIONS, OPS_BY_TYPE, TREE_TABLES } from './catalogue';
import { describeNode, encodeConditions, parseConditions, rerootNodes, validateNode, type TreeNode } from './tree';
import { activeLinesOf, aggregateForm, distanceReferenceOf, filterNodes, legacyNodes, liftConditions, measurementColumnParams, normalizeFilters, selectionNodes } from './legacy';
import { displayParams, selectionParams, sortParams } from './selection';
import { DEFAULT_FILTERS } from '@/lib/actions/filter-params';
import { isValidSortColumn } from '@/lib/actions/spectra-types';
import { filtersToURLParams, parseFiltersFromURL, parseSortingFromURL } from '@/lib/utils/url-params';

const functionsSql = readFileSync(fileURLToPath(new URL('../../../supabase/schemas/functions.sql', import.meta.url)), 'utf8');

function jsonBody(fn: string): Record<string, Record<string, string>> {
  const start = functionsSql.indexOf(`CREATE OR REPLACE FUNCTION public.${fn}()`);
  const open = functionsSql.indexOf('$j$', start) + 3;
  const close = functionsSql.indexOf('$j$', open);
  return JSON.parse(functionsSql.slice(open, close));
}

describe('the leaf catalogue mirrors the whitelist', () => {
  it('has the same tables, columns and types as catalog_query_whitelist()', () => {
    const whitelist = jsonBody('catalog_query_whitelist');
    expect(Object.keys(whitelist).sort()).toEqual([...TREE_TABLES].sort());
    for (const table of TREE_TABLES) {
      const ours = Object.fromEntries(Object.entries(CATALOGUE[table]).map(([c, d]) => [c, d.type]));
      expect(ours, table).toEqual(whitelist[table]);
    }
  });

  it('has the same correlations as catalog_query_correlations()', () => {
    const correlations = jsonBody('catalog_query_correlations');
    for (const table of TREE_TABLES) {
      expect([...CORRELATIONS[table]].sort(), table).toEqual(Object.keys(correlations[table] ?? {}).sort());
    }
  });

  it('offers every operator the compiler takes for a type, and no other', () => {
    const body = functionsSql.slice(functionsSql.indexOf('CREATE OR REPLACE FUNCTION public.catalog_query_node_sql('));
    const ops = (type: string) => {
      const section = body.slice(body.indexOf(`WHEN '${type}'`), body.indexOf('ELSE RAISE EXCEPTION', body.indexOf(`WHEN '${type}'`)));
      return [...section.matchAll(/WHEN '([a-z_]+)'\s+THEN/g)].map((m) => m[1]).filter((op) => op !== type);
    };
    for (const [type, compiled] of [['num', ops('num')], ['text', ops('text')], ['bool', ops('bool')], ['bits', ops('bits')]] as const) {
      const ours = OPS_BY_TYPE[type].filter((op) => op !== 'is_null' && op !== 'not_null');
      expect([...ours].sort(), type).toEqual([...new Set(compiled)].sort());
    }
  });
});

describe('validateNode', () => {
  it('accepts the documented shapes and cleans them', () => {
    expect(validateNode({ col: 'objects.redshift', op: 'gt', v: 4.9, junk: 1 }, 'objects')).toEqual({ col: 'redshift', op: 'gt', v: 4.9 });
    expect(validateNode({ exists: 'lines', where: [{ col: 'line', op: 'eq', v: 'CIII1908' }], not: false }, 'objects'))
      .toEqual({ exists: 'lines', where: [{ col: 'line', op: 'eq', v: 'CIII1908' }] });
    expect(validateNode({ cone: { ra: 150.1, dec: 2.2, radius: 0.1 } }, 'objects')).toEqual({ cone: { ra: 150.1, dec: 2.2, radius: 0.1 } });
    expect(validateNode({ or: [{ col: 'needs_review', op: 'eq', v: true }, { col: 'redshift', op: 'is_null', v: null }] }, 'objects'))
      .toEqual({ or: [{ col: 'needs_review', op: 'eq', v: true }, { col: 'redshift', op: 'is_null' }] });
  });

  it('refuses what the whitelist does not know', () => {
    expect(validateNode({ col: 'passwd', op: 'eq', v: 1 }, 'objects')).toBeNull();
    expect(validateNode({ col: 'redshift', op: 'ilike', v: 'x' }, 'objects')).toBeNull();
    expect(validateNode({ col: 'redshift', op: 'gt', v: 'high' }, 'objects')).toBeNull();
    expect(validateNode({ col: 'redshift', op: 'between', v: [null, null] }, 'objects')).toBeNull();
    expect(validateNode({ exists: 'photometry' }, 'lines')).toBeNull();
    expect(validateNode({ cone: { ra: 1, dec: 2, radius: 11 } }, 'objects')).toBeNull();
    expect(validateNode({ cone: { ra: 1, dec: 2, radius: 1 } }, 'spectra')).toBeNull();
    expect(validateNode({ and: [] }, 'objects')).toBeNull();
    expect(validateNode({ exists: 'lines', where: [{ col: 'redshift', op: 'gt', v: 1 }] }, 'objects')).toBeNull();
  });
});

describe('the pills as a tree', () => {
  it('writes the shapes the SQL guard proves at parity with the legacy RPCs', () => {
    expect(legacyNodes({ redshift_min: 4.5, redshift_max: 6.5, redshift_quality: [3, 4] }, 'objects')).toEqual([
      { col: 'redshift_quality', op: 'in', v: [3, 4] },
      { col: 'redshift', op: 'between', v: [4.5, 6.5] },
    ]);
    expect(legacyNodes({ line: 'CIII1908', line_snr_min: 5 }, 'objects')).toEqual([
      { exists: 'lines', where: [{ col: 'line', op: 'eq', v: 'CIII1908' }, { col: 'snr', op: 'gte', v: 5 }, { exists: 'line_fits', where: [{ col: 'stale_redshift', op: 'eq', v: false }] }] },
    ]);
    expect(legacyNodes({ line: 'CIII1908', line_include_stale: true }, 'objects')).toEqual([
      { exists: 'lines', where: [{ col: 'line', op: 'eq', v: 'CIII1908' }] },
    ]);
    expect(legacyNodes({ band: 'f444w', band_mag_max: 25 }, 'objects')).toEqual([
      { exists: 'photometry', where: [{ col: 'band', op: 'eq', v: 'f444w' }, { col: 'mag', op: 'lte', v: 25 }] },
    ]);
    expect(legacyNodes({ gratings: ['G395M'], gratings_mode: 'any' }, 'objects')).toEqual([
      { exists: 'spectra', where: [{ col: 'grating', op: 'in', v: ['G395M'] }] },
    ]);
    expect(legacyNodes({ gratings: ['G395M', 'PRISM'], gratings_mode: 'all' }, 'objects')).toEqual([
      { exists: 'spectra', where: [{ col: 'grating', op: 'eq', v: 'G395M' }] },
      { exists: 'spectra', where: [{ col: 'grating', op: 'eq', v: 'PRISM' }] },
    ]);
    expect(legacyNodes({ gratings: ['G395M'], gratings_mode: 'none' }, 'objects')).toEqual([
      { exists: 'spectra', where: [{ col: 'grating', op: 'in', v: ['G395M'] }], not: true },
    ]);
    expect(legacyNodes({ fields: ['zzz_cq_field'], inspected_only: true }, 'objects')).toEqual([
      { col: 'field', op: 'in', v: ['zzz_cq_field'] },
      { col: 'redshift_quality', op: 'gt', v: 0 },
    ]);
    expect(legacyNodes({ coordinate_search: { ra: 150.1, dec: 2.2, radius: 6, radius_unit: 'arcmin' } }, 'objects')).toEqual([
      { cone: { ra: 150.1, dec: 2.2, radius: 0.1 } },
    ]);
    expect(legacyNodes({ dq_flags: [1, 4], dq_flags_mode: 'none' }, 'objects')).toEqual([]);
  });

  it('moves to the spectra root with the spectra view', () => {
    expect(legacyNodes({ programs: ['p'], fields: ['f'], gratings: ['PRISM'], max_snr_min: 5, redshift_min: 4, dq_flags: [1, 4], dq_flags_mode: 'any' }, 'spectra')).toEqual([
      { col: 'program_slug', op: 'in', v: ['p'] },
      { exists: 'targets', where: [{ col: 'field', op: 'in', v: ['f'] }] },
      { exists: 'objects', where: [{ col: 'redshift', op: 'gte', v: 4 }] },
      { col: 'signal_to_noise', op: 'gte', v: 5 },
      { col: 'grating', op: 'in', v: ['PRISM'] },
      { col: 'dq_flags', op: 'anybits', v: 5 },
    ]);
  });

  it('is accepted by the validator for every pill, on both roots', () => {
    const all = {
      ...DEFAULT_FILTERS, programs: ['p'], fields: ['f'], observations: ['o'], redshift_quality: [3, 4], redshift_min: 1, redshift_max: 2,
      max_snr_min: 3, max_exposure_time_max: 5000, gratings: ['PRISM', 'G395M'], gratings_mode: 'all' as const, list_ids: [1, 2], list_ids_mode: 'none' as const,
      dq_flags: [1], inspected_only: true, needs_review: true, has_photometry: false,
      coordinate_search: { ra: 1, dec: 2, radius: 1, radius_unit: 'arcmin' as const }, line: 'OIII5007', line_snr_min: 3, band: 'f444w', band_snr_min: 5,
    };
    for (const root of ['objects', 'spectra'] as const) {
      for (const node of legacyNodes(all, root)) expect(validateNode(node, root), `${root}: ${JSON.stringify(node)}`).toEqual(node);
    }
  });
});

describe('free conditions', () => {
  // a line cut the Line pill cannot hold (it has a component clause), so it stays a condition
  const line: TreeNode = { exists: 'lines', where: [{ col: 'line', op: 'eq', v: 'OIII5007' }, { col: 'snr', op: 'gte', v: 3 }, { col: 'component', op: 'eq', v: 'narrow' }] };
  const either: TreeNode = { or: [line, { exists: 'photometry', where: [{ col: 'band', op: 'eq', v: 'f444w' }, { col: 'mag', op: 'lte', v: 24 }] }] };

  it('is the state: the URL carries the tree, older links read as nodes', () => {
    const filters = { ...DEFAULT_FILTERS, conditions: [{ col: 'redshift', op: 'gte', v: 5 } as TreeNode, either] };
    const params = filtersToURLParams(filters, 1, 50, 'object_name', 'asc', 'objects');
    expect(params.has('z_min')).toBe(false);
    expect(JSON.parse(params.get('q')!)).toEqual({ and: filters.conditions });
    // the columns follow the rows the tree is sure of: `either` is an OR, so neither of its rows is one
    expect(parseFiltersFromURL(params)).toEqual(filters);
    const one = filtersToURLParams({ ...DEFAULT_FILTERS, conditions: [either] }, 1, 50, 'object_name', 'asc', 'objects');
    expect(JSON.parse(one.get('q')!)).toEqual(either);
    expect(encodeConditions([])).toBeNull();
    // a pill a caller still carries in its legacy slot is folded into the tree
    const folded = filtersToURLParams({ ...DEFAULT_FILTERS, fields: ['cosmos'], conditions: [line] }, 1, 50, 'object_name', 'asc', 'objects');
    expect(JSON.parse(folded.get('q')!)).toEqual({ and: [{ col: 'field', op: 'in', v: ['cosmos'] }, line] });
    // an older link: its parameters lead, then its q
    const old = parseFiltersFromURL(new URLSearchParams({ programs: 'jades,ceers', z_min: '4', quality: '3,4', q: JSON.stringify(line) }));
    expect(old.conditions).toEqual([
      { exists: 'targets', where: [{ col: 'program_slug', op: 'in', v: ['jades', 'ceers'] }] },
      { col: 'redshift_quality', op: 'in', v: [3, 4] },
      { col: 'redshift', op: 'gte', v: 4 },
      line,
    ]);
    expect(old.programs).toEqual([]);
  });

  it('normalizes into the pills the legacy RPCs take, and keeps the rest', () => {
    const q = JSON.stringify({ v: 1, and: [
      { col: 'redshift', op: 'gte', v: 4.9 },
      { exists: 'lines', where: [{ col: 'line', op: 'eq', v: 'CIII1908' }, { col: 'snr', op: 'gte', v: 5 }] },
      line,
      { exists: 'spectra', where: [{ col: 'grating', op: 'in', v: ['G395M'] }] },
    ] });
    const f = normalizeFilters(parseFiltersFromURL(new URLSearchParams({ q })), 'objects');
    expect(f.redshift_min).toBe(4.9);
    expect(f.line).toBe('CIII1908');
    expect(f.line_snr_min).toBe(5);
    expect(f.line_include_stale).toBe(true);
    expect(f.gratings).toEqual(['G395M']);
    expect(f.conditions).toEqual([line]);
    // and what lifted comes back as the same tree (in the pills' order)
    expect(filterNodes(f, 'objects')).toEqual([
      { col: 'redshift', op: 'gte', v: 4.9 },
      { exists: 'spectra', where: [{ col: 'grating', op: 'in', v: ['G395M'] }] },
      { exists: 'lines', where: [{ col: 'line', op: 'eq', v: 'CIII1908' }, { col: 'snr', op: 'gte', v: 5 }] },
      line,
    ]);
    // a node the pill holds exactly is the pill: `> 4.9` is not `≥ 4.9`, so it stays a condition
    const strict = normalizeFilters(parseFiltersFromURL(new URLSearchParams({ q: '{"col":"redshift","op":"gt","v":4.9}' })), 'objects');
    expect(strict.redshift_min).toBeNull();
    expect(strict.conditions).toEqual([{ col: 'redshift', op: 'gt', v: 4.9 }]);
    // a second node of the same pill shape stays a condition too (ANDed)
    const twice = normalizeFilters({ ...DEFAULT_FILTERS, conditions: [{ col: 'field', op: 'in', v: ['a'] }, { col: 'field', op: 'in', v: ['b'] }] }, 'objects');
    expect(twice.fields).toEqual(['a']);
    expect(twice.conditions).toEqual([{ col: 'field', op: 'in', v: ['b'] }]);
    // a boolean false fills its slot: a contradiction stays a contradiction
    const contra = normalizeFilters({ ...DEFAULT_FILTERS, conditions: [{ col: 'has_photometry', op: 'eq', v: false }, { col: 'has_photometry', op: 'eq', v: true }] }, 'objects');
    expect(contra.has_photometry).toBe(false);
    expect(contra.conditions).toEqual([{ col: 'has_photometry', op: 'eq', v: true }]);
  });

  it('drops an unreadable q whole', () => {
    expect(parseFiltersFromURL(new URLSearchParams({ q: '{"col":"passwd","op":"eq","v":1}', z_min: '2' })).conditions).toEqual([{ col: 'redshift', op: 'gte', v: 2 }]);
    expect(parseFiltersFromURL(new URLSearchParams({ q: 'not json' })).conditions).toEqual([]);
    expect(parseFiltersFromURL(new URLSearchParams({ q: '{"and":[{"col":"redshift","op":"gt","v":1},{"col":"nope","op":"gt","v":1}]}' })).conditions).toEqual([]);
    expect(parseConditions('{"v":2,"and":[{"col":"redshift","op":"gt","v":1}]}', 'objects')).toBeNull();
  });

  it('leaves a spectra-view grating exclusion in the tree (the spectra RPCs ignore the mode)', () => {
    const f = normalizeFilters({ ...DEFAULT_FILTERS, conditions: [{ col: 'grating', op: 'nin', v: ['PRISM'] }, { col: 'grating', op: 'in', v: ['G395M'] }] }, 'spectra');
    expect(f.gratings).toEqual(['G395M']);
    expect(f.conditions).toEqual([{ col: 'grating', op: 'nin', v: ['PRISM'] }]);
  });

  it('read against the view root from the URL', () => {
    const f = parseFiltersFromURL(new URLSearchParams({ view: 'spectra', q: '{"col":"signal_to_noise","op":"gte","v":5}' }));
    expect(normalizeFilters(f, 'spectra').max_snr_min).toBe(5);
    // a caller that queries objects (prev / next, the inspection queue) reads a spectra link as a card
    const asObjects = parseFiltersFromURL(new URLSearchParams({ view: 'spectra', q: '{"col":"signal_to_noise","op":"gte","v":5}' }), 'objects');
    expect(asObjects.conditions).toEqual([{ exists: 'spectra', where: [{ col: 'signal_to_noise', op: 'gte', v: 5 }] }]);
    expect(normalizeFilters(asObjects, 'objects').conditions).toEqual(asObjects.conditions);
    expect(parseFiltersFromURL(new URLSearchParams({ q: '{"col":"signal_to_noise","op":"gte","v":5}' })).conditions).toEqual([]);
  });

  it('re-roots when the view switches', () => {
    const fromObjects = rerootNodes([{ col: 'redshift', op: 'gt', v: 5 }, line, { cone: { ra: 1, dec: 2, radius: 0.1 } }], 'objects', 'spectra');
    expect(fromObjects).toEqual([
      { exists: 'objects', where: [{ col: 'redshift', op: 'gt', v: 5 }] },
      line,
      { exists: 'objects', where: [{ cone: { ra: 1, dec: 2, radius: 0.1 } }] },
    ]);
    for (const n of fromObjects) expect(validateNode(n, 'spectra')).toEqual(n);
    // and back: the exists over the new root flattens
    expect(rerootNodes(fromObjects, 'spectra', 'objects')).toEqual([{ col: 'redshift', op: 'gt', v: 5 }, line, { cone: { ra: 1, dec: 2, radius: 0.1 } }]);
    const lifted = liftConditions(rerootNodes(fromObjects, 'spectra', 'objects'), DEFAULT_FILTERS, 'objects');
    expect(lifted.coordinate_search).toEqual({ ra: 1, dec: 2, radius: 0.1, radius_unit: 'degrees' });
    expect(lifted.conditions).toEqual([{ col: 'redshift', op: 'gt', v: 5 }, line]);
  });

  it('show every line and band the rows are sure of, never one a filter implies', () => {
    expect(activeLinesOf({ ...DEFAULT_FILTERS, conditions: [either] })).toEqual([]);
    expect(activeLinesOf({ ...DEFAULT_FILTERS, show_lines: ['Halpha', 'CIII1907', 'OIII5007'] })).toEqual(['Halpha', 'OIII5007']);
    expect(distanceReferenceOf({ ...DEFAULT_FILTERS, conditions: [{ cone: { ra: 150, dec: 2, radius: 0.1 } }] }, 'objects')).toEqual({ ra: 150, dec: 2 });
    expect(distanceReferenceOf(DEFAULT_FILTERS, 'objects')).toBeNull();
    // the columns follow the rows the tree is sure of: every one (#660), from any link
    const rows = { ...DEFAULT_FILTERS, conditions: [...legacyNodes({ band: 'f444w', band_mag_max: 27 }, 'objects'), line, either] };
    const params = filtersToURLParams(rows, 1, 50, 'object_name', 'asc', 'objects');
    expect(params.has('col_line')).toBe(false);
    expect(parseFiltersFromURL(params).show_bands).toEqual(['f444w']);
    // the line inside `either` (an OR) is not a column
    expect(parseFiltersFromURL(params).show_lines).toEqual(['OIII5007']);
    expect(parseFiltersFromURL(new URLSearchParams({ q: JSON.stringify(either) })).show_lines).toEqual([]);
    expect(parseFiltersFromURL(new URLSearchParams({ line: 'Halpha' })).show_lines).toEqual(['Halpha']);
    expect(parseFiltersFromURL(new URLSearchParams({ z_min: '4' })).show_lines).toEqual([]);
    const pill = normalizeFilters({ ...DEFAULT_FILTERS, conditions: legacyNodes({ line: 'Halpha', line_snr_min: 3 }, 'objects') }, 'objects');
    // the column parameters: each shown key with the window of its own row; the stale flag is the pill's when a pill is set
    const cols = measurementColumnParams({ ...pill, conditions: [...pill.conditions, line, ...legacyNodes({ band: 'f444w', band_mag_max: 27, band_snr_min: 5 }, 'objects')], show_lines: ['Halpha', 'OIII5007', 'CIII1907'], show_bands: ['f444w'] }, 'objects');
    expect(cols.p_line_columns).toEqual({ Halpha: { snr_min: 3 }, OIII5007: { snr_min: 3 } });
    expect(cols.p_band_columns).toEqual({ f444w: { mag_max: 27, snr_min: 5 } });
    expect('p_line_include_stale' in cols).toBe(false);
    const noPill = measurementColumnParams({ ...DEFAULT_FILTERS, conditions: [line], show_lines: ['OIII5007'] }, 'objects');
    expect(noPill.p_line_include_stale).toBe(true);
    expect(measurementColumnParams(DEFAULT_FILTERS, 'objects')).toEqual({});
    expect('p_line_columns' in displayParams(DEFAULT_FILTERS, 'objects')).toBe(false);
    // and a measurement column is a sort key of its own
    expect(isValidSortColumn('line_snr:OIII5007', 'objects')).toBe(true);
    expect(isValidSortColumn('band_mag:f444w', 'spectra')).toBe(true);
    expect(isValidSortColumn('line_snr:', 'objects')).toBe(false);
    expect(parseSortingFromURL(new URLSearchParams({ sort: 'line_snr:OIII5007', dir: 'desc' }), 'objects')).toEqual({ sortColumn: 'line_snr:OIII5007', sortDirection: 'desc' });
  });

  it('describe themselves', () => {
    expect(describeNode(either, 'objects')).toBe('any of: has a line where Line = OIII5007 and S/N ≥ 3 and Component = narrow; has photometry where Band = f444w and Magnitude ≤ 24 AB');
    expect(describeNode({ exists: 'spectra', not: true, where: [{ col: 'grating', op: 'eq', v: 'G395M' }] }, 'objects')).toBe('has no spectrum where Grating = G395M');
    expect(describeNode({ cone: { ra: 150.1, dec: 2.2, radius: 1 / 60 } }, 'objects')).toBe('within 1′ of 150.10000, 2.20000');
  });
});

describe('the one selection path', () => {
  // every filter the pills set: none of it may reach an RPC except through the tree
  const everything = {
    ...DEFAULT_FILTERS,
    programs: ['p1'], fields: ['cosmos'], gratings: ['PRISM'], observations: ['o1'], redshift_quality: [3],
    redshift_min: 1, redshift_max: 5, max_snr_min: 2, max_snr_max: 50, max_exposure_time_min: 10, max_exposure_time_max: 1e5,
    list_ids: [7], dq_flags: [1], inspected_only: true, needs_review: false, has_photometry: true,
    coordinate_search: { ra: 150, dec: 2, radius: 10, radius_unit: 'arcsec' as const },
    line: 'OIII5007', line_snr_min: 5, band: 'f444w', band_mag_max: 27,
  };

  it('sends the scope and the searches, never a filter parameter', () => {
    for (const root of ['objects', 'spectra'] as const) {
      const keys = Object.keys({ ...selectionParams(everything, ['p1'], 'u'), ...displayParams(everything, root) });
      for (const k of ['p_filter_programs', 'p_fields', 'p_gratings', 'p_observations', 'p_redshift_quality', 'p_redshift_min',
        'p_max_snr_min', 'p_max_exposure_time_min', 'p_list_ids', 'p_dq_flags_include_any', 'p_inspected_only',
        'p_needs_review', 'p_has_photometry']) {
        expect(keys).not.toContain(k);
      }
    }
  });

  it('routes the search box by scope', () => {
    expect(selectionParams({ search: ' 1234 ' }, ['p'], 'u')).toEqual({
      p_program_slugs: ['p'], p_search: '1234', p_comment_search: null, p_comment_search_scope: null, p_comment_user_id: null,
    });
    expect(selectionParams({ search: 'broad', search_scope: 'my_comments' }, ['p'], 'u')).toMatchObject({
      p_search: null, p_comment_search: 'broad', p_comment_search_scope: 'just_me', p_comment_user_id: 'u',
    });
    expect(selectionParams({ search: 'broad', search_scope: 'all_comments' }, ['p'], 'u').p_comment_search_scope).toBe('everyone');
  });

  it('keeps the display knobs from narrowing: the radius is the whole sky', () => {
    const d = displayParams(everything, 'objects');
    expect(d).toMatchObject({ p_line: 'OIII5007', p_line_snr_min: 5, p_band: 'f444w', p_band_mag_max: 27, p_coord_ra: 150, p_coord_dec: 2, p_radius_degrees: 180 });
    // the pill's own window is also a top-level node of the tree, so re-applying it is a no-op
    const tree = filterNodes(everything, 'objects');
    expect(tree).toContainEqual({ exists: 'lines', where: [{ col: 'line', op: 'eq', v: 'OIII5007' }, { col: 'snr', op: 'gte', v: 5 }, { exists: 'line_fits', where: [{ col: 'stale_redshift', op: 'eq', v: false }] }] });
    expect(tree).toContainEqual({ exists: 'photometry', where: [{ col: 'band', op: 'eq', v: 'f444w' }, { col: 'mag', op: 'lte', v: 27 }] });
    // a cone condition alone is the reference too
    expect(displayParams({ ...DEFAULT_FILTERS, conditions: [{ cone: { ra: 1, dec: 2, radius: 0.1 } }] }, 'objects')).toMatchObject({ p_coord_ra: 1, p_coord_dec: 2, p_radius_degrees: 180 });
    // an unknown line never reaches an RPC
    expect('p_line' in displayParams({ line: 'NOPE' }, 'objects')).toBe(false);
    expect(displayParams(DEFAULT_FILTERS, 'spectra')).toEqual({});
  });

  it('orders the queue and prev / next as the table: the reference position always, the window only for its sort', () => {
    // the default sort turns into distance on the RPC side, as in the table
    expect(sortParams(everything, 'objects', 'object_id')).toEqual({ p_coord_ra: 150, p_coord_dec: 2, p_radius_degrees: 180 });
    expect(sortParams(everything, 'objects', 'line_snr')).toMatchObject({ p_line: 'OIII5007', p_line_snr_min: 5, p_coord_ra: 150 });
    expect(sortParams(everything, 'objects', 'line_snr')).not.toHaveProperty('p_band');
    expect(sortParams({ ...DEFAULT_FILTERS, band: 'f444w' }, 'objects', 'redshift')).toEqual({});
  });
});

describe('the line / band pill selects on the object\'s aggregates', () => {
  const lineEq = { col: 'line', op: 'eq', v: 'OIII5007' } as const;
  const fresh = { exists: 'line_fits', where: [{ col: 'stale_redshift', op: 'eq', v: false }] } as const;
  const bandEq = { col: 'band', op: 'eq', v: 'f444w' } as const;

  it('adds "no counted row above" for an upper S/N bound, with the same fresh gate', () => {
    const node = legacyNodes({ line: 'OIII5007', line_snr_min: 3, line_snr_max: 10 }, 'objects')[0];
    expect(aggregateForm(node)).toEqual([
      node,
      { exists: 'lines', not: true, where: [lineEq, fresh, { col: 'snr', op: 'gt', v: 10 }] },
    ]);
    // a lower bound alone is already the aggregate's
    const low = legacyNodes({ line: 'OIII5007', line_snr_min: 3 }, 'objects')[0];
    expect(aggregateForm(low)).toEqual([low]);
  });

  it('bounds min(mag) and max(snr) of the band each on its own', () => {
    const node = legacyNodes({ band: 'f444w', band_mag_min: 22, band_mag_max: 27, band_snr_min: 5, band_snr_max: 100 }, 'objects')[0];
    expect(aggregateForm(node)).toEqual([
      { exists: 'photometry', where: [bandEq, { col: 'mag', op: 'between', v: [22, 27] }] },
      { exists: 'photometry', where: [bandEq, { col: 'snr', op: 'between', v: [5, 100] }] },
      { exists: 'photometry', not: true, where: [bandEq, { col: 'mag', op: 'lt', v: 22 }] },
      { exists: 'photometry', not: true, where: [bandEq, { col: 'snr', op: 'gt', v: 100 }] },
    ]);
    const plain = legacyNodes({ band: 'f444w' }, 'objects')[0];
    expect(aggregateForm(plain)).toEqual([plain]);
  });

  it('applies to the pills only: a free condition, the URL and the columns keep the node', () => {
    const f = normalizeFilters({ ...DEFAULT_FILTERS, line: 'OIII5007', line_snr_max: 10, line_include_stale: true, show_lines: ['OIII5007'] }, 'objects');
    expect(selectionNodes(f, 'objects')).toHaveLength(2);
    expect(filterNodes(f, 'objects')).toHaveLength(1);
    // a line node inside an OR is a free condition, not the pill: it means what it says
    const free = { or: [{ exists: 'lines', where: [lineEq, { col: 'snr', op: 'lte', v: 10 }] }, { col: 'photo_z', op: 'gte', v: 5 }] } as TreeNode;
    const cond = normalizeFilters({ ...DEFAULT_FILTERS, conditions: [free] }, 'objects');
    expect(selectionNodes(cond, 'objects')).toEqual([free]);
    expect(measurementColumnParams(f, 'objects').p_line_columns).toEqual({ OIII5007: { snr_max: 10 } });
  });
});

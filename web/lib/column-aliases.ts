/**
 * Old column names in saved portal URLs, read as the new ones.
 *
 * The database renamed its columns so that `<thing>_id` is always the integer
 * key and `<thing>_name` the text name (`objects.id` -> `objects.object_id`,
 * `objects.object_id` -> `objects.object_name`, ...). The portal's URLs name
 * columns in three places: the `?q=` filter tree, `?sort=` and `?scope=`. A
 * bookmark written before the rename is read through this map, at the one
 * place each parameter is parsed:
 *
 *   ?q=      `parseConditions` (lib/catalog-query/tree.ts), before validation
 *   ?sort=   `parseSortingFromURL` (lib/utils/url-params.ts)
 *   ?scope=  `parseFiltersFromURL` (lib/utils/url-params.ts)
 *
 * What the app writes always uses the new names, so an upgraded link is
 * rewritten the next time the page updates its URL.
 *
 * The ambiguous columns. `objects.object_id`, `targets.target_id` and
 * `spectra.spectrum_id` are valid new names (the integer key) and also old
 * names (the text name). A tree leaf on one of them is told apart by its
 * value, which the old and new columns' types make sound:
 *   - a string value (or any string in a list), or the text operator
 *     `ilike`, can only be the old name column: it reads as `*_name`;
 *   - a number value can only be the new key (the old text column never
 *     took one): it stays;
 *   - an operator without a value (`is_null`, `not_null`) cannot be told
 *     apart. It stays on the key, which gives the same rows: the name and the
 *     key are both NOT NULL, so either column answers the same.
 * `?sort=` has no such case: a key is not a sort column, so a sort on
 * `object_id`, `target_id` or `spectrum_id` is always the old name sort.
 *
 * Old columns with no new one: `line_fits.target_id` (dropped; it was the
 * copy of the fit's spectrum's target name) reads as an exists over the fit's
 * spectrum on `target_name`, the same rows. `targets.redshift_auto`,
 * `targets.spectral_features` and `dq_flags` (targets and spectra) were
 * dropped with no equivalent: a tree naming them is refused as before for
 * unknown columns.
 */
import type { TreeTable } from '@/lib/catalog-query/catalogue';

/** Old -> new tree column names, per table. */
export const TREE_COLUMN_ALIASES: Partial<Record<TreeTable, Readonly<Record<string, string>>>> = {
  objects: { id: 'object_id', object_id: 'object_name' },
  targets: { id: 'target_id', target_id: 'target_name' },
  spectra: { id: 'spectrum_id', spectrum_id: 'spectrum_name', target_id: 'target_name' },
  line_fits: { object_id: 'fit_object_name' },
  catalog_matches: { id: 'match_id' },
};

/** Old names that are also new column names (the key): decided by the leaf's value. */
const AMBIGUOUS: Partial<Record<TreeTable, string>> = {
  objects: 'object_id',
  targets: 'target_id',
  spectra: 'spectrum_id',
};

/** Old -> new `?sort=` columns (both view modes). */
export const SORT_COLUMN_ALIASES: Readonly<Record<string, string>> = {
  object_id: 'object_name',
  target_id: 'target_name',
  spectrum_id: 'spectrum_name',
};

/** Old -> new `?scope=` values (the search box's scope). */
export const SEARCH_SCOPE_ALIASES: Readonly<Record<string, string>> = {
  target_id: 'target_name',
};

/** The sort column an old `?sort=` value means now (unchanged when it is not an old name). */
export function upgradeSortColumn(column: string): string {
  return Object.prototype.hasOwnProperty.call(SORT_COLUMN_ALIASES, column) ? SORT_COLUMN_ALIASES[column] : column;
}

/** The search scope an old `?scope=` value means now (unchanged when it is not an old name). */
export function upgradeSearchScope(scope: string): string {
  return Object.prototype.hasOwnProperty.call(SEARCH_SCOPE_ALIASES, scope) ? SEARCH_SCOPE_ALIASES[scope] : scope;
}

function isRecord(x: unknown): x is Record<string, unknown> {
  return typeof x === 'object' && x !== null && !Array.isArray(x);
}

const TABLES: readonly string[] = [
  'objects', 'targets', 'spectra', 'lines', 'line_fits', 'photometry', 'catalog_matches', 'object_list_members',
];

/** True when a leaf on an ambiguous column can only mean the old (text) name column. */
function meansOldName(leaf: Record<string, unknown>): boolean {
  if (leaf.op === 'ilike') return true;
  const v = leaf.v;
  return typeof v === 'string' || (Array.isArray(v) && v.some((x) => typeof x === 'string'));
}

function upgradeLeaf(leaf: Record<string, unknown>, table: string): Record<string, unknown> {
  const raw = leaf.col;
  if (typeof raw !== 'string') return leaf;
  let col = raw;
  const dot = col.indexOf('.');
  if (dot >= 0) {
    if (col.slice(0, dot) !== table) return leaf;  // validation refuses it
    col = col.slice(dot + 1);
  }
  const t = table as TreeTable;
  if (t === 'line_fits' && col === 'target_id') {
    return { exists: 'spectra', where: [{ ...leaf, col: 'target_name' }] };
  }
  const aliases = TREE_COLUMN_ALIASES[t];
  if (!aliases || !Object.prototype.hasOwnProperty.call(aliases, col)) return leaf;
  if (AMBIGUOUS[t] === col && !meansOldName(leaf)) return leaf;
  return { ...leaf, col: aliases[col] };
}

/**
 * A raw `?q=` tree (parsed JSON, not yet validated) with old column names
 * read as the new ones, against `table`. Anything that is not a recognisable
 * node is returned as it is, for the validator to refuse.
 */
export function upgradeTree(x: unknown, table: string): unknown {
  if (!isRecord(x)) return x;
  if ('and' in x || 'or' in x) {
    const out: Record<string, unknown> = { ...x };
    for (const key of ['and', 'or'] as const) {
      if (Array.isArray(x[key])) out[key] = (x[key] as unknown[]).map((c) => upgradeTree(c, table));
    }
    return out;
  }
  if ('exists' in x) {
    const child = x.exists;
    if (typeof child !== 'string' || !TABLES.includes(child) || !Array.isArray(x.where)) return x;
    return { ...x, where: (x.where as unknown[]).map((w) => upgradeTree(w, child)) };
  }
  if ('col' in x) return upgradeLeaf(x, table);
  return x;
}

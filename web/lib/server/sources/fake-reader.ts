/**
 * A SchemaReader over rows held in memory, for tests: the same contract as
 * the database functions for the shapes the adapters send (predicates, and /
 * or groups, a cone, `exists` through a join the caller names). Not used by
 * the app.
 */
import fs from 'node:fs';
import path from 'node:path';
import type { TreeNode } from '@/lib/catalog-query/tree';
import type { QueryOptions, QueryResult, Row, SchemaReader, SourceSummary } from './reader';

type Tables = Record<string, Row[]>;
/** How an `exists` child joins its parent: child rows of a parent row. */
export type Joins = Record<string, (parent: Row, tables: Tables) => Row[]>;

/** A LIKE pattern (`%`, `_`, backslash escapes) as a case-insensitive RegExp. */
function likeToRegExp(pattern: string): RegExp {
  const literal = (c: string) => c.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  let re = '';
  for (let i = 0; i < pattern.length; i += 1) {
    const c = pattern[i];
    if (c === '\\' && i + 1 < pattern.length) { i += 1; re += literal(pattern[i]); }
    else if (c === '%') re += '.*';
    else if (c === '_') re += '.';
    else re += literal(c);
  }
  return new RegExp(`^${re}$`, 'i');
}

function matches(row: Row, node: TreeNode | null | undefined, table: string, tables: Tables, joins: Joins): boolean {
  if (!node) return true;
  if ('and' in node) return node.and.every((n) => matches(row, n, table, tables, joins));
  if ('or' in node) return node.or.some((n) => matches(row, n, table, tables, joins));
  if ('cone' in node) {
    const { ra, dec, radius } = node.cone;
    return Math.hypot((Number(row.ra) - ra) * Math.cos((dec * Math.PI) / 180), Number(row.dec) - dec) <= radius;
  }
  if ('exists' in node) {
    const join = joins[`${table}.${node.exists}`];
    if (!join) throw new Error(`fake reader: no join ${table}.${node.exists}`);
    const any = join(row, tables).some((child) => (node.where ?? []).every((n) => matches(child, n, node.exists, tables, joins)));
    return node.not ? !any : any;
  }
  const v = row[node.col];
  const want = node.v;
  switch (node.op) {
    case 'eq': return v === want;
    case 'neq': return v !== want;
    case 'in': return Array.isArray(want) && want.includes(v as never);
    case 'nin': return Array.isArray(want) && !want.includes(v as never);
    case 'gt': return v != null && (v as number) > (want as number);
    case 'gte': return v != null && (v as number) >= (want as number);
    case 'lt': return v != null && (v as number) < (want as number);
    case 'lte': return v != null && (v as number) <= (want as number);
    case 'between': {
      const [lo, hi] = want as [number | null, number | null];
      return v != null && (lo === null || (v as number) >= lo) && (hi === null || (v as number) <= hi);
    }
    case 'is_null': return v == null;
    case 'not_null': return v != null;
    case 'ilike': return typeof v === 'string' && likeToRegExp(String(want)).test(v);
    default: throw new Error(`fake reader: operator ${node.op}`);
  }
}

export function fakeReader(
  kind: 'release' | 'snapshot', tables: Tables, joins: Joins = {}, summary?: Partial<SourceSummary>,
): SchemaReader & { calls: { table: string; options: QueryOptions }[] } {
  const calls: { table: string; options: QueryOptions }[] = [];
  async function query<T = Row>(table: string, options: QueryOptions = {}): Promise<QueryResult<T>> {
    calls.push({ table, options });
    const all = tables[table];
    if (!all) throw new Error(`fake reader: no table ${table}`);
    let rows = all.filter((r) => matches(r, options.tree, table, tables, joins));
    if (options.sort && !options.sort.includes(':')) {
      const s = options.sort;
      const dir = options.direction === 'desc' ? -1 : 1;
      rows = [...rows].sort((a, b) => {
        if (a[s] == null) return b[s] == null ? 0 : 1;
        if (b[s] == null) return -1;
        return (a[s] as number) < (b[s] as number) ? -dir : (a[s] as number) > (b[s] as number) ? dir : 0;
      });
    }
    const offset = options.offset ?? 0;
    return {
      rows: rows.slice(offset, offset + (options.limit ?? 50)) as T[],
      total: options.count ? rows.length : null,
    };
  }
  return {
    kind,
    tag: 'DR-test',
    calls,
    query,
    async all<T = Row>(table: string, tree: TreeNode | null, max = 5000) {
      return (await query<T>(table, { tree, limit: max })).rows;
    },
    async summary() {
      return { programs: [], observations: [], fields: [], gratings: [], bands: [], totals: {}, ...summary };
    },
    async neighbors(table, options) {
      const { rows } = await query(table, { tree: options.tree, sort: options.sort, direction: options.direction, limit: 100000 });
      const i = rows.findIndex((r) => r[options.nameCol] === options.name);
      if (i < 0) return null;
      const name = (r: Row | undefined) => (r ? String(r[options.nameCol]) : null);
      return { prev: name(rows[i - 1]), next: name(rows[i + 1]), index: i + 1, total: rows.length };
    },
  };
}

/** One CSV line into fields (double-quoted fields may hold commas). */
function splitCsv(line: string): string[] {
  const out: string[] = [];
  let cur = '';
  let quoted = false;
  for (let i = 0; i < line.length; i += 1) {
    const c = line[i];
    if (quoted) {
      if (c === '"' && line[i + 1] === '"') { cur += '"'; i += 1; } else if (c === '"') quoted = false; else cur += c;
    } else if (c === '"') quoted = true;
    else if (c === ',') { out.push(cur); cur = ''; } else cur += c;
  }
  out.push(cur);
  return out;
}

/**
 * The tables of a release tree on disk (the checked-in golden release of a
 * data model, python/tests/data/golden/<model>), typed as the index loader
 * types them: from the tree's own docs/data-model.json.
 */
export function goldenTables(root: string): Tables {
  const model = JSON.parse(fs.readFileSync(path.join(root, 'docs', 'data-model.json'), 'utf8')) as {
    tables: Record<string, { name: string; columns: { name: string; type: string }[] }>;
  };
  const types = new Map<string, Map<string, string>>();
  for (const t of Object.values(model.tables)) types.set(t.name, new Map(t.columns.map((c) => [c.name, c.type])));
  const out: Tables = {};
  for (const file of fs.readdirSync(path.join(root, 'tables')).filter((f) => f.endsWith('.ecsv'))) {
    const name = file.replace(/\.ecsv$/, '');
    const lines = fs.readFileSync(path.join(root, 'tables', file), 'utf8').split('\n').filter((l) => l && !l.startsWith('#'));
    const header = splitCsv(lines[0]);
    const typed = types.get(name) ?? new Map<string, string>();
    out[name] = lines.slice(1).map((line) => {
      const cells = splitCsv(line);
      const row: Row = {};
      header.forEach((col, i) => {
        const raw = cells[i] ?? '';
        const type = typed.get(col) ?? (col.endsWith('_flux') || col.endsWith('_flux_err') ? 'float64' : 'string');
        if (raw === '') row[col] = null;
        else if (type === 'int64' || type === 'float64') row[col] = Number(raw);
        else if (type === 'bool') row[col] = raw === 'True';
        // a typed list of numbers arrives as numbers, as release_query gives a bigint[] / double precision[]
        else if (type === 'list<int64>' || type === 'list<float64>') row[col] = raw.split(',').map(Number);
        else if (type === 'list' || type === 'list<string>') row[col] = raw.split(',');
        else row[col] = raw;
      });
      return row;
    });
  }
  return out;
}

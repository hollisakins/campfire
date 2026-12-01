/**
 * A release's tables as ECSV: what a reader downloads from the release page.
 *
 * The export files are JSON Lines (the format the client and the API merge
 * on, with nested columns). A reader gets each table as ECSV, which astropy
 * reads with units and types. The columns are declared once, in
 * `dr-tables.json` (a mirror of `python/campfire/dr_tables.json`; edit that
 * one):
 *
 * - a list column becomes a comma-separated string;
 * - line fits get one set of columns per emission line (`<line>_flux`, ...),
 *   in order of rest wavelength; photometry one set per band;
 * - a column the declaration does not know is kept, after the declared ones.
 *
 * This is the same writer as `python/campfire/dr_ecsv.py`, which builds the
 * prebuilt public files and the bundle: the two must give the same text for
 * the same rows (`dr-ecsv.fixture.json`, checked by the tests on both sides).
 * Numbers are written as `String(x)` writes them; the Python side follows.
 */
import schemaJson from './dr-tables.json';

export type Row = Record<string, unknown>;

type ColumnSpec = [string, string, string?];
interface TableSpec {
  name: string;
  columns: ColumnSpec[];
  drop?: string[];
  extract?: [string, string[], string][];
  wide?: { path: string[]; order_by: string | null; fields: ColumnSpec[] };
}
interface Column { name: string; datatype: string; unit: string | null; get: string[] | null }

const SCHEMA = schemaJson as unknown as Record<string, TableSpec | string>;

function spec(stream: string): TableSpec {
  const s = SCHEMA[stream];
  return s && typeof s === 'object' ? s : { name: stream, columns: [] };
}

/** The name a table goes by in file names (the manifest is `files`). */
export function tableName(stream: string): string {
  return spec(stream).name;
}

export function formatNumber(x: number): string {
  if (Number.isNaN(x)) return 'nan';
  if (x === Infinity) return 'inf';
  if (x === -Infinity) return '-inf';
  return String(x === 0 ? 0 : x);
}

function text(v: unknown): string {
  if (typeof v === 'string') return v;
  if (typeof v === 'boolean') return v ? 'True' : 'False';
  if (typeof v === 'number') return formatNumber(v);
  return JSON.stringify(v);
}

function quote(s: string): string {
  if (s === '' || s !== s.trim() || s.startsWith('#') || /[",\n\r]/.test(s)) return `"${s.replace(/"/g, '""')}"`;
  return s;
}

/** One value as ECSV text; a missing value is an empty field. */
function cell(v: unknown, datatype: string): string {
  if (v === null || v === undefined) return '';
  if (datatype === 'list') return quote(Array.isArray(v) ? v.map(text).join(',') : text(v));
  if (datatype === 'string') return quote(text(v));
  if (datatype === 'bool') return v ? 'True' : 'False';
  if (typeof v === 'number') return formatNumber(v);
  return quote(text(v));
}

function dig(row: Row, path: string[]): unknown {
  let v: unknown = row;
  for (const k of path) v = v && typeof v === 'object' && !Array.isArray(v) ? (v as Row)[k] : undefined;
  return v;
}

function infer(values: unknown[]): string {
  const kinds = new Set<string>();
  for (const v of values) {
    if (v === null || v === undefined) continue;
    kinds.add(typeof v === 'boolean' ? 'bool' : typeof v === 'number' ? 'float64' : Array.isArray(v) ? 'list' : 'string');
  }
  return kinds.size === 1 ? [...kinds][0] : 'string';
}

const byCodePoint = (a: string, b: string): number => (a < b ? -1 : a > b ? 1 : 0);

/** The columns of *stream*'s table for these rows, and each row's cells. */
export function flatten(stream: string, rows: Row[]): { columns: Column[]; cells: string[][] } {
  const s = spec(stream);
  const columns: Column[] = s.columns.map((c) => ({ name: c[0], datatype: c[1], unit: c[2] ?? null, get: null }));
  for (const [name, path, datatype] of s.extract ?? []) columns.push({ name, datatype, unit: null, get: [...path] });
  const known = new Set<string>([
    ...columns.map((c) => c.name), ...(s.drop ?? []),
    ...(s.wide ? [s.wide.path[0]] : []), ...(s.extract ?? []).map((e) => e[1][0]),
  ]);
  const extra = new Set<string>();
  for (const r of rows) for (const k of Object.keys(r)) if (!known.has(k)) extra.add(k);
  for (const name of [...extra].sort(byCodePoint)) {
    columns.push({ name, datatype: infer(rows.map((r) => r[name])), unit: null, get: null });
  }
  const wide = s.wide;
  if (wide) {
    const order = new Map<string, number | null>();
    for (const r of rows) {
      const entries = dig(r, wide.path);
      if (!entries || typeof entries !== 'object') continue;
      for (const [key, entry] of Object.entries(entries as Row)) {
        const raw = wide.order_by && entry && typeof entry === 'object' ? (entry as Row)[wide.order_by] : null;
        const at = typeof raw === 'number' ? raw : null;
        if (!order.has(key) || (order.get(key) === null && at !== null)) order.set(key, at);
      }
    }
    const keys = [...order.keys()].sort((a, b) => {
      const x = order.get(a) ?? null;
      const y = order.get(b) ?? null;
      if ((x === null) !== (y === null)) return x === null ? 1 : -1;
      return (x ?? 0) - (y ?? 0) || byCodePoint(a, b);
    });
    for (const key of keys) {
      for (const f of wide.fields) {
        columns.push({ name: `${key}_${f[0]}`, datatype: f[1], unit: f[2] ?? null, get: [...wide.path, key, f[0]] });
      }
    }
  }
  const cells = rows.map((r) => columns.map((c) => cell(c.get ? dig(r, c.get) : r[c.name], c.datatype)));
  return { columns, cells };
}

/** The ECSV text of *stream*'s table; *meta* goes in the header. */
export function toEcsv(stream: string, rows: Row[], meta?: Record<string, unknown>): string {
  const { columns, cells } = flatten(stream, rows);
  const head = ['# %ECSV 1.0', '# ---', "# delimiter: ','", '# datatype:'];
  for (const c of columns) {
    const entry: Record<string, string> = { name: c.name };
    if (c.unit) entry.unit = c.unit;
    entry.datatype = c.datatype === 'list' ? 'string' : c.datatype;
    head.push(`# - ${JSON.stringify(entry)}`);
  }
  if (meta) head.push(`# meta: ${JSON.stringify(meta)}`);
  head.push('# schema: astropy-2.0');
  head.push(columns.map((c) => quote(c.name)).join(','));
  return `${[...head, ...cells.map((r) => r.join(','))].join('\n')}\n`;
}

/**
 * A table of the live catalog as ECSV, which astropy reads with units
 * (`Table.read(path)`). The text is the one a release's tables have
 * (python/campfire/dr_ecsv.py): numbers as JavaScript writes them, a list as
 * one comma-separated string, a missing value as an empty field.
 */
export interface EcsvColumn {
  name: string;
  /** The column's type in the data model (`model/model.json`). */
  type: string;
  unit: string | null;
  description: string | null;
}

const SCALAR = new Set(['int64', 'float64', 'bool']);

const quote = (s: string) => (s === '' || s !== s.trim() || s.startsWith('#') || /[",\n\r]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s);
const text = (v: unknown) => (typeof v === 'string' ? v : typeof v === 'boolean' ? (v ? 'True' : 'False') : typeof v === 'object' ? JSON.stringify(v) : String(v));

function cell(v: unknown, type: string): string {
  if (v === null || v === undefined) return '';
  if (Array.isArray(v)) return quote(v.map(text).join(','));
  return SCALAR.has(type) ? text(v) : quote(text(v));
}

export function ecsvText(columns: EcsvColumn[], rows: unknown[][], meta: Record<string, unknown>): string {
  const head = ['# %ECSV 1.0', '# ---', "# delimiter: ','", '# datatype:'];
  for (const c of columns) {
    head.push(`# - ${JSON.stringify({
      name: c.name, ...(c.unit ? { unit: c.unit } : {}), datatype: SCALAR.has(c.type) ? c.type : 'string',
      ...(c.description ? { description: c.description } : {}),
    })}`);
  }
  head.push(`# meta: ${JSON.stringify(meta)}`, '# schema: astropy-2.0', columns.map((c) => quote(c.name)).join(','));
  return [...head, ...rows.map((r) => r.map((v, i) => cell(v, columns[i].type)).join(','))].join('\n') + '\n';
}

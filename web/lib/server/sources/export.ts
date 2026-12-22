import type { ViewMode } from '@/lib/actions/spectra-types';
import type { SpectrumTarget } from '@/lib/types';
import type { CatalogAdapter, ListArgs } from './adapter';

/**
 * The filtered list of a release or snapshot as CSV: the rows the list page
 * shows, every page of them, read through the same adapter. For a snapshot
 * that makes it a per-reader export: the rows are the ones the row rules
 * give this account, and the object counts are the ones recomputed for it.
 * (A release's whole tables are prebuilt files in its bundle; this is the
 * filtered view.)
 */

/** The most rows one export holds (the live CSV export's cap). */
export const EXPORT_ROW_LIMIT = 50000;
const PAGE = 500;

type Cell = string | number | boolean | null | undefined;

type Row = SpectrumTarget & { spectrum_files?: string[] };

const OBJECT_COLUMNS: [string, (r: Row) => Cell][] = [
  ['object_name', (r) => r.target_name],
  ['field', (r) => r.field],
  ['ra', (r) => r.ra],
  ['dec', (r) => r.dec],
  ['redshift', (r) => r.redshift],
  ['redshift_quality', (r) => r.redshift_quality],
  ['redshift_auto', (r) => r.redshift_auto],
  ['n_targets', (r) => r.n_targets],
  ['n_spectra', (r) => r.n_spectra],
  ['programs', (r) => (r.programs ?? []).join(' ')],
  ['gratings', (r) => (r.gratings ?? []).join(' ')],
  ['max_snr', (r) => r.max_snr],
  ['max_exposure_time', (r) => r.max_exposure_time],
  ['spectrum_files', (r) => (r.spectrum_files ?? []).join(';')],
];

const SPECTRUM_COLUMNS: [string, (r: Row) => Cell][] = [
  ['spectrum_name', (r) => r.spectra[0]?.spectrum_name],
  ['target_name', (r) => r.target_name],
  ['object_name', (r) => r.parent_object_name],
  ['program', (r) => r.program_slug],
  ['observation', (r) => r.observation],
  ['field', (r) => r.field],
  ['ra', (r) => r.ra],
  ['dec', (r) => r.dec],
  ['grating', (r) => r.spectra[0]?.grating],
  ['filter', (r) => r.spectra[0]?.filter],
  ['signal_to_noise', (r) => r.spectra[0]?.signal_to_noise],
  ['exposure_time', (r) => r.spectra[0]?.exposure_time],
  ['redshift_auto', (r) => r.redshift_auto],
  ['redshift', (r) => r.redshift],
  ['redshift_quality', (r) => r.redshift_quality],
];

function cell(v: Cell): string {
  if (v === null || v === undefined || (typeof v === 'number' && !Number.isFinite(v))) return '';
  const s = String(v);
  return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

export function listCsv(rows: Row[], viewMode: ViewMode): string {
  const columns = viewMode === 'spectra' ? SPECTRUM_COLUMNS : OBJECT_COLUMNS;
  const lines = [columns.map(([name]) => name).join(',')];
  for (const r of rows) lines.push(columns.map(([, get]) => cell(get(r))).join(','));
  return `${lines.join('\n')}\n`;
}

/** Every row the filters select, up to the cap; `error` when the source refuses the filters. */
export async function exportList(
  adapter: CatalogAdapter,
  args: Omit<ListArgs, 'page' | 'pageSize' | 'includeCount'>,
): Promise<{ csv: string; rows: number; truncated: boolean } | { error: string }> {
  const rows: Row[] = [];
  let truncated = false;
  for (let page = 1; ; page += 1) {
    const result = await adapter.list({ ...args, page, pageSize: PAGE, includeCount: false });
    if (result.error) return { error: result.error };
    if (args.viewMode === 'spectra') {
      rows.push(...result.spectra);
    } else {
      const files = await adapter.spectrumFileNames(result.spectra.map((r) => r.target_id));
      rows.push(...result.spectra.map((r) => ({ ...r, spectrum_files: files.get(r.target_id) })));
    }
    if (result.spectra.length < PAGE) break;
    if (rows.length >= EXPORT_ROW_LIMIT) {
      truncated = true;
      break;
    }
  }
  return { csv: listCsv(rows.slice(0, EXPORT_ROW_LIMIT), args.viewMode), rows: Math.min(rows.length, EXPORT_ROW_LIMIT), truncated };
}

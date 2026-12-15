// Types and constants for spectra actions
// Separated from spectra.ts to avoid "use server" export restrictions

export type SortDirection = 'asc' | 'desc';

export type ViewMode = 'spectra' | 'objects';

/**
 * Maximum number of FITS files (spectra) bundled into a single in-browser ZIP.
 *
 * Expressed in spectra/file units — the unit the download actually acts on — NOT
 * objects. One sky-object commonly spans 2-3 gratings (e.g. the PRISM + G395M
 * EMBER/ZENITH pairing), so an objects-mode result of N objects can fan out to
 * far more than N spectra. The server action (generateFitsDownloadUrl) enforces
 * this cap and refuses — rather than silently truncating — when a filter set
 * exceeds it, so a user never walks away with a biased first-N-of-M sample. The
 * client gate imports the same constant so the button and the action can't
 * disagree on the limit.
 */
export const FITS_DOWNLOAD_FILE_LIMIT = 500;

/**
 * Maximum number of rows in a catalog CSV export (objects or spectra,
 * whichever unit the view mode exports in). Enforced server-side by
 * generateCSV — its keyset pagination loop stops at this cap — and surfaced
 * as a truncation warning in the download dropdown. Shared constant so the
 * warning and the actual behavior can't disagree.
 */
export const CSV_EXPORT_ROW_LIMIT = 50000;

// Spectra-mode sort columns (must match get_filtered_spectra_paginated whitelist)
// 'line_snr' is honoured by the RPCs only while a line filter is set (p_line); otherwise they fall back to the default sort.
// 'band_mag' / 'band_snr' are the same deal on the photometry side (p_band).
export const SPECTRA_SORT_COLUMNS = ['spectrum_name', 'target_name', 'field', 'observation', 'program_slug', 'ra', 'dec', 'redshift', 'redshift_quality', 'redshift_auto', 'signal_to_noise', 'exposure_time', 'grating', 'distance', 'line_snr', 'band_mag', 'band_snr'] as const;

// Objects-mode sort columns (must match get_filtered_objects_paginated whitelist).
export const OBJECTS_SORT_COLUMNS = ['object_name', 'field', 'ra', 'dec', 'redshift', 'redshift_quality', 'n_targets', 'n_spectra', 'max_snr', 'max_exposure_time', 'photo_z', 'distance', 'line_snr', 'band_mag', 'band_snr'] as const;

// Union of all valid sort columns (all modes)
export const VALID_SORT_COLUMNS = [
  'spectrum_name', 'target_name', 'field', 'observation', 'program_slug', 'ra', 'dec', 'redshift', 'redshift_quality',
  'redshift_auto',
  'max_snr', 'max_exposure_time', 'signal_to_noise', 'exposure_time', 'grating', 'distance',
  'object_name', 'n_targets', 'n_spectra', 'photo_z', 'line_snr', 'band_mag', 'band_snr'
] as const;
/** A fixed column, or a measurement column keyed by its line / band
 *  (phase 3c, #660): 'line_snr:Halpha', 'band_mag:f444w', 'band_snr:f444w'. */
export type SortColumn = typeof VALID_SORT_COLUMNS[number] | `line_snr:${string}` | `band_mag:${string}` | `band_snr:${string}`;

/** The measurement a prefixed sort column names, or null for a fixed column. */
export function measurementSort(column: string): { kind: 'line_snr' | 'band_mag' | 'band_snr'; key: string } | null {
  const m = /^(line_snr|band_mag|band_snr):(.+)$/.exec(column);
  return m ? { kind: m[1] as 'line_snr' | 'band_mag' | 'band_snr', key: m[2] } : null;
}

/** Default sort column for a given view mode */
export function defaultSortColumn(viewMode: ViewMode): SortColumn {
  return viewMode === 'objects' ? 'object_name' : 'spectrum_name';
}

/** Check if a sort column is valid for the given view mode */
export function isValidSortColumn(column: string, viewMode: ViewMode): boolean {
  const valid = viewMode === 'spectra' ? SPECTRA_SORT_COLUMNS : OBJECTS_SORT_COLUMNS;
  if ((valid as readonly string[]).includes(column)) return true;
  // a measurement column: the RPCs honour it while the key is among the shown columns
  const m = measurementSort(column);
  return m !== null && m.key.trim() !== '' && !m.key.includes(',');
}

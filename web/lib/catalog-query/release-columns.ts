import type { FilterOptions } from '@/lib/actions/filter-params';
import type { SourceCapabilities } from '@/lib/sources/source';
import { isExists, isPredicate, walkNodes, type TreeNode, type TreeRoot } from './tree';

/**
 * What a release (`spectroscopy/1`) can be filtered by: the live tables and
 * columns it has a counterpart of, and that counterpart's name. Whatever is
 * not here is the live catalog's alone (tags, review state, photometry, row
 * dates). Two readers:
 *
 *   the release's adapter   translates a filter tree through it, and refuses
 *                           what is missing (lib/server/sources/spectroscopy1-tree.ts)
 *   the pages               leave such conditions behind when a link or a
 *                           pasted query brings them in (`filtersFor`)
 */
export type ReleaseTable = 'objects' | 'spectra' | 'targets' | 'lines' | 'line_fits';

/** live column -> release column, per live table. A column not listed is refused. */
export const RELEASE_COLUMNS: Record<ReleaseTable, Record<string, string>> = {
  objects: {
    object_id: 'object_id', object_name: 'object_name', field: 'field', ra: 'ra', dec: 'dec',
    max_snr: 'max_snr', max_exposure_time: 'max_exposure_time',
    redshift: 'redshift', redshift_quality: 'redshift_quality',
    redshift_auto: 'redshift_auto', redshift_inspected: 'redshift_inspected',
    inspected_used_auto: 'inspected_used_auto',
  },
  spectra: {
    spectrum_id: 'spectrum_id', spectrum_name: 'spectrum_name', target_name: 'target_name', grating: 'grating', filter: 'filter',
    signal_to_noise: 'signal_to_noise', exposure_time: 'exposure_time', redshift_auto: 'redshift_auto',
    chi2_min: 'chi2_min', confidence: 'confidence', do_not_use: 'do_not_use',
    wave_min: 'wave_min', wave_max: 'wave_max', gap_min: 'gap_min', gap_max: 'gap_max', extraction: 'extraction',
    has_stuck_shutter: 'has_stuck_shutter', has_bkg_override: 'has_bkg_override', program_slug: 'program_slug',
    observation: 'observation', date_obs: 'date_obs', cfpipe_version: 'cfpipe_version',
    cal_version: 'cal_version', crds_context: 'crds_context',
  },
  // a target's conditions, on the spectrum row that stands for it
  targets: {
    target_name: 'target_name', field: 'field', program_slug: 'program_slug', observation: 'observation',
    max_snr: 'signal_to_noise', max_exposure_time: 'exposure_time',
  },
  lines: {
    spectrum_id: 'spectrum_id', line: 'line', component: 'component', wave_rest: 'wave_rest', wave_obs: 'wave_obs',
    flux: 'flux', flux_err: 'flux_err', snr: 'snr', ew_rest: 'ew_rest', ew_rest_err: 'ew_rest_err',
    cont: 'cont', cont_err: 'cont_err', dv: 'dv', dv_err: 'dv_err', sigma_v: 'sigma_v', sigma_v_err: 'sigma_v_err',
    sigma_lsf_kms: 'sigma_lsf_kms', complex: 'complex', chi2: 'chi2', dof: 'dof', npix: 'npix', flags: 'flags',
    blend_into: 'blend_into', tied_to: 'tied_to', label: 'label', members: 'members',
  },
  line_fits: {
    spectrum_id: 'spectrum_id', grating: 'grating', program_slug: 'program_slug',
    observation: 'observation', z_used: 'z_used', z_source: 'z_source', z_quality: 'z_quality',
    fit_object_name: 'fit_object_name', z_fit: 'z_fit', z_fit_err: 'z_fit_err', dv: 'dv', dv_err: 'dv_err',
    sigma_v: 'sigma_v', sigma_v_err: 'sigma_v_err', kin_source: 'kin_source', n_lines: 'n_lines',
    n_detected: 'n_detected', n_broad: 'n_broad', chi2: 'chi2', dof: 'dof', fit_version: 'fit_version',
    cfpipe_version: 'cfpipe_version', f_lsf: 'f_lsf', stale_redshift: 'stale_redshift',
  },
};

/** Conditions that are true of every row of a release (it holds published, active rows only). */
export const RELEASE_ALWAYS_TRUE: Partial<Record<ReleaseTable, Record<string, unknown>>> = {
  objects: { is_active: true, has_published_spectrum: true, is_public: true },
  spectra: { is_public: true, deploy_status: 'published' },
  targets: { has_published_spectrum: true, is_public: true },
};

export function isReleaseTable(table: string): table is ReleaseTable {
  return Object.hasOwn(RELEASE_COLUMNS, table);
}

/** Whether a release can answer a condition on `table.col`. */
export function releaseAnswers(table: string, col: string): boolean {
  if (!isReleaseTable(table)) return false;
  return col in RELEASE_COLUMNS[table] || col in (RELEASE_ALWAYS_TRUE[table] ?? {})
    // a target's position is its object's
    || (table === 'targets' && (col === 'ra' || col === 'dec'));
}

/** Whether a condition, anywhere inside it, asks for something only the live catalog has. */
function isLiveOnly(condition: TreeNode, root: TreeRoot): boolean {
  for (const { node, table } of walkNodes([condition], root)) {
    if (isExists(node) && !isReleaseTable(node.exists)) return true;
    if (isPredicate(node) && !releaseAnswers(table, node.col.slice(node.col.indexOf('.') + 1))) return true;
  }
  return false;
}

/**
 * The part of a filter state that a source can answer. The live catalog
 * answers everything; a release or snapshot drops each top-level condition
 * that only the live catalog has, and a comment search. Applied where filters
 * arrive from an address or the clipboard, so a live link opens on a release
 * with the filters that apply, rather than an error.
 */
export function filtersFor<F extends FilterOptions>(
  capabilities: Pick<SourceCapabilities, 'liveFilters'>, filters: F, root: TreeRoot,
): F {
  if (capabilities.liveFilters) return filters;
  const conditions = filters.conditions.filter((c) => !isLiveOnly(c, root));
  const comments = filters.search_scope !== 'target_name';
  if (conditions.length === filters.conditions.length && !comments) return filters;
  return { ...filters, conditions, ...(comments ? { search: '', search_scope: 'target_name' as const } : {}), show_bands: [] };
}

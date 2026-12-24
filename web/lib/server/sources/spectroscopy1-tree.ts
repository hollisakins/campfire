import { isAnd, isCone, isExists, isGroup, isOr, isPredicate, type TreeNode } from '@/lib/catalog-query/tree';

/**
 * The portal's filter tree, written against the live catalog's tables
 * (lib/catalog-query/catalogue.ts), as a tree over a `spectroscopy/1`
 * release's own tables and columns. The release has no targets table (a
 * spectrum carries its program, observation and field), so a target's
 * conditions move onto the spectrum, and a sky position is the object's.
 *
 * What the release cannot answer (lists, review state, photometry) is
 * refused with a sentence the filter bar shows.
 */

/** A filter the release has no data for. The message is shown to the reader. */
export class UnsupportedFilter extends Error {}

type Scope = 'objects' | 'spectra' | 'targets' | 'lines' | 'line_fits';

/** live column -> release column, per live table. A column not listed is refused. */
const COLUMNS: Record<Scope, Record<string, string>> = {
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
const ALWAYS_TRUE: Partial<Record<Scope, Record<string, unknown>>> = {
  objects: { is_active: true, has_published_spectrum: true, is_public: true },
  spectra: { is_public: true, deploy_status: 'published' },
  targets: { has_published_spectrum: true, is_public: true },
};

const NOUN: Record<string, string> = {
  needs_review: 'review state', object_list_members: 'lists', version: 'object versions',
  last_data_change_at: 'change dates', created_at: 'creation dates', updated_at: 'update dates',
  photometry: 'photometry', catalog_matches: 'photometry', photo_z: 'photometry', photo_z_err_lo: 'photometry',
  photo_z_err_hi: 'photometry', has_photometry: 'photometry',
};

function refuse(what: string): never {
  throw new UnsupportedFilter(`A release cannot be filtered by ${NOUN[what] ?? what}.`);
}

function bare(col: string): string {
  return col.includes('.') ? col.slice(col.indexOf('.') + 1) : col;
}

/** One node, evaluated against the live table `scope`, in the release's terms. Null = always true. */
function translate(node: TreeNode, scope: Scope): TreeNode | null {
  if (isGroup(node)) {
    const children = (isAnd(node) ? node.and : node.or).map((c) => translate(c, scope));
    if (isOr(node)) {
      // an always-true branch makes the whole "or" true
      if (children.some((c) => c === null)) return null;
      return { or: children as TreeNode[] };
    }
    const kept = children.filter((c): c is TreeNode => c !== null);
    return kept.length === 0 ? null : { and: kept };
  }
  if (isCone(node)) {
    if (scope === 'objects') return node;
    if (scope === 'targets' || scope === 'spectra') return { exists: 'objects', where: [node] };
    refuse('a position there');
  }
  if (isExists(node)) {
    const child = node.exists as string;
    const not = node.not ? { not: true as const } : {};
    const where = node.where ?? [];
    if (child === 'targets') {
      const w = where.map((c) => translate(c, 'targets')).filter((c): c is TreeNode => c !== null);
      // from a spectrum, its target is the spectrum itself
      if (scope === 'spectra') {
        if (node.not) refuse('an excluded target condition');
        return w.length === 0 ? null : { and: w };
      }
      return { exists: 'spectra', ...(w.length ? { where: w } : {}), ...not };
    }
    if (child === 'objects' || child === 'spectra' || child === 'lines' || child === 'line_fits') {
      const w = where.map((c) => translate(c, child)).filter((c): c is TreeNode => c !== null);
      return { exists: child, ...(w.length ? { where: w } : {}), ...not } as TreeNode;
    }
    refuse(child);
  }
  if (isPredicate(node)) {
    const col = bare(node.col);
    const always = ALWAYS_TRUE[scope];
    if (always && col in always) {
      if ((node.op === 'eq' && node.v === always[col]) || (node.op === 'neq' && node.v !== always[col])) return null;
      // the opposite selects nothing
      return { col: scope === 'objects' ? 'object_id' : 'spectrum_id', op: 'is_null' };
    }
    if ((scope === 'targets') && (col === 'ra' || col === 'dec')) {
      return { exists: 'objects', where: [{ ...node, col }] };
    }
    const to = COLUMNS[scope][col];
    if (!to) refuse(col);
    return { ...node, col: to };
  }
  return node;
}

/**
 * The live-vocabulary tree `tree` (rooted at objects or spectra) as a tree
 * over the release's table of the same name. Null when it selects everything.
 */
export function releaseTree(tree: TreeNode | null, root: 'objects' | 'spectra'): TreeNode | null {
  if (!tree) return null;
  return translate(tree, root);
}

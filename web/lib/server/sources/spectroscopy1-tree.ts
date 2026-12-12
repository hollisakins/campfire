import { isAnd, isCone, isExists, isGroup, isOr, isPredicate, type PredicateNode, type TreeNode } from '@/lib/catalog-query/tree';

/**
 * The portal's filter tree, written against the live catalog's tables
 * (lib/catalog-query/catalogue.ts), as a tree over a `spectroscopy/1`
 * release's own tables and columns. The release has no targets table (a
 * spectrum carries its program, observation and field), and a band is read
 * from its photometry_wide table, one row per match with a `<band>_flux`
 * column per band (in uJy), so:
 *
 *   targets            its conditions move onto the spectrum; a sky position
 *                      is the object's
 *   photometry         a band's magnitude window becomes a window on its flux
 *                      in photometry_wide
 *   catalog_matches    the release's catalog_matches table
 *
 * What the release cannot answer (lists, review state, a band's S/N) is
 * refused with a sentence the filter bar shows.
 */

/** A filter the release has no data for. The message is shown to the reader. */
export class UnsupportedFilter extends Error {}

type Scope = 'objects' | 'spectra' | 'targets' | 'lines' | 'line_fits' | 'photometry' | 'catalog_matches';

/** live column -> release column, per live table. A column not listed is refused. */
const COLUMNS: Record<Exclude<Scope, 'photometry'>, Record<string, string>> = {
  objects: {
    object_id: 'object_id', object_name: 'object_name', field: 'field', ra: 'ra', dec: 'dec',
    max_snr: 'max_snr', max_exposure_time: 'max_exposure_time',
    photo_z: 'photo_z', photo_z_err_lo: 'photo_z_err_lo', photo_z_err_hi: 'photo_z_err_hi',
    has_photometry: 'has_photometry', redshift: 'redshift', redshift_quality: 'redshift_quality',
    redshift_auto: 'redshift_auto', redshift_inspected: 'redshift_inspected',
    inspected_used_auto: 'inspected_used_auto',
  },
  spectra: {
    spectrum_id: 'spectrum_id', spectrum_name: 'spectrum_name', target_name: 'target_name', grating: 'grating', filter: 'filter',
    signal_to_noise: 'signal_to_noise', exposure_time: 'exposure_time', redshift_auto: 'redshift_auto',
    chi2_min: 'chi2_min', confidence: 'confidence', dq_flags: 'dq_flags', program_slug: 'program_slug',
    observation: 'observation', date_obs: 'date_obs', cfpipe_version: 'cfpipe_version',
    jwst_version: 'jwst_version', crds_context: 'crds_context',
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
  catalog_matches: {
    match_id: 'match_id', object_id: 'object_id', field: 'field', ra: 'ra', dec: 'dec', catalog_name: 'catalog_name',
    catalog_id: 'catalog_id', match_distance_arcsec: 'match_distance_arcsec', photo_z: 'photo_z',
    photo_z_err_lo: 'photo_z_err_lo', photo_z_err_hi: 'photo_z_err_hi', has_pz: 'has_pz',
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
};

function refuse(what: string): never {
  throw new UnsupportedFilter(`A release cannot be filtered by ${NOUN[what] ?? what}.`);
}

function bare(col: string): string {
  return col.includes('.') ? col.slice(col.indexOf('.') + 1) : col;
}

/** uJy -> AB magnitude is 23.9 - 2.5 log10(flux); a magnitude window is a flux window, reversed. */
function fluxOfMag(mag: number): number {
  return 10 ** ((23.9 - mag) / 2.5);
}

/** `exists photometry where band = X [and mag ...]` over the wide table (photometry_wide, fluxes in uJy). */
function photometryWhere(where: TreeNode[]): TreeNode[] {
  let band: string | null = null;
  const rest: PredicateNode[] = [];
  for (const n of where) {
    if (!isPredicate(n)) refuse('nested photometry conditions');
    const col = bare(n.col);
    if (col === 'band' && n.op === 'eq' && typeof n.v === 'string') band = n.v;
    else rest.push({ ...n, col });
  }
  if (!band || !/^[a-z0-9_]+$/i.test(band)) refuse('photometry without one band');
  const flux = `${band.toLowerCase()}_flux`;
  const out: TreeNode[] = [{ col: flux, op: 'not_null' }];
  for (const n of rest) {
    if (n.col === 'flux' || n.col === 'flux_err') {
      out.push({ ...n, col: n.col === 'flux' ? flux : `${flux}_err` });
    } else if (n.col === 'mag') {
      // brighter = smaller magnitude = larger flux
      const f = (m: unknown) => (typeof m === 'number' ? fluxOfMag(m) : null);
      if (n.op === 'between' && Array.isArray(n.v)) out.push({ col: flux, op: 'between', v: [f(n.v[1]), f(n.v[0])] });
      else if (n.op === 'lte' || n.op === 'lt') out.push({ col: flux, op: n.op === 'lte' ? 'gte' : 'gt', v: f(n.v) });
      else if (n.op === 'gte' || n.op === 'gt') out.push({ col: flux, op: n.op === 'gte' ? 'lte' : 'lt', v: f(n.v) });
      else refuse('that magnitude condition');
    } else {
      refuse(`a band's ${n.col === 'snr' ? 'S/N' : n.col}`);
    }
  }
  return out;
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
    if (scope === 'objects' || scope === 'catalog_matches') return node;
    if (scope === 'targets' || scope === 'spectra') return { exists: 'objects', where: [node] };
    refuse('a position there');
  }
  if (isExists(node)) {
    const child = node.exists as string;
    const not = node.not ? { not: true as const } : {};
    const where = node.where ?? [];
    if (child === 'object_list_members') refuse(child);
    // photometry_wide is a release table the live vocabulary has no name for; release_query resolves it
    if (child === 'photometry') return { exists: 'photometry_wide', where: photometryWhere(where), ...not } as unknown as TreeNode;
    if (child === 'catalog_matches') {
      const w = where.map((c) => translate(c, 'catalog_matches')).filter((c): c is TreeNode => c !== null);
      return { exists: 'catalog_matches', ...(w.length ? { where: w } : {}), ...not };
    }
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
    if (scope === 'photometry') refuse('photometry outside a band');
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

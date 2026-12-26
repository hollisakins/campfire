import { RELEASE_ALWAYS_TRUE as ALWAYS_TRUE, RELEASE_COLUMNS as COLUMNS, isReleaseTable, type ReleaseTable as Scope } from '@/lib/catalog-query/release-columns';
import { isAnd, isCone, isExists, isGroup, isOr, isPredicate, type TreeNode } from '@/lib/catalog-query/tree';

/**
 * The portal's filter tree, written against the live catalog's tables
 * (lib/catalog-query/catalogue.ts), as a tree over a `spectroscopy/1`
 * release's own tables and columns (lib/catalog-query/release-columns.ts). The release has no targets table (a
 * spectrum carries its program, observation and field), so a target's
 * conditions move onto the spectrum, and a sky position is the object's.
 *
 * What the release cannot answer (lists, review state, photometry) is
 * refused with a sentence the filter bar shows.
 */

/** A filter the release has no data for. The message is shown to the reader. */
export class UnsupportedFilter extends Error {}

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
    if (isReleaseTable(child)) {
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

import 'server-only';

import { loadObjectMetadata } from '@/lib/server/objects';
import { getProgramsOverview } from '@/lib/server/programs';
import { openCatalog } from '@/lib/server/sources';
import { pageHref, type CatalogPage } from '@/lib/sources/same-page';
import type { CatalogSource } from '@/lib/sources/source';

/**
 * The address of `page` in another source, or null when that source has no
 * such page for this viewer: a release holds the objects and programs of its
 * freeze, under the names they had then. Every read is the viewer's own.
 */
export async function pageIn(to: CatalogSource, page: CatalogPage, query: string): Promise<string | null> {
  if (to.kind === 'live') {
    if (page.page === 'object' && !(await loadObjectMetadata(page.name))) return null;
    if (page.page === 'program' && !(await getProgramsOverview()).programs.some((p) => p.program_slug === page.slug)) return null;
    return pageHref(to, page, query);
  }
  const opened = await openCatalog(to.kind, to.tag!);
  if (!opened.ok) return null;
  const { reader } = opened.catalog;
  if (page.page === 'object') {
    const { rows } = await reader.query('objects', { tree: { col: 'object_name', op: 'eq', v: page.name }, limit: 1 });
    if (rows.length === 0) return null;
  }
  if (page.page === 'program' && !(await reader.summary()).programs.some((p) => p.slug === page.slug)) return null;
  return pageHref(to, page, query);
}

/** The object a target (a spectrum's source, on old links) belongs to in a release, or null. */
export async function objectOfTarget(release: CatalogSource, targetName: string): Promise<string | null> {
  const opened = await openCatalog(release.kind, release.tag!);
  if (!opened.ok) return null;
  const { rows } = await opened.catalog.reader.query('spectra', { tree: { col: 'target_name', op: 'eq', v: targetName }, limit: 1 });
  return typeof rows[0]?.object_name === 'string' ? rows[0].object_name : null;
}

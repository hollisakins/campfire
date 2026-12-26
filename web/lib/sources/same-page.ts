import { metadataHref, objectHref, sourceOfPath, type CatalogSource } from './source';

/**
 * The pages every catalog source has, so one can be opened in another: the
 * live list as a release's, an object in the newest release. Whether the
 * other source holds that object or program is a question for the server
 * (`GET /api/catalog/page`, lib/server/page-in.ts).
 * No directive: both sides import this.
 */
export type CatalogPage =
  | { page: 'list' }
  | { page: 'object'; name: string }
  | { page: 'metadata' }
  | { page: 'program'; slug: string };

/** The catalog page an address shows, in whichever source; null for any other. */
export function catalogPage(pathname: string): CatalogPage | null {
  const { base } = sourceOfPath(pathname);
  if (pathname !== base && !pathname.startsWith(`${base}/`)) return null;
  const parts = pathname.slice(base.length).split('/').filter(Boolean);
  try {
    if (parts.length === 0) return { page: 'list' };
    if (parts[0] === 'objects' && parts.length === 2) return { page: 'object', name: decodeURIComponent(parts[1]) };
    if (parts[0] === 'metadata' && parts.length === 1) return { page: 'metadata' };
    if (parts[0] === 'metadata' && parts[1] === 'programs' && parts.length === 3) return { page: 'program', slug: decodeURIComponent(parts[2]) };
  } catch {
    /* a malformed escape names no page */
  }
  return null;
}

/** The field a live imaging page shows (`/imaging/<field>`), or null. */
export function imagingField(pathname: string): string | null {
  const m = /^\/imaging\/([^/]+)\/?$/.exec(pathname);
  try { return m ? decodeURIComponent(m[1]) : null; } catch { return null; }
}

/** The object page's own parameters. The rest of its query is the list it was opened from: filters, sort, page, view. */
const OBJECT_ONLY = ['tab', 'grating', 'spectrum'];

/** The list's part of an object page's query. */
export function listQuery(query: string | URLSearchParams): string {
  const params = new URLSearchParams(query);
  for (const key of [...OBJECT_ONLY, 'dr']) params.delete(key); // `dr` on an old link means nothing now
  return params.toString();
}

const withQuery = (href: string, query: string) => (query ? `${href}?${query}` : href);

/** The address of `page` in `to`. The query (filters, sort) travels. */
export function pageHref(to: CatalogSource, page: CatalogPage, query = ''): string {
  if (page.page === 'object') {
    const params = new URLSearchParams(query);
    params.delete('dr');
    return objectHref(to, page.name, params.toString());
  }
  if (page.page === 'list') return withQuery(to.base, listQuery(query));
  return withQuery(metadataHref(to, page.page === 'program' ? page.slug : undefined), listQuery(query));
}

/** Where a page that `to` does not hold leads instead: the list it belongs to. */
export function listHref(to: CatalogSource, page: CatalogPage | null, query = ''): string {
  return pageHref(to, { page: page?.page === 'program' || page?.page === 'metadata' ? 'metadata' : 'list' }, query);
}

/** `to` in a request for the page (`GET /api/catalog/page`): a source's key, or the newest release. */
export function pageRequest(to: CatalogSource | 'newest', pathname: string, query: string): string {
  const params = new URLSearchParams({ to: to === 'newest' ? to : to.key, path: pathname, query: query.replace(/^\?/, '') });
  return `/api/catalog/page?${params}`;
}


/**
 * Which of the header's links the page belongs to. A release's pages are in the
 * section of its scope, which its address does not always say.
 */
export type NavSection = 'imaging' | 'nirspec' | 'map' | 'docs';

/** The release an address under `/releases/<tag>` names, or null. */
export function releaseTagOf(pathname: string): string | null {
  const tag = /^\/releases\/([^/]+)/.exec(pathname)?.[1];
  try { return tag ? decodeURIComponent(tag) : null; } catch { return null; }
}

export function navSection(pathname: string, scopeParam: string | null, releaseScope?: string | null): NavSection | null {
  const [first, , , page] = pathname.split('/').filter(Boolean);
  if (first === 'imaging' || first === 'nirspec' || first === 'map' || first === 'docs') return first;
  if (first === 'snapshots') return 'nirspec';
  if (first !== 'releases') return null;
  if (page === 'map') return 'map';
  const scope = releaseTagOf(pathname) ? releaseScope : scopeParam;
  return scope === 'imaging' || scope === 'nirspec' ? scope : null;
}

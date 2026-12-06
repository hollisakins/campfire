'use client';

import React from 'react';
import Link from 'next/link';
import { usePathname, useSearchParams } from 'next/navigation';
import { useQuery } from '@tanstack/react-query';
import type { ReleasesResponse } from '@/app/api/releases/route';
import { drPagesMode } from '@/lib/dr-pages';
import { fetchJson } from '@/lib/fetch-json';
import { drRequestDecision, isReleasePath, withDr } from './tag';

/**
 * The release being browsed. Components never parse `?dr=` themselves: they
 * read it here, so the banner, the read-only switches, the query keys and the
 * links agree. `DrUrlProvider` supplies it from the location with the rule
 * middleware applies (`drRequestDecision`), which is also what every request
 * the page makes is stamped with. Null = the live catalog.
 */
const DrContext = React.createContext<string | null>(null);

/**
 * What the browsed release is, beyond its tag: a release has one scope (the
 * NIRSpec catalog, or one field's imaging) and a version label. Null for the
 * live catalog, and when the server could not read the release row.
 */
export interface DrRelease {
  tag: string;
  scope: 'nirspec' | 'imaging' | null;
  field: string | null;
  version_label: string | null;
}
const DrReleaseContext = React.createContext<DrRelease | null>(null);

export function DrProvider({
  tag,
  release = null,
  children,
}: {
  tag: string | null;
  release?: DrRelease | null;
  children: React.ReactNode;
}) {
  return (
    <DrContext.Provider value={tag}>
      <DrReleaseContext.Provider value={tag && release?.tag === tag ? release : null}>
        {children}
      </DrReleaseContext.Provider>
    </DrContext.Provider>
  );
}

/** The releases this viewer can browse (`GET /api/releases`), newest first. */
export function useReleases(enabled = true) {
  return useQuery<ReleasesResponse>({
    queryKey: ['releases'],
    enabled: enabled && drPagesMode() !== 'off',
    staleTime: 60_000,
    queryFn: ({ signal }) => fetchJson<ReleasesResponse>('/api/releases', { signal }),
  });
}

/**
 * The provider the page shell mounts. The shell is rendered by the server
 * once and kept across in-app navigations, so a release it read from the
 * request would go stale the moment a link changed `?dr=`. The release
 * therefore follows the location; the server's values (`tag`, `release`)
 * cover the first render and name the release without a round trip when they
 * still match.
 */
export function DrUrlProvider({
  tag: serverTag,
  release: serverRelease = null,
  children,
}: {
  tag: string | null;
  release?: DrRelease | null;
  children: React.ReactNode;
}) {
  const pathname = usePathname();
  // A path that cannot browse a release is live whatever its query says
  // (middleware strips `dr` there), so the location is not read: the static
  // pages (docs, not-found) could not read it while they are prerendered.
  if (pathname == null || !isReleasePath(pathname)) {
    return <DrProvider tag={pathname == null ? serverTag : null} release={serverRelease}>{children}</DrProvider>;
  }
  // Reading the query suspends while a page is prerendered; the server's
  // values stand in there (and are the same thing on a first render).
  return (
    <React.Suspense fallback={<DrProvider tag={serverTag} release={serverRelease}>{children}</DrProvider>}>
      <DrFromLocation pathname={pathname} serverRelease={serverRelease}>
        {children}
      </DrFromLocation>
    </React.Suspense>
  );
}

function DrFromLocation({
  pathname,
  serverRelease,
  children,
}: {
  pathname: string;
  serverRelease: DrRelease | null;
  children: React.ReactNode;
}) {
  const searchParams = useSearchParams();
  const query = searchParams?.toString() ?? '';
  const tag = React.useMemo(() => {
    const decision = drRequestDecision(new URL(`${pathname}?${query}`, 'http://local'), drPagesMode());
    return decision.kind === 'release' ? decision.tag : null;
  }, [pathname, query]);

  const known = tag && serverRelease?.tag === tag ? serverRelease : null;
  const { data } = useReleases(tag !== null && known === null);
  const release = React.useMemo<DrRelease | null>(() => {
    if (!tag) return null;
    if (known) return known;
    const row = data?.releases.find((r) => r.tag === tag);
    return row ? { tag: row.tag, scope: row.scope, field: row.field, version_label: row.version_label } : null;
  }, [tag, known, data]);

  return <DrProvider tag={tag} release={release}>{children}</DrProvider>;
}

export function useDrTag(): string | null {
  return React.useContext(DrContext);
}

/** The browsed release's scope, field and version label (null on live). */
export function useDrRelease(): DrRelease | null {
  return React.useContext(DrReleaseContext);
}

/** `href => href carrying the current release`. */
export function useWithDr(): (href: string) => string {
  const tag = useDrTag();
  return React.useCallback((href: string) => withDr(href, tag), [tag]);
}

type DrLinkProps = React.ComponentProps<typeof Link> & {
  /** Opt out: the target is live-only (map, lists, inspection). */
  live?: boolean;
};

/**
 * next/link that carries `?dr=` while a release is selected. Catalog links
 * use this; links to live-only surfaces pass `live`.
 */
export const DrLink = React.forwardRef<HTMLAnchorElement, DrLinkProps>(function DrLink(
  { href, live, ...rest },
  ref,
) {
  const tag = useDrTag();
  const target = !live && tag && typeof href === 'string' ? withDr(href, tag) : href;
  return <Link ref={ref} href={target} {...rest} />;
});

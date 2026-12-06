'use client';

import React from 'react';
import { usePathname } from 'next/navigation';
import { fetchJson } from '@/lib/fetch-json';
import { useAuth } from '@/lib/contexts/AuthContext';
import { LIVE_SOURCE, metadataHref, objectHref, sourceOfPath, sourceUrl, type CatalogSource } from './source';

/**
 * The source the current page reads, from its address (lib/sources/source.ts).
 * A test or an embedded view can pin one with `CatalogSourceProvider`.
 */
const SourceContext = React.createContext<CatalogSource | null>(null);

export function CatalogSourceProvider({ source, children }: { source: CatalogSource; children: React.ReactNode }) {
  return <SourceContext.Provider value={source}>{children}</SourceContext.Provider>;
}

export function useCatalogSource(): CatalogSource {
  const pinned = React.useContext(SourceContext);
  const pathname = usePathname();
  return React.useMemo(() => pinned ?? sourceOfPath(pathname), [pinned, pathname]);
}

/**
 * What a read hook needs: the source, the key its cache entries carry, and
 * `get(livePath)`, which fetches the live route for the live catalog and the
 * same path under the source's prefix otherwise.
 */
export function useSourceReads(): {
  source: CatalogSource;
  key: string;
  get: <T>(livePath: string, init?: { signal?: AbortSignal }) => Promise<T>;
} {
  const source = useCatalogSource();
  return React.useMemo(() => ({
    source,
    key: source.key,
    get: <T,>(livePath: string, init: { signal?: AbortSignal } = {}) =>
      fetchJson<T>(sourceUrl(source, livePath), { signal: init.signal }),
  }), [source]);
}

/**
 * Whether the page may read its source yet. A release is public: its layout
 * has already admitted the visitor, signed in or not. The live catalog and a
 * snapshot need an account (`signIn`: show the prompt).
 */
export function useSourceAccess(): { enabled: boolean; signIn: boolean } {
  const source = useCatalogSource();
  const { user, loading } = useAuth();
  if (source.kind === 'release') return { enabled: true, signIn: false };
  return { enabled: !loading && !!user, signIn: !loading && !user };
}

/** True where nothing can be edited: a release or a snapshot. */
export function useReadOnly(): boolean {
  return !useCatalogSource().capabilities.edit;
}

/** Links to the source's own pages. */
export function useCatalogLinks(): {
  list: (query?: string) => string;
  object: (objectName: string, query?: string) => string;
  metadata: () => string;
  program: (slug: string, hash?: string) => string;
} {
  const source = useCatalogSource();
  return React.useMemo(() => ({
    list: (query) => `${source.base}${query ? `?${query}` : ''}`,
    object: (name, query) => objectHref(source, name, query),
    metadata: () => metadataHref(source),
    program: (slug, hash) => `${metadataHref(source, slug)}${hash ? `#${hash}` : ''}`,
  }), [source]);
}

/**
 * The breadcrumbs that lead to the source's list page: the catalog for the
 * live one, the release (and its browser) otherwise. `here` leaves the last
 * one unlinked (the list page itself).
 */
export function useSourceCrumbs(here = false): { label: string; href?: string }[] {
  const source = useCatalogSource();
  const links = useCatalogLinks();
  return React.useMemo(() => {
    const list = here ? undefined : links.list();
    if (source.kind === 'live') return [{ label: 'CAMPFIRE', href: '/' }, { label: 'NIRSpec', href: list }];
    const tag = source.tag ?? '';
    return [
      { label: 'CAMPFIRE', href: '/' },
      { label: 'Releases', href: '/releases' },
      { label: tag, href: `/releases/${encodeURIComponent(tag)}` },
      { label: source.kind === 'snapshot' ? 'All programs' : 'Browse', href: list },
    ];
  }, [source, links, here]);
}

export { LIVE_SOURCE };
export type { CatalogSource };

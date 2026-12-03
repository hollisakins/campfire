'use client';

import React from 'react';
import { usePathname } from 'next/navigation';
import { fetchJson } from '@/lib/fetch-json';
import { useAuth } from '@/lib/contexts/AuthContext';
import { useDrTag } from '@/lib/dr/client';
import { withDr } from '@/lib/dr/tag';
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
 * same path under the source's prefix otherwise. The `?dr=` parameter of the
 * old release browsing still rides on live requests until it is removed.
 */
export function useSourceReads(): {
  source: CatalogSource;
  key: string;
  get: <T>(livePath: string, init?: { signal?: AbortSignal }) => Promise<T>;
} {
  const source = useCatalogSource();
  const dr = useDrTag();
  return React.useMemo(() => {
    const live = source.api === null;
    return {
      source,
      key: live ? (dr ?? 'live') : source.key,
      get: <T,>(livePath: string, init: { signal?: AbortSignal } = {}) =>
        fetchJson<T>(sourceUrl(source, livePath), { signal: init.signal, dr: live ? dr : null }),
    };
  }, [source, dr]);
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

/** True where nothing can be edited: a release, a snapshot, or the old `?dr=` browsing. */
export function useReadOnly(): boolean {
  const source = useCatalogSource();
  const dr = useDrTag();
  return !source.capabilities.edit || dr !== null;
}

/** Links to the source's own pages (the live ones carry `?dr=` while it is in use). */
export function useCatalogLinks(): {
  list: (query?: string) => string;
  object: (objectName: string, query?: string) => string;
  metadata: () => string;
  program: (slug: string, hash?: string) => string;
} {
  const source = useCatalogSource();
  const dr = useDrTag();
  return React.useMemo(() => {
    const live = (href: string) => (source.api ? href : withDr(href, dr));
    return {
      list: (query) => live(`${source.base}${query ? `?${query}` : ''}`),
      object: (name, query) => live(objectHref(source, name, query)),
      metadata: () => live(metadataHref(source)),
      program: (slug, hash) => live(`${metadataHref(source, slug)}${hash ? `#${hash}` : ''}`),
    };
  }, [source, dr]);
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

'use client';

import React, { Suspense, useMemo } from 'react';
import Link from 'next/link';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useAuth } from '@/lib/contexts/AuthContext';
import { fetchJson } from '@/lib/fetch-json';
import type { CatalogPageResponse } from '@/app/api/catalog/page/route';
import { useReleases } from '@/lib/hooks/useReleases';
import { releaseReadable } from '@/lib/dr-releases';
import { useCatalogSource } from '@/lib/sources/client';
import { catalogPage, listHref, pageHref, pageRequest } from '@/lib/sources/same-page';
import { LIVE_SOURCE, releaseSource, snapshotSource, type CatalogSource } from '@/lib/sources/source';
import { ReleaseSelector, type VersionOption } from './ReleaseSelector';

/** `/imaging/<field>` (and below) names its field; the field list does not. */
function fieldOf(pathname: string): string | null {
  const m = /^\/imaging\/([^/]+)/.exec(pathname);
  return m ? decodeURIComponent(m[1]) : null;
}

/**
 * The live pages that have versions: the NIRSpec catalog pages (the tag
 * lists are live-only) and one field's imaging page (not the field list,
 * which spans every field, nor the cutout tool).
 */
export function hasVersions(pathname: string): boolean {
  const path = pathname.replace(/\/+$/, '') || '/';
  if (path === '/nirspec' || path.startsWith('/nirspec/')) return !(path === '/nirspec/tags' || path.startsWith('/nirspec/tags/'));
  return /^\/imaging\/[^/]+(\/|$)/.test(path) && !/^\/imaging\/[^/]+\/cutouts(\/|$)/.test(path);
}

function Selector() {
  const pathname = usePathname() ?? '';
  const searchParams = useSearchParams();
  const query = searchParams?.toString() ?? '';
  const router = useRouter();
  const { user } = useAuth();
  const source = useCatalogSource();
  const { data } = useReleases(!!user);

  const releases = useMemo(() => data?.releases ?? [], [data]);
  const here = source.tag ? releases.find((r) => r.tag === source.tag) ?? null : null;

  // What this page can be a version of: the NIRSpec catalog, or one field's
  // imaging (the release's field, else the page's own).
  const scope = source.kind !== 'live'
    ? here?.scope ?? null
    : pathname.startsWith('/nirspec') ? 'nirspec' : pathname.startsWith('/imaging') ? 'imaging' : null;
  const field = scope === 'imaging' ? here?.field ?? fieldOf(pathname) : null;

  const current = source.tag;

  const options = useMemo<VersionOption[]>(
    () =>
      releases
        .filter((r) => r.scope === scope && (scope === 'nirspec' || (field !== null && r.field === field)))
        .filter((r) => releaseReadable(r.state) || r.tag === current)
        .map((r) => ({ tag: r.tag, label: r.version_label ?? r.tag, date: r.date, published: releaseReadable(r.state), retired: r.state === 'retired' })),
    [releases, scope, field, current],
  );

  if (!scope || (source.kind === 'live' && !hasVersions(pathname))) return null;

  // The same page on the version chosen: a release has its own address. An
  // object or program goes to the other catalog's list when it is not in it.
  const page = catalogPage(pathname);
  const sameIn = (to: CatalogSource) => (page ? pageHref(to, page, query) : listHref(to, page, query));
  const open = async (to: CatalogSource) => {
    let href = sameIn(to);
    if (page?.page === 'object' || page?.page === 'program') {
      href = await fetchJson<CatalogPageResponse>(pageRequest(to, pathname, query))
        .then((found) => found.href ?? listHref(to, page, query))
        .catch(() => href);
    }
    router.push(href, { scroll: false });
  };
  const choose = (next: string | null) => {
    if (scope === 'imaging') {
      router.push(next ? releaseSource(next).base : field ? `/imaging/${encodeURIComponent(field)}` : '/imaging', { scroll: false });
    } else {
      void open(next ? releaseSource(next) : LIVE_SOURCE);
    }
  };

  // A member can switch a release to its snapshot: the frozen catalog of
  // every program they may read.
  const tag = source.tag;
  const on = source.kind === 'snapshot';
  const toggle = tag && scope === 'nirspec' && here?.has_snapshot
    ? (on ? releaseSource(tag) : snapshotSource(tag))
    : null;

  return (
    <div className="flex items-center gap-3">
      {toggle && (
        <Link
          href={sameIn(toggle)}
          scroll={false}
          onClick={(e) => {
            if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return; // a new tab is the link's
            e.preventDefault();
            void open(toggle);
          }}
          role="switch"
          aria-checked={on}
          className="inline-flex items-center gap-2 text-xs text-text-secondary hover:text-text-primary transition-colors"
        >
          <span>Include proprietary data</span>
          <span className={`relative inline-block h-4 w-7 rounded-full transition-colors ${on ? 'bg-primary' : 'bg-border-strong'}`}>
            <span className={`absolute top-0.5 h-3 w-3 rounded-full bg-white transition-all ${on ? 'left-3.5' : 'left-0.5'}`} />
          </span>
        </Link>
      )}
      <ReleaseSelector options={options} current={current} onChoose={choose} align="right" />
    </div>
  );
}

/**
 * The version of the page being looked at, live or a release, and the way to
 * switch: one control in one place (the breadcrumb row) on every page that
 * has versions. It decides from the address what the page is a version of,
 * so pages do not wire it. Nothing where there is no release to choose.
 */
export function PageVersionSelector() {
  return (
    <Suspense fallback={null}>
      <Selector />
    </Suspense>
  );
}

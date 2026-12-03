'use client';

import React, { Suspense, useMemo } from 'react';
import Link from 'next/link';
import { usePathname, useSearchParams } from 'next/navigation';
import { useAuth } from '@/lib/contexts/AuthContext';
import { useDrRelease, useDrTag, useReleases } from '@/lib/dr/client';
import { DR_PARAM, isReleasePath } from '@/lib/dr/tag';
import { releaseReadable } from '@/lib/dr-releases';
import { useCatalogSource } from '@/lib/sources/client';
import { LIVE_SOURCE, releaseSource, snapshotSource, type CatalogSource } from '@/lib/sources/source';
import { ReleaseSelector, type VersionOption } from './ReleaseSelector';

/** `/nircam/<field>` (and below) names its field; the field list does not. */
function fieldOf(pathname: string): string | null {
  const m = /^\/nircam\/([^/]+)/.exec(pathname);
  return m ? decodeURIComponent(m[1]) : null;
}

/** The pages every catalog source has, as the part of the path after its base. */
const SHARED_PAGES = [/^\/objects\/[^/]+$/, /^\/metadata$/, /^\/metadata\/programs\/[^/]+$/];

/**
 * The same page in another source: the part of the path below the source's
 * base, when the other source has that page, else its list page. The query
 * (filters, sort) travels; the old `dr` parameter does not.
 */
export function samePageIn(pathname: string, query: string, from: CatalogSource, to: CatalogSource): string {
  const rest = pathname.startsWith(from.base) ? pathname.slice(from.base.length).replace(/\/+$/, '') : '';
  const page = SHARED_PAGES.some((re) => re.test(rest)) ? rest : '';
  const params = new URLSearchParams(query);
  params.delete(DR_PARAM);
  const qs = params.toString();
  return `${to.base}${page}${qs ? `?${qs}` : ''}`;
}

function Selector() {
  const pathname = usePathname() ?? '';
  const searchParams = useSearchParams();
  const query = searchParams?.toString() ?? '';
  const { user } = useAuth();
  const source = useCatalogSource();
  const drTag = useDrTag();
  const browsed = useDrRelease();
  const { data } = useReleases(!!user);

  const releases = useMemo(() => data?.releases ?? [], [data]);
  const here = source.tag ? releases.find((r) => r.tag === source.tag) ?? null : null;

  // What this page can be a version of: the NIRSpec catalog, or one NIRCam
  // field (the page's own, else the field of the release being browsed).
  const scope = source.kind !== 'live'
    ? here?.scope ?? null
    : pathname.startsWith('/nirspec') ? 'nirspec' : pathname.startsWith('/nircam') ? 'nircam' : null;
  const field = scope === 'nircam' ? here?.field ?? fieldOf(pathname) ?? browsed?.field ?? null : null;
  const current = source.tag ?? drTag;

  const options = useMemo<VersionOption[]>(
    () =>
      releases
        .filter((r) => r.scope === scope && (scope === 'nirspec' || (field !== null && r.field === field)))
        .filter((r) => releaseReadable(r.state) || r.tag === current)
        .map((r) => ({ tag: r.tag, label: r.version_label ?? r.tag, date: r.date, published: releaseReadable(r.state), retired: r.state === 'retired' })),
    [releases, scope, field, current],
  );

  if (!scope || (source.kind === 'live' && !isReleasePath(pathname))) return null;

  // The same page on the version chosen: a release has its own address.
  const hrefFor = (next: string | null) => {
    if (scope === 'nircam') {
      return next ? releaseSource(next).base : field ? `/nircam/${encodeURIComponent(field)}` : '/nircam';
    }
    return samePageIn(pathname, query, source, next ? releaseSource(next) : LIVE_SOURCE);
  };

  // A member can switch a release to its snapshot: the frozen catalog of
  // every program they may read.
  const tag = source.tag;
  const on = source.kind === 'snapshot';
  const toggle = tag && scope === 'nirspec' && here?.has_snapshot
    ? samePageIn(pathname, query, source, on ? releaseSource(tag) : snapshotSource(tag))
    : null;

  return (
    <div className="flex items-center gap-3">
      {toggle && (
        <Link
          href={toggle}
          scroll={false}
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
      <ReleaseSelector options={options} current={current} hrefFor={hrefFor} align="right" />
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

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
  const toggle = tag && scope === 'nirspec' && here?.has_snapshot
    ? [
        { label: 'Public', active: source.kind === 'release', href: samePageIn(pathname, query, source, releaseSource(tag)) },
        { label: 'All programs', active: source.kind === 'snapshot', href: samePageIn(pathname, query, source, snapshotSource(tag)) },
      ]
    : null;

  return (
    <div className="flex items-center gap-2">
      {toggle && (
        <div className="inline-flex rounded-lg border border-border p-0.5 text-xs" role="group" aria-label="Release contents">
          {toggle.map((t) => (
            <Link
              key={t.label}
              href={t.href}
              scroll={false}
              aria-current={t.active ? 'page' : undefined}
              className={`rounded-md px-2 py-1 transition-colors ${t.active ? 'bg-primary/10 font-medium text-primary' : 'text-text-secondary hover:text-text-primary'}`}
            >
              {t.label}
            </Link>
          ))}
        </div>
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

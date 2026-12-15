'use client';

import React, { Suspense, useMemo } from 'react';
import Link from 'next/link';
import { usePathname, useSearchParams } from 'next/navigation';
import { useQuery } from '@tanstack/react-query';
import { useAuth } from '@/lib/contexts/AuthContext';
import { fetchJson } from '@/lib/fetch-json';
import type { ProgramsOverviewResponse } from '@/app/api/metadata/programs/route';
import { useReleases } from '@/lib/hooks/useReleases';
import { releaseReadable } from '@/lib/dr-releases';
import { useCatalogSource } from '@/lib/sources/client';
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

/** The pages every catalog source has, as the part of the path after its base. */
const SHARED_PAGES = [/^\/objects\/[^/]+$/, /^\/metadata$/, /^\/metadata\/programs\/[^/]+$/];
const PROGRAM_PAGE = /^\/metadata\/programs\/([^/]+)$/;

/** The program a page under `source` is about, or null. */
function programOf(pathname: string, source: CatalogSource): string | null {
  const rest = pathname.startsWith(source.base) ? pathname.slice(source.base.length).replace(/\/+$/, '') : '';
  const m = PROGRAM_PAGE.exec(rest);
  return m ? decodeURIComponent(m[1]) : null;
}

/**
 * The same page in another source: the part of the path below the source's
 * base, when the other source has that page, else its list page. The query
 * (filters, sort) travels; a `dr` parameter left on an old link does not. A
 * program page
 * goes to the other source's program list when `programs` (the other
 * source's, when known) lacks it: a program frozen under one name may be
 * live under another.
 */
export function samePageIn(
  pathname: string, query: string, from: CatalogSource, to: CatalogSource, programs?: ReadonlySet<string> | null,
): string {
  const rest = pathname.startsWith(from.base) ? pathname.slice(from.base.length).replace(/\/+$/, '') : '';
  const program = PROGRAM_PAGE.exec(rest);
  const missing = !!program && !!programs && !programs.has(decodeURIComponent(program[1]));
  const page = missing ? '/metadata' : SHARED_PAGES.some((re) => re.test(rest)) ? rest : '';
  const params = new URLSearchParams(query);
  params.delete('dr');      // left on an old link; it means nothing now
  const qs = params.toString();
  return `${to.base}${page}${qs ? `?${qs}` : ''}`;
}

function Selector() {
  const pathname = usePathname() ?? '';
  const searchParams = useSearchParams();
  const query = searchParams?.toString() ?? '';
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

  // The live program list, asked for only on a release or snapshot program
  // page: the link back to live needs to know the program is still there.
  const program = source.kind !== 'live' ? programOf(pathname, source) : null;
  const { data: livePrograms } = useQuery<ProgramsOverviewResponse>({
    queryKey: ['programsOverview', null],
    queryFn: ({ signal }) => fetchJson<ProgramsOverviewResponse>('/api/metadata/programs', { signal }),
    staleTime: 10 * 60 * 1000,
    enabled: !!user && !!program,
  });
  const liveSlugs = useMemo(
    () => (livePrograms && !livePrograms.error ? new Set(livePrograms.programs.map((p) => p.program_slug)) : null),
    [livePrograms],
  );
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

  // The same page on the version chosen: a release has its own address.
  const hrefFor = (next: string | null) => {
    if (scope === 'imaging') {
      return next ? releaseSource(next).base : field ? `/imaging/${encodeURIComponent(field)}` : '/imaging';
    }
    return next
      ? samePageIn(pathname, query, source, releaseSource(next))
      : samePageIn(pathname, query, source, LIVE_SOURCE, liveSlugs);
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

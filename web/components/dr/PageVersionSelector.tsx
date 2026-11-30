'use client';

import React, { Suspense, useMemo } from 'react';
import { usePathname, useSearchParams } from 'next/navigation';
import { useAuth } from '@/lib/contexts/AuthContext';
import { useDrRelease, useDrTag, useReleases } from '@/lib/dr/client';
import { DR_PARAM, isReleasePath } from '@/lib/dr/tag';
import { releaseReadable } from '@/lib/dr-releases';
import { ReleaseSelector, type VersionOption } from './ReleaseSelector';

/** `/nircam/<field>` (and below) names its field; the field list does not. */
function fieldOf(pathname: string): string | null {
  const m = /^\/nircam\/([^/]+)/.exec(pathname);
  return m ? decodeURIComponent(m[1]) : null;
}

function Selector() {
  const pathname = usePathname() ?? '';
  const searchParams = useSearchParams();
  const { user } = useAuth();
  const tag = useDrTag();
  const browsed = useDrRelease();
  const { data } = useReleases(!!user);

  // What this page can be a version of: the NIRSpec catalog, or one NIRCam
  // field (the page's own, else the field of the release being browsed).
  const scope = pathname.startsWith('/nirspec') ? 'nirspec' : pathname.startsWith('/nircam') ? 'nircam' : null;
  const field = scope === 'nircam' ? fieldOf(pathname) ?? browsed?.field ?? null : null;

  const options = useMemo<VersionOption[]>(
    () =>
      (data?.releases ?? [])
        .filter((r) => r.scope === scope && (scope === 'nirspec' || (field !== null && r.field === field)))
        .filter((r) => releaseReadable(r.state) || r.tag === tag)
        .map((r) => ({ tag: r.tag, label: r.version_label ?? r.tag, date: r.date, published: releaseReadable(r.state), retired: r.state === 'retired' })),
    [data, scope, field, tag],
  );

  if (!scope || !isReleasePath(pathname)) return null;

  // The same page, its other parameters kept, on the version chosen.
  const hrefFor = (next: string | null) => {
    const params = new URLSearchParams(searchParams?.toString() ?? '');
    params.delete(DR_PARAM);
    if (next) params.set(DR_PARAM, next);
    const qs = params.toString();
    return qs ? `${pathname}?${qs}` : pathname;
  };

  return <ReleaseSelector options={options} current={tag} hrefFor={hrefFor} align="right" />;
}

/**
 * The version of the page being looked at, live or a release, and the way to
 * switch: one control in one place (the breadcrumb row) on every page that
 * can be browsed under a release. It decides from the path what the page is
 * a version of, so pages do not wire it. Nothing where there is no release
 * to choose.
 */
export function PageVersionSelector() {
  return (
    <Suspense fallback={null}>
      <Selector />
    </Suspense>
  );
}

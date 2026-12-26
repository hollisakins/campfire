'use client';

import { useEffect } from 'react';
import { usePathname, useRouter } from 'next/navigation';
import { useQuery } from '@tanstack/react-query';
import type { CatalogPageResponse } from '@/app/api/catalog/page/route';
import { fetchJson } from '@/lib/fetch-json';
import { catalogPage, imagingField, pageRequest } from '@/lib/sources/same-page';
import { useAuth } from '@/lib/contexts/AuthContext';

const LIVE = ['/nirspec', '/imaging', '/inspect', '/spectra', '/profile/tags'];
const OPEN = ['/nirspec/etc'];
const under = (path: string, roots: string[]) => roots.some((r) => path === r || path.startsWith(`${r}/`));

/** The live pages do not exist for a signed-in account without live access: the
 *  same page in the newest release, else the plain 404, and nothing about why,
 *  nor the page itself before that is known. The database and the API refuse the data
 *  on their own; this keeps an empty page from saying it. */
export function LiveGate({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const { user, liveAccess, isLinkAccount } = useAuth();
  // a share link's account belongs to nobody: it has no profile to show or edit
  if (isLinkAccount && under(pathname, ['/profile'])) return <PlainNotFound />;
  const live = under(pathname, LIVE) && !under(pathname, OPEN);
  if (live && user && !liveAccess) return <InNewestRelease key={pathname} pathname={pathname} />;
  return <div className="contents" data-live={live || undefined}>{children}</div>;
}

/** The same page in the newest release, for an account that reads releases; the plain 404 when it has none. */
function InNewestRelease({ pathname }: { pathname: string }) {
  const router = useRouter();
  const possible = catalogPage(pathname) !== null || imagingField(pathname) !== null;
  const { data, isPending } = useQuery({
    queryKey: ['pageInNewestRelease', pathname],
    queryFn: ({ signal }) => fetchJson<CatalogPageResponse>(pageRequest('newest', pathname, window.location.search), { signal }),
    enabled: possible,
    retry: false,
    gcTime: 0,
  });
  const href = data?.href;
  useEffect(() => { if (href) router.replace(href); }, [href, router]);
  if (possible && (isPending || href)) return <div className="min-h-[60vh]" />;
  return <PlainNotFound />;
}

export function PlainNotFound() {
  return (
    <div className="flex min-h-[60vh] items-center justify-center text-text-primary">
      <h1 className="mr-5 border-r border-border-strong pr-5 text-2xl font-medium">404</h1>
      <p className="text-sm">This page could not be found.</p>
    </div>
  );
}

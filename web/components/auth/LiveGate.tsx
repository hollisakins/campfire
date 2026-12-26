'use client';

import { usePathname } from 'next/navigation';
import { useAuth } from '@/lib/contexts/AuthContext';

const LIVE = ['/nirspec', '/imaging', '/inspect', '/spectra', '/profile/tags'];
const OPEN = ['/nirspec/etc'];
const under = (path: string, roots: string[]) => roots.some((r) => path === r || path.startsWith(`${r}/`));

/** The live pages do not exist for a signed-in account without live access: the
 *  plain 404, and nothing about why, nor the page itself before that is known. The database and the API refuse the data
 *  on their own; this keeps an empty page from saying it. */
export function LiveGate({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const { user, userProfile, liveAccess } = useAuth();
  const live = under(pathname, LIVE) && !under(pathname, OPEN);
  if (live && user && userProfile && !liveAccess) return <PlainNotFound />;
  return <div className="contents" data-live={live || undefined}>{children}</div>;
}

export function PlainNotFound() {
  return (
    <div className="flex min-h-[60vh] items-center justify-center text-text-primary">
      <h1 className="mr-5 border-r border-border-strong pr-5 text-2xl font-medium">404</h1>
      <p className="text-sm">This page could not be found.</p>
    </div>
  );
}

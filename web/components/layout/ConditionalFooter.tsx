'use client';

import { usePathname } from 'next/navigation';
import { Footer } from '@/components/layout/Footer';
import { sourceOfPath } from '@/lib/sources/source';

// The map viewer fills the viewport (100vh minus the nav), so the footer would
// only push it into a scroll. Hide the footer on the map, a release's too.
//
// /s/inactive is the share-link dead end:
// it stands alone, with no nav and no footer, so a visitor whose link was
// revoked is not handed a set of links that all render empty.
export function ConditionalFooter() {
  const pathname = usePathname();

  if (pathname === sourceOfPath(pathname).map || pathname === '/s/inactive') return null;

  return <Footer />;
}

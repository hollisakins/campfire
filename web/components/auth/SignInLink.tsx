'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useEffect, useState, type ReactNode } from 'react';
import { withReturnTo } from '@/lib/auth/return-to';

/**
 * A "Sign In" link that returns to the current page after authenticating,
 * query string included, so catalog filters and the map's position survive.
 * On the home page and the auth pages it is a bare `/login`.
 *
 * The query string is read from `window.location` rather than with
 * `useSearchParams()`, which would force static pages hosting this link into
 * client-side rendering; and read again as the link is pressed, because the
 * map and the catalog rewrite it without a navigation.
 */
export function SignInLink({
  className,
  children,
}: {
  className?: string;
  children: ReactNode;
}) {
  const pathname = usePathname();

  // The pathname alone first, so the server-rendered href matches the first
  // client render.
  const [target, setTarget] = useState(pathname ?? '/');
  const readAddress = () => setTarget(window.location.pathname + window.location.search);

  useEffect(readAddress, [pathname]);

  return (
    <Link
      href={withReturnTo('/login', target)}
      onPointerDown={readAddress}
      onKeyDown={readAddress}
      className={className}
    >
      {children}
    </Link>
  );
}

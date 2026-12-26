'use client';

import { useLayoutEffect, useRef } from 'react';
import { useAuth } from '@/lib/contexts/AuthContext';
import { PlainNotFound } from './LiveGate';

/** What is about the live catalog, for whoever reads it; for anybody else
 *  nothing, or the plain 404 when it is the whole page. */
export function LiveOnly({ page = false, children }: { page?: boolean; children: React.ReactNode }) {
  const { liveAccess } = useAuth();
  const wasShown = useRef(liveAccess);
  useLayoutEffect(() => {
    // The section the address names moved up as the live parts above it left.
    if (wasShown.current && !liveAccess) document.getElementById(window.location.hash.slice(1))?.scrollIntoView();
    wasShown.current = liveAccess;
  }, [liveAccess]);
  if (liveAccess) return <div data-live>{children}</div>;
  return page ? <PlainNotFound /> : null;
}

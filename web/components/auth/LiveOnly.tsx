'use client';

import { useLayoutEffect, useRef } from 'react';
import { useAuth } from '@/lib/contexts/AuthContext';
import { SignInPrompt } from '@/components/sources/SignInPrompt';
import { PlainNotFound } from './LiveGate';

/** What is about the live catalog, for whoever reads it; for anybody else
 *  nothing, or when it is the whole page, what a live page gives: the sign-in
 *  prompt signed out, else the plain 404. */
export function LiveOnly({ page = false, children }: { page?: boolean; children: React.ReactNode }) {
  const { liveAccess, user } = useAuth();
  const wasShown = useRef(liveAccess);
  useLayoutEffect(() => {
    // The section the address names moved up as the live parts above it left.
    if (wasShown.current && !liveAccess) document.getElementById(window.location.hash.slice(1))?.scrollIntoView();
    wasShown.current = liveAccess;
  }, [liveAccess]);
  if (liveAccess) return <div data-live>{children}</div>;
  if (!page) return null;
  return user ? <PlainNotFound /> : <SignInPrompt title="Sign in to view this page" />;
}

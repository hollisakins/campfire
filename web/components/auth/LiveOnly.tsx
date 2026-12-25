'use client';

import { useAuth } from '@/lib/contexts/AuthContext';
import { PlainNotFound } from './LiveGate';

/** What is about the live catalog, for whoever reads it; for anybody else
 *  nothing, or the plain 404 when it is the whole page. */
export function LiveOnly({ page = false, children }: { page?: boolean; children: React.ReactNode }) {
  const { liveAccess } = useAuth();
  if (liveAccess) return children;
  return page ? <PlainNotFound /> : null;
}

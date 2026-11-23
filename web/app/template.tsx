import React from 'react';
import { Navigation } from '@/components/layout/Navigation';
import { StatusBanner } from '@/components/layout/StatusBanner';
import { DrUrlProvider } from '@/lib/dr/client';
import { requestDrRelease, requestDrTag } from '@/lib/dr/server';

/**
 * The page shell (P6c-1). The server renders it for the first request and
 * the client keeps it across in-app navigations, so the release it reads here
 * (the header middleware stamped) is only the starting value: `DrUrlProvider`
 * follows the location from then on, and the navigation and the version
 * control read the release from it.
 */
export default async function RootTemplate({ children }: { children: React.ReactNode }) {
  const drTag = await requestDrTag();
  // A release has one scope; the navigation and the version control need it (a field
  // release has no spectra to browse, a NIRSpec release no mosaics).
  const drRelease = await requestDrRelease(drTag);
  return (
    <DrUrlProvider tag={drTag} release={drRelease}>
      <Navigation />
      <StatusBanner />
      <main className="flex-1">{children}</main>
    </DrUrlProvider>
  );
}

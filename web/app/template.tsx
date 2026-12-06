import React from 'react';
import { Navigation } from '@/components/layout/Navigation';
import { StatusBanner } from '@/components/layout/StatusBanner';

/** The page shell: the navigation and the status banner above every page. */
export default function RootTemplate({ children }: { children: React.ReactNode }) {
  return (
    <>
      <Navigation />
      <StatusBanner />
      <main className="flex-1">{children}</main>
    </>
  );
}

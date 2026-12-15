// @vitest-environment node
import React from 'react';
import { renderToString } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

vi.mock('next/navigation', () => ({
  usePathname: () => '/nirspec/objects/J1',
  useSearchParams: () => new URLSearchParams('dr=DR2026.1'),
}));
vi.mock('next/link', () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) =>
    React.createElement('a', { href, ...rest }, children),
}));
vi.mock('@/lib/contexts/AuthContext', () => ({
  useAuth: () => ({ user: { id: 'u' }, userProfile: { can_inspect: true } }),
}));

import { CatalogSourceProvider } from '@/lib/sources/client';
import { LIVE_SOURCE, releaseSource, snapshotSource, type CatalogSource } from '@/lib/sources/source';
import { EnterInspectionModeButton } from '@/components/spectra/inspection/EnterInspectionModeButton';

const on = (source: CatalogSource, el: React.ReactElement) =>
  renderToString(<CatalogSourceProvider source={source}>{el}</CatalogSourceProvider>);

describe('mutation controls follow the source, never a URL parameter', () => {
  const button = <EnterInspectionModeButton targetId="J1" filterStr="view=objects" />;
  it('offers inspection mode on the live catalog, whatever the query says', () => {
    expect(on(LIVE_SOURCE, button)).toContain('/inspect?');
  });
  it('hides it on a release and on a snapshot', () => {
    expect(on(releaseSource('DR2026.1'), button)).toBe('');
    expect(on(snapshotSource('DR2026.1'), button)).toBe('');
  });
});

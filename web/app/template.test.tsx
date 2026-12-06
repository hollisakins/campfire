// @vitest-environment node
// The page shell: the server's release is the starting value, and the
// provider follows the location (the shell is not rendered again on an
// in-app navigation), under the rule middleware applies.
import React from 'react';
import { renderToString } from 'react-dom/server';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, describe, expect, it, vi } from 'vitest';

let drTag: string | null = null;
let drRelease: DrRelease | null = null;
let path = '/nirspec';
let search = '';
vi.mock('server-only', () => ({}));
vi.mock('next/navigation', () => ({
  usePathname: () => path,
  useSearchParams: () => new URLSearchParams(search),
}));
vi.mock('@/lib/dr/server', () => ({
  requestDrTag: async () => drTag,
  requestDrRelease: async (tag: string | null) => (tag && drRelease?.tag === tag ? drRelease : null),
}));
vi.mock('@/components/layout/Navigation', () => ({ Navigation: () => null }));
vi.mock('@/components/layout/StatusBanner', () => ({ StatusBanner: () => null }));

import RootTemplate from './template';
import { useDrRelease, useDrTag, type DrRelease } from '@/lib/dr/client';

const Probe = () => React.createElement('i', null, String(useDrTag()));
const ScopeProbe = () => React.createElement('b', null, `${useDrRelease()?.scope}:${useDrRelease()?.version_label}`);
const render = async (child: React.ReactElement) =>
  renderToString(
    <QueryClientProvider client={new QueryClient()}>{await RootTemplate({ children: child })}</QueryClientProvider>,
  );

describe('app/template.tsx', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    drTag = null;
    drRelease = null;
    path = '/nirspec';
    search = '';
  });

  it('provides the release of the location', async () => {
    vi.stubEnv('NEXT_PUBLIC_DR_PAGES', 'all');
    drTag = 'DR-seed';
    search = 'dr=DR-seed';
    expect(await render(<Probe />)).toContain('<i>DR-seed</i>');
  });
  it('follows the location, not the release the shell was first rendered with', async () => {
    vi.stubEnv('NEXT_PUBLIC_DR_PAGES', 'all');
    // The shell was rendered under a field release; the visitor then went to
    // the live NIRSpec catalog, and back into another release.
    drTag = 'cosmos-v1.3';
    search = '';
    expect(await render(<Probe />)).toContain('<i>null</i>');
    search = 'dr=DR-seed';
    expect(await render(<Probe />)).toContain('<i>DR-seed</i>');
  });
  it('names the release from the server row while it still matches', async () => {
    vi.stubEnv('NEXT_PUBLIC_DR_PAGES', 'all');
    drTag = 'cosmos-v1.3';
    drRelease = { tag: 'cosmos-v1.3', scope: 'imaging', field: 'cosmos', version_label: 'v1.3' };
    path = '/imaging/cosmos';
    search = 'dr=cosmos-v1.3';
    expect(await render(<ScopeProbe />)).toContain('<b>imaging:v1.3</b>');
  });
  it('applies the rule middleware applies: no release on a live-only path or with the pages off', async () => {
    vi.stubEnv('NEXT_PUBLIC_DR_PAGES', 'all');
    path = '/map';
    search = 'dr=DR-seed';
    expect(await render(<Probe />)).toContain('<i>null</i>');
    vi.stubEnv('NEXT_PUBLIC_DR_PAGES', 'off');
    path = '/nirspec';
    expect(await render(<Probe />)).toContain('<i>null</i>');
  });
});

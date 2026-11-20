// @vitest-environment node
// The per-navigation shell provides the release the SERVER decided (P6c-1):
// template.tsx re-runs on each navigation and reads the stamped header.
import React from 'react';
import { renderToString } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

let drTag: string | null = null;
let drRelease: DrRelease | null = null;
vi.mock('server-only', () => ({}));
vi.mock('@/lib/dr/server', () => ({
  requestDrTag: async () => drTag,
  requestDrRelease: async (tag: string | null) => (tag && drRelease?.tag === tag ? drRelease : null),
}));
vi.mock('@/components/layout/Navigation', () => ({
  Navigation: ({ drTag, drScope }: { drTag: string | null; drScope: string | null }) =>
    React.createElement('nav', { 'data-dr': String(drTag), 'data-scope': String(drScope) }),
}));
vi.mock('@/components/dr/DrBanner', () => ({ DrBanner: () => null }));
vi.mock('@/components/layout/StatusBanner', () => ({ StatusBanner: () => null }));

import RootTemplate from './template';
import { useDrRelease, useDrTag, type DrRelease } from '@/lib/dr/client';

const Probe = () => React.createElement('i', null, String(useDrTag()));
const ScopeProbe = () => React.createElement('b', null, `${useDrRelease()?.scope}:${useDrRelease()?.version_label}`);

describe('app/template.tsx', () => {
  it('provides the header tag to the client tree and the navigation', async () => {
    drTag = 'DR-seed';
    const html = renderToString(await RootTemplate({ children: <Probe /> }));
    expect(html).toContain('<nav data-dr="DR-seed" data-scope="null"></nav>');
    expect(html).toContain('<i>DR-seed</i>');
  });
  it('provides the release scope: the navigation keeps only the matching instrument in it', async () => {
    drTag = 'cosmos-v1.3';
    drRelease = { tag: 'cosmos-v1.3', scope: 'nircam', field: 'cosmos', version_label: 'v1.3' };
    const html = renderToString(await RootTemplate({ children: <ScopeProbe /> }));
    expect(html).toContain('<nav data-dr="cosmos-v1.3" data-scope="nircam"></nav>');
    expect(html).toContain('<b>nircam:v1.3</b>');
    drRelease = null;
  });
  it('provides null on a live navigation', async () => {
    drTag = null;
    const html = renderToString(await RootTemplate({ children: <Probe /> }));
    expect(html).toContain('<nav data-dr="null" data-scope="null"></nav>');
    expect(html).toContain('<i>null</i>');
  });
});

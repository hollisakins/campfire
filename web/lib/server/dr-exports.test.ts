// Data-release exports (P4b), reader side: which export files a viewer may
// fetch (the files are built by `campfire dr export`, tested in Python).
import { describe, it, expect, vi } from 'vitest';

vi.mock('server-only', () => ({}));

import type { SupabaseClient } from '@supabase/supabase-js';
import { fetchLatestPublishedRelease, fileVisible, openComponentScopes, releaseVisible } from './dr-exports';

describe('visibility', () => {
  const open = openComponentScopes(['nirspec', 'nircam/cosmos', 'photometry/cosmos/COSMOS v1.2']);

  it('program files need the program; the release components are open on the manifest', () => {
    const held = new Set(['pub']);
    expect(fileVisible('spectra', 'pub', held, open)).toBe(true);
    expect(fileVisible('spectra', 'priv', held, open)).toBe(false);
    expect(fileVisible('manifest', 'nircam/cosmos', held, open)).toBe(true);
    expect(fileVisible('manifest', 'photometry/cosmos/COSMOS v1.2', held, open)).toBe(true);
    expect([...open]).not.toContain('nirspec');
  });

  it('a component-shaped name is not open on other streams or outside the release (Codex on #600)', () => {
    const held = new Set(['pub']);
    // a private program slugged like a component: its program streams stay gated
    for (const stream of ['objects', 'spectra', 'line_fits', 'photometry']) {
      expect(fileVisible(stream, 'nircam/cosmos', held, open)).toBe(false);
    }
    // a component the release did not freeze is not open either
    expect(fileVisible('manifest', 'nircam/egs', held, open)).toBe(false);
    expect(fileVisible('manifest', 'nircam/egs', new Set(['nircam/egs']), open)).toBe(true);
    expect(openComponentScopes(null).size).toBe(0);
    expect(openComponentScopes([1, 'nircam/x']).has('nircam/x')).toBe(true);
  });

  it('readers see published releases only; admins every state', () => {
    expect(releaseVisible({ state: 'published' }, false)).toBe(true);
    expect(releaseVisible({ state: 'frozen' }, false)).toBe(false);
    expect(releaseVisible({ state: 'withdrawn' }, false)).toBe(false);
    // a retired field release stays on record for readers
    expect(releaseVisible({ state: 'retired' }, false)).toBe(true);
    expect(releaseVisible({ state: 'frozen' }, true)).toBe(true);
  });
});

describe('fetchLatestPublishedRelease', () => {
  it('asks for the newest published NIRSpec release: a field release is never "the latest data release"', async () => {
    const filters: Array<[string, unknown]> = [];
    const chain = {
      select: () => chain,
      eq: (col: string, value: unknown) => {
        filters.push([col, value]);
        return chain;
      },
      order: () => chain,
      limit: () => chain,
      maybeSingle: async () => ({ data: { tag: 'nirspec-v1.0', doi: null, published_at: '2026-12-01T00:00:00Z' }, error: null }),
    };
    const supabase = { from: () => chain } as unknown as SupabaseClient;
    await expect(fetchLatestPublishedRelease(supabase)).resolves.toMatchObject({ tag: 'nirspec-v1.0' });
    expect(filters).toEqual([['state', 'published'], ['scope', 'nirspec']]);
  });
});

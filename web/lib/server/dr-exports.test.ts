// Data-release exports, reader side: which export files a release offers (the files are built by `campfire dr export`, tested in Python).
import { describe, it, expect, vi } from 'vitest';

vi.mock('server-only', () => ({}));

import type { SupabaseClient } from '@supabase/supabase-js';
import type { Database } from "@/lib/supabase/database.types";
import { fetchLatestPublishedRelease, fileVisible, openComponentScopes, releaseVisible } from './dr-exports';

describe('visibility', () => {
  const open = openComponentScopes(['nirspec', 'nircam/cosmos']);

  it('a release offers the public file of each table and its own field file lists, to everyone', () => {
    for (const stream of ['objects', 'spectra', 'line_fits', 'manifest']) {
      expect(fileVisible(stream, 'public', open)).toBe(true);
    }
    expect(fileVisible('manifest', 'nircam/cosmos', open)).toBe(true);
    expect([...open]).not.toContain('nirspec');
  });

  it('a release carries no photometry: a photometry component opens no file list', () => {
    const named = openComponentScopes(['nirspec', 'photometry/cosmos/COSMOS v1.2']);
    expect(named.size).toBe(0);
    expect(fileVisible('manifest', 'photometry/cosmos/COSMOS v1.2', named)).toBe(false);
  });

  it('no per-program file is offered, and a component only on the file list of a release that froze it', () => {
    // a ledger from before releases were public may still hold program files
    expect(fileVisible('spectra', 'pub', open)).toBe(false);
    expect(fileVisible('spectra', 'priv', open)).toBe(false);
    for (const stream of ['objects', 'spectra', 'line_fits']) {
      expect(fileVisible(stream, 'nircam/cosmos', open)).toBe(false);
    }
    expect(fileVisible('manifest', 'nircam/egs', open)).toBe(false);
    expect(openComponentScopes(null).size).toBe(0);
    expect(openComponentScopes([1, 'nircam/x']).has('nircam/x')).toBe(true);
  });

  it('any imaging instrument\'s component of the release is open like NIRCam\'s', () => {
    const open = openComponentScopes(['nircam/cosmos', 'miri/cosmos', 'acswfc/cosmos', 'wfc3ir/cosmos']);
    expect(fileVisible('manifest', 'miri/cosmos', open)).toBe(true);
    expect(fileVisible('manifest', 'acswfc/cosmos', open)).toBe(true);
    expect(fileVisible('manifest', 'wfc3ir/cosmos', open)).toBe(true);
    // not on a program stream, and not a component the release did not freeze
    expect(fileVisible('spectra', 'miri/cosmos', open)).toBe(false);
    expect(fileVisible('manifest', 'miri/egs', open)).toBe(false);
    // a token that is no imaging instrument is a program name like any other
    expect(openComponentScopes(['nirspec/cosmos', 'niriss/cosmos', 'miri/']).size).toBe(0);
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
    const supabase = { from: () => chain } as unknown as SupabaseClient<Database>;
    await expect(fetchLatestPublishedRelease(supabase)).resolves.toMatchObject({ tag: 'nirspec-v1.0' });
    expect(filters).toEqual([['state', 'published'], ['scope', 'nirspec']]);
  });
});

// The previous / next cache is one entry per catalog source: the same filters
// select different objects in the live catalog, a release and a snapshot.
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { clearNavCache, isAtCacheBoundary, lookupInCache, setNavCache } from './navigation-cache';

const entry = (ids: string[]) => ({ ids, filters: '', sort: 'object_id_asc', pageStart: 0, total: ids.length });

// a browser's sessionStorage, in memory
const stored = new Map<string, string>();
vi.stubGlobal('window', {});
vi.stubGlobal('sessionStorage', {
  getItem: (k: string) => stored.get(k) ?? null,
  setItem: (k: string, v: string) => void stored.set(k, v),
  removeItem: (k: string) => void stored.delete(k),
});

beforeEach(() => stored.clear());

describe('navigation cache', () => {
  it('answers previous and next from the list of the same source only', () => {
    setNavCache(entry(['a', 'private', 'c']), 'snapshot:DR1');
    expect(lookupInCache('a', '', 'object_id_asc', 'snapshot:DR1')).toMatchObject({ prev: null, next: 'private', index: 1, total: 3 });
    // the release and the live catalog never see the snapshot's list
    expect(lookupInCache('a', '', 'object_id_asc', 'release:DR1')).toBeNull();
    expect(lookupInCache('a', '', 'object_id_asc')).toBeNull();
    expect(isAtCacheBoundary('a', 'release:DR1')).toEqual({ atStart: false, atEnd: false });

    setNavCache(entry(['a', 'c']), 'release:DR1');
    expect(lookupInCache('a', '', 'object_id_asc', 'release:DR1')?.next).toBe('c');
    expect(lookupInCache('a', '', 'object_id_asc', 'snapshot:DR1')?.next).toBe('private');
  });

  it('keeps the live entry where it was and clears one source at a time', () => {
    setNavCache(entry(['x', 'y']));
    expect(sessionStorage.getItem('campfire_nav_cache')).not.toBeNull();
    setNavCache(entry(['x']), 'release:DR1');
    clearNavCache('release:DR1');
    expect(lookupInCache('x', '', 'object_id_asc', 'release:DR1')).toBeNull();
    expect(lookupInCache('x', '', 'object_id_asc')?.next).toBe('y');
  });

  it('still checks the filters and the sort', () => {
    setNavCache(entry(['a', 'b']), 'release:DR1');
    expect(lookupInCache('a', 'q=1', 'object_id_asc', 'release:DR1')).toBeNull();
    expect(lookupInCache('a', '', 'redshift_desc', 'release:DR1')).toBeNull();
  });
});

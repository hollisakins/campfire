import { afterEach, describe, expect, it, vi } from 'vitest';
import { fetchJson } from './fetch-json';

describe('fetchJson', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('fetches the url as given', async () => {
    const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    await fetchJson('/api/filter-options');
    expect(fetchMock).toHaveBeenCalledWith('/api/filter-options', { signal: undefined });
  });
});

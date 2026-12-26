'use client';

import { useQuery } from '@tanstack/react-query';
import { fetchJson } from '@/lib/fetch-json';
import { useCatalogSource } from '@/lib/sources/client';
import type { ListsAvailableResponse } from '@/app/api/lists/available/route';

/**
 * The lists the viewer can see (GET /api/lists/available), for the Tags
 * chip. Keyed without the viewer: the QueryClient is cleared on sign-out,
 * and the route answers 401 to anonymous callers, so pass `enabled` only
 * once auth has resolved to a user.
 */
export function useAvailableListsQuery(enabled: boolean = true) {
  // lists belong to the live catalog
  const live = useCatalogSource().capabilities.edit;
  const query = useQuery<ListsAvailableResponse>({
    queryKey: ['availableLists'],
    queryFn: ({ signal }) => fetchJson<ListsAvailableResponse>('/api/lists/available', { signal }),
    staleTime: 60 * 1000,
    enabled: enabled && live,
  });
  // a disabled query still answers from the cache a live page filled
  return { data: live ? query.data : undefined };
}

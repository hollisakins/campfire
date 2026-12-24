'use client';

import { useQuery, keepPreviousData } from '@tanstack/react-query';
import { useSourceReads } from '@/lib/sources/client';
import { filtersToURLParams } from '@/lib/utils/url-params';
import type { MapNamesResponse } from '@/lib/map-reads';
import type { FilterOptions } from '@/lib/actions/filter-params';

export function useFilteredObjectIds(
  filters: FilterOptions,
  hasActiveFilters: boolean
) {
  const { key, get } = useSourceReads();
  return useQuery({
    queryKey: ['filteredObjectIds', filters, key],
    queryFn: ({ signal }) => get<MapNamesResponse>(`/api/map/names?${filtersToURLParams(filters)}`, { signal }),
    enabled: hasActiveFilters,
    placeholderData: keepPreviousData,
    staleTime: 30 * 1000, // 30 seconds
  });
}

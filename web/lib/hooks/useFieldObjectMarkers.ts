'use client';

import { useQuery } from '@tanstack/react-query';
import { useSourceReads } from '@/lib/sources/client';
import type { MapObjectMarker } from '@/lib/actions/map';
import type { MapMarkersResponse } from '@/lib/map-reads';

/** The cache entry of a field's markers. An inspection patches the live one (useInspectionState). */
export const fieldMarkersKey = (sourceKey: string, field: string | undefined) => ['fieldObjectMarkers', sourceKey, field];

export function useFieldObjectMarkers(field: string | undefined, enabled = true) {
  const { key, get } = useSourceReads();
  return useQuery<MapObjectMarker[]>({
    queryKey: fieldMarkersKey(key, field),
    queryFn: async ({ signal }) =>
      (await get<MapMarkersResponse>(`/api/map/markers?field=${encodeURIComponent(field!)}`, { signal })).markers,
    enabled: !!field && enabled,
    staleTime: 10 * 60 * 1000, // 10 minutes — map markers rarely change
  });
}

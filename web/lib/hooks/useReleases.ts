'use client';

import { useQuery } from '@tanstack/react-query';
import type { ReleasesResponse } from '@/app/api/releases/route';
import { drPagesMode } from '@/lib/dr-pages';
import { fetchJson } from '@/lib/fetch-json';

/** The releases this viewer can browse (`GET /api/releases`), newest first. */
export function useReleases(enabled = true) {
  return useQuery<ReleasesResponse>({
    queryKey: ['releases'],
    enabled: enabled && drPagesMode() !== 'off',
    staleTime: 60_000,
    queryFn: ({ signal }) => fetchJson<ReleasesResponse>('/api/releases', { signal }),
  });
}

'use client';

import { useQuery } from '@tanstack/react-query';
import { useSourceReads } from '@/lib/sources/client';
import { fetchJson } from '@/lib/fetch-json';
import type { ProgramsOverviewResponse } from '@/app/api/metadata/programs/route';
import type { ProgramDetailResponse } from '@/app/api/metadata/programs/[slug]/route';
import type { ProgramExposuresResponse } from '@/app/api/metadata/programs/[slug]/exposures/route';
import type { ObservationsOverviewResponse } from '@/app/api/metadata/observations/route';
import type { DatabaseOverviewResponse } from '@/app/api/metadata/overview/route';

// The metadata page fires three of these on mount. As server actions they
// ran one after the other (Next serializes action POSTs per client); as GET
// routes they run in parallel and abort with the query (perf T2-C, #506).
// Keys carry no viewer identity — the QueryClient is cleared on sign-out.

export function useProgramsOverviewQuery(enabled: boolean = true) {
  const { key: dr, get } = useSourceReads();
  return useQuery<ProgramsOverviewResponse>({
    queryKey: ['programsOverview', dr],
    queryFn: ({ signal }) => get<ProgramsOverviewResponse>('/api/metadata/programs', { signal }),
    staleTime: 10 * 60 * 1000, // 10 minutes - program stats rarely change
    enabled,
  });
}

export function useProgramDetailQuery(programSlug: string, enabled: boolean = true) {
  const { key: dr, get } = useSourceReads();
  return useQuery<ProgramDetailResponse>({
    queryKey: ['programDetail', programSlug, dr],
    queryFn: ({ signal }) =>
      get<ProgramDetailResponse>(`/api/metadata/programs/${encodeURIComponent(programSlug)}`, { signal }),
    staleTime: 10 * 60 * 1000,
    enabled: enabled && !!programSlug,
  });
}

// Every exposure of the program's observations. Read live (not part of a data
// release), so the key carries no release tag.
export function useProgramExposuresQuery(programSlug: string, enabled: boolean = true) {
  return useQuery<ProgramExposuresResponse>({
    queryKey: ['programExposures', programSlug],
    queryFn: ({ signal }) =>
      fetchJson<ProgramExposuresResponse>(`/api/metadata/programs/${encodeURIComponent(programSlug)}/exposures`, { signal }),
    staleTime: 10 * 60 * 1000,
    enabled: enabled && !!programSlug,
  });
}

export function useObservationsOverviewQuery(enabled: boolean = true) {
  const { key: dr, get } = useSourceReads();
  return useQuery<ObservationsOverviewResponse>({
    queryKey: ['observationsOverview', dr],
    queryFn: ({ signal }) => get<ObservationsOverviewResponse>('/api/metadata/observations', { signal }),
    staleTime: 10 * 60 * 1000,
    enabled,
  });
}

export function useDatabaseOverviewQuery(enabled: boolean = true) {
  const { key: dr, get } = useSourceReads();
  return useQuery<DatabaseOverviewResponse>({
    queryKey: ['databaseOverview', dr],
    queryFn: ({ signal }) => get<DatabaseOverviewResponse>('/api/metadata/overview', { signal }),
    staleTime: 10 * 60 * 1000,
    enabled,
  });
}

'use client';

import React, { useState, useEffect, useMemo, Suspense, useTransition } from 'react';
import { SignInLink } from '@/components/auth/SignInLink';
import { useSearchParams, usePathname } from 'next/navigation';
import { Breadcrumbs } from '@/components/ui/Breadcrumbs';
import { SpectraTable } from '@/components/spectra/SpectraTable';
import { SpectraFilterBar, AdvancedFilterOptions } from '@/components/spectra/SpectraFilterBar';
import { PinnedObjectsBucket } from '@/components/spectra/PinnedObjectsBucket';
import type { SortColumn, SortDirection, ViewMode } from '@/lib/actions/spectra-types';
import { isValidSortColumn, defaultSortColumn } from '@/lib/actions/spectra-types';
import { LogIn, Loader2 } from 'lucide-react';
import {
  parseFiltersFromURL,
  parsePaginationFromURL,
  parseSortingFromURL,
  parseViewModeFromURL,
  filtersToURLParams,
} from '@/lib/utils/url-params';
import { useDebouncedValue } from '@/lib/hooks/useDebouncedValue';
import { useSpectraQuery } from '@/lib/hooks/useSpectraQuery';
import { useFilterOptionsQuery } from '@/lib/hooks/useFilterOptionsQuery';
import { useDrTag } from '@/lib/dr/client';
import Link from 'next/link';
import { useCatalogLinks, useCatalogSource, useSourceAccess, useSourceCrumbs } from '@/lib/sources/client';
import { activeBandsOf, activeLinesOf, distanceReferenceOf, normalizeFilters, rootOf } from '@/lib/catalog-query/legacy';
import { rerootConditions } from '@/lib/catalog-query/vocabulary';
import { DR_PARAM } from '@/lib/dr/tag';

// Inner component that uses useSearchParams (must be wrapped in Suspense)
function SpectraPageContent() {
  const pathname = usePathname();
  const searchParams = useSearchParams();
  // Release browsing (P6c-1): `?dr=` is not a filter, so it rides beside the
  // filter params on the URL the page writes and on the links it hands out.
  const drTag = useDrTag();
  // The source this address reads (lib/sources): the live catalog here, a
  // release or its snapshot when the page is mounted under their addresses.
  const source = useCatalogSource();
  const access = useSourceAccess();
  const crumbs = useSourceCrumbs(true);
  const links = useCatalogLinks();
  const withTag = (params: URLSearchParams) => {
    if (drTag) params.set(DR_PARAM, drTag);
    return params;
  };

  // useTransition for non-blocking state updates
  const [isPending, startTransition] = useTransition();

  // Parse filters, pagination, view mode, and sorting from URL on initial load
  const initialViewMode = useMemo(() => parseViewModeFromURL(searchParams), [searchParams]);
  const initialFilters = useMemo(() => parseFiltersFromURL(searchParams), [searchParams]);
  const initialPagination = useMemo(() => parsePaginationFromURL(searchParams), [searchParams]);
  const initialSorting = useMemo(() => parseSortingFromURL(searchParams, initialViewMode), [searchParams, initialViewMode]);

  // UI state (kept local)
  const [viewMode, setViewMode] = useState<ViewMode>(initialViewMode);
  const [filters, setFilters] = useState<AdvancedFilterOptions>(initialFilters);
  const [page, setPage] = useState(initialPagination.page);
  const [pageSize, setPageSize] = useState(initialPagination.pageSize);
  const [sortColumn, setSortColumn] = useState<SortColumn>(initialSorting.sortColumn);
  const [sortDirection, setSortDirection] = useState<SortDirection>(initialSorting.sortDirection);
  const [isFullDataset, setIsFullDataset] = useState(false);

  // Debounce filters to avoid excessive database queries
  const { debouncedValue: debouncedFilters, isDebouncing } = useDebouncedValue(filters, 300);

  // Always use normal pagination for queries - server-side sorting is fast
  // The isFullDataset flag only determines client vs server sorting AFTER data arrives

  // TanStack Query for spectra data
  const {
    data: spectraResult,
    isLoading,
    isFetching,
    error: queryError,
  } = useSpectraQuery({
    filters: debouncedFilters,
    page,
    pageSize,
    sortColumn,
    sortDirection,
    viewMode,
    enabled: access.enabled,
  });

  // TanStack Query for filter options (programs, fields, observations)
  const { data: filterOptionsResult } = useFilterOptionsQuery(access.enabled);

  // Derive values from query results
  const spectra = spectraResult?.spectra ?? [];
  const totalCount = spectraResult?.total ?? 0;
  const totalPages = spectraResult?.totalPages ?? 0;
  const error = queryError ? 'Failed to fetch data' : spectraResult?.error ?? null;

  // Derive available filter options
  const availablePrograms = filterOptionsResult?.programs ?? [];
  const availableFields = filterOptionsResult?.fields ?? [];
  const availableObservations = filterOptionsResult?.observations ?? [];
  const availableBands = filterOptionsResult?.photometry_bands ?? [];

  // Update isFullDataset when query results change
  useEffect(() => {
    if (spectraResult) {
      setIsFullDataset(spectraResult.isComplete);
    }
  }, [spectraResult]);

  // Show skeletons whenever fetching (including on filter changes)
  // useTransition keeps inputs responsive during state updates
  const loading = isFetching;

  // Update URL when debounced filters, pagination, or sorting change
  // Using debouncedFilters prevents URL updates on every keystroke, improving performance
  useEffect(() => {
    const params = withTag(filtersToURLParams(debouncedFilters, page, pageSize, sortColumn, sortDirection, viewMode));
    const newSearch = params.toString();
    const currentSearch = searchParams.toString();

    if (newSearch !== currentSearch) {
      // Only the address changes, so write it to the history entry. A router
      // navigation here would discard the spectra action already in flight
      // (Next drops a pending server action when a navigation starts), and
      // its query would never settle: an old-style link (`?gratings=PRISM`)
      // is rewritten on load, at the same moment the first page is fetched.
      window.history.replaceState(null, '', `${pathname}${newSearch ? `?${newSearch}` : ''}`);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debouncedFilters, page, pageSize, sortColumn, sortDirection, viewMode, pathname, searchParams, drTag]);

  // Handle filter changes with useTransition for non-blocking updates
  const handleFilterChange = (newFilters: AdvancedFilterOptions) => {
    startTransition(() => {
      setFilters(newFilters);
      setPage(1);
      // Don't reset isFullDataset - let the query response determine this
    });
  };

  const handlePageChange = (newPage: number) => {
    setPage(newPage);
  };

  const handlePageSizeChange = (newPageSize: number) => {
    setPageSize(newPageSize);
    // Reset to page 1 when page size changes
    setPage(1);
  };

  // Handle sort changes from table
  // In full dataset mode, table handles sorting internally (client-side, no refetch needed)
  // In paginated mode, we need to refetch with new sort params
  const handleSortChange = (column: SortColumn, direction: SortDirection) => {
    if (!isFullDataset) {
      // Reset to page 1 when sort changes in server-side mode
      setPage(1);
    }
    // Always update URL state for bookmarkability
    // In full dataset mode, the query key changes but TanStack Query will use cached data
    // since the filter params haven't changed, only sort params
    setSortColumn(column);
    setSortDirection(direction);
  };

  // Handle view mode change
  const handleViewModeChange = (newMode: ViewMode) => {
    startTransition(() => {
      // the tree is written against the view's root: read it against the new
      // one, keeping what it means (the Spectrum card becomes the spectrum,
      // the top level its object, and back)
      if (filters.conditions.length > 0 && rootOf(newMode) !== rootOf(viewMode)) {
        setFilters({ ...filters, conditions: rerootConditions(filters.conditions, rootOf(viewMode), rootOf(newMode)) });
      }
      setViewMode(newMode);
      setPage(1);
      // Reset sort column if invalid for the new mode
      if (!isValidSortColumn(sortColumn, newMode)) {
        setSortColumn(defaultSortColumn(newMode));
        setSortDirection('asc');
      }
    });
  };

  // Show login prompt if not authenticated
  if (access.signIn) {
    return (
      <div className="container mx-auto px-4 py-8">
        <Breadcrumbs
          items={crumbs}
          className="mb-6"
        />

        <div className="flex flex-col items-center justify-center py-16 text-center">
          <div className="w-16 h-16 bg-card rounded-full flex items-center justify-center mb-6">
            <LogIn className="w-8 h-8 text-text-secondary" />
          </div>
          <h2 className="text-2xl font-semibold text-text-primary mb-2">
            Sign in to view spectra
          </h2>
          <p className="text-text-secondary mb-6 max-w-md">
            Access to NIRSpec spectra requires authentication. Please sign in with your
            CAMPFIRE account to browse the catalog.
          </p>
          <SignInLink
            className="inline-flex items-center gap-2 px-6 py-3 bg-primary text-on-primary rounded-lg hover:bg-primary-hover transition-colors"
          >
            <LogIn className="w-5 h-5" />
            Sign In
          </SignInLink>
        </div>
      </div>
    );
  }

  return (
    <div className="container mx-auto px-4 py-8">
      {/* Breadcrumbs */}
      <Breadcrumbs
        items={crumbs}
        className="mb-6"
      />

      {/* Page Header — pinned-objects bucket sits top-right, opposite the title */}
      <div className="mb-6 flex items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-text-primary mb-2">NIRSpec Spectra</h1>
          <p className="text-text-secondary">
            Browse and filter the CAMPFIRE spectroscopic catalog
          </p>
        </div>
        {!drTag && source.capabilities.edit && <PinnedObjectsBucket />}
        {/* the live catalog's metadata is in the navigation; a release's is reached from here */}
        {source.kind !== 'live' && (
          <Link href={links.metadata()} className="text-sm text-primary hover:underline whitespace-nowrap">
            Programs and observations
          </Link>
        )}
      </div>

      {/* Filter Bar */}
      <div className="mb-6">
        <SpectraFilterBar
          filters={filters}
          onFiltersChange={handleFilterChange}
          availablePrograms={availablePrograms}
          availableFields={availableFields}
          availableObservations={availableObservations}
          availableBands={availableBands}
          isSearchDebouncing={isDebouncing}
          viewMode={viewMode}
        />
      </div>

      {/* Results Container - maintains height during loading to prevent scrollbar flicker */}
      <div className="min-h-[600px]">
        {/* Table - always shown (handles loading/error states internally) */}
        <SpectraTable
          spectra={spectra}
          total={totalCount}
          page={page}
          pageSize={pageSize}
          totalPages={totalPages}
          onPageChange={handlePageChange}
          onPageSizeChange={handlePageSizeChange}
          isFullDataset={isFullDataset}
          sortColumn={sortColumn}
          sortDirection={sortDirection}
          onSortChange={handleSortChange}
          viewMode={viewMode}
          onViewModeChange={handleViewModeChange}
          hasCoordinateSearch={distanceReferenceOf(filters, rootOf(viewMode)) !== null}
          activeLines={activeLinesOf(filters)}
          activeBands={activeBandsOf(filters)}
          currentFilterParams={withTag(filtersToURLParams(filters, page, pageSize, sortColumn, sortDirection, viewMode))}
          loading={loading}
          error={error}
          filters={normalizeFilters(filters, rootOf(viewMode))}
        />
      </div>
    </div>
  );
}

// Loading fallback for Suspense
function SpectraPageLoading() {
  return (
    <div className="container mx-auto px-4 py-8">
      <Breadcrumbs
        items={[
          { label: 'CAMPFIRE', href: '/' },
          { label: 'NIRSpec' },
        ]}
        className="mb-6"
      />
      <div className="flex items-center justify-center py-16">
        <Loader2 className="w-8 h-8 animate-spin text-primary" />
        <span className="ml-3 text-text-secondary">Loading...</span>
      </div>
    </div>
  );
}

// Default export wrapped in Suspense for useSearchParams
export default function SpectraPage() {
  return (
    <Suspense fallback={<SpectraPageLoading />}>
      <SpectraPageContent />
    </Suspense>
  );
}

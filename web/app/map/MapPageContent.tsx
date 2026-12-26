'use client';

import React, { useState, useMemo, useCallback, useEffect } from 'react';
import Link from 'next/link';
import { useSearchParams, usePathname } from 'next/navigation';
import type { MapObjectMarker, FitsglDataset } from '@/lib/actions/map';
import { GLASS_PILL } from '@/components/map/fitsgl/glass';
import { MapViewerWrapper } from '@/components/map/MapViewerWrapper';
import { FiltersModal } from '@/components/filters/FiltersModal';
import { isDefaultFilters, type FilterOptions } from '@/lib/actions/filter-params';
import { parseFiltersFromURL, filtersToURLParams } from '@/lib/utils/url-params';
import { useDebouncedValue } from '@/lib/hooks/useDebouncedValue';
import { useFilterOptionsQuery } from '@/lib/hooks/useFilterOptionsQuery';
import { filtersFor } from '@/lib/catalog-query/release-columns';
import { useCatalogSource, useSourceAccess } from '@/lib/sources/client';
import { useFilteredObjectIds } from '@/lib/hooks/useFilteredObjectIds';
import { useFieldObjectMarkers } from '@/lib/hooks/useFieldObjectMarkers';
import { mapFields } from '@/lib/utils/map-fields';
import type { MapTarget } from '@/lib/utils/map-target';

interface MapPageContentProps {
  fitsglDatasets: FitsglDataset[];
  /** Whether the viewer has a catalog to draw over the imagery. */
  overlays: boolean;
  initialField?: string;
  initialFilter?: string;
  initialCenter?: { ra: number; dec: number };
  initialZoom?: number;
  initialTarget?: MapTarget | null;
  highlightObjectId?: string;
  back?: { href: string; label: string };
}

export function MapPageContent({
  overlays,
  fitsglDatasets,
  initialField,
  initialFilter,
  initialCenter,
  initialZoom,
  initialTarget,
  highlightObjectId,
  back,
}: MapPageContentProps) {
  const pathname = usePathname();
  const searchParams = useSearchParams();

  // Parse filter state from URL
  const source = useCatalogSource();
  const initialFilters = useMemo(
    () => filtersFor(source.capabilities, parseFiltersFromURL(searchParams, 'objects'), 'objects'),
    [searchParams, source],
  );

  // Filter state
  const [filters, setFilters] = useState<FilterOptions>(initialFilters);
  const [panelOpen, setPanelOpen] = useState(false);
  const [currentField, setCurrentField] = useState<string | undefined>(initialField);

  // Debounce filters for queries
  const { debouncedValue: debouncedFilters } = useDebouncedValue(filters, 300);

  // Check if any filters are active
  const hasActiveFilters = useMemo(() => !isDefaultFilters(filters), [filters]);

  // Start the marker query with the page, not with the lazily loaded map
  // chunk (perf T1-6 / #502): same TanStack key as MapViewer's own call, so
  // the two dedupe and the map finds the markers warm. The field guess
  // mirrors MapViewer's default (URL field, else the first field by name).
  const guessedField = useMemo(
    () => currentField || mapFields(fitsglDatasets)[0],
    [currentField, fitsglDatasets],
  );
  useFieldObjectMarkers(guessedField, overlays);

  // Fetch filter options (programs, fields), once the source can be read
  const access = useSourceAccess();
  const { data: filterOptionsResult } = useFilterOptionsQuery(overlays && access.enabled);
  const availablePrograms = filterOptionsResult?.programs ?? [];
  const availableFields = filterOptionsResult?.fields ?? [];
  const availableObservations = filterOptionsResult?.observations ?? [];

  // Scope filter query to the current map field so the RPC only returns
  // objects visible on this field (avoids fetching IDs across all fields).
  const queryFilters = useMemo(() => {
    if (!currentField || debouncedFilters.fields.length > 0) return debouncedFilters;
    return { ...debouncedFilters, fields: [currentField] };
  }, [debouncedFilters, currentField]);

  // Fetch filtered object IDs when filters are active
  const { data: filteredResult } = useFilteredObjectIds(queryFilters, overlays && hasActiveFilters);

  // Build the ID set and marker filter function
  const filteredIdSet = useMemo(() => {
    if (!hasActiveFilters || !filteredResult?.objectIds) return null;
    return new Set(filteredResult.objectIds);
  }, [hasActiveFilters, filteredResult]);

  const markerFilter = useMemo(() => {
    if (!filteredIdSet) return undefined;
    return (marker: MapObjectMarker) => filteredIdSet.has(marker.object_name);
  }, [filteredIdSet]);

  // Handle filter changes
  const handleFilterChange = useCallback((newFilters: FilterOptions) => {
    setFilters(newFilters);
  }, []);

  // Track selected field
  const handleFieldChange = useCallback((field: string) => {
    setCurrentField(field);
  }, []);

  // Sync filter state to URL (preserving map-specific params).
  // Uses history.replaceState (not router.replace) to avoid triggering a
  // Next.js soft navigation on this force-dynamic page, which would
  // re-execute the server component and could race with in-flight filter
  // queries. This matches how MapViewer syncs map params (zoom, pan).
  useEffect(() => {
    const filterParams = filtersToURLParams(debouncedFilters);
    const currentUrl = new URL(window.location.href);

    // Extract current filter params from URL (everything that ISN'T a map param)
    const mapParamKeys = new Set(['field', 'filter', 'ra', 'dec', 'z', 'zoom', 'highlight', 'target']);
    const currentFilterEntries: [string, string][] = [];
    for (const [key, val] of currentUrl.searchParams) {
      if (!mapParamKeys.has(key)) currentFilterEntries.push([key, val]);
    }

    // Compare only the filter portion — sort both to avoid ordering differences
    const sortEntries = (entries: Iterable<[string, string]>) =>
      [...entries].sort(([a], [b]) => a.localeCompare(b)).map(([k, v]) => `${k}=${v}`).join('&');
    const newFilterStr = sortEntries(filterParams);
    const currentFilterStr = sortEntries(currentFilterEntries);

    if (newFilterStr !== currentFilterStr) {
      // Rebuild the full URL: preserve existing map params, replace filter params
      const url = new URL(window.location.href);
      // Clear non-map params
      for (const key of [...url.searchParams.keys()]) {
        if (!mapParamKeys.has(key)) url.searchParams.delete(key);
      }
      // Add filter params
      for (const [key, val] of filterParams) {
        url.searchParams.set(key, val);
      }
      window.history.replaceState(null, '', url.toString());
    }
  }, [debouncedFilters, pathname]);

  return (
    <div className="h-[calc(100vh-72px)] relative">
      <MapViewerWrapper
        overlays={overlays}
        fitsglDatasets={fitsglDatasets}
        initialField={initialField}
        initialFilter={initialFilter}
        initialCenter={initialCenter}
        initialZoom={initialZoom}
        initialTarget={initialTarget}
        highlightObjectId={highlightObjectId}
        markerFilter={markerFilter}
        filteredIdSet={filteredIdSet}
        onOpenFilters={overlays ? () => setPanelOpen(true) : undefined}
        hasActiveFilters={hasActiveFilters}
        onFieldChange={handleFieldChange}
      />
      <FiltersModal
        isOpen={panelOpen}
        onClose={() => setPanelOpen(false)}
        filters={filters}
        onApply={handleFilterChange}
        availablePrograms={availablePrograms}
        availableFields={availableFields}
        availableObservations={availableObservations}
        availableBands={filterOptionsResult?.photometry_bands ?? []}
        hidePosition
      />
      {back && (
        <Link
          href={back.href}
          aria-label={`Back to ${back.label}`}
          className={`fitsgl-chrome absolute left-3 top-3 z-[500] ${GLASS_PILL} px-3 py-2 font-mono text-xs text-text-primary hover:text-primary`}
        >
          &larr;<span className="hidden sm:inline"> {back.label}</span>
        </Link>
      )}
    </div>
  );
}

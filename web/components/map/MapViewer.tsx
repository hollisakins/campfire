'use client';

import React, { useState, useEffect, useCallback, useRef, useMemo } from 'react';
import type { MapObjectMarker, FitsglDataset, Shutter, SkyBbox } from '@/lib/actions/map';
import type { MapTarget } from '@/lib/utils/map-target';
import { FitsGLMapSurface } from './FitsGLMapSurface';
import { useFieldObjectMarkers } from '@/lib/hooks/useFieldObjectMarkers';
import { useAuth } from '@/lib/contexts/AuthContext';
import { useFieldSlits } from '@/lib/hooks/useFieldSlits';
import { mapFields } from '@/lib/utils/map-fields';
import { MapContextMenu } from './MapContextMenu';

function updateMapUrl(params: Record<string, string | undefined>) {
  const url = new URL(window.location.href);
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined) url.searchParams.set(key, value);
    else url.searchParams.delete(key);
  }
  window.history.replaceState(null, '', url.toString());
}

interface MapViewerProps {
  overlays: boolean;
  fitsglDatasets: FitsglDataset[];
  initialField?: string;
  initialFilter?: string;
  initialCenter?: { ra: number; dec: number };
  initialZoom?: number;
  initialTarget?: MapTarget | null;
  highlightObjectId?: string;
  markerFilter?: (marker: MapObjectMarker) => boolean;
  filteredIdSet?: Set<string> | null;
  onOpenFilters?: () => void;
  hasActiveFilters?: boolean;
  onFieldChange?: (field: string) => void;
}

export function MapViewer({
  overlays,
  fitsglDatasets,
  initialField,
  initialFilter,
  initialCenter,
  initialZoom,
  initialTarget,
  highlightObjectId,
  markerFilter,
  filteredIdSet,
  onOpenFilters,
  hasActiveFilters,
  onFieldChange: onFieldChangeProp,
}: MapViewerProps) {
  const { liveAccess } = useAuth();
  // The field's default composite dataset, keyed by field.
  const datasetByField = useMemo(() => {
    const map = new Map<string, FitsglDataset>();
    for (const d of fitsglDatasets) {
      if (d.kind === 'field') map.set(d.field, d);
    }
    return map;
  }, [fitsglDatasets]);
  const fields = useMemo(() => mapFields(fitsglDatasets), [fitsglDatasets]);

  const [selectedField, setSelectedField] = useState<string>(
    initialField || fields[0] || ''
  );
  const [showMarkers, setShowMarkers] = useState(true);
  const [showSlits, setShowSlits] = useState(false);
  // Sky box of the current view, reported by the map (debounced); null (= no
  // shutter query yet) until it reports one, and again on a field switch so
  // the new field is never fetched unscoped.
  const [viewBbox, setViewBbox] = useState<SkyBbox | null>(null);
  useEffect(() => { setViewBbox(null); }, [selectedField]);

  // Fetch markers and slits via React Query (cached per field). Shutters only
  // while the overlay is on, and only for the (padded) view box — see
  // useFieldSlits (perf T1-6 / #502).
  const { data: markers = [] } = useFieldObjectMarkers(selectedField, overlays);
  const { data: slits = [] } = useFieldSlits(selectedField, {
    enabled: overlays && showSlits,
    bbox: viewBbox,
  });
  const [contextMenu, setContextMenu] = useState<{
    coords: { ra: number; dec: number };
    position: { x: number; y: number };
  } | null>(null);
  const mapWrapperRef = useRef<HTMLDivElement>(null);

  // Notify parent when field changes. The field is also written to the URL,
  // on first load too: the surface writes only the view (ra / dec / z), which
  // names no place without its field when the link is shared.
  useEffect(() => {
    if (!selectedField) return;
    updateMapUrl({ field: selectedField });
    onFieldChangeProp?.(selectedField);
  }, [selectedField, onFieldChangeProp]);

  // Bridge: map target names (shutters.target_name) → object names
  const targetIdToObjectId = useMemo(() => {
    const map = new Map<string, string>();
    for (const m of markers) {
      for (const tid of m.member_target_names) {
        map.set(tid, m.object_name);
      }
    }
    return map;
  }, [markers]);

  // Build slit filter from filteredIdSet via target→object bridge
  const slitFilter = useMemo(() => {
    if (!filteredIdSet) return undefined;
    return (slit: Shutter) => {
      const objectId = targetIdToObjectId.get(slit.target_name);
      return objectId ? filteredIdSet.has(objectId) : false;
    };
  }, [filteredIdSet, targetIdToObjectId]);

  const handleFieldChange = useCallback((field: string) => {
    setSelectedField(field);
    // `filter` named a band of the field the link opened on.
    updateMapUrl({ field, filter: undefined });
  }, []);

  const handleContextMenu = useCallback((data: { coords: { ra: number; dec: number }; position: { x: number; y: number } }) => {
    const wrapper = mapWrapperRef.current;
    if (!wrapper) return;
    const rect = wrapper.getBoundingClientRect();
    setContextMenu({
      coords: data.coords,
      position: { x: data.position.x - rect.left, y: data.position.y - rect.top },
    });
  }, []);

  const closeContextMenu = useCallback(() => setContextMenu(null), []);

  const activeDataset = datasetByField.get(selectedField);
  if (!activeDataset) {
    return (
      <div className="flex flex-col items-center justify-center gap-4 h-full bg-surface-2 text-text-secondary">
        <p className="text-lg font-medium">
          {selectedField ? `No map for ${selectedField}` : 'No maps available'}
        </p>
        {fields.length > 0 && (
          <div className="flex flex-wrap justify-center gap-2">
            {fields.map((f) => (
              <button
                key={f}
                type="button"
                onClick={() => handleFieldChange(f)}
                className="px-3 py-1.5 rounded-lg border border-border bg-card font-mono text-sm text-text-primary hover:bg-card-hover transition-colors"
              >
                {f}
              </button>
            ))}
          </div>
        )}
      </div>
    );
  }

  // The deep-linked view belongs to the deep-linked field only: a manual
  // field switch starts from that field's default.
  const onInitialField = !initialField || initialField === selectedField;

  return (
    <div ref={mapWrapperRef} className="relative h-full w-full">
      <FitsGLMapSurface
        dataset={activeDataset}
        overlays={overlays}
        initialBand={onInitialField ? initialFilter : undefined}
        markers={markers}
        showMarkers={showMarkers}
        highlightObjectId={highlightObjectId}
        markerFilter={markerFilter}
        initialCenter={onInitialField ? initialCenter : undefined}
        initialZoom={onInitialField && initialCenter ? initialZoom : undefined}
        initialTarget={initialTarget}
        fields={fields}
        selectedField={selectedField}
        onFieldChange={handleFieldChange}
        onToggleMarkers={setShowMarkers}
        markerCount={markers.length}
        shutters={slits}
        showShutters={showSlits}
        onToggleShutters={setShowSlits}
        shutterFilter={slitFilter}
        onViewBounds={setViewBbox}
        onContextMenu={handleContextMenu}
        onOpenFilters={onOpenFilters}
        hasActiveFilters={hasActiveFilters}
      />
      {contextMenu && (
        <MapContextMenu
          coords={contextMenu.coords}
          position={contextMenu.position}
          cutoutField={overlays && liveAccess ? selectedField : undefined}
          searchable={overlays}
          onClose={closeContextMenu}
        />
      )}
    </div>
  );
}

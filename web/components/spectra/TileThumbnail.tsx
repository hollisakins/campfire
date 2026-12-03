'use client';

import React, { useState, useMemo } from 'react';
import Link from 'next/link';
import { useNearbyShuttersQuery } from '@/lib/hooks/useNearbyShuttersQuery';
import { computeShutterRects, type ShutterGeometry } from '@/lib/utils/shutter-overlay';
import { useAssetVersion } from '@/lib/contexts/AssetVersionContext';
import { useAuth } from '@/lib/contexts/AuthContext';
import { useCatalogSource } from '@/lib/sources/client';

/** Which catalog `targetId` names. Target and object ids are looked up in
 *  different tables and are not guaranteed disjoint, so the caller must say. */
export type TileThumbnailKind = 'object' | 'target';

interface TileThumbnailProps {
  targetId: string;
  kind: TileThumbnailKind;
  size?: number;
  /** CSS display size in px. Defaults to `size`. Use a smaller value than `size` for higher-resolution rendering. */
  displaySize?: number;
  shutters?: boolean;
  fov?: number;
  /** Required when shutters=true: object coordinates for shutter geometry lookup */
  ra?: number;
  dec?: number;
  field?: string;
  linkToMap?: {
    field: string;
    ra: number;
    dec: number;
  };
  /** Map of target_id → hex color for multi-target shutter coloring (object detail page) */
  memberColors?: Record<string, string>;
  /** Draw only these targets' shutters (a snapshot's object page: the members the viewer can see). */
  onlyTargets?: string[];
  className?: string;
}

const NO_SHUTTERS: ShutterGeometry[] = [];

/**
 * Displays a tile-composited thumbnail for a NIRSpec object.
 * When shutters=true and coordinates are provided, renders a client-side
 * SVG overlay with vector shutter rectangles.
 */
export const TileThumbnail: React.FC<TileThumbnailProps> = ({
  targetId,
  kind,
  size = 48,
  displaySize,
  shutters = false,
  fov = 5,
  ra,
  dec,
  field,
  linkToMap,
  memberColors,
  onlyTargets,
  className,
}) => {
  const cssSize = displaySize ?? size;
  // The live catalog names the cutout by its row, which needs an account. A
  // release or snapshot asks for the position, which the public map answers
  // for anyone.
  const { user, loading: authLoading } = useAuth();
  const source = useCatalogSource();
  const byPosition = source.kind !== 'live' && ra !== undefined && dec !== undefined && field !== undefined;
  // A release's overlay is its own shutters (public); the live one needs an account.
  const overlay = source.kind === 'release' || !!user;
  const [isLoading, setIsLoading] = useState(true);
  const [hasError, setHasError] = useState(false);

  // Cutout image URL (never includes shutters — always a clean RGB crop).
  // `v` is the field's imaging asset version: the response is browser-cached
  // for a week, so a re-deployed field must change the URL (#497).
  const assetVersion = useAssetVersion(field);
  const src = (byPosition
    ? `/api/tile-thumbnail?field=${encodeURIComponent(field!)}&ra=${ra}&dec=${dec}&size=${size}&fov=${fov}`
    : `/api/tile-thumbnail?target_id=${encodeURIComponent(targetId)}&kind=${kind}&size=${size}&fov=${fov}`)
    + (assetVersion ? `&v=${assetVersion}` : '');

  // Shutter geometry, keyed on the coordinates (not on color/visibility
  // changes). A cached GET route rather than a server action (#506): the
  // action queued behind the page's other actions on every object view, for
  // geometry that only changes on a deployment.
  const hasCoordinates = ra !== undefined && dec !== undefined && field !== undefined;
  const shuttersQuery = useNearbyShuttersQuery({
    // fetched only where the overlay is drawn (the list's thumbnails have none)
    field, ra, dec, fov, version: assetVersion, enabled: hasCoordinates && shutters && overlay,
  });
  const allShutters = (hasCoordinates && (shuttersQuery.data?.shutters as ShutterGeometry[] | undefined)) || NO_SHUTTERS;
  const rawShutters = useMemo(
    () => (onlyTargets ? allShutters.filter((s) => onlyTargets.includes((s as unknown as { object_id: string }).object_id)) : allShutters),
    [allShutters, onlyTargets],
  );

  // Recompute colored rects when geometry OR colors change (no refetch)
  const shutterRects = useMemo(
    () => rawShutters.length > 0 && ra != null && dec != null
      ? computeShutterRects(rawShutters, ra, dec, fov, cssSize, targetId, memberColors)
      : [],
    [rawShutters, ra, dec, fov, cssSize, targetId, memberColors],
  );

  if (authLoading && !byPosition) {
    return <div className={`bg-surface-2 rounded animate-pulse ${className || ''}`} style={{ width: cssSize, height: cssSize }} />;
  }
  if (hasError || (!user && !byPosition)) {
    const placeholder = (
      <div
        className={`bg-surface-2 rounded flex items-center justify-center ${className || ''}`}
        style={{ width: cssSize, height: cssSize }}
      >
        <span className="text-text-tertiary text-xs">N/A</span>
      </div>
    );
    return linkToMap ? (
      <Link
        href={`/map?field=${encodeURIComponent(linkToMap.field)}&ra=${linkToMap.ra}&dec=${linkToMap.dec}&z=8&highlight=${encodeURIComponent(targetId)}`}
        title="View on map"
      >
        {placeholder}
      </Link>
    ) : placeholder;
  }

  const img = (
    <div
      className={`relative rounded overflow-hidden border border-border dark:border-border-strong ${
        linkToMap ? 'hover:border-primary dark:hover:border-primary transition-colors' : ''
      } ${className || ''}`}
      style={{ width: cssSize, height: cssSize }}
    >
      {isLoading && (
        <div
          className="absolute inset-0 bg-surface-2 animate-pulse"
          style={{ width: cssSize, height: cssSize }}
        />
      )}
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src={src}
        alt={`Tile cutout for ${targetId}`}
        width={cssSize}
        height={cssSize}
        loading="lazy"
        onLoad={() => setIsLoading(false)}
        onError={() => {
          setIsLoading(false);
          setHasError(true);
        }}
        className={`object-cover ${isLoading ? 'opacity-0' : 'opacity-100'}`}
        style={{ width: cssSize, height: cssSize, imageRendering: 'auto', transition: 'opacity 0.2s' }}
      />
      {/* Vector shutter overlay */}
      {shutters && shutterRects.length > 0 && (
        <svg
          width={cssSize}
          height={cssSize}
          className="absolute inset-0 pointer-events-none"
          style={{ width: cssSize, height: cssSize }}
        >
          {shutterRects.map((rect, i) => (
            <rect
              key={i}
              x={-rect.width / 2}
              y={-rect.height / 2}
              width={rect.width}
              height={rect.height}
              fill={rect.fill}
              fillOpacity={rect.fillOpacity}
              stroke={rect.stroke}
              strokeOpacity={rect.strokeOpacity}
              strokeWidth={rect.strokeWidth}
              strokeDasharray={rect.strokeDasharray}
              transform={`translate(${rect.x},${rect.y}) rotate(${rect.rotation})`}
            />
          ))}
        </svg>
      )}
    </div>
  );

  if (linkToMap) {
    return (
      <Link
        href={`/map?field=${encodeURIComponent(linkToMap.field)}&ra=${linkToMap.ra}&dec=${linkToMap.dec}&z=8&highlight=${encodeURIComponent(targetId)}`}
        className="block"
        title="View on map"
      >
        {img}
      </Link>
    );
  }

  return img;
};

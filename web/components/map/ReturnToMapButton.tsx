'use client';

import { useState, useEffect } from 'react';
import Link from 'next/link';
import { useCatalogSource } from '@/lib/sources/client';
import type { CatalogSource } from '@/lib/sources/source';

/** The map view an object was opened from, per catalog: a release's object never leads to the live map's view. */
const keyOf = (source: CatalogSource) => `campfire-map-return-url:${source.key}`;

/** Remember this map view, for the object page about to open. */
export function rememberMapView(source: CatalogSource): void {
  try { sessionStorage.setItem(keyOf(source), window.location.href); } catch { /* storage is off */ }
}

export function ReturnToMapButton() {
  const key = keyOf(useCatalogSource());
  const [mapUrl, setMapUrl] = useState<string | null>(null);

  useEffect(() => {
    try { setMapUrl(sessionStorage.getItem(key)); } catch { /* storage is off */ }
  }, [key]);

  if (!mapUrl) return null;

  return (
    <Link
      href={mapUrl}
      onClick={() => sessionStorage.removeItem(key)}
      className="text-sm text-primary hover:text-primary-hover flex items-center gap-1"
      title="Return to your previous map view"
    >
      ← Return to Map
    </Link>
  );
}

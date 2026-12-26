/**
 * The catalog a page is reading: the live catalog, a published release, or
 * a release's snapshot. The address decides, never a parameter:
 *
 *   /nirspec/...                    the live catalog
 *   /releases/<tag>/browse/...      a release: public data, same for everyone
 *   /snapshots/<tag>/...            its snapshot: the frozen catalog of every
 *                                   program, for signed-in members
 *
 * Components take the source (`useCatalogSource`, lib/sources/client.tsx)
 * and never branch on which kind it is: they ask for a capability, link
 * through its `base`, and read through its `api`. A release or snapshot is
 * read through `/api/catalog/<kind>/<tag>/...`, which mirrors the live
 * routes' paths and response shapes and never touches a live table.
 * No directive: both sides import this.
 */

import { DR_TAG_RE } from '@/lib/dr/tag';

export type SourceKind = 'live' | 'release' | 'snapshot';

/** What a page may offer on a source. Only the live catalog can be edited. */
export interface SourceCapabilities {
  /** Inspection, comments, lists, pins: everything that writes. */
  edit: boolean;
  /** Bulk FITS and CSV downloads of a filtered list. */
  bulkDownload: boolean;
  /** Previous / next object within a filtered list. */
  navigation: boolean;
  /** "Copy as SQL" and the filters the source cannot evaluate (lists, comments). */
  liveFilters: boolean;
  /**
   * The external photometric catalogs: band filters and columns, Photo-z,
   * the SED and P(z) panels. Only the live catalog has them: a release
   * carries none.
   */
  photometry: boolean;
  /** Whether a map draws this catalog (at `map`). */
  map: boolean;
}

export interface CatalogSource {
  kind: SourceKind;
  /** The release tag (null for the live catalog). */
  tag: string | null;
  /** Part of every query key, so two sources never share a cache entry. */
  key: string;
  /** Where the source's pages live. */
  base: string;
  /** The API prefix its reads go through (null: the live routes). */
  api: string | null;
  /** The map its pages link to. A snapshot has none of its own: the live one. */
  map: string;
  capabilities: SourceCapabilities;
}

const LIVE_CAPABILITIES: SourceCapabilities = { edit: true, bulkDownload: true, navigation: true, liveFilters: true, photometry: true, map: true };
const FROZEN_CAPABILITIES: SourceCapabilities = { edit: false, bulkDownload: false, navigation: true, liveFilters: false, photometry: false, map: true };

/**
 * The filter keys only the live catalog can answer: tags, review state and
 * photometry (the 'band' table, Photo-z, Has photometry). A test holds the
 * list to what a release has (lib/catalog-query/release-columns.ts).
 */
export const LIVE_FILTER_KEYS = ['tag', 'needs_review', 'band', 'photo_z', 'has_photometry'] as const;

/** The filter keys the bar and the cards leave out on a source with these capabilities. */
export function hiddenFilterKeys(capabilities: Pick<SourceCapabilities, 'liveFilters'>): string[] {
  return capabilities.liveFilters ? [] : [...LIVE_FILTER_KEYS];
}

/** The list columns a release or snapshot leaves out: Photo-z, Tags, and Status (the review state). */
export function hiddenListColumns(capabilities: Pick<SourceCapabilities, 'liveFilters'>): string[] {
  return capabilities.liveFilters ? [] : ['photo_z', 'obj_lists', 'staleness'];
}

export const LIVE_SOURCE: CatalogSource = {
  kind: 'live', tag: null, key: 'live', base: '/nirspec', api: null, map: '/map', capabilities: LIVE_CAPABILITIES,
};

export function releaseSource(tag: string): CatalogSource {
  const t = encodeURIComponent(tag);
  return {
    kind: 'release', tag, key: `release:${tag}`, base: `/releases/${t}/browse`,
    api: `/api/catalog/release/${t}`, map: `/releases/${t}/browse/map`, capabilities: FROZEN_CAPABILITIES,
  };
}

export function snapshotSource(tag: string): CatalogSource {
  const t = encodeURIComponent(tag);
  return {
    kind: 'snapshot', tag, key: `snapshot:${tag}`, base: `/snapshots/${t}`,
    api: `/api/catalog/snapshot/${t}`, map: LIVE_SOURCE.map, capabilities: { ...FROZEN_CAPABILITIES, map: false },
  };
}

export function sourceOf(kind: string, tag: string): CatalogSource | null {
  if (!DR_TAG_RE.test(tag)) return null;
  if (kind === 'release') return releaseSource(tag);
  if (kind === 'snapshot') return snapshotSource(tag);
  return null;
}

/** The source a page address reads. Anything else is the live catalog. */
export function sourceOfPath(pathname: string | null | undefined): CatalogSource {
  if (!pathname) return LIVE_SOURCE;
  const parts = pathname.split('/').filter(Boolean);
  try {
    if (parts[0] === 'releases' && parts[2] === 'browse' && parts[1]) {
      return sourceOf('release', decodeURIComponent(parts[1])) ?? LIVE_SOURCE;
    }
    if (parts[0] === 'snapshots' && parts[1]) {
      return sourceOf('snapshot', decodeURIComponent(parts[1])) ?? LIVE_SOURCE;
    }
  } catch {
    /* a malformed escape is not a release address */
  }
  return LIVE_SOURCE;
}

/**
 * The URL a read goes to: a live route path (`/api/objects/lines?...`) as it
 * is for the live catalog, and the same path under the source's prefix for a
 * release or snapshot.
 */
export function sourceUrl(source: CatalogSource, livePath: string): string {
  if (!source.api) return livePath;
  if (!livePath.startsWith('/api/')) throw new Error(`not an API path: ${livePath}`);
  return `${source.api}${livePath.slice('/api'.length)}`;
}

/** The object page of `objectName` in this source. */
export function objectHref(source: CatalogSource, objectName: string, query?: string): string {
  return `${source.base}/objects/${encodeURIComponent(objectName)}${query ? `?${query}` : ''}`;
}

/** The source's map, opened on one object. */
export function mapObjectHref(source: CatalogSource, at: { field: string; ra: number; dec: number; name: string }): string {
  return `${source.map}?field=${encodeURIComponent(at.field)}&ra=${at.ra}&dec=${at.dec}&z=8&highlight=${encodeURIComponent(at.name)}`;
}

/** The metadata pages of this source. */
export function metadataHref(source: CatalogSource, programSlug?: string): string {
  return programSlug
    ? `${source.base}/metadata/programs/${encodeURIComponent(programSlug)}`
    : `${source.base}/metadata`;
}

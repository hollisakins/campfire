import 'server-only';

import type { SupabaseClient } from '@supabase/supabase-js';
import type { Database } from "@/lib/supabase/database.types";
import type { NircamFieldImagesResult } from '@/lib/actions/nircam';
import { archivePool, parseKey, PUBLIC_ROOT } from '@/lib/layout';
import { releaseProvenanceByInstrument } from '@/lib/dr-releases';
import {
  compareFilters, imagingInstrumentRank, imagingProductTypes, instrumentOfProductType, isImagingInstrument,
  parseImagingComponent, sortImagingInstruments,
} from '@/lib/imaging-instruments';
import { alignCatalogName, expmapPlotKey, manifestBase, quicklookBase, thumbnailBase } from '@/lib/nircam-product-keys';
import { listReleaseInventory, listReleaseMembersIn, releaseDownloadUrls, type ReleaseMember } from '@/lib/server/dr-files';
import type { FieldCoverage, NircamExpmap, NircamFieldSummary, NircamImage } from '@/lib/types';

/**
 * An imaging release as the field page takes it: the same summary, product
 * rows, previews and manifests the live field page loads, read from the
 * release's own rows (its mosaic index, its field record, its file list) as
 * the viewer, signed in or not. A field release holds every instrument of
 * the field: its components are `<instrument>/<field>`, and each row says
 * which instrument it is. Nothing here reads a live table. Files are
 * the release's archived copies: a public one is linked at its public
 * address, which needs no account and does not expire.
 */

export interface ReleaseFieldRow {
  tag: string;
  field?: string | null;
  version_label?: string | null;
  state: string;
  components?: unknown;
  counts: unknown;
  frozen_at: string | null;
  published_at: string | null;
  retired_at?: string | null;
  notes: string | null;
  known_issues: string | null;
}

export interface ReleaseFieldPayload {
  tag: string;
  field: string;
  release: {
    tag: string; version_label: string | null; state: string; frozen_at: string | null; published_at: string | null;
    retired_at: string | null; notes: string | null; known_issues: string | null;
  };
  summary: NircamFieldSummary;
  images: NircamImage[];
  expmaps: NircamExpmap[];
  fieldImages: NircamFieldImagesResult;
  /** The frozen field row's `footprints` and `regions`, for the coverage panel. */
  overlays: { footprints: unknown; regions: unknown };
  /** live storage key -> where the release's copy of the FITS downloads from. */
  downloads: Record<string, string>;
}

// One product's type under every imaging instrument (`<instrument>_<product>`).
const LAYOUT = imagingProductTypes('layout');
const EXPMAP_PLOT = imagingProductTypes('expmap_plot');
const THUMBNAIL = imagingProductTypes('mosaic_thumbnail');
const QUICKLOOK = imagingProductTypes('mosaic_quicklook');
const MANIFEST = imagingProductTypes('mosaic_manifest');
const ALIGN_CATALOG = imagingProductTypes('align_catalog');
const MOSAIC = imagingProductTypes('mosaic');
const EXPMAP = imagingProductTypes('expmap');
const PREVIEWS = [...LAYOUT, ...EXPMAP_PLOT, ...THUMBNAIL, ...QUICKLOOK, ...MANIFEST, ...ALIGN_CATALOG];
const FITS = [...MOSAIC, ...EXPMAP];
const PAGE = 1000;

function formatPixelScale(arcsec: unknown): string | null {
  if (typeof arcsec !== 'number' || !Number.isFinite(arcsec) || arcsec <= 0) return null;
  return `${Math.round(arcsec * 1000)}mas`;
}

function publicHref(archiveKey: string): string | null {
  return archivePool(archiveKey) === PUBLIC_ROOT
    ? `/api/dr/file/${archiveKey.split('/').map(encodeURIComponent).join('/')}`
    : null;
}

/** Where each archived member is fetched from: its public address, else a signed link. */
async function hrefs(members: Map<string, ReleaseMember | null>): Promise<Map<string, string>> {
  const out = new Map<string, string>();
  const signed = new Map<string, ReleaseMember | null>();
  for (const [key, m] of members) {
    if (!m) continue;
    const href = publicHref(m.archiveKey);
    if (href) out.set(key, href);
    else signed.set(key, m);
  }
  if (signed.size > 0) {
    for (const [key, url] of await releaseDownloadUrls(signed, 21600)) if (url) out.set(key, url);
  }
  return out;
}

/**
 * The instruments of a field release, in display order: its imaging
 * components of the field. A release frozen before components named an
 * instrument is NIRCam's.
 */
export function releaseFieldInstruments(components: unknown, field: string): string[] {
  const list = Array.isArray(components) ? components.filter((c): c is string => typeof c === 'string') : [];
  const found = list.flatMap((c) => {
    const parsed = parseImagingComponent(c);
    return parsed && parsed.field === field ? [parsed.instrument] : [];
  });
  return found.length > 0 ? sortImagingInstruments(found) : ['nircam'];
}

export async function loadReleaseField(supabase: SupabaseClient<Database>, release: ReleaseFieldRow): Promise<ReleaseFieldPayload | null> {
  const field = release.field;
  if (!field) return null;
  const tag = release.tag;
  const instruments = releaseFieldInstruments(release.components, field);
  const components = instruments.map((i) => `${i}/${field}`);

  const images: NircamImage[] = [];
  for (let from = 0; ; from += PAGE) {
    const { data, error } = await supabase
      .from('dr_mosaics')
      .select('mosaic_id, instrument, field, tile, filter, pixel_scale, extension, epoch, file_path, file_size')
      .eq('tag', tag).eq('field', field)
      .order('instrument').order('filter').order('tile').order('mosaic_id')
      .range(from, from + PAGE - 1);
    if (error) throw new Error(`mosaic index failed: ${error.message}`);
    images.push(...((data as NircamImage[] | null) ?? []));
    if ((data?.length ?? 0) < PAGE) break;
  }
  for (const img of images) img.instrument = img.instrument ?? 'nircam';

  const [members, expmapListings, fieldRow] = await Promise.all([
    listReleaseMembersIn(supabase, tag, { components, productTypes: [...PREVIEWS, ...FITS] }),
    Promise.all(instruments.map((i) =>
      listReleaseInventory(supabase, tag, { component: `${i}/${field}`, productTypes: [`${i}_expmap`] }))),
    supabase.from('dr_fields').select('display_name, center_ra, center_dec, coverage_area_arcmin2, coverage_area_deg2, expmap_pixel_scale_arcsec, instrument_coverage, footprints, regions')
      .eq('tag', tag).eq('field', field).maybeSingle(),
  ]);
  const byKey = new Map<string, ReleaseMember | null>(members.map((m) => [m.storageKey, m]));
  const href = await hrefs(byKey);
  const rec = fieldRow.data as Record<string, unknown> | null;

  const fieldImages: NircamFieldImagesResult = {
    layoutUrl: null, expmapPlots: {}, thumbnails: {}, quicklooks: {}, manifests: {}, alignCatalogs: [],
    downloadable: members.filter((m) => FITS.includes(m.productType)).map((m) => m.storageKey),
  };
  const downloads: Record<string, string> = {};
  let layoutRank = Infinity;
  for (const m of members) {
    const url = href.get(m.storageKey);
    if (!url) continue;
    const key = m.storageKey;
    const instrument = instrumentOfProductType(m.productType);
    if (FITS.includes(m.productType)) downloads[key] = url;
    else if (LAYOUT.includes(m.productType)) {
      // the first instrument's layout the release holds, NIRCam first
      if (imagingInstrumentRank(instrument) < layoutRank) {
        layoutRank = imagingInstrumentRank(instrument);
        fieldImages.layoutUrl = url;
      }
    } else if (EXPMAP_PLOT.includes(m.productType)) {
      let filt: string | undefined;
      try { filt = parseKey(key).scope.filt as string | undefined; } catch { filt = undefined; }
      if (filt) fieldImages.expmapPlots[expmapPlotKey(instrument, filt)] = url;
    } else if (THUMBNAIL.includes(m.productType)) fieldImages.thumbnails[thumbnailBase(key)] = url;
    else if (QUICKLOOK.includes(m.productType)) fieldImages.quicklooks[quicklookBase(key)] = url;
    else if (MANIFEST.includes(m.productType)) fieldImages.manifests![manifestBase(key)] = url;
    else if (ALIGN_CATALOG.includes(m.productType)) fieldImages.alignCatalogs!.push({ name: alignCatalogName(key), url });
  }

  // Sky coverage and exposure-map grid per instrument: NIRCam's are the field
  // record's typed columns, another instrument's are in `instrument_coverage`.
  const numberOr = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v : null);
  const byComponent = ((release.counts as Record<string, unknown> | null)?.by_component ?? {}) as Record<string, Record<string, unknown> | undefined>;
  const other = (rec?.instrument_coverage ?? {}) as Record<string, FieldCoverage | null>;
  const coverage: Record<string, FieldCoverage> = {};
  const scales = new Map<string, string | null>();
  for (const instrument of instruments) {
    const frozen = numberOr(byComponent[`${instrument}/${field}`]?.area_arcmin2);
    const entry = instrument === 'nircam'
      ? { area_arcmin2: numberOr(rec?.coverage_area_arcmin2), area_deg2: numberOr(rec?.coverage_area_deg2), pixel_scale_arcsec: numberOr(rec?.expmap_pixel_scale_arcsec) }
      : { area_arcmin2: numberOr(other[instrument]?.area_arcmin2), area_deg2: numberOr(other[instrument]?.area_deg2), pixel_scale_arcsec: numberOr(other[instrument]?.pixel_scale_arcsec) };
    const arcmin2 = entry.area_arcmin2 ?? frozen;
    const deg2 = entry.area_deg2 ?? (arcmin2 !== null ? arcmin2 / 3600 : null);
    if (arcmin2 !== null || deg2 !== null) {
      coverage[instrument] = { ...(arcmin2 !== null ? { area_arcmin2: arcmin2 } : {}), ...(deg2 !== null ? { area_deg2: deg2 } : {}) };
    }
    scales.set(instrument, formatPixelScale(entry.pixel_scale_arcsec));
  }

  const expmaps: NircamExpmap[] = [];
  for (const m of expmapListings.flat()) {
    let filt: string | undefined;
    try { filt = parseKey(m.storageKey).scope.filt as string | undefined; } catch { filt = undefined; }
    const instrument = instrumentOfProductType(m.productType);
    if (filt) {
      expmaps.push({
        field, instrument, filter: filt, storage_key: m.storageKey, file_size: m.sizeBytes ?? undefined,
        pixel_scale: scales.get(instrument) ?? null,
      });
    }
  }
  expmaps.sort((a, b) =>
    imagingInstrumentRank(a.instrument) - imagingInstrumentRank(b.instrument) || compareFilters(a.filter, b.filter, a.instrument));

  // the bytes a download moves: the release's copy as delivered
  const stored = new Map(members.filter((m) => MOSAIC.includes(m.productType)).map((m) => [m.storageKey, m.sizeBytes]));
  const withSizes = images.map((img) => {
    const s = stored.get(img.file_path);
    return s != null && s !== img.file_size ? { ...img, file_size_stored: s } : img;
  });

  const text = (v: unknown) => (typeof v === 'string' && v ? v : null);
  const uniq = (values: (string | null | undefined)[]) => [...new Set(values.filter((v): v is string => typeof v === 'string'))].sort();
  // the instruments that have a mosaic in the release, else its components'
  const present = sortImagingInstruments(images.map((i) => i.instrument as string).filter(isImagingInstrument));
  const provenance = releaseProvenanceByInstrument(release.counts as Record<string, unknown> | null, field);
  const first = (present.length > 0 ? present : instruments).find((i) => i in provenance);
  const nircamArea = coverage.nircam?.area_arcmin2 ?? null;
  // a (instrument, filter) pair is one filter
  const filterPairs = new Set(images.map((i) => `${i.instrument}/${i.filter}`));
  // An epoch identical to the full mosaic is its own row on the same stored
  // file: the bytes are counted once.
  const seen = new Set<string>();
  let mosaicBytes = 0;
  for (const i of images) {
    if (seen.has(i.file_path)) continue;
    seen.add(i.file_path);
    mosaicBytes += i.file_size ?? 0;
  }
  const summary: NircamFieldSummary = {
    field,
    display_name: text(rec?.display_name) ?? field.toUpperCase(),
    center_ra: numberOr(rec?.center_ra),
    center_dec: numberOr(rec?.center_dec),
    coverage_area_arcmin2: nircamArea,
    coverage_area_deg2: coverage.nircam?.area_deg2 ?? null,
    n_filters: filterPairs.size,
    n_tiles: uniq(images.map((i) => i.tile)).length,
    n_files: images.length + expmaps.length,
    total_bytes: mosaicBytes + expmaps.reduce((n, e) => n + (e.file_size ?? 0), 0),
    last_updated: release.published_at ?? release.frozen_at,
    instruments: present.length > 0 ? present : instruments,
    coverage,
    filters: uniq(images.map((i) => i.filter)),
    tiles: uniq(images.map((i) => i.tile)),
    pixel_scales: uniq(images.map((i) => i.pixel_scale)),
    extensions: uniq(images.map((i) => i.extension)),
    epochs: uniq(images.map((i) => i.epoch ?? '')),
    cfpipe_version: first ? provenance[first].cfpipe_version : null,
    cal_version: first ? provenance[first].cal_version : null,
    crds_context: first ? provenance[first].crds_context : null,
    provenance_by_instrument: provenance,
  };

  return {
    tag, field,
    release: {
      tag, version_label: release.version_label ?? null, state: release.state, frozen_at: release.frozen_at,
      published_at: release.published_at, retired_at: release.retired_at ?? null, notes: release.notes, known_issues: release.known_issues,
    },
    summary, images: withSizes, expmaps, fieldImages, downloads,
    overlays: { footprints: rec?.footprints ?? {}, regions: rec?.regions ?? [] },
  };
}

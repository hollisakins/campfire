import 'server-only';

import type { SupabaseClient } from '@supabase/supabase-js';
import type { NircamFieldImagesResult } from '@/lib/actions/nircam';
import { archivePool, parseKey, PUBLIC_ROOT } from '@/lib/layout';
import { alignCatalogName, manifestBase, quicklookBase, thumbnailBase } from '@/lib/nircam-product-keys';
import { listReleaseInventory, listReleaseMembers, releaseDownloadUrls, type ReleaseMember } from '@/lib/server/dr-files';
import type { NircamExpmap, NircamFieldSummary, NircamImage } from '@/lib/types';

/**
 * An imaging release as the field page takes it: the same summary, product
 * rows, previews and manifests the live field page loads, read from the
 * release's own rows (its mosaic index, its field record, its file list) as
 * the viewer, signed in or not. Nothing here reads a live table. Files are
 * the release's archived copies: a public one is linked at its public
 * address, which needs no account and does not expire.
 */

export interface ReleaseFieldRow {
  tag: string;
  field?: string | null;
  version_label?: string | null;
  state: string;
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
  /** live storage key -> where the release's copy of the FITS downloads from. */
  downloads: Record<string, string>;
}

const PREVIEWS = ['nircam_layout', 'nircam_expmap_plot', 'nircam_mosaic_thumbnail', 'nircam_mosaic_quicklook', 'nircam_mosaic_manifest', 'nircam_align_catalog'];
const FITS = ['nircam_mosaic', 'nircam_expmap'];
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

export async function loadReleaseField(supabase: SupabaseClient, release: ReleaseFieldRow): Promise<ReleaseFieldPayload | null> {
  const field = release.field;
  if (!field) return null;
  const tag = release.tag;
  const component = `nircam/${field}`;

  const images: (NircamImage & { deploy_status?: string })[] = [];
  for (let from = 0; ; from += PAGE) {
    const { data, error } = await supabase
      .from('dr_nircam_images')
      .select('id, field, tile, filter, pixel_scale, extension, epoch, file_path, file_size')
      .eq('tag', tag).eq('field', field)
      .order('filter').order('tile').order('id')
      .range(from, from + PAGE - 1);
    if (error) throw new Error(`mosaic index failed: ${error.message}`);
    images.push(...((data as NircamImage[] | null) ?? []));
    if ((data?.length ?? 0) < PAGE) break;
  }

  const [members, expmapListing, fieldRow] = await Promise.all([
    listReleaseMembers(supabase, tag, { component, productTypes: [...PREVIEWS, ...FITS] }),
    listReleaseInventory(supabase, tag, { component, productTypes: ['nircam_expmap'] }),
    supabase.from('dr_fields').select('display_name, center_ra, center_dec, coverage_area_arcmin2, coverage_area_deg2, expmap_pixel_scale_arcsec')
      .eq('tag', tag).eq('name', field).maybeSingle(),
  ]);
  const byKey = new Map<string, ReleaseMember | null>(members.map((m) => [m.storageKey, m]));
  const href = await hrefs(byKey);
  const rec = fieldRow.data as Record<string, unknown> | null;

  const fieldImages: NircamFieldImagesResult = {
    layoutUrl: null, expmapPlots: {}, thumbnails: {}, quicklooks: {}, manifests: {}, alignCatalogs: [],
    downloadable: members.filter((m) => FITS.includes(m.productType)).map((m) => m.storageKey),
  };
  const downloads: Record<string, string> = {};
  for (const m of members) {
    const url = href.get(m.storageKey);
    if (!url) continue;
    const key = m.storageKey;
    if (FITS.includes(m.productType)) downloads[key] = url;
    else if (m.productType === 'nircam_layout') fieldImages.layoutUrl = url;
    else if (m.productType === 'nircam_expmap_plot') {
      let filt: string | undefined;
      try { filt = parseKey(key).scope.filt as string | undefined; } catch { filt = undefined; }
      if (filt) fieldImages.expmapPlots[filt] = url;
    } else if (m.productType === 'nircam_mosaic_thumbnail') fieldImages.thumbnails[thumbnailBase(key)] = url;
    else if (m.productType === 'nircam_mosaic_quicklook') fieldImages.quicklooks[quicklookBase(key)] = url;
    else if (m.productType === 'nircam_mosaic_manifest') fieldImages.manifests![manifestBase(key)] = url;
    else if (m.productType === 'nircam_align_catalog') fieldImages.alignCatalogs!.push({ name: alignCatalogName(key), url });
  }

  const scale = formatPixelScale(rec?.expmap_pixel_scale_arcsec);
  const expmaps: NircamExpmap[] = [];
  for (const m of expmapListing) {
    let filt: string | undefined;
    try { filt = parseKey(m.storageKey).scope.filt as string | undefined; } catch { filt = undefined; }
    if (filt) expmaps.push({ field, filter: filt, storage_key: m.storageKey, file_size: m.sizeBytes ?? undefined, pixel_scale: scale });
  }

  // the bytes a download moves: the release's copy as delivered
  const stored = new Map(members.filter((m) => m.productType === 'nircam_mosaic').map((m) => [m.storageKey, m.sizeBytes]));
  const withSizes = images.map((img) => {
    const s = stored.get(img.file_path);
    return s != null && s !== img.file_size ? { ...img, file_size_stored: s } : img;
  });

  const comp = ((release.counts as Record<string, unknown> | null)?.by_component as Record<string, unknown> | undefined)?.[component] as
    Record<string, unknown> | undefined;
  const text = (v: unknown) => (typeof v === 'string' && v ? v : null);
  const numberOr = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v : null);
  const uniq = (values: (string | null | undefined)[]) => [...new Set(values.filter((v): v is string => typeof v === 'string'))].sort();
  const area = numberOr(rec?.coverage_area_arcmin2) ?? numberOr(comp?.area_arcmin2);
  const summary: NircamFieldSummary = {
    field,
    display_name: text(rec?.display_name) ?? field.toUpperCase(),
    center_ra: numberOr(rec?.center_ra),
    center_dec: numberOr(rec?.center_dec),
    coverage_area_arcmin2: area,
    coverage_area_deg2: numberOr(rec?.coverage_area_deg2) ?? (area !== null ? area / 3600 : null),
    n_filters: uniq(images.map((i) => i.filter)).length,
    n_tiles: uniq(images.map((i) => i.tile)).length,
    n_files: images.length + expmaps.length,
    total_bytes: images.reduce((n, i) => n + (i.file_size ?? 0), 0) + expmaps.reduce((n, e) => n + (e.file_size ?? 0), 0),
    last_updated: release.published_at ?? release.frozen_at,
    filters: uniq(images.map((i) => i.filter)),
    tiles: uniq(images.map((i) => i.tile)),
    pixel_scales: uniq(images.map((i) => i.pixel_scale)),
    extensions: uniq(images.map((i) => i.extension)),
    epochs: uniq(images.map((i) => i.epoch ?? '')),
    cfpipe_version: text(comp?.cfpipe_version),
    jwst_version: text(comp?.jwst_version),
    crds_context: text(comp?.crds_context),
  };

  return {
    tag, field,
    release: {
      tag, version_label: release.version_label ?? null, state: release.state, frozen_at: release.frozen_at,
      published_at: release.published_at, retired_at: release.retired_at ?? null, notes: release.notes, known_issues: release.known_issues,
    },
    summary, images: withSizes, expmaps, fieldImages, downloads,
  };
}

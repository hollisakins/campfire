'use server';

import { getRequestIdentity } from '@/lib/auth/identity';
import { requestDrTag } from '@/lib/dr/server';
import { createClient } from '@/lib/supabase/server';
import { paginateQuery } from '@/lib/supabase/paginate';
import { generateDownloadUrls } from '@/lib/r2';
import { parseKey } from '@/lib/layout';
import { listReleaseInventory, listReleaseMembers, listReleaseMembersIn, releaseDownloadUrls, type ReleaseMember } from '@/lib/server/dr-files';
import { alignCatalogName, manifestBase, quicklookBase, thumbnailBase } from '@/lib/nircam-product-keys';
import type {
  NircamImage, NircamExpmap, NircamFieldCard, NircamFieldSummary,
} from '@/lib/types';

// Presigned-GET lifetime for <img> sources (layout / expmap plots / thumbnails).
// Raw presigned URLs go straight into <img> tags — no proxy hop, no CORS needed
// (same pattern as the admin exposure previews) — so this just needs to outlive
// a browsing session.
const IMG_PRESIGN_TTL_SECONDS = 21600;

export interface NircamImagesResult {
  images: NircamImage[];
  error?: string;
  isAuthenticated: boolean;
}

export interface NircamExpmapsResult {
  expmaps: NircamExpmap[];
  error?: string;
  isAuthenticated: boolean;
}

export interface NircamFieldsResult {
  fields: NircamFieldCard[];
  error?: string;
  isAuthenticated: boolean;
}

export interface NircamFieldSummaryResult {
  summary: NircamFieldSummary | null;
  error?: string;
  isAuthenticated: boolean;
}

export interface NircamFieldImagesResult {
  /** Presigned GET for the field's <field>_layout.png, if deployed. */
  layoutUrl: string | null;
  /** filter -> presigned GET for its dark expmap plot PNG. */
  expmapPlots: Record<string, string>;
  /** mosaic base key (thumb key minus `_thumb.png`) -> presigned GET. */
  thumbnails: Record<string, string>;
  /** mosaic base key -> presigned GET for the large popup quick-look. */
  quicklooks: Record<string, string>;
  /** mosaic base key -> presigned GET for the mosaic's manifest (what it was
   *  built from: inputs, config, software, alignment). */
  manifests?: Record<string, string>;
  /** The astrometric reference catalogs the field was aligned to. */
  alignCatalogs?: { name: string; url: string }[];
  /** Under a release (P6c-2): the live keys of the field's FITS products
   *  (mosaics, expmaps) whose archived copies the release holds — the rows
   *  the table may offer for download. Null for the live catalog (all). */
  downloadable?: string[] | null;
  error?: string;
}

/** The release's archived members of one field's products, by live key. */
async function releaseFieldMembers(
  supabase: Awaited<ReturnType<typeof createClient>>,
  tag: string,
  field: string,
  productTypes: readonly string[],
): Promise<Map<string, ReleaseMember | null>> {
  const members = await listReleaseMembers(supabase, tag, { component: `nircam/${field}`, productTypes });
  return new Map(members.map((m) => [m.storageKey, m]));
}

/**
 * Fetch NIRCam images from the database, optionally scoped to one field.
 * Requires authentication but no program-based access control.
 * Returns all matching images for client-side filtering/sorting.
 */
export async function getNircamImages(field?: string): Promise<NircamImagesResult> {
  const { user, supabase } = await getRequestIdentity();

  if (!user) {
    return {
      images: [],
      isAuthenticated: false,
    };
  }

  try {
    const { data, error } = await paginateQuery<NircamImage>(
      () => {
        // cat_nircam_images: live rows, or the release's frozen mosaics
        // while one is browsed (P6c-1)
        let q = supabase
          .from('cat_nircam_images')
          .select('*');
        if (field) q = q.eq('field', field);
        return q
          .order('field', { ascending: true })
          .order('filter', { ascending: true })
          .order('tile', { ascending: true })
          .order('id', { ascending: true });
      },
    );

    if (error) {
      console.error('Error fetching NIRCam images:', error);
      return {
        images: [],
        error: error.message,
        isAuthenticated: true,
      };
    }

    return {
      images: await attachStoredSizes(supabase, data, field),
      isAuthenticated: true,
    };
  } catch (err) {
    console.error('Unexpected error fetching NIRCam images:', err);
    return {
      images: [],
      error: 'An unexpected error occurred',
      isAuthenticated: true,
    };
  }
}

/**
 * Attach the registry's stored (gzipped) byte counts to mosaic rows.
 *
 * `nircam_images.file_size` is the logical (uncompressed) size; the bytes a
 * download actually transfers live on `storage_objects.stored_size_bytes`
 * (NULL for verbatim objects). Fails OPEN: any error (including a DB that
 * predates the column) just returns the rows without stored sizes, so the
 * page renders plain sizes rather than breaking.
 */
async function attachStoredSizes(
  supabase: Awaited<ReturnType<typeof createClient>>,
  images: NircamImage[],
  field?: string,
): Promise<NircamImage[]> {
  if (images.length === 0) return images;
  try {
    const { data, error } = await paginateQuery<{
      storage_key: string; stored_size_bytes: number | null;
    }>(
      () => {
        let q = supabase
          .from('storage_objects')
          .select('storage_key, stored_size_bytes')
          .eq('product_type', 'nircam_mosaic')
          .eq('status', 'active')
          .not('stored_size_bytes', 'is', null);
        if (field) q = q.eq('field', field);
        return q.order('storage_key');
      },
    );
    if (error || !data || data.length === 0) return images;

    const storedByKey = new Map(
      data.map((r) => [r.storage_key, r.stored_size_bytes as number]),
    );
    return images.map((img) => {
      const stored = storedByKey.get(img.file_path);
      return stored != null ? { ...img, file_size_stored: stored } : img;
    });
  } catch (err) {
    console.error('Error attaching stored sizes (continuing without):', err);
    return images;
  }
}

/**
 * Render an arcsec/pix scale in the same vocabulary the mosaic Scale column uses
 * ('30mas'), so expmap and mosaic rows read as one column: 0.5 -> '500mas'.
 * Returns null for a null/non-finite input so the cell falls back to an em-dash.
 */
function formatPixelScale(arcsec: unknown): string | null {
  if (typeof arcsec !== 'number' || !Number.isFinite(arcsec) || arcsec <= 0) return null;
  return `${Math.round(arcsec * 1000)}mas`;
}

/**
 * Fetch the per-(field, filter) exposure-coverage maps a user may see.
 *
 * Expmaps are registered in `storage_objects` (product_type `nircam_expmap`) and
 * their visibility rides the owning field deployment via RLS: a published field
 * deployment is public to everyone, drafts stay admin-only. We simply select
 * active rows and let `select_storage_objects_by_access` do the gating — no
 * bespoke access logic here, mirroring how mosaics rely on `nircam_images` RLS.
 */
export async function getNircamExpmaps(field?: string): Promise<NircamExpmapsResult> {
  const { user, supabase } = await getRequestIdentity();
  if (!user) {
    return { expmaps: [], isAuthenticated: false };
  }

  try {
    // Under a release (P6c-2) the expmaps are the release's members of the
    // field (the manifest, under RLS, is the authorization); a field is
    // required because the manifest is per component. The list includes the
    // ones a retired release gave up: they stay on record, and the table
    // offers a download only for what getNircamFieldImages reports archived.
    const dr = await requestDrTag();
    if (dr) {
      if (!field) return { expmaps: [], isAuthenticated: true };
      const members = await listReleaseInventory(supabase, dr, { component: `nircam/${field}`, productTypes: ['nircam_expmap'] });
      const { data: fieldRow } = await supabase.from('cat_fields').select('name, expmap_pixel_scale_arcsec').eq('name', field).maybeSingle();
      const scale = formatPixelScale(fieldRow?.expmap_pixel_scale_arcsec);
      const expmaps: NircamExpmap[] = [];
      for (const m of members) {
        let filt: string | undefined;
        try { filt = parseKey(m.storageKey).scope.filt as string | undefined; } catch { filt = undefined; }
        if (!filt) continue;
        expmaps.push({ field, filter: filt, storage_key: m.storageKey, file_size: m.sizeBytes ?? undefined, pixel_scale: scale });
      }
      return { expmaps, isAuthenticated: true };
    }

    const { data, error } = await paginateQuery<{
      field: string; filter: string | null; storage_key: string;
      size_bytes: number | null;
    }>(
      () => {
        let q = supabase
          .from('storage_objects')
          .select('field, filter, storage_key, size_bytes')
          .eq('product_type', 'nircam_expmap')
          .eq('status', 'active');
        if (field) q = q.eq('field', field);
        return q
          .order('field', { ascending: true })
          .order('filter', { ascending: true });
      },
    );

    if (error) {
      console.error('Error fetching NIRCam expmaps:', error);
      return { expmaps: [], error: error.message, isAuthenticated: true };
    }

    // Grid scale per field. An expmap FITS records its scale only in CDELT1/2 and
    // the registry row has no scale axis, so it comes from the `fields` registry,
    // where deploy lifts it out of <field>_layout.json. One value per field —
    // expmap builds a single shared WCS across all of a field's filters. A failure
    // here is non-fatal: the rows still render, just without a Scale.
    let scaleQuery = supabase.from('cat_fields').select('name, expmap_pixel_scale_arcsec');
    if (field) scaleQuery = scaleQuery.eq('name', field);
    const { data: fieldRows } = await scaleQuery;
    const scaleByField = new Map(
      (fieldRows || []).map((f) => [f.name as string, formatPixelScale(f.expmap_pixel_scale_arcsec)])
    );

    const expmaps: NircamExpmap[] = data
      .filter((r) => r.filter)  // per-filter product; skip any unscoped row
      .map((r) => ({
        field: r.field,
        filter: r.filter as string,
        storage_key: r.storage_key,
        file_size: r.size_bytes ?? undefined,
        pixel_scale: scaleByField.get(r.field) ?? null,
      }));

    return { expmaps, isAuthenticated: true };
  } catch (err) {
    console.error('Unexpected error fetching NIRCam expmaps:', err);
    return { expmaps: [], error: 'An unexpected error occurred', isAuthenticated: true };
  }
}

/**
 * The /nircam landing grid: one card per field the caller can see any mosaic
 * of (get_nircam_fields RPC — SECURITY INVOKER, so nircam_images RLS scopes
 * non-admins to published data). Each row's layout key is presigned into a
 * ready-to-render <img> URL here so the client never handles storage keys.
 */
export async function getNircamFields(): Promise<NircamFieldsResult> {
  const { user, supabase } = await getRequestIdentity();
  if (!user) {
    return { fields: [], isAuthenticated: false };
  }

  try {
    const { data, error } = await supabase.rpc('get_nircam_fields');
    if (error) {
      console.error('Error fetching NIRCam fields:', error);
      return { fields: [], error: error.message, isAuthenticated: true };
    }

    const rows = (data ?? []) as (Omit<NircamFieldCard, 'layout_url'> & {
      layout_key: string | null;
    })[];

    // Presign the layout plots in one dual-read batch; a failed presign just
    // leaves that card's preview null (the card renders a placeholder).
    const dr = await requestDrTag();
    let fields: NircamFieldCard[];
    if (dr) {
      // Under a release the card's layout is the release's ARCHIVED layout
      // member of that field — decided on the manifest row's state, never on
      // the RPC's layout_key (which is the live key while the member is
      // pending). No archived layout: no preview (P6c-2: never a live file).
      const layoutByField = new Map<string, ReleaseMember>();
      try {
        const members = await listReleaseMembersIn(supabase, dr, {
          components: rows.map((r) => `nircam/${r.field}`), productTypes: ['nircam_layout'],
        });
        for (const m of members) layoutByField.set(m.component.slice('nircam/'.length), m);
      } catch (err) {
        console.error('Error listing the release layouts:', err);
      }
      const byKey = new Map<string, ReleaseMember | null>([...layoutByField.values()].map((m) => [m.storageKey, m]));
      const urlByKey = await releaseDownloadUrls(byKey, IMG_PRESIGN_TTL_SECONDS);
      fields = rows.map(({ layout_key: _lk, ...r }) => {
        void _lk;
        const m = layoutByField.get(r.field);
        return { ...r, layout_url: m ? urlByKey.get(m.storageKey) ?? null : null };
      });
    } else {
      const keys = rows.map((r) => r.layout_key).filter((k): k is string => !!k);
      const urlByKey = new Map<string, string>();
      if (keys.length > 0) {
        try {
          const urls = await generateDownloadUrls(keys, IMG_PRESIGN_TTL_SECONDS);
          keys.forEach((k, i) => urlByKey.set(k, urls[i]));
        } catch (err) {
          console.error('Error presigning NIRCam layout plots:', err);
        }
      }
      fields = rows.map(({ layout_key, ...r }) => ({
        ...r,
        layout_url: layout_key ? urlByKey.get(layout_key) ?? null : null,
      }));
    }

    return { fields, isAuthenticated: true };
  } catch (err) {
    console.error('Unexpected error fetching NIRCam fields:', err);
    return { fields: [], error: 'An unexpected error occurred', isAuthenticated: true };
  }
}

/**
 * The /nircam/[field] overview (get_nircam_field_summary RPC). Returns null
 * for a field the caller can't see any mosaic of — the page treats unknown
 * and unauthorized fields identically.
 */
export async function getNircamFieldSummary(field: string): Promise<NircamFieldSummaryResult> {
  const { user, supabase } = await getRequestIdentity();
  if (!user) {
    return { summary: null, isAuthenticated: false };
  }

  try {
    const { data, error } = await supabase.rpc('get_nircam_field_summary', {
      p_field: field,
    });
    if (error) {
      console.error('Error fetching NIRCam field summary:', error);
      return { summary: null, error: error.message, isAuthenticated: true };
    }

    const row = ((data ?? []) as (Omit<NircamFieldSummary,
      'cfpipe_version' | 'jwst_version' | 'crds_context'> & { layout_key: string | null })[])[0];
    if (!row) return { summary: null, isAuthenticated: true };

    // layout_key is presigned separately by getNircamFieldImages; strip it.
    const { layout_key: _lk, ...base } = row;
    void _lk;

    // Reduction provenance from the latest published deployment (the
    // deployments log is readable by all authenticated users). Fail open —
    // a missing row just leaves the provenance rows off the overview.
    let provenance = { cfpipe_version: null as string | null,
                       jwst_version: null as string | null,
                       crds_context: null as string | null };
    // Under a release the deployments log is live-only: the freeze recorded
    // the field's reduction software on the release (counts.by_component).
    // A release frozen before that carries none, and the rows stay off.
    const drTag = await requestDrTag();
    if (drTag) {
      try {
        const { data: rel } = await supabase.from('dr_releases').select('counts').eq('tag', drTag).maybeSingle();
        const comp = ((rel?.counts as Record<string, unknown> | null)?.by_component as Record<string, unknown> | undefined)?.[`nircam/${field}`] as
          Record<string, unknown> | undefined;
        const str = (v: unknown) => (typeof v === 'string' && v ? v : null);
        if (comp) {
          provenance = {
            cfpipe_version: str(comp.cfpipe_version),
            jwst_version: str(comp.jwst_version),
            crds_context: str(comp.crds_context),
          };
        }
      } catch (err) {
        console.error('Error fetching release provenance (continuing):', err);
      }
      return { summary: { ...base, ...provenance }, isAuthenticated: true };
    }
    try {
      const { data: dep } = await supabase
        .from('deployments')
        .select('cfpipe_version, jwst_version, crds_context')
        .eq('field', field)
        .eq('status', 'published')
        .order('deployed_at', { ascending: false })
        .limit(1)
        .maybeSingle();
      if (dep) provenance = dep;
    } catch (err) {
      console.error('Error fetching deployment provenance (continuing):', err);
    }

    return { summary: { ...base, ...provenance }, isAuthenticated: true };
  } catch (err) {
    console.error('Unexpected error fetching NIRCam field summary:', err);
    return { summary: null, error: 'An unexpected error occurred', isAuthenticated: true };
  }
}

/**
 * Presigned <img> URLs for one field's plot products: the field layout PNG,
 * the per-filter dark expmap plots, and the per-mosaic thumbnails.
 *
 * The key set is derived entirely server-side from `storage_objects` under the
 * caller's RLS session (published deployments visible to all authed users,
 * drafts admin-only), so no client-supplied key is ever presigned. Raw
 * presigned GET URLs go straight into <img> tags — browsers don't apply CORS
 * to image rendering, so no proxy hop is needed (the same pattern as the
 * admin exposure previews).
 */
export async function getNircamFieldImages(field: string): Promise<NircamFieldImagesResult> {
  const empty: NircamFieldImagesResult = { layoutUrl: null, expmapPlots: {}, thumbnails: {}, quicklooks: {} };

  const { user, supabase } = await getRequestIdentity();
  if (!user) return empty;

  try {
    // Under a release (P6c-2): the field's archived members, presigned on
    // their archive keys; `downloadable` tells the table which FITS rows the
    // release holds archived.
    const dr = await requestDrTag();
    if (dr) {
      const byKey = await releaseFieldMembers(supabase, dr, field, [
        'nircam_layout', 'nircam_expmap_plot', 'nircam_mosaic_thumbnail', 'nircam_mosaic_quicklook',
        'nircam_mosaic_manifest', 'nircam_align_catalog',
        'nircam_mosaic', 'nircam_expmap',
      ]);
      const images = new Map([...byKey].filter(([, m]) => m && !['nircam_mosaic', 'nircam_expmap'].includes(m.productType)));
      const urlByKey = await releaseDownloadUrls(images, IMG_PRESIGN_TTL_SECONDS);
      const result: NircamFieldImagesResult = {
        layoutUrl: null, expmapPlots: {}, thumbnails: {}, quicklooks: {}, manifests: {}, alignCatalogs: [],
        downloadable: [...byKey.values()]
          .filter((m): m is ReleaseMember => !!m && ['nircam_mosaic', 'nircam_expmap'].includes(m.productType))
          .map((m) => m.storageKey),
      };
      for (const [key, m] of images) {
        const url = urlByKey.get(key);
        if (!url || !m) continue;
        if (m.productType === 'nircam_layout') result.layoutUrl = url;
        else if (m.productType === 'nircam_expmap_plot') {
          let filt: string | undefined;
          try { filt = parseKey(key).scope.filt as string | undefined; } catch { filt = undefined; }
          if (filt) result.expmapPlots[filt] = url;
        } else if (m.productType === 'nircam_mosaic_thumbnail') result.thumbnails[thumbnailBase(key)] = url;
        else if (m.productType === 'nircam_mosaic_quicklook') result.quicklooks[quicklookBase(key)] = url;
        else if (m.productType === 'nircam_mosaic_manifest') result.manifests![manifestBase(key)] = url;
        else if (m.productType === 'nircam_align_catalog') result.alignCatalogs!.push({ name: alignCatalogName(key), url });
      }
      return result;
    }

    const { data, error } = await paginateQuery<{
      storage_key: string; product_type: string; filter: string | null;
    }>(
      () => supabase
        .from('storage_objects')
        .select('storage_key, product_type, filter')
        .eq('field', field)
        .eq('status', 'active')
        .in('product_type', [
          'nircam_layout', 'nircam_expmap_plot', 'nircam_mosaic_thumbnail', 'nircam_mosaic_quicklook',
          'nircam_mosaic_manifest', 'nircam_align_catalog',
        ])
        .order('storage_key'),
    );

    if (error) {
      console.error('Error fetching NIRCam field images:', error);
      return { ...empty, error: error.message };
    }
    if (data.length === 0) return empty;

    const keys = data.map((r) => r.storage_key);
    const urls = await generateDownloadUrls(keys, IMG_PRESIGN_TTL_SECONDS);
    const urlByKey = new Map(keys.map((k, i) => [k, urls[i]]));

    const result: NircamFieldImagesResult = {
      layoutUrl: null, expmapPlots: {}, thumbnails: {}, quicklooks: {}, manifests: {}, alignCatalogs: [],
    };
    for (const row of data) {
      const url = urlByKey.get(row.storage_key);
      if (!url) continue;
      if (row.product_type === 'nircam_layout') {
        result.layoutUrl = url;
      } else if (row.product_type === 'nircam_expmap_plot' && row.filter) {
        result.expmapPlots[row.filter] = url;
      } else if (row.product_type === 'nircam_mosaic_thumbnail') {
        // Keyed by mosaic base — the shared contract with the table's
        // mosaicBase() lives in lib/nircam-product-keys.ts.
        result.thumbnails[thumbnailBase(row.storage_key)] = url;
      } else if (row.product_type === 'nircam_mosaic_quicklook') {
        result.quicklooks[quicklookBase(row.storage_key)] = url;
      } else if (row.product_type === 'nircam_mosaic_manifest') {
        result.manifests![manifestBase(row.storage_key)] = url;
      } else if (row.product_type === 'nircam_align_catalog') {
        result.alignCatalogs!.push({ name: alignCatalogName(row.storage_key), url });
      }
    }

    return result;
  } catch (err) {
    console.error('Unexpected error fetching NIRCam field images:', err);
    return { ...empty, error: 'An unexpected error occurred' };
  }
}

import { NextRequest, NextResponse } from 'next/server';
import { getRequestIdentity } from '@/lib/auth/identity';
import { createServiceClient } from '@/lib/supabase/service';
import {
  compositeTileThumbnail,
  TRANSPARENT_GIF,
  type MapLayerInfo,
} from '@/lib/utils/tile-compositing';
import { resolveFieldCutoutSourceResult, sourceMatchesDatasetVersion } from '@/lib/cutout/source';
import { renderDisplayCutoutPng } from '@/lib/cutout/display';
import { getAssetVersions } from '@/lib/asset-version';
import { localizeUrl } from '@/lib/host-aliases';
import { drPagesMode } from '@/lib/dr-pages';
import { cutoutStoreFor, cutoutStoreHas, snapFov, storeCutoutInBackground, storeSizeFor } from '@/lib/cutout/store';
import { catalogIsPublic, publicProgramSlugs } from '@/lib/server/public-programs';

// Tile decode + reprojection + PNG encode can exceed a short function budget
// for a 600 px render on a cold instance (#497).
export const maxDuration = 60;

// Program-scoped, cookie-authenticated bytes: the browser may keep them for a
// week (the URL carries the field's asset version, so a re-deploy changes it),
// but they must never enter Vercel's shared edge cache, which serves `public`
// responses to anyone asking for the same URL — cookie or not (#497).
const PRIVATE_LONG = 'private, max-age=604800, stale-while-revalidate=86400';
// A store hit is a 302 the browser may keep for a day (not a week): the
// bucket's lifecycle rule can expire a stored cutout, and a cached redirect
// must not point at a gone object for longer than that. The next miss simply
// re-renders and re-stores (#509).
const STORE_REDIRECT_CACHE = 'private, max-age=86400';

type Kind = 'object' | 'target';

/**
 * GET /api/tile-thumbnail?object_name=<name>|target_name=<name>&size=<px>&fov=<arcsec>[&v=<asset version>]
 *
 * Thumbnail PNG centered on the object — a clean RGB (or single-band) cutout
 * without shutter overlays. Fields with a deployed FitsGL pyramid render
 * North-up from the FITS tiles (epic #337, Phase 5); others keep the legacy
 * PNG-tile compositing until it is retired per-field.
 *
 * The parameter says which catalog the name is from (objects.object_name or
 * targets.target_name). Object and target names live in different tables and
 * are not guaranteed disjoint, so probing one then the other can silently
 * render the wrong patch of sky; callers state it. The old form
 * `target_id=<name>&kind=object|target` is still accepted, and a request
 * without `kind` keeps the historical targets-then-objects probe.
 * `v` is an opaque cache-key token (lib/asset-version.ts) and is not read.
 *
 * Content-addressed store (perf T2-D3, #509): after the access check, a
 * cutout already rendered for the same (field, imaging version, size, fov,
 * ra, dec) answers with a 302 to its CDN url; otherwise it is rendered, sent,
 * and written to the store after the response. `size` is rounded up to the
 * store's ladder (64 / 300 / 600) so the list, bucket and object page share
 * renders; the `<img>` scales down.
 */
/** `field`, `ra`, `dec` of a position request, or null when they are not all valid. */
function positionOf(params: URLSearchParams): { field: string; ra: number; dec: number } | null {
  const field = params.get('field');
  const ra = Number(params.get('ra'));
  const dec = Number(params.get('dec'));
  if (!field || !/^[a-z0-9_-]{1,40}$/i.test(field) || params.get('ra') === null || params.get('dec') === null) return null;
  if (!Number.isFinite(ra) || ra < 0 || ra > 360 || !Number.isFinite(dec) || dec < -90 || dec > 90) return null;
  return { field, ra, dec };
}

/** Half a store-key step (1e-7 deg): the same patch of sky as the key names. */
const SAME_POSITION_DEG = 5e-7;

/** Whether a public, active catalog object of the field sits at the position (read with the service client, so the public rule is spelled here). */
async function publicObjectAt(
  supabase: ReturnType<typeof createServiceClient>,
  at: { field: string; ra: number; dec: number },
): Promise<boolean> {
  const { data, error } = await supabase
    .from('objects')
    .select('object_id')
    .eq('field', at.field)
    .eq('is_public', true)
    .eq('is_active', true)
    .gte('ra', at.ra - SAME_POSITION_DEG)
    .lte('ra', at.ra + SAME_POSITION_DEG)
    .gte('dec', at.dec - SAME_POSITION_DEG)
    .lte('dec', at.dec + SAME_POSITION_DEG)
    .limit(1);
  return !error && (data?.length ?? 0) > 0;
}

export async function GET(request: NextRequest) {
  const params = request.nextUrl.searchParams;
  const objectNameParam = params.get('object_name');
  const targetNameParam = params.get('target_name');
  // `target_id` (with `kind`) is the old spelling of the name parameter
  const targetName = objectNameParam || targetNameParam || params.get('target_id');

  // A cutout at a position (`field`, `ra`, `dec`): what a release or
  // snapshot page asks for. It names no catalog row, and only a field's
  // public imagery is rendered this way, so it needs no account once the
  // release pages are public (NEXT_PUBLIC_DR_PAGES); until then, as for any
  // other cutout, the visitor signs in.
  const at = targetName ? null : positionOf(params);
  const identity = await getRequestIdentity();
  if (!identity.user && (!at || drPagesMode() !== 'public')) {
    return new Response(TRANSPARENT_GIF, {
      status: 401,
      headers: { 'Content-Type': 'image/gif' },
    });
  }
  const supabase = at ? createServiceClient() : identity.supabase;

  if (!targetName && !at) {
    return new Response(TRANSPARENT_GIF, {
      status: 400,
      headers: { 'Content-Type': 'image/gif' },
    });
  }

  const kindParam = objectNameParam ? 'object' : targetNameParam ? 'target' : params.get('kind');
  if (kindParam !== null && kindParam !== 'object' && kindParam !== 'target') {
    return new Response(TRANSPARENT_GIF, {
      status: 400,
      headers: { 'Content-Type': 'image/gif' },
    });
  }
  const kind = kindParam as Kind | null;

  const size = Math.min(600, Math.max(16, parseInt(params.get('size') || '96', 10)));
  // Snapped to the store's 0.1" grid so the key space stays bounded (#509);
  // the difference is invisible at thumbnail sizes.
  const fov = snapFov(Math.min(30, Math.max(1, parseFloat(params.get('fov') || '5'))));

  try {
    // Look up coordinates in the table the caller named (legacy: targets, then objects)
    let obj: { ra: number; dec: number; field: string; programs: string[] } | null = at ? { ...at, programs: [] } : null;

    if (!obj && targetName && kind !== 'object') {
      const { data: target } = await supabase
        .from('targets')
        .select('ra, dec, field, program_slug')
        .eq('target_name', targetName)
        .maybeSingle();
      if (target) obj = { ra: target.ra, dec: target.dec, field: target.field, programs: [target.program_slug] };
    }
    if (!obj && targetName && kind !== 'target') {
      const { data: object } = await supabase
        .from('objects')
        .select('ra, dec, field, programs')
        .eq('object_name', targetName)
        .maybeSingle();
      if (object) obj = { ra: object.ra, dec: object.dec, field: object.field, programs: object.programs ?? [] };
    }

    if (!obj) {
      return new Response(TRANSPARENT_GIF, {
        status: 404,
        headers: { 'Content-Type': 'image/gif' },
      });
    }

    // FitsGL path: render from the field's FITS pyramid when one is deployed
    // (RLS scopes draft-backed datasets to admins). Falls through to the
    // legacy PNG tiles on any render failure while both stacks coexist.
    const [{ source: fitsglSrc, failed: fitsglUnresolved, withheld }, versions, publicSlugs] = await Promise.all([
      resolveFieldCutoutSourceResult(supabase, obj.field, at ? { requirePublic: true } : {}),
      getAssetVersions(),
      publicProgramSlugs(),
    ]);

    // A position shows public imagery only. A field whose pyramid is held
    // back (it is backed by unpublished mosaics) has no cutout here: the
    // legacy tiles below are not a stand-in for it.
    if (at && withheld) {
      return new Response(TRANSPARENT_GIF, { status: 404, headers: { 'Content-Type': 'image/gif' } });
    }

    // Store lookup: only renders from public imagery OF A PUBLIC TARGET are
    // stored or served from the store. A draft-backed dataset stays a
    // private, uncached render for the admin who can see it; so does any
    // target of a private program — the stored object sits at an unsigned
    // public url keyed by its coordinates, which must not outlive the
    // caller's authorization (#509).
    const storeSize = storeSizeFor(size);
    const publicImagery = fitsglSrc ? fitsglSrc.isPublic : true;
    // a position is no one's target: the image shows only what the public map shows
    const publicTarget = at ? true : catalogIsPublic(obj.programs, publicSlugs);
    const fieldVersion = versions.byField[obj.field];
    const sourceMatchesVersion = sourceMatchesDatasetVersion(
      fitsglSrc, versions.fitsglDatasetVersions[obj.field],
    );
    const store = publicImagery && publicTarget && fieldVersion
      ? cutoutStoreFor({ field: obj.field, version: fieldVersion, size: storeSize, fov, ra: obj.ra, dec: obj.dec })
      : null;
    if (store && (await cutoutStoreHas(store.key))) {
      return NextResponse.redirect(localizeUrl(store.url, request.headers.get('host')), { status: 302, headers: { 'Cache-Control': STORE_REDIRECT_CACHE } });
    }
    // A position needs no account, so its render is stored only where a
    // public catalog object sits: otherwise anyone could fill the store with
    // one object per made-up coordinate. The key space stays the catalog's
    // (#509); any other position is rendered and not kept.
    const keep = store !== null && (!at || (await publicObjectAt(supabase, at)));

    // Only round the render up to the store's ladder when the store is in
    // play; otherwise the request renders at exactly the size it asked for.
    const outputSize = store ? storeSize : size;
    // A legacy composite rendered because the FitsGL source could not be
    // resolved or its render *failed* must not be stored under the key a
    // FitsGL render will later want (a transient failure would pin the
    // lower-quality image until the field re-deploys).
    let fitsglFailed = fitsglUnresolved;

    if (fitsglSrc) {
      try {
        const png = await renderDisplayCutoutPng(fitsglSrc, {
          ra: obj.ra,
          dec: obj.dec,
          fovArcsec: fov,
          outputSize,
        });
        if (store && keep && sourceMatchesVersion) storeCutoutInBackground(store.key, png);
        return new Response(new Uint8Array(png), {
          status: 200,
          headers: {
            'Content-Type': 'image/png',
            // A draft-backed render only an admin's RLS could see must not
            // even sit in that admin's browser cache under this URL.
            'Cache-Control': fitsglSrc.isPublic ? PRIVATE_LONG : 'private, no-store',
          },
        });
      } catch (err) {
        console.error('FitsGL thumbnail render failed; falling back to PNG tiles:', err);
        fitsglFailed = true;
      }
    }

    // Get RGB map layer for this field
    const { data: layers, error: layerErr } = await supabase
      .from('map_layers')
      .select('tile_base_url, min_zoom, max_zoom, tile_size, wcs_params, tile_version, is_default, filter')
      .eq('field', obj.field)
      .order('filter');

    if (layerErr || !layers || layers.length === 0) {
      return new Response(TRANSPARENT_GIF, {
        status: 404,
        headers: { 'Content-Type': 'image/gif' },
      });
    }

    const layer: MapLayerInfo = (
      layers.find(l => l.filter === 'rgb')
      || layers.find(l => l.is_default)
      || layers[0]
    ) as unknown as MapLayerInfo;

    // Composite the thumbnail
    const png = await compositeTileThumbnail({
      ra: obj.ra,
      dec: obj.dec,
      layer,
      outputSize,
      fovArcsec: fov,
    });
    if (store && keep && !fitsglFailed) storeCutoutInBackground(store.key, png);

    return new Response(new Uint8Array(png), {
      status: 200,
      headers: {
        'Content-Type': 'image/png',
        'Cache-Control': PRIVATE_LONG,
      },
    });
  } catch (error) {
    console.error('Error generating tile thumbnail:', error);
    return new Response(TRANSPARENT_GIF, {
      status: 500,
      headers: { 'Content-Type': 'image/gif' },
    });
  }
}

import { NextRequest, NextResponse } from 'next/server';
import { bandFilterRpcParams, distanceReference, getAccessiblePrograms, invalidLineParam, isAdminUser, isMeasurementSort, lineFilterRpcParams, measurementColumnsRpcParams, parseCSV, parseTreeParam, resolveListIds, treeRejection } from '@/lib/api-helpers';
import { apiFilterTree } from '@/lib/catalog-query/api-params';
import { createServiceClient } from '@/lib/supabase/server';
import type { Database, Json } from '@/lib/supabase/database.types';
import { authenticateApiRequest, refuseNonInternal } from '@/lib/api-auth';
import { upgradeSortColumn, upgradeTree } from '@/lib/column-aliases';
import { rejectReleaseParam } from '@/lib/server/bearer-release';
import {
  cursorFingerprint,
  cursorRpcParams,
  decodeCursor,
  deprecationHeaders,
  encodeNextCursor,
  parseIncludeCount,
  SPECTRA_CURSOR_SCOPE,
  type CursorPayload,
  type ListPagination,
} from '@/lib/api-cursor';

/**
 * GET /api/v1/spectra/list
 *
 * Flat list of spectra (one row per spectrum) with filters. Separate from
 * /api/v1/spectra (the signed-URL download endpoint) to avoid a collision
 * on the base path.
 *
 * Pagination: keyset via `cursor=` / `pagination.next_cursor`, `offset=`
 * deprecated — same contract as /api/v1/objects (perf T2-F, #511).
 */
export async function GET(request: NextRequest) {
  // Live-only by contract: a `dr` parameter is refused, not ignored.
  const dr400 = rejectReleaseParam(request.nextUrl.searchParams);
  if (dr400) return dr400;
  const refused = await refuseNonInternal(request);
  if (refused) return refused;
  const principal = await authenticateApiRequest(request);
  const userId = principal?.userId ?? null;

  if (!userId) {
    return NextResponse.json({ error: 'Invalid or missing API key' }, { status: 401 });
  }

  try {
    const accessibleProgramSlugs = await getAccessiblePrograms(userId);

    if (accessibleProgramSlugs.length === 0) {
      return NextResponse.json({
        data: [],
        pagination: { total: 0, limit: 0, offset: 0, has_more: false, next_cursor: null },
      });
    }

    const searchParams = request.nextUrl.searchParams;
    const supabase = createServiceClient();

    // Unpublished (draft/revoked) spectra are admin-only and gated behind an
    // explicit opt-in: admins must pass include_unpublished=true to see drafts.
    // Fail-closed for everyone else (no-op in B1 since all data is published).
    const includeUnpublished =
      searchParams.get('include_unpublished') === 'true' && (await isAdminUser(userId));

    const programsParam = parseCSV(searchParams.get('programs'));
    const filterPrograms = programsParam
      ? programsParam.filter(p => accessibleProgramSlugs.includes(p))
      : null;

    // Pagination (limit 1..10000 so limit=0 can't produce NaN pages and a
    // single request can't ask for an unbounded page). `cursor` and a
    // non-zero `offset` are mutually exclusive.
    const limit = parseInt(searchParams.get('limit') || '1000', 10);
    const rawOffset = searchParams.get('offset');
    const offset = rawOffset === null ? 0 : parseInt(rawOffset, 10);
    if (!Number.isFinite(limit) || limit < 1 || limit > 10000 || !Number.isFinite(offset) || offset < 0) {
      return NextResponse.json(
        { error: 'Invalid pagination: limit must be 1-10000 and offset must be >= 0' },
        { status: 400 }
      );
    }
    const rawCursor = searchParams.get('cursor');
    if (rawCursor && offset > 0) {
      return NextResponse.json(
        { error: 'Invalid pagination: pass either cursor or offset, not both' },
        { status: 400 }
      );
    }
    const fingerprint = cursorFingerprint(searchParams, SPECTRA_CURSOR_SCOPE);
    let cursor: CursorPayload | null = null;
    if (rawCursor) {
      const decoded = decodeCursor(rawCursor, fingerprint, SPECTRA_CURSOR_SCOPE);
      if (!decoded.ok) {
        return NextResponse.json({ error: decoded.error }, { status: 400 });
      }
      cursor = decoded.cursor;
    }
    const includeCount = parseIncludeCount(searchParams, cursor !== null);
    const page = Math.floor(offset / limit) + 1;

    // An old sort name (`target_id` / `spectrum_id`, the name sorts before the
    // rename) reads as the new one.
    const validSortColumns = [
      'target_name', 'spectrum_name', 'field', 'observation', 'program_slug', 'ra', 'dec',
      'redshift', 'redshift_quality', 'redshift_auto', 'signal_to_noise',
      'exposure_time', 'grating', 'distance', 'line_snr', 'band_mag', 'band_snr',
    ];
    const sortColumn = upgradeSortColumn(searchParams.get('sort') || 'spectrum_name');
    const sortDirection = searchParams.get('sort_dir') || 'asc';
    const finalSortColumn = validSortColumns.includes(sortColumn) || isMeasurementSort(sortColumn) ? sortColumn : 'spectrum_name';

    const lineError = invalidLineParam(searchParams);
    if (lineError) {
      return NextResponse.json({ error: lineError }, { status: 400 });
    }

    // One selection path (lib/server/catalog-query.ts): the filter parameters
    // as tree nodes rooted at spectra, ANDed with `q=` (Catalog Read Model
    // phase 3). Sort, paging, `search` and the `line` / `band` display
    // columns apply on top.
    const q = parseTreeParam(searchParams);
    if (q.error) {
      return NextResponse.json({ error: q.error }, { status: 400 });
    }
    // Old column names in `q` (spectra.id, spectra.spectrum_id / target_id
    // as names) read as the new ones.
    const qTree = q.tree ? (upgradeTree(q.tree, 'spectra') as Record<string, unknown>) : null;
    const tree = apiFilterTree(searchParams, 'spectra', qTree, {
      programs: filterPrograms,
      listIds: await resolveListIds(supabase, parseCSV(searchParams.get('lists')), userId),
    });
    if (tree.error) {
      return NextResponse.json({ error: tree.error }, { status: 400 });
    }

    const common = {
      p_program_slugs: accessibleProgramSlugs,
      p_include_unpublished: includeUnpublished,
      p_search: searchParams.get('search') || null,
      p_sort_column: finalSortColumn,
      p_sort_direction: sortDirection,
      p_page: page,
      p_page_size: limit,
      p_include_thumbnails: false,
      p_include_count: includeCount,
      ...cursorRpcParams(cursor),
      ...lineFilterRpcParams(searchParams),
      ...bandFilterRpcParams(searchParams),
      ...measurementColumnsRpcParams(searchParams),
    } as Database['public']['Functions']['get_filtered_spectra_paginated']['Args'];
    const reference = distanceReference(searchParams);
    const { data, error } = tree.tree
      ? await supabase.rpc('catalog_query_spectra', {
          p_tree: tree.tree as Json,
          ...common,
          ...reference,
          // the tree runs on the service-role client: the key's user is the
          // explicit scope for lists (programs + publication go as above)
          p_viewer_id: userId,
        })
      : await supabase.rpc('get_filtered_spectra_paginated', common);
    const rejected = treeRejection(error);
    if (rejected) {
      return NextResponse.json({ error: rejected }, { status: 400 });
    }

    if (error) {
      console.error('Error fetching spectra:', error);
      return NextResponse.json(
        { error: 'Failed to fetch spectra', details: error.message },
        { status: 500 }
      );
    }

    const result = data?.[0] || { targets: [], total_count: 0, has_more: false };

    // The RPC returns one row per spectrum wrapped in a target-shaped object;
    // the Python client wants a flat spectra list, so hoist the single
    // spectrum entry up to the top level. The wrapper's own key (`target_id`,
    // the target's integer key) is left out: a spectra row has none, and the
    // flat row never carried the target's key (the spectrum's `id` used to
    // overwrite it).
    type RpcRow = Record<string, unknown> & { spectra?: unknown[] };
    const flat = ((result.targets || []) as RpcRow[]).map((row: RpcRow) => {
      const spectra = Array.isArray(row.spectra) ? row.spectra : [];
      const spec = (spectra[0] as Record<string, unknown> | undefined) ?? {};
      const { spectra: _drop, target_id: _targetKey, ...parent } = row;
      void _drop;
      void _targetKey;
      return { ...parent, ...spec };
    });

    // total is -1 when the count was skipped (cursor pages by default).
    const rawTotal = Number(result.total_count);
    const pagination: ListPagination = {
      total: includeCount && Number.isFinite(rawTotal) ? rawTotal : -1,
      limit,
      has_more: Boolean(result.has_more),
      next_cursor: encodeNextCursor(result, fingerprint),
    };
    const headers: Record<string, string> = {};
    if (!cursor) {
      pagination.offset = offset;
      if (rawOffset !== null) {
        Object.assign(headers, deprecationHeaders(new URL('/docs/api/rest#pagination', request.nextUrl.origin).toString()));
      }
    }

    return NextResponse.json({ data: flat, pagination }, { headers });
  } catch (error) {
    console.error('Error in API /v1/spectra/list:', error);
    return NextResponse.json({ error: 'Internal server error' }, { status: 500 });
  }
}

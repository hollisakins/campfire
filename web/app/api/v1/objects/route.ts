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
  OBJECTS_CURSOR_SCOPE,
  type CursorPayload,
  type ListPagination,
} from '@/lib/api-cursor';

/**
 * GET /api/v1/objects
 *
 * Query objects (cross-program grouped sky positions) with filters for the
 * Python API. Objects carry inspection state and embed their member spectra.
 *
 * Query parameters mirror /api/v1/targets's vocabulary where it still makes
 * sense. `spectral_features` is gone (Phase E). `do_not_use=true` selects
 * the objects with a spectrum marked do not use, `false` those with one that is not.
 *
 * Pagination (perf T2-F, #511, decision D-F): keyset. Each response carries
 * `pagination.next_cursor` (null on the last page); pass it back as
 * `cursor=` with the same filters and sort to get the next page at a cost
 * that does not grow with depth. `count=false` skips the total (it is skipped
 * by default on cursor pages; `total` is then -1). `offset=` is still
 * honoured for one client release and answered with a `Deprecation` header.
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

    // Objects with no published spectrum are admin-only, gated behind an
    // explicit opt-in (include_unpublished=true). Fail-closed otherwise
    // (no-op in B1 since every object has a published spectrum).
    const includeUnpublished =
      searchParams.get('include_unpublished') === 'true' && (await isAdminUser(userId));

    // Programs filter (intersect with accessible)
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
    const fingerprint = cursorFingerprint(searchParams, OBJECTS_CURSOR_SCOPE);
    let cursor: CursorPayload | null = null;
    if (rawCursor) {
      const decoded = decodeCursor(rawCursor, fingerprint, OBJECTS_CURSOR_SCOPE);
      if (!decoded.ok) {
        return NextResponse.json({ error: decoded.error }, { status: 400 });
      }
      cursor = decoded.cursor;
    }
    const includeCount = parseIncludeCount(searchParams, cursor !== null);
    const page = Math.floor(offset / limit) + 1;

    // Sort. An old sort name (`object_id`, the name sort before the rename)
    // reads as the new one.
    const validSortColumns = [
      'object_name', 'ra', 'dec', 'redshift', 'redshift_quality', 'field',
      'n_targets', 'n_spectra', 'max_snr', 'max_exposure_time', 'photo_z', 'distance',
      'line_snr', 'band_mag', 'band_snr',
    ];
    const sortColumn = upgradeSortColumn(searchParams.get('sort') || 'object_name');
    const sortDirection = searchParams.get('sort_dir') || 'asc';
    const finalSortColumn = validSortColumns.includes(sortColumn) || isMeasurementSort(sortColumn) ? sortColumn : 'object_name';

    const lineError = invalidLineParam(searchParams);
    if (lineError) {
      return NextResponse.json({ error: lineError }, { status: 400 });
    }

    // One selection path (lib/server/catalog-query.ts): the filter parameters
    // as tree nodes, ANDed with `q=` (a predicate tree, Catalog Read Model
    // phase 3). Sort, paging, `search` and the `line` / `band` display columns
    // apply on top.
    const q = parseTreeParam(searchParams);
    if (q.error) {
      return NextResponse.json({ error: q.error }, { status: 400 });
    }
    // Old column names in `q` (objects.id, objects.object_id as the name)
    // read as the new ones.
    const qTree = q.tree ? (upgradeTree(q.tree, 'objects') as Record<string, unknown>) : null;
    const tree = apiFilterTree(searchParams, 'objects', qTree, {
      programs: filterPrograms,
      listIds: await resolveListIds(supabase, parseCSV(searchParams.get('lists')), userId),
    });
    if (tree.error) {
      return NextResponse.json({ error: tree.error }, { status: 400 });
    }

    // p_viewer_id scopes each object's `lists` to what this key's user may
    // see: the service-role client bypasses the RLS that does so in the portal.
    const common = {
      p_program_slugs: accessibleProgramSlugs,
      p_include_unpublished: includeUnpublished,
      p_search: searchParams.get('search') || null,
      p_sort_column: finalSortColumn,
      p_sort_direction: sortDirection,
      p_page: page,
      p_page_size: limit,
      p_include_count: includeCount,
      p_viewer_id: userId,
      ...cursorRpcParams(cursor),
      ...lineFilterRpcParams(searchParams),
      ...bandFilterRpcParams(searchParams),
      ...measurementColumnsRpcParams(searchParams),
    } as Database['public']['Functions']['get_filtered_objects_paginated']['Args'];
    const reference = distanceReference(searchParams);
    const { data, error } = tree.tree
      ? await supabase.rpc('catalog_query_objects', { p_tree: tree.tree as Json, ...common, ...reference })
      : await supabase.rpc('get_filtered_objects_paginated', common);

    const rejected = treeRejection(error);
    if (rejected) {
      return NextResponse.json({ error: rejected }, { status: 400 });
    }

    if (error) {
      console.error('Error fetching objects:', error);
      return NextResponse.json(
        { error: 'Failed to fetch objects', details: error.message },
        { status: 500 }
      );
    }

    const result = data?.[0] || { targets: [], total_count: 0, has_more: false };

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
      // Legacy response shape for offset callers (offset: 0 on a plain first
      // page). The deprecation notice goes only to callers that actually
      // sent offset=.
      pagination.offset = offset;
      if (rawOffset !== null) {
        Object.assign(headers, deprecationHeaders(new URL('/docs/api/rest#pagination', request.nextUrl.origin).toString()));
      }
    }

    const objects: Record<string, unknown>[] = (result.targets || []) as Record<string, unknown>[];
    return NextResponse.json(
      { data: objects, pagination },
      { headers },
    );
  } catch (error) {
    console.error('Error in API /v1/objects:', error);
    return NextResponse.json({ error: 'Internal server error' }, { status: 500 });
  }
}

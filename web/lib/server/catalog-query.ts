import 'server-only';
import type { SupabaseClient } from '@supabase/supabase-js';
import type { Database, Json } from "@/lib/supabase/database.types";
import type { FilterOptions } from '@/lib/actions/filter-params';
import { selectionNodes } from '@/lib/catalog-query/legacy';
import { selectionParams, type SelectionParams } from '@/lib/catalog-query/selection';
import { treeOf, type TreeRoot } from '@/lib/catalog-query/tree';

type Tree = NonNullable<ReturnType<typeof treeOf>>;

/**
 * The one selection path of the portal: every consumer of the filter state
 * (the table, the inspection queue, the map, the CSV exports, the prev/next
 * navigation) selects its rows with the predicate tree of the whole state,
 * pills and free conditions alike, so they cannot disagree on which rows a
 * filter selects. The list pages hand the tree to `catalog_query_objects` /
 * `_spectra` (one round trip); the others evaluate it once here
 * (`catalog_match_ids`) and pass the ids to their RPC's `p_object_ids` /
 * `p_spectrum_ids`.
 *
 * Besides the ids, a consumer sends only what the tree does not express:
 * the access scope, the free-text and comment searches and the display
 * knobs (lib/catalog-query/selection.ts). It never sends a filter
 * parameter (`p_fields`, `p_gratings`, ...).
 */

/** The RPC-side tree for a filter state, or null when nothing selects. */
export function filterTree(filters: Partial<FilterOptions> | undefined, root: TreeRoot): Tree | null {
  return treeOf(selectionNodes(filters, root));
}

/** A tree the database refused (SQLSTATE 22023) as the message to show, else null. */
export function treeRejection(error: { code?: string; message?: string } | null | undefined): string | null {
  return error && error.code === '22023' && error.message ? error.message.replace(/^catalog_query: /, '') : null;
}

/**
 * The ids of the `root` rows the filter state selects, evaluated under the
 * caller's session (RLS) with the explicit scope the RPC also takes. A state
 * with nothing to select on (a column toggle alone) is unrestricted: null ids.
 */
export async function matchFilterIds(
  supabase: SupabaseClient<Database>,
  root: TreeRoot,
  filters: Partial<FilterOptions> | undefined,
  programSlugs: string[],
  viewerId: string | null,
): Promise<{ ids: number[] | null; error?: string }> {
  const tree = filterTree(filters, root);
  if (!tree) return { ids: null };
  const { data, error } = await supabase.rpc('catalog_match_ids', {
    p_root: root,
    p_tree: tree as unknown as Json,
    p_program_slugs: programSlugs,
    p_include_unpublished: false,
    // NULL is the SQL default (anonymous); the generated Args type omits null.
    p_viewer_id: viewerId as string,
  });
  if (error) {
    return { ids: [], error: treeRejection(error) ?? error.message };
  }
  return { ids: Array.isArray(data) ? (data as number[]) : [] };
}

/**
 * What a consumer outside the list pages selects with: the ids its RPC's
 * `p_object_ids` / `p_spectrum_ids` takes (null: unrestricted) and the
 * scope and searches (`selectionParams`). The consumer adds the display
 * knobs it needs: all of them where it shows the columns (`displayParams`),
 * those its order reads where it does not (`sortParams`).
 */
export async function resolveSelection(
  supabase: SupabaseClient<Database>,
  root: TreeRoot,
  filters: Partial<FilterOptions> | undefined,
  programSlugs: string[],
  userId: string | null,
): Promise<{ ids: number[] | null; params: SelectionParams; error?: string }> {
  const matched = await matchFilterIds(supabase, root, filters, programSlugs, userId);
  return {
    ids: matched.ids,
    params: selectionParams(filters, programSlugs, userId),
    ...(matched.error ? { error: matched.error } : {}),
  };
}

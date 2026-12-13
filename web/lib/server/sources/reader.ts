import 'server-only';

import type { SupabaseClient } from '@supabase/supabase-js';
import type { Database, Json } from "@/lib/supabase/database.types";
import { getRequestPrincipal } from '@/lib/auth/identity';
import { drPagesAccess, drPagesMode } from '@/lib/dr-pages';
import { createClient } from '@/lib/supabase/server';
import { releaseDataReadable } from '@/lib/server/release-data';
import type { TreeNode } from '@/lib/catalog-query/tree';

/**
 * A release or snapshot as its own schema, read through the two query
 * functions and nothing else (supabase/AGENTS.md, "Release schemas"):
 *
 *   release   `release_query` / `release_summary`, as the viewer's client or
 *             the anonymous one: a release is the same for everyone (signed
 *             out only while its data is served signed out);
 *   snapshot  `snapshot_query` / `snapshot_summary`, as the signed-in viewer:
 *             the snapshot's row rules decide which programs they read.
 *
 * Nothing in lib/server/sources reads a live catalog table: a test walks the
 * imports of the routes built on this (sources.isolation.test.ts).
 */

export type Row = Record<string, unknown>;

export interface QueryOptions {
  tree?: TreeNode | null;
  sort?: string | null;
  direction?: 'asc' | 'desc';
  limit?: number;
  offset?: number;
  count?: boolean;
}

export interface QueryResult<T = Row> {
  rows: T[];
  total: number | null;
}

/** What `release_summary` / `snapshot_summary` return. */
export interface SourceSummary {
  programs: (Row & { slug: string })[];
  observations: (Row & { observation: string; program_slug: string })[];
  fields: string[];
  gratings: string[];
  totals: Record<string, number | string | null>;
}

export interface SchemaReader {
  kind: 'release' | 'snapshot';
  tag: string;
  /** One page of a table. A refusal of the tree or sort (22023) throws a QueryRejection. */
  query<T = Row>(table: string, options?: QueryOptions): Promise<QueryResult<T>>;
  /** Every row a tree selects, up to `max` (default 5000). */
  all<T = Row>(table: string, tree: TreeNode | null, max?: number): Promise<T[]>;
  summary(): Promise<SourceSummary>;
  /** Where the row named `name` stands in the filtered, sorted table, and its neighbours; null when the tree does not select it. */
  neighbors(table: string, options: { tree?: TreeNode | null; sort?: string | null; direction?: 'asc' | 'desc'; nameCol: string; name: string }): Promise<Neighbors | null>;
}

export interface Neighbors {
  prev: string | null;
  next: string | null;
  index: number;
  total: number;
}

/** The database refused the query (an unknown column, a bad value): a 400. */
export class QueryRejection extends Error {}

/** The tag is not a release this viewer can read through this source: a 404. */
export class SourceNotFound extends Error {}

const PAGE = 1000;

function reader(supabase: SupabaseClient<Database>, kind: 'release' | 'snapshot', tag: string): SchemaReader {
  const queryFn = kind === 'release' ? 'release_query' : 'snapshot_query';
  const summaryFn = kind === 'release' ? 'release_summary' : 'snapshot_summary';
  const neighborsFn = kind === 'release' ? 'release_neighbors' : 'snapshot_neighbors';
  let summary: Promise<SourceSummary> | null = null;

  async function query<T = Row>(table: string, options: QueryOptions = {}): Promise<QueryResult<T>> {
    const { data, error } = await supabase.rpc(queryFn, {
      p_tag: tag,
      p_table: table,
      // NULL is the SQL default; the generated Args types omit null.
      p_tree: (options.tree ?? null) as Json,
      p_sort: (options.sort ?? null) as string,
      p_direction: options.direction ?? 'asc',
      p_limit: options.limit ?? 50,
      p_after: null,
      p_count: options.count ?? false,
      p_offset: options.offset ?? 0,
    });
    if (error) {
      if (error.code === '22023') throw new QueryRejection(error.message.replace(/^(release_query|catalog_query): /, ''));
      throw new Error(`${queryFn} failed: ${error.message}`);
    }
    if (data === null) throw new SourceNotFound(tag);
    const body = data as { rows: T[]; total: number | null };
    return { rows: body.rows ?? [], total: body.total ?? null };
  }

  return {
    kind,
    tag,
    query,
    async all<T = Row>(table: string, tree: TreeNode | null, max = 5000): Promise<T[]> {
      const out: T[] = [];
      for (let offset = 0; offset < max; offset += PAGE) {
        const { rows } = await query<T>(table, { tree, limit: Math.min(PAGE, max - offset), offset });
        out.push(...rows);
        if (rows.length < PAGE) break;
      }
      return out;
    },
    async neighbors(table, options) {
      const { data, error } = await supabase.rpc(neighborsFn, {
        p_tag: tag, p_table: table, p_tree: (options.tree ?? null) as Json, p_sort: (options.sort ?? null) as string,
        p_direction: options.direction ?? 'asc', p_name_col: options.nameCol, p_name: options.name,
      });
      if (error) {
        if (error.code === '22023') throw new QueryRejection(error.message.replace(/^(release_query|catalog_query): /, ''));
        throw new Error(`${neighborsFn} failed: ${error.message}`);
      }
      return (data as Neighbors | null) ?? null;
    },
    summary() {
      summary ??= (async () => {
        const { data, error } = await supabase.rpc(summaryFn, { p_tag: tag });
        if (error) throw new Error(`${summaryFn} failed: ${error.message}`);
        if (data === null) throw new SourceNotFound(tag);
        const s = data as Partial<SourceSummary>;
        return {
          programs: s.programs ?? [], observations: s.observations ?? [], fields: s.fields ?? [],
          gratings: s.gratings ?? [], totals: s.totals ?? {},
        };
      })();
      return summary;
    },
  };
}

export type OpenResult =
  | { ok: true; reader: SchemaReader; supabase: SupabaseClient<Database> }
  | { ok: false; status: 401 | 404 };

/**
 * The reader for a source address, for whoever is asking:
 *   - a release's data needs an account: a signed-out visitor reads it only
 *     where the release pages are public (`NEXT_PUBLIC_DR_PAGES`) and the
 *     database serves it signed out (`releaseDataReadable`, the switch
 *     `release_query` reads for anon too);
 *   - a snapshot needs an account, and never a share-link one.
 * Whether the tag is a release with a schema is the database's answer to the
 * first query (`SourceNotFound`).
 */
export async function openReader(kind: string, tag: string): Promise<OpenResult> {
  if (kind !== 'release' && kind !== 'snapshot') return { ok: false, status: 404 };
  const principal = await getRequestPrincipal();
  const access = drPagesAccess(drPagesMode(), {
    signedIn: principal !== null,
    isAdmin: principal?.access.isAdmin ?? false,
    isLinkAccount: principal?.access.isLinkAccount ?? false,
  });
  if (access === 'not-found') return { ok: false, status: 404 };
  if (kind === 'snapshot') {
    if (!principal) return { ok: false, status: 401 };
    return { ok: true, reader: reader(principal.supabase, 'snapshot', tag), supabase: principal.supabase };
  }
  if (access === 'sign-in' || !(await releaseDataReadable(principal !== null))) return { ok: false, status: 401 };
  const supabase = principal?.supabase ?? (await createClient());
  return { ok: true, reader: reader(supabase, 'release', tag), supabase };
}

import 'server-only';

import type { CatalogAdapter } from './adapter';
import { openReader, type SchemaReader } from './reader';
import { spectroscopy1 } from './spectroscopy1';
import { workspace1 } from './workspace1';

/** A release or snapshot opened for the requesting viewer. */
export interface OpenCatalog {
  kind: 'release' | 'snapshot';
  tag: string;
  reader: SchemaReader;
  adapter: CatalogAdapter;
  /** Whether the release has a sealed snapshot (for a snapshot: one this viewer may read). */
  hasSnapshot: boolean;
}

export type OpenCatalogResult = { ok: true; catalog: OpenCatalog } | { ok: false; status: 401 | 404 };

/** The adapter of each data model a release can carry. */
const RELEASE_ADAPTERS: Record<string, (reader: SchemaReader) => CatalogAdapter> = {
  'spectroscopy/1': spectroscopy1,
};

/**
 * Open `/api/catalog/<kind>/<tag>` (and the pages behind it) for the
 * requesting viewer: who may read it is `openReader`'s rule, which adapter
 * reads it is the release's data model (`public.releases`, readable by
 * everyone the release is). 404 for a tag that is not a published release
 * with a schema, a data model this build does not know, or a release
 * without a snapshot.
 */
export async function openCatalog(kind: string, tag: string): Promise<OpenCatalogResult> {
  const opened = await openReader(kind, tag);
  if (!opened.ok) return opened;
  const { data, error } = await opened.supabase
    .from('releases')
    .select('data_model, schema_name, has_snapshot')
    .eq('tag', tag)
    .maybeSingle();
  if (error) throw new Error(`releases lookup failed: ${error.message}`);
  if (!data) return { ok: false, status: 404 };
  const hasSnapshot = data.has_snapshot === true;
  if (opened.reader.kind === 'snapshot') {
    // a snapshot is only for the accounts that can read proprietary data in it
    // (dr_snapshot_readable): for anyone else it does not exist
    if (!hasSnapshot) return { ok: false, status: 404 };
    const { data: readable, error: rpcError } = await opened.supabase.rpc('dr_snapshot_readable', { p_tag: tag });
    if (rpcError) throw new Error(`dr_snapshot_readable failed: ${rpcError.message}`);
    if (readable !== true) return { ok: false, status: 404 };
    return { ok: true, catalog: { kind: 'snapshot', tag, reader: opened.reader, adapter: workspace1(opened.reader), hasSnapshot } };
  }
  const make = RELEASE_ADAPTERS[String(data.data_model ?? '')];
  if (!data.schema_name || !make) return { ok: false, status: 404 };
  return { ok: true, catalog: { kind: 'release', tag, reader: opened.reader, adapter: make(opened.reader), hasSnapshot } };
}

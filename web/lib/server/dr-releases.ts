import 'server-only';

import type { SupabaseClient } from '@supabase/supabase-js';
import type { RequestPrincipal } from '@/lib/auth/identity';
import { createClient } from '@/lib/supabase/server';
import { createServiceClient } from '@/lib/supabase/service';
import { READABLE_RELEASE_STATES } from '@/lib/dr-releases';
import { sortImagingInstruments } from '@/lib/imaging-instruments';
import { listReleaseMembers } from '@/lib/server/dr-files';
import {
  fetchLedger,
  fileVisible,
  openComponentScopes,
  type DrExportLedgerRow,
  type DrReleaseRow,
} from '@/lib/server/dr-exports';

/**
 * Reads behind the /releases pages (P6a). The release rows come through the
 * viewer's cookie client, so the dr_releases policy decides what exists for
 * them (published to every non-link account, every state to admins). The
 * export ledger is admin-only by policy; it is read with the service
 * client and filtered with the same `fileVisible` rule the
 * /api/v1/dr/<tag>/files route applies, so a reader sees exactly the files
 * that route would hand them (never the storage keys).
 */

/**
 * Who is reading the release pages, and the client they read through. Every
 * read runs under the database's policies: a signed-in viewer as themselves
 * (published releases for everyone, every state for admins), a signed-out
 * visitor (`NEXT_PUBLIC_DR_PAGES=public`) as `anon`, which the policies show
 * what the public SQL login sees of a published or retired release: its row,
 * its docs, its mosaic index, and the manifest rows no program owns.
 */
export interface ReleaseViewer {
  supabase: SupabaseClient;
  signedIn: boolean;
}

/** The viewer for a principal the pages flag admits (see `drPagesAccess`). */
export async function releaseViewer(principal: RequestPrincipal | null): Promise<ReleaseViewer> {
  return principal
    ? { supabase: principal.supabase, signedIn: true }
    : { supabase: await createClient(), signedIn: false };
}

/** The release as the viewer may read it, or null (the policies decide). */
export async function getReadableRelease(viewer: ReleaseViewer, tag: string): Promise<DrReleaseRow | null> {
  return getRelease(viewer.supabase, tag);
}

const RELEASE_COLUMNS =
  'tag, state, components, dr_format_version, counts, frozen_at, published_at, withdrawn_at, retired_at, doi, notes, known_issues, page_md, scope, field, version_label, authors, page_updated_at, bundle, concept_doi, doi_rehearsal';

/**
 * Releases visible to this client. The public pages pass `publishedOnly`
 * (published and retired releases) so they read the same for admins and readers; the admin page lists every
 * state RLS shows it.
 */
export async function listReleases(supabase: SupabaseClient, opts: { publishedOnly?: boolean } = {}): Promise<DrReleaseRow[]> {
  let q = supabase.from('dr_releases').select(RELEASE_COLUMNS);
  if (opts.publishedOnly) q = q.in('state', [...READABLE_RELEASE_STATES]);
  const { data, error } = await q
    .order('published_at', { ascending: false, nullsFirst: true })
    .order('frozen_at', { ascending: false, nullsFirst: true })
    .order('tag', { ascending: false });
  if (error) throw new Error(`dr_releases list failed: ${error.message}`);
  return (data as DrReleaseRow[] | null) ?? [];
}

export async function getRelease(supabase: SupabaseClient, tag: string): Promise<DrReleaseRow | null> {
  const { data, error } = await supabase
    .from('dr_releases')
    .select(RELEASE_COLUMNS)
    .eq('tag', tag)
    .maybeSingle();
  if (error) throw new Error(`dr_releases lookup failed: ${error.message}`);
  return (data as DrReleaseRow | null) ?? null;
}

export interface ReleaseFile {
  stream: string;
  scope: string;
  rows: number | null;
  size: number | null;
  sha256: string | null;
}

/** A figure of the release page document (dr/<tag>/page/<sha16>/<name>). */
export interface ReleasePageAsset {
  name: string;
}

/** How many filters and tiles a field release's mosaics span, and of which instruments. */
export interface ImagingShape {
  filters: number;
  tiles: number;
  instruments: string[];
}

/**
 * Filters and tiles per release tag, from the frozen mosaic index, read as
 * the viewer. "N mosaics" (the freeze's file count) says little: a mosaic is
 * four files, and what a reader asks is which filters and tiles there are.
 * A filter is an (instrument, filter) pair.
 */
export async function fetchImagingShapes(supabase: SupabaseClient, tags: string[]): Promise<Map<string, ImagingShape>> {
  const out = new Map<string, ImagingShape>();
  if (tags.length === 0) return out;
  const { data, error } = await supabase
    .from('dr_mosaics')
    .select('tag, instrument, filter, tile')
    .in('tag', tags)
    .eq('deploy_status', 'published')
    .limit(10000);
  if (error) throw new Error(`dr_mosaics lookup failed: ${error.message}`);
  const sets = new Map<string, { filters: Set<string>; tiles: Set<string>; instruments: Set<string> }>();
  for (const row of (data as { tag: string; instrument: string | null; filter: string; tile: string }[] | null) ?? []) {
    const s = sets.get(row.tag) ?? { filters: new Set<string>(), tiles: new Set<string>(), instruments: new Set<string>() };
    const instrument = row.instrument ?? 'nircam';
    s.filters.add(`${instrument}/${row.filter}`);
    s.tiles.add(row.tile);
    s.instruments.add(instrument);
    sets.set(row.tag, s);
  }
  for (const [tag, s] of sets) {
    out.set(tag, { filters: s.filters.size, tiles: s.tiles.size, instruments: sortImagingInstruments(s.instruments) });
  }
  return out;
}

/** A documentation page the release keeps as its own copy (`dr_docs`). */
export interface ReleaseDoc {
  slug: string;
  title: string;
}

/** The release's own docs pages, in order, read as the viewer. */
export async function listReleaseDocs(supabase: SupabaseClient, tag: string): Promise<ReleaseDoc[]> {
  const { data, error } = await supabase.from('dr_docs').select('slug, title').eq('tag', tag).order('position');
  if (error) throw new Error(`dr_docs lookup failed: ${error.message}`);
  return (data as ReleaseDoc[] | null) ?? [];
}

/** One of the release's docs pages, or null. */
export async function getReleaseDoc(
  supabase: SupabaseClient, tag: string, slug: string,
): Promise<(ReleaseDoc & { markdown: string; updated_at: string | null }) | null> {
  const { data, error } = await supabase
    .from('dr_docs').select('slug, title, markdown, updated_at').eq('tag', tag).eq('slug', slug).maybeSingle();
  if (error) throw new Error(`dr_docs lookup failed: ${error.message}`);
  return (data as (ReleaseDoc & { markdown: string; updated_at: string | null }) | null) ?? null;
}

export interface ReleaseDetail {
  release: DrReleaseRow;
  /** The docs pages the release keeps as its own copy (empty for a release without). */
  docs: ReleaseDoc[];
  /** Filters and tiles of a field release (null for NIRSpec, or when unknown). */
  imaging: ImagingShape | null;
  files: ReleaseFile[];
  /** The page document's assets the viewer may fetch (component `page`, archived). */
  pageAssets: ReleasePageAsset[];
  /** Ledger rows exist (the release was exported). */
  exported: boolean;
  /** Every ledger file is ready. */
  complete: boolean;
}

/** The release's files, in stream / scope order: the same for every reader. */
export function visibleFiles(ledger: DrExportLedgerRow[], components: unknown): ReleaseFile[] {
  const open = openComponentScopes(components);
  return ledger
    .filter((r) => r.state === 'ready' && r.storage_key && fileVisible(r.stream, r.partition, open))
    .map((r) => ({ stream: r.stream, scope: r.partition, rows: r.rows, size: r.size_bytes, sha256: r.sha256 }));
}

/** Everything /releases/<tag> shows, or null when the tag is not visible to the viewer. */
export async function loadReleaseDetail(viewer: ReleaseViewer, tag: string): Promise<ReleaseDetail | null> {
  const release = await getReadableRelease(viewer, tag);
  if (!release) return null;

  const service = createServiceClient();
  const [ledger, pageMembers, shapes, docs] = await Promise.all([
    fetchLedger(service, tag),
    listReleaseMembers(viewer.supabase, tag, { component: 'page' }).catch(() => []),
    fetchImagingShapes(viewer.supabase, [tag]).catch(() => new Map<string, ImagingShape>()),
    // a database from before release docs has no such table: no docs
    listReleaseDocs(viewer.supabase, tag).catch(() => [] as ReleaseDoc[]),
  ]);
  return {
    release,
    docs,
    imaging: shapes.get(tag) ?? null,
    pageAssets: pageMembers.map((m) => ({ name: pageAssetName(m.storageKey) })).filter((a) => a.name),
    files: visibleFiles(ledger, release.components),
    exported: ledger.length > 0,
    complete: ledger.length > 0 && ledger.every((r) => r.state === 'ready'),
  };
}

/** `dr/<tag>/page/<sha16>/<name>` → `<name>` (empty for any other shape). */
export function pageAssetName(storageKey: string): string {
  const m = /^dr\/[^/]+\/page\/[0-9a-f]{16}\/([^/]+)$/.exec(storageKey);
  return m ? m[1] : '';
}

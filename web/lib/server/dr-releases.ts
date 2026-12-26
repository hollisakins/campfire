import 'server-only';

import type { SupabaseClient } from '@supabase/supabase-js';
import type { Database } from "@/lib/supabase/database.types";
import type { RequestPrincipal } from '@/lib/auth/identity';
import { createClient } from '@/lib/supabase/server';
import { createServiceClient } from '@/lib/supabase/service';
import {
  READABLE_RELEASE_STATES, parseReleaseNotice, releaseErrata, releaseReadable, releaseScope, releaseSuccessor,
  type ReleaseErratum, type ReleaseNotice,
} from '@/lib/dr-releases';
import { drPagesViewer } from '@/lib/dr-pages';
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
 * a published or retired release's page: its row, its docs and errata, and
 * of the manifest the page's figures; its mosaic index, field rows and other
 * files only while the database serves a release's data signed out
 * (`release_data_signed_out()`, lib/server/release-data.ts).
 */
export interface ReleaseViewer {
  supabase: SupabaseClient<Database>;
  signedIn: boolean;
}

/** The viewer for a principal the pages flag admits (see `drPagesAccess`, `drPagesViewer`). */
export async function releaseViewer(principal: RequestPrincipal | null): Promise<ReleaseViewer> {
  return principal
    ? { supabase: principal.supabase, signedIn: drPagesViewer(principal.access).signedIn }
    : { supabase: await createClient(), signedIn: false };
}

/** The release as the viewer may read it, or null (the policies decide). */
export async function getReadableRelease(viewer: ReleaseViewer, tag: string): Promise<DrReleaseRow | null> {
  return getRelease(viewer.supabase, tag);
}

const RELEASE_COLUMNS =
  'tag, state, components, dr_format_version, counts, frozen_at, published_at, withdrawn_at, retired_at, doi, notes, known_issues, page_md, scope, field, version_label, authors, page_updated_at, bundle, concept_doi, doi_rehearsal, replaced_by';

/**
 * Releases visible to this client. The public pages pass `publishedOnly`
 * (published and retired releases) so they read the same for admins and readers; the admin page lists every
 * state RLS shows it.
 */
export async function listReleases(supabase: SupabaseClient<Database>, opts: { publishedOnly?: boolean } = {}): Promise<DrReleaseRow[]> {
  let q = supabase.from('dr_releases').select(RELEASE_COLUMNS);
  if (opts.publishedOnly) q = q.in('state', [...READABLE_RELEASE_STATES]);
  const { data, error } = await q
    .order('published_at', { ascending: false, nullsFirst: true })
    .order('frozen_at', { ascending: false, nullsFirst: true })
    .order('tag', { ascending: false });
  if (error) throw new Error(`dr_releases list failed: ${error.message}`);
  return (data as DrReleaseRow[] | null) ?? [];
}

export async function getRelease(supabase: SupabaseClient<Database>, tag: string): Promise<DrReleaseRow | null> {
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
 * Filters and tiles per release tag, counted from the frozen mosaic index by
 * `dr_imaging_shapes` for whoever may read the release's row (the counts a
 * release's page shows, signed out too; the index itself is the release's
 * data). "N mosaics" (the freeze's file count) says little: a mosaic is four
 * files, and what a reader asks is which filters and tiles there are. A
 * filter is an (instrument, filter) pair.
 */
export async function fetchImagingShapes(supabase: SupabaseClient<Database>, tags: string[]): Promise<Map<string, ImagingShape>> {
  const out = new Map<string, ImagingShape>();
  if (tags.length === 0) return out;
  const { data, error } = await supabase.rpc('dr_imaging_shapes', { p_tags: tags });
  if (error) throw new Error(`dr_imaging_shapes failed: ${error.message}`);
  for (const row of data ?? []) {
    out.set(row.tag, { filters: row.filters, tiles: row.tiles, instruments: sortImagingInstruments(row.instruments ?? []) });
  }
  return out;
}

/** A documentation page the release keeps as its own copy (`dr_docs`). */
export interface ReleaseDoc {
  slug: string;
  title: string;
}

/** The release's own docs pages, in order, read as the viewer. */
export async function listReleaseDocs(supabase: SupabaseClient<Database>, tag: string): Promise<ReleaseDoc[]> {
  const { data, error } = await supabase.from('dr_docs').select('slug, title').eq('tag', tag).order('position');
  if (error) throw new Error(`dr_docs lookup failed: ${error.message}`);
  return (data as ReleaseDoc[] | null) ?? [];
}

/** One of the release's docs pages, or null. */
export async function getReleaseDoc(
  supabase: SupabaseClient<Database>, tag: string, slug: string,
): Promise<(ReleaseDoc & { markdown: string; updated_at: string | null }) | null> {
  const { data, error } = await supabase
    .from('dr_docs').select('slug, title, markdown, updated_at').eq('tag', tag).eq('slug', slug).maybeSingle();
  if (error) throw new Error(`dr_docs lookup failed: ${error.message}`);
  return (data as (ReleaseDoc & { markdown: string; updated_at: string | null }) | null) ?? null;
}

/**
 * What a withdrawn release's page shows, read as the viewer through
 * `dr_release_notice`; null for any release that is not withdrawn. The
 * release's row stays unreadable to readers (its counts, page and bundle
 * are not shown).
 */
export async function getReleaseNotice(viewer: ReleaseViewer, tag: string): Promise<ReleaseNotice | null> {
  const { data, error } = await viewer.supabase.rpc('dr_release_notice', { p_tag: tag });
  if (error) throw new Error(`dr_release_notice failed: ${error.message}`);
  return parseReleaseNotice(data);
}

/** The release's dated errata, newest first, read as the viewer. */
export async function listReleaseErrata(supabase: SupabaseClient<Database>, tag: string): Promise<ReleaseErratum[]> {
  const { data, error } = await supabase
    .from('dr_errata').select('dated, body').eq('tag', tag)
    .order('dated', { ascending: false }).order('id', { ascending: false });
  if (error) throw new Error(`dr_errata lookup failed: ${error.message}`);
  return releaseErrata(data);
}

/**
 * Whether a spectroscopy release can be browsed: its schema (`rel_<tag>`) is
 * loaded and sealed. Read from the public registry (`public.releases`), which
 * names the sealed schema of a published or retired release, as the viewer.
 */
export async function releaseBrowsable(supabase: SupabaseClient<Database>, tag: string): Promise<boolean> {
  const { data, error } = await supabase.from('releases').select('schema_name').eq('tag', tag).maybeSingle();
  if (error) throw new Error(`releases lookup failed: ${error.message}`);
  return typeof (data as { schema_name?: unknown } | null)?.schema_name === 'string';
}

export interface ReleaseDetail {
  release: DrReleaseRow;
  /** Dated errata, newest first (empty when there are none). */
  errata: ReleaseErratum[];
  /** The release that supersedes this one (`releaseSuccessor`), when there is one. */
  successor: DrReleaseRow | null;
  /** A spectroscopy release's browser is there (its schema is sealed). */
  browsable: boolean;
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
  const readable = releaseReadable(release.state);
  const [ledger, pageMembers, shapes, docs, errata, others, browsable] = await Promise.all([
    fetchLedger(service, tag),
    listReleaseMembers(viewer.supabase, tag, { component: 'page' }).catch(() => []),
    fetchImagingShapes(viewer.supabase, [tag]).catch(() => new Map<string, ImagingShape>()),
    // a database from before release docs has no such table: no docs
    listReleaseDocs(viewer.supabase, tag).catch(() => [] as ReleaseDoc[]),
    // not caught: a release whose corrections cannot be read is not shown as having none
    listReleaseErrata(viewer.supabase, tag),
    readable ? listReleases(viewer.supabase, { publishedOnly: true }).catch(() => [] as DrReleaseRow[]) : [],
    releaseScope(release) === 'nirspec' && readable ? releaseBrowsable(viewer.supabase, tag).catch(() => false) : true,
  ]);
  return {
    release,
    errata,
    successor: readable ? releaseSuccessor(release, others) : null,
    browsable,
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

import 'server-only';

import type { SupabaseClient } from '@supabase/supabase-js';
import type { Database } from "@/lib/supabase/database.types";
import { READABLE_RELEASE_STATES, releaseReadable } from '@/lib/dr-releases';
import { parseImagingComponent } from '@/lib/imaging-instruments';

/**
 * Data-release exports (P4b, python/dr-format-v1.md).
 *
 * A frozen release is exported as one gzip JSONL file per table for the
 * programs public at its freeze (scope `public`), plus one file list per
 * field-level component, under `dr/<tag>/exports/` on the private data
 * bucket, recorded in the `dr_exports` ledger. The files are built
 * by `campfire dr export` (python/campfire/dr_export.py); this module is the
 * reader side: which files a viewer may fetch.
 *
 * Like the sync snapshots, the keys are not layout products: never registered
 * in storage_objects, never presignable through the storage routes; readers
 * get them only through /api/v1/dr/<tag>/files.
 */

/** Bump when the row shapes or the file layout change; recorded on dr_releases. */
export const DR_FORMAT_VERSION = 1;

export const DR_EXPORT_STREAMS = ['objects', 'spectra', 'line_fits', 'catalog_matches', 'manifest'] as const;
export type DrExportStream = (typeof DR_EXPORT_STREAMS)[number];

export interface DrExportLedgerRow {
  tag: string;
  stream: DrExportStream;
  partition: string;
  storage_key: string | null;
  sha256: string | null;
  size_bytes: number | null;
  rows: number | null;
  state: 'pending' | 'building' | 'ready' | 'failed';
  built_at: string | null;
  error: string | null;
}

export interface DrReleaseRow {
  tag: string;
  state: string;
  components: unknown;
  dr_format_version: number;
  counts: Record<string, unknown> | null;
  frozen_at: string | null;
  published_at: string | null;
  withdrawn_at: string | null;
  /** When a field release was retired (its mosaics and exposure maps deleted). */
  retired_at?: string | null;
  doi: string | null;
  /** The DOI of every version of the release's collection. */
  concept_doi?: string | null;
  /** True while `doi` is a rehearsal DOI (a sandbox deposit): never shown or cited as a real one. */
  doi_rehearsal?: boolean | null;
  notes: string | null;
  known_issues: string | null;
  /** One scope per release: the NIRSpec catalog, or the imaging of one field
   * (named in `field`), every instrument of it. Null only on a row that
   * predates the rule. */
  scope?: 'nirspec' | 'imaging' | null;
  field?: string | null;
  /** The release that replaces a withdrawn one (`dr_withdraw`); null otherwise. */
  replaced_by?: string | null;
  /** The version shown to users ("v1.3"); the tag is the key and is never
   * parsed back into its parts. */
  version_label?: string | null;
  /** The release page document (P6b-3), when the row was read with it. */
  page_md?: string | null;
  /** Who the release is cited as: `[{name}]` in order (null before the list existed). */
  authors?: unknown;
  /** When the page or a doc was last edited after publication. */
  page_updated_at?: string | null;
  /** The release bundle `{storage_key, sha256, size_bytes, built_at}` (null: not built). */
  bundle?: unknown;
}

const RELEASE_COLUMNS =
  'tag, state, components, dr_format_version, counts, frozen_at, published_at, withdrawn_at, retired_at, doi, notes, known_issues, scope, field, version_label, authors, concept_doi, doi_rehearsal, bundle';

/** A field-level component name: an imaging component, one instrument of one
 *  field (`<instrument>/<field>`), or photometry/<field>/<catalog>. */
export function isComponentScope(scope: string): boolean {
  return parseImagingComponent(scope) !== null || scope.startsWith('photometry/');
}

/**
 * The scopes open to every account: the release's own field-level
 * components, as frozen in `dr_releases.components`. Judged from the release,
 * never from a scope's name alone: program slugs carry no format
 * constraint, so a program could be named like a component (Codex on #600;
 * `dr_export_begin` also refuses a release where one is).
 */
export function openComponentScopes(components: unknown): ReadonlySet<string> {
  const list = Array.isArray(components) ? components : [];
  return new Set(list.filter((c): c is string => typeof c === 'string' && isComponentScope(c)));
}

/**
 * The partition holding every program that was public when the release was
 * frozen, one file per table (`dr_export_partitions`). A reserved name: the
 * export refuses a release with a program slugged like it.
 */
export const PUBLIC_SCOPE = 'public';

/**
 * Whether a (stream, scope) file is one a reader of the release fetches. A
 * release is public: its files are the `public` file of each table and the
 * file list of each of its field-level components. The same for every reader.
 */
export function fileVisible(stream: string, scope: string, openComponents: ReadonlySet<string>): boolean {
  if (scope === PUBLIC_SCOPE) return true;
  return stream === 'manifest' && openComponents.has(scope);
}

/** Readers see a published or retired release; admins see every state (the shadow run). */
export function releaseVisible(release: Pick<DrReleaseRow, 'state'>, isAdmin: boolean): boolean {
  return isAdmin || releaseReadable(release.state);
}

/** The `dr_releases` row for a tag, or null. */
export async function fetchRelease(
  supabase: SupabaseClient<Database>,
  tag: string,
): Promise<DrReleaseRow | null> {
  const { data, error } = await supabase
    .from('dr_releases')
    .select(RELEASE_COLUMNS)
    .eq('tag', tag)
    .maybeSingle();
  if (error) throw new Error(`dr_releases lookup failed: ${error.message}`);
  return (data as DrReleaseRow | null) ?? null;
}

/**
 * The releases a caller may read, newest frozen first (GET /api/v1/dr,
 * `campfire dr list`): published ones; every state to admins (the shadow run).
 */
export async function fetchVisibleReleases(
  supabase: SupabaseClient<Database>,
  isAdmin: boolean,
): Promise<DrReleaseRow[]> {
  let query = supabase
    .from('dr_releases')
    .select(RELEASE_COLUMNS)
    .order('frozen_at', { ascending: false, nullsFirst: false })
    .order('tag');
  if (!isAdmin) query = query.in('state', [...READABLE_RELEASE_STATES]);
  const { data, error } = await query;
  if (error) throw new Error(`dr_releases listing failed: ${error.message}`);
  return ((data as DrReleaseRow[] | null) ?? []).filter((r) => releaseVisible(r, isAdmin));
}

/** The export ledger of a tag. */
export async function fetchLedger(
  supabase: SupabaseClient<Database>,
  tag: string,
): Promise<DrExportLedgerRow[]> {
  const { data, error } = await supabase
    .from('dr_exports')
    .select('tag, stream, partition, storage_key, sha256, size_bytes, rows, state, built_at, error')
    .eq('tag', tag)
    .order('stream')
    .order('partition');
  if (error) throw new Error(`dr_exports lookup failed: ${error.message}`);
  return (data as DrExportLedgerRow[] | null) ?? [];
}

/**
 * The newest published NIRSpec release (by `published_at`), or null: the
 * `latest_dr` of /api/v1/auth/whoami (P5-3), which the sync tail announces
 * with a `campfire pull spec --dr` hint. A NIRCam field release is not "the
 * latest data release" for that purpose: it holds no spectra, and field
 * releases are discovered on the web.
 */
export async function fetchLatestPublishedRelease(
  supabase: SupabaseClient<Database>,
): Promise<Pick<DrReleaseRow, 'tag' | 'doi' | 'published_at'> | null> {
  const { data, error } = await supabase
    .from('dr_releases')
    .select('tag, doi, published_at')
    .eq('state', 'published')
    .eq('scope', 'nirspec')
    .order('published_at', { ascending: false, nullsFirst: false })
    .limit(1)
    .maybeSingle();
  if (error) throw new Error(`dr_releases lookup failed: ${error.message}`);
  return (data as Pick<DrReleaseRow, 'tag' | 'doi' | 'published_at'> | null) ?? null;
}

/** One program's entry in a release's roster (dr_program_roster). */
export interface DrProgramRosterEntry {
  is_public: boolean;
  spectra: number;
  /** The program's name (absent from a database that predates it). */
  name?: string | null;
  cfpipe_versions: string[];
  crds_contexts: string[];
}

/**
 * The programs of a release (those public at its freeze), each with its
 * spectra and pipeline versions: what `campfire cite` lists. The same for
 * every caller.
 */
export async function fetchProgramRoster(
  supabase: SupabaseClient<Database>,
  tag: string,
): Promise<Record<string, DrProgramRosterEntry>> {
  const { data, error } = await supabase.rpc('dr_program_roster', { p_tag: tag });
  if (error) throw new Error(`dr_program_roster failed: ${error.message}`);
  return (data as Record<string, DrProgramRosterEntry> | null) ?? {};
}

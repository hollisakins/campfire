import 'server-only';

import type { SupabaseClient } from '@supabase/supabase-js';
import type { Database } from "@/lib/supabase/database.types";
import { changedInVersions, releaseReadable, type ReleaseFileHash } from '@/lib/dr-releases';
import { IMAGING_INSTRUMENTS } from '@/lib/imaging-instruments';

/**
 * The releases of one imaging field (every instrument of it), for its page: each release with its notes
 * (the field's public changelog), and for one of them the release in which
 * each of its files last changed. Read under the viewer's RLS: `dr_releases`
 * shows published releases to every non-link account (every state to
 * admins), and a field release's file list (`dr_manifest` rows without a
 * program) to the same readers.
 */

export interface FieldRelease {
  tag: string;
  version_label: string | null;
  state: string;
  published_at: string | null;
  frozen_at: string | null;
  /** Set on a retired release: its mosaics and exposure maps are deleted. */
  retired_at: string | null;
  notes: string | null;
  known_issues: string | null;
  doi: string | null;
  /** Files of the release (the freeze's count), or null on an older row. */
  files: number | null;
}

export interface FieldReleasesResponse {
  field: string;
  /** Newest first. */
  releases: FieldRelease[];
  /** The release `changedIn` describes: the one asked for, else the newest. */
  tag: string | null;
  /** storage key -> version label of the release its content last changed in. */
  changedIn: Record<string, string>;
  /**
   * What the field's deploys said changed since its latest published release
   * (every entry when it has none), newest first: the live changelog.
   */
  liveChanges: FieldLiveChange[];
}

export interface FieldLiveChange {
  /** The deployment. */
  id: number;
  /** When it was published. */
  at: string;
  text: string;
  /** The instrument the deploy was of (a deploy is one instrument's). */
  instrument?: string | null;
}

const CHANGELOG_PAGE = 1000;

/**
 * The changelog entries of a field's published deploys after `since` (null =
 * all), newest first. `deployments` is readable by every signed-in account.
 */
export async function loadFieldLiveChanges(
  supabase: SupabaseClient<Database>,
  field: string,
  since: string | null,
): Promise<FieldLiveChange[]> {
  type D = { id: number; instrument: string | null; deployed_at: string | null; published_at: string | null; changelog: string };
  // Every entry, then the cutoff: an entry counts from its publication, which
  // for a draft published later is not its place in id order, so a row limit
  // applied before the cutoff could drop the newest changes.
  const rows: D[] = [];
  for (let from = 0; ; from += CHANGELOG_PAGE) {
    const { data, error } = await supabase
      .from('deployments')
      .select('id, instrument, deployed_at, published_at, changelog')
      .eq('field', field)
      .eq('status', 'published')
      .not('changelog', 'is', null)
      .order('id', { ascending: false })
      .range(from, from + CHANGELOG_PAGE - 1);
    if (error) throw new Error(`deployments lookup failed: ${error.message}`);
    const page = (data as D[] | null) ?? [];
    rows.push(...page);
    if (page.length < CHANGELOG_PAGE) break;
  }
  return liveChangesSince(rows, since);
}

/** Pure half of `loadFieldLiveChanges`: filter to after `since`, newest first. */
export function liveChangesSince(
  rows: { id: number; instrument?: string | null; deployed_at: string | null; published_at: string | null; changelog: string | null }[],
  since: string | null,
): FieldLiveChange[] {
  const cutoff = since ? Date.parse(since) : null;
  return rows
    .map((r) => ({
      id: r.id, at: r.published_at ?? r.deployed_at ?? '', text: (r.changelog ?? '').trim(),
      ...(r.instrument ? { instrument: r.instrument } : {}),
    }))
    .filter((e) => e.text && e.at && (cutoff === null || Date.parse(e.at) > cutoff))
    .sort((a, b) => Date.parse(b.at) - Date.parse(a.at) || b.id - a.id);
}

const PAGE = 1000;

interface Row {
  tag: string;
  version_label: string | null;
  state: string;
  published_at: string | null;
  frozen_at: string | null;
  retired_at: string | null;
  notes: string | null;
  known_issues: string | null;
  doi: string | null;
  counts: Record<string, unknown> | null;
}

export async function loadFieldReleases(
  supabase: SupabaseClient<Database>,
  field: string,
  tag: string | null,
): Promise<FieldReleasesResponse> {
  const { data, error } = await supabase
    .from('dr_releases')
    .select('tag, version_label, state, published_at, frozen_at, retired_at, notes, known_issues, doi, counts')
    .eq('scope', 'imaging')
    .eq('field', field);
  if (error) throw new Error(`dr_releases lookup failed: ${error.message}`);
  // Published and retired releases, plus the one being browsed (an admin
  // previews an unpublished release on this page before publishing it).
  const rows = ((data as Row[] | null) ?? []).filter((r) => releaseReadable(r.state) || r.tag === tag);
  const when = (r: Row) => r.published_at ?? r.frozen_at ?? '';
  const ordered = [...rows].sort((a, b) => when(a).localeCompare(when(b)) || a.tag.localeCompare(b.tag));

  const target = (tag && ordered.find((r) => r.tag === tag)) || ordered[ordered.length - 1] || null;
  let changedIn: Record<string, string> = {};
  if (target) {
    const upTo = ordered.slice(0, ordered.indexOf(target) + 1);
    const hashes: ReleaseFileHash[] = [];
    for (let from = 0; ; from += PAGE) {
      const { data: page, error: mErr } = await supabase
        .from('dr_manifest')
        .select('tag, storage_key, content_hash')
        .in('tag', upTo.map((r) => r.tag))
        .in('component', IMAGING_INSTRUMENTS.map((i) => `${i}/${field}`))
        .order('tag')
        .order('storage_key')
        .range(from, from + PAGE - 1);
      if (mErr) throw new Error(`dr_manifest lookup failed: ${mErr.message}`);
      hashes.push(...((page as ReleaseFileHash[] | null) ?? []));
      if (!page || page.length < PAGE) break;
    }
    changedIn = changedInVersions(upTo, hashes);
  }

  // The live changelog starts at the latest published release's freeze: a
  // deploy published before it is part of that release.
  const latest = [...ordered].reverse().find((r) => releaseReadable(r.state)) ?? null;
  const liveChanges = await loadFieldLiveChanges(supabase, field, latest?.frozen_at ?? null);

  const files = (r: Row) => {
    const v = r.counts?.manifest;
    return typeof v === 'number' && Number.isFinite(v) ? v : null;
  };
  return {
    field,
    releases: ordered.reverse().map((r) => ({
      tag: r.tag,
      version_label: r.version_label,
      state: r.state,
      published_at: r.published_at,
      frozen_at: r.frozen_at,
      retired_at: r.retired_at ?? null,
      notes: r.notes,
      known_issues: r.known_issues,
      doi: r.doi,
      files: files(r),
    })),
    tag: target?.tag ?? null,
    changedIn,
    liveChanges,
  };
}

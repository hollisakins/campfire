import 'server-only';

import type { SupabaseClient } from '@supabase/supabase-js';
import { changedInVersions, type ReleaseFileHash } from '@/lib/dr-releases';

/**
 * The releases of one NIRCam field, for its page: each release with its notes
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
}

const PAGE = 1000;

interface Row {
  tag: string;
  version_label: string | null;
  state: string;
  published_at: string | null;
  frozen_at: string | null;
  notes: string | null;
  known_issues: string | null;
  doi: string | null;
  counts: Record<string, unknown> | null;
}

export async function loadFieldReleases(
  supabase: SupabaseClient,
  field: string,
  tag: string | null,
): Promise<FieldReleasesResponse> {
  const { data, error } = await supabase
    .from('dr_releases')
    .select('tag, version_label, state, published_at, frozen_at, notes, known_issues, doi, counts')
    .eq('scope', 'nircam')
    .eq('field', field);
  if (error) throw new Error(`dr_releases lookup failed: ${error.message}`);
  // Published releases, plus the one being browsed (an admin previews an
  // unpublished release on this page before publishing it).
  const rows = ((data as Row[] | null) ?? []).filter((r) => r.state === 'published' || r.tag === tag);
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
        .eq('component', `nircam/${field}`)
        .order('tag')
        .order('storage_key')
        .range(from, from + PAGE - 1);
      if (mErr) throw new Error(`dr_manifest lookup failed: ${mErr.message}`);
      hashes.push(...((page as ReleaseFileHash[] | null) ?? []));
      if (!page || page.length < PAGE) break;
    }
    changedIn = changedInVersions(upTo, hashes);
  }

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
      notes: r.notes,
      known_issues: r.known_issues,
      doi: r.doi,
      files: files(r),
    })),
    tag: target?.tag ?? null,
    changedIn,
  };
}

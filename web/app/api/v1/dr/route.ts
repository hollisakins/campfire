import { NextRequest, NextResponse } from 'next/server';
import { rejectReleaseParam } from '@/lib/server/bearer-release';
import { authenticateApiRequest } from '@/lib/api-auth';
import { drPagesMode } from '@/lib/dr-pages';
import { releaseDataSignedOut } from '@/lib/server/release-data';
import { createServiceClient } from '@/lib/supabase/service';
import { fetchProgramRoster, fetchVisibleReleases } from '@/lib/server/dr-exports';

/**
 * GET /api/v1/dr   (bearer; `campfire dr list`, P5-2)
 *
 * The data releases this caller may read, newest frozen first: published
 * and retired ones, or every state past its freeze for admins (the shadow run), the same
 * rule as /api/v1/dr/<tag>/files. The release API needs an account: a
 * request with no Authorization header is a 401, unless the release pages
 * are public (NEXT_PUBLIC_DR_PAGES=public) and the database serves a
 * release's data signed out (`release_data_signed_out()`), when it is
 * answered as a reader: the published and retired releases, what /releases
 * lists signed out. A credential that is sent must be valid. Link accounts
 * are refused by authenticateApiRequest. Live-only by contract: a `dr`
 * parameter is a 400.
 *
 * Response: { releases: [{ tag, state, format_version, components, counts,
 *                          frozen_at, published_at, withdrawn_at, retired_at, doi, concept_doi, doi_rehearsal, notes,
 *                          known_issues, programs }] }
 * `programs` is the roster this caller may see (public programs + their own;
 * dr_program_roster, P5-3), what `campfire cite` reads for an unpulled release.
 */
export async function GET(request: NextRequest) {
  const dr400 = rejectReleaseParam(request.nextUrl.searchParams);
  if (dr400) return dr400;
  // signed out only while the database serves a release's data signed out
  const anonymous = !request.headers.get('authorization') && drPagesMode() === 'public' && (await releaseDataSignedOut());
  const principal = anonymous ? null : await authenticateApiRequest(request);
  if (!anonymous && !principal) {
    return NextResponse.json({ error: 'Invalid or missing authentication' }, { status: 401 });
  }
  const noStore = { 'Cache-Control': 'private, no-store' };
  try {
    const supabase = createServiceClient();
    const releases = await fetchVisibleReleases(supabase, principal?.access.isAdmin ?? false);
    const rosters = await Promise.all(
      releases.map((r) => fetchProgramRoster(supabase, r.tag)),
    );
    return NextResponse.json(
      {
        releases: releases.map((r, i) => ({
          tag: r.tag,
          scope: r.scope ?? null,
          field: r.field ?? null,
          version_label: r.version_label ?? null,
          state: r.state,
          format_version: r.dr_format_version,
          components: r.components,
          counts: r.counts,
          frozen_at: r.frozen_at,
          published_at: r.published_at,
          withdrawn_at: r.withdrawn_at,
          retired_at: r.retired_at ?? null,
          doi: r.doi,
          concept_doi: r.concept_doi ?? null,
          doi_rehearsal: r.doi_rehearsal === true,
          notes: r.notes,
          known_issues: r.known_issues,
          programs: rosters[i],
        })),
      },
      { headers: noStore },
    );
  } catch (error) {
    console.error('Error in GET /api/v1/dr:', error);
    return NextResponse.json({ error: 'Internal server error' }, { status: 500 });
  }
}

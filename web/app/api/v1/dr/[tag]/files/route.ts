import { NextRequest, NextResponse } from 'next/server';
import { rejectReleaseParam } from '@/lib/server/bearer-release';
import { GetObjectCommand } from '@aws-sdk/client-s3';
import { getSignedUrl } from '@aws-sdk/s3-request-presigner';
import { authenticateApiRequest } from '@/lib/api-auth';
import { createServiceClient } from '@/lib/supabase/service';
import { getBucketNameForBackend, getS3ClientForBackend } from '@/lib/storage';
import {
  coveredByPublic,
  fetchLedger,
  fetchProgramRoster,
  fetchPublicPrograms,
  fetchRelease,
  fileVisible,
  openComponentScopes,
  releaseVisible,
} from '@/lib/server/dr-exports';

/**
 * GET /api/v1/dr/<tag>/files   (bearer; `campfire pull spec --dr`)
 *
 * The export files of a data release this caller may read, with presigned
 * urls: per-program files within the caller's accessible programs, and the
 * field-level manifest files (nircam/<field>, photometry/<field>/<catalog>)
 * for every account. A client merges the files of one stream into one table
 * (P5). A release is visible once published, or in any state to admins
 * (the shadow run). Link accounts are refused by authenticateApiRequest.
 *
 * Response:
 * {
 *   tag, state, format_version, components, counts, frozen_at, published_at,
 *   doi, notes, known_issues,
 *   complete: boolean,            // every ledger file is ready
 *   programs: { slug: { is_public, spectra, cfpipe_versions, crds_contexts } },  // the roster this
 *                                 // caller may see: public programs + their own (P5-3, `campfire cite`)
 *   files: [{ stream, scope, sha256, size, rows, url, covered_by_public? }]
 *                                 // scope: program slug, component, or `public` (the programs public at
 *                                 // the freeze, one file per table); covered_by_public marks a program
 *                                 // file whose rows the public file already holds
 * }
 */

const URL_TTL_SECONDS = 3600;
const TAG_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$/;

export async function GET(request: NextRequest, context: { params: Promise<{ tag: string }> }) {
  // Live-only by contract (P6c-2): a `dr` parameter is refused, not ignored.
  const dr400 = rejectReleaseParam(request.nextUrl.searchParams);
  if (dr400) return dr400;
  const principal = await authenticateApiRequest(request);
  if (!principal) {
    return NextResponse.json({ error: 'Invalid or missing authentication' }, { status: 401 });
  }
  const { tag } = await context.params;
  if (!TAG_RE.test(tag)) {
    return NextResponse.json({ error: 'invalid_tag' }, { status: 400 });
  }
  const noStore = { 'Cache-Control': 'private, no-store' };

  try {
    const supabase = createServiceClient();
    const release = await fetchRelease(supabase, tag);
    // Unknown and not-yet-visible look the same to a reader.
    if (!release || !releaseVisible(release, principal.access.isAdmin)) {
      return NextResponse.json({ error: 'not_found' }, { status: 404, headers: noStore });
    }

    const accessible = new Set(principal.access.accessibleSlugs);
    const open = openComponentScopes(release.components);
    const [ledger, programs, publicPrograms] = await Promise.all([
      fetchLedger(supabase, tag),
      fetchProgramRoster(supabase, tag, principal.access.accessibleSlugs),
      fetchPublicPrograms(supabase, tag).catch(() => new Set<string>()),
    ]);
    const complete = ledger.length > 0 && ledger.every((r) => r.state === 'ready');
    const held = ledger.filter(
      (r) => r.state === 'ready' && r.storage_key && fileVisible(r.stream, r.partition, accessible, open),
    );

    const client = getS3ClientForBackend('osn');
    const bucket = getBucketNameForBackend('osn');
    const files = await Promise.all(
      held.map(async (r) => ({
        stream: r.stream,
        scope: r.partition,
        sha256: r.sha256,
        size: r.size_bytes,
        rows: r.rows,
        // this program's rows are also in the table's `public` file: a client
        // that takes the public file skips this one (older clients ignore the
        // flag and merge both, to the same table)
        ...(coveredByPublic(r, ledger, publicPrograms) ? { covered_by_public: true } : {}),
        url: await getSignedUrl(
          client,
          new GetObjectCommand({ Bucket: bucket, Key: r.storage_key as string }),
          { expiresIn: URL_TTL_SECONDS },
        ),
      })),
    );

    return NextResponse.json(
      {
        tag: release.tag,
        scope: release.scope ?? null,
        field: release.field ?? null,
        version_label: release.version_label ?? null,
        state: release.state,
        format_version: release.dr_format_version,
        components: release.components,
        counts: release.counts,
        frozen_at: release.frozen_at,
        published_at: release.published_at,
        doi: release.doi,
        // who the release is cited as, in order (`campfire cite`)
        authors: release.authors ?? null,
        notes: release.notes,
        known_issues: release.known_issues,
        complete,
        programs,
        files,
      },
      { headers: noStore },
    );
  } catch (error) {
    console.error(`Error in GET /api/v1/dr/${tag}/files:`, error);
    return NextResponse.json({ error: 'Internal server error' }, { status: 500 });
  }
}

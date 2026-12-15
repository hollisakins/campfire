import { NextRequest, NextResponse } from 'next/server';
import { rejectReleaseParam } from '@/lib/server/bearer-release';
import { GetObjectCommand } from '@aws-sdk/client-s3';
import { getSignedUrl } from '@aws-sdk/s3-request-presigner';
import { authenticateApiRequest } from '@/lib/api-auth';
import { drPagesMode } from '@/lib/dr-pages';
import { releaseDataSignedOut } from '@/lib/server/release-data';
import { releaseBundle } from '@/lib/dr-releases';
import { createServiceClient } from '@/lib/supabase/service';
import { getBucketNameForBackend, getS3ClientForBackend } from '@/lib/storage';
import {
  fetchLedger,
  fetchProgramRoster,
  fetchRelease,
  fileVisible,
  openComponentScopes,
  releaseVisible,
} from '@/lib/server/dr-exports';

/**
 * GET /api/v1/dr/<tag>/files   (`campfire pull spec --dr`)
 *
 * The export files of a data release, with presigned urls: the `public` file
 * of each table and the field-level file lists (`fileVisible`). They are the
 * same for every caller, but a release's data needs an account: a request
 * with no Authorization header is a 401, unless the release pages are public
 * (NEXT_PUBLIC_DR_PAGES=public) and the database serves a release's data
 * signed out (`release_data_signed_out()`), when it is answered too, as a
 * reader. A credential that is sent must be valid: a bad
 * key or a link account (refused by authenticateApiRequest) is 401, never
 * quietly anonymous. A release is visible once published, or in any state to
 * admins (the shadow run).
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
 *   bundle: { url, sha256, size_bytes } | null
 *                                 // the release bundle (what `campfire pull --dr` reads), presigned,
 *                                 // to whoever this route answers: the bundle holds the release's
 *                                 // public data only, the same as the files. null: not built.
 * }
 */

const URL_TTL_SECONDS = 3600;
const TAG_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$/;

export async function GET(request: NextRequest, context: { params: Promise<{ tag: string }> }) {
  // Live-only by contract (P6c-2): a `dr` parameter is refused, not ignored.
  const dr400 = rejectReleaseParam(request.nextUrl.searchParams);
  if (dr400) return dr400;
  // signed out only while the database serves a release's data signed out
  const anonymous = !request.headers.get('authorization') && drPagesMode() === 'public' && (await releaseDataSignedOut());
  const principal = anonymous ? null : await authenticateApiRequest(request);
  if (!anonymous && !principal) {
    return NextResponse.json({ error: 'Invalid or missing authentication' }, { status: 401 });
  }
  const isAdmin = principal?.access.isAdmin ?? false;
  const { tag } = await context.params;
  if (!TAG_RE.test(tag)) {
    return NextResponse.json({ error: 'invalid_tag' }, { status: 400 });
  }
  const noStore = { 'Cache-Control': 'private, no-store' };

  try {
    const supabase = createServiceClient();
    const release = await fetchRelease(supabase, tag);
    // Unknown and not-yet-visible look the same to a reader.
    if (!release || !releaseVisible(release, isAdmin)) {
      return NextResponse.json({ error: 'not_found' }, { status: 404, headers: noStore });
    }

    const open = openComponentScopes(release.components);
    const [ledger, programs] = await Promise.all([
      fetchLedger(supabase, tag),
      fetchProgramRoster(supabase, tag),
    ]);
    const complete = ledger.length > 0 && ledger.every((r) => r.state === 'ready');
    const held = ledger.filter(
      (r) => r.state === 'ready' && r.storage_key && fileVisible(r.stream, r.partition, open),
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
        url: await getSignedUrl(
          client,
          new GetObjectCommand({ Bucket: bucket, Key: r.storage_key as string }),
          { expiresIn: URL_TTL_SECONDS },
        ),
      })),
    );

    const recorded = releaseBundle(release.bundle, tag);
    const sha = (release.bundle as { sha256?: unknown } | null)?.sha256;
    const bundle = recorded && typeof sha === 'string'
      ? {
          url: await getSignedUrl(
            client,
            new GetObjectCommand({
              Bucket: bucket,
              Key: recorded.storageKey,
              ResponseContentDisposition: `attachment; filename="${recorded.name}"`,
            }),
            { expiresIn: URL_TTL_SECONDS },
          ),
          sha256: sha,
          size_bytes: recorded.size,
        }
      : null;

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
        concept_doi: release.concept_doi ?? null,
        doi_rehearsal: release.doi_rehearsal === true,
        // who the release is cited as, in order (`campfire cite`)
        authors: release.authors ?? null,
        notes: release.notes,
        known_issues: release.known_issues,
        complete,
        programs,
        files,
        bundle,
      },
      { headers: noStore },
    );
  } catch (error) {
    console.error(`Error in GET /api/v1/dr/${tag}/files:`, error);
    return NextResponse.json({ error: 'Internal server error' }, { status: 500 });
  }
}

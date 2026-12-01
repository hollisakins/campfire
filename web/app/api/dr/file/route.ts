import { NextRequest, NextResponse } from 'next/server';
import { GetObjectCommand } from '@aws-sdk/client-s3';
import { getSignedUrl } from '@aws-sdk/s3-request-presigner';
import { getRequestPrincipal } from '@/lib/auth/identity';
import { drPagesAccess, drPagesMode } from '@/lib/dr-pages';
import { parseDrTag } from '@/lib/dr/tag';
import { exportDownloadName } from '@/lib/dr-releases';
import { fetchLedger, fileVisible, openComponentScopes } from '@/lib/server/dr-exports';
import { getRelease } from '@/lib/server/dr-releases';
import { createServiceClient } from '@/lib/supabase/service';
import { getBucketNameForBackend, getS3ClientForBackend } from '@/lib/storage';

const PART_RE = /^[A-Za-z0-9][A-Za-z0-9._/ -]{0,199}$/;
const URL_TTL_SECONDS = 3600;

/**
 * GET /api/dr/file?tag=<tag>&stream=<stream>&scope=<scope>
 *
 * One export file of a release, for a signed-in browser: the Download table
 * on /releases/<tag>. The release row is read as the viewer (RLS decides
 * whether the release exists for them); the export ledger is admin-only by
 * policy, so it is read with the service client and filtered with the same
 * `fileVisible` rule as the bearer route `/api/v1/dr/<tag>/files`, which hands
 * the Python client the same files. Answers a 302 to a short-lived presigned
 * url, named `<tag>_<stream>_<scope>` for the download.
 */
export async function GET(request: NextRequest) {
  const notFound = () => NextResponse.json({ error: 'Not found' }, { status: 404 });
  const principal = await getRequestPrincipal();
  const access = drPagesAccess(drPagesMode(), {
    signedIn: principal !== null,
    isAdmin: principal?.access.isAdmin ?? false,
    isLinkAccount: principal?.access.isLinkAccount ?? false,
  });
  if (!principal || access !== 'show') return notFound();

  const q = request.nextUrl.searchParams;
  const tag = parseDrTag(q.get('tag'));
  const stream = q.get('stream') ?? '';
  const scope = q.get('scope') ?? '';
  if (!tag || !PART_RE.test(stream) || !PART_RE.test(scope)) return notFound();

  try {
    const release = await getRelease(principal.supabase, tag);
    if (!release) return notFound();
    const accessible = new Set(principal.access.accessibleSlugs);
    const open = openComponentScopes(release.components);
    const ledger = await fetchLedger(createServiceClient(), tag);
    const row = ledger.find((r) => r.stream === stream && r.partition === scope);
    if (!row || row.state !== 'ready' || !row.storage_key || !fileVisible(row.stream, row.partition, accessible, open)) {
      return notFound();
    }
    const name = exportDownloadName(tag, row.stream, row.partition, row.storage_key);
    const url = await getSignedUrl(
      getS3ClientForBackend('osn'),
      new GetObjectCommand({
        Bucket: getBucketNameForBackend('osn'),
        Key: row.storage_key,
        ResponseContentDisposition: `attachment; filename="${name}"`,
      }),
      { expiresIn: URL_TTL_SECONDS },
    );
    return NextResponse.redirect(url, {
      status: 302,
      headers: { 'Cache-Control': 'private, no-store', Vary: 'Cookie' },
    });
  } catch (err) {
    console.error('release file error:', err);
    return NextResponse.json({ error: 'Failed to resolve the file' }, { status: 500 });
  }
}

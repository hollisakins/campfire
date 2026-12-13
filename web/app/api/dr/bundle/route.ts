import { NextRequest, NextResponse } from 'next/server';
import { GetObjectCommand } from '@aws-sdk/client-s3';
import { getSignedUrl } from '@aws-sdk/s3-request-presigner';
import { requestReleaseDataViewer } from '@/lib/server/dr-viewer';
import { RELEASE_SIGN_IN_ERROR } from '@/lib/server/release-data';
import { parseDrTag } from '@/lib/dr/tag';
import { releaseBundle } from '@/lib/dr-releases';
import { getReadableRelease } from '@/lib/server/dr-releases';
import { getBucketNameForBackend, getS3ClientForBackend } from '@/lib/storage';

const URL_TTL_SECONDS = 3600;

/**
 * GET /api/dr/bundle?tag=<tag>
 *
 * The release bundle: the one small archive of a release a reader keeps (its
 * tables, written page, docs, citation, file list and download script; built
 * by `campfire dr bundle`). The release row is read as the viewer, so RLS
 * decides whether the release exists for them; the bundle holds only the
 * release's public data, so whoever reads the release's data may have it:
 * any account (a cookie session, or a bearer key for a script), and signed
 * out only while the database serves a release's data signed out
 * (`requestReleaseDataViewer`; else a 401). Answers a 302
 * to a short-lived presigned url of the archive.
 */
export async function GET(request: NextRequest) {
  const notFound = () => NextResponse.json({ error: 'Not found' }, { status: 404 });
  const opened = await requestReleaseDataViewer(request);
  if ('status' in opened) {
    return opened.status === 401
      ? NextResponse.json({ error: RELEASE_SIGN_IN_ERROR }, { status: 401, headers: { 'Cache-Control': 'private, no-store' } })
      : notFound();
  }
  const { viewer } = opened;
  const tag = parseDrTag(request.nextUrl.searchParams.get('tag'));
  if (!tag) return notFound();

  try {
    const release = await getReadableRelease(viewer, tag);
    const bundle = release ? releaseBundle(release.bundle, tag) : null;
    if (!bundle) return notFound();
    const url = await getSignedUrl(
      getS3ClientForBackend('osn'),
      new GetObjectCommand({
        Bucket: getBucketNameForBackend('osn'),
        Key: bundle.storageKey,
        ResponseContentDisposition: `attachment; filename="${bundle.name}"`,
      }),
      { expiresIn: URL_TTL_SECONDS },
    );
    return NextResponse.redirect(url, { status: 302, headers: { 'Cache-Control': 'private, no-store', Vary: 'Cookie' } });
  } catch (err) {
    console.error('release bundle error:', err);
    return NextResponse.json({ error: 'Failed to resolve the bundle' }, { status: 500 });
  }
}

import { NextRequest, NextResponse } from 'next/server';
import { GetObjectCommand } from '@aws-sdk/client-s3';
import { getSignedUrl } from '@aws-sdk/s3-request-presigner';
import { requestReleaseDataViewer } from '@/lib/server/dr-viewer';
import { RELEASE_SIGN_IN_ERROR } from '@/lib/server/release-data';
import { parseDrTag } from '@/lib/dr/tag';
import { releaseTables } from '@/lib/dr-releases';
import { getReadableRelease } from '@/lib/server/dr-releases';
import { getBucketNameForBackend, getS3ClientForBackend } from '@/lib/storage';

export const runtime = 'nodejs';

/** The tables a release may carry (the release tables of `model/model.json`), by
 * the name asked for; `manifest` is the file list's stream name. */
const TABLE_NAME: Record<string, string> = {
  objects: 'objects', spectra: 'spectra', line_fits: 'line_fits', lines: 'lines',
  programs: 'programs', observations: 'observations', pointings: 'pointings', shutters: 'shutters',
  // an imaging field release
  mosaics: 'mosaics', mosaic_inputs: 'mosaic_inputs', fields: 'fields',
  files: 'files', manifest: 'files',
};

/**
 * GET /api/dr/table?tag=<tag>&stream=<table>
 *
 * One table of a release as a gzip ECSV file. A release is public and the
 * same for every reader, so each table is built once with the release
 * (`campfire dr bundle`, recorded on `dr_releases.bundle.tables`); this
 * redirects to it in the object store. Nothing is built here. The tables
 * are the release's data: any account (a cookie session, or a bearer key),
 * signed out only while the database serves a release's data signed out
 * (else a 401).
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
  const table = TABLE_NAME[request.nextUrl.searchParams.get('stream') ?? ''];
  if (!tag || !table) return notFound();

  try {
    // read as the viewer: the release row's policy decides whether it exists for them
    // (signed out: a published or retired release only)
    const release = await getReadableRelease(viewer, tag);
    if (!release) return notFound();
    const prebuilt = releaseTables(release.bundle, tag)[table];
    if (!prebuilt) return notFound();
    const clean = (s: string) => s.replace(/[^A-Za-z0-9._-]+/g, '-').replace(/^-+|-+$/g, '');
    const url = await getSignedUrl(
      getS3ClientForBackend('osn'),
      new GetObjectCommand({
        Bucket: getBucketNameForBackend('osn'),
        Key: prebuilt.storageKey,
        ResponseContentDisposition: `attachment; filename="${clean(tag)}_${table}.ecsv.gz"`,
      }),
      { expiresIn: 3600 },
    );
    return NextResponse.redirect(url, { status: 302, headers: { 'Cache-Control': 'private, no-store', Vary: 'Cookie' } });
  } catch (err) {
    console.error('release table error:', err);
    return NextResponse.json({ error: 'Failed to fetch the table' }, { status: 500 });
  }
}

import { NextRequest, NextResponse } from 'next/server';
import { GetObjectCommand } from '@aws-sdk/client-s3';
import { getSignedUrl } from '@aws-sdk/s3-request-presigner';
import { drPagesMode } from '@/lib/dr-pages';
import { archivePool, parseKey, PUBLIC_ROOT } from '@/lib/layout';
import { getBucketNameForBackend, getS3ClientForBackend } from '@/lib/storage';

export const runtime = 'nodejs';

const URL_TTL_SECONDS = 3600;

/**
 * GET /api/dr/file/public/<sha256>/<relpath>
 *
 * A file of the archive's public pool, signed out: a redirect to a
 * short-lived link in the object store. This is what a release's file list
 * and `download.sh` reach through the download host
 * (`download.campfire-jwst.org/public/…` redirects here).
 *
 * No account and no database read: the key decides. Only a well-formed key
 * under `public/` is answered, and that prefix holds nothing but files that
 * were public when a release froze them (the byte pass is its only writer
 * and `dr_bytes_mark` refuses anything else there). Any other key, the
 * private pool included, is a 404. Off until the release pages are public
 * (`NEXT_PUBLIC_DR_PAGES=public`).
 */
async function respond(_request: NextRequest, ctx: { params: Promise<{ key: string[] }> }) {
  const notFound = () => NextResponse.json({ error: 'Not found' }, { status: 404 });
  if (drPagesMode() !== 'public') return notFound();
  const key = (await ctx.params).key.join('/');
  if (archivePool(key) !== PUBLIC_ROOT) return notFound();
  try {
    if (parseKey(key).root !== 'archive') return notFound();
  } catch {
    return notFound();
  }
  try {
    const url = await getSignedUrl(
      getS3ClientForBackend('osn'),
      new GetObjectCommand({ Bucket: getBucketNameForBackend('osn'), Key: key }),
      { expiresIn: URL_TTL_SECONDS },
    );
    // the object never changes under its key; the link does, so cache it for less than it lives
    return NextResponse.redirect(url, { status: 302, headers: { 'Cache-Control': 'public, max-age=300' } });
  } catch (err) {
    console.error('public file error:', err);
    return NextResponse.json({ error: 'Failed to resolve the file' }, { status: 500 });
  }
}

export const GET = respond;
export const HEAD = respond;

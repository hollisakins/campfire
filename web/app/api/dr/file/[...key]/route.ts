import { NextRequest, NextResponse } from 'next/server';
import { GetObjectCommand, HeadObjectCommand } from '@aws-sdk/client-s3';
import { getSignedUrl } from '@aws-sdk/s3-request-presigner';
import { getRequestPrincipal } from '@/lib/auth/identity';
import { drPagesAccess, drPagesMode } from '@/lib/dr-pages';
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
 * private pool included, is a 404.
 *
 * It follows the release pages' flag (`NEXT_PUBLIC_DR_PAGES`): open to
 * everyone when the pages are public; before that (the rehearsal modes,
 * `admin` and `all`) only to the accounts the pages admit, so the links a
 * release page shows them work, and the answer is not cached; off with the
 * pages.
 *
 * The link is signed for the method asked: a HEAD follows the redirect as a
 * HEAD, which a link signed for GET would refuse.
 */
async function respond(request: NextRequest, ctx: { params: Promise<{ key: string[] }> }) {
  const notFound = () => NextResponse.json({ error: 'Not found' }, { status: 404 });
  const mode = drPagesMode();
  if (mode === 'off') return notFound();
  if (mode !== 'public') {
    const principal = await getRequestPrincipal();
    const access = drPagesAccess(mode, {
      signedIn: principal !== null,
      isAdmin: principal?.access.isAdmin ?? false,
      isLinkAccount: principal?.access.isLinkAccount ?? false,
    });
    if (access !== 'show') return notFound();
  }
  const key = (await ctx.params).key.join('/');
  if (archivePool(key) !== PUBLIC_ROOT) return notFound();
  try {
    if (parseKey(key).root !== 'archive') return notFound();
  } catch {
    return notFound();
  }
  try {
    const target = { Bucket: getBucketNameForBackend('osn'), Key: key };
    const url = await getSignedUrl(
      getS3ClientForBackend('osn'),
      request.method === 'HEAD' ? new HeadObjectCommand(target) : new GetObjectCommand(target),
      { expiresIn: URL_TTL_SECONDS },
    );
    // The object never changes under its key; the link does, so cache it for
    // less than it lives. The file is public data, so a shared cache may hold
    // the redirect once the pages are public; before that it depends on who asks.
    return NextResponse.redirect(url, {
      status: 302,
      headers: { 'Cache-Control': mode === 'public' ? 'public, max-age=300' : 'private, no-store'},
    });
  } catch (err) {
    console.error('public file error:', err);
    return NextResponse.json({ error: 'Failed to resolve the file' }, { status: 500 });
  }
}

export const GET = respond;
export const HEAD = respond;

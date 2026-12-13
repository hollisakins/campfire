import { NextRequest, NextResponse } from 'next/server';
import { GetObjectCommand, HeadObjectCommand } from '@aws-sdk/client-s3';
import { getSignedUrl } from '@aws-sdk/s3-request-presigner';
import { authenticateApiRequest } from '@/lib/api-auth';
import { getRequestPrincipal } from '@/lib/auth/identity';
import { drPagesAccess, drPagesMode } from '@/lib/dr-pages';
import { archivePool, parseKey, PUBLIC_ROOT } from '@/lib/layout';
import { RELEASE_SIGN_IN_ERROR, releaseDataSignedOut } from '@/lib/server/release-data';
import { getBucketNameForBackend, getS3ClientForBackend } from '@/lib/storage';

export const runtime = 'nodejs';

const URL_TTL_SECONDS = 3600;

/**
 * GET /api/dr/file/public/<sha256>/<relpath>
 *
 * A file of the archive's public pool: a redirect to a short-lived link in
 * the object store. This is what a release's file list and `download.sh`
 * reach through the download host (`download.campfire-jwst.org/public/…`
 * redirects here), and what a field release's browser shows.
 *
 * No database read of the file: the key decides. Only a well-formed key
 * under `public/` is answered, and that prefix holds nothing but files that
 * were public when a release froze them (the byte pass is its only writer
 * and `dr_bytes_mark` refuses anything else there). Any other key, the
 * private pool included, is a 404.
 *
 * It follows the release pages' flag (`NEXT_PUBLIC_DR_PAGES`): off with the
 * pages; before they are public (the rehearsal modes, `admin` and `all`)
 * only for the accounts the pages admit (a 404 for anyone else). Where they
 * are public a file is a release's data, so it needs an account unless the
 * database serves a release's data signed out (`release_data_signed_out()`,
 * `releaseDataSignedOut`): a signed-out request is a 401 while it does not.
 * An account is the cookie session (the links a release page shows) or a
 * bearer credential (`authenticateApiRequest`: an API key or access token,
 * what a script or the publish checks send); a credential that is sent must
 * be valid. The redirect is cached by a shared cache only while the files
 * are served signed out.
 *
 * The link is signed for the method asked: a HEAD follows the redirect as a
 * HEAD, which a link signed for GET would refuse.
 */
async function respond(request: NextRequest, ctx: { params: Promise<{ key: string[] }> }) {
  const notFound = () => NextResponse.json({ error: 'Not found' }, { status: 404 });
  const noStore = { 'Cache-Control': 'private, no-store' };
  const mode = drPagesMode();
  if (mode === 'off') return notFound();
  let signedIn: boolean;
  if (request.headers.get('authorization')) {
    const principal = await authenticateApiRequest(request);
    if (!principal) return NextResponse.json({ error: 'Invalid or missing authentication' }, { status: 401, headers: noStore });
    signedIn = true;
    if (drPagesAccess(mode, { signedIn, isAdmin: principal.access.isAdmin, isLinkAccount: false }) !== 'show') return notFound();
  } else {
    const principal = await getRequestPrincipal();
    signedIn = principal !== null;
    const access = drPagesAccess(mode, {
      signedIn,
      isAdmin: principal?.access.isAdmin ?? false,
      isLinkAccount: principal?.access.isLinkAccount ?? false,
    });
    if (access !== 'show') return notFound();
  }
  const signedOutOpen = mode === 'public' && (await releaseDataSignedOut());
  if (!signedIn && !signedOutOpen) {
    return NextResponse.json({ error: RELEASE_SIGN_IN_ERROR }, { status: 401, headers: noStore });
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
    // less than it lives. A shared cache may hold the redirect only while the
    // files are served signed out; otherwise it depends on who asks.
    return NextResponse.redirect(url, {
      status: 302,
      headers: { 'Cache-Control': signedOutOpen ? 'public, max-age=300' : 'private, no-store', Vary: 'Cookie, Authorization' },
    });
  } catch (err) {
    console.error('public file error:', err);
    return NextResponse.json({ error: 'Failed to resolve the file' }, { status: 500 });
  }
}

export const GET = respond;
export const HEAD = respond;

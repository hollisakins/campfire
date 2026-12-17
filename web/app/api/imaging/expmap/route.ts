import { NextRequest, NextResponse } from 'next/server';
import { GetObjectCommand } from '@aws-sdk/client-s3';
import { getRequestIdentity } from '@/lib/auth/identity';
import { isImagingInstrument } from '@/lib/imaging-instruments';
import { parseKey } from '@/lib/layout';
import { frontUrlFor, frontUrlsForResolved } from '@/lib/server/cdn-front';
import { listReleaseMembersIn, resolveArchived, type ReleaseMember } from '@/lib/server/dr-files';
import { getBucketNameForBackend, getS3ClientForBackend, type DataBackend } from '@/lib/storage';

export const runtime = 'nodejs';

const NAME = /^[a-z0-9][a-z0-9_-]{0,63}$/;
const TAG = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;

/**
 * GET /api/imaging/expmap?field=<field>&instrument=<token>&filter=<filter>[&tag=<release>][&resolve=1]
 *
 * One filter's exposure-map image (`<instrument>_expmap_plot`), for the
 * coverage panel of the field's page, which reads its pixels.
 *
 * `resolve=1` (the panel's first call) answers JSON `{ url }`: a
 * content-addressed url on the delivery front, which the browser can read
 * (CORS) and the edge caches. `url` is null when the front is not configured;
 * the panel then asks again without `resolve` and the bytes (a few to a few
 * hundred kB) stream through here, because the object store sends no CORS
 * header and page JavaScript cannot read a signed link.
 *
 * The key is found server-side as the caller: the live file from
 * `storage_objects`, a release's from its manifest (both under RLS), never
 * from the request.
 */
export async function GET(request: NextRequest) {
  const { user, supabase } = await getRequestIdentity();
  if (!user) return new Response('Unauthorized', { status: 401 });

  const q = request.nextUrl.searchParams;
  const field = q.get('field') ?? '', instrument = q.get('instrument') ?? '', filter = q.get('filter') ?? '';
  const tag = q.get('tag');
  if (!NAME.test(field) || !NAME.test(filter) || !isImagingInstrument(instrument) || (tag !== null && !TAG.test(tag))) {
    return new Response('Bad Request', { status: 400 });
  }
  const productType = `${instrument}_expmap_plot`;

  let backend: DataBackend = 'osn';
  let key: string | null = null;
  let archived: ReleaseMember | null = null;
  try {
    if (tag) {
      const members = await listReleaseMembersIn(supabase, tag, { components: [`${instrument}/${field}`], productTypes: [productType] });
      const member = members.find((m) => {
        try { return parseKey(m.storageKey).scope.filt === filter; } catch { return false; }
      });
      if (member) { key = member.archiveKey; backend = member.backend; archived = member; }
    } else {
      const { data } = await supabase
        .from('storage_objects')
        .select('storage_key, backend')
        .eq('field', field).eq('filter', filter).eq('product_type', productType).eq('status', 'active')
        .order('storage_key').limit(1).maybeSingle();
      if (data) { key = data.storage_key; backend = data.backend === 'r2' ? 'r2' : 'osn'; }
    }
    if (!key) return new Response('Not Found', { status: 404 });

    if (q.get('resolve') === '1') {
      let url: string | null;
      if (archived) {
        const resolved = (await resolveArchived([archived])).get(key);
        url = resolved ? (await frontUrlsForResolved([key], [resolved])).get(key) ?? null : null;
      } else {
        url = await frontUrlFor(key);
      }
      // A front url is good for at least a presign window (6 h).
      return NextResponse.json({ url }, { headers: { 'Cache-Control': 'private, max-age=3600', Vary: 'Cookie' } });
    }

    const obj = await getS3ClientForBackend(backend).send(
      new GetObjectCommand({ Bucket: getBucketNameForBackend(backend), Key: key }),
    );
    if (!obj.Body) return new Response('Not Found', { status: 404 });
    const headers: Record<string, string> = {
      'Content-Type': 'image/png',
      // The file changes only on a redeploy; a release's never does.
      'Cache-Control': tag ? 'private, max-age=86400' : 'private, max-age=300',
      Vary: 'Cookie',
    };
    if (obj.ContentLength != null) headers['Content-Length'] = String(obj.ContentLength);
    return new Response(obj.Body.transformToWebStream(), { status: 200, headers });
  } catch (err: unknown) {
    const e = err as { $metadata?: { httpStatusCode?: number }; name?: string };
    if (e?.name === 'NoSuchKey' || e?.$metadata?.httpStatusCode === 404) return new Response('Not Found', { status: 404 });
    console.error('expmap image error:', err);
    return new Response('Internal Error', { status: 500 });
  }
}

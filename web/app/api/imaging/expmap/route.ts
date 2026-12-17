import { NextRequest } from 'next/server';
import { GetObjectCommand } from '@aws-sdk/client-s3';
import { getRequestIdentity } from '@/lib/auth/identity';
import { isImagingInstrument } from '@/lib/imaging-instruments';
import { parseKey } from '@/lib/layout';
import { listReleaseMembersIn } from '@/lib/server/dr-files';
import { getBucketNameForBackend, getS3ClientForBackend, type DataBackend } from '@/lib/storage';

export const runtime = 'nodejs';

const NAME = /^[a-z0-9][a-z0-9_-]{0,63}$/;
const TAG = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;

/**
 * GET /api/imaging/expmap?field=<field>&instrument=<token>&filter=<filter>[&tag=<release>]
 *
 * The bytes of one filter's exposure-map image (`<instrument>_expmap_plot`),
 * for the coverage panel of the field's page, which reads its pixels: the
 * object store sends no CORS header, so page JavaScript cannot read a signed
 * link. The file is a few to a few hundred kB.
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
  let bucket: string | null = null;
  let key: string | null = null;
  try {
    if (tag) {
      const members = await listReleaseMembersIn(supabase, tag, { components: [`${instrument}/${field}`], productTypes: [productType] });
      const member = members.find((m) => {
        try { return parseKey(m.storageKey).scope.filt === filter; } catch { return false; }
      });
      if (member) { key = member.archiveKey; backend = member.backend; bucket = member.bucket; }
    } else {
      const { data } = await supabase
        .from('storage_objects')
        .select('storage_key, backend')
        .eq('field', field).eq('filter', filter).eq('product_type', productType).eq('status', 'active')
        .order('storage_key').limit(1).maybeSingle();
      if (data) { key = data.storage_key; backend = data.backend === 'r2' ? 'r2' : 'osn'; }
    }
    if (!key) return new Response('Not Found', { status: 404 });

    const obj = await getS3ClientForBackend(backend).send(
      new GetObjectCommand({ Bucket: bucket ?? getBucketNameForBackend(backend), Key: key }),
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

import { NextRequest, NextResponse } from 'next/server';
import { getRequestPrincipal } from '@/lib/auth/identity';
import { newestRelease } from '@/lib/server/newest-release';
import { pageIn } from '@/lib/server/page-in';
import { catalogPage, imagingField } from '@/lib/sources/same-page';
import { LIVE_SOURCE, sourceOf, type CatalogSource } from '@/lib/sources/source';

export const runtime = 'nodejs';

export interface CatalogPageResponse {
  /** The page's address in the source asked for; null when it has no such page. */
  href: string | null;
}

/**
 * GET /api/catalog/page?to=<source>&path=<pathname>&query=<its query>
 *
 * Where the page at `path` is in another catalog. `to` is a source's key
 * (`live`, `release:<tag>`, `snapshot:<tag>`: the version menu), or `newest`:
 * for an account that does not read the live catalog, the newest release that
 * has the page (lib/sources/same-page.ts), a field's imaging page included.
 */
export async function GET(request: NextRequest) {
  const answer = (href: string | null) =>
    NextResponse.json({ href } satisfies CatalogPageResponse, { headers: { 'Cache-Control': 'private, no-store' } });
  const principal = await getRequestPrincipal();
  if (!principal) return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });

  const q = request.nextUrl.searchParams;
  const [to, path, query] = [q.get('to') ?? '', q.get('path') ?? '', q.get('query') ?? ''];
  const page = catalogPage(path);
  try {
    let source: CatalogSource | null;
    if (to === 'newest') {
      if (principal.access.canReadLive) return answer(null);
      const field = imagingField(path);
      if (field) return answer((await newestRelease({ field }))?.base ?? null);
      source = page && await newestRelease();
    } else {
      const [kind, tag] = to.split(':', 2);
      source = to === 'live' ? LIVE_SOURCE : sourceOf(kind, tag ?? '');
      if (!source) return NextResponse.json({ error: 'Unknown catalog' }, { status: 400 });
    }
    return answer(page && source ? await pageIn(source, page, query) : null);
  } catch (err) {
    console.error('Error in GET /api/catalog/page:', err);
    return NextResponse.json({ error: 'Internal server error' }, { status: 500 });
  }
}

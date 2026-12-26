import 'server-only';

import { getRequestIdentity, getRequestPrincipal } from '@/lib/auth/identity';
import { releaseScope } from '@/lib/dr-releases';
import { drPagesAccess, drPagesMode } from '@/lib/dr-pages';
import { listReleases, releaseBrowsable } from '@/lib/server/dr-releases';
import { releaseDataReadable } from '@/lib/server/release-data';
import { LIVE_SOURCE, releaseSource, type CatalogSource } from '@/lib/sources/source';

/**
 * The catalog the map draws over its imagery, by who is looking. The imagery
 * is the same for everyone and needs no account.
 *
 *   an account that reads live     the live catalog
 *   anyone who reads release data  the newest published spectroscopic release
 *   anyone else                    nothing (null): imagery only
 */
export async function mapSource(): Promise<CatalogSource | null> {
  const principal = await getRequestPrincipal();
  if (principal?.access.canReadLive) return LIVE_SOURCE;
  const signedIn = principal !== null;
  const pages = drPagesAccess(drPagesMode(), { signedIn, isAdmin: false, isLinkAccount: principal?.access.isLinkAccount ?? false });
  if (pages !== 'show' || !(await releaseDataReadable(signedIn))) return null;

  try {
    const { supabase } = await getRequestIdentity();
    for (const release of await listReleases(supabase, { publishedOnly: true })) {
      if (release.state !== 'published' || releaseScope(release) !== 'nirspec') continue;
      if (await releaseBrowsable(supabase, release.tag)) return releaseSource(release.tag);
    }
  } catch (err) {
    console.error('map source:', err); // the imagery still shows
  }
  return null;
}

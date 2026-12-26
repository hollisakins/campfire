import 'server-only';

import { getRequestIdentity, getRequestPrincipal } from '@/lib/auth/identity';
import { releaseScope } from '@/lib/dr-releases';
import { drPagesAccess, drPagesMode } from '@/lib/dr-pages';
import { listReleases, releaseBrowsable } from '@/lib/server/dr-releases';
import { releaseDataReadable } from '@/lib/server/release-data';
import { LIVE_SOURCE, releaseSource, type CatalogSource } from '@/lib/sources/source';

/**
 * The newest published release a viewer without the live catalog can browse:
 * the spectroscopic one, or one field's imaging. Null for a viewer who reads
 * no release data, and when the releases cannot be read.
 */
export async function newestRelease(of: 'nirspec' | { field: string } = 'nirspec'): Promise<CatalogSource | null> {
  const principal = await getRequestPrincipal();
  const signedIn = principal !== null;
  const pages = drPagesAccess(drPagesMode(), {
    signedIn, isAdmin: principal?.access.isAdmin ?? false, isLinkAccount: principal?.access.isLinkAccount ?? false,
  });
  if (pages !== 'show' || !(await releaseDataReadable(signedIn))) return null;

  try {
    const { supabase } = await getRequestIdentity();
    for (const release of await listReleases(supabase, { publishedOnly: true })) {
      if (release.state !== 'published') continue;
      if (of === 'nirspec') {
        if (releaseScope(release) === 'nirspec' && await releaseBrowsable(supabase, release.tag)) return releaseSource(release.tag);
      } else if (releaseScope(release) === 'imaging' && release.field === of.field) {
        return releaseSource(release.tag);
      }
    }
  } catch (err) {
    console.error('newest release:', err);
  }
  return null;
}

/**
 * The catalog the map draws over its imagery, by who is looking: the live
 * catalog for an account that reads it, the newest spectroscopic release for
 * anyone else who reads release data, else nothing. The imagery is the same
 * for everyone and needs no account.
 */
export async function mapSource(): Promise<CatalogSource | null> {
  const principal = await getRequestPrincipal();
  return principal?.access.canReadLive ? LIVE_SOURCE : newestRelease();
}

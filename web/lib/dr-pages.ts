/**
 * The data-release pages flag.
 *
 * `NEXT_PUBLIC_DR_PAGES`:
 *   unset / anything else  pages 404 for everyone, no nav entry
 *   admin                  admins only (the rehearsal week)
 *   all                    every signed-in account
 *   public                 everyone, signed in or not: a published release is
 *                          public
 *
 * Next inlines NEXT_PUBLIC_* at build time, so the nav entry and the pages
 * agree within one deployment. No directive: importable from both sides.
 */
export type DrPagesMode = 'off' | 'admin' | 'all' | 'public';

export function parseDrPagesMode(value: string | undefined | null): DrPagesMode {
  const v = (value ?? '').trim().toLowerCase();
  return v === 'admin' || v === 'all' || v === 'public' ? v : 'off';
}

export function drPagesMode(): DrPagesMode {
  return parseDrPagesMode(process.env.NEXT_PUBLIC_DR_PAGES);
}

export interface DrPagesViewer {
  signedIn: boolean;
  isAdmin: boolean;
}

/**
 * The viewer of the release pages for a request's access context (null signed
 * out). A share link reads a release as a signed-out visitor does: its page,
 * not its data (the dr_* policies and release_data_schema do the same).
 */
export function drPagesViewer(access: { isAdmin: boolean; isLinkAccount: boolean } | null | undefined): DrPagesViewer {
  const signedIn = !!access && !access.isLinkAccount;
  return { signedIn, isAdmin: signedIn && access.isAdmin };
}

/** What a viewer gets: the pages, a sign-in prompt, or a 404. */
export function drPagesAccess(
  mode: DrPagesMode,
  viewer: DrPagesViewer,
): 'show' | 'sign-in' | 'not-found' {
  if (mode === 'off') return 'not-found';
  if (mode === 'admin') return viewer.signedIn && viewer.isAdmin ? 'show' : 'not-found';
  if (mode === 'public') return 'show';
  return viewer.signedIn ? 'show' : 'sign-in';
}

/** Whether the nav offers a Releases link to this viewer. */
export function drPagesInNav(mode: DrPagesMode, viewer: DrPagesViewer): boolean {
  return drPagesAccess(mode, viewer) === 'show';
}

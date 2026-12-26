/** Where signing in returns to: the `redirect` parameter of /login and /signup. */

const AUTH_PAGES = ['/login', '/signup', '/welcome'];
const isAuthPage = (path: string) => AUTH_PAGES.some((p) => path === p || path.startsWith(`${p}?`) || path.startsWith(`${p}/`));

/** The page to open after signing in. Only a path of this origin (no open
 *  redirect), and not a sign-in page (no loop); else the home page. */
export function safeReturnTo(param: string | null, origin: string): string {
  if (!param) return '/';
  try {
    const url = new URL(param, origin);
    if (url.origin !== origin) return '/';
    const path = `${url.pathname}${url.search}${url.hash}`;
    // "//evil.com" (from redirect=https://<this-host>//evil.com) leaves the origin.
    if (path.startsWith('//') || isAuthPage(path)) return '/';
    return path;
  } catch {
    return '/';
  }
}

/** /login or /signup, remembering `target` when there is a page to return to. */
export function withReturnTo(page: '/login' | '/signup', target: string | null): string {
  if (!target || target === '/' || isAuthPage(target)) return page;
  return `${page}?redirect=${encodeURIComponent(target)}`;
}

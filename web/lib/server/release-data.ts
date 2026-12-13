import 'server-only';

import { drPagesMode } from '@/lib/dr-pages';
import { createServiceClient } from '@/lib/supabase/service';

/**
 * Whether the data of a published release needs an account.
 *
 * A release's page (its row, written page, docs, errata, counts, citation)
 * follows the pages flag (`NEXT_PUBLIC_DR_PAGES`): signed out where it is
 * `public`. Its data (its browser, object pages, tables, file lists, the
 * bundle, every file, and the release API) is the database's switch,
 * `release_data_signed_out()` (supabase/schemas/functions.sql), the same one
 * its policies and `release_query` read for `anon`: false, the data needs a
 * signed-in account (any account reads a release's public data); true, it is
 * served signed out too. Reopening it is that one line; nothing here changes.
 *
 * The answer is memoized per instance for a minute, and a failed read is
 * "needs an account" (never cached).
 */
const TTL_MS = 60_000;
let memo: { value: boolean; at: number } | null = null;

export async function releaseDataSignedOut(): Promise<boolean> {
  if (memo && Date.now() - memo.at < TTL_MS) return memo.value;
  const { data, error } = await createServiceClient().rpc('release_data_signed_out');
  if (error) {
    console.error('release_data_signed_out failed:', error.message);
    return false;
  }
  memo = { value: data === true, at: Date.now() };
  return memo.value;
}

/** For tests: forget the memoized switch. */
export function resetReleaseDataMemo(): void {
  memo = null;
}

/**
 * Whether a viewer the release pages admit reads the release's data: a
 * signed-in account always; a signed-out visitor where the pages are public
 * and the switch is open.
 */
export async function releaseDataReadable(signedIn: boolean): Promise<boolean> {
  if (signedIn) return true;
  return drPagesMode() === 'public' && (await releaseDataSignedOut());
}

/** The body of a 401 for a signed-out request for a release's data. */
export const RELEASE_SIGN_IN_ERROR = 'Sign in to access the data of this release.';

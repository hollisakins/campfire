import type { SupabaseClient } from '@supabase/supabase-js';
import type { Database } from '@/lib/supabase/database.types';

/** Whether this session may read the live catalog (can_read_live()), or null
 *  when the database did not say in time: pages wait for this, signed out too. */
export async function readLiveAccess(db: SupabaseClient<Database>, timeoutMs = 4_000): Promise<boolean | null> {
  const { data } = await db.rpc('can_read_live').abortSignal(AbortSignal.timeout(timeoutMs));
  return typeof data === 'boolean' ? data : null;
}

/** This browser's last answer, which app/layout.tsx reads too. No answer is a
 *  no: a page then offers what everybody has. */
const LAST = 'campfire-live';
export const lastLiveAccess = (): boolean => {
  try { return localStorage.getItem(LAST) === '1'; } catch { return false; /* storage is off */ }
};
export const rememberLiveAccess = (live: boolean | null) => {
  try {
    if (live === null) localStorage.removeItem(LAST);
    else localStorage.setItem(LAST, live ? '1' : '0');
  } catch { /* storage is off */ }
};

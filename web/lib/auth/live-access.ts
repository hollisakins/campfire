import type { SupabaseClient } from '@supabase/supabase-js';
import type { Database } from '@/lib/supabase/database.types';

/** Whether this session may read the live catalog (can_read_live()), or null
 *  when the database did not say in time: pages wait for this, signed out too. */
export async function readLiveAccess(db: SupabaseClient<Database>, timeoutMs = 4_000): Promise<boolean | null> {
  const { data } = await db.rpc('can_read_live').abortSignal(AbortSignal.timeout(timeoutMs));
  return typeof data === 'boolean' ? data : null;
}

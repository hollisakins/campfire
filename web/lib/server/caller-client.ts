import 'server-only';

import { createClient as createSupabaseClient, type SupabaseClient } from '@supabase/supabase-js';
import { generateSupabaseToken } from '@/lib/auth/tokens';
import { serverSupabaseUrl } from '@/lib/supabase/url';
import type { Database } from '@/lib/supabase/database.types';

/**
 * A Supabase client that acts as a bearer caller of `/api/v1`: the anon key
 * with a short-lived session token for that user (the token the device flow
 * also hands the CLI, `generateSupabaseToken`). Row-level security applies
 * exactly as it does to the same account in the portal, so a route that
 * reads through it needs no scoping of its own. Never pass it a user the
 * request did not authenticate (`authenticateApiRequest`).
 */
export async function callerClient(userId: string): Promise<SupabaseClient<Database>> {
  const { token } = await generateSupabaseToken(userId);
  return createSupabaseClient<Database>(serverSupabaseUrl(), process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY!, {
    auth: { autoRefreshToken: false, persistSession: false },
    global: { headers: { Authorization: `Bearer ${token}` } },
  });
}

// Server-side Supabase setup

import { createServerClient } from '@supabase/ssr';
import { cookies } from 'next/headers';
import type { Database } from "./database.types";
import { publicSupabaseCookieName, serverSupabaseUrl } from '@/lib/supabase/url';

// The service-role client lives in ./service (no next/headers import) and is
// re-exported here for the many existing call sites.
export { createServiceClient } from './service';

export const createClient = async () => {
  const cookieStore = await cookies();
  const supabaseUrl = serverSupabaseUrl();
  const supabaseAnonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY!;

  return createServerClient<Database>(supabaseUrl, supabaseAnonKey, {
    // The cookie is named after the PUBLIC url (the browser wrote it), not
    // after whatever url this client transports over.
    cookieOptions: { name: publicSupabaseCookieName() },
    cookies: {
      getAll() {
        return cookieStore.getAll();
      },
      setAll(cookiesToSet) {
        try {
          cookiesToSet.forEach(({ name, value, options }) =>
            cookieStore.set(name, value, options)
          );
        } catch {
          // Called from a Server Component, which cannot write cookies.
          // Safe to ignore: middleware.ts refreshes the session cookie
          // before the render, so this only fires on a stale token that
          // middleware did not see (perf T2-B, #505).
        }
      },
    },
  });
};

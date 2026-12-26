import type { Database } from '@/lib/supabase/database.types';

type Profile = Pick<
  Database['public']['Tables']['user_profiles']['Row'],
  'is_internal' | 'is_admin' | 'is_group_account' | 'is_link_account'
>;

/** Whether an account may comment and edit tags: every internal one, except a
 *  shared login, whose comments would have no author. Mirrors
 *  account_may_comment() (supabase/schemas/functions.sql), which decides. */
export function mayComment(profile: Partial<Profile> | null | undefined): boolean {
  return !!profile && (!!profile.is_internal || !!profile.is_admin)
    && !profile.is_group_account && !profile.is_link_account;
}

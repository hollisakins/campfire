SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- Internal accounts comment and tag, so an account that signed up by itself no
-- longer starts as one (20261225010001 made every account internal). Internal
-- are the accounts someone was asked to give: made before registration opened
-- (2026-06-25) or invited since, given an access code, a member of a
-- proprietary program, an inspector, an admin or a group login.
UPDATE public.user_profiles p SET is_internal = false
WHERE p.is_internal
  AND NOT (COALESCE(p.is_admin, false) OR COALESCE(p.can_inspect, false)
           OR COALESCE(p.is_group_account, false) OR p.is_link_account)
  AND NOT EXISTS (SELECT 1 FROM public.user_program_access a WHERE a.user_id = p.user_id)
  AND NOT EXISTS (SELECT 1 FROM public.code_redemptions c WHERE c.user_id = p.user_id)
  AND NOT EXISTS (
    SELECT 1 FROM auth.users u
    WHERE u.id = p.user_id
      AND (u.created_at < '2026-06-25' OR u.invited_at IS NOT NULL
           OR EXISTS (SELECT 1 FROM public.pending_invites i
                      WHERE lower(i.email) = lower(u.email) AND i.accepted_at IS NOT NULL)));

-- A group login is read-only (user_profiles_group_account_readonly).
UPDATE public.user_profiles SET can_inspect = false, is_admin = false
WHERE is_group_account AND (can_inspect OR is_admin);

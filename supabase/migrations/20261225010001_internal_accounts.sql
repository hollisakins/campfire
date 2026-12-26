SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- Every account that exists today keeps reading the live catalog when
-- live_needs_internal() is turned on. Accounts made after this start without it.
UPDATE public.user_profiles SET is_internal = true WHERE NOT is_link_account AND NOT is_internal;

-- A public program needs no grant, and from here on none is stored
-- (skip_public_program_grant, drop_public_program_grants).
DELETE FROM public.user_program_access a
USING public.programs p
WHERE p.program_slug = a.program_slug AND p.is_public;

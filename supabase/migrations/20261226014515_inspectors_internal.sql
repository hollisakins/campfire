SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- The rule of inspector_is_internal() for the accounts that already may inspect.
UPDATE public.user_profiles SET is_internal = true WHERE can_inspect AND NOT is_internal;

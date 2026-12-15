SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- The old release browsing is gone: a request no longer selects a release
-- with the X-Campfire-DR header (a release is read from its own schema,
-- rel_<tag>, a snapshot from snap_<tag>). Unregister the PostgREST
-- pre-request hook here, before the next migration drops its function
-- (dr_request_context): a registered hook that does not exist fails every
-- Data API request. Role settings are not part of the declarative schema,
-- so this is hand-written, like the migration that registered it
-- (20261015190500_p6b2_pre_request_hook.sql).
ALTER ROLE authenticator RESET pgrst.db_pre_request;
NOTIFY pgrst, 'reload config';

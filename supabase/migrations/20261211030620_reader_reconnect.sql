SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- The public SQL login's search_path changed in 20261211030610
-- (catalog, public). A role setting applies to new backends only, and the
-- pooler's DISCARD ALL restores the path a backend started with, so pooled
-- backends would keep the old path and fail unqualified queries until they
-- age out (up to the pooler's server lifetime). Ending them here, in a
-- transaction after the one that changed the setting, makes the pooler open
-- fresh ones. Hand-authored: it changes no schema.
--
-- Where the migration role may not signal backends, this warns instead of
-- failing the deploy: restart the reader pooler by hand in that case.
DO $$
DECLARE
  n integer;
BEGIN
  SELECT count(*) INTO n
  FROM (
    SELECT pg_terminate_backend(pid)
    FROM pg_stat_activity
    WHERE usename = 'campfire_reader' AND pid <> pg_backend_pid()
  ) t;
  RAISE NOTICE 'campfire_reader backends ended: %', n;
EXCEPTION WHEN insufficient_privilege THEN
  RAISE WARNING 'could not end campfire_reader backends (%); restart the reader pooler', SQLERRM;
END $$;

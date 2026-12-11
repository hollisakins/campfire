SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- Hand-authored: a role is a cluster object pg-delta does not track
-- (supabase/roles.sql creates the same role for the local stack and the
-- shadow database; keep the two in step). Idempotent.

-- campfire_release_owner: owns the sealed index schema of each data release
-- (rel_<tag>, built by dr_index_begin / dr_index_seal from the release's
-- files). No login, no privileges of its own: nobody connects as the owner of
-- published tables. postgres hands a schema to it at the seal and drops it on
-- a rebuild, so it holds the role with SET and INHERIT; the role needs CREATE
-- on the database to be given a schema.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'campfire_release_owner') THEN
    CREATE ROLE campfire_release_owner NOLOGIN NOINHERIT NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION;
  END IF;
END $$;
DO $$
BEGIN
  IF current_user <> 'postgres' THEN
    GRANT campfire_release_owner TO postgres WITH ADMIN OPTION, INHERIT TRUE, SET TRUE;
  ELSIF NOT pg_has_role('postgres', 'campfire_release_owner', 'SET') THEN
    GRANT campfire_release_owner TO postgres WITH INHERIT TRUE, SET TRUE;
  END IF;
  EXECUTE format('GRANT CREATE ON DATABASE %I TO campfire_release_owner', current_database());
END $$;

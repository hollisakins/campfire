-- Guard: remove_observation_storage_rows drops only the named observation's
-- live registry rows for the given keys, and only for an admin.
--
-- `campfire deploy remove` deletes an observation's stored bytes one batch at
-- a time and then calls this with exactly that batch's keys. Rows of another
-- observation, archive rows, and keys not passed must survive.
--
-- Run locally:
--   eval "$(supabase status -o env | grep '^DB_URL=')"
--   psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_remove_storage_rows.sql
BEGIN;

INSERT INTO auth.users (id, email) VALUES
  ('00000000-0000-0000-0000-0000000f3c01', 'zzz-rs-admin@test.invalid'),
  ('00000000-0000-0000-0000-0000000f3c02', 'zzz-rs-user@test.invalid');
INSERT INTO user_profiles (user_id, username, full_name, is_admin, is_link_account, can_comment, can_inspect) VALUES
  ('00000000-0000-0000-0000-0000000f3c01', 'zzz-rs-admin', 'ZZZ RS Admin', true,  false, true, true),
  ('00000000-0000-0000-0000-0000000f3c02', 'zzz-rs-user',  'ZZZ RS User',  false, false, true, true);

INSERT INTO programs (program_slug, program_name, is_public) VALUES ('zzz_rs_p', 'RS', true);
INSERT INTO observations (observation, program_slug, jwst_program_id, field) VALUES
  ('zzz_rs_obs', 'zzz_rs_p', 9404, 'zzz_rs_field'),
  ('zzz_rs_other', 'zzz_rs_p', 9404, 'zzz_rs_field');

INSERT INTO storage_objects (backend, bucket, storage_key, root, status, content_hash, size_bytes,
                             content_type, product_type, program_slug, observation) VALUES
  ('osn', 'data', 'data/products/nirspec/zzz_rs_obs/a_spec.fits', 'live', 'active', 'sha256:a', 1, 'application/fits', 'nirspec_spec', 'zzz_rs_p', 'zzz_rs_obs'),
  ('osn', 'data', 'data/products/nirspec/zzz_rs_obs/b_spec.fits', 'live', 'active', 'sha256:b', 1, 'application/fits', 'nirspec_spec', 'zzz_rs_p', 'zzz_rs_obs'),
  ('osn', 'data', 'data/products/nirspec/zzz_rs_obs/c_spec.fits', 'live', 'active', 'sha256:c', 1, 'application/fits', 'nirspec_spec', 'zzz_rs_p', 'zzz_rs_obs'),
  ('osn', 'data', 'archive/sha256a/data/products/nirspec/zzz_rs_obs/a_spec.fits', 'archive', 'archived', 'sha256:a', 1, 'application/fits', 'nirspec_spec', 'zzz_rs_p', 'zzz_rs_obs'),
  ('osn', 'data', 'data/products/nirspec/zzz_rs_other/a_spec.fits', 'live', 'active', 'sha256:o', 1, 'application/fits', 'nirspec_spec', 'zzz_rs_p', 'zzz_rs_other');

CREATE OR REPLACE FUNCTION pg_temp.zzz_as(p_uid text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  PERFORM set_config('request.jwt.claims', json_build_object('sub', p_uid, 'role', 'authenticated')::text, true);
END $$;
GRANT EXECUTE ON FUNCTION pg_temp.zzz_as(text) TO authenticated, anon;

-- 1. Not callable by anon; refused for a non-admin.
DO $$
BEGIN
  IF has_function_privilege('anon', 'public.remove_observation_storage_rows(text, text[])', 'EXECUTE') THEN
    RAISE EXCEPTION 'anon can call remove_observation_storage_rows';
  END IF;
END $$;
SET LOCAL ROLE authenticated;
SELECT pg_temp.zzz_as('00000000-0000-0000-0000-0000000f3c02');
DO $$
BEGIN
  PERFORM remove_observation_storage_rows('zzz_rs_obs', ARRAY['data/products/nirspec/zzz_rs_obs/a_spec.fits']);
  RAISE EXCEPTION 'non-admin was allowed';
EXCEPTION WHEN insufficient_privilege THEN NULL;
END $$;

-- 2. Admin: only the passed keys of the named observation's live rows go.
--    The archive copy of a, other's key, and the unpassed c survive.
SELECT pg_temp.zzz_as('00000000-0000-0000-0000-0000000f3c01');
DO $$
DECLARE n integer;
BEGIN
  n := remove_observation_storage_rows('zzz_rs_obs', ARRAY[
    'data/products/nirspec/zzz_rs_obs/a_spec.fits',
    'data/products/nirspec/zzz_rs_obs/b_spec.fits',
    'archive/sha256a/data/products/nirspec/zzz_rs_obs/a_spec.fits',
    'data/products/nirspec/zzz_rs_other/a_spec.fits']);
  IF n <> 2 THEN
    RAISE EXCEPTION 'expected 2 rows removed, got %', n;
  END IF;
  -- idempotent: a re-run after a crash removes nothing more
  n := remove_observation_storage_rows('zzz_rs_obs', ARRAY['data/products/nirspec/zzz_rs_obs/a_spec.fits']);
  IF n <> 0 THEN
    RAISE EXCEPTION 'expected 0 rows on re-run, got %', n;
  END IF;
END $$;
RESET ROLE;
DO $$
BEGIN
  IF (SELECT count(*) FROM storage_objects WHERE observation IN ('zzz_rs_obs', 'zzz_rs_other')) <> 3 THEN
    RAISE EXCEPTION 'wrong survivors: %', (SELECT array_agg(storage_key ORDER BY storage_key)
      FROM storage_objects WHERE observation IN ('zzz_rs_obs', 'zzz_rs_other'));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM storage_objects WHERE root = 'archive' AND observation = 'zzz_rs_obs') THEN
    RAISE EXCEPTION 'archive row was removed';
  END IF;
END $$;

SELECT 'check_remove_storage_rows: ok' AS result;

ROLLBACK;

-- The deploy changelog (`deployments.changelog`, NIRCam field releases phase 4).
--
-- Asserts: the column takes text of 1..2000 characters or NULL and nothing
-- else; an admin can set it on an existing deployment and a viewer cannot;
-- every signed-in account reads it (the field page lists it); and
-- get_admin_deployments returns it.
--
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_deploy_changelog.sql
BEGIN;

INSERT INTO fields (field) VALUES ('zzz_cl_field');
INSERT INTO deployments (id, field, status, published_at) VALUES
  (990001, 'zzz_cl_field', 'published', now()),
  (990002, 'zzz_cl_field', 'published', now());

DO $$
DECLARE
  ok boolean;
  n int;
  v text;
  admin_id uuid := (SELECT user_id FROM user_profiles WHERE is_admin ORDER BY user_id LIMIT 1);
  viewer_id uuid := (SELECT user_id FROM user_profiles WHERE NOT is_admin ORDER BY user_id LIMIT 1);
BEGIN
  IF admin_id IS NULL OR viewer_id IS NULL THEN
    RAISE EXCEPTION 'FAIL: the seed has no admin or no non-admin account';
  END IF;

  -- 1. the length rule: empty and over-long entries are refused, NULL is fine
  BEGIN
    UPDATE deployments SET changelog = '' WHERE id = 990001; ok := true;
  EXCEPTION WHEN check_violation THEN ok := false; END;
  IF ok THEN RAISE EXCEPTION 'FAIL: an empty changelog was stored'; END IF;
  BEGIN
    UPDATE deployments SET changelog = repeat('x', 2001) WHERE id = 990001; ok := true;
  EXCEPTION WHEN check_violation THEN ok := false; END;
  IF ok THEN RAISE EXCEPTION 'FAIL: a 2001-character changelog was stored'; END IF;
  UPDATE deployments SET changelog = repeat('x', 2000) WHERE id = 990001;
  UPDATE deployments SET changelog = NULL WHERE id = 990001;

  -- 2. an admin sets it on an existing deployment (the deploy writes it after
  --    the mosaic plan, by update)
  PERFORM set_config('request.jwt.claims',
                     json_build_object('sub', admin_id, 'role', 'authenticated')::text, true);
  SET LOCAL ROLE authenticated;
  UPDATE deployments SET changelog = 'F444W re-reduced' WHERE id = 990001;
  GET DIAGNOSTICS n = ROW_COUNT;
  IF n <> 1 THEN RAISE EXCEPTION 'FAIL: an admin could not set the changelog (% rows)', n; END IF;

  -- 3. get_admin_deployments returns it
  SELECT changelog INTO v FROM get_admin_deployments(NULL, 'nircam', 'id', 'desc', 1, 200) WHERE id = 990001;
  IF v IS DISTINCT FROM 'F444W re-reduced' THEN
    RAISE EXCEPTION 'FAIL: get_admin_deployments returned changelog %', v;
  END IF;
  RESET ROLE;

  -- 4. a viewer reads it and cannot write it
  PERFORM set_config('request.jwt.claims',
                     json_build_object('sub', viewer_id, 'role', 'authenticated')::text, true);
  SET LOCAL ROLE authenticated;
  SELECT changelog INTO v FROM deployments WHERE id = 990001;
  IF v IS DISTINCT FROM 'F444W re-reduced' THEN
    RAISE EXCEPTION 'FAIL: a viewer read changelog %', v;
  END IF;
  UPDATE deployments SET changelog = 'defaced' WHERE id = 990001;
  GET DIAGNOSTICS n = ROW_COUNT;
  IF n <> 0 THEN RAISE EXCEPTION 'FAIL: a viewer rewrote the changelog'; END IF;
  RESET ROLE;

  RAISE NOTICE 'check_deploy_changelog: ok';
END $$;

ROLLBACK;

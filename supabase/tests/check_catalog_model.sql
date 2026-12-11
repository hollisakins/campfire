-- =============================================================================
-- Catalog model version: catalog_model_version and the deploy lease's check
-- =============================================================================
-- The live catalog states the version of its tables, and a deploy lease
-- refuses a writer built for another major, so that a writer from before a
-- breaking change stops at the lease instead of failing on a column it does
-- not know. This guard pins:
--   1. catalog_model_version answers one row of two non-negative integers,
--      and authenticated and service_role may call it (the API reads it for
--      signed-out callers of /api/v1/version);
--   2. begin_deploy_scope admits a writer that states the database's major;
--   3. it refuses one that states another major, with SQLSTATE CF426, a
--      message that starts 'catalog_model_mismatch:' and both majors in DETAIL,
--      and takes no lease;
--   4. a writer that states nothing is admitted while the major is 0 and
--      refused once it is not.
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_catalog_model.sql
\set ON_ERROR_STOP on
BEGIN;

SELECT set_config('request.jwt.claims', '{"role":"service_role"}', true);

-- The lease call, answering 'ok' or the error's state, message and detail.
CREATE FUNCTION pg_temp.zzz_begin(p_key text, p_major integer) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE v_state text; v_msg text; v_detail text;
BEGIN
  PERFORM public.begin_deploy_scope('observation', p_key, NULL, 'guard', false, p_major);
  RETURN 'ok';
EXCEPTION WHEN OTHERS THEN
  GET STACKED DIAGNOSTICS v_state = RETURNED_SQLSTATE, v_msg = MESSAGE_TEXT, v_detail = PG_EXCEPTION_DETAIL;
  RETURN v_state || ' | ' || v_msg || ' | ' || COALESCE(v_detail, '');
END $$;

DO $$
DECLARE
  n int;
  v_major int;
  v_minor int;
  r text;
BEGIN
  -- 1. one row, two non-negative integers, callable by the API's roles.
  SELECT count(*) INTO n FROM public.catalog_model_version();
  IF n <> 1 THEN RAISE EXCEPTION 'catalog_model_version answers % rows, not 1', n; END IF;
  SELECT major, minor INTO v_major, v_minor FROM public.catalog_model_version();
  IF v_major IS NULL OR v_minor IS NULL OR v_major < 0 OR v_minor < 0 THEN
    RAISE EXCEPTION 'catalog_model_version answers (%, %)', v_major, v_minor;
  END IF;
  IF NOT (has_function_privilege('authenticated', 'public.catalog_model_version()', 'EXECUTE')
          AND has_function_privilege('service_role', 'public.catalog_model_version()', 'EXECUTE')) THEN
    RAISE EXCEPTION 'authenticated and service_role must be able to call catalog_model_version';
  END IF;

  -- 2. a writer that states the database's major takes the lease.
  r := pg_temp.zzz_begin('zzz_model_same', v_major);
  IF r <> 'ok' THEN RAISE EXCEPTION 'a writer stating major % was refused: %', v_major, r; END IF;

  -- 3. another major is refused, says why, and takes no lease.
  r := pg_temp.zzz_begin('zzz_model_other', v_major + 1);
  IF r NOT LIKE 'CF426 | catalog_model_mismatch:%' THEN
    RAISE EXCEPTION 'a writer stating major % was not refused as a mismatch: %', v_major + 1, r;
  END IF;
  IF (split_part(r, ' | ', 3)::json ->> 'server_major')::int <> v_major
     OR (split_part(r, ' | ', 3)::json ->> 'client_major')::int <> v_major + 1 THEN
    RAISE EXCEPTION 'the refusal does not carry both majors: %', r;
  END IF;
  SELECT count(*) INTO n FROM deploy_scope_state WHERE scope_key = 'zzz_model_other';
  IF n <> 0 THEN RAISE EXCEPTION 'a refused writer left a deploy_scope_state row'; END IF;

  -- 4. a writer that states nothing: admitted at major 0, refused above it.
  r := pg_temp.zzz_begin('zzz_model_unstated', NULL);
  IF v_major = 0 AND r <> 'ok' THEN
    RAISE EXCEPTION 'a writer stating no major was refused at major 0: %', r;
  END IF;
  IF v_major > 0 AND r NOT LIKE 'CF426 | catalog_model_mismatch:%' THEN
    RAISE EXCEPTION 'a writer stating no major was admitted at major %: %', v_major, r;
  END IF;

  RAISE NOTICE 'check_catalog_model: ok (model %.%)', v_major, v_minor;
END $$;

ROLLBACK;

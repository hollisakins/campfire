-- Guard: the filter options a session gets list only the observations of
-- programs it reads. mv_filter_options holds every program's published
-- observations and an observation's name tells that a proprietary program
-- observed, and where; sessions read it through get_filter_options() and
-- have no grant on the matview itself.
--
-- Run locally:
--   eval "$(supabase status -o env | grep '^DB_URL=')"
--   psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_filter_options_scoping.sql
BEGIN;

CREATE FUNCTION pg_temp.zzz_as(p_role text, p_uid uuid, p_sql text) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE v text;
BEGIN
  PERFORM set_config('request.jwt.claims', json_build_object('sub', p_uid, 'role', p_role)::text, true);
  EXECUTE format('SET LOCAL ROLE %I', p_role);
  EXECUTE p_sql INTO v;
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '', true);
  RETURN v;
EXCEPTION WHEN OTHERS THEN
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '', true);
  RETURN 'ERR: ' || SQLERRM;
END $$;

DO $$
DECLARE
  usr uuid := (SELECT id FROM auth.users WHERE email = 'user@campfire.dev');
  adm uuid := (SELECT id FROM auth.users WHERE email = 'admin@campfire.dev');
  obj integer;
  got text;
  ask constant text := $q$SELECT array_to_string(observations, ',') FROM public.get_filter_options(ARRAY['zzz_fo_pub','zzz_fo_prop'])$q$;
BEGIN
  IF usr IS NULL OR adm IS NULL THEN RAISE EXCEPTION 'FO 0: the seed users are missing'; END IF;

  INSERT INTO programs (program_slug, program_name, is_public) VALUES
    ('zzz_fo_pub',  'Filter Options Test Public',  true),
    ('zzz_fo_prop', 'Filter Options Test Private', false);
  INSERT INTO observations (observation, program_slug, jwst_program_id, field) VALUES
    ('fo_obs_pub',  'zzz_fo_pub',  9991, 'zzz_fo_field'),
    ('fo_obs_prop', 'zzz_fo_prop', 9992, 'zzz_fo_field');
  INSERT INTO objects (object_name, field, ra, dec, n_targets, n_spectra, programs, gratings, observations, max_snr, max_exposure_time)
  VALUES ('TEST-FO', 'zzz_fo_field', 150.0, 2.0, 2, 2, ARRAY['zzz_fo_prop','zzz_fo_pub'], ARRAY['PRISM'],
          ARRAY['fo_obs_prop','fo_obs_pub'], 10.0, 1000.0)
  RETURNING object_id INTO obj;
  INSERT INTO targets (target_name, field, ra, dec, program_slug, observation, object_id) VALUES
    ('test-fo-pub',  'zzz_fo_field', 150.0, 2.0, 'zzz_fo_pub',  'fo_obs_pub',  obj),
    ('test-fo-prop', 'zzz_fo_field', 150.0, 2.0, 'zzz_fo_prop', 'fo_obs_prop', obj);
  INSERT INTO spectra (target_name, grating, fits_path, signal_to_noise, exposure_time, deploy_status) VALUES
    ('test-fo-pub',  'PRISM', '/tmp/fo_pub_prism.fits',  10.0, 1000.0, 'published'),
    ('test-fo-prop', 'PRISM', '/tmp/fo_prop_prism.fits', 10.0, 1000.0, 'published');
  REFRESH MATERIALIZED VIEW public.mv_filter_options;

  IF NOT (SELECT observations @> ARRAY['fo_obs_pub','fo_obs_prop'] FROM public.mv_filter_options) THEN
    RAISE EXCEPTION 'FO 0: the matview does not hold the fixture observations (the guard would test nothing)';
  END IF;

  -- 1. a direct database session is trusted with the programs it passes
  IF (SELECT array_to_string(observations, ',') FROM public.get_filter_options(ARRAY['zzz_fo_pub'])) <> 'fo_obs_pub' THEN
    RAISE EXCEPTION 'FO 1: the observations are not those of the programs passed';
  END IF;
  IF (SELECT cardinality(fields) = 0 OR cardinality(gratings) = 0 FROM public.get_filter_options(ARRAY['zzz_fo_pub'])) THEN
    RAISE EXCEPTION 'FO 1: fields or gratings are empty';
  END IF;

  -- 2. a session asking for a program it does not read gets only its own
  got := pg_temp.zzz_as('authenticated', usr, ask);
  IF got IS DISTINCT FROM 'fo_obs_pub' THEN
    RAISE EXCEPTION 'FO 2: a user without access to the proprietary program got "%"', got;
  END IF;
  -- with a grant, both
  INSERT INTO user_program_access (user_id, program_slug) VALUES (usr, 'zzz_fo_prop');
  got := pg_temp.zzz_as('authenticated', usr, ask);
  IF got IS DISTINCT FROM 'fo_obs_prop,fo_obs_pub' THEN
    RAISE EXCEPTION 'FO 2: a user with access to the proprietary program got "%"', got;
  END IF;
  -- an admin reads every program
  got := pg_temp.zzz_as('authenticated', adm, ask);
  IF got IS DISTINCT FROM 'fo_obs_prop,fo_obs_pub' THEN
    RAISE EXCEPTION 'FO 2: an admin got "%"', got;
  END IF;

  -- 3. the matview itself is closed to sessions, the function to anon
  IF has_table_privilege('authenticated', 'public.mv_filter_options', 'SELECT')
     OR has_table_privilege('anon', 'public.mv_filter_options', 'SELECT') THEN
    RAISE EXCEPTION 'FO 3: a session can read mv_filter_options directly';
  END IF;
  IF has_function_privilege('anon', 'public.get_filter_options(text[])', 'EXECUTE')
     OR NOT has_function_privilege('authenticated', 'public.get_filter_options(text[])', 'EXECUTE') THEN
    RAISE EXCEPTION 'FO 3: get_filter_options has the wrong grants';
  END IF;
  got := pg_temp.zzz_as('anon', NULL, ask);
  IF got NOT LIKE 'ERR:%' THEN
    RAISE EXCEPTION 'FO 3: anon called get_filter_options and got "%"', got;
  END IF;

  RAISE NOTICE 'OK: filter options list only the observations of programs the caller reads';
END $$;

ROLLBACK;

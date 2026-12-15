-- =============================================================================
-- pointings: the table follows observations.pointings
-- =============================================================================
-- observations.pointings (jsonb) is what the deploy writes; the pointings
-- table is that value as rows, with a data release's column names, kept in
-- step by sync_observation_pointings. This guard pins:
--   1. every observation in the database has exactly the rows its jsonb gives
--      (the migration's backfill and the seed);
--   2. an insert, a rewrite, a shorter list, NULL and a value that is not an
--      array each leave exactly the rows of the new value; each key lands in
--      its column; the footprint is the 32 numbers in order, or NULL when the
--      outline is not that shape; an element with no known key gives a row of
--      NULLs;
--   3. writing the same value again rewrites nothing;
--   4. deleting the observation deletes its pointings;
--   5. signed-in accounts can read the table but not write it.
-- Visibility (a pointing is readable iff its observation is) is in
-- check_access_matrix.sql and check_reader_role.sql.
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_pointings.sql
\set ON_ERROR_STOP on
BEGIN;

DO $$
DECLARE
  n int;
  r record;
  fp jsonb := '[[[1,2],[3,4],[5,6],[7,8]],[[9,10],[11,12],[13,14],[15,16]],[[17,18],[19,20],[21,22],[23,24]],[[25,26],[27,28],[29,30],[31,32]]]';
  full_p jsonb;
  x xid;
BEGIN
  -- 1. the whole database agrees with the jsonb.
  SELECT count(*) INTO n FROM (
    (SELECT to_jsonb(p) FROM public.pointings p
     EXCEPT ALL
     SELECT to_jsonb(q) FROM public.observations o
            CROSS JOIN LATERAL public.pointings_from_jsonb(o.observation, o.pointings) q)
    UNION ALL
    (SELECT to_jsonb(q) FROM public.observations o
            CROSS JOIN LATERAL public.pointings_from_jsonb(o.observation, o.pointings) q
     EXCEPT ALL
     SELECT to_jsonb(p) FROM public.pointings p)) d;
  IF n <> 0 THEN RAISE EXCEPTION 'pointings and observations.pointings differ in % row(s)', n; END IF;

  INSERT INTO programs (program_slug, program_name, is_public) VALUES ('zzz_pt_prog', 'Pointings Guard', true);
  INSERT INTO fields (field) VALUES ('zzz_pt_field');

  -- 2a. insert with two pointings: every key in its column.
  full_p := jsonb_build_object(
    'msametid', 7, 'msametfl', 'jw_msa.fits', 'visit_ids', '["001","002"]'::jsonb,
    'jwst_program', 1234, 'jwst_obs_ids', '["020"]'::jsonb,
    'ra_center', 150.5, 'dec_center', 2.25, 'pa_aper', 71.5,
    'gratings', '["PRISM","G395M"]'::jsonb, 'filters', '["CLEAR"]'::jsonb,
    'n_exposures', 6, 'n_dithers', 3, 'exptime_total', 1969.5,
    'date_obs_start', '2025-06-21', 'date_obs_end', '2025-06-25', 'footprint', fp);
  INSERT INTO observations (observation, program_slug, jwst_program_id, field, pointings)
  VALUES ('zzz_pt_obs', 'zzz_pt_prog', 1234, 'zzz_pt_field', jsonb_build_array(full_p, '{"msametid": 8}'::jsonb));

  SELECT count(*) INTO n FROM pointings WHERE observation = 'zzz_pt_obs';
  IF n <> 2 THEN RAISE EXCEPTION 'insert: expected 2 pointings, got %', n; END IF;
  SELECT * INTO r FROM pointings WHERE observation = 'zzz_pt_obs' AND pointing_id = 1;
  IF r.msa_metadata_id <> 7 OR r.msa_metadata_file <> 'jw_msa.fits' OR r.visit_ids <> ARRAY['001','002']
     OR r.jwst_program_id <> 1234 OR r.jwst_observation_ids <> ARRAY['020']
     OR r.ra <> 150.5 OR r.dec <> 2.25 OR r.position_angle <> 71.5
     OR r.gratings <> ARRAY['PRISM','G395M'] OR r.filters <> ARRAY['CLEAR']
     OR r.n_exposures <> 6 OR r.n_dithers <> 3 OR r.exposure_time <> 1969.5
     OR r.date_obs_start <> '2025-06-21' OR r.date_obs_end <> '2025-06-25' THEN
    RAISE EXCEPTION 'insert: a key did not land in its column: %', to_jsonb(r);
  END IF;
  IF r.footprint IS DISTINCT FROM (SELECT array_agg(g::double precision ORDER BY g) FROM generate_series(1, 32) g) THEN
    RAISE EXCEPTION 'insert: footprint is not the 32 numbers in order: %', r.footprint;
  END IF;
  SELECT * INTO r FROM pointings WHERE observation = 'zzz_pt_obs' AND pointing_id = 2;
  IF r.msa_metadata_id <> 8 OR r.visit_ids IS NOT NULL OR r.footprint IS NOT NULL OR r.ra IS NOT NULL THEN
    RAISE EXCEPTION 'insert: a missing key is not NULL: %', to_jsonb(r);
  END IF;

  -- 3. the same value again rewrites nothing (the rows keep their xmin).
  SELECT xmin INTO x FROM pointings WHERE observation = 'zzz_pt_obs' AND pointing_id = 1;
  UPDATE observations SET pointings = pointings WHERE observation = 'zzz_pt_obs';
  IF (SELECT xmin FROM pointings WHERE observation = 'zzz_pt_obs' AND pointing_id = 1) <> x THEN
    RAISE EXCEPTION 'an unchanged value rewrote the rows';
  END IF;
  -- nor does an update of another column
  UPDATE observations SET data_subdir = 'zzz' WHERE observation = 'zzz_pt_obs';
  IF (SELECT count(*) FROM pointings WHERE observation = 'zzz_pt_obs') <> 2 THEN
    RAISE EXCEPTION 'an update of another column changed the rows';
  END IF;

  -- 2b. a rewrite to a shorter list, with a footprint that is not 4 x 4 x 2
  -- and an element with no known key.
  UPDATE observations SET pointings = '[{"msametid": 9, "footprint": [[[1,2],[3,4]]]}]' WHERE observation = 'zzz_pt_obs';
  SELECT count(*) INTO n FROM pointings WHERE observation = 'zzz_pt_obs';
  SELECT * INTO r FROM pointings WHERE observation = 'zzz_pt_obs' AND pointing_id = 1;
  IF n <> 1 OR r.msa_metadata_id <> 9 OR r.footprint IS NOT NULL THEN
    RAISE EXCEPTION 'rewrite: expected one pointing 9 with no footprint, got % row(s): %', n, to_jsonb(r);
  END IF;
  UPDATE observations SET pointings = '[{"zzz": true}]' WHERE observation = 'zzz_pt_obs';
  SELECT count(*) INTO n FROM pointings WHERE observation = 'zzz_pt_obs' AND pointing_id = 1 AND msa_metadata_id IS NULL;
  IF n <> 1 THEN RAISE EXCEPTION 'an element with no known key did not give a row of NULLs'; END IF;

  -- 2c. not an array, then NULL: no rows.
  UPDATE observations SET pointings = '{"msametid": 1}' WHERE observation = 'zzz_pt_obs';
  IF (SELECT count(*) FROM pointings WHERE observation = 'zzz_pt_obs') <> 0 THEN
    RAISE EXCEPTION 'a value that is not an array left rows';
  END IF;
  UPDATE observations SET pointings = jsonb_build_array(full_p) WHERE observation = 'zzz_pt_obs';
  UPDATE observations SET pointings = NULL WHERE observation = 'zzz_pt_obs';
  IF (SELECT count(*) FROM pointings WHERE observation = 'zzz_pt_obs') <> 0 THEN
    RAISE EXCEPTION 'NULL left rows';
  END IF;

  -- 4. deleting the observation deletes its pointings.
  UPDATE observations SET pointings = jsonb_build_array(full_p) WHERE observation = 'zzz_pt_obs';
  DELETE FROM observations WHERE observation = 'zzz_pt_obs';
  IF (SELECT count(*) FROM pointings WHERE observation = 'zzz_pt_obs') <> 0 THEN
    RAISE EXCEPTION 'deleting the observation left its pointings';
  END IF;

  -- 5. signed-in accounts read, and do not write.
  IF NOT has_table_privilege('authenticated', 'public.pointings', 'SELECT')
     OR has_table_privilege('authenticated', 'public.pointings', 'INSERT')
     OR has_table_privilege('authenticated', 'public.pointings', 'UPDATE')
     OR has_table_privilege('authenticated', 'public.pointings', 'DELETE')
     OR has_table_privilege('anon', 'public.pointings', 'SELECT') THEN
    RAISE EXCEPTION 'pointings grants: authenticated must hold SELECT only, anon nothing';
  END IF;

  RAISE NOTICE 'check_pointings: ok';
END $$;

ROLLBACK;

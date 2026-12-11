-- =============================================================================
-- compute_object_redshift_auto: the redshift and the spectrum it is taken from
-- =============================================================================
-- compute_object_redshift_auto sets objects.redshift_auto and, with it,
-- objects.redshift_auto_spectrum_id (the spectra.spectrum_id it was taken from); a
-- data release copies both. This guard pins:
--   1. the pair, per case of the rule: a PRISM alone; a PRISM with a grating
--      that agrees within 1% in (1+z) (the grating is taken); a PRISM with a
--      grating that disagrees (the PRISM is taken); gratings only (the first
--      in priority); two PRISMs (the longer exposure); no member with an
--      automatic redshift (both NULL);
--   2. the function answers the number of objects whose redshift changed;
--   3. a run that changes nothing writes nothing;
--   4. a run that changes only the spectrum (same redshift) leaves updated_at
--      alone, since the sync carries the redshift and not the spectrum;
--   5. a signed-in inspector cannot write redshift_auto_spectrum_id.
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_object_redshift_auto.sql
\set ON_ERROR_STOP on
BEGIN;

SELECT set_config('request.jwt.claims', '{"role":"service_role"}', true);

INSERT INTO programs (program_slug, program_name, is_public) VALUES ('zzz_za_prog', 'Redshift Auto Guard', true);
INSERT INTO fields (field) VALUES ('zzz_za_field');
INSERT INTO observations (observation, program_slug, jwst_program_id, field) VALUES ('zzz_za_obs', 'zzz_za_prog', 9401, 'zzz_za_field');

INSERT INTO objects (object_name, field, ra, dec, programs, observations, has_published_spectrum) VALUES
  ('ZZZ-ZA-PRISM',    'zzz_za_field', 150.0, 2.0, ARRAY['zzz_za_prog'], ARRAY['zzz_za_obs'], true),
  ('ZZZ-ZA-REFINED',  'zzz_za_field', 150.1, 2.0, ARRAY['zzz_za_prog'], ARRAY['zzz_za_obs'], true),
  ('ZZZ-ZA-DISAGREE', 'zzz_za_field', 150.2, 2.0, ARRAY['zzz_za_prog'], ARRAY['zzz_za_obs'], true),
  ('ZZZ-ZA-GRATINGS', 'zzz_za_field', 150.3, 2.0, ARRAY['zzz_za_prog'], ARRAY['zzz_za_obs'], true),
  ('ZZZ-ZA-TWOPRISM', 'zzz_za_field', 150.4, 2.0, ARRAY['zzz_za_prog'], ARRAY['zzz_za_obs'], true),
  ('ZZZ-ZA-NONE',     'zzz_za_field', 150.5, 2.0, ARRAY['zzz_za_prog'], ARRAY['zzz_za_obs'], true);

INSERT INTO targets (target_name, field, ra, dec, program_slug, observation, object_id, has_published_spectrum)
SELECT v.tid, 'zzz_za_field', o.ra, 2.0, 'zzz_za_prog', 'zzz_za_obs', o.object_id, true
FROM (VALUES
  ('zzz-za-t-prism',    'ZZZ-ZA-PRISM'),
  ('zzz-za-t-refined',  'ZZZ-ZA-REFINED'),
  ('zzz-za-t-disagree', 'ZZZ-ZA-DISAGREE'),
  ('zzz-za-t-gratings', 'ZZZ-ZA-GRATINGS'),
  ('zzz-za-t-two-a',    'ZZZ-ZA-TWOPRISM'),
  ('zzz-za-t-two-b',    'ZZZ-ZA-TWOPRISM'),
  ('zzz-za-t-none',     'ZZZ-ZA-NONE')
) AS v(tid, oid)
JOIN objects o ON o.object_name = v.oid;

-- fits_path names the case and whether the spectrum is the one the rule takes
INSERT INTO spectra (target_name, grating, filter, fits_path, deploy_status, redshift_auto, exposure_time) VALUES
  ('zzz-za-t-prism',    'PRISM', 'CLEAR',  '/tmp/zzz_za_prism_TAKEN.fits',      'published', 1.0,   500),
  ('zzz-za-t-refined',  'PRISM', 'CLEAR',  '/tmp/zzz_za_refined_prism.fits',    'published', 2.50,  500),
  ('zzz-za-t-refined',  'G395M', 'F290LP', '/tmp/zzz_za_refined_TAKEN.fits',    'published', 2.505, 500),
  ('zzz-za-t-refined',  'G140M', 'F100LP', '/tmp/zzz_za_refined_g140m.fits',    'published', 2.504, 500),
  ('zzz-za-t-disagree', 'PRISM', 'CLEAR',  '/tmp/zzz_za_disagree_TAKEN.fits',   'published', 3.0,   500),
  ('zzz-za-t-disagree', 'G395M', 'F290LP', '/tmp/zzz_za_disagree_g395m.fits',   'published', 4.2,   500),
  ('zzz-za-t-gratings', 'G235M', 'F170LP', '/tmp/zzz_za_gratings_g235m.fits',   'published', 5.0,   900),
  ('zzz-za-t-gratings', 'G395H', 'F290LP', '/tmp/zzz_za_gratings_TAKEN.fits',   'published', 5.1,   500),
  ('zzz-za-t-two-a',    'PRISM', 'CLEAR',  '/tmp/zzz_za_two_short.fits',        'published', 6.0,   500),
  ('zzz-za-t-two-b',    'PRISM', 'CLEAR',  '/tmp/zzz_za_two_TAKEN.fits',        'published', 6.1,   900),
  ('zzz-za-t-none',     'PRISM', 'CLEAR',  '/tmp/zzz_za_none.fits',             'published', NULL,  500);

DO $$
DECLARE
  n int;
  bad text;
  t timestamptz;
  v_id int;
BEGIN
  -- 2. five objects gain a redshift.
  n := public.compute_object_redshift_auto('zzz_za_field');
  IF n <> 5 THEN RAISE EXCEPTION 'first run: expected 5 changed redshifts, got %', n; END IF;

  -- 1. each object has the redshift of the spectrum the rule takes, and names it.
  SELECT string_agg(o.object_name, ', ') INTO bad
  FROM objects o
  LEFT JOIN LATERAL (SELECT s.spectrum_id, s.redshift_auto FROM targets t JOIN spectra s ON s.target_name = t.target_name
                     WHERE t.object_id = o.object_id AND s.fits_path LIKE '%_TAKEN.fits') w ON true
  WHERE o.field = 'zzz_za_field'
    AND (o.redshift_auto IS DISTINCT FROM w.redshift_auto OR o.redshift_auto_spectrum_id IS DISTINCT FROM w.spectrum_id);
  IF bad IS NOT NULL THEN RAISE EXCEPTION 'wrong redshift or spectrum for: %', bad; END IF;
  IF (SELECT count(*) FROM objects WHERE field = 'zzz_za_field' AND redshift_auto IS NOT NULL) <> 5 THEN
    RAISE EXCEPTION 'expected 5 objects with an automatic redshift';
  END IF;

  -- 3. a second run changes nothing and writes nothing.
  UPDATE objects SET updated_at = '2020-01-01' WHERE field = 'zzz_za_field';
  n := public.compute_object_redshift_auto('zzz_za_field');
  IF n <> 0 THEN RAISE EXCEPTION 'second run: expected 0 changed redshifts, got %', n; END IF;
  IF EXISTS (SELECT 1 FROM objects WHERE field = 'zzz_za_field' AND updated_at <> '2020-01-01') THEN
    RAISE EXCEPTION 'a run that changes nothing moved updated_at';
  END IF;

  -- 4. only the spectrum changes: the stored one is cleared, as on an object
  -- from before the column; the run names it again and leaves updated_at.
  UPDATE objects SET redshift_auto_spectrum_id = NULL, updated_at = '2020-01-01' WHERE object_name = 'ZZZ-ZA-PRISM';
  n := public.compute_object_redshift_auto('zzz_za_field');
  SELECT o.updated_at, o.redshift_auto_spectrum_id INTO t, v_id FROM objects o WHERE o.object_name = 'ZZZ-ZA-PRISM';
  IF n <> 0 OR v_id IS NULL OR t <> '2020-01-01' THEN
    RAISE EXCEPTION 'spectrum-only change: changed %, spectrum %, updated_at %', n, v_id, t;
  END IF;

  -- a member's redshift moves: the object follows, and updated_at moves.
  UPDATE spectra SET redshift_auto = 1.2 WHERE fits_path = '/tmp/zzz_za_prism_TAKEN.fits';
  n := public.compute_object_redshift_auto('zzz_za_field');
  IF n <> 1 OR (SELECT redshift_auto FROM objects WHERE object_name = 'ZZZ-ZA-PRISM') <> 1.2
     OR (SELECT updated_at FROM objects WHERE object_name = 'ZZZ-ZA-PRISM') = '2020-01-01' THEN
    RAISE EXCEPTION 'a changed member redshift did not reach the object (changed %)', n;
  END IF;
END $$;

-- 5. an inspector (not an admin) cannot write the column.
INSERT INTO auth.users (id, email) VALUES ('00000000-0000-0000-0000-0000000000e7', 'zzz-za-inspector@test.invalid');
INSERT INTO user_profiles (user_id, username, full_name, is_admin, can_comment, can_inspect)
VALUES ('00000000-0000-0000-0000-0000000000e7', 'zzz-za-inspector', 'ZZZ ZA Inspector', false, true, true);

DO $$
DECLARE refused boolean := false;
BEGIN
  PERFORM set_config('request.jwt.claims',
                     '{"sub":"00000000-0000-0000-0000-0000000000e7","role":"authenticated"}', true);
  SET LOCAL ROLE authenticated;
  BEGIN
    UPDATE objects SET redshift_auto_spectrum_id = NULL WHERE object_name = 'ZZZ-ZA-REFINED';
  EXCEPTION WHEN insufficient_privilege THEN
    refused := true;
  END;
  RESET ROLE;
  IF NOT refused THEN RAISE EXCEPTION 'an inspector could write redshift_auto_spectrum_id'; END IF;
  RAISE NOTICE 'check_object_redshift_auto: ok';
END $$;

ROLLBACK;

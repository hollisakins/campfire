-- Guard: the do-not-use mark on a spectrum, and the exposure booleans.
--
--   1. An inspector sets it with a note, on a published spectrum they can see;
--      who, when and the science hash are stamped, and the change is logged.
--      Nothing else of the row is theirs to write, a new column included.
--   2. The object needs review once the marked spectrum's science hash moves,
--      at any quality and uninspected too. A redeploy of the same content, an
--      unpublished spectrum and one that is not marked do not count.
--   3. Clearing the mark, or signing the object off with it still set, ends
--      it; a sign-off confirms only the marks its user can see.
--   4. has_stuck_shutter and has_bkg_override follow exposures.
--   5. Both spectra lists return what a spectrum covers and how it was made.
--
-- Seed-independent.
--
-- Run locally:
--   psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_do_not_use.sql
BEGIN;

CREATE FUNCTION pg_temp.du_h(p text) RETURNS text LANGUAGE sql AS $$
  SELECT 'sha256:' || encode(sha256(p::bytea), 'hex') $$;

INSERT INTO programs (program_slug, program_name, is_public) VALUES
  ('zzz_du_pub', 'DU pub', true), ('zzz_du_priv', 'DU priv', false);
INSERT INTO observations (observation, program_slug, jwst_program_id, field) VALUES
  ('zzz_du_obs', 'zzz_du_pub', 9501, 'zzz_du_field'), ('zzz_du_obs_priv', 'zzz_du_priv', 9502, 'zzz_du_field');
INSERT INTO objects (object_name, field, ra, dec, programs, observations, has_published_spectrum) VALUES
  ('ZZZ-DU-A', 'zzz_du_field', 150.0, 2.0, '{zzz_du_pub}', '{zzz_du_obs}', true);
INSERT INTO targets (target_name, field, ra, dec, program_slug, observation, has_published_spectrum, object_id)
SELECT v.name, 'zzz_du_field', 150.0, 2.0, v.slug, v.obs, true, (SELECT object_id FROM objects WHERE object_name = 'ZZZ-DU-A')
FROM (VALUES ('zzz-du-1', 'zzz_du_pub', 'zzz_du_obs'), ('zzz-du-2', 'zzz_du_priv', 'zzz_du_obs_priv')) AS v(name, slug, obs);
INSERT INTO spectra (target_name, grating, fits_path, deploy_status, science_hash) VALUES
  ('zzz-du-1', 'PRISM', '/tmp/zzz_du_1_prism.fits', 'published', pg_temp.du_h('h1')),
  ('zzz-du-1', 'G395M', '/tmp/zzz_du_1_g395m.fits', 'published', pg_temp.du_h('g1')),
  ('zzz-du-1', 'G235M', '/tmp/zzz_du_1_g235m.fits', 'draft', pg_temp.du_h('d1')),
  ('zzz-du-2', 'PRISM', '/tmp/zzz_du_2_prism.fits', 'published', pg_temp.du_h('p1'));

INSERT INTO auth.users (id, email) VALUES
  ('00000000-0000-0000-0000-00000000da01', 'zzz-du-inspector@campfire.dev'),
  ('00000000-0000-0000-0000-00000000da02', 'zzz-du-viewer@campfire.dev');
INSERT INTO user_profiles (user_id, username, full_name, can_inspect) VALUES
  ('00000000-0000-0000-0000-00000000da01', 'zzz_du_inspector', 'DU Inspector', true),
  ('00000000-0000-0000-0000-00000000da02', 'zzz_du_viewer', 'DU Viewer', false)
ON CONFLICT (user_id) DO UPDATE SET full_name = EXCLUDED.full_name, can_inspect = EXCLUDED.can_inspect;

CREATE FUNCTION pg_temp.du_as(p_uid text) RETURNS void LANGUAGE sql AS $$
  SELECT set_config('request.jwt.claims',
                    CASE WHEN p_uid IS NULL THEN '' ELSE json_build_object('sub', p_uid, 'role', 'authenticated')::text END, true) $$;
CREATE FUNCTION pg_temp.du_row(p_path text) RETURNS spectra LANGUAGE sql AS $$
  SELECT s FROM spectra s WHERE s.fits_path = '/tmp/zzz_du_' || p_path || '.fits' $$;
CREATE FUNCTION pg_temp.du_flag() RETURNS boolean LANGUAGE sql AS $$
  SELECT needs_review FROM objects WHERE object_name = 'ZZZ-DU-A' $$;
GRANT EXECUTE ON FUNCTION pg_temp.du_as(text) TO authenticated;

-- ------------------------------------------------------------------ 1 (who may write what)
SET LOCAL ROLE authenticated;
SELECT pg_temp.du_as('00000000-0000-0000-0000-00000000da02');
DO $$
DECLARE n int;
BEGIN
  UPDATE spectra SET do_not_use = true WHERE target_name = 'zzz-du-1' AND grating = 'PRISM';
  GET DIAGNOSTICS n = ROW_COUNT;
  IF n <> 0 THEN RAISE EXCEPTION 'a user who cannot inspect marked a spectrum'; END IF;
END $$;

SELECT pg_temp.du_as('00000000-0000-0000-0000-00000000da01');
DO $$
DECLARE n int; stmt text;
BEGIN
  UPDATE spectra SET do_not_use = true, do_not_use_note = '  neighbor in the slit ' WHERE target_name = 'zzz-du-1' AND grating = 'PRISM';
  GET DIAGNOSTICS n = ROW_COUNT;
  IF n <> 1 THEN RAISE EXCEPTION 'an inspector could not mark a visible published spectrum'; END IF;
  UPDATE spectra SET do_not_use = true WHERE target_name = 'zzz-du-2' OR deploy_status = 'draft';
  GET DIAGNOSTICS n = ROW_COUNT;
  IF n <> 0 THEN RAISE EXCEPTION 'an inspector marked % proprietary or draft spectra', n; END IF;
  FOREACH stmt IN ARRAY ARRAY['do_not_use_by = ''someone''', 'do_not_use_at = ''2020-01-01''', 'do_not_use_hash = ''other''',
                              'do_not_use_hash = NULL', 'wave_min = 1', 'extraction = ''x''', 'exposures = ''[]''',
                              'has_stuck_shutter = true', 'science_hash = ''h2''', 'dq_flags = 1', 'fits_path = ''x''',
                              'do_not_use = false, redshift_auto = 1'] LOOP
    BEGIN
      EXECUTE format('UPDATE spectra SET %s WHERE target_name = ''zzz-du-1'' AND grating = ''PRISM''', stmt);
      RAISE EXCEPTION 'an inspector could set %', stmt;
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
  END LOOP;
END $$;
RESET ROLE;

DO $$
DECLARE r spectra := pg_temp.du_row('1_prism'); before timestamptz;
BEGIN
  IF (r.do_not_use, r.do_not_use_note, r.do_not_use_by, r.do_not_use_hash)
     IS DISTINCT FROM (true, 'neighbor in the slit', 'DU Inspector', pg_temp.du_h('h1')) OR r.do_not_use_at IS NULL THEN
    RAISE EXCEPTION 'the mark is not stamped: % % % % %', r.do_not_use, r.do_not_use_note, r.do_not_use_by, r.do_not_use_hash, r.do_not_use_at;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM flag_audit_log WHERE spectrum_id = r.spectrum_id AND field_name = 'do_not_use'
                 AND old_value = 0 AND new_value = 1 AND user_id = '00000000-0000-0000-0000-00000000da01') THEN
    RAISE EXCEPTION 'setting the mark is not in the history';
  END IF;
  IF pg_temp.du_flag() THEN RAISE EXCEPTION 'marking a spectrum must not badge its object'; END IF;
  -- an incremental sync finds the row by updated_at
  PERFORM pg_temp.du_as(NULL);
  UPDATE spectra SET updated_at = '2020-01-01' WHERE target_name = 'zzz-du-1';
  UPDATE spectra SET do_not_use = true WHERE target_name = 'zzz-du-1' AND grating = 'G395M';
  UPDATE spectra SET wave_min = 0.6 WHERE target_name = 'zzz-du-1' AND grating = 'PRISM';
  SELECT min(updated_at) INTO before FROM spectra WHERE target_name = 'zzz-du-1' AND deploy_status = 'published';
  IF before < now() THEN RAISE EXCEPTION 'the mark or the coverage did not move updated_at'; END IF;
  UPDATE spectra SET do_not_use = false WHERE target_name = 'zzz-du-1' AND grating = 'G395M';
  RAISE NOTICE 'OK 1: inspectors set the mark and its note and nothing else; it is stamped and logged';
END $$;

-- ------------------------------------------------------------------ 2, 3 (review)
DO $$
DECLARE r spectra; q int;
BEGIN
  -- the same content again, and another spectrum's new content: nothing
  UPDATE spectra SET science_hash = pg_temp.du_h('h1'), file_hash = 'f2' WHERE fits_path = '/tmp/zzz_du_1_prism.fits';
  UPDATE spectra SET science_hash = pg_temp.du_h('g2') WHERE fits_path = '/tmp/zzz_du_1_g395m.fits';
  IF pg_temp.du_flag() THEN RAISE EXCEPTION 'a rerun without a change, or an unmarked spectrum, badged'; END IF;
  -- a marked draft does not count either
  UPDATE spectra SET do_not_use = true WHERE fits_path = '/tmp/zzz_du_1_g235m.fits';
  UPDATE spectra SET science_hash = pg_temp.du_h('d2') WHERE fits_path = '/tmp/zzz_du_1_g235m.fits';
  IF pg_temp.du_flag() THEN RAISE EXCEPTION 'a marked draft badged'; END IF;

  -- new content of the marked spectrum: uninspected, then every quality
  UPDATE spectra SET science_hash = pg_temp.du_h('h2') WHERE fits_path = '/tmp/zzz_du_1_prism.fits';
  IF NOT pg_temp.du_flag() THEN RAISE EXCEPTION 'a changed marked spectrum must badge an uninspected object'; END IF;
  FOR q IN 1..4 LOOP
    UPDATE objects SET redshift_quality = q, last_inspected_at = clock_timestamp() WHERE object_name = 'ZZZ-DU-A';
    r := pg_temp.du_row('1_prism');
    IF pg_temp.du_flag() OR NOT r.do_not_use OR r.do_not_use_hash <> r.science_hash OR r.do_not_use_by IS NULL THEN
      RAISE EXCEPTION 'a sign-off (q%) must confirm the mark and clear the badge', q;
    END IF;
    UPDATE spectra SET science_hash = pg_temp.du_h('h2-' || q) WHERE fits_path = '/tmp/zzz_du_1_prism.fits';
    IF NOT pg_temp.du_flag() THEN RAISE EXCEPTION 'a changed marked spectrum must badge at quality %', q; END IF;
  END LOOP;
  -- and going back to the content that was marked ends it
  UPDATE spectra SET science_hash = pg_temp.du_h('h2-3') WHERE fits_path = '/tmp/zzz_du_1_prism.fits';
  IF pg_temp.du_flag() THEN RAISE EXCEPTION 'the content that was marked must not badge'; END IF;

  -- clearing the mark takes its stamps along and ends the review
  UPDATE spectra SET science_hash = pg_temp.du_h('h3') WHERE fits_path = '/tmp/zzz_du_1_prism.fits';
  IF NOT pg_temp.du_flag() THEN RAISE EXCEPTION 'precondition: badge'; END IF;
  UPDATE spectra SET do_not_use = false WHERE fits_path = '/tmp/zzz_du_1_prism.fits';
  r := pg_temp.du_row('1_prism');
  IF pg_temp.du_flag() OR num_nonnulls(r.do_not_use_note, r.do_not_use_by, r.do_not_use_at, r.do_not_use_hash) > 0 THEN
    RAISE EXCEPTION 'clearing the mark must clear its note and stamps, and the badge';
  END IF;

  -- a sign-off confirms what its user can see: not the proprietary spectrum
  UPDATE spectra SET do_not_use = true WHERE fits_path IN ('/tmp/zzz_du_1_prism.fits', '/tmp/zzz_du_2_prism.fits');
  UPDATE spectra SET science_hash = pg_temp.du_h('h4') WHERE fits_path IN ('/tmp/zzz_du_1_prism.fits', '/tmp/zzz_du_2_prism.fits');
END $$;

SET LOCAL ROLE authenticated;
SELECT pg_temp.du_as('00000000-0000-0000-0000-00000000da01');
UPDATE objects SET redshift_quality = 4, last_inspected_at = clock_timestamp() WHERE object_name = 'ZZZ-DU-A';
RESET ROLE;
DO $$
BEGIN
  IF (pg_temp.du_row('1_prism')).do_not_use_hash IS DISTINCT FROM pg_temp.du_h('h4') THEN RAISE EXCEPTION 'an inspector''s sign-off must confirm the mark'; END IF;
  IF (pg_temp.du_row('2_prism')).do_not_use_hash IS DISTINCT FROM pg_temp.du_h('p1') OR NOT pg_temp.du_flag() THEN
    RAISE EXCEPTION 'a sign-off confirmed a mark on a spectrum its user cannot see';
  END IF;
  RAISE NOTICE 'OK 2-3: a marked spectrum''s new content needs review at any quality, until the mark is cleared or confirmed';
END $$;
SELECT pg_temp.du_as(NULL);

-- ------------------------------------------------------------------ 4 (exposures)
DO $$
DECLARE r spectra;
BEGIN
  UPDATE spectra SET exposures = '[{"name": "a", "stuck": [], "bkg_override": false}, {"name": "b", "stuck": [2], "bkg_override": false}]'
   WHERE fits_path = '/tmp/zzz_du_1_prism.fits';
  r := pg_temp.du_row('1_prism');
  IF (r.has_stuck_shutter, r.has_bkg_override) IS DISTINCT FROM (true, false) THEN RAISE EXCEPTION 'stuck shutter not derived'; END IF;
  UPDATE spectra SET exposures = '[{"name": "a", "stuck": [], "bkg": [], "bkg_override": true}]', has_stuck_shutter = true
   WHERE fits_path = '/tmp/zzz_du_1_prism.fits';
  r := pg_temp.du_row('1_prism');
  IF (r.has_stuck_shutter, r.has_bkg_override) IS DISTINCT FROM (false, true) THEN RAISE EXCEPTION 'background override not derived'; END IF;
  UPDATE spectra SET exposures = NULL WHERE fits_path = '/tmp/zzz_du_1_prism.fits';
  r := pg_temp.du_row('1_prism');
  IF num_nonnulls(r.has_stuck_shutter, r.has_bkg_override) > 0 THEN RAISE EXCEPTION 'no exposure list must read as unknown'; END IF;
  RAISE NOTICE 'OK 4: has_stuck_shutter and has_bkg_override follow the exposure list';
END $$;

-- ------------------------------------------------------------------ 5 (the lists' rows)
DO $$
DECLARE
  want jsonb := '{"wave_min": 0.6, "wave_max": 5.3, "gap_min": 3.1, "gap_max": 3.2, "extraction": "optimal", "has_stuck_shutter": true, "has_bkg_override": false}';
  unknown jsonb := '{"wave_min": null, "extraction": null, "has_stuck_shutter": null, "has_bkg_override": null}';
  lists jsonb[];
  got jsonb;
BEGIN
  UPDATE spectra SET wave_min = 0.6, wave_max = 5.3, gap_min = 3.1, gap_max = 3.2, extraction = 'optimal',
                     exposures = '[{"name": "a", "stuck": [2], "bkg_override": false}]'
   WHERE fits_path = '/tmp/zzz_du_1_prism.fits';
  lists := ARRAY[
    (SELECT g.targets FROM public.get_filtered_spectra_paginated(ARRAY['zzz_du_pub'], p_page_size := 100) g),
    (SELECT g.targets FROM public.catalog_query_spectra('{"col": "program_slug", "op": "eq", "v": "zzz_du_pub"}', ARRAY['zzz_du_pub'], p_page_size := 100) g)];
  FOREACH got IN ARRAY lists LOOP
    IF NOT (SELECT bool_and(e -> 'spectra' -> 0 @> CASE e -> 'spectra' -> 0 ->> 'grating' WHEN 'PRISM' THEN want ELSE unknown END)
              FROM jsonb_array_elements(got) e) OR jsonb_array_length(got) <> 2 THEN
      RAISE EXCEPTION 'a spectra list lacks what a spectrum covers: %', got;
    END IF;
  END LOOP;
  RAISE NOTICE 'OK 5: both spectra lists return the wavelength range, the gap, the extraction and the exposure booleans';
END $$;

ROLLBACK;

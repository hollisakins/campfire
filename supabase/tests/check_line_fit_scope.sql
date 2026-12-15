-- Guard: line_fits.program_slug / observation follow the parent spectrum (#730).
--
-- The line filter, the Line S/N columns and line sync gate on
-- line_fits.program_slug. When that column came from the deploying machine's
-- summary ECSV, a summary written before a program merge stamped every JADES
-- fit with a retired private slug, and non-admins lost every JADES line. This
-- asserts the column is (a) taken from the spectrum whatever the client sent,
-- (b) cascaded when the target's program changes (targets -> spectra ->
-- line_fits), (c) in agreement with its spectrum on every row, and (d) that a
-- non-admin's line filter finds a fit a deploy sent with a wrong private slug.
--
-- Run locally:
--   eval "$(supabase status -o env | grep '^DB_URL=')"
--   psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_line_fit_scope.sql
BEGIN;

INSERT INTO programs (program_slug, program_name, is_public) VALUES
  ('zzz_lfsc_pub',     'Line-fit Scope Public',     true),
  ('zzz_lfsc_pub2',    'Line-fit Scope Public 2',   true),
  ('zzz_lfsc_retired', 'Line-fit Scope Retired',    false);

INSERT INTO fields (field) VALUES ('zzz_lfsc_field');

INSERT INTO observations (observation, program_slug, jwst_program_id, field) VALUES
  ('zzz_lfsc_obs',  'zzz_lfsc_pub',  9301, 'zzz_lfsc_field'),
  ('zzz_lfsc_obs2', 'zzz_lfsc_pub2', 9302, 'zzz_lfsc_field');

INSERT INTO auth.users (id, email) VALUES
  ('00000000-0000-0000-0000-0000000000d2', 'zzz-lfsc-user@test.invalid');
INSERT INTO user_profiles (user_id, username, full_name, is_admin, can_comment, can_inspect) VALUES
  ('00000000-0000-0000-0000-0000000000d2', 'zzz-lfsc-user', 'ZZZ LFSC User', false, true, true);

INSERT INTO objects (object_name, field, ra, dec, programs, observations, has_published_spectrum) VALUES
  ('zzz_lfsc_t1', 'zzz_lfsc_field', 20.0, 20.0, '{zzz_lfsc_pub}', '{zzz_lfsc_obs}', true);

INSERT INTO targets (target_name, field, ra, dec, program_slug, observation, object_id, has_published_spectrum) VALUES
  ('zzz_lfsc_t1', 'zzz_lfsc_field', 20.0, 20.0, 'zzz_lfsc_pub', 'zzz_lfsc_obs',
     (SELECT object_id FROM objects WHERE object_name = 'zzz_lfsc_t1'), true);

INSERT INTO spectra (target_name, grating, fits_path, deploy_status, filter) VALUES
  ('zzz_lfsc_t1', 'prism_clear', 'spectra/zzz_lfsc_obs/zzz_lfsc_t1_prism_clear_spec.fits', 'published', 'CLEAR');

-- (a) the deploy sends the retired private slug and a wrong observation
INSERT INTO line_fits (spectrum_id, grating, program_slug, observation, z_used, z_source, z_quality, fit_version)
SELECT s.spectrum_id, s.grating, 'zzz_lfsc_retired', 'zzz_lfsc_obs2', 5.0, 'inspected', 4, 'lfsc'
FROM spectra s WHERE s.target_name = 'zzz_lfsc_t1';

INSERT INTO lines (spectrum_id, line, component, wave_rest, flux, flux_err, snr)
SELECT s.spectrum_id, 'OIII5007', 'narrow', 5008.2, 1e-18, 1e-19, 10.0
FROM spectra s WHERE s.target_name = 'zzz_lfsc_t1';

DO $$
DECLARE v_slug text; v_obs text;
BEGIN
  SELECT f.program_slug, f.observation INTO v_slug, v_obs
    FROM line_fits f JOIN spectra s ON s.spectrum_id = f.spectrum_id WHERE s.target_name = 'zzz_lfsc_t1';
  IF v_slug IS DISTINCT FROM 'zzz_lfsc_pub' OR v_obs IS DISTINCT FROM 'zzz_lfsc_obs' THEN
    RAISE EXCEPTION 'sync_line_fit_spectrum_scope accepted a client-supplied scope (%, %)', v_slug, v_obs;
  END IF;

  -- an UPDATE that tries to set the slug is overwritten too
  UPDATE line_fits SET program_slug = 'zzz_lfsc_retired'
   WHERE spectrum_id IN (SELECT spectrum_id FROM spectra WHERE target_name = 'zzz_lfsc_t1');
  SELECT f.program_slug INTO v_slug FROM line_fits f JOIN spectra s ON s.spectrum_id = f.spectrum_id WHERE s.target_name = 'zzz_lfsc_t1';
  IF v_slug IS DISTINCT FROM 'zzz_lfsc_pub' THEN
    RAISE EXCEPTION 'line_fits UPDATE kept a client-supplied program_slug (%)', v_slug;
  END IF;
END $$;

-- (d) a non-admin's line filter finds the fit. Before #730 this object was
-- dropped, because the fit carried a private slug the user could not access.
SET LOCAL ROLE authenticated;
SELECT set_config('request.jwt.claims',
  '{"role":"authenticated","sub":"00000000-0000-0000-0000-0000000000d2"}', true);
DO $$
DECLARE n int;
BEGIN
  SELECT count(*) INTO n
    FROM public.objects_matching_line_filter('OIII5007', 3, NULL, true,
                                             public.accessible_program_slugs(), false) m(id)
    JOIN public.objects o ON o.object_id = m.id
   WHERE o.object_name = 'zzz_lfsc_t1';
  IF n <> 1 THEN
    RAISE EXCEPTION 'non-admin line filter missed a fit deployed with a wrong slug (got % rows)', n;
  END IF;
END $$;
RESET ROLE;
SELECT set_config('request.jwt.claims', '', true);

-- (b) a program merge on the target cascades down to the fit
UPDATE targets SET program_slug = 'zzz_lfsc_pub2', observation = 'zzz_lfsc_obs2'
 WHERE target_name = 'zzz_lfsc_t1';

DO $$
DECLARE v_slug text; v_obs text;
BEGIN
  SELECT f.program_slug, f.observation INTO v_slug, v_obs
    FROM line_fits f JOIN spectra s ON s.spectrum_id = f.spectrum_id WHERE s.target_name = 'zzz_lfsc_t1';
  IF v_slug IS DISTINCT FROM 'zzz_lfsc_pub2' OR v_obs IS DISTINCT FROM 'zzz_lfsc_obs2' THEN
    RAISE EXCEPTION 'target scope change did not cascade to line_fits (%, %)', v_slug, v_obs;
  END IF;
END $$;

-- (b2) moving the spectrum to a target in another program (SET target_name
-- only) cascades too. The spectrum's scope changes inside its BEFORE
-- trigger, which an `AFTER UPDATE OF program_slug` trigger would not see.
INSERT INTO objects (object_name, field, ra, dec, programs, observations, has_published_spectrum) VALUES
  ('zzz_lfsc_t2', 'zzz_lfsc_field', 20.1, 20.0, '{zzz_lfsc_pub}', '{zzz_lfsc_obs}', true);
INSERT INTO targets (target_name, field, ra, dec, program_slug, observation, object_id, has_published_spectrum) VALUES
  ('zzz_lfsc_t2', 'zzz_lfsc_field', 20.1, 20.0, 'zzz_lfsc_pub', 'zzz_lfsc_obs',
     (SELECT object_id FROM objects WHERE object_name = 'zzz_lfsc_t2'), true);
UPDATE spectra SET target_name = 'zzz_lfsc_t2' WHERE target_name = 'zzz_lfsc_t1';

DO $$
DECLARE v_slug text; v_obs text;
BEGIN
  SELECT f.program_slug, f.observation INTO v_slug, v_obs
    FROM line_fits f JOIN spectra s ON s.spectrum_id = f.spectrum_id WHERE s.target_name = 'zzz_lfsc_t2';
  IF v_slug IS DISTINCT FROM 'zzz_lfsc_pub' OR v_obs IS DISTINCT FROM 'zzz_lfsc_obs' THEN
    RAISE EXCEPTION 'spectrum target move did not cascade to line_fits (%, %)', v_slug, v_obs;
  END IF;
END $$;

-- (c) no fit anywhere disagrees with its spectrum
DO $$
DECLARE n int;
BEGIN
  SELECT count(*) INTO n
    FROM line_fits f JOIN spectra s ON s.spectrum_id = f.spectrum_id
   WHERE f.program_slug IS DISTINCT FROM s.program_slug
      OR f.observation IS DISTINCT FROM s.observation;
  IF n <> 0 THEN
    RAISE EXCEPTION 'line_fits scope drift: % fits disagree with their spectrum', n;
  END IF;
END $$;

\echo 'check_line_fit_scope: OK'
ROLLBACK;

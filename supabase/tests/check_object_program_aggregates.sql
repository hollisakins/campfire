-- Guard: the per-program object aggregates (object_program_aggregates,
-- object_aggregate_mismatches) are what the members give, and every catalog
-- read shows, sorts, filters, searches and pages on the viewer's own values.
--
--   1. After every kind of member write (fixture inserts, the reconcile
--      upsert, publish / revoke, deploy remove, a stored-column write) both
--      tables equal a from-scratch recompute written here, independently of
--      refresh_object_program_aggregates.
--   2. object_scoped_aggregates and objects_scoped give the values of
--      object_scoped_aggregates_from_members (the recompute from targets and
--      spectra) for every object and several program sets, both modes.
--   3. Making a program public writes no row and changes what its readers get.
--   4. RLS: a reader gets the rows of the programs they read, published mode
--      only unless admin; a share link its observation's; anon and
--      campfire_reader nothing.
--   5. The per-row helper inlines at a LATERAL call site.
--   6. A public-only viewer and a one-program member: the sort, range filter,
--      grating / observation / program filters, search, keyset cursor,
--      previous / next, the id list and the CSV export follow their values on
--      mixed objects, never the stored ones.
--
-- Run locally:
--   eval "$(supabase status -o env | grep '^DB_URL=')"
--   psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_object_program_aggregates.sql
BEGIN;

-- ---------------------------------------------------------------------------
-- Fixtures (as the owner)
-- ---------------------------------------------------------------------------
INSERT INTO programs (program_slug, program_name, is_public) VALUES
  ('zzz_opa_pub',  'OPA Public',  true),
  ('zzz_opa_p',    'OPA Private P', false),
  ('zzz_opa_q',    'OPA Private Q', false);

INSERT INTO observations (observation, program_slug, jwst_program_id, field) VALUES
  ('opa_obs_pub',  'zzz_opa_pub', 9881, 'zzz_opa_field'),
  ('opa_obs_prv',    'zzz_opa_p',   9882, 'zzz_opa_field'),
  ('opa_obs_p2',   'zzz_opa_p',   9883, 'zzz_opa_field'),
  ('opa_obs_q',    'zzz_opa_q',   9884, 'zzz_opa_field');

INSERT INTO auth.users (id, email) VALUES
  ('00000000-0000-0000-0000-0000000c0a01', 'zzz-opa-admin@test.invalid'),
  ('00000000-0000-0000-0000-0000000c0a02', 'zzz-opa-public@test.invalid'),
  ('00000000-0000-0000-0000-0000000c0a03', 'zzz-opa-member@test.invalid'),
  ('00000000-0000-0000-0000-0000000c0a04', 'zzz-opa-link@test.invalid');
INSERT INTO user_profiles (user_id, username, full_name, is_admin, is_link_account, can_comment, can_inspect) VALUES
  ('00000000-0000-0000-0000-0000000c0a01', 'zzz-opa-admin',  'OPA Admin',  true,  false, true,  true),
  ('00000000-0000-0000-0000-0000000c0a02', 'zzz-opa-public', 'OPA Public', false, false, true,  false),
  ('00000000-0000-0000-0000-0000000c0a03', 'zzz-opa-member', 'OPA Member', false, false, true,  false),
  ('00000000-0000-0000-0000-0000000c0a04', 'zzz-opa-link',   'OPA Link',   false, true,  false, false);
-- the member reads P (not Q)
INSERT INTO user_program_access (user_id, program_slug) VALUES
  ('00000000-0000-0000-0000-0000000c0a03', 'zzz_opa_p');
INSERT INTO share_links (token, label, observation, field, link_user_id, link_password,
                         include_drafts, allow_download, created_by) VALUES
  ('zzz_opa_tok', 'opa link', 'opa_obs_prv', NULL, '00000000-0000-0000-0000-0000000c0a04', 'x', false, true,
   '00000000-0000-0000-0000-0000000c0a01');

-- Objects, inserted the way a deploy does: the row first, then its members,
-- then the stored aggregates over every member (status-blind) and the search
-- blob. Stored S/N per object in parentheses, then what a public reader sees:
--   OPA-M1  pub PRISM 10  + P G395M 30      (30) -> public 10
--   OPA-M2  pub PRISM 20                    (20) -> public 20
--   OPA-M3  pub G140M 5   + P G395M 50      (50) -> public 5
--   OPA-M4  P PRISM 40 (two observations) + Q G395H 60   (60) -> member 40, link: obs_p only
--   OPA-M5  pub PRISM 12  + pub draft G140H 99   (99) -> public 12
INSERT INTO objects (object_name, field, ra, dec) VALUES
  ('OPA-M1', 'zzz_opa_field', 151.00, 2.00),
  ('OPA-M2', 'zzz_opa_field', 151.01, 2.01),
  ('OPA-M3', 'zzz_opa_field', 151.02, 2.02),
  ('OPA-M4', 'zzz_opa_field', 151.03, 2.03),
  ('OPA-M5', 'zzz_opa_field', 151.04, 2.04);

INSERT INTO targets (target_name, field, ra, dec, program_slug, observation, object_id)
SELECT v.t, 'zzz_opa_field', 151.0, 2.0, v.p, v.obs, o.object_id
FROM (VALUES
  ('opa-m1-pub', 'zzz_opa_pub', 'opa_obs_pub', 'OPA-M1'),
  ('opa-m1-prop',   'zzz_opa_p',   'opa_obs_prv',   'OPA-M1'),
  ('opa-m2-pub', 'zzz_opa_pub', 'opa_obs_pub', 'OPA-M2'),
  ('opa-m3-pub', 'zzz_opa_pub', 'opa_obs_pub', 'OPA-M3'),
  ('opa-m3-prop',   'zzz_opa_p',   'opa_obs_prv',   'OPA-M3'),
  ('opa-m4-prop',   'zzz_opa_p',   'opa_obs_prv',   'OPA-M4'),
  ('opa-m4-p2',  'zzz_opa_p',   'opa_obs_p2',  'OPA-M4'),
  ('opa-m4-q',   'zzz_opa_q',   'opa_obs_q',   'OPA-M4'),
  ('opa-m5-pub', 'zzz_opa_pub', 'opa_obs_pub', 'OPA-M5')
) AS v(t, p, obs, obj)
JOIN objects o ON o.object_name = v.obj;

INSERT INTO spectra (target_name, grating, fits_path, signal_to_noise, exposure_time, deploy_status, filter) VALUES
  ('opa-m1-pub', 'PRISM', '/tmp/opa_m1_pub_spec.fits', 10, 1000, 'published', 'CLEAR'),
  ('opa-m1-prop',   'G395M', '/tmp/opa_m1_p_spec.fits',   30, 3000, 'published', 'F290LP'),
  ('opa-m2-pub', 'PRISM', '/tmp/opa_m2_pub_spec.fits', 20, 2000, 'published', 'CLEAR'),
  ('opa-m3-pub', 'G140M', '/tmp/opa_m3_pub_spec.fits',  5,  500, 'published', 'F100LP'),
  ('opa-m3-prop',   'G395M', '/tmp/opa_m3_p_spec.fits',   50, 5000, 'published', 'F290LP'),
  ('opa-m4-prop',   'PRISM', '/tmp/opa_m4_p_spec.fits',   40, 4000, 'published', 'CLEAR'),
  ('opa-m4-p2',  'PRISM', '/tmp/opa_m4_p2_spec.fits',  35, 3500, 'published', 'CLEAR'),
  ('opa-m4-q',   'G395H', '/tmp/opa_m4_q_spec.fits',   60, 6000, 'published', 'F290LP'),
  ('opa-m5-pub', 'PRISM', '/tmp/opa_m5_pub_spec.fits', 12, 1200, 'published', 'CLEAR'),
  ('opa-m5-pub', 'G140H', '/tmp/opa_m5_drf_spec.fits', 99, 9900, 'draft', 'F100LP');

-- the deploy's stored columns: every member, any status, as objects.py builds them
UPDATE objects o SET
  programs = a.programs, gratings = a.gratings, observations = a.observations,
  n_targets = a.n_targets, n_spectra = a.n_spectra, max_snr = a.max_snr, max_exposure_time = a.max_exposure_time
FROM objects x
CROSS JOIN LATERAL public.object_scoped_aggregates_from_members(x.object_id, ARRAY(SELECT program_slug FROM programs), true) a
WHERE x.object_id = o.object_id AND o.object_name LIKE 'OPA-%';
SELECT public.recompute_object_search_text(ARRAY(SELECT object_id FROM objects WHERE object_name LIKE 'OPA-%'));

-- ---------------------------------------------------------------------------
-- The from-scratch recompute (independent of the refresh functions)
-- ---------------------------------------------------------------------------
CREATE FUNCTION pg_temp.opa_expected() RETURNS TABLE(
  object_id int, include_unpublished boolean, program_slug text, observation text,
  n_targets int, n_spectra int, max_snr float8, max_exposure_time float8, gratings text[], target_names text[])
LANGUAGE sql STABLE AS $f$
  SELECT t.object_id, m.u, t.program_slug, t.observation,
         count(*)::int,
         (SELECT count(*) FROM targets t2 JOIN spectra s ON s.target_name = t2.target_name
           WHERE t2.object_id = t.object_id AND t2.program_slug = t.program_slug AND t2.observation = t.observation
             AND (m.u OR (t2.has_published_spectrum AND s.deploy_status = 'published')))::int,
         (SELECT max(s.signal_to_noise) FROM targets t2 JOIN spectra s ON s.target_name = t2.target_name
           WHERE t2.object_id = t.object_id AND t2.program_slug = t.program_slug AND t2.observation = t.observation
             AND (m.u OR (t2.has_published_spectrum AND s.deploy_status = 'published'))),
         (SELECT max(s.exposure_time) FROM targets t2 JOIN spectra s ON s.target_name = t2.target_name
           WHERE t2.object_id = t.object_id AND t2.program_slug = t.program_slug AND t2.observation = t.observation
             AND (m.u OR (t2.has_published_spectrum AND s.deploy_status = 'published'))),
         COALESCE((SELECT array_agg(DISTINCT s.grating ORDER BY s.grating) FROM targets t2 JOIN spectra s ON s.target_name = t2.target_name
           WHERE t2.object_id = t.object_id AND t2.program_slug = t.program_slug AND t2.observation = t.observation
             AND (m.u OR (t2.has_published_spectrum AND s.deploy_status = 'published'))), '{}'),
         array_agg(t.target_name ORDER BY t.target_name)
  FROM targets t CROSS JOIN (VALUES (false), (true)) AS m(u)
  WHERE t.object_id IS NOT NULL AND (m.u OR t.has_published_spectrum)
  GROUP BY t.object_id, m.u, t.program_slug, t.observation
$f$;

-- objects whose stored columns are not the combination of all their expected rows
CREATE FUNCTION pg_temp.opa_expected_mismatches() RETURNS TABLE(object_id int, include_unpublished boolean)
LANGUAGE sql STABLE AS $f$
  WITH c AS (
    SELECT e.object_id, e.include_unpublished,
           array_agg(DISTINCT e.program_slug ORDER BY e.program_slug) AS programs,
           array_agg(DISTINCT e.observation ORDER BY e.observation) AS observations,
           sum(e.n_targets)::int AS n_targets, sum(e.n_spectra)::int AS n_spectra,
           max(e.max_snr) AS max_snr, max(e.max_exposure_time) AS max_exposure_time
    FROM pg_temp.opa_expected() e GROUP BY 1, 2
  ),
  g AS (SELECT e.object_id, e.include_unpublished, array_agg(DISTINCT x ORDER BY x) AS gratings
        FROM pg_temp.opa_expected() e, unnest(e.gratings) x GROUP BY 1, 2),
  n AS (SELECT e.object_id, e.include_unpublished, string_agg(DISTINCT x, ' ') AS names
        FROM pg_temp.opa_expected() e, unnest(e.target_names) x GROUP BY 1, 2)
  SELECT o.object_id, m.u
  FROM objects o CROSS JOIN (VALUES (false), (true)) AS m(u)
  LEFT JOIN c ON c.object_id = o.object_id AND c.include_unpublished = m.u
  LEFT JOIN g ON g.object_id = o.object_id AND g.include_unpublished = m.u
  LEFT JOIN n ON n.object_id = o.object_id AND n.include_unpublished = m.u
  WHERE NOT COALESCE(
       o.programs @> COALESCE(c.programs, '{}') AND o.programs <@ COALESCE(c.programs, '{}')
   AND o.gratings @> COALESCE(g.gratings, '{}') AND o.gratings <@ COALESCE(g.gratings, '{}')
   AND o.observations @> COALESCE(c.observations, '{}') AND o.observations <@ COALESCE(c.observations, '{}')
   AND o.n_targets = COALESCE(c.n_targets, 0) AND o.n_spectra = COALESCE(c.n_spectra, 0)
   AND (o.max_snr IS NOT DISTINCT FROM c.max_snr
        OR abs(o.max_snr - c.max_snr) <= 1e-9 * GREATEST(abs(o.max_snr), abs(c.max_snr)))
   AND (o.max_exposure_time IS NOT DISTINCT FROM c.max_exposure_time
        OR abs(o.max_exposure_time - c.max_exposure_time) <= 1e-9 * GREATEST(abs(o.max_exposure_time), abs(c.max_exposure_time)))
   AND o.search_text IS NOT DISTINCT FROM concat_ws(' ', o.object_name, n.names,
         array_to_string(c.programs, ' '), array_to_string(c.observations, ' ')), false)
$f$;

CREATE FUNCTION pg_temp.opa_assert_fresh(p_step text) RETURNS void LANGUAGE plpgsql AS $f$
DECLARE n_extra int; n_missing int; m_extra int; m_missing int;
BEGIN
  SELECT count(*) INTO n_extra FROM (
    SELECT object_id, include_unpublished, program_slug, observation, n_targets, n_spectra, max_snr, max_exposure_time, gratings, target_names
    FROM object_program_aggregates EXCEPT SELECT * FROM pg_temp.opa_expected()) x;
  SELECT count(*) INTO n_missing FROM (
    SELECT * FROM pg_temp.opa_expected() EXCEPT
    SELECT object_id, include_unpublished, program_slug, observation, n_targets, n_spectra, max_snr, max_exposure_time, gratings, target_names
    FROM object_program_aggregates) x;
  SELECT count(*) INTO m_extra FROM (
    SELECT object_id, include_unpublished FROM object_aggregate_mismatches EXCEPT SELECT * FROM pg_temp.opa_expected_mismatches()) x;
  SELECT count(*) INTO m_missing FROM (
    SELECT * FROM pg_temp.opa_expected_mismatches() EXCEPT SELECT object_id, include_unpublished FROM object_aggregate_mismatches) x;
  IF n_extra + n_missing + m_extra + m_missing > 0 THEN
    RAISE EXCEPTION 'OPA 1 (%): rows % stale / % missing, mismatches % stale / % missing', p_step, n_extra, n_missing, m_extra, m_missing;
  END IF;
END $f$;

-- the per-object helper and the list path against the recompute from members
CREATE FUNCTION pg_temp.opa_assert_parity(p_step text) RETURNS void LANGUAGE plpgsql AS $f$
DECLARE n int;
BEGIN
  WITH sets AS (
    SELECT array_agg(program_slug) AS s FROM programs
    UNION ALL SELECT array_agg(program_slug) FROM programs WHERE is_public
    UNION ALL SELECT (SELECT array_agg(q.program_slug) FROM programs q WHERE q.is_public OR q.program_slug = p.program_slug)
      FROM programs p WHERE NOT p.is_public
  )
  SELECT count(*) INTO n
  FROM sets CROSS JOIN (VALUES (false), (true)) m(u) CROSS JOIN objects o
  CROSS JOIN LATERAL public.object_scoped_aggregates(o.object_id, sets.s, m.u) a
  CROSS JOIN LATERAL public.object_scoped_aggregates_from_members(o.object_id, sets.s, m.u) b
  WHERE (a.programs, a.gratings, a.observations, a.n_targets, a.n_spectra, a.max_snr, a.max_exposure_time)
        IS DISTINCT FROM (b.programs, b.gratings, b.observations, b.n_targets, b.n_spectra, b.max_snr, b.max_exposure_time);
  IF n > 0 THEN RAISE EXCEPTION 'OPA 2 (%): % object_scoped_aggregates rows differ from the recompute from members', p_step, n; END IF;

  WITH sets AS (
    SELECT array_agg(program_slug) AS s FROM programs
    UNION ALL SELECT array_agg(program_slug) FROM programs WHERE is_public
    UNION ALL SELECT (SELECT array_agg(q.program_slug) FROM programs q WHERE q.is_public OR q.program_slug = p.program_slug)
      FROM programs p WHERE NOT p.is_public
  )
  SELECT count(*) INTO n
  FROM sets CROSS JOIN (VALUES (false), (true)) m(u)
  CROSS JOIN LATERAL public.objects_scoped(sets.s, m.u) v
  CROSS JOIN LATERAL public.object_scoped_aggregates_from_members(v.object_id, sets.s, m.u) b
  WHERE v.is_active
    AND (v.programs, v.gratings, v.observations, v.n_targets, v.n_spectra, v.max_snr, v.max_exposure_time)
        IS DISTINCT FROM (b.programs, b.gratings, b.observations, b.n_targets, b.n_spectra, b.max_snr, b.max_exposure_time);
  IF n > 0 THEN RAISE EXCEPTION 'OPA 2 (%): % objects_scoped rows differ from the recompute from members', p_step, n; END IF;
END $f$;

SELECT pg_temp.opa_assert_fresh('fixture inserts');
SELECT pg_temp.opa_assert_parity('fixture inserts');

DO $$
BEGIN
  -- a draft makes the stored columns wrong for published readers only
  IF NOT EXISTS (SELECT 1 FROM object_aggregate_mismatches m JOIN objects o USING (object_id)
                 WHERE o.object_name = 'OPA-M5' AND NOT m.include_unpublished)
     OR EXISTS (SELECT 1 FROM object_aggregate_mismatches m JOIN objects o USING (object_id)
                WHERE o.object_name IN ('OPA-M1', 'OPA-M2', 'OPA-M3', 'OPA-M4')) THEN
    RAISE EXCEPTION 'OPA 1: the mismatch rows of the fixture are not the draft object''s alone';
  END IF;
  RAISE NOTICE 'OK 1+2: rows and mismatches = recompute; helper and list path = recompute from members (fixture)';
END $$;

-- ---------------------------------------------------------------------------
-- 1. Each kind of member write keeps both tables exact
-- ---------------------------------------------------------------------------
-- the reconcile upsert: an update payload with stale aggregates, then the real ones
DO $$
DECLARE r record;
BEGIN
  SELECT o.object_id, o.object_name, o.ra, o.dec INTO r FROM objects o WHERE o.object_name = 'OPA-M2';
  PERFORM public.apply_object_reconciliation('zzz_opa_field', '[]'::jsonb, '[]'::jsonb,
    jsonb_build_array(jsonb_build_object('object_id', r.object_id, 'object_name', r.object_name, 'ra', r.ra, 'dec', r.dec,
      'n_targets', 1, 'n_spectra', 1, 'programs', ARRAY['zzz_opa_pub'], 'gratings', ARRAY['PRISM'],
      'observations', ARRAY['opa_obs_pub'], 'max_snr', 25, 'max_exposure_time', 2000, 'reactivate', false,
      'member_target_db_ids', (SELECT array_agg(target_id) FROM targets WHERE object_id = r.object_id))),
    '{}'::integer[]);
END $$;
SELECT pg_temp.opa_assert_fresh('reconcile with a stale S/N');
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM object_aggregate_mismatches m JOIN objects o USING (object_id) WHERE o.object_name = 'OPA-M2') THEN
    RAISE EXCEPTION 'OPA 1: a stored S/N that is not its members'' is not a mismatch';
  END IF;
  -- (no parity check here: the recompute from members takes a stale stored
  -- row whole when its publication probes pass; the rows give the members' 20)
  IF (SELECT a.max_snr FROM objects o, public.object_scoped_aggregates(o.object_id, ARRAY(SELECT program_slug FROM programs), false) a
      WHERE o.object_name = 'OPA-M2') <> 20 THEN
    RAISE EXCEPTION 'OPA 1: a stale stored S/N reached a reader';
  END IF;
END $$;
DO $$
DECLARE r record;
BEGIN
  SELECT o.object_id, o.object_name, o.ra, o.dec INTO r FROM objects o WHERE o.object_name = 'OPA-M2';
  PERFORM public.apply_object_reconciliation('zzz_opa_field', '[]'::jsonb, '[]'::jsonb,
    jsonb_build_array(jsonb_build_object('object_id', r.object_id, 'object_name', r.object_name, 'ra', r.ra, 'dec', r.dec,
      'n_targets', 1, 'n_spectra', 1, 'programs', ARRAY['zzz_opa_pub'], 'gratings', ARRAY['PRISM'],
      'observations', ARRAY['opa_obs_pub'], 'max_snr', 20, 'max_exposure_time', 2000, 'reactivate', false,
      'member_target_db_ids', (SELECT array_agg(target_id) FROM targets WHERE object_id = r.object_id))),
    '{}'::integer[]);
  IF EXISTS (SELECT 1 FROM object_aggregate_mismatches m JOIN objects o USING (object_id) WHERE o.object_name = 'OPA-M2') THEN
    RAISE EXCEPTION 'OPA 1: the corrected stored columns are still a mismatch';
  END IF;
END $$;
SELECT pg_temp.opa_assert_fresh('reconcile');
-- the same payload with the client's floats: the last bits differ from the
-- members' (production's stored values do, for most objects). Not a mismatch.
DO $$
DECLARE r record;
BEGIN
  SELECT o.object_id, o.object_name, o.ra, o.dec INTO r FROM objects o WHERE o.object_name = 'OPA-M2';
  PERFORM public.apply_object_reconciliation('zzz_opa_field', '[]'::jsonb, '[]'::jsonb,
    jsonb_build_array(jsonb_build_object('object_id', r.object_id, 'object_name', r.object_name, 'ra', r.ra, 'dec', r.dec,
      'n_targets', 1, 'n_spectra', 1, 'programs', ARRAY['zzz_opa_pub'], 'gratings', ARRAY['PRISM'],
      'observations', ARRAY['opa_obs_pub'], 'max_snr', 20.00000001::float8, 'max_exposure_time', 2000.000001::float8,
      'reactivate', false,
      'member_target_db_ids', (SELECT array_agg(target_id) FROM targets WHERE object_id = r.object_id))),
    '{}'::integer[]);
  IF (SELECT max_snr = 20 OR max_exposure_time = 2000 FROM objects WHERE object_id = r.object_id) THEN
    RAISE EXCEPTION 'OPA 1: the float-noise payload was stored without its noise (the case tests nothing)';
  END IF;
  IF EXISTS (SELECT 1 FROM object_aggregate_mismatches m WHERE m.object_id = r.object_id) THEN
    RAISE EXCEPTION 'OPA 1: stored floats within 1e-9 of the members'' are a mismatch';
  END IF;
END $$;
SELECT pg_temp.opa_assert_fresh('reconcile with float noise');
-- back to the exact values for the cases below
DO $$
DECLARE r record;
BEGIN
  SELECT o.object_id, o.object_name, o.ra, o.dec INTO r FROM objects o WHERE o.object_name = 'OPA-M2';
  PERFORM public.apply_object_reconciliation('zzz_opa_field', '[]'::jsonb, '[]'::jsonb,
    jsonb_build_array(jsonb_build_object('object_id', r.object_id, 'object_name', r.object_name, 'ra', r.ra, 'dec', r.dec,
      'n_targets', 1, 'n_spectra', 1, 'programs', ARRAY['zzz_opa_pub'], 'gratings', ARRAY['PRISM'],
      'observations', ARRAY['opa_obs_pub'], 'max_snr', 20, 'max_exposure_time', 2000, 'reactivate', false,
      'member_target_db_ids', (SELECT array_agg(target_id) FROM targets WHERE object_id = r.object_id))),
    '{}'::integer[]);
END $$;
SELECT pg_temp.opa_assert_fresh('reconcile');

-- publish / revoke / recover through the lifecycle primitive (service role)
SELECT set_config('request.jwt.claims', '{"role":"service_role"}', true);
SET LOCAL ROLE service_role;
SELECT public.set_spectra_deploy_status(ARRAY(SELECT spectrum_id FROM spectra WHERE fits_path = '/tmp/opa_m1_p_spec.fits'), 'revoked');
RESET ROLE;
SELECT pg_temp.opa_assert_fresh('revoke');
SELECT pg_temp.opa_assert_parity('revoke');
SET LOCAL ROLE service_role;
SELECT public.set_spectra_deploy_status(ARRAY(SELECT spectrum_id FROM spectra WHERE fits_path = '/tmp/opa_m1_p_spec.fits'), 'published', 'recover');
SELECT public.set_spectra_deploy_status(ARRAY(SELECT spectrum_id FROM spectra WHERE fits_path = '/tmp/opa_m5_drf_spec.fits'), 'published');
RESET ROLE;
SELECT pg_temp.opa_assert_fresh('publish');
SELECT pg_temp.opa_assert_parity('publish');
SET LOCAL ROLE service_role;
SELECT public.set_spectra_deploy_status(ARRAY(SELECT spectrum_id FROM spectra WHERE fits_path = '/tmp/opa_m5_drf_spec.fits'), 'draft', 'upload');
RESET ROLE;
-- a deploy upsert that changes an S/N and a grating
UPDATE spectra SET signal_to_noise = 11 WHERE fits_path = '/tmp/opa_m1_pub_spec.fits';
SELECT pg_temp.opa_assert_fresh('S/N change');
UPDATE spectra SET signal_to_noise = 10 WHERE fits_path = '/tmp/opa_m1_pub_spec.fits';
SELECT pg_temp.opa_assert_fresh('S/N back');

-- deploy remove of an observation: its spectra, then its targets, then the
-- objects' reconcile (M4 loses opa_obs_p2)
DELETE FROM spectra WHERE target_name = 'opa-m4-p2';
SELECT pg_temp.opa_assert_fresh('remove: spectra');
DELETE FROM targets WHERE target_name = 'opa-m4-p2';
SELECT pg_temp.opa_assert_fresh('remove: targets');
SELECT pg_temp.opa_assert_parity('remove');
-- the object's reconcile writes the new stored columns
UPDATE objects o SET
  programs = a.programs, gratings = a.gratings, observations = a.observations,
  n_targets = a.n_targets, n_spectra = a.n_spectra, max_snr = a.max_snr, max_exposure_time = a.max_exposure_time
FROM objects x
CROSS JOIN LATERAL public.object_scoped_aggregates_from_members(x.object_id, ARRAY(SELECT program_slug FROM programs), true) a
WHERE x.object_id = o.object_id AND o.object_name = 'OPA-M4';
SELECT public.recompute_object_search_text(ARRAY(SELECT object_id FROM objects WHERE object_name = 'OPA-M4'));
SELECT pg_temp.opa_assert_fresh('remove: reconcile');
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM object_aggregate_mismatches m JOIN objects o USING (object_id) WHERE o.object_name = 'OPA-M4') THEN
    RAISE EXCEPTION 'OPA 1: the reconciled object is still a mismatch';
  END IF;
  RAISE NOTICE 'OK 1: rows and mismatches = recompute after reconcile, publish / revoke / recover, S/N edits, deploy remove';
END $$;

-- ---------------------------------------------------------------------------
-- 3. Making a program public rewrites nothing
-- ---------------------------------------------------------------------------
CREATE TEMP TABLE opa_grants AS SELECT * FROM user_program_access WHERE program_slug = 'zzz_opa_p';
CREATE TEMP TABLE opa_before AS SELECT * FROM object_program_aggregates;
CREATE TEMP TABLE opa_stat AS
  SELECT relname, n_tup_ins, n_tup_upd, n_tup_del FROM pg_stat_xact_user_tables
  -- (a release snapshot holds sealed tables of the same names)
  WHERE schemaname = 'public' AND relname IN ('object_program_aggregates', 'object_aggregate_mismatches');
UPDATE programs SET is_public = true WHERE program_slug = 'zzz_opa_p';
DO $$
DECLARE n int; v record;
BEGIN
  SELECT count(*) INTO n FROM pg_stat_xact_user_tables s JOIN opa_stat b USING (relname)
  WHERE s.schemaname = 'public' AND (s.n_tup_ins, s.n_tup_upd, s.n_tup_del) IS DISTINCT FROM (b.n_tup_ins, b.n_tup_upd, b.n_tup_del);
  IF n > 0 THEN RAISE EXCEPTION 'OPA 3: making a program public wrote the aggregate tables'; END IF;
  SELECT count(*) INTO n FROM ((SELECT * FROM opa_before EXCEPT SELECT * FROM object_program_aggregates)
                               UNION ALL (SELECT * FROM object_program_aggregates EXCEPT SELECT * FROM opa_before)) x;
  IF n > 0 THEN RAISE EXCEPTION 'OPA 3: % rows changed with the program''s visibility', n; END IF;
  -- and its readers now get it: the public reader reads M1 whole
  SELECT a.* INTO v FROM objects o, public.object_scoped_aggregates(o.object_id, public.readable_program_slugs(ARRAY(SELECT program_slug FROM programs WHERE is_public)), false) a
  WHERE o.object_name = 'OPA-M1';
  IF v.max_snr <> 30 OR v.programs <> ARRAY['zzz_opa_p', 'zzz_opa_pub'] THEN
    RAISE EXCEPTION 'OPA 3: a newly public program''s members are not read: %', v;
  END IF;
END $$;
SELECT pg_temp.opa_assert_parity('program made public');
UPDATE programs SET is_public = false WHERE program_slug = 'zzz_opa_p';
INSERT INTO user_program_access SELECT * FROM opa_grants;   -- dropped when the program became public
DO $$ BEGIN RAISE NOTICE 'OK 3: a program made public writes no aggregate row'; END $$;

-- ---------------------------------------------------------------------------
-- 4. RLS and grants
-- ---------------------------------------------------------------------------
DO $$
DECLARE r text; t text;
BEGIN
  FOREACH r IN ARRAY ARRAY['anon', 'campfire_reader'] LOOP
    FOREACH t IN ARRAY ARRAY['public.object_program_aggregates', 'public.object_aggregate_mismatches'] LOOP
      IF has_table_privilege(r, t, 'SELECT') OR has_table_privilege(r, t, 'INSERT') THEN
        RAISE EXCEPTION 'OPA 4: % can read or write %', r, t;
      END IF;
    END LOOP;
    IF has_function_privilege(r, 'public.object_scoped_aggregates(integer, text[], boolean)', 'EXECUTE')
       OR has_function_privilege(r, 'public.objects_scoped(text[], boolean)', 'EXECUTE')
       OR has_function_privilege(r, 'public.object_aggregate_exceptions(text[], boolean)', 'EXECUTE')
       OR has_function_privilege(r, 'public.refresh_object_program_aggregates(integer[])', 'EXECUTE') THEN
      RAISE EXCEPTION 'OPA 4: % may execute an aggregate function', r;
    END IF;
  END LOOP;
  FOREACH t IN ARRAY ARRAY['public.object_program_aggregates', 'public.object_aggregate_mismatches'] LOOP
    IF has_table_privilege('authenticated', t, 'INSERT') OR has_table_privilege('authenticated', t, 'UPDATE')
       OR has_table_privilege('authenticated', t, 'DELETE') OR has_table_privilege('service_role', t, 'INSERT')
       OR has_table_privilege('service_role', t, 'UPDATE') OR has_table_privilege('service_role', t, 'DELETE') THEN
      RAISE EXCEPTION 'OPA 4: % is writable by a client role', t;
    END IF;
  END LOOP;
  IF has_function_privilege('authenticated', 'public.refresh_object_program_aggregates(integer[])', 'EXECUTE')
     OR has_function_privilege('authenticated', 'public.refresh_object_aggregate_mismatches(integer[])', 'EXECUTE')
     OR has_function_privilege('authenticated', 'public.lock_object_aggregate_targets(text[], boolean)', 'EXECUTE') THEN
    RAISE EXCEPTION 'OPA 4: authenticated may run the writers';
  END IF;
END $$;

CREATE FUNCTION pg_temp.opa_rows() RETURNS TABLE(program_slug text, observation text, include_unpublished boolean)
LANGUAGE sql STABLE AS $f$
  SELECT DISTINCT a.program_slug, a.observation, a.include_unpublished
  FROM public.object_program_aggregates a JOIN public.objects o ON o.object_id = a.object_id
  WHERE o.object_name LIKE 'OPA-%' ORDER BY 1, 2, 3
$f$;
GRANT EXECUTE ON FUNCTION pg_temp.opa_rows() TO authenticated;

SELECT set_config('request.jwt.claims', '{"sub":"00000000-0000-0000-0000-0000000c0a02","role":"authenticated"}', true);
SET LOCAL ROLE authenticated;
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_temp.opa_rows() r WHERE r.program_slug <> 'zzz_opa_pub' OR r.include_unpublished) THEN
    RAISE EXCEPTION 'OPA 4: a public reader reads another program''s rows or all-status rows';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_temp.opa_rows()) THEN RAISE EXCEPTION 'OPA 4: a public reader reads no row'; END IF;
END $$;
RESET ROLE;
SELECT set_config('request.jwt.claims', '{"sub":"00000000-0000-0000-0000-0000000c0a03","role":"authenticated"}', true);
SET LOCAL ROLE authenticated;
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_temp.opa_rows() r WHERE r.program_slug NOT IN ('zzz_opa_pub', 'zzz_opa_p') OR r.include_unpublished)
     OR NOT EXISTS (SELECT 1 FROM pg_temp.opa_rows() r WHERE r.program_slug = 'zzz_opa_p') THEN
    RAISE EXCEPTION 'OPA 4: a member of P reads other than P''s and the public rows';
  END IF;
END $$;
RESET ROLE;
SELECT set_config('request.jwt.claims', '{"sub":"00000000-0000-0000-0000-0000000c0a04","role":"authenticated"}', true);
SET LOCAL ROLE authenticated;
DO $$
DECLARE v record;
BEGIN
  IF EXISTS (SELECT 1 FROM pg_temp.opa_rows() r WHERE r.observation <> 'opa_obs_prv' OR r.include_unpublished)
     OR NOT EXISTS (SELECT 1 FROM pg_temp.opa_rows()) THEN
    RAISE EXCEPTION 'OPA 4: a share link reads other than its observation''s rows';
  END IF;
  -- and its values are its observation's (M4 after the remove: P obs_p S/N 40, Q hidden)
  SELECT a.* INTO v FROM objects o, public.object_scoped_aggregates(o.object_id, public.accessible_program_slugs(), false) a
  WHERE o.object_name = 'OPA-M4';
  IF v.n_targets <> 1 OR v.max_snr <> 40 OR v.programs <> ARRAY['zzz_opa_p'] OR v.observations <> ARRAY['opa_obs_prv'] THEN
    RAISE EXCEPTION 'OPA 4: a share link''s object values are not its observation''s: %', v;
  END IF;
END $$;
RESET ROLE;
SELECT set_config('request.jwt.claims', '{"sub":"00000000-0000-0000-0000-0000000c0a01","role":"authenticated"}', true);
SET LOCAL ROLE authenticated;
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_temp.opa_rows() r WHERE r.include_unpublished)
     OR NOT EXISTS (SELECT 1 FROM pg_temp.opa_rows() r WHERE r.program_slug = 'zzz_opa_q') THEN
    RAISE EXCEPTION 'OPA 4: an admin does not read every row';
  END IF;
  RAISE NOTICE 'OK 4: rows read like their program''s targets; anon and campfire_reader read nothing; no client writes';
END $$;
RESET ROLE;

-- ---------------------------------------------------------------------------
-- 5. The per-row helper inlines
-- ---------------------------------------------------------------------------
DO $$
DECLARE plan text;
BEGIN
  FOR plan IN EXECUTE $q$EXPLAIN SELECT o.object_id, a.* FROM public.objects o
           LEFT JOIN LATERAL public.object_scoped_aggregates(o.object_id, ARRAY['zzz_opa_pub'], false) a ON true
           WHERE o.field = 'zzz_opa_field'
           UNION ALL SELECT v.object_id, v.programs, v.gratings, v.observations, v.n_targets, v.n_spectra, v.max_snr, v.max_exposure_time
           FROM public.objects_scoped(ARRAY['zzz_opa_pub'], false) v WHERE v.field = 'zzz_opa_field'
           UNION ALL SELECT w.object_id, w.programs, w.gratings, w.observations, w.n_targets, w.n_spectra, w.max_snr, w.max_exposure_time
           -- (the list RPCs pass plpgsql values; a subquery argument would not inline)
           FROM public.objects_scoped_with(ARRAY['zzz_opa_pub'], false, '{}'::public.object_scoped_values[], ARRAY[0]) w
           WHERE w.field = 'zzz_opa_field'$q$ LOOP
    IF plan ~ 'Function Scan on (object_scoped_aggregates|objects_scoped|objects_scoped_with|object_aggregate_exceptions|object_program_combination)' THEN
      RAISE EXCEPTION 'OPA 5: an aggregate helper is not inlined: %', plan;
    END IF;
  END LOOP;
  RAISE NOTICE 'OK 5: object_scoped_aggregates / objects_scoped / objects_scoped_with inline';
END $$;

-- ---------------------------------------------------------------------------
-- 6. The lists follow the viewer's values
-- ---------------------------------------------------------------------------
-- a page of object names in the list's order, by its tree wrapper and by the
-- legacy RPC, for the caller
CREATE FUNCTION pg_temp.opa_names(p_json jsonb) RETURNS text[] LANGUAGE sql IMMUTABLE AS $f$
  SELECT COALESCE(array_agg(e ->> 'object_name' ORDER BY i), '{}') FROM jsonb_array_elements(p_json) WITH ORDINALITY AS x(e, i)
$f$;
GRANT EXECUTE ON FUNCTION pg_temp.opa_names(jsonb) TO authenticated, service_role;

-- public-only viewer: M1 / M3 are read in part, M5's draft is hidden
SELECT set_config('request.jwt.claims', '{"sub":"00000000-0000-0000-0000-0000000c0a02","role":"authenticated"}', true);
SET LOCAL ROLE authenticated;
DO $$
DECLARE
  slugs text[] := public.accessible_program_slugs();
  field jsonb := '{"col": "field", "op": "eq", "v": "zzz_opa_field"}';
  r record; names text[]; row jsonb; adj record;
BEGIN
  -- sort by S/N, both list paths: the viewer's values 20, 12, 10, 5 (stored 99, 50, 30, 20)
  SELECT * INTO r FROM public.catalog_query_objects(field, slugs, p_sort_column := 'max_snr', p_sort_direction := 'desc');
  names := pg_temp.opa_names(r.targets);
  IF names <> ARRAY['OPA-M2', 'OPA-M5', 'OPA-M1', 'OPA-M3'] THEN RAISE EXCEPTION 'OPA 6 public: tree sort by S/N %', names; END IF;
  IF (SELECT array_agg((e ->> 'max_snr')::float8 ORDER BY i) FROM jsonb_array_elements(r.targets) WITH ORDINALITY x(e, i)) <> ARRAY[20, 12, 10, 5]::float8[] THEN
    RAISE EXCEPTION 'OPA 6 public: displayed S/N %', r.targets;
  END IF;
  SELECT * INTO r FROM public.get_filtered_objects_paginated(slugs, p_fields := ARRAY['zzz_opa_field'], p_sort_column := 'max_snr', p_sort_direction := 'desc');
  IF pg_temp.opa_names(r.targets) <> ARRAY['OPA-M2', 'OPA-M5', 'OPA-M1', 'OPA-M3'] THEN RAISE EXCEPTION 'OPA 6 public: legacy sort by S/N %', pg_temp.opa_names(r.targets); END IF;
  SELECT * INTO r FROM public.catalog_query_objects(field, slugs, p_sort_column := 'max_exposure_time', p_sort_direction := 'asc');
  IF pg_temp.opa_names(r.targets) <> ARRAY['OPA-M3', 'OPA-M1', 'OPA-M5', 'OPA-M2'] THEN RAISE EXCEPTION 'OPA 6 public: sort by exposure %', pg_temp.opa_names(r.targets); END IF;
  SELECT * INTO r FROM public.catalog_query_objects(field, slugs, p_sort_column := 'n_spectra', p_sort_direction := 'desc');
  IF (SELECT count(*) FROM jsonb_array_elements(r.targets) e WHERE (e ->> 'n_spectra')::int <> 1) > 0 THEN
    RAISE EXCEPTION 'OPA 6 public: n_spectra %', r.targets;
  END IF;

  -- keyset: page size 1, the cursor carries the viewer's value, and the walk is the sorted list
  SELECT * INTO r FROM public.catalog_query_objects(field, slugs, p_sort_column := 'max_snr', p_sort_direction := 'desc', p_page_size := 2);
  IF r.next_sort_num <> 12 THEN RAISE EXCEPTION 'OPA 6 public: the cursor carries % (the viewer''s value is 12)', r.next_sort_num; END IF;
  SELECT * INTO r FROM public.catalog_query_objects(field, slugs, p_sort_column := 'max_snr', p_sort_direction := 'desc', p_page_size := 1,
    p_after_sort_num := r.next_sort_num, p_after_tiebreak := r.next_tiebreak);
  IF pg_temp.opa_names(r.targets) <> ARRAY['OPA-M1'] OR r.next_sort_num <> 10 THEN
    RAISE EXCEPTION 'OPA 6 public: keyset page % / cursor %', pg_temp.opa_names(r.targets), r.next_sort_num;
  END IF;
  SELECT * INTO r FROM public.get_filtered_objects_paginated(slugs, p_fields := ARRAY['zzz_opa_field'], p_sort_column := 'max_snr', p_sort_direction := 'desc', p_page_size := 3);
  IF r.next_sort_num <> 10 THEN RAISE EXCEPTION 'OPA 6 public: legacy cursor %', r.next_sort_num; END IF;

  -- range filters, tree and legacy: S/N >= 15 is M2 alone; S/N <= 10 is M1 and M3
  IF ARRAY(SELECT o.object_name FROM unnest(public.catalog_match_ids('objects', '{"and": [{"col": "field", "op": "eq", "v": "zzz_opa_field"}, {"col": "max_snr", "op": "gte", "v": 15}]}')) i
           JOIN objects o ON o.object_id = i ORDER BY 1) <> ARRAY['OPA-M2'] THEN
    RAISE EXCEPTION 'OPA 6 public: tree S/N >= 15';
  END IF;
  IF ARRAY(SELECT o.object_name FROM unnest(public.catalog_match_ids('objects', '{"and": [{"col": "field", "op": "eq", "v": "zzz_opa_field"}, {"col": "max_snr", "op": "lte", "v": 10}]}')) i
           JOIN objects o ON o.object_id = i ORDER BY 1) <> ARRAY['OPA-M1', 'OPA-M3'] THEN
    RAISE EXCEPTION 'OPA 6 public: tree S/N <= 10';
  END IF;
  IF ARRAY(SELECT o.object_name FROM unnest(public.catalog_match_ids('objects', '{"and": [{"col": "field", "op": "eq", "v": "zzz_opa_field"}, {"col": "max_exposure_time", "op": "gt", "v": 2500}]}')) i
           JOIN objects o ON o.object_id = i ORDER BY 1) <> '{}'::text[] THEN
    RAISE EXCEPTION 'OPA 6 public: tree exposure > 2500 matched a hidden member';
  END IF;
  -- the same through the list wrapper, which compiles them against its joined exceptions
  SELECT * INTO r FROM public.catalog_query_objects('{"and": [{"col": "field", "op": "eq", "v": "zzz_opa_field"}, {"col": "max_snr", "op": "gte", "v": 15}]}', slugs);
  IF pg_temp.opa_names(r.targets) <> ARRAY['OPA-M2'] OR r.total_count <> 1 THEN RAISE EXCEPTION 'OPA 6 public: wrapper S/N >= 15 %', pg_temp.opa_names(r.targets); END IF;
  SELECT * INTO r FROM public.catalog_query_objects('{"and": [{"col": "field", "op": "eq", "v": "zzz_opa_field"}, {"col": "max_snr", "op": "between", "v": [4, 10]}]}', slugs,
    p_sort_column := 'max_snr', p_sort_direction := 'desc');
  IF pg_temp.opa_names(r.targets) <> ARRAY['OPA-M1', 'OPA-M3'] THEN RAISE EXCEPTION 'OPA 6 public: wrapper S/N in [4, 10] %', pg_temp.opa_names(r.targets); END IF;
  SELECT * INTO r FROM public.catalog_query_objects('{"and": [{"col": "field", "op": "eq", "v": "zzz_opa_field"}, {"col": "max_exposure_time", "op": "lt", "v": 1500}]}', slugs);
  IF pg_temp.opa_names(r.targets) <> ARRAY['OPA-M1', 'OPA-M3', 'OPA-M5'] THEN RAISE EXCEPTION 'OPA 6 public: wrapper exposure < 1500 %', pg_temp.opa_names(r.targets); END IF;
  SELECT * INTO r FROM public.get_filtered_objects_paginated(slugs, p_fields := ARRAY['zzz_opa_field'], p_max_snr_min := 15);
  IF pg_temp.opa_names(r.targets) <> ARRAY['OPA-M2'] OR r.total_count <> 1 THEN RAISE EXCEPTION 'OPA 6 public: legacy S/N >= 15 %', pg_temp.opa_names(r.targets); END IF;
  IF ARRAY(SELECT * FROM public.get_filtered_object_ids(slugs, p_fields := ARRAY['zzz_opa_field'], p_max_snr_max := 10)) <> ARRAY['OPA-M1', 'OPA-M3'] THEN
    RAISE EXCEPTION 'OPA 6 public: id list S/N <= 10';
  END IF;
  IF ARRAY(SELECT c.object_name FROM public.get_csv_export_objects(slugs, p_fields := ARRAY['zzz_opa_field'], p_max_exposure_time_min := 1100) c) <> ARRAY['OPA-M2', 'OPA-M5'] THEN
    RAISE EXCEPTION 'OPA 6 public: CSV exposure >= 1100';
  END IF;
  -- the CSV names the files of the spectra it counts: not a hidden program's, not a draft's
  IF ARRAY(SELECT c.spectrum_files FROM public.get_csv_export_objects(slugs, p_fields := ARRAY['zzz_opa_field']) c)
     <> ARRAY['opa_m1_pub_spec.fits', 'opa_m2_pub_spec.fits', 'opa_m3_pub_spec.fits', 'opa_m5_pub_spec.fits'] THEN
    RAISE EXCEPTION 'OPA 6 public: CSV spectrum files %', ARRAY(SELECT c.spectrum_files FROM public.get_csv_export_objects(slugs, p_fields := ARRAY['zzz_opa_field']) c);
  END IF;

  -- gratings (P's G395M, M5's draft G140H), every mode
  SELECT * INTO r FROM public.get_filtered_objects_paginated(slugs, p_fields := ARRAY['zzz_opa_field'], p_gratings := ARRAY['G395M']);
  IF pg_temp.opa_names(r.targets) <> '{}'::text[] THEN RAISE EXCEPTION 'OPA 6 public: G395M matched %', pg_temp.opa_names(r.targets); END IF;
  SELECT * INTO r FROM public.get_filtered_objects_paginated(slugs, p_fields := ARRAY['zzz_opa_field'], p_gratings := ARRAY['G395M', 'G140H'], p_gratings_mode := 'none');
  IF pg_temp.opa_names(r.targets) <> ARRAY['OPA-M1', 'OPA-M2', 'OPA-M3', 'OPA-M5'] THEN RAISE EXCEPTION 'OPA 6 public: none of G395M/G140H %', pg_temp.opa_names(r.targets); END IF;
  SELECT * INTO r FROM public.get_filtered_objects_paginated(slugs, p_fields := ARRAY['zzz_opa_field'], p_gratings := ARRAY['G140M', 'G395M'], p_gratings_mode := 'all');
  IF pg_temp.opa_names(r.targets) <> '{}'::text[] THEN RAISE EXCEPTION 'OPA 6 public: all of G140M+G395M %', pg_temp.opa_names(r.targets); END IF;
  IF ARRAY(SELECT * FROM public.get_filtered_object_ids(slugs, p_fields := ARRAY['zzz_opa_field'], p_gratings := ARRAY['G140M'])) <> ARRAY['OPA-M3'] THEN
    RAISE EXCEPTION 'OPA 6 public: id list G140M';
  END IF;

  -- observation and program filters
  SELECT * INTO r FROM public.get_filtered_objects_paginated(slugs, p_fields := ARRAY['zzz_opa_field'], p_observations := ARRAY['opa_obs_prv']);
  IF pg_temp.opa_names(r.targets) <> '{}'::text[] THEN RAISE EXCEPTION 'OPA 6 public: observation filter %', pg_temp.opa_names(r.targets); END IF;

  -- search: a P target name finds nothing; the public one finds its object
  SELECT * INTO r FROM public.catalog_query_objects(field, slugs, p_search := 'opa-m1-prop');
  IF pg_temp.opa_names(r.targets) <> '{}'::text[] THEN RAISE EXCEPTION 'OPA 6 public: tree search found a hidden member: %', pg_temp.opa_names(r.targets); END IF;
  SELECT * INTO r FROM public.get_filtered_objects_paginated(slugs, p_search := 'opa_obs_prv');
  IF pg_temp.opa_names(r.targets) <> '{}'::text[] THEN RAISE EXCEPTION 'OPA 6 public: legacy search found a hidden observation'; END IF;
  SELECT * INTO r FROM public.catalog_query_objects(field, slugs, p_search := 'opa-m1-pub');
  IF pg_temp.opa_names(r.targets) <> ARRAY['OPA-M1'] THEN RAISE EXCEPTION 'OPA 6 public: tree search %', pg_temp.opa_names(r.targets); END IF;
  IF ARRAY(SELECT * FROM public.get_filtered_object_ids(slugs, p_search := 'opa_obs_pub')) <> ARRAY['OPA-M1', 'OPA-M2', 'OPA-M3', 'OPA-M5'] THEN
    RAISE EXCEPTION 'OPA 6 public: id list search';
  END IF;

  -- previous / next in the S/N order: M5 sits between M2 and M1
  SELECT * INTO adj FROM public.get_adjacent_objects('OPA-M5', slugs, p_fields := ARRAY['zzz_opa_field'], p_sort_column := 'max_snr', p_sort_direction := 'desc');
  IF adj.prev_object_name <> 'OPA-M2' OR adj.next_object_name <> 'OPA-M1' OR adj.current_index <> 2 THEN
    RAISE EXCEPTION 'OPA 6 public: adjacent %', adj;
  END IF;
  RAISE NOTICE 'OK 6: a public reader''s sort, filters, search, cursor, prev / next, ids and CSV follow their values';
END $$;
RESET ROLE;

-- a member of P (not Q): M4 is read in part, M1 / M3 whole
SELECT set_config('request.jwt.claims', '{"sub":"00000000-0000-0000-0000-0000000c0a03","role":"authenticated"}', true);
SET LOCAL ROLE authenticated;
DO $$
DECLARE
  slugs text[] := public.accessible_program_slugs();
  field jsonb := '{"col": "field", "op": "eq", "v": "zzz_opa_field"}';
  r record; row jsonb;
BEGIN
  -- S/N: M3 50, M4 40 (stored 60), M1 30, M2 20, M5 12
  SELECT * INTO r FROM public.catalog_query_objects(field, slugs, p_sort_column := 'max_snr', p_sort_direction := 'desc');
  IF pg_temp.opa_names(r.targets) <> ARRAY['OPA-M3', 'OPA-M4', 'OPA-M1', 'OPA-M2', 'OPA-M5'] THEN
    RAISE EXCEPTION 'OPA 6 member: sort by S/N %', pg_temp.opa_names(r.targets);
  END IF;
  SELECT e INTO row FROM jsonb_array_elements(r.targets) e WHERE e ->> 'object_name' = 'OPA-M4';
  IF (row ->> 'max_snr')::float8 <> 40 OR row -> 'programs' <> '["zzz_opa_p"]'::jsonb OR row -> 'gratings' <> '["PRISM"]'::jsonb THEN
    RAISE EXCEPTION 'OPA 6 member: M4 row %', row;
  END IF;
  -- keyset after M3: the cursor is M4's 40, not its stored 60
  SELECT * INTO r FROM public.catalog_query_objects(field, slugs, p_sort_column := 'max_snr', p_sort_direction := 'desc', p_page_size := 2);
  IF r.next_sort_num <> 40 THEN RAISE EXCEPTION 'OPA 6 member: cursor %', r.next_sort_num; END IF;
  -- Q's grating, S/N and target are not the member's
  SELECT * INTO r FROM public.get_filtered_objects_paginated(slugs, p_fields := ARRAY['zzz_opa_field'], p_gratings := ARRAY['G395H']);
  IF pg_temp.opa_names(r.targets) <> '{}'::text[] THEN RAISE EXCEPTION 'OPA 6 member: G395H matched %', pg_temp.opa_names(r.targets); END IF;
  IF ARRAY(SELECT o.object_name FROM unnest(public.catalog_match_ids('objects', '{"and": [{"col": "field", "op": "eq", "v": "zzz_opa_field"}, {"col": "max_snr", "op": "gt", "v": 55}]}')) i
           JOIN objects o ON o.object_id = i ORDER BY 1) <> '{}'::text[] THEN
    RAISE EXCEPTION 'OPA 6 member: tree S/N > 55 matched a hidden member';
  END IF;
  SELECT * INTO r FROM public.catalog_query_objects(field, slugs, p_search := 'opa-m4-q');
  IF pg_temp.opa_names(r.targets) <> '{}'::text[] THEN RAISE EXCEPTION 'OPA 6 member: search found Q''s target'; END IF;
  SELECT * INTO r FROM public.get_filtered_objects_paginated(slugs, p_fields := ARRAY['zzz_opa_field'], p_filter_programs := ARRAY['zzz_opa_p']);
  IF pg_temp.opa_names(r.targets) <> ARRAY['OPA-M1', 'OPA-M3', 'OPA-M4'] THEN RAISE EXCEPTION 'OPA 6 member: program filter %', pg_temp.opa_names(r.targets); END IF;
  -- previous / next by S/N: M4 sits between M3 and M1 on its own 40
  IF (SELECT ARRAY[a.prev_object_name, a.next_object_name] FROM public.get_adjacent_objects('OPA-M4', slugs,
        p_fields := ARRAY['zzz_opa_field'], p_sort_column := 'max_snr', p_sort_direction := 'desc') a) <> ARRAY['OPA-M3', 'OPA-M1'] THEN
    RAISE EXCEPTION 'OPA 6 member: adjacent';
  END IF;
  RAISE NOTICE 'OK 6: a one-program member''s sort, filters, search and cursor follow their values';
END $$;
RESET ROLE;

-- the service role with the member's explicit scope (the bearer API)
SELECT set_config('request.jwt.claims', '{"role":"service_role"}', true);
SET LOCAL ROLE service_role;
DO $$
DECLARE
  slugs text[] := ARRAY(SELECT program_slug FROM programs WHERE is_public) || ARRAY['zzz_opa_p'];
  r record;
BEGIN
  SELECT * INTO r FROM public.catalog_query_objects('{"col": "field", "op": "eq", "v": "zzz_opa_field"}', slugs, p_sort_column := 'max_snr', p_sort_direction := 'desc');
  IF pg_temp.opa_names(r.targets) <> ARRAY['OPA-M3', 'OPA-M4', 'OPA-M1', 'OPA-M2', 'OPA-M5'] THEN
    RAISE EXCEPTION 'OPA 6 service role: sort by S/N %', pg_temp.opa_names(r.targets);
  END IF;
  IF ARRAY(SELECT o.object_name FROM unnest(public.catalog_match_ids('objects', '{"and": [{"col": "field", "op": "eq", "v": "zzz_opa_field"}, {"col": "max_snr", "op": "gt", "v": 55}]}', slugs)) i
           JOIN objects o ON o.object_id = i ORDER BY 1) <> '{}'::text[] THEN
    RAISE EXCEPTION 'OPA 6 service role: tree S/N > 55 matched a hidden member';
  END IF;
  -- and with every program, the stored order
  SELECT * INTO r FROM public.catalog_query_objects('{"col": "field", "op": "eq", "v": "zzz_opa_field"}', ARRAY(SELECT program_slug FROM programs),
    p_include_unpublished := true, p_sort_column := 'max_snr', p_sort_direction := 'desc');
  IF pg_temp.opa_names(r.targets) <> ARRAY['OPA-M5', 'OPA-M4', 'OPA-M3', 'OPA-M1', 'OPA-M2'] THEN
    RAISE EXCEPTION 'OPA 6 admin scope: sort by S/N %', pg_temp.opa_names(r.targets);
  END IF;
  RAISE NOTICE 'OK 6: the service role with an explicit scope gets the same values';
END $$;
RESET ROLE;

-- ---------------------------------------------------------------------------
-- 7. What a caller passes cannot widen what it reads; the pages and the sync
--    read the same values
-- ---------------------------------------------------------------------------
-- a signed-in non-admin: p_include_unpublished and programs it does not read
-- change nothing (the arguments are the service role's, which has no session)
SELECT set_config('request.jwt.claims', '{"sub":"00000000-0000-0000-0000-0000000c0a02","role":"authenticated"}', true);
SET LOCAL ROLE authenticated;
DO $$
DECLARE
  slugs text[] := public.accessible_program_slugs();
  every text[] := ARRAY['zzz_opa_pub', 'zzz_opa_p', 'zzz_opa_q'];
  field jsonb := '{"col": "field", "op": "eq", "v": "zzz_opa_field"}';
  r record; v record; names text[];
BEGIN
  -- M5's draft G140H (S/N 99) is in the stored columns and the all-status rows
  SELECT a.* INTO v FROM objects o, public.object_scoped_aggregates(o.object_id, slugs, true) a WHERE o.object_name = 'OPA-M5';
  IF v.max_snr <> 12 OR v.gratings <> ARRAY['PRISM'] OR v.n_spectra <> 1 THEN
    RAISE EXCEPTION 'OPA 7: a non-admin''s p_include_unpublished read a draft: %', v;
  END IF;
  SELECT * INTO r FROM public.catalog_query_objects(field, slugs, p_include_unpublished := true, p_sort_column := 'max_snr', p_sort_direction := 'desc');
  IF pg_temp.opa_names(r.targets) <> ARRAY['OPA-M2', 'OPA-M5', 'OPA-M1', 'OPA-M3'] THEN
    RAISE EXCEPTION 'OPA 7: a non-admin''s p_include_unpublished sorted on a draft: %', pg_temp.opa_names(r.targets);
  END IF;
  SELECT * INTO r FROM public.get_filtered_objects_paginated(slugs, p_fields := ARRAY['zzz_opa_field'], p_include_unpublished := true, p_gratings := ARRAY['G140H']);
  IF pg_temp.opa_names(r.targets) <> '{}'::text[] THEN
    RAISE EXCEPTION 'OPA 7: a non-admin''s p_include_unpublished matched a draft grating: %', pg_temp.opa_names(r.targets);
  END IF;
  -- programs the caller does not read: M1's P member (S/N 30) and M3's (50)
  SELECT a.* INTO v FROM objects o, public.object_scoped_aggregates(o.object_id, every, false) a WHERE o.object_name = 'OPA-M1';
  IF v.max_snr <> 10 OR v.programs <> ARRAY['zzz_opa_pub'] THEN
    RAISE EXCEPTION 'OPA 7: programs a non-admin passed but does not read reached its values: %', v;
  END IF;
  SELECT * INTO r FROM public.get_filtered_objects_paginated(every, p_fields := ARRAY['zzz_opa_field'], p_max_snr_min := 25);
  IF pg_temp.opa_names(r.targets) <> '{}'::text[] THEN
    RAISE EXCEPTION 'OPA 7: programs a non-admin passed but does not read reached a filter: %', pg_temp.opa_names(r.targets);
  END IF;

  -- the CSV export pages on the object name: two pages of two, no repeat
  names := ARRAY(SELECT c.object_name FROM public.get_csv_export_objects(slugs, p_fields := ARRAY['zzz_opa_field'], p_page_size := 2) c);
  names := names || ARRAY(SELECT c.object_name FROM public.get_csv_export_objects(slugs, p_fields := ARRAY['zzz_opa_field'],
                                                                                  p_after_object_name := names[2], p_page_size := 2) c);
  IF names <> ARRAY['OPA-M1', 'OPA-M2', 'OPA-M3', 'OPA-M5'] THEN
    RAISE EXCEPTION 'OPA 7: CSV export pages %', names;
  END IF;
  -- the id list applies the photometry filters it takes (no OPA object has photometry)
  IF cardinality(ARRAY(SELECT * FROM public.get_filtered_object_ids(slugs, p_fields := ARRAY['zzz_opa_field'], p_has_photometry := true))) <> 0
     OR cardinality(ARRAY(SELECT * FROM public.get_filtered_object_ids(slugs, p_fields := ARRAY['zzz_opa_field'], p_photo_z_min := 0))) <> 0 THEN
    RAISE EXCEPTION 'OPA 7: the id list ignores its photometry filters';
  END IF;
  RAISE NOTICE 'OK 7: a non-admin''s flag and programs widen nothing; the CSV export pages; the id list filters on photometry';
END $$;
RESET ROLE;

-- the sync reads the values the helper gives, a stale stored S/N included
SELECT set_config('request.jwt.claims', '', true);
DO $$
DECLARE r record;
BEGIN
  SELECT o.object_id, o.object_name, o.ra, o.dec INTO r FROM objects o WHERE o.object_name = 'OPA-M2';
  PERFORM public.apply_object_reconciliation('zzz_opa_field', '[]'::jsonb, '[]'::jsonb,
    jsonb_build_array(jsonb_build_object('object_id', r.object_id, 'object_name', r.object_name, 'ra', r.ra, 'dec', r.dec,
      'n_targets', 1, 'n_spectra', 1, 'programs', ARRAY['zzz_opa_pub'], 'gratings', ARRAY['PRISM'],
      'observations', ARRAY['opa_obs_pub'], 'max_snr', 25, 'max_exposure_time', 2000, 'reactivate', false,
      'member_target_db_ids', (SELECT array_agg(target_id) FROM targets WHERE object_id = r.object_id))),
    '{}'::integer[]);
END $$;
SELECT set_config('request.jwt.claims', '{"role":"service_role"}', true);
SET LOCAL ROLE service_role;
DO $$
DECLARE n int;
BEGIN
  WITH sets AS (
    SELECT array_agg(program_slug) AS s FROM programs
    UNION ALL SELECT array_agg(program_slug) FROM programs WHERE is_public
    UNION ALL SELECT (SELECT array_agg(q.program_slug) FROM programs q WHERE q.is_public OR q.program_slug = p.program_slug)
      FROM programs p WHERE NOT p.is_public
  ),
  synced AS (
    SELECT sets.s, m.u, e
    FROM sets CROSS JOIN (VALUES (false), (true)) m(u)
    CROSS JOIN LATERAL public.get_objects_for_sync(sets.s, p_limit := 100000, p_include_counts := false, p_include_unpublished := m.u) g
    CROSS JOIN LATERAL jsonb_array_elements(g.objects) e
    WHERE e ->> 'field' = 'zzz_opa_field'
  )
  SELECT count(*) INTO n
  FROM synced y
  CROSS JOIN LATERAL public.object_scoped_aggregates((y.e ->> 'object_id')::int, y.s, y.u) a
  WHERE ((y.e ->> 'n_targets')::int, (y.e ->> 'n_spectra')::int, (y.e ->> 'max_snr')::float8, (y.e ->> 'max_exposure_time')::float8,
         ARRAY(SELECT jsonb_array_elements_text(y.e -> 'programs')), ARRAY(SELECT jsonb_array_elements_text(y.e -> 'gratings')))
        IS DISTINCT FROM (a.n_targets, a.n_spectra, a.max_snr, a.max_exposure_time, a.programs, a.gratings);
  IF n > 0 THEN RAISE EXCEPTION 'OPA 7: % synced objects carry values other than the helper''s', n; END IF;
  IF (SELECT (e ->> 'max_snr')::float8 FROM public.get_objects_for_sync(ARRAY(SELECT program_slug FROM programs), p_limit := 100000, p_include_counts := false) g,
             jsonb_array_elements(g.objects) e WHERE e ->> 'object_name' = 'OPA-M2') <> 20 THEN
    RAISE EXCEPTION 'OPA 7: the sync carried a stale stored S/N';
  END IF;
  RAISE NOTICE 'OK 7: the sync''s aggregates are the helper''s, for every program set and both modes';
END $$;
RESET ROLE;

ROLLBACK;

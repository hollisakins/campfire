-- Guard: migrate_renamed_observation carries user-made state from an
-- observation to its renamed re-reduction, refuses when removing the old one
-- would orphan an object holding user state, and is admin-only and idempotent.
--
-- Seed-independent: builds its own programs, observations, objects, targets.
--
-- Run locally:
--   eval "$(supabase status -o env | grep '^DB_URL=')"
--   psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_rename_migration.sql
BEGIN;

INSERT INTO auth.users (id, email) VALUES
  ('00000000-0000-0000-0000-0000000f2b01', 'zzz-rm-admin@test.invalid'),
  ('00000000-0000-0000-0000-0000000f2b02', 'zzz-rm-user@test.invalid');
INSERT INTO user_profiles (user_id, username, full_name, is_admin, is_link_account, can_comment, can_inspect) VALUES
  ('00000000-0000-0000-0000-0000000f2b01', 'zzz-rm-admin', 'ZZZ RM Admin', true,  false, true, true),
  ('00000000-0000-0000-0000-0000000f2b02', 'zzz-rm-user',  'ZZZ RM User',  false, false, true, true);

INSERT INTO programs (program_slug, program_name, is_public) VALUES
  ('zzz_rm_oldp', 'RM old', false), ('zzz_rm_newp', 'RM new', false);
INSERT INTO observations (observation, program_slug, jwst_program_id, field) VALUES
  ('zzz_rm_old', 'zzz_rm_oldp', 9402, 'zzz_rm_field'),
  ('zzz_rm_new', 'zzz_rm_newp', 9402, 'zzz_rm_field'),
  ('zzz_rm_x',   'zzz_rm_newp', 9403, 'zzz_rm_field');
INSERT INTO user_program_access (user_id, program_slug) VALUES
  ('00000000-0000-0000-0000-0000000f2b02', 'zzz_rm_oldp');

-- A: old_1 + (later) new_1, signed off.  B: old_2 only, signed off (at risk
-- until new_2 joins).  C: old_3 (unpaired, carries a comment) + a target from
-- another observation, so C survives the removal and takes the comment.
INSERT INTO objects (object_name, field, ra, dec, programs, observations, has_published_spectrum) VALUES
  ('ZZZ-RM-A', 'zzz_rm_field', 150.00, 2.0, '{zzz_rm_oldp}', '{zzz_rm_old}', true),
  ('ZZZ-RM-B', 'zzz_rm_field', 150.10, 2.0, '{zzz_rm_oldp}', '{zzz_rm_old}', true),
  ('ZZZ-RM-C', 'zzz_rm_field', 150.20, 2.0, '{zzz_rm_oldp}', '{zzz_rm_old}', true);
INSERT INTO targets (target_name, field, ra, dec, program_slug, observation, object_id) VALUES
  ('zzz_rm_old_1', 'zzz_rm_field', 150.00, 2.0, 'zzz_rm_oldp', 'zzz_rm_old', (SELECT object_id FROM objects WHERE object_name = 'ZZZ-RM-A')),
  ('zzz_rm_old_2', 'zzz_rm_field', 150.10, 2.0, 'zzz_rm_oldp', 'zzz_rm_old', (SELECT object_id FROM objects WHERE object_name = 'ZZZ-RM-B')),
  ('zzz_rm_old_3', 'zzz_rm_field', 150.20, 2.0, 'zzz_rm_oldp', 'zzz_rm_old', (SELECT object_id FROM objects WHERE object_name = 'ZZZ-RM-C')),
  ('zzz_rm_x_3',   'zzz_rm_field', 150.20, 2.0, 'zzz_rm_newp', 'zzz_rm_x',   (SELECT object_id FROM objects WHERE object_name = 'ZZZ-RM-C'));
INSERT INTO spectra (target_name, grating, filter, fits_path, deploy_status, science_hash, do_not_use, do_not_use_note, do_not_use_by, do_not_use_at) VALUES
  ('zzz_rm_old_1', 'PRISM', 'CLEAR', '/tmp/zzz_rm_old_1_prism.fits', 'published', 'sha256:' || repeat('a', 64), true, 'overlap', 'RM Inspector', '2026-01-02'),
  ('zzz_rm_old_2', 'PRISM', 'CLEAR', '/tmp/zzz_rm_old_2_prism.fits', 'published', 'sha256:' || repeat('a', 64), false, NULL, NULL, NULL);
UPDATE objects SET redshift_quality = 3, last_inspected_at = clock_timestamp()
WHERE object_name IN ('ZZZ-RM-A', 'ZZZ-RM-B');

-- The re-reduction, deployed under the new name: new_1 joins A.
INSERT INTO targets (target_name, field, ra, dec, program_slug, observation, object_id) VALUES
  ('zzz_rm_new_1', 'zzz_rm_field', 150.00, 2.0, 'zzz_rm_newp', 'zzz_rm_new', (SELECT object_id FROM objects WHERE object_name = 'ZZZ-RM-A'));
INSERT INTO spectra (target_name, grating, filter, fits_path, deploy_status, science_hash) VALUES
  ('zzz_rm_new_1', 'PRISM', 'CLEAR', '/tmp/zzz_rm_new_1_prism.fits', 'published', 'sha256:' || repeat('b', 64));

INSERT INTO comments (target_id, user_id, content) VALUES
  ((SELECT target_id FROM targets WHERE target_name = 'zzz_rm_old_1'), '00000000-0000-0000-0000-0000000f2b02', 'on old_1'),
  ((SELECT target_id FROM targets WHERE target_name = 'zzz_rm_old_3'), '00000000-0000-0000-0000-0000000f2b02', 'on old_3');
INSERT INTO share_links (token, label, observation, link_user_id, link_password, created_by) VALUES
  ('zzz-rm-token', 'rm', 'zzz_rm_old', '00000000-0000-0000-0000-0000000f2b02', 'x',
   '00000000-0000-0000-0000-0000000f2b01');

CREATE OR REPLACE FUNCTION pg_temp.zzz_as(p_uid text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  PERFORM set_config('request.jwt.claims', json_build_object('sub', p_uid, 'role', 'authenticated')::text, true);
END $$;
GRANT EXECUTE ON FUNCTION pg_temp.zzz_as(text) TO authenticated, anon;

-- 1. Admin-only.
DO $$
BEGIN
  IF has_function_privilege('anon', 'public.migrate_renamed_observation(text, text, boolean, boolean)', 'EXECUTE') THEN
    RAISE EXCEPTION 'anon can call migrate_renamed_observation';
  END IF;
END $$;
SET LOCAL ROLE authenticated;
SELECT pg_temp.zzz_as('00000000-0000-0000-0000-0000000f2b02');
DO $$
BEGIN
  BEGIN
    PERFORM public.migrate_renamed_observation('zzz_rm_old', 'zzz_rm_new');
    RAISE EXCEPTION 'a non-admin ran migrate_renamed_observation';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
END $$;
RESET ROLE;

SET LOCAL ROLE authenticated;
SELECT pg_temp.zzz_as('00000000-0000-0000-0000-0000000f2b01');
DO $$
DECLARE
  r jsonb;
  a integer := (SELECT object_id FROM objects WHERE object_name = 'ZZZ-RM-A');
  c integer := (SELECT object_id FROM objects WHERE object_name = 'ZZZ-RM-C');
  old1 integer := (SELECT target_id FROM targets WHERE target_name = 'zzz_rm_old_1');
  new1 integer := (SELECT target_id FROM targets WHERE target_name = 'zzz_rm_new_1');
  new_sid integer := (SELECT spectrum_id FROM spectra WHERE target_name = 'zzz_rm_new_1');
BEGIN
  -- 2. Dry run: the plan, the blocker (B), and no writes.
  r := public.migrate_renamed_observation('zzz_rm_old', 'zzz_rm_new');
  IF (r->>'applied')::boolean THEN RAISE EXCEPTION 'dry run reported applied'; END IF;
  IF (r->'targets'->>'paired')::int <> 1 OR (r->'targets'->>'old_only')::int <> 2 THEN
    RAISE EXCEPTION 'pairing wrong: %', r->'targets';
  END IF;
  IF r->'at_risk_objects' <> '["ZZZ-RM-B"]'::jsonb THEN
    RAISE EXCEPTION 'expected B at risk, got %', r->'at_risk_objects';
  END IF;
  IF (r->'spectra'->>'marks_copy')::int <> 1 OR (r->'comments'->>'to_new_target')::int <> 1
     OR (r->'comments'->>'to_object')::int <> 1 OR (r->>'grants')::int <> 1
     OR (r->>'share_links')::int <> 1 OR (r->>'reviewed_objects')::int <> 1 THEN
    RAISE EXCEPTION 'plan counts wrong: %', r;
  END IF;
  IF (SELECT target_id FROM comments WHERE content = 'on old_1') <> old1 THEN
    RAISE EXCEPTION 'dry run wrote';
  END IF;

  -- 3. Apply refuses on the blocker.
  BEGIN
    PERFORM public.migrate_renamed_observation('zzz_rm_old', 'zzz_rm_new', true);
    RAISE EXCEPTION 'apply ran despite an at-risk object';
  EXCEPTION WHEN raise_exception THEN
    IF SQLERRM NOT LIKE 'migrate_renamed_observation refused%' THEN RAISE; END IF;
  END;
END $$;
RESET ROLE;

-- new_2 joins B, so B survives the removal.
INSERT INTO targets (target_name, field, ra, dec, program_slug, observation, object_id) VALUES
  ('zzz_rm_new_2', 'zzz_rm_field', 150.10, 2.0, 'zzz_rm_newp', 'zzz_rm_new', (SELECT object_id FROM objects WHERE object_name = 'ZZZ-RM-B'));

SET LOCAL ROLE authenticated;
SELECT pg_temp.zzz_as('00000000-0000-0000-0000-0000000f2b01');
DO $$
DECLARE
  r jsonb;
  a integer := (SELECT object_id FROM objects WHERE object_name = 'ZZZ-RM-A');
  c integer := (SELECT object_id FROM objects WHERE object_name = 'ZZZ-RM-C');
  new1 integer := (SELECT target_id FROM targets WHERE target_name = 'zzz_rm_new_1');
  new_sid integer := (SELECT spectrum_id FROM spectra WHERE target_name = 'zzz_rm_new_1');
BEGIN
  -- 4. Apply moves everything.
  r := public.migrate_renamed_observation('zzz_rm_old', 'zzz_rm_new', true);
  IF NOT (r->>'applied')::boolean THEN RAISE EXCEPTION 'not applied: %', r; END IF;
  IF (SELECT target_id FROM comments WHERE content = 'on old_1') <> new1 THEN
    RAISE EXCEPTION 'paired comment not moved to the new target';
  END IF;
  IF (SELECT object_id FROM comments WHERE content = 'on old_3') IS DISTINCT FROM c
     OR (SELECT target_id FROM comments WHERE content = 'on old_3') IS NOT NULL THEN
    RAISE EXCEPTION 'unpaired comment not moved to its object';
  END IF;
  -- the mark comes with its author and time, on the old content's hash: the
  -- new reduction needs review
  IF (SELECT (do_not_use, do_not_use_note, do_not_use_by, do_not_use_at, do_not_use_hash) FROM spectra WHERE spectrum_id = new_sid)
     IS DISTINCT FROM (true, 'overlap'::text, 'RM Inspector'::text, '2026-01-02'::timestamptz, 'sha256:' || repeat('a', 64)) THEN
    RAISE EXCEPTION 'the do-not-use mark was not carried over';
  END IF;
  IF NOT (SELECT needs_review FROM objects WHERE object_id = a) THEN
    RAISE EXCEPTION 'a mark carried onto another reduction must put the object up for review';
  END IF;
  IF (SELECT observation FROM share_links WHERE token = 'zzz-rm-token') <> 'zzz_rm_new' THEN
    RAISE EXCEPTION 'share link not repointed';
  END IF;
  IF (SELECT reviewed_spectrum_ids FROM objects WHERE object_id = a) <> ARRAY[new_sid] THEN
    RAISE EXCEPTION 'reviewed set not swapped: %', (SELECT reviewed_spectrum_ids FROM objects WHERE object_id = a);
  END IF;

  -- 5. Idempotent.
  r := public.migrate_renamed_observation('zzz_rm_old', 'zzz_rm_new', true);
  IF (r->'written'->>'comments_to_new_target')::int <> 0 OR (r->'written'->>'marks_copied')::int <> 0
     OR (r->'written'->>'grants')::int <> 0 OR (r->'written'->>'reviewed_objects')::int <> 0 THEN
    RAISE EXCEPTION 'second apply wrote again: %', r->'written';
  END IF;
END $$;
RESET ROLE;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM user_program_access
                 WHERE user_id = '00000000-0000-0000-0000-0000000f2b02' AND program_slug = 'zzz_rm_newp') THEN
    RAISE EXCEPTION 'grant not copied';
  END IF;
  -- 6. Removing the old observation's spectra leaves A up for review because of
  --    the carried mark alone: the reviewed set names the new spectrum, A's
  --    only remaining member, so clearing the mark clears the badge.
  DELETE FROM spectra WHERE target_name LIKE 'zzz_rm_old_%';
  UPDATE spectra SET do_not_use = false WHERE target_name = 'zzz_rm_new_1';
  IF (SELECT needs_review FROM objects WHERE object_name = 'ZZZ-RM-A') THEN
    RAISE EXCEPTION 'A still needs review after the old spectra are gone';
  END IF;
END $$;

ROLLBACK;

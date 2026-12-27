-- Guard: who may comment and tag. Every internal account and every admin may;
-- an account that is not internal, a group login and a share link's account may
-- not, through the policies (can_comment) or the API's function
-- (list_members_edit). Neither of the last two can be given a role either.
--
-- Run locally:
--   eval "$(supabase status -o env | grep '^DB_URL=')"
--   psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_comment_rights.sql
BEGIN;

CREATE TEMP TABLE zzz_who (who text PRIMARY KEY, id uuid, may boolean) ON COMMIT DROP;
GRANT SELECT ON zzz_who TO authenticated;
INSERT INTO zzz_who VALUES
  ('admin',    '00000000-0000-0000-0000-0000000000c1', true),
  ('internal', '00000000-0000-0000-0000-0000000000c2', true),
  ('outside',  '00000000-0000-0000-0000-0000000000c3', false),
  ('group',    '00000000-0000-0000-0000-0000000000c4', false),
  ('link',     '00000000-0000-0000-0000-0000000000c5', false);

INSERT INTO auth.users (id, email) SELECT id, 'zzz-cr-' || who || '@test.invalid' FROM zzz_who;
-- The group login and the link are internal too: that must not be enough.
INSERT INTO user_profiles (user_id, username, full_name, is_admin, is_internal, is_group_account, is_link_account)
SELECT id, 'zzz-cr-' || who, 'ZZZ ' || who, who = 'admin', who IN ('internal', 'group', 'link'), who = 'group', who = 'link'
FROM zzz_who;

INSERT INTO programs (program_slug, program_name, is_public) VALUES ('zzz_cr', 'Comment Rights', true);
INSERT INTO observations (observation, program_slug, jwst_program_id, field) VALUES ('zzz_cr_obs', 'zzz_cr', 9201, 'zzz_cr_field');
INSERT INTO objects (object_id, object_name, field, ra, dec, programs, observations, n_targets, n_spectra, has_published_spectrum, is_public)
VALUES (-9201, 'ZZZ-CR-1', 'zzz_cr_field', 1, 1, ARRAY['zzz_cr'], ARRAY['zzz_cr_obs'], 1, 1, true, true);

SET LOCAL ROLE authenticated;
DO $$
DECLARE
  r record;
  v_done boolean;
BEGIN
  FOR r IN SELECT * FROM zzz_who LOOP
    PERFORM set_config('request.jwt.claims', json_build_object('sub', r.id, 'role', 'authenticated')::text, true);
    IF public.can_comment() IS DISTINCT FROM r.may THEN
      RAISE EXCEPTION '% account: can_comment() is %', r.who, public.can_comment();
    END IF;

    BEGIN
      INSERT INTO comments (object_id, user_id, content) VALUES (-9201, r.id, 'zzz');
      v_done := true;
    EXCEPTION WHEN insufficient_privilege THEN
      v_done := false;
    END;
    IF v_done <> r.may THEN RAISE EXCEPTION '% account: commenting gave %', r.who, v_done; END IF;

    BEGIN
      INSERT INTO object_lists (name, slug, created_by) VALUES ('zzz', 'zzz-cr-' || r.who, r.id);
      v_done := true;
    EXCEPTION WHEN insufficient_privilege THEN
      v_done := false;
    END;
    IF v_done <> r.may THEN RAISE EXCEPTION '% account: creating a tag gave %', r.who, v_done; END IF;
  END LOOP;
END $$;
RESET ROLE;

DO $$
DECLARE
  r record;
  v jsonb;
BEGIN
  PERFORM set_config('request.jwt.claims', '', true);
  FOR r IN SELECT * FROM zzz_who LOOP
    v := public.list_members_edit(r.id, 'zzz-cr-' || r.who, 'add', ARRAY['ZZZ-CR-1'], ARRAY['zzz_cr']);
    IF (v->>'error' IS NOT DISTINCT FROM 'cannot_comment') = r.may THEN
      RAISE EXCEPTION '% account: tagging through the API answered %', r.who, v;
    END IF;
  END LOOP;

  FOR r IN SELECT w.id, w.who, c.col FROM zzz_who w, (VALUES ('can_inspect'), ('is_admin')) c(col) WHERE w.who IN ('group', 'link') LOOP
    BEGIN
      EXECUTE format('UPDATE user_profiles SET %I = true WHERE user_id = %L', r.col, r.id);
      RAISE EXCEPTION '% account was given %', r.who, r.col;
    EXCEPTION WHEN check_violation THEN
      NULL;  -- expected
    END;
  END LOOP;

  RAISE NOTICE 'OK: internal accounts comment and tag; outside, group and link accounts do not.';
END $$;

ROLLBACK;

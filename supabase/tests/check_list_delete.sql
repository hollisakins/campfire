-- Guard: an owner can create, edit and delete a list, with objects on it.
--
-- The portal and the API (/api/v1/lists) write object_lists as the user, so
-- the policies are what decides:
--   * deleting a list that has members works. The cascade fires the membership
--     audit trigger after the list row is gone; an audit row for it would fail
--     the foreign key and take the whole delete with it. Every object that was
--     on the list is bumped (objects.updated_at), so incremental syncs drop
--     the tag from their mirrors;
--   * removing one member of a living list is still audited;
--   * another user's list, public or not, and a system list can be neither
--     edited nor deleted: the statement matches no row;
--   * a group account, an account that may not comment, and a user naming
--     somebody else as the owner cannot create a list;
--   * an owner cannot turn a list into a system list or give it away.
--
-- Run locally:
--   eval "$(supabase status -o env | grep '^DB_URL=')"
--   psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_list_delete.sql
BEGIN;

DO $$
DECLARE
  c_owner CONSTANT UUID := '00000000-0000-0000-0000-0000000003b1';
  c_other CONSTANT UUID := '00000000-0000-0000-0000-0000000003b2';
  c_group CONSTANT UUID := '00000000-0000-0000-0000-0000000003b3';
  c_mute  CONSTANT UUID := '00000000-0000-0000-0000-0000000003b4';
  c_old   CONSTANT TIMESTAMPTZ := '2020-01-01T00:00:00Z';
  v_list   INTEGER;
  v_public INTEGER;   -- c_other's, public_edit
  v_system INTEGER;   -- a system list that names c_owner as its creator
  v_a      INTEGER;
  v_b      INTEGER;
  v_n      BIGINT;
  r        RECORD;
BEGIN
  -- Fixtures ------------------------------------------------------------------
  INSERT INTO programs (program_slug, program_name, is_public)
  VALUES ('zzz_ld_pub', 'List Delete Test Public', true);

  INSERT INTO auth.users (id, email) VALUES
    (c_owner, 'zzz-ld-owner@test.invalid'),
    (c_other, 'zzz-ld-other@test.invalid'),
    (c_group, 'zzz-ld-group@test.invalid'),
    (c_mute,  'zzz-ld-mute@test.invalid');
  INSERT INTO user_profiles (user_id, username, full_name, is_admin, can_comment, is_group_account) VALUES
    (c_owner, 'zzz-ld-owner', 'ZZZ LD Owner', false, true,  false),
    (c_other, 'zzz-ld-other', 'ZZZ LD Other', false, true,  false),
    (c_group, 'zzz-ld-group', 'ZZZ LD Group', false, true,  true),
    (c_mute,  'zzz-ld-mute',  'ZZZ LD Mute',  false, false, false);

  INSERT INTO objects (object_name, field, ra, dec, programs, has_published_spectrum, is_active) VALUES
    ('TEST-LD-A', 'zzz_ld_field', 151.01, 2.51, '{zzz_ld_pub}', true, true),
    ('TEST-LD-B', 'zzz_ld_field', 151.02, 2.52, '{zzz_ld_pub}', true, true);
  SELECT object_id INTO v_a FROM objects WHERE object_name = 'TEST-LD-A';
  SELECT object_id INTO v_b FROM objects WHERE object_name = 'TEST-LD-B';

  INSERT INTO object_lists (name, slug, visibility, is_system, created_by)
  VALUES ('ZZZ LD public', 'zzz-ld-other/public', 'public_edit', false, c_other)
  RETURNING id INTO v_public;
  INSERT INTO object_lists (name, slug, visibility, is_system, created_by)
  VALUES ('ZZZ LD system', 'zzz-ld-system', 'public_read', true, c_owner)
  RETURNING id INTO v_system;

  -- 1) The owner creates and edits a list --------------------------------------
  PERFORM set_config('request.jwt.claims',
    json_build_object('sub', c_owner, 'role', 'authenticated')::text, true);
  PERFORM set_config('role', 'authenticated', true);

  INSERT INTO object_lists (name, slug, created_by)
  VALUES ('ZZZ LD', 'zzz-ld-owner/list', c_owner)
  RETURNING id INTO v_list;
  UPDATE object_lists SET name = 'ZZZ LD 2', visibility = 'public_read' WHERE id = v_list;
  GET DIAGNOSTICS v_n = ROW_COUNT;
  IF v_n <> 1 THEN
    RAISE EXCEPTION 'an owner''s edit touched % list(s), want 1', v_n;
  END IF;

  BEGIN
    UPDATE object_lists SET is_system = true WHERE id = v_list;
    RAISE EXCEPTION 'an owner made a system list';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  BEGIN
    UPDATE object_lists SET created_by = c_other WHERE id = v_list;
    RAISE EXCEPTION 'an owner gave a list away';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;

  -- 2) Removing one member of a living list is audited -------------------------
  INSERT INTO object_list_members (list_id, object_id, ra, dec) VALUES
    (v_list, v_a, 151.01, 2.51),
    (v_list, v_b, 151.02, 2.52),
    (v_list, NULL, 151.09, 2.59);   -- coordinate-only
  DELETE FROM object_list_members WHERE list_id = v_list AND object_id = v_a;
  PERFORM set_config('role', 'postgres', true);
  SELECT count(*) INTO v_n FROM list_audit_log
  WHERE list_id = v_list AND object_id = v_a AND action = 'remove' AND user_id = c_owner;
  IF v_n <> 1 THEN
    RAISE EXCEPTION 'removing a member wrote % audit row(s), want 1', v_n;
  END IF;

  -- 3) Deleting the list with members on it ------------------------------------
  UPDATE objects SET updated_at = c_old WHERE field = 'zzz_ld_field';
  PERFORM set_config('role', 'authenticated', true);
  DELETE FROM object_lists WHERE id = v_list;
  GET DIAGNOSTICS v_n = ROW_COUNT;
  PERFORM set_config('role', 'postgres', true);
  IF v_n <> 1 THEN
    RAISE EXCEPTION 'an owner''s delete removed % list(s), want 1', v_n;
  END IF;
  SELECT (SELECT count(*) FROM object_list_members WHERE list_id = v_list)
       + (SELECT count(*) FROM list_audit_log WHERE list_id = v_list) INTO v_n;
  IF v_n <> 0 THEN
    RAISE EXCEPTION 'a deleted list left % member or audit row(s)', v_n;
  END IF;
  IF (SELECT updated_at FROM objects WHERE object_id = v_b) IS NOT DISTINCT FROM c_old THEN
    RAISE EXCEPTION 'deleting a list did not bump the object that was on it';
  END IF;
  IF (SELECT updated_at FROM objects WHERE object_id = v_a) IS DISTINCT FROM c_old THEN
    RAISE EXCEPTION 'deleting a list bumped an object that was not on it';
  END IF;

  -- 4) Not theirs: no edit, no delete ------------------------------------------
  PERFORM set_config('role', 'authenticated', true);
  FOR r IN SELECT * FROM (VALUES ('another user''s', v_public), ('a system', v_system)) AS t(what, id)
  LOOP
    UPDATE object_lists SET name = 'taken over' WHERE id = r.id;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    IF v_n <> 0 THEN
      RAISE EXCEPTION '% list was edited', r.what;
    END IF;
    DELETE FROM object_lists WHERE id = r.id;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    IF v_n <> 0 THEN
      RAISE EXCEPTION '% list was deleted', r.what;
    END IF;
  END LOOP;

  -- 5) Who may not create one --------------------------------------------------
  FOR r IN SELECT * FROM (VALUES
    ('for somebody else',                       c_owner, c_other),
    ('as a group account',                      c_group, c_group),
    ('as an account that may not comment',      c_mute,  c_mute)
  ) AS t(what, caller, owner)
  LOOP
    PERFORM set_config('request.jwt.claims',
      json_build_object('sub', r.caller, 'role', 'authenticated')::text, true);
    BEGIN
      INSERT INTO object_lists (name, slug, created_by) VALUES ('ZZZ LD no', 'zzz-ld-no', r.owner);
      RAISE EXCEPTION 'a list was created %', r.what;
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
  END LOOP;

  PERFORM set_config('request.jwt.claims', '', true);
  PERFORM set_config('role', 'none', true);
  RAISE NOTICE 'check_list_delete: OK';
END $$;

ROLLBACK;

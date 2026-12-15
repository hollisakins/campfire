-- Guard: a user's re-link of a coordinate-only list member is an 'add'.
--
-- object_list_members is unique on (list_id, ra, dec). A coordinate-only row
-- (object_id NULL, left by an objects rebuild that lost the match) holds its
-- position, so tagging the object there from the portal re-links that row
-- instead of inserting one. The INSERT / DELETE audit triggers never see that
-- UPDATE; track_list_member_relink (log_list_member_relink) covers it:
--   * a session's re-link writes one list_audit_log 'add' row naming the user
--     and bumps objects.updated_at (what an incremental sync keys on), in
--     either form the portal has sent it: a targeted UPDATE, or an upsert on
--     the position;
--   * the objects rebuild (relink_list_members_for_field) re-links in bulk in
--     the deploying admin's own session and is NOT audited, and it does not
--     leave the transaction marked: a user's re-link afterwards still is;
--   * with no session (service role) the trigger writes nothing;
--   * a row moved from one object to another, unlinked by an object's
--     deletion, or re-tagged with the object it already has is not an 'add';
--   * a position held by another object's row refuses a second insert, and
--     the re-link (object_id IS NULL only) leaves that row alone, so the
--     portal has no statement that moves the tag.
--
-- Run locally:
--   eval "$(supabase status -o env | grep '^DB_URL=')"
--   psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_list_member_relink.sql
BEGIN;

DO $$
DECLARE
  c_user  CONSTANT UUID := '00000000-0000-0000-0000-0000000002b1';  -- owns the list
  c_admin CONSTANT UUID := '00000000-0000-0000-0000-0000000002b2';  -- runs the rebuild
  c_old   CONSTANT TIMESTAMPTZ := '2020-01-01T00:00:00Z';
  v_list  INTEGER;
  v_a     INTEGER;   -- (151.01, 2.51)
  v_twin  INTEGER;   -- same position as A
  v_b     INTEGER;   -- (151.02, 2.52)
  v_c     INTEGER;   -- (151.03, 2.53), re-linked by the rebuild
  v_d     INTEGER;   -- (151.04, 2.54)
  v_e     INTEGER;   -- (151.05, 2.55)
  v_n     BIGINT;
  v_oid   INTEGER;
  v_res   JSONB;
  r       RECORD;
BEGIN
  -- Fixtures ------------------------------------------------------------------
  INSERT INTO programs (program_slug, program_name, is_public)
  VALUES ('zzz_rl_pub', 'List Relink Test Public', true);

  INSERT INTO auth.users (id, email) VALUES
    (c_user,  'zzz-rl-user@test.invalid'),
    (c_admin, 'zzz-rl-admin@test.invalid');
  INSERT INTO user_profiles (user_id, username, full_name, is_admin, can_comment, can_inspect) VALUES
    (c_user,  'zzz-rl-user',  'ZZZ RL User',  false, true, true),
    (c_admin, 'zzz-rl-admin', 'ZZZ RL Admin', true,  true, true);

  INSERT INTO objects (object_name, field, ra, dec, programs, has_published_spectrum, is_active) VALUES
    ('TEST-RL-A',    'zzz_rl_field', 151.01, 2.51, '{zzz_rl_pub}', true, true),
    ('TEST-RL-TWIN', 'zzz_rl_field', 151.01, 2.51, '{zzz_rl_pub}', true, true),
    ('TEST-RL-B',    'zzz_rl_field', 151.02, 2.52, '{zzz_rl_pub}', true, true),
    ('TEST-RL-C',    'zzz_rl_field', 151.03, 2.53, '{zzz_rl_pub}', true, true),
    ('TEST-RL-D',    'zzz_rl_field', 151.04, 2.54, '{zzz_rl_pub}', true, true),
    ('TEST-RL-E',    'zzz_rl_field', 151.05, 2.55, '{zzz_rl_pub}', true, true);
  SELECT object_id INTO v_a    FROM objects WHERE object_name = 'TEST-RL-A';
  SELECT object_id INTO v_twin FROM objects WHERE object_name = 'TEST-RL-TWIN';
  SELECT object_id INTO v_b    FROM objects WHERE object_name = 'TEST-RL-B';
  SELECT object_id INTO v_c    FROM objects WHERE object_name = 'TEST-RL-C';
  SELECT object_id INTO v_d    FROM objects WHERE object_name = 'TEST-RL-D';
  SELECT object_id INTO v_e    FROM objects WHERE object_name = 'TEST-RL-E';

  INSERT INTO object_lists (name, slug, visibility, is_system, created_by)
  VALUES ('ZZZ RL', 'zzz-rl-user/list', 'private', false, c_user)
  RETURNING id INTO v_list;

  -- Coordinate-only members at A, B, D and E, and one 0.1" off C (the rebuild
  -- cross-matches within 0.3"; a user's re-link needs the exact position).
  INSERT INTO object_list_members (list_id, object_id, ra, dec) VALUES
    (v_list, NULL, 151.01, 2.51),
    (v_list, NULL, 151.02, 2.52),
    (v_list, NULL, 151.03, 2.53 + 0.1 / 3600.0),
    (v_list, NULL, 151.04, 2.54),
    (v_list, NULL, 151.05, 2.55);

  -- Start from a clean slate: the fixture inserts above were audited too.
  DELETE FROM list_audit_log WHERE list_id = v_list;
  UPDATE objects SET updated_at = c_old WHERE field = 'zzz_rl_field';

  -- 1) A portal session re-links: one 'add' row for the user, object bumped ----
  PERFORM set_config('request.jwt.claims',
    json_build_object('sub', c_user, 'role', 'authenticated')::text, true);
  PERFORM set_config('role', 'authenticated', true);

  -- the targeted UPDATE addObjectToList sends ...
  UPDATE object_list_members SET object_id = v_a
  WHERE list_id = v_list AND ra = 151.01 AND dec = 2.51 AND object_id IS NULL;
  GET DIAGNOSTICS v_n = ROW_COUNT;
  IF v_n <> 1 THEN
    RAISE EXCEPTION 'session re-link (update) touched % row(s), want 1', v_n;
  END IF;
  -- ... and the upsert on the position that older portal builds send.
  INSERT INTO object_list_members (list_id, object_id, ra, dec)
  VALUES (v_list, v_b, 151.02, 2.52)
  ON CONFLICT (list_id, ra, dec) DO UPDATE SET object_id = EXCLUDED.object_id;

  PERFORM set_config('role', 'postgres', true);
  FOR r IN SELECT * FROM (VALUES
    ('update', v_a, 151.01::float8, 2.51::float8),
    ('upsert', v_b, 151.02::float8, 2.52::float8)
  ) AS t(form, obj, ra, dec)
  LOOP
    SELECT count(*) INTO v_n FROM list_audit_log
    WHERE list_id = v_list AND object_id = r.obj AND user_id = c_user
      AND action = 'add' AND ra = r.ra AND dec = r.dec;
    IF v_n <> 1 THEN
      RAISE EXCEPTION 'session re-link (%): % audit row(s) naming the user, want 1', r.form, v_n;
    END IF;
    IF (SELECT updated_at FROM objects WHERE object_id = r.obj) IS NOT DISTINCT FROM c_old THEN
      RAISE EXCEPTION 'session re-link (%): objects.updated_at was not bumped', r.form;
    END IF;
  END LOOP;
  SELECT count(*) INTO v_n FROM list_audit_log WHERE list_id = v_list;
  IF v_n <> 2 THEN
    RAISE EXCEPTION 'two session re-links wrote % audit row(s), want 2', v_n;
  END IF;

  -- 2) Re-tagging a member with its own object is not an 'add' ------------------
  PERFORM set_config('role', 'authenticated', true);
  INSERT INTO object_list_members (list_id, object_id, ra, dec)
  VALUES (v_list, v_b, 151.02, 2.52)
  ON CONFLICT (list_id, ra, dec) DO UPDATE SET object_id = EXCLUDED.object_id;
  PERFORM set_config('role', 'postgres', true);
  SELECT count(*) INTO v_n FROM list_audit_log WHERE list_id = v_list;
  IF v_n <> 2 THEN
    RAISE EXCEPTION 're-tagging an existing member wrote % audit row(s)', v_n - 2;
  END IF;

  -- 3) A position held by another object's row is not taken over ---------------
  --    What addObjectToList does for the twin: the insert is refused, and the
  --    re-link matches nothing because the row is linked.
  PERFORM set_config('role', 'authenticated', true);
  BEGIN
    INSERT INTO object_list_members (list_id, object_id, ra, dec)
    VALUES (v_list, v_twin, 151.01, 2.51);
    RAISE EXCEPTION 'a second member row was inserted at a held position';
  EXCEPTION WHEN unique_violation THEN
    NULL;
  END;
  UPDATE object_list_members SET object_id = v_twin
  WHERE list_id = v_list AND ra = 151.01 AND dec = 2.51 AND object_id IS NULL;
  GET DIAGNOSTICS v_n = ROW_COUNT;
  PERFORM set_config('role', 'postgres', true);
  IF v_n <> 0 THEN
    RAISE EXCEPTION 'the re-link took over a row linked to another object';
  END IF;
  SELECT object_id INTO v_oid FROM object_list_members
  WHERE list_id = v_list AND ra = 151.01 AND dec = 2.51;
  IF v_oid IS DISTINCT FROM v_a THEN
    RAISE EXCEPTION 'the member at a held position moved to object % (was %)', v_oid, v_a;
  END IF;
  SELECT count(*) INTO v_n FROM list_audit_log WHERE list_id = v_list;
  IF v_n <> 2 THEN
    RAISE EXCEPTION 'a refused tag wrote % audit row(s)', v_n - 2;
  END IF;

  -- 4) The rebuild's bulk re-link, in an admin's session, is not audited -------
  PERFORM set_config('request.jwt.claims',
    json_build_object('sub', c_admin, 'role', 'authenticated')::text, true);
  PERFORM set_config('role', 'authenticated', true);
  v_res := public.relink_list_members_for_field('zzz_rl_field');
  PERFORM set_config('role', 'postgres', true);

  -- It re-links every coordinate-only member in the field: C, D and E.
  IF (v_res ->> 'relinked')::int <> 3 OR (v_res ->> 'orphaned')::int <> 0 THEN
    RAISE EXCEPTION 'rebuild re-link: got % (want relinked 3, orphaned 0)', v_res;
  END IF;
  SELECT count(*) INTO v_n FROM object_list_members
  WHERE list_id = v_list AND object_id IN (v_c, v_d, v_e);
  IF v_n <> 3 THEN
    RAISE EXCEPTION 'rebuild re-link linked % of C, D, E', v_n;
  END IF;
  SELECT count(*) INTO v_n FROM list_audit_log WHERE list_id = v_list;
  IF v_n <> 2 THEN
    RAISE EXCEPTION 'the rebuild re-link wrote % audit row(s): it is not a user action', v_n - 2;
  END IF;
  SELECT count(*) INTO v_n FROM objects
  WHERE object_id IN (v_c, v_d, v_e) AND updated_at IS DISTINCT FROM c_old;
  IF v_n <> 0 THEN
    RAISE EXCEPTION 'the rebuild re-link bumped % object(s)', v_n;
  END IF;

  -- 5) The rebuild leaves no mark: a re-link later in the transaction is audited
  --    (D back to coordinate-only first, as an objects rebuild would leave it).
  UPDATE object_list_members SET object_id = NULL WHERE list_id = v_list AND object_id = v_d;
  PERFORM set_config('role', 'authenticated', true);
  UPDATE object_list_members SET object_id = v_d
  WHERE list_id = v_list AND ra = 151.04 AND dec = 2.54 AND object_id IS NULL;
  PERFORM set_config('role', 'postgres', true);
  SELECT count(*) INTO v_n FROM list_audit_log
  WHERE list_id = v_list AND object_id = v_d AND user_id = c_admin AND action = 'add';
  IF v_n <> 1 THEN
    RAISE EXCEPTION 'a session re-link after the rebuild wrote % audit row(s), want 1', v_n;
  END IF;

  -- 6) A moved row (a merge) and an unlinked one (the object deleted) -----------
  SELECT count(*) INTO v_n FROM list_audit_log WHERE list_id = v_list;   -- 3 so far
  PERFORM set_config('role', 'authenticated', true);
  UPDATE object_list_members SET object_id = v_twin WHERE list_id = v_list AND object_id = v_a;
  PERFORM set_config('role', 'postgres', true);
  DELETE FROM objects WHERE object_id = v_c;   -- ON DELETE SET NULL
  IF (SELECT count(*) FROM list_audit_log WHERE list_id = v_list) <> v_n THEN
    RAISE EXCEPTION 'a moved or unlinked member was audited as an add';
  END IF;

  -- 7) No session, no audit row from the trigger -------------------------------
  UPDATE object_list_members SET object_id = NULL WHERE list_id = v_list AND object_id = v_e;
  PERFORM set_config('request.jwt.claims', json_build_object('role', 'service_role')::text, true);
  PERFORM set_config('role', 'service_role', true);
  UPDATE object_list_members SET object_id = v_e
  WHERE list_id = v_list AND ra = 151.05 AND dec = 2.55 AND object_id IS NULL;
  PERFORM set_config('role', 'postgres', true);
  IF (SELECT count(*) FROM list_audit_log WHERE list_id = v_list) <> v_n THEN
    RAISE EXCEPTION 'a service-role re-link was audited by the trigger';
  END IF;

  PERFORM set_config('request.jwt.claims', '', true);
  PERFORM set_config('role', 'none', true);
  RAISE NOTICE 'check_list_member_relink: OK';
END $$;

ROLLBACK;

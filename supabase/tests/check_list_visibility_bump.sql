-- Guard: whatever changes the tags a reader sees on an object bumps the object.
--
-- /sync/objects carries each object's tags (the slugs of the lists its reader
-- can see), and an incremental sync only returns objects whose updated_at
-- moved. Members added and removed are covered by the membership triggers.
-- These change the tags of every member without touching a member row:
--   * the list's slug;
--   * its visibility, between private and public;
--   * a share of a private list, granted or withdrawn.
-- A rename, a new description, public_read <-> public_edit, a share's role, and
-- a share of a list everybody sees change nobody's tags and bump nothing.
-- Objects that are not on the list are never bumped.
--
-- Run locally:
--   eval "$(supabase status -o env | grep '^DB_URL=')"
--   psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_list_visibility_bump.sql
BEGIN;

DO $$
DECLARE
  c_owner CONSTANT UUID := '00000000-0000-0000-0000-0000000003c1';
  c_other CONSTANT UUID := '00000000-0000-0000-0000-0000000003c2';
  c_old   CONSTANT TIMESTAMPTZ := '2020-01-01T00:00:00Z';
  v_list  INTEGER;
  v_on    INTEGER;
  v_off   INTEGER;
  v_n     BIGINT;
  v_tags  JSONB;
  r       RECORD;
BEGIN
  INSERT INTO programs (program_slug, program_name, is_public)
  VALUES ('zzz_lv_pub', 'List Visibility Test Public', true);
  INSERT INTO auth.users (id, email) VALUES
    (c_owner, 'zzz-lv-owner@test.invalid'), (c_other, 'zzz-lv-other@test.invalid');
  INSERT INTO user_profiles (user_id, username, full_name, is_admin, can_comment) VALUES
    (c_owner, 'zzz-lv-owner', 'ZZZ LV Owner', false, true),
    (c_other, 'zzz-lv-other', 'ZZZ LV Other', false, true);
  INSERT INTO objects (object_name, field, ra, dec, programs, has_published_spectrum, is_active) VALUES
    ('TEST-LV-ON',  'zzz_lv_field', 152.01, 2.51, '{zzz_lv_pub}', true, true),
    ('TEST-LV-OFF', 'zzz_lv_field', 152.02, 2.52, '{zzz_lv_pub}', true, true);
  SELECT object_id INTO v_on  FROM objects WHERE object_name = 'TEST-LV-ON';
  SELECT object_id INTO v_off FROM objects WHERE object_name = 'TEST-LV-OFF';

  PERFORM set_config('request.jwt.claims',
    json_build_object('sub', c_owner, 'role', 'authenticated')::text, true);
  PERFORM set_config('role', 'authenticated', true);
  INSERT INTO object_lists (name, slug, created_by)
  VALUES ('ZZZ LV', 'zzz-lv-owner/list', c_owner) RETURNING id INTO v_list;
  INSERT INTO object_list_members (list_id, object_id, ra, dec) VALUES
    (v_list, v_on, 152.01, 2.51), (v_list, NULL, 152.09, 2.59);

  -- Each step runs as the owner. bumps: whether the member must be bumped;
  -- tags: what an incremental sync then tells c_other about it.
  FOR r IN SELECT * FROM (VALUES
    (1, 'a rename',               false, NULL,
        format('UPDATE object_lists SET name = ''ZZZ LV 2'', description = ''x'' WHERE id = %s', v_list)),
    (2, 'a share',                true,  '["zzz-lv-owner/list"]',
        format('INSERT INTO object_list_shares (list_id, user_id, role, granted_by) VALUES (%s, %L, ''viewer'', %L)',
               v_list, c_other, c_owner)),
    (3, 'a new role on a share',  false, NULL,
        format('UPDATE object_list_shares SET role = ''editor'' WHERE list_id = %s', v_list)),
    (4, 'a new slug',             true,  '["zzz-lv-owner/moved"]',
        format('UPDATE object_lists SET slug = ''zzz-lv-owner/moved'' WHERE id = %s', v_list)),
    (5, 'a withdrawn share',      true,  '[]',
        format('DELETE FROM object_list_shares WHERE list_id = %s', v_list)),
    (6, 'private -> public_read', true,  '["zzz-lv-owner/moved"]',
        format('UPDATE object_lists SET visibility = ''public_read'' WHERE id = %s', v_list)),
    (7, 'public_read -> public_edit', false, NULL,
        format('UPDATE object_lists SET visibility = ''public_edit'' WHERE id = %s', v_list)),
    (8, 'a share of a public list', false, NULL,
        format('INSERT INTO object_list_shares (list_id, user_id, role, granted_by) VALUES (%s, %L, ''viewer'', %L)',
               v_list, c_other, c_owner)),
    (9, 'withdrawing that share', false, NULL,
        format('DELETE FROM object_list_shares WHERE list_id = %s', v_list)),
    (10, 'public_edit -> private', true, '[]',
        format('UPDATE object_lists SET visibility = ''private'' WHERE id = %s', v_list)),
    (11, 'private -> public again', true, '["zzz-lv-owner/moved"]',
        format('UPDATE object_lists SET visibility = ''public_read'' WHERE id = %s', v_list))
  ) AS t(step, what, bumps, tags, sql) ORDER BY step
  LOOP
    PERFORM set_config('role', 'postgres', true);
    UPDATE objects SET updated_at = c_old WHERE field = 'zzz_lv_field';

    PERFORM set_config('role', 'authenticated', true);
    EXECUTE r.sql;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    PERFORM set_config('role', 'postgres', true);
    IF v_n <> 1 THEN
      RAISE EXCEPTION '%: % row(s) written, want 1', r.what, v_n;
    END IF;

    IF ((SELECT updated_at FROM objects WHERE object_id = v_on) IS DISTINCT FROM c_old) <> r.bumps THEN
      RAISE EXCEPTION '%: member bumped is %, want %', r.what, NOT r.bumps, r.bumps;
    END IF;
    IF (SELECT updated_at FROM objects WHERE object_id = v_off) IS DISTINCT FROM c_old THEN
      RAISE EXCEPTION '%: an object that is not on the list was bumped', r.what;
    END IF;

    IF r.bumps THEN
      SELECT s.objects -> 0 -> 'lists' INTO v_tags
      FROM get_objects_for_sync(ARRAY['zzz_lv_pub'], c_other, c_old) s;
      IF v_tags IS DISTINCT FROM r.tags::jsonb THEN
        RAISE EXCEPTION '%: a sync says the tags are %, want %', r.what, v_tags, r.tags;
      END IF;
    END IF;
  END LOOP;

  PERFORM set_config('request.jwt.claims', '', true);
  PERFORM set_config('role', 'none', true);
  RAISE NOTICE 'check_list_visibility_bump: OK';
END $$;

ROLLBACK;

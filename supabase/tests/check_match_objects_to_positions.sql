-- Guard: matching a list of positions shows only objects the caller sees.
--
-- match_objects_to_positions() answers "which objects lie within r of each of
-- these positions" for a user's own catalog. It must
--   * return every object in the cone, with the position's 0-based index and
--     the great-circle separation (the RA side scales with cos(dec));
--   * leave out, for every caller, objects of programs the caller does not
--     read (whatever p_program_slugs claims), unpublished ones and inactive ones;
--   * mark the objects already on the given list, and no others;
--   * return one jsonb value, so no row limit can cut it short;
--   * be closed to signed-out callers.
--
-- Run locally:
--   eval "$(supabase status -o env | grep '^DB_URL=')"
--   psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_match_objects_to_positions.sql
BEGIN;

DO $$
DECLARE
  c_user CONSTANT UUID := '00000000-0000-0000-0000-0000000003c1';
  c_both CONSTANT TEXT[] := '{zzz_mp_pub,zzz_mp_prop}';
  v_list INTEGER;
  v_res  JSONB;
  v_got  TEXT;
BEGIN
  -- Fixtures: at dec 60 a step in RA covers half its angle -------------------
  INSERT INTO programs (program_slug, program_name, is_public) VALUES
    ('zzz_mp_pub',  'Match Test Public',  true),
    ('zzz_mp_prop', 'Match Test Private', false);
  INSERT INTO auth.users (id, email) VALUES (c_user, 'zzz-mp-user@test.invalid');
  INSERT INTO user_profiles (user_id, username, full_name, is_admin, can_comment, can_inspect)
  VALUES (c_user, 'zzz-mp-user', 'ZZZ MP User', false, true, false);

  INSERT INTO objects (object_name, field, ra, dec, programs, has_published_spectrum, is_active) VALUES
    ('TEST-MP-A',     'zzz_mp_field', 200.0,                60.0,                '{zzz_mp_pub}',  true,  true),
    ('TEST-MP-B',     'zzz_mp_field', 200.0 + 0.8 / 3600.0, 60.0,                '{zzz_mp_pub}',  true,  true),   -- 0.4" from A
    ('TEST-MP-C',     'zzz_mp_field', 200.0,                60.0 + 0.8 / 3600.0, '{zzz_mp_pub}',  true,  true),   -- 0.8" from A
    ('TEST-MP-PROP',  'zzz_mp_field', 200.0,                60.0 + 0.1 / 3600.0, '{zzz_mp_prop}', true,  true),
    ('TEST-MP-DRAFT', 'zzz_mp_field', 200.0,                60.0 + 0.2 / 3600.0, '{zzz_mp_pub}',  false, true),
    ('TEST-MP-OFF',   'zzz_mp_field', 200.0,                60.0 + 0.3 / 3600.0, '{zzz_mp_pub}',  true,  false),
    ('TEST-MP-FAR',   'zzz_mp_field', 201.0,                60.0,                '{zzz_mp_pub}',  true,  true);

  INSERT INTO object_lists (name, slug, visibility, is_system, created_by)
  VALUES ('ZZZ MP', 'zzz-mp-user/list', 'private', false, c_user) RETURNING id INTO v_list;
  INSERT INTO object_list_members (list_id, object_id, ra, dec)
  SELECT v_list, object_id, ra, dec FROM objects WHERE object_name = 'TEST-MP-B';

  PERFORM set_config('request.jwt.claims',
    json_build_object('sub', c_user, 'role', 'authenticated')::text, true);
  PERFORM set_config('role', 'authenticated', true);

  -- 1) The cone, the index and the hidden objects ----------------------------
  -- The caller names a program it does not read: RLS still hides its object.
  v_res := public.match_objects_to_positions(
    ARRAY[10.0, 200.0, 201.0], ARRAY[10.0, 60.0, 60.0], 0.5, c_both, v_list);
  SELECT string_agg(format('%s:%s:%s:%s', m ->> 'row', m ->> 'object_name',
                           round((m ->> 'separation')::numeric, 3), m ->> 'tagged'), ' ' ORDER BY ord)
    INTO v_got FROM jsonb_array_elements(v_res) WITH ORDINALITY AS e(m, ord);
  IF v_got IS DISTINCT FROM '1:TEST-MP-A:0.000:false 1:TEST-MP-B:0.400:true 2:TEST-MP-FAR:0.000:false' THEN
    RAISE EXCEPTION 'wrong matches at 0.5": %', v_got;
  END IF;

  -- 2) A wider cone reaches the next object, still none of the hidden ones ----
  v_res := public.match_objects_to_positions(ARRAY[200.0], ARRAY[60.0], 1.0, c_both);
  SELECT string_agg(m ->> 'object_name', ' ' ORDER BY ord)
    INTO v_got FROM jsonb_array_elements(v_res) WITH ORDINALITY AS e(m, ord);
  IF v_got IS DISTINCT FROM 'TEST-MP-A TEST-MP-B TEST-MP-C' THEN
    RAISE EXCEPTION 'wrong matches at 1.0": %', v_got;
  END IF;
  IF jsonb_path_exists(v_res, '$[*] ? (@.tagged == true)') THEN
    RAISE EXCEPTION 'without a list nothing is tagged: %', v_res;
  END IF;

  -- 3) No match is an empty array, not NULL ----------------------------------
  IF public.match_objects_to_positions(ARRAY[10.0], ARRAY[10.0], 1.0, c_both) IS DISTINCT FROM '[]'::jsonb THEN
    RAISE EXCEPTION 'no match must be an empty array';
  END IF;

  PERFORM set_config('role', 'none', true);

  -- 4) Closed to signed-out callers ------------------------------------------
  IF has_function_privilege('anon',
       'public.match_objects_to_positions(double precision[], double precision[], double precision, text[], integer)',
       'EXECUTE') THEN
    RAISE EXCEPTION 'anon may execute match_objects_to_positions';
  END IF;

  RAISE NOTICE 'OK: position matches follow the caller''s access.';
END $$;

ROLLBACK;

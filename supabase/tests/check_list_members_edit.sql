-- Guard: list_members_edit, the write behind POST /api/v1/lists/members
-- (cf.tag_objects / cf.untag_objects), edits only the caller's own lists and
-- only objects inside the caller's scope.
--
-- The route calls it through the service-role client, which bypasses RLS and
-- has no auth.uid(), so the function is the whole gate:
--   * account_may_comment on the explicit user;
--   * ownership (created_by, not a system list). The API is narrower than the
--     portal on purpose: a public_edit list or an editor share is NOT editable
--     here;
--   * a list the user cannot see reads as unknown;
--   * objects outside p_program_slugs, unpublished ones (unless
--     p_include_unpublished) and soft-deleted ones read as unknown ids;
--   * the audit log names the user (campfire.list_actor), and a session's own
--     identity still wins over that setting;
--   * `unchanged` holds only real members: an object whose position holds
--     another object's member row is a `conflict`, never "already tagged";
--   * a re-linked coordinate-only member is audited and bumps its object, as
--     an inserted one is;
--   * only the service role may execute it.
--
-- Run locally:
--   eval "$(supabase status -o env | grep '^DB_URL=')"
--   psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_list_members_edit.sql
BEGIN;

DO $$
DECLARE
  c_owner  CONSTANT UUID := '00000000-0000-0000-0000-0000000001a1';  -- owns the lists
  c_other  CONSTANT UUID := '00000000-0000-0000-0000-0000000001a2';  -- no lists, no shares
  c_editor CONSTANT UUID := '00000000-0000-0000-0000-0000000001a3';  -- editor share on zzz-lm-shared
  c_mute   CONSTANT UUID := '00000000-0000-0000-0000-0000000001a4';  -- owns a list, cannot comment
  c_pub    CONSTANT TEXT[] := ARRAY['zzz_lm_pub'];
  c_both   CONSTANT TEXT[] := ARRAY['zzz_lm_pub', 'zzz_lm_priv'];
  c_sig    CONSTANT TEXT := 'public.list_members_edit(uuid, text, text, text[], text[], boolean)';
  v_own    INTEGER;
  v_before BIGINT;
  v_n      BIGINT;
  v_res    JSONB;
  r        RECORD;
BEGIN
  -- Fixtures ------------------------------------------------------------------
  INSERT INTO programs (program_slug, program_name, is_public) VALUES
    ('zzz_lm_pub',  'List Members Test Public',  true),
    ('zzz_lm_priv', 'List Members Test Private', false);

  INSERT INTO auth.users (id, email) VALUES
    (c_owner,  'zzz-lm-owner@test.invalid'),
    (c_other,  'zzz-lm-other@test.invalid'),
    (c_editor, 'zzz-lm-editor@test.invalid'),
    (c_mute,   'zzz-lm-mute@test.invalid');
  INSERT INTO user_profiles (user_id, username, full_name, is_admin, is_internal, can_inspect) VALUES
    (c_owner,  'zzz-lm-owner',  'ZZZ LM Owner',  false, true,  true),
    (c_other,  'zzz-lm-other',  'ZZZ LM Other',  false, true,  true),
    (c_editor, 'zzz-lm-editor', 'ZZZ LM Editor', false, true,  true),
    (c_mute,   'zzz-lm-mute',   'ZZZ LM Mute',   false, false, false);

  INSERT INTO objects (object_name, field, ra, dec, programs, has_published_spectrum, is_active) VALUES
    ('TEST-LM-A',        'zzz_lm_field', 151.01, 2.51, '{zzz_lm_pub}',  true,  true),
    ('TEST-LM-B',        'zzz_lm_field', 151.02, 2.52, '{zzz_lm_pub}',  true,  true),
    ('TEST-LM-PRIV',     'zzz_lm_field', 151.03, 2.53, '{zzz_lm_priv}', true,  true),
    ('TEST-LM-DRAFT',    'zzz_lm_field', 151.04, 2.54, '{zzz_lm_pub}',  false, true),
    ('TEST-LM-INACTIVE', 'zzz_lm_field', 151.05, 2.55, '{zzz_lm_pub}',  true,  false);

  INSERT INTO object_lists (name, slug, visibility, is_system, created_by) VALUES
    ('ZZZ LM Own',     'zzz-lm-owner/own', 'private',     false, c_owner),
    ('ZZZ LM Open',    'zzz-lm-open',      'public_edit', false, c_owner),
    ('ZZZ LM Shared',  'zzz-lm-shared',    'private',     false, c_owner),
    ('ZZZ LM System',  'zzz-lm-system',    'public_edit', true,  NULL),
    ('ZZZ LM Sys Own', 'zzz-lm-sys-own',   'public_edit', true,  c_owner),
    ('ZZZ LM Mute',    'zzz-lm-mute',      'private',     false, c_mute);
  INSERT INTO object_list_shares (list_id, user_id, role, granted_by)
  SELECT id, c_editor, 'editor', c_owner FROM object_lists WHERE slug = 'zzz-lm-shared';
  SELECT id INTO v_own FROM object_lists WHERE slug = 'zzz-lm-owner/own';

  -- 0) Only the service role may execute it -------------------------------------
  IF has_function_privilege('authenticated', c_sig, 'EXECUTE')
     OR has_function_privilege('anon', c_sig, 'EXECUTE')
     OR NOT has_function_privilege('service_role', c_sig, 'EXECUTE') THEN
    RAISE EXCEPTION 'list_members_edit must be executable by service_role only';
  END IF;

  -- As the bearer route calls it.
  PERFORM set_config('request.jwt.claims', json_build_object('role', 'service_role')::text, true);
  PERFORM set_config('role', 'service_role', true);

  -- 1) Refusals write nothing --------------------------------------------------
  SELECT count(*) INTO v_before FROM object_list_members;
  FOR r IN SELECT * FROM (VALUES
    -- user, slug, action, label, expected error
    (c_other,    'zzz-lm-open',      'add',    'public_edit list of someone else', 'not_owner'),
    (c_editor,   'zzz-lm-shared',    'add',    'editor share',                     'not_owner'),
    (c_owner,    'zzz-lm-system',    'add',    'system list',                      'not_owner'),
    (c_owner,    'zzz-lm-sys-own',   'add',    'system list the user created',     'not_owner'),
    (c_other,    'zzz-lm-open',      'remove', 'remove on someone else''s list',   'not_owner'),
    (c_other,    'zzz-lm-owner/own', 'add',    'private list of someone else',     'list_not_found'),
    (c_owner,    'zzz-lm-nope',      'add',    'unknown slug',                     'list_not_found'),
    (c_mute,     'zzz-lm-mute',      'add',    'owner who cannot comment',         'cannot_comment'),
    (NULL::uuid, 'zzz-lm-open',      'add',    'no user',                          'cannot_comment'),
    (c_owner,    'zzz-lm-owner/own', 'toggle', 'unknown action',                   'bad_action'),
    (c_owner,    'zzz-lm-owner/own', NULL,     'null action',                      'bad_action')
  ) AS t(usr, slug, action, label, want)
  LOOP
    v_res := public.list_members_edit(r.usr, r.slug, r.action, ARRAY['TEST-LM-A'], c_both, true);
    IF v_res ->> 'error' IS DISTINCT FROM r.want THEN
      RAISE EXCEPTION 'refusal, %: got % (want error %)', r.label, v_res, r.want;
    END IF;
  END LOOP;
  SELECT count(*) INTO v_n FROM object_list_members;
  IF v_n <> v_before THEN
    RAISE EXCEPTION 'a refused call wrote % member row(s)', v_n - v_before;
  END IF;

  -- 2) Add to an own list, inside the caller's scope ---------------------------
  v_res := public.list_members_edit(c_owner, 'zzz-lm-owner/own', 'add',
    ARRAY['TEST-LM-B', 'TEST-LM-A', 'TEST-LM-A', 'TEST-LM-PRIV', 'TEST-LM-DRAFT', 'TEST-LM-INACTIVE', 'TEST-LM-NOPE', NULL],
    c_pub, false);
  IF v_res -> 'changed' <> '["TEST-LM-A", "TEST-LM-B"]'::jsonb
     OR v_res -> 'unchanged' <> '[]'::jsonb
     OR v_res -> 'conflict' <> '[]'::jsonb
     OR v_res -> 'not_found' <> '["TEST-LM-DRAFT", "TEST-LM-INACTIVE", "TEST-LM-NOPE", "TEST-LM-PRIV"]'::jsonb
     OR v_res -> 'list' ->> 'slug' <> 'zzz-lm-owner/own' THEN
    RAISE EXCEPTION 'add: got %', v_res;
  END IF;
  SELECT count(*) INTO v_n FROM object_list_members WHERE list_id = v_own AND added_by = c_owner;
  IF v_n <> 2 THEN
    RAISE EXCEPTION 'add: % member rows carry added_by (want 2)', v_n;
  END IF;
  SELECT count(*) INTO v_n FROM list_audit_log WHERE list_id = v_own AND action = 'add' AND user_id = c_owner;
  IF v_n <> 2 THEN
    RAISE EXCEPTION 'add: % audit rows name the user (want 2)', v_n;
  END IF;

  -- Repeating it is a no-op.
  v_res := public.list_members_edit(c_owner, 'zzz-lm-owner/own', 'add', ARRAY['TEST-LM-A', 'TEST-LM-B'], c_pub, false);
  IF v_res -> 'changed' <> '[]'::jsonb OR v_res -> 'unchanged' <> '["TEST-LM-A", "TEST-LM-B"]'::jsonb THEN
    RAISE EXCEPTION 'repeated add: got %', v_res;
  END IF;

  -- 3) A wider scope (an admin's) reaches private and draft objects, never a
  --    soft-deleted one ---------------------------------------------------------
  v_res := public.list_members_edit(c_owner, 'zzz-lm-owner/own', 'add',
    ARRAY['TEST-LM-PRIV', 'TEST-LM-DRAFT', 'TEST-LM-INACTIVE'], c_both, true);
  IF v_res -> 'changed' <> '["TEST-LM-DRAFT", "TEST-LM-PRIV"]'::jsonb
     OR v_res -> 'not_found' <> '["TEST-LM-INACTIVE"]'::jsonb THEN
    RAISE EXCEPTION 'add with a wide scope: got %', v_res;
  END IF;

  -- 4) Remove: the same scope rule, and the audit names the user ---------------
  v_res := public.list_members_edit(c_owner, 'zzz-lm-owner/own', 'remove',
    ARRAY['TEST-LM-A', 'TEST-LM-PRIV', 'TEST-LM-NOPE'], c_pub, false);
  IF v_res -> 'changed' <> '["TEST-LM-A"]'::jsonb
     OR v_res -> 'not_found' <> '["TEST-LM-NOPE", "TEST-LM-PRIV"]'::jsonb THEN
    RAISE EXCEPTION 'remove: got %', v_res;
  END IF;
  v_res := public.list_members_edit(c_owner, 'zzz-lm-owner/own', 'remove', ARRAY['TEST-LM-A'], c_pub, false);
  IF v_res -> 'changed' <> '[]'::jsonb OR v_res -> 'unchanged' <> '["TEST-LM-A"]'::jsonb THEN
    RAISE EXCEPTION 'repeated remove: got %', v_res;
  END IF;
  SELECT count(*) INTO v_n FROM list_audit_log WHERE list_id = v_own AND action = 'remove' AND user_id = c_owner;
  IF v_n <> 1 THEN
    RAISE EXCEPTION 'remove: % audit rows name the user (want 1)', v_n;
  END IF;
  SELECT count(*) INTO v_n FROM object_list_members WHERE list_id = v_own;
  IF v_n <> 3 THEN  -- B, PRIV, DRAFT
    RAISE EXCEPTION 'own list holds % members (want 3)', v_n;
  END IF;

  -- 5) A coordinate-only member (left by an objects rebuild) is re-linked, not
  --    duplicated. The re-link is an UPDATE the audit triggers do not see, so
  --    the function audits it and bumps the object for incremental sync -------
  PERFORM set_config('role', 'postgres', true);
  INSERT INTO object_list_members (list_id, object_id, ra, dec) VALUES (v_own, NULL, 151.01, 2.51);
  UPDATE objects SET updated_at = '2000-01-01' WHERE object_name = 'TEST-LM-A';
  IF (SELECT updated_at FROM objects WHERE object_name = 'TEST-LM-A') <> '2000-01-01' THEN
    RAISE EXCEPTION 'fixture: could not backdate objects.updated_at';
  END IF;
  PERFORM set_config('role', 'service_role', true);
  v_res := public.list_members_edit(c_owner, 'zzz-lm-owner/own', 'add', ARRAY['TEST-LM-A'], c_pub, false);
  SELECT count(*) INTO v_n FROM object_list_members m JOIN objects o ON o.object_id = m.object_id
   WHERE m.list_id = v_own AND o.object_name = 'TEST-LM-A';
  IF v_res -> 'changed' <> '["TEST-LM-A"]'::jsonb OR v_n <> 1 THEN
    RAISE EXCEPTION 're-link of a coordinate-only member: got %, % linked row(s)', v_res, v_n;
  END IF;
  SELECT count(*) INTO v_n FROM object_list_members WHERE list_id = v_own;
  IF v_n <> 4 THEN
    RAISE EXCEPTION 're-link duplicated a member: % rows (want 4)', v_n;
  END IF;
  SELECT count(*) INTO v_n FROM list_audit_log a JOIN objects o ON o.object_id = a.object_id
   WHERE a.list_id = v_own AND a.action = 'add' AND a.user_id = c_owner AND o.object_name = 'TEST-LM-A';
  IF v_n <> 2 THEN  -- the first add (section 2) and this re-link
    RAISE EXCEPTION 're-link: % add audit rows for the object (want 2)', v_n;
  END IF;
  IF (SELECT updated_at FROM objects WHERE object_name = 'TEST-LM-A') <= '2000-01-01' THEN
    RAISE EXCEPTION 're-link did not bump objects.updated_at: incremental sync would miss the membership';
  END IF;

  -- 6) Two objects at one position share one member row: one is tagged, the
  --    other is a conflict, never "unchanged" (a client mirrors unchanged ids
  --    as memberships). No aborted statement either --------------------------
  PERFORM set_config('role', 'postgres', true);
  INSERT INTO objects (object_name, field, ra, dec, programs, has_published_spectrum, is_active) VALUES
    ('TEST-LM-TWIN-1', 'zzz_lm_field', 151.09, 2.59, '{zzz_lm_pub}', true, true),
    ('TEST-LM-TWIN-2', 'zzz_lm_field', 151.09, 2.59, '{zzz_lm_pub}', true, true);
  PERFORM set_config('role', 'service_role', true);
  v_res := public.list_members_edit(c_owner, 'zzz-lm-owner/own', 'add',
    ARRAY['TEST-LM-TWIN-1', 'TEST-LM-TWIN-2', 'TEST-LM-A'], c_pub, false);
  IF jsonb_array_length(v_res -> 'changed') <> 1
     OR jsonb_array_length(v_res -> 'conflict') <> 1
     OR v_res -> 'unchanged' <> '["TEST-LM-A"]'::jsonb
     OR v_res -> 'not_found' <> '[]'::jsonb THEN
    RAISE EXCEPTION 'two objects at one position: got %', v_res;
  END IF;
  -- The twin that lost, asked for alone, meets the other twin's row: still a
  -- conflict, and still not a member.
  v_res := public.list_members_edit(c_owner, 'zzz-lm-owner/own', 'add',
    ARRAY[v_res -> 'conflict' ->> 0], c_pub, false);
  IF jsonb_array_length(v_res -> 'conflict') <> 1 OR v_res -> 'changed' <> '[]'::jsonb
     OR v_res -> 'unchanged' <> '[]'::jsonb THEN
    RAISE EXCEPTION 'position held by another object: got %', v_res;
  END IF;
  SELECT count(*) INTO v_n FROM object_list_members WHERE list_id = v_own AND ra = 151.09 AND dec = 2.59;
  IF v_n <> 1 THEN
    RAISE EXCEPTION 'two objects at one position: % member rows (want 1)', v_n;
  END IF;
  -- A coordinate-only row at that position goes to one twin; the other is a conflict.
  PERFORM set_config('role', 'postgres', true);
  DELETE FROM object_list_members WHERE list_id = v_own AND ra = 151.09 AND dec = 2.59;
  INSERT INTO object_list_members (list_id, object_id, ra, dec) VALUES (v_own, NULL, 151.09, 2.59);
  PERFORM set_config('role', 'service_role', true);
  v_res := public.list_members_edit(c_owner, 'zzz-lm-owner/own', 'add',
    ARRAY['TEST-LM-TWIN-1', 'TEST-LM-TWIN-2'], c_pub, false);
  IF jsonb_array_length(v_res -> 'changed') <> 1 OR jsonb_array_length(v_res -> 'conflict') <> 1 THEN
    RAISE EXCEPTION 're-link with two objects at the position: got %', v_res;
  END IF;
  -- Remove has no conflicts: every id in scope is changed or unchanged.
  v_res := public.list_members_edit(c_owner, 'zzz-lm-owner/own', 'remove',
    ARRAY['TEST-LM-TWIN-1', 'TEST-LM-TWIN-2'], c_pub, false);
  IF jsonb_array_length(v_res -> 'changed') <> 1 OR jsonb_array_length(v_res -> 'unchanged') <> 1
     OR v_res -> 'conflict' <> '[]'::jsonb THEN
    RAISE EXCEPTION 'remove with two objects at one position: got %', v_res;
  END IF;

  -- 7) Portal path: a session's own identity wins over campfire.list_actor -----
  PERFORM set_config('role', 'authenticated', true);
  PERFORM set_config('request.jwt.claims',
    json_build_object('sub', c_owner, 'role', 'authenticated')::text, true);
  PERFORM set_config('campfire.list_actor', c_other::text, true);
  DELETE FROM object_list_members
   WHERE list_id = v_own AND object_id = (SELECT object_id FROM objects WHERE object_name = 'TEST-LM-B');
  PERFORM set_config('role', 'postgres', true);
  SELECT count(*) INTO v_n FROM list_audit_log WHERE list_id = v_own AND user_id = c_other;
  IF v_n <> 0 THEN
    RAISE EXCEPTION 'campfire.list_actor reattributed a session edit (% audit rows)', v_n;
  END IF;
  SELECT count(*) INTO v_n FROM list_audit_log a JOIN objects o ON o.object_id = a.object_id
   WHERE a.list_id = v_own AND a.action = 'remove' AND a.user_id = c_owner AND o.object_name = 'TEST-LM-B';
  IF v_n <> 1 THEN
    RAISE EXCEPTION 'session delete: % remove audit rows naming the session user (want 1)', v_n;
  END IF;

  PERFORM set_config('request.jwt.claims', '', true);
  PERFORM set_config('campfire.list_actor', '', true);
  PERFORM set_config('role', 'none', true);

  RAISE NOTICE 'OK: list_members_edit edits own lists only, inside the caller''s scope, and audits the user.';
END $$;

ROLLBACK;

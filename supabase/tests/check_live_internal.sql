-- =============================================================================
-- Who reads the live catalog: live_needs_internal() is the one switch, false
-- by default, and user_profiles.is_internal is who it lets in.
-- =============================================================================
--   1. every table an account can read has the live_is_internal policy, or is
--      in the list below of tables that are not the live catalog;
--   2. by default an account that is not internal reads what an internal one
--      with the same programs reads; with the switch on it reads no live row
--      and only its own profile, by table or by function, while an internal
--      account, a member, an admin and a share link read what they read before,
--      and a release's own rules do not change;
--   3. a grant on a public program is never stored, by insert, access code or
--      the program becoming public; a grant on a proprietary one makes the
--      account internal, which outlives the grant; an account cannot make
--      itself internal; being internal opens no proprietary program;
--   4. inspection rights make the account internal too, however they are set,
--      and it stays internal without them;
--   5. a tag is shared only with an account that can open it: not one that
--      reads no live data, nor a share link; whether another account is
--      internal is not for an account to ask.
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_live_internal.sql
\set ON_ERROR_STOP on
BEGIN;

-- the switch, as a migration would set it
CREATE FUNCTION pg_temp.zzz_live_switch(p_on boolean) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  EXECUTE format($f$CREATE OR REPLACE FUNCTION public.live_needs_internal() RETURNS boolean
    LANGUAGE sql STABLE SET search_path = public, pg_temp AS 'SELECT %s'$f$, p_on::text);
END $$;

-- p_sql as the account p_user, its one value as text
CREATE FUNCTION pg_temp.zzz_live_as(p_user uuid, p_sql text) RETURNS text LANGUAGE plpgsql AS $$
DECLARE v text;
BEGIN
  PERFORM set_config('request.jwt.claims', json_build_object('role', 'authenticated', 'sub', p_user)::text, true);
  SET LOCAL ROLE authenticated;
  EXECUTE p_sql INTO v;
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  RETURN v;
EXCEPTION WHEN OTHERS THEN
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  RETURN 'ERR ' || SQLSTATE;
END $$;

-- the row count of every live table as p_user reads it, one line
CREATE FUNCTION pg_temp.zzz_live_counts(p_user uuid) RETURNS text LANGUAGE sql AS $$
  SELECT string_agg(tablename || ' ' || pg_temp.zzz_live_as(p_user, format('SELECT count(*)::text FROM public.%I', tablename)), ', ' ORDER BY tablename)
  FROM pg_policies WHERE schemaname = 'public' AND policyname = 'live_is_internal' AND tablename <> 'user_profiles'
$$;

DO $$
DECLARE
  u_admin uuid := '11111111-1111-1111-1111-111111111111';
  u_member uuid := '22222222-2222-2222-2222-222222222222';
  u_viewer uuid := '33333333-3333-3333-3333-333333333333';
  u_link uuid := '44444444-4444-4444-4444-444444444444';
  u_out uuid := '77777777-7777-4777-8777-777777777777';
  u_new uuid := '88888888-8888-4888-8888-888888888888'; list_id integer;
  got text; want text; bad text; u uuid; before jsonb := '{}'; release_before text; pub text; prop text;
  q_release text := $q$SELECT (SELECT count(*) FROM public.dr_manifest WHERE program_slug IS NOT NULL) || ' program files, ' || (SELECT count(*) FROM public.dr_mosaics) || ' mosaics'$q$;
BEGIN
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  UPDATE user_profiles SET is_internal = true WHERE user_id = u_viewer;  -- the seed's outside account, internal here

  -- 1. every readable table is gated or listed
  SELECT string_agg(DISTINCT p.tablename::text, ', ') INTO bad
  FROM pg_policies p
  WHERE p.schemaname = 'public' AND p.permissive = 'PERMISSIVE' AND p.cmd IN ('SELECT', 'ALL')
    AND p.roles && ARRAY['authenticated', 'public']::name[]
    AND NOT EXISTS (SELECT 1 FROM pg_policies g WHERE g.schemaname = 'public' AND g.tablename = p.tablename
                    AND g.policyname = 'live_is_internal' AND g.permissive = 'RESTRICTIVE'
                    AND g.roles = ARRAY['authenticated']::name[] AND g.qual LIKE '%can_read_live()%')
    AND p.tablename NOT LIKE 'dr\_%'            -- releases: their own rules
    AND p.tablename NOT IN (
      'fitsgl_datasets', 'map_layers', 'flag_definitions',                     -- map imagery and vocabulary: every account
      'access_codes', 'api_keys', 'code_redemptions', 'download_log',          -- own rows, or an admin's
      'inspection_access_requests', 'password_reset_log', 'pending_invites',
      'refresh_tokens', 'share_links', 'user_program_access',
      'deploy_events', 'deploy_scope_state', 'exposures', 'exposure_wcs',      -- admin only
      'wcs_lookup_tables', 'mosaic_manifests', 'mosaic_inputs',
      'nirspec_rate_exposures', 'nirspec_source_review', 'spectrum_exposures');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'tables any account may read, with neither a live_is_internal policy nor a place in this list: %', bad;
  END IF;
  RAISE NOTICE 'OK 1: every table an account can read is gated or listed';

  -- 2. the switch
  IF public.live_needs_internal() THEN RAISE EXCEPTION 'live_needs_internal() should be false'; END IF;
  INSERT INTO auth.users (id, email) VALUES (u_out, 'zzz-outside@campfire.dev');
  INSERT INTO user_profiles (user_id, username, full_name) VALUES (u_out, 'zzz-outside', 'zzz') ON CONFLICT (user_id) DO NOTHING;
  IF (SELECT is_internal FROM user_profiles WHERE user_id = u_out) THEN RAISE EXCEPTION 'a new account should not be internal'; END IF;

  FOREACH u IN ARRAY ARRAY[u_admin, u_member, u_viewer, u_link, u_out] LOOP
    before := before || jsonb_build_object(u::text, pg_temp.zzz_live_counts(u));
  END LOOP;
  release_before := pg_temp.zzz_live_as(u_out, q_release);
  IF before ->> u_viewer::text LIKE '%spectra 0%' OR before ->> u_link::text LIKE '%spectra 0%' OR release_before ~ '(ERR|\m0 )' THEN
    RAISE EXCEPTION 'the seed should hold live spectra for the viewer and the link, and a release (%)', release_before;
  END IF;
  -- off: no difference between an internal account and another with no program of its own
  IF pg_temp.zzz_live_as(u_out, 'SELECT count(*)::text FROM public.spectra') <> pg_temp.zzz_live_as(u_viewer, 'SELECT count(*)::text FROM public.spectra')
     OR pg_temp.zzz_live_as(u_out, 'SELECT public.can_read_live()::text') <> 'true' THEN
    RAISE EXCEPTION 'with the switch off, an account that is not internal should read the public catalog';
  END IF;

  PERFORM pg_temp.zzz_live_switch(true);
  FOREACH u IN ARRAY ARRAY[u_admin, u_member, u_viewer, u_link] LOOP
    got := pg_temp.zzz_live_counts(u);
    IF got <> before ->> u::text THEN RAISE EXCEPTION '% reads something else with the switch on: [%] was [%]', u, got, before ->> u::text; END IF;
  END LOOP;
  got := pg_temp.zzz_live_counts(u_out);
  IF got ~ '(ERR| [1-9])' THEN RAISE EXCEPTION 'an outside account reads live rows: %', got; END IF;
  IF pg_temp.zzz_live_as(u_out, 'SELECT string_agg(username, '','') FROM public.user_profiles') IS DISTINCT FROM 'zzz-outside' THEN
    RAISE EXCEPTION 'an outside account should read its own profile and no other';
  END IF;
  IF pg_temp.zzz_live_as(u_out, 'SELECT public.accessible_program_slugs()::text') <> '{}'
     OR pg_temp.zzz_live_as(u_out, 'SELECT public.can_read_live()::text') <> 'false' THEN
    RAISE EXCEPTION 'an outside account should have no live program';
  END IF;
  -- the functions that read past the policies, asked for every program by name
  FOREACH got IN ARRAY ARRAY[
    'SELECT count(*)::text FROM public.get_observation_stats((SELECT array_agg(program_slug) FROM public.mv_programs_overview), true)',
    'SELECT count(*)::text FROM public.get_observations_overview((SELECT array_agg(program_slug) FROM public.mv_programs_overview), true)',
    'SELECT count(*)::text FROM public.object_line_values(''Ha'', NULL, NULL, true, (SELECT array_agg(program_slug) FROM public.mv_programs_overview), true)',
    'SELECT count(*)::text FROM public.object_band_values(''F444W'', NULL, NULL, NULL, NULL, (SELECT array_agg(program_slug) FROM public.mv_programs_overview), true)'
  ] LOOP
    IF pg_temp.zzz_live_as(u_out, got) <> '0' THEN
      RAISE EXCEPTION 'an outside account gets % from: %', pg_temp.zzz_live_as(u_out, got), got;
    END IF;
  END LOOP;
  IF pg_temp.zzz_live_as(u_out, q_release) <> release_before THEN
    RAISE EXCEPTION 'the switch changed what an outside account reads of a release';
  END IF;
  IF position('can_read_live' IN pg_get_functiondef('public.readable_program_slugs(text[])'::regprocedure)) > 0 THEN
    RAISE EXCEPTION 'readable_program_slugs() must not read the switch: release rules call it';
  END IF;
  RAISE NOTICE 'OK 2: off, nothing changes; on, an outside account reads no live row and everyone else reads as before';

  -- 3. the grants (the switch still on)
  SELECT min(program_slug) INTO pub FROM programs WHERE is_public;
  SELECT min(program_slug) INTO prop FROM programs WHERE NOT is_public;
  INSERT INTO user_program_access (user_id, program_slug) VALUES (u_out, pub);
  IF EXISTS (SELECT 1 FROM user_program_access WHERE user_id = u_out)
     OR (SELECT is_internal FROM user_profiles WHERE user_id = u_out) THEN
    RAISE EXCEPTION 'a grant on a public program should be neither stored nor counted';
  END IF;
  -- an account cannot make itself internal, or grant itself a program
  IF pg_temp.zzz_live_as(u_out, format('WITH u AS (UPDATE public.user_profiles SET is_internal = true WHERE user_id = %L RETURNING 1) SELECT count(*)::text FROM u', u_out)) <> 'ERR 42501' THEN
    RAISE EXCEPTION 'an account made itself internal';
  END IF;
  IF pg_temp.zzz_live_as(u_out, format('WITH g AS (INSERT INTO public.user_program_access (user_id, program_slug) VALUES (%L, %L) RETURNING 1) SELECT count(*)::text FROM g', u_out, prop)) NOT LIKE 'ERR%' THEN
    RAISE EXCEPTION 'an account granted itself a program';
  END IF;
  -- access codes: public programs only, then a mix
  INSERT INTO access_codes (code, grants_all_programs, program_slugs, is_active, created_by) VALUES
    ('ZZZ-PUBLIC', false, ARRAY[pub], true, u_admin), ('ZZZ-MIXED', false, ARRAY[pub, prop], true, u_admin);
  got := pg_temp.zzz_live_as(u_out, $q$SELECT public.redeem_access_code('ZZZ-PUBLIC') ->> 'status'$q$);
  IF got <> 'no_programs' THEN RAISE EXCEPTION 'a code for public programs only: got %', got; END IF;
  got := pg_temp.zzz_live_as(u_out, $q$SELECT (public.redeem_access_code('ZZZ-MIXED') - 'grants_all_programs')::text$q$);
  IF got::jsonb <> '{"status": "ok", "programs_granted": 1}' THEN RAISE EXCEPTION 'a code for a public and a proprietary program: got %', got; END IF;
  SELECT string_agg(program_slug, ',') INTO got FROM user_program_access WHERE user_id = u_out;
  IF got IS DISTINCT FROM prop OR NOT (SELECT is_internal FROM user_profiles WHERE user_id = u_out) THEN
    RAISE EXCEPTION 'the proprietary program should be granted and make the account internal, got %', got;
  END IF;
  -- the program becomes public: no grant is left, and the account stays internal
  UPDATE programs SET is_public = true WHERE program_slug = prop;
  IF EXISTS (SELECT 1 FROM user_program_access WHERE program_slug = prop) THEN RAISE EXCEPTION 'a program that became public kept its grants'; END IF;
  IF pg_temp.zzz_live_as(u_out, 'SELECT public.can_read_live()::text') <> 'true' THEN RAISE EXCEPTION 'the account should stay internal'; END IF;
  -- proprietary again: closed to it, being internal grants no program; a grant and its removal leave the flag
  UPDATE programs SET is_public = false WHERE program_slug = prop;
  IF pg_temp.zzz_live_as(u_out, format('SELECT (%L = ANY (public.accessible_program_slugs()))::text', prop)) <> 'false' THEN
    RAISE EXCEPTION 'being internal opened a proprietary program';
  END IF;
  UPDATE user_profiles SET is_internal = false WHERE user_id = u_out;
  INSERT INTO user_program_access (user_id, program_slug) VALUES (u_out, prop);
  DELETE FROM user_program_access WHERE user_id = u_out;
  IF NOT (SELECT is_internal FROM user_profiles WHERE user_id = u_out) THEN RAISE EXCEPTION 'removing the grant took the flag back'; END IF;
  RAISE NOTICE 'OK 3: grants are for proprietary programs, make an account internal for good, and nobody promotes themselves';

  -- 4. inspection rights
  UPDATE user_profiles SET is_internal = false WHERE user_id = u_out;
  UPDATE user_profiles SET can_inspect = true WHERE user_id = u_out;
  IF NOT (SELECT is_internal FROM user_profiles WHERE user_id = u_out) THEN RAISE EXCEPTION 'inspection rights should make the account internal'; END IF;
  UPDATE user_profiles SET is_internal = false WHERE user_id = u_out;
  IF NOT (SELECT is_internal FROM user_profiles WHERE user_id = u_out) THEN RAISE EXCEPTION 'an account that may inspect should stay internal'; END IF;
  UPDATE user_profiles SET can_inspect = false WHERE user_id = u_out;
  IF NOT (SELECT is_internal FROM user_profiles WHERE user_id = u_out) THEN RAISE EXCEPTION 'losing inspection rights took the flag back'; END IF;
  INSERT INTO auth.users (id, email) VALUES (u_new, 'zzz-inspector@campfire.dev');
  DELETE FROM user_profiles WHERE user_id = u_new;
  INSERT INTO user_profiles (user_id, username, full_name, can_inspect) VALUES (u_new, 'zzz-inspector', 'zzz', true);
  IF NOT (SELECT is_internal FROM user_profiles WHERE user_id = u_new) THEN RAISE EXCEPTION 'an account created with inspection rights should be internal'; END IF;
  RAISE NOTICE 'OK 4: inspection rights make an account internal for good';

  -- 5. sharing a tag (the switch on)
  UPDATE user_profiles SET is_internal = false WHERE user_id = u_out;
  INSERT INTO object_lists (name, slug, created_by, visibility) VALUES ('zzz', 'zzz-live-share', u_member, 'private') RETURNING id INTO list_id;
  want := format($q$WITH s AS (INSERT INTO public.object_list_shares (list_id, user_id, role, granted_by) VALUES (%s, %%L, 'viewer', %L) RETURNING 1) SELECT count(*)::text FROM s$q$, list_id, u_member);
  FOREACH u IN ARRAY ARRAY[u_out, u_link] LOOP
    IF pg_temp.zzz_live_as(u_member, format(want, u)) <> 'ERR 42501' THEN RAISE EXCEPTION 'a tag was shared with %, which cannot open it', u; END IF;
  END LOOP;
  IF pg_temp.zzz_live_as(u_member, format(want, u_viewer)) <> '1' THEN RAISE EXCEPTION 'a tag should be shared with an internal account'; END IF;
  IF pg_temp.zzz_live_as(u_member, format('SELECT public.account_reads_live(%L)::text', u_out)) <> 'ERR 42501' THEN
    RAISE EXCEPTION 'an account asked whether another one is internal';
  END IF;
  PERFORM pg_temp.zzz_live_switch(false);
  IF pg_temp.zzz_live_as(u_member, format(want, u_out)) <> '1' THEN RAISE EXCEPTION 'with the switch off, a tag is shared with any account'; END IF;
  RAISE NOTICE 'OK 5: a tag is shared only with an account that can open it';
END $$;

ROLLBACK;

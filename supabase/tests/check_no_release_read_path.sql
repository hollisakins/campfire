-- =============================================================================
-- The live catalog has no release read path.
-- =============================================================================
-- A release is read from its own schema (rel_<tag>, through release_query),
-- a snapshot from snap_<tag>. The live queries read the live tables and
-- nothing else: there is no request header that swaps them for frozen rows,
-- no view that unions live and frozen rows, and no pre-request hook. A hook
-- left registered on the authenticator role without its function fails
-- every Data API request, so its absence is checked here too.
--   1. the old objects are gone: the cat_* views, dr_request_context,
--      dr_browse_tag, dr_assert_live, cat_program_slugs;
--   2. the authenticator role carries no pgrst.db_pre_request;
--   3. no function in public reads a cat_* view, the release setting or the
--      dropped helpers;
--   4. the frozen spectroscopy tables are read by admins only (they are the
--      source of a release's exports, index schema and snapshot); the frozen
--      rows a release page reads keep their reader policies;
--   5. a leftover release setting changes nothing a live query returns.
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_no_release_read_path.sql
\set ON_ERROR_STOP on
BEGIN;

DO $$
DECLARE
  bad text; t text; n_live bigint; n_set bigint;
  usr uuid := (SELECT id FROM auth.users WHERE email = 'user@campfire.dev');
BEGIN
  -- 1.
  SELECT string_agg(c.relname, ', ' ORDER BY c.relname) INTO bad
  FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace AND c.relname LIKE 'cat\_%' AND c.relkind IN ('v', 'm', 'r');
  IF bad IS NOT NULL THEN RAISE EXCEPTION 'catalog source views exist: %', bad; END IF;
  SELECT string_agg(p.proname, ', ' ORDER BY p.proname) INTO bad
  FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace
    AND p.proname IN ('dr_request_context', 'dr_browse_tag', 'dr_assert_live', 'cat_program_slugs');
  IF bad IS NOT NULL THEN RAISE EXCEPTION 'release-browsing functions exist: %', bad; END IF;
  RAISE NOTICE 'OK 1: no cat_* views, no hook or browsing helpers';

  -- 2.
  SELECT string_agg(r.rolname || ': ' || c, '; ') INTO bad
  FROM pg_roles r, unnest(r.rolconfig) c WHERE c LIKE 'pgrst.db_pre_request=%';
  IF bad IS NOT NULL THEN RAISE EXCEPTION 'a PostgREST pre-request hook is registered: %', bad; END IF;
  SELECT string_agg(d.setconfig::text, '; ') INTO bad
  FROM pg_db_role_setting d WHERE d.setconfig::text LIKE '%pgrst.db_pre_request=%';
  IF bad IS NOT NULL THEN RAISE EXCEPTION 'a PostgREST pre-request hook is registered (per database): %', bad; END IF;
  RAISE NOTICE 'OK 2: no pgrst.db_pre_request on any role';

  -- 3.
  SELECT string_agg(p.proname, ', ' ORDER BY p.proname) INTO bad
  FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace
    AND (p.prosrc ~ '\mcat_(objects|targets|spectra|line_fits|lines|catalog_matches|photometry|mosaics|fields|filter_options|program_slugs)\M'
         OR p.prosrc ~ 'campfire\.dr_tag' OR p.prosrc ~* 'x-campfire-dr'
         OR p.prosrc ~ '\m(dr_browse_tag|dr_assert_live|dr_request_context)\M');
  IF bad IS NOT NULL THEN RAISE EXCEPTION 'functions still on the release read path: %', bad; END IF;
  RAISE NOTICE 'OK 3: no function reads a cat_* view, the release setting or the dropped helpers';

  -- 4.
  FOREACH t IN ARRAY ARRAY['dr_spectra', 'dr_targets', 'dr_objects', 'dr_line_fits', 'dr_lines',
                           'dr_catalog_matches', 'dr_photometry', 'dr_filter_options',
                           'dr_programs', 'dr_observations', 'dr_shutters'] LOOP
    SELECT string_agg(pol.policyname || ' (' || array_to_string(pol.roles, ',') || '): ' || pol.qual, '; ') INTO bad
    FROM pg_policies pol WHERE pol.schemaname = 'public' AND pol.tablename = t
      AND NOT (pol.cmd = 'SELECT' AND pol.roles = '{authenticated}' AND pol.qual = '( SELECT is_admin() AS is_admin)');
    IF bad IS NOT NULL THEN RAISE EXCEPTION '% has a policy other than admin-only SELECT: %', t, bad; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policies pol WHERE pol.schemaname = 'public' AND pol.tablename = t) THEN
      RAISE EXCEPTION '% has no policy at all', t;
    END IF;
    IF has_table_privilege('anon', 'public.' || t, 'SELECT') OR has_table_privilege('campfire_reader', 'public.' || t, 'SELECT') THEN
      RAISE EXCEPTION '% is granted to a signed-out role', t;
    END IF;
  END LOOP;
  FOREACH t IN ARRAY ARRAY['dr_releases', 'dr_docs', 'dr_errata', 'dr_manifest', 'dr_mosaics', 'dr_fields'] LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_policies pol WHERE pol.schemaname = 'public' AND pol.tablename = t
                     AND pol.policyname = 'select_' || t AND pol.qual LIKE '%dr_visible_tags()%')
       OR NOT EXISTS (SELECT 1 FROM pg_policies pol WHERE pol.schemaname = 'public' AND pol.tablename = t
                        AND pol.policyname = 'reader_select_' || t) THEN
      RAISE EXCEPTION '% lost a reader policy (a release page reads it)', t;
    END IF;
  END LOOP;
  -- a signed-in reader reads none of the published seed release's frozen spectroscopy rows
  PERFORM set_config('request.jwt.claims', json_build_object('sub', usr, 'role', 'authenticated')::text, true);
  SET LOCAL ROLE authenticated;
  SELECT (SELECT count(*) FROM dr_spectra) + (SELECT count(*) FROM dr_objects) + (SELECT count(*) FROM dr_targets)
       + (SELECT count(*) FROM dr_line_fits) + (SELECT count(*) FROM dr_lines) + (SELECT count(*) FROM dr_catalog_matches)
       + (SELECT count(*) FROM dr_photometry) + (SELECT count(*) FROM dr_filter_options) INTO n_set;
  RESET ROLE;
  IF n_set <> 0 THEN RAISE EXCEPTION 'a reader reads % frozen spectroscopy rows', n_set; END IF;
  IF (SELECT count(*) FROM dr_spectra WHERE tag = 'DR-seed') = 0 THEN RAISE EXCEPTION 'seed: DR-seed has no frozen spectra'; END IF;
  RAISE NOTICE 'OK 4: frozen spectroscopy tables admin-only; release-page tables keep their reader policies';

  -- 5. (the setting the old hook wrote: a session that still carries it reads live)
  SET LOCAL ROLE authenticated;
  SELECT count(*) INTO n_live FROM public.get_filtered_object_ids(p_program_slugs => (SELECT public.accessible_program_slugs()));
  PERFORM set_config('campfire.dr_tag', 'DR-seed', true);
  SELECT count(*) INTO n_set FROM public.get_filtered_object_ids(p_program_slugs => (SELECT public.accessible_program_slugs()));
  PERFORM set_config('campfire.dr_tag', '', true);
  RESET ROLE;
  IF n_live = 0 OR n_live <> n_set THEN RAISE EXCEPTION 'the release setting changed a live query: % vs %', n_live, n_set; END IF;
  -- the sync streams answer whatever the session carries
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  PERFORM set_config('campfire.dr_tag', 'DR-seed', true);
  PERFORM 1 FROM public.get_sync_deletions(now() - interval '1 day') LIMIT 1;
  PERFORM set_config('campfire.dr_tag', '', true);
  RAISE NOTICE 'OK 5: a leftover release setting changes nothing (% objects either way)', n_live;
END $$;

ROLLBACK;
\echo 'check_no_release_read_path: OK'

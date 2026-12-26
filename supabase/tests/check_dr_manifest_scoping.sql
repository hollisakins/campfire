-- Guard: the release manifest must stay CALLER-SCOPED.
--
-- Every file served under a data release (spectrum sidecars, downloads,
-- NIRCam images, page assets, the bearer file routes) is decided on a
-- dr_manifest row, read under select_dr_manifest: the cookie paths with the
-- viewer's client, the bearer file routes as the caller (callerClient, then
-- resolveReleaseMembersAs in web/lib/server/dr-files.ts). If the policy drifts, a reader could obtain an
-- archive url for a program they do not hold, a link account could list a
-- release's files, or an unpublished release could leak through its files.
-- This asserts the policy's four rules directly on the table, before and
-- after publish:
--   program rows        -> holders of that program only (programs public AT THE
--                          RELEASE'S FREEZE: everyone; a program made public or
--                          proprietary since keeps the freeze's visibility under
--                          that tag, membership is today's: a program made
--                          public has no members left, so its rows there are
--                          an admin's)
--   field-level rows    -> every non-link reader of a visible tag (program_slug NULL)
--   page rows           -> every reader of a visible tag (component 'page')
--   link accounts, anon -> the page rows (component 'page', a field's layout figure)
--   unpublished tag     -> admins only
--
-- Run locally:
--   eval "$(supabase status -o env | grep '^DB_URL=')"
--   psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_dr_manifest_scoping.sql
BEGIN;

INSERT INTO programs (program_slug, program_name, is_public) VALUES
  ('zzz_ms_pub',  'Manifest Scoping Public',  true),
  ('zzz_ms_prop', 'Manifest Scoping Private', false);
INSERT INTO observations (observation, program_slug, jwst_program_id, field) VALUES
  ('zzz_ms_obs_pub',  'zzz_ms_pub',  9701, 'zzz_ms_field'),
  ('zzz_ms_obs_prop', 'zzz_ms_prop', 9702, 'zzz_ms_field');

INSERT INTO auth.users (id, email) VALUES
  ('00000000-0000-0000-0000-0000000000e1', 'zzz-ms-admin@test.invalid'),
  ('00000000-0000-0000-0000-0000000000e2', 'zzz-ms-grantee@test.invalid'),
  ('00000000-0000-0000-0000-0000000000e3', 'zzz-ms-nogrant@test.invalid'),
  ('00000000-0000-0000-0000-0000000000e4', 'zzz-ms-link@test.invalid');
INSERT INTO user_profiles (user_id, username, full_name, is_admin, is_link_account, can_comment, can_inspect) VALUES
  ('00000000-0000-0000-0000-0000000000e1', 'zzz-ms-admin',   'ZZZ MS Admin',   true,  false, true, true),
  ('00000000-0000-0000-0000-0000000000e2', 'zzz-ms-grantee', 'ZZZ MS Grantee', false, false, true, false),
  ('00000000-0000-0000-0000-0000000000e3', 'zzz-ms-nogrant', 'ZZZ MS NoGrant', false, false, true, false),
  ('00000000-0000-0000-0000-0000000000e4', 'zzz-ms-link',    'ZZZ MS Link',    false, true,  false, false);
INSERT INTO user_program_access (user_id, program_slug) VALUES
  ('00000000-0000-0000-0000-0000000000e2', 'zzz_ms_prop');
INSERT INTO share_links (token, label, observation, link_user_id, link_password, include_drafts, allow_download, created_by)
VALUES ('zzz_ms_tok', 'ms link', 'zzz_ms_obs_pub', '00000000-0000-0000-0000-0000000000e4', 'x', false, true,
        '00000000-0000-0000-0000-0000000000e1');

-- The spectra frozen with the release: what says which programs were public
-- at its freeze (dr_public_programs).
ALTER TABLE dr_spectra DISABLE TRIGGER USER;
INSERT INTO dr_spectra (tag, spectrum_id, grating, fits_path, updated_at, target_name, dq_flags, deploy_status,
                        program_slug, observation, is_public, filter, spectrum_name) VALUES
  ('DR-zzz-ms', 979001, 'PRISM', 'spectra/zzz_ms_obs_pub/pub_1_spec.fits', now(), 'zzz_ms_pub_1', 0, 'published',
   'zzz_ms_pub', 'zzz_ms_obs_pub', true, 'CLEAR', 'pub_1_spec'),
  ('DR-zzz-ms', 979002, 'PRISM', 'spectra/zzz_ms_obs_prop/prop_1_spec.fits', now(), 'zzz_ms_prop_1', 0, 'published',
   'zzz_ms_prop', 'zzz_ms_obs_prop', false, 'CLEAR', 'prop_1_spec');
ALTER TABLE dr_spectra ENABLE TRIGGER USER;

-- One frozen release with four manifest rows: a public-program spectrum, a
-- private-program spectrum, a field-level mosaic (program_slug NULL) and a
-- page asset. All archived, so a file path would serve them.
INSERT INTO dr_releases (tag, state, components, created_by, freeze_started_at, frozen_at) VALUES
  ('DR-zzz-ms', 'frozen', '["nirspec","nircam/zzz_ms_field"]'::jsonb, '00000000-0000-0000-0000-0000000000e1', now(), now()),
  ('DR-zzz-ms-draft',    'draft',    '["nirspec"]'::jsonb, '00000000-0000-0000-0000-0000000000e1', NULL, NULL),
  ('DR-zzz-ms-freezing', 'freezing', '["nirspec"]'::jsonb, '00000000-0000-0000-0000-0000000000e1', now(), NULL),
  ('DR-zzz-ms-failed',   'failed',   '["nirspec"]'::jsonb, '00000000-0000-0000-0000-0000000000e1', now(), NULL),
  ('DR-zzz-ms-ready',    'ready',    '["nirspec"]'::jsonb, '00000000-0000-0000-0000-0000000000e1', now(), now());
INSERT INTO dr_manifest (tag, storage_key, component, program_slug, field, product_type, spectrum_name, backend, bucket,
                         content_hash, size_bytes, byte_state, archive_key) VALUES
  ('DR-zzz-ms', 'data/products/nirspec/zzz_ms_obs_pub/pub_1_spec.fits',  'nirspec', 'zzz_ms_pub',  'zzz_ms_field', 'nirspec_spec', 'pub_1_spec',  'osn', 'data',
   'sha256:' || repeat('a1', 32), 100, 'stamped', 'archive/' || repeat('a1', 32) || '/products/nirspec/zzz_ms_obs_pub/pub_1_spec.fits'),
  ('DR-zzz-ms', 'data/products/nirspec/zzz_ms_obs_prop/prop_1_spec.fits', 'nirspec', 'zzz_ms_prop', 'zzz_ms_field', 'nirspec_spec', 'prop_1_spec', 'osn', 'data',
   'sha256:' || repeat('a2', 32), 100, 'stamped', 'archive/' || repeat('a2', 32) || '/products/nirspec/zzz_ms_obs_prop/prop_1_spec.fits'),
  ('DR-zzz-ms', 'data/products/nircam/zzz_ms_field/f444w/zzz_ms_field_f444w_sci.fits', 'nircam/zzz_ms_field', NULL, 'zzz_ms_field', 'nircam_mosaic', NULL, 'osn', 'data',
   'sha256:' || repeat('a3', 32), 100, 'copied', 'archive/' || repeat('a3', 32) || '/products/nircam/zzz_ms_field/f444w/zzz_ms_field_f444w_sci.fits'),
  ('DR-zzz-ms', 'dr/DR-zzz-ms/page/a4a4a4a4a4a4a4a4/nz.png', 'page', NULL, NULL, 'dr_page_asset', NULL, 'osn', 'data',
   'sha256:' || repeat('a4', 32), 100, 'copied', 'dr/DR-zzz-ms/page/a4a4a4a4a4a4a4a4/nz.png');

-- run SQL as a principal (claims + SET LOCAL ROLE); errors come back as text
CREATE FUNCTION pg_temp.zzz_ms_as(p_role text, p_uid uuid, p_sql text) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE v text;
BEGIN
  IF p_uid IS NULL THEN
    PERFORM set_config('request.jwt.claims', json_build_object('role', p_role)::text, true);
  ELSE
    PERFORM set_config('request.jwt.claims', json_build_object('sub', p_uid, 'role', p_role)::text, true);
  END IF;
  EXECUTE format('SET LOCAL ROLE %I', p_role);
  EXECUTE p_sql INTO v;
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '', true);
  RETURN v;
EXCEPTION WHEN OTHERS THEN
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '', true);
  RETURN 'ERR: ' || SQLERRM;
END $$;
GRANT EXECUTE ON FUNCTION pg_temp.zzz_ms_as(text, uuid, text) TO authenticated, anon;

DO $$
DECLARE
  admin   uuid := '00000000-0000-0000-0000-0000000000e1';
  grantee uuid := '00000000-0000-0000-0000-0000000000e2';
  nogrant uuid := '00000000-0000-0000-0000-0000000000e3';
  link    uuid := '00000000-0000-0000-0000-0000000000e4';
  principals uuid[] := ARRAY[NULL, nogrant, grantee, link, admin];
  names text[] := ARRAY['anon', 'nogrant', 'grantee', 'link', 'admin'];
  -- what each principal may see of the four rows, as a sorted list of components
  -- (frozen = unpublished: admins only; published: the policy's rules)
  frozen_expected text[] := ARRAY['', '', '', '', 'nircam/zzz_ms_field,nirspec,nirspec,page'];
  pub_expected text[] := ARRAY[
    'page',                                          -- anon: the page's figures (the field's
                                                     -- product needs an account while
                                                     -- release_data_signed_out() is false)
    'nircam/zzz_ms_field,nirspec,page',              -- nogrant: public program + field + page
    'nircam/zzz_ms_field,nirspec,nirspec,page',      -- grantee: + the private program's row
    'page',                                          -- link: as signed out
    'nircam/zzz_ms_field,nirspec,nirspec,page'];     -- admin: everything
  q constant text := $q$SELECT coalesce(string_agg(component, ',' ORDER BY component), '') FROM dr_manifest WHERE tag = 'DR-zzz-ms'$q$;
  got text; role text; j int;
BEGIN
  FOR j IN 1 .. 5 LOOP
    role := CASE WHEN j = 1 THEN 'anon' ELSE 'authenticated' END;
    got := pg_temp.zzz_ms_as(role, principals[j], q);
    got := CASE WHEN got LIKE 'ERR:%' THEN 'ERR' ELSE got END;
    IF got IS DISTINCT FROM frozen_expected[j] THEN
      RAISE EXCEPTION 'manifest (frozen) as %: got [%] expected [%]', names[j], got, frozen_expected[j];
    END IF;
  END LOOP;

  UPDATE dr_releases SET state = 'published', published_at = now() WHERE tag = 'DR-zzz-ms';
  FOR j IN 1 .. 5 LOOP
    role := CASE WHEN j = 1 THEN 'anon' ELSE 'authenticated' END;
    got := pg_temp.zzz_ms_as(role, principals[j], q);
    got := CASE WHEN got LIKE 'ERR:%' THEN 'ERR' ELSE got END;
    IF got IS DISTINCT FROM pub_expected[j] THEN
      RAISE EXCEPTION 'manifest (published) as %: got [%] expected [%]', names[j], got, pub_expected[j];
    END IF;
  END LOOP;

  -- the private program's row is the ONLY difference between nogrant and grantee
  got := pg_temp.zzz_ms_as('authenticated', nogrant,
    $q$SELECT coalesce(string_agg(program_slug, ','), '') FROM dr_manifest WHERE tag = 'DR-zzz-ms' AND program_slug = 'zzz_ms_prop'$q$);
  IF got <> '' THEN RAISE EXCEPTION 'nogrant sees the private program row: %', got; END IF;
  -- a reader can never read an archive key of a program they do not hold
  got := pg_temp.zzz_ms_as('authenticated', nogrant,
    $q$SELECT coalesce(string_agg(archive_key, ','), '') FROM dr_manifest WHERE tag = 'DR-zzz-ms' AND archive_key LIKE '%prop_1_spec%'$q$);
  IF got <> '' THEN RAISE EXCEPTION 'nogrant obtained a private archive key: %', got; END IF;
  -- withdrawn: readers lose the files again
  UPDATE dr_releases SET state = 'withdrawn', withdrawn_at = now() WHERE tag = 'DR-zzz-ms';
  got := pg_temp.zzz_ms_as('authenticated', grantee, q);
  IF got <> '' THEN RAISE EXCEPTION 'grantee still sees a withdrawn release''s manifest: %', got; END IF;
  got := pg_temp.zzz_ms_as('authenticated', admin, q);
  IF got <> 'nircam/zzz_ms_field,nirspec,nirspec,page' THEN RAISE EXCEPTION 'admin lost the withdrawn manifest: %', got; END IF;
  UPDATE dr_releases SET state = 'published', withdrawn_at = NULL WHERE tag = 'DR-zzz-ms';
  RAISE NOTICE 'OK 1: select_dr_manifest (program rows per program; field and page rows for every non-link reader; a link and anon the page rows (the program-less rows with the switch open); unpublished and withdrawn admin-only)';

  -- 2. a release's files keep the visibility of its freeze. The private
  -- program is made public in the live archive, which drops its grants: under
  -- this tag its files are an admin's. Proprietary again, a member added since
  -- the freeze reads them. And the public program made proprietary since stays
  -- every account's under this tag.
  UPDATE programs SET is_public = true WHERE program_slug = 'zzz_ms_prop';
  got := pg_temp.zzz_ms_as('authenticated', nogrant,
    $q$SELECT coalesce(string_agg(archive_key, ','), '') FROM dr_manifest WHERE tag = 'DR-zzz-ms' AND program_slug = 'zzz_ms_prop'$q$);
  IF got <> '' THEN RAISE EXCEPTION 'a program proprietary at the freeze and public since opened its release files to a non-member: %', got; END IF;
  FOR j IN 1 .. 5 LOOP
    role := CASE WHEN j = 1 THEN 'anon' ELSE 'authenticated' END;
    got := pg_temp.zzz_ms_as(role, principals[j], q);
    got := CASE WHEN got LIKE 'ERR:%' THEN 'ERR' ELSE got END;
    IF got IS DISTINCT FROM pub_expected[CASE WHEN principals[j] = grantee THEN 2 ELSE j END] THEN   -- the grantee holds no grant any more
      RAISE EXCEPTION 'manifest (private program public since) as %: got [%] expected [%]', names[j], got, pub_expected[j];
    END IF;
  END LOOP;
  UPDATE programs SET is_public = false WHERE program_slug = 'zzz_ms_prop';
  INSERT INTO user_program_access (user_id, program_slug) VALUES (nogrant, 'zzz_ms_prop'), (grantee, 'zzz_ms_prop');
  got := pg_temp.zzz_ms_as('authenticated', nogrant,
    $q$SELECT count(*)::text FROM dr_manifest WHERE tag = 'DR-zzz-ms' AND program_slug = 'zzz_ms_prop'$q$);
  IF got <> '1' THEN RAISE EXCEPTION 'a member added after the freeze does not read the program''s release files: %', got; END IF;
  DELETE FROM user_program_access WHERE user_id = nogrant AND program_slug = 'zzz_ms_prop';
  UPDATE programs SET is_public = false WHERE program_slug = 'zzz_ms_pub';
  FOR j IN 1 .. 5 LOOP
    role := CASE WHEN j = 1 THEN 'anon' ELSE 'authenticated' END;
    got := pg_temp.zzz_ms_as(role, principals[j], q);
    got := CASE WHEN got LIKE 'ERR:%' THEN 'ERR' ELSE got END;
    IF got IS DISTINCT FROM pub_expected[j] THEN
      RAISE EXCEPTION 'manifest (public program proprietary since) as %: got [%] expected [%]', names[j], got, pub_expected[j];
    END IF;
  END LOOP;
  UPDATE programs SET is_public = true WHERE program_slug = 'zzz_ms_pub';
  -- the policy reads the freeze's programs through the one access function
  IF (SELECT qual FROM pg_policies WHERE schemaname = 'public' AND tablename = 'dr_manifest' AND policyname = 'select_dr_manifest')
     NOT LIKE '%dr_readable_release_programs()%'
     OR pg_get_functiondef('public.dr_readable_release_programs()'::regprocedure) NOT LIKE '%readable_program_slugs(%COALESCE(rt.public_programs, public.dr_public_programs(t.tag))%' THEN
    RAISE EXCEPTION 'select_dr_manifest no longer reads the programs public at the release''s freeze';
  END IF;
  RAISE NOTICE 'OK 2: a release''s files keep the visibility of its freeze in both directions; membership is today''s';

  -- 3. the public set is the one the freeze recorded (dr_release_totals),
  -- computed from the frozen spectra only for a release without it. A
  -- recorded set naming the private program opens its row to every account.
  INSERT INTO dr_release_totals (tag, counts, public_programs) VALUES ('DR-zzz-ms', '{}', ARRAY['zzz_ms_prop', 'zzz_ms_pub']);
  got := pg_temp.zzz_ms_as('authenticated', nogrant,
    $q$SELECT count(*)::text FROM dr_manifest WHERE tag = 'DR-zzz-ms' AND program_slug = 'zzz_ms_prop'$q$);
  IF got <> '1' THEN RAISE EXCEPTION 'the release-file rule does not read the public set the freeze recorded: %', got; END IF;
  UPDATE dr_release_totals SET public_programs = NULL WHERE tag = 'DR-zzz-ms';
  got := pg_temp.zzz_ms_as('authenticated', nogrant,
    $q$SELECT count(*)::text FROM dr_manifest WHERE tag = 'DR-zzz-ms' AND program_slug = 'zzz_ms_prop'$q$);
  IF got <> '0' THEN RAISE EXCEPTION 'a release without a recorded public set is not read from its frozen spectra: %', got; END IF;
  RAISE NOTICE 'OK 3: the release-file rule reads the public set the freeze recorded, else the frozen spectra';
END $$;

ROLLBACK;

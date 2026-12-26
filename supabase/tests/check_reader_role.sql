-- campfire_reader: the role a caller's own SQL runs as (POST /api/v1/sql,
-- web/lib/server/sql.ts). It reads the live catalog through the views of
-- schema catalog (catalog.sql, generated from model/model.json), which show
-- the programs its connection was opened for (sql_session_open), and nothing
-- of the live catalog tables.
--
--   1. the role exists with its settings (statement timeout, read-only
--      transactions, search_path catalog, public), no superuser / createrole /
--      createdb;
--   2. its grant set is exactly the allowlist: SELECT on the catalog views,
--      the registry rows of releases and the release schemas; EXECUTE on the
--      functions the views call and on nothing else; no sequence, no
--      table of the live catalog, no reader schema, no reader policy on a live
--      catalog table;
--   3. on a fixture with a public and a private program, a draft spectrum, an
--      inactive object and an unpublished-object target, a connection opened
--      for the public programs sees through catalog their published rows and
--      not one private, draft or inactive row: on the fixture and, against
--      the row rules written out here, on the whole seed, view by view; a
--      mixed object's aggregates, its automatic redshift's spectrum, its
--      sign-off set and its redshift_source name those spectra only;
--      (3c) one opened for the private program sees that one too, one opened
--      for an account that may not read live, and one never opened, see no
--      row of any view, and no setting a caller can change widens it;
--   4. of a published release the reader sees the registry rows (its row,
--      docs, a field's mosaics and files, program-less manifest rows) and no
--      frozen catalog table, and nothing of a release that is not published;
--   5. writes are refused, the live tables and other functions are permission
--      denied, and the Figure 5 query of the design doc runs.
--
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_reader_role.sql
-- Everything is inside one rolled-back transaction.
BEGIN;

-- ============================================================================
-- 1. the role
-- ============================================================================
DO $$
DECLARE r record; cfg text[];
BEGIN
  SELECT * INTO r FROM pg_roles WHERE rolname = 'campfire_reader';
  IF NOT FOUND THEN RAISE EXCEPTION 'READER 1: role campfire_reader is missing (supabase/roles.sql / the phase4 migration)'; END IF;
  IF r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls THEN
    RAISE EXCEPTION 'READER 1: campfire_reader carries a privilege attribute';
  END IF;
  IF NOT r.rolcanlogin THEN RAISE EXCEPTION 'READER 1: campfire_reader cannot log in'; END IF;
  cfg := r.rolconfig;
  IF NOT ('statement_timeout=30s' = ANY (cfg) AND 'default_transaction_read_only=on' = ANY (cfg)
          AND 'search_path=catalog, public' = ANY (cfg) AND 'idle_in_transaction_session_timeout=60s' = ANY (cfg)) THEN
    RAISE EXCEPTION 'READER 1: role settings are %, expected the timeout, read-only and search_path settings', cfg;
  END IF;
  RAISE NOTICE 'OK 1: role present, no privilege attributes, settings %', cfg;
END $$;

-- ============================================================================
-- 2. the grant set is the allowlist
-- ============================================================================
DO $$
DECLARE
  -- public: the registry rows of releases (public.releases is the registry
  -- view, check_dr_index.sql), under the reader_select_dr_* policies
  allow text[] := ARRAY['dr_releases','dr_mosaics','dr_fields','dr_manifest','dr_docs','dr_errata','releases'];
  -- the functions the catalog views call (and footprint_distance, for a
  -- caller's own SQL): pure SQL over their arguments, and the programs of the
  -- connection
  allow_fn text[] := ARRAY['footprint_distance', 'line_fit_stale_spectrum', 'redshift_source_rule', 'sql_reader_programs'];
  got text[]; want text[]; n int; bad text;
BEGIN
  -- public: exactly the allowlist, and no column of any other relation
  SELECT array_agg(DISTINCT table_name::text ORDER BY table_name::text) INTO got
  FROM information_schema.role_table_grants
  WHERE grantee = 'campfire_reader' AND privilege_type = 'SELECT' AND table_schema = 'public';
  IF got IS DISTINCT FROM (SELECT array_agg(t ORDER BY t) FROM unnest(allow) t) THEN
    RAISE EXCEPTION 'READER 2: SELECT in public is on %, the allowlist is %', got, allow;
  END IF;
  SELECT count(*), string_agg(c.relname, ', ') INTO n, bad
  FROM pg_class c
  WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'v', 'm', 'p', 'f')
    AND c.relname <> ALL (allow)
    AND has_any_column_privilege('campfire_reader', c.oid, 'SELECT');
  IF n > 0 THEN RAISE EXCEPTION 'READER 2: columns of % readable in public', bad; END IF;
  -- catalog: every view, nothing else there
  SELECT array_agg(c.relname::text ORDER BY c.relname) INTO want
  FROM pg_class c WHERE c.relnamespace = 'catalog'::regnamespace;
  SELECT array_agg(table_name::text ORDER BY table_name::text) INTO got
  FROM information_schema.role_table_grants
  WHERE grantee = 'campfire_reader' AND privilege_type = 'SELECT' AND table_schema = 'catalog';
  IF got IS DISTINCT FROM want OR want IS NULL THEN
    RAISE EXCEPTION 'READER 2: SELECT in catalog is on %, the schema holds %', got, want;
  END IF;
  SELECT count(*), string_agg(table_schema || '.' || table_name || ':' || privilege_type, ', ') INTO n, bad
  FROM information_schema.role_table_grants
  WHERE grantee = 'campfire_reader' AND privilege_type <> 'SELECT';
  IF n > 0 THEN RAISE EXCEPTION 'READER 2: non-SELECT privileges: %', bad; END IF;
  SELECT count(*) INTO n FROM information_schema.role_table_grants
  WHERE grantee = 'campfire_reader' AND NOT (table_schema IN ('public', 'catalog')
                                             OR table_schema ~ '^rel_');      -- a release's own schema (dr_index_seal)
  IF n > 0 THEN RAISE EXCEPTION 'READER 2: grants outside public, catalog and the release schemas'; END IF;
  IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'reader') THEN
    RAISE EXCEPTION 'READER 2: the reader schema still exists (catalog replaced it)';
  END IF;
  -- policies naming the role: on the registry tables only
  SELECT string_agg(tablename || '.' || policyname, ', ') INTO bad
  FROM pg_policies WHERE schemaname = 'public' AND 'campfire_reader' = ANY (roles) AND tablename <> ALL (allow);
  IF bad IS NOT NULL THEN RAISE EXCEPTION 'READER 2: reader policies on live catalog tables: %', bad; END IF;
  -- every registry table has RLS on and a reader policy
  SELECT count(*), string_agg(t, ', ') INTO n, bad FROM unnest(allow) t
  WHERE t <> 'releases'
    AND (NOT EXISTS (SELECT 1 FROM pg_policies p WHERE p.schemaname = 'public' AND p.tablename = t AND 'campfire_reader' = ANY (p.roles))
         OR NOT (SELECT c.relrowsecurity FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace AND c.relname = t));
  IF n > 0 THEN RAISE EXCEPTION 'READER 2: registry tables without RLS or a reader policy: %', bad; END IF;
  -- the project's functions (owned by postgres; extension functions such as
  -- pg_trgm's are PUBLIC by design and carry no data): the allowlist, each
  -- plain IMMUTABLE SQL with no definer rights
  SELECT array_agg(p.proname::text ORDER BY p.proname) INTO got
  FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner
  WHERE p.pronamespace IN ('public'::regnamespace, 'catalog'::regnamespace) AND r.rolname = 'postgres'
    AND has_function_privilege('campfire_reader', p.oid, 'EXECUTE');
  IF got IS DISTINCT FROM allow_fn THEN
    RAISE EXCEPTION 'READER 2: functions executable by the reader are %, the allowlist is %', got, allow_fn;
  END IF;
  SELECT string_agg(p.proname, ', ') INTO bad
  FROM pg_proc p JOIN pg_language l ON l.oid = p.prolang
  WHERE p.pronamespace = 'public'::regnamespace AND p.proname = ANY (allow_fn) AND p.proname <> 'sql_reader_programs'
    AND NOT (l.lanname = 'sql' AND p.provolatile = 'i' AND NOT p.prosecdef);
  IF bad IS NOT NULL THEN RAISE EXCEPTION 'READER 2: allowlisted functions that are not plain IMMUTABLE SQL: %', bad; END IF;
  -- who opens a connection for whom is the web server's to say
  SELECT string_agg(f || ' / ' || r, ', ') INTO bad
  FROM unnest(ARRAY['sql_session_open(integer, uuid, text[])', 'sql_session_close(integer)', 'sql_reader_password()']) f,
       unnest(ARRAY['anon', 'authenticated', 'campfire_reader']) r
  WHERE has_function_privilege(r, 'public.' || f, 'EXECUTE');
  IF bad IS NOT NULL THEN RAISE EXCEPTION 'READER 2: executable: %', bad; END IF;
  SELECT string_agg(r, ', ') INTO bad FROM unnest(ARRAY['anon', 'authenticated', 'service_role', 'campfire_reader']) r
  WHERE has_table_privilege(r, 'public.sql_sessions', 'SELECT,INSERT,UPDATE,DELETE');
  IF bad IS NOT NULL THEN RAISE EXCEPTION 'READER 2: sql_sessions is open to %', bad; END IF;
  SELECT count(*) INTO n FROM information_schema.sequences s
  WHERE has_sequence_privilege('campfire_reader', format('%I.%I', s.sequence_schema, s.sequence_name), 'SELECT,USAGE');
  IF n > 0 THEN RAISE EXCEPTION 'READER 2: sequence privileges'; END IF;
  RAISE NOTICE 'OK 2: grant set = the catalog views + % registry relations, SELECT only; EXECUTE on % only; no sequences, no reader schema, no reader policy on a live table',
    cardinality(allow), allow_fn;
END $$;

-- ============================================================================
-- 3. live fixture: one public and one private program
-- ============================================================================
INSERT INTO programs (program_slug, program_name, is_public) VALUES
  ('zzz_rr_pub',  'Reader Public Program',  true),
  ('zzz_rr_priv', 'Reader Private Program', false);
INSERT INTO fields (field) VALUES ('zzz_rr_field');
INSERT INTO observations (observation, program_slug, jwst_program_id, field, pointings) VALUES
  ('zzz_rr_obs_pub',  'zzz_rr_pub',  9301, 'zzz_rr_field', '[{"msametid": 1}]'),
  ('zzz_rr_obs_priv', 'zzz_rr_priv', 9302, 'zzz_rr_field', '[{"msametid": 1}]');
INSERT INTO objects (object_name, field, ra, dec, programs, observations, has_published_spectrum, is_active) VALUES
  ('ZZZ-RR-PUB',      'zzz_rr_field', 161.0, 3.0, ARRAY['zzz_rr_pub'],  ARRAY['zzz_rr_obs_pub'],  true,  true),
  ('ZZZ-RR-PRIV',     'zzz_rr_field', 161.1, 3.1, ARRAY['zzz_rr_priv'], ARRAY['zzz_rr_obs_priv'], true,  true),
  ('ZZZ-RR-INACTIVE', 'zzz_rr_field', 161.2, 3.2, ARRAY['zzz_rr_pub'],  ARRAY['zzz_rr_obs_pub'],  true,  false),
  ('ZZZ-RR-UNPUB',    'zzz_rr_field', 161.3, 3.3, ARRAY['zzz_rr_pub'],  ARRAY['zzz_rr_obs_pub'],  false, true),
  ('ZZZ-RR-MIXED',    'zzz_rr_field', 161.4, 3.4, ARRAY['zzz_rr_priv', 'zzz_rr_pub'], ARRAY['zzz_rr_obs_priv', 'zzz_rr_obs_pub'], true, true),
  ('ZZZ-RR-MIXED-ALLPUB', 'zzz_rr_field', 161.5, 3.5, ARRAY['zzz_rr_pub'], ARRAY['zzz_rr_obs_pub'], true, true),
  -- public by its programs and published by its members, but its one published
  -- spectrum is the private program's and its public one a draft
  ('ZZZ-RR-PRIV-PUBDRAFT', 'zzz_rr_field', 161.6, 3.6, ARRAY['zzz_rr_priv', 'zzz_rr_pub'], ARRAY['zzz_rr_obs_priv', 'zzz_rr_obs_pub'], true, true);
INSERT INTO targets (target_name, field, ra, dec, program_slug, observation, object_id, has_published_spectrum)
SELECT v.tid, 'zzz_rr_field', v.ra, 3.0, v.prog, v.obs, o.object_id, v.pub
FROM (VALUES
  ('zzz-rr-t-pub',   161.0, 'zzz_rr_pub',  'zzz_rr_obs_pub',  'ZZZ-RR-PUB',   true),
  ('zzz-rr-t-priv',  161.1, 'zzz_rr_priv', 'zzz_rr_obs_priv', 'ZZZ-RR-PRIV',  true),
  ('zzz-rr-t-unpub', 161.3, 'zzz_rr_pub',  'zzz_rr_obs_pub',  'ZZZ-RR-UNPUB', false),
  ('zzz-rr-t-pub-nospec', 161.0, 'zzz_rr_pub', 'zzz_rr_obs_pub', 'ZZZ-RR-PUB', false),
  ('zzz-rr-t-mix-pub',  161.4, 'zzz_rr_pub',  'zzz_rr_obs_pub',  'ZZZ-RR-MIXED', true),
  ('zzz-rr-t-mix-priv', 161.4, 'zzz_rr_priv', 'zzz_rr_obs_priv', 'ZZZ-RR-MIXED', true),
  ('zzz-rr-t-allpub',   161.5, 'zzz_rr_pub',  'zzz_rr_obs_pub',  'ZZZ-RR-MIXED-ALLPUB', true),
  ('zzz-rr-t-pd-priv',  161.6, 'zzz_rr_priv', 'zzz_rr_obs_priv', 'ZZZ-RR-PRIV-PUBDRAFT', true),
  ('zzz-rr-t-pd-pub',   161.6, 'zzz_rr_pub',  'zzz_rr_obs_pub',  'ZZZ-RR-PRIV-PUBDRAFT', false),
  -- a public published spectrum whose target still names a soft-deleted object
  ('zzz-rr-t-inact',    161.2, 'zzz_rr_pub',  'zzz_rr_obs_pub',  'ZZZ-RR-INACTIVE', true)
) AS v(tid, ra, prog, obs, oid, pub)
JOIN objects o ON o.object_name = v.oid;
INSERT INTO spectra (target_name, grating, fits_path, deploy_status, redshift_auto) VALUES
  ('zzz-rr-t-pub',   'PRISM', '/tmp/zzz_rr_pub_spec.fits',   'published', 2.0),
  ('zzz-rr-t-pub',   'G395M', '/tmp/zzz_rr_pub_draft.fits',  'draft',     2.0),
  ('zzz-rr-t-priv',  'PRISM', '/tmp/zzz_rr_priv_spec.fits',  'published', 3.0),
  ('zzz-rr-t-unpub', 'PRISM', '/tmp/zzz_rr_unpub_spec.fits', 'draft',     3.0),
  ('zzz-rr-t-mix-pub',  'PRISM', '/tmp/zzz_rr_mix_pub_spec.fits',  'published', 2.0),
  ('zzz-rr-t-mix-priv', 'G395M', '/tmp/zzz_rr_mix_priv_spec.fits', 'published', 5.0),
  ('zzz-rr-t-allpub',   'PRISM', '/tmp/zzz_rr_allpub_spec.fits',   'published', 4.0),
  ('zzz-rr-t-pd-priv',  'PRISM', '/tmp/zzz_rr_pd_priv_spec.fits',  'published', 6.0),
  ('zzz-rr-t-pd-pub',   'PRISM', '/tmp/zzz_rr_pd_pub_spec.fits',   'draft',     6.0),
  ('zzz-rr-t-inact',    'PRISM', '/tmp/zzz_rr_inact_spec.fits',    'published', 7.0);
-- the stored aggregates of the mixed object, as reconcile would write them: both programs, both gratings
UPDATE objects SET n_targets = 2, n_spectra = 2, gratings = ARRAY['G395M', 'PRISM'] WHERE object_name = 'ZZZ-RR-MIXED';
-- the public object has a second, public target without a published spectrum: the stored aggregates
-- count it (build_objects counts every target), the view does not
UPDATE objects SET n_targets = 2, n_spectra = 1, gratings = ARRAY['PRISM'] WHERE object_name = 'ZZZ-RR-PUB';
-- the automatic redshift (and so the redshift) and its spectrum: the mixed
-- object's is its private member's (5.0), the public object's its own
-- published spectrum's (2.0)
UPDATE objects o SET redshift_auto_spectrum_id = s.spectrum_id, redshift_auto = s.redshift_auto
FROM spectra s
WHERE (o.object_name, s.fits_path) IN (('ZZZ-RR-MIXED', '/tmp/zzz_rr_mix_priv_spec.fits'),
                                     ('ZZZ-RR-PUB',   '/tmp/zzz_rr_pub_spec.fits'));
-- the mixed object's sign-off set names both of its published spectra
UPDATE objects o SET reviewed_spectrum_ids = ARRAY(SELECT s.spectrum_id FROM spectra s
                                                   WHERE s.fits_path IN ('/tmp/zzz_rr_mix_pub_spec.fits', '/tmp/zzz_rr_mix_priv_spec.fits')
                                                   ORDER BY 1)
 WHERE o.object_name = 'ZZZ-RR-MIXED';
INSERT INTO line_fits (spectrum_id, grating, program_slug, observation, z_used, z_source, fit_version)
SELECT s.spectrum_id, s.grating, s.program_slug, s.observation, 5.0, 'inspected', 'rr'
FROM spectra s WHERE s.fits_path LIKE '/tmp/zzz_rr_%';
INSERT INTO lines (spectrum_id, line, component, wave_rest, flux, flux_err, snr)
SELECT s.spectrum_id, 'Halpha', 'narrow', 6564.6, 1e-18, 1e-19, 10.0
FROM spectra s WHERE s.fits_path LIKE '/tmp/zzz_rr_%';
INSERT INTO catalog_matches (object_id, field, ra, dec, catalog_name)
SELECT o.object_id, 'zzz_rr_field', o.ra, o.dec, 'zzz_rr_cat' FROM objects o WHERE o.object_name LIKE 'ZZZ-RR-%';
INSERT INTO photometry (match_id, band, flux, flux_err, wav)
SELECT m.match_id, 'f444w', 1.0, 0.1, 4.4 FROM catalog_matches m WHERE m.catalog_name = 'zzz_rr_cat';
INSERT INTO shutters (field, observation, target_name, source_id, ra, dec, position_angle, shutter_idx)
SELECT 'zzz_rr_field', t.observation, t.target_name, 1, t.ra, t.dec, 0.0, 0
FROM targets t WHERE t.target_name IN ('zzz-rr-t-pub', 'zzz-rr-t-priv', 'zzz-rr-t-unpub', 'zzz-rr-t-pub-nospec');
INSERT INTO mosaics (field, tile, filter, pixel_scale, extension, epoch, file_path, deploy_status) VALUES
  ('zzz_rr_field', 'a', 'f444w', 0.03, 'sci', 'e1', '/tmp/zzz_rr_pub.fits', 'published'),
  ('zzz_rr_field', 'a', 'f200w', 0.03, 'sci', 'e1', '/tmp/zzz_rr_draft.fits', 'draft');
INSERT INTO deployments (id, field, instrument, status) VALUES
  (990011, 'zzz_rr_field', 'nircam', 'published'), (990012, 'zzz_rr_field', 'nircam', 'draft');
INSERT INTO exposures (field, filter, detector, filename) VALUES
  ('zzz_rr_field', 'f444w', 'nrcalong', 'zzz_rr_exp'), ('zzz_rr_field', 'f444w', 'nrcalong', 'zzz_rr_exp_draft');
INSERT INTO storage_objects (backend, bucket, storage_key, content_hash, size_bytes, content_type, product_type, instrument, field, filter, deployment_id) VALUES
  ('osn', 'data', 'data/products/nircam/zzz_rr_field/f444w/zzz_rr_exp.fits', 'sha256:rr1', 1, 'application/fits', 'nircam_exposure', 'nircam', 'zzz_rr_field', 'f444w', 990011),
  ('osn', 'data', 'data/products/nircam/zzz_rr_field/f444w/zzz_rr_exp_draft.fits', 'sha256:rr2', 1, 'application/fits', 'nircam_exposure', 'nircam', 'zzz_rr_field', 'f444w', 990012);
INSERT INTO wcs_lookup_tables (table_id, naxis1, naxis2, crpix1, crpix2, crval1, crval2, cdelt1, cdelt2, table_values)
VALUES ('sha256:rr', 1, 1, 0, 0, 0, 0, 1, 1, '{0}');
INSERT INTO storage_objects (backend, bucket, storage_key, content_hash, size_bytes, content_type, product_type, instrument, field, filter, deployment_id) VALUES
  ('osn', 'data', 'data/products/nircam/zzz_rr_field/f444w/zzz_rr_manifest.json', 'sha256:rrm1', 1, 'application/json', 'nircam_mosaic_manifest', 'nircam', 'zzz_rr_field', 'f444w', 990011),
  ('osn', 'data', 'data/products/nircam/zzz_rr_field/f200w/zzz_rr_manifest.json', 'sha256:rrm2', 1, 'application/json', 'nircam_mosaic_manifest', 'nircam', 'zzz_rr_field', 'f200w', 990012);
INSERT INTO mosaic_manifests (manifest_hash, storage_key, instrument, field, tile, filter, pixel_scale) VALUES
  ('sha256:rrm1', 'data/products/nircam/zzz_rr_field/f444w/zzz_rr_manifest.json', 'nircam', 'zzz_rr_field', 'a', 'f444w', '30mas'),
  ('sha256:rrm2', 'data/products/nircam/zzz_rr_field/f200w/zzz_rr_manifest.json', 'nircam', 'zzz_rr_field', 'a', 'f200w', '30mas');
INSERT INTO mosaic_inputs (manifest_hash, filename) VALUES ('sha256:rrm1', 'zzz_rr_exp.fits'), ('sha256:rrm2', 'zzz_rr_exp_draft.fits');

DO $$
BEGIN
  IF (SELECT redshift FROM objects WHERE object_name = 'ZZZ-RR-MIXED') IS DISTINCT FROM 5.0
     OR (SELECT redshift_inspected FROM objects WHERE object_name = 'ZZZ-RR-MIXED') IS NOT NULL
     OR (SELECT cardinality(reviewed_spectrum_ids) FROM objects WHERE object_name = 'ZZZ-RR-MIXED') IS DISTINCT FROM 2
     OR (SELECT redshift FROM objects WHERE object_name = 'ZZZ-RR-PUB') IS DISTINCT FROM 2.0 THEN
    RAISE EXCEPTION 'READER 3: fixture: the objects'' redshift state was not written as intended';
  END IF;
END $$;

-- SET ROLE needs membership with the SET option. A superuser has it; postgres
-- holds ADMIN on the role (creator, or the grant in supabase/roles.sql) and
-- can give itself SET inside this rolled-back transaction when it lacks it
-- (a role created by postgres itself through psql -f gets ADMIN only).
DO $$
BEGIN
  IF NOT pg_has_role(current_user, 'campfire_reader', 'SET') THEN
    EXECUTE format('GRANT campfire_reader TO %I WITH SET TRUE', current_user);
  END IF;
END $$;

-- p_sql as the reader, with the role's own search_path (SET ROLE does not apply it)
CREATE FUNCTION pg_temp.zzz_rr_text(p_sql text) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE r text;
BEGIN
  PERFORM set_config('request.jwt.claims', '', true);
  SET LOCAL ROLE campfire_reader;
  SET LOCAL search_path = catalog, public;
  EXECUTE p_sql INTO r;
  RESET ROLE;
  RESET search_path;
  RETURN r;
EXCEPTION WHEN insufficient_privilege THEN
  RESET ROLE;
  RESET search_path;
  RETURN 'denied';
END $$;

-- the connection, opened for the public programs
SELECT public.sql_session_open(pg_backend_pid(), gen_random_uuid(), (SELECT array_agg(program_slug) FROM public.programs WHERE is_public)) \g /dev/null

CREATE FUNCTION pg_temp.zzz_rr_count(p_sql text) RETURNS int
LANGUAGE sql AS $$
  SELECT CASE WHEN r = 'denied' THEN -1 ELSE r::int END FROM pg_temp.zzz_rr_text(p_sql) r;
$$;

DO $$
DECLARE
  cases text[][] := ARRAY[
    ['programs',        $q$SELECT count(*) FROM programs WHERE program_slug LIKE 'zzz_rr_%'$q$,                    '1'],
    ['observations',    $q$SELECT count(*) FROM observations WHERE observation LIKE 'zzz_rr_%'$q$,                '1'],
    ['pointings',       $q$SELECT count(*) FROM pointings WHERE observation LIKE 'zzz_rr_%'$q$,                   '1'],
    ['fields',          $q$SELECT count(*) FROM fields WHERE field = 'zzz_rr_field'$q$,                           '1'],
    ['mosaics',         $q$SELECT count(*) FROM mosaics WHERE field = 'zzz_rr_field'$q$,                          '1'],
    ['mosaics:draft',   $q$SELECT count(*) FROM mosaics WHERE field = 'zzz_rr_field' AND filter = 'f200w'$q$,     '0'],
    ['exposures',       $q$SELECT count(*) FROM exposures WHERE field = 'zzz_rr_field'$q$,                        '1'],
    ['exposures:draft', $q$SELECT count(*) FROM exposures WHERE exposure = 'zzz_rr_exp_draft.fits'$q$,            '0'],
    ['mosaic_inputs',   $q$SELECT count(*) FROM mosaic_inputs WHERE field = 'zzz_rr_field'$q$,                    '1'],
    ['mosaic_inputs:draft', $q$SELECT count(*) FROM mosaic_inputs WHERE exposure = 'zzz_rr_exp_draft.fits'$q$,    '0'],
    ['objects',         $q$SELECT count(*) FROM objects WHERE object_name LIKE 'ZZZ-RR-%'$q$,                     '3'],
    ['objects:which',   $q$SELECT count(*) FROM objects WHERE object_name IN ('ZZZ-RR-PUB', 'ZZZ-RR-MIXED', 'ZZZ-RR-MIXED-ALLPUB')$q$, '3'],
    ['spectra',         $q$SELECT count(*) FROM spectra WHERE target_name LIKE 'zzz-rr-%'$q$,                     '4'],
    ['spectra:which',   $q$SELECT count(*) FROM spectra WHERE target_name IN ('zzz-rr-t-pub', 'zzz-rr-t-mix-pub', 'zzz-rr-t-allpub') AND grating = 'PRISM'$q$, '3'],
    ['line_fits',       $q$SELECT count(*) FROM line_fits WHERE fit_version = 'rr'$q$,                            '4'],
    ['lines',           $q$SELECT count(*) FROM lines l JOIN spectra s ON s.spectrum_id = l.spectrum_id WHERE s.target_name LIKE 'zzz-rr-%'$q$, '4'],
    -- a line's object is the one its spectrum's row names: none for a soft-deleted object
    ['lines:inactive-object', $q$SELECT count(*) FROM lines l JOIN spectra s ON s.spectrum_id = l.spectrum_id WHERE s.target_name = 'zzz-rr-t-inact' AND l.object_id IS NULL AND s.object_id IS NULL$q$, '1'],
    -- an object with no public published spectrum is not the reader's (nor, in the
    -- catalog_matches and photometry counts above, its match and photometry)
    ['objects:no-public-published', $q$SELECT count(*) FROM objects WHERE object_name = 'ZZZ-RR-PRIV-PUBDRAFT'$q$, '0'],
    ['lines:raw',       $q$SELECT count(*) FROM lines l WHERE l.object_id IN (SELECT object_id FROM objects WHERE object_name LIKE 'ZZZ-RR-%')$q$, '3'],
    ['catalog_matches', $q$SELECT count(*) FROM catalog_matches WHERE catalog_name = 'zzz_rr_cat'$q$,             '3'],
    ['photometry',      $q$SELECT count(*) FROM photometry p JOIN catalog_matches m ON m.match_id = p.match_id WHERE m.catalog_name = 'zzz_rr_cat'$q$, '3'],
    ['photometry_bands',$q$SELECT count(*) FROM photometry_bands WHERE catalog_name = 'zzz_rr_cat'$q$,            '1'],
    ['shutters',        $q$SELECT count(*) FROM shutters WHERE target_name LIKE 'zzz-rr-%'$q$,                    '1'],
    ['shutters:which',  $q$SELECT count(*) FROM shutters WHERE target_name = 'zzz-rr-t-pub'$q$,                   '1'],
    -- the mixed object: aggregates over its public member only
    ['objects:mixed-aggregates', $q$SELECT count(*) FROM objects WHERE object_name = 'ZZZ-RR-MIXED' AND programs = ARRAY['zzz_rr_pub'] AND observations = ARRAY['zzz_rr_obs_pub'] AND gratings = ARRAY['PRISM'] AND cardinality(filters) = 1 AND n_targets = 1 AND n_spectra = 1$q$, '1'],
    ['objects:spectrumless-target-not-counted', $q$SELECT count(*) FROM objects WHERE object_name = 'ZZZ-RR-PUB' AND gratings = ARRAY['PRISM'] AND n_targets = 1 AND n_spectra = 1$q$, '1'],
    ['objects:redshift-spectrum-private-hidden', $q$SELECT count(*) FROM objects WHERE object_name = 'ZZZ-RR-MIXED' AND redshift = 5.0 AND redshift_auto_spectrum_id IS NULL$q$, '1'],
    ['objects:redshift-spectrum-public-shown', $q$SELECT count(*) FROM objects o JOIN spectra s ON s.spectrum_id = o.redshift_auto_spectrum_id WHERE o.object_name = 'ZZZ-RR-PUB' AND s.target_name = 'zzz-rr-t-pub'$q$, '1'],
    ['objects:sign-off-set-public-only', $q$SELECT count(*) FROM objects o JOIN spectra s ON s.target_name = 'zzz-rr-t-mix-pub' WHERE o.object_name = 'ZZZ-RR-MIXED' AND o.reviewed_spectrum_ids = ARRAY[s.spectrum_id]$q$, '1'],
    ['objects:redshift-source-external', $q$SELECT count(*) FROM objects WHERE object_name = 'ZZZ-RR-MIXED' AND redshift_source = 'external'$q$, '1'],
    ['objects:redshift-source-spectrum', $q$SELECT count(*) FROM objects o JOIN spectra s ON s.spectrum_name = o.redshift_source WHERE o.object_name = 'ZZZ-RR-PUB' AND s.target_name = 'zzz-rr-t-pub'$q$, '1'],
    -- the live tables themselves are closed
    ['public.objects-denied',   $q$SELECT count(object_id) FROM public.objects$q$,   '-1'],
    ['public.spectra-denied',   $q$SELECT count(*) FROM public.spectra$q$,           '-1'],
    ['public.targets-denied',   $q$SELECT count(*) FROM public.targets$q$,           '-1'],
    ['targets-unqualified-denied', $q$SELECT count(*) FROM targets$q$,               '-1'],
    ['public.lines-denied',     $q$SELECT count(*) FROM public.lines$q$,             '-1'],
    ['public.fields-denied',    $q$SELECT count(*) FROM public.fields$q$,            '-1']
  ];
  i int; got int;
BEGIN
  FOR i IN 1 .. array_length(cases, 1) LOOP
    got := pg_temp.zzz_rr_count(cases[i][2]);
    IF got IS DISTINCT FROM cases[i][3]::int THEN
      RAISE EXCEPTION 'READER 3 %: reader got % (expected %)', cases[i][1], got, cases[i][3];
    END IF;
  END LOOP;
  -- the whole fixture is visible to postgres, so the reader's counts above are selections, not absences
  IF (SELECT count(*) FROM spectra WHERE fits_path LIKE '/tmp/zzz_rr_%') <> 10
     OR (SELECT count(*) FROM lines l JOIN spectra s ON s.spectrum_id = l.spectrum_id WHERE s.fits_path LIKE '/tmp/zzz_rr_%') <> 10
     OR (SELECT count(*) FROM shutters WHERE target_name LIKE 'zzz-rr-%') <> 4 THEN
    RAISE EXCEPTION 'READER 3: fixture incomplete';
  END IF;
  RAISE NOTICE 'OK 3: catalog on the fixture: public published rows only, children through their parents, the mixed object scoped to its public member, the live tables closed';
END $$;

-- The whole seed: each catalog view's keys, as the reader reads them, are the
-- keys of the rows these rules admit, written on the stored is_public columns;
-- an object with a public published spectrum of its own only.
DO $$
DECLARE
  ref text[][] := ARRAY[
    ['objects', 'object_id',
     $q$SELECT o.object_id FROM public.objects o WHERE o.is_public AND o.is_active AND o.has_published_spectrum AND EXISTS (SELECT 1 FROM public.targets t JOIN public.spectra s ON s.target_name = t.target_name WHERE t.object_id = o.object_id AND s.is_public AND s.deploy_status = 'published')$q$],
    ['spectra', 'spectrum_id',
     $q$SELECT s.spectrum_id FROM public.spectra s WHERE s.is_public AND s.deploy_status = 'published'$q$],
    ['line_fits', 'spectrum_id',
     $q$SELECT f.spectrum_id FROM public.line_fits f JOIN public.spectra s ON s.spectrum_id = f.spectrum_id WHERE s.is_public AND s.deploy_status = 'published'$q$],
    ['lines', '(spectrum_id, line)',
     $q$SELECT (l.spectrum_id, l.line) FROM public.lines l JOIN public.spectra s ON s.spectrum_id = l.spectrum_id WHERE s.is_public AND s.deploy_status = 'published'$q$],
    ['catalog_matches', 'match_id',
     $q$SELECT m.match_id FROM public.catalog_matches m JOIN public.objects o ON o.object_id = m.object_id WHERE o.is_public AND o.is_active AND o.has_published_spectrum AND EXISTS (SELECT 1 FROM public.targets t JOIN public.spectra s ON s.target_name = t.target_name WHERE t.object_id = o.object_id AND s.is_public AND s.deploy_status = 'published')$q$],
    ['photometry', '(match_id, band)',
     $q$SELECT (p.match_id, p.band) FROM public.photometry p JOIN public.catalog_matches m ON m.match_id = p.match_id JOIN public.objects o ON o.object_id = m.object_id WHERE o.is_public AND o.is_active AND o.has_published_spectrum AND EXISTS (SELECT 1 FROM public.targets t JOIN public.spectra s ON s.target_name = t.target_name WHERE t.object_id = o.object_id AND s.is_public AND s.deploy_status = 'published')$q$],
    ['photometry_bands', '(catalog_name, band)',
     $q$SELECT DISTINCT (m.catalog_name, p.band) FROM public.photometry p JOIN public.catalog_matches m ON m.match_id = p.match_id JOIN public.objects o ON o.object_id = m.object_id WHERE o.is_public AND o.is_active AND o.has_published_spectrum AND EXISTS (SELECT 1 FROM public.targets t JOIN public.spectra s ON s.target_name = t.target_name WHERE t.object_id = o.object_id AND s.is_public AND s.deploy_status = 'published')$q$],
    ['programs', 'program_slug',
     $q$SELECT p.program_slug FROM public.programs p WHERE p.is_public$q$],
    ['observations', 'observation',
     $q$SELECT ob.observation FROM public.observations ob JOIN public.programs p ON p.program_slug = ob.program_slug WHERE p.is_public$q$],
    ['pointings', '(observation, pointing_id)',
     $q$SELECT (pt.observation, pt.pointing_id) FROM public.pointings pt JOIN public.observations ob ON ob.observation = pt.observation JOIN public.programs p ON p.program_slug = ob.program_slug WHERE p.is_public$q$],
    ['shutters', 'shutter_id',
     $q$SELECT sh.shutter_id FROM public.shutters sh JOIN public.targets t ON t.target_name = sh.target_name WHERE t.is_public AND t.has_published_spectrum$q$],
    ['mosaics', '(instrument, field, tile, filter, pixel_scale, epoch)',
     $q$SELECT DISTINCT (ms.instrument, ms.field, ms.tile, ms.filter, ms.pixel_scale, NULLIF(ms.epoch, '')) FROM public.mosaics ms WHERE ms.deploy_status = 'published'$q$],
    ['exposures', '(instrument, field, filter, exposure)',
     $q$SELECT (e.instrument, e.field, e.filter, e.filename || '.fits') FROM public.exposures e JOIN public.storage_objects so ON so.storage_key = concat_ws('/', 'data/products', e.instrument, e.field, e.filter, e.filename || '.fits') JOIN public.deployments d ON d.id = so.deployment_id WHERE so.status = 'active' AND d.status = 'published' AND d.field IS NOT NULL$q$],
    ['mosaic_inputs', '(instrument, field, tile, filter, pixel_scale, epoch, exposure)',
     $q$SELECT (mm.instrument, mm.field, mm.tile, mm.filter, mm.pixel_scale, NULLIF(mm.epoch, ''), mi.filename) FROM public.mosaic_manifests mm JOIN public.mosaic_inputs mi USING (manifest_hash) JOIN public.storage_objects so ON so.storage_key = mm.storage_key AND so.content_hash = mm.manifest_hash JOIN public.deployments d ON d.id = so.deployment_id WHERE so.status = 'active' AND d.status = 'published' AND d.field IS NOT NULL$q$],
    ['wcs_lookup_tables', 'table_id',
     $q$SELECT lt.table_id FROM public.wcs_lookup_tables lt$q$],
    ['fields', 'field',
     $q$SELECT f.field FROM public.fields f WHERE EXISTS (SELECT 1 FROM public.mosaics ms WHERE ms.field = f.field AND ms.deploy_status = 'published')$q$]
  ];
  i int; want text; got text; n int;
BEGIN
  FOR i IN 1 .. array_length(ref, 1) LOOP
    EXECUTE format('SELECT count(*), md5(string_agg(k::text, %L ORDER BY k::text)) FROM (%s) x(k)', '|', ref[i][3]) INTO n, want;
    got := pg_temp.zzz_rr_text(format('SELECT md5(string_agg(k::text, %L ORDER BY k::text)) FROM (SELECT %s FROM catalog.%I) x(k)',
                                      '|', ref[i][2], ref[i][1]));
    IF got IS DISTINCT FROM want OR n = 0 THEN
      RAISE EXCEPTION 'READER 3 %: the reader''s rows through catalog are not the % rows the rules admit (got %)', ref[i][1], n, got;
    END IF;
  END LOOP;
  -- no visible object carries a sign-off set or an automatic redshift's spectrum the reader cannot read
  n := pg_temp.zzz_rr_count($q$SELECT count(*) FROM objects o
    WHERE (o.redshift_auto_spectrum_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM spectra s WHERE s.spectrum_id = o.redshift_auto_spectrum_id))
       OR EXISTS (SELECT 1 FROM unnest(o.reviewed_spectrum_ids) v WHERE NOT EXISTS (SELECT 1 FROM spectra s WHERE s.spectrum_id = v))$q$);
  IF n <> 0 THEN RAISE EXCEPTION 'READER 3: % object(s) name a spectrum the reader cannot read', n; END IF;
  RAISE NOTICE 'OK 3b: on the whole seed, every catalog view holds exactly the public programs'' rows';
END $$;

-- 3c. the connection decides, not the caller's SQL
DO $$
DECLARE
  everyone text[]; t text; n int;
  forged text := $q$SELECT count(*) FROM (SELECT set_config('request.jwt.claims', '{"role":"service_role","sub":"11111111-1111-1111-1111-111111111111"}', true),
                    set_config('role', 'campfire_reader', true)) x, LATERAL (SELECT * FROM spectra WHERE program_slug = 'zzz_rr_priv' AND x IS NOT NULL) s$q$;
BEGIN
  SELECT array_agg(program_slug) INTO everyone FROM public.programs WHERE is_public OR program_slug = 'zzz_rr_priv';
  IF pg_temp.zzz_rr_count(forged) <> 0 THEN RAISE EXCEPTION 'READER 3c: forged claims opened a private program'; END IF;

  PERFORM public.sql_session_open(pg_backend_pid(), gen_random_uuid(), everyone);
  IF pg_temp.zzz_rr_count($q$SELECT count(*) FROM spectra WHERE program_slug = 'zzz_rr_priv'$q$) <> 3
     OR pg_temp.zzz_rr_count($q$SELECT count(*) FROM programs WHERE program_slug = 'zzz_rr_priv'$q$) <> 1
     OR pg_temp.zzz_rr_count($q$SELECT count(*) FROM objects WHERE object_name = 'ZZZ-RR-MIXED' AND programs = ARRAY['zzz_rr_priv', 'zzz_rr_pub'] AND n_spectra = 2 AND redshift_auto_spectrum_id IS NOT NULL$q$) <> 1 THEN
    RAISE EXCEPTION 'READER 3c: a member does not read its private program';
  END IF;

  FOR t IN SELECT table_name FROM catalog.model_tables WHERE 'catalog' = ANY (surfaces) LOOP
    PERFORM public.sql_session_open(pg_backend_pid(), gen_random_uuid(), NULL);
    n := pg_temp.zzz_rr_count(format('SELECT count(*) FROM catalog.%I', t));
    IF n <> 0 THEN RAISE EXCEPTION 'READER 3c %: % row(s) for an account that may not read live', t, n; END IF;
    PERFORM public.sql_session_close(pg_backend_pid());
    n := pg_temp.zzz_rr_count(format('SELECT count(*) FROM catalog.%I', t));
    IF n <> 0 THEN RAISE EXCEPTION 'READER 3c %: % row(s) on a connection nobody opened', t, n; END IF;
  END LOOP;
  -- another connection's row is not this one's
  PERFORM public.sql_session_open(-1, gen_random_uuid(), everyone);
  IF pg_temp.zzz_rr_count('SELECT count(*) FROM spectra') <> 0 THEN RAISE EXCEPTION 'READER 3c: read as another connection'; END IF;

  PERFORM public.sql_session_open(pg_backend_pid(), gen_random_uuid(), (SELECT array_agg(program_slug) FROM public.programs WHERE is_public));
  RAISE NOTICE 'OK 3c: the rows follow the connection: a member reads its program, an unopened connection nothing, forged claims change nothing';
END $$;

-- ============================================================================
-- 4. releases: the reader sees the registry rows of a published release (its
--    row, its docs, a field's mosaics, field row and files, the manifest rows
--    no program owns) and none of the frozen catalog tables: a spectroscopy
--    release's catalog is read in its own schema (check_dr_index.sql)
-- ============================================================================
DO $$
DECLARE
  tag_pub text; tag_field text; want int; got int; t text;
BEGIN
  SELECT tag INTO tag_pub FROM dr_releases WHERE state = 'published' AND scope = 'nirspec' ORDER BY tag LIMIT 1;
  SELECT tag INTO tag_field FROM dr_releases WHERE state = 'published' AND scope = 'imaging' ORDER BY tag LIMIT 1;
  IF tag_pub IS NULL OR tag_field IS NULL THEN
    RAISE EXCEPTION 'READER 4: the seed should carry a published NIRSpec release (DR-seed) and a field release, got % / %', tag_pub, tag_field;
  END IF;
  IF pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM dr_releases WHERE tag = %L$q$, tag_pub)) <> 1
     OR pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM releases WHERE tag IN (%L, %L)$q$, tag_pub, tag_field)) <> 2 THEN
    RAISE EXCEPTION 'READER 4: the reader does not see the published releases';
  END IF;
  -- the frozen catalog tables, the filter options and the export ledger are not the reader's
  FOREACH t IN ARRAY ARRAY['dr_objects','dr_targets','dr_spectra','dr_line_fits','dr_lines',
                           'dr_filter_options','dr_exports','dr_index_schemas',
                           'dr_programs','dr_observations','dr_shutters','dr_release_totals'] LOOP
    IF pg_temp.zzz_rr_count(format('SELECT count(*) FROM public.%I', t)) <> -1 THEN
      RAISE EXCEPTION 'READER 4 %: readable', t;
    END IF;
  END LOOP;
  -- the release row's counts, as the reader gets them, are the public
  -- programs': the seed release freezes proprietary programs too, and no
  -- number on the row may cover them (the totals are admin-only)
  IF NOT EXISTS (SELECT 1 FROM dr_spectra WHERE tag = tag_pub AND NOT is_public) THEN
    RAISE EXCEPTION 'READER 4: the seed release should freeze a proprietary program';
  END IF;
  SELECT count(*) INTO want FROM dr_spectra WHERE tag = tag_pub AND program_slug = ANY (public.dr_public_programs(tag_pub));
  IF pg_temp.zzz_rr_count(format($q$SELECT (counts->>'spectra')::int FROM dr_releases WHERE tag = %L$q$, tag_pub)) <> want
     OR pg_temp.zzz_rr_count(format($q$SELECT (counts->'public'->>'spectra')::int FROM dr_releases WHERE tag = %L$q$, tag_pub)) <> want
     OR want >= (SELECT count(*) FROM dr_spectra WHERE tag = tag_pub) THEN
    RAISE EXCEPTION 'READER 4: the release row''s spectra count is not the public programs'' (%)', want;
  END IF;
  SELECT count(*) INTO want FROM dr_manifest WHERE tag = tag_pub AND program_slug = ANY (public.dr_public_programs(tag_pub));
  IF pg_temp.zzz_rr_count(format($q$SELECT (counts->>'manifest')::int FROM dr_releases WHERE tag = %L$q$, tag_pub)) <> want
     OR pg_temp.zzz_rr_count(format($q$SELECT (counts->'by_component'->'nirspec'->>'files')::int FROM dr_releases WHERE tag = %L$q$, tag_pub)) <> want
     OR pg_temp.zzz_rr_count(format($q$SELECT (counts->>'nirspec_programs')::int FROM dr_releases WHERE tag = %L$q$, tag_pub))
        <> cardinality(public.dr_public_programs(tag_pub))
     OR pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM dr_releases WHERE tag = %L AND counts ?| ARRAY['frozen_programs','frozen_observations','shutters','redshift_auto_mismatch']$q$, tag_pub)) <> 0 THEN
    RAISE EXCEPTION 'READER 4: the release row carries a count that covers proprietary programs';
  END IF;
  -- the manifest: rows no program owns (page figures, field products), never a spectrum's
  IF NOT EXISTS (SELECT 1 FROM dr_manifest WHERE tag = tag_pub AND spectrum_name IS NOT NULL) THEN
    RAISE EXCEPTION 'READER 4: the seed release should freeze spectra';
  END IF;
  FOREACH t IN ARRAY ARRAY[tag_pub, tag_field] LOOP
    SELECT count(*) INTO want FROM dr_manifest WHERE tag = t AND spectrum_name IS NULL AND program_slug IS NULL;
    got := pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM dr_manifest WHERE tag = %L$q$, t));
    IF got <> want THEN RAISE EXCEPTION 'READER 4 dr_manifest %: reader % vs program-less %', t, got, want; END IF;
  END LOOP;
  -- the field release: its published mosaic rows, its field row and its files
  SELECT count(*) INTO want FROM dr_mosaics WHERE tag = tag_field AND deploy_status = 'published';
  got := pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM dr_mosaics WHERE tag = %L$q$, tag_field));
  IF got <> want OR want = 0 THEN RAISE EXCEPTION 'READER 4 dr_mosaics: reader % vs frozen published %', got, want; END IF;
  IF pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM dr_fields WHERE tag = %L$q$, tag_field)) <> 1 THEN
    RAISE EXCEPTION 'READER 4 dr_fields: the field release should show its one field row';
  END IF;
  SELECT count(*) INTO want FROM dr_manifest WHERE tag = tag_field;
  got := pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM dr_manifest WHERE tag = %L$q$, tag_field));
  IF got <> want OR want = 0 THEN RAISE EXCEPTION 'READER 4 dr_manifest (field): reader % vs frozen %', got, want; END IF;
  -- a release readers cannot see is invisible
  UPDATE dr_releases SET state = 'withdrawn' WHERE tag IN (tag_pub, tag_field);
  FOREACH t IN ARRAY ARRAY['dr_releases', 'releases', 'dr_docs', 'dr_errata', 'dr_mosaics', 'dr_fields', 'dr_manifest'] LOOP
    got := pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM public.%I WHERE tag IN (%L, %L)$q$, t, tag_pub, tag_field));
    IF got <> 0 THEN RAISE EXCEPTION 'READER 4 %: % row(s) visible of a withdrawn release', t, got; END IF;
  END LOOP;
  UPDATE dr_releases SET state = 'published' WHERE tag IN (tag_pub, tag_field);
  RAISE NOTICE 'OK 4: the reader sees the registry rows of % and % (program-less manifest rows only), no frozen catalog table, nothing of a withdrawn release', tag_pub, tag_field;
END $$;

-- ============================================================================
-- 4b. anon (a signed-out visitor of the release pages): the release row and
--     its docs of a published or retired release; its mosaic index, field
--     rows and the manifest rows no program owns only while
--     release_data_signed_out() (the reader reads them either way, 4); the
--     frozen catalog tables stay closed. check_release_account_gate.sql
--     guards the switch itself.
-- ============================================================================
CREATE FUNCTION pg_temp.zzz_anon_count(p_sql text) RETURNS int
LANGUAGE plpgsql AS $$
DECLARE n int;
BEGIN
  PERFORM set_config('request.jwt.claims', '', true);
  SET LOCAL ROLE anon;
  EXECUTE p_sql INTO n;
  RESET ROLE;
  RETURN n;
EXCEPTION WHEN insufficient_privilege THEN
  RESET ROLE;
  RETURN -1;
END $$;

DO $$
DECLARE
  tag_pub text; tag_field text; want int; got int; t text;
BEGIN
  SELECT tag INTO tag_pub FROM dr_releases WHERE state = 'published' AND scope = 'nirspec' ORDER BY tag LIMIT 1;
  SELECT tag INTO tag_field FROM dr_releases WHERE state = 'published' AND scope = 'imaging' ORDER BY tag LIMIT 1;
  INSERT INTO dr_docs (tag, slug, title, markdown, position) VALUES (tag_pub, 'zzz-anon', 'zzz', 'zzz', 99);
  -- exactly the readable releases are listed
  SELECT count(*) INTO want FROM dr_releases WHERE state IN ('published', 'retired');
  got := pg_temp.zzz_anon_count('SELECT count(*) FROM public.dr_releases');
  IF got <> want THEN RAISE EXCEPTION 'ANON dr_releases: anon % vs readable %', got, want; END IF;
  SELECT count(*) INTO want FROM dr_docs WHERE tag = tag_pub;
  got := pg_temp.zzz_anon_count(format($q$SELECT count(*) FROM public.dr_docs WHERE tag = %L$q$, tag_pub));
  IF got <> want THEN RAISE EXCEPTION 'ANON dr_docs: anon % vs %', got, want; END IF;
  -- the data of a release needs an account (release_data_signed_out() is
  -- false): no mosaic or field row, and of the manifest only what the pages
  -- show (the page's figures, a field's layout figure)
  IF public.release_data_signed_out() THEN
    RAISE EXCEPTION 'ANON: release_data_signed_out() should be false by default';
  END IF;
  got := pg_temp.zzz_anon_count(format($q$SELECT count(*) FROM public.dr_mosaics WHERE tag = %L$q$, tag_field));
  IF got <> 0 THEN RAISE EXCEPTION 'ANON dr_mosaics: % row(s) signed out while the data needs an account', got; END IF;
  got := pg_temp.zzz_anon_count(format($q$SELECT count(*) FROM public.dr_fields WHERE tag = %L$q$, tag_field));
  IF got <> 0 THEN RAISE EXCEPTION 'ANON dr_fields: % row(s) signed out while the data needs an account', got; END IF;
  FOREACH t IN ARRAY ARRAY[tag_pub, tag_field] LOOP
    SELECT count(*) INTO want FROM dr_manifest WHERE tag = t AND spectrum_name IS NULL AND program_slug IS NULL
      AND (component = 'page' OR product_type LIKE '%\_layout');
    got := pg_temp.zzz_anon_count(format($q$SELECT count(*) FROM public.dr_manifest WHERE tag = %L$q$, t));
    IF got <> want THEN RAISE EXCEPTION 'ANON dr_manifest %: anon % vs the page rows %', t, got, want; END IF;
  END LOOP;
  IF NOT EXISTS (SELECT 1 FROM dr_manifest WHERE tag = tag_pub AND spectrum_name IS NOT NULL) THEN
    RAISE EXCEPTION 'ANON: the seed release should freeze spectra';
  END IF;
  -- the frozen catalog, the options and the export ledger are not anon's
  FOREACH t IN ARRAY ARRAY['dr_objects','dr_targets','dr_spectra','dr_line_fits','dr_lines',
                           'dr_filter_options','dr_exports',
                           'dr_programs','dr_observations','dr_shutters'] LOOP
    IF pg_temp.zzz_anon_count(format('SELECT count(*) FROM public.%I', t)) <> -1 THEN
      RAISE EXCEPTION 'ANON %: readable', t;
    END IF;
  END LOOP;
  -- a release readers cannot see is invisible to anon
  UPDATE dr_releases SET state = 'withdrawn' WHERE tag IN (tag_pub, tag_field);
  FOREACH t IN ARRAY ARRAY['dr_releases', 'dr_docs', 'dr_errata', 'dr_mosaics', 'dr_fields', 'dr_manifest'] LOOP
    got := pg_temp.zzz_anon_count(format($q$SELECT count(*) FROM public.%I WHERE tag IN (%L, %L)$q$, t, tag_pub, tag_field));
    IF got <> 0 THEN RAISE EXCEPTION 'ANON %: % row(s) visible of a withdrawn release', t, got; END IF;
  END LOOP;
  UPDATE dr_releases SET state = 'published' WHERE tag IN (tag_pub, tag_field);
  DELETE FROM dr_docs WHERE tag = tag_pub AND slug = 'zzz-anon';
  RAISE NOTICE 'OK 4b: anon reads the release pages'' rows of % and % (no data while it needs an account), and no frozen catalog table', tag_pub, tag_field;
END $$;


-- ============================================================================
-- 5. writes refused, functions denied, the Figure 5 query runs
-- ============================================================================
DO $$
DECLARE n int; ok boolean;
BEGIN
  SET LOCAL ROLE campfire_reader;
  SET LOCAL search_path = catalog, public;     -- the role's own setting, which SET ROLE does not apply
  BEGIN
    INSERT INTO programs (program_slug, program_name) VALUES ('zzz_rr_write', 'x');
    RAISE EXCEPTION 'READER 5: the reader could INSERT';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  BEGIN
    INSERT INTO public.programs (program_slug, program_name, is_public) VALUES ('zzz_rr_write', 'x', true);
    RAISE EXCEPTION 'READER 5: the reader could INSERT into a live table';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  BEGIN
    UPDATE public.objects SET field = 'zzz_rr_other' WHERE object_name = 'ZZZ-RR-PUB';
    RAISE EXCEPTION 'READER 5: the reader could UPDATE';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  BEGIN
    PERFORM public.accessible_program_slugs();
    RAISE EXCEPTION 'READER 5: the reader could call accessible_program_slugs()';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  BEGIN
    PERFORM count(*) FROM user_profiles;
    RAISE EXCEPTION 'READER 5: the reader could read user_profiles';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  BEGIN
    PERFORM count(*) FROM storage_objects;
    RAISE EXCEPTION 'READER 5: the reader could read storage_objects';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  -- Figure 5 of the design doc, as a reader would type it
  SELECT count(*) INTO n
  FROM objects o
  WHERE o.redshift >= 4.9
    AND (o.gratings && ARRAY['PRISM', 'G395M'])
    AND EXISTS (SELECT 1 FROM lines l WHERE l.object_id = o.object_id AND l.line = 'CIII1908' AND l.snr >= 5)
    AND EXISTS (SELECT 1 FROM lines l WHERE l.object_id = o.object_id AND l.line = 'OIII5007' AND l.snr >= 3);
  RESET ROLE;
  RESET search_path;
  RAISE NOTICE 'OK 5: writes refused, functions and internal tables denied, the Figure 5 query ran (% object(s) on the seed)', n;
END $$;

ROLLBACK;

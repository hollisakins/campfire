-- campfire_reader (Catalog Read Model phase 4, supabase/reader-role.md): the
-- read-only Postgres login for public data.
--
--   1. the role exists with its settings (statement timeout, read-only
--      transactions, search_path), no superuser / createrole / createdb;
--   2. its grant set is exactly the allowlist (SELECT on the catalog tables and
--      the dr_* twins), no sequence, no function, no other table, no other
--      schema;
--   3. on a fixture with a public and a private program, a draft spectrum, an
--      inactive object and an unpublished-object target, the reader sees the
--      public published rows and not one private, draft or inactive row, on
--      every granted table, children through their parents;
--   4. the seed's DR-seed release (published) reads as frozen: the reader's
--      counts on the dr_* twins equal postgres' counts under the frozen
--      public / published / active columns, and zero rows of a release that
--      is not published;
--   5. writes are refused, every function is permission denied, and the
--      Figure 5 query of the design doc runs.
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
          AND 'search_path=reader, public' = ANY (cfg) AND 'idle_in_transaction_session_timeout=60s' = ANY (cfg)) THEN
    RAISE EXCEPTION 'READER 1: role settings are %, expected the timeout, read-only and search_path settings', cfg;
  END IF;
  RAISE NOTICE 'OK 1: role present, no privilege attributes, settings %', cfg;
END $$;

-- ============================================================================
-- 2. the grant set is the allowlist
-- ============================================================================
DO $$
DECLARE
  -- whole-table SELECT; objects / dr_objects are granted column by column
  -- (the member aggregates left out) and read through reader.objects /
  -- reader.dr_objects, which carry them scoped
  allow text[] := ARRAY['programs','observations','fields','nircam_images','targets','spectra',
                        'line_fits','lines','catalog_matches','photometry',
                        'dr_releases','dr_targets','dr_spectra','dr_line_fits','dr_lines',
                        'dr_catalog_matches','dr_photometry','dr_nircam_images','dr_fields','dr_manifest','dr_docs'];
  aggregates text[] := ARRAY['programs','observations','gratings','n_targets','n_spectra','max_snr','max_exposure_time','search_text'];
  got text[]; extra text[]; missing text[]; n int; bad text;
BEGIN
  SELECT array_agg(DISTINCT table_name ORDER BY table_name) INTO got
  FROM information_schema.role_table_grants
  WHERE grantee = 'campfire_reader' AND privilege_type = 'SELECT' AND table_schema = 'public';
  -- objects / dr_objects: no aggregate column, every other column
  SELECT count(*), string_agg(table_name || '.' || column_name, ', ') INTO n, bad
  FROM information_schema.role_column_grants
  WHERE grantee = 'campfire_reader' AND table_schema = 'public' AND table_name IN ('objects', 'dr_objects')
    AND (column_name = ANY (aggregates) OR column_name IN ('evidence_programs', 'z_source_spectrum_id', 'last_inspected_by_uuid'));
  IF n > 0 THEN RAISE EXCEPTION 'READER 2: aggregate columns granted on the objects tables: %', bad; END IF;
  SELECT count(*), string_agg(c.table_name || '.' || c.column_name, ', ') INTO n, bad
  FROM information_schema.columns c
  WHERE c.table_schema = 'public' AND c.table_name IN ('objects', 'dr_objects')
    AND c.column_name <> ALL (aggregates) AND c.column_name NOT IN ('evidence_programs', 'z_source_spectrum_id', 'last_inspected_by_uuid')
    AND NOT EXISTS (SELECT 1 FROM information_schema.role_column_grants g
                    WHERE g.grantee = 'campfire_reader' AND g.table_schema = 'public'
                      AND g.table_name = c.table_name AND g.column_name = c.column_name AND g.privilege_type = 'SELECT');
  IF n > 0 THEN RAISE EXCEPTION 'READER 2: objects columns without SELECT: %', bad; END IF;
  -- the reader views, with the tables' columns in the tables' order
  IF NOT (has_table_privilege('campfire_reader', 'reader.objects', 'SELECT')
          AND has_table_privilege('campfire_reader', 'reader.dr_objects', 'SELECT')) THEN
    RAISE EXCEPTION 'READER 2: reader.objects / reader.dr_objects not granted';
  END IF;
  -- the same columns with the same types (order is the schema file's; the
  -- migration chain's physical order may differ, as check_dr_parity notes)
  -- except the inspector's account (last_inspected_by_uuid): the reader gets
  -- the name (last_inspected_by) only
  IF (SELECT array_agg(column_name::text || ':' || data_type ORDER BY column_name) FROM information_schema.columns WHERE table_schema = 'reader' AND table_name = 'objects')
     <> (SELECT array_agg(column_name::text || ':' || data_type ORDER BY column_name) FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'objects' AND column_name <> 'last_inspected_by_uuid')
     OR (SELECT array_agg(column_name::text || ':' || data_type ORDER BY column_name) FROM information_schema.columns WHERE table_schema = 'reader' AND table_name = 'dr_objects')
     <> (SELECT array_agg(column_name::text || ':' || data_type ORDER BY column_name) FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'dr_objects' AND column_name <> 'last_inspected_by_uuid') THEN
    RAISE EXCEPTION 'READER 2: the reader views do not carry the tables'' columns and types';
  END IF;
  got := ARRAY(SELECT t FROM unnest(got) t WHERE t NOT IN ('objects', 'dr_objects'));
  SELECT array_agg(t) INTO extra FROM unnest(got) t WHERE t <> ALL (allow);
  SELECT array_agg(t) INTO missing FROM unnest(allow) t WHERE t <> ALL (COALESCE(got, '{}'));
  IF extra IS NOT NULL THEN RAISE EXCEPTION 'READER 2: SELECT granted beyond the allowlist: %', extra; END IF;
  IF missing IS NOT NULL THEN RAISE EXCEPTION 'READER 2: allowlisted tables without SELECT: %', missing; END IF;
  SELECT count(*), string_agg(table_name || ':' || privilege_type, ', ') INTO n, bad
  FROM information_schema.role_table_grants
  WHERE grantee = 'campfire_reader' AND privilege_type <> 'SELECT';
  IF n > 0 THEN RAISE EXCEPTION 'READER 2: non-SELECT privileges: %', bad; END IF;
  SELECT count(*) INTO n FROM information_schema.role_table_grants
  WHERE grantee = 'campfire_reader' AND NOT (table_schema = 'public' OR (table_schema = 'reader' AND table_name IN ('objects', 'dr_objects')));
  IF n > 0 THEN RAISE EXCEPTION 'READER 2: grants outside public and the two reader views'; END IF;
  -- the project's functions (owned by postgres; extension functions such as
  -- pg_trgm's are PUBLIC by design and carry no data)
  SELECT count(*), string_agg(p.proname, ', ') INTO n, bad
  FROM pg_proc p JOIN pg_namespace ns ON ns.oid = p.pronamespace JOIN pg_roles r ON r.oid = p.proowner
  WHERE ns.nspname = 'public' AND r.rolname = 'postgres'
    AND has_function_privilege('campfire_reader', p.oid, 'EXECUTE');
  IF n > 0 THEN RAISE EXCEPTION 'READER 2: % function(s) executable by the reader: %', n, bad; END IF;
  SELECT count(*) INTO n FROM information_schema.sequences s
  WHERE s.sequence_schema = 'public' AND has_sequence_privilege('campfire_reader', format('%I.%I', s.sequence_schema, s.sequence_name), 'SELECT,USAGE');
  IF n > 0 THEN RAISE EXCEPTION 'READER 2: sequence privileges'; END IF;
  -- every allowlisted table (and the two column-granted ones) has RLS on and a reader policy
  SELECT count(*), string_agg(t, ', ') INTO n, bad FROM unnest(allow || ARRAY['objects', 'dr_objects']) t
  WHERE NOT EXISTS (SELECT 1 FROM pg_policies p WHERE p.schemaname = 'public' AND p.tablename = t AND 'campfire_reader' = ANY (p.roles))
     OR NOT (SELECT c.relrowsecurity FROM pg_class c JOIN pg_namespace ns ON ns.oid = c.relnamespace WHERE ns.nspname = 'public' AND c.relname = t);
  IF n > 0 THEN RAISE EXCEPTION 'READER 2: allowlisted tables without RLS or a reader policy: %', bad; END IF;
  RAISE NOTICE 'OK 2: grant set = allowlist (% tables + objects / dr_objects by column + 2 reader views), SELECT only, no functions, no sequences, every table under RLS with a reader policy', array_length(allow, 1);
END $$;

-- ============================================================================
-- 3. live fixture: one public and one private program
-- ============================================================================
INSERT INTO programs (slug, program_name, is_public) VALUES
  ('zzz_rr_pub',  'Reader Public Program',  true),
  ('zzz_rr_priv', 'Reader Private Program', false);
INSERT INTO fields (name) VALUES ('zzz_rr_field');
INSERT INTO observations (name, program_slug, jwst_program_id, field) VALUES
  ('zzz_rr_obs_pub',  'zzz_rr_pub',  9301, 'zzz_rr_field'),
  ('zzz_rr_obs_priv', 'zzz_rr_priv', 9302, 'zzz_rr_field');
INSERT INTO objects (object_id, field, ra, dec, programs, observations, has_published_spectrum, is_active) VALUES
  ('ZZZ-RR-PUB',      'zzz_rr_field', 161.0, 3.0, ARRAY['zzz_rr_pub'],  ARRAY['zzz_rr_obs_pub'],  true,  true),
  ('ZZZ-RR-PRIV',     'zzz_rr_field', 161.1, 3.1, ARRAY['zzz_rr_priv'], ARRAY['zzz_rr_obs_priv'], true,  true),
  ('ZZZ-RR-INACTIVE', 'zzz_rr_field', 161.2, 3.2, ARRAY['zzz_rr_pub'],  ARRAY['zzz_rr_obs_pub'],  true,  false),
  ('ZZZ-RR-UNPUB',    'zzz_rr_field', 161.3, 3.3, ARRAY['zzz_rr_pub'],  ARRAY['zzz_rr_obs_pub'],  false, true),
  ('ZZZ-RR-MIXED',    'zzz_rr_field', 161.4, 3.4, ARRAY['zzz_rr_priv', 'zzz_rr_pub'], ARRAY['zzz_rr_obs_priv', 'zzz_rr_obs_pub'], true, true),
  ('ZZZ-RR-MIXED-ALLPUB', 'zzz_rr_field', 161.5, 3.5, ARRAY['zzz_rr_pub'], ARRAY['zzz_rr_obs_pub'], true, true);
INSERT INTO targets (target_id, field, ra, dec, program_slug, observation, object_id, has_published_spectrum)
SELECT v.tid, 'zzz_rr_field', v.ra, 3.0, v.prog, v.obs, o.id, v.pub
FROM (VALUES
  ('zzz-rr-t-pub',   161.0, 'zzz_rr_pub',  'zzz_rr_obs_pub',  'ZZZ-RR-PUB',   true),
  ('zzz-rr-t-priv',  161.1, 'zzz_rr_priv', 'zzz_rr_obs_priv', 'ZZZ-RR-PRIV',  true),
  ('zzz-rr-t-unpub', 161.3, 'zzz_rr_pub',  'zzz_rr_obs_pub',  'ZZZ-RR-UNPUB', false),
  ('zzz-rr-t-pub-nospec', 161.0, 'zzz_rr_pub', 'zzz_rr_obs_pub', 'ZZZ-RR-PUB', false),
  ('zzz-rr-t-mix-pub',  161.4, 'zzz_rr_pub',  'zzz_rr_obs_pub',  'ZZZ-RR-MIXED', true),
  ('zzz-rr-t-mix-priv', 161.4, 'zzz_rr_priv', 'zzz_rr_obs_priv', 'ZZZ-RR-MIXED', true),
  ('zzz-rr-t-allpub',   161.5, 'zzz_rr_pub',  'zzz_rr_obs_pub',  'ZZZ-RR-MIXED-ALLPUB', true)
) AS v(tid, ra, prog, obs, oid, pub)
JOIN objects o ON o.object_id = v.oid;
INSERT INTO spectra (target_id, grating, fits_path, deploy_status) VALUES
  ('zzz-rr-t-pub',   'PRISM', '/tmp/zzz_rr_pub_spec.fits',   'published'),
  ('zzz-rr-t-pub',   'G395M', '/tmp/zzz_rr_pub_draft.fits',  'draft'),
  ('zzz-rr-t-priv',  'PRISM', '/tmp/zzz_rr_priv_spec.fits',  'published'),
  ('zzz-rr-t-unpub', 'PRISM', '/tmp/zzz_rr_unpub_spec.fits', 'draft'),
  ('zzz-rr-t-mix-pub',  'PRISM', '/tmp/zzz_rr_mix_pub_spec.fits',  'published'),
  ('zzz-rr-t-mix-priv', 'G395M', '/tmp/zzz_rr_mix_priv_spec.fits', 'published'),
  ('zzz-rr-t-allpub',   'PRISM', '/tmp/zzz_rr_allpub_spec.fits',   'published');
-- every member visible: the stored aggregates are reused as stored (search_text marks the shortcut)
UPDATE objects SET n_targets = 1, n_spectra = 1, gratings = ARRAY['PRISM'], search_text = 'stored' WHERE object_id = 'ZZZ-RR-MIXED-ALLPUB';
-- the stored aggregates of the mixed object, as reconcile would write them: both programs, both gratings
UPDATE objects SET n_targets = 2, n_spectra = 2, gratings = ARRAY['G395M', 'PRISM'],
       search_text = 'ZZZ-RR-MIXED zzz-rr-t-mix-priv zzz-rr-t-mix-pub zzz_rr_priv zzz_rr_pub zzz_rr_obs_priv zzz_rr_obs_pub'
 WHERE object_id = 'ZZZ-RR-MIXED';
-- the public object has a second, public target without a published spectrum: the stored aggregates
-- count it (build_objects counts every target), the reader's policy on targets hides it
UPDATE objects SET n_targets = 2, n_spectra = 1, gratings = ARRAY['PRISM'],
       search_text = 'ZZZ-RR-PUB zzz-rr-t-pub zzz-rr-t-pub-nospec zzz_rr_pub zzz_rr_obs_pub'
 WHERE object_id = 'ZZZ-RR-PUB';
INSERT INTO line_fits (spectrum_id, target_id, grating, program_slug, observation, z_used, z_source, fit_version)
SELECT s.id, s.target_id, s.grating, s.program_slug, s.observation, 5.0, 'inspected', 'rr'
FROM spectra s WHERE s.fits_path LIKE '/tmp/zzz_rr_%';
INSERT INTO lines (spectrum_id, line, component, wave_rest, flux, flux_err, snr)
SELECT s.id, 'Halpha', 'narrow', 6564.6, 1e-18, 1e-19, 10.0
FROM spectra s WHERE s.fits_path LIKE '/tmp/zzz_rr_%';
INSERT INTO catalog_matches (object_id, field, ra, dec, catalog_name)
SELECT o.id, 'zzz_rr_field', o.ra, o.dec, 'zzz_rr_cat' FROM objects o WHERE o.object_id LIKE 'ZZZ-RR-%';
INSERT INTO photometry (match_id, band, flux, flux_err, wav)
SELECT m.id, 'f444w', 1.0, 0.1, 4.4 FROM catalog_matches m WHERE m.catalog_name = 'zzz_rr_cat';
INSERT INTO nircam_images (field, tile, filter, pixel_scale, extension, epoch, file_path, deploy_status) VALUES
  ('zzz_rr_field', 'a', 'f444w', 0.03, 'sci', 'e1', '/tmp/zzz_rr_pub.fits', 'published'),
  ('zzz_rr_field', 'a', 'f200w', 0.03, 'sci', 'e1', '/tmp/zzz_rr_draft.fits', 'draft');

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

CREATE FUNCTION pg_temp.zzz_rr_count(p_sql text) RETURNS int
LANGUAGE plpgsql AS $$
DECLARE n int;
BEGIN
  PERFORM set_config('request.jwt.claims', '', true);
  SET LOCAL ROLE campfire_reader;
  SET LOCAL search_path = reader, public;     -- the role's own setting, which SET ROLE does not apply
  EXECUTE p_sql INTO n;
  RESET ROLE;
  RETURN n;
EXCEPTION WHEN insufficient_privilege THEN
  RESET ROLE;
  RETURN -1;
END $$;

DO $$
DECLARE
  cases text[][] := ARRAY[
    ['programs',        $q$SELECT count(*) FROM programs WHERE slug LIKE 'zzz_rr_%'$q$,                              '1'],
    ['programs:private',$q$SELECT count(*) FROM programs WHERE slug LIKE 'zzz_rr_%' AND NOT is_public$q$,           '0'],
    ['observations',    $q$SELECT count(*) FROM observations WHERE name LIKE 'zzz_rr_%'$q$,                          '1'],
    ['fields',          $q$SELECT count(*) FROM fields WHERE name = 'zzz_rr_field'$q$,                               '1'],
    ['nircam_images',   $q$SELECT count(*) FROM nircam_images WHERE field = 'zzz_rr_field'$q$,                       '1'],
    ['objects',         $q$SELECT count(*) FROM objects WHERE object_id LIKE 'ZZZ-RR-%'$q$,                          '3'],
    ['objects:hidden',  $q$SELECT count(*) FROM objects WHERE object_id LIKE 'ZZZ-RR-%' AND (NOT is_public OR NOT is_active OR NOT has_published_spectrum)$q$, '0'],
    ['targets',         $q$SELECT count(*) FROM targets WHERE target_id LIKE 'zzz-rr-%'$q$,                          '3'],
    ['spectra',         $q$SELECT count(*) FROM spectra WHERE fits_path LIKE '/tmp/zzz_rr_%'$q$,                     '3'],
    ['spectra:hidden',  $q$SELECT count(*) FROM spectra WHERE fits_path LIKE '/tmp/zzz_rr_%' AND (NOT is_public OR deploy_status <> 'published')$q$, '0'],
    ['line_fits',       $q$SELECT count(*) FROM line_fits WHERE fit_version = 'rr'$q$,                               '3'],
    ['lines',           $q$SELECT count(*) FROM lines l JOIN spectra s ON s.id = l.spectrum_id WHERE s.fits_path LIKE '/tmp/zzz_rr_%'$q$, '3'],
    ['lines:raw',       $q$SELECT count(*) FROM lines l WHERE l.spectrum_id IN (SELECT id FROM spectra WHERE fits_path LIKE '/tmp/zzz_rr_%')$q$, '3'],
    ['catalog_matches', $q$SELECT count(*) FROM catalog_matches WHERE catalog_name = 'zzz_rr_cat'$q$,                '3'],
    ['photometry',      $q$SELECT count(*) FROM photometry p JOIN catalog_matches m ON m.id = p.match_id WHERE m.catalog_name = 'zzz_rr_cat'$q$, '3'],
    ['objects:mixed-aggregates', $q$SELECT count(*) FROM objects WHERE object_id = 'ZZZ-RR-MIXED' AND programs = ARRAY['zzz_rr_pub'] AND observations = ARRAY['zzz_rr_obs_pub'] AND gratings = ARRAY['PRISM'] AND n_targets = 1 AND n_spectra = 1 AND search_text NOT LIKE '%priv%'$q$, '1'],
    ['objects:spectrumless-target-recomputed', $q$SELECT count(*) FROM objects WHERE object_id = 'ZZZ-RR-PUB' AND gratings = ARRAY['PRISM'] AND n_targets = 1 AND n_spectra = 1 AND search_text = 'ZZZ-RR-PUB zzz-rr-t-pub zzz_rr_pub zzz_rr_obs_pub'$q$, '1'],
    ['objects:all-visible-stored', $q$SELECT count(*) FROM objects o WHERE o.object_id = 'ZZZ-RR-MIXED-ALLPUB' AND o.n_targets = 1 AND o.search_text = 'stored'$q$, '1'],
    ['objects:star-denied', $q$SELECT count(*) FROM (SELECT * FROM public.objects) x$q$, '-1'],
    ['objects:aggregate-column-denied', $q$SELECT count(programs) FROM public.objects$q$, '-1'],
    ['objects:id-column-allowed', $q$SELECT count(id) FROM public.objects WHERE object_id LIKE 'ZZZ-RR-%'$q$, '3']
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
  IF (SELECT count(*) FROM spectra WHERE fits_path LIKE '/tmp/zzz_rr_%') <> 7
     OR (SELECT count(*) FROM lines l JOIN spectra s ON s.id = l.spectrum_id WHERE s.fits_path LIKE '/tmp/zzz_rr_%') <> 7 THEN
    RAISE EXCEPTION 'READER 3: fixture incomplete';
  END IF;
  RAISE NOTICE 'OK 3: live tables: public published rows only, children through their parents; objects = the reader view with scoped aggregates, the table itself column-limited';
END $$;

-- ============================================================================
-- 4. the published release reads as frozen; an unpublished one is invisible
-- ============================================================================
DO $$
DECLARE
  tag_pub text; tag_field text; want int; got int; t text;
  twins text[] := ARRAY['dr_objects','dr_targets','dr_spectra','dr_line_fits','dr_lines','dr_catalog_matches',
                        'dr_photometry','dr_nircam_images','dr_fields','dr_manifest'];
BEGIN
  -- a release has one scope: the catalog checks read the NIRSpec release,
  -- the mosaic checks at the end the seeded field's release
  SELECT tag INTO tag_pub FROM dr_releases WHERE state = 'published' AND scope = 'nirspec' ORDER BY tag LIMIT 1;
  SELECT tag INTO tag_field FROM dr_releases WHERE state = 'published' AND scope = 'nircam' ORDER BY tag LIMIT 1;
  IF tag_pub IS NULL OR tag_field IS NULL THEN
    RAISE EXCEPTION 'READER 4: the seed should carry a published NIRSpec release (DR-seed) and a field release, got % / %', tag_pub, tag_field;
  END IF;
  -- the release row itself
  IF pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM dr_releases WHERE tag = %L$q$, tag_pub)) <> 1 THEN
    RAISE EXCEPTION 'READER 4: the reader does not see the published release %', tag_pub;
  END IF;
  -- frozen rows: the reader's count equals postgres' count under the frozen public/published/active columns
  SELECT count(*) INTO want FROM dr_objects WHERE tag = tag_pub AND is_public AND is_active AND has_published_spectrum;
  got := pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM dr_objects WHERE tag = %L$q$, tag_pub));   -- reader.dr_objects
  IF got <> want OR want = 0 THEN RAISE EXCEPTION 'READER 4 dr_objects: reader % vs frozen public %', got, want; END IF;
  got := pg_temp.zzz_rr_count(format($q$SELECT count(id) FROM public.dr_objects WHERE tag = %L$q$, tag_pub));  -- the policy on the table
  IF got <> want THEN RAISE EXCEPTION 'READER 4 public.dr_objects: reader % vs frozen public %', got, want; END IF;
  -- the view's aggregates describe the frozen visible members: n_spectra is the
  -- count of the reader-visible frozen spectra of the object's visible targets,
  -- gratings are theirs, n_targets the visible targets (a draft the freeze left
  -- out, a private or spectrum-less member never counted)
  got := pg_temp.zzz_rr_count(format($q$
    SELECT count(*) FROM dr_objects o
    WHERE o.tag = %L
      AND (o.n_spectra <> (SELECT count(*) FROM dr_spectra s JOIN dr_targets t ON t.tag = s.tag AND t.target_id = s.target_id
                           WHERE s.tag = o.tag AND t.object_id = o.id)
           OR o.n_targets <> (SELECT count(*) FROM dr_targets t WHERE t.tag = o.tag AND t.object_id = o.id)
           OR NOT (o.gratings <@ COALESCE((SELECT array_agg(DISTINCT s.grating) FROM dr_spectra s JOIN dr_targets t ON t.tag = s.tag AND t.target_id = s.target_id
                                           WHERE s.tag = o.tag AND t.object_id = o.id), '{}'::text[])))$q$, tag_pub));
  IF got <> 0 THEN RAISE EXCEPTION 'READER 4: % frozen object(s) whose aggregates do not describe their visible frozen members', got; END IF;
  -- the same on the live view, over the fixture and the seed
  got := pg_temp.zzz_rr_count($q$
    SELECT count(*) FROM objects o
    WHERE o.n_spectra <> (SELECT count(*) FROM spectra s JOIN targets t ON t.target_id = s.target_id WHERE t.object_id = o.id)
       OR o.n_targets <> (SELECT count(*) FROM targets t WHERE t.object_id = o.id)
       OR NOT (o.gratings <@ COALESCE((SELECT array_agg(DISTINCT s.grating) FROM spectra s JOIN targets t ON t.target_id = s.target_id WHERE t.object_id = o.id), '{}'::text[]))$q$);
  IF got <> 0 THEN RAISE EXCEPTION 'READER 4: % live object(s) whose aggregates do not describe their visible members', got; END IF;
  -- the manifest follows the frozen spectrum, not the live program flag: a
  -- NIRSpec member is visible exactly when its dr_spectra row is, a field
  -- product always, a program-scoped row without a spectrum never
  SELECT count(*) INTO want FROM dr_manifest m WHERE m.tag = tag_pub
     AND ((m.spectrum_id IS NOT NULL AND EXISTS (SELECT 1 FROM dr_spectra s WHERE s.tag = m.tag AND s.spectrum_id = m.spectrum_id
                                                   AND s.is_public AND s.deploy_status = 'published'))
          OR (m.spectrum_id IS NULL AND m.program_slug IS NULL));
  got := pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM dr_manifest WHERE tag = %L$q$, tag_pub));
  IF got <> want OR want = 0 THEN RAISE EXCEPTION 'READER 4 dr_manifest: reader % vs frozen visible %', got, want; END IF;
  -- hide one frozen spectrum (as a freeze of a then-private program would): its manifest rows go with it,
  -- although its program is public live; the manifest never names a spectrum the reader cannot query
  UPDATE dr_spectra SET is_public = false WHERE tag = tag_pub AND spectrum_id = (SELECT spectrum_id FROM dr_spectra WHERE tag = tag_pub AND is_public ORDER BY spectrum_id LIMIT 1);
  got := pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM dr_manifest m WHERE m.tag = %L AND m.spectrum_id IS NOT NULL
                                        AND NOT EXISTS (SELECT 1 FROM dr_spectra s WHERE s.tag = m.tag AND s.spectrum_id = m.spectrum_id)$q$, tag_pub));
  IF got <> 0 THEN RAISE EXCEPTION 'READER 4 dr_manifest: % row(s) name a spectrum the reader cannot see', got; END IF;
  got := pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM dr_manifest WHERE tag = %L$q$, tag_pub));
  IF got >= want THEN RAISE EXCEPTION 'READER 4 dr_manifest: hiding a frozen spectrum hid no manifest row (% vs %)', got, want; END IF;
  -- dr_filter_options (arrays over every frozen member) is not the reader's
  IF pg_temp.zzz_rr_count('SELECT count(*) FROM dr_filter_options') <> -1 THEN
    RAISE EXCEPTION 'READER 4: dr_filter_options is readable';
  END IF;
  -- no frozen aggregate names a private program
  got := pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM dr_objects o WHERE o.tag = %L AND EXISTS (SELECT 1 FROM unnest(o.programs || o.evidence_programs) p WHERE p NOT IN (SELECT slug FROM programs))$q$, tag_pub));
  IF got <> 0 THEN RAISE EXCEPTION 'READER 4: % frozen object(s) name a program the reader cannot see', got; END IF;
  SELECT count(*) INTO want FROM dr_spectra WHERE tag = tag_pub AND is_public AND deploy_status = 'published';
  got := pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM dr_spectra WHERE tag = %L$q$, tag_pub));
  IF got <> want OR want = 0 THEN RAISE EXCEPTION 'READER 4 dr_spectra: reader % vs frozen public %', got, want; END IF;
  SELECT count(*) INTO want FROM dr_lines l WHERE l.tag = tag_pub
     AND EXISTS (SELECT 1 FROM dr_spectra s WHERE s.tag = l.tag AND s.id = l.spectrum_id AND s.is_public AND s.deploy_status = 'published');
  got := pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM dr_lines WHERE tag = %L$q$, tag_pub));
  IF got <> want THEN RAISE EXCEPTION 'READER 4 dr_lines: reader % vs frozen public %', got, want; END IF;
  SELECT count(*) INTO want FROM dr_photometry p WHERE p.tag = tag_pub
     AND EXISTS (SELECT 1 FROM dr_catalog_matches m JOIN dr_objects o ON o.tag = m.tag AND o.id = m.object_id
                 WHERE m.tag = p.tag AND m.id = p.match_id AND o.is_public AND o.is_active AND o.has_published_spectrum);
  got := pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM dr_photometry WHERE tag = %L$q$, tag_pub));
  IF got <> want THEN RAISE EXCEPTION 'READER 4 dr_photometry: reader % vs frozen public %', got, want; END IF;
  -- a private frozen row never shows
  IF pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM dr_spectra WHERE tag = %L AND NOT is_public$q$, tag_pub)) <> 0
     OR pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM dr_objects WHERE tag = %L AND NOT is_public$q$, tag_pub)) <> 0 THEN
    RAISE EXCEPTION 'READER 4: a private frozen row is visible';
  END IF;
  -- unpublish the release: every twin goes dark for the reader
  UPDATE dr_releases SET state = 'withdrawn' WHERE tag = tag_pub;
  FOREACH t IN ARRAY twins LOOP
    got := pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM %I WHERE tag = %L$q$, t, tag_pub));
    IF got <> 0 THEN RAISE EXCEPTION 'READER 4 %: % row(s) visible of a withdrawn release', t, got; END IF;
  END LOOP;
  IF pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM dr_releases WHERE tag = %L$q$, tag_pub)) <> 0 THEN
    RAISE EXCEPTION 'READER 4: a withdrawn release is listed';
  END IF;
  UPDATE dr_releases SET state = 'published' WHERE tag = tag_pub;

  -- the field release: its published mosaic rows, its field row and its
  -- members (field products carry no program), and nothing once withdrawn
  SELECT count(*) INTO want FROM dr_nircam_images WHERE tag = tag_field AND deploy_status = 'published';
  got := pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM dr_nircam_images WHERE tag = %L$q$, tag_field));
  IF got <> want OR want = 0 THEN RAISE EXCEPTION 'READER 4 dr_nircam_images: reader % vs frozen published %', got, want; END IF;
  IF pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM dr_fields WHERE tag = %L$q$, tag_field)) <> 1 THEN
    RAISE EXCEPTION 'READER 4 dr_fields: the field release should show its one field row';
  END IF;
  SELECT count(*) INTO want FROM dr_manifest WHERE tag = tag_field;
  got := pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM dr_manifest WHERE tag = %L$q$, tag_field));
  IF got <> want OR want = 0 THEN RAISE EXCEPTION 'READER 4 dr_manifest (field): reader % vs frozen %', got, want; END IF;
  UPDATE dr_releases SET state = 'withdrawn' WHERE tag = tag_field;
  FOREACH t IN ARRAY ARRAY['dr_nircam_images', 'dr_fields', 'dr_manifest', 'dr_releases'] LOOP
    got := pg_temp.zzz_rr_count(format($q$SELECT count(*) FROM %I WHERE tag = %L$q$, t, tag_field));
    IF got <> 0 THEN RAISE EXCEPTION 'READER 4 %: % row(s) visible of the withdrawn field release', t, got; END IF;
  END LOOP;
  UPDATE dr_releases SET state = 'published' WHERE tag = tag_field;
  RAISE NOTICE 'OK 4: % reads as frozen for the reader (manifest through the frozen spectrum, filter options withheld); withdrawn = invisible on all % twins', tag_pub, array_length(twins, 1);
END $$;

-- ============================================================================
-- 4b. anon (a signed-out visitor of the release pages): the release row, its
--     docs, its mosaic index and the manifest rows no program owns, of a
--     published or retired release; the frozen catalog tables stay closed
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
  SELECT tag INTO tag_field FROM dr_releases WHERE state = 'published' AND scope = 'nircam' ORDER BY tag LIMIT 1;
  INSERT INTO dr_docs (tag, slug, title, markdown, position) VALUES (tag_pub, 'zzz-anon', 'zzz', 'zzz', 99);
  -- exactly the readable releases are listed
  SELECT count(*) INTO want FROM dr_releases WHERE state IN ('published', 'retired');
  got := pg_temp.zzz_anon_count('SELECT count(*) FROM public.dr_releases');
  IF got <> want THEN RAISE EXCEPTION 'ANON dr_releases: anon % vs readable %', got, want; END IF;
  SELECT count(*) INTO want FROM dr_docs WHERE tag = tag_pub;
  got := pg_temp.zzz_anon_count(format($q$SELECT count(*) FROM public.dr_docs WHERE tag = %L$q$, tag_pub));
  IF got <> want THEN RAISE EXCEPTION 'ANON dr_docs: anon % vs %', got, want; END IF;
  SELECT count(*) INTO want FROM dr_nircam_images WHERE tag = tag_field AND deploy_status = 'published';
  got := pg_temp.zzz_anon_count(format($q$SELECT count(*) FROM public.dr_nircam_images WHERE tag = %L$q$, tag_field));
  IF got <> want OR want = 0 THEN RAISE EXCEPTION 'ANON dr_nircam_images: anon % vs frozen published %', got, want; END IF;
  -- the manifest: rows no program owns, never a spectrum's
  FOREACH t IN ARRAY ARRAY[tag_pub, tag_field] LOOP
    SELECT count(*) INTO want FROM dr_manifest WHERE tag = t AND spectrum_id IS NULL AND program_slug IS NULL;
    got := pg_temp.zzz_anon_count(format($q$SELECT count(*) FROM public.dr_manifest WHERE tag = %L$q$, t));
    IF got <> want THEN RAISE EXCEPTION 'ANON dr_manifest %: anon % vs program-less %', t, got, want; END IF;
  END LOOP;
  IF NOT EXISTS (SELECT 1 FROM dr_manifest WHERE tag = tag_pub AND spectrum_id IS NOT NULL) THEN
    RAISE EXCEPTION 'ANON: the seed release should freeze spectra';
  END IF;
  -- the frozen catalog, the options and the export ledger are not anon's
  FOREACH t IN ARRAY ARRAY['dr_objects','dr_targets','dr_spectra','dr_line_fits','dr_lines','dr_catalog_matches',
                           'dr_photometry','dr_fields','dr_filter_options','dr_exports'] LOOP
    IF pg_temp.zzz_anon_count(format('SELECT count(*) FROM public.%I', t)) <> -1 THEN
      RAISE EXCEPTION 'ANON %: readable', t;
    END IF;
  END LOOP;
  -- a release readers cannot see is invisible to anon
  UPDATE dr_releases SET state = 'withdrawn' WHERE tag IN (tag_pub, tag_field);
  FOREACH t IN ARRAY ARRAY['dr_releases', 'dr_docs', 'dr_nircam_images', 'dr_manifest'] LOOP
    got := pg_temp.zzz_anon_count(format($q$SELECT count(*) FROM public.%I WHERE tag IN (%L, %L)$q$, t, tag_pub, tag_field));
    IF got <> 0 THEN RAISE EXCEPTION 'ANON %: % row(s) visible of a withdrawn release', t, got; END IF;
  END LOOP;
  UPDATE dr_releases SET state = 'published' WHERE tag IN (tag_pub, tag_field);
  DELETE FROM dr_docs WHERE tag = tag_pub AND slug = 'zzz-anon';
  RAISE NOTICE 'OK 4b: anon reads the release pages'' rows of % and %, and no frozen catalog table', tag_pub, tag_field;
END $$;

-- ============================================================================
-- 5. writes refused, functions denied, the Figure 5 query runs
-- ============================================================================
DO $$
DECLARE n int; ok boolean;
BEGIN
  SET LOCAL ROLE campfire_reader;
  BEGIN
    INSERT INTO programs (slug, program_name, is_public) VALUES ('zzz_rr_write', 'x', true);
    RAISE EXCEPTION 'READER 5: the reader could INSERT';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  BEGIN
    UPDATE public.objects SET field = 'zzz_rr_other' WHERE object_id = 'ZZZ-RR-PUB';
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
    AND EXISTS (SELECT 1 FROM lines l WHERE l.object_id = o.id AND l.line = 'CIII1908' AND l.snr >= 5)
    AND EXISTS (SELECT 1 FROM lines l WHERE l.object_id = o.id AND l.line = 'OIII5007' AND l.snr >= 3);
  RESET ROLE;
  RAISE NOTICE 'OK 5: writes refused, functions and internal tables denied, the Figure 5 query ran (% object(s) on the seed)', n;
END $$;

ROLLBACK;

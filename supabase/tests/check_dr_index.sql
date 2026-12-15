-- =============================================================================
-- The database index of a release (dr_index_begin / load / seal / drop), on a
-- release of its own (DR-zzz-ix -> schema rel_dr_zzz_ix).
-- =============================================================================
--   1. admin only; a spectroscopy release with a bundle only; the declaration
--      is validated (table and column names, types, keys);
--   2. begin creates the schema and typed tables with their comments (every
--      model type at its release SQL type: timestamps, typed lists), and the
--      schema's model_tables / model_columns with the columns of
--      catalog.model_tables / catalog.model_columns, filled from the
--      declaration; load inserts rows (lists as arrays, missing as NULL, NaN
--      kept); a load that stopped halfway is started over by a second begin;
--   3. seal refuses a row count that differs from the file's, then adds the
--      keys and the join indexes, hands the schema to campfire_release_owner
--      and grants SELECT to anon, authenticated, service_role and
--      campfire_reader, who can read and not write;
--   4. a sealed table rejects INSERT, UPDATE, DELETE and TRUNCATE from every
--      role, the functions' owner included (model_tables and model_columns
--      too); load and begin are refused;
--   5. public.releases lists the readable releases with the sealed schema;
--      dr_index_schemas is admin-only;
--   6. drop removes the schema and its registry row, and the index rebuilds;
--      a purge drops the index with the release.
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_dr_index.sql
\set ON_ERROR_STOP on
BEGIN;

INSERT INTO dr_releases (tag, state, scope, field, components, version_label, published_at, bundle)
VALUES ('DR-zzz-ix', 'published', 'nirspec', NULL, '["nirspec"]', 'v9.9', now(), '{"storage_key": "dr/DR-zzz-ix/bundle/x/b.tar.gz"}'),
       ('DR-zzz-ix-nb', 'published', 'nirspec', NULL, '["nirspec"]', 'v9.8', now(), NULL),
       ('zzz-ixf-v1', 'published', 'imaging', 'zzz_ixf', '["nircam/zzz_ixf"]', 'v1', now(), '{"storage_key": "dr/zzz-ixf-v1/bundle/x/b.tar.gz"}');

CREATE FUNCTION pg_temp.zzz_as(p_role text, p_uid uuid, p_sql text) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE v text;
BEGIN
  PERFORM set_config('request.jwt.claims', json_build_object('sub', p_uid, 'role', p_role)::text, true);
  EXECUTE format('SET LOCAL ROLE %I', p_role);
  EXECUTE p_sql INTO v;
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  RETURN v;
EXCEPTION WHEN OTHERS THEN
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  RETURN 'ERR: ' || SQLERRM;
END $$;

CREATE FUNCTION pg_temp.zzz_try(p_sql text) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE v text;
BEGIN
  EXECUTE p_sql INTO v;
  RETURN coalesce(v, 'ok');
EXCEPTION WHEN OTHERS THEN
  RETURN 'ERR: ' || SQLERRM;
END $$;

-- two tables: objects (key object_id, a list, a float, a bool, a timestamp,
-- typed lists; described for model_tables / model_columns, a wide column as
-- its template) and spectra (no description: an older bundle's declaration)
CREATE FUNCTION pg_temp.zzz_tables() RETURNS jsonb
LANGUAGE sql AS $$
  SELECT '[
    {"name": "objects", "description": "One row per object.", "key": ["object_id"], "rows": 2, "sha256": "sha256:aa",
     "columns": [{"name": "object_id", "type": "int64", "description": "The key."},
                 {"name": "object_name", "type": "string"},
                 {"name": "programs", "type": "list", "description": "Programs."},
                 {"name": "redshift", "type": "float64", "unit": "", "description": "Redshift."},
                 {"name": "f444w_flux", "type": "float64", "unit": "nJy", "description": "Flux."},
                 {"name": "inspected", "type": "bool"},
                 {"name": "last_inspected_at", "type": "timestamp"},
                 {"name": "reviewed_spectrum_ids", "type": "list<int64>"},
                 {"name": "pz", "type": "list<float64>"},
                 {"name": "names", "type": "list<string>"}],
     "data_models": ["spectroscopy/1"], "surfaces": ["catalog", "release"],
     "model_columns": [{"name": "object_id", "type": "int64", "unit": null, "description": "The key.", "surfaces": ["catalog", "release"]},
                       {"name": "redshift_quality", "type": "int64", "unit": null, "description": "Grade.",
                        "value_labels": {"4": "secure"}, "bit_labels": null},
                       {"name": "<band>_flux", "type": "float64", "unit": "nJy", "description": "Flux.", "surfaces": ["release"]}]},
    {"name": "spectra", "key": ["spectrum_id"], "rows": 3,
     "columns": [{"name": "spectrum_id", "type": "int64"}, {"name": "object_id", "type": "int64"},
                 {"name": "grating", "type": "string"}]}
  ]'::jsonb
$$;
GRANT EXECUTE ON FUNCTION pg_temp.zzz_tables() TO authenticated;

DO $$
DECLARE
  got text; usr uuid; n int;
  begin_sql constant text := $q$SELECT dr_index_begin('DR-zzz-ix', 'release', 'spectroscopy/1', pg_temp.zzz_tables(), '{"bundle_sha256": "sha256:bb"}')$q$;
BEGIN
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  SELECT user_id INTO usr FROM user_profiles WHERE NOT COALESCE(is_admin, false) ORDER BY user_id LIMIT 1;
  IF usr IS NULL THEN RAISE EXCEPTION 'the seed should carry a non-admin user'; END IF;

  -- 1. who and what
  got := pg_temp.zzz_as('authenticated', usr, begin_sql);
  IF got NOT LIKE 'ERR: Access denied%' THEN RAISE EXCEPTION 'a non-admin began an index: %', got; END IF;
  got := pg_temp.zzz_as('authenticated', usr, $q$SELECT dr_index_drop('DR-zzz-ix', 'release')::text$q$);
  IF got NOT LIKE 'ERR: Access denied%' THEN RAISE EXCEPTION 'a non-admin dropped an index: %', got; END IF;
  IF has_function_privilege('anon', 'public.dr_index_begin(text, text, text, jsonb, jsonb)', 'EXECUTE')
     OR has_function_privilege('anon', 'public.dr_index_load(text, text, text, jsonb)', 'EXECUTE')
     OR has_function_privilege('anon', 'public.dr_index_seal(text, text)', 'EXECUTE')
     OR has_function_privilege('anon', 'public.dr_index_drop(text, text)', 'EXECUTE')
     OR has_function_privilege('authenticated', 'public.dr_index_drop_internal(text, text)', 'EXECUTE') THEN
    RAISE EXCEPTION 'anon can execute an index function, or authenticated the internal drop';
  END IF;
  got := pg_temp.zzz_try($q$SELECT dr_index_begin('zzz-ixf-v1', 'release', 'imaging-field/1', pg_temp.zzz_tables())$q$);
  IF got NOT LIKE 'ERR:%imaging release%' THEN RAISE EXCEPTION 'an imaging release got an index: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_index_begin('DR-zzz-ix-nb', 'release', 'spectroscopy/1', pg_temp.zzz_tables())$q$);
  IF got NOT LIKE 'ERR:%no bundle%' THEN RAISE EXCEPTION 'a release without a bundle got an index: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_index_begin('DR-zzz-ix', 'snapshot', 'spectroscopy/1', pg_temp.zzz_tables())$q$);
  IF got NOT LIKE 'ERR:%unknown index kind%' THEN RAISE EXCEPTION 'kind snapshot accepted: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_index_begin('DR-zzz-ix', 'release', 'Spectroscopy', pg_temp.zzz_tables())$q$);
  IF got NOT LIKE 'ERR:%data model%' THEN RAISE EXCEPTION 'a bad data model accepted: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_index_begin('DR-zzz-ix', 'release', 'spectroscopy/1', '[{"name": "pg_class; drop", "columns": [{"name": "a", "type": "int64"}]}]')$q$);
  IF got NOT LIKE 'ERR:%table name%' THEN RAISE EXCEPTION 'a bad table name accepted: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_index_begin('DR-zzz-ix', 'release', 'spectroscopy/1', '[{"name": "t", "columns": [{"name": "a", "type": "int64"}, {"name": "a", "type": "int64"}]}]')$q$);
  IF got NOT LIKE 'ERR:%column name%' THEN RAISE EXCEPTION 'a repeated column accepted: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_index_begin('DR-zzz-ix', 'release', 'spectroscopy/1', '[{"name": "t", "columns": [{"name": "a", "type": "uuid"}]}]')$q$);
  IF got NOT LIKE 'ERR:%unknown type%' THEN RAISE EXCEPTION 'an unknown type accepted: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_index_begin('DR-zzz-ix', 'release', 'spectroscopy/1', '[{"name": "t", "key": ["b"], "columns": [{"name": "a", "type": "int64"}]}]')$q$);
  IF got NOT LIKE 'ERR:%key column%' THEN RAISE EXCEPTION 'a key outside the columns accepted: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_index_begin('DR-zzz-ix', 'release', 'spectroscopy/1', '[{"name": "model_columns", "columns": [{"name": "a", "type": "int64"}]}]')$q$);
  IF got NOT LIKE 'ERR:%own description of its tables%' THEN RAISE EXCEPTION 'a table named model_columns accepted: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_index_begin('DR-zzz-ix', 'release', 'spectroscopy/1', '[{"name": "t", "model_columns": {"a": 1}, "columns": [{"name": "a", "type": "int64"}]}]')$q$);
  IF got NOT LIKE 'ERR:%must be arrays%' THEN RAISE EXCEPTION 'model_columns that is not an array accepted: %', got; END IF;
  IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'rel_dr_zzz_ix') OR EXISTS (SELECT 1 FROM dr_index_schemas WHERE tag LIKE '%zzz-ix%') THEN
    RAISE EXCEPTION 'a refused begin left a schema or a registry row';
  END IF;
  RAISE NOTICE 'OK 1: admin only; spectroscopy releases with a bundle; the declaration is validated';

  -- 2. begin, load, start over
  got := pg_temp.zzz_try(begin_sql);
  IF got <> 'rel_dr_zzz_ix' THEN RAISE EXCEPTION 'begin: %', got; END IF;
  IF (SELECT string_agg(a.attname || ':' || format_type(a.atttypid, a.atttypmod), ',' ORDER BY a.attnum)
      FROM pg_attribute a WHERE a.attrelid = 'rel_dr_zzz_ix.objects'::regclass AND a.attnum > 0)
     <> 'object_id:bigint,object_name:text,programs:text[],redshift:double precision,f444w_flux:double precision,inspected:boolean,'
        'last_inspected_at:timestamp with time zone,reviewed_spectrum_ids:bigint[],pz:double precision[],names:text[]' THEN
    RAISE EXCEPTION 'objects has the wrong columns';
  END IF;
  -- the schema describes its tables with the columns of catalog.model_tables / model_columns
  FOREACH got IN ARRAY ARRAY['model_tables', 'model_columns'] LOOP
    IF (SELECT string_agg(column_name || ':' || data_type, ',' ORDER BY ordinal_position) FROM information_schema.columns
        WHERE table_schema = 'rel_dr_zzz_ix' AND table_name = got)
       IS DISTINCT FROM (SELECT string_agg(column_name || ':' || data_type, ',' ORDER BY ordinal_position) FROM information_schema.columns
                         WHERE table_schema = 'catalog' AND table_name = got) THEN
      RAISE EXCEPTION 'rel_dr_zzz_ix.% does not have the columns of catalog.%', got, got;
    END IF;
  END LOOP;
  IF (SELECT array_agg(table_name || ':' || position || ':' || array_to_string(data_models, '+') || ':' || array_to_string(key, '+')
                       || ':' || array_to_string(surfaces, '+') || ':' || coalesce(description, '-') ORDER BY position)
      FROM rel_dr_zzz_ix.model_tables)
     <> ARRAY['objects:1:spectroscopy/1:object_id:catalog+release:One row per object.',
              'spectra:2:spectroscopy/1:spectrum_id:release:-'] THEN
    RAISE EXCEPTION 'model_tables is not the declaration: %', (SELECT array_agg(to_jsonb(m)) FROM rel_dr_zzz_ix.model_tables m);
  END IF;
  IF (SELECT array_agg(column_name || ':' || position || ':' || type || ':' || coalesce(unit, '-') || ':' || is_key || ':'
                       || array_to_string(surfaces, '+') || ':' || coalesce(value_labels::text, '-') ORDER BY position)
      FROM rel_dr_zzz_ix.model_columns WHERE table_name = 'objects')
     <> ARRAY['object_id:1:int64:-:true:catalog+release:-', 'redshift_quality:2:int64:-:false:catalog+release:{"4": "secure"}',
              '<band>_flux:3:float64:nJy:false:release:-']
     OR (SELECT count(*) FROM rel_dr_zzz_ix.model_columns WHERE table_name = 'spectra') <> 3
     OR NOT EXISTS (SELECT 1 FROM rel_dr_zzz_ix.model_columns WHERE table_name = 'spectra' AND column_name = 'spectrum_id' AND is_key) THEN
    RAISE EXCEPTION 'model_columns is not the declaration: %', (SELECT array_agg(to_jsonb(m)) FROM rel_dr_zzz_ix.model_columns m);
  END IF;
  IF obj_description('rel_dr_zzz_ix.objects'::regclass) <> 'One row per object.'
     OR col_description('rel_dr_zzz_ix.objects'::regclass, 5) <> 'Flux. [nJy]'
     OR col_description('rel_dr_zzz_ix.objects'::regclass, 4) <> 'Redshift.' THEN
    RAISE EXCEPTION 'the comments are not the declaration''s';
  END IF;
  IF has_table_privilege('anon', 'rel_dr_zzz_ix.objects', 'SELECT') OR has_schema_privilege('campfire_reader', 'rel_dr_zzz_ix', 'USAGE') THEN
    RAISE EXCEPTION 'an index being loaded is readable';
  END IF;
  got := pg_temp.zzz_try($q$SELECT dr_index_load('DR-zzz-ix', 'release', 'pg_class', '[]')::text$q$);
  IF got NOT LIKE 'ERR:%no table%' THEN RAISE EXCEPTION 'a load into an undeclared table: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_index_load('DR-zzz-ix', 'release', 'objects', '[{"object_id": 1, "object_name": "A"}]')::text$q$);
  IF got <> '1' THEN RAISE EXCEPTION 'load: %', got; END IF;
  got := pg_temp.zzz_try(begin_sql);       -- a load that stopped halfway: start over
  SELECT count(*) INTO n FROM rel_dr_zzz_ix.objects;
  IF got <> 'rel_dr_zzz_ix' OR n <> 0 THEN RAISE EXCEPTION 'a second begin should start the load over: % (% rows)', got, n; END IF;
  PERFORM dr_index_load('DR-zzz-ix', 'release', 'objects', '[
    {"object_id": 1, "object_name": "A", "programs": ["glass", "ceers"], "redshift": 7.5, "f444w_flux": "NaN", "inspected": true,
     "last_inspected_at": "2026-04-20T15:44:03.077+00:00", "reviewed_spectrum_ids": [12, 13], "pz": [0.5, "NaN"], "names": ["a"]},
    {"object_id": 2, "object_name": "B", "programs": null, "redshift": null, "inspected": false}]');
  PERFORM dr_index_load('DR-zzz-ix', 'release', 'spectra', '[{"spectrum_id": 10, "object_id": 1, "grating": "PRISM"}, {"spectrum_id": 11, "object_id": 1}]');
  IF NOT EXISTS (SELECT 1 FROM rel_dr_zzz_ix.objects WHERE object_id = 1 AND programs = '{glass,ceers}' AND f444w_flux = 'NaN' AND inspected)
     OR NOT EXISTS (SELECT 1 FROM rel_dr_zzz_ix.objects WHERE object_id = 2 AND programs IS NULL AND redshift IS NULL AND f444w_flux IS NULL)
     OR NOT EXISTS (SELECT 1 FROM rel_dr_zzz_ix.objects WHERE object_id = 1 AND last_inspected_at = '2026-04-20 15:44:03.077+00'
                    AND reviewed_spectrum_ids = '{12,13}' AND pz[1] = 0.5 AND pz[2] = 'NaN' AND names = '{a}') THEN
    RAISE EXCEPTION 'the loaded values are wrong';
  END IF;
  RAISE NOTICE 'OK 2: begin creates typed, commented tables; load inserts; a second begin starts over';

  -- 3. seal
  got := pg_temp.zzz_try($q$SELECT dr_index_seal('DR-zzz-ix', 'release')::text$q$);
  IF got NOT LIKE 'ERR:%holds 2 rows; its file declares 3%' THEN RAISE EXCEPTION 'a short table sealed: %', got; END IF;
  PERFORM dr_index_load('DR-zzz-ix', 'release', 'spectra', '[{"spectrum_id": 12, "object_id": 2}]');
  got := pg_temp.zzz_try($q$SELECT dr_index_seal('DR-zzz-ix', 'release')::text$q$);
  IF (got::jsonb)->'rows' <> '{"objects": 2, "spectra": 3}'::jsonb OR (got::jsonb)->>'schema' <> 'rel_dr_zzz_ix' THEN
    RAISE EXCEPTION 'seal: %', got;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_index x WHERE x.indrelid = 'rel_dr_zzz_ix.objects'::regclass AND x.indisprimary)
     OR NOT EXISTS (SELECT 1 FROM pg_indexes WHERE schemaname = 'rel_dr_zzz_ix' AND tablename = 'spectra' AND indexdef LIKE '%(object_id)') THEN
    RAISE EXCEPTION 'the keys or the join index are missing';
  END IF;
  IF (SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = 'rel_dr_zzz_ix') <> 'campfire_release_owner'
     OR EXISTS (SELECT 1 FROM pg_tables WHERE schemaname = 'rel_dr_zzz_ix' AND tableowner <> 'campfire_release_owner') THEN
    RAISE EXCEPTION 'the sealed schema is not owned by campfire_release_owner';
  END IF;
  IF (SELECT rolcanlogin FROM pg_roles WHERE rolname = 'campfire_release_owner') THEN
    RAISE EXCEPTION 'campfire_release_owner can log in';
  END IF;
  FOREACH got IN ARRAY ARRAY['anon', 'authenticated', 'service_role', 'campfire_reader'] LOOP
    IF pg_temp.zzz_as(got, NULL, 'SELECT count(*)::text FROM rel_dr_zzz_ix.objects o JOIN rel_dr_zzz_ix.spectra s USING (object_id)') <> '3' THEN
      RAISE EXCEPTION '% cannot read the sealed index', got;
    END IF;
    IF pg_temp.zzz_as(got, NULL, 'UPDATE rel_dr_zzz_ix.objects SET redshift = 1 RETURNING ''wrote''') NOT LIKE 'ERR:%'
       OR pg_temp.zzz_as(got, NULL, 'CREATE TABLE rel_dr_zzz_ix.x (a int)') NOT LIKE 'ERR:%' THEN
      RAISE EXCEPTION '% can write to the sealed index', got;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.role_table_grants g
               WHERE g.table_schema = 'rel_dr_zzz_ix' AND g.grantee = got AND g.privilege_type <> 'SELECT') THEN
      RAISE EXCEPTION '% holds more than SELECT on the sealed index', got;
    END IF;
  END LOOP;
  RAISE NOTICE 'OK 3: seal checks the counts, adds keys and join indexes, hands the schema to a no-login owner, grants SELECT alone';

  -- 4. sealed: no writes from anyone, no more loads
  FOREACH got IN ARRAY ARRAY['INSERT INTO rel_dr_zzz_ix.spectra (spectrum_id) VALUES (99)',
                             'UPDATE rel_dr_zzz_ix.objects SET redshift = 1', 'DELETE FROM rel_dr_zzz_ix.objects',
                             'TRUNCATE rel_dr_zzz_ix.spectra', 'DELETE FROM rel_dr_zzz_ix.model_tables',
                             'UPDATE rel_dr_zzz_ix.model_columns SET unit = NULL', 'TRUNCATE rel_dr_zzz_ix.model_columns'] LOOP
    IF pg_temp.zzz_try(got) NOT LIKE 'ERR:%sealed data release%' THEN RAISE EXCEPTION 'a sealed table took: %', got; END IF;
  END LOOP;
  got := pg_temp.zzz_try($q$SELECT dr_index_load('DR-zzz-ix', 'release', 'spectra', '[{"spectrum_id": 13}]')::text$q$);
  IF got NOT LIKE 'ERR:%takes no more rows%' THEN RAISE EXCEPTION 'a sealed index took a load: %', got; END IF;
  got := pg_temp.zzz_try(begin_sql);
  IF got NOT LIKE 'ERR:%already has a sealed index%' THEN RAISE EXCEPTION 'a sealed index was begun again: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_index_seal('DR-zzz-ix', 'release')::text$q$);
  IF got NOT LIKE 'ERR:%already sealed%' THEN RAISE EXCEPTION 'a sealed index sealed twice: %', got; END IF;
  RAISE NOTICE 'OK 4: a sealed table rejects every write; load, begin and seal are refused';

  -- 5. the registry
  FOREACH got IN ARRAY ARRAY['anon', 'authenticated', 'campfire_reader'] LOOP
    IF pg_temp.zzz_as(got, usr, $q$SELECT schema_name || ' ' || data_model || ' ' || collection || ' ' || version FROM public.releases WHERE tag = 'DR-zzz-ix'$q$)
       <> 'rel_dr_zzz_ix spectroscopy/1 spectroscopy v9.9' THEN
      RAISE EXCEPTION '% does not find the schema in public.releases', got;
    END IF;
  END LOOP;
  IF pg_temp.zzz_as('anon', NULL, $q$SELECT collection || ' ' || field || coalesce(schema_name, ' (no schema)') FROM public.releases WHERE tag = 'zzz-ixf-v1'$q$)
     <> 'imaging zzz_ixf (no schema)' THEN
    RAISE EXCEPTION 'the imaging release is not listed without a schema';
  END IF;
  UPDATE dr_releases SET state = 'withdrawn' WHERE tag = 'DR-zzz-ix';
  IF pg_temp.zzz_as('anon', NULL, $q$SELECT count(*)::text FROM public.releases WHERE tag = 'DR-zzz-ix'$q$) <> '0' THEN
    RAISE EXCEPTION 'a withdrawn release is listed';
  END IF;
  -- the schema itself follows the release: closed to the public roles (the
  -- public SQL login reads it directly) while the release is not readable
  PERFORM dr_index_reader_grants('DR-zzz-ix');
  FOREACH got IN ARRAY ARRAY['anon', 'authenticated', 'campfire_reader'] LOOP
    IF pg_temp.zzz_as(got, NULL, 'SELECT count(*)::text FROM rel_dr_zzz_ix.objects') NOT LIKE 'ERR:%' THEN
      RAISE EXCEPTION '% reads the index of a withdrawn release', got;
    END IF;
  END LOOP;
  IF pg_temp.zzz_as('service_role', NULL, 'SELECT count(*)::text FROM rel_dr_zzz_ix.objects') <> '2' THEN
    RAISE EXCEPTION 'the service role lost the index of a withdrawn release';
  END IF;
  UPDATE dr_releases SET state = 'published' WHERE tag = 'DR-zzz-ix';
  PERFORM dr_index_reader_grants('DR-zzz-ix');
  FOREACH got IN ARRAY ARRAY['anon', 'authenticated', 'campfire_reader'] LOOP
    IF pg_temp.zzz_as(got, NULL, 'SELECT count(*)::text FROM rel_dr_zzz_ix.objects') <> '2' THEN
      RAISE EXCEPTION '% cannot read the index of a published release again', got;
    END IF;
  END LOOP;
  -- publish and withdraw move the grants; the sealer takes a release index only
  IF pg_get_functiondef('public.dr_publish(text,text,text,boolean)'::regprocedure) NOT LIKE '%dr_index_reader_grants(p_tag)%'
     OR pg_get_functiondef('public.dr_withdraw(text,text,text,text)'::regprocedure) NOT LIKE '%dr_index_reader_grants(p_tag)%'
     OR pg_get_functiondef('public.dr_index_seal(text,text)'::regprocedure) NOT LIKE '%dr_index_reader_grants(p_tag)%' THEN
    RAISE EXCEPTION 'publish, withdraw or seal no longer sets who reads the index schema';
  END IF;
  got := pg_temp.zzz_try($q$SELECT dr_index_seal('DR-zzz-ix', 'snapshot')::text$q$);
  IF got NOT LIKE 'ERR:%seals a release index%' THEN RAISE EXCEPTION 'the release sealer took a snapshot: %', got; END IF;
  IF pg_temp.zzz_as('anon', NULL, 'SELECT count(*)::text FROM dr_index_schemas') NOT LIKE 'ERR:%'
     OR pg_temp.zzz_as('campfire_reader', NULL, 'SELECT count(*)::text FROM dr_index_schemas') NOT LIKE 'ERR:%'
     OR pg_temp.zzz_as('authenticated', usr, 'SELECT count(*)::text FROM dr_index_schemas') <> '0' THEN
    RAISE EXCEPTION 'dr_index_schemas is readable by a non-admin';
  END IF;
  RAISE NOTICE 'OK 5: public.releases lists readable releases with their schema; the schema is closed to the public roles while its release is not readable; dr_index_schemas is admin-only';

  -- 6. drop and rebuild; a purge drops the index
  got := pg_temp.zzz_try($q$SELECT dr_index_drop('DR-zzz-ix', 'release')::text$q$);
  IF got <> '{rel_dr_zzz_ix}' OR EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'rel_dr_zzz_ix')
     OR EXISTS (SELECT 1 FROM dr_index_schemas WHERE tag = 'DR-zzz-ix') THEN
    RAISE EXCEPTION 'drop left the schema or its registry row: %', got;
  END IF;
  IF pg_temp.zzz_as('anon', NULL, $q$SELECT coalesce(schema_name, '(none)') FROM public.releases WHERE tag = 'DR-zzz-ix'$q$) <> '(none)' THEN
    RAISE EXCEPTION 'public.releases still names a dropped schema';
  END IF;
  got := pg_temp.zzz_try(begin_sql);
  IF got <> 'rel_dr_zzz_ix' THEN RAISE EXCEPTION 'the index does not rebuild after a drop: %', got; END IF;
  IF pg_get_functiondef('public.dr_purge_release(text)'::regprocedure) NOT LIKE '%dr_index_drop_internal(p_tag)%' THEN
    RAISE EXCEPTION 'dr_purge_release no longer drops the release''s index';
  END IF;
  RAISE NOTICE 'OK 6: drop removes the schema and its row; the index rebuilds; a purge drops it';
END $$;

ROLLBACK;

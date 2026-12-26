-- =============================================================================
-- The catalog contract: schema catalog is exactly the data model
-- =============================================================================
-- supabase/schemas/catalog.sql is generated from model/model.json
-- (scripts/sync_model.py; --check compares the file and, with --db, the
-- database's catalog.model_* views with the model file). This guard holds the
-- database to the model's own description of itself:
--   1. schema catalog holds one view per model table on the catalog surface,
--      plus model_tables, model_columns and model_version: no table, no other
--      view, no function, no sequence;
--   2. each view's columns, in order, are its catalog-surface rows of
--      catalog.model_columns, and each column's SQL type is one its model type
--      allows (the "live_sql" of model.json "types");
--   3. each view and column carries its model description as its comment
--      (a column with a unit: '<description> [<unit>]', as a release schema has it);
--   4. each view is owned by postgres, has security_barrier and is not
--      security_invoker; the data views are granted to campfire_reader and
--      service_role only, the model views to every API role too;
--   5. each view's key is unique on the seed (a join that fans out shows here);
--   6. catalog.model_version is public.catalog_model_version().
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_catalog_contract.sql
BEGIN;

-- the views show the programs their connection was opened for: every one here
SELECT public.sql_session_open(pg_backend_pid(), gen_random_uuid(), (SELECT array_agg(program_slug) FROM public.programs)) \g /dev/null

DO $$
DECLARE
  -- model type -> SQL types a catalog view may give it (model.json "types".live_sql)
  live_types CONSTANT jsonb := '{
    "int64": ["smallint", "integer", "bigint"],
    "float64": ["real", "double precision"],
    "bool": ["boolean"],
    "string": ["text"],
    "timestamp": ["timestamp with time zone"],
    "list": ["text[]"],
    "list<int64>": ["smallint[]", "integer[]", "bigint[]"],
    "list<float64>": ["real[]", "double precision[]"]}';
  model_views CONSTANT text[] := ARRAY['model_tables', 'model_columns', 'model_version'];
  want text[]; got text[]; bad text; n int; t record; v_oid oid; v_keys text;
BEGIN
  -- 1. the schema's contents
  SELECT array_agg(table_name ORDER BY table_name) INTO want FROM (
    SELECT table_name FROM catalog.model_tables WHERE 'catalog' = ANY (surfaces)
    UNION ALL SELECT unnest(model_views)) x;
  SELECT array_agg(c.relname::text ORDER BY c.relname) INTO got
  FROM pg_class c WHERE c.relnamespace = 'catalog'::regnamespace AND c.relkind = 'v';
  IF got IS DISTINCT FROM want THEN
    RAISE EXCEPTION 'CONTRACT 1: catalog views are %, the model asks for %', got, want;
  END IF;
  SELECT string_agg(c.relname || ' (' || c.relkind::text || ')', ', ') INTO bad
  FROM pg_class c WHERE c.relnamespace = 'catalog'::regnamespace AND c.relkind NOT IN ('v');
  IF bad IS NOT NULL THEN RAISE EXCEPTION 'CONTRACT 1: catalog holds relations that are not views: %', bad; END IF;
  SELECT string_agg(p.proname, ', ') INTO bad FROM pg_proc p WHERE p.pronamespace = 'catalog'::regnamespace;
  IF bad IS NOT NULL THEN RAISE EXCEPTION 'CONTRACT 1: catalog holds functions: %', bad; END IF;
  RAISE NOTICE 'OK 1: catalog = % model views + model_tables, model_columns, model_version', cardinality(want) - 3;

  FOR t IN SELECT * FROM catalog.model_tables WHERE 'catalog' = ANY (surfaces) ORDER BY position LOOP
    v_oid := format('catalog.%I', t.table_name)::regclass;
    -- 2. columns in order, with allowed types
    SELECT array_agg(column_name ORDER BY position) INTO want
    FROM catalog.model_columns WHERE table_name = t.table_name AND 'catalog' = ANY (surfaces);
    SELECT array_agg(a.attname::text ORDER BY a.attnum) INTO got
    FROM pg_attribute a WHERE a.attrelid = v_oid AND a.attnum > 0 AND NOT a.attisdropped;
    IF got IS DISTINCT FROM want THEN
      RAISE EXCEPTION 'CONTRACT 2 %: columns are %, the model says %', t.table_name, got, want;
    END IF;
    SELECT string_agg(a.attname || ' ' || format_type(a.atttypid, a.atttypmod) || ' for ' || m.type, ', ') INTO bad
    FROM catalog.model_columns m
    JOIN pg_attribute a ON a.attrelid = v_oid AND a.attname = m.column_name
    WHERE m.table_name = t.table_name AND 'catalog' = ANY (m.surfaces)
      AND NOT (live_types -> m.type) ? format_type(a.atttypid, NULL);
    IF bad IS NOT NULL THEN RAISE EXCEPTION 'CONTRACT 2 %: column types not allowed by the model: %', t.table_name, bad; END IF;

    -- 3. comments
    IF obj_description(v_oid, 'pg_class') IS DISTINCT FROM t.description THEN
      RAISE EXCEPTION 'CONTRACT 3 %: the view''s comment is not the model description', t.table_name;
    END IF;
    SELECT string_agg(m.column_name, ', ') INTO bad
    FROM catalog.model_columns m
    JOIN pg_attribute a ON a.attrelid = v_oid AND a.attname = m.column_name
    WHERE m.table_name = t.table_name AND 'catalog' = ANY (m.surfaces)
      AND col_description(v_oid, a.attnum) IS DISTINCT FROM m.description || COALESCE(' [' || m.unit || ']', '');
    IF bad IS NOT NULL THEN RAISE EXCEPTION 'CONTRACT 3 %: column comments are not the model descriptions: %', t.table_name, bad; END IF;

    -- 4. owner, barrier, grants
    IF (SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid = v_oid) <> 'postgres'
       OR NOT COALESCE((SELECT 'security_barrier=true' = ANY (reloptions) FROM pg_class WHERE oid = v_oid), false)
       OR COALESCE((SELECT reloptions::text ~ 'security_invoker=(true|on)' FROM pg_class WHERE oid = v_oid), false) THEN
      RAISE EXCEPTION 'CONTRACT 4 %: a data view is owned by postgres, security_barrier, never security_invoker', t.table_name;
    END IF;
    IF NOT (has_table_privilege('campfire_reader', v_oid, 'SELECT') AND has_table_privilege('service_role', v_oid, 'SELECT'))
       OR has_table_privilege('anon', v_oid, 'SELECT') OR has_table_privilege('authenticated', v_oid, 'SELECT') THEN
      RAISE EXCEPTION 'CONTRACT 4 %: a data view is granted to campfire_reader and service_role, and to no other API role', t.table_name;
    END IF;

    -- 5. the key is unique on the seed
    SELECT string_agg(format('%I', k), ', ') INTO v_keys FROM unnest(t.key) k;
    EXECUTE format('SELECT (SELECT count(*) FROM catalog.%1$I) - (SELECT count(*) FROM (SELECT DISTINCT %2$s FROM catalog.%1$I) x)',
                   t.table_name, v_keys) INTO n;
    IF n <> 0 THEN RAISE EXCEPTION 'CONTRACT 5 %: % row(s) repeat a key (%)', t.table_name, n, v_keys; END IF;
    EXECUTE format('SELECT count(*) FROM catalog.%I', t.table_name) INTO n;
    IF n = 0 THEN RAISE EXCEPTION 'CONTRACT 5 %: the view is empty on the seed', t.table_name; END IF;
  END LOOP;
  RAISE NOTICE 'OK 2-5: columns, types, comments, owner, barrier, grants and unique keys of every data view';

  FOREACH bad IN ARRAY model_views LOOP
    v_oid := format('catalog.%I', bad)::regclass;
    IF (SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid = v_oid) <> 'postgres'
       OR NOT (has_table_privilege('anon', v_oid, 'SELECT') AND has_table_privilege('authenticated', v_oid, 'SELECT')
               AND has_table_privilege('service_role', v_oid, 'SELECT') AND has_table_privilege('campfire_reader', v_oid, 'SELECT')) THEN
      RAISE EXCEPTION 'CONTRACT 4 %: a model view is owned by postgres and readable by every API role', bad;
    END IF;
  END LOOP;
  -- the model describes itself consistently: every key column is a column marked as key
  SELECT string_agg(mt.table_name || '.' || k, ', ') INTO bad
  FROM catalog.model_tables mt CROSS JOIN LATERAL unnest(mt.key) k
  WHERE NOT EXISTS (SELECT 1 FROM catalog.model_columns c WHERE c.table_name = mt.table_name AND c.column_name = k AND c.is_key);
  IF bad IS NOT NULL THEN RAISE EXCEPTION 'CONTRACT 4: key columns missing from model_columns: %', bad; END IF;

  -- 6. one version
  IF (SELECT (major, minor) FROM catalog.model_version) IS DISTINCT FROM (SELECT (major, minor) FROM public.catalog_model_version()) THEN
    RAISE EXCEPTION 'CONTRACT 6: catalog.model_version % is not catalog_model_version() %',
      (SELECT (major, minor) FROM catalog.model_version), (SELECT (major, minor) FROM public.catalog_model_version());
  END IF;
  RAISE NOTICE 'OK 6: model views readable by every API role, version % agrees', (SELECT major || '.' || minor FROM catalog.model_version);
END $$;

ROLLBACK;

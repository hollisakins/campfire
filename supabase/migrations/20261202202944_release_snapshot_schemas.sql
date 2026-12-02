SET lock_timeout = '5s';
SET statement_timeout = '60s';

SET local check_function_bodies = off;

CREATE OR REPLACE FUNCTION public.dr_snapshot_build (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '900s'
  AS $function$
DECLARE
  v_schema text;
  src record;
  v_cols text;
  v_key text[];
  n bigint;
  v_tables jsonb := '[]'::jsonb;
BEGIN
  PERFORM dr_require_admin();
  IF NOT EXISTS (SELECT 1 FROM dr_spectra WHERE tag = p_tag) THEN
    RAISE EXCEPTION 'release % holds no frozen spectra; a snapshot is copied from the frozen rows (or restored from its dump)', p_tag;
  END IF;
  v_schema := dr_snapshot_prepare(p_tag);

  -- the frozen tables, without `tag`; programs and observations as they are
  -- today for the programs and observations of the frozen spectra
  FOR src IN
    SELECT * FROM (VALUES
      (1, 'dr_objects', 'objects'), (2, 'dr_targets', 'targets'), (3, 'dr_spectra', 'spectra'),
      (4, 'dr_line_fits', 'line_fits'), (5, 'dr_lines', 'lines'),
      (6, 'dr_catalog_matches', 'catalog_matches'), (7, 'dr_photometry', 'photometry'),
      (8, 'dr_manifest', 'manifest'), (9, 'programs', 'programs'), (10, 'observations', 'observations')
    ) AS v(ord, source, name) ORDER BY ord
  LOOP
    SELECT string_agg(format('%I', a.attname), ', ' ORDER BY a.attnum) INTO v_cols
    FROM pg_attribute a
    WHERE a.attrelid = ('public.' || src.source)::regclass AND a.attnum > 0 AND NOT a.attisdropped
      AND NOT (src.source LIKE 'dr\_%' AND a.attname = 'tag');
    EXECUTE format('CREATE TABLE %I.%I AS SELECT %s FROM public.%I t WHERE %s', v_schema, src.name, v_cols, src.source,
      CASE src.source
        WHEN 'programs' THEN format('t.slug IN (SELECT DISTINCT s.program_slug FROM %I.spectra s)', v_schema)
        WHEN 'observations' THEN format('t.name IN (SELECT DISTINCT s.observation FROM %I.spectra s)', v_schema)
        ELSE format('t.tag = %L', p_tag) END);
    GET DIAGNOSTICS n = ROW_COUNT;
    -- the source's key, without `tag`
    SELECT COALESCE(array_agg(a.attname::text ORDER BY k.ord), '{}') INTO v_key
    FROM pg_index x
    CROSS JOIN LATERAL unnest(x.indkey) WITH ORDINALITY AS k(attnum, ord)
    JOIN pg_attribute a ON a.attrelid = x.indrelid AND a.attnum = k.attnum
    WHERE x.indrelid = ('public.' || src.source)::regclass AND x.indisprimary
      AND NOT (src.source LIKE 'dr\_%' AND a.attname = 'tag');
    v_tables := v_tables || jsonb_build_object('name', src.name, 'key', to_jsonb(v_key), 'rows', n);
  END LOOP;

  INSERT INTO dr_index_schemas (tag, kind, schema_name, data_model, state, tables, source)
  VALUES (p_tag, 'snapshot', v_schema, 'workspace/1', 'loading', v_tables,
          jsonb_build_object('from', 'frozen rows', 'frozen_at', (SELECT frozen_at FROM dr_releases WHERE tag = p_tag)));
  RETURN dr_snapshot_seal_internal(p_tag);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_build"(text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_snapshot_describe (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  i dr_index_schemas%ROWTYPE;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO i FROM dr_index_schemas WHERE tag = p_tag AND kind = 'snapshot';
  IF NOT FOUND OR i.state <> 'sealed' THEN RAISE EXCEPTION 'release % has no sealed snapshot', p_tag; END IF;
  RETURN (
    SELECT jsonb_agg(jsonb_build_object(
             'name', x->>'name', 'key', x->'key', 'rows', x->'rows',
             'columns', (SELECT jsonb_agg(jsonb_build_object('name', a.attname, 'type', format_type(a.atttypid, a.atttypmod)) ORDER BY a.attnum)
                         FROM pg_attribute a
                         WHERE a.attrelid = format('%I.%I', i.schema_name, x->>'name')::regclass AND a.attnum > 0 AND NOT a.attisdropped))
           ORDER BY ord)
    FROM jsonb_array_elements(i.tables) WITH ORDINALITY AS t(x, ord));
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_describe"(text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_snapshot_dump_page (
  p_tag    text,
  p_table  text,
  p_offset bigint,
  p_limit  integer
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '120s'
  AS $function$
DECLARE
  i dr_index_schemas%ROWTYPE;
  v_rows jsonb;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO i FROM dr_index_schemas WHERE tag = p_tag AND kind = 'snapshot';
  IF NOT FOUND OR i.state <> 'sealed' THEN RAISE EXCEPTION 'release % has no sealed snapshot', p_tag; END IF;
  IF NOT EXISTS (SELECT 1 FROM jsonb_array_elements(i.tables) t WHERE t->>'name' = p_table) THEN
    RAISE EXCEPTION 'the snapshot of % has no table %', p_tag, coalesce(p_table, '(null)');
  END IF;
  IF p_offset IS NULL OR p_offset < 0 OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 20000 THEN
    RAISE EXCEPTION 'offset must be >= 0 and limit between 1 and 20000';
  END IF;
  EXECUTE format('SELECT COALESCE(jsonb_agg(q.j ORDER BY q.rn), ''[]''::jsonb) FROM (SELECT to_jsonb(t) AS j, row_number() OVER (ORDER BY t.ctid) AS rn FROM %I.%I t ORDER BY t.ctid OFFSET $1 LIMIT $2) q',
                 i.schema_name, p_table)
    INTO v_rows USING p_offset, p_limit;
  RETURN v_rows;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_dump_page"(text, text, bigint, integer) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_snapshot_dump_set (
  p_tag  text,
  p_dump jsonb
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  t record;
BEGIN
  PERFORM dr_require_admin();
  IF p_dump IS NULL OR jsonb_typeof(p_dump) <> 'object' THEN
    RAISE EXCEPTION 'p_dump must be an object {<table>: {storage_key, sha256, rows}}';
  END IF;
  FOR t IN SELECT key, value FROM jsonb_each(p_dump) LOOP
    IF t.value->>'storage_key' IS NULL
       OR t.value->>'storage_key' !~ ('^dr/' || p_tag || '/snapshot/[0-9a-f]{16}/[a-z_]{1,63}\.jsonl\.gz$')
       OR t.value->>'sha256' IS NULL OR t.value->>'sha256' !~ '^sha256:[0-9a-f]{64}$' THEN
      RAISE EXCEPTION 'table % of the dump must live at dr/%/snapshot/<16 hex>/<table>.jsonl.gz with a sha256', t.key, p_tag;
    END IF;
  END LOOP;
  UPDATE dr_index_schemas SET source = source || jsonb_build_object('dump', p_dump, 'dumped_at', now())
   WHERE tag = p_tag AND kind = 'snapshot' AND state = 'sealed';
  IF NOT FOUND THEN RAISE EXCEPTION 'release % has no sealed snapshot', p_tag; END IF;
  RETURN p_dump;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_dump_set"(text, jsonb) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_snapshot_prepare (
  p_tag text
)
  RETURNS text
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
  v_old dr_index_schemas%ROWTYPE;
  v_schema text;
BEGIN
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.scope IS DISTINCT FROM 'nirspec' THEN
    RAISE EXCEPTION 'release % is an imaging release; it has no snapshot', p_tag;
  END IF;
  IF r.state IN ('draft', 'freezing', 'failed', 'withdrawn', 'purging') THEN
    RAISE EXCEPTION 'release % is %; it has no snapshot', p_tag, r.state;
  END IF;
  v_schema := dr_index_schema_name(p_tag, 'snapshot');
  IF length(v_schema) > 63 OR v_schema !~ '^snap_[a-z0-9_]+$' THEN
    RAISE EXCEPTION 'the tag % gives no usable schema name (%)', p_tag, v_schema;
  END IF;
  SELECT * INTO v_old FROM dr_index_schemas WHERE tag = p_tag AND kind = 'snapshot' FOR UPDATE;
  IF FOUND AND v_old.state = 'sealed' THEN
    RAISE EXCEPTION 'release % already has a sealed snapshot (schema %); drop it first to rebuild', p_tag, v_old.schema_name;
  END IF;
  IF FOUND THEN
    PERFORM dr_index_drop_internal(p_tag, 'snapshot');
  END IF;
  IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = v_schema)
     OR EXISTS (SELECT 1 FROM dr_index_schemas WHERE schema_name = v_schema) THEN
    RAISE EXCEPTION 'schema % exists and is not the snapshot of %', v_schema, p_tag;
  END IF;
  EXECUTE format('CREATE SCHEMA %I', v_schema);
  EXECUTE format('COMMENT ON SCHEMA %I IS %L', v_schema,
                 format('CAMPFIRE snapshot %s: the catalog as it stood at the freeze, proprietary programs included. Read-only; rows follow program membership.', p_tag));
  RETURN v_schema;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_prepare"(text) FROM PUBLIC, "anon", "authenticated";

CREATE OR REPLACE FUNCTION public.dr_snapshot_restore_begin (
  p_tag    text,
  p_tables jsonb,
  p_source jsonb DEFAULT '{}'::jsonb
)
  RETURNS text
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '120s'
  AS $function$
DECLARE
  v_schema text;
  t jsonb;
  c jsonb;
  v_cols text;
  v_names text[];
  v_type regtype;
  v_tables jsonb := '[]'::jsonb;
BEGIN
  PERFORM dr_require_admin();
  IF p_tables IS NULL OR jsonb_typeof(p_tables) <> 'array' THEN
    RAISE EXCEPTION 'p_tables must be the array dr_snapshot_describe returns';
  END IF;
  IF (SELECT array_agg(x->>'name' ORDER BY x->>'name') FROM jsonb_array_elements(p_tables) x)
     IS DISTINCT FROM ARRAY['catalog_matches', 'line_fits', 'lines', 'manifest', 'objects', 'observations',
                            'photometry', 'programs', 'spectra', 'targets'] THEN
    RAISE EXCEPTION 'a snapshot holds exactly the ten catalog tables';
  END IF;
  v_schema := dr_snapshot_prepare(p_tag);
  FOR t IN SELECT value FROM jsonb_array_elements(p_tables) LOOP
    IF jsonb_typeof(t->'columns') IS DISTINCT FROM 'array' OR jsonb_array_length(t->'columns') NOT BETWEEN 1 AND 1500
       OR jsonb_typeof(COALESCE(t->'key', '[]'::jsonb)) <> 'array' THEN
      RAISE EXCEPTION 'table %: columns and key must be arrays', t->>'name';
    END IF;
    v_cols := '';
    v_names := '{}';
    FOR c IN SELECT value FROM jsonb_array_elements(t->'columns') LOOP
      IF c->>'name' IS NULL OR c->>'name' !~ '^[a-z_][a-z0-9_]{0,62}$' OR (c->>'name') = ANY (v_names) THEN
        RAISE EXCEPTION 'table %: bad or repeated column name %', t->>'name', coalesce(c->>'name', '(null)');
      END IF;
      -- a built-in type by its SQL name (integer, text[], timestamp with time zone, ...)
      IF c->>'type' IS NULL OR c->>'type' !~ '^[a-z][a-z0-9 ]{0,40}(\([0-9, ]{1,12}\))?(\[\])?$' THEN
        RAISE EXCEPTION 'table %, column %: bad type %', t->>'name', c->>'name', coalesce(c->>'type', '(null)');
      END IF;
      v_type := to_regtype(c->>'type');
      IF v_type IS NULL OR (SELECT ns.nspname FROM pg_type ty JOIN pg_namespace ns ON ns.oid = ty.typnamespace WHERE ty.oid = v_type) <> 'pg_catalog' THEN
        RAISE EXCEPTION 'table %, column %: % is not a built-in type', t->>'name', c->>'name', c->>'type';
      END IF;
      v_names := v_names || (c->>'name');
      v_cols := v_cols || CASE WHEN v_cols = '' THEN '' ELSE ', ' END || format('%I %s', c->>'name', c->>'type');      -- validated above
    END LOOP;
    IF EXISTS (SELECT 1 FROM jsonb_array_elements_text(COALESCE(t->'key', '[]'::jsonb)) k WHERE k <> ALL (v_names)) THEN
      RAISE EXCEPTION 'table %: a key column is not a column of the table', t->>'name';
    END IF;
    EXECUTE format('CREATE TABLE %I.%I (%s)', v_schema, t->>'name', v_cols);
    v_tables := v_tables || jsonb_build_object('name', t->>'name', 'key', COALESCE(t->'key', '[]'::jsonb), 'rows', t->'rows');
  END LOOP;
  INSERT INTO dr_index_schemas (tag, kind, schema_name, data_model, state, tables, source)
  VALUES (p_tag, 'snapshot', v_schema, 'workspace/1', 'loading', v_tables,
          jsonb_build_object('from', 'dump') || COALESCE(p_source, '{}'::jsonb));
  RETURN v_schema;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_restore_begin"(text, jsonb, jsonb) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_snapshot_restore_seal (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '900s'
  AS $function$
BEGIN
  PERFORM dr_require_admin();
  RETURN dr_snapshot_seal_internal(p_tag);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_restore_seal"(text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_snapshot_seal_internal (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '900s'
  AS $function$
DECLARE
  i dr_index_schemas%ROWTYPE;
  t jsonb;
  src record;
  v_table text;
  v_key text[];
  v_col text;
  n bigint;
  v_counts jsonb := '{}'::jsonb;
  -- "not a share-link account" and "a program the caller may read today"
  c_member constant text := '(SELECT NOT public.is_link_account())';
  c_slugs constant text := '(SELECT public.accessible_program_slugs())';
  c_admin constant text := '(SELECT public.is_admin())';
BEGIN
  SELECT * INTO i FROM dr_index_schemas WHERE tag = p_tag AND kind = 'snapshot' FOR UPDATE;
  IF NOT FOUND OR i.state <> 'loading' THEN
    RAISE EXCEPTION 'release % has no snapshot being loaded', p_tag;
  END IF;
  IF (SELECT array_agg(x->>'name' ORDER BY x->>'name') FROM jsonb_array_elements(i.tables) x)
     IS DISTINCT FROM ARRAY['catalog_matches', 'line_fits', 'lines', 'manifest', 'objects', 'observations',
                            'photometry', 'programs', 'spectra', 'targets'] THEN
    RAISE EXCEPTION 'the snapshot of % does not hold the ten catalog tables', p_tag;
  END IF;

  FOR t IN SELECT value FROM jsonb_array_elements(i.tables) LOOP
    v_table := t->>'name';
    EXECUTE format('SELECT count(*) FROM %I.%I', i.schema_name, v_table) INTO n;
    IF jsonb_typeof(t->'rows') = 'number' AND n <> (t->>'rows')::bigint THEN
      RAISE EXCEPTION 'table % of the snapshot of % holds % rows; % were declared', v_table, p_tag, n, t->>'rows';
    END IF;
    v_counts := v_counts || jsonb_build_object(v_table, n);
    SELECT COALESCE(array_agg(k ORDER BY ord), '{}') INTO v_key
    FROM jsonb_array_elements_text(COALESCE(t->'key', '[]'::jsonb)) WITH ORDINALITY AS k(k, ord);
    IF array_length(v_key, 1) > 0 THEN
      EXECUTE format('ALTER TABLE %I.%I ADD PRIMARY KEY (%s)', i.schema_name, v_table,
                     (SELECT string_agg(format('%I', k), ', ' ORDER BY ord) FROM unnest(v_key) WITH ORDINALITY AS k(k, ord)));
    END IF;
    -- the columns rows are joined and scoped by
    FOR v_col IN
      SELECT a.attname FROM pg_attribute a
      WHERE a.attrelid = format('%I.%I', i.schema_name, v_table)::regclass AND a.attnum > 0 AND NOT a.attisdropped
        AND a.attname IN ('id', 'object_id', 'target_id', 'spectrum_id', 'match_id', 'program_slug', 'observation', 'storage_key')
        AND a.attname IS DISTINCT FROM v_key[1]
      ORDER BY a.attnum
    LOOP
      EXECUTE format('CREATE INDEX ON %I.%I (%I)', i.schema_name, v_table, v_col);
    END LOOP;
    IF v_table = 'objects' THEN
      EXECUTE format('CREATE INDEX ON %I.objects USING gin (programs)', i.schema_name);
    END IF;
  END LOOP;

  -- row-level rules: each table's policy is the live table's read rule
  -- (policies.sql: select_spectra_by_access and its siblings), with parents
  -- looked up inside this schema
  FOR src IN
    SELECT * FROM (VALUES
      ('spectra',   format('%s AND program_slug = ANY(%s::text[]) AND (deploy_status = ''published'' OR %s)', c_member, c_slugs, c_admin)),
      ('targets',   format('%s AND program_slug = ANY(%s::text[]) AND (has_published_spectrum OR %s)', c_member, c_slugs, c_admin)),
      ('objects',   format('%s AND programs && %s AND (has_published_spectrum OR %s)', c_member, c_slugs, c_admin)),
      ('manifest',  format('%s AND (program_slug IS NULL OR program_slug = ANY(%s::text[]))', c_member, c_slugs)),
      ('line_fits', format('EXISTS (SELECT 1 FROM %I.spectra s WHERE s.id = line_fits.spectrum_id)', i.schema_name)),
      ('lines',     format('EXISTS (SELECT 1 FROM %I.spectra s WHERE s.id = lines.spectrum_id)', i.schema_name)),
      ('catalog_matches', format('%s AND object_id IS NOT NULL AND EXISTS (SELECT 1 FROM %I.objects o WHERE o.id = catalog_matches.object_id)', c_member, i.schema_name)),
      ('photometry', format('EXISTS (SELECT 1 FROM %I.catalog_matches p WHERE p.id = photometry.match_id)', i.schema_name)),
      ('programs',  format('%s AND slug = ANY(%s::text[])', c_member, c_slugs)),
      ('observations', format('%s AND program_slug = ANY(%s::text[])', c_member, c_slugs))
    ) AS v(name, rule)
  LOOP
    EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY', i.schema_name, src.name);
    EXECUTE format('CREATE POLICY member_select ON %I.%I FOR SELECT TO authenticated USING (%s)', i.schema_name, src.name, src.rule);
    EXECUTE format('ANALYZE %I.%I', i.schema_name, src.name);
    EXECUTE format('CREATE TRIGGER sealed_rows BEFORE INSERT OR UPDATE OR DELETE ON %I.%I FOR EACH STATEMENT EXECUTE FUNCTION public.dr_index_reject_write()', i.schema_name, src.name);
    EXECUTE format('CREATE TRIGGER sealed_truncate BEFORE TRUNCATE ON %I.%I FOR EACH STATEMENT EXECUTE FUNCTION public.dr_index_reject_write()', i.schema_name, src.name);
  END LOOP;

  EXECUTE format('REVOKE ALL ON SCHEMA %I FROM PUBLIC, anon, authenticated, service_role', i.schema_name);
  EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA %I FROM PUBLIC, anon, authenticated, service_role', i.schema_name);
  EXECUTE format('GRANT USAGE ON SCHEMA %I TO authenticated, service_role', i.schema_name);
  EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA %I TO authenticated, service_role', i.schema_name);
  EXECUTE format('ALTER SCHEMA %I OWNER TO campfire_release_owner', i.schema_name);
  FOR t IN SELECT value FROM jsonb_array_elements(i.tables) LOOP
    EXECUTE format('ALTER TABLE %I.%I OWNER TO campfire_release_owner', i.schema_name, t->>'name');
  END LOOP;

  UPDATE dr_index_schemas SET state = 'sealed', sealed_at = now() WHERE tag = p_tag AND kind = 'snapshot';
  RETURN jsonb_build_object('tag', p_tag, 'schema', i.schema_name, 'rows', v_counts);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_seal_internal"(text) FROM PUBLIC, "anon", "authenticated";

COMMENT ON FUNCTION "public"."dr_snapshot_build"(text) IS 'Build the snapshot schema of a spectroscopy release (snap_<tag>): the frozen catalog of every program, copied from the frozen rows, sealed, with each table''s row-level rule the live table''s (program membership as of the request). SELECT to authenticated and service_role only. Dropped with dr_index_drop(tag, ''snapshot''). Admin only.';

COMMENT ON FUNCTION "public"."dr_snapshot_describe"(text) IS 'The tables of a sealed snapshot (name, key, rows, typed columns): the header of its dump. Admin only.';

COMMENT ON FUNCTION "public"."dr_snapshot_dump_page"(text, text, bigint, integer) IS 'A page of rows of a sealed snapshot table as JSON objects, every program''s, for the snapshot''s dump. Admin only.';

COMMENT ON FUNCTION "public"."dr_snapshot_dump_set"(text, jsonb) IS 'Record the dump files of a sealed snapshot ({<table>: {storage_key, sha256, rows}} under dr/<tag>/snapshot/). Admin only.';

COMMENT ON FUNCTION "public"."dr_snapshot_restore_begin"(text, jsonb, jsonb) IS 'Create the empty tables of a snapshot from its dump''s header, to restore it: rows follow through dr_index_load(tag, ''snapshot'', table, rows), then dr_snapshot_restore_seal. Admin only.';

COMMENT ON FUNCTION "public"."dr_snapshot_restore_seal"(text) IS 'Seal a snapshot restored from its dump: row counts checked, keys, row-level rules, write triggers and grants as dr_snapshot_build applies them. Admin only.';

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_build"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_build"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_build"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_build"(text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_describe"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_describe"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_describe"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_describe"(text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_dump_page"(text, text, bigint, integer) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_dump_page"(text, text, bigint, integer) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_dump_page"(text, text, bigint, integer) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_dump_page"(text, text, bigint, integer) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_dump_set"(text, jsonb) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_dump_set"(text, jsonb) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_dump_set"(text, jsonb) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_dump_set"(text, jsonb) TO "service_role";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_prepare"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_prepare"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_prepare"(text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_restore_begin"(text, jsonb, jsonb) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_restore_begin"(text, jsonb, jsonb) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_restore_begin"(text, jsonb, jsonb) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_restore_begin"(text, jsonb, jsonb) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_restore_seal"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_restore_seal"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_restore_seal"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_restore_seal"(text) TO "service_role";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_seal_internal"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_seal_internal"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_seal_internal"(text) TO "service_role";

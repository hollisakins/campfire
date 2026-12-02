SET lock_timeout = '5s';
SET statement_timeout = '60s';

SET local check_function_bodies = off;

CREATE TABLE "public"."dr_index_schemas" (
  "tag"         text                     NOT NULL,
  "kind"        text                     NOT NULL DEFAULT 'release'::text,
  "schema_name" text                     NOT NULL,
  "data_model"  text                     NOT NULL,
  "state"       text                     NOT NULL DEFAULT 'loading'::text,
  "tables"      jsonb                    NOT NULL DEFAULT '[]'::jsonb,
  "source"      jsonb                    NOT NULL DEFAULT '{}'::jsonb,
  "started_at"  timestamp with time zone NOT NULL DEFAULT now(),
  "sealed_at"   timestamp with time zone,
  CONSTRAINT "dr_index_schemas_kind_check" CHECK ((kind = ANY (ARRAY['release'::text, 'snapshot'::text]))),
  CONSTRAINT "dr_index_schemas_pkey" PRIMARY KEY (TAG, kind),
  CONSTRAINT "dr_index_schemas_schema_name_key" UNIQUE (schema_name),
  CONSTRAINT "dr_index_schemas_state_check" CHECK ((state = ANY (ARRAY['loading'::text, 'sealed'::text])))
);

ALTER TABLE "public"."dr_index_schemas"
  ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE "public"."dr_index_schemas" FROM "anon";

CREATE OR REPLACE FUNCTION public.dr_index_begin (
  p_tag        text,
  p_kind       text,
  p_data_model text,
  p_tables     jsonb,
  p_source     jsonb DEFAULT '{}'::jsonb
)
  RETURNS text
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '120s'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
  v_old dr_index_schemas%ROWTYPE;
  v_schema text;
  t jsonb;
  c jsonb;
  v_table text;
  v_cols text;
  v_type text;
  v_seen text[] := '{}';
  v_colnames text[];
  v_comment text;
  v_registry jsonb := '[]'::jsonb;
BEGIN
  PERFORM dr_require_admin();
  IF p_kind IS DISTINCT FROM 'release' THEN
    RAISE EXCEPTION 'unknown index kind % (release)', coalesce(p_kind, '(null)');
  END IF;
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.scope IS DISTINCT FROM 'nirspec' THEN
    RAISE EXCEPTION 'release % is an imaging release; it has no index schema', p_tag;
  END IF;
  IF r.state IN ('draft', 'freezing', 'failed', 'withdrawn', 'purging') OR r.bundle IS NULL THEN
    RAISE EXCEPTION 'release % is % and has % bundle; its index is built from the bundle', p_tag, r.state,
      CASE WHEN r.bundle IS NULL THEN 'no' ELSE 'a' END;
  END IF;
  IF p_data_model IS NULL OR p_data_model !~ '^[a-z][a-z0-9-]{0,62}/[0-9]{1,6}$' THEN
    RAISE EXCEPTION 'data model must be <name>/<version>, not %', coalesce(p_data_model, '(null)');
  END IF;
  IF p_tables IS NULL OR jsonb_typeof(p_tables) <> 'array'
     OR jsonb_array_length(p_tables) NOT BETWEEN 1 AND 64 THEN
    RAISE EXCEPTION 'p_tables must be an array of 1 to 64 table declarations';
  END IF;
  IF jsonb_typeof(COALESCE(p_source, '{}'::jsonb)) <> 'object' THEN
    RAISE EXCEPTION 'p_source must be an object';
  END IF;
  v_schema := dr_index_schema_name(p_tag, p_kind);
  IF length(v_schema) > 63 OR v_schema !~ '^rel_[a-z0-9_]+$' THEN
    RAISE EXCEPTION 'the tag % gives no usable schema name (%)', p_tag, v_schema;
  END IF;

  SELECT * INTO v_old FROM dr_index_schemas WHERE tag = p_tag AND kind = p_kind FOR UPDATE;
  IF FOUND AND v_old.state = 'sealed' THEN
    RAISE EXCEPTION 'release % already has a sealed index (schema %); drop it first to rebuild', p_tag, v_old.schema_name;
  END IF;
  IF FOUND THEN
    PERFORM dr_index_drop_internal(p_tag, p_kind);
  END IF;
  IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = v_schema)
     OR EXISTS (SELECT 1 FROM dr_index_schemas WHERE schema_name = v_schema) THEN
    RAISE EXCEPTION 'schema % exists and is not the index of %', v_schema, p_tag;
  END IF;

  EXECUTE format('CREATE SCHEMA %I', v_schema);
  FOR t IN SELECT value FROM jsonb_array_elements(p_tables) LOOP
    v_table := t->>'name';
    IF v_table IS NULL OR v_table !~ '^[a-z][a-z0-9_]{0,62}$' OR v_table = ANY (v_seen) THEN
      RAISE EXCEPTION 'bad or repeated table name %', coalesce(v_table, '(null)');
    END IF;
    v_seen := v_seen || v_table;
    IF jsonb_typeof(t->'columns') IS DISTINCT FROM 'array' OR jsonb_array_length(t->'columns') NOT BETWEEN 1 AND 1500 THEN
      RAISE EXCEPTION 'table % needs 1 to 1500 columns', v_table;
    END IF;
    IF jsonb_typeof(COALESCE(t->'key', '[]'::jsonb)) <> 'array'
       OR (t ? 'rows' AND jsonb_typeof(t->'rows') <> 'number') THEN
      RAISE EXCEPTION 'table %: key must be an array of columns and rows a number', v_table;
    END IF;
    v_cols := '';
    v_colnames := '{}';
    FOR c IN SELECT value FROM jsonb_array_elements(t->'columns') LOOP
      IF c->>'name' IS NULL OR c->>'name' !~ '^[A-Za-z0-9_][A-Za-z0-9_.+-]{0,62}$' OR (c->>'name') = ANY (v_colnames) THEN
        RAISE EXCEPTION 'table %: bad or repeated column name %', v_table, coalesce(c->>'name', '(null)');
      END IF;
      v_type := CASE c->>'type' WHEN 'int64' THEN 'bigint' WHEN 'float64' THEN 'double precision'
                                WHEN 'bool' THEN 'boolean' WHEN 'string' THEN 'text' WHEN 'list' THEN 'text[]' END;
      IF v_type IS NULL THEN
        RAISE EXCEPTION 'table %, column %: unknown type %', v_table, c->>'name', coalesce(c->>'type', '(null)');
      END IF;
      v_colnames := v_colnames || (c->>'name');
      v_cols := v_cols || CASE WHEN v_cols = '' THEN '' ELSE ', ' END || format('%I %s', c->>'name', v_type);
    END LOOP;
    IF EXISTS (SELECT 1 FROM jsonb_array_elements_text(COALESCE(t->'key', '[]'::jsonb)) k WHERE k <> ALL (v_colnames)) THEN
      RAISE EXCEPTION 'table %: a key column is not a column of the table', v_table;
    END IF;
    EXECUTE format('CREATE TABLE %I.%I (%s)', v_schema, v_table, v_cols);
    IF COALESCE(t->>'description', '') <> '' THEN
      EXECUTE format('COMMENT ON TABLE %I.%I IS %L', v_schema, v_table, t->>'description');
    END IF;
    FOR c IN SELECT value FROM jsonb_array_elements(t->'columns') LOOP
      v_comment := concat_ws(' ', NULLIF(c->>'description', ''),
                             CASE WHEN COALESCE(c->>'unit', '') <> '' THEN '[' || (c->>'unit') || ']' END);
      IF v_comment <> '' THEN
        EXECUTE format('COMMENT ON COLUMN %I.%I.%I IS %L', v_schema, v_table, c->>'name', v_comment);
      END IF;
    END LOOP;
    v_registry := v_registry || jsonb_build_object('name', v_table, 'key', COALESCE(t->'key', '[]'::jsonb),
                                                   'rows', t->'rows', 'sha256', t->'sha256',
                                                   'columns', jsonb_array_length(t->'columns'));
  END LOOP;
  EXECUTE format('COMMENT ON SCHEMA %I IS %L', v_schema,
                 format('CAMPFIRE data release %s (data model %s): its tables as published. Read-only.', p_tag, p_data_model));

  INSERT INTO dr_index_schemas (tag, kind, schema_name, data_model, state, tables, source)
  VALUES (p_tag, p_kind, v_schema, p_data_model, 'loading', v_registry, COALESCE(p_source, '{}'::jsonb));
  RETURN v_schema;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_index_begin"(text, text, text, jsonb, jsonb) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_index_drop (
  p_tag  text,
  p_kind text
)
  RETURNS text[]
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
BEGIN
  PERFORM dr_require_admin();
  IF p_kind IS NULL THEN RAISE EXCEPTION 'p_kind is required'; END IF;
  RETURN dr_index_drop_internal(p_tag, p_kind);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_index_drop"(text, text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_index_drop_internal (
  p_tag  text,
  p_kind text DEFAULT NULL::text
)
  RETURNS text[]
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  i record;
  v_dropped text[] := '{}';
BEGIN
  FOR i IN SELECT kind, schema_name FROM dr_index_schemas
           WHERE tag = p_tag AND (p_kind IS NULL OR kind = p_kind) ORDER BY kind FOR UPDATE LOOP
    IF i.schema_name !~ '^(rel|snap)_[a-z0-9_]+$' THEN
      RAISE EXCEPTION 'refusing to drop schema %', i.schema_name;
    END IF;
    EXECUTE format('DROP SCHEMA IF EXISTS %I CASCADE', i.schema_name);
    DELETE FROM dr_index_schemas WHERE tag = p_tag AND kind = i.kind;
    v_dropped := v_dropped || i.schema_name;
  END LOOP;
  RETURN v_dropped;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_index_drop_internal"(text, text) FROM PUBLIC, "anon", "authenticated";

CREATE OR REPLACE FUNCTION public.dr_index_load (
  p_tag   text,
  p_kind  text,
  p_table text,
  p_rows  jsonb
)
  RETURNS integer
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '120s'
  AS $function$
DECLARE
  i dr_index_schemas%ROWTYPE;
  n integer;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO i FROM dr_index_schemas WHERE tag = p_tag AND kind = p_kind FOR SHARE;
  IF NOT FOUND THEN RAISE EXCEPTION 'release % has no index being loaded (dr_index_begin first)', p_tag; END IF;
  IF i.state <> 'loading' THEN
    RAISE EXCEPTION 'the index of % is %; it takes no more rows', p_tag, i.state;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM jsonb_array_elements(i.tables) t WHERE t->>'name' = p_table) THEN
    RAISE EXCEPTION 'the index of % has no table %', p_tag, coalesce(p_table, '(null)');
  END IF;
  IF p_rows IS NULL OR jsonb_typeof(p_rows) <> 'array' THEN
    RAISE EXCEPTION 'p_rows must be a JSON array of rows';
  END IF;
  EXECUTE format('INSERT INTO %1$I.%2$I SELECT * FROM jsonb_populate_recordset(NULL::%1$I.%2$I, $1)', i.schema_name, p_table)
    USING p_rows;
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_index_load"(text, text, text, jsonb) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_index_reject_write()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SET search_path TO 'public', 'pg_temp'
  AS $function$
BEGIN
  RAISE EXCEPTION '%.% belongs to a sealed data release and cannot be changed', TG_TABLE_SCHEMA, TG_TABLE_NAME
    USING ERRCODE = 'read_only_sql_transaction';
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_index_reject_write"() FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_index_schema_name (
  p_tag  text,
  p_kind text
)
  RETURNS text
  LANGUAGE sql
  IMMUTABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT CASE p_kind WHEN 'snapshot' THEN 'snap_' ELSE 'rel_' END
         || btrim(regexp_replace(lower(p_tag), '[^a-z0-9]+', '_', 'g'), '_');
$function$;

REVOKE ALL ON FUNCTION "public"."dr_index_schema_name"(text, text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_index_seal (
  p_tag  text,
  p_kind text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '600s'
  AS $function$
DECLARE
  i dr_index_schemas%ROWTYPE;
  t jsonb;
  v_table text;
  v_key text[];
  v_join text[];
  v_col text;
  n bigint;
  v_counts jsonb := '{}'::jsonb;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO i FROM dr_index_schemas WHERE tag = p_tag AND kind = p_kind FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'release % has no index being loaded', p_tag; END IF;
  IF i.state <> 'loading' THEN RAISE EXCEPTION 'the index of % is already %', p_tag, i.state; END IF;

  -- the columns readers join on: every column that is (part of) a table's key
  SELECT COALESCE(array_agg(DISTINCT k), '{}') INTO v_join
  FROM jsonb_array_elements(i.tables) x, jsonb_array_elements_text(x->'key') k;

  FOR t IN SELECT value FROM jsonb_array_elements(i.tables) LOOP
    v_table := t->>'name';
    EXECUTE format('SELECT count(*) FROM %I.%I', i.schema_name, v_table) INTO n;
    IF jsonb_typeof(t->'rows') = 'number' AND n <> (t->>'rows')::bigint THEN
      RAISE EXCEPTION 'table % of % holds % rows; its file declares %', v_table, p_tag, n, t->>'rows';
    END IF;
    v_counts := v_counts || jsonb_build_object(v_table, n);
    SELECT COALESCE(array_agg(k ORDER BY ord), '{}') INTO v_key
    FROM jsonb_array_elements_text(t->'key') WITH ORDINALITY AS k(k, ord);
    IF array_length(v_key, 1) > 0 THEN
      EXECUTE format('ALTER TABLE %I.%I ADD PRIMARY KEY (%s)', i.schema_name, v_table,
                     (SELECT string_agg(format('%I', k), ', ' ORDER BY ord) FROM unnest(v_key) WITH ORDINALITY AS k(k, ord)));
    END IF;
    FOR v_col IN
      SELECT a.attname FROM pg_attribute a
      WHERE a.attrelid = format('%I.%I', i.schema_name, v_table)::regclass AND a.attnum > 0 AND NOT a.attisdropped
        AND a.attname = ANY (v_join) AND a.attname IS DISTINCT FROM v_key[1]
      ORDER BY a.attnum
    LOOP
      EXECUTE format('CREATE INDEX ON %I.%I (%I)', i.schema_name, v_table, v_col);
    END LOOP;
    EXECUTE format('ANALYZE %I.%I', i.schema_name, v_table);
    EXECUTE format('CREATE TRIGGER sealed_rows BEFORE INSERT OR UPDATE OR DELETE ON %I.%I FOR EACH STATEMENT EXECUTE FUNCTION public.dr_index_reject_write()', i.schema_name, v_table);
    EXECUTE format('CREATE TRIGGER sealed_truncate BEFORE TRUNCATE ON %I.%I FOR EACH STATEMENT EXECUTE FUNCTION public.dr_index_reject_write()', i.schema_name, v_table);
  END LOOP;

  -- reading roles: SELECT and nothing else, whatever the default privileges gave
  EXECUTE format('REVOKE ALL ON SCHEMA %I FROM PUBLIC, anon, authenticated, service_role', i.schema_name);
  EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA %I FROM PUBLIC, anon, authenticated, service_role', i.schema_name);
  EXECUTE format('GRANT USAGE ON SCHEMA %I TO anon, authenticated, service_role, campfire_reader', i.schema_name);
  EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA %I TO anon, authenticated, service_role, campfire_reader', i.schema_name);
  -- the owner: a role nobody logs in as
  EXECUTE format('ALTER SCHEMA %I OWNER TO campfire_release_owner', i.schema_name);
  FOR t IN SELECT value FROM jsonb_array_elements(i.tables) LOOP
    EXECUTE format('ALTER TABLE %I.%I OWNER TO campfire_release_owner', i.schema_name, t->>'name');
  END LOOP;

  UPDATE dr_index_schemas SET state = 'sealed', sealed_at = now() WHERE tag = p_tag AND kind = p_kind;
  RETURN jsonb_build_object('tag', p_tag, 'schema', i.schema_name, 'data_model', i.data_model, 'rows', v_counts);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_index_seal"(text, text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_purge_release (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '300s'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
  n_members bigint; n_lines bigint; n_phot bigint; n_spectra bigint; n_objects bigint; n_exports bigint;
  n_targets bigint; n_slines bigint; n_bands bigint; n_nircam bigint; n_fields bigint;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'no release %', p_tag;
  END IF;
  IF r.state IN ('published', 'withdrawn', 'retired') THEN
    RAISE EXCEPTION 'release % is %; a published DR is never purged (withdraw hides it, bytes stay)', p_tag, r.state;
  END IF;
  IF r.state = 'freezing' AND r.freeze_started_at > now() - interval '1 hour' THEN
    RAISE EXCEPTION 'release % is freezing (started %); wait for it to finish or fail', p_tag, r.freeze_started_at;
  END IF;
  -- An export run still building a file would upload it after the prefix is
  -- deleted, and nothing would name it again. A builder claims under this
  -- same release-row lock, so once the purge commits no new claim is
  -- possible; a claim older than the 10-minute takeover window is dead.
  IF EXISTS (SELECT 1 FROM dr_exports x WHERE x.tag = p_tag AND x.state = 'building'
              AND x.claimed_at > now() - interval '10 minutes') THEN
    RAISE EXCEPTION 'release % is being exported (a build claim is live); wait for `campfire dr export` to finish', p_tag;
  END IF;
  -- likewise an archive run: it would upload archive objects no row names (P4c)
  IF r.archive_claim IS NOT NULL AND r.archive_claimed_at > now() - interval '10 minutes' THEN
    RAISE EXCEPTION 'release % is being archived (a claim is live); wait for `campfire dr archive` to finish', p_tag;
  END IF;
  PERFORM dr_cron_unschedule(p_tag);
  DELETE FROM dr_manifest         WHERE tag = p_tag; GET DIAGNOSTICS n_members = ROW_COUNT;
  DELETE FROM dr_lines   WHERE tag = p_tag; GET DIAGNOSTICS n_slines = ROW_COUNT;
  DELETE FROM dr_line_fits        WHERE tag = p_tag; GET DIAGNOSTICS n_lines = ROW_COUNT;
  DELETE FROM dr_photometry WHERE tag = p_tag; GET DIAGNOSTICS n_bands = ROW_COUNT;
  DELETE FROM dr_catalog_matches       WHERE tag = p_tag; GET DIAGNOSTICS n_phot = ROW_COUNT;
  DELETE FROM dr_spectra          WHERE tag = p_tag; GET DIAGNOSTICS n_spectra = ROW_COUNT;
  DELETE FROM dr_targets          WHERE tag = p_tag; GET DIAGNOSTICS n_targets = ROW_COUNT;
  DELETE FROM dr_objects          WHERE tag = p_tag; GET DIAGNOSTICS n_objects = ROW_COUNT;
  DELETE FROM dr_nircam_images    WHERE tag = p_tag; GET DIAGNOSTICS n_nircam = ROW_COUNT;
  DELETE FROM dr_fields           WHERE tag = p_tag; GET DIAGNOSTICS n_fields = ROW_COUNT;
  DELETE FROM dr_filter_options   WHERE tag = p_tag;
  DELETE FROM dr_exports          WHERE tag = p_tag; GET DIAGNOSTICS n_exports = ROW_COUNT;
  PERFORM dr_index_drop_internal(p_tag);      -- its index schema goes with it
  DELETE FROM dr_releases         WHERE tag = p_tag;
  INSERT INTO deploy_events (actor, action, affected_count, metadata)
  VALUES (auth.uid(), 'delete', n_spectra::int,
          jsonb_build_object('dr_tag', p_tag, 'purge', true, 'state_before', r.state,
                             'rows', jsonb_build_object('spectra', n_spectra, 'objects', n_objects,
                               'line_fits', n_lines, 'photometry', n_phot, 'manifest', n_members,
                               'targets', n_targets, 'spectrum_lines', n_slines, 'photometry_bands', n_bands,
                               'nircam_images', n_nircam, 'fields', n_fields,
                               'exports', n_exports)));
  RETURN jsonb_build_object('tag', p_tag, 'state_before', r.state,
                            'deleted', jsonb_build_object('spectra', n_spectra, 'objects', n_objects,
                              'line_fits', n_lines, 'photometry', n_phot, 'manifest', n_members,
                              'targets', n_targets, 'spectrum_lines', n_slines, 'photometry_bands', n_bands,
                              'nircam_images', n_nircam, 'fields', n_fields,
                              'exports', n_exports));
END;
$function$;

ALTER TABLE "public"."dr_index_schemas"
  ADD CONSTRAINT "dr_index_schemas_tag_fkey" FOREIGN KEY (TAG) REFERENCES public.dr_releases(TAG);

CREATE VIEW "public"."releases" AS  SELECT r.tag,
        CASE r.scope
            WHEN 'nirspec'::text THEN 'spectroscopy'::text
            WHEN 'nircam'::text THEN 'imaging'::text
            ELSE NULL::text
        END AS collection,
    r.field,
    r.version_label AS version,
    r.state,
    r.doi,
    r.published_at,
    i.data_model,
    i.schema_name
   FROM (public.dr_releases r
     LEFT JOIN public.dr_index_schemas i ON (((i.tag = r.tag) AND (i.kind = 'release'::text) AND (i.state = 'sealed'::text))))
  WHERE (r.state = ANY (ARRAY['published'::text, 'retired'::text]));

CREATE POLICY "admin_select_dr_index_schemas" ON "public"."dr_index_schemas"
  FOR SELECT
  TO "authenticated"
  USING (( SELECT public.is_admin() AS is_admin));

COMMENT ON FUNCTION "public"."dr_index_begin"(text, text, text, jsonb, jsonb) IS 'Create the index schema of a data release (rel_<tag>) and its empty tables from the columns the release''s files declare. Followed by dr_index_load per batch of rows and dr_index_seal. A load that stopped halfway is started over; a sealed index must be dropped first (dr_index_drop). Admin only; spectroscopy releases with a bundle.';

COMMENT ON FUNCTION "public"."dr_index_drop"(text, text) IS 'Drop the index schema of a data release (to rebuild it from the release''s files). Admin only.';

COMMENT ON FUNCTION "public"."dr_index_load"(text, text, text, jsonb) IS 'Insert a batch of rows (a JSON array of objects keyed by column name) into a table of a release index being loaded. Admin only.';

COMMENT ON FUNCTION "public"."dr_index_seal"(text, text) IS 'Seal the index schema of a data release after its rows are loaded: row counts checked against the files'' declarations, keys and join indexes added, writes rejected by trigger, the schema owned by campfire_release_owner, SELECT granted to anon, authenticated, service_role and campfire_reader. Admin only.';

COMMENT ON TABLE "public"."dr_index_schemas" IS 'Index schemas of data releases: one row per release and kind with the schema name (rel_<tag>), the data model, the load state (loading, sealed) and what it was loaded from. Written only by the dr_index_* functions; admin-only. Readers use the public.releases view.';

COMMENT ON VIEW "public"."releases" IS 'Public registry of CAMPFIRE data releases: tag, collection (spectroscopy, imaging), field, version, state (published, retired), DOI, and for a spectroscopy release the data model and the schema that holds its tables (SELECT * FROM <schema_name>.objects).';

GRANT EXECUTE ON FUNCTION "public"."dr_index_begin"(text, text, text, jsonb, jsonb) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_index_begin"(text, text, text, jsonb, jsonb) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_begin"(text, text, text, jsonb, jsonb) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_begin"(text, text, text, jsonb, jsonb) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_index_drop"(text, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_index_drop"(text, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_drop"(text, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_drop"(text, text) TO "service_role";

REVOKE ALL ON FUNCTION "public"."dr_index_drop_internal"(text, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_drop_internal"(text, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_drop_internal"(text, text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_index_load"(text, text, text, jsonb) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_index_load"(text, text, text, jsonb) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_load"(text, text, text, jsonb) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_load"(text, text, text, jsonb) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_index_reject_write"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_index_reject_write"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_reject_write"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_reject_write"() TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_index_schema_name"(text, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_index_schema_name"(text, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_schema_name"(text, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_schema_name"(text, text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_index_seal"(text, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_index_seal"(text, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_seal"(text, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_seal"(text, text) TO "service_role";

REVOKE ALL ON TABLE "public"."dr_index_schemas" FROM "authenticated";

GRANT SELECT ON TABLE "public"."dr_index_schemas" TO "authenticated";

REVOKE ALL ON TABLE "public"."dr_index_schemas" FROM "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."dr_index_schemas" TO "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."dr_index_schemas" TO "service_role";

REVOKE ALL ON TABLE "public"."releases" FROM "anon";

GRANT SELECT ON TABLE "public"."releases" TO "anon";

REVOKE ALL ON TABLE "public"."releases" FROM "authenticated";

GRANT SELECT ON TABLE "public"."releases" TO "authenticated";

GRANT SELECT ON TABLE "public"."releases" TO "campfire_reader";

REVOKE ALL ON TABLE "public"."releases" FROM "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."releases" TO "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."releases" TO "service_role";

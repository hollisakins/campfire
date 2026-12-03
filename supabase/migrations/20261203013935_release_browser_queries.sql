SET lock_timeout = '5s';
SET statement_timeout = '60s';

SET local check_function_bodies = off;

DROP VIEW "public"."releases";

DROP FUNCTION "public"."release_query"(text, text, jsonb, text, text, integer, jsonb, boolean);

CREATE OR REPLACE FUNCTION public.dr_query_schema_listed (
  p_schema text
)
  RETURNS boolean
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT EXISTS (
    SELECT 1 FROM dr_index_schemas i JOIN dr_releases r ON r.tag = i.tag
    WHERE i.schema_name = p_schema AND i.state = 'sealed' AND r.state IN ('published', 'retired'));
$function$;

REVOKE ALL ON FUNCTION "public"."dr_query_schema_listed"(text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_schema_query (
  p_schema    text,
  p_table     text,
  p_tree      jsonb,
  p_sort      text,
  p_direction text,
  p_limit     integer,
  p_after     jsonb,
  p_count     boolean,
  p_offset    integer
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  wl jsonb;
  cols jsonb;
  v_key text[];
  v_keytypes text[];
  v_sort text;
  v_sort_type text;
  v_desc boolean := lower(COALESCE(p_direction, 'asc')) = 'desc';
  v_where text := 'true';
  v_page text := 'true';
  v_order text;
  v_keyrow text;
  v_keylit text;
  v_s jsonb;
  v_rows jsonb;
  v_last jsonb;
  v_total bigint;
  v_more boolean;
  v_offset integer := COALESCE(p_offset, 0);
  i integer;
BEGIN
  IF p_schema IS NULL OR p_schema !~ '^(rel|snap)_[a-z0-9_]+$' OR NOT public.dr_query_schema_listed(p_schema) THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: not a release schema';
  END IF;
  IF lower(COALESCE(p_direction, 'asc')) NOT IN ('asc', 'desc') THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: direction is asc or desc';
  END IF;
  IF p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 1000 THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: limit is between 1 and 1000';
  END IF;
  IF v_offset NOT BETWEEN 0 AND 1000000 THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: offset is between 0 and 1000000';
  END IF;
  wl := public.release_query_whitelist(p_schema);
  cols := wl -> p_table;
  IF p_table IS NULL OR cols IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: no table %s', COALESCE(p_table, '(null)'));
  END IF;

  -- the table's key: the tie-break of every sort
  SELECT array_agg(a.attname::text ORDER BY k.ord), array_agg(cols ->> a.attname ORDER BY k.ord) INTO v_key, v_keytypes
  FROM pg_index x
  CROSS JOIN LATERAL unnest(x.indkey) WITH ORDINALITY AS k(attnum, ord)
  JOIN pg_attribute a ON a.attrelid = x.indrelid AND a.attnum = k.attnum
  WHERE x.indrelid = format('%I.%I', p_schema, p_table)::regclass AND x.indisprimary;
  IF v_key IS NULL OR array_position(v_keytypes, NULL) IS NOT NULL THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: table %s has no key to page by', p_table);
  END IF;
  v_sort := COALESCE(NULLIF(p_sort, ''), v_key[1]);
  v_sort_type := cols ->> v_sort;
  IF v_sort_type IS NULL OR v_sort_type NOT IN ('num', 'int', 'text', 'bool', 'bits', 'ts') THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: %s cannot be sorted by %s', p_table, v_sort);
  END IF;

  IF p_tree IS NOT NULL AND p_tree <> 'null'::jsonb THEN
    IF jsonb_typeof(p_tree) <> 'object' OR length(p_tree::text) > 20000 THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: the tree is a JSON object of at most 20 kB';
    END IF;
    v_where := public.catalog_query_node_sql(CASE WHEN p_tree ? 'and' OR p_tree ? 'or' THEN p_tree - 'v' ELSE p_tree END,
                                             p_table, 'r', 'rel:' || p_schema, 0, 1, NULL);
  END IF;

  v_keyrow := (SELECT string_agg(format('r.%I', k), ', ' ORDER BY ord) FROM unnest(v_key) WITH ORDINALITY AS k(k, ord));
  v_order := format('r.%I %s NULLS LAST, %s', v_sort, CASE WHEN v_desc THEN 'DESC' ELSE 'ASC' END, v_keyrow);

  -- the page after a cursor {"s": <sort value or null>, "k": [key values]}
  IF p_after IS NOT NULL AND p_after <> 'null'::jsonb THEN
    IF jsonb_typeof(p_after) <> 'object' OR jsonb_typeof(p_after -> 'k') IS DISTINCT FROM 'array'
       OR jsonb_array_length(p_after -> 'k') <> array_length(v_key, 1) THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: not a cursor of this query';
    END IF;
    v_keylit := '';
    FOR i IN 1 .. array_length(v_key, 1) LOOP
      v_keylit := v_keylit || CASE WHEN i > 1 THEN ', ' ELSE '' END
                  || public.catalog_query_literal(p_after -> 'k' -> (i - 1), CASE v_keytypes[i] WHEN 'bits' THEN 'int' ELSE v_keytypes[i] END);
    END LOOP;
    v_s := p_after -> 's';
    IF v_s IS NULL OR jsonb_typeof(v_s) = 'null' THEN
      v_page := format('(r.%I IS NULL AND (%s) > (%s))', v_sort, v_keyrow, v_keylit);
    ELSE
      v_page := format('(r.%1$I %2$s %3$s OR (r.%1$I = %3$s AND (%4$s) > (%5$s)) OR r.%1$I IS NULL)',
                       v_sort, CASE WHEN v_desc THEN '<' ELSE '>' END,
                       public.catalog_query_literal(v_s, CASE v_sort_type WHEN 'bits' THEN 'int' ELSE v_sort_type END),
                       v_keyrow, v_keylit);
    END IF;
  END IF;

  EXECUTE format(
    'SELECT COALESCE(jsonb_agg(q.j ORDER BY q.n), ''[]''::jsonb) FROM ('
    '  SELECT to_jsonb(r) AS j, row_number() OVER (ORDER BY %3$s) AS n FROM %1$I.%2$I r WHERE (%4$s) AND %5$s ORDER BY %3$s LIMIT %6$s OFFSET %7$s) q',
    p_schema, p_table, v_order, v_where, v_page, p_limit + 1, v_offset) INTO v_rows;
  v_more := jsonb_array_length(v_rows) > p_limit;
  IF v_more THEN v_rows := v_rows - p_limit; END IF;
  v_last := v_rows -> (jsonb_array_length(v_rows) - 1);
  IF COALESCE(p_count, false) THEN
    EXECUTE format('SELECT count(*) FROM %I.%I r WHERE (%s)', p_schema, p_table, v_where) INTO v_total;
  END IF;
  RETURN jsonb_build_object(
    'rows', v_rows,
    'next', CASE WHEN v_more THEN jsonb_build_object('s', v_last -> v_sort,
                                                      'k', (SELECT jsonb_agg(v_last -> k ORDER BY ord) FROM unnest(v_key) WITH ORDINALITY AS k(k, ord))) END,
    'total', v_total);
EXCEPTION
  WHEN data_exception THEN
    IF SQLSTATE = '22023' THEN RAISE; END IF;
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: invalid value: ' || SQLERRM;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_schema_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_snapshot_schema (
  p_tag text
)
  RETURNS text
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT i.schema_name
  FROM dr_index_schemas i
  JOIN dr_releases r ON r.tag = i.tag
  WHERE i.tag = p_tag AND i.kind = 'snapshot' AND i.state = 'sealed' AND r.state IN ('published', 'retired');
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_schema"(text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.release_query (
  p_tag       text,
  p_table     text,
  p_tree      jsonb   DEFAULT NULL::jsonb,
  p_sort      text    DEFAULT NULL::text,
  p_direction text    DEFAULT 'asc'::text,
  p_limit     integer DEFAULT 50,
  p_after     jsonb   DEFAULT NULL::jsonb,
  p_count     boolean DEFAULT false,
  p_offset    integer DEFAULT 0
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '8s'
  AS $function$
DECLARE
  v_schema text;
BEGIN
  SELECT r.schema_name INTO v_schema FROM public.releases r WHERE r.tag = p_tag;
  IF v_schema IS NULL THEN RETURN NULL; END IF;
  RETURN public.dr_schema_query(v_schema, p_table, p_tree, p_sort, p_direction, p_limit, p_after, p_count, p_offset);
END;
$function$;

CREATE OR REPLACE FUNCTION public.release_query_correlations (
  p_schema text
)
  RETURNS jsonb
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT CASE (SELECT i.data_model FROM dr_index_schemas i WHERE i.schema_name = p_schema)
    WHEN 'spectroscopy/1' THEN $j${
      "objects": {
        "spectra":    "{T:spectra} {c} WHERE {c}.object_id = {p}.object_id",
        "lines":      "{T:lines} {c} JOIN {T:spectra} {c}_s ON {c}_s.spectrum_id = {c}.spectrum_id WHERE {c}_s.object_id = {p}.object_id",
        "line_fits":  "{T:line_fits} {c} JOIN {T:spectra} {c}_s ON {c}_s.spectrum_id = {c}.spectrum_id WHERE {c}_s.object_id = {p}.object_id",
        "photometry": "{T:photometry} {c} WHERE {c}.object_id = {p}.object_id",
        "files":      "{T:files} {c} JOIN {T:spectra} {c}_s ON {c}_s.spectrum_name = {c}.spectrum_name WHERE {c}_s.object_id = {p}.object_id"
      },
      "spectra": {
        "objects":    "{T:objects} {c} WHERE {c}.object_id = {p}.object_id",
        "lines":      "{T:lines} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
        "line_fits":  "{T:line_fits} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
        "photometry": "{T:photometry} {c} WHERE {c}.object_id = {p}.object_id",
        "files":      "{T:files} {c} WHERE {c}.spectrum_name = {p}.spectrum_name"
      },
      "lines": {
        "spectra":    "{T:spectra} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
        "line_fits":  "{T:line_fits} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
        "objects":    "{T:objects} {c} JOIN {T:spectra} {c}_s ON {c}_s.object_id = {c}.object_id WHERE {c}_s.spectrum_id = {p}.spectrum_id"
      },
      "line_fits": {
        "spectra":    "{T:spectra} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
        "lines":      "{T:lines} {c} WHERE {c}.spectrum_id = {p}.spectrum_id"
      },
      "photometry": {
        "objects":    "{T:objects} {c} WHERE {c}.object_id = {p}.object_id"
      },
      "files": {
        "spectra":    "{T:spectra} {c} WHERE {c}.spectrum_name = {p}.spectrum_name"
      }
    }$j$::jsonb
    WHEN 'workspace/1' THEN (
      SELECT jsonb_object_agg(e.key, e.value - 'object_list_members')
      FROM jsonb_each(public.catalog_query_correlations()) e
      WHERE e.key <> 'object_list_members')
    ELSE '{}'::jsonb END;
$function$;

CREATE OR REPLACE FUNCTION public.release_query_whitelist (
  p_schema text
)
  RETURNS jsonb
  LANGUAGE sql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  WITH own AS (
    SELECT c.relname::text AS tbl,
           jsonb_object_agg(a.attname,
             CASE WHEN (c.relname, a.attname) IN (('spectra', 'dq_flags'), ('lines', 'flags')) THEN 'bits'
                  WHEN a.atttypid IN ('bigint'::regtype, 'integer'::regtype, 'smallint'::regtype) THEN 'int'
                  WHEN a.atttypid IN ('double precision'::regtype, 'real'::regtype, 'numeric'::regtype) THEN 'num'
                  WHEN a.atttypid = 'boolean'::regtype THEN 'bool'
                  WHEN a.atttypid = 'timestamptz'::regtype THEN 'ts'
                  WHEN a.atttypid = 'text[]'::regtype THEN 'text[]'
                  ELSE 'text' END) AS cols
    FROM pg_class c
    JOIN pg_namespace ns ON ns.oid = c.relnamespace
    JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
    WHERE ns.nspname = p_schema AND p_schema ~ '^(rel|snap)_[a-z0-9_]+$' AND c.relkind = 'r'
      AND a.atttypid IN ('bigint'::regtype, 'integer'::regtype, 'smallint'::regtype, 'double precision'::regtype,
                         'real'::regtype, 'numeric'::regtype, 'boolean'::regtype, 'timestamptz'::regtype,
                         'text'::regtype, 'text[]'::regtype)
    GROUP BY c.relname
  ),
  live AS (
    SELECT w.key AS tbl, w.value AS cols FROM jsonb_each(public.catalog_query_whitelist()) w
  )
  SELECT COALESCE(jsonb_object_agg(o.tbl,
           CASE WHEN p_schema LIKE 'snap\_%' AND l.tbl IS NOT NULL
                THEN (SELECT COALESCE(jsonb_object_agg(c.key, c.value), '{}'::jsonb)
                      FROM jsonb_each(l.cols) c WHERE o.cols ? c.key OR EXISTS (
                        SELECT 1 FROM pg_attribute a
                        WHERE a.attrelid = format('%I.%I', p_schema, o.tbl)::regclass AND a.attname = c.key
                          AND a.attnum > 0 AND NOT a.attisdropped))
                ELSE o.cols END), '{}'::jsonb)
  FROM own o LEFT JOIN live l ON l.tbl = o.tbl;
$function$;

CREATE OR REPLACE FUNCTION public.release_summary (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '8s'
  AS $function$
DECLARE
  v_schema text;
  v_has_programs boolean;
  v_has_observations boolean;
  v_out jsonb;
BEGIN
  SELECT r.schema_name INTO v_schema FROM public.releases r WHERE r.tag = p_tag;
  IF v_schema IS NULL THEN RETURN NULL; END IF;
  v_has_programs := to_regclass(format('%I.programs', v_schema)) IS NOT NULL;
  v_has_observations := to_regclass(format('%I.observations', v_schema)) IS NOT NULL;
  EXECUTE format($q$
    WITH s AS (
      SELECT program_slug, observation, field, grating, target_name, file_size, crds_context, cfpipe_version, jwst_version, reduced_at
      FROM %1$I.spectra
    ),
    obs AS (
      SELECT s.observation, min(s.program_slug) AS program_slug, min(s.field) AS field,
             array_agg(DISTINCT s.grating ORDER BY s.grating) AS gratings,
             count(DISTINCT s.target_name) AS target_count, count(*) AS spectrum_count,
             COALESCE(sum(s.file_size), 0) AS total_size_bytes,
             max(s.crds_context) AS crds_context, max(s.cfpipe_version) AS cfpipe_version,
             max(s.jwst_version) AS jwst_version, max(s.reduced_at) AS reduced_at
      FROM s GROUP BY s.observation
    ),
    prog AS (
      SELECT s.program_slug, count(DISTINCT s.target_name) AS target_count,
             array_agg(DISTINCT s.grating ORDER BY s.grating) AS gratings,
             array_agg(DISTINCT s.field ORDER BY s.field) AS fields,
             array_agg(DISTINCT s.observation ORDER BY s.observation) AS observations,
             max(s.reduced_at) AS last_reduced_at
      FROM s GROUP BY s.program_slug
    )
    SELECT jsonb_build_object(
      'programs', (SELECT COALESCE(jsonb_agg(jsonb_build_object(
          'slug', p.program_slug, 'target_count', p.target_count, 'gratings', p.gratings, 'fields', p.fields,
          'observations', p.observations, 'n_observations', cardinality(p.observations),
          'last_reduced_at', p.last_reduced_at) || %2$s ORDER BY p.program_slug), '[]'::jsonb) FROM prog p %3$s),
      'observations', (SELECT COALESCE(jsonb_agg(jsonb_build_object(
          'observation', o.observation, 'program_slug', o.program_slug, 'field', o.field, 'gratings', o.gratings,
          'target_count', o.target_count, 'spectrum_count', o.spectrum_count, 'total_size_bytes', o.total_size_bytes,
          'crds_context', o.crds_context, 'cfpipe_version', o.cfpipe_version, 'jwst_version', o.jwst_version,
          'reduced_at', o.reduced_at) || %4$s ORDER BY o.observation), '[]'::jsonb) FROM obs o %5$s),
      'fields', (SELECT COALESCE(jsonb_agg(DISTINCT s.field), '[]'::jsonb) FROM s),
      'gratings', (SELECT COALESCE(jsonb_agg(DISTINCT s.grating), '[]'::jsonb) FROM s),
      'bands', (SELECT COALESCE(jsonb_agg(left(a.attname, -5) ORDER BY a.attname), '[]'::jsonb)
                FROM pg_attribute a
                WHERE a.attrelid = to_regclass(%6$L) AND a.attnum > 0 AND NOT a.attisdropped AND a.attname LIKE '%%\_flux'),
      'totals', jsonb_build_object(
          'n_programs', (SELECT count(*) FROM prog), 'n_observations', (SELECT count(*) FROM obs),
          'n_objects', (SELECT count(*) FROM %1$I.objects),
          'n_targets', (SELECT count(DISTINCT target_name) FROM s), 'n_spectra', (SELECT count(*) FROM s),
          'total_size_bytes', (SELECT COALESCE(sum(file_size), 0) FROM s),
          'latest_cfpipe_version', (SELECT max(cfpipe_version) FROM s))
    )$q$,
    v_schema,
    CASE WHEN v_has_programs THEN '(to_jsonb(pt) - ''program_slug'')' ELSE '''{}''::jsonb' END,
    CASE WHEN v_has_programs THEN format('LEFT JOIN %I.programs pt ON pt.program_slug = p.program_slug', v_schema) ELSE '' END,
    CASE WHEN v_has_observations THEN '(to_jsonb(ot) - ''observation'' - ''program_slug'' - ''field'' - ''gratings'')' ELSE '''{}''::jsonb' END,
    CASE WHEN v_has_observations THEN format('LEFT JOIN %I.observations ot ON ot.observation = o.observation', v_schema) ELSE '' END,
    format('%I.photometry', v_schema)
  ) INTO v_out;
  RETURN v_out;
END;
$function$;

CREATE OR REPLACE FUNCTION public.snapshot_query (
  p_tag       text,
  p_table     text,
  p_tree      jsonb   DEFAULT NULL::jsonb,
  p_sort      text    DEFAULT NULL::text,
  p_direction text    DEFAULT 'asc'::text,
  p_limit     integer DEFAULT 50,
  p_after     jsonb   DEFAULT NULL::jsonb,
  p_count     boolean DEFAULT false,
  p_offset    integer DEFAULT 0
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '8s'
  AS $function$
DECLARE
  v_schema text := public.dr_snapshot_schema(p_tag);
BEGIN
  IF v_schema IS NULL THEN RETURN NULL; END IF;
  RETURN public.dr_schema_query(v_schema, p_table, p_tree, p_sort, p_direction, p_limit, p_after, p_count, p_offset);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."snapshot_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.snapshot_summary (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '8s'
  AS $function$
DECLARE
  v_schema text := public.dr_snapshot_schema(p_tag);
  v_out jsonb;
BEGIN
  IF v_schema IS NULL THEN RETURN NULL; END IF;
  EXECUTE format($q$
    WITH s AS (
      SELECT sp.program_slug, sp.observation, t.field, sp.grating, sp.target_id, sp.file_size,
             sp.crds_context, sp.cfpipe_version, sp.jwst_version, sp.reduced_at
      FROM %1$I.spectra sp JOIN %1$I.targets t ON t.target_id = sp.target_id
    ),
    obs AS (
      SELECT s.observation, min(s.program_slug) AS program_slug, min(s.field) AS field,
             array_agg(DISTINCT s.grating ORDER BY s.grating) AS gratings,
             count(DISTINCT s.target_id) AS target_count, count(*) AS spectrum_count,
             COALESCE(sum(s.file_size), 0) AS total_size_bytes,
             max(s.crds_context) AS crds_context, max(s.cfpipe_version) AS cfpipe_version,
             max(s.jwst_version) AS jwst_version, max(s.reduced_at) AS reduced_at
      FROM s GROUP BY s.observation
    ),
    prog AS (
      SELECT s.program_slug, count(DISTINCT s.target_id) AS target_count,
             array_agg(DISTINCT s.grating ORDER BY s.grating) AS gratings,
             array_agg(DISTINCT s.field ORDER BY s.field) AS fields,
             array_agg(DISTINCT s.observation ORDER BY s.observation) AS observations,
             max(s.reduced_at) AS last_reduced_at
      FROM s GROUP BY s.program_slug
    )
    SELECT jsonb_build_object(
      'programs', (SELECT COALESCE(jsonb_agg(jsonb_build_object(
          'slug', p.program_slug, 'target_count', p.target_count, 'gratings', p.gratings, 'fields', p.fields,
          'observations', p.observations, 'n_observations', cardinality(p.observations),
          'last_reduced_at', p.last_reduced_at, 'program_name', pt.program_name, 'pi_name', pt.pi_name,
          'description', pt.description, 'cycle', pt.cycle, 'is_public', pt.is_public,
          'jwst_program_ids', (SELECT COALESCE(jsonb_agg(DISTINCT ot.jwst_program_id), '[]'::jsonb)
                               FROM %1$I.observations ot
                               WHERE ot.program_slug = p.program_slug AND ot.name = ANY(p.observations) AND ot.jwst_program_id IS NOT NULL))
          ORDER BY p.program_slug), '[]'::jsonb)
        FROM prog p LEFT JOIN %1$I.programs pt ON pt.slug = p.program_slug),
      'observations', (SELECT COALESCE(jsonb_agg(jsonb_build_object(
          'observation', o.observation, 'program_slug', o.program_slug, 'field', o.field, 'gratings', o.gratings,
          'target_count', o.target_count, 'spectrum_count', o.spectrum_count, 'total_size_bytes', o.total_size_bytes,
          'crds_context', o.crds_context, 'cfpipe_version', o.cfpipe_version, 'jwst_version', o.jwst_version,
          'reduced_at', o.reduced_at, 'jwst_program_id', ot.jwst_program_id, 'pointings', ot.pointings,
          'n_pointings', CASE WHEN jsonb_typeof(ot.pointings) = 'array' THEN jsonb_array_length(ot.pointings) END)
          ORDER BY o.observation), '[]'::jsonb)
        FROM obs o LEFT JOIN %1$I.observations ot ON ot.name = o.observation),
      'fields', (SELECT COALESCE(jsonb_agg(DISTINCT s.field), '[]'::jsonb) FROM s),
      'gratings', (SELECT COALESCE(jsonb_agg(DISTINCT s.grating), '[]'::jsonb) FROM s),
      'bands', (SELECT COALESCE(jsonb_agg(DISTINCT ph.band), '[]'::jsonb) FROM %1$I.photometry ph),
      'totals', jsonb_build_object(
          'n_programs', (SELECT count(*) FROM prog), 'n_observations', (SELECT count(*) FROM obs),
          'n_objects', (SELECT count(*) FROM %1$I.objects),
          'n_targets', (SELECT count(DISTINCT target_id) FROM s), 'n_spectra', (SELECT count(*) FROM s),
          'total_size_bytes', (SELECT COALESCE(sum(file_size), 0) FROM s),
          'latest_cfpipe_version', (SELECT max(cfpipe_version) FROM s))
    )$q$, v_schema) INTO v_out;
  RETURN v_out;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."snapshot_summary"(text) FROM PUBLIC, "anon";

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
    i.schema_name,
    (EXISTS ( SELECT 1
           FROM public.dr_index_schemas s
          WHERE ((s.tag = r.tag) AND (s.kind = 'snapshot'::text) AND (s.state = 'sealed'::text)))) AS has_snapshot
   FROM (public.dr_releases r
     LEFT JOIN public.dr_index_schemas i ON (((i.tag = r.tag) AND (i.kind = 'release'::text) AND (i.state = 'sealed'::text))))
  WHERE (r.state = ANY (ARRAY['published'::text, 'retired'::text]));

COMMENT ON FUNCTION "public"."release_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) IS 'Rows of one table of a published data release ({"rows", "next", "total"}), filtered by a predicate tree over the release''s own tables and columns, sorted by a column of the table (missing values last, the key breaking ties) and keyset-paged ("next" goes back as p_after). Public: a release is the same for every reader. NULL when the tag is not a published release with a schema; 22023 for anything its columns do not allow.';

COMMENT ON FUNCTION "public"."release_summary"(text) IS 'Programs, observations, fields, gratings, photometry bands and totals of a published data release, counted from the release''s own tables. Public. NULL when the tag is not a published release with a schema.';

COMMENT ON FUNCTION "public"."snapshot_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) IS 'release_query over a release''s snapshot: the whole frozen catalog, proprietary programs included, in the live catalog''s tables and columns. Runs as the caller, so each account reads the programs it may read today. NULL when the release has no snapshot.';

COMMENT ON FUNCTION "public"."snapshot_summary"(text) IS 'release_summary for a release''s snapshot, counted under the caller''s row rules: the programs, observations and counts this account may read. NULL when the release has no snapshot.';

COMMENT ON VIEW "public"."releases" IS 'Public registry of CAMPFIRE data releases: tag, collection (spectroscopy, imaging), field, version, state (published, retired), DOI, and for a spectroscopy release the data model and the schema that holds its tables (SELECT * FROM <schema_name>.objects); has_snapshot says whether signed-in members can also browse the frozen catalog of every program.';

GRANT EXECUTE ON FUNCTION "public"."dr_query_schema_listed"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_query_schema_listed"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_query_schema_listed"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_query_schema_listed"(text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_schema_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_schema_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_schema_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_schema_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_schema"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_schema"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_schema"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_schema"(text) TO "service_role";

REVOKE ALL ON FUNCTION "public"."release_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION "public"."release_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) TO "anon", "authenticated";

REVOKE ALL ON FUNCTION "public"."release_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."release_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."release_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) TO "service_role";

REVOKE ALL ON FUNCTION "public"."release_summary"(text) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION "public"."release_summary"(text) TO "anon", "authenticated";

REVOKE ALL ON FUNCTION "public"."release_summary"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."release_summary"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."release_summary"(text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."snapshot_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."snapshot_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."snapshot_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."snapshot_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."snapshot_summary"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."snapshot_summary"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."snapshot_summary"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."snapshot_summary"(text) TO "service_role";

REVOKE ALL ON TABLE "public"."releases" FROM "anon";

GRANT SELECT ON TABLE "public"."releases" TO "anon";

REVOKE ALL ON TABLE "public"."releases" FROM "authenticated";

GRANT SELECT ON TABLE "public"."releases" TO "authenticated";

GRANT SELECT ON TABLE "public"."releases" TO "campfire_reader";

REVOKE ALL ON TABLE "public"."releases" FROM "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."releases" TO "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."releases" TO "service_role";

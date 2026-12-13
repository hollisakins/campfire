SET lock_timeout = '5s';
SET statement_timeout = '60s';
SET local check_function_bodies = off;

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
  v_sort_expr text;
  v_sort_col text;
  v_plan jsonb;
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
  v_from text;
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
  v_plan := public.dr_schema_sort_sql(p_schema, p_table, v_sort);
  v_sort_expr := v_plan ->> 'expr';
  v_sort_col := v_plan ->> 'column';      -- NULL: a related table's value
  v_sort_type := cols ->> v_sort_col;

  IF p_tree IS NOT NULL AND p_tree <> 'null'::jsonb THEN
    IF jsonb_typeof(p_tree) <> 'object' OR length(p_tree::text) > 20000 THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: the tree is a JSON object of at most 20 kB';
    END IF;
    v_where := public.catalog_query_node_sql(CASE WHEN p_tree ? 'and' OR p_tree ? 'or' THEN p_tree - 'v' ELSE p_tree END,
                                             p_table, 'r', 'rel:' || p_schema, 0, 1, NULL);
  END IF;

  v_keyrow := (SELECT string_agg(format('r.%I', k), ', ' ORDER BY ord) FROM unnest(v_key) WITH ORDINALITY AS k(k, ord));
  v_order := format('%s %s NULLS LAST, %s', v_sort_expr, CASE WHEN v_desc THEN 'DESC' ELSE 'ASC' END, v_keyrow);

  -- the page after a cursor {"s": <sort value or null>, "k": [key values]}
  IF p_after IS NOT NULL AND p_after <> 'null'::jsonb THEN
    IF v_sort_col IS NULL THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: a sort by a related value pages by offset, not by cursor';
    END IF;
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
      v_page := format('(r.%I IS NULL AND (%s) > (%s))', v_sort_col, v_keyrow, v_keylit);
    ELSE
      v_page := format('(r.%1$I %2$s %3$s OR (r.%1$I = %3$s AND (%4$s) > (%5$s)) OR r.%1$I IS NULL)',
                       v_sort_col, CASE WHEN v_desc THEN '<' ELSE '>' END,
                       public.catalog_query_literal(v_s, CASE v_sort_type WHEN 'bits' THEN 'int' ELSE v_sort_type END),
                       v_keyrow, v_keylit);
    END IF;
  END IF;

  -- a snapshot's objects: the columns the caller may select (the scoped ones
  -- come back through dr_snapshot_scope_objects, for the page only)
  v_from := format('%I.%I', p_schema, p_table);
  IF p_schema LIKE 'snap\_%' AND p_table = 'objects' THEN
    v_from := format('(SELECT %s FROM %I.objects)',
                     (SELECT string_agg(format('%I', a.attname), ', ' ORDER BY a.attnum) FROM pg_attribute a
                       WHERE a.attrelid = format('%I.objects', p_schema)::regclass AND a.attnum > 0 AND NOT a.attisdropped
                         AND NOT (a.attname = ANY (public.dr_snapshot_scoped_columns()))),
                     p_schema);
  END IF;
  EXECUTE format(
    'SELECT COALESCE(jsonb_agg(q.j ORDER BY q.n), ''[]''::jsonb) FROM ('
    '  SELECT to_jsonb(r) AS j, row_number() OVER (ORDER BY %3$s) AS n FROM %1$s r WHERE (%4$s) AND %5$s ORDER BY %3$s LIMIT %6$s OFFSET %7$s) q',
    v_from, NULL, v_order, v_where, v_page, p_limit + 1, v_offset) INTO v_rows;
  IF p_schema LIKE 'snap\_%' AND p_table = 'objects' THEN
    v_rows := public.dr_snapshot_scope_objects(p_schema, v_rows);
  END IF;
  v_more := jsonb_array_length(v_rows) > p_limit;
  IF v_more THEN v_rows := v_rows - p_limit; END IF;
  v_last := v_rows -> (jsonb_array_length(v_rows) - 1);
  IF COALESCE(p_count, false) THEN
    EXECUTE format('SELECT count(*) FROM %I.%I r WHERE (%s)', p_schema, p_table, v_where) INTO v_total;
  END IF;
  RETURN jsonb_build_object(
    'rows', v_rows,
    'next', CASE WHEN v_more AND v_sort_col IS NOT NULL THEN jsonb_build_object('s', v_last -> v_sort_col,
                                                      'k', (SELECT jsonb_agg(v_last -> k ORDER BY ord) FROM unnest(v_key) WITH ORDINALITY AS k(k, ord))) END,
    'total', v_total);
EXCEPTION
  WHEN data_exception THEN
    IF SQLSTATE = '22023' THEN RAISE; END IF;
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: invalid value: ' || SQLERRM;
END;
$function$;

CREATE OR REPLACE FUNCTION public.dr_snapshot_scope_objects (
  p_schema text,
  p_rows   jsonb
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  v_public text[];
  v_slugs text[];
  v_out jsonb;
BEGIN
  IF p_rows IS NULL OR jsonb_array_length(p_rows) = 0 THEN RETURN p_rows; END IF;
  IF p_schema !~ '^snap_[a-z0-9_]+$' OR NOT public.dr_query_schema_listed(p_schema) THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: not a snapshot schema';
  END IF;
  EXECUTE format('SELECT COALESCE(array_agg(program_slug), ''{}''::text[])
                    FROM (SELECT program_slug FROM %I.spectra GROUP BY program_slug HAVING bool_and(is_public)) t', p_schema)
    INTO v_public;
  v_slugs := public.readable_program_slugs(v_public);
  EXECUTE format($q$
    SELECT COALESCE(jsonb_agg(
             r.j || CASE WHEN full_read THEN
                      jsonb_build_object('programs', o.programs, 'evidence_programs', o.evidence_programs,
                        'observations', o.observations, 'gratings', o.gratings, 'n_targets', o.n_targets,
                        'n_spectra', o.n_spectra, 'max_snr', o.max_snr, 'max_exposure_time', o.max_exposure_time,
                        'redshift_auto_spectrum_id', o.redshift_auto_spectrum_id,
                        'reviewed_spectrum_ids', o.reviewed_spectrum_ids, 'search_text', o.search_text)
                    ELSE
                      jsonb_build_object('programs', a.programs,
                        'evidence_programs', ARRAY(SELECT p FROM unnest(o.evidence_programs) p WHERE p = ANY ($1)),
                        'observations', a.observations, 'gratings', a.gratings, 'n_targets', a.n_targets,
                        'n_spectra', a.n_spectra, 'max_snr', a.max_snr, 'max_exposure_time', a.max_exposure_time,
                        'redshift_auto_spectrum_id', CASE WHEN EXISTS (
                            SELECT 1 FROM %1$I.spectra s WHERE s.spectrum_id = o.redshift_auto_spectrum_id
                              AND s.program_slug = ANY ($1) AND s.deploy_status = 'published')
                          THEN o.redshift_auto_spectrum_id END,
                        'reviewed_spectrum_ids', CASE WHEN o.reviewed_spectrum_ids IS NOT NULL THEN ARRAY(
                            SELECT v FROM unnest(o.reviewed_spectrum_ids) v
                             WHERE EXISTS (SELECT 1 FROM %1$I.spectra s WHERE s.spectrum_id = v
                                             AND s.program_slug = ANY ($1) AND s.deploy_status = 'published')
                             ORDER BY v) END,
                        'search_text', NULL)
                    END
             ORDER BY r.n), '[]'::jsonb)
      FROM jsonb_array_elements($2) WITH ORDINALITY AS r(j, n)
      JOIN %1$I.objects o ON o.object_id = (r.j ->> 'object_id')::integer
      CROSS JOIN LATERAL (SELECT (public.is_admin() OR (o.programs <@ $1 AND o.evidence_programs <@ $1)) AS full_read) f
      LEFT JOIN LATERAL %1$I.object_scoped_aggregates(o.object_id, $1, false) a ON NOT f.full_read
    $q$, p_schema) INTO v_out USING v_slugs, p_rows;
  RETURN v_out;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_scope_objects"(text, jsonb) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_snapshot_scoped_columns()
  RETURNS text[]
  LANGUAGE sql
  IMMUTABLE
  AS $function$
  SELECT ARRAY['programs', 'evidence_programs', 'observations', 'gratings', 'n_targets', 'n_spectra',
               'max_snr', 'max_exposure_time', 'redshift_auto_spectrum_id', 'reviewed_spectrum_ids', 'search_text'];
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_scoped_columns"() FROM PUBLIC, "anon";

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
  v_public text[];
  v_body text;
  -- "not a share-link account" and "a program the caller may read"
  c_member text;
  c_slugs text;
  c_admin constant text := '(SELECT public.is_admin())';
BEGIN
  SELECT * INTO i FROM dr_index_schemas WHERE tag = p_tag AND kind = 'snapshot' FOR UPDATE;
  IF NOT FOUND OR i.state <> 'loading' THEN
    RAISE EXCEPTION 'release % has no snapshot being loaded', p_tag;
  END IF;
  -- A snapshot keeps the visibility of its freeze: the programs public then
  -- (dr_public_programs' rule, every frozen spectrum of the program public,
  -- read from the snapshot's own frozen spectra so a snapshot restored from
  -- its dump seals the same) are every account's; a program proprietary then
  -- stays its members' (and admins'), even once the live program is public.
  -- Someone without membership reads the same snapshot every time; a program
  -- made public later reaches everyone through the next release. Membership
  -- is read at the request. The list is written into the policies.
  EXECUTE format('SELECT COALESCE(array_agg(program_slug ORDER BY program_slug), ''{}''::text[])
                    FROM (SELECT program_slug FROM %I.spectra GROUP BY program_slug HAVING bool_and(is_public)) t',
                 i.schema_name) INTO v_public;
  c_slugs := format('(SELECT public.readable_program_slugs(%L::text[]))', v_public);
  -- a snapshot is for the accounts that can read proprietary data in it
  -- (dr_snapshot_readable: admins, members of a program proprietary at the
  -- freeze); every table's rule starts with it, so nothing of a snapshot,
  -- shutters included, is read by anyone else
  c_member := format('((SELECT NOT public.is_link_account()) AND (SELECT public.dr_snapshot_readable(%L)))', p_tag);
  IF (SELECT array_agg(x->>'name' ORDER BY x->>'name') FROM jsonb_array_elements(i.tables) x)
     IS DISTINCT FROM ARRAY['catalog_matches', 'line_fits', 'lines', 'manifest', 'objects', 'observations',
                            'photometry', 'programs', 'shutters', 'spectra', 'targets'] THEN
    RAISE EXCEPTION 'the snapshot of % does not hold the eleven catalog tables', p_tag;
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
        AND a.attname IN ('object_id', 'target_id', 'spectrum_id', 'object_name', 'target_name', 'spectrum_name',
                          'fit_object_name', 'match_id', 'program_slug', 'observation', 'storage_key')
        AND a.attname IS DISTINCT FROM v_key[1]
      ORDER BY a.attnum
    LOOP
      EXECUTE format('CREATE INDEX ON %I.%I (%I)', i.schema_name, v_table, v_col);
    END LOOP;
    IF v_table = 'objects' THEN
      EXECUTE format('CREATE INDEX ON %I.objects USING gin (evidence_programs)', i.schema_name);
    END IF;
  END LOOP;

  -- row-level rules: each table's policy is the live table's read rule
  -- (policies.sql: select_spectra_by_access and its siblings), with parents
  -- looked up inside this schema and the programs public at the freeze
  FOR src IN
    SELECT * FROM (VALUES
      ('spectra',   format('%s AND program_slug = ANY(%s::text[]) AND (deploy_status = ''published'' OR %s)', c_member, c_slugs, c_admin)),
      ('targets',   format('%s AND program_slug = ANY(%s::text[]) AND (has_published_spectrum OR %s)', c_member, c_slugs, c_admin)),
      -- the live rule tests `programs`; here it is the programs of the object's
      -- FROZEN spectra (evidence_programs). The live column also names a
      -- program whose spectra of the object were all unpublished at the
      -- freeze, none of which is in the snapshot: an account holding only
      -- that program would read an object whose every frozen spectrum is
      -- another program's.
      ('objects',   format('%s AND evidence_programs && %s AND (has_published_spectrum OR %s)', c_member, c_slugs, c_admin)),
      ('manifest',  format('%s AND (program_slug IS NULL OR program_slug = ANY(%s::text[]))', c_member, c_slugs)),
      ('line_fits', format('%s AND EXISTS (SELECT 1 FROM %I.spectra s WHERE s.spectrum_id = line_fits.spectrum_id)', c_member, i.schema_name)),
      ('lines',     format('%s AND EXISTS (SELECT 1 FROM %I.spectra s WHERE s.spectrum_id = lines.spectrum_id)', c_member, i.schema_name)),
      ('catalog_matches', format('%s AND object_id IS NOT NULL AND EXISTS (SELECT 1 FROM %I.objects o WHERE o.object_id = catalog_matches.object_id)', c_member, i.schema_name)),
      ('photometry', format('%s AND EXISTS (SELECT 1 FROM %I.catalog_matches p WHERE p.match_id = photometry.match_id)', c_member, i.schema_name)),
      ('programs',  format('%s AND program_slug = ANY(%s::text[])', c_member, c_slugs)),
      ('observations', format('%s AND program_slug = ANY(%s::text[])', c_member, c_slugs)),
      -- the live rule: no program gate of its own (every signed-in account
      -- sees where the slits were), only the publication flag
      ('shutters',  format('%s AND (has_published_spectrum OR %s)', c_member, c_admin))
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
  -- An object's lists, counts and identifiers cover every program of the
  -- freeze: a reader of some of its programs gets them scoped to the spectra
  -- they can read (dr_snapshot_scope_objects, through snapshot_query), never
  -- the stored values. So authenticated may select every column of objects
  -- but these; the scoped values are computed by the snapshot's own copy of
  -- the live catalog's object_scoped_aggregates (the same body, pointed at
  -- this schema's tables).
  EXECUTE format('REVOKE SELECT ON %I.objects FROM authenticated', i.schema_name);
  EXECUTE format('GRANT SELECT (%s) ON %I.objects TO authenticated',
                 (SELECT string_agg(format('%I', a.attname), ', ' ORDER BY a.attnum) FROM pg_attribute a
                   WHERE a.attrelid = format('%I.objects', i.schema_name)::regclass AND a.attnum > 0 AND NOT a.attisdropped
                     AND NOT (a.attname = ANY (public.dr_snapshot_scoped_columns()))),
                 i.schema_name);
  v_body := (SELECT p.prosrc FROM pg_proc p WHERE p.oid = 'public.object_scoped_aggregates(integer, text[], boolean)'::regprocedure);
  IF v_body NOT LIKE '%public.objects o%' OR v_body NOT LIKE '%public.targets t%' OR v_body NOT LIKE '%public.spectra s%' THEN
    RAISE EXCEPTION 'object_scoped_aggregates no longer reads public.objects / targets / spectra: the snapshot''s copy cannot be made';
  END IF;
  v_body := replace(replace(replace(v_body, 'public.objects ', format('%I.objects ', i.schema_name)),
                            'public.targets ', format('%I.targets ', i.schema_name)),
                    'public.spectra ', format('%I.spectra ', i.schema_name));
  EXECUTE format($f$CREATE OR REPLACE FUNCTION %I.object_scoped_aggregates(p_object_id integer, p_program_slugs text[], p_include_unpublished boolean DEFAULT false)
    RETURNS TABLE(programs text[], gratings text[], observations text[], n_targets integer, n_spectra integer,
                  max_snr double precision, max_exposure_time double precision)
    LANGUAGE sql STABLE ROWS 1 AS %L$f$, i.schema_name, v_body);
  EXECUTE format('REVOKE ALL ON FUNCTION %I.object_scoped_aggregates(integer, text[], boolean) FROM PUBLIC', i.schema_name);
  EXECUTE format('ALTER SCHEMA %I OWNER TO campfire_release_owner', i.schema_name);
  FOR t IN SELECT value FROM jsonb_array_elements(i.tables) LOOP
    EXECUTE format('ALTER TABLE %I.%I OWNER TO campfire_release_owner', i.schema_name, t->>'name');
  END LOOP;

  UPDATE dr_index_schemas SET state = 'sealed', sealed_at = now() WHERE tag = p_tag AND kind = 'snapshot';
  RETURN jsonb_build_object('tag', p_tag, 'schema', i.schema_name, 'rows', v_counts);
END;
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
      -- a snapshot's scoped columns are neither filterable nor sortable (they
      -- would match on programs the reader cannot see): not in the whitelist
      AND NOT (p_schema LIKE 'snap\_%' AND c.relname = 'objects' AND a.attname = ANY (public.dr_snapshot_scoped_columns()))
      -- a release schema's description of its own tables is read in SQL, not queried as a table
      AND NOT (p_schema LIKE 'rel\_%' AND c.relname IN ('model_tables', 'model_columns'))
      -- only a schema the registry lists as readable: any signed-in account
      -- can call this, and an unpublished or withdrawn release's schema must
      -- not answer with its tables
      AND public.dr_query_schema_listed(p_schema)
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

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_scope_objects"(text, jsonb) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_scope_objects"(text, jsonb) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_scope_objects"(text, jsonb) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_scope_objects"(text, jsonb) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_scoped_columns"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_scoped_columns"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_scoped_columns"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_scoped_columns"() TO "service_role";

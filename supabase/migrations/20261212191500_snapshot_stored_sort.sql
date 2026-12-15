SET lock_timeout = '5s';
SET statement_timeout = '60s';
SET local check_function_bodies = off;

CREATE OR REPLACE FUNCTION public.catalog_query_node_sql (
  p_node    jsonb,
  p_table   text,
  p_alias   text,
  p_catalog text,
  p_depth   integer,
  p_idx     integer,
  p_scope   jsonb   DEFAULT NULL::jsonb
)
  RETURNS text
  LANGUAGE plpgsql
  STABLE
  AS $function$
DECLARE
  wl jsonb := public.catalog_query_whitelist();
  cols jsonb;
  parts text[] := '{}';
  child jsonb;
  i integer := 0;
  v_col text;
  v_type text;
  v_op text;
  v_val jsonb;
  v_lhs text;
  v_child text;
  v_tmpl text;
  v_alias text;
  v_where text;
  v_cone jsonb;
  v_ra text; v_dec text; v_r text;
BEGIN
  IF p_depth > 6 THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: tree nested deeper than 6 levels';
  END IF;
  IF p_node IS NULL OR jsonb_typeof(p_node) <> 'object' THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: every node is a JSON object';
  END IF;
  -- a release schema ('rel:<schema>'): its own columns are the whitelist
  IF p_catalog LIKE 'rel:%' THEN
    wl := public.release_query_whitelist(substr(p_catalog, 5));
  END IF;
  cols := wl -> p_table;
  IF cols IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: unknown table %s', p_table);
  END IF;

  -- group ---------------------------------------------------------------
  IF p_node ? 'and' OR p_node ? 'or' THEN
    child := COALESCE(p_node -> 'and', p_node -> 'or');
    IF jsonb_typeof(child) <> 'array' OR jsonb_array_length(child) = 0 THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: a group is a non-empty array of nodes';
    END IF;
    IF jsonb_array_length(child) > 50 THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: at most 50 nodes in a group';
    END IF;
    FOR v_val IN SELECT jsonb_array_elements(child) LOOP
      i := i + 1;
      parts := array_append(parts, public.catalog_query_node_sql(v_val, p_table, p_alias, p_catalog, p_depth + 1, i, p_scope));
    END LOOP;
    RETURN '(' || array_to_string(parts, CASE WHEN p_node ? 'and' THEN ' AND ' ELSE ' OR ' END) || ')';
  END IF;

  -- cone ----------------------------------------------------------------
  IF p_node ? 'cone' THEN
    IF NOT (cols ? 'ra' AND cols ? 'dec') THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: %s has no sky position for a cone', p_table);
    END IF;
    v_cone := p_node -> 'cone';
    v_ra := public.catalog_query_literal(v_cone -> 'ra', 'num');
    v_dec := public.catalog_query_literal(v_cone -> 'dec', 'num');
    v_r := public.catalog_query_literal(v_cone -> 'radius', 'num');
    IF (v_cone ->> 'radius')::double precision <= 0 OR (v_cone ->> 'radius')::double precision > 10 THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: cone radius must be in (0, 10] degrees';
    END IF;
    -- a box pre-filter the index can use, then the Haversine cut decides
    -- (periodic in RA by construction). The RA half-width is the exact one of
    -- a small circle, asin(sin r / cos dec) (the 1/cos(dec) stretch the list
    -- RPCs use under-reaches for wide cones away from the equator; Codex on
    -- #659), dropped where the cone reaches a pole, and the box is repeated
    -- one turn either side so a cone straddling RA = 0 keeps both edges.
    RETURN format(
      '((ABS(%2$s) + %3$s >= 90 '
      'OR %1$I.ra BETWEEN (%4$s - %5$s) AND (%4$s + %5$s) '
      'OR %1$I.ra BETWEEN (%4$s - 360 - %5$s) AND (%4$s - 360 + %5$s) '
      'OR %1$I.ra BETWEEN (%4$s + 360 - %5$s) AND (%4$s + 360 + %5$s)) '
      'AND %1$I.dec BETWEEN (%2$s - %3$s) AND (%2$s + %3$s) '
      'AND 2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(%1$I.dec - %2$s) / 2), 2) + COS(RADIANS(%2$s)) * COS(RADIANS(%1$I.dec)) * POWER(SIN(RADIANS(%1$I.ra - %4$s) / 2), 2)))) <= %3$s)',
      p_alias, v_dec, v_r, v_ra,
      format('DEGREES(ASIN(LEAST(1, SIN(RADIANS(%s)) / GREATEST(COS(RADIANS(%s)), 1e-6))))', v_r, v_dec));
  END IF;

  -- exists --------------------------------------------------------------
  IF p_node ? 'exists' THEN
    v_child := p_node ->> 'exists';
    v_tmpl := CASE WHEN p_catalog LIKE 'rel:%' THEN public.release_query_correlations(substr(p_catalog, 5))
                   ELSE public.catalog_query_correlations() END -> p_table ->> v_child;
    IF v_tmpl IS NULL THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: %s has no %s to test', p_table, COALESCE(v_child, '(missing)'));
    END IF;
    v_alias := format('x%s_%s', p_depth, p_idx);
    v_tmpl := replace(replace(v_tmpl, '{c}', v_alias), '{p}', p_alias);
    -- table tokens: the live base tables, or the tables of a release schema
    v_tmpl := regexp_replace(v_tmpl, '\{T:([a-z_]+)\}',
                CASE WHEN p_catalog LIKE 'rel:%' THEN format('%I', substr(p_catalog, 5)) || '.\1'
                     ELSE 'public.\1' END, 'g');
    v_where := '';
    IF p_node ? 'where' THEN
      child := p_node -> 'where';
      IF jsonb_typeof(child) <> 'array' THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: "where" is an array of nodes';
      END IF;
      IF jsonb_array_length(child) > 0 THEN
        v_where := ' AND ' || public.catalog_query_node_sql(jsonb_build_object('and', child), v_child, v_alias, p_catalog, p_depth + 1, 1, p_scope);
      END IF;
    END IF;
    RETURN format('%sEXISTS (SELECT 1 FROM %s%s%s)',
                  CASE WHEN COALESCE((p_node ->> 'not')::boolean, false) THEN 'NOT ' ELSE '' END,
                  v_tmpl, public.catalog_query_scope_sql(v_child, v_alias, p_catalog, p_scope), v_where);
  END IF;

  -- predicate -----------------------------------------------------------
  IF NOT (p_node ? 'col' AND p_node ? 'op') THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: unrecognised node %s', left(p_node::text, 200));
  END IF;
  v_col := p_node ->> 'col';
  IF position('.' in v_col) > 0 THEN
    IF split_part(v_col, '.', 1) <> p_table THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: %s is not a column of %s', v_col, p_table);
    END IF;
    v_col := split_part(v_col, '.', 2);
  END IF;
  v_type := cols ->> v_col;
  IF v_type IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: %s has no column %s', p_table, v_col);
  END IF;
  v_op := p_node ->> 'op';
  v_val := p_node -> 'v';
  v_lhs := format('%I.%I', p_alias, v_col);

  -- a snapshot's stored-value column (dr_snapshot_stored_columns), which the
  -- caller cannot read: the objects whose stored value satisfies the
  -- predicate. A row matches the one exactly when it matches the other (the
  -- tree negates no predicate). dr_snapshot_stored_match compiles the
  -- predicate itself under the alias stored_o.
  IF p_catalog LIKE 'rel:snap\_%' AND p_table = 'objects' AND p_alias <> 'stored_o'
     AND v_col = ANY (public.dr_snapshot_stored_columns()) THEN
    RETURN format('%I.object_id = ANY (%L::integer[])', p_alias,
                  public.dr_snapshot_stored_match(substr(p_catalog, 5), p_node)::text);
  END IF;

  IF v_op = 'is_null' THEN RETURN v_lhs || ' IS NULL'; END IF;
  IF v_op = 'not_null' THEN RETURN v_lhs || ' IS NOT NULL'; END IF;

  CASE v_type
    WHEN 'num', 'int', 'ts' THEN
      CASE v_op
        WHEN 'eq'  THEN RETURN format('%s = %s', v_lhs, public.catalog_query_literal(v_val, v_type));
        WHEN 'neq' THEN RETURN format('%s <> %s', v_lhs, public.catalog_query_literal(v_val, v_type));
        WHEN 'gt'  THEN RETURN format('%s > %s', v_lhs, public.catalog_query_literal(v_val, v_type));
        WHEN 'gte' THEN RETURN format('%s >= %s', v_lhs, public.catalog_query_literal(v_val, v_type));
        WHEN 'lt'  THEN RETURN format('%s < %s', v_lhs, public.catalog_query_literal(v_val, v_type));
        WHEN 'lte' THEN RETURN format('%s <= %s', v_lhs, public.catalog_query_literal(v_val, v_type));
        WHEN 'between' THEN
          -- [lo, hi], either end null for open
          IF jsonb_typeof(v_val) <> 'array' OR jsonb_array_length(v_val) <> 2 THEN
            RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: between takes [lo, hi]';
          END IF;
          IF jsonb_typeof(v_val -> 0) = 'null' AND jsonb_typeof(v_val -> 1) = 'null' THEN
            RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: between needs at least one bound';
          END IF;
          IF jsonb_typeof(v_val -> 0) = 'null' THEN
            RETURN format('%s <= %s', v_lhs, public.catalog_query_literal(v_val -> 1, v_type));
          ELSIF jsonb_typeof(v_val -> 1) = 'null' THEN
            RETURN format('%s >= %s', v_lhs, public.catalog_query_literal(v_val -> 0, v_type));
          END IF;
          RETURN format('%s BETWEEN %s AND %s', v_lhs, public.catalog_query_literal(v_val -> 0, v_type), public.catalog_query_literal(v_val -> 1, v_type));
        WHEN 'in'  THEN RETURN format('%s = ANY(%s)', v_lhs, public.catalog_query_array_literal(v_val, v_type));
        WHEN 'nin' THEN RETURN format('NOT (%s = ANY(%s))', v_lhs, public.catalog_query_array_literal(v_val, v_type));
        ELSE RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: %s does not apply to %s.%s', v_op, p_table, v_col);
      END CASE;
    WHEN 'text' THEN
      CASE v_op
        WHEN 'eq'    THEN RETURN format('%s = %s', v_lhs, public.catalog_query_literal(v_val, 'text'));
        WHEN 'neq'   THEN RETURN format('%s <> %s', v_lhs, public.catalog_query_literal(v_val, 'text'));
        WHEN 'in'    THEN RETURN format('%s = ANY(%s)', v_lhs, public.catalog_query_array_literal(v_val, 'text'));
        WHEN 'nin'   THEN RETURN format('NOT (%s = ANY(%s))', v_lhs, public.catalog_query_array_literal(v_val, 'text'));
        WHEN 'ilike' THEN RETURN format('%s ILIKE %s', v_lhs, public.catalog_query_literal(v_val, 'text'));
        ELSE RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: %s does not apply to %s.%s', v_op, p_table, v_col);
      END CASE;
    WHEN 'bool' THEN
      CASE v_op
        WHEN 'eq'  THEN RETURN format('%s = %s', v_lhs, public.catalog_query_literal(v_val, 'bool'));
        WHEN 'neq' THEN RETURN format('%s <> %s', v_lhs, public.catalog_query_literal(v_val, 'bool'));
        ELSE RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: %s does not apply to %s.%s', v_op, p_table, v_col);
      END CASE;
    WHEN 'text[]', 'int[]' THEN
      CASE v_op
        WHEN 'overlaps' THEN RETURN format('%s && %s', v_lhs, public.catalog_query_array_literal(v_val, rtrim(v_type, '[]')));
        WHEN 'contains' THEN RETURN format('%s @> %s', v_lhs, public.catalog_query_array_literal(v_val, rtrim(v_type, '[]')));
        WHEN 'has'      THEN RETURN format('%s = ANY(%s)', public.catalog_query_literal(v_val, rtrim(v_type, '[]')), v_lhs);
        WHEN 'nhas'     THEN RETURN format('NOT (%s = ANY(%s))', public.catalog_query_literal(v_val, rtrim(v_type, '[]')), v_lhs);
        ELSE RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: %s does not apply to %s.%s', v_op, p_table, v_col);
      END CASE;
    WHEN 'bits' THEN
      CASE v_op
        WHEN 'anybits' THEN RETURN format('(COALESCE(%s, 0) & %s) <> 0', v_lhs, public.catalog_query_literal(v_val, 'bits'));
        WHEN 'allbits' THEN RETURN format('(COALESCE(%s, 0) & %s) = %s', v_lhs, public.catalog_query_literal(v_val, 'bits'), public.catalog_query_literal(v_val, 'bits'));
        WHEN 'nobits'  THEN RETURN format('(COALESCE(%s, 0) & %s) = 0', v_lhs, public.catalog_query_literal(v_val, 'bits'));
        WHEN 'eq'      THEN RETURN format('COALESCE(%s, 0) = %s', v_lhs, public.catalog_query_literal(v_val, 'bits'));
        ELSE RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: %s does not apply to %s.%s', v_op, p_table, v_col);
      END CASE;
    ELSE
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: unhandled type %s', v_type);
  END CASE;
END;
$function$;

CREATE OR REPLACE FUNCTION public.dr_schema_from_sql (
  p_schema text,
  p_table  text,
  p_stored text
)
  RETURNS text
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
BEGIN
  IF p_schema NOT LIKE 'snap\_%' OR p_table <> 'objects' THEN
    RETURN format('%I.%I', p_schema, p_table);
  END IF;
  RETURN format('(SELECT %s%s FROM %I.objects o%s)',
                (SELECT string_agg(format('o.%I', a.attname), ', ' ORDER BY a.attnum) FROM pg_attribute a
                  WHERE a.attrelid = format('%I.objects', p_schema)::regclass AND a.attnum > 0 AND NOT a.attisdropped
                    AND NOT (a.attname = ANY (public.dr_snapshot_scoped_columns()))),
                CASE WHEN p_stored IS NULL THEN '' ELSE ', x.k AS __stored_k' END,
                p_schema,
                CASE WHEN p_stored IS NULL THEN ''
                     ELSE format(' LEFT JOIN public.dr_snapshot_stored_rank(%L, %L) x ON x.object_id = o.object_id', p_schema, p_stored) END);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_schema_from_sql"(text, text, text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_schema_neighbors (
  p_schema    text,
  p_table     text,
  p_tree      jsonb,
  p_sort      text,
  p_direction text,
  p_name_col  text,
  p_name      text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  cols jsonb;
  v_key text[];
  v_sort text;
  v_plan jsonb;
  v_where text := 'true';
  v_order text;
  v_out jsonb;
BEGIN
  IF p_schema IS NULL OR p_schema !~ '^(rel|snap)_[a-z0-9_]+$' OR NOT public.dr_query_schema_listed(p_schema) THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: not a release schema';
  END IF;
  IF lower(COALESCE(p_direction, 'asc')) NOT IN ('asc', 'desc') THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: direction is asc or desc';
  END IF;
  cols := public.release_query_whitelist(p_schema) -> p_table;
  IF p_table IS NULL OR cols IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: no table %s', COALESCE(p_table, '(null)'));
  END IF;
  IF cols ->> p_name_col IS DISTINCT FROM 'text' THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: %s has no name column %s', p_table, COALESCE(p_name_col, '(null)'));
  END IF;
  SELECT array_agg(a.attname::text ORDER BY k.ord) INTO v_key
  FROM pg_index x
  CROSS JOIN LATERAL unnest(x.indkey) WITH ORDINALITY AS k(attnum, ord)
  JOIN pg_attribute a ON a.attrelid = x.indrelid AND a.attnum = k.attnum
  WHERE x.indrelid = format('%I.%I', p_schema, p_table)::regclass AND x.indisprimary;
  IF v_key IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: table %s has no key to page by', p_table);
  END IF;
  v_sort := COALESCE(NULLIF(p_sort, ''), v_key[1]);
  IF p_tree IS NOT NULL AND p_tree <> 'null'::jsonb THEN
    IF jsonb_typeof(p_tree) <> 'object' OR length(p_tree::text) > 20000 THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: the tree is a JSON object of at most 20 kB';
    END IF;
    v_where := public.catalog_query_node_sql(CASE WHEN p_tree ? 'and' OR p_tree ? 'or' THEN p_tree - 'v' ELSE p_tree END,
                                             p_table, 'r', 'rel:' || p_schema, 0, 1, NULL);
  END IF;
  v_plan := public.dr_schema_sort_sql(p_schema, p_table, v_sort);
  v_order := format('%s %s NULLS LAST, %s', v_plan ->> 'expr', CASE WHEN lower(COALESCE(p_direction, 'asc')) = 'desc' THEN 'DESC' ELSE 'ASC' END,
                    (SELECT string_agg(format('r.%I', k), ', ' ORDER BY ord) FROM unnest(v_key) WITH ORDINALITY AS k(k, ord)));
  EXECUTE format(
    'SELECT jsonb_build_object(''prev'', q.prev, ''next'', q.next, ''index'', q.n, ''total'', q.total) FROM ('
    '  SELECT r.%2$I AS name, lag(r.%2$I) OVER w AS prev, lead(r.%2$I) OVER w AS next, row_number() OVER w AS n, count(*) OVER () AS total'
    '  FROM %1$s r WHERE (%3$s) WINDOW w AS (ORDER BY %4$s)) q WHERE q.name = %5$L LIMIT 1',
    public.dr_schema_from_sql(p_schema, p_table, v_plan ->> 'stored'), p_name_col, v_where, v_order, p_name) INTO v_out;
  RETURN v_out;
EXCEPTION
  WHEN data_exception THEN
    IF SQLSTATE = '22023' THEN RAISE; END IF;
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: invalid value: ' || SQLERRM;
END;
$function$;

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
  -- come back through dr_snapshot_scope_objects, for the page only), and the
  -- rank a stored-value sort orders by (never returned)
  v_from := public.dr_schema_from_sql(p_schema, p_table, v_plan ->> 'stored');
  EXECUTE format(
    'SELECT COALESCE(jsonb_agg(q.j ORDER BY q.n), ''[]''::jsonb) FROM ('
    '  SELECT to_jsonb(r) - ''__stored_k'' AS j, row_number() OVER (ORDER BY %3$s) AS n FROM %1$s r WHERE (%4$s) AND %5$s ORDER BY %3$s LIMIT %6$s OFFSET %7$s) q',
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

CREATE OR REPLACE FUNCTION public.dr_schema_sort_sql (
  p_schema text,
  p_table  text,
  p_sort   text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  wl jsonb := public.release_query_whitelist(p_schema);
  m text[];
  v_tmpl text;
BEGIN
  IF p_sort !~ ':' THEN
    IF wl -> p_table ->> p_sort IS NULL OR wl -> p_table ->> p_sort NOT IN ('num', 'int', 'text', 'bool', 'bits', 'ts') THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: %s cannot be sorted by %s', p_table, p_sort);
    END IF;
    IF p_schema LIKE 'snap\_%' AND p_table = 'objects' AND p_sort = ANY (public.dr_snapshot_stored_columns()) THEN
      RETURN jsonb_build_object('expr', 'r.__stored_k', 'column', NULL, 'stored', p_sort);
    END IF;
    RETURN jsonb_build_object('expr', format('r.%I', p_sort), 'column', p_sort);
  END IF;
  m := regexp_match(p_sort, '^(max|min):([a-z_]+)\.([a-z0-9_]+)(?:/([a-z0-9_]+))?(?::([a-z0-9_]+)=(.{1,100}))?$');
  IF m IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: not a sort: %s', left(p_sort, 80));
  END IF;
  IF p_schema LIKE 'snap\_%' AND m[2] = 'objects'
     AND (m[3] = ANY (public.dr_snapshot_scoped_columns()) OR m[4] = ANY (public.dr_snapshot_scoped_columns())) THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: %s cannot be sorted by %s', p_table, p_sort);
  END IF;
  IF wl -> m[2] ->> m[3] IS NULL OR wl -> m[2] ->> m[3] NOT IN ('num', 'int') THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: %s.%s is not a number to sort by', m[2], m[3]);
  END IF;
  IF m[4] IS NOT NULL AND (wl -> m[2] ->> m[4] IS NULL OR wl -> m[2] ->> m[4] NOT IN ('num', 'int')) THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: %s.%s is not a number to divide by', m[2], m[4]);
  END IF;
  IF m[5] IS NOT NULL AND wl -> m[2] ->> m[5] IS DISTINCT FROM 'text' THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: %s.%s is not a text column', m[2], m[5]);
  END IF;
  v_tmpl := public.release_query_correlations(p_schema) -> p_table ->> m[2];
  IF v_tmpl IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: %s has no %s to sort by', p_table, m[2]);
  END IF;
  v_tmpl := replace(replace(v_tmpl, '{c}', 's0'), '{p}', 'r');
  v_tmpl := regexp_replace(v_tmpl, '\{T:([a-z_]+)\}', format('%I', p_schema) || '.\1', 'g');
  RETURN jsonb_build_object(
    'expr', format('(SELECT %s(s0.%I%s) FROM %s%s)', m[1], m[3],
                   CASE WHEN m[4] IS NULL THEN '' ELSE format(' / NULLIF(s0.%I, 0)', m[4]) END, v_tmpl,
                   CASE WHEN m[5] IS NULL THEN '' ELSE format(' AND s0.%I = %L', m[5], m[6]) END),
    'column', NULL);
END;
$function$;

CREATE OR REPLACE FUNCTION public.dr_snapshot_objects_rule (
  p_schema text
)
  RETURNS text
  LANGUAGE sql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT format('(%s) AND (%s)',
                COALESCE((SELECT string_agg(format('(%s)', p.qual), ' OR ') FROM pg_policies p
                           WHERE p.schemaname = p_schema AND p.tablename = 'objects' AND p.permissive = 'PERMISSIVE'
                             AND p.cmd IN ('SELECT', 'ALL') AND p.roles && ARRAY['authenticated', 'public']::name[]
                             AND p.qual IS NOT NULL), 'false'),
                COALESCE((SELECT string_agg(format('(%s)', p.qual), ' AND ') FROM pg_policies p
                           WHERE p.schemaname = p_schema AND p.tablename = 'objects' AND p.permissive = 'RESTRICTIVE'
                             AND p.cmd IN ('SELECT', 'ALL') AND p.roles && ARRAY['authenticated', 'public']::name[]
                             AND p.qual IS NOT NULL), 'true'));
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_objects_rule"(text) FROM PUBLIC, "anon", "authenticated";

CREATE OR REPLACE FUNCTION public.dr_snapshot_stored_columns()
  RETURNS text[]
  LANGUAGE sql
  IMMUTABLE
  AS $function$
  SELECT ARRAY['max_snr', 'max_exposure_time'];
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_stored_columns"() FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_snapshot_stored_match (
  p_schema text,
  p_node   jsonb
)
  RETURNS integer[]
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  v_col text := p_node ->> 'col';
  v_out integer[];
BEGIN
  IF p_schema IS NULL OR p_schema !~ '^snap_[a-z0-9_]+$' OR NOT public.dr_query_schema_listed(p_schema) THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: not a snapshot schema';
  END IF;
  IF v_col LIKE 'objects.%' THEN v_col := substr(v_col, 9); END IF;
  IF v_col IS NULL OR NOT (v_col = ANY (public.dr_snapshot_stored_columns())) THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: objects cannot be filtered by %s', COALESCE(v_col, '(null)'));
  END IF;
  -- (alias stored_o: catalog_query_node_sql compiles the predicate itself
  -- there, instead of calling back here)
  EXECUTE format('SELECT COALESCE(array_agg(stored_o.object_id ORDER BY stored_o.object_id), ''{}''::integer[])'
                 '  FROM %I.objects stored_o WHERE (%s) AND %s',
                 p_schema, public.dr_snapshot_objects_rule(p_schema),
                 public.catalog_query_node_sql(jsonb_build_object('col', v_col, 'op', p_node -> 'op', 'v', p_node -> 'v'),
                                               'objects', 'stored_o', 'rel:' || p_schema, 0, 1, NULL))
    INTO v_out;
  RETURN v_out;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_stored_match"(text, jsonb) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_snapshot_stored_rank (
  p_schema text,
  p_col    text
)
  RETURNS TABLE (
    object_id integer,
    k         bigint
  )
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
BEGIN
  IF p_schema IS NULL OR p_schema !~ '^snap_[a-z0-9_]+$' OR NOT public.dr_query_schema_listed(p_schema) THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: not a snapshot schema';
  END IF;
  IF p_col IS NULL OR NOT (p_col = ANY (public.dr_snapshot_stored_columns())) THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: objects cannot be sorted by %s', COALESCE(p_col, '(null)'));
  END IF;
  RETURN QUERY EXECUTE format(
    'SELECT objects.object_id, CASE WHEN objects.%1$I IS NOT NULL THEN dense_rank() OVER (ORDER BY objects.%1$I) END'
    '  FROM %2$I.objects objects WHERE %3$s',
    p_col, p_schema, public.dr_snapshot_objects_rule(p_schema));
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_stored_rank"(text, text) FROM PUBLIC, "anon";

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
      -- would match on programs the reader cannot see): not in the whitelist,
      -- except those the live whitelist names (below), the stored-value
      -- columns (dr_snapshot_stored_columns), filtered and sorted on the
      -- stored value as the live browser does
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

GRANT EXECUTE ON FUNCTION "public"."dr_schema_from_sql"(text, text, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_schema_from_sql"(text, text, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_schema_from_sql"(text, text, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_schema_from_sql"(text, text, text) TO "service_role";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_objects_rule"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_objects_rule"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_objects_rule"(text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_stored_columns"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_stored_columns"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_stored_columns"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_stored_columns"() TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_stored_match"(text, jsonb) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_stored_match"(text, jsonb) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_stored_match"(text, jsonb) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_stored_match"(text, jsonb) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_stored_rank"(text, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_stored_rank"(text, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_stored_rank"(text, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_stored_rank"(text, text) TO "service_role";

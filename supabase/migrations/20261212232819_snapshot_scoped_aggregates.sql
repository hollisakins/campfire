SET lock_timeout = '5s';
SET statement_timeout = '60s';
SET local check_function_bodies = off;

DROP FUNCTION "public"."dr_schema_from_sql"(text, text, text);

DROP FUNCTION "public"."dr_snapshot_objects_rule"(text);

DROP FUNCTION "public"."dr_snapshot_scope_objects"(text, jsonb);

DROP FUNCTION "public"."dr_snapshot_stored_columns"();

DROP FUNCTION "public"."dr_snapshot_stored_match"(text, jsonb);

DROP FUNCTION "public"."dr_snapshot_stored_rank"(text, text);

ALTER TABLE "public"."dr_index_schemas"
  ADD COLUMN "public_programs" text[];

ALTER TABLE "public"."dr_index_schemas"
  ADD COLUMN "proprietary_programs" text[];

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
  v_inner text;
  v_src text;
  v_pre text;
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

  -- a live object's max_snr / max_exposure_time is the viewer's value
  -- (object_scoped_aggregates): the stored column for every object but the
  -- few the viewer reads in part or whose stored columns lag
  -- (object_aggregate_exceptions), which are tested on their own values. The
  -- scope is the explicit one, else the caller's accessible programs (RLS
  -- path, published only). The predicate itself is compiled once on the
  -- exception alias __agg and reused on the row's.
  IF p_catalog = 'live' AND p_table = 'objects' AND p_alias <> '__agg'
     AND v_col IN ('max_snr', 'max_exposure_time') THEN
    v_inner := public.catalog_query_node_sql(p_node, p_table, '__agg', p_catalog, p_depth, p_idx, p_scope);
    -- catalog_query_objects joins the exceptions to the root as x: the root's
    -- value is then a column of the row, no per-row subquery
    IF p_alias = 'r' AND COALESCE((p_scope ->> 'exceptions_joined')::boolean, false) THEN
      -- a lower bound is also a pre-filter on the stored column, which
      -- bounds the viewer's value from above for every object but the
      -- exceptions ($17, their ids): it narrows the scan before the join
      v_pre := CASE
        WHEN v_op IN ('gt', 'gte') THEN format('r.%I %s %s', v_col, CASE v_op WHEN 'gt' THEN '>' ELSE '>=' END,
                                               public.catalog_query_literal(v_val, v_type))
        WHEN v_op = 'not_null' THEN format('r.%I IS NOT NULL', v_col)
        WHEN v_op = 'between' AND jsonb_typeof(v_val) = 'array' AND jsonb_typeof(v_val -> 0) NOT IN ('null')
          THEN format('r.%I >= %s', v_col, public.catalog_query_literal(v_val -> 0, v_type))
      END;
      RETURN CASE WHEN v_pre IS NULL THEN '' ELSE format('(%s OR r.object_id = ANY($17)) AND ', v_pre) END
             || format('(CASE WHEN x.object_id IS NULL THEN %s ELSE %s END)',
                       replace(v_inner, '__agg.', 'r.'), replace(v_inner, '__agg.', 'x.'));
    END IF;
    v_src := public.catalog_query_exceptions_sql(p_scope);
    RETURN format('((%1$s AND %2$I.object_id NOT IN (SELECT __agg.object_id FROM %3$s __agg)) OR %2$I.object_id IN (SELECT __agg.object_id FROM %3$s __agg WHERE %4$s))',
                  replace(v_inner, '__agg.', format('%I.', p_alias)), p_alias, v_src, v_inner);
  END IF;

  -- (a snapshot's objects are read through its objects_scoped view, whose
  -- aggregate columns are the viewer's: a predicate on them is a plain one)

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
  p_table  text
)
  RETURNS text
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
BEGIN
  IF p_schema LIKE 'snap\_%' AND p_table = 'objects' THEN
    IF to_regclass(format('%I.objects_scoped', p_schema)) IS NULL THEN
      RAISE EXCEPTION USING ERRCODE = '22023',
        MESSAGE = format('release_query: the snapshot %s was sealed before its objects were read as the reader''s; drop and rebuild it', p_schema);
    END IF;
    RETURN format('%I.objects_scoped', p_schema);
  END IF;
  RETURN format('%I.%I', p_schema, p_table);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_schema_from_sql"(text, text) FROM PUBLIC, "anon";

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
    public.dr_schema_from_sql(p_schema, p_table), p_name_col, v_where, v_order, p_name) INTO v_out;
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

  -- a snapshot's objects: its objects_scoped view, the reader's values
  v_from := public.dr_schema_from_sql(p_schema, p_table);
  EXECUTE format(
    'SELECT COALESCE(jsonb_agg(q.j ORDER BY q.n), ''[]''::jsonb) FROM ('
    '  SELECT to_jsonb(r) AS j, row_number() OVER (ORDER BY %2$s) AS n FROM %1$s r WHERE (%3$s) AND %4$s ORDER BY %2$s LIMIT %5$s OFFSET %6$s) q',
    v_from, v_order, v_where, v_page, p_limit + 1, v_offset) INTO v_rows;
  v_more := jsonb_array_length(v_rows) > p_limit;
  IF v_more THEN v_rows := v_rows - p_limit; END IF;
  v_last := v_rows -> (jsonb_array_length(v_rows) - 1);
  IF COALESCE(p_count, false) THEN
    EXECUTE format('SELECT count(*) FROM %s r WHERE (%s)', v_from, v_where) INTO v_total;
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
    RETURN jsonb_build_object('expr', format('r.%I', p_sort), 'column', p_sort);
  END IF;
  m := regexp_match(p_sort, '^(max|min):([a-z_]+)\.([a-z0-9_]+)(?:/([a-z0-9_]+))?(?::([a-z0-9_]+)=(.{1,100}))?$');
  IF m IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: not a sort: %s', left(p_sort, 80));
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

CREATE OR REPLACE FUNCTION public.dr_snapshot_program_slugs (
  p_tag text
)
  RETURNS text[]
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT COALESCE(
    (SELECT public.readable_program_slugs(i.public_programs)
       FROM dr_index_schemas i
      WHERE i.tag = p_tag AND i.kind = 'snapshot' AND i.state = 'sealed'
        AND public.dr_snapshot_readable(p_tag)),
    '{}'::text[]);
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_program_slugs"(text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_snapshot_readable (
  p_tag text
)
  RETURNS boolean
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  i dr_index_schemas%ROWTYPE;
BEGIN
  SELECT * INTO i FROM dr_index_schemas x WHERE x.tag = p_tag AND x.kind = 'snapshot' AND x.state = 'sealed';
  IF NOT FOUND OR i.public_programs IS NULL OR i.proprietary_programs IS NULL OR public.is_link_account() THEN
    RETURN false;
  END IF;
  IF public.is_admin() THEN
    RETURN true;
  END IF;
  RETURN public.readable_program_slugs(i.public_programs) && i.proprietary_programs;
END;
$function$;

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
  v_proprietary text[];
  v_exc text;
  v_cols text;
  -- "not a share-link account" and "a program the caller may read"
  c_member text;
  c_slugs text;
  c_admin constant text := '(SELECT public.is_admin())';
  -- the aggregate columns object_aggregate_exceptions gives the viewer's values of
  c_aggregates constant text[] := ARRAY['programs', 'gratings', 'observations', 'n_targets', 'n_spectra',
                                        'max_snr', 'max_exposure_time', 'search_text'];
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
  -- is read at the request. Both sets are recorded once, in the registry row
  -- (public_programs, proprietary_programs), and everything that reads the
  -- snapshot takes them from there (dr_snapshot_readable,
  -- dr_snapshot_program_slugs).
  EXECUTE format('SELECT COALESCE(array_agg(program_slug ORDER BY program_slug) FILTER (WHERE pub), ''{}''::text[]),
                         COALESCE(array_agg(program_slug ORDER BY program_slug) FILTER (WHERE NOT pub), ''{}''::text[])
                    FROM (SELECT program_slug, bool_and(is_public) AS pub FROM %I.spectra GROUP BY program_slug) t',
                 i.schema_name) INTO v_public, v_proprietary;
  c_slugs := format('(SELECT public.dr_snapshot_program_slugs(%L))', p_tag);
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

  -- The per-program rows of the snapshot's objects, as the live
  -- object_program_aggregates holds them in published mode (a snapshot holds
  -- only published rows), from the snapshot's own targets and spectra:
  -- refresh_object_program_aggregates' rule (a target counts when it has a
  -- published spectrum, and then only its published spectra), so a snapshot
  -- restored from its dump seals the same.
  EXECUTE format($f$
    CREATE TABLE %1$I.object_program_aggregates AS
    WITH tg AS (
      SELECT t.object_id, t.program_slug, t.observation, t.target_name
      FROM %1$I.targets t JOIN %1$I.objects o ON o.object_id = t.object_id
      WHERE t.has_published_spectrum
    ),
    tgt AS (
      SELECT tg.object_id, tg.program_slug, tg.observation, count(*)::integer AS n_targets,
             array_agg(DISTINCT tg.target_name ORDER BY tg.target_name) AS target_names
      FROM tg GROUP BY tg.object_id, tg.program_slug, tg.observation
    ),
    spc AS (
      SELECT tg.object_id, tg.program_slug, tg.observation, count(*)::integer AS n_spectra,
             max(s.signal_to_noise) AS max_snr, max(s.exposure_time) AS max_exposure_time,
             array_agg(DISTINCT s.grating ORDER BY s.grating) FILTER (WHERE s.grating IS NOT NULL) AS gratings
      FROM tg JOIN %1$I.spectra s ON s.target_name = tg.target_name
      WHERE s.deploy_status = 'published'
      GROUP BY tg.object_id, tg.program_slug, tg.observation
    )
    SELECT tgt.object_id, false AS include_unpublished, tgt.program_slug, tgt.observation,
           tgt.n_targets, COALESCE(spc.n_spectra, 0) AS n_spectra, spc.max_snr, spc.max_exposure_time,
           COALESCE(spc.gratings, '{}'::text[]) AS gratings, tgt.target_names
    FROM tgt
    LEFT JOIN spc ON spc.object_id = tgt.object_id AND spc.program_slug = tgt.program_slug
                 AND spc.observation = tgt.observation$f$, i.schema_name);
  EXECUTE format('ALTER TABLE %I.object_program_aggregates ADD PRIMARY KEY (object_id, include_unpublished, program_slug, observation)', i.schema_name);
  -- The objects whose stored columns are not what every reader of all their
  -- programs reads (refresh_object_aggregate_mismatches' test against the
  -- combination of all the rows above), plus, in a snapshot, those whose
  -- frozen-spectra programs (evidence_programs) are not the programs of those
  -- rows, or whose automatic-redshift spectrum or signed-off set names a
  -- spectrum that is not one of the object's own in the snapshot: those are
  -- read through the rows (and the identifiers cut to what the reader reads)
  -- by every reader.
  EXECUTE format($f$
    CREATE TABLE %1$I.object_aggregate_mismatches AS
    WITH b AS (
      SELECT r.object_id,
             array_agg(DISTINCT r.program_slug ORDER BY r.program_slug) AS programs,
             array_agg(DISTINCT r.observation ORDER BY r.observation) AS observations,
             sum(r.n_targets)::integer AS n_targets, sum(r.n_spectra)::integer AS n_spectra,
             max(r.max_snr) AS max_snr, max(r.max_exposure_time) AS max_exposure_time
      FROM %1$I.object_program_aggregates r GROUP BY r.object_id
    ),
    g AS (
      SELECT r.object_id, array_agg(DISTINCT x.g ORDER BY x.g) AS gratings
      FROM %1$I.object_program_aggregates r CROSS JOIN LATERAL unnest(r.gratings) AS x(g) GROUP BY r.object_id
    ),
    n AS (
      SELECT r.object_id, array_agg(DISTINCT x.n ORDER BY x.n) AS target_names
      FROM %1$I.object_program_aggregates r CROSS JOIN LATERAL unnest(r.target_names) AS x(n) GROUP BY r.object_id
    ),
    own AS (
      SELECT t.object_id, s.spectrum_id
      FROM %1$I.spectra s JOIN %1$I.targets t ON t.target_name = s.target_name
      JOIN %1$I.objects o ON o.object_id = t.object_id
      WHERE s.program_slug = ANY (o.programs)
    )
    SELECT o.object_id, false AS include_unpublished
    FROM %1$I.objects o
    LEFT JOIN b ON b.object_id = o.object_id
    LEFT JOIN g ON g.object_id = o.object_id
    LEFT JOIN n ON n.object_id = o.object_id
    WHERE NOT COALESCE(
            o.programs @> COALESCE(b.programs, '{}') AND o.programs <@ COALESCE(b.programs, '{}')
        AND o.gratings @> COALESCE(g.gratings, '{}') AND o.gratings <@ COALESCE(g.gratings, '{}')
        AND o.observations @> COALESCE(b.observations, '{}') AND o.observations <@ COALESCE(b.observations, '{}')
        AND o.n_targets = COALESCE(b.n_targets, 0)
        AND o.n_spectra = COALESCE(b.n_spectra, 0)
        AND o.max_snr IS NOT DISTINCT FROM b.max_snr
        AND o.max_exposure_time IS NOT DISTINCT FROM b.max_exposure_time
        AND o.search_text IS NOT DISTINCT FROM
            public.object_search_text(o.object_name, n.target_names, b.programs, b.observations)
        AND o.evidence_programs @> COALESCE(b.programs, '{}') AND o.evidence_programs <@ COALESCE(b.programs, '{}')
        AND (o.redshift_auto_spectrum_id IS NULL OR EXISTS (
              SELECT 1 FROM own WHERE own.object_id = o.object_id AND own.spectrum_id = o.redshift_auto_spectrum_id))
        AND NOT EXISTS (
              SELECT 1 FROM unnest(o.reviewed_spectrum_ids) v
              WHERE NOT EXISTS (SELECT 1 FROM own WHERE own.object_id = o.object_id AND own.spectrum_id = v)),
          false)$f$, i.schema_name);
  EXECUTE format('ALTER TABLE %I.object_aggregate_mismatches ADD PRIMARY KEY (object_id, include_unpublished)', i.schema_name);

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
      ('shutters',  format('%s AND (has_published_spectrum OR %s)', c_member, c_admin)),
      -- the per-program rows: the live rule of object_program_aggregates, a
      -- program's rows read like its targets (a share link reads none of a
      -- snapshot); the mismatches name object ids only, as live
      ('object_program_aggregates', format('%s AND program_slug = ANY(%s::text[]) AND (NOT include_unpublished OR %s)', c_member, c_slugs, c_admin)),
      ('object_aggregate_mismatches', c_member)
    ) AS v(name, rule)
  LOOP
    EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY', i.schema_name, src.name);
    EXECUTE format('CREATE POLICY member_select ON %I.%I FOR SELECT TO authenticated USING (%s)', i.schema_name, src.name, src.rule);
    EXECUTE format('ANALYZE %I.%I', i.schema_name, src.name);
    EXECUTE format('CREATE TRIGGER sealed_rows BEFORE INSERT OR UPDATE OR DELETE ON %I.%I FOR EACH STATEMENT EXECUTE FUNCTION public.dr_index_reject_write()', i.schema_name, src.name);
    EXECUTE format('CREATE TRIGGER sealed_truncate BEFORE TRUNCATE ON %I.%I FOR EACH STATEMENT EXECUTE FUNCTION public.dr_index_reject_write()', i.schema_name, src.name);
  END LOOP;

  -- objects_scoped: the snapshot's objects as the reader reads them, the way
  -- the live lists read objects (objects_scoped): the stored columns, except
  -- for the reader's exceptions (object_aggregate_exceptions over this
  -- schema's rows, computed once per statement and hash-joined), whose
  -- aggregate columns are the combination of the rows of the programs they
  -- read, whose frozen-spectra programs are cut to those, and whose
  -- identifiers are cut to the spectra they read. Every query of a snapshot's
  -- objects (dr_schema_query, dr_schema_neighbors, the tree's exists over
  -- objects) reads it, so sorts, filters, search, cursors and the rows
  -- themselves all carry the reader's values. The exceptions are a copy of
  -- the live function's body, pointed at this schema, with the caller's
  -- programs for its argument and an object read by its frozen spectra'
  -- programs, as the objects rule here reads it; the seal stops if the live
  -- body is no longer what the copy expects. The view runs as its owner (the
  -- tables' owner, so no row rule applies under it): it states the objects
  -- rule itself, and only its own tables are read inside it. security_barrier
  -- keeps a caller's predicate from running before that rule.
  v_exc := (SELECT p.prosrc FROM pg_proc p WHERE p.oid = 'public.object_aggregate_exceptions(text[], boolean)'::regprocedure);
  IF pg_get_function_result('public.object_aggregate_exceptions(text[], boolean)'::regprocedure)
       <> 'TABLE(object_id integer, programs text[], gratings text[], observations text[], n_targets integer, n_spectra integer, max_snr double precision, max_exposure_time double precision, search_text text)'
     OR (length(v_exc) - length(replace(v_exc, 'o.programs && p_program_slugs', ''))) / length('o.programs && p_program_slugs') <> 3
     OR v_exc NOT LIKE '%FROM public.objects o%' OR v_exc NOT LIKE '%JOIN public.objects o%'
     OR v_exc NOT LIKE '%FROM public.object_aggregate_mismatches m%' OR v_exc NOT LIKE '%FROM public.object_program_aggregates a%' THEN
    RAISE EXCEPTION 'object_aggregate_exceptions is no longer the body the snapshot''s copy is made from (its result, its object test or its tables changed): update dr_snapshot_seal_internal';
  END IF;
  v_exc := replace(v_exc, 'o.programs && p_program_slugs', 'o.evidence_programs && p_program_slugs');
  v_exc := replace(replace(replace(v_exc,
             'public.objects o', format('%I.objects o', i.schema_name)),
             'public.object_aggregate_mismatches m', format('%I.object_aggregate_mismatches m', i.schema_name)),
             'public.object_program_aggregates a', format('%I.object_program_aggregates a', i.schema_name));
  v_exc := regexp_replace(v_exc, '\mp_program_slugs\M', c_slugs, 'g');
  v_exc := regexp_replace(v_exc, '\mp_include_unpublished\M', 'false', 'g');
  v_exc := rtrim(v_exc, E' \t\n;');
  IF v_exc ~ '\mpublic\.(objects|object_program_aggregates|object_aggregate_mismatches|targets|spectra)\M' OR v_exc ~ '\mp_[a-z_]+\M' THEN
    RAISE EXCEPTION 'object_aggregate_exceptions reads a live table or an argument the snapshot''s copy does not replace: update dr_snapshot_seal_internal';
  END IF;
  IF EXISTS (SELECT 1 FROM unnest(public.dr_snapshot_scoped_columns()) c
             WHERE NOT (c = ANY (c_aggregates || ARRAY['evidence_programs', 'redshift_auto_spectrum_id', 'reviewed_spectrum_ids']))) THEN
    RAISE EXCEPTION 'a scoped column of a snapshot''s objects has no reader''s value in objects_scoped: update dr_snapshot_seal_internal';
  END IF;
  SELECT string_agg(CASE
           WHEN a.attname = ANY (c_aggregates) THEN format('CASE WHEN x.object_id IS NULL THEN o.%1$I ELSE x.%1$I END AS %1$I', a.attname)
           WHEN a.attname = 'evidence_programs' THEN format(
             'CASE WHEN x.object_id IS NULL THEN o.evidence_programs ELSE ARRAY(SELECT u.p FROM unnest(o.evidence_programs) WITH ORDINALITY AS u(p, k) WHERE u.p = ANY (%s::text[]) ORDER BY u.k) END AS evidence_programs', c_slugs)
           WHEN a.attname = 'redshift_auto_spectrum_id' THEN format(
             'CASE WHEN x.object_id IS NULL OR EXISTS (SELECT 1 FROM %I.spectra s WHERE s.spectrum_id = o.redshift_auto_spectrum_id AND s.program_slug = ANY (%s::text[])) THEN o.redshift_auto_spectrum_id END AS redshift_auto_spectrum_id',
             i.schema_name, c_slugs)
           WHEN a.attname = 'reviewed_spectrum_ids' THEN format(
             'CASE WHEN x.object_id IS NULL OR o.reviewed_spectrum_ids IS NULL THEN o.reviewed_spectrum_ids ELSE ARRAY(SELECT u.v FROM unnest(o.reviewed_spectrum_ids) WITH ORDINALITY AS u(v, k) WHERE EXISTS (SELECT 1 FROM %I.spectra s WHERE s.spectrum_id = u.v AND s.program_slug = ANY (%s::text[])) ORDER BY u.k) END AS reviewed_spectrum_ids',
             i.schema_name, c_slugs)
           ELSE format('o.%I', a.attname) END, ', ' ORDER BY a.attnum)
    INTO v_cols
  FROM pg_attribute a
  WHERE a.attrelid = format('%I.objects', i.schema_name)::regclass AND a.attnum > 0 AND NOT a.attisdropped;
  EXECUTE format('CREATE VIEW %1$I.objects_scoped WITH (security_barrier) AS SELECT %2$s FROM %1$I.objects o'
                 ' LEFT JOIN (%3$s) x(object_id, programs, gratings, observations, n_targets, n_spectra, max_snr, max_exposure_time, search_text)'
                 ' ON x.object_id = o.object_id WHERE %4$s',
                 i.schema_name, v_cols, v_exc,
                 format('%s AND o.evidence_programs && %s AND (o.has_published_spectrum OR %s)', c_member, c_slugs, c_admin));
  EXECUTE format('COMMENT ON VIEW %I.objects_scoped IS %L', i.schema_name,
                 'The snapshot''s objects as the reader reads them: aggregate columns, frozen-spectra programs and spectrum identifiers scoped to the programs the reader can read (the live lists'' objects_scoped). Every query of the snapshot''s objects reads this.');

  EXECUTE format('REVOKE ALL ON SCHEMA %I FROM PUBLIC, anon, authenticated, service_role', i.schema_name);
  EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA %I FROM PUBLIC, anon, authenticated, service_role', i.schema_name);
  EXECUTE format('GRANT USAGE ON SCHEMA %I TO authenticated, service_role', i.schema_name);
  EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA %I TO authenticated, service_role', i.schema_name);
  -- An object's stored lists, counts and identifiers cover every program of
  -- the freeze: authenticated selects every column of the table but these,
  -- and reads them through objects_scoped.
  EXECUTE format('REVOKE SELECT ON %I.objects FROM authenticated', i.schema_name);
  EXECUTE format('GRANT SELECT (%s) ON %I.objects TO authenticated',
                 (SELECT string_agg(format('%I', a.attname), ', ' ORDER BY a.attnum) FROM pg_attribute a
                   WHERE a.attrelid = format('%I.objects', i.schema_name)::regclass AND a.attnum > 0 AND NOT a.attisdropped
                     AND NOT (a.attname = ANY (public.dr_snapshot_scoped_columns()))),
                 i.schema_name);
  EXECUTE format('ALTER SCHEMA %I OWNER TO campfire_release_owner', i.schema_name);
  FOR v_table IN SELECT x->>'name' FROM jsonb_array_elements(i.tables) x
                 UNION ALL SELECT unnest(ARRAY['object_program_aggregates', 'object_aggregate_mismatches']) LOOP
    EXECUTE format('ALTER TABLE %I.%I OWNER TO campfire_release_owner', i.schema_name, v_table);
  END LOOP;
  EXECUTE format('ALTER VIEW %I.objects_scoped OWNER TO campfire_release_owner', i.schema_name);

  UPDATE dr_index_schemas SET state = 'sealed', sealed_at = now(), public_programs = v_public, proprietary_programs = v_proprietary
   WHERE tag = p_tag AND kind = 'snapshot';
  RETURN jsonb_build_object('tag', p_tag, 'schema', i.schema_name, 'rows', v_counts);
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
  -- (a schema that is not readable answers as an unknown one: {})
  SELECT CASE (SELECT i.data_model FROM dr_index_schemas i JOIN dr_releases r ON r.tag = i.tag
               WHERE i.schema_name = p_schema AND i.state = 'sealed' AND r.state IN ('published', 'retired'))
    WHEN 'spectroscopy/1' THEN $j${
      "objects": {
        "spectra":         "{T:spectra} {c} WHERE {c}.object_id = {p}.object_id",
        "lines":           "{T:lines} {c} JOIN {T:spectra} {c}_s ON {c}_s.spectrum_id = {c}.spectrum_id WHERE {c}_s.object_id = {p}.object_id",
        "line_fits":       "{T:line_fits} {c} JOIN {T:spectra} {c}_s ON {c}_s.spectrum_id = {c}.spectrum_id WHERE {c}_s.object_id = {p}.object_id",
        "catalog_matches": "{T:catalog_matches} {c} WHERE {c}.object_id = {p}.object_id",
        "photometry":      "{T:photometry} {c} WHERE {c}.object_id = {p}.object_id",
        "photometry_wide": "{T:photometry_wide} {c} WHERE {c}.object_id = {p}.object_id",
        "photometry_pz":   "{T:photometry_pz} {c} WHERE {c}.object_id = {p}.object_id",
        "files":           "{T:files} {c} JOIN {T:spectra} {c}_s ON {c}_s.spectrum_name = {c}.spectrum_name WHERE {c}_s.object_id = {p}.object_id"
      },
      "spectra": {
        "objects":         "{T:objects} {c} WHERE {c}.object_id = {p}.object_id",
        "lines":           "{T:lines} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
        "line_fits":       "{T:line_fits} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
        "catalog_matches": "{T:catalog_matches} {c} WHERE {c}.object_id = {p}.object_id",
        "photometry":      "{T:photometry} {c} WHERE {c}.object_id = {p}.object_id",
        "photometry_wide": "{T:photometry_wide} {c} WHERE {c}.object_id = {p}.object_id",
        "files":           "{T:files} {c} WHERE {c}.spectrum_name = {p}.spectrum_name"
      },
      "lines": {
        "spectra":         "{T:spectra} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
        "line_fits":       "{T:line_fits} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
        "objects":         "{T:objects} {c} JOIN {T:spectra} {c}_s ON {c}_s.object_id = {c}.object_id WHERE {c}_s.spectrum_id = {p}.spectrum_id"
      },
      "line_fits": {
        "spectra":         "{T:spectra} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
        "lines":           "{T:lines} {c} WHERE {c}.spectrum_id = {p}.spectrum_id"
      },
      "catalog_matches": {
        "objects":         "{T:objects} {c} WHERE {c}.object_id = {p}.object_id",
        "photometry":      "{T:photometry} {c} WHERE {c}.match_id = {p}.match_id",
        "photometry_wide": "{T:photometry_wide} {c} WHERE {c}.match_id = {p}.match_id",
        "photometry_pz":   "{T:photometry_pz} {c} WHERE {c}.match_id = {p}.match_id"
      },
      "photometry": {
        "objects":         "{T:objects} {c} WHERE {c}.object_id = {p}.object_id",
        "catalog_matches": "{T:catalog_matches} {c} WHERE {c}.match_id = {p}.match_id",
        "photometry_bands": "{T:photometry_bands} {c} JOIN {T:catalog_matches} {c}_m ON {c}_m.catalog_name = {c}.catalog_name WHERE {c}_m.match_id = {p}.match_id AND {c}.band = {p}.band"
      },
      "photometry_wide": {
        "objects":         "{T:objects} {c} WHERE {c}.object_id = {p}.object_id",
        "catalog_matches": "{T:catalog_matches} {c} WHERE {c}.match_id = {p}.match_id"
      },
      "photometry_bands": {
        "photometry":      "{T:photometry} {c} JOIN {T:catalog_matches} {c}_m ON {c}_m.match_id = {c}.match_id WHERE {c}_m.catalog_name = {p}.catalog_name AND {c}.band = {p}.band"
      },
      "photometry_pz": {
        "objects":         "{T:objects} {c} WHERE {c}.object_id = {p}.object_id",
        "catalog_matches": "{T:catalog_matches} {c} WHERE {c}.match_id = {p}.match_id"
      },
      "files": {
        "spectra":         "{T:spectra} {c} WHERE {c}.spectrum_name = {p}.spectrum_name"
      }
    }$j$::jsonb
    -- (a snapshot's objects are joined through its objects_scoped view: the
    -- reader's values, the table's aggregate columns not being theirs)
    WHEN 'workspace/1' THEN (
      SELECT jsonb_object_agg(e.key, replace((e.value - 'object_list_members')::text, '{T:objects}', '{T:objects_scoped}')::jsonb)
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
      -- a snapshot's per-program rows are read inside its objects_scoped view only
      AND NOT (p_schema LIKE 'snap\_%' AND c.relname IN ('object_program_aggregates', 'object_aggregate_mismatches'))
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
                     -- a snapshot's objects are the reader's (objects_scoped): the
                     -- counts sort as the live list sorts them, and the search
                     -- blob is what the live list's search reads
                     || CASE WHEN o.tbl = 'objects'
                             THEN '{"n_targets": "int", "n_spectra": "int", "search_text": "text"}'::jsonb
                             ELSE '{}'::jsonb END
                ELSE o.cols END), '{}'::jsonb)
  FROM own o LEFT JOIN live l ON l.tbl = o.tbl;
$function$;

GRANT EXECUTE ON FUNCTION "public"."dr_schema_from_sql"(text, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_schema_from_sql"(text, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_schema_from_sql"(text, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_schema_from_sql"(text, text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_program_slugs"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_program_slugs"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_program_slugs"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_program_slugs"(text) TO "service_role";

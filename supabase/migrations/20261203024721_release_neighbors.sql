SET lock_timeout = '5s';
SET statement_timeout = '60s';

SET local check_function_bodies = off;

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
  IF cols ->> v_sort IS NULL OR cols ->> v_sort NOT IN ('num', 'int', 'text', 'bool', 'bits', 'ts') THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: %s cannot be sorted by %s', p_table, v_sort);
  END IF;
  IF p_tree IS NOT NULL AND p_tree <> 'null'::jsonb THEN
    IF jsonb_typeof(p_tree) <> 'object' OR length(p_tree::text) > 20000 THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: the tree is a JSON object of at most 20 kB';
    END IF;
    v_where := public.catalog_query_node_sql(CASE WHEN p_tree ? 'and' OR p_tree ? 'or' THEN p_tree - 'v' ELSE p_tree END,
                                             p_table, 'r', 'rel:' || p_schema, 0, 1, NULL);
  END IF;
  v_order := format('r.%I %s NULLS LAST, %s', v_sort, CASE WHEN lower(COALESCE(p_direction, 'asc')) = 'desc' THEN 'DESC' ELSE 'ASC' END,
                    (SELECT string_agg(format('r.%I', k), ', ' ORDER BY ord) FROM unnest(v_key) WITH ORDINALITY AS k(k, ord)));
  EXECUTE format(
    'SELECT jsonb_build_object(''prev'', q.prev, ''next'', q.next, ''index'', q.n, ''total'', q.total) FROM ('
    '  SELECT r.%3$I AS name, lag(r.%3$I) OVER w AS prev, lead(r.%3$I) OVER w AS next, row_number() OVER w AS n, count(*) OVER () AS total'
    '  FROM %1$I.%2$I r WHERE (%4$s) WINDOW w AS (ORDER BY %5$s)) q WHERE q.name = %6$L LIMIT 1',
    p_schema, p_table, p_name_col, v_where, v_order, p_name) INTO v_out;
  RETURN v_out;
EXCEPTION
  WHEN data_exception THEN
    IF SQLSTATE = '22023' THEN RAISE; END IF;
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: invalid value: ' || SQLERRM;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_schema_neighbors"(text, text, jsonb, text, text, text, text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.release_neighbors (
  p_tag       text,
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
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '8s'
  AS $function$
DECLARE
  v_schema text;
BEGIN
  SELECT r.schema_name INTO v_schema FROM public.releases r WHERE r.tag = p_tag;
  IF v_schema IS NULL THEN RETURN NULL; END IF;
  RETURN public.dr_schema_neighbors(v_schema, p_table, p_tree, p_sort, p_direction, p_name_col, p_name);
END;
$function$;

CREATE OR REPLACE FUNCTION public.snapshot_neighbors (
  p_tag       text,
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
  SET statement_timeout TO '8s'
  AS $function$
DECLARE
  v_schema text := public.dr_snapshot_schema(p_tag);
BEGIN
  IF v_schema IS NULL THEN RETURN NULL; END IF;
  RETURN public.dr_schema_neighbors(v_schema, p_table, p_tree, p_sort, p_direction, p_name_col, p_name);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."snapshot_neighbors"(text, text, jsonb, text, text, text, text) FROM PUBLIC, "anon";

COMMENT ON FUNCTION "public"."release_neighbors"(text, text, jsonb, text, text, text, text) IS 'Where one row stands in a filtered, sorted table of a published data release, and the rows either side of it ({"prev", "next", "index", "total"}; NULL when the tree does not select it). Public, like release_query.';

COMMENT ON FUNCTION "public"."snapshot_neighbors"(text, text, jsonb, text, text, text, text) IS 'release_neighbors over a release''s snapshot, as the caller.';

GRANT EXECUTE ON FUNCTION "public"."dr_schema_neighbors"(text, text, jsonb, text, text, text, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_schema_neighbors"(text, text, jsonb, text, text, text, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_schema_neighbors"(text, text, jsonb, text, text, text, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_schema_neighbors"(text, text, jsonb, text, text, text, text) TO "service_role";

REVOKE ALL ON FUNCTION "public"."release_neighbors"(text, text, jsonb, text, text, text, text) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION "public"."release_neighbors"(text, text, jsonb, text, text, text, text) TO "anon", "authenticated";

REVOKE ALL ON FUNCTION "public"."release_neighbors"(text, text, jsonb, text, text, text, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."release_neighbors"(text, text, jsonb, text, text, text, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."release_neighbors"(text, text, jsonb, text, text, text, text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."snapshot_neighbors"(text, text, jsonb, text, text, text, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."snapshot_neighbors"(text, text, jsonb, text, text, text, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."snapshot_neighbors"(text, text, jsonb, text, text, text, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."snapshot_neighbors"(text, text, jsonb, text, text, text, text) TO "service_role";

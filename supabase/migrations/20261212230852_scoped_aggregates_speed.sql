SET lock_timeout = '5s';
SET statement_timeout = '60s';
SET local check_function_bodies = off;

CREATE TYPE "public"."object_scoped_values" AS (
  "object_id"         integer,
  "programs"          text[],
  "gratings"          text[],
  "observations"      text[],
  "n_targets"         integer,
  "n_spectra"         integer,
  "max_snr"           double precision,
  "max_exposure_time" double precision,
  "search_text"       text
);

CREATE OR REPLACE FUNCTION public.catalog_match_ids (
  p_root                text,
  p_tree                jsonb,
  p_program_slugs       text[]  DEFAULT NULL::text[],
  p_include_unpublished boolean DEFAULT false,
  p_viewer_id           uuid    DEFAULT NULL::uuid
)
  RETURNS integer[]
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public'
  AS $function$
DECLARE
  v_from text;
  v_pred text;
  v_ids integer[];
  v_key text;
  v_exc text;
BEGIN
  v_pred := public.catalog_tree_sql(p_tree, p_root, p_program_slugs, p_include_unpublished, p_viewer_id);
  v_from := 'public.' || p_root;
  v_key := CASE p_root WHEN 'objects' THEN 'object_id' WHEN 'spectra' THEN 'spectrum_id' WHEN 'targets' THEN 'target_id' END;
  -- the tree's exception set (its max_snr / max_exposure_time predicates),
  -- computed once for the statement however many predicates name it
  v_exc := public.catalog_query_exceptions_sql(CASE WHEN p_program_slugs IS NULL THEN NULL
             ELSE jsonb_build_object('slugs', to_jsonb(p_program_slugs), 'unpub', COALESCE(p_include_unpublished, false), 'viewer', p_viewer_id) END);
  IF position(v_exc IN v_pred) > 0 THEN
    EXECUTE format('WITH __exceptions AS MATERIALIZED (SELECT * FROM %s) SELECT COALESCE(array_agg(r.%I), ''{}''::integer[]) FROM %s r WHERE %s',
                   v_exc, v_key, v_from, replace(v_pred, v_exc, '__exceptions')) INTO v_ids;
  ELSE
    EXECUTE format('SELECT COALESCE(array_agg(r.%I), ''{}''::integer[]) FROM %s r WHERE %s', v_key, v_from, v_pred) INTO v_ids;
  END IF;
  RETURN v_ids;
EXCEPTION
  -- a literal the compiler accepted but Postgres cannot evaluate (a number
  -- out of range for double precision, a timestamp out of range) is the
  -- caller's error: leave as 22023 so the routes answer 400
  WHEN data_exception THEN
    IF SQLSTATE = '22023' THEN RAISE; END IF;
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: invalid value: ' || SQLERRM;
END;
$function$;

CREATE OR REPLACE FUNCTION public.catalog_query_exceptions_sql (
  p_scope jsonb
)
  RETURNS text
  LANGUAGE plpgsql
  IMMUTABLE
  AS $function$
BEGIN
  IF p_scope IS NULL THEN
    RETURN 'public.object_aggregate_exceptions((SELECT public.accessible_program_slugs()), false)';
  END IF;
  RETURN format('public.object_aggregate_exceptions(%s, %s)',
                public.catalog_query_array_literal(COALESCE(p_scope -> 'slugs', '[]'::jsonb)
                  || CASE WHEN jsonb_array_length(COALESCE(p_scope -> 'slugs', '[]'::jsonb)) = 0 THEN '[""]'::jsonb ELSE '[]'::jsonb END, 'text'),
                CASE WHEN COALESCE((p_scope ->> 'unpub')::boolean, false) THEN 'true' ELSE 'false' END);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."catalog_query_exceptions_sql"(jsonb) FROM PUBLIC, "anon";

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

CREATE OR REPLACE FUNCTION public.catalog_query_objects (
  p_tree                 jsonb,
  p_program_slugs        text[],
  p_include_unpublished  boolean          DEFAULT false,
  p_search               text             DEFAULT NULL::text,
  p_sort_column          text             DEFAULT 'object_name'::text,
  p_sort_direction       text             DEFAULT 'asc'::text,
  p_page                 integer          DEFAULT 1,
  p_page_size            integer          DEFAULT 50,
  p_include_count        boolean          DEFAULT true,
  p_after_sort_text      text             DEFAULT NULL::text,
  p_after_sort_num       double precision DEFAULT NULL::double precision,
  p_after_tiebreak       text[]           DEFAULT NULL::text[],
  p_viewer_id            uuid             DEFAULT NULL::uuid,
  p_line                 text             DEFAULT NULL::text,
  p_line_snr_min         double precision DEFAULT NULL::double precision,
  p_line_snr_max         double precision DEFAULT NULL::double precision,
  p_line_include_stale   boolean          DEFAULT false,
  p_band                 text             DEFAULT NULL::text,
  p_band_mag_min         double precision DEFAULT NULL::double precision,
  p_band_mag_max         double precision DEFAULT NULL::double precision,
  p_band_snr_min         double precision DEFAULT NULL::double precision,
  p_band_snr_max         double precision DEFAULT NULL::double precision,
  p_line_columns         jsonb            DEFAULT NULL::jsonb,
  p_band_columns         jsonb            DEFAULT NULL::jsonb,
  p_coord_ra             double precision DEFAULT NULL::double precision,
  p_coord_dec            double precision DEFAULT NULL::double precision,
  p_comment_search       text             DEFAULT NULL::text,
  p_comment_search_scope text             DEFAULT NULL::text,
  p_comment_user_id      uuid             DEFAULT NULL::uuid
)
  RETURNS TABLE (
    targets        jsonb,
    total_count    bigint,
    page           integer,
    page_size      integer,
    has_more       boolean,
    next_sort_text text,
    next_sort_num  double precision,
    next_tiebreak  text[]
  )
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public'
  SET plan_cache_mode TO 'force_custom_plan'
  SET jit TO 'off'
  AS $function$
-- Page first, as catalog_query_spectra: one query over the tree's selection
-- (the tree compiled into its WHERE) gives the count and the page's ids in
-- get_filtered_objects_paginated's exact order, and the page's rows are then
-- filled by key lookups. Handing get_filtered_objects_paginated the tree's
-- ids instead made it scan the whole catalog's line / band helpers for a
-- line or band column. A sort on a line or band column needs the
-- measurement of every selected row, so it keeps that path. The row shape,
-- the sort resolution and the cursor are get_filtered_objects_paginated's
-- (check_catalog_query section 11c compares the pages); the line / band
-- lookups are get_csv_export_objects' (section 10 holds them to the
-- helpers).
DECLARE
  v_ids integer[];
  v_pred text;
  v_from text;
  v_sort text;
  v_dir text;
  v_coord boolean := p_coord_ra IS NOT NULL AND p_coord_dec IS NOT NULL;
  v_comment boolean := p_comment_search IS NOT NULL AND p_comment_search <> '' AND p_comment_search_scope IN ('just_me', 'everyone');
  v_sort_is_text boolean;
  v_keyset boolean := p_after_tiebreak IS NOT NULL AND array_length(p_after_tiebreak, 1) = 1;
  v_key text;
  v_page integer := COALESCE(p_page, 1);
  v_size integer := COALESCE(p_page_size, 50);
  v_offset integer;
  v_count bigint;
  v_page_ids integer[];
  v_keys_text text[];
  v_keys_num double precision[];
  v_targets jsonb;
  v_last_object text;
  v_exc text;
  v_need_x boolean;
  v_exceptions public.object_scoped_values[];
  v_exception_ids integer[];
BEGIN
  IF p_sort_column = 'distance' AND NOT v_coord THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: sorting by distance needs p_coord_ra / p_coord_dec (the reference position)';
  END IF;

  -- get_filtered_objects_paginated's sort resolution (with its radius 180
  -- the reference position is an active coordinate search there)
  v_dir := CASE WHEN p_sort_direction IN ('asc', 'desc') THEN p_sort_direction ELSE 'asc' END;
  v_sort := p_sort_column;
  IF NOT (v_sort IN ('object_name', 'field', 'ra', 'dec', 'redshift', 'redshift_quality',
                     'n_targets', 'n_spectra', 'max_snr', 'max_exposure_time', 'photo_z')
          OR (v_sort = 'distance' AND v_coord)
          OR (v_sort = 'line_snr' AND p_line IS NOT NULL)
          OR (v_sort IN ('band_mag', 'band_snr') AND p_band IS NOT NULL)
          OR public.measurement_sort_key(v_sort, p_line_columns, p_band_columns) IS NOT NULL) THEN
    v_sort := 'object_name';
  END IF;
  IF v_coord AND v_sort = 'object_name' AND v_dir = 'asc' THEN
    v_sort := 'distance';
  END IF;

  IF v_sort IN ('line_snr', 'band_mag', 'band_snr') OR v_sort LIKE '%:%' THEN
    -- a measurement sort: the tree's ids through the list RPC
    v_ids := public.catalog_match_ids('objects', p_tree, p_program_slugs, p_include_unpublished, p_viewer_id);
    IF cardinality(v_ids) = 0 THEN
      RETURN QUERY SELECT '[]'::jsonb, 0::BIGINT, p_page, p_page_size, false, NULL::TEXT, NULL::DOUBLE PRECISION, NULL::TEXT[];
      RETURN;
    END IF;
    RETURN QUERY SELECT * FROM public.get_filtered_objects_paginated(
      p_program_slugs := p_program_slugs,
      p_search := p_search,
      p_comment_search := p_comment_search,
      p_comment_search_scope := p_comment_search_scope,
      p_comment_user_id := p_comment_user_id,
      p_sort_column := p_sort_column,
      p_sort_direction := p_sort_direction,
      p_page := p_page,
      p_page_size := p_page_size,
      p_include_unpublished := p_include_unpublished,
      p_line := p_line,
      p_line_snr_min := p_line_snr_min,
      p_line_snr_max := p_line_snr_max,
      p_line_include_stale := p_line_include_stale,
      p_band := p_band,
      p_band_mag_min := p_band_mag_min,
      p_band_mag_max := p_band_mag_max,
      p_band_snr_min := p_band_snr_min,
      p_band_snr_max := p_band_snr_max,
      p_line_columns := p_line_columns,
      p_band_columns := p_band_columns,
      p_include_count := p_include_count,
      p_after_sort_text := p_after_sort_text,
      p_after_sort_num := p_after_sort_num,
      p_after_tiebreak := p_after_tiebreak,
      p_coord_ra := p_coord_ra,
      p_coord_dec := p_coord_dec,
      p_radius_degrees := CASE WHEN v_coord THEN 180::double precision END,
      p_viewer_id := p_viewer_id,
      p_object_ids := v_ids,
      p_measurements_display_only := true);
    RETURN;
  END IF;

  -- compiled with the exceptions joined to the root (x below), so a
  -- max_snr / max_exposure_time predicate reads the row's own value
  v_pred := public.catalog_tree_sql_scoped(p_tree, 'objects',
              CASE WHEN p_program_slugs IS NULL THEN NULL
                   ELSE jsonb_build_object('slugs', to_jsonb(p_program_slugs), 'unpub', COALESCE(p_include_unpublished, false),
                                           'viewer', p_viewer_id, 'exceptions_joined', true) END);
  -- the table itself, with the viewer's exceptions (object_aggregate_exceptions)
  -- joined for the aggregate sort keys and the search blob, so the sort and
  -- the cursor's value are the viewer's own, as in
  -- get_filtered_objects_paginated. Not objects_scoped: the tree's exists
  -- nodes then plan as a per-row probe of every object instead of a
  -- semi-join from the child's index. The tree's max_snr / max_exposure_time
  -- are the viewer's already (catalog_query_node_sql).
  v_from := 'public.objects';
  v_sort_is_text := v_sort IN ('object_name', 'field');
  -- the sort key: a fixed expression per whitelisted column, never caller text
  v_key := CASE v_sort
    WHEN 'object_name' THEN 'r.object_name' WHEN 'field' THEN 'r.field'
    WHEN 'ra' THEN 'r.ra::double precision' WHEN 'dec' THEN 'r."dec"::double precision'
    WHEN 'redshift' THEN 'r.redshift::double precision' WHEN 'redshift_quality' THEN 'r.redshift_quality::double precision'
    WHEN 'n_targets' THEN '(CASE WHEN x.object_id IS NULL THEN r.n_targets ELSE x.n_targets END)::double precision'
    WHEN 'n_spectra' THEN '(CASE WHEN x.object_id IS NULL THEN r.n_spectra ELSE x.n_spectra END)::double precision'
    WHEN 'max_snr' THEN '(CASE WHEN x.object_id IS NULL THEN r.max_snr ELSE x.max_snr END)::double precision'
    WHEN 'max_exposure_time' THEN '(CASE WHEN x.object_id IS NULL THEN r.max_exposure_time ELSE x.max_exposure_time END)::double precision'
    WHEN 'photo_z' THEN 'r.photo_z::double precision'
    WHEN 'distance' THEN '(2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(r.dec - $7) / 2), 2) + COS(RADIANS($7)) * COS(RADIANS(r.dec)) * POWER(SIN(RADIANS(r.ra - $6) / 2), 2)))))::double precision'
  END;
  v_offset := CASE WHEN v_keyset THEN 0 ELSE (v_page - 1) * v_size END;

  -- The exceptions, once per statement, and only when the sort, the search
  -- or the tree (a max_snr / max_exposure_time predicate) reads them: the
  -- compiled calls of the tree are pointed at the same CTE.
  v_exc := public.catalog_query_exceptions_sql(
             jsonb_build_object('slugs', to_jsonb(p_program_slugs), 'unpub', COALESCE(p_include_unpublished, false), 'viewer', p_viewer_id));
  v_need_x := v_sort IN ('n_targets', 'n_spectra', 'max_snr', 'max_exposure_time')
              OR p_search IS NOT NULL OR position(v_exc IN v_pred) > 0
              OR position('x.object_id IS NULL' IN v_pred) > 0;
  v_pred := replace(v_pred, v_exc, '__exceptions');
  IF v_need_x THEN
    v_exceptions := ARRAY(SELECT ROW(e.*)::public.object_scoped_values
                          FROM public.object_aggregate_exceptions(p_program_slugs, COALESCE(p_include_unpublished, false)) e);
  END IF;
  v_exception_ids := COALESCE(ARRAY(SELECT (e).object_id FROM unnest(v_exceptions) e), '{}');

  EXECUTE format($q$
    WITH __exceptions AS MATERIALIZED (
      SELECT * FROM unnest($16::public.object_scoped_values[]) WHERE %s
    ),
    sel AS %s (
      SELECT r.object_id, r.object_name, %s AS sort_text, %s AS sort_num
      FROM %s r
      LEFT JOIN __exceptions x ON x.object_id = r.object_id
      WHERE r.programs && $1
        AND r.is_active = true
        AND ($2 OR r.has_published_spectrum)
        -- the viewer's search blob
        AND ($3 IS NULL OR CASE WHEN x.object_id IS NULL THEN r.search_text ELSE x.search_text END ILIKE '%%' || $3 || '%%')
        AND (NOT $4 OR r.object_id IN (
          SELECT c.object_id FROM public.comments c
          WHERE c.object_id IS NOT NULL AND c.is_deleted = false
            AND c.content ILIKE '%%' || $5 || '%%'
            AND ($8 = 'everyone' OR ($8 = 'just_me' AND c.user_id = $9))
          UNION
          SELECT t.object_id FROM public.comments c
          JOIN public.targets t ON t.target_id = c.target_id
          WHERE c.target_id IS NOT NULL AND c.is_deleted = false
            AND c.content ILIKE '%%' || $5 || '%%'
            AND ($8 = 'everyone' OR ($8 = 'just_me' AND c.user_id = $9))))
        AND %s
    ),
    pg AS (
      SELECT s.object_id, s.object_name, s.sort_text, s.sort_num FROM sel s
      WHERE NOT $10 OR %s
      ORDER BY %s s.object_name ASC
      LIMIT $14 + 1 OFFSET $15
    )
    SELECT (SELECT array_agg(pg.object_id) FROM pg), (SELECT array_agg(pg.sort_text) FROM pg), (SELECT array_agg(pg.sort_num) FROM pg),
           %s
  $q$,
    CASE WHEN v_need_x THEN 'true' ELSE 'false' END,
    CASE WHEN p_include_count THEN 'MATERIALIZED' ELSE 'NOT MATERIALIZED' END,
    CASE WHEN v_sort_is_text THEN v_key ELSE 'NULL::text' END,
    CASE WHEN v_sort_is_text THEN 'NULL::double precision' ELSE v_key END,
    v_from,
    v_pred,
    -- the keyset: strictly after the cursor in (key <dir> NULLS LAST, object_name)
    CASE WHEN v_sort_is_text THEN
      format('(($11 IS NOT NULL AND (s.sort_text %s $11 OR s.sort_text IS NULL)) OR (s.sort_text IS NOT DISTINCT FROM $11 AND s.object_name > $13[1]))',
             CASE WHEN v_dir = 'asc' THEN '>' ELSE '<' END)
    ELSE
      format('(($12 IS NOT NULL AND (s.sort_num %s $12 OR s.sort_num IS NULL)) OR (s.sort_num IS NOT DISTINCT FROM $12 AND s.object_name > $13[1]))',
             CASE WHEN v_dir = 'asc' THEN '>' ELSE '<' END)
    END,
    format('s.%s %s NULLS LAST,', CASE WHEN v_sort_is_text THEN 'sort_text' ELSE 'sort_num' END, upper(v_dir)),
    CASE WHEN p_include_count THEN '(SELECT count(*) FROM sel)' ELSE '-1::bigint' END)
  INTO v_page_ids, v_keys_text, v_keys_num, v_count
  USING p_program_slugs, COALESCE(p_include_unpublished, false), p_search, v_comment, p_comment_search,
        p_coord_ra, p_coord_dec, p_comment_search_scope, p_comment_user_id,
        v_keyset, p_after_sort_text, p_after_sort_num, p_after_tiebreak, v_size, v_offset,
        v_exceptions, v_exception_ids;

  -- the page's rows, by key (the row shape of get_filtered_objects_paginated)
  SELECT
    COALESCE(jsonb_agg(jsonb_build_object(
      'object_id', o.object_id,
      'object_name', o.object_name,
      'field', o.field,
      'ra', o.ra,
      'dec', o.dec,
      -- the viewer-scoped aggregates, as get_filtered_objects_paginated
      'n_targets', sa.n_targets,
      'n_spectra', sa.n_spectra,
      'programs', sa.programs,
      'gratings', sa.gratings,
      'max_snr', sa.max_snr,
      'max_exposure_time', sa.max_exposure_time,
      'line_snr', lv.snr,
      'band_mag', bv.mag,
      'band_snr', bv.snr,
      'line_columns', lc.line_columns,
      'band_columns', bc.band_columns,
      'redshift', o.redshift,
      'redshift_quality', o.redshift_quality,
      'redshift_inspected', o.redshift_inspected,
      'redshift_auto', o.redshift_auto,
      'inspected_used_auto', o.inspected_used_auto,
      'last_inspected_at', o.last_inspected_at,
      'last_inspected_by', o.last_inspected_by,
      'last_data_change_at', o.last_data_change_at,
      'needs_review', o.needs_review,
      'version', o.version,
      'is_active', o.is_active,
      'photo_z', o.photo_z,
      'has_photometry', o.has_photometry,
      'created_at', o.created_at,
      'distance', CASE WHEN v_coord THEN
        2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) + COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) * POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2))))
        END,
      'member_targets', COALESCE(
        (SELECT jsonb_agg(jsonb_build_object(
            'target_name', t.target_name, 'program_slug', t.program_slug,
            'observation', t.observation) ORDER BY t.target_name)
         FROM public.targets t
         WHERE t.object_id = o.object_id
           AND t.program_slug = ANY(p_program_slugs)
           AND (p_include_unpublished OR t.has_published_spectrum)),
        '[]'::jsonb),
      'lists', COALESCE(
        (SELECT jsonb_agg(jsonb_build_object(
            'id', ol.id, 'name', ol.name, 'slug', ol.slug, 'icon', ol.icon, 'color', ol.color) ORDER BY ol.name)
         FROM object_list_members olm
         JOIN object_lists ol ON ol.id = olm.list_id
         WHERE olm.object_id = o.object_id
           AND (COALESCE((SELECT auth.role()), '') <> 'service_role'
                OR ol.created_by = p_viewer_id
                OR ol.visibility IN ('public_read', 'public_edit')
                OR ol.id IN (SELECT list_id FROM object_list_shares WHERE user_id = p_viewer_id))),
        '[]'::jsonb)
    ) ORDER BY p.ord) FILTER (WHERE p.ord <= v_size), '[]'::jsonb),
    (array_agg(o.object_name) FILTER (WHERE p.ord = v_size))[1]
  INTO v_targets, v_last_object
  FROM unnest(v_page_ids) WITH ORDINALITY AS p(object_id, ord)
  CROSS JOIN LATERAL (SELECT * FROM public.objects x WHERE x.object_id = p.object_id LIMIT 1) o
  LEFT JOIN LATERAL public.object_scoped_aggregates(o.object_id, p_program_slugs, p_include_unpublished) sa ON true
  -- 'Line S/N': the best S/N over the object's fits of p_line
  LEFT JOIN LATERAL (
    SELECT max(l.snr) AS snr
    FROM public.lines l
    CROSS JOIN LATERAL (
      SELECT f.program_slug, f.stale_redshift
      FROM public.line_fits f WHERE f.spectrum_id = l.spectrum_id LIMIT 1
    ) f
    CROSS JOIN LATERAL (
      SELECT s.deploy_status FROM public.spectra s WHERE s.spectrum_id = l.spectrum_id LIMIT 1
    ) s
    WHERE p_line IS NOT NULL
      AND l.object_id = o.object_id AND l.line = p_line AND l.snr IS NOT NULL
      AND f.program_slug = ANY(p_program_slugs)
      AND (p_include_unpublished OR s.deploy_status = 'published')
      AND (COALESCE(p_line_include_stale, false) OR NOT f.stale_redshift)
    HAVING (p_line_snr_min IS NULL OR max(l.snr) >= p_line_snr_min)
       AND (p_line_snr_max IS NULL OR max(l.snr) <= p_line_snr_max)
  ) lv ON true
  -- Mag / Band S/N: min magnitude and max S/N over the object's matches in p_band
  LEFT JOIN LATERAL (
    SELECT min(b.mag) AS mag, max(b.snr) AS snr
    FROM public.photometry b
    WHERE p_band IS NOT NULL AND b.object_id = o.object_id AND b.band = p_band
    HAVING (p_band_mag_min IS NULL OR min(b.mag) >= p_band_mag_min)
       AND (p_band_mag_max IS NULL OR min(b.mag) <= p_band_mag_max)
       AND (p_band_snr_min IS NULL OR max(b.snr) >= p_band_snr_min)
       AND (p_band_snr_max IS NULL OR max(b.snr) <= p_band_snr_max)
  ) bv ON true
  -- the several-columns maps (object_line_columns / object_band_columns, per row)
  LEFT JOIN LATERAL (
    SELECT jsonb_object_agg(pl.line, jsonb_build_object('snr', pl.snr, 'flux', pl.flux)) AS line_columns
    FROM (
      SELECT spec.line, max(l.snr) AS snr,
             (array_agg(l.flux ORDER BY l.snr DESC NULLS LAST))[1] AS flux
      FROM jsonb_each(CASE WHEN jsonb_typeof(p_line_columns) = 'object' THEN p_line_columns ELSE '{}'::jsonb END) spec(line, w)
      JOIN public.lines l ON l.object_id = o.object_id AND l.line = spec.line
      CROSS JOIN LATERAL (
        SELECT f.program_slug, f.stale_redshift
        FROM public.line_fits f WHERE f.spectrum_id = l.spectrum_id LIMIT 1
      ) f
      CROSS JOIN LATERAL (
        SELECT s.deploy_status FROM public.spectra s WHERE s.spectrum_id = l.spectrum_id LIMIT 1
      ) s
      WHERE l.snr IS NOT NULL
        AND f.program_slug = ANY(p_program_slugs)
        AND (p_include_unpublished OR s.deploy_status = 'published')
        AND (COALESCE(p_line_include_stale, false) OR NOT f.stale_redshift)
      GROUP BY spec.line, spec.w
      HAVING ((spec.w ->> 'snr_min') IS NULL OR max(l.snr) >= (spec.w ->> 'snr_min')::double precision)
         AND ((spec.w ->> 'snr_max') IS NULL OR max(l.snr) <= (spec.w ->> 'snr_max')::double precision)
    ) pl
  ) lc ON true
  LEFT JOIN LATERAL (
    SELECT jsonb_object_agg(pb.band, jsonb_build_object('mag', pb.mag, 'snr', pb.snr)) AS band_columns
    FROM (
      SELECT spec.band, min(b.mag) AS mag, max(b.snr) AS snr
      FROM jsonb_each(CASE WHEN jsonb_typeof(p_band_columns) = 'object' THEN p_band_columns ELSE '{}'::jsonb END) spec(band, w)
      JOIN public.photometry b ON b.object_id = o.object_id AND b.band = spec.band
      GROUP BY spec.band, spec.w
      HAVING ((spec.w ->> 'mag_min') IS NULL OR min(b.mag) >= (spec.w ->> 'mag_min')::double precision)
         AND ((spec.w ->> 'mag_max') IS NULL OR min(b.mag) <= (spec.w ->> 'mag_max')::double precision)
         AND ((spec.w ->> 'snr_min') IS NULL OR max(b.snr) >= (spec.w ->> 'snr_min')::double precision)
         AND ((spec.w ->> 'snr_max') IS NULL OR max(b.snr) <= (spec.w ->> 'snr_max')::double precision)
    ) pb
  ) bc ON true;

  RETURN QUERY SELECT
    v_targets,
    v_count,
    v_page,
    v_size,
    COALESCE(cardinality(v_page_ids), 0) > v_size,
    CASE WHEN COALESCE(cardinality(v_page_ids), 0) > v_size THEN v_keys_text[v_size] END,
    CASE WHEN COALESCE(cardinality(v_page_ids), 0) > v_size THEN v_keys_num[v_size] END,
    CASE WHEN COALESCE(cardinality(v_page_ids), 0) > v_size THEN ARRAY[v_last_object] END;
END;
$function$;

CREATE OR REPLACE FUNCTION public.catalog_tree_sql (
  p_tree                jsonb,
  p_root                text    DEFAULT 'objects'::text,
  p_program_slugs       text[]  DEFAULT NULL::text[],
  p_include_unpublished boolean DEFAULT false,
  p_viewer_id           uuid    DEFAULT NULL::uuid
)
  RETURNS text
  LANGUAGE plpgsql
  STABLE
  AS $function$
BEGIN
  RETURN public.catalog_tree_sql_scoped(p_tree, p_root,
    CASE WHEN p_program_slugs IS NULL THEN NULL
         ELSE jsonb_build_object('slugs', to_jsonb(p_program_slugs), 'unpub', COALESCE(p_include_unpublished, false), 'viewer', p_viewer_id) END);
END;
$function$;

CREATE OR REPLACE FUNCTION public.catalog_tree_sql_scoped (
  p_tree  jsonb,
  p_root  text,
  v_scope jsonb
)
  RETURNS text
  LANGUAGE plpgsql
  STABLE
  AS $function$
BEGIN
  IF p_root NOT IN ('objects', 'spectra', 'targets') THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: root must be objects, spectra or targets, not %s', p_root);
  END IF;
  IF p_tree IS NULL OR jsonb_typeof(p_tree) <> 'object' THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: the tree is a JSON object';
  END IF;
  IF length(p_tree::text) > 20000 THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: tree larger than 20 kB';
  END IF;
  -- "v" at the root is the tree version only on a group (a root predicate's
  -- "v" is its value)
  IF (p_tree ? 'and' OR p_tree ? 'or') AND (p_tree ->> 'v') IS NOT NULL AND (p_tree ->> 'v') <> '1' THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: unknown tree version %s', p_tree ->> 'v');
  END IF;
  -- the root's own scope, then the tree (each exists child carries its own)
  RETURN public.catalog_query_node_sql(CASE WHEN p_tree ? 'and' OR p_tree ? 'or' THEN p_tree - 'v' ELSE p_tree END, p_root, 'r', 'live', 0, 1, v_scope)
         || public.catalog_query_scope_sql(p_root, 'r', 'live', v_scope);
EXCEPTION
  -- a value that passed the shape check but not its cast (a timestamp that
  -- is not one, a "not" that is not a boolean) is the caller's error too:
  -- every data exception leaves as 22023, so the routes answer 400
  WHEN data_exception THEN
    IF SQLSTATE = '22023' THEN RAISE; END IF;
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: invalid value: ' || SQLERRM;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."catalog_tree_sql_scoped"(jsonb, text, jsonb) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.get_adjacent_objects (
  p_current_object_name   text,
  p_program_slugs         text[],
  p_filter_programs       text[]           DEFAULT NULL::text[],
  p_fields                text[]           DEFAULT NULL::text[],
  p_gratings              text[]           DEFAULT NULL::text[],
  p_gratings_mode         text             DEFAULT 'any'::text,
  p_observations          text[]           DEFAULT NULL::text[],
  p_redshift_quality      integer[]        DEFAULT NULL::integer[],
  p_redshift_min          double precision DEFAULT NULL::double precision,
  p_redshift_max          double precision DEFAULT NULL::double precision,
  p_max_snr_min           double precision DEFAULT NULL::double precision,
  p_max_snr_max           double precision DEFAULT NULL::double precision,
  p_max_exposure_time_min double precision DEFAULT NULL::double precision,
  p_max_exposure_time_max double precision DEFAULT NULL::double precision,
  p_search                text             DEFAULT NULL::text,
  p_inspected_only        boolean          DEFAULT NULL::boolean,
  p_needs_review          boolean          DEFAULT NULL::boolean,
  p_list_ids              integer[]        DEFAULT NULL::integer[],
  p_list_ids_mode         text             DEFAULT 'any'::text,
  p_coord_ra              double precision DEFAULT NULL::double precision,
  p_coord_dec             double precision DEFAULT NULL::double precision,
  p_radius_degrees        double precision DEFAULT NULL::double precision,
  p_sort_column           text             DEFAULT 'object_name'::text,
  p_sort_direction        text             DEFAULT 'asc'::text,
  p_has_photometry        boolean          DEFAULT NULL::boolean,
  p_photo_z_min           double precision DEFAULT NULL::double precision,
  p_photo_z_max           double precision DEFAULT NULL::double precision,
  p_comment_search        text             DEFAULT NULL::text,
  p_comment_search_scope  text             DEFAULT NULL::text,
  p_comment_user_id       uuid             DEFAULT NULL::uuid,
  p_include_unpublished   boolean          DEFAULT false,
  p_line                  text             DEFAULT NULL::text,
  p_line_snr_min          double precision DEFAULT NULL::double precision,
  p_line_snr_max          double precision DEFAULT NULL::double precision,
  p_line_include_stale    boolean          DEFAULT false,
  p_band                  text             DEFAULT NULL::text,
  p_band_mag_min          double precision DEFAULT NULL::double precision,
  p_band_mag_max          double precision DEFAULT NULL::double precision,
  p_band_snr_min          double precision DEFAULT NULL::double precision,
  p_band_snr_max          double precision DEFAULT NULL::double precision,
  p_line_columns          jsonb            DEFAULT NULL::jsonb,
  p_band_columns          jsonb            DEFAULT NULL::jsonb,
  p_object_ids            integer[]        DEFAULT NULL::integer[]
)
  RETURNS TABLE (
    prev_object_name text,
    next_object_name text,
    current_index    bigint,
    total_count      bigint
  )
  LANGUAGE plpgsql
  STABLE
  SET plan_cache_mode TO 'force_custom_plan'
  AS $function$
DECLARE
  v_line_object_ids INTEGER[];
  v_band_object_ids INTEGER[];
  v_filtered_program_slugs TEXT[];
  v_coord_search_active BOOLEAN;
  v_comment_search_active BOOLEAN;
  v_grating_filter_active BOOLEAN;
  v_scoped_filter BOOLEAN;
  v_scoped_sort BOOLEAN;
  v_exceptions public.object_scoped_values[];
  v_exception_ids INTEGER[];
  v_grating_candidates INTEGER[];
  v_program_candidates INTEGER[];
  v_observation_candidates INTEGER[];
  v_gratings_mode TEXT;
  v_observation_filter_active BOOLEAN;
  v_list_filter_active BOOLEAN;
  v_list_ids_mode TEXT;
  v_sort_is_text BOOLEAN;
BEGIN
  v_coord_search_active := (p_coord_ra IS NOT NULL AND p_coord_dec IS NOT NULL AND p_radius_degrees IS NOT NULL);
  v_comment_search_active := (
    p_comment_search IS NOT NULL
    AND p_comment_search != ''
    AND p_comment_search_scope IN ('just_me', 'everyone')
  );
  v_grating_filter_active := (p_gratings IS NOT NULL AND array_length(p_gratings, 1) > 0);
  v_gratings_mode := COALESCE(p_gratings_mode, 'any');
  IF v_gratings_mode NOT IN ('any', 'all', 'none') THEN v_gratings_mode := 'any'; END IF;
  v_list_filter_active := (p_list_ids IS NOT NULL AND array_length(p_list_ids, 1) > 0);
  v_list_ids_mode := COALESCE(p_list_ids_mode, 'any');
  IF v_list_ids_mode NOT IN ('any', 'all', 'none') THEN v_list_ids_mode := 'any'; END IF;
  IF p_sort_direction NOT IN ('asc', 'desc') THEN p_sort_direction := 'asc'; END IF;
  -- Same sortable set as get_filtered_objects_paginated (photo_z included).
  IF NOT (p_sort_column IN (
    'object_name', 'field', 'ra', 'dec', 'redshift', 'redshift_quality',
    'n_targets', 'n_spectra', 'max_snr', 'max_exposure_time', 'photo_z'
  ) OR (p_sort_column = 'distance' AND v_coord_search_active)
    OR (p_sort_column = 'line_snr' AND p_line IS NOT NULL)
    OR (p_sort_column IN ('band_mag', 'band_snr') AND p_band IS NOT NULL)
    OR public.measurement_sort_key(p_sort_column, p_line_columns, p_band_columns) IS NOT NULL) THEN
    p_sort_column := 'object_name';
  END IF;
  IF v_coord_search_active AND p_sort_column = 'object_name' AND p_sort_direction = 'asc' THEN
    p_sort_column := 'distance';
    p_sort_direction := 'asc';
  END IF;
  v_sort_is_text := p_sort_column IN ('object_name', 'field');

  -- Emission-line filter: the viewer-visible object set with a measurement of
  -- p_line in the S/N bounds, materialized once per call (see
  -- objects_matching_line_filter for the invariants).
  IF p_line IS NOT NULL THEN
    v_line_object_ids := ARRAY(SELECT public.objects_matching_line_filter(
      p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false),
      p_program_slugs, p_include_unpublished));
  END IF;

  -- Photometry band filter: the objects whose photometry in p_band lies in the
  -- magnitude / S/N window, materialized once per call the same way (see
  -- objects_matching_band_filter for the invariants). Object-level even in the
  -- spectra RPCs — photometry belongs to the sky position, not the spectrum —
  -- so a spectrum matches iff its target's parent object does.
  IF p_band IS NOT NULL THEN
    v_band_object_ids := ARRAY(SELECT public.objects_matching_band_filter(
      p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max,
      p_program_slugs, p_include_unpublished));
  END IF;

  IF p_filter_programs IS NOT NULL AND array_length(p_filter_programs, 1) > 0 THEN
    SELECT ARRAY(SELECT unnest(p_program_slugs) INTERSECT SELECT unnest(p_filter_programs))
    INTO v_filtered_program_slugs;
  ELSE
    v_filtered_program_slugs := p_program_slugs;
  END IF;
  IF v_filtered_program_slugs IS NULL OR array_length(v_filtered_program_slugs, 1) IS NULL THEN
    RETURN QUERY SELECT NULL::TEXT, NULL::TEXT, 0::BIGINT, 0::BIGINT;
    RETURN;
  END IF;


  -- COALESCE: array_length('{}',1) is NULL, and a NULL flag would make the
  -- NOT-flag predicate below reject every row instead of treating an empty
  -- selection as no filter (the pre-#491 predicate's explicit behavior).
  v_observation_filter_active := (p_observations IS NOT NULL AND COALESCE(array_length(p_observations, 1), 0) > 0);

  -- The viewer's exceptions (object_aggregate_exceptions), computed once
  -- for every statement of the call and only when a filter or the sort
  -- reads an aggregate column; otherwise the statements read the stored
  -- columns and the page shows the viewer's values per row.
  v_scoped_filter := v_grating_filter_active OR v_observation_filter_active
    OR COALESCE(array_length(p_filter_programs, 1), 0) > 0
    OR p_max_snr_min IS NOT NULL OR p_max_snr_max IS NOT NULL
    OR p_max_exposure_time_min IS NOT NULL OR p_max_exposure_time_max IS NOT NULL
    OR p_search IS NOT NULL;
  v_scoped_sort := p_sort_column IN ('n_targets', 'n_spectra', 'max_snr', 'max_exposure_time');
  IF v_scoped_filter OR v_scoped_sort THEN
    v_exceptions := ARRAY(SELECT ROW(e.*)::public.object_scoped_values
                          FROM public.object_aggregate_exceptions(p_program_slugs, p_include_unpublished) e);
    v_exception_ids := ARRAY(SELECT (e).object_id FROM unnest(v_exceptions) e);
  END IF;
  -- Candidates for the monotone filters: every object outside the
  -- exceptions whose values can match is in the spectra / targets-side set
  -- (a superset of the viewer's, members of p_program_slugs); exceptions are
  -- always candidates. The exact test on the viewer's values
  -- (objects_scoped_with) runs on these only.
  IF v_grating_filter_active AND v_gratings_mode <> 'none' THEN
    v_grating_candidates := ARRAY(SELECT public.objects_matching_grating_filter(p_gratings, v_gratings_mode, p_program_slugs, p_include_unpublished));
  END IF;
  IF v_observation_filter_active THEN
    v_observation_candidates := ARRAY(SELECT public.objects_matching_observation_filter(p_observations, p_program_slugs, p_include_unpublished));
  END IF;
  IF COALESCE(array_length(p_filter_programs, 1), 0) > 0 THEN
    v_program_candidates := ARRAY(SELECT DISTINCT t.object_id FROM public.targets t
                                  WHERE t.program_slug = ANY(v_filtered_program_slugs) AND t.object_id IS NOT NULL);
  END IF;

  RETURN QUERY
  WITH filtered AS (
    -- Narrow projection on purpose: this is what gets sorted.
    SELECT
      o.object_name,
      CASE p_sort_column
        WHEN 'object_name' THEN o.object_name WHEN 'field' THEN o.field ELSE NULL
      END AS sort_text,
      CASE p_sort_column
        WHEN 'ra' THEN o.ra WHEN 'dec' THEN o.dec
        WHEN 'redshift' THEN o.redshift::DOUBLE PRECISION
        WHEN 'redshift_quality' THEN o.redshift_quality::DOUBLE PRECISION
        WHEN 'n_targets' THEN o.n_targets::DOUBLE PRECISION
        WHEN 'n_spectra' THEN o.n_spectra::DOUBLE PRECISION
        WHEN 'max_snr' THEN o.max_snr WHEN 'max_exposure_time' THEN o.max_exposure_time
        WHEN 'photo_z' THEN o.photo_z
        WHEN 'line_snr' THEN lv.snr
        WHEN 'band_mag' THEN bv.mag
        WHEN 'band_snr' THEN bv.snr
        WHEN 'distance' THEN
          2 * DEGREES(ASIN(SQRT(
            POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) +
            COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) *
            POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2)
          )))
        -- 'line_snr:<line>' / 'band_mag:<band>' / 'band_snr:<band>' (phase 3c)
        ELSE CASE
          WHEN p_sort_column LIKE 'line_snr:%' THEN (lc.line_columns -> split_part(p_sort_column, ':', 2) ->> 'snr')::double precision
          WHEN p_sort_column LIKE 'band_mag:%' THEN (bc.band_columns -> split_part(p_sort_column, ':', 2) ->> 'mag')::double precision
          WHEN p_sort_column LIKE 'band_snr:%' THEN (bc.band_columns -> split_part(p_sort_column, ':', 2) ->> 'snr')::double precision
        END
      END AS sort_num
    FROM public.objects_scoped_with(p_program_slugs, p_include_unpublished, v_exceptions, v_exception_ids) o
    -- band values (Mag / Band S/N columns + sort keys): one caller-scoped scan per statement, hash-joined; NULLs when no band filter is active
    LEFT JOIN public.object_band_values(p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max, p_program_slugs, p_include_unpublished) bv ON bv.object_id = o.object_id
    -- line values ('Line S/N' column + line_snr sort key): one caller-scoped scan per statement, hash-joined; NULLs when no line filter is active (#619)
    LEFT JOIN public.object_line_values(p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false), p_program_slugs, p_include_unpublished) lv ON lv.object_id = o.object_id
    LEFT JOIN public.object_line_columns(p_line_columns, COALESCE(p_line_include_stale, false), p_program_slugs, p_include_unpublished) lc ON lc.object_id = o.object_id
    LEFT JOIN public.object_band_columns(p_band_columns, p_program_slugs, p_include_unpublished) bc ON bc.object_id = o.object_id
    WHERE
      (p_filter_programs IS NULL OR array_length(p_filter_programs, 1) IS NULL
           OR o.programs && v_filtered_program_slugs)
      -- candidate ids for the monotone filters (an id test, which RLS lets use
      -- the primary key; the array tests on objects cannot use their GIN
      -- indexes under RLS, && not being leakproof). aggregates_scoped is a
      -- constant per arm of objects_scoped_with, so the exceptions' arm drops
      -- the test and the stored arm keeps only the id test.
      AND (NOT v_grating_filter_active OR v_gratings_mode = 'none' OR (o.aggregates_scoped OR o.object_id = ANY(v_grating_candidates)))
      AND (NOT v_observation_filter_active OR (o.aggregates_scoped OR o.object_id = ANY(v_observation_candidates)))
      AND (COALESCE(array_length(p_filter_programs, 1), 0) = 0 OR (o.aggregates_scoped OR o.object_id = ANY(v_program_candidates)))
      AND o.is_active = true
      AND (p_include_unpublished OR o.has_published_spectrum)
      AND (p_fields IS NULL OR array_length(p_fields, 1) IS NULL OR o.field = ANY(p_fields))
      AND (
        NOT v_grating_filter_active
        -- the viewer's gratings (objects_scoped): published spectra of the
        -- programs they read, never a hidden sibling's
        OR (v_gratings_mode = 'any' AND o.gratings && p_gratings)
        OR (v_gratings_mode = 'all' AND o.gratings @> p_gratings)
        OR (v_gratings_mode = 'none' AND NOT o.gratings && p_gratings)
      )
      AND (
        NOT v_observation_filter_active
        -- the viewer's observations (objects_scoped)
        OR o.observations && p_observations
      )
      AND (p_redshift_quality IS NULL OR array_length(p_redshift_quality, 1) IS NULL OR o.redshift_quality = ANY(p_redshift_quality))
      AND (p_redshift_min IS NULL OR o.redshift >= p_redshift_min)
      AND (p_redshift_max IS NULL OR o.redshift <= p_redshift_max)
      AND (p_max_snr_min IS NULL OR o.max_snr >= p_max_snr_min)
      AND (p_max_snr_max IS NULL OR o.max_snr <= p_max_snr_max)
      AND (p_max_exposure_time_min IS NULL OR o.max_exposure_time >= p_max_exposure_time_min)
      AND (p_max_exposure_time_max IS NULL OR o.max_exposure_time <= p_max_exposure_time_max)
      AND (p_line IS NULL OR o.object_id = ANY(v_line_object_ids))
      AND (p_band IS NULL OR o.object_id = ANY(v_band_object_ids))
      AND (p_object_ids IS NULL OR o.object_id = ANY(p_object_ids))
      -- the viewer's search blob (the trigram pre-filter is above)
      AND (p_search IS NULL OR o.search_text ILIKE '%' || p_search || '%')
      AND (p_inspected_only IS NULL
        OR (p_inspected_only = TRUE AND o.redshift_quality > 0)
        OR (p_inspected_only = FALSE AND o.redshift_quality = 0))
      AND (p_needs_review IS NULL
        -- P3: the maintained badge flag (docs/design-needs-review.md), indexed
        OR o.needs_review = p_needs_review)
      AND (
        NOT v_coord_search_active
        OR (
          -- #527: RA box widened by 1/cos(dec); a cone that reaches a pole spans
          -- every RA, so the RA bound is dropped there (the box is only the index
          -- pre-filter; the Haversine cut below decides membership either way).
          (ABS(p_coord_dec) + p_radius_degrees >= 90
           OR o.ra BETWEEN (p_coord_ra - p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6))
                      AND (p_coord_ra + p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6)))
          AND o.dec BETWEEN (p_coord_dec - p_radius_degrees) AND (p_coord_dec + p_radius_degrees)
          AND 2 * DEGREES(ASIN(SQRT(
            POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) +
            COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) *
            POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2)
          ))) <= p_radius_degrees
        )
      )
      AND (
        NOT v_list_filter_active
        OR (v_list_ids_mode = 'any' AND o.object_id IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
        OR (v_list_ids_mode = 'all' AND (
            SELECT COUNT(DISTINCT olm.list_id) FROM object_list_members olm
            WHERE olm.object_id = o.object_id AND olm.list_id = ANY(p_list_ids)
        ) = (SELECT COUNT(DISTINCT __list_id) FROM unnest(p_list_ids) __list_id))
        OR (v_list_ids_mode = 'none' AND o.object_id NOT IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
      )
      AND (p_has_photometry IS NULL OR o.has_photometry = p_has_photometry)
      AND (p_photo_z_min IS NULL OR o.photo_z >= p_photo_z_min)
      AND (p_photo_z_max IS NULL OR o.photo_z <= p_photo_z_max)
      AND (
        NOT v_comment_search_active
        -- Uncorrelated semijoin; see get_filtered_objects_paginated for rationale.
        OR o.object_id IN (
          SELECT c.object_id FROM comments c
          WHERE c.object_id IS NOT NULL
            AND c.is_deleted = false
            AND c.content ILIKE '%' || p_comment_search || '%'
            AND (
              p_comment_search_scope = 'everyone'
              OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
            )
          UNION
          SELECT t.object_id FROM comments c
          JOIN public.targets t ON t.target_id = c.target_id
          WHERE c.target_id IS NOT NULL
            AND c.is_deleted = false
            AND c.content ILIKE '%' || p_comment_search || '%'
            AND (
              p_comment_search_scope = 'everyone'
              OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
            )
        )
      )
  ),
  ranked AS (
    SELECT
      f.object_name,
      LAG(f.object_name) OVER w AS prev_name,
      LEAD(f.object_name) OVER w AS next_name,
      ROW_NUMBER() OVER w AS rn,
      -- Same window as the others (LAG/LEAD/ROW_NUMBER ignore the frame), so
      -- all four run in ONE WindowAgg; a separate COUNT(*) OVER () added a
      -- second pass with its own tuplestore, which spilled at prod's 3.5 MB
      -- work_mem.
      COUNT(*) OVER w AS total
    FROM filtered f
    WINDOW w AS (ORDER BY
      CASE WHEN v_sort_is_text AND p_sort_direction = 'asc' THEN f.sort_text END ASC NULLS LAST,
      CASE WHEN v_sort_is_text AND p_sort_direction = 'desc' THEN f.sort_text END DESC NULLS LAST,
      CASE WHEN NOT v_sort_is_text AND p_sort_direction = 'asc' THEN f.sort_num END ASC NULLS LAST,
      CASE WHEN NOT v_sort_is_text AND p_sort_direction = 'desc' THEN f.sort_num END DESC NULLS LAST,
      f.object_name ASC
      ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING)
  )
  SELECT r.prev_name, r.next_name, r.rn::BIGINT, r.total::BIGINT
  FROM ranked r
  WHERE r.object_name = p_current_object_name;

  IF NOT FOUND THEN
    RETURN QUERY SELECT NULL::TEXT, NULL::TEXT, 0::BIGINT, 0::BIGINT;
  END IF;
END;
$function$;

CREATE OR REPLACE FUNCTION public.get_csv_export_objects (
  p_program_slugs         text[],
  p_filter_programs       text[]           DEFAULT NULL::text[],
  p_fields                text[]           DEFAULT NULL::text[],
  p_gratings              text[]           DEFAULT NULL::text[],
  p_gratings_mode         text             DEFAULT 'any'::text,
  p_redshift_quality      integer[]        DEFAULT NULL::integer[],
  p_redshift_min          double precision DEFAULT NULL::double precision,
  p_redshift_max          double precision DEFAULT NULL::double precision,
  p_max_snr_min           double precision DEFAULT NULL::double precision,
  p_max_snr_max           double precision DEFAULT NULL::double precision,
  p_max_exposure_time_min double precision DEFAULT NULL::double precision,
  p_max_exposure_time_max double precision DEFAULT NULL::double precision,
  p_search                text             DEFAULT NULL::text,
  p_inspected_only        boolean          DEFAULT NULL::boolean,
  p_needs_review          boolean          DEFAULT NULL::boolean,
  p_list_ids              integer[]        DEFAULT NULL::integer[],
  p_list_ids_mode         text             DEFAULT 'any'::text,
  p_coord_ra              double precision DEFAULT NULL::double precision,
  p_coord_dec             double precision DEFAULT NULL::double precision,
  p_radius_degrees        double precision DEFAULT NULL::double precision,
  p_has_photometry        boolean          DEFAULT NULL::boolean,
  p_photo_z_min           double precision DEFAULT NULL::double precision,
  p_photo_z_max           double precision DEFAULT NULL::double precision,
  p_comment_search        text             DEFAULT NULL::text,
  p_comment_search_scope  text             DEFAULT NULL::text,
  p_comment_user_id       uuid             DEFAULT NULL::uuid,
  p_include_unpublished   boolean          DEFAULT false,
  p_line                  text             DEFAULT NULL::text,
  p_line_snr_min          double precision DEFAULT NULL::double precision,
  p_line_snr_max          double precision DEFAULT NULL::double precision,
  p_line_include_stale    boolean          DEFAULT false,
  p_band                  text             DEFAULT NULL::text,
  p_band_mag_min          double precision DEFAULT NULL::double precision,
  p_band_mag_max          double precision DEFAULT NULL::double precision,
  p_band_snr_min          double precision DEFAULT NULL::double precision,
  p_band_snr_max          double precision DEFAULT NULL::double precision,
  p_line_columns          jsonb            DEFAULT NULL::jsonb,
  p_band_columns          jsonb            DEFAULT NULL::jsonb,
  p_object_ids            integer[]        DEFAULT NULL::integer[],
  p_after_object_name     text             DEFAULT NULL::text,
  p_page_size             integer          DEFAULT 5000
)
  RETURNS TABLE (
    object_name         text,
    field               text,
    ra                  double precision,
    "dec"               double precision,
    redshift            numeric,
    redshift_quality    integer,
    redshift_inspected  numeric,
    redshift_auto       double precision,
    last_inspected_at   timestamp with time zone,
    last_inspected_by   text,
    last_data_change_at timestamp with time zone,
    needs_review        boolean,
    version             integer,
    n_targets           integer,
    n_spectra           integer,
    programs            text,
    gratings            text,
    max_snr             double precision,
    max_exposure_time   double precision,
    member_target_names text,
    distance            double precision,
    lists               text,
    has_photometry      boolean,
    photo_z             double precision,
    photo_z_err_lo      double precision,
    photo_z_err_hi      double precision,
    photometry          jsonb,
    line_snr            double precision,
    band_mag            double precision,
    band_snr            double precision,
    line_columns        jsonb,
    band_columns        jsonb
  )
  LANGUAGE plpgsql
  STABLE
  SET plan_cache_mode TO 'force_custom_plan'
  SET jit TO 'off'
  SET statement_timeout TO '120s'
  SET extra_float_digits TO '1'
  AS $function$
DECLARE
  v_line_object_ids INTEGER[];
  v_band_object_ids INTEGER[];
  v_filtered_program_slugs TEXT[];
  v_coord_search_active BOOLEAN;
  v_comment_search_active BOOLEAN;
  v_grating_filter_active BOOLEAN;
  v_scoped_filter BOOLEAN;
  v_scoped_sort BOOLEAN;
  v_exceptions public.object_scoped_values[];
  v_exception_ids INTEGER[];
  v_grating_candidates INTEGER[];
  v_program_candidates INTEGER[];
  v_gratings_mode TEXT;
  v_list_filter_active BOOLEAN;
  v_list_ids_mode TEXT;
  v_page_size INTEGER;
BEGIN
  v_coord_search_active := (p_coord_ra IS NOT NULL AND p_coord_dec IS NOT NULL AND p_radius_degrees IS NOT NULL);
  v_comment_search_active := (
    p_comment_search IS NOT NULL
    AND p_comment_search != ''
    AND p_comment_search_scope IN ('just_me', 'everyone')
  );
  v_grating_filter_active := (p_gratings IS NOT NULL AND array_length(p_gratings, 1) > 0);
  v_gratings_mode := COALESCE(p_gratings_mode, 'any');
  IF v_gratings_mode NOT IN ('any', 'all', 'none') THEN v_gratings_mode := 'any'; END IF;
  v_list_filter_active := (p_list_ids IS NOT NULL AND array_length(p_list_ids, 1) > 0);
  v_list_ids_mode := COALESCE(p_list_ids_mode, 'any');
  IF v_list_ids_mode NOT IN ('any', 'all', 'none') THEN v_list_ids_mode := 'any'; END IF;
  v_page_size := LEAST(GREATEST(COALESCE(p_page_size, 5000), 1), 10000);

  -- Emission-line filter: the viewer-visible object set with a measurement of
  -- p_line in the S/N bounds, materialized once per call (see
  -- objects_matching_line_filter for the invariants).
  IF p_line IS NOT NULL THEN
    v_line_object_ids := ARRAY(SELECT public.objects_matching_line_filter(
      p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false),
      p_program_slugs, p_include_unpublished));
  END IF;

  -- Photometry band filter: the objects whose photometry in p_band lies in the
  -- magnitude / S/N window, materialized once per call the same way (see
  -- objects_matching_band_filter for the invariants). Object-level even in the
  -- spectra RPCs — photometry belongs to the sky position, not the spectrum —
  -- so a spectrum matches iff its target's parent object does.
  IF p_band IS NOT NULL THEN
    v_band_object_ids := ARRAY(SELECT public.objects_matching_band_filter(
      p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max,
      p_program_slugs, p_include_unpublished));
  END IF;

  IF p_filter_programs IS NOT NULL AND array_length(p_filter_programs, 1) > 0 THEN
    SELECT ARRAY(SELECT unnest(p_program_slugs) INTERSECT SELECT unnest(p_filter_programs)) INTO v_filtered_program_slugs;
  ELSE v_filtered_program_slugs := p_program_slugs; END IF;
  IF v_filtered_program_slugs IS NULL OR array_length(v_filtered_program_slugs, 1) IS NULL THEN RETURN; END IF;




  -- The viewer's exceptions (object_aggregate_exceptions), computed once
  -- for every statement of the call and only when a filter or the sort
  -- reads an aggregate column; otherwise the statements read the stored
  -- columns and the page shows the viewer's values per row.
  v_scoped_filter := v_grating_filter_active OR false
    OR COALESCE(array_length(p_filter_programs, 1), 0) > 0
    OR p_max_snr_min IS NOT NULL OR p_max_snr_max IS NOT NULL
    OR p_max_exposure_time_min IS NOT NULL OR p_max_exposure_time_max IS NOT NULL
    OR p_search IS NOT NULL;
  v_scoped_sort := false;
  IF v_scoped_filter OR v_scoped_sort THEN
    v_exceptions := ARRAY(SELECT ROW(e.*)::public.object_scoped_values
                          FROM public.object_aggregate_exceptions(p_program_slugs, p_include_unpublished) e);
    v_exception_ids := ARRAY(SELECT (e).object_id FROM unnest(v_exceptions) e);
  END IF;
  -- Candidates for the monotone filters: every object outside the
  -- exceptions whose values can match is in the spectra / targets-side set
  -- (a superset of the viewer's, members of p_program_slugs); exceptions are
  -- always candidates. The exact test on the viewer's values
  -- (objects_scoped_with) runs on these only.
  IF v_grating_filter_active AND v_gratings_mode <> 'none' THEN
    v_grating_candidates := ARRAY(SELECT public.objects_matching_grating_filter(p_gratings, v_gratings_mode, p_program_slugs, p_include_unpublished));
  END IF;
  IF COALESCE(array_length(p_filter_programs, 1), 0) > 0 THEN
    v_program_candidates := ARRAY(SELECT DISTINCT t.object_id FROM public.targets t
                                  WHERE t.program_slug = ANY(v_filtered_program_slugs) AND t.object_id IS NOT NULL);
  END IF;
  RETURN QUERY
  -- Issue #490: page-first evaluation. The previous shape ran the per-row
  -- laterals (object_scoped_aggregates, photometry) for every row that passed
  -- the cheap filters — before the LIMIT — and the member_targets /
  -- visible_lists CTEs aggregated over the whole catalog, so per-page cost
  -- scaled with catalog size instead of page size. Select the page of ids
  -- first (cheap objects-only filters + keyset + LIMIT), then join the
  -- expensive work against just that page. MATERIALIZED fences the page so
  -- the planner can't push the laterals back under the LIMIT.
  WITH page_objects AS MATERIALIZED (
    SELECT o.object_id, o.object_name, o.field, o.ra, o.dec,
      o.redshift, o.redshift_quality,
      o.redshift_inspected, o.redshift_auto,
      o.last_inspected_at, o.last_inspected_by,
      o.last_data_change_at, o.needs_review, o.version,
      CASE WHEN v_coord_search_active THEN
        2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) + COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) * POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2))))
      ELSE NULL END AS distance,
      o.has_photometry, o.photo_z, o.photo_z_err_lo, o.photo_z_err_hi
    FROM public.objects_scoped_with(p_program_slugs, p_include_unpublished, v_exceptions, v_exception_ids) o
    WHERE (p_filter_programs IS NULL OR array_length(p_filter_programs, 1) IS NULL
           OR o.programs && v_filtered_program_slugs)
      -- candidate ids for the monotone filters (an id test, which RLS lets use
      -- the primary key; the array tests on objects cannot use their GIN
      -- indexes under RLS, && not being leakproof). aggregates_scoped is a
      -- constant per arm of objects_scoped_with, so the exceptions' arm drops
      -- the test and the stored arm keeps only the id test.
      AND (NOT v_grating_filter_active OR v_gratings_mode = 'none' OR (o.aggregates_scoped OR o.object_id = ANY(v_grating_candidates)))
      AND (COALESCE(array_length(p_filter_programs, 1), 0) = 0 OR (o.aggregates_scoped OR o.object_id = ANY(v_program_candidates)))
      AND o.is_active = true
      AND (p_include_unpublished OR o.has_published_spectrum)
      AND (p_fields IS NULL OR array_length(p_fields, 1) IS NULL OR o.field = ANY(p_fields))
      AND (
        NOT v_grating_filter_active
        -- the viewer's gratings (objects_scoped): published spectra of the
        -- programs they read, never a hidden sibling's
        OR (v_gratings_mode = 'any' AND o.gratings && p_gratings)
        OR (v_gratings_mode = 'all' AND o.gratings @> p_gratings)
        OR (v_gratings_mode = 'none' AND NOT o.gratings && p_gratings)
      )
      AND (p_redshift_quality IS NULL OR array_length(p_redshift_quality, 1) IS NULL OR o.redshift_quality = ANY(p_redshift_quality))
      AND (p_redshift_min IS NULL OR o.redshift >= p_redshift_min)
      AND (p_redshift_max IS NULL OR o.redshift <= p_redshift_max)
      AND (p_max_snr_min IS NULL OR o.max_snr >= p_max_snr_min)
      AND (p_max_snr_max IS NULL OR o.max_snr <= p_max_snr_max)
      AND (p_max_exposure_time_min IS NULL OR o.max_exposure_time >= p_max_exposure_time_min)
      AND (p_max_exposure_time_max IS NULL OR o.max_exposure_time <= p_max_exposure_time_max)
      AND (p_line IS NULL OR o.object_id = ANY(v_line_object_ids))
      AND (p_band IS NULL OR o.object_id = ANY(v_band_object_ids))
      AND (p_object_ids IS NULL OR o.object_id = ANY(p_object_ids))
      -- the viewer's search blob (the trigram pre-filter is above)
      AND (p_search IS NULL OR o.search_text ILIKE '%' || p_search || '%')
      AND (p_inspected_only IS NULL OR (p_inspected_only = TRUE AND o.redshift_quality > 0) OR (p_inspected_only = FALSE AND o.redshift_quality = 0))
      AND (p_needs_review IS NULL
        -- P3: the maintained badge flag (docs/design-needs-review.md), indexed
        OR o.needs_review = p_needs_review)
      AND (NOT v_coord_search_active OR (
        -- #527: RA box widened by 1/cos(dec); a cone that reaches a pole spans
        -- every RA, so the RA bound is dropped there (the box is only the index
        -- pre-filter; the Haversine cut below decides membership either way).
        (ABS(p_coord_dec) + p_radius_degrees >= 90
         OR o.ra BETWEEN (p_coord_ra - p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6))
                    AND (p_coord_ra + p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6)))
        AND o.dec BETWEEN (p_coord_dec - p_radius_degrees) AND (p_coord_dec + p_radius_degrees)
        -- Exact haversine cut lives inside the page selection (it used to be a
        -- post-CTE distance_filtered pass) so the LIMIT counts only surviving
        -- rows and the keyset cursor stays correct.
        AND 2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) + COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) * POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2)))) <= p_radius_degrees
      ))
      AND (
        NOT v_list_filter_active
        OR (v_list_ids_mode = 'any' AND o.object_id IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
        OR (v_list_ids_mode = 'all' AND (
            SELECT COUNT(DISTINCT olm.list_id) FROM object_list_members olm
            WHERE olm.object_id = o.object_id AND olm.list_id = ANY(p_list_ids)
        ) = (SELECT COUNT(DISTINCT __list_id) FROM unnest(p_list_ids) __list_id))
        OR (v_list_ids_mode = 'none' AND o.object_id NOT IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
      )
      AND (p_has_photometry IS NULL OR o.has_photometry = p_has_photometry)
      AND (p_photo_z_min IS NULL OR o.photo_z >= p_photo_z_min)
      AND (p_photo_z_max IS NULL OR o.photo_z <= p_photo_z_max)
      AND (
        NOT v_comment_search_active
        -- Uncorrelated semijoin; see get_filtered_objects_paginated for rationale.
        OR o.object_id IN (
          SELECT c.object_id FROM comments c
          WHERE c.object_id IS NOT NULL
            AND c.is_deleted = false
            AND c.content ILIKE '%' || p_comment_search || '%'
            AND (
              p_comment_search_scope = 'everyone'
              OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
            )
          UNION
          SELECT t.object_id FROM comments c
          JOIN public.targets t ON t.target_id = c.target_id
          WHERE c.target_id IS NOT NULL
            AND c.is_deleted = false
            AND c.content ILIKE '%' || p_comment_search || '%'
            AND (
              p_comment_search_scope = 'everyone'
              OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
            )
        )
      )
    ORDER BY o.object_name ASC
    LIMIT v_page_size
  )
  -- Then each display column of the page row is a per-row lookup on a key
  -- (the #619 plan shape, see object_line_values): member targets on
  -- targets.object_id, lists on object_list_members.object_id, the bands on
  -- the newest cross-match, Line S/N / Mag on lines (object_id, line) and
  -- photometry (object_id, band). Joining whole-catalog sets instead (CTEs,
  -- the object_*_values helpers) let the planner pick nested loops that
  -- rescanned the set once per page row: a band-filtered page took 27 s. A
  -- per-row call of a function that runs its own query (bands_jsonb_of) is
  -- no better: its RLS init plans re-run per call, 1.3 ms a row. Written
  -- inline, every lookup is one query, so RLS evaluates once per statement.
  --
  -- The Line S/N and Mag lookups apply the scope of object_line_values /
  -- object_band_values: the explicit scope (p_program_slugs, published,
  -- stale) here, and the tables' RLS for the caller's access, which
  -- is the predicate those SECURITY DEFINER helpers copy as their gate 2. The
  -- windows are the same HAVING on the same aggregates, so a cell never
  -- shows a value outside the window that admitted the row.
  SELECT po.object_name, po.field, po.ra, po.dec,
    po.redshift, po.redshift_quality,
    po.redshift_inspected, po.redshift_auto,
    po.last_inspected_at, po.last_inspected_by,
    po.last_data_change_at, po.needs_review, po.version,
    -- Aggregates scoped to accessible (+ filtered) programs so mixed-program
    -- objects don't export proprietary member metadata. See
    -- object_scoped_aggregates().
    sa.n_targets, sa.n_spectra,
    array_to_string(sa.programs, ';') AS programs,
    array_to_string(sa.gratings, ';') AS gratings,
    sa.max_snr, sa.max_exposure_time,
    mt.member_target_names, po.distance, vl.lists,
    po.has_photometry, po.photo_z, po.photo_z_err_lo, po.photo_z_err_hi,
    phot.photometry,
    lv.snr AS line_snr,
    bv.mag AS band_mag,
    bv.snr AS band_snr,
    lc.line_columns,
    bc.band_columns
  FROM page_objects po
  LEFT JOIN LATERAL public.object_scoped_aggregates(po.object_id, v_filtered_program_slugs, p_include_unpublished) sa ON true
  LEFT JOIN LATERAL (
    SELECT string_agg(t.target_name, ';' ORDER BY t.target_name) AS member_target_names
    FROM public.targets t
    WHERE t.object_id = po.object_id AND t.program_slug = ANY(v_filtered_program_slugs)
  ) mt ON true
  LEFT JOIN LATERAL (
    SELECT string_agg(ol.slug, ';' ORDER BY ol.slug) AS lists
    FROM object_list_members olm
    JOIN object_lists ol ON ol.id = olm.list_id
    WHERE olm.object_id = po.object_id
      AND (ol.created_by = auth.uid() OR ol.visibility IN ('public_read', 'public_edit')
           OR ol.id IN (SELECT list_id FROM object_list_shares WHERE user_id = auth.uid()))
  ) vl ON true
  -- the newest cross-match's bands, in bands_jsonb_of's shape
  LEFT JOIN LATERAL (
    SELECT jsonb_build_object(
             'flux_unit', 'uJy',
             'bands', COALESCE(jsonb_object_agg(b.band,
                        jsonb_build_object('flux', b.flux, 'flux_err', b.flux_err, 'snr', b.snr, 'mag', b.mag)
                        || CASE WHEN b.wav IS NULL THEN '{}'::jsonb
                                ELSE jsonb_build_object('wav', b.wav, 'wav_min', b.wav_min, 'wav_max', b.wav_max) END)
                      FILTER (WHERE b.band IS NOT NULL),
                      '{}'::jsonb)) AS photometry
    FROM (SELECT op.match_id FROM public.catalog_matches op
          WHERE op.object_id = po.object_id ORDER BY op.updated_at DESC LIMIT 1) m
    LEFT JOIN public.photometry b ON b.match_id = m.match_id
    GROUP BY m.match_id
  ) phot ON true
  -- 'Line S/N': the best S/N over the object's fits of p_line
  LEFT JOIN LATERAL (
    SELECT max(l.snr) AS snr
    FROM public.lines l
    CROSS JOIN LATERAL (
      SELECT f.program_slug, f.stale_redshift
      FROM public.line_fits f WHERE f.spectrum_id = l.spectrum_id LIMIT 1
    ) f
    CROSS JOIN LATERAL (
      SELECT s.deploy_status FROM public.spectra s WHERE s.spectrum_id = l.spectrum_id LIMIT 1
    ) s
    WHERE p_line IS NOT NULL
      AND l.object_id = po.object_id AND l.line = p_line AND l.snr IS NOT NULL
      AND f.program_slug = ANY(p_program_slugs)
      AND (p_include_unpublished OR s.deploy_status = 'published')
      AND (COALESCE(p_line_include_stale, false) OR NOT f.stale_redshift)
    HAVING (p_line_snr_min IS NULL OR max(l.snr) >= p_line_snr_min)
       AND (p_line_snr_max IS NULL OR max(l.snr) <= p_line_snr_max)
  ) lv ON true
  -- Mag / Band S/N: min magnitude and max S/N over the object's matches in p_band
  LEFT JOIN LATERAL (
    SELECT min(b.mag) AS mag, max(b.snr) AS snr
    FROM public.photometry b
    WHERE p_band IS NOT NULL AND b.object_id = po.object_id AND b.band = p_band
    HAVING (p_band_mag_min IS NULL OR min(b.mag) >= p_band_mag_min)
       AND (p_band_mag_max IS NULL OR min(b.mag) <= p_band_mag_max)
       AND (p_band_snr_min IS NULL OR max(b.snr) >= p_band_snr_min)
       AND (p_band_snr_max IS NULL OR max(b.snr) <= p_band_snr_max)
  ) bv ON true
  -- the several-columns maps (object_line_columns / object_band_columns, per row)
  LEFT JOIN LATERAL (
    SELECT jsonb_object_agg(pl.line, jsonb_build_object('snr', pl.snr, 'flux', pl.flux)) AS line_columns
    FROM (
      SELECT spec.line, max(l.snr) AS snr,
             (array_agg(l.flux ORDER BY l.snr DESC NULLS LAST))[1] AS flux
      FROM jsonb_each(CASE WHEN jsonb_typeof(p_line_columns) = 'object' THEN p_line_columns ELSE '{}'::jsonb END) spec(line, w)
      JOIN public.lines l ON l.object_id = po.object_id AND l.line = spec.line
      CROSS JOIN LATERAL (
        SELECT f.program_slug, f.stale_redshift
        FROM public.line_fits f WHERE f.spectrum_id = l.spectrum_id LIMIT 1
      ) f
      CROSS JOIN LATERAL (
        SELECT s.deploy_status FROM public.spectra s WHERE s.spectrum_id = l.spectrum_id LIMIT 1
      ) s
      WHERE l.snr IS NOT NULL
        AND f.program_slug = ANY(p_program_slugs)
        AND (p_include_unpublished OR s.deploy_status = 'published')
        AND (COALESCE(p_line_include_stale, false) OR NOT f.stale_redshift)
      GROUP BY spec.line, spec.w
      HAVING ((spec.w ->> 'snr_min') IS NULL OR max(l.snr) >= (spec.w ->> 'snr_min')::double precision)
         AND ((spec.w ->> 'snr_max') IS NULL OR max(l.snr) <= (spec.w ->> 'snr_max')::double precision)
    ) pl
  ) lc ON true
  LEFT JOIN LATERAL (
    SELECT jsonb_object_agg(pb.band, jsonb_build_object('mag', pb.mag, 'snr', pb.snr)) AS band_columns
    FROM (
      SELECT spec.band, min(b.mag) AS mag, max(b.snr) AS snr
      FROM jsonb_each(CASE WHEN jsonb_typeof(p_band_columns) = 'object' THEN p_band_columns ELSE '{}'::jsonb END) spec(band, w)
      JOIN public.photometry b ON b.object_id = po.object_id AND b.band = spec.band
      GROUP BY spec.band, spec.w
      HAVING ((spec.w ->> 'mag_min') IS NULL OR min(b.mag) >= (spec.w ->> 'mag_min')::double precision)
         AND ((spec.w ->> 'mag_max') IS NULL OR min(b.mag) <= (spec.w ->> 'mag_max')::double precision)
         AND ((spec.w ->> 'snr_min') IS NULL OR max(b.snr) >= (spec.w ->> 'snr_min')::double precision)
         AND ((spec.w ->> 'snr_max') IS NULL OR max(b.snr) <= (spec.w ->> 'snr_max')::double precision)
    ) pb
  ) bc ON true
  ORDER BY po.object_name ASC;
END;
$function$;

CREATE OR REPLACE FUNCTION public.get_filtered_object_ids (
  p_program_slugs         text[],
  p_filter_programs       text[]           DEFAULT NULL::text[],
  p_fields                text[]           DEFAULT NULL::text[],
  p_gratings              text[]           DEFAULT NULL::text[],
  p_gratings_mode         text             DEFAULT 'any'::text,
  p_observations          text[]           DEFAULT NULL::text[],
  p_redshift_quality      integer[]        DEFAULT NULL::integer[],
  p_redshift_min          double precision DEFAULT NULL::double precision,
  p_redshift_max          double precision DEFAULT NULL::double precision,
  p_max_snr_min           double precision DEFAULT NULL::double precision,
  p_max_snr_max           double precision DEFAULT NULL::double precision,
  p_max_exposure_time_min double precision DEFAULT NULL::double precision,
  p_max_exposure_time_max double precision DEFAULT NULL::double precision,
  p_search                text             DEFAULT NULL::text,
  p_inspected_only        boolean          DEFAULT NULL::boolean,
  p_needs_review          boolean          DEFAULT NULL::boolean,
  p_list_ids              integer[]        DEFAULT NULL::integer[],
  p_list_ids_mode         text             DEFAULT 'any'::text,
  p_coord_ra              double precision DEFAULT NULL::double precision,
  p_coord_dec             double precision DEFAULT NULL::double precision,
  p_radius_degrees        double precision DEFAULT NULL::double precision,
  p_has_photometry        boolean          DEFAULT NULL::boolean,
  p_photo_z_min           double precision DEFAULT NULL::double precision,
  p_photo_z_max           double precision DEFAULT NULL::double precision,
  p_comment_search        text             DEFAULT NULL::text,
  p_comment_search_scope  text             DEFAULT NULL::text,
  p_comment_user_id       uuid             DEFAULT NULL::uuid,
  p_sort_column           text             DEFAULT 'object_name'::text,
  p_sort_direction        text             DEFAULT 'asc'::text,
  p_include_unpublished   boolean          DEFAULT false,
  p_line                  text             DEFAULT NULL::text,
  p_line_snr_min          double precision DEFAULT NULL::double precision,
  p_line_snr_max          double precision DEFAULT NULL::double precision,
  p_line_include_stale    boolean          DEFAULT false,
  p_band                  text             DEFAULT NULL::text,
  p_band_mag_min          double precision DEFAULT NULL::double precision,
  p_band_mag_max          double precision DEFAULT NULL::double precision,
  p_band_snr_min          double precision DEFAULT NULL::double precision,
  p_band_snr_max          double precision DEFAULT NULL::double precision,
  p_line_columns          jsonb            DEFAULT NULL::jsonb,
  p_band_columns          jsonb            DEFAULT NULL::jsonb,
  p_object_ids            integer[]        DEFAULT NULL::integer[]
)
  RETURNS TABLE (
    object_name text
  )
  LANGUAGE plpgsql
  STABLE
  SET plan_cache_mode TO 'force_custom_plan'
  AS $function$
DECLARE
  v_line_object_ids INTEGER[];
  v_band_object_ids INTEGER[];
  v_filtered_program_slugs TEXT[];
  v_coord_search_active BOOLEAN;
  v_comment_search_active BOOLEAN;
  v_grating_filter_active BOOLEAN;
  v_scoped_filter BOOLEAN;
  v_scoped_sort BOOLEAN;
  v_exceptions public.object_scoped_values[];
  v_exception_ids INTEGER[];
  v_grating_candidates INTEGER[];
  v_program_candidates INTEGER[];
  v_observation_candidates INTEGER[];
  v_gratings_mode TEXT;
  v_observation_filter_active BOOLEAN;
  v_list_filter_active BOOLEAN;
  v_list_ids_mode TEXT;
BEGIN
  v_coord_search_active := (p_coord_ra IS NOT NULL AND p_coord_dec IS NOT NULL AND p_radius_degrees IS NOT NULL);
  v_comment_search_active := (
    p_comment_search IS NOT NULL
    AND p_comment_search != ''
    AND p_comment_search_scope IN ('just_me', 'everyone')
  );
  v_grating_filter_active := (p_gratings IS NOT NULL AND array_length(p_gratings, 1) > 0);
  v_gratings_mode := COALESCE(p_gratings_mode, 'any');
  IF v_gratings_mode NOT IN ('any', 'all', 'none') THEN
    v_gratings_mode := 'any';
  END IF;
  v_list_filter_active := (p_list_ids IS NOT NULL AND array_length(p_list_ids, 1) > 0);
  v_list_ids_mode := COALESCE(p_list_ids_mode, 'any');
  IF v_list_ids_mode NOT IN ('any', 'all', 'none') THEN
    v_list_ids_mode := 'any';
  END IF;

  IF p_sort_direction NOT IN ('asc', 'desc') THEN
    p_sort_direction := 'asc';
  END IF;

  IF NOT (p_sort_column IN (
    'object_name', 'field', 'ra', 'dec', 'redshift', 'redshift_quality',
    'n_targets', 'n_spectra', 'max_snr', 'max_exposure_time', 'photo_z'
  ) OR (p_sort_column = 'distance' AND v_coord_search_active)
    OR (p_sort_column = 'line_snr' AND p_line IS NOT NULL)
    OR (p_sort_column IN ('band_mag', 'band_snr') AND p_band IS NOT NULL)
    OR public.measurement_sort_key(p_sort_column, p_line_columns, p_band_columns) IS NOT NULL) THEN
    p_sort_column := 'object_name';
  END IF;

  -- Intersect user-accessible programs with filter selection
  -- Emission-line filter: the viewer-visible object set with a measurement of
  -- p_line in the S/N bounds, materialized once per call (see
  -- objects_matching_line_filter for the invariants).
  IF p_line IS NOT NULL THEN
    v_line_object_ids := ARRAY(SELECT public.objects_matching_line_filter(
      p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false),
      p_program_slugs, p_include_unpublished));
  END IF;

  -- Photometry band filter: the objects whose photometry in p_band lies in the
  -- magnitude / S/N window, materialized once per call the same way (see
  -- objects_matching_band_filter for the invariants). Object-level even in the
  -- spectra RPCs — photometry belongs to the sky position, not the spectrum —
  -- so a spectrum matches iff its target's parent object does.
  IF p_band IS NOT NULL THEN
    v_band_object_ids := ARRAY(SELECT public.objects_matching_band_filter(
      p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max,
      p_program_slugs, p_include_unpublished));
  END IF;

  IF p_filter_programs IS NOT NULL AND array_length(p_filter_programs, 1) > 0 THEN
    SELECT ARRAY(
      SELECT unnest(p_program_slugs)
      INTERSECT
      SELECT unnest(p_filter_programs)
    ) INTO v_filtered_program_slugs;
  ELSE
    v_filtered_program_slugs := p_program_slugs;
  END IF;

  IF v_filtered_program_slugs IS NULL OR array_length(v_filtered_program_slugs, 1) IS NULL THEN
    RETURN;
  END IF;


  -- COALESCE: array_length('{}',1) is NULL, and a NULL flag would make the
  -- NOT-flag predicate below reject every row instead of treating an empty
  -- selection as no filter (the pre-#491 predicate's explicit behavior).
  v_observation_filter_active := (p_observations IS NOT NULL AND COALESCE(array_length(p_observations, 1), 0) > 0);

  -- The viewer's exceptions (object_aggregate_exceptions), computed once
  -- for every statement of the call and only when a filter or the sort
  -- reads an aggregate column; otherwise the statements read the stored
  -- columns and the page shows the viewer's values per row.
  v_scoped_filter := v_grating_filter_active OR v_observation_filter_active
    OR COALESCE(array_length(p_filter_programs, 1), 0) > 0
    OR p_max_snr_min IS NOT NULL OR p_max_snr_max IS NOT NULL
    OR p_max_exposure_time_min IS NOT NULL OR p_max_exposure_time_max IS NOT NULL
    OR p_search IS NOT NULL;
  v_scoped_sort := p_sort_column IN ('n_targets', 'n_spectra', 'max_snr', 'max_exposure_time');
  IF v_scoped_filter OR v_scoped_sort THEN
    v_exceptions := ARRAY(SELECT ROW(e.*)::public.object_scoped_values
                          FROM public.object_aggregate_exceptions(p_program_slugs, p_include_unpublished) e);
    v_exception_ids := ARRAY(SELECT (e).object_id FROM unnest(v_exceptions) e);
  END IF;
  -- Candidates for the monotone filters: every object outside the
  -- exceptions whose values can match is in the spectra / targets-side set
  -- (a superset of the viewer's, members of p_program_slugs); exceptions are
  -- always candidates. The exact test on the viewer's values
  -- (objects_scoped_with) runs on these only.
  IF v_grating_filter_active AND v_gratings_mode <> 'none' THEN
    v_grating_candidates := ARRAY(SELECT public.objects_matching_grating_filter(p_gratings, v_gratings_mode, p_program_slugs, p_include_unpublished));
  END IF;
  IF v_observation_filter_active THEN
    v_observation_candidates := ARRAY(SELECT public.objects_matching_observation_filter(p_observations, p_program_slugs, p_include_unpublished));
  END IF;
  IF COALESCE(array_length(p_filter_programs, 1), 0) > 0 THEN
    v_program_candidates := ARRAY(SELECT DISTINCT t.object_id FROM public.targets t
                                  WHERE t.program_slug = ANY(v_filtered_program_slugs) AND t.object_id IS NOT NULL);
  END IF;

  RETURN QUERY
  SELECT o.object_name
  FROM public.objects_scoped_with(p_program_slugs, p_include_unpublished, v_exceptions, v_exception_ids) o
  -- band values (Mag / Band S/N columns + sort keys): one caller-scoped scan per statement, hash-joined; NULLs when no band filter is active
  LEFT JOIN public.object_band_values(p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max, p_program_slugs, p_include_unpublished) bv ON bv.object_id = o.object_id
  -- line values ('Line S/N' column + line_snr sort key): one caller-scoped scan per statement, hash-joined; NULLs when no line filter is active (#619)
  LEFT JOIN public.object_line_values(p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false), p_program_slugs, p_include_unpublished) lv ON lv.object_id = o.object_id
  LEFT JOIN public.object_line_columns(p_line_columns, COALESCE(p_line_include_stale, false), p_program_slugs, p_include_unpublished) lc ON lc.object_id = o.object_id
  LEFT JOIN public.object_band_columns(p_band_columns, p_program_slugs, p_include_unpublished) bc ON bc.object_id = o.object_id
  WHERE
    (p_filter_programs IS NULL OR array_length(p_filter_programs, 1) IS NULL
           OR o.programs && v_filtered_program_slugs)
      -- candidate ids for the monotone filters (an id test, which RLS lets use
      -- the primary key; the array tests on objects cannot use their GIN
      -- indexes under RLS, && not being leakproof). aggregates_scoped is a
      -- constant per arm of objects_scoped_with, so the exceptions' arm drops
      -- the test and the stored arm keeps only the id test.
      AND (NOT v_grating_filter_active OR v_gratings_mode = 'none' OR (o.aggregates_scoped OR o.object_id = ANY(v_grating_candidates)))
      AND (NOT v_observation_filter_active OR (o.aggregates_scoped OR o.object_id = ANY(v_observation_candidates)))
      AND (COALESCE(array_length(p_filter_programs, 1), 0) = 0 OR (o.aggregates_scoped OR o.object_id = ANY(v_program_candidates)))
    AND o.is_active = true
    AND (p_include_unpublished OR o.has_published_spectrum)
    AND (p_fields IS NULL OR array_length(p_fields, 1) IS NULL OR o.field = ANY(p_fields))
    AND (
      NOT v_grating_filter_active
      -- the viewer's gratings (objects_scoped): published spectra of the
      -- programs they read, never a hidden sibling's
      OR (v_gratings_mode = 'any' AND o.gratings && p_gratings)
      OR (v_gratings_mode = 'all' AND o.gratings @> p_gratings)
      OR (v_gratings_mode = 'none' AND NOT o.gratings && p_gratings)
    )
    AND (
      NOT v_observation_filter_active
      -- the viewer's observations (objects_scoped)
      OR o.observations && p_observations
    )
    AND (p_redshift_quality IS NULL OR array_length(p_redshift_quality, 1) IS NULL OR o.redshift_quality = ANY(p_redshift_quality))
    AND (p_redshift_min IS NULL OR o.redshift >= p_redshift_min)
    AND (p_redshift_max IS NULL OR o.redshift <= p_redshift_max)
    AND (p_max_snr_min IS NULL OR o.max_snr >= p_max_snr_min)
    AND (p_max_snr_max IS NULL OR o.max_snr <= p_max_snr_max)
    AND (p_max_exposure_time_min IS NULL OR o.max_exposure_time >= p_max_exposure_time_min)
    AND (p_max_exposure_time_max IS NULL OR o.max_exposure_time <= p_max_exposure_time_max)
    AND (p_line IS NULL OR o.object_id = ANY(v_line_object_ids))
    AND (p_band IS NULL OR o.object_id = ANY(v_band_object_ids))
    AND (p_object_ids IS NULL OR o.object_id = ANY(p_object_ids))
    -- the viewer's search blob (the trigram pre-filter is above)
    AND (p_search IS NULL OR o.search_text ILIKE '%' || p_search || '%')
    AND (
      p_inspected_only IS NULL
      OR (p_inspected_only = TRUE AND o.redshift_quality > 0)
      OR (p_inspected_only = FALSE AND o.redshift_quality = 0)
    )
    AND (
      p_needs_review IS NULL
        -- P3: the maintained badge flag (docs/design-needs-review.md), indexed
        OR o.needs_review = p_needs_review
    )
    AND (
      NOT v_coord_search_active
      OR (
        -- #527: RA box widened by 1/cos(dec); a cone that reaches a pole spans
        -- every RA, so the RA bound is dropped there (the box is only the index
        -- pre-filter; the Haversine cut below decides membership either way).
        (ABS(p_coord_dec) + p_radius_degrees >= 90
         OR o.ra BETWEEN (p_coord_ra - p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6))
                    AND (p_coord_ra + p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6)))
        AND o.dec BETWEEN (p_coord_dec - p_radius_degrees) AND (p_coord_dec + p_radius_degrees)
        AND 2 * DEGREES(ASIN(SQRT(
          POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) +
          COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) *
          POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2)
        ))) <= p_radius_degrees
      )
    )
    AND (
      NOT v_list_filter_active
      OR (v_list_ids_mode = 'any' AND o.object_id IN (
          SELECT olm.object_id FROM object_list_members olm
          WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
      ))
      OR (v_list_ids_mode = 'all' AND (
          SELECT COUNT(DISTINCT olm.list_id) FROM object_list_members olm
          WHERE olm.object_id = o.object_id AND olm.list_id = ANY(p_list_ids)
      ) = (SELECT COUNT(DISTINCT __list_id) FROM unnest(p_list_ids) __list_id))
      OR (v_list_ids_mode = 'none' AND o.object_id NOT IN (
          SELECT olm.object_id FROM object_list_members olm
          WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
      ))
    )
    AND (
      NOT v_comment_search_active
      -- Uncorrelated semijoin; see get_filtered_objects_paginated for rationale.
      OR o.object_id IN (
        SELECT c.object_id FROM comments c
        WHERE c.object_id IS NOT NULL
          AND c.is_deleted = false
          AND c.content ILIKE '%' || p_comment_search || '%'
          AND (
            p_comment_search_scope = 'everyone'
            OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
          )
        UNION
        SELECT t.object_id FROM comments c
        JOIN public.targets t ON t.target_id = c.target_id
        WHERE c.target_id IS NOT NULL
          AND c.is_deleted = false
          AND c.content ILIKE '%' || p_comment_search || '%'
          AND (
            p_comment_search_scope = 'everyone'
            OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
          )
      )
    )
  ORDER BY
    CASE WHEN p_sort_column = 'distance' AND p_sort_direction = 'asc' THEN
      2 * DEGREES(ASIN(SQRT(
        POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) +
        COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) *
        POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2)
      ))) END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'distance' AND p_sort_direction = 'desc' THEN
      2 * DEGREES(ASIN(SQRT(
        POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) +
        COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) *
        POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2)
      ))) END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'object_name' AND p_sort_direction = 'asc' THEN o.object_name END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'object_name' AND p_sort_direction = 'desc' THEN o.object_name END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'field' AND p_sort_direction = 'asc' THEN o.field END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'field' AND p_sort_direction = 'desc' THEN o.field END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'ra' AND p_sort_direction = 'asc' THEN o.ra END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'ra' AND p_sort_direction = 'desc' THEN o.ra END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'dec' AND p_sort_direction = 'asc' THEN o.dec END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'dec' AND p_sort_direction = 'desc' THEN o.dec END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'redshift' AND p_sort_direction = 'asc' THEN o.redshift END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'redshift' AND p_sort_direction = 'desc' THEN o.redshift END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'redshift_quality' AND p_sort_direction = 'asc' THEN o.redshift_quality END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'redshift_quality' AND p_sort_direction = 'desc' THEN o.redshift_quality END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'n_targets' AND p_sort_direction = 'asc' THEN o.n_targets END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'n_targets' AND p_sort_direction = 'desc' THEN o.n_targets END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'n_spectra' AND p_sort_direction = 'asc' THEN o.n_spectra END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'n_spectra' AND p_sort_direction = 'desc' THEN o.n_spectra END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'max_snr' AND p_sort_direction = 'asc' THEN o.max_snr END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'max_snr' AND p_sort_direction = 'desc' THEN o.max_snr END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'line_snr' AND p_sort_direction = 'asc' THEN lv.snr END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'line_snr' AND p_sort_direction = 'desc' THEN lv.snr END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'band_mag' AND p_sort_direction = 'asc' THEN bv.mag END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'band_mag' AND p_sort_direction = 'desc' THEN bv.mag END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'band_snr' AND p_sort_direction = 'asc' THEN bv.snr END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'band_snr' AND p_sort_direction = 'desc' THEN bv.snr END DESC NULLS LAST,
    -- 'line_snr:<line>' / 'band_mag:<band>' / 'band_snr:<band>' (phase 3c)
    CASE WHEN p_sort_column LIKE 'line_snr:%' AND p_sort_direction = 'asc' THEN (lc.line_columns -> split_part(p_sort_column, ':', 2) ->> 'snr')::double precision END ASC NULLS LAST,
    CASE WHEN p_sort_column LIKE 'line_snr:%' AND p_sort_direction = 'desc' THEN (lc.line_columns -> split_part(p_sort_column, ':', 2) ->> 'snr')::double precision END DESC NULLS LAST,
    CASE WHEN p_sort_column LIKE 'band_mag:%' AND p_sort_direction = 'asc' THEN (bc.band_columns -> split_part(p_sort_column, ':', 2) ->> 'mag')::double precision END ASC NULLS LAST,
    CASE WHEN p_sort_column LIKE 'band_mag:%' AND p_sort_direction = 'desc' THEN (bc.band_columns -> split_part(p_sort_column, ':', 2) ->> 'mag')::double precision END DESC NULLS LAST,
    CASE WHEN p_sort_column LIKE 'band_snr:%' AND p_sort_direction = 'asc' THEN (bc.band_columns -> split_part(p_sort_column, ':', 2) ->> 'snr')::double precision END ASC NULLS LAST,
    CASE WHEN p_sort_column LIKE 'band_snr:%' AND p_sort_direction = 'desc' THEN (bc.band_columns -> split_part(p_sort_column, ':', 2) ->> 'snr')::double precision END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'max_exposure_time' AND p_sort_direction = 'asc' THEN o.max_exposure_time END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'max_exposure_time' AND p_sort_direction = 'desc' THEN o.max_exposure_time END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'photo_z' AND p_sort_direction = 'asc' THEN o.photo_z END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'photo_z' AND p_sort_direction = 'desc' THEN o.photo_z END DESC NULLS LAST,
    o.object_name ASC;
END;
$function$;

CREATE OR REPLACE FUNCTION public.get_filtered_objects_paginated (
  p_program_slugs             text[],
  p_filter_programs           text[]           DEFAULT NULL::text[],
  p_fields                    text[]           DEFAULT NULL::text[],
  p_gratings                  text[]           DEFAULT NULL::text[],
  p_gratings_mode             text             DEFAULT 'any'::text,
  p_observations              text[]           DEFAULT NULL::text[],
  p_redshift_quality          integer[]        DEFAULT NULL::integer[],
  p_redshift_min              double precision DEFAULT NULL::double precision,
  p_redshift_max              double precision DEFAULT NULL::double precision,
  p_max_snr_min               double precision DEFAULT NULL::double precision,
  p_max_snr_max               double precision DEFAULT NULL::double precision,
  p_max_exposure_time_min     double precision DEFAULT NULL::double precision,
  p_max_exposure_time_max     double precision DEFAULT NULL::double precision,
  p_search                    text             DEFAULT NULL::text,
  p_inspected_only            boolean          DEFAULT NULL::boolean,
  p_needs_review              boolean          DEFAULT NULL::boolean,
  p_list_ids                  integer[]        DEFAULT NULL::integer[],
  p_list_ids_mode             text             DEFAULT 'any'::text,
  p_coord_ra                  double precision DEFAULT NULL::double precision,
  p_coord_dec                 double precision DEFAULT NULL::double precision,
  p_radius_degrees            double precision DEFAULT NULL::double precision,
  p_has_photometry            boolean          DEFAULT NULL::boolean,
  p_photo_z_min               double precision DEFAULT NULL::double precision,
  p_photo_z_max               double precision DEFAULT NULL::double precision,
  p_comment_search            text             DEFAULT NULL::text,
  p_comment_search_scope      text             DEFAULT NULL::text,
  p_comment_user_id           uuid             DEFAULT NULL::uuid,
  p_sort_column               text             DEFAULT 'object_name'::text,
  p_sort_direction            text             DEFAULT 'asc'::text,
  p_page                      integer          DEFAULT 1,
  p_page_size                 integer          DEFAULT 50,
  p_include_unpublished       boolean          DEFAULT false,
  p_line                      text             DEFAULT NULL::text,
  p_line_snr_min              double precision DEFAULT NULL::double precision,
  p_line_snr_max              double precision DEFAULT NULL::double precision,
  p_line_include_stale        boolean          DEFAULT false,
  p_band                      text             DEFAULT NULL::text,
  p_band_mag_min              double precision DEFAULT NULL::double precision,
  p_band_mag_max              double precision DEFAULT NULL::double precision,
  p_band_snr_min              double precision DEFAULT NULL::double precision,
  p_band_snr_max              double precision DEFAULT NULL::double precision,
  p_include_count             boolean          DEFAULT true,
  p_after_sort_text           text             DEFAULT NULL::text,
  p_after_sort_num            double precision DEFAULT NULL::double precision,
  p_after_tiebreak            text[]           DEFAULT NULL::text[],
  p_viewer_id                 uuid             DEFAULT NULL::uuid,
  p_object_ids                integer[]        DEFAULT NULL::integer[],
  p_line_columns              jsonb            DEFAULT NULL::jsonb,
  p_band_columns              jsonb            DEFAULT NULL::jsonb,
  p_measurements_display_only boolean          DEFAULT false
)
  RETURNS TABLE (
    targets        jsonb,
    total_count    bigint,
    page           integer,
    page_size      integer,
    has_more       boolean,
    next_sort_text text,
    next_sort_num  double precision,
    next_tiebreak  text[]
  )
  LANGUAGE plpgsql
  STABLE
  SET plan_cache_mode TO 'force_custom_plan'
  AS $function$
DECLARE
  v_line_object_ids INTEGER[];
  v_band_object_ids INTEGER[];
  v_filtered_program_slugs TEXT[];
  v_coord_search_active BOOLEAN;
  v_comment_search_active BOOLEAN;
  v_grating_filter_active BOOLEAN;
  v_scoped_filter BOOLEAN;
  v_scoped_sort BOOLEAN;
  v_exceptions public.object_scoped_values[];
  v_exception_ids INTEGER[];
  v_grating_candidates INTEGER[];
  v_program_candidates INTEGER[];
  v_observation_candidates INTEGER[];
  v_gratings_mode TEXT;
  v_observation_filter_active BOOLEAN;
  v_list_filter_active BOOLEAN;
  v_list_ids_mode TEXT;
  v_offset INTEGER;
  v_total_count BIGINT;
  v_sort_is_text BOOLEAN;
  v_keyset_active BOOLEAN;
BEGIN
  p_page := COALESCE(p_page, 1);
  p_page_size := COALESCE(p_page_size, 50);
  v_coord_search_active := (p_coord_ra IS NOT NULL AND p_coord_dec IS NOT NULL AND p_radius_degrees IS NOT NULL);
  v_comment_search_active := (
    p_comment_search IS NOT NULL
    AND p_comment_search != ''
    AND p_comment_search_scope IN ('just_me', 'everyone')
  );
  v_grating_filter_active := (p_gratings IS NOT NULL AND array_length(p_gratings, 1) > 0);
  v_gratings_mode := COALESCE(p_gratings_mode, 'any');
  IF v_gratings_mode NOT IN ('any', 'all', 'none') THEN
    v_gratings_mode := 'any';
  END IF;
  v_list_filter_active := (p_list_ids IS NOT NULL AND array_length(p_list_ids, 1) > 0);
  v_list_ids_mode := COALESCE(p_list_ids_mode, 'any');
  IF v_list_ids_mode NOT IN ('any', 'all', 'none') THEN
    v_list_ids_mode := 'any';
  END IF;

  IF p_sort_direction NOT IN ('asc', 'desc') THEN
    p_sort_direction := 'asc';
  END IF;

  IF NOT (p_sort_column IN (
    'object_name', 'field', 'ra', 'dec', 'redshift', 'redshift_quality',
    'n_targets', 'n_spectra', 'max_snr', 'max_exposure_time', 'photo_z'
  ) OR (p_sort_column = 'distance' AND v_coord_search_active)
    OR (p_sort_column = 'line_snr' AND p_line IS NOT NULL)
    OR (p_sort_column IN ('band_mag', 'band_snr') AND p_band IS NOT NULL)
    OR public.measurement_sort_key(p_sort_column, p_line_columns, p_band_columns) IS NOT NULL) THEN
    p_sort_column := 'object_name';
  END IF;

  IF v_coord_search_active AND p_sort_column = 'object_name' AND p_sort_direction = 'asc' THEN
    p_sort_column := 'distance';
  END IF;

  -- T2-F: cursor slot of the resolved sort column (see the spectra RPC).
  v_sort_is_text := p_sort_column IN ('object_name', 'field');
  v_keyset_active := (p_after_tiebreak IS NOT NULL AND array_length(p_after_tiebreak, 1) = 1);

  -- A cursor page always starts at the cursor, never at an offset.
  v_offset := CASE WHEN v_keyset_active THEN 0 ELSE (p_page - 1) * p_page_size END;

  -- Intersect user-accessible programs with filter selection
  -- Emission-line filter: the viewer-visible object set with a measurement of
  -- p_line in the S/N bounds, materialized once per call (see
  -- objects_matching_line_filter for the invariants).
  IF p_line IS NOT NULL THEN
    v_line_object_ids := ARRAY(SELECT public.objects_matching_line_filter(
      p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false),
      p_program_slugs, p_include_unpublished));
  END IF;

  -- Photometry band filter: the objects whose photometry in p_band lies in the
  -- magnitude / S/N window, materialized once per call the same way (see
  -- objects_matching_band_filter for the invariants). Object-level even in the
  -- spectra RPCs — photometry belongs to the sky position, not the spectrum —
  -- so a spectrum matches iff its target's parent object does.
  IF p_band IS NOT NULL THEN
    v_band_object_ids := ARRAY(SELECT public.objects_matching_band_filter(
      p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max,
      p_program_slugs, p_include_unpublished));
  END IF;

  IF p_filter_programs IS NOT NULL AND array_length(p_filter_programs, 1) > 0 THEN
    SELECT ARRAY(
      SELECT unnest(p_program_slugs)
      INTERSECT
      SELECT unnest(p_filter_programs)
    ) INTO v_filtered_program_slugs;
  ELSE
    v_filtered_program_slugs := p_program_slugs;
  END IF;

  IF v_filtered_program_slugs IS NULL OR array_length(v_filtered_program_slugs, 1) IS NULL THEN
    RETURN QUERY SELECT '[]'::jsonb, 0::BIGINT, p_page, p_page_size, false, NULL::TEXT, NULL::DOUBLE PRECISION, NULL::TEXT[];
    RETURN;
  END IF;



  -- COALESCE: array_length('{}',1) is NULL, and a NULL flag would make the
  -- NOT-flag predicate below reject every row instead of treating an empty
  -- selection as no filter (the pre-#491 predicate's explicit behavior).
  v_observation_filter_active := (p_observations IS NOT NULL AND COALESCE(array_length(p_observations, 1), 0) > 0);

  -- The viewer's exceptions (object_aggregate_exceptions), computed once
  -- for every statement of the call and only when a filter or the sort
  -- reads an aggregate column; otherwise the statements read the stored
  -- columns and the page shows the viewer's values per row.
  v_scoped_filter := v_grating_filter_active OR v_observation_filter_active
    OR COALESCE(array_length(p_filter_programs, 1), 0) > 0
    OR p_max_snr_min IS NOT NULL OR p_max_snr_max IS NOT NULL
    OR p_max_exposure_time_min IS NOT NULL OR p_max_exposure_time_max IS NOT NULL
    OR p_search IS NOT NULL;
  v_scoped_sort := p_sort_column IN ('n_targets', 'n_spectra', 'max_snr', 'max_exposure_time');
  IF v_scoped_filter OR v_scoped_sort THEN
    v_exceptions := ARRAY(SELECT ROW(e.*)::public.object_scoped_values
                          FROM public.object_aggregate_exceptions(p_program_slugs, p_include_unpublished) e);
    v_exception_ids := ARRAY(SELECT (e).object_id FROM unnest(v_exceptions) e);
  END IF;
  -- Candidates for the monotone filters: every object outside the
  -- exceptions whose values can match is in the spectra / targets-side set
  -- (a superset of the viewer's, members of p_program_slugs); exceptions are
  -- always candidates. The exact test on the viewer's values
  -- (objects_scoped_with) runs on these only.
  IF v_grating_filter_active AND v_gratings_mode <> 'none' THEN
    v_grating_candidates := ARRAY(SELECT public.objects_matching_grating_filter(p_gratings, v_gratings_mode, p_program_slugs, p_include_unpublished));
  END IF;
  IF v_observation_filter_active THEN
    v_observation_candidates := ARRAY(SELECT public.objects_matching_observation_filter(p_observations, p_program_slugs, p_include_unpublished));
  END IF;
  IF COALESCE(array_length(p_filter_programs, 1), 0) > 0 THEN
    v_program_candidates := ARRAY(SELECT DISTINCT t.object_id FROM public.targets t
                                  WHERE t.program_slug = ANY(v_filtered_program_slugs) AND t.object_id IS NOT NULL);
  END IF;

  -- Step 1: count — a second full pass over the filter, so only when the
  -- caller doesn't already know the total for this filter set (#501).
  IF p_include_count THEN
    SELECT COUNT(*) INTO v_total_count
    FROM public.objects_scoped_with(p_program_slugs, p_include_unpublished,
                                CASE WHEN v_scoped_filter THEN v_exceptions END, CASE WHEN v_scoped_filter THEN v_exception_ids END) o
    WHERE
      -- Access control is objects_scoped's (programs && p_program_slugs); a
      -- program filter tests the viewer's programs
      (p_filter_programs IS NULL OR array_length(p_filter_programs, 1) IS NULL
           OR o.programs && v_filtered_program_slugs)
      -- candidate ids for the monotone filters (an id test, which RLS lets use
      -- the primary key; the array tests on objects cannot use their GIN
      -- indexes under RLS, && not being leakproof). aggregates_scoped is a
      -- constant per arm of objects_scoped_with, so the exceptions' arm drops
      -- the test and the stored arm keeps only the id test.
      AND (NOT v_grating_filter_active OR v_gratings_mode = 'none' OR (o.aggregates_scoped OR o.object_id = ANY(v_grating_candidates)))
      AND (NOT v_observation_filter_active OR (o.aggregates_scoped OR o.object_id = ANY(v_observation_candidates)))
      AND (COALESCE(array_length(p_filter_programs, 1), 0) = 0 OR (o.aggregates_scoped OR o.object_id = ANY(v_program_candidates)))
      AND o.is_active = true
      -- B1: hide objects with no published spectrum (fail-closed).
      AND (p_include_unpublished OR o.has_published_spectrum)
      AND (p_fields IS NULL OR array_length(p_fields, 1) IS NULL OR o.field = ANY(p_fields))
      AND (
        NOT v_grating_filter_active
        -- the viewer's gratings (objects_scoped): published spectra of the
        -- programs they read, never a hidden sibling's
        OR (v_gratings_mode = 'any' AND o.gratings && p_gratings)
        OR (v_gratings_mode = 'all' AND o.gratings @> p_gratings)
        OR (v_gratings_mode = 'none' AND NOT o.gratings && p_gratings)
      )
      AND (
        NOT v_observation_filter_active
        -- the viewer's observations (objects_scoped)
        OR o.observations && p_observations
      )
      AND (p_redshift_quality IS NULL OR array_length(p_redshift_quality, 1) IS NULL OR o.redshift_quality = ANY(p_redshift_quality))
      AND (p_redshift_min IS NULL OR o.redshift >= p_redshift_min)
      AND (p_redshift_max IS NULL OR o.redshift <= p_redshift_max)
      AND (p_max_snr_min IS NULL OR o.max_snr >= p_max_snr_min)
      AND (p_max_snr_max IS NULL OR o.max_snr <= p_max_snr_max)
      AND (p_max_exposure_time_min IS NULL OR o.max_exposure_time >= p_max_exposure_time_min)
      AND (p_max_exposure_time_max IS NULL OR o.max_exposure_time <= p_max_exposure_time_max)
      AND (p_line IS NULL OR p_measurements_display_only OR o.object_id = ANY(v_line_object_ids))
      AND (p_band IS NULL OR p_measurements_display_only OR o.object_id = ANY(v_band_object_ids))
      AND (p_object_ids IS NULL OR o.object_id = ANY(p_object_ids))
      -- the viewer's search blob (the trigram pre-filter is above)
      AND (p_search IS NULL OR o.search_text ILIKE '%' || p_search || '%')
      AND (
        p_inspected_only IS NULL
        OR (p_inspected_only = TRUE AND o.redshift_quality > 0)
        OR (p_inspected_only = FALSE AND o.redshift_quality = 0)
      )
      AND (
        p_needs_review IS NULL
          -- P3: the maintained badge flag (docs/design-needs-review.md), indexed
          OR o.needs_review = p_needs_review
      )
      AND (
        NOT v_coord_search_active OR p_measurements_display_only
        OR (
          -- #527: RA box widened by 1/cos(dec); a cone that reaches a pole spans
          -- every RA, so the RA bound is dropped there (the box is only the index
          -- pre-filter; the Haversine cut below decides membership either way).
          (ABS(p_coord_dec) + p_radius_degrees >= 90
           OR o.ra BETWEEN (p_coord_ra - p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6))
                      AND (p_coord_ra + p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6)))
          AND o.dec BETWEEN (p_coord_dec - p_radius_degrees) AND (p_coord_dec + p_radius_degrees)
          AND 2 * DEGREES(ASIN(SQRT(
            POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) +
            COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) *
            POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2)
          ))) <= p_radius_degrees
        )
      )
      AND (
        NOT v_list_filter_active
        OR (v_list_ids_mode = 'any' AND o.object_id IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
        OR (v_list_ids_mode = 'all' AND (
            SELECT COUNT(DISTINCT olm.list_id) FROM object_list_members olm
            WHERE olm.object_id = o.object_id AND olm.list_id = ANY(p_list_ids)
        ) = (SELECT COUNT(DISTINCT __list_id) FROM unnest(p_list_ids) __list_id))
        OR (v_list_ids_mode = 'none' AND o.object_id NOT IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
      )
      AND (p_has_photometry IS NULL OR o.has_photometry = p_has_photometry)
      AND (p_photo_z_min IS NULL OR o.photo_z >= p_photo_z_min)
      AND (p_photo_z_max IS NULL OR o.photo_z <= p_photo_z_max)
      AND (
        NOT v_comment_search_active
        -- Uncorrelated semijoin: collect the object_ids that have a matching
        -- comment ONCE (object-level comments directly + target-level comments
        -- mapped through their parent object), then probe o.object_id IN (...). The old
        -- correlated EXISTS-inside-OR re-ran a per-object targets subquery for
        -- every (object x matching-comment) pair -> 271k subplan executions /
        -- ~870ms here, multi-second on broad terms or cold cache.
        OR o.object_id IN (
          SELECT c.object_id FROM comments c
          WHERE c.object_id IS NOT NULL
            AND c.is_deleted = false
            AND c.content ILIKE '%' || p_comment_search || '%'
            AND (
              p_comment_search_scope = 'everyone'
              OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
            )
          UNION
          SELECT t.object_id FROM comments c
          JOIN public.targets t ON t.target_id = c.target_id
          WHERE c.target_id IS NOT NULL
            AND c.is_deleted = false
            AND c.content ILIKE '%' || p_comment_search || '%'
            AND (
              p_comment_search_scope = 'everyone'
              OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
            )
        )
      );

  ELSE
    v_total_count := -1;
  END IF;

  -- Step 2: fetch page
  RETURN QUERY
  WITH candidates AS (
    SELECT
      o.object_id,
      o.object_name,
      o.field,
      o.ra,
      o.dec,
      o.n_targets,
      o.n_spectra,
      o.programs,
      o.gratings,
      o.max_snr,
      o.max_exposure_time,
      o.redshift,
      o.redshift_quality,
      o.redshift_inspected,
      o.redshift_auto,
      o.inspected_used_auto,
      o.last_inspected_at,
      o.last_inspected_by,
      o.last_data_change_at,
      o.needs_review,
      o.version,
      o.is_active,
      o.photo_z,
      o.has_photometry,
      o.created_at,
      -- the object's best S/N in the filtered line (sort key + 'Line S/N'
      -- column): the same aggregate the line filter tested, from the one
      -- object_line_values scan joined below; NULL without a line filter
      lv.snr AS line_snr,
      -- the object's magnitude and S/N in the filtered band (sort keys + the
      -- 'Mag' / 'Band S/N' columns); the same aggregates the band filter tested
      bv.mag AS band_mag,
      bv.snr AS band_snr,
      -- the several-columns maps (phase 3c): one scan each, hash-joined, NULL without a request
      lc.line_columns,
      bc.band_columns,
      CASE
        WHEN v_coord_search_active THEN
          2 * DEGREES(ASIN(SQRT(
            POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) +
            COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) *
            POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2)
          )))
        ELSE NULL
      END AS distance
    FROM public.objects_scoped_with(p_program_slugs, p_include_unpublished, v_exceptions, v_exception_ids) o
    -- band values (Mag / Band S/N columns + sort keys): one caller-scoped scan per statement, hash-joined; NULLs when no band filter is active
    LEFT JOIN public.object_band_values(p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max, p_program_slugs, p_include_unpublished) bv ON bv.object_id = o.object_id
    -- line values ('Line S/N' column + line_snr sort key): one caller-scoped scan per statement, hash-joined; NULLs when no line filter is active (#619)
    LEFT JOIN public.object_line_values(p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false), p_program_slugs, p_include_unpublished) lv ON lv.object_id = o.object_id
    LEFT JOIN public.object_line_columns(p_line_columns, COALESCE(p_line_include_stale, false), p_program_slugs, p_include_unpublished) lc ON lc.object_id = o.object_id
    LEFT JOIN public.object_band_columns(p_band_columns, p_program_slugs, p_include_unpublished) bc ON bc.object_id = o.object_id
    WHERE
      (p_filter_programs IS NULL OR array_length(p_filter_programs, 1) IS NULL
           OR o.programs && v_filtered_program_slugs)
      -- candidate ids for the monotone filters (an id test, which RLS lets use
      -- the primary key; the array tests on objects cannot use their GIN
      -- indexes under RLS, && not being leakproof). aggregates_scoped is a
      -- constant per arm of objects_scoped_with, so the exceptions' arm drops
      -- the test and the stored arm keeps only the id test.
      AND (NOT v_grating_filter_active OR v_gratings_mode = 'none' OR (o.aggregates_scoped OR o.object_id = ANY(v_grating_candidates)))
      AND (NOT v_observation_filter_active OR (o.aggregates_scoped OR o.object_id = ANY(v_observation_candidates)))
      AND (COALESCE(array_length(p_filter_programs, 1), 0) = 0 OR (o.aggregates_scoped OR o.object_id = ANY(v_program_candidates)))
      AND o.is_active = true
      AND (p_include_unpublished OR o.has_published_spectrum)
      AND (p_fields IS NULL OR array_length(p_fields, 1) IS NULL OR o.field = ANY(p_fields))
      AND (
        NOT v_grating_filter_active
        -- the viewer's gratings (objects_scoped): published spectra of the
        -- programs they read, never a hidden sibling's
        OR (v_gratings_mode = 'any' AND o.gratings && p_gratings)
        OR (v_gratings_mode = 'all' AND o.gratings @> p_gratings)
        OR (v_gratings_mode = 'none' AND NOT o.gratings && p_gratings)
      )
      AND (
        NOT v_observation_filter_active
        -- the viewer's observations (objects_scoped)
        OR o.observations && p_observations
      )
      AND (p_redshift_quality IS NULL OR array_length(p_redshift_quality, 1) IS NULL OR o.redshift_quality = ANY(p_redshift_quality))
      AND (p_redshift_min IS NULL OR o.redshift >= p_redshift_min)
      AND (p_redshift_max IS NULL OR o.redshift <= p_redshift_max)
      AND (p_max_snr_min IS NULL OR o.max_snr >= p_max_snr_min)
      AND (p_max_snr_max IS NULL OR o.max_snr <= p_max_snr_max)
      AND (p_max_exposure_time_min IS NULL OR o.max_exposure_time >= p_max_exposure_time_min)
      AND (p_max_exposure_time_max IS NULL OR o.max_exposure_time <= p_max_exposure_time_max)
      AND (p_line IS NULL OR p_measurements_display_only OR o.object_id = ANY(v_line_object_ids))
      AND (p_band IS NULL OR p_measurements_display_only OR o.object_id = ANY(v_band_object_ids))
      AND (p_object_ids IS NULL OR o.object_id = ANY(p_object_ids))
      -- the viewer's search blob (the trigram pre-filter is above)
      AND (p_search IS NULL OR o.search_text ILIKE '%' || p_search || '%')
      AND (
        p_inspected_only IS NULL
        OR (p_inspected_only = TRUE AND o.redshift_quality > 0)
        OR (p_inspected_only = FALSE AND o.redshift_quality = 0)
      )
      AND (
        p_needs_review IS NULL
          -- P3: the maintained badge flag (docs/design-needs-review.md), indexed
          OR o.needs_review = p_needs_review
      )
      AND (
        NOT v_coord_search_active OR p_measurements_display_only
        OR (
          -- #527: RA box widened by 1/cos(dec); a cone that reaches a pole spans
          -- every RA, so the RA bound is dropped there (the box is only the index
          -- pre-filter; the Haversine cut below decides membership either way).
          (ABS(p_coord_dec) + p_radius_degrees >= 90
           OR o.ra BETWEEN (p_coord_ra - p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6))
                      AND (p_coord_ra + p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6)))
          AND o.dec BETWEEN (p_coord_dec - p_radius_degrees) AND (p_coord_dec + p_radius_degrees)
          AND 2 * DEGREES(ASIN(SQRT(
            POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) +
            COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) *
            POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2)
          ))) <= p_radius_degrees
        )
      )
      AND (
        NOT v_list_filter_active
        OR (v_list_ids_mode = 'any' AND o.object_id IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
        OR (v_list_ids_mode = 'all' AND (
            SELECT COUNT(DISTINCT olm.list_id) FROM object_list_members olm
            WHERE olm.object_id = o.object_id AND olm.list_id = ANY(p_list_ids)
        ) = (SELECT COUNT(DISTINCT __list_id) FROM unnest(p_list_ids) __list_id))
        OR (v_list_ids_mode = 'none' AND o.object_id NOT IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
      )
      AND (p_has_photometry IS NULL OR o.has_photometry = p_has_photometry)
      AND (p_photo_z_min IS NULL OR o.photo_z >= p_photo_z_min)
      AND (p_photo_z_max IS NULL OR o.photo_z <= p_photo_z_max)
      AND (
        NOT v_comment_search_active
        -- Uncorrelated semijoin; see the count query above for the rationale.
        OR o.object_id IN (
          SELECT c.object_id FROM comments c
          WHERE c.object_id IS NOT NULL
            AND c.is_deleted = false
            AND c.content ILIKE '%' || p_comment_search || '%'
            AND (
              p_comment_search_scope = 'everyone'
              OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
            )
          UNION
          SELECT t.object_id FROM comments c
          JOIN public.targets t ON t.target_id = c.target_id
          WHERE c.target_id IS NOT NULL
            AND c.is_deleted = false
            AND c.content ILIKE '%' || p_comment_search || '%'
            AND (
              p_comment_search_scope = 'everyone'
              OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
            )
        )
      )
  ),
  -- T2-F: sort key in one of two typed slots; the ORDER BY, the keyset
  -- predicate and the returned next-cursor all read these (see the spectra
  -- RPC). The CASEs fold to one column at plan time (force_custom_plan).
  keyed AS (
    SELECT c.*,
      CASE p_sort_column
        WHEN 'object_name' THEN c.object_name
        WHEN 'field' THEN c.field
      END AS sort_text,
      CASE p_sort_column
        WHEN 'distance' THEN c.distance::double precision
        WHEN 'ra' THEN c.ra::double precision
        WHEN 'dec' THEN c."dec"::double precision
        WHEN 'redshift' THEN c.redshift::double precision
        WHEN 'redshift_quality' THEN c.redshift_quality::double precision
        WHEN 'n_targets' THEN c.n_targets::double precision
        WHEN 'n_spectra' THEN c.n_spectra::double precision
        WHEN 'max_snr' THEN c.max_snr::double precision
        WHEN 'max_exposure_time' THEN c.max_exposure_time::double precision
        WHEN 'photo_z' THEN c.photo_z::double precision
        WHEN 'line_snr' THEN c.line_snr
        WHEN 'band_mag' THEN c.band_mag
        WHEN 'band_snr' THEN c.band_snr
        -- 'line_snr:<line>' / 'band_mag:<band>' / 'band_snr:<band>' (phase 3c)
        ELSE CASE
          WHEN p_sort_column LIKE 'line_snr:%' THEN (c.line_columns -> split_part(p_sort_column, ':', 2) ->> 'snr')::double precision
          WHEN p_sort_column LIKE 'band_mag:%' THEN (c.band_columns -> split_part(p_sort_column, ':', 2) ->> 'mag')::double precision
          WHEN p_sort_column LIKE 'band_snr:%' THEN (c.band_columns -> split_part(p_sort_column, ':', 2) ->> 'snr')::double precision
        END
      END AS sort_num
    FROM candidates c
  ),
  -- One row past the page so has_more is exact; with_members drops it and the
  -- cursor is taken from row p_page_size.
  filtered_objects AS (
    SELECT *, ROW_NUMBER() OVER () AS rn
    FROM (
      SELECT * FROM keyed k
      WHERE
        NOT v_keyset_active
        -- Keyset predicate — same shape as the spectra RPC, tiebreak object_name.
        OR (
          CASE WHEN v_sort_is_text THEN
            (p_after_sort_text IS NOT NULL AND (
                 (p_sort_direction = 'asc'  AND k.sort_text > p_after_sort_text)
              OR (p_sort_direction = 'desc' AND k.sort_text < p_after_sort_text)
              OR k.sort_text IS NULL))
            OR (k.sort_text IS NOT DISTINCT FROM p_after_sort_text AND k.object_name > p_after_tiebreak[1])
          ELSE
            (p_after_sort_num IS NOT NULL AND (
                 (p_sort_direction = 'asc'  AND k.sort_num > p_after_sort_num)
              OR (p_sort_direction = 'desc' AND k.sort_num < p_after_sort_num)
              OR k.sort_num IS NULL))
            OR (k.sort_num IS NOT DISTINCT FROM p_after_sort_num AND k.object_name > p_after_tiebreak[1])
          END
        )
      ORDER BY
        CASE WHEN p_sort_direction = 'asc'  THEN k.sort_text END ASC  NULLS LAST,
        CASE WHEN p_sort_direction = 'desc' THEN k.sort_text END DESC NULLS LAST,
        CASE WHEN p_sort_direction = 'asc'  THEN k.sort_num  END ASC  NULLS LAST,
        CASE WHEN p_sort_direction = 'desc' THEN k.sort_num  END DESC NULLS LAST,
        k.object_name ASC
      LIMIT p_page_size + 1 OFFSET v_offset
    ) sorted_page
  ),
  cursor_row AS (
    SELECT fo.sort_text, fo.sort_num, fo.object_name
    FROM filtered_objects fo
    WHERE fo.rn = p_page_size
      AND EXISTS (SELECT 1 FROM filtered_objects x WHERE x.rn > p_page_size)
  ),
  with_members AS (
    SELECT
      fo.rn,
      jsonb_build_object(
        'object_id', fo.object_id,
        'object_name', fo.object_name,
        'field', fo.field,
        'ra', fo.ra,
        'dec', fo.dec,
        -- The viewer's aggregates, per page row (object_scoped_aggregates):
        -- the values the filters, sort and cursor above used when they read
        -- one (objects_scoped), and right for a page that did not.
        -- Deliberately NOT narrowed by p_filter_programs: a program filter
        -- selects which objects appear, but each row still shows the
        -- object's full accessible programs.
        'n_targets', sa.n_targets,
        'n_spectra', sa.n_spectra,
        'programs', sa.programs,
        'gratings', sa.gratings,
        'max_snr', sa.max_snr,
        'max_exposure_time', sa.max_exposure_time,
        'line_snr', fo.line_snr,
        'band_mag', fo.band_mag,
        'band_snr', fo.band_snr,
        'line_columns', fo.line_columns,
        'band_columns', fo.band_columns,
        'redshift', fo.redshift,
        'redshift_quality', fo.redshift_quality,
        'redshift_inspected', fo.redshift_inspected,
        'redshift_auto', fo.redshift_auto,
        'inspected_used_auto', fo.inspected_used_auto,
        'last_inspected_at', fo.last_inspected_at,
        'last_inspected_by', fo.last_inspected_by,
        'last_data_change_at', fo.last_data_change_at,
        'needs_review', fo.needs_review,
        'version', fo.version,
        'is_active', fo.is_active,
        'photo_z', fo.photo_z,
        'has_photometry', fo.has_photometry,
        'created_at', fo.created_at,
        'distance', fo.distance,
        -- Phase D: member_targets becomes provenance only (target_name, program,
        -- observation). Inspection state lives on the object now.
        'member_targets', COALESCE(
          (SELECT jsonb_agg(
            jsonb_build_object(
              'target_name', t.target_name,
              'program_slug', t.program_slug,
              'observation', t.observation
            ) ORDER BY t.target_name
          )
          FROM public.targets t
          WHERE t.object_id = fo.object_id
            AND t.program_slug = ANY(p_program_slugs)
            -- Same publication gate as object_scoped_aggregates: the RPC is
            -- reached via the service-role client (/api/v1/objects), so RLS
            -- won't hide draft-only members here.
            AND (p_include_unpublished OR t.has_published_spectrum)
          ),
          '[]'::jsonb
        ),
        'lists', COALESCE(
          (SELECT jsonb_agg(
            jsonb_build_object(
              'id', ol.id,
              'name', ol.name,
              'slug', ol.slug,
              'icon', ol.icon,
              'color', ol.color
            ) ORDER BY ol.name
          )
          FROM object_list_members olm
          JOIN object_lists ol ON ol.id = olm.list_id
          WHERE olm.object_id = fo.object_id
            -- Under a user JWT RLS on object_lists is the gate (select_lists:
            -- owner / public / shared, every list for admins). The service-role
            -- client (/api/v1/objects) bypasses RLS, so there the lists are
            -- those p_viewer_id can see: viewable_list_ids() for an explicit
            -- user, as in get_objects_for_sync. Role test as in
            -- object_band_values.
            AND (COALESCE((SELECT auth.role()), '') <> 'service_role'
                 OR ol.created_by = p_viewer_id
                 OR ol.visibility IN ('public_read', 'public_edit')
                 OR ol.id IN (SELECT list_id FROM object_list_shares
                              WHERE user_id = p_viewer_id))),
          '[]'::jsonb
        )
      ) AS obj_json
    FROM filtered_objects fo
    LEFT JOIN LATERAL public.object_scoped_aggregates(fo.object_id, p_program_slugs, p_include_unpublished) sa ON true
    -- Drop the has_more overflow row before the per-row aggregates run.
    WHERE fo.rn <= p_page_size
  )
  SELECT
    COALESCE(jsonb_agg(wm.obj_json ORDER BY wm.rn), '[]'::jsonb),
    v_total_count,
    p_page,
    p_page_size,
    EXISTS (SELECT 1 FROM filtered_objects x WHERE x.rn > p_page_size),
    (SELECT cr.sort_text FROM cursor_row cr),
    (SELECT cr.sort_num FROM cursor_row cr),
    (SELECT ARRAY[cr.object_name] FROM cursor_row cr)
  FROM with_members wm;
END;
$function$;

CREATE OR REPLACE FUNCTION public.objects_scoped_with (
  p_program_slugs       text[],
  p_include_unpublished boolean,
  p_exceptions          public.object_scoped_values[],
  p_exception_ids       integer[]
)
  RETURNS TABLE (
    object_id                 integer,
    object_name               text,
    field                     text,
    ra                        double precision,
    "dec"                     double precision,
    created_at                timestamp with time zone,
    n_targets                 integer,
    n_spectra                 integer,
    programs                  text[],
    gratings                  text[],
    max_snr                   double precision,
    max_exposure_time         double precision,
    updated_at                timestamp with time zone,
    observations              text[],
    has_photometry            boolean,
    photo_z                   double precision,
    photo_z_err_hi            double precision,
    photo_z_err_lo            double precision,
    redshift_auto             double precision,
    redshift_inspected        numeric,
    redshift_quality          integer,
    redshift                  numeric,
    last_inspected_at         timestamp with time zone,
    last_inspected_by_uuid    uuid,
    last_data_change_at       timestamp with time zone,
    version                   integer,
    is_active                 boolean,
    inspected_used_auto       boolean,
    search_text               text,
    has_published_spectrum    boolean,
    reviewed_spectrum_ids     integer[],
    needs_review              boolean,
    is_public                 boolean,
    last_inspected_by         text,
    redshift_auto_spectrum_id integer,
    aggregates_scoped         boolean
  )
  LANGUAGE sql
  STABLE
  AS $function$
  -- Two arms, not a left join with a CASE per column: every row but the few
  -- exceptions carries its stored columns untouched, and only the
  -- exceptions are joined to their values.
  SELECT o.object_id, o.object_name, o.field, o.ra, o.dec,
         o.created_at, o.n_targets, o.n_spectra, o.programs,
         o.gratings, o.max_snr, o.max_exposure_time,
         o.updated_at, o.observations,
         o.has_photometry, o.photo_z, o.photo_z_err_hi, o.photo_z_err_lo,
         o.redshift_auto, o.redshift_inspected, o.redshift_quality, o.redshift,
         o.last_inspected_at, o.last_inspected_by_uuid, o.last_data_change_at, o.version,
         o.is_active, o.inspected_used_auto, o.search_text,
         o.has_published_spectrum, o.reviewed_spectrum_ids, o.needs_review, o.is_public,
         o.last_inspected_by, o.redshift_auto_spectrum_id,
         false
  FROM public.objects o
  WHERE o.programs && p_program_slugs
    AND NOT (o.object_id = ANY (COALESCE(p_exception_ids, '{}'::integer[])))
  UNION ALL
  SELECT o.object_id, o.object_name, o.field, o.ra, o.dec,
         o.created_at, x.n_targets, x.n_spectra, x.programs,
         x.gratings, x.max_snr, x.max_exposure_time,
         o.updated_at, x.observations,
         o.has_photometry, o.photo_z, o.photo_z_err_hi, o.photo_z_err_lo,
         o.redshift_auto, o.redshift_inspected, o.redshift_quality, o.redshift,
         o.last_inspected_at, o.last_inspected_by_uuid, o.last_data_change_at, o.version,
         o.is_active, o.inspected_used_auto, x.search_text,
         o.has_published_spectrum, o.reviewed_spectrum_ids, o.needs_review, o.is_public,
         o.last_inspected_by, o.redshift_auto_spectrum_id,
         true
  FROM unnest(p_exceptions) x
  JOIN public.objects o ON o.object_id = x.object_id
  WHERE o.programs && p_program_slugs
$function$;

REVOKE ALL ON FUNCTION "public"."objects_scoped_with"(text[], boolean, public.object_scoped_values[], integer[]) FROM PUBLIC, "anon";

GRANT EXECUTE ON FUNCTION "public"."catalog_query_exceptions_sql"(jsonb) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."catalog_query_exceptions_sql"(jsonb) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."catalog_query_exceptions_sql"(jsonb) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."catalog_query_exceptions_sql"(jsonb) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."catalog_tree_sql_scoped"(jsonb, text, jsonb) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."catalog_tree_sql_scoped"(jsonb, text, jsonb) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."catalog_tree_sql_scoped"(jsonb, text, jsonb) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."catalog_tree_sql_scoped"(jsonb, text, jsonb) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."objects_scoped_with"(text[], boolean, public.object_scoped_values[], integer[]) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."objects_scoped_with"(text[], boolean, public.object_scoped_values[], integer[]) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."objects_scoped_with"(text[], boolean, public.object_scoped_values[], integer[]) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."objects_scoped_with"(text[], boolean, public.object_scoped_values[], integer[]) TO "service_role";

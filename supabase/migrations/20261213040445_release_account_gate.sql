SET lock_timeout = '5s';
SET statement_timeout = '60s';
SET local check_function_bodies = off;

CREATE OR REPLACE FUNCTION public.dr_imaging_shapes (
  p_tags text[]
)
  RETURNS TABLE (
    tag         text,
    filters     integer,
    tiles       integer,
    instruments text[]
  )
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT m.tag,
         count(DISTINCT (COALESCE(m.instrument, 'nircam'), m.filter))::integer,
         count(DISTINCT m.tile)::integer,
         array_agg(DISTINCT COALESCE(m.instrument, 'nircam'))
  FROM dr_mosaics m
  JOIN dr_releases r ON r.tag = m.tag
  WHERE m.tag = ANY (p_tags)
    AND m.deploy_status = 'published'
    AND NOT (SELECT public.is_link_account())
    AND (r.state IN ('published', 'retired') OR (SELECT public.is_admin()))
  GROUP BY m.tag
$function$;

CREATE OR REPLACE FUNCTION public.release_data_schema (
  p_tag text
)
  RETURNS text
  LANGUAGE sql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT r.schema_name
  FROM public.releases r
  WHERE r.tag = p_tag
    AND (public.release_data_signed_out()
         OR NOT (COALESCE(current_setting('role', true), '') = 'anon'
                 OR COALESCE((SELECT auth.role()), '') = 'anon'))
$function$;

REVOKE ALL ON FUNCTION "public"."release_data_schema"(text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.release_data_signed_out()
  RETURNS boolean
  LANGUAGE sql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT false
$function$;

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
  v_schema := public.release_data_schema(p_tag);
  IF v_schema IS NULL THEN RETURN NULL; END IF;
  RETURN public.dr_schema_neighbors(v_schema, p_table, p_tree, p_sort, p_direction, p_name_col, p_name);
END;
$function$;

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
  v_schema := public.release_data_schema(p_tag);
  IF v_schema IS NULL THEN RETURN NULL; END IF;
  RETURN public.dr_schema_query(v_schema, p_table, p_tree, p_sort, p_direction, p_limit, p_after, p_count, p_offset);
END;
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
  v_has_pointings boolean;
  v_out jsonb;
BEGIN
  v_schema := public.release_data_schema(p_tag);
  IF v_schema IS NULL THEN RETURN NULL; END IF;
  v_has_programs := to_regclass(format('%I.programs', v_schema)) IS NOT NULL;
  v_has_observations := to_regclass(format('%I.observations', v_schema)) IS NOT NULL;
  v_has_pointings := to_regclass(format('%I.pointings', v_schema)) IS NOT NULL;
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
          'reduced_at', o.reduced_at) || %4$s || %6$s ORDER BY o.observation), '[]'::jsonb) FROM obs o %5$s),
      'fields', (SELECT COALESCE(jsonb_agg(DISTINCT s.field), '[]'::jsonb) FROM s),
      'gratings', (SELECT COALESCE(jsonb_agg(DISTINCT s.grating), '[]'::jsonb) FROM s),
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
    -- the pointings of each observation, in the release's own columns (a
    -- release from before the table has none)
    CASE WHEN v_has_pointings
         THEN format('jsonb_build_object(''pointings'', COALESCE((SELECT jsonb_agg(to_jsonb(pt) - ''observation'' ORDER BY pt.pointing_id) FROM %I.pointings pt WHERE pt.observation = o.observation), ''[]''::jsonb))', v_schema)
         ELSE '''{}''::jsonb' END
  ) INTO v_out;
  RETURN v_out;
END;
$function$;

CREATE POLICY "anon_select_dr_fields" ON "public"."dr_fields"
  FOR SELECT
  TO "anon"
  USING (((EXISTS ( SELECT 1
   FROM public.dr_releases r
  WHERE ((r.tag = dr_fields.tag) AND (r.state = ANY (ARRAY['published'::text, 'retired'::text]))))) AND (EXISTS ( SELECT 1
   FROM public.dr_mosaics ni
  WHERE ((ni.tag = dr_fields.tag) AND (ni.field = dr_fields.field) AND (ni.deploy_status = 'published'::text)))) AND
    ( SELECT public.release_data_signed_out() AS release_data_signed_out)));

ALTER POLICY "reader_select_dr_fields" ON "public"."dr_fields" TO "campfire_reader";

CREATE POLICY "anon_select_dr_manifest" ON "public"."dr_manifest"
  FOR SELECT
  TO "anon"
  USING (((spectrum_name IS NULL) AND (program_slug IS NULL) AND (EXISTS ( SELECT 1
   FROM public.dr_releases r
  WHERE ((r.tag = dr_manifest.tag) AND (r.state = ANY (ARRAY['published'::text, 'retired'::text]))))) AND
    ((component = 'page'::text) OR (product_type ~~ '%\_layout'::text) OR ( SELECT public.release_data_signed_out() AS release_data_signed_out))));

ALTER POLICY "reader_select_dr_manifest" ON "public"."dr_manifest" TO "campfire_reader";

CREATE POLICY "anon_select_dr_mosaics" ON "public"."dr_mosaics"
  FOR SELECT
  TO "anon"
  USING (((deploy_status = 'published'::text) AND (EXISTS ( SELECT 1
   FROM public.dr_releases r
  WHERE ((r.tag = dr_mosaics.tag) AND (r.state = ANY (ARRAY['published'::text, 'retired'::text]))))) AND ( SELECT public.release_data_signed_out() AS release_data_signed_out)));

ALTER POLICY "reader_select_dr_mosaics" ON "public"."dr_mosaics" TO "campfire_reader";

COMMENT ON FUNCTION "public"."dr_imaging_shapes"(text[]) IS 'Per field release tag: how many filters and tiles its published mosaics span, and their instruments, for every caller who may read the release''s row. Counts only: the mosaic index is read under its own policies.';

COMMENT ON FUNCTION "public"."release_data_schema"(text) IS 'The sealed schema of a published release, or NULL: for a signed-out caller (anon) while release_data_signed_out() is false, and for a tag that is not a published release with a schema.';

COMMENT ON FUNCTION "public"."release_data_signed_out"() IS 'Whether the data of a published release (its tables, file list and files) is served with no account. false: a CAMPFIRE account is needed; the release''s page, documentation, counts and citation stay public. The one switch: the anon policies, release_data_schema and the portal read it.';

COMMENT ON FUNCTION "public"."release_neighbors"(text, text, jsonb, text, text, text, text) IS 'Where one row stands in a filtered, sorted table of a published data release, and the rows either side of it ({"prev", "next", "index", "total"}; NULL when the tree does not select it). Read like release_query (release_data_schema).';

COMMENT ON FUNCTION "public"."release_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) IS 'Rows of one table of a published data release ({"rows", "next", "total"}), filtered by a predicate tree over the release''s own tables and columns, sorted by a column of the table (missing values last, the key breaking ties) and keyset-paged ("next" goes back as p_after). The same for every reader. NULL when the tag is not a published release with a schema, and signed out while release_data_signed_out() is false; 22023 for anything its columns do not allow.';

COMMENT ON FUNCTION "public"."release_summary"(text) IS 'Programs, observations, fields, gratings and totals of a published data release, counted from the release''s own tables. Read like release_query: NULL when the tag is not a published release with a schema, and signed out while release_data_signed_out() is false.';

REVOKE ALL ON FUNCTION "public"."dr_imaging_shapes"(text[]) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION "public"."dr_imaging_shapes"(text[]) TO "anon", "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_imaging_shapes"(text[]) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_imaging_shapes"(text[]) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_imaging_shapes"(text[]) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."release_data_schema"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."release_data_schema"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."release_data_schema"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."release_data_schema"(text) TO "service_role";

REVOKE ALL ON FUNCTION "public"."release_data_signed_out"() FROM PUBLIC;

GRANT EXECUTE ON FUNCTION "public"."release_data_signed_out"() TO "anon", "authenticated";

REVOKE ALL ON FUNCTION "public"."release_data_signed_out"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."release_data_signed_out"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."release_data_signed_out"() TO "service_role";

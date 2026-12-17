SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- A release or snapshot schema frozen before 20261216191000 still names its
-- calibration column jwst_version. release_summary and snapshot_summary ask
-- frozen_cal_version_column() which name the schema has and answer under
-- cal_version, so a frozen schema never has to change.

SET local check_function_bodies = off;

CREATE OR REPLACE FUNCTION public.frozen_cal_version_column (
  p_schema text
)
  RETURNS text
  LANGUAGE sql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT CASE WHEN EXISTS (
    SELECT 1 FROM pg_attribute a
     WHERE a.attrelid = to_regclass(format('%I.spectra', p_schema))
       AND a.attname = 'jwst_version' AND NOT a.attisdropped)
    THEN 'jwst_version' ELSE 'cal_version' END;
$function$;

REVOKE ALL ON FUNCTION "public"."frozen_cal_version_column"(text) FROM PUBLIC, "anon";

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
  EXECUTE format(replace($q$
    WITH s AS (
      SELECT program_slug, observation, field, grating, target_name, file_size, crds_context, cfpipe_version, __cal__ AS cal_version, reduced_at
      FROM %1$I.spectra
    ),
    obs AS (
      SELECT s.observation, min(s.program_slug) AS program_slug, min(s.field) AS field,
             array_agg(DISTINCT s.grating ORDER BY s.grating) AS gratings,
             count(DISTINCT s.target_name) AS target_count, count(*) AS spectrum_count,
             COALESCE(sum(s.file_size), 0) AS total_size_bytes,
             max(s.crds_context) AS crds_context, max(s.cfpipe_version) AS cfpipe_version,
             max(s.cal_version) AS cal_version, max(s.reduced_at) AS reduced_at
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
          'crds_context', o.crds_context, 'cfpipe_version', o.cfpipe_version, 'cal_version', o.cal_version,
          'reduced_at', o.reduced_at) || %4$s || %6$s ORDER BY o.observation), '[]'::jsonb) FROM obs o %5$s),
      'fields', (SELECT COALESCE(jsonb_agg(DISTINCT s.field), '[]'::jsonb) FROM s),
      'gratings', (SELECT COALESCE(jsonb_agg(DISTINCT s.grating), '[]'::jsonb) FROM s),
      'totals', jsonb_build_object(
          'n_programs', (SELECT count(*) FROM prog), 'n_observations', (SELECT count(*) FROM obs),
          'n_objects', (SELECT count(*) FROM %1$I.objects),
          'n_targets', (SELECT count(DISTINCT target_name) FROM s), 'n_spectra', (SELECT count(*) FROM s),
          'total_size_bytes', (SELECT COALESCE(sum(file_size), 0) FROM s),
          'latest_cfpipe_version', (SELECT max(cfpipe_version) FROM s))
    )$q$, '__cal__', public.frozen_cal_version_column(v_schema)),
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
  EXECUTE format(replace($q$
    WITH s AS (
      SELECT sp.program_slug, sp.observation, t.field, sp.grating, sp.target_name, sp.file_size,
             sp.crds_context, sp.cfpipe_version, sp.__cal__ AS cal_version, sp.reduced_at
      FROM %1$I.spectra sp JOIN %1$I.targets t ON t.target_name = sp.target_name
    ),
    obs AS (
      SELECT s.observation, min(s.program_slug) AS program_slug, min(s.field) AS field,
             array_agg(DISTINCT s.grating ORDER BY s.grating) AS gratings,
             count(DISTINCT s.target_name) AS target_count, count(*) AS spectrum_count,
             COALESCE(sum(s.file_size), 0) AS total_size_bytes,
             max(s.crds_context) AS crds_context, max(s.cfpipe_version) AS cfpipe_version,
             max(s.cal_version) AS cal_version, max(s.reduced_at) AS reduced_at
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
          'last_reduced_at', p.last_reduced_at, 'program_name', pt.program_name, 'pi_name', pt.pi_name,
          'description', pt.description, 'cycle', pt.cycle, 'is_public', pt.is_public,
          'jwst_program_ids', (SELECT COALESCE(jsonb_agg(DISTINCT ot.jwst_program_id), '[]'::jsonb)
                               FROM %1$I.observations ot
                               WHERE ot.program_slug = p.program_slug AND ot.observation = ANY(p.observations) AND ot.jwst_program_id IS NOT NULL))
          ORDER BY p.program_slug), '[]'::jsonb)
        FROM prog p LEFT JOIN %1$I.programs pt ON pt.program_slug = p.program_slug),
      'observations', (SELECT COALESCE(jsonb_agg(jsonb_build_object(
          'observation', o.observation, 'program_slug', o.program_slug, 'field', o.field, 'gratings', o.gratings,
          'target_count', o.target_count, 'spectrum_count', o.spectrum_count, 'total_size_bytes', o.total_size_bytes,
          'crds_context', o.crds_context, 'cfpipe_version', o.cfpipe_version, 'cal_version', o.cal_version,
          'reduced_at', o.reduced_at, 'jwst_program_id', ot.jwst_program_id, 'pointings', ot.pointings,
          'n_pointings', CASE WHEN jsonb_typeof(ot.pointings) = 'array' THEN jsonb_array_length(ot.pointings) END)
          ORDER BY o.observation), '[]'::jsonb)
        FROM obs o LEFT JOIN %1$I.observations ot ON ot.observation = o.observation),
      'fields', (SELECT COALESCE(jsonb_agg(DISTINCT s.field), '[]'::jsonb) FROM s),
      'gratings', (SELECT COALESCE(jsonb_agg(DISTINCT s.grating), '[]'::jsonb) FROM s),
      'totals', jsonb_build_object(
          'n_programs', (SELECT count(*) FROM prog), 'n_observations', (SELECT count(*) FROM obs),
          'n_objects', (SELECT count(*) FROM %1$I.objects),
          'n_targets', (SELECT count(DISTINCT target_name) FROM s), 'n_spectra', (SELECT count(*) FROM s),
          'total_size_bytes', (SELECT COALESCE(sum(file_size), 0) FROM s),
          'latest_cfpipe_version', (SELECT max(cfpipe_version) FROM s))
    )$q$, '__cal__', public.frozen_cal_version_column(v_schema)), v_schema) INTO v_out;
  RETURN v_out;
END;
$function$;

GRANT EXECUTE ON FUNCTION "public"."frozen_cal_version_column"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."frozen_cal_version_column"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."frozen_cal_version_column"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."frozen_cal_version_column"(text) TO "service_role";

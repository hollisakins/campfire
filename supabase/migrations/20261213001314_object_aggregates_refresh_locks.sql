SET lock_timeout = '5s';
SET statement_timeout = '60s';
SET local check_function_bodies = off;

CREATE OR REPLACE FUNCTION public.lock_object_aggregates (
  p_object_ids integer[]
)
  RETURNS void
  LANGUAGE plpgsql
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  v_bucket integer;
BEGIN
  FOR v_bucket IN
    SELECT DISTINCT i % 256 FROM unnest(p_object_ids) AS i WHERE i IS NOT NULL ORDER BY 1
  LOOP
    PERFORM pg_advisory_xact_lock(hashtext('campfire.object_aggregates'), v_bucket);
  END LOOP;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."lock_object_aggregates"(integer[]) FROM PUBLIC, "anon", "authenticated", "service_role";

CREATE OR REPLACE FUNCTION public.refresh_object_aggregate_mismatches (
  p_object_ids integer[]
)
  RETURNS void
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET plan_cache_mode TO 'force_custom_plan'
  AS $function$
BEGIN
  IF COALESCE(cardinality(p_object_ids), 0) = 0 THEN
    RETURN;
  END IF;
  PERFORM public.lock_object_aggregates(p_object_ids);
  -- (the ids are joined as a relation throughout: = ANY over the backfill's
  -- every-object array would compare each row with every element)
  WITH ids AS (
    SELECT DISTINCT i AS object_id FROM unnest(p_object_ids) AS i
  ),
  bad AS (
    SELECT o.object_id, m.u
    FROM ids
    JOIN objects o ON o.object_id = ids.object_id
    CROSS JOIN (VALUES (false), (true)) AS m(u)
    LEFT JOIN public.object_program_combination(p_object_ids, NULL, NULL) c
      ON c.object_id = o.object_id AND c.include_unpublished = m.u
    -- the stored columns, as sets for the arrays (their order is the
    -- writer's), equal to the combination of every program's rows
    WHERE NOT COALESCE(
            o.programs @> COALESCE(c.programs, '{}') AND o.programs <@ COALESCE(c.programs, '{}')
        AND o.gratings @> COALESCE(c.gratings, '{}') AND o.gratings <@ COALESCE(c.gratings, '{}')
        AND o.observations @> COALESCE(c.observations, '{}') AND o.observations <@ COALESCE(c.observations, '{}')
        AND o.n_targets = COALESCE(c.n_targets, 0)
        AND o.n_spectra = COALESCE(c.n_spectra, 0)
        AND o.max_snr IS NOT DISTINCT FROM c.max_snr
        AND o.max_exposure_time IS NOT DISTINCT FROM c.max_exposure_time
        AND o.search_text IS NOT DISTINCT FROM
            public.object_search_text(o.object_name, c.target_names, c.programs, c.observations),
          false)
  ),
  gone AS (
    DELETE FROM object_aggregate_mismatches x
    WHERE x.object_id IN (SELECT ids.object_id FROM ids)
      AND NOT EXISTS (SELECT 1 FROM bad WHERE bad.object_id = x.object_id AND bad.u = x.include_unpublished)
  )
  INSERT INTO object_aggregate_mismatches (object_id, include_unpublished)
  SELECT bad.object_id, bad.u FROM bad
  ON CONFLICT (object_id, include_unpublished) DO NOTHING;
END;
$function$;

CREATE OR REPLACE FUNCTION public.refresh_object_program_aggregates (
  p_object_ids integer[]
)
  RETURNS void
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET plan_cache_mode TO 'force_custom_plan'
  AS $function$
BEGIN
  IF COALESCE(cardinality(p_object_ids), 0) = 0 THEN
    RETURN;
  END IF;
  PERFORM public.lock_object_aggregates(p_object_ids);
  -- (the ids are joined as a relation: = ANY over the backfill's
  -- every-object array would compare each row with every element)
  WITH ids AS (
    SELECT DISTINCT i AS object_id FROM unnest(p_object_ids) AS i
  ),
  tg AS (
    SELECT t.object_id, t.program_slug, t.observation, t.target_name, t.has_published_spectrum
    FROM ids
    JOIN targets t ON t.object_id = ids.object_id
  ),
  modes AS (
    SELECT * FROM (VALUES (false), (true)) AS m(u)
  ),
  tgt AS (
    SELECT tg.object_id, m.u, tg.program_slug, tg.observation,
           count(*)::integer AS n_targets,
           array_agg(DISTINCT tg.target_name ORDER BY tg.target_name) AS target_names
    FROM tg CROSS JOIN modes m
    WHERE m.u OR tg.has_published_spectrum
    GROUP BY tg.object_id, m.u, tg.program_slug, tg.observation
  ),
  spc AS (
    SELECT tg.object_id, m.u, tg.program_slug, tg.observation,
           count(*)::integer AS n_spectra,
           max(s.signal_to_noise) AS max_snr,
           max(s.exposure_time) AS max_exposure_time,
           array_agg(DISTINCT s.grating ORDER BY s.grating) FILTER (WHERE s.grating IS NOT NULL) AS gratings
    FROM tg
    JOIN spectra s ON s.target_name = tg.target_name
    CROSS JOIN modes m
    WHERE m.u OR (tg.has_published_spectrum AND s.deploy_status = 'published')
    GROUP BY tg.object_id, m.u, tg.program_slug, tg.observation
  ),
  fresh AS (
    SELECT tgt.object_id, tgt.u, tgt.program_slug, tgt.observation, tgt.n_targets,
           COALESCE(spc.n_spectra, 0) AS n_spectra, spc.max_snr, spc.max_exposure_time,
           COALESCE(spc.gratings, '{}'::text[]) AS gratings, tgt.target_names
    FROM tgt
    LEFT JOIN spc ON spc.object_id = tgt.object_id AND spc.u = tgt.u
                 AND spc.program_slug = tgt.program_slug AND spc.observation = tgt.observation
  ),
  gone AS (
    DELETE FROM object_program_aggregates a
    WHERE a.object_id IN (SELECT ids.object_id FROM ids)
      AND NOT EXISTS (
        SELECT 1 FROM fresh f
        WHERE f.object_id = a.object_id AND f.u = a.include_unpublished
          AND f.program_slug = a.program_slug AND f.observation = a.observation)
  )
  INSERT INTO object_program_aggregates AS a (
    object_id, include_unpublished, program_slug, observation,
    n_targets, n_spectra, max_snr, max_exposure_time, gratings, target_names)
  SELECT f.object_id, f.u, f.program_slug, f.observation,
         f.n_targets, f.n_spectra, f.max_snr, f.max_exposure_time, f.gratings, f.target_names
  FROM fresh f
  ON CONFLICT (object_id, include_unpublished, program_slug, observation) DO UPDATE SET
    n_targets = EXCLUDED.n_targets,
    n_spectra = EXCLUDED.n_spectra,
    max_snr = EXCLUDED.max_snr,
    max_exposure_time = EXCLUDED.max_exposure_time,
    gratings = EXCLUDED.gratings,
    target_names = EXCLUDED.target_names
  WHERE (a.n_targets, a.n_spectra, a.max_snr, a.max_exposure_time, a.gratings, a.target_names)
        IS DISTINCT FROM
        (EXCLUDED.n_targets, EXCLUDED.n_spectra, EXCLUDED.max_snr, EXCLUDED.max_exposure_time,
         EXCLUDED.gratings, EXCLUDED.target_names);

  PERFORM public.refresh_object_aggregate_mismatches(p_object_ids);
END;
$function$;

CREATE OR REPLACE FUNCTION public.refresh_object_program_aggregates_from_spectra()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
DECLARE
    v_names text[] := '{}';
    v_ids integer[] := '{}';
    v_more integer[];
BEGIN
    IF TG_OP = 'INSERT' THEN
        v_names := ARRAY(SELECT DISTINCT n.target_name FROM new_rows n);
    ELSIF TG_OP = 'DELETE' THEN
        v_names := ARRAY(SELECT DISTINCT o.target_name FROM old_rows o);
    ELSE
        -- what a spectrum contributes: its target, publication state,
        -- grating, S/N and exposure time; both versions of a changed row, as
        -- a set difference (see the targets trigger above)
        v_names := ARRAY(
            SELECT DISTINCT x.target_name
            FROM ((SELECT spectrum_id, target_name, deploy_status, grating, signal_to_noise, exposure_time FROM new_rows
                   EXCEPT
                   SELECT spectrum_id, target_name, deploy_status, grating, signal_to_noise, exposure_time FROM old_rows)
                  UNION ALL
                  (SELECT spectrum_id, target_name, deploy_status, grating, signal_to_noise, exposure_time FROM old_rows
                   EXCEPT
                   SELECT spectrum_id, target_name, deploy_status, grating, signal_to_noise, exposure_time FROM new_rows)) AS x);
    END IF;
    -- The objects of those targets. A transaction moving one of the targets
    -- to another object holds the refresh locks of both until it commits,
    -- and its refresh cannot see this statement's spectra: so once the locks
    -- of the objects read here are held (a statement of its own), read the
    -- targets again and add the objects they moved to, until none is new.
    LOOP
        -- (a set difference: <> ALL would compare each row with every id)
        v_more := ARRAY(
            SELECT t.object_id FROM unnest(v_names) AS n(target_name)
            JOIN targets t ON t.target_name = n.target_name
            WHERE t.object_id IS NOT NULL
            EXCEPT
            SELECT unnest(v_ids));
        EXIT WHEN cardinality(v_more) = 0;
        v_ids := v_ids || v_more;
        PERFORM public.lock_object_aggregates(v_ids);
    END LOOP;
    PERFORM public.refresh_object_program_aggregates(v_ids);
    RETURN NULL;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."lock_object_aggregates"(integer[]) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."lock_object_aggregates"(integer[]) TO "postgres";

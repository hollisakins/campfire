SET lock_timeout = '5s';
SET statement_timeout = '60s';
SET local check_function_bodies = off;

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
        -- the two floats within 1e-9 of each other: the deploy client
        -- computes the stored ones and the database the rows', and the
        -- last bits differ (production: up to 5e-13) for most objects; an
        -- exact test flagged nearly every object and sent it down the
        -- slow path
        AND (o.max_snr IS NOT DISTINCT FROM c.max_snr
             OR abs(o.max_snr - c.max_snr) <= 1e-9 * GREATEST(abs(o.max_snr), abs(c.max_snr)))
        AND (o.max_exposure_time IS NOT DISTINCT FROM c.max_exposure_time
             OR abs(o.max_exposure_time - c.max_exposure_time)
                <= 1e-9 * GREATEST(abs(o.max_exposure_time), abs(c.max_exposure_time)))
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

-- Hand-appended (pg-delta emits no DML): the flags of every object again
-- under the tolerant comparison. Reads objects and the per-program rows and
-- writes object_aggregate_mismatches only (production, 2026-12: about 113k
-- candidate rows, of which the exact comparison flagged nearly all).
SELECT public.refresh_object_aggregate_mismatches(ARRAY(SELECT o.object_id FROM public.objects o ORDER BY o.object_id));

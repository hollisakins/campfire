SET lock_timeout = '5s';
SET statement_timeout = '60s';

SET local check_function_bodies = off;

CREATE OR REPLACE FUNCTION public.match_objects_to_positions (
  p_ra            double precision[],
  p_dec           double precision[],
  p_radius_arcsec double precision,
  p_program_slugs text[],
  p_list_id       integer            DEFAULT NULL::integer
)
  RETURNS jsonb
  LANGUAGE sql
  STABLE
  AS $function$
  WITH pairs AS (
    SELECT p.ord - 1 AS row, o.object_id, o.object_name, o.ra, o.dec,
           2 * DEGREES(ASIN(SQRT(
             POWER(SIN(RADIANS(o.dec - p.dec) / 2), 2) +
             COS(RADIANS(p.dec)) * COS(RADIANS(o.dec)) *
             POWER(SIN(RADIANS(o.ra - p.ra) / 2), 2)
           ))) * 3600 AS separation
    FROM unnest(p_ra, p_dec) WITH ORDINALITY AS p(ra, "dec", ord)
    -- OFFSET 0 keeps this one index lookup per position. As a plain join it is
    -- planned for a handful of positions (the plan is made without the
    -- arguments) and reads the whole table for each: 25 s for 10,000
    -- positions among 40,000 objects, against 0.1 s.
    CROSS JOIN LATERAL (
      SELECT c.object_id, c.object_name, c.ra, c.dec
      FROM public.objects c
      WHERE c.dec BETWEEN p.dec - p_radius_arcsec / 3600.0 AND p.dec + p_radius_arcsec / 3600.0
        AND c.ra BETWEEN p.ra - p_radius_arcsec / 3600.0 / GREATEST(COS(RADIANS(p.dec)), 1e-6)
                     AND p.ra + p_radius_arcsec / 3600.0 / GREATEST(COS(RADIANS(p.dec)), 1e-6)
        AND c.programs && p_program_slugs
        AND c.is_active
        AND c.has_published_spectrum
      OFFSET 0
    ) o
  )
  SELECT COALESCE(jsonb_agg(jsonb_build_object(
           'row', x.row, 'object_name', x.object_name, 'ra', x.ra, 'dec', x.dec,
           'separation', x.separation,
           -- uncorrelated, so the members (and their read rule) are read once
           'tagged', x.object_id IN (SELECT m.object_id FROM public.object_list_members m
                                     WHERE m.list_id = p_list_id AND m.object_id IS NOT NULL)
         ) ORDER BY x.row, x.separation, x.object_name), '[]'::jsonb)
  FROM pairs x
  WHERE x.separation <= p_radius_arcsec;
$function$;

REVOKE ALL ON FUNCTION "public"."match_objects_to_positions"(double precision[], double precision[], double precision, text[], integer) FROM PUBLIC, "anon";

GRANT EXECUTE ON FUNCTION "public"."match_objects_to_positions"(double precision[], double precision[], double precision, text[], integer) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."match_objects_to_positions"(double precision[], double precision[], double precision, text[], integer) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."match_objects_to_positions"(double precision[], double precision[], double precision, text[], integer) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."match_objects_to_positions"(double precision[], double precision[], double precision, text[], integer) TO "service_role";

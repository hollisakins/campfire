SET lock_timeout = '5s';
SET statement_timeout = '60s';
SET local check_function_bodies = off;

DROP POLICY "select_dr_manifest" ON "public"."dr_manifest";

CREATE OR REPLACE FUNCTION public.dr_readable_release_programs()
  RETURNS TABLE (
    tag          text,
    program_slug text
  )
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT t.tag, s.slug
  FROM unnest(public.dr_visible_tags()) AS t(tag)
  CROSS JOIN LATERAL unnest(public.readable_program_slugs(public.dr_public_programs(t.tag))) AS s(slug);
$function$;

REVOKE ALL ON FUNCTION "public"."dr_readable_release_programs"() FROM PUBLIC, "anon";

CREATE POLICY "select_dr_manifest" ON "public"."dr_manifest"
  FOR SELECT
  TO "authenticated"
  USING
    ((( SELECT (NOT public.is_link_account())) AND (TAG = ANY (( SELECT public.dr_visible_tags() AS dr_visible_tags)::text[])) AND ((program_slug IS NULL) OR ((TAG, program_slug)
    IN ( SELECT r.tag,
    r.program_slug
   FROM public.dr_readable_release_programs() r(TAG, program_slug))))));

GRANT EXECUTE ON FUNCTION "public"."dr_readable_release_programs"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_readable_release_programs"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_readable_release_programs"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_readable_release_programs"() TO "service_role";

SET lock_timeout = '5s';
SET statement_timeout = '60s';
SET local check_function_bodies = off;

REVOKE ALL ON TABLE "public"."mv_filter_options" FROM "authenticated";

CREATE OR REPLACE FUNCTION public.get_filter_options (
  p_program_slugs text[]
)
  RETURNS TABLE (
    fields           text[],
    observations     text[],
    gratings         text[],
    photometry_bands text[]
  )
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
  SELECT m.fields,
         ARRAY(SELECT o.observation FROM observations o
               WHERE o.observation = ANY(m.observations)
                 AND o.program_slug = ANY(public.scoped_program_slugs(p_program_slugs))
                 AND (NOT COALESCE(public.is_link_account(), false)
                      OR o.observation = public.link_observation())
               ORDER BY o.observation),
         m.gratings, m.photometry_bands
  FROM mv_filter_options m;
$function$;

REVOKE ALL ON FUNCTION "public"."get_filter_options"(text[]) FROM PUBLIC, "anon";

GRANT EXECUTE ON FUNCTION "public"."get_filter_options"(text[]) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."get_filter_options"(text[]) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_filter_options"(text[]) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_filter_options"(text[]) TO "service_role";

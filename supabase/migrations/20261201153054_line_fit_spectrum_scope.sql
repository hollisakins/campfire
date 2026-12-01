SET lock_timeout = '5s';
SET statement_timeout = '60s';

SET local check_function_bodies = off;

CREATE OR REPLACE FUNCTION public.propagate_spectrum_scope_to_line_fits()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
    UPDATE line_fits f
       SET program_slug = NEW.program_slug,
           observation  = NEW.observation
     WHERE f.spectrum_id = NEW.id
       AND (f.program_slug IS DISTINCT FROM NEW.program_slug
            OR f.observation IS DISTINCT FROM NEW.observation);
    RETURN NULL;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."propagate_spectrum_scope_to_line_fits"() FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.sync_line_fit_spectrum_scope()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
    SELECT s.program_slug, s.observation
      INTO NEW.program_slug, NEW.observation
      FROM spectra s
     WHERE s.id = NEW.spectrum_id
       FOR SHARE;  -- see the concurrency note above
    -- No parent spectrum: both land NULL and the NOT NULL constraints reject
    -- the row (as does the spectrum_id FK).
    RETURN NEW;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."sync_line_fit_spectrum_scope"() FROM PUBLIC, "anon";

CREATE TRIGGER sync_line_fit_spectrum_scope_trigger
  BEFORE INSERT OR UPDATE OF spectrum_id, program_slug, observation ON public.line_fits
  FOR EACH ROW
  EXECUTE FUNCTION public.sync_line_fit_spectrum_scope();

CREATE TRIGGER propagate_spectrum_scope_to_line_fits_trigger
  AFTER UPDATE OF target_id, program_slug, observation ON public.spectra
  FOR EACH ROW
  WHEN (((old.program_slug IS DISTINCT FROM new.program_slug) OR (old.observation IS DISTINCT FROM new.observation)))
  EXECUTE FUNCTION public.propagate_spectrum_scope_to_line_fits();

GRANT EXECUTE ON FUNCTION "public"."propagate_spectrum_scope_to_line_fits"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."propagate_spectrum_scope_to_line_fits"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."propagate_spectrum_scope_to_line_fits"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."propagate_spectrum_scope_to_line_fits"() TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."sync_line_fit_spectrum_scope"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."sync_line_fit_spectrum_scope"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."sync_line_fit_spectrum_scope"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."sync_line_fit_spectrum_scope"() TO "service_role";

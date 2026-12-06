SET lock_timeout = '5s';
SET statement_timeout = '60s';

SET local check_function_bodies = off;

CREATE OR REPLACE FUNCTION public.remove_observation_storage_rows (
  p_observation text,
  p_keys        text[]
)
  RETURNS integer
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
DECLARE
  v_n integer;
BEGIN
  IF auth.uid() IS NOT NULL AND NOT is_admin() THEN
    RAISE EXCEPTION 'remove_observation_storage_rows: admin only' USING ERRCODE = '42501';
  END IF;
  DELETE FROM storage_objects
  WHERE observation = p_observation AND root = 'live' AND storage_key = ANY(p_keys);
  GET DIAGNOSTICS v_n = ROW_COUNT;
  RETURN v_n;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."remove_observation_storage_rows"(text, text[]) FROM PUBLIC, "anon";

GRANT EXECUTE ON FUNCTION "public"."remove_observation_storage_rows"(text, text[]) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."remove_observation_storage_rows"(text, text[]) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."remove_observation_storage_rows"(text, text[]) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."remove_observation_storage_rows"(text, text[]) TO "service_role";

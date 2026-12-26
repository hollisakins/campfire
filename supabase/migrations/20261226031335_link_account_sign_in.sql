SET lock_timeout = '5s';
SET statement_timeout = '60s';

SET local check_function_bodies = off;

CREATE OR REPLACE FUNCTION public.keep_link_account_sign_in()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
    IF EXISTS (SELECT 1 FROM user_profiles WHERE user_id = OLD.id AND is_link_account) THEN
        RAISE EXCEPTION 'A share link''s sign-in cannot be changed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."keep_link_account_sign_in"() FROM PUBLIC, "anon";

CREATE TRIGGER keep_link_account_sign_in_trigger
  BEFORE UPDATE ON auth.users
  FOR EACH ROW
  WHEN
    ((((old.encrypted_password)::text IS DISTINCT FROM (new.encrypted_password)::text) OR ((old.email)::text IS DISTINCT FROM (new.email)::text) OR (((old.email_change)::text IS
    DISTINCT FROM (new.email_change)::text) AND ((new.email_change)::text <> ''::text))))
  EXECUTE FUNCTION public.keep_link_account_sign_in();

GRANT EXECUTE ON FUNCTION "public"."keep_link_account_sign_in"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."keep_link_account_sign_in"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."keep_link_account_sign_in"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."keep_link_account_sign_in"() TO "service_role", "supabase_auth_admin";

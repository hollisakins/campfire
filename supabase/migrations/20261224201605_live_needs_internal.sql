SET lock_timeout = '5s';
SET statement_timeout = '60s';

SET local check_function_bodies = off;

ALTER TABLE "public"."pending_invites"
  ADD COLUMN "is_internal" boolean NOT NULL DEFAULT true;

ALTER TABLE "public"."user_profiles"
  ADD COLUMN "is_internal" boolean NOT NULL DEFAULT false;

CREATE OR REPLACE FUNCTION public.accessible_program_slugs()
  RETURNS text[]
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
  SELECT CASE WHEN public.can_read_live() THEN public.readable_program_slugs(
    COALESCE((SELECT array_agg(program_slug) FROM programs WHERE is_public = true), '{}'::text[]))
  ELSE '{}'::text[] END;
$function$;

CREATE OR REPLACE FUNCTION public.can_read_live()
  RETURNS boolean
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT NOT public.live_needs_internal() OR COALESCE(
    (SELECT is_internal OR is_admin OR is_link_account FROM user_profiles WHERE user_id = auth.uid()),
    false);
$function$;

CREATE OR REPLACE FUNCTION public.drop_public_program_grants()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
    DELETE FROM user_program_access WHERE program_slug = NEW.program_slug;
    RETURN NULL;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."drop_public_program_grants"() FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.enforce_profile_role_update_scope()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  AS $function$
BEGIN
    IF auth.uid() IS NULL OR public.is_admin() THEN
        RETURN NEW;
    END IF;

    IF OLD.is_admin IS DISTINCT FROM NEW.is_admin
       OR OLD.can_comment IS DISTINCT FROM NEW.can_comment
       OR OLD.can_inspect IS DISTINCT FROM NEW.can_inspect
       OR OLD.is_group_account IS DISTINCT FROM NEW.is_group_account
       OR OLD.is_link_account IS DISTINCT FROM NEW.is_link_account
       -- Depth 1 is the user's own UPDATE. Deeper is grant_makes_internal,
       -- which fires as the user when they redeem an access code.
       OR (OLD.is_internal IS DISTINCT FROM NEW.is_internal AND pg_trigger_depth() = 1) THEN
        RAISE EXCEPTION 'Only admins may change role columns on user_profiles'
            USING ERRCODE = 'insufficient_privilege';
    END IF;

    RETURN NEW;
END;
$function$;

CREATE OR REPLACE FUNCTION public.grant_makes_internal()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
    UPDATE user_profiles SET is_internal = true WHERE user_id = NEW.user_id AND NOT is_internal;
    RETURN NULL;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."grant_makes_internal"() FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.live_needs_internal()
  RETURNS boolean
  LANGUAGE sql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$ SELECT false $function$;

REVOKE ALL ON FUNCTION "public"."live_needs_internal"() FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.redeem_access_code (
  p_code text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  v_uid uuid := auth.uid();
  v_code access_codes%ROWTYPE;
  v_slugs text[];
BEGIN
  IF v_uid IS NULL THEN
    RETURN jsonb_build_object('status', 'unauthenticated');
  END IF;

  IF public.is_group_account() THEN
    RETURN jsonb_build_object('status', 'group_account');
  END IF;

  SELECT * INTO v_code
  FROM access_codes
  WHERE code = p_code AND is_active = true
  FOR UPDATE;

  IF NOT FOUND THEN
    RETURN jsonb_build_object('status', 'invalid');
  END IF;

  IF v_code.expires_at IS NOT NULL AND v_code.expires_at < NOW() THEN
    RETURN jsonb_build_object('status', 'expired');
  END IF;

  IF v_code.max_uses IS NOT NULL AND v_code.use_count >= v_code.max_uses THEN
    RETURN jsonb_build_object('status', 'exhausted');
  END IF;

  IF EXISTS (
    SELECT 1 FROM code_redemptions
    WHERE code_id = v_code.id AND user_id = v_uid
  ) THEN
    RETURN jsonb_build_object('status', 'already_redeemed');
  END IF;

  IF v_code.grants_all_programs THEN
    SELECT array_agg(program_slug) INTO v_slugs FROM programs WHERE is_public IS NOT TRUE;
  ELSE
    SELECT array_agg(program_slug) INTO v_slugs FROM programs
    WHERE program_slug = ANY (v_code.program_slugs) AND is_public IS NOT TRUE;
  END IF;

  IF v_slugs IS NULL OR array_length(v_slugs, 1) IS NULL THEN
    RETURN jsonb_build_object('status', 'no_programs');
  END IF;

  INSERT INTO user_program_access (user_id, program_slug, granted_by)
  SELECT v_uid, slug, v_code.created_by
  FROM unnest(v_slugs) AS slug
  ON CONFLICT (user_id, program_slug) DO NOTHING;

  INSERT INTO code_redemptions (code_id, user_id)
  VALUES (v_code.id, v_uid);

  UPDATE access_codes
  SET use_count = use_count + 1
  WHERE id = v_code.id;

  RETURN jsonb_build_object(
    'status', 'ok',
    'grants_all_programs', v_code.grants_all_programs,
    'programs_granted', COALESCE(array_length(v_slugs, 1), 0)
  );
END;
$function$;

CREATE OR REPLACE FUNCTION public.skip_public_program_grant()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
    -- FOR SHARE: a concurrent flip to public waits, then sees this grant
    PERFORM 1 FROM programs WHERE program_slug = NEW.program_slug FOR SHARE;
    IF EXISTS (SELECT 1 FROM programs WHERE program_slug = NEW.program_slug AND is_public) THEN
        RETURN NULL;
    END IF;
    RETURN NEW;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."skip_public_program_grant"() FROM PUBLIC, "anon";

CREATE TRIGGER drop_public_program_grants_trigger
  AFTER UPDATE OF is_public ON public.programs
  FOR EACH ROW
  WHEN (((new.is_public IS TRUE) AND (old.is_public IS NOT TRUE)))
  EXECUTE FUNCTION public.drop_public_program_grants();

CREATE TRIGGER grant_makes_internal_trigger
  AFTER INSERT ON public.user_program_access
  FOR EACH ROW
  EXECUTE FUNCTION public.grant_makes_internal();

CREATE TRIGGER skip_public_program_grant_trigger
  BEFORE INSERT ON public.user_program_access
  FOR EACH ROW
  EXECUTE FUNCTION public.skip_public_program_grant();

CREATE POLICY "live_is_internal" ON "public"."catalog_matches"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."comments"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."deployments"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."fields"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."flag_audit_log"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."line_fits"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."lines"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."list_audit_log"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."mosaics"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."object_aggregate_mismatches"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."object_list_members"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."object_list_shares"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."object_lists"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."object_program_aggregates"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."objects"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."observations"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."photometry"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."pointings"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."programs"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."shutters"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."spectra"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."storage_objects"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."targets"
  AS RESTRICTIVE
  FOR ALL
  TO "authenticated"
  USING (( SELECT public.can_read_live() AS can_read_live));

CREATE POLICY "live_is_internal" ON "public"."user_profiles"
  AS RESTRICTIVE
  FOR SELECT
  TO "authenticated"
  USING ((( SELECT public.can_read_live() AS can_read_live) OR (user_id = ( SELECT auth.uid() AS uid))));

REVOKE ALL ON FUNCTION "public"."can_read_live"() FROM PUBLIC;

GRANT EXECUTE ON FUNCTION "public"."can_read_live"() TO "anon", "authenticated";

REVOKE ALL ON FUNCTION "public"."can_read_live"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."can_read_live"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."can_read_live"() TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."drop_public_program_grants"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."drop_public_program_grants"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."drop_public_program_grants"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."drop_public_program_grants"() TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."grant_makes_internal"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."grant_makes_internal"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."grant_makes_internal"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."grant_makes_internal"() TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."live_needs_internal"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."live_needs_internal"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."live_needs_internal"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."live_needs_internal"() TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."skip_public_program_grant"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."skip_public_program_grant"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."skip_public_program_grant"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."skip_public_program_grant"() TO "service_role";

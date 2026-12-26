SET lock_timeout = '5s';
SET statement_timeout = '60s';

SET local check_function_bodies = off;

DROP POLICY "select_dr_docs" ON "public"."dr_docs";

DROP POLICY "select_dr_errata" ON "public"."dr_errata";

DROP POLICY "select_dr_fields" ON "public"."dr_fields";

DROP POLICY "select_dr_manifest" ON "public"."dr_manifest";

DROP POLICY "select_dr_mosaics" ON "public"."dr_mosaics";

DROP POLICY "select_dr_releases" ON "public"."dr_releases";

DROP POLICY "authenticated_select_fitsgl_datasets" ON "public"."fitsgl_datasets";

DROP POLICY "self_update_profile" ON "public"."user_profiles";

CREATE OR REPLACE FUNCTION public.account_reads_live (
  p_user_id uuid
)
  RETURNS boolean
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT NOT public.live_needs_internal() OR COALESCE(
    (SELECT is_internal OR is_admin OR is_link_account FROM user_profiles WHERE user_id = p_user_id),
    false);
$function$;

REVOKE ALL ON FUNCTION "public"."account_reads_live"(uuid) FROM PUBLIC, "anon", "authenticated";

CREATE OR REPLACE FUNCTION public.can_read_live()
  RETURNS boolean
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$ SELECT public.account_reads_live(auth.uid()) $function$;

CREATE OR REPLACE FUNCTION public.dr_imaging_shapes (
  p_tags text[]
)
  RETURNS TABLE (
    tag         text,
    filters     integer,
    tiles       integer,
    instruments text[]
  )
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT m.tag,
         count(DISTINCT (COALESCE(m.instrument, 'nircam'), m.filter))::integer,
         count(DISTINCT m.tile)::integer,
         array_agg(DISTINCT COALESCE(m.instrument, 'nircam'))
  FROM dr_mosaics m
  JOIN dr_releases r ON r.tag = m.tag
  WHERE m.tag = ANY (p_tags)
    AND m.deploy_status = 'published'
    AND (r.state IN ('published', 'retired') OR (SELECT public.is_admin()))
  GROUP BY m.tag
$function$;

CREATE OR REPLACE FUNCTION public.inspector_is_internal()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SET search_path TO 'public'
  AS $function$
BEGIN
    NEW.is_internal := true;
    RETURN NEW;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."inspector_is_internal"() FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.list_share_needs_reader()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
    IF NOT public.account_reads_live(NEW.user_id)
       OR EXISTS (SELECT 1 FROM user_profiles WHERE user_id = NEW.user_id AND is_link_account) THEN
        RAISE EXCEPTION 'This account cannot open tags'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."list_share_needs_reader"() FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.release_data_schema (
  p_tag text
)
  RETURNS text
  LANGUAGE sql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT r.schema_name
  FROM public.releases r
  WHERE r.tag = p_tag
    AND (public.release_data_signed_out()
         OR NOT (COALESCE(current_setting('role', true), '') = 'anon'
                 OR COALESCE((SELECT auth.role()), '') = 'anon'
                 OR (SELECT public.is_link_account())))
$function$;

CREATE TRIGGER list_share_needs_reader_trigger
  BEFORE INSERT OR UPDATE OF user_id ON public.object_list_shares
  FOR EACH ROW
  EXECUTE FUNCTION public.list_share_needs_reader();

CREATE TRIGGER inspector_is_internal_trigger
  BEFORE INSERT OR UPDATE OF can_inspect, is_internal ON public.user_profiles
  FOR EACH ROW
  WHEN (((new.can_inspect IS TRUE) AND (NOT new.is_internal)))
  EXECUTE FUNCTION public.inspector_is_internal();

CREATE POLICY "select_dr_docs" ON "public"."dr_docs"
  FOR SELECT
  TO "authenticated"
  USING ((TAG = ANY (( SELECT public.dr_visible_tags() AS dr_visible_tags)::text[])));

CREATE POLICY "select_dr_errata" ON "public"."dr_errata"
  FOR SELECT
  TO "authenticated"
  USING ((TAG = ANY (( SELECT public.dr_visible_tags() AS dr_visible_tags)::text[])));

CREATE POLICY "select_dr_fields" ON "public"."dr_fields"
  FOR SELECT
  TO "authenticated"
  USING
    (((( SELECT (NOT public.is_link_account())) OR ( SELECT public.release_data_signed_out() AS release_data_signed_out)) AND (TAG = ANY (( SELECT public.dr_visible_tags() AS
    dr_visible_tags)::text[])) AND ((EXISTS ( SELECT 1
   FROM public.dr_mosaics ni
  WHERE ((ni.tag = dr_fields.tag) AND (ni.field = dr_fields.field) AND (ni.deploy_status = 'published'::text)))) OR ( SELECT public.is_admin() AS is_admin))));

CREATE POLICY "select_dr_manifest" ON "public"."dr_manifest"
  FOR SELECT
  TO "authenticated"
  USING
    (((( SELECT (NOT public.is_link_account())) OR ((spectrum_name IS NULL) AND (program_slug IS NULL) AND ((component = 'page'::text) OR (product_type ~~ '%\_layout'::text) OR (
    SELECT public.release_data_signed_out() AS release_data_signed_out)))) AND (TAG = ANY (( SELECT public.dr_visible_tags() AS dr_visible_tags)::text[])) AND
    ((program_slug IS NULL) OR ((TAG, program_slug) IN ( SELECT r.tag,
    r.program_slug
   FROM public.dr_readable_release_programs() r(TAG, program_slug))))));

CREATE POLICY "select_dr_mosaics" ON "public"."dr_mosaics"
  FOR SELECT
  TO "authenticated"
  USING
    (((( SELECT (NOT public.is_link_account())) OR ( SELECT public.release_data_signed_out() AS release_data_signed_out)) AND (TAG = ANY (( SELECT public.dr_visible_tags() AS
    dr_visible_tags)::text[])) AND ((deploy_status = 'published'::text) OR ( SELECT public.is_admin() AS is_admin))));

CREATE POLICY "select_dr_releases" ON "public"."dr_releases"
  FOR SELECT
  TO "authenticated"
  USING ((TAG = ANY (( SELECT public.dr_visible_tags() AS dr_visible_tags)::text[])));

CREATE POLICY "authenticated_select_fitsgl_datasets" ON "public"."fitsgl_datasets"
  FOR SELECT
  TO "authenticated"
  USING ((( SELECT public.is_admin() AS is_admin) OR public.fitsgl_dataset_is_public(field, tiles, bands, pixel_scale, band_scales)));

CREATE POLICY "self_update_profile" ON "public"."user_profiles"
  FOR UPDATE
  TO "authenticated"
  USING (((user_id = ( SELECT auth.uid() AS uid)) AND ( SELECT (NOT public.is_link_account()))))
  WITH CHECK (((user_id = ( SELECT auth.uid() AS uid)) AND ( SELECT (NOT public.is_link_account()))));

COMMENT ON FUNCTION "public"."dr_visible_tags"() IS 'Data-release tags the caller may read: published and retired ones for everyone, every state for admins. Uncorrelated in the dr_* policies so it is evaluated once per query.';

COMMENT ON FUNCTION "public"."release_data_schema"(text) IS 'The sealed schema of a published release, or NULL: for a signed-out caller (anon) or a share link while release_data_signed_out() is false, and for a tag that is not a published release with a schema.';

REVOKE ALL ON FUNCTION "public"."account_reads_live"(uuid) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."account_reads_live"(uuid) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."account_reads_live"(uuid) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."inspector_is_internal"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."inspector_is_internal"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."inspector_is_internal"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."inspector_is_internal"() TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."list_share_needs_reader"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."list_share_needs_reader"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."list_share_needs_reader"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."list_share_needs_reader"() TO "service_role";

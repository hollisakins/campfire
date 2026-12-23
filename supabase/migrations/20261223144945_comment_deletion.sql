SET lock_timeout = '5s';
SET statement_timeout = '60s';
SET local check_function_bodies = off;

DROP POLICY "insert_comments_by_access" ON "public"."comments";

DROP POLICY "select_comments_by_access" ON "public"."comments";

ALTER TABLE "public"."comments"
  ADD COLUMN "deleted_at" timestamp WITH time zone;

ALTER TABLE "public"."comments"
  ADD COLUMN "deleted_by" uuid;

CREATE OR REPLACE FUNCTION public.set_comment_deleted (
  p_comment_id integer,
  p_deleted    boolean
)
  RETURNS void
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
DECLARE
  v_uid uuid := auth.uid();
  v_admin boolean := public.is_admin();
BEGIN
  IF p_deleted THEN
    UPDATE comments
    SET is_deleted = true, deleted_at = now(), deleted_by = v_uid
    WHERE id = p_comment_id AND is_deleted IS NOT TRUE
      AND (user_id = v_uid OR v_admin);
  ELSE
    UPDATE comments
    SET is_deleted = false, deleted_at = NULL, deleted_by = NULL
    WHERE id = p_comment_id AND is_deleted
      AND (deleted_by = v_uid OR v_admin);
  END IF;
  IF NOT FOUND THEN
    -- one answer for "no such comment" and "not yours": an id tells nothing
    RAISE EXCEPTION 'comment % cannot be changed', p_comment_id USING ERRCODE = '42501';
  END IF;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."set_comment_deleted"(integer, boolean) FROM PUBLIC, "anon";

ALTER TABLE "public"."comments"
  ADD CONSTRAINT "comments_deleted_by_fkey" FOREIGN KEY (deleted_by) REFERENCES auth.users(id) ON DELETE SET NULL;

CREATE POLICY "insert_comments_by_access" ON "public"."comments"
  FOR INSERT
  TO "authenticated"
  WITH CHECK (((((target_id IS NOT NULL) AND (EXISTS ( SELECT 1
   FROM public.targets t
  WHERE ((t.target_id = comments.target_id) AND (t.program_slug = ANY (( SELECT public.accessible_program_slugs() AS accessible_program_slugs)::text[])))))) OR
    ((target_id IS NULL) AND (object_id IS NOT NULL) AND (EXISTS ( SELECT 1
   FROM public.objects o
  WHERE ((o.object_id = comments.object_id) AND (o.programs && ( SELECT public.accessible_program_slugs() AS accessible_program_slugs))))))) AND
    ( SELECT public.can_comment() AS can_comment) AND (user_id = ( SELECT auth.uid() AS uid)) AND (is_deleted IS NOT TRUE)));

CREATE POLICY "select_comments_by_access" ON "public"."comments"
  FOR SELECT
  TO "authenticated"
  USING ((( SELECT (NOT public.is_link_account())) AND ((is_deleted IS NOT TRUE) OR ( SELECT public.is_admin() AS is_admin)) AND (((target_id IS NOT NULL) AND (EXISTS ( SELECT 1
   FROM public.targets t
  WHERE
    ((t.target_id = comments.target_id) AND (t.program_slug = ANY (( SELECT public.accessible_program_slugs() AS accessible_program_slugs)::text[])) AND (t.has_published_spectrum
    OR ( SELECT public.is_admin() AS is_admin)))))) OR ((target_id IS NULL) AND (object_id IS NOT NULL) AND (EXISTS ( SELECT 1
   FROM public.objects o
  WHERE
    ((o.object_id = comments.object_id) AND (o.programs && ( SELECT public.accessible_program_slugs() AS accessible_program_slugs)) AND (o.has_published_spectrum OR ( SELECT
    public.is_admin() AS is_admin)) AND (o.is_active OR ( SELECT public.is_admin() AS is_admin)))))))));

GRANT EXECUTE ON FUNCTION "public"."set_comment_deleted"(integer, boolean) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."set_comment_deleted"(integer, boolean) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."set_comment_deleted"(integer, boolean) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."set_comment_deleted"(integer, boolean) TO "service_role";

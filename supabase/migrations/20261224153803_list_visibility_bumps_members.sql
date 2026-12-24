SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- An object's tags, as /sync/objects carries them, are the slugs of the lists
-- its reader can see. A new slug, a list going private or public, and a share
-- of a private list changed them without touching objects.updated_at, so an
-- incremental sync never returned the objects and mirrors kept the old tags.
-- Each now bumps the list's members.

SET local check_function_bodies = off;

CREATE OR REPLACE FUNCTION public.bump_list_members()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
DECLARE
    v_list_id integer;
BEGIN
    IF TG_TABLE_NAME = 'object_lists' THEN
        v_list_id := NEW.id;
    ELSE
        SELECT id INTO v_list_id FROM object_lists
        WHERE id = CASE WHEN TG_OP = 'DELETE' THEN OLD.list_id ELSE NEW.list_id END
          AND visibility = 'private';
    END IF;

    UPDATE objects SET updated_at = NOW()
    WHERE object_id IN (SELECT object_id FROM object_list_members WHERE list_id = v_list_id);

    RETURN NULL;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."bump_list_members"() FROM PUBLIC, "anon";

CREATE TRIGGER bump_list_members_share
  AFTER INSERT OR DELETE ON public.object_list_shares
  FOR EACH ROW
  EXECUTE FUNCTION public.bump_list_members();

CREATE TRIGGER bump_list_members_list
  AFTER UPDATE OF slug, visibility ON public.object_lists
  FOR EACH ROW
  WHEN (((old.slug IS DISTINCT FROM new.slug) OR ((old.visibility = 'private'::text) IS DISTINCT FROM (new.visibility = 'private'::text))))
  EXECUTE FUNCTION public.bump_list_members();

GRANT EXECUTE ON FUNCTION "public"."bump_list_members"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."bump_list_members"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."bump_list_members"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."bump_list_members"() TO "service_role";

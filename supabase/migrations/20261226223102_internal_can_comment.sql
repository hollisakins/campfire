SET lock_timeout = '5s';
SET statement_timeout = '60s';

SET local check_function_bodies = off;

ALTER TABLE "public"."user_profiles"
  DROP CONSTRAINT "user_profiles_link_account_readonly";

ALTER TABLE "public"."pending_invites"
  DROP COLUMN "can_comment";

ALTER TABLE "public"."user_profiles"
  DROP COLUMN "can_comment";

CREATE OR REPLACE FUNCTION public.account_may_comment (
  p_user_id uuid
)
  RETURNS boolean
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT COALESCE(
    (SELECT (is_internal OR COALESCE(is_admin, false)) AND NOT COALESCE(is_group_account, false) AND NOT is_link_account
     FROM user_profiles WHERE user_id = p_user_id),
    false);
$function$;

REVOKE ALL ON FUNCTION "public"."account_may_comment"(uuid) FROM PUBLIC, "anon", "authenticated";

CREATE OR REPLACE FUNCTION public.can_comment()
  RETURNS boolean
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$ SELECT public.account_may_comment(auth.uid()) $function$;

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

CREATE OR REPLACE FUNCTION public.handle_new_user()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
DECLARE
    v_base text;
    v_username text;
    v_full_name text;
    v_suffix integer := 0;
BEGIN
    -- Only handle genuine self-service signups.
    IF NEW.raw_user_meta_data->>'self_signup' IS DISTINCT FROM 'true' THEN
        RETURN NEW;
    END IF;

    -- Derive a username candidate from metadata or the email local-part, then
    -- coerce it to satisfy user_profiles_username_check
    -- (^[a-z0-9][a-z0-9._-]{0,38}[a-z0-9]$).
    v_base := lower(coalesce(
        nullif(NEW.raw_user_meta_data->>'username', ''),
        split_part(NEW.email, '@', 1)
    ));
    v_base := regexp_replace(v_base, '[^a-z0-9._-]', '', 'g');
    v_base := regexp_replace(v_base, '^[._-]+', '');
    v_base := regexp_replace(v_base, '[._-]+$', '');
    IF length(v_base) < 2 THEN
        v_base := 'user' || v_base;
    END IF;
    v_base := left(v_base, 38);
    v_base := regexp_replace(v_base, '[._-]+$', '');

    v_full_name := coalesce(nullif(NEW.raw_user_meta_data->>'full_name', ''), v_base);

    -- De-duplicate with a numeric suffix if needed.
    v_username := v_base;
    WHILE EXISTS (SELECT 1 FROM public.user_profiles WHERE username = v_username) LOOP
        v_suffix := v_suffix + 1;
        v_username := left(v_base, 39 - length(v_suffix::text)) || v_suffix::text;
    END LOOP;

    INSERT INTO public.user_profiles (
        user_id, username, full_name,
        is_group_account, can_inspect, is_admin
    )
    VALUES (
        NEW.id, v_username, v_full_name,
        false, false, false
    )
    ON CONFLICT (user_id) DO NOTHING;

    RETURN NEW;
END;
$function$;

CREATE OR REPLACE FUNCTION public.list_members_edit (
  p_user_id             uuid,
  p_list_slug           text,
  p_action              text,
  p_object_names        text[],
  p_program_slugs       text[],
  p_include_unpublished boolean DEFAULT false
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SET search_path TO 'public'
  AS $function$
DECLARE
  v_list      object_lists%ROWTYPE;
  v_wanted    TEXT[];
  v_ids       INTEGER[];   -- objects.object_id of the requested objects in scope
  v_changed   INTEGER[];
  v_relinked  INTEGER[];
  v_members   INTEGER[];   -- of v_ids, the members once the write is done
BEGIN
  IF p_action IS NULL OR p_action NOT IN ('add', 'remove') THEN
    RETURN jsonb_build_object('error', 'bad_action');
  END IF;

  IF NOT public.account_may_comment(p_user_id) THEN
    RETURN jsonb_build_object('error', 'cannot_comment');
  END IF;

  -- The lists this user can see, as get_lists_for_sync names them.
  SELECT ol.* INTO v_list
  FROM object_lists ol
  WHERE ol.slug = p_list_slug
    AND (ol.created_by = p_user_id
         OR ol.visibility IN ('public_read', 'public_edit')
         OR ol.id IN (SELECT list_id FROM object_list_shares WHERE user_id = p_user_id));
  IF NOT FOUND THEN
    RETURN jsonb_build_object('error', 'list_not_found');
  END IF;
  IF v_list.created_by IS DISTINCT FROM p_user_id OR v_list.is_system THEN
    RETURN jsonb_build_object('error', 'not_owner');
  END IF;

  PERFORM set_config('campfire.list_actor', p_user_id::text, true);

  v_wanted := ARRAY(SELECT DISTINCT x FROM unnest(COALESCE(p_object_names, '{}')) AS x
                    WHERE x IS NOT NULL ORDER BY 1);

  v_ids := ARRAY(
    SELECT o.object_id
    FROM objects o
    WHERE o.object_name = ANY(v_wanted)
      AND o.programs && p_program_slugs
      AND (p_include_unpublished OR o.has_published_spectrum)
      AND o.is_active);

  IF p_action = 'add' THEN
    -- 1) Re-link coordinate-only rows. Two requested objects at one position
    --    match the same row; it goes to one of them and the other is a
    --    conflict.
    WITH relinked AS (
      UPDATE object_list_members m
      SET object_id = o.object_id
      FROM objects o
      WHERE m.list_id = v_list.id
        AND m.object_id IS NULL
        AND o.object_id = ANY(v_ids)
        AND m.ra = o.ra AND m.dec = o.dec
        AND NOT EXISTS (SELECT 1 FROM object_list_members x
                        WHERE x.list_id = v_list.id AND x.object_id = o.object_id)
      RETURNING m.object_id, m.ra, m.dec
    ),
    audited AS (
      INSERT INTO list_audit_log (list_id, object_id, user_id, action, ra, dec)
      SELECT v_list.id, r.object_id, p_user_id, 'add', r.ra, r.dec FROM relinked r
    )
    SELECT COALESCE(array_agg(r.object_id), '{}') INTO v_relinked FROM relinked r;

    UPDATE objects SET updated_at = NOW() WHERE object_id = ANY(v_relinked);

    -- 2) Insert the rest. A position taken by another object's row (or by a
    --    second requested object: DISTINCT ON, since one statement cannot
    --    propose a key twice) is skipped and reported as a conflict below.
    WITH ins AS (
      INSERT INTO object_list_members (list_id, object_id, ra, dec, added_by)
      SELECT DISTINCT ON (o.ra, o.dec) v_list.id, o.object_id, o.ra, o.dec, p_user_id
      FROM objects o
      WHERE o.object_id = ANY(v_ids)
        AND NOT EXISTS (SELECT 1 FROM object_list_members m
                        WHERE m.list_id = v_list.id AND m.object_id = o.object_id)
      ORDER BY o.ra, o.dec, o.object_id
      ON CONFLICT (list_id, ra, dec) DO NOTHING
      RETURNING object_id
    )
    SELECT v_relinked || COALESCE(array_agg(i.object_id), '{}') INTO v_changed FROM ins i;

    -- Read back: this also counts a row a concurrent call committed meanwhile.
    v_members := ARRAY(SELECT m.object_id FROM object_list_members m
                       WHERE m.list_id = v_list.id AND m.object_id = ANY(v_ids));
  ELSE
    WITH del AS (
      DELETE FROM object_list_members m
      WHERE m.list_id = v_list.id AND m.object_id = ANY(v_ids)
      RETURNING m.object_id
    )
    SELECT COALESCE(array_agg(d.object_id), '{}') INTO v_changed FROM del d;

    -- Every object in scope is now "not a member": changed or unchanged.
    v_members := v_ids;
  END IF;

  RETURN (
    SELECT jsonb_build_object(
      'list', jsonb_build_object('id', v_list.id, 'slug', v_list.slug, 'name', v_list.name),
      'action', p_action,
      'changed', COALESCE(jsonb_agg(o.object_name ORDER BY o.object_name)
                   FILTER (WHERE o.object_id = ANY(v_changed)), '[]'::jsonb),
      'unchanged', COALESCE(jsonb_agg(o.object_name ORDER BY o.object_name)
                     FILTER (WHERE o.object_id = ANY(v_members) AND o.object_id <> ALL(v_changed)), '[]'::jsonb),
      'conflict', COALESCE(jsonb_agg(o.object_name ORDER BY o.object_name)
                    FILTER (WHERE o.object_id <> ALL(v_members) AND o.object_id <> ALL(v_changed)), '[]'::jsonb),
      'not_found', to_jsonb(ARRAY(
        SELECT x FROM unnest(v_wanted) AS x
        WHERE x NOT IN (SELECT o2.object_name FROM objects o2 WHERE o2.object_id = ANY(v_ids))
        ORDER BY 1))
    )
    FROM objects o
    WHERE o.object_id = ANY(v_ids)
  );
END;
$function$;

ALTER TABLE "public"."user_profiles"
  ADD CONSTRAINT "user_profiles_group_account_readonly" CHECK ((NOT (COALESCE(is_group_account, false) AND (COALESCE(can_inspect, false) OR COALESCE(is_admin, false)))));

ALTER TABLE "public"."user_profiles"
  ADD CONSTRAINT "user_profiles_link_account_readonly" CHECK ((NOT (is_link_account AND (COALESCE(can_inspect, false) OR COALESCE(is_admin, false)))));

COMMENT ON FUNCTION "public"."list_members_edit"(uuid, text, text, text[], text[], boolean) IS 'Add or remove objects (by objects.object_name) on one of the user''s own lists, for POST /api/v1/lists/members. Service role only: checks account_may_comment, ownership and the caller''s program scope on the explicit user, and names that user to the audit trigger. Returns {error} or {list, action, changed, unchanged, conflict, not_found}.';

REVOKE ALL ON FUNCTION "public"."account_may_comment"(uuid) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."account_may_comment"(uuid) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."account_may_comment"(uuid) TO "service_role";

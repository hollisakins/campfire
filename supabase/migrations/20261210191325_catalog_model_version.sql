SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- The live catalog states its model version (catalog_model_version), and a
-- deploy lease refuses a writer built for another major (begin_deploy_scope
-- gains p_model_major). Generated from supabase/schemas/ by pg-delta.
SET local check_function_bodies = off;

DROP FUNCTION "public"."begin_deploy_scope"(text, text, uuid, text, boolean);

CREATE OR REPLACE FUNCTION public.begin_deploy_scope (
  p_scope_type  text,
  p_scope_key   text,
  p_actor       uuid    DEFAULT NULL::uuid,
  p_host        text    DEFAULT NULL::text,
  p_steal       boolean DEFAULT false,
  p_model_major integer DEFAULT NULL::integer
)
  RETURNS json
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  v_is_admin boolean;
  v_row deploy_scope_state%ROWTYPE;
  v_live boolean;
  v_previous json;
  v_version integer;
  v_model_major integer;
BEGIN
  SELECT COALESCE(up.is_admin, false) INTO v_is_admin
  FROM user_profiles up WHERE up.user_id = auth.uid();
  IF NOT (COALESCE(v_is_admin, false) OR COALESCE(auth.role(), '') = 'service_role') THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  IF p_scope_type NOT IN ('observation', 'field') THEN
    RAISE EXCEPTION 'Invalid scope_type: %', p_scope_type;
  END IF;

  SELECT m.major INTO v_model_major FROM catalog_model_version() m;
  IF COALESCE(p_model_major, 0) <> v_model_major THEN
    RAISE EXCEPTION 'catalog_model_mismatch: this database serves catalog model %, the client writes model %',
        v_model_major, COALESCE(p_model_major::text, '0 (not stated)')
      USING ERRCODE = 'CF426',
            DETAIL = json_build_object('server_major', v_model_major,
                                       'client_major', p_model_major)::text;
  END IF;

  -- Data-release interlock (P4a): a freeze snapshot must not see a deploy's
  -- partial catalog update and a deploy must not start into a freeze. The
  -- same advisory lock is held by dr_freeze_job for the whole freeze
  -- transaction (a few minutes on the Small instance). It is TRIED, not
  -- waited for: a blocking wait would outlast the API role's 8 s statement
  -- timeout and surface as a generic timeout instead of this refusal. Held
  -- means a freeze is running; a release left in `freezing` (enqueued, the
  -- pg_cron job not yet run) refuses the deploy too.
  IF NOT pg_try_advisory_xact_lock(hashtext('campfire.dr_freeze'))
     OR EXISTS (SELECT 1 FROM dr_releases r WHERE r.state = 'freezing'
                 AND r.freeze_started_at > now() - interval '1 hour') THEN
    RAISE EXCEPTION 'deploy_scope_busy: a data-release freeze is running (%); retry when `campfire dr status` shows it frozen',
      COALESCE((SELECT string_agg(r.tag, ', ') FROM dr_releases r WHERE r.state = 'freezing'
                 AND r.freeze_started_at > now() - interval '1 hour'), 'a freeze holds the lock')
      USING ERRCODE = 'CF409',
            HINT = 'A freeze takes a few minutes on production; --steal-lease does not apply.';
  END IF;

  INSERT INTO deploy_scope_state (scope_type, scope_key)
  VALUES (p_scope_type, p_scope_key)
  ON CONFLICT (scope_type, scope_key) DO NOTHING;

  -- Row lock: two deploys starting at the same instant serialize here, so the
  -- second one sees the first one's lease and is refused.
  SELECT * INTO v_row FROM deploy_scope_state
  WHERE scope_type = p_scope_type AND scope_key = p_scope_key
  FOR UPDATE;

  v_live := v_row.in_progress_since IS NOT NULL
            AND COALESCE(v_row.heartbeat_at, v_row.in_progress_since) > now() - deploy_lease_ttl();

  IF v_row.in_progress_since IS NOT NULL THEN
    v_previous := json_build_object(
      'in_progress_by', v_row.in_progress_by,
      'in_progress_host', v_row.in_progress_host,
      'in_progress_since', v_row.in_progress_since,
      'heartbeat_at', v_row.heartbeat_at,
      'live', v_live);
  END IF;

  IF v_live AND NOT p_steal THEN
    RAISE EXCEPTION 'deploy_scope_busy: % % is being deployed by % from % since % (last heartbeat %)',
      p_scope_type, p_scope_key,
      COALESCE(v_row.in_progress_by::text, 'service-role'),
      COALESCE(v_row.in_progress_host, 'unknown host'),
      to_char(v_row.in_progress_since AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS"Z"'),
      to_char(COALESCE(v_row.heartbeat_at, v_row.in_progress_since) AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS"Z"')
      USING ERRCODE = 'CF409',
            DETAIL = v_previous::text,
            HINT = 'Wait for that deploy to finish, or re-run with --steal-lease if you are certain it is dead.';
  END IF;

  -- The holder identity the heartbeat / release RPCs match against: the
  -- explicit actor, else the calling user (NULL under service_role). The
  -- version bump is the holder's token (see the block comment above).
  UPDATE deploy_scope_state
  SET version = version + 1,
      in_progress_since = now(),
      in_progress_by = COALESCE(p_actor, auth.uid()),
      in_progress_host = p_host,
      heartbeat_at = now(),
      updated_at = now()
  WHERE scope_type = p_scope_type AND scope_key = p_scope_key
  RETURNING version INTO v_version;

  RETURN json_build_object(
    'version', v_version,
    'took_over_stale', (v_row.in_progress_since IS NOT NULL AND NOT v_live),
    'stolen', (v_live AND p_steal),
    'previous', v_previous);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."begin_deploy_scope"(text, text, uuid, text, boolean, integer) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.catalog_model_version()
  RETURNS TABLE (
    major integer,
    minor integer
  )
  LANGUAGE sql
  IMMUTABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$ SELECT 0, 0 $function$;

REVOKE ALL ON FUNCTION "public"."catalog_model_version"() FROM PUBLIC, "anon";

COMMENT ON FUNCTION "public"."catalog_model_version"() IS 'Version of the live catalog tables as (major, minor). A new major is a breaking change (rename, removal, changed meaning); a minor adds columns or tables. Major 0 is the tables before the primary data model.';

GRANT EXECUTE ON FUNCTION "public"."begin_deploy_scope"(text, text, uuid, text, boolean, integer) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."begin_deploy_scope"(text, text, uuid, text, boolean, integer) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."begin_deploy_scope"(text, text, uuid, text, boolean, integer) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."begin_deploy_scope"(text, text, uuid, text, boolean, integer) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."catalog_model_version"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."catalog_model_version"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."catalog_model_version"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."catalog_model_version"() TO "service_role";

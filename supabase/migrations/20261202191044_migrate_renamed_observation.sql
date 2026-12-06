SET lock_timeout = '5s';
SET statement_timeout = '60s';

SET local check_function_bodies = off;

CREATE OR REPLACE FUNCTION public.migrate_renamed_observation (
  p_old   text,
  p_new   text,
  p_apply boolean DEFAULT false,
  p_force boolean DEFAULT false
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  SET statement_timeout TO '300s'
  AS $function$
DECLARE
  v_old        observations%ROWTYPE;
  v_new        observations%ROWTYPE;
  v_blockers   text[] := '{}';
  v_report     jsonb;
  v_n          integer;
  v_applied    jsonb := '{}'::jsonb;
  v_reviewed   integer[];
BEGIN
  -- Admins (or the service role, which has no auth.uid()) only.
  IF auth.uid() IS NOT NULL AND NOT public.is_admin() THEN
    RAISE EXCEPTION 'migrate_renamed_observation: admin only' USING ERRCODE = '42501';
  END IF;
  IF p_old = p_new THEN
    RAISE EXCEPTION 'migrate_renamed_observation: old and new names are the same';
  END IF;

  SELECT * INTO v_old FROM observations WHERE name = p_old;
  SELECT * INTO v_new FROM observations WHERE name = p_new;
  IF v_old.name IS NULL THEN v_blockers := v_blockers || format('observation %s not found', p_old); END IF;
  IF v_new.name IS NULL THEN v_blockers := v_blockers || format('observation %s not found', p_new); END IF;
  IF v_old.name IS NOT NULL AND v_new.name IS NOT NULL AND v_old.field IS DISTINCT FROM v_new.field THEN
    v_blockers := v_blockers || format('fields differ: %s is in %s, %s in %s',
                                       p_old, v_old.field, p_new, v_new.field);
  END IF;

  -- Serialize against itself and against deploys touching these targets.
  PERFORM 1 FROM targets WHERE observation IN (p_old, p_new) FOR UPDATE;
  -- DQ edits lock only the spectrum row, so lock the spectra too: the
  -- dq_flags snapshot in _rm_spair must stay current until the copy below.
  PERFORM 1 FROM spectra s JOIN targets t ON t.target_id = s.target_id
  WHERE t.observation IN (p_old, p_new) FOR UPDATE OF s;

  DROP TABLE IF EXISTS _rm_old, _rm_new, _rm_tpair, _rm_spair, _rm_risk;
  CREATE TEMP TABLE _rm_old ON COMMIT DROP AS
    SELECT t.id, t.target_id, t.object_id,
           CASE WHEN left(t.target_id, length(p_old) + 1) = p_old || '_'
                THEN substr(t.target_id, length(p_old) + 2) END AS source_key
    FROM targets t WHERE t.observation = p_old;
  CREATE TEMP TABLE _rm_new ON COMMIT DROP AS
    SELECT t.id, t.target_id, t.object_id,
           CASE WHEN left(t.target_id, length(p_new) + 1) = p_new || '_'
                THEN substr(t.target_id, length(p_new) + 2) END AS source_key
    FROM targets t WHERE t.observation = p_new;
  CREATE TEMP TABLE _rm_tpair ON COMMIT DROP AS
    SELECT o.id AS old_id, o.target_id AS old_tid, o.object_id AS old_obj,
           n.id AS new_id, n.target_id AS new_tid, n.object_id AS new_obj
    FROM _rm_old o JOIN _rm_new n ON n.source_key = o.source_key
    WHERE o.source_key IS NOT NULL;
  CREATE TEMP TABLE _rm_spair ON COMMIT DROP AS
    SELECT so.id AS old_sid, sn.id AS new_sid,
           so.dq_flags AS old_dq, sn.dq_flags AS new_dq
    FROM _rm_tpair p
    JOIN spectra so ON so.target_id = p.old_tid
    JOIN spectra sn ON sn.target_id = p.new_tid
                   AND sn.grating = so.grating AND sn.filter = so.filter;

  IF NOT EXISTS (SELECT 1 FROM _rm_old) THEN
    v_blockers := v_blockers || format('%s has no targets', p_old);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM _rm_new) THEN
    v_blockers := v_blockers || format('%s has no targets (deploy it first)', p_new);
  END IF;
  SELECT count(*) INTO v_n FROM _rm_old WHERE source_key IS NULL;
  IF v_n > 0 THEN
    v_blockers := v_blockers || format('%s old target(s) lack the "%s_" prefix', v_n, p_old);
  END IF;

  -- Objects that lose every member when the old observation is removed and
  -- that carry user state.
  CREATE TEMP TABLE _rm_risk ON COMMIT DROP AS
    SELECT ob.id, ob.object_id
    FROM objects ob
    WHERE ob.id IN (SELECT object_id FROM _rm_old WHERE object_id IS NOT NULL)
      AND NOT EXISTS (SELECT 1 FROM targets t
                      WHERE t.object_id = ob.id AND t.observation <> p_old)
      AND (ob.last_inspected_at IS NOT NULL
           OR COALESCE(ob.redshift_quality, 0) > 0
           OR ob.redshift_inspected IS NOT NULL
           OR EXISTS (SELECT 1 FROM comments c
                      WHERE NOT COALESCE(c.is_deleted, false)
                        AND (c.object_id = ob.id
                             OR c.target_id IN (SELECT o.id FROM _rm_old o
                                                WHERE o.object_id = ob.id)))
           OR EXISTS (SELECT 1 FROM object_list_members m WHERE m.object_id = ob.id));
  SELECT count(*) INTO v_n FROM _rm_risk;
  IF v_n > 0 THEN
    v_blockers := v_blockers || format(
      '%s object(s) with inspection, comments or list membership would be orphaned '
      'by removing %s (no %s target joined them)', v_n, p_old, p_new);
  END IF;

  v_report := jsonb_build_object(
    'old', p_old, 'new', p_new,
    'field', v_old.field,
    'old_program', v_old.program_slug, 'new_program', v_new.program_slug,
    'targets', jsonb_build_object(
      'old', (SELECT count(*) FROM _rm_old),
      'new', (SELECT count(*) FROM _rm_new),
      'paired', (SELECT count(*) FROM _rm_tpair),
      'old_only', (SELECT count(*) FROM _rm_old o
                   WHERE NOT EXISTS (SELECT 1 FROM _rm_tpair p WHERE p.old_id = o.id)),
      'new_only', (SELECT count(*) FROM _rm_new n
                   WHERE NOT EXISTS (SELECT 1 FROM _rm_tpair p WHERE p.new_id = n.id)),
      'object_mismatch', (SELECT count(*) FROM _rm_tpair
                          WHERE old_obj IS DISTINCT FROM new_obj)),
    'spectra', jsonb_build_object(
      'paired', (SELECT count(*) FROM _rm_spair),
      'dq_copy', (SELECT count(*) FROM _rm_spair WHERE old_dq <> 0 AND new_dq = 0),
      'dq_conflict', (SELECT count(*) FROM _rm_spair
                      WHERE old_dq <> 0 AND new_dq <> 0 AND old_dq <> new_dq)),
    'comments', jsonb_build_object(
      'to_new_target', (SELECT count(*) FROM comments c JOIN _rm_tpair p ON p.old_id = c.target_id),
      'to_object', (SELECT count(*) FROM comments c JOIN _rm_old o ON o.id = c.target_id
                    WHERE o.object_id IS NOT NULL
                      AND NOT EXISTS (SELECT 1 FROM _rm_tpair p WHERE p.old_id = o.id)),
      'stranded', (SELECT count(*) FROM comments c JOIN _rm_old o ON o.id = c.target_id
                   WHERE o.object_id IS NULL
                     AND NOT EXISTS (SELECT 1 FROM _rm_tpair p WHERE p.old_id = o.id))),
    'audit', jsonb_build_object(
      'targets', (SELECT count(*) FROM flag_audit_log a JOIN _rm_tpair p ON p.old_id = a.target_id),
      'spectra', (SELECT count(*) FROM flag_audit_log a JOIN _rm_spair p ON p.old_sid = a.spectrum_id)),
    'reviewed_objects', (SELECT count(*) FROM objects ob
                         WHERE ob.reviewed_spectrum_ids && ARRAY(SELECT old_sid FROM _rm_spair)),
    'grants', CASE WHEN v_old.program_slug IS DISTINCT FROM v_new.program_slug THEN
                (SELECT count(*) FROM user_program_access g
                 WHERE g.program_slug = v_old.program_slug
                   AND NOT EXISTS (SELECT 1 FROM user_program_access h
                                   WHERE h.user_id = g.user_id AND h.program_slug = v_new.program_slug))
              ELSE 0 END,
    'programs_public', jsonb_build_object(
      'old', (SELECT is_public FROM programs WHERE slug = v_old.program_slug),
      'new', (SELECT is_public FROM programs WHERE slug = v_new.program_slug)),
    'share_links', (SELECT count(*) FROM share_links WHERE observation = p_old),
    'at_risk_objects', COALESCE((SELECT jsonb_agg(object_id ORDER BY object_id)
                                 FROM (SELECT object_id FROM _rm_risk LIMIT 50) r), '[]'::jsonb),
    'blockers', to_jsonb(v_blockers)
  );

  IF NOT p_apply THEN
    RETURN v_report || jsonb_build_object('applied', false);
  END IF;
  IF cardinality(v_blockers) > 0 AND NOT p_force THEN
    RAISE EXCEPTION 'migrate_renamed_observation refused: %', array_to_string(v_blockers, '; ')
      USING ERRCODE = 'P0001';
  END IF;

  -- Grants first, so the new program is readable to the same people.
  IF v_old.program_slug IS DISTINCT FROM v_new.program_slug THEN
    INSERT INTO user_program_access (user_id, program_slug, granted_by, granted_at)
    SELECT g.user_id, v_new.program_slug, g.granted_by, now()
    FROM user_program_access g WHERE g.program_slug = v_old.program_slug
    ON CONFLICT (user_id, program_slug) DO NOTHING;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_applied := v_applied || jsonb_build_object('grants', v_n);
  END IF;

  UPDATE share_links SET observation = p_new WHERE observation = p_old;
  GET DIAGNOSTICS v_n = ROW_COUNT;
  v_applied := v_applied || jsonb_build_object('share_links', v_n);

  UPDATE comments c SET target_id = p.new_id
  FROM _rm_tpair p WHERE c.target_id = p.old_id;
  GET DIAGNOSTICS v_n = ROW_COUNT;
  v_applied := v_applied || jsonb_build_object('comments_to_new_target', v_n);

  UPDATE comments c SET target_id = NULL, object_id = o.object_id
  FROM _rm_old o
  WHERE c.target_id = o.id AND o.object_id IS NOT NULL
    AND NOT EXISTS (SELECT 1 FROM _rm_tpair p WHERE p.old_id = o.id);
  GET DIAGNOSTICS v_n = ROW_COUNT;
  v_applied := v_applied || jsonb_build_object('comments_to_object', v_n);

  UPDATE flag_audit_log a SET target_id = p.new_id
  FROM _rm_tpair p WHERE a.target_id = p.old_id;
  UPDATE flag_audit_log a SET spectrum_id = p.new_sid
  FROM _rm_spair p WHERE a.spectrum_id = p.old_sid;

  UPDATE spectra s SET dq_flags = p.old_dq
  FROM _rm_spair p
  WHERE s.id = p.new_sid AND p.old_dq <> 0 AND p.new_dq = 0 AND s.dq_flags = 0;
  GET DIAGNOSTICS v_n = ROW_COUNT;
  v_applied := v_applied || jsonb_build_object('dq_copied', v_n);

  -- Swap old paired spectrum ids for their new counterparts in every reviewed
  -- set, then recompute the badge for those objects.
  WITH touched AS (
    SELECT ob.id,
           ARRAY(SELECT DISTINCT x FROM (
                   SELECT COALESCE(sp.new_sid, r) AS x
                   FROM unnest(ob.reviewed_spectrum_ids) AS r
                   LEFT JOIN _rm_spair sp ON sp.old_sid = r) y
                 ORDER BY x) AS ids
    FROM objects ob
    WHERE ob.reviewed_spectrum_ids && ARRAY(SELECT old_sid FROM _rm_spair)
  ), upd AS (
    UPDATE objects ob SET reviewed_spectrum_ids = t.ids
    FROM touched t WHERE ob.id = t.id
    RETURNING ob.id
  )
  SELECT COALESCE(array_agg(id), '{}') INTO v_reviewed FROM upd;
  PERFORM public.recompute_needs_review(v_reviewed);
  v_applied := v_applied || jsonb_build_object('reviewed_objects', cardinality(v_reviewed));

  RETURN v_report || jsonb_build_object('applied', true, 'written', v_applied);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."migrate_renamed_observation"(text, text, boolean, boolean) FROM PUBLIC, "anon";

GRANT EXECUTE ON FUNCTION "public"."migrate_renamed_observation"(text, text, boolean, boolean) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."migrate_renamed_observation"(text, text, boolean, boolean) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."migrate_renamed_observation"(text, text, boolean, boolean) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."migrate_renamed_observation"(text, text, boolean, boolean) TO "service_role";

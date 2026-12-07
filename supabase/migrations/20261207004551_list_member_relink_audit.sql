SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- A portal re-link of a coordinate-only list member (object_id NULL -> an
-- object) is an UPDATE, so the INSERT / DELETE audit triggers missed it: no
-- list_audit_log row, no objects.updated_at bump, and no mirror learned of the
-- membership. track_list_member_relink audits a session's re-link as the 'add'
-- it is. relink_list_members_for_field (the objects rebuild, run in the
-- deploying admin's session) marks its bulk re-link with campfire.system_relink
-- so it is not logged as that admin's.

SET local check_function_bodies = off;

CREATE OR REPLACE FUNCTION public.log_list_member_relink()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
DECLARE
    v_user_id uuid := auth.uid();
BEGIN
    IF v_user_id IS NULL
       OR current_setting('campfire.system_relink', true) = 'on' THEN
        RETURN NULL;
    END IF;

    INSERT INTO list_audit_log (list_id, object_id, user_id, action, ra, dec)
    VALUES (NEW.list_id, NEW.object_id, v_user_id, 'add', NEW.ra, NEW.dec);

    UPDATE objects SET updated_at = NOW() WHERE id = NEW.object_id;

    RETURN NULL;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."log_list_member_relink"() FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.relink_list_members_for_field (
  p_field text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  AS $function$
DECLARE
  n_relinked INTEGER := 0;
  n_orphaned INTEGER := 0;
  v_orphaned_details JSONB := '[]'::JSONB;
  v_field_ra_min DOUBLE PRECISION;
  v_field_ra_max DOUBLE PRECISION;
  v_field_dec_min DOUBLE PRECISION;
  v_field_dec_max DOUBLE PRECISION;
  v_tolerance_deg DOUBLE PRECISION := 0.3 / 3600.0;  -- 0.3 arcsec in degrees
BEGIN
  -- Get bounding box of objects in this field (with padding)
  SELECT MIN(o.ra) - v_tolerance_deg, MAX(o.ra) + v_tolerance_deg,
         MIN(o.dec) - v_tolerance_deg, MAX(o.dec) + v_tolerance_deg
  INTO v_field_ra_min, v_field_ra_max, v_field_dec_min, v_field_dec_max
  FROM objects o WHERE o.field = p_field;

  IF v_field_ra_min IS NULL THEN
    -- No objects in field, nothing to re-link
    RETURN jsonb_build_object('relinked', 0, 'orphaned', 0, 'orphaned_details', '[]'::jsonb);
  END IF;

  PERFORM set_config('campfire.system_relink', 'on', true);

  -- Re-link: for each unlinked member whose coords fall in this field,
  -- find the nearest object within 0.3 arcsec tolerance.
  WITH candidates AS (
    SELECT olm.id AS member_id,
           olm.ra AS member_ra,
           olm.dec AS member_dec,
           olm.list_id,
           o.id AS obj_id,
           -- Angular distance approximation (sufficient for sub-arcsec)
           SQRT(
             POWER((olm.ra - o.ra) * COS(RADIANS(olm.dec)), 2) +
             POWER(olm.dec - o.dec, 2)
           ) AS dist_deg,
           ROW_NUMBER() OVER (
             PARTITION BY olm.id
             ORDER BY SQRT(
               POWER((olm.ra - o.ra) * COS(RADIANS(olm.dec)), 2) +
               POWER(olm.dec - o.dec, 2)
             ) ASC
           ) AS rn
    FROM object_list_members olm
    CROSS JOIN LATERAL (
      SELECT o.id, o.ra, o.dec
      FROM objects o
      WHERE o.field = p_field
        AND o.ra BETWEEN olm.ra - v_tolerance_deg AND olm.ra + v_tolerance_deg
        AND o.dec BETWEEN olm.dec - v_tolerance_deg AND olm.dec + v_tolerance_deg
    ) o
    WHERE olm.object_id IS NULL
      AND olm.ra BETWEEN v_field_ra_min AND v_field_ra_max
      AND olm.dec BETWEEN v_field_dec_min AND v_field_dec_max
  ),
  best_match AS (
    SELECT member_id, obj_id, dist_deg
    FROM candidates
    WHERE rn = 1 AND dist_deg <= v_tolerance_deg
  ),
  updated AS (
    UPDATE object_list_members olm
    SET object_id = bm.obj_id
    FROM best_match bm
    WHERE olm.id = bm.member_id
    RETURNING olm.id
  )
  SELECT COUNT(*) INTO n_relinked FROM updated;

  PERFORM set_config('campfire.system_relink', '', true);

  -- Count orphaned members (still NULL after re-link, coords in field bbox)
  SELECT COUNT(*),
         COALESCE(jsonb_agg(jsonb_build_object(
           'list_slug', ol.slug,
           'list_name', ol.name,
           'ra', olm.ra,
           'dec', olm.dec
         )), '[]'::jsonb)
  INTO n_orphaned, v_orphaned_details
  FROM object_list_members olm
  JOIN object_lists ol ON ol.id = olm.list_id
  WHERE olm.object_id IS NULL
    AND olm.ra BETWEEN v_field_ra_min AND v_field_ra_max
    AND olm.dec BETWEEN v_field_dec_min AND v_field_dec_max;

  RETURN jsonb_build_object(
    'relinked', n_relinked,
    'orphaned', n_orphaned,
    'orphaned_details', v_orphaned_details
  );
END;
$function$;

CREATE TRIGGER track_list_member_relink
  AFTER UPDATE OF object_id ON public.object_list_members
  FOR EACH ROW
  WHEN (((old.object_id IS NULL) AND (new.object_id IS NOT NULL)))
  EXECUTE FUNCTION public.log_list_member_relink();

GRANT EXECUTE ON FUNCTION "public"."log_list_member_relink"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."log_list_member_relink"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."log_list_member_relink"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."log_list_member_relink"() TO "service_role";

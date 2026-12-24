SET lock_timeout = '5s';
SET statement_timeout = '60s';

SET local check_function_bodies = off;

DROP POLICY "update_spectra_dq_by_access" ON "public"."spectra";

DROP TRIGGER "bump_spectra_updated_at_trigger" ON "public"."spectra";

DROP TRIGGER "enforce_spectra_dq_user_update_scope_trigger" ON "public"."spectra";

DROP TRIGGER "track_spectrum_dq_changes" ON "public"."spectra";

DROP INDEX "public"."idx_dr_spectra_tag_dq_flags";

DROP INDEX "public"."idx_spectra_dq_flags";

DROP VIEW "catalog"."model_columns";

DROP VIEW "catalog"."model_version";

DROP VIEW "catalog"."spectra";

DROP VIEW "public"."spectrum_flag_summary";

DROP FUNCTION "public"."enforce_spectra_dq_user_update_scope"();

DROP FUNCTION
  "public"."get_csv_export_spectra"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
  precision,
  double precision,
  integer,
  integer,
  integer,
  integer[],
  text,
  text,
  boolean,
  boolean,
  boolean,
  text,
  text,
  uuid,
  double precision,
  double precision,
  double precision,
  boolean,
  text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], integer, integer);

DROP FUNCTION
  "public"."get_filtered_spectra_paginated"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
  precision,
  double precision,
  integer,
  integer,
  integer,
  integer[],
  text,
  text,
  boolean,
  boolean,
  boolean,
  text,
  text,
  uuid,
  double precision,
  double precision,
  double precision,
  text,
  text,
  integer,
  integer,
  boolean,
  boolean,
  text,
  double precision,
  double precision,
  boolean, text, double precision, double precision, double precision, double precision, boolean, text, double precision, text[], integer[], jsonb, jsonb, boolean);

DROP FUNCTION "public"."log_spectrum_dq_changes"();

ALTER TABLE "public"."dr_spectra"
  ADD COLUMN "do_not_use" boolean NOT NULL DEFAULT false;

ALTER TABLE "public"."dr_spectra"
  ADD COLUMN "do_not_use_note" text;

ALTER TABLE "public"."dr_spectra"
  ADD COLUMN "do_not_use_by" text;

ALTER TABLE "public"."dr_spectra"
  ADD COLUMN "do_not_use_at" timestamp WITH time zone;

ALTER TABLE "public"."dr_spectra"
  ADD COLUMN "do_not_use_hash" text;

ALTER TABLE "public"."dr_spectra"
  ADD COLUMN "wave_min" double precision;

ALTER TABLE "public"."dr_spectra"
  ADD COLUMN "wave_max" double precision;

ALTER TABLE "public"."dr_spectra"
  ADD COLUMN "gap_min" double precision;

ALTER TABLE "public"."dr_spectra"
  ADD COLUMN "gap_max" double precision;

ALTER TABLE "public"."dr_spectra"
  ADD COLUMN "extraction" text;

ALTER TABLE "public"."dr_spectra"
  ADD COLUMN "exposures" jsonb;

ALTER TABLE "public"."dr_spectra"
  ADD COLUMN "has_stuck_shutter" boolean;

ALTER TABLE "public"."dr_spectra"
  ADD COLUMN "has_bkg_override" boolean;

ALTER TABLE "public"."spectra"
  ADD COLUMN "do_not_use" boolean NOT NULL DEFAULT false;

ALTER TABLE "public"."spectra"
  ADD COLUMN "do_not_use_note" text;

ALTER TABLE "public"."spectra"
  ADD COLUMN "do_not_use_by" text;

ALTER TABLE "public"."spectra"
  ADD COLUMN "do_not_use_at" timestamp WITH time zone;

ALTER TABLE "public"."spectra"
  ADD COLUMN "do_not_use_hash" text;

ALTER TABLE "public"."spectra"
  ADD COLUMN "wave_min" double precision;

ALTER TABLE "public"."spectra"
  ADD COLUMN "wave_max" double precision;

ALTER TABLE "public"."spectra"
  ADD COLUMN "gap_min" double precision;

ALTER TABLE "public"."spectra"
  ADD COLUMN "gap_max" double precision;

ALTER TABLE "public"."spectra"
  ADD COLUMN "extraction" text;

ALTER TABLE "public"."spectra"
  ADD COLUMN "exposures" jsonb;

ALTER TABLE "public"."spectra"
  ADD COLUMN "has_stuck_shutter" boolean;

ALTER TABLE "public"."spectra"
  ADD COLUMN "has_bkg_override" boolean;

CREATE OR REPLACE FUNCTION public.catalog_model_version()
  RETURNS TABLE (
    major integer,
    minor integer
  )
  LANGUAGE sql
  IMMUTABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$ SELECT 3, 0 $function$;

CREATE OR REPLACE FUNCTION public.catalog_query_spectra (
  p_tree                 jsonb,
  p_program_slugs        text[],
  p_include_unpublished  boolean          DEFAULT false,
  p_search               text             DEFAULT NULL::text,
  p_sort_column          text             DEFAULT 'target_name'::text,
  p_sort_direction       text             DEFAULT 'asc'::text,
  p_page                 integer          DEFAULT 1,
  p_page_size            integer          DEFAULT 50,
  p_include_thumbnails   boolean          DEFAULT false,
  p_include_count        boolean          DEFAULT true,
  p_after_sort_text      text             DEFAULT NULL::text,
  p_after_sort_num       double precision DEFAULT NULL::double precision,
  p_after_tiebreak       text[]           DEFAULT NULL::text[],
  p_line                 text             DEFAULT NULL::text,
  p_line_snr_min         double precision DEFAULT NULL::double precision,
  p_line_snr_max         double precision DEFAULT NULL::double precision,
  p_line_include_stale   boolean          DEFAULT false,
  p_band                 text             DEFAULT NULL::text,
  p_band_mag_min         double precision DEFAULT NULL::double precision,
  p_band_mag_max         double precision DEFAULT NULL::double precision,
  p_band_snr_min         double precision DEFAULT NULL::double precision,
  p_band_snr_max         double precision DEFAULT NULL::double precision,
  p_line_columns         jsonb            DEFAULT NULL::jsonb,
  p_band_columns         jsonb            DEFAULT NULL::jsonb,
  p_viewer_id            uuid             DEFAULT NULL::uuid,
  p_coord_ra             double precision DEFAULT NULL::double precision,
  p_coord_dec            double precision DEFAULT NULL::double precision,
  p_comment_search       text             DEFAULT NULL::text,
  p_comment_search_scope text             DEFAULT NULL::text,
  p_comment_user_id      uuid             DEFAULT NULL::uuid
)
  RETURNS TABLE (
    targets        jsonb,
    total_count    bigint,
    page           integer,
    page_size      integer,
    has_more       boolean,
    next_sort_text text,
    next_sort_num  double precision,
    next_tiebreak  text[]
  )
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public'
  SET plan_cache_mode TO 'force_custom_plan'
  SET jit TO 'off'
  AS $function$
-- Page first. One query over the tree's selection carries only the columns
-- the order needs, gives the count and the page's ids (keyset or offset, in
-- get_filtered_spectra_paginated's exact order), and the page's rows are
-- then filled by key lookups. The selection runs with the tree compiled into
-- its WHERE (catalog_tree_sql), so the planner reads it like a plain filter:
-- handing get_filtered_spectra_paginated the tree's ids instead made it
-- merge-join full scans of every target and object onto them (2x to 4x the
-- plain filter's time on a field). A sort on a line or band column
-- (line_snr, band_*, 'line_snr:<line>', ...) needs the measurement of every
-- selected row, so it keeps that path. The row shape, the sort resolution
-- and the cursor are get_filtered_spectra_paginated's (check_catalog_query
-- section 6 compares the pages).
DECLARE
  v_ids integer[];
  v_pred text;
  v_from text;
  v_sort text;
  v_dir text;
  v_coord boolean := p_coord_ra IS NOT NULL AND p_coord_dec IS NOT NULL;
  v_comment boolean := p_comment_search IS NOT NULL AND p_comment_search <> '' AND p_comment_search_scope IN ('just_me', 'everyone');
  v_sort_is_text boolean;
  v_keyset boolean := p_after_tiebreak IS NOT NULL AND array_length(p_after_tiebreak, 1) = 3;
  v_key text;
  v_page integer := COALESCE(p_page, 1);
  v_size integer := COALESCE(p_page_size, 50);
  v_offset integer;
  v_count bigint;
  v_page_ids integer[];
  v_keys_text text[];
  v_keys_num double precision[];
  v_targets jsonb;
  v_tiebreak text[];
BEGIN
  IF p_sort_column = 'distance' AND NOT v_coord THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: sorting by distance needs p_coord_ra / p_coord_dec (the reference position)';
  END IF;

  -- get_filtered_spectra_paginated's sort resolution (with its radius 180
  -- the reference position is an active coordinate search there)
  v_dir := CASE WHEN p_sort_direction IN ('asc', 'desc') THEN p_sort_direction ELSE 'asc' END;
  v_sort := p_sort_column;
  IF NOT (v_sort IN ('target_name', 'spectrum_name', 'field', 'observation', 'program_slug', 'ra', 'dec', 'redshift',
                     'redshift_quality', 'redshift_auto', 'signal_to_noise', 'exposure_time', 'grating')
          OR (v_sort = 'distance' AND v_coord)
          OR (v_sort = 'line_snr' AND p_line IS NOT NULL)
          OR (v_sort IN ('band_mag', 'band_snr') AND p_band IS NOT NULL)
          OR public.measurement_sort_key(v_sort, p_line_columns, p_band_columns) IS NOT NULL) THEN
    v_sort := 'spectrum_name';
  END IF;
  IF v_coord AND v_sort IN ('target_name', 'spectrum_name') AND v_dir = 'asc' THEN
    v_sort := 'distance';
  END IF;

  IF v_sort IN ('line_snr', 'band_mag', 'band_snr') OR v_sort LIKE '%:%' THEN
    -- a measurement sort: the tree's ids through the list RPC
    v_ids := public.catalog_match_ids('spectra', p_tree, p_program_slugs, p_include_unpublished, p_viewer_id);
    IF cardinality(v_ids) = 0 THEN
      RETURN QUERY SELECT '[]'::jsonb, 0::BIGINT, p_page, p_page_size, false, NULL::TEXT, NULL::DOUBLE PRECISION, NULL::TEXT[];
      RETURN;
    END IF;
    RETURN QUERY SELECT * FROM public.get_filtered_spectra_paginated(
      p_program_slugs := p_program_slugs,
      p_search := p_search,
      p_comment_search := p_comment_search,
      p_comment_search_scope := p_comment_search_scope,
      p_comment_user_id := p_comment_user_id,
      p_sort_column := p_sort_column,
      p_sort_direction := p_sort_direction,
      p_page := p_page,
      p_page_size := p_page_size,
      p_include_thumbnails := p_include_thumbnails,
      p_include_unpublished := p_include_unpublished,
      p_line := p_line,
      p_line_snr_min := p_line_snr_min,
      p_line_snr_max := p_line_snr_max,
      p_line_include_stale := p_line_include_stale,
      p_band := p_band,
      p_band_mag_min := p_band_mag_min,
      p_band_mag_max := p_band_mag_max,
      p_band_snr_min := p_band_snr_min,
      p_band_snr_max := p_band_snr_max,
      p_line_columns := p_line_columns,
      p_band_columns := p_band_columns,
      p_include_count := p_include_count,
      p_after_sort_text := p_after_sort_text,
      p_after_sort_num := p_after_sort_num,
      p_after_tiebreak := p_after_tiebreak,
      p_coord_ra := p_coord_ra,
      p_coord_dec := p_coord_dec,
      p_radius_degrees := CASE WHEN v_coord THEN 180::double precision END,
      p_spectrum_ids := v_ids,
      p_measurements_display_only := true);
    RETURN;
  END IF;

  v_pred := public.catalog_tree_sql(p_tree, 'spectra', p_program_slugs, p_include_unpublished, p_viewer_id);
  v_from := 'public.spectra';
  v_sort_is_text := v_sort IN ('target_name', 'spectrum_name', 'field', 'observation', 'program_slug', 'grating');
  -- the sort key: a fixed expression per whitelisted column, never caller text
  v_key := CASE v_sort
    WHEN 'target_name' THEN 't.target_name' WHEN 'spectrum_name' THEN 'r.spectrum_name' WHEN 'field' THEN 't.field'
    WHEN 'observation' THEN 't.observation' WHEN 'program_slug' THEN 't.program_slug' WHEN 'grating' THEN 'r.grating'
    WHEN 'ra' THEN 't.ra::double precision' WHEN 'dec' THEN 't."dec"::double precision'
    WHEN 'redshift' THEN 'o.redshift::double precision' WHEN 'redshift_quality' THEN 'o.redshift_quality::double precision'
    WHEN 'redshift_auto' THEN 'r.redshift_auto::double precision' WHEN 'signal_to_noise' THEN 'r.signal_to_noise::double precision'
    WHEN 'exposure_time' THEN 'r.exposure_time::double precision'
    WHEN 'distance' THEN '(2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(t.dec - $7) / 2), 2) + COS(RADIANS($7)) * COS(RADIANS(t.dec)) * POWER(SIN(RADIANS(t.ra - $6) / 2), 2)))))::double precision'
  END;
  v_offset := CASE WHEN v_keyset THEN 0 ELSE (v_page - 1) * v_size END;

  EXECUTE format($q$
    WITH sel AS %s (
      SELECT r.spectrum_id, t.target_name, r.grating, r.spectrum_name,
             %s AS sort_text, %s AS sort_num
      FROM %s r
      JOIN public.targets t ON t.target_name = r.target_name
      LEFT JOIN public.objects o ON o.object_id = t.object_id
      WHERE t.program_slug = ANY($1)
        AND (o.object_id IS NULL OR o.is_active = true)
        AND ($2 OR r.deploy_status = 'published')
        AND ($3 IS NULL OR r.search_text ILIKE '%%' || $3 || '%%')
        AND (NOT $4 OR t.target_id IN (
          SELECT c.target_id FROM public.comments c
          WHERE c.target_id IS NOT NULL AND c.is_deleted = false
            AND c.content ILIKE '%%' || $5 || '%%'
            AND ($8 = 'everyone' OR ($8 = 'just_me' AND c.user_id = $9))))
        AND %s
    ),
    pg AS (
      SELECT s.spectrum_id, s.sort_text, s.sort_num FROM sel s
      WHERE NOT $10 OR %s
      ORDER BY %s s.target_name ASC, s.grating ASC, s.spectrum_name ASC
      LIMIT $14 + 1 OFFSET $15
    )
    SELECT (SELECT array_agg(pg.spectrum_id) FROM pg), (SELECT array_agg(pg.sort_text) FROM pg), (SELECT array_agg(pg.sort_num) FROM pg),
           %s
  $q$,
    CASE WHEN p_include_count THEN 'MATERIALIZED' ELSE 'NOT MATERIALIZED' END,
    CASE WHEN v_sort_is_text THEN v_key ELSE 'NULL::text' END,
    CASE WHEN v_sort_is_text THEN 'NULL::double precision' ELSE v_key END,
    v_from,
    v_pred,
    -- the keyset: strictly after the cursor in (key <dir> NULLS LAST, target_name, grating, spectrum_name)
    CASE WHEN v_sort_is_text THEN
      format('(($11 IS NOT NULL AND (s.sort_text %s $11 OR s.sort_text IS NULL)) OR (s.sort_text IS NOT DISTINCT FROM $11 AND (s.target_name, s.grating, s.spectrum_name) > ($13[1], $13[2], $13[3])))',
             CASE WHEN v_dir = 'asc' THEN '>' ELSE '<' END)
    ELSE
      format('(($12 IS NOT NULL AND (s.sort_num %s $12 OR s.sort_num IS NULL)) OR (s.sort_num IS NOT DISTINCT FROM $12 AND (s.target_name, s.grating, s.spectrum_name) > ($13[1], $13[2], $13[3])))',
             CASE WHEN v_dir = 'asc' THEN '>' ELSE '<' END)
    END,
    format('s.%s %s NULLS LAST,', CASE WHEN v_sort_is_text THEN 'sort_text' ELSE 'sort_num' END, upper(v_dir)),
    CASE WHEN p_include_count THEN '(SELECT count(*) FROM sel)' ELSE '-1::bigint' END)
  INTO v_page_ids, v_keys_text, v_keys_num, v_count
  USING p_program_slugs, COALESCE(p_include_unpublished, false), p_search, v_comment, p_comment_search,
        p_coord_ra, p_coord_dec, p_comment_search_scope, p_comment_user_id,
        v_keyset, p_after_sort_text, p_after_sort_num, p_after_tiebreak, v_size, v_offset;

  -- the page's rows, by key (the row shape of get_filtered_spectra_paginated)
  SELECT
    COALESCE(jsonb_agg(jsonb_build_object(
      'target_id', t.target_id,
      'target_name', t.target_name,
      'parent_object_name', o.object_name,
      'program_slug', t.program_slug,
      'program_name', pr.program_name,
      'field', t.field,
      'observation', t.observation,
      'ra', t.ra,
      'dec', t.dec,
      'redshift', o.redshift,
      'redshift_inspected', o.redshift_inspected,
      'redshift_quality', o.redshift_quality,
      'last_inspected_at', o.last_inspected_at,
      'last_inspected_by', o.last_inspected_by,
      'max_snr', t.max_snr,
      'max_exposure_time', t.max_exposure_time,
      'line_snr', CASE WHEN p_line IS NOT NULL THEN
        (SELECT __l.snr FROM public.lines __l WHERE __l.spectrum_id = s.spectrum_id AND __l.line = p_line) END,
      'band_mag', bv.mag,
      'band_snr', bv.snr,
      'line_columns', CASE WHEN jsonb_typeof(p_line_columns) = 'object' THEN
        (SELECT jsonb_object_agg(__l.line, jsonb_build_object('snr', __l.snr, 'flux', __l.flux))
         FROM jsonb_each(p_line_columns) __spec(line, w)
         JOIN public.lines __l ON __l.spectrum_id = s.spectrum_id AND __l.line = __spec.line
         JOIN public.line_fits __f ON __f.spectrum_id = s.spectrum_id
         WHERE (COALESCE(p_line_include_stale, false) OR NOT __f.stale_redshift)
           AND ((__spec.w ->> 'snr_min') IS NULL OR __l.snr >= (__spec.w ->> 'snr_min')::double precision)
           AND ((__spec.w ->> 'snr_max') IS NULL OR __l.snr <= (__spec.w ->> 'snr_max')::double precision)) END,
      'band_columns', bc.band_columns,
      'created_at', t.created_at,
      'updated_at', t.updated_at,
      'distance', CASE WHEN v_coord THEN
        2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(t.dec - p_coord_dec) / 2), 2) + COS(RADIANS(p_coord_dec)) * COS(RADIANS(t.dec)) * POWER(SIN(RADIANS(t.ra - p_coord_ra) / 2), 2))))
        END,
      'spectra', jsonb_build_array(jsonb_build_object(
        'spectrum_id', s.spectrum_id,
        'spectrum_name', s.spectrum_name,
        'target_name', t.target_name,
        'grating', s.grating,
        'filter', s.filter,
        'fits_path', s.fits_path,
        'signal_to_noise', s.signal_to_noise,
        'exposure_time', s.exposure_time,
        'redshift_auto', s.redshift_auto,
        'do_not_use', s.do_not_use,
        'file_hash', s.file_hash,
        'file_size', s.file_size,
        'thumbnail_svg_fnu', CASE WHEN p_include_thumbnails THEN s.thumbnail_svg_fnu END,
        'thumbnail_svg_flambda', CASE WHEN p_include_thumbnails THEN s.thumbnail_svg_flambda END
      ))
    ) ORDER BY p.ord) FILTER (WHERE p.ord <= v_size), '[]'::jsonb),
    ARRAY[(array_agg(t.target_name) FILTER (WHERE p.ord = v_size))[1],
          (array_agg(s.grating) FILTER (WHERE p.ord = v_size))[1],
          (array_agg(s.spectrum_name) FILTER (WHERE p.ord = v_size))[1]]
  INTO v_targets, v_tiebreak
  FROM unnest(v_page_ids) WITH ORDINALITY AS p(spectrum_id, ord)
  CROSS JOIN LATERAL (SELECT * FROM public.spectra x WHERE x.spectrum_id = p.spectrum_id LIMIT 1) s
  CROSS JOIN LATERAL (SELECT * FROM public.targets x WHERE x.target_name = s.target_name LIMIT 1) t
  LEFT JOIN LATERAL (SELECT * FROM public.objects x WHERE x.object_id = t.object_id LIMIT 1) o ON true
  LEFT JOIN public.programs pr ON pr.program_slug = t.program_slug
  -- the parent object's band values and map (object_band_values /
  -- object_band_columns' windows, on the row's object)
  LEFT JOIN LATERAL (
    SELECT min(b.mag) AS mag, max(b.snr) AS snr
    FROM public.photometry b
    WHERE p_band IS NOT NULL AND b.object_id = t.object_id AND b.band = p_band
    HAVING (p_band_mag_min IS NULL OR min(b.mag) >= p_band_mag_min)
       AND (p_band_mag_max IS NULL OR min(b.mag) <= p_band_mag_max)
       AND (p_band_snr_min IS NULL OR max(b.snr) >= p_band_snr_min)
       AND (p_band_snr_max IS NULL OR max(b.snr) <= p_band_snr_max)
  ) bv ON true
  LEFT JOIN LATERAL (
    SELECT jsonb_object_agg(pb.band, jsonb_build_object('mag', pb.mag, 'snr', pb.snr)) AS band_columns
    FROM (
      SELECT spec.band, min(b.mag) AS mag, max(b.snr) AS snr
      FROM jsonb_each(CASE WHEN jsonb_typeof(p_band_columns) = 'object' THEN p_band_columns ELSE '{}'::jsonb END) spec(band, w)
      JOIN public.photometry b ON b.object_id = t.object_id AND b.band = spec.band
      GROUP BY spec.band, spec.w
      HAVING ((spec.w ->> 'mag_min') IS NULL OR min(b.mag) >= (spec.w ->> 'mag_min')::double precision)
         AND ((spec.w ->> 'mag_max') IS NULL OR min(b.mag) <= (spec.w ->> 'mag_max')::double precision)
         AND ((spec.w ->> 'snr_min') IS NULL OR max(b.snr) >= (spec.w ->> 'snr_min')::double precision)
         AND ((spec.w ->> 'snr_max') IS NULL OR max(b.snr) <= (spec.w ->> 'snr_max')::double precision)
    ) pb
  ) bc ON true;

  RETURN QUERY SELECT
    v_targets,
    v_count,
    v_page,
    v_size,
    COALESCE(cardinality(v_page_ids), 0) > v_size,
    CASE WHEN COALESCE(cardinality(v_page_ids), 0) > v_size THEN v_keys_text[v_size] END,
    CASE WHEN COALESCE(cardinality(v_page_ids), 0) > v_size THEN v_keys_num[v_size] END,
    CASE WHEN COALESCE(cardinality(v_page_ids), 0) > v_size THEN v_tiebreak END;
END;
$function$;

CREATE OR REPLACE FUNCTION public.catalog_query_whitelist()
  RETURNS jsonb
  LANGUAGE sql
  IMMUTABLE
  AS $function$
  SELECT $j${
    "objects": {
      "object_id": "int", "object_name": "text", "field": "text", "ra": "num", "dec": "num",
      "max_snr": "num", "max_exposure_time": "num",
      "photo_z": "num", "photo_z_err_lo": "num", "photo_z_err_hi": "num", "has_photometry": "bool",
      "redshift": "num", "redshift_quality": "int", "redshift_auto": "num", "redshift_inspected": "num",
      "inspected_used_auto": "bool", "needs_review": "bool", "last_inspected_at": "ts",
      "last_data_change_at": "ts", "version": "int", "is_active": "bool",
      "has_published_spectrum": "bool", "is_public": "bool", "created_at": "ts", "updated_at": "ts"
    },
    "targets": {
      "target_id": "int", "target_name": "text", "field": "text", "ra": "num", "dec": "num",
      "program_slug": "text", "observation": "text", "max_snr": "num", "max_exposure_time": "num",
      "has_published_spectrum": "bool", "is_public": "bool", "object_id": "int"
    },
    "spectra": {
      "spectrum_id": "int", "spectrum_name": "text", "target_name": "text", "grating": "text", "filter": "text",
      "signal_to_noise": "num", "exposure_time": "num", "redshift_auto": "num", "chi2_min": "num",
      "confidence": "num", "do_not_use": "bool", "wave_min": "num", "wave_max": "num",
      "gap_min": "num", "gap_max": "num", "extraction": "text", "has_stuck_shutter": "bool",
      "has_bkg_override": "bool", "deploy_status": "text", "program_slug": "text",
      "observation": "text", "date_obs": "text", "cfpipe_version": "text", "cal_version": "text",
      "crds_context": "text", "is_public": "bool", "reduced_at": "ts", "created_at": "ts", "updated_at": "ts"
    },
    "lines": {
      "spectrum_id": "int", "object_id": "int", "line": "text", "component": "text",
      "wave_rest": "num", "wave_obs": "num", "flux": "num", "flux_err": "num", "snr": "num",
      "ew_rest": "num", "ew_rest_err": "num", "cont": "num", "cont_err": "num",
      "dv": "num", "dv_err": "num", "sigma_v": "num", "sigma_v_err": "num", "sigma_lsf_kms": "num",
      "complex": "int", "chi2": "num", "dof": "int", "npix": "int", "flags": "bits",
      "blend_into": "text", "tied_to": "text", "label": "text", "members": "text[]"
    },
    "line_fits": {
      "spectrum_id": "int", "grating": "text", "program_slug": "text",
      "observation": "text", "z_used": "num", "z_source": "text", "z_quality": "int",
      "fit_object_name": "text", "object_version": "int", "z_fit": "num", "z_fit_err": "num",
      "dv": "num", "dv_err": "num", "sigma_v": "num", "sigma_v_err": "num", "kin_source": "text",
      "n_lines": "int", "n_detected": "int", "n_broad": "int", "chi2": "num", "dof": "int",
      "fit_version": "text", "cfpipe_version": "text", "f_lsf": "num", "fitted_at": "ts",
      "stale_redshift": "bool"
    },
    "photometry": {
      "match_id": "int", "object_id": "int", "band": "text", "flux": "num", "flux_err": "num",
      "wav": "num", "wav_min": "num", "wav_max": "num", "snr": "num", "mag": "num"
    },
    "catalog_matches": {
      "match_id": "int", "object_id": "int", "field": "text", "ra": "num", "dec": "num",
      "catalog_name": "text", "catalog_id": "text", "match_distance_arcsec": "num",
      "photo_z": "num", "photo_z_err_lo": "num", "photo_z_err_hi": "num", "has_pz": "bool"
    },
    "object_list_members": {
      "list_id": "int", "object_id": "int", "added_at": "ts"
    }
  }$j$::jsonb;
$function$;

CREATE OR REPLACE FUNCTION public.dr_export_rows (
  p_tag       text,
  p_stream    text,
  p_partition text,
  p_after     text    DEFAULT NULL::text,
  p_limit     integer DEFAULT 2000
)
  RETURNS TABLE (
    next_cursor text,
    row_json    jsonb
  )
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '120s'
  AS $function$
DECLARE
  -- The programs the partition holds: one program, or for the reserved
  -- partition 'public' every program that was public at the freeze. A row
  -- reads as it would for a reader holding exactly those programs, so the
  -- 'public' file is what such a reader's merge of the per-program files gives
  -- (python/dr-format-v1.md).
  v_progs text[] := CASE WHEN p_partition = 'public' THEN dr_public_programs(p_tag) ELSE ARRAY[p_partition] END;
BEGIN
  PERFORM dr_require_admin();
  IF p_limit IS NULL OR p_limit < 1 OR p_limit > 10000 THEN
    RAISE EXCEPTION 'p_limit must be between 1 and 10000';
  END IF;

  IF p_stream = 'objects' THEN
    RETURN QUERY
    SELECT o.object_name,
           jsonb_build_object(
             'object_id', o.object_id, 'object_name', o.object_name, 'field', o.field, 'ra', o.ra, 'dec', o.dec,
             -- program membership scoped to THIS partition: the file is handed
             -- to any holder of p_partition, who must not learn which other
             -- (possibly proprietary) programs share the object (Codex on #600)
             'programs', (SELECT COALESCE(array_agg(hp ORDER BY hp), '{}'::text[]) FROM unnest(o.evidence_programs) hp WHERE hp = ANY (v_progs)),
             'evidence_programs', (SELECT COALESCE(array_agg(hp ORDER BY hp), '{}'::text[]) FROM unnest(o.evidence_programs) hp WHERE hp = ANY (v_progs)),
             -- aggregates scoped to this partition's program (the live scoped
             -- sync shape for a caller holding that one program)
             'observations', COALESCE(agg.observations, '{}'::text[]),
             'gratings', COALESCE(agg.gratings, '{}'::text[]),
             'filters', COALESCE(agg.filters, '{}'::text[]),
             'n_targets', COALESCE(agg.n_targets, 0), 'n_spectra', COALESCE(agg.n_spectra, 0),
             'max_snr', agg.max_snr, 'max_exposure_time', agg.max_exposure_time,
             -- the automatic redshift's source spectrum, only when it is one of
             -- the file's programs
             'redshift_auto_spectrum_id', CASE WHEN EXISTS (
                 SELECT 1 FROM dr_spectra zs
                 JOIN dr_targets zt ON zt.tag = zs.tag AND zt.target_name = zs.target_name
                 WHERE zs.tag = o.tag AND zt.object_id = o.object_id
                   AND zs.spectrum_id = o.redshift_auto_spectrum_id AND zs.program_slug = ANY (v_progs)) THEN o.redshift_auto_spectrum_id END,
             -- The redshift and grade are the collaboration's, as frozen,
             -- whichever spectra they rest on; redshift_source says whether the
             -- file's programs hold the evidence (dr_object_redshift_source).
             'redshift_auto', o.redshift_auto, 'redshift_inspected', o.redshift_inspected,
             'redshift', o.redshift, 'redshift_quality', o.redshift_quality,
             'inspected_used_auto', o.inspected_used_auto,
             'redshift_source', public.dr_object_redshift_source(p_tag, o.object_id, v_progs),
             'last_inspected_at', o.last_inspected_at, 'last_inspected_by', o.last_inspected_by,
             'version', o.version, 'is_active', o.is_active,
             'needs_review', o.needs_review,
             -- only this program's spectra among the signed-off set
             -- (a NULL set is passed through as a JSON null)
             'reviewed_spectrum_ids', CASE
               WHEN o.reviewed_spectrum_ids IS NOT NULL THEN (
                 SELECT COALESCE(jsonb_agg(to_jsonb(v) ORDER BY v::text), '[]'::jsonb)
                 FROM unnest(o.reviewed_spectrum_ids) v
                 WHERE EXISTS (SELECT 1 FROM dr_spectra rs
                               JOIN dr_targets rt ON rt.tag = rs.tag AND rt.target_name = rs.target_name
                               WHERE rs.tag = o.tag AND rt.object_id = o.object_id AND rs.program_slug = ANY (v_progs)
                                 AND rs.spectrum_id = v))
               ELSE NULL::jsonb END)
    FROM dr_objects o
    LEFT JOIN LATERAL (
      SELECT count(*) AS n_spectra, count(DISTINCT s.target_name) AS n_targets,
             array_agg(DISTINCT s.grating ORDER BY s.grating) AS gratings,
             array_agg(DISTINCT s.filter ORDER BY s.filter) FILTER (WHERE s.filter IS NOT NULL) AS filters,
             array_agg(DISTINCT s.observation ORDER BY s.observation) AS observations,
             max(s.signal_to_noise) AS max_snr, max(s.exposure_time) AS max_exposure_time
      FROM dr_spectra s
      JOIN dr_targets t ON t.tag = s.tag AND t.target_name = s.target_name
      WHERE s.tag = o.tag AND t.object_id = o.object_id AND s.program_slug = ANY (v_progs)
    ) agg ON true
    WHERE o.tag = p_tag AND o.evidence_programs && v_progs
      AND (p_after IS NULL OR o.object_name > p_after)
    ORDER BY o.object_name
    LIMIT p_limit;

  ELSIF p_stream = 'spectra' THEN
    RETURN QUERY
    SELECT s.spectrum_name,
           jsonb_build_object(
             'spectrum_id', s.spectrum_id, 'spectrum_name', s.spectrum_name, 'target_name', s.target_name,
             'object_name', o.object_name, 'object_id', o.object_id,
             'grating', s.grating, 'filter', s.filter, 'fits_path', s.fits_path,
             'file_hash', s.file_hash, 'science_hash', s.science_hash, 'file_size', s.file_size,
             'signal_to_noise', s.signal_to_noise, 'exposure_time', s.exposure_time,
             'cfpipe_version', s.cfpipe_version, 'crds_context', s.crds_context,
             'cal_version', s.cal_version, 'date_obs', s.date_obs, 'reduced_at', s.reduced_at,
             'redshift_auto', s.redshift_auto, 'chi2_min', s.chi2_min, 'confidence', s.confidence,
             'do_not_use', s.do_not_use, 'wave_min', s.wave_min, 'wave_max', s.wave_max,
             'gap_min', s.gap_min, 'gap_max', s.gap_max, 'extraction', s.extraction,
             'has_stuck_shutter', s.has_stuck_shutter, 'has_bkg_override', s.has_bkg_override,
             'program_slug', s.program_slug, 'observation', s.observation,
             'mode', s.mode,
             -- the frozen target's field: an objectless spectrum has no object row
             'field', COALESCE(t.field, o.field))
    FROM dr_spectra s
    LEFT JOIN dr_targets t ON t.tag = s.tag AND t.target_name = s.target_name
    LEFT JOIN dr_objects o ON o.tag = s.tag AND o.object_id = t.object_id
    WHERE s.tag = p_tag AND s.program_slug = ANY (v_progs)
      AND (p_after IS NULL OR s.spectrum_name > p_after)
    ORDER BY s.spectrum_name
    LIMIT p_limit;

  ELSIF p_stream = 'line_fits' THEN
    RETURN QUERY
    SELECT f.spectrum_id::text,
           jsonb_build_object(
             'spectrum_id', f.spectrum_id, 'spectrum_name', s.spectrum_name,
             -- target / grating / program / observation of the FROZEN spectrum,
             -- not the fit's denormalized copies (stale after a correction)
             'target_name', s.target_name, 'grating', s.grating,
             'program_slug', s.program_slug, 'observation', s.observation,
             'fit_object_name', f.fit_object_name, 'object_version', f.object_version,
             'z_used', f.z_used, 'z_source', f.z_source, 'z_quality', f.z_quality,
             'z_fit', f.z_fit, 'z_fit_err', f.z_fit_err, 'dv', f.dv, 'dv_err', f.dv_err,
             'sigma_v', f.sigma_v, 'sigma_v_err', f.sigma_v_err, 'kin_source', f.kin_source,
             'n_lines', f.n_lines, 'n_detected', f.n_detected, 'n_broad', f.n_broad,
             'chi2', f.chi2, 'dof', f.dof, 'lines', public.lines_jsonb_of(f.spectrum_id, p_tag), 'fit_version', f.fit_version,
             'cfpipe_version', f.cfpipe_version, 'f_lsf', f.f_lsf,
             'spectrum_hash', f.spectrum_hash, 'spectrum_science_hash', f.spectrum_science_hash,
             'fitted_at', f.fitted_at, 'stale_redshift', f.stale_redshift, 'stale_spectrum', f.stale_spectrum)
    FROM dr_line_fits f
    JOIN dr_spectra s ON s.tag = f.tag AND s.spectrum_id = f.spectrum_id
    WHERE f.tag = p_tag AND s.program_slug = ANY (v_progs)
      AND (p_after IS NULL OR f.spectrum_id > p_after::integer)
    ORDER BY f.spectrum_id
    LIMIT p_limit;

  ELSIF p_stream = 'manifest' THEN
    RETURN QUERY
    SELECT m.storage_key,
           jsonb_build_object(
             'storage_key', m.storage_key, 'component', m.component,
             'program_slug', m.program_slug, 'field', m.field, 'product_type', m.product_type,
             'spectrum_name', m.spectrum_name, 'backend', m.backend, 'bucket', m.bucket,
             'content_hash', m.content_hash, 'science_hash', m.science_hash,
             'size_bytes', m.size_bytes, 'archive_key', m.archive_key,
             'byte_state', m.byte_state, 'stamped_hash', m.stamped_hash,
             'delivered_hash', m.delivered_hash, 'delivered_size_bytes', m.delivered_size_bytes)
           -- a mosaic's file also says which mosaics it is (the release's
           -- mosaics table is built from these). Usually one; an epoch that
           -- is the full mosaic under another name is a second row on the
           -- same file, so this is a list, in a fixed order.
           || COALESCE((SELECT jsonb_build_object('mosaics', jsonb_agg(jsonb_build_object(
                                 'instrument', i.instrument, 'tile', i.tile, 'filter', i.filter,
                                 'pixel_scale', i.pixel_scale, 'extension', i.extension, 'epoch', i.epoch)
                               ORDER BY i.instrument, i.tile, i.filter, i.pixel_scale, i.extension, i.epoch NULLS FIRST))
                        FROM dr_mosaics i WHERE i.tag = m.tag AND i.file_path = m.storage_key
                        HAVING count(*) > 0), '{}'::jsonb)
    FROM dr_manifest m
    WHERE m.tag = p_tag
      -- 'public': the files of the public programs (component files stay their own)
      AND CASE WHEN p_partition = 'public' THEN m.program_slug = ANY (v_progs)
               ELSE COALESCE(m.program_slug, m.component) = p_partition END
      AND (p_after IS NULL OR m.storage_key > p_after)
    ORDER BY m.storage_key
    LIMIT p_limit;

  ELSE
    RAISE EXCEPTION 'unknown export stream % (objects, spectra, line_fits, manifest)', p_stream;
  END IF;
END;
$function$;

CREATE OR REPLACE FUNCTION public.dr_freeze_job (
  p_tag text
)
  RETURNS void
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '900s'
  SET lock_timeout TO '30s'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
  comp record;
  v_t0 timestamptz := clock_timestamp();
  v_n_spectra bigint; v_n_objects bigint; v_n_lines bigint; v_n_manifest bigint;
  v_n_targets bigint; v_n_slines bigint; v_n_nircam bigint; v_n_fields bigint;
  v_n_programs bigint; v_n_observations bigint; v_n_shutters bigint;
  v_mismatch bigint;
  v_xmin bigint;
  v_missing text;
  v_err text;
  v_totals jsonb;
BEGIN
  -- Only the cron runner / seed (postgres) or an admin / service caller.
  IF NOT (session_user = 'postgres' OR current_user = 'postgres'
          OR COALESCE(auth.role(), '') = 'service_role'
          OR (SELECT public.is_admin())) THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  -- The one-shot cron job is a `5 seconds` schedule (dr_enqueue_freeze): drop
  -- it FIRST so whatever this run does, the commit removes the job. A wrong
  -- state is reported and returns (never raised: a raise would roll the
  -- unschedule back and the job would fire again every 5 s).
  PERFORM dr_cron_unschedule(p_tag);
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN
    RAISE NOTICE 'dr_freeze_job: no release %', p_tag;
    RETURN;
  END IF;
  IF r.state <> 'freezing' THEN
    RAISE NOTICE 'dr_freeze_job: release % is in state % (expected freezing); nothing done', p_tag, r.state;
    RETURN;
  END IF;

  -- Interlock with begin_deploy_scope (which takes the same lock and refuses
  -- while a release is `freezing`): held for the whole transaction, so no
  -- deploy begins between here and the commit. A lease taken between the
  -- enqueue and this run (the pg_cron delay) fails the attempt cleanly.
  PERFORM pg_advisory_xact_lock(hashtext('campfire.dr_freeze'));

  -- Two documented behaviours (P6b-1 validation), by design:
  --  (a) a statement_timeout armed by the CALLER before this call (the
  --      authenticated role's 8 s on the inline path) cancels the statement
  --      regardless of this function's own SET; a cancel landing before the
  --      protected block below leaves the row `freezing` (purge / re-enqueue
  --      recovers it). The pg_cron path runs with the function's settings.
  --  (b) a failed re-freeze of an already-frozen, unpublished tag rolls back
  --      its own leading DELETEs with the rest of the block, so the previous
  --      snapshot stays in place under a `failed` row until the next
  --      re-freeze or purge.

  BEGIN
    IF EXISTS (SELECT 1 FROM deploy_scope_state d
                WHERE d.in_progress_since IS NOT NULL
                  AND COALESCE(d.heartbeat_at, d.in_progress_since) >= now() - deploy_lease_ttl()) THEN
      RAISE EXCEPTION 'a deploy started after the freeze was enqueued (live deploy lease); re-run the freeze when it has finished';
    END IF;
    SELECT * INTO comp FROM dr_parse_components(r.components);

    -- A release publishes each object's redshift and grade as they stand, so
    -- an object whose spectra changed after its last inspection is inspected
    -- again first: the freeze refuses while any object with a public spectrum
    -- is badged needs-review. (The release tables carry no such column.)
    IF comp.nirspec THEN
      SELECT count(*) INTO v_mismatch
      FROM objects o
      WHERE o.is_active AND o.needs_review
        AND EXISTS (SELECT 1 FROM targets t JOIN spectra s ON s.target_name = t.target_name
                    WHERE t.object_id = o.object_id AND s.deploy_status = 'published' AND s.is_public);
      IF v_mismatch > 0 THEN
        RAISE EXCEPTION '% object(s) with a public spectrum need review; inspect them and re-run the freeze', v_mismatch;
      END IF;
    END IF;

    -- Partial rows of a previous attempt under this tag. The release page
    -- document's assets (component 'page', written by dr_page_set, P6b-3) are
    -- authored independently of the catalog freeze and survive a re-freeze.
    DELETE FROM dr_manifest         WHERE tag = p_tag AND component <> 'page';
    DELETE FROM dr_lines   WHERE tag = p_tag;
    DELETE FROM dr_line_fits        WHERE tag = p_tag;
    DELETE FROM dr_spectra          WHERE tag = p_tag;
    DELETE FROM dr_targets          WHERE tag = p_tag;
    DELETE FROM dr_objects          WHERE tag = p_tag;
    DELETE FROM dr_mosaics    WHERE tag = p_tag;
    DELETE FROM dr_fields           WHERE tag = p_tag;
    DELETE FROM dr_programs         WHERE tag = p_tag;
    DELETE FROM dr_observations     WHERE tag = p_tag;
    DELETE FROM dr_shutters         WHERE tag = p_tag;
    DELETE FROM dr_filter_options   WHERE tag = p_tag;
    DELETE FROM dr_exports          WHERE tag = p_tag;
    DELETE FROM dr_release_totals   WHERE tag = p_tag;

    -- ONE statement: every sub-statement sees the same snapshot. Every
    -- frozen catalog table is `tag` + the live row verbatim (P6b), copied
    -- column BY NAME (never `x.*`: the physical column order of a live table
    -- is whatever its migrations left, and two same-typed columns swapped
    -- would copy silently); check_dr_parity.sql keeps the three lists -- the
    -- live table, the frozen table and these INSERTs -- in step. A release
    -- carries no photometry: the cross-matches and their bands, and the
    -- objects' photometry columns (photo_z, its errors, has_photometry), are
    -- not frozen (the photometry is not CAMPFIRE's own product).
    WITH
    pub AS MATERIALIZED (
      -- Published spectra (nirspec component) with the active object they
      -- roll up to (NULL while a target has no active object).
      SELECT s.spectrum_id, s.spectrum_name, s.program_slug, s.observation, s.target_name,
             t.field AS target_field, o.object_id AS obj_id, s.file_hash, s.science_hash,
             s.exposure_time, s.redshift_auto
      FROM spectra s
      JOIN targets t ON t.target_name = s.target_name
      LEFT JOIN objects o ON o.object_id = t.object_id AND o.is_active
      WHERE comp.nirspec AND s.deploy_status = 'published'
    ),
    ev AS (
      -- Evidence programs per object: the programs of its published members
      -- (what the exports partition on; the live `programs` array may name a
      -- program whose only member here is a draft).
      SELECT p.obj_id, array_agg(DISTINCT p.program_slug ORDER BY p.program_slug) AS programs
      FROM pub p WHERE p.obj_id IS NOT NULL GROUP BY p.obj_id
    ),
    -- The spectrum an automatic redshift is taken from is the live column
    -- (objects.redshift_auto_spectrum_id, set by compute_object_redshift_auto),
    -- copied like every other. Counted, not corrected: the frozen objects
    -- whose automatic redshift is not the automatic redshift of one of their
    -- own published spectra named by that column (the spectrum is a draft or
    -- revoked, the value is older than the spectrum's, or no spectrum is named).
    mism AS (
      SELECT count(*) AS n
      FROM objects o JOIN ev ON ev.obj_id = o.object_id
      WHERE o.redshift_auto IS NOT NULL
        AND NOT EXISTS (SELECT 1 FROM pub p
                        WHERE p.spectrum_id = o.redshift_auto_spectrum_id AND p.obj_id = o.object_id
                          AND p.redshift_auto = o.redshift_auto)
    ),
    ins_spectra AS (
      INSERT INTO dr_spectra (tag, spectrum_id, grating, fits_path, signal_to_noise, created_at, updated_at, target_name, thumbnail_svg_fnu, thumbnail_svg_flambda, file_hash, science_hash, file_size, exposure_time, crds_context, cal_version, cfpipe_version, date_obs, reduced_at, redshift_auto, chi2_min, confidence, dq_flags, deploy_status, program_slug, observation, spectrum_name, search_text, is_public, filter, mode, do_not_use, do_not_use_note, do_not_use_by, do_not_use_at, do_not_use_hash, wave_min, wave_max, gap_min, gap_max, extraction, exposures, has_stuck_shutter, has_bkg_override)
      SELECT p_tag, s.spectrum_id, s.grating, s.fits_path, s.signal_to_noise, s.created_at, s.updated_at, s.target_name, s.thumbnail_svg_fnu, s.thumbnail_svg_flambda, s.file_hash, s.science_hash, s.file_size, s.exposure_time, s.crds_context, s.cal_version, s.cfpipe_version, s.date_obs, s.reduced_at, s.redshift_auto, s.chi2_min, s.confidence, s.dq_flags, s.deploy_status, s.program_slug, s.observation, s.spectrum_name, s.search_text, s.is_public, s.filter, s.mode, s.do_not_use, s.do_not_use_note, s.do_not_use_by, s.do_not_use_at, s.do_not_use_hash, s.wave_min, s.wave_max, s.gap_min, s.gap_max, s.extraction, s.exposures, s.has_stuck_shutter, s.has_bkg_override
      FROM spectra s JOIN pub p ON p.spectrum_id = s.spectrum_id
      RETURNING 1
    ),
    ins_targets AS (
      INSERT INTO dr_targets (tag, target_id, target_name, field, ra, dec, created_at, updated_at, max_snr, max_exposure_time, program_slug, observation, object_id, has_published_spectrum, is_public)
      SELECT p_tag, t.target_id, t.target_name, t.field, t.ra, t.dec, t.created_at, t.updated_at, t.max_snr, t.max_exposure_time, t.program_slug, t.observation, t.object_id, t.has_published_spectrum, t.is_public
      FROM targets t
      WHERE EXISTS (SELECT 1 FROM pub p WHERE p.target_name = t.target_name)
      RETURNING 1
    ),
    ins_objects AS (
      -- the active objects with a published member; verbatim row (less the
      -- photometry columns) + extras
      INSERT INTO dr_objects (tag, object_id, object_name, field, ra, dec, created_at, n_targets, n_spectra, programs, gratings, observations, max_snr, max_exposure_time, updated_at, redshift_auto, redshift_inspected, redshift_quality, inspected_used_auto, redshift, last_inspected_at, last_inspected_by_uuid, last_inspected_by, last_data_change_at, reviewed_spectrum_ids, needs_review, version, is_active, has_published_spectrum, search_text, is_public, evidence_programs, redshift_auto_spectrum_id)
      SELECT p_tag, o.object_id, o.object_name, o.field, o.ra, o.dec, o.created_at, o.n_targets, o.n_spectra, o.programs, o.gratings, o.observations, o.max_snr, o.max_exposure_time, o.updated_at, o.redshift_auto, o.redshift_inspected, o.redshift_quality, o.inspected_used_auto, o.redshift, o.last_inspected_at, o.last_inspected_by_uuid, o.last_inspected_by, o.last_data_change_at, o.reviewed_spectrum_ids, o.needs_review, o.version, o.is_active, o.has_published_spectrum, o.search_text, o.is_public,
             ev.programs, o.redshift_auto_spectrum_id
      FROM objects o
      JOIN ev ON ev.obj_id = o.object_id
      RETURNING 1
    ),
    ins_lines AS (
      INSERT INTO dr_line_fits (tag, spectrum_id, grating, program_slug, observation, z_used, z_source, z_quality, fit_object_name, object_version, z_fit, z_fit_err, dv, dv_err, sigma_v, sigma_v_err, kin_source, n_lines, n_detected, n_broad, chi2, dof, fit_version, cfpipe_version, f_lsf, spectrum_hash, spectrum_science_hash, fitted_at, created_at, updated_at, stale_redshift, stale_spectrum)
      SELECT p_tag, f.spectrum_id, f.grating, f.program_slug, f.observation, f.z_used, f.z_source, f.z_quality, f.fit_object_name, f.object_version, f.z_fit, f.z_fit_err, f.dv, f.dv_err, f.sigma_v, f.sigma_v_err, f.kin_source, f.n_lines, f.n_detected, f.n_broad, f.chi2, f.dof, f.fit_version, f.cfpipe_version, f.f_lsf, f.spectrum_hash, f.spectrum_science_hash, f.fitted_at, f.created_at, f.updated_at,
             -- stale_redshift is the live, trigger-maintained column since phase 2a
             -- (copied like every other live column); stale_spectrum is still
             -- evaluated in this snapshot
             f.stale_redshift,
             line_fit_stale_spectrum(p.file_hash, p.science_hash, f.spectrum_hash, f.spectrum_science_hash)
      FROM line_fits f
      JOIN pub p ON p.spectrum_id = f.spectrum_id
      LEFT JOIN objects o ON o.object_id = p.obj_id
      RETURNING 1
    ),
    ins_slines AS (
      INSERT INTO dr_lines (tag, spectrum_id, line, component, wave_rest, flux, flux_err, snr, ew_rest, ew_rest_err, flags, blend_into, object_id, label, wave_obs, cont, cont_err, dv, dv_err, sigma_v, sigma_v_err, sigma_lsf_kms, complex, chi2, dof, npix, tied_to, members)
      SELECT p_tag, l.spectrum_id, l.line, l.component, l.wave_rest, l.flux, l.flux_err, l.snr, l.ew_rest, l.ew_rest_err, l.flags, l.blend_into, l.object_id, l.label, l.wave_obs, l.cont, l.cont_err, l.dv, l.dv_err, l.sigma_v, l.sigma_v_err, l.sigma_lsf_kms, l.complex, l.chi2, l.dof, l.npix, l.tied_to, l.members
      FROM lines l JOIN pub p ON p.spectrum_id = l.spectrum_id
      RETURNING 1
    ),
    ins_nircam AS (
      INSERT INTO dr_mosaics (tag, mosaic_id, field, tile, filter, pixel_scale, extension, epoch, file_path, created_at, file_size, deploy_status, deployment_id, instrument)
      SELECT p_tag, ni.mosaic_id, ni.field, ni.tile, ni.filter, ni.pixel_scale, ni.extension, ni.epoch, ni.file_path, ni.created_at, ni.file_size, ni.deploy_status, ni.deployment_id, ni.instrument
      FROM mosaics ni
      -- one instrument's mosaics per component: `nircam/<field>` never takes
      -- the field's HST mosaics, which are `acswfc/<field>` / `wfc3ir/<field>`
      WHERE ni.deploy_status = 'published' AND ni.field = ANY (comp.fields)
        AND (ni.instrument || '/' || ni.field) = ANY (comp.imaging)
      RETURNING 1
    ),
    ins_fields AS (
      -- the NIRCam components and the fields of the frozen targets
      INSERT INTO dr_fields (tag, field, display_name, filters, tiles, fiducial_tiles, epochs, programs, jwst_program_ids, hst_program_ids, roman_program_ids, file_globs, center_ra, center_dec, config, coverage_area_arcmin2, coverage_area_deg2, expmap_pixel_scale_arcsec, instrument_coverage, footprints, regions, latest_deployment_id, created_at, config_hash, config_updated_at, retired_at)
      SELECT p_tag, f.field, f.display_name, f.filters, f.tiles, f.fiducial_tiles, f.epochs, f.programs, f.jwst_program_ids, f.hst_program_ids, f.roman_program_ids, f.file_globs, f.center_ra, f.center_dec, f.config, f.coverage_area_arcmin2, f.coverage_area_deg2, f.expmap_pixel_scale_arcsec, f.instrument_coverage, f.footprints, f.regions, f.latest_deployment_id, f.created_at, f.config_hash, f.config_updated_at, f.retired_at
      FROM fields f
      WHERE f.field = ANY (comp.fields)
         OR EXISTS (SELECT 1 FROM pub p WHERE p.target_field = f.field)
      RETURNING 1
    ),
    -- The records a spectroscopy release's programs, observations, pointings
    -- and shutters tables (and its snapshot) are built from: the programs
    -- and observations of the frozen spectra, and the slit apertures of
    -- their targets (shutters.target_name is the target's name).
    ins_programs AS (
      INSERT INTO dr_programs (tag, program_slug, program_name, pi_name, description, cycle, is_public, created_at, config, config_hash, config_updated_at, retired_at)
      SELECT p_tag, g.program_slug, g.program_name, g.pi_name, g.description, g.cycle, g.is_public, g.created_at, g.config, g.config_hash, g.config_updated_at, g.retired_at
      FROM programs g
      WHERE EXISTS (SELECT 1 FROM pub p WHERE p.program_slug = g.program_slug)
      RETURNING 1
    ),
    ins_observations AS (
      INSERT INTO dr_observations (tag, observation, program_slug, jwst_program_id, field, created_at, latest_deployment_id, file_globs, gratings, data_subdir, pointings, config, config_hash, config_updated_at, retired_at)
      SELECT p_tag, ob.observation, ob.program_slug, ob.jwst_program_id, ob.field, ob.created_at, ob.latest_deployment_id, ob.file_globs, ob.gratings, ob.data_subdir, ob.pointings, ob.config, ob.config_hash, ob.config_updated_at, ob.retired_at
      FROM observations ob
      WHERE EXISTS (SELECT 1 FROM pub p WHERE p.observation = ob.observation)
      RETURNING 1
    ),
    ins_shutters AS (
      INSERT INTO dr_shutters (tag, shutter_id, field, observation, target_name, source_id, ra, dec, position_angle, shutter_idx, dither_id, shutter_state, aperture_name, aperture_width_arcsec, aperture_height_arcsec, created_at, has_published_spectrum, shape)
      SELECT p_tag, sh.shutter_id, sh.field, sh.observation, sh.target_name, sh.source_id, sh.ra, sh.dec, sh.position_angle, sh.shutter_idx, sh.dither_id, sh.shutter_state, sh.aperture_name, sh.aperture_width_arcsec, sh.aperture_height_arcsec, sh.created_at, sh.has_published_spectrum, sh.shape
      FROM shutters sh
      WHERE EXISTS (SELECT 1 FROM pub p WHERE p.target_name = sh.target_name)
      RETURNING 1
    ),
    ins_members AS (
      INSERT INTO dr_manifest (tag, storage_key, component, program_slug, field, product_type,
                              spectrum_name, backend, bucket, content_hash, science_hash, size_bytes,
                              registry_id)
      -- NIRSpec finals + the sidecars registered with a spectrum_name, joined
      -- FROM the published spectra.
      SELECT p_tag, so.storage_key, 'nirspec', p.program_slug, NULL, so.product_type,
             p.spectrum_name, so.backend, so.bucket, so.content_hash, so.science_hash,
             so.size_bytes, so.id
      FROM pub p
      JOIN storage_objects so ON so.spectrum_name = p.spectrum_name
      -- members are the OSN data-bucket rows (where every data product lives
      -- and what the byte pass archives): a legacy R2 twin of the same key is
      -- never picked by plan order (Codex on #599)
      WHERE so.root = 'live' AND so.status = 'active' AND so.backend = 'osn' AND so.bucket = 'data'
        AND so.product_type IN ('nirspec_spec', 'spectrum_json', 'spectrum_1d_json', 'zfit',
                                'nirspec_lines', 'nirspec_lines_json')
      UNION ALL
      -- The zfit / line-fit sidecars deploy registered WITHOUT a spectrum_name
      -- (every zfit, nirspec_lines and nirspec_lines_json row in production on
      -- 2026-10-12): the layout puts them next to the spectrum under the same
      -- base name (<base>_spec.fits -> <base>_zfit.json, _lines.fits,
      -- _lines.json), so derive the key from the spectrum's registry row.
      SELECT p_tag, so.storage_key, 'nirspec', c.program_slug, NULL, so.product_type,
             c.spectrum_name, so.backend, so.bucket, so.content_hash, so.science_hash,
             so.size_bytes, so.id
      FROM (
        SELECT p.spectrum_name, p.program_slug, p.observation,
               regexp_replace(spec.storage_key, '_spec\.fits$', '') || sfx AS key
        FROM pub p
        JOIN storage_objects spec ON spec.spectrum_name = p.spectrum_name
                                 AND spec.product_type = 'nirspec_spec'
                                 AND spec.root = 'live' AND spec.status = 'active'
                                 AND spec.backend = 'osn' AND spec.bucket = 'data'
        CROSS JOIN unnest(ARRAY['_zfit.json', '_lines.fits', '_lines.json']) AS sfx
      ) c
      JOIN storage_objects so ON so.storage_key = c.key
      WHERE so.spectrum_name IS NULL AND so.root = 'live' AND so.status = 'active'
        AND so.backend = 'osn' AND so.bucket = 'data'
        AND so.product_type IN ('zfit', 'nirspec_lines', 'nirspec_lines_json')
        AND so.observation IS NOT DISTINCT FROM c.observation
      UNION ALL
      -- Published mosaics of each imaging component (<instrument>/<field>),
      -- joined FROM mosaics.
      SELECT p_tag, so.storage_key, ni.instrument || '/' || ni.field, NULL, ni.field, so.product_type,
             NULL, so.backend, so.bucket, so.content_hash, so.science_hash, so.size_bytes, so.id
      FROM mosaics ni
      JOIN storage_objects so ON so.storage_key = ni.file_path
      WHERE ni.deploy_status = 'published' AND ni.field = ANY (comp.fields)
        AND (ni.instrument || '/' || ni.field) = ANY (comp.imaging)
        AND so.root = 'live' AND so.status = 'active' AND so.backend = 'osn' AND so.bucket = 'data'
        -- the bytes of the PUBLISHED deployment: `campfire push --field` can
        -- register a replacement mosaic (deployment_id NULL) before the deploy
        -- that publishes it; that row must not be frozen under the old image
        -- (the post-freeze check then fails the freeze; Codex on #599). Plain
        -- equality: a NULL on either side (a legacy image row, an unattached
        -- push) proves nothing, so it is not frozen and the freeze fails
        -- loudly instead (production: no published image or live mosaic row
        -- has a NULL deployment, 2026-10-13).
        AND so.deployment_id = ni.deployment_id
      UNION ALL
      -- Field-level products of each imaging component (P6b-3): exposure
      -- maps and their renders, the layout plot, mosaic thumbnails and
      -- quick-looks -- what the field page shows besides the mosaics -- plus
      -- each mosaic's manifest and the alignment catalog the field was
      -- reduced with (what the release was built from). Not tied
      -- to a deployment row (they are registered per field by push/deploy), so
      -- the active live registry rows are taken as they stand; archived by the
      -- byte pass like the mosaics (server-side copy, no stamp). The owning
      -- instrument is the product type's prefix (dr_field_product_types), so a
      -- component takes its own instrument's products only.
      SELECT p_tag, so.storage_key, split_part(so.product_type, '_', 1) || '/' || so.field, NULL, so.field, so.product_type,
             NULL, so.backend, so.bucket, so.content_hash, so.science_hash, so.size_bytes, so.id
      FROM storage_objects so
      WHERE so.field = ANY (comp.fields) AND so.root = 'live' AND so.status = 'active'
        AND so.backend = 'osn' AND so.bucket = 'data'
        AND so.product_type = ANY (public.dr_field_product_types())
        AND (split_part(so.product_type, '_', 1) || '/' || so.field) = ANY (comp.imaging)
        -- the live storage gate shows field-level rows through their
        -- deployment's status: a --draft redeploy registers active rows under
        -- its draft deployment, and those must not be frozen into the open
        -- nircam/<field> partition (P6b-3 review)
        AND so.deployment_id IS NOT NULL
        AND EXISTS (SELECT 1 FROM deployments d
                    WHERE d.id = so.deployment_id AND d.field = so.field AND d.status = 'published')
      ON CONFLICT (tag, storage_key) DO NOTHING
      RETURNING 1
    )
    SELECT (SELECT count(*) FROM ins_spectra), (SELECT count(*) FROM ins_objects),
           (SELECT count(*) FROM ins_lines),
           (SELECT count(*) FROM ins_members),
           (SELECT count(*) FROM ins_targets), (SELECT count(*) FROM ins_slines),
           (SELECT count(*) FROM ins_nircam),
           (SELECT count(*) FROM ins_fields), (SELECT n FROM mism),
           pg_snapshot_xmin(pg_current_snapshot())::text::bigint,
           (SELECT count(*) FROM ins_programs), (SELECT count(*) FROM ins_observations),
           (SELECT count(*) FROM ins_shutters)
      INTO v_n_spectra, v_n_objects, v_n_lines, v_n_manifest,
           v_n_targets, v_n_slines, v_n_nircam, v_n_fields, v_mismatch, v_xmin,
           v_n_programs, v_n_observations, v_n_shutters;

    -- The dropdown options of the release: the mv_filter_options query over
    -- the frozen rows (same transaction; reads the frozen tables only), less
    -- the photometry bands.
    INSERT INTO dr_filter_options (tag, id, fields, observations, gratings)
    SELECT p_tag, 1,
      ARRAY(SELECT DISTINCT t.field FROM dr_targets t
            WHERE t.tag = p_tag AND t.has_published_spectrum ORDER BY t.field),
      ARRAY(SELECT DISTINCT t.observation FROM dr_targets t
            WHERE t.tag = p_tag AND t.observation IS NOT NULL AND t.has_published_spectrum ORDER BY t.observation),
      ARRAY(SELECT DISTINCT sp.grating FROM dr_spectra sp
            WHERE sp.tag = p_tag AND sp.deploy_status = 'published' ORDER BY sp.grating);

    -- Every published mosaic of a selected imaging component must have become
    -- a member: a mosaic without an active registry row would otherwise be
    -- dropped with no trace. Raising here rolls the inserts back and records
    -- the release as failed (Codex on #599).
    SELECT string_agg(ni.file_path, ', ' ORDER BY ni.file_path) INTO v_missing
    FROM mosaics ni
    WHERE ni.deploy_status = 'published' AND ni.field = ANY (comp.fields)
      AND (ni.instrument || '/' || ni.field) = ANY (comp.imaging)
      AND NOT EXISTS (SELECT 1 FROM dr_manifest m WHERE m.tag = p_tag AND m.storage_key = ni.file_path);
    IF v_missing IS NOT NULL THEN
      RAISE EXCEPTION 'published mosaics without an active registry row of their deployment (finish or redo the field deploy, or leave the field out): %',
        left(v_missing, 1500);
    END IF;
    -- Likewise every published-deployment field product of a selected field (same predicate
    -- as the insert; guards a future edit of either side, not a data state).
    SELECT string_agg(so.storage_key, ', ' ORDER BY so.storage_key) INTO v_missing
    FROM storage_objects so
    WHERE so.field = ANY (comp.fields) AND so.root = 'live' AND so.status = 'active'
      AND so.backend = 'osn' AND so.bucket = 'data'
      AND so.product_type = ANY (public.dr_field_product_types())
      AND (split_part(so.product_type, '_', 1) || '/' || so.field) = ANY (comp.imaging)
      AND so.deployment_id IS NOT NULL
      AND EXISTS (SELECT 1 FROM deployments d
                  WHERE d.id = so.deployment_id AND d.field = so.field AND d.status = 'published')
      AND NOT EXISTS (SELECT 1 FROM dr_manifest m WHERE m.tag = p_tag AND m.storage_key = so.storage_key);
    IF v_missing IS NOT NULL THEN
      RAISE EXCEPTION 'active field products that did not become members: %', left(v_missing, 1500);
    END IF;
    -- Likewise every frozen spectrum needs its final FITS as a member (a
    -- --supabase-only deploy or registry drift would leave a catalogued
    -- spectrum the byte pass can never archive).
    SELECT string_agg(d.spectrum_name, ', ' ORDER BY d.spectrum_name) INTO v_missing
    FROM dr_spectra d
    WHERE d.tag = p_tag
      AND NOT EXISTS (SELECT 1 FROM dr_manifest m
                      WHERE m.tag = p_tag AND m.spectrum_name = d.spectrum_name AND m.product_type = 'nirspec_spec'
                        -- the SAME bytes the catalog row describes: a --supabase-only
                        -- redeploy leaves the old registry row active (Codex on #599)
                        AND (d.file_hash IS NULL OR m.content_hash = d.file_hash));
    IF v_missing IS NOT NULL THEN
      RAISE EXCEPTION 'published spectra without an active registered final of the same file hash (redeploy them): %',
        left(v_missing, 1500);
    END IF;
    -- ...the nirspec component must freeze at least one spectrum (everything
    -- still draft or revoked would list it with nothing behind it; Codex on #599)...
    IF comp.nirspec AND v_n_spectra = 0 THEN
      RAISE EXCEPTION 'the nirspec component froze no spectra (nothing is published)';
    END IF;

    -- Every frozen program, proprietary ones included: the totals. Admins
    -- read them from dr_release_totals; the release row gets what describes
    -- its public data only.
    v_totals := jsonb_build_object(
             'spectra', v_n_spectra, 'objects', v_n_objects, 'line_fits', v_n_lines,
             'manifest', v_n_manifest,
             'targets', v_n_targets, 'spectrum_lines', v_n_slines,
             'mosaics', v_n_nircam, 'fields', v_n_fields,
             'frozen_programs', v_n_programs, 'frozen_observations', v_n_observations, 'shutters', v_n_shutters,
             -- objects whose automatic redshift is not that of a frozen
             -- spectrum of theirs named by redshift_auto_spectrum_id
             -- (informational; the row keeps the live values)
             'redshift_auto_mismatch', v_mismatch,
             -- per product type, so a shortfall (e.g. sidecars whose registry
             -- row did not match the key) shows at freeze time, not in the
             -- byte pass
             -- (the release page document's assets, component 'page', are not
             -- catalog members: left out of every manifest statistic)
             'manifest_by_type', (SELECT COALESCE(jsonb_object_agg(t.product_type, t.n), '{}'::jsonb)
                                 FROM (SELECT m.product_type, count(*) AS n FROM dr_manifest m
                                       WHERE m.tag = p_tag AND m.component <> 'page' GROUP BY m.product_type) t),
             -- 'nircam_fields' keeps its meaning (the fields with a nircam/
             -- component); 'imaging_components' lists every imaging component
             -- of the release, HST instruments included
             'nircam_fields', (SELECT COALESCE(jsonb_agg(substr(c, 8) ORDER BY c), '[]'::jsonb)
                               FROM unnest(comp.imaging) c WHERE c LIKE 'nircam/%'),
             'imaging_components', to_jsonb(comp.imaging),
             -- per component (nirspec | <instrument>/<field>): file
             -- count and byte volume, the numbers the /releases pages show
             -- (P6a) without aggregating the manifest at read time
             'by_component', (SELECT COALESCE(jsonb_object_agg(t.component,
                                       jsonb_build_object('files', t.n, 'bytes', t.b)
                                       -- <instrument>/<field>: how many of the files are the mosaics themselves
                                       || CASE WHEN split_part(t.component, '/', 1) IN ('nircam', 'miri', 'acswfc', 'wfc3ir') THEN jsonb_build_object('mosaics', t.n_mosaics) ELSE '{}'::jsonb END
                                       -- <instrument>/<field>: that instrument's deploy-time sky coverage of the field
                                       || COALESCE((SELECT jsonb_build_object('area_arcmin2', (c.cov ->> 'area_arcmin2')::double precision)
                                                    FROM fields f,
                                                         LATERAL (SELECT public.field_coverage(f.instrument_coverage, f.coverage_area_arcmin2,
                                                                                               f.coverage_area_deg2, f.expmap_pixel_scale_arcsec)
                                                                         -> split_part(t.component, '/', 1) AS cov) c
                                                    WHERE split_part(t.component, '/', 1) IN ('nircam', 'miri', 'acswfc', 'wfc3ir')
                                                      AND t.component = split_part(t.component, '/', 1) || '/' || f.field
                                                      AND c.cov ->> 'area_arcmin2' IS NOT NULL),
                                                   '{}'::jsonb)
                                       -- <instrument>/<field>: the software that instrument's latest
                                       -- published deploy of the field was reduced with (the
                                       -- deployments log is live-only, so a release view reads it
                                       -- from here)
                                       || COALESCE((SELECT jsonb_strip_nulls(jsonb_build_object(
                                                             'cfpipe_version', d.cfpipe_version,
                                                             'cal_version', d.cal_version,
                                                             'crds_context', d.crds_context))
                                                    FROM deployments d
                                                    WHERE t.component = d.instrument || '/' || d.field AND d.status = 'published'
                                                    ORDER BY d.deployed_at DESC, d.id DESC LIMIT 1),
                                                   '{}'::jsonb)), '{}'::jsonb)
                              FROM (SELECT m.component, count(*) AS n, COALESCE(sum(m.size_bytes), 0) AS b,
                                           count(*) FILTER (WHERE m.product_type IN ('nircam_mosaic', 'miri_mosaic', 'acswfc_mosaic', 'wfc3ir_mosaic')) AS n_mosaics
                                    FROM dr_manifest m WHERE m.tag = p_tag AND m.component <> 'page' GROUP BY m.component) t),
             'nirspec_programs', (SELECT count(DISTINCT s.program_slug) FROM dr_spectra s WHERE s.tag = p_tag),
             -- The release as it is published and cited: its public programs
             -- (dr_public_programs). The numbers above count every frozen
             -- program, proprietary ones included: they are the totals, kept
             -- in dr_release_totals for admins. The release row is readable
             -- by everyone once published, so it gets the public numbers
             -- only (dr_release_counts_public, below).
             'public', (SELECT jsonb_build_object(
                          'programs', cardinality(pp.slugs),
                          'spectra', (SELECT count(*) FROM dr_spectra s WHERE s.tag = p_tag AND s.program_slug = ANY (pp.slugs)),
                          'objects', (SELECT count(*) FROM dr_objects o WHERE o.tag = p_tag AND o.evidence_programs && pp.slugs),
                          'bytes', (SELECT COALESCE(sum(m.size_bytes), 0) FROM dr_manifest m
                                    WHERE m.tag = p_tag AND m.component <> 'page' AND m.program_slug = ANY (pp.slugs)))
                        FROM (SELECT dr_public_programs(p_tag) AS slugs) pp),
             'nirspec_fields', (SELECT count(DISTINCT t.field) FROM dr_spectra s
                                JOIN dr_targets t ON t.tag = s.tag AND t.target_name = s.target_name
                                WHERE s.tag = p_tag));
    INSERT INTO dr_release_totals (tag, counts, public_programs) VALUES (p_tag, v_totals, dr_public_programs(p_tag))
    ON CONFLICT (tag) DO UPDATE SET counts = EXCLUDED.counts, public_programs = EXCLUDED.public_programs, updated_at = now();

    UPDATE dr_releases
       SET state = 'frozen',
           frozen_at = now(),
           -- The requester of THIS freeze (a refreeze by another admin is theirs).
           frozen_by = COALESCE(auth.uid(), r.freeze_requested_by, r.created_by),
           freeze_duration_ms = (extract(epoch FROM clock_timestamp() - v_t0) * 1000)::int,
           snapshot_xmin = v_xmin,
           counts = dr_release_counts_public(p_tag, v_totals),
           error = NULL,
           updated_at = now()
     WHERE tag = p_tag;

    -- Who the release is cited as, seeded once: the people whose deployments
    -- the frozen files came from, most files first. An admin edits the list
    -- (dr_set_authors); a list already there (edited, or from an earlier
    -- freeze of this tag) is kept.
    UPDATE dr_releases rel
       SET authors = (SELECT jsonb_agg(jsonb_build_object('name', a.name) ORDER BY a.n DESC, a.name)
                      FROM (SELECT up.full_name AS name, count(*) AS n
                            FROM dr_manifest m
                            JOIN storage_objects so ON so.id = m.registry_id
                            LEFT JOIN deployments d ON d.id = so.deployment_id
                            JOIN user_profiles up ON up.user_id = COALESCE(d.deployed_by, so.uploaded_by)
                            WHERE m.tag = p_tag AND m.component <> 'page' AND up.full_name <> ''
                            GROUP BY up.full_name) a)
     WHERE rel.tag = p_tag AND rel.authors IS NULL;

    -- Directly (log_deploy_event needs an auth uid; the cron runner has none).
    INSERT INTO deploy_events (actor, action, affected_count, metadata)
    VALUES (COALESCE(auth.uid(), r.freeze_requested_by, r.created_by), 'freeze', v_n_spectra::int,
            jsonb_build_object('dr_tag', p_tag, 'components', r.components,
                               'counts', jsonb_build_object('spectra', v_n_spectra, 'objects', v_n_objects,
                                 'line_fits', v_n_lines, 'manifest', v_n_manifest),
                               'duration_ms', (extract(epoch FROM clock_timestamp() - v_t0) * 1000)::int));
  EXCEPTION WHEN query_canceled OR OTHERS THEN
    -- query_canceled is listed explicitly: OTHERS does not include it, and a
    -- statement_timeout must leave the row in `failed` (not `freezing`
    -- forever) so the next attempt is not refused as "already freezing".
    GET STACKED DIAGNOSTICS v_err = MESSAGE_TEXT;
    -- The block's writes are rolled back; record the failure on the row.
    UPDATE dr_releases
       SET state = 'failed', error = left(v_err, 2000), updated_at = now()
     WHERE tag = p_tag;
  END;

  PERFORM dr_cron_unschedule(p_tag);
END;
$function$;

CREATE OR REPLACE FUNCTION public.enforce_spectra_user_update_scope()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
DECLARE
    -- The mark, its trigger-kept timestamp column, and the generated columns
    -- (not yet computed in a BEFORE trigger; their inputs are compared).
    v_open constant text[] := ARRAY['do_not_use', 'do_not_use_note', 'do_not_use_hash',
                                    'updated_at', 'spectrum_name', 'search_text'];
BEGIN
    -- Service role (no JWT) and admins can write any column.
    IF auth.uid() IS NULL OR public.is_admin() THEN
        RETURN NEW;
    END IF;

    -- do_not_use_hash moves only to the current content: a sign-off confirms
    -- the object's marks as the user (recompute_needs_review_from_objects).
    IF (to_jsonb(OLD) - v_open) IS DISTINCT FROM (to_jsonb(NEW) - v_open)
       OR (OLD.do_not_use_hash IS DISTINCT FROM NEW.do_not_use_hash
           AND NEW.do_not_use_hash IS DISTINCT FROM NEW.science_hash) THEN
        RAISE EXCEPTION 'Non-admin updates to spectra may only change the do-not-use mark'
            USING ERRCODE = '42501';  -- insufficient_privilege
    END IF;

    RETURN NEW;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."enforce_spectra_user_update_scope"() FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.get_csv_export_spectra (
  p_program_slugs         text[],
  p_filter_programs       text[]           DEFAULT NULL::text[],
  p_fields                text[]           DEFAULT NULL::text[],
  p_gratings              text[]           DEFAULT NULL::text[],
  p_gratings_mode         text             DEFAULT 'any'::text,
  p_observations          text[]           DEFAULT NULL::text[],
  p_redshift_quality      integer[]        DEFAULT NULL::integer[],
  p_redshift_min          double precision DEFAULT NULL::double precision,
  p_redshift_max          double precision DEFAULT NULL::double precision,
  p_max_snr_min           double precision DEFAULT NULL::double precision,
  p_max_snr_max           double precision DEFAULT NULL::double precision,
  p_max_exposure_time_min double precision DEFAULT NULL::double precision,
  p_max_exposure_time_max double precision DEFAULT NULL::double precision,
  p_do_not_use            boolean          DEFAULT NULL::boolean,
  p_list_ids              integer[]        DEFAULT NULL::integer[],
  p_list_ids_mode         text             DEFAULT 'any'::text,
  p_search                text             DEFAULT NULL::text,
  p_inspected_only        boolean          DEFAULT NULL::boolean,
  p_needs_review          boolean          DEFAULT NULL::boolean,
  p_has_photometry        boolean          DEFAULT NULL::boolean,
  p_comment_search        text             DEFAULT NULL::text,
  p_comment_search_scope  text             DEFAULT NULL::text,
  p_comment_user_id       uuid             DEFAULT NULL::uuid,
  p_coord_ra              double precision DEFAULT NULL::double precision,
  p_coord_dec             double precision DEFAULT NULL::double precision,
  p_radius_degrees        double precision DEFAULT NULL::double precision,
  p_include_unpublished   boolean          DEFAULT false,
  p_line                  text             DEFAULT NULL::text,
  p_line_snr_min          double precision DEFAULT NULL::double precision,
  p_line_snr_max          double precision DEFAULT NULL::double precision,
  p_line_include_stale    boolean          DEFAULT false,
  p_band                  text             DEFAULT NULL::text,
  p_band_mag_min          double precision DEFAULT NULL::double precision,
  p_band_mag_max          double precision DEFAULT NULL::double precision,
  p_band_snr_min          double precision DEFAULT NULL::double precision,
  p_band_snr_max          double precision DEFAULT NULL::double precision,
  p_line_columns          jsonb            DEFAULT NULL::jsonb,
  p_band_columns          jsonb            DEFAULT NULL::jsonb,
  p_spectrum_ids          integer[]        DEFAULT NULL::integer[],
  p_after_id              integer          DEFAULT NULL::integer,
  p_page_size             integer          DEFAULT 5000
)
  RETURNS TABLE (
    spectrum_id       integer,
    spectrum_name     text,
    target_name       text,
    grating           text,
    field             text,
    observation       text,
    ra                double precision,
    "dec"             double precision,
    redshift          numeric,
    redshift_quality  integer,
    redshift_auto     double precision,
    signal_to_noise   double precision,
    exposure_time     double precision,
    fits_path         text,
    program_slug      text,
    program_name      text,
    last_inspected_at timestamp with time zone,
    last_inspected_by text,
    distance          double precision,
    do_not_use        boolean,
    lists             text,
    line_snr          double precision,
    band_mag          double precision,
    band_snr          double precision,
    line_columns      jsonb,
    band_columns      jsonb,
    filter            text
  )
  LANGUAGE plpgsql
  STABLE
  SET plan_cache_mode TO 'force_custom_plan'
  SET jit TO 'off'
  SET statement_timeout TO '120s'
  SET extra_float_digits TO '1'
  AS $function$
DECLARE
  v_line_spectrum_ids INTEGER[];
  v_band_object_ids INTEGER[];
  v_filtered_program_slugs TEXT[];
  v_coord_search_active BOOLEAN;
  v_comment_search_active BOOLEAN;
  v_grating_filter_active BOOLEAN;
  v_list_filter_active BOOLEAN;
  v_list_ids_mode TEXT;
  v_page_size INTEGER;
  v_drive_ids INTEGER[];
BEGIN
  v_coord_search_active := (p_coord_ra IS NOT NULL AND p_coord_dec IS NOT NULL AND p_radius_degrees IS NOT NULL);
  v_comment_search_active := (p_comment_search IS NOT NULL AND p_comment_search != '' AND p_comment_search_scope IN ('just_me', 'everyone'));
  v_grating_filter_active := (p_gratings IS NOT NULL AND array_length(p_gratings, 1) > 0);
  v_list_filter_active := (p_list_ids IS NOT NULL AND array_length(p_list_ids, 1) > 0);
  v_list_ids_mode := COALESCE(p_list_ids_mode, 'any');
  IF v_list_ids_mode NOT IN ('any', 'all', 'none') THEN v_list_ids_mode := 'any'; END IF;
  v_page_size := LEAST(GREATEST(COALESCE(p_page_size, 5000), 1), 10000);
  -- Emission-line filter: the spectra with a measurement of p_line in the S/N
  -- bounds, materialized once per call (see spectra_matching_line_filter).
  IF p_line IS NOT NULL THEN
    v_line_spectrum_ids := ARRAY(SELECT public.spectra_matching_line_filter(
      p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false)));
  END IF;

  -- Photometry band filter: the objects whose photometry in p_band lies in the
  -- magnitude / S/N window, materialized once per call the same way (see
  -- objects_matching_band_filter for the invariants). Object-level even in the
  -- spectra RPCs — photometry belongs to the sky position, not the spectrum —
  -- so a spectrum matches iff its target's parent object does.
  IF p_band IS NOT NULL THEN
    v_band_object_ids := ARRAY(SELECT public.objects_matching_band_filter(
      p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max,
      p_program_slugs, p_include_unpublished));
  END IF;

  -- The ids the page is driven from when the caller already narrowed the
  -- rows to a set (a tree's ids, a line filter's spectra); NULL drives from
  -- every spectrum in id order.
  v_drive_ids := p_spectrum_ids;
  IF p_line IS NOT NULL THEN
    v_drive_ids := CASE WHEN v_drive_ids IS NULL THEN v_line_spectrum_ids
                        ELSE ARRAY(SELECT unnest(v_drive_ids) INTERSECT SELECT unnest(v_line_spectrum_ids)) END;
  END IF;

  IF p_filter_programs IS NOT NULL AND array_length(p_filter_programs, 1) > 0 THEN
    SELECT ARRAY(SELECT unnest(p_program_slugs) INTERSECT SELECT unnest(p_filter_programs)) INTO v_filtered_program_slugs;
  ELSE v_filtered_program_slugs := p_program_slugs; END IF;
  IF v_filtered_program_slugs IS NULL OR array_length(v_filtered_program_slugs, 1) IS NULL THEN RETURN; END IF;

  RETURN QUERY
  -- Page first, pinned (#619 plan shape, see object_line_values): drive from
  -- spectra in id order (or from v_drive_ids) and reach the target and object
  -- through LIMIT 1 lookups on their unique keys. Joining targets /
  -- objects as sets let the planner, misled by the UNION ALL views'
  -- missing statistics, rescan a materialized targets set once per spectrum:
  -- 104 s for PRISM z >= 6, 20 s a page for a line filter. The UNION ALL
  -- below runs one branch; the other is a one-time false filter.
  WITH page AS MATERIALIZED (
    SELECT s.spectrum_id, s.spectrum_name, s.grating, s.filter, s.redshift_auto,
      s.signal_to_noise, s.exposure_time, s.fits_path,
      s.do_not_use,
      t.target_name, t.object_id, t.field, t.observation, t.ra, t.dec, t.program_slug,
      o.redshift, o.redshift_quality, o.last_inspected_at, o.last_inspected_by,
      CASE WHEN v_coord_search_active THEN
        2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(t.dec - p_coord_dec) / 2), 2) + COS(RADIANS(p_coord_dec)) * COS(RADIANS(t.dec)) * POWER(SIN(RADIANS(t.ra - p_coord_ra) / 2), 2))))
      ELSE NULL END AS distance
    FROM (
      SELECT s.spectrum_id, s.spectrum_name, s.target_name, s.grating, s.filter, s.redshift_auto,
             s.signal_to_noise, s.exposure_time, s.fits_path, s.do_not_use, s.deploy_status
      FROM public.spectra s
      WHERE v_drive_ids IS NULL AND (p_after_id IS NULL OR s.spectrum_id > p_after_id)
      UNION ALL
      SELECT s.spectrum_id, s.spectrum_name, s.target_name, s.grating, s.filter, s.redshift_auto,
             s.signal_to_noise, s.exposure_time, s.fits_path, s.do_not_use, s.deploy_status
      FROM unnest(v_drive_ids) AS m(id)
      CROSS JOIN LATERAL (
        SELECT s.* FROM public.spectra s WHERE s.spectrum_id = m.id LIMIT 1
      ) s
      WHERE v_drive_ids IS NOT NULL AND (p_after_id IS NULL OR m.id > p_after_id)
    ) s
    CROSS JOIN LATERAL (
      SELECT t.target_id, t.target_name, t.object_id, t.field, t.observation, t.ra, t.dec, t.program_slug
      FROM public.targets t WHERE t.target_name = s.target_name LIMIT 1
    ) t
    LEFT JOIN LATERAL (
      SELECT o.object_id, o.is_active, o.redshift, o.redshift_quality, o.last_inspected_at,
             o.last_inspected_by, o.needs_review, o.has_photometry
      FROM public.objects o WHERE o.object_id = t.object_id LIMIT 1
    ) o ON true
    WHERE t.program_slug = ANY(v_filtered_program_slugs)
      AND (o.object_id IS NULL OR o.is_active = true)
      AND (NOT v_grating_filter_active OR s.grating = ANY(p_gratings))
      -- B1: hide unpublished spectra (fail-closed; admin opt-in only).
      AND (p_include_unpublished OR s.deploy_status = 'published')
      AND (p_fields IS NULL OR array_length(p_fields, 1) IS NULL OR t.field = ANY(p_fields))
      AND (p_observations IS NULL OR array_length(p_observations, 1) IS NULL OR t.observation = ANY(p_observations))
      AND (p_redshift_quality IS NULL OR array_length(p_redshift_quality, 1) IS NULL OR o.redshift_quality = ANY(p_redshift_quality))
      AND (p_redshift_min IS NULL OR o.redshift >= p_redshift_min) AND (p_redshift_max IS NULL OR o.redshift <= p_redshift_max)
      AND (p_max_snr_min IS NULL OR s.signal_to_noise >= p_max_snr_min) AND (p_max_snr_max IS NULL OR s.signal_to_noise <= p_max_snr_max)
      AND (p_max_exposure_time_min IS NULL OR s.exposure_time >= p_max_exposure_time_min) AND (p_max_exposure_time_max IS NULL OR s.exposure_time <= p_max_exposure_time_max)
      AND (p_line IS NULL OR s.spectrum_id = ANY(v_line_spectrum_ids))
      AND (p_band IS NULL OR t.object_id = ANY(v_band_object_ids))
      AND (p_do_not_use IS NULL OR s.do_not_use = p_do_not_use)
      AND (
        NOT v_list_filter_active
        OR (v_list_ids_mode = 'any' AND t.object_id IN (
            SELECT olm.object_id FROM object_list_members olm WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
        OR (v_list_ids_mode = 'all' AND (
            SELECT COUNT(DISTINCT olm.list_id) FROM object_list_members olm
            WHERE olm.object_id = t.object_id AND olm.list_id = ANY(p_list_ids)
        ) = (SELECT COUNT(DISTINCT __list_id) FROM unnest(p_list_ids) __list_id))
        OR (v_list_ids_mode = 'none' AND (t.object_id IS NULL OR t.object_id NOT IN (
            SELECT olm.object_id FROM object_list_members olm WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        )))
      )
      AND (p_search IS NULL OR s.spectrum_id IN (SELECT __s.spectrum_id FROM public.spectra __s WHERE __s.search_text ILIKE '%' || p_search || '%'))
      AND (p_inspected_only IS NULL OR (p_inspected_only = TRUE AND o.redshift_quality > 0) OR (p_inspected_only = FALSE AND COALESCE(o.redshift_quality, 0) = 0))
      AND (p_needs_review IS NULL
        -- P3: the maintained badge flag (docs/design-needs-review.md), indexed
        OR o.needs_review = p_needs_review)
      AND (p_has_photometry IS NULL OR o.has_photometry = p_has_photometry)
      AND (NOT v_comment_search_active OR t.target_id IN (
        SELECT c.target_id FROM comments c WHERE c.target_id IS NOT NULL AND c.is_deleted = false
          AND c.content ILIKE '%' || p_comment_search || '%'
          AND (p_comment_search_scope = 'everyone' OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id))))
      AND (NOT v_coord_search_active OR (
        -- #527: RA box widened by 1/cos(dec); a cone that reaches a pole spans
        -- every RA, so the RA bound is dropped there (the box is only the index
        -- pre-filter; the Haversine cut below decides membership either way).
        (ABS(p_coord_dec) + p_radius_degrees >= 90
         OR t.ra BETWEEN (p_coord_ra - p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6))
                    AND (p_coord_ra + p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6)))
        AND t.dec BETWEEN (p_coord_dec - p_radius_degrees) AND (p_coord_dec + p_radius_degrees)
        AND 2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(t.dec - p_coord_dec) / 2), 2) + COS(RADIANS(p_coord_dec)) * COS(RADIANS(t.dec)) * POWER(SIN(RADIANS(t.ra - p_coord_ra) / 2), 2)))) <= p_radius_degrees))
    ORDER BY s.spectrum_id ASC
    LIMIT v_page_size
  )
  -- then the display columns, per page row (see get_csv_export_objects)
  SELECT p.spectrum_id, p.spectrum_name, p.target_name, p.grating, p.field, p.observation,
    p.ra, p.dec, p.redshift, p.redshift_quality, p.redshift_auto,
    p.signal_to_noise, p.exposure_time, p.fits_path, p.program_slug,
    pr.program_name, p.last_inspected_at, p.last_inspected_by,
    p.distance, p.do_not_use, vl.lists,
    CASE WHEN p_line IS NOT NULL THEN
      (SELECT __l.snr FROM public.lines __l WHERE __l.spectrum_id = p.spectrum_id AND __l.line = p_line)
    END AS line_snr,
    bv.mag AS band_mag, bv.snr AS band_snr,
    CASE WHEN jsonb_typeof(p_line_columns) = 'object' THEN
      (SELECT jsonb_object_agg(__l.line, jsonb_build_object('snr', __l.snr, 'flux', __l.flux))
       FROM jsonb_each(p_line_columns) __spec(line, w)
       JOIN public.lines __l ON __l.spectrum_id = p.spectrum_id AND __l.line = __spec.line
       -- the stale gate the object-level columns apply (the fit's stored flag)
       JOIN public.line_fits __f ON __f.spectrum_id = p.spectrum_id
       WHERE (COALESCE(p_line_include_stale, false) OR NOT __f.stale_redshift)
         AND ((__spec.w ->> 'snr_min') IS NULL OR __l.snr >= (__spec.w ->> 'snr_min')::double precision)
         AND ((__spec.w ->> 'snr_max') IS NULL OR __l.snr <= (__spec.w ->> 'snr_max')::double precision))
    END AS line_columns,
    bc.band_columns,
    p.filter
  FROM page p
  LEFT JOIN programs pr ON pr.program_slug = p.program_slug
  LEFT JOIN LATERAL (
    SELECT string_agg(ol.slug, ';' ORDER BY ol.slug) AS lists
    FROM object_list_members olm
    JOIN object_lists ol ON ol.id = olm.list_id
    WHERE olm.object_id = p.object_id
      AND (ol.created_by = auth.uid() OR ol.visibility IN ('public_read', 'public_edit')
           OR ol.id IN (SELECT list_id FROM object_list_shares WHERE user_id = auth.uid()))
  ) vl ON true
  -- band values are object-level: photometry belongs to the sky position.
  -- The page row's object passed the caller's scope; the windows are
  -- object_band_values' HAVING on the same aggregates.
  LEFT JOIN LATERAL (
    SELECT min(b.mag) AS mag, max(b.snr) AS snr
    FROM public.photometry b
    WHERE p_band IS NOT NULL AND b.object_id = p.object_id AND b.band = p_band
    HAVING (p_band_mag_min IS NULL OR min(b.mag) >= p_band_mag_min)
       AND (p_band_mag_max IS NULL OR min(b.mag) <= p_band_mag_max)
       AND (p_band_snr_min IS NULL OR max(b.snr) >= p_band_snr_min)
       AND (p_band_snr_max IS NULL OR max(b.snr) <= p_band_snr_max)
  ) bv ON true
  LEFT JOIN LATERAL (
    SELECT jsonb_object_agg(pb.band, jsonb_build_object('mag', pb.mag, 'snr', pb.snr)) AS band_columns
    FROM (
      SELECT spec.band, min(b.mag) AS mag, max(b.snr) AS snr
      FROM jsonb_each(CASE WHEN jsonb_typeof(p_band_columns) = 'object' THEN p_band_columns ELSE '{}'::jsonb END) spec(band, w)
      JOIN public.photometry b ON b.object_id = p.object_id AND b.band = spec.band
      GROUP BY spec.band, spec.w
      HAVING ((spec.w ->> 'mag_min') IS NULL OR min(b.mag) >= (spec.w ->> 'mag_min')::double precision)
         AND ((spec.w ->> 'mag_max') IS NULL OR min(b.mag) <= (spec.w ->> 'mag_max')::double precision)
         AND ((spec.w ->> 'snr_min') IS NULL OR max(b.snr) >= (spec.w ->> 'snr_min')::double precision)
         AND ((spec.w ->> 'snr_max') IS NULL OR max(b.snr) <= (spec.w ->> 'snr_max')::double precision)
    ) pb
  ) bc ON true
  ORDER BY p.spectrum_id ASC;
END;
$function$;

REVOKE ALL
  ON FUNCTION
    "public"."get_csv_export_spectra"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
    precision,
    double precision,
    boolean,
    integer[],
    text,
    text,
    boolean,
    boolean,
    boolean,
    text,
    text,
    uuid,
    double precision,
    double precision,
    double precision,
    boolean,
    text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], integer, integer)
  FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.get_filtered_spectra_paginated (
  p_program_slugs             text[],
  p_filter_programs           text[]           DEFAULT NULL::text[],
  p_fields                    text[]           DEFAULT NULL::text[],
  p_gratings                  text[]           DEFAULT NULL::text[],
  p_gratings_mode             text             DEFAULT 'any'::text,
  p_observations              text[]           DEFAULT NULL::text[],
  p_redshift_quality          integer[]        DEFAULT NULL::integer[],
  p_redshift_min              double precision DEFAULT NULL::double precision,
  p_redshift_max              double precision DEFAULT NULL::double precision,
  p_max_snr_min               double precision DEFAULT NULL::double precision,
  p_max_snr_max               double precision DEFAULT NULL::double precision,
  p_max_exposure_time_min     double precision DEFAULT NULL::double precision,
  p_max_exposure_time_max     double precision DEFAULT NULL::double precision,
  p_do_not_use                boolean          DEFAULT NULL::boolean,
  p_list_ids                  integer[]        DEFAULT NULL::integer[],
  p_list_ids_mode             text             DEFAULT 'any'::text,
  p_search                    text             DEFAULT NULL::text,
  p_inspected_only            boolean          DEFAULT NULL::boolean,
  p_needs_review              boolean          DEFAULT NULL::boolean,
  p_has_photometry            boolean          DEFAULT NULL::boolean,
  p_comment_search            text             DEFAULT NULL::text,
  p_comment_search_scope      text             DEFAULT NULL::text,
  p_comment_user_id           uuid             DEFAULT NULL::uuid,
  p_coord_ra                  double precision DEFAULT NULL::double precision,
  p_coord_dec                 double precision DEFAULT NULL::double precision,
  p_radius_degrees            double precision DEFAULT NULL::double precision,
  p_sort_column               text             DEFAULT 'target_name'::text,
  p_sort_direction            text             DEFAULT 'asc'::text,
  p_page                      integer          DEFAULT 1,
  p_page_size                 integer          DEFAULT 50,
  p_include_thumbnails        boolean          DEFAULT false,
  p_include_unpublished       boolean          DEFAULT false,
  p_line                      text             DEFAULT NULL::text,
  p_line_snr_min              double precision DEFAULT NULL::double precision,
  p_line_snr_max              double precision DEFAULT NULL::double precision,
  p_line_include_stale        boolean          DEFAULT false,
  p_band                      text             DEFAULT NULL::text,
  p_band_mag_min              double precision DEFAULT NULL::double precision,
  p_band_mag_max              double precision DEFAULT NULL::double precision,
  p_band_snr_min              double precision DEFAULT NULL::double precision,
  p_band_snr_max              double precision DEFAULT NULL::double precision,
  p_include_count             boolean          DEFAULT true,
  p_after_sort_text           text             DEFAULT NULL::text,
  p_after_sort_num            double precision DEFAULT NULL::double precision,
  p_after_tiebreak            text[]           DEFAULT NULL::text[],
  p_spectrum_ids              integer[]        DEFAULT NULL::integer[],
  p_line_columns              jsonb            DEFAULT NULL::jsonb,
  p_band_columns              jsonb            DEFAULT NULL::jsonb,
  p_measurements_display_only boolean          DEFAULT false
)
  RETURNS TABLE (
    targets        jsonb,
    total_count    bigint,
    page           integer,
    page_size      integer,
    has_more       boolean,
    next_sort_text text,
    next_sort_num  double precision,
    next_tiebreak  text[]
  )
  LANGUAGE plpgsql
  STABLE
  SET plan_cache_mode TO 'force_custom_plan'
  AS $function$
DECLARE
  v_line_spectrum_ids INTEGER[];
  v_band_object_ids INTEGER[];
  v_filtered_program_slugs TEXT[];
  v_coord_search_active BOOLEAN;
  v_comment_search_active BOOLEAN;
  v_grating_filter_active BOOLEAN;
  v_gratings_mode TEXT;
  v_list_filter_active BOOLEAN;
  v_list_ids_mode TEXT;
  v_offset INTEGER;
  v_sort_is_text BOOLEAN;
  v_keyset_active BOOLEAN;
BEGIN
  p_page := COALESCE(p_page, 1);
  p_page_size := COALESCE(p_page_size, 50);
  v_coord_search_active := (p_coord_ra IS NOT NULL AND p_coord_dec IS NOT NULL AND p_radius_degrees IS NOT NULL);

  v_comment_search_active := (
    p_comment_search IS NOT NULL
    AND p_comment_search != ''
    AND p_comment_search_scope IN ('just_me', 'everyone')
  );

  v_grating_filter_active := (p_gratings IS NOT NULL AND array_length(p_gratings, 1) > 0);

  v_gratings_mode := COALESCE(p_gratings_mode, 'any');
  IF v_gratings_mode NOT IN ('any', 'all', 'none') THEN
    v_gratings_mode := 'any';
  END IF;

  v_list_filter_active := (p_list_ids IS NOT NULL AND array_length(p_list_ids, 1) > 0);
  v_list_ids_mode := COALESCE(p_list_ids_mode, 'any');
  IF v_list_ids_mode NOT IN ('any', 'all', 'none') THEN
    v_list_ids_mode := 'any';
  END IF;

  IF p_sort_direction NOT IN ('asc', 'desc') THEN
    p_sort_direction := 'asc';
  END IF;

  IF NOT (p_sort_column IN (
    'target_name', 'spectrum_name', 'field', 'observation', 'program_slug', 'ra', 'dec', 'redshift',
    'redshift_quality', 'redshift_auto', 'signal_to_noise', 'exposure_time', 'grating'
  ) OR (p_sort_column = 'distance' AND v_coord_search_active)
    OR (p_sort_column = 'line_snr' AND p_line IS NOT NULL)
    OR (p_sort_column IN ('band_mag', 'band_snr') AND p_band IS NOT NULL)
    OR public.measurement_sort_key(p_sort_column, p_line_columns, p_band_columns) IS NOT NULL) THEN
    p_sort_column := 'spectrum_name';
  END IF;

  IF v_coord_search_active AND p_sort_column IN ('target_name', 'spectrum_name') AND p_sort_direction = 'asc' THEN
    p_sort_column := 'distance';
  END IF;

  -- T2-F: which cursor slot the resolved sort column lives in. Every other
  -- whitelisted column is numeric (double precision, or integer cast to it).
  v_sort_is_text := p_sort_column IN ('target_name', 'spectrum_name', 'field', 'observation', 'program_slug', 'grating');
  v_keyset_active := (p_after_tiebreak IS NOT NULL AND array_length(p_after_tiebreak, 1) = 3);

  -- A cursor page always starts at the cursor, never at an offset.
  v_offset := CASE WHEN v_keyset_active THEN 0 ELSE (p_page - 1) * p_page_size END;

  -- Emission-line filter: the spectra with a measurement of p_line in the S/N
  -- bounds, materialized once per call (see spectra_matching_line_filter).
  IF p_line IS NOT NULL THEN
    v_line_spectrum_ids := ARRAY(SELECT public.spectra_matching_line_filter(
      p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false)));
  END IF;

  -- Photometry band filter: the objects whose photometry in p_band lies in the
  -- magnitude / S/N window, materialized once per call the same way (see
  -- objects_matching_band_filter for the invariants). Object-level even in the
  -- spectra RPCs — photometry belongs to the sky position, not the spectrum —
  -- so a spectrum matches iff its target's parent object does.
  IF p_band IS NOT NULL THEN
    v_band_object_ids := ARRAY(SELECT public.objects_matching_band_filter(
      p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max,
      p_program_slugs, p_include_unpublished));
  END IF;

  IF p_filter_programs IS NOT NULL AND array_length(p_filter_programs, 1) > 0 THEN
    SELECT ARRAY(
      SELECT unnest(p_program_slugs)
      INTERSECT
      SELECT unnest(p_filter_programs)
    ) INTO v_filtered_program_slugs;
  ELSE
    v_filtered_program_slugs := p_program_slugs;
  END IF;

  IF v_filtered_program_slugs IS NULL OR array_length(v_filtered_program_slugs, 1) IS NULL THEN
    RETURN QUERY SELECT '[]'::jsonb, 0::BIGINT, p_page, p_page_size, false, NULL::TEXT, NULL::DOUBLE PRECISION, NULL::TEXT[];
    RETURN;
  END IF;

  -- filtered_spectra / distance_filtered are NOT MATERIALIZED (T2-F follow-up,
  -- #511): with the count skipped (every cursor page, every web page after the
  -- first) the count subquery folds away and the page is one scan with a
  -- top-N sort, instead of the ~80 k-row filtered set being materialized to
  -- temp (~32 MB) on every page as it was when the CTE was shared with the
  -- count. With the count requested (page 1) the filter runs twice — a scan
  -- each for the count and the page — which costs about what the spill did.
  -- The CTE carries NO thumbnail columns: the two SVGs are ~1.5 kB per row
  -- (103 MB temp spill per render before T1-5 / #501); they are joined onto
  -- the <= p_page_size page rows at the end, only when p_include_thumbnails.
  RETURN QUERY
  WITH filtered_spectra AS NOT MATERIALIZED (
    SELECT
      t.target_id AS tgt_db_id,
      t.target_name,
      t.program_slug,
      t.field,
      t.observation,
      t.ra,
      t.dec,
      -- Phase D: redshift / redshift_quality / inspected flags now live on the
      -- parent object. LEFT JOIN so spectra whose target has no object FK
      -- (shouldn't happen post-reconcile, but safe) still appear.
      o.redshift,
      o.redshift_quality,
      o.redshift_inspected,
      o.last_inspected_at,
      o.last_inspected_by,
      o.is_active AS object_is_active,
      o.has_photometry AS object_has_photometry,
      o.object_name AS parent_object_name,
      t.max_snr,
      t.max_exposure_time,
      t.created_at,
      t.updated_at,
      s.spectrum_id AS spectrum_pk,
      s.spectrum_name,
      s.grating,
      s.filter,
      s.fits_path,
      s.signal_to_noise,
      s.exposure_time,
      s.redshift_auto,
      s.do_not_use,
      s.file_hash,
      s.file_size,
      -- the spectrum's S/N in the filtered line (sort key + 'Line S/N' column)
      CASE WHEN p_line IS NOT NULL THEN
        (SELECT __l.snr FROM public.lines __l WHERE __l.spectrum_id = s.spectrum_id AND __l.line = p_line)
      END AS line_snr,
      -- the parent object's magnitude and S/N in the filtered band (sort keys
      -- + 'Mag' / 'Band S/N' columns). Object-level: photometry belongs to the
      -- sky position, so every grating of one object reports the same pair.
      bv.mag AS band_mag,
      bv.snr AS band_snr,
      -- the several-columns maps (phase 3c): this spectrum's lines, its object's bands
      CASE WHEN jsonb_typeof(p_line_columns) = 'object' THEN
        (SELECT jsonb_object_agg(__l.line, jsonb_build_object('snr', __l.snr, 'flux', __l.flux))
         FROM jsonb_each(p_line_columns) __spec(line, w)
         JOIN public.lines __l ON __l.spectrum_id = s.spectrum_id AND __l.line = __spec.line
         -- the stale gate the object-level columns apply (the fit's stored flag)
         JOIN public.line_fits __f ON __f.spectrum_id = s.spectrum_id
         WHERE (COALESCE(p_line_include_stale, false) OR NOT __f.stale_redshift)
           AND ((__spec.w ->> 'snr_min') IS NULL OR __l.snr >= (__spec.w ->> 'snr_min')::double precision)
           AND ((__spec.w ->> 'snr_max') IS NULL OR __l.snr <= (__spec.w ->> 'snr_max')::double precision))
      END AS line_columns,
      bc.band_columns,
      CASE
        WHEN v_coord_search_active THEN
          2 * DEGREES(ASIN(SQRT(
            POWER(SIN(RADIANS(t.dec - p_coord_dec) / 2), 2) +
            COS(RADIANS(p_coord_dec)) * COS(RADIANS(t.dec)) *
            POWER(SIN(RADIANS(t.ra - p_coord_ra) / 2), 2)
          )))
        ELSE NULL
      END AS distance
    FROM public.targets t
    JOIN public.spectra s ON s.target_name = t.target_name
    LEFT JOIN public.objects o ON o.object_id = t.object_id
    -- band values (Mag / Band S/N columns + sort keys): one caller-scoped scan per statement, hash-joined; NULLs when no band filter is active
    LEFT JOIN public.object_band_values(p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max, p_program_slugs, p_include_unpublished) bv ON bv.object_id = t.object_id
    LEFT JOIN public.object_band_columns(p_band_columns, p_program_slugs, p_include_unpublished) bc ON bc.object_id = t.object_id
    WHERE
      t.program_slug = ANY(v_filtered_program_slugs)
      -- Hide spectra whose parent object was soft-deleted.
      AND (o.object_id IS NULL OR o.is_active = true)
      AND (NOT v_grating_filter_active OR s.grating = ANY(p_gratings))
      -- B1: hide unpublished spectra (fail-closed; admin opt-in only).
      AND (p_include_unpublished OR s.deploy_status = 'published')
      AND (p_fields IS NULL OR array_length(p_fields, 1) IS NULL OR t.field = ANY(p_fields))
      AND (p_observations IS NULL OR array_length(p_observations, 1) IS NULL OR t.observation = ANY(p_observations))
      AND (p_redshift_quality IS NULL OR array_length(p_redshift_quality, 1) IS NULL OR o.redshift_quality = ANY(p_redshift_quality))
      AND (p_redshift_min IS NULL OR o.redshift >= p_redshift_min)
      AND (p_redshift_max IS NULL OR o.redshift <= p_redshift_max)
      AND (p_max_snr_min IS NULL OR s.signal_to_noise >= p_max_snr_min)
      AND (p_max_snr_max IS NULL OR s.signal_to_noise <= p_max_snr_max)
      AND (p_max_exposure_time_min IS NULL OR s.exposure_time >= p_max_exposure_time_min)
      AND (p_max_exposure_time_max IS NULL OR s.exposure_time <= p_max_exposure_time_max)
      AND (p_line IS NULL OR p_measurements_display_only OR s.spectrum_id = ANY(v_line_spectrum_ids))
      AND (p_band IS NULL OR p_measurements_display_only OR t.object_id = ANY(v_band_object_ids))
      AND (p_spectrum_ids IS NULL OR s.spectrum_id = ANY(p_spectrum_ids))
      AND (p_do_not_use IS NULL OR s.do_not_use = p_do_not_use)
      AND (
        NOT v_list_filter_active
        OR (v_list_ids_mode = 'any' AND t.object_id IN (
            SELECT olm.object_id FROM object_list_members olm WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
        OR (v_list_ids_mode = 'all' AND (
            SELECT COUNT(DISTINCT olm.list_id) FROM object_list_members olm
            WHERE olm.object_id = t.object_id AND olm.list_id = ANY(p_list_ids)
        ) = (SELECT COUNT(DISTINCT __list_id) FROM unnest(p_list_ids) __list_id))
        OR (v_list_ids_mode = 'none' AND (t.object_id IS NULL OR t.object_id NOT IN (
            SELECT olm.object_id FROM object_list_members olm WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        )))
      )
      AND (p_search IS NULL OR s.spectrum_id IN (SELECT __s.spectrum_id FROM public.spectra __s WHERE __s.search_text ILIKE '%' || p_search || '%'))
      AND (
        p_inspected_only IS NULL
        OR (p_inspected_only = TRUE AND o.redshift_quality > 0)
        OR (p_inspected_only = FALSE AND COALESCE(o.redshift_quality, 0) = 0)
      )
      AND (
        p_needs_review IS NULL
          -- P3: the maintained badge flag (docs/design-needs-review.md), indexed
          OR o.needs_review = p_needs_review
      )
      AND (p_has_photometry IS NULL OR o.has_photometry = p_has_photometry)
      AND (
        NOT v_comment_search_active
        -- Uncorrelated semijoin: build the set of matching target_ids ONCE
        -- (trgm/seq scan over the tiny comments table) instead of re-probing
        -- comments per outer row. Correlated EXISTS-inside-OR can't be pulled
        -- up and re-executes per spectrum -> timeouts on broad access. See the
        -- objects path below for the object-level analogue.
        OR t.target_id IN (
          SELECT c.target_id FROM comments c
          WHERE c.target_id IS NOT NULL
            AND c.is_deleted = false
            AND c.content ILIKE '%' || p_comment_search || '%'
            AND (
              p_comment_search_scope = 'everyone'
              OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
            )
        )
      )
      AND (
        NOT v_coord_search_active OR p_measurements_display_only
        OR (
          -- #527: RA box widened by 1/cos(dec); a cone that reaches a pole spans
          -- every RA, so the RA bound is dropped there (the box is only the index
          -- pre-filter; the Haversine cut below decides membership either way).
          (ABS(p_coord_dec) + p_radius_degrees >= 90
           OR t.ra BETWEEN (p_coord_ra - p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6))
                      AND (p_coord_ra + p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6)))
          AND t.dec BETWEEN (p_coord_dec - p_radius_degrees) AND (p_coord_dec + p_radius_degrees)
        )
      )
  ),
  distance_filtered AS NOT MATERIALIZED (
    SELECT fs.*
    FROM filtered_spectra fs
    WHERE NOT v_coord_search_active OR p_measurements_display_only OR fs.distance <= p_radius_degrees
  ),
  -- T2-F: one row = one candidate plus its sort key, materialized in exactly
  -- one of two typed slots. The ORDER BY, the keyset predicate and the
  -- returned next-cursor all read these two columns, so they cannot drift
  -- apart. p_sort_column is a constant under force_custom_plan, so each CASE
  -- folds to the single referenced column at plan time.
  keyed AS (
    SELECT df.*,
      CASE p_sort_column
        WHEN 'target_name' THEN df.target_name
        WHEN 'spectrum_name' THEN df.spectrum_name
        WHEN 'field' THEN df.field
        WHEN 'observation' THEN df.observation
        WHEN 'program_slug' THEN df.program_slug
        WHEN 'grating' THEN df.grating
      END AS sort_text,
      CASE p_sort_column
        WHEN 'distance' THEN df.distance::double precision
        WHEN 'ra' THEN df.ra::double precision
        WHEN 'dec' THEN df."dec"::double precision
        WHEN 'redshift' THEN df.redshift::double precision
        WHEN 'redshift_quality' THEN df.redshift_quality::double precision
        WHEN 'redshift_auto' THEN df.redshift_auto::double precision
        WHEN 'signal_to_noise' THEN df.signal_to_noise::double precision
        WHEN 'exposure_time' THEN df.exposure_time::double precision
        WHEN 'line_snr' THEN df.line_snr
        WHEN 'band_mag' THEN df.band_mag
        WHEN 'band_snr' THEN df.band_snr
        -- 'line_snr:<line>' / 'band_mag:<band>' / 'band_snr:<band>' (phase 3c)
        ELSE CASE
          WHEN p_sort_column LIKE 'line_snr:%' THEN (df.line_columns -> split_part(p_sort_column, ':', 2) ->> 'snr')::double precision
          WHEN p_sort_column LIKE 'band_mag:%' THEN (df.band_columns -> split_part(p_sort_column, ':', 2) ->> 'mag')::double precision
          WHEN p_sort_column LIKE 'band_snr:%' THEN (df.band_columns -> split_part(p_sort_column, ':', 2) ->> 'snr')::double precision
        END
      END AS sort_num
    FROM distance_filtered df
  ),
  -- One row past the page (p_page_size + 1) so has_more is exact; the final
  -- SELECT drops it and the cursor is taken from row p_page_size.
  page_rows AS (
    SELECT *, ROW_NUMBER() OVER () as row_num
    FROM (
      SELECT * FROM keyed k
      WHERE
        NOT v_keyset_active
        -- Keyset: rows strictly after the cursor in (sort key <dir> NULLS
        -- LAST, target_name, grating, spectrum_name) order. With a non-NULL cursor
        -- value that is every row whose key sorts after it plus the whole NULL
        -- tail; with a NULL cursor value (the walk is inside the tail) only
        -- NULL-keyed rows past the tiebreak. Equal keys fall through to the
        -- row-value tiebreak comparison.
        OR (
          CASE WHEN v_sort_is_text THEN
            (p_after_sort_text IS NOT NULL AND (
                 (p_sort_direction = 'asc'  AND k.sort_text > p_after_sort_text)
              OR (p_sort_direction = 'desc' AND k.sort_text < p_after_sort_text)
              OR k.sort_text IS NULL))
            OR (k.sort_text IS NOT DISTINCT FROM p_after_sort_text
                AND (k.target_name, k.grating, k.spectrum_name) > (p_after_tiebreak[1], p_after_tiebreak[2], p_after_tiebreak[3]))
          ELSE
            (p_after_sort_num IS NOT NULL AND (
                 (p_sort_direction = 'asc'  AND k.sort_num > p_after_sort_num)
              OR (p_sort_direction = 'desc' AND k.sort_num < p_after_sort_num)
              OR k.sort_num IS NULL))
            OR (k.sort_num IS NOT DISTINCT FROM p_after_sort_num
                AND (k.target_name, k.grating, k.spectrum_name) > (p_after_tiebreak[1], p_after_tiebreak[2], p_after_tiebreak[3]))
          END
        )
      -- Exactly one of the four key terms is live for a given call (the other
      -- three are constant NULL); the tail makes the order total. spectrum_name
      -- was added to the tail in T2-F — (target_name, grating) alone is not
      -- unique (one grating can pair with several filters), which a keyset
      -- cursor cannot tolerate.
      ORDER BY
        CASE WHEN p_sort_direction = 'asc'  THEN k.sort_text END ASC  NULLS LAST,
        CASE WHEN p_sort_direction = 'desc' THEN k.sort_text END DESC NULLS LAST,
        CASE WHEN p_sort_direction = 'asc'  THEN k.sort_num  END ASC  NULLS LAST,
        CASE WHEN p_sort_direction = 'desc' THEN k.sort_num  END DESC NULLS LAST,
        k.target_name ASC, k.grating ASC, k.spectrum_name ASC
      LIMIT p_page_size + 1 OFFSET v_offset
    ) sorted_page
  ),
  -- The row the next cursor is built from: the page's last row, and only when
  -- an overflow row proved there is a next page.
  cursor_row AS (
    SELECT pr.sort_text, pr.sort_num, pr.target_name, pr.grating, pr.spectrum_name
    FROM page_rows pr
    WHERE pr.row_num = p_page_size
      AND EXISTS (SELECT 1 FROM page_rows x WHERE x.row_num > p_page_size)
  )
  SELECT
    COALESCE(jsonb_agg(jsonb_build_object(
      'target_id', r.tgt_db_id,
      'target_name', r.target_name,
      'parent_object_name', r.parent_object_name,
      'program_slug', r.program_slug,
      'program_name', pr.program_name,
      'field', r.field,
      'observation', r.observation,
      'ra', r.ra,
      'dec', r.dec,
      -- Phase D: redshift fields are object-level reads
      'redshift', r.redshift,
      'redshift_inspected', r.redshift_inspected,
      'redshift_quality', r.redshift_quality,
      'last_inspected_at', r.last_inspected_at,
      'last_inspected_by', r.last_inspected_by,
      'max_snr', r.max_snr,
      'max_exposure_time', r.max_exposure_time,
      'line_snr', r.line_snr,
      'band_mag', r.band_mag,
      'band_snr', r.band_snr,
      'line_columns', r.line_columns,
      'band_columns', r.band_columns,
      'created_at', r.created_at,
      'updated_at', r.updated_at,
      'distance', CASE WHEN v_coord_search_active THEN r.distance ELSE NULL END,
      'spectra', jsonb_build_array(jsonb_build_object(
        'spectrum_id', r.spectrum_pk,
        'spectrum_name', r.spectrum_name,
        'target_name', r.target_name,
        'grating', r.grating,
        'filter', r.filter,
        'fits_path', r.fits_path,
        'signal_to_noise', r.signal_to_noise,
        'exposure_time', r.exposure_time,
        'redshift_auto', r.redshift_auto,
        'do_not_use', r.do_not_use,
        'file_hash', r.file_hash,
        'file_size', r.file_size,
        'thumbnail_svg_fnu', sth.thumbnail_svg_fnu,
        'thumbnail_svg_flambda', sth.thumbnail_svg_flambda
      ))
    ) ORDER BY r.row_num), '[]'::jsonb),
    CASE WHEN p_include_count THEN (SELECT COUNT(*) FROM distance_filtered) ELSE -1::BIGINT END,
    p_page,
    p_page_size,
    EXISTS (SELECT 1 FROM page_rows x WHERE x.row_num > p_page_size),
    (SELECT cr.sort_text FROM cursor_row cr),
    (SELECT cr.sort_num FROM cursor_row cr),
    (SELECT ARRAY[cr.target_name, cr.grating, cr.spectrum_name] FROM cursor_row cr)
  FROM page_rows r
  LEFT JOIN programs pr ON pr.program_slug = r.program_slug
  -- Thumbnails only for the page, only when asked (constant-false join
  -- condition otherwise, which the planner drops).
  LEFT JOIN public.spectra sth ON p_include_thumbnails AND sth.spectrum_id = r.spectrum_pk
  -- Drop the has_more overflow row.
  WHERE r.row_num <= p_page_size;
END;
$function$;

REVOKE ALL
  ON FUNCTION
    "public"."get_filtered_spectra_paginated"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision,
    double precision,
    double precision,
    boolean,
    integer[],
    text,
    text,
    boolean,
    boolean,
    boolean,
    text,
    text,
    uuid,
    double precision,
    double precision,
    double precision,
    text,
    text,
    integer,
    integer,
    boolean,
    boolean,
    text,
    double precision,
    double precision,
    boolean, text, double precision, double precision, double precision, double precision, boolean, text, double precision, text[], integer[], jsonb, jsonb, boolean)
  FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.get_objects_for_sync (
  p_program_slugs        text[],
  p_user_id              uuid                     DEFAULT NULL::uuid,
  p_updated_since        timestamp with time zone DEFAULT NULL::timestamp WITH time zone,
  p_limit                integer                  DEFAULT 1000,
  p_include_counts       boolean                  DEFAULT true,
  p_include_unpublished  boolean                  DEFAULT false,
  p_after_object_name    text                     DEFAULT NULL::text,
  p_filter_program_slugs text[]                   DEFAULT NULL::text[]
)
  RETURNS TABLE (
    objects                jsonb,
    total_count            bigint,
    total_accessible_count bigint,
    deleted_ids            integer[]
  )
  LANGUAGE plpgsql
  STABLE
  SET plan_cache_mode TO 'force_custom_plan'
  SET statement_timeout TO '120s'
  AS $function$
BEGIN
  RETURN QUERY
  -- matched is MATERIALIZED so the three aggregate CTEs below each see the
  -- same ~p_limit-row set without re-evaluating the WHERE/ORDER/LIMIT.
  WITH matched AS MATERIALIZED (
    SELECT o.object_id, o.object_name, o.field, o.ra, o.dec,
           o.n_targets, o.n_spectra, o.programs, o.gratings,
           o.max_snr, o.max_exposure_time,
           o.redshift, o.redshift_quality,
           o.redshift_inspected, o.redshift_auto,
           o.inspected_used_auto,
           o.last_inspected_at, o.last_inspected_by,
           o.last_data_change_at, o.needs_review,
           o.version, o.is_active,
           o.has_photometry, o.photo_z, o.photo_z_err_lo, o.photo_z_err_hi,
           o.created_at, o.updated_at
    FROM objects o
    WHERE o.programs && p_program_slugs
      -- Phase D: hide soft-deleted objects from sync. Reactivation rewrites
      -- updated_at, so re-activated rows get re-synced naturally on next pull.
      AND o.is_active = true
      -- B1: drop objects with no published spectrum (fail-closed).
      AND (p_include_unpublished OR o.has_published_spectrum)
      AND (p_updated_since IS NULL OR o.updated_at > p_updated_since)
      -- Keyset (#103): seek past the previous page's last object_name. object_name
      -- is UNIQUE, so a strict > needs no (sort_col, id) tiebreaker. Any future
      -- change to this ORDER BY must keep the ordering column UNIQUE (or switch
      -- to a row-value cursor) or keyset will skip/duplicate rows.
      AND (p_after_object_name IS NULL OR o.object_name > p_after_object_name)
      AND (p_filter_program_slugs IS NULL
           OR o.programs && p_filter_program_slugs
           OR o.object_id IN (
             SELECT olm.object_id
             FROM object_list_members olm
             JOIN object_lists ol ON ol.id = olm.list_id
             WHERE ol.visibility NOT IN ('public_read', 'public_edit')
               AND (ol.created_by = p_user_id
                    OR ol.id IN (SELECT list_id FROM object_list_shares
                                 WHERE user_id = p_user_id))))
    ORDER BY o.object_name
    LIMIT p_limit
  ),
  -- One pass over the page's members (#569 follow-up): every target of every
  -- page object in the caller's programs, for the member names and the
  -- spectra payload; the spectra join rides on it.
  page_members AS MATERIALIZED (
    SELECT t.object_id, t.target_name, t.program_slug,
           -- member_target_names / spectra payload scope: accessible programs.
           t.program_slug = ANY(p_program_slugs) AS in_programs
    FROM targets t
    WHERE t.object_id IN (SELECT m.object_id FROM matched m)
  ),
  member_spectra AS MATERIALIZED (
    SELECT pm.object_id, pm.in_programs,
           s.spectrum_id, s.target_name, s.grating, s.filter, s.signal_to_noise, s.exposure_time,
           s.redshift_auto, s.do_not_use, s.deploy_status,
           (p_include_unpublished OR s.deploy_status = 'published') AS visible
    FROM page_members pm
    JOIN spectra s ON s.target_name = pm.target_name
  ),
  member_targets_agg AS (
    SELECT pm.object_id,
           jsonb_agg(pm.target_name ORDER BY pm.target_name) AS target_names
    FROM page_members pm
    WHERE pm.in_programs
    GROUP BY pm.object_id
  ),
  -- Phase D: per-spectrum payload (per design doc) so the Python client
  -- can render redshift_auto and do_not_use per grating without a second
  -- round-trip.
  spectra_agg AS (
    SELECT ms.object_id,
           jsonb_agg(jsonb_build_object(
             'spectrum_id', ms.spectrum_id,
             'target_name', ms.target_name,
             'grating', ms.grating,
             'filter', ms.filter,
             'signal_to_noise', ms.signal_to_noise,
             'exposure_time', ms.exposure_time,
             'redshift_auto', ms.redshift_auto,
             'do_not_use', ms.do_not_use
           ) ORDER BY ms.target_name, ms.grating) AS spectra
    FROM member_spectra ms
    WHERE ms.in_programs AND ms.visible
    GROUP BY ms.object_id
  ),
  -- The page's aggregates are object_scoped_aggregates' (the lists' and the
  -- portal's values): the stored columns unless the object is in
  -- object_aggregate_mismatches or read in part, else the combination of its
  -- per-program rows. One inlined lookup per page row, no read of members.
  scoped_aggs AS (
    SELECT m.object_id, sa.*
    FROM matched m
    LEFT JOIN LATERAL public.object_scoped_aggregates(m.object_id, p_program_slugs, p_include_unpublished) sa ON true
  ),
  lists_agg AS (
    SELECT olm.object_id,
           jsonb_agg(ol.slug ORDER BY ol.slug) AS list_slugs
    FROM object_list_members olm
    JOIN object_lists ol ON ol.id = olm.list_id
    WHERE olm.object_id IN (SELECT m.object_id FROM matched m)
      AND (ol.created_by = p_user_id
           OR ol.visibility IN ('public_read', 'public_edit')
           OR ol.id IN (SELECT list_id FROM object_list_shares WHERE user_id = p_user_id))
    GROUP BY olm.object_id
  ),
  -- Count CTEs are gated on p_include_counts; when FALSE the planner
  -- collapses them to One-Time Filter: false and skips the scan.
  total AS (
    SELECT COUNT(*) AS cnt
    FROM objects o
    WHERE p_include_counts
      AND o.programs && p_program_slugs
      AND o.is_active = true
      AND (p_include_unpublished OR o.has_published_spectrum)
      AND (p_updated_since IS NULL OR o.updated_at > p_updated_since)
  ),
  accessible AS (
    SELECT COUNT(*) AS cnt
    FROM objects o
    WHERE p_include_counts
      AND o.programs && p_program_slugs
      AND o.is_active = true
      AND (p_include_unpublished OR o.has_published_spectrum)
  ),
  -- Tombstones: on the first incremental page (p_updated_since set, no
  -- cursor), the ids of in-scope objects that changed since the cursor and are
  -- no longer visible to this caller -- soft-deleted (is_active = false;
  -- apply_object_reconciliation stamps updated_at) or, for non-admins, left without a
  -- published spectrum (recompute_has_published_spectrum stamps updated_at on
  -- the flip). The client deletes them locally, so an incremental sync no
  -- longer leaves ghosts that force the next pull into a full resync. Only the
  -- integer ids travel: nothing about an unpublished object is disclosed, and
  -- an id the client never mirrored deletes nothing.
  deleted AS (
    SELECT COALESCE(array_agg(o.object_id ORDER BY o.object_id), '{}'::INTEGER[]) AS ids
    FROM objects o
    WHERE p_updated_since IS NOT NULL
      AND p_after_object_name IS NULL
      AND o.programs && p_program_slugs
      AND o.updated_at > p_updated_since
      AND NOT (o.is_active AND (p_include_unpublished OR o.has_published_spectrum))
  )
  SELECT
    COALESCE(jsonb_agg(
      jsonb_build_object(
        'object_id', m.object_id,
        'object_name', m.object_name,
        'field', m.field,
        'ra', m.ra,
        'dec', m.dec,
        -- Aggregates scoped to the caller's accessible programs so a sync that
        -- pulls a mixed-program object doesn't leak proprietary member metadata
        -- into the Python catalog. Same semantics as object_scoped_aggregates(),
        -- computed per page in scoped_aggs.
        'n_targets', sa.n_targets,
        'n_spectra', sa.n_spectra,
        'programs', sa.programs,
        'gratings', sa.gratings,
        'max_snr', sa.max_snr,
        'max_exposure_time', sa.max_exposure_time,
        'redshift', m.redshift,
        'redshift_quality', m.redshift_quality,
        'redshift_inspected', m.redshift_inspected,
        'redshift_auto', m.redshift_auto,
        'inspected_used_auto', m.inspected_used_auto,
        'last_inspected_at', m.last_inspected_at,
        'last_inspected_by', m.last_inspected_by,
        'last_data_change_at', m.last_data_change_at,
        'needs_review', m.needs_review,
        'version', m.version,
        'is_active', m.is_active,
        'has_photometry', m.has_photometry,
        'photo_z', m.photo_z,
        'photo_z_err_lo', m.photo_z_err_lo,
        'photo_z_err_hi', m.photo_z_err_hi,
        'created_at', m.created_at,
        'updated_at', m.updated_at,
        'member_target_names', COALESCE(mt.target_names, '[]'::jsonb),
        'spectra',           COALESCE(sp.spectra,    '[]'::jsonb),
        'lists',             COALESCE(la.list_slugs, '[]'::jsonb)
      )
      -- Keyset (#103): the client uses the LAST element's object_name as the next
      -- page's cursor, so the page array MUST be in object_name order. matched is
      -- ORDER BY object_name, but the LEFT JOINs below can reorder it, so pin the
      -- aggregate order explicitly.
      ORDER BY m.object_name
    ), '[]'::jsonb),
    COALESCE((SELECT cnt FROM total), 0)::BIGINT,
    COALESCE((SELECT cnt FROM accessible), 0)::BIGINT,
    (SELECT d.ids FROM deleted d)
  FROM matched m
  LEFT JOIN member_targets_agg mt ON mt.object_id = m.object_id
  LEFT JOIN spectra_agg         sp ON sp.object_id = m.object_id
  LEFT JOIN lists_agg           la ON la.object_id = m.object_id
  JOIN scoped_aggs              sa ON sa.object_id = m.object_id;
END;
$function$;

CREATE OR REPLACE FUNCTION public.get_spectra_for_sync (
  p_program_slugs       text[],
  p_user_id             uuid                     DEFAULT NULL::uuid,
  p_updated_since       timestamp with time zone DEFAULT NULL::timestamp WITH time zone,
  p_limit               integer                  DEFAULT 1000,
  p_include_counts      boolean                  DEFAULT true,
  p_include_unpublished boolean                  DEFAULT false,
  p_after_spectrum_name text                     DEFAULT NULL::text
)
  RETURNS TABLE (
    spectra                jsonb,
    total_count            bigint,
    total_accessible_count bigint,
    deleted_ids            integer[]
  )
  LANGUAGE plpgsql
  STABLE
  SET plan_cache_mode TO 'force_custom_plan'
  SET statement_timeout TO '120s'
  AS $function$
BEGIN
  RETURN QUERY
  WITH matched AS MATERIALIZED (
    SELECT s.spectrum_id, s.spectrum_name, s.target_name, o.object_name AS object_name, o.object_id AS object_id,
           s.grating, s.filter, s.mode, s.fits_path, s.file_hash, s.science_hash, s.file_size,
           s.signal_to_noise, s.exposure_time,
           s.cfpipe_version, s.crds_context, s.cal_version, s.date_obs, s.reduced_at,
           s.redshift_auto, s.chi2_min, s.confidence, s.do_not_use,
           s.wave_min, s.wave_max, s.gap_min, s.gap_max, s.extraction,
           s.has_stuck_shutter, s.has_bkg_override,
           -- program_slug / observation are the trigger-owned row-local copies
           -- of the parent target's (perf T2-A, #504), so they read off the
           -- spectra row; targets is joined only for field and the object link.
           s.program_slug, s.observation, t.field,
           s.created_at,
           -- The row's sync timestamp is the later of its own and its
           -- object's: a row re-sent because the object changed must advance
           -- the client's cursor (MAX of mirrored updated_at) past that change,
           -- or it would be re-sent on every incremental sync. Same pattern
           -- as get_line_fits_for_sync's effective_updated_at.
           GREATEST(s.updated_at, o.updated_at) AS updated_at
    FROM spectra s
    JOIN targets t ON t.target_name = s.target_name
    LEFT JOIN objects o ON o.object_id = t.object_id
    -- Program scope on the row-local column: the keyset walk down
    -- idx_spectra_spectrum_id rejects out-of-scope rows without fetching the
    -- target first (a user with a few programs used to pay a targets lookup
    -- for every spectrum walked past).
    WHERE s.program_slug = ANY(p_program_slugs)
      AND (o.object_id IS NULL OR o.is_active = true)
      -- B1: fail-closed publish gate (this RPC always bypasses RLS). Drafts
      -- sync only for admins opting in; revoked never syncs -- it is the
      -- soft-deleted state and is tombstoned below instead.
      AND (s.deploy_status = 'published'
           OR (p_include_unpublished AND s.deploy_status = 'draft'))
      -- Incremental: the row itself, or its object, changed since the cursor.
      -- The object clause is the resurrection path: a spectrum tombstoned as
      -- a member of a soft-deleted object comes back when the object is
      -- reactivated (which stamps objects.updated_at) even though the
      -- spectrum row did not change. Mirrors get_line_fits_for_sync.
      AND (p_updated_since IS NULL
           OR s.updated_at > p_updated_since
           OR o.updated_at > p_updated_since)
      -- Keyset (#103): spectrum_name is UNIQUE (idx_spectra_spectrum_id), so a
      -- strict > needs no tiebreaker; keep the ordering column UNIQUE.
      AND (p_after_spectrum_name IS NULL OR s.spectrum_name > p_after_spectrum_name)
    ORDER BY s.spectrum_name
    LIMIT p_limit
  ),
  -- First-page counts, gated on p_include_counts (when FALSE the planner
  -- collapses the CTE to One-Time Filter: false). One pass over spectra
  -- yields both numbers: total_count (the incremental window) is a FILTER on
  -- the scan that produces total_accessible_count, and the soft-deleted-
  -- object exclusion is an anti-join against the (tiny, partial-indexed) set
  -- of inactive objects. Previously two spectra x targets x objects hash
  -- joins ran back to back on every first page.
  counts AS (
    SELECT COUNT(*) FILTER (WHERE p_updated_since IS NULL
                              OR s.updated_at > p_updated_since
                              -- same object clause as matched; the recently
                              -- changed objects are a small hashed set
                              OR s.target_name IN (
                                SELECT t.target_name
                                FROM targets t
                                JOIN objects o ON o.object_id = t.object_id
                                WHERE o.updated_at > p_updated_since)) AS total_cnt,
           COUNT(*) AS accessible_cnt
    FROM spectra s
    WHERE p_include_counts
      AND s.program_slug = ANY(p_program_slugs)
      AND (s.deploy_status = 'published'
           OR (p_include_unpublished AND s.deploy_status = 'draft'))
      AND NOT EXISTS (
        SELECT 1
        FROM targets t
        JOIN objects o ON o.object_id = t.object_id
        WHERE t.target_name = s.target_name
          AND o.is_active = false)
  ),
  -- Tombstones (see get_objects_for_sync): first incremental page only.
  deleted AS (
    SELECT COALESCE(array_agg(x.spectrum_id ORDER BY x.spectrum_id), '{}'::INTEGER[]) AS ids
    FROM (
      -- Un-published since the cursor: revoked for everyone, plus a draft an
      -- admin's mirror may carry. set_spectra_deploy_status's write reaches
      -- here because deploy_status is in bump_spectra_updated_at_trigger's
      -- column list.
      SELECT s.spectrum_id
      FROM spectra s
      WHERE p_updated_since IS NOT NULL
        AND p_after_spectrum_name IS NULL
        AND s.program_slug = ANY(p_program_slugs)
        AND s.updated_at > p_updated_since
        AND NOT (s.deploy_status = 'published'
                 OR (p_include_unpublished AND s.deploy_status = 'draft'))
      UNION
      -- Members of an object soft-deleted since the cursor: the spectrum row
      -- itself did not change, so its own updated_at says nothing.
      SELECT s.spectrum_id
      FROM spectra s
      JOIN targets t ON t.target_name = s.target_name
      JOIN objects o ON o.object_id = t.object_id
      WHERE p_updated_since IS NOT NULL
        AND p_after_spectrum_name IS NULL
        AND s.program_slug = ANY(p_program_slugs)
        AND o.is_active = false
        AND o.updated_at > p_updated_since
    ) x
  )
  SELECT
    COALESCE(jsonb_agg(
      jsonb_build_object(
        'spectrum_id', m.spectrum_id,
        'spectrum_name', m.spectrum_name,
        'target_name', m.target_name,
        'object_name', m.object_name,
        'object_id', m.object_id,
        'grating', m.grating,
        'filter', m.filter,
        'mode', m.mode,
        'fits_path', m.fits_path,
        'file_hash', m.file_hash,
        'science_hash', m.science_hash,
        'file_size', m.file_size,
        'signal_to_noise', m.signal_to_noise,
        'exposure_time', m.exposure_time,
        'cfpipe_version', m.cfpipe_version,
        'crds_context', m.crds_context,
        'cal_version', m.cal_version,
        'date_obs', m.date_obs,
        'reduced_at', m.reduced_at,
        'redshift_auto', m.redshift_auto,
        'chi2_min', m.chi2_min,
        'confidence', m.confidence,
        'do_not_use', m.do_not_use,
        'wave_min', m.wave_min,
        'wave_max', m.wave_max,
        'gap_min', m.gap_min,
        'gap_max', m.gap_max,
        'extraction', m.extraction,
        'has_stuck_shutter', m.has_stuck_shutter,
        'has_bkg_override', m.has_bkg_override,
        'program_slug', m.program_slug,
        'observation', m.observation,
        'field', m.field,
        'created_at', m.created_at,
        'updated_at', m.updated_at
      )
      -- Keyset (#103): page array must be spectrum_name-ordered (client cursors on
      -- the last element). matched has no post-ORDER joins, but pin it anyway.
      ORDER BY m.spectrum_name
    ), '[]'::jsonb),
    COALESCE((SELECT c.total_cnt FROM counts c), 0)::BIGINT,
    COALESCE((SELECT c.accessible_cnt FROM counts c), 0)::BIGINT,
    (SELECT d.ids FROM deleted d)
  FROM matched m;
END;
$function$;

CREATE OR REPLACE FUNCTION public.log_spectrum_mark_changes()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  AS $function$
BEGIN
    IF OLD.do_not_use IS DISTINCT FROM NEW.do_not_use THEN
        INSERT INTO flag_audit_log (spectrum_id, user_id, field_name, old_value, new_value)
        VALUES (NEW.spectrum_id, auth.uid(), 'do_not_use', OLD.do_not_use::int, NEW.do_not_use::int);
    END IF;
    RETURN NEW;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."log_spectrum_mark_changes"() FROM PUBLIC, "anon";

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

  SELECT * INTO v_old FROM observations ob WHERE ob.observation = p_old;
  SELECT * INTO v_new FROM observations ob WHERE ob.observation = p_new;
  IF v_old.observation IS NULL THEN v_blockers := v_blockers || format('observation %s not found', p_old); END IF;
  IF v_new.observation IS NULL THEN v_blockers := v_blockers || format('observation %s not found', p_new); END IF;
  IF v_old.observation IS NOT NULL AND v_new.observation IS NOT NULL AND v_old.field IS DISTINCT FROM v_new.field THEN
    v_blockers := v_blockers || format('fields differ: %s is in %s, %s in %s',
                                       p_old, v_old.field, p_new, v_new.field);
  END IF;

  -- Serialize against itself and against deploys touching these targets.
  PERFORM 1 FROM targets WHERE observation IN (p_old, p_new) FOR UPDATE;
  -- Marking a spectrum locks only its row, so lock the spectra too: the marks
  -- in _rm_spair must stay current until the copy below.
  PERFORM 1 FROM spectra s JOIN targets t ON t.target_name = s.target_name
  WHERE t.observation IN (p_old, p_new) FOR UPDATE OF s;

  DROP TABLE IF EXISTS _rm_old, _rm_new, _rm_tpair, _rm_spair, _rm_risk;
  CREATE TEMP TABLE _rm_old ON COMMIT DROP AS
    SELECT t.target_id, t.target_name, t.object_id,
           CASE WHEN left(t.target_name, length(p_old) + 1) = p_old || '_'
                THEN substr(t.target_name, length(p_old) + 2) END AS source_key
    FROM targets t WHERE t.observation = p_old;
  CREATE TEMP TABLE _rm_new ON COMMIT DROP AS
    SELECT t.target_id, t.target_name, t.object_id,
           CASE WHEN left(t.target_name, length(p_new) + 1) = p_new || '_'
                THEN substr(t.target_name, length(p_new) + 2) END AS source_key
    FROM targets t WHERE t.observation = p_new;
  CREATE TEMP TABLE _rm_tpair ON COMMIT DROP AS
    SELECT o.target_id AS old_id, o.target_name AS old_tid, o.object_id AS old_obj,
           n.target_id AS new_id, n.target_name AS new_tid, n.object_id AS new_obj
    FROM _rm_old o JOIN _rm_new n ON n.source_key = o.source_key
    WHERE o.source_key IS NOT NULL;
  CREATE TEMP TABLE _rm_spair ON COMMIT DROP AS
    SELECT so.spectrum_id AS old_sid, sn.spectrum_id AS new_sid,
           so.do_not_use AS old_mark, sn.do_not_use AS new_mark
    FROM _rm_tpair p
    JOIN spectra so ON so.target_name = p.old_tid
    JOIN spectra sn ON sn.target_name = p.new_tid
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
    SELECT ob.object_id, ob.object_name
    FROM objects ob
    WHERE ob.object_id IN (SELECT ro.object_id FROM _rm_old ro WHERE ro.object_id IS NOT NULL)
      AND NOT EXISTS (SELECT 1 FROM targets t
                      WHERE t.object_id = ob.object_id AND t.observation <> p_old)
      AND (ob.last_inspected_at IS NOT NULL
           OR COALESCE(ob.redshift_quality, 0) > 0
           OR ob.redshift_inspected IS NOT NULL
           OR EXISTS (SELECT 1 FROM comments c
                      WHERE NOT COALESCE(c.is_deleted, false)
                        AND (c.object_id = ob.object_id
                             OR c.target_id IN (SELECT o.target_id FROM _rm_old o
                                                WHERE o.object_id = ob.object_id)))
           OR EXISTS (SELECT 1 FROM object_list_members m WHERE m.object_id = ob.object_id));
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
                   WHERE NOT EXISTS (SELECT 1 FROM _rm_tpair p WHERE p.old_id = o.target_id)),
      'new_only', (SELECT count(*) FROM _rm_new n
                   WHERE NOT EXISTS (SELECT 1 FROM _rm_tpair p WHERE p.new_id = n.target_id)),
      'object_mismatch', (SELECT count(*) FROM _rm_tpair
                          WHERE old_obj IS DISTINCT FROM new_obj)),
    'spectra', jsonb_build_object(
      'paired', (SELECT count(*) FROM _rm_spair),
      'marks_copy', (SELECT count(*) FROM _rm_spair WHERE old_mark AND NOT new_mark)),
    'comments', jsonb_build_object(
      'to_new_target', (SELECT count(*) FROM comments c JOIN _rm_tpair p ON p.old_id = c.target_id),
      'to_object', (SELECT count(*) FROM comments c JOIN _rm_old o ON o.target_id = c.target_id
                    WHERE o.object_id IS NOT NULL
                      AND NOT EXISTS (SELECT 1 FROM _rm_tpair p WHERE p.old_id = o.target_id)),
      'stranded', (SELECT count(*) FROM comments c JOIN _rm_old o ON o.target_id = c.target_id
                   WHERE o.object_id IS NULL
                     AND NOT EXISTS (SELECT 1 FROM _rm_tpair p WHERE p.old_id = o.target_id))),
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
      'old', (SELECT pr.is_public FROM programs pr WHERE pr.program_slug = v_old.program_slug),
      'new', (SELECT pr.is_public FROM programs pr WHERE pr.program_slug = v_new.program_slug)),
    'share_links', (SELECT count(*) FROM share_links WHERE observation = p_old),
    'at_risk_objects', COALESCE((SELECT jsonb_agg(object_name ORDER BY object_name)
                                 FROM (SELECT object_name FROM _rm_risk LIMIT 50) r), '[]'::jsonb),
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
  WHERE c.target_id = o.target_id AND o.object_id IS NOT NULL
    AND NOT EXISTS (SELECT 1 FROM _rm_tpair p WHERE p.old_id = o.target_id);
  GET DIAGNOSTICS v_n = ROW_COUNT;
  v_applied := v_applied || jsonb_build_object('comments_to_object', v_n);

  UPDATE flag_audit_log a SET target_id = p.new_id
  FROM _rm_tpair p WHERE a.target_id = p.old_id;
  UPDATE flag_audit_log a SET spectrum_id = p.new_sid
  FROM _rm_spair p WHERE a.spectrum_id = p.old_sid;

  UPDATE spectra s
  SET do_not_use = true, do_not_use_note = so.do_not_use_note, do_not_use_by = so.do_not_use_by,
      do_not_use_at = so.do_not_use_at, do_not_use_hash = so.do_not_use_hash
  FROM _rm_spair p
  JOIN spectra so ON so.spectrum_id = p.old_sid
  WHERE s.spectrum_id = p.new_sid AND p.old_mark AND NOT p.new_mark;
  GET DIAGNOSTICS v_n = ROW_COUNT;
  v_applied := v_applied || jsonb_build_object('marks_copied', v_n);

  -- Swap old paired spectrum ids for their new counterparts in every reviewed
  -- set, then recompute the badge for those objects.
  WITH touched AS (
    SELECT ob.object_id,
           ARRAY(SELECT DISTINCT x FROM (
                   SELECT COALESCE(sp.new_sid, r) AS x
                   FROM unnest(ob.reviewed_spectrum_ids) AS r
                   LEFT JOIN _rm_spair sp ON sp.old_sid = r) y
                 ORDER BY x) AS ids
    FROM objects ob
    WHERE ob.reviewed_spectrum_ids && ARRAY(SELECT old_sid FROM _rm_spair)
  ), upd AS (
    UPDATE objects ob SET reviewed_spectrum_ids = t.ids
    FROM touched t WHERE ob.object_id = t.object_id
    RETURNING ob.object_id
  )
  SELECT COALESCE(array_agg(upd.object_id), '{}') INTO v_reviewed FROM upd;
  PERFORM public.recompute_needs_review(v_reviewed);
  v_applied := v_applied || jsonb_build_object('reviewed_objects', cardinality(v_reviewed));

  RETURN v_report || jsonb_build_object('applied', true, 'written', v_applied);
END;
$function$;

CREATE OR REPLACE FUNCTION public.recompute_needs_review (
  p_object_ids integer[]
)
  RETURNS integer
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
DECLARE
  v_n integer := 0;
BEGIN
  IF p_object_ids IS NULL OR cardinality(p_object_ids) = 0 THEN
    RETURN 0;
  END IF;

  WITH ids AS (
    SELECT DISTINCT x AS id FROM unnest(p_object_ids) AS x WHERE x IS NOT NULL
  ),
  current_members AS (
    SELECT t.object_id AS id, array_agg(s.spectrum_id ORDER BY s.spectrum_id) AS ids,
           bool_or(s.do_not_use AND s.science_hash <> s.do_not_use_hash) AS marked_changed
    FROM targets t
    JOIN spectra s ON s.target_name = t.target_name
    WHERE t.object_id IN (SELECT id FROM ids)
      AND s.deploy_status = 'published'
    GROUP BY t.object_id
  ),
  flags AS (
    SELECT o.object_id,
           -- Every input is NOT NULL today; the COALESCE keeps the flag
           -- assignable (needs_review is NOT NULL) should one ever go nullable.
           COALESCE(
             o.is_active
             AND (COALESCE(c.marked_changed, false)
                  OR (o.last_inspected_at IS NOT NULL
                      AND o.reviewed_spectrum_ids IS NOT NULL
                      AND COALESCE(o.redshift_quality, 0) BETWEEN 1 AND 3
                      AND COALESCE(c.ids, '{}'::integer[])
                          IS DISTINCT FROM
                          (SELECT COALESCE(array_agg(DISTINCT r ORDER BY r), '{}'::integer[])
                           FROM unnest(o.reviewed_spectrum_ids) AS r))),
             false) AS flag
    FROM objects o
    JOIN ids ON ids.id = o.object_id
    LEFT JOIN current_members c ON c.id = o.object_id
  ),
  upd AS (
    UPDATE objects o
    SET needs_review = f.flag,
        updated_at = now()
    FROM flags f
    WHERE o.object_id = f.object_id
      AND o.needs_review IS DISTINCT FROM f.flag
    RETURNING o.object_id
  )
  SELECT count(*) INTO v_n FROM upd;

  RETURN v_n;
END;
$function$;

CREATE OR REPLACE FUNCTION public.recompute_needs_review_from_objects()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
DECLARE
    v_signed integer[];
BEGIN
    -- A sign-off confirms the marks on the object's spectra as they are now:
    -- those the user can see, like the reviewed set (stamp_reviewed_spectra).
    v_signed := ARRAY(SELECT n.object_id FROM old_rows o JOIN new_rows n ON n.object_id = o.object_id
                      WHERE n.last_inspected_at IS NOT NULL
                        AND n.last_inspected_at IS DISTINCT FROM o.last_inspected_at);
    IF cardinality(v_signed) > 0 THEN
        UPDATE spectra s SET do_not_use_hash = s.science_hash
        WHERE s.target_name IN (SELECT t.target_name FROM targets t WHERE t.object_id = ANY (v_signed))
          AND s.do_not_use AND s.deploy_status = 'published'
          AND s.do_not_use_hash IS DISTINCT FROM s.science_hash
          AND (auth.uid() IS NULL OR s.program_slug = ANY (public.accessible_program_slugs()));
    END IF;

    -- The rule's own inputs: quality, sign-off (last_inspected_at, which
    -- stamp_reviewed_spectra turns into a fresh reviewed set — in the list so
    -- "mark as reviewed" recomputes too), the reviewed set, activity.
    PERFORM public.recompute_needs_review(COALESCE(ARRAY(
        SELECT n.object_id
        FROM old_rows o
        JOIN new_rows n ON n.object_id = o.object_id
        WHERE o.redshift_quality IS DISTINCT FROM n.redshift_quality
           OR o.last_inspected_at IS DISTINCT FROM n.last_inspected_at
           OR o.reviewed_spectrum_ids IS DISTINCT FROM n.reviewed_spectrum_ids
           OR o.is_active IS DISTINCT FROM n.is_active), '{}'::integer[]));
    RETURN NULL;
END;
$function$;

CREATE OR REPLACE FUNCTION public.recompute_needs_review_from_spectra()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
DECLARE
    v_ids integer[] := '{}';
BEGIN
    IF TG_OP = 'INSERT' THEN
        v_ids := COALESCE(ARRAY(
            SELECT DISTINCT t.object_id FROM new_rows n
            JOIN targets t ON t.target_name = n.target_name
            WHERE t.object_id IS NOT NULL), '{}'::integer[]);
    ELSIF TG_OP = 'DELETE' THEN
        v_ids := COALESCE(ARRAY(
            SELECT DISTINCT t.object_id FROM old_rows o
            JOIN targets t ON t.target_name = o.target_name
            WHERE t.object_id IS NOT NULL), '{}'::integer[]);
    ELSE
        -- A publication flip or a re-targeting changes an object's published
        -- member set. A new science hash, or the mark itself, matters on a
        -- spectrum marked do-not-use only.
        v_ids := COALESCE(ARRAY(
            SELECT DISTINCT t.object_id
            FROM old_rows o
            JOIN new_rows n ON n.spectrum_id = o.spectrum_id
            JOIN targets t ON t.target_name IN (o.target_name, n.target_name)
            WHERE t.object_id IS NOT NULL
              AND (o.deploy_status IS DISTINCT FROM n.deploy_status
                   OR o.target_name IS DISTINCT FROM n.target_name
                   OR ((o.do_not_use OR n.do_not_use)
                       AND (o.do_not_use, o.do_not_use_hash, o.science_hash)
                           IS DISTINCT FROM (n.do_not_use, n.do_not_use_hash, n.science_hash)))), '{}'::integer[]);
    END IF;
    PERFORM public.recompute_needs_review(v_ids);
    RETURN NULL;
END;
$function$;

CREATE OR REPLACE FUNCTION public.set_spectrum_exposure_flags()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SET search_path TO ''
  AS $function$
BEGIN
    NEW.has_stuck_shutter := jsonb_path_exists(NEW.exposures, '$[*].stuck[*]');
    NEW.has_bkg_override := jsonb_path_exists(NEW.exposures, '$[*] ? (@.bkg_override == true)');
    RETURN NEW;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."set_spectrum_exposure_flags"() FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.stamp_do_not_use()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
    NEW.do_not_use_note := NULLIF(btrim(NEW.do_not_use_note), '');
    IF NOT NEW.do_not_use THEN
        NEW.do_not_use_note := NULL;
        NEW.do_not_use_by := NULL;
        NEW.do_not_use_at := NULL;
        NEW.do_not_use_hash := NULL;
    ELSIF TG_OP = 'INSERT' THEN
        NEW.do_not_use_at := COALESCE(NEW.do_not_use_at, now());
        NEW.do_not_use_hash := COALESCE(NEW.do_not_use_hash, NEW.science_hash);
    ELSIF (NOT OLD.do_not_use OR OLD.do_not_use_note IS DISTINCT FROM NEW.do_not_use_note)
          AND OLD.do_not_use_at IS NOT DISTINCT FROM NEW.do_not_use_at THEN
        NEW.do_not_use_by := (SELECT COALESCE(p.full_name, p.username)
                              FROM user_profiles p WHERE p.user_id = auth.uid());
        NEW.do_not_use_at := now();
        NEW.do_not_use_hash := NEW.science_hash;
    END IF;
    RETURN NEW;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."stamp_do_not_use"() FROM PUBLIC, "anon";

ALTER TABLE "public"."spectra"
  ADD CONSTRAINT "spectra_do_not_use_note_check" CHECK ((length(do_not_use_note) <= 1000));

CREATE VIEW "catalog"."model_columns" AS  SELECT table_name,
    column_name,
    "position",
    type,
    unit,
    description,
    is_key,
    surfaces,
    value_labels,
    bit_labels
   FROM ( VALUES ('objects'::text,'object_id'::text,1,'int64'::text,NULL::text,'Numeric identifier: the key of this table. Other tables refer to it by object_id. Only valid within this catalog; not intended for long-term reference.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'object_name'::text,2,'string'::text,NULL::text,'Coordinate-based object name. spectra.object_name, line_fits.fit_object_name and lines.fit_object_name refer to it.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'field'::text,3,'string'::text,NULL::text,'Field the object is in.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'ra'::text,4,'float64'::text,'deg'::text,'Right ascension (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'dec'::text,5,'float64'::text,'deg'::text,'Declination (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'programs'::text,6,'list'::text,NULL::text,'CAMPFIRE programs with a spectrum of this object in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'observations'::text,7,'list'::text,NULL::text,'Observations with a spectrum of this object in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'gratings'::text,8,'list'::text,NULL::text,'Gratings of the object''s spectra in this catalog (see filters for the filter of each).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'filters'::text,9,'list'::text,NULL::text,'Filters of the object''s spectra in this catalog. Together with gratings: one grating observed with two filters shows once there and twice here.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'n_targets'::text,10,'int64'::text,NULL::text,'Number of targets (one per observation that placed a shutter on the object) with a spectrum in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'n_spectra'::text,11,'int64'::text,NULL::text,'Number of spectra of this object in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'max_snr'::text,12,'float64'::text,NULL::text,'Highest signal_to_noise among the object''s spectra in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'max_exposure_time'::text,13,'float64'::text,'s'::text,'Longest exposure_time among the object''s spectra in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'has_photometry'::text,14,'bool'::text,NULL::text,'Whether the object is matched to a source of a photometric catalog (see the photometry table).'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'photo_z'::text,15,'float64'::text,NULL::text,'Photometric redshift of the matched catalog source.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'photo_z_err_lo'::text,16,'float64'::text,NULL::text,'Lower uncertainty of photo_z.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'photo_z_err_hi'::text,17,'float64'::text,NULL::text,'Upper uncertainty of photo_z.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'redshift'::text,18,'float64'::text,NULL::text,'The object''s best available redshift: redshift_inspected when an inspector set one, else redshift_auto. Empty when redshift_quality is 1 (impossible to determine).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'redshift_quality'::text,19,'int64'::text,NULL::text,'Visual inspection grade of the redshift.'::text,false,ARRAY['catalog'::text, 'release'::text],'{"0": "not inspected", "1": "impossible to determine", "2": "tentative", "3": "probable", "4": "secure"}'::jsonb,NULL::jsonb), ('objects'::text,'redshift_source'::text,20,'string'::text,NULL::text,'Where the redshift comes from. A spectrum name (spectra.spectrum_name): it is that spectrum''s automatic redshift, and the spectrum is in this catalog. ''manual'': an inspector set it. ''external'': it comes from outside this catalog, likely proprietary spectra. Empty when the object has no redshift.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'redshift_inspected'::text,21,'float64'::text,NULL::text,'Redshift set at inspection (typed, or the automatic redshift accepted at inspection). Empty when not inspected.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'inspected_used_auto'::text,22,'bool'::text,NULL::text,'True when redshift_inspected is the automatic redshift (accepted at inspection), false when an inspector overrode it manually.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'redshift_auto'::text,23,'float64'::text,NULL::text,'Automatic redshift: the template-fit redshift of the object''s best spectrum (PRISM preferred, then the medium and high-resolution gratings; a grating redshift that agrees with the PRISM one replaces it).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'redshift_auto_spectrum_id'::text,24,'int64'::text,NULL::text,'Numeric identifier (spectra.spectrum_id) of the spectrum redshift_auto was taken from. Empty when that spectrum is not in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'last_inspected_at'::text,25,'timestamp'::text,NULL::text,'Time of the last inspection (UTC, ISO 8601).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'last_inspected_by'::text,26,'string'::text,NULL::text,'Name of the inspector at the last inspection.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'reviewed_spectrum_ids'::text,27,'list<int64>'::text,NULL::text,'Numeric identifiers (spectra.spectrum_id) of the spectra of this catalog that were available to the inspector at the last inspection.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'spectrum_id'::text,1,'int64'::text,NULL::text,'Numeric identifier: the key of this table. line_fits.spectrum_id and lines.spectrum_id refer to it. Only valid within this catalog; not intended for long-term reference.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'spectrum_name'::text,2,'string'::text,NULL::text,'Spectrum name: observation, grating, filter and MSA ID. files.spectrum_name, line_fits.spectrum_name and lines.spectrum_name refer to it.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'target_name'::text,3,'string'::text,NULL::text,'Target name: the observation and MSA ID.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'object_id'::text,4,'int64'::text,NULL::text,'Numeric identifier of the object this spectrum belongs to (objects.object_id). Empty if the target has no object.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'object_name'::text,5,'string'::text,NULL::text,'Name of that object (objects.object_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'program_slug'::text,6,'string'::text,NULL::text,'Program the spectrum comes from.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'observation'::text,7,'string'::text,NULL::text,'Observation the spectrum comes from.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'field'::text,8,'string'::text,NULL::text,'Field of the target.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'grating'::text,9,'string'::text,NULL::text,'NIRSpec disperser.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'filter'::text,10,'string'::text,NULL::text,'NIRSpec filter.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'mode'::text,11,'string'::text,NULL::text,'How the spectrum was taken: through an MSA slitlet, a fixed slit, or an aperture on an IFU cube (its file then carries the cube).'::text,false,ARRAY['catalog'::text, 'release'::text],'{"ifu": "aperture on an IFU cube", "msa": "MSA slitlet", "fixed_slit": "fixed slit"}'::jsonb,NULL::jsonb), ('spectra'::text,'signal_to_noise'::text,12,'float64'::text,NULL::text,'Peak signal-to-noise of the extracted 1D spectrum.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'exposure_time'::text,13,'float64'::text,'s'::text,'Effective exposure time (FITS keyword EFFEXPTM).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'redshift_auto'::text,14,'float64'::text,NULL::text,'Redshift derived from automatic template-fitting of this spectrum.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'chi2_min'::text,15,'float64'::text,NULL::text,'Chi-squared of the best template fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'confidence'::text,16,'float64'::text,NULL::text,'Confidence of the template-fit redshift.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'do_not_use'::text,17,'bool'::text,NULL::text,'Marked by an inspector as not to be used for measurements, for example because of contamination. Independent of the redshift quality of the object.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'wave_min'::text,18,'float64'::text,'um'::text,'Shortest wavelength with valid data.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'wave_max'::text,19,'float64'::text,'um'::text,'Longest wavelength with valid data.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'gap_min'::text,20,'float64'::text,'um'::text,'Short-wavelength edge of the gap between the two detectors. Empty if the spectrum has no gap.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'gap_max'::text,21,'float64'::text,'um'::text,'Long-wavelength edge of that gap.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'extraction'::text,22,'string'::text,NULL::text,'How the 1D spectrum was extracted: optimal (weighted by the spatial profile), boxcar-3px (the fallback where the optimal extraction failed), or aperture (IFU).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'has_stuck_shutter'::text,23,'bool'::text,NULL::text,'Whether a stuck closed shutter of the slitlet was masked in any of the exposures (the EXPOSURES table of the spec.fits lists them).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'has_bkg_override'::text,24,'bool'::text,NULL::text,'Whether the background exposures were chosen by hand for any of the exposures (the EXPOSURES table of the spec.fits lists them).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'date_obs'::text,25,'string'::text,NULL::text,'Date of the observation.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'reduced_at'::text,26,'timestamp'::text,NULL::text,'Time the spectrum was reduced (UTC).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'cfpipe_version'::text,27,'string'::text,NULL::text,'Version of the CAMPFIRE pipeline that reduced it.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'cal_version'::text,28,'string'::text,NULL::text,'Version of the calibration software (the jwst package for JWST data).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'crds_context'::text,29,'string'::text,NULL::text,'CRDS calibration context.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'file_size'::text,30,'int64'::text,'byte'::text,'Size of the spec.fits file.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'file_hash'::text,31,'string'::text,NULL::text,'sha256 of the spec.fits as reduced (including all header info).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'science_hash'::text,32,'string'::text,NULL::text,'sha256 of the science content within spec.fits (extensions with data, science-relevant header keywords).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'spectrum_id'::text,1,'int64'::text,NULL::text,'Numeric identifier of the fitted spectrum (spectra.spectrum_id): the key of this table.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'spectrum_name'::text,2,'string'::text,NULL::text,'Name of the fitted spectrum (spectra.spectrum_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'target_name'::text,3,'string'::text,NULL::text,'Target of the fitted spectrum (spectra.target_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'fit_object_name'::text,4,'string'::text,NULL::text,'Name of the object the redshift was taken from (objects.object_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'program_slug'::text,5,'string'::text,NULL::text,'Program the spectrum comes from.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'observation'::text,6,'string'::text,NULL::text,'Observation the spectrum comes from.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'grating'::text,7,'string'::text,NULL::text,'NIRSpec disperser.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'z_used'::text,8,'float64'::text,NULL::text,'Redshift the lines were fit at.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'z_source'::text,9,'string'::text,NULL::text,'Where z_used came from: ''inspected'' (the object''s redshift at the time) or ''auto'' (the spectrum''s template-fit redshift).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'z_quality'::text,10,'int64'::text,NULL::text,'Inspection grade of the object when the fit was made.'::text,false,ARRAY['catalog'::text, 'release'::text],'{"0": "not inspected", "1": "impossible to determine", "2": "tentative", "3": "probable", "4": "secure"}'::jsonb,NULL::jsonb), ('line_fits'::text,'z_fit'::text,11,'float64'::text,NULL::text,'Redshift from the global line velocity.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'z_fit_err'::text,12,'float64'::text,NULL::text,'Uncertainty of z_fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'dv'::text,13,'float64'::text,'km / s'::text,'Global velocity offset of the lines relative to z_used.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'dv_err'::text,14,'float64'::text,'km / s'::text,'Uncertainty of dv.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'sigma_v'::text,15,'float64'::text,'km / s'::text,'Global intrinsic velocity dispersion of the lines.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'sigma_v_err'::text,16,'float64'::text,'km / s'::text,'Uncertainty of sigma_v.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'kin_source'::text,17,'string'::text,NULL::text,'How the global kinematics were set: ''anchor'' (from the strongest line complexes), ''default'', or ''none''.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'n_lines'::text,18,'int64'::text,NULL::text,'Number of lines with a flux measurement.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'n_detected'::text,19,'int64'::text,NULL::text,'Number of lines above the detection threshold.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'n_broad'::text,20,'int64'::text,NULL::text,'Number of accepted broad components.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'chi2'::text,21,'float64'::text,NULL::text,'Chi-squared summed over the fitted windows.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'dof'::text,22,'int64'::text,NULL::text,'Degrees of freedom summed over the fitted windows.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'f_lsf'::text,23,'float64'::text,NULL::text,'Scale applied to the nominal resolution curve for the line-spread function.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'fit_version'::text,24,'string'::text,NULL::text,'Version of the line-fit algorithm.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'cfpipe_version'::text,25,'string'::text,NULL::text,'Version of the CAMPFIRE pipeline that made the fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'fitted_at'::text,26,'timestamp'::text,NULL::text,'Time of the fit (UTC).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'spectrum_hash'::text,27,'string'::text,NULL::text,'sha256 of the spectrum file the fit was made on.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'spectrum_science_hash'::text,28,'string'::text,NULL::text,'Science-content sha256 of that spectrum file.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'stale_redshift'::text,29,'bool'::text,NULL::text,'True when the object''s redshift or grade has changed since the fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'stale_spectrum'::text,30,'bool'::text,NULL::text,'True when the spectrum has been re-reduced since the fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'spectrum_id'::text,1,'int64'::text,NULL::text,'Numeric identifier of the fitted spectrum (spectra.spectrum_id, line_fits.spectrum_id).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'spectrum_name'::text,2,'string'::text,NULL::text,'Name of the fitted spectrum (spectra.spectrum_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'fit_object_name'::text,3,'string'::text,NULL::text,'Name of the object the fit''s redshift was taken from (objects.object_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'object_id'::text,4,'int64'::text,NULL::text,'Numeric identifier of the object the fitted spectrum belongs to (objects.object_id).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'line'::text,5,'string'::text,NULL::text,'Line name (e.g. OIII5007). A doublet total has its own name.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'label'::text,6,'string'::text,NULL::text,'Display label of the line.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'component'::text,7,'string'::text,NULL::text,'''narrow'', ''broad'' or ''doublet''.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'wave_rest'::text,8,'float64'::text,'Angstrom'::text,'Rest wavelength (vacuum).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'wave_obs'::text,9,'float64'::text,'um'::text,'Observed wavelength of the fitted line.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'flux'::text,10,'float64'::text,'erg / (s cm2)'::text,'Line flux.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'flux_err'::text,11,'float64'::text,'erg / (s cm2)'::text,'Uncertainty of flux.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'snr'::text,12,'float64'::text,NULL::text,'flux / flux_err.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'ew_rest'::text,13,'float64'::text,'Angstrom'::text,'Rest-frame equivalent width. Empty when the continuum is undetected (flags bit 128).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'ew_rest_err'::text,14,'float64'::text,'Angstrom'::text,'Uncertainty of ew_rest.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'cont'::text,15,'float64'::text,'erg / (s cm2 Angstrom)'::text,'Continuum flux density at the line.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'cont_err'::text,16,'float64'::text,'erg / (s cm2 Angstrom)'::text,'Uncertainty of cont.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'dv'::text,17,'float64'::text,'km / s'::text,'Velocity offset of the line relative to the fit''s z_used.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'dv_err'::text,18,'float64'::text,'km / s'::text,'Uncertainty of dv. Empty when dv was fixed.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'sigma_v'::text,19,'float64'::text,'km / s'::text,'Intrinsic velocity dispersion of the line.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'sigma_v_err'::text,20,'float64'::text,'km / s'::text,'Uncertainty of sigma_v. Empty when sigma_v was fixed.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'sigma_lsf_kms'::text,21,'float64'::text,'km / s'::text,'Instrumental dispersion (line-spread function) at the line.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'flags'::text,22,'int64'::text,NULL::text,'Bitmask describing how the line was fit (the bits are listed in model_columns and a release''s docs/data-model.md).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,'{"1": "tied: flux is ratio-tied to its doublet primary", "2": "blended: unresolved, folded into a blend primary; no flux of its own", "4": "blend: this line''s flux includes blended companions", "8": "edge: fit window truncated by the valid wavelength range", "16": "kin_global: velocity offset and width fixed to the spectrum''s global kinematics", "32": "kin_default: velocity offset and width fixed to defaults (no anchoring complex)", "64": "broad: a broad component was accepted on this line", "128": "no_continuum: continuum undetected at the line; no equivalent width", "256": "fit_failed: nonlinear refinement failed; the grid/linear solution is kept", "512": "masked: more than 30% of the window pixels were masked", "1024": "sigma_unresolved: intrinsic width not constrained by the line-spread function", "2048": "resolved: doublet total whose members were fit as separate components"}'::jsonb), ('lines'::text,'complex'::text,23,'int64'::text,NULL::text,'Index of the group of lines fitted together that this line belongs to, within its spectrum''s fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'blend_into'::text,24,'string'::text,NULL::text,'Name of the line this one is folded into when unresolved (flags bit 2).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'tied_to'::text,25,'string'::text,NULL::text,'Name of the line this one''s kinematics are tied to.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'members'::text,26,'list'::text,NULL::text,'For a doublet total: the two lines it was built from.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'chi2'::text,27,'float64'::text,NULL::text,'Chi-squared of the line''s complex (repeats on every line of the complex).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'dof'::text,28,'int64'::text,NULL::text,'Degrees of freedom of the line''s complex.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'npix'::text,29,'int64'::text,NULL::text,'Number of pixels in the line''s complex.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'match_id'::text,1,'int64'::text,NULL::text,'Match number: the key of this table.'::text,true,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'object_id'::text,2,'int64'::text,NULL::text,'Numeric identifier of the matched object (objects.object_id).'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'programs'::text,3,'list'::text,NULL::text,'CAMPFIRE programs with a spectrum of the object in this catalog.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'field'::text,4,'string'::text,NULL::text,'Field of the catalog.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'catalog_name'::text,5,'string'::text,NULL::text,'Name and version of the photometric catalog.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'catalog_id'::text,6,'string'::text,NULL::text,'Source identifier in that catalog.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'ra'::text,7,'float64'::text,'deg'::text,'Right ascension of the catalog source (ICRS).'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'dec'::text,8,'float64'::text,'deg'::text,'Declination of the catalog source (ICRS).'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'match_distance_arcsec'::text,9,'float64'::text,'arcsec'::text,'Separation between the object and the catalog source.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'photo_z'::text,10,'float64'::text,NULL::text,'Photometric redshift from the catalog.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'photo_z_err_lo'::text,11,'float64'::text,NULL::text,'Lower uncertainty of photo_z.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'photo_z_err_hi'::text,12,'float64'::text,NULL::text,'Upper uncertainty of photo_z.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'has_pz'::text,13,'bool'::text,NULL::text,'Whether the catalog provides a redshift probability distribution for the source.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'match_id'::text,1,'int64'::text,NULL::text,'Match number (catalog_matches.match_id).'::text,true,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'object_id'::text,2,'int64'::text,NULL::text,'Numeric identifier of the matched object (objects.object_id).'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'band'::text,3,'string'::text,NULL::text,'Band, as the catalog names it (photometry_bands.band).'::text,true,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'flux'::text,4,'float64'::text,'uJy'::text,'Flux density in the band. Empty where the catalog has no measurement.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'flux_err'::text,5,'float64'::text,'uJy'::text,'Uncertainty of flux.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'snr'::text,6,'float64'::text,NULL::text,'flux / flux_err; empty when flux_err is missing or not positive.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'mag'::text,7,'float64'::text,'mag(AB)'::text,'AB magnitude, 23.9 - 2.5 log10(flux / uJy); empty for a flux that is not positive.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry_bands'::text,'catalog_name'::text,1,'string'::text,NULL::text,'Photometric catalog, with its version (catalog_matches.catalog_name).'::text,true,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry_bands'::text,'band'::text,2,'string'::text,NULL::text,'Band (photometry.band).'::text,true,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry_bands'::text,'wav'::text,3,'float64'::text,'um'::text,'Effective wavelength of the band.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry_bands'::text,'wav_min'::text,4,'float64'::text,'um'::text,'Short-wavelength edge of the band.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry_bands'::text,'wav_max'::text,5,'float64'::text,'um'::text,'Long-wavelength edge of the band.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'program_slug'::text,1,'string'::text,NULL::text,'CAMPFIRE identifier of the program: the key of this table. spectra.program_slug and observations.program_slug refer to it.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'program_name'::text,2,'string'::text,NULL::text,'Name of the program.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'pi_name'::text,3,'string'::text,NULL::text,'Principal investigator(s) of the program.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'cycle'::text,4,'int64'::text,NULL::text,'JWST cycle of the program.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'jwst_program_ids'::text,5,'list<int64>'::text,NULL::text,'JWST program numbers (STScI) of the program''s observations in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'description'::text,6,'string'::text,NULL::text,'Short description of the program.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('observations'::text,'observation'::text,1,'string'::text,NULL::text,'CAMPFIRE identifier of the observation: the key of this table. spectra.observation refers to it.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('observations'::text,'program_slug'::text,2,'string'::text,NULL::text,'Program of the observation (programs.program_slug).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('observations'::text,'field'::text,3,'string'::text,NULL::text,'Field the observation is in.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('observations'::text,'jwst_program_id'::text,4,'int64'::text,NULL::text,'JWST program number (STScI) of the observation.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('observations'::text,'n_pointings'::text,5,'int64'::text,NULL::text,'Number of MSA pointings of the observation.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'observation'::text,1,'string'::text,NULL::text,'Observation the pointing belongs to (observations.observation).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'pointing_id'::text,2,'int64'::text,NULL::text,'Number of the pointing within its observation, from 1: with observation, the key of this table. Only valid within this catalog.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'msa_metadata_id'::text,3,'int64'::text,NULL::text,'MSA metadata ID of the mask configuration (MSAMETID; the smallest, when the pointing''s exposures carry several).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'msa_metadata_file'::text,4,'string'::text,NULL::text,'Name of the MSA metadata file of the mask (MSAMETFL).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'visit_ids'::text,5,'list'::text,NULL::text,'JWST visit identifiers of the pointing. Empty for a pointing recorded by its mask alone.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'jwst_program_id'::text,6,'int64'::text,NULL::text,'JWST program number (STScI) the pointing was observed under.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'jwst_observation_ids'::text,7,'list'::text,NULL::text,'JWST observation numbers of the pointing within its program.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'ra'::text,8,'float64'::text,'deg'::text,'Right ascension of the center of the MSA (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'dec'::text,9,'float64'::text,'deg'::text,'Declination of the center of the MSA (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'position_angle'::text,10,'float64'::text,'deg'::text,'Position angle of the aperture, east of north.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'gratings'::text,11,'list'::text,NULL::text,'Dispersers observed at the pointing.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'filters'::text,12,'list'::text,NULL::text,'Filters observed at the pointing.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'n_exposures'::text,13,'int64'::text,NULL::text,'Number of exposures taken at the pointing.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'n_dithers'::text,14,'int64'::text,NULL::text,'Number of dither (nod) positions.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'exposure_time'::text,15,'float64'::text,'s'::text,'Total exposure time of the pointing, all dispersers together.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'date_obs_start'::text,16,'string'::text,NULL::text,'UTC start of the first exposure (ISO 8601).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'date_obs_end'::text,17,'string'::text,NULL::text,'UTC start of the last exposure (ISO 8601).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'footprint'::text,18,'list<float64>'::text,'deg'::text,'Outline of the four MSA quadrants on the sky: 32 numbers, the right ascension and declination of the four corners of quadrant 1, then of quadrants 2, 3 and 4.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'shutter_id'::text,1,'int64'::text,NULL::text,'Numeric identifier: the key of this table. Only valid within this catalog.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'target_name'::text,2,'string'::text,NULL::text,'Target the aperture was placed for (spectra.target_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'observation'::text,3,'string'::text,NULL::text,'Observation of the target (observations.observation).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'field'::text,4,'string'::text,NULL::text,'Field of the observation.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'source_id'::text,5,'int64'::text,NULL::text,'Source number of the target in the MSA configuration.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'ra'::text,6,'float64'::text,'deg'::text,'Right ascension of the aperture center (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'dec'::text,7,'float64'::text,'deg'::text,'Declination of the aperture center (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'position_angle'::text,8,'float64'::text,'deg'::text,'Position angle of the aperture on the sky, east of north.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'shutter_idx'::text,9,'int64'::text,NULL::text,'Index of the shutter within its slitlet.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'dither_id'::text,10,'int64'::text,NULL::text,'Nod position the row belongs to.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'shutter_state'::text,11,'string'::text,NULL::text,'Role of the shutter.'::text,false,ARRAY['catalog'::text, 'release'::text],'{"open": "open, on sky", "field": "the field of view of an IFU cube", "source": "holds the target", "stuck_closed": "failed closed"}'::jsonb,NULL::jsonb), ('shutters'::text,'aperture_name'::text,12,'string'::text,NULL::text,'Aperture: MSA for a micro-shutter, IFU for an extraction aperture on an IFU cube, IFU_FOV for the field of the cube, else the fixed slit (for example S200A2).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'aperture_width_arcsec'::text,13,'float64'::text,'arcsec'::text,'Extent of the aperture across the slit (dispersion direction).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'aperture_height_arcsec'::text,14,'float64'::text,'arcsec'::text,'Extent of the aperture along the slit (spatial direction).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'shape'::text,15,'string'::text,NULL::text,'Shape of the aperture: a rectangle (a shutter, a fixed slit, the field of an IFU cube) or an ellipse (an extraction aperture on an IFU cube, whose diameters are aperture_height_arcsec along position_angle and aperture_width_arcsec across it).'::text,false,ARRAY['catalog'::text, 'release'::text],'{"rect": "rectangle", "ellipse": "ellipse"}'::jsonb,NULL::jsonb), ('files'::text,'path'::text,1,'string'::text,NULL::text,'Path of the file within the release: the key of this table.'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'url'::text,2,'string'::text,NULL::text,'Address the file downloads from, signed out. Empty while the release''s copy is not made.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'size_bytes'::text,3,'int64'::text,'byte'::text,'Size of the file as it downloads.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'sha256'::text,4,'string'::text,NULL::text,'sha256 (hex) of the file as it downloads. Empty for a compressed mosaic whose download checksum is not recorded.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'product_type'::text,5,'string'::text,NULL::text,'Kind of product (e.g. nirspec_spec: the spectrum FITS file; nirspec_lines: the line-fit FITS file; <instrument>_mosaic: a mosaic; <instrument>_mosaic_manifest: what a mosaic was built from).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'instrument'::text,6,'string'::text,NULL::text,'Instrument the file is from: nirspec, or the imaging instrument (nircam, miri, ...). Empty for a file of no instrument.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'spectrum_name'::text,7,'string'::text,NULL::text,'Name of the spectrum the file belongs to (spectra.spectrum_name). Empty for field-level files.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'program_slug'::text,8,'string'::text,NULL::text,'Program the file comes from. Empty for field-level files.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'field'::text,9,'string'::text,NULL::text,'Field of the file, for imaging products.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'component'::text,10,'string'::text,NULL::text,'Part of the release the file belongs to (nirspec, or <instrument>/<field> for an imaging instrument''s files of the field).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'science_hash'::text,11,'string'::text,NULL::text,'sha256 of the science content, for spectrum and line-fit FITS files (spectra.science_hash).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'stamped'::text,12,'bool'::text,NULL::text,'True when the file''s FITS header carries the release name (CMPFRDR); its bytes then differ from the file as reduced (spectra.file_hash) by that one header card.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'decompressed_sha256'::text,13,'string'::text,NULL::text,'sha256 (hex) of the file once decompressed, for a file stored gzipped (a mosaic): the hash fixed when the release was frozen, against which the decompressed file is verified. Empty for a file that is not stored gzipped.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'instrument'::text,1,'string'::text,NULL::text,'Instrument of the mosaic (nircam, miri, ...).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'telescope'::text,2,'string'::text,NULL::text,'Telescope the instrument is on (JWST, HST).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'field'::text,3,'string'::text,NULL::text,'Field of the mosaic.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'tile'::text,4,'string'::text,NULL::text,'Tile of the field the mosaic covers (''full'': the whole field).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'filter'::text,5,'string'::text,NULL::text,'Filter of the mosaic.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'pixel_scale'::text,6,'string'::text,NULL::text,'Pixel scale of the mosaic (e.g. 30mas).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'epoch'::text,7,'string'::text,NULL::text,'Epoch of a single-epoch mosaic. Empty for the mosaic of all epochs.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'sci_path'::text,8,'string'::text,NULL::text,'Path of the science image (in a release, files.path).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'err_path'::text,9,'string'::text,NULL::text,'Path of the uncertainty image (in a release, files.path).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'wht_path'::text,10,'string'::text,NULL::text,'Path of the weight image (in a release, files.path).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'srcmask_path'::text,11,'string'::text,NULL::text,'Path of the source mask (in a release, files.path).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'size_bytes'::text,12,'int64'::text,'byte'::text,'Size of the mosaic''s files together, as they download.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'instrument'::text,1,'string'::text,NULL::text,'Instrument of the mosaic (mosaics.instrument).'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'field'::text,2,'string'::text,NULL::text,'Field of the mosaic (mosaics.field).'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'tile'::text,3,'string'::text,NULL::text,'Tile of the mosaic (mosaics.tile).'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'filter'::text,4,'string'::text,NULL::text,'Filter of the mosaic (mosaics.filter).'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'pixel_scale'::text,5,'string'::text,NULL::text,'Pixel scale of the mosaic (mosaics.pixel_scale).'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'epoch'::text,6,'string'::text,NULL::text,'Epoch of the mosaic (mosaics.epoch). Empty for the mosaic of all epochs.'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'exposure'::text,7,'string'::text,NULL::text,'File name of the calibrated exposure that was drizzled into the mosaic.'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'visit'::text,8,'string'::text,NULL::text,'Visit of the exposure (for JWST, the first part of its name: program, observation, visit). Empty when the telescope has no such unit.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'detector'::text,9,'string'::text,NULL::text,'Detector of the exposure.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'date_obs'::text,10,'string'::text,NULL::text,'Date of the exposure (UTC), from its header.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'program_id'::text,11,'string'::text,NULL::text,'Program of the exposure as its archive numbers it (a JWST or HST program ID), from its header.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'calibration_software_version'::text,12,'string'::text,NULL::text,'Version of the observatory''s calibration software the exposure was processed with.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'calibration_context'::text,13,'string'::text,NULL::text,'Reference-file context the exposure was calibrated with (for JWST, the CRDS context). Empty when the calibration records none.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'mosaic_pipeline_version'::text,14,'string'::text,NULL::text,'CAMPFIRE pipeline version that built the mosaic.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'manifest_path'::text,15,'string'::text,NULL::text,'Path of the mosaic''s manifest file, which holds the full record (files.path).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'field'::text,1,'string'::text,NULL::text,'Field name: the key of this table. mosaics.field refers to it.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'display_name'::text,2,'string'::text,NULL::text,'Display name of the field.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'ra'::text,3,'float64'::text,'deg'::text,'Right ascension of the field center (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'dec'::text,4,'float64'::text,'deg'::text,'Declination of the field center (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'filters'::text,5,'list'::text,NULL::text,'Filters of the field''s mosaics.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'tiles'::text,6,'list'::text,NULL::text,'Tiles of the field (mosaics.tile).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'epochs'::text,7,'list'::text,NULL::text,'Epochs of the field (mosaics.epoch).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'jwst_program_ids'::text,8,'list<int64>'::text,NULL::text,'JWST program numbers (STScI) of the field''s imaging.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'hst_program_ids'::text,9,'list<int64>'::text,NULL::text,'HST proposal numbers (STScI) of the field''s imaging.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'roman_program_ids'::text,10,'list<int64>'::text,NULL::text,'Roman program numbers of the field''s imaging.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'coverage_area_arcmin2'::text,11,'float64'::text,'arcmin2'::text,'Area of the sky the field''s mosaics cover.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb)) v(table_name, column_name, "position", type, unit, description, is_key, surfaces, value_labels, bit_labels);

CREATE VIEW "catalog"."model_version" AS  SELECT major,
    minor
   FROM ( VALUES (3,0)) v(major, minor);

CREATE VIEW "catalog"."spectra" WITH (security_barrier=true) AS  SELECT s.spectrum_id,
    s.spectrum_name,
    s.target_name,
    o.object_id,
    o.object_name,
    s.program_slug,
    s.observation,
    t.field,
    s.grating,
    s.filter,
    s.mode,
    s.signal_to_noise,
    s.exposure_time,
    s.redshift_auto,
    s.chi2_min,
    s.confidence,
    s.do_not_use,
    s.wave_min,
    s.wave_max,
    s.gap_min,
    s.gap_max,
    s.extraction,
    s.has_stuck_shutter,
    s.has_bkg_override,
    s.date_obs,
    s.reduced_at,
    s.cfpipe_version,
    s.cal_version,
    s.crds_context,
    s.file_size,
    s.file_hash,
    s.science_hash
   FROM ((public.spectra s
     JOIN public.targets t ON ((t.target_name = s.target_name)))
     LEFT JOIN public.objects o ON (((o.object_id = t.object_id) AND o.is_public AND o.is_active AND o.has_published_spectrum)))
  WHERE (s.is_public AND (s.deploy_status = 'published'::text));

CREATE INDEX idx_dr_spectra_tag_do_not_use ON public.dr_spectra USING btree (TAG, target_name)
  WHERE do_not_use;

CREATE INDEX idx_spectra_do_not_use ON public.spectra USING btree (target_name)
  WHERE do_not_use;

CREATE TRIGGER bump_spectra_updated_at_trigger
  BEFORE UPDATE OF do_not_use,
    wave_min,
    wave_max,
    gap_min,
    gap_max,
    extraction,
    exposures,
    redshift_auto, signal_to_noise, thumbnail_svg_fnu, thumbnail_svg_flambda, fits_path, file_hash, science_hash, chi2_min, confidence, deploy_status, filter ON public.spectra
  FOR EACH ROW
  EXECUTE FUNCTION public.bump_spectra_updated_at();

CREATE TRIGGER enforce_spectra_user_update_scope_trigger
  BEFORE UPDATE ON public.spectra
  FOR EACH ROW
  EXECUTE FUNCTION public.enforce_spectra_user_update_scope();

CREATE TRIGGER set_spectrum_exposure_flags_trigger
  BEFORE INSERT OR UPDATE OF exposures, has_stuck_shutter, has_bkg_override ON public.spectra
  FOR EACH ROW
  EXECUTE FUNCTION public.set_spectrum_exposure_flags();

CREATE TRIGGER stamp_do_not_use_trigger
  BEFORE INSERT OR UPDATE OF do_not_use, do_not_use_note ON public.spectra
  FOR EACH ROW
  EXECUTE FUNCTION public.stamp_do_not_use();

CREATE TRIGGER track_spectrum_mark_changes
  AFTER UPDATE OF do_not_use ON public.spectra
  FOR EACH ROW
  EXECUTE FUNCTION public.log_spectrum_mark_changes();

CREATE POLICY "update_spectra_mark_by_access" ON "public"."spectra"
  FOR UPDATE
  TO "authenticated"
  USING
    ((( SELECT public.can_inspect() AS can_inspect) AND (program_slug = ANY (( SELECT public.accessible_program_slugs() AS accessible_program_slugs)::text[])) AND ((deploy_status =
    'published'::text) OR ( SELECT public.is_admin() AS is_admin))))
  WITH
    CHECK
    ((( SELECT public.can_inspect() AS can_inspect) AND (program_slug = ANY (( SELECT public.accessible_program_slugs() AS accessible_program_slugs)::text[])) AND ((deploy_status =
    'published'::text) OR ( SELECT public.is_admin() AS is_admin))));

COMMENT ON COLUMN "public"."spectra"."do_not_use" IS 'Set by an inspector: do not use this spectrum for measurements. Independent of the object''s redshift quality.';

COMMENT ON COLUMN "public"."spectra"."do_not_use_hash" IS 'science_hash the mark was set or last confirmed on; the object needs review once science_hash differs (recompute_needs_review).';

COMMENT ON COLUMN "public"."spectra"."dq_flags" IS 'Retired: the data-quality flags set before do_not_use. Neither read nor written.';

COMMENT ON COLUMN "public"."spectra"."exposures" IS 'The exposures combined in the spectrum, from the EXPOSURES table of its spec.fits: [{name, exptime, bkg (exposure numbers subtracted as background, [] = left out, null = not recorded), bkg_override, stuck (shutters masked as stuck closed)}].';

COMMENT ON VIEW "catalog"."model_columns" IS 'The columns of the data model''s tables, in table order: type, unit, description, whether the column is part of the key, its surfaces, and the labels of an enumeration or a bitmask. A wide table''s per-band columns are one template row each (<band>_<field>).';

COMMENT ON VIEW "catalog"."model_version" IS 'Version of the live catalog''s tables as (major, minor): the same as public.catalog_model_version().';

COMMENT ON VIEW "catalog"."spectra" IS 'One row per spectrum: one target observed with one grating in one observation.';

GRANT EXECUTE ON FUNCTION "public"."enforce_spectra_user_update_scope"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."enforce_spectra_user_update_scope"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."enforce_spectra_user_update_scope"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."enforce_spectra_user_update_scope"() TO "service_role";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_csv_export_spectra"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
    precision,
    double precision,
    boolean,
    integer[],
    text,
    text,
    boolean,
    boolean,
    boolean,
    text,
    text,
    uuid,
    double precision,
    double precision,
    double precision,
    boolean,
    text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], integer, integer)
  TO "authenticated";

REVOKE ALL
  ON FUNCTION
    "public"."get_csv_export_spectra"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
    precision,
    double precision,
    boolean,
    integer[],
    text,
    text,
    boolean,
    boolean,
    boolean,
    text,
    text,
    uuid,
    double precision,
    double precision,
    double precision,
    boolean,
    text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], integer, integer)
  FROM "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_csv_export_spectra"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
    precision,
    double precision,
    boolean,
    integer[],
    text,
    text,
    boolean,
    boolean,
    boolean,
    text,
    text,
    uuid,
    double precision,
    double precision,
    double precision,
    boolean,
    text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], integer, integer)
  TO "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_csv_export_spectra"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
    precision,
    double precision,
    boolean,
    integer[],
    text,
    text,
    boolean,
    boolean,
    boolean,
    text,
    text,
    uuid,
    double precision,
    double precision,
    double precision,
    boolean,
    text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], integer, integer)
  TO "service_role";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_filtered_spectra_paginated"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision,
    double precision,
    double precision,
    boolean,
    integer[],
    text,
    text,
    boolean,
    boolean,
    boolean,
    text,
    text,
    uuid,
    double precision,
    double precision,
    double precision,
    text,
    text,
    integer,
    integer,
    boolean,
    boolean,
    text,
    double precision,
    double precision,
    boolean, text, double precision, double precision, double precision, double precision, boolean, text, double precision, text[], integer[], jsonb, jsonb, boolean)
  TO "authenticated";

REVOKE ALL
  ON FUNCTION
    "public"."get_filtered_spectra_paginated"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision,
    double precision,
    double precision,
    boolean,
    integer[],
    text,
    text,
    boolean,
    boolean,
    boolean,
    text,
    text,
    uuid,
    double precision,
    double precision,
    double precision,
    text,
    text,
    integer,
    integer,
    boolean,
    boolean,
    text,
    double precision,
    double precision,
    boolean, text, double precision, double precision, double precision, double precision, boolean, text, double precision, text[], integer[], jsonb, jsonb, boolean)
  FROM "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_filtered_spectra_paginated"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision,
    double precision,
    double precision,
    boolean,
    integer[],
    text,
    text,
    boolean,
    boolean,
    boolean,
    text,
    text,
    uuid,
    double precision,
    double precision,
    double precision,
    text,
    text,
    integer,
    integer,
    boolean,
    boolean,
    text,
    double precision,
    double precision,
    boolean, text, double precision, double precision, double precision, double precision, boolean, text, double precision, text[], integer[], jsonb, jsonb, boolean)
  TO "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_filtered_spectra_paginated"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision,
    double precision,
    double precision,
    boolean,
    integer[],
    text,
    text,
    boolean,
    boolean,
    boolean,
    text,
    text,
    uuid,
    double precision,
    double precision,
    double precision,
    text,
    text,
    integer,
    integer,
    boolean,
    boolean,
    text,
    double precision,
    double precision,
    boolean, text, double precision, double precision, double precision, double precision, boolean, text, double precision, text[], integer[], jsonb, jsonb, boolean)
  TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."log_spectrum_mark_changes"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."log_spectrum_mark_changes"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."log_spectrum_mark_changes"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."log_spectrum_mark_changes"() TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."set_spectrum_exposure_flags"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."set_spectrum_exposure_flags"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."set_spectrum_exposure_flags"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."set_spectrum_exposure_flags"() TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."stamp_do_not_use"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."stamp_do_not_use"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."stamp_do_not_use"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."stamp_do_not_use"() TO "service_role";

GRANT SELECT ON TABLE "catalog"."model_columns" TO "anon", "authenticated", "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."model_version" TO "anon", "authenticated", "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."spectra" TO "campfire_reader", "service_role";

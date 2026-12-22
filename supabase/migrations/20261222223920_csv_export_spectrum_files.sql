SET lock_timeout = '5s';
SET statement_timeout = '60s';

SET local check_function_bodies = off;

DROP FUNCTION
  "public"."get_csv_export_objects"(text[], text[], text[], text[], text, integer[], double precision, double precision, double precision, double precision, double precision,
  double precision,
  text,
  boolean,
  boolean,
  integer[],
  text,
  double precision,
  double precision,
  double precision,
  boolean,
  double precision,
  double precision,
  text,
  text,
  uuid,
  boolean, text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], text, integer);

CREATE OR REPLACE FUNCTION public.get_csv_export_objects (
  p_program_slugs         text[],
  p_filter_programs       text[]           DEFAULT NULL::text[],
  p_fields                text[]           DEFAULT NULL::text[],
  p_gratings              text[]           DEFAULT NULL::text[],
  p_gratings_mode         text             DEFAULT 'any'::text,
  p_redshift_quality      integer[]        DEFAULT NULL::integer[],
  p_redshift_min          double precision DEFAULT NULL::double precision,
  p_redshift_max          double precision DEFAULT NULL::double precision,
  p_max_snr_min           double precision DEFAULT NULL::double precision,
  p_max_snr_max           double precision DEFAULT NULL::double precision,
  p_max_exposure_time_min double precision DEFAULT NULL::double precision,
  p_max_exposure_time_max double precision DEFAULT NULL::double precision,
  p_search                text             DEFAULT NULL::text,
  p_inspected_only        boolean          DEFAULT NULL::boolean,
  p_needs_review          boolean          DEFAULT NULL::boolean,
  p_list_ids              integer[]        DEFAULT NULL::integer[],
  p_list_ids_mode         text             DEFAULT 'any'::text,
  p_coord_ra              double precision DEFAULT NULL::double precision,
  p_coord_dec             double precision DEFAULT NULL::double precision,
  p_radius_degrees        double precision DEFAULT NULL::double precision,
  p_has_photometry        boolean          DEFAULT NULL::boolean,
  p_photo_z_min           double precision DEFAULT NULL::double precision,
  p_photo_z_max           double precision DEFAULT NULL::double precision,
  p_comment_search        text             DEFAULT NULL::text,
  p_comment_search_scope  text             DEFAULT NULL::text,
  p_comment_user_id       uuid             DEFAULT NULL::uuid,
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
  p_object_ids            integer[]        DEFAULT NULL::integer[],
  p_after_object_name     text             DEFAULT NULL::text,
  p_page_size             integer          DEFAULT 5000
)
  RETURNS TABLE (
    object_name         text,
    field               text,
    ra                  double precision,
    "dec"               double precision,
    redshift            numeric,
    redshift_quality    integer,
    redshift_inspected  numeric,
    redshift_auto       double precision,
    last_inspected_at   timestamp with time zone,
    last_inspected_by   text,
    last_data_change_at timestamp with time zone,
    needs_review        boolean,
    version             integer,
    n_targets           integer,
    n_spectra           integer,
    programs            text,
    gratings            text,
    max_snr             double precision,
    max_exposure_time   double precision,
    member_target_names text,
    distance            double precision,
    lists               text,
    has_photometry      boolean,
    photo_z             double precision,
    photo_z_err_lo      double precision,
    photo_z_err_hi      double precision,
    photometry          jsonb,
    line_snr            double precision,
    band_mag            double precision,
    band_snr            double precision,
    line_columns        jsonb,
    band_columns        jsonb,
    spectrum_files      text
  )
  LANGUAGE plpgsql
  STABLE
  SET plan_cache_mode TO 'force_custom_plan'
  SET jit TO 'off'
  SET statement_timeout TO '120s'
  SET extra_float_digits TO '1'
  AS $function$
DECLARE
  v_line_object_ids INTEGER[];
  v_band_object_ids INTEGER[];
  v_filtered_program_slugs TEXT[];
  v_coord_search_active BOOLEAN;
  v_comment_search_active BOOLEAN;
  v_grating_filter_active BOOLEAN;
  v_scoped_filter BOOLEAN;
  v_scoped_sort BOOLEAN;
  v_exceptions public.object_scoped_values[];
  v_exception_ids INTEGER[];
  v_grating_candidates INTEGER[];
  v_program_candidates INTEGER[];
  v_gratings_mode TEXT;
  v_list_filter_active BOOLEAN;
  v_list_ids_mode TEXT;
  v_page_size INTEGER;
BEGIN
  v_coord_search_active := (p_coord_ra IS NOT NULL AND p_coord_dec IS NOT NULL AND p_radius_degrees IS NOT NULL);
  v_comment_search_active := (
    p_comment_search IS NOT NULL
    AND p_comment_search != ''
    AND p_comment_search_scope IN ('just_me', 'everyone')
  );
  v_grating_filter_active := (p_gratings IS NOT NULL AND array_length(p_gratings, 1) > 0);
  v_gratings_mode := COALESCE(p_gratings_mode, 'any');
  IF v_gratings_mode NOT IN ('any', 'all', 'none') THEN v_gratings_mode := 'any'; END IF;
  v_list_filter_active := (p_list_ids IS NOT NULL AND array_length(p_list_ids, 1) > 0);
  v_list_ids_mode := COALESCE(p_list_ids_mode, 'any');
  IF v_list_ids_mode NOT IN ('any', 'all', 'none') THEN v_list_ids_mode := 'any'; END IF;
  v_page_size := LEAST(GREATEST(COALESCE(p_page_size, 5000), 1), 10000);

  -- Emission-line filter: the viewer-visible object set with a measurement of
  -- p_line in the S/N bounds, materialized once per call (see
  -- objects_matching_line_filter for the invariants).
  IF p_line IS NOT NULL THEN
    v_line_object_ids := ARRAY(SELECT public.objects_matching_line_filter(
      p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false),
      p_program_slugs, p_include_unpublished));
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
    SELECT ARRAY(SELECT unnest(p_program_slugs) INTERSECT SELECT unnest(p_filter_programs)) INTO v_filtered_program_slugs;
  ELSE v_filtered_program_slugs := p_program_slugs; END IF;
  IF v_filtered_program_slugs IS NULL OR array_length(v_filtered_program_slugs, 1) IS NULL THEN RETURN; END IF;




  -- The viewer's exceptions (object_aggregate_exceptions), computed once
  -- for every statement of the call and only when a filter or the sort
  -- reads an aggregate column; otherwise the statements read the stored
  -- columns and the page shows the viewer's values per row.
  v_scoped_filter := v_grating_filter_active OR false
    OR COALESCE(array_length(p_filter_programs, 1), 0) > 0
    OR p_max_snr_min IS NOT NULL OR p_max_snr_max IS NOT NULL
    OR p_max_exposure_time_min IS NOT NULL OR p_max_exposure_time_max IS NOT NULL
    OR p_search IS NOT NULL;
  v_scoped_sort := false;
  IF v_scoped_filter OR v_scoped_sort THEN
    v_exceptions := ARRAY(SELECT ROW(e.*)::public.object_scoped_values
                          FROM public.object_aggregate_exceptions(p_program_slugs, p_include_unpublished) e);
    v_exception_ids := ARRAY(SELECT (e).object_id FROM unnest(v_exceptions) e);
  END IF;
  -- Candidates for the monotone filters: every object outside the
  -- exceptions whose values can match is in the spectra / targets-side set
  -- (a superset of the viewer's, members of p_program_slugs); exceptions are
  -- always candidates. The exact test on the viewer's values
  -- (objects_scoped_with) runs on these only.
  IF v_grating_filter_active AND v_gratings_mode <> 'none' THEN
    v_grating_candidates := ARRAY(SELECT public.objects_matching_grating_filter(p_gratings, v_gratings_mode, p_program_slugs, p_include_unpublished));
  END IF;
  IF COALESCE(array_length(p_filter_programs, 1), 0) > 0 THEN
    v_program_candidates := ARRAY(SELECT DISTINCT t.object_id FROM public.targets t
                                  WHERE t.program_slug = ANY(v_filtered_program_slugs) AND t.object_id IS NOT NULL);
  END IF;
  RETURN QUERY
  -- Issue #490: page-first evaluation. The previous shape ran the per-row
  -- laterals (object_scoped_aggregates, photometry) for every row that passed
  -- the cheap filters — before the LIMIT — and the member_targets /
  -- visible_lists CTEs aggregated over the whole catalog, so per-page cost
  -- scaled with catalog size instead of page size. Select the page of ids
  -- first (cheap objects-only filters + keyset + LIMIT), then join the
  -- expensive work against just that page. MATERIALIZED fences the page so
  -- the planner can't push the laterals back under the LIMIT.
  WITH page_objects AS MATERIALIZED (
    SELECT o.object_id, o.object_name, o.field, o.ra, o.dec,
      o.redshift, o.redshift_quality,
      o.redshift_inspected, o.redshift_auto,
      o.last_inspected_at, o.last_inspected_by,
      o.last_data_change_at, o.needs_review, o.version,
      CASE WHEN v_coord_search_active THEN
        2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) + COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) * POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2))))
      ELSE NULL END AS distance,
      o.has_photometry, o.photo_z, o.photo_z_err_lo, o.photo_z_err_hi
    FROM public.objects_scoped_with(p_program_slugs, p_include_unpublished, v_exceptions, v_exception_ids) o
    WHERE (p_filter_programs IS NULL OR array_length(p_filter_programs, 1) IS NULL
           OR o.programs && v_filtered_program_slugs)
      -- candidate ids for the monotone filters (an id test, which RLS lets use
      -- the primary key; the array tests on objects cannot use their GIN
      -- indexes under RLS, && not being leakproof). aggregates_scoped is a
      -- constant per arm of objects_scoped_with, so the exceptions' arm drops
      -- the test and the stored arm keeps only the id test.
      AND (NOT v_grating_filter_active OR v_gratings_mode = 'none' OR (o.aggregates_scoped OR o.object_id = ANY(v_grating_candidates)))
      AND (COALESCE(array_length(p_filter_programs, 1), 0) = 0 OR (o.aggregates_scoped OR o.object_id = ANY(v_program_candidates)))
      AND o.is_active = true
      AND (p_include_unpublished OR o.has_published_spectrum)
      AND (p_fields IS NULL OR array_length(p_fields, 1) IS NULL OR o.field = ANY(p_fields))
      AND (
        NOT v_grating_filter_active
        -- the viewer's gratings (objects_scoped): published spectra of the
        -- programs they read, never a hidden sibling's
        OR (v_gratings_mode = 'any' AND o.gratings && p_gratings)
        OR (v_gratings_mode = 'all' AND o.gratings @> p_gratings)
        OR (v_gratings_mode = 'none' AND NOT o.gratings && p_gratings)
      )
      AND (p_redshift_quality IS NULL OR array_length(p_redshift_quality, 1) IS NULL OR o.redshift_quality = ANY(p_redshift_quality))
      AND (p_redshift_min IS NULL OR o.redshift >= p_redshift_min)
      AND (p_redshift_max IS NULL OR o.redshift <= p_redshift_max)
      AND (p_max_snr_min IS NULL OR o.max_snr >= p_max_snr_min)
      AND (p_max_snr_max IS NULL OR o.max_snr <= p_max_snr_max)
      AND (p_max_exposure_time_min IS NULL OR o.max_exposure_time >= p_max_exposure_time_min)
      AND (p_max_exposure_time_max IS NULL OR o.max_exposure_time <= p_max_exposure_time_max)
      AND (p_line IS NULL OR o.object_id = ANY(v_line_object_ids))
      AND (p_band IS NULL OR o.object_id = ANY(v_band_object_ids))
      AND (p_object_ids IS NULL OR o.object_id = ANY(p_object_ids))
      -- keyset: object_name is UNIQUE and the page's only order
      AND (p_after_object_name IS NULL OR o.object_name > p_after_object_name)
      -- the viewer's search blob (an exception's is its own, objects_scoped_with)
      AND (p_search IS NULL OR o.search_text ILIKE '%' || p_search || '%')
      AND (p_inspected_only IS NULL OR (p_inspected_only = TRUE AND o.redshift_quality > 0) OR (p_inspected_only = FALSE AND o.redshift_quality = 0))
      AND (p_needs_review IS NULL
        -- P3: the maintained badge flag (docs/design-needs-review.md), indexed
        OR o.needs_review = p_needs_review)
      AND (NOT v_coord_search_active OR (
        -- #527: RA box widened by 1/cos(dec); a cone that reaches a pole spans
        -- every RA, so the RA bound is dropped there (the box is only the index
        -- pre-filter; the Haversine cut below decides membership either way).
        (ABS(p_coord_dec) + p_radius_degrees >= 90
         OR o.ra BETWEEN (p_coord_ra - p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6))
                    AND (p_coord_ra + p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6)))
        AND o.dec BETWEEN (p_coord_dec - p_radius_degrees) AND (p_coord_dec + p_radius_degrees)
        -- Exact haversine cut lives inside the page selection (it used to be a
        -- post-CTE distance_filtered pass) so the LIMIT counts only surviving
        -- rows and the keyset cursor stays correct.
        AND 2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) + COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) * POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2)))) <= p_radius_degrees
      ))
      AND (
        NOT v_list_filter_active
        OR (v_list_ids_mode = 'any' AND o.object_id IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
        OR (v_list_ids_mode = 'all' AND (
            SELECT COUNT(DISTINCT olm.list_id) FROM object_list_members olm
            WHERE olm.object_id = o.object_id AND olm.list_id = ANY(p_list_ids)
        ) = (SELECT COUNT(DISTINCT __list_id) FROM unnest(p_list_ids) __list_id))
        OR (v_list_ids_mode = 'none' AND o.object_id NOT IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
      )
      AND (p_has_photometry IS NULL OR o.has_photometry = p_has_photometry)
      AND (p_photo_z_min IS NULL OR o.photo_z >= p_photo_z_min)
      AND (p_photo_z_max IS NULL OR o.photo_z <= p_photo_z_max)
      AND (
        NOT v_comment_search_active
        -- Uncorrelated semijoin; see get_filtered_objects_paginated for rationale.
        OR o.object_id IN (
          SELECT c.object_id FROM comments c
          WHERE c.object_id IS NOT NULL
            AND c.is_deleted = false
            AND c.content ILIKE '%' || p_comment_search || '%'
            AND (
              p_comment_search_scope = 'everyone'
              OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
            )
          UNION
          SELECT t.object_id FROM comments c
          JOIN public.targets t ON t.target_id = c.target_id
          WHERE c.target_id IS NOT NULL
            AND c.is_deleted = false
            AND c.content ILIKE '%' || p_comment_search || '%'
            AND (
              p_comment_search_scope = 'everyone'
              OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
            )
        )
      )
    ORDER BY o.object_name ASC
    LIMIT v_page_size
  )
  -- Then each display column of the page row is a per-row lookup on a key
  -- (the #619 plan shape, see object_line_values): member targets on
  -- targets.object_id, lists on object_list_members.object_id, the bands on
  -- the newest cross-match, Line S/N / Mag on lines (object_id, line) and
  -- photometry (object_id, band). Joining whole-catalog sets instead (CTEs,
  -- the object_*_values helpers) let the planner pick nested loops that
  -- rescanned the set once per page row: a band-filtered page took 27 s. A
  -- per-row call of a function that runs its own query (bands_jsonb_of) is
  -- no better: its RLS init plans re-run per call, 1.3 ms a row. Written
  -- inline, every lookup is one query, so RLS evaluates once per statement.
  --
  -- The Line S/N and Mag lookups apply the scope of object_line_values /
  -- object_band_values: the explicit scope (p_program_slugs, published,
  -- stale) here, and the tables' RLS for the caller's access, which
  -- is the predicate those SECURITY DEFINER helpers copy as their gate 2. The
  -- windows are the same HAVING on the same aggregates, so a cell never
  -- shows a value outside the window that admitted the row.
  SELECT po.object_name, po.field, po.ra, po.dec,
    po.redshift, po.redshift_quality,
    po.redshift_inspected, po.redshift_auto,
    po.last_inspected_at, po.last_inspected_by,
    po.last_data_change_at, po.needs_review, po.version,
    -- Aggregates scoped to accessible (+ filtered) programs so mixed-program
    -- objects don't export proprietary member metadata. See
    -- object_scoped_aggregates().
    sa.n_targets, sa.n_spectra,
    array_to_string(sa.programs, ';') AS programs,
    array_to_string(sa.gratings, ';') AS gratings,
    sa.max_snr, sa.max_exposure_time,
    mt.member_target_names, po.distance, vl.lists,
    po.has_photometry, po.photo_z, po.photo_z_err_lo, po.photo_z_err_hi,
    phot.photometry,
    lv.snr AS line_snr,
    bv.mag AS band_mag,
    bv.snr AS band_snr,
    lc.line_columns,
    bc.band_columns,
    sf.spectrum_files
  FROM page_objects po
  LEFT JOIN LATERAL public.object_scoped_aggregates(po.object_id, v_filtered_program_slugs, p_include_unpublished) sa ON true
  LEFT JOIN LATERAL (
    SELECT string_agg(t.target_name, ';' ORDER BY t.target_name) AS member_target_names
    FROM public.targets t
    WHERE t.object_id = po.object_id AND t.program_slug = ANY(v_filtered_program_slugs)
  ) mt ON true
  -- the spectra n_spectra counts: same programs, same publication scope
  LEFT JOIN LATERAL (
    SELECT string_agg(f.name, ';' ORDER BY f.name) AS spectrum_files
    FROM public.targets t
    JOIN public.spectra s ON s.target_name = t.target_name
    CROSS JOIN LATERAL (SELECT regexp_replace(s.fits_path, '^.*/', '') AS name) f
    WHERE t.object_id = po.object_id AND t.program_slug = ANY(v_filtered_program_slugs)
      AND (p_include_unpublished OR s.deploy_status = 'published')
  ) sf ON true
  LEFT JOIN LATERAL (
    SELECT string_agg(ol.slug, ';' ORDER BY ol.slug) AS lists
    FROM object_list_members olm
    JOIN object_lists ol ON ol.id = olm.list_id
    WHERE olm.object_id = po.object_id
      AND (ol.created_by = auth.uid() OR ol.visibility IN ('public_read', 'public_edit')
           OR ol.id IN (SELECT list_id FROM object_list_shares WHERE user_id = auth.uid()))
  ) vl ON true
  -- the newest cross-match's bands, in bands_jsonb_of's shape
  LEFT JOIN LATERAL (
    SELECT jsonb_build_object(
             'flux_unit', 'uJy',
             'bands', COALESCE(jsonb_object_agg(b.band,
                        jsonb_build_object('flux', b.flux, 'flux_err', b.flux_err, 'snr', b.snr, 'mag', b.mag)
                        || CASE WHEN b.wav IS NULL THEN '{}'::jsonb
                                ELSE jsonb_build_object('wav', b.wav, 'wav_min', b.wav_min, 'wav_max', b.wav_max) END)
                      FILTER (WHERE b.band IS NOT NULL),
                      '{}'::jsonb)) AS photometry
    FROM (SELECT op.match_id FROM public.catalog_matches op
          WHERE op.object_id = po.object_id ORDER BY op.updated_at DESC LIMIT 1) m
    LEFT JOIN public.photometry b ON b.match_id = m.match_id
    GROUP BY m.match_id
  ) phot ON true
  -- 'Line S/N': the best S/N over the object's fits of p_line
  LEFT JOIN LATERAL (
    SELECT max(l.snr) AS snr
    FROM public.lines l
    CROSS JOIN LATERAL (
      SELECT f.program_slug, f.stale_redshift
      FROM public.line_fits f WHERE f.spectrum_id = l.spectrum_id LIMIT 1
    ) f
    CROSS JOIN LATERAL (
      SELECT s.deploy_status FROM public.spectra s WHERE s.spectrum_id = l.spectrum_id LIMIT 1
    ) s
    WHERE p_line IS NOT NULL
      AND l.object_id = po.object_id AND l.line = p_line AND l.snr IS NOT NULL
      AND f.program_slug = ANY(p_program_slugs)
      AND (p_include_unpublished OR s.deploy_status = 'published')
      AND (COALESCE(p_line_include_stale, false) OR NOT f.stale_redshift)
    HAVING (p_line_snr_min IS NULL OR max(l.snr) >= p_line_snr_min)
       AND (p_line_snr_max IS NULL OR max(l.snr) <= p_line_snr_max)
  ) lv ON true
  -- Mag / Band S/N: min magnitude and max S/N over the object's matches in p_band
  LEFT JOIN LATERAL (
    SELECT min(b.mag) AS mag, max(b.snr) AS snr
    FROM public.photometry b
    WHERE p_band IS NOT NULL AND b.object_id = po.object_id AND b.band = p_band
    HAVING (p_band_mag_min IS NULL OR min(b.mag) >= p_band_mag_min)
       AND (p_band_mag_max IS NULL OR min(b.mag) <= p_band_mag_max)
       AND (p_band_snr_min IS NULL OR max(b.snr) >= p_band_snr_min)
       AND (p_band_snr_max IS NULL OR max(b.snr) <= p_band_snr_max)
  ) bv ON true
  -- the several-columns maps (object_line_columns / object_band_columns, per row)
  LEFT JOIN LATERAL (
    SELECT jsonb_object_agg(pl.line, jsonb_build_object('snr', pl.snr, 'flux', pl.flux)) AS line_columns
    FROM (
      SELECT spec.line, max(l.snr) AS snr,
             (array_agg(l.flux ORDER BY l.snr DESC NULLS LAST))[1] AS flux
      FROM jsonb_each(CASE WHEN jsonb_typeof(p_line_columns) = 'object' THEN p_line_columns ELSE '{}'::jsonb END) spec(line, w)
      JOIN public.lines l ON l.object_id = po.object_id AND l.line = spec.line
      CROSS JOIN LATERAL (
        SELECT f.program_slug, f.stale_redshift
        FROM public.line_fits f WHERE f.spectrum_id = l.spectrum_id LIMIT 1
      ) f
      CROSS JOIN LATERAL (
        SELECT s.deploy_status FROM public.spectra s WHERE s.spectrum_id = l.spectrum_id LIMIT 1
      ) s
      WHERE l.snr IS NOT NULL
        AND f.program_slug = ANY(p_program_slugs)
        AND (p_include_unpublished OR s.deploy_status = 'published')
        AND (COALESCE(p_line_include_stale, false) OR NOT f.stale_redshift)
      GROUP BY spec.line, spec.w
      HAVING ((spec.w ->> 'snr_min') IS NULL OR max(l.snr) >= (spec.w ->> 'snr_min')::double precision)
         AND ((spec.w ->> 'snr_max') IS NULL OR max(l.snr) <= (spec.w ->> 'snr_max')::double precision)
    ) pl
  ) lc ON true
  LEFT JOIN LATERAL (
    SELECT jsonb_object_agg(pb.band, jsonb_build_object('mag', pb.mag, 'snr', pb.snr)) AS band_columns
    FROM (
      SELECT spec.band, min(b.mag) AS mag, max(b.snr) AS snr
      FROM jsonb_each(CASE WHEN jsonb_typeof(p_band_columns) = 'object' THEN p_band_columns ELSE '{}'::jsonb END) spec(band, w)
      JOIN public.photometry b ON b.object_id = po.object_id AND b.band = spec.band
      GROUP BY spec.band, spec.w
      HAVING ((spec.w ->> 'mag_min') IS NULL OR min(b.mag) >= (spec.w ->> 'mag_min')::double precision)
         AND ((spec.w ->> 'mag_max') IS NULL OR min(b.mag) <= (spec.w ->> 'mag_max')::double precision)
         AND ((spec.w ->> 'snr_min') IS NULL OR max(b.snr) >= (spec.w ->> 'snr_min')::double precision)
         AND ((spec.w ->> 'snr_max') IS NULL OR max(b.snr) <= (spec.w ->> 'snr_max')::double precision)
    ) pb
  ) bc ON true
  ORDER BY po.object_name ASC;
END;
$function$;

REVOKE ALL
  ON FUNCTION
    "public"."get_csv_export_objects"(text[], text[], text[], text[], text, integer[], double precision, double precision, double precision, double precision, double precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    boolean,
    double precision,
    double precision,
    text,
    text,
    uuid,
    boolean,
    text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], text, integer)
  FROM PUBLIC, "anon";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_csv_export_objects"(text[], text[], text[], text[], text, integer[], double precision, double precision, double precision, double precision, double precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    boolean,
    double precision,
    double precision,
    text,
    text,
    uuid,
    boolean,
    text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], text, integer)
  TO "authenticated";

REVOKE ALL
  ON FUNCTION
    "public"."get_csv_export_objects"(text[], text[], text[], text[], text, integer[], double precision, double precision, double precision, double precision, double precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    boolean,
    double precision,
    double precision,
    text,
    text,
    uuid,
    boolean,
    text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], text, integer)
  FROM "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_csv_export_objects"(text[], text[], text[], text[], text, integer[], double precision, double precision, double precision, double precision, double precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    boolean,
    double precision,
    double precision,
    text,
    text,
    uuid,
    boolean,
    text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], text, integer)
  TO "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_csv_export_objects"(text[], text[], text[], text[], text, integer[], double precision, double precision, double precision, double precision, double precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    boolean,
    double precision,
    double precision,
    text,
    text,
    uuid,
    boolean,
    text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], text, integer)
  TO "service_role";

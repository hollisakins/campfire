SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- MIRI exposure maps: storage_objects accepts `miri_expmap`, `miri_expmap_plot`
-- and `miri_layout`; a data release freezes them with the field; and the field
-- card and summary take a MIRI layout plot when the field has no NIRCam one.
-- The check is added NOT VALID and validated separately (as in
-- 20261204161948) so the table scan runs without the exclusive lock.

SET local check_function_bodies = off;

ALTER TABLE "public"."storage_objects"
  DROP CONSTRAINT "storage_objects_product_type_check";

CREATE OR REPLACE FUNCTION public.dr_field_product_types()
  RETURNS text[]
  LANGUAGE sql
  IMMUTABLE
  SET search_path TO 'public'
  AS $function$
  SELECT ARRAY[
    'nircam_expmap', 'nircam_expmap_plot', 'nircam_layout',
    'nircam_mosaic_thumbnail', 'nircam_mosaic_quicklook',
    'miri_expmap', 'miri_expmap_plot', 'miri_layout',
    'miri_mosaic_thumbnail', 'miri_mosaic_quicklook',
    'acswfc_expmap', 'acswfc_expmap_plot', 'acswfc_layout',
    'acswfc_mosaic_thumbnail', 'acswfc_mosaic_quicklook',
    'wfc3ir_expmap', 'wfc3ir_expmap_plot', 'wfc3ir_layout',
    'wfc3ir_mosaic_thumbnail', 'wfc3ir_mosaic_quicklook'
  ]::text[];
$function$;

CREATE OR REPLACE FUNCTION public.get_nircam_field_summary (
  p_field text
)
  RETURNS TABLE (
    field                 text,
    display_name          text,
    center_ra             double precision,
    center_dec            double precision,
    coverage_area_arcmin2 double precision,
    coverage_area_deg2    double precision,
    filters               text[],
    tiles                 text[],
    pixel_scales          text[],
    extensions            text[],
    epochs                text[],
    n_files               bigint,
    total_bytes           bigint,
    last_updated          timestamp without time zone,
    layout_key            text,
    instruments           text[],
    coverage              jsonb
  )
  LANGUAGE sql
  STABLE
  SET search_path TO 'public'
  AS $function$
  SELECT
    ni.field,
    COALESCE(f.display_name, upper(ni.field)) AS display_name,
    f.center_ra,
    f.center_dec,
    f.coverage_area_arcmin2,
    f.coverage_area_deg2,
    array_agg(DISTINCT ni.filter ORDER BY ni.filter)           AS filters,
    array_agg(DISTINCT ni.tile ORDER BY ni.tile)               AS tiles,
    array_agg(DISTINCT ni.pixel_scale ORDER BY ni.pixel_scale) AS pixel_scales,
    array_agg(DISTINCT ni.extension ORDER BY ni.extension)     AS extensions,
    array_agg(DISTINCT ni.epoch ORDER BY ni.epoch)             AS epochs,
    COUNT(*)::bigint                       AS n_files,
    COALESCE(SUM(ni.file_size), 0)::bigint AS total_bytes,
    MAX(ni.created_at)                     AS last_updated,
    CASE WHEN public.dr_browse_tag() IS NULL THEN
      (SELECT so.storage_key FROM storage_objects so
         WHERE so.product_type IN ('nircam_layout', 'miri_layout', 'acswfc_layout', 'wfc3ir_layout')
           AND so.field = ni.field
           AND so.status = 'active'
         ORDER BY array_position(ARRAY['nircam_layout', 'miri_layout', 'acswfc_layout', 'wfc3ir_layout'], so.product_type)
         LIMIT 1)
    ELSE
      (SELECT COALESCE(m.archive_key, m.storage_key) FROM public.dr_manifest m
         WHERE m.tag = public.dr_browse_tag()
           AND m.product_type IN ('nircam_layout', 'miri_layout', 'acswfc_layout', 'wfc3ir_layout')
           AND m.component = split_part(m.product_type, '_', 1) || '/' || ni.field
         ORDER BY array_position(ARRAY['nircam_layout', 'miri_layout', 'acswfc_layout', 'wfc3ir_layout'], m.product_type),
                  m.storage_key
         LIMIT 1)
    END                                    AS layout_key,
    array_agg(DISTINCT ni.instrument ORDER BY ni.instrument)   AS instruments,
    public.field_coverage(f.instrument_coverage, f.coverage_area_arcmin2,
                          f.coverage_area_deg2, f.expmap_pixel_scale_arcsec) AS coverage
  FROM public.cat_mosaics ni
  LEFT JOIN public.cat_fields f ON f.name = ni.field
  WHERE ni.field = p_field
  GROUP BY ni.field, f.display_name, f.center_ra, f.center_dec,
           f.coverage_area_arcmin2, f.coverage_area_deg2,
           f.instrument_coverage, f.expmap_pixel_scale_arcsec;
$function$;

CREATE OR REPLACE FUNCTION public.get_nircam_fields()
  RETURNS TABLE (
    field                 text,
    display_name          text,
    center_ra             double precision,
    center_dec            double precision,
    coverage_area_arcmin2 double precision,
    coverage_area_deg2    double precision,
    n_filters             integer,
    n_tiles               integer,
    n_files               bigint,
    total_bytes           bigint,
    last_updated          timestamp without time zone,
    layout_key            text,
    instruments           text[],
    coverage              jsonb
  )
  LANGUAGE sql
  STABLE
  SET search_path TO 'public'
  AS $function$
  SELECT
    ni.field,
    COALESCE(f.display_name, upper(ni.field)) AS display_name,
    f.center_ra,
    f.center_dec,
    f.coverage_area_arcmin2,
    f.coverage_area_deg2,
    -- a filter is an (instrument, filter) pair: two instruments may share a name
    COUNT(DISTINCT (ni.instrument, ni.filter))::integer AS n_filters,
    COUNT(DISTINCT ni.tile)::integer   AS n_tiles,
    COUNT(*)::bigint                    AS n_files,
    COALESCE(SUM(ni.file_size), 0)::bigint AS total_bytes,
    MAX(ni.created_at)                  AS last_updated,
    -- the layout plot: live from the registry; under a browsed release
    -- (P6b-2) from the release's manifest (archived copy when stamped; NULL
    -- until the freeze lists field products, P6b-3), never the live key
    CASE WHEN public.dr_browse_tag() IS NULL THEN
      (SELECT so.storage_key FROM storage_objects so
         WHERE so.product_type IN ('nircam_layout', 'miri_layout', 'acswfc_layout', 'wfc3ir_layout')
           AND so.field = ni.field
           AND so.status = 'active'
         ORDER BY array_position(ARRAY['nircam_layout', 'miri_layout', 'acswfc_layout', 'wfc3ir_layout'], so.product_type)
         LIMIT 1)
    ELSE
      (SELECT COALESCE(m.archive_key, m.storage_key) FROM public.dr_manifest m
         WHERE m.tag = public.dr_browse_tag()
           AND m.product_type IN ('nircam_layout', 'miri_layout', 'acswfc_layout', 'wfc3ir_layout')
           AND m.component = split_part(m.product_type, '_', 1) || '/' || ni.field
         ORDER BY array_position(ARRAY['nircam_layout', 'miri_layout', 'acswfc_layout', 'wfc3ir_layout'], m.product_type),
                  m.storage_key
         LIMIT 1)
    END                                 AS layout_key,
    array_agg(DISTINCT ni.instrument ORDER BY ni.instrument) AS instruments,
    public.field_coverage(f.instrument_coverage, f.coverage_area_arcmin2,
                          f.coverage_area_deg2, f.expmap_pixel_scale_arcsec) AS coverage
  FROM public.cat_mosaics ni
  LEFT JOIN public.cat_fields f ON f.name = ni.field
  GROUP BY ni.field, f.display_name, f.center_ra, f.center_dec,
           f.coverage_area_arcmin2, f.coverage_area_deg2,
           f.instrument_coverage, f.expmap_pixel_scale_arcsec
  ORDER BY ni.field;
$function$;

ALTER TABLE "public"."storage_objects"
  ADD CONSTRAINT "storage_objects_product_type_check"
    CHECK
    ((product_type = ANY (ARRAY['nirspec_spec'::text, 'spectrum_json'::text, 'spectrum_1d_json'::text, 'zfit'::text, 'nirspec_lines'::text, 'nirspec_lines_json'::text,
    'nirspec_redshifts'::text,
    'nirspec_spectrum_exposure'::text,
    'nirspec_rate'::text,
    'rgb'::text,
    'sed'::text,
    'nircam_exposure'::text,
    'nircam_exposure_preview'::text,
    'nircam_exposure_full'::text,
    'nircam_mosaic'::text,
    'nircam_rgb'::text,
    'nircam_expmap'::text,
    'nircam_expmap_plot'::text,
    'nircam_mosaic_thumbnail'::text,
    'nircam_mosaic_quicklook'::text,
    'nircam_layout'::text,
    'tile'::text,
    'photometry_pz'::text,
    'nirspec_manual_mask'::text,
    'nirspec_stuck_shutters'::text,
    'nirspec_bkg_override'::text,
    'nircam_mask'::text,
    'nircam_astrom_cat'::text,
    'nircam_bad_pixel'::text,
    'nircam_flat'::text,
    'nircam_wisp'::text,
    'miri_exposure'::text,
    'miri_exposure_preview'::text,
    'miri_exposure_full'::text,
    'miri_mosaic'::text,
    'miri_mosaic_thumbnail'::text, 'miri_mosaic_quicklook'::text, 'miri_expmap'::text, 'miri_expmap_plot'::text, 'miri_layout'::text, 'miri_mask'::text, 'miri_superbg'::text]))) NOT VALID;

ALTER TABLE "public"."storage_objects"
  VALIDATE CONSTRAINT "storage_objects_product_type_check";

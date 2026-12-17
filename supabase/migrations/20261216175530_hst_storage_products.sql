SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- storage_objects accepts the HST imaging products (ACS/WFC, WFC3/IR) that
-- campfire_layout now gives a bucket, and a data release freezes an HST
-- field's mosaic manifests and alignment catalog as it does MIRI's. Without
-- the check, registering an uploaded HST file fails with a 23514. Added
-- NOT VALID and validated in the next migration (as in 20261204161948) so
-- the table scan runs without the exclusive lock.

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
    'nircam_mosaic_manifest', 'nircam_align_catalog',
    'miri_expmap', 'miri_expmap_plot', 'miri_layout',
    'miri_mosaic_thumbnail', 'miri_mosaic_quicklook',
    'miri_mosaic_manifest', 'miri_align_catalog',
    'acswfc_expmap', 'acswfc_expmap_plot', 'acswfc_layout',
    'acswfc_mosaic_thumbnail', 'acswfc_mosaic_quicklook',
    'acswfc_mosaic_manifest', 'acswfc_align_catalog',
    'wfc3ir_expmap', 'wfc3ir_expmap_plot', 'wfc3ir_layout',
    'wfc3ir_mosaic_thumbnail', 'wfc3ir_mosaic_quicklook',
    'wfc3ir_mosaic_manifest', 'wfc3ir_align_catalog'
  ]::text[];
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
    'nircam_mosaic_manifest'::text,
    'nircam_align_catalog'::text,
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
    'miri_mosaic_thumbnail'::text,
    'miri_mosaic_quicklook'::text,
    'miri_expmap'::text,
    'miri_expmap_plot'::text,
    'miri_layout'::text,
    'miri_mosaic_manifest'::text,
    'miri_align_catalog'::text,
    'miri_mask'::text,
    'miri_superbg'::text,
    'acswfc_exposure'::text,
    'acswfc_exposure_preview'::text,
    'acswfc_exposure_full'::text,
    'acswfc_mosaic'::text,
    'acswfc_mosaic_thumbnail'::text,
    'acswfc_mosaic_quicklook'::text,
    'acswfc_expmap'::text,
    'acswfc_expmap_plot'::text,
    'acswfc_layout'::text,
    'acswfc_mosaic_manifest'::text,
    'acswfc_align_catalog'::text,
    'acswfc_mask'::text,
    'wfc3ir_exposure'::text,
    'wfc3ir_exposure_preview'::text,
    'wfc3ir_exposure_full'::text,
    'wfc3ir_mosaic'::text,
    'wfc3ir_mosaic_thumbnail'::text,
    'wfc3ir_mosaic_quicklook'::text,
    'wfc3ir_expmap'::text, 'wfc3ir_expmap_plot'::text, 'wfc3ir_layout'::text, 'wfc3ir_mosaic_manifest'::text, 'wfc3ir_align_catalog'::text, 'wfc3ir_mask'::text]))) NOT VALID;

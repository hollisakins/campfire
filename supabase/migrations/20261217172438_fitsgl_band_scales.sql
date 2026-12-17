SET lock_timeout = '5s';
SET statement_timeout = '60s';

SET local check_function_bodies = off;

DROP POLICY "authenticated_select_fitsgl_datasets" ON "public"."fitsgl_datasets";

DROP FUNCTION "public"."fitsgl_dataset_is_public"(text, text[], text[], text);

ALTER TABLE "public"."fitsgl_datasets"
  ADD COLUMN "band_scales" jsonb NOT NULL DEFAULT '{}'::jsonb;

CREATE OR REPLACE FUNCTION public.fitsgl_dataset_is_public (
  p_field       text,
  p_tiles       text[],
  p_bands       text[],
  p_pixel_scale text,
  p_band_scales jsonb  DEFAULT '{}'::jsonb
)
  RETURNS boolean
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
  SELECT EXISTS (
    SELECT 1 FROM mosaics ni
    WHERE ni.field = p_field AND ni.tile = ANY (p_tiles)
      AND ni.filter = ANY (p_bands)
      AND ni.pixel_scale = COALESCE(p_band_scales ->> ni.filter, p_pixel_scale)
      AND ni.epoch = '' AND ni.deploy_status = 'published'
  ) AND NOT EXISTS (
    SELECT 1 FROM mosaics ni
    WHERE ni.field = p_field AND ni.tile = ANY (p_tiles)
      AND ni.filter = ANY (p_bands)
      AND ni.pixel_scale = COALESCE(p_band_scales ->> ni.filter, p_pixel_scale)
      AND ni.epoch = '' AND ni.deploy_status <> 'published'
  );
$function$;

REVOKE ALL ON FUNCTION "public"."fitsgl_dataset_is_public"(text, text[], text[], text, jsonb) FROM PUBLIC, "anon";

CREATE POLICY "authenticated_select_fitsgl_datasets" ON "public"."fitsgl_datasets"
  FOR SELECT
  TO "authenticated"
  USING
    (((( SELECT (NOT public.is_link_account())) OR (field = ( SELECT public.link_field() AS link_field))) AND (( SELECT public.is_admin() AS is_admin) OR
    public.fitsgl_dataset_is_public(field, tiles, bands, pixel_scale, band_scales))));

GRANT EXECUTE ON FUNCTION "public"."fitsgl_dataset_is_public"(text, text[], text[], text, jsonb) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."fitsgl_dataset_is_public"(text, text[], text[], text, jsonb) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."fitsgl_dataset_is_public"(text, text[], text[], text, jsonb) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."fitsgl_dataset_is_public"(text, text[], text[], text, jsonb) TO "service_role";

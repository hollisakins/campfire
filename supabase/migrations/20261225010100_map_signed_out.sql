SET lock_timeout = '5s';
SET statement_timeout = '60s';

SET local check_function_bodies = off;

CREATE POLICY "anon_select_fitsgl_datasets" ON "public"."fitsgl_datasets"
  FOR SELECT
  TO "anon"
  USING (public.fitsgl_dataset_is_public(field, tiles, bands, pixel_scale, band_scales));

REVOKE ALL ON FUNCTION "public"."fitsgl_dataset_is_public"(text, text[], text[], text, jsonb) FROM "anon";

GRANT EXECUTE ON FUNCTION "public"."fitsgl_dataset_is_public"(text, text[], text[], text, jsonb) TO "anon";

REVOKE ALL ON TABLE "public"."fitsgl_datasets" FROM "anon";

GRANT SELECT ON TABLE "public"."fitsgl_datasets" TO "anon";

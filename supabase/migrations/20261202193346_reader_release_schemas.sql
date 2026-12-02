SET lock_timeout = '5s';
SET statement_timeout = '60s';

REVOKE ALL ON TABLE "public"."dr_catalog_matches" FROM "campfire_reader";

REVOKE ALL ON TABLE "public"."dr_line_fits" FROM "campfire_reader";

REVOKE ALL ON TABLE "public"."dr_lines" FROM "campfire_reader";

REVOKE ALL ("created_at") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("dec") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("field") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("has_photometry") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("has_published_spectrum") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("id") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("inspected_used_auto") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("is_active") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("is_public") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("last_data_change_at") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("last_inspected_at") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("last_inspected_by") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("needs_review") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("object_id") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("photo_z_err_hi") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("photo_z_err_lo") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("photo_z") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("ra") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("redshift_auto") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("redshift_inspected") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("redshift_quality") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("redshift") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("reviewed_spectrum_ids") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("staleness_reason") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("tag") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("updated_at") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("version") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ON TABLE "public"."dr_photometry" FROM "campfire_reader";

REVOKE ALL ON TABLE "public"."dr_spectra" FROM "campfire_reader";

REVOKE ALL ON TABLE "public"."dr_targets" FROM "campfire_reader";

DROP POLICY "reader_select_dr_catalog_matches" ON "public"."dr_catalog_matches";

DROP POLICY "reader_select_dr_line_fits" ON "public"."dr_line_fits";

DROP POLICY "reader_select_dr_lines" ON "public"."dr_lines";

DROP POLICY "anon_select_dr_manifest" ON "public"."dr_manifest";

DROP POLICY "reader_select_dr_manifest" ON "public"."dr_manifest";

DROP POLICY "reader_select_dr_objects" ON "public"."dr_objects";

DROP POLICY "reader_select_dr_photometry" ON "public"."dr_photometry";

DROP POLICY "reader_select_dr_spectra" ON "public"."dr_spectra";

DROP POLICY "reader_select_dr_targets" ON "public"."dr_targets";

DROP VIEW "reader"."dr_objects";

CREATE POLICY "reader_select_dr_manifest" ON "public"."dr_manifest"
  FOR SELECT
  TO "anon", "campfire_reader"
  USING (((spectrum_id IS NULL) AND (program_slug IS NULL) AND (EXISTS ( SELECT 1
   FROM public.dr_releases r
  WHERE ((r.tag = dr_manifest.tag) AND (r.state = ANY (ARRAY['published'::text, 'retired'::text])))))));

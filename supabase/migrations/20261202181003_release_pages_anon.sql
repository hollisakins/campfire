SET lock_timeout = '5s';
SET statement_timeout = '60s';

CREATE POLICY "reader_select_dr_docs" ON "public"."dr_docs"
  FOR SELECT
  TO "anon", "campfire_reader"
  USING ((EXISTS ( SELECT 1
   FROM public.dr_releases r
  WHERE ((r.tag = dr_docs.tag) AND (r.state = ANY (ARRAY['published'::text, 'retired'::text]))))));

CREATE POLICY "anon_select_dr_manifest" ON "public"."dr_manifest"
  FOR SELECT
  TO "anon"
  USING (((spectrum_id IS NULL) AND (program_slug IS NULL) AND (EXISTS ( SELECT 1
   FROM public.dr_releases r
  WHERE ((r.tag = dr_manifest.tag) AND (r.state = ANY (ARRAY['published'::text, 'retired'::text])))))));

ALTER POLICY "reader_select_dr_nircam_images" ON "public"."dr_nircam_images" TO "anon", "campfire_reader";

ALTER POLICY "reader_select_dr_releases" ON "public"."dr_releases" TO "anon", "campfire_reader";

REVOKE ALL ON TABLE "public"."dr_docs" FROM "anon";

GRANT SELECT ON TABLE "public"."dr_docs" TO "anon";

REVOKE ALL ON TABLE "public"."dr_docs" FROM "campfire_reader";

GRANT SELECT ON TABLE "public"."dr_docs" TO "campfire_reader";

REVOKE ALL ON TABLE "public"."dr_manifest" FROM "anon";

GRANT SELECT ON TABLE "public"."dr_manifest" TO "anon";

REVOKE ALL ON TABLE "public"."dr_nircam_images" FROM "anon";

GRANT SELECT ON TABLE "public"."dr_nircam_images" TO "anon";

REVOKE ALL ON TABLE "public"."dr_releases" FROM "anon";

GRANT SELECT ON TABLE "public"."dr_releases" TO "anon";

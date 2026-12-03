SET lock_timeout = '5s';
SET statement_timeout = '60s';

ALTER POLICY "reader_select_dr_fields" ON "public"."dr_fields" TO "anon", "campfire_reader";

REVOKE ALL ON TABLE "public"."dr_fields" FROM "anon";

GRANT SELECT ON TABLE "public"."dr_fields" TO "anon";

SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- The catalog model's minor version rises with the two columns
-- 20261216190638 added to catalog.fields.

SET local check_function_bodies = off;

DROP VIEW "catalog"."model_version";

CREATE OR REPLACE FUNCTION public.catalog_model_version()
  RETURNS TABLE (
    major integer,
    minor integer
  )
  LANGUAGE sql
  IMMUTABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$ SELECT 1, 1 $function$;

CREATE VIEW "catalog"."model_version" AS  SELECT major,
    minor
   FROM ( VALUES (1,1)) v(major, minor);

COMMENT ON VIEW "catalog"."model_version" IS 'Version of the live catalog''s tables as (major, minor): the same as public.catalog_model_version().';

GRANT SELECT ON TABLE "catalog"."model_version" TO "anon", "authenticated", "campfire_reader", "service_role";

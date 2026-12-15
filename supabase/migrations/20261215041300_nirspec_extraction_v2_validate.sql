SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- Validates the CHECK the migration before this one added NOT VALID. It only
-- widens the allowed set, so every existing row passes.

ALTER TABLE "public"."storage_objects"
  VALIDATE CONSTRAINT "storage_objects_product_type_check";

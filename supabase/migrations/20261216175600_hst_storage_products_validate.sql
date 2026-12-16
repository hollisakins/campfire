SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- Validates the check 20261216175530 added NOT VALID.

ALTER TABLE "public"."storage_objects"
  VALIDATE CONSTRAINT "storage_objects_product_type_check";

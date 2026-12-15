SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- Validates the three CHECKs the migration before this one added NOT VALID.
-- In a migration of its own because a migration runs as one transaction:
-- validated there, the scans would run while that transaction still held the
-- exclusive locks of its ALTER TABLEs. Here VALIDATE takes only a lock that
-- does not block reads or writes. All three checks only widen the allowed
-- set, so every existing row passes.

ALTER TABLE "public"."dr_manifest"
  VALIDATE CONSTRAINT "dr_manifest_byte_state_check";

ALTER TABLE "public"."storage_objects"
  VALIDATE CONSTRAINT "storage_objects_product_type_check";

ALTER TABLE "public"."storage_objects"
  VALIDATE CONSTRAINT "storage_objects_root_status_check";

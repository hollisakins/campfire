SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- storage_objects.err_hash: the ERR and variance part of an imaging exposure's
-- push identity (#928). Existing rows keep it NULL: it can only be computed from
-- the FITS file on a reducer's machine, and the push planner fills it in for the
-- exposures it proves unchanged. The check is validated in the next migration, so
-- the table scan runs without the exclusive lock.

ALTER TABLE "public"."storage_objects"
  ADD COLUMN "err_hash" text;

ALTER TABLE "public"."storage_objects"
  ADD CONSTRAINT "storage_objects_err_hash_check" CHECK (((err_hash IS NULL) OR (err_hash ~ '^sha256:'::text))) NOT VALID;

COMMENT ON COLUMN "public"."storage_objects"."err_hash" IS 'Change-detection digest of an imaging exposure''s ERR and VAR_* arrays (campfire.storage.hashing). The third part of its identity, with sci_dq_hash and wcs_hash: a step can refit the variances and touch no SCI or DQ pixel. Never used for download/copy verification. NULL for whole-file-identity products, and on exposure rows written before this column existed (the push planner reconciles those as it does for wcs_hash).';

COMMENT ON COLUMN "public"."storage_objects"."sci_dq_hash" IS 'Science-only sha256(SCI+DQ) change-detection digest (epic #261, N1). Lets deploy skip re-uploading a NIRCam canonical exposure whose science is unchanged even though its whole-file content_hash shifted (pipeline re-save bumps header timestamps). Paired with wcs_hash and err_hash: all must match for deploy to skip an upload, since the array digest alone cannot see a re-alignment or a change to the errors. content_hash remains the authoritative whole-file integrity token; this is never used for download/copy verification. NULL for products without a partial digest.';

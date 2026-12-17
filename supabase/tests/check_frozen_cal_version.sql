-- A frozen schema (rel_<tag>, snap_<tag>) keeps the columns of its day: one
-- frozen before jwst_version was renamed still has that column. Its readers
-- (release_summary, snapshot_summary) ask frozen_cal_version_column() which
-- name to read, and answer under the current one.
--
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_frozen_cal_version.sql
BEGIN;

CREATE SCHEMA zzz_old;
CREATE TABLE zzz_old.spectra (spectrum_id int, jwst_version text);
CREATE SCHEMA zzz_new;
CREATE TABLE zzz_new.spectra (spectrum_id int, cal_version text);

DO $$
BEGIN
  IF public.frozen_cal_version_column('zzz_old') <> 'jwst_version' THEN
    RAISE EXCEPTION 'a schema frozen before the rename should read jwst_version';
  END IF;
  IF public.frozen_cal_version_column('zzz_new') <> 'cal_version' THEN
    RAISE EXCEPTION 'a schema frozen after the rename should read cal_version';
  END IF;
  IF public.frozen_cal_version_column('zzz_absent') <> 'cal_version' THEN
    RAISE EXCEPTION 'a schema without spectra should name the current column';
  END IF;
END $$;

ROLLBACK;

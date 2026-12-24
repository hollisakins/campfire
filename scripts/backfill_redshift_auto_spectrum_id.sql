-- One-time backfill for objects.redshift_auto_spectrum_id.
--
-- compute_object_redshift_auto sets the column with redshift_auto, at the
-- reconcile that ends every deploy, so objects that predate the column have
-- none until their field is next reconciled. A data release copies the column
-- (a release's objects.redshift_auto_spectrum_id), so run this before the
-- next freeze.
--
-- It names the spectrum only where the stored redshift_auto is the value the
-- rule gives today, and changes no redshift: an object whose redshift_auto is
-- older than its spectra (a redeploy of redshift fits without a reconcile)
-- is left for its next reconcile, and counted below. updated_at is not
-- touched (the sync does not carry the column), and no trigger on objects
-- reacts to it. Safe to run again: it writes only rows whose value would change.
--
-- Run once on the VM after the deploy, as the database superuser:
--   docker exec -i campfire-db psql -U postgres -d postgres -v ON_ERROR_STOP=1 \
--     < scripts/backfill_redshift_auto_spectrum_id.sql
\timing on
BEGIN;
SET LOCAL statement_timeout = '10min';

-- The rule of compute_object_redshift_auto, set-based over every field.
CREATE TEMP TABLE zz_redshift_auto_source ON COMMIT DROP AS
WITH m AS (
  SELECT t.object_id AS obj_id, s.spectrum_id AS id, s.redshift_auto AS z, s.exposure_time,
         CASE s.grating
           WHEN 'PRISM' THEN 0 WHEN 'G395M' THEN 1 WHEN 'G395H' THEN 2
           WHEN 'G235M' THEN 3 WHEN 'G235H' THEN 4 WHEN 'G140M' THEN 5
           WHEN 'G140H' THEN 6 ELSE 7 END AS prio
  FROM targets t
  JOIN spectra s ON s.target_name = t.target_name
  WHERE t.object_id IS NOT NULL AND s.redshift_auto IS NOT NULL
),
pz AS (
  SELECT DISTINCT ON (obj_id) obj_id, z AS prism_z FROM m WHERE prio = 0
  ORDER BY obj_id, exposure_time DESC NULLS LAST, id
),
base AS (
  SELECT DISTINCT ON (obj_id) obj_id, id, z FROM m
  ORDER BY obj_id, prio, exposure_time DESC NULLS LAST, id
),
refined AS (
  SELECT DISTINCT ON (m.obj_id) m.obj_id, m.id, m.z
  FROM m JOIN pz ON pz.obj_id = m.obj_id
  WHERE m.prio BETWEEN 1 AND 6 AND abs(m.z - pz.prism_z) / (1.0 + pz.prism_z) < 0.01
  ORDER BY m.obj_id, m.prio, m.exposure_time DESC NULLS LAST, m.id
)
SELECT b.obj_id, COALESCE(rf.id, b.id) AS id, COALESCE(rf.z, b.z) AS z
FROM base b LEFT JOIN refined rf ON rf.obj_id = b.obj_id;

UPDATE objects o SET redshift_auto_spectrum_id = src.id
  FROM zz_redshift_auto_source src
 WHERE src.obj_id = o.object_id
   AND o.redshift_auto IS NOT DISTINCT FROM src.z
   AND o.redshift_auto_spectrum_id IS DISTINCT FROM src.id;

-- Verification, before the temp table goes: `unnamed` are the objects left
-- for their next reconcile (their redshift_auto is not the rule's value today).
SELECT count(*) FILTER (WHERE o.redshift_auto IS NOT NULL) AS with_redshift_auto,
       count(*) FILTER (WHERE o.redshift_auto_spectrum_id IS NOT NULL) AS named,
       count(*) FILTER (WHERE o.redshift_auto IS NOT NULL AND o.redshift_auto_spectrum_id IS NULL) AS unnamed
  FROM objects o;

COMMIT;

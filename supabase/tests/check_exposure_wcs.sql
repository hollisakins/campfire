-- Guard: the WCS of an exposure, as readers find it (catalog.exposures).
--
--   1. footprint_distance: 0 inside a footprint, the angle to it outside, across
--      RA 0 and at a pole, NULL without a footprint;
--   2. catalog.exposures lists the exposures whose file can be downloaded: under a
--      published field deployment, active; not a draft's, a superseded file's or one
--      with no file;
--   3. the WCS shown is the one of the file in the registry (its wcs_hash): the new
--      solution after a re-alignment, none when that solution was never recorded;
--   4. the reviewer's notes are on no catalog view;
--   5. a WCS row is written once: an admin inserts it and cannot change or delete it,
--      and no other account reads or writes one; the same for the manifests of
--      mosaics and their inputs;
--   6. catalog.mosaic_inputs lists the inputs of the manifest that is in the cloud
--      under a published deployment, each with the WCS it was drizzled with: not
--      the solution it has now, and none when that WCS was never recorded.
--
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_exposure_wcs.sql
\set ON_ERROR_STOP on
BEGIN;

DO $$
DECLARE
  sq double precision[] := ARRAY[34.5, -5.2, 34.4, -5.2, 34.4, -5.1, 34.5, -5.1];
  d double precision;
BEGIN
  IF footprint_distance(sq, 34.45, -5.15) <> 0 THEN RAISE EXCEPTION 'WCS 1: a position inside is not at 0'; END IF;
  -- 0.1 deg south of the middle of the southern edge (its great circle bows by 1e-5 deg)
  d := footprint_distance(sq, 34.45, -5.3);
  IF abs(d - 0.1) > 1e-4 THEN RAISE EXCEPTION 'WCS 1: % to the south, expected 0.1', d; END IF;
  -- to a corner, against the haversine-free exact angle
  d := footprint_distance(sq, 34.6, -5.3);
  IF abs(d - acosd(sind(-5.3) * sind(-5.2) + cosd(-5.3) * cosd(-5.2) * cosd(0.1))) > 1e-7 THEN
    RAISE EXCEPTION 'WCS 1: % to the corner', d;
  END IF;
  IF footprint_distance(ARRAY[0.05, 0, 359.95, 0, 359.95, 0.1, 0.05, 0.1], 0.01, 0.05) <> 0
     OR footprint_distance(ARRAY[0.05, 0, 359.95, 0, 359.95, 0.1, 0.05, 0.1], 359.99, 0.05) <> 0 THEN
    RAISE EXCEPTION 'WCS 1: a footprint across RA 0 does not hold its inside';
  END IF;
  IF footprint_distance(ARRAY[0, 89.9, 90, 89.9, 180, 89.9, 270, 89.9], 123, 90) <> 0 THEN
    RAISE EXCEPTION 'WCS 1: a footprint around the pole does not hold the pole';
  END IF;
  d := footprint_distance(sq, 214.45, 5.15);
  IF d IS NULL OR d < 179 THEN RAISE EXCEPTION 'WCS 1: % to the far side of the sky', d; END IF;
  d := footprint_distance(sq, 124.45, 0);
  IF d IS NULL OR abs(d - 90) > 1 THEN RAISE EXCEPTION 'WCS 1: % a quarter of the sky away', d; END IF;
  -- a 60 arcsec detector, tilted: 0.1 arcsec to 20 arcsec off its edge is outside,
  -- by that much, and as far inside is inside (Postgres rounds geometry below 1e-6)
  FOR d IN SELECT unnest(ARRAY[0.1, 1, 5, 20]) LOOP
    IF abs(3600 * footprint_distance(ARRAY[150, 0, 150.0118, 0.0118, 150, 0.0236, 149.9882, 0.0118],
                                     150.0059 + d / 3600 / sqrt(2), 0.0059 - d / 3600 / sqrt(2)) - d) > 1e-3
       OR footprint_distance(ARRAY[150, 0, 150.0118, 0.0118, 150, 0.0236, 149.9882, 0.0118],
                             150.0059 - d / 3600 / sqrt(2), 0.0059 + d / 3600 / sqrt(2)) <> 0 THEN
      RAISE EXCEPTION 'WCS 1: % arcsec off the edge of a detector is misjudged', d;
    END IF;
  END LOOP;
  IF footprint_distance(NULL, 1, 1) IS NOT NULL THEN RAISE EXCEPTION 'WCS 1: no footprint, yet a distance'; END IF;
  RAISE NOTICE 'OK 1: footprint_distance';
END $$;

INSERT INTO fields (field) VALUES ('zzz_wcs');
INSERT INTO deployments (id, field, instrument, status) VALUES
  (990001, 'zzz_wcs', 'nircam', 'published'), (990002, 'zzz_wcs', 'nircam', 'draft');
INSERT INTO exposures (instrument, field, filter, detector, filename, review_status, notes, exposure_time) VALUES
  ('nircam', 'zzz_wcs', 'f444w', 'nrcalong', 'zzz_ok',         'excluded', 'zzz-secret', 100),
  ('nircam', 'zzz_wcs', 'f444w', 'nrcalong', 'zzz_realigned',  'pending', NULL, NULL),
  ('nircam', 'zzz_wcs', 'f444w', 'nrcalong', 'zzz_unrecorded', 'pending', NULL, NULL),
  ('nircam', 'zzz_wcs', 'f444w', 'nrcalong', 'zzz_draft',      'pending', NULL, NULL),
  ('nircam', 'zzz_wcs', 'f444w', 'nrcalong', 'zzz_superseded', 'pending', NULL, NULL),
  ('nircam', 'zzz_wcs', 'f444w', 'nrcalong', 'zzz_nofile',     'pending', NULL, NULL);
INSERT INTO storage_objects (backend, bucket, storage_key, content_hash, wcs_hash, size_bytes, content_type, product_type,
                             instrument, field, filter, status, deployment_id)
SELECT 'osn', 'data', 'data/products/nircam/zzz_wcs/f444w/' || f || '.fits', 'sha256:' || f, h, 1, 'application/fits',
       'nircam_exposure', 'nircam', 'zzz_wcs', 'f444w', s, d
FROM (VALUES ('zzz_ok', 'sha256:a', 'active', 990001), ('zzz_realigned', 'sha256:new', 'active', 990001),
             ('zzz_unrecorded', 'sha256:new', 'active', 990001), ('zzz_draft', 'sha256:a', 'active', 990002),
             ('zzz_superseded', 'sha256:a', 'superseded', 990001)) v(f, h, s, d);

INSERT INTO storage_objects (backend, bucket, storage_key, content_hash, size_bytes, content_type, product_type,
                             instrument, field, filter, status, deployment_id)
SELECT 'osn', 'data', 'data/products/nircam/zzz_wcs/f444w/' || k || '_manifest.json', 'sha256:' || h, 1, 'application/json',
       'nircam_mosaic_manifest', 'nircam', 'zzz_wcs', 'f444w', 'active', d
FROM (VALUES ('zzz_t1', 'm_now', 990001), ('zzz_t2', 'm_draft', 990002)) v(k, h, d);

-- an admin writes the rows, as a deploy does
SELECT set_config('request.jwt.claims', '{"role":"authenticated","sub":"11111111-1111-1111-1111-111111111111"}', true) \g /dev/null
SET LOCAL ROLE authenticated;
INSERT INTO exposure_wcs (instrument, field, filter, filename, wcs_hash, naxis1, naxis2, ctype1, ctype2, crpix1, crpix2,
                          crval1, crval2, cd1_1, cd1_2, cd2_1, cd2_2, footprint)
SELECT 'nircam', 'zzz_wcs', 'f444w', f, h, 2048, 2048, 'RA---TAN', 'DEC--TAN', x, 1024, 34.45, -5.15, -1e-5, 0, 0, 1e-5,
       ARRAY[34.5, -5.2, 34.4, -5.2, 34.4, -5.1, 34.5, -5.1]
FROM (VALUES ('zzz_ok', 'sha256:a', 1), ('zzz_realigned', 'sha256:old', 1), ('zzz_realigned', 'sha256:new', 2),
             ('zzz_unrecorded', 'sha256:old', 1), ('zzz_draft', 'sha256:a', 1), ('zzz_superseded', 'sha256:a', 1),
             ('zzz_nofile', 'sha256:a', 1)) v(f, h, x);
INSERT INTO mosaic_manifests (manifest_hash, storage_key, instrument, field, tile, filter, pixel_scale, epoch)
SELECT 'sha256:' || h, 'data/products/nircam/zzz_wcs/f444w/' || k || '_manifest.json', 'nircam', 'zzz_wcs', t, 'f444w', '30mas', ''
FROM (VALUES ('m_now', 'zzz_t1', 't1'), ('m_before', 'zzz_t1', 't1'), ('m_draft', 'zzz_t2', 't2')) v(h, k, t);
INSERT INTO mosaic_inputs (manifest_hash, filename, wcs_hash)
SELECT 'sha256:' || h, f || '.fits', w
FROM (VALUES ('m_now', 'zzz_ok', 'sha256:a'), ('m_now', 'zzz_realigned', 'sha256:old'), ('m_now', 'zzz_unrecorded', 'sha256:gone'),
             ('m_before', 'zzz_dropped', 'sha256:a'), ('m_draft', 'zzz_ok', 'sha256:a')) v(h, f, w);

DO $$
DECLARE t text[]; s text;
BEGIN
  FOREACH t SLICE 1 IN ARRAY ARRAY[['exposure_wcs', 'filename'], ['wcs_lookup_tables', 'table_id'],
                                   ['mosaic_manifests', 'storage_key'], ['mosaic_inputs', 'filename']] LOOP
    FOREACH s IN ARRAY ARRAY[format('UPDATE %I SET %I = ''x'' ', t[1], t[2]), format('DELETE FROM %I', t[1])] LOOP
      BEGIN
        EXECUTE s;
        RAISE EXCEPTION 'WCS 5: an admin ran: %', s;
      EXCEPTION WHEN insufficient_privilege THEN NULL;
      END;
    END LOOP;
  END LOOP;
  PERFORM set_config('request.jwt.claims', '{"role":"authenticated","sub":"22222222-2222-2222-2222-222222222222"}', true);
  IF EXISTS (SELECT 1 FROM exposure_wcs) OR EXISTS (SELECT 1 FROM wcs_lookup_tables)
     OR EXISTS (SELECT 1 FROM mosaic_manifests) OR EXISTS (SELECT 1 FROM mosaic_inputs) THEN
    RAISE EXCEPTION 'WCS 5: an ordinary account reads the tables';
  END IF;
  BEGIN
    INSERT INTO wcs_lookup_tables (table_id, naxis1, naxis2, crpix1, crpix2, crval1, crval2, cdelt1, cdelt2, table_values)
    VALUES ('sha256:x', 1, 1, 0, 0, 0, 0, 1, 1, '{0}');
    RAISE EXCEPTION 'WCS 5: an ordinary account wrote a table';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  BEGIN
    INSERT INTO mosaic_inputs (manifest_hash, filename) VALUES ('sha256:m_now', 'x.fits');
    RAISE EXCEPTION 'WCS 5: an ordinary account wrote an input';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  RAISE NOTICE 'OK 5: a WCS row is written once, by an admin';
END $$;
RESET ROLE;

SELECT public.sql_session_open(pg_backend_pid(), gen_random_uuid(), ARRAY[]::text[]) \g /dev/null
DO $$
DECLARE got text;
BEGIN
  SELECT string_agg(exposure || ' ' || COALESCE(crpix1::text, 'none'), ', ' ORDER BY exposure) INTO got
  FROM catalog.exposures WHERE field = 'zzz_wcs';
  IF got IS DISTINCT FROM 'zzz_ok.fits 1, zzz_realigned.fits 2, zzz_unrecorded.fits none' THEN
    RAISE EXCEPTION 'WCS 2/3: catalog.exposures shows: %', got;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM catalog.exposures WHERE exposure = 'zzz_ok.fits' AND excluded AND exposure_time = 100
                 AND path = 'nircam/zzz_wcs/f444w/zzz_ok.fits' AND telescope = 'JWST'
                 AND footprint_distance(footprint, 34.45, -5.15) = 0) THEN
    RAISE EXCEPTION 'WCS 2: the row of an exposure is not as expected';
  END IF;
  IF EXISTS (SELECT 1 FROM catalog.exposures e WHERE e::text LIKE '%zzz-secret%') THEN
    RAISE EXCEPTION 'WCS 4: the notes are shown';
  END IF;
  RAISE NOTICE 'OK 2-4: exposures of published files, each with the WCS of its file, without the notes';

  SELECT string_agg(concat_ws(' ', tile, exposure, COALESCE(crpix1::text, 'none')), ', ' ORDER BY tile, exposure) INTO got
  FROM catalog.mosaic_inputs WHERE field = 'zzz_wcs';
  IF got IS DISTINCT FROM 't1 zzz_ok.fits 1, t1 zzz_realigned.fits 1, t1 zzz_unrecorded.fits none' THEN
    RAISE EXCEPTION 'WCS 6: catalog.mosaic_inputs shows: %', got;
  END IF;
  RAISE NOTICE 'OK 6: the inputs of the mosaic in the cloud, each with the WCS it was drizzled with';
END $$;

ROLLBACK;

-- check_fitsgl_dataset_public.sql
--
-- A map dataset is visible to a non-admin only when every mosaic it was built
-- from is published. A dataset can hold bands at another pixel scale than its
-- own (a 60 mas MIRI band in a 30 mas dataset); `band_scales` names them, and
-- the check has to find those bands' mosaics at their own scale:
--
--   1. Without band scales a band is looked up at the dataset's scale, as
--      before the column existed.
--   2. With them, a draft mosaic of a coarser band hides the dataset, and a
--      draft mosaic of the same filter at a scale the dataset does not use
--      does not.
--   3. The row policy passes the row's `band_scales`: a non-admin sees the
--      dataset only once the coarser band's mosaic is published. Nor does a
--      signed-out visitor, who reads the published ones (the map) and writes none.
--
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_fitsgl_dataset_public.sql
-- Everything inside one rolled-back transaction.
\set ON_ERROR_STOP on
BEGIN;

INSERT INTO fields (field) VALUES ('zzz_fg');
INSERT INTO auth.users (id, email) VALUES
  ('00000000-0000-0000-0000-0000000000f2', 'zzz-fg-user@test.invalid');
INSERT INTO user_profiles (user_id, username, full_name, is_admin, is_link_account, can_comment, can_inspect) VALUES
  ('00000000-0000-0000-0000-0000000000f2', 'zzz-fg-user', 'ZZZ FG User', false, false, true, false);

INSERT INTO deployments (id, field, status, published_at) VALUES (990301, 'zzz_fg', 'published', now());
INSERT INTO deployments (id, field, status, instrument) VALUES (990302, 'zzz_fg', 'draft', 'miri');

INSERT INTO mosaics (field, tile, filter, pixel_scale, extension, epoch, file_path, deploy_status, deployment_id) VALUES
  ('zzz_fg', 'main', 'f444w', '30mas', 'sci', '', 'data/products/nircam/zzz_fg/f444w/mosaic_nircam_f444w_zzz_fg_30mas_main_sci.fits.gz', 'published', 990301);
INSERT INTO mosaics (instrument, field, tile, filter, pixel_scale, extension, epoch, file_path, deploy_status, deployment_id) VALUES
  ('miri', 'zzz_fg', 'main', 'f770w', '60mas', 'sci', '', 'data/products/miri/zzz_fg/f770w/mosaic_miri_f770w_zzz_fg_60mas_main_sci.fits.gz', 'draft', 990302);

INSERT INTO fitsgl_datasets (prefix, field, kind, tiles, pixel_scale, band_scales, fitsgl_json_url, bands, source_hashes, is_default) VALUES
  ('fitsgl/zzz_fg/composite', 'zzz_fg', 'field', ARRAY['main'], '30mas', '{"f770w": "60mas"}',
   'https://tiles.test.invalid/fitsgl/zzz_fg/composite/fitsgl.json', ARRAY['f444w', 'f770w'], '{}', true);

DO $$
DECLARE
  n int;
BEGIN
  -- 1. No band scales: f770w is looked up at 30 mas, where it has no mosaic.
  IF NOT fitsgl_dataset_is_public('zzz_fg', ARRAY['main'], ARRAY['f444w', 'f770w'], '30mas') THEN
    RAISE EXCEPTION '1: without band scales the draft 60 mas mosaic should not be found';
  END IF;

  -- 2. With them, the draft 60 mas mosaic hides the dataset.
  IF fitsgl_dataset_is_public('zzz_fg', ARRAY['main'], ARRAY['f444w', 'f770w'], '30mas', '{"f770w": "60mas"}') THEN
    RAISE EXCEPTION '2: a draft mosaic of a 60 mas band must hide the dataset';
  END IF;

  -- 3. The policy: a non-admin does not see the row yet.
  PERFORM set_config('request.jwt.claims', '{"sub":"00000000-0000-0000-0000-0000000000f2","role":"authenticated"}', true);
  SET LOCAL ROLE authenticated;
  SELECT count(*) INTO n FROM fitsgl_datasets WHERE field = 'zzz_fg';
  RESET ROLE;
  IF n <> 0 THEN
    RAISE EXCEPTION '3: a non-admin sees a dataset with a draft 60 mas band (% rows)', n;
  END IF;
  SET LOCAL ROLE anon;
  SELECT count(*) INTO n FROM fitsgl_datasets WHERE field = 'zzz_fg';
  RESET ROLE;
  IF n <> 0 THEN
    RAISE EXCEPTION '3: a signed-out visitor sees a dataset with a draft 60 mas band (% rows)', n;
  END IF;

  UPDATE mosaics SET deploy_status = 'published' WHERE field = 'zzz_fg' AND filter = 'f770w';

  -- 2. A draft mosaic of f444w at 60 mas is not one of the dataset's inputs.
  INSERT INTO mosaics (field, tile, filter, pixel_scale, extension, epoch, file_path, deploy_status, deployment_id) VALUES
    ('zzz_fg', 'main', 'f444w', '60mas', 'sci', '', 'data/products/nircam/zzz_fg/f444w/mosaic_nircam_f444w_zzz_fg_60mas_main_sci.fits.gz', 'draft', 990302);
  IF NOT fitsgl_dataset_is_public('zzz_fg', ARRAY['main'], ARRAY['f444w', 'f770w'], '30mas', '{"f770w": "60mas"}') THEN
    RAISE EXCEPTION '2: a draft mosaic at a scale the dataset does not use must not hide it';
  END IF;

  SET LOCAL ROLE authenticated;
  SELECT count(*) INTO n FROM fitsgl_datasets WHERE field = 'zzz_fg';
  RESET ROLE;
  IF n <> 1 THEN
    RAISE EXCEPTION '3: a non-admin should see the dataset once every input is published (% rows)', n;
  END IF;
  SET LOCAL ROLE anon;
  SELECT count(*) INTO n FROM fitsgl_datasets WHERE field = 'zzz_fg';
  RESET ROLE;
  IF n <> 1 THEN
    RAISE EXCEPTION '3: a signed-out visitor should see the published dataset (% rows)', n;
  END IF;
  IF has_table_privilege('anon', 'public.fitsgl_datasets', 'INSERT, UPDATE, DELETE') THEN
    RAISE EXCEPTION '3: anon can write fitsgl_datasets';
  END IF;
END $$;

ROLLBACK;
\echo check_fitsgl_dataset_public: ok

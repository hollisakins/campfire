-- check_dr_field_release.sql
--
-- A field release holds every imaging instrument of its field. This checks:
--
--   1. `imaging/<field>` is expanded to one component per instrument with
--      published mosaics and stored expanded; an instrument with drafts only
--      is left out; a list naming some of the instruments is refused.
--   2. Each instrument's field products (exposure maps and their renders, the
--      layout plot, mosaic manifests, the alignment catalog) freeze under that
--      instrument's component and no other; a product of a draft deployment
--      and a revoked one stay out.
--   3. The manifest export gives one row per file. A mosaic's file names every
--      frozen mosaic row on it, with the instrument: two for an epoch that is
--      the full mosaic under another name.
--   4. dr_set_changes records what changed per component, refuses a key that
--      is not a component of the release, and refuses a published release.
--   5. Retiring the release gives up the mosaics and exposure maps of every
--      instrument and nothing else.
--   6. The live field summary of a field with MIRI only shows MIRI's layout.
--
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_dr_field_release.sql
-- Everything inside one rolled-back transaction.
\set ON_ERROR_STOP on
BEGIN;

-- ---------------------------------------------------------------------------
-- Fixture: zzz_fr has NIRCam and MIRI published and an ACS/WFC draft;
-- zzz_fm has MIRI only.
-- ---------------------------------------------------------------------------
INSERT INTO fields (field) VALUES ('zzz_fr'), ('zzz_fm');

INSERT INTO auth.users (id, email) VALUES
  ('00000000-0000-0000-0000-0000000000a1', 'zzz-fr-admin@test.invalid');
INSERT INTO user_profiles (user_id, username, full_name, is_admin, is_link_account, can_comment, can_inspect) VALUES
  ('00000000-0000-0000-0000-0000000000a1', 'zzz-fr-admin', 'ZZZ FR Admin', true, false, true, true);

-- ACS/WFC has no layout yet, so the registry's product-type check does not
-- admit its files; lifted for this transaction (rolled back with the rest).
ALTER TABLE storage_objects DROP CONSTRAINT storage_objects_product_type_check;

INSERT INTO deployments (id, field, status, published_at, instrument) VALUES
  (990401, 'zzz_fr', 'published', now(), 'nircam'),
  (990402, 'zzz_fr', 'published', now(), 'miri'),
  (990403, 'zzz_fr', 'draft',     NULL,  'miri'),
  (990404, 'zzz_fr', 'draft',     NULL,  'acswfc'),
  (990405, 'zzz_fm', 'published', now(), 'miri');

INSERT INTO mosaics (instrument, field, tile, filter, pixel_scale, extension, epoch, file_path, deploy_status, deployment_id) VALUES
  ('nircam', 'zzz_fr', 'main', 'f444w', '30mas', 'sci', '',   'data/products/nircam/zzz_fr/f444w/mosaic_nircam_f444w_zzz_fr_30mas_main_sci.fits.gz', 'published', 990401),
  -- an epoch that is the full mosaic under another name: a second row on the same file
  ('nircam', 'zzz_fr', 'main', 'f444w', '30mas', 'sci', 'e1', 'data/products/nircam/zzz_fr/f444w/mosaic_nircam_f444w_zzz_fr_30mas_main_sci.fits.gz', 'published', 990401),
  ('miri',   'zzz_fr', 'main', 'f770w', '60mas', 'sci', '',   'data/products/miri/zzz_fr/f770w/mosaic_miri_f770w_zzz_fr_60mas_main_sci.fits.gz',     'published', 990402),
  ('acswfc', 'zzz_fr', 'main', 'f814w', '30mas', 'sci', '',   'data/products/acswfc/zzz_fr/f814w/mosaic_acswfc_f814w_zzz_fr_30mas_main_sci.fits.gz', 'draft',     990404),
  ('miri',   'zzz_fm', 'main', 'f770w', '60mas', 'sci', '',   'data/products/miri/zzz_fm/f770w/mosaic_miri_f770w_zzz_fm_60mas_main_sci.fits.gz',     'published', 990405);

INSERT INTO storage_objects (backend, bucket, storage_key, content_hash, size_bytes, content_type, product_type, instrument, status, field, filter, deployment_id)
SELECT DISTINCT 'osn', 'data', m.file_path, 'sha256:' || md5(m.file_path) || md5(m.instrument), 5000, 'application/gzip',
       m.instrument || '_mosaic', m.instrument, 'active', m.field, m.filter, m.deployment_id
FROM mosaics m WHERE m.field IN ('zzz_fr', 'zzz_fm');

INSERT INTO storage_objects (backend, bucket, storage_key, content_hash, size_bytes, content_type, product_type, instrument, status, field, filter, deployment_id) VALUES
  ('osn', 'data', 'data/products/nircam/zzz_fr/f444w/expmap_zzz_fr_f444w.fits',            'sha256:' || repeat('c1', 32), 700, 'application/fits', 'nircam_expmap',          'nircam', 'active',  'zzz_fr', 'f444w', 990401),
  ('osn', 'data', 'data/products/nircam/zzz_fr/zzz_fr_layout.png',                         'sha256:' || repeat('c2', 32), 300, 'image/png',        'nircam_layout',          'nircam', 'active',  'zzz_fr', NULL,    990401),
  ('osn', 'data', 'data/products/miri/zzz_fr/f770w/expmap_zzz_fr_f770w.fits',              'sha256:' || repeat('c3', 32), 700, 'application/fits', 'miri_expmap',            'miri',   'active',  'zzz_fr', 'f770w', 990402),
  ('osn', 'data', 'data/products/miri/zzz_fr/f770w/expmap_zzz_fr_f770w.png',               'sha256:' || repeat('c4', 32), 300, 'image/png',        'miri_expmap_plot',       'miri',   'active',  'zzz_fr', 'f770w', 990402),
  ('osn', 'data', 'data/products/miri/zzz_fr/zzz_fr_layout.png',                           'sha256:' || repeat('c5', 32), 300, 'image/png',        'miri_layout',            'miri',   'active',  'zzz_fr', NULL,    990402),
  ('osn', 'data', 'data/products/miri/zzz_fr/f770w/mosaic_miri_f770w_zzz_fr_manifest.json','sha256:' || repeat('c6', 32),  90, 'application/json', 'miri_mosaic_manifest',   'miri',   'active',  'zzz_fr', 'f770w', 990402),
  ('osn', 'data', 'data/products/miri/zzz_fr/astrom_cat_zzz_fr.fits',                      'sha256:' || repeat('c7', 32), 800, 'application/fits', 'miri_align_catalog',     'miri',   'active',  'zzz_fr', NULL,    990402),
  -- not members: a product of a draft MIRI deployment, and a revoked one
  ('osn', 'data', 'data/products/miri/zzz_fr/f1000w/expmap_zzz_fr_f1000w.fits',            'sha256:' || repeat('c8', 32), 700, 'application/fits', 'miri_expmap',            'miri',   'active',  'zzz_fr', 'f1000w', 990403),
  ('osn', 'data', 'data/products/miri/zzz_fr/f770w/zzz_fr_f770w_thumb.png',                'sha256:' || repeat('c9', 32), 100, 'image/png',        'miri_mosaic_thumbnail',  'miri',   'revoked', 'zzz_fr', 'f770w', 990402),
  ('osn', 'data', 'data/products/miri/zzz_fm/zzz_fm_layout.png',                           'sha256:' || repeat('ca', 32), 300, 'image/png',        'miri_layout',            'miri',   'active',  'zzz_fm', NULL,    990405);

CREATE FUNCTION pg_temp.zzz_fr_as(p_role text, p_uid uuid, p_sql text) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE v text;
BEGIN
  PERFORM set_config('request.jwt.claims', json_build_object('sub', p_uid, 'role', p_role)::text, true);
  EXECUTE format('SET LOCAL ROLE %I', p_role);
  EXECUTE p_sql INTO v;
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '', true);
  RETURN v;
EXCEPTION WHEN OTHERS THEN
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '', true);
  RETURN 'ERR: ' || SQLERRM;
END $$;
GRANT EXECUTE ON FUNCTION pg_temp.zzz_fr_as(text, uuid, text) TO authenticated, anon;

DO $$
DECLARE
  admin uuid := '00000000-0000-0000-0000-0000000000a1';
  got text; n int; r dr_releases%ROWTYPE; j jsonb;
BEGIN
  -- ------------------------------------------------------------------ 1.
  got := pg_temp.zzz_fr_as('authenticated', admin, $q$SELECT (public.dr_enqueue_freeze('zzz_fr-v1', '["miri/zzz_fr"]', NULL, true))::text$q$);
  IF got NOT LIKE 'ERR: a release of zzz_fr covers every instrument of the field; missing nircam%' THEN
    RAISE EXCEPTION 'one instrument of two should be refused, got %', got;
  END IF;
  got := pg_temp.zzz_fr_as('authenticated', admin, $q$SELECT (public.dr_enqueue_freeze('zzz_fr-v1', '["acswfc/zzz_fr"]', NULL, true))::text$q$);
  IF got NOT LIKE 'ERR: component acswfc/zzz_fr: no published acswfc mosaics%' THEN
    RAISE EXCEPTION 'an instrument with drafts only cannot be named, got %', got;
  END IF;
  got := pg_temp.zzz_fr_as('authenticated', admin, $q$SELECT (public.dr_enqueue_freeze('zzz_fr-v1', '["imaging/zzz_fr"]', NULL, true, 'v1'))->>'state'$q$);
  IF got <> 'frozen' THEN RAISE EXCEPTION 'the field freeze should succeed, got % (%)', got, (SELECT error FROM dr_releases WHERE tag = 'zzz_fr-v1'); END IF;
  SELECT * INTO r FROM dr_releases WHERE tag = 'zzz_fr-v1';
  IF r.components <> '["miri/zzz_fr", "nircam/zzz_fr"]'::jsonb OR (r.scope, r.field, r.version_label) IS DISTINCT FROM ('imaging', 'zzz_fr', 'v1') THEN
    RAISE EXCEPTION 'the release should hold NIRCam and MIRI and not the ACS/WFC drafts: % % %', r.components, r.scope, r.field;
  END IF;
  IF EXISTS (SELECT 1 FROM dr_mosaics WHERE tag = 'zzz_fr-v1' AND instrument = 'acswfc')
     OR (SELECT count(*) FROM dr_mosaics WHERE tag = 'zzz_fr-v1') <> 3 THEN
    RAISE EXCEPTION 'expected the 3 published mosaic rows (2 NIRCam on one file, 1 MIRI)';
  END IF;
  RAISE NOTICE 'OK 1: a field is all its published instruments';

  -- ------------------------------------------------------------------ 2.
  SELECT count(*) INTO n FROM dr_manifest WHERE tag = 'zzz_fr-v1' AND component = 'miri/zzz_fr'
     AND product_type IN ('miri_expmap', 'miri_expmap_plot', 'miri_layout', 'miri_mosaic_manifest', 'miri_align_catalog');
  IF n <> 5 THEN RAISE EXCEPTION 'MIRI should freeze its 5 field products under miri/<field>, got %', n; END IF;
  IF EXISTS (SELECT 1 FROM dr_manifest m WHERE m.tag = 'zzz_fr-v1'
             AND split_part(m.component, '/', 1) <> split_part(m.product_type, '_', 1)) THEN
    RAISE EXCEPTION 'a member sits under another instrument''s component';
  END IF;
  IF EXISTS (SELECT 1 FROM dr_manifest WHERE tag = 'zzz_fr-v1'
             AND (storage_key LIKE '%expmap_zzz_fr_f1000w.fits' OR storage_key LIKE '%zzz_fr_f770w_thumb.png')) THEN
    RAISE EXCEPTION 'a product of a draft deployment or a revoked one became a member';
  END IF;
  -- one member per file: the shared NIRCam mosaic once
  SELECT count(*) INTO n FROM dr_manifest WHERE tag = 'zzz_fr-v1' AND product_type = 'nircam_mosaic';
  IF n <> 1 THEN RAISE EXCEPTION 'the mosaic two rows share should be one member, got %', n; END IF;
  IF (r.counts->'by_component'->'miri/zzz_fr'->>'mosaics')::int <> 1
     OR (r.counts->'by_component'->'nircam/zzz_fr'->>'mosaics')::int <> 1 THEN
    RAISE EXCEPTION 'per-component mosaic counts are off: %', r.counts->'by_component';
  END IF;
  RAISE NOTICE 'OK 2: field products under their own instrument';

  -- ------------------------------------------------------------------ 3.
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  SELECT x.row_json INTO j FROM dr_export_rows('zzz_fr-v1', 'manifest', 'nircam/zzz_fr', NULL, 1000) x
   WHERE x.row_json->>'product_type' = 'nircam_mosaic';
  IF jsonb_array_length(j->'mosaics') <> 2
     OR j->'mosaics'->0->>'instrument' <> 'nircam' OR j->'mosaics'->0->>'epoch' <> ''
     OR j->'mosaics'->1->>'epoch' <> 'e1' THEN
    RAISE EXCEPTION 'the shared mosaic should name both of its rows, full first: %', j->'mosaics';
  END IF;
  SELECT x.row_json INTO j FROM dr_export_rows('zzz_fr-v1', 'manifest', 'miri/zzz_fr', NULL, 1000) x
   WHERE x.row_json->>'product_type' = 'miri_mosaic';
  IF j->'mosaics' <> '[{"instrument": "miri", "tile": "main", "filter": "f770w", "pixel_scale": "60mas", "extension": "sci", "epoch": ""}]'::jsonb THEN
    RAISE EXCEPTION 'the MIRI mosaic should name itself: %', j->'mosaics';
  END IF;
  IF EXISTS (SELECT 1 FROM dr_export_rows('zzz_fr-v1', 'manifest', 'miri/zzz_fr', NULL, 1000) x
             WHERE x.row_json->>'product_type' <> 'miri_mosaic' AND x.row_json ? 'mosaics') THEN
    RAISE EXCEPTION 'a file that is not a mosaic names one';
  END IF;
  SELECT count(*) - count(DISTINCT x.row_json->>'storage_key') INTO n
    FROM dr_export_rows('zzz_fr-v1', 'manifest', 'nircam/zzz_fr', NULL, 1000) x;
  IF n <> 0 THEN RAISE EXCEPTION 'the manifest export repeats % file(s)', n; END IF;
  PERFORM set_config('request.jwt.claims', '', true);
  RAISE NOTICE 'OK 3: one row per file, every mosaic on it named';

  -- ------------------------------------------------------------------ 4.
  got := pg_temp.zzz_fr_as('authenticated', admin, $q$SELECT (public.dr_set_changes('zzz_fr-v1',
    '{"nircam/zzz_fr": {"changed": false, "added": 0, "removed": 0, "modified": 0, "unchanged": 3},
      "miri/zzz_fr":   {"changed": true,  "added": 6, "removed": 0, "modified": 0, "unchanged": 0}}'))::text$q$);
  IF got LIKE 'ERR:%' THEN RAISE EXCEPTION 'dr_set_changes should accept the release''s components, got %', got; END IF;
  SELECT * INTO r FROM dr_releases WHERE tag = 'zzz_fr-v1';
  IF (r.counts->'changes'->'miri/zzz_fr'->>'changed')::boolean IS NOT TRUE
     OR (r.counts->'changes'->'nircam/zzz_fr'->>'changed')::boolean IS NOT FALSE
     OR NOT (r.counts ? 'by_component') THEN
    RAISE EXCEPTION 'counts.changes was not recorded beside the other counts: %', r.counts;
  END IF;
  got := pg_temp.zzz_fr_as('authenticated', admin, $q$SELECT (public.dr_set_changes('zzz_fr-v1',
    '{"acswfc/zzz_fr": {"changed": true, "added": 1, "removed": 0, "modified": 0, "unchanged": 0}}'))::text$q$);
  IF got NOT LIKE 'ERR: acswfc/zzz_fr is not a component of release%' THEN RAISE EXCEPTION 'a foreign component should be refused, got %', got; END IF;
  got := pg_temp.zzz_fr_as('authenticated', admin, $q$SELECT (public.dr_set_changes('zzz_fr-v1', '{"miri/zzz_fr": {"changed": true}}'))::text$q$);
  IF got NOT LIKE 'ERR: component miri/zzz_fr: expected%' THEN RAISE EXCEPTION 'a short entry should be refused, got %', got; END IF;
  got := pg_temp.zzz_fr_as('anon', NULL, $q$SELECT (public.dr_set_changes('zzz_fr-v1', '{}'))::text$q$);
  IF got NOT LIKE 'ERR:%' THEN RAISE EXCEPTION 'anon could call dr_set_changes'; END IF;
  UPDATE dr_releases SET state = 'published', published_at = now() WHERE tag = 'zzz_fr-v1';
  got := pg_temp.zzz_fr_as('authenticated', admin, $q$SELECT (public.dr_set_changes('zzz_fr-v1', '{}'))::text$q$);
  IF got NOT LIKE 'ERR: release zzz_fr-v1 is published%' THEN RAISE EXCEPTION 'a published release should be refused, got %', got; END IF;
  RAISE NOTICE 'OK 4: what changed, per component, before publication only';

  -- ------------------------------------------------------------------ 5.
  got := pg_temp.zzz_fr_as('authenticated', admin, $q$SELECT (public.dr_retire('zzz_fr-v1'))->>'state'$q$);
  IF got <> 'retired' THEN RAISE EXCEPTION 'the retire should succeed, got %', got; END IF;
  IF (SELECT array_agg(DISTINCT product_type ORDER BY product_type) FROM dr_manifest WHERE tag = 'zzz_fr-v1' AND byte_state = 'retired')
       IS DISTINCT FROM ARRAY['miri_expmap', 'miri_mosaic', 'nircam_expmap', 'nircam_mosaic'] THEN
    RAISE EXCEPTION 'a retired field release should give up the mosaics and exposure maps of every instrument, got %',
      (SELECT array_agg(DISTINCT product_type ORDER BY product_type) FROM dr_manifest WHERE tag = 'zzz_fr-v1' AND byte_state = 'retired');
  END IF;
  RAISE NOTICE 'OK 5: retire gives up every instrument''s mosaics and exposure maps';

  -- ------------------------------------------------------------------ 6.
  got := pg_temp.zzz_fr_as('authenticated', admin, $q$SELECT layout_key FROM public.get_nircam_field_summary('zzz_fm')$q$);
  IF got IS DISTINCT FROM 'data/products/miri/zzz_fm/zzz_fm_layout.png' THEN
    RAISE EXCEPTION 'a MIRI-only field should show MIRI''s layout, got %', got;
  END IF;
  got := pg_temp.zzz_fr_as('authenticated', admin, $q$SELECT layout_key FROM public.get_nircam_field_summary('zzz_fr')$q$);
  IF got IS DISTINCT FROM 'data/products/nircam/zzz_fr/zzz_fr_layout.png' THEN
    RAISE EXCEPTION 'a field with NIRCam should show NIRCam''s layout, got %', got;
  END IF;
  RAISE NOTICE 'OK 6: the layout of a field without NIRCam is its first other instrument''s';
END $$;

ROLLBACK;
\echo 'check_dr_field_release: OK'

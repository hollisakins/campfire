-- =============================================================================
-- Retire a field release (docs/design-nircam-field-releases.md §4.5)
-- =============================================================================
-- A retired field release stays visible with the list of files it contained;
-- its mosaics and exposure maps (dr_retired_product_types) stop holding their
-- archive objects. On the seed's field release this guard pins:
--   1. before the retire every archived member is referenced, and the retire
--      plan refuses a release that is not retired;
--   2. dr_retire: field releases only, from published only, admin only; one
--      retire_dr event; a second call is a no-op;
--   3. after it: a mosaic's archive object only this release named is
--      unreferenced (and listed by dr_retire_archive_plan and
--      archive_collectable), one another release also names stays referenced
--      by that release, a non-mosaic member stays referenced by this one;
--   4. the collection runs with no tag and leaves the release retired; a tag is
--      refused;
--   5. a retired release is terminal: publish, withdraw, purge, re-freeze and
--      the page are refused;
--   6. it stays readable: by a signed-in non-admin and by campfire_reader.
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_dr_retire.sql
\set ON_ERROR_STOP on
BEGIN;

CREATE FUNCTION pg_temp.zzz_as(p_role text, p_uid uuid, p_sql text) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE v text;
BEGIN
  PERFORM set_config('request.jwt.claims', json_build_object('sub', p_uid, 'role', p_role)::text, true);
  EXECUTE format('SET LOCAL ROLE %I', p_role);
  EXECUTE p_sql INTO v;
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  RETURN v;
EXCEPTION WHEN OTHERS THEN
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  RETURN 'ERR: ' || SQLERRM;
END $$;
GRANT EXECUTE ON FUNCTION pg_temp.zzz_as(text, uuid, text) TO authenticated;

CREATE FUNCTION pg_temp.zzz_try(p_sql text) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE v text;
BEGIN
  EXECUTE p_sql INTO v;
  RETURN COALESCE(v, 'ok');
EXCEPTION WHEN OTHERS THEN
  RETURN 'ERR: ' || SQLERRM;
END $$;

-- The release under test, two of its mosaics, and the archive objects:
--   A: mosaic 1, named by this release only            -> collectable once retired
--   B: mosaic 2, named by this release AND zzz-other    -> stays (zzz-other)
--   C: a layout figure of this release (not a mosaic)   -> stays (this release)
CREATE TEMP TABLE zzz_r AS
SELECT tag, field FROM dr_releases WHERE scope = 'imaging' AND state = 'published' ORDER BY tag LIMIT 1;

-- The seed holds later releases of the same field with the same mosaics. This
-- guard is about one release and the others it builds itself (zzz-other,
-- zzz-frozen), so the seed's later ones give up their file lists here.
DELETE FROM dr_manifest m USING dr_releases o, zzz_r r
 WHERE m.tag = o.tag AND o.scope = 'imaging' AND o.field = r.field AND o.tag <> r.tag;

CREATE TEMP TABLE zzz_m AS
SELECT m.storage_key, m.content_hash, m.backend, m.bucket, m.size_bytes,
       row_number() OVER (ORDER BY m.storage_key) AS n
FROM dr_manifest m JOIN zzz_r r ON r.tag = m.tag
WHERE m.product_type = 'nircam_mosaic'
ORDER BY m.storage_key LIMIT 2;

CREATE TEMP TABLE zzz_keys (name text PRIMARY KEY, key text);
INSERT INTO zzz_keys VALUES
  ('A', 'archive/' || repeat('a', 64) || '/products/zzz/a_sci.fits.gz'),
  ('B', 'archive/' || repeat('b', 64) || '/products/zzz/b_sci.fits.gz'),
  ('C', 'archive/' || repeat('c', 64) || '/products/zzz/layout.png');

DO $$
DECLARE
  v_tag text; v_field text;
  m1 zzz_m%ROWTYPE; m2 zzz_m%ROWTYPE;
  ka text; kb text; kc text;
BEGIN
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  SELECT tag, field INTO v_tag, v_field FROM zzz_r;
  IF v_tag IS NULL THEN RAISE EXCEPTION 'seed: need a published NIRCam field release'; END IF;
  IF (SELECT count(*) FROM zzz_m) <> 2 THEN RAISE EXCEPTION 'seed: the field release needs two mosaics'; END IF;
  SELECT * INTO m1 FROM zzz_m WHERE n = 1;
  SELECT * INTO m2 FROM zzz_m WHERE n = 2;
  SELECT key INTO ka FROM zzz_keys WHERE name = 'A';
  SELECT key INTO kb FROM zzz_keys WHERE name = 'B';
  SELECT key INTO kc FROM zzz_keys WHERE name = 'C';

  -- every member archived, as a published release is
  UPDATE dr_manifest SET byte_state = 'copied',
         archive_key = 'archive/' || substr(content_hash, 8) || '/' || regexp_replace(storage_key, '^data/', '')
   WHERE tag = v_tag;
  UPDATE dr_manifest SET archive_key = ka WHERE tag = v_tag AND storage_key = m1.storage_key;
  UPDATE dr_manifest SET archive_key = kb WHERE tag = v_tag AND storage_key = m2.storage_key;
  INSERT INTO dr_manifest (tag, storage_key, component, field, product_type, backend, bucket, content_hash, size_bytes, byte_state, archive_key)
  VALUES (v_tag, 'data/products/zzz/layout.png', 'nircam/' || v_field, v_field, 'nircam_layout', m1.backend, m1.bucket,
          'sha256:' || repeat('c', 64), 30, 'copied', kc);

  -- another published release of the field holding mosaic 2's bytes
  INSERT INTO dr_releases (tag, state, components, scope, field, version_label, frozen_at, published_at)
  VALUES ('zzz-other', 'published', jsonb_build_array('nircam/' || v_field), 'imaging', v_field, 'v9.9', now(), now());
  INSERT INTO dr_manifest (tag, storage_key, component, field, product_type, backend, bucket, content_hash, size_bytes, byte_state, archive_key)
  VALUES ('zzz-other', m2.storage_key, 'nircam/' || v_field, v_field, 'nircam_mosaic', m2.backend, m2.bucket,
          m2.content_hash, m2.size_bytes, 'copied', kb);
  -- and an unpublished one
  INSERT INTO dr_releases (tag, state, components, scope, field, version_label, frozen_at)
  VALUES ('zzz-frozen', 'frozen', jsonb_build_array('nircam/' || v_field), 'imaging', v_field, 'v9.8', now());

  INSERT INTO storage_objects (backend, bucket, storage_key, root, status, content_hash, size_bytes, content_type,
                               product_type, field, archived_from_key, archived_at)
  VALUES (m1.backend, m1.bucket, ka, 'archive', 'archived', m1.content_hash, 10, 'application/gzip',
          'nircam_mosaic', v_field, m1.storage_key, now() - interval '3 days'),
         (m2.backend, m2.bucket, kb, 'archive', 'archived', m2.content_hash, 20, 'application/gzip',
          'nircam_mosaic', v_field, m2.storage_key, now() - interval '2 days'),
         (m1.backend, m1.bucket, kc, 'archive', 'archived', 'sha256:' || repeat('c', 64), 30, 'image/png',
          'nircam_layout', v_field, 'data/products/zzz/layout.png', now() - interval '1 day');
END $$;

-- ------------------------------------------------------------------ 1.
DO $$
DECLARE
  v_tag text; ka text; refs text[]; res text;
BEGIN
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  SELECT tag INTO v_tag FROM zzz_r;
  SELECT key INTO ka FROM zzz_keys WHERE name = 'A';
  IF EXISTS (SELECT 1 FROM unnest(dr_retired_product_types()) t WHERE t !~ '^(nircam|miri|acswfc|wfc3ir)_(mosaic|expmap)$')
     OR cardinality(dr_retired_product_types()) <> 8 THEN
    RAISE EXCEPTION 'dr_retired_product_types changed: % (the design retires mosaics and exposure maps only)', dr_retired_product_types();
  END IF;
  refs := archive_object_references(ka, NULL, NULL);
  IF refs <> ARRAY[v_tag] THEN RAISE EXCEPTION 'A should be referenced before the retire: %', refs; END IF;
  res := pg_temp.zzz_try(format('SELECT count(*)::text FROM dr_retire_archive_plan(%L)', v_tag));
  IF res NOT LIKE 'ERR:%not retired%' THEN RAISE EXCEPTION 'the plan should refuse a published release: %', res; END IF;
END $$;

-- ------------------------------------------------------------------ 2.
DO $$
DECLARE
  v_tag text; v_field text; res text; r dr_releases%ROWTYPE; n_ev int;
  usr uuid := '22222222-2222-2222-2222-222222222222';
BEGIN
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  SELECT tag, field INTO v_tag, v_field FROM zzz_r;

  res := pg_temp.zzz_try($q$SELECT dr_retire('DR-seed')::text$q$);
  IF res NOT LIKE 'ERR:%only a field release is retired%' THEN RAISE EXCEPTION 'a NIRSpec release must be refused: %', res; END IF;
  res := pg_temp.zzz_try($q$SELECT dr_retire('zzz-frozen')::text$q$);
  IF res NOT LIKE 'ERR:%only a published release is retired%' THEN RAISE EXCEPTION 'an unpublished release must be refused: %', res; END IF;
  res := pg_temp.zzz_try($q$SELECT dr_retire('zzz-nope')::text$q$);
  IF res NOT LIKE 'ERR:%no release%' THEN RAISE EXCEPTION 'an unknown tag must be refused: %', res; END IF;
  res := pg_temp.zzz_as('authenticated', usr, format('SELECT dr_retire(%L)::text', v_tag));
  IF res NOT LIKE 'ERR:%' THEN RAISE EXCEPTION 'a non-admin must be refused: %', res; END IF;
  IF has_function_privilege('anon', 'public.dr_retire(text)', 'EXECUTE')
     OR has_function_privilege('anon', 'public.dr_retire_archive_plan(text, bigint, integer)', 'EXECUTE') THEN
    RAISE EXCEPTION 'anon must not execute the retire functions';
  END IF;

  PERFORM dr_retire(v_tag);
  SELECT * INTO r FROM dr_releases WHERE tag = v_tag;
  IF r.state <> 'retired' OR r.retired_at IS NULL OR r.published_at IS NULL THEN
    RAISE EXCEPTION 'retire did not land: state %, retired_at %, published_at %', r.state, r.retired_at, r.published_at;
  END IF;
  -- the files it gave up are marked on its file list; the rest stay archived
  IF EXISTS (SELECT 1 FROM dr_manifest m WHERE m.tag = v_tag
              AND (m.product_type = ANY (dr_retired_product_types())) <> (m.byte_state = 'retired')) THEN
    RAISE EXCEPTION 'exactly the mosaic and exposure-map rows should be byte_state retired';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM dr_manifest m WHERE m.tag = v_tag AND m.byte_state = 'copied') THEN
    RAISE EXCEPTION 'the other members should stay copied';
  END IF;
  PERFORM dr_retire(v_tag);   -- idempotent
  SELECT count(*) INTO n_ev FROM deploy_events
   WHERE action = 'retire_dr' AND metadata->>'dr_tag' = v_tag AND field = v_field;
  IF n_ev <> 1 THEN RAISE EXCEPTION 'expected one retire_dr event, got %', n_ev; END IF;
END $$;

-- ------------------------------------------------------------------ 3.
DO $$
DECLARE
  v_tag text; ka text; kb text; kc text; refs text[]; got text[];
BEGIN
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  SELECT tag INTO v_tag FROM zzz_r;
  SELECT key INTO ka FROM zzz_keys WHERE name = 'A';
  SELECT key INTO kb FROM zzz_keys WHERE name = 'B';
  SELECT key INTO kc FROM zzz_keys WHERE name = 'C';
  refs := archive_object_references(ka, NULL, NULL);
  IF refs <> '{}'::text[] THEN RAISE EXCEPTION 'A should be unreferenced once retired: %', refs; END IF;
  refs := archive_object_references(kb, NULL, NULL);
  IF refs <> ARRAY['zzz-other'] THEN RAISE EXCEPTION 'B should be held by zzz-other alone: %', refs; END IF;
  refs := archive_object_references(kc, NULL, NULL);
  IF refs <> ARRAY[v_tag] THEN RAISE EXCEPTION 'C (not a mosaic) should stay referenced: %', refs; END IF;
  -- the retained-copy way of referencing follows the same rule
  refs := archive_object_references('archive/zzz/none', (SELECT storage_key FROM zzz_m WHERE n = 1),
                                    (SELECT content_hash FROM zzz_m WHERE n = 1));
  IF refs <> '{}'::text[] THEN RAISE EXCEPTION 'a retained copy of a retired mosaic should be unreferenced: %', refs; END IF;

  SELECT array_agg(p.storage_key ORDER BY p.storage_key) INTO got FROM dr_retire_archive_plan(v_tag) p;
  IF got IS DISTINCT FROM ARRAY[ka] THEN RAISE EXCEPTION 'the plan should list exactly A: %', got; END IF;
  SELECT array_agg(c.storage_key ORDER BY c.storage_key) INTO got FROM archive_collectable(0, 2000) c
   WHERE c.storage_key IN (ka, kb, kc);
  IF got IS DISTINCT FROM ARRAY[ka] THEN RAISE EXCEPTION 'archive_collectable should list A and not B or C: %', got; END IF;
END $$;

-- ------------------------------------------------------------------ 4.
DO $$
DECLARE
  v_tag text; ka text; kb text; res text; v_claim uuid; j jsonb; got text[];
BEGIN
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  SELECT tag INTO v_tag FROM zzz_r;
  SELECT key INTO ka FROM zzz_keys WHERE name = 'A';
  SELECT key INTO kb FROM zzz_keys WHERE name = 'B';

  res := pg_temp.zzz_try(format('SELECT dr_archive_collect_begin(ARRAY[%L], %L)::text', ka, v_tag));
  IF res NOT LIKE 'ERR:%retired%' THEN RAISE EXCEPTION 'a collection under the retired tag must be refused: %', res; END IF;
  res := pg_temp.zzz_try(format('SELECT dr_archive_collect_begin(ARRAY[%L])::text', kb));
  IF res NOT LIKE 'ERR:%still referenced%' THEN RAISE EXCEPTION 'B must not be claimable: %', res; END IF;

  j := dr_archive_collect_begin(ARRAY[ka]);
  IF (j->>'claimed')::int <> 1 THEN RAISE EXCEPTION 'A should be claimed: %', j; END IF;
  v_claim := (j->>'claim')::uuid;
  -- an interrupted run resumes: the plan still lists the collecting row
  SELECT array_agg(p.storage_key) INTO got FROM dr_retire_archive_plan(v_tag) p;
  IF got IS DISTINCT FROM ARRAY[ka] THEN RAISE EXCEPTION 'the plan should still list the collecting row: %', got; END IF;
  PERFORM dr_archive_collect_finish(ARRAY[ka], NULL, v_claim);
  IF EXISTS (SELECT 1 FROM storage_objects WHERE storage_key = ka) THEN RAISE EXCEPTION 'A''s registry row should be gone'; END IF;
  IF (SELECT count(*) FROM dr_retire_archive_plan(v_tag)) <> 0 THEN RAISE EXCEPTION 'nothing should be left to collect'; END IF;
  IF (SELECT state FROM dr_releases WHERE tag = v_tag) <> 'retired' THEN RAISE EXCEPTION 'the release must stay retired'; END IF;
  -- the list of files it contained is kept
  IF NOT EXISTS (SELECT 1 FROM dr_manifest WHERE tag = v_tag AND archive_key = ka) THEN
    RAISE EXCEPTION 'the manifest row of a collected mosaic must be kept';
  END IF;
END $$;

-- ------------------------------------------------------------------ 5.
DO $$
DECLARE
  v_tag text; v_field text; res text;
BEGIN
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  SELECT tag, field INTO v_tag, v_field FROM zzz_r;
  res := pg_temp.zzz_try(format('SELECT dr_publish(%L)::text', v_tag));
  IF res NOT LIKE 'ERR:%retired%' THEN RAISE EXCEPTION 'publish must be refused: %', res; END IF;
  res := pg_temp.zzz_try(format('SELECT dr_withdraw(%L, %L)::text', v_tag, 'why'));
  IF res NOT LIKE 'ERR:%retired%' THEN RAISE EXCEPTION 'withdraw must be refused: %', res; END IF;
  res := pg_temp.zzz_try(format('SELECT dr_purge_release(%L)::text', v_tag));
  IF res NOT LIKE 'ERR:%retired%' THEN RAISE EXCEPTION 'purge must be refused: %', res; END IF;
  res := pg_temp.zzz_try(format('SELECT count(*)::text FROM dr_purge_archive_plan(%L)', v_tag));
  IF res NOT LIKE 'ERR:%retired%' THEN RAISE EXCEPTION 'the purge plan must be refused: %', res; END IF;
  res := pg_temp.zzz_try(format('SELECT dr_enqueue_freeze(%L, %L::jsonb, NULL, true)::text', v_tag,
                                jsonb_build_array('imaging/' || v_field)::text));
  IF res NOT LIKE 'ERR:%retired%' THEN RAISE EXCEPTION 're-freeze must be refused: %', res; END IF;
  -- the words stay editable: a retired release keeps its record, and that
  -- record can still be corrected
  res := pg_temp.zzz_try(format('SELECT dr_page_set(%L, %L)::text', v_tag, '# page'));
  IF res LIKE 'ERR:%' OR res NOT LIKE '%retired%' THEN RAISE EXCEPTION 'a retired release''s page should stay editable: %', res; END IF;
END $$;

-- ------------------------------------------------------------------ 6.
DO $$
BEGIN
  IF NOT pg_has_role(current_user, 'campfire_reader', 'SET') THEN
    EXECUTE format('GRANT campfire_reader TO %I WITH SET TRUE', current_user);
  END IF;
END $$;

DO $$
DECLARE
  v_tag text; res text; n int;
  usr uuid := '22222222-2222-2222-2222-222222222222';
BEGIN
  SELECT tag INTO v_tag FROM zzz_r;
  res := pg_temp.zzz_as('authenticated', usr, format('SELECT state FROM dr_releases WHERE tag = %L', v_tag));
  IF res IS DISTINCT FROM 'retired' THEN RAISE EXCEPTION 'a signed-in reader should see the retired release: %', res; END IF;
  res := pg_temp.zzz_as('authenticated', usr, format('SELECT count(*)::text FROM dr_manifest WHERE tag = %L', v_tag));
  IF res::int < 3 THEN RAISE EXCEPTION 'a signed-in reader should see its file list: %', res; END IF;
  res := pg_temp.zzz_as('authenticated', usr, format('SELECT count(*)::text FROM dr_mosaics WHERE tag = %L', v_tag));
  IF res::int < 1 THEN RAISE EXCEPTION 'a signed-in reader should see its mosaic index: %', res; END IF;
  res := pg_temp.zzz_as('authenticated', usr, $q$SELECT count(*)::text FROM dr_releases WHERE tag = 'zzz-frozen'$q$);
  IF res <> '0' THEN RAISE EXCEPTION 'an unpublished release must stay hidden: %', res; END IF;

  PERFORM set_config('request.jwt.claims', '', true);
  SET LOCAL ROLE campfire_reader;
  SELECT count(*) INTO n FROM public.dr_releases WHERE tag = v_tag AND state = 'retired';
  IF n <> 1 THEN RAISE EXCEPTION 'campfire_reader should see the retired release'; END IF;
  SELECT count(*) INTO n FROM public.dr_manifest WHERE tag = v_tag;
  IF n < 3 THEN RAISE EXCEPTION 'campfire_reader should see its file list: %', n; END IF;
  SELECT count(*) INTO n FROM public.dr_releases WHERE tag = 'zzz-frozen';
  IF n <> 0 THEN RAISE EXCEPTION 'campfire_reader must not see an unpublished release'; END IF;
  RESET ROLE;
END $$;

ROLLBACK;
\echo check_dr_retire: ok

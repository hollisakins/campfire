-- =============================================================================
-- The data of a release needs an account: release_data_signed_out() is the
-- one switch, false by default.
-- =============================================================================
--   1. by default a signed-out caller (anon) reads a published release's page
--      (its row, docs, errata, the registry, the withdrawn notice, the field
--      counts of dr_imaging_shapes, the page's figures and a field's layout
--      figure) and none of its data: release_query, release_neighbors and
--      release_summary answer NULL, and no mosaic, field or other manifest
--      row; any account (and the service role) reads the data;
--   2. with the switch open (`SELECT true`) anon reads the data too: the
--      release's rows, its mosaic index, field rows and the manifest rows no
--      program owns (never a program's or a spectrum's), and closing it again
--      closes them;
--   3. the switch is read by every path: the three release functions find
--      their schema through release_data_schema only, every anon policy on
--      the three tables reads release_data_signed_out(), and the SQL endpoint's
--      policies (campfire_reader) do not (it reads as before).
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_release_account_gate.sql
\set ON_ERROR_STOP on
BEGIN;

INSERT INTO dr_releases (tag, state, scope, field, components, version_label, published_at, bundle)
VALUES ('DR-zzz-gate', 'published', 'nirspec', NULL, '["nirspec"]', 'v9.7', now(), '{"storage_key": "dr/DR-zzz-gate/bundle/x/b.tar.gz"}');
INSERT INTO dr_docs (tag, slug, title, markdown, position) VALUES ('DR-zzz-gate', 'zzz-gate', 'zzz', 'zzz', 1);

-- p_sql as p_role (the role setting and the JWT role claim, as PostgREST
-- sets them; p_claims false leaves the claim empty), its one value as text
CREATE FUNCTION pg_temp.zzz_gate_as(p_role text, p_sql text, p_claims boolean DEFAULT true) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE v text;
BEGIN
  PERFORM set_config('request.jwt.claims', CASE WHEN p_claims THEN json_build_object('role', p_role)::text ELSE '' END, true);
  EXECUTE format('SET LOCAL ROLE %I', p_role);
  EXECUTE p_sql INTO v;
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  RETURN coalesce(v, 'null');
EXCEPTION WHEN OTHERS THEN
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  RETURN 'ERR ' || SQLSTATE || ': ' || SQLERRM;
END $$;

-- the switch, as a migration would set it
CREATE FUNCTION pg_temp.zzz_gate_switch(p_open boolean) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  EXECUTE format($f$CREATE OR REPLACE FUNCTION public.release_data_signed_out() RETURNS boolean
    LANGUAGE sql STABLE SET search_path = public, pg_temp AS 'SELECT %s'$f$, CASE WHEN p_open THEN 'true' ELSE 'false' END);
END $$;

-- what anon reads of the release's data, one line: rows of release_query,
-- release_neighbors' next, release_summary's objects, then the imaging
-- field release's mosaics, field rows and manifest rows
CREATE FUNCTION pg_temp.zzz_gate_data(p_role text, p_field_tag text, p_claims boolean DEFAULT true) RETURNS text
LANGUAGE sql AS $$
  SELECT concat_ws(' | ',
    pg_temp.zzz_gate_as(p_role, $q$SELECT jsonb_array_length(public.release_query('DR-zzz-gate', 'objects') -> 'rows')::text$q$, p_claims),
    pg_temp.zzz_gate_as(p_role, $q$SELECT public.release_neighbors('DR-zzz-gate', 'objects', NULL, NULL, 'asc', 'object_name', 'A') ->> 'next'$q$, p_claims),
    pg_temp.zzz_gate_as(p_role, $q$SELECT public.release_summary('DR-zzz-gate') -> 'totals' ->> 'n_objects'$q$, p_claims),
    pg_temp.zzz_gate_as(p_role, format($q$SELECT count(*)::text FROM public.dr_mosaics WHERE tag = %L$q$, p_field_tag), p_claims),
    pg_temp.zzz_gate_as(p_role, format($q$SELECT count(*)::text FROM public.dr_fields WHERE tag = %L$q$, p_field_tag), p_claims),
    pg_temp.zzz_gate_as(p_role, format($q$SELECT count(*)::text FROM public.dr_manifest WHERE tag = %L$q$, p_field_tag), p_claims))
$$;

DO $$
DECLARE
  tag_field text; got text; want text;
  n_mosaics int; n_fields int; n_free int; n_page int;
BEGIN
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  PERFORM dr_index_begin('DR-zzz-gate', 'release', 'spectroscopy/1', '[
    {"name": "objects", "key": ["object_id"], "columns": [
       {"name": "object_id", "type": "int64"}, {"name": "object_name", "type": "string"}]},
    {"name": "spectra", "key": ["spectrum_id"], "columns": [
       {"name": "spectrum_id", "type": "int64"}, {"name": "spectrum_name", "type": "string"}, {"name": "object_id", "type": "int64"},
       {"name": "grating", "type": "string"}, {"name": "program_slug", "type": "string"}, {"name": "observation", "type": "string"},
       {"name": "field", "type": "string"}, {"name": "target_name", "type": "string"}, {"name": "file_size", "type": "int64"},
       {"name": "crds_context", "type": "string"}, {"name": "cfpipe_version", "type": "string"}, {"name": "cal_version", "type": "string"},
       {"name": "reduced_at", "type": "string"}]}
  ]');
  PERFORM dr_index_load('DR-zzz-gate', 'release', 'objects', '[
    {"object_id": 1, "object_name": "A"}, {"object_id": 2, "object_name": "B"}]');
  PERFORM dr_index_load('DR-zzz-gate', 'release', 'spectra', '[
    {"spectrum_id": 10, "spectrum_name": "a_prism", "object_id": 1, "grating": "PRISM", "program_slug": "glass", "observation": "glass_p1",
     "field": "cosmos", "target_name": "glass_1", "file_size": 100}]');
  PERFORM dr_index_seal('DR-zzz-gate', 'release');

  -- the seed's field release, with a page figure of its own
  SELECT tag INTO tag_field FROM dr_releases r WHERE state = 'published' AND scope = 'imaging'
    AND EXISTS (SELECT 1 FROM dr_mosaics m WHERE m.tag = r.tag AND m.deploy_status = 'published')
    AND EXISTS (SELECT 1 FROM dr_manifest m WHERE m.tag = r.tag AND m.product_type LIKE '%\_layout')
    ORDER BY tag LIMIT 1;
  IF tag_field IS NULL THEN RAISE EXCEPTION 'the seed should hold a published field release with mosaics and a layout figure'; END IF;
  INSERT INTO dr_manifest (tag, storage_key, component, product_type, backend, bucket, content_hash, size_bytes, byte_state, archive_key)
  VALUES (tag_field, 'dr/' || tag_field || '/page/0123456789abcdef/fig.png', 'page', 'dr_page_asset', 'osn', 'data',
          'sha256:' || repeat('a9', 32), 10, 'copied', 'dr/' || tag_field || '/page/0123456789abcdef/fig.png');
  SELECT count(*) INTO n_mosaics FROM dr_mosaics WHERE tag = tag_field AND deploy_status = 'published';
  SELECT count(*) INTO n_fields FROM dr_fields f WHERE f.tag = tag_field
    AND EXISTS (SELECT 1 FROM dr_mosaics ni WHERE ni.tag = f.tag AND ni.field = f.field AND ni.deploy_status = 'published');
  SELECT count(*) INTO n_free FROM dr_manifest WHERE tag = tag_field AND spectrum_name IS NULL AND program_slug IS NULL;
  SELECT count(*) INTO n_page FROM dr_manifest WHERE tag = tag_field AND spectrum_name IS NULL AND program_slug IS NULL
    AND (component = 'page' OR product_type LIKE '%\_layout');
  IF n_free <= n_page OR n_page < 2 THEN
    RAISE EXCEPTION 'the field release should hold page rows (%) and other program-less rows (%)', n_page, n_free;
  END IF;

  -- 1. the default: the page is public, the data needs an account
  IF public.release_data_signed_out() THEN RAISE EXCEPTION 'release_data_signed_out() should be false'; END IF;
  want := format('null | null | null | 0 | 0 | %s', n_page);
  got := pg_temp.zzz_gate_data('anon', tag_field);
  IF got <> want THEN RAISE EXCEPTION 'anon (closed): got [%] expected [%]', got, want; END IF;
  -- the role alone marks a signed-out request (no JWT claim)
  got := pg_temp.zzz_gate_data('anon', tag_field, false);
  IF got <> want THEN RAISE EXCEPTION 'anon without a JWT claim (closed): got [%] expected [%]', got, want; END IF;
  -- an account with no program of its own reads the release's public data, and so does the service role
  FOREACH got IN ARRAY ARRAY['authenticated', 'service_role'] LOOP
    IF pg_temp.zzz_gate_as(got, $q$SELECT jsonb_array_length(public.release_query('DR-zzz-gate', 'objects') -> 'rows')::text$q$) <> '2'
       OR pg_temp.zzz_gate_as(got, $q$SELECT public.release_summary('DR-zzz-gate') -> 'totals' ->> 'n_objects'$q$) <> '2' THEN
      RAISE EXCEPTION '% cannot read the release''s data', got;
    END IF;
  END LOOP;
  -- what the release's page reads signed out
  IF pg_temp.zzz_gate_as('anon', $q$SELECT count(*)::text FROM public.dr_releases WHERE tag = 'DR-zzz-gate'$q$) <> '1'
     OR pg_temp.zzz_gate_as('anon', $q$SELECT count(*)::text FROM public.dr_docs WHERE tag = 'DR-zzz-gate'$q$) <> '1'
     OR pg_temp.zzz_gate_as('anon', $q$SELECT schema_name FROM public.releases WHERE tag = 'DR-zzz-gate'$q$) <> 'rel_dr_zzz_gate'
     OR pg_temp.zzz_gate_as('anon', $q$SELECT coalesce(public.dr_release_notice('DR-zzz-gate')::text, 'none')$q$) <> 'none'
     OR pg_temp.zzz_gate_as('anon', $q$SELECT public.release_data_signed_out()::text$q$) <> 'false' THEN
    RAISE EXCEPTION 'anon lost a read of the release page';
  END IF;
  got := pg_temp.zzz_gate_as('anon', format($q$SELECT s.filters || '/' || s.tiles FROM public.dr_imaging_shapes(ARRAY[%L]) s$q$, tag_field));
  SELECT count(DISTINCT (instrument, filter)) || '/' || count(DISTINCT tile) INTO want
  FROM dr_mosaics WHERE tag = tag_field AND deploy_status = 'published';
  IF got <> want THEN RAISE EXCEPTION 'dr_imaging_shapes signed out: got % expected %', got, want; END IF;
  -- not a release readers cannot see
  UPDATE dr_releases SET state = 'frozen' WHERE tag = tag_field;
  IF pg_temp.zzz_gate_as('anon', format($q$SELECT count(*)::text FROM public.dr_imaging_shapes(ARRAY[%L])$q$, tag_field)) <> '0' THEN
    RAISE EXCEPTION 'dr_imaging_shapes counts an unpublished release signed out';
  END IF;
  UPDATE dr_releases SET state = 'published' WHERE tag = tag_field;
  RAISE NOTICE 'OK 1: signed out, the release page and none of its data; any account reads the data';

  -- 2. the switch open: anon reads the data; closed again: not
  PERFORM pg_temp.zzz_gate_switch(true);
  want := format('2 | B | 2 | %s | %s | %s', n_mosaics, n_fields, n_free);
  got := pg_temp.zzz_gate_data('anon', tag_field);
  IF got <> want THEN RAISE EXCEPTION 'anon (open): got [%] expected [%]', got, want; END IF;
  IF pg_temp.zzz_gate_as('anon', format($q$SELECT count(*)::text FROM public.dr_manifest WHERE tag = %L AND (program_slug IS NOT NULL OR spectrum_name IS NOT NULL)$q$, 'DR-seed')) <> '0' THEN
    RAISE EXCEPTION 'anon (open) reads a program''s or a spectrum''s manifest row';
  END IF;
  -- a withdrawn release stays closed
  UPDATE dr_releases SET state = 'withdrawn', withdrawn_at = now() WHERE tag = 'DR-zzz-gate';
  IF pg_temp.zzz_gate_as('anon', $q$SELECT public.release_query('DR-zzz-gate', 'objects')::text$q$) <> 'null' THEN
    RAISE EXCEPTION 'anon (open) queries a withdrawn release';
  END IF;
  UPDATE dr_releases SET state = 'published', withdrawn_at = NULL WHERE tag = 'DR-zzz-gate';
  PERFORM pg_temp.zzz_gate_switch(false);
  want := format('null | null | null | 0 | 0 | %s', n_page);
  got := pg_temp.zzz_gate_data('anon', tag_field);
  IF got <> want THEN RAISE EXCEPTION 'anon (closed again): got [%] expected [%]', got, want; END IF;
  RAISE NOTICE 'OK 2: with the switch open anon reads the release''s data (never a program''s rows); closed again, not';

  -- 3. every path reads the switch
  FOREACH got IN ARRAY ARRAY['release_query', 'release_neighbors', 'release_summary'] LOOP
    SELECT p.prosrc INTO want FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = 'public' AND p.proname = got;
    IF want NOT LIKE '%v_schema := public.release_data_schema(p_tag);%' OR want LIKE '%public.releases%' THEN
      RAISE EXCEPTION '% does not find its schema through release_data_schema alone', got;
    END IF;
  END LOOP;
  IF (SELECT count(*) FROM pg_policies WHERE schemaname = 'public' AND tablename IN ('dr_manifest', 'dr_mosaics', 'dr_fields')
        AND 'anon' = ANY (roles)) <> 3
     OR EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public' AND tablename IN ('dr_manifest', 'dr_mosaics', 'dr_fields')
                AND 'anon' = ANY (roles) AND (qual NOT LIKE '%release_data_signed_out()%' OR roles <> ARRAY['anon']::name[])) THEN
    RAISE EXCEPTION 'an anon policy on the file list, the mosaic index or the field rows does not read the switch';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public' AND tablename LIKE 'dr\_%'
             AND 'campfire_reader' = ANY (roles) AND qual LIKE '%release_data_signed_out%') THEN
    RAISE EXCEPTION 'a policy of the SQL endpoint reads the switch (campfire_reader reads as before)';
  END IF;
  RAISE NOTICE 'OK 3: the release functions and the anon policies read the switch; the SQL endpoint''s policies do not';
END $$;

ROLLBACK;

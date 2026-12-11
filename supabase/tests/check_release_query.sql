-- =============================================================================
-- release_query: the predicate tree and keyset paging over a release's own
-- schema, on a small release of its own (DR-zzz-rq -> rel_dr_zzz_rq).
-- =============================================================================
--   1. callable by anon, authenticated and service_role (not by the SQL
--      reader, who has the tables); NULL for a tag that is not a published
--      release with a sealed schema;
--   2. a tree selects what the same SQL selects: scalar predicates, lists,
--      bitmasks, a cone, exists over the data model's joins (the cross-matches
--      and their long and wide photometry too), nested; the schema's own
--      model_tables / model_columns are not queried as tables;
--   3. sorting puts missing values last in both directions and breaks ties
--      by the key; walking the pages with the cursor returns every row once,
--      in the order of one query; total counts the filter;
--   4. the compiled SQL names the release schema only, and whatever the
--      release's columns do not allow is refused with 22023 (unknown table,
--      column, operator, sort, limit, a foreign cursor, a live-only column);
--   5. the live compiler is unchanged by the release branch.
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_release_query.sql
\set ON_ERROR_STOP on
BEGIN;

INSERT INTO dr_releases (tag, state, scope, field, components, version_label, published_at, bundle)
VALUES ('DR-zzz-rq', 'published', 'nirspec', NULL, '["nirspec"]', 'v9.6', now(), '{"storage_key": "dr/DR-zzz-rq/bundle/x/b.tar.gz"}'),
       ('DR-zzz-rq2', 'published', 'nirspec', NULL, '["nirspec"]', 'v9.5', now(), '{"storage_key": "dr/DR-zzz-rq2/bundle/x/b.tar.gz"}');

CREATE FUNCTION pg_temp.zzz_as(p_role text, p_sql text) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE v text;
BEGIN
  PERFORM set_config('request.jwt.claims', json_build_object('role', p_role)::text, true);
  EXECUTE format('SET LOCAL ROLE %I', p_role);
  EXECUTE p_sql INTO v;
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  RETURN v;
EXCEPTION WHEN OTHERS THEN
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  RETURN 'ERR ' || SQLSTATE || ': ' || SQLERRM;
END $$;

-- the keys a query returns, in order, as text
CREATE FUNCTION pg_temp.zzz_keys(p_table text, p_key text, p_tree jsonb, p_sort text DEFAULT NULL, p_dir text DEFAULT 'asc') RETURNS text
LANGUAGE sql AS $$
  SELECT COALESCE(string_agg(r ->> p_key, ',' ORDER BY ord), '')
  FROM jsonb_array_elements(public.release_query('DR-zzz-rq', p_table, p_tree, p_sort, p_dir, 1000) -> 'rows') WITH ORDINALITY AS t(r, ord)
$$;

DO $$
DECLARE
  got text; want text; q jsonb; cur jsonb; walked text; n int; pages int;
BEGIN
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  PERFORM dr_index_begin('DR-zzz-rq', 'release', 'spectroscopy/1', '[
    {"name": "objects", "key": ["object_id"], "columns": [
       {"name": "object_id", "type": "int64"}, {"name": "object_name", "type": "string"}, {"name": "ra", "type": "float64"},
       {"name": "dec", "type": "float64"}, {"name": "redshift", "type": "float64"}, {"name": "programs", "type": "list"},
       {"name": "has_photometry", "type": "bool"}]},
    {"name": "spectra", "key": ["spectrum_id"], "columns": [
       {"name": "spectrum_id", "type": "int64"}, {"name": "spectrum_name", "type": "string"}, {"name": "object_id", "type": "int64"},
       {"name": "grating", "type": "string"}, {"name": "signal_to_noise", "type": "float64"}, {"name": "dq_flags", "type": "int64"},
       {"name": "program_slug", "type": "string"}, {"name": "observation", "type": "string"}, {"name": "field", "type": "string"},
       {"name": "target_name", "type": "string"}, {"name": "file_size", "type": "int64"}, {"name": "crds_context", "type": "string"},
       {"name": "cfpipe_version", "type": "string"}, {"name": "jwst_version", "type": "string"}, {"name": "reduced_at", "type": "string"}]},
    {"name": "lines", "key": ["spectrum_id", "line"], "columns": [
       {"name": "spectrum_id", "type": "int64"}, {"name": "line", "type": "string"}, {"name": "snr", "type": "float64"},
       {"name": "flags", "type": "int64"}]},
    {"name": "files", "key": ["path"], "columns": [
       {"name": "path", "type": "string"}, {"name": "spectrum_name", "type": "string"}, {"name": "size_bytes", "type": "int64"}]},
    {"name": "pointings", "key": ["observation", "pointing_id"], "columns": [
       {"name": "observation", "type": "string"}, {"name": "pointing_id", "type": "int64"}, {"name": "ra", "type": "float64"},
       {"name": "gratings", "type": "list"}, {"name": "footprint", "type": "list"}]},
    {"name": "catalog_matches", "key": ["match_id"], "columns": [
       {"name": "match_id", "type": "int64"}, {"name": "object_id", "type": "int64"}, {"name": "catalog_name", "type": "string"},
       {"name": "photo_z", "type": "float64"}]},
    {"name": "photometry", "key": ["match_id", "band"], "columns": [
       {"name": "match_id", "type": "int64"}, {"name": "object_id", "type": "int64"}, {"name": "band", "type": "string"},
       {"name": "flux", "type": "float64"}, {"name": "snr", "type": "float64"}, {"name": "mag", "type": "float64"}]},
    {"name": "photometry_wide", "key": ["match_id"], "columns": [
       {"name": "match_id", "type": "int64"}, {"name": "object_id", "type": "int64"}, {"name": "catalog_name", "type": "string"},
       {"name": "f444w_flux", "type": "float64"}, {"name": "f444w_flux_err", "type": "float64"}]},
    {"name": "photometry_bands", "key": ["catalog_name", "band"], "columns": [
       {"name": "catalog_name", "type": "string"}, {"name": "band", "type": "string"}, {"name": "wav", "type": "float64"}]},
    {"name": "photometry_pz", "key": ["match_id"], "columns": [
       {"name": "match_id", "type": "int64"}, {"name": "object_id", "type": "int64"}, {"name": "pz", "type": "list<float64>"}]}
  ]');
  PERFORM dr_index_load('DR-zzz-rq', 'release', 'objects', '[
    {"object_id": 1, "object_name": "A", "ra": 150.10, "dec": 2.20, "redshift": 7.5, "programs": ["glass", "ceers"], "has_photometry": true},
    {"object_id": 2, "object_name": "B", "ra": 150.11, "dec": 2.21, "redshift": 3.0, "programs": ["ceers"], "has_photometry": false},
    {"object_id": 3, "object_name": "C", "ra": 34.40, "dec": -5.20, "redshift": null, "programs": ["uds"]},
    {"object_id": 4, "object_name": "D", "ra": 34.41, "dec": -5.21, "redshift": 3.0, "programs": ["uds"], "has_photometry": true},
    {"object_id": 5, "object_name": "E", "ra": 359.999, "dec": 0.0, "redshift": null, "programs": null},
    {"object_id": 6, "object_name": "F", "ra": 0.001, "dec": 0.0, "redshift": 9.1, "programs": ["glass"], "has_photometry": true}]');
  PERFORM dr_index_load('DR-zzz-rq', 'release', 'spectra', '[
    {"spectrum_id": 10, "program_slug": "glass", "observation": "glass_p1", "field": "cosmos", "target_name": "glass_1", "file_size": 100, "spectrum_name": "a_prism", "object_id": 1, "grating": "PRISM", "signal_to_noise": 12.5, "dq_flags": 0},
    {"spectrum_id": 11, "program_slug": "ceers", "observation": "ceers_p1", "field": "cosmos", "target_name": "ceers_1", "file_size": 100, "spectrum_name": "a_g395m", "object_id": 1, "grating": "G395M", "signal_to_noise": 4.0, "dq_flags": 5},
    {"spectrum_id": 12, "program_slug": "ceers", "observation": "ceers_p1", "field": "cosmos", "target_name": "ceers_2", "file_size": 100, "spectrum_name": "b_prism", "object_id": 2, "grating": "PRISM", "signal_to_noise": null, "dq_flags": 4},
    {"spectrum_id": 13, "program_slug": "uds", "observation": "uds_p1", "field": "uds", "target_name": "uds_3", "file_size": 100, "spectrum_name": "c_prism", "object_id": 3, "grating": "PRISM", "signal_to_noise": 4.0, "dq_flags": null},
    {"spectrum_id": 14, "program_slug": "uds", "observation": "uds_p1", "field": "uds", "target_name": "uds_4", "file_size": 100, "spectrum_name": "d_g140m", "object_id": 4, "grating": "G140M", "signal_to_noise": 30.0, "dq_flags": 1},
    {"spectrum_id": 15, "program_slug": "glass", "observation": "glass_p1", "field": "cosmos", "target_name": "glass_6", "file_size": 100, "spectrum_name": "f_prism", "object_id": 6, "grating": "PRISM", "signal_to_noise": null, "dq_flags": 0}]');
  PERFORM dr_index_load('DR-zzz-rq', 'release', 'lines', '[
    {"spectrum_id": 10, "line": "OIII5007", "snr": 9.0, "flags": 0}, {"spectrum_id": 10, "line": "Halpha", "snr": 2.0, "flags": 2},
    {"spectrum_id": 11, "line": "OIII5007", "snr": 1.0, "flags": 0}, {"spectrum_id": 14, "line": "Halpha", "snr": 20.0, "flags": 0}]');
  PERFORM dr_index_load('DR-zzz-rq', 'release', 'files', '[
    {"path": "a_prism_spec.fits", "spectrum_name": "a_prism", "size_bytes": 100},
    {"path": "d_g140m_spec.fits", "spectrum_name": "d_g140m", "size_bytes": 5000000000}]');
  -- the cross-matches of A (two catalogs) and D, their bands long and wide
  PERFORM dr_index_load('DR-zzz-rq', 'release', 'catalog_matches', '[
    {"match_id": 100, "object_id": 1, "catalog_name": "CAT", "photo_z": 7.4}, {"match_id": 101, "object_id": 1, "catalog_name": "OTHER", "photo_z": 7.0},
    {"match_id": 104, "object_id": 4, "catalog_name": "CAT", "photo_z": 2.9}]');
  PERFORM dr_index_load('DR-zzz-rq', 'release', 'photometry', '[
    {"match_id": 100, "object_id": 1, "band": "f444w", "flux": 1.0, "snr": 10.0, "mag": 23.9},
    {"match_id": 100, "object_id": 1, "band": "f150w", "flux": 0.5, "snr": 2.0, "mag": 24.65},
    {"match_id": 104, "object_id": 4, "band": "f444w", "flux": 0.1, "snr": 4.0, "mag": 26.4}]');
  PERFORM dr_index_load('DR-zzz-rq', 'release', 'photometry_wide', '[
    {"match_id": 100, "object_id": 1, "catalog_name": "CAT", "f444w_flux": 1.0, "f444w_flux_err": 0.1},
    {"match_id": 101, "object_id": 1, "catalog_name": "OTHER", "f444w_flux": null, "f444w_flux_err": null},
    {"match_id": 104, "object_id": 4, "catalog_name": "CAT", "f444w_flux": 0.1, "f444w_flux_err": 0.025}]');
  PERFORM dr_index_load('DR-zzz-rq', 'release', 'photometry_bands', '[
    {"catalog_name": "CAT", "band": "f444w", "wav": 4.4}, {"catalog_name": "CAT", "band": "f150w", "wav": 1.5}]');
  PERFORM dr_index_load('DR-zzz-rq', 'release', 'photometry_pz', '[{"match_id": 100, "object_id": 1, "pz": [0.1, 0.9]}]');
  PERFORM dr_index_load('DR-zzz-rq', 'release', 'pointings', '[
    {"observation": "glass_p1", "pointing_id": 2, "ra": 150.2, "gratings": ["PRISM"], "footprint": null},
    {"observation": "glass_p1", "pointing_id": 1, "ra": 150.1, "gratings": ["PRISM", "G395M"], "footprint": ["150.1", "2.2"]}]');

  -- 1. who, and which releases
  IF public.release_query('DR-zzz-rq', 'objects') IS NOT NULL THEN RAISE EXCEPTION 'a release being loaded answers queries'; END IF;
  PERFORM dr_index_seal('DR-zzz-rq', 'release');
  FOREACH got IN ARRAY ARRAY['anon', 'authenticated', 'service_role'] LOOP
    IF pg_temp.zzz_as(got, $q$SELECT jsonb_array_length(public.release_query('DR-zzz-rq', 'objects') -> 'rows')::text$q$) <> '6' THEN
      RAISE EXCEPTION '% cannot query the release', got;
    END IF;
  END LOOP;
  IF has_function_privilege('campfire_reader', 'public.release_query(text, text, jsonb, text, text, integer, jsonb, boolean, integer)', 'EXECUTE')
     OR has_function_privilege('anon', 'public.dr_schema_query(text, text, jsonb, text, text, integer, jsonb, boolean, integer)', 'EXECUTE')
     OR has_function_privilege('anon', 'public.release_query_whitelist(text)', 'EXECUTE')
     OR has_function_privilege('anon', 'public.release_query_correlations(text)', 'EXECUTE')
     OR has_function_privilege('anon', 'public.catalog_query_node_sql(jsonb, text, text, text, integer, integer, jsonb)', 'EXECUTE') THEN
    RAISE EXCEPTION 'the SQL reader can execute release_query, or anon one of its helpers';
  END IF;
  IF public.release_query('DR-zzz-rq2', 'objects') IS NOT NULL OR public.release_query('no-such-tag', 'objects') IS NOT NULL THEN
    RAISE EXCEPTION 'a release without a schema, or an unknown tag, answers queries';
  END IF;
  UPDATE dr_releases SET state = 'withdrawn' WHERE tag = 'DR-zzz-rq';
  IF pg_temp.zzz_as('anon', $q$SELECT coalesce(public.release_query('DR-zzz-rq', 'objects')::text, 'null')$q$) <> 'null' THEN
    RAISE EXCEPTION 'a withdrawn release answers queries';
  END IF;
  UPDATE dr_releases SET state = 'published' WHERE tag = 'DR-zzz-rq';
  RAISE NOTICE 'OK 1: anon, authenticated and service_role query a published release with a sealed schema, and nothing else';

  -- 2. a tree selects what the same SQL selects
  IF pg_temp.zzz_keys('objects', 'object_id', NULL) <> '1,2,3,4,5,6' THEN RAISE EXCEPTION 'no tree should select every row in key order'; END IF;
  IF pg_temp.zzz_keys('objects', 'object_id', '{"col": "redshift", "op": "between", "v": [3, 8]}') <> '1,2,4' THEN RAISE EXCEPTION 'between'; END IF;
  IF pg_temp.zzz_keys('objects', 'object_id', '{"col": "redshift", "op": "is_null"}') <> '3,5' THEN RAISE EXCEPTION 'is_null'; END IF;
  IF pg_temp.zzz_keys('objects', 'object_id', '{"col": "programs", "op": "has", "v": "glass"}') <> '1,6' THEN RAISE EXCEPTION 'list has'; END IF;
  IF pg_temp.zzz_keys('objects', 'object_id', '{"col": "programs", "op": "overlaps", "v": ["uds", "ceers"]}') <> '1,2,3,4' THEN RAISE EXCEPTION 'list overlaps'; END IF;
  IF pg_temp.zzz_keys('objects', 'object_id', '{"or": [{"col": "has_photometry", "op": "eq", "v": false}, {"col": "object_name", "op": "in", "v": ["C", "F"]}]}') <> '2,3,6' THEN RAISE EXCEPTION 'or / bool / in'; END IF;
  IF pg_temp.zzz_keys('spectra', 'spectrum_id', '{"col": "dq_flags", "op": "anybits", "v": 4}') <> '11,12' THEN RAISE EXCEPTION 'anybits'; END IF;
  IF pg_temp.zzz_keys('spectra', 'spectrum_id', '{"col": "dq_flags", "op": "nobits", "v": 5}') <> '10,13,15' THEN RAISE EXCEPTION 'nobits (a missing mask is no bits)'; END IF;
  -- a cone across RA = 0
  IF pg_temp.zzz_keys('objects', 'object_id', '{"cone": {"ra": 0, "dec": 0, "radius": 0.01}}') <> '5,6' THEN RAISE EXCEPTION 'cone'; END IF;
  -- exists over the data model's joins
  IF pg_temp.zzz_keys('objects', 'object_id', '{"exists": "spectra", "where": [{"col": "grating", "op": "eq", "v": "PRISM"}]}') <> '1,2,3,6' THEN RAISE EXCEPTION 'exists spectra'; END IF;
  IF pg_temp.zzz_keys('objects', 'object_id', '{"exists": "spectra", "not": true}') <> '5' THEN RAISE EXCEPTION 'not exists'; END IF;
  IF pg_temp.zzz_keys('objects', 'object_id', '{"exists": "lines", "where": [{"col": "line", "op": "eq", "v": "Halpha"}, {"col": "snr", "op": "gte", "v": 5}]}') <> '4' THEN RAISE EXCEPTION 'exists lines through spectra'; END IF;
  IF pg_temp.zzz_keys('objects', 'object_id', '{"exists": "files"}') <> '1,4' THEN RAISE EXCEPTION 'exists files through spectra'; END IF;
  IF pg_temp.zzz_keys('spectra', 'spectrum_id', '{"and": [{"exists": "objects", "where": [{"col": "redshift", "op": "gt", "v": 5}]}, {"exists": "lines", "where": [{"col": "line", "op": "ilike", "v": "oiii%"}]}]}') <> '10,11' THEN RAISE EXCEPTION 'spectra with parent and child'; END IF;
  IF pg_temp.zzz_keys('lines', 'line', '{"exists": "spectra", "where": [{"exists": "objects", "where": [{"col": "object_name", "op": "eq", "v": "D"}]}]}') <> 'Halpha' THEN RAISE EXCEPTION 'nested exists'; END IF;
  IF pg_temp.zzz_keys('files', 'path', '{"col": "size_bytes", "op": "lt", "v": 1000}') <> 'a_prism_spec.fits' THEN RAISE EXCEPTION 'files'; END IF;
  RAISE NOTICE 'OK 2: scalar, list, bitmask, cone and exists predicates select what the same SQL selects';

  -- 3. sorting, paging, total
  SELECT string_agg(object_id::text, ',' ORDER BY redshift ASC NULLS LAST, object_id) INTO want FROM rel_dr_zzz_rq.objects;
  IF pg_temp.zzz_keys('objects', 'object_id', NULL, 'redshift', 'asc') <> want OR want <> '2,4,1,6,3,5' THEN RAISE EXCEPTION 'sort asc: %', want; END IF;
  SELECT string_agg(object_id::text, ',' ORDER BY redshift DESC NULLS LAST, object_id) INTO want FROM rel_dr_zzz_rq.objects;
  IF pg_temp.zzz_keys('objects', 'object_id', NULL, 'redshift', 'desc') <> want OR want <> '6,1,2,4,3,5' THEN RAISE EXCEPTION 'sort desc: %', want; END IF;
  FOREACH got IN ARRAY ARRAY['asc', 'desc'] LOOP
    FOR n IN 1 .. 3 LOOP        -- page sizes 1, 2, 3: ties and nulls fall on page edges
      walked := ''; cur := NULL; pages := 0;
      LOOP
        q := public.release_query('DR-zzz-rq', 'spectra', NULL, 'signal_to_noise', got, n, cur);
        walked := walked || (SELECT COALESCE(string_agg(r ->> 'spectrum_id', ','), '') FROM jsonb_array_elements(q -> 'rows') r) || ',';
        cur := q -> 'next'; pages := pages + 1;
        EXIT WHEN cur IS NULL OR cur = 'null'::jsonb OR pages > 20;
      END LOOP;
      IF rtrim(walked, ',') <> pg_temp.zzz_keys('spectra', 'spectrum_id', NULL, 'signal_to_noise', got) OR pages > 20 THEN
        RAISE EXCEPTION 'paging % by % rows walked % (one query: %)', got, n, walked, pg_temp.zzz_keys('spectra', 'spectrum_id', NULL, 'signal_to_noise', got);
      END IF;
    END LOOP;
  END LOOP;
  -- a two-column key pages too, and a text sort
  q := public.release_query('DR-zzz-rq', 'lines', NULL, 'line', 'asc', 3);
  IF (SELECT string_agg(r ->> 'line', ',') FROM jsonb_array_elements(q -> 'rows') r) <> 'Halpha,Halpha,OIII5007'
     OR jsonb_array_length(public.release_query('DR-zzz-rq', 'lines', NULL, 'line', 'asc', 3, q -> 'next') -> 'rows') <> 1 THEN
    RAISE EXCEPTION 'paging a two-column key';
  END IF;
  q := public.release_query('DR-zzz-rq', 'objects', '{"col": "redshift", "op": "not_null"}', NULL, 'asc', 2, NULL, true);
  IF (q ->> 'total')::int <> 4 OR jsonb_array_length(q -> 'rows') <> 2 OR q -> 'next' = 'null'::jsonb THEN RAISE EXCEPTION 'total / next: %', q; END IF;
  IF public.release_query('DR-zzz-rq', 'objects', NULL, NULL, 'asc', 6) -> 'next' <> 'null'::jsonb
     OR public.release_query('DR-zzz-rq', 'objects') -> 'total' <> 'null'::jsonb THEN
    RAISE EXCEPTION 'the last page should carry no cursor, and no total unless asked';
  END IF;
  -- numbered pages: an offset walks the same order
  IF public.release_query('DR-zzz-rq', 'objects', NULL, 'object_name', 'asc', 2, NULL, false, 2) -> 'rows'
       <> (SELECT jsonb_agg(r ORDER BY ord) FROM jsonb_array_elements(public.release_query('DR-zzz-rq', 'objects', NULL, 'object_name', 'asc', 6) -> 'rows') WITH ORDINALITY AS t(r, ord) WHERE ord IN (3, 4)) THEN
    RAISE EXCEPTION 'an offset does not continue the same order';
  END IF;
  -- previous / next: the neighbours of a row in the same order release_query walks
  q := public.release_neighbors('DR-zzz-rq', 'objects', NULL, 'object_name', 'asc', 'object_name', 'C');
  IF q <> '{"prev": "B", "next": "D", "index": 3, "total": 6}'::jsonb THEN RAISE EXCEPTION 'neighbors: %', q; END IF;
  q := public.release_neighbors('DR-zzz-rq', 'objects', '{"col": "redshift", "op": "not_null"}', 'redshift', 'desc', 'object_name', 'F');
  IF q ->> 'prev' IS NOT NULL OR (q ->> 'index')::int <> 1 OR (q ->> 'total')::int <> 4 THEN RAISE EXCEPTION 'neighbors under a filter: %', q; END IF;
  IF public.release_neighbors('DR-zzz-rq', 'objects', '{"col": "redshift", "op": "not_null"}', NULL, 'asc', 'object_name', 'C') IS NOT NULL
     OR public.release_neighbors('no-such-tag', 'objects', NULL, NULL, 'asc', 'object_name', 'A') IS NOT NULL
     OR pg_temp.zzz_as('anon', $q$SELECT public.release_neighbors('DR-zzz-rq', 'objects', NULL, NULL, 'asc', 'object_name', 'A') ->> 'next'$q$) <> 'B'
     OR pg_temp.zzz_as('anon', $q$SELECT public.release_neighbors('DR-zzz-rq', 'objects', NULL, NULL, 'asc', 'redshift', 'A')::text$q$) NOT LIKE 'ERR 22023:%'
     OR has_function_privilege('anon', 'public.dr_schema_neighbors(text, text, jsonb, text, text, text, text)', 'EXECUTE')
     OR has_function_privilege('anon', 'public.snapshot_neighbors(text, text, jsonb, text, text, text, text)', 'EXECUTE') THEN
    RAISE EXCEPTION 'neighbors: a row outside the filter, an unknown tag, a non-name column or a signed-out snapshot call answered';
  END IF;
  -- a sort by a related table's value: the best Halpha S/N of each object's lines, missing last
  q := public.release_query('DR-zzz-rq', 'objects', NULL, 'max:lines.snr:line=Halpha', 'desc', 6);
  IF (q -> 'rows' -> 0 ->> 'object_name') <> 'D' OR (q -> 'rows' -> 1 ->> 'object_name') <> 'A' OR jsonb_array_length(q -> 'rows') <> 6 THEN
    RAISE EXCEPTION 'sort by a related value: %', (SELECT string_agg(r ->> 'object_name', ',') FROM jsonb_array_elements(q -> 'rows') r);
  END IF;
  IF public.release_query('DR-zzz-rq', 'objects', NULL, 'max:lines.snr:line=Halpha', 'desc', 2) -> 'next' <> 'null'::jsonb
     OR (public.release_neighbors('DR-zzz-rq', 'objects', NULL, 'max:lines.snr:line=Halpha', 'desc', 'object_name', 'A') ->> 'prev') <> 'D' THEN
    RAISE EXCEPTION 'a related-value sort hands out a cursor, or its neighbours disagree with its order';
  END IF;
  FOREACH got IN ARRAY ARRAY[
    $q$SELECT public.release_query('DR-zzz-rq', 'objects', NULL, 'max:lines.line')::text$q$,
    $q$SELECT public.release_query('DR-zzz-rq', 'objects', NULL, 'max:pg_class.oid')::text$q$,
    $q$SELECT public.release_query('DR-zzz-rq', 'objects', NULL, 'max:lines.snr:snr=1')::text$q$,
    $q$SELECT public.release_query('DR-zzz-rq', 'objects', NULL, 'max:lines.snr); DROP TABLE dr_releases; --')::text$q$,
    $q$SELECT public.release_query('DR-zzz-rq', 'lines', NULL, 'max:photometry.snr')::text$q$,
    $q$SELECT public.release_query('DR-zzz-rq', 'objects', NULL, 'max:lines.snr:line=Halpha', 'asc', 2, '{"s": 1, "k": [1]}')::text$q$]
  LOOP
    want := pg_temp.zzz_as('authenticated', got);
    IF want NOT LIKE 'ERR 22023:%' THEN RAISE EXCEPTION 'expected a 22023 refusal for %, got %', got, left(want, 120); END IF;
  END LOOP;
  -- the summary the portal's menus and program pages read: public, counted from the release's own tables
  q := public.release_summary('DR-zzz-rq');
  IF (q -> 'totals' ->> 'n_objects')::int <> 6
     OR jsonb_array_length(q -> 'programs') < 1 OR jsonb_array_length(q -> 'observations') < 1
     OR (SELECT sum((p ->> 'n_observations')::int) FROM jsonb_array_elements(q -> 'programs') p) <> jsonb_array_length(q -> 'observations')
     OR pg_temp.zzz_as('anon', $q$SELECT (public.release_summary('DR-zzz-rq') -> 'totals' ->> 'n_objects')$q$) <> '6'
     OR public.release_summary('no-such-tag') IS NOT NULL THEN
    RAISE EXCEPTION 'release_summary: %', q;
  END IF;
  -- the cross-matches: one row per match, its bands long (band, snr, mag) and wide (<band>_flux)
  IF pg_temp.zzz_keys('objects', 'object_id', '{"exists": "catalog_matches", "where": [{"col": "photo_z", "op": "gt", "v": 7.2}]}') <> '1'
     OR pg_temp.zzz_keys('objects', 'object_id', '{"exists": "photometry", "where": [{"col": "band", "op": "eq", "v": "f444w"}, {"col": "mag", "op": "lt", "v": 25}]}') <> '1'
     OR pg_temp.zzz_keys('objects', 'object_id', '{"exists": "photometry", "where": [{"col": "band", "op": "eq", "v": "f444w"}, {"col": "snr", "op": "gte", "v": 4}]}') <> '1,4'
     OR pg_temp.zzz_keys('objects', 'object_id', '{"exists": "photometry_wide", "where": [{"col": "f444w_flux", "op": "not_null"}]}') <> '1,4'
     OR pg_temp.zzz_keys('spectra', 'spectrum_id', '{"exists": "photometry_wide", "where": [{"col": "f444w_flux", "op": "gt", "v": 0.5}]}') <> '10,11'
     OR pg_temp.zzz_keys('catalog_matches', 'match_id', '{"exists": "photometry", "where": [{"col": "band", "op": "eq", "v": "f150w"}]}') <> '100'
     OR pg_temp.zzz_keys('catalog_matches', 'match_id', '{"exists": "photometry_wide", "where": [{"col": "f444w_flux", "op": "is_null"}]}') <> '101'
     OR pg_temp.zzz_keys('catalog_matches', 'match_id', '{"exists": "photometry_pz"}') <> '100'
     OR pg_temp.zzz_keys('photometry', 'band', '{"exists": "photometry_bands", "where": [{"col": "wav", "op": "lt", "v": 2}]}') <> 'f150w'
     OR pg_temp.zzz_keys('photometry_bands', 'band', '{"exists": "photometry", "where": [{"col": "object_id", "op": "eq", "v": 4}]}') <> 'f444w'
     OR pg_temp.zzz_keys('photometry_wide', 'match_id', '{"exists": "catalog_matches", "where": [{"col": "catalog_name", "op": "eq", "v": "OTHER"}]}') <> '101' THEN
    RAISE EXCEPTION 'the cross-match joins do not select what they should';
  END IF;
  -- sorted by a band: the brightest f444w of each object (wide flux, or long magnitude), missing last
  cur := public.release_query('DR-zzz-rq', 'objects', NULL, 'max:photometry_wide.f444w_flux', 'desc', 6);
  IF (SELECT string_agg(r ->> 'object_id', ',' ORDER BY ord) FROM jsonb_array_elements(cur -> 'rows') WITH ORDINALITY AS t(r, ord)) NOT LIKE '1,4,%'
     OR (SELECT string_agg(r ->> 'object_id', ',' ORDER BY ord) FROM jsonb_array_elements(public.release_query('DR-zzz-rq', 'objects', NULL, 'min:photometry.mag:band=f444w', 'asc', 6) -> 'rows') WITH ORDINALITY AS t(r, ord)) NOT LIKE '1,4,%' THEN
    RAISE EXCEPTION 'a band sort: %', cur;
  END IF;
  -- the menus' bands are the wide table's band columns
  IF public.release_summary('DR-zzz-rq') -> 'bands' <> '["f444w"]'::jsonb THEN
    RAISE EXCEPTION 'release_summary bands: %', public.release_summary('DR-zzz-rq') -> 'bands';
  END IF;
  -- the schema's description of its tables is read in SQL, never as a queried table
  IF public.release_query_whitelist('rel_dr_zzz_rq') ?| ARRAY['model_tables', 'model_columns']
     OR NOT EXISTS (SELECT 1 FROM rel_dr_zzz_rq.model_tables WHERE table_name = 'photometry_wide')
     OR pg_temp.zzz_as('anon', $q$SELECT public.release_query('DR-zzz-rq', 'model_tables')::text$q$) NOT LIKE 'ERR 22023:%' THEN
    RAISE EXCEPTION 'model_tables is queried as a release table';
  END IF;
  -- a list of numbers is not a filter (not in the whitelist), but its rows read as numbers
  IF public.release_query_whitelist('rel_dr_zzz_rq') -> 'photometry_pz' ? 'pz'
     OR public.release_query('DR-zzz-rq', 'photometry_pz') -> 'rows' -> 0 -> 'pz' <> '[0.1, 0.9]'::jsonb THEN
    RAISE EXCEPTION 'photometry_pz.pz: %', public.release_query('DR-zzz-rq', 'photometry_pz');
  END IF;
  -- a value past 32 bits compares as a bigint (a file over 2 GB)
  IF pg_temp.zzz_keys('files', 'path', '{"col": "size_bytes", "op": "gte", "v": 3000000000}') <> 'd_g140m_spec.fits'
     OR pg_temp.zzz_keys('files', 'path', '{"col": "size_bytes", "op": "in", "v": [100, 5000000000]}') <> 'a_prism_spec.fits,d_g140m_spec.fits' THEN
    RAISE EXCEPTION 'a 64-bit integer value does not filter';
  END IF;
  -- the helpers any signed-in account can call say nothing of a schema that is not readable
  UPDATE dr_releases SET state = 'withdrawn' WHERE tag = 'DR-zzz-rq';
  IF pg_temp.zzz_as('authenticated', $q$SELECT public.release_query_whitelist('rel_dr_zzz_rq')::text$q$) <> '{}'
     OR pg_temp.zzz_as('authenticated', $q$SELECT public.release_query_correlations('rel_dr_zzz_rq')::text$q$) <> '{}' THEN
    RAISE EXCEPTION 'the whitelist or the joins of a withdrawn release are told';
  END IF;
  UPDATE dr_releases SET state = 'published' WHERE tag = 'DR-zzz-rq';
  IF pg_temp.zzz_as('authenticated', $q$SELECT (public.release_query_whitelist('rel_dr_zzz_rq') ? 'objects')::text$q$) <> 'true' THEN
    RAISE EXCEPTION 'the whitelist of a published release is empty';
  END IF;
  -- an observation's pointings, in the release's own columns and in order; one without any has an empty list
  IF (SELECT o -> 'pointings' FROM jsonb_array_elements(q -> 'observations') o WHERE o ->> 'observation' = 'glass_p1')
       IS DISTINCT FROM '[{"pointing_id": 1, "ra": 150.1, "gratings": ["PRISM", "G395M"], "footprint": ["150.1", "2.2"]},
                          {"pointing_id": 2, "ra": 150.2, "gratings": ["PRISM"], "footprint": null}]'::jsonb
     OR (SELECT o -> 'pointings' FROM jsonb_array_elements(q -> 'observations') o WHERE o ->> 'observation' = 'uds_p1') <> '[]'::jsonb THEN
    RAISE EXCEPTION 'release_summary pointings: %', q -> 'observations';
  END IF;
  RAISE NOTICE 'OK 3: missing values sort last both ways, ties break by key, the cursor walks every row once, an offset pages the same order, total counts the filter; the summary is public';

  -- 4. only the release schema, and only its columns
  got := public.catalog_query_node_sql('{"exists": "lines", "where": [{"col": "snr", "op": "gt", "v": 1}]}', 'objects', 'r', 'rel:rel_dr_zzz_rq', 0, 1, NULL);
  IF got NOT LIKE '%rel_dr_zzz_rq.lines%' OR got LIKE '%public.%' THEN RAISE EXCEPTION 'the compiled SQL leaves the release schema: %', got; END IF;
  FOREACH got IN ARRAY ARRAY[
    $q$SELECT public.release_query('DR-zzz-rq', 'pg_class')::text$q$,
    $q$SELECT public.release_query('DR-zzz-rq', 'objects', '{"col": "is_public", "op": "eq", "v": true}')::text$q$,
    $q$SELECT public.release_query('DR-zzz-rq', 'objects', '{"col": "redshift\" > 0 OR \"x", "op": "gt", "v": 1}')::text$q$,
    $q$SELECT public.release_query('DR-zzz-rq', 'objects', '{"col": "redshift", "op": "ilike", "v": "x"}')::text$q$,
    $q$SELECT public.release_query('DR-zzz-rq', 'objects', '{"col": "redshift", "op": "gt", "v": "1; DROP TABLE dr_releases"}')::text$q$,
    $q$SELECT public.release_query('DR-zzz-rq', 'objects', '{"exists": "targets"}')::text$q$,
    $q$SELECT public.release_query('DR-zzz-rq', 'objects', '{"exists": "object_list_members"}')::text$q$,
    $q$SELECT public.release_query('DR-zzz-rq', 'objects', NULL, 'programs')::text$q$,
    $q$SELECT public.release_query('DR-zzz-rq', 'objects', NULL, 'nope')::text$q$,
    $q$SELECT public.release_query('DR-zzz-rq', 'objects', NULL, NULL, 'sideways')::text$q$,
    $q$SELECT public.release_query('DR-zzz-rq', 'objects', NULL, NULL, 'asc', 5000)::text$q$,
    $q$SELECT public.release_query('DR-zzz-rq', 'objects', NULL, NULL, 'asc', 5, '{"s": 1, "k": [1, 2]}')::text$q$,
    $q$SELECT public.release_query('DR-zzz-rq', 'objects', NULL, NULL, 'asc', 5, '{"s": 1, "k": ["x"]}')::text$q$,
    $q$SELECT public.release_query('DR-zzz-rq', 'objects', '[1]')::text$q$]
  LOOP
    want := pg_temp.zzz_as('anon', got);
    IF want NOT LIKE 'ERR 22023:%' THEN RAISE EXCEPTION 'expected a 22023 refusal for %, got %', got, left(want, 120); END IF;
  END LOOP;
  IF (SELECT count(*) FROM dr_releases WHERE tag = 'DR-zzz-rq') <> 1 THEN RAISE EXCEPTION 'a refused query changed something'; END IF;
  RAISE NOTICE 'OK 4: the compiled SQL names the release schema only; unknown tables, columns, operators, sorts, limits and cursors are refused';

  -- 5. the live compiler is as it was
  got := public.catalog_query_node_sql('{"exists": "lines", "where": [{"col": "snr", "op": "gt", "v": 1}]}', 'objects', 'r', 'live', 0, 1, NULL);
  IF got <> 'EXISTS (SELECT 1 FROM public.lines x0_1 WHERE x0_1.object_id = r.object_id AND (x0_1.snr > (1)::double precision))' THEN
    RAISE EXCEPTION 'the live compiler changed: %', got;
  END IF;
  RAISE NOTICE 'OK 5: the live compiler is unchanged';
END $$;

ROLLBACK;

-- =============================================================================
-- Data-release exports (P4b, python/dr-format-v1.md) on the seed's DR-seed.
-- =============================================================================
-- DR-seed is frozen by the real freeze from the seeded catalog (seed.sql §13)
-- and nothing changes it afterwards, so for a seeded program P the export
-- partition must equal the live sync RPC's answer for a caller holding P
-- alone -- the design's "built with the scoped sync RPC per program" promise:
--   1. dr_export_partitions lists the 'public' partition of every table with
--      rows and the field-level file lists, with a key-safe storage key; no
--      per-program files (a release is public);
--   2. spectra partition == get_spectra_for_sync([P]) (spectrum_id); line_fits
--      partition == get_line_fits_for_sync([P]) (spectrum_id + staleness); objects
--      partition == get_objects_for_sync([P]) on object_id, n_spectra, gratings
--      (the scoped aggregates); members partition == the NIRSpec members of
--      P; the nircam/<field> partition == the published mosaics;
--   3. keyset paging with a small limit covers each partition exactly once;
--   4. dr_export_begin seeds the ledger idempotently and moves the state;
--      dr_export_mark records files and the last ready one -> exported;
--      dr_export_invalidate sends files back to pending; dr_derive_state
--      gives copying / ready from the member byte states; a published
--      release refuses begin; non-admin refused everywhere.
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_dr_exports.sql
\set ON_ERROR_STOP on
\set ADMIN '11111111-1111-1111-1111-111111111111'
\set USER '22222222-2222-2222-2222-222222222222'
BEGIN;

-- The seed publishes DR-seed; exports are built before publish, so rewind it
-- for this transaction (rolled back at the end).
UPDATE dr_releases SET state = 'frozen', published_at = NULL WHERE tag = 'DR-seed';

CREATE FUNCTION pg_temp.zzz_as(p_role text, p_uid uuid, p_sql text) RETURNS text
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
GRANT EXECUTE ON FUNCTION pg_temp.zzz_as(text, uuid, text) TO authenticated;

DO $$
DECLARE
  prog text; fld text; ftag text; got text; n int; n2 int; bad int;
  pub text[];
  k text;
BEGIN
  -- the direct calls below run as the service role (the builder's identity)
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  -- the seeded program with the most frozen spectra, and the seeded NIRCam field
  SELECT program_slug INTO prog FROM dr_spectra WHERE tag = 'DR-seed' GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1;
  -- (a release has one scope: the field's mosaics are their own release)
  SELECT r.tag, r.field INTO ftag, fld FROM dr_releases r
   WHERE r.scope = 'imaging' AND EXISTS (SELECT 1 FROM dr_manifest m WHERE m.tag = r.tag AND m.component = 'nircam/' || r.field)
   ORDER BY r.tag LIMIT 1;
  IF prog IS NULL OR fld IS NULL THEN RAISE EXCEPTION 'seed: DR-seed lacks spectra (%) or there is no NIRCam field release (%)', prog, fld; END IF;
  IF EXISTS (SELECT 1 FROM dr_manifest m WHERE m.tag = 'DR-seed' AND m.component LIKE 'nircam/%')
     OR EXISTS (SELECT 1 FROM dr_spectra sp WHERE sp.tag = ftag) THEN
    RAISE EXCEPTION 'seed: a release mixes scopes (DR-seed carries NIRCam members, or % carries spectra)', ftag;
  END IF;

  -- ------------------------------------------------------------------ 1.
  SELECT count(*) INTO n FROM dr_export_partitions('DR-seed') p WHERE p.n_rows = 0;
  IF n <> 0 THEN RAISE EXCEPTION 'partitions with zero rows listed: %', n; END IF;
  -- a release is public: no per-program files
  SELECT count(*) INTO n FROM dr_export_partitions('DR-seed') p WHERE p.partition <> 'public';
  IF n <> 0 THEN RAISE EXCEPTION 'DR-seed lists % partition(s) other than the public one', n; END IF;
  SELECT p.storage_key INTO k FROM dr_export_partitions(ftag) p WHERE p.stream = 'manifest' AND p.partition = 'nircam/' || fld;
  IF k <> dr_export_key(ftag, 'manifest', 'nircam/' || fld) OR k !~ ('^dr/[A-Za-z0-9._-]+/exports/manifest/nircam_[A-Za-z0-9._-]+-[0-9a-f]{8}\.jsonl\.gz$') THEN
    RAISE EXCEPTION 'unexpected member key %', k;
  END IF;
  -- a field release exports its member list and nothing else
  SELECT count(*) INTO n FROM dr_export_partitions(ftag) p WHERE NOT (p.stream = 'manifest' AND p.partition = 'nircam/' || fld);
  IF n <> 0 THEN RAISE EXCEPTION 'the field release % lists % partition(s) beyond its member list', ftag, n; END IF;
  -- key-safe names are used as is; others are sanitised + md5-suffixed, so
  -- names that sanitise alike stay distinct (Codex on #600)
  IF dr_export_key('T', 'spectra', prog) <> 'dr/T/exports/spectra/' || prog || '.jsonl.gz' THEN
    RAISE EXCEPTION 'plain slug key altered: %', dr_export_key('T', 'spectra', prog);
  END IF;
  IF dr_export_key('T', 'manifest', 'photometry/goods-n/CAT v1') = dr_export_key('T', 'manifest', 'photometry/goods-n/CAT_v1') THEN
    RAISE EXCEPTION 'export keys collide for names that sanitise alike';
  END IF;
  -- One partition per table, 'public': the programs public at the freeze
  -- (every frozen spectrum of the program is public), as one file. DR-seed
  -- carries every photometry catalog with a frozen cross-match (seed.sql §13).
  IF (SELECT count(*) FROM dr_export_partitions('DR-seed') p WHERE p.partition = 'public') <> 5 THEN
    RAISE EXCEPTION 'expected a public partition for each of the 5 tables, got %',
      (SELECT string_agg(p.stream, ',') FROM dr_export_partitions('DR-seed') p WHERE p.partition = 'public');
  END IF;
  IF (SELECT p.n_rows FROM dr_export_partitions('DR-seed') p WHERE p.stream = 'spectra' AND p.partition = 'public')
     <> (SELECT count(*) FROM dr_spectra WHERE tag = 'DR-seed' AND program_slug = ANY (dr_public_programs('DR-seed'))) THEN
    RAISE EXCEPTION 'public spectra partition row count wrong';
  END IF;
  -- a field release has no programs, so no public partition (checked above:
  -- it lists its member list and nothing else)
  RAISE NOTICE 'OK 1: partitions (program %, field %)', prog, fld;

  -- ------------------------------------------------------------------ 2.
  -- spectra: ids equal the live scoped sync for [prog]
  SELECT count(*) INTO bad FROM (
    SELECT (r.row_json->>'spectrum_id')::int AS spectrum_id FROM dr_export_rows('DR-seed', 'spectra', prog, NULL, 10000) r
    EXCEPT
    SELECT (e->>'spectrum_id')::int FROM get_spectra_for_sync(ARRAY[prog], NULL, NULL, 100000, false, false, NULL) s,
           jsonb_array_elements(s.spectra) e
  ) x;
  SELECT count(*) INTO n2 FROM (
    SELECT (e->>'spectrum_id')::int FROM get_spectra_for_sync(ARRAY[prog], NULL, NULL, 100000, false, false, NULL) s,
           jsonb_array_elements(s.spectra) e
    EXCEPT
    SELECT (r.row_json->>'spectrum_id')::int FROM dr_export_rows('DR-seed', 'spectra', prog, NULL, 10000) r
  ) x;
  IF bad <> 0 OR n2 <> 0 THEN RAISE EXCEPTION 'spectra partition differs from the live sync for %: % extra, % missing', prog, bad, n2; END IF;

  -- line fits: ids and staleness
  SELECT count(*) INTO bad FROM (
    SELECT (r.row_json->>'spectrum_id')::int, (r.row_json->>'stale_redshift')::boolean, (r.row_json->>'stale_spectrum')::boolean
    FROM dr_export_rows('DR-seed', 'line_fits', prog, NULL, 10000) r
    EXCEPT
    SELECT (e->>'spectrum_id')::int, (e->>'stale_redshift')::boolean, (e->>'stale_spectrum')::boolean
    FROM get_line_fits_for_sync(ARRAY[prog], NULL, 100000, false, false, NULL) s, jsonb_array_elements(s.line_fit_records) e
  ) x;
  SELECT count(*) INTO n2 FROM (
    SELECT (e->>'spectrum_id')::int FROM get_line_fits_for_sync(ARRAY[prog], NULL, 100000, false, false, NULL) s, jsonb_array_elements(s.line_fit_records) e
    EXCEPT
    SELECT (r.row_json->>'spectrum_id')::int FROM dr_export_rows('DR-seed', 'line_fits', prog, NULL, 10000) r
  ) x;
  IF bad <> 0 OR n2 <> 0 THEN RAISE EXCEPTION 'line_fits partition differs from the live sync for %: % extra, % missing', prog, bad, n2; END IF;

  -- objects: id set and the scoped aggregates (n_spectra, gratings)
  SELECT count(*) INTO bad FROM (
    SELECT (r.row_json->>'object_id')::int, (r.row_json->>'n_spectra')::int,
           (SELECT array_agg(x ORDER BY x) FROM jsonb_array_elements_text(r.row_json->'gratings') x)
    FROM dr_export_rows('DR-seed', 'objects', prog, NULL, 10000) r
    EXCEPT
    SELECT (e->>'object_id')::int, (e->>'n_spectra')::int,
           (SELECT array_agg(x ORDER BY x) FROM jsonb_array_elements_text(e->'gratings') x)
    FROM get_objects_for_sync(ARRAY[prog], NULL, NULL, 100000, false, false, NULL, NULL) s, jsonb_array_elements(s.objects) e
  ) x;
  SELECT count(*) INTO n2 FROM (
    SELECT (e->>'object_id')::int FROM get_objects_for_sync(ARRAY[prog], NULL, NULL, 100000, false, false, NULL, NULL) s, jsonb_array_elements(s.objects) e
    EXCEPT
    SELECT (r.row_json->>'object_id')::int FROM dr_export_rows('DR-seed', 'objects', prog, NULL, 10000) r
  ) x;
  IF bad <> 0 OR n2 <> 0 THEN RAISE EXCEPTION 'objects partition differs from the live scoped sync for %: % rows differ, % missing', prog, bad, n2; END IF;
  -- nothing in a program's objects file names another program or another
  -- program's spectra (Codex on #600), for every program partition
  SELECT count(*) INTO bad
  FROM (SELECT DISTINCT program_slug FROM dr_spectra WHERE tag = 'DR-seed') pp
  CROSS JOIN LATERAL dr_export_rows('DR-seed', 'objects', pp.program_slug, NULL, 10000) r
  WHERE r.row_json->'programs' <> jsonb_build_array(pp.program_slug)
     OR r.row_json->'evidence_programs' <> jsonb_build_array(pp.program_slug)
     OR EXISTS (SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(r.row_json->'reviewed_spectrum_ids') = 'array'
                                                         THEN r.row_json->'reviewed_spectrum_ids' ELSE '[]'::jsonb END) v
                WHERE NOT EXISTS (SELECT 1 FROM dr_spectra s WHERE s.tag = 'DR-seed' AND s.program_slug = pp.program_slug
                                    AND (s.spectrum_id::text = v #>> '{}' OR s.spectrum_name = v #>> '{}')))
     OR (r.row_json->>'redshift_auto_spectrum_id' IS NOT NULL
         AND NOT EXISTS (SELECT 1 FROM dr_spectra s WHERE s.tag = 'DR-seed' AND s.program_slug = pp.program_slug
                           AND s.spectrum_id = (r.row_json->>'redshift_auto_spectrum_id')::int));
  IF bad <> 0 THEN RAISE EXCEPTION '% objects rows leak another program''s membership or spectra', bad; END IF;
  -- ...and the same for the photometry files
  SELECT count(*) INTO bad
  FROM (SELECT DISTINCT unnest(o.evidence_programs) AS p FROM dr_catalog_matches ph
        JOIN dr_objects o ON o.tag = ph.tag AND o.object_id = ph.object_id WHERE ph.tag = 'DR-seed') pp
  CROSS JOIN LATERAL dr_export_rows('DR-seed', 'catalog_matches', pp.p, NULL, 10000) r
  WHERE r.row_json->'programs' <> jsonb_build_array(pp.p);
  IF bad <> 0 THEN RAISE EXCEPTION '% photometry rows leak another program''s membership', bad; END IF;

  -- members
  SELECT count(*) INTO n FROM dr_export_rows('DR-seed', 'manifest', prog, NULL, 10000) r;
  IF n <> (SELECT count(*) FROM dr_manifest WHERE tag = 'DR-seed' AND program_slug = prog) OR n = 0 THEN
    RAISE EXCEPTION 'manifest partition for % has % rows', prog, n;
  END IF;
  SELECT count(*) INTO n FROM dr_export_rows(ftag, 'manifest', 'nircam/' || fld, NULL, 10000) r;
  IF n <> (SELECT count(DISTINCT file_path) FROM mosaics WHERE instrument = 'nircam' AND field = fld AND deploy_status = 'published') OR n = 0 THEN
    RAISE EXCEPTION 'nircam member partition has % rows', n;
  END IF;
  -- a mosaic's file says which mosaics it is (the mosaics table is built
  -- from these): every frozen mosaic row on that file, the instrument
  -- included; no other file does. One row per file, however many mosaics.
  SELECT count(*) INTO bad FROM dr_export_rows(ftag, 'manifest', 'nircam/' || fld, NULL, 10000) r
   WHERE COALESCE(r.row_json->'mosaics', '[]'::jsonb) IS DISTINCT FROM
         COALESCE((SELECT jsonb_agg(jsonb_build_object('instrument', i.instrument, 'tile', i.tile, 'filter', i.filter,
                                                       'pixel_scale', i.pixel_scale, 'extension', i.extension, 'epoch', i.epoch)
                                    ORDER BY i.instrument, i.tile, i.filter, i.pixel_scale, i.extension, i.epoch NULLS FIRST)
                   FROM dr_mosaics i WHERE i.tag = ftag AND i.file_path = r.row_json->>'storage_key'), '[]'::jsonb)
      OR (r.row_json ? 'mosaics') <> EXISTS (SELECT 1 FROM dr_mosaics i WHERE i.tag = ftag AND i.file_path = r.row_json->>'storage_key');
  IF bad <> 0 THEN RAISE EXCEPTION '% manifest rows carry the wrong mosaic identity', bad; END IF;
  SELECT count(*) - count(DISTINCT r.row_json->>'storage_key') INTO bad FROM dr_export_rows(ftag, 'manifest', 'nircam/' || fld, NULL, 10000) r;
  IF bad <> 0 THEN RAISE EXCEPTION 'the manifest partition repeats % file(s)', bad; END IF;
  IF EXISTS (SELECT 1 FROM dr_export_rows('DR-seed', 'manifest', 'public', NULL, 10000) r WHERE r.row_json ? 'mosaics') THEN
    RAISE EXCEPTION 'a spectrum file carries a mosaic identity';
  END IF;
  -- The 'public' partition is what a reader holding every public program
  -- sees: the live scoped sync for those programs, one row per key.
  pub := dr_public_programs('DR-seed');
  IF cardinality(pub) < 2 THEN RAISE EXCEPTION 'seed: DR-seed needs at least two public programs, has %', cardinality(pub); END IF;
  SELECT count(*) INTO bad FROM (
    (SELECT (r.row_json->>'spectrum_id')::int FROM dr_export_rows('DR-seed', 'spectra', 'public', NULL, 10000) r
     EXCEPT
     SELECT (e->>'spectrum_id')::int FROM get_spectra_for_sync(pub, NULL, NULL, 100000, false, false, NULL) s, jsonb_array_elements(s.spectra) e)
    UNION ALL
    (SELECT (e->>'spectrum_id')::int FROM get_spectra_for_sync(pub, NULL, NULL, 100000, false, false, NULL) s, jsonb_array_elements(s.spectra) e
     EXCEPT
     SELECT (r.row_json->>'spectrum_id')::int FROM dr_export_rows('DR-seed', 'spectra', 'public', NULL, 10000) r)
  ) x;
  IF bad <> 0 THEN RAISE EXCEPTION 'the public spectra partition differs from the live sync of the public programs: % rows', bad; END IF;
  SELECT count(*) INTO bad FROM (
    (SELECT (r.row_json->>'object_id')::int, (r.row_json->>'n_spectra')::int,
            (SELECT array_agg(x ORDER BY x) FROM jsonb_array_elements_text(r.row_json->'gratings') x)
     FROM dr_export_rows('DR-seed', 'objects', 'public', NULL, 10000) r
     EXCEPT
     SELECT (e->>'object_id')::int, (e->>'n_spectra')::int,
            (SELECT array_agg(x ORDER BY x) FROM jsonb_array_elements_text(e->'gratings') x)
     FROM get_objects_for_sync(pub, NULL, NULL, 100000, false, false, NULL, NULL) s, jsonb_array_elements(s.objects) e)
    UNION ALL
    (SELECT (e->>'object_id')::int, (e->>'n_spectra')::int,
            (SELECT array_agg(x ORDER BY x) FROM jsonb_array_elements_text(e->'gratings') x)
     FROM get_objects_for_sync(pub, NULL, NULL, 100000, false, false, NULL, NULL) s, jsonb_array_elements(s.objects) e
     EXCEPT
     SELECT (r.row_json->>'object_id')::int, (r.row_json->>'n_spectra')::int,
            (SELECT array_agg(x ORDER BY x) FROM jsonb_array_elements_text(r.row_json->'gratings') x)
     FROM dr_export_rows('DR-seed', 'objects', 'public', NULL, 10000) r)
  ) x;
  IF bad <> 0 THEN RAISE EXCEPTION 'the public objects partition differs from the live scoped sync of the public programs: % rows', bad; END IF;
  -- one row per object and per photometry row, however many programs hold it,
  -- and each names exactly the public programs that do
  SELECT count(*) - count(DISTINCT r.row_json->>'object_id') INTO bad FROM dr_export_rows('DR-seed', 'objects', 'public', NULL, 10000) r;
  IF bad <> 0 THEN RAISE EXCEPTION 'the public objects partition repeats % object(s)', bad; END IF;
  SELECT count(*) - count(DISTINCT r.row_json->>'match_id') INTO bad FROM dr_export_rows('DR-seed', 'catalog_matches', 'public', NULL, 10000) r;
  IF bad <> 0 THEN RAISE EXCEPTION 'the public photometry partition repeats % row(s)', bad; END IF;
  -- the stream is catalog_matches; the old name is refused, not read
  IF NOT EXISTS (SELECT 1 FROM dr_export_partitions('DR-seed') p WHERE p.stream = 'catalog_matches' AND p.partition = 'public')
     OR EXISTS (SELECT 1 FROM dr_export_partitions('DR-seed') p WHERE p.stream = 'photometry') THEN
    RAISE EXCEPTION 'the cross-matches export as the catalog_matches stream';
  END IF;
  BEGIN
    PERFORM dr_export_rows('DR-seed', 'photometry', 'public', NULL, 1);
    RAISE EXCEPTION 'the old photometry stream name should be refused';
  EXCEPTION WHEN raise_exception THEN
    IF SQLERRM NOT LIKE 'unknown export stream photometry%' THEN RAISE; END IF;
  END;
  -- each band carries its snr and mag (the frozen photometry's), each line its object (the frozen lines')
  SELECT count(*) INTO bad
  FROM dr_export_rows('DR-seed', 'catalog_matches', 'public', NULL, 10000) r
  CROSS JOIN LATERAL jsonb_each(r.row_json->'photometry'->'bands') b
  JOIN dr_photometry p ON p.tag = 'DR-seed' AND p.match_id = (r.row_json->>'match_id')::int AND p.band = b.key
  WHERE NOT (b.value ? 'snr' AND b.value ? 'mag')
     OR (b.value->>'snr')::double precision IS DISTINCT FROM p.snr
     OR (b.value->>'mag')::double precision IS DISTINCT FROM p.mag;
  IF bad <> 0 THEN RAISE EXCEPTION '% exported bands do not carry the frozen snr and mag', bad; END IF;
  IF NOT EXISTS (SELECT 1 FROM dr_export_rows('DR-seed', 'catalog_matches', 'public', NULL, 10000) r
                 CROSS JOIN LATERAL jsonb_each(r.row_json->'photometry'->'bands') b WHERE b.value->>'mag' IS NOT NULL) THEN
    RAISE EXCEPTION 'fixture: no exported band has a magnitude';
  END IF;
  SELECT count(*) INTO bad
  FROM dr_export_rows('DR-seed', 'line_fits', 'public', NULL, 10000) r
  CROSS JOIN LATERAL jsonb_each(r.row_json->'lines') l
  JOIN dr_lines dl ON dl.tag = 'DR-seed' AND dl.spectrum_id = (r.row_json->>'spectrum_id')::int AND dl.line = l.key
  WHERE NOT (l.value ? 'object_id') OR (l.value->>'object_id')::int IS DISTINCT FROM dl.object_id;
  IF bad <> 0 THEN RAISE EXCEPTION '% exported lines do not carry their frozen object_id', bad; END IF;
  -- the automatic redshift's source spectrum under its model name, and only that name
  IF EXISTS (SELECT 1 FROM dr_export_rows('DR-seed', 'objects', 'public', NULL, 10000) r WHERE r.row_json ? 'z_source_spectrum_id')
     OR NOT EXISTS (SELECT 1 FROM dr_export_rows('DR-seed', 'objects', 'public', NULL, 10000) r
                    WHERE r.row_json->>'redshift_auto_spectrum_id' IS NOT NULL) THEN
    RAISE EXCEPTION 'objects rows name their source spectrum redshift_auto_spectrum_id';
  END IF;
  SELECT count(*) INTO bad FROM dr_export_rows('DR-seed', 'objects', 'public', NULL, 10000) r
  JOIN dr_objects o ON o.tag = 'DR-seed' AND o.object_id = (r.row_json->>'object_id')::int
  WHERE r.row_json->'programs' <> to_jsonb(ARRAY(SELECT e FROM unnest(o.evidence_programs) e WHERE e = ANY (pub) ORDER BY e));
  IF bad <> 0 THEN RAISE EXCEPTION '% public objects rows do not name exactly their public programs', bad; END IF;

  -- A program that was not public at the freeze stays out of the public
  -- partition entirely: none of its spectra, files or line fits, and no
  -- object row names it.
  UPDATE dr_spectra SET is_public = false WHERE tag = 'DR-seed' AND program_slug = prog;
  IF prog = ANY (dr_public_programs('DR-seed')) THEN RAISE EXCEPTION 'a program with a proprietary spectrum is listed public'; END IF;
  SELECT count(*) INTO bad FROM dr_export_rows('DR-seed', 'spectra', 'public', NULL, 10000) r WHERE r.row_json->>'program_slug' = prog;
  IF bad <> 0 THEN RAISE EXCEPTION '% spectra of a proprietary program are in the public partition', bad; END IF;
  SELECT count(*) INTO bad FROM dr_export_rows('DR-seed', 'manifest', 'public', NULL, 10000) r WHERE r.row_json->>'program_slug' = prog;
  IF bad <> 0 THEN RAISE EXCEPTION '% files of a proprietary program are in the public partition', bad; END IF;
  SELECT count(*) INTO bad FROM dr_export_rows('DR-seed', 'line_fits', 'public', NULL, 10000) r WHERE r.row_json->>'program_slug' = prog;
  IF bad <> 0 THEN RAISE EXCEPTION '% line fits of a proprietary program are in the public partition', bad; END IF;
  SELECT count(*) INTO bad FROM dr_export_rows('DR-seed', 'objects', 'public', NULL, 10000) r
  WHERE r.row_json->'programs' ? prog OR r.row_json->'evidence_programs' ? prog;
  IF bad <> 0 THEN RAISE EXCEPTION '% public objects rows name a proprietary program', bad; END IF;
  SELECT count(*) INTO bad FROM dr_export_rows('DR-seed', 'catalog_matches', 'public', NULL, 10000) r WHERE r.row_json->'programs' ? prog;
  IF bad <> 0 THEN RAISE EXCEPTION '% public photometry rows name a proprietary program', bad; END IF;
  -- an object held only by that program is not in the public file at all
  SELECT count(*) INTO bad FROM dr_export_rows('DR-seed', 'objects', 'public', NULL, 10000) r
  JOIN dr_objects o ON o.tag = 'DR-seed' AND o.object_id = (r.row_json->>'object_id')::int
  WHERE o.evidence_programs = ARRAY[prog];
  IF bad <> 0 THEN RAISE EXCEPTION '% objects of a proprietary program alone are in the public partition', bad; END IF;
  -- and the release lists no file for it
  IF EXISTS (SELECT 1 FROM dr_export_partitions('DR-seed') p WHERE p.partition = prog) THEN
    RAISE EXCEPTION 'a proprietary program has an export file';
  END IF;
  UPDATE dr_spectra SET is_public = true WHERE tag = 'DR-seed' AND program_slug = prog;

  -- filters: the distinct filters of the object's public frozen spectra
  SELECT count(*) INTO bad FROM dr_export_rows('DR-seed', 'objects', 'public', NULL, 10000) r
  WHERE COALESCE((SELECT array_agg(x ORDER BY x) FROM jsonb_array_elements_text(r.row_json->'filters') x), '{}')
        IS DISTINCT FROM
        COALESCE((SELECT array_agg(DISTINCT sp.filter ORDER BY sp.filter)
                  FROM dr_spectra sp JOIN dr_targets t ON t.tag = sp.tag AND t.target_name = sp.target_name
                  WHERE sp.tag = 'DR-seed' AND t.object_id = (r.row_json->>'object_id')::int AND sp.filter IS NOT NULL
                    AND sp.program_slug = ANY (dr_public_programs('DR-seed'))), '{}');
  IF bad <> 0 THEN RAISE EXCEPTION '% public objects rows with the wrong filters', bad; END IF;
  -- the inspector is a name, never an account id
  SELECT count(*) INTO bad FROM dr_export_rows('DR-seed', 'objects', 'public', NULL, 10000) r
  WHERE r.row_json->>'last_inspected_by' ~ '^[0-9a-f]{8}-[0-9a-f]{4}-' OR r.row_json ? 'last_inspected_by_uuid';
  IF bad <> 0 THEN RAISE EXCEPTION '% public objects rows carry an inspector account id', bad; END IF;
  IF NOT EXISTS (SELECT 1 FROM dr_export_rows('DR-seed', 'objects', 'public', NULL, 10000) r WHERE r.row_json->>'last_inspected_by' IS NOT NULL) THEN
    RAISE EXCEPTION 'no public objects row names its inspector';
  END IF;

  RAISE NOTICE 'OK 2: partitions equal the live scoped sync (spectra, line fits, objects) and the frozen manifest; the public partition equals the sync of the public programs and holds nothing proprietary';

  -- ------------------------------------------------------------------ 3.
  -- keyset paging with limit 7 covers the objects partition exactly once
  DECLARE
    after text := NULL; total int := 0; seen text[] := '{}'; page_n int; last text;
  BEGIN
    LOOP
      SELECT count(*), max(r.next_cursor) INTO page_n, last FROM dr_export_rows('DR-seed', 'objects', prog, after, 7) r;
      SELECT array_cat(seen, array_agg(r.next_cursor)) INTO seen FROM dr_export_rows('DR-seed', 'objects', prog, after, 7) r;
      total := total + page_n;
      EXIT WHEN page_n < 7;
      after := last;
    END LOOP;
    IF total <> (SELECT count(*) FROM dr_export_rows('DR-seed', 'objects', prog, NULL, 10000)) THEN
      RAISE EXCEPTION 'paging covered % rows, expected %', total, (SELECT count(*) FROM dr_export_rows('DR-seed', 'objects', prog, NULL, 10000));
    END IF;
    IF (SELECT count(DISTINCT x) FROM unnest(seen) x) <> total THEN RAISE EXCEPTION 'paging produced duplicates'; END IF;
  END;
  BEGIN
    PERFORM dr_export_rows('DR-seed', 'nope', prog, NULL, 10);
    RAISE EXCEPTION 'unknown stream should raise';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM NOT LIKE 'unknown export stream%' THEN RAISE; END IF;
  END;
  RAISE NOTICE 'OK 3: keyset paging';

  -- ------------------------------------------------------------------ 4.
  got := pg_temp.zzz_as('authenticated', '22222222-2222-2222-2222-222222222222', $q$SELECT (dr_export_begin('DR-seed'))::text$q$);
  IF got NOT LIKE 'ERR: Access denied%' THEN RAISE EXCEPTION 'non-admin begin should be refused, got %', got; END IF;
  got := pg_temp.zzz_as('authenticated', '22222222-2222-2222-2222-222222222222', $q$SELECT count(*)::text FROM dr_export_partitions('DR-seed')$q$);
  IF got NOT LIKE 'ERR: Access denied%' THEN RAISE EXCEPTION 'non-admin partitions should be refused, got %', got; END IF;
  got := pg_temp.zzz_as('authenticated', '22222222-2222-2222-2222-222222222222', $q$SELECT count(*)::text FROM dr_export_rows('DR-seed', 'objects', 'x', NULL, 10)$q$);
  IF got NOT LIKE 'ERR: Access denied%' THEN RAISE EXCEPTION 'non-admin rows should be refused, got %', got; END IF;

  got := pg_temp.zzz_as('authenticated', '11111111-1111-1111-1111-111111111111', $q$SELECT (dr_export_begin('DR-seed'))->>'state'$q$);
  IF got <> 'exporting' THEN RAISE EXCEPTION 'begin should move to exporting, got %', got; END IF;
  -- zzz_as clears the claims on its way out; the direct calls below need them again
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  SELECT count(*) INTO n FROM dr_exports WHERE tag = 'DR-seed';
  IF n <> (SELECT count(*) FROM dr_export_partitions('DR-seed')) OR n = 0 THEN RAISE EXCEPTION 'ledger not seeded (%)', n; END IF;
  -- idempotent: a second begin adds nothing
  got := pg_temp.zzz_as('authenticated', '11111111-1111-1111-1111-111111111111', $q$SELECT (dr_export_begin('DR-seed'))->>'new'$q$);
  IF got <> '0' THEN RAISE EXCEPTION 'second begin inserted % rows', got; END IF;

  -- mark every file ready but one -> still exporting; the last -> exported
  UPDATE dr_exports SET state = 'ready', sha256 = 'sha256:' || repeat('0', 64), size_bytes = 1, rows = 1, built_at = now()
   WHERE tag = 'DR-seed' AND NOT (stream = 'spectra' AND partition = 'public');
  got := pg_temp.zzz_as('authenticated', '11111111-1111-1111-1111-111111111111',
    format($q$SELECT (dr_export_mark('DR-seed', 'spectra', %L, 'building'))->>'state'$q$, 'public'));
  IF got <> 'exporting' THEN RAISE EXCEPTION 'building mark should keep exporting, got %', got; END IF;
  got := pg_temp.zzz_as('authenticated', '11111111-1111-1111-1111-111111111111',
    format($q$SELECT (dr_export_mark('DR-seed', 'spectra', %L, 'failed', NULL, NULL, NULL, 'boom'))->>'state'$q$, 'public'));
  IF got <> 'exporting' OR (SELECT error FROM dr_exports WHERE tag = 'DR-seed' AND stream = 'spectra' AND partition = 'public') <> 'boom' THEN
    RAISE EXCEPTION 'failed mark not recorded (%)', got;
  END IF;
  -- ready only from building: a failed (or pending) file was never built
  got := pg_temp.zzz_as('authenticated', '11111111-1111-1111-1111-111111111111',
    format($q$SELECT (dr_export_mark('DR-seed', 'spectra', %L, 'ready', 'sha256:%s', 123, 45))->>'state'$q$, 'public', repeat('a', 64)));
  IF got NOT LIKE 'ERR: export file spectra % was invalidated while it was being built%' THEN
    RAISE EXCEPTION 'ready without building accepted: %', got;
  END IF;
  got := pg_temp.zzz_as('authenticated', '11111111-1111-1111-1111-111111111111',
    format($q$SELECT (dr_export_mark('DR-seed', 'spectra', %L, 'building'))->>'state'$q$, 'public'));
  got := pg_temp.zzz_as('authenticated', '11111111-1111-1111-1111-111111111111',
    format($q$SELECT (dr_export_mark('DR-seed', 'spectra', %L, 'ready', 'sha256:%s', 123, 45))->>'state'$q$, 'public', repeat('a', 64)));
  IF got <> 'exported' THEN RAISE EXCEPTION 'last ready mark should move to exported, got %', got; END IF;
  IF (SELECT state FROM dr_releases WHERE tag = 'DR-seed') <> 'exported' THEN RAISE EXCEPTION 'release not exported'; END IF;

  -- invalidate: the members files of one partition go back to pending, the
  -- state follows (exporting); a rebuild brings it back to exported; with every
  -- member copied the derived state is ready, and copying while members are
  -- half done (the byte pass in flight)
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  got := (dr_export_invalidate('DR-seed', 'manifest', 'public'))->>'invalidated';
  IF got <> '1' OR (SELECT state FROM dr_exports WHERE tag = 'DR-seed' AND stream = 'manifest' AND partition = 'public') <> 'pending'
     OR (SELECT state FROM dr_releases WHERE tag = 'DR-seed') <> 'exporting' THEN
    RAISE EXCEPTION 'invalidate did not reset the partition (got %, state %)', got, (SELECT state FROM dr_releases WHERE tag = 'DR-seed');
  END IF;
  -- invalidated WHILE building: the builder's ready mark is refused (Codex on #601)
  PERFORM dr_export_mark('DR-seed', 'manifest', 'public', 'building');
  PERFORM dr_export_invalidate('DR-seed', 'manifest', 'public');
  IF (SELECT state FROM dr_exports WHERE tag = 'DR-seed' AND stream = 'manifest' AND partition = 'public') <> 'pending' THEN
    RAISE EXCEPTION 'invalidate should reset a building file';
  END IF;
  BEGIN
    PERFORM dr_export_mark('DR-seed', 'manifest', 'public', 'ready', 'sha256:' || repeat('b', 64), 1, 1);
    RAISE EXCEPTION 'a file invalidated mid-build was marked ready';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM NOT LIKE 'export file manifest % was invalidated while it was being built%' THEN RAISE; END IF;
  END;
  PERFORM dr_export_mark('DR-seed', 'manifest', 'public', 'building');
  IF (dr_export_mark('DR-seed', 'manifest', 'public', 'ready', 'sha256:' || repeat('b', 64), 1, 1))->>'state' <> 'exported' THEN
    RAISE EXCEPTION 'rebuild should return to exported';
  END IF;
  UPDATE dr_manifest SET byte_state = 'copied', archive_key = 'archive/x/' || storage_key WHERE tag = 'DR-seed' AND program_slug = prog;
  IF dr_derive_state('DR-seed') <> 'copying' THEN RAISE EXCEPTION 'half-copied members should derive copying, got %', dr_derive_state('DR-seed'); END IF;
  UPDATE dr_manifest SET byte_state = 'copied', archive_key = 'archive/x/' || storage_key WHERE tag = 'DR-seed';
  IF dr_derive_state('DR-seed') <> 'ready' THEN RAISE EXCEPTION 'all exported + all copied should derive ready, got %', dr_derive_state('DR-seed'); END IF;
  -- a re-run of begin on a ready release is allowed and keeps it ready
  IF (dr_export_begin('DR-seed'))->>'state' <> 'ready' THEN RAISE EXCEPTION 'begin on ready should keep ready'; END IF;
  UPDATE dr_manifest SET byte_state = 'pending', archive_key = NULL WHERE tag = 'DR-seed';
  IF dr_derive_state('DR-seed') <> 'exported' THEN RAISE EXCEPTION 'reverting members should derive exported'; END IF;
  IF (SELECT rows FROM dr_exports WHERE tag = 'DR-seed' AND stream = 'spectra' AND partition = 'public') <> 45
     OR (SELECT error FROM dr_exports WHERE tag = 'DR-seed' AND stream = 'spectra' AND partition = 'public') IS NOT NULL THEN
    RAISE EXCEPTION 'ready mark did not record rows / clear the error';
  END IF;
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  BEGIN
    PERFORM dr_export_mark('DR-seed', 'spectra', 'no_such_program', 'ready');
    RAISE EXCEPTION 'mark of a missing ledger row should raise';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM NOT LIKE 'no ledger row%' THEN RAISE; END IF;
  END;

  -- claims (Codex on #600): building is an atomic claim with a token; a second
  -- run is refused while the claim is fresh; ready / failed must hold it; a
  -- dead run's stale claim is taken over
  DECLARE
    c1 uuid; c2 uuid; res jsonb;
  BEGIN
    PERFORM dr_export_invalidate('DR-seed', 'objects', 'public');
    c1 := (dr_export_mark('DR-seed', 'objects', 'public', 'building'))->>'claim';
    IF c1 IS NULL THEN RAISE EXCEPTION 'building returned no claim'; END IF;
    BEGIN
      PERFORM dr_export_mark('DR-seed', 'objects', 'public', 'building');
      RAISE EXCEPTION 'a second claim on a fresh building row was accepted';
    EXCEPTION WHEN OTHERS THEN
      IF SQLERRM NOT LIKE 'export file objects % is being built by another run%' THEN RAISE; END IF;
    END;
    -- a wrong token cannot finish it, and a stale-claim failure leaves it alone
    BEGIN
      PERFORM dr_export_mark('DR-seed', 'objects', 'public', 'ready', 'sha256:' || repeat('c', 64), 1, 1, NULL, gen_random_uuid());
      RAISE EXCEPTION 'ready with a foreign claim was accepted';
    EXCEPTION WHEN OTHERS THEN
      IF SQLERRM NOT LIKE 'export file objects % is no longer claimed by this run%' THEN RAISE; END IF;
    END;
    res := dr_export_mark('DR-seed', 'objects', 'public', 'failed', NULL, NULL, NULL, 'late', gen_random_uuid());
    IF NOT (res->>'stale_claim')::boolean
       OR (SELECT state FROM dr_exports WHERE tag = 'DR-seed' AND stream = 'objects' AND partition = 'public') <> 'building' THEN
      RAISE EXCEPTION 'a stale failed mark overwrote the claim: %', res;
    END IF;
    -- the holder finishes it; a later loser cannot mark the ready file failed
    PERFORM dr_export_mark('DR-seed', 'objects', 'public', 'ready', 'sha256:' || repeat('c', 64), 1, 1, NULL, c1);
    res := dr_export_mark('DR-seed', 'objects', 'public', 'failed', NULL, NULL, NULL, 'loser', c1);
    IF (SELECT state FROM dr_exports WHERE tag = 'DR-seed' AND stream = 'objects' AND partition = 'public') <> 'ready' THEN
      RAISE EXCEPTION 'the losing run clobbered a ready file';
    END IF;
    BEGIN
      PERFORM dr_export_mark('DR-seed', 'objects', 'public', 'building');
      RAISE EXCEPTION 'claiming a ready file was accepted';
    EXCEPTION WHEN OTHERS THEN
      IF SQLERRM NOT LIKE 'export file objects % is already ready%' THEN RAISE; END IF;
    END;
    -- a dead run's claim older than the ceiling is taken over
    PERFORM dr_export_invalidate('DR-seed', 'objects', 'public');
    c1 := (dr_export_mark('DR-seed', 'objects', 'public', 'building'))->>'claim';
    UPDATE dr_exports SET claimed_at = now() - interval '11 minutes' WHERE tag = 'DR-seed' AND stream = 'objects' AND partition = 'public';
    c2 := (dr_export_mark('DR-seed', 'objects', 'public', 'building'))->>'claim';
    IF c2 IS NULL OR c2 = c1 THEN RAISE EXCEPTION 'stale claim not taken over'; END IF;
    PERFORM dr_export_mark('DR-seed', 'objects', 'public', 'ready', 'sha256:' || repeat('c', 64), 1, 1, NULL, c2);
    IF (SELECT claim_token FROM dr_exports WHERE tag = 'DR-seed' AND stream = 'objects' AND partition = 'public') IS NOT NULL THEN
      RAISE EXCEPTION 'ready did not clear the claim';
    END IF;
    -- a ready file is recorded under its build's key, content hash + claim
    -- (Codex on #600), the same string contentExportKey computes in the builder
    IF (SELECT storage_key FROM dr_exports WHERE tag = 'DR-seed' AND stream = 'objects' AND partition = 'public')
       <> dr_export_content_key(dr_export_key('DR-seed', 'objects', 'public'), 'sha256:' || repeat('c', 64), c2::uuid) THEN
      RAISE EXCEPTION 'ready file not under its build key: %',
        (SELECT storage_key FROM dr_exports WHERE tag = 'DR-seed' AND stream = 'objects' AND partition = 'public');
    END IF;
    IF dr_export_content_key('dr/T/exports/spectra/pub.jsonl.gz', 'sha256:' || repeat('0123456789abcdef', 4),
                             'a1b2c3d4-e5f6-4711-8899-aabbccddeeff')
       <> 'dr/T/exports/spectra/pub.0123456789abcdef.a1b2c3d4.jsonl.gz' THEN
      RAISE EXCEPTION 'content key format drifted from the builder''s';
    END IF;
    -- a rebuild names its own file (the replaced one is the export run's sweep's)
    PERFORM dr_export_invalidate('DR-seed', 'objects', 'public');
    c1 := (dr_export_mark('DR-seed', 'objects', 'public', 'building'))->>'claim';
    -- a purge waits for a live build claim (its upload would outlive the prefix delete)
    BEGIN
      PERFORM dr_purge_release('DR-seed');
      RAISE EXCEPTION 'purge during a live build claim accepted';
    EXCEPTION WHEN OTHERS THEN
      IF SQLERRM NOT LIKE 'release DR-seed is being exported%' THEN RAISE; END IF;
    END;
    PERFORM dr_export_mark('DR-seed', 'objects', 'public', 'ready', 'sha256:' || repeat('d', 64), 1, 1, NULL, c1);
    IF (SELECT storage_key FROM dr_exports WHERE tag = 'DR-seed' AND stream = 'objects' AND partition = 'public')
       <> dr_export_content_key(dr_export_key('DR-seed', 'objects', 'public'), 'sha256:' || repeat('d', 64), c1::uuid) THEN
      RAISE EXCEPTION 'a rebuild should name its own build key';
    END IF;
    PERFORM dr_export_invalidate('DR-seed', 'objects', 'public');
    c1 := (dr_export_mark('DR-seed', 'objects', 'public', 'building'))->>'claim';
    BEGIN
      PERFORM dr_export_mark('DR-seed', 'objects', 'public', 'ready', 'not-a-hash', 1, 1, NULL, c1);
      RAISE EXCEPTION 'ready without a sha256 accepted';
    EXCEPTION WHEN OTHERS THEN
      IF SQLERRM NOT LIKE 'a ready export file needs its sha256%' THEN RAISE; END IF;
    END;
    PERFORM dr_export_mark('DR-seed', 'objects', 'public', 'ready', 'sha256:' || repeat('c', 64), 1, 1, NULL, c1);
  END;

  -- a program slugged exactly like one of the release's components is refused
  -- (its private rows would share the open component file; Codex on #600)
  UPDATE dr_releases SET components = components || to_jsonb(prog) WHERE tag = 'DR-seed';
  UPDATE dr_releases SET components = jsonb_set(components, ARRAY[(jsonb_array_length(components) - 1)::text], to_jsonb('nircam/' || prog))
   WHERE tag = 'DR-seed';
  UPDATE dr_spectra SET program_slug = 'nircam/' || prog WHERE tag = 'DR-seed' AND spectrum_name =
    (SELECT spectrum_name FROM dr_spectra WHERE tag = 'DR-seed' AND program_slug = prog ORDER BY spectrum_name LIMIT 1);
  BEGIN
    PERFORM dr_export_begin('DR-seed');
    RAISE EXCEPTION 'a slug/component collision was accepted';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM NOT LIKE 'release DR-seed has a program slug equal to one of its component names%' THEN RAISE; END IF;
  END;
  UPDATE dr_spectra SET program_slug = prog WHERE tag = 'DR-seed' AND program_slug = 'nircam/' || prog;
  UPDATE dr_releases SET components = components - ('nircam/' || prog) WHERE tag = 'DR-seed';

  -- the builder's end-of-run status: state and not-ready count in one snapshot
  IF (dr_export_status('DR-seed')->>'remaining')::int
       <> (SELECT count(*) FROM dr_exports WHERE tag = 'DR-seed' AND state <> 'ready')
     OR dr_export_status('DR-seed')->>'state' <> (SELECT state FROM dr_releases WHERE tag = 'DR-seed') THEN
    RAISE EXCEPTION 'dr_export_status disagrees with the ledger: %', dr_export_status('DR-seed');
  END IF;

  -- an empty release cannot be exported (it could never become ready)
  INSERT INTO dr_releases (tag, state, components) VALUES ('DR-zzz-empty', 'frozen', '["nirspec"]');
  got := pg_temp.zzz_as('authenticated', '11111111-1111-1111-1111-111111111111', $q$SELECT (dr_export_begin('DR-zzz-empty'))::text$q$);
  IF got NOT LIKE 'ERR: release DR-zzz-empty has nothing to export%' THEN RAISE EXCEPTION 'empty release export: %', got; END IF;
  IF EXISTS (SELECT 1 FROM dr_exports WHERE tag = 'DR-zzz-empty') OR (SELECT state FROM dr_releases WHERE tag = 'DR-zzz-empty') <> 'frozen' THEN
    RAISE EXCEPTION 'refused empty export wrote something';
  END IF;

  -- published: begin refused
  UPDATE dr_releases SET state = 'published', published_at = now() WHERE tag = 'DR-seed';
  got := pg_temp.zzz_as('authenticated', '11111111-1111-1111-1111-111111111111', $q$SELECT (dr_export_begin('DR-seed'))::text$q$);
  IF got NOT LIKE 'ERR: release DR-seed is published%' THEN RAISE EXCEPTION 'begin on a published release should be refused, got %', got; END IF;

  -- readers never see the ledger; admins do
  got := pg_temp.zzz_as('authenticated', '22222222-2222-2222-2222-222222222222', $q$SELECT count(*)::text FROM dr_exports WHERE tag = 'DR-seed'$q$);
  IF got <> '0' THEN RAISE EXCEPTION 'reader sees the ledger: %', got; END IF;
  got := pg_temp.zzz_as('authenticated', '11111111-1111-1111-1111-111111111111', $q$SELECT count(*)::text FROM dr_exports WHERE tag = 'DR-seed'$q$);
  IF got = '0' THEN RAISE EXCEPTION 'admin cannot see the ledger'; END IF;
  RAISE NOTICE 'OK 4: ledger state machine + gates';
END $$;

ROLLBACK;

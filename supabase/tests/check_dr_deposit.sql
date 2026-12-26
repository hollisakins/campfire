-- =============================================================================
-- Publishing a data release as a resumable sequence tied to one DOI
-- (dr_deposits, dr_deposit_series, the dr_deposit_* RPCs and the gate in
-- dr_publish), on DR-seed.
-- =============================================================================
--   1. the publish record and its series are admin-only: no grant to anon or
--      the SQL endpoint's role, nothing read by a non-admin, and no RPC of the
--      sequence runs for a non-admin;
--   2. the record is started for a frozen, unpublished release; an identity
--      (the draft, the DOI) is written once and another value is refused; a
--      sandbox deposit takes a 10.5072 DOI and a real one never does; the
--      release row gets the DOI, marked as a rehearsal;
--   3. the steps go in order: built names the release's bundle, reviewed
--      saves the record's metadata once the checks passed for that bundle (a
--      bundle built again takes the review back), deposited needs the checks
--      and the review, record_published needs the concept DOI and makes the
--      record the latest of its series; the record's metadata is edited once
--      the record is published, also after the release is, and nothing else
--      of a published release's record changes;
--   4. the gate: dr_publish refuses a release with no record, with failed or
--      stale checks, whose DOI record is not published, whose bundle changed
--      after the deposit, and a sandbox deposit unless published as a
--      rehearsal; a published release carries the date its bundle carries;
--   5. once deposited the bundle is not replaced; a published record is never
--      discarded and its release never purged; a deposited release's DOI is
--      its record's;
--   6. publishing without a DOI record is a recorded choice (provider none),
--      and dr_doi_set sets a DOI on a release that is out, as an event;
--   7. the next version of a collection finds its series; one release of a
--      collection is deposited at a time; a collection keeps one series; an unpublished record is discarded and the DOI comes off
--      the release.
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_dr_deposit.sql
\set ON_ERROR_STOP on
BEGIN;

-- a release goes out with its page written (check_dr_page_text.sql)
UPDATE dr_releases SET state = 'frozen', published_at = NULL, doi = NULL, doi_rehearsal = false, concept_doi = NULL,
       page_md = 'The seed release.'
 WHERE tag = 'DR-seed';
DELETE FROM dr_deposits;
DELETE FROM dr_deposit_series;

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
GRANT EXECUTE ON FUNCTION pg_temp.zzz_as(text, uuid, text) TO authenticated, anon;

CREATE FUNCTION pg_temp.zzz_try(p_sql text) RETURNS text
LANGUAGE plpgsql AS $$
BEGIN
  EXECUTE p_sql;
  RETURN 'ok';
EXCEPTION WHEN OTHERS THEN
  RETURN 'ERR: ' || SQLERRM;
END $$;

-- Every member archived (synthetic archive keys), every export file ready, a bundle recorded.
CREATE FUNCTION pg_temp.zzz_make_ready(p_tag text, p_bundle_char text) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE
  c uuid;
  h text := repeat(p_bundle_char, 64);
BEGIN
  IF (SELECT state FROM dr_releases WHERE tag = p_tag) <> 'ready' THEN
    PERFORM dr_export_begin(p_tag);
    c := dr_archive_claim(p_tag);
    PERFORM dr_bytes_mark(p_tag, (
      SELECT jsonb_agg(jsonb_build_object('storage_key', m.storage_key, 'content_hash', m.content_hash, 'state', 'copied',
                                          'archive_key', dr_member_pool(m.program_slug, dr_public_programs(m.tag)) || '/' || md5(m.storage_key) || md5(m.storage_key) || '/' || substr(m.storage_key, 6),
                                          'registry', jsonb_build_object('content_type', 'application/octet-stream')))
      FROM dr_manifest m WHERE m.tag = p_tag AND m.byte_state NOT IN ('copied', 'stamped')), c);
    PERFORM dr_archive_release(p_tag, c);
    PERFORM dr_export_mark(p_tag, e.stream, e.partition, 'building') FROM dr_exports e
     WHERE e.tag = p_tag AND e.state <> 'ready';
    PERFORM dr_export_mark(p_tag, e.stream, e.partition, 'ready', 'sha256:' || repeat('a', 64), 1, 1)
    FROM dr_exports e WHERE e.tag = p_tag AND e.state = 'building';
  END IF;
  PERFORM dr_bundle_set(p_tag, jsonb_build_object(
    'storage_key', 'dr/' || p_tag || '/bundle/' || left(h, 16) || '/campfire-' || p_tag || '.tar.gz',
    'sha256', 'sha256:' || h, 'size_bytes', 10));
  RETURN (SELECT state FROM dr_releases WHERE tag = p_tag);
END $$;

DO $$
DECLARE
  adm uuid := (SELECT id FROM auth.users WHERE email = 'admin@campfire.dev');
  usr uuid := (SELECT id FROM auth.users WHERE email = 'user@campfire.dev');
  got text; d jsonb; r jsonb; t text; role_name text;
  sha_b text := 'sha256:' || repeat('b', 64);
  sha_c text := 'sha256:' || repeat('c', 64);
  ok_checks jsonb := '{"bundle_checksums": {"ok": true, "detail": ""}, "public_files": {"ok": true, "detail": ""}}';
  meta jsonb := '{"description_md": "A release.", "title": "CAMPFIRE NIRSpec release vseed", "creators": [{"name": "A"}], "keywords": ["JWST"]}';
BEGIN
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  IF adm IS NULL OR usr IS NULL THEN RAISE EXCEPTION 'fixture: the seed users are missing'; END IF;

  -- ------------------------------------------------------------------ 1.
  FOREACH t IN ARRAY ARRAY['dr_deposits', 'dr_deposit_series'] LOOP
    FOREACH role_name IN ARRAY ARRAY['anon', 'campfire_reader'] LOOP
      IF has_table_privilege(role_name, 'public.' || t, 'SELECT') THEN
        RAISE EXCEPTION '% may read %', role_name, t;
      END IF;
    END LOOP;
    IF NOT (SELECT relrowsecurity FROM pg_class WHERE oid = ('public.' || t)::regclass) THEN
      RAISE EXCEPTION '% has no row-level security', t;
    END IF;
  END LOOP;
  FOR t IN SELECT p.oid::regprocedure::text FROM pg_proc p
           WHERE p.pronamespace = 'public'::regnamespace
             AND p.proname IN ('dr_deposit_begin', 'dr_deposit_set', 'dr_publish_checks_set', 'dr_deposit_discard',
                               'dr_deposit_series_set', 'dr_doi_set', 'dr_publish') LOOP
    IF has_function_privilege('anon', t, 'EXECUTE') OR has_function_privilege('campfire_reader', t, 'EXECUTE') THEN
      RAISE EXCEPTION 'a signed-out role may execute %', t;
    END IF;
  END LOOP;
  IF (SELECT count(*) FROM pg_proc WHERE pronamespace = 'public'::regnamespace AND proname = 'dr_publish') <> 1 THEN
    RAISE EXCEPTION 'dr_publish has more than one signature';
  END IF;

  IF pg_temp.zzz_make_ready('DR-seed', 'b') <> 'ready' THEN RAISE EXCEPTION 'fixture: DR-seed not ready'; END IF;

  got := pg_temp.zzz_as('authenticated', usr, $q$SELECT dr_deposit_begin('DR-seed', 'zenodo', true)::text$q$);
  IF got NOT LIKE 'ERR: Access denied%' THEN RAISE EXCEPTION 'a non-admin started a deposit: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_begin('DR-seed', 'figshare')$q$);
  IF got NOT LIKE 'ERR: p_provider is zenodo or none%' THEN RAISE EXCEPTION 'unknown provider: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_begin('DR-nope', 'zenodo')$q$);
  IF got NOT LIKE 'ERR: no release DR-nope%' THEN RAISE EXCEPTION 'unknown tag: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('DR-seed', '{"step": "reserved"}')$q$);
  IF got NOT LIKE 'ERR: release DR-seed has no publish record%' THEN RAISE EXCEPTION 'set without begin: %', got; END IF;

  -- ------------------------------------------------------------------ 2.
  d := pg_temp.zzz_as('authenticated', adm, $q$SELECT dr_deposit_begin('DR-seed', 'zenodo', true)::text$q$)::jsonb;
  IF d->>'provider' <> 'zenodo' OR (d->>'sandbox')::boolean IS NOT TRUE OR d->>'collection' <> 'spectroscopy'
     OR d->'series' <> 'null'::jsonb OR d->>'planned_published_at' IS NULL THEN
    RAISE EXCEPTION 'begin: %', d;
  END IF;
  -- asked again: the same record
  IF (dr_deposit_begin('DR-seed', 'zenodo', true)->>'planned_published_at') <> (d->>'planned_published_at')
     OR (SELECT count(*) FROM dr_deposits) <> 1 THEN
    RAISE EXCEPTION 'begin is not idempotent';
  END IF;
  -- the publish record is read by admins alone
  IF pg_temp.zzz_as('authenticated', usr, 'SELECT count(*)::text FROM dr_deposits') <> '0'
     OR pg_temp.zzz_as('authenticated', adm, 'SELECT count(*)::text FROM dr_deposits') <> '1'
     OR pg_temp.zzz_as('anon', NULL, 'SELECT count(*)::text FROM dr_deposits') NOT LIKE 'ERR:%' THEN
    RAISE EXCEPTION 'dr_deposits is read by someone who is not an admin';
  END IF;

  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('DR-seed', '{"step": "reserved", "deposition_id": "501"}')$q$);
  IF got NOT LIKE 'ERR: the reserved step names the draft%' THEN RAISE EXCEPTION 'reserved without a DOI: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('DR-seed', '{"step": "reserved", "deposition_id": "501", "doi": "10.5281/zenodo.501"}')$q$);
  IF got NOT LIKE 'ERR: 10.5281/zenodo.501 does not belong to a sandbox deposit%' THEN
    RAISE EXCEPTION 'a real DOI recorded for a sandbox deposit: %', got;
  END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('DR-seed', '{"doi": "doi:10.5072/zenodo.501"}')$q$);
  IF got NOT LIKE 'ERR: not a DOI%' THEN RAISE EXCEPTION 'a malformed DOI: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('DR-seed', '{"owner": "x"}')$q$);
  IF got NOT LIKE 'ERR: unknown key%' THEN RAISE EXCEPTION 'an unknown key: %', got; END IF;
  PERFORM dr_deposit_set('DR-seed', '{"step": "reserved", "deposition_id": "501", "doi": "10.5072/zenodo.501", "concept_recid": "500"}');
  -- the same facts again are fine (a re-run); another draft or DOI is refused
  PERFORM dr_deposit_set('DR-seed', '{"step": "reserved", "deposition_id": "501", "doi": "10.5072/zenodo.501"}');
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('DR-seed', '{"deposition_id": "777"}')$q$);
  IF got NOT LIKE 'ERR: release DR-seed already has deposition_id 501 (not 777)%' THEN RAISE EXCEPTION 'a second draft: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('DR-seed', '{"doi": "10.5072/zenodo.777"}')$q$);
  IF got NOT LIKE 'ERR: release DR-seed already has doi 10.5072/zenodo.501%' THEN RAISE EXCEPTION 'a second DOI: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_begin('DR-seed', 'zenodo', false)$q$);
  IF got NOT LIKE 'ERR: release DR-seed already has a sandbox deposit%' THEN RAISE EXCEPTION 'the site changed under a DOI: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_begin('DR-seed', 'none')$q$);
  IF got NOT LIKE 'ERR: release DR-seed already has a sandbox deposit%' THEN RAISE EXCEPTION 'the record dropped under a DOI: %', got; END IF;
  -- the release row carries the DOI, marked as a rehearsal
  IF NOT EXISTS (SELECT 1 FROM dr_releases WHERE tag = 'DR-seed' AND doi = '10.5072/zenodo.501' AND doi_rehearsal) THEN
    RAISE EXCEPTION 'the release row did not get the reserved DOI as a rehearsal DOI';
  END IF;
  RAISE NOTICE 'OK 1-2: admin-only; begin is idempotent; the draft and the DOI are written once; a sandbox DOI is a rehearsal';

  -- ------------------------------------------------------------------ 3.
  got := pg_temp.zzz_try(format($q$SELECT dr_deposit_set('DR-seed', '{"step": "built", "bundle_sha256": %s}')$q$, to_jsonb(sha_c)));
  IF got NOT LIKE 'ERR: the built step names the bundle the release has%' THEN RAISE EXCEPTION 'built with another bundle: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('DR-seed', '{"step": "deposited"}')$q$);
  IF got NOT LIKE 'ERR: the bundle of DR-seed is not built with its DOI yet%' THEN RAISE EXCEPTION 'deposited before built: %', got; END IF;
  PERFORM dr_deposit_set('DR-seed', jsonb_build_object('step', 'built', 'bundle_sha256', sha_b, 'files_sha256', sha_c));
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('DR-seed', '{"step": "deposited"}')$q$);
  IF got NOT LIKE 'ERR: release DR-seed is deposited only after its checks passed%' THEN RAISE EXCEPTION 'deposited before the checks: %', got; END IF;

  -- ------------------------------------------------------------------ 4. the gate
  got := pg_temp.zzz_try($q$SELECT dr_publish('DR-seed', NULL, NULL, true)$q$);
  IF got NOT LIKE 'ERR: release DR-seed did not pass its publish checks (none recorded)%' THEN RAISE EXCEPTION 'published unchecked: %', got; END IF;
  got := pg_temp.zzz_try(format($q$SELECT dr_publish_checks_set('DR-seed', %L, %L)$q$, ok_checks, sha_c));
  IF got NOT LIKE 'ERR: the checks describe bundle%' THEN RAISE EXCEPTION 'checks of another bundle: %', got; END IF;
  got := pg_temp.zzz_try(format($q$SELECT dr_publish_checks_set('DR-seed', '{}', %L)$q$, sha_b));
  IF got NOT LIKE 'ERR: p_checks must be an object%' THEN RAISE EXCEPTION 'empty checks: %', got; END IF;
  PERFORM dr_publish_checks_set('DR-seed', '{"bundle_checksums": {"ok": true}, "public_files": {"ok": false, "detail": "404"}}', sha_b);
  got := pg_temp.zzz_try($q$SELECT dr_publish('DR-seed', NULL, NULL, true)$q$);
  IF got NOT LIKE 'ERR: release DR-seed did not pass its publish checks (public_files)%' THEN RAISE EXCEPTION 'published with a failed check: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('DR-seed', '{"step": "deposited"}')$q$);
  IF got NOT LIKE 'ERR: release DR-seed is deposited only after its checks passed%' THEN RAISE EXCEPTION 'deposited with a failed check: %', got; END IF;
  PERFORM dr_publish_checks_set('DR-seed', ok_checks, sha_b);
  got := pg_temp.zzz_try($q$SELECT dr_publish('DR-seed', NULL, NULL, true)$q$);
  IF got NOT LIKE 'ERR: the DOI record of DR-seed is not published yet%' THEN RAISE EXCEPTION 'published before its record: %', got; END IF;

  -- a bundle rebuilt before the deposit makes the checks stale
  PERFORM pg_temp.zzz_make_ready('DR-seed', 'c');
  got := pg_temp.zzz_try($q$SELECT dr_publish('DR-seed', NULL, NULL, true)$q$);
  IF got NOT LIKE 'ERR: the publish checks of DR-seed are older than its freeze or its bundle%' THEN RAISE EXCEPTION 'published with stale checks: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('DR-seed', '{"step": "deposited"}')$q$);
  IF got NOT LIKE 'ERR: the bundle of DR-seed changed since it was built for the deposit%' THEN RAISE EXCEPTION 'deposited another bundle: %', got; END IF;
  PERFORM pg_temp.zzz_make_ready('DR-seed', 'b');
  PERFORM dr_deposit_set('DR-seed', jsonb_build_object('step', 'built', 'bundle_sha256', sha_b));
  PERFORM dr_publish_checks_set('DR-seed', ok_checks, sha_b);

  -- the deposit follows the review, which saves the record's metadata as approved
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('DR-seed', '{"step": "deposited"}')$q$);
  IF got NOT LIKE 'ERR: the record of DR-seed is deposited after its metadata is reviewed%' THEN RAISE EXCEPTION 'deposited unreviewed: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('DR-seed', '{"step": "reviewed"}')$q$);
  IF got NOT LIKE 'ERR: the reviewed step names the approved record%' THEN RAISE EXCEPTION 'reviewed with no record: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('DR-seed', '{"record_metadata": {"title": "x"}}')$q$);
  IF got NOT LIKE 'ERR: record_metadata is written with the step reviewed or metadata_updated%' THEN RAISE EXCEPTION 'metadata with no step: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('DR-seed', '{"step": "reviewed", "record_metadata": {"title": "x"}}')$q$);
  IF got NOT LIKE 'ERR: record_metadata names the description%' THEN RAISE EXCEPTION 'a partial record: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('DR-seed', '{"step": "reviewed", "record_metadata": {"description_md": " ", "title": "x", "creators": [{"name": "A"}], "keywords": []}}')$q$);
  IF got NOT LIKE 'ERR: record_metadata needs a description%' THEN RAISE EXCEPTION 'an empty description: %', got; END IF;
  got := pg_temp.zzz_try(format($q$SELECT dr_deposit_set('DR-seed', %L)$q$, jsonb_build_object('step', 'metadata_updated', 'record_metadata', meta)));
  IF got NOT LIKE 'ERR: the metadata of DR-seed is updated once its record is published%' THEN RAISE EXCEPTION 'metadata updated before publication: %', got; END IF;
  PERFORM dr_deposit_set('DR-seed', jsonb_build_object('step', 'reviewed', 'record_metadata', meta));
  IF (SELECT reviewed_at IS NULL OR record_metadata <> meta FROM dr_deposits WHERE tag = 'DR-seed') THEN
    RAISE EXCEPTION 'the review was not saved';
  END IF;
  -- a bundle built again with other bytes takes the review back, and is reviewed after its own checks
  PERFORM pg_temp.zzz_make_ready('DR-seed', 'c');
  PERFORM dr_deposit_set('DR-seed', jsonb_build_object('step', 'built', 'bundle_sha256', sha_c));
  IF (SELECT reviewed_at FROM dr_deposits WHERE tag = 'DR-seed') IS NOT NULL THEN RAISE EXCEPTION 'a rebuilt bundle kept its review'; END IF;
  got := pg_temp.zzz_try(format($q$SELECT dr_deposit_set('DR-seed', %L)$q$, jsonb_build_object('step', 'reviewed', 'record_metadata', meta)));
  IF got NOT LIKE 'ERR: the record of DR-seed is reviewed after its checks passed%' THEN RAISE EXCEPTION 'reviewed with stale checks: %', got; END IF;
  PERFORM pg_temp.zzz_make_ready('DR-seed', 'b');
  PERFORM dr_deposit_set('DR-seed', jsonb_build_object('step', 'built', 'bundle_sha256', sha_b));
  PERFORM dr_publish_checks_set('DR-seed', ok_checks, sha_b);
  PERFORM dr_deposit_set('DR-seed', jsonb_build_object('step', 'reviewed', 'record_metadata', meta));

  PERFORM dr_deposit_set('DR-seed', '{"step": "deposited"}');
  got := pg_temp.zzz_try(format($q$SELECT dr_deposit_set('DR-seed', %L)$q$, jsonb_build_object('step', 'reviewed', 'record_metadata', meta)));
  IF got NOT LIKE 'ERR: the bundle of DR-seed is deposited; its record''s metadata changes once it is published%' THEN
    RAISE EXCEPTION 'reviewed after the deposit: %', got;
  END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('DR-seed', '{"step": "record_published"}')$q$);
  IF got NOT LIKE 'ERR: the record_published step names the concept DOI%' THEN RAISE EXCEPTION 'record published with no concept DOI: %', got; END IF;

  -- ------------------------------------------------------------------ 5. deposited: fixed
  got := pg_temp.zzz_try(format($q$SELECT dr_deposit_set('DR-seed', '{"bundle_sha256": %s}')$q$, to_jsonb(sha_c)));
  IF got NOT LIKE 'ERR: the bundle of DR-seed is deposited%' THEN RAISE EXCEPTION 'the deposited bundle was renamed: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('DR-seed', '{"planned_published_at": "2031-01-01T00:00:00Z"}')$q$);
  IF got NOT LIKE 'ERR: the bundle of DR-seed is deposited%' THEN RAISE EXCEPTION 'the date moved after the deposit: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT pg_temp.zzz_make_ready('DR-seed', 'c')$q$);
  IF got NOT LIKE 'ERR: the bundle of DR-seed is deposited with its DOI record%' THEN RAISE EXCEPTION 'the deposited bundle was replaced: %', got; END IF;
  PERFORM pg_temp.zzz_make_ready('DR-seed', 'b');      -- the same bundle again is fine

  PERFORM dr_deposit_set('DR-seed', '{"step": "record_published", "concept_doi": "10.5072/zenodo.500", "record_url": "https://sandbox.zenodo.org/records/501"}');
  IF NOT EXISTS (SELECT 1 FROM dr_deposit_series WHERE collection = 'spectroscopy' AND sandbox AND concept_doi = '10.5072/zenodo.500'
                 AND concept_recid = '500' AND latest_record_id = '501' AND latest_doi = '10.5072/zenodo.501' AND latest_tag = 'DR-seed') THEN
    RAISE EXCEPTION 'the published record is not the latest of its series: %', (SELECT jsonb_agg(to_jsonb(x)) FROM dr_deposit_series x);
  END IF;
  IF (SELECT concept_doi FROM dr_releases WHERE tag = 'DR-seed') <> '10.5072/zenodo.500' THEN
    RAISE EXCEPTION 'the release row did not get the concept DOI';
  END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_discard('DR-seed')$q$);
  IF got NOT LIKE 'ERR: the DOI record of DR-seed is published%never discarded%' THEN RAISE EXCEPTION 'a published record was discarded: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_purge_release('DR-seed')$q$);
  IF got NOT LIKE 'ERR: the DOI record of DR-seed is published%' THEN RAISE EXCEPTION 'a release with a published record was purged: %', got; END IF;
  -- ...and none of its files are planned or claimed for deletion first: a purge collects before it removes the release
  got := pg_temp.zzz_try($q$SELECT count(*) FROM dr_purge_archive_plan('DR-seed')$q$);
  IF got NOT LIKE 'ERR: the DOI record of DR-seed is published%' THEN RAISE EXCEPTION 'files of a release with a published record were planned for deletion: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_archive_collect_begin(ARRAY['archive/zzz/not-a-row'], 'DR-seed')$q$);
  IF got NOT LIKE 'ERR: the DOI record of DR-seed is published%' THEN RAISE EXCEPTION 'files of a release with a published record were claimed for deletion: %', got; END IF;
  IF (SELECT state FROM dr_releases WHERE tag = 'DR-seed') = 'purging' THEN RAISE EXCEPTION 'a release with a published record was left purging'; END IF;

  -- a sandbox deposit goes out only as a rehearsal, and only with its record's DOI
  got := pg_temp.zzz_try($q$SELECT dr_publish('DR-seed')$q$);
  IF got NOT LIKE 'ERR: release DR-seed is deposited on the sandbox%rehearsal%' THEN RAISE EXCEPTION 'a sandbox deposit published as real: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_publish('DR-seed', '10.5072/zenodo.999', NULL, true)$q$);
  IF got NOT LIKE 'ERR: release DR-seed was checked with DOI 10.5072/zenodo.501, not 10.5072/zenodo.999%' THEN RAISE EXCEPTION 'published under another DOI: %', got; END IF;
  r := pg_temp.zzz_as('authenticated', adm, $q$SELECT dr_publish('DR-seed', NULL, NULL, true)::text$q$)::jsonb;
  IF r->>'state' <> 'published' OR r->>'doi' <> '10.5072/zenodo.501' OR (r->>'doi_rehearsal')::boolean IS NOT TRUE
     OR r->>'concept_doi' <> '10.5072/zenodo.500' THEN
    RAISE EXCEPTION 'publish: %', r;
  END IF;
  -- the release carries the date its bundle carries, and the record is closed
  IF (SELECT r2.published_at <> x.planned_published_at OR x.activated_at IS NULL
        FROM dr_releases r2 JOIN dr_deposits x USING (tag) WHERE r2.tag = 'DR-seed') THEN
    RAISE EXCEPTION 'published_at is not the planned date, or the record is not closed';
  END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('DR-seed', '{"step": "built"}')$q$);
  IF got NOT LIKE 'ERR: release DR-seed is published; its publish record is closed%' THEN RAISE EXCEPTION 'a closed record was written: %', got; END IF;
  -- its words still change: the metadata of the published record, and nothing beside it
  got := pg_temp.zzz_try(format($q$SELECT dr_deposit_set('DR-seed', %L)$q$, jsonb_build_object('step', 'reviewed', 'record_metadata', meta)));
  IF got NOT LIKE 'ERR: release DR-seed is published; its publish record is closed%' THEN RAISE EXCEPTION 'reviewed after publication: %', got; END IF;
  got := pg_temp.zzz_try(format($q$SELECT dr_deposit_set('DR-seed', %L)$q$, jsonb_build_object('step', 'metadata_updated', 'record_metadata', meta, 'files_sha256', sha_c)));
  IF got NOT LIKE 'ERR: release DR-seed is published; its publish record is closed%' THEN RAISE EXCEPTION 'a fact changed with the metadata: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('DR-seed', '{"step": "metadata_updated"}')$q$);
  IF got NOT LIKE 'ERR: the metadata_updated step names the record sent%' THEN RAISE EXCEPTION 'metadata updated with no record: %', got; END IF;
  d := pg_temp.zzz_as('authenticated', adm, format($q$SELECT dr_deposit_set('DR-seed', %L)::text$q$,
                      jsonb_build_object('step', 'metadata_updated', 'record_metadata', meta || '{"title": "Edited"}')))::jsonb;
  IF d->'record_metadata'->>'title' <> 'Edited' OR d->>'metadata_updated_at' IS NULL OR d->>'reviewed_at' IS NULL THEN
    RAISE EXCEPTION 'metadata update: %', d;
  END IF;
  got := pg_temp.zzz_as('authenticated', usr, format($q$SELECT dr_deposit_set('DR-seed', %L)::text$q$,
                        jsonb_build_object('step', 'metadata_updated', 'record_metadata', meta)));
  IF got NOT LIKE 'ERR: Access denied%' THEN RAISE EXCEPTION 'a non-admin updated the metadata: %', got; END IF;
  -- signed out: the registry shows the DOIs and says it is a rehearsal; nothing of the record
  IF pg_temp.zzz_as('anon', NULL, $q$SELECT doi || ' ' || concept_doi || ' ' || doi_rehearsal::text FROM public.releases WHERE tag = 'DR-seed'$q$)
       <> '10.5072/zenodo.501 10.5072/zenodo.500 true' THEN
    RAISE EXCEPTION 'public.releases does not show the DOIs of a published release';
  END IF;
  -- the DOI of a deposited release is its record's; the same value is fine
  got := pg_temp.zzz_try($q$SELECT dr_doi_set('DR-seed', '10.5281/zenodo.1')$q$);
  IF got NOT LIKE 'ERR: release DR-seed is deposited as 10.5072/zenodo.501%' THEN RAISE EXCEPTION 'a deposited DOI was changed: %', got; END IF;
  -- withdrawn and published again: no gate, the same date
  PERFORM dr_withdraw('DR-seed', 'guard');
  -- ...with the DOI it has: another one here would replace its record's, unchecked
  got := pg_temp.zzz_try($q$SELECT dr_publish('DR-seed', '10.5281/zenodo.999')$q$);
  IF got NOT LIKE 'ERR: release DR-seed is published again with the DOI it has (10.5072/zenodo.501)%' THEN
    RAISE EXCEPTION 'a withdrawn release was published again with another DOI: %', got;
  END IF;
  r := dr_publish('DR-seed');
  IF r->>'state' <> 'published' OR (r->>'published_at')::timestamptz <> (SELECT planned_published_at FROM dr_deposits WHERE tag = 'DR-seed') THEN
    RAISE EXCEPTION 'a withdrawn release published again changed its date: %', r;
  END IF;
  RAISE NOTICE 'OK 3-5: steps in order; the gate (record, checks, record published, bundle, rehearsal); the deposited bundle and DOI are fixed';
END $$;

-- ------------------------------------------------------------------ 6-7.
DO $$
DECLARE
  adm uuid := (SELECT id FROM auth.users WHERE email = 'admin@campfire.dev');
  got text; d jsonb; r jsonb;
  sha_b text := 'sha256:' || repeat('b', 64);
BEGIN
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  -- a second release of the collection, as the seed's own row under another tag
  INSERT INTO dr_releases (tag, state, components, scope, version_label, counts, frozen_at)
  VALUES ('zzz-nirspec-v9', 'ready', '["nirspec"]', 'nirspec', 'v9', '{}', now());
  UPDATE dr_releases SET bundle = jsonb_build_object('storage_key', 'dr/zzz-nirspec-v9/bundle/' || repeat('b', 16) || '/x.tar.gz',
                                                     'sha256', sha_b, 'size_bytes', 10)
   WHERE tag = 'zzz-nirspec-v9';

  -- one release of a collection is deposited at a time: while another's
  -- record is still a draft, the next would start a second series
  INSERT INTO dr_releases (tag, state, components, scope, version_label, counts, frozen_at)
  VALUES ('zzz-nirspec-v8', 'ready', '["nirspec"]', 'nirspec', 'v8', '{}', now());
  PERFORM dr_deposit_begin('zzz-nirspec-v8', 'zenodo', true);
  PERFORM dr_deposit_set('zzz-nirspec-v8', '{"step": "reserved", "deposition_id": "601", "doi": "10.5072/zenodo.601"}');
  got := pg_temp.zzz_try($q$SELECT dr_deposit_begin('zzz-nirspec-v9', 'zenodo', true)$q$);
  IF got NOT LIKE 'ERR: the spectroscopy series is in the middle of the publication of zzz-nirspec-v8%' THEN
    RAISE EXCEPTION 'a second release of the collection started a deposit: %', got;
  END IF;
  d := dr_deposit_begin('zzz-nirspec-v9', 'zenodo', false);      -- the other site is another series
  PERFORM dr_deposit_discard('zzz-nirspec-v9');
  PERFORM dr_deposit_discard('zzz-nirspec-v8');

  -- the next version finds its series (same site), and not the other site's
  d := dr_deposit_begin('zzz-nirspec-v9', 'zenodo', true);
  IF d->'series'->>'latest_record_id' <> '501' OR d->'series'->>'concept_doi' <> '10.5072/zenodo.500' THEN
    RAISE EXCEPTION 'the next version does not find its series: %', d;
  END IF;
  PERFORM dr_deposit_discard('zzz-nirspec-v9');
  d := dr_deposit_begin('zzz-nirspec-v9', 'zenodo', false);
  IF d->'series' <> 'null'::jsonb THEN RAISE EXCEPTION 'the real site found the sandbox series: %', d; END IF;
  -- no draft yet: the choice may still change
  d := dr_deposit_begin('zzz-nirspec-v9', 'none');
  IF d->>'provider' <> 'none' OR (d->>'sandbox')::boolean THEN RAISE EXCEPTION 'provider none: %', d; END IF;

  -- 6. without a DOI record: no draft, no deposit; checks and a release all the same
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('zzz-nirspec-v9', '{"step": "reserved", "deposition_id": "9", "doi": "10.5281/zenodo.9"}')$q$);
  IF got NOT LIKE 'ERR: release zzz-nirspec-v9 is published without a DOI record of its own%' THEN RAISE EXCEPTION 'a draft under provider none: %', got; END IF;
  PERFORM dr_deposit_set('zzz-nirspec-v9', jsonb_build_object('step', 'built', 'bundle_sha256', sha_b));
  PERFORM dr_publish_checks_set('zzz-nirspec-v9', '{"bundle_checksums": {"ok": true}}', sha_b);
  -- (this fixture row has no members to re-derive `ready` from: it goes out
  -- by the republish path; the gate of a record with no DOI is held on DR-seed
  -- in check_dr_publish.sql)
  UPDATE dr_releases SET state = 'withdrawn', published_at = NULL WHERE tag = 'zzz-nirspec-v9';
  r := dr_publish('zzz-nirspec-v9');
  IF r->>'state' <> 'published' OR r->>'doi' IS NOT NULL OR (r->>'doi_rehearsal')::boolean THEN RAISE EXCEPTION 'published without a DOI: %', r; END IF;

  -- a DOI set later, without withdrawing: an event; a test DOI is marked; cleared again
  got := pg_temp.zzz_try($q$SELECT dr_doi_set('zzz-nirspec-v9', 'zenodo.9')$q$);
  IF got NOT LIKE 'ERR: not a DOI%' THEN RAISE EXCEPTION 'a malformed DOI was set: %', got; END IF;
  r := pg_temp.zzz_as('authenticated', adm, $q$SELECT dr_doi_set('zzz-nirspec-v9', '10.5281/zenodo.9', '10.5281/zenodo.8')::text$q$)::jsonb;
  IF r->>'doi' <> '10.5281/zenodo.9' OR r->>'concept_doi' <> '10.5281/zenodo.8' OR (r->>'doi_rehearsal')::boolean OR r->>'state' <> 'published' THEN
    RAISE EXCEPTION 'dr_doi_set: %', r;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM deploy_events WHERE action = 'publish_dr' AND metadata->>'dr_tag' = 'zzz-nirspec-v9'
                 AND metadata->>'change' = 'doi' AND metadata->>'doi' = '10.5281/zenodo.9' AND actor = adm) THEN
    RAISE EXCEPTION 'no event for the DOI change';
  END IF;
  r := dr_doi_set('zzz-nirspec-v9', '10.5072/zenodo.9');
  IF (r->>'doi_rehearsal')::boolean IS NOT TRUE THEN RAISE EXCEPTION 'a test DOI set by hand is not marked: %', r; END IF;
  r := dr_doi_set('zzz-nirspec-v9', NULL);
  IF r->>'doi' IS NOT NULL OR r->>'concept_doi' IS NOT NULL OR (r->>'doi_rehearsal')::boolean THEN RAISE EXCEPTION 'cleared: %', r; END IF;
  got := pg_temp.zzz_as('authenticated', (SELECT id FROM auth.users WHERE email = 'user@campfire.dev'),
                        $q$SELECT dr_doi_set('zzz-nirspec-v9', '10.5281/zenodo.9')::text$q$);
  IF got NOT LIKE 'ERR: Access denied%' THEN RAISE EXCEPTION 'a non-admin set a DOI: %', got; END IF;

  -- 7. a collection keeps one series; the umbrella is a series of its own
  r := dr_deposit_series_set('umbrella', true, '{"latest_record_id": "41", "concept_recid": "40"}');
  r := dr_deposit_series_set('umbrella', true, '{"concept_doi": "10.5072/zenodo.40", "latest_doi": "10.5072/zenodo.41"}');
  IF r->>'concept_recid' <> '40' OR r->>'concept_doi' <> '10.5072/zenodo.40' OR r->>'latest_record_id' <> '41' THEN
    RAISE EXCEPTION 'umbrella series: %', r;
  END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_series_set('umbrella', true, '{"concept_recid": "99"}')$q$);
  IF got NOT LIKE 'ERR: the series umbrella already exists%' THEN RAISE EXCEPTION 'a second umbrella: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_series_set('umbrella', false, '{"latest_doi": "10.5072/zenodo.41"}')$q$);
  IF got NOT LIKE 'ERR: 10.5072/zenodo.41 does not belong to the real site%' THEN RAISE EXCEPTION 'a sandbox DOI on the real site: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_series_set('nircam', true, '{}')$q$);
  IF got NOT LIKE 'ERR:%' THEN RAISE EXCEPTION 'an unknown collection: %', got; END IF;
  -- a published release starts no publication
  got := pg_temp.zzz_try($q$SELECT dr_deposit_begin('DR-seed', 'zenodo', true)$q$);
  IF got NOT LIKE 'ERR: release DR-seed is published; its publication starts%' THEN RAISE EXCEPTION 'begin on a published release: %', got; END IF;
  RAISE NOTICE 'OK 6-7: published without a DOI record; dr_doi_set (event, test DOI marked, cleared); series';
END $$;

-- 7 (cont.): an unpublished record is discarded and the DOI comes off the release; a purge takes the record with it
DO $$
DECLARE
  got text; r jsonb;
BEGIN
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  INSERT INTO dr_releases (tag, state, components, scope, field, version_label, counts, frozen_at)
  VALUES ('zzz-f-v1', 'frozen', '["nircam/zzz_f"]', 'imaging', 'zzz_f', 'v1', '{}', now());
  r := dr_deposit_begin('zzz-f-v1', 'zenodo', false);
  IF r->>'collection' <> 'imaging/zzz_f' THEN RAISE EXCEPTION 'a field release''s collection: %', r; END IF;
  PERFORM dr_deposit_set('zzz-f-v1', '{"step": "reserved", "deposition_id": "61", "doi": "10.5281/zenodo.61"}');
  IF (SELECT doi_rehearsal FROM dr_releases WHERE tag = 'zzz-f-v1') THEN RAISE EXCEPTION 'a real DOI marked as a rehearsal'; END IF;
  r := dr_deposit_discard('zzz-f-v1');
  IF (r->>'discarded')::boolean IS NOT TRUE OR r->>'deposition_id' <> '61' OR EXISTS (SELECT 1 FROM dr_deposits WHERE tag = 'zzz-f-v1')
     OR (SELECT doi FROM dr_releases WHERE tag = 'zzz-f-v1') IS NOT NULL THEN
    RAISE EXCEPTION 'discard: %', r;
  END IF;
  IF (dr_deposit_discard('zzz-f-v1')->>'discarded')::boolean THEN RAISE EXCEPTION 'discarded twice'; END IF;
  PERFORM dr_deposit_begin('zzz-f-v1', 'zenodo', true);
  PERFORM dr_purge_release('zzz-f-v1');
  IF EXISTS (SELECT 1 FROM dr_deposits WHERE tag = 'zzz-f-v1') THEN RAISE EXCEPTION 'a purge left the publish record'; END IF;
  -- authors may carry an ORCID iD and an affiliation, for the DOI record
  r := dr_set_authors('DR-seed', '[{"name": " A. Author ", "orcid": "0000-0002-1825-0097", "affiliation": "Somewhere"}, {"name": "B. Author", "orcid": ""}]');
  IF r->'authors' <> '[{"name": "A. Author", "orcid": "0000-0002-1825-0097", "affiliation": "Somewhere"}, {"name": "B. Author"}]'::jsonb THEN
    RAISE EXCEPTION 'authors: %', r;
  END IF;
  got := pg_temp.zzz_try($q$SELECT dr_set_authors('DR-seed', '[{"name": "A", "orcid": "not-an-orcid"}]')$q$);
  IF got NOT LIKE 'ERR: an author''s orcid%' THEN RAISE EXCEPTION 'a malformed ORCID iD: %', got; END IF;
  RAISE NOTICE 'OK 7: discard takes the DOI off the release; a purge takes the record; authors carry orcid and affiliation';
END $$;

ROLLBACK;

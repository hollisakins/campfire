-- =============================================================================
-- What readers are told about a withdrawn release, a release's dated errata,
-- the facts of the retirement guideline, and the marking of a withdrawn
-- release's DOI record (stage 8.3), on the seed releases.
-- =============================================================================
--   1. a withdrawn release's row stays unreadable to anon, the public SQL
--      login and signed-in readers; dr_release_notice answers exactly its
--      notice keys (name, dates, DOIs, authors, reason, affected,
--      replacement) and nothing else, NULL for any other state or
--      tag, and names the replacement only while that release is readable;
--   2. errata: added and removed only by admins, only for a release that is
--      out, never blank; read wherever the release's docs are (anon and the
--      reader for a published release, nobody but admins once withdrawn);
--      newest first in the notice; they go with the release (cascade) and a
--      deleted replacement leaves no dangling replaced_by;
--   3. dr_retire_facts: admin only; the release's age and the newer
--      published or retired versions of its collection (same field), and
--      nothing from another collection;
--   4. dr_deposits.withdrawal_marked_at: withdrawal_marked only for a
--      withdrawn release with a published record, withdrawal_unmarked only
--      once it is published again, both after activation with no new words;
--      metadata_updated sets or clears the mark with the release's state.
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_dr_withdrawal.sql
\set ON_ERROR_STOP on
BEGIN;

CREATE FUNCTION pg_temp.zzz_as(p_role text, p_uid uuid, p_sql text) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE v text;
BEGIN
  PERFORM set_config('request.jwt.claims',
                     CASE WHEN p_uid IS NULL THEN json_build_object('role', p_role)::text
                          ELSE json_build_object('sub', p_uid, 'role', p_role)::text END, true);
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
GRANT EXECUTE ON FUNCTION pg_temp.zzz_as(text, uuid, text) TO authenticated, anon, campfire_reader;

CREATE FUNCTION pg_temp.zzz_try(p_sql text) RETURNS text
LANGUAGE plpgsql AS $$
BEGIN
  EXECUTE p_sql;
  RETURN 'ok';
EXCEPTION WHEN OTHERS THEN
  RETURN 'ERR: ' || SQLERRM;
END $$;

-- Fixtures: two field releases of one collection, published (the seed's
-- a2744 releases, re-dated so the order is certain), and DR-seed published.
DO $$
BEGIN
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  IF (SELECT count(*) FROM dr_releases WHERE tag IN ('a2744-v0.1', 'a2744-v0.2', 'a2744-v0.3', 'DR-seed')) <> 4 THEN
    RAISE EXCEPTION 'seed: the a2744 releases and DR-seed are expected';
  END IF;
  UPDATE dr_releases SET state = 'published', withdrawn_at = NULL, withdrawn_reason = NULL,
                         withdrawn_affects = NULL, replaced_by = NULL, retired_at = NULL
   WHERE tag IN ('a2744-v0.1', 'a2744-v0.2', 'a2744-v0.3', 'DR-seed');
  UPDATE dr_releases SET published_at = now() - interval '400 days' WHERE tag = 'a2744-v0.1';
  UPDATE dr_releases SET published_at = now() - interval '200 days' WHERE tag = 'a2744-v0.2';
  UPDATE dr_releases SET published_at = now() - interval '10 days' WHERE tag = 'a2744-v0.3';
  UPDATE dr_releases SET published_at = now() - interval '5 days' WHERE tag = 'DR-seed';
  DELETE FROM dr_errata WHERE tag IN ('a2744-v0.1', 'a2744-v0.2', 'a2744-v0.3', 'DR-seed');
END $$;

-- ------------------------------------------------------------------ 1. the notice
DO $$
DECLARE
  adm uuid := '11111111-1111-1111-1111-111111111111';
  usr uuid := '22222222-2222-2222-2222-222222222222';
  got text; n jsonb;
  want_keys text[] := ARRAY['authors', 'concept_doi', 'doi', 'doi_rehearsal', 'field', 'published_at',
                            'replaced_by', 'scope', 'tag', 'version_label', 'withdrawn_affects', 'withdrawn_at',
                            'withdrawn_reason'];
BEGIN
  -- nothing for a published release, an unknown tag, an unpublished one
  IF pg_temp.zzz_as('anon', NULL, $q$SELECT dr_release_notice('a2744-v0.2')::text$q$) IS NOT NULL
     OR pg_temp.zzz_as('anon', NULL, $q$SELECT dr_release_notice('zzz-no-such')::text$q$) IS NOT NULL THEN
    RAISE EXCEPTION 'NOTICE: answered for a release that is not withdrawn';
  END IF;
  UPDATE dr_releases SET state = 'ready' WHERE tag = 'a2744-v0.3';
  IF pg_temp.zzz_as('anon', NULL, $q$SELECT dr_release_notice('a2744-v0.3')::text$q$) IS NOT NULL THEN
    RAISE EXCEPTION 'NOTICE: answered for an unpublished release';
  END IF;
  UPDATE dr_releases SET state = 'published' WHERE tag = 'a2744-v0.3';

  got := pg_temp.zzz_as('authenticated', adm,
    $q$SELECT dr_withdraw('a2744-v0.2', 'Astrometry off by 0.3 arcsec', 'F444W mosaics', 'a2744-v0.3')->>'state'$q$);
  IF got <> 'withdrawn' THEN RAISE EXCEPTION 'withdraw: %', got; END IF;
  PERFORM dr_erratum_add('a2744-v0.2', 'Older note', '2026-01-02');
  PERFORM dr_erratum_add('a2744-v0.2', 'Newer note', '2026-03-04');

  -- the row: hidden from every non-admin
  IF pg_temp.zzz_as('anon', NULL, $q$SELECT count(*)::text FROM dr_releases WHERE tag = 'a2744-v0.2'$q$) <> '0'
     OR pg_temp.zzz_as('campfire_reader', NULL, $q$SELECT count(*)::text FROM dr_releases WHERE tag = 'a2744-v0.2'$q$) <> '0'
     OR pg_temp.zzz_as('authenticated', usr, $q$SELECT count(*)::text FROM dr_releases WHERE tag = 'a2744-v0.2'$q$) <> '0'
     OR pg_temp.zzz_as('anon', NULL, $q$SELECT count(*)::text FROM releases WHERE tag = 'a2744-v0.2'$q$) <> '0' THEN
    RAISE EXCEPTION 'NOTICE: a withdrawn release''s row is readable by a non-admin';
  END IF;
  IF pg_temp.zzz_as('authenticated', adm, $q$SELECT count(*)::text FROM dr_releases WHERE tag = 'a2744-v0.2'$q$) <> '1' THEN
    RAISE EXCEPTION 'NOTICE: an admin lost the withdrawn row';
  END IF;

  -- the notice: exactly its keys, for anon and readers alike
  n := pg_temp.zzz_as('anon', NULL, $q$SELECT dr_release_notice('a2744-v0.2')::text$q$)::jsonb;
  IF n IS NULL THEN RAISE EXCEPTION 'NOTICE: anon got nothing for a withdrawn release'; END IF;
  IF (SELECT array_agg(k ORDER BY k) FROM jsonb_object_keys(n) k) <> want_keys THEN
    RAISE EXCEPTION 'NOTICE: keys % (want %)', (SELECT array_agg(k ORDER BY k) FROM jsonb_object_keys(n) k), want_keys;
  END IF;
  IF n->>'tag' <> 'a2744-v0.2' OR n->>'scope' <> 'imaging' OR n->>'field' <> 'a2744' OR n->>'version_label' <> 'v0.2'
     OR n->>'withdrawn_reason' <> 'Astrometry off by 0.3 arcsec' OR n->>'withdrawn_affects' <> 'F444W mosaics'
     OR n->>'replaced_by' <> 'a2744-v0.3' OR n->>'withdrawn_at' IS NULL OR n->>'published_at' IS NULL THEN
    RAISE EXCEPTION 'NOTICE: wrong values %', n;
  END IF;
  -- its errata are not part of the notice: a withdrawn release's page shows none
  IF n ? 'errata' OR n::text LIKE '%Newer note%' THEN
    RAISE EXCEPTION 'NOTICE: the notice carries errata: %', n;
  END IF;
  IF pg_temp.zzz_as('authenticated', usr, $q$SELECT dr_release_notice('a2744-v0.2')->>'tag'$q$) <> 'a2744-v0.2' THEN
    RAISE EXCEPTION 'NOTICE: a signed-in reader got no notice';
  END IF;
  -- the public SQL login executes no function
  IF pg_temp.zzz_as('campfire_reader', NULL, $q$SELECT dr_release_notice('a2744-v0.2')::text$q$) NOT LIKE 'ERR:%' THEN
    RAISE EXCEPTION 'NOTICE: the public SQL login may execute it';
  END IF;
  -- a replacement that is not readable is not named
  UPDATE dr_releases SET state = 'ready' WHERE tag = 'a2744-v0.3';
  IF (dr_release_notice('a2744-v0.2')->>'replaced_by') IS NOT NULL THEN
    RAISE EXCEPTION 'NOTICE: named an unpublished replacement';
  END IF;
  UPDATE dr_releases SET state = 'published' WHERE tag = 'a2744-v0.3';
  RAISE NOTICE 'OK 1: a withdrawn release''s row is hidden; its notice holds only its keys, for anon and readers';
END $$;

-- ------------------------------------------------------------------ 2. errata
DO $$
DECLARE
  adm uuid := '11111111-1111-1111-1111-111111111111';
  usr uuid := '22222222-2222-2222-2222-222222222222';
  link uuid := '44444444-4444-4444-4444-444444444444';
  got text; e jsonb; eid bigint;
BEGIN
  got := pg_temp.zzz_as('authenticated', usr, $q$SELECT dr_erratum_add('a2744-v0.3', 'x')::text$q$);
  IF got NOT LIKE 'ERR: Access denied%' THEN RAISE EXCEPTION 'ERRATA: a non-admin added one: %', got; END IF;
  got := pg_temp.zzz_as('anon', NULL, $q$SELECT dr_erratum_add('a2744-v0.3', 'x')::text$q$);
  IF got NOT LIKE 'ERR:%' THEN RAISE EXCEPTION 'ERRATA: anon added one: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_erratum_add('a2744-v0.3', '   ')$q$);
  IF got NOT LIKE 'ERR: an erratum needs a text%' THEN RAISE EXCEPTION 'ERRATA: a blank one: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_erratum_add('zzz-no-such', 'x')$q$);
  IF got NOT LIKE 'ERR: no release zzz-no-such%' THEN RAISE EXCEPTION 'ERRATA: unknown tag: %', got; END IF;
  UPDATE dr_releases SET state = 'ready' WHERE tag = 'a2744-v0.3';
  got := pg_temp.zzz_try($q$SELECT dr_erratum_add('a2744-v0.3', 'x')$q$);
  IF got NOT LIKE 'ERR: release a2744-v0.3 is ready%' THEN RAISE EXCEPTION 'ERRATA: on an unpublished release: %', got; END IF;
  UPDATE dr_releases SET state = 'published' WHERE tag = 'a2744-v0.3';
  -- direct writes are refused to everyone but the RPCs
  IF pg_temp.zzz_as('authenticated', adm, $q$INSERT INTO dr_errata (tag, body) VALUES ('a2744-v0.3', 'x') RETURNING 'ok'$q$) NOT LIKE 'ERR:%' THEN
    RAISE EXCEPTION 'ERRATA: an admin inserted one directly';
  END IF;

  e := pg_temp.zzz_as('authenticated', adm, $q$SELECT dr_erratum_add('a2744-v0.3', ' Tile B3 F150W has a satellite trail ')::text$q$)::jsonb;
  IF e->>'body' <> 'Tile B3 F150W has a satellite trail' OR (e->>'dated')::date <> (now() AT TIME ZONE 'UTC')::date
     OR (e->>'created_by')::uuid <> adm THEN
    RAISE EXCEPTION 'ERRATA: added %', e;
  END IF;
  eid := (e->>'id')::bigint;
  -- read like the docs: anon, the reader and a signed-in reader see a published release's
  IF pg_temp.zzz_as('anon', NULL, $q$SELECT count(*)::text FROM dr_errata WHERE tag = 'a2744-v0.3'$q$) <> '1'
     OR pg_temp.zzz_as('campfire_reader', NULL, $q$SELECT count(*)::text FROM dr_errata WHERE tag = 'a2744-v0.3'$q$) <> '1'
     OR pg_temp.zzz_as('authenticated', usr, $q$SELECT count(*)::text FROM dr_errata WHERE tag = 'a2744-v0.3'$q$) <> '1' THEN
    RAISE EXCEPTION 'ERRATA: a published release''s errata are not read like its docs';
  END IF;
  IF pg_temp.zzz_as('authenticated', link, $q$SELECT count(*)::text FROM dr_errata WHERE tag = 'a2744-v0.3'$q$) <> '0' THEN
    RAISE EXCEPTION 'ERRATA: a link account reads them';
  END IF;
  -- a withdrawn release's: admins only (its notice carries them)
  IF pg_temp.zzz_as('anon', NULL, $q$SELECT count(*)::text FROM dr_errata WHERE tag = 'a2744-v0.2'$q$) <> '0'
     OR pg_temp.zzz_as('campfire_reader', NULL, $q$SELECT count(*)::text FROM dr_errata WHERE tag = 'a2744-v0.2'$q$) <> '0'
     OR pg_temp.zzz_as('authenticated', usr, $q$SELECT count(*)::text FROM dr_errata WHERE tag = 'a2744-v0.2'$q$) <> '0'
     OR pg_temp.zzz_as('authenticated', adm, $q$SELECT count(*)::text FROM dr_errata WHERE tag = 'a2744-v0.2'$q$) <> '2' THEN
    RAISE EXCEPTION 'ERRATA: a withdrawn release''s errata are readable by a non-admin';
  END IF;
  -- errata of a withdrawn release can still be added
  PERFORM dr_erratum_add('a2744-v0.2', 'A third note');
  -- removal: admin only, by id
  got := pg_temp.zzz_as('authenticated', usr, format('SELECT dr_erratum_remove(%s)::text', eid));
  IF got NOT LIKE 'ERR: Access denied%' THEN RAISE EXCEPTION 'ERRATA: a non-admin removed one: %', got; END IF;
  e := dr_erratum_remove(eid);
  IF (e->>'id')::bigint <> eid OR EXISTS (SELECT 1 FROM dr_errata WHERE id = eid) THEN
    RAISE EXCEPTION 'ERRATA: not removed';
  END IF;
  got := pg_temp.zzz_try(format('SELECT dr_erratum_remove(%s)', eid));
  IF got NOT LIKE 'ERR: no erratum%' THEN RAISE EXCEPTION 'ERRATA: removed twice: %', got; END IF;
  -- a deleted release takes its errata with it, and a release it replaced forgets it
  INSERT INTO dr_releases (tag, state, scope, field, version_label) VALUES ('zzz-wd-repl', 'published', 'imaging', 'a2744', 'v9');
  INSERT INTO dr_errata (tag, body) VALUES ('zzz-wd-repl', 'goes with it');
  UPDATE dr_releases SET replaced_by = 'zzz-wd-repl' WHERE tag = 'a2744-v0.2';
  DELETE FROM dr_releases WHERE tag = 'zzz-wd-repl';
  IF EXISTS (SELECT 1 FROM dr_errata WHERE tag = 'zzz-wd-repl')
     OR (SELECT replaced_by FROM dr_releases WHERE tag = 'a2744-v0.2') IS NOT NULL THEN
    RAISE EXCEPTION 'ERRATA: a deleted release left errata or a dangling replacement';
  END IF;
  -- the release row's known_issues mirrors its errata (date: text, newest first) for the readers
  -- that still take the column, and empties with them
  PERFORM set_config('request.jwt.claims', json_build_object('sub', adm, 'role', 'authenticated')::text, true);
  e := dr_erratum_add('a2744-v0.3', 'Mirror check', '2031-01-02');
  IF (SELECT known_issues FROM dr_releases WHERE tag = 'a2744-v0.3') NOT LIKE '2031-01-02: Mirror check%' THEN
    RAISE EXCEPTION 'ERRATA: known_issues does not mirror the errata: %', (SELECT known_issues FROM dr_releases WHERE tag = 'a2744-v0.3');
  END IF;
  DELETE FROM dr_errata WHERE tag = 'a2744-v0.3';
  IF (SELECT known_issues FROM dr_releases WHERE tag = 'a2744-v0.3') IS NOT NULL THEN
    RAISE EXCEPTION 'ERRATA: known_issues outlived the errata';
  END IF;
  RAISE NOTICE 'OK 2: errata are written by admins only and read like the docs';
END $$;

-- ------------------------------------------------------------------ 3. retirement facts
DO $$
DECLARE
  usr uuid := '22222222-2222-2222-2222-222222222222';
  f jsonb; got text;
BEGIN
  got := pg_temp.zzz_as('authenticated', usr, $q$SELECT dr_retire_facts('a2744-v0.1')::text$q$);
  IF got NOT LIKE 'ERR: Access denied%' THEN RAISE EXCEPTION 'FACTS: a non-admin read them: %', got; END IF;
  -- v0.2 is withdrawn: v0.1 has one newer version that went out (v0.3), and is over a year old
  f := dr_retire_facts('a2744-v0.1');
  IF (f->>'newer_count')::int <> 1 OR f->'newer_tags' <> '["a2744-v0.3"]'::jsonb
     OR (f->>'year_old')::boolean IS NOT TRUE OR (f->>'age_days')::int < 399 THEN
    RAISE EXCEPTION 'FACTS v0.1: %', f;
  END IF;
  UPDATE dr_releases SET state = 'retired' WHERE tag = 'a2744-v0.2';      -- a retired version went out too
  f := dr_retire_facts('a2744-v0.1');
  IF (f->>'newer_count')::int <> 2 OR f->'newer_tags' <> '["a2744-v0.2", "a2744-v0.3"]'::jsonb THEN
    RAISE EXCEPTION 'FACTS v0.1 with a retired newer version: %', f;
  END IF;
  UPDATE dr_releases SET state = 'withdrawn' WHERE tag = 'a2744-v0.2';
  f := dr_retire_facts('a2744-v0.3');
  IF (f->>'newer_count')::int <> 0 OR (f->>'year_old')::boolean OR (f->>'age_days')::int NOT BETWEEN 9 AND 10 THEN
    RAISE EXCEPTION 'FACTS v0.3: %', f;
  END IF;
  -- another collection is not counted (DR-seed is newer but NIRSpec)
  f := dr_retire_facts('DR-seed');
  IF (f->>'newer_count')::int <> 0 OR f->>'scope' <> 'nirspec' THEN RAISE EXCEPTION 'FACTS DR-seed: %', f; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_retire_facts('zzz-no-such')$q$);
  IF got NOT LIKE 'ERR: no release zzz-no-such%' THEN RAISE EXCEPTION 'FACTS: unknown tag: %', got; END IF;
  RAISE NOTICE 'OK 3: the retirement facts count the newer versions of the collection that went out';
END $$;

-- ------------------------------------------------------------------ 4. marking the DOI record
DO $$
DECLARE
  adm uuid := '11111111-1111-1111-1111-111111111111';
  got text; meta text := '{"description_md": "d", "title": "t", "creators": [{"name": "A"}], "keywords": []}';
BEGIN
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  DELETE FROM dr_deposits WHERE tag IN ('a2744-v0.2', 'a2744-v0.3');
  INSERT INTO dr_deposits (tag, provider, sandbox, collection, deposition_id, doi, concept_doi, planned_published_at,
                           reserved_at, built_at, deposited_at, record_published_at, activated_at, record_metadata)
  VALUES ('a2744-v0.2', 'zenodo', true, 'imaging/a2744', '902', '10.5072/zenodo.902', '10.5072/zenodo.900',
          now() - interval '200 days', now(), now(), now(), now(), now(), meta::jsonb),
         ('a2744-v0.3', 'none', false, 'imaging/a2744', NULL, NULL, NULL, now(), NULL, now(), NULL, NULL, now(), NULL);
  -- v0.2 is withdrawn: its record is marked, with no new words
  got := pg_temp.zzz_try(format($q$SELECT dr_deposit_set('a2744-v0.2', '{"step": "withdrawal_marked", "withdrawal": {"reason": "as sent"}, "record_metadata": %s}')$q$, meta));
  IF got NOT LIKE 'ERR: the step withdrawal_marked names no record_metadata%' THEN RAISE EXCEPTION 'MARK: with words: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('a2744-v0.2', '{"step": "withdrawal_unmarked"}')$q$);
  IF got NOT LIKE 'ERR: release a2744-v0.2 is withdrawn; its record keeps the marking%' THEN RAISE EXCEPTION 'MARK: unmarked while withdrawn: %', got; END IF;
  got := pg_temp.zzz_as('authenticated', '22222222-2222-2222-2222-222222222222',
                        $q$SELECT dr_deposit_set('a2744-v0.2', '{"step": "withdrawal_marked", "withdrawal": {"reason": "as sent"}}')::text$q$);
  IF got NOT LIKE 'ERR: Access denied%' THEN RAISE EXCEPTION 'MARK: a non-admin marked it: %', got; END IF;
  PERFORM dr_deposit_set('a2744-v0.2', '{"step": "withdrawal_marked", "withdrawal": {"reason": "as sent"}}');
  IF (SELECT withdrawal_marked_at FROM dr_deposits WHERE tag = 'a2744-v0.2') IS NULL THEN RAISE EXCEPTION 'MARK: not recorded'; END IF;
  -- a record that is not ours, or a release that is not withdrawn, is not marked
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('a2744-v0.3', '{"step": "withdrawal_marked", "withdrawal": {"reason": "as sent"}}')$q$);
  IF got NOT LIKE 'ERR: release a2744-v0.3 has no published DOI record to mark%' THEN RAISE EXCEPTION 'MARK: provider none: %', got; END IF;
  -- an edit of the published record's words keeps the mark while withdrawn when it says the words went
  -- out with the marking (`withdrawal`); one that does not say so left the record unmarked
  PERFORM dr_deposit_set('a2744-v0.2', format('{"step": "metadata_updated", "withdrawal": {"reason": "as sent"}, "record_metadata": %s}', meta)::jsonb);
  IF (SELECT withdrawal_marked_at FROM dr_deposits WHERE tag = 'a2744-v0.2') IS NULL THEN RAISE EXCEPTION 'MARK: lost on an edit'; END IF;
  PERFORM dr_deposit_set('a2744-v0.2', format('{"step": "metadata_updated", "record_metadata": %s}', meta)::jsonb);
  IF (SELECT withdrawal_marked_at FROM dr_deposits WHERE tag = 'a2744-v0.2') IS NOT NULL
     OR (SELECT withdrawal_sent FROM dr_deposits WHERE tag = 'a2744-v0.2') IS NOT NULL THEN
    RAISE EXCEPTION 'MARK: an edit sent without the marking is recorded as marked';
  END IF;
  PERFORM dr_deposit_set('a2744-v0.2', '{"step": "withdrawal_marked", "withdrawal": {"reason": "as sent"}}');
  -- what the record was sent is kept beside the mark; a corrected reason leaves both as they were
  -- (the client sees the difference and sends the record again), and never clears the mark
  IF (SELECT withdrawal_sent->>'reason' FROM dr_deposits WHERE tag = 'a2744-v0.2') IS DISTINCT FROM 'as sent' THEN
    RAISE EXCEPTION 'MARK: what was sent is not recorded: %', (SELECT withdrawal_sent FROM dr_deposits WHERE tag = 'a2744-v0.2');
  END IF;
  PERFORM dr_withdraw('a2744-v0.2', 'Astrometry off by 0.5 arcsec');
  IF (SELECT withdrawal_marked_at FROM dr_deposits WHERE tag = 'a2744-v0.2') IS NULL
     OR (SELECT withdrawal_sent->>'reason' FROM dr_deposits WHERE tag = 'a2744-v0.2') <> 'as sent' THEN
    RAISE EXCEPTION 'MARK: a corrected reason changed what the record is known to say';
  END IF;
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('a2744-v0.2', '{"step": "withdrawal_marked"}')$q$);
  IF got NOT LIKE 'ERR: the step withdrawal_marked names what the record states%' THEN RAISE EXCEPTION 'MARK: without what was sent: %', got; END IF;
  -- published again: the mark is taken off (by the step, or by an edit of the words)
  UPDATE dr_releases SET state = 'published', withdrawn_at = NULL WHERE tag = 'a2744-v0.2';
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('a2744-v0.2', '{"step": "withdrawal_marked", "withdrawal": {"reason": "as sent"}}')$q$);
  IF got NOT LIKE 'ERR: release a2744-v0.2 is published; only the record of a withdrawn release is marked%' THEN
    RAISE EXCEPTION 'MARK: marked while published: %', got;
  END IF;
  PERFORM dr_deposit_set('a2744-v0.2', '{"step": "withdrawal_unmarked"}');
  IF (SELECT withdrawal_marked_at FROM dr_deposits WHERE tag = 'a2744-v0.2') IS NOT NULL THEN RAISE EXCEPTION 'MARK: not taken off'; END IF;
  UPDATE dr_deposits SET withdrawal_marked_at = now() WHERE tag = 'a2744-v0.2';
  PERFORM dr_deposit_set('a2744-v0.2', format('{"step": "metadata_updated", "record_metadata": %s}', meta)::jsonb);
  IF (SELECT withdrawal_marked_at FROM dr_deposits WHERE tag = 'a2744-v0.2') IS NOT NULL THEN
    RAISE EXCEPTION 'MARK: an edit of a published release''s words kept the mark';
  END IF;
  -- nothing else of a published release's record opens up
  got := pg_temp.zzz_try($q$SELECT dr_deposit_set('a2744-v0.2', '{"step": "withdrawal_unmarked", "doi": "10.5072/zenodo.1"}')$q$);
  IF got NOT LIKE 'ERR: release a2744-v0.2 is published; its publish record is closed%' THEN RAISE EXCEPTION 'MARK: more than the mark: %', got; END IF;
  RAISE NOTICE 'OK 4: the withdrawal mark of a DOI record follows the release''s state';
END $$;

ROLLBACK;

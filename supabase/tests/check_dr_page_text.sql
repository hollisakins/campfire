-- =============================================================================
-- A release goes out with its page written (dr_publish, dr_page_set,
-- dr_page_has_placeholder), on DR-seed and a field release of the seed.
-- =============================================================================
--   1. dr_page_has_placeholder: a line that begins with TODO (case-sensitive,
--      no letter or digit after it) after optional list, quote, heading or
--      emphasis markers;
--      nothing else. anon cannot execute it;
--   2. dr_publish refuses a ready release with no page text (none, or blank)
--      or with a TODO line, before the publish gate and with a message that
--      names `campfire dr page push`, for either scope; with the page written
--      it publishes;
--   3. a withdrawn release published again keeps the page it went out with:
--      it is not checked again;
--   4. dr_page_set: before publication a draft with TODO lines may be set; a
--      published or retired release's page never gets one back; blank text
--      is refused in every state.
-- python/tests/test_dr_page_text.py holds the drafts of both templates to the
-- same rule (and the client's copy, dr_page.PLACEHOLDER_RE, to this one).
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_dr_page_text.sql
\set ON_ERROR_STOP on
BEGIN;

UPDATE dr_releases SET state = 'frozen', published_at = NULL, doi = NULL, doi_rehearsal = false, concept_doi = NULL,
       page_md = NULL
 WHERE tag IN ('DR-seed', 'a2744-v0.3');
DELETE FROM dr_deposits WHERE tag IN ('DR-seed', 'a2744-v0.3');

CREATE FUNCTION pg_temp.zzz_try(p_sql text) RETURNS text
LANGUAGE plpgsql AS $$
BEGIN
  EXECUTE p_sql;
  RETURN 'ok';
EXCEPTION WHEN OTHERS THEN
  RETURN 'ERR: ' || SQLERRM;
END $$;

-- Every member archived (synthetic archive keys), every export file ready, a
-- bundle recorded, and the publish record of a release without a DOI with its
-- checks passed: all the gate asks, so only the page can refuse it.
CREATE FUNCTION pg_temp.zzz_make_ready(p_tag text) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE
  c uuid;
  h text := 'sha256:' || repeat('d', 64);
BEGIN
  PERFORM dr_export_begin(p_tag);
  c := dr_archive_claim(p_tag);
  PERFORM dr_bytes_mark(p_tag, (
    SELECT jsonb_agg(jsonb_build_object('storage_key', m.storage_key, 'content_hash', m.content_hash, 'state', 'copied',
                                        'archive_key', dr_member_pool(m.program_slug, dr_public_programs(m.tag)) || '/' || md5(m.storage_key) || md5(m.storage_key) || '/' || substr(m.storage_key, 6),
                                        'delivered_hash', 'sha256:' || md5(m.storage_key) || md5(m.storage_key),
                                        'registry', jsonb_build_object('content_type', 'application/octet-stream')))
    FROM dr_manifest m WHERE m.tag = p_tag AND m.byte_state NOT IN ('copied', 'stamped')), c);
  PERFORM dr_archive_release(p_tag, c);
  PERFORM dr_export_mark(p_tag, e.stream, e.partition, 'building') FROM dr_exports e
   WHERE e.tag = p_tag AND e.state <> 'ready';
  PERFORM dr_export_mark(p_tag, e.stream, e.partition, 'ready', 'sha256:' || repeat('a', 64), 1, 1)
  FROM dr_exports e WHERE e.tag = p_tag AND e.state = 'building';
  PERFORM dr_bundle_set(p_tag, jsonb_build_object(
    'storage_key', 'dr/' || p_tag || '/bundle/' || repeat('d', 16) || '/campfire-' || p_tag || '.tar.gz',
    'sha256', h, 'size_bytes', 10));
  PERFORM dr_deposit_begin(p_tag, 'none');
  PERFORM dr_publish_checks_set(p_tag, '{"guard": {"ok": true, "detail": "check_dr_page_text"}}', h);
  RETURN (SELECT state FROM dr_releases WHERE tag = p_tag);
END $$;

DO $$
DECLARE
  got text; line text; t text;
  draft text := E'## What is in this release\n\nThis release holds 3 spectra.\n\n### What changed\n\n'
             || E'TODO: what changed since the previous release.\n\n## Reduction\n\n'
             || E'TODO: one or two sentences on what is specific to this reduction.\n\n'
             || E'### Known limitations\n\n- TODO, or delete this section.\n';
  page text := E'## What is in this release\n\nThis release holds 3 spectra.\n\nNothing to do: a written page.\n';
BEGIN
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);

  -- ------------------------------------------------------------------ 1.
  FOREACH line IN ARRAY ARRAY['TODO', 'TODO: one or two sentences.', '- TODO, or delete this section.', '* TODO',
                              '  + TODO x', '> TODO', '## TODO', '**TODO** write it', '_TODO_', '1. TODO', '2) TODO',
                              E'\tTODO', '- > TODO'] LOOP
    IF NOT dr_page_has_placeholder(E'# Page\n\nText.\n' || line || E'\nMore.') THEN
      RAISE EXCEPTION 'not read as a placeholder: %', line;
    END IF;
  END LOOP;
  FOREACH line IN ARRAY ARRAY['Nothing to do.', 'todo: lower case', 'TODOS', 'TODO2', 'A TODO in a sentence.',
                              '`TODO`', '', 'Done.'] LOOP
    IF dr_page_has_placeholder(E'# Page\n\nText.\n' || line || E'\nMore.') THEN
      RAISE EXCEPTION 'read as a placeholder: %', line;
    END IF;
  END LOOP;
  IF dr_page_has_placeholder(NULL) OR NOT dr_page_has_placeholder(draft) OR dr_page_has_placeholder(page) THEN
    RAISE EXCEPTION 'dr_page_has_placeholder on NULL, the draft or the page';
  END IF;
  IF has_function_privilege('anon', 'public.dr_page_has_placeholder(text)', 'EXECUTE') THEN
    RAISE EXCEPTION 'anon may execute dr_page_has_placeholder';
  END IF;
  RAISE NOTICE 'OK 1: what a placeholder line is';

  -- ------------------------------------------------------------------ 2.
  FOREACH t IN ARRAY ARRAY['DR-seed', 'a2744-v0.3'] LOOP
    IF pg_temp.zzz_make_ready(t) <> 'ready' THEN RAISE EXCEPTION 'fixture: % not ready', t; END IF;
    got := pg_temp.zzz_try(format('SELECT dr_publish(%L)', t));
    IF got <> format('ERR: Release %s has no page text. Write it and run: campfire dr page push %s <dir>', t, t) THEN
      RAISE EXCEPTION '% published with no page text: %', t, got;
    END IF;
    UPDATE dr_releases SET page_md = E' \n\t\n' WHERE tag = t;
    got := pg_temp.zzz_try(format('SELECT dr_publish(%L)', t));
    IF got NOT LIKE format('ERR: Release %s has no page text.%%', t) THEN
      RAISE EXCEPTION '% published with blank page text: %', t, got;
    END IF;
    PERFORM dr_page_set(t, draft);      -- the draft as `dr release` pushes it
    got := pg_temp.zzz_try(format('SELECT dr_publish(%L)', t));
    IF got <> format('ERR: The page text of release %s still has a TODO line. Edit it and run: campfire dr page push %s <dir>', t, t) THEN
      RAISE EXCEPTION '% published with a TODO line: %', t, got;
    END IF;
    IF (SELECT state FROM dr_releases WHERE tag = t) <> 'ready'
       OR (SELECT activated_at FROM dr_deposits WHERE tag = t) IS NOT NULL THEN
      RAISE EXCEPTION '% changed on a refused publish', t;
    END IF;
    PERFORM dr_page_set(t, page);
    got := (dr_publish(t))->>'state';
    IF got <> 'published' THEN RAISE EXCEPTION '% with its page written: %', t, got; END IF;
  END LOOP;
  RAISE NOTICE 'OK 2: dr_publish needs the page written, for either scope';

  -- ------------------------------------------------------------------ 3.
  -- a release that went out before the rule (no page text) and was withdrawn
  UPDATE dr_releases SET page_md = NULL WHERE tag = 'DR-seed';
  PERFORM dr_withdraw('DR-seed', 'check_dr_page_text');
  got := (dr_publish('DR-seed'))->>'state';
  IF got <> 'published' THEN RAISE EXCEPTION 'a withdrawn release published again: %', got; END IF;
  RAISE NOTICE 'OK 3: a withdrawn release published again keeps its page';

  -- ------------------------------------------------------------------ 4.
  got := pg_temp.zzz_try(format('SELECT dr_page_set(%L, %L)', 'a2744-v0.3', draft));
  IF got <> 'ERR: The page text still has a TODO line, and release a2744-v0.3 is published. Edit it and push it again.' THEN
    RAISE EXCEPTION 'a published page got a TODO line: %', got;
  END IF;
  IF dr_page_has_placeholder((SELECT page_md FROM dr_releases WHERE tag = 'a2744-v0.3')) THEN
    RAISE EXCEPTION 'the refused page was set';
  END IF;
  UPDATE dr_releases SET state = 'retired' WHERE tag = 'a2744-v0.3';
  got := pg_temp.zzz_try(format('SELECT dr_page_set(%L, %L)', 'a2744-v0.3', '- TODO'));
  IF got NOT LIKE 'ERR: The page text still has a TODO line, and release a2744-v0.3 is retired.%' THEN
    RAISE EXCEPTION 'a retired page got a TODO line: %', got;
  END IF;
  PERFORM dr_page_set('a2744-v0.3', page || E'\nEdited after publication.\n');      -- still editable
  FOREACH t IN ARRAY ARRAY['', E'  \n\n\t'] LOOP
    got := pg_temp.zzz_try(format('SELECT dr_page_set(%L, %L)', 'DR-seed', t));
    IF got <> 'ERR: the page markdown is empty' THEN RAISE EXCEPTION 'blank page text set: %', got; END IF;
  END LOOP;
  RAISE NOTICE 'OK 4: dr_page_set keeps a published page written';
END $$;

ROLLBACK;

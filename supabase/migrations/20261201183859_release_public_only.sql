SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- A release is public: one 'public' export file per table and the field-level
-- file lists. No per-program export files, and the program roster is the same
-- for every caller.
SET local check_function_bodies = off;

DROP FUNCTION "public"."dr_program_roster"(text, text[]);

CREATE OR REPLACE FUNCTION public.dr_bytes_mark (
  p_tag     text,
  p_results jsonb,
  p_claim   uuid
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  v_state text;
  v_claim uuid;
  e jsonb;
  m dr_manifest%ROWTYPE;
  v_new text; v_key text; v_hash text; v_existing text;
  n_marked int := 0; n_registered int := 0; n_failed int := 0;
  n_copied int := 0; n_stamped int := 0; n_pending int := 0; n_stale int := 0;
  v_partitions text[] := '{}';
  v_rows int;
BEGIN
  PERFORM dr_require_admin();
  IF jsonb_typeof(p_results) IS DISTINCT FROM 'array' THEN
    RAISE EXCEPTION 'results must be a json array';
  END IF;
  IF jsonb_array_length(p_results) > 2000 THEN
    RAISE EXCEPTION 'at most 2000 results per call (got %)', jsonb_array_length(p_results);
  END IF;
  SELECT state, archive_claim INTO v_state, v_claim FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF v_state IS NULL THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF v_state NOT IN ('frozen', 'exporting', 'exported', 'copying', 'ready') THEN
    RAISE EXCEPTION 'release % is % (the byte pass needs a frozen, unpublished release)', p_tag, v_state;
  END IF;
  -- one archive run per release: only the run holding the claim records
  -- outcomes, and each batch refreshes it
  IF p_claim IS NULL OR v_claim IS DISTINCT FROM p_claim THEN
    RAISE EXCEPTION 'the archive claim on % is not held by this run (another `campfire dr archive` took it over)', p_tag;
  END IF;
  UPDATE dr_releases SET archive_claimed_at = now() WHERE tag = p_tag;

  FOR e IN SELECT * FROM jsonb_array_elements(p_results) LOOP
    v_new := e->>'state';
    v_key := e->>'archive_key';
    v_hash := e->>'stamped_hash';
    IF v_new IS NULL OR v_new NOT IN ('pending', 'copied', 'stamped', 'failed') THEN
      RAISE EXCEPTION 'invalid byte state % for %', v_new, e->>'storage_key';
    END IF;
    IF v_new IN ('copied', 'stamped') AND (v_key IS NULL OR v_key NOT LIKE 'archive/%') THEN
      RAISE EXCEPTION 'a % member needs an archive key under archive/ (%)', v_new, e->>'storage_key';
    END IF;
    IF v_new = 'stamped' AND (v_hash IS NULL OR v_hash !~ '^sha256:[0-9a-f]{64}$') THEN
      RAISE EXCEPTION 'a stamped member needs the sha256 of the stamped bytes (%)', e->>'storage_key';
    END IF;
    SELECT * INTO m FROM dr_manifest WHERE tag = p_tag AND storage_key = e->>'storage_key' FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'no member % in %', e->>'storage_key', p_tag; END IF;
    -- The outcome must be for THIS member's frozen bytes: a pass that fetched
    -- its page before the tag was purged and re-frozen carries the old
    -- generation's content hash (Codex on #601). Same hash = same bytes, so an
    -- old outcome is only applied when it is still true.
    IF e->>'content_hash' IS DISTINCT FROM m.content_hash THEN
      RAISE EXCEPTION 'outcome for % is for content % but the member froze %; refetch and rerun',
        m.storage_key, COALESCE(e->>'content_hash', '<none>'), m.content_hash;
    END IF;
    IF v_new = 'stamped' AND m.product_type NOT IN ('nirspec_spec', 'nirspec_lines') THEN
      RAISE EXCEPTION 'only NIRSpec FITS finals are stamped (% is %)', m.storage_key, m.product_type;
    END IF;
    -- A science hash the pass computed for a member frozen without one is kept
    -- (member + archive row), so later releases can reuse the stamped object
    -- (Codex on #601). A frozen hash is never overwritten.
    IF e->>'science_hash' IS NOT NULL THEN
      IF e->>'science_hash' !~ '^sha256:[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'malformed science hash for %', m.storage_key;
      END IF;
      IF m.science_hash IS NOT NULL AND m.science_hash <> e->>'science_hash' THEN
        RAISE EXCEPTION 'science hash of % disagrees with the frozen one', m.storage_key;
      END IF;
      m.science_hash := COALESCE(m.science_hash, e->>'science_hash');
    END IF;
    -- A member already archived stays archived: a slower concurrent run's
    -- failed / pending outcome for the same bytes is stale and ignored
    -- (Codex on #601); it is counted, not applied.
    IF m.byte_state IN ('copied', 'stamped') AND v_new IN ('failed', 'pending') THEN
      n_stale := n_stale + 1;
      CONTINUE;
    END IF;

    -- The archive row the outcome builds on must not be one a collection has
    -- claimed (its bytes are going), and the object the outcome names (found
    -- or written) must not have been deleted by a collection since the pass
    -- fetched its page (page_at, the server clock when dr_bytes_pending handed
    -- the row out; the tombstone dr_archive_collect_finish writes): either way
    -- the member fails with a reason and the next run, on a fresh page, copies
    -- again (P4e). The existing row is locked first so a collection finishing
    -- under us is waited for, then seen as absent plus its tombstone.
    IF v_new IN ('copied', 'stamped') THEN
      SELECT so.status INTO v_existing FROM storage_objects so
       WHERE so.backend = m.backend AND so.bucket = m.bucket AND so.storage_key = v_key AND so.root = 'archive'
       FOR UPDATE;
      IF FOUND AND v_existing <> 'archived' THEN
        v_new := 'failed';
        e := e || jsonb_build_object('error', format('archive object %s is being collected; copy it again', v_key));
      ELSIF NOT FOUND AND (e->>'page_at') IS NOT NULL
            AND EXISTS (SELECT 1 FROM archive_collections c
                         WHERE c.storage_key = v_key AND c.collected_at > (e->>'page_at')::timestamptz) THEN
        v_new := 'failed';
        e := e || jsonb_build_object('error', format('archive object %s was collected at %s, after this pass fetched its page; copy it again',
                                                     v_key, (SELECT c.collected_at FROM archive_collections c WHERE c.storage_key = v_key)));
      END IF;
    END IF;

    -- A newly created archive object gets its registry row (an existing row:
    -- the same object reused, or a crash after the insert, is kept as it is;
    -- archive rows are immutable).
    IF v_new IN ('copied', 'stamped') AND (e->'registry') IS NOT NULL AND jsonb_typeof(e->'registry') = 'object' THEN
      INSERT INTO storage_objects (backend, bucket, storage_key, root, status, content_hash, science_hash,
                                   size_bytes, stored_size_bytes, content_type, product_type, instrument,
                                   observation, field, filter, spectrum_id, program_slug, deployment_id,
                                   cfpipe_version, archived_from_key, archived_at, uploaded_by, updated_at)
      VALUES (m.backend, m.bucket, v_key, 'archive', 'archived',
              CASE WHEN v_new = 'stamped' THEN v_hash ELSE m.content_hash END,
              m.science_hash,
              COALESCE((e->'registry'->>'size_bytes')::bigint, m.size_bytes),
              (e->'registry'->>'stored_size_bytes')::bigint,
              COALESCE(e->'registry'->>'content_type', 'application/octet-stream'),
              m.product_type, e->'registry'->>'instrument',
              -- provenance only: an observation or deployment removed since
              -- the freeze must not abort the batch on its foreign key
              (SELECT o.name FROM observations o WHERE o.name = e->'registry'->>'observation'),
              m.field, e->'registry'->>'filter', m.spectrum_id, m.program_slug,
              (SELECT d.id FROM deployments d WHERE d.id = (e->'registry'->>'deployment_id')::integer),
              e->'registry'->>'cfpipe_version',
              m.storage_key, now(), auth.uid(), now())
      ON CONFLICT (backend, bucket, storage_key) DO NOTHING;
      GET DIAGNOSTICS v_rows = ROW_COUNT;
      n_registered := n_registered + v_rows;
    END IF;
    IF v_new IN ('copied', 'stamped') AND NOT EXISTS (
         SELECT 1 FROM storage_objects so
         WHERE so.backend = m.backend AND so.bucket = m.bucket AND so.storage_key = v_key
           AND so.root = 'archive' AND so.status = 'archived') THEN
      RAISE EXCEPTION 'archive object % is not registered as archived (pass its registry row; a collecting row is being deleted, retry later)', v_key;
    END IF;

    -- ...and on the live registry row a later freeze copies it from, while
    -- that row still describes these exact bytes and has none (Codex on #601)
    IF e->>'science_hash' IS NOT NULL THEN
      UPDATE storage_objects so
         SET science_hash = e->>'science_hash', updated_at = now()
       WHERE so.backend = m.backend AND so.bucket = m.bucket AND so.storage_key = m.storage_key
         AND so.root = 'live' AND so.content_hash = m.content_hash AND so.science_hash IS NULL;
    END IF;
    UPDATE dr_manifest
       SET byte_state = v_new,
           science_hash = m.science_hash,
           archive_key = CASE WHEN v_new IN ('copied', 'stamped') THEN v_key END,
           stamped_hash = CASE WHEN v_new = 'stamped' THEN v_hash END,
           byte_error = CASE WHEN v_new = 'failed' THEN left(COALESCE(e->>'error', 'failed'), 2000) END,
           updated_at = now()
     WHERE tag = p_tag AND storage_key = m.storage_key;
    n_marked := n_marked + 1;
    CASE v_new WHEN 'copied' THEN n_copied := n_copied + 1;
               WHEN 'stamped' THEN n_stamped := n_stamped + 1;
               WHEN 'failed' THEN n_failed := n_failed + 1;
               ELSE n_pending := n_pending + 1; END CASE;
    -- the file list that names this member: 'public' for a program's file
    -- (the one program-scoped export file), else its field-level component
    v_partitions := array_append(v_partitions, CASE WHEN m.program_slug IS NOT NULL THEN 'public' ELSE m.component END);
  END LOOP;

  -- Built member files no longer match the rows: back to pending.
  UPDATE dr_exports
     SET state = 'pending', sha256 = NULL, size_bytes = NULL, rows = NULL, built_at = NULL, error = NULL,
         claim_token = NULL, claimed_at = NULL
   -- `building` too: a builder mid-way through this file read the old rows,
   -- and dr_export_mark refuses its ready mark once the row is not building
   -- (lock order: the release row is already held above, as in dr_export_mark)
   WHERE tag = p_tag AND stream = 'manifest' AND state IN ('ready', 'building') AND partition = ANY (v_partitions);

  IF n_copied + n_stamped > 0 THEN
    INSERT INTO deploy_events (actor, action, affected_count, metadata)
    VALUES (auth.uid(), 'archive', n_copied + n_stamped,
            jsonb_build_object('dr_tag', p_tag, 'copied', n_copied, 'stamped', n_stamped,
                               'registered', n_registered, 'failed', n_failed));
  END IF;

  RETURN jsonb_build_object('tag', p_tag, 'marked', n_marked, 'copied', n_copied, 'stamped', n_stamped,
                            'failed', n_failed, 'pending', n_pending, 'registered', n_registered,
                            'stale', n_stale, 'state', dr_derive_state(p_tag));
END;
$function$;

CREATE OR REPLACE FUNCTION public.dr_export_partitions (
  p_tag text
)
  RETURNS TABLE (
    stream      text,
    partition   text,
    storage_key text,
    n_rows      bigint
  )
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '120s'
  AS $function$
DECLARE
  v_pub text[] := dr_public_programs(p_tag);
BEGIN
  PERFORM dr_require_admin();
  RETURN QUERY
  WITH counts AS (
    -- A release is public: one file per table, 'public', for the programs
    -- public at the freeze (dr_public_programs). Proprietary programs frozen
    -- with it are not exported.
    SELECT x.stream, 'public'::text AS partition, x.n FROM (
      SELECT 'objects'::text AS stream, count(*) AS n FROM dr_objects o WHERE o.tag = p_tag AND o.evidence_programs && v_pub
      UNION ALL
      SELECT 'spectra', count(*) FROM dr_spectra s WHERE s.tag = p_tag AND s.program_slug = ANY (v_pub)
      UNION ALL
      SELECT 'line_fits', count(*) FROM dr_line_fits f JOIN dr_spectra s ON s.tag = f.tag AND s.id = f.spectrum_id
      WHERE f.tag = p_tag AND s.program_slug = ANY (v_pub)
      UNION ALL
      SELECT 'photometry', count(*) FROM dr_catalog_matches ph
      JOIN dr_objects o ON o.tag = ph.tag AND o.id = ph.object_id
      WHERE ph.tag = p_tag AND o.evidence_programs && v_pub
      UNION ALL
      SELECT 'manifest', count(*) FROM dr_manifest m
      WHERE m.tag = p_tag AND m.component <> 'page' AND m.program_slug = ANY (v_pub)
    ) x WHERE x.n > 0
    UNION ALL
    -- field-level files (no program): one file list per component. The
    -- release page document (component 'page') is served by the release
    -- page, not exported.
    SELECT 'manifest', m.component, count(*)
    FROM dr_manifest m WHERE m.tag = p_tag AND m.component <> 'page' AND m.program_slug IS NULL
    GROUP BY m.component
  )
  SELECT c.stream, c.partition, dr_export_key(p_tag, c.stream, c.partition), c.n
  FROM counts c
  ORDER BY c.stream, c.partition;
END;
$function$;

CREATE OR REPLACE FUNCTION public.dr_program_roster (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
  SELECT COALESCE(jsonb_object_agg(t.program_slug, jsonb_build_object(
           'is_public', true, 'spectra', t.n,
           'name', (SELECT p.program_name FROM programs p WHERE p.slug = t.program_slug),
           'cfpipe_versions', t.versions, 'crds_contexts', t.contexts)), '{}'::jsonb)
  FROM (SELECT s.program_slug, count(*) AS n,
               COALESCE(jsonb_agg(DISTINCT s.cfpipe_version) FILTER (WHERE s.cfpipe_version IS NOT NULL), '[]'::jsonb) AS versions,
               COALESCE(jsonb_agg(DISTINCT s.crds_context) FILTER (WHERE s.crds_context IS NOT NULL), '[]'::jsonb) AS contexts
        FROM dr_spectra s
        WHERE s.tag = p_tag AND s.program_slug = ANY (dr_public_programs(p_tag))
        GROUP BY s.program_slug) t;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_program_roster"(text) FROM PUBLIC, "anon", "authenticated";

COMMENT ON FUNCTION "public"."dr_export_partitions"(text) IS 'Every (stream, partition) of a data release that has rows, with the export storage key and the row count. One ''public'' file per table for the programs public at the freeze; field-level file lists by component. Admin or service_role.';

COMMENT ON FUNCTION "public"."dr_program_roster"(text) IS 'The programs of a release (those public at its freeze), each with spectra, cfpipe_versions and crds_contexts: what campfire cite and the release record list. The same for every caller.';

REVOKE ALL ON FUNCTION "public"."dr_program_roster"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_program_roster"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_program_roster"(text) TO "service_role";

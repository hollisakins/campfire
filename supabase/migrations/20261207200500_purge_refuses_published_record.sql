SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- A release whose DOI record is public is never purged, and a purge deletes
-- files before it removes the release: the refusal moves to where the files
-- are planned and claimed (dr_purge_archive_plan, dr_archive_collect_begin),
-- through one check shared with dr_purge_release
-- (dr_refuse_published_record). Function bodies only.
SET local check_function_bodies = off;

CREATE OR REPLACE FUNCTION public.dr_archive_collect_begin (
  p_keys  text[],
  p_tag   text   DEFAULT NULL::text,
  p_claim uuid   DEFAULT NULL::uuid
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  k text;
  so storage_objects%ROWTYPE;
  r dr_releases%ROWTYPE;
  refs text[];
  v_claim uuid := COALESCE(p_claim, gen_random_uuid());
  n_claimed int := 0;
  n_already int := 0;
  v_bytes bigint := 0;
BEGIN
  PERFORM dr_require_admin();
  IF p_keys IS NULL OR cardinality(p_keys) = 0 THEN
    RETURN jsonb_build_object('claim', v_claim, 'claimed', 0, 'already_collecting', 0, 'bytes', 0);
  END IF;
  IF cardinality(p_keys) > 2000 THEN
    RAISE EXCEPTION 'dr_archive_collect_begin: at most 2000 keys per call (got %)', cardinality(p_keys);
  END IF;
  -- No freeze can add a manifest row (a reference) while this runs: the same
  -- advisory lock dr_freeze_job holds for the whole freeze (begin_deploy_scope
  -- tries it and refuses while it is held, so a deploy waits for us too).
  PERFORM pg_advisory_xact_lock(hashtext('campfire.dr_freeze'));
  IF p_tag IS NOT NULL THEN
    -- ...and the tag cannot be published under us: dr_publish locks this row,
    -- and the `purging` state it is left in refuses publish, archive, export
    -- and re-freeze until dr_purge_release removes the tag.
    SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'no release %', p_tag;
    END IF;
    IF r.state IN ('published', 'withdrawn', 'retired') THEN
      RAISE EXCEPTION 'release % is %; its archive objects are never collected under its tag', p_tag, r.state;
    END IF;
    -- A publication that stopped after its DOI record went out leaves the
    -- release `ready`: refused here, before the state changes or a file goes.
    PERFORM dr_refuse_published_record(p_tag);
    IF r.state = 'freezing' AND r.freeze_started_at > now() - interval '1 hour' THEN
      RAISE EXCEPTION 'release % is freezing (started %); wait for it to finish or fail', p_tag, r.freeze_started_at;
    END IF;
    IF r.state <> 'purging' THEN
      UPDATE dr_releases SET state = 'purging', updated_at = now() WHERE tag = p_tag;
    END IF;
  END IF;
  FOREACH k IN ARRAY p_keys LOOP
    SELECT * INTO so FROM storage_objects WHERE storage_key = k AND root = 'archive' FOR UPDATE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'dr_archive_collect_begin: % is not an archive registry row', k;
    END IF;
    IF so.status = 'collected' THEN
      n_already := n_already + 1;
      CONTINUE;
    END IF;
    IF so.status = 'collecting' THEN
      -- one collector per object: our own claim is refreshed; another run's
      -- claim refreshed in the last 10 minutes belongs to a live run; an older
      -- one is a dead run's and is taken over (the same rule as the archive
      -- claim). The token is what fences the dead run if it ever resumes:
      -- dr_archive_collect_verify / _finish act only on rows it still owns.
      IF so.collect_claim IS DISTINCT FROM v_claim AND so.updated_at > now() - interval '10 minutes' THEN
        RAISE EXCEPTION 'dr_archive_collect_begin: % is being collected by another run (claimed %); wait for it to finish, or re-run after 10 minutes',
          k, so.updated_at;
      END IF;
      UPDATE storage_objects SET collect_claim = v_claim, updated_at = now() WHERE id = so.id;
      n_already := n_already + 1;
      CONTINUE;
    END IF;
    refs := archive_object_references(so.storage_key, so.archived_from_key, so.content_hash);
    IF p_tag IS NOT NULL THEN
      refs := array_remove(refs, p_tag);
    END IF;
    IF cardinality(refs) > 0 THEN
      RAISE EXCEPTION 'dr_archive_collect_begin: % is still referenced by release(s) %', k, array_to_string(refs, ', ');
    END IF;
    UPDATE storage_objects SET status = 'collecting', collect_claim = v_claim, updated_at = now() WHERE id = so.id;
    n_claimed := n_claimed + 1;
    v_bytes := v_bytes + COALESCE(so.stored_size_bytes, so.size_bytes, 0);
  END LOOP;
  RETURN jsonb_build_object('claim', v_claim, 'claimed', n_claimed, 'already_collecting', n_already, 'bytes', v_bytes);
END;
$function$;

CREATE OR REPLACE FUNCTION public.dr_purge_archive_plan (
  p_tag      text,
  p_after_id bigint  DEFAULT 0,
  p_limit    integer DEFAULT 1000
)
  RETURNS TABLE (
    id                bigint,
    backend           text,
    bucket            text,
    storage_key       text,
    content_hash      text,
    size_bytes        bigint,
    stored_size_bytes bigint,
    product_type      text,
    status            text
  )
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
BEGIN
  PERFORM dr_require_admin();
  IF p_limit IS NULL OR p_limit < 1 OR p_limit > 2000 THEN
    RAISE EXCEPTION 'dr_purge_archive_plan: p_limit must be 1..2000 (got %)', p_limit;
  END IF;
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'no release %', p_tag;
  END IF;
  IF r.state IN ('published', 'withdrawn', 'retired') THEN
    RAISE EXCEPTION 'release % is %; a published DR''s archive objects are never collected through a purge', p_tag, r.state;
  END IF;
  PERFORM dr_refuse_published_record(p_tag);      -- before a single file is planned for deletion
  -- the same waits as dr_purge_release: a live archive run would still be
  -- creating objects for this tag
  IF r.archive_claim IS NOT NULL AND r.archive_claimed_at > now() - interval '10 minutes' THEN
    RAISE EXCEPTION 'release % is being archived (a claim is live); wait for `campfire dr archive` to finish', p_tag;
  END IF;
  RETURN QUERY
    WITH mine AS (
      -- every archived (or half-collected) object this tag references, either way
      SELECT so.*
      FROM storage_objects so
      WHERE so.root = 'archive' AND so.status IN ('archived', 'collecting')
        AND so.id > COALESCE(p_after_id, 0)
        AND (EXISTS (SELECT 1 FROM dr_manifest m WHERE m.tag = p_tag AND m.archive_key = so.storage_key)
             OR EXISTS (SELECT 1 FROM dr_manifest m WHERE m.tag = p_tag
                        AND m.storage_key = so.archived_from_key AND m.content_hash = so.content_hash))
    )
    SELECT mine.id, mine.backend, mine.bucket, mine.storage_key, mine.content_hash,
           mine.size_bytes, mine.stored_size_bytes, mine.product_type, mine.status
    FROM mine
    WHERE mine.status = 'collecting'
       OR archive_object_references(mine.storage_key, mine.archived_from_key, mine.content_hash) = ARRAY[p_tag]
    ORDER BY mine.id
    LIMIT p_limit;
END;
$function$;

CREATE OR REPLACE FUNCTION public.dr_purge_release (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '300s'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
  n_members bigint; n_lines bigint; n_phot bigint; n_spectra bigint; n_objects bigint; n_exports bigint;
  n_targets bigint; n_slines bigint; n_bands bigint; n_nircam bigint; n_fields bigint;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'no release %', p_tag;
  END IF;
  IF r.state IN ('published', 'withdrawn', 'retired') THEN
    RAISE EXCEPTION 'release % is %; a published DR is never purged (withdraw hides it, bytes stay)', p_tag, r.state;
  END IF;
  -- its DOI record is public: the release behind it is finished, not removed
  PERFORM dr_refuse_published_record(p_tag);
  IF r.state = 'freezing' AND r.freeze_started_at > now() - interval '1 hour' THEN
    RAISE EXCEPTION 'release % is freezing (started %); wait for it to finish or fail', p_tag, r.freeze_started_at;
  END IF;
  -- An export run still building a file would upload it after the prefix is
  -- deleted, and nothing would name it again. A builder claims under this
  -- same release-row lock, so once the purge commits no new claim is
  -- possible; a claim older than the 10-minute takeover window is dead.
  IF EXISTS (SELECT 1 FROM dr_exports x WHERE x.tag = p_tag AND x.state = 'building'
              AND x.claimed_at > now() - interval '10 minutes') THEN
    RAISE EXCEPTION 'release % is being exported (a build claim is live); wait for `campfire dr export` to finish', p_tag;
  END IF;
  -- likewise an archive run: it would upload archive objects no row names (P4c)
  IF r.archive_claim IS NOT NULL AND r.archive_claimed_at > now() - interval '10 minutes' THEN
    RAISE EXCEPTION 'release % is being archived (a claim is live); wait for `campfire dr archive` to finish', p_tag;
  END IF;
  PERFORM dr_cron_unschedule(p_tag);
  DELETE FROM dr_manifest         WHERE tag = p_tag; GET DIAGNOSTICS n_members = ROW_COUNT;
  DELETE FROM dr_lines   WHERE tag = p_tag; GET DIAGNOSTICS n_slines = ROW_COUNT;
  DELETE FROM dr_line_fits        WHERE tag = p_tag; GET DIAGNOSTICS n_lines = ROW_COUNT;
  DELETE FROM dr_photometry WHERE tag = p_tag; GET DIAGNOSTICS n_bands = ROW_COUNT;
  DELETE FROM dr_catalog_matches       WHERE tag = p_tag; GET DIAGNOSTICS n_phot = ROW_COUNT;
  DELETE FROM dr_spectra          WHERE tag = p_tag; GET DIAGNOSTICS n_spectra = ROW_COUNT;
  DELETE FROM dr_targets          WHERE tag = p_tag; GET DIAGNOSTICS n_targets = ROW_COUNT;
  DELETE FROM dr_objects          WHERE tag = p_tag; GET DIAGNOSTICS n_objects = ROW_COUNT;
  DELETE FROM dr_mosaics    WHERE tag = p_tag; GET DIAGNOSTICS n_nircam = ROW_COUNT;
  DELETE FROM dr_fields           WHERE tag = p_tag; GET DIAGNOSTICS n_fields = ROW_COUNT;
  DELETE FROM dr_programs         WHERE tag = p_tag;
  DELETE FROM dr_observations     WHERE tag = p_tag;
  DELETE FROM dr_shutters         WHERE tag = p_tag;
  DELETE FROM dr_filter_options   WHERE tag = p_tag;
  DELETE FROM dr_exports          WHERE tag = p_tag; GET DIAGNOSTICS n_exports = ROW_COUNT;
  DELETE FROM dr_release_totals   WHERE tag = p_tag;
  DELETE FROM dr_deposits         WHERE tag = p_tag;
  PERFORM dr_index_drop_internal(p_tag);      -- its index schema goes with it
  DELETE FROM dr_releases         WHERE tag = p_tag;
  INSERT INTO deploy_events (actor, action, affected_count, metadata)
  VALUES (auth.uid(), 'delete', n_spectra::int,
          jsonb_build_object('dr_tag', p_tag, 'purge', true, 'state_before', r.state,
                             'rows', jsonb_build_object('spectra', n_spectra, 'objects', n_objects,
                               'line_fits', n_lines, 'photometry', n_phot, 'manifest', n_members,
                               'targets', n_targets, 'spectrum_lines', n_slines, 'photometry_bands', n_bands,
                               'mosaics', n_nircam, 'fields', n_fields,
                               'exports', n_exports)));
  RETURN jsonb_build_object('tag', p_tag, 'state_before', r.state,
                            'deleted', jsonb_build_object('spectra', n_spectra, 'objects', n_objects,
                              'line_fits', n_lines, 'photometry', n_phot, 'manifest', n_members,
                              'targets', n_targets, 'spectrum_lines', n_slines, 'photometry_bands', n_bands,
                              'mosaics', n_nircam, 'fields', n_fields,
                              'exports', n_exports));
END;
$function$;

CREATE OR REPLACE FUNCTION public.dr_refuse_published_record (
  p_tag text
)
  RETURNS void
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  v_doi text;
BEGIN
  SELECT COALESCE(d.doi, '') INTO v_doi FROM dr_deposits d WHERE d.tag = p_tag AND d.record_published_at IS NOT NULL;
  IF FOUND THEN
    RAISE EXCEPTION 'the DOI record of % is published (%); finish its publication (`campfire dr publish %`), a published record is never deleted',
      p_tag, v_doi, p_tag;
  END IF;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_refuse_published_record"(text) FROM PUBLIC, "anon", "authenticated";

COMMENT ON FUNCTION "public"."dr_refuse_published_record"(text) IS 'Raise when the DOI record of a data release is published: such a release is finished, not purged, and none of its archived files are collected. Internal: called by dr_purge_release, dr_purge_archive_plan and dr_archive_collect_begin.';

REVOKE ALL ON FUNCTION "public"."dr_refuse_published_record"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_refuse_published_record"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_refuse_published_record"(text) TO "service_role";

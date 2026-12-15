SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- Review findings on the release lifecycle (#777). Function bodies, and one
-- value rewritten on the rows of existing spectroscopy releases.
--  * A release whose DOI record is public is never purged, and a purge
--    deletes files before it removes the release: the refusal moves to where
--    the files are planned and claimed (dr_purge_archive_plan,
--    dr_archive_collect_begin), through one check shared with
--    dr_purge_release (dr_refuse_published_record).
--  * A withdrawn release is published again with the DOI it has: dr_publish
--    took another one there with none of the checks dr_doi_set makes.
--  * A release row's `fields` counted every frozen field, so `fields` minus
--    `nirspec_fields` gave the number of fields only proprietary programs
--    observed, on a row everyone reads. It is now the public programs' count.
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

CREATE OR REPLACE FUNCTION public.dr_publish (
  p_tag          text,
  p_doi          text    DEFAULT NULL::text,
  p_known_issues text    DEFAULT NULL::text,
  p_rehearsal    boolean DEFAULT false
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
  dep dr_deposits%ROWTYPE;
  v_state text;
  v_when timestamptz := now();
  v_doi text;
  v_failed text;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF p_doi IS NOT NULL AND p_doi !~ '^10\.[0-9]{4,9}/\S+$' THEN
    RAISE EXCEPTION 'not a DOI: % (expected 10.<registrant>/<suffix>)', p_doi;
  END IF;
  IF r.state = 'published' THEN
    RAISE EXCEPTION 'release % is already published', p_tag;
  END IF;
  IF r.state = 'retired' THEN
    RAISE EXCEPTION 'release % is retired; its files are deleted and it is never published again', p_tag;
  END IF;
  -- Serialized with begin_deploy_scope (same lock): a deploy or a removal
  -- holding a live lease may be deleting or replacing what this release
  -- names, and a removal checks the releases only after taking its lease.
  -- Either the removal sees `published` and refuses, or this sees the lease
  -- (Codex on #602).
  PERFORM pg_advisory_xact_lock(hashtext('campfire.dr_freeze'));
  -- Lock the covered scopes' lease rows BEFORE classifying them: a resuming
  -- removal's heartbeat (which does not take the advisory lock) would
  -- otherwise refresh a lease between the live check below and the stale
  -- bump, and keep deleting after the publish. With the row locked its
  -- heartbeat waits, then re-checks its version against the bumped row and
  -- fails (Codex on #602).
  PERFORM 1 FROM deploy_scope_state d
   WHERE d.in_progress_since IS NOT NULL
     AND ((d.scope_type = 'observation'
           AND d.scope_key IN (SELECT DISTINCT s.observation FROM dr_spectra s WHERE s.tag = p_tag))
       OR (d.scope_type = 'field'
           AND d.scope_key IN (SELECT DISTINCT m.field FROM dr_manifest m WHERE m.tag = p_tag AND m.field IS NOT NULL)))
     FOR UPDATE;
  -- only leases on scopes this release covers matter: an unrelated upload
  -- elsewhere cannot touch what the release names (Codex on #602)
  IF EXISTS (SELECT 1 FROM deploy_scope_state d
              WHERE d.in_progress_since IS NOT NULL
                AND COALESCE(d.heartbeat_at, d.in_progress_since) >= now() - deploy_lease_ttl()
                AND ((d.scope_type = 'observation'
                      AND d.scope_key IN (SELECT DISTINCT s.observation FROM dr_spectra s WHERE s.tag = p_tag))
                  OR (d.scope_type = 'field'
                      AND d.scope_key IN (SELECT DISTINCT m.field FROM dr_manifest m WHERE m.tag = p_tag AND m.field IS NOT NULL)
                         ))) THEN
    RAISE EXCEPTION 'a deploy or removal is in progress on a scope % covers (live deploy lease); publish it when that has finished', p_tag;
  END IF;
  -- A STALE lease on a scope this release covers belongs to a process that
  -- stopped heartbeating and could resume: bump its version (the ownership
  -- token heartbeat / claim check) and clear it, so a resumed removal fails its
  -- next lease check instead of deleting what is now published (Codex on #602).
  UPDATE deploy_scope_state d
     SET version = d.version + 1, in_progress_since = NULL, in_progress_by = NULL,
         in_progress_host = NULL, heartbeat_at = NULL, updated_at = now()
   WHERE d.in_progress_since IS NOT NULL
     AND ((d.scope_type = 'observation'
           AND d.scope_key IN (SELECT DISTINCT s.observation FROM dr_spectra s WHERE s.tag = p_tag))
       OR (d.scope_type = 'field'
           AND d.scope_key IN (SELECT DISTINCT m.field FROM dr_manifest m WHERE m.tag = p_tag AND m.field IS NOT NULL)));
  v_doi := COALESCE(p_doi, r.doi);
  IF r.state = 'withdrawn' THEN
    -- published again: it passed the gate when it first went out, and keeps
    -- its date (its bundle carries it) and its DOI. Another DOI here would
    -- replace the one its record and its bundle carry, with none of the
    -- checks dr_doi_set makes.
    IF p_doi IS NOT NULL AND p_doi IS DISTINCT FROM r.doi THEN
      RAISE EXCEPTION 'release % is published again with the DOI it has (%); % is refused (`campfire dr doi` sets a DOI, with its checks)',
        p_tag, COALESCE(r.doi, 'none'), p_doi;
    END IF;
    v_when := COALESCE(r.published_at, now());
  ELSE
    v_state := dr_derive_state(p_tag);
    IF v_state IS DISTINCT FROM 'ready' THEN
      RAISE EXCEPTION 'release % is % (publish needs ready: every export file built and every member archived)', p_tag, v_state;
    END IF;
    -- The publish gate. `campfire dr publish` reserves the DOI, builds the
    -- bundle with it, checks the release and deposits it, recording each step
    -- (dr_deposit_*, dr_publish_checks_set); this refuses a release whose
    -- record is missing, failed or stale. Publishing without a DOI is a
    -- recorded choice (provider none), not the absence of a record.
    SELECT * INTO dep FROM dr_deposits WHERE tag = p_tag FOR UPDATE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'release % has no publish record: `campfire dr publish %` reserves its DOI, checks and deposits it (--no-doi publishes without one)', p_tag, p_tag;
    END IF;
    IF dep.checks_passed IS NOT TRUE THEN
      SELECT string_agg(c.key, ', ' ORDER BY c.key) INTO v_failed
        FROM jsonb_each(COALESCE(dep.checks, '{}'::jsonb)) c WHERE (c.value->>'ok') IS DISTINCT FROM 'true';
      RAISE EXCEPTION 'release % did not pass its publish checks (%)', p_tag, COALESCE(v_failed, 'none recorded');
    END IF;
    IF dep.checked_at IS NULL OR dep.checked_at < r.frozen_at
       OR dep.checks_bundle_sha256 IS DISTINCT FROM (r.bundle->>'sha256') THEN
      RAISE EXCEPTION 'the publish checks of % are older than its freeze or its bundle; run `campfire dr publish %` again', p_tag, p_tag;
    END IF;
    IF dep.provider = 'zenodo' THEN
      IF dep.record_published_at IS NULL OR dep.doi IS NULL THEN
        RAISE EXCEPTION 'the DOI record of % is not published yet; `campfire dr publish %` finishes it', p_tag, p_tag;
      END IF;
      IF dep.bundle_sha256 IS DISTINCT FROM (r.bundle->>'sha256') THEN
        RAISE EXCEPTION 'the bundle of % changed after it was deposited (the deposited one is %)', p_tag, dep.bundle_sha256;
      END IF;
      IF dep.sandbox AND NOT COALESCE(p_rehearsal, false) THEN
        RAISE EXCEPTION 'release % is deposited on the sandbox (%): a rehearsal DOI. Publish it as a rehearsal on purpose (--sandbox), or discard the deposit and deposit it for real', p_tag, dep.doi;
      END IF;
    END IF;
    -- the DOI is the one the bundle was built with
    IF v_doi IS DISTINCT FROM dep.doi THEN
      RAISE EXCEPTION 'release % was checked with DOI %, not %', p_tag, COALESCE(dep.doi, '(none)'), COALESCE(v_doi, '(none)');
    END IF;
    v_when := dep.planned_published_at;
    UPDATE dr_deposits SET activated_at = now(), updated_at = now() WHERE tag = p_tag;
  END IF;
  IF v_doi LIKE '10.5072/%' AND NOT COALESCE(p_rehearsal, false) AND r.state <> 'withdrawn' THEN
    RAISE EXCEPTION '% is a rehearsal DOI (prefix 10.5072); publish with it only as a rehearsal (--sandbox)', v_doi;
  END IF;
  UPDATE dr_releases
     SET state = 'published', published_at = v_when, published_by = auth.uid(),
         doi = v_doi, doi_rehearsal = COALESCE(v_doi LIKE '10.5072/%', false),
         known_issues = COALESCE(p_known_issues, known_issues),
         withdrawn_at = NULL, withdrawn_by = NULL, updated_at = now()
   WHERE tag = p_tag;
  -- an index built before publication opens to the public roles now
  PERFORM dr_index_reader_grants(p_tag);
  INSERT INTO deploy_events (actor, action, affected_count, metadata)
  VALUES (auth.uid(), 'publish_dr', COALESCE((r.counts->>'spectra')::int, 0),
          jsonb_build_object('dr_tag', p_tag, 'doi', v_doi, 'state_before', r.state));
  RETURN (SELECT to_jsonb(x) - 'snapshot_xmin' FROM dr_releases x WHERE x.tag = p_tag);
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

CREATE OR REPLACE FUNCTION public.dr_release_counts_public (
  p_tag    text,
  p_totals jsonb
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  pp text[];
  v jsonb := COALESCE(p_totals, '{}'::jsonb);
BEGIN
  IF NOT EXISTS (SELECT 1 FROM dr_spectra s WHERE s.tag = p_tag) THEN
    RETURN v;
  END IF;
  pp := dr_public_programs(p_tag);
  -- counts with no public meaning: how many programs, observations and
  -- shutters were frozen, and a freeze diagnostic
  v := v - 'frozen_programs' - 'frozen_observations' - 'shutters' - 'redshift_auto_mismatch';
  RETURN v || jsonb_build_object(
    'spectra', (SELECT count(*) FROM dr_spectra s WHERE s.tag = p_tag AND s.program_slug = ANY (pp)),
    'targets', (SELECT count(*) FROM dr_targets t WHERE t.tag = p_tag AND t.program_slug = ANY (pp)),
    'objects', (SELECT count(*) FROM dr_objects o WHERE o.tag = p_tag AND o.evidence_programs && pp),
    'line_fits', (SELECT count(*) FROM dr_line_fits f WHERE f.tag = p_tag AND f.program_slug = ANY (pp)),
    'spectrum_lines', (SELECT count(*) FROM dr_lines l
                       JOIN dr_spectra s ON s.tag = l.tag AND s.id = l.spectrum_id
                       WHERE l.tag = p_tag AND s.program_slug = ANY (pp)),
    'photometry', (SELECT count(*) FROM dr_catalog_matches ph
                   JOIN dr_objects o ON o.tag = ph.tag AND o.id = ph.object_id
                   WHERE ph.tag = p_tag AND o.evidence_programs && pp),
    'photometry_bands', (SELECT count(*) FROM dr_photometry b
                         JOIN dr_objects o ON o.tag = b.tag AND o.id = b.object_id
                         WHERE b.tag = p_tag AND o.evidence_programs && pp),
    'manifest', (SELECT count(*) FROM dr_manifest m
                 WHERE m.tag = p_tag AND m.component <> 'page' AND (m.program_slug IS NULL OR m.program_slug = ANY (pp))),
    'manifest_by_type', (SELECT COALESCE(jsonb_object_agg(t.product_type, t.n), '{}'::jsonb)
                         FROM (SELECT m.product_type, count(*) AS n FROM dr_manifest m
                               WHERE m.tag = p_tag AND m.component <> 'page'
                                 AND (m.program_slug IS NULL OR m.program_slug = ANY (pp))
                               GROUP BY m.product_type) t),
    'by_component', COALESCE(v -> 'by_component', '{}'::jsonb)
                    || (SELECT COALESCE(jsonb_object_agg(t.component, COALESCE(v -> 'by_component' -> t.component, '{}'::jsonb)
                                                         || jsonb_build_object('files', t.n, 'bytes', t.b)), '{}'::jsonb)
                        FROM (SELECT c.component,
                                     count(m.storage_key) AS n, COALESCE(sum(m.size_bytes), 0) AS b
                              FROM (SELECT DISTINCT x.component FROM dr_manifest x
                                    WHERE x.tag = p_tag AND x.component <> 'page' AND x.program_slug IS NOT NULL) c
                              LEFT JOIN dr_manifest m ON m.tag = p_tag AND m.component = c.component
                                                     AND (m.program_slug IS NULL OR m.program_slug = ANY (pp))
                              GROUP BY c.component) t),
    'nirspec_programs', cardinality(pp),
    'nirspec_fields', (SELECT count(DISTINCT t.field) FROM dr_spectra s
                       JOIN dr_targets t ON t.tag = s.tag AND t.target_id = s.target_id
                       WHERE s.tag = p_tag AND s.program_slug = ANY (pp)),
    -- `fields` counted every frozen field: the difference from nirspec_fields
    -- was the number of fields only proprietary programs observed
    'fields', (SELECT count(DISTINCT t.field) FROM dr_spectra s
               JOIN dr_targets t ON t.tag = s.tag AND t.target_id = s.target_id
               WHERE s.tag = p_tag AND s.program_slug = ANY (pp)));
END;
$function$;

COMMENT ON FUNCTION "public"."dr_refuse_published_record"(text) IS 'Raise when the DOI record of a data release is published: such a release is finished, not purged, and none of its archived files are collected. Internal: called by dr_purge_release, dr_purge_archive_plan and dr_archive_collect_begin.';

REVOKE ALL ON FUNCTION "public"."dr_refuse_published_record"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_refuse_published_record"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_refuse_published_record"(text) TO "service_role";

-- Releases whose row was written before this: the same value as
-- dr_release_counts_public now gives (a handful of rows).
UPDATE public.dr_releases r
   SET counts = r.counts || jsonb_build_object('fields', r.counts->'nirspec_fields')
 WHERE r.counts ? 'nirspec_fields' AND r.counts ? 'fields'
   AND EXISTS (SELECT 1 FROM public.dr_spectra s WHERE s.tag = r.tag);

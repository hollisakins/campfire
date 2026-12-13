SET lock_timeout = '5s';
SET statement_timeout = '60s';
SET local check_function_bodies = off;

CREATE OR REPLACE FUNCTION public.dr_page_has_placeholder (
  p_markdown text
)
  RETURNS boolean
  LANGUAGE sql
  IMMUTABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT COALESCE(p_markdown, '') ~ '(?n)^[ \t]*(?:[-*+>#_]+[ \t]*|[0-9]+[.)][ \t]*)*TODO(?![A-Za-z0-9])'
$function$;

REVOKE ALL ON FUNCTION "public"."dr_page_has_placeholder"(text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_page_set (
  p_tag      text,
  p_markdown text,
  p_assets   jsonb DEFAULT '[]'::jsonb
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
  v_asset jsonb;
  v_name text; v_key text; v_hash text; v_size bigint;
  v_prefix text;
  v_removed text[];
  n_assets int := 0;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.state = 'withdrawn' THEN
    RAISE EXCEPTION 'release % is withdrawn; its page is not edited', p_tag;
  END IF;
  IF r.state IN ('draft', 'freezing') THEN
    RAISE EXCEPTION 'release % is %; set its page once the freeze has landed', p_tag, r.state;
  END IF;
  IF p_markdown IS NULL OR p_markdown !~ '\S' THEN
    RAISE EXCEPTION 'the page markdown is empty';
  END IF;
  -- a page that went out is not put back to a draft (dr_publish refuses one)
  IF r.state IN ('published', 'retired') AND dr_page_has_placeholder(p_markdown) THEN
    RAISE EXCEPTION 'The page text still has a TODO line, and release % is %. Edit it and push it again.', p_tag, r.state;
  END IF;
  IF octet_length(p_markdown) > 1048576 THEN
    RAISE EXCEPTION 'the page markdown exceeds 1 MB';
  END IF;
  IF p_assets IS NULL OR jsonb_typeof(p_assets) <> 'array' THEN
    RAISE EXCEPTION 'p_assets must be a JSON array';
  END IF;
  IF jsonb_array_length(p_assets) > 50 THEN
    RAISE EXCEPTION 'at most 50 page assets (got %)', jsonb_array_length(p_assets);
  END IF;
  v_prefix := 'dr/' || p_tag || '/page/';

  -- validate every asset before touching the manifest
  FOR v_asset IN SELECT * FROM jsonb_array_elements(p_assets) LOOP
    IF jsonb_typeof(v_asset) <> 'object' THEN
      RAISE EXCEPTION 'every page asset must be an object {name, storage_key, content_hash, size_bytes}, got %', left(v_asset::text, 80);
    END IF;
    v_name := v_asset->>'name'; v_key := v_asset->>'storage_key'; v_hash := v_asset->>'content_hash';
    IF v_asset->'size_bytes' IS NULL OR jsonb_typeof(v_asset->'size_bytes') <> 'number' THEN
      RAISE EXCEPTION 'page asset % needs a numeric size_bytes', coalesce(v_name, '(null)');
    END IF;
    v_size := (v_asset->>'size_bytes')::bigint;
    IF v_name IS NULL OR v_name !~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$' THEN
      RAISE EXCEPTION 'bad page asset name %', coalesce(v_name, '(null)');
    END IF;
    IF v_name = 'README.md' THEN
      RAISE EXCEPTION 'README.md is the page markdown itself, never an asset';
    END IF;
    IF v_hash IS NULL OR v_hash !~ '^sha256:[0-9a-f]{64}$' THEN
      RAISE EXCEPTION 'page asset % needs a sha256 content hash', v_name;
    END IF;
    -- content-addressed: dr/<tag>/page/<first 16 hex of the sha256>/<name>, so
    -- a changed figure gets a new key and no key is ever overwritten or
    -- deleted-then-replaced (a published release's keys are never written)
    IF v_key IS DISTINCT FROM (v_prefix || left(substr(v_hash, 8), 16) || '/' || v_name) THEN
      RAISE EXCEPTION 'page asset % must live at %, not %', v_name,
        v_prefix || left(substr(v_hash, 8), 16) || '/' || v_name, coalesce(v_key, '(null)');
    END IF;
    IF v_size IS NULL OR v_size < 1 OR v_size > 26214400 THEN
      RAISE EXCEPTION 'page asset % must be between 1 byte and 25 MB (got %)', v_name, coalesce(v_size::text, 'null');
    END IF;
    IF coalesce(v_asset->>'backend', 'osn') <> 'osn' OR coalesce(v_asset->>'bucket', 'data') <> 'data' THEN
      RAISE EXCEPTION 'page asset % must live on osn/data', v_name;
    END IF;
  END LOOP;
  IF (SELECT count(DISTINCT x->>'name') FROM jsonb_array_elements(p_assets) x) <> jsonb_array_length(p_assets) THEN
    RAISE EXCEPTION 'duplicate page asset names';
  END IF;

  -- the keys this call retires: the deletion authority for the object store
  -- (the CLI deletes exactly these after the call succeeds, never a prefix
  -- listing, so concurrent pushes each remove only what their own call did)
  SELECT COALESCE(array_agg(m.storage_key ORDER BY m.storage_key), '{}'::text[]) INTO v_removed
  FROM dr_manifest m
  WHERE m.tag = p_tag AND m.component = 'page'
    AND m.storage_key <> ALL (ARRAY(SELECT x->>'storage_key' FROM jsonb_array_elements(p_assets) x));
  DELETE FROM dr_manifest WHERE tag = p_tag AND component = 'page';
  INSERT INTO dr_manifest (tag, storage_key, component, program_slug, field, product_type, spectrum_name,
                           backend, bucket, content_hash, science_hash, size_bytes, registry_id,
                           archive_key, byte_state, stamped_hash, byte_error, updated_at)
  SELECT p_tag, x->>'storage_key', 'page', NULL, NULL, 'dr_page_asset', NULL,
         'osn', 'data', x->>'content_hash', NULL, (x->>'size_bytes')::bigint, NULL,
         x->>'storage_key', 'copied', NULL, NULL, now()
  FROM jsonb_array_elements(p_assets) x;
  GET DIAGNOSTICS n_assets = ROW_COUNT;

  UPDATE dr_releases
     SET page_md = p_markdown, updated_at = now(),
         page_updated_at = CASE WHEN r.state IN ('published', 'retired') THEN now() ELSE page_updated_at END
   WHERE tag = p_tag;
  INSERT INTO deploy_events (actor, action, affected_count, metadata)
  VALUES (auth.uid(), 'page_dr', n_assets,
          jsonb_build_object('dr_tag', p_tag, 'markdown_bytes', octet_length(p_markdown), 'assets', n_assets,
                             'removed', coalesce(array_length(v_removed, 1), 0)));
  RETURN jsonb_build_object('tag', p_tag, 'state', r.state, 'markdown_bytes', octet_length(p_markdown), 'assets', n_assets,
                            'removed_keys', to_jsonb(v_removed));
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
    -- A release goes out with its page written: not empty, and no draft
    -- placeholder left. A withdrawn release published again (above) keeps
    -- the page it went out with.
    IF COALESCE(r.page_md, '') !~ '\S' THEN
      RAISE EXCEPTION 'Release % has no page text. Write it and run: campfire dr page push % <dir>', p_tag, p_tag;
    END IF;
    IF dr_page_has_placeholder(r.page_md) THEN
      RAISE EXCEPTION 'The page text of release % still has a TODO line. Edit it and run: campfire dr page push % <dir>', p_tag, p_tag;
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
         withdrawn_at = NULL, withdrawn_by = NULL,
         withdrawn_reason = NULL, withdrawn_affects = NULL, replaced_by = NULL,
         updated_at = now()
   WHERE tag = p_tag;
  -- known issues are dated errata now (dr_errata); the parameter stays for
  -- clients that still send it
  IF p_known_issues IS NOT NULL AND length(btrim(p_known_issues)) > 0 THEN
    INSERT INTO dr_errata (tag, body) VALUES (p_tag, btrim(p_known_issues));
  END IF;
  -- an index built before publication opens to the public roles now
  PERFORM dr_index_reader_grants(p_tag);
  INSERT INTO deploy_events (actor, action, affected_count, metadata)
  VALUES (auth.uid(), 'publish_dr', COALESCE((r.counts->>'spectra')::int, 0),
          jsonb_build_object('dr_tag', p_tag, 'doi', v_doi, 'state_before', r.state));
  RETURN (SELECT to_jsonb(x) - 'snapshot_xmin' FROM dr_releases x WHERE x.tag = p_tag);
END;
$function$;

COMMENT ON FUNCTION "public"."dr_page_has_placeholder"(text) IS 'Whether a release''s page text still has a placeholder line: one that begins with TODO (case-sensitive, no letter or digit after it) after optional list, quote, heading or emphasis markers. dr_publish refuses such a page; dr_page_set refuses it for a published or retired release.';

COMMENT ON FUNCTION "public"."dr_page_set"(text, text, jsonb) IS 'Set a data release''s page document (P6b-3): the markdown shown on /releases/<tag> and its figures as dr_manifest rows of component ''page''. Assets are content-addressed, dr/<tag>/page/<first 16 hex of the sha256>/<name>, already uploaded (never overwritten), so they enter as copied. Returns {tag, state, markdown_bytes, assets, removed_keys}: removed_keys are the previous page rows'' keys this call retired, the only keys the CLI may delete. Admin only. From the freeze onwards, also after publication (page_updated_at then records the edit, and a placeholder line, dr_page_has_placeholder, is refused); refused for a withdrawn release.';

COMMENT ON FUNCTION "public"."dr_publish"(text, text, text, boolean) IS 'Publish a data release: ready (re-derived) or withdrawn -> published (a withdrawal''s reason, affected text and replacement are cleared); a publish_dr deploy event. A ready release needs page text with no placeholder line (dr_page_has_placeholder) and passes the publish gate: its dr_deposits record exists, its recorded checks passed and are no older than its freeze and bundle, and with a DOI record (provider zenodo) the record is published, the bundle is the one deposited and the DOI is the record''s; a sandbox deposit publishes only as a rehearsal (p_rehearsal). published_at is the date the bundle carries. p_known_issues, when given, is recorded as an erratum (dr_errata). Admin or service_role.';

GRANT EXECUTE ON FUNCTION "public"."dr_page_has_placeholder"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_page_has_placeholder"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_page_has_placeholder"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_page_has_placeholder"(text) TO "service_role";

SET lock_timeout = '5s';
SET statement_timeout = '60s';
SET local check_function_bodies = off;

ALTER TABLE "public"."storage_objects"
  DROP CONSTRAINT "storage_objects_root_status_check";

DROP FUNCTION "public"."dr_bytes_pending"(text, text, integer, boolean, text);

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
  v_pub text[] := dr_public_programs(p_tag);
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
    IF v_new IN ('copied', 'stamped') AND (v_key IS NULL OR (v_key NOT LIKE 'archive/%' AND v_key NOT LIKE 'public/%')) THEN
      RAISE EXCEPTION 'a % member needs an archive key under archive/ or public/ (%)', v_new, e->>'storage_key';
    END IF;
    IF v_new = 'stamped' AND (v_hash IS NULL OR v_hash !~ '^sha256:[0-9a-f]{64}$') THEN
      RAISE EXCEPTION 'a stamped member needs the sha256 of the stamped bytes (%)', e->>'storage_key';
    END IF;
    -- the bytes as they download, where they differ from the frozen ones: the
    -- stored .gz of a mosaic (its frozen hash is of the uncompressed image),
    -- the size of a stamped copy
    IF e->>'delivered_hash' IS NOT NULL AND e->>'delivered_hash' !~ '^sha256:[0-9a-f]{64}$' THEN
      RAISE EXCEPTION 'malformed delivered hash for %', e->>'storage_key';
    END IF;
    IF v_new IN ('copied', 'stamped') AND e->>'storage_key' LIKE '%.gz' AND e->>'delivered_hash' IS NULL THEN
      RAISE EXCEPTION 'a compressed member needs the sha256 of its stored bytes (%)', e->>'storage_key';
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
    -- The pools. public/ is served signed out, so nothing reaches it that was
    -- not public at the freeze; and a public file's copy is there and nowhere
    -- else, or the release's file list would name an address nobody can read.
    IF v_new IN ('copied', 'stamped') THEN
      IF v_key LIKE 'public/%' AND dr_member_pool(m.program_slug, v_pub) <> 'public' THEN
        RAISE EXCEPTION '% is not public at the freeze of %: its copy cannot be under public/', m.storage_key, p_tag;
      END IF;
      IF v_key LIKE 'archive/%' AND dr_member_pool(m.program_slug, v_pub) = 'public' THEN
        RAISE EXCEPTION '% is public at the freeze of %: its copy belongs under public/ (got %)', m.storage_key, p_tag, v_key;
      END IF;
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
           delivered_hash = CASE WHEN v_new IN ('copied', 'stamped') THEN e->>'delivered_hash' END,
           delivered_size_bytes = CASE WHEN v_new IN ('copied', 'stamped') THEN (e->>'delivered_size_bytes')::bigint END,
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

CREATE OR REPLACE FUNCTION public.dr_bytes_pending (
  p_tag            text,
  p_after          text    DEFAULT NULL::text,
  p_limit          integer DEFAULT 500,
  p_include_failed boolean DEFAULT false,
  p_prefix         text    DEFAULT NULL::text
)
  RETURNS TABLE (
    storage_key          text,
    product_type         text,
    component            text,
    program_slug         text,
    field                text,
    spectrum_id          text,
    backend              text,
    bucket               text,
    content_hash         text,
    science_hash         text,
    size_bytes           bigint,
    byte_state           text,
    source_key           text,
    source_root          text,
    source_stored_size   bigint,
    reuse_archive_key    text,
    reuse_stamped_hash   text,
    reuse_size_bytes     bigint,
    reuse_candidates     jsonb,
    registry             jsonb,
    target_collected_at  timestamp with time zone,
    page_at              timestamp with time zone,
    known_delivered_hash text,
    pool                 text
  )
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  v_pub text[] := dr_public_programs(p_tag);
BEGIN
  PERFORM dr_require_admin();
  IF NOT EXISTS (SELECT 1 FROM dr_releases r WHERE r.tag = p_tag) THEN
    RAISE EXCEPTION 'no release %', p_tag;
  END IF;
  RETURN QUERY
  WITH page AS (
    SELECT m.*, dr_member_pool(m.program_slug, v_pub) AS pool FROM dr_manifest m
    WHERE m.tag = p_tag
      AND m.byte_state IN ('pending', 'failed')
      AND (m.byte_state = 'pending' OR p_include_failed)
      AND (p_after IS NULL OR m.storage_key > p_after)
      -- one observation / field first (the S gate): a key prefix
      AND (p_prefix IS NULL OR (m.storage_key >= p_prefix AND left(m.storage_key, length(p_prefix)) = p_prefix))
    ORDER BY m.storage_key
    LIMIT LEAST(GREATEST(COALESCE(p_limit, 500), 1), 2000)
  )
  SELECT pg.storage_key, pg.product_type, pg.component, pg.program_slug, pg.field,
         pg.spectrum_id, pg.backend, pg.bucket, pg.content_hash, pg.science_hash,
         pg.size_bytes, pg.byte_state,
         CASE WHEN live.id IS NOT NULL THEN live.storage_key ELSE ret.storage_key END,
         CASE WHEN live.id IS NOT NULL THEN 'live' WHEN ret.id IS NOT NULL THEN 'archive' END,
         -- the STORED size; a transport-compressed object (.gz key) without a
         -- recorded stored size is unknown (NULL), never its logical size
         -- (Codex on #601)
         CASE WHEN live.id IS NOT NULL THEN
                CASE WHEN pg.storage_key LIKE '%.gz' THEN live.stored_size_bytes
                     ELSE COALESCE(live.stored_size_bytes, live.size_bytes) END
              ELSE
                CASE WHEN pg.storage_key LIKE '%.gz' THEN ret.stored_size_bytes
                     ELSE COALESCE(ret.stored_size_bytes, ret.size_bytes) END END,
         reuse.cands->0->>'archive_key', reuse.cands->0->>'stamped_hash',
         (reuse.cands->0->>'size_bytes')::bigint, COALESCE(reuse.cands, '[]'::jsonb),
         jsonb_build_object(
           'content_type', COALESCE(live.content_type, ret.content_type, src.content_type),
           'stored_size_bytes', COALESCE(live.stored_size_bytes, ret.stored_size_bytes),
           'instrument', COALESCE(live.instrument, ret.instrument, src.instrument),
           'observation', COALESCE(live.observation, ret.observation, src.observation),
           'filter', COALESCE(live.filter, ret.filter, src.filter),
           'deployment_id', COALESCE(live.deployment_id, ret.deployment_id, src.deployment_id),
           'cfpipe_version', COALESCE(live.cfpipe_version, ret.cfpipe_version, src.cfpipe_version),
           'retained_key', ret.storage_key),
         -- the tombstone of the member's unstamped copy target, if a collection
         -- deleted that key in the last 7 days: the pass copies again instead of
         -- healing on an object that predates it (stamped targets carry the tag
         -- in their bytes, so only this tag's own purge could have deleted one)
         (SELECT c.collected_at FROM archive_collections c
           WHERE c.storage_key = pg.pool || '/' || substr(pg.content_hash, 8) || '/' || substr(pg.storage_key, 6)),
         -- when this page was handed out (server clock): an outcome built on
         -- it is refused by dr_bytes_mark if a collection deleted its key after
         now(),
         -- the sha256 of the copy target as it is stored, when another release
         -- already recorded it (an unchanged mosaic is then not read again)
         -- (a published release's: its object is referenced for good, so it is
         -- the object that hash was taken from)
         (SELECT d.delivered_hash FROM dr_manifest d
           JOIN dr_releases dr ON dr.tag = d.tag AND dr.state IN ('published', 'withdrawn')
           WHERE d.archive_key = pg.pool || '/' || substr(pg.content_hash, 8) || '/' || substr(pg.storage_key, 6)
             AND d.byte_state = 'copied' AND d.delivered_hash IS NOT NULL
           LIMIT 1),
         pg.pool
  FROM page pg
  -- the registry row the freeze captured (its metadata survives a redeploy)
  LEFT JOIN storage_objects src ON src.id = pg.registry_id
  -- the live object, while it still holds the frozen bytes
  LEFT JOIN LATERAL (
    SELECT so.* FROM storage_objects so
    WHERE so.backend = pg.backend AND so.bucket = pg.bucket AND so.storage_key = pg.storage_key
      AND so.root = 'live' AND so.status = 'active' AND so.content_hash = pg.content_hash
    LIMIT 1
  ) live ON true
  -- an unstamped archive copy of exactly the frozen bytes (retain-on-supersede,
  -- or an earlier release's server-side copy)
  LEFT JOIN LATERAL (
    SELECT so.* FROM storage_objects so
    WHERE so.root = 'archive' AND so.status = 'archived'
      AND so.content_hash = pg.content_hash AND so.archived_from_key = pg.storage_key
    -- the copy already in the member's pool first; a public member is copied
    -- there from a private copy, a private member may point at a public one
    ORDER BY (so.storage_key LIKE pg.pool || '/%') DESC, so.id
    LIMIT 1
  ) ret ON true
  -- stamped objects another release made from the same science (D-P4-2,
  -- D-P4-6): the first PUBLISHED release to archive a file owns its stamp,
  -- and every later pass reuses that object. Only a published (or withdrawn)
  -- release's stamp is offered, so an unpublished tag (a rehearsal, a failed
  -- attempt) can never reach a published file's CMPFRDR, and a purge of that
  -- tag collects its stamped copies without anything pointing at them. Every
  -- candidate, earliest archived first: the pass reuses the first whose
  -- object still exists, so a missing one falls through to the next (or to a
  -- fresh stamp).
  LEFT JOIN LATERAL (
    SELECT jsonb_agg(jsonb_build_object('archive_key', d.archive_key, 'stamped_hash', d.stamped_hash,
                                        'size_bytes', COALESCE(so.stored_size_bytes, so.size_bytes))
                     ORDER BY so.archived_at, d.tag) AS cands
    FROM dr_manifest d
    JOIN dr_releases dr ON dr.tag = d.tag AND dr.state IN ('published', 'withdrawn')
    JOIN storage_objects so ON so.root = 'archive' AND so.status = 'archived'
                           AND so.storage_key = d.archive_key
    WHERE pg.product_type IN ('nirspec_spec', 'nirspec_lines') AND pg.science_hash IS NOT NULL
      AND d.science_hash = pg.science_hash AND d.storage_key = pg.storage_key
      AND d.tag <> pg.tag AND d.byte_state = 'stamped'
  ) reuse ON true
  ORDER BY pg.storage_key;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_bytes_pending"(text, text, integer, boolean, text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_member_pool (
  p_program_slug    text,
  p_public_programs text[]
)
  RETURNS text
  LANGUAGE sql
  IMMUTABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT CASE WHEN p_program_slug IS NULL OR p_program_slug = ANY (p_public_programs) THEN 'public' ELSE 'archive' END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_member_pool"(text, text[]) FROM PUBLIC, "anon", "authenticated";

CREATE OR REPLACE FUNCTION public.identify_files (
  p_files               jsonb,
  p_program_slugs       text[],
  p_include_unpublished boolean DEFAULT false
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  f jsonb;
  v_sha text;
  v_sci text;
  v_hex text;
  v_out jsonb := '[]'::jsonb;
  v_live jsonb;
  v_rel jsonb;
  v_col jsonb;
BEGIN
  IF p_files IS NULL OR jsonb_typeof(p_files) <> 'array' THEN
    RAISE EXCEPTION 'p_files must be a JSON array' USING ERRCODE = '22023';
  END IF;
  IF jsonb_array_length(p_files) > 200 THEN
    RAISE EXCEPTION 'at most 200 files per call' USING ERRCODE = '22023';
  END IF;

  FOR f IN SELECT * FROM jsonb_array_elements(p_files) LOOP
    v_sha := NULLIF(f->>'sha256', '');
    v_sci := NULLIF(f->>'science_hash', '');
    IF v_sha IS NOT NULL AND v_sha !~ '^sha256:[0-9a-f]{64}$' THEN v_sha := NULL; END IF;
    IF v_sci IS NOT NULL AND v_sci !~ '^sha256:[0-9a-f]{64}$' THEN v_sci := NULL; END IF;
    v_hex := substr(v_sha, 8);

    -- live spectra in scope
    SELECT COALESCE(jsonb_agg(jsonb_build_object(
             'spectrum_id', s.spectrum_id, 'id', s.id, 'observation', s.observation,
             'program_slug', s.program_slug,
             -- the registry's (canonical) key of the final; fits_path is the legacy scheme
             'storage_key', COALESCE(so.storage_key, s.fits_path),
             'deploy_status', s.deploy_status,
             'file_hash', s.file_hash, 'science_hash', s.science_hash,
             'match', CASE WHEN v_sha IS NOT NULL AND s.file_hash = v_sha THEN 'file' ELSE 'science' END,
             'deployed_at', so.updated_at)
           ORDER BY s.spectrum_id), '[]'::jsonb)
      INTO v_live
      FROM spectra s
      LEFT JOIN LATERAL (SELECT so.storage_key, so.updated_at FROM storage_objects so
                          WHERE so.spectrum_id = s.spectrum_id AND so.product_type = 'nirspec_spec'
                            AND so.root = 'live' ORDER BY so.updated_at DESC LIMIT 1) so ON true
     WHERE ((v_sha IS NOT NULL AND s.file_hash = v_sha) OR (v_sci IS NOT NULL AND s.science_hash = v_sci))
       AND s.program_slug = ANY (p_program_slugs)
       AND (s.deploy_status = 'published' OR p_include_unpublished);

    -- live products that are not a spectrum's final (mosaics, sidecars, ...)
    -- by their registry hash, under the storage policy's API restatement
    -- (filter_accessible_storage_keys: the same scope the presign route
    -- applies); a final already listed through its spectrum is not repeated
    IF v_sha IS NOT NULL THEN
      SELECT v_live || COALESCE(jsonb_agg(jsonb_build_object(
               'storage_key', so.storage_key, 'product_type', so.product_type,
               'spectrum_id', so.spectrum_id, 'observation', so.observation, 'field', so.field,
               'file_hash', so.content_hash, 'science_hash', so.science_hash,
               'match', 'file', 'deployed_at', so.updated_at)
             ORDER BY so.storage_key), '[]'::jsonb)
        INTO v_live
        FROM storage_objects so
       WHERE so.root = 'live' AND so.status = 'active' AND so.content_hash = v_sha
         AND so.storage_key IN (SELECT fk.storage_key FROM filter_accessible_storage_keys(
               ARRAY(SELECT x.storage_key FROM storage_objects x
                      WHERE x.root = 'live' AND x.status = 'active' AND x.content_hash = v_sha),
               p_program_slugs, p_include_unpublished) fk)
         AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(v_live) l WHERE l->>'storage_key' = so.storage_key);
    END IF;

    -- release members in scope: through the frozen spectrum (program rows) or
    -- the manifest alone (field products, open to every account)
    WITH visible AS (
      SELECT r.tag, r.state, r.published_at
        FROM dr_releases r
       WHERE r.state IN ('published', 'retired')
          OR (p_include_unpublished AND r.state NOT IN ('draft', 'freezing', 'failed'))
    ),
    hits AS (
      SELECT v.tag, v.state, v.published_at,
             m.storage_key, m.program_slug, m.product_type, m.spectrum_id AS spectrum_name,
             m.archive_key, m.byte_state, m.stamped_hash, m.content_hash, m.science_hash,
             ds.id AS spectrum_db_id, ds.science_hash AS frozen_science_hash, ds.file_hash AS frozen_file_hash,
             CASE WHEN v_sha IS NOT NULL AND m.stamped_hash = v_sha THEN 'stamped'
                  WHEN v_sha IS NOT NULL AND (m.content_hash = v_sha OR ds.file_hash = v_sha) THEN 'file'
                  ELSE 'science' END AS match
        FROM visible v
        JOIN dr_manifest m ON m.tag = v.tag
        -- the frozen spectrum row describes the spectrum FILE only: its
        -- sidecars (JSON, zfit, line fit) share the spectrum_id but are other
        -- bytes, matched by their own manifest hashes (local Codex)
        LEFT JOIN dr_spectra ds ON ds.tag = m.tag AND ds.spectrum_id = m.spectrum_id
                                AND m.product_type = 'nirspec_spec'
       WHERE ((v_sha IS NOT NULL AND (m.stamped_hash = v_sha OR m.content_hash = v_sha OR ds.file_hash = v_sha))
              OR (v_sci IS NOT NULL AND (m.science_hash = v_sci OR ds.science_hash = v_sci)))
         AND (m.program_slug IS NULL OR m.program_slug = ANY (p_program_slugs))
    )
    SELECT COALESCE(jsonb_agg(jsonb_build_object(
             'tag', h.tag, 'state', h.state, 'published_at', h.published_at,
             'storage_key', h.storage_key, 'program_slug', h.program_slug,
             'product_type', h.product_type, 'spectrum_id', h.spectrum_name,
             'archive_key', h.archive_key, 'byte_state', h.byte_state,
             'stamped_hash', h.stamped_hash, 'content_hash', h.content_hash,
             'science_hash', COALESCE(h.frozen_science_hash, h.science_hash),
             'match', h.match,
             -- current: the live spectrum still carries the frozen science
             -- hash; when either side has none (rows that predate it), the
             -- whole-file hash decides, as dr_diff does (local Codex). Keyed
             -- on the frozen spectrum NAME, as dr_diff is: an observation
             -- removed and redeployed gets new numeric ids (remote Codex)
             'current', CASE WHEN h.spectrum_db_id IS NULL THEN NULL
                             ELSE EXISTS (SELECT 1 FROM spectra ls
                                           WHERE ls.spectrum_id = h.spectrum_name
                                             AND ls.deploy_status = 'published'
                                             AND COALESCE(ls.science_hash = h.frozen_science_hash,
                                                          ls.file_hash = h.frozen_file_hash)) END,
             'live_deployed_at', (SELECT so.updated_at FROM storage_objects so
                                   WHERE so.storage_key = h.storage_key AND so.root = 'live' LIMIT 1))
           ORDER BY h.tag, h.storage_key), '[]'::jsonb)
      INTO v_rel
      FROM hits h;

    -- tombstones of archived copies of these bytes
    SELECT COALESCE(jsonb_agg(jsonb_build_object('storage_key', c.storage_key, 'collected_at', c.collected_at)
                              ORDER BY c.collected_at DESC), '[]'::jsonb)
      INTO v_col
      FROM archive_collections c
     WHERE v_hex IS NOT NULL AND (c.storage_key LIKE 'archive/' || v_hex || '/%' OR c.storage_key LIKE 'public/' || v_hex || '/%');

    v_out := v_out || jsonb_build_array(jsonb_build_object(
      'sha256', v_sha, 'science_hash', v_sci,
      'live', v_live, 'releases', v_rel, 'collected', v_col));
  END LOOP;
  RETURN v_out;
END;
$function$;

ALTER TABLE "public"."storage_objects"
  ADD CONSTRAINT "storage_objects_root_status_check"
    CHECK
    ((((root = 'live'::text) AND (status <> ALL (ARRAY['archived'::text, 'collected'::text]))) OR ((root = 'archive'::text) AND (status = ANY (ARRAY['archived'::text,
    'collecting'::text, 'collected'::text])) AND ((storage_key ~~ 'archive/%'::text) OR (storage_key ~~ 'public/%'::text)))));

COMMENT ON FUNCTION "public"."dr_bytes_pending"(text, text, integer, boolean, text) IS 'One keyset page (by storage_key, at most 2000) of a data release''s members still to archive (P4c): pending, plus failed when asked, optionally under one key prefix; per member the source of its frozen bytes (the live key while it still holds them, else the retained archive copy, else NULL), a stamped archive object of the same science from another PUBLISHED (or withdrawn) release to reuse (D-P4-6), the registry metadata for the archive row, the tombstone of its copy target if a collection deleted that key lately (target_collected_at, P4e) and page_at, the server time the page was handed out, which the pass carries into its outcomes so dr_bytes_mark can refuse one whose key a collection deleted after. Admin or service_role.';

COMMENT ON FUNCTION "public"."dr_member_pool"(text, text[]) IS 'The archive pool (public / archive) of a release member, from its program and the programs public at the freeze. The byte pass writes there and dr_bytes_mark enforces it.';

GRANT EXECUTE ON FUNCTION "public"."dr_bytes_pending"(text, text, integer, boolean, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_bytes_pending"(text, text, integer, boolean, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_bytes_pending"(text, text, integer, boolean, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_bytes_pending"(text, text, integer, boolean, text) TO "service_role";

REVOKE ALL ON FUNCTION "public"."dr_member_pool"(text, text[]) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_member_pool"(text, text[]) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_member_pool"(text, text[]) TO "service_role";

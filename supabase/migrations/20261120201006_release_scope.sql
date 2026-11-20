SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- One scope per data release (NIRCam field releases, phase 2).
--  * dr_releases gains scope / field / version_label; dr_parse_components
--    refuses a mix of nirspec and nircam/<field> (or several fields);
--    dr_enqueue_freeze takes the version label and records the scope it
--    derives from the components.
--  * archive_register_retained carries field / filter, since the
--    copy-before-overwrite gate now covers a field release's files.
-- Generated from supabase/schemas/ by pg-delta; the backfill at the end is
-- hand-written (DML is not declarative).

SET local check_function_bodies = off;

DROP FUNCTION "public"."dr_enqueue_freeze"(text, jsonb, text, boolean);

ALTER TABLE "public"."dr_releases"
  ADD COLUMN "scope" text;

ALTER TABLE "public"."dr_releases"
  ADD COLUMN "field" text;

ALTER TABLE "public"."dr_releases"
  ADD COLUMN "version_label" text;

CREATE OR REPLACE FUNCTION public.archive_register_retained (
  p_row jsonb
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  v_key text := p_row->>'storage_key';
  v_status text;
  n int;
BEGIN
  PERFORM dr_require_admin();
  IF v_key IS NULL OR v_key NOT LIKE 'archive/%' THEN
    RAISE EXCEPTION 'archive_register_retained: storage_key must be an archive key (got %)', v_key;
  END IF;
  IF (p_row->>'content_hash') IS NULL OR (p_row->>'archived_from_key') IS NULL OR (p_row->>'product_type') IS NULL
     OR (p_row->>'size_bytes') IS NULL THEN
    RAISE EXCEPTION 'archive_register_retained: content_hash, archived_from_key, product_type and size_bytes are required';
  END IF;
  -- the existing row, if any, is locked first: a collection finishing under
  -- us (its row delete) is waited for, and then seen as absent, never as a
  -- row that was there a moment ago
  SELECT so.status INTO v_status FROM storage_objects so
   WHERE so.backend = COALESCE(p_row->>'backend', 'osn') AND so.bucket = COALESCE(p_row->>'bucket', 'data')
     AND so.storage_key = v_key
   FOR UPDATE;
  IF FOUND THEN
    IF v_status IS DISTINCT FROM 'archived' THEN
      RAISE EXCEPTION 'archive object % is being collected (status %); retry once the collection has finished', v_key, v_status;
    END IF;
    RETURN jsonb_build_object('inserted', false);
  END IF;
  -- field / filter: a NIRCam field release's files (mosaics and field products)
  -- are retained too, and carry them like the archive pass's rows do
  INSERT INTO storage_objects (backend, bucket, storage_key, root, status, content_hash, size_bytes, stored_size_bytes,
                               content_type, product_type, instrument, observation, field, filter, spectrum_id, program_slug,
                               deployment_id, cfpipe_version, archived_from_key, archived_at, archived_by_deployment,
                               uploaded_by, updated_at)
  VALUES (COALESCE(p_row->>'backend', 'osn'), COALESCE(p_row->>'bucket', 'data'), v_key, 'archive', 'archived',
          p_row->>'content_hash', (p_row->>'size_bytes')::bigint, (p_row->>'stored_size_bytes')::bigint,
          COALESCE(p_row->>'content_type', 'application/octet-stream'), p_row->>'product_type',
          p_row->>'instrument',
          (SELECT o.name FROM observations o WHERE o.name = p_row->>'observation'),
          p_row->>'field', p_row->>'filter',
          p_row->>'spectrum_id', p_row->>'program_slug',
          (SELECT d.id FROM deployments d WHERE d.id = (p_row->>'deployment_id')::integer),
          p_row->>'cfpipe_version', p_row->>'archived_from_key', now(), NULL, auth.uid(), now())
  ON CONFLICT (backend, bucket, storage_key) DO NOTHING;
  GET DIAGNOSTICS n = ROW_COUNT;
  IF n = 0 THEN
    -- inserted under us between the lock probe and the insert (another gate
    -- for the same bytes): the same content, fine
    RETURN jsonb_build_object('inserted', false);
  END IF;
  RETURN jsonb_build_object('inserted', true);
END;
$function$;

CREATE OR REPLACE FUNCTION public.dr_enqueue_freeze (
  p_tag           text,
  p_components    jsonb,
  p_notes         text    DEFAULT NULL::text,
  p_inline        boolean DEFAULT false,
  p_version_label text    DEFAULT NULL::text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '900s'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
  comp record;
  v_job text := 'dr-freeze-' || p_tag;
  v_mode text;
  v_scope text;
  v_field text;
BEGIN
  PERFORM dr_require_admin();

  IF p_tag IS NULL OR p_tag !~ '^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$' THEN
    RAISE EXCEPTION 'invalid tag % (letters, digits, ., _ and -; 2-64 characters)', p_tag;
  END IF;
  IF p_version_label IS NOT NULL AND p_version_label !~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$' THEN
    RAISE EXCEPTION 'invalid version label % (letters, digits, ., _ and -; 1-32 characters)', p_version_label;
  END IF;
  SELECT * INTO comp FROM dr_parse_components(p_components);
  -- The scope follows from the components (dr_parse_components allows one).
  v_scope := CASE WHEN comp.nirspec THEN 'nirspec' ELSE 'nircam' END;
  v_field := CASE WHEN comp.nirspec THEN NULL ELSE comp.fields[1] END;

  -- A deploy in flight would make the frozen rows depend on when the
  -- statement started relative to its upserts; readiness refuses to begin.
  IF EXISTS (SELECT 1 FROM deploy_scope_state d
              WHERE d.in_progress_since IS NOT NULL
                AND COALESCE(d.heartbeat_at, d.in_progress_since) >= now() - deploy_lease_ttl()) THEN
    RAISE EXCEPTION 'a deploy is in progress (live deploy lease); wait for it to finish or release it (campfire dr status lists leases)';
  END IF;
  -- One freeze at a time: two jobs would contend for the freeze lock and the
  -- loser would fail and retry on every pg_cron tick until the first is done.
  -- Enqueues are serialized (a lock of their own, held to commit), so two
  -- concurrent requests cannot both pass this check (Codex on #599).
  PERFORM pg_advisory_xact_lock(hashtext('campfire.dr_enqueue_freeze'));
  IF EXISTS (SELECT 1 FROM dr_releases o WHERE o.tag <> p_tag AND o.state = 'freezing'
              AND o.freeze_started_at > now() - interval '1 hour') THEN
    RAISE EXCEPTION 'another release is freezing (%); wait for it (campfire dr status)',
      (SELECT string_agg(o.tag, ', ') FROM dr_releases o WHERE o.tag <> p_tag AND o.state = 'freezing'
        AND o.freeze_started_at > now() - interval '1 hour');
  END IF;

  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF FOUND THEN
    IF r.state IN ('published', 'withdrawn') THEN
      RAISE EXCEPTION 'release % is %; a DR is immutable once published (make a new tag)', p_tag, r.state;
    ELSIF r.state = 'freezing' AND r.freeze_started_at > now() - interval '1 hour' THEN
      RAISE EXCEPTION 'release % is already freezing (started %)', p_tag, r.freeze_started_at;
    ELSIF r.state = 'purging' THEN
      RAISE EXCEPTION 'release % is being purged; finish it first (campfire dr purge %)', p_tag, p_tag;
    ELSIF r.state IN ('exporting', 'exported', 'copying', 'ready') THEN
      RAISE EXCEPTION 'release % already has exports or archive bytes (state %); purge it first (campfire dr purge %)', p_tag, r.state, p_tag;
    END IF;
    UPDATE dr_releases
       SET state = 'freezing', components = p_components, notes = COALESCE(p_notes, notes),
           scope = v_scope, field = v_field,
           version_label = COALESCE(p_version_label, version_label),
           created_by = COALESCE(created_by, auth.uid()), freeze_requested_by = auth.uid(),
           freeze_started_at = now(), frozen_at = NULL, frozen_by = NULL,
           freeze_duration_ms = NULL, snapshot_xmin = NULL, counts = '{}'::jsonb,
           error = NULL, updated_at = now()
     WHERE tag = p_tag;
  ELSE
    INSERT INTO dr_releases (tag, state, components, notes, scope, field, version_label,
                             created_by, freeze_requested_by, freeze_started_at)
    VALUES (p_tag, 'freezing', p_components, p_notes, v_scope, v_field, p_version_label,
            auth.uid(), auth.uid(), now());
  END IF;

  IF NOT p_inline AND EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_cron') THEN
    -- One-shot via pg_cron's `[1-59] seconds` interval syntax (pg_cron >= 1.5;
    -- production runs 1.6): the job starts within 5 s of this commit, with no
    -- calendar-minute boundary to miss, and dr_freeze_job unschedules it as
    -- its first action (pg_cron never overlaps runs of one job, so a slow
    -- freeze cannot be started twice).
    PERFORM dr_cron_unschedule(p_tag);
    EXECUTE 'SELECT cron.schedule($1, $2, $3)'
      USING v_job, '5 seconds', format('SELECT public.dr_freeze_job(%L)', p_tag);
    v_mode := 'cron';
  ELSE
    PERFORM dr_freeze_job(p_tag);
    v_mode := 'inline';
  END IF;

  SELECT * INTO r FROM dr_releases WHERE tag = p_tag;
  RETURN jsonb_build_object('tag', r.tag, 'state', r.state, 'mode', v_mode,
                            'scope', r.scope, 'field', r.field, 'version_label', r.version_label,
                            'components', r.components, 'counts', r.counts, 'error', r.error,
                            'freeze_started_at', r.freeze_started_at, 'frozen_at', r.frozen_at,
                            'freeze_duration_ms', r.freeze_duration_ms);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_enqueue_freeze"(text, jsonb, text, boolean, text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_parse_components (
  p_components jsonb,
  OUT          nirspec boolean,
  OUT          fields text[],
  OUT          photometry text[]
)
  RETURNS record
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public'
  AS $function$
DECLARE
  c text;
  v_field text;
  v_catalog text;
BEGIN
  nirspec := false; fields := '{}'; photometry := '{}';
  IF p_components IS NULL OR jsonb_typeof(p_components) <> 'array' OR jsonb_array_length(p_components) = 0 THEN
    RAISE EXCEPTION 'components must be a non-empty JSON array of "nirspec", "nircam/<field>", "photometry/<field>/<catalog_name>"';
  END IF;
  FOR c IN SELECT jsonb_array_elements_text(p_components) LOOP
    IF c = 'nirspec' THEN
      nirspec := true;
    ELSIF c LIKE 'nircam/%' THEN
      v_field := substr(c, 8);
      IF NOT EXISTS (SELECT 1 FROM nircam_images ni WHERE ni.field = v_field AND ni.deploy_status = 'published') THEN
        RAISE EXCEPTION 'component %: no published NIRCam images for field %', c, v_field;
      END IF;
      fields := array_append(fields, v_field);
    ELSIF c LIKE 'photometry/%/%' THEN
      v_field := split_part(substr(c, 12), '/', 1);
      v_catalog := substr(substr(c, 12), length(v_field) + 2);
      IF NOT EXISTS (SELECT 1 FROM catalog_matches op WHERE op.field = v_field AND op.catalog_name = v_catalog) THEN
        RAISE EXCEPTION 'component %: no photometry rows for field % catalog %', c, v_field, v_catalog;
      END IF;
      photometry := array_append(photometry, v_field || '/' || v_catalog);
    ELSE
      RAISE EXCEPTION 'unknown component %', c;
    END IF;
  END LOOP;
  SELECT array_agg(DISTINCT f ORDER BY f) INTO fields FROM unnest(fields) f;
  SELECT array_agg(DISTINCT f ORDER BY f) INTO photometry FROM unnest(photometry) f;
  fields := COALESCE(fields, '{}'); photometry := COALESCE(photometry, '{}');
  -- Photometry rows hang off the frozen objects (their access scope is the
  -- object's programs), so a photometry component needs the catalog.
  IF cardinality(photometry) > 0 AND NOT nirspec THEN
    RAISE EXCEPTION 'photometry components need the nirspec component (the rows are scoped by the frozen objects)';
  END IF;
  IF nirspec AND cardinality(fields) > 0 THEN
    RAISE EXCEPTION 'a release has one scope: nirspec (with its photometry) or one nircam/<field>, not both (got nirspec and %)', array_to_string(fields, ', ');
  END IF;
  IF NOT nirspec AND cardinality(fields) <> 1 THEN
    RAISE EXCEPTION 'a NIRCam release covers exactly one field (got %)', array_to_string(fields, ', ');
  END IF;
END;
$function$;

ALTER TABLE "public"."dr_releases"
  ADD CONSTRAINT "dr_releases_scope_check" CHECK (((scope IS NULL) OR ((scope = 'nirspec'::text) AND (field IS NULL)) OR ((scope = 'nircam'::text) AND (field IS NOT NULL))));

CREATE INDEX idx_dr_releases_field_published ON public.dr_releases USING btree (field, published_at)
  WHERE (field IS NOT NULL);

CREATE UNIQUE INDEX idx_dr_releases_scope_version ON public.dr_releases USING btree (scope, COALESCE(field, ''::text), version_label)
  WHERE (version_label IS NOT NULL);

COMMENT ON FUNCTION "public"."dr_enqueue_freeze"(text, jsonb, text, boolean, text) IS 'Start a data-release freeze (P4a; `campfire dr freeze`). Admin or service_role. Validates the tag and components (one scope per release: nirspec with its photometry, or one nircam/<field>), refuses while a deploy lease is live or the tag is published, writes the dr_releases row in state freezing with its scope, field and the optional version label, and schedules a one-shot pg_cron job for dr_freeze_job (D-P4-1); runs it inline where pg_cron is absent or when p_inline. Returns the row summary.';

COMMENT ON TABLE "public"."dr_releases" IS 'Data releases (P4a): one row per tag with the freeze/export/byte-pass state machine, provenance (who, when, snapshot xmin, counts) and the publication fields. A release has one scope: the NIRSpec catalog (scope nirspec) or one NIRCam field (scope nircam, field); version_label is the version shown to users. Readable by authenticated non-link accounts once published, by admins always; written only through the dr_* RPCs.';

GRANT EXECUTE ON FUNCTION "public"."dr_enqueue_freeze"(text, jsonb, text, boolean, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_enqueue_freeze"(text, jsonb, text, boolean, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_enqueue_freeze"(text, jsonb, text, boolean, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_enqueue_freeze"(text, jsonb, text, boolean, text) TO "service_role";

-- Rows that predate the rule (dr_releases holds a handful of rows): derive the
-- scope from the components. A release that mixed scopes keeps scope
-- 'nirspec'; one with several fields and no catalog stays NULL.
UPDATE public.dr_releases
   SET scope = 'nirspec'
 WHERE scope IS NULL AND components ? 'nirspec';

UPDATE public.dr_releases
   SET scope = 'nircam', field = substr(components ->> 0, 8)
 WHERE scope IS NULL
   AND jsonb_array_length(components) = 1
   AND components ->> 0 LIKE 'nircam/%';

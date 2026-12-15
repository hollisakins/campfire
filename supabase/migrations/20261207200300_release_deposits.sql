SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- Publishing a data release as a sequence that can stop and resume, tied to
-- one DOI.
--  * dr_deposits (new, admin-only): one record per release of how it is
--    published: its DOI record (provider zenodo; sandbox marks a rehearsal)
--    or the recorded choice to publish without one (provider none), the
--    bundle that was deposited, the results of the publish checks and when
--    each step finished. dr_deposit_series (new, admin-only): the version
--    series of each collection on the provider, and the umbrella record.
--  * dr_deposit_begin / dr_deposit_set / dr_publish_checks_set /
--    dr_deposit_discard / dr_deposit_series_set record the steps; an identity
--    (the draft, the DOI) is written once.
--  * dr_publish gains the publish gate and p_rehearsal: a ready release is
--    published only with a record whose checks passed for its current bundle
--    and, with a DOI record, once that record is published. Its
--    published_at is the date the deposited bundle carries. The old
--    three-argument function is dropped (same named arguments, so existing
--    callers resolve to the new one). A release that is already published
--    is not affected: the gate applies to publishing.
--  * dr_doi_set sets or corrects the DOI of a release that is out.
--  * dr_releases gains concept_doi and doi_rehearsal (public.releases shows
--    them); dr_set_authors keeps an author's orcid and affiliation;
--    dr_purge_release refuses a release whose DOI record is published.
-- Generated from supabase/schemas/ by pg-delta.

SET local check_function_bodies = off;

DROP VIEW "public"."releases";

DROP FUNCTION "public"."dr_publish"(text, text, text);

CREATE TABLE "public"."dr_deposit_series" (
  "collection"       text                     NOT NULL,
  "sandbox"          boolean                  NOT NULL DEFAULT false,
  "provider"         text                     NOT NULL DEFAULT 'zenodo'::text,
  "concept_doi"      text,
  "concept_recid"    text,
  "latest_record_id" text,
  "latest_doi"       text,
  "latest_tag"       text,
  "updated_at"       timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT "dr_deposit_series_collection_check" CHECK ((collection ~ '^(umbrella|spectroscopy|imaging/[A-Za-z0-9][A-Za-z0-9._-]*)$'::text)),
  CONSTRAINT "dr_deposit_series_pkey" PRIMARY KEY (collection, sandbox)
);

ALTER TABLE "public"."dr_deposit_series"
  ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE "public"."dr_deposit_series" FROM "anon";

CREATE TABLE "public"."dr_deposits" (
  "tag"                  text                     NOT NULL,
  "provider"             text                     NOT NULL,
  "sandbox"              boolean                  NOT NULL DEFAULT false,
  "collection"           text                     NOT NULL,
  "deposition_id"        text,
  "record_url"           text,
  "doi"                  text,
  "concept_doi"          text,
  "concept_recid"        text,
  "bundle_sha256"        text,
  "files_sha256"         text,
  "planned_published_at" timestamp with time zone NOT NULL,
  "checks"               jsonb,
  "checks_passed"        boolean,
  "checks_bundle_sha256" text,
  "checked_at"           timestamp with time zone,
  "reserved_at"          timestamp with time zone,
  "built_at"             timestamp with time zone,
  "deposited_at"         timestamp with time zone,
  "record_published_at"  timestamp with time zone,
  "activated_at"         timestamp with time zone,
  "created_by"           uuid,
  "created_at"           timestamp with time zone NOT NULL DEFAULT now(),
  "updated_at"           timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT "dr_deposits_pkey" PRIMARY KEY (TAG),
  CONSTRAINT "dr_deposits_provider_check" CHECK ((provider = ANY (ARRAY['zenodo'::text, 'none'::text])))
);

ALTER TABLE "public"."dr_deposits"
  ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE "public"."dr_deposits" FROM "anon";

ALTER TABLE "public"."dr_releases"
  ADD COLUMN "concept_doi" text;

ALTER TABLE "public"."dr_releases"
  ADD COLUMN "doi_rehearsal" boolean NOT NULL DEFAULT false;

CREATE OR REPLACE FUNCTION public.dr_bundle_set (
  p_tag    text,
  p_bundle jsonb
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
  v_key text := p_bundle->>'storage_key';
  v_hash text := p_bundle->>'sha256';
  v_tables jsonb := COALESCE(p_bundle->'tables', '{}'::jsonb);
  v_old text;
  v_old_tables jsonb;
  t record;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.state IN ('draft', 'freezing', 'withdrawn') THEN
    RAISE EXCEPTION 'release % is %; its bundle is not set', p_tag, r.state;
  END IF;
  -- The bundle a DOI record holds is the one the release serves: once it is
  -- deposited it is not replaced (a page edited later shows on the site; the
  -- deposited bundle keeps the page of its day).
  IF EXISTS (SELECT 1 FROM dr_deposits d
              WHERE d.tag = p_tag AND d.provider = 'zenodo' AND d.deposited_at IS NOT NULL
                AND d.bundle_sha256 IS DISTINCT FROM v_hash) THEN
    RAISE EXCEPTION 'the bundle of % is deposited with its DOI record (%); it is not replaced', p_tag,
      (SELECT d.bundle_sha256 FROM dr_deposits d WHERE d.tag = p_tag);
  END IF;
  IF jsonb_typeof(v_tables) <> 'object' THEN
    RAISE EXCEPTION 'the bundle''s tables must be an object {<table>: {storage_key, ...}}';
  END IF;
  FOR t IN SELECT key, value FROM jsonb_each(v_tables) LOOP
    IF t.value->>'storage_key' IS NULL
       OR t.value->>'storage_key' !~ ('^dr/' || p_tag || '/bundle/[0-9a-f]{16}/[A-Za-z0-9][A-Za-z0-9._-]{0,127}$') THEN
      RAISE EXCEPTION 'table % of the bundle must live at dr/%/bundle/<16 hex>/<name>', t.key, p_tag;
    END IF;
  END LOOP;
  IF p_bundle IS NULL OR jsonb_typeof(p_bundle) <> 'object' THEN
    RAISE EXCEPTION 'p_bundle must be an object {storage_key, sha256, size_bytes}';
  END IF;
  IF v_hash IS NULL OR v_hash !~ '^sha256:[0-9a-f]{64}$' THEN
    RAISE EXCEPTION 'the bundle needs a sha256 content hash';
  END IF;
  IF v_key IS NULL OR v_key !~ ('^dr/' || p_tag || '/bundle/' || left(substr(v_hash, 8), 16) || '/[A-Za-z0-9][A-Za-z0-9._-]{0,127}$') THEN
    RAISE EXCEPTION 'the bundle must live at dr/%/bundle/<first 16 hex of its sha256>/<name>, not %', p_tag, coalesce(v_key, '(null)');
  END IF;
  IF jsonb_typeof(p_bundle->'size_bytes') IS DISTINCT FROM 'number' OR (p_bundle->>'size_bytes')::bigint < 1 THEN
    RAISE EXCEPTION 'the bundle needs a positive size_bytes';
  END IF;
  v_old := r.bundle->>'storage_key';
  SELECT COALESCE(jsonb_agg(o.value->>'storage_key'), '[]'::jsonb) INTO v_old_tables
    FROM jsonb_each(COALESCE(r.bundle->'tables', '{}'::jsonb)) o
   WHERE o.value->>'storage_key' NOT IN (SELECT n.value->>'storage_key' FROM jsonb_each(v_tables) n);
  UPDATE dr_releases
     SET bundle = jsonb_build_object('storage_key', v_key, 'sha256', v_hash,
                                     'size_bytes', (p_bundle->>'size_bytes')::bigint, 'built_at', now(),
                                     'tables', v_tables),
         updated_at = now()
   WHERE tag = p_tag;
  RETURN jsonb_build_object('tag', p_tag, 'storage_key', v_key,
                            'removed_key', CASE WHEN v_old IS DISTINCT FROM v_key THEN v_old END,
                            'removed_tables', v_old_tables);
END;
$function$;

CREATE OR REPLACE FUNCTION public.dr_deposit_begin (
  p_tag                  text,
  p_provider             text,
  p_sandbox              boolean                  DEFAULT false,
  p_planned_published_at timestamp with time zone DEFAULT NULL::timestamp WITH time zone
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
  d dr_deposits%ROWTYPE;
  v_collection text;
  v_sandbox boolean := COALESCE(p_sandbox, false) AND p_provider = 'zenodo';
BEGIN
  PERFORM dr_require_admin();
  IF p_provider IS NULL OR p_provider NOT IN ('zenodo', 'none') THEN
    RAISE EXCEPTION 'p_provider is zenodo or none';
  END IF;
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.state NOT IN ('frozen', 'exporting', 'exported', 'copying', 'ready') THEN
    RAISE EXCEPTION 'release % is %; its publication starts once it is frozen and before it is published', p_tag, r.state;
  END IF;
  v_collection := CASE r.scope WHEN 'nirspec' THEN 'spectroscopy' WHEN 'imaging' THEN 'imaging/' || r.field END;
  IF v_collection IS NULL THEN
    RAISE EXCEPTION 'release % has no scope (it predates the one-scope rule) and belongs to no collection', p_tag;
  END IF;
  -- One release of a collection is deposited at a time: the next version is
  -- made from the series' latest PUBLISHED record, so a release that started
  -- while another's record is still a draft would begin a second series.
  IF p_provider = 'zenodo' AND EXISTS (
       SELECT 1 FROM dr_deposits o
        WHERE o.tag <> p_tag AND o.collection = v_collection AND o.sandbox = v_sandbox AND o.provider = 'zenodo'
          AND o.deposition_id IS NOT NULL AND o.record_published_at IS NULL)
     AND NOT EXISTS (SELECT 1 FROM dr_deposits m WHERE m.tag = p_tag AND m.deposition_id IS NOT NULL) THEN
    RAISE EXCEPTION 'the % series is in the middle of the publication of %; finish it (`campfire dr publish`) or discard its record first',
      v_collection,
      (SELECT string_agg(o.tag, ', ') FROM dr_deposits o
        WHERE o.tag <> p_tag AND o.collection = v_collection AND o.sandbox = v_sandbox AND o.provider = 'zenodo'
          AND o.deposition_id IS NOT NULL AND o.record_published_at IS NULL);
  END IF;
  SELECT * INTO d FROM dr_deposits WHERE tag = p_tag FOR UPDATE;
  IF FOUND THEN
    IF d.provider <> p_provider OR d.sandbox <> v_sandbox THEN
      IF d.deposition_id IS NOT NULL OR d.doi IS NOT NULL THEN
        RAISE EXCEPTION 'release % already has a % deposit (%); a release keeps one DOI. `campfire dr deposit discard %` drops an unpublished one first',
          p_tag, CASE WHEN d.sandbox THEN 'sandbox' ELSE d.provider END, COALESCE(d.doi, d.deposition_id), p_tag;
      END IF;
      UPDATE dr_deposits SET provider = p_provider, sandbox = v_sandbox, updated_at = now() WHERE tag = p_tag
      RETURNING * INTO d;
    END IF;
  ELSE
    INSERT INTO dr_deposits (tag, provider, sandbox, collection, planned_published_at, created_by)
    VALUES (p_tag, p_provider, v_sandbox, v_collection,
            date_trunc('second', COALESCE(p_planned_published_at, now())), auth.uid())
    RETURNING * INTO d;
  END IF;
  RETURN to_jsonb(d) || jsonb_build_object(
    'series', (SELECT to_jsonb(x) FROM dr_deposit_series x WHERE x.collection = d.collection AND x.sandbox = d.sandbox),
    'umbrella', (SELECT to_jsonb(x) FROM dr_deposit_series x WHERE x.collection = 'umbrella' AND x.sandbox = d.sandbox));
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_deposit_begin"(text, text, boolean, timestamp WITH time zone) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_deposit_discard (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  d dr_deposits%ROWTYPE;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO d FROM dr_deposits WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RETURN jsonb_build_object('tag', p_tag, 'discarded', false); END IF;
  IF d.record_published_at IS NOT NULL OR d.activated_at IS NOT NULL THEN
    RAISE EXCEPTION 'the DOI record of % is published (%); a published record is never discarded', p_tag, COALESCE(d.doi, '');
  END IF;
  DELETE FROM dr_deposits WHERE tag = p_tag;
  UPDATE dr_releases SET doi = NULL, doi_rehearsal = false, concept_doi = NULL, updated_at = now()
   WHERE tag = p_tag AND d.doi IS NOT NULL AND doi = d.doi AND state NOT IN ('published', 'retired', 'withdrawn');
  RETURN jsonb_build_object('tag', p_tag, 'discarded', true, 'deposition_id', d.deposition_id, 'doi', d.doi,
                            'sandbox', d.sandbox, 'provider', d.provider);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_deposit_discard"(text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_deposit_series_set (
  p_collection text,
  p_sandbox    boolean,
  p_patch      jsonb
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  x dr_deposit_series%ROWTYPE;
  v_doi text := NULLIF(btrim(p_patch->>'latest_doi'), '');
BEGIN
  PERFORM dr_require_admin();
  IF p_patch IS NULL OR jsonb_typeof(p_patch) <> 'object' THEN
    RAISE EXCEPTION 'p_patch must be an object';
  END IF;
  IF v_doi IS NOT NULL AND COALESCE(p_sandbox, false) <> (v_doi LIKE '10.5072/%') THEN
    RAISE EXCEPTION '% does not belong to the % site (a sandbox DOI has the prefix 10.5072)', v_doi,
      CASE WHEN p_sandbox THEN 'sandbox' ELSE 'real' END;
  END IF;
  SELECT * INTO x FROM dr_deposit_series WHERE collection = p_collection AND sandbox = COALESCE(p_sandbox, false) FOR UPDATE;
  IF FOUND AND x.concept_recid IS NOT NULL AND NULLIF(btrim(p_patch->>'concept_recid'), '') IS NOT NULL
     AND x.concept_recid <> btrim(p_patch->>'concept_recid') THEN
    RAISE EXCEPTION 'the series % already exists (concept record %); a collection has one series', p_collection, x.concept_recid;
  END IF;
  INSERT INTO dr_deposit_series (collection, sandbox, concept_doi, concept_recid, latest_record_id, latest_doi, latest_tag)
  VALUES (p_collection, COALESCE(p_sandbox, false), NULLIF(btrim(p_patch->>'concept_doi'), ''),
          NULLIF(btrim(p_patch->>'concept_recid'), ''), NULLIF(btrim(p_patch->>'latest_record_id'), ''), v_doi,
          NULLIF(btrim(p_patch->>'latest_tag'), ''))
  ON CONFLICT (collection, sandbox) DO UPDATE
    SET concept_doi = COALESCE(EXCLUDED.concept_doi, dr_deposit_series.concept_doi),
        concept_recid = COALESCE(EXCLUDED.concept_recid, dr_deposit_series.concept_recid),
        latest_record_id = COALESCE(EXCLUDED.latest_record_id, dr_deposit_series.latest_record_id),
        latest_doi = COALESCE(EXCLUDED.latest_doi, dr_deposit_series.latest_doi),
        latest_tag = COALESCE(EXCLUDED.latest_tag, dr_deposit_series.latest_tag),
        updated_at = now()
  RETURNING * INTO x;
  RETURN to_jsonb(x);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_deposit_series_set"(text, boolean, jsonb) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_deposit_set (
  p_tag   text,
  p_patch jsonb
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
  d dr_deposits%ROWTYPE;
  k text;
  v_new text;
  v_old text;
  v_step text := p_patch->>'step';
BEGIN
  PERFORM dr_require_admin();
  IF p_patch IS NULL OR jsonb_typeof(p_patch) <> 'object' THEN
    RAISE EXCEPTION 'p_patch must be an object';
  END IF;
  IF EXISTS (SELECT 1 FROM jsonb_object_keys(p_patch) x(key)
             WHERE x.key NOT IN ('deposition_id', 'doi', 'concept_recid', 'concept_doi', 'record_url',
                                 'bundle_sha256', 'files_sha256', 'planned_published_at', 'step')) THEN
    RAISE EXCEPTION 'unknown key in p_patch';
  END IF;
  IF v_step IS NOT NULL AND v_step NOT IN ('reserved', 'built', 'deposited', 'record_published') THEN
    RAISE EXCEPTION 'unknown step %', v_step;
  END IF;
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  SELECT * INTO d FROM dr_deposits WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'release % has no publish record (dr_deposit_begin)', p_tag; END IF;
  IF d.activated_at IS NOT NULL THEN
    RAISE EXCEPTION 'release % is published; its publish record is closed', p_tag;
  END IF;

  -- identities: written once
  FOREACH k IN ARRAY ARRAY['deposition_id', 'doi', 'concept_recid', 'concept_doi', 'record_url'] LOOP
    v_new := NULLIF(btrim(p_patch->>k), '');
    CONTINUE WHEN v_new IS NULL;
    v_old := to_jsonb(d)->>k;
    IF v_old IS NOT NULL AND v_old <> v_new THEN
      RAISE EXCEPTION 'release % already has % % (not %); a release keeps one DOI record', p_tag, k, v_old, v_new;
    END IF;
  END LOOP;
  -- provider none: no record of ours; a DOI minted elsewhere may be named
  IF d.provider = 'none' AND (p_patch ?| ARRAY['deposition_id', 'concept_recid', 'record_url']
                              OR v_step IN ('reserved', 'deposited', 'record_published')) THEN
    RAISE EXCEPTION 'release % is published without a DOI record of its own (provider none)', p_tag;
  END IF;
  v_new := NULLIF(btrim(p_patch->>'doi'), '');
  IF v_new IS NOT NULL THEN
    IF v_new !~ '^10\.[0-9]{4,9}/\S+$' THEN
      RAISE EXCEPTION 'not a DOI: % (expected 10.<registrant>/<suffix>)', v_new;
    END IF;
    IF d.provider = 'zenodo' AND d.sandbox <> (v_new LIKE '10.5072/%') THEN
      RAISE EXCEPTION '% does not belong to a % deposit (a sandbox DOI has the prefix 10.5072)', v_new,
        CASE WHEN d.sandbox THEN 'sandbox' ELSE 'real' END;
    END IF;
  END IF;
  -- the deposited bundle and its date are fixed once it is deposited
  IF d.deposited_at IS NOT NULL THEN
    IF (p_patch ? 'bundle_sha256' AND p_patch->>'bundle_sha256' IS DISTINCT FROM d.bundle_sha256)
       OR (p_patch ? 'files_sha256' AND p_patch->>'files_sha256' IS DISTINCT FROM d.files_sha256)
       OR (p_patch ? 'planned_published_at'
           AND date_trunc('second', (p_patch->>'planned_published_at')::timestamptz) <> d.planned_published_at) THEN
      RAISE EXCEPTION 'the bundle of % is deposited (%); it is not replaced', p_tag, d.bundle_sha256;
    END IF;
  END IF;
  FOREACH k IN ARRAY ARRAY['bundle_sha256', 'files_sha256'] LOOP
    IF p_patch ? k AND (p_patch->>k) !~ '^sha256:[0-9a-f]{64}$' THEN
      RAISE EXCEPTION '% must be sha256:<64 hex>', k;
    END IF;
  END LOOP;

  -- steps, in order
  IF v_step = 'reserved' AND (COALESCE(NULLIF(btrim(p_patch->>'deposition_id'), ''), d.deposition_id) IS NULL
                              OR COALESCE(NULLIF(btrim(p_patch->>'doi'), ''), d.doi) IS NULL) THEN
    RAISE EXCEPTION 'the reserved step names the draft (deposition_id) and its DOI';
  END IF;
  IF v_step = 'built' THEN
    IF d.provider = 'zenodo' AND d.reserved_at IS NULL THEN
      RAISE EXCEPTION 'the bundle of % is built after its DOI is reserved', p_tag;
    END IF;
    IF COALESCE(p_patch->>'bundle_sha256', d.bundle_sha256) IS DISTINCT FROM (r.bundle->>'sha256') THEN
      RAISE EXCEPTION 'the built step names the bundle the release has (%)', COALESCE(r.bundle->>'sha256', 'none');
    END IF;
  END IF;
  IF v_step = 'deposited' THEN
    IF d.built_at IS NULL OR d.bundle_sha256 IS NULL THEN
      RAISE EXCEPTION 'the bundle of % is not built with its DOI yet', p_tag;
    END IF;
    IF d.bundle_sha256 IS DISTINCT FROM (r.bundle->>'sha256') THEN
      RAISE EXCEPTION 'the bundle of % changed since it was built for the deposit', p_tag;
    END IF;
    IF d.checks_passed IS NOT TRUE OR d.checks_bundle_sha256 IS DISTINCT FROM d.bundle_sha256 THEN
      RAISE EXCEPTION 'release % is deposited only after its checks passed for this bundle', p_tag;
    END IF;
  END IF;
  IF v_step = 'record_published' THEN
    IF d.deposited_at IS NULL THEN
      RAISE EXCEPTION 'the record of % is published after its bundle is deposited', p_tag;
    END IF;
    IF COALESCE(NULLIF(btrim(p_patch->>'concept_doi'), ''), d.concept_doi) IS NULL THEN
      RAISE EXCEPTION 'the record_published step names the concept DOI of the series';
    END IF;
  END IF;

  UPDATE dr_deposits x
     SET deposition_id = COALESCE(x.deposition_id, NULLIF(btrim(p_patch->>'deposition_id'), '')),
         doi = COALESCE(x.doi, NULLIF(btrim(p_patch->>'doi'), '')),
         concept_recid = COALESCE(x.concept_recid, NULLIF(btrim(p_patch->>'concept_recid'), '')),
         concept_doi = COALESCE(x.concept_doi, NULLIF(btrim(p_patch->>'concept_doi'), '')),
         record_url = COALESCE(x.record_url, NULLIF(btrim(p_patch->>'record_url'), '')),
         bundle_sha256 = CASE WHEN p_patch ? 'bundle_sha256' THEN p_patch->>'bundle_sha256' ELSE x.bundle_sha256 END,
         files_sha256 = CASE WHEN p_patch ? 'files_sha256' THEN p_patch->>'files_sha256' ELSE x.files_sha256 END,
         planned_published_at = CASE WHEN p_patch ? 'planned_published_at'
                                     THEN date_trunc('second', (p_patch->>'planned_published_at')::timestamptz)
                                     ELSE x.planned_published_at END,
         reserved_at = CASE WHEN v_step = 'reserved' THEN COALESCE(x.reserved_at, now()) ELSE x.reserved_at END,
         built_at = CASE WHEN v_step = 'built' THEN now() ELSE x.built_at END,
         deposited_at = CASE WHEN v_step = 'deposited' THEN COALESCE(x.deposited_at, now()) ELSE x.deposited_at END,
         record_published_at = CASE WHEN v_step = 'record_published' THEN COALESCE(x.record_published_at, now())
                                    ELSE x.record_published_at END,
         updated_at = now()
   WHERE x.tag = p_tag
  RETURNING * INTO d;

  -- the release row carries the DOIs (it is still unpublished: nobody reads it yet)
  IF d.doi IS NOT NULL THEN
    UPDATE dr_releases
       SET doi = d.doi, doi_rehearsal = (d.doi LIKE '10.5072/%'),
           concept_doi = COALESCE(d.concept_doi, concept_doi), updated_at = now()
     WHERE tag = p_tag AND (doi IS DISTINCT FROM d.doi OR doi_rehearsal IS DISTINCT FROM (d.doi LIKE '10.5072/%')
                            OR (d.concept_doi IS NOT NULL AND concept_doi IS DISTINCT FROM d.concept_doi));
  END IF;
  -- a published record is the latest of its series: the next version starts from it
  IF v_step = 'record_published' THEN
    INSERT INTO dr_deposit_series (collection, sandbox, provider, concept_doi, concept_recid, latest_record_id, latest_doi, latest_tag)
    VALUES (d.collection, d.sandbox, d.provider, d.concept_doi, d.concept_recid, d.deposition_id, d.doi, d.tag)
    ON CONFLICT (collection, sandbox) DO UPDATE
      SET concept_doi = COALESCE(dr_deposit_series.concept_doi, EXCLUDED.concept_doi),
          concept_recid = COALESCE(dr_deposit_series.concept_recid, EXCLUDED.concept_recid),
          latest_record_id = EXCLUDED.latest_record_id, latest_doi = EXCLUDED.latest_doi,
          latest_tag = EXCLUDED.latest_tag, updated_at = now();
  END IF;
  RETURN to_jsonb(d);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_deposit_set"(text, jsonb) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_doi_set (
  p_tag         text,
  p_doi         text,
  p_concept_doi text DEFAULT NULL::text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
  d dr_deposits%ROWTYPE;
  v_doi text := NULLIF(btrim(p_doi), '');
  v_concept text := NULLIF(btrim(p_concept_doi), '');
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.state NOT IN ('published', 'retired', 'withdrawn') THEN
    RAISE EXCEPTION 'release % is %; before publication its DOI comes from `campfire dr publish`', p_tag, r.state;
  END IF;
  IF v_doi IS NOT NULL AND v_doi !~ '^10\.[0-9]{4,9}/\S+$' THEN
    RAISE EXCEPTION 'not a DOI: % (expected 10.<registrant>/<suffix>)', v_doi;
  END IF;
  IF v_concept IS NOT NULL AND v_concept !~ '^10\.[0-9]{4,9}/\S+$' THEN
    RAISE EXCEPTION 'not a DOI: % (expected 10.<registrant>/<suffix>)', v_concept;
  END IF;
  SELECT * INTO d FROM dr_deposits WHERE tag = p_tag;
  IF FOUND AND d.provider = 'zenodo' AND d.doi IS NOT NULL AND v_doi IS DISTINCT FROM d.doi THEN
    RAISE EXCEPTION 'release % is deposited as %; its DOI is its record''s', p_tag, d.doi;
  END IF;
  UPDATE dr_releases
     SET doi = v_doi, doi_rehearsal = COALESCE(v_doi LIKE '10.5072/%', false),
         concept_doi = CASE WHEN v_doi IS NULL THEN NULL ELSE COALESCE(v_concept, concept_doi) END,
         updated_at = now()
   WHERE tag = p_tag;
  INSERT INTO deploy_events (actor, action, affected_count, metadata)
  VALUES (auth.uid(), 'publish_dr', 0,
          jsonb_build_object('dr_tag', p_tag, 'change', 'doi', 'doi_before', r.doi, 'doi', v_doi,
                             'concept_doi', v_concept));
  RETURN (SELECT to_jsonb(x) - 'snapshot_xmin' FROM dr_releases x WHERE x.tag = p_tag);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_doi_set"(text, text, text) FROM PUBLIC, "anon";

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
    -- its date (its bundle carries it)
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

REVOKE ALL ON FUNCTION "public"."dr_publish"(text, text, text, boolean) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_publish_checks_set (
  p_tag           text,
  p_checks        jsonb,
  p_bundle_sha256 text  DEFAULT NULL::text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
  d dr_deposits%ROWTYPE;
  v_passed boolean;
BEGIN
  PERFORM dr_require_admin();
  IF p_checks IS NULL OR jsonb_typeof(p_checks) <> 'object' OR p_checks = '{}'::jsonb THEN
    RAISE EXCEPTION 'p_checks must be an object {<check>: {ok, detail}} with at least one check';
  END IF;
  IF EXISTS (SELECT 1 FROM jsonb_each(p_checks) c
             WHERE jsonb_typeof(c.value) <> 'object' OR jsonb_typeof(c.value->'ok') IS DISTINCT FROM 'boolean') THEN
    RAISE EXCEPTION 'every check is an object with a boolean ok';
  END IF;
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  SELECT * INTO d FROM dr_deposits WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'release % has no publish record (dr_deposit_begin)', p_tag; END IF;
  IF d.activated_at IS NOT NULL THEN
    RAISE EXCEPTION 'release % is published; its publish record is closed', p_tag;
  END IF;
  IF p_bundle_sha256 IS DISTINCT FROM (r.bundle->>'sha256') THEN
    RAISE EXCEPTION 'the checks describe bundle %, the release has %',
      COALESCE(p_bundle_sha256, 'none'), COALESCE(r.bundle->>'sha256', 'none');
  END IF;
  SELECT bool_and((c.value->>'ok')::boolean) INTO v_passed FROM jsonb_each(p_checks) c;
  UPDATE dr_deposits
     SET checks = p_checks, checks_passed = v_passed, checks_bundle_sha256 = p_bundle_sha256,
         checked_at = now(), updated_at = now()
   WHERE tag = p_tag
  RETURNING * INTO d;
  RETURN to_jsonb(d);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_publish_checks_set"(text, jsonb, text) FROM PUBLIC, "anon";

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
  IF EXISTS (SELECT 1 FROM dr_deposits d WHERE d.tag = p_tag AND d.record_published_at IS NOT NULL) THEN
    RAISE EXCEPTION 'the DOI record of % is published (%); finish its publication (`campfire dr publish %`), a published record is never deleted',
      p_tag, (SELECT d.doi FROM dr_deposits d WHERE d.tag = p_tag), p_tag;
  END IF;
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

CREATE OR REPLACE FUNCTION public.dr_set_authors (
  p_tag     text,
  p_authors jsonb
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  v_clean jsonb;
BEGIN
  PERFORM dr_require_admin();
  IF NOT EXISTS (SELECT 1 FROM dr_releases WHERE tag = p_tag) THEN
    RAISE EXCEPTION 'no release %', p_tag;
  END IF;
  IF p_authors IS NULL OR jsonb_typeof(p_authors) <> 'array' THEN
    RAISE EXCEPTION 'p_authors must be a JSON array of {name, orcid?, affiliation?}';
  END IF;
  IF jsonb_array_length(p_authors) > 200 THEN
    RAISE EXCEPTION 'at most 200 authors (got %)', jsonb_array_length(p_authors);
  END IF;
  IF EXISTS (SELECT 1 FROM jsonb_array_elements(p_authors) x
             WHERE jsonb_typeof(x) <> 'object' OR btrim(coalesce(x->>'name', '')) = '' OR length(x->>'name') > 200) THEN
    RAISE EXCEPTION 'every author is an object {name} with a name of 1 to 200 characters';
  END IF;
  IF EXISTS (SELECT 1 FROM jsonb_array_elements(p_authors) x
             WHERE (btrim(coalesce(x->>'orcid', '')) <> ''
                    AND btrim(x->>'orcid') !~ '^[0-9]{4}-[0-9]{4}-[0-9]{4}-[0-9]{3}[0-9X]$')
                OR length(coalesce(x->>'affiliation', '')) > 300) THEN
    RAISE EXCEPTION 'an author''s orcid is 0000-0000-0000-0000 (the last character may be X) and an affiliation at most 300 characters';
  END IF;
  -- name, and when given the ORCID iD and the affiliation the DOI record carries
  SELECT COALESCE(jsonb_agg(jsonb_strip_nulls(jsonb_build_object(
             'name', btrim(x.a->>'name'),
             'orcid', NULLIF(btrim(coalesce(x.a->>'orcid', '')), ''),
             'affiliation', NULLIF(btrim(coalesce(x.a->>'affiliation', '')), ''))) ORDER BY x.ord), '[]'::jsonb)
    INTO v_clean
    FROM jsonb_array_elements(p_authors) WITH ORDINALITY AS x(a, ord);
  UPDATE dr_releases SET authors = v_clean, updated_at = now() WHERE tag = p_tag;
  RETURN jsonb_build_object('tag', p_tag, 'authors', v_clean);
END;
$function$;

CREATE VIEW "public"."releases" AS  SELECT r.tag,
        CASE r.scope
            WHEN 'nirspec'::text THEN 'spectroscopy'::text
            WHEN 'imaging'::text THEN 'imaging'::text
            ELSE NULL::text
        END AS collection,
    r.field,
    r.version_label AS version,
    r.state,
    r.doi,
    r.published_at,
    i.data_model,
    i.schema_name,
    (EXISTS ( SELECT 1
           FROM public.dr_index_schemas s
          WHERE ((s.tag = r.tag) AND (s.kind = 'snapshot'::text) AND (s.state = 'sealed'::text)))) AS has_snapshot,
    r.concept_doi,
    r.doi_rehearsal
   FROM (public.dr_releases r
     LEFT JOIN public.dr_index_schemas i ON (((i.tag = r.tag) AND (i.kind = 'release'::text) AND (i.state = 'sealed'::text))))
  WHERE (r.state = ANY (ARRAY['published'::text, 'retired'::text]));

CREATE POLICY "admin_select_dr_deposit_series" ON "public"."dr_deposit_series"
  FOR SELECT
  TO "authenticated"
  USING (( SELECT public.is_admin() AS is_admin));

CREATE POLICY "admin_select_dr_deposits" ON "public"."dr_deposits"
  FOR SELECT
  TO "authenticated"
  USING (( SELECT public.is_admin() AS is_admin));

COMMENT ON FUNCTION "public"."dr_deposit_begin"(text, text, boolean, timestamp with time zone) IS 'Start, or read, the publish record of a data release (dr_deposits): provider zenodo (p_sandbox: a rehearsal) or none (published without a DOI). The provider of a record with a draft or a DOI is not changed. Returns the record with its collection''s version series and the umbrella record. Admin only.';

COMMENT ON FUNCTION "public"."dr_deposit_discard"(text) IS 'Drop the publish record of a data release whose DOI record is not published, and take its reserved DOI off the release. Refused once the record is published. Returns what was dropped (the caller discards the draft at the provider). Admin only.';

COMMENT ON FUNCTION "public"."dr_deposit_series_set"(text, boolean, jsonb) IS 'Record a version series on the DOI provider that no release publication makes: the umbrella record. A collection keeps one series (a different concept record is refused). Admin only.';

COMMENT ON FUNCTION "public"."dr_deposit_set"(text, jsonb) IS 'Record what a step of a release''s publication established (dr_deposits): the draft and its DOI (reserved), the bundle built with them (built), the upload (deposited), the published record with its concept DOI (record_published). Identities are written once and a different value is refused; the bundle and its date are fixed once deposited; the release row gets the DOIs; a published record becomes the latest of its series. Admin only.';

COMMENT ON FUNCTION "public"."dr_doi_set"(text, text, text) IS 'Set, correct or clear the DOI (and concept DOI) of a published, retired or withdrawn data release without withdrawing it; recorded as a publish_dr event with change = doi. A release deposited through dr_deposits keeps its record''s DOI. Admin only.';

COMMENT ON FUNCTION "public"."dr_publish"(text, text, text, boolean) IS 'Publish a data release: ready (re-derived) or withdrawn -> published; a publish_dr deploy event. A ready release passes the publish gate: its dr_deposits record exists, its recorded checks passed and are no older than its freeze and bundle, and with a DOI record (provider zenodo) the record is published, the bundle is the one deposited and the DOI is the record''s; a sandbox deposit publishes only as a rehearsal (p_rehearsal). published_at is the date the bundle carries. Admin or service_role.';

COMMENT ON FUNCTION "public"."dr_publish_checks_set"(text, jsonb, text) IS 'Record the results of the publish checks of a data release for its current bundle ({<check>: {ok, detail}}; p_bundle_sha256 must be the release''s bundle). dr_publish refuses a release whose checks are missing, failed, or older than its freeze or bundle. Admin only.';

COMMENT ON FUNCTION "public"."dr_set_authors"(text, jsonb) IS 'Set the ordered list a data release is cited as: a JSON array of {name}, each optionally with orcid and affiliation (carried to the DOI record). The freeze seeds it from the deployers of the frozen files; an admin edits it at any time. Admin only.';

COMMENT ON TABLE "public"."dr_deposit_series" IS 'The version series of each release collection on the DOI provider: spectroscopy, imaging/<field>, and umbrella (the record every release is part of), per real / sandbox site, with the series'' concept DOI and its latest record. Admin-only.';

COMMENT ON TABLE "public"."dr_deposits" IS 'How a data release is published: its DOI record (provider zenodo; sandbox marks a rehearsal) or the recorded choice to publish without one (provider none), the bundle that was deposited, the results of the publish checks, and when each step (reserved, built, deposited, record published, activated) finished, so the sequence resumes anywhere and never takes a second DOI. Written by the dr_deposit_* RPCs and dr_publish; admin-only.';

COMMENT ON VIEW "public"."releases" IS 'Public registry of CAMPFIRE data releases: tag, collection (spectroscopy, imaging), field, version, state (published, retired), DOI (this version''s; concept_doi is the DOI of every version of its collection; doi_rehearsal marks a test DOI that does not resolve), and for a spectroscopy release the data model and the schema that holds its tables (SELECT * FROM <schema_name>.objects); has_snapshot says whether signed-in members can also browse the frozen catalog of every program.';

GRANT EXECUTE ON FUNCTION "public"."dr_deposit_begin"(text, text, boolean, timestamp WITH time zone) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_deposit_begin"(text, text, boolean, timestamp WITH time zone) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_deposit_begin"(text, text, boolean, timestamp WITH time zone) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_deposit_begin"(text, text, boolean, timestamp WITH time zone) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_deposit_discard"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_deposit_discard"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_deposit_discard"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_deposit_discard"(text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_deposit_series_set"(text, boolean, jsonb) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_deposit_series_set"(text, boolean, jsonb) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_deposit_series_set"(text, boolean, jsonb) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_deposit_series_set"(text, boolean, jsonb) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_deposit_set"(text, jsonb) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_deposit_set"(text, jsonb) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_deposit_set"(text, jsonb) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_deposit_set"(text, jsonb) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_doi_set"(text, text, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_doi_set"(text, text, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_doi_set"(text, text, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_doi_set"(text, text, text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_publish"(text, text, text, boolean) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_publish"(text, text, text, boolean) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_publish"(text, text, text, boolean) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_publish"(text, text, text, boolean) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_publish_checks_set"(text, jsonb, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_publish_checks_set"(text, jsonb, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_publish_checks_set"(text, jsonb, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_publish_checks_set"(text, jsonb, text) TO "service_role";

REVOKE ALL ON TABLE "public"."dr_deposit_series" FROM "authenticated";

GRANT SELECT ON TABLE "public"."dr_deposit_series" TO "authenticated";

REVOKE ALL ON TABLE "public"."dr_deposit_series" FROM "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."dr_deposit_series" TO "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."dr_deposit_series" TO "service_role";

REVOKE ALL ON TABLE "public"."dr_deposits" FROM "authenticated";

GRANT SELECT ON TABLE "public"."dr_deposits" TO "authenticated";

REVOKE ALL ON TABLE "public"."dr_deposits" FROM "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."dr_deposits" TO "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."dr_deposits" TO "service_role";

REVOKE ALL ON TABLE "public"."releases" FROM "anon";

GRANT SELECT ON TABLE "public"."releases" TO "anon";

REVOKE ALL ON TABLE "public"."releases" FROM "authenticated";

GRANT SELECT ON TABLE "public"."releases" TO "authenticated";

GRANT SELECT ON TABLE "public"."releases" TO "campfire_reader";

REVOKE ALL ON TABLE "public"."releases" FROM "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."releases" TO "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."releases" TO "service_role";

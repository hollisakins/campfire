SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- Stage 8.3 of the data releases: withdrawal, successor, errata, retirement.
--  * dr_releases: withdrawn_reason, withdrawn_affects, replaced_by (an
--    existing release); dr_withdraw(tag, reason, affects, replaced_by) stores
--    them and no longer writes known_issues; dr_publish clears them.
--  * dr_release_notice(tag): what anyone may read of a WITHDRAWN release
--    (name, dates, DOIs, authors, reason, affected, replacement);
--    the row itself stays hidden from non-admins.
--  * dr_errata (dated errata, read like dr_docs) with dr_erratum_add /
--    dr_erratum_remove; known_issues becomes a mirror of them, kept by a
--    trigger (dr_errata_mirror) for the readers that still take the column:
--    the list pages, /api/v1/dr, the client's README. dr_publish records
--    p_known_issues as an erratum, and the DML at the end moves each
--    release's known_issues into one erratum.
--  * dr_retire_facts(tag): the facts of the retirement guideline.
--  * dr_deposits.withdrawal_marked_at, written by dr_deposit_set (steps
--    withdrawal_marked / withdrawal_unmarked, and metadata_updated).
--  * dr_purge_release deletes the release's errata.
--  * dr_deposits.withdrawal_marked_at / withdrawal_sent: whether the DOI
--    record says withdrawn, and with which reason and replacement.

SET local check_function_bodies = off;

DROP FUNCTION "public"."dr_withdraw"(text, text);

CREATE TABLE "public"."dr_errata" (
  "id"         bigint                   GENERATED ALWAYS AS IDENTITY NOT NULL,
  "tag"        text                     NOT NULL,
  "dated"      date                     NOT NULL DEFAULT ((now() AT TIME ZONE 'UTC'::text))::date,
  "body"       text                     NOT NULL,
  "created_at" timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT "dr_errata_body_check" CHECK ((length(btrim(body)) > 0)),
  CONSTRAINT "dr_errata_pkey" PRIMARY KEY (id)
);

ALTER TABLE "public"."dr_errata"
  ENABLE ROW LEVEL SECURITY;

ALTER TABLE "public"."dr_deposits"
  ADD COLUMN "withdrawal_marked_at" timestamp WITH time zone;

ALTER TABLE "public"."dr_deposits"
  ADD COLUMN "withdrawal_sent" jsonb;

ALTER TABLE "public"."dr_releases"
  ADD COLUMN "withdrawn_reason" text;

ALTER TABLE "public"."dr_releases"
  ADD COLUMN "withdrawn_affects" text;

ALTER TABLE "public"."dr_releases"
  ADD COLUMN "replaced_by" text;

REVOKE ALL ON SEQUENCE "public"."dr_errata_id_seq" FROM "anon";

REVOKE ALL ON SEQUENCE "public"."dr_errata_id_seq" FROM "authenticated";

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
  v_meta jsonb := p_patch->'record_metadata';
BEGIN
  PERFORM dr_require_admin();
  IF p_patch IS NULL OR jsonb_typeof(p_patch) <> 'object' THEN
    RAISE EXCEPTION 'p_patch must be an object';
  END IF;
  IF EXISTS (SELECT 1 FROM jsonb_object_keys(p_patch) x(key)
             WHERE x.key NOT IN ('deposition_id', 'doi', 'concept_recid', 'concept_doi', 'record_url',
                                 'bundle_sha256', 'files_sha256', 'planned_published_at', 'record_metadata', 'step',
                                 'withdrawal')) THEN
    RAISE EXCEPTION 'unknown key in p_patch';
  END IF;
  IF v_step IS NOT NULL AND v_step NOT IN ('reserved', 'built', 'reviewed', 'deposited', 'record_published',
                                           'metadata_updated', 'withdrawal_marked', 'withdrawal_unmarked') THEN
    RAISE EXCEPTION 'unknown step %', v_step;
  END IF;
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  SELECT * INTO d FROM dr_deposits WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'release % has no publish record (dr_deposit_begin)', p_tag; END IF;
  -- once the release is published only the record's words change (a
  -- published record's metadata stays editable; its files and DOI do not),
  -- among them the marking of a withdrawal
  IF d.activated_at IS NOT NULL
     AND (v_step IS NULL OR v_step NOT IN ('metadata_updated', 'withdrawal_marked', 'withdrawal_unmarked')
          OR EXISTS (SELECT 1 FROM jsonb_object_keys(p_patch) x(key)
                     WHERE x.key NOT IN ('record_metadata', 'step', 'withdrawal'))) THEN
    RAISE EXCEPTION 'release % is published; its publish record is closed', p_tag;
  END IF;
  -- the marking is sent with the record's metadata as it is, never with new words
  IF v_step IN ('withdrawal_marked', 'withdrawal_unmarked') THEN
    IF p_patch ? 'record_metadata' THEN
      RAISE EXCEPTION 'the step % names no record_metadata', v_step;
    END IF;
    IF d.provider <> 'zenodo' OR d.record_published_at IS NULL THEN
      RAISE EXCEPTION 'release % has no published DOI record to mark', p_tag;
    END IF;
    IF v_step = 'withdrawal_marked' AND r.state <> 'withdrawn' THEN
      RAISE EXCEPTION 'release % is %; only the record of a withdrawn release is marked withdrawn', p_tag, r.state;
    END IF;
    IF v_step = 'withdrawal_unmarked' AND r.state = 'withdrawn' THEN
      RAISE EXCEPTION 'release % is withdrawn; its record keeps the marking until it is published again', p_tag;
    END IF;
  END IF;
  -- `withdrawal`: what the record was sent saying of the withdrawal (date,
  -- reason, replacement). Kept beside the mark, so that a record whose words
  -- are out of date (a corrected reason, a replacement since published) is
  -- told from one that is current, without losing that it is marked.
  IF p_patch ? 'withdrawal' THEN
    IF jsonb_typeof(p_patch->'withdrawal') <> 'object' THEN
      RAISE EXCEPTION 'withdrawal must be an object (what the record states of it)';
    END IF;
    IF v_step IS NULL OR v_step NOT IN ('withdrawal_marked', 'metadata_updated') OR r.state <> 'withdrawn' THEN
      RAISE EXCEPTION 'withdrawal goes with the record of a withdrawn release (step withdrawal_marked or metadata_updated)';
    END IF;
  END IF;
  IF v_step = 'withdrawal_marked' AND NOT p_patch ? 'withdrawal' THEN
    RAISE EXCEPTION 'the step withdrawal_marked names what the record states (withdrawal)';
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
  IF d.provider = 'none' AND (p_patch ?| ARRAY['deposition_id', 'concept_recid', 'record_url', 'record_metadata']
                              OR v_step IN ('reserved', 'reviewed', 'deposited', 'record_published', 'metadata_updated')) THEN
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
  -- the record's metadata: written by the review, or by an update of the published record
  IF p_patch ? 'record_metadata' THEN
    IF v_step IS NULL OR v_step NOT IN ('reviewed', 'metadata_updated') THEN
      RAISE EXCEPTION 'record_metadata is written with the step reviewed or metadata_updated';
    END IF;
    IF jsonb_typeof(v_meta) IS DISTINCT FROM 'object'
       OR jsonb_typeof(v_meta->'description_md') IS DISTINCT FROM 'string'
       OR jsonb_typeof(v_meta->'title') IS DISTINCT FROM 'string'
       OR jsonb_typeof(v_meta->'creators') IS DISTINCT FROM 'array'
       OR jsonb_typeof(v_meta->'keywords') IS DISTINCT FROM 'array' THEN
      RAISE EXCEPTION 'record_metadata names the description (description_md), the title, the creators and the keywords';
    END IF;
    IF btrim(v_meta->>'description_md') = '' OR btrim(v_meta->>'title') = '' OR jsonb_array_length(v_meta->'creators') = 0 THEN
      RAISE EXCEPTION 'record_metadata needs a description, a title and at least one creator';
    END IF;
  END IF;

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
  IF v_step = 'reviewed' THEN
    IF d.deposited_at IS NOT NULL THEN
      RAISE EXCEPTION 'the bundle of % is deposited; its record''s metadata changes once it is published (`campfire dr deposit update`)', p_tag;
    END IF;
    IF NOT p_patch ? 'record_metadata' THEN
      RAISE EXCEPTION 'the reviewed step names the approved record (record_metadata)';
    END IF;
    IF d.built_at IS NULL OR d.checks_passed IS NOT TRUE OR d.checks_bundle_sha256 IS DISTINCT FROM d.bundle_sha256 THEN
      RAISE EXCEPTION 'the record of % is reviewed after its checks passed for its bundle', p_tag;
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
    IF d.reviewed_at IS NULL OR d.record_metadata IS NULL THEN
      RAISE EXCEPTION 'the record of % is deposited after its metadata is reviewed', p_tag;
    END IF;
  END IF;
  IF v_step = 'metadata_updated' THEN
    IF d.record_published_at IS NULL THEN
      RAISE EXCEPTION 'the metadata of % is updated once its record is published (before, the review sets it)', p_tag;
    END IF;
    IF NOT p_patch ? 'record_metadata' THEN
      RAISE EXCEPTION 'the metadata_updated step names the record sent (record_metadata)';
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
         record_metadata = CASE WHEN p_patch ? 'record_metadata' THEN v_meta ELSE x.record_metadata END,
         -- a bundle built again with other bytes is reviewed again (its page may have changed)
         reviewed_at = CASE WHEN v_step = 'reviewed' THEN now()
                            WHEN v_step = 'built' AND p_patch->>'bundle_sha256' IS DISTINCT FROM x.bundle_sha256
                                 AND p_patch ? 'bundle_sha256' THEN NULL
                            ELSE x.reviewed_at END,
         metadata_updated_at = CASE WHEN v_step = 'metadata_updated' THEN now() ELSE x.metadata_updated_at END,
         -- the metadata a step sends carries the marking exactly while the release is withdrawn
         withdrawal_marked_at = CASE WHEN v_step = 'withdrawal_marked' THEN now()
                                     WHEN v_step = 'withdrawal_unmarked' THEN NULL
                                     -- an edit of the words sent with the marking says so (`withdrawal`);
                                     -- one sent without it left the record unmarked
                                     WHEN v_step = 'metadata_updated' AND r.state = 'withdrawn' AND p_patch ? 'withdrawal'
                                       THEN COALESCE(x.withdrawal_marked_at, now())
                                     WHEN v_step = 'metadata_updated' THEN NULL
                                     ELSE x.withdrawal_marked_at END,
         withdrawal_sent = CASE WHEN v_step = 'withdrawal_unmarked' THEN NULL
                                WHEN v_step = 'metadata_updated' AND NOT p_patch ? 'withdrawal' THEN NULL
                                WHEN p_patch ? 'withdrawal' THEN p_patch->'withdrawal'
                                ELSE x.withdrawal_sent END,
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

CREATE OR REPLACE FUNCTION public.dr_errata_mirror()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  v_tag text := COALESCE(NEW.tag, OLD.tag);
BEGIN
  UPDATE dr_releases r
     SET known_issues = (SELECT string_agg(to_char(e.dated, 'YYYY-MM-DD') || ': ' || e.body, E'\n'
                                           ORDER BY e.dated DESC, e.id DESC)
                           FROM dr_errata e WHERE e.tag = v_tag)
   WHERE r.tag = v_tag;
  RETURN NULL;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_errata_mirror"() FROM PUBLIC, "anon", "authenticated";

CREATE OR REPLACE FUNCTION public.dr_erratum_add (
  p_tag   text,
  p_body  text,
  p_dated date DEFAULT NULL::date
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
  e dr_errata%ROWTYPE;
BEGIN
  PERFORM dr_require_admin();
  IF p_body IS NULL OR length(btrim(p_body)) = 0 THEN
    RAISE EXCEPTION 'an erratum needs a text';
  END IF;
  -- FOR UPDATE: the trigger rewrites this row's known_issues from the errata,
  -- so two changes to one release's errata go one after the other (two
  -- shared locks would deadlock there, or mirror a stale list)
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.state NOT IN ('published', 'retired', 'withdrawn') THEN
    RAISE EXCEPTION 'release % is % (errata are added once a release is published)', p_tag, r.state;
  END IF;
  INSERT INTO dr_errata (tag, dated, body)
  VALUES (p_tag, COALESCE(p_dated, (now() AT TIME ZONE 'UTC')::date), btrim(p_body))
  RETURNING * INTO e;
  RETURN to_jsonb(e);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_erratum_add"(text, text, date) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_erratum_remove (
  p_id bigint
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  e dr_errata%ROWTYPE;
BEGIN
  PERFORM dr_require_admin();
  -- the release first, as dr_erratum_add does: one change to its errata at a time
  PERFORM 1 FROM dr_releases r WHERE r.tag = (SELECT x.tag FROM dr_errata x WHERE x.id = p_id) FOR UPDATE;
  DELETE FROM dr_errata WHERE id = p_id RETURNING * INTO e;
  IF NOT FOUND THEN RAISE EXCEPTION 'no erratum %', p_id; END IF;
  RETURN to_jsonb(e);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_erratum_remove"(bigint) FROM PUBLIC, "anon";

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
  DELETE FROM dr_errata           WHERE tag = p_tag;
  PERFORM dr_index_drop_internal(p_tag);      -- its index and snapshot schemas go with it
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

CREATE OR REPLACE FUNCTION public.dr_release_notice (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT jsonb_build_object(
           'tag', r.tag, 'scope', r.scope, 'field', r.field, 'version_label', r.version_label,
           'published_at', r.published_at, 'withdrawn_at', r.withdrawn_at,
           'doi', r.doi, 'concept_doi', r.concept_doi, 'doi_rehearsal', r.doi_rehearsal,
           'authors', r.authors,
           'withdrawn_reason', r.withdrawn_reason, 'withdrawn_affects', r.withdrawn_affects,
           'replaced_by', (SELECT x.tag FROM dr_releases x
                            WHERE x.tag = r.replaced_by AND x.state IN ('published', 'retired')))
  FROM dr_releases r
  WHERE r.tag = p_tag AND r.state = 'withdrawn';
$function$;

CREATE OR REPLACE FUNCTION public.dr_retire_facts (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
  v_newer text[];
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  -- the newer versions of its collection that went out (a retired one did)
  SELECT COALESCE(array_agg(x.tag ORDER BY x.published_at, x.tag), '{}'::text[]) INTO v_newer
    FROM dr_releases x
   WHERE x.tag <> r.tag AND x.state IN ('published', 'retired')
     AND x.scope IS NOT DISTINCT FROM r.scope
     AND (r.scope IS DISTINCT FROM 'imaging' OR x.field IS NOT DISTINCT FROM r.field)
     -- later; two published in the same instant are ordered by their tag, as on the release pages
     AND r.published_at IS NOT NULL AND (x.published_at, x.tag COLLATE "C") > (r.published_at, r.tag COLLATE "C");
  RETURN jsonb_build_object(
    'tag', r.tag, 'scope', r.scope, 'field', r.field, 'version_label', r.version_label, 'state', r.state,
    'published_at', r.published_at,
    'age_days', CASE WHEN r.published_at IS NULL THEN NULL
                     ELSE floor(extract(epoch FROM now() - r.published_at) / 86400)::int END,
    'year_old', COALESCE(r.published_at <= now() - interval '1 year', false),
    'newer_tags', to_jsonb(v_newer),
    'newer_count', cardinality(v_newer));
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_retire_facts"(text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_withdraw (
  p_tag         text,
  p_reason      text,
  p_affects     text DEFAULT NULL::text,
  p_replaced_by text DEFAULT NULL::text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
  v_affects text := NULLIF(btrim(p_affects), '');
  v_replaced_by text := NULLIF(btrim(p_replaced_by), '');
BEGIN
  PERFORM dr_require_admin();
  IF p_reason IS NULL OR length(btrim(p_reason)) = 0 THEN
    RAISE EXCEPTION 'a withdrawal needs a reason (it is shown on the release''s page)';
  END IF;
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.state NOT IN ('published', 'withdrawn') THEN
    RAISE EXCEPTION 'release % is % (only a published release is withdrawn; dr purge removes an unpublished one)', p_tag, r.state;
  END IF;
  IF v_replaced_by IS NOT NULL THEN
    IF v_replaced_by = p_tag THEN
      RAISE EXCEPTION 'release % cannot replace itself', p_tag;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM dr_releases x WHERE x.tag = v_replaced_by) THEN
      RAISE EXCEPTION 'no release % (the replacement names an existing release)', v_replaced_by;
    END IF;
  END IF;
  IF r.state = 'withdrawn' THEN
    -- withdrawn already (a run that goes on, or a correction): its date stays;
    -- what is given replaces what it said, what is not given is kept
    UPDATE dr_releases
       SET withdrawn_reason = btrim(p_reason),
           -- not given: kept; given empty: taken off (a replacement named by mistake)
           withdrawn_affects = CASE WHEN p_affects IS NULL THEN withdrawn_affects ELSE v_affects END,
           replaced_by = CASE WHEN p_replaced_by IS NULL THEN replaced_by ELSE v_replaced_by END,
           updated_at = now()
     WHERE tag = p_tag;
    RETURN (SELECT to_jsonb(x) - 'snapshot_xmin' FROM dr_releases x WHERE x.tag = p_tag);
  END IF;
  UPDATE dr_releases
     SET state = 'withdrawn', withdrawn_at = now(), withdrawn_by = auth.uid(),
         withdrawn_reason = btrim(p_reason), withdrawn_affects = v_affects, replaced_by = v_replaced_by,
         updated_at = now()
   WHERE tag = p_tag;
  -- the public roles lose the release's index schema with the release
  PERFORM dr_index_reader_grants(p_tag);
  INSERT INTO deploy_events (actor, action, affected_count, metadata)
  VALUES (auth.uid(), 'withdraw_dr', 0, jsonb_build_object('dr_tag', p_tag, 'reason', btrim(p_reason),
                                                          'replaced_by', v_replaced_by));
  RETURN (SELECT to_jsonb(x) - 'snapshot_xmin' FROM dr_releases x WHERE x.tag = p_tag);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_withdraw"(text, text, text, text) FROM PUBLIC, "anon";

ALTER TABLE "public"."dr_errata"
  ADD CONSTRAINT "dr_errata_tag_fkey" FOREIGN KEY (TAG) REFERENCES public.dr_releases(TAG) ON DELETE CASCADE;

ALTER TABLE "public"."dr_releases"
  ADD CONSTRAINT "dr_releases_replaced_by_check" CHECK ((replaced_by IS DISTINCT FROM tag));

ALTER TABLE "public"."dr_releases"
  ADD CONSTRAINT "dr_releases_replaced_by_fkey" FOREIGN KEY (replaced_by) REFERENCES public.dr_releases(TAG) ON DELETE SET NULL;

CREATE INDEX idx_dr_errata_tag_dated ON public.dr_errata USING btree (TAG, dated DESC, id DESC);

CREATE TRIGGER dr_errata_mirror_trigger
  AFTER INSERT OR DELETE OR UPDATE ON public.dr_errata
  FOR EACH ROW
  EXECUTE FUNCTION public.dr_errata_mirror();

CREATE POLICY "reader_select_dr_errata" ON "public"."dr_errata"
  FOR SELECT
  TO "anon", "campfire_reader"
  USING ((EXISTS ( SELECT 1
   FROM public.dr_releases r
  WHERE ((r.tag = dr_errata.tag) AND (r.state = ANY (ARRAY['published'::text, 'retired'::text]))))));

CREATE POLICY "select_dr_errata" ON "public"."dr_errata"
  FOR SELECT
  TO "authenticated"
  USING ((( SELECT (NOT public.is_link_account())) AND (TAG = ANY (( SELECT public.dr_visible_tags() AS dr_visible_tags)::text[]))));

COMMENT ON FUNCTION "public"."dr_deposit_set"(text, jsonb) IS 'Record what a step of a release''s publication established (dr_deposits): the draft and its DOI (reserved), the bundle built with them (built), the record''s metadata as approved (reviewed), the upload (deposited), the published record with its concept DOI (record_published), an edit of the published record''s metadata (metadata_updated, also after publication), and the record marked withdrawn or no longer (withdrawal_marked / withdrawal_unmarked, after publication; withdrawal_marked_at). Identities are written once and a different value is refused; the bundle and its date are fixed once deposited; the deposit follows the review; the release row gets the DOIs; a published record becomes the latest of its series. Admin only.';

COMMENT ON FUNCTION "public"."dr_errata_mirror"() IS 'Trigger on dr_errata: keeps dr_releases.known_issues as the release''s errata in words (date: text, newest first), for the readers that still take that column.';

COMMENT ON FUNCTION "public"."dr_erratum_add"(text, text, date) IS 'Add a dated erratum to a published, retired or withdrawn data release (dr_errata; the date defaults to today, UTC). Returns the row. Admin only.';

COMMENT ON FUNCTION "public"."dr_erratum_remove"(bigint) IS 'Remove an erratum of a data release by its id (dr_errata); returns the removed row. Admin only.';

COMMENT ON FUNCTION "public"."dr_publish"(text, text, text, boolean) IS 'Publish a data release: ready (re-derived) or withdrawn -> published (a withdrawal''s reason, affected text and replacement are cleared); a publish_dr deploy event. A ready release passes the publish gate: its dr_deposits record exists, its recorded checks passed and are no older than its freeze and bundle, and with a DOI record (provider zenodo) the record is published, the bundle is the one deposited and the DOI is the record''s; a sandbox deposit publishes only as a rehearsal (p_rehearsal). published_at is the date the bundle carries. p_known_issues, when given, is recorded as an erratum (dr_errata). Admin or service_role.';

COMMENT ON FUNCTION "public"."dr_release_notice"(text) IS 'The public notice of a WITHDRAWN data release: tag, scope, field, version_label, published_at, withdrawn_at, doi, concept_doi, doi_rehearsal, authors, withdrawn_reason, withdrawn_affects, replaced_by (only when that release is published or retired). NULL for any other state or tag. The release''s row stays unreadable to non-admins. Public.';

COMMENT ON FUNCTION "public"."dr_retire_facts"(text) IS 'The facts of the retirement guideline for a data release: its published_at, its age in days, whether it is at least a year old (year_old), and the newer published or retired versions of its collection (same scope; same field for imaging) as newer_tags / newer_count. The guideline (a year old, or two newer versions) is a warning stated by `campfire dr retire`; nothing refuses on it. Admin only.';

COMMENT ON FUNCTION "public"."dr_withdraw"(text, text, text, text) IS 'Withdraw a published data release (P4d): published -> withdrawn, its row hidden from non-admins (dr_release_notice tells readers it was withdrawn); rows and archive objects kept; the reason, what is affected and the replacing release (an existing tag) are stored on the row; a withdraw_dr deploy event. On a release withdrawn already it replaces the reason and, when given, the affected text and the replacement, and keeps the date. Admin or service_role.';

COMMENT ON TABLE "public"."dr_errata" IS 'Dated errata of a data release (date, text), shown on its page newest first. Not part of the frozen data or the bundle. Written by dr_erratum_add / dr_erratum_remove (admin); readable wherever the release''s docs are (a withdrawn release''s by admins only).';

REVOKE ALL ON FUNCTION "public"."dr_errata_mirror"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_errata_mirror"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_errata_mirror"() TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_erratum_add"(text, text, date) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_erratum_add"(text, text, date) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_erratum_add"(text, text, date) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_erratum_add"(text, text, date) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_erratum_remove"(bigint) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_erratum_remove"(bigint) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_erratum_remove"(bigint) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_erratum_remove"(bigint) TO "service_role";

REVOKE ALL ON FUNCTION "public"."dr_release_notice"(text) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION "public"."dr_release_notice"(text) TO "anon", "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_release_notice"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_release_notice"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_release_notice"(text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_retire_facts"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_retire_facts"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_retire_facts"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_retire_facts"(text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_withdraw"(text, text, text, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_withdraw"(text, text, text, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_withdraw"(text, text, text, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_withdraw"(text, text, text, text) TO "service_role";

REVOKE ALL ON SEQUENCE "public"."dr_errata_id_seq" FROM "postgres";

GRANT SELECT, UPDATE, USAGE ON SEQUENCE "public"."dr_errata_id_seq" TO "postgres";

REVOKE ALL ON SEQUENCE "public"."dr_errata_id_seq" FROM "service_role";

GRANT SELECT, UPDATE, USAGE ON SEQUENCE "public"."dr_errata_id_seq" TO "service_role";

REVOKE ALL ON TABLE "public"."dr_errata" FROM "anon";

GRANT SELECT ON TABLE "public"."dr_errata" TO "anon";

REVOKE ALL ON TABLE "public"."dr_errata" FROM "authenticated";

GRANT SELECT ON TABLE "public"."dr_errata" TO "authenticated";

GRANT SELECT ON TABLE "public"."dr_errata" TO "campfire_reader";

REVOKE ALL ON TABLE "public"."dr_errata" FROM "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."dr_errata" TO "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."dr_errata" TO "service_role";

-- known_issues -> errata, on the handful of releases that have the text.
-- The old dr_withdraw appended "Withdrawn YYYY-MM-DD: <reason>" to it: the
-- text after the last such line is the withdrawal's reason (it may run over
-- several lines), and what stands before the first is the known issues
-- proper, which become one erratum dated the day the release went out.
UPDATE public.dr_releases r
   SET withdrawn_reason = NULLIF(btrim((regexp_match(r.known_issues,
         '^(?:.*\n)?Withdrawn [0-9]{4}-[0-9]{2}-[0-9]{2}: (.*)$'))[1]), '')
 WHERE r.state = 'withdrawn' AND r.withdrawn_reason IS NULL AND r.known_issues IS NOT NULL;

INSERT INTO public.dr_errata (tag, dated, body)
SELECT t.tag, t.dated, t.body
  FROM (SELECT r.tag, (COALESCE(r.published_at, r.updated_at) AT TIME ZONE 'UTC')::date AS dated,
               btrim(regexp_replace(r.known_issues, '(^|\n)Withdrawn [0-9]{4}-[0-9]{2}-[0-9]{2}: .*$', '')) AS body
          FROM public.dr_releases r
         WHERE r.known_issues IS NOT NULL) t
 WHERE length(t.body) > 0;

-- The trigger rewrote known_issues from the errata wherever one was made; a
-- release whose text was only its withdrawal line has none, and no text left.
UPDATE public.dr_releases r
   SET known_issues = NULL
 WHERE r.known_issues IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM public.dr_errata e WHERE e.tag = r.tag);

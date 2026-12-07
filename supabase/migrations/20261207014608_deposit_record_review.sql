SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- The review point of a publication: the record's metadata as approved
-- (dr_deposits.record_metadata, step reviewed) before the deposit, and an
-- edit of a published record's metadata (step metadata_updated).
SET local check_function_bodies = off;

ALTER TABLE "public"."dr_deposits"
  ADD COLUMN "record_metadata" jsonb;

ALTER TABLE "public"."dr_deposits"
  ADD COLUMN "reviewed_at" timestamp WITH time zone;

ALTER TABLE "public"."dr_deposits"
  ADD COLUMN "metadata_updated_at" timestamp WITH time zone;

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
                                 'bundle_sha256', 'files_sha256', 'planned_published_at', 'record_metadata', 'step')) THEN
    RAISE EXCEPTION 'unknown key in p_patch';
  END IF;
  IF v_step IS NOT NULL AND v_step NOT IN ('reserved', 'built', 'reviewed', 'deposited', 'record_published',
                                           'metadata_updated') THEN
    RAISE EXCEPTION 'unknown step %', v_step;
  END IF;
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  SELECT * INTO d FROM dr_deposits WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'release % has no publish record (dr_deposit_begin)', p_tag; END IF;
  -- once the release is published only the record's words change (a
  -- published record's metadata stays editable; its files and DOI do not)
  IF d.activated_at IS NOT NULL
     AND (v_step IS DISTINCT FROM 'metadata_updated'
          OR EXISTS (SELECT 1 FROM jsonb_object_keys(p_patch) x(key) WHERE x.key NOT IN ('record_metadata', 'step'))) THEN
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

COMMENT ON FUNCTION "public"."dr_deposit_set"(text, jsonb) IS 'Record what a step of a release''s publication established (dr_deposits): the draft and its DOI (reserved), the bundle built with them (built), the record''s metadata as approved (reviewed), the upload (deposited), the published record with its concept DOI (record_published), and an edit of the published record''s metadata (metadata_updated, also after publication). Identities are written once and a different value is refused; the bundle and its date are fixed once deposited; the deposit follows the review; the release row gets the DOIs; a published record becomes the latest of its series. Admin only.';

COMMENT ON TABLE "public"."dr_deposits" IS 'How a data release is published: its DOI record (provider zenodo; sandbox marks a rehearsal) or the recorded choice to publish without one (provider none), the bundle that was deposited, the results of the publish checks, the record''s metadata as approved at the review, and when each step (reserved, built, reviewed, deposited, record published, activated) finished, so the sequence resumes anywhere and never takes a second DOI. Written by the dr_deposit_* RPCs and dr_publish; admin-only.';

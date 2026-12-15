SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- NIRSpec extraction v2: the master background of each exposure
-- (nirspec_rate_exposures.mbkg_*, product type `nirspec_mbkg`), the
-- master-background spectrum of each spectrum (spectra / dr_spectra
-- has_mbkg_spectrum, mbkg_preferred, mbkg_reason, n_exp, n_exp_bkg; sidecar
-- `spectrum_mbkg_json`, frozen with a release), the exposure metadata behind
-- get_program_exposures(), and spectrum_exposures.msa_shutters. The live
-- catalog's spectra view gains the five spectrum columns (catalog model 1.1).
-- The storage_objects check is added NOT VALID and validated separately (as
-- in 20261204161948) so the table scan runs without the exclusive lock.

SET local check_function_bodies = off;

DROP VIEW "catalog"."model_columns";

DROP VIEW "catalog"."model_version";

DROP VIEW "catalog"."spectra";

ALTER TABLE "public"."storage_objects"
  DROP CONSTRAINT "storage_objects_product_type_check";

ALTER TABLE "public"."dr_spectra"
  ADD COLUMN "has_mbkg_spectrum" boolean NOT NULL DEFAULT false;

ALTER TABLE "public"."dr_spectra"
  ADD COLUMN "mbkg_preferred" boolean;

ALTER TABLE "public"."dr_spectra"
  ADD COLUMN "mbkg_reason" text;

ALTER TABLE "public"."dr_spectra"
  ADD COLUMN "n_exp" integer;

ALTER TABLE "public"."dr_spectra"
  ADD COLUMN "n_exp_bkg" integer;

ALTER TABLE "public"."nirspec_rate_exposures"
  ADD COLUMN "mbkg_storage_key" text;

ALTER TABLE "public"."nirspec_rate_exposures"
  ADD COLUMN "mbkg_source" text;

ALTER TABLE "public"."nirspec_rate_exposures"
  ADD COLUMN "mbkg_rate_source" text;

ALTER TABLE "public"."nirspec_rate_exposures"
  ADD COLUMN "mbkg_test" text;

ALTER TABLE "public"."nirspec_rate_exposures"
  ADD COLUMN "mbkg_exposures" text[];

ALTER TABLE "public"."nirspec_rate_exposures"
  ADD COLUMN "mbkg_n_empty_shutters" integer;

ALTER TABLE "public"."nirspec_rate_exposures"
  ADD COLUMN "mbkg_version" text;

ALTER TABLE "public"."nirspec_rate_exposures"
  ADD COLUMN "filter" text;

ALTER TABLE "public"."nirspec_rate_exposures"
  ADD COLUMN "exposure_time" double precision;

ALTER TABLE "public"."nirspec_rate_exposures"
  ADD COLUMN "date_obs" text;

ALTER TABLE "public"."nirspec_rate_exposures"
  ADD COLUMN "readout_pattern" text;

ALTER TABLE "public"."nirspec_rate_exposures"
  ADD COLUMN "n_groups" integer;

ALTER TABLE "public"."nirspec_rate_exposures"
  ADD COLUMN "n_integrations" integer;

ALTER TABLE "public"."nirspec_rate_exposures"
  ADD COLUMN "dither_position" integer;

ALTER TABLE "public"."nirspec_rate_exposures"
  ADD COLUMN "n_dither_positions" integer;

ALTER TABLE "public"."spectra"
  ADD COLUMN "has_mbkg_spectrum" boolean NOT NULL DEFAULT false;

ALTER TABLE "public"."spectra"
  ADD COLUMN "mbkg_preferred" boolean;

ALTER TABLE "public"."spectra"
  ADD COLUMN "mbkg_reason" text;

ALTER TABLE "public"."spectra"
  ADD COLUMN "n_exp" integer;

ALTER TABLE "public"."spectra"
  ADD COLUMN "n_exp_bkg" integer;

ALTER TABLE "public"."spectrum_exposures"
  ADD COLUMN "msa_shutters" text[];

CREATE OR REPLACE FUNCTION public.catalog_model_version()
  RETURNS TABLE (
    major integer,
    minor integer
  )
  LANGUAGE sql
  IMMUTABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$ SELECT 1, 1 $function$;

CREATE OR REPLACE FUNCTION public.catalog_query_whitelist()
  RETURNS jsonb
  LANGUAGE sql
  IMMUTABLE
  AS $function$
  SELECT $j${
    "objects": {
      "object_id": "int", "object_name": "text", "field": "text", "ra": "num", "dec": "num",
      "max_snr": "num", "max_exposure_time": "num",
      "photo_z": "num", "photo_z_err_lo": "num", "photo_z_err_hi": "num", "has_photometry": "bool",
      "redshift": "num", "redshift_quality": "int", "redshift_auto": "num", "redshift_inspected": "num",
      "inspected_used_auto": "bool", "needs_review": "bool", "last_inspected_at": "ts",
      "last_data_change_at": "ts", "version": "int", "is_active": "bool",
      "has_published_spectrum": "bool", "is_public": "bool", "created_at": "ts", "updated_at": "ts"
    },
    "targets": {
      "target_id": "int", "target_name": "text", "field": "text", "ra": "num", "dec": "num",
      "program_slug": "text", "observation": "text", "max_snr": "num", "max_exposure_time": "num",
      "has_published_spectrum": "bool", "is_public": "bool", "object_id": "int"
    },
    "spectra": {
      "spectrum_id": "int", "spectrum_name": "text", "target_name": "text", "grating": "text", "filter": "text",
      "signal_to_noise": "num", "exposure_time": "num", "redshift_auto": "num", "chi2_min": "num",
      "confidence": "num", "has_mbkg_spectrum": "bool", "mbkg_preferred": "bool", "mbkg_reason": "text",
      "n_exp": "int", "n_exp_bkg": "int", "dq_flags": "bits", "deploy_status": "text", "program_slug": "text",
      "observation": "text", "date_obs": "text", "cfpipe_version": "text", "jwst_version": "text",
      "crds_context": "text", "is_public": "bool", "reduced_at": "ts", "created_at": "ts", "updated_at": "ts"
    },
    "lines": {
      "spectrum_id": "int", "object_id": "int", "line": "text", "component": "text",
      "wave_rest": "num", "wave_obs": "num", "flux": "num", "flux_err": "num", "snr": "num",
      "ew_rest": "num", "ew_rest_err": "num", "cont": "num", "cont_err": "num",
      "dv": "num", "dv_err": "num", "sigma_v": "num", "sigma_v_err": "num", "sigma_lsf_kms": "num",
      "complex": "int", "chi2": "num", "dof": "int", "npix": "int", "flags": "bits",
      "blend_into": "text", "tied_to": "text", "label": "text", "members": "text[]"
    },
    "line_fits": {
      "spectrum_id": "int", "grating": "text", "program_slug": "text",
      "observation": "text", "z_used": "num", "z_source": "text", "z_quality": "int",
      "fit_object_name": "text", "object_version": "int", "z_fit": "num", "z_fit_err": "num",
      "dv": "num", "dv_err": "num", "sigma_v": "num", "sigma_v_err": "num", "kin_source": "text",
      "n_lines": "int", "n_detected": "int", "n_broad": "int", "chi2": "num", "dof": "int",
      "fit_version": "text", "cfpipe_version": "text", "f_lsf": "num", "fitted_at": "ts",
      "stale_redshift": "bool"
    },
    "photometry": {
      "match_id": "int", "object_id": "int", "band": "text", "flux": "num", "flux_err": "num",
      "wav": "num", "wav_min": "num", "wav_max": "num", "snr": "num", "mag": "num"
    },
    "catalog_matches": {
      "match_id": "int", "object_id": "int", "field": "text", "ra": "num", "dec": "num",
      "catalog_name": "text", "catalog_id": "text", "match_distance_arcsec": "num",
      "photo_z": "num", "photo_z_err_lo": "num", "photo_z_err_hi": "num", "has_pz": "bool"
    },
    "object_list_members": {
      "list_id": "int", "object_id": "int", "added_at": "ts"
    }
  }$j$::jsonb;
$function$;

CREATE OR REPLACE FUNCTION public.dr_export_rows (
  p_tag       text,
  p_stream    text,
  p_partition text,
  p_after     text    DEFAULT NULL::text,
  p_limit     integer DEFAULT 2000
)
  RETURNS TABLE (
    next_cursor text,
    row_json    jsonb
  )
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '120s'
  AS $function$
DECLARE
  -- The programs the partition holds: one program, or for the reserved
  -- partition 'public' every program that was public at the freeze. A row
  -- reads as it would for a reader holding exactly those programs, so the
  -- 'public' file is what such a reader's merge of the per-program files gives
  -- (python/dr-format-v1.md).
  v_progs text[] := CASE WHEN p_partition = 'public' THEN dr_public_programs(p_tag) ELSE ARRAY[p_partition] END;
BEGIN
  PERFORM dr_require_admin();
  IF p_limit IS NULL OR p_limit < 1 OR p_limit > 10000 THEN
    RAISE EXCEPTION 'p_limit must be between 1 and 10000';
  END IF;

  IF p_stream = 'objects' THEN
    RETURN QUERY
    SELECT o.object_name,
           jsonb_build_object(
             'object_id', o.object_id, 'object_name', o.object_name, 'field', o.field, 'ra', o.ra, 'dec', o.dec,
             -- program membership scoped to THIS partition: the file is handed
             -- to any holder of p_partition, who must not learn which other
             -- (possibly proprietary) programs share the object (Codex on #600)
             'programs', (SELECT COALESCE(array_agg(hp ORDER BY hp), '{}'::text[]) FROM unnest(o.evidence_programs) hp WHERE hp = ANY (v_progs)),
             'evidence_programs', (SELECT COALESCE(array_agg(hp ORDER BY hp), '{}'::text[]) FROM unnest(o.evidence_programs) hp WHERE hp = ANY (v_progs)),
             -- aggregates scoped to this partition's program (the live scoped
             -- sync shape for a caller holding that one program)
             'observations', COALESCE(agg.observations, '{}'::text[]),
             'gratings', COALESCE(agg.gratings, '{}'::text[]),
             'filters', COALESCE(agg.filters, '{}'::text[]),
             'n_targets', COALESCE(agg.n_targets, 0), 'n_spectra', COALESCE(agg.n_spectra, 0),
             'max_snr', agg.max_snr, 'max_exposure_time', agg.max_exposure_time,
             -- the automatic redshift's source spectrum, only when it is one of
             -- the file's programs
             'redshift_auto_spectrum_id', CASE WHEN EXISTS (
                 SELECT 1 FROM dr_spectra zs
                 JOIN dr_targets zt ON zt.tag = zs.tag AND zt.target_name = zs.target_name
                 WHERE zs.tag = o.tag AND zt.object_id = o.object_id
                   AND zs.spectrum_id = o.redshift_auto_spectrum_id AND zs.program_slug = ANY (v_progs)) THEN o.redshift_auto_spectrum_id END,
             -- The redshift and grade are the collaboration's, as frozen,
             -- whichever spectra they rest on; redshift_source says whether the
             -- file's programs hold the evidence (dr_object_redshift_source).
             'redshift_auto', o.redshift_auto, 'redshift_inspected', o.redshift_inspected,
             'redshift', o.redshift, 'redshift_quality', o.redshift_quality,
             'inspected_used_auto', o.inspected_used_auto,
             'redshift_source', public.dr_object_redshift_source(p_tag, o.object_id, v_progs),
             'last_inspected_at', o.last_inspected_at, 'last_inspected_by', o.last_inspected_by,
             'version', o.version, 'is_active', o.is_active,
             'needs_review', o.needs_review,
             -- only this program's spectra among the signed-off set
             -- (a NULL set is passed through as a JSON null)
             'reviewed_spectrum_ids', CASE
               WHEN o.reviewed_spectrum_ids IS NOT NULL THEN (
                 SELECT COALESCE(jsonb_agg(to_jsonb(v) ORDER BY v::text), '[]'::jsonb)
                 FROM unnest(o.reviewed_spectrum_ids) v
                 WHERE EXISTS (SELECT 1 FROM dr_spectra rs
                               JOIN dr_targets rt ON rt.tag = rs.tag AND rt.target_name = rs.target_name
                               WHERE rs.tag = o.tag AND rt.object_id = o.object_id AND rs.program_slug = ANY (v_progs)
                                 AND rs.spectrum_id = v))
               ELSE NULL::jsonb END)
    FROM dr_objects o
    LEFT JOIN LATERAL (
      SELECT count(*) AS n_spectra, count(DISTINCT s.target_name) AS n_targets,
             array_agg(DISTINCT s.grating ORDER BY s.grating) AS gratings,
             array_agg(DISTINCT s.filter ORDER BY s.filter) FILTER (WHERE s.filter IS NOT NULL) AS filters,
             array_agg(DISTINCT s.observation ORDER BY s.observation) AS observations,
             max(s.signal_to_noise) AS max_snr, max(s.exposure_time) AS max_exposure_time
      FROM dr_spectra s
      JOIN dr_targets t ON t.tag = s.tag AND t.target_name = s.target_name
      WHERE s.tag = o.tag AND t.object_id = o.object_id AND s.program_slug = ANY (v_progs)
    ) agg ON true
    WHERE o.tag = p_tag AND o.evidence_programs && v_progs
      AND (p_after IS NULL OR o.object_name > p_after)
    ORDER BY o.object_name
    LIMIT p_limit;

  ELSIF p_stream = 'spectra' THEN
    RETURN QUERY
    SELECT s.spectrum_name,
           jsonb_build_object(
             'spectrum_id', s.spectrum_id, 'spectrum_name', s.spectrum_name, 'target_name', s.target_name,
             'object_name', o.object_name, 'object_id', o.object_id,
             'grating', s.grating, 'filter', s.filter, 'fits_path', s.fits_path,
             'file_hash', s.file_hash, 'science_hash', s.science_hash, 'file_size', s.file_size,
             'signal_to_noise', s.signal_to_noise, 'exposure_time', s.exposure_time,
             'cfpipe_version', s.cfpipe_version, 'crds_context', s.crds_context,
             'jwst_version', s.jwst_version, 'date_obs', s.date_obs, 'reduced_at', s.reduced_at,
             'redshift_auto', s.redshift_auto, 'chi2_min', s.chi2_min, 'confidence', s.confidence,
             'has_mbkg_spectrum', s.has_mbkg_spectrum, 'mbkg_preferred', s.mbkg_preferred,
             'mbkg_reason', s.mbkg_reason, 'n_exp', s.n_exp, 'n_exp_bkg', s.n_exp_bkg,
             'dq_flags', s.dq_flags, 'program_slug', s.program_slug, 'observation', s.observation,
             -- the frozen target's field: an objectless spectrum has no object row
             'field', COALESCE(t.field, o.field))
    FROM dr_spectra s
    LEFT JOIN dr_targets t ON t.tag = s.tag AND t.target_name = s.target_name
    LEFT JOIN dr_objects o ON o.tag = s.tag AND o.object_id = t.object_id
    WHERE s.tag = p_tag AND s.program_slug = ANY (v_progs)
      AND (p_after IS NULL OR s.spectrum_name > p_after)
    ORDER BY s.spectrum_name
    LIMIT p_limit;

  ELSIF p_stream = 'line_fits' THEN
    RETURN QUERY
    SELECT f.spectrum_id::text,
           jsonb_build_object(
             'spectrum_id', f.spectrum_id, 'spectrum_name', s.spectrum_name,
             -- target / grating / program / observation of the FROZEN spectrum,
             -- not the fit's denormalized copies (stale after a correction)
             'target_name', s.target_name, 'grating', s.grating,
             'program_slug', s.program_slug, 'observation', s.observation,
             'fit_object_name', f.fit_object_name, 'object_version', f.object_version,
             'z_used', f.z_used, 'z_source', f.z_source, 'z_quality', f.z_quality,
             'z_fit', f.z_fit, 'z_fit_err', f.z_fit_err, 'dv', f.dv, 'dv_err', f.dv_err,
             'sigma_v', f.sigma_v, 'sigma_v_err', f.sigma_v_err, 'kin_source', f.kin_source,
             'n_lines', f.n_lines, 'n_detected', f.n_detected, 'n_broad', f.n_broad,
             'chi2', f.chi2, 'dof', f.dof, 'lines', public.lines_jsonb_of(f.spectrum_id, p_tag), 'fit_version', f.fit_version,
             'cfpipe_version', f.cfpipe_version, 'f_lsf', f.f_lsf,
             'spectrum_hash', f.spectrum_hash, 'spectrum_science_hash', f.spectrum_science_hash,
             'fitted_at', f.fitted_at, 'stale_redshift', f.stale_redshift, 'stale_spectrum', f.stale_spectrum)
    FROM dr_line_fits f
    JOIN dr_spectra s ON s.tag = f.tag AND s.spectrum_id = f.spectrum_id
    WHERE f.tag = p_tag AND s.program_slug = ANY (v_progs)
      AND (p_after IS NULL OR f.spectrum_id > p_after::integer)
    ORDER BY f.spectrum_id
    LIMIT p_limit;

  ELSIF p_stream = 'manifest' THEN
    RETURN QUERY
    SELECT m.storage_key,
           jsonb_build_object(
             'storage_key', m.storage_key, 'component', m.component,
             'program_slug', m.program_slug, 'field', m.field, 'product_type', m.product_type,
             'spectrum_name', m.spectrum_name, 'backend', m.backend, 'bucket', m.bucket,
             'content_hash', m.content_hash, 'science_hash', m.science_hash,
             'size_bytes', m.size_bytes, 'archive_key', m.archive_key,
             'byte_state', m.byte_state, 'stamped_hash', m.stamped_hash,
             'delivered_hash', m.delivered_hash, 'delivered_size_bytes', m.delivered_size_bytes)
           -- a mosaic's file also says which mosaics it is (the release's
           -- mosaics table is built from these). Usually one; an epoch that
           -- is the full mosaic under another name is a second row on the
           -- same file, so this is a list, in a fixed order.
           || COALESCE((SELECT jsonb_build_object('mosaics', jsonb_agg(jsonb_build_object(
                                 'instrument', i.instrument, 'tile', i.tile, 'filter', i.filter,
                                 'pixel_scale', i.pixel_scale, 'extension', i.extension, 'epoch', i.epoch)
                               ORDER BY i.instrument, i.tile, i.filter, i.pixel_scale, i.extension, i.epoch NULLS FIRST))
                        FROM dr_mosaics i WHERE i.tag = m.tag AND i.file_path = m.storage_key
                        HAVING count(*) > 0), '{}'::jsonb)
    FROM dr_manifest m
    WHERE m.tag = p_tag
      -- 'public': the files of the public programs (component files stay their own)
      AND CASE WHEN p_partition = 'public' THEN m.program_slug = ANY (v_progs)
               ELSE COALESCE(m.program_slug, m.component) = p_partition END
      AND (p_after IS NULL OR m.storage_key > p_after)
    ORDER BY m.storage_key
    LIMIT p_limit;

  ELSE
    RAISE EXCEPTION 'unknown export stream % (objects, spectra, line_fits, manifest)', p_stream;
  END IF;
END;
$function$;

CREATE OR REPLACE FUNCTION public.dr_freeze_job (
  p_tag text
)
  RETURNS void
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '900s'
  SET lock_timeout TO '30s'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
  comp record;
  v_t0 timestamptz := clock_timestamp();
  v_n_spectra bigint; v_n_objects bigint; v_n_lines bigint; v_n_manifest bigint;
  v_n_targets bigint; v_n_slines bigint; v_n_nircam bigint; v_n_fields bigint;
  v_n_programs bigint; v_n_observations bigint; v_n_shutters bigint;
  v_mismatch bigint;
  v_xmin bigint;
  v_missing text;
  v_err text;
  v_totals jsonb;
BEGIN
  -- Only the cron runner / seed (postgres) or an admin / service caller.
  IF NOT (session_user = 'postgres' OR current_user = 'postgres'
          OR COALESCE(auth.role(), '') = 'service_role'
          OR (SELECT public.is_admin())) THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  -- The one-shot cron job is a `5 seconds` schedule (dr_enqueue_freeze): drop
  -- it FIRST so whatever this run does, the commit removes the job. A wrong
  -- state is reported and returns (never raised: a raise would roll the
  -- unschedule back and the job would fire again every 5 s).
  PERFORM dr_cron_unschedule(p_tag);
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN
    RAISE NOTICE 'dr_freeze_job: no release %', p_tag;
    RETURN;
  END IF;
  IF r.state <> 'freezing' THEN
    RAISE NOTICE 'dr_freeze_job: release % is in state % (expected freezing); nothing done', p_tag, r.state;
    RETURN;
  END IF;

  -- Interlock with begin_deploy_scope (which takes the same lock and refuses
  -- while a release is `freezing`): held for the whole transaction, so no
  -- deploy begins between here and the commit. A lease taken between the
  -- enqueue and this run (the pg_cron delay) fails the attempt cleanly.
  PERFORM pg_advisory_xact_lock(hashtext('campfire.dr_freeze'));

  -- Two documented behaviours (P6b-1 validation), by design:
  --  (a) a statement_timeout armed by the CALLER before this call (the
  --      authenticated role's 8 s on the inline path) cancels the statement
  --      regardless of this function's own SET; a cancel landing before the
  --      protected block below leaves the row `freezing` (purge / re-enqueue
  --      recovers it). The pg_cron path runs with the function's settings.
  --  (b) a failed re-freeze of an already-frozen, unpublished tag rolls back
  --      its own leading DELETEs with the rest of the block, so the previous
  --      snapshot stays in place under a `failed` row until the next
  --      re-freeze or purge.

  BEGIN
    IF EXISTS (SELECT 1 FROM deploy_scope_state d
                WHERE d.in_progress_since IS NOT NULL
                  AND COALESCE(d.heartbeat_at, d.in_progress_since) >= now() - deploy_lease_ttl()) THEN
      RAISE EXCEPTION 'a deploy started after the freeze was enqueued (live deploy lease); re-run the freeze when it has finished';
    END IF;
    SELECT * INTO comp FROM dr_parse_components(r.components);

    -- A release publishes each object's redshift and grade as they stand, so
    -- an object whose spectra changed after its last inspection is inspected
    -- again first: the freeze refuses while any object with a public spectrum
    -- is badged needs-review. (The release tables carry no such column.)
    IF comp.nirspec THEN
      SELECT count(*) INTO v_mismatch
      FROM objects o
      WHERE o.is_active AND o.needs_review
        AND EXISTS (SELECT 1 FROM targets t JOIN spectra s ON s.target_name = t.target_name
                    WHERE t.object_id = o.object_id AND s.deploy_status = 'published' AND s.is_public);
      IF v_mismatch > 0 THEN
        RAISE EXCEPTION '% object(s) with a public spectrum need review; inspect them and re-run the freeze', v_mismatch;
      END IF;
    END IF;

    -- Partial rows of a previous attempt under this tag. The release page
    -- document's assets (component 'page', written by dr_page_set, P6b-3) are
    -- authored independently of the catalog freeze and survive a re-freeze.
    DELETE FROM dr_manifest         WHERE tag = p_tag AND component <> 'page';
    DELETE FROM dr_lines   WHERE tag = p_tag;
    DELETE FROM dr_line_fits        WHERE tag = p_tag;
    DELETE FROM dr_spectra          WHERE tag = p_tag;
    DELETE FROM dr_targets          WHERE tag = p_tag;
    DELETE FROM dr_objects          WHERE tag = p_tag;
    DELETE FROM dr_mosaics    WHERE tag = p_tag;
    DELETE FROM dr_fields           WHERE tag = p_tag;
    DELETE FROM dr_programs         WHERE tag = p_tag;
    DELETE FROM dr_observations     WHERE tag = p_tag;
    DELETE FROM dr_shutters         WHERE tag = p_tag;
    DELETE FROM dr_filter_options   WHERE tag = p_tag;
    DELETE FROM dr_exports          WHERE tag = p_tag;
    DELETE FROM dr_release_totals   WHERE tag = p_tag;

    -- ONE statement: every sub-statement sees the same snapshot. Every
    -- frozen catalog table is `tag` + the live row verbatim (P6b), copied
    -- column BY NAME (never `x.*`: the physical column order of a live table
    -- is whatever its migrations left, and two same-typed columns swapped
    -- would copy silently); check_dr_parity.sql keeps the three lists -- the
    -- live table, the frozen table and these INSERTs -- in step. A release
    -- carries no photometry: the cross-matches and their bands, and the
    -- objects' photometry columns (photo_z, its errors, has_photometry), are
    -- not frozen (the photometry is not CAMPFIRE's own product).
    WITH
    pub AS MATERIALIZED (
      -- Published spectra (nirspec component) with the active object they
      -- roll up to (NULL while a target has no active object).
      SELECT s.spectrum_id, s.spectrum_name, s.program_slug, s.observation, s.target_name,
             t.field AS target_field, o.object_id AS obj_id, s.file_hash, s.science_hash,
             s.exposure_time, s.redshift_auto
      FROM spectra s
      JOIN targets t ON t.target_name = s.target_name
      LEFT JOIN objects o ON o.object_id = t.object_id AND o.is_active
      WHERE comp.nirspec AND s.deploy_status = 'published'
    ),
    ev AS (
      -- Evidence programs per object: the programs of its published members
      -- (what the exports partition on; the live `programs` array may name a
      -- program whose only member here is a draft).
      SELECT p.obj_id, array_agg(DISTINCT p.program_slug ORDER BY p.program_slug) AS programs
      FROM pub p WHERE p.obj_id IS NOT NULL GROUP BY p.obj_id
    ),
    -- The spectrum an automatic redshift is taken from is the live column
    -- (objects.redshift_auto_spectrum_id, set by compute_object_redshift_auto),
    -- copied like every other. Counted, not corrected: the frozen objects
    -- whose automatic redshift is not the automatic redshift of one of their
    -- own published spectra named by that column (the spectrum is a draft or
    -- revoked, the value is older than the spectrum's, or no spectrum is named).
    mism AS (
      SELECT count(*) AS n
      FROM objects o JOIN ev ON ev.obj_id = o.object_id
      WHERE o.redshift_auto IS NOT NULL
        AND NOT EXISTS (SELECT 1 FROM pub p
                        WHERE p.spectrum_id = o.redshift_auto_spectrum_id AND p.obj_id = o.object_id
                          AND p.redshift_auto = o.redshift_auto)
    ),
    ins_spectra AS (
      INSERT INTO dr_spectra (tag, spectrum_id, grating, fits_path, signal_to_noise, created_at, updated_at, target_name, thumbnail_svg_fnu, thumbnail_svg_flambda, file_hash, science_hash, file_size, exposure_time, crds_context, jwst_version, cfpipe_version, date_obs, reduced_at, redshift_auto, chi2_min, confidence, has_mbkg_spectrum, mbkg_preferred, mbkg_reason, n_exp, n_exp_bkg, dq_flags, deploy_status, program_slug, observation, spectrum_name, search_text, is_public, filter)
      SELECT p_tag, s.spectrum_id, s.grating, s.fits_path, s.signal_to_noise, s.created_at, s.updated_at, s.target_name, s.thumbnail_svg_fnu, s.thumbnail_svg_flambda, s.file_hash, s.science_hash, s.file_size, s.exposure_time, s.crds_context, s.jwst_version, s.cfpipe_version, s.date_obs, s.reduced_at, s.redshift_auto, s.chi2_min, s.confidence, s.has_mbkg_spectrum, s.mbkg_preferred, s.mbkg_reason, s.n_exp, s.n_exp_bkg, s.dq_flags, s.deploy_status, s.program_slug, s.observation, s.spectrum_name, s.search_text, s.is_public, s.filter
      FROM spectra s JOIN pub p ON p.spectrum_id = s.spectrum_id
      RETURNING 1
    ),
    ins_targets AS (
      INSERT INTO dr_targets (tag, target_id, target_name, field, ra, dec, created_at, updated_at, max_snr, max_exposure_time, program_slug, observation, object_id, has_published_spectrum, is_public)
      SELECT p_tag, t.target_id, t.target_name, t.field, t.ra, t.dec, t.created_at, t.updated_at, t.max_snr, t.max_exposure_time, t.program_slug, t.observation, t.object_id, t.has_published_spectrum, t.is_public
      FROM targets t
      WHERE EXISTS (SELECT 1 FROM pub p WHERE p.target_name = t.target_name)
      RETURNING 1
    ),
    ins_objects AS (
      -- the active objects with a published member; verbatim row (less the
      -- photometry columns) + extras
      INSERT INTO dr_objects (tag, object_id, object_name, field, ra, dec, created_at, n_targets, n_spectra, programs, gratings, observations, max_snr, max_exposure_time, updated_at, redshift_auto, redshift_inspected, redshift_quality, inspected_used_auto, redshift, last_inspected_at, last_inspected_by_uuid, last_inspected_by, last_data_change_at, reviewed_spectrum_ids, needs_review, version, is_active, has_published_spectrum, search_text, is_public, evidence_programs, redshift_auto_spectrum_id)
      SELECT p_tag, o.object_id, o.object_name, o.field, o.ra, o.dec, o.created_at, o.n_targets, o.n_spectra, o.programs, o.gratings, o.observations, o.max_snr, o.max_exposure_time, o.updated_at, o.redshift_auto, o.redshift_inspected, o.redshift_quality, o.inspected_used_auto, o.redshift, o.last_inspected_at, o.last_inspected_by_uuid, o.last_inspected_by, o.last_data_change_at, o.reviewed_spectrum_ids, o.needs_review, o.version, o.is_active, o.has_published_spectrum, o.search_text, o.is_public,
             ev.programs, o.redshift_auto_spectrum_id
      FROM objects o
      JOIN ev ON ev.obj_id = o.object_id
      RETURNING 1
    ),
    ins_lines AS (
      INSERT INTO dr_line_fits (tag, spectrum_id, grating, program_slug, observation, z_used, z_source, z_quality, fit_object_name, object_version, z_fit, z_fit_err, dv, dv_err, sigma_v, sigma_v_err, kin_source, n_lines, n_detected, n_broad, chi2, dof, fit_version, cfpipe_version, f_lsf, spectrum_hash, spectrum_science_hash, fitted_at, created_at, updated_at, stale_redshift, stale_spectrum)
      SELECT p_tag, f.spectrum_id, f.grating, f.program_slug, f.observation, f.z_used, f.z_source, f.z_quality, f.fit_object_name, f.object_version, f.z_fit, f.z_fit_err, f.dv, f.dv_err, f.sigma_v, f.sigma_v_err, f.kin_source, f.n_lines, f.n_detected, f.n_broad, f.chi2, f.dof, f.fit_version, f.cfpipe_version, f.f_lsf, f.spectrum_hash, f.spectrum_science_hash, f.fitted_at, f.created_at, f.updated_at,
             -- stale_redshift is the live, trigger-maintained column since phase 2a
             -- (copied like every other live column); stale_spectrum is still
             -- evaluated in this snapshot
             f.stale_redshift,
             line_fit_stale_spectrum(p.file_hash, p.science_hash, f.spectrum_hash, f.spectrum_science_hash)
      FROM line_fits f
      JOIN pub p ON p.spectrum_id = f.spectrum_id
      LEFT JOIN objects o ON o.object_id = p.obj_id
      RETURNING 1
    ),
    ins_slines AS (
      INSERT INTO dr_lines (tag, spectrum_id, line, component, wave_rest, flux, flux_err, snr, ew_rest, ew_rest_err, flags, blend_into, object_id, label, wave_obs, cont, cont_err, dv, dv_err, sigma_v, sigma_v_err, sigma_lsf_kms, complex, chi2, dof, npix, tied_to, members)
      SELECT p_tag, l.spectrum_id, l.line, l.component, l.wave_rest, l.flux, l.flux_err, l.snr, l.ew_rest, l.ew_rest_err, l.flags, l.blend_into, l.object_id, l.label, l.wave_obs, l.cont, l.cont_err, l.dv, l.dv_err, l.sigma_v, l.sigma_v_err, l.sigma_lsf_kms, l.complex, l.chi2, l.dof, l.npix, l.tied_to, l.members
      FROM lines l JOIN pub p ON p.spectrum_id = l.spectrum_id
      RETURNING 1
    ),
    ins_nircam AS (
      INSERT INTO dr_mosaics (tag, mosaic_id, field, tile, filter, pixel_scale, extension, epoch, file_path, created_at, file_size, deploy_status, deployment_id, instrument)
      SELECT p_tag, ni.mosaic_id, ni.field, ni.tile, ni.filter, ni.pixel_scale, ni.extension, ni.epoch, ni.file_path, ni.created_at, ni.file_size, ni.deploy_status, ni.deployment_id, ni.instrument
      FROM mosaics ni
      -- one instrument's mosaics per component: `nircam/<field>` never takes
      -- the field's HST mosaics, which are `acswfc/<field>` / `wfc3ir/<field>`
      WHERE ni.deploy_status = 'published' AND ni.field = ANY (comp.fields)
        AND (ni.instrument || '/' || ni.field) = ANY (comp.imaging)
      RETURNING 1
    ),
    ins_fields AS (
      -- the NIRCam components and the fields of the frozen targets
      INSERT INTO dr_fields (tag, field, display_name, filters, tiles, fiducial_tiles, epochs, programs, jwst_program_ids, file_globs, center_ra, center_dec, config, coverage_area_arcmin2, coverage_area_deg2, expmap_pixel_scale_arcsec, instrument_coverage, latest_deployment_id, created_at, config_hash, config_updated_at, retired_at)
      SELECT p_tag, f.field, f.display_name, f.filters, f.tiles, f.fiducial_tiles, f.epochs, f.programs, f.jwst_program_ids, f.file_globs, f.center_ra, f.center_dec, f.config, f.coverage_area_arcmin2, f.coverage_area_deg2, f.expmap_pixel_scale_arcsec, f.instrument_coverage, f.latest_deployment_id, f.created_at, f.config_hash, f.config_updated_at, f.retired_at
      FROM fields f
      WHERE f.field = ANY (comp.fields)
         OR EXISTS (SELECT 1 FROM pub p WHERE p.target_field = f.field)
      RETURNING 1
    ),
    -- The records a spectroscopy release's programs, observations, pointings
    -- and shutters tables (and its snapshot) are built from: the programs
    -- and observations of the frozen spectra, and the slit apertures of
    -- their targets (shutters.target_name is the target's name).
    ins_programs AS (
      INSERT INTO dr_programs (tag, program_slug, program_name, pi_name, description, cycle, is_public, created_at, config, config_hash, config_updated_at, retired_at)
      SELECT p_tag, g.program_slug, g.program_name, g.pi_name, g.description, g.cycle, g.is_public, g.created_at, g.config, g.config_hash, g.config_updated_at, g.retired_at
      FROM programs g
      WHERE EXISTS (SELECT 1 FROM pub p WHERE p.program_slug = g.program_slug)
      RETURNING 1
    ),
    ins_observations AS (
      INSERT INTO dr_observations (tag, observation, program_slug, jwst_program_id, field, created_at, latest_deployment_id, file_globs, gratings, data_subdir, pointings, config, config_hash, config_updated_at, retired_at)
      SELECT p_tag, ob.observation, ob.program_slug, ob.jwst_program_id, ob.field, ob.created_at, ob.latest_deployment_id, ob.file_globs, ob.gratings, ob.data_subdir, ob.pointings, ob.config, ob.config_hash, ob.config_updated_at, ob.retired_at
      FROM observations ob
      WHERE EXISTS (SELECT 1 FROM pub p WHERE p.observation = ob.observation)
      RETURNING 1
    ),
    ins_shutters AS (
      INSERT INTO dr_shutters (tag, shutter_id, field, observation, target_name, source_id, ra, dec, position_angle, shutter_idx, dither_id, shutter_state, aperture_name, aperture_width_arcsec, aperture_height_arcsec, created_at, has_published_spectrum)
      SELECT p_tag, sh.shutter_id, sh.field, sh.observation, sh.target_name, sh.source_id, sh.ra, sh.dec, sh.position_angle, sh.shutter_idx, sh.dither_id, sh.shutter_state, sh.aperture_name, sh.aperture_width_arcsec, sh.aperture_height_arcsec, sh.created_at, sh.has_published_spectrum
      FROM shutters sh
      WHERE EXISTS (SELECT 1 FROM pub p WHERE p.target_name = sh.target_name)
      RETURNING 1
    ),
    ins_members AS (
      INSERT INTO dr_manifest (tag, storage_key, component, program_slug, field, product_type,
                              spectrum_name, backend, bucket, content_hash, science_hash, size_bytes,
                              registry_id)
      -- NIRSpec finals + the sidecars registered with a spectrum_name, joined
      -- FROM the published spectra.
      SELECT p_tag, so.storage_key, 'nirspec', p.program_slug, NULL, so.product_type,
             p.spectrum_name, so.backend, so.bucket, so.content_hash, so.science_hash,
             so.size_bytes, so.id
      FROM pub p
      JOIN storage_objects so ON so.spectrum_name = p.spectrum_name
      -- members are the OSN data-bucket rows (where every data product lives
      -- and what the byte pass archives): a legacy R2 twin of the same key is
      -- never picked by plan order (Codex on #599)
      WHERE so.root = 'live' AND so.status = 'active' AND so.backend = 'osn' AND so.bucket = 'data'
        AND so.product_type IN ('nirspec_spec', 'spectrum_json', 'spectrum_1d_json',
                                'spectrum_mbkg_json', 'zfit', 'nirspec_lines', 'nirspec_lines_json')
      UNION ALL
      -- The zfit / line-fit sidecars deploy registered WITHOUT a spectrum_name
      -- (every zfit, nirspec_lines and nirspec_lines_json row in production on
      -- 2026-10-12): the layout puts them next to the spectrum under the same
      -- base name (<base>_spec.fits -> <base>_zfit.json, _lines.fits,
      -- _lines.json), so derive the key from the spectrum's registry row.
      SELECT p_tag, so.storage_key, 'nirspec', c.program_slug, NULL, so.product_type,
             c.spectrum_name, so.backend, so.bucket, so.content_hash, so.science_hash,
             so.size_bytes, so.id
      FROM (
        SELECT p.spectrum_name, p.program_slug, p.observation,
               regexp_replace(spec.storage_key, '_spec\.fits$', '') || sfx AS key
        FROM pub p
        JOIN storage_objects spec ON spec.spectrum_name = p.spectrum_name
                                 AND spec.product_type = 'nirspec_spec'
                                 AND spec.root = 'live' AND spec.status = 'active'
                                 AND spec.backend = 'osn' AND spec.bucket = 'data'
        CROSS JOIN unnest(ARRAY['_zfit.json', '_lines.fits', '_lines.json']) AS sfx
      ) c
      JOIN storage_objects so ON so.storage_key = c.key
      WHERE so.spectrum_name IS NULL AND so.root = 'live' AND so.status = 'active'
        AND so.backend = 'osn' AND so.bucket = 'data'
        AND so.product_type IN ('zfit', 'nirspec_lines', 'nirspec_lines_json')
        AND so.observation IS NOT DISTINCT FROM c.observation
      UNION ALL
      -- Published mosaics of each imaging component (<instrument>/<field>),
      -- joined FROM mosaics.
      SELECT p_tag, so.storage_key, ni.instrument || '/' || ni.field, NULL, ni.field, so.product_type,
             NULL, so.backend, so.bucket, so.content_hash, so.science_hash, so.size_bytes, so.id
      FROM mosaics ni
      JOIN storage_objects so ON so.storage_key = ni.file_path
      WHERE ni.deploy_status = 'published' AND ni.field = ANY (comp.fields)
        AND (ni.instrument || '/' || ni.field) = ANY (comp.imaging)
        AND so.root = 'live' AND so.status = 'active' AND so.backend = 'osn' AND so.bucket = 'data'
        -- the bytes of the PUBLISHED deployment: `campfire push --field` can
        -- register a replacement mosaic (deployment_id NULL) before the deploy
        -- that publishes it; that row must not be frozen under the old image
        -- (the post-freeze check then fails the freeze; Codex on #599). Plain
        -- equality: a NULL on either side (a legacy image row, an unattached
        -- push) proves nothing, so it is not frozen and the freeze fails
        -- loudly instead (production: no published image or live mosaic row
        -- has a NULL deployment, 2026-10-13).
        AND so.deployment_id = ni.deployment_id
      UNION ALL
      -- Field-level products of each imaging component (P6b-3): exposure
      -- maps and their renders, the layout plot, mosaic thumbnails and
      -- quick-looks -- what the field page shows besides the mosaics -- plus
      -- each mosaic's manifest and the alignment catalog the field was
      -- reduced with (what the release was built from). Not tied
      -- to a deployment row (they are registered per field by push/deploy), so
      -- the active live registry rows are taken as they stand; archived by the
      -- byte pass like the mosaics (server-side copy, no stamp). The owning
      -- instrument is the product type's prefix (dr_field_product_types), so a
      -- component takes its own instrument's products only.
      SELECT p_tag, so.storage_key, split_part(so.product_type, '_', 1) || '/' || so.field, NULL, so.field, so.product_type,
             NULL, so.backend, so.bucket, so.content_hash, so.science_hash, so.size_bytes, so.id
      FROM storage_objects so
      WHERE so.field = ANY (comp.fields) AND so.root = 'live' AND so.status = 'active'
        AND so.backend = 'osn' AND so.bucket = 'data'
        AND so.product_type = ANY (public.dr_field_product_types())
        AND (split_part(so.product_type, '_', 1) || '/' || so.field) = ANY (comp.imaging)
        -- the live storage gate shows field-level rows through their
        -- deployment's status: a --draft redeploy registers active rows under
        -- its draft deployment, and those must not be frozen into the open
        -- nircam/<field> partition (P6b-3 review)
        AND so.deployment_id IS NOT NULL
        AND EXISTS (SELECT 1 FROM deployments d
                    WHERE d.id = so.deployment_id AND d.field = so.field AND d.status = 'published')
      ON CONFLICT (tag, storage_key) DO NOTHING
      RETURNING 1
    )
    SELECT (SELECT count(*) FROM ins_spectra), (SELECT count(*) FROM ins_objects),
           (SELECT count(*) FROM ins_lines),
           (SELECT count(*) FROM ins_members),
           (SELECT count(*) FROM ins_targets), (SELECT count(*) FROM ins_slines),
           (SELECT count(*) FROM ins_nircam),
           (SELECT count(*) FROM ins_fields), (SELECT n FROM mism),
           pg_snapshot_xmin(pg_current_snapshot())::text::bigint,
           (SELECT count(*) FROM ins_programs), (SELECT count(*) FROM ins_observations),
           (SELECT count(*) FROM ins_shutters)
      INTO v_n_spectra, v_n_objects, v_n_lines, v_n_manifest,
           v_n_targets, v_n_slines, v_n_nircam, v_n_fields, v_mismatch, v_xmin,
           v_n_programs, v_n_observations, v_n_shutters;

    -- The dropdown options of the release: the mv_filter_options query over
    -- the frozen rows (same transaction; reads the frozen tables only), less
    -- the photometry bands.
    INSERT INTO dr_filter_options (tag, id, fields, observations, gratings)
    SELECT p_tag, 1,
      ARRAY(SELECT DISTINCT t.field FROM dr_targets t
            WHERE t.tag = p_tag AND t.has_published_spectrum ORDER BY t.field),
      ARRAY(SELECT DISTINCT t.observation FROM dr_targets t
            WHERE t.tag = p_tag AND t.observation IS NOT NULL AND t.has_published_spectrum ORDER BY t.observation),
      ARRAY(SELECT DISTINCT sp.grating FROM dr_spectra sp
            WHERE sp.tag = p_tag AND sp.deploy_status = 'published' ORDER BY sp.grating);

    -- Every published mosaic of a selected imaging component must have become
    -- a member: a mosaic without an active registry row would otherwise be
    -- dropped with no trace. Raising here rolls the inserts back and records
    -- the release as failed (Codex on #599).
    SELECT string_agg(ni.file_path, ', ' ORDER BY ni.file_path) INTO v_missing
    FROM mosaics ni
    WHERE ni.deploy_status = 'published' AND ni.field = ANY (comp.fields)
      AND (ni.instrument || '/' || ni.field) = ANY (comp.imaging)
      AND NOT EXISTS (SELECT 1 FROM dr_manifest m WHERE m.tag = p_tag AND m.storage_key = ni.file_path);
    IF v_missing IS NOT NULL THEN
      RAISE EXCEPTION 'published mosaics without an active registry row of their deployment (finish or redo the field deploy, or leave the field out): %',
        left(v_missing, 1500);
    END IF;
    -- Likewise every published-deployment field product of a selected field (same predicate
    -- as the insert; guards a future edit of either side, not a data state).
    SELECT string_agg(so.storage_key, ', ' ORDER BY so.storage_key) INTO v_missing
    FROM storage_objects so
    WHERE so.field = ANY (comp.fields) AND so.root = 'live' AND so.status = 'active'
      AND so.backend = 'osn' AND so.bucket = 'data'
      AND so.product_type = ANY (public.dr_field_product_types())
      AND (split_part(so.product_type, '_', 1) || '/' || so.field) = ANY (comp.imaging)
      AND so.deployment_id IS NOT NULL
      AND EXISTS (SELECT 1 FROM deployments d
                  WHERE d.id = so.deployment_id AND d.field = so.field AND d.status = 'published')
      AND NOT EXISTS (SELECT 1 FROM dr_manifest m WHERE m.tag = p_tag AND m.storage_key = so.storage_key);
    IF v_missing IS NOT NULL THEN
      RAISE EXCEPTION 'active field products that did not become members: %', left(v_missing, 1500);
    END IF;
    -- Likewise every frozen spectrum needs its final FITS as a member (a
    -- --supabase-only deploy or registry drift would leave a catalogued
    -- spectrum the byte pass can never archive).
    SELECT string_agg(d.spectrum_name, ', ' ORDER BY d.spectrum_name) INTO v_missing
    FROM dr_spectra d
    WHERE d.tag = p_tag
      AND NOT EXISTS (SELECT 1 FROM dr_manifest m
                      WHERE m.tag = p_tag AND m.spectrum_name = d.spectrum_name AND m.product_type = 'nirspec_spec'
                        -- the SAME bytes the catalog row describes: a --supabase-only
                        -- redeploy leaves the old registry row active (Codex on #599)
                        AND (d.file_hash IS NULL OR m.content_hash = d.file_hash));
    IF v_missing IS NOT NULL THEN
      RAISE EXCEPTION 'published spectra without an active registered final of the same file hash (redeploy them): %',
        left(v_missing, 1500);
    END IF;
    -- ...the nirspec component must freeze at least one spectrum (everything
    -- still draft or revoked would list it with nothing behind it; Codex on #599)...
    IF comp.nirspec AND v_n_spectra = 0 THEN
      RAISE EXCEPTION 'the nirspec component froze no spectra (nothing is published)';
    END IF;

    -- Every frozen program, proprietary ones included: the totals. Admins
    -- read them from dr_release_totals; the release row gets what describes
    -- its public data only.
    v_totals := jsonb_build_object(
             'spectra', v_n_spectra, 'objects', v_n_objects, 'line_fits', v_n_lines,
             'manifest', v_n_manifest,
             'targets', v_n_targets, 'spectrum_lines', v_n_slines,
             'mosaics', v_n_nircam, 'fields', v_n_fields,
             'frozen_programs', v_n_programs, 'frozen_observations', v_n_observations, 'shutters', v_n_shutters,
             -- objects whose automatic redshift is not that of a frozen
             -- spectrum of theirs named by redshift_auto_spectrum_id
             -- (informational; the row keeps the live values)
             'redshift_auto_mismatch', v_mismatch,
             -- per product type, so a shortfall (e.g. sidecars whose registry
             -- row did not match the key) shows at freeze time, not in the
             -- byte pass
             -- (the release page document's assets, component 'page', are not
             -- catalog members: left out of every manifest statistic)
             'manifest_by_type', (SELECT COALESCE(jsonb_object_agg(t.product_type, t.n), '{}'::jsonb)
                                 FROM (SELECT m.product_type, count(*) AS n FROM dr_manifest m
                                       WHERE m.tag = p_tag AND m.component <> 'page' GROUP BY m.product_type) t),
             -- 'nircam_fields' keeps its meaning (the fields with a nircam/
             -- component); 'imaging_components' lists every imaging component
             -- of the release, HST instruments included
             'nircam_fields', (SELECT COALESCE(jsonb_agg(substr(c, 8) ORDER BY c), '[]'::jsonb)
                               FROM unnest(comp.imaging) c WHERE c LIKE 'nircam/%'),
             'imaging_components', to_jsonb(comp.imaging),
             -- per component (nirspec | <instrument>/<field>): file
             -- count and byte volume, the numbers the /releases pages show
             -- (P6a) without aggregating the manifest at read time
             'by_component', (SELECT COALESCE(jsonb_object_agg(t.component,
                                       jsonb_build_object('files', t.n, 'bytes', t.b)
                                       -- <instrument>/<field>: how many of the files are the mosaics themselves
                                       || CASE WHEN split_part(t.component, '/', 1) IN ('nircam', 'miri', 'acswfc', 'wfc3ir') THEN jsonb_build_object('mosaics', t.n_mosaics) ELSE '{}'::jsonb END
                                       -- <instrument>/<field>: that instrument's deploy-time sky coverage of the field
                                       || COALESCE((SELECT jsonb_build_object('area_arcmin2', (c.cov ->> 'area_arcmin2')::double precision)
                                                    FROM fields f,
                                                         LATERAL (SELECT public.field_coverage(f.instrument_coverage, f.coverage_area_arcmin2,
                                                                                               f.coverage_area_deg2, f.expmap_pixel_scale_arcsec)
                                                                         -> split_part(t.component, '/', 1) AS cov) c
                                                    WHERE split_part(t.component, '/', 1) IN ('nircam', 'miri', 'acswfc', 'wfc3ir')
                                                      AND t.component = split_part(t.component, '/', 1) || '/' || f.field
                                                      AND c.cov ->> 'area_arcmin2' IS NOT NULL),
                                                   '{}'::jsonb)
                                       -- <instrument>/<field>: the software that instrument's latest
                                       -- published deploy of the field was reduced with (the
                                       -- deployments log is live-only, so a release view reads it
                                       -- from here)
                                       || COALESCE((SELECT jsonb_strip_nulls(jsonb_build_object(
                                                             'cfpipe_version', d.cfpipe_version,
                                                             'jwst_version', d.jwst_version,
                                                             'crds_context', d.crds_context))
                                                    FROM deployments d
                                                    WHERE t.component = d.instrument || '/' || d.field AND d.status = 'published'
                                                    ORDER BY d.deployed_at DESC, d.id DESC LIMIT 1),
                                                   '{}'::jsonb)), '{}'::jsonb)
                              FROM (SELECT m.component, count(*) AS n, COALESCE(sum(m.size_bytes), 0) AS b,
                                           count(*) FILTER (WHERE m.product_type IN ('nircam_mosaic', 'miri_mosaic', 'acswfc_mosaic', 'wfc3ir_mosaic')) AS n_mosaics
                                    FROM dr_manifest m WHERE m.tag = p_tag AND m.component <> 'page' GROUP BY m.component) t),
             'nirspec_programs', (SELECT count(DISTINCT s.program_slug) FROM dr_spectra s WHERE s.tag = p_tag),
             -- The release as it is published and cited: its public programs
             -- (dr_public_programs). The numbers above count every frozen
             -- program, proprietary ones included: they are the totals, kept
             -- in dr_release_totals for admins. The release row is readable
             -- by everyone once published, so it gets the public numbers
             -- only (dr_release_counts_public, below).
             'public', (SELECT jsonb_build_object(
                          'programs', cardinality(pp.slugs),
                          'spectra', (SELECT count(*) FROM dr_spectra s WHERE s.tag = p_tag AND s.program_slug = ANY (pp.slugs)),
                          'objects', (SELECT count(*) FROM dr_objects o WHERE o.tag = p_tag AND o.evidence_programs && pp.slugs),
                          'bytes', (SELECT COALESCE(sum(m.size_bytes), 0) FROM dr_manifest m
                                    WHERE m.tag = p_tag AND m.component <> 'page' AND m.program_slug = ANY (pp.slugs)))
                        FROM (SELECT dr_public_programs(p_tag) AS slugs) pp),
             'nirspec_fields', (SELECT count(DISTINCT t.field) FROM dr_spectra s
                                JOIN dr_targets t ON t.tag = s.tag AND t.target_name = s.target_name
                                WHERE s.tag = p_tag));
    INSERT INTO dr_release_totals (tag, counts, public_programs) VALUES (p_tag, v_totals, dr_public_programs(p_tag))
    ON CONFLICT (tag) DO UPDATE SET counts = EXCLUDED.counts, public_programs = EXCLUDED.public_programs, updated_at = now();

    UPDATE dr_releases
       SET state = 'frozen',
           frozen_at = now(),
           -- The requester of THIS freeze (a refreeze by another admin is theirs).
           frozen_by = COALESCE(auth.uid(), r.freeze_requested_by, r.created_by),
           freeze_duration_ms = (extract(epoch FROM clock_timestamp() - v_t0) * 1000)::int,
           snapshot_xmin = v_xmin,
           counts = dr_release_counts_public(p_tag, v_totals),
           error = NULL,
           updated_at = now()
     WHERE tag = p_tag;

    -- Who the release is cited as, seeded once: the people whose deployments
    -- the frozen files came from, most files first. An admin edits the list
    -- (dr_set_authors); a list already there (edited, or from an earlier
    -- freeze of this tag) is kept.
    UPDATE dr_releases rel
       SET authors = (SELECT jsonb_agg(jsonb_build_object('name', a.name) ORDER BY a.n DESC, a.name)
                      FROM (SELECT up.full_name AS name, count(*) AS n
                            FROM dr_manifest m
                            JOIN storage_objects so ON so.id = m.registry_id
                            LEFT JOIN deployments d ON d.id = so.deployment_id
                            JOIN user_profiles up ON up.user_id = COALESCE(d.deployed_by, so.uploaded_by)
                            WHERE m.tag = p_tag AND m.component <> 'page' AND up.full_name <> ''
                            GROUP BY up.full_name) a)
     WHERE rel.tag = p_tag AND rel.authors IS NULL;

    -- Directly (log_deploy_event needs an auth uid; the cron runner has none).
    INSERT INTO deploy_events (actor, action, affected_count, metadata)
    VALUES (COALESCE(auth.uid(), r.freeze_requested_by, r.created_by), 'freeze', v_n_spectra::int,
            jsonb_build_object('dr_tag', p_tag, 'components', r.components,
                               'counts', jsonb_build_object('spectra', v_n_spectra, 'objects', v_n_objects,
                                 'line_fits', v_n_lines, 'manifest', v_n_manifest),
                               'duration_ms', (extract(epoch FROM clock_timestamp() - v_t0) * 1000)::int));
  EXCEPTION WHEN query_canceled OR OTHERS THEN
    -- query_canceled is listed explicitly: OTHERS does not include it, and a
    -- statement_timeout must leave the row in `failed` (not `freezing`
    -- forever) so the next attempt is not refused as "already freezing".
    GET STACKED DIAGNOSTICS v_err = MESSAGE_TEXT;
    -- The block's writes are rolled back; record the failure on the row.
    UPDATE dr_releases
       SET state = 'failed', error = left(v_err, 2000), updated_at = now()
     WHERE tag = p_tag;
  END;

  PERFORM dr_cron_unschedule(p_tag);
END;
$function$;

CREATE OR REPLACE FUNCTION public.enforce_spectra_dq_user_update_scope()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  AS $function$
BEGIN
    -- Service role (no JWT) and admins can write any column.
    IF auth.uid() IS NULL OR public.is_admin() THEN
        RETURN NEW;
    END IF;

    -- Non-admin users may only change dq_flags. updated_at is maintained
    -- by bump_spectra_updated_at; allow it through.
    IF OLD.grating IS DISTINCT FROM NEW.grating
       OR OLD.fits_path IS DISTINCT FROM NEW.fits_path
       OR OLD.signal_to_noise IS DISTINCT FROM NEW.signal_to_noise
       OR OLD.target_name IS DISTINCT FROM NEW.target_name
       OR OLD.thumbnail_svg_fnu IS DISTINCT FROM NEW.thumbnail_svg_fnu
       OR OLD.thumbnail_svg_flambda IS DISTINCT FROM NEW.thumbnail_svg_flambda
       OR OLD.file_hash IS DISTINCT FROM NEW.file_hash
       OR OLD.file_size IS DISTINCT FROM NEW.file_size
       OR OLD.exposure_time IS DISTINCT FROM NEW.exposure_time
       OR OLD.crds_context IS DISTINCT FROM NEW.crds_context
       OR OLD.jwst_version IS DISTINCT FROM NEW.jwst_version
       OR OLD.cfpipe_version IS DISTINCT FROM NEW.cfpipe_version
       OR OLD.date_obs IS DISTINCT FROM NEW.date_obs
       OR OLD.redshift_auto IS DISTINCT FROM NEW.redshift_auto
       -- zfit scalars on the row (perf T2-D2, #508): deploy / backfill only.
       OR OLD.chi2_min IS DISTINCT FROM NEW.chi2_min
       OR OLD.confidence IS DISTINCT FROM NEW.confidence
       -- master background (deploy only)
       OR OLD.has_mbkg_spectrum IS DISTINCT FROM NEW.has_mbkg_spectrum
       OR OLD.mbkg_preferred IS DISTINCT FROM NEW.mbkg_preferred
       OR OLD.mbkg_reason IS DISTINCT FROM NEW.mbkg_reason
       OR OLD.n_exp IS DISTINCT FROM NEW.n_exp
       OR OLD.n_exp_bkg IS DISTINCT FROM NEW.n_exp_bkg
       OR OLD.created_at IS DISTINCT FROM NEW.created_at
       OR OLD.program_slug IS DISTINCT FROM NEW.program_slug
       OR OLD.observation IS DISTINCT FROM NEW.observation
       OR OLD.is_public IS DISTINCT FROM NEW.is_public
       OR OLD.filter IS DISTINCT FROM NEW.filter
    THEN
        RAISE EXCEPTION 'Non-admin updates to spectra may only change dq_flags'
            USING ERRCODE = '42501';  -- insufficient_privilege
    END IF;

    RETURN NEW;
END;
$function$;

CREATE OR REPLACE FUNCTION public.get_program_exposures (
  p_program_slug text
)
  RETURNS TABLE (
    observation        text,
    exposure_root      text,
    detector           text,
    grating            text,
    filter             text,
    date_obs           text,
    exposure_time      double precision,
    readout_pattern    text,
    n_groups           integer,
    n_integrations     integer,
    dither_position    integer,
    n_dither_positions integer,
    mbkg_source        text
  )
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
  SELECT r.observation, r.exposure_root, r.detector, r.grating, r.filter,
         r.date_obs, r.exposure_time, r.readout_pattern,
         r.n_groups, r.n_integrations, r.dither_position,
         r.n_dither_positions, r.mbkg_source
  FROM public.nirspec_rate_exposures r
  JOIN public.observations o ON o.observation = r.observation
  WHERE o.program_slug = p_program_slug
    AND p_program_slug = ANY(public.accessible_program_slugs())
    AND (NOT public.is_link_account() OR r.observation = public.link_observation())
    AND (public.is_admin() OR public.link_sees_drafts()
         OR EXISTS (SELECT 1 FROM public.spectra s
                    WHERE s.observation = r.observation AND s.deploy_status = 'published'))
  ORDER BY r.observation, r.exposure_root, r.detector;
$function$;

REVOKE ALL ON FUNCTION "public"."get_program_exposures"(text) FROM PUBLIC, "anon";

ALTER TABLE "public"."nirspec_rate_exposures"
  ADD CONSTRAINT "nirspec_rate_exposures_mbkg_rate_source_check" CHECK ((mbkg_rate_source = ANY (ARRAY['combined'::text, 'exposure'::text])));

ALTER TABLE "public"."nirspec_rate_exposures"
  ADD CONSTRAINT "nirspec_rate_exposures_mbkg_source_check" CHECK ((mbkg_source = ANY (ARRAY['combined'::text, 'exposure'::text])));

ALTER TABLE "public"."spectra"
  ADD CONSTRAINT "spectra_mbkg_reason_check" CHECK (((mbkg_reason IS NULL) OR (mbkg_reason = ANY (ARRAY['no_clear_background'::text, 'single_exposure'::text, 'extended'::text]))));

ALTER TABLE "public"."storage_objects"
  ADD CONSTRAINT "storage_objects_product_type_check"
    CHECK
    ((product_type = ANY (ARRAY['nirspec_spec'::text, 'spectrum_json'::text, 'spectrum_1d_json'::text, 'spectrum_mbkg_json'::text, 'zfit'::text, 'nirspec_lines'::text,
    'nirspec_lines_json'::text,
    'nirspec_redshifts'::text,
    'nirspec_spectrum_exposure'::text,
    'nirspec_rate'::text,
    'nirspec_mbkg'::text,
    'rgb'::text,
    'sed'::text,
    'nircam_exposure'::text,
    'nircam_exposure_preview'::text,
    'nircam_exposure_full'::text,
    'nircam_mosaic'::text,
    'nircam_rgb'::text,
    'nircam_expmap'::text,
    'nircam_expmap_plot'::text,
    'nircam_mosaic_thumbnail'::text,
    'nircam_mosaic_quicklook'::text,
    'nircam_layout'::text,
    'nircam_mosaic_manifest'::text,
    'nircam_align_catalog'::text,
    'tile'::text,
    'photometry_pz'::text,
    'nirspec_manual_mask'::text,
    'nirspec_stuck_shutters'::text,
    'nirspec_bkg_override'::text,
    'nircam_mask'::text,
    'nircam_astrom_cat'::text,
    'nircam_bad_pixel'::text,
    'nircam_flat'::text,
    'nircam_wisp'::text,
    'miri_exposure'::text,
    'miri_exposure_preview'::text,
    'miri_exposure_full'::text,
    'miri_mosaic'::text,
    'miri_mosaic_thumbnail'::text,
    'miri_mosaic_quicklook'::text,
    'miri_expmap'::text, 'miri_expmap_plot'::text, 'miri_layout'::text, 'miri_mosaic_manifest'::text, 'miri_align_catalog'::text, 'miri_mask'::text, 'miri_superbg'::text]))) NOT VALID;

CREATE VIEW "catalog"."model_columns" AS  SELECT table_name,
    column_name,
    "position",
    type,
    unit,
    description,
    is_key,
    surfaces,
    value_labels,
    bit_labels
   FROM ( VALUES ('objects'::text,'object_id'::text,1,'int64'::text,NULL::text,'Numeric identifier: the key of this table. Other tables refer to it by object_id. Only valid within this catalog; not intended for long-term reference.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'object_name'::text,2,'string'::text,NULL::text,'Coordinate-based object name. spectra.object_name, line_fits.fit_object_name and lines.fit_object_name refer to it.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'field'::text,3,'string'::text,NULL::text,'Field the object is in.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'ra'::text,4,'float64'::text,'deg'::text,'Right ascension (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'dec'::text,5,'float64'::text,'deg'::text,'Declination (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'programs'::text,6,'list'::text,NULL::text,'CAMPFIRE programs with a spectrum of this object in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'observations'::text,7,'list'::text,NULL::text,'Observations with a spectrum of this object in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'gratings'::text,8,'list'::text,NULL::text,'Gratings of the object''s spectra in this catalog (see filters for the filter of each).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'filters'::text,9,'list'::text,NULL::text,'Filters of the object''s spectra in this catalog. Together with gratings: one grating observed with two filters shows once there and twice here.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'n_targets'::text,10,'int64'::text,NULL::text,'Number of targets (one per observation that placed a shutter on the object) with a spectrum in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'n_spectra'::text,11,'int64'::text,NULL::text,'Number of spectra of this object in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'max_snr'::text,12,'float64'::text,NULL::text,'Highest signal_to_noise among the object''s spectra in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'max_exposure_time'::text,13,'float64'::text,'s'::text,'Longest exposure_time among the object''s spectra in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'has_photometry'::text,14,'bool'::text,NULL::text,'Whether the object is matched to a source of a photometric catalog (see the photometry table).'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'photo_z'::text,15,'float64'::text,NULL::text,'Photometric redshift of the matched catalog source.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'photo_z_err_lo'::text,16,'float64'::text,NULL::text,'Lower uncertainty of photo_z.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'photo_z_err_hi'::text,17,'float64'::text,NULL::text,'Upper uncertainty of photo_z.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'redshift'::text,18,'float64'::text,NULL::text,'The object''s best available redshift: redshift_inspected when an inspector set one, else redshift_auto. Empty when redshift_quality is 1 (impossible to determine).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'redshift_quality'::text,19,'int64'::text,NULL::text,'Visual inspection grade of the redshift.'::text,false,ARRAY['catalog'::text, 'release'::text],'{"0": "not inspected", "1": "impossible to determine", "2": "tentative", "3": "probable", "4": "secure"}'::jsonb,NULL::jsonb), ('objects'::text,'redshift_source'::text,20,'string'::text,NULL::text,'Where the redshift comes from. A spectrum name (spectra.spectrum_name): it is that spectrum''s automatic redshift, and the spectrum is in this catalog. ''manual'': an inspector set it. ''external'': it comes from outside this catalog, likely proprietary spectra. Empty when the object has no redshift.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'redshift_inspected'::text,21,'float64'::text,NULL::text,'Redshift set at inspection (typed, or the automatic redshift accepted at inspection). Empty when not inspected.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'inspected_used_auto'::text,22,'bool'::text,NULL::text,'True when redshift_inspected is the automatic redshift (accepted at inspection), false when an inspector overrode it manually.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'redshift_auto'::text,23,'float64'::text,NULL::text,'Automatic redshift: the template-fit redshift of the object''s best spectrum (PRISM preferred, then the medium and high-resolution gratings; a grating redshift that agrees with the PRISM one replaces it).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'redshift_auto_spectrum_id'::text,24,'int64'::text,NULL::text,'Numeric identifier (spectra.spectrum_id) of the spectrum redshift_auto was taken from. Empty when that spectrum is not in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'last_inspected_at'::text,25,'timestamp'::text,NULL::text,'Time of the last inspection (UTC, ISO 8601).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'last_inspected_by'::text,26,'string'::text,NULL::text,'Name of the inspector at the last inspection.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'reviewed_spectrum_ids'::text,27,'list<int64>'::text,NULL::text,'Numeric identifiers (spectra.spectrum_id) of the spectra of this catalog that were available to the inspector at the last inspection.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'spectrum_id'::text,1,'int64'::text,NULL::text,'Numeric identifier: the key of this table. line_fits.spectrum_id and lines.spectrum_id refer to it. Only valid within this catalog; not intended for long-term reference.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'spectrum_name'::text,2,'string'::text,NULL::text,'Spectrum name: observation, grating, filter and MSA ID. files.spectrum_name, line_fits.spectrum_name and lines.spectrum_name refer to it.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'target_name'::text,3,'string'::text,NULL::text,'Target name: the observation and MSA ID.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'object_id'::text,4,'int64'::text,NULL::text,'Numeric identifier of the object this spectrum belongs to (objects.object_id). Empty if the target has no object.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'object_name'::text,5,'string'::text,NULL::text,'Name of that object (objects.object_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'program_slug'::text,6,'string'::text,NULL::text,'Program the spectrum comes from.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'observation'::text,7,'string'::text,NULL::text,'Observation the spectrum comes from.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'field'::text,8,'string'::text,NULL::text,'Field of the target.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'grating'::text,9,'string'::text,NULL::text,'NIRSpec disperser.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'filter'::text,10,'string'::text,NULL::text,'NIRSpec filter.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'signal_to_noise'::text,11,'float64'::text,NULL::text,'Peak signal-to-noise of the extracted 1D spectrum.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'exposure_time'::text,12,'float64'::text,'s'::text,'Effective exposure time (FITS keyword EFFEXPTM).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'redshift_auto'::text,13,'float64'::text,NULL::text,'Redshift derived from automatic template-fitting of this spectrum.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'chi2_min'::text,14,'float64'::text,NULL::text,'Chi-squared of the best template fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'confidence'::text,15,'float64'::text,NULL::text,'Confidence of the template-fit redshift.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'n_exp'::text,16,'int64'::text,NULL::text,'Number of exposures combined into the spectrum.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'n_exp_bkg'::text,17,'int64'::text,NULL::text,'Fewest background exposures subtracted from any one of the combined exposures.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'has_mbkg_spectrum'::text,18,'bool'::text,NULL::text,'The spectrum file also holds the spectrum extracted with the master background subtracted.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'mbkg_preferred'::text,19,'bool'::text,NULL::text,'The master-background spectrum is likely better than the nodded one (null without a master-background spectrum).'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'mbkg_reason'::text,20,'string'::text,NULL::text,'Why the master-background spectrum is preferred.'::text,false,ARRAY['catalog'::text],'{"extended": "the source is wider than the nod step", "single_exposure": "no nodded subtraction", "no_clear_background": "a bright neighbor lies near the source in every background exposure of some exposure"}'::jsonb,NULL::jsonb), ('spectra'::text,'dq_flags'::text,21,'int64'::text,NULL::text,'Data quality flags of the spectrum (bitmask; the bits are listed in model_columns and a release''s docs/data-model.md).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,'{"1": "chip_gap: spectrum affected by a detector chip gap", "2": "contamination: contamination from a nearby source or open shutter", "4": "stuck_shutter: possible stuck closed shutter", "8": "multiple_sources: multiple sources in the slitlet", "16": "no_detection: no source detected in the spectrum", "32": "low_snr: low signal-to-noise ratio", "64": "spectral_overlap: spectral overlap in a grating spectrum", "128": "prism_corrupted: PRISM data corrupted or unusable", "256": "grating_corrupted: grating data corrupted or unusable"}'::jsonb), ('spectra'::text,'date_obs'::text,22,'string'::text,NULL::text,'Date of the observation.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'reduced_at'::text,23,'timestamp'::text,NULL::text,'Time the spectrum was reduced (UTC).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'cfpipe_version'::text,24,'string'::text,NULL::text,'Version of the CAMPFIRE pipeline that reduced it.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'jwst_version'::text,25,'string'::text,NULL::text,'Version of the jwst calibration package.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'crds_context'::text,26,'string'::text,NULL::text,'CRDS calibration context.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'file_size'::text,27,'int64'::text,'byte'::text,'Size of the spec.fits file.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'file_hash'::text,28,'string'::text,NULL::text,'sha256 of the spec.fits as reduced (including all header info).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'science_hash'::text,29,'string'::text,NULL::text,'sha256 of the science content within spec.fits (extensions with data, science-relevant header keywords).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'spectrum_id'::text,1,'int64'::text,NULL::text,'Numeric identifier of the fitted spectrum (spectra.spectrum_id): the key of this table.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'spectrum_name'::text,2,'string'::text,NULL::text,'Name of the fitted spectrum (spectra.spectrum_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'target_name'::text,3,'string'::text,NULL::text,'Target of the fitted spectrum (spectra.target_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'fit_object_name'::text,4,'string'::text,NULL::text,'Name of the object the redshift was taken from (objects.object_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'program_slug'::text,5,'string'::text,NULL::text,'Program the spectrum comes from.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'observation'::text,6,'string'::text,NULL::text,'Observation the spectrum comes from.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'grating'::text,7,'string'::text,NULL::text,'NIRSpec disperser.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'z_used'::text,8,'float64'::text,NULL::text,'Redshift the lines were fit at.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'z_source'::text,9,'string'::text,NULL::text,'Where z_used came from: ''inspected'' (the object''s redshift at the time) or ''auto'' (the spectrum''s template-fit redshift).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'z_quality'::text,10,'int64'::text,NULL::text,'Inspection grade of the object when the fit was made.'::text,false,ARRAY['catalog'::text, 'release'::text],'{"0": "not inspected", "1": "impossible to determine", "2": "tentative", "3": "probable", "4": "secure"}'::jsonb,NULL::jsonb), ('line_fits'::text,'z_fit'::text,11,'float64'::text,NULL::text,'Redshift from the global line velocity.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'z_fit_err'::text,12,'float64'::text,NULL::text,'Uncertainty of z_fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'dv'::text,13,'float64'::text,'km / s'::text,'Global velocity offset of the lines relative to z_used.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'dv_err'::text,14,'float64'::text,'km / s'::text,'Uncertainty of dv.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'sigma_v'::text,15,'float64'::text,'km / s'::text,'Global intrinsic velocity dispersion of the lines.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'sigma_v_err'::text,16,'float64'::text,'km / s'::text,'Uncertainty of sigma_v.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'kin_source'::text,17,'string'::text,NULL::text,'How the global kinematics were set: ''anchor'' (from the strongest line complexes), ''default'', or ''none''.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'n_lines'::text,18,'int64'::text,NULL::text,'Number of lines with a flux measurement.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'n_detected'::text,19,'int64'::text,NULL::text,'Number of lines above the detection threshold.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'n_broad'::text,20,'int64'::text,NULL::text,'Number of accepted broad components.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'chi2'::text,21,'float64'::text,NULL::text,'Chi-squared summed over the fitted windows.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'dof'::text,22,'int64'::text,NULL::text,'Degrees of freedom summed over the fitted windows.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'f_lsf'::text,23,'float64'::text,NULL::text,'Scale applied to the nominal resolution curve for the line-spread function.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'fit_version'::text,24,'string'::text,NULL::text,'Version of the line-fit algorithm.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'cfpipe_version'::text,25,'string'::text,NULL::text,'Version of the CAMPFIRE pipeline that made the fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'fitted_at'::text,26,'timestamp'::text,NULL::text,'Time of the fit (UTC).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'spectrum_hash'::text,27,'string'::text,NULL::text,'sha256 of the spectrum file the fit was made on.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'spectrum_science_hash'::text,28,'string'::text,NULL::text,'Science-content sha256 of that spectrum file.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'stale_redshift'::text,29,'bool'::text,NULL::text,'True when the object''s redshift or grade has changed since the fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'stale_spectrum'::text,30,'bool'::text,NULL::text,'True when the spectrum has been re-reduced since the fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'spectrum_id'::text,1,'int64'::text,NULL::text,'Numeric identifier of the fitted spectrum (spectra.spectrum_id, line_fits.spectrum_id).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'spectrum_name'::text,2,'string'::text,NULL::text,'Name of the fitted spectrum (spectra.spectrum_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'fit_object_name'::text,3,'string'::text,NULL::text,'Name of the object the fit''s redshift was taken from (objects.object_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'object_id'::text,4,'int64'::text,NULL::text,'Numeric identifier of the object the fitted spectrum belongs to (objects.object_id).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'line'::text,5,'string'::text,NULL::text,'Line name (e.g. OIII5007). A doublet total has its own name.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'label'::text,6,'string'::text,NULL::text,'Display label of the line.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'component'::text,7,'string'::text,NULL::text,'''narrow'', ''broad'' or ''doublet''.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'wave_rest'::text,8,'float64'::text,'Angstrom'::text,'Rest wavelength (vacuum).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'wave_obs'::text,9,'float64'::text,'um'::text,'Observed wavelength of the fitted line.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'flux'::text,10,'float64'::text,'erg / (s cm2)'::text,'Line flux.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'flux_err'::text,11,'float64'::text,'erg / (s cm2)'::text,'Uncertainty of flux.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'snr'::text,12,'float64'::text,NULL::text,'flux / flux_err.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'ew_rest'::text,13,'float64'::text,'Angstrom'::text,'Rest-frame equivalent width. Empty when the continuum is undetected (flags bit 128).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'ew_rest_err'::text,14,'float64'::text,'Angstrom'::text,'Uncertainty of ew_rest.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'cont'::text,15,'float64'::text,'erg / (s cm2 Angstrom)'::text,'Continuum flux density at the line.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'cont_err'::text,16,'float64'::text,'erg / (s cm2 Angstrom)'::text,'Uncertainty of cont.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'dv'::text,17,'float64'::text,'km / s'::text,'Velocity offset of the line relative to the fit''s z_used.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'dv_err'::text,18,'float64'::text,'km / s'::text,'Uncertainty of dv. Empty when dv was fixed.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'sigma_v'::text,19,'float64'::text,'km / s'::text,'Intrinsic velocity dispersion of the line.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'sigma_v_err'::text,20,'float64'::text,'km / s'::text,'Uncertainty of sigma_v. Empty when sigma_v was fixed.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'sigma_lsf_kms'::text,21,'float64'::text,'km / s'::text,'Instrumental dispersion (line-spread function) at the line.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'flags'::text,22,'int64'::text,NULL::text,'Bitmask describing how the line was fit (the bits are listed in model_columns and a release''s docs/data-model.md).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,'{"1": "tied: flux is ratio-tied to its doublet primary", "2": "blended: unresolved, folded into a blend primary; no flux of its own", "4": "blend: this line''s flux includes blended companions", "8": "edge: fit window truncated by the valid wavelength range", "16": "kin_global: velocity offset and width fixed to the spectrum''s global kinematics", "32": "kin_default: velocity offset and width fixed to defaults (no anchoring complex)", "64": "broad: a broad component was accepted on this line", "128": "no_continuum: continuum undetected at the line; no equivalent width", "256": "fit_failed: nonlinear refinement failed; the grid/linear solution is kept", "512": "masked: more than 30% of the window pixels were masked", "1024": "sigma_unresolved: intrinsic width not constrained by the line-spread function", "2048": "resolved: doublet total whose members were fit as separate components"}'::jsonb), ('lines'::text,'complex'::text,23,'int64'::text,NULL::text,'Index of the group of lines fitted together that this line belongs to, within its spectrum''s fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'blend_into'::text,24,'string'::text,NULL::text,'Name of the line this one is folded into when unresolved (flags bit 2).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'tied_to'::text,25,'string'::text,NULL::text,'Name of the line this one''s kinematics are tied to.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'members'::text,26,'list'::text,NULL::text,'For a doublet total: the two lines it was built from.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'chi2'::text,27,'float64'::text,NULL::text,'Chi-squared of the line''s complex (repeats on every line of the complex).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'dof'::text,28,'int64'::text,NULL::text,'Degrees of freedom of the line''s complex.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'npix'::text,29,'int64'::text,NULL::text,'Number of pixels in the line''s complex.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'match_id'::text,1,'int64'::text,NULL::text,'Match number: the key of this table.'::text,true,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'object_id'::text,2,'int64'::text,NULL::text,'Numeric identifier of the matched object (objects.object_id).'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'programs'::text,3,'list'::text,NULL::text,'CAMPFIRE programs with a spectrum of the object in this catalog.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'field'::text,4,'string'::text,NULL::text,'Field of the catalog.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'catalog_name'::text,5,'string'::text,NULL::text,'Name and version of the photometric catalog.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'catalog_id'::text,6,'string'::text,NULL::text,'Source identifier in that catalog.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'ra'::text,7,'float64'::text,'deg'::text,'Right ascension of the catalog source (ICRS).'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'dec'::text,8,'float64'::text,'deg'::text,'Declination of the catalog source (ICRS).'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'match_distance_arcsec'::text,9,'float64'::text,'arcsec'::text,'Separation between the object and the catalog source.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'photo_z'::text,10,'float64'::text,NULL::text,'Photometric redshift from the catalog.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'photo_z_err_lo'::text,11,'float64'::text,NULL::text,'Lower uncertainty of photo_z.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'photo_z_err_hi'::text,12,'float64'::text,NULL::text,'Upper uncertainty of photo_z.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'has_pz'::text,13,'bool'::text,NULL::text,'Whether the catalog provides a redshift probability distribution for the source.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'match_id'::text,1,'int64'::text,NULL::text,'Match number (catalog_matches.match_id).'::text,true,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'object_id'::text,2,'int64'::text,NULL::text,'Numeric identifier of the matched object (objects.object_id).'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'band'::text,3,'string'::text,NULL::text,'Band, as the catalog names it (photometry_bands.band).'::text,true,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'flux'::text,4,'float64'::text,'uJy'::text,'Flux density in the band. Empty where the catalog has no measurement.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'flux_err'::text,5,'float64'::text,'uJy'::text,'Uncertainty of flux.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'snr'::text,6,'float64'::text,NULL::text,'flux / flux_err; empty when flux_err is missing or not positive.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'mag'::text,7,'float64'::text,'mag(AB)'::text,'AB magnitude, 23.9 - 2.5 log10(flux / uJy); empty for a flux that is not positive.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry_bands'::text,'catalog_name'::text,1,'string'::text,NULL::text,'Photometric catalog, with its version (catalog_matches.catalog_name).'::text,true,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry_bands'::text,'band'::text,2,'string'::text,NULL::text,'Band (photometry.band).'::text,true,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry_bands'::text,'wav'::text,3,'float64'::text,'um'::text,'Effective wavelength of the band.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry_bands'::text,'wav_min'::text,4,'float64'::text,'um'::text,'Short-wavelength edge of the band.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry_bands'::text,'wav_max'::text,5,'float64'::text,'um'::text,'Long-wavelength edge of the band.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'program_slug'::text,1,'string'::text,NULL::text,'CAMPFIRE identifier of the program: the key of this table. spectra.program_slug and observations.program_slug refer to it.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'program_name'::text,2,'string'::text,NULL::text,'Name of the program.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'pi_name'::text,3,'string'::text,NULL::text,'Principal investigator(s) of the program.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'cycle'::text,4,'int64'::text,NULL::text,'JWST cycle of the program.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'jwst_program_ids'::text,5,'list<int64>'::text,NULL::text,'JWST program numbers (STScI) of the program''s observations in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'description'::text,6,'string'::text,NULL::text,'Short description of the program.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('observations'::text,'observation'::text,1,'string'::text,NULL::text,'CAMPFIRE identifier of the observation: the key of this table. spectra.observation refers to it.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('observations'::text,'program_slug'::text,2,'string'::text,NULL::text,'Program of the observation (programs.program_slug).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('observations'::text,'field'::text,3,'string'::text,NULL::text,'Field the observation is in.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('observations'::text,'jwst_program_id'::text,4,'int64'::text,NULL::text,'JWST program number (STScI) of the observation.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('observations'::text,'n_pointings'::text,5,'int64'::text,NULL::text,'Number of MSA pointings of the observation.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'observation'::text,1,'string'::text,NULL::text,'Observation the pointing belongs to (observations.observation).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'pointing_id'::text,2,'int64'::text,NULL::text,'Number of the pointing within its observation, from 1: with observation, the key of this table. Only valid within this catalog.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'msa_metadata_id'::text,3,'int64'::text,NULL::text,'MSA metadata ID of the mask configuration (MSAMETID; the smallest, when the pointing''s exposures carry several).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'msa_metadata_file'::text,4,'string'::text,NULL::text,'Name of the MSA metadata file of the mask (MSAMETFL).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'visit_ids'::text,5,'list'::text,NULL::text,'JWST visit identifiers of the pointing. Empty for a pointing recorded by its mask alone.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'jwst_program_id'::text,6,'int64'::text,NULL::text,'JWST program number (STScI) the pointing was observed under.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'jwst_observation_ids'::text,7,'list'::text,NULL::text,'JWST observation numbers of the pointing within its program.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'ra'::text,8,'float64'::text,'deg'::text,'Right ascension of the center of the MSA (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'dec'::text,9,'float64'::text,'deg'::text,'Declination of the center of the MSA (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'position_angle'::text,10,'float64'::text,'deg'::text,'Position angle of the aperture, east of north.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'gratings'::text,11,'list'::text,NULL::text,'Dispersers observed at the pointing.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'filters'::text,12,'list'::text,NULL::text,'Filters observed at the pointing.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'n_exposures'::text,13,'int64'::text,NULL::text,'Number of exposures taken at the pointing.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'n_dithers'::text,14,'int64'::text,NULL::text,'Number of dither (nod) positions.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'exposure_time'::text,15,'float64'::text,'s'::text,'Total exposure time of the pointing, all dispersers together.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'date_obs_start'::text,16,'string'::text,NULL::text,'UTC start of the first exposure (ISO 8601).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'date_obs_end'::text,17,'string'::text,NULL::text,'UTC start of the last exposure (ISO 8601).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'footprint'::text,18,'list<float64>'::text,'deg'::text,'Outline of the four MSA quadrants on the sky: 32 numbers, the right ascension and declination of the four corners of quadrant 1, then of quadrants 2, 3 and 4.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'shutter_id'::text,1,'int64'::text,NULL::text,'Numeric identifier: the key of this table. Only valid within this catalog.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'target_name'::text,2,'string'::text,NULL::text,'Target the aperture was placed for (spectra.target_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'observation'::text,3,'string'::text,NULL::text,'Observation of the target (observations.observation).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'field'::text,4,'string'::text,NULL::text,'Field of the observation.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'source_id'::text,5,'int64'::text,NULL::text,'Source number of the target in the MSA configuration.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'ra'::text,6,'float64'::text,'deg'::text,'Right ascension of the aperture center (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'dec'::text,7,'float64'::text,'deg'::text,'Declination of the aperture center (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'position_angle'::text,8,'float64'::text,'deg'::text,'Position angle of the aperture on the sky, east of north.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'shutter_idx'::text,9,'int64'::text,NULL::text,'Index of the shutter within its slitlet.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'dither_id'::text,10,'int64'::text,NULL::text,'Nod position the row belongs to.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'shutter_state'::text,11,'string'::text,NULL::text,'Role of the shutter.'::text,false,ARRAY['catalog'::text, 'release'::text],'{"open": "open, on sky", "source": "holds the target", "stuck_closed": "failed closed"}'::jsonb,NULL::jsonb), ('shutters'::text,'aperture_name'::text,12,'string'::text,NULL::text,'Aperture: MSA for a micro-shutter, else the fixed slit (for example S200A2).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'aperture_width_arcsec'::text,13,'float64'::text,'arcsec'::text,'Extent of the aperture across the slit (dispersion direction).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'aperture_height_arcsec'::text,14,'float64'::text,'arcsec'::text,'Extent of the aperture along the slit (spatial direction).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'path'::text,1,'string'::text,NULL::text,'Path of the file within the release: the key of this table.'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'url'::text,2,'string'::text,NULL::text,'Address the file downloads from, signed out. Empty while the release''s copy is not made.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'size_bytes'::text,3,'int64'::text,'byte'::text,'Size of the file as it downloads.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'sha256'::text,4,'string'::text,NULL::text,'sha256 (hex) of the file as it downloads. Empty for a compressed mosaic whose download checksum is not recorded.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'product_type'::text,5,'string'::text,NULL::text,'Kind of product (e.g. nirspec_spec: the spectrum FITS file; nirspec_lines: the line-fit FITS file; <instrument>_mosaic: a mosaic; <instrument>_mosaic_manifest: what a mosaic was built from).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'instrument'::text,6,'string'::text,NULL::text,'Instrument the file is from: nirspec, or the imaging instrument (nircam, miri, ...). Empty for a file of no instrument.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'spectrum_name'::text,7,'string'::text,NULL::text,'Name of the spectrum the file belongs to (spectra.spectrum_name). Empty for field-level files.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'program_slug'::text,8,'string'::text,NULL::text,'Program the file comes from. Empty for field-level files.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'field'::text,9,'string'::text,NULL::text,'Field of the file, for imaging products.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'component'::text,10,'string'::text,NULL::text,'Part of the release the file belongs to (nirspec, or <instrument>/<field> for an imaging instrument''s files of the field).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'science_hash'::text,11,'string'::text,NULL::text,'sha256 of the science content, for spectrum and line-fit FITS files (spectra.science_hash).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'stamped'::text,12,'bool'::text,NULL::text,'True when the file''s FITS header carries the release name (CMPFRDR); its bytes then differ from the file as reduced (spectra.file_hash) by that one header card.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'decompressed_sha256'::text,13,'string'::text,NULL::text,'sha256 (hex) of the file once decompressed, for a file stored gzipped (a mosaic): the hash fixed when the release was frozen, against which the decompressed file is verified. Empty for a file that is not stored gzipped.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'instrument'::text,1,'string'::text,NULL::text,'Instrument of the mosaic (nircam, miri, ...).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'telescope'::text,2,'string'::text,NULL::text,'Telescope the instrument is on (JWST, HST).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'field'::text,3,'string'::text,NULL::text,'Field of the mosaic.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'tile'::text,4,'string'::text,NULL::text,'Tile of the field the mosaic covers (''full'': the whole field).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'filter'::text,5,'string'::text,NULL::text,'Filter of the mosaic.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'pixel_scale'::text,6,'string'::text,NULL::text,'Pixel scale of the mosaic (e.g. 30mas).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'epoch'::text,7,'string'::text,NULL::text,'Epoch of a single-epoch mosaic. Empty for the mosaic of all epochs.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'sci_path'::text,8,'string'::text,NULL::text,'Path of the science image (in a release, files.path).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'err_path'::text,9,'string'::text,NULL::text,'Path of the uncertainty image (in a release, files.path).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'wht_path'::text,10,'string'::text,NULL::text,'Path of the weight image (in a release, files.path).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'srcmask_path'::text,11,'string'::text,NULL::text,'Path of the source mask (in a release, files.path).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'size_bytes'::text,12,'int64'::text,'byte'::text,'Size of the mosaic''s files together, as they download.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'instrument'::text,1,'string'::text,NULL::text,'Instrument of the mosaic (mosaics.instrument).'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'field'::text,2,'string'::text,NULL::text,'Field of the mosaic (mosaics.field).'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'tile'::text,3,'string'::text,NULL::text,'Tile of the mosaic (mosaics.tile).'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'filter'::text,4,'string'::text,NULL::text,'Filter of the mosaic (mosaics.filter).'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'pixel_scale'::text,5,'string'::text,NULL::text,'Pixel scale of the mosaic (mosaics.pixel_scale).'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'epoch'::text,6,'string'::text,NULL::text,'Epoch of the mosaic (mosaics.epoch). Empty for the mosaic of all epochs.'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'exposure'::text,7,'string'::text,NULL::text,'File name of the calibrated exposure that was drizzled into the mosaic.'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'visit'::text,8,'string'::text,NULL::text,'Visit of the exposure (for JWST, the first part of its name: program, observation, visit). Empty when the telescope has no such unit.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'detector'::text,9,'string'::text,NULL::text,'Detector of the exposure.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'date_obs'::text,10,'string'::text,NULL::text,'Date of the exposure (UTC), from its header.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'program_id'::text,11,'string'::text,NULL::text,'Program of the exposure as its archive numbers it (a JWST or HST program ID), from its header.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'calibration_software_version'::text,12,'string'::text,NULL::text,'Version of the observatory''s calibration software the exposure was processed with.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'calibration_context'::text,13,'string'::text,NULL::text,'Reference-file context the exposure was calibrated with (for JWST, the CRDS context). Empty when the calibration records none.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'mosaic_pipeline_version'::text,14,'string'::text,NULL::text,'CAMPFIRE pipeline version that built the mosaic.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'manifest_path'::text,15,'string'::text,NULL::text,'Path of the mosaic''s manifest file, which holds the full record (files.path).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'field'::text,1,'string'::text,NULL::text,'Field name: the key of this table. mosaics.field refers to it.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'display_name'::text,2,'string'::text,NULL::text,'Display name of the field.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'ra'::text,3,'float64'::text,'deg'::text,'Right ascension of the field center (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'dec'::text,4,'float64'::text,'deg'::text,'Declination of the field center (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'filters'::text,5,'list'::text,NULL::text,'Filters of the field''s mosaics.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'tiles'::text,6,'list'::text,NULL::text,'Tiles of the field (mosaics.tile).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'epochs'::text,7,'list'::text,NULL::text,'Epochs of the field (mosaics.epoch).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'jwst_program_ids'::text,8,'list<int64>'::text,NULL::text,'JWST program numbers (STScI) of the field''s imaging.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'coverage_area_arcmin2'::text,9,'float64'::text,'arcmin2'::text,'Area of the sky the field''s mosaics cover.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb)) v(table_name, column_name, "position", type, unit, description, is_key, surfaces, value_labels, bit_labels);

CREATE VIEW "catalog"."model_version" AS  SELECT major,
    minor
   FROM ( VALUES (1,1)) v(major, minor);

CREATE VIEW "catalog"."spectra" WITH (security_barrier=true) AS  SELECT s.spectrum_id,
    s.spectrum_name,
    s.target_name,
    o.object_id,
    o.object_name,
    s.program_slug,
    s.observation,
    t.field,
    s.grating,
    s.filter,
    s.signal_to_noise,
    s.exposure_time,
    s.redshift_auto,
    s.chi2_min,
    s.confidence,
    s.n_exp,
    s.n_exp_bkg,
    s.has_mbkg_spectrum,
    s.mbkg_preferred,
    s.mbkg_reason,
    s.dq_flags,
    s.date_obs,
    s.reduced_at,
    s.cfpipe_version,
    s.jwst_version,
    s.crds_context,
    s.file_size,
    s.file_hash,
    s.science_hash
   FROM ((public.spectra s
     JOIN public.targets t ON ((t.target_name = s.target_name)))
     LEFT JOIN public.objects o ON (((o.object_id = t.object_id) AND o.is_public AND o.is_active AND o.has_published_spectrum)))
  WHERE (s.is_public AND (s.deploy_status = 'published'::text));

COMMENT ON COLUMN "public"."nirspec_rate_exposures"."date_obs" IS 'UTC date the exposure started (DATE-OBS).';

COMMENT ON COLUMN "public"."nirspec_rate_exposures"."dither_position" IS 'Position of the exposure in the dither / nod pattern (PATT_NUM), 1-based.';

COMMENT ON COLUMN "public"."nirspec_rate_exposures"."exposure_time" IS 'Effective exposure time in seconds (EFFEXPTM).';

COMMENT ON COLUMN "public"."nirspec_rate_exposures"."filter" IS 'FILTER of the exposure.';

COMMENT ON COLUMN "public"."nirspec_rate_exposures"."mbkg_exposures" IS 'Exposures (nod/detector) combined into the master background.';

COMMENT ON COLUMN "public"."nirspec_rate_exposures"."mbkg_n_empty_shutters" IS 'Empty shutters of this exposure x detector that passed (MBKGNSH).';

COMMENT ON COLUMN "public"."nirspec_rate_exposures"."mbkg_rate_source" IS 'The same choice for the count-rate master background derived from the rate file (master background step 1).';

COMMENT ON COLUMN "public"."nirspec_rate_exposures"."mbkg_source" IS 'Which master background the exposure uses: combined (over the exposures that agree) or exposure (its own empty shutters, when it differs from the others).';

COMMENT ON COLUMN "public"."nirspec_rate_exposures"."mbkg_storage_key" IS 'Canonical key of the exposure''s master background (<root>_<nrsN>_mbkg.fits, product nirspec_mbkg).';

COMMENT ON COLUMN "public"."nirspec_rate_exposures"."mbkg_test" IS 'Outcome of the test against the other exposures: consistent, differs <band> <deviation> (<significance>), or too few empty shutters.';

COMMENT ON COLUMN "public"."nirspec_rate_exposures"."mbkg_version" IS 'Master-background algorithm version (CFMBKGV).';

COMMENT ON COLUMN "public"."nirspec_rate_exposures"."n_dither_positions" IS 'Points in the dither / nod pattern (NUMDTHPT).';

COMMENT ON COLUMN "public"."nirspec_rate_exposures"."n_groups" IS 'Groups per integration (NGROUPS).';

COMMENT ON COLUMN "public"."nirspec_rate_exposures"."n_integrations" IS 'Integrations in the exposure (NINTS).';

COMMENT ON COLUMN "public"."nirspec_rate_exposures"."readout_pattern" IS 'Detector readout pattern (READPATT), e.g. NRSIRS2.';

COMMENT ON COLUMN "public"."spectra"."has_mbkg_spectrum" IS 'The spec.fits carries the spectrum extracted from the master-background-subtracted exposures (SPEC1D_MBKG, SCI_MBKG, ERR_MBKG); deploy uploads it as the _spec_mbkg.json sidecar.';

COMMENT ON COLUMN "public"."spectra"."mbkg_preferred" IS 'MBKGPREF: the master-background spectrum is likely better than the nodded one. NULL without a master-background spectrum.';

COMMENT ON COLUMN "public"."spectra"."mbkg_reason" IS 'MBKGWHY, set only when mbkg_preferred: no_clear_background (a bright catalogued neighbor near the source in every background exposure of some exposure), single_exposure (no nodded subtraction), extended (the source is wider than the nod step).';

COMMENT ON COLUMN "public"."spectra"."n_exp" IS 'NEXP: exposures combined into the spectrum.';

COMMENT ON COLUMN "public"."spectra"."n_exp_bkg" IS 'NEXPBKG: the fewest background exposures subtracted from any one of the combined exposures (2 for a full 3-shutter nod, 1 when a background exposure was dropped for a neighbor, 0 when an exposure had none).';

COMMENT ON COLUMN "public"."spectrum_exposures"."msa_shutters" IS 'Physical shutters "q<quadrant>r<row>c<column>" of the source''s slitlet in this exposure root (every dither point of its MSA configuration), from the original metafile''s SHUTTER_INFO as stage 2a edits it for the source (MetaFile.rows_for_source); sorted by (column, row), so the k-th distinct column is the legacy stuck-shutter ordinal k. Deploy-populated; NULL for rows deployed before the column or when no metafile was found.';

COMMENT ON VIEW "catalog"."model_columns" IS 'The columns of the data model''s tables, in table order: type, unit, description, whether the column is part of the key, its surfaces, and the labels of an enumeration or a bitmask. A wide table''s per-band columns are one template row each (<band>_<field>).';

COMMENT ON VIEW "catalog"."model_version" IS 'Version of the live catalog''s tables as (major, minor): the same as public.catalog_model_version().';

COMMENT ON VIEW "catalog"."spectra" IS 'One row per spectrum: one target observed with one grating in one observation.';

GRANT EXECUTE ON FUNCTION "public"."get_program_exposures"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."get_program_exposures"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_program_exposures"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_program_exposures"(text) TO "service_role";

GRANT SELECT ON TABLE "catalog"."model_columns" TO "anon", "authenticated", "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."model_version" TO "anon", "authenticated", "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."spectra" TO "campfire_reader", "service_role";

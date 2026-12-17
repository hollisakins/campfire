SET lock_timeout = '5s';
SET statement_timeout = '60s';
SET local check_function_bodies = off;

DROP MATERIALIZED VIEW "public"."mv_observations_overview";

DROP VIEW "catalog"."model_columns";

DROP VIEW "catalog"."model_version";

DROP FUNCTION "public"."get_observation_stats"(text[], boolean);

DROP FUNCTION "public"."get_observations_overview"(text[], boolean);

CREATE OR REPLACE FUNCTION public.catalog_model_version()
  RETURNS TABLE (
    major integer,
    minor integer
  )
  LANGUAGE sql
  IMMUTABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$ SELECT 2, 0 $function$;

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
      "confidence": "num", "dq_flags": "bits", "deploy_status": "text", "program_slug": "text",
      "observation": "text", "date_obs": "text", "cfpipe_version": "text", "cal_version": "text",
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
             'cal_version', s.cal_version, 'date_obs', s.date_obs, 'reduced_at', s.reduced_at,
             'redshift_auto', s.redshift_auto, 'chi2_min', s.chi2_min, 'confidence', s.confidence,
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
      INSERT INTO dr_spectra (tag, spectrum_id, grating, fits_path, signal_to_noise, created_at, updated_at, target_name, thumbnail_svg_fnu, thumbnail_svg_flambda, file_hash, science_hash, file_size, exposure_time, crds_context, cal_version, cfpipe_version, date_obs, reduced_at, redshift_auto, chi2_min, confidence, dq_flags, deploy_status, program_slug, observation, spectrum_name, search_text, is_public, filter)
      SELECT p_tag, s.spectrum_id, s.grating, s.fits_path, s.signal_to_noise, s.created_at, s.updated_at, s.target_name, s.thumbnail_svg_fnu, s.thumbnail_svg_flambda, s.file_hash, s.science_hash, s.file_size, s.exposure_time, s.crds_context, s.cal_version, s.cfpipe_version, s.date_obs, s.reduced_at, s.redshift_auto, s.chi2_min, s.confidence, s.dq_flags, s.deploy_status, s.program_slug, s.observation, s.spectrum_name, s.search_text, s.is_public, s.filter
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
      INSERT INTO dr_fields (tag, field, display_name, filters, tiles, fiducial_tiles, epochs, programs, jwst_program_ids, hst_program_ids, roman_program_ids, file_globs, center_ra, center_dec, config, coverage_area_arcmin2, coverage_area_deg2, expmap_pixel_scale_arcsec, instrument_coverage, latest_deployment_id, created_at, config_hash, config_updated_at, retired_at)
      SELECT p_tag, f.field, f.display_name, f.filters, f.tiles, f.fiducial_tiles, f.epochs, f.programs, f.jwst_program_ids, f.hst_program_ids, f.roman_program_ids, f.file_globs, f.center_ra, f.center_dec, f.config, f.coverage_area_arcmin2, f.coverage_area_deg2, f.expmap_pixel_scale_arcsec, f.instrument_coverage, f.latest_deployment_id, f.created_at, f.config_hash, f.config_updated_at, f.retired_at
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
        AND so.product_type IN ('nirspec_spec', 'spectrum_json', 'spectrum_1d_json', 'zfit',
                                'nirspec_lines', 'nirspec_lines_json')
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
                                                             'cal_version', d.cal_version,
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
       OR OLD.cal_version IS DISTINCT FROM NEW.cal_version
       OR OLD.cfpipe_version IS DISTINCT FROM NEW.cfpipe_version
       OR OLD.date_obs IS DISTINCT FROM NEW.date_obs
       OR OLD.redshift_auto IS DISTINCT FROM NEW.redshift_auto
       -- zfit scalars on the row (perf T2-D2, #508): deploy / backfill only.
       OR OLD.chi2_min IS DISTINCT FROM NEW.chi2_min
       OR OLD.confidence IS DISTINCT FROM NEW.confidence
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

CREATE OR REPLACE FUNCTION public.get_observation_stats (
  p_program_slugs       text[],
  p_include_unpublished boolean DEFAULT false
)
  RETURNS TABLE (
    observation           text,
    program_slug          text,
    program_name          text,
    field                 text,
    target_count          bigint,
    spectrum_count        bigint,
    total_size_bytes      bigint,
    pointings             jsonb,
    crds_context          text,
    cfpipe_version        text,
    cal_version           text,
    reduced_at            timestamp with time zone,
    deployed_at           timestamp with time zone,
    deployed_by_username  text,
    deployed_by_full_name text,
    n_patches_since_full  integer,
    last_patch_at         timestamp with time zone
  )
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
DECLARE
  v_slugs text[] := public.scoped_program_slugs(p_program_slugs);
  v_link boolean := public.is_link_account();
  v_unpublished boolean := p_include_unpublished
    AND (auth.role() = 'service_role'
         OR COALESCE(current_setting('request.jwt.claims', true), '') = ''
         OR public.is_admin());
  -- Callers whose RLS view included draft data before these readers went
  -- SECURITY DEFINER (admins; share links minted with include_drafts) keep
  -- the live aggregate; the published-only snapshot would drop their
  -- draft-only observations entirely.
  v_live boolean := v_unpublished OR public.is_admin() OR public.link_sees_drafts();
  -- What the live path may count, derived from the caller's authorization,
  -- never from the raw p_include_unpublished argument: a drafts link sees
  -- published + draft (policies: select_spectra_by_access /
  -- authenticated_select_deployments); an admin sees published only unless
  -- opted in. Counts and deployment provenance use the same set, so a draft
  -- re-reduction's version stamps never sit next to published-only counts
  -- (the matview's invariant, views.sql).
  v_statuses text[] := CASE
    WHEN v_unpublished THEN ARRAY['draft', 'published', 'revoked']
    WHEN public.link_sees_drafts() THEN ARRAY['published', 'draft']
    ELSE ARRAY['published'] END;
BEGIN
  IF NOT v_live THEN
    RETURN QUERY
    SELECT mv.observation, mv.program_slug, mv.program_name, mv.field,
      mv.target_count, mv.spectrum_count, mv.total_size_bytes,
      mv.pointings,
      mv.crds_context, mv.cfpipe_version, mv.cal_version,
      mv.reduced_at, mv.deployed_at,
      -- Deployer identity stays hidden from share links, as user_profiles
      -- RLS hid it before the reader went SECURITY DEFINER.
      CASE WHEN v_link THEN NULL ELSE mv.deployed_by_username END,
      CASE WHEN v_link THEN NULL ELSE mv.deployed_by_full_name END,
      mv.n_patches_since_full, mv.last_patch_at
    FROM public.mv_observations_overview mv
    WHERE mv.program_slug = ANY(v_slugs)
      -- Share links see only the observation they were minted for (mirrors
      -- accessible_observations_select; the matview has no RLS to do it).
      AND (NOT v_link OR mv.observation = (SELECT public.link_observation()))
      -- The live aggregate only yields observations that have targets.
      AND mv.target_count > 0
    ORDER BY mv.observation;
    RETURN;
  END IF;

  -- Live aggregate (unpublished-inclusive). Aggregate stats first, then LEFT
  -- JOIN observations once for the JSONB payload; provenance from the most
  -- recent FULL deployment, patches counted since it.
  RETURN QUERY
  WITH stats AS (
    SELECT t.observation, t.program_slug, p.program_name, t.field,
      COUNT(DISTINCT t.target_name) AS target_count,
      COUNT(s.spectrum_id) AS spectrum_count,
      COALESCE(SUM(s.file_size), 0)::bigint AS total_size_bytes
    FROM public.targets t
    JOIN programs p ON p.program_slug = t.program_slug
    LEFT JOIN public.spectra s ON s.target_name = t.target_name
      -- Only the statuses this caller is authorized for.
      AND s.deploy_status = ANY(v_statuses)
    WHERE t.program_slug = ANY(v_slugs)
      AND (NOT v_link OR t.observation = (SELECT public.link_observation()))
      -- Targets count on the same terms as their spectra (the snapshot's
      -- has_published_spectrum gate, generalised): a target with no spectrum
      -- in the authorized statuses is not counted unless the caller opted
      -- into unpublished data, where every target appears as before.
      AND (v_unpublished OR EXISTS (
        SELECT 1 FROM public.spectra sx
        WHERE sx.target_name = t.target_name AND sx.deploy_status = ANY(v_statuses)))
    GROUP BY t.observation, t.program_slug, p.program_name, t.field
  )
  SELECT s.observation, s.program_slug, s.program_name, s.field,
    s.target_count, s.spectrum_count, s.total_size_bytes,
    o.pointings,
    full_dep.crds_context,
    full_dep.cfpipe_version,
    full_dep.cal_version,
    full_dep.reduced_at, full_dep.deployed_at,
    CASE WHEN v_link THEN NULL ELSE full_dep.deployed_by_username END,
    CASE WHEN v_link THEN NULL ELSE full_dep.deployed_by_full_name END,
    COALESCE(patches.n_patches, 0)::integer AS n_patches_since_full,
    patches.last_patch_at
  FROM stats s
  LEFT JOIN observations o ON o.observation = s.observation
  -- Provenance: the newest full deployment.
  LEFT JOIN LATERAL (
    SELECT d.crds_context, d.cfpipe_version, d.cal_version,
           d.reduced_at, d.deployed_at,
           up.username AS deployed_by_username,
           up.full_name AS deployed_by_full_name
    FROM public.deployments d
    LEFT JOIN public.user_profiles up ON up.user_id = d.deployed_by
    WHERE d.observation = s.observation AND d.source_ids_filter IS NULL
      AND d.status = ANY(v_statuses)
    ORDER BY d.deployed_at DESC
    LIMIT 1
  ) full_dep ON true
  LEFT JOIN LATERAL (
    SELECT COUNT(*)::integer AS n_patches, MAX(d.deployed_at) AS last_patch_at
    FROM public.deployments d
    WHERE d.observation = s.observation
      AND d.source_ids_filter IS NOT NULL
      AND d.status = ANY(v_statuses)
      AND (full_dep.deployed_at IS NULL OR d.deployed_at > full_dep.deployed_at)
  ) patches ON true
  ORDER BY s.observation;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."get_observation_stats"(text[], boolean) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.get_observations_overview (
  p_program_slugs       text[],
  p_include_unpublished boolean DEFAULT false
)
  RETURNS TABLE (
    observation           text,
    program_slug          text,
    program_name          text,
    field                 text,
    cycle                 integer,
    gratings              text[],
    pointing_count        integer,
    pointings             jsonb,
    target_count          bigint,
    spectrum_count        bigint,
    total_size_bytes      bigint,
    crds_context          text,
    cfpipe_version        text,
    cal_version           text,
    reduced_at            timestamp with time zone,
    deployed_at           timestamp with time zone,
    deployed_by_username  text,
    deployed_by_full_name text,
    n_patches_since_full  integer,
    last_patch_at         timestamp with time zone
  )
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
DECLARE
  v_slugs text[] := public.scoped_program_slugs(p_program_slugs);
  v_link boolean := public.is_link_account();
  v_unpublished boolean := p_include_unpublished
    AND (auth.role() = 'service_role'
         OR COALESCE(current_setting('request.jwt.claims', true), '') = ''
         OR public.is_admin());
  -- Callers whose RLS view included draft data before these readers went
  -- SECURITY DEFINER (admins; share links minted with include_drafts) keep
  -- the live aggregate; the published-only snapshot would drop their
  -- draft-only observations entirely.
  v_live boolean := v_unpublished OR public.is_admin() OR public.link_sees_drafts();
  -- What the live path may count, derived from the caller's authorization,
  -- never from the raw p_include_unpublished argument: a drafts link sees
  -- published + draft (policies: select_spectra_by_access /
  -- authenticated_select_deployments); an admin sees published only unless
  -- opted in. Counts and deployment provenance use the same set, so a draft
  -- re-reduction's version stamps never sit next to published-only counts
  -- (the matview's invariant, views.sql).
  v_statuses text[] := CASE
    WHEN v_unpublished THEN ARRAY['draft', 'published', 'revoked']
    WHEN public.link_sees_drafts() THEN ARRAY['published', 'draft']
    ELSE ARRAY['published'] END;
BEGIN
  IF NOT v_live THEN
    RETURN QUERY
    SELECT mv.observation, mv.program_slug, mv.program_name, mv.field,
      mv.cycle, mv.gratings, mv.pointing_count, mv.pointings,
      mv.target_count, mv.spectrum_count, mv.total_size_bytes,
      mv.crds_context, mv.cfpipe_version, mv.cal_version,
      mv.reduced_at, mv.deployed_at,
      -- Deployer identity stays hidden from share links, as user_profiles
      -- RLS hid it before the reader went SECURITY DEFINER.
      CASE WHEN v_link THEN NULL ELSE mv.deployed_by_username END,
      CASE WHEN v_link THEN NULL ELSE mv.deployed_by_full_name END,
      mv.n_patches_since_full, mv.last_patch_at
    FROM public.mv_observations_overview mv
    WHERE mv.program_slug = ANY(v_slugs)
      -- Share links see only the observation they were minted for (mirrors
      -- accessible_observations_select; the matview has no RLS to do it).
      AND (NOT v_link OR mv.observation = (SELECT public.link_observation()))
    ORDER BY mv.program_slug, mv.observation;
    RETURN;
  END IF;

  RETURN QUERY
  WITH stats AS (
    SELECT t.observation, t.program_slug,
      COUNT(DISTINCT t.target_name) AS target_count,
      COUNT(s.spectrum_id) AS spectrum_count,
      COALESCE(SUM(s.file_size), 0)::bigint AS total_size_bytes,
      ARRAY_AGG(DISTINCT s.grating ORDER BY s.grating)
        FILTER (WHERE s.grating IS NOT NULL) AS gratings
    FROM public.targets t
    LEFT JOIN public.spectra s ON s.target_name = t.target_name
      -- Only the statuses this caller is authorized for.
      AND s.deploy_status = ANY(v_statuses)
    WHERE t.program_slug = ANY(v_slugs)
      AND (NOT v_link OR t.observation = (SELECT public.link_observation()))
      -- Targets count on the same terms as their spectra (see
      -- get_observation_stats).
      AND (v_unpublished OR EXISTS (
        SELECT 1 FROM public.spectra sx
        WHERE sx.target_name = t.target_name AND sx.deploy_status = ANY(v_statuses)))
    GROUP BY t.observation, t.program_slug
  )
  SELECT
    o.observation,
    o.program_slug,
    p.program_name,
    o.field,
    p.cycle,
    CASE
      WHEN COALESCE(array_length(s.gratings, 1), 0) > 0 THEN s.gratings
      ELSE COALESCE(o.gratings, ARRAY[]::text[])
    END AS gratings,
    COALESCE(jsonb_array_length(o.pointings), 0) AS pointing_count,
    o.pointings,
    COALESCE(s.target_count, 0)::bigint AS target_count,
    COALESCE(s.spectrum_count, 0)::bigint AS spectrum_count,
    COALESCE(s.total_size_bytes, 0)::bigint AS total_size_bytes,
    full_dep.crds_context,
    full_dep.cfpipe_version,
    full_dep.cal_version,
    full_dep.reduced_at, full_dep.deployed_at,
    CASE WHEN v_link THEN NULL ELSE full_dep.deployed_by_username END,
    CASE WHEN v_link THEN NULL ELSE full_dep.deployed_by_full_name END,
    COALESCE(patches.n_patches, 0)::integer AS n_patches_since_full,
    patches.last_patch_at
  FROM public.observations o
  JOIN public.programs p ON p.program_slug = o.program_slug
  LEFT JOIN stats s ON s.observation = o.observation AND s.program_slug = o.program_slug
  -- Provenance as in get_observation_stats: the newest full deployment.
  LEFT JOIN LATERAL (
    SELECT d.crds_context, d.cfpipe_version, d.cal_version,
           d.reduced_at, d.deployed_at,
           up.username AS deployed_by_username,
           up.full_name AS deployed_by_full_name
    FROM public.deployments d
    LEFT JOIN public.user_profiles up ON up.user_id = d.deployed_by
    WHERE d.observation = o.observation AND d.source_ids_filter IS NULL
      AND d.status = ANY(v_statuses)
    ORDER BY d.deployed_at DESC
    LIMIT 1
  ) full_dep ON true
  LEFT JOIN LATERAL (
    SELECT COUNT(*)::integer AS n_patches, MAX(d.deployed_at) AS last_patch_at
    FROM public.deployments d
    WHERE d.observation = o.observation
      AND d.source_ids_filter IS NOT NULL
      AND d.status = ANY(v_statuses)
      AND (full_dep.deployed_at IS NULL OR d.deployed_at > full_dep.deployed_at)
  ) patches ON true
  WHERE o.program_slug = ANY(v_slugs)
    AND (NOT v_link OR o.observation = (SELECT public.link_observation()))
  ORDER BY o.program_slug, o.observation;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."get_observations_overview"(text[], boolean) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.get_spectra_for_sync (
  p_program_slugs       text[],
  p_user_id             uuid                     DEFAULT NULL::uuid,
  p_updated_since       timestamp with time zone DEFAULT NULL::timestamp WITH time zone,
  p_limit               integer                  DEFAULT 1000,
  p_include_counts      boolean                  DEFAULT true,
  p_include_unpublished boolean                  DEFAULT false,
  p_after_spectrum_name text                     DEFAULT NULL::text
)
  RETURNS TABLE (
    spectra                jsonb,
    total_count            bigint,
    total_accessible_count bigint,
    deleted_ids            integer[]
  )
  LANGUAGE plpgsql
  STABLE
  SET plan_cache_mode TO 'force_custom_plan'
  SET statement_timeout TO '120s'
  AS $function$
BEGIN
  RETURN QUERY
  WITH matched AS MATERIALIZED (
    SELECT s.spectrum_id, s.spectrum_name, s.target_name, o.object_name AS object_name, o.object_id AS object_id,
           s.grating, s.filter, s.fits_path, s.file_hash, s.science_hash, s.file_size,
           s.signal_to_noise, s.exposure_time,
           s.cfpipe_version, s.crds_context, s.cal_version, s.date_obs, s.reduced_at,
           s.redshift_auto, s.dq_flags,
           -- program_slug / observation are the trigger-owned row-local copies
           -- of the parent target's (perf T2-A, #504), so they read off the
           -- spectra row; targets is joined only for field and the object link.
           s.program_slug, s.observation, t.field,
           s.created_at,
           -- The row's sync timestamp is the later of its own and its
           -- object's: a row re-sent because the object changed must advance
           -- the client's cursor (MAX of mirrored updated_at) past that change,
           -- or it would be re-sent on every incremental sync. Same pattern
           -- as get_line_fits_for_sync's effective_updated_at.
           GREATEST(s.updated_at, o.updated_at) AS updated_at
    FROM spectra s
    JOIN targets t ON t.target_name = s.target_name
    LEFT JOIN objects o ON o.object_id = t.object_id
    -- Program scope on the row-local column: the keyset walk down
    -- idx_spectra_spectrum_id rejects out-of-scope rows without fetching the
    -- target first (a user with a few programs used to pay a targets lookup
    -- for every spectrum walked past).
    WHERE s.program_slug = ANY(p_program_slugs)
      AND (o.object_id IS NULL OR o.is_active = true)
      -- B1: fail-closed publish gate (this RPC always bypasses RLS). Drafts
      -- sync only for admins opting in; revoked never syncs -- it is the
      -- soft-deleted state and is tombstoned below instead.
      AND (s.deploy_status = 'published'
           OR (p_include_unpublished AND s.deploy_status = 'draft'))
      -- Incremental: the row itself, or its object, changed since the cursor.
      -- The object clause is the resurrection path: a spectrum tombstoned as
      -- a member of a soft-deleted object comes back when the object is
      -- reactivated (which stamps objects.updated_at) even though the
      -- spectrum row did not change. Mirrors get_line_fits_for_sync.
      AND (p_updated_since IS NULL
           OR s.updated_at > p_updated_since
           OR o.updated_at > p_updated_since)
      -- Keyset (#103): spectrum_name is UNIQUE (idx_spectra_spectrum_id), so a
      -- strict > needs no tiebreaker; keep the ordering column UNIQUE.
      AND (p_after_spectrum_name IS NULL OR s.spectrum_name > p_after_spectrum_name)
    ORDER BY s.spectrum_name
    LIMIT p_limit
  ),
  -- First-page counts, gated on p_include_counts (when FALSE the planner
  -- collapses the CTE to One-Time Filter: false). One pass over spectra
  -- yields both numbers: total_count (the incremental window) is a FILTER on
  -- the scan that produces total_accessible_count, and the soft-deleted-
  -- object exclusion is an anti-join against the (tiny, partial-indexed) set
  -- of inactive objects. Previously two spectra x targets x objects hash
  -- joins ran back to back on every first page.
  counts AS (
    SELECT COUNT(*) FILTER (WHERE p_updated_since IS NULL
                              OR s.updated_at > p_updated_since
                              -- same object clause as matched; the recently
                              -- changed objects are a small hashed set
                              OR s.target_name IN (
                                SELECT t.target_name
                                FROM targets t
                                JOIN objects o ON o.object_id = t.object_id
                                WHERE o.updated_at > p_updated_since)) AS total_cnt,
           COUNT(*) AS accessible_cnt
    FROM spectra s
    WHERE p_include_counts
      AND s.program_slug = ANY(p_program_slugs)
      AND (s.deploy_status = 'published'
           OR (p_include_unpublished AND s.deploy_status = 'draft'))
      AND NOT EXISTS (
        SELECT 1
        FROM targets t
        JOIN objects o ON o.object_id = t.object_id
        WHERE t.target_name = s.target_name
          AND o.is_active = false)
  ),
  -- Tombstones (see get_objects_for_sync): first incremental page only.
  deleted AS (
    SELECT COALESCE(array_agg(x.spectrum_id ORDER BY x.spectrum_id), '{}'::INTEGER[]) AS ids
    FROM (
      -- Un-published since the cursor: revoked for everyone, plus a draft an
      -- admin's mirror may carry. set_spectra_deploy_status's write reaches
      -- here because deploy_status is in bump_spectra_updated_at_trigger's
      -- column list.
      SELECT s.spectrum_id
      FROM spectra s
      WHERE p_updated_since IS NOT NULL
        AND p_after_spectrum_name IS NULL
        AND s.program_slug = ANY(p_program_slugs)
        AND s.updated_at > p_updated_since
        AND NOT (s.deploy_status = 'published'
                 OR (p_include_unpublished AND s.deploy_status = 'draft'))
      UNION
      -- Members of an object soft-deleted since the cursor: the spectrum row
      -- itself did not change, so its own updated_at says nothing.
      SELECT s.spectrum_id
      FROM spectra s
      JOIN targets t ON t.target_name = s.target_name
      JOIN objects o ON o.object_id = t.object_id
      WHERE p_updated_since IS NOT NULL
        AND p_after_spectrum_name IS NULL
        AND s.program_slug = ANY(p_program_slugs)
        AND o.is_active = false
        AND o.updated_at > p_updated_since
    ) x
  )
  SELECT
    COALESCE(jsonb_agg(
      jsonb_build_object(
        'spectrum_id', m.spectrum_id,
        'spectrum_name', m.spectrum_name,
        'target_name', m.target_name,
        'object_name', m.object_name,
        'object_id', m.object_id,
        'grating', m.grating,
        'filter', m.filter,
        'fits_path', m.fits_path,
        'file_hash', m.file_hash,
        'science_hash', m.science_hash,
        'file_size', m.file_size,
        'signal_to_noise', m.signal_to_noise,
        'exposure_time', m.exposure_time,
        'cfpipe_version', m.cfpipe_version,
        'crds_context', m.crds_context,
        'cal_version', m.cal_version,
        'date_obs', m.date_obs,
        'reduced_at', m.reduced_at,
        'redshift_auto', m.redshift_auto,
        'dq_flags', m.dq_flags,
        'program_slug', m.program_slug,
        'observation', m.observation,
        'field', m.field,
        'created_at', m.created_at,
        'updated_at', m.updated_at
      )
      -- Keyset (#103): page array must be spectrum_name-ordered (client cursors on
      -- the last element). matched has no post-ORDER joins, but pin it anyway.
      ORDER BY m.spectrum_name
    ), '[]'::jsonb),
    COALESCE((SELECT c.total_cnt FROM counts c), 0)::BIGINT,
    COALESCE((SELECT c.accessible_cnt FROM counts c), 0)::BIGINT,
    (SELECT d.ids FROM deleted d)
  FROM matched m;
END;
$function$;

CREATE OR REPLACE FUNCTION public.release_summary (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '8s'
  AS $function$
DECLARE
  v_schema text;
  v_has_programs boolean;
  v_has_observations boolean;
  v_has_pointings boolean;
  v_out jsonb;
BEGIN
  v_schema := public.release_data_schema(p_tag);
  IF v_schema IS NULL THEN RETURN NULL; END IF;
  v_has_programs := to_regclass(format('%I.programs', v_schema)) IS NOT NULL;
  v_has_observations := to_regclass(format('%I.observations', v_schema)) IS NOT NULL;
  v_has_pointings := to_regclass(format('%I.pointings', v_schema)) IS NOT NULL;
  EXECUTE format($q$
    WITH s AS (
      SELECT program_slug, observation, field, grating, target_name, file_size, crds_context, cfpipe_version, cal_version, reduced_at
      FROM %1$I.spectra
    ),
    obs AS (
      SELECT s.observation, min(s.program_slug) AS program_slug, min(s.field) AS field,
             array_agg(DISTINCT s.grating ORDER BY s.grating) AS gratings,
             count(DISTINCT s.target_name) AS target_count, count(*) AS spectrum_count,
             COALESCE(sum(s.file_size), 0) AS total_size_bytes,
             max(s.crds_context) AS crds_context, max(s.cfpipe_version) AS cfpipe_version,
             max(s.cal_version) AS cal_version, max(s.reduced_at) AS reduced_at
      FROM s GROUP BY s.observation
    ),
    prog AS (
      SELECT s.program_slug, count(DISTINCT s.target_name) AS target_count,
             array_agg(DISTINCT s.grating ORDER BY s.grating) AS gratings,
             array_agg(DISTINCT s.field ORDER BY s.field) AS fields,
             array_agg(DISTINCT s.observation ORDER BY s.observation) AS observations,
             max(s.reduced_at) AS last_reduced_at
      FROM s GROUP BY s.program_slug
    )
    SELECT jsonb_build_object(
      'programs', (SELECT COALESCE(jsonb_agg(jsonb_build_object(
          'slug', p.program_slug, 'target_count', p.target_count, 'gratings', p.gratings, 'fields', p.fields,
          'observations', p.observations, 'n_observations', cardinality(p.observations),
          'last_reduced_at', p.last_reduced_at) || %2$s ORDER BY p.program_slug), '[]'::jsonb) FROM prog p %3$s),
      'observations', (SELECT COALESCE(jsonb_agg(jsonb_build_object(
          'observation', o.observation, 'program_slug', o.program_slug, 'field', o.field, 'gratings', o.gratings,
          'target_count', o.target_count, 'spectrum_count', o.spectrum_count, 'total_size_bytes', o.total_size_bytes,
          'crds_context', o.crds_context, 'cfpipe_version', o.cfpipe_version, 'cal_version', o.cal_version,
          'reduced_at', o.reduced_at) || %4$s || %6$s ORDER BY o.observation), '[]'::jsonb) FROM obs o %5$s),
      'fields', (SELECT COALESCE(jsonb_agg(DISTINCT s.field), '[]'::jsonb) FROM s),
      'gratings', (SELECT COALESCE(jsonb_agg(DISTINCT s.grating), '[]'::jsonb) FROM s),
      'totals', jsonb_build_object(
          'n_programs', (SELECT count(*) FROM prog), 'n_observations', (SELECT count(*) FROM obs),
          'n_objects', (SELECT count(*) FROM %1$I.objects),
          'n_targets', (SELECT count(DISTINCT target_name) FROM s), 'n_spectra', (SELECT count(*) FROM s),
          'total_size_bytes', (SELECT COALESCE(sum(file_size), 0) FROM s),
          'latest_cfpipe_version', (SELECT max(cfpipe_version) FROM s))
    )$q$,
    v_schema,
    CASE WHEN v_has_programs THEN '(to_jsonb(pt) - ''program_slug'')' ELSE '''{}''::jsonb' END,
    CASE WHEN v_has_programs THEN format('LEFT JOIN %I.programs pt ON pt.program_slug = p.program_slug', v_schema) ELSE '' END,
    CASE WHEN v_has_observations THEN '(to_jsonb(ot) - ''observation'' - ''program_slug'' - ''field'' - ''gratings'')' ELSE '''{}''::jsonb' END,
    CASE WHEN v_has_observations THEN format('LEFT JOIN %I.observations ot ON ot.observation = o.observation', v_schema) ELSE '' END,
    -- the pointings of each observation, in the release's own columns (a
    -- release from before the table has none)
    CASE WHEN v_has_pointings
         THEN format('jsonb_build_object(''pointings'', COALESCE((SELECT jsonb_agg(to_jsonb(pt) - ''observation'' ORDER BY pt.pointing_id) FROM %I.pointings pt WHERE pt.observation = o.observation), ''[]''::jsonb))', v_schema)
         ELSE '''{}''::jsonb' END
  ) INTO v_out;
  RETURN v_out;
END;
$function$;

CREATE OR REPLACE FUNCTION public.snapshot_summary (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '8s'
  AS $function$
DECLARE
  v_schema text := public.dr_snapshot_schema(p_tag);
  v_out jsonb;
BEGIN
  IF v_schema IS NULL THEN RETURN NULL; END IF;
  EXECUTE format($q$
    WITH s AS (
      SELECT sp.program_slug, sp.observation, t.field, sp.grating, sp.target_name, sp.file_size,
             sp.crds_context, sp.cfpipe_version, sp.cal_version, sp.reduced_at
      FROM %1$I.spectra sp JOIN %1$I.targets t ON t.target_name = sp.target_name
    ),
    obs AS (
      SELECT s.observation, min(s.program_slug) AS program_slug, min(s.field) AS field,
             array_agg(DISTINCT s.grating ORDER BY s.grating) AS gratings,
             count(DISTINCT s.target_name) AS target_count, count(*) AS spectrum_count,
             COALESCE(sum(s.file_size), 0) AS total_size_bytes,
             max(s.crds_context) AS crds_context, max(s.cfpipe_version) AS cfpipe_version,
             max(s.cal_version) AS cal_version, max(s.reduced_at) AS reduced_at
      FROM s GROUP BY s.observation
    ),
    prog AS (
      SELECT s.program_slug, count(DISTINCT s.target_name) AS target_count,
             array_agg(DISTINCT s.grating ORDER BY s.grating) AS gratings,
             array_agg(DISTINCT s.field ORDER BY s.field) AS fields,
             array_agg(DISTINCT s.observation ORDER BY s.observation) AS observations,
             max(s.reduced_at) AS last_reduced_at
      FROM s GROUP BY s.program_slug
    )
    SELECT jsonb_build_object(
      'programs', (SELECT COALESCE(jsonb_agg(jsonb_build_object(
          'slug', p.program_slug, 'target_count', p.target_count, 'gratings', p.gratings, 'fields', p.fields,
          'observations', p.observations, 'n_observations', cardinality(p.observations),
          'last_reduced_at', p.last_reduced_at, 'program_name', pt.program_name, 'pi_name', pt.pi_name,
          'description', pt.description, 'cycle', pt.cycle, 'is_public', pt.is_public,
          'jwst_program_ids', (SELECT COALESCE(jsonb_agg(DISTINCT ot.jwst_program_id), '[]'::jsonb)
                               FROM %1$I.observations ot
                               WHERE ot.program_slug = p.program_slug AND ot.observation = ANY(p.observations) AND ot.jwst_program_id IS NOT NULL))
          ORDER BY p.program_slug), '[]'::jsonb)
        FROM prog p LEFT JOIN %1$I.programs pt ON pt.program_slug = p.program_slug),
      'observations', (SELECT COALESCE(jsonb_agg(jsonb_build_object(
          'observation', o.observation, 'program_slug', o.program_slug, 'field', o.field, 'gratings', o.gratings,
          'target_count', o.target_count, 'spectrum_count', o.spectrum_count, 'total_size_bytes', o.total_size_bytes,
          'crds_context', o.crds_context, 'cfpipe_version', o.cfpipe_version, 'cal_version', o.cal_version,
          'reduced_at', o.reduced_at, 'jwst_program_id', ot.jwst_program_id, 'pointings', ot.pointings,
          'n_pointings', CASE WHEN jsonb_typeof(ot.pointings) = 'array' THEN jsonb_array_length(ot.pointings) END)
          ORDER BY o.observation), '[]'::jsonb)
        FROM obs o LEFT JOIN %1$I.observations ot ON ot.observation = o.observation),
      'fields', (SELECT COALESCE(jsonb_agg(DISTINCT s.field), '[]'::jsonb) FROM s),
      'gratings', (SELECT COALESCE(jsonb_agg(DISTINCT s.grating), '[]'::jsonb) FROM s),
      'totals', jsonb_build_object(
          'n_programs', (SELECT count(*) FROM prog), 'n_observations', (SELECT count(*) FROM obs),
          'n_objects', (SELECT count(*) FROM %1$I.objects),
          'n_targets', (SELECT count(DISTINCT target_name) FROM s), 'n_spectra', (SELECT count(*) FROM s),
          'total_size_bytes', (SELECT COALESCE(sum(file_size), 0) FROM s),
          'latest_cfpipe_version', (SELECT max(cfpipe_version) FROM s))
    )$q$, v_schema) INTO v_out;
  RETURN v_out;
END;
$function$;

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
   FROM ( VALUES ('objects'::text,'object_id'::text,1,'int64'::text,NULL::text,'Numeric identifier: the key of this table. Other tables refer to it by object_id. Only valid within this catalog; not intended for long-term reference.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'object_name'::text,2,'string'::text,NULL::text,'Coordinate-based object name. spectra.object_name, line_fits.fit_object_name and lines.fit_object_name refer to it.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'field'::text,3,'string'::text,NULL::text,'Field the object is in.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'ra'::text,4,'float64'::text,'deg'::text,'Right ascension (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'dec'::text,5,'float64'::text,'deg'::text,'Declination (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'programs'::text,6,'list'::text,NULL::text,'CAMPFIRE programs with a spectrum of this object in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'observations'::text,7,'list'::text,NULL::text,'Observations with a spectrum of this object in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'gratings'::text,8,'list'::text,NULL::text,'Gratings of the object''s spectra in this catalog (see filters for the filter of each).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'filters'::text,9,'list'::text,NULL::text,'Filters of the object''s spectra in this catalog. Together with gratings: one grating observed with two filters shows once there and twice here.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'n_targets'::text,10,'int64'::text,NULL::text,'Number of targets (one per observation that placed a shutter on the object) with a spectrum in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'n_spectra'::text,11,'int64'::text,NULL::text,'Number of spectra of this object in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'max_snr'::text,12,'float64'::text,NULL::text,'Highest signal_to_noise among the object''s spectra in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'max_exposure_time'::text,13,'float64'::text,'s'::text,'Longest exposure_time among the object''s spectra in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'has_photometry'::text,14,'bool'::text,NULL::text,'Whether the object is matched to a source of a photometric catalog (see the photometry table).'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'photo_z'::text,15,'float64'::text,NULL::text,'Photometric redshift of the matched catalog source.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'photo_z_err_lo'::text,16,'float64'::text,NULL::text,'Lower uncertainty of photo_z.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'photo_z_err_hi'::text,17,'float64'::text,NULL::text,'Upper uncertainty of photo_z.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'redshift'::text,18,'float64'::text,NULL::text,'The object''s best available redshift: redshift_inspected when an inspector set one, else redshift_auto. Empty when redshift_quality is 1 (impossible to determine).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'redshift_quality'::text,19,'int64'::text,NULL::text,'Visual inspection grade of the redshift.'::text,false,ARRAY['catalog'::text, 'release'::text],'{"0": "not inspected", "1": "impossible to determine", "2": "tentative", "3": "probable", "4": "secure"}'::jsonb,NULL::jsonb), ('objects'::text,'redshift_source'::text,20,'string'::text,NULL::text,'Where the redshift comes from. A spectrum name (spectra.spectrum_name): it is that spectrum''s automatic redshift, and the spectrum is in this catalog. ''manual'': an inspector set it. ''external'': it comes from outside this catalog, likely proprietary spectra. Empty when the object has no redshift.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'redshift_inspected'::text,21,'float64'::text,NULL::text,'Redshift set at inspection (typed, or the automatic redshift accepted at inspection). Empty when not inspected.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'inspected_used_auto'::text,22,'bool'::text,NULL::text,'True when redshift_inspected is the automatic redshift (accepted at inspection), false when an inspector overrode it manually.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'redshift_auto'::text,23,'float64'::text,NULL::text,'Automatic redshift: the template-fit redshift of the object''s best spectrum (PRISM preferred, then the medium and high-resolution gratings; a grating redshift that agrees with the PRISM one replaces it).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'redshift_auto_spectrum_id'::text,24,'int64'::text,NULL::text,'Numeric identifier (spectra.spectrum_id) of the spectrum redshift_auto was taken from. Empty when that spectrum is not in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'last_inspected_at'::text,25,'timestamp'::text,NULL::text,'Time of the last inspection (UTC, ISO 8601).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'last_inspected_by'::text,26,'string'::text,NULL::text,'Name of the inspector at the last inspection.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'reviewed_spectrum_ids'::text,27,'list<int64>'::text,NULL::text,'Numeric identifiers (spectra.spectrum_id) of the spectra of this catalog that were available to the inspector at the last inspection.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'spectrum_id'::text,1,'int64'::text,NULL::text,'Numeric identifier: the key of this table. line_fits.spectrum_id and lines.spectrum_id refer to it. Only valid within this catalog; not intended for long-term reference.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'spectrum_name'::text,2,'string'::text,NULL::text,'Spectrum name: observation, grating, filter and MSA ID. files.spectrum_name, line_fits.spectrum_name and lines.spectrum_name refer to it.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'target_name'::text,3,'string'::text,NULL::text,'Target name: the observation and MSA ID.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'object_id'::text,4,'int64'::text,NULL::text,'Numeric identifier of the object this spectrum belongs to (objects.object_id). Empty if the target has no object.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'object_name'::text,5,'string'::text,NULL::text,'Name of that object (objects.object_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'program_slug'::text,6,'string'::text,NULL::text,'Program the spectrum comes from.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'observation'::text,7,'string'::text,NULL::text,'Observation the spectrum comes from.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'field'::text,8,'string'::text,NULL::text,'Field of the target.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'grating'::text,9,'string'::text,NULL::text,'NIRSpec disperser.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'filter'::text,10,'string'::text,NULL::text,'NIRSpec filter.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'signal_to_noise'::text,11,'float64'::text,NULL::text,'Peak signal-to-noise of the extracted 1D spectrum.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'exposure_time'::text,12,'float64'::text,'s'::text,'Effective exposure time (FITS keyword EFFEXPTM).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'redshift_auto'::text,13,'float64'::text,NULL::text,'Redshift derived from automatic template-fitting of this spectrum.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'chi2_min'::text,14,'float64'::text,NULL::text,'Chi-squared of the best template fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'confidence'::text,15,'float64'::text,NULL::text,'Confidence of the template-fit redshift.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'dq_flags'::text,16,'int64'::text,NULL::text,'Data quality flags of the spectrum (bitmask; the bits are listed in model_columns and a release''s docs/data-model.md).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,'{"1": "chip_gap: spectrum affected by a detector chip gap", "2": "contamination: contamination from a nearby source or open shutter", "4": "stuck_shutter: possible stuck closed shutter", "8": "multiple_sources: multiple sources in the slitlet", "16": "no_detection: no source detected in the spectrum", "32": "low_snr: low signal-to-noise ratio", "64": "spectral_overlap: spectral overlap in a grating spectrum", "128": "prism_corrupted: PRISM data corrupted or unusable", "256": "grating_corrupted: grating data corrupted or unusable"}'::jsonb), ('spectra'::text,'date_obs'::text,17,'string'::text,NULL::text,'Date of the observation.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'reduced_at'::text,18,'timestamp'::text,NULL::text,'Time the spectrum was reduced (UTC).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'cfpipe_version'::text,19,'string'::text,NULL::text,'Version of the CAMPFIRE pipeline that reduced it.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'cal_version'::text,20,'string'::text,NULL::text,'Version of the calibration software (the jwst package for JWST data).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'crds_context'::text,21,'string'::text,NULL::text,'CRDS calibration context.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'file_size'::text,22,'int64'::text,'byte'::text,'Size of the spec.fits file.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'file_hash'::text,23,'string'::text,NULL::text,'sha256 of the spec.fits as reduced (including all header info).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'science_hash'::text,24,'string'::text,NULL::text,'sha256 of the science content within spec.fits (extensions with data, science-relevant header keywords).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'spectrum_id'::text,1,'int64'::text,NULL::text,'Numeric identifier of the fitted spectrum (spectra.spectrum_id): the key of this table.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'spectrum_name'::text,2,'string'::text,NULL::text,'Name of the fitted spectrum (spectra.spectrum_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'target_name'::text,3,'string'::text,NULL::text,'Target of the fitted spectrum (spectra.target_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'fit_object_name'::text,4,'string'::text,NULL::text,'Name of the object the redshift was taken from (objects.object_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'program_slug'::text,5,'string'::text,NULL::text,'Program the spectrum comes from.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'observation'::text,6,'string'::text,NULL::text,'Observation the spectrum comes from.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'grating'::text,7,'string'::text,NULL::text,'NIRSpec disperser.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'z_used'::text,8,'float64'::text,NULL::text,'Redshift the lines were fit at.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'z_source'::text,9,'string'::text,NULL::text,'Where z_used came from: ''inspected'' (the object''s redshift at the time) or ''auto'' (the spectrum''s template-fit redshift).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'z_quality'::text,10,'int64'::text,NULL::text,'Inspection grade of the object when the fit was made.'::text,false,ARRAY['catalog'::text, 'release'::text],'{"0": "not inspected", "1": "impossible to determine", "2": "tentative", "3": "probable", "4": "secure"}'::jsonb,NULL::jsonb), ('line_fits'::text,'z_fit'::text,11,'float64'::text,NULL::text,'Redshift from the global line velocity.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'z_fit_err'::text,12,'float64'::text,NULL::text,'Uncertainty of z_fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'dv'::text,13,'float64'::text,'km / s'::text,'Global velocity offset of the lines relative to z_used.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'dv_err'::text,14,'float64'::text,'km / s'::text,'Uncertainty of dv.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'sigma_v'::text,15,'float64'::text,'km / s'::text,'Global intrinsic velocity dispersion of the lines.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'sigma_v_err'::text,16,'float64'::text,'km / s'::text,'Uncertainty of sigma_v.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'kin_source'::text,17,'string'::text,NULL::text,'How the global kinematics were set: ''anchor'' (from the strongest line complexes), ''default'', or ''none''.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'n_lines'::text,18,'int64'::text,NULL::text,'Number of lines with a flux measurement.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'n_detected'::text,19,'int64'::text,NULL::text,'Number of lines above the detection threshold.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'n_broad'::text,20,'int64'::text,NULL::text,'Number of accepted broad components.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'chi2'::text,21,'float64'::text,NULL::text,'Chi-squared summed over the fitted windows.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'dof'::text,22,'int64'::text,NULL::text,'Degrees of freedom summed over the fitted windows.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'f_lsf'::text,23,'float64'::text,NULL::text,'Scale applied to the nominal resolution curve for the line-spread function.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'fit_version'::text,24,'string'::text,NULL::text,'Version of the line-fit algorithm.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'cfpipe_version'::text,25,'string'::text,NULL::text,'Version of the CAMPFIRE pipeline that made the fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'fitted_at'::text,26,'timestamp'::text,NULL::text,'Time of the fit (UTC).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'spectrum_hash'::text,27,'string'::text,NULL::text,'sha256 of the spectrum file the fit was made on.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'spectrum_science_hash'::text,28,'string'::text,NULL::text,'Science-content sha256 of that spectrum file.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'stale_redshift'::text,29,'bool'::text,NULL::text,'True when the object''s redshift or grade has changed since the fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'stale_spectrum'::text,30,'bool'::text,NULL::text,'True when the spectrum has been re-reduced since the fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'spectrum_id'::text,1,'int64'::text,NULL::text,'Numeric identifier of the fitted spectrum (spectra.spectrum_id, line_fits.spectrum_id).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'spectrum_name'::text,2,'string'::text,NULL::text,'Name of the fitted spectrum (spectra.spectrum_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'fit_object_name'::text,3,'string'::text,NULL::text,'Name of the object the fit''s redshift was taken from (objects.object_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'object_id'::text,4,'int64'::text,NULL::text,'Numeric identifier of the object the fitted spectrum belongs to (objects.object_id).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'line'::text,5,'string'::text,NULL::text,'Line name (e.g. OIII5007). A doublet total has its own name.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'label'::text,6,'string'::text,NULL::text,'Display label of the line.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'component'::text,7,'string'::text,NULL::text,'''narrow'', ''broad'' or ''doublet''.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'wave_rest'::text,8,'float64'::text,'Angstrom'::text,'Rest wavelength (vacuum).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'wave_obs'::text,9,'float64'::text,'um'::text,'Observed wavelength of the fitted line.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'flux'::text,10,'float64'::text,'erg / (s cm2)'::text,'Line flux.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'flux_err'::text,11,'float64'::text,'erg / (s cm2)'::text,'Uncertainty of flux.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'snr'::text,12,'float64'::text,NULL::text,'flux / flux_err.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'ew_rest'::text,13,'float64'::text,'Angstrom'::text,'Rest-frame equivalent width. Empty when the continuum is undetected (flags bit 128).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'ew_rest_err'::text,14,'float64'::text,'Angstrom'::text,'Uncertainty of ew_rest.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'cont'::text,15,'float64'::text,'erg / (s cm2 Angstrom)'::text,'Continuum flux density at the line.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'cont_err'::text,16,'float64'::text,'erg / (s cm2 Angstrom)'::text,'Uncertainty of cont.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'dv'::text,17,'float64'::text,'km / s'::text,'Velocity offset of the line relative to the fit''s z_used.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'dv_err'::text,18,'float64'::text,'km / s'::text,'Uncertainty of dv. Empty when dv was fixed.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'sigma_v'::text,19,'float64'::text,'km / s'::text,'Intrinsic velocity dispersion of the line.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'sigma_v_err'::text,20,'float64'::text,'km / s'::text,'Uncertainty of sigma_v. Empty when sigma_v was fixed.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'sigma_lsf_kms'::text,21,'float64'::text,'km / s'::text,'Instrumental dispersion (line-spread function) at the line.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'flags'::text,22,'int64'::text,NULL::text,'Bitmask describing how the line was fit (the bits are listed in model_columns and a release''s docs/data-model.md).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,'{"1": "tied: flux is ratio-tied to its doublet primary", "2": "blended: unresolved, folded into a blend primary; no flux of its own", "4": "blend: this line''s flux includes blended companions", "8": "edge: fit window truncated by the valid wavelength range", "16": "kin_global: velocity offset and width fixed to the spectrum''s global kinematics", "32": "kin_default: velocity offset and width fixed to defaults (no anchoring complex)", "64": "broad: a broad component was accepted on this line", "128": "no_continuum: continuum undetected at the line; no equivalent width", "256": "fit_failed: nonlinear refinement failed; the grid/linear solution is kept", "512": "masked: more than 30% of the window pixels were masked", "1024": "sigma_unresolved: intrinsic width not constrained by the line-spread function", "2048": "resolved: doublet total whose members were fit as separate components"}'::jsonb), ('lines'::text,'complex'::text,23,'int64'::text,NULL::text,'Index of the group of lines fitted together that this line belongs to, within its spectrum''s fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'blend_into'::text,24,'string'::text,NULL::text,'Name of the line this one is folded into when unresolved (flags bit 2).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'tied_to'::text,25,'string'::text,NULL::text,'Name of the line this one''s kinematics are tied to.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'members'::text,26,'list'::text,NULL::text,'For a doublet total: the two lines it was built from.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'chi2'::text,27,'float64'::text,NULL::text,'Chi-squared of the line''s complex (repeats on every line of the complex).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'dof'::text,28,'int64'::text,NULL::text,'Degrees of freedom of the line''s complex.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'npix'::text,29,'int64'::text,NULL::text,'Number of pixels in the line''s complex.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'match_id'::text,1,'int64'::text,NULL::text,'Match number: the key of this table.'::text,true,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'object_id'::text,2,'int64'::text,NULL::text,'Numeric identifier of the matched object (objects.object_id).'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'programs'::text,3,'list'::text,NULL::text,'CAMPFIRE programs with a spectrum of the object in this catalog.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'field'::text,4,'string'::text,NULL::text,'Field of the catalog.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'catalog_name'::text,5,'string'::text,NULL::text,'Name and version of the photometric catalog.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'catalog_id'::text,6,'string'::text,NULL::text,'Source identifier in that catalog.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'ra'::text,7,'float64'::text,'deg'::text,'Right ascension of the catalog source (ICRS).'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'dec'::text,8,'float64'::text,'deg'::text,'Declination of the catalog source (ICRS).'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'match_distance_arcsec'::text,9,'float64'::text,'arcsec'::text,'Separation between the object and the catalog source.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'photo_z'::text,10,'float64'::text,NULL::text,'Photometric redshift from the catalog.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'photo_z_err_lo'::text,11,'float64'::text,NULL::text,'Lower uncertainty of photo_z.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'photo_z_err_hi'::text,12,'float64'::text,NULL::text,'Upper uncertainty of photo_z.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'has_pz'::text,13,'bool'::text,NULL::text,'Whether the catalog provides a redshift probability distribution for the source.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'match_id'::text,1,'int64'::text,NULL::text,'Match number (catalog_matches.match_id).'::text,true,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'object_id'::text,2,'int64'::text,NULL::text,'Numeric identifier of the matched object (objects.object_id).'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'band'::text,3,'string'::text,NULL::text,'Band, as the catalog names it (photometry_bands.band).'::text,true,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'flux'::text,4,'float64'::text,'uJy'::text,'Flux density in the band. Empty where the catalog has no measurement.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'flux_err'::text,5,'float64'::text,'uJy'::text,'Uncertainty of flux.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'snr'::text,6,'float64'::text,NULL::text,'flux / flux_err; empty when flux_err is missing or not positive.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'mag'::text,7,'float64'::text,'mag(AB)'::text,'AB magnitude, 23.9 - 2.5 log10(flux / uJy); empty for a flux that is not positive.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry_bands'::text,'catalog_name'::text,1,'string'::text,NULL::text,'Photometric catalog, with its version (catalog_matches.catalog_name).'::text,true,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry_bands'::text,'band'::text,2,'string'::text,NULL::text,'Band (photometry.band).'::text,true,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry_bands'::text,'wav'::text,3,'float64'::text,'um'::text,'Effective wavelength of the band.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry_bands'::text,'wav_min'::text,4,'float64'::text,'um'::text,'Short-wavelength edge of the band.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('photometry_bands'::text,'wav_max'::text,5,'float64'::text,'um'::text,'Long-wavelength edge of the band.'::text,false,ARRAY['catalog'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'program_slug'::text,1,'string'::text,NULL::text,'CAMPFIRE identifier of the program: the key of this table. spectra.program_slug and observations.program_slug refer to it.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'program_name'::text,2,'string'::text,NULL::text,'Name of the program.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'pi_name'::text,3,'string'::text,NULL::text,'Principal investigator(s) of the program.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'cycle'::text,4,'int64'::text,NULL::text,'JWST cycle of the program.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'jwst_program_ids'::text,5,'list<int64>'::text,NULL::text,'JWST program numbers (STScI) of the program''s observations in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'description'::text,6,'string'::text,NULL::text,'Short description of the program.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('observations'::text,'observation'::text,1,'string'::text,NULL::text,'CAMPFIRE identifier of the observation: the key of this table. spectra.observation refers to it.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('observations'::text,'program_slug'::text,2,'string'::text,NULL::text,'Program of the observation (programs.program_slug).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('observations'::text,'field'::text,3,'string'::text,NULL::text,'Field the observation is in.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('observations'::text,'jwst_program_id'::text,4,'int64'::text,NULL::text,'JWST program number (STScI) of the observation.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('observations'::text,'n_pointings'::text,5,'int64'::text,NULL::text,'Number of MSA pointings of the observation.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'observation'::text,1,'string'::text,NULL::text,'Observation the pointing belongs to (observations.observation).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'pointing_id'::text,2,'int64'::text,NULL::text,'Number of the pointing within its observation, from 1: with observation, the key of this table. Only valid within this catalog.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'msa_metadata_id'::text,3,'int64'::text,NULL::text,'MSA metadata ID of the mask configuration (MSAMETID; the smallest, when the pointing''s exposures carry several).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'msa_metadata_file'::text,4,'string'::text,NULL::text,'Name of the MSA metadata file of the mask (MSAMETFL).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'visit_ids'::text,5,'list'::text,NULL::text,'JWST visit identifiers of the pointing. Empty for a pointing recorded by its mask alone.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'jwst_program_id'::text,6,'int64'::text,NULL::text,'JWST program number (STScI) the pointing was observed under.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'jwst_observation_ids'::text,7,'list'::text,NULL::text,'JWST observation numbers of the pointing within its program.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'ra'::text,8,'float64'::text,'deg'::text,'Right ascension of the center of the MSA (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'dec'::text,9,'float64'::text,'deg'::text,'Declination of the center of the MSA (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'position_angle'::text,10,'float64'::text,'deg'::text,'Position angle of the aperture, east of north.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'gratings'::text,11,'list'::text,NULL::text,'Dispersers observed at the pointing.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'filters'::text,12,'list'::text,NULL::text,'Filters observed at the pointing.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'n_exposures'::text,13,'int64'::text,NULL::text,'Number of exposures taken at the pointing.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'n_dithers'::text,14,'int64'::text,NULL::text,'Number of dither (nod) positions.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'exposure_time'::text,15,'float64'::text,'s'::text,'Total exposure time of the pointing, all dispersers together.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'date_obs_start'::text,16,'string'::text,NULL::text,'UTC start of the first exposure (ISO 8601).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'date_obs_end'::text,17,'string'::text,NULL::text,'UTC start of the last exposure (ISO 8601).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'footprint'::text,18,'list<float64>'::text,'deg'::text,'Outline of the four MSA quadrants on the sky: 32 numbers, the right ascension and declination of the four corners of quadrant 1, then of quadrants 2, 3 and 4.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'shutter_id'::text,1,'int64'::text,NULL::text,'Numeric identifier: the key of this table. Only valid within this catalog.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'target_name'::text,2,'string'::text,NULL::text,'Target the aperture was placed for (spectra.target_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'observation'::text,3,'string'::text,NULL::text,'Observation of the target (observations.observation).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'field'::text,4,'string'::text,NULL::text,'Field of the observation.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'source_id'::text,5,'int64'::text,NULL::text,'Source number of the target in the MSA configuration.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'ra'::text,6,'float64'::text,'deg'::text,'Right ascension of the aperture center (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'dec'::text,7,'float64'::text,'deg'::text,'Declination of the aperture center (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'position_angle'::text,8,'float64'::text,'deg'::text,'Position angle of the aperture on the sky, east of north.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'shutter_idx'::text,9,'int64'::text,NULL::text,'Index of the shutter within its slitlet.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'dither_id'::text,10,'int64'::text,NULL::text,'Nod position the row belongs to.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'shutter_state'::text,11,'string'::text,NULL::text,'Role of the shutter.'::text,false,ARRAY['catalog'::text, 'release'::text],'{"open": "open, on sky", "source": "holds the target", "stuck_closed": "failed closed"}'::jsonb,NULL::jsonb), ('shutters'::text,'aperture_name'::text,12,'string'::text,NULL::text,'Aperture: MSA for a micro-shutter, else the fixed slit (for example S200A2).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'aperture_width_arcsec'::text,13,'float64'::text,'arcsec'::text,'Extent of the aperture across the slit (dispersion direction).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'aperture_height_arcsec'::text,14,'float64'::text,'arcsec'::text,'Extent of the aperture along the slit (spatial direction).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'path'::text,1,'string'::text,NULL::text,'Path of the file within the release: the key of this table.'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'url'::text,2,'string'::text,NULL::text,'Address the file downloads from, signed out. Empty while the release''s copy is not made.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'size_bytes'::text,3,'int64'::text,'byte'::text,'Size of the file as it downloads.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'sha256'::text,4,'string'::text,NULL::text,'sha256 (hex) of the file as it downloads. Empty for a compressed mosaic whose download checksum is not recorded.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'product_type'::text,5,'string'::text,NULL::text,'Kind of product (e.g. nirspec_spec: the spectrum FITS file; nirspec_lines: the line-fit FITS file; <instrument>_mosaic: a mosaic; <instrument>_mosaic_manifest: what a mosaic was built from).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'instrument'::text,6,'string'::text,NULL::text,'Instrument the file is from: nirspec, or the imaging instrument (nircam, miri, ...). Empty for a file of no instrument.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'spectrum_name'::text,7,'string'::text,NULL::text,'Name of the spectrum the file belongs to (spectra.spectrum_name). Empty for field-level files.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'program_slug'::text,8,'string'::text,NULL::text,'Program the file comes from. Empty for field-level files.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'field'::text,9,'string'::text,NULL::text,'Field of the file, for imaging products.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'component'::text,10,'string'::text,NULL::text,'Part of the release the file belongs to (nirspec, or <instrument>/<field> for an imaging instrument''s files of the field).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'science_hash'::text,11,'string'::text,NULL::text,'sha256 of the science content, for spectrum and line-fit FITS files (spectra.science_hash).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'stamped'::text,12,'bool'::text,NULL::text,'True when the file''s FITS header carries the release name (CMPFRDR); its bytes then differ from the file as reduced (spectra.file_hash) by that one header card.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'decompressed_sha256'::text,13,'string'::text,NULL::text,'sha256 (hex) of the file once decompressed, for a file stored gzipped (a mosaic): the hash fixed when the release was frozen, against which the decompressed file is verified. Empty for a file that is not stored gzipped.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'instrument'::text,1,'string'::text,NULL::text,'Instrument of the mosaic (nircam, miri, ...).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'telescope'::text,2,'string'::text,NULL::text,'Telescope the instrument is on (JWST, HST).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'field'::text,3,'string'::text,NULL::text,'Field of the mosaic.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'tile'::text,4,'string'::text,NULL::text,'Tile of the field the mosaic covers (''full'': the whole field).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'filter'::text,5,'string'::text,NULL::text,'Filter of the mosaic.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'pixel_scale'::text,6,'string'::text,NULL::text,'Pixel scale of the mosaic (e.g. 30mas).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'epoch'::text,7,'string'::text,NULL::text,'Epoch of a single-epoch mosaic. Empty for the mosaic of all epochs.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'sci_path'::text,8,'string'::text,NULL::text,'Path of the science image (in a release, files.path).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'err_path'::text,9,'string'::text,NULL::text,'Path of the uncertainty image (in a release, files.path).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'wht_path'::text,10,'string'::text,NULL::text,'Path of the weight image (in a release, files.path).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'srcmask_path'::text,11,'string'::text,NULL::text,'Path of the source mask (in a release, files.path).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'size_bytes'::text,12,'int64'::text,'byte'::text,'Size of the mosaic''s files together, as they download.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'instrument'::text,1,'string'::text,NULL::text,'Instrument of the mosaic (mosaics.instrument).'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'field'::text,2,'string'::text,NULL::text,'Field of the mosaic (mosaics.field).'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'tile'::text,3,'string'::text,NULL::text,'Tile of the mosaic (mosaics.tile).'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'filter'::text,4,'string'::text,NULL::text,'Filter of the mosaic (mosaics.filter).'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'pixel_scale'::text,5,'string'::text,NULL::text,'Pixel scale of the mosaic (mosaics.pixel_scale).'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'epoch'::text,6,'string'::text,NULL::text,'Epoch of the mosaic (mosaics.epoch). Empty for the mosaic of all epochs.'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'exposure'::text,7,'string'::text,NULL::text,'File name of the calibrated exposure that was drizzled into the mosaic.'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'visit'::text,8,'string'::text,NULL::text,'Visit of the exposure (for JWST, the first part of its name: program, observation, visit). Empty when the telescope has no such unit.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'detector'::text,9,'string'::text,NULL::text,'Detector of the exposure.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'date_obs'::text,10,'string'::text,NULL::text,'Date of the exposure (UTC), from its header.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'program_id'::text,11,'string'::text,NULL::text,'Program of the exposure as its archive numbers it (a JWST or HST program ID), from its header.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'calibration_software_version'::text,12,'string'::text,NULL::text,'Version of the observatory''s calibration software the exposure was processed with.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'calibration_context'::text,13,'string'::text,NULL::text,'Reference-file context the exposure was calibrated with (for JWST, the CRDS context). Empty when the calibration records none.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'mosaic_pipeline_version'::text,14,'string'::text,NULL::text,'CAMPFIRE pipeline version that built the mosaic.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'manifest_path'::text,15,'string'::text,NULL::text,'Path of the mosaic''s manifest file, which holds the full record (files.path).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'field'::text,1,'string'::text,NULL::text,'Field name: the key of this table. mosaics.field refers to it.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'display_name'::text,2,'string'::text,NULL::text,'Display name of the field.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'ra'::text,3,'float64'::text,'deg'::text,'Right ascension of the field center (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'dec'::text,4,'float64'::text,'deg'::text,'Declination of the field center (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'filters'::text,5,'list'::text,NULL::text,'Filters of the field''s mosaics.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'tiles'::text,6,'list'::text,NULL::text,'Tiles of the field (mosaics.tile).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'epochs'::text,7,'list'::text,NULL::text,'Epochs of the field (mosaics.epoch).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'jwst_program_ids'::text,8,'list<int64>'::text,NULL::text,'JWST program numbers (STScI) of the field''s imaging.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'hst_program_ids'::text,9,'list<int64>'::text,NULL::text,'HST proposal numbers (STScI) of the field''s imaging.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'roman_program_ids'::text,10,'list<int64>'::text,NULL::text,'Roman program numbers of the field''s imaging.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'coverage_area_arcmin2'::text,11,'float64'::text,'arcmin2'::text,'Area of the sky the field''s mosaics cover.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb)) v(table_name, column_name, "position", type, unit, description, is_key, surfaces, value_labels, bit_labels);

CREATE VIEW "catalog"."model_version" AS  SELECT major,
    minor
   FROM ( VALUES (2,0)) v(major, minor);

CREATE MATERIALIZED VIEW "public"."mv_observations_overview"
  AS  WITH stats AS (
         SELECT t.observation,
            t.program_slug,
            count(DISTINCT t.target_name) AS target_count,
            count(s_1.spectrum_id) AS spectrum_count,
            (COALESCE(sum(s_1.file_size), (0)::numeric))::bigint AS total_size_bytes,
            array_agg(DISTINCT s_1.grating ORDER BY s_1.grating) FILTER (WHERE (s_1.grating IS NOT NULL)) AS gratings
           FROM (public.targets t
             LEFT JOIN public.spectra s_1 ON (((s_1.target_name = t.target_name) AND (s_1.deploy_status = 'published'::text))))
          WHERE t.has_published_spectrum
          GROUP BY t.observation, t.program_slug
        )
 SELECT o.observation,
    o.program_slug,
    p.program_name,
    o.field,
    p.cycle,
        CASE
            WHEN (COALESCE(array_length(s.gratings, 1), 0) > 0) THEN s.gratings
            ELSE COALESCE(o.gratings, ARRAY[]::text[])
        END AS gratings,
    COALESCE(jsonb_array_length(o.pointings), 0) AS pointing_count,
    o.pointings,
    COALESCE(s.target_count, (0)::bigint) AS target_count,
    COALESCE(s.spectrum_count, (0)::bigint) AS spectrum_count,
    COALESCE(s.total_size_bytes, (0)::bigint) AS total_size_bytes,
    full_dep.crds_context,
    full_dep.cfpipe_version,
    full_dep.cal_version,
    full_dep.reduced_at,
    full_dep.deployed_at,
    full_dep.deployed_by_username,
    full_dep.deployed_by_full_name,
    COALESCE(patches.n_patches, 0) AS n_patches_since_full,
    patches.last_patch_at
   FROM ((((public.observations o
     JOIN public.programs p ON ((p.program_slug = o.program_slug)))
     LEFT JOIN stats s ON (((s.observation = o.observation) AND (s.program_slug = o.program_slug))))
     LEFT JOIN LATERAL ( SELECT d.crds_context,
            d.cfpipe_version,
            d.cal_version,
            d.reduced_at,
            d.deployed_at,
            up.username AS deployed_by_username,
            up.full_name AS deployed_by_full_name
           FROM (public.deployments d
             LEFT JOIN public.user_profiles up ON ((up.user_id = d.deployed_by)))
          WHERE ((d.observation = o.observation) AND (d.source_ids_filter IS NULL) AND (d.status = 'published'::text))
          ORDER BY d.deployed_at DESC
         LIMIT 1) full_dep ON (true))
     LEFT JOIN LATERAL ( SELECT (count(*))::integer AS n_patches,
            max(d.deployed_at) AS last_patch_at
           FROM public.deployments d
          WHERE ((d.observation = o.observation) AND (d.source_ids_filter IS NOT NULL) AND (d.status = 'published'::text) AND ((full_dep.deployed_at IS NULL) OR (d.deployed_at > full_dep.deployed_at)))) patches ON (true));

REVOKE ALL ON TABLE "public"."mv_observations_overview" FROM "anon", "authenticated";

CREATE UNIQUE INDEX mv_observations_overview_observation ON public.mv_observations_overview USING btree (observation);

COMMENT ON VIEW "catalog"."model_columns" IS 'The columns of the data model''s tables, in table order: type, unit, description, whether the column is part of the key, its surfaces, and the labels of an enumeration or a bitmask. A wide table''s per-band columns are one template row each (<band>_<field>).';

COMMENT ON VIEW "catalog"."model_version" IS 'Version of the live catalog''s tables as (major, minor): the same as public.catalog_model_version().';

GRANT EXECUTE ON FUNCTION "public"."get_observation_stats"(text[], boolean) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."get_observation_stats"(text[], boolean) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_observation_stats"(text[], boolean) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_observation_stats"(text[], boolean) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."get_observations_overview"(text[], boolean) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."get_observations_overview"(text[], boolean) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_observations_overview"(text[], boolean) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_observations_overview"(text[], boolean) TO "service_role";

REVOKE ALL ON TABLE "public"."mv_observations_overview" FROM "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."mv_observations_overview" TO "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."mv_observations_overview" TO "service_role";

GRANT SELECT ON TABLE "catalog"."model_columns" TO "anon", "authenticated", "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."model_version" TO "anon", "authenticated", "campfire_reader", "service_role";

SET lock_timeout = '5s';
SET statement_timeout = '60s';

SET local check_function_bodies = off;

ALTER TABLE "public"."dr_fields"
  ADD COLUMN "footprints" jsonb NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE "public"."dr_fields"
  ADD COLUMN "regions" jsonb NOT NULL DEFAULT '[]'::jsonb;

ALTER TABLE "public"."fields"
  ADD COLUMN "footprints" jsonb NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE "public"."fields"
  ADD COLUMN "regions" jsonb NOT NULL DEFAULT '[]'::jsonb;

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
      INSERT INTO dr_fields (tag, field, display_name, filters, tiles, fiducial_tiles, epochs, programs, jwst_program_ids, hst_program_ids, roman_program_ids, file_globs, center_ra, center_dec, config, coverage_area_arcmin2, coverage_area_deg2, expmap_pixel_scale_arcsec, instrument_coverage, footprints, regions, latest_deployment_id, created_at, config_hash, config_updated_at, retired_at)
      SELECT p_tag, f.field, f.display_name, f.filters, f.tiles, f.fiducial_tiles, f.epochs, f.programs, f.jwst_program_ids, f.hst_program_ids, f.roman_program_ids, f.file_globs, f.center_ra, f.center_dec, f.config, f.coverage_area_arcmin2, f.coverage_area_deg2, f.expmap_pixel_scale_arcsec, f.instrument_coverage, f.footprints, f.regions, f.latest_deployment_id, f.created_at, f.config_hash, f.config_updated_at, f.retired_at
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

CREATE OR REPLACE FUNCTION public.set_field_footprint (
  p_field      text,
  p_instrument text,
  p_footprint  jsonb
)
  RETURNS void
  LANGUAGE plpgsql
  SET search_path TO 'public'
  AS $function$
BEGIN
  IF p_instrument IS NULL OR p_instrument NOT IN ('nircam', 'miri', 'acswfc', 'wfc3ir') THEN
    RAISE EXCEPTION 'set_field_footprint: % is not an imaging instrument (nircam, miri, acswfc, wfc3ir)', COALESCE(p_instrument, 'NULL')
      USING ERRCODE = '22023';
  END IF;
  IF p_footprint IS NULL OR jsonb_typeof(p_footprint) <> 'object'
     OR jsonb_typeof(p_footprint -> 'rings') IS DISTINCT FROM 'array' THEN
    RAISE EXCEPTION 'set_field_footprint: the footprint must be a JSON object with an array of rings' USING ERRCODE = '22023';
  END IF;
  UPDATE fields
     SET footprints = footprints || jsonb_build_object(p_instrument, p_footprint)
   WHERE field = p_field;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'set_field_footprint: no field % (or not permitted)', p_field
      USING ERRCODE = 'P0002';
  END IF;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."set_field_footprint"(text, text, jsonb) FROM PUBLIC, "anon";

COMMENT ON FUNCTION "public"."set_field_footprint"(text, text, jsonb) IS 'Record the outline of one imaging instrument''s coverage of a field (fields.footprints, one key per instrument), from its <field>_layout.json at deploy. SECURITY INVOKER: the admin write policy of fields is the gate.';

GRANT EXECUTE ON FUNCTION "public"."set_field_footprint"(text, text, jsonb) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."set_field_footprint"(text, text, jsonb) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."set_field_footprint"(text, text, jsonb) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."set_field_footprint"(text, text, jsonb) TO "service_role";

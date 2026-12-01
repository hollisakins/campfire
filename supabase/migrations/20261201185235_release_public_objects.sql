SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- A release publishes each object's redshift and grade as frozen and says
-- where the redshift comes from (dr_object_redshift_source, the objects
-- export's redshift_source). A sign-off stamps only the spectra the
-- signing-off user can access (stamp_reviewed_spectra).
SET local check_function_bodies = off;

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
    SELECT o.object_id,
           jsonb_build_object(
             'id', o.id, 'object_id', o.object_id, 'field', o.field, 'ra', o.ra, 'dec', o.dec,
             -- program membership scoped to THIS partition: the file is handed
             -- to any holder of p_partition, who must not learn which other
             -- (possibly proprietary) programs share the object (Codex on #600)
             'programs', (SELECT COALESCE(array_agg(hp ORDER BY hp), '{}'::text[]) FROM unnest(o.evidence_programs) hp WHERE hp = ANY (v_progs)),
             'evidence_programs', (SELECT COALESCE(array_agg(hp ORDER BY hp), '{}'::text[]) FROM unnest(o.evidence_programs) hp WHERE hp = ANY (v_progs)),
             -- aggregates scoped to this partition's program (the live scoped
             -- sync shape for a caller holding that one program)
             'observations', COALESCE(agg.observations, '{}'::text[]),
             'gratings', COALESCE(agg.gratings, '{}'::text[]),
             'n_targets', COALESCE(agg.n_targets, 0), 'n_spectra', COALESCE(agg.n_spectra, 0),
             'max_snr', agg.max_snr, 'max_exposure_time', agg.max_exposure_time,
             'photo_z', o.photo_z, 'photo_z_err_lo', o.photo_z_err_lo, 'photo_z_err_hi', o.photo_z_err_hi,
             'has_photometry', o.has_photometry,
             -- the anchor spectrum's id only when it is one of this program's
             -- the automatic redshift's source spectrum, only when it is one of
             -- the file's programs
             'z_source_spectrum_id', CASE WHEN EXISTS (
                 SELECT 1 FROM dr_spectra zs
                 JOIN dr_targets zt ON zt.tag = zs.tag AND zt.target_id = zs.target_id
                 WHERE zs.tag = o.tag AND zt.object_id = o.id
                   AND zs.id = o.z_source_spectrum_id AND zs.program_slug = ANY (v_progs)) THEN o.z_source_spectrum_id END,
             -- The redshift and grade are the collaboration's, as frozen,
             -- whichever spectra they rest on; redshift_source says whether the
             -- file's programs hold the evidence (dr_object_redshift_source).
             'redshift_auto', o.redshift_auto, 'redshift_inspected', o.redshift_inspected,
             'redshift', o.redshift, 'redshift_quality', o.redshift_quality,
             'inspected_used_auto', o.inspected_used_auto,
             'redshift_source', public.dr_object_redshift_source(p_tag, o.id, v_progs),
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
                               JOIN dr_targets rt ON rt.tag = rs.tag AND rt.target_id = rs.target_id
                               WHERE rs.tag = o.tag AND rt.object_id = o.id AND rs.program_slug = ANY (v_progs)
                                 AND rs.id = v))
               ELSE NULL::jsonb END)
    FROM dr_objects o
    LEFT JOIN LATERAL (
      SELECT count(*) AS n_spectra, count(DISTINCT s.target_id) AS n_targets,
             array_agg(DISTINCT s.grating ORDER BY s.grating) AS gratings,
             array_agg(DISTINCT s.observation ORDER BY s.observation) AS observations,
             max(s.signal_to_noise) AS max_snr, max(s.exposure_time) AS max_exposure_time
      FROM dr_spectra s
      JOIN dr_targets t ON t.tag = s.tag AND t.target_id = s.target_id
      WHERE s.tag = o.tag AND t.object_id = o.id AND s.program_slug = ANY (v_progs)
    ) agg ON true
    WHERE o.tag = p_tag AND o.evidence_programs && v_progs
      AND (p_after IS NULL OR o.object_id > p_after)
    ORDER BY o.object_id
    LIMIT p_limit;

  ELSIF p_stream = 'spectra' THEN
    RETURN QUERY
    SELECT s.spectrum_id,
           jsonb_build_object(
             'id', s.id, 'spectrum_id', s.spectrum_id, 'target_id', s.target_id,
             'object_id', o.object_id, 'object_db_id', o.id,
             'grating', s.grating, 'filter', s.filter, 'fits_path', s.fits_path,
             'file_hash', s.file_hash, 'science_hash', s.science_hash, 'file_size', s.file_size,
             'signal_to_noise', s.signal_to_noise, 'exposure_time', s.exposure_time,
             'cfpipe_version', s.cfpipe_version, 'crds_context', s.crds_context,
             'jwst_version', s.jwst_version, 'date_obs', s.date_obs, 'reduced_at', s.reduced_at,
             'redshift_auto', s.redshift_auto, 'chi2_min', s.chi2_min, 'confidence', s.confidence,
             'dq_flags', s.dq_flags, 'program_slug', s.program_slug, 'observation', s.observation,
             -- the frozen target's field: an objectless spectrum has no object row
             'field', COALESCE(t.field, o.field))
    FROM dr_spectra s
    LEFT JOIN dr_targets t ON t.tag = s.tag AND t.target_id = s.target_id
    LEFT JOIN dr_objects o ON o.tag = s.tag AND o.id = t.object_id
    WHERE s.tag = p_tag AND s.program_slug = ANY (v_progs)
      AND (p_after IS NULL OR s.spectrum_id > p_after)
    ORDER BY s.spectrum_id
    LIMIT p_limit;

  ELSIF p_stream = 'line_fits' THEN
    RETURN QUERY
    SELECT f.spectrum_id::text,
           jsonb_build_object(
             'spectrum_id', f.spectrum_id, 'spectrum_name', s.spectrum_id,
             -- target / grating / program / observation of the FROZEN spectrum,
             -- not the fit's denormalized copies (stale after a correction)
             'target_id', s.target_id, 'grating', s.grating,
             'program_slug', s.program_slug, 'observation', s.observation,
             'object_id', f.object_id, 'object_version', f.object_version,
             'z_used', f.z_used, 'z_source', f.z_source, 'z_quality', f.z_quality,
             'z_fit', f.z_fit, 'z_fit_err', f.z_fit_err, 'dv', f.dv, 'dv_err', f.dv_err,
             'sigma_v', f.sigma_v, 'sigma_v_err', f.sigma_v_err, 'kin_source', f.kin_source,
             'n_lines', f.n_lines, 'n_detected', f.n_detected, 'n_broad', f.n_broad,
             'chi2', f.chi2, 'dof', f.dof, 'lines', public.lines_jsonb_of(f.spectrum_id, p_tag), 'fit_version', f.fit_version,
             'cfpipe_version', f.cfpipe_version, 'f_lsf', f.f_lsf,
             'spectrum_hash', f.spectrum_hash, 'spectrum_science_hash', f.spectrum_science_hash,
             'fitted_at', f.fitted_at, 'stale_redshift', f.stale_redshift, 'stale_spectrum', f.stale_spectrum)
    FROM dr_line_fits f
    JOIN dr_spectra s ON s.tag = f.tag AND s.id = f.spectrum_id
    WHERE f.tag = p_tag AND s.program_slug = ANY (v_progs)
      AND (p_after IS NULL OR f.spectrum_id > p_after::integer)
    ORDER BY f.spectrum_id
    LIMIT p_limit;

  ELSIF p_stream = 'photometry' THEN
    RETURN QUERY
    SELECT ph.id::text,
           jsonb_build_object(
             -- scoped to this partition, as in the objects stream: the file
             -- must not reveal the object's other programs (Codex on #600)
             'id', ph.id, 'object_id', ph.object_id,
             'programs', (SELECT COALESCE(array_agg(hp ORDER BY hp), '{}'::text[]) FROM unnest(o.evidence_programs) hp WHERE hp = ANY (v_progs)),
             'field', ph.field, 'catalog_name', ph.catalog_name, 'catalog_id', ph.catalog_id,
             'ra', ph.ra, 'dec', ph.dec, 'match_distance_arcsec', ph.match_distance_arcsec,
             'photometry', public.bands_jsonb_of(ph.id, p_tag), 'photo_z', ph.photo_z,
             'photo_z_err_lo', ph.photo_z_err_lo, 'photo_z_err_hi', ph.photo_z_err_hi, 'has_pz', ph.has_pz)
    FROM dr_catalog_matches ph
    JOIN dr_objects o ON o.tag = ph.tag AND o.id = ph.object_id
    WHERE ph.tag = p_tag AND o.evidence_programs && v_progs
      AND (p_after IS NULL OR ph.id > p_after::integer)
    ORDER BY ph.id
    LIMIT p_limit;

  ELSIF p_stream = 'manifest' THEN
    RETURN QUERY
    SELECT m.storage_key,
           jsonb_build_object(
             'storage_key', m.storage_key, 'component', m.component,
             'program_slug', m.program_slug, 'field', m.field, 'product_type', m.product_type,
             'spectrum_id', m.spectrum_id, 'backend', m.backend, 'bucket', m.bucket,
             'content_hash', m.content_hash, 'science_hash', m.science_hash,
             'size_bytes', m.size_bytes, 'archive_key', m.archive_key,
             'byte_state', m.byte_state, 'stamped_hash', m.stamped_hash)
    FROM dr_manifest m
    WHERE m.tag = p_tag
      -- 'public': the files of the public programs (component files stay their own)
      AND CASE WHEN p_partition = 'public' THEN m.program_slug = ANY (v_progs)
               ELSE COALESCE(m.program_slug, m.component) = p_partition END
      AND (p_after IS NULL OR m.storage_key > p_after)
    ORDER BY m.storage_key
    LIMIT p_limit;

  ELSE
    RAISE EXCEPTION 'unknown export stream % (objects, spectra, line_fits, photometry, manifest)', p_stream;
  END IF;
END;
$function$;

CREATE OR REPLACE FUNCTION public.dr_object_redshift_source (
  p_tag       text,
  p_object_id integer,
  p_programs  text[]
)
  RETURNS text
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  WITH o AS (
    SELECT d.redshift::numeric(10,6) AS z, d.redshift_inspected, d.inspected_used_auto, d.reviewed_spectrum_ids,
           d.z_source_spectrum_id, d.evidence_programs
    FROM dr_objects d WHERE d.tag = p_tag AND d.id = p_object_id
  ),
  m AS (   -- the object's frozen spectra; in_release: of a program the release holds
    SELECT s.id, s.spectrum_id AS name, s.redshift_auto, s.program_slug = ANY (p_programs) AS in_release
    FROM dr_targets t JOIN dr_spectra s ON s.tag = t.tag AND s.target_id = t.target_id
    WHERE t.tag = p_tag AND t.object_id = p_object_id
  ),
  f AS (
    SELECT o.*,
           -- an automatic value: never inspected, or accepted as it was at sign-off
           (o.redshift_inspected IS NULL OR o.inspected_used_auto) AS automatic,
           -- the spectrum that carries exactly this value, the freeze's own choice first
           -- (objects.redshift keeps six decimals; a spectrum's automatic
           -- redshift is compared at that precision)
           (SELECT m.name FROM m WHERE m.in_release AND round(m.redshift_auto::numeric, 6) = o.z
            ORDER BY (m.id = o.z_source_spectrum_id) DESC, m.id LIMIT 1) AS carried_by,
           EXISTS (SELECT 1 FROM m WHERE NOT m.in_release AND round(m.redshift_auto::numeric, 6) = o.z) AS carried_outside,
           EXISTS (SELECT 1 FROM m WHERE m.in_release AND o.z > -1
                     AND abs(m.redshift_auto - o.z::double precision) / (1.0 + o.z::double precision) < 0.01) AS release_agrees,
           CASE WHEN COALESCE(cardinality(o.reviewed_spectrum_ids), 0) > 0
                THEN EXISTS (SELECT 1 FROM unnest(o.reviewed_spectrum_ids) v
                             WHERE NOT EXISTS (SELECT 1 FROM m WHERE m.in_release AND m.id = v))
                ELSE NOT (o.evidence_programs <@ p_programs) END AS outside_in_view
    FROM o
  )
  SELECT CASE
           WHEN f.z IS NULL THEN NULL
           WHEN f.automatic AND f.carried_by IS NOT NULL THEN f.carried_by
           WHEN f.automatic AND f.carried_outside THEN 'external'
           -- never inspected, and no spectrum carries the value
           WHEN f.redshift_inspected IS NULL THEN CASE WHEN f.evidence_programs <@ p_programs THEN NULL ELSE 'external' END
           -- set by an inspector
           WHEN f.outside_in_view AND NOT f.release_agrees THEN 'external'
           ELSE 'manual'
         END
  FROM f;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_object_redshift_source"(text, integer, text[]) FROM PUBLIC, "anon", "authenticated";

CREATE OR REPLACE FUNCTION public.stamp_reviewed_spectra()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
    IF NEW.last_inspected_at IS NOT NULL
       AND NEW.last_inspected_at IS DISTINCT FROM OLD.last_inspected_at THEN
        NEW.reviewed_spectrum_ids := COALESCE((
            SELECT array_agg(s.id ORDER BY s.id)
            FROM targets t
            JOIN spectra s ON s.target_id = t.target_id
            WHERE t.object_id = NEW.id
              AND s.deploy_status = 'published'
              -- only what the signing-off user could see: the function runs
              -- as its owner, so the member read is not narrowed by RLS. A
              -- sign-off with no user (service role) stamps every member.
              AND (auth.uid() IS NULL OR s.program_slug = ANY (public.accessible_program_slugs()))
        ), '{}'::integer[]);
        NEW.needs_review := false;
    END IF;
    RETURN NEW;
END;
$function$;

COMMENT ON FUNCTION "public"."dr_object_redshift_source"(text, integer, text[]) IS 'Where a frozen object''s redshift comes from, for a release holding the given programs: the name of the release spectrum whose automatic redshift it is, ''manual'' (set by an inspector), ''external'' (not traceable to a spectrum in the release), or NULL. Internal to the export functions and the service role.';

REVOKE ALL ON FUNCTION "public"."dr_object_redshift_source"(text, integer, text[]) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_object_redshift_source"(text, integer, text[]) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_object_redshift_source"(text, integer, text[]) TO "service_role";

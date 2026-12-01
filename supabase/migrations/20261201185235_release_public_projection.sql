SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- The public projection of a release: the evidence rule for objects with
-- public and proprietary spectra, and line fits that follow the published
-- redshift (dr_public_overrides, dr_public_omitted_fits, dr_export_rows).
SET local check_function_bodies = off;

CREATE OR REPLACE FUNCTION public.dr_export_partitions (
  p_tag text
)
  RETURNS TABLE (
    stream      text,
    partition   text,
    storage_key text,
    n_rows      bigint
  )
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '120s'
  AS $function$
DECLARE
  v_pub text[] := dr_public_programs(p_tag);
BEGIN
  PERFORM dr_require_admin();
  RETURN QUERY
  WITH counts AS (
    -- A release is public: one file per table, 'public', for the programs
    -- public at the freeze (dr_public_programs). Proprietary programs frozen
    -- with it are not exported.
    SELECT x.stream, 'public'::text AS partition, x.n FROM (
      SELECT 'objects'::text AS stream, count(*) AS n FROM dr_objects o WHERE o.tag = p_tag AND o.evidence_programs && v_pub
      UNION ALL
      SELECT 'spectra', count(*) FROM dr_spectra s WHERE s.tag = p_tag AND s.program_slug = ANY (v_pub)
      UNION ALL
      SELECT 'line_fits', count(*) FROM dr_line_fits f JOIN dr_spectra s ON s.tag = f.tag AND s.id = f.spectrum_id
      WHERE f.tag = p_tag AND s.program_slug = ANY (v_pub)
        AND f.spectrum_id NOT IN (SELECT x.spectrum_id FROM dr_public_omitted_fits(p_tag) x)
      UNION ALL
      SELECT 'photometry', count(*) FROM dr_catalog_matches ph
      JOIN dr_objects o ON o.tag = ph.tag AND o.id = ph.object_id
      WHERE ph.tag = p_tag AND o.evidence_programs && v_pub
      UNION ALL
      SELECT 'manifest', count(*) FROM dr_manifest m
      WHERE m.tag = p_tag AND m.component <> 'page' AND m.program_slug = ANY (v_pub)
        AND NOT (m.product_type LIKE 'nirspec\_lines%'
                 AND m.spectrum_id IN (SELECT x.spectrum_name FROM dr_public_omitted_fits(p_tag) x))
    ) x WHERE x.n > 0
    UNION ALL
    -- field-level files (no program): one file list per component. The
    -- release page document (component 'page') is served by the release
    -- page, not exported.
    SELECT 'manifest', m.component, count(*)
    FROM dr_manifest m WHERE m.tag = p_tag AND m.component <> 'page' AND m.program_slug IS NULL
    GROUP BY m.component
  )
  SELECT c.stream, c.partition, dr_export_key(p_tag, c.stream, c.partition), c.n
  FROM counts c
  ORDER BY c.stream, c.partition;
END;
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
             -- A mixed object (ov) is published under the evidence rule
             -- (dr_public_overrides); every other object as frozen.
             -- the anchor spectrum's id only when it is one of the file's programs
             'z_source_spectrum_id', CASE
               WHEN ov.object_id IS NOT NULL THEN ov.z_source_spectrum_id
               WHEN EXISTS (
                 SELECT 1 FROM dr_spectra zs
                 JOIN dr_targets zt ON zt.tag = zs.tag AND zt.target_id = zs.target_id
                 WHERE zs.tag = o.tag AND zt.object_id = o.id
                   AND zs.id = o.z_source_spectrum_id AND zs.program_slug = ANY (v_progs)) THEN o.z_source_spectrum_id END,
             'redshift_auto', CASE WHEN ov.object_id IS NOT NULL THEN ov.redshift_auto ELSE o.redshift_auto END,
             'redshift_inspected', CASE WHEN ov.object_id IS NOT NULL THEN ov.redshift_inspected ELSE o.redshift_inspected END,
             'redshift', CASE WHEN ov.object_id IS NOT NULL THEN ov.redshift ELSE o.redshift END,
             'redshift_quality', CASE WHEN ov.object_id IS NOT NULL THEN ov.redshift_quality ELSE o.redshift_quality END,
             'inspected_used_auto', CASE WHEN ov.object_id IS NOT NULL THEN ov.inspected_used_auto ELSE o.inspected_used_auto END,
             -- what the grade rests on: 'public' (the spectra in view were
             -- public), 'corroborated' (kept because the named public spectrum
             -- agrees, one grade lower), 'withheld'; null when not inspected
             'redshift_evidence', CASE WHEN ov.object_id IS NOT NULL THEN ov.redshift_evidence
                                       WHEN o.redshift_quality >= 1 THEN 'public' END,
             'redshift_evidence_spectrum_id', ov.evidence_spectrum_id,
             'last_inspected_at', CASE WHEN ov.redshift_evidence = 'withheld' THEN NULL ELSE o.last_inspected_at END,
             'last_inspected_by', CASE WHEN ov.redshift_evidence = 'withheld' THEN NULL ELSE o.last_inspected_by END,
             'version', o.version, 'is_active', o.is_active,
             'needs_review', CASE WHEN ov.redshift_evidence = 'withheld' THEN false ELSE o.needs_review END,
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
    LEFT JOIN (SELECT x.* FROM dr_public_overrides(p_tag) x WHERE p_partition = 'public') ov ON ov.object_id = o.id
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
             -- the grade as the release publishes it for a corroborated redshift
             'z_used', f.z_used, 'z_source', f.z_source,
             'z_quality', CASE WHEN ov.redshift_evidence = 'corroborated' THEN ov.redshift_quality ELSE f.z_quality END,
             'z_fit', f.z_fit, 'z_fit_err', f.z_fit_err, 'dv', f.dv, 'dv_err', f.dv_err,
             'sigma_v', f.sigma_v, 'sigma_v_err', f.sigma_v_err, 'kin_source', f.kin_source,
             'n_lines', f.n_lines, 'n_detected', f.n_detected, 'n_broad', f.n_broad,
             'chi2', f.chi2, 'dof', f.dof, 'lines', public.lines_jsonb_of(f.spectrum_id, p_tag), 'fit_version', f.fit_version,
             'cfpipe_version', f.cfpipe_version, 'f_lsf', f.f_lsf,
             'spectrum_hash', f.spectrum_hash, 'spectrum_science_hash', f.spectrum_science_hash,
             'fitted_at', f.fitted_at, 'stale_redshift', f.stale_redshift, 'stale_spectrum', f.stale_spectrum)
    FROM dr_line_fits f
    JOIN dr_spectra s ON s.tag = f.tag AND s.id = f.spectrum_id
    LEFT JOIN dr_targets lt ON lt.tag = s.tag AND lt.target_id = s.target_id
    LEFT JOIN (SELECT x.* FROM dr_public_overrides(p_tag) x WHERE p_partition = 'public') ov ON ov.object_id = lt.object_id
    WHERE f.tag = p_tag AND s.program_slug = ANY (v_progs)
      -- a fit made at a redshift the release does not publish is left out
      AND NOT COALESCE(ov.redshift_changed, false)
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
                 -- the file of a line fit the release leaves out goes with it
                 AND NOT (m.product_type LIKE 'nirspec\_lines%'
                          AND m.spectrum_id IN (SELECT x.spectrum_name FROM dr_public_omitted_fits(p_tag) x))
               ELSE COALESCE(m.program_slug, m.component) = p_partition END
      AND (p_after IS NULL OR m.storage_key > p_after)
    ORDER BY m.storage_key
    LIMIT p_limit;

  ELSE
    RAISE EXCEPTION 'unknown export stream % (objects, spectra, line_fits, photometry, manifest)', p_stream;
  END IF;
END;
$function$;

CREATE OR REPLACE FUNCTION public.dr_public_omitted_fits (
  p_tag text
)
  RETURNS TABLE (
    spectrum_id   integer,
    spectrum_name text
  )
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT s.id, s.spectrum_id
  FROM dr_public_overrides(p_tag) ov
  JOIN dr_targets t ON t.tag = p_tag AND t.object_id = ov.object_id
  JOIN dr_spectra s ON s.tag = p_tag AND s.target_id = t.target_id
  WHERE ov.redshift_changed;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_public_omitted_fits"(text) FROM PUBLIC, "anon", "authenticated";

CREATE OR REPLACE FUNCTION public.dr_public_overrides (
  p_tag text
)
  RETURNS TABLE (
    object_id            integer,
    redshift_auto        double precision,
    z_source_spectrum_id integer,
    redshift_inspected   double precision,
    redshift_quality     integer,
    redshift             double precision,
    inspected_used_auto  boolean,
    redshift_evidence    text,
    evidence_spectrum_id integer,
    redshift_changed     boolean
  )
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  WITH pub AS (SELECT dr_public_programs(p_tag) AS slugs),
  mixed AS MATERIALIZED (
    SELECT o.id, o.redshift_quality AS q, o.redshift AS z_ref, o.redshift_inspected AS z_insp,
           o.inspected_used_auto, o.reviewed_spectrum_ids,
           o.redshift_auto AS frozen_auto, o.z_source_spectrum_id AS frozen_anchor
    FROM dr_objects o, pub
    WHERE o.tag = p_tag AND o.evidence_programs && pub.slugs AND NOT (o.evidence_programs <@ pub.slugs)
  ),
  m AS MATERIALIZED (   -- the public spectra of each mixed object
    SELECT o.id AS obj_id, s.id, s.redshift_auto AS z, s.exposure_time,
           CASE s.grating
             WHEN 'PRISM' THEN 0 WHEN 'G395M' THEN 1 WHEN 'G395H' THEN 2
             WHEN 'G235M' THEN 3 WHEN 'G235H' THEN 4 WHEN 'G140M' THEN 5
             WHEN 'G140H' THEN 6 ELSE 7 END AS prio
    FROM mixed o
    JOIN dr_targets t ON t.tag = p_tag AND t.object_id = o.id
    JOIN dr_spectra s ON s.tag = p_tag AND s.target_id = t.target_id
    CROSS JOIN pub
    WHERE s.program_slug = ANY (pub.slugs)
  ),
  mz AS (SELECT * FROM m WHERE z IS NOT NULL),
  pz AS (
    SELECT DISTINCT ON (obj_id) obj_id, z AS prism_z FROM mz WHERE prio = 0
    ORDER BY obj_id, exposure_time DESC NULLS LAST, id
  ),
  base AS (
    SELECT DISTINCT ON (obj_id) obj_id, id, z FROM mz
    ORDER BY obj_id, prio, exposure_time DESC NULLS LAST, id
  ),
  refined AS (
    SELECT DISTINCT ON (mz.obj_id) mz.obj_id, mz.id, mz.z
    FROM mz JOIN pz ON pz.obj_id = mz.obj_id
    WHERE mz.prio BETWEEN 1 AND 6 AND abs(mz.z - pz.prism_z) / (1.0 + pz.prism_z) < 0.01
    ORDER BY mz.obj_id, mz.prio, mz.exposure_time DESC NULLS LAST, mz.id
  ),
  zsrc AS (
    SELECT b.obj_id, COALESCE(rf.id, b.id) AS id, COALESCE(rf.z, b.z) AS z
    FROM base b LEFT JOIN refined rf ON rf.obj_id = b.obj_id
  ),
  judged AS (
    SELECT o.*,
           -- the automatic redshift stands when its anchor is a public spectrum;
           -- otherwise it is the rule's answer over the public spectra
           CASE WHEN ap.is_public THEN o.frozen_auto ELSE zsrc.z END AS auto_z,
           CASE WHEN ap.is_public THEN o.frozen_anchor ELSE zsrc.id END AS auto_id,
           -- an inspected redshift: a grade 2 to 4 and the redshift it grades
           (o.q IN (2, 3, 4) AND o.z_ref IS NOT NULL) AS inspected,
           (COALESCE(cardinality(o.reviewed_spectrum_ids), 0) > 0
            AND NOT EXISTS (SELECT 1 FROM unnest(o.reviewed_spectrum_ids) v
                            WHERE NOT EXISTS (SELECT 1 FROM m WHERE m.obj_id = o.id AND m.id = v))) AS all_public,
           (SELECT c.id FROM mz c
            WHERE c.obj_id = o.id AND o.z_ref > -1 AND abs(c.z - o.z_ref) / (1.0 + o.z_ref) < 0.01
            ORDER BY abs(c.z - o.z_ref), c.id LIMIT 1) AS corroborating
    FROM mixed o LEFT JOIN zsrc ON zsrc.obj_id = o.id
    CROSS JOIN LATERAL (SELECT EXISTS (SELECT 1 FROM m WHERE m.obj_id = o.id AND m.id = o.frozen_anchor) AS is_public) ap
  ),
  ruled AS (
    SELECT j.*,
           CASE WHEN j.q = 1 THEN 'public'
                WHEN NOT j.inspected THEN NULL
                WHEN j.all_public THEN 'public'
                WHEN j.corroborating IS NOT NULL THEN 'corroborated'
                ELSE 'withheld' END AS evidence
    FROM judged j
  ),
  shaped AS (
    SELECT r.*,
           CASE WHEN r.evidence IN ('public', 'corroborated') AND r.q <> 1 THEN r.z_ref END AS out_insp,
           CASE WHEN r.q = 1 THEN 1
                WHEN r.evidence = 'public' THEN r.q
                WHEN r.evidence = 'corroborated' THEN CASE r.q WHEN 4 THEN 3 ELSE 2 END
                ELSE 0 END AS out_q
    FROM ruled r
  )
  SELECT s.id, s.auto_z, s.auto_id, s.out_insp, s.out_q,
         CASE WHEN s.out_q = 1 THEN NULL ELSE COALESCE(s.out_insp, s.auto_z) END,
         (s.out_insp IS NOT NULL AND s.inspected_used_auto),
         s.evidence,
         CASE WHEN s.evidence = 'corroborated' THEN s.corroborating END,
         (CASE WHEN s.out_q = 1 THEN NULL ELSE COALESCE(s.out_insp, s.auto_z) END) IS DISTINCT FROM s.z_ref
  FROM shaped s
  -- an object none of whose public spectra exist is not in the release
  WHERE EXISTS (SELECT 1 FROM m WHERE m.obj_id = s.id);
$function$;

REVOKE ALL ON FUNCTION "public"."dr_public_overrides"(text) FROM PUBLIC, "anon", "authenticated";

COMMENT ON FUNCTION "public"."dr_public_omitted_fits"(text) IS 'The spectra whose line fit (row and file) a release leaves out: spectra of an object whose published redshift differs from the frozen one. Internal to the export functions and the service role.';

COMMENT ON FUNCTION "public"."dr_public_overrides"(text) IS 'The public projection of a release''s mixed objects (spectra from public and proprietary programs): the redshift, grade and evidence the public release gives each, by the evidence rule (inspected redshift kept when every spectrum in view at sign-off is public; kept one grade lower when a public spectrum''s automatic redshift agrees; otherwise withheld; Impossible always kept). Internal to the export functions and the service role.';

REVOKE ALL ON FUNCTION "public"."dr_public_omitted_fits"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_public_omitted_fits"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_public_omitted_fits"(text) TO "service_role";

REVOKE ALL ON FUNCTION "public"."dr_public_overrides"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_public_overrides"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_public_overrides"(text) TO "service_role";

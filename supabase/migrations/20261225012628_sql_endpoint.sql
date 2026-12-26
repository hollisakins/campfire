SET lock_timeout = '5s';
SET statement_timeout = '60s';
SET local check_function_bodies = off;

DROP VIEW "catalog"."catalog_matches";

DROP VIEW "catalog"."fields";

DROP VIEW "catalog"."line_fits";

DROP VIEW "catalog"."lines";

DROP VIEW "catalog"."mosaics";

DROP VIEW "catalog"."objects";

DROP VIEW "catalog"."observations";

DROP VIEW "catalog"."photometry_bands";

DROP VIEW "catalog"."photometry";

DROP VIEW "catalog"."pointings";

DROP VIEW "catalog"."programs";

DROP VIEW "catalog"."shutters";

DROP VIEW "catalog"."spectra";

CREATE TABLE "public"."sql_sessions" (
  "backend_pid"   integer                  NOT NULL,
  "user_id"       uuid                     NOT NULL,
  "program_slugs" text[],
  "opened_at"     timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT "sql_sessions_pkey" PRIMARY KEY (backend_pid)
);

ALTER TABLE "public"."sql_sessions"
  ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE "public"."sql_sessions" FROM "anon", "authenticated", "service_role";

CREATE OR REPLACE FUNCTION public.sql_reader_password()
  RETURNS text
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE v_password text := replace(gen_random_uuid()::text || gen_random_uuid()::text, '-', '');
BEGIN
  IF EXISTS (SELECT 1 FROM pg_db_role_setting, unnest(setconfig) c
             WHERE c LIKE 'app.settings.jwt_secret=_%'
               AND c <> 'app.settings.jwt_secret=super-secret-jwt-token-with-at-least-32-characters-long') THEN
    RAISE EXCEPTION 'app.settings.jwt_secret is a database setting, which any SQL can read: remove it before serving SQL';
  END IF;
  EXECUTE format('ALTER ROLE campfire_reader LOGIN PASSWORD %L', v_password);
  RETURN v_password;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."sql_reader_password"() FROM PUBLIC, "anon", "authenticated";

CREATE OR REPLACE FUNCTION public.sql_reader_programs()
  RETURNS text[]
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$ SELECT program_slugs FROM sql_sessions WHERE backend_pid = pg_backend_pid(); $function$;

REVOKE ALL ON FUNCTION "public"."sql_reader_programs"() FROM PUBLIC, "anon", "authenticated";

CREATE OR REPLACE FUNCTION public.sql_session_close (
  p_backend_pid integer
)
  RETURNS void
  LANGUAGE sql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$ DELETE FROM sql_sessions WHERE backend_pid = p_backend_pid; $function$;

REVOKE ALL ON FUNCTION "public"."sql_session_close"(integer) FROM PUBLIC, "anon", "authenticated";

CREATE OR REPLACE FUNCTION public.sql_session_open (
  p_backend_pid   integer,
  p_user_id       uuid,
  p_program_slugs text[]
)
  RETURNS void
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
BEGIN
  DELETE FROM sql_sessions WHERE opened_at < now() - interval '10 minutes';
  INSERT INTO sql_sessions (backend_pid, user_id, program_slugs) VALUES (p_backend_pid, p_user_id, p_program_slugs)
  ON CONFLICT (backend_pid) DO UPDATE
    SET user_id = EXCLUDED.user_id, program_slugs = EXCLUDED.program_slugs, opened_at = now();
END;
$function$;

REVOKE ALL ON FUNCTION "public"."sql_session_open"(integer, uuid, text[]) FROM PUBLIC, "anon", "authenticated";

CREATE VIEW "catalog"."fields" WITH (security_barrier=true) AS  SELECT field,
    display_name,
    center_ra AS ra,
    center_dec AS "dec",
    filters,
    tiles,
    epochs,
    jwst_program_ids,
    hst_program_ids,
    roman_program_ids,
    coverage_area_arcmin2
   FROM public.fields f
  WHERE ((EXISTS ( SELECT 1
           FROM public.mosaics ms
          WHERE ((ms.field = f.field) AND (ms.deploy_status = 'published'::text)))) AND (( SELECT public.sql_reader_programs() AS sql_reader_programs) IS NOT NULL));

CREATE VIEW "catalog"."line_fits" WITH (security_barrier=true) AS  SELECT f.spectrum_id,
    s.spectrum_name,
    s.target_name,
    f.fit_object_name,
    s.program_slug,
    s.observation,
    s.grating,
    f.z_used,
    f.z_source,
    f.z_quality,
    f.z_fit,
    f.z_fit_err,
    f.dv,
    f.dv_err,
    f.sigma_v,
    f.sigma_v_err,
    f.kin_source,
    f.n_lines,
    f.n_detected,
    f.n_broad,
    f.chi2,
    f.dof,
    f.f_lsf,
    f.fit_version,
    f.cfpipe_version,
    f.fitted_at,
    f.spectrum_hash,
    f.spectrum_science_hash,
    f.stale_redshift,
    public.line_fit_stale_spectrum(s.file_hash, s.science_hash, f.spectrum_hash, f.spectrum_science_hash) AS stale_spectrum
   FROM (public.line_fits f
     JOIN public.spectra s ON ((s.spectrum_id = f.spectrum_id)))
  WHERE ((s.program_slug = ANY (( SELECT public.sql_reader_programs() AS sql_reader_programs)::text[])) AND (s.deploy_status = 'published'::text));

CREATE VIEW "catalog"."lines" WITH (security_barrier=true) AS  SELECT l.spectrum_id,
    s.spectrum_name,
    f.fit_object_name,
    o.object_id,
    l.line,
    l.label,
    l.component,
    l.wave_rest,
    l.wave_obs,
    l.flux,
    l.flux_err,
    l.snr,
    l.ew_rest,
    l.ew_rest_err,
    l.cont,
    l.cont_err,
    l.dv,
    l.dv_err,
    l.sigma_v,
    l.sigma_v_err,
    l.sigma_lsf_kms,
    l.flags,
    l.complex,
    l.blend_into,
    l.tied_to,
    l.members,
    l.chi2,
    l.dof,
    l.npix
   FROM (((public.lines l
     JOIN public.line_fits f ON ((f.spectrum_id = l.spectrum_id)))
     JOIN public.spectra s ON ((s.spectrum_id = l.spectrum_id)))
     LEFT JOIN public.objects o ON (((o.object_id = l.object_id) AND (o.programs && ( SELECT public.sql_reader_programs() AS sql_reader_programs)) AND o.is_active AND o.has_published_spectrum)))
  WHERE ((s.program_slug = ANY (( SELECT public.sql_reader_programs() AS sql_reader_programs)::text[])) AND (s.deploy_status = 'published'::text));

CREATE VIEW "catalog"."mosaics" WITH (security_barrier=true) AS  SELECT instrument,
        CASE instrument
            WHEN 'nircam'::text THEN 'JWST'::text
            WHEN 'miri'::text THEN 'JWST'::text
            WHEN 'acswfc'::text THEN 'HST'::text
            WHEN 'wfc3ir'::text THEN 'HST'::text
            ELSE NULL::text
        END AS telescope,
    field,
    tile,
    filter,
    pixel_scale,
    NULLIF(epoch, ''::text) AS epoch,
    max(regexp_replace(file_path, '^data/products/'::text, ''::text)) FILTER (WHERE (extension = 'sci'::text)) AS sci_path,
    max(regexp_replace(file_path, '^data/products/'::text, ''::text)) FILTER (WHERE (extension = 'err'::text)) AS err_path,
    max(regexp_replace(file_path, '^data/products/'::text, ''::text)) FILTER (WHERE (extension = 'wht'::text)) AS wht_path,
    max(regexp_replace(file_path, '^data/products/'::text, ''::text)) FILTER (WHERE (extension = 'srcmask'::text)) AS srcmask_path,
    (sum(file_size))::bigint AS size_bytes
   FROM public.mosaics ms
  WHERE ((deploy_status = 'published'::text) AND (( SELECT public.sql_reader_programs() AS sql_reader_programs) IS NOT NULL))
  GROUP BY instrument, field, tile, filter, pixel_scale, epoch;

CREATE VIEW "catalog"."objects" WITH (security_barrier=true) AS  SELECT o.object_id,
    o.object_name,
    o.field,
    o.ra,
    o."dec",
    COALESCE(a.programs, '{}'::text[]) AS programs,
    COALESCE(a.observations, '{}'::text[]) AS observations,
    COALESCE(a.gratings, '{}'::text[]) AS gratings,
    COALESCE(a.filters, '{}'::text[]) AS filters,
    a.n_targets,
    a.n_spectra,
    a.max_snr,
    a.max_exposure_time,
    o.has_photometry,
    o.photo_z,
    o.photo_z_err_lo,
    o.photo_z_err_hi,
    (o.redshift)::double precision AS redshift,
    o.redshift_quality,
    public.redshift_source_rule(o.redshift, o.redshift_inspected, o.inspected_used_auto, o.reviewed_spectrum_ids, o.redshift_auto_spectrum_id, a.member_ids, a.member_names, a.member_z_autos, a.member_in_view) AS redshift_source,
    (o.redshift_inspected)::double precision AS redshift_inspected,
    o.inspected_used_auto,
    o.redshift_auto,
        CASE
            WHEN (o.redshift_auto_spectrum_id = ANY (a.visible_ids)) THEN o.redshift_auto_spectrum_id
            ELSE NULL::integer
        END AS redshift_auto_spectrum_id,
    o.last_inspected_at,
    o.last_inspected_by,
        CASE
            WHEN (o.reviewed_spectrum_ids IS NOT NULL) THEN ARRAY( SELECT v.v
               FROM unnest(o.reviewed_spectrum_ids) v(v)
              WHERE (v.v = ANY (a.visible_ids))
              ORDER BY v.v)
            ELSE NULL::integer[]
        END AS reviewed_spectrum_ids
   FROM (public.objects o
     CROSS JOIN LATERAL ( SELECT array_agg(DISTINCT s.program_slug ORDER BY s.program_slug) FILTER (WHERE (s.program_slug = ANY (( SELECT public.sql_reader_programs() AS sql_reader_programs)::text[]))) AS programs,
            array_agg(DISTINCT s.observation ORDER BY s.observation) FILTER (WHERE (s.program_slug = ANY (( SELECT public.sql_reader_programs() AS sql_reader_programs)::text[]))) AS observations,
            array_agg(DISTINCT s.grating ORDER BY s.grating) FILTER (WHERE (s.program_slug = ANY (( SELECT public.sql_reader_programs() AS sql_reader_programs)::text[]))) AS gratings,
            array_agg(DISTINCT s.filter ORDER BY s.filter) FILTER (WHERE (s.program_slug = ANY (( SELECT public.sql_reader_programs() AS sql_reader_programs)::text[]))) AS filters,
            count(DISTINCT s.target_name) FILTER (WHERE (s.program_slug = ANY (( SELECT public.sql_reader_programs() AS sql_reader_programs)::text[]))) AS n_targets,
            count(*) FILTER (WHERE (s.program_slug = ANY (( SELECT public.sql_reader_programs() AS sql_reader_programs)::text[]))) AS n_spectra,
            max(s.signal_to_noise) FILTER (WHERE (s.program_slug = ANY (( SELECT public.sql_reader_programs() AS sql_reader_programs)::text[]))) AS max_snr,
            max(s.exposure_time) FILTER (WHERE (s.program_slug = ANY (( SELECT public.sql_reader_programs() AS sql_reader_programs)::text[]))) AS max_exposure_time,
            array_agg(s.spectrum_id) FILTER (WHERE (s.program_slug = ANY (( SELECT public.sql_reader_programs() AS sql_reader_programs)::text[]))) AS visible_ids,
            array_agg(s.spectrum_id ORDER BY s.spectrum_id) AS member_ids,
            array_agg(s.spectrum_name ORDER BY s.spectrum_id) AS member_names,
            array_agg(s.redshift_auto ORDER BY s.spectrum_id) AS member_z_autos,
            array_agg((s.program_slug = ANY (( SELECT public.sql_reader_programs() AS sql_reader_programs)::text[])) ORDER BY s.spectrum_id) AS member_in_view
           FROM (public.targets t
             JOIN public.spectra s ON ((s.target_name = t.target_name)))
          WHERE ((t.object_id = o.object_id) AND (s.deploy_status = 'published'::text))) a)
  WHERE ((o.programs && ( SELECT public.sql_reader_programs() AS sql_reader_programs)) AND o.is_active AND o.has_published_spectrum AND (a.n_spectra > 0));

CREATE VIEW "catalog"."catalog_matches" WITH (security_barrier=true) AS  SELECT m.match_id,
    m.object_id,
    o.programs,
    m.field,
    m.catalog_name,
    m.catalog_id,
    m.ra,
    m."dec",
    m.match_distance_arcsec,
    m.photo_z,
    m.photo_z_err_lo,
    m.photo_z_err_hi,
    m.has_pz
   FROM (public.catalog_matches m
     JOIN catalog.objects o ON ((o.object_id = m.object_id)));

CREATE VIEW "catalog"."observations" WITH (security_barrier=true) AS  SELECT observation,
    program_slug,
    field,
    jwst_program_id,
        CASE
            WHEN (jsonb_typeof(pointings) = 'array'::text) THEN jsonb_array_length(pointings)
            ELSE NULL::integer
        END AS n_pointings
   FROM public.observations ob
  WHERE (program_slug = ANY (( SELECT public.sql_reader_programs() AS sql_reader_programs)::text[]));

CREATE VIEW "catalog"."photometry_bands" WITH (security_barrier=true) AS  SELECT DISTINCT ON (m.catalog_name, p.band) m.catalog_name,
    p.band,
    p.wav,
    p.wav_min,
    p.wav_max
   FROM ((public.photometry p
     JOIN public.catalog_matches m ON ((m.match_id = p.match_id)))
     JOIN public.objects o ON ((o.object_id = m.object_id)))
  WHERE ((o.programs && ( SELECT public.sql_reader_programs() AS sql_reader_programs)) AND o.is_active AND o.has_published_spectrum AND (EXISTS ( SELECT 1
           FROM (public.targets t
             JOIN public.spectra s ON ((s.target_name = t.target_name)))
          WHERE ((t.object_id = o.object_id) AND (s.program_slug = ANY (( SELECT public.sql_reader_programs() AS sql_reader_programs)::text[])) AND (s.deploy_status = 'published'::text)))))
  ORDER BY m.catalog_name, p.band, (p.wav IS NULL), p.match_id;

CREATE VIEW "catalog"."photometry" WITH (security_barrier=true) AS  SELECT match_id,
    object_id,
    band,
    flux,
    flux_err,
    snr,
    mag
   FROM public.photometry p
  WHERE (EXISTS ( SELECT 1
           FROM (public.catalog_matches m
             JOIN public.objects o ON ((o.object_id = m.object_id)))
          WHERE ((m.match_id = p.match_id) AND (o.programs && ( SELECT public.sql_reader_programs() AS sql_reader_programs)) AND o.is_active AND o.has_published_spectrum AND (EXISTS ( SELECT 1
                   FROM (public.targets t
                     JOIN public.spectra s ON ((s.target_name = t.target_name)))
                  WHERE ((t.object_id = o.object_id) AND (s.program_slug = ANY (( SELECT public.sql_reader_programs() AS sql_reader_programs)::text[])) AND (s.deploy_status = 'published'::text)))))));

CREATE VIEW "catalog"."pointings" WITH (security_barrier=true) AS  SELECT observation,
    pointing_id,
    msa_metadata_id,
    msa_metadata_file,
    visit_ids,
    jwst_program_id,
    jwst_observation_ids,
    ra,
    "dec",
    position_angle,
    gratings,
    filters,
    n_exposures,
    n_dithers,
    exposure_time,
    date_obs_start,
    date_obs_end,
    footprint
   FROM public.pointings pt
  WHERE (EXISTS ( SELECT 1
           FROM public.observations ob
          WHERE ((ob.observation = pt.observation) AND (ob.program_slug = ANY (( SELECT public.sql_reader_programs() AS sql_reader_programs)::text[])))));

CREATE VIEW "catalog"."programs" WITH (security_barrier=true) AS  SELECT program_slug,
    program_name,
    pi_name,
    cycle,
    COALESCE(( SELECT array_agg(DISTINCT ob.jwst_program_id ORDER BY ob.jwst_program_id) AS array_agg
           FROM public.observations ob
          WHERE (ob.program_slug = p.program_slug)), '{}'::integer[]) AS jwst_program_ids,
    description
   FROM public.programs p
  WHERE (program_slug = ANY (( SELECT public.sql_reader_programs() AS sql_reader_programs)::text[]));

CREATE VIEW "catalog"."shutters" WITH (security_barrier=true) AS  SELECT shutter_id,
    target_name,
    observation,
    field,
    source_id,
    ra,
    "dec",
    position_angle,
    shutter_idx,
    dither_id,
    shutter_state,
    aperture_name,
    aperture_width_arcsec,
    aperture_height_arcsec,
    shape
   FROM public.shutters sh
  WHERE (EXISTS ( SELECT 1
           FROM public.targets t
          WHERE ((t.target_name = sh.target_name) AND (t.program_slug = ANY (( SELECT public.sql_reader_programs() AS sql_reader_programs)::text[])) AND t.has_published_spectrum)));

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
    s.mode,
    s.signal_to_noise,
    s.exposure_time,
    s.redshift_auto,
    s.chi2_min,
    s.confidence,
    s.do_not_use,
    s.wave_min,
    s.wave_max,
    s.gap_min,
    s.gap_max,
    s.extraction,
    s.has_stuck_shutter,
    s.has_bkg_override,
    s.date_obs,
    s.reduced_at,
    s.cfpipe_version,
    s.cal_version,
    s.crds_context,
    s.file_size,
    s.file_hash,
    s.science_hash
   FROM ((public.spectra s
     JOIN public.targets t ON ((t.target_name = s.target_name)))
     LEFT JOIN public.objects o ON (((o.object_id = t.object_id) AND (o.programs && ( SELECT public.sql_reader_programs() AS sql_reader_programs)) AND o.is_active AND o.has_published_spectrum)))
  WHERE ((s.program_slug = ANY (( SELECT public.sql_reader_programs() AS sql_reader_programs)::text[])) AND (s.deploy_status = 'published'::text));

COMMENT ON COLUMN "public"."sql_sessions"."program_slugs" IS 'The programs the account may read in the live catalog; NULL for an account that may not read it.';

COMMENT ON SCHEMA "catalog" IS 'The live CAMPFIRE catalog under the data model''s names: one view per table (catalog.model_tables), the rows the caller of the SQL endpoint may read.';

COMMENT ON TABLE "public"."sql_sessions" IS 'The open connections of the SQL endpoint and the programs each may read. Written by sql_session_open only.';

COMMENT ON VIEW "catalog"."catalog_matches" IS 'One row per match of an object to a source of an external photometric catalog. Its fluxes are in the photometry table, one row per band.';

COMMENT ON VIEW "catalog"."fields" IS 'One row per imaging field with a published mosaic: its center and the filters, tiles and epochs of its mosaics. Joins to mosaics on field.';

COMMENT ON VIEW "catalog"."line_fits" IS 'One row per emission-line fit of a spectrum: the redshift it was made at and its global results. The lines themselves are in the lines table. Joins to spectra on spectrum_id.';

COMMENT ON VIEW "catalog"."lines" IS 'One row per emission line of a line fit. Joins to line_fits and to spectra on spectrum_id.';

COMMENT ON VIEW "catalog"."mosaics" IS 'One row per mosaic: one filter of one instrument on one tile at one pixel scale (and epoch), with the path of each of its images (in a release, a path of the files table). An epoch whose mosaic is the mosaic of all epochs has a row of its own that names the same files.';

COMMENT ON VIEW "catalog"."objects" IS 'One row per object: a sky position observed by one or more spectra, with the collaboration''s redshift for it.';

COMMENT ON VIEW "catalog"."observations" IS 'One row per observation with a spectrum in this catalog: a set of NIRSpec MSA pointings of one program in one field, reduced together. Joins to spectra on observation.';

COMMENT ON VIEW "catalog"."photometry" IS 'One row per band of each match of an object to a source of an external photometric catalog: that catalog''s flux in the band. Joins to catalog_matches on match_id; the band''s wavelengths are in photometry_bands (catalog_matches.catalog_name, band).';

COMMENT ON VIEW "catalog"."photometry_bands" IS 'One row per band of each photometric catalog in this catalog: the wavelength its fluxes (photometry.band) are measured at. Joins to catalog_matches on catalog_name.';

COMMENT ON VIEW "catalog"."pointings" IS 'One row per NIRSpec MSA pointing of an observation in this catalog: one mask configuration observed in one visit, with where the instrument pointed, what was taken and the outline of the four MSA quadrants on the sky. Joins to observations on observation.';

COMMENT ON VIEW "catalog"."programs" IS 'One row per program with a spectrum in this catalog: its name, principal investigator and JWST program numbers. Joins to spectra on program_slug.';

COMMENT ON VIEW "catalog"."shutters" IS 'One row per aperture placed on a target of this catalog: an MSA shutter of its slitlet at one nod position, a fixed slit, or, for a target on an IFU cube, its extraction aperture and the cube''s field. Joins to spectra on target_name.';

COMMENT ON VIEW "catalog"."spectra" IS 'One row per spectrum: one target observed with one grating in one observation.';

REVOKE ALL ON FUNCTION "public"."sql_reader_password"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."sql_reader_password"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."sql_reader_password"() TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."sql_reader_programs"() TO "campfire_reader";

REVOKE ALL ON FUNCTION "public"."sql_reader_programs"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."sql_reader_programs"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."sql_reader_programs"() TO "service_role";

REVOKE ALL ON FUNCTION "public"."sql_session_close"(integer) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."sql_session_close"(integer) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."sql_session_close"(integer) TO "service_role";

REVOKE ALL ON FUNCTION "public"."sql_session_open"(integer, uuid, text[]) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."sql_session_open"(integer, uuid, text[]) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."sql_session_open"(integer, uuid, text[]) TO "service_role";

REVOKE ALL ON TABLE "public"."sql_sessions" FROM "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."sql_sessions" TO "postgres";

GRANT SELECT ON TABLE "catalog"."catalog_matches" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."fields" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."line_fits" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."lines" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."mosaics" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."objects" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."observations" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."photometry" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."photometry_bands" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."pointings" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."programs" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."shutters" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."spectra" TO "campfire_reader", "service_role";

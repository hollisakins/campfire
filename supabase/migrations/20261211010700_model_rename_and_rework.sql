SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- The renamed model in one transaction: the column renames, then every
-- function, trigger, view and policy regenerated for the new names. Names and
-- keys swap meaning (objects.object_id was the name and is now the integer
-- key), so no state between the renames and the new bodies may commit.

-- Name columns take their *_name names.
ALTER TABLE public.objects RENAME COLUMN object_id TO object_name;
ALTER TABLE public.dr_objects RENAME COLUMN object_id TO object_name;
ALTER TABLE public.targets RENAME COLUMN target_id TO target_name;
ALTER TABLE public.dr_targets RENAME COLUMN target_id TO target_name;
ALTER TABLE public.spectra RENAME COLUMN spectrum_id TO spectrum_name;
ALTER TABLE public.dr_spectra RENAME COLUMN spectrum_id TO spectrum_name;
ALTER TABLE public.spectra RENAME COLUMN target_id TO target_name;
ALTER TABLE public.dr_spectra RENAME COLUMN target_id TO target_name;
ALTER TABLE public.line_fits RENAME COLUMN object_id TO fit_object_name;
ALTER TABLE public.dr_line_fits RENAME COLUMN object_id TO fit_object_name;
ALTER TABLE public.shutters RENAME COLUMN object_id TO target_name;
ALTER TABLE public.dr_shutters RENAME COLUMN object_id TO target_name;
ALTER TABLE public.storage_objects RENAME COLUMN spectrum_id TO spectrum_name;
ALTER TABLE public.dr_manifest RENAME COLUMN spectrum_id TO spectrum_name;
ALTER TABLE public.deploy_events RENAME COLUMN spectrum_id TO spectrum_name;

-- Key columns take their final names.
ALTER TABLE public.objects RENAME COLUMN id TO object_id;
ALTER TABLE public.dr_objects RENAME COLUMN id TO object_id;
ALTER TABLE public.targets RENAME COLUMN id TO target_id;
ALTER TABLE public.dr_targets RENAME COLUMN id TO target_id;
ALTER TABLE public.spectra RENAME COLUMN id TO spectrum_id;
ALTER TABLE public.dr_spectra RENAME COLUMN id TO spectrum_id;
ALTER TABLE public.catalog_matches RENAME COLUMN id TO match_id;
ALTER TABLE public.dr_catalog_matches RENAME COLUMN id TO match_id;
ALTER TABLE public.shutters RENAME COLUMN id TO shutter_id;
ALTER TABLE public.dr_shutters RENAME COLUMN id TO shutter_id;
ALTER TABLE public.shutters RENAME COLUMN center_ra TO ra;
ALTER TABLE public.dr_shutters RENAME COLUMN center_ra TO ra;
ALTER TABLE public.shutters RENAME COLUMN center_dec TO dec;
ALTER TABLE public.dr_shutters RENAME COLUMN center_dec TO dec;
ALTER TABLE public.mosaics RENAME COLUMN id TO mosaic_id;
ALTER TABLE public.dr_mosaics RENAME COLUMN id TO mosaic_id;
ALTER TABLE public.programs RENAME COLUMN slug TO program_slug;
ALTER TABLE public.dr_programs RENAME COLUMN slug TO program_slug;
ALTER TABLE public.observations RENAME COLUMN name TO observation;
ALTER TABLE public.dr_observations RENAME COLUMN name TO observation;
ALTER TABLE public.fields RENAME COLUMN name TO field;
ALTER TABLE public.dr_fields RENAME COLUMN name TO field;

-- Generated from supabase/schemas/ (pg-delta) for the renamed columns.
SET local check_function_bodies = off;

REVOKE ALL ON TABLE "public"."catalog_matches" FROM "campfire_reader";

REVOKE ALL ON TABLE "public"."fields" FROM "campfire_reader";

REVOKE ALL ON TABLE "public"."line_fits" FROM "campfire_reader";

REVOKE ALL ON TABLE "public"."lines" FROM "campfire_reader";

REVOKE ALL ON TABLE "public"."mosaics" FROM "campfire_reader";

REVOKE ALL ("created_at") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("dec") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("field") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("has_photometry") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("has_published_spectrum") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("inspected_used_auto") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("is_active") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("is_public") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("last_data_change_at") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("last_inspected_at") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("last_inspected_by") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("needs_review") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("object_id") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("object_name") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("photo_z_err_hi") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("photo_z_err_lo") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("photo_z") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("ra") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("redshift_auto") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("redshift_inspected") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("redshift_quality") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("redshift") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("reviewed_spectrum_ids") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("updated_at") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ("version") ON TABLE "public"."objects" FROM "campfire_reader";

REVOKE ALL ON TABLE "public"."observations" FROM "campfire_reader";

REVOKE ALL ON TABLE "public"."photometry" FROM "campfire_reader";

REVOKE ALL ON TABLE "public"."pointings" FROM "campfire_reader";

REVOKE ALL ON TABLE "public"."programs" FROM "campfire_reader";

REVOKE ALL ON TABLE "public"."spectra" FROM "campfire_reader";

REVOKE ALL ON TABLE "public"."targets" FROM "campfire_reader";

DROP POLICY "reader_select_catalog_matches" ON "public"."catalog_matches";

DROP POLICY "reader_select_fields" ON "public"."fields";

DROP POLICY "insert_audit_by_access" ON "public"."flag_audit_log";

DROP POLICY "select_audit_by_access" ON "public"."flag_audit_log";

DROP POLICY "reader_select_line_fits" ON "public"."line_fits";

DROP POLICY "reader_select_lines" ON "public"."lines";

DROP POLICY "reader_select_mosaics" ON "public"."mosaics";

DROP POLICY "select_list_members" ON "public"."object_list_members";

DROP POLICY "reader_select_objects" ON "public"."objects";

DROP POLICY "reader_select_observations" ON "public"."observations";

DROP POLICY "reader_select_photometry" ON "public"."photometry";

DROP POLICY "reader_select_pointings" ON "public"."pointings";

DROP POLICY "accessible_programs_select" ON "public"."programs";

DROP POLICY "reader_select_programs" ON "public"."programs";

DROP POLICY "reader_select_spectra" ON "public"."spectra";

DROP POLICY "reader_select_targets" ON "public"."targets";

DROP TRIGGER "journal_sync_deletions_trigger" ON "public"."catalog_matches";

DROP TRIGGER "journal_sync_deletions_trigger" ON "public"."objects";

DROP TRIGGER "journal_sync_deletions_trigger" ON "public"."spectra";

DROP INDEX "public"."idx_dr_line_fits_tag_target";

DROP INDEX "public"."idx_line_fits_target_id";

DROP INDEX "public"."idx_targets_program_slug_quality";

DROP MATERIALIZED VIEW "public"."mv_programs_overview";

DROP VIEW "public"."line_fits_status";

DROP VIEW "public"."spectrum_flag_summary";

DROP VIEW "reader"."objects";

ALTER TABLE "public"."slit_regions"
  DROP CONSTRAINT "fk_slit_regions_observation";

ALTER TABLE "public"."targets"
  DROP CONSTRAINT "targets_last_inspected_by_fkey";

DROP FUNCTION
  "public"."catalog_query_objects"(jsonb, text[], boolean, text, text, text, integer, integer, boolean, text, double precision, text[], uuid, text, double precision, double
  precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, double precision, double precision, text, text, uuid);

DROP FUNCTION
  "public"."catalog_query_spectra"(jsonb, text[], boolean, text, text, text, integer, integer, boolean, boolean, text, double precision, text[], text, double precision, double
  precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, uuid, double precision, double precision, text, text, uuid);

DROP FUNCTION "public"."dr_bytes_pending"(text, text, integer, boolean, text);

DROP FUNCTION
  "public"."get_adjacent_objects"(text, text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
  precision,
  double precision,
  text,
  boolean,
  boolean,
  integer[],
  text,
  double precision,
  double precision,
  double precision,
  text,
  text,
  boolean,
  double precision,
  double precision,
  text,
  text, uuid, boolean, text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[]);

DROP FUNCTION
  "public"."get_csv_export_objects"(text[], text[], text[], text[], text, integer[], double precision, double precision, double precision, double precision, double precision,
  double precision,
  text,
  boolean,
  boolean,
  integer[],
  text,
  double precision,
  double precision,
  double precision,
  boolean,
  double precision,
  double precision,
  text,
  text,
  uuid,
  boolean, text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], text, integer);

DROP FUNCTION
  "public"."get_csv_export_spectra"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
  precision,
  double precision,
  integer,
  integer,
  integer,
  integer[],
  text,
  text,
  boolean,
  boolean,
  boolean,
  text,
  text,
  uuid,
  double precision,
  double precision,
  double precision,
  boolean,
  text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], integer, integer);

DROP FUNCTION "public"."get_field_object_markers"(text, boolean, text, integer);

DROP FUNCTION "public"."get_field_shutters"(text, integer, integer, double precision, double precision, double precision, double precision);

DROP FUNCTION
  "public"."get_filtered_object_ids"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
  precision,
  double precision,
  text,
  boolean,
  boolean,
  integer[],
  text,
  double precision,
  double precision,
  double precision,
  boolean,
  double precision,
  double precision,
  text,
  text,
  uuid,
  text, text, boolean, text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[]);

DROP FUNCTION
  "public"."get_filtered_objects_paginated"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
  precision,
  double precision,
  text,
  boolean,
  boolean,
  integer[],
  text,
  double precision,
  double precision,
  double precision,
  boolean,
  double precision,
  double precision,
  text,
  text,
  uuid,
  text,
  text,
  integer,
  integer,
  boolean,
  text,
  double precision,
  double precision,
  boolean, text, double precision, double precision, double precision, double precision, boolean, text, double precision, text[], uuid, integer[], jsonb, jsonb, boolean);

DROP FUNCTION
  "public"."get_filtered_spectra_paginated"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
  precision,
  double precision,
  integer,
  integer,
  integer,
  integer[],
  text,
  text,
  boolean,
  boolean,
  boolean,
  text,
  text,
  uuid,
  double precision,
  double precision,
  double precision,
  text,
  text,
  integer,
  integer,
  boolean,
  boolean,
  text,
  double precision,
  double precision,
  boolean, text, double precision, double precision, double precision, double precision, boolean, text, double precision, text[], integer[], jsonb, jsonb, boolean);

DROP FUNCTION "public"."get_nearby_shutters"(double precision, double precision, double precision, text);

DROP FUNCTION "public"."get_objects_for_sync"(text[], uuid, timestamp WITH time zone, integer, boolean, boolean, text, text[]);

DROP FUNCTION "public"."get_objects_near"(double precision, double precision, double precision, text[], integer, text, boolean);

DROP FUNCTION "public"."get_observation_manifest"(text, text[], boolean);

DROP FUNCTION "public"."get_program_stats"();

DROP FUNCTION "public"."get_programs_overview"();

DROP FUNCTION "public"."get_spectra_for_sync"(text[], uuid, timestamp WITH time zone, integer, boolean, boolean, text);

DROP FUNCTION "public"."get_targets_in_viewport"(double precision, double precision, double precision, double precision, text, integer, boolean);

DROP FUNCTION "public"."list_members_edit"(uuid, text, text, text[], text[], boolean);

DROP FUNCTION "public"."recompute_has_published_spectrum"(text[], text);

DROP FUNCTION "public"."recompute_target_aggregates"(text[]);

ALTER TABLE "public"."dr_line_fits"
  DROP COLUMN "target_id";

ALTER TABLE "public"."dr_objects"
  DROP COLUMN "staleness_reason";

ALTER TABLE "public"."dr_targets"
  DROP COLUMN "dq_flags";

ALTER TABLE "public"."dr_targets"
  DROP COLUMN "last_inspected_at";

ALTER TABLE "public"."dr_targets"
  DROP COLUMN "last_inspected_by";

ALTER TABLE "public"."dr_targets"
  DROP COLUMN "redshift_auto";

ALTER TABLE "public"."dr_targets"
  DROP COLUMN "redshift_inspected";

ALTER TABLE "public"."dr_targets"
  DROP COLUMN "redshift_quality";

ALTER TABLE "public"."dr_targets"
  DROP COLUMN "redshift";

ALTER TABLE "public"."dr_targets"
  DROP COLUMN "spectral_features";

ALTER TABLE "public"."line_fits"
  DROP COLUMN "target_id";

ALTER TABLE "public"."objects"
  DROP COLUMN "staleness_reason";

ALTER TABLE "public"."targets"
  DROP COLUMN "dq_flags";

ALTER TABLE "public"."targets"
  DROP COLUMN "last_inspected_at";

ALTER TABLE "public"."targets"
  DROP COLUMN "last_inspected_by";

ALTER TABLE "public"."targets"
  DROP COLUMN "redshift";

ALTER TABLE "public"."targets"
  DROP COLUMN "redshift_auto";

ALTER TABLE "public"."targets"
  DROP COLUMN "redshift_inspected";

ALTER TABLE "public"."targets"
  DROP COLUMN "redshift_quality";

ALTER TABLE "public"."targets"
  DROP COLUMN "spectral_features";

DROP TABLE "public"."slit_regions";

DROP SCHEMA "reader";

CREATE SCHEMA "catalog";

CREATE OR REPLACE FUNCTION public.accessible_program_slugs()
  RETURNS text[]
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
  -- Share links (docs/design-public-mirror.md §5.1): a link account gets ONLY
  -- the program of its scoped observation. No user_program_access union (it has
  -- no grants), no is_public union, no admin union.
  --
  -- Dropping is_public is the load-bearing part. Without it, handing someone a
  -- share link would hand them every public program in the archive -- and
  -- because ~20 policies route through this function, that one omission would
  -- leak through all of them at once. A field-scoped link gets '{}': NIRCam is
  -- not program-gated at all, so its narrowing lives on the field axis instead.
  SELECT CASE WHEN public.is_link_account() THEN
    COALESCE(
      (SELECT array_agg(DISTINCT o.program_slug)
       FROM observations o
       WHERE o.observation = public.link_observation()),
      '{}'::text[]
    )
  ELSE
    COALESCE(
      (SELECT array_agg(DISTINCT slug)
       FROM (
         SELECT program_slug AS slug
         FROM user_program_access
         WHERE user_id = auth.uid()
         UNION
         SELECT program_slug
         FROM programs
         WHERE is_public = true
         UNION
         -- Admins (the operators) inherit access to every program. This is the
         -- single point where admin access is granted to all program-gated data:
         -- every RLS SELECT policy routes through accessible_program_slugs(), so
         -- this lets admins read back rows they deploy for private programs
         -- (otherwise an upsert's RETURNING fails the SELECT policy -> 42501).
         SELECT program_slug
         FROM programs
         WHERE public.is_admin()
       ) sub),
      '{}'::text[]
    )
  END;
$function$;

CREATE OR REPLACE FUNCTION public.apply_object_reconciliation (
  p_field      text,
  p_inserts    jsonb                    DEFAULT '[]'::jsonb,
  p_revivals   jsonb                    DEFAULT '[]'::jsonb,
  p_updates    jsonb                    DEFAULT '[]'::jsonb,
  p_orphan_ids integer[]                DEFAULT '{}'::integer[],
  p_updated_at timestamp with time zone DEFAULT now()
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SET statement_timeout TO '300s'
  AS $function$
DECLARE
  v_insert_id_map JSONB := '{}'::jsonb;
  v_revived_ids   INTEGER[] := '{}';
  v_updated_ids   INTEGER[] := '{}';
  v_orphaned      INTEGER := 0;
  v_reactivated   INTEGER := 0;
  v_fk_count      INTEGER := 0;
BEGIN
  -- 1. Orphans FIRST: soft-delete active objects that lost all members, but
  --    EXCLUDE any whose object_name an insert is about to re-adopt. Ghost
  --    recovery: a stranded active ghost is classified as an orphan while the
  --    real new cluster is an insert holding the same IAU name; the upsert in
  --    step 2 adopts that row, so it must not be soft-deleted out from under it.
  UPDATE objects o SET
    is_active = false,
    updated_at = p_updated_at
  WHERE o.object_id = ANY(p_orphan_ids)
    AND o.is_active
    AND o.object_name NOT IN (
      SELECT x.object_name FROM jsonb_to_recordset(p_inserts) AS x(object_name TEXT)
    );
  GET DIAGNOSTICS v_orphaned = ROW_COUNT;

  -- 2. Inserts (idempotent). ON CONFLICT re-adopts a ghost / soft-deleted row
  --    holding this object_name. We deliberately do NOT touch version /
  --    redshift_* / last_inspected_* so inspection state — and the triggers
  --    scoped to those columns — stay untouched; a collision is only ever a
  --    freshly stranded ghost with no inspection history.
  WITH ins AS (
    INSERT INTO objects (
      object_name, field, ra, dec, n_targets, n_spectra,
      programs, gratings, observations, max_snr, max_exposure_time, updated_at
    )
    SELECT x.object_name, p_field, x.ra, x.dec, x.n_targets, x.n_spectra,
           x.programs, x.gratings, x.observations, x.max_snr,
           x.max_exposure_time, p_updated_at
    FROM jsonb_to_recordset(p_inserts) AS x(
      object_name TEXT, ra DOUBLE PRECISION, dec DOUBLE PRECISION,
      n_targets INTEGER, n_spectra INTEGER,
      programs TEXT[], gratings TEXT[], observations TEXT[],
      max_snr DOUBLE PRECISION, max_exposure_time DOUBLE PRECISION
    )
    ON CONFLICT (object_name) DO UPDATE SET
      field = EXCLUDED.field,
      ra = EXCLUDED.ra,
      dec = EXCLUDED.dec,
      n_targets = EXCLUDED.n_targets,
      n_spectra = EXCLUDED.n_spectra,
      programs = EXCLUDED.programs,
      gratings = EXCLUDED.gratings,
      observations = EXCLUDED.observations,
      max_snr = EXCLUDED.max_snr,
      max_exposure_time = EXCLUDED.max_exposure_time,
      is_active = true,
      updated_at = p_updated_at
    RETURNING objects.object_id, objects.object_name
  )
  SELECT coalesce(jsonb_object_agg(ins.object_name, ins.object_id), '{}'::jsonb)
  INTO v_insert_id_map
  FROM ins;

  -- 3. Revivals: reactivate inactive objects matched by position; refresh
  --    centroid + aggregates.
  WITH rev AS (
    UPDATE objects o SET
      is_active = true,
      object_name = r.object_name,
      ra = r.ra,
      dec = r.dec,
      n_targets = r.n_targets,
      n_spectra = r.n_spectra,
      programs = r.programs,
      gratings = r.gratings,
      observations = r.observations,
      max_snr = r.max_snr,
      max_exposure_time = r.max_exposure_time,
      updated_at = p_updated_at
    FROM jsonb_to_recordset(p_revivals) AS r(
      object_id INTEGER, object_name TEXT, ra DOUBLE PRECISION,
      dec DOUBLE PRECISION, n_targets INTEGER, n_spectra INTEGER,
      programs TEXT[], gratings TEXT[], observations TEXT[],
      max_snr DOUBLE PRECISION, max_exposure_time DOUBLE PRECISION
    )
    WHERE o.object_id = r.object_id
    RETURNING o.object_id
  )
  SELECT coalesce(array_agg(rev.object_id), '{}') INTO v_revived_ids FROM rev;

  -- 4. Updates: refresh aggregates; set staleness only when provided;
  --    reactivate a membership-matched inactive object when reactivate=true.
  WITH upd AS (
    UPDATE objects o SET
      object_name = u.object_name,
      ra = u.ra,
      dec = u.dec,
      n_targets = u.n_targets,
      n_spectra = u.n_spectra,
      programs = u.programs,
      gratings = u.gratings,
      observations = u.observations,
      max_snr = u.max_snr,
      max_exposure_time = u.max_exposure_time,
      is_active = CASE WHEN u.reactivate THEN true ELSE o.is_active END,
      updated_at = p_updated_at
    FROM jsonb_to_recordset(p_updates) AS u(
      object_id INTEGER, object_name TEXT, ra DOUBLE PRECISION,
      dec DOUBLE PRECISION, n_targets INTEGER, n_spectra INTEGER,
      programs TEXT[], gratings TEXT[], observations TEXT[],
      max_snr DOUBLE PRECISION, max_exposure_time DOUBLE PRECISION,
      reactivate BOOLEAN
    )
    WHERE o.object_id = u.object_id
    RETURNING o.object_id AS object_id, u.reactivate AS reactivated
  )
  SELECT coalesce(array_agg(upd.object_id), '{}'),
         coalesce(count(*) FILTER (WHERE reactivated), 0)
  INTO v_updated_ids, v_reactivated
  FROM upd;

  -- 5. Target FK assignment — the actual fix. Derive (target, object) pairs
  --    from each operation's member_target_db_ids (resolving insert object ids
  --    via the RETURNING map) and apply them in ONE typed, index-friendly
  --    UPDATE, inside this same transaction as the inserts above.
  WITH pairs AS (
    SELECT unnest(x.member_target_db_ids) AS target_id,
           (v_insert_id_map ->> x.object_name)::INTEGER AS object_id
    FROM jsonb_to_recordset(p_inserts)
      AS x(object_name TEXT, member_target_db_ids INTEGER[])
    UNION ALL
    SELECT unnest(r.member_target_db_ids), r.object_id
    FROM jsonb_to_recordset(p_revivals)
      AS r(object_id INTEGER, member_target_db_ids INTEGER[])
    UNION ALL
    SELECT unnest(u.member_target_db_ids), u.object_id
    FROM jsonb_to_recordset(p_updates)
      AS u(object_id INTEGER, member_target_db_ids INTEGER[])
  )
  UPDATE targets t SET
    object_id = p.object_id,
    updated_at = p_updated_at
  FROM pairs p
  WHERE t.target_id = p.target_id;
  GET DIAGNOSTICS v_fk_count = ROW_COUNT;

  -- 6. Refresh denormalized search_text for every object touched above. Targets
  --    are relinked (step 5), so member target_names / programs / observations
  --    resolve. Scoped to the affected ids so it stays cheap per apply.
  PERFORM public.recompute_object_search_text(
    (SELECT coalesce(array_agg(value::int), '{}'::integer[])
       FROM jsonb_each_text(v_insert_id_map))
    || v_revived_ids
    || v_updated_ids
  );

  RETURN jsonb_build_object(
    'insert_id_map', v_insert_id_map,
    'revived_ids', to_jsonb(v_revived_ids),
    'updated_ids', to_jsonb(v_updated_ids),
    'inserted_count', (SELECT count(*) FROM jsonb_object_keys(v_insert_id_map)),
    'revived_count', coalesce(array_length(v_revived_ids, 1), 0),
    'updated_count', coalesce(array_length(v_updated_ids, 1), 0),
    'reactivated_count', v_reactivated,
    'orphaned_count', v_orphaned,
    'target_fks_set', v_fk_count
  );
END;
$function$;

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
                               content_type, product_type, instrument, observation, field, filter, spectrum_name, program_slug,
                               deployment_id, cfpipe_version, archived_from_key, archived_at, archived_by_deployment,
                               uploaded_by, updated_at)
  VALUES (COALESCE(p_row->>'backend', 'osn'), COALESCE(p_row->>'bucket', 'data'), v_key, 'archive', 'archived',
          p_row->>'content_hash', (p_row->>'size_bytes')::bigint, (p_row->>'stored_size_bytes')::bigint,
          COALESCE(p_row->>'content_type', 'application/octet-stream'), p_row->>'product_type',
          p_row->>'instrument',
          (SELECT o.observation FROM observations o WHERE o.observation = p_row->>'observation'),
          p_row->>'field', p_row->>'filter',
          p_row->>'spectrum_name', p_row->>'program_slug',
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

CREATE OR REPLACE FUNCTION public.bulk_set_target_object_fks (
  p_pairs      jsonb,
  p_updated_at timestamp with time zone DEFAULT now()
)
  RETURNS void
  LANGUAGE plpgsql
  SET statement_timeout TO '300s'
  AS $function$
BEGIN
  UPDATE targets t SET
    object_id = pair.object_id,
    updated_at = p_updated_at
  FROM jsonb_to_recordset(p_pairs) AS pair(target_id integer, object_id integer)
  WHERE t.target_id = pair.target_id;
END;
$function$;

CREATE OR REPLACE FUNCTION public.catalog_match_ids (
  p_root                text,
  p_tree                jsonb,
  p_program_slugs       text[]  DEFAULT NULL::text[],
  p_include_unpublished boolean DEFAULT false,
  p_viewer_id           uuid    DEFAULT NULL::uuid
)
  RETURNS integer[]
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public'
  AS $function$
DECLARE
  v_from text;
  v_pred text;
  v_ids integer[];
  v_key text;
BEGIN
  v_pred := public.catalog_tree_sql(p_tree, p_root, p_program_slugs, p_include_unpublished, p_viewer_id);
  v_from := 'public.' || p_root;
  v_key := CASE p_root WHEN 'objects' THEN 'object_id' WHEN 'spectra' THEN 'spectrum_id' WHEN 'targets' THEN 'target_id' END;
  EXECUTE format('SELECT COALESCE(array_agg(r.%I), ''{}''::integer[]) FROM %s r WHERE %s', v_key, v_from, v_pred) INTO v_ids;
  RETURN v_ids;
EXCEPTION
  -- a literal the compiler accepted but Postgres cannot evaluate (a number
  -- out of range for double precision, a timestamp out of range) is the
  -- caller's error: leave as 22023 so the routes answer 400
  WHEN data_exception THEN
    IF SQLSTATE = '22023' THEN RAISE; END IF;
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: invalid value: ' || SQLERRM;
END;
$function$;

CREATE OR REPLACE FUNCTION public.catalog_matches_upsert (
  p_rows jsonb
)
  RETURNS integer
  LANGUAGE plpgsql
  SET search_path TO 'public'
  AS $function$
DECLARE
  r jsonb;
  v_id integer;
  n integer := 0;
BEGIN
  IF p_rows IS NULL OR jsonb_typeof(p_rows) <> 'array' THEN
    RAISE EXCEPTION 'catalog_matches_upsert: p_rows must be a JSON array of cross-match records';
  END IF;
  FOR r IN SELECT jsonb_array_elements(p_rows) LOOP
    INSERT INTO public.catalog_matches (
      object_id, field, ra, dec, catalog_name, catalog_id, match_distance_arcsec,
      photo_z, photo_z_err_lo, photo_z_err_hi, has_pz, updated_at
    ) VALUES (
      (r ->> 'object_id')::integer, r ->> 'field',
      (r ->> 'ra')::double precision, (r ->> 'dec')::double precision,
      r ->> 'catalog_name', r ->> 'catalog_id', (r ->> 'match_distance_arcsec')::double precision,
      (r ->> 'photo_z')::double precision, (r ->> 'photo_z_err_lo')::double precision,
      (r ->> 'photo_z_err_hi')::double precision, COALESCE((r ->> 'has_pz')::boolean, false),
      COALESCE((r ->> 'updated_at')::timestamptz, now())
    )
    ON CONFLICT (field, catalog_name, catalog_id) DO UPDATE SET
      object_id = EXCLUDED.object_id, ra = EXCLUDED.ra, dec = EXCLUDED.dec,
      match_distance_arcsec = EXCLUDED.match_distance_arcsec,
      photo_z = EXCLUDED.photo_z, photo_z_err_lo = EXCLUDED.photo_z_err_lo,
      photo_z_err_hi = EXCLUDED.photo_z_err_hi, has_pz = EXCLUDED.has_pz,
      updated_at = EXCLUDED.updated_at
    RETURNING match_id INTO v_id;
    -- a re-match replaces the whole set
    DELETE FROM public.photometry WHERE match_id = v_id;
    INSERT INTO public.photometry (match_id, band, flux, flux_err, wav, wav_min, wav_max)
    SELECT
      v_id,
      e.key,
      (e.value ->> 'flux')::double precision,
      (e.value ->> 'flux_err')::double precision,
      (e.value ->> 'wav')::double precision,
      (e.value ->> 'wav_min')::double precision,
      (e.value ->> 'wav_max')::double precision
    FROM jsonb_each(COALESCE(r -> 'photometry' -> 'bands', '{}'::jsonb)) AS e
    WHERE jsonb_typeof(e.value) = 'object';
    n := n + 1;
  END LOOP;
  RETURN n;
END;
$function$;

CREATE OR REPLACE FUNCTION public.catalog_model_version()
  RETURNS TABLE (
    major integer,
    minor integer
  )
  LANGUAGE sql
  IMMUTABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$ SELECT 1, 0 $function$;

CREATE OR REPLACE FUNCTION public.catalog_query_correlations()
  RETURNS jsonb
  LANGUAGE sql
  IMMUTABLE
  AS $function$
  SELECT $j${
    "objects": {
      "targets":             "{T:targets} {c} WHERE {c}.object_id = {p}.object_id",
      "spectra":             "{T:spectra} {c} JOIN {T:targets} {c}_t ON {c}_t.target_name = {c}.target_name WHERE {c}_t.object_id = {p}.object_id",
      "lines":               "{T:lines} {c} WHERE {c}.object_id = {p}.object_id",
      "line_fits":           "{T:line_fits} {c} JOIN {T:spectra} {c}_s ON {c}_s.spectrum_id = {c}.spectrum_id JOIN {T:targets} {c}_t ON {c}_t.target_name = {c}_s.target_name WHERE {c}_t.object_id = {p}.object_id",
      "photometry":          "{T:photometry} {c} WHERE {c}.object_id = {p}.object_id",
      "catalog_matches":     "{T:catalog_matches} {c} WHERE {c}.object_id = {p}.object_id",
      "object_list_members": "{T:object_list_members} {c} WHERE {c}.object_id = {p}.object_id"
    },
    "targets": {
      "objects":             "{T:objects} {c} WHERE {c}.object_id = {p}.object_id",
      "spectra":             "{T:spectra} {c} WHERE {c}.target_name = {p}.target_name",
      "lines":               "{T:lines} {c} JOIN {T:spectra} {c}_s ON {c}_s.spectrum_id = {c}.spectrum_id WHERE {c}_s.target_name = {p}.target_name",
      "line_fits":           "{T:line_fits} {c} JOIN {T:spectra} {c}_s ON {c}_s.spectrum_id = {c}.spectrum_id WHERE {c}_s.target_name = {p}.target_name",
      "photometry":          "{T:photometry} {c} WHERE {c}.object_id = {p}.object_id",
      "catalog_matches":     "{T:catalog_matches} {c} WHERE {c}.object_id = {p}.object_id",
      "object_list_members": "{T:object_list_members} {c} WHERE {c}.object_id = {p}.object_id"
    },
    "spectra": {
      "targets":             "{T:targets} {c} WHERE {c}.target_name = {p}.target_name",
      "objects":             "{T:objects} {c} JOIN {T:targets} {c}_t ON {c}_t.object_id = {c}.object_id WHERE {c}_t.target_name = {p}.target_name",
      "lines":               "{T:lines} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
      "line_fits":           "{T:line_fits} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
      "photometry":          "{T:photometry} {c} JOIN {T:targets} {c}_t ON {c}_t.object_id = {c}.object_id WHERE {c}_t.target_name = {p}.target_name",
      "catalog_matches":     "{T:catalog_matches} {c} JOIN {T:targets} {c}_t ON {c}_t.object_id = {c}.object_id WHERE {c}_t.target_name = {p}.target_name",
      "object_list_members": "{T:object_list_members} {c} JOIN {T:targets} {c}_t ON {c}_t.object_id = {c}.object_id WHERE {c}_t.target_name = {p}.target_name"
    },
    "lines": {
      "line_fits":           "{T:line_fits} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
      "spectra":             "{T:spectra} {c} WHERE {c}.spectrum_id = {p}.spectrum_id"
    },
    "line_fits": {
      "lines":               "{T:lines} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
      "spectra":             "{T:spectra} {c} WHERE {c}.spectrum_id = {p}.spectrum_id"
    },
    "photometry": {
      "catalog_matches":     "{T:catalog_matches} {c} WHERE {c}.match_id = {p}.match_id"
    },
    "catalog_matches": {
      "photometry":          "{T:photometry} {c} WHERE {c}.match_id = {p}.match_id"
    }
  }$j$::jsonb;
$function$;

CREATE OR REPLACE FUNCTION public.catalog_query_objects (
  p_tree                 jsonb,
  p_program_slugs        text[],
  p_include_unpublished  boolean          DEFAULT false,
  p_search               text             DEFAULT NULL::text,
  p_sort_column          text             DEFAULT 'object_name'::text,
  p_sort_direction       text             DEFAULT 'asc'::text,
  p_page                 integer          DEFAULT 1,
  p_page_size            integer          DEFAULT 50,
  p_include_count        boolean          DEFAULT true,
  p_after_sort_text      text             DEFAULT NULL::text,
  p_after_sort_num       double precision DEFAULT NULL::double precision,
  p_after_tiebreak       text[]           DEFAULT NULL::text[],
  p_viewer_id            uuid             DEFAULT NULL::uuid,
  p_line                 text             DEFAULT NULL::text,
  p_line_snr_min         double precision DEFAULT NULL::double precision,
  p_line_snr_max         double precision DEFAULT NULL::double precision,
  p_line_include_stale   boolean          DEFAULT false,
  p_band                 text             DEFAULT NULL::text,
  p_band_mag_min         double precision DEFAULT NULL::double precision,
  p_band_mag_max         double precision DEFAULT NULL::double precision,
  p_band_snr_min         double precision DEFAULT NULL::double precision,
  p_band_snr_max         double precision DEFAULT NULL::double precision,
  p_line_columns         jsonb            DEFAULT NULL::jsonb,
  p_band_columns         jsonb            DEFAULT NULL::jsonb,
  p_coord_ra             double precision DEFAULT NULL::double precision,
  p_coord_dec            double precision DEFAULT NULL::double precision,
  p_comment_search       text             DEFAULT NULL::text,
  p_comment_search_scope text             DEFAULT NULL::text,
  p_comment_user_id      uuid             DEFAULT NULL::uuid
)
  RETURNS TABLE (
    targets        jsonb,
    total_count    bigint,
    page           integer,
    page_size      integer,
    has_more       boolean,
    next_sort_text text,
    next_sort_num  double precision,
    next_tiebreak  text[]
  )
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public'
  SET plan_cache_mode TO 'force_custom_plan'
  SET jit TO 'off'
  AS $function$
-- Page first, as catalog_query_spectra: one query over the tree's selection
-- (the tree compiled into its WHERE) gives the count and the page's ids in
-- get_filtered_objects_paginated's exact order, and the page's rows are then
-- filled by key lookups. Handing get_filtered_objects_paginated the tree's
-- ids instead made it scan the whole catalog's line / band helpers for a
-- line or band column. A sort on a line or band column needs the
-- measurement of every selected row, so it keeps that path. The row shape,
-- the sort resolution and the cursor are get_filtered_objects_paginated's
-- (check_catalog_query section 11c compares the pages); the line / band
-- lookups are get_csv_export_objects' (section 10 holds them to the
-- helpers).
DECLARE
  v_ids integer[];
  v_pred text;
  v_from text;
  v_sort text;
  v_dir text;
  v_coord boolean := p_coord_ra IS NOT NULL AND p_coord_dec IS NOT NULL;
  v_comment boolean := p_comment_search IS NOT NULL AND p_comment_search <> '' AND p_comment_search_scope IN ('just_me', 'everyone');
  v_sort_is_text boolean;
  v_keyset boolean := p_after_tiebreak IS NOT NULL AND array_length(p_after_tiebreak, 1) = 1;
  v_key text;
  v_page integer := COALESCE(p_page, 1);
  v_size integer := COALESCE(p_page_size, 50);
  v_offset integer;
  v_count bigint;
  v_page_ids integer[];
  v_keys_text text[];
  v_keys_num double precision[];
  v_targets jsonb;
  v_last_object text;
BEGIN
  IF p_sort_column = 'distance' AND NOT v_coord THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: sorting by distance needs p_coord_ra / p_coord_dec (the reference position)';
  END IF;

  -- get_filtered_objects_paginated's sort resolution (with its radius 180
  -- the reference position is an active coordinate search there)
  v_dir := CASE WHEN p_sort_direction IN ('asc', 'desc') THEN p_sort_direction ELSE 'asc' END;
  v_sort := p_sort_column;
  IF NOT (v_sort IN ('object_name', 'field', 'ra', 'dec', 'redshift', 'redshift_quality',
                     'n_targets', 'n_spectra', 'max_snr', 'max_exposure_time', 'photo_z')
          OR (v_sort = 'distance' AND v_coord)
          OR (v_sort = 'line_snr' AND p_line IS NOT NULL)
          OR (v_sort IN ('band_mag', 'band_snr') AND p_band IS NOT NULL)
          OR public.measurement_sort_key(v_sort, p_line_columns, p_band_columns) IS NOT NULL) THEN
    v_sort := 'object_name';
  END IF;
  IF v_coord AND v_sort = 'object_name' AND v_dir = 'asc' THEN
    v_sort := 'distance';
  END IF;

  IF v_sort IN ('line_snr', 'band_mag', 'band_snr') OR v_sort LIKE '%:%' THEN
    -- a measurement sort: the tree's ids through the list RPC
    v_ids := public.catalog_match_ids('objects', p_tree, p_program_slugs, p_include_unpublished, p_viewer_id);
    IF cardinality(v_ids) = 0 THEN
      RETURN QUERY SELECT '[]'::jsonb, 0::BIGINT, p_page, p_page_size, false, NULL::TEXT, NULL::DOUBLE PRECISION, NULL::TEXT[];
      RETURN;
    END IF;
    RETURN QUERY SELECT * FROM public.get_filtered_objects_paginated(
      p_program_slugs := p_program_slugs,
      p_search := p_search,
      p_comment_search := p_comment_search,
      p_comment_search_scope := p_comment_search_scope,
      p_comment_user_id := p_comment_user_id,
      p_sort_column := p_sort_column,
      p_sort_direction := p_sort_direction,
      p_page := p_page,
      p_page_size := p_page_size,
      p_include_unpublished := p_include_unpublished,
      p_line := p_line,
      p_line_snr_min := p_line_snr_min,
      p_line_snr_max := p_line_snr_max,
      p_line_include_stale := p_line_include_stale,
      p_band := p_band,
      p_band_mag_min := p_band_mag_min,
      p_band_mag_max := p_band_mag_max,
      p_band_snr_min := p_band_snr_min,
      p_band_snr_max := p_band_snr_max,
      p_line_columns := p_line_columns,
      p_band_columns := p_band_columns,
      p_include_count := p_include_count,
      p_after_sort_text := p_after_sort_text,
      p_after_sort_num := p_after_sort_num,
      p_after_tiebreak := p_after_tiebreak,
      p_coord_ra := p_coord_ra,
      p_coord_dec := p_coord_dec,
      p_radius_degrees := CASE WHEN v_coord THEN 180::double precision END,
      p_viewer_id := p_viewer_id,
      p_object_ids := v_ids,
      p_measurements_display_only := true);
    RETURN;
  END IF;

  v_pred := public.catalog_tree_sql(p_tree, 'objects', p_program_slugs, p_include_unpublished, p_viewer_id);
  v_from := 'public.objects';
  v_sort_is_text := v_sort IN ('object_name', 'field');
  -- the sort key: a fixed expression per whitelisted column, never caller text
  v_key := CASE v_sort
    WHEN 'object_name' THEN 'r.object_name' WHEN 'field' THEN 'r.field'
    WHEN 'ra' THEN 'r.ra::double precision' WHEN 'dec' THEN 'r."dec"::double precision'
    WHEN 'redshift' THEN 'r.redshift::double precision' WHEN 'redshift_quality' THEN 'r.redshift_quality::double precision'
    WHEN 'n_targets' THEN 'r.n_targets::double precision' WHEN 'n_spectra' THEN 'r.n_spectra::double precision'
    WHEN 'max_snr' THEN 'r.max_snr::double precision' WHEN 'max_exposure_time' THEN 'r.max_exposure_time::double precision'
    WHEN 'photo_z' THEN 'r.photo_z::double precision'
    WHEN 'distance' THEN '(2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(r.dec - $7) / 2), 2) + COS(RADIANS($7)) * COS(RADIANS(r.dec)) * POWER(SIN(RADIANS(r.ra - $6) / 2), 2)))))::double precision'
  END;
  v_offset := CASE WHEN v_keyset THEN 0 ELSE (v_page - 1) * v_size END;

  EXECUTE format($q$
    WITH sel AS %s (
      SELECT r.object_id, r.object_name, %s AS sort_text, %s AS sort_num
      FROM %s r
      WHERE r.programs && $1
        AND r.is_active = true
        AND ($2 OR r.has_published_spectrum)
        AND ($3 IS NULL OR r.search_text ILIKE '%%' || $3 || '%%')
        AND (NOT $4 OR r.object_id IN (
          SELECT c.object_id FROM public.comments c
          WHERE c.object_id IS NOT NULL AND c.is_deleted = false
            AND c.content ILIKE '%%' || $5 || '%%'
            AND ($8 = 'everyone' OR ($8 = 'just_me' AND c.user_id = $9))
          UNION
          SELECT t.object_id FROM public.comments c
          JOIN public.targets t ON t.target_id = c.target_id
          WHERE c.target_id IS NOT NULL AND c.is_deleted = false
            AND c.content ILIKE '%%' || $5 || '%%'
            AND ($8 = 'everyone' OR ($8 = 'just_me' AND c.user_id = $9))))
        AND %s
    ),
    pg AS (
      SELECT s.object_id, s.object_name, s.sort_text, s.sort_num FROM sel s
      WHERE NOT $10 OR %s
      ORDER BY %s s.object_name ASC
      LIMIT $14 + 1 OFFSET $15
    )
    SELECT (SELECT array_agg(pg.object_id) FROM pg), (SELECT array_agg(pg.sort_text) FROM pg), (SELECT array_agg(pg.sort_num) FROM pg),
           %s
  $q$,
    CASE WHEN p_include_count THEN 'MATERIALIZED' ELSE 'NOT MATERIALIZED' END,
    CASE WHEN v_sort_is_text THEN v_key ELSE 'NULL::text' END,
    CASE WHEN v_sort_is_text THEN 'NULL::double precision' ELSE v_key END,
    v_from,
    v_pred,
    -- the keyset: strictly after the cursor in (key <dir> NULLS LAST, object_name)
    CASE WHEN v_sort_is_text THEN
      format('(($11 IS NOT NULL AND (s.sort_text %s $11 OR s.sort_text IS NULL)) OR (s.sort_text IS NOT DISTINCT FROM $11 AND s.object_name > $13[1]))',
             CASE WHEN v_dir = 'asc' THEN '>' ELSE '<' END)
    ELSE
      format('(($12 IS NOT NULL AND (s.sort_num %s $12 OR s.sort_num IS NULL)) OR (s.sort_num IS NOT DISTINCT FROM $12 AND s.object_name > $13[1]))',
             CASE WHEN v_dir = 'asc' THEN '>' ELSE '<' END)
    END,
    format('s.%s %s NULLS LAST,', CASE WHEN v_sort_is_text THEN 'sort_text' ELSE 'sort_num' END, upper(v_dir)),
    CASE WHEN p_include_count THEN '(SELECT count(*) FROM sel)' ELSE '-1::bigint' END)
  INTO v_page_ids, v_keys_text, v_keys_num, v_count
  USING p_program_slugs, COALESCE(p_include_unpublished, false), p_search, v_comment, p_comment_search,
        p_coord_ra, p_coord_dec, p_comment_search_scope, p_comment_user_id,
        v_keyset, p_after_sort_text, p_after_sort_num, p_after_tiebreak, v_size, v_offset;

  -- the page's rows, by key (the row shape of get_filtered_objects_paginated)
  SELECT
    COALESCE(jsonb_agg(jsonb_build_object(
      'object_id', o.object_id,
      'object_name', o.object_name,
      'field', o.field,
      'ra', o.ra,
      'dec', o.dec,
      -- the viewer-scoped aggregates, as get_filtered_objects_paginated
      'n_targets', sa.n_targets,
      'n_spectra', sa.n_spectra,
      'programs', sa.programs,
      'gratings', sa.gratings,
      'max_snr', sa.max_snr,
      'max_exposure_time', sa.max_exposure_time,
      'line_snr', lv.snr,
      'band_mag', bv.mag,
      'band_snr', bv.snr,
      'line_columns', lc.line_columns,
      'band_columns', bc.band_columns,
      'redshift', o.redshift,
      'redshift_quality', o.redshift_quality,
      'redshift_inspected', o.redshift_inspected,
      'redshift_auto', o.redshift_auto,
      'inspected_used_auto', o.inspected_used_auto,
      'last_inspected_at', o.last_inspected_at,
      'last_inspected_by', o.last_inspected_by,
      'last_data_change_at', o.last_data_change_at,
      'needs_review', o.needs_review,
      'version', o.version,
      'is_active', o.is_active,
      'photo_z', o.photo_z,
      'has_photometry', o.has_photometry,
      'created_at', o.created_at,
      'distance', CASE WHEN v_coord THEN
        2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) + COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) * POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2))))
        END,
      'member_targets', COALESCE(
        (SELECT jsonb_agg(jsonb_build_object(
            'target_name', t.target_name, 'program_slug', t.program_slug,
            'observation', t.observation) ORDER BY t.target_name)
         FROM public.targets t
         WHERE t.object_id = o.object_id
           AND t.program_slug = ANY(p_program_slugs)
           AND (p_include_unpublished OR t.has_published_spectrum)),
        '[]'::jsonb),
      'lists', COALESCE(
        (SELECT jsonb_agg(jsonb_build_object(
            'id', ol.id, 'name', ol.name, 'slug', ol.slug, 'icon', ol.icon, 'color', ol.color) ORDER BY ol.name)
         FROM object_list_members olm
         JOIN object_lists ol ON ol.id = olm.list_id
         WHERE olm.object_id = o.object_id
           AND (COALESCE((SELECT auth.role()), '') <> 'service_role'
                OR ol.created_by = p_viewer_id
                OR ol.visibility IN ('public_read', 'public_edit')
                OR ol.id IN (SELECT list_id FROM object_list_shares WHERE user_id = p_viewer_id))),
        '[]'::jsonb)
    ) ORDER BY p.ord) FILTER (WHERE p.ord <= v_size), '[]'::jsonb),
    (array_agg(o.object_name) FILTER (WHERE p.ord = v_size))[1]
  INTO v_targets, v_last_object
  FROM unnest(v_page_ids) WITH ORDINALITY AS p(object_id, ord)
  CROSS JOIN LATERAL (SELECT * FROM public.objects x WHERE x.object_id = p.object_id LIMIT 1) o
  LEFT JOIN LATERAL public.object_scoped_aggregates(o.object_id, p_program_slugs, p_include_unpublished) sa ON true
  -- 'Line S/N': the best S/N over the object's fits of p_line
  LEFT JOIN LATERAL (
    SELECT max(l.snr) AS snr
    FROM public.lines l
    CROSS JOIN LATERAL (
      SELECT f.program_slug, f.stale_redshift
      FROM public.line_fits f WHERE f.spectrum_id = l.spectrum_id LIMIT 1
    ) f
    CROSS JOIN LATERAL (
      SELECT s.deploy_status FROM public.spectra s WHERE s.spectrum_id = l.spectrum_id LIMIT 1
    ) s
    WHERE p_line IS NOT NULL
      AND l.object_id = o.object_id AND l.line = p_line AND l.snr IS NOT NULL
      AND f.program_slug = ANY(p_program_slugs)
      AND (p_include_unpublished OR s.deploy_status = 'published')
      AND (COALESCE(p_line_include_stale, false) OR NOT f.stale_redshift)
    HAVING (p_line_snr_min IS NULL OR max(l.snr) >= p_line_snr_min)
       AND (p_line_snr_max IS NULL OR max(l.snr) <= p_line_snr_max)
  ) lv ON true
  -- Mag / Band S/N: min magnitude and max S/N over the object's matches in p_band
  LEFT JOIN LATERAL (
    SELECT min(b.mag) AS mag, max(b.snr) AS snr
    FROM public.photometry b
    WHERE p_band IS NOT NULL AND b.object_id = o.object_id AND b.band = p_band
    HAVING (p_band_mag_min IS NULL OR min(b.mag) >= p_band_mag_min)
       AND (p_band_mag_max IS NULL OR min(b.mag) <= p_band_mag_max)
       AND (p_band_snr_min IS NULL OR max(b.snr) >= p_band_snr_min)
       AND (p_band_snr_max IS NULL OR max(b.snr) <= p_band_snr_max)
  ) bv ON true
  -- the several-columns maps (object_line_columns / object_band_columns, per row)
  LEFT JOIN LATERAL (
    SELECT jsonb_object_agg(pl.line, jsonb_build_object('snr', pl.snr, 'flux', pl.flux)) AS line_columns
    FROM (
      SELECT spec.line, max(l.snr) AS snr,
             (array_agg(l.flux ORDER BY l.snr DESC NULLS LAST))[1] AS flux
      FROM jsonb_each(CASE WHEN jsonb_typeof(p_line_columns) = 'object' THEN p_line_columns ELSE '{}'::jsonb END) spec(line, w)
      JOIN public.lines l ON l.object_id = o.object_id AND l.line = spec.line
      CROSS JOIN LATERAL (
        SELECT f.program_slug, f.stale_redshift
        FROM public.line_fits f WHERE f.spectrum_id = l.spectrum_id LIMIT 1
      ) f
      CROSS JOIN LATERAL (
        SELECT s.deploy_status FROM public.spectra s WHERE s.spectrum_id = l.spectrum_id LIMIT 1
      ) s
      WHERE l.snr IS NOT NULL
        AND f.program_slug = ANY(p_program_slugs)
        AND (p_include_unpublished OR s.deploy_status = 'published')
        AND (COALESCE(p_line_include_stale, false) OR NOT f.stale_redshift)
      GROUP BY spec.line, spec.w
      HAVING ((spec.w ->> 'snr_min') IS NULL OR max(l.snr) >= (spec.w ->> 'snr_min')::double precision)
         AND ((spec.w ->> 'snr_max') IS NULL OR max(l.snr) <= (spec.w ->> 'snr_max')::double precision)
    ) pl
  ) lc ON true
  LEFT JOIN LATERAL (
    SELECT jsonb_object_agg(pb.band, jsonb_build_object('mag', pb.mag, 'snr', pb.snr)) AS band_columns
    FROM (
      SELECT spec.band, min(b.mag) AS mag, max(b.snr) AS snr
      FROM jsonb_each(CASE WHEN jsonb_typeof(p_band_columns) = 'object' THEN p_band_columns ELSE '{}'::jsonb END) spec(band, w)
      JOIN public.photometry b ON b.object_id = o.object_id AND b.band = spec.band
      GROUP BY spec.band, spec.w
      HAVING ((spec.w ->> 'mag_min') IS NULL OR min(b.mag) >= (spec.w ->> 'mag_min')::double precision)
         AND ((spec.w ->> 'mag_max') IS NULL OR min(b.mag) <= (spec.w ->> 'mag_max')::double precision)
         AND ((spec.w ->> 'snr_min') IS NULL OR max(b.snr) >= (spec.w ->> 'snr_min')::double precision)
         AND ((spec.w ->> 'snr_max') IS NULL OR max(b.snr) <= (spec.w ->> 'snr_max')::double precision)
    ) pb
  ) bc ON true;

  RETURN QUERY SELECT
    v_targets,
    v_count,
    v_page,
    v_size,
    COALESCE(cardinality(v_page_ids), 0) > v_size,
    CASE WHEN COALESCE(cardinality(v_page_ids), 0) > v_size THEN v_keys_text[v_size] END,
    CASE WHEN COALESCE(cardinality(v_page_ids), 0) > v_size THEN v_keys_num[v_size] END,
    CASE WHEN COALESCE(cardinality(v_page_ids), 0) > v_size THEN ARRAY[v_last_object] END;
END;
$function$;

REVOKE ALL
  ON FUNCTION
    "public"."catalog_query_objects"(jsonb, text[], boolean, text, text, text, integer, integer, boolean, text, double precision, text[], uuid, text, double precision, double
    precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, double precision, double precision, text, text, uuid)
  FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.catalog_query_scope_sql (
  p_table   text,
  p_alias   text,
  p_catalog text,
  p_scope   jsonb
)
  RETURNS text
  LANGUAGE plpgsql
  IMMUTABLE
  AS $function$
DECLARE
  v_slugs text;
  v_unpub text;
  v_viewer text;
  v_t text := 'public.';      -- scopes are applied to the live catalog only (a release schema has none)
  v_spec text;
  v_obj text;
BEGIN
  IF p_scope IS NULL THEN RETURN ''; END IF;
  v_slugs := public.catalog_query_array_literal(COALESCE(p_scope -> 'slugs', '[]'::jsonb) || CASE WHEN jsonb_array_length(COALESCE(p_scope -> 'slugs', '[]'::jsonb)) = 0 THEN '[""]'::jsonb ELSE '[]'::jsonb END, 'text');
  v_unpub := CASE WHEN COALESCE((p_scope ->> 'unpub')::boolean, false) THEN 'true' ELSE 'false' END;
  v_viewer := CASE WHEN p_scope ->> 'viewer' IS NULL THEN 'NULL::uuid' ELSE format('%L::uuid', (p_scope ->> 'viewer')::uuid) END;
  -- the spectra and objects policies, as the legacy RPCs restate them
  v_spec := format('(%%1$s.program_slug = ANY(%s) AND (%%1$s.deploy_status = ''published'' OR %s))', v_slugs, v_unpub);
  v_obj := format('(%%1$s.programs && %s AND %%1$s.is_active AND (%%1$s.has_published_spectrum OR %s))', v_slugs, v_unpub);
  CASE p_table
    WHEN 'objects' THEN RETURN ' AND ' || format(v_obj, p_alias);
    WHEN 'targets' THEN RETURN format(' AND (%1$I.program_slug = ANY(%2$s) AND (%1$I.has_published_spectrum OR %3$s))', p_alias, v_slugs, v_unpub);
    WHEN 'spectra' THEN RETURN ' AND ' || format(v_spec, p_alias);
    WHEN 'lines', 'line_fits' THEN
      RETURN format(' AND EXISTS (SELECT 1 FROM %sspectra __s WHERE __s.spectrum_id = %I.spectrum_id AND %s)', v_t, p_alias, format(v_spec, '__s'));
    WHEN 'photometry', 'catalog_matches' THEN
      RETURN format(' AND EXISTS (SELECT 1 FROM %sobjects __o WHERE __o.object_id = %I.object_id AND %s)', v_t, p_alias, format(v_obj, '__o'));
    WHEN 'object_list_members' THEN
      -- viewable_list_ids() for an explicit viewer: own, public, or shared with
      RETURN format(' AND EXISTS (SELECT 1 FROM public.object_lists __l WHERE __l.id = %1$I.list_id AND (__l.visibility IN (''public_read'', ''public_edit'') OR __l.created_by = %2$s OR __l.id IN (SELECT __sh.list_id FROM public.object_list_shares __sh WHERE __sh.user_id = %2$s)))', p_alias, v_viewer);
    ELSE
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: no access scope for %s', p_table);
  END CASE;
END;
$function$;

CREATE OR REPLACE FUNCTION public.catalog_query_spectra (
  p_tree                 jsonb,
  p_program_slugs        text[],
  p_include_unpublished  boolean          DEFAULT false,
  p_search               text             DEFAULT NULL::text,
  p_sort_column          text             DEFAULT 'target_name'::text,
  p_sort_direction       text             DEFAULT 'asc'::text,
  p_page                 integer          DEFAULT 1,
  p_page_size            integer          DEFAULT 50,
  p_include_thumbnails   boolean          DEFAULT false,
  p_include_count        boolean          DEFAULT true,
  p_after_sort_text      text             DEFAULT NULL::text,
  p_after_sort_num       double precision DEFAULT NULL::double precision,
  p_after_tiebreak       text[]           DEFAULT NULL::text[],
  p_line                 text             DEFAULT NULL::text,
  p_line_snr_min         double precision DEFAULT NULL::double precision,
  p_line_snr_max         double precision DEFAULT NULL::double precision,
  p_line_include_stale   boolean          DEFAULT false,
  p_band                 text             DEFAULT NULL::text,
  p_band_mag_min         double precision DEFAULT NULL::double precision,
  p_band_mag_max         double precision DEFAULT NULL::double precision,
  p_band_snr_min         double precision DEFAULT NULL::double precision,
  p_band_snr_max         double precision DEFAULT NULL::double precision,
  p_line_columns         jsonb            DEFAULT NULL::jsonb,
  p_band_columns         jsonb            DEFAULT NULL::jsonb,
  p_viewer_id            uuid             DEFAULT NULL::uuid,
  p_coord_ra             double precision DEFAULT NULL::double precision,
  p_coord_dec            double precision DEFAULT NULL::double precision,
  p_comment_search       text             DEFAULT NULL::text,
  p_comment_search_scope text             DEFAULT NULL::text,
  p_comment_user_id      uuid             DEFAULT NULL::uuid
)
  RETURNS TABLE (
    targets        jsonb,
    total_count    bigint,
    page           integer,
    page_size      integer,
    has_more       boolean,
    next_sort_text text,
    next_sort_num  double precision,
    next_tiebreak  text[]
  )
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public'
  SET plan_cache_mode TO 'force_custom_plan'
  SET jit TO 'off'
  AS $function$
-- Page first. One query over the tree's selection carries only the columns
-- the order needs, gives the count and the page's ids (keyset or offset, in
-- get_filtered_spectra_paginated's exact order), and the page's rows are
-- then filled by key lookups. The selection runs with the tree compiled into
-- its WHERE (catalog_tree_sql), so the planner reads it like a plain filter:
-- handing get_filtered_spectra_paginated the tree's ids instead made it
-- merge-join full scans of every target and object onto them (2x to 4x the
-- plain filter's time on a field). A sort on a line or band column
-- (line_snr, band_*, 'line_snr:<line>', ...) needs the measurement of every
-- selected row, so it keeps that path. The row shape, the sort resolution
-- and the cursor are get_filtered_spectra_paginated's (check_catalog_query
-- section 6 compares the pages).
DECLARE
  v_ids integer[];
  v_pred text;
  v_from text;
  v_sort text;
  v_dir text;
  v_coord boolean := p_coord_ra IS NOT NULL AND p_coord_dec IS NOT NULL;
  v_comment boolean := p_comment_search IS NOT NULL AND p_comment_search <> '' AND p_comment_search_scope IN ('just_me', 'everyone');
  v_sort_is_text boolean;
  v_keyset boolean := p_after_tiebreak IS NOT NULL AND array_length(p_after_tiebreak, 1) = 3;
  v_key text;
  v_page integer := COALESCE(p_page, 1);
  v_size integer := COALESCE(p_page_size, 50);
  v_offset integer;
  v_count bigint;
  v_page_ids integer[];
  v_keys_text text[];
  v_keys_num double precision[];
  v_targets jsonb;
  v_tiebreak text[];
BEGIN
  IF p_sort_column = 'distance' AND NOT v_coord THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: sorting by distance needs p_coord_ra / p_coord_dec (the reference position)';
  END IF;

  -- get_filtered_spectra_paginated's sort resolution (with its radius 180
  -- the reference position is an active coordinate search there)
  v_dir := CASE WHEN p_sort_direction IN ('asc', 'desc') THEN p_sort_direction ELSE 'asc' END;
  v_sort := p_sort_column;
  IF NOT (v_sort IN ('target_name', 'spectrum_name', 'field', 'observation', 'program_slug', 'ra', 'dec', 'redshift',
                     'redshift_quality', 'redshift_auto', 'signal_to_noise', 'exposure_time', 'grating')
          OR (v_sort = 'distance' AND v_coord)
          OR (v_sort = 'line_snr' AND p_line IS NOT NULL)
          OR (v_sort IN ('band_mag', 'band_snr') AND p_band IS NOT NULL)
          OR public.measurement_sort_key(v_sort, p_line_columns, p_band_columns) IS NOT NULL) THEN
    v_sort := 'spectrum_name';
  END IF;
  IF v_coord AND v_sort IN ('target_name', 'spectrum_name') AND v_dir = 'asc' THEN
    v_sort := 'distance';
  END IF;

  IF v_sort IN ('line_snr', 'band_mag', 'band_snr') OR v_sort LIKE '%:%' THEN
    -- a measurement sort: the tree's ids through the list RPC
    v_ids := public.catalog_match_ids('spectra', p_tree, p_program_slugs, p_include_unpublished, p_viewer_id);
    IF cardinality(v_ids) = 0 THEN
      RETURN QUERY SELECT '[]'::jsonb, 0::BIGINT, p_page, p_page_size, false, NULL::TEXT, NULL::DOUBLE PRECISION, NULL::TEXT[];
      RETURN;
    END IF;
    RETURN QUERY SELECT * FROM public.get_filtered_spectra_paginated(
      p_program_slugs := p_program_slugs,
      p_search := p_search,
      p_comment_search := p_comment_search,
      p_comment_search_scope := p_comment_search_scope,
      p_comment_user_id := p_comment_user_id,
      p_sort_column := p_sort_column,
      p_sort_direction := p_sort_direction,
      p_page := p_page,
      p_page_size := p_page_size,
      p_include_thumbnails := p_include_thumbnails,
      p_include_unpublished := p_include_unpublished,
      p_line := p_line,
      p_line_snr_min := p_line_snr_min,
      p_line_snr_max := p_line_snr_max,
      p_line_include_stale := p_line_include_stale,
      p_band := p_band,
      p_band_mag_min := p_band_mag_min,
      p_band_mag_max := p_band_mag_max,
      p_band_snr_min := p_band_snr_min,
      p_band_snr_max := p_band_snr_max,
      p_line_columns := p_line_columns,
      p_band_columns := p_band_columns,
      p_include_count := p_include_count,
      p_after_sort_text := p_after_sort_text,
      p_after_sort_num := p_after_sort_num,
      p_after_tiebreak := p_after_tiebreak,
      p_coord_ra := p_coord_ra,
      p_coord_dec := p_coord_dec,
      p_radius_degrees := CASE WHEN v_coord THEN 180::double precision END,
      p_spectrum_ids := v_ids,
      p_measurements_display_only := true);
    RETURN;
  END IF;

  v_pred := public.catalog_tree_sql(p_tree, 'spectra', p_program_slugs, p_include_unpublished, p_viewer_id);
  v_from := 'public.spectra';
  v_sort_is_text := v_sort IN ('target_name', 'spectrum_name', 'field', 'observation', 'program_slug', 'grating');
  -- the sort key: a fixed expression per whitelisted column, never caller text
  v_key := CASE v_sort
    WHEN 'target_name' THEN 't.target_name' WHEN 'spectrum_name' THEN 'r.spectrum_name' WHEN 'field' THEN 't.field'
    WHEN 'observation' THEN 't.observation' WHEN 'program_slug' THEN 't.program_slug' WHEN 'grating' THEN 'r.grating'
    WHEN 'ra' THEN 't.ra::double precision' WHEN 'dec' THEN 't."dec"::double precision'
    WHEN 'redshift' THEN 'o.redshift::double precision' WHEN 'redshift_quality' THEN 'o.redshift_quality::double precision'
    WHEN 'redshift_auto' THEN 'r.redshift_auto::double precision' WHEN 'signal_to_noise' THEN 'r.signal_to_noise::double precision'
    WHEN 'exposure_time' THEN 'r.exposure_time::double precision'
    WHEN 'distance' THEN '(2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(t.dec - $7) / 2), 2) + COS(RADIANS($7)) * COS(RADIANS(t.dec)) * POWER(SIN(RADIANS(t.ra - $6) / 2), 2)))))::double precision'
  END;
  v_offset := CASE WHEN v_keyset THEN 0 ELSE (v_page - 1) * v_size END;

  EXECUTE format($q$
    WITH sel AS %s (
      SELECT r.spectrum_id, t.target_name, r.grating, r.spectrum_name,
             %s AS sort_text, %s AS sort_num
      FROM %s r
      JOIN public.targets t ON t.target_name = r.target_name
      LEFT JOIN public.objects o ON o.object_id = t.object_id
      WHERE t.program_slug = ANY($1)
        AND (o.object_id IS NULL OR o.is_active = true)
        AND ($2 OR r.deploy_status = 'published')
        AND ($3 IS NULL OR r.search_text ILIKE '%%' || $3 || '%%')
        AND (NOT $4 OR t.target_id IN (
          SELECT c.target_id FROM public.comments c
          WHERE c.target_id IS NOT NULL AND c.is_deleted = false
            AND c.content ILIKE '%%' || $5 || '%%'
            AND ($8 = 'everyone' OR ($8 = 'just_me' AND c.user_id = $9))))
        AND %s
    ),
    pg AS (
      SELECT s.spectrum_id, s.sort_text, s.sort_num FROM sel s
      WHERE NOT $10 OR %s
      ORDER BY %s s.target_name ASC, s.grating ASC, s.spectrum_name ASC
      LIMIT $14 + 1 OFFSET $15
    )
    SELECT (SELECT array_agg(pg.spectrum_id) FROM pg), (SELECT array_agg(pg.sort_text) FROM pg), (SELECT array_agg(pg.sort_num) FROM pg),
           %s
  $q$,
    CASE WHEN p_include_count THEN 'MATERIALIZED' ELSE 'NOT MATERIALIZED' END,
    CASE WHEN v_sort_is_text THEN v_key ELSE 'NULL::text' END,
    CASE WHEN v_sort_is_text THEN 'NULL::double precision' ELSE v_key END,
    v_from,
    v_pred,
    -- the keyset: strictly after the cursor in (key <dir> NULLS LAST, target_name, grating, spectrum_name)
    CASE WHEN v_sort_is_text THEN
      format('(($11 IS NOT NULL AND (s.sort_text %s $11 OR s.sort_text IS NULL)) OR (s.sort_text IS NOT DISTINCT FROM $11 AND (s.target_name, s.grating, s.spectrum_name) > ($13[1], $13[2], $13[3])))',
             CASE WHEN v_dir = 'asc' THEN '>' ELSE '<' END)
    ELSE
      format('(($12 IS NOT NULL AND (s.sort_num %s $12 OR s.sort_num IS NULL)) OR (s.sort_num IS NOT DISTINCT FROM $12 AND (s.target_name, s.grating, s.spectrum_name) > ($13[1], $13[2], $13[3])))',
             CASE WHEN v_dir = 'asc' THEN '>' ELSE '<' END)
    END,
    format('s.%s %s NULLS LAST,', CASE WHEN v_sort_is_text THEN 'sort_text' ELSE 'sort_num' END, upper(v_dir)),
    CASE WHEN p_include_count THEN '(SELECT count(*) FROM sel)' ELSE '-1::bigint' END)
  INTO v_page_ids, v_keys_text, v_keys_num, v_count
  USING p_program_slugs, COALESCE(p_include_unpublished, false), p_search, v_comment, p_comment_search,
        p_coord_ra, p_coord_dec, p_comment_search_scope, p_comment_user_id,
        v_keyset, p_after_sort_text, p_after_sort_num, p_after_tiebreak, v_size, v_offset;

  -- the page's rows, by key (the row shape of get_filtered_spectra_paginated)
  SELECT
    COALESCE(jsonb_agg(jsonb_build_object(
      'target_id', t.target_id,
      'target_name', t.target_name,
      'parent_object_name', o.object_name,
      'program_slug', t.program_slug,
      'program_name', pr.program_name,
      'field', t.field,
      'observation', t.observation,
      'ra', t.ra,
      'dec', t.dec,
      'redshift', o.redshift,
      'redshift_inspected', o.redshift_inspected,
      'redshift_quality', o.redshift_quality,
      'last_inspected_at', o.last_inspected_at,
      'last_inspected_by', o.last_inspected_by,
      'max_snr', t.max_snr,
      'max_exposure_time', t.max_exposure_time,
      'line_snr', CASE WHEN p_line IS NOT NULL THEN
        (SELECT __l.snr FROM public.lines __l WHERE __l.spectrum_id = s.spectrum_id AND __l.line = p_line) END,
      'band_mag', bv.mag,
      'band_snr', bv.snr,
      'line_columns', CASE WHEN jsonb_typeof(p_line_columns) = 'object' THEN
        (SELECT jsonb_object_agg(__l.line, jsonb_build_object('snr', __l.snr, 'flux', __l.flux))
         FROM jsonb_each(p_line_columns) __spec(line, w)
         JOIN public.lines __l ON __l.spectrum_id = s.spectrum_id AND __l.line = __spec.line
         JOIN public.line_fits __f ON __f.spectrum_id = s.spectrum_id
         WHERE (COALESCE(p_line_include_stale, false) OR NOT __f.stale_redshift)
           AND ((__spec.w ->> 'snr_min') IS NULL OR __l.snr >= (__spec.w ->> 'snr_min')::double precision)
           AND ((__spec.w ->> 'snr_max') IS NULL OR __l.snr <= (__spec.w ->> 'snr_max')::double precision)) END,
      'band_columns', bc.band_columns,
      'created_at', t.created_at,
      'updated_at', t.updated_at,
      'distance', CASE WHEN v_coord THEN
        2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(t.dec - p_coord_dec) / 2), 2) + COS(RADIANS(p_coord_dec)) * COS(RADIANS(t.dec)) * POWER(SIN(RADIANS(t.ra - p_coord_ra) / 2), 2))))
        END,
      'spectra', jsonb_build_array(jsonb_build_object(
        'spectrum_id', s.spectrum_id,
        'spectrum_name', s.spectrum_name,
        'target_name', t.target_name,
        'grating', s.grating,
        'filter', s.filter,
        'fits_path', s.fits_path,
        'signal_to_noise', s.signal_to_noise,
        'exposure_time', s.exposure_time,
        'redshift_auto', s.redshift_auto,
        'dq_flags', COALESCE(s.dq_flags, 0),
        'file_hash', s.file_hash,
        'file_size', s.file_size,
        'thumbnail_svg_fnu', CASE WHEN p_include_thumbnails THEN s.thumbnail_svg_fnu END,
        'thumbnail_svg_flambda', CASE WHEN p_include_thumbnails THEN s.thumbnail_svg_flambda END
      ))
    ) ORDER BY p.ord) FILTER (WHERE p.ord <= v_size), '[]'::jsonb),
    ARRAY[(array_agg(t.target_name) FILTER (WHERE p.ord = v_size))[1],
          (array_agg(s.grating) FILTER (WHERE p.ord = v_size))[1],
          (array_agg(s.spectrum_name) FILTER (WHERE p.ord = v_size))[1]]
  INTO v_targets, v_tiebreak
  FROM unnest(v_page_ids) WITH ORDINALITY AS p(spectrum_id, ord)
  CROSS JOIN LATERAL (SELECT * FROM public.spectra x WHERE x.spectrum_id = p.spectrum_id LIMIT 1) s
  CROSS JOIN LATERAL (SELECT * FROM public.targets x WHERE x.target_name = s.target_name LIMIT 1) t
  LEFT JOIN LATERAL (SELECT * FROM public.objects x WHERE x.object_id = t.object_id LIMIT 1) o ON true
  LEFT JOIN public.programs pr ON pr.program_slug = t.program_slug
  -- the parent object's band values and map (object_band_values /
  -- object_band_columns' windows, on the row's object)
  LEFT JOIN LATERAL (
    SELECT min(b.mag) AS mag, max(b.snr) AS snr
    FROM public.photometry b
    WHERE p_band IS NOT NULL AND b.object_id = t.object_id AND b.band = p_band
    HAVING (p_band_mag_min IS NULL OR min(b.mag) >= p_band_mag_min)
       AND (p_band_mag_max IS NULL OR min(b.mag) <= p_band_mag_max)
       AND (p_band_snr_min IS NULL OR max(b.snr) >= p_band_snr_min)
       AND (p_band_snr_max IS NULL OR max(b.snr) <= p_band_snr_max)
  ) bv ON true
  LEFT JOIN LATERAL (
    SELECT jsonb_object_agg(pb.band, jsonb_build_object('mag', pb.mag, 'snr', pb.snr)) AS band_columns
    FROM (
      SELECT spec.band, min(b.mag) AS mag, max(b.snr) AS snr
      FROM jsonb_each(CASE WHEN jsonb_typeof(p_band_columns) = 'object' THEN p_band_columns ELSE '{}'::jsonb END) spec(band, w)
      JOIN public.photometry b ON b.object_id = t.object_id AND b.band = spec.band
      GROUP BY spec.band, spec.w
      HAVING ((spec.w ->> 'mag_min') IS NULL OR min(b.mag) >= (spec.w ->> 'mag_min')::double precision)
         AND ((spec.w ->> 'mag_max') IS NULL OR min(b.mag) <= (spec.w ->> 'mag_max')::double precision)
         AND ((spec.w ->> 'snr_min') IS NULL OR max(b.snr) >= (spec.w ->> 'snr_min')::double precision)
         AND ((spec.w ->> 'snr_max') IS NULL OR max(b.snr) <= (spec.w ->> 'snr_max')::double precision)
    ) pb
  ) bc ON true;

  RETURN QUERY SELECT
    v_targets,
    v_count,
    v_page,
    v_size,
    COALESCE(cardinality(v_page_ids), 0) > v_size,
    CASE WHEN COALESCE(cardinality(v_page_ids), 0) > v_size THEN v_keys_text[v_size] END,
    CASE WHEN COALESCE(cardinality(v_page_ids), 0) > v_size THEN v_keys_num[v_size] END,
    CASE WHEN COALESCE(cardinality(v_page_ids), 0) > v_size THEN v_tiebreak END;
END;
$function$;

REVOKE ALL
  ON FUNCTION
    "public"."catalog_query_spectra"(jsonb, text[], boolean, text, text, text, integer, integer, boolean, boolean, text, double precision, text[], text, double precision, double
    precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, uuid, double precision, double precision, text, text, uuid)
  FROM PUBLIC, "anon";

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

CREATE OR REPLACE FUNCTION public.compute_line_fit_stale()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
  NEW.stale_redshift := COALESCE(
    (SELECT public.line_fit_stale_redshift(
              o.version, o.redshift_quality, (o.redshift)::double precision,
              NEW.object_version, NEW.z_quality, NEW.z_used)
       FROM spectra s
       JOIN targets t ON t.target_name = s.target_name
       JOIN objects o ON o.object_id = t.object_id
      WHERE s.spectrum_id = NEW.spectrum_id
      FOR SHARE OF s, t, o),
    false);
  RETURN NEW;
END;
$function$;

CREATE OR REPLACE FUNCTION public.compute_object_redshift_auto (
  p_field text
)
  RETURNS integer
  LANGUAGE plpgsql
  SET statement_timeout TO '300s'
  AS $function$
DECLARE
  n INTEGER;
  -- (1+z)-scaled tolerance for a grating auto-fit to count as consistent
  -- with the PRISM anchor: |z_grating - z_prism| / (1 + z_prism) < z_delta.
  -- Also the re-review threshold: auto-fit shifts smaller than this are the
  -- same solution at different precision and do not badge inspected objects.
  z_delta CONSTANT DOUBLE PRECISION := 0.01;
BEGIN
  WITH computed AS (
    SELECT o.object_id,
           o.redshift_auto AS old_auto,
           best.new_val,
           best.new_id
    FROM objects o
    LEFT JOIN LATERAL (
      WITH members AS (
        SELECT s.redshift_auto AS z,
               s.exposure_time,
               s.spectrum_id,
               CASE
                 WHEN s.grating = 'PRISM' THEN 0
                 WHEN s.grating = 'G395M' THEN 1
                 WHEN s.grating = 'G395H' THEN 2
                 WHEN s.grating = 'G235M' THEN 3
                 WHEN s.grating = 'G235H' THEN 4
                 WHEN s.grating = 'G140M' THEN 5
                 WHEN s.grating = 'G140H' THEN 6
                 ELSE 7
               END AS priority
        FROM targets t
        JOIN spectra s ON s.target_name = t.target_name
        WHERE t.object_id = o.object_id
          AND s.redshift_auto IS NOT NULL
      ),
      prism AS (
        SELECT z FROM members WHERE priority = 0
        ORDER BY exposure_time DESC NULLS LAST, spectrum_id ASC
        LIMIT 1
      ),
      -- Best member outright: PRISM if present, else best grating.
      base AS (
        SELECT spectrum_id, z FROM members
        ORDER BY priority ASC, exposure_time DESC NULLS LAST, spectrum_id ASC
        LIMIT 1
      ),
      -- PRISM-consistent refinement: best known grating whose auto-fit
      -- agrees with the PRISM anchor. Empty when no PRISM member exists.
      refined AS (
        SELECT m.spectrum_id, m.z
        FROM members m, prism p
        WHERE m.priority BETWEEN 1 AND 6
          AND ABS(m.z - p.z) / (1.0 + p.z) < z_delta
        ORDER BY m.priority ASC, m.exposure_time DESC NULLS LAST, m.spectrum_id ASC
        LIMIT 1
      )
      -- The redshift and the spectrum it is taken from, as a pair (a member
      -- row always has an id and a z, so the two COALESCEs agree).
      SELECT COALESCE((SELECT z FROM refined), (SELECT z FROM base)) AS new_val,
             COALESCE((SELECT spectrum_id FROM refined), (SELECT spectrum_id FROM base)) AS new_id
    ) best ON TRUE
    WHERE o.field = p_field
  ),
  upd AS (
    -- updated_at moves only with the redshift: the sync carries redshift_auto,
    -- not the spectrum's id.
    UPDATE objects o
    SET redshift_auto = c.new_val,
        redshift_auto_spectrum_id = c.new_id,
        updated_at = CASE WHEN o.redshift_auto IS DISTINCT FROM c.new_val THEN NOW() ELSE o.updated_at END
    FROM computed c
    WHERE o.object_id = c.object_id
      AND (o.redshift_auto IS DISTINCT FROM c.new_val
           OR o.redshift_auto_spectrum_id IS DISTINCT FROM c.new_id)
    RETURNING (c.old_auto IS DISTINCT FROM c.new_val) AS z_changed
  )
  -- the number of objects whose redshift changed, as before the id was stored
  SELECT count(*) FILTER (WHERE z_changed) INTO n FROM upd;

  RETURN n;
END;
$function$;

CREATE OR REPLACE FUNCTION public.count_distinct_inspected_objects (
  p_user_id uuid
)
  RETURNS integer
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  AS $function$
  SELECT COUNT(DISTINCT obj_id)::INTEGER FROM (
    SELECT object_id AS obj_id
    FROM flag_audit_log
    WHERE user_id = p_user_id AND object_id IS NOT NULL
    UNION
    SELECT t.object_id AS obj_id
    FROM flag_audit_log fal
    JOIN targets t ON t.target_id = fal.target_id
    WHERE fal.user_id = p_user_id
      AND fal.target_id IS NOT NULL
      AND t.object_id IS NOT NULL
  ) sub;
$function$;

CREATE OR REPLACE FUNCTION public.dr_bytes_mark (
  p_tag     text,
  p_results jsonb,
  p_claim   uuid
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  v_state text;
  v_claim uuid;
  e jsonb;
  m dr_manifest%ROWTYPE;
  v_new text; v_key text; v_hash text; v_existing text;
  n_marked int := 0; n_registered int := 0; n_failed int := 0;
  n_copied int := 0; n_stamped int := 0; n_pending int := 0; n_stale int := 0;
  v_partitions text[] := '{}';
  v_rows int;
  v_pub text[] := dr_public_programs(p_tag);
BEGIN
  PERFORM dr_require_admin();
  IF jsonb_typeof(p_results) IS DISTINCT FROM 'array' THEN
    RAISE EXCEPTION 'results must be a json array';
  END IF;
  IF jsonb_array_length(p_results) > 2000 THEN
    RAISE EXCEPTION 'at most 2000 results per call (got %)', jsonb_array_length(p_results);
  END IF;
  SELECT state, archive_claim INTO v_state, v_claim FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF v_state IS NULL THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF v_state NOT IN ('frozen', 'exporting', 'exported', 'copying', 'ready') THEN
    RAISE EXCEPTION 'release % is % (the byte pass needs a frozen, unpublished release)', p_tag, v_state;
  END IF;
  -- one archive run per release: only the run holding the claim records
  -- outcomes, and each batch refreshes it
  IF p_claim IS NULL OR v_claim IS DISTINCT FROM p_claim THEN
    RAISE EXCEPTION 'the archive claim on % is not held by this run (another `campfire dr archive` took it over)', p_tag;
  END IF;
  UPDATE dr_releases SET archive_claimed_at = now() WHERE tag = p_tag;

  FOR e IN SELECT * FROM jsonb_array_elements(p_results) LOOP
    v_new := e->>'state';
    v_key := e->>'archive_key';
    v_hash := e->>'stamped_hash';
    IF v_new IS NULL OR v_new NOT IN ('pending', 'copied', 'stamped', 'failed') THEN
      RAISE EXCEPTION 'invalid byte state % for %', v_new, e->>'storage_key';
    END IF;
    IF v_new IN ('copied', 'stamped') AND (v_key IS NULL OR (v_key NOT LIKE 'archive/%' AND v_key NOT LIKE 'public/%')) THEN
      RAISE EXCEPTION 'a % member needs an archive key under archive/ or public/ (%)', v_new, e->>'storage_key';
    END IF;
    IF v_new = 'stamped' AND (v_hash IS NULL OR v_hash !~ '^sha256:[0-9a-f]{64}$') THEN
      RAISE EXCEPTION 'a stamped member needs the sha256 of the stamped bytes (%)', e->>'storage_key';
    END IF;
    -- the bytes as they download, where they differ from the frozen ones: the
    -- stored .gz of a mosaic (its frozen hash is of the uncompressed image),
    -- the size of a stamped copy
    IF e->>'delivered_hash' IS NOT NULL AND e->>'delivered_hash' !~ '^sha256:[0-9a-f]{64}$' THEN
      RAISE EXCEPTION 'malformed delivered hash for %', e->>'storage_key';
    END IF;
    IF v_new IN ('copied', 'stamped') AND e->>'storage_key' LIKE '%.gz' AND e->>'delivered_hash' IS NULL THEN
      RAISE EXCEPTION 'a compressed member needs the sha256 of its stored bytes (%)', e->>'storage_key';
    END IF;
    SELECT * INTO m FROM dr_manifest WHERE tag = p_tag AND storage_key = e->>'storage_key' FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'no member % in %', e->>'storage_key', p_tag; END IF;
    -- The outcome must be for THIS member's frozen bytes: a pass that fetched
    -- its page before the tag was purged and re-frozen carries the old
    -- generation's content hash (Codex on #601). Same hash = same bytes, so an
    -- old outcome is only applied when it is still true.
    IF e->>'content_hash' IS DISTINCT FROM m.content_hash THEN
      RAISE EXCEPTION 'outcome for % is for content % but the member froze %; refetch and rerun',
        m.storage_key, COALESCE(e->>'content_hash', '<none>'), m.content_hash;
    END IF;
    IF v_new = 'stamped' AND m.product_type NOT IN ('nirspec_spec', 'nirspec_lines') THEN
      RAISE EXCEPTION 'only NIRSpec FITS finals are stamped (% is %)', m.storage_key, m.product_type;
    END IF;
    -- The pools. public/ is served signed out, so nothing reaches it that was
    -- not public at the freeze; and a public file's copy is there and nowhere
    -- else, or the release's file list would name an address nobody can read.
    IF v_new IN ('copied', 'stamped') THEN
      IF v_key LIKE 'public/%' AND dr_member_pool(m.program_slug, v_pub) <> 'public' THEN
        RAISE EXCEPTION '% is not public at the freeze of %: its copy cannot be under public/', m.storage_key, p_tag;
      END IF;
      IF v_key LIKE 'archive/%' AND dr_member_pool(m.program_slug, v_pub) = 'public' THEN
        RAISE EXCEPTION '% is public at the freeze of %: its copy belongs under public/ (got %)', m.storage_key, p_tag, v_key;
      END IF;
    END IF;
    -- A science hash the pass computed for a member frozen without one is kept
    -- (member + archive row), so later releases can reuse the stamped object
    -- (Codex on #601). A frozen hash is never overwritten.
    IF e->>'science_hash' IS NOT NULL THEN
      IF e->>'science_hash' !~ '^sha256:[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'malformed science hash for %', m.storage_key;
      END IF;
      IF m.science_hash IS NOT NULL AND m.science_hash <> e->>'science_hash' THEN
        RAISE EXCEPTION 'science hash of % disagrees with the frozen one', m.storage_key;
      END IF;
      m.science_hash := COALESCE(m.science_hash, e->>'science_hash');
    END IF;
    -- A member already archived stays archived: a slower concurrent run's
    -- failed / pending outcome for the same bytes is stale and ignored
    -- (Codex on #601); it is counted, not applied.
    IF m.byte_state IN ('copied', 'stamped') AND v_new IN ('failed', 'pending') THEN
      n_stale := n_stale + 1;
      CONTINUE;
    END IF;

    -- The archive row the outcome builds on must not be one a collection has
    -- claimed (its bytes are going), and the object the outcome names (found
    -- or written) must not have been deleted by a collection since the pass
    -- fetched its page (page_at, the server clock when dr_bytes_pending handed
    -- the row out; the tombstone dr_archive_collect_finish writes): either way
    -- the member fails with a reason and the next run, on a fresh page, copies
    -- again (P4e). The existing row is locked first so a collection finishing
    -- under us is waited for, then seen as absent plus its tombstone.
    IF v_new IN ('copied', 'stamped') THEN
      SELECT so.status INTO v_existing FROM storage_objects so
       WHERE so.backend = m.backend AND so.bucket = m.bucket AND so.storage_key = v_key AND so.root = 'archive'
       FOR UPDATE;
      IF FOUND AND v_existing <> 'archived' THEN
        v_new := 'failed';
        e := e || jsonb_build_object('error', format('archive object %s is being collected; copy it again', v_key));
      ELSIF NOT FOUND AND (e->>'page_at') IS NOT NULL
            AND EXISTS (SELECT 1 FROM archive_collections c
                         WHERE c.storage_key = v_key AND c.collected_at > (e->>'page_at')::timestamptz) THEN
        v_new := 'failed';
        e := e || jsonb_build_object('error', format('archive object %s was collected at %s, after this pass fetched its page; copy it again',
                                                     v_key, (SELECT c.collected_at FROM archive_collections c WHERE c.storage_key = v_key)));
      END IF;
    END IF;

    -- A newly created archive object gets its registry row (an existing row:
    -- the same object reused, or a crash after the insert, is kept as it is;
    -- archive rows are immutable).
    IF v_new IN ('copied', 'stamped') AND (e->'registry') IS NOT NULL AND jsonb_typeof(e->'registry') = 'object' THEN
      INSERT INTO storage_objects (backend, bucket, storage_key, root, status, content_hash, science_hash,
                                   size_bytes, stored_size_bytes, content_type, product_type, instrument,
                                   observation, field, filter, spectrum_name, program_slug, deployment_id,
                                   cfpipe_version, archived_from_key, archived_at, uploaded_by, updated_at)
      VALUES (m.backend, m.bucket, v_key, 'archive', 'archived',
              CASE WHEN v_new = 'stamped' THEN v_hash ELSE m.content_hash END,
              m.science_hash,
              COALESCE((e->'registry'->>'size_bytes')::bigint, m.size_bytes),
              (e->'registry'->>'stored_size_bytes')::bigint,
              COALESCE(e->'registry'->>'content_type', 'application/octet-stream'),
              m.product_type, e->'registry'->>'instrument',
              -- provenance only: an observation or deployment removed since
              -- the freeze must not abort the batch on its foreign key
              (SELECT o.observation FROM observations o WHERE o.observation = e->'registry'->>'observation'),
              m.field, e->'registry'->>'filter', m.spectrum_name, m.program_slug,
              (SELECT d.id FROM deployments d WHERE d.id = (e->'registry'->>'deployment_id')::integer),
              e->'registry'->>'cfpipe_version',
              m.storage_key, now(), auth.uid(), now())
      ON CONFLICT (backend, bucket, storage_key) DO NOTHING;
      GET DIAGNOSTICS v_rows = ROW_COUNT;
      n_registered := n_registered + v_rows;
    END IF;
    IF v_new IN ('copied', 'stamped') AND NOT EXISTS (
         SELECT 1 FROM storage_objects so
         WHERE so.backend = m.backend AND so.bucket = m.bucket AND so.storage_key = v_key
           AND so.root = 'archive' AND so.status = 'archived') THEN
      RAISE EXCEPTION 'archive object % is not registered as archived (pass its registry row; a collecting row is being deleted, retry later)', v_key;
    END IF;

    -- ...and on the live registry row a later freeze copies it from, while
    -- that row still describes these exact bytes and has none (Codex on #601)
    IF e->>'science_hash' IS NOT NULL THEN
      UPDATE storage_objects so
         SET science_hash = e->>'science_hash', updated_at = now()
       WHERE so.backend = m.backend AND so.bucket = m.bucket AND so.storage_key = m.storage_key
         AND so.root = 'live' AND so.content_hash = m.content_hash AND so.science_hash IS NULL;
    END IF;
    UPDATE dr_manifest
       SET byte_state = v_new,
           science_hash = m.science_hash,
           archive_key = CASE WHEN v_new IN ('copied', 'stamped') THEN v_key END,
           stamped_hash = CASE WHEN v_new = 'stamped' THEN v_hash END,
           delivered_hash = CASE WHEN v_new IN ('copied', 'stamped') THEN e->>'delivered_hash' END,
           delivered_size_bytes = CASE WHEN v_new IN ('copied', 'stamped') THEN (e->>'delivered_size_bytes')::bigint END,
           byte_error = CASE WHEN v_new = 'failed' THEN left(COALESCE(e->>'error', 'failed'), 2000) END,
           updated_at = now()
     WHERE tag = p_tag AND storage_key = m.storage_key;
    n_marked := n_marked + 1;
    CASE v_new WHEN 'copied' THEN n_copied := n_copied + 1;
               WHEN 'stamped' THEN n_stamped := n_stamped + 1;
               WHEN 'failed' THEN n_failed := n_failed + 1;
               ELSE n_pending := n_pending + 1; END CASE;
    -- the file list that names this member: 'public' for a program's file
    -- (the one program-scoped export file), else its field-level component
    v_partitions := array_append(v_partitions, CASE WHEN m.program_slug IS NOT NULL THEN 'public' ELSE m.component END);
  END LOOP;

  -- Built member files no longer match the rows: back to pending.
  UPDATE dr_exports
     SET state = 'pending', sha256 = NULL, size_bytes = NULL, rows = NULL, built_at = NULL, error = NULL,
         claim_token = NULL, claimed_at = NULL
   -- `building` too: a builder mid-way through this file read the old rows,
   -- and dr_export_mark refuses its ready mark once the row is not building
   -- (lock order: the release row is already held above, as in dr_export_mark)
   WHERE tag = p_tag AND stream = 'manifest' AND state IN ('ready', 'building') AND partition = ANY (v_partitions);

  IF n_copied + n_stamped > 0 THEN
    INSERT INTO deploy_events (actor, action, affected_count, metadata)
    VALUES (auth.uid(), 'archive', n_copied + n_stamped,
            jsonb_build_object('dr_tag', p_tag, 'copied', n_copied, 'stamped', n_stamped,
                               'registered', n_registered, 'failed', n_failed));
  END IF;

  RETURN jsonb_build_object('tag', p_tag, 'marked', n_marked, 'copied', n_copied, 'stamped', n_stamped,
                            'failed', n_failed, 'pending', n_pending, 'registered', n_registered,
                            'stale', n_stale, 'state', dr_derive_state(p_tag));
END;
$function$;

CREATE OR REPLACE FUNCTION public.dr_bytes_pending (
  p_tag            text,
  p_after          text    DEFAULT NULL::text,
  p_limit          integer DEFAULT 500,
  p_include_failed boolean DEFAULT false,
  p_prefix         text    DEFAULT NULL::text
)
  RETURNS TABLE (
    storage_key          text,
    product_type         text,
    component            text,
    program_slug         text,
    field                text,
    spectrum_name        text,
    backend              text,
    bucket               text,
    content_hash         text,
    science_hash         text,
    size_bytes           bigint,
    byte_state           text,
    source_key           text,
    source_root          text,
    source_stored_size   bigint,
    reuse_archive_key    text,
    reuse_stamped_hash   text,
    reuse_size_bytes     bigint,
    reuse_candidates     jsonb,
    registry             jsonb,
    target_collected_at  timestamp with time zone,
    page_at              timestamp with time zone,
    known_delivered_hash text,
    pool                 text
  )
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  v_pub text[] := dr_public_programs(p_tag);
BEGIN
  PERFORM dr_require_admin();
  IF NOT EXISTS (SELECT 1 FROM dr_releases r WHERE r.tag = p_tag) THEN
    RAISE EXCEPTION 'no release %', p_tag;
  END IF;
  RETURN QUERY
  WITH page AS (
    SELECT m.*, dr_member_pool(m.program_slug, v_pub) AS pool FROM dr_manifest m
    WHERE m.tag = p_tag
      AND m.byte_state IN ('pending', 'failed')
      AND (m.byte_state = 'pending' OR p_include_failed)
      AND (p_after IS NULL OR m.storage_key > p_after)
      -- one observation / field first (the S gate): a key prefix
      AND (p_prefix IS NULL OR (m.storage_key >= p_prefix AND left(m.storage_key, length(p_prefix)) = p_prefix))
    ORDER BY m.storage_key
    LIMIT LEAST(GREATEST(COALESCE(p_limit, 500), 1), 2000)
  )
  SELECT pg.storage_key, pg.product_type, pg.component, pg.program_slug, pg.field,
         pg.spectrum_name, pg.backend, pg.bucket, pg.content_hash, pg.science_hash,
         pg.size_bytes, pg.byte_state,
         CASE WHEN live.id IS NOT NULL THEN live.storage_key ELSE ret.storage_key END,
         CASE WHEN live.id IS NOT NULL THEN 'live' WHEN ret.id IS NOT NULL THEN 'archive' END,
         -- the STORED size; a transport-compressed object (.gz key) without a
         -- recorded stored size is unknown (NULL), never its logical size
         -- (Codex on #601)
         CASE WHEN live.id IS NOT NULL THEN
                CASE WHEN pg.storage_key LIKE '%.gz' THEN live.stored_size_bytes
                     ELSE COALESCE(live.stored_size_bytes, live.size_bytes) END
              ELSE
                CASE WHEN pg.storage_key LIKE '%.gz' THEN ret.stored_size_bytes
                     ELSE COALESCE(ret.stored_size_bytes, ret.size_bytes) END END,
         reuse.cands->0->>'archive_key', reuse.cands->0->>'stamped_hash',
         (reuse.cands->0->>'size_bytes')::bigint, COALESCE(reuse.cands, '[]'::jsonb),
         jsonb_build_object(
           'content_type', COALESCE(live.content_type, ret.content_type, src.content_type),
           'stored_size_bytes', COALESCE(live.stored_size_bytes, ret.stored_size_bytes),
           'instrument', COALESCE(live.instrument, ret.instrument, src.instrument),
           'observation', COALESCE(live.observation, ret.observation, src.observation),
           'filter', COALESCE(live.filter, ret.filter, src.filter),
           'deployment_id', COALESCE(live.deployment_id, ret.deployment_id, src.deployment_id),
           'cfpipe_version', COALESCE(live.cfpipe_version, ret.cfpipe_version, src.cfpipe_version),
           'retained_key', ret.storage_key),
         -- the tombstone of the member's unstamped copy target, if a collection
         -- deleted that key in the last 7 days: the pass copies again instead of
         -- healing on an object that predates it (stamped targets carry the tag
         -- in their bytes, so only this tag's own purge could have deleted one)
         (SELECT c.collected_at FROM archive_collections c
           WHERE c.storage_key = pg.pool || '/' || substr(pg.content_hash, 8) || '/' || substr(pg.storage_key, 6)),
         -- when this page was handed out (server clock): an outcome built on
         -- it is refused by dr_bytes_mark if a collection deleted its key after
         now(),
         -- the sha256 of the copy target as it is stored, when another release
         -- already recorded it (an unchanged mosaic is then not read again)
         -- (a published release's: its object is referenced for good, so it is
         -- the object that hash was taken from)
         (SELECT d.delivered_hash FROM dr_manifest d
           JOIN dr_releases dr ON dr.tag = d.tag AND dr.state IN ('published', 'withdrawn')
           WHERE d.archive_key = pg.pool || '/' || substr(pg.content_hash, 8) || '/' || substr(pg.storage_key, 6)
             AND d.byte_state = 'copied' AND d.delivered_hash IS NOT NULL
           LIMIT 1),
         pg.pool
  FROM page pg
  -- the registry row the freeze captured (its metadata survives a redeploy)
  LEFT JOIN storage_objects src ON src.id = pg.registry_id
  -- the live object, while it still holds the frozen bytes
  LEFT JOIN LATERAL (
    SELECT so.* FROM storage_objects so
    WHERE so.backend = pg.backend AND so.bucket = pg.bucket AND so.storage_key = pg.storage_key
      AND so.root = 'live' AND so.status = 'active' AND so.content_hash = pg.content_hash
    LIMIT 1
  ) live ON true
  -- an unstamped archive copy of exactly the frozen bytes (retain-on-supersede,
  -- or an earlier release's server-side copy)
  LEFT JOIN LATERAL (
    SELECT so.* FROM storage_objects so
    WHERE so.root = 'archive' AND so.status = 'archived'
      AND so.content_hash = pg.content_hash AND so.archived_from_key = pg.storage_key
    -- the copy already in the member's pool first; one in the other pool is
    -- the source the pass copies from (a public member from a private copy,
    -- and a member no longer public from a public one: dr_bytes_mark takes a
    -- member's copy in its own pool only)
    ORDER BY (so.storage_key LIKE pg.pool || '/%') DESC, so.id
    LIMIT 1
  ) ret ON true
  -- stamped objects another release made from the same science (D-P4-2,
  -- D-P4-6): the first PUBLISHED release to archive a file owns its stamp,
  -- and every later pass reuses that object. Only a published (or withdrawn)
  -- release's stamp is offered, so an unpublished tag (a rehearsal, a failed
  -- attempt) can never reach a published file's CMPFRDR, and a purge of that
  -- tag collects its stamped copies without anything pointing at them. Every
  -- candidate, earliest archived first: the pass reuses the first whose
  -- object still exists, so a missing one falls through to the next (or to a
  -- fresh stamp).
  LEFT JOIN LATERAL (
    SELECT jsonb_agg(jsonb_build_object('archive_key', d.archive_key, 'stamped_hash', d.stamped_hash,
                                        'size_bytes', COALESCE(so.stored_size_bytes, so.size_bytes))
                     ORDER BY so.archived_at, d.tag) AS cands
    FROM dr_manifest d
    JOIN dr_releases dr ON dr.tag = d.tag AND dr.state IN ('published', 'withdrawn')
    JOIN storage_objects so ON so.root = 'archive' AND so.status = 'archived'
                           AND so.storage_key = d.archive_key
    WHERE pg.product_type IN ('nirspec_spec', 'nirspec_lines') AND pg.science_hash IS NOT NULL
      AND d.science_hash = pg.science_hash AND d.storage_key = pg.storage_key
      AND d.tag <> pg.tag AND d.byte_state = 'stamped'
  ) reuse ON true
  ORDER BY pg.storage_key;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_bytes_pending"(text, text, integer, boolean, text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_diff (
  p_tag   text,
  p_limit integer DEFAULT 20
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '120s'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
  v_limit int := LEAST(GREATEST(COALESCE(p_limit, 20), 0), 500);
  v_out jsonb;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.state IN ('draft', 'freezing', 'failed') THEN
    RAISE EXCEPTION 'release % is % (nothing frozen to compare)', p_tag, r.state;
  END IF;

  WITH
  sp AS (
    SELECT d.spectrum_name, d.program_slug, d.observation,
           CASE
             WHEN s.spectrum_id IS NULL THEN 'spectrum_gone'
             WHEN s.deploy_status IS DISTINCT FROM 'published' THEN 'spectrum_unpublished'
             WHEN d.science_hash IS NOT NULL AND s.science_hash IS NOT NULL
                  AND d.science_hash <> s.science_hash THEN 'spectrum_science_changed'
             WHEN (d.science_hash IS NULL OR s.science_hash IS NULL)
                  AND d.file_hash IS DISTINCT FROM s.file_hash THEN 'spectrum_science_changed'
           END AS kind,
           -- the hashes the comparison above used: the file hash when either
           -- side has no science hash (Codex on #602)
           CASE WHEN d.science_hash IS NOT NULL AND s.science_hash IS NOT NULL
                THEN jsonb_build_object('frozen', d.science_hash, 'live', s.science_hash,
                                        'live_status', s.deploy_status)
                ELSE jsonb_build_object('frozen', d.file_hash, 'live', s.file_hash,
                                        'compared', 'file_hash', 'live_status', s.deploy_status)
           END AS detail
    FROM dr_spectra d
    LEFT JOIN spectra s ON s.spectrum_name = d.spectrum_name
    WHERE d.tag = p_tag
  ),
  sp_new AS (
    SELECT s.spectrum_name, s.program_slug, s.observation, 'spectrum_new'::text AS kind,
           jsonb_build_object('live', s.science_hash) AS detail
    FROM spectra s
    WHERE s.deploy_status = 'published'
      AND (r.components ? 'nirspec')
      AND NOT EXISTS (SELECT 1 FROM dr_spectra d WHERE d.tag = p_tag AND d.spectrum_name = s.spectrum_name)
  ),
  ob AS (
    -- d.object_id is the live objects.object_id at the freeze; d.object_name the frozen name
    SELECT d.object_id AS object_id, d.object_name AS name, k.kind, k.detail
    FROM dr_objects d
    LEFT JOIN objects o ON o.object_id = d.object_id
    CROSS JOIN LATERAL (VALUES
      (CASE WHEN o.object_id IS NULL OR NOT o.is_active THEN 'object_gone' END,
       jsonb_build_object('live_active', o.is_active)),
      (CASE WHEN o.is_active AND o.object_name IS DISTINCT FROM d.object_name THEN 'object_renamed' END,
       jsonb_build_object('frozen', d.object_name, 'live', o.object_name)),
      (CASE WHEN o.is_active AND (o.redshift IS NULL) <> (d.redshift IS NULL)
             OR o.is_active AND abs(o.redshift - d.redshift) > 1e-6 THEN 'object_redshift_changed' END,
       jsonb_build_object('frozen', d.redshift, 'live', o.redshift)),
      (CASE WHEN o.is_active AND o.redshift_quality IS DISTINCT FROM d.redshift_quality THEN 'object_quality_changed' END,
       jsonb_build_object('frozen', d.redshift_quality, 'live', o.redshift_quality)),
      (CASE WHEN o.is_active AND COALESCE(o.needs_review, false)
                 AND NOT d.needs_review THEN 'review_raised' END,
       jsonb_build_object('live_reviewed', o.reviewed_spectrum_ids)),
      (CASE WHEN o.is_active AND NOT COALESCE(o.needs_review, false)
                 AND d.needs_review THEN 'review_cleared' END,
       '{}'::jsonb)
    ) AS k(kind, detail)
    WHERE d.tag = p_tag AND k.kind IS NOT NULL
  ),
  allk AS (
    SELECT kind, jsonb_build_object('spectrum_name', spectrum_name, 'program_slug', program_slug,
                                    'observation', observation) || detail AS item
    FROM sp WHERE kind IS NOT NULL
    UNION ALL
    SELECT kind, jsonb_build_object('spectrum_name', spectrum_name, 'program_slug', program_slug,
                                    'observation', observation) || detail
    FROM sp_new
    UNION ALL
    SELECT kind, jsonb_build_object('object_id', object_id, 'name', name) || detail FROM ob
  ),
  ranked AS (
    SELECT kind, item, count(*) OVER (PARTITION BY kind) AS n,
           row_number() OVER (PARTITION BY kind ORDER BY item::text) AS rn
    FROM allk
  )
  SELECT jsonb_build_object(
           'tag', p_tag, 'state', r.state, 'frozen_at', r.frozen_at,
           'counts', COALESCE((SELECT jsonb_object_agg(kind, n) FROM (SELECT DISTINCT kind, n FROM ranked) c), '{}'::jsonb),
           'samples', COALESCE((SELECT jsonb_object_agg(kind, items) FROM (
                                  SELECT kind, jsonb_agg(item ORDER BY rn) AS items
                                  FROM ranked WHERE rn <= v_limit GROUP BY kind) s), '{}'::jsonb))
    INTO v_out;
  RETURN v_out;
END;
$function$;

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
      SELECT 'line_fits', count(*) FROM dr_line_fits f JOIN dr_spectra s ON s.tag = f.tag AND s.spectrum_id = f.spectrum_id
      WHERE f.tag = p_tag AND s.program_slug = ANY (v_pub)
      UNION ALL
      SELECT 'photometry', count(*) FROM dr_catalog_matches ph
      JOIN dr_objects o ON o.tag = ph.tag AND o.object_id = ph.object_id
      WHERE ph.tag = p_tag AND o.evidence_programs && v_pub
      UNION ALL
      SELECT 'manifest', count(*) FROM dr_manifest m
      WHERE m.tag = p_tag AND m.component <> 'page' AND m.program_slug = ANY (v_pub)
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
             'photo_z', o.photo_z, 'photo_z_err_lo', o.photo_z_err_lo, 'photo_z_err_hi', o.photo_z_err_hi,
             'has_photometry', o.has_photometry,
             -- the automatic redshift's source spectrum, only when it is one of
             -- the file's programs (the export key keeps its first name)
             'z_source_spectrum_id', CASE WHEN EXISTS (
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

  ELSIF p_stream = 'photometry' THEN
    RETURN QUERY
    SELECT ph.match_id::text,
           jsonb_build_object(
             -- scoped to this partition, as in the objects stream: the file
             -- must not reveal the object's other programs (Codex on #600)
             'match_id', ph.match_id, 'object_id', ph.object_id,
             'programs', (SELECT COALESCE(array_agg(hp ORDER BY hp), '{}'::text[]) FROM unnest(o.evidence_programs) hp WHERE hp = ANY (v_progs)),
             'field', ph.field, 'catalog_name', ph.catalog_name, 'catalog_id', ph.catalog_id,
             'ra', ph.ra, 'dec', ph.dec, 'match_distance_arcsec', ph.match_distance_arcsec,
             'photometry', public.bands_jsonb_of(ph.match_id, p_tag), 'photo_z', ph.photo_z,
             'photo_z_err_lo', ph.photo_z_err_lo, 'photo_z_err_hi', ph.photo_z_err_hi, 'has_pz', ph.has_pz)
    FROM dr_catalog_matches ph
    JOIN dr_objects o ON o.tag = ph.tag AND o.object_id = ph.object_id
    WHERE ph.tag = p_tag AND o.evidence_programs && v_progs
      AND (p_after IS NULL OR ph.match_id > p_after::integer)
    ORDER BY ph.match_id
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
    RAISE EXCEPTION 'unknown export stream % (objects, spectra, line_fits, photometry, manifest)', p_stream;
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
  v_n_spectra bigint; v_n_objects bigint; v_n_lines bigint; v_n_phot bigint; v_n_manifest bigint;
  v_n_targets bigint; v_n_slines bigint; v_n_bands bigint; v_n_nircam bigint; v_n_fields bigint;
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
    DELETE FROM dr_photometry WHERE tag = p_tag;
    DELETE FROM dr_catalog_matches       WHERE tag = p_tag;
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
    -- live table, the frozen table and these INSERTs -- in step.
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
      INSERT INTO dr_spectra (tag, spectrum_id, grating, fits_path, signal_to_noise, created_at, updated_at, target_name, thumbnail_svg_fnu, thumbnail_svg_flambda, file_hash, science_hash, file_size, exposure_time, crds_context, jwst_version, cfpipe_version, date_obs, reduced_at, redshift_auto, chi2_min, confidence, dq_flags, deploy_status, program_slug, observation, spectrum_name, search_text, is_public, filter)
      SELECT p_tag, s.spectrum_id, s.grating, s.fits_path, s.signal_to_noise, s.created_at, s.updated_at, s.target_name, s.thumbnail_svg_fnu, s.thumbnail_svg_flambda, s.file_hash, s.science_hash, s.file_size, s.exposure_time, s.crds_context, s.jwst_version, s.cfpipe_version, s.date_obs, s.reduced_at, s.redshift_auto, s.chi2_min, s.confidence, s.dq_flags, s.deploy_status, s.program_slug, s.observation, s.spectrum_name, s.search_text, s.is_public, s.filter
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
      -- the active objects with a published member; verbatim row + extras
      INSERT INTO dr_objects (tag, object_id, object_name, field, ra, dec, created_at, n_targets, n_spectra, programs, gratings, observations, max_snr, max_exposure_time, photo_z, photo_z_err_lo, photo_z_err_hi, has_photometry, updated_at, redshift_auto, redshift_inspected, redshift_quality, inspected_used_auto, redshift, last_inspected_at, last_inspected_by_uuid, last_inspected_by, last_data_change_at, reviewed_spectrum_ids, needs_review, version, is_active, has_published_spectrum, search_text, is_public, evidence_programs, redshift_auto_spectrum_id)
      SELECT p_tag, o.object_id, o.object_name, o.field, o.ra, o.dec, o.created_at, o.n_targets, o.n_spectra, o.programs, o.gratings, o.observations, o.max_snr, o.max_exposure_time, o.photo_z, o.photo_z_err_lo, o.photo_z_err_hi, o.has_photometry, o.updated_at, o.redshift_auto, o.redshift_inspected, o.redshift_quality, o.inspected_used_auto, o.redshift, o.last_inspected_at, o.last_inspected_by_uuid, o.last_inspected_by, o.last_data_change_at, o.reviewed_spectrum_ids, o.needs_review, o.version, o.is_active, o.has_published_spectrum, o.search_text, o.is_public,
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
    phot AS MATERIALIZED (
      -- cross-match rows of the frozen objects in the SELECTED catalogs
      SELECT ph.match_id
      FROM catalog_matches ph
      JOIN ev ON ev.obj_id = ph.object_id
      WHERE (ph.field || '/' || ph.catalog_name) = ANY (comp.photometry)
    ),
    ins_phot AS (
      INSERT INTO dr_catalog_matches (tag, match_id, object_id, field, ra, dec, catalog_name, catalog_id, match_distance_arcsec, photo_z, photo_z_err_lo, photo_z_err_hi, has_pz, created_at, updated_at)
      SELECT p_tag, ph.match_id, ph.object_id, ph.field, ph.ra, ph.dec, ph.catalog_name, ph.catalog_id, ph.match_distance_arcsec, ph.photo_z, ph.photo_z_err_lo, ph.photo_z_err_hi, ph.has_pz, ph.created_at, ph.updated_at
      FROM catalog_matches ph JOIN phot ON phot.match_id = ph.match_id
      RETURNING 1
    ),
    ins_bands AS (
      INSERT INTO dr_photometry (tag, match_id, band, flux, flux_err, wav, snr, mag, object_id, wav_min, wav_max)
      SELECT p_tag, b.match_id, b.band, b.flux, b.flux_err, b.wav, b.snr, b.mag, b.object_id, b.wav_min, b.wav_max
      FROM photometry b JOIN phot ON phot.match_id = b.match_id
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
      -- (P(z) sidecars are not members: photometry_pz is a key-only product the
      -- layout cannot archive; the frozen dr_catalog_matches rows carry the catalog
      -- values, the sidecars stay live-only -- plan amendment D-P4-5.)
      ON CONFLICT (tag, storage_key) DO NOTHING
      RETURNING 1
    )
    SELECT (SELECT count(*) FROM ins_spectra), (SELECT count(*) FROM ins_objects),
           (SELECT count(*) FROM ins_lines), (SELECT count(*) FROM ins_phot),
           (SELECT count(*) FROM ins_members),
           (SELECT count(*) FROM ins_targets), (SELECT count(*) FROM ins_slines),
           (SELECT count(*) FROM ins_bands), (SELECT count(*) FROM ins_nircam),
           (SELECT count(*) FROM ins_fields), (SELECT n FROM mism),
           pg_snapshot_xmin(pg_current_snapshot())::text::bigint,
           (SELECT count(*) FROM ins_programs), (SELECT count(*) FROM ins_observations),
           (SELECT count(*) FROM ins_shutters)
      INTO v_n_spectra, v_n_objects, v_n_lines, v_n_phot, v_n_manifest,
           v_n_targets, v_n_slines, v_n_bands, v_n_nircam, v_n_fields, v_mismatch, v_xmin,
           v_n_programs, v_n_observations, v_n_shutters;

    -- The dropdown options of the release: the mv_filter_options query over
    -- the frozen rows (same transaction; reads the frozen tables only).
    INSERT INTO dr_filter_options (tag, id, fields, observations, gratings, photometry_bands)
    SELECT p_tag, 1,
      ARRAY(SELECT DISTINCT t.field FROM dr_targets t
            WHERE t.tag = p_tag AND t.has_published_spectrum ORDER BY t.field),
      ARRAY(SELECT DISTINCT t.observation FROM dr_targets t
            WHERE t.tag = p_tag AND t.observation IS NOT NULL AND t.has_published_spectrum ORDER BY t.observation),
      ARRAY(SELECT DISTINCT sp.grating FROM dr_spectra sp
            WHERE sp.tag = p_tag AND sp.deploy_status = 'published' ORDER BY sp.grating),
      ARRAY(SELECT b.band
            FROM dr_photometry b
            JOIN dr_catalog_matches ph ON ph.tag = b.tag AND ph.match_id = b.match_id
            JOIN dr_objects o ON o.tag = ph.tag AND o.object_id = ph.object_id
            WHERE b.tag = p_tag AND o.has_published_spectrum AND o.is_active
            GROUP BY b.band
            ORDER BY min(b.wav) NULLS LAST, b.band);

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
    -- ...and every selected photometry catalog must freeze at least one row: a
    -- catalog whose rows are all orphans or match no frozen object would be
    -- listed as a component with nothing behind it (Codex on #599)
    SELECT string_agg(c, ', ' ORDER BY c) INTO v_missing
    FROM unnest(comp.photometry) c
    WHERE NOT EXISTS (SELECT 1 FROM dr_catalog_matches ph
                      WHERE ph.tag = p_tag AND (ph.field || '/' || ph.catalog_name) = c);
    IF v_missing IS NOT NULL THEN
      RAISE EXCEPTION 'photometry components matching no frozen object (leave them out, or cross-match first): %',
        left(v_missing, 1500);
    END IF;

    -- Every frozen program, proprietary ones included: the totals. Admins
    -- read them from dr_release_totals; the release row gets what describes
    -- its public data only.
    v_totals := jsonb_build_object(
             'spectra', v_n_spectra, 'objects', v_n_objects, 'line_fits', v_n_lines,
             'photometry', v_n_phot, 'manifest', v_n_manifest,
             'targets', v_n_targets, 'spectrum_lines', v_n_slines, 'photometry_bands', v_n_bands,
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
             'photometry_components', to_jsonb(comp.photometry),
             -- per component (nirspec | <instrument>/<field> | photometry/...): file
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
    INSERT INTO dr_release_totals (tag, counts) VALUES (p_tag, v_totals)
    ON CONFLICT (tag) DO UPDATE SET counts = EXCLUDED.counts, updated_at = now();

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
                                 'line_fits', v_n_lines, 'photometry', v_n_phot, 'manifest', v_n_manifest),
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
  SELECT public.redshift_source_rule(
           d.redshift::numeric(10,6), d.redshift_inspected, d.inspected_used_auto, d.reviewed_spectrum_ids,
           d.redshift_auto_spectrum_id, m.ids, m.names, m.z_autos, m.in_view)
  FROM dr_objects d
  CROSS JOIN LATERAL (
    SELECT array_agg(s.spectrum_id ORDER BY s.spectrum_id) AS ids,
           array_agg(s.spectrum_name ORDER BY s.spectrum_id) AS names,
           array_agg(s.redshift_auto ORDER BY s.spectrum_id) AS z_autos,
           array_agg(s.program_slug = ANY (p_programs) ORDER BY s.spectrum_id) AS in_view
    FROM dr_targets t JOIN dr_spectra s ON s.tag = t.tag AND s.target_name = t.target_name
    WHERE t.tag = p_tag AND t.object_id = p_object_id
  ) m
  WHERE d.tag = p_tag AND d.object_id = p_object_id;
$function$;

CREATE OR REPLACE FUNCTION public.dr_observation_references (
  p_observation text
)
  RETURNS TABLE (
    tag          text,
    state        text,
    n_spectra    bigint,
    n_members    bigint,
    n_unarchived bigint,
    blocks       boolean
  )
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
BEGIN
  PERFORM dr_require_admin();
  RETURN QUERY
  WITH sp AS (
    SELECT d.tag, d.spectrum_name FROM dr_spectra d WHERE d.observation = p_observation
  ),
  mem AS (
    SELECT m.tag, count(*) AS n, count(*) FILTER (WHERE m.byte_state NOT IN ('copied', 'stamped')) AS open
    FROM dr_manifest m
    JOIN sp ON sp.tag = m.tag AND sp.spectrum_name = m.spectrum_name
    GROUP BY m.tag
  )
  SELECT r.tag, r.state, (SELECT count(*) FROM sp WHERE sp.tag = r.tag),
         COALESCE(mem.n, 0), COALESCE(mem.open, 0),
         -- a published release keeps its observation live (plan §6 P4d); an
         -- unpublished one blocks only while bytes it froze are not archived yet
         (r.state = 'published' OR (r.state NOT IN ('withdrawn', 'failed') AND COALESCE(mem.open, 0) > 0))
  FROM dr_releases r
  LEFT JOIN mem ON mem.tag = r.tag
  WHERE EXISTS (SELECT 1 FROM sp WHERE sp.tag = r.tag)
  ORDER BY r.tag;
END;
$function$;

CREATE OR REPLACE FUNCTION public.dr_page_set (
  p_tag      text,
  p_markdown text,
  p_assets   jsonb DEFAULT '[]'::jsonb
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
  v_asset jsonb;
  v_name text; v_key text; v_hash text; v_size bigint;
  v_prefix text;
  v_removed text[];
  n_assets int := 0;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.state = 'withdrawn' THEN
    RAISE EXCEPTION 'release % is withdrawn; its page is not edited', p_tag;
  END IF;
  IF r.state IN ('draft', 'freezing') THEN
    RAISE EXCEPTION 'release % is %; set its page once the freeze has landed', p_tag, r.state;
  END IF;
  IF p_markdown IS NULL OR length(p_markdown) = 0 THEN
    RAISE EXCEPTION 'the page markdown is empty';
  END IF;
  IF octet_length(p_markdown) > 1048576 THEN
    RAISE EXCEPTION 'the page markdown exceeds 1 MB';
  END IF;
  IF p_assets IS NULL OR jsonb_typeof(p_assets) <> 'array' THEN
    RAISE EXCEPTION 'p_assets must be a JSON array';
  END IF;
  IF jsonb_array_length(p_assets) > 50 THEN
    RAISE EXCEPTION 'at most 50 page assets (got %)', jsonb_array_length(p_assets);
  END IF;
  v_prefix := 'dr/' || p_tag || '/page/';

  -- validate every asset before touching the manifest
  FOR v_asset IN SELECT * FROM jsonb_array_elements(p_assets) LOOP
    IF jsonb_typeof(v_asset) <> 'object' THEN
      RAISE EXCEPTION 'every page asset must be an object {name, storage_key, content_hash, size_bytes}, got %', left(v_asset::text, 80);
    END IF;
    v_name := v_asset->>'name'; v_key := v_asset->>'storage_key'; v_hash := v_asset->>'content_hash';
    IF v_asset->'size_bytes' IS NULL OR jsonb_typeof(v_asset->'size_bytes') <> 'number' THEN
      RAISE EXCEPTION 'page asset % needs a numeric size_bytes', coalesce(v_name, '(null)');
    END IF;
    v_size := (v_asset->>'size_bytes')::bigint;
    IF v_name IS NULL OR v_name !~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$' THEN
      RAISE EXCEPTION 'bad page asset name %', coalesce(v_name, '(null)');
    END IF;
    IF v_name = 'README.md' THEN
      RAISE EXCEPTION 'README.md is the page markdown itself, never an asset';
    END IF;
    IF v_hash IS NULL OR v_hash !~ '^sha256:[0-9a-f]{64}$' THEN
      RAISE EXCEPTION 'page asset % needs a sha256 content hash', v_name;
    END IF;
    -- content-addressed: dr/<tag>/page/<first 16 hex of the sha256>/<name>, so
    -- a changed figure gets a new key and no key is ever overwritten or
    -- deleted-then-replaced (a published release's keys are never written)
    IF v_key IS DISTINCT FROM (v_prefix || left(substr(v_hash, 8), 16) || '/' || v_name) THEN
      RAISE EXCEPTION 'page asset % must live at %, not %', v_name,
        v_prefix || left(substr(v_hash, 8), 16) || '/' || v_name, coalesce(v_key, '(null)');
    END IF;
    IF v_size IS NULL OR v_size < 1 OR v_size > 26214400 THEN
      RAISE EXCEPTION 'page asset % must be between 1 byte and 25 MB (got %)', v_name, coalesce(v_size::text, 'null');
    END IF;
    IF coalesce(v_asset->>'backend', 'osn') <> 'osn' OR coalesce(v_asset->>'bucket', 'data') <> 'data' THEN
      RAISE EXCEPTION 'page asset % must live on osn/data', v_name;
    END IF;
  END LOOP;
  IF (SELECT count(DISTINCT x->>'name') FROM jsonb_array_elements(p_assets) x) <> jsonb_array_length(p_assets) THEN
    RAISE EXCEPTION 'duplicate page asset names';
  END IF;

  -- the keys this call retires: the deletion authority for the object store
  -- (the CLI deletes exactly these after the call succeeds, never a prefix
  -- listing, so concurrent pushes each remove only what their own call did)
  SELECT COALESCE(array_agg(m.storage_key ORDER BY m.storage_key), '{}'::text[]) INTO v_removed
  FROM dr_manifest m
  WHERE m.tag = p_tag AND m.component = 'page'
    AND m.storage_key <> ALL (ARRAY(SELECT x->>'storage_key' FROM jsonb_array_elements(p_assets) x));
  DELETE FROM dr_manifest WHERE tag = p_tag AND component = 'page';
  INSERT INTO dr_manifest (tag, storage_key, component, program_slug, field, product_type, spectrum_name,
                           backend, bucket, content_hash, science_hash, size_bytes, registry_id,
                           archive_key, byte_state, stamped_hash, byte_error, updated_at)
  SELECT p_tag, x->>'storage_key', 'page', NULL, NULL, 'dr_page_asset', NULL,
         'osn', 'data', x->>'content_hash', NULL, (x->>'size_bytes')::bigint, NULL,
         x->>'storage_key', 'copied', NULL, NULL, now()
  FROM jsonb_array_elements(p_assets) x;
  GET DIAGNOSTICS n_assets = ROW_COUNT;

  UPDATE dr_releases
     SET page_md = p_markdown, updated_at = now(),
         page_updated_at = CASE WHEN r.state IN ('published', 'retired') THEN now() ELSE page_updated_at END
   WHERE tag = p_tag;
  INSERT INTO deploy_events (actor, action, affected_count, metadata)
  VALUES (auth.uid(), 'page_dr', n_assets,
          jsonb_build_object('dr_tag', p_tag, 'markdown_bytes', octet_length(p_markdown), 'assets', n_assets,
                             'removed', coalesce(array_length(v_removed, 1), 0)));
  RETURN jsonb_build_object('tag', p_tag, 'state', r.state, 'markdown_bytes', octet_length(p_markdown), 'assets', n_assets,
                            'removed_keys', to_jsonb(v_removed));
END;
$function$;

CREATE OR REPLACE FUNCTION public.dr_program_roster (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
  SELECT COALESCE(jsonb_object_agg(t.program_slug, jsonb_build_object(
           'is_public', true, 'spectra', t.n,
           'name', (SELECT p.program_name FROM programs p WHERE p.program_slug = t.program_slug),
           'cfpipe_versions', t.versions, 'crds_contexts', t.contexts)), '{}'::jsonb)
  FROM (SELECT s.program_slug, count(*) AS n,
               COALESCE(jsonb_agg(DISTINCT s.cfpipe_version) FILTER (WHERE s.cfpipe_version IS NOT NULL), '[]'::jsonb) AS versions,
               COALESCE(jsonb_agg(DISTINCT s.crds_context) FILTER (WHERE s.crds_context IS NOT NULL), '[]'::jsonb) AS contexts
        FROM dr_spectra s
        WHERE s.tag = p_tag AND s.program_slug = ANY (dr_public_programs(p_tag))
        GROUP BY s.program_slug) t;
$function$;

CREATE OR REPLACE FUNCTION public.dr_readiness()
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '120s'
  AS $function$
DECLARE
  v_is_admin boolean;
  v_spectra jsonb;
  v_objects jsonb;
  v_spectra_status jsonb;
  v_nircam_drafts bigint;
  v_deployments jsonb;
  v_leases jsonb;
  v_redrafted jsonb;
  v_dangling jsonb;
  v_etag jsonb;
  v_lines jsonb;
  v_has_sh_spectra boolean;
  v_has_sh_storage boolean;
  v_sh_spectra bigint;
  v_sh_storage bigint;
  v_releases jsonb;
BEGIN
  SELECT COALESCE(up.is_admin, false) INTO v_is_admin
  FROM user_profiles up WHERE up.user_id = auth.uid();
  IF NOT (COALESCE(v_is_admin, false) OR COALESCE(auth.role(), '') = 'service_role') THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  -- 0. data releases (P4a): every tag, newest first.
  SELECT COALESCE(jsonb_agg(jsonb_build_object(
      'tag', r.tag, 'state', r.state, 'components', r.components,
      'freeze_started_at', r.freeze_started_at,
      'frozen_at', r.frozen_at, 'published_at', r.published_at,
      'withdrawn_at', r.withdrawn_at, 'retired_at', r.retired_at,
      'counts', r.counts,
      -- what the freeze held over every program (admins only, as this report is)
      'totals', (SELECT t.counts FROM dr_release_totals t WHERE t.tag = r.tag),
      'error', r.error)
    ORDER BY r.created_at DESC), '[]'::jsonb)
  INTO v_releases
  FROM dr_releases r;

  -- 1. published spectra: one pass, grouped on the three keys we need.
  WITH po AS MATERIALIZED (
    SELECT s.cfpipe_version, s.observation, s.program_slug, count(*) AS n
    FROM spectra s
    WHERE s.deploy_status = 'published'
    GROUP BY 1, 2, 3
  ),
  by_version AS (
    SELECT COALESCE(cfpipe_version, 'unknown') AS v,
           sum(n) AS spectra,
           count(DISTINCT observation) AS observations
    FROM po
    GROUP BY 1
  )
  SELECT jsonb_build_object(
    'spectra_by_version',
      (SELECT COALESCE(jsonb_object_agg(v, jsonb_build_object('spectra', spectra, 'observations', observations)), '{}'::jsonb)
       FROM by_version),
    'published',
      (SELECT jsonb_build_object(
         'spectra', COALESCE(sum(n), 0),
         'observations', count(DISTINCT observation),
         'programs', count(DISTINCT program_slug))
       FROM po))
  INTO v_spectra;

  -- 2. draft / revoked spectra (partial index on deploy_status <> 'published').
  SELECT jsonb_build_object(
    'draft', count(*) FILTER (WHERE deploy_status = 'draft'),
    'revoked', count(*) FILTER (WHERE deploy_status = 'revoked'))
  INTO v_spectra_status
  FROM spectra
  WHERE deploy_status <> 'published';

  -- 3. objects: published / needs_review / implicit pins in one pass over active rows.
  SELECT jsonb_build_object(
    'published', count(*) FILTER (WHERE has_published_spectrum),
    'needs_review', count(*) FILTER (WHERE needs_review),
    'implicit_pins', count(*) FILTER (WHERE inspected_used_auto))
  INTO v_objects
  FROM objects
  WHERE is_active;

  -- 4. NIRCam drafts and deployments by status (small tables).
  SELECT count(*) INTO v_nircam_drafts FROM mosaics WHERE deploy_status = 'draft';

  SELECT jsonb_build_object(
    'draft', count(*) FILTER (WHERE status = 'draft'),
    'revoked', count(*) FILTER (WHERE status = 'revoked'))
  INTO v_deployments
  FROM deployments;

  -- 5. live deploy leases (with the stale flag the takeover rule uses).
  SELECT COALESCE(jsonb_agg(jsonb_build_object(
      'scope_type', d.scope_type,
      'scope_key', d.scope_key,
      'version', d.version,
      'in_progress_by', d.in_progress_by,
      'in_progress_by_username', up.username,
      'in_progress_host', d.in_progress_host,
      'in_progress_since', d.in_progress_since,
      'heartbeat_at', d.heartbeat_at,
      'stale', COALESCE(d.heartbeat_at, d.in_progress_since) < now() - deploy_lease_ttl())
    ORDER BY d.in_progress_since), '[]'::jsonb)
  INTO v_leases
  FROM deploy_scope_state d
  LEFT JOIN user_profiles up ON up.user_id = d.in_progress_by
  WHERE d.in_progress_since IS NOT NULL;

  -- 6. re-drafted NIRCam fields (see the header comment for the definition).
  SELECT COALESCE(jsonb_agg(jsonb_build_object(
      'field', f.field,
      'draft_images', f.n_draft,
      'published_images', f.n_published,
      'published_deployments', f.n_published_deployments)
    ORDER BY f.field), '[]'::jsonb)
  INTO v_redrafted
  FROM (
    SELECT ni.field,
           count(*) FILTER (WHERE ni.deploy_status = 'draft') AS n_draft,
           count(*) FILTER (WHERE ni.deploy_status = 'published') AS n_published,
           (SELECT count(*) FROM deployments dp
             WHERE dp.field = ni.field AND dp.status = 'published') AS n_published_deployments
    FROM mosaics ni
    GROUP BY ni.field
  ) f
  WHERE f.n_draft > 0 AND (f.n_published > 0 OR f.n_published_deployments > 0);

  -- 7. dangling registry rows: active nirspec_spec rows whose spectrum has no
  --    spectra row any more (deploy remove deletes spectra, not registry rows).
  SELECT jsonb_build_object(
    'count', COALESCE(sum(n), 0),
    'by_observation', COALESCE(jsonb_object_agg(COALESCE(observation, 'unknown'), n), '{}'::jsonb))
  INTO v_dangling
  FROM (
    SELECT so.observation, count(*) AS n
    FROM storage_objects so
    WHERE so.status = 'active'
      AND so.product_type = 'nirspec_spec'
      AND NOT EXISTS (SELECT 1 FROM spectra s WHERE s.spectrum_name = so.spectrum_name)
    GROUP BY so.observation
  ) x;

  -- 8. provisional etag: hashes by product_type.
  SELECT COALESCE(jsonb_object_agg(product_type, n), '{}'::jsonb)
  INTO v_etag
  FROM (
    SELECT so.product_type, count(*) AS n
    FROM storage_objects so
    WHERE so.status = 'active'
      AND so.content_hash LIKE 'etag:%'
      AND (so.backend = 'r2' OR so.product_type IN ('nirspec_spec', 'nircam_mosaic', 'miri_mosaic', 'acswfc_mosaic', 'wfc3ir_mosaic'))
    GROUP BY so.product_type
  ) x;

  -- 9. line-fit staleness from the ledger view.
  SELECT jsonb_build_object(
    'total', count(*),
    'stale_redshift', count(*) FILTER (WHERE stale_redshift),
    'stale_spectrum', count(*) FILTER (WHERE stale_spectrum))
  INTO v_lines
  FROM line_fits_status;

  -- 10. science hash coverage, only once the columns exist (P0b, PR #586).
  SELECT EXISTS (SELECT 1 FROM information_schema.columns
                 WHERE table_schema = 'public' AND table_name = 'spectra' AND column_name = 'science_hash'),
         EXISTS (SELECT 1 FROM information_schema.columns
                 WHERE table_schema = 'public' AND table_name = 'storage_objects' AND column_name = 'science_hash')
  INTO v_has_sh_spectra, v_has_sh_storage;
  IF v_has_sh_spectra THEN
    EXECUTE 'SELECT count(*) FROM public.spectra WHERE deploy_status = ''published'' AND science_hash IS NULL'
      INTO v_sh_spectra;
  END IF;
  IF v_has_sh_storage THEN
    EXECUTE 'SELECT count(*) FROM public.storage_objects WHERE status = ''active'' AND product_type = ''nirspec_spec'' AND science_hash IS NULL'
      INTO v_sh_storage;
  END IF;

  RETURN jsonb_build_object(
    'generated_at', now(),
    'spectra_by_version', v_spectra->'spectra_by_version',
    'published', (v_spectra->'published') || jsonb_build_object('objects', v_objects->'published'),
    'drafts', jsonb_build_object(
      'spectra', v_spectra_status->'draft',
      'mosaics', v_nircam_drafts,
      -- the key until 2026-11, for a client that predates the rename
      -- (`campfire dr status` reads it); remove in the release after
      'nircam_images', v_nircam_drafts,
      'deployments', v_deployments->'draft'),
    'revoked', jsonb_build_object(
      'spectra', v_spectra_status->'revoked',
      'deployments', v_deployments->'revoked'),
    'leases', v_leases,
    'releases', v_releases,
    'redrafted_nircam_fields', v_redrafted,
    'dangling_registry_rows', v_dangling,
    'etag_hash_rows', v_etag,
    'line_fits', v_lines,
    'needs_review', v_objects->'needs_review',
    'implicit_pins', v_objects->'implicit_pins',
    'science_hash_missing', jsonb_build_object(
      'spectra', to_jsonb(v_sh_spectra),
      'storage_objects', to_jsonb(v_sh_storage)));
END;
$function$;

CREATE OR REPLACE FUNCTION public.dr_release_counts_public (
  p_tag    text,
  p_totals jsonb
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  pp text[];
  v jsonb := COALESCE(p_totals, '{}'::jsonb);
BEGIN
  IF NOT EXISTS (SELECT 1 FROM dr_spectra s WHERE s.tag = p_tag) THEN
    RETURN v;
  END IF;
  pp := dr_public_programs(p_tag);
  -- counts with no public meaning: how many programs, observations and
  -- shutters were frozen, and a freeze diagnostic
  v := v - 'frozen_programs' - 'frozen_observations' - 'shutters' - 'redshift_auto_mismatch';
  RETURN v || jsonb_build_object(
    'spectra', (SELECT count(*) FROM dr_spectra s WHERE s.tag = p_tag AND s.program_slug = ANY (pp)),
    'targets', (SELECT count(*) FROM dr_targets t WHERE t.tag = p_tag AND t.program_slug = ANY (pp)),
    'objects', (SELECT count(*) FROM dr_objects o WHERE o.tag = p_tag AND o.evidence_programs && pp),
    'line_fits', (SELECT count(*) FROM dr_line_fits f WHERE f.tag = p_tag AND f.program_slug = ANY (pp)),
    'spectrum_lines', (SELECT count(*) FROM dr_lines l
                       JOIN dr_spectra s ON s.tag = l.tag AND s.spectrum_id = l.spectrum_id
                       WHERE l.tag = p_tag AND s.program_slug = ANY (pp)),
    'photometry', (SELECT count(*) FROM dr_catalog_matches ph
                   JOIN dr_objects o ON o.tag = ph.tag AND o.object_id = ph.object_id
                   WHERE ph.tag = p_tag AND o.evidence_programs && pp),
    'photometry_bands', (SELECT count(*) FROM dr_photometry b
                         JOIN dr_objects o ON o.tag = b.tag AND o.object_id = b.object_id
                         WHERE b.tag = p_tag AND o.evidence_programs && pp),
    'manifest', (SELECT count(*) FROM dr_manifest m
                 WHERE m.tag = p_tag AND m.component <> 'page' AND (m.program_slug IS NULL OR m.program_slug = ANY (pp))),
    'manifest_by_type', (SELECT COALESCE(jsonb_object_agg(t.product_type, t.n), '{}'::jsonb)
                         FROM (SELECT m.product_type, count(*) AS n FROM dr_manifest m
                               WHERE m.tag = p_tag AND m.component <> 'page'
                                 AND (m.program_slug IS NULL OR m.program_slug = ANY (pp))
                               GROUP BY m.product_type) t),
    'by_component', COALESCE(v -> 'by_component', '{}'::jsonb)
                    || (SELECT COALESCE(jsonb_object_agg(t.component, COALESCE(v -> 'by_component' -> t.component, '{}'::jsonb)
                                                         || jsonb_build_object('files', t.n, 'bytes', t.b)), '{}'::jsonb)
                        FROM (SELECT c.component,
                                     count(m.storage_key) AS n, COALESCE(sum(m.size_bytes), 0) AS b
                              FROM (SELECT DISTINCT x.component FROM dr_manifest x
                                    WHERE x.tag = p_tag AND x.component <> 'page' AND x.program_slug IS NOT NULL) c
                              LEFT JOIN dr_manifest m ON m.tag = p_tag AND m.component = c.component
                                                     AND (m.program_slug IS NULL OR m.program_slug = ANY (pp))
                              GROUP BY c.component) t),
    'nirspec_programs', cardinality(pp),
    'nirspec_fields', (SELECT count(DISTINCT t.field) FROM dr_spectra s
                       JOIN dr_targets t ON t.tag = s.tag AND t.target_name = s.target_name
                       WHERE s.tag = p_tag AND s.program_slug = ANY (pp)),
    -- `fields` counted every frozen field: the difference from nirspec_fields
    -- was the number of fields only proprietary programs observed
    'fields', (SELECT count(DISTINCT t.field) FROM dr_spectra s
               JOIN dr_targets t ON t.tag = s.tag AND t.target_name = s.target_name
               WHERE s.tag = p_tag AND s.program_slug = ANY (pp)));
END;
$function$;

CREATE OR REPLACE FUNCTION public.dr_snapshot_seal_internal (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '900s'
  AS $function$
DECLARE
  i dr_index_schemas%ROWTYPE;
  t jsonb;
  src record;
  v_table text;
  v_key text[];
  v_col text;
  n bigint;
  v_counts jsonb := '{}'::jsonb;
  -- "not a share-link account" and "a program the caller may read today"
  c_member constant text := '(SELECT NOT public.is_link_account())';
  c_slugs constant text := '(SELECT public.accessible_program_slugs())';
  c_admin constant text := '(SELECT public.is_admin())';
BEGIN
  SELECT * INTO i FROM dr_index_schemas WHERE tag = p_tag AND kind = 'snapshot' FOR UPDATE;
  IF NOT FOUND OR i.state <> 'loading' THEN
    RAISE EXCEPTION 'release % has no snapshot being loaded', p_tag;
  END IF;
  IF (SELECT array_agg(x->>'name' ORDER BY x->>'name') FROM jsonb_array_elements(i.tables) x)
     IS DISTINCT FROM ARRAY['catalog_matches', 'line_fits', 'lines', 'manifest', 'objects', 'observations',
                            'photometry', 'programs', 'shutters', 'spectra', 'targets'] THEN
    RAISE EXCEPTION 'the snapshot of % does not hold the eleven catalog tables', p_tag;
  END IF;

  FOR t IN SELECT value FROM jsonb_array_elements(i.tables) LOOP
    v_table := t->>'name';
    EXECUTE format('SELECT count(*) FROM %I.%I', i.schema_name, v_table) INTO n;
    IF jsonb_typeof(t->'rows') = 'number' AND n <> (t->>'rows')::bigint THEN
      RAISE EXCEPTION 'table % of the snapshot of % holds % rows; % were declared', v_table, p_tag, n, t->>'rows';
    END IF;
    v_counts := v_counts || jsonb_build_object(v_table, n);
    SELECT COALESCE(array_agg(k ORDER BY ord), '{}') INTO v_key
    FROM jsonb_array_elements_text(COALESCE(t->'key', '[]'::jsonb)) WITH ORDINALITY AS k(k, ord);
    IF array_length(v_key, 1) > 0 THEN
      EXECUTE format('ALTER TABLE %I.%I ADD PRIMARY KEY (%s)', i.schema_name, v_table,
                     (SELECT string_agg(format('%I', k), ', ' ORDER BY ord) FROM unnest(v_key) WITH ORDINALITY AS k(k, ord)));
    END IF;
    -- the columns rows are joined and scoped by
    FOR v_col IN
      SELECT a.attname FROM pg_attribute a
      WHERE a.attrelid = format('%I.%I', i.schema_name, v_table)::regclass AND a.attnum > 0 AND NOT a.attisdropped
        AND a.attname IN ('object_id', 'target_id', 'spectrum_id', 'object_name', 'target_name', 'spectrum_name',
                          'fit_object_name', 'match_id', 'program_slug', 'observation', 'storage_key')
        AND a.attname IS DISTINCT FROM v_key[1]
      ORDER BY a.attnum
    LOOP
      EXECUTE format('CREATE INDEX ON %I.%I (%I)', i.schema_name, v_table, v_col);
    END LOOP;
    IF v_table = 'objects' THEN
      EXECUTE format('CREATE INDEX ON %I.objects USING gin (evidence_programs)', i.schema_name);
    END IF;
  END LOOP;

  -- row-level rules: each table's policy is the live table's read rule
  -- (policies.sql: select_spectra_by_access and its siblings), with parents
  -- looked up inside this schema
  FOR src IN
    SELECT * FROM (VALUES
      ('spectra',   format('%s AND program_slug = ANY(%s::text[]) AND (deploy_status = ''published'' OR %s)', c_member, c_slugs, c_admin)),
      ('targets',   format('%s AND program_slug = ANY(%s::text[]) AND (has_published_spectrum OR %s)', c_member, c_slugs, c_admin)),
      -- the live rule tests `programs`; here it is the programs of the object's
      -- FROZEN spectra (evidence_programs). The live column also names a
      -- program whose spectra of the object were all unpublished at the
      -- freeze, none of which is in the snapshot: an account holding only
      -- that program would read an object whose every frozen spectrum is
      -- another program's.
      ('objects',   format('%s AND evidence_programs && %s AND (has_published_spectrum OR %s)', c_member, c_slugs, c_admin)),
      ('manifest',  format('%s AND (program_slug IS NULL OR program_slug = ANY(%s::text[]))', c_member, c_slugs)),
      ('line_fits', format('EXISTS (SELECT 1 FROM %I.spectra s WHERE s.spectrum_id = line_fits.spectrum_id)', i.schema_name)),
      ('lines',     format('EXISTS (SELECT 1 FROM %I.spectra s WHERE s.spectrum_id = lines.spectrum_id)', i.schema_name)),
      ('catalog_matches', format('%s AND object_id IS NOT NULL AND EXISTS (SELECT 1 FROM %I.objects o WHERE o.object_id = catalog_matches.object_id)', c_member, i.schema_name)),
      ('photometry', format('EXISTS (SELECT 1 FROM %I.catalog_matches p WHERE p.match_id = photometry.match_id)', i.schema_name)),
      ('programs',  format('%s AND program_slug = ANY(%s::text[])', c_member, c_slugs)),
      ('observations', format('%s AND program_slug = ANY(%s::text[])', c_member, c_slugs)),
      -- the live rule: no program gate of its own (every signed-in account
      -- sees where the slits were), only the publication flag
      ('shutters',  format('%s AND (has_published_spectrum OR %s)', c_member, c_admin))
    ) AS v(name, rule)
  LOOP
    EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY', i.schema_name, src.name);
    EXECUTE format('CREATE POLICY member_select ON %I.%I FOR SELECT TO authenticated USING (%s)', i.schema_name, src.name, src.rule);
    EXECUTE format('ANALYZE %I.%I', i.schema_name, src.name);
    EXECUTE format('CREATE TRIGGER sealed_rows BEFORE INSERT OR UPDATE OR DELETE ON %I.%I FOR EACH STATEMENT EXECUTE FUNCTION public.dr_index_reject_write()', i.schema_name, src.name);
    EXECUTE format('CREATE TRIGGER sealed_truncate BEFORE TRUNCATE ON %I.%I FOR EACH STATEMENT EXECUTE FUNCTION public.dr_index_reject_write()', i.schema_name, src.name);
  END LOOP;

  EXECUTE format('REVOKE ALL ON SCHEMA %I FROM PUBLIC, anon, authenticated, service_role', i.schema_name);
  EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA %I FROM PUBLIC, anon, authenticated, service_role', i.schema_name);
  EXECUTE format('GRANT USAGE ON SCHEMA %I TO authenticated, service_role', i.schema_name);
  EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA %I TO authenticated, service_role', i.schema_name);
  EXECUTE format('ALTER SCHEMA %I OWNER TO campfire_release_owner', i.schema_name);
  FOR t IN SELECT value FROM jsonb_array_elements(i.tables) LOOP
    EXECUTE format('ALTER TABLE %I.%I OWNER TO campfire_release_owner', i.schema_name, t->>'name');
  END LOOP;

  UPDATE dr_index_schemas SET state = 'sealed', sealed_at = now() WHERE tag = p_tag AND kind = 'snapshot';
  RETURN jsonb_build_object('tag', p_tag, 'schema', i.schema_name, 'rows', v_counts);
END;
$function$;

CREATE OR REPLACE FUNCTION public.enforce_object_user_update_scope()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  AS $function$
BEGIN
    -- Service role (no JWT) and admins can write any column.
    IF auth.uid() IS NULL OR public.is_admin() THEN
        RETURN NEW;
    END IF;

    -- Non-admin users may only touch the inspection set:
    --   redshift_inspected, redshift_quality, last_inspected_at,
    --   last_inspected_by (stamp_inspector overwrites it and its _uuid). version and updated_at are maintained by sibling
    --   triggers; we explicitly allow them to change so this trigger
    --   doesn't reject writes that went through the legitimate path.
    IF OLD.object_name IS DISTINCT FROM NEW.object_name
       OR OLD.field IS DISTINCT FROM NEW.field
       OR OLD.ra IS DISTINCT FROM NEW.ra
       OR OLD.dec IS DISTINCT FROM NEW.dec
       OR OLD.n_targets IS DISTINCT FROM NEW.n_targets
       OR OLD.n_spectra IS DISTINCT FROM NEW.n_spectra
       OR OLD.programs IS DISTINCT FROM NEW.programs
       OR OLD.gratings IS DISTINCT FROM NEW.gratings
       OR OLD.observations IS DISTINCT FROM NEW.observations
       OR OLD.max_snr IS DISTINCT FROM NEW.max_snr
       OR OLD.max_exposure_time IS DISTINCT FROM NEW.max_exposure_time
       OR OLD.photo_z IS DISTINCT FROM NEW.photo_z
       OR OLD.photo_z_err_lo IS DISTINCT FROM NEW.photo_z_err_lo
       OR OLD.photo_z_err_hi IS DISTINCT FROM NEW.photo_z_err_hi
       OR OLD.has_photometry IS DISTINCT FROM NEW.has_photometry
       OR OLD.redshift_auto IS DISTINCT FROM NEW.redshift_auto
       OR OLD.redshift_auto_spectrum_id IS DISTINCT FROM NEW.redshift_auto_spectrum_id
       OR OLD.last_data_change_at IS DISTINCT FROM NEW.last_data_change_at
       OR OLD.inspected_used_auto IS DISTINCT FROM NEW.inspected_used_auto
       OR OLD.is_active IS DISTINCT FROM NEW.is_active
       OR OLD.is_public IS DISTINCT FROM NEW.is_public
       OR OLD.created_at IS DISTINCT FROM NEW.created_at
       OR OLD.search_text IS DISTINCT FROM NEW.search_text
    THEN
        RAISE EXCEPTION 'Non-admin updates to objects may only change inspection fields (redshift_inspected, redshift_quality, last_inspected_at, last_inspected_by)'
            USING ERRCODE = '42501';  -- insufficient_privilege
    END IF;

    RETURN NEW;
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

CREATE OR REPLACE FUNCTION public.filter_accessible_storage_keys (
  p_keys                text[],
  p_program_slugs       text[],
  p_include_unpublished boolean DEFAULT false
)
  RETURNS TABLE (
    storage_key text
  )
  LANGUAGE sql
  STABLE
  AS $function$
  SELECT so.storage_key
  FROM storage_objects so
  WHERE so.storage_key = ANY(p_keys)
    AND (
      (so.status = 'active'
       AND (
         p_include_unpublished
         OR (so.spectrum_name IS NOT NULL AND EXISTS (
               SELECT 1 FROM spectra s
               JOIN targets t ON t.target_name = s.target_name
               WHERE s.spectrum_name = so.spectrum_name
                 AND s.deploy_status = 'published'
                 AND t.program_slug = ANY(p_program_slugs)))
         OR (so.spectrum_name IS NULL AND so.deployment_id IS NOT NULL AND EXISTS (
               SELECT 1 FROM deployments d
               LEFT JOIN observations o ON o.observation = d.observation
               WHERE d.id = so.deployment_id
                 AND d.status = 'published'
                 -- NIRCam field deploy (epic #261, N1): multi-program, public to all
                 -- when published. NIRSpec obs deploy stays program-scoped.
                 AND (d.field IS NOT NULL OR o.program_slug = ANY(p_program_slugs))))
       ))
      OR
      (so.root = 'archive' AND so.status = 'archived'
       AND (
         p_include_unpublished
         OR (so.spectrum_name IS NOT NULL
             AND so.program_slug = ANY(p_program_slugs)
             AND EXISTS (
               SELECT 1 FROM spectra s
               WHERE s.spectrum_name = so.spectrum_name
                 AND s.deploy_status = 'published'))
       ))
    );
$function$;

CREATE OR REPLACE FUNCTION public.filter_link_storage_keys (
  p_keys           text[],
  p_program_slugs  text[],
  p_observation    text    DEFAULT NULL::text,
  p_field          text    DEFAULT NULL::text,
  p_include_drafts boolean DEFAULT false
)
  RETURNS TABLE (
    storage_key text
  )
  LANGUAGE sql
  STABLE
  AS $function$
  SELECT so.storage_key
  FROM storage_objects so
  WHERE so.storage_key = ANY(p_keys)
    -- A link is scoped to exactly one axis (share_links_scope_check). Neither
    -- set means no scope at all: authorize nothing rather than everything.
    AND (p_observation IS NOT NULL OR p_field IS NOT NULL)
    AND (
      (so.status = 'active'
       AND (
         (so.spectrum_name IS NOT NULL AND EXISTS (
            SELECT 1 FROM spectra s
            WHERE s.spectrum_name = so.spectrum_name
              AND (s.deploy_status = 'published'
                   OR (s.deploy_status = 'draft' AND p_include_drafts))
              AND s.program_slug = ANY(p_program_slugs)
              AND s.observation = p_observation))
         OR (so.spectrum_name IS NULL AND so.deployment_id IS NOT NULL AND EXISTS (
               SELECT 1 FROM deployments d
               LEFT JOIN observations o ON o.observation = d.observation
               WHERE d.id = so.deployment_id
                 AND (d.status = 'published'
                      OR (d.status = 'draft' AND p_include_drafts))
                 -- NIRCam field deploy (epic #261, N1): multi-program, public to
                 -- all when published -- so the scope match on the next line is
                 -- the ONLY thing keeping a field link off every other field.
                 AND (d.field IS NOT NULL OR o.program_slug = ANY(p_program_slugs))
                 AND (d.observation = p_observation OR d.field = p_field)))
       ))
      OR
      -- Archive rows (P2): the link branch of the policy's archive disjunct --
      -- the row's own program and observation, and the live spectrum visible
      -- to this link. Observation-scoped links only: archive rows are NIRSpec.
      (so.root = 'archive' AND so.status = 'archived'
       AND so.spectrum_name IS NOT NULL
       AND so.program_slug = ANY(p_program_slugs)
       AND so.observation = p_observation
       AND EXISTS (
         SELECT 1 FROM spectra s
         WHERE s.spectrum_name = so.spectrum_name
           AND (s.deploy_status = 'published'
                OR (s.deploy_status = 'draft' AND p_include_drafts))))
    );
$function$;

CREATE OR REPLACE FUNCTION public.get_activity_feed (
  p_include_comments    boolean DEFAULT true,
  p_include_inspections boolean DEFAULT true,
  p_user_ids            uuid[]  DEFAULT NULL::uuid[],
  p_include_system      boolean DEFAULT false,
  p_field_names         text[]  DEFAULT NULL::text[],
  p_page                integer DEFAULT 1,
  p_page_size           integer DEFAULT 50
)
  RETURNS TABLE (
    id                    text,
    type                  text,
    target_db_id          integer,
    target_display_id     text,
    user_id               uuid,
    ts                    timestamp without time zone,
    content               text,
    edited_at             timestamp without time zone,
    field_name            text,
    old_value             integer,
    new_value             integer,
    user_full_name        text,
    user_is_group_account boolean,
    subject_kind          text,
    total_count           bigint
  )
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
DECLARE
  v_has_user_filter boolean :=
    (p_user_ids IS NOT NULL AND array_length(p_user_ids, 1) > 0) OR p_include_system;
  v_limit integer := LEAST(GREATEST(COALESCE(p_page_size, 50), 1), 100);
  v_offset integer := GREATEST(COALESCE(p_page, 1) - 1, 0) * LEAST(GREATEST(COALESCE(p_page_size, 50), 1), 100);
BEGIN
  IF NOT public.is_admin() THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  RETURN QUERY
  WITH feed AS (
    SELECT
      'comment-' || c.id AS id,
      'comment'::text AS type,
      COALESCE(c.target_id, c.object_id, 0) AS target_db_id,
      COALESCE(t.target_name, oc.object_name, '') AS target_display_id,
      c.user_id,
      c.created_at AS ts,
      c.content,
      c.edited_at,
      NULL::text AS field_name,
      NULL::integer AS old_value,
      NULL::integer AS new_value,
      CASE WHEN c.object_id IS NOT NULL THEN 'object'
           WHEN c.target_id IS NOT NULL THEN 'target' END AS subject_kind
    FROM comments c
    LEFT JOIN targets t ON t.target_id = c.target_id
    LEFT JOIN objects oc ON oc.object_id = c.object_id
    WHERE p_include_comments
      AND NOT c.is_deleted
      AND (c.target_id IS NOT NULL OR c.object_id IS NOT NULL)
      AND (NOT v_has_user_filter
           OR c.user_id = ANY(COALESCE(p_user_ids, '{}'::uuid[])))

    UNION ALL

    SELECT
      'audit-' || f.id,
      'inspection'::text,
      COALESCE(f.target_id, f.object_id, f.spectrum_id, 0),
      COALESCE(
        t.target_name,
        o.object_name,
        CASE WHEN s.spectrum_id IS NOT NULL THEN s.target_name || '/' || s.grating END,
        ''
      ),
      f.user_id,
      f.changed_at,
      NULL::text,
      NULL::timestamp without time zone,
      f.field_name,
      f.old_value,
      f.new_value,
      CASE WHEN f.target_id IS NOT NULL THEN 'target'
           WHEN f.object_id IS NOT NULL THEN 'object'
           WHEN f.spectrum_id IS NOT NULL THEN 'spectrum' END
    FROM flag_audit_log f
    LEFT JOIN targets t ON t.target_id = f.target_id
    LEFT JOIN objects o ON o.object_id = f.object_id
    LEFT JOIN spectra s ON s.spectrum_id = f.spectrum_id
    WHERE p_include_inspections
      AND (p_field_names IS NULL OR f.field_name = ANY(p_field_names))
      AND (NOT v_has_user_filter
           OR f.user_id = ANY(COALESCE(p_user_ids, '{}'::uuid[]))
           OR (p_include_system AND f.user_id IS NULL))
  )
  SELECT
    feed.id,
    feed.type,
    feed.target_db_id,
    feed.target_display_id,
    feed.user_id,
    feed.ts,
    feed.content,
    feed.edited_at,
    feed.field_name,
    feed.old_value,
    feed.new_value,
    up.full_name,
    COALESCE(up.is_group_account, false),
    feed.subject_kind,
    count(*) OVER ()
  FROM feed
  LEFT JOIN user_profiles up ON up.user_id = feed.user_id
  ORDER BY feed.ts DESC, feed.id DESC
  OFFSET v_offset
  LIMIT v_limit;
END;
$function$;

CREATE OR REPLACE FUNCTION public.get_adjacent_objects (
  p_current_object_name   text,
  p_program_slugs         text[],
  p_filter_programs       text[]           DEFAULT NULL::text[],
  p_fields                text[]           DEFAULT NULL::text[],
  p_gratings              text[]           DEFAULT NULL::text[],
  p_gratings_mode         text             DEFAULT 'any'::text,
  p_observations          text[]           DEFAULT NULL::text[],
  p_redshift_quality      integer[]        DEFAULT NULL::integer[],
  p_redshift_min          double precision DEFAULT NULL::double precision,
  p_redshift_max          double precision DEFAULT NULL::double precision,
  p_max_snr_min           double precision DEFAULT NULL::double precision,
  p_max_snr_max           double precision DEFAULT NULL::double precision,
  p_max_exposure_time_min double precision DEFAULT NULL::double precision,
  p_max_exposure_time_max double precision DEFAULT NULL::double precision,
  p_search                text             DEFAULT NULL::text,
  p_inspected_only        boolean          DEFAULT NULL::boolean,
  p_needs_review          boolean          DEFAULT NULL::boolean,
  p_list_ids              integer[]        DEFAULT NULL::integer[],
  p_list_ids_mode         text             DEFAULT 'any'::text,
  p_coord_ra              double precision DEFAULT NULL::double precision,
  p_coord_dec             double precision DEFAULT NULL::double precision,
  p_radius_degrees        double precision DEFAULT NULL::double precision,
  p_sort_column           text             DEFAULT 'object_name'::text,
  p_sort_direction        text             DEFAULT 'asc'::text,
  p_has_photometry        boolean          DEFAULT NULL::boolean,
  p_photo_z_min           double precision DEFAULT NULL::double precision,
  p_photo_z_max           double precision DEFAULT NULL::double precision,
  p_comment_search        text             DEFAULT NULL::text,
  p_comment_search_scope  text             DEFAULT NULL::text,
  p_comment_user_id       uuid             DEFAULT NULL::uuid,
  p_include_unpublished   boolean          DEFAULT false,
  p_line                  text             DEFAULT NULL::text,
  p_line_snr_min          double precision DEFAULT NULL::double precision,
  p_line_snr_max          double precision DEFAULT NULL::double precision,
  p_line_include_stale    boolean          DEFAULT false,
  p_band                  text             DEFAULT NULL::text,
  p_band_mag_min          double precision DEFAULT NULL::double precision,
  p_band_mag_max          double precision DEFAULT NULL::double precision,
  p_band_snr_min          double precision DEFAULT NULL::double precision,
  p_band_snr_max          double precision DEFAULT NULL::double precision,
  p_line_columns          jsonb            DEFAULT NULL::jsonb,
  p_band_columns          jsonb            DEFAULT NULL::jsonb,
  p_object_ids            integer[]        DEFAULT NULL::integer[]
)
  RETURNS TABLE (
    prev_object_name text,
    next_object_name text,
    current_index    bigint,
    total_count      bigint
  )
  LANGUAGE plpgsql
  STABLE
  SET plan_cache_mode TO 'force_custom_plan'
  AS $function$
DECLARE
  v_line_object_ids INTEGER[];
  v_band_object_ids INTEGER[];
  v_filtered_program_slugs TEXT[];
  v_coord_search_active BOOLEAN;
  v_comment_search_active BOOLEAN;
  v_grating_filter_active BOOLEAN;
  v_gratings_mode TEXT;
  v_grating_object_ids INTEGER[];
  v_observation_filter_active BOOLEAN;
  v_observation_object_ids INTEGER[];
  v_list_filter_active BOOLEAN;
  v_list_ids_mode TEXT;
  v_sort_is_text BOOLEAN;
BEGIN
  v_coord_search_active := (p_coord_ra IS NOT NULL AND p_coord_dec IS NOT NULL AND p_radius_degrees IS NOT NULL);
  v_comment_search_active := (
    p_comment_search IS NOT NULL
    AND p_comment_search != ''
    AND p_comment_search_scope IN ('just_me', 'everyone')
  );
  v_grating_filter_active := (p_gratings IS NOT NULL AND array_length(p_gratings, 1) > 0);
  v_gratings_mode := COALESCE(p_gratings_mode, 'any');
  IF v_gratings_mode NOT IN ('any', 'all', 'none') THEN v_gratings_mode := 'any'; END IF;
  v_list_filter_active := (p_list_ids IS NOT NULL AND array_length(p_list_ids, 1) > 0);
  v_list_ids_mode := COALESCE(p_list_ids_mode, 'any');
  IF v_list_ids_mode NOT IN ('any', 'all', 'none') THEN v_list_ids_mode := 'any'; END IF;
  IF p_sort_direction NOT IN ('asc', 'desc') THEN p_sort_direction := 'asc'; END IF;
  -- Same sortable set as get_filtered_objects_paginated (photo_z included).
  IF NOT (p_sort_column IN (
    'object_name', 'field', 'ra', 'dec', 'redshift', 'redshift_quality',
    'n_targets', 'n_spectra', 'max_snr', 'max_exposure_time', 'photo_z'
  ) OR (p_sort_column = 'distance' AND v_coord_search_active)
    OR (p_sort_column = 'line_snr' AND p_line IS NOT NULL)
    OR (p_sort_column IN ('band_mag', 'band_snr') AND p_band IS NOT NULL)
    OR public.measurement_sort_key(p_sort_column, p_line_columns, p_band_columns) IS NOT NULL) THEN
    p_sort_column := 'object_name';
  END IF;
  IF v_coord_search_active AND p_sort_column = 'object_name' AND p_sort_direction = 'asc' THEN
    p_sort_column := 'distance';
    p_sort_direction := 'asc';
  END IF;
  v_sort_is_text := p_sort_column IN ('object_name', 'field');

  -- Emission-line filter: the viewer-visible object set with a measurement of
  -- p_line in the S/N bounds, materialized once per call (see
  -- objects_matching_line_filter for the invariants).
  IF p_line IS NOT NULL THEN
    v_line_object_ids := ARRAY(SELECT public.objects_matching_line_filter(
      p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false),
      p_program_slugs, p_include_unpublished));
  END IF;

  -- Photometry band filter: the objects whose photometry in p_band lies in the
  -- magnitude / S/N window, materialized once per call the same way (see
  -- objects_matching_band_filter for the invariants). Object-level even in the
  -- spectra RPCs — photometry belongs to the sky position, not the spectrum —
  -- so a spectrum matches iff its target's parent object does.
  IF p_band IS NOT NULL THEN
    v_band_object_ids := ARRAY(SELECT public.objects_matching_band_filter(
      p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max,
      p_program_slugs, p_include_unpublished));
  END IF;

  IF p_filter_programs IS NOT NULL AND array_length(p_filter_programs, 1) > 0 THEN
    SELECT ARRAY(SELECT unnest(p_program_slugs) INTERSECT SELECT unnest(p_filter_programs))
    INTO v_filtered_program_slugs;
  ELSE
    v_filtered_program_slugs := p_program_slugs;
  END IF;
  IF v_filtered_program_slugs IS NULL OR array_length(v_filtered_program_slugs, 1) IS NULL THEN
    RETURN QUERY SELECT NULL::TEXT, NULL::TEXT, 0::BIGINT, 0::BIGINT;
    RETURN;
  END IF;

  -- Issue #488: materialize the viewer-visible grating match set ONCE per call
  -- (statements below consume it via hashed = ANY; an IN-subplan would be
  -- rebuilt per statement — twice in the count+page RPC). See
  -- objects_matching_grating_filter().
  IF v_grating_filter_active THEN
    v_grating_object_ids := ARRAY(SELECT public.objects_matching_grating_filter(p_gratings, v_gratings_mode, p_program_slugs, p_include_unpublished));
  END IF;

  -- Issue #491: same once-per-call materialization for the viewer-visible
  -- observation match set. Scoped to the full accessible p_program_slugs (not
  -- the p_filter_programs-narrowed set) to stay consistent with what rows
  -- display — see objects_matching_observation_filter().
  -- COALESCE: array_length('{}',1) is NULL, and a NULL flag would make the
  -- NOT-flag predicate below reject every row instead of treating an empty
  -- selection as no filter (the pre-#491 predicate's explicit behavior).
  v_observation_filter_active := (p_observations IS NOT NULL AND COALESCE(array_length(p_observations, 1), 0) > 0);
  IF v_observation_filter_active THEN
    v_observation_object_ids := ARRAY(SELECT public.objects_matching_observation_filter(p_observations, p_program_slugs, p_include_unpublished));
  END IF;

  RETURN QUERY
  WITH filtered AS (
    -- Narrow projection on purpose: this is what gets sorted.
    SELECT
      o.object_name,
      CASE p_sort_column
        WHEN 'object_name' THEN o.object_name WHEN 'field' THEN o.field ELSE NULL
      END AS sort_text,
      CASE p_sort_column
        WHEN 'ra' THEN o.ra WHEN 'dec' THEN o.dec
        WHEN 'redshift' THEN o.redshift::DOUBLE PRECISION
        WHEN 'redshift_quality' THEN o.redshift_quality::DOUBLE PRECISION
        WHEN 'n_targets' THEN o.n_targets::DOUBLE PRECISION
        WHEN 'n_spectra' THEN o.n_spectra::DOUBLE PRECISION
        WHEN 'max_snr' THEN o.max_snr WHEN 'max_exposure_time' THEN o.max_exposure_time
        WHEN 'photo_z' THEN o.photo_z
        WHEN 'line_snr' THEN lv.snr
        WHEN 'band_mag' THEN bv.mag
        WHEN 'band_snr' THEN bv.snr
        WHEN 'distance' THEN
          2 * DEGREES(ASIN(SQRT(
            POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) +
            COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) *
            POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2)
          )))
        -- 'line_snr:<line>' / 'band_mag:<band>' / 'band_snr:<band>' (phase 3c)
        ELSE CASE
          WHEN p_sort_column LIKE 'line_snr:%' THEN (lc.line_columns -> split_part(p_sort_column, ':', 2) ->> 'snr')::double precision
          WHEN p_sort_column LIKE 'band_mag:%' THEN (bc.band_columns -> split_part(p_sort_column, ':', 2) ->> 'mag')::double precision
          WHEN p_sort_column LIKE 'band_snr:%' THEN (bc.band_columns -> split_part(p_sort_column, ':', 2) ->> 'snr')::double precision
        END
      END AS sort_num
    FROM public.objects o
    -- band values (Mag / Band S/N columns + sort keys): one caller-scoped scan per statement, hash-joined; NULLs when no band filter is active
    LEFT JOIN public.object_band_values(p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max, p_program_slugs, p_include_unpublished) bv ON bv.object_id = o.object_id
    -- line values ('Line S/N' column + line_snr sort key): one caller-scoped scan per statement, hash-joined; NULLs when no line filter is active (#619)
    LEFT JOIN public.object_line_values(p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false), p_program_slugs, p_include_unpublished) lv ON lv.object_id = o.object_id
    LEFT JOIN public.object_line_columns(p_line_columns, COALESCE(p_line_include_stale, false), p_program_slugs, p_include_unpublished) lc ON lc.object_id = o.object_id
    LEFT JOIN public.object_band_columns(p_band_columns, p_program_slugs, p_include_unpublished) bc ON bc.object_id = o.object_id
    WHERE
      o.programs && v_filtered_program_slugs
      AND o.is_active = true
      AND (p_include_unpublished OR o.has_published_spectrum)
      AND (p_fields IS NULL OR array_length(p_fields, 1) IS NULL OR o.field = ANY(p_fields))
      AND (
        NOT v_grating_filter_active
        -- Issue #488: the o.gratings array tests are index-backed pre-filters
        -- only (deploy-time aggregate over ALL member spectra, unpublished and
        -- inaccessible programs included); the viewer-visible decision is the
        -- hashed = ANY over the once-per-call v_grating_object_ids — see
        -- objects_matching_grating_filter() for the invariants.
        OR (v_gratings_mode = 'any' AND o.gratings && p_gratings
            AND o.object_id = ANY(v_grating_object_ids))
        OR (v_gratings_mode = 'all' AND o.gratings @> p_gratings
            AND o.object_id = ANY(v_grating_object_ids))
        OR (v_gratings_mode = 'none' AND (NOT o.gratings && p_gratings
            OR NOT (o.object_id = ANY(v_grating_object_ids))))
      )
      AND (
        NOT v_observation_filter_active
        -- Issue #491: the o.observations && test is an index-backed pre-filter
        -- only (deploy-time aggregate over ALL member targets, unpublished and
        -- inaccessible programs included); the viewer-visible decision is the
        -- hashed = ANY over the once-per-call v_observation_object_ids — see
        -- objects_matching_observation_filter() for the invariants.
        OR (o.observations && p_observations
            AND o.object_id = ANY(v_observation_object_ids))
      )
      AND (p_redshift_quality IS NULL OR array_length(p_redshift_quality, 1) IS NULL OR o.redshift_quality = ANY(p_redshift_quality))
      AND (p_redshift_min IS NULL OR o.redshift >= p_redshift_min)
      AND (p_redshift_max IS NULL OR o.redshift <= p_redshift_max)
      AND (p_max_snr_min IS NULL OR o.max_snr >= p_max_snr_min)
      AND (p_max_snr_max IS NULL OR o.max_snr <= p_max_snr_max)
      AND (p_max_exposure_time_min IS NULL OR o.max_exposure_time >= p_max_exposure_time_min)
      AND (p_max_exposure_time_max IS NULL OR o.max_exposure_time <= p_max_exposure_time_max)
      AND (p_line IS NULL OR o.object_id = ANY(v_line_object_ids))
      AND (p_band IS NULL OR o.object_id = ANY(v_band_object_ids))
      AND (p_object_ids IS NULL OR o.object_id = ANY(p_object_ids))
      AND (p_search IS NULL OR o.object_id IN (SELECT __o.object_id FROM public.objects __o WHERE __o.search_text ILIKE '%' || p_search || '%'))
      AND (p_inspected_only IS NULL
        OR (p_inspected_only = TRUE AND o.redshift_quality > 0)
        OR (p_inspected_only = FALSE AND o.redshift_quality = 0))
      AND (p_needs_review IS NULL
        -- P3: the maintained badge flag (docs/design-needs-review.md), indexed
        OR o.needs_review = p_needs_review)
      AND (
        NOT v_coord_search_active
        OR (
          -- #527: RA box widened by 1/cos(dec); a cone that reaches a pole spans
          -- every RA, so the RA bound is dropped there (the box is only the index
          -- pre-filter; the Haversine cut below decides membership either way).
          (ABS(p_coord_dec) + p_radius_degrees >= 90
           OR o.ra BETWEEN (p_coord_ra - p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6))
                      AND (p_coord_ra + p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6)))
          AND o.dec BETWEEN (p_coord_dec - p_radius_degrees) AND (p_coord_dec + p_radius_degrees)
          AND 2 * DEGREES(ASIN(SQRT(
            POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) +
            COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) *
            POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2)
          ))) <= p_radius_degrees
        )
      )
      AND (
        NOT v_list_filter_active
        OR (v_list_ids_mode = 'any' AND o.object_id IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
        OR (v_list_ids_mode = 'all' AND (
            SELECT COUNT(DISTINCT olm.list_id) FROM object_list_members olm
            WHERE olm.object_id = o.object_id AND olm.list_id = ANY(p_list_ids)
        ) = (SELECT COUNT(DISTINCT __list_id) FROM unnest(p_list_ids) __list_id))
        OR (v_list_ids_mode = 'none' AND o.object_id NOT IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
      )
      AND (p_has_photometry IS NULL OR o.has_photometry = p_has_photometry)
      AND (p_photo_z_min IS NULL OR o.photo_z >= p_photo_z_min)
      AND (p_photo_z_max IS NULL OR o.photo_z <= p_photo_z_max)
      AND (
        NOT v_comment_search_active
        -- Uncorrelated semijoin; see get_filtered_objects_paginated for rationale.
        OR o.object_id IN (
          SELECT c.object_id FROM comments c
          WHERE c.object_id IS NOT NULL
            AND c.is_deleted = false
            AND c.content ILIKE '%' || p_comment_search || '%'
            AND (
              p_comment_search_scope = 'everyone'
              OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
            )
          UNION
          SELECT t.object_id FROM comments c
          JOIN public.targets t ON t.target_id = c.target_id
          WHERE c.target_id IS NOT NULL
            AND c.is_deleted = false
            AND c.content ILIKE '%' || p_comment_search || '%'
            AND (
              p_comment_search_scope = 'everyone'
              OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
            )
        )
      )
  ),
  ranked AS (
    SELECT
      f.object_name,
      LAG(f.object_name) OVER w AS prev_name,
      LEAD(f.object_name) OVER w AS next_name,
      ROW_NUMBER() OVER w AS rn,
      -- Same window as the others (LAG/LEAD/ROW_NUMBER ignore the frame), so
      -- all four run in ONE WindowAgg; a separate COUNT(*) OVER () added a
      -- second pass with its own tuplestore, which spilled at prod's 3.5 MB
      -- work_mem.
      COUNT(*) OVER w AS total
    FROM filtered f
    WINDOW w AS (ORDER BY
      CASE WHEN v_sort_is_text AND p_sort_direction = 'asc' THEN f.sort_text END ASC NULLS LAST,
      CASE WHEN v_sort_is_text AND p_sort_direction = 'desc' THEN f.sort_text END DESC NULLS LAST,
      CASE WHEN NOT v_sort_is_text AND p_sort_direction = 'asc' THEN f.sort_num END ASC NULLS LAST,
      CASE WHEN NOT v_sort_is_text AND p_sort_direction = 'desc' THEN f.sort_num END DESC NULLS LAST,
      f.object_name ASC
      ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING)
  )
  SELECT r.prev_name, r.next_name, r.rn::BIGINT, r.total::BIGINT
  FROM ranked r
  WHERE r.object_name = p_current_object_name;

  IF NOT FOUND THEN
    RETURN QUERY SELECT NULL::TEXT, NULL::TEXT, 0::BIGINT, 0::BIGINT;
  END IF;
END;
$function$;

REVOKE ALL
  ON FUNCTION
    "public"."get_adjacent_objects"(text, text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
    precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    text,
    text,
    boolean,
    double precision,
    double precision,
    text,
    text, uuid, boolean, text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[])
  FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.get_admin_recent_activity (
  p_limit integer DEFAULT 10
)
  RETURNS TABLE (
    id             text,
    type           text,
    subject_kind   text,
    display_id     text,
    user_id        uuid,
    user_full_name text,
    ts             timestamp with time zone,
    content        text,
    field_name     text,
    old_value      integer,
    new_value      integer
  )
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  v_limit integer := LEAST(GREATEST(COALESCE(p_limit, 10), 1), 50);
BEGIN
  IF NOT public.is_admin() THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  RETURN QUERY
  WITH recent AS (
    (SELECT 'audit-' || f.id AS r_id, 'inspection'::text AS r_type,
            CASE WHEN f.object_id IS NOT NULL THEN 'object'
                 WHEN f.spectrum_id IS NOT NULL THEN 'spectrum'
                 WHEN f.target_id IS NOT NULL THEN 'target' END AS r_subject_kind,
            f.object_id AS r_object_id, f.spectrum_id AS r_spectrum_id,
            f.target_id AS r_target_id, f.user_id AS r_user_id,
            (f.changed_at AT TIME ZONE 'utc') AS r_ts,
            NULL::text AS r_content, f.field_name AS r_field_name,
            f.old_value AS r_old_value, f.new_value AS r_new_value
     FROM flag_audit_log f
     ORDER BY f.changed_at DESC
     LIMIT v_limit)
    UNION ALL
    (SELECT 'comment-' || c.id, 'comment'::text,
            CASE WHEN c.object_id IS NOT NULL THEN 'object'
                 WHEN c.target_id IS NOT NULL THEN 'target' END,
            c.object_id, NULL::integer, c.target_id, c.user_id,
            (c.created_at AT TIME ZONE 'utc'),
            left(c.content, 240), NULL::text, NULL::integer, NULL::integer
     FROM comments c
     WHERE NOT c.is_deleted
     ORDER BY c.created_at DESC
     LIMIT v_limit)
  )
  SELECT r.r_id, r.r_type, r.r_subject_kind,
         COALESCE(
           o.object_name,
           t.target_name,
           CASE WHEN s.spectrum_id IS NOT NULL THEN s.target_name || '/' || s.grating END,
           ''
         ) AS display_id,
         r.r_user_id, up.full_name, r.r_ts, r.r_content,
         r.r_field_name, r.r_old_value, r.r_new_value
  FROM recent r
  LEFT JOIN objects o ON o.object_id = r.r_object_id
  LEFT JOIN targets t ON t.target_id = r.r_target_id
  LEFT JOIN spectra s ON s.spectrum_id = r.r_spectrum_id
  LEFT JOIN user_profiles up ON up.user_id = r.r_user_id
  ORDER BY r.r_ts DESC, r.r_id DESC
  LIMIT v_limit;
END;
$function$;

CREATE OR REPLACE FUNCTION public.get_csv_export_objects (
  p_program_slugs         text[],
  p_filter_programs       text[]           DEFAULT NULL::text[],
  p_fields                text[]           DEFAULT NULL::text[],
  p_gratings              text[]           DEFAULT NULL::text[],
  p_gratings_mode         text             DEFAULT 'any'::text,
  p_redshift_quality      integer[]        DEFAULT NULL::integer[],
  p_redshift_min          double precision DEFAULT NULL::double precision,
  p_redshift_max          double precision DEFAULT NULL::double precision,
  p_max_snr_min           double precision DEFAULT NULL::double precision,
  p_max_snr_max           double precision DEFAULT NULL::double precision,
  p_max_exposure_time_min double precision DEFAULT NULL::double precision,
  p_max_exposure_time_max double precision DEFAULT NULL::double precision,
  p_search                text             DEFAULT NULL::text,
  p_inspected_only        boolean          DEFAULT NULL::boolean,
  p_needs_review          boolean          DEFAULT NULL::boolean,
  p_list_ids              integer[]        DEFAULT NULL::integer[],
  p_list_ids_mode         text             DEFAULT 'any'::text,
  p_coord_ra              double precision DEFAULT NULL::double precision,
  p_coord_dec             double precision DEFAULT NULL::double precision,
  p_radius_degrees        double precision DEFAULT NULL::double precision,
  p_has_photometry        boolean          DEFAULT NULL::boolean,
  p_photo_z_min           double precision DEFAULT NULL::double precision,
  p_photo_z_max           double precision DEFAULT NULL::double precision,
  p_comment_search        text             DEFAULT NULL::text,
  p_comment_search_scope  text             DEFAULT NULL::text,
  p_comment_user_id       uuid             DEFAULT NULL::uuid,
  p_include_unpublished   boolean          DEFAULT false,
  p_line                  text             DEFAULT NULL::text,
  p_line_snr_min          double precision DEFAULT NULL::double precision,
  p_line_snr_max          double precision DEFAULT NULL::double precision,
  p_line_include_stale    boolean          DEFAULT false,
  p_band                  text             DEFAULT NULL::text,
  p_band_mag_min          double precision DEFAULT NULL::double precision,
  p_band_mag_max          double precision DEFAULT NULL::double precision,
  p_band_snr_min          double precision DEFAULT NULL::double precision,
  p_band_snr_max          double precision DEFAULT NULL::double precision,
  p_line_columns          jsonb            DEFAULT NULL::jsonb,
  p_band_columns          jsonb            DEFAULT NULL::jsonb,
  p_object_ids            integer[]        DEFAULT NULL::integer[],
  p_after_object_name     text             DEFAULT NULL::text,
  p_page_size             integer          DEFAULT 5000
)
  RETURNS TABLE (
    object_name         text,
    field               text,
    ra                  double precision,
    "dec"               double precision,
    redshift            numeric,
    redshift_quality    integer,
    redshift_inspected  numeric,
    redshift_auto       double precision,
    last_inspected_at   timestamp with time zone,
    last_inspected_by   text,
    last_data_change_at timestamp with time zone,
    needs_review        boolean,
    version             integer,
    n_targets           integer,
    n_spectra           integer,
    programs            text,
    gratings            text,
    max_snr             double precision,
    max_exposure_time   double precision,
    member_target_names text,
    distance            double precision,
    lists               text,
    has_photometry      boolean,
    photo_z             double precision,
    photo_z_err_lo      double precision,
    photo_z_err_hi      double precision,
    photometry          jsonb,
    line_snr            double precision,
    band_mag            double precision,
    band_snr            double precision,
    line_columns        jsonb,
    band_columns        jsonb
  )
  LANGUAGE plpgsql
  STABLE
  SET plan_cache_mode TO 'force_custom_plan'
  SET jit TO 'off'
  SET statement_timeout TO '120s'
  SET extra_float_digits TO '1'
  AS $function$
DECLARE
  v_line_object_ids INTEGER[];
  v_band_object_ids INTEGER[];
  v_filtered_program_slugs TEXT[];
  v_coord_search_active BOOLEAN;
  v_comment_search_active BOOLEAN;
  v_grating_filter_active BOOLEAN;
  v_gratings_mode TEXT;
  v_grating_object_ids INTEGER[];
  v_list_filter_active BOOLEAN;
  v_list_ids_mode TEXT;
  v_page_size INTEGER;
BEGIN
  v_coord_search_active := (p_coord_ra IS NOT NULL AND p_coord_dec IS NOT NULL AND p_radius_degrees IS NOT NULL);
  v_comment_search_active := (
    p_comment_search IS NOT NULL
    AND p_comment_search != ''
    AND p_comment_search_scope IN ('just_me', 'everyone')
  );
  v_grating_filter_active := (p_gratings IS NOT NULL AND array_length(p_gratings, 1) > 0);
  v_gratings_mode := COALESCE(p_gratings_mode, 'any');
  IF v_gratings_mode NOT IN ('any', 'all', 'none') THEN v_gratings_mode := 'any'; END IF;
  v_list_filter_active := (p_list_ids IS NOT NULL AND array_length(p_list_ids, 1) > 0);
  v_list_ids_mode := COALESCE(p_list_ids_mode, 'any');
  IF v_list_ids_mode NOT IN ('any', 'all', 'none') THEN v_list_ids_mode := 'any'; END IF;
  v_page_size := LEAST(GREATEST(COALESCE(p_page_size, 5000), 1), 10000);

  -- Emission-line filter: the viewer-visible object set with a measurement of
  -- p_line in the S/N bounds, materialized once per call (see
  -- objects_matching_line_filter for the invariants).
  IF p_line IS NOT NULL THEN
    v_line_object_ids := ARRAY(SELECT public.objects_matching_line_filter(
      p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false),
      p_program_slugs, p_include_unpublished));
  END IF;

  -- Photometry band filter: the objects whose photometry in p_band lies in the
  -- magnitude / S/N window, materialized once per call the same way (see
  -- objects_matching_band_filter for the invariants). Object-level even in the
  -- spectra RPCs — photometry belongs to the sky position, not the spectrum —
  -- so a spectrum matches iff its target's parent object does.
  IF p_band IS NOT NULL THEN
    v_band_object_ids := ARRAY(SELECT public.objects_matching_band_filter(
      p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max,
      p_program_slugs, p_include_unpublished));
  END IF;

  IF p_filter_programs IS NOT NULL AND array_length(p_filter_programs, 1) > 0 THEN
    SELECT ARRAY(SELECT unnest(p_program_slugs) INTERSECT SELECT unnest(p_filter_programs)) INTO v_filtered_program_slugs;
  ELSE v_filtered_program_slugs := p_program_slugs; END IF;
  IF v_filtered_program_slugs IS NULL OR array_length(v_filtered_program_slugs, 1) IS NULL THEN RETURN; END IF;


  -- Issue #488: materialize the viewer-visible grating match set ONCE per call
  -- (statements below consume it via hashed = ANY; an IN-subplan would be
  -- rebuilt per statement — twice in the count+page RPC). See
  -- objects_matching_grating_filter().
  --
  -- Deliberately scoped to p_program_slugs, NOT v_filtered_program_slugs,
  -- matching get_filtered_objects_paginated's filter scoping so this export
  -- returns exactly the row set the catalog table shows for identical filter
  -- args. Narrowing the filter to v_filtered_program_slugs would make exports
  -- silently drop rows the table displays. The asymmetry a reader may notice
  -- — this RPC's exported aggregate columns (sa.*) ARE narrowed by
  -- p_filter_programs while the table's are not — predates the grating
  -- filter and is a display-scoping question, not a filter one.
  IF v_grating_filter_active THEN
    v_grating_object_ids := ARRAY(SELECT public.objects_matching_grating_filter(p_gratings, v_gratings_mode, p_program_slugs, p_include_unpublished));
  END IF;

  RETURN QUERY
  -- Issue #490: page-first evaluation. The previous shape ran the per-row
  -- laterals (object_scoped_aggregates, photometry) for every row that passed
  -- the cheap filters — before the LIMIT — and the member_targets /
  -- visible_lists CTEs aggregated over the whole catalog, so per-page cost
  -- scaled with catalog size instead of page size. Select the page of ids
  -- first (cheap objects-only filters + keyset + LIMIT), then join the
  -- expensive work against just that page. MATERIALIZED fences the page so
  -- the planner can't push the laterals back under the LIMIT.
  WITH page_objects AS MATERIALIZED (
    SELECT o.object_id, o.object_name, o.field, o.ra, o.dec,
      o.redshift, o.redshift_quality,
      o.redshift_inspected, o.redshift_auto,
      o.last_inspected_at, o.last_inspected_by,
      o.last_data_change_at, o.needs_review, o.version,
      CASE WHEN v_coord_search_active THEN
        2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) + COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) * POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2))))
      ELSE NULL END AS distance,
      o.has_photometry, o.photo_z, o.photo_z_err_lo, o.photo_z_err_hi
    FROM public.objects o
    WHERE o.programs && v_filtered_program_slugs
      AND (p_after_object_name IS NULL OR o.object_name > p_after_object_name)
      AND o.is_active = true
      AND (p_include_unpublished OR o.has_published_spectrum)
      AND (p_fields IS NULL OR array_length(p_fields, 1) IS NULL OR o.field = ANY(p_fields))
      AND (
        NOT v_grating_filter_active
        -- Issue #488: the o.gratings array tests are index-backed pre-filters
        -- only (deploy-time aggregate over ALL member spectra, unpublished and
        -- inaccessible programs included); the viewer-visible decision is the
        -- hashed = ANY over the once-per-call v_grating_object_ids — see
        -- objects_matching_grating_filter() for the invariants.
        OR (v_gratings_mode = 'any' AND o.gratings && p_gratings
            AND o.object_id = ANY(v_grating_object_ids))
        OR (v_gratings_mode = 'all' AND o.gratings @> p_gratings
            AND o.object_id = ANY(v_grating_object_ids))
        OR (v_gratings_mode = 'none' AND (NOT o.gratings && p_gratings
            OR NOT (o.object_id = ANY(v_grating_object_ids))))
      )
      AND (p_redshift_quality IS NULL OR array_length(p_redshift_quality, 1) IS NULL OR o.redshift_quality = ANY(p_redshift_quality))
      AND (p_redshift_min IS NULL OR o.redshift >= p_redshift_min)
      AND (p_redshift_max IS NULL OR o.redshift <= p_redshift_max)
      AND (p_max_snr_min IS NULL OR o.max_snr >= p_max_snr_min)
      AND (p_max_snr_max IS NULL OR o.max_snr <= p_max_snr_max)
      AND (p_max_exposure_time_min IS NULL OR o.max_exposure_time >= p_max_exposure_time_min)
      AND (p_max_exposure_time_max IS NULL OR o.max_exposure_time <= p_max_exposure_time_max)
      AND (p_line IS NULL OR o.object_id = ANY(v_line_object_ids))
      AND (p_band IS NULL OR o.object_id = ANY(v_band_object_ids))
      AND (p_object_ids IS NULL OR o.object_id = ANY(p_object_ids))
      AND (p_search IS NULL OR o.object_id IN (SELECT __o.object_id FROM public.objects __o WHERE __o.search_text ILIKE '%' || p_search || '%'))
      AND (p_inspected_only IS NULL OR (p_inspected_only = TRUE AND o.redshift_quality > 0) OR (p_inspected_only = FALSE AND o.redshift_quality = 0))
      AND (p_needs_review IS NULL
        -- P3: the maintained badge flag (docs/design-needs-review.md), indexed
        OR o.needs_review = p_needs_review)
      AND (NOT v_coord_search_active OR (
        -- #527: RA box widened by 1/cos(dec); a cone that reaches a pole spans
        -- every RA, so the RA bound is dropped there (the box is only the index
        -- pre-filter; the Haversine cut below decides membership either way).
        (ABS(p_coord_dec) + p_radius_degrees >= 90
         OR o.ra BETWEEN (p_coord_ra - p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6))
                    AND (p_coord_ra + p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6)))
        AND o.dec BETWEEN (p_coord_dec - p_radius_degrees) AND (p_coord_dec + p_radius_degrees)
        -- Exact haversine cut lives inside the page selection (it used to be a
        -- post-CTE distance_filtered pass) so the LIMIT counts only surviving
        -- rows and the keyset cursor stays correct.
        AND 2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) + COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) * POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2)))) <= p_radius_degrees
      ))
      AND (
        NOT v_list_filter_active
        OR (v_list_ids_mode = 'any' AND o.object_id IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
        OR (v_list_ids_mode = 'all' AND (
            SELECT COUNT(DISTINCT olm.list_id) FROM object_list_members olm
            WHERE olm.object_id = o.object_id AND olm.list_id = ANY(p_list_ids)
        ) = (SELECT COUNT(DISTINCT __list_id) FROM unnest(p_list_ids) __list_id))
        OR (v_list_ids_mode = 'none' AND o.object_id NOT IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
      )
      AND (p_has_photometry IS NULL OR o.has_photometry = p_has_photometry)
      AND (p_photo_z_min IS NULL OR o.photo_z >= p_photo_z_min)
      AND (p_photo_z_max IS NULL OR o.photo_z <= p_photo_z_max)
      AND (
        NOT v_comment_search_active
        -- Uncorrelated semijoin; see get_filtered_objects_paginated for rationale.
        OR o.object_id IN (
          SELECT c.object_id FROM comments c
          WHERE c.object_id IS NOT NULL
            AND c.is_deleted = false
            AND c.content ILIKE '%' || p_comment_search || '%'
            AND (
              p_comment_search_scope = 'everyone'
              OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
            )
          UNION
          SELECT t.object_id FROM comments c
          JOIN public.targets t ON t.target_id = c.target_id
          WHERE c.target_id IS NOT NULL
            AND c.is_deleted = false
            AND c.content ILIKE '%' || p_comment_search || '%'
            AND (
              p_comment_search_scope = 'everyone'
              OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
            )
        )
      )
    ORDER BY o.object_name ASC
    LIMIT v_page_size
  )
  -- Then each display column of the page row is a per-row lookup on a key
  -- (the #619 plan shape, see object_line_values): member targets on
  -- targets.object_id, lists on object_list_members.object_id, the bands on
  -- the newest cross-match, Line S/N / Mag on lines (object_id, line) and
  -- photometry (object_id, band). Joining whole-catalog sets instead (CTEs,
  -- the object_*_values helpers) let the planner pick nested loops that
  -- rescanned the set once per page row: a band-filtered page took 27 s. A
  -- per-row call of a function that runs its own query (bands_jsonb_of) is
  -- no better: its RLS init plans re-run per call, 1.3 ms a row. Written
  -- inline, every lookup is one query, so RLS evaluates once per statement.
  --
  -- The Line S/N and Mag lookups apply the scope of object_line_values /
  -- object_band_values: the explicit scope (p_program_slugs, published,
  -- stale) here, and the tables' RLS for the caller's access, which
  -- is the predicate those SECURITY DEFINER helpers copy as their gate 2. The
  -- windows are the same HAVING on the same aggregates, so a cell never
  -- shows a value outside the window that admitted the row.
  SELECT po.object_name, po.field, po.ra, po.dec,
    po.redshift, po.redshift_quality,
    po.redshift_inspected, po.redshift_auto,
    po.last_inspected_at, po.last_inspected_by,
    po.last_data_change_at, po.needs_review, po.version,
    -- Aggregates scoped to accessible (+ filtered) programs so mixed-program
    -- objects don't export proprietary member metadata. See
    -- object_scoped_aggregates().
    sa.n_targets, sa.n_spectra,
    array_to_string(sa.programs, ';') AS programs,
    array_to_string(sa.gratings, ';') AS gratings,
    sa.max_snr, sa.max_exposure_time,
    mt.member_target_names, po.distance, vl.lists,
    po.has_photometry, po.photo_z, po.photo_z_err_lo, po.photo_z_err_hi,
    phot.photometry,
    lv.snr AS line_snr,
    bv.mag AS band_mag,
    bv.snr AS band_snr,
    lc.line_columns,
    bc.band_columns
  FROM page_objects po
  LEFT JOIN LATERAL public.object_scoped_aggregates(po.object_id, v_filtered_program_slugs, p_include_unpublished) sa ON true
  LEFT JOIN LATERAL (
    SELECT string_agg(t.target_name, ';' ORDER BY t.target_name) AS member_target_names
    FROM public.targets t
    WHERE t.object_id = po.object_id AND t.program_slug = ANY(v_filtered_program_slugs)
  ) mt ON true
  LEFT JOIN LATERAL (
    SELECT string_agg(ol.slug, ';' ORDER BY ol.slug) AS lists
    FROM object_list_members olm
    JOIN object_lists ol ON ol.id = olm.list_id
    WHERE olm.object_id = po.object_id
      AND (ol.created_by = auth.uid() OR ol.visibility IN ('public_read', 'public_edit')
           OR ol.id IN (SELECT list_id FROM object_list_shares WHERE user_id = auth.uid()))
  ) vl ON true
  -- the newest cross-match's bands, in bands_jsonb_of's shape
  LEFT JOIN LATERAL (
    SELECT jsonb_build_object(
             'flux_unit', 'uJy',
             'bands', COALESCE(jsonb_object_agg(b.band,
                        jsonb_build_object('flux', b.flux, 'flux_err', b.flux_err)
                        || CASE WHEN b.wav IS NULL THEN '{}'::jsonb
                                ELSE jsonb_build_object('wav', b.wav, 'wav_min', b.wav_min, 'wav_max', b.wav_max) END)
                      FILTER (WHERE b.band IS NOT NULL),
                      '{}'::jsonb)) AS photometry
    FROM (SELECT op.match_id FROM public.catalog_matches op
          WHERE op.object_id = po.object_id ORDER BY op.updated_at DESC LIMIT 1) m
    LEFT JOIN public.photometry b ON b.match_id = m.match_id
    GROUP BY m.match_id
  ) phot ON true
  -- 'Line S/N': the best S/N over the object's fits of p_line
  LEFT JOIN LATERAL (
    SELECT max(l.snr) AS snr
    FROM public.lines l
    CROSS JOIN LATERAL (
      SELECT f.program_slug, f.stale_redshift
      FROM public.line_fits f WHERE f.spectrum_id = l.spectrum_id LIMIT 1
    ) f
    CROSS JOIN LATERAL (
      SELECT s.deploy_status FROM public.spectra s WHERE s.spectrum_id = l.spectrum_id LIMIT 1
    ) s
    WHERE p_line IS NOT NULL
      AND l.object_id = po.object_id AND l.line = p_line AND l.snr IS NOT NULL
      AND f.program_slug = ANY(p_program_slugs)
      AND (p_include_unpublished OR s.deploy_status = 'published')
      AND (COALESCE(p_line_include_stale, false) OR NOT f.stale_redshift)
    HAVING (p_line_snr_min IS NULL OR max(l.snr) >= p_line_snr_min)
       AND (p_line_snr_max IS NULL OR max(l.snr) <= p_line_snr_max)
  ) lv ON true
  -- Mag / Band S/N: min magnitude and max S/N over the object's matches in p_band
  LEFT JOIN LATERAL (
    SELECT min(b.mag) AS mag, max(b.snr) AS snr
    FROM public.photometry b
    WHERE p_band IS NOT NULL AND b.object_id = po.object_id AND b.band = p_band
    HAVING (p_band_mag_min IS NULL OR min(b.mag) >= p_band_mag_min)
       AND (p_band_mag_max IS NULL OR min(b.mag) <= p_band_mag_max)
       AND (p_band_snr_min IS NULL OR max(b.snr) >= p_band_snr_min)
       AND (p_band_snr_max IS NULL OR max(b.snr) <= p_band_snr_max)
  ) bv ON true
  -- the several-columns maps (object_line_columns / object_band_columns, per row)
  LEFT JOIN LATERAL (
    SELECT jsonb_object_agg(pl.line, jsonb_build_object('snr', pl.snr, 'flux', pl.flux)) AS line_columns
    FROM (
      SELECT spec.line, max(l.snr) AS snr,
             (array_agg(l.flux ORDER BY l.snr DESC NULLS LAST))[1] AS flux
      FROM jsonb_each(CASE WHEN jsonb_typeof(p_line_columns) = 'object' THEN p_line_columns ELSE '{}'::jsonb END) spec(line, w)
      JOIN public.lines l ON l.object_id = po.object_id AND l.line = spec.line
      CROSS JOIN LATERAL (
        SELECT f.program_slug, f.stale_redshift
        FROM public.line_fits f WHERE f.spectrum_id = l.spectrum_id LIMIT 1
      ) f
      CROSS JOIN LATERAL (
        SELECT s.deploy_status FROM public.spectra s WHERE s.spectrum_id = l.spectrum_id LIMIT 1
      ) s
      WHERE l.snr IS NOT NULL
        AND f.program_slug = ANY(p_program_slugs)
        AND (p_include_unpublished OR s.deploy_status = 'published')
        AND (COALESCE(p_line_include_stale, false) OR NOT f.stale_redshift)
      GROUP BY spec.line, spec.w
      HAVING ((spec.w ->> 'snr_min') IS NULL OR max(l.snr) >= (spec.w ->> 'snr_min')::double precision)
         AND ((spec.w ->> 'snr_max') IS NULL OR max(l.snr) <= (spec.w ->> 'snr_max')::double precision)
    ) pl
  ) lc ON true
  LEFT JOIN LATERAL (
    SELECT jsonb_object_agg(pb.band, jsonb_build_object('mag', pb.mag, 'snr', pb.snr)) AS band_columns
    FROM (
      SELECT spec.band, min(b.mag) AS mag, max(b.snr) AS snr
      FROM jsonb_each(CASE WHEN jsonb_typeof(p_band_columns) = 'object' THEN p_band_columns ELSE '{}'::jsonb END) spec(band, w)
      JOIN public.photometry b ON b.object_id = po.object_id AND b.band = spec.band
      GROUP BY spec.band, spec.w
      HAVING ((spec.w ->> 'mag_min') IS NULL OR min(b.mag) >= (spec.w ->> 'mag_min')::double precision)
         AND ((spec.w ->> 'mag_max') IS NULL OR min(b.mag) <= (spec.w ->> 'mag_max')::double precision)
         AND ((spec.w ->> 'snr_min') IS NULL OR max(b.snr) >= (spec.w ->> 'snr_min')::double precision)
         AND ((spec.w ->> 'snr_max') IS NULL OR max(b.snr) <= (spec.w ->> 'snr_max')::double precision)
    ) pb
  ) bc ON true
  ORDER BY po.object_name ASC;
END;
$function$;

REVOKE ALL
  ON FUNCTION
    "public"."get_csv_export_objects"(text[], text[], text[], text[], text, integer[], double precision, double precision, double precision, double precision, double precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    boolean,
    double precision,
    double precision,
    text,
    text,
    uuid,
    boolean,
    text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], text, integer)
  FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.get_csv_export_spectra (
  p_program_slugs         text[],
  p_filter_programs       text[]           DEFAULT NULL::text[],
  p_fields                text[]           DEFAULT NULL::text[],
  p_gratings              text[]           DEFAULT NULL::text[],
  p_gratings_mode         text             DEFAULT 'any'::text,
  p_observations          text[]           DEFAULT NULL::text[],
  p_redshift_quality      integer[]        DEFAULT NULL::integer[],
  p_redshift_min          double precision DEFAULT NULL::double precision,
  p_redshift_max          double precision DEFAULT NULL::double precision,
  p_max_snr_min           double precision DEFAULT NULL::double precision,
  p_max_snr_max           double precision DEFAULT NULL::double precision,
  p_max_exposure_time_min double precision DEFAULT NULL::double precision,
  p_max_exposure_time_max double precision DEFAULT NULL::double precision,
  p_dq_flags_include_any  integer          DEFAULT NULL::integer,
  p_dq_flags_include_all  integer          DEFAULT NULL::integer,
  p_dq_flags_exclude      integer          DEFAULT NULL::integer,
  p_list_ids              integer[]        DEFAULT NULL::integer[],
  p_list_ids_mode         text             DEFAULT 'any'::text,
  p_search                text             DEFAULT NULL::text,
  p_inspected_only        boolean          DEFAULT NULL::boolean,
  p_needs_review          boolean          DEFAULT NULL::boolean,
  p_has_photometry        boolean          DEFAULT NULL::boolean,
  p_comment_search        text             DEFAULT NULL::text,
  p_comment_search_scope  text             DEFAULT NULL::text,
  p_comment_user_id       uuid             DEFAULT NULL::uuid,
  p_coord_ra              double precision DEFAULT NULL::double precision,
  p_coord_dec             double precision DEFAULT NULL::double precision,
  p_radius_degrees        double precision DEFAULT NULL::double precision,
  p_include_unpublished   boolean          DEFAULT false,
  p_line                  text             DEFAULT NULL::text,
  p_line_snr_min          double precision DEFAULT NULL::double precision,
  p_line_snr_max          double precision DEFAULT NULL::double precision,
  p_line_include_stale    boolean          DEFAULT false,
  p_band                  text             DEFAULT NULL::text,
  p_band_mag_min          double precision DEFAULT NULL::double precision,
  p_band_mag_max          double precision DEFAULT NULL::double precision,
  p_band_snr_min          double precision DEFAULT NULL::double precision,
  p_band_snr_max          double precision DEFAULT NULL::double precision,
  p_line_columns          jsonb            DEFAULT NULL::jsonb,
  p_band_columns          jsonb            DEFAULT NULL::jsonb,
  p_spectrum_ids          integer[]        DEFAULT NULL::integer[],
  p_after_id              integer          DEFAULT NULL::integer,
  p_page_size             integer          DEFAULT 5000
)
  RETURNS TABLE (
    spectrum_id       integer,
    spectrum_name     text,
    target_name       text,
    grating           text,
    field             text,
    observation       text,
    ra                double precision,
    "dec"             double precision,
    redshift          numeric,
    redshift_quality  integer,
    redshift_auto     double precision,
    signal_to_noise   double precision,
    exposure_time     double precision,
    fits_path         text,
    program_slug      text,
    program_name      text,
    last_inspected_at timestamp with time zone,
    last_inspected_by text,
    distance          double precision,
    dq_flags          integer,
    lists             text,
    line_snr          double precision,
    band_mag          double precision,
    band_snr          double precision,
    line_columns      jsonb,
    band_columns      jsonb,
    filter            text
  )
  LANGUAGE plpgsql
  STABLE
  SET plan_cache_mode TO 'force_custom_plan'
  SET jit TO 'off'
  SET statement_timeout TO '120s'
  SET extra_float_digits TO '1'
  AS $function$
DECLARE
  v_line_spectrum_ids INTEGER[];
  v_band_object_ids INTEGER[];
  v_filtered_program_slugs TEXT[];
  v_coord_search_active BOOLEAN;
  v_comment_search_active BOOLEAN;
  v_grating_filter_active BOOLEAN;
  v_list_filter_active BOOLEAN;
  v_list_ids_mode TEXT;
  v_page_size INTEGER;
  v_drive_ids INTEGER[];
BEGIN
  v_coord_search_active := (p_coord_ra IS NOT NULL AND p_coord_dec IS NOT NULL AND p_radius_degrees IS NOT NULL);
  v_comment_search_active := (p_comment_search IS NOT NULL AND p_comment_search != '' AND p_comment_search_scope IN ('just_me', 'everyone'));
  v_grating_filter_active := (p_gratings IS NOT NULL AND array_length(p_gratings, 1) > 0);
  v_list_filter_active := (p_list_ids IS NOT NULL AND array_length(p_list_ids, 1) > 0);
  v_list_ids_mode := COALESCE(p_list_ids_mode, 'any');
  IF v_list_ids_mode NOT IN ('any', 'all', 'none') THEN v_list_ids_mode := 'any'; END IF;
  v_page_size := LEAST(GREATEST(COALESCE(p_page_size, 5000), 1), 10000);
  -- Emission-line filter: the spectra with a measurement of p_line in the S/N
  -- bounds, materialized once per call (see spectra_matching_line_filter).
  IF p_line IS NOT NULL THEN
    v_line_spectrum_ids := ARRAY(SELECT public.spectra_matching_line_filter(
      p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false)));
  END IF;

  -- Photometry band filter: the objects whose photometry in p_band lies in the
  -- magnitude / S/N window, materialized once per call the same way (see
  -- objects_matching_band_filter for the invariants). Object-level even in the
  -- spectra RPCs — photometry belongs to the sky position, not the spectrum —
  -- so a spectrum matches iff its target's parent object does.
  IF p_band IS NOT NULL THEN
    v_band_object_ids := ARRAY(SELECT public.objects_matching_band_filter(
      p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max,
      p_program_slugs, p_include_unpublished));
  END IF;

  -- The ids the page is driven from when the caller already narrowed the
  -- rows to a set (a tree's ids, a line filter's spectra); NULL drives from
  -- every spectrum in id order.
  v_drive_ids := p_spectrum_ids;
  IF p_line IS NOT NULL THEN
    v_drive_ids := CASE WHEN v_drive_ids IS NULL THEN v_line_spectrum_ids
                        ELSE ARRAY(SELECT unnest(v_drive_ids) INTERSECT SELECT unnest(v_line_spectrum_ids)) END;
  END IF;

  IF p_filter_programs IS NOT NULL AND array_length(p_filter_programs, 1) > 0 THEN
    SELECT ARRAY(SELECT unnest(p_program_slugs) INTERSECT SELECT unnest(p_filter_programs)) INTO v_filtered_program_slugs;
  ELSE v_filtered_program_slugs := p_program_slugs; END IF;
  IF v_filtered_program_slugs IS NULL OR array_length(v_filtered_program_slugs, 1) IS NULL THEN RETURN; END IF;

  RETURN QUERY
  -- Page first, pinned (#619 plan shape, see object_line_values): drive from
  -- spectra in id order (or from v_drive_ids) and reach the target and object
  -- through LIMIT 1 lookups on their unique keys. Joining targets /
  -- objects as sets let the planner, misled by the UNION ALL views'
  -- missing statistics, rescan a materialized targets set once per spectrum:
  -- 104 s for PRISM z >= 6, 20 s a page for a line filter. The UNION ALL
  -- below runs one branch; the other is a one-time false filter.
  WITH page AS MATERIALIZED (
    SELECT s.spectrum_id, s.spectrum_name, s.grating, s.filter, s.redshift_auto,
      s.signal_to_noise, s.exposure_time, s.fits_path,
      COALESCE(s.dq_flags, 0) AS dq_flags,
      t.target_name, t.object_id, t.field, t.observation, t.ra, t.dec, t.program_slug,
      o.redshift, o.redshift_quality, o.last_inspected_at, o.last_inspected_by,
      CASE WHEN v_coord_search_active THEN
        2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(t.dec - p_coord_dec) / 2), 2) + COS(RADIANS(p_coord_dec)) * COS(RADIANS(t.dec)) * POWER(SIN(RADIANS(t.ra - p_coord_ra) / 2), 2))))
      ELSE NULL END AS distance
    FROM (
      SELECT s.spectrum_id, s.spectrum_name, s.target_name, s.grating, s.filter, s.redshift_auto,
             s.signal_to_noise, s.exposure_time, s.fits_path, s.dq_flags, s.deploy_status
      FROM public.spectra s
      WHERE v_drive_ids IS NULL AND (p_after_id IS NULL OR s.spectrum_id > p_after_id)
      UNION ALL
      SELECT s.spectrum_id, s.spectrum_name, s.target_name, s.grating, s.filter, s.redshift_auto,
             s.signal_to_noise, s.exposure_time, s.fits_path, s.dq_flags, s.deploy_status
      FROM unnest(v_drive_ids) AS m(id)
      CROSS JOIN LATERAL (
        SELECT s.* FROM public.spectra s WHERE s.spectrum_id = m.id LIMIT 1
      ) s
      WHERE v_drive_ids IS NOT NULL AND (p_after_id IS NULL OR m.id > p_after_id)
    ) s
    CROSS JOIN LATERAL (
      SELECT t.target_id, t.target_name, t.object_id, t.field, t.observation, t.ra, t.dec, t.program_slug
      FROM public.targets t WHERE t.target_name = s.target_name LIMIT 1
    ) t
    LEFT JOIN LATERAL (
      SELECT o.object_id, o.is_active, o.redshift, o.redshift_quality, o.last_inspected_at,
             o.last_inspected_by, o.needs_review, o.has_photometry
      FROM public.objects o WHERE o.object_id = t.object_id LIMIT 1
    ) o ON true
    WHERE t.program_slug = ANY(v_filtered_program_slugs)
      AND (o.object_id IS NULL OR o.is_active = true)
      AND (NOT v_grating_filter_active OR s.grating = ANY(p_gratings))
      -- B1: hide unpublished spectra (fail-closed; admin opt-in only).
      AND (p_include_unpublished OR s.deploy_status = 'published')
      AND (p_fields IS NULL OR array_length(p_fields, 1) IS NULL OR t.field = ANY(p_fields))
      AND (p_observations IS NULL OR array_length(p_observations, 1) IS NULL OR t.observation = ANY(p_observations))
      AND (p_redshift_quality IS NULL OR array_length(p_redshift_quality, 1) IS NULL OR o.redshift_quality = ANY(p_redshift_quality))
      AND (p_redshift_min IS NULL OR o.redshift >= p_redshift_min) AND (p_redshift_max IS NULL OR o.redshift <= p_redshift_max)
      AND (p_max_snr_min IS NULL OR s.signal_to_noise >= p_max_snr_min) AND (p_max_snr_max IS NULL OR s.signal_to_noise <= p_max_snr_max)
      AND (p_max_exposure_time_min IS NULL OR s.exposure_time >= p_max_exposure_time_min) AND (p_max_exposure_time_max IS NULL OR s.exposure_time <= p_max_exposure_time_max)
      AND (p_line IS NULL OR s.spectrum_id = ANY(v_line_spectrum_ids))
      AND (p_band IS NULL OR t.object_id = ANY(v_band_object_ids))
      AND (p_dq_flags_include_any IS NULL OR (COALESCE(s.dq_flags, 0) & p_dq_flags_include_any) != 0)
      AND (p_dq_flags_include_all IS NULL OR (COALESCE(s.dq_flags, 0) & p_dq_flags_include_all) = p_dq_flags_include_all)
      AND (p_dq_flags_exclude IS NULL OR (COALESCE(s.dq_flags, 0) & p_dq_flags_exclude) = 0)
      AND (
        NOT v_list_filter_active
        OR (v_list_ids_mode = 'any' AND t.object_id IN (
            SELECT olm.object_id FROM object_list_members olm WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
        OR (v_list_ids_mode = 'all' AND (
            SELECT COUNT(DISTINCT olm.list_id) FROM object_list_members olm
            WHERE olm.object_id = t.object_id AND olm.list_id = ANY(p_list_ids)
        ) = (SELECT COUNT(DISTINCT __list_id) FROM unnest(p_list_ids) __list_id))
        OR (v_list_ids_mode = 'none' AND (t.object_id IS NULL OR t.object_id NOT IN (
            SELECT olm.object_id FROM object_list_members olm WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        )))
      )
      AND (p_search IS NULL OR s.spectrum_id IN (SELECT __s.spectrum_id FROM public.spectra __s WHERE __s.search_text ILIKE '%' || p_search || '%'))
      AND (p_inspected_only IS NULL OR (p_inspected_only = TRUE AND o.redshift_quality > 0) OR (p_inspected_only = FALSE AND COALESCE(o.redshift_quality, 0) = 0))
      AND (p_needs_review IS NULL
        -- P3: the maintained badge flag (docs/design-needs-review.md), indexed
        OR o.needs_review = p_needs_review)
      AND (p_has_photometry IS NULL OR o.has_photometry = p_has_photometry)
      AND (NOT v_comment_search_active OR t.target_id IN (
        SELECT c.target_id FROM comments c WHERE c.target_id IS NOT NULL AND c.is_deleted = false
          AND c.content ILIKE '%' || p_comment_search || '%'
          AND (p_comment_search_scope = 'everyone' OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id))))
      AND (NOT v_coord_search_active OR (
        -- #527: RA box widened by 1/cos(dec); a cone that reaches a pole spans
        -- every RA, so the RA bound is dropped there (the box is only the index
        -- pre-filter; the Haversine cut below decides membership either way).
        (ABS(p_coord_dec) + p_radius_degrees >= 90
         OR t.ra BETWEEN (p_coord_ra - p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6))
                    AND (p_coord_ra + p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6)))
        AND t.dec BETWEEN (p_coord_dec - p_radius_degrees) AND (p_coord_dec + p_radius_degrees)
        AND 2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(t.dec - p_coord_dec) / 2), 2) + COS(RADIANS(p_coord_dec)) * COS(RADIANS(t.dec)) * POWER(SIN(RADIANS(t.ra - p_coord_ra) / 2), 2)))) <= p_radius_degrees))
    ORDER BY s.spectrum_id ASC
    LIMIT v_page_size
  )
  -- then the display columns, per page row (see get_csv_export_objects)
  SELECT p.spectrum_id, p.spectrum_name, p.target_name, p.grating, p.field, p.observation,
    p.ra, p.dec, p.redshift, p.redshift_quality, p.redshift_auto,
    p.signal_to_noise, p.exposure_time, p.fits_path, p.program_slug,
    pr.program_name, p.last_inspected_at, p.last_inspected_by,
    p.distance, p.dq_flags, vl.lists,
    CASE WHEN p_line IS NOT NULL THEN
      (SELECT __l.snr FROM public.lines __l WHERE __l.spectrum_id = p.spectrum_id AND __l.line = p_line)
    END AS line_snr,
    bv.mag AS band_mag, bv.snr AS band_snr,
    CASE WHEN jsonb_typeof(p_line_columns) = 'object' THEN
      (SELECT jsonb_object_agg(__l.line, jsonb_build_object('snr', __l.snr, 'flux', __l.flux))
       FROM jsonb_each(p_line_columns) __spec(line, w)
       JOIN public.lines __l ON __l.spectrum_id = p.spectrum_id AND __l.line = __spec.line
       -- the stale gate the object-level columns apply (the fit's stored flag)
       JOIN public.line_fits __f ON __f.spectrum_id = p.spectrum_id
       WHERE (COALESCE(p_line_include_stale, false) OR NOT __f.stale_redshift)
         AND ((__spec.w ->> 'snr_min') IS NULL OR __l.snr >= (__spec.w ->> 'snr_min')::double precision)
         AND ((__spec.w ->> 'snr_max') IS NULL OR __l.snr <= (__spec.w ->> 'snr_max')::double precision))
    END AS line_columns,
    bc.band_columns,
    p.filter
  FROM page p
  LEFT JOIN programs pr ON pr.program_slug = p.program_slug
  LEFT JOIN LATERAL (
    SELECT string_agg(ol.slug, ';' ORDER BY ol.slug) AS lists
    FROM object_list_members olm
    JOIN object_lists ol ON ol.id = olm.list_id
    WHERE olm.object_id = p.object_id
      AND (ol.created_by = auth.uid() OR ol.visibility IN ('public_read', 'public_edit')
           OR ol.id IN (SELECT list_id FROM object_list_shares WHERE user_id = auth.uid()))
  ) vl ON true
  -- band values are object-level: photometry belongs to the sky position.
  -- The page row's object passed the caller's scope; the windows are
  -- object_band_values' HAVING on the same aggregates.
  LEFT JOIN LATERAL (
    SELECT min(b.mag) AS mag, max(b.snr) AS snr
    FROM public.photometry b
    WHERE p_band IS NOT NULL AND b.object_id = p.object_id AND b.band = p_band
    HAVING (p_band_mag_min IS NULL OR min(b.mag) >= p_band_mag_min)
       AND (p_band_mag_max IS NULL OR min(b.mag) <= p_band_mag_max)
       AND (p_band_snr_min IS NULL OR max(b.snr) >= p_band_snr_min)
       AND (p_band_snr_max IS NULL OR max(b.snr) <= p_band_snr_max)
  ) bv ON true
  LEFT JOIN LATERAL (
    SELECT jsonb_object_agg(pb.band, jsonb_build_object('mag', pb.mag, 'snr', pb.snr)) AS band_columns
    FROM (
      SELECT spec.band, min(b.mag) AS mag, max(b.snr) AS snr
      FROM jsonb_each(CASE WHEN jsonb_typeof(p_band_columns) = 'object' THEN p_band_columns ELSE '{}'::jsonb END) spec(band, w)
      JOIN public.photometry b ON b.object_id = p.object_id AND b.band = spec.band
      GROUP BY spec.band, spec.w
      HAVING ((spec.w ->> 'mag_min') IS NULL OR min(b.mag) >= (spec.w ->> 'mag_min')::double precision)
         AND ((spec.w ->> 'mag_max') IS NULL OR min(b.mag) <= (spec.w ->> 'mag_max')::double precision)
         AND ((spec.w ->> 'snr_min') IS NULL OR max(b.snr) >= (spec.w ->> 'snr_min')::double precision)
         AND ((spec.w ->> 'snr_max') IS NULL OR max(b.snr) <= (spec.w ->> 'snr_max')::double precision)
    ) pb
  ) bc ON true
  ORDER BY p.spectrum_id ASC;
END;
$function$;

REVOKE ALL
  ON FUNCTION
    "public"."get_csv_export_spectra"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
    precision,
    double precision,
    integer,
    integer,
    integer,
    integer[],
    text,
    text,
    boolean,
    boolean,
    boolean,
    text,
    text,
    uuid,
    double precision,
    double precision,
    double precision,
    boolean,
    text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], integer, integer)
  FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.get_field_object_markers (
  p_field               text,
  p_include_unpublished boolean DEFAULT false,
  p_cursor              text    DEFAULT NULL::text,
  p_page_size           integer DEFAULT 5000
)
  RETURNS TABLE (
    object_name         text,
    ra                  double precision,
    "dec"               double precision,
    redshift            double precision,
    redshift_quality    integer,
    field               text,
    n_targets           integer,
    n_spectra           integer,
    programs            text[],
    member_target_names text[]
  )
  LANGUAGE sql
  STABLE
  AS $function$
  -- programs, n_targets, n_spectra and member_target_names are scoped to the
  -- caller's accessible programs so mixed-program objects don't leak proprietary
  -- member metadata on the map. redshift / redshift_quality stay visible (object
  -- science, per the access policy). Object row visibility is enforced by RLS
  -- (programs && accessible); this function is SECURITY INVOKER and additionally
  -- gates the member aggregates by an explicit accessible_program_slugs()
  -- filter. The logic mirrors object_scoped_aggregates(), per page row.
  WITH acc AS (
    SELECT public.accessible_program_slugs() AS slugs
  ),
  page AS (
    SELECT o.object_id, o.object_name, o.ra, o.dec, o.redshift, o.redshift_quality, o.field
    FROM public.objects o
    CROSS JOIN acc
    WHERE o.field = p_field
      AND o.is_active
      AND (p_cursor IS NULL OR o.object_name > p_cursor)
      -- Same membership rule as the old inner JOIN: an object appears only if
      -- it has >= 1 visible member (accessible program; B1: contributing a
      -- published spectrum unless the admin opts in). Applied BEFORE the
      -- LIMIT so a page is never short for a reason other than exhaustion.
      AND EXISTS (
        SELECT 1 FROM public.targets t
        WHERE t.object_id = o.object_id
          AND t.program_slug = ANY(acc.slugs)
          AND (p_include_unpublished OR t.has_published_spectrum)
      )
    ORDER BY o.object_name
    LIMIT GREATEST(1, LEAST(COALESCE(p_page_size, 5000), 50000))
  )
  -- Per-row LATERAL aggregation rather than set-based CTEs joined back to the
  -- page (perf, #515 follow-up to T1-6). The RLS predicate `programs &&
  -- accessible_program_slugs()` reaches the planner as an InitPlan, so it is
  -- estimated at the default ~1 % selectivity while it really matches nearly
  -- every row; the page CTE was estimated at 9 rows (actual 5000) and the
  -- planner joined the aggregates with nested loops over materialized
  -- subqueries, discarding 12.5 M rows per join — 5.9 s per page under RLS,
  -- over the 8 s statement timeout on later pages. A LATERAL aggregate per
  -- page row is the plan an accurate estimate would produce anyway (one index
  -- probe per object) and does not depend on the estimate: 0.24 s for the
  -- same page. Same filters, same output; only the join shape changed.
  SELECT
    p.object_name,
    p.ra,
    p.dec,
    p.redshift::double precision,
    p.redshift_quality,
    p.field,
    COALESCE(mt.n_targets, 0)                       AS n_targets,
    COALESCE(sp.n_spectra, 0)                       AS n_spectra,
    COALESCE(mt.programs, ARRAY[]::TEXT[])          AS programs,
    COALESCE(mt.member_target_names, ARRAY[]::TEXT[]) AS member_target_names
  FROM page p
  CROSS JOIN acc
  LEFT JOIN LATERAL (
    SELECT array_agg(t.target_name ORDER BY t.target_name)            AS member_target_names,
           array_agg(DISTINCT t.program_slug ORDER BY t.program_slug) AS programs,
           COUNT(*)::int                                              AS n_targets
    FROM public.targets t
    WHERE t.object_id = p.object_id
      AND t.program_slug = ANY(acc.slugs)
      AND (p_include_unpublished OR t.has_published_spectrum)
  ) mt ON true
  LEFT JOIN LATERAL (
    SELECT COUNT(*)::int AS n_spectra
    FROM public.spectra s
    JOIN public.targets t ON t.target_name = s.target_name
    WHERE t.object_id = p.object_id
      AND t.program_slug = ANY(acc.slugs)
      AND (p_include_unpublished OR s.deploy_status = 'published')
  ) sp ON true
  ORDER BY p.object_name;
$function$;

REVOKE ALL ON FUNCTION "public"."get_field_object_markers"(text, boolean, text, integer) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.get_field_shutters (
  p_field     text,
  p_cursor    integer          DEFAULT NULL::integer,
  p_page_size integer          DEFAULT 5000,
  p_ra_min    double precision DEFAULT NULL::double precision,
  p_ra_max    double precision DEFAULT NULL::double precision,
  p_dec_min   double precision DEFAULT NULL::double precision,
  p_dec_max   double precision DEFAULT NULL::double precision
)
  RETURNS TABLE (
    shutter_id             integer,
    target_name            text,
    source_id              integer,
    ra                     double precision,
    "dec"                  double precision,
    position_angle         double precision,
    shutter_idx            smallint,
    dither_id              smallint,
    shutter_state          text,
    observation            text,
    aperture_name          text,
    aperture_width_arcsec  double precision,
    aperture_height_arcsec double precision
  )
  LANGUAGE sql
  STABLE
  AS $function$
  SELECT s.shutter_id, s.target_name, s.source_id, s.ra, s.dec,
         s.position_angle, s.shutter_idx, s.dither_id, s.shutter_state, s.observation,
         s.aperture_name, s.aperture_width_arcsec, s.aperture_height_arcsec
  FROM public.shutters s
  WHERE s.field = p_field
    AND (p_cursor IS NULL OR s.shutter_id > p_cursor)
    AND (p_ra_min IS NULL OR p_ra_max IS NULL OR s.ra BETWEEN p_ra_min AND p_ra_max)
    AND (p_dec_min IS NULL OR p_dec_max IS NULL OR s.dec BETWEEN p_dec_min AND p_dec_max)
  ORDER BY s.shutter_id
  LIMIT GREATEST(1, LEAST(COALESCE(p_page_size, 5000), 50000));
$function$;

REVOKE ALL ON FUNCTION "public"."get_field_shutters"(text, integer, integer, double precision, double precision, double precision, double precision) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.get_filtered_object_ids (
  p_program_slugs         text[],
  p_filter_programs       text[]           DEFAULT NULL::text[],
  p_fields                text[]           DEFAULT NULL::text[],
  p_gratings              text[]           DEFAULT NULL::text[],
  p_gratings_mode         text             DEFAULT 'any'::text,
  p_observations          text[]           DEFAULT NULL::text[],
  p_redshift_quality      integer[]        DEFAULT NULL::integer[],
  p_redshift_min          double precision DEFAULT NULL::double precision,
  p_redshift_max          double precision DEFAULT NULL::double precision,
  p_max_snr_min           double precision DEFAULT NULL::double precision,
  p_max_snr_max           double precision DEFAULT NULL::double precision,
  p_max_exposure_time_min double precision DEFAULT NULL::double precision,
  p_max_exposure_time_max double precision DEFAULT NULL::double precision,
  p_search                text             DEFAULT NULL::text,
  p_inspected_only        boolean          DEFAULT NULL::boolean,
  p_needs_review          boolean          DEFAULT NULL::boolean,
  p_list_ids              integer[]        DEFAULT NULL::integer[],
  p_list_ids_mode         text             DEFAULT 'any'::text,
  p_coord_ra              double precision DEFAULT NULL::double precision,
  p_coord_dec             double precision DEFAULT NULL::double precision,
  p_radius_degrees        double precision DEFAULT NULL::double precision,
  p_has_photometry        boolean          DEFAULT NULL::boolean,
  p_photo_z_min           double precision DEFAULT NULL::double precision,
  p_photo_z_max           double precision DEFAULT NULL::double precision,
  p_comment_search        text             DEFAULT NULL::text,
  p_comment_search_scope  text             DEFAULT NULL::text,
  p_comment_user_id       uuid             DEFAULT NULL::uuid,
  p_sort_column           text             DEFAULT 'object_name'::text,
  p_sort_direction        text             DEFAULT 'asc'::text,
  p_include_unpublished   boolean          DEFAULT false,
  p_line                  text             DEFAULT NULL::text,
  p_line_snr_min          double precision DEFAULT NULL::double precision,
  p_line_snr_max          double precision DEFAULT NULL::double precision,
  p_line_include_stale    boolean          DEFAULT false,
  p_band                  text             DEFAULT NULL::text,
  p_band_mag_min          double precision DEFAULT NULL::double precision,
  p_band_mag_max          double precision DEFAULT NULL::double precision,
  p_band_snr_min          double precision DEFAULT NULL::double precision,
  p_band_snr_max          double precision DEFAULT NULL::double precision,
  p_line_columns          jsonb            DEFAULT NULL::jsonb,
  p_band_columns          jsonb            DEFAULT NULL::jsonb,
  p_object_ids            integer[]        DEFAULT NULL::integer[]
)
  RETURNS TABLE (
    object_name text
  )
  LANGUAGE plpgsql
  STABLE
  SET plan_cache_mode TO 'force_custom_plan'
  AS $function$
DECLARE
  v_line_object_ids INTEGER[];
  v_band_object_ids INTEGER[];
  v_filtered_program_slugs TEXT[];
  v_coord_search_active BOOLEAN;
  v_comment_search_active BOOLEAN;
  v_grating_filter_active BOOLEAN;
  v_gratings_mode TEXT;
  v_grating_object_ids INTEGER[];
  v_observation_filter_active BOOLEAN;
  v_observation_object_ids INTEGER[];
  v_list_filter_active BOOLEAN;
  v_list_ids_mode TEXT;
BEGIN
  v_coord_search_active := (p_coord_ra IS NOT NULL AND p_coord_dec IS NOT NULL AND p_radius_degrees IS NOT NULL);
  v_comment_search_active := (
    p_comment_search IS NOT NULL
    AND p_comment_search != ''
    AND p_comment_search_scope IN ('just_me', 'everyone')
  );
  v_grating_filter_active := (p_gratings IS NOT NULL AND array_length(p_gratings, 1) > 0);
  v_gratings_mode := COALESCE(p_gratings_mode, 'any');
  IF v_gratings_mode NOT IN ('any', 'all', 'none') THEN
    v_gratings_mode := 'any';
  END IF;
  v_list_filter_active := (p_list_ids IS NOT NULL AND array_length(p_list_ids, 1) > 0);
  v_list_ids_mode := COALESCE(p_list_ids_mode, 'any');
  IF v_list_ids_mode NOT IN ('any', 'all', 'none') THEN
    v_list_ids_mode := 'any';
  END IF;

  IF p_sort_direction NOT IN ('asc', 'desc') THEN
    p_sort_direction := 'asc';
  END IF;

  IF NOT (p_sort_column IN (
    'object_name', 'field', 'ra', 'dec', 'redshift', 'redshift_quality',
    'n_targets', 'n_spectra', 'max_snr', 'max_exposure_time', 'photo_z'
  ) OR (p_sort_column = 'distance' AND v_coord_search_active)
    OR (p_sort_column = 'line_snr' AND p_line IS NOT NULL)
    OR (p_sort_column IN ('band_mag', 'band_snr') AND p_band IS NOT NULL)
    OR public.measurement_sort_key(p_sort_column, p_line_columns, p_band_columns) IS NOT NULL) THEN
    p_sort_column := 'object_name';
  END IF;

  -- Intersect user-accessible programs with filter selection
  -- Emission-line filter: the viewer-visible object set with a measurement of
  -- p_line in the S/N bounds, materialized once per call (see
  -- objects_matching_line_filter for the invariants).
  IF p_line IS NOT NULL THEN
    v_line_object_ids := ARRAY(SELECT public.objects_matching_line_filter(
      p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false),
      p_program_slugs, p_include_unpublished));
  END IF;

  -- Photometry band filter: the objects whose photometry in p_band lies in the
  -- magnitude / S/N window, materialized once per call the same way (see
  -- objects_matching_band_filter for the invariants). Object-level even in the
  -- spectra RPCs — photometry belongs to the sky position, not the spectrum —
  -- so a spectrum matches iff its target's parent object does.
  IF p_band IS NOT NULL THEN
    v_band_object_ids := ARRAY(SELECT public.objects_matching_band_filter(
      p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max,
      p_program_slugs, p_include_unpublished));
  END IF;

  IF p_filter_programs IS NOT NULL AND array_length(p_filter_programs, 1) > 0 THEN
    SELECT ARRAY(
      SELECT unnest(p_program_slugs)
      INTERSECT
      SELECT unnest(p_filter_programs)
    ) INTO v_filtered_program_slugs;
  ELSE
    v_filtered_program_slugs := p_program_slugs;
  END IF;

  IF v_filtered_program_slugs IS NULL OR array_length(v_filtered_program_slugs, 1) IS NULL THEN
    RETURN;
  END IF;

  -- Issue #488: materialize the viewer-visible grating match set ONCE per call
  -- (statements below consume it via hashed = ANY; an IN-subplan would be
  -- rebuilt per statement — twice in the count+page RPC). See
  -- objects_matching_grating_filter().
  IF v_grating_filter_active THEN
    v_grating_object_ids := ARRAY(SELECT public.objects_matching_grating_filter(p_gratings, v_gratings_mode, p_program_slugs, p_include_unpublished));
  END IF;

  -- Issue #491: same once-per-call materialization for the viewer-visible
  -- observation match set. Scoped to the full accessible p_program_slugs (not
  -- the p_filter_programs-narrowed set) to stay consistent with what rows
  -- display — see objects_matching_observation_filter().
  -- COALESCE: array_length('{}',1) is NULL, and a NULL flag would make the
  -- NOT-flag predicate below reject every row instead of treating an empty
  -- selection as no filter (the pre-#491 predicate's explicit behavior).
  v_observation_filter_active := (p_observations IS NOT NULL AND COALESCE(array_length(p_observations, 1), 0) > 0);
  IF v_observation_filter_active THEN
    v_observation_object_ids := ARRAY(SELECT public.objects_matching_observation_filter(p_observations, p_program_slugs, p_include_unpublished));
  END IF;

  RETURN QUERY
  SELECT o.object_name
  FROM public.objects o
  -- band values (Mag / Band S/N columns + sort keys): one caller-scoped scan per statement, hash-joined; NULLs when no band filter is active
  LEFT JOIN public.object_band_values(p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max, p_program_slugs, p_include_unpublished) bv ON bv.object_id = o.object_id
  -- line values ('Line S/N' column + line_snr sort key): one caller-scoped scan per statement, hash-joined; NULLs when no line filter is active (#619)
  LEFT JOIN public.object_line_values(p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false), p_program_slugs, p_include_unpublished) lv ON lv.object_id = o.object_id
  LEFT JOIN public.object_line_columns(p_line_columns, COALESCE(p_line_include_stale, false), p_program_slugs, p_include_unpublished) lc ON lc.object_id = o.object_id
  LEFT JOIN public.object_band_columns(p_band_columns, p_program_slugs, p_include_unpublished) bc ON bc.object_id = o.object_id
  WHERE
    o.programs && v_filtered_program_slugs
    AND o.is_active = true
    AND (p_include_unpublished OR o.has_published_spectrum)
    AND (p_fields IS NULL OR array_length(p_fields, 1) IS NULL OR o.field = ANY(p_fields))
    AND (
      NOT v_grating_filter_active
      -- Issue #488: the o.gratings array tests are index-backed pre-filters
      -- only (deploy-time aggregate over ALL member spectra, unpublished and
      -- inaccessible programs included); the viewer-visible decision is the
      -- hashed = ANY over the once-per-call v_grating_object_ids — see
      -- objects_matching_grating_filter() for the invariants.
      OR (v_gratings_mode = 'any' AND o.gratings && p_gratings
          AND o.object_id = ANY(v_grating_object_ids))
      OR (v_gratings_mode = 'all' AND o.gratings @> p_gratings
          AND o.object_id = ANY(v_grating_object_ids))
      OR (v_gratings_mode = 'none' AND (NOT o.gratings && p_gratings
          OR NOT (o.object_id = ANY(v_grating_object_ids))))
    )
    AND (
      NOT v_observation_filter_active
      -- Issue #491: the o.observations && test is an index-backed pre-filter
      -- only (deploy-time aggregate over ALL member targets, unpublished and
      -- inaccessible programs included); the viewer-visible decision is the
      -- hashed = ANY over the once-per-call v_observation_object_ids — see
      -- objects_matching_observation_filter() for the invariants.
      OR (o.observations && p_observations
          AND o.object_id = ANY(v_observation_object_ids))
    )
    AND (p_redshift_quality IS NULL OR array_length(p_redshift_quality, 1) IS NULL OR o.redshift_quality = ANY(p_redshift_quality))
    AND (p_redshift_min IS NULL OR o.redshift >= p_redshift_min)
    AND (p_redshift_max IS NULL OR o.redshift <= p_redshift_max)
    AND (p_max_snr_min IS NULL OR o.max_snr >= p_max_snr_min)
    AND (p_max_snr_max IS NULL OR o.max_snr <= p_max_snr_max)
    AND (p_max_exposure_time_min IS NULL OR o.max_exposure_time >= p_max_exposure_time_min)
    AND (p_max_exposure_time_max IS NULL OR o.max_exposure_time <= p_max_exposure_time_max)
    AND (p_line IS NULL OR o.object_id = ANY(v_line_object_ids))
    AND (p_band IS NULL OR o.object_id = ANY(v_band_object_ids))
    AND (p_object_ids IS NULL OR o.object_id = ANY(p_object_ids))
    AND (p_search IS NULL OR o.object_id IN (SELECT __o.object_id FROM public.objects __o WHERE __o.search_text ILIKE '%' || p_search || '%'))
    AND (
      p_inspected_only IS NULL
      OR (p_inspected_only = TRUE AND o.redshift_quality > 0)
      OR (p_inspected_only = FALSE AND o.redshift_quality = 0)
    )
    AND (
      p_needs_review IS NULL
        -- P3: the maintained badge flag (docs/design-needs-review.md), indexed
        OR o.needs_review = p_needs_review
    )
    AND (
      NOT v_coord_search_active
      OR (
        -- #527: RA box widened by 1/cos(dec); a cone that reaches a pole spans
        -- every RA, so the RA bound is dropped there (the box is only the index
        -- pre-filter; the Haversine cut below decides membership either way).
        (ABS(p_coord_dec) + p_radius_degrees >= 90
         OR o.ra BETWEEN (p_coord_ra - p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6))
                    AND (p_coord_ra + p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6)))
        AND o.dec BETWEEN (p_coord_dec - p_radius_degrees) AND (p_coord_dec + p_radius_degrees)
        AND 2 * DEGREES(ASIN(SQRT(
          POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) +
          COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) *
          POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2)
        ))) <= p_radius_degrees
      )
    )
    AND (
      NOT v_list_filter_active
      OR (v_list_ids_mode = 'any' AND o.object_id IN (
          SELECT olm.object_id FROM object_list_members olm
          WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
      ))
      OR (v_list_ids_mode = 'all' AND (
          SELECT COUNT(DISTINCT olm.list_id) FROM object_list_members olm
          WHERE olm.object_id = o.object_id AND olm.list_id = ANY(p_list_ids)
      ) = (SELECT COUNT(DISTINCT __list_id) FROM unnest(p_list_ids) __list_id))
      OR (v_list_ids_mode = 'none' AND o.object_id NOT IN (
          SELECT olm.object_id FROM object_list_members olm
          WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
      ))
    )
    AND (
      NOT v_comment_search_active
      -- Uncorrelated semijoin; see get_filtered_objects_paginated for rationale.
      OR o.object_id IN (
        SELECT c.object_id FROM comments c
        WHERE c.object_id IS NOT NULL
          AND c.is_deleted = false
          AND c.content ILIKE '%' || p_comment_search || '%'
          AND (
            p_comment_search_scope = 'everyone'
            OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
          )
        UNION
        SELECT t.object_id FROM comments c
        JOIN public.targets t ON t.target_id = c.target_id
        WHERE c.target_id IS NOT NULL
          AND c.is_deleted = false
          AND c.content ILIKE '%' || p_comment_search || '%'
          AND (
            p_comment_search_scope = 'everyone'
            OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
          )
      )
    )
  ORDER BY
    CASE WHEN p_sort_column = 'distance' AND p_sort_direction = 'asc' THEN
      2 * DEGREES(ASIN(SQRT(
        POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) +
        COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) *
        POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2)
      ))) END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'distance' AND p_sort_direction = 'desc' THEN
      2 * DEGREES(ASIN(SQRT(
        POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) +
        COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) *
        POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2)
      ))) END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'object_name' AND p_sort_direction = 'asc' THEN o.object_name END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'object_name' AND p_sort_direction = 'desc' THEN o.object_name END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'field' AND p_sort_direction = 'asc' THEN o.field END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'field' AND p_sort_direction = 'desc' THEN o.field END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'ra' AND p_sort_direction = 'asc' THEN o.ra END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'ra' AND p_sort_direction = 'desc' THEN o.ra END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'dec' AND p_sort_direction = 'asc' THEN o.dec END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'dec' AND p_sort_direction = 'desc' THEN o.dec END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'redshift' AND p_sort_direction = 'asc' THEN o.redshift END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'redshift' AND p_sort_direction = 'desc' THEN o.redshift END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'redshift_quality' AND p_sort_direction = 'asc' THEN o.redshift_quality END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'redshift_quality' AND p_sort_direction = 'desc' THEN o.redshift_quality END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'n_targets' AND p_sort_direction = 'asc' THEN o.n_targets END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'n_targets' AND p_sort_direction = 'desc' THEN o.n_targets END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'n_spectra' AND p_sort_direction = 'asc' THEN o.n_spectra END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'n_spectra' AND p_sort_direction = 'desc' THEN o.n_spectra END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'max_snr' AND p_sort_direction = 'asc' THEN o.max_snr END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'max_snr' AND p_sort_direction = 'desc' THEN o.max_snr END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'line_snr' AND p_sort_direction = 'asc' THEN lv.snr END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'line_snr' AND p_sort_direction = 'desc' THEN lv.snr END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'band_mag' AND p_sort_direction = 'asc' THEN bv.mag END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'band_mag' AND p_sort_direction = 'desc' THEN bv.mag END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'band_snr' AND p_sort_direction = 'asc' THEN bv.snr END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'band_snr' AND p_sort_direction = 'desc' THEN bv.snr END DESC NULLS LAST,
    -- 'line_snr:<line>' / 'band_mag:<band>' / 'band_snr:<band>' (phase 3c)
    CASE WHEN p_sort_column LIKE 'line_snr:%' AND p_sort_direction = 'asc' THEN (lc.line_columns -> split_part(p_sort_column, ':', 2) ->> 'snr')::double precision END ASC NULLS LAST,
    CASE WHEN p_sort_column LIKE 'line_snr:%' AND p_sort_direction = 'desc' THEN (lc.line_columns -> split_part(p_sort_column, ':', 2) ->> 'snr')::double precision END DESC NULLS LAST,
    CASE WHEN p_sort_column LIKE 'band_mag:%' AND p_sort_direction = 'asc' THEN (bc.band_columns -> split_part(p_sort_column, ':', 2) ->> 'mag')::double precision END ASC NULLS LAST,
    CASE WHEN p_sort_column LIKE 'band_mag:%' AND p_sort_direction = 'desc' THEN (bc.band_columns -> split_part(p_sort_column, ':', 2) ->> 'mag')::double precision END DESC NULLS LAST,
    CASE WHEN p_sort_column LIKE 'band_snr:%' AND p_sort_direction = 'asc' THEN (bc.band_columns -> split_part(p_sort_column, ':', 2) ->> 'snr')::double precision END ASC NULLS LAST,
    CASE WHEN p_sort_column LIKE 'band_snr:%' AND p_sort_direction = 'desc' THEN (bc.band_columns -> split_part(p_sort_column, ':', 2) ->> 'snr')::double precision END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'max_exposure_time' AND p_sort_direction = 'asc' THEN o.max_exposure_time END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'max_exposure_time' AND p_sort_direction = 'desc' THEN o.max_exposure_time END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'photo_z' AND p_sort_direction = 'asc' THEN o.photo_z END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'photo_z' AND p_sort_direction = 'desc' THEN o.photo_z END DESC NULLS LAST,
    o.object_name ASC;
END;
$function$;

REVOKE ALL
  ON FUNCTION
    "public"."get_filtered_object_ids"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
    precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    boolean,
    double precision,
    double precision,
    text,
    text,
    uuid,
    text, text, boolean, text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[])
  FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.get_filtered_objects_paginated (
  p_program_slugs             text[],
  p_filter_programs           text[]           DEFAULT NULL::text[],
  p_fields                    text[]           DEFAULT NULL::text[],
  p_gratings                  text[]           DEFAULT NULL::text[],
  p_gratings_mode             text             DEFAULT 'any'::text,
  p_observations              text[]           DEFAULT NULL::text[],
  p_redshift_quality          integer[]        DEFAULT NULL::integer[],
  p_redshift_min              double precision DEFAULT NULL::double precision,
  p_redshift_max              double precision DEFAULT NULL::double precision,
  p_max_snr_min               double precision DEFAULT NULL::double precision,
  p_max_snr_max               double precision DEFAULT NULL::double precision,
  p_max_exposure_time_min     double precision DEFAULT NULL::double precision,
  p_max_exposure_time_max     double precision DEFAULT NULL::double precision,
  p_search                    text             DEFAULT NULL::text,
  p_inspected_only            boolean          DEFAULT NULL::boolean,
  p_needs_review              boolean          DEFAULT NULL::boolean,
  p_list_ids                  integer[]        DEFAULT NULL::integer[],
  p_list_ids_mode             text             DEFAULT 'any'::text,
  p_coord_ra                  double precision DEFAULT NULL::double precision,
  p_coord_dec                 double precision DEFAULT NULL::double precision,
  p_radius_degrees            double precision DEFAULT NULL::double precision,
  p_has_photometry            boolean          DEFAULT NULL::boolean,
  p_photo_z_min               double precision DEFAULT NULL::double precision,
  p_photo_z_max               double precision DEFAULT NULL::double precision,
  p_comment_search            text             DEFAULT NULL::text,
  p_comment_search_scope      text             DEFAULT NULL::text,
  p_comment_user_id           uuid             DEFAULT NULL::uuid,
  p_sort_column               text             DEFAULT 'object_name'::text,
  p_sort_direction            text             DEFAULT 'asc'::text,
  p_page                      integer          DEFAULT 1,
  p_page_size                 integer          DEFAULT 50,
  p_include_unpublished       boolean          DEFAULT false,
  p_line                      text             DEFAULT NULL::text,
  p_line_snr_min              double precision DEFAULT NULL::double precision,
  p_line_snr_max              double precision DEFAULT NULL::double precision,
  p_line_include_stale        boolean          DEFAULT false,
  p_band                      text             DEFAULT NULL::text,
  p_band_mag_min              double precision DEFAULT NULL::double precision,
  p_band_mag_max              double precision DEFAULT NULL::double precision,
  p_band_snr_min              double precision DEFAULT NULL::double precision,
  p_band_snr_max              double precision DEFAULT NULL::double precision,
  p_include_count             boolean          DEFAULT true,
  p_after_sort_text           text             DEFAULT NULL::text,
  p_after_sort_num            double precision DEFAULT NULL::double precision,
  p_after_tiebreak            text[]           DEFAULT NULL::text[],
  p_viewer_id                 uuid             DEFAULT NULL::uuid,
  p_object_ids                integer[]        DEFAULT NULL::integer[],
  p_line_columns              jsonb            DEFAULT NULL::jsonb,
  p_band_columns              jsonb            DEFAULT NULL::jsonb,
  p_measurements_display_only boolean          DEFAULT false
)
  RETURNS TABLE (
    targets        jsonb,
    total_count    bigint,
    page           integer,
    page_size      integer,
    has_more       boolean,
    next_sort_text text,
    next_sort_num  double precision,
    next_tiebreak  text[]
  )
  LANGUAGE plpgsql
  STABLE
  SET plan_cache_mode TO 'force_custom_plan'
  AS $function$
DECLARE
  v_line_object_ids INTEGER[];
  v_band_object_ids INTEGER[];
  v_filtered_program_slugs TEXT[];
  v_coord_search_active BOOLEAN;
  v_comment_search_active BOOLEAN;
  v_grating_filter_active BOOLEAN;
  v_gratings_mode TEXT;
  v_grating_object_ids INTEGER[];
  v_observation_filter_active BOOLEAN;
  v_observation_object_ids INTEGER[];
  v_list_filter_active BOOLEAN;
  v_list_ids_mode TEXT;
  v_offset INTEGER;
  v_total_count BIGINT;
  v_sort_is_text BOOLEAN;
  v_keyset_active BOOLEAN;
BEGIN
  p_page := COALESCE(p_page, 1);
  p_page_size := COALESCE(p_page_size, 50);
  v_coord_search_active := (p_coord_ra IS NOT NULL AND p_coord_dec IS NOT NULL AND p_radius_degrees IS NOT NULL);
  v_comment_search_active := (
    p_comment_search IS NOT NULL
    AND p_comment_search != ''
    AND p_comment_search_scope IN ('just_me', 'everyone')
  );
  v_grating_filter_active := (p_gratings IS NOT NULL AND array_length(p_gratings, 1) > 0);
  v_gratings_mode := COALESCE(p_gratings_mode, 'any');
  IF v_gratings_mode NOT IN ('any', 'all', 'none') THEN
    v_gratings_mode := 'any';
  END IF;
  v_list_filter_active := (p_list_ids IS NOT NULL AND array_length(p_list_ids, 1) > 0);
  v_list_ids_mode := COALESCE(p_list_ids_mode, 'any');
  IF v_list_ids_mode NOT IN ('any', 'all', 'none') THEN
    v_list_ids_mode := 'any';
  END IF;

  IF p_sort_direction NOT IN ('asc', 'desc') THEN
    p_sort_direction := 'asc';
  END IF;

  IF NOT (p_sort_column IN (
    'object_name', 'field', 'ra', 'dec', 'redshift', 'redshift_quality',
    'n_targets', 'n_spectra', 'max_snr', 'max_exposure_time', 'photo_z'
  ) OR (p_sort_column = 'distance' AND v_coord_search_active)
    OR (p_sort_column = 'line_snr' AND p_line IS NOT NULL)
    OR (p_sort_column IN ('band_mag', 'band_snr') AND p_band IS NOT NULL)
    OR public.measurement_sort_key(p_sort_column, p_line_columns, p_band_columns) IS NOT NULL) THEN
    p_sort_column := 'object_name';
  END IF;

  IF v_coord_search_active AND p_sort_column = 'object_name' AND p_sort_direction = 'asc' THEN
    p_sort_column := 'distance';
  END IF;

  -- T2-F: cursor slot of the resolved sort column (see the spectra RPC).
  v_sort_is_text := p_sort_column IN ('object_name', 'field');
  v_keyset_active := (p_after_tiebreak IS NOT NULL AND array_length(p_after_tiebreak, 1) = 1);

  -- A cursor page always starts at the cursor, never at an offset.
  v_offset := CASE WHEN v_keyset_active THEN 0 ELSE (p_page - 1) * p_page_size END;

  -- Intersect user-accessible programs with filter selection
  -- Emission-line filter: the viewer-visible object set with a measurement of
  -- p_line in the S/N bounds, materialized once per call (see
  -- objects_matching_line_filter for the invariants).
  IF p_line IS NOT NULL THEN
    v_line_object_ids := ARRAY(SELECT public.objects_matching_line_filter(
      p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false),
      p_program_slugs, p_include_unpublished));
  END IF;

  -- Photometry band filter: the objects whose photometry in p_band lies in the
  -- magnitude / S/N window, materialized once per call the same way (see
  -- objects_matching_band_filter for the invariants). Object-level even in the
  -- spectra RPCs — photometry belongs to the sky position, not the spectrum —
  -- so a spectrum matches iff its target's parent object does.
  IF p_band IS NOT NULL THEN
    v_band_object_ids := ARRAY(SELECT public.objects_matching_band_filter(
      p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max,
      p_program_slugs, p_include_unpublished));
  END IF;

  IF p_filter_programs IS NOT NULL AND array_length(p_filter_programs, 1) > 0 THEN
    SELECT ARRAY(
      SELECT unnest(p_program_slugs)
      INTERSECT
      SELECT unnest(p_filter_programs)
    ) INTO v_filtered_program_slugs;
  ELSE
    v_filtered_program_slugs := p_program_slugs;
  END IF;

  IF v_filtered_program_slugs IS NULL OR array_length(v_filtered_program_slugs, 1) IS NULL THEN
    RETURN QUERY SELECT '[]'::jsonb, 0::BIGINT, p_page, p_page_size, false, NULL::TEXT, NULL::DOUBLE PRECISION, NULL::TEXT[];
    RETURN;
  END IF;


  -- Issue #488: materialize the viewer-visible grating match set ONCE per call
  -- (statements below consume it via hashed = ANY; an IN-subplan would be
  -- rebuilt per statement — twice in the count+page RPC). See
  -- objects_matching_grating_filter().
  IF v_grating_filter_active THEN
    v_grating_object_ids := ARRAY(SELECT public.objects_matching_grating_filter(p_gratings, v_gratings_mode, p_program_slugs, p_include_unpublished));
  END IF;

  -- Issue #491: same once-per-call materialization for the viewer-visible
  -- observation match set. Scoped to the full accessible p_program_slugs (not
  -- the p_filter_programs-narrowed set) to stay consistent with what rows
  -- display — see objects_matching_observation_filter().
  -- COALESCE: array_length('{}',1) is NULL, and a NULL flag would make the
  -- NOT-flag predicate below reject every row instead of treating an empty
  -- selection as no filter (the pre-#491 predicate's explicit behavior).
  v_observation_filter_active := (p_observations IS NOT NULL AND COALESCE(array_length(p_observations, 1), 0) > 0);
  IF v_observation_filter_active THEN
    v_observation_object_ids := ARRAY(SELECT public.objects_matching_observation_filter(p_observations, p_program_slugs, p_include_unpublished));
  END IF;

  -- Step 1: count — a second full pass over the filter, so only when the
  -- caller doesn't already know the total for this filter set (#501).
  IF p_include_count THEN
    SELECT COUNT(*) INTO v_total_count
    FROM public.objects o
    WHERE
      -- Access control: object must have at least one accessible program
      o.programs && v_filtered_program_slugs
      AND o.is_active = true
      -- B1: hide objects with no published spectrum (fail-closed).
      AND (p_include_unpublished OR o.has_published_spectrum)
      AND (p_fields IS NULL OR array_length(p_fields, 1) IS NULL OR o.field = ANY(p_fields))
      AND (
        NOT v_grating_filter_active
        -- Issue #488: the o.gratings array tests are index-backed pre-filters
        -- only (deploy-time aggregate over ALL member spectra, unpublished and
        -- inaccessible programs included); the viewer-visible decision is the
        -- hashed = ANY over the once-per-call v_grating_object_ids — see
        -- objects_matching_grating_filter() for the invariants.
        OR (v_gratings_mode = 'any' AND o.gratings && p_gratings
            AND o.object_id = ANY(v_grating_object_ids))
        OR (v_gratings_mode = 'all' AND o.gratings @> p_gratings
            AND o.object_id = ANY(v_grating_object_ids))
        OR (v_gratings_mode = 'none' AND (NOT o.gratings && p_gratings
            OR NOT (o.object_id = ANY(v_grating_object_ids))))
      )
      AND (
        NOT v_observation_filter_active
        -- Issue #491: the o.observations && test is an index-backed pre-filter
        -- only (deploy-time aggregate over ALL member targets, unpublished and
        -- inaccessible programs included); the viewer-visible decision is the
        -- hashed = ANY over the once-per-call v_observation_object_ids — see
        -- objects_matching_observation_filter() for the invariants.
        OR (o.observations && p_observations
            AND o.object_id = ANY(v_observation_object_ids))
      )
      AND (p_redshift_quality IS NULL OR array_length(p_redshift_quality, 1) IS NULL OR o.redshift_quality = ANY(p_redshift_quality))
      AND (p_redshift_min IS NULL OR o.redshift >= p_redshift_min)
      AND (p_redshift_max IS NULL OR o.redshift <= p_redshift_max)
      AND (p_max_snr_min IS NULL OR o.max_snr >= p_max_snr_min)
      AND (p_max_snr_max IS NULL OR o.max_snr <= p_max_snr_max)
      AND (p_max_exposure_time_min IS NULL OR o.max_exposure_time >= p_max_exposure_time_min)
      AND (p_max_exposure_time_max IS NULL OR o.max_exposure_time <= p_max_exposure_time_max)
      AND (p_line IS NULL OR p_measurements_display_only OR o.object_id = ANY(v_line_object_ids))
      AND (p_band IS NULL OR p_measurements_display_only OR o.object_id = ANY(v_band_object_ids))
      AND (p_object_ids IS NULL OR o.object_id = ANY(p_object_ids))
      AND (p_search IS NULL OR o.object_id IN (SELECT __o.object_id FROM public.objects __o WHERE __o.search_text ILIKE '%' || p_search || '%'))
      AND (
        p_inspected_only IS NULL
        OR (p_inspected_only = TRUE AND o.redshift_quality > 0)
        OR (p_inspected_only = FALSE AND o.redshift_quality = 0)
      )
      AND (
        p_needs_review IS NULL
          -- P3: the maintained badge flag (docs/design-needs-review.md), indexed
          OR o.needs_review = p_needs_review
      )
      AND (
        NOT v_coord_search_active OR p_measurements_display_only
        OR (
          -- #527: RA box widened by 1/cos(dec); a cone that reaches a pole spans
          -- every RA, so the RA bound is dropped there (the box is only the index
          -- pre-filter; the Haversine cut below decides membership either way).
          (ABS(p_coord_dec) + p_radius_degrees >= 90
           OR o.ra BETWEEN (p_coord_ra - p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6))
                      AND (p_coord_ra + p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6)))
          AND o.dec BETWEEN (p_coord_dec - p_radius_degrees) AND (p_coord_dec + p_radius_degrees)
          AND 2 * DEGREES(ASIN(SQRT(
            POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) +
            COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) *
            POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2)
          ))) <= p_radius_degrees
        )
      )
      AND (
        NOT v_list_filter_active
        OR (v_list_ids_mode = 'any' AND o.object_id IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
        OR (v_list_ids_mode = 'all' AND (
            SELECT COUNT(DISTINCT olm.list_id) FROM object_list_members olm
            WHERE olm.object_id = o.object_id AND olm.list_id = ANY(p_list_ids)
        ) = (SELECT COUNT(DISTINCT __list_id) FROM unnest(p_list_ids) __list_id))
        OR (v_list_ids_mode = 'none' AND o.object_id NOT IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
      )
      AND (p_has_photometry IS NULL OR o.has_photometry = p_has_photometry)
      AND (p_photo_z_min IS NULL OR o.photo_z >= p_photo_z_min)
      AND (p_photo_z_max IS NULL OR o.photo_z <= p_photo_z_max)
      AND (
        NOT v_comment_search_active
        -- Uncorrelated semijoin: collect the object_ids that have a matching
        -- comment ONCE (object-level comments directly + target-level comments
        -- mapped through their parent object), then probe o.object_id IN (...). The old
        -- correlated EXISTS-inside-OR re-ran a per-object targets subquery for
        -- every (object x matching-comment) pair -> 271k subplan executions /
        -- ~870ms here, multi-second on broad terms or cold cache.
        OR o.object_id IN (
          SELECT c.object_id FROM comments c
          WHERE c.object_id IS NOT NULL
            AND c.is_deleted = false
            AND c.content ILIKE '%' || p_comment_search || '%'
            AND (
              p_comment_search_scope = 'everyone'
              OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
            )
          UNION
          SELECT t.object_id FROM comments c
          JOIN public.targets t ON t.target_id = c.target_id
          WHERE c.target_id IS NOT NULL
            AND c.is_deleted = false
            AND c.content ILIKE '%' || p_comment_search || '%'
            AND (
              p_comment_search_scope = 'everyone'
              OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
            )
        )
      );

  ELSE
    v_total_count := -1;
  END IF;

  -- Step 2: fetch page
  RETURN QUERY
  WITH candidates AS (
    SELECT
      o.object_id,
      o.object_name,
      o.field,
      o.ra,
      o.dec,
      o.n_targets,
      o.n_spectra,
      o.programs,
      o.gratings,
      o.max_snr,
      o.max_exposure_time,
      o.redshift,
      o.redshift_quality,
      o.redshift_inspected,
      o.redshift_auto,
      o.inspected_used_auto,
      o.last_inspected_at,
      o.last_inspected_by,
      o.last_data_change_at,
      o.needs_review,
      o.version,
      o.is_active,
      o.photo_z,
      o.has_photometry,
      o.created_at,
      -- the object's best S/N in the filtered line (sort key + 'Line S/N'
      -- column): the same aggregate the line filter tested, from the one
      -- object_line_values scan joined below; NULL without a line filter
      lv.snr AS line_snr,
      -- the object's magnitude and S/N in the filtered band (sort keys + the
      -- 'Mag' / 'Band S/N' columns); the same aggregates the band filter tested
      bv.mag AS band_mag,
      bv.snr AS band_snr,
      -- the several-columns maps (phase 3c): one scan each, hash-joined, NULL without a request
      lc.line_columns,
      bc.band_columns,
      CASE
        WHEN v_coord_search_active THEN
          2 * DEGREES(ASIN(SQRT(
            POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) +
            COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) *
            POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2)
          )))
        ELSE NULL
      END AS distance
    FROM public.objects o
    -- band values (Mag / Band S/N columns + sort keys): one caller-scoped scan per statement, hash-joined; NULLs when no band filter is active
    LEFT JOIN public.object_band_values(p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max, p_program_slugs, p_include_unpublished) bv ON bv.object_id = o.object_id
    -- line values ('Line S/N' column + line_snr sort key): one caller-scoped scan per statement, hash-joined; NULLs when no line filter is active (#619)
    LEFT JOIN public.object_line_values(p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false), p_program_slugs, p_include_unpublished) lv ON lv.object_id = o.object_id
    LEFT JOIN public.object_line_columns(p_line_columns, COALESCE(p_line_include_stale, false), p_program_slugs, p_include_unpublished) lc ON lc.object_id = o.object_id
    LEFT JOIN public.object_band_columns(p_band_columns, p_program_slugs, p_include_unpublished) bc ON bc.object_id = o.object_id
    WHERE
      o.programs && v_filtered_program_slugs
      AND o.is_active = true
      AND (p_include_unpublished OR o.has_published_spectrum)
      AND (p_fields IS NULL OR array_length(p_fields, 1) IS NULL OR o.field = ANY(p_fields))
      AND (
        NOT v_grating_filter_active
        -- Issue #488: the o.gratings array tests are index-backed pre-filters
        -- only (deploy-time aggregate over ALL member spectra, unpublished and
        -- inaccessible programs included); the viewer-visible decision is the
        -- hashed = ANY over the once-per-call v_grating_object_ids — see
        -- objects_matching_grating_filter() for the invariants.
        OR (v_gratings_mode = 'any' AND o.gratings && p_gratings
            AND o.object_id = ANY(v_grating_object_ids))
        OR (v_gratings_mode = 'all' AND o.gratings @> p_gratings
            AND o.object_id = ANY(v_grating_object_ids))
        OR (v_gratings_mode = 'none' AND (NOT o.gratings && p_gratings
            OR NOT (o.object_id = ANY(v_grating_object_ids))))
      )
      AND (
        NOT v_observation_filter_active
        -- Issue #491: the o.observations && test is an index-backed pre-filter
        -- only (deploy-time aggregate over ALL member targets, unpublished and
        -- inaccessible programs included); the viewer-visible decision is the
        -- hashed = ANY over the once-per-call v_observation_object_ids — see
        -- objects_matching_observation_filter() for the invariants.
        OR (o.observations && p_observations
            AND o.object_id = ANY(v_observation_object_ids))
      )
      AND (p_redshift_quality IS NULL OR array_length(p_redshift_quality, 1) IS NULL OR o.redshift_quality = ANY(p_redshift_quality))
      AND (p_redshift_min IS NULL OR o.redshift >= p_redshift_min)
      AND (p_redshift_max IS NULL OR o.redshift <= p_redshift_max)
      AND (p_max_snr_min IS NULL OR o.max_snr >= p_max_snr_min)
      AND (p_max_snr_max IS NULL OR o.max_snr <= p_max_snr_max)
      AND (p_max_exposure_time_min IS NULL OR o.max_exposure_time >= p_max_exposure_time_min)
      AND (p_max_exposure_time_max IS NULL OR o.max_exposure_time <= p_max_exposure_time_max)
      AND (p_line IS NULL OR p_measurements_display_only OR o.object_id = ANY(v_line_object_ids))
      AND (p_band IS NULL OR p_measurements_display_only OR o.object_id = ANY(v_band_object_ids))
      AND (p_object_ids IS NULL OR o.object_id = ANY(p_object_ids))
      AND (p_search IS NULL OR o.object_id IN (SELECT __o.object_id FROM public.objects __o WHERE __o.search_text ILIKE '%' || p_search || '%'))
      AND (
        p_inspected_only IS NULL
        OR (p_inspected_only = TRUE AND o.redshift_quality > 0)
        OR (p_inspected_only = FALSE AND o.redshift_quality = 0)
      )
      AND (
        p_needs_review IS NULL
          -- P3: the maintained badge flag (docs/design-needs-review.md), indexed
          OR o.needs_review = p_needs_review
      )
      AND (
        NOT v_coord_search_active OR p_measurements_display_only
        OR (
          -- #527: RA box widened by 1/cos(dec); a cone that reaches a pole spans
          -- every RA, so the RA bound is dropped there (the box is only the index
          -- pre-filter; the Haversine cut below decides membership either way).
          (ABS(p_coord_dec) + p_radius_degrees >= 90
           OR o.ra BETWEEN (p_coord_ra - p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6))
                      AND (p_coord_ra + p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6)))
          AND o.dec BETWEEN (p_coord_dec - p_radius_degrees) AND (p_coord_dec + p_radius_degrees)
          AND 2 * DEGREES(ASIN(SQRT(
            POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) +
            COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) *
            POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2)
          ))) <= p_radius_degrees
        )
      )
      AND (
        NOT v_list_filter_active
        OR (v_list_ids_mode = 'any' AND o.object_id IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
        OR (v_list_ids_mode = 'all' AND (
            SELECT COUNT(DISTINCT olm.list_id) FROM object_list_members olm
            WHERE olm.object_id = o.object_id AND olm.list_id = ANY(p_list_ids)
        ) = (SELECT COUNT(DISTINCT __list_id) FROM unnest(p_list_ids) __list_id))
        OR (v_list_ids_mode = 'none' AND o.object_id NOT IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
      )
      AND (p_has_photometry IS NULL OR o.has_photometry = p_has_photometry)
      AND (p_photo_z_min IS NULL OR o.photo_z >= p_photo_z_min)
      AND (p_photo_z_max IS NULL OR o.photo_z <= p_photo_z_max)
      AND (
        NOT v_comment_search_active
        -- Uncorrelated semijoin; see the count query above for the rationale.
        OR o.object_id IN (
          SELECT c.object_id FROM comments c
          WHERE c.object_id IS NOT NULL
            AND c.is_deleted = false
            AND c.content ILIKE '%' || p_comment_search || '%'
            AND (
              p_comment_search_scope = 'everyone'
              OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
            )
          UNION
          SELECT t.object_id FROM comments c
          JOIN public.targets t ON t.target_id = c.target_id
          WHERE c.target_id IS NOT NULL
            AND c.is_deleted = false
            AND c.content ILIKE '%' || p_comment_search || '%'
            AND (
              p_comment_search_scope = 'everyone'
              OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
            )
        )
      )
  ),
  -- T2-F: sort key in one of two typed slots; the ORDER BY, the keyset
  -- predicate and the returned next-cursor all read these (see the spectra
  -- RPC). The CASEs fold to one column at plan time (force_custom_plan).
  keyed AS (
    SELECT c.*,
      CASE p_sort_column
        WHEN 'object_name' THEN c.object_name
        WHEN 'field' THEN c.field
      END AS sort_text,
      CASE p_sort_column
        WHEN 'distance' THEN c.distance::double precision
        WHEN 'ra' THEN c.ra::double precision
        WHEN 'dec' THEN c."dec"::double precision
        WHEN 'redshift' THEN c.redshift::double precision
        WHEN 'redshift_quality' THEN c.redshift_quality::double precision
        WHEN 'n_targets' THEN c.n_targets::double precision
        WHEN 'n_spectra' THEN c.n_spectra::double precision
        WHEN 'max_snr' THEN c.max_snr::double precision
        WHEN 'max_exposure_time' THEN c.max_exposure_time::double precision
        WHEN 'photo_z' THEN c.photo_z::double precision
        WHEN 'line_snr' THEN c.line_snr
        WHEN 'band_mag' THEN c.band_mag
        WHEN 'band_snr' THEN c.band_snr
        -- 'line_snr:<line>' / 'band_mag:<band>' / 'band_snr:<band>' (phase 3c)
        ELSE CASE
          WHEN p_sort_column LIKE 'line_snr:%' THEN (c.line_columns -> split_part(p_sort_column, ':', 2) ->> 'snr')::double precision
          WHEN p_sort_column LIKE 'band_mag:%' THEN (c.band_columns -> split_part(p_sort_column, ':', 2) ->> 'mag')::double precision
          WHEN p_sort_column LIKE 'band_snr:%' THEN (c.band_columns -> split_part(p_sort_column, ':', 2) ->> 'snr')::double precision
        END
      END AS sort_num
    FROM candidates c
  ),
  -- One row past the page so has_more is exact; with_members drops it and the
  -- cursor is taken from row p_page_size.
  filtered_objects AS (
    SELECT *, ROW_NUMBER() OVER () AS rn
    FROM (
      SELECT * FROM keyed k
      WHERE
        NOT v_keyset_active
        -- Keyset predicate — same shape as the spectra RPC, tiebreak object_name.
        OR (
          CASE WHEN v_sort_is_text THEN
            (p_after_sort_text IS NOT NULL AND (
                 (p_sort_direction = 'asc'  AND k.sort_text > p_after_sort_text)
              OR (p_sort_direction = 'desc' AND k.sort_text < p_after_sort_text)
              OR k.sort_text IS NULL))
            OR (k.sort_text IS NOT DISTINCT FROM p_after_sort_text AND k.object_name > p_after_tiebreak[1])
          ELSE
            (p_after_sort_num IS NOT NULL AND (
                 (p_sort_direction = 'asc'  AND k.sort_num > p_after_sort_num)
              OR (p_sort_direction = 'desc' AND k.sort_num < p_after_sort_num)
              OR k.sort_num IS NULL))
            OR (k.sort_num IS NOT DISTINCT FROM p_after_sort_num AND k.object_name > p_after_tiebreak[1])
          END
        )
      ORDER BY
        CASE WHEN p_sort_direction = 'asc'  THEN k.sort_text END ASC  NULLS LAST,
        CASE WHEN p_sort_direction = 'desc' THEN k.sort_text END DESC NULLS LAST,
        CASE WHEN p_sort_direction = 'asc'  THEN k.sort_num  END ASC  NULLS LAST,
        CASE WHEN p_sort_direction = 'desc' THEN k.sort_num  END DESC NULLS LAST,
        k.object_name ASC
      LIMIT p_page_size + 1 OFFSET v_offset
    ) sorted_page
  ),
  cursor_row AS (
    SELECT fo.sort_text, fo.sort_num, fo.object_name
    FROM filtered_objects fo
    WHERE fo.rn = p_page_size
      AND EXISTS (SELECT 1 FROM filtered_objects x WHERE x.rn > p_page_size)
  ),
  with_members AS (
    SELECT
      fo.rn,
      jsonb_build_object(
        'object_id', fo.object_id,
        'object_name', fo.object_name,
        'field', fo.field,
        'ra', fo.ra,
        'dec', fo.dec,
        -- Aggregates scoped to the viewer's accessible programs so mixed-program
        -- objects don't leak proprietary member metadata. Deliberately NOT
        -- narrowed by p_filter_programs: a program filter selects which objects
        -- appear (overlap test above), but each row still shows the object's
        -- full accessible programs/observations. Filter and sort above run on
        -- the global o.* columns; the substitution happens only on the
        -- paginated result set.
        'n_targets', sa.n_targets,
        'n_spectra', sa.n_spectra,
        'programs', sa.programs,
        'gratings', sa.gratings,
        'max_snr', sa.max_snr,
        'max_exposure_time', sa.max_exposure_time,
        'line_snr', fo.line_snr,
        'band_mag', fo.band_mag,
        'band_snr', fo.band_snr,
        'line_columns', fo.line_columns,
        'band_columns', fo.band_columns,
        'redshift', fo.redshift,
        'redshift_quality', fo.redshift_quality,
        'redshift_inspected', fo.redshift_inspected,
        'redshift_auto', fo.redshift_auto,
        'inspected_used_auto', fo.inspected_used_auto,
        'last_inspected_at', fo.last_inspected_at,
        'last_inspected_by', fo.last_inspected_by,
        'last_data_change_at', fo.last_data_change_at,
        'needs_review', fo.needs_review,
        'version', fo.version,
        'is_active', fo.is_active,
        'photo_z', fo.photo_z,
        'has_photometry', fo.has_photometry,
        'created_at', fo.created_at,
        'distance', fo.distance,
        -- Phase D: member_targets becomes provenance only (target_name, program,
        -- observation). Inspection state lives on the object now.
        'member_targets', COALESCE(
          (SELECT jsonb_agg(
            jsonb_build_object(
              'target_name', t.target_name,
              'program_slug', t.program_slug,
              'observation', t.observation
            ) ORDER BY t.target_name
          )
          FROM public.targets t
          WHERE t.object_id = fo.object_id
            AND t.program_slug = ANY(p_program_slugs)
            -- Same publication gate as object_scoped_aggregates: the RPC is
            -- reached via the service-role client (/api/v1/objects), so RLS
            -- won't hide draft-only members here.
            AND (p_include_unpublished OR t.has_published_spectrum)
          ),
          '[]'::jsonb
        ),
        'lists', COALESCE(
          (SELECT jsonb_agg(
            jsonb_build_object(
              'id', ol.id,
              'name', ol.name,
              'slug', ol.slug,
              'icon', ol.icon,
              'color', ol.color
            ) ORDER BY ol.name
          )
          FROM object_list_members olm
          JOIN object_lists ol ON ol.id = olm.list_id
          WHERE olm.object_id = fo.object_id
            -- Under a user JWT RLS on object_lists is the gate (select_lists:
            -- owner / public / shared, every list for admins). The service-role
            -- client (/api/v1/objects) bypasses RLS, so there the lists are
            -- those p_viewer_id can see: viewable_list_ids() for an explicit
            -- user, as in get_objects_for_sync. Role test as in
            -- object_band_values.
            AND (COALESCE((SELECT auth.role()), '') <> 'service_role'
                 OR ol.created_by = p_viewer_id
                 OR ol.visibility IN ('public_read', 'public_edit')
                 OR ol.id IN (SELECT list_id FROM object_list_shares
                              WHERE user_id = p_viewer_id))),
          '[]'::jsonb
        )
      ) AS obj_json
    FROM filtered_objects fo
    LEFT JOIN LATERAL public.object_scoped_aggregates(fo.object_id, p_program_slugs, p_include_unpublished) sa ON true
    -- Drop the has_more overflow row before the per-row aggregates run.
    WHERE fo.rn <= p_page_size
  )
  SELECT
    COALESCE(jsonb_agg(wm.obj_json ORDER BY wm.rn), '[]'::jsonb),
    v_total_count,
    p_page,
    p_page_size,
    EXISTS (SELECT 1 FROM filtered_objects x WHERE x.rn > p_page_size),
    (SELECT cr.sort_text FROM cursor_row cr),
    (SELECT cr.sort_num FROM cursor_row cr),
    (SELECT ARRAY[cr.object_name] FROM cursor_row cr)
  FROM with_members wm;
END;
$function$;

REVOKE ALL
  ON FUNCTION
    "public"."get_filtered_objects_paginated"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision,
    double precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    boolean,
    double precision,
    double precision,
    text,
    text,
    uuid,
    text,
    text,
    integer,
    integer,
    boolean,
    text,
    double precision,
    double precision,
    boolean, text, double precision, double precision, double precision, double precision, boolean, text, double precision, text[], uuid, integer[], jsonb, jsonb, boolean)
  FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.get_filtered_spectra_paginated (
  p_program_slugs             text[],
  p_filter_programs           text[]           DEFAULT NULL::text[],
  p_fields                    text[]           DEFAULT NULL::text[],
  p_gratings                  text[]           DEFAULT NULL::text[],
  p_gratings_mode             text             DEFAULT 'any'::text,
  p_observations              text[]           DEFAULT NULL::text[],
  p_redshift_quality          integer[]        DEFAULT NULL::integer[],
  p_redshift_min              double precision DEFAULT NULL::double precision,
  p_redshift_max              double precision DEFAULT NULL::double precision,
  p_max_snr_min               double precision DEFAULT NULL::double precision,
  p_max_snr_max               double precision DEFAULT NULL::double precision,
  p_max_exposure_time_min     double precision DEFAULT NULL::double precision,
  p_max_exposure_time_max     double precision DEFAULT NULL::double precision,
  p_dq_flags_include_any      integer          DEFAULT NULL::integer,
  p_dq_flags_include_all      integer          DEFAULT NULL::integer,
  p_dq_flags_exclude          integer          DEFAULT NULL::integer,
  p_list_ids                  integer[]        DEFAULT NULL::integer[],
  p_list_ids_mode             text             DEFAULT 'any'::text,
  p_search                    text             DEFAULT NULL::text,
  p_inspected_only            boolean          DEFAULT NULL::boolean,
  p_needs_review              boolean          DEFAULT NULL::boolean,
  p_has_photometry            boolean          DEFAULT NULL::boolean,
  p_comment_search            text             DEFAULT NULL::text,
  p_comment_search_scope      text             DEFAULT NULL::text,
  p_comment_user_id           uuid             DEFAULT NULL::uuid,
  p_coord_ra                  double precision DEFAULT NULL::double precision,
  p_coord_dec                 double precision DEFAULT NULL::double precision,
  p_radius_degrees            double precision DEFAULT NULL::double precision,
  p_sort_column               text             DEFAULT 'target_name'::text,
  p_sort_direction            text             DEFAULT 'asc'::text,
  p_page                      integer          DEFAULT 1,
  p_page_size                 integer          DEFAULT 50,
  p_include_thumbnails        boolean          DEFAULT false,
  p_include_unpublished       boolean          DEFAULT false,
  p_line                      text             DEFAULT NULL::text,
  p_line_snr_min              double precision DEFAULT NULL::double precision,
  p_line_snr_max              double precision DEFAULT NULL::double precision,
  p_line_include_stale        boolean          DEFAULT false,
  p_band                      text             DEFAULT NULL::text,
  p_band_mag_min              double precision DEFAULT NULL::double precision,
  p_band_mag_max              double precision DEFAULT NULL::double precision,
  p_band_snr_min              double precision DEFAULT NULL::double precision,
  p_band_snr_max              double precision DEFAULT NULL::double precision,
  p_include_count             boolean          DEFAULT true,
  p_after_sort_text           text             DEFAULT NULL::text,
  p_after_sort_num            double precision DEFAULT NULL::double precision,
  p_after_tiebreak            text[]           DEFAULT NULL::text[],
  p_spectrum_ids              integer[]        DEFAULT NULL::integer[],
  p_line_columns              jsonb            DEFAULT NULL::jsonb,
  p_band_columns              jsonb            DEFAULT NULL::jsonb,
  p_measurements_display_only boolean          DEFAULT false
)
  RETURNS TABLE (
    targets        jsonb,
    total_count    bigint,
    page           integer,
    page_size      integer,
    has_more       boolean,
    next_sort_text text,
    next_sort_num  double precision,
    next_tiebreak  text[]
  )
  LANGUAGE plpgsql
  STABLE
  SET plan_cache_mode TO 'force_custom_plan'
  AS $function$
DECLARE
  v_line_spectrum_ids INTEGER[];
  v_band_object_ids INTEGER[];
  v_filtered_program_slugs TEXT[];
  v_coord_search_active BOOLEAN;
  v_comment_search_active BOOLEAN;
  v_grating_filter_active BOOLEAN;
  v_gratings_mode TEXT;
  v_list_filter_active BOOLEAN;
  v_list_ids_mode TEXT;
  v_offset INTEGER;
  v_sort_is_text BOOLEAN;
  v_keyset_active BOOLEAN;
BEGIN
  p_page := COALESCE(p_page, 1);
  p_page_size := COALESCE(p_page_size, 50);
  v_coord_search_active := (p_coord_ra IS NOT NULL AND p_coord_dec IS NOT NULL AND p_radius_degrees IS NOT NULL);

  v_comment_search_active := (
    p_comment_search IS NOT NULL
    AND p_comment_search != ''
    AND p_comment_search_scope IN ('just_me', 'everyone')
  );

  v_grating_filter_active := (p_gratings IS NOT NULL AND array_length(p_gratings, 1) > 0);

  v_gratings_mode := COALESCE(p_gratings_mode, 'any');
  IF v_gratings_mode NOT IN ('any', 'all', 'none') THEN
    v_gratings_mode := 'any';
  END IF;

  v_list_filter_active := (p_list_ids IS NOT NULL AND array_length(p_list_ids, 1) > 0);
  v_list_ids_mode := COALESCE(p_list_ids_mode, 'any');
  IF v_list_ids_mode NOT IN ('any', 'all', 'none') THEN
    v_list_ids_mode := 'any';
  END IF;

  IF p_sort_direction NOT IN ('asc', 'desc') THEN
    p_sort_direction := 'asc';
  END IF;

  IF NOT (p_sort_column IN (
    'target_name', 'spectrum_name', 'field', 'observation', 'program_slug', 'ra', 'dec', 'redshift',
    'redshift_quality', 'redshift_auto', 'signal_to_noise', 'exposure_time', 'grating'
  ) OR (p_sort_column = 'distance' AND v_coord_search_active)
    OR (p_sort_column = 'line_snr' AND p_line IS NOT NULL)
    OR (p_sort_column IN ('band_mag', 'band_snr') AND p_band IS NOT NULL)
    OR public.measurement_sort_key(p_sort_column, p_line_columns, p_band_columns) IS NOT NULL) THEN
    p_sort_column := 'spectrum_name';
  END IF;

  IF v_coord_search_active AND p_sort_column IN ('target_name', 'spectrum_name') AND p_sort_direction = 'asc' THEN
    p_sort_column := 'distance';
  END IF;

  -- T2-F: which cursor slot the resolved sort column lives in. Every other
  -- whitelisted column is numeric (double precision, or integer cast to it).
  v_sort_is_text := p_sort_column IN ('target_name', 'spectrum_name', 'field', 'observation', 'program_slug', 'grating');
  v_keyset_active := (p_after_tiebreak IS NOT NULL AND array_length(p_after_tiebreak, 1) = 3);

  -- A cursor page always starts at the cursor, never at an offset.
  v_offset := CASE WHEN v_keyset_active THEN 0 ELSE (p_page - 1) * p_page_size END;

  -- Emission-line filter: the spectra with a measurement of p_line in the S/N
  -- bounds, materialized once per call (see spectra_matching_line_filter).
  IF p_line IS NOT NULL THEN
    v_line_spectrum_ids := ARRAY(SELECT public.spectra_matching_line_filter(
      p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false)));
  END IF;

  -- Photometry band filter: the objects whose photometry in p_band lies in the
  -- magnitude / S/N window, materialized once per call the same way (see
  -- objects_matching_band_filter for the invariants). Object-level even in the
  -- spectra RPCs — photometry belongs to the sky position, not the spectrum —
  -- so a spectrum matches iff its target's parent object does.
  IF p_band IS NOT NULL THEN
    v_band_object_ids := ARRAY(SELECT public.objects_matching_band_filter(
      p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max,
      p_program_slugs, p_include_unpublished));
  END IF;

  IF p_filter_programs IS NOT NULL AND array_length(p_filter_programs, 1) > 0 THEN
    SELECT ARRAY(
      SELECT unnest(p_program_slugs)
      INTERSECT
      SELECT unnest(p_filter_programs)
    ) INTO v_filtered_program_slugs;
  ELSE
    v_filtered_program_slugs := p_program_slugs;
  END IF;

  IF v_filtered_program_slugs IS NULL OR array_length(v_filtered_program_slugs, 1) IS NULL THEN
    RETURN QUERY SELECT '[]'::jsonb, 0::BIGINT, p_page, p_page_size, false, NULL::TEXT, NULL::DOUBLE PRECISION, NULL::TEXT[];
    RETURN;
  END IF;

  -- filtered_spectra / distance_filtered are NOT MATERIALIZED (T2-F follow-up,
  -- #511): with the count skipped (every cursor page, every web page after the
  -- first) the count subquery folds away and the page is one scan with a
  -- top-N sort, instead of the ~80 k-row filtered set being materialized to
  -- temp (~32 MB) on every page as it was when the CTE was shared with the
  -- count. With the count requested (page 1) the filter runs twice — a scan
  -- each for the count and the page — which costs about what the spill did.
  -- The CTE carries NO thumbnail columns: the two SVGs are ~1.5 kB per row
  -- (103 MB temp spill per render before T1-5 / #501); they are joined onto
  -- the <= p_page_size page rows at the end, only when p_include_thumbnails.
  RETURN QUERY
  WITH filtered_spectra AS NOT MATERIALIZED (
    SELECT
      t.target_id AS tgt_db_id,
      t.target_name,
      t.program_slug,
      t.field,
      t.observation,
      t.ra,
      t.dec,
      -- Phase D: redshift / redshift_quality / inspected flags now live on the
      -- parent object. LEFT JOIN so spectra whose target has no object FK
      -- (shouldn't happen post-reconcile, but safe) still appear.
      o.redshift,
      o.redshift_quality,
      o.redshift_inspected,
      o.last_inspected_at,
      o.last_inspected_by,
      o.is_active AS object_is_active,
      o.has_photometry AS object_has_photometry,
      o.object_name AS parent_object_name,
      t.max_snr,
      t.max_exposure_time,
      t.created_at,
      t.updated_at,
      s.spectrum_id AS spectrum_pk,
      s.spectrum_name,
      s.grating,
      s.filter,
      s.fits_path,
      s.signal_to_noise,
      s.exposure_time,
      s.redshift_auto,
      COALESCE(s.dq_flags, 0) AS dq_flags,
      s.file_hash,
      s.file_size,
      -- the spectrum's S/N in the filtered line (sort key + 'Line S/N' column)
      CASE WHEN p_line IS NOT NULL THEN
        (SELECT __l.snr FROM public.lines __l WHERE __l.spectrum_id = s.spectrum_id AND __l.line = p_line)
      END AS line_snr,
      -- the parent object's magnitude and S/N in the filtered band (sort keys
      -- + 'Mag' / 'Band S/N' columns). Object-level: photometry belongs to the
      -- sky position, so every grating of one object reports the same pair.
      bv.mag AS band_mag,
      bv.snr AS band_snr,
      -- the several-columns maps (phase 3c): this spectrum's lines, its object's bands
      CASE WHEN jsonb_typeof(p_line_columns) = 'object' THEN
        (SELECT jsonb_object_agg(__l.line, jsonb_build_object('snr', __l.snr, 'flux', __l.flux))
         FROM jsonb_each(p_line_columns) __spec(line, w)
         JOIN public.lines __l ON __l.spectrum_id = s.spectrum_id AND __l.line = __spec.line
         -- the stale gate the object-level columns apply (the fit's stored flag)
         JOIN public.line_fits __f ON __f.spectrum_id = s.spectrum_id
         WHERE (COALESCE(p_line_include_stale, false) OR NOT __f.stale_redshift)
           AND ((__spec.w ->> 'snr_min') IS NULL OR __l.snr >= (__spec.w ->> 'snr_min')::double precision)
           AND ((__spec.w ->> 'snr_max') IS NULL OR __l.snr <= (__spec.w ->> 'snr_max')::double precision))
      END AS line_columns,
      bc.band_columns,
      CASE
        WHEN v_coord_search_active THEN
          2 * DEGREES(ASIN(SQRT(
            POWER(SIN(RADIANS(t.dec - p_coord_dec) / 2), 2) +
            COS(RADIANS(p_coord_dec)) * COS(RADIANS(t.dec)) *
            POWER(SIN(RADIANS(t.ra - p_coord_ra) / 2), 2)
          )))
        ELSE NULL
      END AS distance
    FROM public.targets t
    JOIN public.spectra s ON s.target_name = t.target_name
    LEFT JOIN public.objects o ON o.object_id = t.object_id
    -- band values (Mag / Band S/N columns + sort keys): one caller-scoped scan per statement, hash-joined; NULLs when no band filter is active
    LEFT JOIN public.object_band_values(p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max, p_program_slugs, p_include_unpublished) bv ON bv.object_id = t.object_id
    LEFT JOIN public.object_band_columns(p_band_columns, p_program_slugs, p_include_unpublished) bc ON bc.object_id = t.object_id
    WHERE
      t.program_slug = ANY(v_filtered_program_slugs)
      -- Hide spectra whose parent object was soft-deleted.
      AND (o.object_id IS NULL OR o.is_active = true)
      AND (NOT v_grating_filter_active OR s.grating = ANY(p_gratings))
      -- B1: hide unpublished spectra (fail-closed; admin opt-in only).
      AND (p_include_unpublished OR s.deploy_status = 'published')
      AND (p_fields IS NULL OR array_length(p_fields, 1) IS NULL OR t.field = ANY(p_fields))
      AND (p_observations IS NULL OR array_length(p_observations, 1) IS NULL OR t.observation = ANY(p_observations))
      AND (p_redshift_quality IS NULL OR array_length(p_redshift_quality, 1) IS NULL OR o.redshift_quality = ANY(p_redshift_quality))
      AND (p_redshift_min IS NULL OR o.redshift >= p_redshift_min)
      AND (p_redshift_max IS NULL OR o.redshift <= p_redshift_max)
      AND (p_max_snr_min IS NULL OR s.signal_to_noise >= p_max_snr_min)
      AND (p_max_snr_max IS NULL OR s.signal_to_noise <= p_max_snr_max)
      AND (p_max_exposure_time_min IS NULL OR s.exposure_time >= p_max_exposure_time_min)
      AND (p_max_exposure_time_max IS NULL OR s.exposure_time <= p_max_exposure_time_max)
      AND (p_line IS NULL OR p_measurements_display_only OR s.spectrum_id = ANY(v_line_spectrum_ids))
      AND (p_band IS NULL OR p_measurements_display_only OR t.object_id = ANY(v_band_object_ids))
      AND (p_spectrum_ids IS NULL OR s.spectrum_id = ANY(p_spectrum_ids))
      AND (p_dq_flags_include_any IS NULL OR (COALESCE(s.dq_flags, 0) & p_dq_flags_include_any) != 0)
      AND (p_dq_flags_include_all IS NULL OR (COALESCE(s.dq_flags, 0) & p_dq_flags_include_all) = p_dq_flags_include_all)
      AND (p_dq_flags_exclude IS NULL OR (COALESCE(s.dq_flags, 0) & p_dq_flags_exclude) = 0)
      AND (
        NOT v_list_filter_active
        OR (v_list_ids_mode = 'any' AND t.object_id IN (
            SELECT olm.object_id FROM object_list_members olm WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
        OR (v_list_ids_mode = 'all' AND (
            SELECT COUNT(DISTINCT olm.list_id) FROM object_list_members olm
            WHERE olm.object_id = t.object_id AND olm.list_id = ANY(p_list_ids)
        ) = (SELECT COUNT(DISTINCT __list_id) FROM unnest(p_list_ids) __list_id))
        OR (v_list_ids_mode = 'none' AND (t.object_id IS NULL OR t.object_id NOT IN (
            SELECT olm.object_id FROM object_list_members olm WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        )))
      )
      AND (p_search IS NULL OR s.spectrum_id IN (SELECT __s.spectrum_id FROM public.spectra __s WHERE __s.search_text ILIKE '%' || p_search || '%'))
      AND (
        p_inspected_only IS NULL
        OR (p_inspected_only = TRUE AND o.redshift_quality > 0)
        OR (p_inspected_only = FALSE AND COALESCE(o.redshift_quality, 0) = 0)
      )
      AND (
        p_needs_review IS NULL
          -- P3: the maintained badge flag (docs/design-needs-review.md), indexed
          OR o.needs_review = p_needs_review
      )
      AND (p_has_photometry IS NULL OR o.has_photometry = p_has_photometry)
      AND (
        NOT v_comment_search_active
        -- Uncorrelated semijoin: build the set of matching target_ids ONCE
        -- (trgm/seq scan over the tiny comments table) instead of re-probing
        -- comments per outer row. Correlated EXISTS-inside-OR can't be pulled
        -- up and re-executes per spectrum -> timeouts on broad access. See the
        -- objects path below for the object-level analogue.
        OR t.target_id IN (
          SELECT c.target_id FROM comments c
          WHERE c.target_id IS NOT NULL
            AND c.is_deleted = false
            AND c.content ILIKE '%' || p_comment_search || '%'
            AND (
              p_comment_search_scope = 'everyone'
              OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
            )
        )
      )
      AND (
        NOT v_coord_search_active OR p_measurements_display_only
        OR (
          -- #527: RA box widened by 1/cos(dec); a cone that reaches a pole spans
          -- every RA, so the RA bound is dropped there (the box is only the index
          -- pre-filter; the Haversine cut below decides membership either way).
          (ABS(p_coord_dec) + p_radius_degrees >= 90
           OR t.ra BETWEEN (p_coord_ra - p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6))
                      AND (p_coord_ra + p_radius_degrees / GREATEST(COS(RADIANS(p_coord_dec)), 1e-6)))
          AND t.dec BETWEEN (p_coord_dec - p_radius_degrees) AND (p_coord_dec + p_radius_degrees)
        )
      )
  ),
  distance_filtered AS NOT MATERIALIZED (
    SELECT fs.*
    FROM filtered_spectra fs
    WHERE NOT v_coord_search_active OR p_measurements_display_only OR fs.distance <= p_radius_degrees
  ),
  -- T2-F: one row = one candidate plus its sort key, materialized in exactly
  -- one of two typed slots. The ORDER BY, the keyset predicate and the
  -- returned next-cursor all read these two columns, so they cannot drift
  -- apart. p_sort_column is a constant under force_custom_plan, so each CASE
  -- folds to the single referenced column at plan time.
  keyed AS (
    SELECT df.*,
      CASE p_sort_column
        WHEN 'target_name' THEN df.target_name
        WHEN 'spectrum_name' THEN df.spectrum_name
        WHEN 'field' THEN df.field
        WHEN 'observation' THEN df.observation
        WHEN 'program_slug' THEN df.program_slug
        WHEN 'grating' THEN df.grating
      END AS sort_text,
      CASE p_sort_column
        WHEN 'distance' THEN df.distance::double precision
        WHEN 'ra' THEN df.ra::double precision
        WHEN 'dec' THEN df."dec"::double precision
        WHEN 'redshift' THEN df.redshift::double precision
        WHEN 'redshift_quality' THEN df.redshift_quality::double precision
        WHEN 'redshift_auto' THEN df.redshift_auto::double precision
        WHEN 'signal_to_noise' THEN df.signal_to_noise::double precision
        WHEN 'exposure_time' THEN df.exposure_time::double precision
        WHEN 'line_snr' THEN df.line_snr
        WHEN 'band_mag' THEN df.band_mag
        WHEN 'band_snr' THEN df.band_snr
        -- 'line_snr:<line>' / 'band_mag:<band>' / 'band_snr:<band>' (phase 3c)
        ELSE CASE
          WHEN p_sort_column LIKE 'line_snr:%' THEN (df.line_columns -> split_part(p_sort_column, ':', 2) ->> 'snr')::double precision
          WHEN p_sort_column LIKE 'band_mag:%' THEN (df.band_columns -> split_part(p_sort_column, ':', 2) ->> 'mag')::double precision
          WHEN p_sort_column LIKE 'band_snr:%' THEN (df.band_columns -> split_part(p_sort_column, ':', 2) ->> 'snr')::double precision
        END
      END AS sort_num
    FROM distance_filtered df
  ),
  -- One row past the page (p_page_size + 1) so has_more is exact; the final
  -- SELECT drops it and the cursor is taken from row p_page_size.
  page_rows AS (
    SELECT *, ROW_NUMBER() OVER () as row_num
    FROM (
      SELECT * FROM keyed k
      WHERE
        NOT v_keyset_active
        -- Keyset: rows strictly after the cursor in (sort key <dir> NULLS
        -- LAST, target_name, grating, spectrum_name) order. With a non-NULL cursor
        -- value that is every row whose key sorts after it plus the whole NULL
        -- tail; with a NULL cursor value (the walk is inside the tail) only
        -- NULL-keyed rows past the tiebreak. Equal keys fall through to the
        -- row-value tiebreak comparison.
        OR (
          CASE WHEN v_sort_is_text THEN
            (p_after_sort_text IS NOT NULL AND (
                 (p_sort_direction = 'asc'  AND k.sort_text > p_after_sort_text)
              OR (p_sort_direction = 'desc' AND k.sort_text < p_after_sort_text)
              OR k.sort_text IS NULL))
            OR (k.sort_text IS NOT DISTINCT FROM p_after_sort_text
                AND (k.target_name, k.grating, k.spectrum_name) > (p_after_tiebreak[1], p_after_tiebreak[2], p_after_tiebreak[3]))
          ELSE
            (p_after_sort_num IS NOT NULL AND (
                 (p_sort_direction = 'asc'  AND k.sort_num > p_after_sort_num)
              OR (p_sort_direction = 'desc' AND k.sort_num < p_after_sort_num)
              OR k.sort_num IS NULL))
            OR (k.sort_num IS NOT DISTINCT FROM p_after_sort_num
                AND (k.target_name, k.grating, k.spectrum_name) > (p_after_tiebreak[1], p_after_tiebreak[2], p_after_tiebreak[3]))
          END
        )
      -- Exactly one of the four key terms is live for a given call (the other
      -- three are constant NULL); the tail makes the order total. spectrum_name
      -- was added to the tail in T2-F — (target_name, grating) alone is not
      -- unique (one grating can pair with several filters), which a keyset
      -- cursor cannot tolerate.
      ORDER BY
        CASE WHEN p_sort_direction = 'asc'  THEN k.sort_text END ASC  NULLS LAST,
        CASE WHEN p_sort_direction = 'desc' THEN k.sort_text END DESC NULLS LAST,
        CASE WHEN p_sort_direction = 'asc'  THEN k.sort_num  END ASC  NULLS LAST,
        CASE WHEN p_sort_direction = 'desc' THEN k.sort_num  END DESC NULLS LAST,
        k.target_name ASC, k.grating ASC, k.spectrum_name ASC
      LIMIT p_page_size + 1 OFFSET v_offset
    ) sorted_page
  ),
  -- The row the next cursor is built from: the page's last row, and only when
  -- an overflow row proved there is a next page.
  cursor_row AS (
    SELECT pr.sort_text, pr.sort_num, pr.target_name, pr.grating, pr.spectrum_name
    FROM page_rows pr
    WHERE pr.row_num = p_page_size
      AND EXISTS (SELECT 1 FROM page_rows x WHERE x.row_num > p_page_size)
  )
  SELECT
    COALESCE(jsonb_agg(jsonb_build_object(
      'target_id', r.tgt_db_id,
      'target_name', r.target_name,
      'parent_object_name', r.parent_object_name,
      'program_slug', r.program_slug,
      'program_name', pr.program_name,
      'field', r.field,
      'observation', r.observation,
      'ra', r.ra,
      'dec', r.dec,
      -- Phase D: redshift fields are object-level reads
      'redshift', r.redshift,
      'redshift_inspected', r.redshift_inspected,
      'redshift_quality', r.redshift_quality,
      'last_inspected_at', r.last_inspected_at,
      'last_inspected_by', r.last_inspected_by,
      'max_snr', r.max_snr,
      'max_exposure_time', r.max_exposure_time,
      'line_snr', r.line_snr,
      'band_mag', r.band_mag,
      'band_snr', r.band_snr,
      'line_columns', r.line_columns,
      'band_columns', r.band_columns,
      'created_at', r.created_at,
      'updated_at', r.updated_at,
      'distance', CASE WHEN v_coord_search_active THEN r.distance ELSE NULL END,
      'spectra', jsonb_build_array(jsonb_build_object(
        'spectrum_id', r.spectrum_pk,
        'spectrum_name', r.spectrum_name,
        'target_name', r.target_name,
        'grating', r.grating,
        'filter', r.filter,
        'fits_path', r.fits_path,
        'signal_to_noise', r.signal_to_noise,
        'exposure_time', r.exposure_time,
        -- Phase D: per-spectrum auto-z and DQ
        'redshift_auto', r.redshift_auto,
        'dq_flags', r.dq_flags,
        'file_hash', r.file_hash,
        'file_size', r.file_size,
        'thumbnail_svg_fnu', sth.thumbnail_svg_fnu,
        'thumbnail_svg_flambda', sth.thumbnail_svg_flambda
      ))
    ) ORDER BY r.row_num), '[]'::jsonb),
    CASE WHEN p_include_count THEN (SELECT COUNT(*) FROM distance_filtered) ELSE -1::BIGINT END,
    p_page,
    p_page_size,
    EXISTS (SELECT 1 FROM page_rows x WHERE x.row_num > p_page_size),
    (SELECT cr.sort_text FROM cursor_row cr),
    (SELECT cr.sort_num FROM cursor_row cr),
    (SELECT ARRAY[cr.target_name, cr.grating, cr.spectrum_name] FROM cursor_row cr)
  FROM page_rows r
  LEFT JOIN programs pr ON pr.program_slug = r.program_slug
  -- Thumbnails only for the page, only when asked (constant-false join
  -- condition otherwise, which the planner drops).
  LEFT JOIN public.spectra sth ON p_include_thumbnails AND sth.spectrum_id = r.spectrum_pk
  -- Drop the has_more overflow row.
  WHERE r.row_num <= p_page_size;
END;
$function$;

REVOKE ALL
  ON FUNCTION
    "public"."get_filtered_spectra_paginated"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision,
    double precision,
    double precision,
    integer,
    integer,
    integer,
    integer[],
    text,
    text,
    boolean,
    boolean,
    boolean,
    text,
    text,
    uuid,
    double precision,
    double precision,
    double precision,
    text,
    text,
    integer,
    integer,
    boolean,
    boolean,
    text,
    double precision,
    double precision,
    boolean, text, double precision, double precision, double precision, double precision, boolean, text, double precision, text[], integer[], jsonb, jsonb, boolean)
  FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.get_line_fits_for_sync (
  p_program_slugs       text[],
  p_updated_since       timestamp with time zone DEFAULT NULL::timestamp WITH time zone,
  p_limit               integer                  DEFAULT 1000,
  p_include_unpublished boolean                  DEFAULT false,
  p_include_counts      boolean                  DEFAULT true,
  p_after_id            integer                  DEFAULT NULL::integer
)
  RETURNS TABLE (
    line_fit_records jsonb,
    total_count      bigint
  )
  LANGUAGE plpgsql
  STABLE
  SET plan_cache_mode TO 'force_custom_plan'
  SET statement_timeout TO '120s'
  AS $function$
BEGIN
  RETURN QUERY
  WITH matched AS (
    SELECT f.spectrum_id, s.target_name, f.grating, f.program_slug, f.observation,
           s.spectrum_name AS spectrum_name, t.field, o.object_name AS current_object_name,
           f.z_used, f.z_source, f.z_quality, f.fit_object_name, f.object_version,
           f.z_fit, f.z_fit_err, f.dv, f.dv_err, f.sigma_v, f.sigma_v_err, f.kin_source,
           f.n_lines, f.n_detected, f.n_broad, f.chi2, f.dof,
           public.lines_jsonb_of(f.spectrum_id) AS lines,
           f.fit_version, f.cfpipe_version, f.f_lsf, f.spectrum_hash, f.fitted_at,
           f.created_at, f.updated_at,
           -- The record's sync timestamp: the latest of the fit row and the two
           -- parent rows its staleness flags derive from, so the client's
           -- incremental cursor (max local updated_at) advances past a
           -- re-inspection or redeploy instead of re-sending the row forever.
           GREATEST(f.updated_at, s.updated_at, o.updated_at) AS effective_updated_at,
           -- staleness vs the live inspection state: the same two functions
           -- the line_fits_status view calls, so the mirrored record
           -- and the ledger cannot disagree.
           (o.object_id IS NOT NULL AND public.line_fit_stale_redshift(
              o.version, o.redshift_quality, (o.redshift)::double precision,
              f.object_version, f.z_quality, f.z_used)) AS stale_redshift,
           public.line_fit_stale_spectrum(
              s.file_hash, s.science_hash,
              f.spectrum_hash, f.spectrum_science_hash) AS stale_spectrum
    FROM line_fits f
    JOIN spectra s ON s.spectrum_id = f.spectrum_id
    LEFT JOIN targets t ON t.target_name = s.target_name
    LEFT JOIN objects o ON o.object_id = t.object_id
    WHERE f.program_slug = ANY(p_program_slugs)
      -- Hide fits whose parent object was soft-deleted (same guard as
      -- get_spectra_for_sync), so the line catalog never carries a row the
      -- spectra / objects streams hide.
      AND (o.object_id IS NULL OR o.is_active = true)
      AND (p_include_unpublished OR s.deploy_status = 'published')
      -- Incremental: stale_redshift / stale_spectrum are derived from the
      -- parent rows, so a re-inspected object or a redeployed spectrum must
      -- re-send the fit even though the fit row itself did not change.
      AND (p_updated_since IS NULL
           OR f.updated_at > p_updated_since
           OR s.updated_at > p_updated_since
           OR o.updated_at > p_updated_since)
      AND (p_after_id IS NULL OR f.spectrum_id > p_after_id)
    ORDER BY f.spectrum_id
    LIMIT p_limit
  ),
  total AS (
    SELECT COUNT(*) AS cnt
    FROM line_fits f
    JOIN spectra s ON s.spectrum_id = f.spectrum_id
    LEFT JOIN targets t ON t.target_name = s.target_name
    LEFT JOIN objects o ON o.object_id = t.object_id
    WHERE p_include_counts
      AND f.program_slug = ANY(p_program_slugs)
      AND (o.object_id IS NULL OR o.is_active = true)
      AND (p_include_unpublished OR s.deploy_status = 'published')
      AND (p_updated_since IS NULL
           OR f.updated_at > p_updated_since
           OR s.updated_at > p_updated_since
           OR o.updated_at > p_updated_since)
  )
  SELECT
    COALESCE(jsonb_agg(
      jsonb_build_object(
        'spectrum_id', m.spectrum_id,
        'spectrum_name', m.spectrum_name,
        'target_name', m.target_name,
        'grating', m.grating,
        'program_slug', m.program_slug,
        'observation', m.observation,
        'field', m.field,
        'current_object_name', m.current_object_name,
        'z_used', m.z_used,
        'z_source', m.z_source,
        'z_quality', m.z_quality,
        'fit_object_name', m.fit_object_name,
        'object_version', m.object_version,
        'z_fit', m.z_fit,
        'z_fit_err', m.z_fit_err,
        'dv', m.dv,
        'dv_err', m.dv_err,
        'sigma_v', m.sigma_v,
        'sigma_v_err', m.sigma_v_err,
        'kin_source', m.kin_source,
        'n_lines', m.n_lines,
        'n_detected', m.n_detected,
        'n_broad', m.n_broad,
        'chi2', m.chi2,
        'dof', m.dof,
        'lines', m.lines,
        'fit_version', m.fit_version,
        'cfpipe_version', m.cfpipe_version,
        'f_lsf', m.f_lsf,
        'spectrum_hash', m.spectrum_hash,
        'fitted_at', m.fitted_at,
        'stale_redshift', m.stale_redshift,
        'stale_spectrum', m.stale_spectrum,
        'created_at', m.created_at,
        'fit_updated_at', m.updated_at,
        'updated_at', m.effective_updated_at
      ) ORDER BY m.spectrum_id
    ), '[]'::jsonb) AS line_fit_records,
    (SELECT cnt FROM total) AS total_count
  FROM matched m;
END;
$function$;

CREATE OR REPLACE FUNCTION public.get_lists_for_sync (
  p_user_id             uuid    DEFAULT NULL::uuid,
  p_include_unpublished boolean DEFAULT false
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  AS $function$
BEGIN
  RETURN COALESCE(
    (SELECT jsonb_agg(jsonb_build_object(
      'id', ol.id,
      'slug', ol.slug,
      'name', ol.name,
      'description', ol.description,
      'visibility', ol.visibility,
      'is_system', ol.is_system,
      'created_by', ol.created_by,
      'created_at', ol.created_at,
      'updated_at', ol.updated_at,
      -- B1: count only members whose object has a published spectrum (unlinked
      -- coordinate-keyed members, object_id IS NULL, still count). Fail-closed.
      'member_count', (
        SELECT COUNT(*) FROM object_list_members olm
        LEFT JOIN objects o ON o.object_id = olm.object_id
        WHERE olm.list_id = ol.id
          AND (p_include_unpublished OR olm.object_id IS NULL OR o.has_published_spectrum)
      )
    ) ORDER BY ol.is_system DESC, ol.name)
    FROM object_lists ol
    WHERE ol.created_by = p_user_id
       OR ol.visibility IN ('public_read', 'public_edit')
       OR ol.id IN (SELECT list_id FROM object_list_shares WHERE user_id = p_user_id)),
    '[]'::jsonb
  );
END;
$function$;

CREATE OR REPLACE FUNCTION public.get_nearby_shutters (
  p_ra            double precision,
  p_dec           double precision,
  p_radius_arcsec double precision DEFAULT 5.0,
  p_field         text             DEFAULT NULL::text
)
  RETURNS TABLE (
    target_name            text,
    source_id              integer,
    ra                     double precision,
    "dec"                  double precision,
    position_angle         double precision,
    shutter_idx            smallint,
    dither_id              smallint,
    shutter_state          text,
    observation            text,
    aperture_name          text,
    aperture_width_arcsec  double precision,
    aperture_height_arcsec double precision
  )
  LANGUAGE sql
  STABLE
  AS $function$
  SELECT s.target_name, s.source_id, s.ra, s.dec,
         s.position_angle, s.shutter_idx, s.dither_id, s.shutter_state, s.observation,
         s.aperture_name, s.aperture_width_arcsec, s.aperture_height_arcsec
  FROM shutters s
  WHERE (p_field IS NULL OR s.field = p_field)
    AND s.ra BETWEEN p_ra - p_radius_arcsec / 3600.0 / COS(RADIANS(p_dec))
                        AND p_ra + p_radius_arcsec / 3600.0 / COS(RADIANS(p_dec))
    AND s.dec BETWEEN p_dec - p_radius_arcsec / 3600.0
                         AND p_dec + p_radius_arcsec / 3600.0;
$function$;

REVOKE ALL ON FUNCTION "public"."get_nearby_shutters"(double precision, double precision, double precision, text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.get_nircam_field_summary (
  p_field text
)
  RETURNS TABLE (
    field                 text,
    display_name          text,
    center_ra             double precision,
    center_dec            double precision,
    coverage_area_arcmin2 double precision,
    coverage_area_deg2    double precision,
    filters               text[],
    tiles                 text[],
    pixel_scales          text[],
    extensions            text[],
    epochs                text[],
    n_files               bigint,
    total_bytes           bigint,
    last_updated          timestamp without time zone,
    layout_key            text,
    instruments           text[],
    coverage              jsonb
  )
  LANGUAGE sql
  STABLE
  SET search_path TO 'public'
  AS $function$
  SELECT
    ni.field,
    COALESCE(f.display_name, upper(ni.field)) AS display_name,
    f.center_ra,
    f.center_dec,
    f.coverage_area_arcmin2,
    f.coverage_area_deg2,
    array_agg(DISTINCT ni.filter ORDER BY ni.filter)           AS filters,
    array_agg(DISTINCT ni.tile ORDER BY ni.tile)               AS tiles,
    array_agg(DISTINCT ni.pixel_scale ORDER BY ni.pixel_scale) AS pixel_scales,
    array_agg(DISTINCT ni.extension ORDER BY ni.extension)     AS extensions,
    array_agg(DISTINCT ni.epoch ORDER BY ni.epoch)             AS epochs,
    COUNT(*)::bigint                       AS n_files,
    COALESCE(SUM(ni.file_size), 0)::bigint AS total_bytes,
    MAX(ni.created_at)                     AS last_updated,
    (SELECT so.storage_key FROM storage_objects so
         WHERE so.product_type IN ('nircam_layout', 'miri_layout', 'acswfc_layout', 'wfc3ir_layout')
           AND so.field = ni.field
           AND so.status = 'active'
         ORDER BY array_position(ARRAY['nircam_layout', 'miri_layout', 'acswfc_layout', 'wfc3ir_layout'], so.product_type)
         LIMIT 1)                                    AS layout_key,
    array_agg(DISTINCT ni.instrument ORDER BY ni.instrument)   AS instruments,
    public.field_coverage(f.instrument_coverage, f.coverage_area_arcmin2,
                          f.coverage_area_deg2, f.expmap_pixel_scale_arcsec) AS coverage
  FROM public.mosaics ni
  LEFT JOIN public.fields f ON f.field = ni.field
  WHERE ni.field = p_field
  GROUP BY ni.field, f.display_name, f.center_ra, f.center_dec,
           f.coverage_area_arcmin2, f.coverage_area_deg2,
           f.instrument_coverage, f.expmap_pixel_scale_arcsec;
$function$;

CREATE OR REPLACE FUNCTION public.get_nircam_fields()
  RETURNS TABLE (
    field                 text,
    display_name          text,
    center_ra             double precision,
    center_dec            double precision,
    coverage_area_arcmin2 double precision,
    coverage_area_deg2    double precision,
    n_filters             integer,
    n_tiles               integer,
    n_files               bigint,
    total_bytes           bigint,
    last_updated          timestamp without time zone,
    layout_key            text,
    instruments           text[],
    coverage              jsonb
  )
  LANGUAGE sql
  STABLE
  SET search_path TO 'public'
  AS $function$
  SELECT
    ni.field,
    COALESCE(f.display_name, upper(ni.field)) AS display_name,
    f.center_ra,
    f.center_dec,
    f.coverage_area_arcmin2,
    f.coverage_area_deg2,
    -- a filter is an (instrument, filter) pair: two instruments may share a name
    COUNT(DISTINCT (ni.instrument, ni.filter))::integer AS n_filters,
    COUNT(DISTINCT ni.tile)::integer   AS n_tiles,
    COUNT(*)::bigint                    AS n_files,
    COALESCE(SUM(ni.file_size), 0)::bigint AS total_bytes,
    MAX(ni.created_at)                  AS last_updated,
    -- the layout plot, from the registry
    (SELECT so.storage_key FROM storage_objects so
         WHERE so.product_type IN ('nircam_layout', 'miri_layout', 'acswfc_layout', 'wfc3ir_layout')
           AND so.field = ni.field
           AND so.status = 'active'
         ORDER BY array_position(ARRAY['nircam_layout', 'miri_layout', 'acswfc_layout', 'wfc3ir_layout'], so.product_type)
         LIMIT 1)                                 AS layout_key,
    array_agg(DISTINCT ni.instrument ORDER BY ni.instrument) AS instruments,
    public.field_coverage(f.instrument_coverage, f.coverage_area_arcmin2,
                          f.coverage_area_deg2, f.expmap_pixel_scale_arcsec) AS coverage
  FROM public.mosaics ni
  LEFT JOIN public.fields f ON f.field = ni.field
  GROUP BY ni.field, f.display_name, f.center_ra, f.center_dec,
           f.coverage_area_arcmin2, f.coverage_area_deg2,
           f.instrument_coverage, f.expmap_pixel_scale_arcsec
  ORDER BY ni.field;
$function$;

CREATE OR REPLACE FUNCTION public.get_objects_for_sync (
  p_program_slugs        text[],
  p_user_id              uuid                     DEFAULT NULL::uuid,
  p_updated_since        timestamp with time zone DEFAULT NULL::timestamp WITH time zone,
  p_limit                integer                  DEFAULT 1000,
  p_include_counts       boolean                  DEFAULT true,
  p_include_unpublished  boolean                  DEFAULT false,
  p_after_object_name    text                     DEFAULT NULL::text,
  p_filter_program_slugs text[]                   DEFAULT NULL::text[]
)
  RETURNS TABLE (
    objects                jsonb,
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
  -- matched is MATERIALIZED so the three aggregate CTEs below each see the
  -- same ~p_limit-row set without re-evaluating the WHERE/ORDER/LIMIT.
  WITH matched AS MATERIALIZED (
    SELECT o.object_id, o.object_name, o.field, o.ra, o.dec,
           o.n_targets, o.n_spectra, o.programs, o.gratings,
           o.max_snr, o.max_exposure_time,
           o.redshift, o.redshift_quality,
           o.redshift_inspected, o.redshift_auto,
           o.inspected_used_auto,
           o.last_inspected_at, o.last_inspected_by,
           o.last_data_change_at, o.needs_review,
           o.version, o.is_active,
           o.has_photometry, o.photo_z, o.photo_z_err_lo, o.photo_z_err_hi,
           o.created_at, o.updated_at
    FROM objects o
    WHERE o.programs && p_program_slugs
      -- Phase D: hide soft-deleted objects from sync. Reactivation rewrites
      -- updated_at, so re-activated rows get re-synced naturally on next pull.
      AND o.is_active = true
      -- B1: drop objects with no published spectrum (fail-closed).
      AND (p_include_unpublished OR o.has_published_spectrum)
      AND (p_updated_since IS NULL OR o.updated_at > p_updated_since)
      -- Keyset (#103): seek past the previous page's last object_name. object_name
      -- is UNIQUE, so a strict > needs no (sort_col, id) tiebreaker. Any future
      -- change to this ORDER BY must keep the ordering column UNIQUE (or switch
      -- to a row-value cursor) or keyset will skip/duplicate rows.
      AND (p_after_object_name IS NULL OR o.object_name > p_after_object_name)
      AND (p_filter_program_slugs IS NULL
           OR o.programs && p_filter_program_slugs
           OR o.object_id IN (
             SELECT olm.object_id
             FROM object_list_members olm
             JOIN object_lists ol ON ol.id = olm.list_id
             WHERE ol.visibility NOT IN ('public_read', 'public_edit')
               AND (ol.created_by = p_user_id
                    OR ol.id IN (SELECT list_id FROM object_list_shares
                                 WHERE user_id = p_user_id))))
    ORDER BY o.object_name
    LIMIT p_limit
  ),
  -- One pass over the page's members (#569 follow-up). Every target of every
  -- page object, flagged with the two scopes the aggregates below need; the
  -- spectra join rides on it. Replaces a per-row LATERAL
  -- object_scoped_aggregates() call (~24 buffer probes per object, ~1.6 s per
  -- 5000-row page on production) plus two separate targets x spectra scans.
  page_members AS MATERIALIZED (
    SELECT t.object_id, t.target_name, t.program_slug,
           -- member_target_names / spectra payload scope: accessible programs.
           t.program_slug = ANY(p_program_slugs) AS in_programs,
           -- object_scoped_aggregates' recompute scope (its CTE m): accessible
           -- programs AND, B1, a target that contributes a published spectrum.
           (t.program_slug = ANY(p_program_slugs)
            AND (p_include_unpublished OR t.has_published_spectrum)) AS in_scope
    FROM targets t
    WHERE t.object_id IN (SELECT m.object_id FROM matched m)
  ),
  member_spectra AS MATERIALIZED (
    SELECT pm.object_id, pm.in_programs, pm.in_scope,
           s.spectrum_id, s.target_name, s.grating, s.filter, s.signal_to_noise, s.exposure_time,
           s.redshift_auto, s.dq_flags, s.deploy_status,
           (p_include_unpublished OR s.deploy_status = 'published') AS visible
    FROM page_members pm
    JOIN spectra s ON s.target_name = pm.target_name
  ),
  member_targets_agg AS (
    SELECT pm.object_id,
           jsonb_agg(pm.target_name ORDER BY pm.target_name) AS target_names
    FROM page_members pm
    WHERE pm.in_programs
    GROUP BY pm.object_id
  ),
  -- Phase D: per-spectrum payload (per design doc) so the Python client
  -- can render redshift_auto and dq_flags per grating without a second
  -- round-trip.
  spectra_agg AS (
    SELECT ms.object_id,
           jsonb_agg(jsonb_build_object(
             'spectrum_id', ms.spectrum_id,
             'target_name', ms.target_name,
             'grating', ms.grating,
             'filter', ms.filter,
             'signal_to_noise', ms.signal_to_noise,
             'exposure_time', ms.exposure_time,
             'redshift_auto', ms.redshift_auto,
             'dq_flags', ms.dq_flags
           ) ORDER BY ms.target_name, ms.grating) AS spectra
    FROM member_spectra ms
    WHERE ms.in_programs AND ms.visible
    GROUP BY ms.object_id
  ),
  -- Set-based object_scoped_aggregates() for the page: the same fast path and
  -- recompute, per object. Keep in step with that function.
  scope_targets AS (
    SELECT pm.object_id,
           array_agg(DISTINCT pm.program_slug ORDER BY pm.program_slug) AS programs,
           COUNT(*)::integer AS n_targets
    FROM page_members pm
    WHERE pm.in_scope
    GROUP BY pm.object_id
  ),
  scope_spectra AS (
    SELECT ms.object_id,
           -- Fast-path probes, over ALL member spectra (any program): no
           -- non-published spectrum, and a visible count matching stored
           -- n_spectra. This RPC runs RLS-free, so the count probe is
           -- trivially true here, as it is for the helper's RLS-free callers.
           bool_or(ms.deploy_status <> 'published') AS has_unpublished,
           COUNT(*)::integer AS n_all,
           -- Recompute (the helper's CTE sp): visible spectra of in-scope targets.
           array_agg(DISTINCT ms.grating ORDER BY ms.grating)
             FILTER (WHERE ms.in_scope AND ms.visible AND ms.grating IS NOT NULL) AS gratings,
           (COUNT(*) FILTER (WHERE ms.in_scope AND ms.visible))::integer AS n_spectra,
           MAX(ms.signal_to_noise) FILTER (WHERE ms.in_scope AND ms.visible) AS max_snr,
           MAX(ms.exposure_time) FILTER (WHERE ms.in_scope AND ms.visible) AS max_exposure_time
    FROM member_spectra ms
    GROUP BY ms.object_id
  ),
  scoped_aggs AS (
    SELECT m.object_id,
           -- The helper's `stored` branch condition; a NULL (e.g. a NULL
           -- stored n_spectra) falls through to the recompute, as there.
           COALESCE(NOT p_include_unpublished
                    AND m.programs <@ p_program_slugs
                    AND NOT COALESCE(ss.has_unpublished, false)
                    AND m.n_spectra = COALESCE(ss.n_all, 0), false) AS use_stored,
           st.programs AS r_programs, st.n_targets AS r_n_targets,
           ss.gratings AS r_gratings, ss.n_spectra AS r_n_spectra,
           ss.max_snr AS r_max_snr, ss.max_exposure_time AS r_max_exposure_time
    FROM matched m
    LEFT JOIN scope_targets st ON st.object_id = m.object_id
    LEFT JOIN scope_spectra ss ON ss.object_id = m.object_id
  ),
  lists_agg AS (
    SELECT olm.object_id,
           jsonb_agg(ol.slug ORDER BY ol.slug) AS list_slugs
    FROM object_list_members olm
    JOIN object_lists ol ON ol.id = olm.list_id
    WHERE olm.object_id IN (SELECT m.object_id FROM matched m)
      AND (ol.created_by = p_user_id
           OR ol.visibility IN ('public_read', 'public_edit')
           OR ol.id IN (SELECT list_id FROM object_list_shares WHERE user_id = p_user_id))
    GROUP BY olm.object_id
  ),
  -- Count CTEs are gated on p_include_counts; when FALSE the planner
  -- collapses them to One-Time Filter: false and skips the scan.
  total AS (
    SELECT COUNT(*) AS cnt
    FROM objects o
    WHERE p_include_counts
      AND o.programs && p_program_slugs
      AND o.is_active = true
      AND (p_include_unpublished OR o.has_published_spectrum)
      AND (p_updated_since IS NULL OR o.updated_at > p_updated_since)
  ),
  accessible AS (
    SELECT COUNT(*) AS cnt
    FROM objects o
    WHERE p_include_counts
      AND o.programs && p_program_slugs
      AND o.is_active = true
      AND (p_include_unpublished OR o.has_published_spectrum)
  ),
  -- Tombstones: on the first incremental page (p_updated_since set, no
  -- cursor), the ids of in-scope objects that changed since the cursor and are
  -- no longer visible to this caller -- soft-deleted (is_active = false;
  -- apply_object_reconciliation stamps updated_at) or, for non-admins, left without a
  -- published spectrum (recompute_has_published_spectrum stamps updated_at on
  -- the flip). The client deletes them locally, so an incremental sync no
  -- longer leaves ghosts that force the next pull into a full resync. Only the
  -- integer ids travel: nothing about an unpublished object is disclosed, and
  -- an id the client never mirrored deletes nothing.
  deleted AS (
    SELECT COALESCE(array_agg(o.object_id ORDER BY o.object_id), '{}'::INTEGER[]) AS ids
    FROM objects o
    WHERE p_updated_since IS NOT NULL
      AND p_after_object_name IS NULL
      AND o.programs && p_program_slugs
      AND o.updated_at > p_updated_since
      AND NOT (o.is_active AND (p_include_unpublished OR o.has_published_spectrum))
  )
  SELECT
    COALESCE(jsonb_agg(
      jsonb_build_object(
        'object_id', m.object_id,
        'object_name', m.object_name,
        'field', m.field,
        'ra', m.ra,
        'dec', m.dec,
        -- Aggregates scoped to the caller's accessible programs so a sync that
        -- pulls a mixed-program object doesn't leak proprietary member metadata
        -- into the Python catalog. Same semantics as object_scoped_aggregates(),
        -- computed per page in scoped_aggs.
        'n_targets', CASE WHEN sa.use_stored THEN m.n_targets ELSE COALESCE(sa.r_n_targets, 0) END,
        'n_spectra', CASE WHEN sa.use_stored THEN m.n_spectra ELSE COALESCE(sa.r_n_spectra, 0) END,
        'programs', CASE WHEN sa.use_stored THEN m.programs ELSE COALESCE(sa.r_programs, '{}') END,
        'gratings', CASE WHEN sa.use_stored THEN m.gratings ELSE COALESCE(sa.r_gratings, '{}') END,
        'max_snr', CASE WHEN sa.use_stored THEN m.max_snr ELSE sa.r_max_snr END,
        'max_exposure_time', CASE WHEN sa.use_stored THEN m.max_exposure_time ELSE sa.r_max_exposure_time END,
        'redshift', m.redshift,
        'redshift_quality', m.redshift_quality,
        'redshift_inspected', m.redshift_inspected,
        'redshift_auto', m.redshift_auto,
        'inspected_used_auto', m.inspected_used_auto,
        'last_inspected_at', m.last_inspected_at,
        'last_inspected_by', m.last_inspected_by,
        'last_data_change_at', m.last_data_change_at,
        'needs_review', m.needs_review,
        'version', m.version,
        'is_active', m.is_active,
        'has_photometry', m.has_photometry,
        'photo_z', m.photo_z,
        'photo_z_err_lo', m.photo_z_err_lo,
        'photo_z_err_hi', m.photo_z_err_hi,
        'created_at', m.created_at,
        'updated_at', m.updated_at,
        'member_target_names', COALESCE(mt.target_names, '[]'::jsonb),
        'spectra',           COALESCE(sp.spectra,    '[]'::jsonb),
        'lists',             COALESCE(la.list_slugs, '[]'::jsonb)
      )
      -- Keyset (#103): the client uses the LAST element's object_name as the next
      -- page's cursor, so the page array MUST be in object_name order. matched is
      -- ORDER BY object_name, but the LEFT JOINs below can reorder it, so pin the
      -- aggregate order explicitly.
      ORDER BY m.object_name
    ), '[]'::jsonb),
    COALESCE((SELECT cnt FROM total), 0)::BIGINT,
    COALESCE((SELECT cnt FROM accessible), 0)::BIGINT,
    (SELECT d.ids FROM deleted d)
  FROM matched m
  LEFT JOIN member_targets_agg mt ON mt.object_id = m.object_id
  LEFT JOIN spectra_agg         sp ON sp.object_id = m.object_id
  LEFT JOIN lists_agg           la ON la.object_id = m.object_id
  JOIN scoped_aggs              sa ON sa.object_id = m.object_id;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."get_objects_for_sync"(text[], uuid, timestamp WITH time zone, integer, boolean, boolean, text, text[]) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.get_objects_near (
  p_ra                  double precision,
  p_dec                 double precision,
  p_radius_degrees      double precision,
  p_program_slugs       text[],
  p_limit               integer          DEFAULT 10,
  p_exclude_object_name text             DEFAULT NULL::text,
  p_include_unpublished boolean          DEFAULT false
)
  RETURNS TABLE (
    object_id        integer,
    object_name      text,
    field            text,
    ra               double precision,
    "dec"            double precision,
    redshift         double precision,
    redshift_quality integer,
    gratings         text[],
    n_spectra        integer,
    distance         double precision
  )
  LANGUAGE sql
  STABLE
  AS $function$
  WITH near AS (
    SELECT o.object_id, o.object_name, o.field, o.ra, o.dec,
           o.redshift::DOUBLE PRECISION AS redshift, o.redshift_quality,
           2 * DEGREES(ASIN(SQRT(
             POWER(SIN(RADIANS(o.dec - p_dec) / 2), 2) +
             COS(RADIANS(p_dec)) * COS(RADIANS(o.dec)) *
             POWER(SIN(RADIANS(o.ra - p_ra) / 2), 2)
           ))) AS distance
    FROM public.objects o
    WHERE o.programs && p_program_slugs
      AND o.is_active = true
      AND (p_include_unpublished OR o.has_published_spectrum)
      AND o.dec BETWEEN p_dec - p_radius_degrees AND p_dec + p_radius_degrees
      AND o.ra BETWEEN p_ra - p_radius_degrees / GREATEST(COS(RADIANS(p_dec)), 1e-6)
                   AND p_ra + p_radius_degrees / GREATEST(COS(RADIANS(p_dec)), 1e-6)
      AND 2 * DEGREES(ASIN(SQRT(
            POWER(SIN(RADIANS(o.dec - p_dec) / 2), 2) +
            COS(RADIANS(p_dec)) * COS(RADIANS(o.dec)) *
            POWER(SIN(RADIANS(o.ra - p_ra) / 2), 2)
          ))) <= p_radius_degrees
      AND (p_exclude_object_name IS NULL OR o.object_name <> p_exclude_object_name)
    ORDER BY distance ASC, o.object_name ASC
    LIMIT LEAST(GREATEST(COALESCE(p_limit, 10), 1), 100)
  )
  SELECT n.object_id, n.object_name, n.field, n.ra, n.dec, n.redshift, n.redshift_quality,
         COALESCE(sa.gratings, '{}'::TEXT[]) AS gratings,
         COALESCE(sa.n_spectra, 0) AS n_spectra,
         n.distance
  FROM near n
  LEFT JOIN LATERAL public.object_scoped_aggregates(n.object_id, p_program_slugs, p_include_unpublished) sa ON true
  ORDER BY n.distance ASC, n.object_name ASC;
$function$;

REVOKE ALL ON FUNCTION "public"."get_objects_near"(double precision, double precision, double precision, text[], integer, text, boolean) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.get_observation_manifest (
  p_obs_name            text,
  p_program_slugs       text[],
  p_include_unpublished boolean DEFAULT false
)
  RETURNS TABLE (
    spectrum_id     integer,
    spectrum_name   text,
    target_name     text,
    grating         text,
    fits_path       text,
    file_hash       text,
    file_size       bigint,
    signal_to_noise double precision,
    cfpipe_version  text
  )
  LANGUAGE plpgsql
  STABLE
  AS $function$
BEGIN
  RETURN QUERY
  SELECT s.spectrum_id, s.spectrum_name, s.target_name, s.grating, s.fits_path, s.file_hash, s.file_size,
         s.signal_to_noise, s.cfpipe_version
  FROM public.spectra s
  JOIN public.targets t ON t.target_name = s.target_name
  WHERE t.observation = p_obs_name AND t.program_slug = ANY(p_program_slugs)
    -- B1: fail-closed; admin sync passes p_include_unpublished => true.
    AND (p_include_unpublished OR s.deploy_status = 'published')
  ORDER BY s.spectrum_name;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."get_observation_manifest"(text, text[], boolean) FROM PUBLIC, "anon";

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
    jwst_version          text,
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
      mv.crds_context, mv.cfpipe_version, mv.jwst_version,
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
    full_dep.jwst_version,
    full_dep.reduced_at, full_dep.deployed_at,
    CASE WHEN v_link THEN NULL ELSE full_dep.deployed_by_username END,
    CASE WHEN v_link THEN NULL ELSE full_dep.deployed_by_full_name END,
    COALESCE(patches.n_patches, 0)::integer AS n_patches_since_full,
    patches.last_patch_at
  FROM stats s
  LEFT JOIN observations o ON o.observation = s.observation
  -- Provenance: the newest full deployment.
  LEFT JOIN LATERAL (
    SELECT d.crds_context, d.cfpipe_version, d.jwst_version,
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
    jwst_version          text,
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
      mv.crds_context, mv.cfpipe_version, mv.jwst_version,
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
    full_dep.jwst_version,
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
    SELECT d.crds_context, d.cfpipe_version, d.jwst_version,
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

CREATE OR REPLACE FUNCTION public.get_photometry_for_sync (
  p_program_slugs       text[],
  p_updated_since       timestamp with time zone DEFAULT NULL::timestamp WITH time zone,
  p_limit               integer                  DEFAULT 1000,
  p_include_unpublished boolean                  DEFAULT false,
  p_include_counts      boolean                  DEFAULT true,
  p_after_id            integer                  DEFAULT NULL::integer
)
  RETURNS TABLE (
    photometry_records jsonb,
    total_count        bigint
  )
  LANGUAGE plpgsql
  STABLE
  SET plan_cache_mode TO 'force_custom_plan'
  SET statement_timeout TO '120s'
  AS $function$
BEGIN
  RETURN QUERY
  WITH matched AS (
    SELECT op.match_id, o.object_name, op.field, op.catalog_name, op.catalog_id,
           op.match_distance_arcsec, public.bands_jsonb_of(op.match_id) AS photometry, op.photo_z,
           op.photo_z_err_lo, op.photo_z_err_hi, op.has_pz,
           op.created_at,
           -- Sync timestamp: the later of the row's own and its object's, so a
           -- row re-sent because the object changed advances the client's
           -- cursor (see get_spectra_for_sync).
           GREATEST(op.updated_at, o.updated_at) AS updated_at
    FROM catalog_matches op
    JOIN objects o ON o.object_id = op.object_id
    WHERE o.programs && p_program_slugs
      -- Soft-deleted objects are tombstoned by the objects stream (which
      -- cascades to their photometry locally); their rows must not ride the
      -- object-changed clause below back in.
      AND o.is_active = true
      -- B1: fail-closed publish gate (this RPC always bypasses RLS).
      AND (p_include_unpublished OR o.has_published_spectrum)
      -- Incremental: the row itself, or its object, changed since the cursor.
      -- The object clause is the resurrection path: photometry deleted along
      -- with a tombstoned object (un-published, or soft-deleted) comes back
      -- when the object does -- both flips stamp objects.updated_at -- even
      -- though the photometry row did not change. Mirrors get_line_fits_for_sync.
      AND (p_updated_since IS NULL
           OR op.updated_at > p_updated_since
           OR o.updated_at > p_updated_since)
      -- Keyset (#103): op.match_id is the PK, so a strict > needs no tiebreaker.
      AND (p_after_id IS NULL OR op.match_id > p_after_id)
    ORDER BY op.match_id
    LIMIT p_limit
  ),
  -- Count CTE gated on p_include_counts; when FALSE the planner collapses it to
  -- One-Time Filter: false and skips the scan/join.
  total AS (
    SELECT COUNT(*) AS cnt
    FROM catalog_matches op
    JOIN objects o ON o.object_id = op.object_id
    WHERE p_include_counts
      AND o.programs && p_program_slugs
      AND o.is_active = true
      AND (p_include_unpublished OR o.has_published_spectrum)
      -- Incremental: the row itself, or its object, changed since the cursor.
      -- The object clause is the resurrection path: photometry deleted along
      -- with a tombstoned object (un-published, or soft-deleted) comes back
      -- when the object does -- both flips stamp objects.updated_at -- even
      -- though the photometry row did not change. Mirrors get_line_fits_for_sync.
      AND (p_updated_since IS NULL
           OR op.updated_at > p_updated_since
           OR o.updated_at > p_updated_since)
  )
  SELECT
    COALESCE(jsonb_agg(
      jsonb_build_object(
        'match_id', m.match_id,
        'object_name', m.object_name,
        'field', m.field,
        'catalog_name', m.catalog_name,
        'catalog_id', m.catalog_id,
        'match_distance_arcsec', m.match_distance_arcsec,
        'photometry', m.photometry,
        'photo_z', m.photo_z,
        'photo_z_err_lo', m.photo_z_err_lo,
        'photo_z_err_hi', m.photo_z_err_hi,
        'has_pz', m.has_pz,
        'created_at', m.created_at,
        'updated_at', m.updated_at
      )
      -- Keyset (#103): page array must be match_id-ordered (client cursors on the
      -- last element).
      ORDER BY m.match_id
    ), '[]'::jsonb),
    COALESCE((SELECT cnt FROM total), 0)::BIGINT
  FROM matched m;
END;
$function$;

CREATE OR REPLACE FUNCTION public.get_program_stats()
  RETURNS TABLE (
    program_slug      text,
    target_count      bigint,
    user_access_count bigint
  )
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  AS $function$
  SELECT p.program_slug,
    COALESCE(tc.cnt, 0) AS target_count,
    COALESCE(a.cnt, 0) AS user_access_count
  FROM programs p
  LEFT JOIN (SELECT program_slug, COUNT(*) AS cnt FROM targets GROUP BY program_slug) tc ON p.program_slug = tc.program_slug
  LEFT JOIN (SELECT program_slug, COUNT(*) AS cnt FROM user_program_access GROUP BY program_slug) a ON p.program_slug = a.program_slug;
$function$;

REVOKE ALL ON FUNCTION "public"."get_program_stats"() FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.get_programs_overview()
  RETURNS TABLE (
    program_slug    text,
    program_name    text,
    pi_name         text,
    description     text,
    is_public       boolean,
    cycle           integer,
    target_count    bigint,
    gratings        text[],
    fields          text[],
    observations    text[],
    jwst_pids       integer[],
    n_observations  bigint,
    last_reduced_at timestamp with time zone
  )
  LANGUAGE sql
  STABLE
  SET search_path TO 'public'
  AS $function$
  SELECT mv.program_slug, mv.program_name, mv.pi_name, mv.description, mv.is_public, mv.cycle,
    mv.target_count, mv.gratings, mv.fields, mv.observations, mv.jwst_pids,
    mv.n_observations, mv.last_reduced_at
  FROM public.mv_programs_overview mv
  ORDER BY mv.program_name;
$function$;

REVOKE ALL ON FUNCTION "public"."get_programs_overview"() FROM PUBLIC, "anon";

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
    SELECT s.spectrum_id, s.spectrum_name, s.target_name, o.object_name AS object_name,
           s.grating, s.filter, s.fits_path, s.file_hash, s.science_hash, s.file_size,
           s.signal_to_noise, s.exposure_time,
           s.cfpipe_version, s.crds_context, s.jwst_version, s.date_obs, s.reduced_at,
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
        'jwst_version', m.jwst_version,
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

REVOKE ALL ON FUNCTION "public"."get_spectra_for_sync"(text[], uuid, timestamp WITH time zone, integer, boolean, boolean, text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.get_storage_objects_for_sync (
  p_program_slugs       text[],
  p_updated_since       timestamp with time zone DEFAULT NULL::timestamp WITH time zone,
  p_limit               integer                  DEFAULT 1000,
  p_include_counts      boolean                  DEFAULT true,
  p_include_unpublished boolean                  DEFAULT false,
  p_after_id            bigint                   DEFAULT NULL::bigint,
  p_product_types       text[]                   DEFAULT NULL::text[],
  p_observations        text[]                   DEFAULT NULL::text[],
  p_fields              text[]                   DEFAULT NULL::text[]
)
  RETURNS TABLE (
    objects                jsonb,
    total_count            bigint,
    total_accessible_count bigint,
    deleted_ids            bigint[]
  )
  LANGUAGE plpgsql
  STABLE
  SET plan_cache_mode TO 'force_custom_plan'
  SET statement_timeout TO '120s'
  AS $function$
BEGIN
  RETURN QUERY
  -- `scoped` carries the full published-scope filter and feeds the count CTEs
  -- only (gated on p_include_counts, so it is skipped entirely on keyset pages
  -- 2+). `matched` re-states the SAME scope inline against the base table so its
  -- keyset seek uses the PK index instead of reading a materialized full scan.
  -- The two copies must stay in sync (same house pattern as get_objects_for_sync's
  -- matched vs. total/accessible).
  WITH scoped AS (
    SELECT so.updated_at, so.spectrum_name
    FROM storage_objects so
    WHERE so.status = 'active'
      AND (p_product_types IS NULL OR so.product_type = ANY(p_product_types))
      AND ((p_observations IS NULL AND p_fields IS NULL)
           OR so.observation = ANY(COALESCE(p_observations, '{}'::TEXT[]))
           OR so.field = ANY(COALESCE(p_fields, '{}'::TEXT[])))
      AND (
        p_include_unpublished
        OR (so.spectrum_name IS NOT NULL AND EXISTS (
              -- Row-local program_slug (perf T2-A, #504): no targets hop, and
              -- idx_spectra_spectrum_id_scope answers it index-only.
              SELECT 1 FROM spectra s
              WHERE s.spectrum_name = so.spectrum_name
                AND s.deploy_status = 'published'
                AND s.program_slug = ANY(p_program_slugs)))
        OR (so.spectrum_name IS NULL AND so.deployment_id IS NOT NULL AND EXISTS (
              SELECT 1 FROM deployments d
              LEFT JOIN observations o ON o.observation = d.observation
              WHERE d.id = so.deployment_id
                AND d.status = 'published'
                -- NIRCam field deploy (epic #261, N1): multi-program, public to all
                -- when published. NIRSpec obs deploy stays program-scoped.
                AND (d.field IS NOT NULL OR o.program_slug = ANY(p_program_slugs))))
      )
  ),
  matched AS MATERIALIZED (
    -- Explicit columns, not so.*: with the client's final product types this
    -- is an index-only scan of idx_storage_objects_sync_finals, whose INCLUDE
    -- list must cover everything read here.
    SELECT so.id, so.backend, so.bucket, so.storage_key, so.content_hash,
           so.sci_dq_hash, so.size_bytes, so.content_type, so.product_type,
           so.instrument, so.status, so.observation, so.field, so.filter,
           so.spectrum_name, so.exposure_ref, so.deployment_id, so.cfpipe_version,
           so.created_at, so.updated_at
    FROM storage_objects so
    WHERE so.status = 'active'
      AND (p_product_types IS NULL OR so.product_type = ANY(p_product_types))
      AND ((p_observations IS NULL AND p_fields IS NULL)
           OR so.observation = ANY(COALESCE(p_observations, '{}'::TEXT[]))
           OR so.field = ANY(COALESCE(p_fields, '{}'::TEXT[])))
      AND (
        p_include_unpublished
        OR (so.spectrum_name IS NOT NULL AND EXISTS (
              -- Row-local program_slug (perf T2-A, #504): no targets hop, and
              -- idx_spectra_spectrum_id_scope answers it index-only.
              SELECT 1 FROM spectra s
              WHERE s.spectrum_name = so.spectrum_name
                AND s.deploy_status = 'published'
                AND s.program_slug = ANY(p_program_slugs)))
        OR (so.spectrum_name IS NULL AND so.deployment_id IS NOT NULL AND EXISTS (
              SELECT 1 FROM deployments d
              LEFT JOIN observations o ON o.observation = d.observation
              WHERE d.id = so.deployment_id
                AND d.status = 'published'
                AND (d.field IS NOT NULL OR o.program_slug = ANY(p_program_slugs))))
      )
      -- Incremental: the row itself changed, or its spectrum did. The
      -- spectrum clause is the resurrection path for non-admins: rows
      -- tombstoned when their spectrum was un-published come back on
      -- republish (which stamps spectra.updated_at) even though the registry
      -- row did not change. A semi-join, not a per-row EXISTS: the recently
      -- changed spectra are a small hashed set. Mirrors get_line_fits_for_sync.
      AND (p_updated_since IS NULL
           OR so.updated_at > p_updated_since
           OR so.spectrum_name IN (SELECT s2.spectrum_name FROM spectra s2
                                 WHERE s2.updated_at > p_updated_since))
      -- Keyset (#103): id is the PK, so a strict > needs no tiebreaker.
      AND (p_after_id IS NULL OR so.id > p_after_id)
    ORDER BY so.id
    LIMIT p_limit
  ),
  total AS (
    SELECT COUNT(*) AS cnt FROM scoped
    WHERE p_include_counts
      AND (p_updated_since IS NULL
           OR scoped.updated_at > p_updated_since
           OR scoped.spectrum_name IN (SELECT s2.spectrum_name FROM spectra s2
                                     WHERE s2.updated_at > p_updated_since))
  ),
  accessible AS (
    SELECT COUNT(*) AS cnt FROM scoped
    WHERE p_include_counts
  ),
  -- Tombstones (see get_objects_for_sync): first incremental page only. Rows
  -- that left the active state, and active rows whose spectrum was
  -- un-published (invisible to non-admins from now on; the spectrum's
  -- updated_at moves on a deploy_status change). Program-scoped like the
  -- sibling CTEs: a non-admin's tombstones are drawn from rows whose
  -- observation (or spectrum) is in an accessible program, plus field-only
  -- products, which the main scope shows to everyone when published. Only
  -- integer ids travel, and an id the client never mirrored deletes nothing.
  -- Hard deletes (deploy remove) still need a full sync to clear.
  deleted AS (
    SELECT COALESCE(array_agg(x.id ORDER BY x.id), '{}'::BIGINT[]) AS ids
    FROM (
      SELECT so.id
      FROM storage_objects so
      WHERE p_updated_since IS NOT NULL
        AND p_after_id IS NULL
        AND so.status <> 'active'
        AND so.updated_at > p_updated_since
        AND (p_include_unpublished
             OR (so.observation IS NULL AND so.field IS NOT NULL)
             OR EXISTS (SELECT 1 FROM observations ob
                        WHERE ob.observation = so.observation
                          AND ob.program_slug = ANY(p_program_slugs)))
        AND (p_product_types IS NULL OR so.product_type = ANY(p_product_types))
        AND ((p_observations IS NULL AND p_fields IS NULL)
             OR so.observation = ANY(COALESCE(p_observations, '{}'::TEXT[]))
             OR so.field = ANY(COALESCE(p_fields, '{}'::TEXT[])))
      UNION
      SELECT so.id
      FROM storage_objects so
      JOIN spectra s ON s.spectrum_name = so.spectrum_name
      WHERE p_updated_since IS NOT NULL
        AND p_after_id IS NULL
        AND NOT p_include_unpublished
        AND so.status = 'active'
        AND s.program_slug = ANY(p_program_slugs)
        AND s.deploy_status <> 'published'
        AND s.updated_at > p_updated_since
        AND (p_product_types IS NULL OR so.product_type = ANY(p_product_types))
        AND ((p_observations IS NULL AND p_fields IS NULL)
             OR so.observation = ANY(COALESCE(p_observations, '{}'::TEXT[]))
             OR so.field = ANY(COALESCE(p_fields, '{}'::TEXT[])))
    ) x
  )
  SELECT
    COALESCE(jsonb_agg(
      jsonb_build_object(
        'id', m.id,
        'backend', m.backend,
        'bucket', m.bucket,
        'storage_key', m.storage_key,
        'content_hash', m.content_hash,
        'sci_dq_hash', m.sci_dq_hash,
        'size_bytes', m.size_bytes,
        'content_type', m.content_type,
        'product_type', m.product_type,
        'instrument', m.instrument,
        'status', m.status,
        'observation', m.observation,
        'field', m.field,
        'filter', m.filter,
        'spectrum_name', m.spectrum_name,
        'exposure_ref', m.exposure_ref,
        'deployment_id', m.deployment_id,
        'cfpipe_version', m.cfpipe_version,
        'created_at', m.created_at,
        -- Sync timestamp: the later of the row's own and its spectrum's, so a
        -- row re-sent because the spectrum changed advances the client's
        -- cursor (see get_spectra_for_sync).
        'updated_at', GREATEST(m.updated_at, s.updated_at)
      )
      -- Keyset (#103): page array must be id-ordered (client cursors on the
      -- last element).
      ORDER BY m.id
    ), '[]'::jsonb),
    COALESCE((SELECT cnt FROM total), 0)::BIGINT,
    COALESCE((SELECT cnt FROM accessible), 0)::BIGINT,
    (SELECT d.ids FROM deleted d)
  FROM matched m
  LEFT JOIN spectra s ON s.spectrum_name = m.spectrum_name;
END;
$function$;

CREATE OR REPLACE FUNCTION public.get_sync_deletions (
  p_since timestamp with time zone
)
  RETURNS TABLE (
    stream  text,
    row_ids bigint[]
  )
  LANGUAGE sql
  STABLE
  SET search_path TO 'public', 'pg_catalog'
  AS $function$
  SELECT d.stream, array_agg(DISTINCT d.row_id ORDER BY d.row_id)
  FROM public.sync_deletions d
  WHERE d.deleted_at > p_since
    AND NOT CASE d.stream
      WHEN 'objects' THEN EXISTS (SELECT 1 FROM public.objects o WHERE o.object_id = d.row_id)
      WHEN 'spectra' THEN EXISTS (SELECT 1 FROM public.spectra s WHERE s.spectrum_id = d.row_id)
      WHEN 'storage' THEN EXISTS (SELECT 1 FROM public.storage_objects so WHERE so.id = d.row_id)
      WHEN 'photometry' THEN EXISTS (SELECT 1 FROM public.catalog_matches p WHERE p.match_id = d.row_id)
      WHEN 'line_fits' THEN EXISTS (SELECT 1 FROM public.line_fits f WHERE f.spectrum_id = d.row_id)
    END
  GROUP BY d.stream;
$function$;

CREATE OR REPLACE FUNCTION public.get_user_profile_stats (
  p_user_id uuid
)
  RETURNS json
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  AS $function$
DECLARE
  result JSON;
  objects_inspected BIGINT;
  comments_posted BIGINT;
  last_comment_at TIMESTAMPTZ;
  last_inspection_at TIMESTAMPTZ;
  last_activity TIMESTAMPTZ;
BEGIN
  -- Phase D: count distinct *objects* (not targets) — inspection state lives
  -- on objects now. Union of post-D rows (object_id NOT NULL) and pre-D rows
  -- mapped via targets.object_id so historical activity counts stay intact.
  SELECT COUNT(DISTINCT obj_id) INTO objects_inspected FROM (
    SELECT object_id AS obj_id
    FROM flag_audit_log
    WHERE user_id = p_user_id AND object_id IS NOT NULL
    UNION
    SELECT t.object_id AS obj_id
    FROM flag_audit_log fal
    JOIN targets t ON t.target_id = fal.target_id
    WHERE fal.user_id = p_user_id
      AND fal.target_id IS NOT NULL
      AND t.object_id IS NOT NULL
  ) sub;

  SELECT COUNT(*) INTO comments_posted
  FROM comments
  WHERE user_id = p_user_id AND is_deleted = false;

  SELECT created_at INTO last_comment_at
  FROM comments
  WHERE user_id = p_user_id
  ORDER BY created_at DESC
  LIMIT 1;

  SELECT changed_at INTO last_inspection_at
  FROM flag_audit_log
  WHERE user_id = p_user_id
  ORDER BY changed_at DESC
  LIMIT 1;

  last_activity := GREATEST(
    COALESCE(last_comment_at, '1970-01-01'::timestamptz),
    COALESCE(last_inspection_at, '1970-01-01'::timestamptz)
  );
  IF last_activity = '1970-01-01'::timestamptz THEN
    last_activity := NULL;
  END IF;

  result := json_build_object(
    -- Key remains 'targets_inspected' for back-compat with the API contract;
    -- semantically the value now means objects-inspected.
    'targets_inspected', COALESCE(objects_inspected, 0),
    'comments_posted', COALESCE(comments_posted, 0),
    'last_activity', last_activity
  );

  RETURN result;
END;
$function$;

CREATE OR REPLACE FUNCTION public.identify_files (
  p_files               jsonb,
  p_program_slugs       text[],
  p_include_unpublished boolean DEFAULT false
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  f jsonb;
  v_sha text;
  v_sci text;
  v_hex text;
  v_out jsonb := '[]'::jsonb;
  v_live jsonb;
  v_rel jsonb;
  v_col jsonb;
BEGIN
  IF p_files IS NULL OR jsonb_typeof(p_files) <> 'array' THEN
    RAISE EXCEPTION 'p_files must be a JSON array' USING ERRCODE = '22023';
  END IF;
  IF jsonb_array_length(p_files) > 200 THEN
    RAISE EXCEPTION 'at most 200 files per call' USING ERRCODE = '22023';
  END IF;

  FOR f IN SELECT * FROM jsonb_array_elements(p_files) LOOP
    v_sha := NULLIF(f->>'sha256', '');
    v_sci := NULLIF(f->>'science_hash', '');
    IF v_sha IS NOT NULL AND v_sha !~ '^sha256:[0-9a-f]{64}$' THEN v_sha := NULL; END IF;
    IF v_sci IS NOT NULL AND v_sci !~ '^sha256:[0-9a-f]{64}$' THEN v_sci := NULL; END IF;
    v_hex := substr(v_sha, 8);

    -- live spectra in scope
    SELECT COALESCE(jsonb_agg(jsonb_build_object(
             'spectrum_name', s.spectrum_name, 'spectrum_id', s.spectrum_id, 'observation', s.observation,
             'program_slug', s.program_slug,
             -- the registry's (canonical) key of the final; fits_path is the legacy scheme
             'storage_key', COALESCE(so.storage_key, s.fits_path),
             'deploy_status', s.deploy_status,
             'file_hash', s.file_hash, 'science_hash', s.science_hash,
             'match', CASE WHEN v_sha IS NOT NULL AND s.file_hash = v_sha THEN 'file' ELSE 'science' END,
             'deployed_at', so.updated_at)
           ORDER BY s.spectrum_name), '[]'::jsonb)
      INTO v_live
      FROM spectra s
      LEFT JOIN LATERAL (SELECT so.storage_key, so.updated_at FROM storage_objects so
                          WHERE so.spectrum_name = s.spectrum_name AND so.product_type = 'nirspec_spec'
                            AND so.root = 'live' ORDER BY so.updated_at DESC LIMIT 1) so ON true
     WHERE ((v_sha IS NOT NULL AND s.file_hash = v_sha) OR (v_sci IS NOT NULL AND s.science_hash = v_sci))
       AND s.program_slug = ANY (p_program_slugs)
       AND (s.deploy_status = 'published' OR p_include_unpublished);

    -- live products that are not a spectrum's final (mosaics, sidecars, ...)
    -- by their registry hash, under the storage policy's API restatement
    -- (filter_accessible_storage_keys: the same scope the presign route
    -- applies); a final already listed through its spectrum is not repeated
    IF v_sha IS NOT NULL THEN
      SELECT v_live || COALESCE(jsonb_agg(jsonb_build_object(
               'storage_key', so.storage_key, 'product_type', so.product_type,
               'spectrum_name', so.spectrum_name, 'observation', so.observation, 'field', so.field,
               'file_hash', so.content_hash, 'science_hash', so.science_hash,
               'match', 'file', 'deployed_at', so.updated_at)
             ORDER BY so.storage_key), '[]'::jsonb)
        INTO v_live
        FROM storage_objects so
       WHERE so.root = 'live' AND so.status = 'active' AND so.content_hash = v_sha
         AND so.storage_key IN (SELECT fk.storage_key FROM filter_accessible_storage_keys(
               ARRAY(SELECT x.storage_key FROM storage_objects x
                      WHERE x.root = 'live' AND x.status = 'active' AND x.content_hash = v_sha),
               p_program_slugs, p_include_unpublished) fk)
         AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(v_live) l WHERE l->>'storage_key' = so.storage_key);
    END IF;

    -- release members in scope: through the frozen spectrum (program rows) or
    -- the manifest alone (field products, open to every account)
    WITH visible AS (
      SELECT r.tag, r.state, r.published_at
        FROM dr_releases r
       WHERE r.state IN ('published', 'retired')
          OR (p_include_unpublished AND r.state NOT IN ('draft', 'freezing', 'failed'))
    ),
    hits AS (
      SELECT v.tag, v.state, v.published_at,
             m.storage_key, m.program_slug, m.product_type, m.spectrum_name,
             m.archive_key, m.byte_state, m.stamped_hash, m.content_hash, m.science_hash,
             ds.spectrum_id AS spectrum_db_id, ds.science_hash AS frozen_science_hash, ds.file_hash AS frozen_file_hash,
             CASE WHEN v_sha IS NOT NULL AND m.stamped_hash = v_sha THEN 'stamped'
                  -- delivered_hash: the bytes as a release serves them (a
                  -- mosaic is stored gzipped; its content_hash is of the
                  -- image inside), which is what a reader of download.sh hashes
                  WHEN v_sha IS NOT NULL AND (m.content_hash = v_sha OR m.delivered_hash = v_sha OR ds.file_hash = v_sha) THEN 'file'
                  ELSE 'science' END AS match
        FROM visible v
        JOIN dr_manifest m ON m.tag = v.tag
        -- the frozen spectrum row describes the spectrum FILE only: its
        -- sidecars (JSON, zfit, line fit) share the spectrum_name but are other
        -- bytes, matched by their own manifest hashes (local Codex)
        LEFT JOIN dr_spectra ds ON ds.tag = m.tag AND ds.spectrum_name = m.spectrum_name
                                AND m.product_type = 'nirspec_spec'
       WHERE ((v_sha IS NOT NULL AND (m.stamped_hash = v_sha OR m.content_hash = v_sha OR m.delivered_hash = v_sha OR ds.file_hash = v_sha))
              OR (v_sci IS NOT NULL AND (m.science_hash = v_sci OR ds.science_hash = v_sci)))
         AND (m.program_slug IS NULL OR m.program_slug = ANY (p_program_slugs))
    )
    SELECT COALESCE(jsonb_agg(jsonb_build_object(
             'tag', h.tag, 'state', h.state, 'published_at', h.published_at,
             'storage_key', h.storage_key, 'program_slug', h.program_slug,
             'product_type', h.product_type, 'spectrum_name', h.spectrum_name,
             'archive_key', h.archive_key, 'byte_state', h.byte_state,
             'stamped_hash', h.stamped_hash, 'content_hash', h.content_hash,
             'science_hash', COALESCE(h.frozen_science_hash, h.science_hash),
             'match', h.match,
             -- current: the live spectrum still carries the frozen science
             -- hash; when either side has none (rows that predate it), the
             -- whole-file hash decides, as dr_diff does (local Codex). Keyed
             -- on the frozen spectrum NAME, as dr_diff is: an observation
             -- removed and redeployed gets new numeric ids (remote Codex)
             'current', CASE WHEN h.spectrum_db_id IS NULL THEN NULL
                             ELSE EXISTS (SELECT 1 FROM spectra ls
                                           WHERE ls.spectrum_name = h.spectrum_name
                                             AND ls.deploy_status = 'published'
                                             AND COALESCE(ls.science_hash = h.frozen_science_hash,
                                                          ls.file_hash = h.frozen_file_hash)) END,
             'live_deployed_at', (SELECT so.updated_at FROM storage_objects so
                                   WHERE so.storage_key = h.storage_key AND so.root = 'live' LIMIT 1))
           ORDER BY h.tag, h.storage_key), '[]'::jsonb)
      INTO v_rel
      FROM hits h;

    -- tombstones of archived copies of these bytes
    SELECT COALESCE(jsonb_agg(jsonb_build_object('storage_key', c.storage_key, 'collected_at', c.collected_at)
                              ORDER BY c.collected_at DESC), '[]'::jsonb)
      INTO v_col
      FROM archive_collections c
     WHERE v_hex IS NOT NULL AND (c.storage_key LIKE 'archive/' || v_hex || '/%' OR c.storage_key LIKE 'public/' || v_hex || '/%');

    v_out := v_out || jsonb_build_array(jsonb_build_object(
      'sha256', v_sha, 'science_hash', v_sci,
      'live', v_live, 'releases', v_rel, 'collected', v_col));
  END LOOP;
  RETURN v_out;
END;
$function$;

CREATE OR REPLACE FUNCTION public.line_fits_upsert (
  p_rows jsonb
)
  RETURNS integer
  LANGUAGE plpgsql
  SET search_path TO 'public'
  AS $function$
DECLARE
  r jsonb;
  v_spectrum_id integer;
  n integer := 0;
BEGIN
  IF p_rows IS NULL OR jsonb_typeof(p_rows) <> 'array' THEN
    RAISE EXCEPTION 'line_fits_upsert: p_rows must be a JSON array of fit records';
  END IF;
  FOR r IN SELECT jsonb_array_elements(p_rows) LOOP
    v_spectrum_id := (r ->> 'spectrum_id')::integer;
    IF v_spectrum_id IS NULL THEN
      RAISE EXCEPTION 'line_fits_upsert: a record has no spectrum_id';
    END IF;
    INSERT INTO public.line_fits (
      spectrum_id, grating, program_slug, observation,
      z_used, z_source, z_quality, fit_object_name, object_version,
      z_fit, z_fit_err, dv, dv_err, sigma_v, sigma_v_err, kin_source,
      n_lines, n_detected, n_broad, chi2, dof,
      fit_version, cfpipe_version, f_lsf, spectrum_hash, spectrum_science_hash, fitted_at
    ) VALUES (
      v_spectrum_id, r ->> 'grating', r ->> 'program_slug', r ->> 'observation',
      (r ->> 'z_used')::double precision, COALESCE(r ->> 'z_source', 'inspected'),
      COALESCE((r ->> 'z_quality')::integer, 0), r ->> 'fit_object_name', (r ->> 'object_version')::integer,
      (r ->> 'z_fit')::double precision, (r ->> 'z_fit_err')::double precision,
      (r ->> 'dv')::double precision, (r ->> 'dv_err')::double precision,
      (r ->> 'sigma_v')::double precision, (r ->> 'sigma_v_err')::double precision, r ->> 'kin_source',
      COALESCE((r ->> 'n_lines')::integer, 0), COALESCE((r ->> 'n_detected')::integer, 0),
      COALESCE((r ->> 'n_broad')::integer, 0), (r ->> 'chi2')::double precision, (r ->> 'dof')::integer,
      r ->> 'fit_version', r ->> 'cfpipe_version', (r ->> 'f_lsf')::double precision,
      r ->> 'spectrum_hash', r ->> 'spectrum_science_hash', (r ->> 'fitted_at')::timestamptz
    )
    ON CONFLICT (spectrum_id) DO UPDATE SET
      grating = EXCLUDED.grating,
      program_slug = EXCLUDED.program_slug, observation = EXCLUDED.observation,
      z_used = EXCLUDED.z_used, z_source = EXCLUDED.z_source, z_quality = EXCLUDED.z_quality,
      fit_object_name = EXCLUDED.fit_object_name, object_version = EXCLUDED.object_version,
      z_fit = EXCLUDED.z_fit, z_fit_err = EXCLUDED.z_fit_err,
      dv = EXCLUDED.dv, dv_err = EXCLUDED.dv_err, sigma_v = EXCLUDED.sigma_v, sigma_v_err = EXCLUDED.sigma_v_err,
      kin_source = EXCLUDED.kin_source,
      n_lines = EXCLUDED.n_lines, n_detected = EXCLUDED.n_detected, n_broad = EXCLUDED.n_broad,
      chi2 = EXCLUDED.chi2, dof = EXCLUDED.dof,
      fit_version = EXCLUDED.fit_version, cfpipe_version = EXCLUDED.cfpipe_version, f_lsf = EXCLUDED.f_lsf,
      spectrum_hash = EXCLUDED.spectrum_hash, spectrum_science_hash = EXCLUDED.spectrum_science_hash,
      fitted_at = EXCLUDED.fitted_at;
    -- a re-fit replaces the whole set: a line dropped from the catalog must not linger
    DELETE FROM public.lines WHERE spectrum_id = v_spectrum_id;
    INSERT INTO public.lines (
      spectrum_id, line, component, wave_rest, flux, flux_err, snr,
      ew_rest, ew_rest_err, flags, blend_into,
      label, wave_obs, cont, cont_err, dv, dv_err, sigma_v, sigma_v_err,
      sigma_lsf_kms, complex, chi2, dof, npix, tied_to, members
    )
    SELECT
      v_spectrum_id,
      e.key,
      COALESCE(e.value ->> 'component', 'narrow'),
      (e.value ->> 'wave_rest')::double precision,
      (e.value ->> 'flux')::double precision,
      (e.value ->> 'flux_err')::double precision,
      (e.value ->> 'snr')::double precision,
      (e.value ->> 'ew_rest')::double precision,
      (e.value ->> 'ew_rest_err')::double precision,
      COALESCE((e.value ->> 'flags')::integer, 0),
      e.value ->> 'blend_into',
      e.value ->> 'label',
      (e.value ->> 'wave_obs')::double precision,
      (e.value ->> 'cont')::double precision,
      (e.value ->> 'cont_err')::double precision,
      (e.value ->> 'dv')::double precision,
      (e.value ->> 'dv_err')::double precision,
      (e.value ->> 'sigma_v')::double precision,
      (e.value ->> 'sigma_v_err')::double precision,
      (e.value ->> 'sigma_lsf_kms')::double precision,
      (e.value ->> 'complex')::integer,
      (e.value ->> 'chi2')::double precision,
      (e.value ->> 'dof')::integer,
      (e.value ->> 'npix')::integer,
      e.value ->> 'tied_to',
      CASE WHEN jsonb_typeof(e.value -> 'members') = 'array'
           THEN ARRAY(SELECT jsonb_array_elements_text(e.value -> 'members')) END
    FROM jsonb_each(COALESCE(r -> 'lines', '{}'::jsonb)) AS e
    WHERE jsonb_typeof(e.value) = 'object';
    n := n + 1;
  END LOOP;
  RETURN n;
END;
$function$;

CREATE OR REPLACE FUNCTION public.list_members_edit (
  p_user_id             uuid,
  p_list_slug           text,
  p_action              text,
  p_object_names        text[],
  p_program_slugs       text[],
  p_include_unpublished boolean DEFAULT false
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SET search_path TO 'public'
  AS $function$
DECLARE
  v_list      object_lists%ROWTYPE;
  v_wanted    TEXT[];
  v_ids       INTEGER[];   -- objects.object_id of the requested objects in scope
  v_changed   INTEGER[];
  v_relinked  INTEGER[];
  v_members   INTEGER[];   -- of v_ids, the members once the write is done
BEGIN
  IF p_action IS NULL OR p_action NOT IN ('add', 'remove') THEN
    RETURN jsonb_build_object('error', 'bad_action');
  END IF;

  IF NOT COALESCE((SELECT can_comment FROM user_profiles WHERE user_id = p_user_id), false) THEN
    RETURN jsonb_build_object('error', 'cannot_comment');
  END IF;

  -- The lists this user can see, as get_lists_for_sync names them.
  SELECT ol.* INTO v_list
  FROM object_lists ol
  WHERE ol.slug = p_list_slug
    AND (ol.created_by = p_user_id
         OR ol.visibility IN ('public_read', 'public_edit')
         OR ol.id IN (SELECT list_id FROM object_list_shares WHERE user_id = p_user_id));
  IF NOT FOUND THEN
    RETURN jsonb_build_object('error', 'list_not_found');
  END IF;
  IF v_list.created_by IS DISTINCT FROM p_user_id OR v_list.is_system THEN
    RETURN jsonb_build_object('error', 'not_owner');
  END IF;

  PERFORM set_config('campfire.list_actor', p_user_id::text, true);

  v_wanted := ARRAY(SELECT DISTINCT x FROM unnest(COALESCE(p_object_names, '{}')) AS x
                    WHERE x IS NOT NULL ORDER BY 1);

  v_ids := ARRAY(
    SELECT o.object_id
    FROM objects o
    WHERE o.object_name = ANY(v_wanted)
      AND o.programs && p_program_slugs
      AND (p_include_unpublished OR o.has_published_spectrum)
      AND o.is_active);

  IF p_action = 'add' THEN
    -- 1) Re-link coordinate-only rows. Two requested objects at one position
    --    match the same row; it goes to one of them and the other is a
    --    conflict.
    WITH relinked AS (
      UPDATE object_list_members m
      SET object_id = o.object_id
      FROM objects o
      WHERE m.list_id = v_list.id
        AND m.object_id IS NULL
        AND o.object_id = ANY(v_ids)
        AND m.ra = o.ra AND m.dec = o.dec
        AND NOT EXISTS (SELECT 1 FROM object_list_members x
                        WHERE x.list_id = v_list.id AND x.object_id = o.object_id)
      RETURNING m.object_id, m.ra, m.dec
    ),
    audited AS (
      INSERT INTO list_audit_log (list_id, object_id, user_id, action, ra, dec)
      SELECT v_list.id, r.object_id, p_user_id, 'add', r.ra, r.dec FROM relinked r
    )
    SELECT COALESCE(array_agg(r.object_id), '{}') INTO v_relinked FROM relinked r;

    UPDATE objects SET updated_at = NOW() WHERE object_id = ANY(v_relinked);

    -- 2) Insert the rest. A position taken by another object's row (or by a
    --    second requested object: DISTINCT ON, since one statement cannot
    --    propose a key twice) is skipped and reported as a conflict below.
    WITH ins AS (
      INSERT INTO object_list_members (list_id, object_id, ra, dec, added_by)
      SELECT DISTINCT ON (o.ra, o.dec) v_list.id, o.object_id, o.ra, o.dec, p_user_id
      FROM objects o
      WHERE o.object_id = ANY(v_ids)
        AND NOT EXISTS (SELECT 1 FROM object_list_members m
                        WHERE m.list_id = v_list.id AND m.object_id = o.object_id)
      ORDER BY o.ra, o.dec, o.object_id
      ON CONFLICT (list_id, ra, dec) DO NOTHING
      RETURNING object_id
    )
    SELECT v_relinked || COALESCE(array_agg(i.object_id), '{}') INTO v_changed FROM ins i;

    -- Read back: this also counts a row a concurrent call committed meanwhile.
    v_members := ARRAY(SELECT m.object_id FROM object_list_members m
                       WHERE m.list_id = v_list.id AND m.object_id = ANY(v_ids));
  ELSE
    WITH del AS (
      DELETE FROM object_list_members m
      WHERE m.list_id = v_list.id AND m.object_id = ANY(v_ids)
      RETURNING m.object_id
    )
    SELECT COALESCE(array_agg(d.object_id), '{}') INTO v_changed FROM del d;

    -- Every object in scope is now "not a member": changed or unchanged.
    v_members := v_ids;
  END IF;

  RETURN (
    SELECT jsonb_build_object(
      'list', jsonb_build_object('id', v_list.id, 'slug', v_list.slug, 'name', v_list.name),
      'action', p_action,
      'changed', COALESCE(jsonb_agg(o.object_name ORDER BY o.object_name)
                   FILTER (WHERE o.object_id = ANY(v_changed)), '[]'::jsonb),
      'unchanged', COALESCE(jsonb_agg(o.object_name ORDER BY o.object_name)
                     FILTER (WHERE o.object_id = ANY(v_members) AND o.object_id <> ALL(v_changed)), '[]'::jsonb),
      'conflict', COALESCE(jsonb_agg(o.object_name ORDER BY o.object_name)
                    FILTER (WHERE o.object_id <> ALL(v_members) AND o.object_id <> ALL(v_changed)), '[]'::jsonb),
      'not_found', to_jsonb(ARRAY(
        SELECT x FROM unnest(v_wanted) AS x
        WHERE x NOT IN (SELECT o2.object_name FROM objects o2 WHERE o2.object_id = ANY(v_ids))
        ORDER BY 1))
    )
    FROM objects o
    WHERE o.object_id = ANY(v_ids)
  );
END;
$function$;

REVOKE ALL ON FUNCTION "public"."list_members_edit"(uuid, text, text, text[], text[], boolean) FROM PUBLIC, "anon", "authenticated";

CREATE OR REPLACE FUNCTION public.log_list_member_relink()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
DECLARE
    v_user_id uuid := auth.uid();
BEGIN
    IF v_user_id IS NULL
       OR current_setting('campfire.system_relink', true) = 'on' THEN
        RETURN NULL;
    END IF;

    INSERT INTO list_audit_log (list_id, object_id, user_id, action, ra, dec)
    VALUES (NEW.list_id, NEW.object_id, v_user_id, 'add', NEW.ra, NEW.dec);

    UPDATE objects SET updated_at = NOW() WHERE object_id = NEW.object_id;

    RETURN NULL;
END;
$function$;

CREATE OR REPLACE FUNCTION public.log_list_membership_change()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  AS $function$
DECLARE
    v_object_id integer;
    v_user_id uuid := COALESCE(
        auth.uid(),
        NULLIF(current_setting('campfire.list_actor', true), '')::uuid);
BEGIN
    IF TG_OP = 'INSERT' THEN
        v_object_id := NEW.object_id;
        INSERT INTO list_audit_log (list_id, object_id, user_id, action, ra, dec)
        VALUES (NEW.list_id, NEW.object_id, v_user_id, 'add', NEW.ra, NEW.dec);
    ELSIF TG_OP = 'DELETE' THEN
        v_object_id := OLD.object_id;
        INSERT INTO list_audit_log (list_id, object_id, user_id, action, ra, dec)
        VALUES (OLD.list_id, OLD.object_id, v_user_id, 'remove', OLD.ra, OLD.dec);
    END IF;

    -- Bump objects.updated_at so incremental sync picks up tag changes
    UPDATE objects SET updated_at = NOW() WHERE object_id = v_object_id;

    IF TG_OP = 'INSERT' THEN
        RETURN NEW;
    ELSIF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NULL;
END;
$function$;

CREATE OR REPLACE FUNCTION public.log_object_inspection_changes()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  AS $function$
BEGIN
    IF OLD.redshift_quality IS DISTINCT FROM NEW.redshift_quality THEN
        INSERT INTO flag_audit_log (object_id, user_id, field_name, old_value, new_value)
        VALUES (NEW.object_id, auth.uid(), 'redshift_quality', OLD.redshift_quality, NEW.redshift_quality);
    END IF;
    IF OLD.redshift_inspected IS DISTINCT FROM NEW.redshift_inspected THEN
        INSERT INTO flag_audit_log (object_id, user_id, field_name, old_value, new_value)
        VALUES (
            NEW.object_id, auth.uid(), 'redshift_inspected',
            (OLD.redshift_inspected * 1000000)::integer,
            (NEW.redshift_inspected * 1000000)::integer
        );
    END IF;
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$function$;

CREATE OR REPLACE FUNCTION public.log_spectrum_dq_changes()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  AS $function$
BEGIN
    IF OLD.dq_flags IS DISTINCT FROM NEW.dq_flags THEN
        INSERT INTO flag_audit_log (spectrum_id, user_id, field_name, old_value, new_value)
        VALUES (NEW.spectrum_id, auth.uid(), 'dq_flags', OLD.dq_flags, NEW.dq_flags);
    END IF;
    RETURN NEW;
END;
$function$;

CREATE OR REPLACE FUNCTION public.migrate_renamed_observation (
  p_old   text,
  p_new   text,
  p_apply boolean DEFAULT false,
  p_force boolean DEFAULT false
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  SET statement_timeout TO '300s'
  AS $function$
DECLARE
  v_old        observations%ROWTYPE;
  v_new        observations%ROWTYPE;
  v_blockers   text[] := '{}';
  v_report     jsonb;
  v_n          integer;
  v_applied    jsonb := '{}'::jsonb;
  v_reviewed   integer[];
BEGIN
  -- Admins (or the service role, which has no auth.uid()) only.
  IF auth.uid() IS NOT NULL AND NOT public.is_admin() THEN
    RAISE EXCEPTION 'migrate_renamed_observation: admin only' USING ERRCODE = '42501';
  END IF;
  IF p_old = p_new THEN
    RAISE EXCEPTION 'migrate_renamed_observation: old and new names are the same';
  END IF;

  SELECT * INTO v_old FROM observations ob WHERE ob.observation = p_old;
  SELECT * INTO v_new FROM observations ob WHERE ob.observation = p_new;
  IF v_old.observation IS NULL THEN v_blockers := v_blockers || format('observation %s not found', p_old); END IF;
  IF v_new.observation IS NULL THEN v_blockers := v_blockers || format('observation %s not found', p_new); END IF;
  IF v_old.observation IS NOT NULL AND v_new.observation IS NOT NULL AND v_old.field IS DISTINCT FROM v_new.field THEN
    v_blockers := v_blockers || format('fields differ: %s is in %s, %s in %s',
                                       p_old, v_old.field, p_new, v_new.field);
  END IF;

  -- Serialize against itself and against deploys touching these targets.
  PERFORM 1 FROM targets WHERE observation IN (p_old, p_new) FOR UPDATE;
  -- DQ edits lock only the spectrum row, so lock the spectra too: the
  -- dq_flags snapshot in _rm_spair must stay current until the copy below.
  PERFORM 1 FROM spectra s JOIN targets t ON t.target_name = s.target_name
  WHERE t.observation IN (p_old, p_new) FOR UPDATE OF s;

  DROP TABLE IF EXISTS _rm_old, _rm_new, _rm_tpair, _rm_spair, _rm_risk;
  CREATE TEMP TABLE _rm_old ON COMMIT DROP AS
    SELECT t.target_id, t.target_name, t.object_id,
           CASE WHEN left(t.target_name, length(p_old) + 1) = p_old || '_'
                THEN substr(t.target_name, length(p_old) + 2) END AS source_key
    FROM targets t WHERE t.observation = p_old;
  CREATE TEMP TABLE _rm_new ON COMMIT DROP AS
    SELECT t.target_id, t.target_name, t.object_id,
           CASE WHEN left(t.target_name, length(p_new) + 1) = p_new || '_'
                THEN substr(t.target_name, length(p_new) + 2) END AS source_key
    FROM targets t WHERE t.observation = p_new;
  CREATE TEMP TABLE _rm_tpair ON COMMIT DROP AS
    SELECT o.target_id AS old_id, o.target_name AS old_tid, o.object_id AS old_obj,
           n.target_id AS new_id, n.target_name AS new_tid, n.object_id AS new_obj
    FROM _rm_old o JOIN _rm_new n ON n.source_key = o.source_key
    WHERE o.source_key IS NOT NULL;
  CREATE TEMP TABLE _rm_spair ON COMMIT DROP AS
    SELECT so.spectrum_id AS old_sid, sn.spectrum_id AS new_sid,
           so.dq_flags AS old_dq, sn.dq_flags AS new_dq
    FROM _rm_tpair p
    JOIN spectra so ON so.target_name = p.old_tid
    JOIN spectra sn ON sn.target_name = p.new_tid
                   AND sn.grating = so.grating AND sn.filter = so.filter;

  IF NOT EXISTS (SELECT 1 FROM _rm_old) THEN
    v_blockers := v_blockers || format('%s has no targets', p_old);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM _rm_new) THEN
    v_blockers := v_blockers || format('%s has no targets (deploy it first)', p_new);
  END IF;
  SELECT count(*) INTO v_n FROM _rm_old WHERE source_key IS NULL;
  IF v_n > 0 THEN
    v_blockers := v_blockers || format('%s old target(s) lack the "%s_" prefix', v_n, p_old);
  END IF;

  -- Objects that lose every member when the old observation is removed and
  -- that carry user state.
  CREATE TEMP TABLE _rm_risk ON COMMIT DROP AS
    SELECT ob.object_id, ob.object_name
    FROM objects ob
    WHERE ob.object_id IN (SELECT ro.object_id FROM _rm_old ro WHERE ro.object_id IS NOT NULL)
      AND NOT EXISTS (SELECT 1 FROM targets t
                      WHERE t.object_id = ob.object_id AND t.observation <> p_old)
      AND (ob.last_inspected_at IS NOT NULL
           OR COALESCE(ob.redshift_quality, 0) > 0
           OR ob.redshift_inspected IS NOT NULL
           OR EXISTS (SELECT 1 FROM comments c
                      WHERE NOT COALESCE(c.is_deleted, false)
                        AND (c.object_id = ob.object_id
                             OR c.target_id IN (SELECT o.target_id FROM _rm_old o
                                                WHERE o.object_id = ob.object_id)))
           OR EXISTS (SELECT 1 FROM object_list_members m WHERE m.object_id = ob.object_id));
  SELECT count(*) INTO v_n FROM _rm_risk;
  IF v_n > 0 THEN
    v_blockers := v_blockers || format(
      '%s object(s) with inspection, comments or list membership would be orphaned '
      'by removing %s (no %s target joined them)', v_n, p_old, p_new);
  END IF;

  v_report := jsonb_build_object(
    'old', p_old, 'new', p_new,
    'field', v_old.field,
    'old_program', v_old.program_slug, 'new_program', v_new.program_slug,
    'targets', jsonb_build_object(
      'old', (SELECT count(*) FROM _rm_old),
      'new', (SELECT count(*) FROM _rm_new),
      'paired', (SELECT count(*) FROM _rm_tpair),
      'old_only', (SELECT count(*) FROM _rm_old o
                   WHERE NOT EXISTS (SELECT 1 FROM _rm_tpair p WHERE p.old_id = o.target_id)),
      'new_only', (SELECT count(*) FROM _rm_new n
                   WHERE NOT EXISTS (SELECT 1 FROM _rm_tpair p WHERE p.new_id = n.target_id)),
      'object_mismatch', (SELECT count(*) FROM _rm_tpair
                          WHERE old_obj IS DISTINCT FROM new_obj)),
    'spectra', jsonb_build_object(
      'paired', (SELECT count(*) FROM _rm_spair),
      'dq_copy', (SELECT count(*) FROM _rm_spair WHERE old_dq <> 0 AND new_dq = 0),
      'dq_conflict', (SELECT count(*) FROM _rm_spair
                      WHERE old_dq <> 0 AND new_dq <> 0 AND old_dq <> new_dq)),
    'comments', jsonb_build_object(
      'to_new_target', (SELECT count(*) FROM comments c JOIN _rm_tpair p ON p.old_id = c.target_id),
      'to_object', (SELECT count(*) FROM comments c JOIN _rm_old o ON o.target_id = c.target_id
                    WHERE o.object_id IS NOT NULL
                      AND NOT EXISTS (SELECT 1 FROM _rm_tpair p WHERE p.old_id = o.target_id)),
      'stranded', (SELECT count(*) FROM comments c JOIN _rm_old o ON o.target_id = c.target_id
                   WHERE o.object_id IS NULL
                     AND NOT EXISTS (SELECT 1 FROM _rm_tpair p WHERE p.old_id = o.target_id))),
    'audit', jsonb_build_object(
      'targets', (SELECT count(*) FROM flag_audit_log a JOIN _rm_tpair p ON p.old_id = a.target_id),
      'spectra', (SELECT count(*) FROM flag_audit_log a JOIN _rm_spair p ON p.old_sid = a.spectrum_id)),
    'reviewed_objects', (SELECT count(*) FROM objects ob
                         WHERE ob.reviewed_spectrum_ids && ARRAY(SELECT old_sid FROM _rm_spair)),
    'grants', CASE WHEN v_old.program_slug IS DISTINCT FROM v_new.program_slug THEN
                (SELECT count(*) FROM user_program_access g
                 WHERE g.program_slug = v_old.program_slug
                   AND NOT EXISTS (SELECT 1 FROM user_program_access h
                                   WHERE h.user_id = g.user_id AND h.program_slug = v_new.program_slug))
              ELSE 0 END,
    'programs_public', jsonb_build_object(
      'old', (SELECT pr.is_public FROM programs pr WHERE pr.program_slug = v_old.program_slug),
      'new', (SELECT pr.is_public FROM programs pr WHERE pr.program_slug = v_new.program_slug)),
    'share_links', (SELECT count(*) FROM share_links WHERE observation = p_old),
    'at_risk_objects', COALESCE((SELECT jsonb_agg(object_name ORDER BY object_name)
                                 FROM (SELECT object_name FROM _rm_risk LIMIT 50) r), '[]'::jsonb),
    'blockers', to_jsonb(v_blockers)
  );

  IF NOT p_apply THEN
    RETURN v_report || jsonb_build_object('applied', false);
  END IF;
  IF cardinality(v_blockers) > 0 AND NOT p_force THEN
    RAISE EXCEPTION 'migrate_renamed_observation refused: %', array_to_string(v_blockers, '; ')
      USING ERRCODE = 'P0001';
  END IF;

  -- Grants first, so the new program is readable to the same people.
  IF v_old.program_slug IS DISTINCT FROM v_new.program_slug THEN
    INSERT INTO user_program_access (user_id, program_slug, granted_by, granted_at)
    SELECT g.user_id, v_new.program_slug, g.granted_by, now()
    FROM user_program_access g WHERE g.program_slug = v_old.program_slug
    ON CONFLICT (user_id, program_slug) DO NOTHING;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_applied := v_applied || jsonb_build_object('grants', v_n);
  END IF;

  UPDATE share_links SET observation = p_new WHERE observation = p_old;
  GET DIAGNOSTICS v_n = ROW_COUNT;
  v_applied := v_applied || jsonb_build_object('share_links', v_n);

  UPDATE comments c SET target_id = p.new_id
  FROM _rm_tpair p WHERE c.target_id = p.old_id;
  GET DIAGNOSTICS v_n = ROW_COUNT;
  v_applied := v_applied || jsonb_build_object('comments_to_new_target', v_n);

  UPDATE comments c SET target_id = NULL, object_id = o.object_id
  FROM _rm_old o
  WHERE c.target_id = o.target_id AND o.object_id IS NOT NULL
    AND NOT EXISTS (SELECT 1 FROM _rm_tpair p WHERE p.old_id = o.target_id);
  GET DIAGNOSTICS v_n = ROW_COUNT;
  v_applied := v_applied || jsonb_build_object('comments_to_object', v_n);

  UPDATE flag_audit_log a SET target_id = p.new_id
  FROM _rm_tpair p WHERE a.target_id = p.old_id;
  UPDATE flag_audit_log a SET spectrum_id = p.new_sid
  FROM _rm_spair p WHERE a.spectrum_id = p.old_sid;

  UPDATE spectra s SET dq_flags = p.old_dq
  FROM _rm_spair p
  WHERE s.spectrum_id = p.new_sid AND p.old_dq <> 0 AND p.new_dq = 0 AND s.dq_flags = 0;
  GET DIAGNOSTICS v_n = ROW_COUNT;
  v_applied := v_applied || jsonb_build_object('dq_copied', v_n);

  -- Swap old paired spectrum ids for their new counterparts in every reviewed
  -- set, then recompute the badge for those objects.
  WITH touched AS (
    SELECT ob.object_id,
           ARRAY(SELECT DISTINCT x FROM (
                   SELECT COALESCE(sp.new_sid, r) AS x
                   FROM unnest(ob.reviewed_spectrum_ids) AS r
                   LEFT JOIN _rm_spair sp ON sp.old_sid = r) y
                 ORDER BY x) AS ids
    FROM objects ob
    WHERE ob.reviewed_spectrum_ids && ARRAY(SELECT old_sid FROM _rm_spair)
  ), upd AS (
    UPDATE objects ob SET reviewed_spectrum_ids = t.ids
    FROM touched t WHERE ob.object_id = t.object_id
    RETURNING ob.object_id
  )
  SELECT COALESCE(array_agg(upd.object_id), '{}') INTO v_reviewed FROM upd;
  PERFORM public.recompute_needs_review(v_reviewed);
  v_applied := v_applied || jsonb_build_object('reviewed_objects', cardinality(v_reviewed));

  RETURN v_report || jsonb_build_object('applied', true, 'written', v_applied);
END;
$function$;

CREATE OR REPLACE FUNCTION public.object_band_columns (
  p_bands               jsonb,
  p_program_slugs       text[],
  p_include_unpublished boolean DEFAULT false
)
  RETURNS TABLE (
    object_id    integer,
    band_columns jsonb
  )
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  ROWS 20000
  SET search_path TO 'public'
  AS $function$
  SELECT per_band.object_id,
         jsonb_object_agg(per_band.band, jsonb_build_object('mag', per_band.mag, 'snr', per_band.snr))
  FROM (
    SELECT b.object_id, b.band, min(b.mag) AS mag, max(b.snr) AS snr
    FROM jsonb_each(CASE WHEN jsonb_typeof(p_bands) = 'object' THEN p_bands ELSE '{}'::jsonb END) spec(band, w)
    JOIN public.photometry b ON b.band = spec.band
    JOIN public.objects o ON o.object_id = b.object_id
    WHERE b.object_id IS NOT NULL
      AND o.programs && p_program_slugs
      AND (p_include_unpublished OR o.has_published_spectrum)
      AND (COALESCE((SELECT auth.role()), '') = 'service_role' OR (
        o.programs && (SELECT public.accessible_program_slugs())
        AND (o.has_published_spectrum OR (SELECT public.is_admin())
             OR (SELECT public.link_sees_drafts()))
        AND (o.is_active OR (SELECT public.is_admin()))
        AND ((SELECT NOT public.is_link_account())
             OR o.observations && ARRAY[(SELECT public.link_observation())]::text[])
      ))
    GROUP BY b.object_id, b.band, spec.w
    -- the key's own window, on the aggregates the filter tested (no bound is
    -- pushed into WHERE on purpose: see object_band_values)
    HAVING ((spec.w ->> 'mag_min') IS NULL OR min(b.mag) >= (spec.w ->> 'mag_min')::double precision)
       AND ((spec.w ->> 'mag_max') IS NULL OR min(b.mag) <= (spec.w ->> 'mag_max')::double precision)
       AND ((spec.w ->> 'snr_min') IS NULL OR max(b.snr) >= (spec.w ->> 'snr_min')::double precision)
       AND ((spec.w ->> 'snr_max') IS NULL OR max(b.snr) <= (spec.w ->> 'snr_max')::double precision)
  ) per_band
  GROUP BY per_band.object_id;
$function$;

CREATE OR REPLACE FUNCTION public.object_band_values (
  p_band                text,
  p_mag_min             double precision,
  p_mag_max             double precision,
  p_snr_min             double precision,
  p_snr_max             double precision,
  p_program_slugs       text[],
  p_include_unpublished boolean          DEFAULT false
)
  RETURNS TABLE (
    object_id integer,
    mag       double precision,
    snr       double precision
  )
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  ROWS 20000
  SET search_path TO 'public'
  AS $function$
  SELECT b.object_id, min(b.mag), max(b.snr)
  FROM public.photometry b
  -- phase 2a: the band row carries its object; no cross-match hop
  JOIN public.objects o ON o.object_id = b.object_id
  WHERE p_band IS NOT NULL
    AND b.band = p_band
    AND b.object_id IS NOT NULL
    -- Gate 1: the caller's access-checked scope (what the RPCs apply themselves).
    AND o.programs && p_program_slugs
    AND (p_include_unpublished OR o.has_published_spectrum)
    -- Gate 2: select_objects_by_access (policies.sql; its is_public
    -- short-circuit is a planner aid with the same row set) for every
    -- caller except the service role (the JWT role claim, the same test the
    -- deploy-side RPCs use; NOT auth.uid() IS NULL, which an `authenticated`
    -- request without a subject would also satisfy).
    AND (COALESCE((SELECT auth.role()), '') = 'service_role' OR (
      o.programs && (SELECT public.accessible_program_slugs())
      AND (o.has_published_spectrum OR (SELECT public.is_admin())
           OR (SELECT public.link_sees_drafts()))
      AND (o.is_active OR (SELECT public.is_admin()))
      AND ((SELECT NOT public.is_link_account())
           OR o.observations && ARRAY[(SELECT public.link_observation())]::text[])
    ))
  GROUP BY b.object_id
  HAVING (p_mag_min IS NULL OR min(b.mag) >= p_mag_min)
     AND (p_mag_max IS NULL OR min(b.mag) <= p_mag_max)
     AND (p_snr_min IS NULL OR max(b.snr) >= p_snr_min)
     AND (p_snr_max IS NULL OR max(b.snr) <= p_snr_max);
$function$;

CREATE OR REPLACE FUNCTION public.object_line_columns (
  p_lines               jsonb,
  p_include_stale       boolean,
  p_program_slugs       text[],
  p_include_unpublished boolean DEFAULT false
)
  RETURNS TABLE (
    object_id    integer,
    line_columns jsonb
  )
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  ROWS 2000
  SET search_path TO 'public'
  AS $function$
  SELECT per_line.object_id,
         jsonb_object_agg(per_line.line, jsonb_build_object('snr', per_line.snr, 'flux', per_line.flux))
  FROM (
    SELECT l.object_id, l.line,
           max(l.snr) AS snr,
           -- the flux of the best-S/N fit of the line
           (array_agg(l.flux ORDER BY l.snr DESC NULLS LAST))[1] AS flux
    FROM jsonb_each(CASE WHEN jsonb_typeof(p_lines) = 'object' THEN p_lines ELSE '{}'::jsonb END) spec(line, w)
    JOIN public.lines l ON l.line = spec.line
    CROSS JOIN LATERAL (
      SELECT f.program_slug, f.stale_redshift
      FROM public.line_fits f WHERE f.spectrum_id = l.spectrum_id LIMIT 1
    ) f
    CROSS JOIN LATERAL (
      SELECT s.program_slug, s.observation, s.deploy_status
      FROM public.spectra s WHERE s.spectrum_id = l.spectrum_id LIMIT 1
    ) s
    CROSS JOIN LATERAL (
      SELECT o.programs, o.has_published_spectrum, o.observations, o.is_active
      FROM public.objects o WHERE o.object_id = l.object_id LIMIT 1
    ) o
    WHERE l.snr IS NOT NULL
      AND l.object_id IS NOT NULL
      AND f.program_slug = ANY(p_program_slugs)
      AND (p_include_unpublished OR s.deploy_status = 'published')
      AND (p_include_stale OR NOT f.stale_redshift)
      AND (COALESCE((SELECT auth.role()), '') = 'service_role' OR (
        s.program_slug = ANY((SELECT public.accessible_program_slugs())::text[])
        AND ((SELECT NOT public.is_link_account())
             OR s.observation = (SELECT public.link_observation()))
        AND (s.deploy_status = 'published' OR (SELECT public.is_admin())
             OR (s.deploy_status = 'draft' AND (SELECT public.link_sees_drafts())))
      ))
      AND (COALESCE((SELECT auth.role()), '') = 'service_role' OR (
        o.programs && (SELECT public.accessible_program_slugs())
        AND (o.has_published_spectrum OR (SELECT public.is_admin())
             OR (SELECT public.link_sees_drafts()))
        AND (o.is_active OR (SELECT public.is_admin()))
        AND ((SELECT NOT public.is_link_account())
             OR o.observations && ARRAY[(SELECT public.link_observation())]::text[])
      ))
    GROUP BY l.object_id, l.line, spec.w
    -- the key's own window, on the aggregate the filter tested
    HAVING ((spec.w ->> 'snr_min') IS NULL OR max(l.snr) >= (spec.w ->> 'snr_min')::double precision)
       AND ((spec.w ->> 'snr_max') IS NULL OR max(l.snr) <= (spec.w ->> 'snr_max')::double precision)
  ) per_line
  GROUP BY per_line.object_id;
$function$;

CREATE OR REPLACE FUNCTION public.object_line_values (
  p_line                text,
  p_snr_min             double precision,
  p_snr_max             double precision,
  p_include_stale       boolean,
  p_program_slugs       text[],
  p_include_unpublished boolean          DEFAULT false
)
  RETURNS TABLE (
    object_id integer,
    snr       double precision
  )
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  ROWS 2000
  SET search_path TO 'public'
  AS $function$
  SELECT l.object_id, max(l.snr)
  FROM public.lines l
  -- unique-key lookups, pinned with LIMIT 1 (see the plan-shape note above)
  CROSS JOIN LATERAL (
    SELECT f.program_slug, f.stale_redshift
    FROM public.line_fits f WHERE f.spectrum_id = l.spectrum_id LIMIT 1
  ) f
  CROSS JOIN LATERAL (
    SELECT s.program_slug, s.observation, s.deploy_status
    FROM public.spectra s WHERE s.spectrum_id = l.spectrum_id LIMIT 1
  ) s
  -- phase 2a: the line row carries its object; no target hop, and staleness
  -- is a stored column of the fit, not a join clause between fit and object
  CROSS JOIN LATERAL (
    SELECT o.programs, o.has_published_spectrum, o.observations, o.is_active
    FROM public.objects o WHERE o.object_id = l.object_id LIMIT 1
  ) o
  WHERE p_line IS NOT NULL
    AND l.line = p_line
    AND l.snr IS NOT NULL
    AND l.object_id IS NOT NULL
    -- Gate 1: the caller's access-checked scope (what the RPCs apply themselves).
    AND f.program_slug = ANY(p_program_slugs)
    AND (p_include_unpublished OR s.deploy_status = 'published')
    AND (p_include_stale OR NOT f.stale_redshift)
    -- Gate 2a: verbatim select_spectra_by_access (policies.sql) for every
    -- caller except the service role (the JWT role claim, the same test the
    -- deploy-side RPCs use; NOT auth.uid() IS NULL, which an `authenticated`
    -- request without a subject would also satisfy).
    AND (COALESCE((SELECT auth.role()), '') = 'service_role' OR (
      s.program_slug = ANY((SELECT public.accessible_program_slugs())::text[])
      AND ((SELECT NOT public.is_link_account())
           OR s.observation = (SELECT public.link_observation()))
      AND (s.deploy_status = 'published' OR (SELECT public.is_admin())
           OR (s.deploy_status = 'draft' AND (SELECT public.link_sees_drafts())))
    ))
    -- Gate 2b: select_objects_by_access (policies.sql), same callers. The
    -- policy's `(NOT link AND is_public) OR ...` short-circuit is a planner aid
    -- with the same row set; the scope here is the explicit array, so the
    -- plain `programs && scope` form is kept.
    -- A separate conjunct, not `svc OR (s... AND o...)`: a predicate naming
    -- both s and o would be a join clause between them again.
    AND (COALESCE((SELECT auth.role()), '') = 'service_role' OR (
      o.programs && (SELECT public.accessible_program_slugs())
      AND (o.has_published_spectrum OR (SELECT public.is_admin())
           OR (SELECT public.link_sees_drafts()))
      AND (o.is_active OR (SELECT public.is_admin()))
      AND ((SELECT NOT public.is_link_account())
           OR o.observations && ARRAY[(SELECT public.link_observation())]::text[])
    ))
  GROUP BY l.object_id
  HAVING (p_snr_min IS NULL OR max(l.snr) >= p_snr_min)
     AND (p_snr_max IS NULL OR max(l.snr) <= p_snr_max);
$function$;

CREATE OR REPLACE FUNCTION public.object_scoped_aggregates (
  p_object_id           integer,
  p_program_slugs       text[],
  p_include_unpublished boolean DEFAULT false
)
  RETURNS TABLE (
    programs          text[],
    gratings          text[],
    observations      text[],
    n_targets         integer,
    n_spectra         integer,
    max_snr           double precision,
    max_exposure_time double precision
  )
  LANGUAGE sql
  STABLE
  ROWS 1
  AS $function$
  WITH stored AS MATERIALIZED (
    SELECT o.programs, o.gratings, o.observations,
           o.n_targets, o.n_spectra, o.max_snr, o.max_exposure_time
    FROM public.objects o
    WHERE o.object_id = p_object_id
      AND NOT p_include_unpublished
      AND o.programs <@ p_program_slugs
      AND NOT EXISTS (
        SELECT 1
        FROM public.targets t
        JOIN public.spectra s ON s.target_name = t.target_name
        WHERE t.object_id = p_object_id
          AND s.deploy_status <> 'published'
      )
      AND o.n_spectra = (
        SELECT COUNT(*)::integer
        FROM public.targets t
        JOIN public.spectra s ON s.target_name = t.target_name
        WHERE t.object_id = p_object_id
      )
  ),
  m AS (
    SELECT t.target_name, t.program_slug, t.observation
    FROM public.targets t
    WHERE t.object_id = p_object_id
      AND t.program_slug = ANY(p_program_slugs)
      -- B1: only count targets that contribute a published spectrum so
      -- n_targets / programs / observations don't include draft-only members.
      AND (p_include_unpublished OR t.has_published_spectrum)
  ),
  sp AS (
    SELECT s.grating, s.signal_to_noise, s.exposure_time
    FROM public.spectra s
    WHERE s.target_name IN (SELECT target_name FROM m)
      AND (p_include_unpublished OR s.deploy_status = 'published')
  )
  SELECT st.programs, st.gratings, st.observations,
         st.n_targets, st.n_spectra, st.max_snr, st.max_exposure_time
  FROM stored st
  UNION ALL
  SELECT
    COALESCE((SELECT array_agg(DISTINCT m.program_slug ORDER BY m.program_slug) FROM m), '{}')::text[],
    COALESCE((SELECT array_agg(DISTINCT sp.grating ORDER BY sp.grating) FROM sp WHERE sp.grating IS NOT NULL), '{}')::text[],
    COALESCE((SELECT array_agg(DISTINCT m.observation ORDER BY m.observation) FROM m WHERE m.observation IS NOT NULL), '{}')::text[],
    (SELECT COUNT(*) FROM m)::integer,
    (SELECT COUNT(*) FROM sp)::integer,
    (SELECT MAX(sp.signal_to_noise) FROM sp),
    (SELECT MAX(sp.exposure_time) FROM sp)
  WHERE NOT EXISTS (SELECT 1 FROM stored);
$function$;

CREATE OR REPLACE FUNCTION public.objects_matching_grating_filter (
  p_gratings            text[],
  p_gratings_mode       text,
  p_program_slugs       text[],
  p_include_unpublished boolean DEFAULT false
)
  RETURNS SETOF integer
  LANGUAGE plpgsql
  STABLE
  SET plan_cache_mode TO 'force_custom_plan'
  AS $function$
BEGIN
  IF p_gratings_mode = 'all' THEN
    RETURN QUERY
    SELECT t.object_id
    FROM public.targets t
    JOIN public.spectra s ON s.target_name = t.target_name
    WHERE t.object_id IS NOT NULL
      AND t.program_slug = ANY(p_program_slugs)
      AND (p_include_unpublished OR s.deploy_status = 'published')
      AND s.grating = ANY(p_gratings)
    GROUP BY t.object_id
    HAVING COUNT(DISTINCT s.grating) = (SELECT COUNT(DISTINCT g) FROM unnest(p_gratings) g);
  ELSE
    -- 'any' and 'none' need the same set (callers negate for 'none').
    RETURN QUERY
    SELECT DISTINCT t.object_id
    FROM public.targets t
    JOIN public.spectra s ON s.target_name = t.target_name
    WHERE t.object_id IS NOT NULL
      AND t.program_slug = ANY(p_program_slugs)
      AND (p_include_unpublished OR s.deploy_status = 'published')
      AND s.grating = ANY(p_gratings);
  END IF;
END;
$function$;

CREATE OR REPLACE FUNCTION public.propagate_program_is_public()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
  IF TG_OP = 'UPDATE' AND NEW.is_public IS NOT DISTINCT FROM OLD.is_public THEN
    RETURN NULL;
  END IF;
  -- Program flips serialize among themselves. Two concurrent flips of
  -- different programs that share an object would each recompute it from a
  -- snapshot in which the other program is still public, both leave it
  -- public, and both commit (Codex on #651). With this transaction-scoped
  -- advisory lock the second flip's statements below start after the first
  -- has committed and see its value. Flips are rare admin actions; the lock
  -- costs nothing in normal operation.
  PERFORM pg_advisory_xact_lock(hashtext('campfire.is_public.propagate'));
  -- Only the rows whose value changes are written, so the per-row triggers
  -- on these tables (updated_at bumps, needs_review) see nothing else move.
  UPDATE targets t SET is_public = NEW.is_public
   WHERE t.program_slug = NEW.program_slug AND t.is_public IS DISTINCT FROM NEW.is_public;
  UPDATE spectra s SET is_public = NEW.is_public
   WHERE s.program_slug = NEW.program_slug AND s.is_public IS DISTINCT FROM NEW.is_public;
  UPDATE objects o SET is_public = v.pub
    FROM (SELECT o2.object_id,
                 EXISTS (SELECT 1 FROM programs p WHERE p.is_public AND p.program_slug = ANY(o2.programs)) AS pub
            FROM objects o2 WHERE NEW.program_slug = ANY(o2.programs)) v
   WHERE v.object_id = o.object_id AND o.is_public IS DISTINCT FROM v.pub;
  RETURN NULL;
END;
$function$;

CREATE OR REPLACE FUNCTION public.propagate_spectrum_scope_to_line_fits()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
    UPDATE line_fits f
       SET program_slug = NEW.program_slug,
           observation  = NEW.observation
     WHERE f.spectrum_id = NEW.spectrum_id
       AND (f.program_slug IS DISTINCT FROM NEW.program_slug
            OR f.observation IS DISTINCT FROM NEW.observation);
    RETURN NULL;
END;
$function$;

CREATE OR REPLACE FUNCTION public.propagate_target_publication_to_shutters()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
    UPDATE shutters s
       SET has_published_spectrum = NEW.has_published_spectrum
     WHERE s.target_name = NEW.target_name
       AND s.has_published_spectrum IS DISTINCT FROM NEW.has_published_spectrum;
    RETURN NULL;
END;
$function$;

CREATE OR REPLACE FUNCTION public.propagate_target_scope_to_spectra()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
    UPDATE spectra s
       SET program_slug = NEW.program_slug,
           observation  = NEW.observation
     WHERE s.target_name = NEW.target_name
       AND (s.program_slug IS DISTINCT FROM NEW.program_slug
            OR s.observation IS DISTINCT FROM NEW.observation);
    RETURN NULL;
END;
$function$;

CREATE OR REPLACE FUNCTION public.recompute_has_published_spectrum (
  p_target_names text[] DEFAULT NULL::text[],
  p_field        text   DEFAULT NULL::text
)
  RETURNS json
  LANGUAGE plpgsql
  SECURITY DEFINER
  AS $function$
DECLARE
  v_is_admin boolean;
  v_targets text[];
  v_n_targets int := 0;
  v_n_objects int := 0;
BEGIN
  SELECT COALESCE(up.is_admin, false) INTO v_is_admin
  FROM user_profiles up WHERE up.user_id = auth.uid();
  IF NOT (COALESCE(v_is_admin, false) OR COALESCE(auth.role(), '') = 'service_role') THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  IF p_target_names IS NOT NULL THEN
    v_targets := p_target_names;
  ELSIF p_field IS NOT NULL THEN
    SELECT array_agg(t.target_name) INTO v_targets FROM targets t WHERE t.field = p_field;
  ELSE
    RAISE EXCEPTION 'recompute_has_published_spectrum requires p_target_names or p_field';
  END IF;

  IF v_targets IS NULL OR array_length(v_targets, 1) IS NULL THEN
    RETURN json_build_object('targets_updated', 0, 'objects_updated', 0);
  END IF;

  UPDATE targets t
  SET has_published_spectrum = EXISTS (
        SELECT 1 FROM spectra s
        WHERE s.target_name = t.target_name AND s.deploy_status = 'published'
      )
  WHERE t.target_name = ANY(v_targets);
  GET DIAGNOSTICS v_n_targets = ROW_COUNT;

  -- Only rows whose flag actually flips are written, and the write stamps
  -- updated_at: the flip changes what a non-admin sync client may see, and
  -- get_objects_for_sync's incremental delta (and its tombstones) keys on
  -- updated_at. objects_updated therefore counts flips, not members.
  UPDATE objects o
  SET has_published_spectrum = v.pub,
      updated_at = now()
  FROM (
    SELECT o2.object_id,
           EXISTS (SELECT 1 FROM targets t WHERE t.object_id = o2.object_id AND t.has_published_spectrum) AS pub
    FROM objects o2
    WHERE o2.object_id IN (
      SELECT DISTINCT t2.object_id FROM targets t2
      WHERE t2.target_name = ANY(v_targets) AND t2.object_id IS NOT NULL
    )
  ) v
  WHERE o.object_id = v.object_id
    AND o.has_published_spectrum IS DISTINCT FROM v.pub;
  GET DIAGNOSTICS v_n_objects = ROW_COUNT;

  RETURN json_build_object('targets_updated', v_n_targets, 'objects_updated', v_n_objects);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."recompute_has_published_spectrum"(text[], text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.recompute_line_fit_stale (
  p_spectrum_ids integer[]
)
  RETURNS integer
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
DECLARE
  n integer;
BEGIN
  IF p_spectrum_ids IS NULL OR cardinality(p_spectrum_ids) = 0 THEN
    RETURN 0;
  END IF;
  -- serialize with an in-flight inspection of any of these objects (see the
  -- concurrency note above); the LEFT JOIN below cannot carry the lock itself
  PERFORM 1 FROM objects o
    WHERE o.object_id IN (SELECT t.object_id FROM spectra s JOIN targets t ON t.target_name = s.target_name
                    WHERE s.spectrum_id = ANY(p_spectrum_ids))
    FOR SHARE;
  UPDATE line_fits f SET stale_redshift = v.stale
    FROM (SELECT f2.spectrum_id,
                 COALESCE(o.object_id IS NOT NULL AND public.line_fit_stale_redshift(
                   o.version, o.redshift_quality, (o.redshift)::double precision,
                   f2.object_version, f2.z_quality, f2.z_used), false) AS stale
            FROM line_fits f2
            JOIN spectra s ON s.spectrum_id = f2.spectrum_id
            LEFT JOIN targets t ON t.target_name = s.target_name
            LEFT JOIN objects o ON o.object_id = t.object_id
           WHERE f2.spectrum_id = ANY(p_spectrum_ids)) v
   WHERE v.spectrum_id = f.spectrum_id
     AND f.stale_redshift IS DISTINCT FROM v.stale;
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END;
$function$;

CREATE OR REPLACE FUNCTION public.recompute_line_fit_stale_from_objects()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
  -- statement trigger on every objects UPDATE: keep the rows whose redshift,
  -- quality or version changed (redshift is generated from the inspected /
  -- auto values and the quality)
  PERFORM public.recompute_line_fit_stale(ARRAY(
    SELECT s.spectrum_id
      FROM new_rows n
      JOIN old_rows o ON o.object_id = n.object_id
       AND (o.version IS DISTINCT FROM n.version
            OR o.redshift_quality IS DISTINCT FROM n.redshift_quality
            OR o.redshift IS DISTINCT FROM n.redshift)
      JOIN targets t ON t.object_id = n.object_id
      JOIN spectra s ON s.target_name = t.target_name));
  RETURN NULL;
END;
$function$;

CREATE OR REPLACE FUNCTION public.recompute_needs_review (
  p_object_ids integer[]
)
  RETURNS integer
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
DECLARE
  v_n integer := 0;
BEGIN
  IF p_object_ids IS NULL OR cardinality(p_object_ids) = 0 THEN
    RETURN 0;
  END IF;

  WITH ids AS (
    SELECT DISTINCT x AS id FROM unnest(p_object_ids) AS x WHERE x IS NOT NULL
  ),
  current_members AS (
    SELECT t.object_id AS id, array_agg(s.spectrum_id ORDER BY s.spectrum_id) AS ids
    FROM targets t
    JOIN spectra s ON s.target_name = t.target_name
    WHERE t.object_id IN (SELECT id FROM ids)
      AND s.deploy_status = 'published'
    GROUP BY t.object_id
  ),
  flags AS (
    SELECT o.object_id,
           -- Every input is NOT NULL today; the COALESCE keeps the flag
           -- assignable (needs_review is NOT NULL) should one ever go nullable.
           COALESCE(
             o.is_active
             AND o.last_inspected_at IS NOT NULL
             AND o.reviewed_spectrum_ids IS NOT NULL
             AND COALESCE(o.redshift_quality, 0) BETWEEN 1 AND 3
             AND COALESCE(c.ids, '{}'::integer[])
                 IS DISTINCT FROM
                 (SELECT COALESCE(array_agg(DISTINCT r ORDER BY r), '{}'::integer[])
                  FROM unnest(o.reviewed_spectrum_ids) AS r),
             false) AS flag
    FROM objects o
    JOIN ids ON ids.id = o.object_id
    LEFT JOIN current_members c ON c.id = o.object_id
  ),
  upd AS (
    UPDATE objects o
    SET needs_review = f.flag,
        updated_at = now()
    FROM flags f
    WHERE o.object_id = f.object_id
      AND o.needs_review IS DISTINCT FROM f.flag
    RETURNING o.object_id
  )
  SELECT count(*) INTO v_n FROM upd;

  RETURN v_n;
END;
$function$;

CREATE OR REPLACE FUNCTION public.recompute_needs_review_from_objects()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
    -- The rule's own inputs: quality, sign-off (last_inspected_at, which
    -- stamp_reviewed_spectra turns into a fresh reviewed set — in the list so
    -- "mark as reviewed" recomputes too), the reviewed set, activity.
    PERFORM public.recompute_needs_review(COALESCE(ARRAY(
        SELECT n.object_id
        FROM old_rows o
        JOIN new_rows n ON n.object_id = o.object_id
        WHERE o.redshift_quality IS DISTINCT FROM n.redshift_quality
           OR o.last_inspected_at IS DISTINCT FROM n.last_inspected_at
           OR o.reviewed_spectrum_ids IS DISTINCT FROM n.reviewed_spectrum_ids
           OR o.is_active IS DISTINCT FROM n.is_active), '{}'::integer[]));
    RETURN NULL;
END;
$function$;

CREATE OR REPLACE FUNCTION public.recompute_needs_review_from_spectra()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
DECLARE
    v_ids integer[] := '{}';
BEGIN
    IF TG_OP = 'INSERT' THEN
        v_ids := COALESCE(ARRAY(
            SELECT DISTINCT t.object_id FROM new_rows n
            JOIN targets t ON t.target_name = n.target_name
            WHERE t.object_id IS NOT NULL), '{}'::integer[]);
    ELSIF TG_OP = 'DELETE' THEN
        v_ids := COALESCE(ARRAY(
            SELECT DISTINCT t.object_id FROM old_rows o
            JOIN targets t ON t.target_name = o.target_name
            WHERE t.object_id IS NOT NULL), '{}'::integer[]);
    ELSE
        -- Only a publication flip or a re-targeting changes an object's
        -- published member set; everything else (hashes, flags, timestamps)
        -- is not a membership event.
        v_ids := COALESCE(ARRAY(
            SELECT DISTINCT t.object_id
            FROM old_rows o
            JOIN new_rows n ON n.spectrum_id = o.spectrum_id
            JOIN targets t ON t.target_name IN (o.target_name, n.target_name)
            WHERE t.object_id IS NOT NULL
              AND (o.deploy_status IS DISTINCT FROM n.deploy_status
                   OR o.target_name IS DISTINCT FROM n.target_name)), '{}'::integer[]);
    END IF;
    PERFORM public.recompute_needs_review(v_ids);
    RETURN NULL;
END;
$function$;

CREATE OR REPLACE FUNCTION public.recompute_needs_review_from_targets()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
DECLARE
    v_ids integer[] := '{}';
BEGIN
    IF TG_OP = 'DELETE' THEN
        v_ids := COALESCE(ARRAY(
            SELECT DISTINCT o.object_id FROM old_rows o WHERE o.object_id IS NOT NULL), '{}'::integer[]);
    ELSE
        -- A target changing object: both the losing and the receiving object.
        v_ids := COALESCE(ARRAY(
            SELECT DISTINCT x.object_id
            FROM old_rows o
            JOIN new_rows n ON n.target_id = o.target_id
            CROSS JOIN LATERAL (VALUES (o.object_id), (n.object_id)) AS x(object_id)
            WHERE o.object_id IS DISTINCT FROM n.object_id
              AND x.object_id IS NOT NULL), '{}'::integer[]);
    END IF;
    PERFORM public.recompute_needs_review(v_ids);
    RETURN NULL;
END;
$function$;

CREATE OR REPLACE FUNCTION public.recompute_object_search_text (
  p_object_ids integer[] DEFAULT NULL::integer[]
)
  RETURNS integer
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  v_count integer;
BEGIN
  WITH new_vals AS (
    SELECT o.object_id,
           concat_ws(' ',
             o.object_name,
             string_agg(DISTINCT t.target_name, ' '),
             string_agg(DISTINCT t.program_slug, ' '),
             string_agg(DISTINCT t.observation, ' ')
           ) AS st
    FROM objects o
    LEFT JOIN targets t ON t.object_id = o.object_id
    WHERE (p_object_ids IS NULL OR o.object_id = ANY(p_object_ids))
    GROUP BY o.object_id, o.object_name
  )
  UPDATE objects o
  SET search_text = nv.st
  FROM new_vals nv
  WHERE o.object_id = nv.object_id
    AND o.search_text IS DISTINCT FROM nv.st;
  GET DIAGNOSTICS v_count = ROW_COUNT;
  RETURN v_count;
END;
$function$;

CREATE OR REPLACE FUNCTION public.recompute_target_aggregates (
  p_target_names text[]
)
  RETURNS integer
  LANGUAGE plpgsql
  AS $function$
DECLARE
  n INTEGER;
BEGIN
  UPDATE targets t SET
    max_snr = sub.max_snr,
    max_exposure_time = sub.max_exposure_time
  FROM (
    SELECT
      s.target_name,
      MAX(s.signal_to_noise) AS max_snr,
      MAX(s.exposure_time) AS max_exposure_time
    FROM spectra s
    WHERE s.target_name = ANY(p_target_names)
    GROUP BY s.target_name
  ) sub
  WHERE t.target_name = sub.target_name;

  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."recompute_target_aggregates"(text[]) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.redeem_access_code (
  p_code text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  v_uid uuid := auth.uid();
  v_code access_codes%ROWTYPE;
  v_slugs text[];
BEGIN
  IF v_uid IS NULL THEN
    RETURN jsonb_build_object('status', 'unauthenticated');
  END IF;

  IF public.is_group_account() THEN
    RETURN jsonb_build_object('status', 'group_account');
  END IF;

  SELECT * INTO v_code
  FROM access_codes
  WHERE code = p_code AND is_active = true
  FOR UPDATE;

  IF NOT FOUND THEN
    RETURN jsonb_build_object('status', 'invalid');
  END IF;

  IF v_code.expires_at IS NOT NULL AND v_code.expires_at < NOW() THEN
    RETURN jsonb_build_object('status', 'expired');
  END IF;

  IF v_code.max_uses IS NOT NULL AND v_code.use_count >= v_code.max_uses THEN
    RETURN jsonb_build_object('status', 'exhausted');
  END IF;

  IF EXISTS (
    SELECT 1 FROM code_redemptions
    WHERE code_id = v_code.id AND user_id = v_uid
  ) THEN
    RETURN jsonb_build_object('status', 'already_redeemed');
  END IF;

  IF v_code.grants_all_programs THEN
    SELECT array_agg(program_slug) INTO v_slugs FROM programs;
  ELSE
    v_slugs := v_code.program_slugs;
  END IF;

  IF v_slugs IS NULL OR array_length(v_slugs, 1) IS NULL THEN
    RETURN jsonb_build_object('status', 'no_programs');
  END IF;

  INSERT INTO user_program_access (user_id, program_slug, granted_by)
  SELECT v_uid, slug, v_code.created_by
  FROM unnest(v_slugs) AS slug
  ON CONFLICT (user_id, program_slug) DO NOTHING;

  INSERT INTO code_redemptions (code_id, user_id)
  VALUES (v_code.id, v_uid);

  UPDATE access_codes
  SET use_count = use_count + 1
  WHERE id = v_code.id;

  RETURN jsonb_build_object(
    'status', 'ok',
    'grants_all_programs', v_code.grants_all_programs,
    'programs_granted', COALESCE(array_length(v_slugs, 1), 0)
  );
END;
$function$;

CREATE OR REPLACE FUNCTION public.redshift_source_rule (
  p_z                numeric,
  p_inspected        numeric,
  p_used_auto        boolean,
  p_reviewed         integer[],
  p_auto_spectrum_id integer,
  p_ids              integer[],
  p_names            text[],
  p_z_autos          double precision[],
  p_in_view          boolean[]
)
  RETURNS text
  LANGUAGE sql
  IMMUTABLE
  PARALLEL SAFE
  AS $function$
  WITH m AS (
    SELECT u.id AS spectrum_id, u.name, u.z_auto AS redshift_auto, u.in_view
    FROM unnest(p_ids, p_names, p_z_autos, p_in_view) AS u(id, name, z_auto, in_view)
  ),
  f AS (
    -- an automatic value: never inspected, or accepted as it was at sign-off
    SELECT (p_inspected IS NULL OR p_used_auto) AS automatic,
           -- the reader's spectrum that carries exactly this value, the object's own choice first
           (SELECT m.name FROM m WHERE m.in_view AND round(m.redshift_auto::numeric, 6) = p_z
            ORDER BY (m.spectrum_id = p_auto_spectrum_id) DESC NULLS LAST, m.spectrum_id LIMIT 1) AS carried_by,
           EXISTS (SELECT 1 FROM m WHERE NOT m.in_view AND round(m.redshift_auto::numeric, 6) = p_z) AS carried_outside,
           EXISTS (SELECT 1 FROM m WHERE m.in_view AND p_z > -1
                     AND abs(m.redshift_auto - p_z::double precision) / (1.0 + p_z::double precision) < 0.01) AS view_agrees,
           NOT EXISTS (SELECT 1 FROM m WHERE NOT m.in_view) AS all_in_view
  )
  SELECT CASE
           WHEN p_z IS NULL THEN NULL
           WHEN f.automatic AND f.carried_by IS NOT NULL THEN f.carried_by
           WHEN f.automatic AND f.carried_outside THEN 'external'
           -- never inspected, and no spectrum carries the value
           WHEN p_inspected IS NULL THEN CASE WHEN f.all_in_view THEN NULL ELSE 'external' END
           -- set by an inspector, with other spectra in view
           WHEN (CASE WHEN COALESCE(cardinality(p_reviewed), 0) > 0
                      THEN EXISTS (SELECT 1 FROM unnest(p_reviewed) v
                                   WHERE NOT EXISTS (SELECT 1 FROM m WHERE m.in_view AND m.spectrum_id = v))
                      ELSE NOT f.all_in_view END)
                AND NOT f.view_agrees THEN 'external'
           ELSE 'manual'
         END
  FROM f;
$function$;

REVOKE ALL ON FUNCTION "public"."redshift_source_rule"(numeric, numeric, boolean, integer[], integer, integer[], text[], double precision[], boolean[]) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.relink_lines_from_spectra()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
  -- statement trigger on every spectra UPDATE: keep the rows whose target changed.
  -- Lock the destination targets first (the rule: every read that feeds a
  -- copied link holds FOR SHARE on the row it reads), so a concurrent regroup
  -- of the destination waits for this move or this move waits for it.
  PERFORM 1 FROM targets t
    WHERE t.target_name IN (SELECT n.target_name FROM new_rows n JOIN old_rows o ON o.spectrum_id = n.spectrum_id
                           WHERE o.target_name IS DISTINCT FROM n.target_name)
    FOR SHARE;
  UPDATE lines l SET object_id = t.object_id
    FROM new_rows n
    JOIN old_rows o ON o.spectrum_id = n.spectrum_id AND o.target_name IS DISTINCT FROM n.target_name
    JOIN targets t ON t.target_name = n.target_name
   WHERE l.spectrum_id = n.spectrum_id
     AND l.object_id IS DISTINCT FROM t.object_id;
  PERFORM public.recompute_line_fit_stale(ARRAY(
    SELECT n.spectrum_id FROM new_rows n JOIN old_rows o ON o.spectrum_id = n.spectrum_id
     WHERE o.target_name IS DISTINCT FROM n.target_name));
  RETURN NULL;
END;
$function$;

CREATE OR REPLACE FUNCTION public.relink_lines_from_targets()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
  -- statement trigger on every targets UPDATE (a transition table cannot be
  -- combined with UPDATE OF): keep only the rows whose object changed
  CREATE TEMP TABLE IF NOT EXISTS _moved_targets (target_name text) ON COMMIT DROP;
  TRUNCATE _moved_targets;
  INSERT INTO _moved_targets
    SELECT n.target_name FROM new_rows n JOIN old_rows o ON o.target_id = n.target_id
     WHERE o.object_id IS DISTINCT FROM n.object_id;
  IF NOT EXISTS (SELECT 1 FROM _moved_targets) THEN RETURN NULL; END IF;
  UPDATE lines l SET object_id = t.object_id
    FROM spectra s
    JOIN _moved_targets m ON m.target_name = s.target_name
    JOIN targets t ON t.target_name = s.target_name
   WHERE l.spectrum_id = s.spectrum_id
     AND l.object_id IS DISTINCT FROM t.object_id;
  PERFORM public.recompute_line_fit_stale(ARRAY(
    SELECT s.spectrum_id FROM spectra s JOIN _moved_targets m ON m.target_name = s.target_name));
  RETURN NULL;
END;
$function$;

CREATE OR REPLACE FUNCTION public.relink_list_members_for_field (
  p_field text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  AS $function$
DECLARE
  n_relinked INTEGER := 0;
  n_orphaned INTEGER := 0;
  v_orphaned_details JSONB := '[]'::JSONB;
  v_field_ra_min DOUBLE PRECISION;
  v_field_ra_max DOUBLE PRECISION;
  v_field_dec_min DOUBLE PRECISION;
  v_field_dec_max DOUBLE PRECISION;
  v_tolerance_deg DOUBLE PRECISION := 0.3 / 3600.0;  -- 0.3 arcsec in degrees
BEGIN
  -- Get bounding box of objects in this field (with padding)
  SELECT MIN(o.ra) - v_tolerance_deg, MAX(o.ra) + v_tolerance_deg,
         MIN(o.dec) - v_tolerance_deg, MAX(o.dec) + v_tolerance_deg
  INTO v_field_ra_min, v_field_ra_max, v_field_dec_min, v_field_dec_max
  FROM objects o WHERE o.field = p_field;

  IF v_field_ra_min IS NULL THEN
    -- No objects in field, nothing to re-link
    RETURN jsonb_build_object('relinked', 0, 'orphaned', 0, 'orphaned_details', '[]'::jsonb);
  END IF;

  PERFORM set_config('campfire.system_relink', 'on', true);

  -- Re-link: for each unlinked member whose coords fall in this field,
  -- find the nearest object within 0.3 arcsec tolerance.
  WITH candidates AS (
    SELECT olm.id AS member_id,
           olm.ra AS member_ra,
           olm.dec AS member_dec,
           olm.list_id,
           o.object_id AS obj_id,
           -- Angular distance approximation (sufficient for sub-arcsec)
           SQRT(
             POWER((olm.ra - o.ra) * COS(RADIANS(olm.dec)), 2) +
             POWER(olm.dec - o.dec, 2)
           ) AS dist_deg,
           ROW_NUMBER() OVER (
             PARTITION BY olm.id
             ORDER BY SQRT(
               POWER((olm.ra - o.ra) * COS(RADIANS(olm.dec)), 2) +
               POWER(olm.dec - o.dec, 2)
             ) ASC
           ) AS rn
    FROM object_list_members olm
    CROSS JOIN LATERAL (
      SELECT o.object_id, o.ra, o.dec
      FROM objects o
      WHERE o.field = p_field
        AND o.ra BETWEEN olm.ra - v_tolerance_deg AND olm.ra + v_tolerance_deg
        AND o.dec BETWEEN olm.dec - v_tolerance_deg AND olm.dec + v_tolerance_deg
    ) o
    WHERE olm.object_id IS NULL
      AND olm.ra BETWEEN v_field_ra_min AND v_field_ra_max
      AND olm.dec BETWEEN v_field_dec_min AND v_field_dec_max
  ),
  best_match AS (
    SELECT member_id, obj_id, dist_deg
    FROM candidates
    WHERE rn = 1 AND dist_deg <= v_tolerance_deg
  ),
  updated AS (
    UPDATE object_list_members olm
    SET object_id = bm.obj_id
    FROM best_match bm
    WHERE olm.id = bm.member_id
    RETURNING olm.id
  )
  SELECT COUNT(*) INTO n_relinked FROM updated;

  PERFORM set_config('campfire.system_relink', '', true);

  -- Count orphaned members (still NULL after re-link, coords in field bbox)
  SELECT COUNT(*),
         COALESCE(jsonb_agg(jsonb_build_object(
           'list_slug', ol.slug,
           'list_name', ol.name,
           'ra', olm.ra,
           'dec', olm.dec
         )), '[]'::jsonb)
  INTO n_orphaned, v_orphaned_details
  FROM object_list_members olm
  JOIN object_lists ol ON ol.id = olm.list_id
  WHERE olm.object_id IS NULL
    AND olm.ra BETWEEN v_field_ra_min AND v_field_ra_max
    AND olm.dec BETWEEN v_field_dec_min AND v_field_dec_max;

  RETURN jsonb_build_object(
    'relinked', n_relinked,
    'orphaned', n_orphaned,
    'orphaned_details', v_orphaned_details
  );
END;
$function$;

CREATE OR REPLACE FUNCTION public.relink_photometry_for_field (
  p_field text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  AS $function$
DECLARE
  n_relinked INTEGER := 0;
  n_orphaned INTEGER := 0;
  v_field_ra_min DOUBLE PRECISION;
  v_field_ra_max DOUBLE PRECISION;
  v_field_dec_min DOUBLE PRECISION;
  v_field_dec_max DOUBLE PRECISION;
  v_tolerance_deg DOUBLE PRECISION := 0.3 / 3600.0;  -- 0.3 arcsec in degrees
BEGIN
  -- Get bounding box of objects in this field (with padding)
  SELECT MIN(o.ra) - v_tolerance_deg, MAX(o.ra) + v_tolerance_deg,
         MIN(o.dec) - v_tolerance_deg, MAX(o.dec) + v_tolerance_deg
  INTO v_field_ra_min, v_field_ra_max, v_field_dec_min, v_field_dec_max
  FROM objects o WHERE o.field = p_field;

  IF v_field_ra_min IS NULL THEN
    RETURN jsonb_build_object('relinked', 0, 'orphaned', 0);
  END IF;

  -- Re-link: for each photometry row in this field,
  -- find the nearest object within 0.3 arcsec tolerance.
  WITH candidates AS (
    SELECT op.match_id AS phot_id,
           o.object_id AS obj_id,
           SQRT(
             POWER((op.ra - o.ra) * COS(RADIANS(op.dec)), 2) +
             POWER(op.dec - o.dec, 2)
           ) AS dist_deg,
           ROW_NUMBER() OVER (
             PARTITION BY op.match_id
             ORDER BY SQRT(
               POWER((op.ra - o.ra) * COS(RADIANS(op.dec)), 2) +
               POWER(op.dec - o.dec, 2)
             ) ASC
           ) AS rn
    FROM catalog_matches op
    CROSS JOIN LATERAL (
      SELECT o.object_id, o.ra, o.dec
      FROM objects o
      WHERE o.field = p_field
        AND o.ra BETWEEN op.ra - v_tolerance_deg AND op.ra + v_tolerance_deg
        AND o.dec BETWEEN op.dec - v_tolerance_deg AND op.dec + v_tolerance_deg
    ) o
    WHERE op.field = p_field
  ),
  best_match AS (
    SELECT phot_id, obj_id
    FROM candidates
    WHERE rn = 1 AND dist_deg <= v_tolerance_deg
  ),
  updated AS (
    UPDATE catalog_matches op
    SET object_id = bm.obj_id
    FROM best_match bm
    WHERE op.match_id = bm.phot_id
    RETURNING op.match_id
  )
  SELECT COUNT(*) INTO n_relinked FROM updated;

  -- Set NULL for unmatched rows in this field
  UPDATE catalog_matches
  SET object_id = NULL
  WHERE field = p_field
    AND match_id NOT IN (SELECT match_id FROM catalog_matches WHERE field = p_field AND object_id IS NOT NULL);

  -- Count orphaned
  SELECT COUNT(*) INTO n_orphaned
  FROM catalog_matches
  WHERE field = p_field AND object_id IS NULL;

  RETURN jsonb_build_object(
    'relinked', n_relinked,
    'orphaned', n_orphaned
  );
END;
$function$;

CREATE OR REPLACE FUNCTION public.relink_photometry_from_matches()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
  UPDATE photometry b SET object_id = NEW.object_id
   WHERE b.match_id = NEW.match_id
     AND b.object_id IS DISTINCT FROM NEW.object_id;
  RETURN NULL;
END;
$function$;

CREATE OR REPLACE FUNCTION public.seed_reviewed_spectra (
  p_after_id   integer   DEFAULT 0,
  p_limit      integer   DEFAULT 1000,
  p_object_ids integer[] DEFAULT NULL::integer[],
  p_dry_run    boolean   DEFAULT false
)
  RETURNS json
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
DECLARE
  v_ids integer[];
  v_badged_before integer[];
  v_seeded integer := 0;
  v_flipped integer := 0;
BEGIN
  IF NOT (public.is_admin() OR COALESCE(auth.role(), '') = 'service_role') THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  SELECT COALESCE(array_agg(page.object_id ORDER BY page.object_id), '{}'::integer[]) INTO v_ids
  FROM (
    SELECT o.object_id
    FROM objects o
    WHERE o.object_id > COALESCE(p_after_id, 0)
      AND (p_object_ids IS NULL OR o.object_id = ANY(p_object_ids))
      AND o.last_inspected_at IS NOT NULL
      AND o.reviewed_spectrum_ids IS NULL
    ORDER BY o.object_id
    LIMIT GREATEST(COALESCE(p_limit, 1000), 1)
  ) page;

  IF cardinality(v_ids) = 0 THEN
    RETURN json_build_object('scanned', 0, 'seeded', 0, 'flipped', 0, 'last_id', NULL);
  END IF;
  IF p_dry_run THEN
    RETURN json_build_object('scanned', cardinality(v_ids), 'seeded', 0, 'flipped', 0,
                             'last_id', v_ids[cardinality(v_ids)]);
  END IF;

  SELECT COALESCE(array_agg(object_id), '{}'::integer[]) INTO v_badged_before
  FROM objects WHERE object_id = ANY(v_ids) AND needs_review;

  WITH upd AS (
    UPDATE objects o
    SET reviewed_spectrum_ids = COALESCE((
          SELECT array_agg(s.spectrum_id ORDER BY s.spectrum_id)
          FROM targets t
          JOIN spectra s ON s.target_name = t.target_name
          WHERE t.object_id = o.object_id
            -- spectra.created_at is timestamp WITHOUT time zone, written by now()
            -- on a UTC server; compare it as UTC rather than via the session zone.
            AND (s.created_at AT TIME ZONE 'UTC') <= o.last_inspected_at
        ), '{}'::integer[])
    WHERE o.object_id = ANY(v_ids)
    RETURNING o.object_id
  )
  SELECT count(*) INTO v_seeded FROM upd;

  -- Belt and braces: the statement trigger above already recomputed.
  PERFORM public.recompute_needs_review(v_ids);

  SELECT count(*) INTO v_flipped
  FROM objects o
  WHERE o.object_id = ANY(v_ids)
    AND o.needs_review IS DISTINCT FROM (o.object_id = ANY(v_badged_before));

  RETURN json_build_object('scanned', cardinality(v_ids), 'seeded', v_seeded, 'flipped', v_flipped,
                           'last_id', v_ids[cardinality(v_ids)]);
END;
$function$;

CREATE OR REPLACE FUNCTION public.set_deployment_status (
  p_deployment_id integer,
  p_to            text,
  p_actor         uuid    DEFAULT NULL::uuid,
  p_host          text    DEFAULT NULL::text
)
  RETURNS json
  LANGUAGE plpgsql
  SECURITY DEFINER
  AS $function$
DECLARE
  v_is_admin boolean;
  v_obs text;
  v_field text;
  v_instrument text;
  v_action text;
  v_spectrum_ids integer[];
  v_n_images integer;
  v_result json;
BEGIN
  SELECT COALESCE(up.is_admin, false) INTO v_is_admin
  FROM user_profiles up WHERE up.user_id = auth.uid();
  IF NOT (COALESCE(v_is_admin, false) OR COALESCE(auth.role(), '') = 'service_role') THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  IF p_to NOT IN ('draft', 'published', 'revoked') THEN
    RAISE EXCEPTION 'Invalid status: %', p_to;
  END IF;

  SELECT observation, field, instrument INTO v_obs, v_field, v_instrument FROM deployments WHERE id = p_deployment_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Deployment % not found', p_deployment_id;
  END IF;

  -- NIRCam field-scoped deployment (epic #261, N1/N2): exposure/mosaic FITS
  -- visibility rides deployment.status via the storage_objects gate; the public
  -- mosaic index (mosaics) carries its own deploy_status, flipped here to
  -- match (mirrors how the observation path flips spectra.deploy_status).
  IF v_field IS NOT NULL THEN
    v_action := CASE WHEN p_to = 'revoked' THEN 'revoke'
                     WHEN p_to = 'draft' THEN 'upload' ELSE 'publish' END;
    UPDATE deployments SET
      status = p_to,
      published_at = CASE WHEN p_to = 'published' THEN now() ELSE published_at END,
      revoked_at = CASE WHEN p_to = 'revoked' THEN now() ELSE revoked_at END
    WHERE id = p_deployment_id;
    WITH flipped AS (
      UPDATE mosaics SET deploy_status = p_to
      WHERE deployment_id = p_deployment_id AND deploy_status <> p_to
      RETURNING 1)
    SELECT count(*) INTO v_n_images FROM flipped;
    INSERT INTO deploy_events (actor, action, deployment_id, field, status_to, host, affected_count, metadata)
      VALUES (p_actor, v_action, p_deployment_id, v_field, p_to, p_host, v_n_images,
              jsonb_build_object(
                'instrument', COALESCE(v_instrument, 'nircam'),
                'scope', jsonb_build_object('field', v_field),
                'counts', jsonb_build_object('succeeded', v_n_images),
                'flags', jsonb_build_object('lifecycle', true)));
    -- 'mosaics' counts the mosaic rows of this deployment's instrument.
    -- 'nircam_images' is the same block under the key it had until 2026-11,
    -- kept for one release: the migration lands before the web image is
    -- swapped, and the image running in between reads the old key. Remove it
    -- in the release after.
    RETURN json_build_object(
      'deployment_id', p_deployment_id, 'field', v_field, 'status', p_to,
      'instrument', COALESCE(v_instrument, 'nircam'),
      'mosaics', json_build_object('updated', v_n_images, 'action', v_action),
      'nircam_images', json_build_object('updated', v_n_images, 'action', v_action));
  END IF;

  -- Which current statuses transition to p_to:
  --   p_to='published'  -> draft (first publish) OR revoked (recover) become visible
  --   p_to='revoked'    -> published spectra are hidden
  --   p_to='draft'    -> published spectra go back to draft
  -- The prior version matched only 'draft' for the published case, so recovering
  -- a REVOKED deployment flipped the deployment row but left its spectra revoked
  -- and hidden ("0 updated", silently inconsistent) — #233 review.
  SELECT array_agg(s.spectrum_id) INTO v_spectrum_ids
  FROM spectra s JOIN targets t ON s.target_name = t.target_name
  WHERE t.observation = v_obs
    AND s.deploy_status = ANY (
      CASE p_to WHEN 'published' THEN ARRAY['draft', 'revoked']
                WHEN 'revoked'   THEN ARRAY['published']
                ELSE                  ARRAY['published'] END);

  -- Audit label: publishing previously-revoked spectra is a 'recover', not a
  -- first 'publish'. Computed before the transition (spectra still hold old status).
  v_action := CASE
    WHEN p_to = 'revoked' THEN 'revoke'
    WHEN p_to = 'draft' THEN 'upload'
    WHEN EXISTS (SELECT 1 FROM spectra s JOIN targets t ON s.target_name = t.target_name
                 WHERE t.observation = v_obs AND s.deploy_status = 'revoked')
      THEN 'recover'
    ELSE 'publish'
  END;

  UPDATE deployments SET
    status = p_to,
    published_at = CASE WHEN p_to = 'published' THEN now() ELSE published_at END,
    revoked_at = CASE WHEN p_to = 'revoked' THEN now() ELSE revoked_at END
  WHERE id = p_deployment_id;

  IF v_spectrum_ids IS NOT NULL THEN
    v_result := public.set_spectra_deploy_status(
      p_spectrum_db_ids := v_spectrum_ids, p_to := p_to, p_action := v_action,
      p_actor := p_actor, p_deployment_id := p_deployment_id, p_host := p_host);
  ELSE
    v_result := json_build_object('updated', 0, 'action', v_action);
  END IF;

  -- The published-only snapshots (mv_observations_overview, and the two
  -- older matviews, which also filter on deploy_status) must follow a
  -- publish / revoke immediately, not at the nightly refresh (perf T1-5 /
  -- #501). Same transaction, so the refresh sees the flipped rows.
  PERFORM public.refresh_all_matviews();

  RETURN json_build_object(
    'deployment_id', p_deployment_id, 'observation', v_obs,
    'status', p_to, 'spectra', v_result);
END;
$function$;

CREATE OR REPLACE FUNCTION public.set_field_coverage (
  p_field      text,
  p_instrument text,
  p_coverage   jsonb
)
  RETURNS void
  LANGUAGE plpgsql
  SET search_path TO 'public'
  AS $function$
BEGIN
  IF p_instrument IS NULL OR p_instrument NOT IN ('miri', 'acswfc', 'wfc3ir') THEN
    RAISE EXCEPTION 'set_field_coverage: instrument % is not one this records (miri, acswfc, wfc3ir; NIRCam coverage is the typed columns of fields)', COALESCE(p_instrument, 'NULL')
      USING ERRCODE = '22023';
  END IF;
  IF p_coverage IS NULL OR jsonb_typeof(p_coverage) <> 'object' THEN
    RAISE EXCEPTION 'set_field_coverage: coverage must be a JSON object' USING ERRCODE = '22023';
  END IF;
  UPDATE fields
     SET instrument_coverage = instrument_coverage || jsonb_build_object(p_instrument, p_coverage)
   WHERE field = p_field;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'set_field_coverage: no field % (or not permitted)', p_field
      USING ERRCODE = 'P0002';
  END IF;
END;
$function$;

CREATE OR REPLACE FUNCTION public.set_spectra_deploy_status (
  p_spectrum_db_ids integer[],
  p_to              text,
  p_action          text      DEFAULT NULL::text,
  p_actor           uuid      DEFAULT NULL::uuid,
  p_deployment_id   integer   DEFAULT NULL::integer,
  p_host            text      DEFAULT NULL::text
)
  RETURNS json
  LANGUAGE plpgsql
  SECURITY DEFINER
  AS $function$
DECLARE
  v_is_admin boolean;
  v_action text;
  v_updated int := 0;
  v_target_names text[];
  v_recompute json;
BEGIN
  SELECT COALESCE(up.is_admin, false) INTO v_is_admin
  FROM user_profiles up WHERE up.user_id = auth.uid();
  IF NOT (COALESCE(v_is_admin, false) OR COALESCE(auth.role(), '') = 'service_role') THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  IF p_to NOT IN ('draft', 'published', 'revoked') THEN
    RAISE EXCEPTION 'Invalid deploy_status: %', p_to;
  END IF;

  v_action := COALESCE(p_action,
    CASE p_to WHEN 'published' THEN 'publish' WHEN 'revoked' THEN 'revoke' ELSE 'upload' END);
  IF v_action NOT IN ('upload', 'publish', 'revoke', 'recover', 'supersede', 'delete') THEN
    RAISE EXCEPTION 'Invalid action: %', v_action;
  END IF;

  IF p_spectrum_db_ids IS NULL OR array_length(p_spectrum_db_ids, 1) IS NULL THEN
    RETURN json_build_object('updated', 0, 'action', v_action);
  END IF;

  SELECT array_agg(DISTINCT s.target_name) INTO v_target_names
  FROM spectra s WHERE s.spectrum_id = ANY(p_spectrum_db_ids);

  UPDATE spectra s SET deploy_status = p_to
  WHERE s.spectrum_id = ANY(p_spectrum_db_ids) AND s.deploy_status <> p_to;
  GET DIAGNOSTICS v_updated = ROW_COUNT;

  IF v_target_names IS NOT NULL THEN
    v_recompute := public.recompute_has_published_spectrum(p_target_names := v_target_names);
  END IF;

  INSERT INTO deploy_events(actor, action, deployment_id, status_to, affected_count, host, metadata)
  VALUES (p_actor, v_action, p_deployment_id, p_to, v_updated, p_host,
          jsonb_build_object(
            'instrument', 'nirspec',
            'counts', jsonb_build_object(
              'succeeded', v_updated,
              'targets', COALESCE(array_length(v_target_names, 1), 0)),
            'flags', jsonb_build_object('lifecycle', true)));

  RETURN json_build_object('updated', v_updated, 'action', v_action, 'recompute', v_recompute);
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
             sp.crds_context, sp.cfpipe_version, sp.jwst_version, sp.reduced_at
      FROM %1$I.spectra sp JOIN %1$I.targets t ON t.target_name = sp.target_name
    ),
    obs AS (
      SELECT s.observation, min(s.program_slug) AS program_slug, min(s.field) AS field,
             array_agg(DISTINCT s.grating ORDER BY s.grating) AS gratings,
             count(DISTINCT s.target_name) AS target_count, count(*) AS spectrum_count,
             COALESCE(sum(s.file_size), 0) AS total_size_bytes,
             max(s.crds_context) AS crds_context, max(s.cfpipe_version) AS cfpipe_version,
             max(s.jwst_version) AS jwst_version, max(s.reduced_at) AS reduced_at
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
          'crds_context', o.crds_context, 'cfpipe_version', o.cfpipe_version, 'jwst_version', o.jwst_version,
          'reduced_at', o.reduced_at, 'jwst_program_id', ot.jwst_program_id, 'pointings', ot.pointings,
          'n_pointings', CASE WHEN jsonb_typeof(ot.pointings) = 'array' THEN jsonb_array_length(ot.pointings) END)
          ORDER BY o.observation), '[]'::jsonb)
        FROM obs o LEFT JOIN %1$I.observations ot ON ot.observation = o.observation),
      'fields', (SELECT COALESCE(jsonb_agg(DISTINCT s.field), '[]'::jsonb) FROM s),
      'gratings', (SELECT COALESCE(jsonb_agg(DISTINCT s.grating), '[]'::jsonb) FROM s),
      'bands', (SELECT COALESCE(jsonb_agg(DISTINCT ph.band), '[]'::jsonb) FROM %1$I.photometry ph),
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

CREATE OR REPLACE FUNCTION public.spectra_matching_line_filter (
  p_line          text,
  p_snr_min       double precision,
  p_snr_max       double precision,
  p_include_stale boolean
)
  RETURNS SETOF integer
  LANGUAGE sql
  STABLE
  AS $function$
  SELECT l.spectrum_id
  FROM public.lines l
  JOIN public.line_fits f ON f.spectrum_id = l.spectrum_id
  WHERE l.line = p_line
    AND l.snr IS NOT NULL
    AND (p_snr_min IS NULL OR l.snr >= p_snr_min)
    AND (p_snr_max IS NULL OR l.snr <= p_snr_max)
    -- phase 2a: stored on the fit (false when the fit has no object, which
    -- is what the old `o.object_id IS NULL OR NOT stale(...)` form meant)
    AND (p_include_stale OR NOT f.stale_redshift);
$function$;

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
            SELECT array_agg(s.spectrum_id ORDER BY s.spectrum_id)
            FROM targets t
            JOIN spectra s ON s.target_name = t.target_name
            WHERE t.object_id = NEW.object_id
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

CREATE OR REPLACE FUNCTION public.sync_line_fit_spectrum_scope()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
    SELECT s.program_slug, s.observation
      INTO NEW.program_slug, NEW.observation
      FROM spectra s
     WHERE s.spectrum_id = NEW.spectrum_id
       FOR SHARE;  -- see the concurrency note above
    -- No parent spectrum: both land NULL and the NOT NULL constraints reject
    -- the row (as does the spectrum_id FK).
    RETURN NEW;
END;
$function$;

CREATE OR REPLACE FUNCTION public.sync_line_object()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
  NEW.object_id := (SELECT t.object_id
                      FROM public.spectra s
                      JOIN public.targets t ON t.target_name = s.target_name
                     WHERE s.spectrum_id = NEW.spectrum_id
                     FOR SHARE OF s, t);
  RETURN NEW;
END;
$function$;

CREATE OR REPLACE FUNCTION public.sync_object_is_public()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
  -- Lock every referenced program row (public or not) so a concurrent flip
  -- of any of them waits for this row, or this row waits for it.
  NEW.is_public := COALESCE(
    (SELECT bool_or(l.is_public)
       FROM (SELECT p.is_public FROM programs p
              WHERE p.program_slug = ANY(NEW.programs) FOR SHARE) l),
    false);
  RETURN NEW;
END;
$function$;

CREATE OR REPLACE FUNCTION public.sync_observation_pointings()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
    DELETE FROM pointings WHERE observation = NEW.observation;
    INSERT INTO pointings SELECT * FROM pointings_from_jsonb(NEW.observation, NEW.pointings);
    RETURN NULL;
END;
$function$;

CREATE OR REPLACE FUNCTION public.sync_photometry_object()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
  NEW.object_id := (SELECT m.object_id
                      FROM public.catalog_matches m
                     WHERE m.match_id = NEW.match_id
                     FOR SHARE);
  RETURN NEW;
END;
$function$;

CREATE OR REPLACE FUNCTION public.sync_photometry_to_objects (
  p_field text
)
  RETURNS integer
  LANGUAGE plpgsql
  SECURITY DEFINER
  AS $function$
DECLARE
  n_updated INTEGER;
BEGIN
  -- Update objects that have linked photometry
  WITH phot AS (
    SELECT DISTINCT ON (op.object_id)
      op.object_id,
      op.photo_z,
      op.photo_z_err_lo,
      op.photo_z_err_hi
    FROM catalog_matches op
    WHERE op.field = p_field AND op.object_id IS NOT NULL
    ORDER BY op.object_id, op.updated_at DESC
  )
  UPDATE objects o
  SET photo_z = phot.photo_z,
      photo_z_err_lo = phot.photo_z_err_lo,
      photo_z_err_hi = phot.photo_z_err_hi,
      has_photometry = TRUE
  FROM phot
  WHERE o.object_id = phot.object_id;

  GET DIAGNOSTICS n_updated = ROW_COUNT;

  -- Clear photometry flags for objects in this field that have no linked photometry
  UPDATE objects o
  SET photo_z = NULL,
      photo_z_err_lo = NULL,
      photo_z_err_hi = NULL,
      has_photometry = FALSE
  WHERE o.field = p_field
    AND o.has_photometry = TRUE
    AND NOT EXISTS (
      SELECT 1 FROM catalog_matches op
      WHERE op.object_id = o.object_id
    );

  RETURN n_updated;
END;
$function$;

CREATE OR REPLACE FUNCTION public.sync_row_is_public()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
  NEW.is_public := COALESCE(
    (SELECT p.is_public FROM programs p WHERE p.program_slug = NEW.program_slug FOR SHARE),
    false);
  RETURN NEW;
END;
$function$;

CREATE OR REPLACE FUNCTION public.sync_shutter_publication()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
    NEW.has_published_spectrum := COALESCE(
        (SELECT t.has_published_spectrum FROM targets t WHERE t.target_name = NEW.target_name),
        true);
    RETURN NEW;
END;
$function$;

CREATE OR REPLACE FUNCTION public.sync_snapshot_begin (
  p_format_version integer
)
  RETURNS SETOF public.sync_snapshots
  LANGUAGE sql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_catalog'
  AS $function$
  UPDATE public.sync_snapshots
     SET status = 'failed', error = 'abandoned: still building after 15 minutes'
   WHERE status = 'building' AND created_at < now() - interval '15 minutes';

  INSERT INTO public.sync_snapshots (started_at, format_version, public_programs)
  SELECT LEAST(
           now(),
           COALESCE((SELECT min(a.xact_start)
                     FROM pg_stat_activity a
                     WHERE a.backend_type = 'client backend'
                       AND a.pid <> pg_backend_pid()
                       AND a.xact_start IS NOT NULL), now())
         ) - interval '5 minutes',
         p_format_version,
         COALESCE((SELECT array_agg(program_slug ORDER BY program_slug)
                   FROM public.programs WHERE is_public), '{}'::text[])
  RETURNING *;
$function$;

CREATE OR REPLACE FUNCTION public.sync_spectra_target_scope()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
BEGIN
    SELECT t.program_slug, t.observation
      INTO NEW.program_slug, NEW.observation
      FROM targets t
     WHERE t.target_name = NEW.target_name
       FOR SHARE;  -- see the concurrency note above
    -- No parent row: both land NULL and the NOT NULL constraints reject the
    -- row (the FK spectra_target_id_fkey would too). No RAISE needed here.
    RETURN NEW;
END;
$function$;

CREATE VIEW "catalog"."fields" WITH (security_barrier=true) AS  SELECT field,
    display_name,
    center_ra AS ra,
    center_dec AS "dec",
    filters,
    tiles,
    epochs,
    jwst_program_ids,
    coverage_area_arcmin2
   FROM public.fields f
  WHERE (EXISTS ( SELECT 1
           FROM public.mosaics ms
          WHERE ((ms.field = f.field) AND (ms.deploy_status = 'published'::text))));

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
  WHERE (s.is_public AND (s.deploy_status = 'published'::text));

CREATE VIEW "catalog"."lines" WITH (security_barrier=true) AS  SELECT l.spectrum_id,
    s.spectrum_name,
    f.fit_object_name,
    l.object_id,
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
   FROM ((public.lines l
     JOIN public.line_fits f ON ((f.spectrum_id = l.spectrum_id)))
     JOIN public.spectra s ON ((s.spectrum_id = l.spectrum_id)))
  WHERE (s.is_public AND (s.deploy_status = 'published'::text));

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
   FROM ( VALUES ('objects'::text,'object_id'::text,1,'int64'::text,NULL::text,'Numeric identifier: the key of this table. spectra.object_id, lines.object_id, catalog_matches.object_id and photometry.object_id refer to it. Only valid within this catalog; not intended for long-term reference.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'object_name'::text,2,'string'::text,NULL::text,'Coordinate-based object name. spectra.object_name, line_fits.fit_object_name and lines.fit_object_name refer to it.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'field'::text,3,'string'::text,NULL::text,'Field the object is in.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'ra'::text,4,'float64'::text,'deg'::text,'Right ascension (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'dec'::text,5,'float64'::text,'deg'::text,'Declination (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'programs'::text,6,'list'::text,NULL::text,'CAMPFIRE programs with a spectrum of this object in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'observations'::text,7,'list'::text,NULL::text,'Observations with a spectrum of this object in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'gratings'::text,8,'list'::text,NULL::text,'Gratings of the object''s spectra in this catalog (see filters for the filter of each).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'filters'::text,9,'list'::text,NULL::text,'Filters of the object''s spectra in this catalog. Together with gratings: one grating observed with two filters shows once there and twice here.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'n_targets'::text,10,'int64'::text,NULL::text,'Number of targets (one per observation that placed a shutter on the object) with a spectrum in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'n_spectra'::text,11,'int64'::text,NULL::text,'Number of spectra of this object in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'max_snr'::text,12,'float64'::text,NULL::text,'Highest signal_to_noise among the object''s spectra in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'max_exposure_time'::text,13,'float64'::text,'s'::text,'Longest exposure_time among the object''s spectra in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'has_photometry'::text,14,'bool'::text,NULL::text,'Whether the object is matched to a source of a photometric catalog (see the photometry table).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'photo_z'::text,15,'float64'::text,NULL::text,'Photometric redshift of the matched catalog source.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'photo_z_err_lo'::text,16,'float64'::text,NULL::text,'Lower uncertainty of photo_z.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'photo_z_err_hi'::text,17,'float64'::text,NULL::text,'Upper uncertainty of photo_z.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'redshift'::text,18,'float64'::text,NULL::text,'The object''s best available redshift: redshift_inspected when an inspector set one, else redshift_auto. Empty when redshift_quality is 1 (impossible to determine).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'redshift_quality'::text,19,'int64'::text,NULL::text,'Visual inspection grade of the redshift.'::text,false,ARRAY['catalog'::text, 'release'::text],'{"0": "not inspected", "1": "impossible to determine", "2": "tentative", "3": "probable", "4": "secure"}'::jsonb,NULL::jsonb), ('objects'::text,'redshift_source'::text,20,'string'::text,NULL::text,'Where the redshift comes from. A spectrum name (spectra.spectrum_name): it is that spectrum''s automatic redshift, and the spectrum is in this catalog. ''manual'': an inspector set it. ''external'': it comes from outside this catalog, likely proprietary spectra. Empty when the object has no redshift.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'redshift_inspected'::text,21,'float64'::text,NULL::text,'Redshift set at inspection (typed, or the automatic redshift accepted at inspection). Empty when not inspected.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'inspected_used_auto'::text,22,'bool'::text,NULL::text,'True when redshift_inspected is the automatic redshift (accepted at inspection), false when an inspector overrode it manually.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'redshift_auto'::text,23,'float64'::text,NULL::text,'Automatic redshift: the template-fit redshift of the object''s best spectrum (PRISM preferred, then the medium and high-resolution gratings; a grating redshift that agrees with the PRISM one replaces it).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'redshift_auto_spectrum_id'::text,24,'int64'::text,NULL::text,'Numeric identifier (spectra.spectrum_id) of the spectrum redshift_auto was taken from. Empty when that spectrum is not in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'last_inspected_at'::text,25,'timestamp'::text,NULL::text,'Time of the last inspection (UTC, ISO 8601).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'last_inspected_by'::text,26,'string'::text,NULL::text,'Name of the inspector at the last inspection.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('objects'::text,'reviewed_spectrum_ids'::text,27,'list<int64>'::text,NULL::text,'Numeric identifiers (spectra.spectrum_id) of the spectra of this catalog that were available to the inspector at the last inspection.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'spectrum_id'::text,1,'int64'::text,NULL::text,'Numeric identifier: the key of this table. line_fits.spectrum_id and lines.spectrum_id refer to it. Only valid within this catalog; not intended for long-term reference.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'spectrum_name'::text,2,'string'::text,NULL::text,'Spectrum name: observation, grating, filter and MSA ID. files.spectrum_name, line_fits.spectrum_name and lines.spectrum_name refer to it.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'target_name'::text,3,'string'::text,NULL::text,'Target name: the observation and MSA ID.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'object_id'::text,4,'int64'::text,NULL::text,'Numeric identifier of the object this spectrum belongs to (objects.object_id). Empty if the target has no object.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'object_name'::text,5,'string'::text,NULL::text,'Name of that object (objects.object_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'program_slug'::text,6,'string'::text,NULL::text,'Program the spectrum comes from.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'observation'::text,7,'string'::text,NULL::text,'Observation the spectrum comes from.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'field'::text,8,'string'::text,NULL::text,'Field of the target.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'grating'::text,9,'string'::text,NULL::text,'NIRSpec disperser.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'filter'::text,10,'string'::text,NULL::text,'NIRSpec filter.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'signal_to_noise'::text,11,'float64'::text,NULL::text,'Peak signal-to-noise of the extracted 1D spectrum.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'exposure_time'::text,12,'float64'::text,'s'::text,'Effective exposure time (FITS keyword EFFEXPTM).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'redshift_auto'::text,13,'float64'::text,NULL::text,'Redshift derived from automatic template-fitting of this spectrum.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'chi2_min'::text,14,'float64'::text,NULL::text,'Chi-squared of the best template fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'confidence'::text,15,'float64'::text,NULL::text,'Confidence of the template-fit redshift.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'dq_flags'::text,16,'int64'::text,NULL::text,'Data quality flags applied to the spectrum (bitmask; the bits are listed in docs/data-model.md).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,'{"1": "chip_gap: spectrum affected by a detector chip gap", "2": "contamination: contamination from a nearby source or open shutter", "4": "stuck_shutter: possible stuck closed shutter", "8": "multiple_sources: multiple sources in the slitlet", "16": "no_detection: no source detected in the spectrum", "32": "low_snr: low signal-to-noise ratio", "64": "spectral_overlap: spectral overlap in a grating spectrum", "128": "prism_corrupted: PRISM data corrupted or unusable", "256": "grating_corrupted: grating data corrupted or unusable"}'::jsonb), ('spectra'::text,'date_obs'::text,17,'string'::text,NULL::text,'Date of the observation.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'reduced_at'::text,18,'timestamp'::text,NULL::text,'Time the spectrum was reduced (UTC).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'cfpipe_version'::text,19,'string'::text,NULL::text,'Version of the CAMPFIRE pipeline that reduced it.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'jwst_version'::text,20,'string'::text,NULL::text,'Version of the jwst calibration package.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'crds_context'::text,21,'string'::text,NULL::text,'CRDS calibration context.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'file_size'::text,22,'int64'::text,'byte'::text,'Size of the spec.fits file.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'file_hash'::text,23,'string'::text,NULL::text,'sha256 of the spec.fits as reduced (including all header info).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('spectra'::text,'science_hash'::text,24,'string'::text,NULL::text,'sha256 of the science content within spec.fits (extensions with data, science-relevant header keywords).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'spectrum_id'::text,1,'int64'::text,NULL::text,'Numeric identifier of the fitted spectrum (spectra.spectrum_id): the key of this table.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'spectrum_name'::text,2,'string'::text,NULL::text,'Name of the fitted spectrum (spectra.spectrum_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'target_name'::text,3,'string'::text,NULL::text,'Target of the fitted spectrum (spectra.target_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'fit_object_name'::text,4,'string'::text,NULL::text,'Name of the object the redshift was taken from (objects.object_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'program_slug'::text,5,'string'::text,NULL::text,'Program the spectrum comes from.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'observation'::text,6,'string'::text,NULL::text,'Observation the spectrum comes from.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'grating'::text,7,'string'::text,NULL::text,'NIRSpec disperser.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'z_used'::text,8,'float64'::text,NULL::text,'Redshift the lines were fit at.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'z_source'::text,9,'string'::text,NULL::text,'Where z_used came from: ''inspected'' (the object''s redshift at the time) or ''auto'' (the spectrum''s template-fit redshift).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'z_quality'::text,10,'int64'::text,NULL::text,'Inspection grade of the object when the fit was made.'::text,false,ARRAY['catalog'::text, 'release'::text],'{"0": "not inspected", "1": "impossible to determine", "2": "tentative", "3": "probable", "4": "secure"}'::jsonb,NULL::jsonb), ('line_fits'::text,'z_fit'::text,11,'float64'::text,NULL::text,'Redshift from the global line velocity.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'z_fit_err'::text,12,'float64'::text,NULL::text,'Uncertainty of z_fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'dv'::text,13,'float64'::text,'km / s'::text,'Global velocity offset of the lines relative to z_used.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'dv_err'::text,14,'float64'::text,'km / s'::text,'Uncertainty of dv.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'sigma_v'::text,15,'float64'::text,'km / s'::text,'Global intrinsic velocity dispersion of the lines.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'sigma_v_err'::text,16,'float64'::text,'km / s'::text,'Uncertainty of sigma_v.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'kin_source'::text,17,'string'::text,NULL::text,'How the global kinematics were set: ''anchor'' (from the strongest line complexes), ''default'', or ''none''.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'n_lines'::text,18,'int64'::text,NULL::text,'Number of lines with a flux measurement.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'n_detected'::text,19,'int64'::text,NULL::text,'Number of lines above the detection threshold.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'n_broad'::text,20,'int64'::text,NULL::text,'Number of accepted broad components.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'chi2'::text,21,'float64'::text,NULL::text,'Chi-squared summed over the fitted windows.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'dof'::text,22,'int64'::text,NULL::text,'Degrees of freedom summed over the fitted windows.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'f_lsf'::text,23,'float64'::text,NULL::text,'Scale applied to the nominal resolution curve for the line-spread function.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'fit_version'::text,24,'string'::text,NULL::text,'Version of the line-fit algorithm.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'cfpipe_version'::text,25,'string'::text,NULL::text,'Version of the CAMPFIRE pipeline that made the fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'fitted_at'::text,26,'timestamp'::text,NULL::text,'Time of the fit (UTC).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'spectrum_hash'::text,27,'string'::text,NULL::text,'sha256 of the spectrum file the fit was made on.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'spectrum_science_hash'::text,28,'string'::text,NULL::text,'Science-content sha256 of that spectrum file.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'stale_redshift'::text,29,'bool'::text,NULL::text,'True when the object''s redshift or grade has changed since the fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('line_fits'::text,'stale_spectrum'::text,30,'bool'::text,NULL::text,'True when the spectrum has been re-reduced since the fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'spectrum_id'::text,1,'int64'::text,NULL::text,'Numeric identifier of the fitted spectrum (spectra.spectrum_id, line_fits.spectrum_id).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'spectrum_name'::text,2,'string'::text,NULL::text,'Name of the fitted spectrum (spectra.spectrum_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'fit_object_name'::text,3,'string'::text,NULL::text,'Name of the object the fit''s redshift was taken from (objects.object_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'object_id'::text,4,'int64'::text,NULL::text,'Numeric identifier of the object the fitted spectrum belongs to (objects.object_id).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'line'::text,5,'string'::text,NULL::text,'Line name (e.g. OIII5007). A doublet total has its own name.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'label'::text,6,'string'::text,NULL::text,'Display label of the line.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'component'::text,7,'string'::text,NULL::text,'''narrow'', ''broad'' or ''doublet''.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'wave_rest'::text,8,'float64'::text,'Angstrom'::text,'Rest wavelength (vacuum).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'wave_obs'::text,9,'float64'::text,'um'::text,'Observed wavelength of the fitted line.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'flux'::text,10,'float64'::text,'erg / (s cm2)'::text,'Line flux.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'flux_err'::text,11,'float64'::text,'erg / (s cm2)'::text,'Uncertainty of flux.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'snr'::text,12,'float64'::text,NULL::text,'flux / flux_err.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'ew_rest'::text,13,'float64'::text,'Angstrom'::text,'Rest-frame equivalent width. Empty when the continuum is undetected (flags bit 128).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'ew_rest_err'::text,14,'float64'::text,'Angstrom'::text,'Uncertainty of ew_rest.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'cont'::text,15,'float64'::text,'erg / (s cm2 Angstrom)'::text,'Continuum flux density at the line.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'cont_err'::text,16,'float64'::text,'erg / (s cm2 Angstrom)'::text,'Uncertainty of cont.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'dv'::text,17,'float64'::text,'km / s'::text,'Velocity offset of the line relative to the fit''s z_used.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'dv_err'::text,18,'float64'::text,'km / s'::text,'Uncertainty of dv. Empty when dv was fixed.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'sigma_v'::text,19,'float64'::text,'km / s'::text,'Intrinsic velocity dispersion of the line.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'sigma_v_err'::text,20,'float64'::text,'km / s'::text,'Uncertainty of sigma_v. Empty when sigma_v was fixed.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'sigma_lsf_kms'::text,21,'float64'::text,'km / s'::text,'Instrumental dispersion (line-spread function) at the line.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'flags'::text,22,'int64'::text,NULL::text,'Bitmask describing how the line was fit (the bits are listed in docs/data-model.md).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,'{"1": "tied: flux is ratio-tied to its doublet primary", "2": "blended: unresolved, folded into a blend primary; no flux of its own", "4": "blend: this line''s flux includes blended companions", "8": "edge: fit window truncated by the valid wavelength range", "16": "kin_global: velocity offset and width fixed to the spectrum''s global kinematics", "32": "kin_default: velocity offset and width fixed to defaults (no anchoring complex)", "64": "broad: a broad component was accepted on this line", "128": "no_continuum: continuum undetected at the line; no equivalent width", "256": "fit_failed: nonlinear refinement failed; the grid/linear solution is kept", "512": "masked: more than 30% of the window pixels were masked", "1024": "sigma_unresolved: intrinsic width not constrained by the line-spread function", "2048": "resolved: doublet total whose members were fit as separate components"}'::jsonb), ('lines'::text,'complex'::text,23,'int64'::text,NULL::text,'Index of the group of lines fitted together that this line belongs to, within its spectrum''s fit.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'blend_into'::text,24,'string'::text,NULL::text,'Name of the line this one is folded into when unresolved (flags bit 2).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'tied_to'::text,25,'string'::text,NULL::text,'Name of the line this one''s kinematics are tied to.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'members'::text,26,'list'::text,NULL::text,'For a doublet total: the two lines it was built from.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'chi2'::text,27,'float64'::text,NULL::text,'Chi-squared of the line''s complex (repeats on every line of the complex).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'dof'::text,28,'int64'::text,NULL::text,'Degrees of freedom of the line''s complex.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('lines'::text,'npix'::text,29,'int64'::text,NULL::text,'Number of pixels in the line''s complex.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'match_id'::text,1,'int64'::text,NULL::text,'Match number: the key of this table.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'object_id'::text,2,'int64'::text,NULL::text,'Numeric identifier of the matched object (objects.object_id).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'programs'::text,3,'list'::text,NULL::text,'CAMPFIRE programs with a spectrum of the object in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'field'::text,4,'string'::text,NULL::text,'Field of the catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'catalog_name'::text,5,'string'::text,NULL::text,'Name and version of the photometric catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'catalog_id'::text,6,'string'::text,NULL::text,'Source identifier in that catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'ra'::text,7,'float64'::text,'deg'::text,'Right ascension of the catalog source (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'dec'::text,8,'float64'::text,'deg'::text,'Declination of the catalog source (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'match_distance_arcsec'::text,9,'float64'::text,'arcsec'::text,'Separation between the object and the catalog source.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'photo_z'::text,10,'float64'::text,NULL::text,'Photometric redshift from the catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'photo_z_err_lo'::text,11,'float64'::text,NULL::text,'Lower uncertainty of photo_z.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'photo_z_err_hi'::text,12,'float64'::text,NULL::text,'Upper uncertainty of photo_z.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('catalog_matches'::text,'has_pz'::text,13,'bool'::text,NULL::text,'Whether the catalog provides a redshift probability distribution for the source.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'match_id'::text,1,'int64'::text,NULL::text,'Match number (catalog_matches.match_id).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'object_id'::text,2,'int64'::text,NULL::text,'Numeric identifier of the matched object (objects.object_id).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'band'::text,3,'string'::text,NULL::text,'Band, as the catalog names it (photometry_bands.band).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'flux'::text,4,'float64'::text,'uJy'::text,'Flux density in the band. Empty where the catalog has no measurement.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'flux_err'::text,5,'float64'::text,'uJy'::text,'Uncertainty of flux.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'snr'::text,6,'float64'::text,NULL::text,'flux / flux_err; empty when flux_err is missing or not positive.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('photometry'::text,'mag'::text,7,'float64'::text,'mag(AB)'::text,'AB magnitude, 23.9 - 2.5 log10(flux / uJy); empty for a flux that is not positive.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('photometry_bands'::text,'catalog_name'::text,1,'string'::text,NULL::text,'Photometric catalog, with its version (catalog_matches.catalog_name).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('photometry_bands'::text,'band'::text,2,'string'::text,NULL::text,'Band (photometry.band): the prefix of its <band>_flux and <band>_flux_err columns in the photometry_wide table.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('photometry_bands'::text,'wav'::text,3,'float64'::text,'um'::text,'Effective wavelength of the band.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('photometry_bands'::text,'wav_min'::text,4,'float64'::text,'um'::text,'Short-wavelength edge of the band.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('photometry_bands'::text,'wav_max'::text,5,'float64'::text,'um'::text,'Long-wavelength edge of the band.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('photometry_wide'::text,'match_id'::text,1,'int64'::text,NULL::text,'Match number: the key of this table.'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_wide'::text,'object_id'::text,2,'int64'::text,NULL::text,'Numeric identifier of the matched object (objects.object_id).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_wide'::text,'programs'::text,3,'list'::text,NULL::text,'CAMPFIRE programs with a spectrum of the object in the release.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_wide'::text,'field'::text,4,'string'::text,NULL::text,'Field of the catalog.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_wide'::text,'catalog_name'::text,5,'string'::text,NULL::text,'Name and version of the photometric catalog.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_wide'::text,'catalog_id'::text,6,'string'::text,NULL::text,'Source identifier in that catalog.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_wide'::text,'ra'::text,7,'float64'::text,'deg'::text,'Right ascension of the catalog source (ICRS).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_wide'::text,'dec'::text,8,'float64'::text,'deg'::text,'Declination of the catalog source (ICRS).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_wide'::text,'match_distance_arcsec'::text,9,'float64'::text,'arcsec'::text,'Separation between the object and the catalog source.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_wide'::text,'photo_z'::text,10,'float64'::text,NULL::text,'Photometric redshift from the catalog.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_wide'::text,'photo_z_err_lo'::text,11,'float64'::text,NULL::text,'Lower uncertainty of photo_z.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_wide'::text,'photo_z_err_hi'::text,12,'float64'::text,NULL::text,'Upper uncertainty of photo_z.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_wide'::text,'has_pz'::text,13,'bool'::text,NULL::text,'Whether the catalog provides a redshift probability distribution for the source.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_wide'::text,'<band>_flux'::text,14,'float64'::text,'uJy'::text,'Flux density in the band. Empty where the catalog has no measurement.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_wide'::text,'<band>_flux_err'::text,15,'float64'::text,'uJy'::text,'Uncertainty of the band''s flux.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_pz'::text,'match_id'::text,1,'int64'::text,NULL::text,'Match number (catalog_matches.match_id): the key of this table.'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_pz'::text,'object_id'::text,2,'int64'::text,NULL::text,'Numeric identifier of the object (objects.object_id).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_pz'::text,'object_name'::text,3,'string'::text,NULL::text,'Coordinate-based name of the object (objects.object_name).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_pz'::text,'catalog_name'::text,4,'string'::text,NULL::text,'Photometric catalog the fit comes from, with its version.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_pz'::text,'z_best'::text,5,'float64'::text,NULL::text,'Best-fit photometric redshift of the catalog.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_pz'::text,'chi2'::text,6,'float64'::text,NULL::text,'Chi-squared of the best fit.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_pz'::text,'z_grid_min'::text,7,'float64'::text,NULL::text,'Redshift of the first value of pz. Value i (from 0) is at z_grid_min + i * z_grid_step.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_pz'::text,'z_grid_step'::text,8,'float64'::text,NULL::text,'Redshift step between the values of pz.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_pz'::text,'pz'::text,9,'list<float64>'::text,NULL::text,'P(z) on evenly spaced redshifts over the range holding all but 0.0001 of the probability on each side, at most 256 values, on the scale of the catalog (not renormalized after resampling).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_pz'::text,'template_wav_min'::text,10,'float64'::text,'um'::text,'Observed wavelength of the first value of template_flux. Value i (from 0) is at template_wav_min * exp(i / template_resolution).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_pz'::text,'template_resolution'::text,11,'float64'::text,NULL::text,'Resolution of the template: wavelength over the spacing of its values.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('photometry_pz'::text,'template_flux'::text,12,'list<float64>'::text,'uJy'::text,'Flux density of the best-fit template, averaged over each wavelength bin, covering rest wavelengths 0.09 to 10 microns at z_best where the catalog''s template has them.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'program_slug'::text,1,'string'::text,NULL::text,'CAMPFIRE identifier of the program: the key of this table. spectra.program_slug and observations.program_slug refer to it.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'program_name'::text,2,'string'::text,NULL::text,'Name of the program.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'pi_name'::text,3,'string'::text,NULL::text,'Principal investigator(s) of the program.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'cycle'::text,4,'int64'::text,NULL::text,'JWST cycle of the program.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'jwst_program_ids'::text,5,'list<int64>'::text,NULL::text,'JWST program numbers (STScI) of the program''s observations in this catalog.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('programs'::text,'description'::text,6,'string'::text,NULL::text,'Short description of the program.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('observations'::text,'observation'::text,1,'string'::text,NULL::text,'CAMPFIRE identifier of the observation: the key of this table. spectra.observation refers to it.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('observations'::text,'program_slug'::text,2,'string'::text,NULL::text,'Program of the observation (programs.program_slug).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('observations'::text,'field'::text,3,'string'::text,NULL::text,'Field the observation is in.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('observations'::text,'jwst_program_id'::text,4,'int64'::text,NULL::text,'JWST program number (STScI) of the observation.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('observations'::text,'n_pointings'::text,5,'int64'::text,NULL::text,'Number of MSA pointings of the observation.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'observation'::text,1,'string'::text,NULL::text,'Observation the pointing belongs to (observations.observation).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'pointing_id'::text,2,'int64'::text,NULL::text,'Number of the pointing within its observation, from 1: with observation, the key of this table. Only valid within this catalog.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'msa_metadata_id'::text,3,'int64'::text,NULL::text,'MSA metadata ID of the mask configuration (MSAMETID; the smallest, when the pointing''s exposures carry several).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'msa_metadata_file'::text,4,'string'::text,NULL::text,'Name of the MSA metadata file of the mask (MSAMETFL).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'visit_ids'::text,5,'list'::text,NULL::text,'JWST visit identifiers of the pointing. Empty for a pointing recorded by its mask alone.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'jwst_program_id'::text,6,'int64'::text,NULL::text,'JWST program number (STScI) the pointing was observed under.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'jwst_observation_ids'::text,7,'list'::text,NULL::text,'JWST observation numbers of the pointing within its program.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'ra'::text,8,'float64'::text,'deg'::text,'Right ascension of the center of the MSA (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'dec'::text,9,'float64'::text,'deg'::text,'Declination of the center of the MSA (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'position_angle'::text,10,'float64'::text,'deg'::text,'Position angle of the aperture, east of north.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'gratings'::text,11,'list'::text,NULL::text,'Dispersers observed at the pointing.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'filters'::text,12,'list'::text,NULL::text,'Filters observed at the pointing.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'n_exposures'::text,13,'int64'::text,NULL::text,'Number of exposures taken at the pointing.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'n_dithers'::text,14,'int64'::text,NULL::text,'Number of dither (nod) positions.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'exposure_time'::text,15,'float64'::text,'s'::text,'Total exposure time of the pointing, all dispersers together.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'date_obs_start'::text,16,'string'::text,NULL::text,'UTC start of the first exposure (ISO 8601).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'date_obs_end'::text,17,'string'::text,NULL::text,'UTC start of the last exposure (ISO 8601).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('pointings'::text,'footprint'::text,18,'list<float64>'::text,'deg'::text,'Outline of the four MSA quadrants on the sky: 32 numbers, the right ascension and declination of the four corners of quadrant 1, then of quadrants 2, 3 and 4.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'shutter_id'::text,1,'int64'::text,NULL::text,'Numeric identifier: the key of this table. Only valid within this catalog.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'target_name'::text,2,'string'::text,NULL::text,'Target the aperture was placed for (spectra.target_name).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'observation'::text,3,'string'::text,NULL::text,'Observation of the target (observations.observation).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'field'::text,4,'string'::text,NULL::text,'Field of the observation.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'source_id'::text,5,'int64'::text,NULL::text,'Source number of the target in the MSA configuration.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'ra'::text,6,'float64'::text,'deg'::text,'Right ascension of the aperture center (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'dec'::text,7,'float64'::text,'deg'::text,'Declination of the aperture center (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'position_angle'::text,8,'float64'::text,'deg'::text,'Position angle of the aperture on the sky, east of north.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'shutter_idx'::text,9,'int64'::text,NULL::text,'Index of the shutter within its slitlet.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'dither_id'::text,10,'int64'::text,NULL::text,'Nod position the row belongs to.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'shutter_state'::text,11,'string'::text,NULL::text,'Role of the shutter.'::text,false,ARRAY['catalog'::text, 'release'::text],'{"open": "open, on sky", "source": "holds the target", "stuck_closed": "failed closed"}'::jsonb,NULL::jsonb), ('shutters'::text,'aperture_name'::text,12,'string'::text,NULL::text,'Aperture: MSA for a micro-shutter, else the fixed slit (for example S200A2).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'aperture_width_arcsec'::text,13,'float64'::text,'arcsec'::text,'Extent of the aperture across the slit (dispersion direction).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('shutters'::text,'aperture_height_arcsec'::text,14,'float64'::text,'arcsec'::text,'Extent of the aperture along the slit (spatial direction).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'path'::text,1,'string'::text,NULL::text,'Path of the file within the release: the key of this table. download.sh saves the file there.'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'url'::text,2,'string'::text,NULL::text,'Address the file downloads from, signed out. Empty while the release''s copy is not made.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'size_bytes'::text,3,'int64'::text,'byte'::text,'Size of the file as it downloads.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'sha256'::text,4,'string'::text,NULL::text,'sha256 (hex) of the file as it downloads. Empty for a compressed mosaic whose download checksum is not recorded.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'product_type'::text,5,'string'::text,NULL::text,'Kind of product (e.g. nirspec_spec: the spectrum FITS file; nirspec_lines: the line-fit FITS file; <instrument>_mosaic: a mosaic; <instrument>_mosaic_manifest: what a mosaic was built from).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'instrument'::text,6,'string'::text,NULL::text,'Instrument the file is from: nirspec, or the imaging instrument (nircam, miri, ...). Empty for a file of no instrument.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'spectrum_name'::text,7,'string'::text,NULL::text,'Name of the spectrum the file belongs to (spectra.spectrum_name). Empty for field-level files.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'program_slug'::text,8,'string'::text,NULL::text,'Program the file comes from. Empty for field-level files.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'field'::text,9,'string'::text,NULL::text,'Field of the file, for imaging products.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'component'::text,10,'string'::text,NULL::text,'Part of the release the file belongs to (nirspec, or <instrument>/<field> for an imaging instrument''s files of the field).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'science_hash'::text,11,'string'::text,NULL::text,'sha256 of the science content, for spectrum and line-fit FITS files (spectra.science_hash).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('files'::text,'stamped'::text,12,'bool'::text,NULL::text,'True when the file''s FITS header carries the release name (CMPFRDR); its bytes then differ from the file as reduced (spectra.file_hash) by that one header card.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'instrument'::text,1,'string'::text,NULL::text,'Instrument of the mosaic (nircam, miri, ...).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'telescope'::text,2,'string'::text,NULL::text,'Telescope the instrument is on (JWST, HST).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'field'::text,3,'string'::text,NULL::text,'Field of the mosaic.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'tile'::text,4,'string'::text,NULL::text,'Tile of the field the mosaic covers (''full'': the whole field).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'filter'::text,5,'string'::text,NULL::text,'Filter of the mosaic.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'pixel_scale'::text,6,'string'::text,NULL::text,'Pixel scale of the mosaic (e.g. 30mas).'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'epoch'::text,7,'string'::text,NULL::text,'Epoch of a single-epoch mosaic. Empty for the mosaic of all epochs.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'sci_path'::text,8,'string'::text,NULL::text,'Path of the science image (files.path).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'err_path'::text,9,'string'::text,NULL::text,'Path of the uncertainty image (files.path).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'wht_path'::text,10,'string'::text,NULL::text,'Path of the weight image (files.path).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'srcmask_path'::text,11,'string'::text,NULL::text,'Path of the source mask (files.path).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaics'::text,'size_bytes'::text,12,'int64'::text,'byte'::text,'Size of the mosaic''s files together, as they download.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'instrument'::text,1,'string'::text,NULL::text,'Instrument of the mosaic (mosaics.instrument).'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'field'::text,2,'string'::text,NULL::text,'Field of the mosaic (mosaics.field).'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'tile'::text,3,'string'::text,NULL::text,'Tile of the mosaic (mosaics.tile).'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'filter'::text,4,'string'::text,NULL::text,'Filter of the mosaic (mosaics.filter).'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'pixel_scale'::text,5,'string'::text,NULL::text,'Pixel scale of the mosaic (mosaics.pixel_scale).'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'epoch'::text,6,'string'::text,NULL::text,'Epoch of the mosaic (mosaics.epoch). Empty for the mosaic of all epochs.'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'exposure'::text,7,'string'::text,NULL::text,'File name of the calibrated exposure that was drizzled into the mosaic.'::text,true,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'visit'::text,8,'string'::text,NULL::text,'Visit of the exposure (for JWST, the first part of its name: program, observation, visit). Empty when the telescope has no such unit.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'detector'::text,9,'string'::text,NULL::text,'Detector of the exposure.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'date_obs'::text,10,'string'::text,NULL::text,'Date of the exposure (UTC), from its header.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'program_id'::text,11,'string'::text,NULL::text,'Program of the exposure as its archive numbers it (a JWST or HST program ID), from its header.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'calibration_software_version'::text,12,'string'::text,NULL::text,'Version of the observatory''s calibration software the exposure was processed with.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'calibration_context'::text,13,'string'::text,NULL::text,'Reference-file context the exposure was calibrated with (for JWST, the CRDS context). Empty when the calibration records none.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'mosaic_pipeline_version'::text,14,'string'::text,NULL::text,'CAMPFIRE pipeline version that built the mosaic.'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('mosaic_inputs'::text,'manifest_path'::text,15,'string'::text,NULL::text,'Path of the mosaic''s manifest file, which holds the full record (files.path).'::text,false,ARRAY['release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'field'::text,1,'string'::text,NULL::text,'Field name: the key of this table. mosaics.field refers to it.'::text,true,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'display_name'::text,2,'string'::text,NULL::text,'Display name of the field.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'ra'::text,3,'float64'::text,'deg'::text,'Right ascension of the field center (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'dec'::text,4,'float64'::text,'deg'::text,'Declination of the field center (ICRS).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'filters'::text,5,'list'::text,NULL::text,'Filters of the field''s mosaics.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'tiles'::text,6,'list'::text,NULL::text,'Tiles of the field (mosaics.tile).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'epochs'::text,7,'list'::text,NULL::text,'Epochs of the field (mosaics.epoch).'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'jwst_program_ids'::text,8,'list<int64>'::text,NULL::text,'JWST program numbers (STScI) of the field''s imaging.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb), ('fields'::text,'coverage_area_arcmin2'::text,9,'float64'::text,'arcmin2'::text,'Area of the sky the field''s mosaics cover.'::text,false,ARRAY['catalog'::text, 'release'::text],NULL::jsonb,NULL::jsonb)) v(table_name, column_name, "position", type, unit, description, is_key, surfaces, value_labels, bit_labels);

CREATE VIEW "catalog"."model_tables" AS  SELECT table_name,
    data_models,
    "position",
    description,
    key,
    surfaces
   FROM ( VALUES ('objects'::text,ARRAY['spectroscopy/1'::text],1,'One row per object: a sky position observed by one or more spectra, with the collaboration''s redshift for it.'::text,ARRAY['object_id'::text],ARRAY['catalog'::text, 'release'::text]), ('spectra'::text,ARRAY['spectroscopy/1'::text],2,'One row per spectrum: one target observed with one grating in one observation.'::text,ARRAY['spectrum_id'::text],ARRAY['catalog'::text, 'release'::text]), ('line_fits'::text,ARRAY['spectroscopy/1'::text],3,'One row per emission-line fit of a spectrum: the redshift it was made at and its global results. The lines themselves are in the lines table. Joins to spectra on spectrum_id.'::text,ARRAY['spectrum_id'::text],ARRAY['catalog'::text, 'release'::text]), ('lines'::text,ARRAY['spectroscopy/1'::text],4,'One row per emission line of a line fit. Joins to line_fits and to spectra on spectrum_id.'::text,ARRAY['spectrum_id'::text, 'line'::text],ARRAY['catalog'::text, 'release'::text]), ('catalog_matches'::text,ARRAY['spectroscopy/1'::text],5,'One row per match of an object to a source of an external photometric catalog. Its fluxes are in the photometry table, one row per band.'::text,ARRAY['match_id'::text],ARRAY['catalog'::text, 'release'::text]), ('photometry'::text,ARRAY['spectroscopy/1'::text],6,'One row per band of each match of an object to a source of an external photometric catalog: that catalog''s flux in the band. Joins to catalog_matches on match_id; the band''s wavelengths are in photometry_bands (catalog_matches.catalog_name, band).'::text,ARRAY['match_id'::text, 'band'::text],ARRAY['catalog'::text, 'release'::text]), ('photometry_bands'::text,ARRAY['spectroscopy/1'::text],7,'One row per band of each photometric catalog in this catalog: the wavelength its fluxes (photometry.band, the <band>_flux columns of photometry_wide) are measured at. Joins to catalog_matches on catalog_name.'::text,ARRAY['catalog_name'::text, 'band'::text],ARRAY['catalog'::text, 'release'::text]), ('photometry_wide'::text,ARRAY['spectroscopy/1'::text],8,'One row per match of an object to a source of an external photometric catalog, with that catalog''s photometry.'::text,ARRAY['match_id'::text],ARRAY['release'::text]), ('photometry_pz'::text,ARRAY['spectroscopy/1'::text],9,'One row per photometry match that has a photometric-redshift fit from its catalog: the probability curve P(z) and the best-fit template at a fixed resolution. Joins to catalog_matches on match_id. The two list columns hold numbers, comma-separated.'::text,ARRAY['match_id'::text],ARRAY['release'::text]), ('programs'::text,ARRAY['spectroscopy/1'::text],10,'One row per program with a spectrum in this catalog: its name, principal investigator and JWST program numbers. Joins to spectra on program_slug.'::text,ARRAY['program_slug'::text],ARRAY['catalog'::text, 'release'::text]), ('observations'::text,ARRAY['spectroscopy/1'::text],11,'One row per observation with a spectrum in this catalog: a set of NIRSpec MSA pointings of one program in one field, reduced together. Joins to spectra on observation.'::text,ARRAY['observation'::text],ARRAY['catalog'::text, 'release'::text]), ('pointings'::text,ARRAY['spectroscopy/1'::text],12,'One row per NIRSpec MSA pointing of an observation in this catalog: one mask configuration observed in one visit, with where the instrument pointed, what was taken and the outline of the four MSA quadrants on the sky. Joins to observations on observation.'::text,ARRAY['observation'::text, 'pointing_id'::text],ARRAY['catalog'::text, 'release'::text]), ('shutters'::text,ARRAY['spectroscopy/1'::text],13,'One row per aperture placed on a target of this catalog: an MSA shutter of its slitlet at one nod position, or a fixed slit. Joins to spectra on target_name.'::text,ARRAY['shutter_id'::text],ARRAY['catalog'::text, 'release'::text]), ('files'::text,ARRAY['spectroscopy/1'::text, 'imaging-field/1'::text],14,'One row per file of the release: where it is, how large, and the sha256 that verifies it.'::text,ARRAY['path'::text],ARRAY['release'::text]), ('mosaics'::text,ARRAY['imaging-field/1'::text],15,'One row per mosaic: one filter of one instrument on one tile at one pixel scale (and epoch), with the path of each of its images in the files table. An epoch whose mosaic is the mosaic of all epochs has a row of its own that names the same files.'::text,ARRAY['instrument'::text, 'field'::text, 'tile'::text, 'filter'::text, 'pixel_scale'::text, 'epoch'::text],ARRAY['catalog'::text, 'release'::text]), ('mosaic_inputs'::text,ARRAY['imaging-field/1'::text],16,'One row per exposure that went into a mosaic, from the mosaic''s manifest file. The exposures are not files of the release; their names are the pipeline''s, which start with the archive''s exposure name.'::text,ARRAY['instrument'::text, 'field'::text, 'tile'::text, 'filter'::text, 'pixel_scale'::text, 'epoch'::text, 'exposure'::text],ARRAY['release'::text]), ('fields'::text,ARRAY['imaging-field/1'::text],17,'One row per imaging field with a published mosaic: its center and the filters, tiles and epochs of its mosaics. Joins to mosaics on field.'::text,ARRAY['field'::text],ARRAY['catalog'::text, 'release'::text])) v(table_name, data_models, "position", description, key, surfaces);

CREATE VIEW "catalog"."model_version" AS  SELECT major,
    minor
   FROM ( VALUES (1,0)) v(major, minor);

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
  WHERE (deploy_status = 'published'::text)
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
     CROSS JOIN LATERAL ( SELECT array_agg(DISTINCT s.program_slug ORDER BY s.program_slug) FILTER (WHERE s.is_public) AS programs,
            array_agg(DISTINCT s.observation ORDER BY s.observation) FILTER (WHERE s.is_public) AS observations,
            array_agg(DISTINCT s.grating ORDER BY s.grating) FILTER (WHERE s.is_public) AS gratings,
            array_agg(DISTINCT s.filter ORDER BY s.filter) FILTER (WHERE s.is_public) AS filters,
            count(DISTINCT s.target_name) FILTER (WHERE s.is_public) AS n_targets,
            count(*) FILTER (WHERE s.is_public) AS n_spectra,
            max(s.signal_to_noise) FILTER (WHERE s.is_public) AS max_snr,
            max(s.exposure_time) FILTER (WHERE s.is_public) AS max_exposure_time,
            array_agg(s.spectrum_id) FILTER (WHERE s.is_public) AS visible_ids,
            array_agg(s.spectrum_id ORDER BY s.spectrum_id) AS member_ids,
            array_agg(s.spectrum_name ORDER BY s.spectrum_id) AS member_names,
            array_agg(s.redshift_auto ORDER BY s.spectrum_id) AS member_z_autos,
            array_agg(s.is_public ORDER BY s.spectrum_id) AS member_in_view
           FROM (public.targets t
             JOIN public.spectra s ON ((s.target_name = t.target_name)))
          WHERE ((t.object_id = o.object_id) AND (s.deploy_status = 'published'::text))) a)
  WHERE (o.is_public AND o.is_active AND o.has_published_spectrum);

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
  WHERE (EXISTS ( SELECT 1
           FROM public.programs p
          WHERE ((p.program_slug = ob.program_slug) AND p.is_public)));

CREATE VIEW "catalog"."photometry_bands" WITH (security_barrier=true) AS  SELECT DISTINCT ON (m.catalog_name, p.band) m.catalog_name,
    p.band,
    p.wav,
    p.wav_min,
    p.wav_max
   FROM ((public.photometry p
     JOIN public.catalog_matches m ON ((m.match_id = p.match_id)))
     JOIN public.objects o ON ((o.object_id = m.object_id)))
  WHERE (o.is_public AND o.is_active AND o.has_published_spectrum)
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
          WHERE ((m.match_id = p.match_id) AND o.is_public AND o.is_active AND o.has_published_spectrum)));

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
           FROM (public.observations ob
             JOIN public.programs p ON ((p.program_slug = ob.program_slug)))
          WHERE ((ob.observation = pt.observation) AND p.is_public)));

CREATE VIEW "catalog"."programs" WITH (security_barrier=true) AS  SELECT program_slug,
    program_name,
    pi_name,
    cycle,
    COALESCE(( SELECT array_agg(DISTINCT ob.jwst_program_id ORDER BY ob.jwst_program_id) AS array_agg
           FROM public.observations ob
          WHERE (ob.program_slug = p.program_slug)), '{}'::integer[]) AS jwst_program_ids,
    description
   FROM public.programs p
  WHERE is_public;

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
    aperture_height_arcsec
   FROM public.shutters sh
  WHERE (EXISTS ( SELECT 1
           FROM public.targets t
          WHERE ((t.target_name = sh.target_name) AND t.is_public AND t.has_published_spectrum)));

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

CREATE VIEW "public"."line_fits_status" WITH (security_invoker=true) AS  SELECT f.spectrum_id,
    s.target_name,
    f.grating,
    f.program_slug,
    f.observation,
    f.z_used,
    f.z_source,
    f.z_quality,
    f.fit_object_name,
    f.object_version,
    f.fit_version,
    f.fitted_at,
    o.object_name AS current_object_name,
    o.redshift AS current_redshift,
    o.redshift_quality AS current_quality,
    o.version AS current_object_version,
    ((o.object_id IS NOT NULL) AND public.line_fit_stale_redshift(o.version, o.redshift_quality, (o.redshift)::double precision, f.object_version, f.z_quality, f.z_used)) AS stale_redshift,
    public.line_fit_stale_spectrum(s.file_hash, s.science_hash, f.spectrum_hash, f.spectrum_science_hash) AS stale_spectrum
   FROM (((public.line_fits f
     JOIN public.spectra s ON ((s.spectrum_id = f.spectrum_id)))
     LEFT JOIN public.targets t ON ((t.target_name = s.target_name)))
     LEFT JOIN public.objects o ON ((o.object_id = t.object_id)))
  WHERE ((o.object_id IS NULL) OR (o.is_active = true));

REVOKE ALL ON TABLE "public"."line_fits_status" FROM "anon";

CREATE VIEW "public"."spectrum_flag_summary" WITH (security_invoker=true) AS  SELECT s.spectrum_id,
    s.target_name,
    s.grating,
    array_agg(DISTINCT fd.label) FILTER (WHERE ((fd.category = 'dq_flags'::text) AND ((s.dq_flags & fd.value) > 0))) AS dq_flags_labels
   FROM (public.spectra s
     CROSS JOIN public.flag_definitions fd)
  WHERE ((s.deploy_status = 'published'::text) OR public.is_admin())
  GROUP BY s.spectrum_id, s.target_name, s.grating;

REVOKE ALL ON TABLE "public"."spectrum_flag_summary" FROM "anon";

CREATE MATERIALIZED VIEW "public"."mv_programs_overview"
  AS  SELECT p.program_slug,
    p.program_name,
    p.pi_name,
    p.description,
    p.is_public,
    p.cycle,
    COALESCE(stats.target_count, (0)::bigint) AS target_count,
    COALESCE(stats.gratings, ARRAY[]::text[]) AS gratings,
    COALESCE(stats.fields, ARRAY[]::text[]) AS fields,
    COALESCE(stats.observations, ARRAY[]::text[]) AS observations,
    COALESCE(pids.jwst_pids, ARRAY[]::integer[]) AS jwst_pids,
    COALESCE(pids.n_observations, (0)::bigint) AS n_observations,
    last_red.last_reduced_at
   FROM (((public.programs p
     LEFT JOIN ( SELECT t.program_slug,
            count(DISTINCT t.target_name) AS target_count,
            array_agg(DISTINCT s.grating ORDER BY s.grating) FILTER (WHERE (s.grating IS NOT NULL)) AS gratings,
            array_agg(DISTINCT t.field ORDER BY t.field) AS fields,
            array_agg(DISTINCT t.observation ORDER BY t.observation) AS observations
           FROM (public.targets t
             LEFT JOIN public.spectra s ON (((s.target_name = t.target_name) AND (s.deploy_status = 'published'::text))))
          GROUP BY t.program_slug) stats ON ((p.program_slug = stats.program_slug)))
     LEFT JOIN ( SELECT observations.program_slug,
            array_agg(DISTINCT observations.jwst_program_id ORDER BY observations.jwst_program_id) AS jwst_pids,
            count(*) AS n_observations
           FROM public.observations
          GROUP BY observations.program_slug) pids ON ((p.program_slug = pids.program_slug)))
     LEFT JOIN ( SELECT o.program_slug,
            max(d.reduced_at) AS last_reduced_at
           FROM (public.observations o
             JOIN public.deployments d ON ((d.observation = o.observation)))
          WHERE (d.source_ids_filter IS NULL)
          GROUP BY o.program_slug) last_red ON ((p.program_slug = last_red.program_slug)))
  WHERE (p.retired_at IS NULL);

REVOKE ALL ON TABLE "public"."mv_programs_overview" FROM "anon";

CREATE UNIQUE INDEX mv_programs_overview_slug ON public.mv_programs_overview USING btree (program_slug);

CREATE TRIGGER journal_sync_deletions_trigger AFTER DELETE ON public.catalog_matches
  REFERENCING OLD TABLE AS old_rows FOR EACH STATEMENT EXECUTE FUNCTION public.journal_sync_deletions (
  'photometry',
  'match_id'
);

CREATE TRIGGER journal_sync_deletions_trigger AFTER DELETE ON public.objects REFERENCING OLD TABLE AS old_rows FOR EACH STATEMENT EXECUTE FUNCTION public.journal_sync_deletions (
  'objects',
  'object_id'
);

CREATE TRIGGER journal_sync_deletions_trigger AFTER DELETE ON public.spectra REFERENCING OLD TABLE AS old_rows FOR EACH STATEMENT EXECUTE FUNCTION public.journal_sync_deletions (
  'spectra',
  'spectrum_id'
);

CREATE POLICY "insert_audit_by_access" ON "public"."flag_audit_log"
  FOR INSERT
  TO "authenticated"
  WITH CHECK ((((target_id IS NOT NULL) AND (target_id IN ( SELECT t.target_id
   FROM public.targets t
  WHERE
    ((t.program_slug = ANY (( SELECT public.accessible_program_slugs() AS accessible_program_slugs)::text[])) AND (t.has_published_spectrum OR ( SELECT public.is_admin() AS
    is_admin)))))) OR ((object_id IS NOT NULL) AND (object_id IN ( SELECT o.object_id
   FROM public.objects o
  WHERE
    ((o.programs && ( SELECT public.accessible_program_slugs() AS accessible_program_slugs)) AND (o.has_published_spectrum OR ( SELECT public.is_admin() AS is_admin)) AND
    (o.is_active OR ( SELECT public.is_admin() AS is_admin)))))) OR ((spectrum_id IS NOT NULL) AND (spectrum_id IN ( SELECT s.spectrum_id
   FROM (public.spectra s
     JOIN public.targets t ON ((t.target_name = s.target_name)))
  WHERE
    ((t.program_slug = ANY (( SELECT public.accessible_program_slugs() AS accessible_program_slugs)::text[])) AND ((s.deploy_status = 'published'::text) OR ( SELECT
    public.is_admin() AS is_admin))))))));

CREATE POLICY "select_audit_by_access" ON "public"."flag_audit_log"
  FOR SELECT
  TO "authenticated"
  USING ((( SELECT (NOT public.is_link_account())) AND (((target_id IS NOT NULL) AND (target_id IN ( SELECT t.target_id
   FROM public.targets t
  WHERE
    ((t.program_slug = ANY (( SELECT public.accessible_program_slugs() AS accessible_program_slugs)::text[])) AND (t.has_published_spectrum OR ( SELECT public.is_admin() AS
    is_admin)))))) OR ((object_id IS NOT NULL) AND (object_id IN ( SELECT o.object_id
   FROM public.objects o
  WHERE
    ((o.programs && ( SELECT public.accessible_program_slugs() AS accessible_program_slugs)) AND (o.has_published_spectrum OR ( SELECT public.is_admin() AS is_admin)) AND
    (o.is_active OR ( SELECT public.is_admin() AS is_admin)))))) OR ((spectrum_id IS NOT NULL) AND (spectrum_id IN ( SELECT s.spectrum_id
   FROM (public.spectra s
     JOIN public.targets t ON ((t.target_name = s.target_name)))
  WHERE
    ((t.program_slug = ANY (( SELECT public.accessible_program_slugs() AS accessible_program_slugs)::text[])) AND ((s.deploy_status = 'published'::text) OR ( SELECT
    public.is_admin() AS is_admin)))))))));

CREATE POLICY "select_list_members" ON "public"."object_list_members"
  FOR SELECT
  TO "authenticated"
  USING
    ((( SELECT (NOT public.is_link_account())) AND (list_id IN ( SELECT public.viewable_list_ids() AS viewable_list_ids)) AND (((object_id IS NULL) AND (list_id IN ( SELECT
    public.member_editable_list_ids() AS member_editable_list_ids))) OR (object_id IN ( SELECT o.object_id
   FROM public.objects o
  WHERE
    ((o.programs && ( SELECT public.accessible_program_slugs() AS accessible_program_slugs)) AND (o.has_published_spectrum OR ( SELECT public.is_admin() AS is_admin)) AND
    (o.is_active OR ( SELECT public.is_admin() AS is_admin))))))));

CREATE POLICY "accessible_programs_select" ON "public"."programs"
  FOR SELECT
  TO "authenticated"
  USING (
CASE
    WHEN ( SELECT public.is_link_account() AS is_link_account) THEN (program_slug = ANY (( SELECT public.accessible_program_slugs() AS accessible_program_slugs)::text[]))
    ELSE ((is_public = true) OR (program_slug IN ( SELECT upa.program_slug
       FROM public.user_program_access upa
      WHERE (upa.user_id = ( SELECT auth.uid() AS uid)))))
END);

COMMENT ON COLUMN "public"."objects"."redshift" IS 'Generated column: NULL when redshift_quality = 1 (Impossible), otherwise COALESCE(redshift_inspected, redshift_auto).';

COMMENT ON COLUMN "public"."objects"."redshift_auto_spectrum_id" IS 'spectra.spectrum_id of the member spectrum redshift_auto was taken from, set with it by compute_object_redshift_auto(). NULL when redshift_auto is NULL.';

COMMENT ON COLUMN "public"."spectra"."filter" IS 'NIRSpec filter paired with grating (CLEAR, F070LP, F100LP, F170LP, F290LP; #683); (target_name, grating, filter) is the spectrum''s unique key. Written by deploy; filled from fits_path by set_spectrum_filter when NULL (spectrum_filter_from_path).';

COMMENT ON COLUMN "public"."storage_objects"."filter" IS 'Typed, indexed scope column for per-filter NIRCam products (nircam_exposure/_preview/_full, nircam_mosaic, nircam_expmap), denormalized from the campfire_layout key''s <field>/<filter>/ segment by deploy/row_for_key. NULL for NIRSpec and field-level products (no filter concept). Mirrors observation/field/spectrum_name — lets the registry filter/aggregate by filter without parsing keys.';

COMMENT ON COLUMN "public"."storage_objects"."spectrum_name" IS 'Typed, indexed scope column (not an FK). spectra.spectrum_name is GENERATED from fits_path and not uniquely constrained, so an FK would over-constrain; an index provides the joinability the registry needs.';

COMMENT ON FUNCTION "public"."catalog_model_version"() IS 'Version of the live catalog tables as (major, minor), from model/model.json (catalog.model_version reports the same). A new major is a breaking change (rename, removal, changed meaning); a minor adds columns or tables. Major 0 is the tables before the primary data model; major 1 the tables under its names.';

COMMENT ON FUNCTION
  "public"."catalog_query_objects"(jsonb, text[], boolean, text, text, text, integer, integer, boolean, text, double precision, text[], uuid, text, double precision, double
  precision,
  boolean,
  text, double precision, double precision, double precision, double precision, jsonb, jsonb, double precision, double precision, text, text, uuid) IS 'The objects list for a predicate tree (Catalog Read Model phase 3): the tree compiled into one selection that gives the count and the page in get_filtered_objects_paginated''s order, the page''s rows filled by key lookups, so the row shape, sort, paging and cursor are the legacy RPC''s (a line / band sort goes through catalog_match_ids() and get_filtered_objects_paginated(p_object_ids := ...)). p_line / p_band only drive the Line S/N and Mag columns and sorts, p_coord_ra / p_coord_dec only the distance column and sort (the legacy RPC runs with p_measurements_display_only, so none of them filters). The explicit scope goes through to the tree for a service-role caller.';

COMMENT ON FUNCTION
  "public"."catalog_query_spectra"(jsonb, text[], boolean, text, text, text, integer, integer, boolean, boolean, text, double precision, text[], text, double precision, double
  precision,
  boolean,
  text,
  double precision, double precision, double precision, double precision, jsonb, jsonb, uuid, double precision, double precision, text, text, uuid) IS 'The spectra list for a predicate tree rooted at spectra (Catalog Read Model phase 3): the tree compiled into one selection that gives the count and the page in get_filtered_spectra_paginated''s order, the page''s rows filled by key lookups, in its row shape. A line / band sort goes through catalog_match_ids() and get_filtered_spectra_paginated(p_spectrum_ids := ...).';

COMMENT ON FUNCTION "public"."dr_bytes_pending"(text, text, integer, boolean, text) IS 'One keyset page (by storage_key, at most 2000) of a data release''s members still to archive (P4c): pending, plus failed when asked, optionally under one key prefix; per member the source of its frozen bytes (the live key while it still holds them, else the retained archive copy, else NULL), a stamped archive object of the same science from another PUBLISHED (or withdrawn) release to reuse (D-P4-6), the registry metadata for the archive row, the tombstone of its copy target if a collection deleted that key lately (target_collected_at, P4e) and page_at, the server time the page was handed out, which the pass carries into its outcomes so dr_bytes_mark can refuse one whose key a collection deleted after. Admin or service_role.';

COMMENT ON FUNCTION "public"."list_members_edit"(uuid, text, text, text[], text[], boolean) IS 'Add or remove objects (by objects.object_name) on one of the user''s own lists, for POST /api/v1/lists/members. Service role only: checks can_comment, ownership and the caller''s program scope on the explicit user, and names that user to the audit trigger. Returns {error} or {list, action, changed, unchanged, conflict, not_found}.';

COMMENT ON FUNCTION "public"."redshift_source_rule"(numeric, numeric, boolean, integer[], integer, integer[], text[], double precision[], boolean[]) IS 'Where an object''s redshift comes from for a reader of some of its spectra (p_in_view): the name of the reader''s spectrum whose automatic redshift it is, ''manual'' (set by an inspector), ''external'' (not traceable to a spectrum the reader holds), or NULL. Shared by dr_object_redshift_source (a release) and catalog.objects (the live catalog).';

COMMENT ON INDEX "public"."idx_targets_target_id_trgm" IS 'Trigram index for fuzzy text search on target_name. Supports ILIKE with leading/trailing wildcards.
Example: WHERE target_name ILIKE ''%cosmos%'' will use this index.
Alternative: For prefix-only search, use text_pattern_ops index instead.';

COMMENT ON SCHEMA "catalog" IS 'The live CAMPFIRE catalog under the data model''s names: one view per table (catalog.model_tables), public rows only.';

COMMENT ON TABLE "public"."dr_line_fits" IS 'Frozen copy of line_fits (every live column, verbatim) for the fits of a data release''s frozen spectra, with stale_redshift / stale_spectrum computed inside the freeze snapshot. spectrum_id = the live spectra.spectrum_id at the freeze.';

COMMENT ON TABLE "public"."dr_objects" IS 'Frozen copy of objects (every live column, verbatim) for the active objects of a data release with a published member at the freeze, plus evidence_programs. object_id is the live objects.object_id at the time, object_name the public name.';

COMMENT ON TABLE "public"."dr_shutters" IS 'Frozen copy of shutters (every live column, verbatim) for the targets of a data release''s frozen spectra. target_name is the target''s name (targets.target_name), as on the live table.';

COMMENT ON TABLE "public"."dr_spectra" IS 'Frozen copy of spectra (every live column, verbatim) for the published members of a data release at the freeze. spectrum_id is the live spectra.spectrum_id at the time. Joins to dr_targets on (tag, target_name), like the live tables.';

COMMENT ON TABLE "public"."dr_targets" IS 'Frozen copy of targets (every live column, verbatim) for the targets of a data release''s frozen spectra. object_id is the live objects.object_id at the time (NULL or an unfrozen inactive object is possible, as live).';

COMMENT ON TABLE "public"."spectrum_exposures" IS 'NIRSpec nods-renderer grid (review loop P4). One row per canonical per-source spectrum-exposure (observation, exposure_root, nod, detector, source_id); deploy-populated, admin-only. exp_group is the pipeline CFEXPGRP grouping. Revived+revised from the epic-#210-B2 scaffold (dropped the spectra FK; re-keyed to observations.observation).';

COMMENT ON VIEW "catalog"."catalog_matches" IS 'One row per match of an object to a source of an external photometric catalog. Its fluxes are in the photometry table, one row per band.';

COMMENT ON VIEW "catalog"."fields" IS 'One row per imaging field with a published mosaic: its center and the filters, tiles and epochs of its mosaics. Joins to mosaics on field.';

COMMENT ON VIEW "catalog"."line_fits" IS 'One row per emission-line fit of a spectrum: the redshift it was made at and its global results. The lines themselves are in the lines table. Joins to spectra on spectrum_id.';

COMMENT ON VIEW "catalog"."lines" IS 'One row per emission line of a line fit. Joins to line_fits and to spectra on spectrum_id.';

COMMENT ON VIEW "catalog"."model_columns" IS 'The columns of the data model''s tables, in table order: type, unit, description, whether the column is part of the key, its surfaces, and the labels of an enumeration or a bitmask. A wide table''s per-band columns are one template row each (<band>_<field>).';

COMMENT ON VIEW "catalog"."model_tables" IS 'The tables of the data model, in model order: the data models that hold each, its description, its key and its surfaces (catalog: a view of this schema; release: a table of a data release).';

COMMENT ON VIEW "catalog"."model_version" IS 'Version of the live catalog''s tables as (major, minor): the same as public.catalog_model_version().';

COMMENT ON VIEW "catalog"."mosaics" IS 'One row per mosaic: one filter of one instrument on one tile at one pixel scale (and epoch), with the path of each of its images in the files table. An epoch whose mosaic is the mosaic of all epochs has a row of its own that names the same files.';

COMMENT ON VIEW "catalog"."objects" IS 'One row per object: a sky position observed by one or more spectra, with the collaboration''s redshift for it.';

COMMENT ON VIEW "catalog"."observations" IS 'One row per observation with a spectrum in this catalog: a set of NIRSpec MSA pointings of one program in one field, reduced together. Joins to spectra on observation.';

COMMENT ON VIEW "catalog"."photometry" IS 'One row per band of each match of an object to a source of an external photometric catalog: that catalog''s flux in the band. Joins to catalog_matches on match_id; the band''s wavelengths are in photometry_bands (catalog_matches.catalog_name, band).';

COMMENT ON VIEW "catalog"."photometry_bands" IS 'One row per band of each photometric catalog in this catalog: the wavelength its fluxes (photometry.band, the <band>_flux columns of photometry_wide) are measured at. Joins to catalog_matches on catalog_name.';

COMMENT ON VIEW "catalog"."pointings" IS 'One row per NIRSpec MSA pointing of an observation in this catalog: one mask configuration observed in one visit, with where the instrument pointed, what was taken and the outline of the four MSA quadrants on the sky. Joins to observations on observation.';

COMMENT ON VIEW "catalog"."programs" IS 'One row per program with a spectrum in this catalog: its name, principal investigator and JWST program numbers. Joins to spectra on program_slug.';

COMMENT ON VIEW "catalog"."shutters" IS 'One row per aperture placed on a target of this catalog: an MSA shutter of its slitlet at one nod position, or a fixed slit. Joins to spectra on target_name.';

COMMENT ON VIEW "catalog"."spectra" IS 'One row per spectrum: one target observed with one grating in one observation.';

GRANT EXECUTE
  ON FUNCTION
    "public"."catalog_query_objects"(jsonb, text[], boolean, text, text, text, integer, integer, boolean, text, double precision, text[], uuid, text, double precision, double
    precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, double precision, double precision, text, text, uuid)
  TO "authenticated";

REVOKE ALL
  ON FUNCTION
    "public"."catalog_query_objects"(jsonb, text[], boolean, text, text, text, integer, integer, boolean, text, double precision, text[], uuid, text, double precision, double
    precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, double precision, double precision, text, text, uuid)
  FROM "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."catalog_query_objects"(jsonb, text[], boolean, text, text, text, integer, integer, boolean, text, double precision, text[], uuid, text, double precision, double
    precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, double precision, double precision, text, text, uuid)
  TO "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."catalog_query_objects"(jsonb, text[], boolean, text, text, text, integer, integer, boolean, text, double precision, text[], uuid, text, double precision, double
    precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, double precision, double precision, text, text, uuid)
  TO "service_role";

GRANT EXECUTE
  ON FUNCTION
    "public"."catalog_query_spectra"(jsonb, text[], boolean, text, text, text, integer, integer, boolean, boolean, text, double precision, text[], text, double precision, double
    precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, uuid, double precision, double precision, text, text, uuid)
  TO "authenticated";

REVOKE ALL
  ON FUNCTION
    "public"."catalog_query_spectra"(jsonb, text[], boolean, text, text, text, integer, integer, boolean, boolean, text, double precision, text[], text, double precision, double
    precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, uuid, double precision, double precision, text, text, uuid)
  FROM "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."catalog_query_spectra"(jsonb, text[], boolean, text, text, text, integer, integer, boolean, boolean, text, double precision, text[], text, double precision, double
    precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, uuid, double precision, double precision, text, text, uuid)
  TO "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."catalog_query_spectra"(jsonb, text[], boolean, text, text, text, integer, integer, boolean, boolean, text, double precision, text[], text, double precision, double
    precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, uuid, double precision, double precision, text, text, uuid)
  TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_bytes_pending"(text, text, integer, boolean, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_bytes_pending"(text, text, integer, boolean, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_bytes_pending"(text, text, integer, boolean, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_bytes_pending"(text, text, integer, boolean, text) TO "service_role";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_adjacent_objects"(text, text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
    precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    text,
    text,
    boolean,
    double precision,
    double precision,
    text,
    text, uuid, boolean, text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[])
  TO "authenticated";

REVOKE ALL
  ON FUNCTION
    "public"."get_adjacent_objects"(text, text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
    precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    text,
    text,
    boolean,
    double precision,
    double precision,
    text,
    text, uuid, boolean, text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[])
  FROM "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_adjacent_objects"(text, text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
    precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    text,
    text,
    boolean,
    double precision,
    double precision,
    text,
    text, uuid, boolean, text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[])
  TO "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_adjacent_objects"(text, text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
    precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    text,
    text,
    boolean,
    double precision,
    double precision,
    text,
    text, uuid, boolean, text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[])
  TO "service_role";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_csv_export_objects"(text[], text[], text[], text[], text, integer[], double precision, double precision, double precision, double precision, double precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    boolean,
    double precision,
    double precision,
    text,
    text,
    uuid,
    boolean,
    text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], text, integer)
  TO "authenticated";

REVOKE ALL
  ON FUNCTION
    "public"."get_csv_export_objects"(text[], text[], text[], text[], text, integer[], double precision, double precision, double precision, double precision, double precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    boolean,
    double precision,
    double precision,
    text,
    text,
    uuid,
    boolean,
    text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], text, integer)
  FROM "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_csv_export_objects"(text[], text[], text[], text[], text, integer[], double precision, double precision, double precision, double precision, double precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    boolean,
    double precision,
    double precision,
    text,
    text,
    uuid,
    boolean,
    text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], text, integer)
  TO "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_csv_export_objects"(text[], text[], text[], text[], text, integer[], double precision, double precision, double precision, double precision, double precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    boolean,
    double precision,
    double precision,
    text,
    text,
    uuid,
    boolean,
    text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], text, integer)
  TO "service_role";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_csv_export_spectra"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
    precision,
    double precision,
    integer,
    integer,
    integer,
    integer[],
    text,
    text,
    boolean,
    boolean,
    boolean,
    text,
    text,
    uuid,
    double precision,
    double precision,
    double precision,
    boolean,
    text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], integer, integer)
  TO "authenticated";

REVOKE ALL
  ON FUNCTION
    "public"."get_csv_export_spectra"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
    precision,
    double precision,
    integer,
    integer,
    integer,
    integer[],
    text,
    text,
    boolean,
    boolean,
    boolean,
    text,
    text,
    uuid,
    double precision,
    double precision,
    double precision,
    boolean,
    text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], integer, integer)
  FROM "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_csv_export_spectra"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
    precision,
    double precision,
    integer,
    integer,
    integer,
    integer[],
    text,
    text,
    boolean,
    boolean,
    boolean,
    text,
    text,
    uuid,
    double precision,
    double precision,
    double precision,
    boolean,
    text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], integer, integer)
  TO "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_csv_export_spectra"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
    precision,
    double precision,
    integer,
    integer,
    integer,
    integer[],
    text,
    text,
    boolean,
    boolean,
    boolean,
    text,
    text,
    uuid,
    double precision,
    double precision,
    double precision,
    boolean,
    text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[], integer, integer)
  TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."get_field_object_markers"(text, boolean, text, integer) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."get_field_object_markers"(text, boolean, text, integer) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_field_object_markers"(text, boolean, text, integer) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_field_object_markers"(text, boolean, text, integer) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."get_field_shutters"(text, integer, integer, double precision, double precision, double precision, double precision) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."get_field_shutters"(text, integer, integer, double precision, double precision, double precision, double precision) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_field_shutters"(text, integer, integer, double precision, double precision, double precision, double precision) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_field_shutters"(text, integer, integer, double precision, double precision, double precision, double precision) TO "service_role";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_filtered_object_ids"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
    precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    boolean,
    double precision,
    double precision,
    text,
    text,
    uuid,
    text, text, boolean, text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[])
  TO "authenticated";

REVOKE ALL
  ON FUNCTION
    "public"."get_filtered_object_ids"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
    precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    boolean,
    double precision,
    double precision,
    text,
    text,
    uuid,
    text, text, boolean, text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[])
  FROM "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_filtered_object_ids"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
    precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    boolean,
    double precision,
    double precision,
    text,
    text,
    uuid,
    text, text, boolean, text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[])
  TO "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_filtered_object_ids"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision, double
    precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    boolean,
    double precision,
    double precision,
    text,
    text,
    uuid,
    text, text, boolean, text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, integer[])
  TO "service_role";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_filtered_objects_paginated"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision,
    double precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    boolean,
    double precision,
    double precision,
    text,
    text,
    uuid,
    text,
    text,
    integer,
    integer,
    boolean,
    text,
    double precision,
    double precision,
    boolean, text, double precision, double precision, double precision, double precision, boolean, text, double precision, text[], uuid, integer[], jsonb, jsonb, boolean)
  TO "authenticated";

REVOKE ALL
  ON FUNCTION
    "public"."get_filtered_objects_paginated"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision,
    double precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    boolean,
    double precision,
    double precision,
    text,
    text,
    uuid,
    text,
    text,
    integer,
    integer,
    boolean,
    text,
    double precision,
    double precision,
    boolean, text, double precision, double precision, double precision, double precision, boolean, text, double precision, text[], uuid, integer[], jsonb, jsonb, boolean)
  FROM "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_filtered_objects_paginated"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision,
    double precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    boolean,
    double precision,
    double precision,
    text,
    text,
    uuid,
    text,
    text,
    integer,
    integer,
    boolean,
    text,
    double precision,
    double precision,
    boolean, text, double precision, double precision, double precision, double precision, boolean, text, double precision, text[], uuid, integer[], jsonb, jsonb, boolean)
  TO "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_filtered_objects_paginated"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision,
    double precision,
    double precision,
    text,
    boolean,
    boolean,
    integer[],
    text,
    double precision,
    double precision,
    double precision,
    boolean,
    double precision,
    double precision,
    text,
    text,
    uuid,
    text,
    text,
    integer,
    integer,
    boolean,
    text,
    double precision,
    double precision,
    boolean, text, double precision, double precision, double precision, double precision, boolean, text, double precision, text[], uuid, integer[], jsonb, jsonb, boolean)
  TO "service_role";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_filtered_spectra_paginated"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision,
    double precision,
    double precision,
    integer,
    integer,
    integer,
    integer[],
    text,
    text,
    boolean,
    boolean,
    boolean,
    text,
    text,
    uuid,
    double precision,
    double precision,
    double precision,
    text,
    text,
    integer,
    integer,
    boolean,
    boolean,
    text,
    double precision,
    double precision,
    boolean, text, double precision, double precision, double precision, double precision, boolean, text, double precision, text[], integer[], jsonb, jsonb, boolean)
  TO "authenticated";

REVOKE ALL
  ON FUNCTION
    "public"."get_filtered_spectra_paginated"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision,
    double precision,
    double precision,
    integer,
    integer,
    integer,
    integer[],
    text,
    text,
    boolean,
    boolean,
    boolean,
    text,
    text,
    uuid,
    double precision,
    double precision,
    double precision,
    text,
    text,
    integer,
    integer,
    boolean,
    boolean,
    text,
    double precision,
    double precision,
    boolean, text, double precision, double precision, double precision, double precision, boolean, text, double precision, text[], integer[], jsonb, jsonb, boolean)
  FROM "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_filtered_spectra_paginated"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision,
    double precision,
    double precision,
    integer,
    integer,
    integer,
    integer[],
    text,
    text,
    boolean,
    boolean,
    boolean,
    text,
    text,
    uuid,
    double precision,
    double precision,
    double precision,
    text,
    text,
    integer,
    integer,
    boolean,
    boolean,
    text,
    double precision,
    double precision,
    boolean, text, double precision, double precision, double precision, double precision, boolean, text, double precision, text[], integer[], jsonb, jsonb, boolean)
  TO "postgres";

GRANT EXECUTE
  ON FUNCTION
    "public"."get_filtered_spectra_paginated"(text[], text[], text[], text[], text, text[], integer[], double precision, double precision, double precision, double precision,
    double precision,
    double precision,
    integer,
    integer,
    integer,
    integer[],
    text,
    text,
    boolean,
    boolean,
    boolean,
    text,
    text,
    uuid,
    double precision,
    double precision,
    double precision,
    text,
    text,
    integer,
    integer,
    boolean,
    boolean,
    text,
    double precision,
    double precision,
    boolean, text, double precision, double precision, double precision, double precision, boolean, text, double precision, text[], integer[], jsonb, jsonb, boolean)
  TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."get_nearby_shutters"(double precision, double precision, double precision, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."get_nearby_shutters"(double precision, double precision, double precision, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_nearby_shutters"(double precision, double precision, double precision, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_nearby_shutters"(double precision, double precision, double precision, text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."get_objects_for_sync"(text[], uuid, timestamp WITH time zone, integer, boolean, boolean, text, text[]) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."get_objects_for_sync"(text[], uuid, timestamp WITH time zone, integer, boolean, boolean, text, text[]) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_objects_for_sync"(text[], uuid, timestamp WITH time zone, integer, boolean, boolean, text, text[]) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_objects_for_sync"(text[], uuid, timestamp WITH time zone, integer, boolean, boolean, text, text[]) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."get_objects_near"(double precision, double precision, double precision, text[], integer, text, boolean) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."get_objects_near"(double precision, double precision, double precision, text[], integer, text, boolean) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_objects_near"(double precision, double precision, double precision, text[], integer, text, boolean) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_objects_near"(double precision, double precision, double precision, text[], integer, text, boolean) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."get_observation_manifest"(text, text[], boolean) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."get_observation_manifest"(text, text[], boolean) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_observation_manifest"(text, text[], boolean) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_observation_manifest"(text, text[], boolean) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."get_program_stats"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."get_program_stats"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_program_stats"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_program_stats"() TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."get_programs_overview"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."get_programs_overview"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_programs_overview"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_programs_overview"() TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."get_spectra_for_sync"(text[], uuid, timestamp WITH time zone, integer, boolean, boolean, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."get_spectra_for_sync"(text[], uuid, timestamp WITH time zone, integer, boolean, boolean, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_spectra_for_sync"(text[], uuid, timestamp WITH time zone, integer, boolean, boolean, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_spectra_for_sync"(text[], uuid, timestamp WITH time zone, integer, boolean, boolean, text) TO "service_role";

REVOKE ALL ON FUNCTION "public"."line_fit_stale_spectrum"(text, text, text, text) FROM "campfire_reader";

GRANT EXECUTE ON FUNCTION "public"."line_fit_stale_spectrum"(text, text, text, text) TO "campfire_reader";

REVOKE ALL ON FUNCTION "public"."list_members_edit"(uuid, text, text, text[], text[], boolean) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."list_members_edit"(uuid, text, text, text[], text[], boolean) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."list_members_edit"(uuid, text, text, text[], text[], boolean) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."recompute_has_published_spectrum"(text[], text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."recompute_has_published_spectrum"(text[], text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."recompute_has_published_spectrum"(text[], text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."recompute_has_published_spectrum"(text[], text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."recompute_target_aggregates"(text[]) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."recompute_target_aggregates"(text[]) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."recompute_target_aggregates"(text[]) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."recompute_target_aggregates"(text[]) TO "service_role";

GRANT EXECUTE
  ON FUNCTION "public"."redshift_source_rule"(numeric, numeric, boolean, integer[], integer, integer[], text[], double precision[], boolean[])
  TO "authenticated", "campfire_reader";

REVOKE ALL ON FUNCTION "public"."redshift_source_rule"(numeric, numeric, boolean, integer[], integer, integer[], text[], double precision[], boolean[]) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."redshift_source_rule"(numeric, numeric, boolean, integer[], integer, integer[], text[], double precision[], boolean[]) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."redshift_source_rule"(numeric, numeric, boolean, integer[], integer, integer[], text[], double precision[], boolean[]) TO "service_role";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."mv_programs_overview" TO "authenticated";

REVOKE ALL ON TABLE "public"."mv_programs_overview" FROM "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."mv_programs_overview" TO "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."mv_programs_overview" TO "service_role";

GRANT USAGE ON SCHEMA "catalog" TO "anon", "authenticated", "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."catalog_matches" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."fields" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."line_fits" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."lines" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."model_columns" TO "anon", "authenticated", "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."model_tables" TO "anon", "authenticated", "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."model_version" TO "anon", "authenticated", "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."mosaics" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."objects" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."observations" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."photometry" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."photometry_bands" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."pointings" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."programs" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."shutters" TO "campfire_reader", "service_role";

GRANT SELECT ON TABLE "catalog"."spectra" TO "campfire_reader", "service_role";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."line_fits_status" TO "authenticated";

REVOKE ALL ON TABLE "public"."line_fits_status" FROM "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."line_fits_status" TO "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."line_fits_status" TO "service_role";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."spectrum_flag_summary" TO "authenticated";

REVOKE ALL ON TABLE "public"."spectrum_flag_summary" FROM "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."spectrum_flag_summary" TO "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."spectrum_flag_summary" TO "service_role";

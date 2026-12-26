-- =============================================================================
-- CAMPFIRE Supabase Schema: Tables
-- =============================================================================
-- Canonical source of truth for all table definitions, sequences, constraints,
-- extensions, table grants, and default privileges.
--
-- Workflow: edit here → supabase db diff -f <description> → commit migration
-- =============================================================================


-- ---------------------------------------------------------------------------
-- Session / search_path boilerplate
-- ---------------------------------------------------------------------------

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;


COMMENT ON SCHEMA "public" IS 'standard public schema';


-- ---------------------------------------------------------------------------
-- Extensions
-- ---------------------------------------------------------------------------

CREATE EXTENSION IF NOT EXISTS "pg_graphql" WITH SCHEMA "graphql";

CREATE EXTENSION IF NOT EXISTS "pg_stat_statements" WITH SCHEMA "extensions";

CREATE EXTENSION IF NOT EXISTS "pg_trgm" WITH SCHEMA "public";

CREATE EXTENSION IF NOT EXISTS "pgcrypto" WITH SCHEMA "extensions";

CREATE EXTENSION IF NOT EXISTS "supabase_vault" WITH SCHEMA "vault";

CREATE EXTENSION IF NOT EXISTS "uuid-ossp" WITH SCHEMA "extensions";


-- ---------------------------------------------------------------------------
-- Table access method defaults
-- ---------------------------------------------------------------------------

SET default_tablespace = '';

SET default_table_access_method = "heap";


-- ---------------------------------------------------------------------------
-- Tables
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS "public"."access_codes" (
    "id" "uuid" DEFAULT "gen_random_uuid"() NOT NULL,
    "code" "text" NOT NULL,
    "description" "text",
    "grants_all_programs" boolean DEFAULT false,
    "created_by" "uuid",
    "created_at" timestamp with time zone DEFAULT "now"(),
    "expires_at" timestamp with time zone,
    "max_uses" integer,
    "use_count" integer DEFAULT 0,
    "is_active" boolean DEFAULT true,
    "program_slugs" "text"[]
);


ALTER TABLE "public"."access_codes" OWNER TO "postgres";


CREATE TABLE IF NOT EXISTS "public"."api_keys" (
    "id" "uuid" DEFAULT "gen_random_uuid"() NOT NULL,
    "user_id" "uuid" NOT NULL,
    "key_hash" "text" NOT NULL,
    "key_prefix" "text" NOT NULL,
    "name" "text",
    "created_at" timestamp with time zone DEFAULT "now"(),
    "last_used_at" timestamp with time zone,
    "expires_at" timestamp with time zone,
    "is_active" boolean DEFAULT true,
    "rate_limit_per_minute" integer DEFAULT 60
);


ALTER TABLE "public"."api_keys" OWNER TO "postgres";


CREATE TABLE IF NOT EXISTS "public"."code_redemptions" (
    "id" "uuid" DEFAULT "gen_random_uuid"() NOT NULL,
    "code_id" "uuid",
    "user_id" "uuid",
    "redeemed_at" timestamp with time zone DEFAULT "now"()
);


ALTER TABLE "public"."code_redemptions" OWNER TO "postgres";


CREATE TABLE IF NOT EXISTS "public"."comments" (
    "id" integer NOT NULL,
    "target_id" integer,
    "object_id" integer,
    "user_id" "uuid" NOT NULL,
    "content" "text" NOT NULL,
    "created_at" timestamp without time zone DEFAULT "now"(),
    "edited_at" timestamp without time zone,
    "is_deleted" boolean DEFAULT false,
    "deleted_at" timestamp with time zone,
    "deleted_by" "uuid",
    CONSTRAINT "comments_at_most_one_parent" CHECK (num_nonnulls(target_id, object_id) <= 1)
);


ALTER TABLE "public"."comments" OWNER TO "postgres";


CREATE SEQUENCE IF NOT EXISTS "public"."comments_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE "public"."comments_id_seq" OWNER TO "postgres";


ALTER SEQUENCE "public"."comments_id_seq" OWNED BY "public"."comments"."id";



CREATE TABLE IF NOT EXISTS "public"."device_codes" (
    "id" "uuid" DEFAULT "gen_random_uuid"() NOT NULL,
    "device_code" "text" NOT NULL,
    "user_code" "text" NOT NULL,
    "user_id" "uuid",
    "verification_uri" "text" NOT NULL,
    "expires_at" timestamp with time zone NOT NULL,
    "interval_seconds" integer DEFAULT 5,
    "status" "text" DEFAULT 'pending'::"text" NOT NULL,
    "created_at" timestamp with time zone DEFAULT "now"(),
    "authorized_at" timestamp with time zone,
    "client_ip" "text",
    "user_agent" "text"
);


ALTER TABLE "public"."device_codes" OWNER TO "postgres";


CREATE TABLE IF NOT EXISTS "public"."download_log" (
    "id" "uuid" DEFAULT "gen_random_uuid"() NOT NULL,
    "user_id" "uuid" NOT NULL,
    "download_type" "text" NOT NULL,
    "target_count" integer,
    "file_count" integer,
    "target_ids" "text"[],
    "filter_snapshot" "jsonb",
    "ip_address" "text",
    "user_agent" "text",
    "requested_at" timestamp with time zone DEFAULT "now"(),
    CONSTRAINT "download_log_download_type_check" CHECK (("download_type" = ANY (ARRAY['fits_single'::"text", 'fits_object'::"text", 'fits_batch'::"text", 'fits_zip'::"text", 'csv'::"text", 'sed_plot'::"text", 'fits_sync'::"text"])))
);


ALTER TABLE "public"."download_log" OWNER TO "postgres";


CREATE TABLE IF NOT EXISTS "public"."flag_audit_log" (
    "id" integer NOT NULL,
    -- Phase D: target_id was the original (and only) subject column. Now nullable
    -- so rows can attribute changes to either an object (object-level inspection)
    -- or a single spectrum (its do-not-use mark) instead. Existing
    -- pre-Phase-D rows keep their target_id; new writes set exactly one of the
    -- three subject columns (enforced by the flag_audit_log_subject_check).
    "target_id" integer,
    "object_id" integer,
    "spectrum_id" integer,
    "user_id" "uuid",
    "field_name" "text" NOT NULL,
    "old_value" integer,
    "new_value" integer,
    "changed_at" timestamp without time zone DEFAULT "now"(),
    -- At-most-one subject (not exactly-one) so ON DELETE SET NULL on the
    -- subject FKs doesn't violate the constraint when a spectrum/target/object
    -- is deleted (e.g. pipeline delete-and-reinsert of a reprocessed spectrum).
    -- The audit row survives with degraded subject info instead of cascading
    -- away the history.  INSERT still requires exactly one subject — enforced
    -- by the trigger functions that write these rows.
    CONSTRAINT "flag_audit_log_subject_check" CHECK (
        (target_id IS NOT NULL)::int +
        (object_id IS NOT NULL)::int +
        (spectrum_id IS NOT NULL)::int <= 1
    )
);


ALTER TABLE "public"."flag_audit_log" OWNER TO "postgres";


CREATE SEQUENCE IF NOT EXISTS "public"."flag_audit_log_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE "public"."flag_audit_log_id_seq" OWNER TO "postgres";


ALTER SEQUENCE "public"."flag_audit_log_id_seq" OWNED BY "public"."flag_audit_log"."id";



CREATE TABLE IF NOT EXISTS "public"."flag_definitions" (
    "category" "text" NOT NULL,
    "bit_position" integer,
    "value" integer NOT NULL,
    "label" "text" NOT NULL,
    "short_label" "text",
    "icon" "text",
    "color" "text",
    "description" "text"
);


ALTER TABLE "public"."flag_definitions" OWNER TO "postgres";


CREATE TABLE IF NOT EXISTS "public"."map_layers" (
    "id" integer NOT NULL,
    "field" "text" NOT NULL,
    "filter" "text" NOT NULL,
    "tile_base_url" "text" NOT NULL,
    "min_zoom" integer NOT NULL,
    "max_zoom" integer NOT NULL,
    "tile_size" integer DEFAULT 256 NOT NULL,
    "ra_min" double precision NOT NULL,
    "ra_max" double precision NOT NULL,
    "dec_min" double precision NOT NULL,
    "dec_max" double precision NOT NULL,
    "wcs_params" "jsonb" NOT NULL,
    "image_width" integer NOT NULL,
    "image_height" integer NOT NULL,
    "total_tiles" integer,
    "total_size_bytes" bigint,
    "is_default" boolean DEFAULT false,
    "created_at" timestamp with time zone DEFAULT "now"(),
    "tile_version" integer DEFAULT 1 NOT NULL
);


ALTER TABLE "public"."map_layers" OWNER TO "postgres";


CREATE SEQUENCE IF NOT EXISTS "public"."map_layers_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE "public"."map_layers_id_seq" OWNER TO "postgres";


ALTER SEQUENCE "public"."map_layers_id_seq" OWNED BY "public"."map_layers"."id";



-- FitsGL tile-pyramid datasets (epic #337, Phase 3). One row per *scoped* dataset
-- deployed to the campfire-tiles bucket: a field's fiducial composite
-- (kind='field') or a single standalone tile (kind='tile') — NOT one per
-- mosaics extension. Thin pointer table the map viewer reads; the pyramid
-- itself (per-band manifest.json + .fits.fz supertiles + fitsgl.json) lives under
-- `prefix` in R2. `bands`/`tiles` record what the dataset spans; `source_hashes`
-- maps each backing mosaic (tile→filter→sha256, from storage_objects.content_hash)
-- so a rebuild can skip byte-identical inputs. Deliberately carries NO
-- deploy_status/deployment_id: public visibility DERIVES from the backing
-- mosaics (RLS in policies.sql), so a deploy against draft mosaics never
-- exposes a manifest.
CREATE TABLE IF NOT EXISTS "public"."fitsgl_datasets" (
    "prefix" "text" NOT NULL,
    "field" "text" NOT NULL,
    "kind" "text" NOT NULL CONSTRAINT "fitsgl_datasets_kind_check" CHECK (("kind" = ANY (ARRAY['field'::"text", 'tile'::"text"]))),
    "tile" "text",
    "tiles" "text"[] NOT NULL,
    "pixel_scale" "text" NOT NULL,
    "band_scales" "jsonb" DEFAULT '{}'::"jsonb" NOT NULL,
    "fitsgl_json_url" "text" NOT NULL,
    "bands" "text"[] NOT NULL,
    "source_hashes" "jsonb" NOT NULL,
    "is_default" boolean DEFAULT false NOT NULL,
    "schema_version" integer DEFAULT 1 NOT NULL,
    "deployed_at" timestamp with time zone DEFAULT "now"() NOT NULL
);


ALTER TABLE "public"."fitsgl_datasets" OWNER TO "postgres";



CREATE TABLE IF NOT EXISTS "public"."spectra" (
    "spectrum_id" integer NOT NULL,
    "grating" "text" NOT NULL,
    "fits_path" "text" NOT NULL,
    "signal_to_noise" double precision,
    "created_at" timestamp without time zone DEFAULT "now"(),
    "updated_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    "target_name" "text" NOT NULL,
    "thumbnail_svg_fnu" "text",
    "thumbnail_svg_flambda" "text",
    "file_hash" "text",
    "science_hash" "text",
    "file_size" bigint,
    "exposure_time" double precision,
    -- Provenance, carried verbatim from the FITS primary header. cfpipe_version
    -- (CMPFRVER) is the single pipeline-version string; reduced_at (CMPFRTIM)
    -- is the actual reduction time, distinct from the row's created_at/updated_at.
    "crds_context" "text",
    "cal_version" "text",
    "cfpipe_version" "text",
    "date_obs" "text",
    "reduced_at" timestamp with time zone,
    -- Phase A: per-spectrum auto-fit and DQ (populated in Phase B by deploy pipeline; backfilled in Phase D)
    "redshift_auto" double precision,
    -- Perf T2-D2 (#508): the zfit scalars the object page's fit summary shows
    -- (min chi-squared and the 0-100 ZCONF confidence), written by deploy from
    -- the summary ECSV so the page fetches no zfit sidecar for them. NULL when
    -- no fit exists or the row predates the column (backfilled from the zfit
    -- JSON by scripts/backfill_zfit_scalars.py).
    "chi2_min" double precision,
    "confidence" double precision,
    -- The nine data-quality flags do_not_use replaced. Nothing reads or writes
    -- them; the values stay until they have been exported.
    "dq_flags" integer NOT NULL DEFAULT 0,
    -- B1 (#217): deploy lifecycle. 'published' is the only status visible to
    -- non-admins; 'draft' (admin-only draft, written by B2) and 'revoked'
    -- (soft-deleted, recoverable) are hidden by the status predicate threaded
    -- through every reader. Default 'published' so existing rows and any deploy
    -- path that omits the column stay visible (fail-closed: forgetting to mark a
    -- row keeps it published; forgetting to *filter* a reader is the hazard the
    -- predicate guards). Mirrors storage_objects.status.
    "deploy_status" "text" NOT NULL DEFAULT 'published' CONSTRAINT "spectra_deploy_status_check" CHECK (("deploy_status" = ANY (ARRAY['draft'::"text", 'published'::"text", 'revoked'::"text"]))),
    -- Perf T2-A (#504, decision D-A): the parent target's program and
    -- observation, denormalized so the RLS policies on this table (and on
    -- storage_objects, which routes through it) are row-local instead of
    -- materializing every accessible target per read. Owned by the
    -- sync_spectra_target_scope trigger: any INSERT, or UPDATE of target_name /
    -- program_slug / observation, re-copies both from targets, so a client
    -- value is accepted only when it already agrees with the parent; a later
    -- change to the target row cascades via propagate_target_scope_to_spectra.
    -- The deploy CLI still sends both explicitly (belt and braces).
    "program_slug" "text" NOT NULL,
    "observation" "text" NOT NULL,
    -- Stable per-spectrum identifier derived from fits_path: strips the leading
    -- directory and the trailing "_spec.fits" suffix (e.g. ember_cosmos_p1_prism_clear_12345).
    -- Generated/stored so it stays in sync with fits_path with no application code path.
    "spectrum_name" "text" GENERATED ALWAYS AS (
      regexp_replace(
        regexp_replace("fits_path", '^.*/', ''),
        '_spec\.fits$', '', 'i'
      )
    ) STORED,
    -- Denormalized search blob for the spectra-list p_search path: target_name plus
    -- the spectrum_name derivation. A generated column may not reference another
    -- generated column (spectrum_name), so the fits_path regexp is mirrored here —
    -- keep in sync with the spectrum_name expression above. trgm-indexed.
    "search_text" "text" GENERATED ALWAYS AS (
      "target_name" || ' ' ||
      regexp_replace(
        regexp_replace(COALESCE("fits_path", ''), '^.*/', ''),
        '_spec\.fits$', '', 'i'
      )
    ) STORED,
    "is_public" boolean NOT NULL DEFAULT false,
    -- NIRSpec filter (CLEAR, F070LP, F100LP, F170LP, F290LP): with grating the
    -- disperser setup. One grating can pair with several filters (G140M with
    -- F070LP and F100LP, #683), so the spectrum's identity is
    -- (target_name, grating, filter), the unique key idx_spectra_target_grating_filter.
    -- Deploy writes it from the summary; set_spectrum_filter fills it from
    -- fits_path when a write leaves it NULL, and a path it cannot parse fails
    -- the write here rather than landing a row outside the key.
    "filter" "text" NOT NULL,
    -- How the spectrum was taken: an MSA slitlet, a fixed slit, or an aperture
    -- on an IFU cube (its file then carries the cube). Deploy writes it from
    -- the summary (the pipeline reads EXP_TYPE and the EXPOSURES table).
    "mode" "text" NOT NULL DEFAULT 'msa' CONSTRAINT "spectra_mode_check" CHECK (("mode" = ANY (ARRAY['msa'::"text", 'fixed_slit'::"text", 'ifu'::"text"]))),
    -- An inspector's mark: do not use this spectrum for measurements (the
    -- object's redshift has its own quality). do_not_use and the note are what
    -- a user writes; who, when and the science hash it was set or last
    -- confirmed on are stamped by stamp_do_not_use. A marked spectrum whose
    -- science_hash has moved on puts its object up for review.
    "do_not_use" boolean NOT NULL DEFAULT false,
    "do_not_use_note" "text" CONSTRAINT "spectra_do_not_use_note_check" CHECK (("length"("do_not_use_note") <= 1000)),
    "do_not_use_by" "text",
    "do_not_use_at" timestamp with time zone,
    "do_not_use_hash" "text",
    -- What the file covers and how it was made
    -- (campfire_pipeline.metadata.coverage), written by deploy from the
    -- summary; NULL on a row from before the columns.
    "wave_min" double precision,
    "wave_max" double precision,
    "gap_min" double precision,
    "gap_max" double precision,
    "extraction" "text",
    -- One entry per combined exposure: {name, exptime, bkg, bkg_override,
    -- stuck}. The two booleans are derived from it (set_spectrum_exposure_flags).
    "exposures" "jsonb",
    "has_stuck_shutter" boolean,
    "has_bkg_override" boolean
);
COMMENT ON COLUMN "public"."spectra"."filter" IS 'NIRSpec filter paired with grating (CLEAR, F070LP, F100LP, F170LP, F290LP; #683); (target_name, grating, filter) is the spectrum''s unique key. Written by deploy; filled from fits_path by set_spectrum_filter when NULL (spectrum_filter_from_path).';
COMMENT ON COLUMN "public"."spectra"."is_public" IS 'Planner-visible access scope (Catalog Read Model phase 1, #533): the program''s is_public, trigger-maintained (sync_row_is_public on program_slug changes; propagate_program_is_public when a program flips). select_spectra_by_access tests (NOT link AND is_public) OR program_slug = ANY(scope); same row set, real statistics.';


ALTER TABLE "public"."spectra" OWNER TO "postgres";

-- The two inline SVG thumbnails are ~1.9 KB of a ~2.3 KB row. Left inline
-- (compressed) they made the heap ~231 MB for 80k rows, so every per-row
-- probe or scan of spectra (sync streams, catalog RPCs) read ~one heap page
-- per row, far past a small instance's cache (2026-09-24 sync outage
-- review). Once a row exceeds the 2 KB toast threshold the toaster moves
-- its largest values out of line until the row fits this target: the two
-- SVGs (~0.9 KB each) go first, leaving ~0.5 KB. The target must stay above
-- that remainder -- at 128 the toaster went on to move spectrum_name,
-- fits_path, file_hash and search_text out of line too, turning every read
-- of them into a TOAST fetch. 1024 moves the thumbnails only; they are read
-- by the portal's thumbnail page join (<= a page of rows) alone. Existing
-- rows move on a table rewrite (VACUUM FULL / pg_repack), not here.
ALTER TABLE "public"."spectra" SET (toast_tuple_target = 1024);


COMMENT ON COLUMN "public"."spectra"."thumbnail_svg_fnu" IS 'Pre-generated SVG sparkline thumbnail in f_nu units. Set during deployment to avoid R2 fetches and CPU-intensive processing at runtime.';



COMMENT ON COLUMN "public"."spectra"."thumbnail_svg_flambda" IS 'Pre-generated SVG sparkline thumbnail in f_lambda units. Set during deployment to avoid R2 fetches and CPU-intensive processing at runtime.';



COMMENT ON COLUMN "public"."spectra"."file_hash" IS 'SHA-256 hash of the FITS file in R2. Used for incremental sync to detect changed files.';
COMMENT ON COLUMN "public"."spectra"."science_hash" IS 'Science-content sha256 of the FITS file (campfire_pipeline.metadata.science_hash, version 1): every HDU''s data block plus the header minus the volatile cards CMPFRTIM / CMPFRDR / DATE / CHECKSUM / DATASUM. Unchanged by a no-op rerun or the data-release stamp; the identity for "changed since", line-fit staleness and `campfire identify` (P0b). NULL until the backfill / next deploy.';
ALTER TABLE ONLY "public"."spectra" ADD CONSTRAINT "spectra_science_hash_check" CHECK (("science_hash" IS NULL OR "science_hash" ~ '^sha256:[0-9a-f]{64}$'::"text"));



COMMENT ON COLUMN "public"."spectra"."file_size" IS 'Size of the FITS file in bytes. Used for download size estimation and verification.';



COMMENT ON COLUMN "public"."spectra"."exposure_time" IS 'Effective exposure time in seconds, from EFFEXPTM FITS header.';



COMMENT ON COLUMN "public"."spectra"."redshift_auto" IS 'Phase A: per-grating zfit redshift_auto from the pipeline ECSV. Populated in Phase B by deploy pipeline; backfilled to per-target value by Phase D.1b migration.';



COMMENT ON COLUMN "public"."spectra"."dq_flags" IS 'Retired: the data-quality flags set before do_not_use. Neither read nor written.';
COMMENT ON COLUMN "public"."spectra"."do_not_use" IS 'Set by an inspector: do not use this spectrum for measurements. Independent of the object''s redshift quality.';
COMMENT ON COLUMN "public"."spectra"."do_not_use_hash" IS 'science_hash the mark was set or last confirmed on; the object needs review once science_hash differs (recompute_needs_review).';
COMMENT ON COLUMN "public"."spectra"."exposures" IS 'The exposures combined in the spectrum, from the EXPOSURES table of its spec.fits: [{name, exptime, bkg (exposure numbers subtracted as background, [] = left out, null = not recorded), bkg_override, stuck (shutters masked as stuck closed)}].';



CREATE TABLE IF NOT EXISTS "public"."targets" (
    "target_id" integer NOT NULL,
    "target_name" "text" NOT NULL,
    "field" "text" NOT NULL,
    "ra" double precision NOT NULL,
    "dec" double precision NOT NULL,
    "created_at" timestamp without time zone DEFAULT "now"(),
    "updated_at" timestamp without time zone DEFAULT "now"(),
    "max_snr" double precision,
    "max_exposure_time" double precision,
    "program_slug" "text" NOT NULL,
    "observation" "text" NOT NULL,
    "object_id" integer,
    -- B1 (#217): true iff this target has >= 1 published member spectrum.
    -- Object/target-derived readers (map markers, sed-plot, /api/targets/[id],
    -- tile-thumbnail) gate on this rather than on per-spectrum deploy_status,
    -- since they never join spectra. Recomputed from member spectra by
    -- recompute_target_aggregates / deploy; always true in B1 (all published),
    -- the wiring is what B2 needs. Default true = fail-closed visible.
    "has_published_spectrum" boolean NOT NULL DEFAULT true,
    "is_public" boolean NOT NULL DEFAULT false
);
COMMENT ON COLUMN "public"."targets"."is_public" IS 'Planner-visible access scope (Catalog Read Model phase 1, #533): the program''s is_public, trigger-maintained (sync_row_is_public on program_slug changes; propagate_program_is_public when a program flips). select_targets_by_access tests (NOT link AND is_public) OR program_slug = ANY(scope); same row set, real statistics.';


ALTER TABLE "public"."targets" OWNER TO "postgres";


CREATE TABLE IF NOT EXISTS "public"."objects" (
    "object_id" integer NOT NULL,
    "object_name" "text" NOT NULL,
    "field" "text" NOT NULL,
    "ra" double precision NOT NULL,
    "dec" double precision NOT NULL,
    "created_at" timestamp with time zone DEFAULT "now"(),
    "n_targets" integer NOT NULL DEFAULT 0,
    "n_spectra" integer NOT NULL DEFAULT 0,
    "programs" "text"[] NOT NULL DEFAULT '{}'::"text"[],
    "gratings" "text"[] NOT NULL DEFAULT '{}'::"text"[],
    "observations" "text"[] NOT NULL DEFAULT '{}'::"text"[],
    "max_snr" double precision,
    "max_exposure_time" double precision,
    "photo_z" double precision,
    "photo_z_err_lo" double precision,
    "photo_z_err_hi" double precision,
    "has_photometry" boolean NOT NULL DEFAULT false,
    "updated_at" timestamp with time zone DEFAULT "now"(),
    -- Inspection state
    "redshift_auto" double precision,
    -- spectra.spectrum_id of the member spectrum redshift_auto was taken from. Not a
    -- foreign key: every path that deletes a spectrum ends in the reconcile
    -- that recomputes it, and the seed inserts objects before spectra.
    "redshift_auto_spectrum_id" integer,
    "redshift_inspected" numeric(10,6),
    "redshift_quality" integer NOT NULL DEFAULT 0,
    "inspected_used_auto" boolean NOT NULL DEFAULT false,
    "redshift" numeric(10,6) GENERATED ALWAYS AS (
        CASE
            WHEN ("redshift_quality" = 1) THEN NULL::double precision
            ELSE COALESCE(("redshift_inspected")::double precision, "redshift_auto")
        END
    ) STORED,
    "last_inspected_at" timestamp with time zone,
    "last_inspected_by_uuid" "uuid",
    "last_inspected_by" "text",
    "last_data_change_at" timestamp with time zone,
    -- Needs-review: the published
    -- member spectrum ids the inspector saw at the last sign-off (stamped by the
    -- stamp_reviewed_spectra trigger on last_inspected_at; NULL = never signed off
    -- under this scheme) and the one derived badge flag, maintained by
    -- recompute_needs_review() from statement triggers on spectra / targets /
    -- objects. No human writes either column.
    "reviewed_spectrum_ids" integer[],
    "needs_review" boolean NOT NULL DEFAULT false,
    "version" integer NOT NULL DEFAULT 1,
    "is_active" boolean NOT NULL DEFAULT true,
    -- B1 (#217): true iff this object has >= 1 published member spectrum.
    -- Object-derived readers (filter/markers/lists/photometry) gate on this
    -- rather than per-spectrum deploy_status. Recomputed by reconcile alongside
    -- is_active; always true in B1, the wiring is what B2 needs. Default true =
    -- fail-closed visible. Distinct from is_active (reconciliation soft-delete).
    "has_published_spectrum" boolean NOT NULL DEFAULT true,
    -- Denormalized search blob: object_name + member target_names + program_slugs +
    -- observations. Cross-table (member targets), so it cannot be a generated
    -- column; maintained by recompute_object_search_text() at the end of
    -- apply_object_reconciliation (and the legacy objects.py rebuild). Backs the
    -- trgm-indexed p_search path in get_filtered_objects_paginated / _object_ids.
    "search_text" "text",
    "is_public" boolean NOT NULL DEFAULT false
);
COMMENT ON COLUMN "public"."objects"."is_public" IS 'Planner-visible access scope (Catalog Read Model phase 1, #533): true when any member program is public. Trigger-maintained (sync_object_is_public on programs[] changes; propagate_program_is_public when a program flips), never written by hand. select_objects_by_access tests (NOT link AND is_public) OR programs && accessible_program_slugs(): identical row set, but a real column with statistics instead of an opaque InitPlan array, so the planner stops choosing the programs index for a predicate that matches ~76% of rows.';


ALTER TABLE "public"."objects" OWNER TO "postgres";


COMMENT ON TABLE "public"."objects" IS 'Unique sky positions cross-matched across programs. One object groups one or more targets observed within ~0.2 arcsec. Aggregate columns (n_targets, programs, max_snr, etc.) refreshed by reconcile_field_objects() at deploy time; redshift / redshift_quality / inspection state are user-editable and persist across reconciliation.';


COMMENT ON COLUMN "public"."objects"."redshift_auto" IS 'Phase A: per-object auto-fit redshift, computed post-reconciliation by compute_object_redshift_auto() from the best member spectrum under a grating-priority hierarchy (PRISM > G395M > G395H > G235M > G235H > G140M > G140H, tiebreak on exposure_time); when a grating auto-fit agrees with the PRISM anchor within |dz|/(1+z) < 0.01, the best such grating redshift is adopted for its higher precision. Empty until Phase D migration.';


COMMENT ON COLUMN "public"."objects"."redshift_auto_spectrum_id" IS 'spectra.spectrum_id of the member spectrum redshift_auto was taken from, set with it by compute_object_redshift_auto(). NULL when redshift_auto is NULL.';


COMMENT ON COLUMN "public"."objects"."redshift_inspected" IS 'Phase A: user-set redshift override at the object level. Empty until Phase D migration. After the pin-on-signoff migration, also populated automatically (= redshift_auto, with inspected_used_auto = true) when an inspector commits a quality flag without typing a numeric override — this stabilizes the displayed redshift across reprocessing.';


COMMENT ON COLUMN "public"."objects"."inspected_used_auto" IS 'True when redshift_inspected was auto-pinned from redshift_auto at sign-off (implicit sign-off path). False for explicit user-typed overrides and for uninspected/impossible rows. Maintained exclusively by the pin_redshift_on_signoff trigger; the UI uses this to avoid showing an "(overridden)" hint when the inspector merely accepted the auto-fit.';


COMMENT ON COLUMN "public"."objects"."redshift_quality" IS 'Phase A: 0=uninspected, 1=Impossible, 2=Tentative, 3=Probable, 4=Secure. Default 0. Empty until Phase D migration.';


COMMENT ON COLUMN "public"."objects"."redshift" IS 'Generated column: NULL when redshift_quality = 1 (Impossible), otherwise COALESCE(redshift_inspected, redshift_auto).';


COMMENT ON COLUMN "public"."objects"."reviewed_spectrum_ids" IS 'Needs-review (P3): ids of the published member spectra at the last sign-off, sorted. Stamped by the stamp_reviewed_spectra trigger whenever last_inspected_at changes; NULL until the object is signed off (or seeded by scripts/backfill_reviewed_spectra.py). Never written by clients.';


COMMENT ON COLUMN "public"."objects"."needs_review" IS 'Needs-review (P3): true iff the object was signed off at quality 1-3 and its published member spectrum set differs from reviewed_spectrum_ids (a spectrum the inspector never saw joined, or one they saw left). Quality 4 and reprocessing never badge. Derived: maintained by recompute_needs_review() via statement triggers; supersedes the staleness_reason / last_data_change_at predicate.';


COMMENT ON COLUMN "public"."objects"."version" IS 'Phase A: optimistic-locking counter. Incremented by trigger only when redshift_inspected or redshift_quality changes. Clients pass expected_version on PATCH; mismatch → 409 Conflict.';


COMMENT ON COLUMN "public"."objects"."is_active" IS 'Phase A: false = soft-deleted (orphaned by reconciliation). Hidden from list/map/queue/CSV; reachable via direct URL with banner; admin endpoint reactivates.';


-- What each (program, observation) contributes to an object's aggregate
-- columns, in each publication mode: include_unpublished = false counts only
-- what a viewer of published data sees (targets with a published spectrum,
-- their published spectra), true counts every member, any status. A target
-- belongs to one program and one observation, so an object's values for any
-- set of readable programs are an exact combination of these rows: counts
-- add, maxima take the max, gratings / target names / observations union.
-- Keyed by observation as well as program so a share link (one observation
-- of one program) reads only its observation's rows.
--
-- Internal: written only by refresh_object_program_aggregates (triggers on
-- targets, spectra and objects), never by a client; not in the data model,
-- the sync mirror or a release (a release snapshot derives its own from its
-- frozen rows, dr_snapshot_seal_internal). Nothing in it depends on a program being
-- public, so a program made public needs no rewrite. Readers:
-- object_scoped_aggregates, object_aggregate_exceptions, objects_scoped
-- (functions.sql). Guard: check_object_program_aggregates.sql.
CREATE TABLE IF NOT EXISTS "public"."object_program_aggregates" (
    "object_id" integer NOT NULL,
    "include_unpublished" boolean NOT NULL,
    "program_slug" "text" NOT NULL,
    "observation" "text" NOT NULL,
    "n_targets" integer NOT NULL,
    "n_spectra" integer NOT NULL,
    "max_snr" double precision,
    "max_exposure_time" double precision,
    "gratings" "text"[] NOT NULL,
    -- for the scoped search text (object_name + target names + programs + observations)
    "target_names" "text"[] NOT NULL
);

ALTER TABLE "public"."object_program_aggregates" OWNER TO "postgres";

COMMENT ON TABLE "public"."object_program_aggregates" IS 'Per (object, program, observation, publication mode) contribution to the object''s aggregate columns; combined per viewer by object_scoped_aggregates / object_aggregate_exceptions. Trigger-maintained (refresh_object_program_aggregates), internal.';


-- The objects whose stored aggregate columns (programs, gratings,
-- observations, n_targets, n_spectra, max_snr, max_exposure_time,
-- search_text) are NOT what combining every row of object_program_aggregates
-- in that mode gives: an object with an unpublished member (published mode),
-- or one whose stored columns lag its members. For every other object a
-- viewer who reads all its programs sees exactly the stored columns, which is
-- the fast path of every list. Kept by refresh_object_aggregate_mismatches.
CREATE TABLE IF NOT EXISTS "public"."object_aggregate_mismatches" (
    "object_id" integer NOT NULL,
    "include_unpublished" boolean NOT NULL
);

ALTER TABLE "public"."object_aggregate_mismatches" OWNER TO "postgres";

-- One object's aggregate values as a viewer reads them: the row type of
-- object_aggregate_exceptions, so a list RPC computes a viewer's exceptions
-- once per call (an array of these) and every statement of the call reuses it.
CREATE TYPE "public"."object_scoped_values" AS (
    "object_id" integer,
    "programs" "text"[],
    "gratings" "text"[],
    "observations" "text"[],
    "n_targets" integer,
    "n_spectra" integer,
    "max_snr" double precision,
    "max_exposure_time" double precision,
    "search_text" "text"
);

ALTER TYPE "public"."object_scoped_values" OWNER TO "postgres";

COMMENT ON TABLE "public"."object_aggregate_mismatches" IS 'Objects whose stored aggregate columns differ from the combination of all their object_program_aggregates rows in a publication mode (those objects are always recomputed). Trigger-maintained (refresh_object_aggregate_mismatches), internal.';



CREATE TABLE IF NOT EXISTS "public"."catalog_matches" (
    "match_id" integer NOT NULL,
    "object_id" integer,
    "field" "text" NOT NULL,
    "ra" double precision NOT NULL,
    "dec" double precision NOT NULL,
    "catalog_name" "text" NOT NULL,
    "catalog_id" "text",
    "match_distance_arcsec" double precision,
    "photo_z" double precision,
    "photo_z_err_lo" double precision,
    "photo_z_err_hi" double precision,
    "has_pz" boolean NOT NULL DEFAULT false,
    "created_at" timestamp with time zone DEFAULT "now"(),
    "updated_at" timestamp with time zone DEFAULT "now"()
);


ALTER TABLE "public"."catalog_matches" OWNER TO "postgres";

-- Perf T1-5 (#501): this table churns (deploy overwrites rows in place) and
-- the default 20 % dead-tuple threshold let it reach 14 % dead with the last
-- autovacuum weeks old. 2 % keeps the heap and its indexes compact.
ALTER TABLE "public"."catalog_matches" SET (autovacuum_vacuum_scale_factor = 0.02);


COMMENT ON TABLE "public"."catalog_matches" IS 'Photometric catalog cross-matches for objects. One row per object per catalog. Coordinates (ra, dec) are the durable positional key; object_id FK is refreshed after each objects rebuild via coordinate cross-matching. Formerly object_photometry (renamed 2026-10-26, Catalog Read Model phase 2b).';



-- photometry: the `bands` map of catalog_matches.photometry
-- unnested to one row per (photometry row, band), so the catalog can be
-- FILTERED and SORTED on a band's magnitude or S/N ("everything brighter than
-- F444W = 27 at S/N > 5") from an index instead of a jsonb scan. Exactly the
-- lines pattern, one table over: derived, never written by deploy —
-- the sync_photometry trigger rebuilds a photometry row's bands
-- on every insert/update of its `photometry` jsonb, and the FK cascades a
-- dropped cross-match.
--
-- Keyed on match_id, NOT object_id: catalog_matches.object_id is
-- refreshed out-of-band after every objects rebuild (a plain UPDATE of that
-- one column), so a copy of it here would need its own re-sync and could go
-- stale between the two. Readers join through the parent row instead, which
-- is always current by construction.
--
-- snr and mag are STORED GENERATED columns rather than trigger arithmetic:
-- they are a pure function of (flux, flux_err) and cannot drift from the
-- jsonb the trigger copied. mag is AB (fluxes are uJy by contract) and is
-- NULL for a non-positive flux — a non-detection has no magnitude, and the
-- S/N filter is the right tool for that population.
CREATE TABLE IF NOT EXISTS "public"."photometry" (
    "match_id" integer NOT NULL,
    "band" "text" NOT NULL,
    "flux" double precision,
    "flux_err" double precision,
    "wav" double precision,
    "snr" double precision GENERATED ALWAYS AS (
        CASE WHEN "flux_err" > 0 THEN "flux" / "flux_err" END
    ) STORED,
    "mag" double precision GENERATED ALWAYS AS (
        CASE WHEN "flux" > 0 THEN 23.9 - 2.5 * log("flux") END
    ) STORED,
    "object_id" integer,
    "wav_min" double precision,
    "wav_max" double precision
);
COMMENT ON COLUMN "public"."photometry"."wav_min" IS 'Blue edge of the band in microns, from the field''s photometry.toml; NULL where the config carried only the pivot wavelength.';
COMMENT ON COLUMN "public"."photometry"."wav_max" IS 'Red edge of the band in microns, from the field''s photometry.toml; NULL where the config carried only the pivot wavelength.';

COMMENT ON COLUMN "public"."photometry"."object_id" IS 'The object of the parent cross-match (Catalog Read Model phase 2a): a copy of catalog_matches.object_id, set by sync_photometry and re-pointed by relink_photometry_from_matches when the parent is re-matched; FK ON DELETE SET NULL. Lets the band filter and the object page read one indexed table.';


ALTER TABLE "public"."photometry" OWNER TO "postgres";


COMMENT ON TABLE "public"."photometry" IS 'The photometry: one row per (cross-match, band) with the flux and error in microjansky (always; AB magnitude = 23.9 - 2.5*log10(flux), NULL for a non-positive flux), the pivot wavelength and the band edges in microns, and the generated mag / snr. The source of truth since Catalog Read Model phase 2c: written with the cross-match by catalog_matches_upsert (a re-match replaces all of a match''s rows), object_id trigger-maintained, never a client-supplied value; bands_jsonb_of rebuilds the {flux_unit, bands} map for the sync stream and the exports. Band names are per-field photometry.toml config. Formerly object_photometry_bands (renamed 2026-10-26, phase 2b).';

COMMENT ON COLUMN "public"."photometry"."flux" IS 'Band flux in microjansky, copied verbatim from the jsonb (catalog_matches.photometry.flux_unit is always "uJy").';

COMMENT ON COLUMN "public"."photometry"."snr" IS 'Generated: flux / flux_err, NULL when the error is absent or non-positive. Signed — a non-detection can be negative, which is exactly what an "S/N > 3" filter should exclude.';

COMMENT ON COLUMN "public"."photometry"."mag" IS 'Generated: AB magnitude 23.9 - 2.5*log10(flux[uJy]), NULL for a non-positive flux (a non-detection has no magnitude and is simply absent from a magnitude-bounded selection).';



CREATE TABLE IF NOT EXISTS "public"."object_lists" (
    "id" integer NOT NULL,
    "name" "text" NOT NULL,
    "slug" "text" NOT NULL,
    "description" "text",
    "visibility" "text" DEFAULT 'private'::"text" NOT NULL,
    "is_system" boolean DEFAULT false NOT NULL,
    "color" "text",
    "icon" "text",
    "created_by" "uuid",
    "created_at" timestamp with time zone DEFAULT "now"(),
    "updated_at" timestamp with time zone DEFAULT "now"(),
    CONSTRAINT "object_lists_visibility_check" CHECK (("visibility" = ANY (ARRAY['private'::"text", 'public_read'::"text", 'public_edit'::"text"])))
);


ALTER TABLE "public"."object_lists" OWNER TO "postgres";


COMMENT ON TABLE "public"."object_lists" IS 'User-created or system-seeded lists of objects. Visibility controls who can see and edit the list. System lists (is_system=true) are seeded at migration time and cannot be deleted by users.';



CREATE TABLE IF NOT EXISTS "public"."object_list_members" (
    "id" integer NOT NULL,
    "list_id" integer NOT NULL,
    "object_id" integer,
    "ra" double precision NOT NULL,
    "dec" double precision NOT NULL,
    "notes" "text",
    "added_by" "uuid",
    "added_at" timestamp with time zone DEFAULT "now"()
);


ALTER TABLE "public"."object_list_members" OWNER TO "postgres";


COMMENT ON TABLE "public"."object_list_members" IS 'Members of object lists. Coordinates (ra, dec) are the durable positional key; object_id is a fast query key that gets refreshed after each objects rebuild via coordinate cross-matching.';



CREATE TABLE IF NOT EXISTS "public"."list_audit_log" (
    "id" integer NOT NULL,
    "list_id" integer NOT NULL,
    "object_id" integer,
    "user_id" "uuid",
    "action" "text" NOT NULL,
    "ra" double precision,
    "dec" double precision,
    "changed_at" timestamp with time zone DEFAULT "now"(),
    CONSTRAINT "list_audit_log_action_check" CHECK (("action" = ANY (ARRAY['add'::"text", 'remove'::"text"])))
);


ALTER TABLE "public"."list_audit_log" OWNER TO "postgres";



CREATE TABLE IF NOT EXISTS "public"."object_list_shares" (
    "id" integer NOT NULL,
    "list_id" integer NOT NULL,
    "user_id" "uuid" NOT NULL,
    "role" "text" DEFAULT 'viewer'::"text" NOT NULL,
    "granted_by" "uuid",
    "granted_at" timestamp with time zone DEFAULT "now"(),
    CONSTRAINT "object_list_shares_role_check" CHECK (("role" = ANY (ARRAY['viewer'::"text", 'editor'::"text"])))
);


ALTER TABLE "public"."object_list_shares" OWNER TO "postgres";


COMMENT ON TABLE "public"."object_list_shares" IS 'Per-user sharing grants on object_lists (issue #450). A share gives the grantee visibility of the list regardless of its visibility setting; role=editor additionally allows adding/removing members (same scope as public_edit — list metadata stays owner-only). Owner manages shares; grantees can remove their own share (leave).';



CREATE TABLE IF NOT EXISTS "public"."observations" (
    "observation" "text" NOT NULL,
    "program_slug" "text" NOT NULL,
    "jwst_program_id" integer NOT NULL,
    "field" "text" NOT NULL,
    "created_at" timestamp with time zone DEFAULT "now"(),
    "latest_deployment_id" integer,
    "file_globs" "text"[] NOT NULL DEFAULT '{}',
    "gratings" "text"[] NOT NULL DEFAULT '{}',
    "data_subdir" "text",
    "pointings" "jsonb",
    -- Config sync (issue #303): the observations.toml [<name>] section mirrored
    -- losslessly (stage overrides, config_groups — everything the typed columns
    -- above drop), so a reducer or ephemeral container can regenerate the local
    -- TOML from the cloud. config_hash is the client-computed sha256 of the
    -- canonical JSON form of the section (sorted keys), the divergence token for
    -- `campfire config pull/push/diff`; config_updated_at stamps the last sync.
    -- retired_at soft-retires a renamed/removed definition — sync is additive,
    -- rows are never deleted (storage_objects FKs + provenance history).
    "config" "jsonb",
    "config_hash" "text",
    "config_updated_at" timestamp with time zone,
    "retired_at" timestamp with time zone
);


ALTER TABLE "public"."observations" OWNER TO "postgres";


-- The pointings of an observation as rows: observations.pointings (jsonb, the
-- column the deploy writes) un-nested, with the column names and types of a
-- data release's pointings table. sync_observation_pointings (triggers.sql)
-- keeps it in step; nothing else writes it. Every data column is nullable: an
-- element with a missing key gives NULL, as it does in a release.
CREATE TABLE IF NOT EXISTS "public"."pointings" (
    "observation" "text" NOT NULL,
    "pointing_id" bigint NOT NULL,
    "msa_metadata_id" bigint,
    "msa_metadata_file" "text",
    "visit_ids" "text"[],
    "jwst_program_id" bigint,
    "jwst_observation_ids" "text"[],
    "ra" double precision,
    "dec" double precision,
    "position_angle" double precision,
    "gratings" "text"[],
    "filters" "text"[],
    "n_exposures" bigint,
    "n_dithers" bigint,
    "exposure_time" double precision,
    "date_obs_start" "text",
    "date_obs_end" "text",
    "footprint" double precision[]
);


ALTER TABLE "public"."pointings" OWNER TO "postgres";


COMMENT ON TABLE "public"."pointings" IS 'One row per NIRSpec MSA pointing of an observation: one mask configuration observed in one visit, with where the instrument pointed, what was taken and the outline of the four MSA quadrants on the sky. Maintained from observations.pointings by sync_observation_pointings; never written directly.';


COMMENT ON COLUMN "public"."pointings"."pointing_id" IS 'Number of the pointing within its observation, from 1, in the order observations.pointings lists them. With observation, the key. Renumbered when the observation''s pointings are rewritten in another order.';


COMMENT ON COLUMN "public"."pointings"."msa_metadata_id" IS 'MSAMETID of the mask configuration; unique within an observation only together with the visit.';


COMMENT ON COLUMN "public"."pointings"."position_angle" IS 'Aperture position angle (PA_APER) [deg].';


COMMENT ON COLUMN "public"."pointings"."exposure_time" IS 'Total exposure time of the pointing [s].';


COMMENT ON COLUMN "public"."pointings"."footprint" IS 'Outline of the four MSA quadrants [deg]: 32 numbers, quadrant by quadrant, four corners each, ra then dec. NULL when the outline is not that shape.';


CREATE TABLE IF NOT EXISTS "public"."deployments" (
    "id" integer NOT NULL,
    -- A deployment is anchored to EITHER a NIRSpec observation OR a NIRCam field
    -- (epic #261, N1): exactly one is non-null. `observation` was NOT NULL before
    -- NIRCam deploy became first-class; it is now nullable so a field-scoped deploy
    -- can record the same provenance (deployed_by/at, cfpipe_version, crds_context,
    -- config_snapshot) and drive the same draft->published->revoked lifecycle. The
    -- observation FK still holds (NULL references nothing).
    "observation" "text",
    "field" "text",
    "deployed_by" "uuid",
    "deployed_at" timestamp with time zone DEFAULT "now"(),
    "cfpipe_version" "text",
    "cal_version" "text",
    "crds_context" "text",
    "config_snapshot" "jsonb",
    "n_targets" integer,
    "n_spectra" integer,
    "n_new_targets" integer,
    "force_overwrite" boolean DEFAULT false,
    "source_ids_filter" integer[],
    "supabase_only" boolean DEFAULT false,
    -- What this deploy's reduction used, frozen at deploy time (provenance only; the
    -- current, editable lists are the nirspec_source_review rows). stuck_shutters is
    -- the stuck_closed_shutters.toml as {root: {source_id: [ordinals]}} (shape
    -- unchanged since the column was added); stuck_shutter_sources carries each
    -- entry's provenance tag beside it as {root: {source_id: 'hand'|'web'|'auto'}}
    -- (NULL on deploys that predate it); bkg_overrides is the
    -- nodded_background_overrides.toml as {root: {source_id: {nod: [nods]}}}.
    "stuck_shutters" "jsonb",
    "stuck_shutter_sources" "jsonb",
    "bkg_overrides" "jsonb",
    "reduced_at" timestamp with time zone,
    -- B2 (#218): deployment lifecycle. A deployment is the batch anchor for the
    -- draft -> published -> revoked flow. 'published' is the default so existing
    -- rows (and ordinary deploys) stay published; `deploy --in-prep` inserts with
    -- 'draft'. published_at/revoked_at stamp the transitions (set by the
    -- set_deployment_status RPC). The user-facing visibility gate lives on
    -- spectra.deploy_status; this column is the provenance/audit record.
    "status" "text" NOT NULL DEFAULT 'published' CONSTRAINT "deployments_status_check" CHECK (("status" = ANY (ARRAY['draft'::"text", 'published'::"text", 'revoked'::"text"]))),
    "published_at" timestamp with time zone,
    "revoked_at" timestamp with time zone,
    -- Completion marker. The deploy CLI inserts this row BEFORE it uploads (the
    -- registration flusher tags storage_objects with the id as batches land), so
    -- `status` alone cannot tell a finished deploy from one that died part-way.
    -- Stamped by the CLI's finalize step (mark_deployment_completed) only when the
    -- deploy ran to the end with no failed upload; NULL means it is still running,
    -- crashed, or left failures to retry. Provenance only: storage visibility does
    -- NOT wait on it (select_storage_objects_by_access gates on `status`), because
    -- an overwritten key has already lost its old bytes and hiding the new row
    -- would only take that key dark until a re-deploy. Rows that predate the
    -- column are filled by scripts/backfill_deployments_completed_at.sql.
    "completed_at" timestamp with time zone,
    -- What changed in this deploy, in the deployer's words (`campfire deploy
    -- --field F --changelog "..."`). Optional. A field deployment is one
    -- instrument's, so an entry says what changed for that instrument. A field
    -- page lists the entries of the published deploys since the field's latest
    -- release, and `campfire dr release` seeds a release's notes from them.
    "changelog" "text",
    CONSTRAINT "deployments_changelog_check" CHECK (("changelog" IS NULL OR ("char_length"("changelog") BETWEEN 1 AND 2000))),
    -- The imaging instrument of a field deployment: one deploy is one
    -- instrument's products of a field (NIRCam, or the HST instruments ACS/WFC
    -- and WFC3/IR), so a field carries a deployment history per instrument and
    -- "the field's NIRCam provenance" is a question about this column. NULL on
    -- an observation (NIRSpec) deployment. The deployments_set_instrument
    -- trigger fills 'nircam' for a field row written without one, which is what
    -- every field deployment was before the column existed.
    "instrument" "text",
    -- Exactly one scope: a NIRSpec observation or an imaging field (epic #261, N1).
    CONSTRAINT "deployments_scope_check" CHECK (("num_nonnulls"("observation", "field") = 1)),
    CONSTRAINT "deployments_instrument_check" CHECK ((
        ("field" IS NULL AND "instrument" IS NULL)
        OR ("field" IS NOT NULL AND "instrument" = ANY (ARRAY[
            'nircam'::"text", 'miri'::"text", 'acswfc'::"text", 'wfc3ir'::"text"
        ]))
    ))
);


ALTER TABLE "public"."deployments" OWNER TO "postgres";


CREATE SEQUENCE IF NOT EXISTS "public"."deployments_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE "public"."deployments_id_seq" OWNED BY "public"."deployments"."id";


ALTER TABLE ONLY "public"."deployments" ALTER COLUMN "id" SET DEFAULT "nextval"('"public"."deployments_id_seq"'::"regclass");


CREATE TABLE IF NOT EXISTS "public"."programs" (
    "program_slug" "text" NOT NULL,
    "program_name" "text" NOT NULL,
    "pi_name" "text",
    "description" "text",
    "cycle" integer,
    "is_public" boolean DEFAULT false,
    "created_at" timestamp with time zone DEFAULT "now"(),
    -- Config sync (issue #303) — same contract as observations: lossless
    -- programs.toml section, canonical-JSON sha256, last-sync stamp, soft retire.
    "config" "jsonb",
    "config_hash" "text",
    "config_updated_at" timestamp with time zone,
    "retired_at" timestamp with time zone
);


ALTER TABLE "public"."programs" OWNER TO "postgres";


-- First-class NIRCam field registry (issue #303) — the missing third leg of the
-- cloud-as-source-of-truth config loop (programs / observations / fields),
-- symmetric with `observations`. Synced from fields.toml, scoped to fields that
-- already have deployed NIRCam data, so the cloud table reflects what is actually
-- reduced. The full fields.toml section is mirrored losslessly into `config`
-- (jsonb) so nothing — nested tile WCS, jhat, wcs_shift, epoch defs — is dropped;
-- the commonly-queried bits are also lifted into typed columns. `latest_deployment_id`
-- mirrors observations. `coverage_area_*` are deploy-computed from <field>_layout.json
-- (exact survey area = non-zero pixels of the stacked exposure map x pixel area);
-- `expmap_pixel_scale_arcsec` comes from the same file. sync-fields upserts only
-- config columns so it never clobbers them. Read by get_nircam_fields /
-- get_nircam_field_summary / getNircamExpmaps.
CREATE TABLE IF NOT EXISTS "public"."fields" (
    "field" "text" NOT NULL,
    "display_name" "text",
    "filters" "text"[] NOT NULL DEFAULT '{}',
    "tiles" "text"[] NOT NULL DEFAULT '{}',
    "fiducial_tiles" "text"[] NOT NULL DEFAULT '{}',
    "epochs" "text"[] NOT NULL DEFAULT '{}',
    "programs" "text"[] NOT NULL DEFAULT '{}',
    -- Program numbers of the field's imaging, per telescope (the number
    -- spaces overlap): JWST's and Roman's from the file globs of the field's
    -- instruments, HST's from its exposures' headers (an HST name carries a
    -- program code, not the proposal number).
    "jwst_program_ids" integer[] NOT NULL DEFAULT '{}',
    "hst_program_ids" integer[] NOT NULL DEFAULT '{}',
    "roman_program_ids" integer[] NOT NULL DEFAULT '{}',
    "file_globs" "text"[] NOT NULL DEFAULT '{}',
    "center_ra" double precision,
    "center_dec" double precision,
    "config" "jsonb",
    "coverage_area_arcmin2" double precision,
    "coverage_area_deg2" double precision,
    -- Pixel scale (arcsec/pix) of the field's exposure-map grid. Deploy-owned,
    -- from <field>_layout.json. One value per field: expmap builds a single
    -- shared auto-WCS across every filter in the invocation, so all of a
    -- field's expmap FITS are pixel-registered on the same grid. Unlike the
    -- mosaics (whose scale is a key axis in mosaics) an expmap carries
    -- its scale only in CDELT1/2, so the web table has nothing else to read.
    "expmap_pixel_scale_arcsec" double precision,
    "latest_deployment_id" integer,
    "created_at" timestamp with time zone DEFAULT "now"(),
    -- Config sync (issue #303) — same contract as observations/programs. The
    -- lossless section already lives in `config` above; these add the canonical
    -- sha256 divergence token, the last-sync stamp, and soft retirement.
    "config_hash" "text",
    "config_updated_at" timestamp with time zone,
    "retired_at" timestamp with time zone,
    -- Coverage of the field's other imaging instruments, keyed by the layout
    -- token: {"acswfc": {"area_arcmin2": .., "area_deg2": ..,
    -- "pixel_scale_arcsec": .., "deployment_id": ..}}. Deploy-owned, from that
    -- instrument's <field>_layout.json, written one key at a time by
    -- set_field_coverage() and never by the config upsert. NIRCam's coverage
    -- is the typed columns above (coverage_area_*, expmap_pixel_scale_arcsec),
    -- which predate the other instruments and are part of the frozen release
    -- rows; field_coverage() returns one map for every instrument, which is
    -- what the readers use.
    "instrument_coverage" "jsonb" NOT NULL DEFAULT '{}'::"jsonb",
    -- The outline of each imaging instrument's coverage, for the portal's
    -- coverage panel, keyed by the layout token (NIRCam's included):
    -- {"nircam": {"rings": [[[ra, dec], ..], ..], "texp_range_s": [lo, hi],
    -- "deployment_id": ..}}. Deploy-owned, from that instrument's
    -- <field>_layout.json, written one key at a time by set_field_footprint().
    -- Its own column because it is large: only the field's page reads it.
    "footprints" "jsonb" NOT NULL DEFAULT '{}'::"jsonb",
    -- The field's named regions of the sky, from [[<field>.regions]] of
    -- fields.toml: [{"name", "center": [ra, dec], "radius_arcmin"} |
    -- {"name", "polygon": [[ra, dec], ..]}]. Config-owned (the field upsert).
    "regions" "jsonb" NOT NULL DEFAULT '[]'::"jsonb",
    CONSTRAINT "fields_pkey" PRIMARY KEY ("field")
);


ALTER TABLE "public"."fields" OWNER TO "postgres";


-- The mosaic index of every imaging instrument (NIRCam, and the HST
-- instruments ACS/WFC and WFC3/IR drizzled onto the same tiles). It was
-- `nircam_images` until HST mosaics joined it.
-- One logical mosaic per (instrument, field, tile, filter, pixel_scale,
-- extension, epoch).
-- The `version` axis is retired (epic #261, N2 / D3): the pipeline emits a
-- single canonical mosaic name per slot and re-combine overwrites it in place.
-- `epoch` names an exposure subset (fields.toml [<field>.epochs.<name>]) built
-- into its own mosaic; `''` is the full-field mosaic. It is NOT NULL DEFAULT ''
-- (never NULL) so the unique constraint still dedups full-field mosaics —
-- Postgres treats NULLs as distinct, which would defeat the upsert.
CREATE TABLE IF NOT EXISTS "public"."mosaics" (
    "mosaic_id" integer NOT NULL,
    "field" "text" NOT NULL,
    "tile" "text" NOT NULL,
    "filter" "text" NOT NULL,
    "pixel_scale" "text" NOT NULL,
    "extension" "text" NOT NULL,
    "epoch" "text" NOT NULL DEFAULT '',
    "file_path" "text" NOT NULL,
    "created_at" timestamp without time zone DEFAULT "now"(),
    "file_size" bigint,
    -- Lifecycle (epic #261, N2): mosaics are public science with the same
    -- draft->published->revoked gate as spectra, flipped by set_deployment_status.
    -- `deployment_id` links the mosaic to its NIRCam field deployment (provenance +
    -- the batch the lifecycle transition acts on). `deploy_status` is the public
    -- visibility gate the RLS reads (published => everyone; draft/revoked => admin).
    "deploy_status" "text" NOT NULL DEFAULT 'published' CONSTRAINT "mosaics_deploy_status_check" CHECK (("deploy_status" = ANY (ARRAY['draft'::"text", 'published'::"text", 'revoked'::"text"]))),
    "deployment_id" integer,
    -- The instrument token of the layout contract and of `cfpipe <instrument>`
    -- (campfire_layout.Instrument), the same vocabulary as exposures.instrument.
    -- Part of the row's identity: two instruments may carry a filter of the
    -- same name on the same tile. Last in the table because it was added to
    -- existing rows, which are all NIRCam's.
    "instrument" "text" NOT NULL DEFAULT 'nircam'::"text",
    CONSTRAINT "mosaics_instrument_check" CHECK (("instrument" = ANY (ARRAY[
        'nircam'::"text", 'miri'::"text", 'acswfc'::"text", 'wfc3ir'::"text"
    ])))
);


ALTER TABLE "public"."mosaics" OWNER TO "postgres";


CREATE SEQUENCE IF NOT EXISTS "public"."mosaics_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE "public"."mosaics_id_seq" OWNER TO "postgres";


ALTER SEQUENCE "public"."mosaics_id_seq" OWNED BY "public"."mosaics"."mosaic_id";


-- Per-exposure review rows of every imaging instrument (the review queue,
-- preview keys, reviewer masks and exclusions). Named `nircam_exposures` until
-- 2026-11, when the HST instruments joined: `instrument` tells them apart and
-- is part of a row's identity. Admin-only (RLS); deploy-populated, with the
-- reviewer's columns preserved across deploys.
CREATE TABLE IF NOT EXISTS "public"."exposures" (
    "id" integer NOT NULL,
    "field" "text" NOT NULL,
    "filter" "text" NOT NULL,
    "detector" "text" NOT NULL,
    "filename" "text" NOT NULL,
    "visit" "text",
    "date_obs" timestamp without time zone,
    "ra_center" double precision,
    "dec_center" double precision,
    "stage" "text" NOT NULL DEFAULT 'uncal'::"text",
    "review_status" "text" NOT NULL DEFAULT 'pending'::"text",
    "correction" "text" NOT NULL DEFAULT 'none'::"text",
    "png_path" "text",
    "full_png_path" "text",
    "image_width" integer,
    "image_height" integer,
    "mask_regions" "jsonb",
    "notes" "text",
    -- Last-writer-wins guard for triage review writes (web outbox): the
    -- client stamps each staged decision with its decision time, and the
    -- review API only applies an update when this column is null or <= the
    -- incoming stamp — so a delayed retry or keepalive duplicate of an older
    -- decision can never overwrite a newer one. timestamptz (unlike the
    -- legacy created/updated columns) because it round-trips a client epoch
    -- unambiguously.
    "review_decided_at" timestamp with time zone,
    "created_at" timestamp without time zone DEFAULT "now"(),
    "updated_at" timestamp without time zone DEFAULT "now"(),
    -- The instrument token of the layout contract and of `cfpipe <instrument>`
    -- (campfire_layout.Instrument). Last in the table because it was added to
    -- existing rows, which are all NIRCam's.
    "instrument" "text" NOT NULL DEFAULT 'nircam'::"text",
    -- A mask the pipeline found on its own (cfpipe's HST `trails` step writes
    -- satellite trails as a region file) reaches `mask_regions` once, on the
    -- deploy that first sees it: this is the content hash of the region file
    -- that deploy seeded from. A later deploy seeing the same hash leaves
    -- `mask_regions` alone, whatever a reviewer has done to it since
    -- (reshaped it, or deleted it: a null `mask_regions` beside a non-null
    -- seed hash means "reviewed, no mask", which a pull writes back to disk).
    "mask_seed_hash" "text",
    "exposure_time" double precision,
    CONSTRAINT "exposures_instrument_check" CHECK (("instrument" = ANY (ARRAY[
        'nircam'::"text", 'miri'::"text", 'acswfc'::"text", 'wfc3ir'::"text"
    ])))
);


ALTER TABLE "public"."exposures" OWNER TO "postgres";


-- The WCS an imaging exposure has had, one row per solution, written once by the
-- deploy and never changed (a re-aligned exposure gets a new row). `wcs_hash` is
-- the digest its storage_objects row and the mosaic manifests record
-- (campfire.storage.hashing.wcs_hash), so catalog.exposures joins the WCS of the
-- file the cloud holds, and there is no "current" pointer that could disagree
-- with it. Written and read back by campfire.exposure_wcs. Admin-only (RLS):
-- readers go through the catalog views.
CREATE TABLE IF NOT EXISTS "public"."exposure_wcs" (
    "instrument" "text" NOT NULL,
    "field" "text" NOT NULL,
    "filter" "text" NOT NULL,
    "filename" "text" NOT NULL,
    "wcs_hash" "text" NOT NULL,
    "naxis1" integer NOT NULL,
    "naxis2" integer NOT NULL,
    "ctype1" "text" NOT NULL,
    "ctype2" "text" NOT NULL,
    "crpix1" double precision NOT NULL,
    "crpix2" double precision NOT NULL,
    "crval1" double precision NOT NULL,
    "crval2" double precision NOT NULL,
    "cd1_1" double precision NOT NULL,
    "cd1_2" double precision NOT NULL,
    "cd2_1" double precision NOT NULL,
    "cd2_2" double precision NOT NULL,
    -- SIP: the coefficient of u^p v^q is element p * (order + 1) + q, from 0.
    "a_order" smallint,
    "b_order" smallint,
    "sip_a" double precision[],
    "sip_b" double precision[],
    -- wcs_lookup_tables.table_id of each axis (HST ACS), a NULL element for an
    -- axis without one; NULL without any.
    "cpdis_tables" "text"[],
    "d2im_tables" "text"[],
    -- ra, dec of points in order around the image's edge (exposure_wcs.py).
    "footprint" double precision[] NOT NULL,
    "created_at" timestamp with time zone NOT NULL DEFAULT "now"(),
    CONSTRAINT "exposure_wcs_pkey" PRIMARY KEY ("instrument", "field", "filter", "filename", "wcs_hash"),
    CONSTRAINT "exposure_wcs_hash_check" CHECK (("wcs_hash" ~ '^sha256:'::"text")),
    CONSTRAINT "exposure_wcs_sip_check" CHECK (
        ("cardinality"("sip_a") = ("a_order" + 1) * ("a_order" + 1)) IS NOT FALSE
        AND ("cardinality"("sip_b") = ("b_order" + 1) * ("b_order" + 1)) IS NOT FALSE),
    CONSTRAINT "exposure_wcs_footprint_check" CHECK (("cardinality"("footprint") >= 8 AND "cardinality"("footprint") % 2 = 0))
);

ALTER TABLE "public"."exposure_wcs" OWNER TO "postgres";


-- The distortion lookup tables an exposure's WCS can name (ACS: the WCSDVARR
-- and D2IMARR extensions), each distinct table once, under the digest of its
-- content. The same tables serve every exposure of a chip and filter.
CREATE TABLE IF NOT EXISTS "public"."wcs_lookup_tables" (
    "table_id" "text" NOT NULL,
    "naxis1" integer NOT NULL,
    "naxis2" integer NOT NULL,
    "crpix1" double precision NOT NULL,
    "crpix2" double precision NOT NULL,
    "crval1" double precision NOT NULL,
    "crval2" double precision NOT NULL,
    "cdelt1" double precision NOT NULL,
    "cdelt2" double precision NOT NULL,
    -- row by row, as numpy's ravel() gives them
    "table_values" real[] NOT NULL,
    "created_at" timestamp with time zone NOT NULL DEFAULT "now"(),
    CONSTRAINT "wcs_lookup_tables_pkey" PRIMARY KEY ("table_id"),
    CONSTRAINT "wcs_lookup_tables_size_check" CHECK (("cardinality"("table_values") = "naxis1" * "naxis2"))
);

ALTER TABLE "public"."wcs_lookup_tables" OWNER TO "postgres";


-- What a mosaic was built from, as its manifest file says: one row per manifest
-- a deploy put in the cloud, under the hash of the file, and one per exposure it
-- names. Written once and never changed; a rebuilt mosaic's manifest is another
-- file. catalog.mosaic_inputs joins the manifest that is active in
-- storage_objects, so it always describes the mosaic the cloud holds, and joins
-- exposure_wcs on the wcs_hash the manifest recorded: the WCS the exposure was
-- drizzled with. Written by campfire.deploy.mosaic_inputs. Admin-only (RLS).
CREATE TABLE IF NOT EXISTS "public"."mosaic_manifests" (
    "manifest_hash" "text" NOT NULL,
    "storage_key" "text" NOT NULL,
    "instrument" "text" NOT NULL,
    "field" "text" NOT NULL,
    "tile" "text" NOT NULL,
    "filter" "text" NOT NULL,
    "pixel_scale" "text" NOT NULL,
    "epoch" "text" NOT NULL DEFAULT ''::"text",
    "pipeline_version" "text",
    "created_at" timestamp with time zone NOT NULL DEFAULT "now"(),
    CONSTRAINT "mosaic_manifests_pkey" PRIMARY KEY ("manifest_hash"),
    CONSTRAINT "mosaic_manifests_hash_check" CHECK (("manifest_hash" ~ '^sha256:'::"text"))
);

ALTER TABLE "public"."mosaic_manifests" OWNER TO "postgres";

CREATE INDEX IF NOT EXISTS "idx_mosaic_manifests_storage_key" ON "public"."mosaic_manifests" USING "btree" ("storage_key");


CREATE TABLE IF NOT EXISTS "public"."mosaic_inputs" (
    "manifest_hash" "text" NOT NULL,
    "filename" "text" NOT NULL,
    "wcs_hash" "text",
    "visit" "text",
    "detector" "text",
    "date_obs" "text",
    "program_id" "text",
    "calibration_software_version" "text",
    "calibration_context" "text",
    CONSTRAINT "mosaic_inputs_pkey" PRIMARY KEY ("manifest_hash", "filename"),
    CONSTRAINT "mosaic_inputs_manifest_hash_fkey" FOREIGN KEY ("manifest_hash")
        REFERENCES "public"."mosaic_manifests"("manifest_hash") ON DELETE CASCADE
);

ALTER TABLE "public"."mosaic_inputs" OWNER TO "postgres";


CREATE SEQUENCE IF NOT EXISTS "public"."exposures_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE "public"."exposures_id_seq" OWNER TO "postgres";


ALTER SEQUENCE "public"."exposures_id_seq" OWNED BY "public"."exposures"."id";


-- NIRSpec rate-mask triage (P2, design §3.2). Detector-grain analogue of
-- exposures, keyed on (observation, exposure_root, detector). Admin-only
-- (RLS); deploy-populated (split-ownership upsert preserves web review state).
CREATE TABLE IF NOT EXISTS "public"."nirspec_rate_exposures" (
    "id" integer NOT NULL,
    "observation" "text" NOT NULL,
    "exposure_root" "text" NOT NULL,
    "detector" "text" NOT NULL,
    "filename" "text" NOT NULL,
    "grating" "text",
    "image_width" integer,
    "image_height" integer,
    "storage_key" "text",
    "stage" "text" NOT NULL DEFAULT 'rate'::"text",
    "review_status" "text" NOT NULL DEFAULT 'pending'::"text",
    "mask_regions" "jsonb",
    "notes" "text",
    "created_at" timestamp with time zone NOT NULL DEFAULT "now"(),
    "updated_at" timestamp with time zone NOT NULL DEFAULT "now"()
);


ALTER TABLE "public"."nirspec_rate_exposures" OWNER TO "postgres";


CREATE SEQUENCE IF NOT EXISTS "public"."nirspec_rate_exposures_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE "public"."nirspec_rate_exposures_id_seq" OWNER TO "postgres";


ALTER SEQUENCE "public"."nirspec_rate_exposures_id_seq" OWNED BY "public"."nirspec_rate_exposures"."id";


-- spectrum_exposures: NIRSpec nods-renderer grid (NIRSpec review loop, P4, design
-- §2c/§4.2). One row per canonical per-source spectrum-exposure
-- (observation, exposure_root, nod, detector, source_id) — the render backbone the
-- web nods renderer groups as rows=(exp_group, nod) × cols=detector per source.
-- REVIVED + REVISED from the epic-#210-B2 dead scaffold: the old spectrum_id NOT
-- NULL FK to spectra was unsatisfiable for an intermediates-only deploy (which runs
-- BEFORE stage-3 combine makes any spectrum row), so it is dropped and the table is
-- re-keyed to observations.observation (no FK). Deploy-populated (split-ownership upsert,
-- campfire.deploy.spectrum_grid) — exp_group comes from the pipeline's CFEXPGRP
-- header stamp. Admin-only: reduction intermediates, never user-facing science. The
-- physical object (key/hash/size/backend) lives in storage_objects (product_type
-- 'nirspec_spectrum_exposure'); this table owns render columns + reviewer lifecycle
-- state (review_status, notes — set by the web, not deploy).
CREATE TABLE IF NOT EXISTS "public"."spectrum_exposures" (
    "id" integer NOT NULL,
    "observation" "text" NOT NULL,
    "exposure_root" "text" NOT NULL,
    "nod" "text" NOT NULL,
    "detector" "text" NOT NULL,
    "source_id" integer NOT NULL,
    "exp_group" integer,
    "grating" "text",
    "filename" "text" NOT NULL,
    "storage_key" "text",
    "image_width" integer,
    "image_height" integer,
    "stage" "text" NOT NULL DEFAULT 'cal'::"text",
    "review_status" "text" NOT NULL DEFAULT 'pending'::"text",
    "notes" "text",
    "created_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    "updated_at" timestamp with time zone DEFAULT "now"() NOT NULL
);


ALTER TABLE "public"."spectrum_exposures" OWNER TO "postgres";


CREATE SEQUENCE IF NOT EXISTS "public"."spectrum_exposures_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE "public"."spectrum_exposures_id_seq" OWNER TO "postgres";


ALTER SEQUENCE "public"."spectrum_exposures_id_seq" OWNED BY "public"."spectrum_exposures"."id";


COMMENT ON TABLE "public"."spectrum_exposures" IS 'NIRSpec nods-renderer grid (review loop P4). One row per canonical per-source spectrum-exposure (observation, exposure_root, nod, detector, source_id); deploy-populated, admin-only. exp_group is the pipeline CFEXPGRP grouping. Revived+revised from the epic-#210-B2 scaffold (dropped the spectra FK; re-keyed to observations.observation).';

COMMENT ON COLUMN "public"."spectrum_exposures"."exposure_root" IS 'Pipeline 2-token root (e.g. jw07076020001_04101), with the exposure token broken out as `nod`. NB: DIFFERENT semantics from nirspec_rate_exposures.exposure_root (3 tokens, detector-stripped) — deliberate, matching observation.group_files and the nods grid key.';

COMMENT ON COLUMN "public"."spectrum_exposures"."exp_group" IS 'Pipeline-computed exposure-group id (subpixel-dither), read from the canonical FITS CFEXPGRP header card. One value per group, spanning nods+detectors; a render/grouping attribute, NOT part of the unique key. Nullable (files predating the P4 stamp).';


-- nirspec_source_review: the cloud home of the two per-observation reducer-decision
-- files, reference/nirspec/<obs>/stuck_closed_shutters.toml and
-- nodded_background_overrides.toml. One row per (observation, exposure_root,
-- source_id) — a SOURCE-scoped grain, coarser than the spectrum_exposures render grid
-- (which is per nod×detector). Each row carries two independent entries, one per file:
--   stuck_shutters  = [1,2,3]     ordinal list, as the TOML holds it. [] is an entry
--                                  too: "vetted, none stuck", which stops the pipeline's
--                                  auto-detector re-adding the source. NULL = no entry.
--   stuck_source    = provenance of the stuck entry: 'hand' (typed into the TOML),
--                                  'web' (set in the portal's nods view), 'auto' (the
--                                  pipeline's detector). NULL beside a non-null list is
--                                  "unknown" (rows that predate the column, backfilled
--                                  deployment snapshots) and reads as 'hand'.
--   bkg_overrides   = {"3":[1]}   {nod: [nods]}; keys/values are exposure-sequence
--                                  numbers, not indices; an empty list excludes the nod.
--                                  NULL = no entry.
-- The entries are the sync unit of `campfire config push / pull / diff` (the config
-- plane): each is reconciled three-way against the value a machine last agreed on with
-- this table. Every writer (the CLI, the deploy, the portal's nods view) goes through
-- nirspec_review_apply, a guarded write: a change to one entry lands only if the
-- entry still holds the value that writer read. Rows are never deleted; clearing an
-- entry sets its column NULL. Admin-only (RLS); never uploaded to object storage
-- (deployments.stuck_shutters / .bkg_overrides are the per-deploy snapshots of what a
-- reduction used). exposure_root is the 2-token root (jw07076020001_04101), same
-- semantics as spectrum_exposures.exposure_root.
CREATE TABLE IF NOT EXISTS "public"."nirspec_source_review" (
    "id" integer NOT NULL,
    "observation" "text" NOT NULL,
    "exposure_root" "text" NOT NULL,
    "source_id" integer NOT NULL,
    "stuck_shutters" "jsonb",
    "bkg_overrides" "jsonb",
    "notes" "text",
    "created_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    "updated_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    "stuck_source" "text" CONSTRAINT "nirspec_source_review_stuck_source_check" CHECK (("stuck_source" = ANY (ARRAY['hand'::"text", 'web'::"text", 'auto'::"text"])))
);


ALTER TABLE "public"."nirspec_source_review" OWNER TO "postgres";


CREATE SEQUENCE IF NOT EXISTS "public"."nirspec_source_review_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE "public"."nirspec_source_review_id_seq" OWNER TO "postgres";


ALTER SEQUENCE "public"."nirspec_source_review_id_seq" OWNED BY "public"."nirspec_source_review"."id";


COMMENT ON TABLE "public"."nirspec_source_review" IS 'Cloud home of the NIRSpec stuck-shutter and nodded-background-override lists (reference/nirspec/<obs>/*.toml), synced by `campfire config push / pull / diff` and edited in the portal''s nods view. One row per (observation, exposure_root, source_id) holding two independent entries: stuck_shutters ([ordinals]; [] = vetted, none stuck; NULL = no entry) with its provenance stuck_source (hand / web / auto; NULL = unknown, reads as hand), and bkg_overrides ({nod: [nods]}; NULL = no entry). Admin-only; rows are never deleted; every writer (CLI, deploy, portal) goes through nirspec_review_apply.';


-- storage_objects: the keystone shadow index of every object in cloud storage
-- (epic #210, F1). Deploy writes one row per uploaded object using canonical keys
-- from the campfire_layout contract; a backfill/reconcile pass covers historical
-- pointers and adopts bucket orphans. Additive + inert: nothing reads it as
-- authoritative until a coverage gate proves 100% of live pointers have rows.
-- line_fits: emission-line fluxes measured at the INSPECTED redshift.
-- Produced by `cfpipe nirspec linefit`
-- from reference/nirspec/<obs>/redshifts.toml (itself materialized from
-- objects.redshift / redshift_quality by `campfire pull`) and published by
-- `campfire deploy lines` / `campfire deploy --obs`. One row per spectrum,
-- replaced wholesale on every re-fit; the per-line measurements live in the
-- `lines` jsonb keyed by the pipeline line name (Halpha, OIII5007, ...,
-- Halpha_broad), mirroring catalog_matches.photometry so the sync client
-- pivots it into a wide catalog without a schema change per line. The z_*
-- columns, fit_object_name and object_version are the provenance ledger: z_used is the redshift the
-- fluxes were measured at, object_version the objects.version it came from, so
-- line_fits_status can flag a fit whose inspected redshift has since
-- moved. program_slug / observation are denormalized for row-local RLS like
-- spectra; the SELECT policy defers to the parent spectrum's visibility.
CREATE TABLE IF NOT EXISTS "public"."line_fits" (
    "spectrum_id" integer NOT NULL,
    "grating" "text" NOT NULL,
    "program_slug" "text" NOT NULL,
    "observation" "text" NOT NULL,
    "z_used" double precision NOT NULL,
    "z_source" "text" DEFAULT 'inspected'::"text" NOT NULL,
    "z_quality" integer DEFAULT 0 NOT NULL,
    "fit_object_name" "text",
    "object_version" integer,
    "z_fit" double precision,
    "z_fit_err" double precision,
    "dv" double precision,
    "dv_err" double precision,
    "sigma_v" double precision,
    "sigma_v_err" double precision,
    "kin_source" "text",
    "n_lines" integer DEFAULT 0 NOT NULL,
    "n_detected" integer DEFAULT 0 NOT NULL,
    "n_broad" integer DEFAULT 0 NOT NULL,
    "chi2" double precision,
    "dof" integer,
    "fit_version" "text" NOT NULL,
    "cfpipe_version" "text",
    "f_lsf" double precision,
    "spectrum_hash" "text",
    "spectrum_science_hash" "text",
    "fitted_at" timestamp with time zone,
    "created_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    "updated_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    "stale_redshift" boolean DEFAULT false NOT NULL,
    CONSTRAINT "line_fits_spectrum_science_hash_check" CHECK (("spectrum_science_hash" IS NULL OR "spectrum_science_hash" ~ '^sha256:[0-9a-f]{64}$'::"text")),
    CONSTRAINT "line_fits_z_source_check" CHECK (("z_source" = ANY (ARRAY['inspected'::"text", 'auto'::"text"]))),
    CONSTRAINT "line_fits_z_quality_check" CHECK ((("z_quality" >= 0) AND ("z_quality" <= 4)))
);
COMMENT ON COLUMN "public"."line_fits"."stale_redshift" IS 'Stored line_fit_stale_redshift(object, fit): the object''s inspected redshift / quality / version moved since this fit (Catalog Read Model phase 2a). Trigger-maintained: computed on every write of the row (compute_line_fit_stale) and recomputed when the object is inspected or regrouped (recompute_line_fit_stale); false when the fit has no object. The catalog filters read this column; line_fits_status still evaluates the rule live, and check_measurement_object_links.sql asserts the two agree.';


ALTER TABLE "public"."line_fits" OWNER TO "postgres";


COMMENT ON TABLE "public"."line_fits" IS 'Emission-line fluxes per spectrum, measured at the inspected redshift (cfpipe nirspec linefit -> campfire deploy lines). One row per spectrum, replaced on re-fit by line_fits_upsert together with its lines rows, which hold the per-line measurements (the `lines` jsonb blob was dropped in Catalog Read Model phase 2c; lines_jsonb_of rebuilds the {line: record} map for the sync stream and the exports). z_used / z_quality / object_version record the inspection state the fit used (see line_fits_status for staleness). Formerly spectrum_line_fits (renamed 2026-10-26, Catalog Read Model phase 2b).';

COMMENT ON COLUMN "public"."line_fits"."spectrum_science_hash" IS 'Science-content sha256 of the spectrum the fit was made from (the SCIHASH card cfpipe nirspec linefit writes since P0b; same definition as spectra.science_hash). line_fit_stale_spectrum compares it with spectra.science_hash when both exist, so a redeploy that only rewrote volatile header cards does not read as a stale fit (P0c); NULL on products fitted before the card existed, which fall back to spectrum_hash.';

COMMENT ON COLUMN "public"."line_fits"."z_source" IS 'inspected = the portal redshift (objects.redshift at quality >= the pipeline min_quality); auto = the pipeline zfit redshift (QA fits, deployed only with --allow-auto-z).';


-- lines: the `lines` jsonb of line_fits unnested to one row
-- per (spectrum, catalog line) so the catalog can be FILTERED and SORTED on a
-- line's S/N or flux ("all CIII] detections at S/N > 3") from an index instead
-- of a jsonb scan. Derived, never written by deploy: the sync_lines
-- trigger rebuilds a spectrum's rows on every insert/update of the parent
-- row's `lines`, and the FK cascades a dropped fit. Columns are the subset a
-- selection needs; the full record (kinematics, continuum, label, ...) stays
-- in the jsonb. `line` is the catalog key exactly as in the jsonb (components
-- such as CIII1907, broad components as <line>_broad, doublet totals such as
-- CIII1908 — select on the totals, see the parent column comment).
CREATE TABLE IF NOT EXISTS "public"."lines" (
    "spectrum_id" integer NOT NULL,
    "line" "text" NOT NULL,
    "component" "text" DEFAULT 'narrow'::"text" NOT NULL,
    "wave_rest" double precision,
    "flux" double precision,
    "flux_err" double precision,
    "snr" double precision,
    "ew_rest" double precision,
    "ew_rest_err" double precision,
    "flags" integer DEFAULT 0 NOT NULL,
    "blend_into" "text",
    "object_id" integer,
    "label" "text",
    "wave_obs" double precision,
    "cont" double precision,
    "cont_err" double precision,
    "dv" double precision,
    "dv_err" double precision,
    "sigma_v" double precision,
    "sigma_v_err" double precision,
    "sigma_lsf_kms" double precision,
    "complex" integer,
    "chi2" double precision,
    "dof" integer,
    "npix" integer,
    "tied_to" "text",
    "members" "text"[]
);
COMMENT ON COLUMN "public"."lines"."label" IS 'Display label of the line (e.g. "[O III]λ5007"), as the pipeline wrote it; a function of `line`, stored so the row is self-describing.';
COMMENT ON COLUMN "public"."lines"."complex" IS 'Index of the fit complex (group of lines fitted together) this line belongs to within its spectrum''s fit; chi2 / dof / npix are per complex and repeat on every member.';
COMMENT ON COLUMN "public"."lines"."members" IS 'Doublet totals only: the two component line names the total was built from; NULL on a component or a stand-alone line.';
COMMENT ON COLUMN "public"."lines"."tied_to" IS 'Name of the line whose kinematics this line''s were tied to (flags bit 1), NULL when free.';

COMMENT ON COLUMN "public"."lines"."object_id" IS 'The object this measurement belongs to (Catalog Read Model phase 2a): targets.object_id through the row''s spectrum, trigger-maintained (set by sync_lines, re-pointed by relink_lines_from_targets / relink_lines_from_spectra when a target regroups or a spectrum moves; FK ON DELETE SET NULL when objects are rebuilt). What makes "object has line L above S/N x" one indexed EXISTS instead of a three-hop join.';


ALTER TABLE "public"."lines" OWNER TO "postgres";


COMMENT ON TABLE "public"."lines" IS 'The emission-line measurements: one row per (spectrum, catalog line) with every field the pipeline measured (label, component, wavelengths, flux, S/N, equivalent width, continuum, kinematics, the fit complex''s chi2 / dof / npix, flags, blend_into / tied_to / members). The source of truth since Catalog Read Model phase 2c: written with the fit by line_fits_upsert (a re-fit replaces all of a spectrum''s rows), object_id trigger-maintained, never a client-supplied value. Select on doublet totals (CIII1908, OII3727, SII6725, ...) rather than components. Formerly spectrum_lines (renamed 2026-10-26, phase 2b).';


CREATE TABLE IF NOT EXISTS "public"."storage_objects" (
    "id" bigint NOT NULL,
    "backend" "text" NOT NULL,
    "bucket" "text" NOT NULL,
    "storage_key" "text" NOT NULL,
    "content_hash" "text" NOT NULL,
    -- Secondary, science-only content digest (epic #261, N1 / D1). For products
    -- that re-save identical science with volatile bytes (a NIRCam canonical
    -- exposure re-written by the pipeline gets fresh header timestamps, so its
    -- whole-file sha256 changes even when SCI+DQ do not), deploy compares this
    -- stable sha256(SCI+DQ) to skip re-uploading unchanged exposures. content_hash
    -- stays the authoritative whole-file hash that download/copy verification
    -- checks; sci_dq_hash is only a change-detection key. NULL for products with
    -- no partial digest (everything except nircam_exposure today).
    "sci_dq_hash" "text",
    -- Astrometric half of the same change-detection identity. sci_dq_hash alone
    -- is blind to a re-ALIGNMENT: the align (and wcs_shift) steps rewrite an
    -- exposure's WCS without touching a single SCI or DQ pixel, so a re-aligned
    -- exposure deduped as "unchanged" and the cloud copy kept its pre-alignment
    -- astrometry indefinitely. Deploy requires every digest of the identity to
    -- match before skipping an upload. sha256 over the WCS-defining header cards (see
    -- campfire.storage.hashing.wcs_hash). NULL for products that compare on the
    -- whole-file hash, and on exposure rows written before this column existed —
    -- the push planner reconciles those against content_hash and backfills.
    "wcs_hash" "text",
    -- Third part of that identity: ERR and the variance arrays, which a step can
    -- change alone (the bkg step refits VAR_RNOISE). NULL as for wcs_hash.
    "err_hash" "text",
    "science_hash" "text",
    "size_bytes" bigint NOT NULL,
    -- Bytes as stored in the bucket for transport-compressed products (gzipped
    -- mosaic FITS, epic #261 / PR #383); NULL = stored verbatim. size_bytes
    -- stays the LOGICAL (uncompressed) size that client-side dedup and the
    -- stat fast-path compare against local plain files.
    "stored_size_bytes" bigint,
    "content_type" "text" NOT NULL,
    "product_type" "text" NOT NULL,
    "instrument" "text",
    "status" "text" NOT NULL DEFAULT 'active'::"text",
    -- Data releases (P2): which root the key lives under. 'live' rows are the
    -- mutable current pointers (upserted in place on redeploy); 'archive' rows
    -- describe write-once objects under archive/<sha256>/<relpath>, written by
    -- retain-on-supersede and the DR byte pass, never by a client PUT, and
    -- protected by the protect_archive_rows trigger: the only UPDATEs are the
    -- status transitions archived -> collecting (a collection claimed the
    -- object, P4e) and archived -> collected (legacy), and the only DELETE is
    -- of a collecting row by dr_archive_collect_finish, after its bytes went.
    "root" "text" NOT NULL DEFAULT 'live'::"text",
    -- Row-local program scope (the row_local_rls pattern) so an archive row can
    -- be authorized without a join to a live spectrum that may have moved on.
    -- Set for NIRSpec rows (from spectra.program_slug); NULL for NIRCam.
    "program_slug" "text",
    -- Archive provenance: the live key whose bytes this object retained, when,
    -- and the deployment whose upload superseded them (NULL for a freeze copy).
    "archived_from_key" "text",
    "archived_at" timestamp with time zone,
    "archived_by_deployment" integer,
    -- Mosaic retention (design §4.2): a collected archive row keeps hash, size
    -- and date so a manifest resolves to "existed, collected on <date>".
    "collected_at" timestamp with time zone,
    -- Collection ownership (P4e): the run that claimed a collecting row
    -- (dr_archive_collect_begin); only that run may delete its bytes and its
    -- row (dr_archive_collect_verify / _finish), so a run taken over after a
    -- stall can never delete bytes a later run recreated under the same key.
    "collect_claim" "uuid",
    "observation" "text",
    "field" "text",
    "filter" "text",
    "spectrum_name" "text",
    "exposure_ref" "text",
    "deployment_id" integer,
    "cfpipe_version" "text",
    "uploaded_by" "uuid",
    "created_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    "updated_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    CONSTRAINT "storage_objects_backend_check" CHECK (("backend" = ANY (ARRAY['r2'::"text", 'osn'::"text"]))),
    CONSTRAINT "storage_objects_bucket_check" CHECK (("bucket" = ANY (ARRAY['data'::"text", 'tiles'::"text"]))),
    CONSTRAINT "storage_objects_status_check" CHECK (("status" = ANY (ARRAY['active'::"text", 'superseded'::"text", 'revoked'::"text", 'archived'::"text", 'collecting'::"text", 'collected'::"text"]))),
    CONSTRAINT "storage_objects_root_check" CHECK (("root" = ANY (ARRAY['live'::"text", 'archive'::"text"]))),
    -- An archive row is exactly an archived or collected object under archive/
    -- or public/ (the archive's two pools); a live row never carries those statuses.
    CONSTRAINT "storage_objects_root_status_check" CHECK (
        ("root" = 'live'::"text" AND "status" <> ALL (ARRAY['archived'::"text", 'collected'::"text"]))
        OR ("root" = 'archive'::"text" AND "status" = ANY (ARRAY['archived'::"text", 'collecting'::"text", 'collected'::"text"]) AND ("storage_key" LIKE 'archive/%' OR "storage_key" LIKE 'public/%'))),
    -- The layout contract's instrument tokens (campfire_layout.Instrument).
    CONSTRAINT "storage_objects_instrument_check" CHECK (("instrument" IS NULL OR "instrument" = ANY (ARRAY['nirspec'::"text", 'nircam'::"text", 'miri'::"text", 'acswfc'::"text", 'wfc3ir'::"text"]))),
    -- content_hash is scheme-prefixed: 'sha256:<hex>' is authoritative (deploy hashes
    -- the local file; spectra backfill reuses spectra.file_hash); 'etag:<hex>' is
    -- provisional from an S3 LIST/HEAD (no GET) for backfilled objects with no stored
    -- sha256, upgraded to sha256 by the A1 copy+verify pass (#215). No raw/bare hex.
    CONSTRAINT "storage_objects_content_hash_check" CHECK (("content_hash" ~ '^(sha256|etag):'::"text")),
    -- sci_dq_hash, when present, is always an authoritative sha256 (no provisional
    -- etag form — it is computed from the local FITS arrays, never a HEAD).
    CONSTRAINT "storage_objects_sci_dq_hash_check" CHECK (("sci_dq_hash" IS NULL OR "sci_dq_hash" ~ '^sha256:'::"text")),
    -- wcs_hash, like sci_dq_hash, is always an authoritative sha256 when present
    -- (computed from the local FITS header cards, never from a HEAD).
    CONSTRAINT "storage_objects_wcs_hash_check" CHECK (("wcs_hash" IS NULL OR "wcs_hash" ~ '^sha256:'::"text")),
    CONSTRAINT "storage_objects_err_hash_check" CHECK (("err_hash" IS NULL OR "err_hash" ~ '^sha256:'::"text")),
    CONSTRAINT "storage_objects_science_hash_check" CHECK (("science_hash" IS NULL OR "science_hash" ~ '^sha256:[0-9a-f]{64}$'::"text")),
    -- product_type tracks the campfire_layout PRODUCTS registry (every entry with a
    -- non-null bucket). A new cloud-backed product type requires a migration here.
    CONSTRAINT "storage_objects_product_type_check" CHECK (("product_type" = ANY (ARRAY[
        'nirspec_spec'::"text", 'spectrum_json'::"text", 'spectrum_1d_json'::"text", 'zfit'::"text",
        'nirspec_lines'::"text", 'nirspec_lines_json'::"text", 'nirspec_redshifts'::"text",
        'nirspec_spectrum_exposure'::"text", 'nirspec_rate'::"text",
        'rgb'::"text", 'sed'::"text",
        'nircam_exposure'::"text", 'nircam_exposure_preview'::"text",
        'nircam_exposure_full'::"text", 'nircam_mosaic'::"text", 'nircam_rgb'::"text",
        'nircam_expmap'::"text", 'nircam_expmap_plot'::"text",
        'nircam_mosaic_thumbnail'::"text", 'nircam_mosaic_quicklook'::"text", 'nircam_layout'::"text",
        'nircam_mosaic_manifest'::"text", 'nircam_align_catalog'::"text",
        'tile'::"text", 'photometry_pz'::"text",
        'nirspec_manual_mask'::"text", 'nirspec_stuck_shutters'::"text",
        'nirspec_bkg_override'::"text", 'nircam_mask'::"text", 'nircam_astrom_cat'::"text",
        'nircam_bad_pixel'::"text", 'nircam_flat'::"text", 'nircam_wisp'::"text",
        'miri_exposure'::"text", 'miri_exposure_preview'::"text", 'miri_exposure_full'::"text",
        'miri_mosaic'::"text", 'miri_mosaic_thumbnail'::"text", 'miri_mosaic_quicklook'::"text",
        'miri_expmap'::"text", 'miri_expmap_plot'::"text", 'miri_layout'::"text",
        'miri_mosaic_manifest'::"text", 'miri_align_catalog'::"text",
        'miri_mask'::"text", 'miri_superbg'::"text",
        'acswfc_exposure'::"text", 'acswfc_exposure_preview'::"text", 'acswfc_exposure_full'::"text",
        'acswfc_mosaic'::"text", 'acswfc_mosaic_thumbnail'::"text", 'acswfc_mosaic_quicklook'::"text",
        'acswfc_expmap'::"text", 'acswfc_expmap_plot'::"text", 'acswfc_layout'::"text",
        'acswfc_mosaic_manifest'::"text", 'acswfc_align_catalog'::"text", 'acswfc_mask'::"text",
        'wfc3ir_exposure'::"text", 'wfc3ir_exposure_preview'::"text", 'wfc3ir_exposure_full'::"text",
        'wfc3ir_mosaic'::"text", 'wfc3ir_mosaic_thumbnail'::"text", 'wfc3ir_mosaic_quicklook'::"text",
        'wfc3ir_expmap'::"text", 'wfc3ir_expmap_plot'::"text", 'wfc3ir_layout'::"text",
        'wfc3ir_mosaic_manifest'::"text", 'wfc3ir_align_catalog'::"text", 'wfc3ir_mask'::"text"
    ])))
);


ALTER TABLE "public"."storage_objects" OWNER TO "postgres";

-- Perf T1-5 (#501): this table churns (deploy overwrites rows in place) and
-- the default 20 % dead-tuple threshold let it reach 14 % dead with the last
-- autovacuum weeks old. 2 % keeps the heap and its indexes compact.
ALTER TABLE "public"."storage_objects" SET (autovacuum_vacuum_scale_factor = 0.02);


CREATE SEQUENCE IF NOT EXISTS "public"."storage_objects_id_seq"
    AS bigint
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE "public"."storage_objects_id_seq" OWNER TO "postgres";


ALTER SEQUENCE "public"."storage_objects_id_seq" OWNED BY "public"."storage_objects"."id";


COMMENT ON TABLE "public"."storage_objects" IS 'Shadow index of every object in cloud storage (epic #210, F1). One row per data-bucket object; written by deploy and a backfill/reconcile pass. Tiles are intentionally NOT indexed per-object (kept on R2, aggregated in map_layers.total_size_bytes); the budget RPC unions both. Additive and inert until a coverage gate proves it complete.';

COMMENT ON COLUMN "public"."storage_objects"."content_hash" IS 'Scheme-prefixed integrity token. ''sha256:<hex>'' is authoritative (deploy hashes the local file; spectra backfill reuses spectra.file_hash). ''etag:<hex>'' is provisional from an S3 LIST/HEAD (no GET) for backfilled objects with no stored sha256; the A1 copy+verify pass (#215) upgrades it to sha256.';

COMMENT ON COLUMN "public"."storage_objects"."filter" IS 'Typed, indexed scope column for per-filter NIRCam products (nircam_exposure/_preview/_full, nircam_mosaic, nircam_expmap), denormalized from the campfire_layout key''s <field>/<filter>/ segment by deploy/row_for_key. NULL for NIRSpec and field-level products (no filter concept). Mirrors observation/field/spectrum_name — lets the registry filter/aggregate by filter without parsing keys.';

COMMENT ON COLUMN "public"."storage_objects"."spectrum_name" IS 'Typed, indexed scope column (not an FK). spectra.spectrum_name is GENERATED from fits_path and not uniquely constrained, so an FK would over-constrain; an index provides the joinability the registry needs.';

COMMENT ON COLUMN "public"."storage_objects"."exposure_ref" IS 'Stable per-exposure reference for intermediate products (nircam rootname; nirspec (root,nod,detector,source) tuple). Backs the partial unique (product_type, exposure_ref) WHERE status=''active'' — one current object per product/exposure.';

COMMENT ON COLUMN "public"."storage_objects"."sci_dq_hash" IS 'Science-only sha256(SCI+DQ) change-detection digest (epic #261, N1). Lets deploy skip re-uploading a NIRCam canonical exposure whose science is unchanged even though its whole-file content_hash shifted (pipeline re-save bumps header timestamps). Paired with wcs_hash and err_hash: all must match for deploy to skip an upload, since the array digest alone cannot see a re-alignment or a change to the errors. content_hash remains the authoritative whole-file integrity token; this is never used for download/copy verification. NULL for products without a partial digest.';

COMMENT ON COLUMN "public"."storage_objects"."wcs_hash" IS 'Astrometric change-detection digest: sha256 over the WCS-defining header cards of a NIRCam canonical exposure. The companion to sci_dq_hash — the align and wcs_shift steps rewrite an exposure''s WCS without touching a SCI or DQ pixel, so a science-only identity skipped re-aligned exposures and left the cloud copy on its pre-alignment astrometry. Never used for download/copy verification. NULL for whole-file-identity products, and on exposure rows written before this column existed (the push planner reconciles those against content_hash and backfills the digest without re-uploading).';
COMMENT ON COLUMN "public"."storage_objects"."err_hash" IS 'Change-detection digest of an imaging exposure''s ERR and VAR_* arrays (campfire.storage.hashing). The third part of its identity, with sci_dq_hash and wcs_hash: a step can refit the variances and touch no SCI or DQ pixel. Never used for download/copy verification. NULL for whole-file-identity products, and on exposure rows written before this column existed (the push planner reconciles those as it does for wcs_hash).';
COMMENT ON COLUMN "public"."storage_objects"."science_hash" IS 'Science-content sha256 for NIRSpec FITS products (nirspec_spec, nirspec_lines; P0b). Same definition as spectra.science_hash; NULL for every other product type and for rows that predate the backfill.';

COMMENT ON COLUMN "public"."storage_objects"."status" IS 'active = current object; superseded = replaced by a newer hash (tombstone, GC-eligible later); revoked = un-published. Only active rows count toward the budget and the partial-unique constraint.';
COMMENT ON COLUMN "public"."storage_objects"."root" IS 'live = mutable current pointer (upserted in place); archive = write-once object under archive/<sha256>/<relpath> (data releases, P2). Archive rows are never deleted and only move archived -> collected (protect_archive_rows).';
COMMENT ON COLUMN "public"."storage_objects"."program_slug" IS 'Row-local program scope for NIRSpec rows (copied from spectra.program_slug by deploy / the retain step / the backfill), so archive rows authorize without a live join. NULL for NIRCam products.';
COMMENT ON COLUMN "public"."storage_objects"."archived_from_key" IS 'Archive rows: the live key whose previous bytes this object retained (retain-on-supersede); NULL for a copy made by a DR freeze.';


-- deploy_events: append-only audit log for the intermediate-product lifecycle
-- (epic #210, B2/B3). One row per lifecycle action (upload/publish/revoke/
-- recover/supersede/delete). Mirrors download_log's shape. Written only by the
-- lifecycle RPCs (SECURITY DEFINER, service_role/admin) — never by a direct
-- client insert — so the action record is trustworthy. Admin-readable.
CREATE TABLE IF NOT EXISTS "public"."deploy_events" (
    "id" "uuid" DEFAULT "gen_random_uuid"() NOT NULL,
    "actor" "uuid",
    "action" "text" NOT NULL,
    "deployment_id" integer,
    "observation" "text",
    -- NIRCam field scope (audit B5, Phase 3). Mirrors deployments.field; first-
    -- class column (was buried in metadata->>'field'). NULL for NIRSpec events.
    "field" "text",
    "spectrum_name" "text",
    "object_id" integer,
    "status_from" "text",
    "status_to" "text",
    "affected_count" integer,
    "host" "text",
    "metadata" "jsonb",
    "occurred_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    CONSTRAINT "deploy_events_action_check" CHECK (("action" = ANY (ARRAY['upload'::"text", 'publish'::"text", 'revoke'::"text", 'recover'::"text", 'supersede'::"text", 'delete'::"text", 'config_sync'::"text", 'archive'::"text", 'collect'::"text", 'freeze'::"text", 'publish_dr'::"text", 'withdraw_dr'::"text", 'page_dr'::"text", 'retire_dr'::"text"])))
);


ALTER TABLE "public"."deploy_events" OWNER TO "postgres";

COMMENT ON COLUMN "public"."deploy_events"."field" IS 'NIRCam field scope (audit B5, Phase 3). Mirrors deployments.field; NULL for NIRSpec (observation) events. Authoritative — get_admin_deploy_events reads this, not metadata.';


COMMENT ON TABLE "public"."deploy_events" IS 'Append-only audit log for the intermediate-product lifecycle (epic #210, B2/B3). One row per action (upload/publish/revoke/recover/supersede/delete), written only by the lifecycle RPCs (SECURITY DEFINER). deployment_id is nullable (some events are not tied to a deployment). Admin-readable; never client-inserted.';


-- deploy_scope_state: optimistic concurrency for multi-reducer safety (epic #210,
-- B4). One row per deploy scope ((observation|field), key). A deploy reads the
-- scope version when it starts and compare-and-sets it at finalize via
-- claim_deploy_scope; a mismatch means another reducer deployed the same scope
-- concurrently, so the clobber is DETECTED (and surfaced) rather than silent.
--
-- Deploy lease:
-- the CAS only detects an overlap after the fact. The in_progress_* columns
-- make a running deploy VISIBLE while it runs: begin_deploy_scope takes the
-- lease at the start of a deploy (and refuses while another deploy holds a
-- lease with a heartbeat younger than 30 minutes, unless told to steal it),
-- heartbeat_deploy_scope refreshes heartbeat_at from the upload loop,
-- claim_deploy_scope clears the lease at finalize and release_deploy_scope
-- clears it on a clean abort. A lease whose heartbeat is older than 30 minutes
-- is stale (a crashed deploy) and may be taken over without stealing.
-- dr_readiness() lists live leases; the freeze reads them too.
CREATE TABLE IF NOT EXISTS "public"."deploy_scope_state" (
    "scope_type" "text" NOT NULL,
    "scope_key" "text" NOT NULL,
    "version" integer NOT NULL DEFAULT 0,
    "last_actor" "uuid",
    "last_deploy_at" timestamp with time zone,
    "updated_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    "in_progress_since" timestamp with time zone,
    "in_progress_by" "uuid",
    "in_progress_host" "text",
    "heartbeat_at" timestamp with time zone,
    CONSTRAINT "deploy_scope_state_scope_type_check" CHECK (("scope_type" = ANY (ARRAY['observation'::"text", 'field'::"text"])))
);


ALTER TABLE "public"."deploy_scope_state" OWNER TO "postgres";


COMMENT ON TABLE "public"."deploy_scope_state" IS 'Optimistic-concurrency version per deploy scope (epic #210, B4) plus the visible deploy lease (data releases P1). claim_deploy_scope does the compare-and-set so concurrent same-scope deploys are detected, not silently clobbered; begin/heartbeat/release_deploy_scope hold a lease while a deploy runs. Admin/internal.';

COMMENT ON COLUMN "public"."deploy_scope_state"."in_progress_since" IS 'Deploy lease: when the running deploy of this scope took the lease (begin_deploy_scope). NULL = no deploy in progress. Cleared by claim_deploy_scope (finalize) and release_deploy_scope (clean abort).';

COMMENT ON COLUMN "public"."deploy_scope_state"."in_progress_by" IS 'Deploy lease: auth user id of the deployer holding the lease (NULL under service-role deploys).';

COMMENT ON COLUMN "public"."deploy_scope_state"."in_progress_host" IS 'Deploy lease: hostname of the machine running the deploy, so two deploys by the same admin on different machines are told apart.';

COMMENT ON COLUMN "public"."deploy_scope_state"."heartbeat_at" IS 'Deploy lease: last heartbeat from the running deploy (heartbeat_deploy_scope, every registration batch). A lease whose heartbeat is older than 30 minutes is stale and may be taken over without --steal-lease.';


-- sync_snapshots: the nightly public-scope catalog snapshot a first-time
-- `campfire sync` downloads instead of paging the five /sync/* streams (the
-- 2026-09-24 sync outage). One row per build by the /api/cron/sync-snapshot
-- route; the files live in the private data bucket under
-- sync-snapshots/<id>/, served only through /api/v1/sync/snapshot. Service-role
-- only: RLS on with no policies, and no anon/authenticated grants.
CREATE TABLE IF NOT EXISTS "public"."sync_snapshots" (
    "id" bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- Catch-up watermark, taken before the first page: the start of the
    -- oldest transaction then open, minus a margin (sync_snapshot_begin), so
    -- a row changed while the build was walking -- or committed by a
    -- transaction already in flight when it began -- is re-fetched.
    "started_at" timestamp with time zone NOT NULL,
    "completed_at" timestamp with time zone,
    -- Wall-clock build start. started_at is a backdated watermark and must
    -- not be used to judge whether a build is still running.
    "created_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    "format_version" integer NOT NULL,
    -- The program scope the snapshot was built for (the public programs at
    -- build time). A caller's extras walk is their accessible programs minus
    -- this set.
    "public_programs" "text"[] NOT NULL,
    -- [{stream, key, sha256, size, rows}], one entry per sync stream.
    "files" "jsonb" DEFAULT '[]'::"jsonb" NOT NULL,
    "status" "text" DEFAULT 'building'::"text" NOT NULL,
    "error" "text",
    CONSTRAINT "sync_snapshots_status_check" CHECK (("status" = ANY (ARRAY['building'::"text", 'ready'::"text", 'failed'::"text"])))
);


ALTER TABLE "public"."sync_snapshots" OWNER TO "postgres";


-- sync_deletions: journal of hard deletes from the five synced tables, so a
-- client that bootstrapped from a sync snapshot can drop rows deleted after
-- the snapshot was built (a hard delete leaves nothing for the catch-up walk
-- to return, and a photometry supersede or `deploy remove` deletes outright).
-- Filled by the journal_sync_deletions statement triggers, read through
-- get_sync_deletions, trimmed by the snapshot builder to the oldest snapshot
-- it keeps. Only integer ids: nothing about a deleted row is disclosed.
-- Service-role only, like sync_snapshots.
CREATE TABLE IF NOT EXISTS "public"."sync_deletions" (
    "id" bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    "stream" "text" NOT NULL,
    -- objects.object_id / spectra.spectrum_id / storage_objects.id / catalog_matches.match_id /
    -- line_fits.spectrum_id -- the keys the client mirror uses.
    "row_id" bigint NOT NULL,
    -- The deleting transaction's now(): later than any snapshot watermark
    -- taken while it was open (see sync_snapshot_begin).
    "deleted_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    CONSTRAINT "sync_deletions_stream_check" CHECK (("stream" = ANY (ARRAY['objects'::"text", 'spectra'::"text", 'storage'::"text", 'photometry'::"text", 'line_fits'::"text"])))
);


ALTER TABLE "public"."sync_deletions" OWNER TO "postgres";

-- archive_collections (P4e): the archive keys a collection deleted and when.
-- A tombstone, kept 7 days (dr_archive_collect_finish writes and prunes it):
-- a byte pass that found an object under a key while a collection was
-- deleting it, and registers after the collection finished, must not record
-- bytes that are gone. dr_bytes_pending exposes the tombstone of a member's
-- copy target so the pass copies again instead of healing on a stale object,
-- and dr_bytes_mark refuses a heal whose object predates the tombstone.
-- Service-role only, like sync_deletions.
CREATE TABLE IF NOT EXISTS "public"."archive_collections" (
    "storage_key" "text" NOT NULL,
    "collected_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    CONSTRAINT "archive_collections_pkey" PRIMARY KEY ("storage_key")
);

ALTER TABLE "public"."archive_collections" OWNER TO "postgres";

-- =============================================================================
-- Data releases
-- =============================================================================
-- A DR is an immutable freeze of the published catalog: frozen tables (here),
-- per-partition exports (dr_exports, P4b) and archive bytes (dr_manifest.
-- byte_state, P4c). The frozen tables carry NO foreign keys to live rows (live
-- rebuilds hard-delete objects, and line fits cascade) and denormalize
-- program_slug / programs / field for row-local RLS. Written by dr_freeze_job
-- in one statement (one snapshot), read under the policies in policies.sql:
-- a published DR is visible to every account within the programs they hold (a
-- share link reads it as signed out); admins see every state.

-- dr_releases: one row per tag; the state machine the CLI drives.
--   draft → freezing → frozen|failed → (exporting → exported → copying →
--   ready) → published → withdrawn. Re-freezing is allowed while unpublished.
--   purging (P4e): `campfire dr purge` has claimed the tag's archive objects
--   and the only way out is the purge itself (publish, archive, export and
--   re-freeze refuse the state).
--   retired (field releases only): published → retired by dr_retire. The
--   release stays visible with its notes, file list, previews and manifests;
--   its mosaics and exposure maps (dr_retired_product_types) stop holding
--   their archive objects, which are then collected. Terminal.
CREATE TABLE IF NOT EXISTS "public"."dr_releases" (
    "tag" "text" NOT NULL,
    "state" "text" DEFAULT 'draft'::"text" NOT NULL,
    -- ["nirspec"] or ["nircam/<field>", "miri/<field>", ...]
    "components" "jsonb" DEFAULT '[]'::"jsonb" NOT NULL,
    "dr_format_version" integer DEFAULT 1 NOT NULL,
    "created_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    "created_by" "uuid",
    "freeze_started_at" timestamp with time zone,
    -- Who enqueued the current freeze (frozen_by once it lands; the pg_cron job has no auth uid).
    "freeze_requested_by" "uuid",
    "frozen_at" timestamp with time zone,
    "frozen_by" "uuid",
    "freeze_duration_ms" integer,
    -- xmin of the freeze statement's snapshot (pg_current_snapshot()).
    "snapshot_xmin" bigint,
    -- {spectra, objects, line_fits, manifest, manifest_by_type, ...} written by the freeze.
    "counts" "jsonb" DEFAULT '{}'::"jsonb" NOT NULL,
    "error" "text",
    "published_at" timestamp with time zone,
    "published_by" "uuid",
    "withdrawn_at" timestamp with time zone,
    "withdrawn_by" "uuid",
    "doi" "text",
    "notes" "text",
    "known_issues" "text",
    -- The one `campfire dr archive` run allowed per release (P4c): its claim and
    -- the last time it was refreshed (dr_archive_claim / dr_bytes_mark); a claim
    -- not refreshed for 10 minutes is dead and may be taken over.
    "archive_claim" "uuid",
    "archive_claimed_at" timestamp with time zone,
    -- The release page document (P6b-3, D-P6-3): markdown shown on
    -- /releases/<tag>, set by dr_page_set before publication; its figures are
    -- dr_manifest rows of component 'page' under dr/<tag>/page/.
    "page_md" "text",
    "updated_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    -- One scope per release (set by dr_enqueue_freeze from the components):
    -- 'nirspec' is the spectroscopic catalog (never its photometry),
    -- 'imaging' is exactly one field (named in "field") with every imaging
    -- instrument that had published mosaics of it at the freeze. NULL only on
    -- rows that predate the rule.
    "scope" "text",
    "field" "text",
    -- The version the reducer gave ("v1.3"), for display: the tag is the key
    -- ("cosmos-v1.3") and is never parsed back into its parts.
    "version_label" "text",
    "retired_at" timestamp with time zone,
    "retired_by" "uuid",
    -- Who the release is cited as: an ordered JSON array of {"name": ...}.
    -- Seeded at the freeze from the people whose deployments its files came
    -- from, most files first, and edited by an admin (dr_set_authors) at any
    -- time. NULL on a release that predates it (cited without names).
    "authors" "jsonb",
    -- When the written page or a frozen doc was last edited AFTER publication
    -- (they stay editable; the data does not). NULL: not edited since.
    "page_updated_at" timestamp with time zone,
    -- The release bundle: one small archive (tables, written page, docs,
    -- citation, file list, download script) built by `campfire dr bundle` and
    -- recorded by dr_bundle_set as {storage_key, sha256, size_bytes, built_at}.
    -- The thing a reader keeps, and what is deposited for a DOI. Rebuilt when
    -- the page, the docs or the authors change. NULL: not built.
    "bundle" "jsonb",
    -- The DOI of every version of the release's collection (Zenodo's "concept
    -- DOI"): shown as "all versions"; `doi` is this version's, the one cited.
    "concept_doi" "text",
    -- True while `doi` is a rehearsal DOI (a sandbox deposit, prefix
    -- 10.5072): it does not resolve and is never shown or cited as a real one.
    "doi_rehearsal" boolean DEFAULT false NOT NULL,
    -- A withdrawal, as its public page states it (dr_withdraw; cleared when
    -- the release is published again): why, what is affected (optional),
    -- and the release that replaces it (optional; else the page names the
    -- next release of the collection). The row itself stays hidden from
    -- non-admins; dr_release_notice answers these and the release's name.
    "withdrawn_reason" "text",
    "withdrawn_affects" "text",
    "replaced_by" "text",
    CONSTRAINT "dr_releases_pkey" PRIMARY KEY ("tag"),
    CONSTRAINT "dr_releases_replaced_by_fkey" FOREIGN KEY ("replaced_by") REFERENCES "public"."dr_releases"("tag") ON DELETE SET NULL,
    CONSTRAINT "dr_releases_replaced_by_check" CHECK (("replaced_by" IS DISTINCT FROM "tag")),
    CONSTRAINT "dr_releases_scope_check" CHECK ((("scope" IS NULL) OR (("scope" = 'nirspec'::"text") AND ("field" IS NULL)) OR (("scope" = 'imaging'::"text") AND ("field" IS NOT NULL)))),
    CONSTRAINT "dr_releases_tag_check" CHECK (("tag" ~ '^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$'::"text")),
    CONSTRAINT "dr_releases_state_check" CHECK (("state" = ANY (ARRAY['draft'::"text", 'freezing'::"text", 'frozen'::"text", 'failed'::"text", 'exporting'::"text", 'exported'::"text", 'copying'::"text", 'ready'::"text", 'purging'::"text", 'published'::"text", 'withdrawn'::"text", 'retired'::"text"])))
);

ALTER TABLE "public"."dr_releases" OWNER TO "postgres";

COMMENT ON TABLE "public"."dr_releases" IS 'Data releases (P4a): one row per tag with the freeze/export/byte-pass state machine, provenance (who, when, snapshot xmin, counts) and the publication fields. A release has one scope: the NIRSpec catalog (scope nirspec) or one imaging field with all its instruments (scope imaging, field); version_label is the version shown to users. Readable by authenticated non-link accounts once published, by admins always; written only through the dr_* RPCs.';

-- ---------------------------------------------------------------------------
-- Frozen catalog tables.
-- Every table is `tag` + the live table's columns, same names and types
-- (generated columns become plain columns holding the generated value;
-- auth.users references become bare uuids; no foreign keys), then the
-- frozen-only extras. Column ORDER is irrelevant: dr_freeze_job copies by
-- name (`INSERT INTO dr_x (tag, c1, c2, ...) SELECT p_tag, x.c1, x.c2, ...`),
-- and supabase/tests/check_dr_parity.sql fails CI when a live column is added
-- without its copy or without its place in that INSERT. Values are copied
-- verbatim ("the catalog as it stood"). The spectroscopy tables are the
-- source of a release's exports, its index schema and its snapshot; readers
-- query those, not these.
-- ---------------------------------------------------------------------------

-- dr_spectra: spectra.* of the published members at the freeze.
CREATE TABLE IF NOT EXISTS "public"."dr_spectra" (
    "tag" "text" NOT NULL,
    "spectrum_id" integer NOT NULL,
    "grating" "text" NOT NULL,
    "fits_path" "text" NOT NULL,
    "signal_to_noise" double precision,
    "created_at" timestamp without time zone,
    "updated_at" timestamp with time zone NOT NULL,
    "target_name" "text" NOT NULL,
    "thumbnail_svg_fnu" "text",
    "thumbnail_svg_flambda" "text",
    "file_hash" "text",
    "science_hash" "text",
    "file_size" bigint,
    "exposure_time" double precision,
    "crds_context" "text",
    "cal_version" "text",
    "cfpipe_version" "text",
    "date_obs" "text",
    "reduced_at" timestamp with time zone,
    "redshift_auto" double precision,
    "chi2_min" double precision,
    "confidence" double precision,
    "dq_flags" integer NOT NULL,
    "deploy_status" "text" NOT NULL,
    "program_slug" "text" NOT NULL,
    "observation" "text" NOT NULL,
    -- generated on the live table; the value is copied (nullable, as live)
    "spectrum_name" "text",
    "search_text" "text",
    "is_public" boolean NOT NULL DEFAULT false,
    "filter" "text" NOT NULL,
    "mode" "text" NOT NULL DEFAULT 'msa',
    "do_not_use" boolean NOT NULL DEFAULT false,
    "do_not_use_note" "text",
    "do_not_use_by" "text",
    "do_not_use_at" timestamp with time zone,
    "do_not_use_hash" "text",
    "wave_min" double precision,
    "wave_max" double precision,
    "gap_min" double precision,
    "gap_max" double precision,
    "extraction" "text",
    "exposures" "jsonb",
    "has_stuck_shutter" boolean,
    "has_bkg_override" boolean,
    CONSTRAINT "dr_spectra_pkey" PRIMARY KEY ("tag", "spectrum_id"),
    CONSTRAINT "dr_spectra_tag_spectrum_id_key" UNIQUE ("tag", "spectrum_name")
);

ALTER TABLE "public"."dr_spectra" OWNER TO "postgres";
-- same read pattern as the live table: the two SVG thumbnails go out of line
ALTER TABLE "public"."dr_spectra" SET (toast_tuple_target = 1024);

COMMENT ON TABLE "public"."dr_spectra" IS 'Frozen copy of spectra (every live column, verbatim) for the published members of a data release at the freeze. spectrum_id is the live spectra.spectrum_id at the time. Joins to dr_targets on (tag, target_name), like the live tables.';

-- dr_targets: targets.* of the targets with at least one frozen spectrum.
CREATE TABLE IF NOT EXISTS "public"."dr_targets" (
    "tag" "text" NOT NULL,
    "target_id" integer NOT NULL,
    "target_name" "text" NOT NULL,
    "field" "text" NOT NULL,
    "ra" double precision NOT NULL,
    "dec" double precision NOT NULL,
    "created_at" timestamp without time zone,
    "updated_at" timestamp without time zone,
    "max_snr" double precision,
    "max_exposure_time" double precision,
    "program_slug" "text" NOT NULL,
    "observation" "text" NOT NULL,
    "object_id" integer,
    "has_published_spectrum" boolean NOT NULL,
    "is_public" boolean NOT NULL DEFAULT false,
    CONSTRAINT "dr_targets_pkey" PRIMARY KEY ("tag", "target_id"),
    CONSTRAINT "dr_targets_tag_target_id_key" UNIQUE ("tag", "target_name")
);

ALTER TABLE "public"."dr_targets" OWNER TO "postgres";

COMMENT ON TABLE "public"."dr_targets" IS 'Frozen copy of targets (every live column, verbatim) for the targets of a data release''s frozen spectra. object_id is the live objects.object_id at the time (NULL or an unfrozen inactive object is possible, as live).';

-- dr_objects: objects.* of the active objects with at least one frozen
-- spectrum, plus the frozen-only extras the exports need.
CREATE TABLE IF NOT EXISTS "public"."dr_objects" (
    "tag" "text" NOT NULL,
    "object_id" integer NOT NULL,
    "object_name" "text" NOT NULL,
    "field" "text" NOT NULL,
    "ra" double precision NOT NULL,
    "dec" double precision NOT NULL,
    "created_at" timestamp with time zone,
    "n_targets" integer NOT NULL,
    "n_spectra" integer NOT NULL,
    "programs" "text"[] NOT NULL,
    "gratings" "text"[] NOT NULL,
    "observations" "text"[] NOT NULL,
    "max_snr" double precision,
    "max_exposure_time" double precision,
    -- (the live photometry columns photo_z, photo_z_err_lo, photo_z_err_hi
    -- and has_photometry are not frozen: a release carries no photometry)
    "updated_at" timestamp with time zone,
    "redshift_auto" double precision,
    "redshift_inspected" numeric(10,6),
    "redshift_quality" integer NOT NULL,
    "inspected_used_auto" boolean NOT NULL,
    -- generated on the live table; the value is copied
    "redshift" numeric(10,6),
    "last_inspected_at" timestamp with time zone,
    "last_inspected_by_uuid" "uuid",
    "last_inspected_by" "text",
    "last_data_change_at" timestamp with time zone,
    "reviewed_spectrum_ids" integer[],
    "needs_review" boolean NOT NULL,
    "version" integer NOT NULL,
    "is_active" boolean NOT NULL,
    "has_published_spectrum" boolean NOT NULL,
    "search_text" "text",
    -- frozen-only: the programs of the published members (what the export
    -- partitions on; the live `programs` array can name a program whose only
    -- member of this object is a draft).
    "evidence_programs" "text"[] DEFAULT '{}'::"text"[] NOT NULL,
    -- the live column, verbatim (named z_source_spectrum_id, and derived at
    -- the freeze, before the live table stored it)
    "redshift_auto_spectrum_id" integer,
    "is_public" boolean NOT NULL DEFAULT false,
    CONSTRAINT "dr_objects_pkey" PRIMARY KEY ("tag", "object_id"),
    CONSTRAINT "dr_objects_tag_object_id_key" UNIQUE ("tag", "object_name")
);

ALTER TABLE "public"."dr_objects" OWNER TO "postgres";

COMMENT ON TABLE "public"."dr_objects" IS 'Frozen copy of objects (every live column but the photometry ones, verbatim) for the active objects of a data release with a published member at the freeze, plus evidence_programs. object_id is the live objects.object_id at the time, object_name the public name.';


-- dr_manifest: every storage object the DR references (finals + sidecars per
-- spectrum, published mosaics and field products per imaging field) with the
-- byte-pass state the P4c pass advances.
CREATE TABLE IF NOT EXISTS "public"."dr_manifest" (
    "tag" "text" NOT NULL,
    "storage_key" "text" NOT NULL,
    -- nirspec | <instrument>/<field> | page
    "component" "text" NOT NULL,
    "program_slug" "text",
    "field" "text",
    "product_type" "text" NOT NULL,
    "spectrum_name" "text",
    "backend" "text" NOT NULL,
    "bucket" "text" NOT NULL,
    "content_hash" "text" NOT NULL,
    "science_hash" "text",
    "size_bytes" bigint,
    -- storage_objects.id of the live row at the freeze (informational).
    "registry_id" bigint,
    "archive_key" "text",
    "byte_state" "text" DEFAULT 'pending'::"text" NOT NULL,
    -- Whole-file hash of the archived (stamped) bytes.
    "stamped_hash" "text",
    "byte_error" "text",
    "delivered_hash" "text",
    "delivered_size_bytes" bigint,
    "updated_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    CONSTRAINT "dr_manifest_pkey" PRIMARY KEY ("tag", "storage_key"),
    CONSTRAINT "dr_manifest_byte_state_check" CHECK (("byte_state" = ANY (ARRAY['pending'::"text", 'copied'::"text", 'stamped'::"text", 'failed'::"text", 'retired'::"text"])))
);

ALTER TABLE "public"."dr_manifest" OWNER TO "postgres";

COMMENT ON TABLE "public"."dr_manifest" IS 'Storage objects referenced by a data release (one row per live key at the freeze) and the archive copy the byte pass (P4c) makes for each: archive_key, byte_state pending → copied/stamped, stamped_hash; retired = a file a retired field release gave up (the row stays as the record, the file is unavailable). Program-scoped rows carry program_slug; field-level rows (mosaics) carry field.';

-- dr_line_fits: line_fits.* of the frozen spectra, plus the
-- staleness flags evaluated in the same snapshot.
CREATE TABLE IF NOT EXISTS "public"."dr_line_fits" (
    "tag" "text" NOT NULL,
    "spectrum_id" integer NOT NULL,
    "grating" "text" NOT NULL,
    "program_slug" "text" NOT NULL,
    "observation" "text" NOT NULL,
    "z_used" double precision NOT NULL,
    "z_source" "text" NOT NULL,
    "z_quality" integer NOT NULL,
    "fit_object_name" "text",
    "object_version" integer,
    "z_fit" double precision,
    "z_fit_err" double precision,
    "dv" double precision,
    "dv_err" double precision,
    "sigma_v" double precision,
    "sigma_v_err" double precision,
    "kin_source" "text",
    "n_lines" integer NOT NULL,
    "n_detected" integer NOT NULL,
    "n_broad" integer NOT NULL,
    "chi2" double precision,
    "dof" integer,
    "fit_version" "text" NOT NULL,
    "cfpipe_version" "text",
    "f_lsf" double precision,
    "spectrum_hash" "text",
    "spectrum_science_hash" "text",
    "fitted_at" timestamp with time zone,
    "created_at" timestamp with time zone NOT NULL,
    "updated_at" timestamp with time zone NOT NULL,
    -- frozen-only: the line_fits_status predicates in the snapshot
    "stale_redshift" boolean DEFAULT false NOT NULL,
    "stale_spectrum" boolean DEFAULT false NOT NULL,
    CONSTRAINT "dr_line_fits_pkey" PRIMARY KEY ("tag", "spectrum_id")
);

ALTER TABLE "public"."dr_line_fits" OWNER TO "postgres";

COMMENT ON TABLE "public"."dr_line_fits" IS 'Frozen copy of line_fits (every live column, verbatim) for the fits of a data release''s frozen spectra, with stale_redshift / stale_spectrum computed inside the freeze snapshot. spectrum_id = the live spectra.spectrum_id at the freeze.';

-- dr_lines: lines.* of the frozen fits (the line filter's table).
CREATE TABLE IF NOT EXISTS "public"."dr_lines" (
    "tag" "text" NOT NULL,
    "spectrum_id" integer NOT NULL,
    "line" "text" NOT NULL,
    "component" "text" NOT NULL,
    "wave_rest" double precision,
    "flux" double precision,
    "flux_err" double precision,
    "snr" double precision,
    "ew_rest" double precision,
    "ew_rest_err" double precision,
    "flags" integer NOT NULL,
    "blend_into" "text",
    "object_id" integer,
    "label" "text",
    "wave_obs" double precision,
    "cont" double precision,
    "cont_err" double precision,
    "dv" double precision,
    "dv_err" double precision,
    "sigma_v" double precision,
    "sigma_v_err" double precision,
    "sigma_lsf_kms" double precision,
    "complex" integer,
    "chi2" double precision,
    "dof" integer,
    "npix" integer,
    "tied_to" "text",
    "members" "text"[],
    CONSTRAINT "dr_lines_pkey" PRIMARY KEY ("tag", "spectrum_id", "line")
);

ALTER TABLE "public"."dr_lines" OWNER TO "postgres";

COMMENT ON TABLE "public"."dr_lines" IS 'Frozen copy of lines (the unnested line fits the catalog filters on) for the fits of a data release.';

-- dr_mosaics: mosaics.* of the published mosaics of the release's imaging
-- components, `<instrument>/<field>` (the files themselves are dr_manifest
-- rows). It was `dr_nircam_images`; rows frozen before the instrument column
-- existed are NIRCam's, which is the column default.
CREATE TABLE IF NOT EXISTS "public"."dr_mosaics" (
    "tag" "text" NOT NULL,
    "mosaic_id" integer NOT NULL,
    "field" "text" NOT NULL,
    "tile" "text" NOT NULL,
    "filter" "text" NOT NULL,
    "pixel_scale" "text" NOT NULL,
    "extension" "text" NOT NULL,
    "epoch" "text" NOT NULL,
    "file_path" "text" NOT NULL,
    "created_at" timestamp without time zone,
    "file_size" bigint,
    "deploy_status" "text" NOT NULL,
    "deployment_id" integer,
    "instrument" "text" NOT NULL DEFAULT 'nircam'::"text",
    CONSTRAINT "dr_mosaics_pkey" PRIMARY KEY ("tag", "mosaic_id")
);

ALTER TABLE "public"."dr_mosaics" OWNER TO "postgres";

COMMENT ON TABLE "public"."dr_mosaics" IS 'Frozen copy of mosaics (every live column, verbatim) for the published mosaics of a data release''s imaging components (<instrument>/<field>) at the freeze.';

-- dr_fields: fields.* of the release's NIRCam components and of the fields its
-- frozen targets belong to (what the field pages read).
CREATE TABLE IF NOT EXISTS "public"."dr_fields" (
    "tag" "text" NOT NULL,
    "field" "text" NOT NULL,
    "display_name" "text",
    "filters" "text"[] NOT NULL,
    "tiles" "text"[] NOT NULL,
    "fiducial_tiles" "text"[] NOT NULL,
    "epochs" "text"[] NOT NULL,
    "programs" "text"[] NOT NULL,
    "jwst_program_ids" integer[] NOT NULL,
    "hst_program_ids" integer[] NOT NULL DEFAULT '{}',
    "roman_program_ids" integer[] NOT NULL DEFAULT '{}',
    "file_globs" "text"[] NOT NULL,
    "center_ra" double precision,
    "center_dec" double precision,
    "config" "jsonb",
    "coverage_area_arcmin2" double precision,
    "coverage_area_deg2" double precision,
    "expmap_pixel_scale_arcsec" double precision,
    "latest_deployment_id" integer,
    "created_at" timestamp with time zone,
    "config_hash" "text",
    "config_updated_at" timestamp with time zone,
    "retired_at" timestamp with time zone,
    -- fields.instrument_coverage at the freeze; '{}' on rows frozen before the
    -- column existed (they had NIRCam alone, whose coverage is the typed columns).
    "instrument_coverage" "jsonb" NOT NULL DEFAULT '{}'::"jsonb",
    -- fields.footprints and fields.regions at the freeze (what the coverage
    -- panel of the field's page draws); '{}' and '[]' on rows frozen before.
    "footprints" "jsonb" NOT NULL DEFAULT '{}'::"jsonb",
    "regions" "jsonb" NOT NULL DEFAULT '[]'::"jsonb",
    CONSTRAINT "dr_fields_pkey" PRIMARY KEY ("tag", "field")
);

ALTER TABLE "public"."dr_fields" OWNER TO "postgres";

COMMENT ON TABLE "public"."dr_fields" IS 'Frozen copy of fields (every live column, verbatim) for a data release''s NIRCam field components and the fields of its frozen targets.';

-- dr_filter_options: the mv_filter_options row computed over the frozen rows.
CREATE TABLE IF NOT EXISTS "public"."dr_filter_options" (
    "tag" "text" NOT NULL,
    -- the matview's columns, nullable as there
    "id" integer,
    "fields" "text"[],
    "observations" "text"[],
    "gratings" "text"[],
    -- (photometry_bands is not frozen: a release carries no photometry)
    CONSTRAINT "dr_filter_options_pkey" PRIMARY KEY ("tag")
);

ALTER TABLE "public"."dr_filter_options" OWNER TO "postgres";

-- dr_programs, dr_observations, dr_shutters: the program and observation
-- records and the slit apertures a spectroscopy release was frozen with. A
-- release's `programs`, `observations`, `pointings` and `shutters` tables and
-- its snapshot are built from these, so an edit or a re-deploy after the
-- freeze changes neither.
CREATE TABLE IF NOT EXISTS "public"."dr_programs" (
    "tag" "text" NOT NULL,
    "program_slug" "text" NOT NULL,
    "program_name" "text" NOT NULL,
    "pi_name" "text",
    "description" "text",
    "cycle" integer,
    "is_public" boolean,
    "created_at" timestamp with time zone,
    "config" "jsonb",
    "config_hash" "text",
    "config_updated_at" timestamp with time zone,
    "retired_at" timestamp with time zone,
    CONSTRAINT "dr_programs_pkey" PRIMARY KEY ("tag", "program_slug")
);

ALTER TABLE "public"."dr_programs" OWNER TO "postgres";

COMMENT ON TABLE "public"."dr_programs" IS 'Frozen copy of programs (every live column, verbatim) for the programs of a data release''s frozen spectra.';

CREATE TABLE IF NOT EXISTS "public"."dr_observations" (
    "tag" "text" NOT NULL,
    "observation" "text" NOT NULL,
    "program_slug" "text" NOT NULL,
    "jwst_program_id" integer NOT NULL,
    "field" "text" NOT NULL,
    "created_at" timestamp with time zone,
    "latest_deployment_id" integer,
    "file_globs" "text"[] NOT NULL,
    "gratings" "text"[] NOT NULL,
    "data_subdir" "text",
    "pointings" "jsonb",
    "config" "jsonb",
    "config_hash" "text",
    "config_updated_at" timestamp with time zone,
    "retired_at" timestamp with time zone,
    CONSTRAINT "dr_observations_pkey" PRIMARY KEY ("tag", "observation")
);

ALTER TABLE "public"."dr_observations" OWNER TO "postgres";

COMMENT ON TABLE "public"."dr_observations" IS 'Frozen copy of observations (every live column, verbatim, pointings included) for the observations a data release''s frozen spectra name.';

CREATE TABLE IF NOT EXISTS "public"."dr_shutters" (
    "tag" "text" NOT NULL,
    "shutter_id" integer NOT NULL,
    "field" "text" NOT NULL,
    "observation" "text" NOT NULL,
    "target_name" "text" NOT NULL,
    "source_id" integer NOT NULL,
    "ra" double precision NOT NULL,
    "dec" double precision NOT NULL,
    "position_angle" double precision NOT NULL,
    "shutter_idx" smallint NOT NULL,
    "dither_id" smallint NOT NULL,
    "shutter_state" "text" NOT NULL,
    "aperture_name" "text" NOT NULL,
    "aperture_width_arcsec" double precision NOT NULL,
    "aperture_height_arcsec" double precision NOT NULL,
    "created_at" timestamp with time zone,
    "has_published_spectrum" boolean NOT NULL,
    "shape" "text" NOT NULL DEFAULT 'rect',
    CONSTRAINT "dr_shutters_pkey" PRIMARY KEY ("tag", "shutter_id")
);

ALTER TABLE "public"."dr_shutters" OWNER TO "postgres";

COMMENT ON TABLE "public"."dr_shutters" IS 'Frozen copy of shutters (every live column, verbatim) for the targets of a data release''s frozen spectra. target_name is the target''s name (targets.target_name), as on the live table.';

-- dr_index_schemas: the index schemas built for releases (functions.sql,
-- "The database index of a release"). One row per release and kind: the
-- schema's name, the data model of its tables, and what it was loaded from
-- (per table: key, declared rows, sha256 of the file). Operational state,
-- admin-only; readers find schemas through the public.releases view.
CREATE TABLE IF NOT EXISTS "public"."dr_index_schemas" (
    "tag" "text" NOT NULL,
    "kind" "text" DEFAULT 'release'::"text" NOT NULL,
    "schema_name" "text" NOT NULL,
    "data_model" "text" NOT NULL,
    "state" "text" DEFAULT 'loading'::"text" NOT NULL,
    "tables" "jsonb" DEFAULT '[]'::"jsonb" NOT NULL,
    "source" "jsonb" DEFAULT '{}'::"jsonb" NOT NULL,
    "started_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    "sealed_at" timestamp with time zone,
    -- a snapshot: the programs public and proprietary at its freeze, recorded by its seal
    "public_programs" "text"[],
    "proprietary_programs" "text"[],
    CONSTRAINT "dr_index_schemas_pkey" PRIMARY KEY ("tag", "kind"),
    CONSTRAINT "dr_index_schemas_schema_name_key" UNIQUE ("schema_name"),
    CONSTRAINT "dr_index_schemas_kind_check" CHECK (("kind" = ANY (ARRAY['release'::"text", 'snapshot'::"text"]))),
    CONSTRAINT "dr_index_schemas_state_check" CHECK (("state" = ANY (ARRAY['loading'::"text", 'sealed'::"text"]))),
    CONSTRAINT "dr_index_schemas_tag_fkey" FOREIGN KEY ("tag") REFERENCES "public"."dr_releases"("tag")
);

ALTER TABLE "public"."dr_index_schemas" OWNER TO "postgres";

COMMENT ON TABLE "public"."dr_index_schemas" IS 'Index schemas of data releases: one row per release and kind with the schema name (rel_<tag>), the data model, the load state (loading, sealed) and what it was loaded from. Written only by the dr_index_* functions; admin-only. Readers use the public.releases view.';

-- dr_docs: the documentation a release was published with. The site's docs
-- (/docs) describe the current reduction and change with it; a release keeps
-- its own copy of the pages that describe it (reduction method, file
-- contents), shown under /releases/<tag>/docs/<slug>. Text only, small, and
-- editable at any time like the release's written page.
CREATE TABLE IF NOT EXISTS "public"."dr_docs" (
    "tag" "text" NOT NULL,
    "slug" "text" NOT NULL,
    "title" "text" NOT NULL,
    "markdown" "text" NOT NULL,
    "position" integer DEFAULT 0 NOT NULL,
    "updated_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    CONSTRAINT "dr_docs_pkey" PRIMARY KEY ("tag", "slug"),
    CONSTRAINT "dr_docs_slug_check" CHECK (("slug" ~ '^[a-z0-9][a-z0-9-]{0,63}$'::"text")),
    CONSTRAINT "dr_docs_tag_fkey" FOREIGN KEY ("tag") REFERENCES "public"."dr_releases"("tag") ON DELETE CASCADE
);

ALTER TABLE "public"."dr_docs" OWNER TO "postgres";

COMMENT ON TABLE "public"."dr_docs" IS 'The documentation pages a data release keeps as its own copy (slug, title, markdown), shown under /releases/<tag>/docs/<slug>. Written by dr_docs_set; editable at any time. Readable wherever the release is.';

-- dr_errata: dated corrections and known issues of a release, shown on its
-- page. Outside the frozen data: not in the bundle, and adding one changes
-- nothing the release holds. Written only by dr_erratum_add / _remove.
CREATE TABLE IF NOT EXISTS "public"."dr_errata" (
    "id" bigint GENERATED ALWAYS AS IDENTITY NOT NULL,
    "tag" "text" NOT NULL,
    "dated" "date" DEFAULT (("now"() AT TIME ZONE 'UTC'::"text"))::"date" NOT NULL,
    "body" "text" NOT NULL,
    "created_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    CONSTRAINT "dr_errata_pkey" PRIMARY KEY ("id"),
    CONSTRAINT "dr_errata_body_check" CHECK ((length(btrim("body")) > 0)),
    CONSTRAINT "dr_errata_tag_fkey" FOREIGN KEY ("tag") REFERENCES "public"."dr_releases"("tag") ON DELETE CASCADE
);

ALTER TABLE "public"."dr_errata" OWNER TO "postgres";

COMMENT ON TABLE "public"."dr_errata" IS 'Dated errata of a data release (date, text), shown on its page newest first. Not part of the frozen data or the bundle. Written by dr_erratum_add / dr_erratum_remove (admin); readable wherever the release''s docs are (a withdrawn release''s by admins only).';

COMMENT ON TABLE "public"."dr_filter_options" IS 'The mv_filter_options row (fields, observations, gratings; not the photometry bands) computed over a data release''s frozen rows at the freeze.';


-- dr_exports: the resumable export ledger (P4b): one row per (stream,
-- partition) file under dr/<tag>/exports/ on the data bucket.
CREATE TABLE IF NOT EXISTS "public"."dr_exports" (
    "tag" "text" NOT NULL,
    "stream" "text" NOT NULL,
    -- program slug, or field for NIRCam / photometry streams
    "partition" "text" NOT NULL,
    "storage_key" "text",
    "sha256" "text",
    "size_bytes" bigint,
    "rows" integer,
    "state" "text" DEFAULT 'pending'::"text" NOT NULL,
    "built_at" timestamp with time zone,
    "error" "text",
    -- the builder run holding a `building` row (P4b): its claim token and when
    -- it claimed; ready / failed marks must present the token, and a claim
    -- older than the builder's ceiling (10 minutes) may be taken over
    "claim_token" "uuid",
    "claimed_at" timestamp with time zone,
    CONSTRAINT "dr_exports_pkey" PRIMARY KEY ("tag", "stream", "partition"),
    CONSTRAINT "dr_exports_state_check" CHECK (("state" = ANY (ARRAY['pending'::"text", 'building'::"text", 'ready'::"text", 'failed'::"text"])))
);

ALTER TABLE "public"."dr_exports" OWNER TO "postgres";

COMMENT ON TABLE "public"."dr_exports" IS 'Export ledger of a data release (P4b): one JSONL.gz per (stream, scope: program or component) under dr/<tag>/exports/, with sha256, size and row count once built. Admin-only; built by `campfire dr export`, read through /api/v1/dr/<tag>/files.';

-- dr_release_totals: what a freeze held over every program, proprietary ones
-- included (the counts the freeze computes). Admin-only: dr_releases is read
-- by everyone once a release is published, so its `counts` carry the public
-- numbers only (dr_release_counts_public).
CREATE TABLE IF NOT EXISTS "public"."dr_release_totals" (
    "tag" "text" NOT NULL,
    "counts" "jsonb" DEFAULT '{}'::"jsonb" NOT NULL,
    "updated_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    -- the programs public at the freeze (dr_public_programs), recorded by it
    -- for the release-file rule (dr_readable_release_programs); NULL on a row
    -- written before it was recorded, which then computes it
    "public_programs" "text"[],
    CONSTRAINT "dr_release_totals_pkey" PRIMARY KEY ("tag")
);

ALTER TABLE "public"."dr_release_totals" OWNER TO "postgres";

COMMENT ON TABLE "public"."dr_release_totals" IS 'The counts of a data release''s freeze over every frozen program, proprietary ones included: rows per table, files per product type and per component. Written by dr_freeze_job, cleared by a re-freeze and a purge. Admin-only; the release row''s own counts describe the public data.';

-- dr_deposits: the publication of a data release as a sequence that can stop
-- and resume on any machine and never ends with a second DOI. One row per
-- release: the DOI record it is deposited as (provider zenodo), or the
-- deliberate choice to publish without one (provider none), the checks the
-- publish gate reads, and when each step finished. Written through the
-- dr_deposit_* RPCs; admin-only (the release row carries the DOIs).
CREATE TABLE IF NOT EXISTS "public"."dr_deposits" (
    "tag" "text" NOT NULL,
    "provider" "text" NOT NULL,
    -- a rehearsal on sandbox.zenodo.org: its DOIs (10.5072) do not resolve
    "sandbox" boolean DEFAULT false NOT NULL,
    -- the version series the record belongs to: spectroscopy, imaging/<field>
    "collection" "text" NOT NULL,
    "deposition_id" "text",
    "record_url" "text",
    "doi" "text",
    "concept_doi" "text",
    "concept_recid" "text",
    -- the bundle that carries the DOI and the date below: the one deposited,
    -- and the one served after publication (never rebuilt once deposited)
    "bundle_sha256" "text",
    -- sha256 of the bundle's file list (tables/files.ecsv): the checksum of
    -- every data file, held by the DOI record
    "files_sha256" "text",
    -- the publication date written into the bundle; dr_publish stamps it
    "planned_published_at" timestamp with time zone NOT NULL,
    -- {<check>: {"ok": bool, "detail": text}} recorded by dr_publish_checks_set
    "checks" "jsonb",
    "checks_passed" boolean,
    "checks_bundle_sha256" "text",
    "checked_at" timestamp with time zone,
    "reserved_at" timestamp with time zone,
    "built_at" timestamp with time zone,
    "deposited_at" timestamp with time zone,
    "record_published_at" timestamp with time zone,
    "activated_at" timestamp with time zone,
    "created_by" "uuid",
    "created_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    "updated_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    -- the record's metadata as approved at the review point, and as last sent
    -- by `campfire dr deposit update`: {description_md, title, creators,
    -- keywords}. The deposit sends exactly this, from any machine.
    "record_metadata" "jsonb",
    "reviewed_at" timestamp with time zone,
    "metadata_updated_at" timestamp with time zone,
    -- when the published record was last sent marked as withdrawn (title and
    -- notice; `campfire dr withdraw`); NULL while it is not marked
    "withdrawal_marked_at" timestamp with time zone,
    -- what the record was last sent saying of the withdrawal (date, reason,
    -- replacement): compared with the release, to tell a marking whose words
    -- are out of date from a current one; NULL while it is not marked
    "withdrawal_sent" "jsonb",
    CONSTRAINT "dr_deposits_pkey" PRIMARY KEY ("tag"),
    CONSTRAINT "dr_deposits_provider_check" CHECK (("provider" = ANY (ARRAY['zenodo'::"text", 'none'::"text"])))
);

ALTER TABLE "public"."dr_deposits" OWNER TO "postgres";

COMMENT ON TABLE "public"."dr_deposits" IS 'How a data release is published: its DOI record (provider zenodo; sandbox marks a rehearsal) or the recorded choice to publish without one (provider none), the bundle that was deposited, the results of the publish checks, the record''s metadata as approved at the review, and when each step (reserved, built, reviewed, deposited, record published, activated) finished, so the sequence resumes anywhere and never takes a second DOI. Written by the dr_deposit_* RPCs and dr_publish; admin-only.';

-- dr_deposit_series: the version series of each collection on the DOI
-- provider (Zenodo mints one "concept" DOI per series): spectroscopy,
-- imaging/<field>, and the umbrella record every release is part of. The
-- next version of a collection is made from the series' latest record.
CREATE TABLE IF NOT EXISTS "public"."dr_deposit_series" (
    "collection" "text" NOT NULL,
    "sandbox" boolean DEFAULT false NOT NULL,
    "provider" "text" DEFAULT 'zenodo'::"text" NOT NULL,
    "concept_doi" "text",
    "concept_recid" "text",
    "latest_record_id" "text",
    "latest_doi" "text",
    "latest_tag" "text",
    "updated_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    CONSTRAINT "dr_deposit_series_pkey" PRIMARY KEY ("collection", "sandbox"),
    CONSTRAINT "dr_deposit_series_collection_check" CHECK (("collection" ~ '^(umbrella|spectroscopy|imaging/[A-Za-z0-9][A-Za-z0-9._-]*)$'::"text"))
);

ALTER TABLE "public"."dr_deposit_series" OWNER TO "postgres";

COMMENT ON TABLE "public"."dr_deposit_series" IS 'The version series of each release collection on the DOI provider: spectroscopy, imaging/<field>, and umbrella (the record every release is part of), per real / sandbox site, with the series'' concept DOI and its latest record. Admin-only.';




COMMENT ON TABLE "public"."sync_snapshots" IS 'Nightly public-scope catalog snapshots for first-time campfire sync (files in the private data bucket under sync-snapshots/<id>/). Written by the /api/cron/sync-snapshot route, read by /api/v1/sync/snapshot; service-role only.';


CREATE TABLE IF NOT EXISTS "public"."password_reset_log" (
    "id" "uuid" DEFAULT "gen_random_uuid"() NOT NULL,
    "user_id" "uuid" NOT NULL,
    "reset_at" timestamp with time zone DEFAULT "now"(),
    "ip_address" "text",
    "user_agent" "text"
);


ALTER TABLE "public"."password_reset_log" OWNER TO "postgres";


COMMENT ON TABLE "public"."password_reset_log" IS 'Logs password reset attempts for security monitoring';



COMMENT ON COLUMN "public"."password_reset_log"."user_id" IS 'User who reset their password';



COMMENT ON COLUMN "public"."password_reset_log"."reset_at" IS 'When the password was reset';



COMMENT ON COLUMN "public"."password_reset_log"."ip_address" IS 'IP address from which the reset was performed';



COMMENT ON COLUMN "public"."password_reset_log"."user_agent" IS 'Browser user agent string';



CREATE TABLE IF NOT EXISTS "public"."pending_invites" (
    "id" integer NOT NULL,
    "email" "text" NOT NULL,
    "is_admin" boolean DEFAULT false,
    "can_comment" boolean DEFAULT true,
    "can_inspect" boolean DEFAULT false,
    "invited_by" "uuid",
    "created_at" timestamp with time zone DEFAULT "now"(),
    "accepted_at" timestamp with time zone,
    "full_name" "text",
    "program_slugs" "text"[],
    "is_internal" boolean NOT NULL DEFAULT true
);


ALTER TABLE "public"."pending_invites" OWNER TO "postgres";


CREATE SEQUENCE IF NOT EXISTS "public"."pending_invites_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE "public"."pending_invites_id_seq" OWNER TO "postgres";


ALTER SEQUENCE "public"."pending_invites_id_seq" OWNED BY "public"."pending_invites"."id";



-- Inspection-access requests. A signed-in user without can_inspect can ask an
-- admin to grant inspection privileges. Admins review these in the admin UI;
-- approving flips user_profiles.can_inspect. One open ('pending') row per user
-- is enforced by a partial unique index (see indexes.sql).
CREATE TABLE IF NOT EXISTS "public"."inspection_access_requests" (
    "id" integer NOT NULL,
    "user_id" "uuid" NOT NULL,
    "status" "text" DEFAULT 'pending'::"text" NOT NULL,
    "message" "text",
    "created_at" timestamp with time zone DEFAULT "now"(),
    "reviewed_at" timestamp with time zone,
    "reviewed_by" "uuid",
    CONSTRAINT "inspection_access_requests_status_check" CHECK (("status" = ANY (ARRAY['pending'::"text", 'approved'::"text", 'rejected'::"text"])))
);


ALTER TABLE "public"."inspection_access_requests" OWNER TO "postgres";


CREATE SEQUENCE IF NOT EXISTS "public"."inspection_access_requests_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE "public"."inspection_access_requests_id_seq" OWNER TO "postgres";


ALTER SEQUENCE "public"."inspection_access_requests_id_seq" OWNED BY "public"."inspection_access_requests"."id";



CREATE TABLE IF NOT EXISTS "public"."refresh_tokens" (
    "id" "uuid" DEFAULT "gen_random_uuid"() NOT NULL,
    "token_hash" "text" NOT NULL,
    "user_id" "uuid" NOT NULL,
    "device_name" "text",
    "expires_at" timestamp with time zone NOT NULL,
    "created_at" timestamp with time zone DEFAULT "now"(),
    "last_used_at" timestamp with time zone,
    "is_revoked" boolean DEFAULT false,
    "revoked_at" timestamp with time zone,
    "replaced_by" "uuid",
    "client_ip" "text",
    "user_agent" "text"
);


ALTER TABLE "public"."refresh_tokens" OWNER TO "postgres";


CREATE TABLE IF NOT EXISTS "public"."shutters" (
    "shutter_id" integer NOT NULL,
    "field" "text" NOT NULL,
    "observation" "text" NOT NULL,
    "target_name" "text" NOT NULL,
    "source_id" integer NOT NULL,
    "ra" double precision NOT NULL,
    "dec" double precision NOT NULL,
    "position_angle" double precision NOT NULL,
    "shutter_idx" smallint NOT NULL,
    "dither_id" smallint DEFAULT 0 NOT NULL,
    "shutter_state" "text" DEFAULT 'open'::"text" NOT NULL,
    "aperture_name" "text" DEFAULT 'MSA'::"text" NOT NULL,
    "aperture_width_arcsec" double precision DEFAULT 0.22 NOT NULL,
    "aperture_height_arcsec" double precision DEFAULT 0.46 NOT NULL,
    "created_at" timestamp with time zone DEFAULT "now"(),
    -- Perf T2-A (#504): the B1 (#217) publication gate, denormalized from the
    -- shutter's target (shutters.target_name is the target's name) so the
    -- read policy is row-local instead of probing objects once per shutter
    -- (a 5 000-row map page cost ~30 k buffers for non-admins). Owned by the
    -- sync_shutter_publication trigger on insert and cascaded from
    -- targets.has_published_spectrum by propagate_target_publication_to_shutters;
    -- a shutter with no targets row stays visible (default true), matching the
    -- orphan behaviour of the old NOT EXISTS form.
    "has_published_spectrum" boolean NOT NULL DEFAULT true,
    -- How the aperture is drawn: rect (a shutter, a fixed slit, an IFU cube's
    -- field) or ellipse (an IFU extraction aperture). For an ellipse,
    -- aperture_height_arcsec is the diameter along position_angle and
    -- aperture_width_arcsec the one across it.
    "shape" "text" NOT NULL DEFAULT 'rect' CONSTRAINT "shutters_shape_check" CHECK (("shape" = ANY (ARRAY['rect'::"text", 'ellipse'::"text"])))
);


ALTER TABLE "public"."shutters" OWNER TO "postgres";


CREATE SEQUENCE IF NOT EXISTS "public"."shutters_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE "public"."shutters_id_seq" OWNER TO "postgres";


ALTER SEQUENCE "public"."shutters_id_seq" OWNED BY "public"."shutters"."shutter_id";



CREATE SEQUENCE IF NOT EXISTS "public"."spectra_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE "public"."spectra_id_seq" OWNER TO "postgres";


ALTER SEQUENCE "public"."spectra_id_seq" OWNED BY "public"."spectra"."spectrum_id";



CREATE SEQUENCE IF NOT EXISTS "public"."targets_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE "public"."targets_id_seq" OWNER TO "postgres";


ALTER SEQUENCE "public"."targets_id_seq" OWNED BY "public"."targets"."target_id";



CREATE SEQUENCE IF NOT EXISTS "public"."objects_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE "public"."objects_id_seq" OWNER TO "postgres";


ALTER SEQUENCE "public"."objects_id_seq" OWNED BY "public"."objects"."object_id";



CREATE SEQUENCE IF NOT EXISTS "public"."object_lists_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE "public"."object_lists_id_seq" OWNER TO "postgres";


ALTER SEQUENCE "public"."object_lists_id_seq" OWNED BY "public"."object_lists"."id";



CREATE SEQUENCE IF NOT EXISTS "public"."object_list_members_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE "public"."object_list_members_id_seq" OWNER TO "postgres";


ALTER SEQUENCE "public"."object_list_members_id_seq" OWNED BY "public"."object_list_members"."id";


CREATE SEQUENCE IF NOT EXISTS "public"."catalog_matches_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE "public"."catalog_matches_id_seq" OWNER TO "postgres";

ALTER SEQUENCE "public"."catalog_matches_id_seq" OWNED BY "public"."catalog_matches"."match_id";



CREATE SEQUENCE IF NOT EXISTS "public"."list_audit_log_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE "public"."list_audit_log_id_seq" OWNER TO "postgres";


ALTER SEQUENCE "public"."list_audit_log_id_seq" OWNED BY "public"."list_audit_log"."id";



CREATE SEQUENCE IF NOT EXISTS "public"."object_list_shares_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE "public"."object_list_shares_id_seq" OWNER TO "postgres";


ALTER SEQUENCE "public"."object_list_shares_id_seq" OWNED BY "public"."object_list_shares"."id";



CREATE TABLE IF NOT EXISTS "public"."user_profiles" (
    "user_id" "uuid" NOT NULL,
    "username" "text" NOT NULL,
    "full_name" "text" NOT NULL,
    "created_at" timestamp without time zone DEFAULT "now"(),
    "is_group_account" boolean DEFAULT false,
    "can_comment" boolean DEFAULT true,
    "can_inspect" boolean DEFAULT false,
    "is_admin" boolean DEFAULT false,
    "preferences" "jsonb" DEFAULT '{}'::"jsonb",
    -- Share links: a link account is a synthetic
    -- principal backing one share_links row. It authenticates like any other
    -- user -- which is the whole point, since every reader then works unchanged
    -- -- so this flag is the discriminator every narrowing rule keys on. It is
    -- the input to public.is_link_account(); see the link_* helpers in
    -- functions.sql and the scope conjuncts throughout policies.sql.
    -- Never set on a human account.
    "is_link_account" boolean NOT NULL DEFAULT false,
    -- May read the live catalog while live_needs_internal(). Set by an admin,
    -- or by being granted a proprietary program (grant_makes_internal) or
    -- inspection rights (inspector_is_internal); it is not itself a grant on
    -- any proprietary program.
    "is_internal" boolean NOT NULL DEFAULT false,
    CONSTRAINT "user_profiles_username_check" CHECK (("username" ~ '^[a-z0-9][a-z0-9._-]{0,38}[a-z0-9]$'::"text")),
    -- A link account is read-only, structurally. Every write policy already
    -- gates on can_comment()/can_inspect()/is_admin(), so in principle the mint
    -- code setting them false is enough -- but `can_comment` DEFAULTS TO TRUE,
    -- so a mint path that simply forgets to pass it produces a share link whose
    -- holder can comment on the archive. Enforce it here instead of trusting
    -- every present and future caller to remember.
    CONSTRAINT "user_profiles_link_account_readonly" CHECK (
        NOT ("is_link_account" AND (COALESCE("can_comment", false)
                                    OR COALESCE("can_inspect", false)
                                    OR COALESCE("is_admin", false)))
    )
);


ALTER TABLE "public"."user_profiles" OWNER TO "postgres";


COMMENT ON COLUMN "public"."user_profiles"."preferences" IS 'User preferences including theme (light/dark/system) and spectrum viewer settings (flux unit, colorscale, SNR range, spectrum color)';



CREATE TABLE IF NOT EXISTS "public"."user_program_access" (
    "user_id" "uuid" NOT NULL,
    "granted_at" timestamp without time zone DEFAULT "now"(),
    "granted_by" "uuid",
    "program_slug" "text" NOT NULL
);


ALTER TABLE "public"."user_program_access" OWNER TO "postgres";


-- Share links: an admin-minted URL that exposes
-- exactly one NIRCam field or one NIRSpec observation to someone with no
-- CAMPFIRE account.
--
-- Scoped to a FIELD OR OBSERVATION, never to a deployment. A scope is deployed
-- many times and any one deployment may be narrower than the scope (a
-- source_ids_filter subset, a few filters, one grating re-reduction), so a link
-- shows the scope's CURRENT state rather than a snapshot taken at mint time.
-- Redeploying updates what the link shows with no admin action. The scope CHECK
-- deliberately mirrors deployments_scope_check.
--
-- Each row is backed by a synthetic `auth.users` principal (link_user_id, the
-- "link account") whose profile carries is_link_account. That is what makes the
-- whole feature cheap: the visitor authenticates like any other user, so every
-- existing reader works unchanged, and the entire security story is the
-- narrowing conjuncts in policies.sql.
--
-- Links never expire by default, and revocation is per link, so `revoked_at` is
-- the ONLY thing that ever takes a link out of circulation.
CREATE TABLE IF NOT EXISTS "public"."share_links" (
    -- 32 url-safe random chars (~190 bits). The URL path segment; also the PK.
    "token" "text" NOT NULL,
    "label" "text" NOT NULL,
    "observation" "text",
    "field" "text",
    "link_user_id" "uuid" NOT NULL,
    -- Password for link_user_id, used by /s/<token> to mint a cookie session.
    -- Plaintext by necessity (we must present it to GoTrue), which is why the
    -- column-level grant below withholds it from `authenticated` entirely --
    -- only service_role can read it, so it never reaches a browser even for an
    -- admin. Low-value by construction: it authenticates a principal that can
    -- read one scope and write nothing.
    "link_password" "text" NOT NULL,
    -- Opt-in: also expose draft (in-prep) rows inside the scope. This is what
    -- makes "reduce it for a colleague without publishing it" work -- see
    -- `campfire deploy --in-prep` and the draft gates in policies.sql. Spans
    -- deployments: it means every draft row currently in the scope, including a
    -- re-reduction staged after the link was minted.
    "include_drafts" boolean NOT NULL DEFAULT false,
    -- Per-link opt-out from FITS downloads. Default true (link holders can
    -- download); present so the opt-out exists without being in the way.
    "allow_download" boolean NOT NULL DEFAULT true,
    "created_by" "uuid" NOT NULL,
    "created_at" timestamp with time zone NOT NULL DEFAULT "now"(),
    -- NULL (the default) = never expires. Set for the occasional bounded share.
    "expires_at" timestamp with time zone,
    "revoked_at" timestamp with time zone,
    "last_seen_at" timestamp with time zone,
    "view_count" integer NOT NULL DEFAULT 0,
    CONSTRAINT "share_links_scope_check" CHECK (("num_nonnulls"("observation", "field") = 1))
);


ALTER TABLE "public"."share_links" OWNER TO "postgres";


COMMENT ON TABLE "public"."share_links" IS 'Admin-minted share links scoped to one NIRCam field or NIRSpec observation. Each row is backed by a synthetic link account (link_user_id). See docs/design-public-mirror.md.';


-- ---------------------------------------------------------------------------
-- Sequence defaults (SET DEFAULT for serial columns)
-- ---------------------------------------------------------------------------

ALTER TABLE ONLY "public"."comments" ALTER COLUMN "id" SET DEFAULT "nextval"('"public"."comments_id_seq"'::"regclass");



ALTER TABLE ONLY "public"."flag_audit_log" ALTER COLUMN "id" SET DEFAULT "nextval"('"public"."flag_audit_log_id_seq"'::"regclass");



ALTER TABLE ONLY "public"."map_layers" ALTER COLUMN "id" SET DEFAULT "nextval"('"public"."map_layers_id_seq"'::"regclass");



ALTER TABLE ONLY "public"."mosaics" ALTER COLUMN "mosaic_id" SET DEFAULT "nextval"('"public"."mosaics_id_seq"'::"regclass");



ALTER TABLE ONLY "public"."exposures" ALTER COLUMN "id" SET DEFAULT "nextval"('"public"."exposures_id_seq"'::"regclass");


ALTER TABLE ONLY "public"."nirspec_rate_exposures" ALTER COLUMN "id" SET DEFAULT "nextval"('"public"."nirspec_rate_exposures_id_seq"'::"regclass");



ALTER TABLE ONLY "public"."spectrum_exposures" ALTER COLUMN "id" SET DEFAULT "nextval"('"public"."spectrum_exposures_id_seq"'::"regclass");

ALTER TABLE ONLY "public"."nirspec_source_review" ALTER COLUMN "id" SET DEFAULT "nextval"('"public"."nirspec_source_review_id_seq"'::"regclass");



ALTER TABLE ONLY "public"."storage_objects" ALTER COLUMN "id" SET DEFAULT "nextval"('"public"."storage_objects_id_seq"'::"regclass");



ALTER TABLE ONLY "public"."pending_invites" ALTER COLUMN "id" SET DEFAULT "nextval"('"public"."pending_invites_id_seq"'::"regclass");



ALTER TABLE ONLY "public"."inspection_access_requests" ALTER COLUMN "id" SET DEFAULT "nextval"('"public"."inspection_access_requests_id_seq"'::"regclass");



ALTER TABLE ONLY "public"."shutters" ALTER COLUMN "shutter_id" SET DEFAULT "nextval"('"public"."shutters_id_seq"'::"regclass");



ALTER TABLE ONLY "public"."spectra" ALTER COLUMN "spectrum_id" SET DEFAULT "nextval"('"public"."spectra_id_seq"'::"regclass");



ALTER TABLE ONLY "public"."targets" ALTER COLUMN "target_id" SET DEFAULT "nextval"('"public"."targets_id_seq"'::"regclass");



ALTER TABLE ONLY "public"."objects" ALTER COLUMN "object_id" SET DEFAULT "nextval"('"public"."objects_id_seq"'::"regclass");



ALTER TABLE ONLY "public"."object_lists" ALTER COLUMN "id" SET DEFAULT "nextval"('"public"."object_lists_id_seq"'::"regclass");



ALTER TABLE ONLY "public"."object_list_members" ALTER COLUMN "id" SET DEFAULT "nextval"('"public"."object_list_members_id_seq"'::"regclass");

ALTER TABLE ONLY "public"."catalog_matches" ALTER COLUMN "match_id" SET DEFAULT "nextval"('"public"."catalog_matches_id_seq"'::"regclass");



ALTER TABLE ONLY "public"."list_audit_log" ALTER COLUMN "id" SET DEFAULT "nextval"('"public"."list_audit_log_id_seq"'::"regclass");



ALTER TABLE ONLY "public"."object_list_shares" ALTER COLUMN "id" SET DEFAULT "nextval"('"public"."object_list_shares_id_seq"'::"regclass");



-- ---------------------------------------------------------------------------
-- Primary keys, unique constraints
-- ---------------------------------------------------------------------------

ALTER TABLE ONLY "public"."access_codes"
    ADD CONSTRAINT "access_codes_code_key" UNIQUE ("code");



ALTER TABLE ONLY "public"."access_codes"
    ADD CONSTRAINT "access_codes_pkey" PRIMARY KEY ("id");



ALTER TABLE ONLY "public"."api_keys"
    ADD CONSTRAINT "api_keys_key_hash_key" UNIQUE ("key_hash");



ALTER TABLE ONLY "public"."api_keys"
    ADD CONSTRAINT "api_keys_pkey" PRIMARY KEY ("id");



ALTER TABLE ONLY "public"."code_redemptions"
    ADD CONSTRAINT "code_redemptions_code_id_user_id_key" UNIQUE ("code_id", "user_id");



ALTER TABLE ONLY "public"."code_redemptions"
    ADD CONSTRAINT "code_redemptions_pkey" PRIMARY KEY ("id");



ALTER TABLE ONLY "public"."comments"
    ADD CONSTRAINT "comments_pkey" PRIMARY KEY ("id");



ALTER TABLE ONLY "public"."device_codes"
    ADD CONSTRAINT "device_codes_device_code_key" UNIQUE ("device_code");



ALTER TABLE ONLY "public"."device_codes"
    ADD CONSTRAINT "device_codes_pkey" PRIMARY KEY ("id");



ALTER TABLE ONLY "public"."device_codes"
    ADD CONSTRAINT "device_codes_user_code_key" UNIQUE ("user_code");



ALTER TABLE ONLY "public"."download_log"
    ADD CONSTRAINT "download_log_pkey" PRIMARY KEY ("id");



ALTER TABLE ONLY "public"."flag_audit_log"
    ADD CONSTRAINT "flag_audit_log_pkey" PRIMARY KEY ("id");



ALTER TABLE ONLY "public"."flag_definitions"
    ADD CONSTRAINT "flag_definitions_pkey" PRIMARY KEY ("category", "value");



ALTER TABLE ONLY "public"."map_layers"
    ADD CONSTRAINT "map_layers_field_filter_key" UNIQUE ("field", "filter");



ALTER TABLE ONLY "public"."map_layers"
    ADD CONSTRAINT "map_layers_pkey" PRIMARY KEY ("id");



ALTER TABLE ONLY "public"."fitsgl_datasets"
    ADD CONSTRAINT "fitsgl_datasets_pkey" PRIMARY KEY ("prefix");



ALTER TABLE ONLY "public"."mosaics"
    ADD CONSTRAINT "mosaics_pkey" PRIMARY KEY ("mosaic_id");



-- Single version-free uniqueness (epic #261, N2 / D3). The former redundant
-- twin `nircam_images_field_tile_filter_pixel_scale_version_extensi_key` is
-- dropped alongside the `version` axis. `epoch` ('' = full field) is part of the
-- key so a subset mosaic gets its own row instead of colliding with the
-- full-field mosaic of the same (field, tile, filter, pixel_scale, extension).
ALTER TABLE ONLY "public"."mosaics"
    ADD CONSTRAINT "mosaics_unique" UNIQUE ("instrument", "field", "tile", "filter", "pixel_scale", "extension", "epoch");


ALTER TABLE ONLY "public"."exposures"
    ADD CONSTRAINT "exposures_pkey" PRIMARY KEY ("id");

ALTER TABLE ONLY "public"."exposures"
    ADD CONSTRAINT "exposures_unique" UNIQUE ("instrument", "field", "filter", "filename");

ALTER TABLE ONLY "public"."nirspec_rate_exposures"
    ADD CONSTRAINT "nirspec_rate_exposures_pkey" PRIMARY KEY ("id");

ALTER TABLE ONLY "public"."nirspec_rate_exposures"
    ADD CONSTRAINT "nirspec_rate_exposures_unique" UNIQUE ("observation", "exposure_root", "detector");

ALTER TABLE ONLY "public"."spectrum_exposures"
    ADD CONSTRAINT "spectrum_exposures_pkey" PRIMARY KEY ("id");

ALTER TABLE ONLY "public"."spectrum_exposures"
    ADD CONSTRAINT "spectrum_exposures_unique" UNIQUE ("observation", "exposure_root", "nod", "detector", "source_id");

ALTER TABLE ONLY "public"."nirspec_source_review"
    ADD CONSTRAINT "nirspec_source_review_pkey" PRIMARY KEY ("id");

ALTER TABLE ONLY "public"."nirspec_source_review"
    ADD CONSTRAINT "nirspec_source_review_unique" UNIQUE ("observation", "exposure_root", "source_id");

ALTER TABLE ONLY "public"."deploy_events"
    ADD CONSTRAINT "deploy_events_pkey" PRIMARY KEY ("id");

ALTER TABLE ONLY "public"."deploy_scope_state"
    ADD CONSTRAINT "deploy_scope_state_pkey" PRIMARY KEY ("scope_type", "scope_key");
-- (FK constraints for spectrum_exposures/deploy_events are added below, after
-- their referenced PKs (spectra_pkey, deployments_pkey) exist in the build order.)


ALTER TABLE ONLY "public"."storage_objects"
    ADD CONSTRAINT "storage_objects_pkey" PRIMARY KEY ("id");

-- A logical key can coexist across backends during the OSN cutover window, so
-- uniqueness is (backend, bucket, storage_key) — not storage_key alone.
ALTER TABLE ONLY "public"."storage_objects"
    ADD CONSTRAINT "storage_objects_backend_bucket_key_unique" UNIQUE ("backend", "bucket", "storage_key");



ALTER TABLE ONLY "public"."observations"
    ADD CONSTRAINT "observations_pkey" PRIMARY KEY ("observation");



ALTER TABLE ONLY "public"."pointings"
    ADD CONSTRAINT "pointings_pkey" PRIMARY KEY ("observation", "pointing_id");



ALTER TABLE ONLY "public"."password_reset_log"
    ADD CONSTRAINT "password_reset_log_pkey" PRIMARY KEY ("id");



ALTER TABLE ONLY "public"."pending_invites"
    ADD CONSTRAINT "pending_invites_email_key" UNIQUE ("email");



ALTER TABLE ONLY "public"."pending_invites"
    ADD CONSTRAINT "pending_invites_pkey" PRIMARY KEY ("id");



ALTER TABLE ONLY "public"."inspection_access_requests"
    ADD CONSTRAINT "inspection_access_requests_pkey" PRIMARY KEY ("id");



ALTER TABLE ONLY "public"."programs"
    ADD CONSTRAINT "programs_pkey1" PRIMARY KEY ("program_slug");



ALTER TABLE ONLY "public"."refresh_tokens"
    ADD CONSTRAINT "refresh_tokens_pkey" PRIMARY KEY ("id");



ALTER TABLE ONLY "public"."refresh_tokens"
    ADD CONSTRAINT "refresh_tokens_token_hash_key" UNIQUE ("token_hash");



ALTER TABLE ONLY "public"."shutters"
    ADD CONSTRAINT "shutters_pkey" PRIMARY KEY ("shutter_id");



ALTER TABLE ONLY "public"."deployments"
    ADD CONSTRAINT "deployments_pkey" PRIMARY KEY ("id");



ALTER TABLE ONLY "public"."spectra"
    ADD CONSTRAINT "spectra_pkey" PRIMARY KEY ("spectrum_id");

ALTER TABLE ONLY "public"."line_fits"
    ADD CONSTRAINT "line_fits_pkey" PRIMARY KEY ("spectrum_id");

-- Line fits follow their spectrum: a removed / re-keyed spectrum drops its fit.
ALTER TABLE ONLY "public"."line_fits"
    ADD CONSTRAINT "line_fits_spectrum_id_fkey" FOREIGN KEY ("spectrum_id") REFERENCES "public"."spectra"("spectrum_id") ON DELETE CASCADE;

ALTER TABLE ONLY "public"."lines"
    ADD CONSTRAINT "lines_pkey" PRIMARY KEY ("spectrum_id", "line");

-- Derived rows follow their fit row (which itself follows the spectrum).
ALTER TABLE ONLY "public"."lines"
    ADD CONSTRAINT "lines_spectrum_id_fkey" FOREIGN KEY ("spectrum_id") REFERENCES "public"."line_fits"("spectrum_id") ON DELETE CASCADE;

-- B2 (#218) cross-table FKs, placed after the referenced PKs (spectra_pkey above,
-- deployments_pkey earlier) so the declarative build order resolves them.
-- (spectrum_exposures no longer FKs to spectra — the review loop P4 revive re-keyed
-- it to observations.observation so intermediates-only deploys, which precede stage-3
-- combine, can populate it before any spectrum row exists.)
-- deploy_events -> deployments.id, SET NULL: audit rows outlive the deployment
-- they reference (don't cascade-delete history), matching storage_objects.deployment_id.
ALTER TABLE ONLY "public"."deploy_events"
    ADD CONSTRAINT "deploy_events_deployment_id_fkey" FOREIGN KEY ("deployment_id") REFERENCES "public"."deployments"("id") ON DELETE SET NULL;



ALTER TABLE ONLY "public"."targets"
    ADD CONSTRAINT "targets_pkey" PRIMARY KEY ("target_id");



ALTER TABLE ONLY "public"."targets"
    ADD CONSTRAINT "targets_target_id_key" UNIQUE ("target_name");



ALTER TABLE ONLY "public"."objects"
    ADD CONSTRAINT "objects_pkey" PRIMARY KEY ("object_id");



ALTER TABLE ONLY "public"."objects"
    ADD CONSTRAINT "objects_object_id_key" UNIQUE ("object_name");



ALTER TABLE ONLY "public"."object_program_aggregates"
    ADD CONSTRAINT "object_program_aggregates_pkey" PRIMARY KEY ("object_id", "include_unpublished", "program_slug", "observation");

ALTER TABLE ONLY "public"."object_program_aggregates"
    ADD CONSTRAINT "object_program_aggregates_object_id_fkey" FOREIGN KEY ("object_id") REFERENCES "public"."objects"("object_id") ON DELETE CASCADE;

ALTER TABLE ONLY "public"."object_aggregate_mismatches"
    ADD CONSTRAINT "object_aggregate_mismatches_pkey" PRIMARY KEY ("object_id", "include_unpublished");

ALTER TABLE ONLY "public"."object_aggregate_mismatches"
    ADD CONSTRAINT "object_aggregate_mismatches_object_id_fkey" FOREIGN KEY ("object_id") REFERENCES "public"."objects"("object_id") ON DELETE CASCADE;



ALTER TABLE ONLY "public"."object_lists"
    ADD CONSTRAINT "object_lists_pkey" PRIMARY KEY ("id");



ALTER TABLE ONLY "public"."object_lists"
    ADD CONSTRAINT "object_lists_slug_key" UNIQUE ("slug");



ALTER TABLE ONLY "public"."object_list_members"
    ADD CONSTRAINT "object_list_members_pkey" PRIMARY KEY ("id");



ALTER TABLE ONLY "public"."object_list_members"
    ADD CONSTRAINT "object_list_members_list_id_ra_dec_key" UNIQUE ("list_id", "ra", "dec");



ALTER TABLE ONLY "public"."object_list_shares"
    ADD CONSTRAINT "object_list_shares_pkey" PRIMARY KEY ("id");



ALTER TABLE ONLY "public"."object_list_shares"
    ADD CONSTRAINT "object_list_shares_list_id_user_id_key" UNIQUE ("list_id", "user_id");


ALTER TABLE ONLY "public"."catalog_matches"
    ADD CONSTRAINT "catalog_matches_pkey" PRIMARY KEY ("match_id");


ALTER TABLE ONLY "public"."catalog_matches"
    ADD CONSTRAINT "catalog_matches_field_catalog_name_catalog_id_key" UNIQUE ("field", "catalog_name", "catalog_id");


ALTER TABLE ONLY "public"."photometry"
    ADD CONSTRAINT "photometry_pkey" PRIMARY KEY ("match_id", "band");


ALTER TABLE ONLY "public"."photometry"
    ADD CONSTRAINT "photometry_match_id_fkey" FOREIGN KEY ("match_id") REFERENCES "public"."catalog_matches"("match_id") ON DELETE CASCADE;



ALTER TABLE ONLY "public"."list_audit_log"
    ADD CONSTRAINT "list_audit_log_pkey" PRIMARY KEY ("id");



ALTER TABLE ONLY "public"."user_profiles"
    ADD CONSTRAINT "user_profiles_pkey" PRIMARY KEY ("user_id");



ALTER TABLE ONLY "public"."user_profiles"
    ADD CONSTRAINT "user_profiles_username_key" UNIQUE ("username");



ALTER TABLE ONLY "public"."share_links"
    ADD CONSTRAINT "share_links_pkey" PRIMARY KEY ("token");



-- One link account backs exactly one share link. Revoking a link deletes the
-- account (so any live cookie session dies at its next token refresh), which
-- cascades the row away with it.
ALTER TABLE ONLY "public"."share_links"
    ADD CONSTRAINT "share_links_link_user_id_key" UNIQUE ("link_user_id");



ALTER TABLE ONLY "public"."user_program_access"
    ADD CONSTRAINT "user_program_access_pkey" PRIMARY KEY ("user_id", "program_slug");



-- ---------------------------------------------------------------------------
-- Foreign key constraints
-- ---------------------------------------------------------------------------

ALTER TABLE ONLY "public"."access_codes"
    ADD CONSTRAINT "access_codes_created_by_fkey" FOREIGN KEY ("created_by") REFERENCES "auth"."users"("id");



ALTER TABLE ONLY "public"."api_keys"
    ADD CONSTRAINT "api_keys_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "auth"."users"("id") ON DELETE CASCADE;



ALTER TABLE ONLY "public"."code_redemptions"
    ADD CONSTRAINT "code_redemptions_code_id_fkey" FOREIGN KEY ("code_id") REFERENCES "public"."access_codes"("id") ON DELETE CASCADE;



ALTER TABLE ONLY "public"."code_redemptions"
    ADD CONSTRAINT "code_redemptions_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "auth"."users"("id") ON DELETE CASCADE;



ALTER TABLE ONLY "public"."comments"
    ADD CONSTRAINT "comments_target_id_fkey" FOREIGN KEY ("target_id") REFERENCES "public"."targets"("target_id") ON DELETE CASCADE;


ALTER TABLE ONLY "public"."comments"
    ADD CONSTRAINT "comments_object_id_fkey" FOREIGN KEY ("object_id") REFERENCES "public"."objects"("object_id") ON DELETE SET NULL;


ALTER TABLE ONLY "public"."comments"
    ADD CONSTRAINT "comments_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "auth"."users"("id");


ALTER TABLE ONLY "public"."comments"
    ADD CONSTRAINT "comments_deleted_by_fkey" FOREIGN KEY ("deleted_by") REFERENCES "auth"."users"("id") ON DELETE SET NULL;



ALTER TABLE ONLY "public"."device_codes"
    ADD CONSTRAINT "device_codes_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "auth"."users"("id") ON DELETE CASCADE;



ALTER TABLE ONLY "public"."deployments"
    ADD CONSTRAINT "deployments_observation_fkey" FOREIGN KEY ("observation") REFERENCES "public"."observations"("observation");



ALTER TABLE ONLY "public"."deployments"
    ADD CONSTRAINT "deployments_deployed_by_fkey" FOREIGN KEY ("deployed_by") REFERENCES "public"."user_profiles"("user_id");


-- observation and deployment_id reference PK columns, so they are real FKs.
-- spectrum_name / field / exposure_ref are typed, indexed scope columns (not FKs):
-- spectra.spectrum_name is GENERATED from fits_path and not uniquely constrained,
-- so an FK would over-constrain and force tight insert ordering — an index gives
-- the joinability without those hazards.
ALTER TABLE ONLY "public"."storage_objects"
    ADD CONSTRAINT "storage_objects_observation_fkey" FOREIGN KEY ("observation") REFERENCES "public"."observations"("observation");

ALTER TABLE ONLY "public"."storage_objects"
    ADD CONSTRAINT "storage_objects_deployment_id_fkey" FOREIGN KEY ("deployment_id") REFERENCES "public"."deployments"("id") ON DELETE SET NULL;

ALTER TABLE ONLY "public"."mosaics"
    ADD CONSTRAINT "mosaics_deployment_id_fkey" FOREIGN KEY ("deployment_id") REFERENCES "public"."deployments"("id") ON DELETE SET NULL;



ALTER TABLE ONLY "public"."download_log"
    ADD CONSTRAINT "download_log_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "auth"."users"("id") ON DELETE CASCADE;



ALTER TABLE ONLY "public"."pointings"
    ADD CONSTRAINT "pointings_observation_fkey" FOREIGN KEY ("observation") REFERENCES "public"."observations"("observation") ON DELETE CASCADE;



ALTER TABLE ONLY "public"."shutters"
    ADD CONSTRAINT "fk_shutters_observation" FOREIGN KEY ("observation") REFERENCES "public"."observations"("observation");



ALTER TABLE ONLY "public"."targets"
    ADD CONSTRAINT "fk_targets_observation" FOREIGN KEY ("observation") REFERENCES "public"."observations"("observation");



ALTER TABLE ONLY "public"."targets"
    ADD CONSTRAINT "fk_targets_program" FOREIGN KEY ("program_slug") REFERENCES "public"."programs"("program_slug");



ALTER TABLE ONLY "public"."targets"
    ADD CONSTRAINT "fk_targets_object" FOREIGN KEY ("object_id") REFERENCES "public"."objects"("object_id");



ALTER TABLE ONLY "public"."user_program_access"
    ADD CONSTRAINT "fk_upa_program" FOREIGN KEY ("program_slug") REFERENCES "public"."programs"("program_slug");



ALTER TABLE ONLY "public"."object_lists"
    ADD CONSTRAINT "object_lists_created_by_fkey" FOREIGN KEY ("created_by") REFERENCES "auth"."users"("id");



ALTER TABLE ONLY "public"."object_list_members"
    ADD CONSTRAINT "object_list_members_list_id_fkey" FOREIGN KEY ("list_id") REFERENCES "public"."object_lists"("id") ON DELETE CASCADE;



ALTER TABLE ONLY "public"."object_list_members"
    ADD CONSTRAINT "object_list_members_object_id_fkey" FOREIGN KEY ("object_id") REFERENCES "public"."objects"("object_id") ON DELETE SET NULL;



ALTER TABLE ONLY "public"."object_list_members"
    ADD CONSTRAINT "object_list_members_added_by_fkey" FOREIGN KEY ("added_by") REFERENCES "auth"."users"("id");


ALTER TABLE ONLY "public"."catalog_matches"
    ADD CONSTRAINT "catalog_matches_object_id_fkey" FOREIGN KEY ("object_id") REFERENCES "public"."objects"("object_id") ON DELETE SET NULL;

ALTER TABLE ONLY "public"."photometry"
    ADD CONSTRAINT "photometry_object_id_fkey" FOREIGN KEY ("object_id") REFERENCES "public"."objects"("object_id") ON DELETE SET NULL;

ALTER TABLE ONLY "public"."lines"
    ADD CONSTRAINT "lines_object_id_fkey" FOREIGN KEY ("object_id") REFERENCES "public"."objects"("object_id") ON DELETE SET NULL;



ALTER TABLE ONLY "public"."list_audit_log"
    ADD CONSTRAINT "list_audit_log_list_id_fkey" FOREIGN KEY ("list_id") REFERENCES "public"."object_lists"("id") ON DELETE CASCADE;



ALTER TABLE ONLY "public"."list_audit_log"
    ADD CONSTRAINT "list_audit_log_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "auth"."users"("id");



ALTER TABLE ONLY "public"."object_list_shares"
    ADD CONSTRAINT "object_list_shares_list_id_fkey" FOREIGN KEY ("list_id") REFERENCES "public"."object_lists"("id") ON DELETE CASCADE;



ALTER TABLE ONLY "public"."object_list_shares"
    ADD CONSTRAINT "object_list_shares_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "auth"."users"("id") ON DELETE CASCADE;



ALTER TABLE ONLY "public"."object_list_shares"
    ADD CONSTRAINT "object_list_shares_granted_by_fkey" FOREIGN KEY ("granted_by") REFERENCES "auth"."users"("id");



-- Subject FKs use ON DELETE SET NULL (not CASCADE) so pipeline churn
-- (delete-then-reinsert of a reprocessed spectrum, object rebuild) doesn't
-- wipe the audit trail.  Paired with the relaxed <= 1 subject-check above.
ALTER TABLE ONLY "public"."flag_audit_log"
    ADD CONSTRAINT "flag_audit_log_target_id_fkey" FOREIGN KEY ("target_id") REFERENCES "public"."targets"("target_id") ON DELETE SET NULL;



ALTER TABLE ONLY "public"."flag_audit_log"
    ADD CONSTRAINT "flag_audit_log_object_id_fkey" FOREIGN KEY ("object_id") REFERENCES "public"."objects"("object_id") ON DELETE SET NULL;



ALTER TABLE ONLY "public"."flag_audit_log"
    ADD CONSTRAINT "flag_audit_log_spectrum_id_fkey" FOREIGN KEY ("spectrum_id") REFERENCES "public"."spectra"("spectrum_id") ON DELETE SET NULL;



ALTER TABLE ONLY "public"."flag_audit_log"
    ADD CONSTRAINT "flag_audit_log_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "auth"."users"("id");



ALTER TABLE ONLY "public"."observations"
    ADD CONSTRAINT "observations_program_slug_fkey" FOREIGN KEY ("program_slug") REFERENCES "public"."programs"("program_slug");



ALTER TABLE ONLY "public"."observations"
    ADD CONSTRAINT "observations_latest_deployment_fkey" FOREIGN KEY ("latest_deployment_id") REFERENCES "public"."deployments"("id");

ALTER TABLE ONLY "public"."fields"
    ADD CONSTRAINT "fields_latest_deployment_fkey" FOREIGN KEY ("latest_deployment_id") REFERENCES "public"."deployments"("id") ON DELETE SET NULL;



ALTER TABLE ONLY "public"."password_reset_log"
    ADD CONSTRAINT "password_reset_log_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "auth"."users"("id") ON DELETE CASCADE;



ALTER TABLE ONLY "public"."pending_invites"
    ADD CONSTRAINT "pending_invites_invited_by_fkey" FOREIGN KEY ("invited_by") REFERENCES "auth"."users"("id");



ALTER TABLE ONLY "public"."inspection_access_requests"
    ADD CONSTRAINT "inspection_access_requests_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "auth"."users"("id") ON DELETE CASCADE;



ALTER TABLE ONLY "public"."inspection_access_requests"
    ADD CONSTRAINT "inspection_access_requests_reviewed_by_fkey" FOREIGN KEY ("reviewed_by") REFERENCES "auth"."users"("id");



ALTER TABLE ONLY "public"."refresh_tokens"
    ADD CONSTRAINT "refresh_tokens_replaced_by_fkey" FOREIGN KEY ("replaced_by") REFERENCES "public"."refresh_tokens"("id");



ALTER TABLE ONLY "public"."refresh_tokens"
    ADD CONSTRAINT "refresh_tokens_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "auth"."users"("id") ON DELETE CASCADE;



ALTER TABLE ONLY "public"."spectra"
    ADD CONSTRAINT "spectra_target_id_fkey" FOREIGN KEY ("target_name") REFERENCES "public"."targets"("target_name");



ALTER TABLE ONLY "public"."objects"
    ADD CONSTRAINT "objects_last_inspected_by_fkey" FOREIGN KEY ("last_inspected_by_uuid") REFERENCES "auth"."users"("id");



ALTER TABLE ONLY "public"."user_profiles"
    ADD CONSTRAINT "user_profiles_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "auth"."users"("id") ON DELETE CASCADE;



ALTER TABLE ONLY "public"."user_program_access"
    ADD CONSTRAINT "user_program_access_granted_by_fkey" FOREIGN KEY ("granted_by") REFERENCES "auth"."users"("id");



ALTER TABLE ONLY "public"."user_program_access"
    ADD CONSTRAINT "user_program_access_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "auth"."users"("id") ON DELETE CASCADE;



-- Deleting the link account is the revocation primitive; the link row follows.
ALTER TABLE ONLY "public"."share_links"
    ADD CONSTRAINT "share_links_link_user_id_fkey" FOREIGN KEY ("link_user_id") REFERENCES "auth"."users"("id") ON DELETE CASCADE;



ALTER TABLE ONLY "public"."share_links"
    ADD CONSTRAINT "share_links_created_by_fkey" FOREIGN KEY ("created_by") REFERENCES "auth"."users"("id");



-- No FK on `observation`/`field`: the scope name is the durable identity of the
-- share, and an observation can be un-deployed and re-deployed under the same
-- name (`campfire deploy remove` deletes the row). A link whose scope row is
-- momentarily absent shows nothing, which is correct; it should not be deleted.



-- ---------------------------------------------------------------------------
-- Publication
-- ---------------------------------------------------------------------------

ALTER PUBLICATION "supabase_realtime" OWNER TO "postgres";


-- ---------------------------------------------------------------------------
-- Schema grants
-- ---------------------------------------------------------------------------

GRANT USAGE ON SCHEMA "public" TO "postgres";
GRANT USAGE ON SCHEMA "public" TO "anon";
GRANT USAGE ON SCHEMA "public" TO "authenticated";
GRANT USAGE ON SCHEMA "public" TO "campfire_reader";
GRANT USAGE ON SCHEMA "public" TO "service_role";


-- ---------------------------------------------------------------------------
-- Table grants (tables only — views and mat views excluded)
-- ---------------------------------------------------------------------------

REVOKE ALL ON TABLE "public"."access_codes" FROM "anon";
GRANT ALL ON TABLE "public"."access_codes" TO "authenticated";
GRANT ALL ON TABLE "public"."access_codes" TO "service_role";



REVOKE ALL ON TABLE "public"."api_keys" FROM "anon";
GRANT ALL ON TABLE "public"."api_keys" TO "authenticated";
GRANT ALL ON TABLE "public"."api_keys" TO "service_role";



REVOKE ALL ON TABLE "public"."code_redemptions" FROM "anon";
GRANT ALL ON TABLE "public"."code_redemptions" TO "authenticated";
GRANT ALL ON TABLE "public"."code_redemptions" TO "service_role";



REVOKE ALL ON TABLE "public"."comments" FROM "anon";
GRANT ALL ON TABLE "public"."comments" TO "authenticated";
GRANT ALL ON TABLE "public"."comments" TO "service_role";



REVOKE ALL ON TABLE "public"."device_codes" FROM "anon";
GRANT ALL ON TABLE "public"."device_codes" TO "authenticated";
GRANT ALL ON TABLE "public"."device_codes" TO "service_role";



REVOKE ALL ON TABLE "public"."deployments" FROM "anon";
GRANT ALL ON TABLE "public"."deployments" TO "authenticated";
GRANT ALL ON TABLE "public"."deployments" TO "service_role";



REVOKE ALL ON TABLE "public"."download_log" FROM "anon";
GRANT ALL ON TABLE "public"."download_log" TO "authenticated";
GRANT ALL ON TABLE "public"."download_log" TO "service_role";



REVOKE ALL ON TABLE "public"."flag_audit_log" FROM "anon";
GRANT ALL ON TABLE "public"."flag_audit_log" TO "authenticated";
GRANT ALL ON TABLE "public"."flag_audit_log" TO "service_role";



REVOKE ALL ON TABLE "public"."flag_definitions" FROM "anon";
GRANT ALL ON TABLE "public"."flag_definitions" TO "authenticated";
GRANT ALL ON TABLE "public"."flag_definitions" TO "service_role";



REVOKE ALL ON TABLE "public"."map_layers" FROM "anon";
GRANT ALL ON TABLE "public"."map_layers" TO "authenticated";
GRANT ALL ON TABLE "public"."map_layers" TO "service_role";



REVOKE ALL ON TABLE "public"."fitsgl_datasets" FROM "anon";
-- The map shows signed out: anon reads the published datasets (policies.sql).
GRANT SELECT ON TABLE "public"."fitsgl_datasets" TO "anon";
GRANT ALL ON TABLE "public"."fitsgl_datasets" TO "authenticated";
GRANT ALL ON TABLE "public"."fitsgl_datasets" TO "service_role";



REVOKE ALL ON TABLE "public"."spectra" FROM "anon";
GRANT ALL ON TABLE "public"."spectra" TO "authenticated";
GRANT ALL ON TABLE "public"."spectra" TO "service_role";

-- line_fits: visibility follows spectra (RLS); same grants.
REVOKE ALL ON TABLE "public"."line_fits" FROM "anon";
GRANT ALL ON TABLE "public"."line_fits" TO "authenticated";
GRANT ALL ON TABLE "public"."line_fits" TO "service_role";

REVOKE ALL ON TABLE "public"."lines" FROM "anon";
GRANT ALL ON TABLE "public"."lines" TO "authenticated";
GRANT ALL ON TABLE "public"."lines" TO "service_role";



REVOKE ALL ON TABLE "public"."targets" FROM "anon";
GRANT ALL ON TABLE "public"."targets" TO "authenticated";
GRANT ALL ON TABLE "public"."targets" TO "service_role";



REVOKE ALL ON TABLE "public"."objects" FROM "anon";
GRANT ALL ON TABLE "public"."objects" TO "authenticated";
GRANT ALL ON TABLE "public"."objects" TO "service_role";



REVOKE ALL ON TABLE "public"."object_lists" FROM "anon";
GRANT ALL ON TABLE "public"."object_lists" TO "authenticated";
GRANT ALL ON TABLE "public"."object_lists" TO "service_role";



REVOKE ALL ON TABLE "public"."object_list_members" FROM "anon";
GRANT ALL ON TABLE "public"."object_list_members" TO "authenticated";
GRANT ALL ON TABLE "public"."object_list_members" TO "service_role";



REVOKE ALL ON TABLE "public"."catalog_matches" FROM "anon";
GRANT ALL ON TABLE "public"."catalog_matches" TO "authenticated";
GRANT ALL ON TABLE "public"."catalog_matches" TO "service_role";

-- photometry: visibility follows catalog_matches (RLS); same grants.
REVOKE ALL ON TABLE "public"."photometry" FROM "anon";
GRANT ALL ON TABLE "public"."photometry" TO "authenticated";
GRANT ALL ON TABLE "public"."photometry" TO "service_role";



REVOKE ALL ON TABLE "public"."list_audit_log" FROM "anon";
GRANT ALL ON TABLE "public"."list_audit_log" TO "authenticated";
GRANT ALL ON TABLE "public"."list_audit_log" TO "service_role";



REVOKE ALL ON TABLE "public"."object_list_shares" FROM "anon";
GRANT ALL ON TABLE "public"."object_list_shares" TO "authenticated";
GRANT ALL ON TABLE "public"."object_list_shares" TO "service_role";



REVOKE ALL ON TABLE "public"."observations" FROM "anon";
GRANT ALL ON TABLE "public"."observations" TO "authenticated";
GRANT ALL ON TABLE "public"."observations" TO "service_role";



REVOKE ALL ON TABLE "public"."pointings" FROM "anon";
REVOKE ALL ON TABLE "public"."pointings" FROM "authenticated";
GRANT SELECT ON TABLE "public"."pointings" TO "authenticated";
GRANT ALL ON TABLE "public"."pointings" TO "service_role";



REVOKE ALL ON TABLE "public"."programs" FROM "anon";
GRANT ALL ON TABLE "public"."programs" TO "authenticated";
GRANT ALL ON TABLE "public"."programs" TO "service_role";


REVOKE ALL ON TABLE "public"."fields" FROM "anon";
GRANT ALL ON TABLE "public"."fields" TO "authenticated";
GRANT ALL ON TABLE "public"."fields" TO "service_role";



REVOKE ALL ON TABLE "public"."mosaics" FROM "anon";
GRANT ALL ON TABLE "public"."mosaics" TO "authenticated";
GRANT ALL ON TABLE "public"."mosaics" TO "service_role";


REVOKE ALL ON TABLE "public"."exposures" FROM "anon";
GRANT ALL ON TABLE "public"."exposures" TO "authenticated";
GRANT ALL ON TABLE "public"."exposures" TO "service_role";


REVOKE ALL ON TABLE "public"."exposure_wcs" FROM "anon", "authenticated";
GRANT SELECT, INSERT ON TABLE "public"."exposure_wcs" TO "authenticated";
GRANT ALL ON TABLE "public"."exposure_wcs" TO "service_role";


REVOKE ALL ON TABLE "public"."wcs_lookup_tables" FROM "anon", "authenticated";
GRANT SELECT, INSERT ON TABLE "public"."wcs_lookup_tables" TO "authenticated";
GRANT ALL ON TABLE "public"."wcs_lookup_tables" TO "service_role";


REVOKE ALL ON TABLE "public"."mosaic_manifests" FROM "anon", "authenticated";
GRANT SELECT, INSERT ON TABLE "public"."mosaic_manifests" TO "authenticated";
GRANT ALL ON TABLE "public"."mosaic_manifests" TO "service_role";


REVOKE ALL ON TABLE "public"."mosaic_inputs" FROM "anon", "authenticated";
GRANT SELECT, INSERT ON TABLE "public"."mosaic_inputs" TO "authenticated";
GRANT ALL ON TABLE "public"."mosaic_inputs" TO "service_role";


-- nirspec_rate_exposures is admin-only (RLS); not granted to anon. Mirrors exposures.
REVOKE ALL ON TABLE "public"."nirspec_rate_exposures" FROM "anon";
GRANT ALL ON TABLE "public"."nirspec_rate_exposures" TO "authenticated";
GRANT ALL ON TABLE "public"."nirspec_rate_exposures" TO "service_role";


-- spectrum_exposures is admin-only (RLS); not granted to anon. Mirrors exposures.
REVOKE ALL ON TABLE "public"."spectrum_exposures" FROM "anon";
GRANT ALL ON TABLE "public"."spectrum_exposures" TO "authenticated";
GRANT ALL ON TABLE "public"."spectrum_exposures" TO "service_role";

-- nirspec_source_review is admin-only (RLS); not granted to anon.
REVOKE ALL ON TABLE "public"."nirspec_source_review" FROM "anon";
GRANT ALL ON TABLE "public"."nirspec_source_review" TO "authenticated";
GRANT ALL ON TABLE "public"."nirspec_source_review" TO "service_role";


-- deploy_events is an admin/internal audit log (RLS admin-only); not granted to anon.
REVOKE ALL ON TABLE "public"."deploy_events" FROM "anon";
GRANT ALL ON TABLE "public"."deploy_events" TO "authenticated";
GRANT ALL ON TABLE "public"."deploy_events" TO "service_role";


-- share_links is admin-only (RLS); not granted to anon.
--
-- The column list is the point: `link_password` is a live credential, and
-- admins browse the portal through `authenticated` like everyone else. RLS is
-- row-level and cannot withhold a column, so withhold it with the grant. A
-- table-level GRANT SELECT would cover every column no matter what column
-- REVOKEs follow (a column REVOKE only subtracts column-level grants, never a
-- table-level one), so SELECT is granted as an explicit list that omits
-- link_password. Only service_role -- i.e. the /s/<token> route on the server
-- -- can read it, so the credential never reaches a browser even for an admin
-- who can see every other column of the row. A new column added to the table
-- stays invisible to the portal until it is added here.
--
-- The REVOKE ALL is load-bearing: the default privileges above grant ALL to
-- `authenticated` on every new table, so omitting a GRANT here would not be
-- enough -- the table-level SELECT has to be explicitly taken back.
REVOKE ALL ON TABLE "public"."share_links" FROM "anon";
REVOKE ALL ON TABLE "public"."share_links" FROM "authenticated";
GRANT INSERT, UPDATE, DELETE ON TABLE "public"."share_links" TO "authenticated";
GRANT SELECT ("token", "label", "observation", "field", "link_user_id",
              "include_drafts", "allow_download", "created_by", "created_at",
              "expires_at", "revoked_at", "last_seen_at", "view_count")
  ON TABLE "public"."share_links" TO "authenticated";
GRANT ALL ON TABLE "public"."share_links" TO "service_role";


-- sync_snapshots is service-role only (the cron builder and the snapshot
-- endpoint); the default privileges would otherwise hand it to anon/authenticated.
REVOKE ALL ON TABLE "public"."sync_snapshots" FROM "anon";
REVOKE ALL ON TABLE "public"."sync_snapshots" FROM "authenticated";
GRANT ALL ON TABLE "public"."sync_snapshots" TO "service_role";
REVOKE ALL ON TABLE "public"."sync_deletions" FROM "anon";
REVOKE ALL ON TABLE "public"."sync_deletions" FROM "authenticated";
GRANT ALL ON TABLE "public"."sync_deletions" TO "service_role";
REVOKE ALL ON TABLE "public"."archive_collections" FROM "anon";
REVOKE ALL ON TABLE "public"."archive_collections" FROM "authenticated";
GRANT ALL ON TABLE "public"."archive_collections" TO "service_role";

-- Data releases (P4a): frozen tables are read under RLS by authenticated
-- accounts (policies.sql) and written only through the SECURITY DEFINER
-- dr_* RPCs, so authenticated gets SELECT alone; the export ledger is
-- admin-only through its policy. anon reads only what the release pages
-- show signed out (granted after this block).
REVOKE ALL ON TABLE "public"."dr_releases" FROM "anon";
REVOKE ALL ON TABLE "public"."dr_releases" FROM "authenticated";
GRANT SELECT ON TABLE "public"."dr_releases" TO "authenticated";
GRANT ALL ON TABLE "public"."dr_releases" TO "service_role";
REVOKE ALL ON TABLE "public"."dr_spectra" FROM "anon";
REVOKE ALL ON TABLE "public"."dr_spectra" FROM "authenticated";
GRANT SELECT ON TABLE "public"."dr_spectra" TO "authenticated";
GRANT ALL ON TABLE "public"."dr_spectra" TO "service_role";
REVOKE ALL ON TABLE "public"."dr_objects" FROM "anon";
REVOKE ALL ON TABLE "public"."dr_objects" FROM "authenticated";
GRANT SELECT ON TABLE "public"."dr_objects" TO "authenticated";
GRANT ALL ON TABLE "public"."dr_objects" TO "service_role";
REVOKE ALL ON TABLE "public"."dr_manifest" FROM "anon";
REVOKE ALL ON TABLE "public"."dr_manifest" FROM "authenticated";
GRANT SELECT ON TABLE "public"."dr_manifest" TO "authenticated";
GRANT ALL ON TABLE "public"."dr_manifest" TO "service_role";
REVOKE ALL ON TABLE "public"."dr_line_fits" FROM "anon";
REVOKE ALL ON TABLE "public"."dr_line_fits" FROM "authenticated";
GRANT SELECT ON TABLE "public"."dr_line_fits" TO "authenticated";
GRANT ALL ON TABLE "public"."dr_line_fits" TO "service_role";
REVOKE ALL ON TABLE "public"."dr_targets" FROM "anon";
REVOKE ALL ON TABLE "public"."dr_targets" FROM "authenticated";
GRANT SELECT ON TABLE "public"."dr_targets" TO "authenticated";
GRANT ALL ON TABLE "public"."dr_targets" TO "service_role";
REVOKE ALL ON TABLE "public"."dr_programs" FROM "anon";
REVOKE ALL ON TABLE "public"."dr_programs" FROM "authenticated";
GRANT SELECT ON TABLE "public"."dr_programs" TO "authenticated";
GRANT ALL ON TABLE "public"."dr_programs" TO "service_role";
REVOKE ALL ON TABLE "public"."dr_observations" FROM "anon";
REVOKE ALL ON TABLE "public"."dr_observations" FROM "authenticated";
GRANT SELECT ON TABLE "public"."dr_observations" TO "authenticated";
GRANT ALL ON TABLE "public"."dr_observations" TO "service_role";
REVOKE ALL ON TABLE "public"."dr_shutters" FROM "anon";
REVOKE ALL ON TABLE "public"."dr_shutters" FROM "authenticated";
GRANT SELECT ON TABLE "public"."dr_shutters" TO "authenticated";
GRANT ALL ON TABLE "public"."dr_shutters" TO "service_role";
REVOKE ALL ON TABLE "public"."dr_lines" FROM "anon";
REVOKE ALL ON TABLE "public"."dr_lines" FROM "authenticated";
GRANT SELECT ON TABLE "public"."dr_lines" TO "authenticated";
GRANT ALL ON TABLE "public"."dr_lines" TO "service_role";
REVOKE ALL ON TABLE "public"."dr_mosaics" FROM "anon";
REVOKE ALL ON TABLE "public"."dr_mosaics" FROM "authenticated";
GRANT SELECT ON TABLE "public"."dr_mosaics" TO "authenticated";
GRANT ALL ON TABLE "public"."dr_mosaics" TO "service_role";
REVOKE ALL ON TABLE "public"."dr_fields" FROM "anon";
REVOKE ALL ON TABLE "public"."dr_fields" FROM "authenticated";
GRANT SELECT ON TABLE "public"."dr_fields" TO "authenticated";
GRANT ALL ON TABLE "public"."dr_fields" TO "service_role";
REVOKE ALL ON TABLE "public"."dr_docs" FROM "anon";
REVOKE ALL ON TABLE "public"."dr_docs" FROM "authenticated";
GRANT SELECT ON TABLE "public"."dr_docs" TO "authenticated";
GRANT ALL ON TABLE "public"."dr_docs" TO "service_role";
REVOKE ALL ON TABLE "public"."dr_errata" FROM "anon";
REVOKE ALL ON TABLE "public"."dr_errata" FROM "authenticated";
GRANT SELECT ON TABLE "public"."dr_errata" TO "authenticated";
GRANT ALL ON TABLE "public"."dr_errata" TO "service_role";
REVOKE ALL ON TABLE "public"."dr_index_schemas" FROM "anon";
REVOKE ALL ON TABLE "public"."dr_index_schemas" FROM "authenticated";
GRANT SELECT ON TABLE "public"."dr_index_schemas" TO "authenticated";
GRANT ALL ON TABLE "public"."dr_index_schemas" TO "service_role";

-- What a release page shows a signed-out visitor, read as anon under the
-- same rule as the public SQL reader (policies.sql, "anon and the release
-- pages"): the release row, its docs, its mosaic index, and the manifest
-- rows no program owns (page figures, field products). The frozen catalog
-- tables stay closed to anon.
GRANT SELECT ON TABLE "public"."dr_releases" TO "anon";
GRANT SELECT ON TABLE "public"."dr_docs" TO "anon";
GRANT SELECT ON TABLE "public"."dr_errata" TO "anon";
GRANT SELECT ON TABLE "public"."dr_mosaics" TO "anon";
-- the field record of a published release (name, coverage, grid scale): what its public page shows
GRANT SELECT ON TABLE "public"."dr_fields" TO "anon";
GRANT SELECT ON TABLE "public"."dr_manifest" TO "anon";

REVOKE ALL ON TABLE "public"."dr_filter_options" FROM "anon";
REVOKE ALL ON TABLE "public"."dr_filter_options" FROM "authenticated";
GRANT SELECT ON TABLE "public"."dr_filter_options" TO "authenticated";
GRANT ALL ON TABLE "public"."dr_filter_options" TO "service_role";
REVOKE ALL ON TABLE "public"."dr_exports" FROM "anon";
REVOKE ALL ON TABLE "public"."dr_exports" FROM "authenticated";
GRANT SELECT ON TABLE "public"."dr_exports" TO "authenticated";
GRANT ALL ON TABLE "public"."dr_exports" TO "service_role";
REVOKE ALL ON TABLE "public"."dr_release_totals" FROM "anon";
REVOKE ALL ON TABLE "public"."dr_release_totals" FROM "authenticated";
GRANT SELECT ON TABLE "public"."dr_release_totals" TO "authenticated";
GRANT ALL ON TABLE "public"."dr_release_totals" TO "service_role";

REVOKE ALL ON TABLE "public"."dr_deposits" FROM "anon";
REVOKE ALL ON TABLE "public"."dr_deposits" FROM "authenticated";
GRANT SELECT ON TABLE "public"."dr_deposits" TO "authenticated";
GRANT ALL ON TABLE "public"."dr_deposits" TO "service_role";

REVOKE ALL ON TABLE "public"."dr_deposit_series" FROM "anon";
REVOKE ALL ON TABLE "public"."dr_deposit_series" FROM "authenticated";
GRANT SELECT ON TABLE "public"."dr_deposit_series" TO "authenticated";
GRANT ALL ON TABLE "public"."dr_deposit_series" TO "service_role";



-- deploy_scope_state is admin/internal concurrency state (RLS admin-only); not anon.
REVOKE ALL ON TABLE "public"."deploy_scope_state" FROM "anon";
GRANT ALL ON TABLE "public"."deploy_scope_state" TO "authenticated";
GRANT ALL ON TABLE "public"."deploy_scope_state" TO "service_role";


-- Internal aggregate tables: read under RLS by the catalog functions running
-- as the caller, written only by their SECURITY DEFINER refresh functions.
REVOKE ALL ON TABLE "public"."object_program_aggregates" FROM "anon";
REVOKE ALL ON TABLE "public"."object_program_aggregates" FROM "authenticated";
REVOKE ALL ON TABLE "public"."object_program_aggregates" FROM "service_role";
GRANT SELECT ON TABLE "public"."object_program_aggregates" TO "authenticated";
GRANT SELECT ON TABLE "public"."object_program_aggregates" TO "service_role";
REVOKE ALL ON TABLE "public"."object_aggregate_mismatches" FROM "anon";
REVOKE ALL ON TABLE "public"."object_aggregate_mismatches" FROM "authenticated";
REVOKE ALL ON TABLE "public"."object_aggregate_mismatches" FROM "service_role";
GRANT SELECT ON TABLE "public"."object_aggregate_mismatches" TO "authenticated";
GRANT SELECT ON TABLE "public"."object_aggregate_mismatches" TO "service_role";


-- storage_objects is an admin/internal registry (RLS admin-only); not granted to anon.
REVOKE ALL ON TABLE "public"."storage_objects" FROM "anon";
GRANT ALL ON TABLE "public"."storage_objects" TO "authenticated";
GRANT ALL ON TABLE "public"."storage_objects" TO "service_role";



REVOKE ALL ON TABLE "public"."password_reset_log" FROM "anon";
GRANT ALL ON TABLE "public"."password_reset_log" TO "authenticated";
GRANT ALL ON TABLE "public"."password_reset_log" TO "service_role";



REVOKE ALL ON TABLE "public"."pending_invites" FROM "anon";
GRANT ALL ON TABLE "public"."pending_invites" TO "authenticated";
GRANT ALL ON TABLE "public"."pending_invites" TO "service_role";



REVOKE ALL ON TABLE "public"."inspection_access_requests" FROM "anon";
GRANT ALL ON TABLE "public"."inspection_access_requests" TO "authenticated";
GRANT ALL ON TABLE "public"."inspection_access_requests" TO "service_role";



REVOKE ALL ON TABLE "public"."refresh_tokens" FROM "anon";
GRANT ALL ON TABLE "public"."refresh_tokens" TO "authenticated";
GRANT ALL ON TABLE "public"."refresh_tokens" TO "service_role";



REVOKE ALL ON TABLE "public"."shutters" FROM "anon";
GRANT ALL ON TABLE "public"."shutters" TO "authenticated";
GRANT ALL ON TABLE "public"."shutters" TO "service_role";




REVOKE ALL ON TABLE "public"."user_profiles" FROM "anon";
GRANT ALL ON TABLE "public"."user_profiles" TO "authenticated";
GRANT ALL ON TABLE "public"."user_profiles" TO "service_role";



REVOKE ALL ON TABLE "public"."user_program_access" FROM "anon";
GRANT ALL ON TABLE "public"."user_program_access" TO "authenticated";
GRANT ALL ON TABLE "public"."user_program_access" TO "service_role";



-- ---------------------------------------------------------------------------
-- Sequence grants
-- ---------------------------------------------------------------------------

REVOKE ALL ON SEQUENCE "public"."inspection_access_requests_id_seq" FROM "anon";
GRANT ALL ON SEQUENCE "public"."inspection_access_requests_id_seq" TO "authenticated";
GRANT ALL ON SEQUENCE "public"."inspection_access_requests_id_seq" TO "service_role";



REVOKE ALL ON SEQUENCE "public"."comments_id_seq" FROM "anon";
GRANT ALL ON SEQUENCE "public"."comments_id_seq" TO "authenticated";
GRANT ALL ON SEQUENCE "public"."comments_id_seq" TO "service_role";



REVOKE ALL ON SEQUENCE "public"."deployments_id_seq" FROM "anon";
GRANT ALL ON SEQUENCE "public"."deployments_id_seq" TO "authenticated";
GRANT ALL ON SEQUENCE "public"."deployments_id_seq" TO "service_role";



REVOKE ALL ON SEQUENCE "public"."flag_audit_log_id_seq" FROM "anon";
GRANT ALL ON SEQUENCE "public"."flag_audit_log_id_seq" TO "authenticated";
GRANT ALL ON SEQUENCE "public"."flag_audit_log_id_seq" TO "service_role";



REVOKE ALL ON SEQUENCE "public"."map_layers_id_seq" FROM "anon";
GRANT ALL ON SEQUENCE "public"."map_layers_id_seq" TO "authenticated";
GRANT ALL ON SEQUENCE "public"."map_layers_id_seq" TO "service_role";



REVOKE ALL ON SEQUENCE "public"."mosaics_id_seq" FROM "anon";
GRANT ALL ON SEQUENCE "public"."mosaics_id_seq" TO "authenticated";
GRANT ALL ON SEQUENCE "public"."mosaics_id_seq" TO "service_role";


REVOKE ALL ON SEQUENCE "public"."exposures_id_seq" FROM "anon";
GRANT ALL ON SEQUENCE "public"."exposures_id_seq" TO "authenticated";
GRANT ALL ON SEQUENCE "public"."exposures_id_seq" TO "service_role";


REVOKE ALL ON SEQUENCE "public"."nirspec_rate_exposures_id_seq" FROM "anon";
GRANT ALL ON SEQUENCE "public"."nirspec_rate_exposures_id_seq" TO "authenticated";
GRANT ALL ON SEQUENCE "public"."nirspec_rate_exposures_id_seq" TO "service_role";


REVOKE ALL ON SEQUENCE "public"."spectrum_exposures_id_seq" FROM "anon";
GRANT ALL ON SEQUENCE "public"."spectrum_exposures_id_seq" TO "authenticated";
GRANT ALL ON SEQUENCE "public"."spectrum_exposures_id_seq" TO "service_role";

REVOKE ALL ON SEQUENCE "public"."nirspec_source_review_id_seq" FROM "anon";
GRANT ALL ON SEQUENCE "public"."nirspec_source_review_id_seq" TO "authenticated";
GRANT ALL ON SEQUENCE "public"."nirspec_source_review_id_seq" TO "service_role";


REVOKE ALL ON SEQUENCE "public"."storage_objects_id_seq" FROM "anon";
GRANT ALL ON SEQUENCE "public"."storage_objects_id_seq" TO "authenticated";
GRANT ALL ON SEQUENCE "public"."storage_objects_id_seq" TO "service_role";



REVOKE ALL ON SEQUENCE "public"."pending_invites_id_seq" FROM "anon";
GRANT ALL ON SEQUENCE "public"."pending_invites_id_seq" TO "authenticated";
GRANT ALL ON SEQUENCE "public"."pending_invites_id_seq" TO "service_role";



REVOKE ALL ON SEQUENCE "public"."shutters_id_seq" FROM "anon";
GRANT ALL ON SEQUENCE "public"."shutters_id_seq" TO "authenticated";
GRANT ALL ON SEQUENCE "public"."shutters_id_seq" TO "service_role";




REVOKE ALL ON SEQUENCE "public"."spectra_id_seq" FROM "anon";
GRANT ALL ON SEQUENCE "public"."spectra_id_seq" TO "authenticated";
GRANT ALL ON SEQUENCE "public"."spectra_id_seq" TO "service_role";



REVOKE ALL ON SEQUENCE "public"."targets_id_seq" FROM "anon";
GRANT ALL ON SEQUENCE "public"."targets_id_seq" TO "authenticated";
GRANT ALL ON SEQUENCE "public"."targets_id_seq" TO "service_role";



REVOKE ALL ON SEQUENCE "public"."objects_id_seq" FROM "anon";
GRANT ALL ON SEQUENCE "public"."objects_id_seq" TO "authenticated";
GRANT ALL ON SEQUENCE "public"."objects_id_seq" TO "service_role";



REVOKE ALL ON SEQUENCE "public"."object_lists_id_seq" FROM "anon";
GRANT ALL ON SEQUENCE "public"."object_lists_id_seq" TO "authenticated";
GRANT ALL ON SEQUENCE "public"."object_lists_id_seq" TO "service_role";



REVOKE ALL ON SEQUENCE "public"."object_list_members_id_seq" FROM "anon";
GRANT ALL ON SEQUENCE "public"."object_list_members_id_seq" TO "authenticated";
GRANT ALL ON SEQUENCE "public"."object_list_members_id_seq" TO "service_role";



REVOKE ALL ON SEQUENCE "public"."catalog_matches_id_seq" FROM "anon";
GRANT ALL ON SEQUENCE "public"."catalog_matches_id_seq" TO "authenticated";
GRANT ALL ON SEQUENCE "public"."catalog_matches_id_seq" TO "service_role";



REVOKE ALL ON SEQUENCE "public"."list_audit_log_id_seq" FROM "anon";
GRANT ALL ON SEQUENCE "public"."list_audit_log_id_seq" TO "authenticated";
GRANT ALL ON SEQUENCE "public"."list_audit_log_id_seq" TO "service_role";



REVOKE ALL ON SEQUENCE "public"."object_list_shares_id_seq" FROM "anon";
GRANT ALL ON SEQUENCE "public"."object_list_shares_id_seq" TO "authenticated";
GRANT ALL ON SEQUENCE "public"."object_list_shares_id_seq" TO "service_role";

-- campfire_reader (supabase/roles.sql): the live catalog is
-- read through the views of schema catalog (catalog.sql), never these tables.
-- Here: the registry rows of published releases, under the reader_select_dr_*
-- policies in policies.sql. A release's catalog tables are read in its own
-- schema (rel_<tag>, granted at the seal by dr_index_seal), not in the frozen
-- dr_* tables. Nothing else is granted to it: no other table, no sequence, no
-- function beyond the two the catalog views call (functions.sql; postgres
-- default privileges name only authenticated and service_role).
-- check_reader_role.sql asserts this set is the whole grant.
GRANT SELECT ON TABLE "public"."dr_releases" TO "campfire_reader";
GRANT SELECT ON TABLE "public"."dr_mosaics" TO "campfire_reader";
GRANT SELECT ON TABLE "public"."dr_fields" TO "campfire_reader";
GRANT SELECT ON TABLE "public"."dr_manifest" TO "campfire_reader";
GRANT SELECT ON TABLE "public"."dr_docs" TO "campfire_reader";
GRANT SELECT ON TABLE "public"."dr_errata" TO "campfire_reader";



-- sql_sessions: which programs the SQL of one database connection may read
-- (POST /api/v1/sql, web/lib/server/sql.ts). The endpoint opens a connection
-- as campfire_reader for each query, has the service role write its row here
-- (sql_session_open) and only then sends the caller's SQL, which can neither
-- write nor read this table. A setting would not do: the caller's SQL can
-- change any setting (set_config), so it could name another account.
CREATE TABLE IF NOT EXISTS "public"."sql_sessions" (
    "backend_pid" integer NOT NULL,
    "user_id" "uuid" NOT NULL,
    "program_slugs" "text"[],
    "opened_at" timestamp with time zone DEFAULT "now"() NOT NULL,
    CONSTRAINT "sql_sessions_pkey" PRIMARY KEY ("backend_pid")
);
ALTER TABLE "public"."sql_sessions" OWNER TO "postgres";
ALTER TABLE "public"."sql_sessions" ENABLE ROW LEVEL SECURITY;
COMMENT ON TABLE "public"."sql_sessions" IS 'The open connections of the SQL endpoint and the programs each may read. Written by sql_session_open only.';
COMMENT ON COLUMN "public"."sql_sessions"."program_slugs" IS 'The programs the account may read in the live catalog; NULL for an account that may not read it.';
REVOKE ALL ON TABLE "public"."sql_sessions" FROM "anon", "authenticated", "service_role";



-- ---------------------------------------------------------------------------
-- Default privileges
-- ---------------------------------------------------------------------------

-- Service-role-only tables: their sequences carry no authenticated grant, so the
-- anon revoke lives here rather than beside one.
REVOKE ALL ON SEQUENCE "public"."sync_deletions_id_seq" FROM "anon";
REVOKE ALL ON SEQUENCE "public"."sync_snapshots_id_seq" FROM "anon";
-- dr_errata is written only by its admin RPCs (SECURITY DEFINER)
REVOKE ALL ON SEQUENCE "public"."dr_errata_id_seq" FROM "anon";
REVOKE ALL ON SEQUENCE "public"."dr_errata_id_seq" FROM "authenticated";

ALTER DEFAULT PRIVILEGES FOR ROLE "postgres" IN SCHEMA "public" GRANT ALL ON SEQUENCES TO "postgres";
ALTER DEFAULT PRIVILEGES FOR ROLE "postgres" IN SCHEMA "public" GRANT ALL ON SEQUENCES TO "authenticated";
ALTER DEFAULT PRIVILEGES FOR ROLE "postgres" IN SCHEMA "public" GRANT ALL ON SEQUENCES TO "service_role";



ALTER DEFAULT PRIVILEGES FOR ROLE "postgres" IN SCHEMA "public" GRANT ALL ON FUNCTIONS TO "postgres";
ALTER DEFAULT PRIVILEGES FOR ROLE "postgres" IN SCHEMA "public" GRANT ALL ON FUNCTIONS TO "authenticated";
ALTER DEFAULT PRIVILEGES FOR ROLE "postgres" IN SCHEMA "public" GRANT ALL ON FUNCTIONS TO "service_role";
-- P-1 hardening: a new function is executable only by the roles it is granted
-- to. Postgres grants EXECUTE to PUBLIC (every role, anon included) on creation
-- unless the owner's default privileges say otherwise; this line says otherwise.
-- Every function in functions.sql / triggers.sql also carries an explicit
-- REVOKE ... FROM PUBLIC, anon (see the hardening blocks at the end of each).
ALTER DEFAULT PRIVILEGES FOR ROLE "postgres" IN SCHEMA "public" REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE "postgres" IN SCHEMA "public" REVOKE ALL ON FUNCTIONS FROM "anon";
ALTER DEFAULT PRIVILEGES FOR ROLE "postgres" IN SCHEMA "public" REVOKE ALL ON TABLES FROM "anon";
ALTER DEFAULT PRIVILEGES FOR ROLE "postgres" IN SCHEMA "public" REVOKE ALL ON SEQUENCES FROM "anon";
-- The project also carries schema-less defaults for postgres (set at project
-- creation) that grant anon on everything; Postgres merges global and
-- per-schema defaults, so those must go too.
ALTER DEFAULT PRIVILEGES FOR ROLE "postgres" REVOKE ALL ON TABLES FROM "anon";
ALTER DEFAULT PRIVILEGES FOR ROLE "postgres" REVOKE ALL ON SEQUENCES FROM "anon";
ALTER DEFAULT PRIVILEGES FOR ROLE "postgres" REVOKE ALL ON FUNCTIONS FROM "anon";
ALTER DEFAULT PRIVILEGES FOR ROLE "postgres" REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;



ALTER DEFAULT PRIVILEGES FOR ROLE "postgres" IN SCHEMA "public" GRANT ALL ON TABLES TO "postgres";
ALTER DEFAULT PRIVILEGES FOR ROLE "postgres" IN SCHEMA "public" GRANT ALL ON TABLES TO "authenticated";
ALTER DEFAULT PRIVILEGES FOR ROLE "postgres" IN SCHEMA "public" GRANT ALL ON TABLES TO "service_role";

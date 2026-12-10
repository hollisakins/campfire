-- =============================================================================
-- CAMPFIRE Supabase Schema: Indexes
-- =============================================================================
-- Canonical source of truth for all database indexes.
-- Do NOT read migration files to understand current signatures or behavior.
--
-- Workflow: edit here → run apply.sh → supabase db diff → commit migration
-- =============================================================================


-- =============================================================================
-- targets (renamed from objects)
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_targets_coords
    ON public.targets USING btree (ra, dec);

CREATE INDEX IF NOT EXISTS idx_targets_field_observation
    ON public.targets USING btree (field, observation);

CREATE INDEX IF NOT EXISTS idx_targets_target_id_trgm
    ON public.targets USING gin (target_id public.gin_trgm_ops);
COMMENT ON INDEX "public"."idx_targets_target_id_trgm" IS 'Trigram index for fuzzy text search on object_id. Supports ILIKE with leading/trailing wildcards.
Example: WHERE object_id ILIKE ''%cosmos%'' will use this index.
Alternative: For prefix-only search, use text_pattern_ops index instead.';

CREATE INDEX IF NOT EXISTS idx_targets_program_slug_field
    ON public.targets USING btree (program_slug, field);

CREATE INDEX IF NOT EXISTS idx_targets_program_slug_quality
    ON public.targets USING btree (program_slug, redshift_quality);

CREATE INDEX IF NOT EXISTS idx_targets_observation
    ON public.targets USING btree (observation);

CREATE INDEX IF NOT EXISTS idx_targets_program_slug_observation
    ON public.targets USING btree (program_slug, observation);

CREATE INDEX IF NOT EXISTS idx_targets_updated_at
    ON public.targets USING btree (updated_at);


CREATE INDEX IF NOT EXISTS idx_targets_object_id
    ON public.targets USING btree (object_id);


-- =============================================================================
-- objects
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_objects_coords
    ON public.objects USING btree (ra, dec);

CREATE INDEX IF NOT EXISTS idx_objects_field
    ON public.objects USING btree (field);

-- Keyset walk of a field's objects by object_id (get_field_object_markers, #502).
CREATE INDEX IF NOT EXISTS idx_objects_field_object_id
    ON public.objects USING btree (field, object_id);

CREATE INDEX IF NOT EXISTS idx_objects_programs
    ON public.objects USING gin (programs);

CREATE INDEX IF NOT EXISTS idx_objects_gratings
    ON public.objects USING gin (gratings);

-- Observation filter pre-filter (objects_matching_observation_filter, #491).
CREATE INDEX IF NOT EXISTS idx_objects_observations
    ON public.objects USING gin (observations);

-- Unified p_search blob (object_id + member target_ids + programs + observations).
-- Replaces the cross-table object_id-ILIKE-OR-EXISTS(targets) predicate, which the
-- planner could not index and which full-scanned the catalog under ORDER BY + LIMIT.
CREATE INDEX IF NOT EXISTS idx_objects_search_text_trgm
    ON public.objects USING gin (search_text public.gin_trgm_ops);

-- Phase A: support filtering/sorting by the new object-level inspection fields.
CREATE INDEX IF NOT EXISTS idx_objects_redshift_quality
    ON public.objects USING btree (redshift_quality);

-- Needs-review badge filter (p_needs_review, P3): the flagged set is tiny
-- (~50 of 42k), so a partial index answers the filter without a scan.
CREATE INDEX IF NOT EXISTS idx_objects_needs_review
    ON public.objects USING btree (id) WHERE needs_review;

CREATE INDEX IF NOT EXISTS idx_objects_redshift
    ON public.objects USING btree (redshift);

-- Soft-deleted objects are the rare case; partial index keeps it cheap.
CREATE INDEX IF NOT EXISTS idx_objects_is_active
    ON public.objects USING btree (is_active) WHERE (is_active = false);

-- Backs the incremental-sync path: get_objects_for_sync filters on
-- updated_at > p_updated_since, and the total count CTE uses the same
-- predicate.
CREATE INDEX IF NOT EXISTS idx_objects_updated_at
    ON public.objects USING btree (updated_at);

-- =============================================================================
-- catalog_matches
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_catalog_matches_field
    ON public.catalog_matches USING btree (field);

CREATE INDEX IF NOT EXISTS idx_catalog_matches_object_id
    ON public.catalog_matches USING btree (object_id) WHERE (object_id IS NOT NULL);

-- photometry: "band X brighter than mag m" / "band X at S/N >= y"
-- are each one range scan on their index for a direct row-level query. The
-- catalog's own band filter (object_band_values(), functions.sql) does NOT
-- range-scan them: it tests the bounds on per-object aggregates (min(mag) /
-- max(snr) across an object's cross-matches), so it reads one band's whole
-- slice and hash-joins it to the viewer-visible objects. The PK
-- (match_id, band) serves the trigger's per-row rebuild and the FK
-- cascade. Partial, like idx_lines_line_snr: a row with no magnitude
-- (non-positive flux) or no S/N (missing error) can never match a bounded
-- selection on it.
-- photometry by object: the object page's SED, the per-object
-- band aggregates, and the FK's ON DELETE SET NULL (phase 2a).
CREATE INDEX IF NOT EXISTS idx_photometry_object_id_band
    ON public.photometry USING btree (object_id, band);

CREATE INDEX IF NOT EXISTS idx_photometry_band_mag
    ON public.photometry USING btree (band, mag)
    WHERE mag IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_photometry_band_snr
    ON public.photometry USING btree (band, snr DESC)
    WHERE snr IS NOT NULL;


-- =============================================================================
-- object_lists
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_object_lists_created_by
    ON public.object_lists USING btree (created_by);

CREATE INDEX IF NOT EXISTS idx_object_lists_visibility
    ON public.object_lists USING btree (visibility);


-- =============================================================================
-- object_list_members
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_list_members_object_id
    ON public.object_list_members USING btree (object_id) WHERE (object_id IS NOT NULL);

CREATE INDEX IF NOT EXISTS idx_list_members_list_id
    ON public.object_list_members USING btree (list_id);

-- Composite covering index for the p_list_ids filter subquery in RPCs:
-- WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_list_members_list_id_object_id
    ON public.object_list_members USING btree (list_id, object_id)
    WHERE (object_id IS NOT NULL);

CREATE INDEX IF NOT EXISTS idx_list_members_coords
    ON public.object_list_members USING btree (ra, dec);


-- =============================================================================
-- object_list_shares  (tag sharing, issue #450)
-- =============================================================================
-- (list_id, user_id) lookups are covered by the table's unique constraint.

CREATE INDEX IF NOT EXISTS idx_list_shares_user_id
    ON public.object_list_shares USING btree (user_id);


-- =============================================================================
-- list_audit_log
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_list_audit_list_id
    ON public.list_audit_log USING btree (list_id);

CREATE INDEX IF NOT EXISTS idx_list_audit_changed_at
    ON public.list_audit_log USING btree (changed_at DESC);

CREATE INDEX IF NOT EXISTS idx_list_audit_user_id
    ON public.list_audit_log USING btree (user_id);


-- =============================================================================
-- spectra
-- =============================================================================

-- A spectrum is one disperser setup of one target: G140M/F070LP and
-- G140M/F100LP are two rows (#683). Deploy upserts on this key.
CREATE UNIQUE INDEX IF NOT EXISTS idx_spectra_target_grating_filter
    ON public.spectra USING btree (target_id, grating, filter);

CREATE UNIQUE INDEX IF NOT EXISTS idx_spectra_fits_path
    ON public.spectra USING btree (fits_path);

-- Generated spectrum_id (filename basename) — unique because fits_path is unique
-- and the regex is deterministic. Btree supports both equality lookups (search)
-- and ORDER BY (sort) for the spectra table view.
CREATE UNIQUE INDEX IF NOT EXISTS idx_spectra_spectrum_id
    ON public.spectra USING btree (spectrum_id);

-- Index-only publish-scope probe for get_storage_objects_for_sync: its per-row
-- "spectrum is published and in the caller's programs" check and the page's
-- GREATEST(updated_at) join otherwise fetch the spectra heap, whose rows are
-- ~3 KB wide (inline SVG thumbnails) — one heap page per registry row walked.
-- P0b: `campfire identify` and the DR provenance line look spectra up by
-- science hash; the registry lookup covers archive copies (partial: NIRSpec FITS only).
CREATE INDEX IF NOT EXISTS idx_spectra_science_hash
    ON public.spectra USING btree (science_hash)
    WHERE science_hash IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_storage_objects_science_hash
    ON public.storage_objects USING btree (science_hash)
    WHERE science_hash IS NOT NULL;

-- P2 archive rows: dedup-by-hash ("is this content already archived?"), the
-- per-spectrum lookup the DR resolver and `identify` make, and the program
-- scope the authz branch filters on. All partial on root = 'archive' so the
-- 845k live rows pay nothing.
CREATE INDEX IF NOT EXISTS idx_storage_objects_archive_hash
    ON public.storage_objects USING btree (content_hash)
    WHERE root = 'archive';
CREATE INDEX IF NOT EXISTS idx_storage_objects_archive_spectrum
    ON public.storage_objects USING btree (spectrum_id, product_type)
    WHERE root = 'archive';
CREATE INDEX IF NOT EXISTS idx_storage_objects_archive_program
    ON public.storage_objects USING btree (program_slug)
    WHERE root = 'archive';

CREATE INDEX IF NOT EXISTS idx_spectra_spectrum_id_scope
    ON public.spectra USING btree (spectrum_id)
    INCLUDE (deploy_status, program_slug, updated_at);

-- Unified p_search blob (target_id + spectrum_id). Replaces the cross-table
-- target_id-ILIKE-OR-spectrum_id-ILIKE predicate with a single indexable column.
CREATE INDEX IF NOT EXISTS idx_spectra_search_text_trgm
    ON public.spectra USING gin (search_text public.gin_trgm_ops);

CREATE INDEX IF NOT EXISTS idx_spectra_grating
    ON public.spectra USING btree (grating);

-- Spectra-view sort columns (perf T1-5 / #501). DESC NULLS LAST matches the
-- list RPC's ORDER BY so the planner can walk the index for a top-N page.
CREATE INDEX IF NOT EXISTS idx_spectra_signal_to_noise
    ON public.spectra USING btree (signal_to_noise DESC NULLS LAST);

CREATE INDEX IF NOT EXISTS idx_spectra_exposure_time
    ON public.spectra USING btree (exposure_time DESC NULLS LAST);

-- Phase A: filter spectra by DQ flag presence (rare, partial keeps it small).
CREATE INDEX IF NOT EXISTS idx_spectra_dq_flags
    ON public.spectra USING btree (dq_flags) WHERE (dq_flags != 0);

-- B1 (#217): non-published spectra are the rare case (zero in B1, a minority in
-- B2); a partial index on the exclusion keeps the admin "show draft/revoked"
-- triage cheap, mirroring idx_objects_is_active / idx_spectra_dq_flags. The
-- common published-only path is served as a residual filter while all rows are
-- published; B2 should add an EXPLAIN-driven partial/covering index on the hot
-- filter+sort key once real draft volume exists (do NOT guess it here).
CREATE INDEX IF NOT EXISTS idx_spectra_deploy_status
    ON public.spectra USING btree (deploy_status) WHERE (deploy_status <> 'published');

-- Phase E: incremental spectra sync keys on updated_at.
CREATE INDEX IF NOT EXISTS idx_spectra_updated_at
    ON public.spectra USING btree (updated_at);


-- =============================================================================
-- deployments
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_deployments_observation
    ON public.deployments USING btree (observation);

CREATE INDEX IF NOT EXISTS idx_deployments_deployed_by
    ON public.deployments USING btree (deployed_by);

CREATE INDEX IF NOT EXISTS idx_deployments_deployed_at
    ON public.deployments USING btree (deployed_at DESC);

CREATE INDEX IF NOT EXISTS idx_deployments_full_obs_recent
    ON public.deployments USING btree (observation, deployed_at DESC)
    WHERE source_ids_filter IS NULL;

-- NIRCam deployments are field-scoped (observation IS NULL); latest-deployment
-- and lifecycle lookups by field had no index (admin audit 2026-07-03, B5).
CREATE INDEX IF NOT EXISTS idx_deployments_field
    ON public.deployments USING btree (field)
    WHERE field IS NOT NULL;

-- Admin list: status facet + newest-first sort (get_admin_deployments).
CREATE INDEX IF NOT EXISTS idx_deployments_status_deployed
    ON public.deployments USING btree (status, deployed_at DESC);


-- =============================================================================
-- comments
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_comments_target
    ON public.comments USING btree (target_id) WHERE (target_id IS NOT NULL);

CREATE INDEX IF NOT EXISTS idx_comments_object_id
    ON public.comments USING btree (object_id) WHERE (object_id IS NOT NULL);


-- =============================================================================
-- flag_audit_log
-- =============================================================================

-- target_id is now nullable (Phase D); keep the index but make it partial so
-- it only covers rows that still target a target (mostly pre-migration).
CREATE INDEX IF NOT EXISTS idx_audit_target
    ON public.flag_audit_log USING btree (target_id) WHERE (target_id IS NOT NULL);

-- New (Phase D): object-level audit lookups for "history of inspection on
-- this object" panels.
CREATE INDEX IF NOT EXISTS idx_audit_object
    ON public.flag_audit_log USING btree (object_id) WHERE (object_id IS NOT NULL);

-- New (Phase D): per-spectrum DQ audit lookups.
CREATE INDEX IF NOT EXISTS idx_audit_spectrum
    ON public.flag_audit_log USING btree (spectrum_id) WHERE (spectrum_id IS NOT NULL);


-- =============================================================================
-- shutters
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_shutters_field
    ON public.shutters USING btree (field);

CREATE INDEX IF NOT EXISTS idx_shutters_object_id
    ON public.shutters USING btree (object_id);

-- FK + per-observation deletes/lookups (advisor: unindexed foreign key).
CREATE INDEX IF NOT EXISTS idx_shutters_observation
    ON public.shutters USING btree (observation);

-- Map / thumbnail shutter lookups are by field then object (perf T1-5, #502).
CREATE INDEX IF NOT EXISTS idx_shutters_field_object_id
    ON public.shutters USING btree (field, object_id);

CREATE INDEX IF NOT EXISTS idx_shutters_ra_dec
    ON public.shutters USING btree (center_ra, center_dec);

-- Keyset walk of a field's shutters by id (get_field_shutters, perf T1-6 / #502).
CREATE INDEX IF NOT EXISTS idx_shutters_field_id
    ON public.shutters USING btree (field, id);


-- =============================================================================
-- slit_regions
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_slit_regions_field
    ON public.slit_regions USING btree (field);

-- FK + per-observation deletes/lookups (advisor: unindexed foreign key).
CREATE INDEX IF NOT EXISTS idx_slit_regions_observation
    ON public.slit_regions USING btree (observation);


-- =============================================================================
-- map_layers
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_map_layers_field
    ON public.map_layers USING btree (field);


-- =============================================================================
-- observations
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_observations_program_slug
    ON public.observations USING btree (program_slug);

CREATE INDEX IF NOT EXISTS idx_observations_jwst_pid
    ON public.observations USING btree (jwst_program_id);


-- =============================================================================
-- comments (additional)
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_comments_created
    ON public.comments USING btree (created_at DESC);

CREATE INDEX IF NOT EXISTS idx_comments_user
    ON public.comments USING btree (user_id);


-- =============================================================================
-- flag_audit_log (additional)
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_audit_time
    ON public.flag_audit_log USING btree (changed_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_user
    ON public.flag_audit_log USING btree (user_id);

-- =============================================================================
-- download_log (additional)
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_download_log_download_type
    ON public.download_log USING btree (download_type);

CREATE INDEX IF NOT EXISTS idx_download_log_requested_at
    ON public.download_log USING btree (requested_at DESC);

CREATE INDEX IF NOT EXISTS idx_download_log_user_id
    ON public.download_log USING btree (user_id);


-- =============================================================================
-- mosaics
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_mosaics_field
    ON public.mosaics USING btree (field);

CREATE INDEX IF NOT EXISTS idx_mosaics_filter
    ON public.mosaics USING btree (filter);


-- =============================================================================
-- exposures
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_exposures_field_filter
    ON public.exposures USING btree (field, filter);

CREATE INDEX IF NOT EXISTS idx_exposures_review
    ON public.exposures USING btree (review_status)
    WHERE review_status != 'approved';


-- =============================================================================
-- nirspec_rate_exposures (design §3.2)
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_nirspec_rate_exposures_observation
    ON public.nirspec_rate_exposures USING btree (observation);

CREATE INDEX IF NOT EXISTS idx_nirspec_rate_exposures_review
    ON public.nirspec_rate_exposures USING btree (review_status)
    WHERE review_status != 'approved';


-- =============================================================================
-- spectrum_exposures (nods-renderer grid; review loop P4)
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_spectrum_exposures_observation
    ON public.spectrum_exposures USING btree (observation);

CREATE INDEX IF NOT EXISTS idx_spectrum_exposures_review
    ON public.spectrum_exposures USING btree (review_status)
    WHERE review_status != 'approved';


-- =============================================================================
-- line_fits (emission-line fluxes)
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_line_fits_observation
    ON public.line_fits USING btree (observation);

CREATE INDEX IF NOT EXISTS idx_line_fits_program_slug
    ON public.line_fits USING btree (program_slug);

CREATE INDEX IF NOT EXISTS idx_line_fits_target_id
    ON public.line_fits USING btree (target_id);

-- Incremental sync (get_line_fits_for_sync p_updated_since).
CREATE INDEX IF NOT EXISTS idx_line_fits_updated_at
    ON public.line_fits USING btree (updated_at);

-- lines: "line X at S/N >= y" is one range scan on this index; the
-- PK (spectrum_id, line) serves the per-spectrum lookups. Partial: rows
-- without a measurement (blended companions) can never match an S/N cut.
-- lines by object: the object page's line table, the per-object
-- EXISTS the catalog filters compile to, and the FK's ON DELETE SET NULL on an
-- objects rebuild (phase 2a).
CREATE INDEX IF NOT EXISTS idx_lines_object_id_line
    ON public.lines USING btree (object_id, line);

CREATE INDEX IF NOT EXISTS idx_lines_line_snr
    ON public.lines USING btree (line, snr DESC)
    WHERE snr IS NOT NULL;


-- =============================================================================
-- deploy_events (epic #210, B2/B3)
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_deploy_events_occurred_at
    ON public.deploy_events USING btree (occurred_at DESC);

CREATE INDEX IF NOT EXISTS idx_deploy_events_deployment_id
    ON public.deploy_events USING btree (deployment_id)
    WHERE deployment_id IS NOT NULL;

-- The admin audit log filters by observation (admin audit 2026-07-03, P4).
CREATE INDEX IF NOT EXISTS idx_deploy_events_observation
    ON public.deploy_events USING btree (observation)
    WHERE observation IS NOT NULL;

-- NIRCam events filter by field, now a first-class column (audit B5, Phase 3).
CREATE INDEX IF NOT EXISTS idx_deploy_events_field
    ON public.deploy_events USING btree (field)
    WHERE field IS NOT NULL;


-- =============================================================================
-- storage_objects (epic #210, F1)
-- =============================================================================

-- One current object per (product_type, exposure_ref). Partial so superseded /
-- revoked tombstones don't collide with the live object — must be an index.
CREATE UNIQUE INDEX IF NOT EXISTS idx_storage_objects_product_exposure_active
    ON public.storage_objects USING btree (product_type, exposure_ref)
    WHERE status = 'active';

-- Copy/verify + budget walks scope by backend and status.
CREATE INDEX IF NOT EXISTS idx_storage_objects_backend_status
    ON public.storage_objects USING btree (backend, status);

-- Cascade a deployment to its objects (revoke/recover).
CREATE INDEX IF NOT EXISTS idx_storage_objects_deployment_id
    ON public.storage_objects USING btree (deployment_id);

-- Reconcile looks objects up by key; scope joins by observation / spectrum_id.
CREATE INDEX IF NOT EXISTS idx_storage_objects_storage_key
    ON public.storage_objects USING btree (storage_key);

CREATE INDEX IF NOT EXISTS idx_storage_objects_observation
    ON public.storage_objects USING btree (observation);

CREATE INDEX IF NOT EXISTS idx_storage_objects_spectrum_id
    ON public.storage_objects USING btree (spectrum_id);

-- The admin registry browser's default sort is newest-first — the hot path on
-- the registry's ever-growing table (admin audit 2026-07-03, P4).
CREATE INDEX IF NOT EXISTS idx_storage_objects_created_at
    ON public.storage_objects USING btree (created_at DESC);

-- Admin registry browser filtered+sorted shapes (get_admin_storage_objects):
-- product_type / status facets each combined with the newest-first default.
CREATE INDEX IF NOT EXISTS idx_storage_objects_product_created
    ON public.storage_objects USING btree (product_type, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_storage_objects_status_created
    ON public.storage_objects USING btree (status, created_at DESC);

-- NIRCam-scoped registry lookups (field facet; partial — most rows are NIRSpec).
CREATE INDEX IF NOT EXISTS idx_storage_objects_field
    ON public.storage_objects USING btree (field)
    WHERE field IS NOT NULL;

-- NIRCam download/registry scoping by (field, filter) — the `campfire download
-- --field <f> --filters <...>` plan and any per-filter aggregate. Partial: only
-- per-filter NIRCam rows carry a filter (most rows are NIRSpec, filter NULL).
CREATE INDEX IF NOT EXISTS idx_storage_objects_field_filter
    ON public.storage_objects USING btree ("field", "filter")
    WHERE "filter" IS NOT NULL;

-- Substring key search in the admin registry browser (admin audit 2026-07-03,
-- C2 / Phase 2): operators search by a fragment anywhere in the canonical key,
-- so a left-anchored btree can't serve it — trigram GIN does. Opclass is
-- schema-qualified (pg_trgm lives in public, like idx_comments_content_trgm).
CREATE INDEX IF NOT EXISTS idx_storage_objects_key_trgm
    ON public.storage_objects USING gin (storage_key public.gin_trgm_ops);


-- =============================================================================
-- sync_snapshots
-- =============================================================================

-- At most one snapshot build in flight: sync_snapshot_begin's INSERT fails
-- with unique_violation while another row is `building` (see that function).
CREATE UNIQUE INDEX IF NOT EXISTS idx_sync_snapshots_one_building
    ON public.sync_snapshots USING btree ((true))
    WHERE status = 'building';

-- get_sync_deletions reads "deleted since <watermark>"; the builder trims by age.
CREATE INDEX IF NOT EXISTS idx_sync_deletions_deleted_at
    ON public.sync_deletions USING btree (deleted_at);

-- `campfire sync` storage stream (get_storage_objects_for_sync with the
-- client's FINAL_PRODUCT_TYPES): keyset on id over active finals, served
-- index-only. Finals are ~10% of the registry and interleaved with their
-- sidecars, so a walk of storage_objects_pkey read nearly the whole ~800 MB
-- table per full sync, far past a small instance's cache and disk budget
-- (the 2026-09-24 outage). The predicate must match the client's
-- FINAL_PRODUCT_TYPES (python/campfire/db/store.py); a caller asking for
-- other types still gets correct rows, just without this index. INCLUDE lists
-- every column the RPC's `matched` / `scoped` CTEs read — keep it in step.
CREATE INDEX IF NOT EXISTS idx_storage_objects_sync_finals
    ON public.storage_objects USING btree (id)
    INCLUDE (backend, bucket, storage_key, content_hash, sci_dq_hash, size_bytes,
             content_type, product_type, instrument, status, observation, field,
             "filter", spectrum_id, exposure_ref, deployment_id, cfpipe_version,
             created_at, updated_at)
    WHERE status = 'active'
      AND product_type IN ('nirspec_spec', 'nircam_mosaic');


-- =============================================================================
-- access_codes
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_access_codes_code
    ON public.access_codes USING btree (code);


-- =============================================================================
-- inspection_access_requests
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_inspection_access_requests_status
    ON public.inspection_access_requests USING btree (status);

-- At most one open ('pending') request per user.
CREATE UNIQUE INDEX IF NOT EXISTS uniq_inspection_access_requests_pending
    ON public.inspection_access_requests USING btree (user_id)
    WHERE (status = 'pending');


-- =============================================================================
-- api_keys
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_api_keys_is_active
    ON public.api_keys USING btree (is_active) WHERE (is_active = true);

CREATE INDEX IF NOT EXISTS idx_api_keys_key_hash
    ON public.api_keys USING btree (key_hash);

CREATE INDEX IF NOT EXISTS idx_api_keys_user_id
    ON public.api_keys USING btree (user_id);


-- =============================================================================
-- code_redemptions
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_code_redemptions_user
    ON public.code_redemptions USING btree (user_id);


-- =============================================================================
-- device_codes
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_device_codes_device_code
    ON public.device_codes USING btree (device_code);

CREATE INDEX IF NOT EXISTS idx_device_codes_expires_at
    ON public.device_codes USING btree (expires_at);

CREATE INDEX IF NOT EXISTS idx_device_codes_status
    ON public.device_codes USING btree (status) WHERE (status = 'pending'::text);

CREATE INDEX IF NOT EXISTS idx_device_codes_user_code
    ON public.device_codes USING btree (user_code);


-- =============================================================================
-- password_reset_log
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_password_reset_log_reset_at
    ON public.password_reset_log USING btree (reset_at DESC);

CREATE INDEX IF NOT EXISTS idx_password_reset_log_user_id
    ON public.password_reset_log USING btree (user_id);


-- =============================================================================
-- pending_invites
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_pending_invites_email
    ON public.pending_invites USING btree (email);


-- =============================================================================
-- refresh_tokens
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_refresh_tokens_active
    ON public.refresh_tokens USING btree (user_id, expires_at) WHERE (is_revoked = false);

CREATE INDEX IF NOT EXISTS idx_refresh_tokens_token_hash
    ON public.refresh_tokens USING btree (token_hash);

CREATE INDEX IF NOT EXISTS idx_refresh_tokens_user_id
    ON public.refresh_tokens USING btree (user_id);


-- =============================================================================
-- user_profiles
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_user_profiles_preferences
    ON public.user_profiles USING gin (preferences);


-- =============================================================================
-- user_program_access
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_user_program_access_user_slug
    ON public.user_program_access USING btree (user_id, program_slug);


-- =============================================================================
-- programs (access control)
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_programs_is_public_slug
    ON public.programs USING btree (is_public, slug) WHERE (is_public = true);


-- =============================================================================
-- fitsgl_datasets (epic #337, Phase 3)
-- =============================================================================

-- Map query: fetch a field's datasets (then pick the default composite).
CREATE INDEX IF NOT EXISTS idx_fitsgl_datasets_field
    ON public.fitsgl_datasets USING btree (field);

-- At most one default (fiducial composite) dataset per field.
CREATE UNIQUE INDEX IF NOT EXISTS uq_fitsgl_datasets_field_default
    ON public.fitsgl_datasets USING btree (field) WHERE (is_default = true);


-- =============================================================================
-- share_links
-- =============================================================================

-- The hot path: every RLS-narrowing helper (is_link_account, link_observation,
-- link_field, link_sees_drafts) resolves the caller's link by link_user_id, on
-- every query a link account makes. Served by share_links_link_user_id_key
-- (UNIQUE), so no separate index is needed -- noted here so nobody adds one.

-- Admin panel: "which links point at this scope?", and the prefilled Share
-- affordance on a field / observation page.
CREATE INDEX IF NOT EXISTS idx_share_links_observation
    ON public.share_links USING btree (observation) WHERE (observation IS NOT NULL);

CREATE INDEX IF NOT EXISTS idx_share_links_field
    ON public.share_links USING btree (field) WHERE (field IS NOT NULL);


-- NOTE: Materialized view indexes (mv_programs_overview, mv_filter_options)
-- are defined in views.sql alongside the view definitions.


-- =============================================================================
-- Data releases (P4a)
-- =============================================================================

-- Frozen catalog tables (P6b): each mirrors the live indexes the catalog RPCs
-- and the exports use, tag-prefixed, so browsing a release plans like live.
-- dr_spectra
CREATE INDEX IF NOT EXISTS idx_dr_spectra_tag_program
    ON public.dr_spectra USING btree (tag, program_slug);
CREATE INDEX IF NOT EXISTS idx_dr_spectra_tag_observation
    ON public.dr_spectra USING btree (tag, observation);
CREATE INDEX IF NOT EXISTS idx_dr_spectra_tag_target
    ON public.dr_spectra USING btree (tag, target_id, grating, filter);
CREATE INDEX IF NOT EXISTS idx_dr_spectra_search_text_trgm
    ON public.dr_spectra USING gin (search_text public.gin_trgm_ops);
-- "which DRs is this spectrum in" (provenance line, identify).
CREATE INDEX IF NOT EXISTS idx_dr_spectra_spectrum
    ON public.dr_spectra USING btree (spectrum_id);
-- dr_shutters: the snapshot build and the bundle read them by release;
-- the bundle by the release's observations
CREATE INDEX IF NOT EXISTS idx_dr_shutters_tag_observation
    ON public.dr_shutters USING btree (tag, observation);
-- dr_errata: a release's page lists them, newest first
CREATE INDEX IF NOT EXISTS idx_dr_errata_tag_dated
    ON public.dr_errata USING btree (tag, dated DESC, id DESC);

-- dr_targets
CREATE INDEX IF NOT EXISTS idx_dr_targets_tag_object
    ON public.dr_targets USING btree (tag, object_id);
CREATE INDEX IF NOT EXISTS idx_dr_targets_tag_program_observation
    ON public.dr_targets USING btree (tag, program_slug, observation);
CREATE INDEX IF NOT EXISTS idx_dr_targets_tag_field_observation
    ON public.dr_targets USING btree (tag, field, observation);
CREATE INDEX IF NOT EXISTS idx_dr_targets_tag_coords
    ON public.dr_targets USING btree (tag, ra, dec);
-- dr_objects
CREATE INDEX IF NOT EXISTS idx_dr_objects_tag_field
    ON public.dr_objects USING btree (tag, field);
CREATE INDEX IF NOT EXISTS idx_dr_objects_tag_coords
    ON public.dr_objects USING btree (tag, ra, dec);
CREATE INDEX IF NOT EXISTS idx_dr_objects_tag_redshift
    ON public.dr_objects USING btree (tag, redshift);
CREATE INDEX IF NOT EXISTS idx_dr_objects_tag_needs_review
    ON public.dr_objects USING btree (tag, id) WHERE needs_review;
CREATE INDEX IF NOT EXISTS idx_dr_objects_programs
    ON public.dr_objects USING gin (programs);
CREATE INDEX IF NOT EXISTS idx_dr_objects_evidence_programs
    ON public.dr_objects USING gin (evidence_programs);
CREATE INDEX IF NOT EXISTS idx_dr_objects_gratings
    ON public.dr_objects USING gin (gratings);
CREATE INDEX IF NOT EXISTS idx_dr_objects_observations
    ON public.dr_objects USING gin (observations);
CREATE INDEX IF NOT EXISTS idx_dr_objects_search_text_trgm
    ON public.dr_objects USING gin (search_text public.gin_trgm_ops);
-- dr_manifest: the byte pass walks pending (and, on a retry, failed) rows per tag; dedup looks up by science hash.
CREATE INDEX IF NOT EXISTS idx_dr_manifest_tag_pending
    ON public.dr_manifest USING btree (tag, storage_key) WHERE (byte_state = ANY (ARRAY['pending'::text, 'failed'::text]));
CREATE INDEX IF NOT EXISTS idx_dr_manifest_tag_component
    ON public.dr_manifest USING btree (tag, component);
-- retain_required_hashes (P4e): the deploy gate asks, per upload batch, which live hashes a
-- release has frozen but not archived; the set is empty outside a freeze -> archive window.
CREATE INDEX IF NOT EXISTS idx_dr_manifest_unarchived_hash
    ON public.dr_manifest USING btree (content_hash) WHERE (byte_state = ANY (ARRAY['pending'::text, 'failed'::text]));
-- archive_object_references (P4e): an archive object is looked up by the manifest's archive_key
-- (the byte pass's copy) or by (storage_key, content_hash) (a retained copy); the PK leads with tag.
CREATE INDEX IF NOT EXISTS idx_dr_manifest_archive_key
    ON public.dr_manifest USING btree (archive_key) WHERE (archive_key IS NOT NULL);
CREATE INDEX IF NOT EXISTS idx_dr_manifest_storage_key_hash
    ON public.dr_manifest USING btree (storage_key, content_hash);
CREATE INDEX IF NOT EXISTS idx_dr_manifest_science_hash
    ON public.dr_manifest USING btree (science_hash) WHERE (science_hash IS NOT NULL);
CREATE INDEX IF NOT EXISTS idx_dr_manifest_spectrum
    ON public.dr_manifest USING btree (spectrum_id) WHERE (spectrum_id IS NOT NULL);
-- dr_line_fits / dr_lines
CREATE INDEX IF NOT EXISTS idx_dr_line_fits_tag_target
    ON public.dr_line_fits USING btree (tag, target_id);
CREATE INDEX IF NOT EXISTS idx_dr_lines_tag_line_snr
    ON public.dr_lines USING btree (tag, line, snr DESC);
-- dr_catalog_matches / dr_photometry
CREATE INDEX IF NOT EXISTS idx_dr_catalog_matches_tag_object
    ON public.dr_catalog_matches USING btree (tag, object_id);
CREATE INDEX IF NOT EXISTS idx_dr_catalog_matches_tag_field_catalog
    ON public.dr_catalog_matches USING btree (tag, field, catalog_name);
CREATE INDEX IF NOT EXISTS idx_dr_photometry_tag_band_mag
    ON public.dr_photometry USING btree (tag, band, mag);
CREATE INDEX IF NOT EXISTS idx_dr_photometry_tag_band_snr
    ON public.dr_photometry USING btree (tag, band, snr DESC);
-- dr_releases: one version label per scope (and field), and the per-field
-- listing in publication order
CREATE UNIQUE INDEX IF NOT EXISTS idx_dr_releases_scope_version
    ON public.dr_releases USING btree (scope, COALESCE(field, ''::text), version_label)
    WHERE (version_label IS NOT NULL);
CREATE INDEX IF NOT EXISTS idx_dr_releases_field_published
    ON public.dr_releases USING btree (field, published_at)
    WHERE (field IS NOT NULL);

-- dr_mosaics
CREATE INDEX IF NOT EXISTS idx_dr_mosaics_tag_field
    ON public.dr_mosaics USING btree (tag, field);
-- The remaining live twins the catalog RPCs sort or filter on
-- (idx_spectra_grating / _snr / _exposure_time / _dq_flags,
-- idx_objects_redshift_quality, idx_targets_target_id_trgm), plus a tag-less
-- observation index for dr_observation_references (deploy remove walks every
-- release for one observation).
CREATE INDEX IF NOT EXISTS idx_dr_objects_tag_redshift_quality
    ON public.dr_objects USING btree (tag, redshift_quality);
CREATE INDEX IF NOT EXISTS idx_dr_spectra_tag_grating
    ON public.dr_spectra USING btree (tag, grating);
CREATE INDEX IF NOT EXISTS idx_dr_spectra_tag_snr
    ON public.dr_spectra USING btree (tag, signal_to_noise DESC NULLS LAST);
CREATE INDEX IF NOT EXISTS idx_dr_spectra_tag_exposure_time
    ON public.dr_spectra USING btree (tag, exposure_time DESC NULLS LAST);
CREATE INDEX IF NOT EXISTS idx_dr_spectra_tag_dq_flags
    ON public.dr_spectra USING btree (tag, dq_flags) WHERE (dq_flags <> 0);
CREATE INDEX IF NOT EXISTS idx_dr_spectra_observation
    ON public.dr_spectra USING btree (observation);
CREATE INDEX IF NOT EXISTS idx_dr_targets_target_id_trgm
    ON public.dr_targets USING gin (target_id public.gin_trgm_ops);

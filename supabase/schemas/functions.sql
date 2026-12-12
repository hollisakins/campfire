-- =============================================================================
-- CAMPFIRE Supabase Schema: Functions
-- =============================================================================
-- Canonical source of truth for all RPC and helper functions.
-- Do NOT read migration files to understand current signatures or behavior.
--
-- Workflow: edit here → run apply.sh → supabase db diff → commit migration
-- =============================================================================


-- =============================================================================
-- RLS Helper Functions
-- =============================================================================

CREATE OR REPLACE FUNCTION public.is_admin()
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public
AS $$
  SELECT COALESCE(
    (SELECT is_admin FROM user_profiles WHERE user_id = auth.uid()),
    false
  );
$$;

GRANT EXECUTE ON FUNCTION public.is_admin() TO authenticated;

CREATE OR REPLACE FUNCTION public.can_comment()
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public
AS $$
  SELECT COALESCE(
    (SELECT can_comment FROM user_profiles WHERE user_id = auth.uid()),
    false
  );
$$;

GRANT EXECUTE ON FUNCTION public.can_comment() TO authenticated;

-- Gates write access to inspection state (object redshift/quality,
-- per-spectrum DQ flags). Distinct from can_comment, which
-- gates comments and tag/list editing. Self-registered users default to
-- can_inspect = false and request the privilege from an admin.
CREATE OR REPLACE FUNCTION public.can_inspect()
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public
AS $$
  SELECT COALESCE(
    (SELECT can_inspect FROM user_profiles WHERE user_id = auth.uid()),
    false
  );
$$;

GRANT EXECUTE ON FUNCTION public.can_inspect() TO authenticated;

CREATE OR REPLACE FUNCTION public.is_group_account()
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public
AS $$
  SELECT COALESCE(
    (SELECT is_group_account FROM user_profiles WHERE user_id = auth.uid()),
    false
  );
$$;

GRANT EXECUTE ON FUNCTION public.is_group_account() TO authenticated;

-- =============================================================================
-- Share links
-- =============================================================================
-- A share link is backed by a synthetic authenticated principal (a "link
-- account"). Because it authenticates like any other user, every reader in the
-- portal works unchanged -- and the entire security story is the narrowing
-- conjuncts these four helpers feed throughout policies.sql.
--
-- All four are argument-free on purpose. A policy conjunct written as
--     (SELECT public.link_observation()) = t.observation
-- evaluates the helper ONCE PER QUERY (Postgres treats the scalar subquery as
-- an InitPlan), whereas a row-varying call like link_ok(t.observation) would
-- run per row. `targets` and `spectra` back the big paginated table queries, so
-- that difference is the hot path of the whole portal. This is the same reason
-- every policy in this schema wraps is_admin() as `(SELECT public.is_admin())`.
--
-- SECURITY DEFINER because a link account cannot read share_links (RLS there is
-- admin-only) and must not be able to.

CREATE OR REPLACE FUNCTION public.is_link_account()
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public
AS $$
  SELECT COALESCE(
    (SELECT is_link_account FROM user_profiles WHERE user_id = auth.uid()),
    false
  );
$$;

GRANT EXECUTE ON FUNCTION public.is_link_account() TO authenticated;


-- The scoped observation for the calling link account, or NULL for everyone
-- else (and for a field-scoped link). A revoked or expired link resolves to
-- NULL on BOTH axes, so its session reads nothing even before the account is
-- deleted -- revocation takes effect on the next query, not the next refresh.
CREATE OR REPLACE FUNCTION public.link_observation()
RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public
AS $$
  SELECT sl.observation
  FROM share_links sl
  WHERE sl.link_user_id = auth.uid()
    AND sl.revoked_at IS NULL
    AND (sl.expires_at IS NULL OR sl.expires_at > now());
$$;

GRANT EXECUTE ON FUNCTION public.link_observation() TO authenticated;


CREATE OR REPLACE FUNCTION public.link_field()
RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public
AS $$
  SELECT sl.field
  FROM share_links sl
  WHERE sl.link_user_id = auth.uid()
    AND sl.revoked_at IS NULL
    AND (sl.expires_at IS NULL OR sl.expires_at > now());
$$;

GRANT EXECUTE ON FUNCTION public.link_field() TO authenticated;


-- Whether this link may also see draft (in-prep) rows inside its scope. This is
-- what makes "reduce it for a colleague without publishing it" work: deploy
-- with `campfire deploy --in-prep`, then mint a link with include_drafts.
--
-- NOTE this widens an invariant that used to be absolute: before share links,
-- deploy_status='draft' meant "admins only", full stop. It now means "admins,
-- plus a link account scoped to that row". Still narrow -- link_sees_drafts()
-- only ever appears ANDed with a scope match -- but the next person reading
-- these policies deserves to know the rule has an exception.
CREATE OR REPLACE FUNCTION public.link_sees_drafts()
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public
AS $$
  SELECT COALESCE(
    (SELECT sl.include_drafts
     FROM share_links sl
     WHERE sl.link_user_id = auth.uid()
       AND sl.revoked_at IS NULL
       AND (sl.expires_at IS NULL OR sl.expires_at > now())),
    false
  );
$$;

GRANT EXECUTE ON FUNCTION public.link_sees_drafts() TO authenticated;


-- Whether this link may download FITS. Gates the whole storage_objects select
-- policy, which every download path in the portal and the API runs through.
--
-- MUST be a SECURITY DEFINER helper rather than an inline subquery over
-- share_links: that table is admin-only under RLS, so a policy reading it
-- directly evaluates to no-rows for the very link account it is deciding
-- about -- silently denying every download instead of honouring the flag.
CREATE OR REPLACE FUNCTION public.link_allows_download()
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public
AS $$
  SELECT COALESCE(
    (SELECT sl.allow_download
     FROM share_links sl
     WHERE sl.link_user_id = auth.uid()
       AND sl.revoked_at IS NULL
       AND (sl.expires_at IS NULL OR sl.expires_at > now())),
    false
  );
$$;

GRANT EXECUTE ON FUNCTION public.link_allows_download() TO authenticated;


-- The programs the caller may read when the public programs are p_public: the
-- one implementation of program-grained read access. The live catalog calls it
-- with today's public programs (accessible_program_slugs); a release's
-- snapshot with the programs public at its freeze (dr_snapshot_seal_internal),
-- so a program proprietary then stays its members' there, whatever the live
-- flag says later. Membership and the admin grant are read at the request.
CREATE OR REPLACE FUNCTION public.readable_program_slugs(p_public text[])
RETURNS text[]
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public
AS $$
  -- Share links (docs/design-public-mirror.md §5.1): a link account gets ONLY
  -- the program of its scoped observation. No user_program_access union (it has
  -- no grants), no public union, no admin union.
  --
  -- Dropping the public programs is the load-bearing part. Without it, handing
  -- someone a share link would hand them every public program in the archive --
  -- and because ~20 policies route through this function, that one omission
  -- would leak through all of them at once. A field-scoped link gets '{}':
  -- NIRCam is not program-gated at all, so its narrowing lives on the field
  -- axis instead.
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
         SELECT unnest(COALESCE(p_public, '{}'::text[]))
         UNION
         -- Admins (the operators) inherit access to every program. This is the
         -- single point where admin access is granted to all program-gated data:
         -- every RLS SELECT policy routes through this function, so this lets
         -- admins read back rows they deploy for private programs (otherwise an
         -- upsert's RETURNING fails the SELECT policy -> 42501).
         SELECT program_slug
         FROM programs
         WHERE public.is_admin()
       ) sub),
      '{}'::text[]
    )
  END;
$$;

GRANT EXECUTE ON FUNCTION public.readable_program_slugs(text[]) TO authenticated;

-- The programs the caller may read in the live catalog: its own, today's
-- public ones, every one for an admin, the scoped one for a share link.
CREATE OR REPLACE FUNCTION public.accessible_program_slugs()
RETURNS text[]
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public
AS $$
  SELECT public.readable_program_slugs(
    COALESCE((SELECT array_agg(program_slug) FROM programs WHERE is_public = true), '{}'::text[]));
$$;

GRANT EXECUTE ON FUNCTION public.accessible_program_slugs() TO authenticated;

-- Tag sharing (issue #450). These two helpers are the single authority for
-- "which lists can the caller see / edit members of": owner + public visibility
-- + per-user object_list_shares grants. SECURITY DEFINER so RLS policies on
-- object_lists / object_list_members / list_audit_log can call them without
-- recursing into each table's own policies.
CREATE OR REPLACE FUNCTION public.viewable_list_ids()
RETURNS SETOF integer
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public
AS $$
  SELECT id FROM object_lists
  WHERE created_by = auth.uid()
     OR visibility IN ('public_read', 'public_edit')
     OR id IN (SELECT list_id FROM object_list_shares WHERE user_id = auth.uid());
$$;

GRANT EXECUTE ON FUNCTION public.viewable_list_ids() TO authenticated;

-- Lists whose MEMBERS the caller may add/remove (list metadata stays
-- owner-only): owner + public_edit + editor-role shares.
CREATE OR REPLACE FUNCTION public.member_editable_list_ids()
RETURNS SETOF integer
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public
AS $$
  SELECT id FROM object_lists
  WHERE created_by = auth.uid()
     OR visibility = 'public_edit'
     OR id IN (SELECT list_id FROM object_list_shares WHERE user_id = auth.uid() AND role = 'editor');
$$;

GRANT EXECUTE ON FUNCTION public.member_editable_list_ids() TO authenticated;


-- Whether a FitsGL dataset (epic #337, Phase 3) is public: every backing mosaic it
-- was built from is published. The pyramid in the public tiles bucket is built from
-- ALL of the dataset's on-disk mosaics, so a composite that mixes published + draft
-- mosaics must stay hidden until they ALL publish (a plain EXISTS-any-published would
-- leak the draft imagery). SECURITY DEFINER so it sees draft mosaics rows the
-- caller's own RLS would hide — otherwise the "NOT EXISTS unpublished" check can never
-- fire for a non-admin. Requires ≥1 backing mosaic present AND none unpublished.
CREATE OR REPLACE FUNCTION public.fitsgl_dataset_is_public(
  p_field text, p_tiles text[], p_bands text[], p_pixel_scale text
) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public
AS $$
  SELECT EXISTS (
    SELECT 1 FROM mosaics ni
    WHERE ni.field = p_field AND ni.tile = ANY (p_tiles)
      AND ni.filter = ANY (p_bands) AND ni.pixel_scale = p_pixel_scale
      AND ni.epoch = '' AND ni.deploy_status = 'published'
  ) AND NOT EXISTS (
    SELECT 1 FROM mosaics ni
    WHERE ni.field = p_field AND ni.tile = ANY (p_tiles)
      AND ni.filter = ANY (p_bands) AND ni.pixel_scale = p_pixel_scale
      AND ni.epoch = '' AND ni.deploy_status <> 'published'
  );
$$;

GRANT EXECUTE ON FUNCTION public.fitsgl_dataset_is_public(text, text[], text[], text) TO authenticated;


-- =============================================================================
-- NIRCam field summaries  (NIRCam page redesign; issue #303 fields table)
-- =============================================================================
-- Both are SECURITY INVOKER: mosaics RLS (deploy_status = 'published' OR
-- is_admin()) does the visibility gating, so non-admins get published-only
-- aggregates and admins see everything with no manual deploy_status filter.
-- Driven by mosaics so only fields with visible mosaics appear; the fields
-- table (LEFT JOIN) supplies display_name / center / coverage_area, and
-- storage_objects supplies the deployed layout-plot key for the card preview.

-- The NIRSpec filter of a spectrum file, from its name
-- ({obs}_{grating}_{filter}_{source_id}_spec.fits; the first grating token from
-- the left that a filter token follows), upper-cased; NULL when the name does not follow the pattern (#683).
CREATE OR REPLACE FUNCTION public.spectrum_filter_from_path(p_fits_path text)
RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE
SET search_path = ''
AS $$
  SELECT upper((regexp_match(
    regexp_replace(p_fits_path, '^.*/', ''),
    '(?:^|_)(?:prism|g[0-9]{3}[mh])_(clear|f[0-9]{3}[a-z]+)_[^/]+_spec\.fits$', 'i'))[1]);
$$;

COMMENT ON FUNCTION public.spectrum_filter_from_path(text) IS 'NIRSpec filter parsed from a spectrum file name ({obs}_{grating}_{filter}_{source_id}_spec.fits), upper-cased; NULL when the name does not match. Fills spectra.filter (set_spectrum_filter) and the backfill (#683).';

REVOKE ALL ON FUNCTION public.spectrum_filter_from_path(text) FROM PUBLIC, anon;


-- Sky coverage of a field, one entry per imaging instrument:
--   {"nircam": {"area_arcmin2", "area_deg2", "pixel_scale_arcsec"},
--    "acswfc": {..., "deployment_id"}, ...}
-- from that instrument's <field>_layout.json at its deploy. NIRCam's entry is
-- built from the typed columns of fields (coverage_area_*, expmap_pixel_scale_
-- arcsec: they predate the other instruments and are part of the frozen
-- release rows), the others come from fields.instrument_coverage. One source
-- per instrument, so nothing is stored twice; the readers take this map.
CREATE OR REPLACE FUNCTION public.field_coverage(
  p_instrument_coverage jsonb,
  p_area_arcmin2 double precision,
  p_area_deg2 double precision,
  p_pixel_scale_arcsec double precision
) RETURNS jsonb
LANGUAGE sql IMMUTABLE
SET search_path = public
AS $$
  SELECT (COALESCE(p_instrument_coverage, '{}'::jsonb) - 'nircam')
    || CASE WHEN p_area_arcmin2 IS NULL AND p_pixel_scale_arcsec IS NULL THEN '{}'::jsonb
            ELSE jsonb_build_object('nircam', jsonb_strip_nulls(jsonb_build_object(
                   'area_arcmin2', p_area_arcmin2,
                   'area_deg2', p_area_deg2,
                   'pixel_scale_arcsec', p_pixel_scale_arcsec)))
       END;
$$;

REVOKE ALL ON FUNCTION public.field_coverage(jsonb, double precision, double precision, double precision) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.field_coverage(jsonb, double precision, double precision, double precision) TO authenticated, service_role;


-- Record one instrument's coverage of a field (campfire deploy, after that
-- instrument's field deploy). Merges one key, so two instruments' deploys
-- never overwrite each other, which a whole-column upsert would. SECURITY
-- INVOKER: the admin write policy of fields is the gate, and a caller it does
-- not admit updates no row, which is reported as an error. NIRCam is refused:
-- its coverage is the typed columns, written by the field upsert as before.
CREATE OR REPLACE FUNCTION public.set_field_coverage(
  p_field text, p_instrument text, p_coverage jsonb
) RETURNS void
LANGUAGE plpgsql SECURITY INVOKER
SET search_path = public
AS $$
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
$$;

REVOKE ALL ON FUNCTION public.set_field_coverage(text, text, jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.set_field_coverage(text, text, jsonb) TO authenticated, service_role;


-- Landing grid: one row per field the caller can see any mosaic of.
-- coverage_area_* stay NIRCam's (their meaning before the other instruments);
-- `coverage` is field_coverage(): every instrument's. The layout plot is the
-- first instrument's that has one, NIRCam first.
CREATE OR REPLACE FUNCTION public.get_nircam_fields()
RETURNS TABLE(
  field text,
  display_name text,
  center_ra double precision,
  center_dec double precision,
  coverage_area_arcmin2 double precision,
  coverage_area_deg2 double precision,
  n_filters integer,
  n_tiles integer,
  n_files bigint,
  total_bytes bigint,
  last_updated timestamp without time zone,
  layout_key text,
  instruments text[],
  coverage jsonb
)
LANGUAGE sql STABLE SECURITY INVOKER
SET search_path = public
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.get_nircam_fields() TO authenticated;


-- Field detail page: the single-field version with the facet arrays.
CREATE OR REPLACE FUNCTION public.get_nircam_field_summary(p_field text)
RETURNS TABLE(
  field text,
  display_name text,
  center_ra double precision,
  center_dec double precision,
  coverage_area_arcmin2 double precision,
  coverage_area_deg2 double precision,
  filters text[],
  tiles text[],
  pixel_scales text[],
  extensions text[],
  epochs text[],
  n_files bigint,
  total_bytes bigint,
  last_updated timestamp without time zone,
  layout_key text,
  instruments text[],
  coverage jsonb
)
LANGUAGE sql STABLE SECURITY INVOKER
SET search_path = public
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.get_nircam_field_summary(text) TO authenticated;


-- =============================================================================
-- object_scoped_aggregates
-- =============================================================================
-- Viewer-scoped recompute of an object's aggregate columns.
--
-- The objects table stores aggregate columns (programs, gratings, observations,
-- n_targets, n_spectra, max_snr, max_exposure_time) computed across ALL member
-- targets at deploy time (see python/campfire/deploy/objects.py). Object row
-- visibility is granted by array overlap (policies.sql: programs && accessible),
-- so a viewer who can access only SOME member programs still sees the row — and
-- the stored aggregates would leak the existence/metadata of proprietary members
-- they cannot access (programs[] names them; counts/snr/exposure quantify them).
--
-- This helper recomputes those aggregates restricted to p_program_slugs, using
-- the SAME semantics as the deploy-time builder so that a full-access viewer
-- (p_program_slugs ⊇ the object's programs) gets values identical to the stored
-- columns. Member-level payloads (member_targets, spectra) are already filtered
-- in each read RPC; this covers the object's own columns.
--
-- Callers MUST pass an already-access-checked slug array (the caller's accessible
-- set, optionally narrowed by an active program filter). Do not rely on RLS
-- inside this function: it is SECURITY INVOKER, but when called from a
-- SECURITY DEFINER context it would run as the owner with RLS bypassed — the
-- explicit p_program_slugs filter is the access gate.
--
-- ---- Shape is load-bearing (perf audit 2026-09, #498) --------------------
-- Every catalog reader calls this once per output row via
-- `LEFT JOIN LATERAL object_scoped_aggregates(...)`. It MUST stay
-- **LANGUAGE sql, STABLE, a single SELECT, no SET clause, not SECURITY
-- DEFINER** so the planner inlines it into the calling statement. Inlined, the
-- spectra RLS subplan (`target_name IN (SELECT … FROM targets …)`, ~35 k rows)
-- is built once per statement; as plpgsql (June–Sept 2026, when the
-- deploy_status fast path landed as IF/RETURN QUERY) every row was a separate
-- SPI statement that rebuilt it, and `get_filtered_objects_paginated` went
-- from 46 ms to 2.0–2.7 s per page — the 8 s statement timeout for some
-- shapes. The old `SET plan_cache_mode = 'auto'` (#490) existed only to stop
-- plpgsql's nested statements re-planning per row; a SET clause blocks
-- inlining, and an inlined body has no nested statements, so it is gone.
-- `ROWS 1` is kept as the estimate for any call site the planner declines to
-- inline. Verify with EXPLAIN on a LATERAL call: a `Function Scan on
-- object_scoped_aggregates` node means the inlining broke.
--
-- ---- Fast path -------------------------------------------------------------
-- `stored`: when the caller can access every program this object belongs to
-- AND unpublished members are excluded AND every member spectrum is
-- published, the viewer-scoped recompute is provably identical to the
-- aggregate columns already stored on the object (perf, issue #103).
-- The stored columns come from the deploy-time builder
-- (python/campfire/deploy/objects.py + reconcile), which aggregates ALL
-- member spectra blind to publication status — so the all-published guard is
-- load-bearing: without it, an object carrying a draft/revoked sibling
-- spectrum would display the unpublished grating (and count it in
-- n_spectra/max_snr) while the viewer-scoped grating FILTER (issue #488,
-- objects_matching_grating_filter) correctly excludes it — a filter/display
-- contradiction.
--
-- The guard is TWO probes because this SECURITY INVOKER function runs under
-- whatever row visibility the caller has, and neither probe alone covers
-- both caller classes:
--   * NOT EXISTS unpublished — decisive for owner/service-role/admin
--     callers, who see every row; blind for normal authenticated viewers,
--     whose spectra RLS policy hides draft/revoked rows outright
--     (policies.sql "select_spectra_by_access").
--   * visible-member-spectra COUNT = stored n_spectra — detects rows RLS
--     hides without needing to see them (stored counts everything, so any
--     hidden row makes the visible count fall short); trivially true, and
--     so decisive-by-vacuity, for callers who see every row.
-- Either probe failing yields an empty `stored`, and the UNION ALL's second
-- branch (gated by `NOT EXISTS (SELECT 1 FROM stored)`, a one-time filter)
-- recomputes exactly what this caller may see, published-gated. Restricting
-- the recompute to a superset of the object's programs drops nothing, so
-- `o.programs <@ p_program_slugs` plus the two probes is the
-- "recompute == stored" condition. Partial-access, draft-inclusive, or
-- unpublished-carrying objects fall through to the recompute, preserving
-- the anti-leak scoping (see the header comment and
-- supabase/tests/check_object_aggregate_scoping.sql /
-- check_grating_filter_scoping.sql).
DROP FUNCTION IF EXISTS public.object_scoped_aggregates(INTEGER, TEXT[]);

CREATE OR REPLACE FUNCTION public.object_scoped_aggregates(
  p_object_id INTEGER,
  p_program_slugs TEXT[],
  p_include_unpublished BOOLEAN DEFAULT false
)
RETURNS TABLE(
  programs          TEXT[],
  gratings          TEXT[],
  observations      TEXT[],
  n_targets         INTEGER,
  n_spectra         INTEGER,
  max_snr           DOUBLE PRECISION,
  max_exposure_time DOUBLE PRECISION
)
LANGUAGE sql STABLE
ROWS 1
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.object_scoped_aggregates(INTEGER, TEXT[], BOOLEAN) TO authenticated;
GRANT EXECUTE ON FUNCTION public.object_scoped_aggregates(INTEGER, TEXT[], BOOLEAN) TO service_role;


-- =============================================================================
-- objects_matching_grating_filter
-- =============================================================================
-- Viewer-scoped grating filtering for the object-level catalog RPCs
-- (issue #488).
--
-- The stored objects.gratings array is computed at deploy time across ALL
-- member spectra — blind to publication status and spanning programs the
-- viewer may not access (python/campfire/deploy/objects.py). Filtering on it
-- alone matched objects whose only *visible* spectra carry none of the
-- selected gratings (a PRISM-only row matching an M-grating filter via an
-- unpublished or proprietary sibling spectrum), while the displayed row is
-- scoped via object_scoped_aggregates(). This helper returns the objects.object_id
-- set whose VISIBLE spectra — member targets in p_program_slugs, published
-- unless p_include_unpublished — satisfy the grating selection:
--
--   'any' / 'none': objects with at least one visible spectrum in p_gratings
--                   (callers apply IN for 'any', NOT IN for 'none')
--   'all':          objects whose visible spectra cover every requested grating
--
-- It is set-returning (rather than a per-object boolean) so call sites can
-- materialize it ONCE per RPC call (`v_grating_object_ids := ARRAY(SELECT
-- ...)`) and test candidates with a hashed `o.object_id = ANY(...)` — a per-object
-- boolean probe measured ~2x slower on a 40k-object catalog, and an
-- uncorrelated IN-subplan gets rebuilt per statement (twice in the
-- count+page RPCs). Call sites also keep the stored array as an index-backed
-- pre-filter: the stored array is a superset of every viewer's visible set,
-- so o.gratings &&/@> p_gratings is a NECESSARY condition for 'any'/'all' and
-- NOT o.gratings && p_gratings is a SUFFICIENT condition for 'none'. If the
-- deploy-time builder ever narrows what it aggregates into objects.gratings,
-- that superset invariant breaks and the call-site pre-filters must be
-- revisited.
--
-- plpgsql + force_custom_plan (not LANGUAGE sql) is deliberate: a non-inlined
-- SQL function body is planned with symbolic parameters, which made the
-- planner seq-scan spectra past idx_spectra_grating and pay the 'all'-mode
-- DISTINCT sort in every mode; custom plans with the real argument values
-- pick the index and skip the aggregate for 'any'/'none'.
--
-- Never returns NULL rows (callers rely on this: NOT (id = ANY(set)) must
-- never go three-valued NULL). Like object_scoped_aggregates: p_program_slugs
-- must already be access-checked by the caller — it is the access gate, not
-- RLS.
CREATE OR REPLACE FUNCTION public.objects_matching_grating_filter(
  p_gratings TEXT[],
  p_gratings_mode TEXT,
  p_program_slugs TEXT[],
  p_include_unpublished BOOLEAN DEFAULT false
)
RETURNS SETOF INTEGER
LANGUAGE plpgsql STABLE
SET plan_cache_mode = 'force_custom_plan'
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.objects_matching_grating_filter(TEXT[], TEXT, TEXT[], BOOLEAN) TO authenticated;
GRANT EXECUTE ON FUNCTION public.objects_matching_grating_filter(TEXT[], TEXT, TEXT[], BOOLEAN) TO service_role;


-- =============================================================================
-- Emission-line catalog helpers (lines)
-- =============================================================================

-- line_fit_stale_redshift: the ONE definition of "the object's inspected
-- redshift moved since this fit was made" — its version, quality or value
-- differs from the provenance the fit row recorded. Used by the
-- line_fits_status view and by the filter helpers below, so a
-- filtered catalog list and the staleness ledger cannot disagree. Callers
-- guard the "no object" case (o.object_id IS NULL) themselves. IMMUTABLE SQL so the
-- planner inlines it.
CREATE OR REPLACE FUNCTION public.line_fit_stale_redshift(
  p_object_version INTEGER,
  p_object_quality INTEGER,
  p_object_redshift DOUBLE PRECISION,
  p_fit_object_version INTEGER,
  p_fit_z_quality INTEGER,
  p_fit_z_used DOUBLE PRECISION
)
RETURNS BOOLEAN
LANGUAGE sql IMMUTABLE
AS $$
  SELECT p_object_version IS DISTINCT FROM p_fit_object_version
      OR p_object_quality IS DISTINCT FROM p_fit_z_quality
      OR p_object_redshift IS NULL
      OR abs(p_object_redshift - p_fit_z_used) > 1e-5;
$$;

GRANT EXECUTE ON FUNCTION public.line_fit_stale_redshift(INTEGER, INTEGER, DOUBLE PRECISION, INTEGER, INTEGER, DOUBLE PRECISION) TO authenticated;
GRANT EXECUTE ON FUNCTION public.line_fit_stale_redshift(INTEGER, INTEGER, DOUBLE PRECISION, INTEGER, INTEGER, DOUBLE PRECISION) TO service_role;

-- line_fit_stale_spectrum: the ONE definition of "the spectrum this fit was
-- made from has changed since". When both the live spectrum and the fit carry a science hash the
-- science hash decides: a redeploy that only rewrote volatile header cards
-- (CMPFRTIM, the DR stamp) moves file_hash but not science_hash and must not
-- read as stale. When either side lacks one (rows that predate P0b, products
-- fitted before linefit wrote SCIHASH) the whole-file pair decides, as before.
-- Both sides are 'sha256:<hex>'; the scheme is stripped defensively so a bare
-- digest from an older product still compares. Used by the
-- line_fits_status view and get_line_fits_for_sync, so the ledger
-- and the mirrored record cannot disagree. IMMUTABLE SQL so the planner
-- inlines it.
CREATE OR REPLACE FUNCTION public.line_fit_stale_spectrum(
  p_file_hash TEXT,
  p_science_hash TEXT,
  p_fit_spectrum_hash TEXT,
  p_fit_science_hash TEXT
)
RETURNS BOOLEAN
LANGUAGE sql IMMUTABLE
AS $$
  SELECT CASE
    WHEN p_science_hash IS NOT NULL AND p_fit_science_hash IS NOT NULL THEN
      regexp_replace(p_science_hash, '^sha256:', '')
        IS DISTINCT FROM regexp_replace(p_fit_science_hash, '^sha256:', '')
    ELSE
      regexp_replace(p_file_hash, '^sha256:', '')
        IS DISTINCT FROM regexp_replace(p_fit_spectrum_hash, '^sha256:', '')
  END;
$$;

GRANT EXECUTE ON FUNCTION public.line_fit_stale_spectrum(TEXT, TEXT, TEXT, TEXT) TO authenticated;
GRANT EXECUTE ON FUNCTION public.line_fit_stale_spectrum(TEXT, TEXT, TEXT, TEXT) TO service_role;
-- catalog.line_fits calls it, and a view checks EXECUTE as the caller
GRANT EXECUTE ON FUNCTION public.line_fit_stale_spectrum(TEXT, TEXT, TEXT, TEXT) TO campfire_reader;


-- =============================================================================
-- Emission-line catalog helpers (lines)
-- =============================================================================

-- object_line_values: for catalog line p_line, one row per caller-visible
-- object whose BEST S/N in that line — the max over its visible member
-- spectra — lies in [p_snr_min, p_snr_max] (NULL bound = open): (object_id,
-- snr), where snr is exactly the aggregate the window was tested against.
-- ONE set, built by ONE scan per statement, that the catalog RPCs read twice:
-- objects_matching_line_filter (below) is its id projection, materialized
-- once per call into an INTEGER[] and probed with o.object_id = ANY(...) like the
-- grating / observation sets (#488 / #491), and a `LEFT JOIN
-- public.object_line_values(...) lv ON lv.object_id = o.object_id` supplies the
-- 'Line S/N' column and the line_snr sort key as a hash join. The emission
-- line analogue of object_band_values: same contract, same two gates.
--
-- Max semantics, like the objects list's max_snr filter: a bound is tested
-- in HAVING against one number per object, so a row can never show a "Line
-- S/N" outside the range that admitted it. No bound is pushed into WHERE on
-- purpose (`snr >= lo` per row would be exact for max(snr), `snr <= hi`
-- would not, and the line equality already narrows the scan to one line's
-- slice, which is where the cost is). Only spectra in the viewer's accessible
-- programs count (a proprietary program's detection must not surface an
-- object the viewer sees through another program), and unpublished spectra
-- count only for admins asking for them. p_include_stale = false (the
-- default) drops fits whose inspected redshift has moved since the fit — the
-- catalog's answer to "CIII] detections" should not quote fluxes measured at
-- a redshift nobody believes any more.
--
-- Plan shape (#619). The first shipped version was a plain five-way join
-- that timed out in production (37 s for CIII1908 at S/N >= 5: 4 048 line
-- rows, 118 objects). Two planner traps, both independent of RLS:
--   * line_fit_stale_redshift(o.*, f.*) is a join clause between the fit and
--     the object with no equality key, and the planner took it as the FIRST
--     join: every fit in the viewer's programs against every visible object
--     (5 165 x 27 618 = 1.4e8 rows removed by join filter) before the line
--     slice was even consulted.
--   * joins through the UNION ALL views this once read (live and frozen
--     rows) carried no column statistics, so the planner estimated lines x fits at
--     87 500 rows (actual 1 052) and 1e9 for the whole chain, and chose merge
--     joins over full scans of the spectra / targets / objects arms.
-- So the shape is pinned instead of estimated: the line slice is the driver
-- (one range scan on idx_lines_line_snr), and every other table is
-- reached through a LATERAL `... LIMIT 1` lookup on a key that is unique in
-- both the live and the frozen arm (line_fits.spectrum_id; the
-- spectra primary key; targets.target_name; the objects primary key; the dr_*
-- twins add the tag, which the view fixes), which the planner can neither
-- flatten nor reorder: line -> fit -> spectrum -> target -> object, four index
-- probes per line row (55 ms on the same data). The staleness test is
-- evaluated on the joined row, once the object is known. Keep the LIMIT 1s:
-- without them the LATERAL subqueries are pulled up into ordinary joins and
-- both traps return.
--
-- SECURITY DEFINER, like object_band_values and for the same reason: read
-- under RLS, every lines and line_fits row re-ran its
-- policy (an EXISTS on the parent spectrum, planned as a hashed sub-plan that
-- seq-scans all 81 k spectra once per statement), a 100 ms floor paid twice
-- per list call (filter + values): 230 ms vs 55 ms for the same pinned shape.
--
-- Scope: TWO gates, because the RPCs reach this function under two identities.
--   * p_program_slugs / p_include_unpublished — the caller's already
--     access-checked slug array and the admin opt-in for unpublished spectra,
--     what every catalog RPC already applies to its own objects predicate.
--     This is THE gate for the /api/v1 bearer routes, which authorize the
--     user in the web layer and call the RPCs through the service-role client
--     with these arguments: under that JWT auth.uid() is NULL,
--     accessible_program_slugs() is the public set and is_admin() is false,
--     so a helper that recomputed visibility from the JWT would strip
--     private-program detections from an authorized API user's filter.
--   * The select_spectra_by_access and select_objects_by_access predicates
--     (policies.sql), applied to every caller except the service role
--     (auth.role() = 'service_role', the JWT role claim, the same test the
--     deploy-side RPCs use): the web's cookie session, and a viewer calling
--     the function directly over PostgREST. Defense in depth for the direct
--     call: a viewer passing slugs they do not hold, or
--     p_include_unpublished = true, still gets only the spectra and objects
--     the policies would show them. Copied verbatim; keep them in step
--     (supabase/tests/check_line_filter_scoping.sql guards both gates). The
--     lines / line_fits policies are "iff the parent
--     spectrum is visible", which the spectra copy IS; the targets policy is
--     implied by it (program_slug and observation are copies of the target's
--     columns, and a target with a visible published spectrum has
--     has_published_spectrum, while the admin / draft-seeing-link cases pass
--     both the same way). Keyed on the role claim, not on auth.uid() IS NULL:
--     an `authenticated` request with no subject must still be policy-gated,
--     and a direct database session (guards, migrations) is simply treated
--     as a viewer.
-- Either way the RPCs intersect the result with their own scoped object set,
-- so this can narrow what a caller sees and never widen it. Set search_path
-- is the usual SECURITY DEFINER hygiene.
--
-- p_line NULL yields no rows without touching the table: the RPCs join the
-- function unconditionally and read NULL line_snr when no line filter is
-- active.
CREATE OR REPLACE FUNCTION public.object_line_values(
  p_line TEXT,
  p_snr_min DOUBLE PRECISION,
  p_snr_max DOUBLE PRECISION,
  p_include_stale BOOLEAN,
  p_program_slugs TEXT[],
  p_include_unpublished BOOLEAN DEFAULT false
)
RETURNS TABLE (object_id INTEGER, snr DOUBLE PRECISION)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public
ROWS 2000
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.object_line_values(TEXT, DOUBLE PRECISION, DOUBLE PRECISION, BOOLEAN, TEXT[], BOOLEAN) TO authenticated;
GRANT EXECUTE ON FUNCTION public.object_line_values(TEXT, DOUBLE PRECISION, DOUBLE PRECISION, BOOLEAN, TEXT[], BOOLEAN) TO service_role;


-- objects_matching_line_filter: the id projection of object_line_values, the
-- shape every catalog RPC materializes once per call into an INTEGER[] and
-- probes with o.object_id = ANY(...). Only ever intersected with the caller's
-- already access-scoped object set, so it can narrow what a viewer sees and
-- never widen it; the gates inside object_line_values make a direct call
-- equally safe. SECURITY INVOKER and a single SELECT, so it inlines.
CREATE OR REPLACE FUNCTION public.objects_matching_line_filter(
  p_line TEXT,
  p_snr_min DOUBLE PRECISION,
  p_snr_max DOUBLE PRECISION,
  p_include_stale BOOLEAN,
  p_program_slugs TEXT[],
  p_include_unpublished BOOLEAN DEFAULT false
)
RETURNS SETOF INTEGER
LANGUAGE sql STABLE
AS $$
  SELECT v.object_id
  FROM public.object_line_values(p_line, p_snr_min, p_snr_max, p_include_stale,
                                 p_program_slugs, p_include_unpublished) v;
$$;

GRANT EXECUTE ON FUNCTION public.objects_matching_line_filter(TEXT, DOUBLE PRECISION, DOUBLE PRECISION, BOOLEAN, TEXT[], BOOLEAN) TO authenticated;
GRANT EXECUTE ON FUNCTION public.objects_matching_line_filter(TEXT, DOUBLE PRECISION, DOUBLE PRECISION, BOOLEAN, TEXT[], BOOLEAN) TO service_role;


-- spectra_matching_line_filter: the per-spectrum analogue (spectra.spectrum_id set).
-- Program access and publication are the spectra RPC's own predicates; only
-- the line, the S/N bounds and the staleness rule live here. A spectrum whose
-- target has no parent object cannot be stale (nothing to be stale against).
CREATE OR REPLACE FUNCTION public.spectra_matching_line_filter(
  p_line TEXT,
  p_snr_min DOUBLE PRECISION,
  p_snr_max DOUBLE PRECISION,
  p_include_stale BOOLEAN
)
RETURNS SETOF INTEGER
LANGUAGE sql STABLE
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.spectra_matching_line_filter(TEXT, DOUBLE PRECISION, DOUBLE PRECISION, BOOLEAN) TO authenticated;
GRANT EXECUTE ON FUNCTION public.spectra_matching_line_filter(TEXT, DOUBLE PRECISION, DOUBLE PRECISION, BOOLEAN) TO service_role;


-- object_line_snr: one object's S/N in catalog line p_line — exactly the
-- value object_line_values reports for it (NULL when the object has no
-- visible, non-stale measurement of the line). A single-object lookup for
-- guards and ad-hoc queries: it scans the line's slice once per call, so the
-- catalog RPCs no longer call it per candidate row — they LEFT JOIN
-- object_line_values once per statement instead (#619).
CREATE OR REPLACE FUNCTION public.object_line_snr(
  p_object_id INTEGER,
  p_line TEXT,
  p_include_stale BOOLEAN,
  p_program_slugs TEXT[],
  p_include_unpublished BOOLEAN DEFAULT false
)
RETURNS DOUBLE PRECISION
LANGUAGE sql STABLE
AS $$
  SELECT v.snr
  FROM public.object_line_values(p_line, NULL, NULL, p_include_stale,
                                 p_program_slugs, p_include_unpublished) v
  WHERE v.object_id = p_object_id;
$$;

GRANT EXECUTE ON FUNCTION public.object_line_snr(INTEGER, TEXT, BOOLEAN, TEXT[], BOOLEAN) TO authenticated;
GRANT EXECUTE ON FUNCTION public.object_line_snr(INTEGER, TEXT, BOOLEAN, TEXT[], BOOLEAN) TO service_role;


-- =============================================================================
-- Photometry band catalog helpers (photometry)
-- =============================================================================

-- object_band_values: for catalog band p_band, one row per caller-visible
-- object whose photometry lies in the requested magnitude and/or S/N window:
-- (object_id, mag, snr), where mag / snr are the per-quantity aggregates the
-- window was tested against. ONE set, built by ONE scan per statement, that
-- the catalog RPCs read twice: objects_matching_band_filter (below) is its id
-- projection, materialized once per call into an INTEGER[] and probed with
-- o.object_id = ANY(...) like the grating / observation / line sets (#488 / #491),
-- and a `LEFT JOIN public.object_band_values(...) bv ON bv.object_id = o.object_id`
-- supplies the 'Mag' / 'Band S/N' columns and the band_mag / band_snr sort
-- keys as a hash join. The photometry analogue of objects_matching_line_filter
-- + object_line_snr, folded into one function.
--
-- SECURITY DEFINER, deliberately. The first shipped version (a SECURITY
-- INVOKER filter plus per-row object_band_mag / object_band_snr probes) timed
-- out in production: under RLS every photometry row the scan
-- touched re-ran the derived table's policy, a correlated EXISTS on the parent
-- cross-match whose own policy is a correlated EXISTS on objects, so one
-- band-filtered list call cost ~30k nested subplans (0.6-3.5 s on a 990k-row
-- copy of the table) before the per-row probes that sorting on the band added
-- on top (2.9 s more, one probe per candidate row). Bypassing RLS and
-- enforcing the caller's scope with one hash join to objects is 10-50x
-- cheaper (70 ms for the filter, 105 ms for the values of every visible
-- object).
--
-- Scope: TWO gates, because the RPCs reach this function under two identities.
--   * p_program_slugs / p_include_unpublished — the caller's already
--     access-checked slug array and the admin opt-in for unpublished objects,
--     exactly what objects_matching_line_filter takes and what every catalog
--     RPC already applies to its own objects predicate. This is THE gate for
--     the /api/v1 bearer routes, which authorize the user in the web layer and
--     call the RPCs through the service-role client with these arguments:
--     under that JWT auth.uid() is NULL, accessible_program_slugs() is the
--     public set and is_admin() is false, so a helper that recomputed
--     visibility from the JWT would strip private-program objects from an
--     authorized API user's band filter (Codex review on #567).
--   * The select_objects_by_access predicate (policies.sql), applied to every
--     caller except the service role (auth.role() = 'service_role', the JWT
--     role claim, the same test the deploy-side RPCs use): the web's cookie
--     session, and a viewer calling the function directly over PostgREST.
--     Defense in depth for the direct call: a viewer passing slugs they do
--     not hold still gets only what the policy would show them. Copied
--     verbatim; keep the two in step. The service role already bypasses RLS
--     everywhere, so for it the explicit arguments decide. Keyed on the role
--     claim, not on auth.uid() IS NULL: an `authenticated` request with no
--     subject must still be policy-gated, and a direct database session
--     (guards, migrations) is simply treated as a viewer.
-- Either way the RPCs intersect the result with their own scoped object set,
-- so this can narrow what a caller sees and never widen it. The objects join
-- is on the object primary key, so a cross-match whose object_id is still
-- NULL (before the post-rebuild FK refresh) is absent, as it is from every
-- viewer's photometry anyway. Set search_path is the usual SECURITY DEFINER
-- hygiene.
--
-- An object with two cross-matches in the same band, the transient state
-- while a field carries a new catalog release beside the old one before
-- `campfire deploy photometry --supersede` retires it, is reduced per
-- quantity: min(mag) (the brightest measurement) and max(snr) (the best).
-- The window is tested in HAVING against exactly those aggregates, and the
-- same aggregates are what the row carries, so the line filter's invariant
-- holds column by column: a row can never show a value outside the window
-- that admitted it. No bound is pushed into WHERE on purpose: a row-level
-- `mag <= hi` is exact for min(mag) but drops the sibling row that carries
-- the object's max(snr), and the band equality already narrows the scan to
-- one band's slice, which is where the cost is. A band with no magnitude
-- (non-positive flux, a non-detection) has min(mag) NULL, so a magnitude
-- window excludes it; select on S/N to reach that population.
--
-- p_band NULL yields no rows without touching the table: the RPCs join the
-- function unconditionally and read NULL band_mag / band_snr when no band
-- filter is active.
CREATE OR REPLACE FUNCTION public.object_band_values(
  p_band TEXT,
  p_mag_min DOUBLE PRECISION,
  p_mag_max DOUBLE PRECISION,
  p_snr_min DOUBLE PRECISION,
  p_snr_max DOUBLE PRECISION,
  p_program_slugs TEXT[],
  p_include_unpublished BOOLEAN DEFAULT false
)
RETURNS TABLE (object_id INTEGER, mag DOUBLE PRECISION, snr DOUBLE PRECISION)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public
ROWS 20000
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.object_band_values(TEXT, DOUBLE PRECISION, DOUBLE PRECISION, DOUBLE PRECISION, DOUBLE PRECISION, TEXT[], BOOLEAN) TO authenticated;
GRANT EXECUTE ON FUNCTION public.object_band_values(TEXT, DOUBLE PRECISION, DOUBLE PRECISION, DOUBLE PRECISION, DOUBLE PRECISION, TEXT[], BOOLEAN) TO service_role;


-- objects_matching_band_filter: the id projection of object_band_values, the
-- shape every catalog RPC materializes once per call into an INTEGER[] and
-- probes with o.object_id = ANY(...). Only ever intersected with the caller's
-- already access-scoped object set, so it can narrow what a viewer sees and
-- never widen it; the gates inside object_band_values make a direct call
-- equally safe. SECURITY INVOKER and a single SELECT, so it inlines.
CREATE OR REPLACE FUNCTION public.objects_matching_band_filter(
  p_band TEXT,
  p_mag_min DOUBLE PRECISION,
  p_mag_max DOUBLE PRECISION,
  p_snr_min DOUBLE PRECISION,
  p_snr_max DOUBLE PRECISION,
  p_program_slugs TEXT[],
  p_include_unpublished BOOLEAN DEFAULT false
)
RETURNS SETOF INTEGER
LANGUAGE sql STABLE
AS $$
  SELECT v.object_id
  FROM public.object_band_values(p_band, p_mag_min, p_mag_max, p_snr_min, p_snr_max,
                                 p_program_slugs, p_include_unpublished) v;
$$;

GRANT EXECUTE ON FUNCTION public.objects_matching_band_filter(TEXT, DOUBLE PRECISION, DOUBLE PRECISION, DOUBLE PRECISION, DOUBLE PRECISION, TEXT[], BOOLEAN) TO authenticated;
GRANT EXECUTE ON FUNCTION public.objects_matching_band_filter(TEXT, DOUBLE PRECISION, DOUBLE PRECISION, DOUBLE PRECISION, DOUBLE PRECISION, TEXT[], BOOLEAN) TO service_role;

-- object_line_columns / object_band_columns (Catalog Read Model phase 3c,
-- #660): the Line S/N and Mag columns for SEVERAL lines / bands at once. The
-- asked keys come as a JSON map, each with the window that admitted the row
-- (`{"Halpha": {"snr_min": 3}}`, `{"f444w": {"mag_max": 27}}`; an empty
-- object is "any"), tested on the same aggregates the single-column helpers
-- test (max S/N over the object's fits of the line; min magnitude and max S/N
-- over its matches in the band, which may come from different rows), so a
-- column shows exactly the pair the filter admitted and never a value
-- outside its window (the invariant of object_line_values /
-- object_band_values, kept per key). One row per object
-- with a JSON map keyed by line / band, so the list RPCs join it once (hash
-- join) and carry the map in the row; a sort key 'line_snr:<line>' reads one
-- entry. Display only: nothing filters on these. The gates are
-- object_line_values' / object_band_values' verbatim (SECURITY DEFINER for the
-- same reason). A NULL or non-object map yields no rows without touching the
-- table.
CREATE OR REPLACE FUNCTION public.object_line_columns(
  p_lines JSONB,
  p_include_stale BOOLEAN,
  p_program_slugs TEXT[],
  p_include_unpublished BOOLEAN DEFAULT false
)
RETURNS TABLE (object_id INTEGER, line_columns JSONB)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public
ROWS 2000
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.object_line_columns(JSONB, BOOLEAN, TEXT[], BOOLEAN) TO authenticated;
GRANT EXECUTE ON FUNCTION public.object_line_columns(JSONB, BOOLEAN, TEXT[], BOOLEAN) TO service_role;
REVOKE ALL ON FUNCTION public.object_line_columns(JSONB, BOOLEAN, TEXT[], BOOLEAN) FROM PUBLIC, anon;

CREATE OR REPLACE FUNCTION public.object_band_columns(
  p_bands JSONB,
  p_program_slugs TEXT[],
  p_include_unpublished BOOLEAN DEFAULT false
)
RETURNS TABLE (object_id INTEGER, band_columns JSONB)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public
ROWS 20000
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.object_band_columns(JSONB, TEXT[], BOOLEAN) TO authenticated;
GRANT EXECUTE ON FUNCTION public.object_band_columns(JSONB, TEXT[], BOOLEAN) TO service_role;
REVOKE ALL ON FUNCTION public.object_band_columns(JSONB, TEXT[], BOOLEAN) FROM PUBLIC, anon;

-- The sort keys 'line_snr:<line>' / 'band_mag:<band>' / 'band_snr:<band>'
-- (phase 3c): the key after the colon, when the prefix is one of the three
-- and the key is among the asked columns; NULL otherwise.
CREATE OR REPLACE FUNCTION public.measurement_sort_key(p_sort_column TEXT, p_line_columns JSONB, p_band_columns JSONB)
RETURNS TEXT
LANGUAGE sql IMMUTABLE PARALLEL SAFE
AS $$
  SELECT CASE
    WHEN p_sort_column LIKE 'line_snr:%' AND jsonb_typeof(p_line_columns) = 'object' AND p_line_columns ? split_part(p_sort_column, ':', 2) THEN split_part(p_sort_column, ':', 2)
    WHEN (p_sort_column LIKE 'band_mag:%' OR p_sort_column LIKE 'band_snr:%') AND jsonb_typeof(p_band_columns) = 'object' AND p_band_columns ? split_part(p_sort_column, ':', 2) THEN split_part(p_sort_column, ':', 2)
  END;
$$;

REVOKE ALL ON FUNCTION public.measurement_sort_key(TEXT, JSONB, JSONB) FROM PUBLIC, anon;



-- =============================================================================
-- objects_matching_observation_filter
-- =============================================================================
-- Viewer-scoped observation filtering for the object-level catalog RPCs
-- (issue #491 — same root cause as #488, on the observations axis).
--
-- The stored objects.observations array is computed at deploy time across ALL
-- member targets — blind to publication status and spanning programs the
-- viewer may not access (python/campfire/deploy/objects.py). Filtering on it
-- alone matched objects whose only member in a selected observation is
-- invisible to the viewer (proprietary program, or draft-only member), while
-- the displayed row — scoped via object_scoped_aggregates() — hides that
-- observation. This helper returns the objects.object_id set with at least one
-- VISIBLE member target in p_observations: member targets in
-- p_program_slugs, contributing a published spectrum unless
-- p_include_unpublished — the same member gate as object_scoped_aggregates
-- (observations live on targets, so no spectra join is needed; the
-- denormalized targets.has_published_spectrum is the publication gate).
-- Observations only need 'any' semantics — there is no mode parameter.
--
-- It is set-returning (rather than a per-object boolean) so call sites can
-- materialize it ONCE per RPC call (`v_observation_object_ids := ARRAY(SELECT
-- ...)`) and test candidates with a hashed `o.object_id = ANY(...)`. Call sites also
-- keep the stored array as an index-backed pre-filter: the stored array is a
-- superset of every viewer's visible set, so o.observations && p_observations
-- is a NECESSARY condition. If the deploy-time builder ever narrows what it
-- aggregates into objects.observations, that superset invariant breaks and
-- the call-site pre-filters must be revisited.
--
-- plpgsql + force_custom_plan for the same reason as
-- objects_matching_grating_filter: custom plans with the real argument values
-- pick idx_targets_observation instead of planning symbolically.
--
-- Never returns NULL rows (t.object_id IS NOT NULL). Like
-- object_scoped_aggregates: p_program_slugs must already be access-checked by
-- the caller — it is the access gate, not RLS. Callers pass the full
-- accessible p_program_slugs (not the p_filter_programs-narrowed set) to stay
-- consistent with what the returned rows display.
CREATE OR REPLACE FUNCTION public.objects_matching_observation_filter(
  p_observations TEXT[],
  p_program_slugs TEXT[],
  p_include_unpublished BOOLEAN DEFAULT false
)
RETURNS SETOF INTEGER
LANGUAGE plpgsql STABLE
SET plan_cache_mode = 'force_custom_plan'
AS $$
BEGIN
  RETURN QUERY
  SELECT DISTINCT t.object_id
  FROM public.targets t
  WHERE t.object_id IS NOT NULL
    AND t.program_slug = ANY(p_program_slugs)
    AND (p_include_unpublished OR t.has_published_spectrum)
    AND t.observation = ANY(p_observations);
END;
$$;

GRANT EXECUTE ON FUNCTION public.objects_matching_observation_filter(TEXT[], TEXT[], BOOLEAN) TO authenticated;
GRANT EXECUTE ON FUNCTION public.objects_matching_observation_filter(TEXT[], TEXT[], BOOLEAN) TO service_role;


-- =============================================================================
-- Device Code Auth
-- =============================================================================

CREATE OR REPLACE FUNCTION public.authorize_device_code(p_user_code text, p_user_id uuid)
RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER
AS $$
DECLARE
  updated_rows INTEGER;
BEGIN
  -- A JWT-bearing caller can only authorize a code for THEMSELVES: p_user_id
  -- is caller-supplied and this function is EXECUTEable by `authenticated`, so
  -- without the binding a session could mint an API credential for an
  -- arbitrary user id. Service-role callers (the web routes) pass through.
  IF (SELECT auth.role()) <> 'service_role'
     AND (auth.uid() IS NULL OR p_user_id IS DISTINCT FROM auth.uid()) THEN
    RETURN false;
  END IF;

  -- Share links (docs/design-public-mirror.md §5.5): a link account must never
  -- mint a durable API credential. Its cookie session is scoped by RLS, but a
  -- device-flow token would outlive revocation and be honoured by API-layer
  -- authorization paths. Fail closed at the source of the grant.
  IF EXISTS (
    SELECT 1 FROM public.user_profiles up
    WHERE up.user_id = p_user_id AND up.is_link_account
  ) THEN
    RETURN false;
  END IF;

  UPDATE device_codes
  SET
    status = 'authorized',
    user_id = p_user_id,
    authorized_at = NOW()
  WHERE
    user_code = p_user_code
    AND status = 'pending'
    AND expires_at > NOW();

  GET DIAGNOSTICS updated_rows = ROW_COUNT;
  RETURN updated_rows > 0;
END;
$$;

GRANT ALL ON FUNCTION public.authorize_device_code(text, uuid) TO anon;
GRANT ALL ON FUNCTION public.authorize_device_code(text, uuid) TO authenticated;
GRANT ALL ON FUNCTION public.authorize_device_code(text, uuid) TO service_role;

CREATE OR REPLACE FUNCTION public.check_device_code_status(p_device_code text)
RETURNS TABLE(status text, user_id uuid, is_expired boolean)
LANGUAGE plpgsql SECURITY DEFINER
AS $$
BEGIN
  RETURN QUERY
  SELECT
    dc.status,
    dc.user_id,
    (dc.expires_at < NOW())::BOOLEAN AS is_expired
  FROM device_codes dc
  WHERE dc.device_code = p_device_code;
END;
$$;

GRANT ALL ON FUNCTION public.check_device_code_status(text) TO anon;
GRANT ALL ON FUNCTION public.check_device_code_status(text) TO authenticated;
GRANT ALL ON FUNCTION public.check_device_code_status(text) TO service_role;




-- =============================================================================
-- Access Code Redemption
-- =============================================================================

-- Redeems an access code for the calling user in a single transaction.
-- SECURITY DEFINER so codes never need to be readable by non-admins (the
-- access_codes SELECT policy is admin-only); the row lock (FOR UPDATE) makes
-- the max_uses check + use_count increment atomic under concurrent redemptions.
-- Returns a jsonb object whose 'status' key the API route maps to HTTP codes.
CREATE OR REPLACE FUNCTION public.redeem_access_code(p_code text)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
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
$$;

REVOKE ALL ON FUNCTION public.redeem_access_code(text) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.redeem_access_code(text) FROM anon;
GRANT EXECUTE ON FUNCTION public.redeem_access_code(text) TO authenticated;
GRANT EXECUTE ON FUNCTION public.redeem_access_code(text) TO service_role;




-- =============================================================================
-- get_objects_for_sync
-- (lightweight bulk fetch for Python client objects catalog sync)
-- =============================================================================

DROP FUNCTION IF EXISTS public.get_objects_for_sync(TEXT[], UUID, TIMESTAMPTZ, INTEGER, INTEGER, BOOLEAN);
DROP FUNCTION IF EXISTS public.get_objects_for_sync(TEXT[], UUID, TIMESTAMPTZ, INTEGER, INTEGER, BOOLEAN, BOOLEAN);
-- T2-F follow-up (#511): the p_offset signature, retained through the #536
-- rollout, is dropped now that no deployed route sends it.
DROP FUNCTION IF EXISTS public.get_objects_for_sync(TEXT[], UUID, TIMESTAMPTZ, INTEGER, INTEGER, BOOLEAN, BOOLEAN, TEXT);

-- Tombstones: RETURNS gained deleted_ids, so the same-signature function is
-- dropped before CREATE (a return-type change is not a CREATE OR REPLACE).
DROP FUNCTION IF EXISTS public.get_objects_for_sync(TEXT[], UUID, TIMESTAMPTZ, INTEGER, BOOLEAN, BOOLEAN, TEXT);

-- Sync snapshot extras walk: gained p_filter_program_slugs (a new signature,
-- so the previous one is dropped before CREATE).
DROP FUNCTION IF EXISTS public.get_objects_for_sync(TEXT[], UUID, TIMESTAMPTZ, INTEGER, BOOLEAN, BOOLEAN, TEXT, TEXT[]);

CREATE OR REPLACE FUNCTION public.get_objects_for_sync(
  p_program_slugs TEXT[],
  p_user_id UUID DEFAULT NULL,
  p_updated_since TIMESTAMPTZ DEFAULT NULL,
  p_limit INTEGER DEFAULT 1000,
  p_include_counts BOOLEAN DEFAULT TRUE,
  p_include_unpublished BOOLEAN DEFAULT false,
  -- Keyset cursor (#103): the object_name of the last row of the previous page.
  -- When non-NULL the scan seeks straight to the next name via the
  -- objects_object_id_key UNIQUE btree, so each page costs O(log N + limit).
  -- Keyset is the only pagination (T2-F, #511): OFFSET is refused at the
  -- route (client floor 0.5.0) and p_offset is gone from the signature.
  p_after_object_name TEXT DEFAULT NULL,
  -- Sync snapshot extras walk: when set, return only the objects a
  -- public-scope snapshot cannot carry for this caller -- objects touching
  -- these (the caller's non-snapshot) programs, whose scoped aggregates the
  -- snapshot computed over public programs alone, plus members of the
  -- caller's own or shared non-public lists, whose `lists` field the
  -- snapshot lacks. Everything in the payload stays scoped to the full
  -- p_program_slugs; this only narrows which objects are walked.
  p_filter_program_slugs TEXT[] DEFAULT NULL
)
RETURNS TABLE(objects JSONB, total_count BIGINT, total_accessible_count BIGINT,
              deleted_ids INTEGER[])
LANGUAGE plpgsql STABLE
SET plan_cache_mode = 'force_custom_plan'
-- Statement-timeout backstop for the five /sync/* RPCs (this one,
-- get_spectra_for_sync, get_photometry_for_sync, get_storage_objects_for_sync,
-- get_line_fits_for_sync). T2-F (#536) dropped it as an OFFSET-era relic, but
-- it never only covered deep OFFSET pages: the first page of every stream
-- still runs catalog-wide COUNTs, and `campfire sync` fires all five first
-- pages concurrently. The routes call these as service_role, which has no
-- timeout of its own and inherits authenticator's 8 s, so on a busy or small
-- instance the counts were cancelled mid-sync ("canceling statement due to
-- statement timeout" on /sync/spectra). Keyset pages themselves stay cheap;
-- this only stops a slow first page from killing the whole sync.
SET statement_timeout = '120s'
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.get_objects_for_sync(TEXT[], UUID, TIMESTAMPTZ, INTEGER, BOOLEAN, BOOLEAN, TEXT, TEXT[]) TO authenticated;
GRANT EXECUTE ON FUNCTION public.get_objects_for_sync(TEXT[], UUID, TIMESTAMPTZ, INTEGER, BOOLEAN, BOOLEAN, TEXT, TEXT[]) TO service_role;


-- =============================================================================
-- sync_snapshot_begin
-- (opens a nightly sync catalog snapshot build; /api/cron/sync-snapshot)
-- =============================================================================
-- Inserts the `building` row with the public programs the snapshot is built
-- for and its `started_at` watermark: the client's catch-up cursor after
-- loading the snapshot (`updated_at > started_at`), so every row the walk may
-- have read in an old state must have an updated_at after it.
--
-- now() alone is not that. Writers stamp updated_at with THEIR transaction's
-- start time, so a write whose transaction began before the build and
-- committed after the builder read its page is absent from the snapshot yet
-- has updated_at <= now(), and the catch-up would never return it. The
-- watermark is therefore the start of the oldest transaction still open
-- (read from pg_stat_activity, hence SECURITY DEFINER: postgres holds
-- pg_read_all_stats), minus a margin for transactions that start in the
-- instant between this read and the first page. A wider catch-up window only
-- re-sends rows the client already holds.
--
-- One build at a time: idx_sync_snapshots_one_building allows a single
-- `building` row, so a second concurrent call fails with unique_violation
-- (the cron route answers 409). A build still `building` 15 minutes after it
-- was created (by wall clock, created_at -- never the backdated started_at)
-- died without marking itself failed and is retired here first, so it cannot
-- block every later build.
CREATE OR REPLACE FUNCTION public.sync_snapshot_begin(p_format_version INTEGER)
RETURNS SETOF public.sync_snapshots
LANGUAGE sql
SECURITY DEFINER
SET search_path = public, pg_catalog
AS $$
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
$$;

REVOKE ALL ON FUNCTION public.sync_snapshot_begin(INTEGER) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.sync_snapshot_begin(INTEGER) FROM anon;
REVOKE ALL ON FUNCTION public.sync_snapshot_begin(INTEGER) FROM authenticated;
GRANT EXECUTE ON FUNCTION public.sync_snapshot_begin(INTEGER) TO service_role;


-- =============================================================================
-- get_sync_deletions
-- (hard deletes since a sync snapshot's watermark; /api/v1/sync/deletions)
-- =============================================================================
-- The ids hard-deleted from each synced table after p_since, per stream,
-- minus any id that exists again now (a row re-created under the same id is
-- live, and the catch-up walk already brought it). Deliberately unscoped:
-- only integer ids travel, and an id the client never mirrored deletes
-- nothing -- the same contract as the sync RPCs' deleted_ids tombstones.
-- Service-role only.
CREATE OR REPLACE FUNCTION public.get_sync_deletions(p_since TIMESTAMPTZ)
RETURNS TABLE(stream TEXT, row_ids BIGINT[])
LANGUAGE sql STABLE
SET search_path = public, pg_catalog
AS $$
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
$$;

REVOKE ALL ON FUNCTION public.get_sync_deletions(TIMESTAMPTZ) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.get_sync_deletions(TIMESTAMPTZ) FROM anon;
REVOKE ALL ON FUNCTION public.get_sync_deletions(TIMESTAMPTZ) FROM authenticated;
GRANT EXECUTE ON FUNCTION public.get_sync_deletions(TIMESTAMPTZ) TO service_role;


-- =============================================================================
-- get_spectra_for_sync
-- (bulk fetch of per-spectrum download-relevant metadata for the Python
-- client; complements get_objects_for_sync which carries display-level
-- spectra fields only)
-- =============================================================================

DROP FUNCTION IF EXISTS public.get_spectra_for_sync(TEXT[], UUID, TIMESTAMPTZ, INTEGER, INTEGER, BOOLEAN);
DROP FUNCTION IF EXISTS public.get_spectra_for_sync(TEXT[], UUID, TIMESTAMPTZ, INTEGER, INTEGER, BOOLEAN, BOOLEAN);
-- T2-F follow-up (#511): p_offset signature dropped (see get_objects_for_sync).
DROP FUNCTION IF EXISTS public.get_spectra_for_sync(TEXT[], UUID, TIMESTAMPTZ, INTEGER, INTEGER, BOOLEAN, BOOLEAN, TEXT);

-- Tombstones: RETURNS gained deleted_ids (see get_objects_for_sync).
DROP FUNCTION IF EXISTS public.get_spectra_for_sync(TEXT[], UUID, TIMESTAMPTZ, INTEGER, BOOLEAN, BOOLEAN, TEXT);

CREATE OR REPLACE FUNCTION public.get_spectra_for_sync(
  p_program_slugs TEXT[],
  p_user_id UUID DEFAULT NULL,
  p_updated_since TIMESTAMPTZ DEFAULT NULL,
  p_limit INTEGER DEFAULT 1000,
  p_include_counts BOOLEAN DEFAULT TRUE,
  p_include_unpublished BOOLEAN DEFAULT false,
  -- Keyset cursor (#103): the spectrum_name of the last row of the previous page,
  -- seeked via the idx_spectra_spectrum_id UNIQUE btree. See
  -- get_objects_for_sync for the design; keyset-only since T2-F (#511).
  p_after_spectrum_name TEXT DEFAULT NULL
)
RETURNS TABLE(spectra JSONB, total_count BIGINT, total_accessible_count BIGINT,
              deleted_ids INTEGER[])
LANGUAGE plpgsql STABLE
SET plan_cache_mode = 'force_custom_plan'
-- Timeout backstop for the first-page counts; see get_objects_for_sync.
SET statement_timeout = '120s'
AS $$
BEGIN
  RETURN QUERY
  WITH matched AS MATERIALIZED (
    SELECT s.spectrum_id, s.spectrum_name, s.target_name, o.object_name AS object_name, o.object_id AS object_id,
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
$$;

GRANT EXECUTE ON FUNCTION public.get_spectra_for_sync(TEXT[], UUID, TIMESTAMPTZ, INTEGER, BOOLEAN, BOOLEAN, TEXT) TO authenticated;
GRANT EXECUTE ON FUNCTION public.get_spectra_for_sync(TEXT[], UUID, TIMESTAMPTZ, INTEGER, BOOLEAN, BOOLEAN, TEXT) TO service_role;


-- =============================================================================
-- Measurement rows (Catalog Read Model phase 2c)
--   lines and photometry are the source of truth; line_fits and catalog_matches
--   carry no jsonb blob any more. Two writers take the payload the deploy has
--   always sent (one record per spectrum with its {line: record} map; one
--   record per cross-match with its {flux_unit, bands} map) and write the
--   parent row plus its child rows in one transaction, replacing a parent's
--   children wholesale so a line or band dropped by a re-fit / re-match never
--   lingers. Two readers rebuild the map shape for the consumers that still
--   speak it (the sync streams, the data-release exports, the CSV export),
--   from the live rows or, by tag, from a release's frozen rows.
--   SECURITY INVOKER throughout: the admin insert/update/delete policies on
--   the four tables gate the writers; the readers see what the caller sees.
-- =============================================================================

CREATE OR REPLACE FUNCTION public.lines_jsonb_of(p_spectrum_id integer, p_tag text DEFAULT NULL)
RETURNS jsonb
LANGUAGE sql STABLE
SET search_path = public
-- shortest-precise float output, so a double round-trips through the map
-- exactly (the server default of 0 prints 15 digits and would turn
-- 10.000000000000002 into 10)
SET extra_float_digits = 1
AS $$
  SELECT COALESCE(jsonb_object_agg(l.line,
           jsonb_build_object(
             'label', l.label, 'component', l.component,
             'wave_rest', l.wave_rest, 'wave_obs', l.wave_obs,
             'flux', l.flux, 'flux_err', l.flux_err, 'snr', l.snr,
             'ew_rest', l.ew_rest, 'ew_rest_err', l.ew_rest_err,
             'cont', l.cont, 'cont_err', l.cont_err,
             'dv', l.dv, 'dv_err', l.dv_err, 'sigma_v', l.sigma_v, 'sigma_v_err', l.sigma_v_err,
             'sigma_lsf_kms', l.sigma_lsf_kms, 'complex', l.complex,
             'chi2', l.chi2, 'dof', l.dof, 'npix', l.npix, 'flags', l.flags,
             'blend_into', l.blend_into, 'tied_to', l.tied_to, 'object_id', l.object_id)
           || CASE WHEN l.members IS NULL THEN '{}'::jsonb
                   ELSE jsonb_build_object('members', to_jsonb(l.members)) END),
         '{}'::jsonb)
  FROM (
    SELECT line, label, component, wave_rest, wave_obs, flux, flux_err, snr, ew_rest, ew_rest_err,
           cont, cont_err, dv, dv_err, sigma_v, sigma_v_err, sigma_lsf_kms, complex, chi2, dof, npix,
           flags, blend_into, tied_to, members, object_id
      FROM public.lines
     WHERE p_tag IS NULL AND spectrum_id = p_spectrum_id
    UNION ALL
    SELECT line, label, component, wave_rest, wave_obs, flux, flux_err, snr, ew_rest, ew_rest_err,
           cont, cont_err, dv, dv_err, sigma_v, sigma_v_err, sigma_lsf_kms, complex, chi2, dof, npix,
           flags, blend_into, tied_to, members, object_id
      FROM public.dr_lines
     WHERE p_tag IS NOT NULL AND tag = p_tag AND spectrum_id = p_spectrum_id
  ) l;
$$;

COMMENT ON FUNCTION public.lines_jsonb_of(integer, text) IS 'The {line: record} map of a fit, rebuilt from its lines rows (live, or the frozen rows of release p_tag): the shape line_fits.lines had before Catalog Read Model phase 2c, which the sync stream and the exports still speak, plus each line''s object_id (the object of its spectrum, lines.object_id). members is present on doublet totals only, as the pipeline wrote it.';
REVOKE ALL ON FUNCTION public.lines_jsonb_of(integer, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.lines_jsonb_of(integer, text) TO authenticated, service_role;

CREATE OR REPLACE FUNCTION public.bands_jsonb_of(p_match_id integer, p_tag text DEFAULT NULL)
RETURNS jsonb
LANGUAGE sql STABLE
SET search_path = public
-- shortest-precise float output, so a double round-trips through the map
-- exactly (the server default of 0 prints 15 digits and would turn
-- 10.000000000000002 into 10)
SET extra_float_digits = 1
AS $$
  SELECT jsonb_build_object(
           'flux_unit', 'uJy',
           'bands', COALESCE(jsonb_object_agg(b.band,
                      jsonb_build_object('flux', b.flux, 'flux_err', b.flux_err, 'snr', b.snr, 'mag', b.mag)
                      || CASE WHEN b.wav IS NULL THEN '{}'::jsonb
                              ELSE jsonb_build_object('wav', b.wav, 'wav_min', b.wav_min, 'wav_max', b.wav_max) END),
                    '{}'::jsonb))
  FROM (
    SELECT band, flux, flux_err, snr, mag, wav, wav_min, wav_max
      FROM public.photometry
     WHERE p_tag IS NULL AND match_id = p_match_id
    UNION ALL
    SELECT band, flux, flux_err, snr, mag, wav, wav_min, wav_max
      FROM public.dr_photometry
     WHERE p_tag IS NOT NULL AND tag = p_tag AND match_id = p_match_id
  ) b;
$$;

COMMENT ON FUNCTION public.bands_jsonb_of(integer, text) IS 'The {flux_unit: "uJy", bands: {band: {flux, flux_err, snr, mag, wav, wav_min, wav_max}}} map of a cross-match, rebuilt from its photometry rows (live, or the frozen rows of release p_tag): the shape catalog_matches.photometry had before Catalog Read Model phase 2c, which the sync stream, the exports and the CSV export still speak, plus each band''s snr and mag (the generated columns of photometry, so no reader re-implements them). The wavelength keys are present only where the band has a pivot wavelength, as the deploy wrote it.';
REVOKE ALL ON FUNCTION public.bands_jsonb_of(integer, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.bands_jsonb_of(integer, text) TO authenticated, service_role;

-- line_fits_upsert: `campfire deploy lines`. One element per spectrum, the row
-- the deploy has always sent (build_line_fit_row + spectrum_id) with its
-- 'lines' map; keyed on spectrum_id. Returns the number of fits written.
CREATE OR REPLACE FUNCTION public.line_fits_upsert(p_rows jsonb)
RETURNS integer
LANGUAGE plpgsql
SET search_path = public
AS $$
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
$$;

COMMENT ON FUNCTION public.line_fits_upsert(jsonb) IS 'Writes line fits as rows (Catalog Read Model phase 2c): one array element per spectrum, the fit''s scalar columns plus a {line: record} map under ''lines''; upserts the line_fits row on spectrum_id and replaces the spectrum''s lines rows. The deploy CLI''s only write path for fits; gated by the admin policies of both tables.';
REVOKE ALL ON FUNCTION public.line_fits_upsert(jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.line_fits_upsert(jsonb) TO authenticated, service_role;

-- catalog_matches_upsert: `campfire deploy photometry`. One element per
-- cross-match, the record the deploy has always sent with its 'photometry'
-- {flux_unit, bands} map; keyed on (field, catalog_name, catalog_id). Returns
-- the number of matches written.
CREATE OR REPLACE FUNCTION public.catalog_matches_upsert(p_rows jsonb)
RETURNS integer
LANGUAGE plpgsql
SET search_path = public
AS $$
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
$$;

COMMENT ON FUNCTION public.catalog_matches_upsert(jsonb) IS 'Writes photometric cross-matches as rows (Catalog Read Model phase 2c): one array element per match, the match''s scalar columns plus a {flux_unit, bands: {band: {flux, flux_err, wav, wav_min, wav_max}}} map under ''photometry''; upserts the catalog_matches row on (field, catalog_name, catalog_id) and replaces the match''s photometry rows. The deploy CLI''s only write path for matches; gated by the admin policies of both tables.';
REVOKE ALL ON FUNCTION public.catalog_matches_upsert(jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.catalog_matches_upsert(jsonb) TO authenticated, service_role;

-- nirspec_review_apply: the guarded write of every writer of nirspec_source_review:
-- `campfire config push`, the deploy that pushes an observation's lists, and the
-- portal's nods view (one change per click). Each element of p_changes names one
-- entry of nirspec_source_review -- a channel ('stuck' or 'bkg') of one
-- (exposure_root, source_id) of p_observation -- with the value the client READ
-- ('expect') and the value it wants ('set'):
--   {"channel": "stuck", "exposure_root": "jw...", "source_id": 123,
--    "expect": {"value": [1, 2], "source": "auto"},    -- null: the client saw no entry
--    "set":    {"value": [1, 2, 3], "source": "hand"}}  -- null: clear the entry
-- (a 'bkg' entry has no "source"). A change is applied only while the entry still
-- holds 'expect' (jsonb equality, so key order and number spelling do not matter;
-- the client sends back exactly what it read), which is what keeps a portal edit
-- made between the client's read and its write from being overwritten: that entry
-- comes back under 'refused' with its current value, and the others still land.
-- An entry that already holds 'set' is 'unchanged', whatever was expected. There
-- is no bypass: the CLI's --force resolves a conflict in its own favour and still
-- sends what it read. One transaction: a call that fails part-way writes nothing. SECURITY INVOKER, so the table's admin policies
-- apply on top of the explicit gate.
CREATE OR REPLACE FUNCTION public.nirspec_review_apply(p_observation text, p_changes jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SET search_path = public
AS $$
DECLARE
  c            jsonb;
  v_channel    text;
  v_root       text;
  v_sid        integer;
  v_row        public.nirspec_source_review%ROWTYPE;
  v_found      boolean;
  cur_value    jsonb;
  cur_source   text;
  exp_value    jsonb;
  exp_source   text;
  new_value    jsonb;
  new_source   text;
  v_applied    integer := 0;
  v_unchanged  integer := 0;
  v_refused    jsonb := '[]'::jsonb;
BEGIN
  IF NOT (COALESCE((SELECT public.is_admin()), false)
          OR COALESCE(auth.role(), '') = 'service_role'
          OR COALESCE(current_setting('request.jwt.claims', true), '') = '') THEN
    RAISE EXCEPTION 'nirspec_review_apply: admin only' USING ERRCODE = '42501';
  END IF;
  IF p_observation IS NULL OR p_observation = '' THEN
    RAISE EXCEPTION 'nirspec_review_apply: p_observation is required' USING ERRCODE = '22023';
  END IF;
  IF p_changes IS NULL OR jsonb_typeof(p_changes) <> 'array' THEN
    RAISE EXCEPTION 'nirspec_review_apply: p_changes must be a JSON array' USING ERRCODE = '22023';
  END IF;

  FOR c IN SELECT * FROM jsonb_array_elements(p_changes) LOOP
    v_channel := c ->> 'channel';
    v_root    := c ->> 'exposure_root';
    IF v_channel IS NULL OR v_channel NOT IN ('stuck', 'bkg') THEN
      RAISE EXCEPTION 'nirspec_review_apply: channel must be stuck or bkg, got %', COALESCE(v_channel, 'null')
        USING ERRCODE = '22023';
    END IF;
    IF v_root IS NULL OR v_root = '' OR jsonb_typeof(c -> 'source_id') IS DISTINCT FROM 'number' THEN
      RAISE EXCEPTION 'nirspec_review_apply: a change needs exposure_root and an integer source_id'
        USING ERRCODE = '22023';
    END IF;
    v_sid := (c ->> 'source_id')::integer;

    -- JSON null and a missing key both mean "no entry".
    exp_value  := NULLIF(c -> 'expect' -> 'value', 'null'::jsonb);
    exp_source := c -> 'expect' ->> 'source';
    new_value  := NULLIF(c -> 'set' -> 'value', 'null'::jsonb);
    new_source := c -> 'set' ->> 'source';

    IF v_channel = 'stuck' THEN
      IF new_value IS NOT NULL AND jsonb_typeof(new_value) <> 'array' THEN
        RAISE EXCEPTION 'nirspec_review_apply: a stuck entry is a list of shutter ordinals (% %)', v_root, v_sid
          USING ERRCODE = '22023';
      END IF;
      IF new_source IS NOT NULL AND new_source NOT IN ('hand', 'web', 'auto') THEN
        RAISE EXCEPTION 'nirspec_review_apply: stuck source must be hand, web or auto, got %', new_source
          USING ERRCODE = '22023';
      END IF;
      IF new_value IS NULL THEN
        new_source := NULL;   -- no entry, no provenance
      END IF;
    ELSE
      IF new_value IS NOT NULL AND jsonb_typeof(new_value) <> 'object' THEN
        RAISE EXCEPTION 'nirspec_review_apply: a bkg entry is a {nod: [nods]} map (% %)', v_root, v_sid
          USING ERRCODE = '22023';
      END IF;
      new_source := NULL;
      exp_source := NULL;
    END IF;

    SELECT * INTO v_row FROM nirspec_source_review
     WHERE observation = p_observation AND exposure_root = v_root AND source_id = v_sid
       FOR UPDATE;
    v_found := FOUND;
    IF NOT v_found AND new_value IS NOT NULL THEN
      -- Take the row (an empty one: no entry in either channel) so the comparison
      -- below runs under its lock even when another session inserts it first.
      INSERT INTO nirspec_source_review (observation, exposure_root, source_id)
      VALUES (p_observation, v_root, v_sid)
      ON CONFLICT (observation, exposure_root, source_id) DO NOTHING;
      SELECT * INTO v_row FROM nirspec_source_review
       WHERE observation = p_observation AND exposure_root = v_root AND source_id = v_sid
         FOR UPDATE;
      v_found := FOUND;
    END IF;

    IF v_found AND v_channel = 'stuck' THEN
      cur_value  := NULLIF(v_row.stuck_shutters, 'null'::jsonb);
      cur_source := CASE WHEN cur_value IS NULL THEN NULL ELSE v_row.stuck_source END;
    ELSIF v_found THEN
      cur_value  := NULLIF(v_row.bkg_overrides, 'null'::jsonb);
      cur_source := NULL;
    ELSE
      cur_value  := NULL;
      cur_source := NULL;
    END IF;

    IF cur_value IS NOT DISTINCT FROM new_value AND cur_source IS NOT DISTINCT FROM new_source THEN
      v_unchanged := v_unchanged + 1;
      CONTINUE;
    END IF;

    IF cur_value IS DISTINCT FROM exp_value OR cur_source IS DISTINCT FROM exp_source THEN
      v_refused := v_refused || jsonb_build_array(jsonb_build_object(
        'channel', v_channel, 'exposure_root', v_root, 'source_id', v_sid,
        'current', CASE WHEN cur_value IS NULL THEN NULL
                        WHEN v_channel = 'stuck' THEN jsonb_build_object('value', cur_value, 'source', cur_source)
                        ELSE jsonb_build_object('value', cur_value) END));
      CONTINUE;
    END IF;

    IF v_channel = 'stuck' THEN
      UPDATE nirspec_source_review
         SET stuck_shutters = new_value, stuck_source = new_source, updated_at = now()
       WHERE id = v_row.id;
    ELSE
      UPDATE nirspec_source_review
         SET bkg_overrides = new_value, updated_at = now()
       WHERE id = v_row.id;
    END IF;
    v_applied := v_applied + 1;
  END LOOP;

  RETURN jsonb_build_object('applied', v_applied, 'unchanged', v_unchanged, 'refused', v_refused);
END;
$$;

COMMENT ON FUNCTION public.nirspec_review_apply(text, jsonb) IS 'Guarded write of the NIRSpec stuck-shutter / background-override entries (campfire config push, the deploy of an observation, the portal''s nods view): each change carries the value the client read (expect) and the value it wants (set) for one channel of one (exposure_root, source_id), and lands only while the entry still holds what was read, so an edit made in between by another writer is refused and reported instead of overwritten. Returns {applied, unchanged, refused: [{channel, exposure_root, source_id, current}]}. Admin or service role.';
REVOKE ALL ON FUNCTION public.nirspec_review_apply(text, jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.nirspec_review_apply(text, jsonb) TO authenticated, service_role;

-- nircam_review_apply: the guarded write of `campfire config push --masks` (and the
-- field deploy that pushes the same entries) to exposures. The imaging
-- analogue of nirspec_review_apply: each element of p_changes names one channel of
-- one exposure of p_field, with the value the client READ ('expect') and the value
-- it wants ('set'), both as stored:
--   {"channel": "mask", "filter": "f444w", "filename": "jw..._nrcalong",
--    "expect": {"value": {"version": 1, "polygons": [...]}},  -- null: mask_regions was NULL
--    "set":    {"value": null}}                                 -- null: clear the mask
--   {"channel": "status", ..., "expect": {"value": "pending"}, "set": {"value": "excluded"}}
-- A change may name its "instrument" (nircam, miri, acswfc, wfc3ir); without one
-- it is NIRCam's, which is what a client from before the column sends.
-- A change is applied only while the column still holds 'expect' (jsonb equality),
-- so a portal edit made between the client's read and its write is refused and
-- reported with its current value, never overwritten; the other changes still land.
-- A column that already holds 'set' is 'unchanged'. An exposure the table does not
-- have is reported under 'missing' (the client pushed a mask for an exposure that
-- was never deployed). A status write also stamps review_decided_at, so a delayed
-- portal triage retry carrying an older decision does not overwrite it (the review
-- route's last-writer-wins guard). One transaction; SECURITY INVOKER, so the
-- table's admin policies apply on top of the explicit gate.
CREATE OR REPLACE FUNCTION public.nircam_review_apply(p_field text, p_changes jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SET search_path = public
AS $$
DECLARE
  c            jsonb;
  v_channel    text;
  v_filter     text;
  v_filename   text;
  v_instrument text;
  v_row        public.exposures%ROWTYPE;
  cur_value    jsonb;
  exp_value    jsonb;
  new_value    jsonb;
  v_applied    integer := 0;
  v_unchanged  integer := 0;
  v_refused    jsonb := '[]'::jsonb;
  v_missing    jsonb := '[]'::jsonb;
BEGIN
  IF NOT (COALESCE((SELECT public.is_admin()), false)
          OR COALESCE(auth.role(), '') = 'service_role'
          OR COALESCE(current_setting('request.jwt.claims', true), '') = '') THEN
    RAISE EXCEPTION 'nircam_review_apply: admin only' USING ERRCODE = '42501';
  END IF;
  IF p_field IS NULL OR p_field = '' THEN
    RAISE EXCEPTION 'nircam_review_apply: p_field is required' USING ERRCODE = '22023';
  END IF;
  IF p_changes IS NULL OR jsonb_typeof(p_changes) <> 'array' THEN
    RAISE EXCEPTION 'nircam_review_apply: p_changes must be a JSON array' USING ERRCODE = '22023';
  END IF;

  FOR c IN SELECT * FROM jsonb_array_elements(p_changes) LOOP
    v_channel  := c ->> 'channel';
    v_filter   := c ->> 'filter';
    v_filename := c ->> 'filename';
    v_instrument := COALESCE(NULLIF(c ->> 'instrument', ''), 'nircam');
    IF v_channel IS NULL OR v_channel NOT IN ('mask', 'status') THEN
      RAISE EXCEPTION 'nircam_review_apply: channel must be mask or status, got %', COALESCE(v_channel, 'null')
        USING ERRCODE = '22023';
    END IF;
    IF v_filter IS NULL OR v_filter = '' OR v_filename IS NULL OR v_filename = '' THEN
      RAISE EXCEPTION 'nircam_review_apply: a change needs filter and filename' USING ERRCODE = '22023';
    END IF;

    -- JSON null and a missing key both mean "NULL" (for a mask: no mask).
    exp_value := NULLIF(c -> 'expect' -> 'value', 'null'::jsonb);
    new_value := NULLIF(c -> 'set' -> 'value', 'null'::jsonb);

    IF v_channel = 'mask' THEN
      IF new_value IS NOT NULL AND (jsonb_typeof(new_value) <> 'object'
                                    OR jsonb_typeof(new_value -> 'polygons') IS DISTINCT FROM 'array') THEN
        RAISE EXCEPTION 'nircam_review_apply: a mask is {"polygons": [...]} (% %)', v_filter, v_filename
          USING ERRCODE = '22023';
      END IF;
    ELSE
      IF new_value IS NULL OR jsonb_typeof(new_value) <> 'string'
         OR (new_value #>> '{}') NOT IN ('pending', 'approved', 'excluded') THEN
        RAISE EXCEPTION 'nircam_review_apply: status must be pending, approved or excluded (% %)', v_filter, v_filename
          USING ERRCODE = '22023';
      END IF;
    END IF;

    SELECT * INTO v_row FROM exposures
     WHERE instrument = v_instrument AND field = p_field
       AND filter = v_filter AND filename = v_filename
       FOR UPDATE;
    IF NOT FOUND THEN
      v_missing := v_missing || jsonb_build_array(jsonb_build_object(
        'channel', v_channel, 'instrument', v_instrument,
        'filter', v_filter, 'filename', v_filename));
      CONTINUE;
    END IF;

    IF v_channel = 'mask' THEN
      cur_value := NULLIF(v_row.mask_regions, 'null'::jsonb);
    ELSE
      cur_value := to_jsonb(v_row.review_status);
    END IF;

    IF cur_value IS NOT DISTINCT FROM new_value THEN
      v_unchanged := v_unchanged + 1;
      CONTINUE;
    END IF;

    IF cur_value IS DISTINCT FROM exp_value THEN
      v_refused := v_refused || jsonb_build_array(jsonb_build_object(
        'channel', v_channel, 'instrument', v_instrument,
        'filter', v_filter, 'filename', v_filename,
        'current', cur_value));
      CONTINUE;
    END IF;

    IF v_channel = 'mask' THEN
      UPDATE exposures
         SET mask_regions = new_value, updated_at = now()
       WHERE id = v_row.id;
    ELSE
      UPDATE exposures
         SET review_status = new_value #>> '{}', review_decided_at = now(), updated_at = now()
       WHERE id = v_row.id;
    END IF;
    v_applied := v_applied + 1;
  END LOOP;

  RETURN jsonb_build_object('applied', v_applied, 'unchanged', v_unchanged,
                            'refused', v_refused, 'missing', v_missing);
END;
$$;

COMMENT ON FUNCTION public.nircam_review_apply(text, jsonb) IS 'Guarded write of imaging review state (campfire config push --masks, the field deploy): each change carries the value the client read (expect) and the value it wants (set) for one channel (mask -> mask_regions, status -> review_status) of one (instrument, filter, filename) of p_field (instrument defaults to nircam), and lands only while the column still holds what was read, so an edit made in between by the portal is refused and reported instead of overwritten. Returns {applied, unchanged, refused: [{channel, instrument, filter, filename, current}], missing: [{channel, instrument, filter, filename}]}. Admin or service role.';
REVOKE ALL ON FUNCTION public.nircam_review_apply(text, jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.nircam_review_apply(text, jsonb) TO authenticated, service_role;


-- =============================================================================
-- get_photometry_for_sync
-- (bulk fetch for Python client photometry sync)
-- =============================================================================

DROP FUNCTION IF EXISTS public.get_photometry_for_sync(TEXT[], TIMESTAMPTZ, INTEGER, INTEGER);
DROP FUNCTION IF EXISTS public.get_photometry_for_sync(TEXT[], TIMESTAMPTZ, INTEGER, INTEGER, BOOLEAN);
-- T2-F follow-up (#511): p_offset signature dropped (see get_objects_for_sync).
DROP FUNCTION IF EXISTS public.get_photometry_for_sync(TEXT[], TIMESTAMPTZ, INTEGER, INTEGER, BOOLEAN, BOOLEAN, INTEGER);

CREATE OR REPLACE FUNCTION public.get_photometry_for_sync(
  p_program_slugs TEXT[],
  p_updated_since TIMESTAMPTZ DEFAULT NULL,
  p_limit INTEGER DEFAULT 1000,
  p_include_unpublished BOOLEAN DEFAULT false,
  -- Count gating (#103): only the keyset first page needs the count; skip the
  -- COUNT(*) scan on every subsequent page, matching the other /sync/* RPCs.
  p_include_counts BOOLEAN DEFAULT TRUE,
  -- Keyset cursor (#103): the match_id of the last row of the previous page, seeked
  -- via the catalog_matches PK btree. Keyset-only since T2-F (#511).
  p_after_id INTEGER DEFAULT NULL
)
RETURNS TABLE(photometry_records JSONB, total_count BIGINT)
LANGUAGE plpgsql STABLE
SET plan_cache_mode = 'force_custom_plan'
-- Timeout backstop for the first-page counts; see get_objects_for_sync.
SET statement_timeout = '120s'
AS $$
BEGIN
  RETURN QUERY
  WITH matched AS (
    SELECT op.match_id, op.object_id, o.object_name, op.field, op.catalog_name, op.catalog_id,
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
        'object_id', m.object_id,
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
$$;

GRANT EXECUTE ON FUNCTION public.get_photometry_for_sync(TEXT[], TIMESTAMPTZ, INTEGER, BOOLEAN, BOOLEAN, INTEGER) TO authenticated;
GRANT EXECUTE ON FUNCTION public.get_photometry_for_sync(TEXT[], TIMESTAMPTZ, INTEGER, BOOLEAN, BOOLEAN, INTEGER) TO service_role;


-- =============================================================================
-- get_line_fits_for_sync
-- (bulk fetch for Python client emission-line catalog sync)
-- =============================================================================
-- Mirrors get_photometry_for_sync: keyset on spectrum_id (the PK), count gated
-- on p_include_counts, publish gate fail-closed via the parent spectrum. Runs
-- as service_role from /api/v1/sync/lines, so program scope is the explicit
-- p_program_slugs the route resolved for the caller.

DROP FUNCTION IF EXISTS public.get_line_fits_for_sync(TEXT[], TIMESTAMPTZ, INTEGER, BOOLEAN, BOOLEAN, INTEGER);

CREATE OR REPLACE FUNCTION public.get_line_fits_for_sync(
  p_program_slugs TEXT[],
  p_updated_since TIMESTAMPTZ DEFAULT NULL,
  p_limit INTEGER DEFAULT 1000,
  p_include_unpublished BOOLEAN DEFAULT false,
  p_include_counts BOOLEAN DEFAULT TRUE,
  p_after_id INTEGER DEFAULT NULL
)
RETURNS TABLE(line_fit_records JSONB, total_count BIGINT)
LANGUAGE plpgsql STABLE
SET plan_cache_mode = 'force_custom_plan'
-- Timeout backstop for the first-page counts; see get_objects_for_sync.
SET statement_timeout = '120s'
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.get_line_fits_for_sync(TEXT[], TIMESTAMPTZ, INTEGER, BOOLEAN, BOOLEAN, INTEGER) TO authenticated;
GRANT EXECUTE ON FUNCTION public.get_line_fits_for_sync(TEXT[], TIMESTAMPTZ, INTEGER, BOOLEAN, BOOLEAN, INTEGER) TO service_role;


-- =============================================================================
-- get_lists_for_sync
-- (returns all list metadata for Python client sync)
-- =============================================================================

DROP FUNCTION IF EXISTS public.get_lists_for_sync(UUID);

CREATE OR REPLACE FUNCTION public.get_lists_for_sync(
  p_user_id UUID DEFAULT NULL,
  p_include_unpublished BOOLEAN DEFAULT false
)
RETURNS JSONB
LANGUAGE plpgsql STABLE
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.get_lists_for_sync(UUID, BOOLEAN) TO authenticated;
GRANT EXECUTE ON FUNCTION public.get_lists_for_sync(UUID, BOOLEAN) TO service_role;


-- =============================================================================
-- list_members_edit
-- (tag / untag objects from the API: POST /api/v1/lists/members)
-- =============================================================================
--
-- The bearer route runs as the service role (RLS bypassed, no auth.uid()), so
-- every check is made here, on the explicit user:
--   * the user may comment (user_profiles.can_comment, what can_comment()
--     reads for a session);
--   * the list is the user's own: created_by, and not a system list. This is
--     deliberately narrower than the portal, where public_edit lists and
--     editor shares are member-editable too (member_editable_list_ids()). A
--     script edits in bulk, and a mistake in a community tag or in someone
--     else's is not the caller's to undo;
--   * only objects inside the caller's scope are touched (p_program_slugs /
--     p_include_unpublished, as the other bearer RPCs take them; soft-deleted
--     objects never). An id outside it answers like an unknown id.
-- A list the user cannot see answers like an unknown slug ('list_not_found');
-- one they can see but do not own is 'not_owner'.
--
-- Returns facts, the client phrases them: {error} on a refusal, otherwise
-- {list, action, changed, unchanged, conflict, not_found}, four arrays that
-- partition the distinct requested object names:
--   changed    tagged (add) or untagged (remove) by this call;
--   unchanged  already a member (add) / was not a member (remove), so a
--              repeated call is a no-op;
--   conflict   add only: NOT tagged, because the object's position already
--              holds this list's member row for another object (members are
--              unique on (list_id, ra, dec); see below);
--   not_found  unknown, or outside the caller's scope.
-- `unchanged` is read back from the table after the write, never inferred
-- from "found but not written": a client mirrors changed + unchanged as
-- memberships, so an id may only be there if the row exists.
--
-- Members are keyed on position. A coordinate-only row (object_id NULL, left
-- by an objects rebuild that lost the match) at an object's position IS that
-- object's membership waiting to be re-linked, so add re-links it. A re-link
-- is an UPDATE, which the audit triggers (AFTER INSERT / DELETE) do not see,
-- so this function writes the audit row and bumps objects.updated_at itself:
-- without the bump no mirror would pick the membership up on an incremental
-- sync.
--
-- The audit trigger (log_list_membership_change) reads the acting user from
-- auth.uid(), which is NULL here; campfire.list_actor hands it the user for
-- the rest of this transaction.
DROP FUNCTION IF EXISTS public.list_members_edit(UUID, TEXT, TEXT, TEXT[], TEXT[], BOOLEAN);
CREATE OR REPLACE FUNCTION public.list_members_edit(
  p_user_id UUID,
  p_list_slug TEXT,
  p_action TEXT,
  p_object_names TEXT[],
  p_program_slugs TEXT[],
  p_include_unpublished BOOLEAN DEFAULT false
)
RETURNS JSONB
LANGUAGE plpgsql
SET search_path = public
AS $$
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
$$;

COMMENT ON FUNCTION public.list_members_edit(UUID, TEXT, TEXT, TEXT[], TEXT[], BOOLEAN) IS 'Add or remove objects (by objects.object_name) on one of the user''s own lists, for POST /api/v1/lists/members. Service role only: checks can_comment, ownership and the caller''s program scope on the explicit user, and names that user to the audit trigger. Returns {error} or {list, action, changed, unchanged, conflict, not_found}.';

REVOKE ALL ON FUNCTION public.list_members_edit(UUID, TEXT, TEXT, TEXT[], TEXT[], BOOLEAN) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.list_members_edit(UUID, TEXT, TEXT, TEXT[], TEXT[], BOOLEAN) TO service_role;


-- =============================================================================
-- get_filtered_spectra_paginated
-- (final version: per-spectrum S/N and exposure_time filtering)
-- =============================================================================

-- Phase D: spectra rows now read inspection state through their parent object
-- (targets are stateless provenance). The redshift_quality / redshift filters
-- query objects.redshift_quality / objects.redshift via the targets→objects
-- FK; DQ filters operate on the per-spectrum spectra.dq_flags. The
-- spectral_features parameters are gone (Phase E drop). Parameter list
-- shrunk, so drop the old signature first.
DROP FUNCTION IF EXISTS public.get_filtered_spectra_paginated(
  TEXT[], TEXT[], TEXT[], TEXT[], TEXT, TEXT[], INTEGER[],
  DOUBLE PRECISION, DOUBLE PRECISION, DOUBLE PRECISION, DOUBLE PRECISION,
  DOUBLE PRECISION, DOUBLE PRECISION,
  INTEGER, INTEGER, INTEGER,
  INTEGER, INTEGER, INTEGER,
  INTEGER[], TEXT, BOOLEAN, BOOLEAN, TEXT, TEXT, UUID,
  DOUBLE PRECISION, DOUBLE PRECISION, DOUBLE PRECISION, TEXT, TEXT, INTEGER, INTEGER, BOOLEAN
);

DROP FUNCTION IF EXISTS public.get_filtered_spectra_paginated;

CREATE OR REPLACE FUNCTION public.get_filtered_spectra_paginated(
  p_program_slugs TEXT[],
  p_filter_programs TEXT[] DEFAULT NULL,
  p_fields TEXT[] DEFAULT NULL,
  p_gratings TEXT[] DEFAULT NULL,
  p_gratings_mode TEXT DEFAULT 'any',
  p_observations TEXT[] DEFAULT NULL,
  p_redshift_quality INTEGER[] DEFAULT NULL,
  p_redshift_min DOUBLE PRECISION DEFAULT NULL,
  p_redshift_max DOUBLE PRECISION DEFAULT NULL,
  p_max_snr_min DOUBLE PRECISION DEFAULT NULL,
  p_max_snr_max DOUBLE PRECISION DEFAULT NULL,
  p_max_exposure_time_min DOUBLE PRECISION DEFAULT NULL,
  p_max_exposure_time_max DOUBLE PRECISION DEFAULT NULL,
  p_dq_flags_include_any INTEGER DEFAULT NULL,
  p_dq_flags_include_all INTEGER DEFAULT NULL,
  p_dq_flags_exclude INTEGER DEFAULT NULL,
  p_list_ids INTEGER[] DEFAULT NULL,
  p_list_ids_mode TEXT DEFAULT 'any',
  p_search TEXT DEFAULT NULL,
  p_inspected_only BOOLEAN DEFAULT NULL,
  p_needs_review BOOLEAN DEFAULT NULL,
  p_has_photometry BOOLEAN DEFAULT NULL,
  p_comment_search TEXT DEFAULT NULL,
  p_comment_search_scope TEXT DEFAULT NULL,
  p_comment_user_id UUID DEFAULT NULL,
  p_coord_ra DOUBLE PRECISION DEFAULT NULL,
  p_coord_dec DOUBLE PRECISION DEFAULT NULL,
  p_radius_degrees DOUBLE PRECISION DEFAULT NULL,
  p_sort_column TEXT DEFAULT 'target_name',
  p_sort_direction TEXT DEFAULT 'asc',
  p_page INTEGER DEFAULT 1,
  p_page_size INTEGER DEFAULT 50,
  p_include_thumbnails BOOLEAN DEFAULT false,
  p_include_unpublished BOOLEAN DEFAULT false,
  -- Emission-line filter (lines):
  -- catalog line name (a doublet total such as CIII1908, or a single line),
  -- S/N bounds, and whether fits whose inspected redshift has since moved
  -- count. Sort column 'line_snr' is accepted only with p_line set.
  p_line TEXT DEFAULT NULL,
  p_line_snr_min DOUBLE PRECISION DEFAULT NULL,
  p_line_snr_max DOUBLE PRECISION DEFAULT NULL,
  p_line_include_stale BOOLEAN DEFAULT false,
  -- Photometry band filter (photometry): a catalog band name as
  -- it appears in the photometry payload (e.g. f444w), an AB-magnitude window
  -- and/or an S/N window, both open-ended when a bound is NULL. Sort columns
  -- 'band_mag' / 'band_snr' are accepted only with p_band set.
  p_band TEXT DEFAULT NULL,
  p_band_mag_min DOUBLE PRECISION DEFAULT NULL,
  p_band_mag_max DOUBLE PRECISION DEFAULT NULL,
  p_band_snr_min DOUBLE PRECISION DEFAULT NULL,
  p_band_snr_max DOUBLE PRECISION DEFAULT NULL,
  -- Perf T1-5 (#501): the exact COUNT(*) over the whole filtered set is only
  -- needed once per filter combination; the client caches it and passes
  -- false on later pages / sorts. total_count is -1 when skipped.
  p_include_count BOOLEAN DEFAULT true,
  -- Perf T2-F (#511): keyset cursor for /api/v1/spectra/list. The cursor is the
  -- (sort value, tiebreak) of the last row of the previous page: exactly one of
  -- p_after_sort_text / p_after_sort_num carries the sort value (which one is
  -- decided here from the resolved p_sort_column, so callers round-trip both
  -- opaquely), and p_after_tiebreak is [target_name, grating, spectrum_name] — the
  -- full ORDER BY tail, which is a total order because spectrum_name is UNIQUE.
  -- When set, p_page is ignored (offset 0) and the page is the next
  -- p_page_size rows strictly after the cursor under the same sort. The
  -- function hands the next cursor back in next_sort_text / next_sort_num /
  -- next_tiebreak (NULL when has_more is false), computed from the same
  -- columns the ORDER BY sorts on, so the caller never re-derives it from the
  -- JSON payload (whose aggregate columns can be viewer-scoped).
  p_after_sort_text TEXT DEFAULT NULL,
  p_after_sort_num DOUBLE PRECISION DEFAULT NULL,
  p_after_tiebreak TEXT[] DEFAULT NULL,
  -- Catalog Read Model phase 3: the spectra a predicate tree selected
  -- (catalog_query_spectra); NULL = no tree. The tree ran under RLS already,
  -- so this is a plain membership test on top of the legacy conjuncts.
  p_spectrum_ids INTEGER[] DEFAULT NULL,
  -- With a tree, p_line / p_band only choose the displayed measurement (the
  -- Line S/N / Mag columns and sort keys) and p_coord_* only the distance
  -- reference (the distance column and sort); none of them narrows the
  -- tree's selection (Codex on #659).
  -- Several Line S/N / Mag columns at once (phase 3c, #660): display only.
  -- JSON maps of the asked keys, each with the window that admitted the row
  -- (`{"Halpha": {"snr_min": 3}}`, `{"f444w": {"mag_max": 27}}`); the row
  -- carries line_columns / band_columns maps and a sort key may be
  -- 'line_snr:<line>', 'band_mag:<band>' or 'band_snr:<band>'.
  p_line_columns JSONB DEFAULT NULL,
  p_band_columns JSONB DEFAULT NULL,
  p_measurements_display_only BOOLEAN DEFAULT false
)
RETURNS TABLE(
  targets JSONB, total_count BIGINT, page INTEGER, page_size INTEGER,
  -- T2-F: has_more is exact (one row past the page is fetched and dropped), so
  -- cursor walks end without a trailing empty request.
  has_more BOOLEAN, next_sort_text TEXT, next_sort_num DOUBLE PRECISION, next_tiebreak TEXT[]
)
LANGUAGE plpgsql STABLE
SET plan_cache_mode = 'force_custom_plan'
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.get_filtered_spectra_paginated TO authenticated;
GRANT EXECUTE ON FUNCTION public.get_filtered_spectra_paginated TO service_role;


-- =============================================================================
-- get_filtered_objects_paginated
-- (one row per unique sky position, cross-matched across programs)
-- =============================================================================

DROP FUNCTION IF EXISTS public.get_filtered_objects_paginated;

CREATE OR REPLACE FUNCTION public.get_filtered_objects_paginated(
  p_program_slugs TEXT[],
  p_filter_programs TEXT[] DEFAULT NULL,
  p_fields TEXT[] DEFAULT NULL,
  p_gratings TEXT[] DEFAULT NULL,
  p_gratings_mode TEXT DEFAULT 'any',
  p_observations TEXT[] DEFAULT NULL,
  p_redshift_quality INTEGER[] DEFAULT NULL,
  p_redshift_min DOUBLE PRECISION DEFAULT NULL,
  p_redshift_max DOUBLE PRECISION DEFAULT NULL,
  p_max_snr_min DOUBLE PRECISION DEFAULT NULL,
  p_max_snr_max DOUBLE PRECISION DEFAULT NULL,
  p_max_exposure_time_min DOUBLE PRECISION DEFAULT NULL,
  p_max_exposure_time_max DOUBLE PRECISION DEFAULT NULL,
  p_search TEXT DEFAULT NULL,
  p_inspected_only BOOLEAN DEFAULT NULL,
  p_needs_review BOOLEAN DEFAULT NULL,
  p_list_ids INTEGER[] DEFAULT NULL,
  p_list_ids_mode TEXT DEFAULT 'any',
  p_coord_ra DOUBLE PRECISION DEFAULT NULL,
  p_coord_dec DOUBLE PRECISION DEFAULT NULL,
  p_radius_degrees DOUBLE PRECISION DEFAULT NULL,
  p_has_photometry BOOLEAN DEFAULT NULL,
  p_photo_z_min DOUBLE PRECISION DEFAULT NULL,
  p_photo_z_max DOUBLE PRECISION DEFAULT NULL,
  p_comment_search TEXT DEFAULT NULL,
  p_comment_search_scope TEXT DEFAULT NULL,
  p_comment_user_id UUID DEFAULT NULL,
  p_sort_column TEXT DEFAULT 'object_name',
  p_sort_direction TEXT DEFAULT 'asc',
  p_page INTEGER DEFAULT 1,
  p_page_size INTEGER DEFAULT 50,
  p_include_unpublished BOOLEAN DEFAULT false,
  -- Emission-line filter (lines):
  -- catalog line name (a doublet total such as CIII1908, or a single line),
  -- S/N bounds, and whether fits whose inspected redshift has since moved
  -- count. Sort column 'line_snr' is accepted only with p_line set.
  p_line TEXT DEFAULT NULL,
  p_line_snr_min DOUBLE PRECISION DEFAULT NULL,
  p_line_snr_max DOUBLE PRECISION DEFAULT NULL,
  p_line_include_stale BOOLEAN DEFAULT false,
  -- Photometry band filter (photometry): a catalog band name as
  -- it appears in the photometry payload (e.g. f444w), an AB-magnitude window
  -- and/or an S/N window, both open-ended when a bound is NULL. Sort columns
  -- 'band_mag' / 'band_snr' are accepted only with p_band set.
  p_band TEXT DEFAULT NULL,
  p_band_mag_min DOUBLE PRECISION DEFAULT NULL,
  p_band_mag_max DOUBLE PRECISION DEFAULT NULL,
  p_band_snr_min DOUBLE PRECISION DEFAULT NULL,
  p_band_snr_max DOUBLE PRECISION DEFAULT NULL,
  -- Perf T1-5 (#501): see get_filtered_spectra_paginated. -1 when skipped.
  p_include_count BOOLEAN DEFAULT true,
  -- Perf T2-F (#511): keyset cursor for /api/v1/objects — see
  -- get_filtered_spectra_paginated for the contract. Tiebreak is [object_name]
  -- (UNIQUE, so the ORDER BY tail is a total order).
  p_after_sort_text TEXT DEFAULT NULL,
  p_after_sort_num DOUBLE PRECISION DEFAULT NULL,
  p_after_tiebreak TEXT[] DEFAULT NULL,
  -- Whose lists the 'lists' field may show when the service role calls
  -- (/api/v1/objects, which bypasses RLS). Ignored under a user JWT, where RLS
  -- on object_lists decides. NULL under the service role shows public lists only.
  p_viewer_id UUID DEFAULT NULL,
  -- Catalog Read Model phase 3: the objects a predicate tree selected
  -- (catalog_query_objects); NULL = no tree. The tree ran under RLS already,
  -- so this is a plain membership test on top of the legacy conjuncts.
  p_object_ids INTEGER[] DEFAULT NULL,
  -- With a tree, p_line / p_band only choose the displayed measurement (the
  -- Line S/N / Mag columns and sort keys) and p_coord_* only the distance
  -- reference (the distance column and sort); none of them narrows the
  -- tree's selection (Codex on #659).
  -- Several Line S/N / Mag columns at once (phase 3c, #660): display only.
  -- JSON maps of the asked keys, each with the window that admitted the row
  -- (`{"Halpha": {"snr_min": 3}}`, `{"f444w": {"mag_max": 27}}`); the row
  -- carries line_columns / band_columns maps and a sort key may be
  -- 'line_snr:<line>', 'band_mag:<band>' or 'band_snr:<band>'.
  p_line_columns JSONB DEFAULT NULL,
  p_band_columns JSONB DEFAULT NULL,
  p_measurements_display_only BOOLEAN DEFAULT false
)
RETURNS TABLE(
  targets JSONB, total_count BIGINT, page INTEGER, page_size INTEGER,
  has_more BOOLEAN, next_sort_text TEXT, next_sort_num DOUBLE PRECISION, next_tiebreak TEXT[]
)
LANGUAGE plpgsql STABLE
SET plan_cache_mode = 'force_custom_plan'
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.get_filtered_objects_paginated TO authenticated;
GRANT EXECUTE ON FUNCTION public.get_filtered_objects_paginated TO service_role;


-- =============================================================================
-- Catalog query: the predicate tree (Catalog Read Model phase 3)
-- =============================================================================
-- One query language for the catalog, carried as JSON in the portal URL (?q=)
-- and on the v1 API (q=). A tree of three node kinds:
--
--   group      {"and": [node, ...]} | {"or": [node, ...]}
--   predicate  {"col": "<column>", "op": "<op>", "v": <value>}
--              on a column of the table the node is evaluated against
--   exists     {"exists": "<child table>", "where": [node, ...], "not": bool}
--              "the row has a <child> row such that ..." (where = implicit AND;
--              its nodes are evaluated against the child); "not" negates
--   cone       {"cone": {"ra": deg, "dec": deg, "radius": deg}} on a table
--              with ra / dec
--
-- Compiled server-side to SQL text against a whitelist of tables, columns,
-- operators and value types (catalog_query_whitelist), with every value
-- rendered through quote_literal / a numeric cast and every identifier taken
-- from the whitelist, never from the tree. Executed SECURITY INVOKER, so RLS
-- gates every table it touches exactly as a direct query would, and the text
-- it produces is the SQL a scientist could run against the same tables in
-- psql ("copy as SQL" in the portal shows it). It reads the base tables. A
-- release is queried by the same compiler against its own schema
-- (release_query, 'rel:<schema>').
--
-- The two list RPCs keep their row shapes: catalog_match_ids() selects the
-- matching root ids, and catalog_query_objects / catalog_query_spectra hand
-- them to get_filtered_objects_paginated / get_filtered_spectra_paginated as
-- p_object_ids / p_spectrum_ids, so sorting, paging, the keyset cursor, the
-- member aggregates and the Line S/N / Mag columns are the same code path.
-- check_catalog_query.sql guards the whitelist, the semantics, the parity
-- with the legacy filters and the RLS scoping.

-- The whitelist: table -> column -> type. Types decide the operators and the
-- literal rendering: num, int, text, bool, ts, text[], int[], bits (an
-- integer bitmask: anybits / allbits / nobits). Deliberately absent from
-- objects: programs, gratings, observations, n_targets, n_spectra. They are
-- deploy-time aggregates over ALL members, hidden ones included, so a
-- predicate on them would probe membership the caller cannot see (Codex on
-- #659); the scoped form is an exists over targets or spectra, which the
-- portal's builder emits for them.
CREATE OR REPLACE FUNCTION public.catalog_query_whitelist()
RETURNS jsonb
LANGUAGE sql IMMUTABLE
AS $$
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
$$;

COMMENT ON FUNCTION public.catalog_query_whitelist() IS 'The tables, columns and value types a predicate tree may name (Catalog Read Model phase 3). The only source of identifiers in the compiled SQL; mirrored by the portal''s leaf catalogue.';

-- How a child table correlates with its parent, by (parent, child). Templates
-- name tables as {T:name} (rendered as the live table or a release schema's),
-- the child alias as {c} and the parent alias as {p}; helper joins take the
-- child alias plus a suffix. The parent key is always on the parent alias.
CREATE OR REPLACE FUNCTION public.catalog_query_correlations()
RETURNS jsonb
LANGUAGE sql IMMUTABLE
AS $$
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
$$;

COMMENT ON FUNCTION public.catalog_query_correlations() IS 'How an exists node joins its child table to the row it is evaluated against (Catalog Read Model phase 3): the FROM ... WHERE fragment per (parent, child), with the parent key on the parent alias.';

-- One literal of the given whitelist type, from a jsonb scalar. Numbers come
-- out of jsonb as numeric text (never an injection vector); everything else
-- goes through quote_literal.
CREATE OR REPLACE FUNCTION public.catalog_query_literal(p_v jsonb, p_type text)
RETURNS text
LANGUAGE plpgsql IMMUTABLE
AS $$
DECLARE
  t text := jsonb_typeof(p_v);
BEGIN
  IF p_v IS NULL OR t = 'null' THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: a null value needs is_null / not_null';
  END IF;
  CASE p_type
    WHEN 'num' THEN
      IF t <> 'number' THEN RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: expected a number, got %s', t); END IF;
      RETURN format('(%s)::double precision', p_v #>> '{}');
    WHEN 'int', 'bits' THEN
      IF t <> 'number' OR (p_v #>> '{}') !~ '^-?[0-9]+$' THEN RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: expected an integer, got %s', p_v); END IF;
      -- a value past 32 bits is a bigint (a file size over 2 GB in a
      -- release's files table); every 'int' column compares with either
      IF abs((p_v #>> '{}')::numeric) > 2147483647 THEN
        IF abs((p_v #>> '{}')::numeric) > 9223372036854775807 THEN
          RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: integer out of range: %s', p_v);
        END IF;
        RETURN format('(%s)::bigint', p_v #>> '{}');
      END IF;
      RETURN format('(%s)::integer', p_v #>> '{}');
    WHEN 'text' THEN
      IF t <> 'string' THEN RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: expected a string, got %s', t); END IF;
      RETURN quote_literal(p_v #>> '{}');
    WHEN 'bool' THEN
      IF t <> 'boolean' THEN RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: expected a boolean, got %s', t); END IF;
      RETURN CASE WHEN (p_v #>> '{}')::boolean THEN 'true' ELSE 'false' END;
    WHEN 'ts' THEN
      IF t <> 'string' THEN RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: expected a timestamp string, got %s', t); END IF;
      RETURN format('%L::timestamptz', (p_v #>> '{}')::timestamptz);
    ELSE
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: no scalar of type %s', p_type);
  END CASE;
END;
$$;

-- An ARRAY[...] literal of the element type, from a non-empty jsonb array.
CREATE OR REPLACE FUNCTION public.catalog_query_array_literal(p_v jsonb, p_elem_type text)
RETURNS text
LANGUAGE plpgsql IMMUTABLE
AS $$
DECLARE
  parts text[];
  e jsonb;
BEGIN
  IF p_v IS NULL OR jsonb_typeof(p_v) <> 'array' OR jsonb_array_length(p_v) = 0 THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: expected a non-empty array';
  END IF;
  IF jsonb_array_length(p_v) > 500 THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: at most 500 values in an array';
  END IF;
  FOR e IN SELECT jsonb_array_elements(p_v) LOOP
    parts := array_append(parts, public.catalog_query_literal(e, p_elem_type));
  END LOOP;
  -- (an integer array holding a value past 32 bits is a bigint array)
  IF p_elem_type IN ('int', 'bits') AND EXISTS (SELECT 1 FROM unnest(parts) x WHERE x LIKE '%::bigint') THEN
    RETURN format('ARRAY[%s]::bigint[]', array_to_string(parts, ', '));
  END IF;
  RETURN format('ARRAY[%s]::%s[]', array_to_string(parts, ', '),
                CASE p_elem_type WHEN 'num' THEN 'double precision' WHEN 'int' THEN 'integer' WHEN 'bits' THEN 'integer'
                                 WHEN 'text' THEN 'text' WHEN 'bool' THEN 'boolean' WHEN 'ts' THEN 'timestamptz' END);
END;
$$;

-- The caller's explicit access scope on one table (Catalog Read Model phase
-- 3; Codex on #659). The tree runs SECURITY INVOKER, so a signed-in caller's
-- RLS already gates every table it touches; the v1 bearer routes, though, run
-- on the service-role client, which RLS does not touch. They pass the key's
-- user's scope explicitly, exactly as the legacy list RPCs take it
-- (p_program_slugs / p_include_unpublished, plus the viewer for lists), and
-- this appends a copy of each table's read policy to every table reference:
-- the root and every exists child. NULL scope = RLS alone. Keep in step with
-- policies.sql (check_catalog_query.sql asserts the service role with a
-- viewer's scope selects what the viewer selects).
CREATE OR REPLACE FUNCTION public.catalog_query_scope_sql(p_table text, p_alias text, p_catalog text, p_scope jsonb)
RETURNS text
LANGUAGE plpgsql IMMUTABLE
AS $$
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
$$;
REVOKE ALL ON FUNCTION public.catalog_query_scope_sql(text, text, text, jsonb) FROM PUBLIC, anon;

-- One node, evaluated against table p_table under alias p_alias. p_catalog is
-- 'live' or 'rel:<schema>' (which table names the {T:...} tokens render
-- to; a release schema also brings its own whitelist and correlations); p_depth
-- bounds nesting, p_idx is the node's index among its siblings (aliases are
-- x<depth>_<idx>: unique within a scope, and each nesting level is its own
-- subquery scope).
CREATE OR REPLACE FUNCTION public.catalog_query_node_sql(
  p_node jsonb, p_table text, p_alias text, p_catalog text, p_depth integer, p_idx integer, p_scope jsonb DEFAULT NULL
)
RETURNS text
LANGUAGE plpgsql STABLE
AS $$
DECLARE
  wl jsonb := public.catalog_query_whitelist();
  cols jsonb;
  parts text[] := '{}';
  child jsonb;
  i integer := 0;
  v_col text;
  v_type text;
  v_op text;
  v_val jsonb;
  v_lhs text;
  v_child text;
  v_tmpl text;
  v_alias text;
  v_where text;
  v_cone jsonb;
  v_ra text; v_dec text; v_r text;
BEGIN
  IF p_depth > 6 THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: tree nested deeper than 6 levels';
  END IF;
  IF p_node IS NULL OR jsonb_typeof(p_node) <> 'object' THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: every node is a JSON object';
  END IF;
  -- a release schema ('rel:<schema>'): its own columns are the whitelist
  IF p_catalog LIKE 'rel:%' THEN
    wl := public.release_query_whitelist(substr(p_catalog, 5));
  END IF;
  cols := wl -> p_table;
  IF cols IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: unknown table %s', p_table);
  END IF;

  -- group ---------------------------------------------------------------
  IF p_node ? 'and' OR p_node ? 'or' THEN
    child := COALESCE(p_node -> 'and', p_node -> 'or');
    IF jsonb_typeof(child) <> 'array' OR jsonb_array_length(child) = 0 THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: a group is a non-empty array of nodes';
    END IF;
    IF jsonb_array_length(child) > 50 THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: at most 50 nodes in a group';
    END IF;
    FOR v_val IN SELECT jsonb_array_elements(child) LOOP
      i := i + 1;
      parts := array_append(parts, public.catalog_query_node_sql(v_val, p_table, p_alias, p_catalog, p_depth + 1, i, p_scope));
    END LOOP;
    RETURN '(' || array_to_string(parts, CASE WHEN p_node ? 'and' THEN ' AND ' ELSE ' OR ' END) || ')';
  END IF;

  -- cone ----------------------------------------------------------------
  IF p_node ? 'cone' THEN
    IF NOT (cols ? 'ra' AND cols ? 'dec') THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: %s has no sky position for a cone', p_table);
    END IF;
    v_cone := p_node -> 'cone';
    v_ra := public.catalog_query_literal(v_cone -> 'ra', 'num');
    v_dec := public.catalog_query_literal(v_cone -> 'dec', 'num');
    v_r := public.catalog_query_literal(v_cone -> 'radius', 'num');
    IF (v_cone ->> 'radius')::double precision <= 0 OR (v_cone ->> 'radius')::double precision > 10 THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: cone radius must be in (0, 10] degrees';
    END IF;
    -- a box pre-filter the index can use, then the Haversine cut decides
    -- (periodic in RA by construction). The RA half-width is the exact one of
    -- a small circle, asin(sin r / cos dec) (the 1/cos(dec) stretch the list
    -- RPCs use under-reaches for wide cones away from the equator; Codex on
    -- #659), dropped where the cone reaches a pole, and the box is repeated
    -- one turn either side so a cone straddling RA = 0 keeps both edges.
    RETURN format(
      '((ABS(%2$s) + %3$s >= 90 '
      'OR %1$I.ra BETWEEN (%4$s - %5$s) AND (%4$s + %5$s) '
      'OR %1$I.ra BETWEEN (%4$s - 360 - %5$s) AND (%4$s - 360 + %5$s) '
      'OR %1$I.ra BETWEEN (%4$s + 360 - %5$s) AND (%4$s + 360 + %5$s)) '
      'AND %1$I.dec BETWEEN (%2$s - %3$s) AND (%2$s + %3$s) '
      'AND 2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(%1$I.dec - %2$s) / 2), 2) + COS(RADIANS(%2$s)) * COS(RADIANS(%1$I.dec)) * POWER(SIN(RADIANS(%1$I.ra - %4$s) / 2), 2)))) <= %3$s)',
      p_alias, v_dec, v_r, v_ra,
      format('DEGREES(ASIN(LEAST(1, SIN(RADIANS(%s)) / GREATEST(COS(RADIANS(%s)), 1e-6))))', v_r, v_dec));
  END IF;

  -- exists --------------------------------------------------------------
  IF p_node ? 'exists' THEN
    v_child := p_node ->> 'exists';
    v_tmpl := CASE WHEN p_catalog LIKE 'rel:%' THEN public.release_query_correlations(substr(p_catalog, 5))
                   ELSE public.catalog_query_correlations() END -> p_table ->> v_child;
    IF v_tmpl IS NULL THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: %s has no %s to test', p_table, COALESCE(v_child, '(missing)'));
    END IF;
    v_alias := format('x%s_%s', p_depth, p_idx);
    v_tmpl := replace(replace(v_tmpl, '{c}', v_alias), '{p}', p_alias);
    -- table tokens: the live base tables, or the tables of a release schema
    v_tmpl := regexp_replace(v_tmpl, '\{T:([a-z_]+)\}',
                CASE WHEN p_catalog LIKE 'rel:%' THEN format('%I', substr(p_catalog, 5)) || '.\1'
                     ELSE 'public.\1' END, 'g');
    v_where := '';
    IF p_node ? 'where' THEN
      child := p_node -> 'where';
      IF jsonb_typeof(child) <> 'array' THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: "where" is an array of nodes';
      END IF;
      IF jsonb_array_length(child) > 0 THEN
        v_where := ' AND ' || public.catalog_query_node_sql(jsonb_build_object('and', child), v_child, v_alias, p_catalog, p_depth + 1, 1, p_scope);
      END IF;
    END IF;
    RETURN format('%sEXISTS (SELECT 1 FROM %s%s%s)',
                  CASE WHEN COALESCE((p_node ->> 'not')::boolean, false) THEN 'NOT ' ELSE '' END,
                  v_tmpl, public.catalog_query_scope_sql(v_child, v_alias, p_catalog, p_scope), v_where);
  END IF;

  -- predicate -----------------------------------------------------------
  IF NOT (p_node ? 'col' AND p_node ? 'op') THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: unrecognised node %s', left(p_node::text, 200));
  END IF;
  v_col := p_node ->> 'col';
  IF position('.' in v_col) > 0 THEN
    IF split_part(v_col, '.', 1) <> p_table THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: %s is not a column of %s', v_col, p_table);
    END IF;
    v_col := split_part(v_col, '.', 2);
  END IF;
  v_type := cols ->> v_col;
  IF v_type IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: %s has no column %s', p_table, v_col);
  END IF;
  v_op := p_node ->> 'op';
  v_val := p_node -> 'v';
  v_lhs := format('%I.%I', p_alias, v_col);

  -- a snapshot's stored-value column (dr_snapshot_stored_columns), which the
  -- caller cannot read: the objects whose stored value satisfies the
  -- predicate. A row matches the one exactly when it matches the other (the
  -- tree negates no predicate). dr_snapshot_stored_match compiles the
  -- predicate itself under the alias stored_o.
  IF p_catalog LIKE 'rel:snap\_%' AND p_table = 'objects' AND p_alias <> 'stored_o'
     AND v_col = ANY (public.dr_snapshot_stored_columns()) THEN
    RETURN format('%I.object_id = ANY (%L::integer[])', p_alias,
                  public.dr_snapshot_stored_match(substr(p_catalog, 5), p_node)::text);
  END IF;

  IF v_op = 'is_null' THEN RETURN v_lhs || ' IS NULL'; END IF;
  IF v_op = 'not_null' THEN RETURN v_lhs || ' IS NOT NULL'; END IF;

  CASE v_type
    WHEN 'num', 'int', 'ts' THEN
      CASE v_op
        WHEN 'eq'  THEN RETURN format('%s = %s', v_lhs, public.catalog_query_literal(v_val, v_type));
        WHEN 'neq' THEN RETURN format('%s <> %s', v_lhs, public.catalog_query_literal(v_val, v_type));
        WHEN 'gt'  THEN RETURN format('%s > %s', v_lhs, public.catalog_query_literal(v_val, v_type));
        WHEN 'gte' THEN RETURN format('%s >= %s', v_lhs, public.catalog_query_literal(v_val, v_type));
        WHEN 'lt'  THEN RETURN format('%s < %s', v_lhs, public.catalog_query_literal(v_val, v_type));
        WHEN 'lte' THEN RETURN format('%s <= %s', v_lhs, public.catalog_query_literal(v_val, v_type));
        WHEN 'between' THEN
          -- [lo, hi], either end null for open
          IF jsonb_typeof(v_val) <> 'array' OR jsonb_array_length(v_val) <> 2 THEN
            RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: between takes [lo, hi]';
          END IF;
          IF jsonb_typeof(v_val -> 0) = 'null' AND jsonb_typeof(v_val -> 1) = 'null' THEN
            RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: between needs at least one bound';
          END IF;
          IF jsonb_typeof(v_val -> 0) = 'null' THEN
            RETURN format('%s <= %s', v_lhs, public.catalog_query_literal(v_val -> 1, v_type));
          ELSIF jsonb_typeof(v_val -> 1) = 'null' THEN
            RETURN format('%s >= %s', v_lhs, public.catalog_query_literal(v_val -> 0, v_type));
          END IF;
          RETURN format('%s BETWEEN %s AND %s', v_lhs, public.catalog_query_literal(v_val -> 0, v_type), public.catalog_query_literal(v_val -> 1, v_type));
        WHEN 'in'  THEN RETURN format('%s = ANY(%s)', v_lhs, public.catalog_query_array_literal(v_val, v_type));
        WHEN 'nin' THEN RETURN format('NOT (%s = ANY(%s))', v_lhs, public.catalog_query_array_literal(v_val, v_type));
        ELSE RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: %s does not apply to %s.%s', v_op, p_table, v_col);
      END CASE;
    WHEN 'text' THEN
      CASE v_op
        WHEN 'eq'    THEN RETURN format('%s = %s', v_lhs, public.catalog_query_literal(v_val, 'text'));
        WHEN 'neq'   THEN RETURN format('%s <> %s', v_lhs, public.catalog_query_literal(v_val, 'text'));
        WHEN 'in'    THEN RETURN format('%s = ANY(%s)', v_lhs, public.catalog_query_array_literal(v_val, 'text'));
        WHEN 'nin'   THEN RETURN format('NOT (%s = ANY(%s))', v_lhs, public.catalog_query_array_literal(v_val, 'text'));
        WHEN 'ilike' THEN RETURN format('%s ILIKE %s', v_lhs, public.catalog_query_literal(v_val, 'text'));
        ELSE RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: %s does not apply to %s.%s', v_op, p_table, v_col);
      END CASE;
    WHEN 'bool' THEN
      CASE v_op
        WHEN 'eq'  THEN RETURN format('%s = %s', v_lhs, public.catalog_query_literal(v_val, 'bool'));
        WHEN 'neq' THEN RETURN format('%s <> %s', v_lhs, public.catalog_query_literal(v_val, 'bool'));
        ELSE RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: %s does not apply to %s.%s', v_op, p_table, v_col);
      END CASE;
    WHEN 'text[]', 'int[]' THEN
      CASE v_op
        WHEN 'overlaps' THEN RETURN format('%s && %s', v_lhs, public.catalog_query_array_literal(v_val, rtrim(v_type, '[]')));
        WHEN 'contains' THEN RETURN format('%s @> %s', v_lhs, public.catalog_query_array_literal(v_val, rtrim(v_type, '[]')));
        WHEN 'has'      THEN RETURN format('%s = ANY(%s)', public.catalog_query_literal(v_val, rtrim(v_type, '[]')), v_lhs);
        WHEN 'nhas'     THEN RETURN format('NOT (%s = ANY(%s))', public.catalog_query_literal(v_val, rtrim(v_type, '[]')), v_lhs);
        ELSE RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: %s does not apply to %s.%s', v_op, p_table, v_col);
      END CASE;
    WHEN 'bits' THEN
      CASE v_op
        WHEN 'anybits' THEN RETURN format('(COALESCE(%s, 0) & %s) <> 0', v_lhs, public.catalog_query_literal(v_val, 'bits'));
        WHEN 'allbits' THEN RETURN format('(COALESCE(%s, 0) & %s) = %s', v_lhs, public.catalog_query_literal(v_val, 'bits'), public.catalog_query_literal(v_val, 'bits'));
        WHEN 'nobits'  THEN RETURN format('(COALESCE(%s, 0) & %s) = 0', v_lhs, public.catalog_query_literal(v_val, 'bits'));
        WHEN 'eq'      THEN RETURN format('COALESCE(%s, 0) = %s', v_lhs, public.catalog_query_literal(v_val, 'bits'));
        ELSE RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: %s does not apply to %s.%s', v_op, p_table, v_col);
      END CASE;
    ELSE
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: unhandled type %s', v_type);
  END CASE;
END;
$$;

-- The compiled WHERE predicate of a tree over root table p_root, aliased r,
-- for the live catalog. What the portal shows under
-- "copy as SQL".
CREATE OR REPLACE FUNCTION public.catalog_tree_sql(
  p_tree jsonb, p_root text DEFAULT 'objects',
  p_program_slugs text[] DEFAULT NULL, p_include_unpublished boolean DEFAULT false, p_viewer_id uuid DEFAULT NULL
)
RETURNS text
LANGUAGE plpgsql STABLE
AS $$
DECLARE
  v_scope jsonb := CASE WHEN p_program_slugs IS NULL THEN NULL
                        ELSE jsonb_build_object('slugs', to_jsonb(p_program_slugs), 'unpub', COALESCE(p_include_unpublished, false), 'viewer', p_viewer_id) END;
BEGIN
  IF p_root NOT IN ('objects', 'spectra', 'targets') THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: root must be objects, spectra or targets, not %s', p_root);
  END IF;
  IF p_tree IS NULL OR jsonb_typeof(p_tree) <> 'object' THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: the tree is a JSON object';
  END IF;
  IF length(p_tree::text) > 20000 THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: tree larger than 20 kB';
  END IF;
  -- "v" at the root is the tree version only on a group (a root predicate's
  -- "v" is its value)
  IF (p_tree ? 'and' OR p_tree ? 'or') AND (p_tree ->> 'v') IS NOT NULL AND (p_tree ->> 'v') <> '1' THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('catalog_query: unknown tree version %s', p_tree ->> 'v');
  END IF;
  -- the root's own scope, then the tree (each exists child carries its own)
  RETURN public.catalog_query_node_sql(CASE WHEN p_tree ? 'and' OR p_tree ? 'or' THEN p_tree - 'v' ELSE p_tree END, p_root, 'r', 'live', 0, 1, v_scope)
         || public.catalog_query_scope_sql(p_root, 'r', 'live', v_scope);
EXCEPTION
  -- a value that passed the shape check but not its cast (a timestamp that
  -- is not one, a "not" that is not a boolean) is the caller's error too:
  -- every data exception leaves as 22023, so the routes answer 400
  WHEN data_exception THEN
    IF SQLSTATE = '22023' THEN RAISE; END IF;
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'catalog_query: invalid value: ' || SQLERRM;
END;
$$;

COMMENT ON FUNCTION public.catalog_tree_sql(jsonb, text, text[], boolean, uuid) IS 'Compiles a predicate tree (Catalog Read Model phase 3) to the SQL WHERE text it runs as, over the root table aliased r; every identifier from the whitelist, every value quoted. With p_program_slugs the caller''s explicit access scope is appended to every table the tree touches (the bearer routes, whose client RLS does not gate); without it RLS alone decides. Raises 22023 (invalid_parameter_value) on anything the whitelist does not allow.';
REVOKE ALL ON FUNCTION public.catalog_tree_sql(jsonb, text, text[], boolean, uuid) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.catalog_tree_sql(jsonb, text, text[], boolean, uuid) TO authenticated, service_role;
REVOKE ALL ON FUNCTION public.catalog_query_whitelist() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.catalog_query_whitelist() TO authenticated, service_role;
REVOKE ALL ON FUNCTION public.catalog_query_correlations() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.catalog_query_correlations() TO authenticated, service_role;
REVOKE ALL ON FUNCTION public.catalog_query_literal(jsonb, text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.catalog_query_array_literal(jsonb, text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.catalog_query_node_sql(jsonb, text, text, text, integer, integer, jsonb) FROM PUBLIC, anon;

-- The ids of the root rows a tree selects, under the caller's RLS, from the
-- live tables. SECURITY INVOKER on purpose: this is
-- the query a scientist could type, and it must see what they see.
CREATE OR REPLACE FUNCTION public.catalog_match_ids(
  p_root text, p_tree jsonb,
  p_program_slugs text[] DEFAULT NULL, p_include_unpublished boolean DEFAULT false, p_viewer_id uuid DEFAULT NULL
)
RETURNS integer[]
LANGUAGE plpgsql STABLE
SET search_path = public
AS $$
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
$$;

COMMENT ON FUNCTION public.catalog_match_ids(text, jsonb, text[], boolean, uuid) IS 'The ids of the objects / spectra / targets a predicate tree selects (Catalog Read Model phase 3), evaluated under the caller''s RLS against the live tables, plus the explicit scope (p_program_slugs / p_include_unpublished / p_viewer_id) a service-role caller must pass. Feeds the list RPCs'' p_object_ids / p_spectrum_ids.';
REVOKE ALL ON FUNCTION public.catalog_match_ids(text, jsonb, text[], boolean, uuid) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.catalog_match_ids(text, jsonb, text[], boolean, uuid) TO authenticated, service_role;

-- The objects list for a tree: the same rows, sort, paging, cursor and
-- columns as get_filtered_objects_paginated, selected by the tree. p_line /
-- p_band and their bounds are display knobs (the Line S/N and Mag columns and
-- their sort keys; p_measurements_display_only keeps them from filtering), the
-- portal passes the first line / band condition's. p_program_slugs /
-- p_include_unpublished / p_viewer_id are the explicit scope the tree runs
-- under for a service-role caller (the bearer routes), as for the legacy RPC.
CREATE OR REPLACE FUNCTION public.catalog_query_objects(
  p_tree jsonb,
  p_program_slugs TEXT[],
  p_include_unpublished BOOLEAN DEFAULT false,
  p_search TEXT DEFAULT NULL,
  p_sort_column TEXT DEFAULT 'object_name',
  p_sort_direction TEXT DEFAULT 'asc',
  p_page INTEGER DEFAULT 1,
  p_page_size INTEGER DEFAULT 50,
  p_include_count BOOLEAN DEFAULT true,
  p_after_sort_text TEXT DEFAULT NULL,
  p_after_sort_num DOUBLE PRECISION DEFAULT NULL,
  p_after_tiebreak TEXT[] DEFAULT NULL,
  p_viewer_id UUID DEFAULT NULL,
  p_line TEXT DEFAULT NULL,
  p_line_snr_min DOUBLE PRECISION DEFAULT NULL,
  p_line_snr_max DOUBLE PRECISION DEFAULT NULL,
  p_line_include_stale BOOLEAN DEFAULT false,
  p_band TEXT DEFAULT NULL,
  p_band_mag_min DOUBLE PRECISION DEFAULT NULL,
  p_band_mag_max DOUBLE PRECISION DEFAULT NULL,
  p_band_snr_min DOUBLE PRECISION DEFAULT NULL,
  p_band_snr_max DOUBLE PRECISION DEFAULT NULL,
  -- Several Line S/N / Mag columns at once (phase 3c, #660): display only.
  -- JSON maps of the asked keys, each with the window that admitted the row
  -- (`{"Halpha": {"snr_min": 3}}`, `{"f444w": {"mag_max": 27}}`); the row
  -- carries line_columns / band_columns maps and a sort key may be
  -- 'line_snr:<line>', 'band_mag:<band>' or 'band_snr:<band>'.
  p_line_columns JSONB DEFAULT NULL,
  p_band_columns JSONB DEFAULT NULL,
  -- the distance reference: the 'distance' column and sort measure from here
  -- (the portal passes the tree's cone centre); required for sort = distance
  p_coord_ra DOUBLE PRECISION DEFAULT NULL,
  p_coord_dec DOUBLE PRECISION DEFAULT NULL,
  -- the list RPC's comment search, forwarded as is (comments are not a tree thing)
  p_comment_search TEXT DEFAULT NULL,
  p_comment_search_scope TEXT DEFAULT NULL,
  p_comment_user_id UUID DEFAULT NULL
)
RETURNS TABLE(
  targets JSONB, total_count BIGINT, page INTEGER, page_size INTEGER,
  has_more BOOLEAN, next_sort_text TEXT, next_sort_num DOUBLE PRECISION, next_tiebreak TEXT[]
)
LANGUAGE plpgsql STABLE
SET search_path = public
SET plan_cache_mode = 'force_custom_plan'
SET jit = 'off'
AS $$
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
$$;

COMMENT ON FUNCTION public.catalog_query_objects(jsonb, text[], boolean, text, text, text, integer, integer, boolean, text, double precision, text[], uuid, text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, double precision, double precision, text, text, uuid) IS 'The objects list for a predicate tree (Catalog Read Model phase 3): the tree compiled into one selection that gives the count and the page in get_filtered_objects_paginated''s order, the page''s rows filled by key lookups, so the row shape, sort, paging and cursor are the legacy RPC''s (a line / band sort goes through catalog_match_ids() and get_filtered_objects_paginated(p_object_ids := ...)). p_line / p_band only drive the Line S/N and Mag columns and sorts, p_coord_ra / p_coord_dec only the distance column and sort (the legacy RPC runs with p_measurements_display_only, so none of them filters). The explicit scope goes through to the tree for a service-role caller.';
REVOKE ALL ON FUNCTION public.catalog_query_objects(jsonb, text[], boolean, text, text, text, integer, integer, boolean, text, double precision, text[], uuid, text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, double precision, double precision, text, text, uuid) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.catalog_query_objects(jsonb, text[], boolean, text, text, text, integer, integer, boolean, text, double precision, text[], uuid, text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, double precision, double precision, text, text, uuid) TO authenticated, service_role;

-- The spectra twin.
CREATE OR REPLACE FUNCTION public.catalog_query_spectra(
  p_tree jsonb,
  p_program_slugs TEXT[],
  p_include_unpublished BOOLEAN DEFAULT false,
  p_search TEXT DEFAULT NULL,
  p_sort_column TEXT DEFAULT 'target_name',
  p_sort_direction TEXT DEFAULT 'asc',
  p_page INTEGER DEFAULT 1,
  p_page_size INTEGER DEFAULT 50,
  p_include_thumbnails BOOLEAN DEFAULT false,
  p_include_count BOOLEAN DEFAULT true,
  p_after_sort_text TEXT DEFAULT NULL,
  p_after_sort_num DOUBLE PRECISION DEFAULT NULL,
  p_after_tiebreak TEXT[] DEFAULT NULL,
  p_line TEXT DEFAULT NULL,
  p_line_snr_min DOUBLE PRECISION DEFAULT NULL,
  p_line_snr_max DOUBLE PRECISION DEFAULT NULL,
  p_line_include_stale BOOLEAN DEFAULT false,
  p_band TEXT DEFAULT NULL,
  p_band_mag_min DOUBLE PRECISION DEFAULT NULL,
  p_band_mag_max DOUBLE PRECISION DEFAULT NULL,
  p_band_snr_min DOUBLE PRECISION DEFAULT NULL,
  p_band_snr_max DOUBLE PRECISION DEFAULT NULL,
  -- Several Line S/N / Mag columns at once (phase 3c, #660): display only.
  -- JSON maps of the asked keys, each with the window that admitted the row
  -- (`{"Halpha": {"snr_min": 3}}`, `{"f444w": {"mag_max": 27}}`); the row
  -- carries line_columns / band_columns maps and a sort key may be
  -- 'line_snr:<line>', 'band_mag:<band>' or 'band_snr:<band>'.
  p_line_columns JSONB DEFAULT NULL,
  p_band_columns JSONB DEFAULT NULL,
  p_viewer_id UUID DEFAULT NULL,
  p_coord_ra DOUBLE PRECISION DEFAULT NULL,
  p_coord_dec DOUBLE PRECISION DEFAULT NULL,
  -- the list RPC's comment search, forwarded as is (comments are not a tree thing)
  p_comment_search TEXT DEFAULT NULL,
  p_comment_search_scope TEXT DEFAULT NULL,
  p_comment_user_id UUID DEFAULT NULL
)
RETURNS TABLE(
  targets JSONB, total_count BIGINT, page INTEGER, page_size INTEGER,
  has_more BOOLEAN, next_sort_text TEXT, next_sort_num DOUBLE PRECISION, next_tiebreak TEXT[]
)
LANGUAGE plpgsql STABLE
SET search_path = public
SET plan_cache_mode = 'force_custom_plan'
SET jit = 'off'
AS $$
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
$$;

COMMENT ON FUNCTION public.catalog_query_spectra(jsonb, text[], boolean, text, text, text, integer, integer, boolean, boolean, text, double precision, text[], text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, uuid, double precision, double precision, text, text, uuid) IS 'The spectra list for a predicate tree rooted at spectra (Catalog Read Model phase 3): the tree compiled into one selection that gives the count and the page in get_filtered_spectra_paginated''s order, the page''s rows filled by key lookups, in its row shape. A line / band sort goes through catalog_match_ids() and get_filtered_spectra_paginated(p_spectrum_ids := ...).';
REVOKE ALL ON FUNCTION public.catalog_query_spectra(jsonb, text[], boolean, text, text, text, integer, integer, boolean, boolean, text, double precision, text[], text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, uuid, double precision, double precision, text, text, uuid) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.catalog_query_spectra(jsonb, text[], boolean, text, text, text, integer, integer, boolean, boolean, text, double precision, text[], text, double precision, double precision, boolean, text, double precision, double precision, double precision, double precision, jsonb, jsonb, uuid, double precision, double precision, text, text, uuid) TO authenticated, service_role;


-- =============================================================================
-- get_filtered_object_ids
-- (lightweight: returns only object_name strings for map marker filtering)
-- =============================================================================

DROP FUNCTION IF EXISTS public.get_filtered_object_ids;

CREATE OR REPLACE FUNCTION public.get_filtered_object_ids(
  p_program_slugs TEXT[],
  p_filter_programs TEXT[] DEFAULT NULL,
  p_fields TEXT[] DEFAULT NULL,
  p_gratings TEXT[] DEFAULT NULL,
  p_gratings_mode TEXT DEFAULT 'any',
  p_observations TEXT[] DEFAULT NULL,
  p_redshift_quality INTEGER[] DEFAULT NULL,
  p_redshift_min DOUBLE PRECISION DEFAULT NULL,
  p_redshift_max DOUBLE PRECISION DEFAULT NULL,
  p_max_snr_min DOUBLE PRECISION DEFAULT NULL,
  p_max_snr_max DOUBLE PRECISION DEFAULT NULL,
  p_max_exposure_time_min DOUBLE PRECISION DEFAULT NULL,
  p_max_exposure_time_max DOUBLE PRECISION DEFAULT NULL,
  p_search TEXT DEFAULT NULL,
  p_inspected_only BOOLEAN DEFAULT NULL,
  p_needs_review BOOLEAN DEFAULT NULL,
  p_list_ids INTEGER[] DEFAULT NULL,
  p_list_ids_mode TEXT DEFAULT 'any',
  p_coord_ra DOUBLE PRECISION DEFAULT NULL,
  p_coord_dec DOUBLE PRECISION DEFAULT NULL,
  p_radius_degrees DOUBLE PRECISION DEFAULT NULL,
  p_has_photometry BOOLEAN DEFAULT NULL,
  p_photo_z_min DOUBLE PRECISION DEFAULT NULL,
  p_photo_z_max DOUBLE PRECISION DEFAULT NULL,
  p_comment_search TEXT DEFAULT NULL,
  p_comment_search_scope TEXT DEFAULT NULL,
  p_comment_user_id UUID DEFAULT NULL,
  p_sort_column TEXT DEFAULT 'object_name',
  p_sort_direction TEXT DEFAULT 'asc',
  p_include_unpublished BOOLEAN DEFAULT false,
  -- Emission-line filter (lines):
  -- catalog line name (a doublet total such as CIII1908, or a single line),
  -- S/N bounds, and whether fits whose inspected redshift has since moved
  -- count. Sort column 'line_snr' is accepted only with p_line set.
  p_line TEXT DEFAULT NULL,
  p_line_snr_min DOUBLE PRECISION DEFAULT NULL,
  p_line_snr_max DOUBLE PRECISION DEFAULT NULL,
  p_line_include_stale BOOLEAN DEFAULT false,
  -- Photometry band filter (photometry): a catalog band name as
  -- it appears in the photometry payload (e.g. f444w), an AB-magnitude window
  -- and/or an S/N window, both open-ended when a bound is NULL. Sort columns
  -- 'band_mag' / 'band_snr' are accepted only with p_band set.
  p_band TEXT DEFAULT NULL,
  p_band_mag_min DOUBLE PRECISION DEFAULT NULL,
  p_band_mag_max DOUBLE PRECISION DEFAULT NULL,
  p_band_snr_min DOUBLE PRECISION DEFAULT NULL,
  p_band_snr_max DOUBLE PRECISION DEFAULT NULL,
  -- Several Line S/N / Mag columns at once (phase 3c, #660): display only.
  -- JSON maps of the asked keys, each with the window that admitted the row
  -- (`{"Halpha": {"snr_min": 3}}`, `{"f444w": {"mag_max": 27}}`); the row
  -- carries line_columns / band_columns maps and a sort key may be
  -- 'line_snr:<line>', 'band_mag:<band>' or 'band_snr:<band>'.
  p_line_columns JSONB DEFAULT NULL,
  p_band_columns JSONB DEFAULT NULL,
  -- restrict to these ids: the objects a predicate tree selects (catalog_match_ids(); Catalog Read Model phase 3b)
  p_object_ids INTEGER[] DEFAULT NULL
)
RETURNS TABLE(object_name TEXT)
LANGUAGE plpgsql STABLE
SET plan_cache_mode = 'force_custom_plan'
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.get_filtered_object_ids TO authenticated;
GRANT EXECUTE ON FUNCTION public.get_filtered_object_ids TO service_role;



-- =============================================================================
-- get_adjacent_objects
-- =============================================================================
-- Prev/next ids and the 1-based position of one object within the filtered,
-- sorted catalog, for the object page's navigation arrows. Same filter
-- contract as get_filtered_objects_paginated (the web layer builds both
-- parameter sets from one function, web/lib/actions/filter-params.ts), and
-- the total order MUST match the list RPC's — sort key NULLS LAST, then
-- object_name ASC — or the arrows walk a different sequence than the table.
--
-- Perf T2-C (#506, audit DB-08): one pass instead of a materialized catalog.
-- The old body MATERIALIZED every filtered row with a dozen columns, then ran
-- three ordered LIMIT 1 subqueries and a count over that copy: 138 ms and a
-- temp spill (1 430 temp blocks, ~11 MB) on prod for two ids, on every object
-- page that missed the client's session cache. This is a single window pass
-- over a three-column projection (object_name + the two sort keys): LAG/LEAD
-- give the neighbours, ROW_NUMBER the position, COUNT(*) the total — one
-- scan, one in-memory sort, one WindowAgg, no temp. Measured on prod as a
-- standalone statement (non-admin, 27 400 visible objects): 125 ms for the
-- object_name sort, 107 ms for redshift, zero temp blocks. The remaining cost
-- is the filtered scan (~35 ms) plus the sort — text sorts pay ICU
-- collation on object names whose long shared prefixes defeat abbreviated
-- keys. Keyset probes on the object_name index were measured too (2–15 ms per
-- neighbour) but the position and total need the same filtered scan
-- regardless, and the one caller that could skip them (a client that already
-- knows its position) is served by the sessionStorage navigation cache
-- (web/lib/navigation-cache.ts) without any server call.
--
-- Returns (NULL, NULL, 0, 0) when the object is not in the filtered set.

DROP FUNCTION IF EXISTS public.get_adjacent_objects;

CREATE OR REPLACE FUNCTION public.get_adjacent_objects(
  p_current_object_name TEXT,
  p_program_slugs TEXT[],
  p_filter_programs TEXT[] DEFAULT NULL,
  p_fields TEXT[] DEFAULT NULL,
  p_gratings TEXT[] DEFAULT NULL,
  p_gratings_mode TEXT DEFAULT 'any',
  p_observations TEXT[] DEFAULT NULL,
  p_redshift_quality INTEGER[] DEFAULT NULL,
  p_redshift_min DOUBLE PRECISION DEFAULT NULL,
  p_redshift_max DOUBLE PRECISION DEFAULT NULL,
  p_max_snr_min DOUBLE PRECISION DEFAULT NULL,
  p_max_snr_max DOUBLE PRECISION DEFAULT NULL,
  p_max_exposure_time_min DOUBLE PRECISION DEFAULT NULL,
  p_max_exposure_time_max DOUBLE PRECISION DEFAULT NULL,
  p_search TEXT DEFAULT NULL,
  p_inspected_only BOOLEAN DEFAULT NULL,
  p_needs_review BOOLEAN DEFAULT NULL,
  p_list_ids INTEGER[] DEFAULT NULL,
  p_list_ids_mode TEXT DEFAULT 'any',
  p_coord_ra DOUBLE PRECISION DEFAULT NULL,
  p_coord_dec DOUBLE PRECISION DEFAULT NULL,
  p_radius_degrees DOUBLE PRECISION DEFAULT NULL,
  p_sort_column TEXT DEFAULT 'object_name',
  p_sort_direction TEXT DEFAULT 'asc',
  p_has_photometry BOOLEAN DEFAULT NULL,
  p_photo_z_min DOUBLE PRECISION DEFAULT NULL,
  p_photo_z_max DOUBLE PRECISION DEFAULT NULL,
  p_comment_search TEXT DEFAULT NULL,
  p_comment_search_scope TEXT DEFAULT NULL,
  p_comment_user_id UUID DEFAULT NULL,
  p_include_unpublished BOOLEAN DEFAULT false,
  -- Emission-line filter (lines):
  -- catalog line name (a doublet total such as CIII1908, or a single line),
  -- S/N bounds, and whether fits whose inspected redshift has since moved
  -- count. Sort column 'line_snr' is accepted only with p_line set.
  p_line TEXT DEFAULT NULL,
  p_line_snr_min DOUBLE PRECISION DEFAULT NULL,
  p_line_snr_max DOUBLE PRECISION DEFAULT NULL,
  p_line_include_stale BOOLEAN DEFAULT false,
  -- Photometry band filter (photometry): a catalog band name as
  -- it appears in the photometry payload (e.g. f444w), an AB-magnitude window
  -- and/or an S/N window, both open-ended when a bound is NULL. Sort columns
  -- 'band_mag' / 'band_snr' are accepted only with p_band set.
  p_band TEXT DEFAULT NULL,
  p_band_mag_min DOUBLE PRECISION DEFAULT NULL,
  p_band_mag_max DOUBLE PRECISION DEFAULT NULL,
  p_band_snr_min DOUBLE PRECISION DEFAULT NULL,
  p_band_snr_max DOUBLE PRECISION DEFAULT NULL,
  -- Several Line S/N / Mag columns at once (phase 3c, #660): display only.
  -- JSON maps of the asked keys, each with the window that admitted the row
  -- (`{"Halpha": {"snr_min": 3}}`, `{"f444w": {"mag_max": 27}}`); the row
  -- carries line_columns / band_columns maps and a sort key may be
  -- 'line_snr:<line>', 'band_mag:<band>' or 'band_snr:<band>'.
  p_line_columns JSONB DEFAULT NULL,
  p_band_columns JSONB DEFAULT NULL,
  -- restrict to these ids: the objects a predicate tree selects (catalog_match_ids(); Catalog Read Model phase 3b)
  p_object_ids INTEGER[] DEFAULT NULL
)
RETURNS TABLE(prev_object_name TEXT, next_object_name TEXT, current_index BIGINT, total_count BIGINT)
LANGUAGE plpgsql STABLE
SET plan_cache_mode = 'force_custom_plan'
AS $$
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
$$;
GRANT EXECUTE ON FUNCTION public.get_adjacent_objects TO authenticated;
GRANT EXECUTE ON FUNCTION public.get_adjacent_objects TO service_role;



-- =============================================================================
-- get_csv_export_spectra
-- =============================================================================

-- Issue #412: keyset pagination. PostgREST applies .range() LIMIT/OFFSET
-- OUTSIDE a set-returning function, so the old offset-paged export fully
-- materialized and sorted the WHOLE filtered result set on every page —
-- pages × O(N log N) — and blew through the authenticated role's 8s
-- statement_timeout at ~16k rows. The caller now passes p_after_id (spectra.spectrum_id
-- PK cursor; spectrum_name is not uniquely constrained) and p_page_size; the
-- LIMIT lives inside the query, each page is one index-bounded scan in id
-- order, and total work across an export stays O(N). Rows come back in
-- spectra.spectrum_id order — the web action re-sorts in JS for cosmetic CSV ordering,
-- so p_sort_column/p_sort_direction are gone. RETURNS gains spectrum_id + observation;
-- signature/RETURNS changes require DROP first.
DROP FUNCTION IF EXISTS public.get_csv_export_spectra(
  TEXT[], TEXT[], TEXT[], TEXT[], TEXT, TEXT[], INTEGER[],
  DOUBLE PRECISION, DOUBLE PRECISION, DOUBLE PRECISION, DOUBLE PRECISION,
  DOUBLE PRECISION, DOUBLE PRECISION,
  INTEGER, INTEGER, INTEGER,
  INTEGER[], TEXT, BOOLEAN, BOOLEAN, BOOLEAN, TEXT, TEXT, UUID,
  DOUBLE PRECISION, DOUBLE PRECISION, DOUBLE PRECISION, TEXT, TEXT, BOOLEAN
);

DROP FUNCTION IF EXISTS public.get_csv_export_spectra;

CREATE OR REPLACE FUNCTION public.get_csv_export_spectra(
  p_program_slugs TEXT[], p_filter_programs TEXT[] DEFAULT NULL,
  p_fields TEXT[] DEFAULT NULL, p_gratings TEXT[] DEFAULT NULL,
  p_gratings_mode TEXT DEFAULT 'any', p_observations TEXT[] DEFAULT NULL,
  p_redshift_quality INTEGER[] DEFAULT NULL,
  p_redshift_min DOUBLE PRECISION DEFAULT NULL, p_redshift_max DOUBLE PRECISION DEFAULT NULL,
  p_max_snr_min DOUBLE PRECISION DEFAULT NULL, p_max_snr_max DOUBLE PRECISION DEFAULT NULL,
  p_max_exposure_time_min DOUBLE PRECISION DEFAULT NULL, p_max_exposure_time_max DOUBLE PRECISION DEFAULT NULL,
  p_dq_flags_include_any INTEGER DEFAULT NULL, p_dq_flags_include_all INTEGER DEFAULT NULL,
  p_dq_flags_exclude INTEGER DEFAULT NULL,
  p_list_ids INTEGER[] DEFAULT NULL,
  p_list_ids_mode TEXT DEFAULT 'any',
  p_search TEXT DEFAULT NULL, p_inspected_only BOOLEAN DEFAULT NULL,
  p_needs_review BOOLEAN DEFAULT NULL,
  p_has_photometry BOOLEAN DEFAULT NULL,
  p_comment_search TEXT DEFAULT NULL, p_comment_search_scope TEXT DEFAULT NULL,
  p_comment_user_id UUID DEFAULT NULL,
  p_coord_ra DOUBLE PRECISION DEFAULT NULL, p_coord_dec DOUBLE PRECISION DEFAULT NULL,
  p_radius_degrees DOUBLE PRECISION DEFAULT NULL,
  p_include_unpublished BOOLEAN DEFAULT false,
  -- Emission-line filter (lines):
  -- catalog line name (a doublet total such as CIII1908, or a single line),
  -- S/N bounds, and whether fits whose inspected redshift has since moved
  -- count. Sort column 'line_snr' is accepted only with p_line set.
  p_line TEXT DEFAULT NULL,
  p_line_snr_min DOUBLE PRECISION DEFAULT NULL,
  p_line_snr_max DOUBLE PRECISION DEFAULT NULL,
  p_line_include_stale BOOLEAN DEFAULT false,
  -- Photometry band filter (photometry): a catalog band name as
  -- it appears in the photometry payload (e.g. f444w), an AB-magnitude window
  -- and/or an S/N window, both open-ended when a bound is NULL. Sort columns
  -- 'band_mag' / 'band_snr' are accepted only with p_band set.
  p_band TEXT DEFAULT NULL,
  p_band_mag_min DOUBLE PRECISION DEFAULT NULL,
  p_band_mag_max DOUBLE PRECISION DEFAULT NULL,
  p_band_snr_min DOUBLE PRECISION DEFAULT NULL,
  p_band_snr_max DOUBLE PRECISION DEFAULT NULL,
  -- Several Line S/N / Mag columns at once (phase 3c, #660): display only.
  -- JSON maps of the asked keys, each with the window that admitted the row
  -- (`{"Halpha": {"snr_min": 3}}`, `{"f444w": {"mag_max": 27}}`); the row
  -- carries line_columns / band_columns maps and a sort key may be
  -- 'line_snr:<line>', 'band_mag:<band>' or 'band_snr:<band>'.
  p_line_columns JSONB DEFAULT NULL,
  p_band_columns JSONB DEFAULT NULL,
  -- restrict to these ids: the spectra a predicate tree selects (catalog_match_ids(); Catalog Read Model phase 3b)
  p_spectrum_ids INTEGER[] DEFAULT NULL,
  p_after_id INTEGER DEFAULT NULL, p_page_size INTEGER DEFAULT 5000
)
RETURNS TABLE(
  spectrum_id INTEGER, spectrum_name TEXT, target_name TEXT, grating TEXT, field TEXT, observation TEXT,
  ra DOUBLE PRECISION, "dec" DOUBLE PRECISION,
  redshift NUMERIC, redshift_quality INTEGER, redshift_auto DOUBLE PRECISION,
  signal_to_noise DOUBLE PRECISION,
  exposure_time DOUBLE PRECISION, fits_path TEXT, program_slug TEXT, program_name TEXT,
  last_inspected_at TIMESTAMPTZ, last_inspected_by TEXT, distance DOUBLE PRECISION,
  dq_flags INTEGER,
  lists TEXT,
  -- S/N in the filtered emission line (NULL without a line filter)
  line_snr DOUBLE PRECISION,
  band_mag DOUBLE PRECISION,
  band_snr DOUBLE PRECISION,
  -- the several-columns maps (phase 3c, #660)
  line_columns JSONB,
  band_columns JSONB,
  -- the NIRSpec filter (#683): with grating the disperser setup
  filter TEXT
)
LANGUAGE plpgsql STABLE
SET plan_cache_mode = 'force_custom_plan'
SET jit = 'off'
SET statement_timeout = '120s'
-- shortest-precise floats in the line / band maps built here (see
-- get_csv_export_objects)
SET extra_float_digits = 1
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.get_csv_export_spectra TO authenticated;


-- =============================================================================
-- get_csv_export_objects
-- (one row per sky-object for CSV download in objects view mode)
-- =============================================================================

-- Issue #412: keyset pagination — same rationale as get_csv_export_spectra
-- above. Cursor is objects.object_name (UNIQUE, objects_object_id_key); the
-- LIMIT lives inside the query so each page is one index-bounded scan and an
-- export's total work stays O(N). Sort params removed (the web action
-- re-sorts in JS). Signature change requires DROP first.
DROP FUNCTION IF EXISTS public.get_csv_export_objects(
  TEXT[], TEXT[], TEXT[], TEXT[], TEXT, INTEGER[],
  DOUBLE PRECISION, DOUBLE PRECISION, DOUBLE PRECISION, DOUBLE PRECISION,
  DOUBLE PRECISION, DOUBLE PRECISION,
  TEXT, BOOLEAN, BOOLEAN, INTEGER[],
  DOUBLE PRECISION, DOUBLE PRECISION, DOUBLE PRECISION,
  BOOLEAN, DOUBLE PRECISION, DOUBLE PRECISION, TEXT, TEXT, UUID, TEXT, TEXT, BOOLEAN
);

DROP FUNCTION IF EXISTS public.get_csv_export_objects;

CREATE OR REPLACE FUNCTION public.get_csv_export_objects(
  p_program_slugs TEXT[], p_filter_programs TEXT[] DEFAULT NULL,
  p_fields TEXT[] DEFAULT NULL, p_gratings TEXT[] DEFAULT NULL,
  p_gratings_mode TEXT DEFAULT 'any',
  p_redshift_quality INTEGER[] DEFAULT NULL,
  p_redshift_min DOUBLE PRECISION DEFAULT NULL, p_redshift_max DOUBLE PRECISION DEFAULT NULL,
  p_max_snr_min DOUBLE PRECISION DEFAULT NULL, p_max_snr_max DOUBLE PRECISION DEFAULT NULL,
  p_max_exposure_time_min DOUBLE PRECISION DEFAULT NULL, p_max_exposure_time_max DOUBLE PRECISION DEFAULT NULL,
  p_search TEXT DEFAULT NULL, p_inspected_only BOOLEAN DEFAULT NULL,
  p_needs_review BOOLEAN DEFAULT NULL,
  p_list_ids INTEGER[] DEFAULT NULL,
  p_list_ids_mode TEXT DEFAULT 'any',
  p_coord_ra DOUBLE PRECISION DEFAULT NULL, p_coord_dec DOUBLE PRECISION DEFAULT NULL,
  p_radius_degrees DOUBLE PRECISION DEFAULT NULL,
  p_has_photometry BOOLEAN DEFAULT NULL,
  p_photo_z_min DOUBLE PRECISION DEFAULT NULL, p_photo_z_max DOUBLE PRECISION DEFAULT NULL,
  p_comment_search TEXT DEFAULT NULL, p_comment_search_scope TEXT DEFAULT NULL,
  p_comment_user_id UUID DEFAULT NULL,
  p_include_unpublished BOOLEAN DEFAULT false,
  -- Emission-line filter (lines):
  -- catalog line name (a doublet total such as CIII1908, or a single line),
  -- S/N bounds, and whether fits whose inspected redshift has since moved
  -- count. Sort column 'line_snr' is accepted only with p_line set.
  p_line TEXT DEFAULT NULL,
  p_line_snr_min DOUBLE PRECISION DEFAULT NULL,
  p_line_snr_max DOUBLE PRECISION DEFAULT NULL,
  p_line_include_stale BOOLEAN DEFAULT false,
  -- Photometry band filter (photometry): a catalog band name as
  -- it appears in the photometry payload (e.g. f444w), an AB-magnitude window
  -- and/or an S/N window, both open-ended when a bound is NULL. Sort columns
  -- 'band_mag' / 'band_snr' are accepted only with p_band set.
  p_band TEXT DEFAULT NULL,
  p_band_mag_min DOUBLE PRECISION DEFAULT NULL,
  p_band_mag_max DOUBLE PRECISION DEFAULT NULL,
  p_band_snr_min DOUBLE PRECISION DEFAULT NULL,
  p_band_snr_max DOUBLE PRECISION DEFAULT NULL,
  -- Several Line S/N / Mag columns at once (phase 3c, #660): display only.
  -- JSON maps of the asked keys, each with the window that admitted the row
  -- (`{"Halpha": {"snr_min": 3}}`, `{"f444w": {"mag_max": 27}}`); the row
  -- carries line_columns / band_columns maps and a sort key may be
  -- 'line_snr:<line>', 'band_mag:<band>' or 'band_snr:<band>'.
  p_line_columns JSONB DEFAULT NULL,
  p_band_columns JSONB DEFAULT NULL,
  -- restrict to these ids: the objects a predicate tree selects (catalog_match_ids(); Catalog Read Model phase 3b)
  p_object_ids INTEGER[] DEFAULT NULL,
  p_after_object_name TEXT DEFAULT NULL, p_page_size INTEGER DEFAULT 5000
)
RETURNS TABLE(
  object_name TEXT, field TEXT, ra DOUBLE PRECISION, "dec" DOUBLE PRECISION,
  redshift NUMERIC, redshift_quality INTEGER,
  redshift_inspected NUMERIC, redshift_auto DOUBLE PRECISION,
  last_inspected_at TIMESTAMPTZ, last_inspected_by TEXT,
  last_data_change_at TIMESTAMPTZ, needs_review BOOLEAN, version INTEGER,
  n_targets INTEGER, n_spectra INTEGER,
  programs TEXT, gratings TEXT,
  max_snr DOUBLE PRECISION, max_exposure_time DOUBLE PRECISION,
  member_target_names TEXT, distance DOUBLE PRECISION,
  lists TEXT,
  has_photometry BOOLEAN, photo_z DOUBLE PRECISION,
  photo_z_err_lo DOUBLE PRECISION, photo_z_err_hi DOUBLE PRECISION,
  photometry JSONB,
  -- best S/N in the filtered emission line (NULL without a line filter)
  line_snr DOUBLE PRECISION,
  band_mag DOUBLE PRECISION,
  band_snr DOUBLE PRECISION,
  -- the several-columns maps (phase 3c, #660)
  line_columns JSONB,
  band_columns JSONB
)
LANGUAGE plpgsql STABLE
SET plan_cache_mode = 'force_custom_plan'
-- force_custom_plan replans (and would re-JIT) on every call, so JIT
-- compilation is pure per-call overhead here — ~800ms/page when the CTE join
-- misestimates push the plan cost over the JIT thresholds (issue #490).
SET jit = 'off'
SET statement_timeout = '120s'
-- shortest-precise floats in the photometry / line / band maps built here,
-- so a double round-trips exactly (the photometry map's bands_jsonb_of
-- contract; prod's configured default of 0 prints 15 digits)
SET extra_float_digits = 1
AS $$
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
                        jsonb_build_object('flux', b.flux, 'flux_err', b.flux_err, 'snr', b.snr, 'mag', b.mag)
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
$$;

GRANT EXECUTE ON FUNCTION public.get_csv_export_objects TO authenticated;


-- =============================================================================
-- get_programs_overview (reads from mv_programs_overview)
-- =============================================================================
-- The matview, every program (the web filters by access).

DROP FUNCTION IF EXISTS public.get_programs_overview();

CREATE OR REPLACE FUNCTION public.get_programs_overview()
RETURNS TABLE(
  program_slug text, program_name text, pi_name text, description text,
  is_public boolean, cycle integer, target_count bigint,
  gratings text[], fields text[], observations text[], jwst_pids integer[],
  n_observations bigint, last_reduced_at timestamptz
) LANGUAGE sql STABLE
SET search_path = public
AS $$
  SELECT mv.program_slug, mv.program_name, mv.pi_name, mv.description, mv.is_public, mv.cycle,
    mv.target_count, mv.gratings, mv.fields, mv.observations, mv.jwst_pids,
    mv.n_observations, mv.last_reduced_at
  FROM public.mv_programs_overview mv
  ORDER BY mv.program_name;
$$;

GRANT EXECUTE ON FUNCTION public.get_programs_overview TO authenticated;


-- =============================================================================
-- refresh_programs_overview
-- =============================================================================

CREATE OR REPLACE FUNCTION public.refresh_programs_overview()
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
BEGIN
  REFRESH MATERIALIZED VIEW CONCURRENTLY mv_programs_overview;
END;
$$;

-- Default privileges (and the baseline migration) handed this to anon; only
-- the deploy CLI (an admin session) and service role need it.
REVOKE ALL ON FUNCTION public.refresh_programs_overview() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.refresh_programs_overview TO authenticated, service_role;


-- =============================================================================
-- get_observation_stats
-- =============================================================================

-- Aggregate stats first, then LEFT JOIN observations once for the JSONB
-- payload. Keeps the GROUP BY key as cheap text/uuid columns so adding more
-- per-observation metadata (additional JSONB or array columns) doesn't drag
-- through the targets x spectra cross product. Provenance fields come from
-- the most recent FULL deployment (source_ids_filter IS NULL); patch deployments
-- contribute only to n_patches_since_full so per-source re-reductions don't
-- masquerade as observation-level reductions.
-- =============================================================================
-- scoped_program_slugs
-- =============================================================================
-- The program-slug gate for RPCs that read a materialized view instead of an
-- RLS-protected table (perf T1-5 / #501). A caller passes the slug array it
-- believes it may see; RLS can't second-guess that on a matview, so this
-- intersects it with the SQL authority (accessible_program_slugs) for
-- ordinary sessions. Trusted with what they pass: service-role requests, and
-- direct database sessions (no request.jwt.claims at all — PostgREST always
-- sets them, even for anon), i.e. the superuser SQL editor, pg_cron and the
-- deploy CLI in service-role mode. That is exactly the trust the
-- table-backed RPCs already extend them, since those bypass RLS too.
-- An unauthenticated JWT session (the anon key) gets nothing: every table
-- this stands in for is `FOR SELECT TO authenticated`, and
-- accessible_program_slugs() alone would still hand anon the public slugs.
CREATE OR REPLACE FUNCTION public.scoped_program_slugs(p_program_slugs text[])
RETURNS text[]
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public
AS $$
  SELECT CASE
    WHEN auth.role() = 'service_role'
      OR COALESCE(current_setting('request.jwt.claims', true), '') = ''
      THEN COALESCE(p_program_slugs, '{}'::text[])
    WHEN auth.uid() IS NULL THEN '{}'::text[]
    ELSE COALESCE(ARRAY(
      SELECT unnest(COALESCE(p_program_slugs, '{}'::text[]))
      INTERSECT
      SELECT unnest(public.accessible_program_slugs())
    ), '{}'::text[])
  END;
$$;

REVOKE ALL ON FUNCTION public.scoped_program_slugs(text[]) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.scoped_program_slugs(text[]) TO authenticated, service_role;


-- =============================================================================
-- get_observation_stats
-- =============================================================================
-- Published-only calls read mv_observations_overview (refreshed at deploy
-- and nightly, see refresh_all_matviews); the pre-#501 live aggregate over
-- targets x spectra ran in ~0.7 s on every /nirspec/metadata visit. The
-- unpublished-inclusive path (admins only; fail-closed for anyone else) still
-- aggregates live because the matview is published-only.
--
-- SECURITY DEFINER (the matview has no RLS and no grant to authenticated):
-- program scope comes from scoped_program_slugs(), which intersects the
-- caller's array with accessible_program_slugs() for ordinary sessions.
DROP FUNCTION IF EXISTS public.get_observation_stats(text[]);

CREATE OR REPLACE FUNCTION public.get_observation_stats(p_program_slugs text[], p_include_unpublished boolean DEFAULT false)
RETURNS TABLE(
  observation text, program_slug text, program_name text, field text,
  target_count bigint, spectrum_count bigint, total_size_bytes bigint,
  pointings jsonb,
  crds_context text, cfpipe_version text, jwst_version text,
  reduced_at timestamptz, deployed_at timestamptz,
  deployed_by_username text, deployed_by_full_name text,
  n_patches_since_full integer, last_patch_at timestamptz
)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public
AS $$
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
$$;

REVOKE ALL ON FUNCTION public.get_observation_stats(text[], boolean) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.get_observation_stats TO authenticated;


-- =============================================================================
-- get_observations_overview
-- =============================================================================
-- Flat list of observations (scoped to the caller's accessible programs) with
-- provenance + patch counts. Powers the /nirspec/metadata page Observations
-- tab. Published-only calls read mv_observations_overview (see the matview's
-- header in views.sql for the column semantics); the unpublished-inclusive
-- path aggregates live. Access gating as in get_observation_stats.
DROP FUNCTION IF EXISTS public.get_observations_overview();
DROP FUNCTION IF EXISTS public.get_observations_overview(text[]);

CREATE OR REPLACE FUNCTION public.get_observations_overview(p_program_slugs text[], p_include_unpublished boolean DEFAULT false)
RETURNS TABLE(
  observation text, program_slug text, program_name text, field text,
  cycle integer, gratings text[], pointing_count integer, pointings jsonb,
  target_count bigint, spectrum_count bigint, total_size_bytes bigint,
  crds_context text, cfpipe_version text, jwst_version text,
  reduced_at timestamptz, deployed_at timestamptz,
  deployed_by_username text, deployed_by_full_name text,
  n_patches_since_full integer, last_patch_at timestamptz
)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public
AS $$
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
$$;

REVOKE ALL ON FUNCTION public.get_observations_overview(text[], boolean) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.get_observations_overview TO authenticated;


-- =============================================================================
-- refresh_observations_overview / refresh_all_matviews
-- =============================================================================
-- Deploy calls refresh_observations_overview() alongside the two existing
-- refreshes; refresh_all_matviews() is the nightly pg_cron backstop
-- (scheduled below) so a refresh missed by an interrupted deploy is bounded
-- to a day. CONCURRENTLY: readers never block, and each matview carries the
-- unique index that requires (supabase/tests/check_mv_unique_indexes.sql).
CREATE OR REPLACE FUNCTION public.refresh_observations_overview()
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
BEGIN
  REFRESH MATERIALIZED VIEW CONCURRENTLY public.mv_observations_overview;
END;
$$;

-- Default privileges hand every new function to anon; take that back.
REVOKE ALL ON FUNCTION public.refresh_observations_overview() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.refresh_observations_overview TO authenticated;

CREATE OR REPLACE FUNCTION public.refresh_all_matviews()
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
BEGIN
  REFRESH MATERIALIZED VIEW CONCURRENTLY public.mv_filter_options;
  REFRESH MATERIALIZED VIEW CONCURRENTLY public.mv_programs_overview;
  REFRESH MATERIALIZED VIEW CONCURRENTLY public.mv_observations_overview;
END;
$$;

-- Runs as postgres (pg_cron) and from set_deployment_status (SECURITY
-- DEFINER); no client role needs it.
REVOKE ALL ON FUNCTION public.refresh_all_matviews() FROM PUBLIC, anon, authenticated;

-- Nightly backstop. pg_cron is present on prod (one existing job) but not on
-- every environment the schema loads into (preview branches, throwaway PGs),
-- so schedule only where the extension exists; cron.schedule(name, ...) is
-- idempotent by job name.
DO $cron$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_cron') THEN
    PERFORM cron.schedule('nightly-refresh-matviews', '30 4 * * *', 'SELECT public.refresh_all_matviews()');
  END IF;
END
$cron$;


-- =============================================================================
-- get_database_overview
-- =============================================================================
-- Single-row scope summary for the metadata page header.
CREATE OR REPLACE FUNCTION public.get_database_overview(p_include_unpublished boolean DEFAULT false)
RETURNS TABLE(
  n_programs bigint, n_observations bigint, n_pointings bigint,
  n_targets bigint, n_spectra bigint, total_size_bytes bigint,
  latest_deployed_at timestamptz, latest_cfpipe_version text
) LANGUAGE sql STABLE AS $$
  WITH latest AS (
    SELECT d.deployed_at, d.cfpipe_version
    FROM public.deployments d
    WHERE d.source_ids_filter IS NULL
    ORDER BY d.deployed_at DESC
    LIMIT 1
  )
  SELECT
    (SELECT COUNT(*)::bigint FROM public.programs) AS n_programs,
    (SELECT COUNT(*)::bigint FROM public.observations) AS n_observations,
    (SELECT COALESCE(SUM(jsonb_array_length(pointings)), 0)::bigint
       FROM public.observations
       WHERE pointings IS NOT NULL) AS n_pointings,
    (SELECT COUNT(*)::bigint FROM public.targets) AS n_targets,
    -- B1: gate spectra count/size on publish status (no alias param available).
    (SELECT COUNT(*)::bigint FROM public.spectra
       WHERE p_include_unpublished OR deploy_status = 'published') AS n_spectra,
    (SELECT COALESCE(SUM(file_size), 0)::bigint FROM public.spectra
       WHERE p_include_unpublished OR deploy_status = 'published') AS total_size_bytes,
    (SELECT deployed_at FROM latest) AS latest_deployed_at,
    (SELECT cfpipe_version FROM latest) AS latest_cfpipe_version;
$$;

GRANT EXECUTE ON FUNCTION public.get_database_overview TO authenticated;


-- =============================================================================
-- get_observation_manifest
-- =============================================================================

DROP FUNCTION IF EXISTS public.get_observation_manifest(TEXT, TEXT[]);
DROP FUNCTION IF EXISTS public.get_observation_manifest(TEXT, TEXT[], BOOLEAN);

CREATE OR REPLACE FUNCTION public.get_observation_manifest(p_obs_name text, p_program_slugs text[], p_include_unpublished boolean DEFAULT false)
RETURNS TABLE(
  spectrum_id integer, spectrum_name text, target_name text, grating text, fits_path text,
  file_hash text, file_size bigint, signal_to_noise double precision, cfpipe_version text
) LANGUAGE plpgsql STABLE AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.get_observation_manifest TO authenticated;


-- =============================================================================
-- get_storage_objects_for_sync (epic #210)
-- =============================================================================
-- Catalog-sync endpoint for the Python client's local `storage_objects` mirror,
-- which is the single download/availability layer (finals + intermediates +
-- future NIRCam share one engine). Mirrors get_spectra_for_sync: returns a JSONB
-- page + counts in one row, paginated, incremental via p_updated_since.
--
-- Scope (matches the storage_objects RLS SELECT policy, restated here because the
-- route calls this under service_role with RLS bypassed):
--   * status = 'active' (current rows only — superseded/revoked are GC state).
--   * Admins (p_include_unpublished, set only when isAdminUser) get every active
--     row — a faithful full mirror, including drafts and field-only products.
--   * Non-admins get rows whose observation is in an accessible program AND that
--     are published: spectrum-family rows follow their spectrum's deploy_status;
--     exposure/object-level rows follow their deployment's status. Drafts/revoked
--     and out-of-program rows are excluded. Field-only products (NULL observation,
--     e.g. NIRCam) are admin-only here until NIRCam client download lands.
DROP FUNCTION IF EXISTS public.get_storage_objects_for_sync(TEXT[], TIMESTAMPTZ, INTEGER, INTEGER, BOOLEAN, BOOLEAN);
-- T2-F follow-up (#511): p_offset signature dropped (see get_objects_for_sync).
DROP FUNCTION IF EXISTS public.get_storage_objects_for_sync(TEXT[], TIMESTAMPTZ, INTEGER, INTEGER, BOOLEAN, BOOLEAN, BIGINT);

-- Tombstones + scope filters: new parameters and RETURNS, so the previous
-- signature is dropped (its grants go with it; re-granted below).
DROP FUNCTION IF EXISTS public.get_storage_objects_for_sync(TEXT[], TIMESTAMPTZ, INTEGER, BOOLEAN, BOOLEAN, BIGINT);

CREATE OR REPLACE FUNCTION public.get_storage_objects_for_sync(
  p_program_slugs TEXT[],
  p_updated_since TIMESTAMPTZ DEFAULT NULL,
  p_limit INTEGER DEFAULT 1000,
  p_include_counts BOOLEAN DEFAULT TRUE,
  p_include_unpublished BOOLEAN DEFAULT FALSE,
  -- Keyset cursor (#103): the id of the last row of the previous page, seeked
  -- via the storage_objects_pkey btree. storage_key is NOT usable as a cursor
  -- (only UNIQUE as (backend, bucket, storage_key)), and sync order is
  -- irrelevant to the client (it upserts by key), so this orders by the PK.
  -- Keyset-only since T2-F (#511): the scope predicate (published EXISTS
  -- checks) is evaluated on only ~p_limit rows past the seek.
  p_after_id BIGINT DEFAULT NULL,
  -- Mirror slimming: the client mirrors only the product kinds it can
  -- download (finals by default) and refreshes intermediates per observation /
  -- field when `pull --intermediate` asks for them, so it never pages through
  -- the sidecar and intermediate rows that make up most of the registry.
  -- NULL = unfiltered (the admin full mirror). observation / field scope is a
  -- union, mirroring the client's pending-object query.
  p_product_types TEXT[] DEFAULT NULL,
  p_observations TEXT[] DEFAULT NULL,
  p_fields TEXT[] DEFAULT NULL
)
RETURNS TABLE(objects JSONB, total_count BIGINT, total_accessible_count BIGINT,
              deleted_ids BIGINT[])
LANGUAGE plpgsql STABLE
SET plan_cache_mode = 'force_custom_plan'
-- Timeout backstop for the first-page counts; see get_objects_for_sync.
SET statement_timeout = '120s'
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.get_storage_objects_for_sync(TEXT[], TIMESTAMPTZ, INTEGER, BOOLEAN, BOOLEAN, BIGINT, TEXT[], TEXT[], TEXT[]) TO authenticated;
GRANT EXECUTE ON FUNCTION public.get_storage_objects_for_sync(TEXT[], TIMESTAMPTZ, INTEGER, BOOLEAN, BOOLEAN, BIGINT, TEXT[], TEXT[], TEXT[]) TO service_role;


-- =============================================================================
-- filter_accessible_storage_keys (epic #210)
-- =============================================================================
-- Per-key authorization for the /api/v1/storage/presign endpoint. Returns the
-- subset of p_keys the caller may download, applying the same scope as
-- get_storage_objects_for_sync (active + admin-all OR program-accessible &
-- published). The route presigns only the returned keys; anything omitted is
-- silently denied. Called under service_role (RLS bypassed), so scope is in SQL.
--
-- Archive rows (P2): the API-path restatement of the policy's archive branch
-- (policies.sql select_storage_objects_by_access) -- a retained copy is
-- downloadable by whoever may read the live spectrum it came from: the row's
-- own program_slug in p_program_slugs and that spectrum published (or
-- p_include_unpublished, the admin / service caller). 'collected' rows have no
-- bytes and never qualify. supabase/tests/check_archive_authz.sql pins this
-- against the policy.
CREATE OR REPLACE FUNCTION public.filter_accessible_storage_keys(
  p_keys TEXT[],
  p_program_slugs TEXT[],
  p_include_unpublished BOOLEAN DEFAULT FALSE
)
RETURNS TABLE(storage_key TEXT)
LANGUAGE sql STABLE
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.filter_accessible_storage_keys(TEXT[], TEXT[], BOOLEAN) TO authenticated;
GRANT EXECUTE ON FUNCTION public.filter_accessible_storage_keys(TEXT[], TEXT[], BOOLEAN) TO service_role;


-- =============================================================================
-- filter_link_storage_keys (share-link bulk download)
-- =============================================================================
-- Per-key authorization for a SHARE LINK on the /api/v1/storage/* routes, the
-- link-account counterpart of filter_accessible_storage_keys above.
--
-- Why a second function rather than two more parameters on the first: a link
-- account is not narrowed by program at all (a field link has NO accessible
-- program), it is narrowed on the observation/field axis, and it may see draft
-- rows inside its scope. Folding that into the ordinary-user function would put
-- four link-only branches on the hot path of every API download.
--
-- This is the API-path restatement of the LINK BRANCHES of the storage_objects
-- SELECT policy (supabase/schemas/policies.sql select_storage_objects_by_access)
-- exactly as filter_accessible_storage_keys restates its ordinary-user branches.
-- Keep the two in lock-step; supabase/tests/check_share_link_scoping.sql pins
-- this one against the policy it mirrors.
--
-- The caller passes the link's OWN scope, read from share_links under the
-- service role (web/lib/auth/access-context.ts). allow_download is NOT a
-- parameter: it is a whole-credential gate, refused by the route before any key
-- is considered (403), not a per-key filter. A revoked or expired link never
-- reaches here — its scope resolves to "sees nothing" upstream.
CREATE OR REPLACE FUNCTION public.filter_link_storage_keys(
  p_keys TEXT[],
  p_program_slugs TEXT[],
  p_observation TEXT DEFAULT NULL,
  p_field TEXT DEFAULT NULL,
  p_include_drafts BOOLEAN DEFAULT FALSE
)
RETURNS TABLE(storage_key TEXT)
LANGUAGE sql STABLE
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.filter_link_storage_keys(TEXT[], TEXT[], TEXT, TEXT, BOOLEAN) TO authenticated;
GRANT EXECUTE ON FUNCTION public.filter_link_storage_keys(TEXT[], TEXT[], TEXT, TEXT, BOOLEAN) TO service_role;


-- =============================================================================
-- get_nearby_shutters
-- =============================================================================

DROP FUNCTION IF EXISTS public.get_nearby_shutters(double precision, double precision, double precision, text);

CREATE OR REPLACE FUNCTION public.get_nearby_shutters(
  p_ra double precision,
  p_dec double precision,
  p_radius_arcsec double precision DEFAULT 5.0,
  p_field text DEFAULT NULL
)
RETURNS TABLE (
  target_name text,
  source_id integer,
  ra double precision,
  "dec" double precision,
  position_angle double precision,
  shutter_idx smallint,
  dither_id smallint,
  shutter_state text,
  observation text,
  aperture_name text,
  aperture_width_arcsec double precision,
  aperture_height_arcsec double precision
)
LANGUAGE sql STABLE AS $$
  SELECT s.target_name, s.source_id, s.ra, s.dec,
         s.position_angle, s.shutter_idx, s.dither_id, s.shutter_state, s.observation,
         s.aperture_name, s.aperture_width_arcsec, s.aperture_height_arcsec
  FROM shutters s
  WHERE (p_field IS NULL OR s.field = p_field)
    AND s.ra BETWEEN p_ra - p_radius_arcsec / 3600.0 / COS(RADIANS(p_dec))
                        AND p_ra + p_radius_arcsec / 3600.0 / COS(RADIANS(p_dec))
    AND s.dec BETWEEN p_dec - p_radius_arcsec / 3600.0
                         AND p_dec + p_radius_arcsec / 3600.0;
$$;


-- =============================================================================
-- get_objects_near
-- =============================================================================
-- The k nearest visible objects to a point, for the object page's "Nearby
-- objects" card and the inspection overlay's nearby list (perf T2-C, #506,
-- audit PP-05). Those cards used to run the 33-parameter list RPC with a
-- coordinate filter — 32 ms on prod for ≤10 rows, most of it the member and
-- list aggregates the cards never render. This is get_nearby_shutters' shape:
-- a box on the (ra, dec) index, the Haversine cut, and only the columns the
-- cards show. The RA half-width is widened by 1/cos(dec) so the box holds the
-- whole cone at any declination. SECURITY INVOKER — RLS on objects gates the
-- rows; p_program_slugs is the caller's accessible set (accessible_program_slugs)
-- passed as a parameter so the planner sees an array, not a per-row function
-- call. No RA-wrap handling, as in the rest of the coordinate RPCs.
--
-- gratings / n_spectra come from object_scoped_aggregates() for the k rows
-- returned, not from the objects columns: those are deploy-time aggregates
-- over EVERY member, unpublished and inaccessible programs included, and the
-- inspection preview renders the gratings (#488 invariants; the list RPC
-- scopes them the same way).
DROP FUNCTION IF EXISTS public.get_objects_near(DOUBLE PRECISION, DOUBLE PRECISION, DOUBLE PRECISION, TEXT[], INTEGER, TEXT, BOOLEAN);

CREATE OR REPLACE FUNCTION public.get_objects_near(
  p_ra DOUBLE PRECISION,
  p_dec DOUBLE PRECISION,
  p_radius_degrees DOUBLE PRECISION,
  p_program_slugs TEXT[],
  p_limit INTEGER DEFAULT 10,
  p_exclude_object_name TEXT DEFAULT NULL,
  p_include_unpublished BOOLEAN DEFAULT false
)
RETURNS TABLE(
  object_id INTEGER,
  object_name TEXT,
  field TEXT,
  ra DOUBLE PRECISION,
  "dec" DOUBLE PRECISION,
  redshift DOUBLE PRECISION,
  redshift_quality INTEGER,
  gratings TEXT[],
  n_spectra INTEGER,
  distance DOUBLE PRECISION
)
LANGUAGE sql STABLE AS $$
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
$$;
GRANT EXECUTE ON FUNCTION public.get_objects_near TO authenticated;
GRANT EXECUTE ON FUNCTION public.get_objects_near TO service_role;


-- =============================================================================
-- get_field_object_markers
-- =============================================================================
-- Single-shot fetch of every object in a field for the map viewer. Replaces
-- the paginated PostgREST select that capped at 1000 rows/page and embedded
-- targets(target_name) for the slit-filter bridge — both very expensive on
-- COSMOS-sized fields. RLS on objects still applies (SECURITY INVOKER).

-- Perf T1-6 (#502): keyset-paged, page-first. The old form aggregated every
-- target and spectrum of the field before returning, and the client paged it
-- with PostgREST .range() — LIMIT/OFFSET outside the function, so each page
-- re-ran the whole aggregate (1.3 s prod mean, 8 s max = the statement
-- timeout). Now a page of objects is picked first (keyset on object_name, the
-- LIMIT inside) and only that page's members are aggregated. Callers loop
-- with p_cursor = last row's object_name until a short page.
DROP FUNCTION IF EXISTS public.get_field_object_markers(text, boolean);
DROP FUNCTION IF EXISTS public.get_field_object_markers(text, boolean, text, integer);

CREATE OR REPLACE FUNCTION public.get_field_object_markers(
  p_field TEXT,
  p_include_unpublished BOOLEAN DEFAULT false,
  p_cursor TEXT DEFAULT NULL,
  p_page_size INTEGER DEFAULT 5000
)
RETURNS TABLE (
  object_name         TEXT,
  ra                  DOUBLE PRECISION,
  "dec"               DOUBLE PRECISION,
  redshift            DOUBLE PRECISION,
  redshift_quality    INTEGER,
  field               TEXT,
  n_targets           INTEGER,
  n_spectra           INTEGER,
  programs            TEXT[],
  member_target_names TEXT[]
)
LANGUAGE sql STABLE
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.get_field_object_markers TO authenticated;


-- =============================================================================
-- get_field_shutters
-- =============================================================================
-- Single-shot fetch of every shutter in a field for the map viewer. Shutters
-- are public to authenticated users, so SECURITY INVOKER is fine.

-- Perf T1-6 (#502): keyset-paged and viewport-scoped. The old form returned
-- the whole field ordered by target_name and the client paged it with
-- PostgREST .range(): LIMIT/OFFSET outside the function, so every 5 000-row
-- page re-ran the full 65 k-row scan + external-merge sort (COSMOS: 14 passes,
-- 20 MB). Now the LIMIT is inside, pages walk (field, shutter_id), and an optional
-- RA/Dec box restricts the result to what the map is showing. Callers loop
-- with p_cursor = last row's shutter_id until a short page (paginateRpcKeyset).
DROP FUNCTION IF EXISTS public.get_field_shutters(text);
DROP FUNCTION IF EXISTS public.get_field_shutters(text, integer, integer, double precision, double precision, double precision, double precision);

CREATE OR REPLACE FUNCTION public.get_field_shutters(
  p_field TEXT,
  p_cursor INTEGER DEFAULT NULL,
  p_page_size INTEGER DEFAULT 5000,
  p_ra_min DOUBLE PRECISION DEFAULT NULL,
  p_ra_max DOUBLE PRECISION DEFAULT NULL,
  p_dec_min DOUBLE PRECISION DEFAULT NULL,
  p_dec_max DOUBLE PRECISION DEFAULT NULL
)
RETURNS TABLE (
  shutter_id       INTEGER,
  target_name      TEXT,
  source_id        INTEGER,
  ra               DOUBLE PRECISION,
  "dec"            DOUBLE PRECISION,
  position_angle   DOUBLE PRECISION,
  shutter_idx      SMALLINT,
  dither_id        SMALLINT,
  shutter_state    TEXT,
  observation      TEXT,
  aperture_name           TEXT,
  aperture_width_arcsec    DOUBLE PRECISION,
  aperture_height_arcsec   DOUBLE PRECISION
)
LANGUAGE sql STABLE
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.get_field_shutters TO authenticated;


-- =============================================================================
-- increment_tile_version
-- =============================================================================

CREATE OR REPLACE FUNCTION public.increment_tile_version(
    p_field text,
    p_filter text
)
RETURNS void
LANGUAGE sql
AS $$
    UPDATE public.map_layers
    SET tile_version = tile_version + 1
    WHERE field = p_field AND filter = p_filter;
$$;

GRANT EXECUTE ON FUNCTION public.increment_tile_version TO service_role;



-- =============================================================================
-- get_program_stats
-- =============================================================================

DROP FUNCTION IF EXISTS public.get_program_stats();

CREATE OR REPLACE FUNCTION public.get_program_stats()
RETURNS TABLE(program_slug text, target_count bigint, user_access_count bigint)
LANGUAGE sql STABLE SECURITY DEFINER
AS $$
  SELECT p.program_slug,
    COALESCE(tc.cnt, 0) AS target_count,
    COALESCE(a.cnt, 0) AS user_access_count
  FROM programs p
  LEFT JOIN (SELECT program_slug, COUNT(*) AS cnt FROM targets GROUP BY program_slug) tc ON p.program_slug = tc.program_slug
  LEFT JOIN (SELECT program_slug, COUNT(*) AS cnt FROM user_program_access GROUP BY program_slug) a ON p.program_slug = a.program_slug;
$$;

GRANT ALL ON FUNCTION public.get_program_stats TO anon;
GRANT ALL ON FUNCTION public.get_program_stats TO authenticated;
GRANT ALL ON FUNCTION public.get_program_stats TO service_role;


-- =============================================================================
-- get_user_profile_stats
-- =============================================================================

CREATE OR REPLACE FUNCTION public.get_user_profile_stats(p_user_id uuid)
RETURNS json
LANGUAGE plpgsql STABLE SECURITY DEFINER
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.get_user_profile_stats TO authenticated;


-- =============================================================================
-- get_download_stats
-- =============================================================================

CREATE OR REPLACE FUNCTION public.get_download_stats(p_days integer DEFAULT 30)
RETURNS json
-- STABLE (perf T1-5 / #501): read-only, so the planner may cache and
-- fold the call; it was declared VOLATILE by default.
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  result JSON;
  is_admin BOOLEAN;
BEGIN
  SELECT COALESCE(up.is_admin, false) INTO is_admin
  FROM user_profiles up
  WHERE up.user_id = auth.uid();

  IF NOT is_admin THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  SELECT json_build_object(
    'total_downloads', (
      SELECT COUNT(*) FROM download_log
      WHERE requested_at >= NOW() - (p_days || ' days')::INTERVAL
    ),
    'unique_users', (
      SELECT COUNT(DISTINCT user_id) FROM download_log
      WHERE requested_at >= NOW() - (p_days || ' days')::INTERVAL
    ),
    'by_type', (
      SELECT json_object_agg(download_type, count)
      FROM (
        SELECT download_type, COUNT(*) as count
        FROM download_log
        WHERE requested_at >= NOW() - (p_days || ' days')::INTERVAL
        GROUP BY download_type
      ) t
    ),
    'total_files', (
      SELECT COALESCE(SUM(file_count), 0) FROM download_log
      WHERE requested_at >= NOW() - (p_days || ' days')::INTERVAL
    ),
    'total_targets', (
      SELECT COALESCE(SUM(target_count), 0) FROM download_log
      WHERE requested_at >= NOW() - (p_days || ' days')::INTERVAL
    ),
    'recent_downloads', (
      SELECT json_agg(t)
      FROM (
        SELECT
          dl.id,
          dl.download_type,
          dl.target_count,
          dl.file_count,
          dl.requested_at,
          au.email,
          up.full_name
        FROM download_log dl
        LEFT JOIN auth.users au ON dl.user_id = au.id
        LEFT JOIN user_profiles up ON dl.user_id = up.user_id
        WHERE dl.requested_at >= NOW() - (p_days || ' days')::INTERVAL
        ORDER BY dl.requested_at DESC
        LIMIT 50
      ) t
    ),
    'most_downloaded_targets', (
      SELECT json_agg(t)
      FROM (
        SELECT
          target_id,
          COUNT(*) as download_count
        FROM download_log, unnest(target_ids) as target_id
        WHERE requested_at >= NOW() - (p_days || ' days')::INTERVAL
        GROUP BY target_id
        ORDER BY download_count DESC
        LIMIT 20
      ) t
    ),
    'downloads_by_day', (
      SELECT json_agg(t ORDER BY day)
      FROM (
        SELECT
          DATE(requested_at) as day,
          COUNT(*) as count
        FROM download_log
        WHERE requested_at >= NOW() - (p_days || ' days')::INTERVAL
        GROUP BY DATE(requested_at)
      ) t
    )
  ) INTO result;

  RETURN result;
END;
$$;

GRANT EXECUTE ON FUNCTION public.get_download_stats TO authenticated;


-- =============================================================================
-- get_activity_feed / get_activity_users (admin activity feed)
-- =============================================================================
-- Server-side replacement for the /api/admin/activity route's fetch-everything-
-- then-sort-in-JS approach: UNION the two activity sources (comments +
-- flag_audit_log), filter/sort/paginate in one scan, and return the page total
-- via a window count. Semantics mirror the route, with two 2026-08 fixes:
--   * comments now LEFT JOIN targets/objects, so object-parented comments
--     (comments.object_id) appear in the feed instead of being silently
--     dropped by the old inner join;
--   * inspection rows label their subject as target -> object -> spectrum
--     (spectra label = target_name/grating), degrading to '' if all FKs are NULL,
--     and every row now carries subject_kind ('target'|'object'|'spectrum')
--     so the client can build a link that resolves — the old single
--     /nirspec/targets/<display_id> href 404'd for object- and spectrum-scoped
--     rows, i.e. essentially all post-Phase-D inspection activity;
--   * the user filter matches rows whose user_id is in p_user_ids, plus (for
--     inspections) NULL-user system rows when p_include_system. No user filter
--     at all (empty p_user_ids, p_include_system=false) means everything.
-- SECURITY DEFINER because flag_audit_log's RLS is access-scoped, not
-- admin-scoped; the admin gate here is the authorization boundary.

CREATE OR REPLACE FUNCTION public.get_activity_feed(
  p_include_comments boolean DEFAULT true,
  p_include_inspections boolean DEFAULT true,
  p_user_ids uuid[] DEFAULT NULL,
  p_include_system boolean DEFAULT false,
  p_field_names text[] DEFAULT NULL,
  p_page integer DEFAULT 1,
  p_page_size integer DEFAULT 50
)
RETURNS TABLE (
  id text,
  type text,
  target_db_id integer,
  target_display_id text,
  user_id uuid,
  ts timestamp without time zone,
  content text,
  edited_at timestamp without time zone,
  field_name text,
  old_value integer,
  new_value integer,
  user_full_name text,
  user_is_group_account boolean,
  subject_kind text,
  total_count bigint
)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.get_activity_feed TO authenticated;

-- The activity page's user-filter dropdown: distinct users with any activity.
-- A NULL user_id row signals system-generated activity (NULL-user audit rows);
-- the route maps it to its synthetic "System" entry.
CREATE OR REPLACE FUNCTION public.get_activity_users()
RETURNS TABLE (
  user_id uuid,
  full_name text
)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
  IF NOT public.is_admin() THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  RETURN QUERY
  WITH active AS (
    SELECT DISTINCT c.user_id FROM comments c WHERE NOT c.is_deleted
    UNION
    SELECT DISTINCT f.user_id FROM flag_audit_log f
  )
  SELECT a.user_id, up.full_name
  FROM active a
  LEFT JOIN user_profiles up ON up.user_id = a.user_id
  ORDER BY (a.user_id IS NULL) DESC, up.full_name ASC NULLS LAST;
END;
$$;

GRANT EXECUTE ON FUNCTION public.get_activity_users TO authenticated;


-- =============================================================================
-- Admin list RPCs (admin audit 2026-07-03, Phase 1)
-- =============================================================================
-- One RPC per admin list, replacing PostgREST count:'exact' + hardcoded sort:
-- whitelisted sort column/direction (CASE-based ORDER BY, the
-- get_filtered_objects_paginated house pattern), windowed count(*) OVER()
-- total, and page-size clamping. All are STABLE **invoker-rights** functions
-- (the underlying tables are admin-readable via RLS; no definer needed) with
-- an explicit is_admin() gate for clean errors, SET search_path per the
-- definer-hardening convention.
--
-- get_admin_exposures and get_admin_exposure_neighbors MUST keep identical
-- filter predicates and ORDER BY expressions (including the e.id tiebreak):
-- the neighbors window feeds the detail page's prev/next + prefetch, which
-- must walk the exact order the list shows.

CREATE OR REPLACE FUNCTION public.get_admin_deployments(
  p_status text DEFAULT NULL,
  p_instrument text DEFAULT NULL,       -- 'nirspec' | 'nircam' | 'miri' | 'acswfc' | 'wfc3ir' | NULL
  p_sort_column text DEFAULT 'deployed_at',
  p_sort_direction text DEFAULT 'desc',
  p_page integer DEFAULT 1,
  p_page_size integer DEFAULT 50
)
RETURNS TABLE (
  id integer,
  observation text,
  field text,
  status text,
  n_targets integer,
  n_spectra integer,
  cfpipe_version text,
  deployed_at timestamptz,
  published_at timestamptz,
  revoked_at timestamptz,
  completed_at timestamptz,
  total_count bigint,
  -- the imaging instrument of a field deployment; NULL for an observation
  instrument text,
  changelog text
)
LANGUAGE plpgsql STABLE
SET search_path = public, pg_temp
AS $$
DECLARE
  v_limit integer := LEAST(GREATEST(COALESCE(p_page_size, 50), 1), 200);
  v_offset integer := GREATEST(COALESCE(p_page, 1) - 1, 0) * LEAST(GREATEST(COALESCE(p_page_size, 50), 1), 200);
BEGIN
  IF NOT public.is_admin() THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;
  IF p_sort_direction NOT IN ('asc', 'desc') THEN p_sort_direction := 'desc'; END IF;
  IF p_sort_column NOT IN ('id', 'deployed_at', 'status', 'scope') THEN
    p_sort_column := 'deployed_at';
  END IF;

  RETURN QUERY
  SELECT d.id, d.observation, d.field, d.status, d.n_targets, d.n_spectra,
         d.cfpipe_version, d.deployed_at, d.published_at, d.revoked_at,
         d.completed_at, count(*) OVER (), d.instrument, d.changelog
  FROM deployments d
  WHERE (p_status IS NULL OR d.status = p_status)
    AND (p_instrument IS NULL
         OR (p_instrument = 'nirspec' AND d.observation IS NOT NULL)
         OR d.instrument = p_instrument)
  ORDER BY
    CASE WHEN p_sort_column = 'deployed_at' AND p_sort_direction = 'desc' THEN d.deployed_at END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'deployed_at' AND p_sort_direction = 'asc'  THEN d.deployed_at END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'status' AND p_sort_direction = 'desc' THEN d.status END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'status' AND p_sort_direction = 'asc'  THEN d.status END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'scope' AND p_sort_direction = 'desc' THEN COALESCE(d.observation, d.field) END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'scope' AND p_sort_direction = 'asc'  THEN COALESCE(d.observation, d.field) END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'id' AND p_sort_direction = 'asc' THEN d.id END ASC,
    d.id DESC
  OFFSET v_offset LIMIT v_limit;
END;
$$;

GRANT EXECUTE ON FUNCTION public.get_admin_deployments TO authenticated;

-- Audit-log browse. Reads the first-class deploy_events.field column (Phase 3;
-- backfilled from the legacy metadata->>'field') and folds the actor display
-- name (full_name, falling back to username) into the row, replacing two extra
-- client round-trips.
CREATE OR REPLACE FUNCTION public.get_admin_deploy_events(
  p_action text DEFAULT NULL,
  p_observation text DEFAULT NULL,
  p_field text DEFAULT NULL,
  p_sort_column text DEFAULT 'occurred_at',
  p_sort_direction text DEFAULT 'desc',
  p_page integer DEFAULT 1,
  p_page_size integer DEFAULT 50
)
RETURNS TABLE (
  id uuid,
  action text,
  observation text,
  field text,
  deployment_id integer,
  status_to text,
  affected_count integer,
  occurred_at timestamptz,
  actor uuid,
  actor_name text,
  total_count bigint
)
LANGUAGE plpgsql STABLE
SET search_path = public, pg_temp
AS $$
DECLARE
  v_limit integer := LEAST(GREATEST(COALESCE(p_page_size, 50), 1), 200);
  v_offset integer := GREATEST(COALESCE(p_page, 1) - 1, 0) * LEAST(GREATEST(COALESCE(p_page_size, 50), 1), 200);
BEGIN
  IF NOT public.is_admin() THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;
  IF p_sort_direction NOT IN ('asc', 'desc') THEN p_sort_direction := 'desc'; END IF;
  IF p_sort_column NOT IN ('occurred_at', 'action') THEN
    p_sort_column := 'occurred_at';
  END IF;

  RETURN QUERY
  SELECT e.id, e.action, e.observation,
         e.field,
         e.deployment_id, e.status_to, e.affected_count, e.occurred_at,
         e.actor,
         COALESCE(up.full_name, up.username) AS actor_name,
         count(*) OVER ()
  FROM deploy_events e
  LEFT JOIN user_profiles up ON up.user_id = e.actor
  WHERE (p_action IS NULL OR e.action = p_action)
    AND (p_observation IS NULL OR e.observation = p_observation)
    AND (p_field IS NULL OR e.field = p_field)
  ORDER BY
    CASE WHEN p_sort_column = 'occurred_at' AND p_sort_direction = 'desc' THEN e.occurred_at END DESC,
    CASE WHEN p_sort_column = 'occurred_at' AND p_sort_direction = 'asc'  THEN e.occurred_at END ASC,
    CASE WHEN p_sort_column = 'action' AND p_sort_direction = 'desc' THEN e.action END DESC,
    CASE WHEN p_sort_column = 'action' AND p_sort_direction = 'asc'  THEN e.action END ASC,
    e.occurred_at DESC
  OFFSET v_offset LIMIT v_limit;
END;
$$;

GRANT EXECUTE ON FUNCTION public.get_admin_deploy_events TO authenticated;

CREATE OR REPLACE FUNCTION public.get_admin_storage_objects(
  p_product_type text DEFAULT NULL,
  p_status text DEFAULT NULL,
  p_field text DEFAULT NULL,
  p_observation text DEFAULT NULL,
  p_backend text DEFAULT NULL,
  p_sort_column text DEFAULT 'created_at',
  p_sort_direction text DEFAULT 'desc',
  p_page integer DEFAULT 1,
  p_page_size integer DEFAULT 50,
  p_search text DEFAULT NULL              -- substring ILIKE on storage_key
)
RETURNS TABLE (
  id bigint,
  storage_key text,
  product_type text,
  instrument text,
  observation text,
  field text,
  exposure_ref text,
  size_bytes bigint,
  content_hash text,
  backend text,
  status text,
  cfpipe_version text,
  created_at timestamptz,
  total_count bigint
)
LANGUAGE plpgsql STABLE
SET search_path = public, pg_temp
AS $$
DECLARE
  v_limit integer := LEAST(GREATEST(COALESCE(p_page_size, 50), 1), 200);
  v_offset integer := GREATEST(COALESCE(p_page, 1) - 1, 0) * LEAST(GREATEST(COALESCE(p_page_size, 50), 1), 200);
BEGIN
  IF NOT public.is_admin() THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;
  IF p_sort_direction NOT IN ('asc', 'desc') THEN p_sort_direction := 'desc'; END IF;
  IF p_sort_column NOT IN ('created_at', 'size_bytes', 'product_type', 'storage_key',
                           'observation', 'field', 'status') THEN
    p_sort_column := 'created_at';
  END IF;

  RETURN QUERY
  SELECT so.id, so.storage_key, so.product_type, so.instrument, so.observation,
         so.field, so.exposure_ref, so.size_bytes, so.content_hash, so.backend,
         so.status, so.cfpipe_version, so.created_at,
         count(*) OVER ()
  FROM storage_objects so
  WHERE (p_product_type IS NULL OR so.product_type = p_product_type)
    AND (p_status IS NULL OR so.status = p_status)
    AND (p_field IS NULL OR so.field = p_field)
    AND (p_observation IS NULL OR so.observation = p_observation)
    AND (p_backend IS NULL OR so.backend = p_backend)
    AND (p_search IS NULL OR so.storage_key ILIKE '%' || p_search || '%')
  ORDER BY
    CASE WHEN p_sort_column = 'created_at' AND p_sort_direction = 'desc' THEN so.created_at END DESC,
    CASE WHEN p_sort_column = 'created_at' AND p_sort_direction = 'asc'  THEN so.created_at END ASC,
    CASE WHEN p_sort_column = 'size_bytes' AND p_sort_direction = 'desc' THEN so.size_bytes END DESC,
    CASE WHEN p_sort_column = 'size_bytes' AND p_sort_direction = 'asc'  THEN so.size_bytes END ASC,
    CASE WHEN p_sort_column = 'product_type' AND p_sort_direction = 'desc' THEN so.product_type END DESC,
    CASE WHEN p_sort_column = 'product_type' AND p_sort_direction = 'asc'  THEN so.product_type END ASC,
    CASE WHEN p_sort_column = 'storage_key' AND p_sort_direction = 'desc' THEN so.storage_key END DESC,
    CASE WHEN p_sort_column = 'storage_key' AND p_sort_direction = 'asc'  THEN so.storage_key END ASC,
    CASE WHEN p_sort_column = 'observation' AND p_sort_direction = 'desc' THEN so.observation END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'observation' AND p_sort_direction = 'asc'  THEN so.observation END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'field' AND p_sort_direction = 'desc' THEN so.field END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'field' AND p_sort_direction = 'asc'  THEN so.field END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'status' AND p_sort_direction = 'desc' THEN so.status END DESC,
    CASE WHEN p_sort_column = 'status' AND p_sort_direction = 'asc'  THEN so.status END ASC,
    so.id DESC
  OFFSET v_offset LIMIT v_limit;
END;
$$;

GRANT EXECUTE ON FUNCTION public.get_admin_storage_objects TO authenticated;

CREATE OR REPLACE FUNCTION public.get_admin_exposures(
  p_field text DEFAULT NULL,
  p_filter text DEFAULT NULL,
  p_detector text DEFAULT NULL,
  p_review_status text DEFAULT NULL,
  p_stage text DEFAULT NULL,
  p_correction text DEFAULT NULL,
  p_sort_column text DEFAULT 'filename',   -- 'filename' = the compound (field, filter, filename) list order
  p_sort_direction text DEFAULT 'asc',
  p_page integer DEFAULT 1,
  p_page_size integer DEFAULT 50,
  p_search text DEFAULT NULL,              -- ILIKE pattern on filename; callers pre-translate
                                           -- the operator's glob (web/lib/admin/exposure-search.ts)
  p_instrument text DEFAULT NULL           -- 'nircam' | 'miri' | 'acswfc' | 'wfc3ir'; NULL = every instrument.
                                           -- Last, so a caller that predates it still resolves.
)
RETURNS TABLE (
  id integer,
  instrument text,
  field text,
  filter text,
  detector text,
  filename text,
  visit text,
  date_obs timestamp without time zone,
  ra_center double precision,
  dec_center double precision,
  stage text,
  review_status text,
  correction text,
  png_path text,
  full_png_path text,
  image_width integer,
  image_height integer,
  mask_regions jsonb,
  notes text,
  -- Carried so the web client's review-decision overlay can compare its
  -- acked/queued stamps against the row instead of treating list rows as
  -- stampless (which would let a stale overlay shadow a newer decision made
  -- from another device for the rest of the session).
  review_decided_at timestamptz,
  created_at timestamp without time zone,
  updated_at timestamp without time zone,
  total_count bigint
)
LANGUAGE plpgsql STABLE
SET search_path = public, pg_temp
AS $$
DECLARE
  v_limit integer := LEAST(GREATEST(COALESCE(p_page_size, 50), 1), 200);
  v_offset integer := GREATEST(COALESCE(p_page, 1) - 1, 0) * LEAST(GREATEST(COALESCE(p_page_size, 50), 1), 200);
BEGIN
  IF NOT public.is_admin() THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;
  IF p_sort_direction NOT IN ('asc', 'desc') THEN p_sort_direction := 'asc'; END IF;
  IF p_sort_column NOT IN ('filename', 'field', 'instrument', 'filter', 'detector', 'stage',
                           'review_status', 'date_obs', 'updated_at') THEN
    p_sort_column := 'filename';
  END IF;

  RETURN QUERY
  SELECT e.id, e.instrument, e.field, e.filter, e.detector, e.filename, e.visit, e.date_obs,
         e.ra_center, e.dec_center, e.stage, e.review_status,
         e.correction, e.png_path, e.full_png_path, e.image_width,
         e.image_height, e.mask_regions, e.notes, e.review_decided_at,
         e.created_at, e.updated_at,
         count(*) OVER ()
  FROM exposures e
  WHERE (p_field IS NULL OR e.field = p_field)
    AND (p_instrument IS NULL OR e.instrument = p_instrument)
    AND (p_filter IS NULL OR e.filter = p_filter)
    AND (p_detector IS NULL OR e.detector = p_detector)
    AND (p_review_status IS NULL OR e.review_status = p_review_status)
    AND (p_stage IS NULL OR e.stage = p_stage)
    AND (p_correction IS NULL OR e.correction = p_correction)
    AND (p_search IS NULL OR p_search = '' OR e.filename ILIKE p_search)
  ORDER BY
    -- Keep in lockstep with get_admin_exposure_neighbors. The list order is
    -- (field, instrument, filter, filename): a field's instruments together.
    CASE WHEN p_sort_column = 'filename' AND p_sort_direction = 'asc'  THEN e.field END ASC,
    CASE WHEN p_sort_column = 'filename' AND p_sort_direction = 'asc'  THEN e.instrument END ASC,
    CASE WHEN p_sort_column = 'filename' AND p_sort_direction = 'asc'  THEN e.filter END ASC,
    CASE WHEN p_sort_column = 'filename' AND p_sort_direction = 'asc'  THEN e.filename END ASC,
    CASE WHEN p_sort_column = 'filename' AND p_sort_direction = 'desc' THEN e.field END DESC,
    CASE WHEN p_sort_column = 'filename' AND p_sort_direction = 'desc' THEN e.instrument END DESC,
    CASE WHEN p_sort_column = 'filename' AND p_sort_direction = 'desc' THEN e.filter END DESC,
    CASE WHEN p_sort_column = 'filename' AND p_sort_direction = 'desc' THEN e.filename END DESC,
    CASE WHEN p_sort_column = 'field' AND p_sort_direction = 'asc'  THEN e.field END ASC,
    CASE WHEN p_sort_column = 'field' AND p_sort_direction = 'desc' THEN e.field END DESC,
    CASE WHEN p_sort_column = 'instrument' AND p_sort_direction = 'asc'  THEN e.instrument END ASC,
    CASE WHEN p_sort_column = 'instrument' AND p_sort_direction = 'desc' THEN e.instrument END DESC,
    CASE WHEN p_sort_column = 'filter' AND p_sort_direction = 'asc'  THEN e.filter END ASC,
    CASE WHEN p_sort_column = 'filter' AND p_sort_direction = 'desc' THEN e.filter END DESC,
    CASE WHEN p_sort_column = 'detector' AND p_sort_direction = 'asc'  THEN e.detector END ASC,
    CASE WHEN p_sort_column = 'detector' AND p_sort_direction = 'desc' THEN e.detector END DESC,
    CASE WHEN p_sort_column = 'stage' AND p_sort_direction = 'asc'  THEN e.stage END ASC,
    CASE WHEN p_sort_column = 'stage' AND p_sort_direction = 'desc' THEN e.stage END DESC,
    CASE WHEN p_sort_column = 'review_status' AND p_sort_direction = 'asc'  THEN e.review_status END ASC,
    CASE WHEN p_sort_column = 'review_status' AND p_sort_direction = 'desc' THEN e.review_status END DESC,
    CASE WHEN p_sort_column = 'date_obs' AND p_sort_direction = 'asc'  THEN e.date_obs END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'date_obs' AND p_sort_direction = 'desc' THEN e.date_obs END DESC NULLS LAST,
    CASE WHEN p_sort_column = 'updated_at' AND p_sort_direction = 'asc'  THEN e.updated_at END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'updated_at' AND p_sort_direction = 'desc' THEN e.updated_at END DESC NULLS LAST,
    e.id ASC
  OFFSET v_offset LIMIT v_limit;
END;
$$;

GRANT EXECUTE ON FUNCTION public.get_admin_exposures TO authenticated;

-- The detail page's prev/next nav: absolute positions of the current exposure
-- and its ±p_window neighbors within the SAME filtered, ordered set the list
-- shows. Bounded transfer (≤ 2*window+1 rows) — replaces the unbounded
-- fetch-every-matching-id nav cache. Returns zero rows if p_current_id does
-- not match the filters.
CREATE OR REPLACE FUNCTION public.get_admin_exposure_neighbors(
  p_current_id integer,
  p_field text DEFAULT NULL,
  p_filter text DEFAULT NULL,
  p_detector text DEFAULT NULL,
  p_review_status text DEFAULT NULL,
  p_stage text DEFAULT NULL,
  p_correction text DEFAULT NULL,
  p_sort_column text DEFAULT 'filename',
  p_sort_direction text DEFAULT 'asc',
  p_window integer DEFAULT 3,
  p_search text DEFAULT NULL,  -- ILIKE pattern on filename; same contract as get_admin_exposures
  p_instrument text DEFAULT NULL
)
RETURNS TABLE (
  id integer,
  nav_position bigint,   -- 1-based rank in the filtered set ("position" is reserved)
  total_count bigint
)
LANGUAGE plpgsql STABLE
SET search_path = public, pg_temp
AS $$
DECLARE
  v_window integer := LEAST(GREATEST(COALESCE(p_window, 3), 1), 25);
BEGIN
  IF NOT public.is_admin() THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;
  IF p_sort_direction NOT IN ('asc', 'desc') THEN p_sort_direction := 'asc'; END IF;
  IF p_sort_column NOT IN ('filename', 'field', 'instrument', 'filter', 'detector', 'stage',
                           'review_status', 'date_obs', 'updated_at') THEN
    p_sort_column := 'filename';
  END IF;

  RETURN QUERY
  WITH ranked AS (
    SELECT e.id AS exp_id,
           row_number() OVER (ORDER BY
             -- Keep in lockstep with get_admin_exposures.
             CASE WHEN p_sort_column = 'filename' AND p_sort_direction = 'asc'  THEN e.field END ASC,
             CASE WHEN p_sort_column = 'filename' AND p_sort_direction = 'asc'  THEN e.instrument END ASC,
             CASE WHEN p_sort_column = 'filename' AND p_sort_direction = 'asc'  THEN e.filter END ASC,
             CASE WHEN p_sort_column = 'filename' AND p_sort_direction = 'asc'  THEN e.filename END ASC,
             CASE WHEN p_sort_column = 'filename' AND p_sort_direction = 'desc' THEN e.field END DESC,
             CASE WHEN p_sort_column = 'filename' AND p_sort_direction = 'desc' THEN e.instrument END DESC,
             CASE WHEN p_sort_column = 'filename' AND p_sort_direction = 'desc' THEN e.filter END DESC,
             CASE WHEN p_sort_column = 'filename' AND p_sort_direction = 'desc' THEN e.filename END DESC,
             CASE WHEN p_sort_column = 'field' AND p_sort_direction = 'asc'  THEN e.field END ASC,
             CASE WHEN p_sort_column = 'field' AND p_sort_direction = 'desc' THEN e.field END DESC,
             CASE WHEN p_sort_column = 'instrument' AND p_sort_direction = 'asc'  THEN e.instrument END ASC,
             CASE WHEN p_sort_column = 'instrument' AND p_sort_direction = 'desc' THEN e.instrument END DESC,
             CASE WHEN p_sort_column = 'filter' AND p_sort_direction = 'asc'  THEN e.filter END ASC,
             CASE WHEN p_sort_column = 'filter' AND p_sort_direction = 'desc' THEN e.filter END DESC,
             CASE WHEN p_sort_column = 'detector' AND p_sort_direction = 'asc'  THEN e.detector END ASC,
             CASE WHEN p_sort_column = 'detector' AND p_sort_direction = 'desc' THEN e.detector END DESC,
             CASE WHEN p_sort_column = 'stage' AND p_sort_direction = 'asc'  THEN e.stage END ASC,
             CASE WHEN p_sort_column = 'stage' AND p_sort_direction = 'desc' THEN e.stage END DESC,
             CASE WHEN p_sort_column = 'review_status' AND p_sort_direction = 'asc'  THEN e.review_status END ASC,
             CASE WHEN p_sort_column = 'review_status' AND p_sort_direction = 'desc' THEN e.review_status END DESC,
             CASE WHEN p_sort_column = 'date_obs' AND p_sort_direction = 'asc'  THEN e.date_obs END ASC NULLS LAST,
             CASE WHEN p_sort_column = 'date_obs' AND p_sort_direction = 'desc' THEN e.date_obs END DESC NULLS LAST,
             CASE WHEN p_sort_column = 'updated_at' AND p_sort_direction = 'asc'  THEN e.updated_at END ASC NULLS LAST,
             CASE WHEN p_sort_column = 'updated_at' AND p_sort_direction = 'desc' THEN e.updated_at END DESC NULLS LAST,
             e.id ASC
           ) AS rn,
           count(*) OVER () AS n
    FROM exposures e
    WHERE (p_field IS NULL OR e.field = p_field)
      AND (p_instrument IS NULL OR e.instrument = p_instrument)
      AND (p_filter IS NULL OR e.filter = p_filter)
      AND (p_detector IS NULL OR e.detector = p_detector)
      AND (p_review_status IS NULL OR e.review_status = p_review_status)
      AND (p_stage IS NULL OR e.stage = p_stage)
        AND (p_correction IS NULL OR e.correction = p_correction)
        AND (p_search IS NULL OR p_search = '' OR e.filename ILIKE p_search)
  ),
  cur AS (
    SELECT r.rn AS rn0 FROM ranked r WHERE r.exp_id = p_current_id
  )
  SELECT r.exp_id, r.rn, r.n
  FROM ranked r, cur
  WHERE r.rn BETWEEN cur.rn0 - v_window AND cur.rn0 + v_window
  ORDER BY r.rn;
END;
$$;

GRANT EXECUTE ON FUNCTION public.get_admin_exposure_neighbors TO authenticated;

-- Distinct facet values for the admin filter dropdowns, one grouped scan per
-- facet — replaces the fetch-every-row-then-Set() option builders.
CREATE OR REPLACE FUNCTION public.get_admin_exposure_facets()
RETURNS TABLE (kind text, value text)
LANGUAGE plpgsql STABLE
SET search_path = public, pg_temp
AS $$
BEGIN
  IF NOT public.is_admin() THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  RETURN QUERY
  SELECT 'field'::text, e.field FROM exposures e GROUP BY e.field
  UNION ALL
  SELECT 'instrument'::text, e.instrument FROM exposures e GROUP BY e.instrument
  UNION ALL
  SELECT 'filter'::text, e.filter FROM exposures e GROUP BY e.filter
  UNION ALL
  SELECT 'detector'::text, e.detector FROM exposures e GROUP BY e.detector
  UNION ALL
  SELECT 'stage'::text, e.stage FROM exposures e GROUP BY e.stage
  ORDER BY 1, 2;
END;
$$;

GRANT EXECUTE ON FUNCTION public.get_admin_exposure_facets() TO authenticated;

CREATE OR REPLACE FUNCTION public.get_admin_storage_facets()
RETURNS TABLE (kind text, value text)
LANGUAGE plpgsql STABLE
SET search_path = public, pg_temp
AS $$
BEGIN
  IF NOT public.is_admin() THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  RETURN QUERY
  SELECT 'product_type'::text, so.product_type FROM storage_objects so GROUP BY so.product_type
  UNION ALL
  SELECT 'status'::text, so.status FROM storage_objects so GROUP BY so.status
  UNION ALL
  SELECT 'backend'::text, so.backend FROM storage_objects so GROUP BY so.backend
  UNION ALL
  SELECT 'field'::text, so.field FROM storage_objects so WHERE so.field IS NOT NULL GROUP BY so.field
  UNION ALL
  SELECT 'observation'::text, so.observation FROM storage_objects so WHERE so.observation IS NOT NULL GROUP BY so.observation
  ORDER BY 1, 2;
END;
$$;

GRANT EXECUTE ON FUNCTION public.get_admin_storage_facets() TO authenticated;


-- =============================================================================
-- get_storage_budget (epic #210, F1; classes P2)
-- =============================================================================
-- Bytes-at-rest budget against the cap. Egress is free (OSN academic service),
-- so the budget tracks storage only. Sums every storage_objects KEY that still
-- holds bytes in the data bucket at its stored size (COALESCE(stored_size_bytes,
-- size_bytes): a gzipped mosaic costs its compressed size), plus aggregated tile
-- bytes from map_layers (tiles are kept on R2 and intentionally not indexed
-- per-object). SECURITY DEFINER + admin gate so a non-admin cannot enumerate the
-- registry. Used by `campfire status` (admins) and the admin dashboard.
--
-- "Still holds bytes" is every status except 'collected': a superseded or
-- revoked row is a GC-pending tombstone whose object is still in the bucket
-- (`deploy revoke` retains bytes by design; nothing deletes until a gc), so
-- hiding a field must not make the usage drop. (backend, bucket, storage_key)
-- is unique across all statuses, so a row is a key and nothing is counted twice.
--
-- by_class (data releases P2): live (active) / archive (archived) / gc_pending
-- (superseded + revoked) / collected. live + archive + gc_pending =
-- registry_bytes. A collected archive row keeps its hash, size and date but no
-- bytes (design §4.2), so it is reported by count and logical size and never
-- counted against the cap.
--
-- The cap stays hard-coded: OSN allocations are expandable on request (NIRCam
-- overhaul D2), so the number is an alarm threshold for operators, not a quota
-- the system enforces. Change it here when the allocation changes.

CREATE OR REPLACE FUNCTION public.get_storage_budget()
RETURNS json
-- STABLE (perf T1-5 / #501): read-only, so the planner may cache and
-- fold the call; it was declared VOLATILE by default.
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  result JSON;
  is_admin BOOLEAN;
  cap_bytes BIGINT := 20::BIGINT * 1024 * 1024 * 1024 * 1024;  -- 20 TB (OSN allocation)
  registry_bytes BIGINT;
  tile_bytes BIGINT;
  total_bytes BIGINT;
BEGIN
  SELECT COALESCE(up.is_admin, false) INTO is_admin
  FROM user_profiles up
  WHERE up.user_id = auth.uid();

  -- Admin (web/CLI login) OR service_role (CLI --local / headless deploy). Both are
  -- trusted callers of the registry; everyone else is denied. NULL is_admin (no uid /
  -- no profile) coalesces to false so the gate is fail-closed — stronger than the
  -- get_download_stats pattern, which relies on authenticated-only EXECUTE to mask it.
  IF NOT (COALESCE(is_admin, false) OR COALESCE(auth.role(), '') = 'service_role') THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  -- Everything that still occupies the bucket, at its stored size (see the
  -- header comment: every status but 'collected').
  SELECT COALESCE(SUM(COALESCE(stored_size_bytes, size_bytes)), 0) INTO registry_bytes
  FROM storage_objects
  WHERE status <> 'collected';

  SELECT COALESCE(SUM(total_size_bytes), 0) INTO tile_bytes
  FROM map_layers;

  total_bytes := registry_bytes + tile_bytes;

  SELECT json_build_object(
    'cap_bytes', cap_bytes,
    'total_bytes', total_bytes,
    'pct_used', ROUND((total_bytes::NUMERIC / NULLIF(cap_bytes, 0)) * 100, 2),
    'registry_bytes', registry_bytes,
    'tile_bytes', tile_bytes,
    -- P2 classes. live + archive + gc_pending = registry_bytes; collected occupies nothing.
    'by_class', json_build_object(
      'live', (SELECT json_build_object('count', COUNT(*), 'bytes', COALESCE(SUM(COALESCE(stored_size_bytes, size_bytes)), 0))
               FROM storage_objects WHERE status = 'active'),
      'archive', (SELECT json_build_object('count', COUNT(*), 'bytes', COALESCE(SUM(COALESCE(stored_size_bytes, size_bytes)), 0))
                  FROM storage_objects WHERE status IN ('archived', 'collecting')),
      'gc_pending', (SELECT json_build_object('count', COUNT(*), 'bytes', COALESCE(SUM(COALESCE(stored_size_bytes, size_bytes)), 0))
                     FROM storage_objects WHERE status IN ('superseded', 'revoked')),
      'collected', (SELECT json_build_object('count', COUNT(*), 'bytes', 0,
                                             'logical_bytes', COALESCE(SUM(size_bytes), 0))
                    FROM storage_objects WHERE status = 'collected')
    ),
    'by_backend', (
      SELECT COALESCE(json_object_agg(backend, bytes), '{}'::json)
      FROM (
        SELECT backend, SUM(COALESCE(stored_size_bytes, size_bytes)) AS bytes
        FROM storage_objects WHERE status <> 'collected'
        GROUP BY backend
      ) t
    ),
    'by_bucket', (
      SELECT COALESCE(json_object_agg(bucket, bytes), '{}'::json)
      FROM (
        SELECT bucket, SUM(COALESCE(stored_size_bytes, size_bytes)) AS bytes
        FROM storage_objects WHERE status <> 'collected'
        GROUP BY bucket
      ) t
    ),
    'by_product_type', (
      SELECT COALESCE(json_object_agg(product_type, bytes), '{}'::json)
      FROM (
        SELECT product_type, SUM(COALESCE(stored_size_bytes, size_bytes)) AS bytes
        FROM storage_objects WHERE status <> 'collected'
        GROUP BY product_type
      ) t
    ),
    -- Every status, counted and at logical size (what the files measure
    -- locally); the bucket cost of each class is in by_class.
    'by_status', (
      SELECT COALESCE(json_object_agg(status, json_build_object('count', cnt, 'bytes', bytes)), '{}'::json)
      FROM (
        SELECT status, COUNT(*) AS cnt, SUM(size_bytes) AS bytes
        FROM storage_objects
        GROUP BY status
      ) t
    )
  ) INTO result;

  RETURN result;
END;
$$;

GRANT EXECUTE ON FUNCTION public.get_storage_budget TO authenticated, service_role;


-- =============================================================================
-- Admin dashboard (/admin)
-- =============================================================================
-- One read model behind the admin landing page: the deploy leases that are
-- live right now, the review backlogs, the access queue, deployment
-- provenance, the newest sync snapshot and the 7-day activity counters.
-- SECURITY DEFINER with the admin / service_role gate the registry RPCs use:
-- objects, comments and flag_audit_log carry program-overlap RLS, so an
-- invoker-rights aggregate would undercount for an admin with partial grants,
-- and reconciliation-orphaned objects (programs = '{}') would never count.
-- Only what the page renders is computed here; the lists it shows
-- (deployments, deploy events, releases, storage budget, archive overview)
-- come from their existing RPCs through /api/admin/dashboard.
CREATE OR REPLACE FUNCTION public.get_admin_dashboard()
RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_is_admin boolean;
  v_deploy record;
  v_nircam record;
  v_objects record;
  v_access record;
  v_activity record;
BEGIN
  SELECT COALESCE(up.is_admin, false) INTO v_is_admin
  FROM user_profiles up WHERE up.user_id = auth.uid();
  IF NOT (COALESCE(v_is_admin, false) OR COALESCE(auth.role(), '') = 'service_role') THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  SELECT
    count(*) FILTER (WHERE d.status = 'draft') AS drafts,
    count(*) FILTER (WHERE d.deployed_at > now() - interval '7 days') AS deployed_7d,
    count(*) FILTER (WHERE d.status = 'published' AND d.cfpipe_version IS NOT NULL
                     AND d.cfpipe_version !~ '^[0-9]+\.[0-9]+\.[0-9]+$') AS unreleased_published,
    count(*) FILTER (WHERE d.status = 'published'
                     AND (d.cfpipe_version IS NULL OR d.crds_context IS NULL)) AS missing_provenance,
    count(DISTINCT d.crds_context) FILTER (WHERE d.status = 'published') AS crds_contexts,
    max(d.deployed_at) AS latest_deployed_at
  INTO v_deploy
  FROM deployments d;

  SELECT
    count(*) AS total,
    count(*) FILTER (WHERE ne.review_status = 'pending') AS pending,
    count(*) FILTER (WHERE ne.review_status IN ('approved', 'excluded')) AS done,
    count(*) FILTER (WHERE ne.correction = 'needed') AS needs_correction
  INTO v_nircam
  FROM exposures ne;

  -- Uninspected = quality 0 (the "Not Inspected" enum value) on a live object
  -- with a published spectrum; needs_review is the derived P3 flag.
  SELECT
    count(*) FILTER (WHERE o.is_active AND o.has_published_spectrum) AS published,
    count(*) FILTER (WHERE o.is_active AND o.has_published_spectrum
                     AND COALESCE(o.redshift_quality, 0) = 0) AS uninspected,
    count(*) FILTER (WHERE o.is_active AND o.needs_review) AS needs_review
  INTO v_objects
  FROM objects o;

  SELECT count(*) AS pending, min(r.created_at) AS oldest_at
  INTO v_access
  FROM inspection_access_requests r
  WHERE r.status = 'pending';

  -- comments.created_at and flag_audit_log.changed_at are naive UTC, so the
  -- window compares against now() AT TIME ZONE 'utc'.
  SELECT
    (SELECT count(*) FROM flag_audit_log f
     WHERE f.changed_at > (now() AT TIME ZONE 'utc') - interval '7 days') AS inspections_7d,
    (SELECT count(DISTINCT f.user_id) FROM flag_audit_log f
     WHERE f.user_id IS NOT NULL
       AND f.changed_at > (now() AT TIME ZONE 'utc') - interval '7 days') AS inspectors_7d,
    (SELECT count(*) FROM comments c
     WHERE NOT c.is_deleted
       AND c.created_at > (now() AT TIME ZONE 'utc') - interval '7 days') AS comments_7d
  INTO v_activity;

  RETURN jsonb_build_object(
    'generated_at', now(),
    -- Live deploy leases; `stale` is the dr_readiness rule (heartbeat older
    -- than deploy_lease_ttl()).
    'leases', (
      SELECT COALESCE(jsonb_agg(jsonb_build_object(
          'scope_type', s.scope_type,
          'scope_key', s.scope_key,
          'since', s.in_progress_since,
          'heartbeat_at', s.heartbeat_at,
          'host', s.in_progress_host,
          'actor_name', up.full_name,
          'stale', COALESCE(s.heartbeat_at, s.in_progress_since) < now() - deploy_lease_ttl())
        ORDER BY s.in_progress_since), '[]'::jsonb)
      FROM deploy_scope_state s
      LEFT JOIN user_profiles up ON up.user_id = s.in_progress_by
      WHERE s.in_progress_since IS NOT NULL),
    'deployments', jsonb_build_object(
      'drafts', v_deploy.drafts,
      'deployed_7d', v_deploy.deployed_7d,
      'unreleased_published', v_deploy.unreleased_published,
      'missing_provenance', v_deploy.missing_provenance,
      'crds_contexts', v_deploy.crds_contexts,
      'latest_deployed_at', v_deploy.latest_deployed_at),
    'review', jsonb_build_object(
      'nircam', jsonb_build_object(
        'total', v_nircam.total,
        'pending', v_nircam.pending,
        'done', v_nircam.done,
        'needs_correction', v_nircam.needs_correction,
        'top', (
          SELECT COALESCE(jsonb_agg(jsonb_build_object(
              'field', t.field, 'filter', t.filter, 'pending', t.pending)
            ORDER BY t.pending DESC, t.field, t.filter), '[]'::jsonb)
          FROM (SELECT ne.field, ne.filter, count(*) AS pending
                FROM exposures ne
                WHERE ne.review_status = 'pending'
                GROUP BY ne.field, ne.filter
                ORDER BY count(*) DESC, ne.field, ne.filter
                LIMIT 4) t)),
      'objects', jsonb_build_object(
        'published', v_objects.published,
        'uninspected', v_objects.uninspected,
        'needs_review', v_objects.needs_review,
        'top', (
          SELECT COALESCE(jsonb_agg(jsonb_build_object(
              'field', t.field, 'uninspected', t.uninspected)
            ORDER BY t.uninspected DESC, t.field), '[]'::jsonb)
          FROM (SELECT o.field, count(*) AS uninspected
                FROM objects o
                WHERE o.is_active AND o.has_published_spectrum
                  AND COALESCE(o.redshift_quality, 0) = 0
                GROUP BY o.field
                ORDER BY count(*) DESC, o.field
                LIMIT 4) t))),
    'access', jsonb_build_object(
      'pending_requests', v_access.pending,
      'oldest_request_at', v_access.oldest_at),
    'activity', jsonb_build_object(
      'inspections_7d', v_activity.inspections_7d,
      'inspectors_7d', v_activity.inspectors_7d,
      'comments_7d', v_activity.comments_7d),
    'sync_snapshot', (
      SELECT to_jsonb(x) FROM (
        SELECT s.status, s.started_at, s.completed_at, s.error
        FROM sync_snapshots s
        ORDER BY s.created_at DESC
        LIMIT 1) x)
  );
END;
$$;

REVOKE ALL ON FUNCTION public.get_admin_dashboard() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.get_admin_dashboard() TO authenticated, service_role;

-- get_admin_recent_activity: the dashboard's activity feed. A LIMIT-only
-- variant of get_activity_feed: two index-served LIMIT scans (idx_audit_time,
-- idx_comments_created) instead of materializing the comments ∪
-- flag_audit_log union for a window count. Returns subject_kind so the
-- client builds a link that resolves (object → /nirspec/objects/<id>,
-- target → the /nirspec/targets/<id> shim, spectrum → text). Naive-timestamp
-- columns are converted AT TIME ZONE 'utc' so both sources merge on one
-- timestamptz.
CREATE OR REPLACE FUNCTION public.get_admin_recent_activity(p_limit integer DEFAULT 10)
RETURNS TABLE (
  id text,
  type text,
  subject_kind text,
  display_id text,
  user_id uuid,
  user_full_name text,
  ts timestamptz,
  content text,
  field_name text,
  old_value integer,
  new_value integer
)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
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
$$;

REVOKE ALL ON FUNCTION public.get_admin_recent_activity(p_limit integer) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.get_admin_recent_activity(p_limit integer) TO authenticated;


-- =============================================================================
-- Intermediate-product lifecycle (epic #210, B2/B3)
-- =============================================================================
-- The publish/revoke/recover flow for draft science. spectra.deploy_status is
-- the user-facing visibility gate (B1); these RPCs are the only sanctioned way
-- to transition it, and they keep targets/objects.has_published_spectrum and the
-- deploy_events audit log in lockstep. All are SECURITY DEFINER + admin/service_role
-- gated (the same gate as get_storage_budget): callers are the deploy CLI
-- (service_role / admin token) and the B3 admin web actions (admin session).

-- get_lifecycle_status: the capability marker the deploy CLI checks before any
-- `--in-prep` upload. It introspects the LIVE catalog to confirm B1 (#217) is
-- applied to *this* database: the deploy_status column exists AND the reader RPCs
-- actually carry the p_include_unpublished predicate. Returns enabled=false (not
-- an error) when B1 is absent, so `deploy --in-prep` can abort cleanly; if even
-- this function is missing, the client catches the RPC-not-found and aborts too.
CREATE OR REPLACE FUNCTION public.get_lifecycle_status()
RETURNS json
-- STABLE (perf T1-5 / #501): read-only, so the planner may cache and
-- fold the call; it was declared VOLATILE by default.
LANGUAGE plpgsql STABLE SECURITY DEFINER
AS $$
DECLARE
  v_is_admin boolean;
  v_has_status_col boolean;
  v_has_target_flag boolean;
  v_reader_threaded boolean;
BEGIN
  SELECT COALESCE(up.is_admin, false) INTO v_is_admin
  FROM user_profiles up WHERE up.user_id = auth.uid();
  IF NOT (COALESCE(v_is_admin, false) OR COALESCE(auth.role(), '') = 'service_role') THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  SELECT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'public' AND table_name = 'spectra' AND column_name = 'deploy_status'
  ) INTO v_has_status_col;

  SELECT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'public' AND table_name = 'targets' AND column_name = 'has_published_spectrum'
  ) INTO v_has_target_flag;

  -- A representative reader RPC must carry the predicate parameter — proof that
  -- B1's reader-threading (not just the column) is deployed.
  SELECT EXISTS (
    SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = 'public' AND p.proname = 'get_filtered_object_ids'
      AND pg_get_function_arguments(p.oid) LIKE '%p_include_unpublished%'
  ) INTO v_reader_threaded;

  RETURN json_build_object(
    'enabled', (v_has_status_col AND v_has_target_flag AND v_reader_threaded),
    'version', 1,
    'checks', json_build_object(
      'spectra_deploy_status', v_has_status_col,
      'targets_has_published_spectrum', v_has_target_flag,
      'reader_p_include_unpublished', v_reader_threaded
    )
  );
END;
$$;

GRANT EXECUTE ON FUNCTION public.get_lifecycle_status() TO authenticated, service_role;


-- recompute_has_published_spectrum: refresh targets/objects.has_published_spectrum
-- (the B1 object/target visibility gate) from the current spectra.deploy_status.
-- Scope by p_target_names (publish/revoke) or p_field (reconcile, after membership
-- changes). A target is published iff a member spectrum is; an object is published
-- iff a member target is. Fail-closed default is TRUE, so this MUST run after any
-- status change or membership relink — forgetting it leaves rows over-visible.
DROP FUNCTION IF EXISTS public.recompute_has_published_spectrum(text[], text);
CREATE OR REPLACE FUNCTION public.recompute_has_published_spectrum(
  p_target_names text[] DEFAULT NULL,
  p_field text DEFAULT NULL
)
RETURNS json
LANGUAGE plpgsql SECURITY DEFINER
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.recompute_has_published_spectrum(text[], text) TO authenticated, service_role;


-- =============================================================================
-- Needs-review
-- =============================================================================
-- One rule: an object signed off at quality 1-3 needs review iff its set of
-- PUBLISHED member spectra differs from the set the inspector saw at sign-off
-- (objects.reviewed_spectrum_ids). Quality 4 never badges, reprocessing never
-- badges, the auto redshift moving never badges. The flag is a derived column
-- (objects.needs_review) so the list RPCs filter on an indexed boolean instead
-- of a per-row membership join (the band-filter perf trap, plan §11 H72).
--
-- recompute_needs_review(p_object_ids): set-based recompute for the given
-- objects; returns how many flags flipped. Called by the statement triggers in
-- triggers.sql (spectra insert / delete / deploy_status / target_name; targets
-- object_id / delete; objects quality / sign-off / is_active) and by the seed.
-- SECURITY DEFINER: it must see every member spectrum regardless of the
-- caller's RLS scope (a mixed public/proprietary object), and its UPDATE must
-- not depend on the caller's objects policy. A flip bumps updated_at so sync
-- clients pick it up (enforce_object_user_update_scope ignores both columns).
CREATE OR REPLACE FUNCTION public.recompute_needs_review(p_object_ids integer[])
RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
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
$$;

REVOKE ALL ON FUNCTION public.recompute_needs_review(integer[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.recompute_needs_review(integer[]) TO service_role;


-- seed_reviewed_spectra: one-time seeding (D-P3-1), paged server-side and
-- driven by scripts/backfill_reviewed_spectra.py. Pending = signed off with a
-- NULL reviewed set. For each pending object the reviewed set becomes the
-- member spectra whose row existed at sign-off (created_at <=
-- last_inspected_at), whatever their publication status is NOW: a spectrum
-- deployed after the inspector's last look is "unseen" and badges (46 objects
-- in production on 2026-10-12), one revoked since the sign-off "left" and
-- badges, and everything else clears. (The row's status at sign-off is not
-- recorded anywhere, so existence is the best reconstruction; in production
-- every spectrum is published, so the seed is exact today.) The stamping
-- UPDATE fires the objects statement trigger, which recomputes the flag; the
-- flip count is measured around it.
--   p_after_id / p_limit : keyset page over pending ids (resumable);
--   p_object_ids         : restrict to these ids (tests);
--   p_dry_run            : count the pending ids in the page, write nothing.
-- Returns {scanned, seeded, flipped, last_id} (last_id NULL when nothing was
-- pending past p_after_id). Admin / service_role only.
CREATE OR REPLACE FUNCTION public.seed_reviewed_spectra(
  p_after_id integer DEFAULT 0,
  p_limit integer DEFAULT 1000,
  p_object_ids integer[] DEFAULT NULL,
  p_dry_run boolean DEFAULT false
)
RETURNS json
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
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
$$;

REVOKE ALL ON FUNCTION public.seed_reviewed_spectra(integer, integer, integer[], boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.seed_reviewed_spectra(integer, integer, integer[], boolean) TO authenticated, service_role;


-- log_deploy_event: append one row to the deploy_events audit log. The only
-- sanctioned write path (deploy_events has no INSERT policy, so direct client
-- inserts are denied). Used by the deploy CLI for 'upload' events; the set_*
-- RPCs write their own rows inline.
CREATE OR REPLACE FUNCTION public.log_deploy_event(
  p_action text,
  p_actor uuid DEFAULT NULL,
  p_deployment_id integer DEFAULT NULL,
  p_observation text DEFAULT NULL,
  p_field text DEFAULT NULL,
  p_affected_count integer DEFAULT NULL,
  p_metadata jsonb DEFAULT NULL,
  p_host text DEFAULT NULL
)
RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER
AS $$
DECLARE
  v_is_admin boolean;
  v_id uuid;
BEGIN
  SELECT COALESCE(up.is_admin, false) INTO v_is_admin
  FROM user_profiles up WHERE up.user_id = auth.uid();
  IF NOT (COALESCE(v_is_admin, false) OR COALESCE(auth.role(), '') = 'service_role') THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  IF p_action NOT IN ('upload', 'publish', 'revoke', 'recover', 'supersede', 'delete', 'config_sync',
                      'archive', 'collect', 'freeze', 'publish_dr', 'withdraw_dr', 'page_dr', 'retire_dr') THEN
    RAISE EXCEPTION 'Invalid deploy_event action: %', p_action;
  END IF;

  INSERT INTO deploy_events(actor, action, deployment_id, observation, field, affected_count, metadata, host)
  VALUES (p_actor, p_action, p_deployment_id, p_observation, p_field, p_affected_count, p_metadata, p_host)
  RETURNING id INTO v_id;
  RETURN v_id;
END;
$$;

GRANT EXECUTE ON FUNCTION public.log_deploy_event(text, uuid, integer, text, text, integer, jsonb, text) TO authenticated, service_role;


-- set_spectra_deploy_status: the publish/revoke/recover primitive. Transitions a
-- set of spectra (by PK) to p_to, recomputes has_published_spectrum for their
-- targets/objects, and writes one audit row. p_action labels intent (publish vs
-- recover both land 'published'); defaulted from p_to when omitted.
CREATE OR REPLACE FUNCTION public.set_spectra_deploy_status(
  p_spectrum_db_ids integer[],
  p_to text,
  p_action text DEFAULT NULL,
  p_actor uuid DEFAULT NULL,
  p_deployment_id integer DEFAULT NULL,
  p_host text DEFAULT NULL
)
RETURNS json
LANGUAGE plpgsql SECURITY DEFINER
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.set_spectra_deploy_status(integer[], text, text, uuid, integer, text) TO authenticated, service_role;


-- set_deployment_status: deployment-scoped publish/revoke. Resolves the
-- deployment's observation, transitions its spectra (draft->published on
-- publish; published->revoked on revoke), stamps the deployment lifecycle, and
-- delegates the per-spectrum work (+ audit + recompute) to set_spectra_deploy_status.
CREATE OR REPLACE FUNCTION public.set_deployment_status(
  p_deployment_id integer,
  p_to text,
  p_actor uuid DEFAULT NULL,
  p_host text DEFAULT NULL
)
RETURNS json
LANGUAGE plpgsql SECURITY DEFINER
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.set_deployment_status(integer, text, uuid, text) TO authenticated, service_role;


-- =============================================================================
-- Multi-reducer safety (epic #210, B4)
-- =============================================================================
-- Optimistic concurrency over deploy scopes. A deploy reads the scope version
-- when it starts (get_deploy_scope_version) and compare-and-sets at finalize
-- (claim_deploy_scope). A version mismatch means another reducer deployed the
-- same scope concurrently — the clobber is detected and surfaced, not silent.
--
-- Deploy lease (data releases P1). The CAS detects an overlap only after the
-- fact; the lease makes a running deploy visible while it runs:
--   begin_deploy_scope      take the lease at the start of a deploy; BUMPS the
--                           version, so the lease version is the holder's token
--   heartbeat_deploy_scope  refresh heartbeat_at from the upload loop (holder only)
--   claim_deploy_scope      the finalize CAS; clears the lease when it succeeds
--   release_deploy_scope    clear the lease without a version bump (clean abort)
-- Liveness is "heartbeat younger than deploy_lease_ttl()" (30 minutes). A lease
-- older than that with no heartbeat is STALE — a crashed deploy — and
-- begin_deploy_scope takes it over without p_steal; a live lease is refused
-- (SQLSTATE CF409, message prefix deploy_scope_busy) unless p_steal.
-- Ownership token: every begin advances the version and hands it to the
-- caller; heartbeat / release / claim all carry it back. A deploy whose lease
-- was stolen or taken over as stale therefore holds an outdated version: its
-- heartbeats and release return false, and its finalize CAS conflicts instead
-- of clearing the new holder's lease (the displaced process cannot win).
-- All four are SECURITY DEFINER behind the admin-or-service-role guard; the
-- table itself is admin-readable only (RLS) and never written by a client.

-- catalog_model_version() is generated from model/model.json into catalog.sql.


-- pointings_from_jsonb: an observation's pointings (observations.pointings) as
-- rows of the pointings table. pointing_id is the position in the array, from
-- 1, and the footprint is flattened to 32 numbers, both as a data release
-- builds its pointings table (campfire/dr_draft.py), so the live table and a
-- release frozen from the same value agree. A missing key gives NULL; a value
-- that is not an array gives no rows. The select list is in table column order.
CREATE OR REPLACE FUNCTION public.pointings_from_jsonb(p_observation text, p_pointings jsonb)
RETURNS SETOF public.pointings
LANGUAGE sql IMMUTABLE
SET search_path = public, pg_temp
AS $$
  SELECT p_observation,
         e.ord,
         (e.p->>'msametid')::bigint,
         e.p->>'msametfl',
         CASE WHEN jsonb_typeof(e.p->'visit_ids') = 'array'
              THEN ARRAY(SELECT jsonb_array_elements_text(e.p->'visit_ids')) END,
         (e.p->>'jwst_program')::bigint,
         CASE WHEN jsonb_typeof(e.p->'jwst_obs_ids') = 'array'
              THEN ARRAY(SELECT jsonb_array_elements_text(e.p->'jwst_obs_ids')) END,
         (e.p->>'ra_center')::double precision,
         (e.p->>'dec_center')::double precision,
         (e.p->>'pa_aper')::double precision,
         CASE WHEN jsonb_typeof(e.p->'gratings') = 'array'
              THEN ARRAY(SELECT jsonb_array_elements_text(e.p->'gratings')) END,
         CASE WHEN jsonb_typeof(e.p->'filters') = 'array'
              THEN ARRAY(SELECT jsonb_array_elements_text(e.p->'filters')) END,
         (e.p->>'n_exposures')::bigint,
         (e.p->>'n_dithers')::bigint,
         (e.p->>'exptime_total')::double precision,
         e.p->>'date_obs_start',
         e.p->>'date_obs_end',
         (SELECT CASE WHEN count(*) = 32 THEN array_agg(v.x::double precision ORDER BY q.i, c.j, v.k) END
            FROM jsonb_array_elements(CASE WHEN jsonb_typeof(e.p->'footprint') = 'array' THEN e.p->'footprint' ELSE '[]'::jsonb END)
                   WITH ORDINALITY AS q(quad, i),
                 jsonb_array_elements(CASE WHEN jsonb_typeof(q.quad) = 'array' THEN q.quad ELSE '[]'::jsonb END)
                   WITH ORDINALITY AS c(corner, j),
                 jsonb_array_elements_text(CASE WHEN jsonb_typeof(c.corner) = 'array' THEN c.corner ELSE '[]'::jsonb END)
                   WITH ORDINALITY AS v(x, k))
  FROM jsonb_array_elements(CASE WHEN jsonb_typeof(p_pointings) = 'array' THEN p_pointings ELSE '[]'::jsonb END)
         WITH ORDINALITY AS e(p, ord)
$$;

REVOKE ALL ON FUNCTION public.pointings_from_jsonb(text, jsonb) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.pointings_from_jsonb(text, jsonb) TO service_role;


CREATE OR REPLACE FUNCTION public.deploy_lease_ttl()
RETURNS interval
LANGUAGE sql IMMUTABLE
SET search_path = public, pg_temp
AS $$ SELECT interval '30 minutes' $$;

COMMENT ON FUNCTION public.deploy_lease_ttl() IS 'Deploy lease liveness window: a deploy_scope_state lease whose heartbeat is older than this is stale and may be taken over without stealing. One definition shared by begin_deploy_scope and dr_readiness.';

REVOKE ALL ON FUNCTION public.deploy_lease_ttl() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.deploy_lease_ttl() TO authenticated, service_role;


-- get_deploy_scope_version: the scope's current version (0 if it has never been
-- deployed). SECURITY DEFINER so it reads uniformly under admin and service_role.
CREATE OR REPLACE FUNCTION public.get_deploy_scope_version(
  p_scope_type text,
  p_scope_key text
)
RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER
AS $$
DECLARE
  v_is_admin boolean;
  v_version integer;
BEGIN
  SELECT COALESCE(up.is_admin, false) INTO v_is_admin
  FROM user_profiles up WHERE up.user_id = auth.uid();
  IF NOT (COALESCE(v_is_admin, false) OR COALESCE(auth.role(), '') = 'service_role') THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  SELECT version INTO v_version FROM deploy_scope_state
  WHERE scope_type = p_scope_type AND scope_key = p_scope_key;
  RETURN COALESCE(v_version, 0);
END;
$$;

REVOKE ALL ON FUNCTION public.get_deploy_scope_version(text, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.get_deploy_scope_version(text, text) TO authenticated, service_role;


-- begin_deploy_scope: take the deploy lease on a scope at the start of a deploy.
-- Inserts the scope row if it does not exist yet (version 0). Refuses with
-- SQLSTATE CF409 / message 'deploy_scope_busy: ...' (DETAIL = json of the
-- holder: in_progress_by, in_progress_host, in_progress_since, heartbeat_at)
-- while another deploy holds a LIVE lease — heartbeat within deploy_lease_ttl()
-- — unless p_steal. A lease older than the ttl with no newer heartbeat is stale
-- (the deploy crashed or lost its network) and is taken over without p_steal;
-- the previous holder is still reported in the result so the operator sees it.
-- Advances the scope version and returns the new value: {version,
-- took_over_stale, stolen, previous}. version is the holder's token — the CAS
-- value the caller passes back to claim_deploy_scope at finalize and the
-- p_version of its heartbeats / release — so a later begin (steal or stale
-- takeover) invalidates the displaced deploy's token by bumping again.
-- previous is the displaced lease or null.
-- p_model_major is the catalog model the writer was built for
-- (catalog_model_version). A writer built for another major is refused with
-- SQLSTATE CF426 / message 'catalog_model_mismatch: ...' (DETAIL = json
-- {server_major, client_major}) before it takes the lease, so it cannot fail
-- half-way on a column it does not know. A writer that does not say (a client
-- from before the parameter) is accepted only while the major is 0.
CREATE OR REPLACE FUNCTION public.begin_deploy_scope(
  p_scope_type text,
  p_scope_key text,
  p_actor uuid DEFAULT NULL,
  p_host text DEFAULT NULL,
  p_steal boolean DEFAULT false,
  p_model_major integer DEFAULT NULL
)
RETURNS json
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_is_admin boolean;
  v_row deploy_scope_state%ROWTYPE;
  v_live boolean;
  v_previous json;
  v_version integer;
  v_model_major integer;
BEGIN
  SELECT COALESCE(up.is_admin, false) INTO v_is_admin
  FROM user_profiles up WHERE up.user_id = auth.uid();
  IF NOT (COALESCE(v_is_admin, false) OR COALESCE(auth.role(), '') = 'service_role') THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  IF p_scope_type NOT IN ('observation', 'field') THEN
    RAISE EXCEPTION 'Invalid scope_type: %', p_scope_type;
  END IF;

  SELECT m.major INTO v_model_major FROM catalog_model_version() m;
  IF COALESCE(p_model_major, 0) <> v_model_major THEN
    RAISE EXCEPTION 'catalog_model_mismatch: this database serves catalog model %, the client writes model %',
        v_model_major, COALESCE(p_model_major::text, '0 (not stated)')
      USING ERRCODE = 'CF426',
            DETAIL = json_build_object('server_major', v_model_major,
                                       'client_major', p_model_major)::text;
  END IF;

  -- Data-release interlock (P4a): a freeze snapshot must not see a deploy's
  -- partial catalog update and a deploy must not start into a freeze. The
  -- same advisory lock is held by dr_freeze_job for the whole freeze
  -- transaction (a few minutes on the Small instance). It is TRIED, not
  -- waited for: a blocking wait would outlast the API role's 8 s statement
  -- timeout and surface as a generic timeout instead of this refusal. Held
  -- means a freeze is running; a release left in `freezing` (enqueued, the
  -- pg_cron job not yet run) refuses the deploy too.
  IF NOT pg_try_advisory_xact_lock(hashtext('campfire.dr_freeze'))
     OR EXISTS (SELECT 1 FROM dr_releases r WHERE r.state = 'freezing'
                 AND r.freeze_started_at > now() - interval '1 hour') THEN
    RAISE EXCEPTION 'deploy_scope_busy: a data-release freeze is running (%); retry when `campfire dr status` shows it frozen',
      COALESCE((SELECT string_agg(r.tag, ', ') FROM dr_releases r WHERE r.state = 'freezing'
                 AND r.freeze_started_at > now() - interval '1 hour'), 'a freeze holds the lock')
      USING ERRCODE = 'CF409',
            HINT = 'A freeze takes a few minutes on production; --steal-lease does not apply.';
  END IF;

  INSERT INTO deploy_scope_state (scope_type, scope_key)
  VALUES (p_scope_type, p_scope_key)
  ON CONFLICT (scope_type, scope_key) DO NOTHING;

  -- Row lock: two deploys starting at the same instant serialize here, so the
  -- second one sees the first one's lease and is refused.
  SELECT * INTO v_row FROM deploy_scope_state
  WHERE scope_type = p_scope_type AND scope_key = p_scope_key
  FOR UPDATE;

  v_live := v_row.in_progress_since IS NOT NULL
            AND COALESCE(v_row.heartbeat_at, v_row.in_progress_since) > now() - deploy_lease_ttl();

  IF v_row.in_progress_since IS NOT NULL THEN
    v_previous := json_build_object(
      'in_progress_by', v_row.in_progress_by,
      'in_progress_host', v_row.in_progress_host,
      'in_progress_since', v_row.in_progress_since,
      'heartbeat_at', v_row.heartbeat_at,
      'live', v_live);
  END IF;

  IF v_live AND NOT p_steal THEN
    RAISE EXCEPTION 'deploy_scope_busy: % % is being deployed by % from % since % (last heartbeat %)',
      p_scope_type, p_scope_key,
      COALESCE(v_row.in_progress_by::text, 'service-role'),
      COALESCE(v_row.in_progress_host, 'unknown host'),
      to_char(v_row.in_progress_since AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS"Z"'),
      to_char(COALESCE(v_row.heartbeat_at, v_row.in_progress_since) AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS"Z"')
      USING ERRCODE = 'CF409',
            DETAIL = v_previous::text,
            HINT = 'Wait for that deploy to finish, or re-run with --steal-lease if you are certain it is dead.';
  END IF;

  -- The holder identity the heartbeat / release RPCs match against: the
  -- explicit actor, else the calling user (NULL under service_role). The
  -- version bump is the holder's token (see the block comment above).
  UPDATE deploy_scope_state
  SET version = version + 1,
      in_progress_since = now(),
      in_progress_by = COALESCE(p_actor, auth.uid()),
      in_progress_host = p_host,
      heartbeat_at = now(),
      updated_at = now()
  WHERE scope_type = p_scope_type AND scope_key = p_scope_key
  RETURNING version INTO v_version;

  RETURN json_build_object(
    'version', v_version,
    'took_over_stale', (v_row.in_progress_since IS NOT NULL AND NOT v_live),
    'stolen', (v_live AND p_steal),
    'previous', v_previous);
END;
$$;

REVOKE ALL ON FUNCTION public.begin_deploy_scope(text, text, uuid, text, boolean, integer) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.begin_deploy_scope(text, text, uuid, text, boolean, integer) TO authenticated, service_role;


-- heartbeat_deploy_scope: refresh heartbeat_at, only when the caller still holds
-- the lease. The holder is identified by (in_progress_by, in_progress_host):
-- p_actor defaults to auth.uid() (NULL matches NULL, which is what a
-- service-role deploy records), and p_host, when given, must match too so two
-- deploys by the same admin on different machines are told apart, and
-- p_version, when given, must equal the version begin_deploy_scope returned
-- (the ownership token: a displaced deploy of the same actor and host on the
-- same scope holds an older one). Returns true when the heartbeat was written;
-- false means the lease was lost (stolen, taken over as stale, released, or
-- cleared by a concurrent finalize) and the caller should warn — never raise:
-- the heartbeat is best-effort by contract.
CREATE OR REPLACE FUNCTION public.heartbeat_deploy_scope(
  p_scope_type text,
  p_scope_key text,
  p_actor uuid DEFAULT NULL,
  p_host text DEFAULT NULL,
  p_version integer DEFAULT NULL
)
RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_is_admin boolean;
  v_n integer;
BEGIN
  SELECT COALESCE(up.is_admin, false) INTO v_is_admin
  FROM user_profiles up WHERE up.user_id = auth.uid();
  IF NOT (COALESCE(v_is_admin, false) OR COALESCE(auth.role(), '') = 'service_role') THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  UPDATE deploy_scope_state
  SET heartbeat_at = now()
  WHERE scope_type = p_scope_type AND scope_key = p_scope_key
    AND in_progress_since IS NOT NULL
    AND in_progress_by IS NOT DISTINCT FROM COALESCE(p_actor, auth.uid())
    AND (p_host IS NULL OR in_progress_host IS NOT DISTINCT FROM p_host)
    AND (p_version IS NULL OR version = p_version);
  GET DIAGNOSTICS v_n = ROW_COUNT;
  RETURN v_n > 0;
END;
$$;

REVOKE ALL ON FUNCTION public.heartbeat_deploy_scope(text, text, uuid, text, integer) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.heartbeat_deploy_scope(text, text, uuid, text, integer) TO authenticated, service_role;


-- release_deploy_scope: clear the lease WITHOUT bumping the version, for a
-- deploy that aborts cleanly (operator said no at a prompt, nothing to do,
-- capability gate failed) after begin_deploy_scope. Same holder rule as the
-- heartbeat (actor, host, and the version token when given); returns true
-- when a lease was cleared.
CREATE OR REPLACE FUNCTION public.release_deploy_scope(
  p_scope_type text,
  p_scope_key text,
  p_actor uuid DEFAULT NULL,
  p_host text DEFAULT NULL,
  p_version integer DEFAULT NULL
)
RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_is_admin boolean;
  v_n integer;
BEGIN
  SELECT COALESCE(up.is_admin, false) INTO v_is_admin
  FROM user_profiles up WHERE up.user_id = auth.uid();
  IF NOT (COALESCE(v_is_admin, false) OR COALESCE(auth.role(), '') = 'service_role') THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  UPDATE deploy_scope_state
  SET in_progress_since = NULL,
      in_progress_by = NULL,
      in_progress_host = NULL,
      heartbeat_at = NULL,
      updated_at = now()
  WHERE scope_type = p_scope_type AND scope_key = p_scope_key
    AND in_progress_since IS NOT NULL
    AND in_progress_by IS NOT DISTINCT FROM COALESCE(p_actor, auth.uid())
    AND (p_host IS NULL OR in_progress_host IS NOT DISTINCT FROM p_host)
    AND (p_version IS NULL OR version = p_version);
  GET DIAGNOSTICS v_n = ROW_COUNT;
  RETURN v_n > 0;
END;
$$;

REVOKE ALL ON FUNCTION public.release_deploy_scope(text, text, uuid, text, integer) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.release_deploy_scope(text, text, uuid, text, integer) TO authenticated, service_role;


-- claim_deploy_scope: atomic compare-and-set. Bumps the scope version iff it
-- still equals p_expected_version (the value begin_deploy_scope returned, i.e.
-- the holder's token; a displaced deploy's older token conflicts here). Returns
-- {claimed, version, current, conflict}: claimed=false + conflict=true means a
-- concurrent deploy advanced the scope (the caller should surface the clobber).
-- A successful claim also clears the deploy lease (the deploy is finished);
-- a conflicting claim leaves the lease alone, so the other deploy's lease stays
-- visible to dr_readiness.
CREATE OR REPLACE FUNCTION public.claim_deploy_scope(
  p_scope_type text,
  p_scope_key text,
  p_expected_version integer,
  p_actor uuid DEFAULT NULL
)
RETURNS json
LANGUAGE plpgsql SECURITY DEFINER
AS $$
DECLARE
  v_is_admin boolean;
  v_new_version integer;
  v_current integer;
BEGIN
  SELECT COALESCE(up.is_admin, false) INTO v_is_admin
  FROM user_profiles up WHERE up.user_id = auth.uid();
  IF NOT (COALESCE(v_is_admin, false) OR COALESCE(auth.role(), '') = 'service_role') THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;

  IF p_scope_type NOT IN ('observation', 'field') THEN
    RAISE EXCEPTION 'Invalid scope_type: %', p_scope_type;
  END IF;

  -- CAS: insert at version 1 if the scope is new (expected 0); otherwise bump
  -- only when the stored version still matches what the caller read at start.
  -- A successful bump also clears the lease fields: the deploy is over.
  INSERT INTO deploy_scope_state AS d (scope_type, scope_key, version, last_actor, last_deploy_at, updated_at)
  VALUES (p_scope_type, p_scope_key, 1, p_actor, now(), now())
  ON CONFLICT (scope_type, scope_key) DO UPDATE
    SET version = d.version + 1, last_actor = p_actor, last_deploy_at = now(), updated_at = now(),
        in_progress_since = NULL, in_progress_by = NULL, in_progress_host = NULL, heartbeat_at = NULL
    WHERE d.version = p_expected_version
  RETURNING d.version INTO v_new_version;

  IF v_new_version IS NOT NULL THEN
    RETURN json_build_object('claimed', true, 'version', v_new_version, 'conflict', false);
  END IF;

  -- No row returned: an existing row's version != expected (concurrent deploy).
  SELECT version INTO v_current FROM deploy_scope_state
  WHERE scope_type = p_scope_type AND scope_key = p_scope_key;
  RETURN json_build_object('claimed', false, 'conflict', true,
                           'current', COALESCE(v_current, 0), 'expected', p_expected_version);
END;
$$;

REVOKE ALL ON FUNCTION public.claim_deploy_scope(text, text, integer, uuid) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.claim_deploy_scope(text, text, integer, uuid) TO authenticated, service_role;


-- =============================================================================
-- dr_readiness: "is the catalog ready to freeze?" (data releases P1)
-- =============================================================================
-- One jsonb report of the stage-1 numbers an admin checks before a data
-- release: the published
-- cfpipe_version mix, draft / revoked rows, live deploy leases, NIRCam fields
-- whose mosaics went back to draft, registry rows pointing at deleted spectra,
-- provisional etag: hashes, line-fit staleness, needs-review and implicit-pin
-- counts, and (once PR #586 lands) rows without a science hash. Printed by
-- `campfire dr status`; the admin deployments page can show it later.
--
-- Cost discipline (80k spectra / 845k registry rows on a Small instance): a
-- handful of aggregates, each on an index or a single narrow pass —
--   * ONE pass over published spectra (cfpipe_version × observation × program)
--     feeds both spectra_by_version and the published counters;
--   * draft/revoked spectra ride the partial idx_spectra_deploy_status;
--   * objects: one pass over active rows (42k) for published / needs_review /
--     implicit_pins;
--   * storage_objects is touched only through the partial sync index
--     (status = 'active' AND product_type IN finals) or (backend, status) —
--     never a heap walk: dangling rows are the active nirspec_spec slice
--     anti-joined on idx_spectra_spectrum_id_scope; etag: rows are counted over
--     the legacy r2 backend (the retired R2 LIST/HEAD backfill was the only
--     producer of etag: hashes) plus the finals slice as the DR-member safety
--     net; science_hash on the active nirspec_spec slice.
-- The function sets statement_timeout = '120s' like the sync RPCs: it runs
-- catalog-wide aggregates, and service_role otherwise inherits authenticator's
-- 8 s, which a Small or busy instance can exceed.
-- No per-row function calls except inside line_fits_status (16k rows,
-- the ledger's own definition of staleness — reuse, do not re-derive).
--
-- needs_review is the maintained objects.needs_review flag (the catalog RPCs
-- filter on the same column),
-- counted over active objects, the rows those RPCs list.
--
-- redrafted_nircam_fields: mosaics is UNIQUE on (field, tile, filter,
-- pixel_scale, extension, epoch), so a `--draft` re-deploy FLIPS the single
-- published row to draft (findings §1.2) — there is never a published/draft
-- pair for one key. "Re-drafted" is therefore detected per field: a field with
-- at least one draft mosaic row that also has published mosaic rows or a
-- published field deployment (i.e. the field has been live and part of it is
-- now dark). A field that has only ever been draft is not listed.
--
-- science_hash_missing: the columns arrive with P0b (PR #586); this function
-- is written to run before and after — it reads information_schema.columns
-- and returns null for a column that does not exist yet.
--
-- SECURITY DEFINER (admin-or-service-role guard): the views and tables it reads
-- are admin-readable anyway; definer rights keep the aggregates off the RLS
-- policy chains (the per-row access predicates would dominate the cost).
CREATE OR REPLACE FUNCTION public.dr_readiness()
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
SET statement_timeout = '120s'
AS $$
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
$$;

COMMENT ON FUNCTION public.dr_readiness() IS 'Data-release readiness report (P1): published cfpipe_version mix, drafts/revoked, live deploy leases, re-drafted NIRCam fields, dangling nirspec_spec registry rows, etag: hashes, line-fit staleness, needs-review / implicit-pin counts, science_hash coverage, and the data releases (P4a). Admin or service_role; printed by `campfire dr status`.';

REVOKE ALL ON FUNCTION public.dr_readiness() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_readiness() TO authenticated, service_role;


-- =============================================================================
-- Device Auth, API Keys, and Refresh Tokens
-- =============================================================================

CREATE OR REPLACE FUNCTION public.cleanup_expired_device_codes()
RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER
AS $$
DECLARE
  deleted_count INTEGER;
BEGIN
  DELETE FROM device_codes
  WHERE expires_at < NOW()
  RETURNING 1 INTO deleted_count;

  GET DIAGNOSTICS deleted_count = ROW_COUNT;
  RETURN deleted_count;
END;
$$;

GRANT ALL ON FUNCTION public.cleanup_expired_device_codes() TO anon;
GRANT ALL ON FUNCTION public.cleanup_expired_device_codes() TO authenticated;
GRANT ALL ON FUNCTION public.cleanup_expired_device_codes() TO service_role;

CREATE OR REPLACE FUNCTION public.cleanup_expired_refresh_tokens()
RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER
AS $$
DECLARE
  deleted_count INTEGER;
BEGIN
  -- Delete tokens that expired more than 30 days ago (keep recent for audit)
  DELETE FROM refresh_tokens
  WHERE expires_at < NOW() - INTERVAL '30 days';

  GET DIAGNOSTICS deleted_count = ROW_COUNT;
  RETURN deleted_count;
END;
$$;

GRANT ALL ON FUNCTION public.cleanup_expired_refresh_tokens() TO anon;
GRANT ALL ON FUNCTION public.cleanup_expired_refresh_tokens() TO authenticated;
GRANT ALL ON FUNCTION public.cleanup_expired_refresh_tokens() TO service_role;

CREATE OR REPLACE FUNCTION public.consume_device_code(p_device_code text)
RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER
AS $$
DECLARE
  v_user_id UUID;
BEGIN
  UPDATE device_codes
  SET status = 'consumed'
  WHERE
    device_code = p_device_code
    AND status = 'authorized'
    AND expires_at > NOW()
  RETURNING user_id INTO v_user_id;

  RETURN v_user_id;
END;
$$;

GRANT ALL ON FUNCTION public.consume_device_code(text) TO anon;
GRANT ALL ON FUNCTION public.consume_device_code(text) TO authenticated;
GRANT ALL ON FUNCTION public.consume_device_code(text) TO service_role;

-- Phase D: counts distinct objects a user has inspected. Replaces
-- count_distinct_inspected_targets — inspection state lives on objects now.
-- The query unions audit rows that targeted an object directly with rows
-- that pre-date Phase D (which targeted the parent target); the latter map
-- back to objects via targets.object_id so historical activity counts stay
-- intact across the migration boundary.
CREATE OR REPLACE FUNCTION public.count_distinct_inspected_objects(p_user_id uuid)
RETURNS integer
LANGUAGE sql STABLE SECURITY DEFINER
AS $$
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
$$;

COMMENT ON FUNCTION public.count_distinct_inspected_objects(uuid) IS
  'Returns the count of distinct objects a user has inspected (object-level audit rows ∪ pre-Phase-D target-level rows mapped via targets.object_id).';

GRANT ALL ON FUNCTION public.count_distinct_inspected_objects(uuid) TO anon;
GRANT ALL ON FUNCTION public.count_distinct_inspected_objects(uuid) TO authenticated;
GRANT ALL ON FUNCTION public.count_distinct_inspected_objects(uuid) TO service_role;

CREATE OR REPLACE FUNCTION public.deny_device_code(p_user_code text)
RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER
AS $$
DECLARE
  updated_rows INTEGER;
BEGIN
  UPDATE device_codes
  SET status = 'denied'
  WHERE
    user_code = p_user_code
    AND status = 'pending';

  GET DIAGNOSTICS updated_rows = ROW_COUNT;
  RETURN updated_rows > 0;
END;
$$;

GRANT ALL ON FUNCTION public.deny_device_code(text) TO anon;
GRANT ALL ON FUNCTION public.deny_device_code(text) TO authenticated;
GRANT ALL ON FUNCTION public.deny_device_code(text) TO service_role;

CREATE OR REPLACE FUNCTION public.refresh_filter_options()
RETURNS void
LANGUAGE plpgsql SECURITY DEFINER
AS $$
BEGIN
  REFRESH MATERIALIZED VIEW CONCURRENTLY mv_filter_options;
END;
$$;

-- Same exposure as refresh_programs_overview: revoke the anon/PUBLIC grant.
REVOKE ALL ON FUNCTION public.refresh_filter_options() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.refresh_filter_options TO authenticated, service_role;

GRANT ALL ON FUNCTION public.refresh_filter_options() TO authenticated;
GRANT ALL ON FUNCTION public.refresh_filter_options() TO service_role;

CREATE OR REPLACE FUNCTION public.revoke_all_user_refresh_tokens(p_user_id uuid)
RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER
AS $$
DECLARE
  updated_rows INTEGER;
BEGIN
  UPDATE refresh_tokens
  SET
    is_revoked = TRUE,
    revoked_at = NOW()
  WHERE
    user_id = p_user_id
    AND is_revoked = FALSE;

  GET DIAGNOSTICS updated_rows = ROW_COUNT;
  RETURN updated_rows;
END;
$$;

GRANT ALL ON FUNCTION public.revoke_all_user_refresh_tokens(uuid) TO anon;
GRANT ALL ON FUNCTION public.revoke_all_user_refresh_tokens(uuid) TO authenticated;
GRANT ALL ON FUNCTION public.revoke_all_user_refresh_tokens(uuid) TO service_role;

CREATE OR REPLACE FUNCTION public.revoke_refresh_token(p_token_id uuid, p_user_id uuid)
RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER
AS $$
DECLARE
  updated_rows INTEGER;
BEGIN
  UPDATE refresh_tokens
  SET
    is_revoked = TRUE,
    revoked_at = NOW()
  WHERE
    id = p_token_id
    AND user_id = p_user_id
    AND is_revoked = FALSE;

  GET DIAGNOSTICS updated_rows = ROW_COUNT;
  RETURN updated_rows > 0;
END;
$$;

GRANT ALL ON FUNCTION public.revoke_refresh_token(uuid, uuid) TO anon;
GRANT ALL ON FUNCTION public.revoke_refresh_token(uuid, uuid) TO authenticated;
GRANT ALL ON FUNCTION public.revoke_refresh_token(uuid, uuid) TO service_role;

CREATE OR REPLACE FUNCTION public.rotate_refresh_token(
  p_old_token_hash text,
  p_new_token_hash text,
  p_expires_at timestamptz,
  p_client_ip text DEFAULT NULL,
  p_user_agent text DEFAULT NULL
)
RETURNS TABLE(success boolean, user_id uuid, new_token_id uuid)
LANGUAGE plpgsql SECURITY DEFINER
AS $$
DECLARE
  v_user_id UUID;
  v_old_token_id UUID;
  v_new_token_id UUID;
  v_device_name TEXT;
BEGIN
  -- First, validate and get the old token info
  SELECT rt.user_id, rt.id, rt.device_name
  INTO v_user_id, v_old_token_id, v_device_name
  FROM refresh_tokens rt
  WHERE rt.token_hash = p_old_token_hash
    AND rt.is_revoked = FALSE
    AND rt.expires_at > NOW();

  IF v_user_id IS NULL THEN
    -- Token not found or invalid
    RETURN QUERY SELECT FALSE, NULL::UUID, NULL::UUID;
    RETURN;
  END IF;

  -- Create new token
  INSERT INTO refresh_tokens (
    token_hash,
    user_id,
    device_name,
    expires_at,
    client_ip,
    user_agent
  ) VALUES (
    p_new_token_hash,
    v_user_id,
    v_device_name,
    p_expires_at,
    p_client_ip,
    p_user_agent
  )
  RETURNING id INTO v_new_token_id;

  -- Revoke old token and link to new one
  UPDATE refresh_tokens
  SET
    is_revoked = TRUE,
    revoked_at = NOW(),
    replaced_by = v_new_token_id
  WHERE id = v_old_token_id;

  RETURN QUERY SELECT TRUE, v_user_id, v_new_token_id;
END;
$$;

GRANT ALL ON FUNCTION public.rotate_refresh_token(text, text, timestamptz, text, text) TO anon;
GRANT ALL ON FUNCTION public.rotate_refresh_token(text, text, timestamptz, text, text) TO authenticated;
GRANT ALL ON FUNCTION public.rotate_refresh_token(text, text, timestamptz, text, text) TO service_role;

CREATE OR REPLACE FUNCTION public.update_api_key_last_used(key_hash_input text)
RETURNS void
LANGUAGE plpgsql SECURITY DEFINER
AS $$
BEGIN
  UPDATE api_keys
  SET last_used_at = NOW()
  WHERE key_hash = key_hash_input;
END;
$$;

GRANT ALL ON FUNCTION public.update_api_key_last_used(text) TO anon;
GRANT ALL ON FUNCTION public.update_api_key_last_used(text) TO authenticated;
GRANT ALL ON FUNCTION public.update_api_key_last_used(text) TO service_role;

CREATE OR REPLACE FUNCTION public.validate_api_key(key_hash_input text)
RETURNS TABLE(user_id uuid, is_valid boolean)
LANGUAGE plpgsql SECURITY DEFINER
AS $$
BEGIN
  RETURN QUERY
  SELECT
    ak.user_id,
    (ak.is_active AND (ak.expires_at IS NULL OR ak.expires_at > NOW()))::BOOLEAN AS is_valid
  FROM api_keys ak
  WHERE ak.key_hash = key_hash_input;
END;
$$;

GRANT ALL ON FUNCTION public.validate_api_key(text) TO anon;
GRANT ALL ON FUNCTION public.validate_api_key(text) TO authenticated;
GRANT ALL ON FUNCTION public.validate_api_key(text) TO service_role;

CREATE OR REPLACE FUNCTION public.validate_refresh_token(p_token_hash text)
RETURNS TABLE(is_valid boolean, user_id uuid, token_id uuid)
LANGUAGE plpgsql SECURITY DEFINER
AS $$
BEGIN
  -- Also update last_used_at when validating
  UPDATE refresh_tokens
  SET last_used_at = NOW()
  WHERE token_hash = p_token_hash
    AND is_revoked = FALSE
    AND expires_at > NOW();

  RETURN QUERY
  SELECT
    (rt.is_revoked = FALSE AND rt.expires_at > NOW())::BOOLEAN AS is_valid,
    rt.user_id,
    rt.id AS token_id
  FROM refresh_tokens rt
  WHERE rt.token_hash = p_token_hash;
END;
$$;

GRANT ALL ON FUNCTION public.validate_refresh_token(text) TO anon;
GRANT ALL ON FUNCTION public.validate_refresh_token(text) TO authenticated;
GRANT ALL ON FUNCTION public.validate_refresh_token(text) TO service_role;


-- =============================================================================
-- Bulk set target object FK references
-- =============================================================================
-- Used by cfdeploy objects rebuild to set targets.object_id in bulk,
-- avoiding per-object HTTP round-trips through PostgREST.

-- A typed jsonb_to_recordset (not jsonb_array_elements + per-row ->>/cast)
-- gives the planner real column types and a sane row estimate, so it
-- hash-joins against targets_pkey instead of a misestimated nested loop.
-- statement_timeout matches the other heavy reconcile RPCs: without it the
-- function ran at the short role default, and large fields tripped 57014
-- (canceling statement due to statement timeout) mid-apply — see #184.
CREATE OR REPLACE FUNCTION public.bulk_set_target_object_fks(
  p_pairs JSONB,
  p_updated_at TIMESTAMPTZ DEFAULT now()
)
RETURNS void
LANGUAGE plpgsql
SET statement_timeout = '300s'
AS $$
BEGIN
  UPDATE targets t SET
    object_id = pair.object_id,
    updated_at = p_updated_at
  FROM jsonb_to_recordset(p_pairs) AS pair(target_id integer, object_id integer)
  WHERE t.target_id = pair.target_id;
END;
$$;

GRANT EXECUTE ON FUNCTION public.bulk_set_target_object_fks(JSONB, TIMESTAMPTZ) TO service_role;


-- =============================================================================
-- Atomic object-reconciliation apply (deploy path)
-- =============================================================================
-- Applies the deploy-path reconciliation proposal set — inserts, revivals,
-- updates, orphan soft-deletes, and ALL target->object FK assignments — in a
-- SINGLE transaction. Replaces the previous Python apply_proposals(), which
-- issued each step as an independent, auto-committed PostgREST call: a failure
-- (e.g. a statement timeout) anywhere between the object inserts (step 1) and
-- the dead-last FK assignment (step 7) committed the new objects but never
-- linked their targets, stranding "ghost" objects (active, valid object_name,
-- ZERO member targets) that then collided with objects_object_id_key on every
-- re-run. See GitHub #184.
--
-- One plpgsql function == one transaction, so any failure rolls the entire
-- apply back: no partial state is ever possible. Inserts are additionally made
-- idempotent (ON CONFLICT (object_name) DO UPDATE) so a re-run after any pre-
-- existing ghost mess self-heals by re-adopting the stranded row instead of
-- dying on the unique constraint.
--
-- Splits and merges are NOT handled here. They only occur on the interactive
-- operator path (the deploy path aborts before apply when they are detected),
-- and they carry photometry + list-membership migration that stays in Python.
--
-- Payload (all JSON-safe; member_target_db_ids travels INSIDE each element so
-- FK assignment shares this transaction with the inserts):
--   p_inserts:  [{object_name, ra, dec, n_targets, n_spectra, programs[],
--                 gratings[], observations[], max_snr, max_exposure_time,
--                 member_target_db_ids[]}]
--   p_revivals: as p_inserts plus {object_id} (the inactive row to revive)
--   p_updates:  as p_revivals plus {reactivate (bool)}. (A staleness_reason
--                 key from older clients is ignored: the needs-review badge is
--                 trigger-maintained since P3.)
--   p_orphan_ids: integer[] of object db ids to soft-delete.
--
-- Returns jsonb: {insert_id_map: {object_name: db_id}, revived_ids: [db_id],
--   updated_ids: [db_id], inserted_count, revived_count, updated_count,
--   reactivated_count, orphaned_count, target_fks_set}.
-- =============================================================================
-- recompute_object_search_text
--   Refresh the denormalized objects.search_text blob (object_name + member
--   target_names + program_slugs + observations) from currently-linked targets.
--   Call with a list of object ids (the rows an apply touched) or NULL for all
--   (one-time backfill). SECURITY DEFINER so deploy/service-role and migration
--   callers write this aggregate column past enforce_object_user_update_scope
--   (which lets auth.uid() IS NULL / admins through). The IS DISTINCT FROM guard
--   avoids no-op writes (search_text has no updated_at trigger, but stay clean).
-- =============================================================================
CREATE OR REPLACE FUNCTION public.recompute_object_search_text(p_object_ids integer[] DEFAULT NULL)
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.recompute_object_search_text(integer[]) TO service_role;


CREATE OR REPLACE FUNCTION public.apply_object_reconciliation(
  p_field       TEXT,
  p_inserts     JSONB DEFAULT '[]'::jsonb,
  p_revivals    JSONB DEFAULT '[]'::jsonb,
  p_updates     JSONB DEFAULT '[]'::jsonb,
  p_orphan_ids  INTEGER[] DEFAULT '{}',
  p_updated_at  TIMESTAMPTZ DEFAULT now()
)
RETURNS JSONB
LANGUAGE plpgsql
SET statement_timeout = '300s'
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.apply_object_reconciliation(TEXT, JSONB, JSONB, JSONB, INTEGER[], TIMESTAMPTZ) TO service_role;


-- =============================================================================
-- migrate_renamed_observation: carry user-made state to a renamed re-reduction
-- =============================================================================
-- An observation is renamed (cosmos_ddt -> dd6585) by re-reducing and deploying
-- it under the new name while the old one is still live, so object
-- reconciliation clusters old and new targets of each source into the same
-- object (objects keep their ids and inspection state). This function is the
-- step between that deploy and `campfire deploy remove --obs <old>`: it moves
-- what users made that hangs off the OLD rows onto their NEW counterparts.
--
-- Targets pair by source id: target_name is '<observation>_<source_id>'.
-- Spectra pair within a target pair by (grating, filter).
--
--   comments          target comments -> paired new target; an unpaired old
--                     target's comments -> its object (else removal would
--                     cascade-delete them)
--   flag_audit_log    target / spectrum rows -> paired new target / spectrum
--   spectra.dq_flags  copied onto the paired new spectrum when it has none;
--                     both set and different is reported, never overwritten
--   reviewed_spectrum_ids  old paired spectrum ids replaced by the new ones, so
--                     the needs-review badge clears once the old observation
--                     is removed instead of flagging every reviewed object
--   user_program_access  grants on the old program copied to the new one
--   share_links       observation-scoped links repointed
--
-- Not moved: reducer decisions (nirspec_source_review, which travel with
-- `campfire config push --flags`) and line fits (regenerated by the deploy).
--
-- Blockers (apply refuses unless p_force): an object whose members are all
-- old-observation targets and that carries inspection, comments (its own or
-- its targets') or list membership (removing the old observation would orphan
-- it), an old target
-- whose name lacks the '<old>_' prefix, or an observation mismatch (missing,
-- different field, no targets). With p_apply = false nothing is written and the
-- report is the plan. Idempotent: a second apply finds nothing left to move.
DROP FUNCTION IF EXISTS public.migrate_renamed_observation(text, text, boolean, boolean);
CREATE OR REPLACE FUNCTION public.migrate_renamed_observation(
  p_old   text,
  p_new   text,
  p_apply boolean DEFAULT false,
  p_force boolean DEFAULT false
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
SET statement_timeout = '300s'
AS $$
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
$$;

REVOKE ALL ON FUNCTION public.migrate_renamed_observation(text, text, boolean, boolean) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.migrate_renamed_observation(text, text, boolean, boolean) TO authenticated, service_role;

-- =============================================================================
-- remove_observation_storage_rows (deploy remove: drop registry rows of
-- live objects whose bytes it just deleted)
-- =============================================================================
-- storage_objects has no write policy for authenticated, so a login-mode
-- `campfire deploy remove` (an admin) drops the rows through this function.
-- It deletes only live rows of the named observation whose key it is given:
-- the caller passes exactly the keys of a DeleteObjects batch the bucket
-- accepted, so a row never outlives its check and never goes before its
-- bytes. Archive rows (root = 'archive') are out of reach. Returns the count.

CREATE OR REPLACE FUNCTION public.remove_observation_storage_rows(
  p_observation text, p_keys text[]
) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_n integer;
BEGIN
  IF auth.uid() IS NOT NULL AND NOT is_admin() THEN
    RAISE EXCEPTION 'remove_observation_storage_rows: admin only' USING ERRCODE = '42501';
  END IF;
  DELETE FROM storage_objects
  WHERE observation = p_observation AND root = 'live' AND storage_key = ANY(p_keys);
  GET DIAGNOSTICS v_n = ROW_COUNT;
  RETURN v_n;
END;
$$;

REVOKE ALL ON FUNCTION public.remove_observation_storage_rows(text, text[]) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.remove_observation_storage_rows(text, text[]) TO authenticated, service_role;


-- =============================================================================
-- Recompute target aggregate columns from spectra
-- =============================================================================
-- Bulk-recomputes max_snr and max_exposure_time on targets from the spectra
-- table. Called by the deploy CLI after batch spectra upserts, replacing the
-- old per-row triggers which caused statement timeouts on large batches.

DROP FUNCTION IF EXISTS public.recompute_target_aggregates(TEXT[]);
CREATE OR REPLACE FUNCTION public.recompute_target_aggregates(
  p_target_names TEXT[]
)
RETURNS INTEGER
LANGUAGE plpgsql
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.recompute_target_aggregates(TEXT[]) TO authenticated;
GRANT EXECUTE ON FUNCTION public.recompute_target_aggregates(TEXT[]) TO service_role;

-- =============================================================================
-- Compute objects.redshift_auto from best member spectrum (grating-priority)
-- =============================================================================
-- For each object in the field, set redshift_auto to the redshift_auto of
-- its best member spectrum under a grating-priority hierarchy:
--   1. PRISM (3x wavelength coverage, highest z-confirmation efficiency)
--   2. Medium-resolution gratings (G140M, G235M, G395M)
--   3. High-resolution gratings (G140H, G235H, G395H)
-- Ties within a tier are broken by longest exposure_time, then lowest id.
-- SNR is intentionally not used: contamination can inflate SNR and PRISM's
-- wavelength coverage makes it the most reliable discriminator even at
-- modest SNR. Objects whose members all have NULL redshift_auto are nulled
-- out. Called by reconcile_field_objects() after membership/aggregate
-- updates.
--
-- Replaces the old two-hop path (pipeline → target.redshift_auto → object
-- via update_object_best_redshift trigger) with a direct one-hop path
-- (spectra.redshift_auto → objects.redshift_auto at reconciliation time).

-- The CTE + IS DISTINCT FROM guard ensures we only rewrite rows whose
-- redshift_auto actually changed, and updated_at is bumped in the same
-- statement so get_objects_for_sync (which uses updated_at as its delta
-- cursor) picks the change up on the next client sync. Without the bump,
-- clients would silently miss redshift_auto changes from pipeline reruns.
-- ROW_COUNT is then the true number of objects whose value changed.
--
-- Sign-off pinning is now handled at write time by the
-- pin_redshift_on_signoff trigger: any object reaching quality >= 2 with
-- redshift_inspected = NULL has its current redshift_auto promoted into
-- redshift_inspected and inspected_used_auto = true. The displayed redshift
-- (the generated `redshift` column) is therefore stable across reprocessing
-- for every signed-off object — this function never has to worry about
-- moving a value out from under an inspector.
--
-- No staleness signal: the auto fit
-- moving never badges. The pinned displayed redshift is unchanged; the
-- needs-review badge is driven by membership only (objects.needs_review),
-- and the pinned-to-auto class is a `dr status` count, not a to-do.
--
-- The badge only fires on solution-level changes: a shift within the same
-- (1+z)-scaled z_delta tolerance used for grating refinement is by
-- definition the same redshift solution at different precision (e.g. the
-- PRISM anchor being swapped for a consistent grating fit) and does not
-- warrant re-review. Appearing/disappearing values always badge.
-- Selection rule: the best member spectrum by explicit grating priority
-- (PRISM > G395M > G395H > G235M > G235H > G140M > G140H, tiebreak on
-- exposure_time, then id) anchors the value. When that anchor is PRISM and
-- a grating spectrum's auto-fit agrees with it within |dz|/(1+z) < z_delta,
-- the best such grating redshift is adopted instead for its higher precision.
CREATE OR REPLACE FUNCTION public.compute_object_redshift_auto(p_field TEXT)
RETURNS INTEGER
LANGUAGE plpgsql
-- Per-object correlated subquery over targets⋈spectra across the whole field
-- (~7k objects on egs). Runs right after the reconcile apply; without an
-- explicit guard it ran at the short role default and was a latent second
-- timeout. Matches the other heavy reconcile RPCs. See #184.
SET statement_timeout = '300s'
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.compute_object_redshift_auto(TEXT) TO service_role;


-- Re-link object_list_members.object_id after object rebuild for a field.
-- Uses spatial tolerance (0.3 arcsec) to match members to the nearest
-- rebuilt object. Returns JSONB with counts:
--   { "relinked": N, "orphaned": N, "orphaned_details": [...] }
--
-- Operates on members whose previous object was in this field (now NULL
-- after ON DELETE SET NULL) or whose coordinates fall within the field's
-- bounding box.
--
-- These re-links restore memberships that already existed; no user tagged
-- anything. campfire.system_relink tells the member re-link trigger
-- (log_list_member_relink) so: without it every re-linked member would be
-- logged as an 'add' by whoever ran the deploy (login mode calls this in the
-- admin's own session). A function-level SET would be tidier, but the owner
-- role may not SET an undeclared parameter that way.
DROP FUNCTION IF EXISTS public.relink_list_members_for_field(TEXT);

CREATE OR REPLACE FUNCTION public.relink_list_members_for_field(p_field TEXT)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.relink_list_members_for_field(TEXT) TO service_role;


-- =============================================================================
-- relink_photometry_for_field
-- (re-link catalog_matches.object_id after objects rebuild)
-- =============================================================================

DROP FUNCTION IF EXISTS public.relink_photometry_for_field(TEXT);

CREATE OR REPLACE FUNCTION public.relink_photometry_for_field(p_field TEXT)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.relink_photometry_for_field(TEXT) TO service_role;


-- =============================================================================
-- sync_photometry_to_objects
-- (copy photo_z + has_photometry from catalog_matches to objects)
-- =============================================================================

DROP FUNCTION IF EXISTS public.sync_photometry_to_objects(TEXT);

CREATE OR REPLACE FUNCTION public.sync_photometry_to_objects(p_field TEXT)
RETURNS INTEGER
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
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
$$;

GRANT EXECUTE ON FUNCTION public.sync_photometry_to_objects(TEXT) TO service_role;


-- =============================================================================
-- Data releases: freeze core
-- =============================================================================
-- Four pieces:
--   dr_visible_tags()        the RLS helper: tags the caller may read
--                            (published, or every state for admins);
--   dr_enqueue_freeze()      the admin entry point `campfire dr freeze` calls
--                            through PostgREST: validates tag + components,
--                            refuses while a deploy lease is live or the tag is
--                            published, writes the row in state `freezing` and
--                            hands the work to a one-shot pg_cron job
--                            (decision D-P4-1: no HTTP timeout in the path) --
--                            or runs it inline where pg_cron is absent or when
--                            asked (local stacks, tests, the seed);
--   dr_freeze_job()          the freeze itself: ONE statement of data-modifying
--                            CTEs, so every frozen table is written from the
--                            same snapshot (the sub-statements of a WITH share
--                            it), then the row is marked frozen with counts,
--                            the snapshot xmin and the duration; any error
--                            lands in state `failed` + error text, never in
--                            a half-written DR (the statement is atomic and
--                            the partial rows of a retried freeze are deleted
--                            first);
--   dr_purge_release()       deletes an UNPUBLISHED release and its rows (the
--                            shadow-run clean-up; the published → withdrawn
--                            path is P4d).
-- The frozen tables take no FK to live rows; `published` is the only state
-- the freeze reads (drafts are excluded by construction).

CREATE OR REPLACE FUNCTION public.dr_visible_tags()
RETURNS text[]
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public
AS $$
  SELECT COALESCE(array_agg(r.tag), '{}'::text[])
  FROM dr_releases r
  WHERE r.state IN ('published', 'retired') OR (SELECT public.is_admin());
$$;

COMMENT ON FUNCTION public.dr_visible_tags() IS 'Data-release tags the caller may read: published and retired ones for everyone (link accounts are excluded by the policies themselves), every state for admins. Uncorrelated in the dr_* policies so it is evaluated once per query.';

REVOKE ALL ON FUNCTION public.dr_visible_tags() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_visible_tags() TO authenticated, service_role;


-- The programs the caller may read under each release tag it may see: one row
-- per (tag, program), readable_program_slugs over the programs public at that
-- release's freeze (dr_public_programs). A file listed under a release tag
-- follows the visibility of its freeze, like the release's snapshot: a program
-- proprietary then stays its members' there (membership and admins read at the
-- request), even once the live program is public; one public then stays
-- public there. Uncorrelated, so a policy reads it once per query
-- (select_dr_manifest). SECURITY DEFINER to read the frozen spectra
-- (admin-only) through dr_public_programs.
CREATE OR REPLACE FUNCTION public.dr_readable_release_programs()
RETURNS TABLE(tag text, program_slug text)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
  SELECT t.tag, s.slug
  FROM unnest(public.dr_visible_tags()) AS t(tag)
  CROSS JOIN LATERAL unnest(public.readable_program_slugs(public.dr_public_programs(t.tag))) AS s(slug);
$$;

REVOKE ALL ON FUNCTION public.dr_readable_release_programs() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_readable_release_programs() TO authenticated, service_role;


-- Admin-or-service guard shared by the dr_* entry points. The freeze job
-- itself also accepts the cron runner (session_user postgres), see below.
CREATE OR REPLACE FUNCTION public.dr_require_admin()
RETURNS void
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_is_admin boolean;
BEGIN
  SELECT COALESCE(up.is_admin, false) INTO v_is_admin
  FROM user_profiles up WHERE up.user_id = auth.uid();
  IF NOT (COALESCE(v_is_admin, false) OR COALESCE(auth.role(), '') = 'service_role') THEN
    RAISE EXCEPTION 'Access denied: Admin privileges required';
  END IF;
END;
$$;

REVOKE ALL ON FUNCTION public.dr_require_admin() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_require_admin() TO authenticated, service_role;


-- Drop the one-shot cron job of a tag if pg_cron is present and the job
-- exists. Dynamic SQL throughout: the cron schema does not exist on every
-- environment the schema loads into (native local stack, preview branches).
CREATE OR REPLACE FUNCTION public.dr_cron_unschedule(p_tag text)
RETURNS void
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_job text := 'dr-freeze-' || p_tag;
  v_exists boolean;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_cron') THEN
    RETURN;
  END IF;
  EXECUTE 'SELECT EXISTS (SELECT 1 FROM cron.job WHERE jobname = $1)' INTO v_exists USING v_job;
  IF v_exists THEN
    EXECUTE 'SELECT cron.unschedule($1)' USING v_job;
  END IF;
END;
$$;

REVOKE ALL ON FUNCTION public.dr_cron_unschedule(text) FROM PUBLIC, anon, authenticated;


-- The field-level product types an imaging component freezes besides its
-- mosaics: what the field page shows (exposure maps and their renders, the
-- layout plot, mosaic thumbnails and quick-looks). Each type is prefixed with
-- its instrument token, which is how the freeze assigns a registry row to its
-- `<instrument>/<field>` component. The HST instruments have the thumbnail
-- pair only (no exposure map or layout plot is built for them).
CREATE OR REPLACE FUNCTION public.dr_field_product_types()
RETURNS text[]
LANGUAGE sql IMMUTABLE
SET search_path = public
AS $$
  SELECT ARRAY[
    'nircam_expmap', 'nircam_expmap_plot', 'nircam_layout',
    'nircam_mosaic_thumbnail', 'nircam_mosaic_quicklook',
    'nircam_mosaic_manifest', 'nircam_align_catalog',
    'miri_expmap', 'miri_expmap_plot', 'miri_layout',
    'miri_mosaic_thumbnail', 'miri_mosaic_quicklook',
    'miri_mosaic_manifest', 'miri_align_catalog',
    'acswfc_expmap', 'acswfc_expmap_plot', 'acswfc_layout',
    'acswfc_mosaic_thumbnail', 'acswfc_mosaic_quicklook',
    'wfc3ir_expmap', 'wfc3ir_expmap_plot', 'wfc3ir_layout',
    'wfc3ir_mosaic_thumbnail', 'wfc3ir_mosaic_quicklook'
  ]::text[];
$$;

REVOKE ALL ON FUNCTION public.dr_field_product_types() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_field_product_types() TO authenticated, service_role;


-- Validate a components array and return its parts. Raises on anything it
-- does not recognise, on an imaging component without published mosaics and
-- on a photometry (field, catalog) with no rows.
--
-- An imaging component is `<instrument>/<field>` for one imaging instrument
-- (nircam, miri, acswfc, wfc3ir): that instrument's published mosaics of the field
-- and nothing of another instrument's. `imaging/<field>` stands for the field:
-- it is expanded here to the component of every instrument with published
-- mosaics of it, which is what a caller cutting a release sends. `imaging`
-- holds the expanded component strings (what the freeze matches mosaics and
-- field products against); `fields` holds the distinct field names behind
-- them (what dr_fields copies).
--
-- A release has one scope: the NIRSpec catalog (with its photometry
-- components) or one imaging field. Mixing them, or naming several fields, is
-- refused. That a field release holds every instrument of its field is
-- dr_enqueue_freeze's rule, not this function's: a stored release is parsed
-- again long after its freeze, when the field may have gained an instrument.
CREATE OR REPLACE FUNCTION public.dr_parse_components(p_components jsonb,
                                                       OUT nirspec boolean,
                                                       OUT fields text[],
                                                       OUT photometry text[],
                                                       OUT imaging text[])
LANGUAGE plpgsql STABLE
SET search_path = public
AS $$
DECLARE
  c text;
  v_field text;
  v_catalog text;
  v_instrument text;
BEGIN
  nirspec := false; fields := '{}'; photometry := '{}'; imaging := '{}';
  IF p_components IS NULL OR jsonb_typeof(p_components) <> 'array' OR jsonb_array_length(p_components) = 0 THEN
    RAISE EXCEPTION 'components must be a non-empty JSON array of "nirspec", "imaging/<field>", "<nircam|miri|acswfc|wfc3ir>/<field>", "photometry/<field>/<catalog_name>"';
  END IF;
  FOR c IN SELECT jsonb_array_elements_text(p_components) LOOP
    IF c = 'nirspec' THEN
      nirspec := true;
    ELSIF c LIKE 'imaging/%' AND length(c) > 8 THEN
      v_field := substr(c, 9);
      IF NOT EXISTS (SELECT 1 FROM mosaics ni
                     WHERE ni.field = v_field AND ni.deploy_status = 'published') THEN
        RAISE EXCEPTION 'component %: no published mosaics for field %', c, v_field;
      END IF;
      fields := array_append(fields, v_field);
      imaging := imaging || ARRAY(SELECT DISTINCT ni.instrument || '/' || v_field FROM mosaics ni
                                  WHERE ni.field = v_field AND ni.deploy_status = 'published');
    ELSIF split_part(c, '/', 1) IN ('nircam', 'miri', 'acswfc', 'wfc3ir') AND position('/' IN c) > 0 THEN
      v_instrument := split_part(c, '/', 1);
      v_field := substr(c, length(v_instrument) + 2);
      IF NOT EXISTS (SELECT 1 FROM mosaics ni
                     WHERE ni.instrument = v_instrument AND ni.field = v_field
                       AND ni.deploy_status = 'published') THEN
        RAISE EXCEPTION 'component %: no published % mosaics for field %', c, v_instrument, v_field;
      END IF;
      fields := array_append(fields, v_field);
      imaging := array_append(imaging, c);
    ELSIF c LIKE 'photometry/%/%' THEN
      v_field := split_part(substr(c, 12), '/', 1);
      v_catalog := substr(substr(c, 12), length(v_field) + 2);
      IF NOT EXISTS (SELECT 1 FROM catalog_matches op WHERE op.field = v_field AND op.catalog_name = v_catalog) THEN
        RAISE EXCEPTION 'component %: no photometry rows for field % catalog %', c, v_field, v_catalog;
      END IF;
      photometry := array_append(photometry, v_field || '/' || v_catalog);
    ELSE
      RAISE EXCEPTION 'unknown component %', c;
    END IF;
  END LOOP;
  SELECT array_agg(DISTINCT f ORDER BY f) INTO fields FROM unnest(fields) f;
  SELECT array_agg(DISTINCT f ORDER BY f) INTO photometry FROM unnest(photometry) f;
  SELECT array_agg(DISTINCT f ORDER BY f) INTO imaging FROM unnest(imaging) f;
  fields := COALESCE(fields, '{}'); photometry := COALESCE(photometry, '{}');
  imaging := COALESCE(imaging, '{}');
  -- Photometry rows hang off the frozen objects (their access scope is the
  -- object's programs), so a photometry component needs the catalog.
  IF cardinality(photometry) > 0 AND NOT nirspec THEN
    RAISE EXCEPTION 'photometry components need the nirspec component (the rows are scoped by the frozen objects)';
  END IF;
  IF nirspec AND cardinality(fields) > 0 THEN
    RAISE EXCEPTION 'a release has one scope: nirspec (with its photometry) or one imaging field, not both (got nirspec and %)', array_to_string(fields, ', ');
  END IF;
  IF NOT nirspec AND cardinality(fields) <> 1 THEN
    RAISE EXCEPTION 'an imaging release covers exactly one field (got %)', array_to_string(fields, ', ');
  END IF;
END;
$$;

REVOKE ALL ON FUNCTION public.dr_parse_components(jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_parse_components(jsonb) TO authenticated, service_role;


-- What the release row says of a release's size. dr_releases is readable
-- whole by every account, the public SQL login and signed-out visitors once
-- a release is published, so its counts describe the public data only: the
-- programs public at the freeze (dr_public_programs). A number that covers
-- every frozen program would give away, by subtraction, how many proprietary
-- programs, spectra, objects and files the freeze held. The totals stay in
-- dr_release_totals, for admins. An imaging release freezes nothing
-- program-scoped (a published mosaic is public): its totals are its public
-- numbers. Called by the freeze with the totals it just computed.
CREATE OR REPLACE FUNCTION public.dr_release_counts_public(p_tag text, p_totals jsonb)
RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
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
$$;

COMMENT ON FUNCTION public.dr_release_counts_public(text, jsonb) IS 'The counts a data release''s row carries: the freeze''s totals with every number that covers proprietary programs replaced by the number for the programs public at the freeze, and the frozen-row diagnostics left out. An imaging release''s totals are returned as they are. Internal.';

REVOKE ALL ON FUNCTION public.dr_release_counts_public(text, jsonb) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.dr_release_counts_public(text, jsonb) TO service_role;


-- The freeze. Runs as postgres (pg_cron / seed / inline from
-- dr_enqueue_freeze, which is SECURITY DEFINER). Idempotent per tag: partial
-- rows of the tag are deleted before the one-statement rewrite, so a killed or
-- failed freeze converges on re-run (same rows, same hashes for the same
-- snapshot of live).
CREATE OR REPLACE FUNCTION public.dr_freeze_job(p_tag text)
RETURNS void
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
-- A whole-catalog freeze is a few minutes on the Small instance (measured on
-- the production-shaped scale DB; see the P4a PR); never run it under the role
-- default.
SET statement_timeout = '900s'
SET lock_timeout = '30s'
AS $$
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
$$;

COMMENT ON FUNCTION public.dr_freeze_job(text) IS 'Data-release freeze (P4a, full-row copies since P6b): rewrites the frozen tables of an UNPUBLISHED tag (dr_spectra, dr_targets, dr_objects, dr_line_fits, dr_lines, dr_catalog_matches, dr_photometry, dr_mosaics, dr_fields, dr_manifest; then dr_filter_options) in one statement (one snapshot) from the published live rows, then marks the row frozen with counts, snapshot xmin and duration; any error lands in state failed with the message. Runs as postgres from the one-shot pg_cron job dr_enqueue_freeze schedules, inline where pg_cron is absent, and from the seed. Idempotent per tag.';

REVOKE ALL ON FUNCTION public.dr_freeze_job(text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.dr_freeze_job(text) TO service_role;


-- `campfire dr freeze`: validate, refuse unsafe starts, write the row, hand off.
CREATE OR REPLACE FUNCTION public.dr_enqueue_freeze(
  p_tag text,
  p_components jsonb,
  p_notes text DEFAULT NULL,
  p_inline boolean DEFAULT false,
  p_version_label text DEFAULT NULL
)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
-- The inline path runs the whole freeze under this call (local stacks / tests
-- / small catalogs); production hands off to pg_cron within milliseconds.
SET statement_timeout = '900s'
AS $$
DECLARE
  r dr_releases%ROWTYPE;
  comp record;
  v_job text := 'dr-freeze-' || p_tag;
  v_mode text;
  v_scope text;
  v_field text;
  v_components jsonb := p_components;
  v_missing text;
BEGIN
  PERFORM dr_require_admin();

  IF p_tag IS NULL OR p_tag !~ '^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$' THEN
    RAISE EXCEPTION 'invalid tag % (letters, digits, ., _ and -; 2-64 characters)', p_tag;
  END IF;
  IF p_version_label IS NOT NULL AND p_version_label !~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$' THEN
    RAISE EXCEPTION 'invalid version label % (letters, digits, ., _ and -; 1-32 characters)', p_version_label;
  END IF;
  SELECT * INTO comp FROM dr_parse_components(p_components);
  -- The scope follows from the components (dr_parse_components allows one).
  v_scope := CASE WHEN comp.nirspec THEN 'nirspec' ELSE 'imaging' END;
  v_field := CASE WHEN comp.nirspec THEN NULL ELSE comp.fields[1] END;
  -- A field release holds every instrument of its field: the stored components
  -- are the expanded list (`imaging/<field>` becomes one component per
  -- instrument with published mosaics), and a list that names instruments must
  -- name them all. An instrument with drafts only has nothing published and is
  -- not part of the release; `campfire dr release` says so before it gets here.
  IF v_scope = 'imaging' THEN
    SELECT string_agg(DISTINCT ni.instrument, ', ' ORDER BY ni.instrument) INTO v_missing
      FROM mosaics ni
     WHERE ni.field = v_field AND ni.deploy_status = 'published'
       AND NOT (ni.instrument || '/' || v_field = ANY (comp.imaging));
    IF v_missing IS NOT NULL THEN
      RAISE EXCEPTION 'a release of % covers every instrument of the field; missing % (send imaging/%)', v_field, v_missing, v_field;
    END IF;
    v_components := to_jsonb(comp.imaging);
  END IF;

  -- A deploy in flight would make the frozen rows depend on when the
  -- statement started relative to its upserts; readiness refuses to begin.
  IF EXISTS (SELECT 1 FROM deploy_scope_state d
              WHERE d.in_progress_since IS NOT NULL
                AND COALESCE(d.heartbeat_at, d.in_progress_since) >= now() - deploy_lease_ttl()) THEN
    RAISE EXCEPTION 'a deploy is in progress (live deploy lease); wait for it to finish or release it (campfire dr status lists leases)';
  END IF;
  -- One freeze at a time: two jobs would contend for the freeze lock and the
  -- loser would fail and retry on every pg_cron tick until the first is done.
  -- Enqueues are serialized (a lock of their own, held to commit), so two
  -- concurrent requests cannot both pass this check (Codex on #599).
  PERFORM pg_advisory_xact_lock(hashtext('campfire.dr_enqueue_freeze'));
  IF EXISTS (SELECT 1 FROM dr_releases o WHERE o.tag <> p_tag AND o.state = 'freezing'
              AND o.freeze_started_at > now() - interval '1 hour') THEN
    RAISE EXCEPTION 'another release is freezing (%); wait for it (campfire dr status)',
      (SELECT string_agg(o.tag, ', ') FROM dr_releases o WHERE o.tag <> p_tag AND o.state = 'freezing'
        AND o.freeze_started_at > now() - interval '1 hour');
  END IF;

  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF FOUND THEN
    IF r.state IN ('published', 'withdrawn', 'retired') THEN
      RAISE EXCEPTION 'release % is %; a DR is immutable once published (make a new tag)', p_tag, r.state;
    ELSIF r.state = 'freezing' AND r.freeze_started_at > now() - interval '1 hour' THEN
      RAISE EXCEPTION 'release % is already freezing (started %)', p_tag, r.freeze_started_at;
    ELSIF r.state = 'purging' THEN
      RAISE EXCEPTION 'release % is being purged; finish it first (campfire dr purge %)', p_tag, p_tag;
    ELSIF r.state IN ('exporting', 'exported', 'copying', 'ready')
          -- the facts, not only the state's name: a state can lag them (a
          -- failed re-freeze keeps the earlier rows under `failed`)
          OR EXISTS (SELECT 1 FROM dr_exports x WHERE x.tag = p_tag)
          OR EXISTS (SELECT 1 FROM dr_manifest m
                     WHERE m.tag = p_tag AND m.component <> 'page'
                       AND (m.byte_state IN ('copied', 'stamped') OR m.archive_key IS NOT NULL)) THEN
      RAISE EXCEPTION 'release % already has exports or archive bytes (state %); purge it first (campfire dr purge %)', p_tag, r.state, p_tag;
    END IF;
    -- What was built from the previous freeze of this tag goes with it: its
    -- snapshot (and an index schema, were there one) would otherwise keep
    -- serving the earlier rows, a spectrum revoked since then included.
    PERFORM dr_index_drop_internal(p_tag);
    DELETE FROM dr_release_totals WHERE tag = p_tag;
    UPDATE dr_releases
       SET state = 'freezing', components = v_components, notes = COALESCE(p_notes, notes),
           scope = v_scope, field = v_field,
           version_label = COALESCE(p_version_label, version_label),
           created_by = COALESCE(created_by, auth.uid()), freeze_requested_by = auth.uid(),
           freeze_started_at = now(), frozen_at = NULL, frozen_by = NULL,
           freeze_duration_ms = NULL, snapshot_xmin = NULL, counts = '{}'::jsonb,
           error = NULL, updated_at = now()
     WHERE tag = p_tag;
  ELSE
    INSERT INTO dr_releases (tag, state, components, notes, scope, field, version_label,
                             created_by, freeze_requested_by, freeze_started_at)
    VALUES (p_tag, 'freezing', v_components, p_notes, v_scope, v_field, p_version_label,
            auth.uid(), auth.uid(), now());
  END IF;

  IF NOT p_inline AND EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_cron') THEN
    -- One-shot via pg_cron's `[1-59] seconds` interval syntax (pg_cron >= 1.5;
    -- production runs 1.6): the job starts within 5 s of this commit, with no
    -- calendar-minute boundary to miss, and dr_freeze_job unschedules it as
    -- its first action (pg_cron never overlaps runs of one job, so a slow
    -- freeze cannot be started twice).
    PERFORM dr_cron_unschedule(p_tag);
    EXECUTE 'SELECT cron.schedule($1, $2, $3)'
      USING v_job, '5 seconds', format('SELECT public.dr_freeze_job(%L)', p_tag);
    v_mode := 'cron';
  ELSE
    PERFORM dr_freeze_job(p_tag);
    v_mode := 'inline';
  END IF;

  SELECT * INTO r FROM dr_releases WHERE tag = p_tag;
  RETURN jsonb_build_object('tag', r.tag, 'state', r.state, 'mode', v_mode,
                            'scope', r.scope, 'field', r.field, 'version_label', r.version_label,
                            'components', r.components, 'counts', r.counts, 'error', r.error,
                            'freeze_started_at', r.freeze_started_at, 'frozen_at', r.frozen_at,
                            'freeze_duration_ms', r.freeze_duration_ms);
END;
$$;

COMMENT ON FUNCTION public.dr_enqueue_freeze(text, jsonb, text, boolean, text) IS 'Start a data-release freeze (P4a; `campfire dr freeze`). Admin or service_role. Validates the tag and components (one scope per release: nirspec with its photometry, or one imaging field with every instrument that has published mosaics of it; imaging/<field> is expanded to those), refuses while a deploy lease is live or the tag is published, writes the dr_releases row in state freezing with its scope, field and the optional version label, and schedules a one-shot pg_cron job for dr_freeze_job (D-P4-1); runs it inline where pg_cron is absent or when p_inline. Returns the row summary.';

REVOKE ALL ON FUNCTION public.dr_enqueue_freeze(text, jsonb, text, boolean, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_enqueue_freeze(text, jsonb, text, boolean, text) TO authenticated, service_role;


-- A release whose DOI record is public is finished, never removed: its record
-- names the files by checksum. A publication that stopped after the record
-- went out leaves the release `ready`, so the state alone does not say it.
-- Called by everything a purge does, first of all by what deletes files.
CREATE OR REPLACE FUNCTION public.dr_refuse_published_record(p_tag text)
RETURNS void
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_doi text;
BEGIN
  SELECT COALESCE(d.doi, '') INTO v_doi FROM dr_deposits d WHERE d.tag = p_tag AND d.record_published_at IS NOT NULL;
  IF FOUND THEN
    RAISE EXCEPTION 'the DOI record of % is published (%); finish its publication (`campfire dr publish %`), a published record is never deleted',
      p_tag, v_doi, p_tag;
  END IF;
END;
$$;

COMMENT ON FUNCTION public.dr_refuse_published_record(text) IS 'Raise when the DOI record of a data release is published: such a release is finished, not purged, and none of its archived files are collected. Internal: called by dr_purge_release, dr_purge_archive_plan and dr_archive_collect_begin.';

REVOKE ALL ON FUNCTION public.dr_refuse_published_record(text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.dr_refuse_published_record(text) TO service_role;


-- `campfire dr purge <tag>`: delete an unpublished release and every frozen
-- row under it (the rehearsal DR after its shadow run, a failed attempt).
CREATE OR REPLACE FUNCTION public.dr_purge_release(p_tag text)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
SET statement_timeout = '300s'
AS $$
DECLARE
  r dr_releases%ROWTYPE;
  n_members bigint; n_lines bigint; n_phot bigint; n_spectra bigint; n_objects bigint; n_exports bigint;
  n_targets bigint; n_slines bigint; n_bands bigint; n_nircam bigint; n_fields bigint;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'no release %', p_tag;
  END IF;
  IF r.state IN ('published', 'withdrawn', 'retired') THEN
    RAISE EXCEPTION 'release % is %; a published DR is never purged (withdraw hides it, bytes stay)', p_tag, r.state;
  END IF;
  -- its DOI record is public: the release behind it is finished, not removed
  PERFORM dr_refuse_published_record(p_tag);
  IF r.state = 'freezing' AND r.freeze_started_at > now() - interval '1 hour' THEN
    RAISE EXCEPTION 'release % is freezing (started %); wait for it to finish or fail', p_tag, r.freeze_started_at;
  END IF;
  -- An export run still building a file would upload it after the prefix is
  -- deleted, and nothing would name it again. A builder claims under this
  -- same release-row lock, so once the purge commits no new claim is
  -- possible; a claim older than the 10-minute takeover window is dead.
  IF EXISTS (SELECT 1 FROM dr_exports x WHERE x.tag = p_tag AND x.state = 'building'
              AND x.claimed_at > now() - interval '10 minutes') THEN
    RAISE EXCEPTION 'release % is being exported (a build claim is live); wait for `campfire dr export` to finish', p_tag;
  END IF;
  -- likewise an archive run: it would upload archive objects no row names (P4c)
  IF r.archive_claim IS NOT NULL AND r.archive_claimed_at > now() - interval '10 minutes' THEN
    RAISE EXCEPTION 'release % is being archived (a claim is live); wait for `campfire dr archive` to finish', p_tag;
  END IF;
  PERFORM dr_cron_unschedule(p_tag);
  DELETE FROM dr_manifest         WHERE tag = p_tag; GET DIAGNOSTICS n_members = ROW_COUNT;
  DELETE FROM dr_lines   WHERE tag = p_tag; GET DIAGNOSTICS n_slines = ROW_COUNT;
  DELETE FROM dr_line_fits        WHERE tag = p_tag; GET DIAGNOSTICS n_lines = ROW_COUNT;
  DELETE FROM dr_photometry WHERE tag = p_tag; GET DIAGNOSTICS n_bands = ROW_COUNT;
  DELETE FROM dr_catalog_matches       WHERE tag = p_tag; GET DIAGNOSTICS n_phot = ROW_COUNT;
  DELETE FROM dr_spectra          WHERE tag = p_tag; GET DIAGNOSTICS n_spectra = ROW_COUNT;
  DELETE FROM dr_targets          WHERE tag = p_tag; GET DIAGNOSTICS n_targets = ROW_COUNT;
  DELETE FROM dr_objects          WHERE tag = p_tag; GET DIAGNOSTICS n_objects = ROW_COUNT;
  DELETE FROM dr_mosaics    WHERE tag = p_tag; GET DIAGNOSTICS n_nircam = ROW_COUNT;
  DELETE FROM dr_fields           WHERE tag = p_tag; GET DIAGNOSTICS n_fields = ROW_COUNT;
  DELETE FROM dr_programs         WHERE tag = p_tag;
  DELETE FROM dr_observations     WHERE tag = p_tag;
  DELETE FROM dr_shutters         WHERE tag = p_tag;
  DELETE FROM dr_filter_options   WHERE tag = p_tag;
  DELETE FROM dr_exports          WHERE tag = p_tag; GET DIAGNOSTICS n_exports = ROW_COUNT;
  DELETE FROM dr_release_totals   WHERE tag = p_tag;
  DELETE FROM dr_deposits         WHERE tag = p_tag;
  DELETE FROM dr_errata           WHERE tag = p_tag;
  PERFORM dr_index_drop_internal(p_tag);      -- its index and snapshot schemas go with it
  DELETE FROM dr_releases         WHERE tag = p_tag;
  INSERT INTO deploy_events (actor, action, affected_count, metadata)
  VALUES (auth.uid(), 'delete', n_spectra::int,
          jsonb_build_object('dr_tag', p_tag, 'purge', true, 'state_before', r.state,
                             'rows', jsonb_build_object('spectra', n_spectra, 'objects', n_objects,
                               'line_fits', n_lines, 'photometry', n_phot, 'manifest', n_members,
                               'targets', n_targets, 'spectrum_lines', n_slines, 'photometry_bands', n_bands,
                               'mosaics', n_nircam, 'fields', n_fields,
                               'exports', n_exports)));
  RETURN jsonb_build_object('tag', p_tag, 'state_before', r.state,
                            'deleted', jsonb_build_object('spectra', n_spectra, 'objects', n_objects,
                              'line_fits', n_lines, 'photometry', n_phot, 'manifest', n_members,
                              'targets', n_targets, 'spectrum_lines', n_slines, 'photometry_bands', n_bands,
                              'mosaics', n_nircam, 'fields', n_fields,
                              'exports', n_exports));
END;
$$;

COMMENT ON FUNCTION public.dr_purge_release(text) IS 'Delete an UNPUBLISHED data release and all its frozen rows (P4a; `campfire dr purge`). Admin JWT or service_role claims (dr_require_admin): a bare postgres superuser session is refused; from psql, set request.jwt.claims to {"role":"service_role"} first. Refuses published / withdrawn tags and a freeze that is still running. Touches no archive object: `campfire dr purge` first collects the archive objects only this tag references (dr_purge_archive_plan, dr_archive_collect_begin, the bucket delete, dr_archive_collect_finish; D-P4-6), then calls this.';

REVOKE ALL ON FUNCTION public.dr_purge_release(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_purge_release(text) TO authenticated, service_role;


-- =============================================================================
-- The archive is exactly the releases: references, the purge sweep, collection
-- =============================================================================
-- An archive object exists because a release's manifest references it, in one
-- of two ways: the byte pass's copy (dr_manifest.archive_key = the object's
-- key) or a retained copy made by the deploy gate before an overwrite (the
-- object's archived_from_key / content_hash = a manifest row's storage_key /
-- content_hash). archive_object_references lists the tags that reference an
-- object; an object no tag references is collectable (archive_collectable,
-- `campfire archive gc`), and `campfire dr purge` collects the objects only
-- the purged tag references (dr_purge_archive_plan). A published release is
-- never purged, so its objects are referenced forever; a withdrawn release
-- keeps its manifest rows.
--
-- Collection is three phases, because nothing can hold a lock across the
-- bucket delete: (1) dr_archive_collect_begin re-checks the references and the
-- release state under the freeze lock and the release row lock, and flips the
-- rows archived -> collecting (a claim: dr_bytes_pending never offers a
-- collecting row as a source or a stamp, dr_bytes_mark and the deploy gate's
-- archive_register_retained refuse to build on one, so a copy that would be
-- lost to the pending delete is never recorded); (2) the caller deletes the
-- bytes; (3) dr_archive_collect_finish deletes the collecting rows (the
-- trigger allows exactly that) and logs one `collect` deploy event. Every
-- phase is idempotent and a run interrupted anywhere is finished by the next
-- run: the plan and archive_collectable list collecting rows too.
--
-- Retire (field releases): a retired release keeps its manifest rows (the list
-- of files it contained), but dr_retire marks its rows of
-- dr_retired_product_types() byte_state 'retired', and such a row is no longer
-- a reference: those objects become collectable unless another release names
-- them. Its previews, manifests and catalog stay referenced. A 'retired' row
-- is not an archived state, so every reader treats the file as unavailable.

CREATE OR REPLACE FUNCTION public.dr_retired_product_types()
RETURNS text[]
LANGUAGE sql IMMUTABLE
SET search_path = public, pg_temp
AS $$
  SELECT ARRAY['nircam_mosaic', 'nircam_expmap',
               'miri_mosaic', 'miri_expmap',
               'acswfc_mosaic', 'acswfc_expmap',
               'wfc3ir_mosaic', 'wfc3ir_expmap']::text[];
$$;

COMMENT ON FUNCTION public.dr_retired_product_types() IS 'The product types whose files a retired field release gives up (the mosaics and exposure maps of every instrument); every other member of a retired release stays archived. dr_retire marks those rows byte_state retired, which is what readers and the archive reference rule test.';

REVOKE ALL ON FUNCTION public.dr_retired_product_types() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_retired_product_types() TO authenticated, service_role;


CREATE OR REPLACE FUNCTION public.archive_object_references(
  p_storage_key text, p_archived_from_key text, p_content_hash text)
RETURNS text[]
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
  SELECT COALESCE(array_agg(DISTINCT m.tag ORDER BY m.tag), '{}'::text[])
  FROM dr_manifest m
  WHERE (m.archive_key = p_storage_key
         OR (p_archived_from_key IS NOT NULL AND m.storage_key = p_archived_from_key
             AND m.content_hash = p_content_hash))
    AND m.byte_state <> 'retired';
$$;

COMMENT ON FUNCTION public.archive_object_references(text, text, text) IS 'The release tags whose manifest references an archive object (P4e): by archive_key (the byte pass''s copy) or by (storage_key, content_hash) against the object''s archived_from_key / content_hash (a retained copy). A row a retired release gave up (byte_state retired) does not count. Empty = collectable. Internal to archive_collectable / dr_purge_archive_plan / dr_retire_archive_plan / dr_archive_collect_begin.';

REVOKE ALL ON FUNCTION public.archive_object_references(text, text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.archive_object_references(text, text, text) TO service_role;


-- `campfire archive gc`: one keyset page of archive objects no release references.
CREATE OR REPLACE FUNCTION public.archive_collectable(p_after_id bigint DEFAULT 0, p_limit integer DEFAULT 1000)
RETURNS TABLE (
  id bigint, backend text, bucket text, storage_key text, content_hash text,
  size_bytes bigint, stored_size_bytes bigint, product_type text, field text, filter text,
  observation text, archived_from_key text, archived_at timestamptz, status text)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
BEGIN
  PERFORM dr_require_admin();
  IF p_limit IS NULL OR p_limit < 1 OR p_limit > 2000 THEN
    RAISE EXCEPTION 'archive_collectable: p_limit must be 1..2000 (got %)', p_limit;
  END IF;
  RETURN QUERY
    SELECT so.id, so.backend, so.bucket, so.storage_key, so.content_hash,
           so.size_bytes, so.stored_size_bytes, so.product_type, so.field, so.filter,
           so.observation, so.archived_from_key, so.archived_at, so.status
    FROM storage_objects so
    WHERE so.root = 'archive'
      AND so.id > COALESCE(p_after_id, 0)
      AND (so.status = 'collecting'    -- a collection claimed it and did not finish
           OR (so.status = 'archived'
               AND archive_object_references(so.storage_key, so.archived_from_key, so.content_hash) = '{}'::text[]))
    ORDER BY so.id
    LIMIT p_limit;
END;
$$;

COMMENT ON FUNCTION public.archive_collectable(bigint, integer) IS 'One keyset page (by id, at most 2000) of archive objects no data release''s manifest references (P4e, D-P4-7; `campfire archive gc`): a purged release''s leftovers, every product type alike, plus the collecting rows an interrupted collection left behind. There is no time window: an object lives while any release references it. Admin or service_role.';

REVOKE ALL ON FUNCTION public.archive_collectable(bigint, integer) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.archive_collectable(bigint, integer) TO authenticated, service_role;


-- `campfire dr purge <tag>`, step 1: the archive objects only this tag references.
CREATE OR REPLACE FUNCTION public.dr_purge_archive_plan(p_tag text, p_after_id bigint DEFAULT 0, p_limit integer DEFAULT 1000)
RETURNS TABLE (
  id bigint, backend text, bucket text, storage_key text, content_hash text,
  size_bytes bigint, stored_size_bytes bigint, product_type text, status text)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  r dr_releases%ROWTYPE;
BEGIN
  PERFORM dr_require_admin();
  IF p_limit IS NULL OR p_limit < 1 OR p_limit > 2000 THEN
    RAISE EXCEPTION 'dr_purge_archive_plan: p_limit must be 1..2000 (got %)', p_limit;
  END IF;
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'no release %', p_tag;
  END IF;
  IF r.state IN ('published', 'withdrawn', 'retired') THEN
    RAISE EXCEPTION 'release % is %; a published DR''s archive objects are never collected through a purge', p_tag, r.state;
  END IF;
  PERFORM dr_refuse_published_record(p_tag);      -- before a single file is planned for deletion
  -- the same waits as dr_purge_release: a live archive run would still be
  -- creating objects for this tag
  IF r.archive_claim IS NOT NULL AND r.archive_claimed_at > now() - interval '10 minutes' THEN
    RAISE EXCEPTION 'release % is being archived (a claim is live); wait for `campfire dr archive` to finish', p_tag;
  END IF;
  RETURN QUERY
    WITH mine AS (
      -- every archived (or half-collected) object this tag references, either way
      SELECT so.*
      FROM storage_objects so
      WHERE so.root = 'archive' AND so.status IN ('archived', 'collecting')
        AND so.id > COALESCE(p_after_id, 0)
        AND (EXISTS (SELECT 1 FROM dr_manifest m WHERE m.tag = p_tag AND m.archive_key = so.storage_key)
             OR EXISTS (SELECT 1 FROM dr_manifest m WHERE m.tag = p_tag
                        AND m.storage_key = so.archived_from_key AND m.content_hash = so.content_hash))
    )
    SELECT mine.id, mine.backend, mine.bucket, mine.storage_key, mine.content_hash,
           mine.size_bytes, mine.stored_size_bytes, mine.product_type, mine.status
    FROM mine
    WHERE mine.status = 'collecting'
       OR archive_object_references(mine.storage_key, mine.archived_from_key, mine.content_hash) = ARRAY[p_tag]
    ORDER BY mine.id
    LIMIT p_limit;
END;
$$;

COMMENT ON FUNCTION public.dr_purge_archive_plan(text, bigint, integer) IS 'One keyset page (by id, at most 2000) of the archive objects only this UNPUBLISHED release references (P4e, D-P4-6): the byte pass''s copies and the retained copies made for its members, minus anything another release''s manifest also names, plus the collecting rows an interrupted purge left. `campfire dr purge` runs dr_archive_collect_begin, deletes the bytes, dr_archive_collect_finish, then dr_purge_release. Refuses published / withdrawn tags and waits for a live archive claim. Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_purge_archive_plan(text, bigint, integer) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_purge_archive_plan(text, bigint, integer) TO authenticated, service_role;


-- Phase 1: claim the objects (archived -> collecting) under the locks that
-- make the reference set and the release state stable.
CREATE OR REPLACE FUNCTION public.dr_archive_collect_begin(p_keys text[], p_tag text DEFAULT NULL, p_claim uuid DEFAULT NULL)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  k text;
  so storage_objects%ROWTYPE;
  r dr_releases%ROWTYPE;
  refs text[];
  v_claim uuid := COALESCE(p_claim, gen_random_uuid());
  n_claimed int := 0;
  n_already int := 0;
  v_bytes bigint := 0;
BEGIN
  PERFORM dr_require_admin();
  IF p_keys IS NULL OR cardinality(p_keys) = 0 THEN
    RETURN jsonb_build_object('claim', v_claim, 'claimed', 0, 'already_collecting', 0, 'bytes', 0);
  END IF;
  IF cardinality(p_keys) > 2000 THEN
    RAISE EXCEPTION 'dr_archive_collect_begin: at most 2000 keys per call (got %)', cardinality(p_keys);
  END IF;
  -- No freeze can add a manifest row (a reference) while this runs: the same
  -- advisory lock dr_freeze_job holds for the whole freeze (begin_deploy_scope
  -- tries it and refuses while it is held, so a deploy waits for us too).
  PERFORM pg_advisory_xact_lock(hashtext('campfire.dr_freeze'));
  IF p_tag IS NOT NULL THEN
    -- ...and the tag cannot be published under us: dr_publish locks this row,
    -- and the `purging` state it is left in refuses publish, archive, export
    -- and re-freeze until dr_purge_release removes the tag.
    SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'no release %', p_tag;
    END IF;
    IF r.state IN ('published', 'withdrawn', 'retired') THEN
      RAISE EXCEPTION 'release % is %; its archive objects are never collected under its tag', p_tag, r.state;
    END IF;
    -- A publication that stopped after its DOI record went out leaves the
    -- release `ready`: refused here, before the state changes or a file goes.
    PERFORM dr_refuse_published_record(p_tag);
    IF r.state = 'freezing' AND r.freeze_started_at > now() - interval '1 hour' THEN
      RAISE EXCEPTION 'release % is freezing (started %); wait for it to finish or fail', p_tag, r.freeze_started_at;
    END IF;
    IF r.state <> 'purging' THEN
      UPDATE dr_releases SET state = 'purging', updated_at = now() WHERE tag = p_tag;
    END IF;
  END IF;
  FOREACH k IN ARRAY p_keys LOOP
    SELECT * INTO so FROM storage_objects WHERE storage_key = k AND root = 'archive' FOR UPDATE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'dr_archive_collect_begin: % is not an archive registry row', k;
    END IF;
    IF so.status = 'collected' THEN
      n_already := n_already + 1;
      CONTINUE;
    END IF;
    IF so.status = 'collecting' THEN
      -- one collector per object: our own claim is refreshed; another run's
      -- claim refreshed in the last 10 minutes belongs to a live run; an older
      -- one is a dead run's and is taken over (the same rule as the archive
      -- claim). The token is what fences the dead run if it ever resumes:
      -- dr_archive_collect_verify / _finish act only on rows it still owns.
      IF so.collect_claim IS DISTINCT FROM v_claim AND so.updated_at > now() - interval '10 minutes' THEN
        RAISE EXCEPTION 'dr_archive_collect_begin: % is being collected by another run (claimed %); wait for it to finish, or re-run after 10 minutes',
          k, so.updated_at;
      END IF;
      UPDATE storage_objects SET collect_claim = v_claim, updated_at = now() WHERE id = so.id;
      n_already := n_already + 1;
      CONTINUE;
    END IF;
    refs := archive_object_references(so.storage_key, so.archived_from_key, so.content_hash);
    IF p_tag IS NOT NULL THEN
      refs := array_remove(refs, p_tag);
    END IF;
    IF cardinality(refs) > 0 THEN
      RAISE EXCEPTION 'dr_archive_collect_begin: % is still referenced by release(s) %', k, array_to_string(refs, ', ');
    END IF;
    UPDATE storage_objects SET status = 'collecting', collect_claim = v_claim, updated_at = now() WHERE id = so.id;
    n_claimed := n_claimed + 1;
    v_bytes := v_bytes + COALESCE(so.stored_size_bytes, so.size_bytes, 0);
  END LOOP;
  RETURN jsonb_build_object('claim', v_claim, 'claimed', n_claimed, 'already_collecting', n_already, 'bytes', v_bytes);
END;
$$;

COMMENT ON FUNCTION public.dr_archive_collect_begin(text[], text, uuid) IS 'Collection phase 1 (P4e, D-P4-6 / D-P4-7): claim archive objects for deletion, archived -> collecting, owned by p_claim (generated when NULL; returned as claim), under the freeze advisory lock (no new reference can appear) and, with p_tag, the release row lock; the tag is left in state purging, which publish, archive, export and re-freeze refuse until dr_purge_release removes it (a published or withdrawn tag is refused here). Refuses a key any release other than p_tag references, and a key another run''s claim refreshed in the last 10 minutes (an older claim is a dead run''s and is taken over; the token fences that run if it resumes). The caller then verifies, deletes the bytes and calls dr_archive_collect_finish with the same claim. Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_archive_collect_begin(text[], text, uuid) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_archive_collect_begin(text[], text, uuid) TO authenticated, service_role;


-- Phase 2 gate: which of the keys this run still owns (and refresh its claim)
-- right before the bucket delete, so a run taken over after a stall deletes
-- nothing that is no longer its own, including a key a later run recreated.
CREATE OR REPLACE FUNCTION public.dr_archive_collect_verify(p_keys text[], p_claim uuid)
RETURNS text[]
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  held text[];
BEGIN
  PERFORM dr_require_admin();
  IF p_keys IS NULL OR cardinality(p_keys) = 0 OR p_claim IS NULL THEN
    RETURN '{}'::text[];
  END IF;
  IF cardinality(p_keys) > 2000 THEN
    RAISE EXCEPTION 'dr_archive_collect_verify: at most 2000 keys per call (got %)', cardinality(p_keys);
  END IF;
  WITH mine AS (
    UPDATE storage_objects so SET updated_at = now()
    WHERE so.root = 'archive' AND so.status = 'collecting' AND so.collect_claim = p_claim
      AND so.storage_key = ANY (p_keys)
    RETURNING so.storage_key
  )
  SELECT COALESCE(array_agg(storage_key ORDER BY storage_key), '{}'::text[]) INTO held FROM mine;
  RETURN held;
END;
$$;

COMMENT ON FUNCTION public.dr_archive_collect_verify(text[], uuid) IS 'Collection phase 2 gate (P4e): of the given keys, those still claimed by p_claim (status collecting, same token), with the claim refreshed. The caller deletes exactly these from the bucket and finishes them; a key another run took over, or recreated since, is not returned and is left alone. Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_archive_collect_verify(text[], uuid) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_archive_collect_verify(text[], uuid) TO authenticated, service_role;


-- Phase 3: the bytes are gone; the collecting rows go too.
CREATE OR REPLACE FUNCTION public.dr_archive_collect_finish(p_keys text[], p_tag text DEFAULT NULL, p_claim uuid DEFAULT NULL)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  n_deleted int := 0;
  n_skipped int := 0;
  v_bytes bigint := 0;
BEGIN
  PERFORM dr_require_admin();
  IF p_keys IS NULL OR cardinality(p_keys) = 0 THEN
    RETURN jsonb_build_object('collected', 0, 'not_collecting', 0, 'bytes', 0);
  END IF;
  IF cardinality(p_keys) > 2000 THEN
    RAISE EXCEPTION 'dr_archive_collect_finish: at most 2000 keys per call (got %)', cardinality(p_keys);
  END IF;
  IF p_claim IS NULL THEN
    RAISE EXCEPTION 'dr_archive_collect_finish: the claim dr_archive_collect_begin returned is required';
  END IF;
  PERFORM set_config('campfire.archive_collect', 'on', true);
  WITH gone AS (
    DELETE FROM storage_objects so
    WHERE so.root = 'archive' AND so.status = 'collecting' AND so.collect_claim = p_claim
      AND so.storage_key = ANY (p_keys)
    RETURNING so.storage_key, COALESCE(so.stored_size_bytes, so.size_bytes, 0) AS b
  ), stoned AS (
    -- the tombstone: a byte pass that found the object while it was being
    -- deleted must not register it after this (dr_bytes_pending / dr_bytes_mark)
    INSERT INTO archive_collections (storage_key, collected_at)
    SELECT storage_key, now() FROM gone
    ON CONFLICT (storage_key) DO UPDATE SET collected_at = EXCLUDED.collected_at
    RETURNING 1
  )
  SELECT count(*), COALESCE(sum(b), 0) INTO n_deleted, v_bytes FROM gone;
  PERFORM set_config('campfire.archive_collect', 'off', true);
  DELETE FROM archive_collections WHERE collected_at < now() - interval '7 days';
  n_skipped := cardinality(p_keys) - n_deleted;
  IF n_deleted > 0 THEN
    INSERT INTO deploy_events (actor, action, affected_count, metadata)
    VALUES (auth.uid(), 'collect', n_deleted,
            jsonb_build_object('dr_tag', p_tag, 'bytes', v_bytes, 'not_collecting', n_skipped));
  END IF;
  RETURN jsonb_build_object('collected', n_deleted, 'not_collecting', n_skipped, 'bytes', v_bytes);
END;
$$;

COMMENT ON FUNCTION public.dr_archive_collect_finish(text[], text, uuid) IS 'Collection phase 3 (P4e): delete the collecting registry rows of the given keys that p_claim owns (the trigger allows exactly this, under the transaction-local campfire.archive_collect) once their bytes are gone, write a 7-day tombstone per key (archive_collections) and log one `collect` deploy event (p_tag is provenance only). A key that is not a collecting archive row of this claim is skipped and counted, so a re-run after a crash, or a run taken over, is harmless. Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_archive_collect_finish(text[], text, uuid) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_archive_collect_finish(text[], text, uuid) TO authenticated, service_role;


-- The deploy gate's registration of a retained copy (web/lib/server/retain.ts,
-- campfire.deploy.retain): insert the archive row, or accept an existing
-- archived row for the same key (someone registered the same content), but
-- never build on a row a collection has claimed, whose bytes are about to go.
CREATE OR REPLACE FUNCTION public.archive_register_retained(p_row jsonb)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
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
$$;

COMMENT ON FUNCTION public.archive_register_retained(jsonb) IS 'Register a copy the retain-on-supersede gate is about to make (P4e): the gate registers BEFORE it copies, so a collection can never claim the row while the copy is in flight (the row is referenced by the member the gate retains). Inserts the archive row for p_row (an archive key under archive/, content_hash, archived_from_key, product_type, size_bytes and the registry metadata), or accepts an existing ARCHIVED row for the same key (the same content, registered by someone else; the gate then only ensures the object exists); a row a collection has claimed (collecting) is refused, since its bytes are about to go. Admin or service_role.';

REVOKE ALL ON FUNCTION public.archive_register_retained(jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.archive_register_retained(jsonb) TO authenticated, service_role;



-- =============================================================================
-- Data releases: exports (format: python/dr-format-v1.md)
-- =============================================================================
-- One gzip JSONL file per (stream, partition) under dr/<tag>/exports/ on the
-- data bucket, built from the frozen tables by `campfire dr export` (on the
-- admin's machine, python/campfire/dr_export.py) and handed out per viewer by
-- /api/v1/dr/<tag>/files. The partition (a file's scope) is the program slug
-- for the five program-scoped streams (objects, spectra, line_fits, photometry,
-- manifest) and the component name (nircam/<field>, photometry/<field>/<cat>)
-- for the field-level manifest rows, so a presigned url never carries a row
-- the viewer could not read through RLS. Objects / photometry rows of a
-- mixed-program object appear in each of their programs' partitions, with the
-- aggregates of the objects row scoped to that partition's program (what the
-- live scoped sync returns to a caller holding that one program); a reader
-- holding several programs merges by key.
--
--   dr_export_partitions(tag)      every (stream, partition) with rows, its
--                                  storage key and row count;
--   dr_export_rows(tag, stream, partition, after, limit)
--                                  one keyset page of a partition, each row
--                                  shaped like the live sync row of the same
--                                  stream (python/dr-format-v1.md lists the fields);
--   dr_export_begin(tag)           seed the dr_exports ledger, state -> exporting;
--   dr_export_mark(tag, stream, partition, ...)
--                                  record a built (or failed) file;
--   dr_export_invalidate(tag, stream, partition)
--                                  ready files back to pending (the byte pass
--                                  uses it for the member partitions it changes);
--   dr_derive_state(tag)           the state the ledger + member byte states
--                                  imply (frozen / exporting / exported /
--                                  copying / ready), applied after every write.
-- All admin/service_role (the builder runs as the service role).

CREATE OR REPLACE FUNCTION public.dr_export_key(p_tag text, p_stream text, p_partition text)
RETURNS text
LANGUAGE sql IMMUTABLE
AS $$
  -- dr/<tag>/exports/<stream>/<partition>.jsonl.gz. A partition name made of
  -- key-safe characters is used as is; any other name (component names carry
  -- '/', catalog names spaces) is sanitised AND suffixed with the first 8 hex
  -- of its md5, so two names that sanitise alike ("CAT v1" / "CAT_v1") still
  -- get distinct keys. The ledger records the key, so nothing inverts this.
  SELECT 'dr/' || p_tag || '/exports/' || p_stream || '/'
         || CASE WHEN p_partition ~ '^[A-Za-z0-9._-]+$' THEN p_partition
                 ELSE regexp_replace(p_partition, '[^A-Za-z0-9._-]', '_', 'g')
                      || '-' || left(md5(p_partition), 8) END
         || '.jsonl.gz';
$$;

REVOKE ALL ON FUNCTION public.dr_export_key(text, text, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_export_key(text, text, text) TO authenticated, service_role;

-- The key a BUILT file is stored under: the partition's base key with the
-- first 16 hex of the file's sha256 and the first 8 hex of the build's claim
-- token before `.jsonl.gz`
-- (dr/<tag>/exports/<stream>/<partition>.<sha16>.<claim8>.jsonl.gz). Unique per
-- build, so a builder that lost its claim uploads its stale bytes to its own
-- key and can never overwrite the file the ledger publishes (Codex on #600),
-- and a key nothing references can never become referenced later (a claim
-- marks ready at most once), which is what lets the export sweep delete
-- superseded files safely. content_export_key in python/campfire/dr_export.py
-- computes the same string.
CREATE OR REPLACE FUNCTION public.dr_export_content_key(p_base text, p_sha256 text, p_claim uuid)
RETURNS text
LANGUAGE sql IMMUTABLE
AS $$
  SELECT left(p_base, length(p_base) - length('.jsonl.gz')) || '.'
         || substr(p_sha256, length('sha256:') + 1, 16) || '.'
         || left(replace(p_claim::text, '-', ''), 8) || '.jsonl.gz';
$$;

REVOKE ALL ON FUNCTION public.dr_export_content_key(text, text, uuid) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_export_content_key(text, text, uuid) TO authenticated, service_role;


-- The programs of a release that were public when it was frozen: every frozen
-- spectrum of the program is public. They share one export file per table
-- (the partition named 'public'), built once, so that a reader of public data
-- downloads one file and no merge is needed; proprietary programs keep their
-- own files. Fixed at the freeze: a later change of a program's access does
-- not move it in or out of a release's public file.
CREATE OR REPLACE FUNCTION public.dr_public_programs(p_tag text)
RETURNS text[]
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
  SELECT COALESCE(array_agg(t.program_slug ORDER BY t.program_slug), '{}'::text[])
  FROM (SELECT s.program_slug FROM dr_spectra s WHERE s.tag = p_tag
        GROUP BY s.program_slug HAVING bool_and(s.is_public)) t;
$$;

COMMENT ON FUNCTION public.dr_public_programs(text) IS 'The programs of a data release that were public at its freeze (every frozen spectrum of the program is public): the programs its ''public'' export partition holds. Internal to the export functions and the service role.';

REVOKE ALL ON FUNCTION public.dr_public_programs(text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.dr_public_programs(text) TO service_role;


-- -----------------------------------------------------------------------------
-- Where an object's redshift comes from, as a reader of some of its spectra
-- can trace it. The redshift and grade are the collaboration's, whichever
-- spectra they rest on; this says whether the spectra the reader holds
-- (p_in_view: a release's frozen spectra of its programs in
-- dr_object_redshift_source, the public published spectra in catalog.objects)
-- carry the evidence.
--   <a spectrum's name>  the redshift is that spectrum's automatic redshift,
--                        and the reader holds the spectrum;
--   'manual'             an inspector set it (typed it, or accepted an
--                        automatic value no current spectrum still carries);
--   'external'           it cannot be traced to a spectrum the reader holds:
--                        it is the automatic redshift of another spectrum, or
--                        an inspector set it with other spectra in view and
--                        no automatic redshift of the reader's spectra agrees
--                        within 1% in (1+z).
--   NULL                 the object has no redshift, or an automatic one whose
--                        spectrum cannot be identified.
-- "Other spectra in view": the sign-off set (p_reviewed) names a spectrum the
-- reader does not hold, or no set is recorded and the object has spectra the
-- reader does not hold. p_z is objects.redshift (six decimals; a spectrum's
-- automatic redshift is compared at that precision). The member arrays, one
-- entry per spectrum of the object, run in parallel. IMMUTABLE SQL over its
-- arguments only, so the public SQL reader may call it.
CREATE OR REPLACE FUNCTION public.redshift_source_rule(
  p_z numeric, p_inspected numeric, p_used_auto boolean, p_reviewed integer[], p_auto_spectrum_id integer,
  p_ids integer[], p_names text[], p_z_autos double precision[], p_in_view boolean[])
RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE
AS $$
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
$$;

COMMENT ON FUNCTION public.redshift_source_rule(numeric, numeric, boolean, integer[], integer, integer[], text[], double precision[], boolean[]) IS 'Where an object''s redshift comes from for a reader of some of its spectra (p_in_view): the name of the reader''s spectrum whose automatic redshift it is, ''manual'' (set by an inspector), ''external'' (not traceable to a spectrum the reader holds), or NULL. Shared by dr_object_redshift_source (a release) and catalog.objects (the live catalog).';

REVOKE ALL ON FUNCTION public.redshift_source_rule(numeric, numeric, boolean, integer[], integer, integer[], text[], double precision[], boolean[]) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.redshift_source_rule(numeric, numeric, boolean, integer[], integer, integer[], text[], double precision[], boolean[]) TO authenticated, service_role, campfire_reader;

-- Where a frozen object's published redshift comes from, as a reader of the
-- release can trace it: redshift_source_rule over the object's frozen
-- spectra, the release holding those of its programs (p_programs: those
-- public at the freeze). NULL for an object the release did not freeze.
CREATE OR REPLACE FUNCTION public.dr_object_redshift_source(p_tag text, p_object_id integer, p_programs text[])
RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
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
$$;

COMMENT ON FUNCTION public.dr_object_redshift_source(text, integer, text[]) IS 'Where a frozen object''s redshift comes from, for a release holding the given programs: the name of the release spectrum whose automatic redshift it is, ''manual'' (set by an inspector), ''external'' (not traceable to a spectrum in the release), or NULL. Internal to the export functions and the service role.';

REVOKE ALL ON FUNCTION public.dr_object_redshift_source(text, integer, text[]) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.dr_object_redshift_source(text, integer, text[]) TO service_role;

CREATE OR REPLACE FUNCTION public.dr_export_partitions(p_tag text)
RETURNS TABLE(stream text, partition text, storage_key text, n_rows bigint)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
-- catalog-wide counts over every frozen table: service_role would inherit
-- authenticator's 8 s (the sync-RPC trap), as dr_export_rows does
SET statement_timeout = '120s'
AS $$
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
      SELECT 'catalog_matches', count(*) FROM dr_catalog_matches ph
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
$$;

COMMENT ON FUNCTION public.dr_export_partitions(text) IS 'Every (stream, partition) of a data release that has rows, with the export storage key and the row count. One ''public'' file per table for the programs public at the freeze; field-level file lists by component. Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_export_partitions(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_export_partitions(text) TO authenticated, service_role;


CREATE OR REPLACE FUNCTION public.dr_export_rows(
  p_tag text,
  p_stream text,
  p_partition text,
  p_after text DEFAULT NULL,
  p_limit integer DEFAULT 2000
)
RETURNS TABLE(next_cursor text, row_json jsonb)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
SET statement_timeout = '120s'
AS $$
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

  ELSIF p_stream = 'catalog_matches' THEN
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
    RAISE EXCEPTION 'unknown export stream % (objects, spectra, line_fits, catalog_matches, manifest)', p_stream;
  END IF;
END;
$$;

COMMENT ON FUNCTION public.dr_export_rows(text, text, text, text, integer) IS 'One keyset page of a data-release export partition (P4b): rows shaped like the live sync rows of the same stream (docs/dr-format-v1.md), objects with aggregates scoped to the partition program. next_cursor = the row''s key (pass the last one as p_after for the next page). Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_export_rows(text, text, text, text, integer) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_export_rows(text, text, text, text, integer) TO authenticated, service_role;


-- The release state the ledger and the member byte states imply (used by
-- every export / byte-pass RPC after it writes). Only the five build states
-- are ever derived; freezing / failed / published / withdrawn are left alone.
--   frozen     no ledger rows and no archive bytes yet
--   exporting  ledger rows exist and some are not ready
--   exported   every ledger row ready, byte pass not finished
--   copying    archive bytes exist and the exports are not done: the byte
--              pass is under way (some members copied or stamped, some
--              pending or failed), or finished before any export began (a
--              build archives first). Never `frozen`: a frozen release is
--              one a re-freeze may still replace.
--   ready      every ledger row ready AND every member copied or stamped
CREATE OR REPLACE FUNCTION public.dr_derive_state(p_tag text)
RETURNS text
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_cur text;
  n_ledger int; n_ledger_open int;
  n_members int; n_members_open int; n_members_done int;
  v_new text;
BEGIN
  SELECT state INTO v_cur FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF v_cur IS NULL OR v_cur NOT IN ('frozen', 'exporting', 'exported', 'copying', 'ready') THEN
    RETURN v_cur;
  END IF;
  SELECT count(*), count(*) FILTER (WHERE state <> 'ready') INTO n_ledger, n_ledger_open
  FROM dr_exports WHERE tag = p_tag;
  -- the release page document's assets (component 'page', P6b-3) are not
  -- archived by the byte pass and must not move the state machine
  SELECT count(*), count(*) FILTER (WHERE byte_state IN ('pending', 'failed')),
         count(*) FILTER (WHERE byte_state IN ('copied', 'stamped'))
    INTO n_members, n_members_open, n_members_done
  FROM dr_manifest WHERE tag = p_tag AND component <> 'page';
  v_new := CASE
    WHEN n_ledger > 0 AND n_ledger_open = 0 AND n_members_open = 0 THEN 'ready'
    WHEN n_members_done > 0 AND n_members_open > 0 THEN 'copying'
    WHEN n_ledger > 0 AND n_ledger_open = 0 THEN 'exported'
    WHEN n_ledger > 0 THEN 'exporting'
    WHEN n_members_done > 0 THEN 'copying'
    ELSE 'frozen' END;
  IF v_new <> v_cur THEN
    UPDATE dr_releases SET state = v_new, updated_at = now() WHERE tag = p_tag;
  END IF;
  RETURN v_new;
END;
$$;

REVOKE ALL ON FUNCTION public.dr_derive_state(text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.dr_derive_state(text) TO service_role;


CREATE OR REPLACE FUNCTION public.dr_export_begin(p_tag text)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
-- seeds the ledger through dr_export_partitions (catalog-wide)
SET statement_timeout = '120s'
AS $$
DECLARE
  r dr_releases%ROWTYPE;
  n_new int; n_pending int; n_total int;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.state NOT IN ('frozen', 'exporting', 'exported', 'copying', 'ready') THEN
    RAISE EXCEPTION 'release % is % (exports need a frozen, unpublished release)', p_tag, r.state;
  END IF;
  -- Partitions are named by program slug or by component; a program slugged
  -- exactly like one of the release's field-level components would share the
  -- open component file with its private rows (program slugs carry no format
  -- constraint). Refuse such a release rather than guess (Codex on #600).
  -- Complete as written: dr_line_fits and dr_catalog_matches take their program
  -- slugs from these spectra and objects, so they cannot add a new one.
  IF EXISTS (SELECT 1 FROM jsonb_array_elements_text(r.components) c
             WHERE c.value LIKE '%/%'
               AND (EXISTS (SELECT 1 FROM dr_spectra s WHERE s.tag = p_tag AND s.program_slug = c.value)
                    OR EXISTS (SELECT 1 FROM dr_objects o WHERE o.tag = p_tag AND c.value = ANY (o.evidence_programs))
                    OR EXISTS (SELECT 1 FROM dr_manifest m WHERE m.tag = p_tag AND m.program_slug = c.value))) THEN
    RAISE EXCEPTION 'release % has a program slug equal to one of its component names; rename the program', p_tag;
  END IF;
  -- likewise 'public', the partition of the programs public at the freeze
  IF EXISTS (SELECT 1 FROM dr_spectra s WHERE s.tag = p_tag AND s.program_slug = 'public')
     OR EXISTS (SELECT 1 FROM dr_objects o WHERE o.tag = p_tag AND 'public' = ANY (o.evidence_programs))
     OR EXISTS (SELECT 1 FROM dr_manifest m WHERE m.tag = p_tag AND m.program_slug = 'public') THEN
    RAISE EXCEPTION 'release % has a program slug equal to ''public'' (the partition of the public programs); rename the program', p_tag;
  END IF;
  -- likewise 'page', the release page document's manifest component (P6b-3)
  IF EXISTS (SELECT 1 FROM dr_spectra s WHERE s.tag = p_tag AND s.program_slug = 'page')
     OR EXISTS (SELECT 1 FROM dr_objects o WHERE o.tag = p_tag AND 'page' = ANY (o.evidence_programs))
     OR EXISTS (SELECT 1 FROM dr_manifest m WHERE m.tag = p_tag AND m.program_slug = 'page') THEN
    RAISE EXCEPTION 'release % has a program slug equal to ''page'' (the page document''s component); rename the program', p_tag;
  END IF;
  INSERT INTO dr_exports (tag, stream, partition, storage_key, state)
  SELECT p_tag, p.stream, p.partition, p.storage_key, 'pending'
  FROM dr_export_partitions(p_tag) p
  ON CONFLICT (tag, stream, partition) DO NOTHING;
  GET DIAGNOSTICS n_new = ROW_COUNT;
  -- An empty release would seed an empty ledger and never become ready
  -- (dr_derive_state needs ledger rows), while the builder reported nothing
  -- remaining: refuse it outright (Codex on #600).
  IF NOT EXISTS (SELECT 1 FROM dr_exports e WHERE e.tag = p_tag) THEN
    RAISE EXCEPTION 'release % has nothing to export (the freeze captured no rows); purge it and freeze again', p_tag;
  END IF;
  SELECT count(*) FILTER (WHERE state <> 'ready'), count(*) INTO n_pending, n_total
  FROM dr_exports WHERE tag = p_tag;
  RETURN jsonb_build_object('tag', p_tag, 'new', n_new, 'pending', n_pending, 'total', n_total,
                            'state', dr_derive_state(p_tag));
END;
$$;

COMMENT ON FUNCTION public.dr_export_begin(text) IS 'Seed the export ledger of an unpublished data release from dr_export_partitions (idempotent: existing ledger rows are kept) and derive the release state (dr_derive_state). Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_export_begin(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_export_begin(text) TO authenticated, service_role;


CREATE OR REPLACE FUNCTION public.dr_export_mark(
  p_tag text,
  p_stream text,
  p_partition text,
  p_state text,
  p_sha256 text DEFAULT NULL,
  p_size_bytes bigint DEFAULT NULL,
  p_rows integer DEFAULT NULL,
  p_error text DEFAULT NULL,
  p_claim uuid DEFAULT NULL
)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  n_pending int; n_total int;
  v_release text;
  e dr_exports%ROWTYPE;
  v_claim uuid;
BEGIN
  PERFORM dr_require_admin();
  IF p_state NOT IN ('building', 'ready', 'failed', 'pending') THEN
    RAISE EXCEPTION 'invalid export state %', p_state;
  END IF;
  -- Lock order: the release row first, then the ledger row -- the same order
  -- as dr_bytes_mark and dr_derive_state, so concurrent builders and byte
  -- passes queue instead of deadlocking (Codex on #601).
  SELECT state INTO v_release FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF v_release IS NULL OR v_release NOT IN ('frozen', 'exporting', 'exported', 'copying', 'ready') THEN
    RAISE EXCEPTION 'release % is not exporting', p_tag;
  END IF;
  SELECT * INTO e FROM dr_exports x
   WHERE x.tag = p_tag AND x.stream = p_stream AND x.partition = p_partition
   FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'no ledger row for % % %', p_tag, p_stream, p_partition;
  END IF;

  IF p_state = 'building' THEN
    -- An atomic claim: refused while another run holds a fresh one, so two
    -- overlapping `dr export` runs never build the same file (Codex on #600).
    -- A claim older than the builder's ceiling is a dead run's and is taken over.
    IF e.state = 'building' AND e.claimed_at > now() - interval '10 minutes'
       AND e.claim_token IS DISTINCT FROM p_claim THEN
      RAISE EXCEPTION 'export file % % of % is being built by another run', p_stream, p_partition, p_tag
        USING ERRCODE = 'CF409';
    END IF;
    IF e.state = 'ready' THEN
      RAISE EXCEPTION 'export file % % of % is already ready', p_stream, p_partition, p_tag USING ERRCODE = 'CF409';
    END IF;
    v_claim := gen_random_uuid();
    UPDATE dr_exports
       SET state = 'building', claim_token = v_claim, claimed_at = now(),
           sha256 = NULL, size_bytes = NULL, rows = NULL, built_at = NULL, error = NULL
     WHERE tag = p_tag AND stream = p_stream AND partition = p_partition;
  ELSE
    -- A file is ready only if nothing invalidated it while it was being built:
    -- the byte pass (and dr_export_invalidate) send `building` rows back to
    -- pending, so a builder finishing a file from rows that changed under it is
    -- refused instead of publishing stale member rows (Codex on #601).
    IF p_state = 'ready' AND e.state IS DISTINCT FROM 'building' THEN
      RAISE EXCEPTION 'export file % % of % was invalidated while it was being built (or never started); rebuild it',
        p_stream, p_partition, p_tag;
    END IF;
    IF p_state = 'ready' AND (p_sha256 IS NULL OR p_sha256 !~ '^sha256:[0-9a-f]{64}$') THEN
      RAISE EXCEPTION 'a ready export file needs its sha256 (sha256:<64 hex>)';
    END IF;
    -- A builder's ready / failed mark must still hold the claim: a run that
    -- lost it (taken over, invalidated) never overwrites the newer state.
    IF p_claim IS NOT NULL AND (e.state IS DISTINCT FROM 'building' OR e.claim_token IS DISTINCT FROM p_claim) THEN
      IF p_state = 'failed' THEN
        RETURN jsonb_build_object('tag', p_tag, 'stale_claim', true, 'state', v_release);
      END IF;
      RAISE EXCEPTION 'export file % % of % is no longer claimed by this run; rebuild it', p_stream, p_partition, p_tag;
    END IF;
    UPDATE dr_exports
       SET state = p_state,
           -- a ready file lives under its build's key (content hash + claim);
           -- a ready mark always follows this row's building claim
           storage_key = CASE WHEN p_state = 'ready'
                              THEN dr_export_content_key(dr_export_key(p_tag, p_stream, p_partition), p_sha256,
                                                         COALESCE(p_claim, e.claim_token))
                              ELSE storage_key END,
           sha256 = CASE WHEN p_state = 'ready' THEN p_sha256 ELSE NULL END,
           size_bytes = CASE WHEN p_state = 'ready' THEN p_size_bytes ELSE NULL END,
           rows = CASE WHEN p_state = 'ready' THEN p_rows ELSE NULL END,
           built_at = CASE WHEN p_state = 'ready' THEN now() ELSE NULL END,
           error = CASE WHEN p_state = 'failed' THEN left(p_error, 2000) ELSE NULL END,
           claim_token = NULL, claimed_at = NULL
     WHERE tag = p_tag AND stream = p_stream AND partition = p_partition;
  END IF;
  SELECT count(*) FILTER (WHERE state <> 'ready'), count(*) INTO n_pending, n_total
  FROM dr_exports WHERE tag = p_tag;
  RETURN jsonb_build_object('tag', p_tag, 'pending', n_pending, 'total', n_total,
                            'claim', v_claim,
                            'base_key', dr_export_key(p_tag, p_stream, p_partition),
                            'state', dr_derive_state(p_tag));
END;
$$;

COMMENT ON FUNCTION public.dr_export_mark(text, text, text, text, text, bigint, integer, text, uuid) IS 'Record one export file of a data release: building is an atomic claim (returns a claim token; refused while another run holds a fresh claim), ready (sha256, size, rows; only from building) / failed (error) / pending; a builder passes its claim token so a run that lost the claim never overwrites newer state. Then derive the release state. Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_export_mark(text, text, text, text, text, bigint, integer, text, uuid) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_export_mark(text, text, text, text, text, bigint, integer, text, uuid) TO authenticated, service_role;

-- The builder's end-of-run answer, read in ONE snapshot: the release state
-- and how many ledger files are not ready (two PostgREST reads could straddle
-- a concurrent byte pass or exporter; Codex on #600).
CREATE OR REPLACE FUNCTION public.dr_export_status(p_tag text)
RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
BEGIN
  PERFORM dr_require_admin();
  RETURN (SELECT jsonb_build_object(
            'tag', r.tag, 'state', r.state,
            'remaining', (SELECT count(*) FROM dr_exports e WHERE e.tag = r.tag AND e.state <> 'ready'),
            'total', (SELECT count(*) FROM dr_exports e WHERE e.tag = r.tag))
          FROM dr_releases r WHERE r.tag = p_tag);
END;
$$;

COMMENT ON FUNCTION public.dr_export_status(text) IS 'A data release''s state and its not-ready export file count, from one snapshot (P4b builder). Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_export_status(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_export_status(text) TO authenticated, service_role;

-- Send ready export files back to pending so the next `dr export` rebuilds
-- them: the byte pass (P4c) calls it for the `manifest` partitions it changes
-- (archive_key / byte_state / stamped_hash are part of the member rows, so a
-- file built before the pass would keep pointing readers at the mutable live
-- keys). p_stream NULL invalidates every stream; p_partition NULL every
-- partition of the stream.
CREATE OR REPLACE FUNCTION public.dr_export_invalidate(
  p_tag text,
  p_stream text DEFAULT NULL,
  p_partition text DEFAULT NULL
)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  n int;
BEGIN
  PERFORM dr_require_admin();
  -- release row first, then ledger rows (the lock order every dr_* writer uses)
  IF (SELECT state FROM dr_releases WHERE tag = p_tag FOR UPDATE) NOT IN ('frozen', 'exporting', 'exported', 'copying', 'ready') THEN
    RAISE EXCEPTION 'release % is not in a build state', p_tag;
  END IF;
  UPDATE dr_exports
     SET state = 'pending', sha256 = NULL, size_bytes = NULL, rows = NULL, built_at = NULL, error = NULL,
         claim_token = NULL, claimed_at = NULL
   WHERE tag = p_tag AND state IN ('ready', 'building')
     AND (p_stream IS NULL OR stream = p_stream)
     AND (p_partition IS NULL OR partition = p_partition);
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN jsonb_build_object('tag', p_tag, 'invalidated', n, 'state', dr_derive_state(p_tag));
END;
$$;

COMMENT ON FUNCTION public.dr_export_invalidate(text, text, text) IS 'Send ready export files of a data release back to pending (a stream, a partition, or everything) so `dr export` rebuilds them; the byte pass uses it for the member partitions it changes. Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_export_invalidate(text, text, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_export_invalidate(text, text, text) TO authenticated, service_role;




-- =============================================================================
-- Data releases: byte pass
-- =============================================================================
-- `campfire dr archive` makes every member's bytes exist under archive/: NIRSpec
-- FITS finals (nirspec_spec, nirspec_lines) are downloaded, stamped (CMPFRDR in
-- the primary header) and uploaded to archive/<sha256 of the stamped bytes>/
-- <relpath>; sidecars and mosaics are copied server-side, unstamped, to
-- archive/<content_hash>/<relpath>. One archive object per science hash
-- (D-P4-2): a FITS another release already stamped with the same science hash is
-- reused (first DR wins the stamp), and an unstamped object already archived
-- with the same content hash (retain-on-supersede, an earlier release) is
-- reused as it is. The pass runs on the admin machine with object-store
-- credentials; these RPCs hand it its work and record its results.
--
--   dr_bytes_pending(tag, after, limit, include_failed, prefix)
--       one keyset page of members still to do, each with where its frozen
--       bytes are now (source_key: the live key while the live row still holds
--       the frozen content hash, else the retained archive copy, else NULL =
--       the bytes are gone), an existing archive object to reuse, and the
--       registry metadata the archive row needs;
--   dr_bytes_mark(tag, results, claim)
--       a batch of outcomes (copied / stamped / failed / pending): member byte
--       states, the archive registry rows for newly created objects, one
--       `archive` deploy event per batch, the touched member partitions' export
--       files back to pending, and the derived release state, once per batch
--       (dr_derive_state counts every member of the tag);
--   dr_bytes_summary(tag)   counts and bytes per byte_state (progress / status).

-- The archive pool a release member's copy belongs to: 'public' (the prefix
-- public/, the only one served signed out) for a file public at the freeze,
-- 'archive' for everything else. Public at the freeze: a file of a program
-- whose every frozen spectrum is public (dr_public_programs), or a file with
-- no program (a field's mosaics and plots; imaging has no proprietary gate).
CREATE OR REPLACE FUNCTION public.dr_member_pool(p_program_slug text, p_public_programs text[])
RETURNS text
LANGUAGE sql IMMUTABLE
SET search_path = public, pg_temp
AS $$
  SELECT CASE WHEN p_program_slug IS NULL OR p_program_slug = ANY (p_public_programs) THEN 'public' ELSE 'archive' END;
$$;

COMMENT ON FUNCTION public.dr_member_pool(text, text[]) IS 'The archive pool (public / archive) of a release member, from its program and the programs public at the freeze. The byte pass writes there and dr_bytes_mark enforces it.';

REVOKE ALL ON FUNCTION public.dr_member_pool(text, text[]) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.dr_member_pool(text, text[]) TO service_role;


DROP FUNCTION IF EXISTS public.dr_bytes_pending(text, text, integer, boolean, text);
CREATE OR REPLACE FUNCTION public.dr_bytes_pending(
  p_tag text,
  p_after text DEFAULT NULL,
  p_limit integer DEFAULT 500,
  p_include_failed boolean DEFAULT false,
  p_prefix text DEFAULT NULL
)
RETURNS TABLE (
  storage_key text, product_type text, component text, program_slug text, field text,
  spectrum_name text, backend text, bucket text, content_hash text, science_hash text,
  size_bytes bigint, byte_state text,
  source_key text, source_root text, source_stored_size bigint,
  reuse_archive_key text, reuse_stamped_hash text, reuse_size_bytes bigint, reuse_candidates jsonb,
  registry jsonb,
  target_collected_at timestamptz,
  page_at timestamptz,
  known_delivered_hash text,
  pool text
)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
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
$$;

COMMENT ON FUNCTION public.dr_bytes_pending(text, text, integer, boolean, text) IS 'One keyset page (by storage_key, at most 2000) of a data release''s members still to archive (P4c): pending, plus failed when asked, optionally under one key prefix; per member the source of its frozen bytes (the live key while it still holds them, else the retained archive copy, else NULL), a stamped archive object of the same science from another PUBLISHED (or withdrawn) release to reuse (D-P4-6), the registry metadata for the archive row, the tombstone of its copy target if a collection deleted that key lately (target_collected_at, P4e) and page_at, the server time the page was handed out, which the pass carries into its outcomes so dr_bytes_mark can refuse one whose key a collection deleted after. Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_bytes_pending(text, text, integer, boolean, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_bytes_pending(text, text, integer, boolean, text) TO authenticated, service_role;


CREATE OR REPLACE FUNCTION public.dr_archive_claim(p_tag text, p_claim uuid DEFAULT NULL)
RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  r dr_releases%ROWTYPE;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF p_claim IS NOT NULL THEN
    -- a heartbeat: refresh our own claim, which nobody has taken over
    IF r.archive_claim IS DISTINCT FROM p_claim THEN
      RAISE EXCEPTION 'the archive claim on % is not held by this run (another `campfire dr archive` took it over)', p_tag;
    END IF;
  ELSIF r.state NOT IN ('frozen', 'exporting', 'exported', 'copying', 'ready') THEN
    -- the byte pass needs a frozen, unpublished release that no purge has claimed (P4e)
    RAISE EXCEPTION 'release % is % (the byte pass needs a frozen, unpublished release)', p_tag, r.state;
  ELSIF r.archive_claim IS NOT NULL AND r.archive_claimed_at > now() - interval '10 minutes' THEN
    RAISE EXCEPTION 'release % is being archived by another run (claimed %, refreshed %); wait for it to finish',
      p_tag, r.archive_claim, r.archive_claimed_at;
  END IF;
  UPDATE dr_releases
     SET archive_claim = COALESCE(p_claim, gen_random_uuid()), archive_claimed_at = now()
   WHERE tag = p_tag
  RETURNING archive_claim INTO p_claim;
  RETURN p_claim;
END;
$$;

COMMENT ON FUNCTION public.dr_archive_claim(text, uuid) IS 'Take (p_claim NULL) or refresh (p_claim = the run''s claim) the one `campfire dr archive` run of a data release (P4c). Taking refuses while another claim was refreshed in the last 10 minutes; refreshing refuses a claim another run took over. Returns the claim. Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_archive_claim(text, uuid) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_archive_claim(text, uuid) TO authenticated, service_role;


CREATE OR REPLACE FUNCTION public.dr_archive_release(p_tag text, p_claim uuid)
RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  n int;
BEGIN
  PERFORM dr_require_admin();
  UPDATE dr_releases SET archive_claim = NULL, archive_claimed_at = NULL
   WHERE tag = p_tag AND archive_claim = p_claim;
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n > 0;
END;
$$;

COMMENT ON FUNCTION public.dr_archive_release(text, uuid) IS 'Release a `campfire dr archive` run''s claim on a data release (P4c); false when the claim is no longer this run''s. Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_archive_release(text, uuid) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_archive_release(text, uuid) TO authenticated, service_role;


CREATE OR REPLACE FUNCTION public.dr_bytes_mark(p_tag text, p_results jsonb, p_claim uuid)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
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
$$;

COMMENT ON FUNCTION public.dr_bytes_mark(text, jsonb, uuid) IS 'Record a batch (at most 2000) of data-release byte-pass outcomes (P4c): [{storage_key, state copied|stamped|failed|pending, archive_key, stamped_hash, error, registry}]; inserts the archive registry row for each newly created object (registry given), refuses a copied/stamped member whose archive object is not registered, sends the touched member partitions'' export files back to pending, logs one archive deploy event and derives the release state once. Only the run holding the release''s archive claim (dr_archive_claim) may mark; each call refreshes it. Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_bytes_mark(text, jsonb, uuid) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_bytes_mark(text, jsonb, uuid) TO authenticated, service_role;


CREATE OR REPLACE FUNCTION public.dr_bytes_summary(p_tag text)
RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  out jsonb;
BEGIN
  PERFORM dr_require_admin();
  IF NOT EXISTS (SELECT 1 FROM dr_releases r WHERE r.tag = p_tag) THEN
    RAISE EXCEPTION 'no release %', p_tag;
  END IF;
  SELECT jsonb_build_object(
    'tag', p_tag,
    'state', (SELECT state FROM dr_releases WHERE tag = p_tag),
    'manifest', count(*),
    'by_state', (SELECT COALESCE(jsonb_object_agg(s.byte_state, jsonb_build_object('count', s.n, 'bytes', s.b)), '{}'::jsonb)
                 FROM (SELECT byte_state, count(*) AS n, COALESCE(sum(size_bytes), 0) AS b
                       FROM dr_manifest WHERE tag = p_tag AND component <> 'page' GROUP BY byte_state) s),
    'pending_bytes', COALESCE(sum(size_bytes) FILTER (WHERE byte_state IN ('pending', 'failed')), 0),
    'failed_sample', (SELECT COALESCE(jsonb_agg(jsonb_build_object('storage_key', f.storage_key, 'error', f.byte_error)), '[]'::jsonb)
                      FROM (SELECT storage_key, byte_error FROM dr_manifest
                            WHERE tag = p_tag AND byte_state = 'failed' ORDER BY storage_key LIMIT 10) f))
  INTO out
  -- the page document's assets (component 'page') are outside the byte pass
  FROM dr_manifest WHERE tag = p_tag AND component <> 'page';
  RETURN out;
END;
$$;

COMMENT ON FUNCTION public.dr_bytes_summary(text) IS 'Byte-pass progress of a data release (P4c): members per byte_state with their bytes, the bytes still pending, a sample of failures. Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_bytes_summary(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_bytes_summary(text) TO authenticated, service_role;


-- =============================================================================
-- Retain-on-supersede: which hashes a deploy must copy before overwriting
-- =============================================================================
-- The archive holds exactly the files that releases reference. Before a deploy
-- overwrites a live object, the gate (web/lib/server/retain.ts on the presign
-- route, campfire.deploy.retain on the direct path) asks here whether the
-- object's current bytes are named by a release that has not archived them
-- yet: a dr_manifest row with that content_hash whose byte pass has not
-- reached it (pending, or failed because the bytes were gone last time). Such
-- an object is copied to archive/<hash>/<relpath> first; every other overwrite
-- proceeds as it always did, and nothing else is ever retained. A published
-- release's members are all copied or stamped (publish requires ready), so the
-- set is non-empty only between a freeze and the end of its dr archive.
CREATE OR REPLACE FUNCTION public.retain_required_hashes(p_hashes text[])
RETURNS text[]
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
BEGIN
  PERFORM dr_require_admin();
  IF p_hashes IS NULL OR cardinality(p_hashes) = 0 THEN
    RETURN '{}'::text[];
  END IF;
  IF cardinality(p_hashes) > 2000 THEN
    RAISE EXCEPTION 'retain_required_hashes: at most 2000 hashes per call (got %)', cardinality(p_hashes);
  END IF;
  RETURN COALESCE((
    SELECT array_agg(DISTINCT m.content_hash ORDER BY m.content_hash)
    FROM dr_manifest m
    WHERE m.content_hash = ANY (p_hashes)
      -- the explicit list matches idx_dr_manifest_unarchived_hash's predicate
      AND m.byte_state IN ('pending', 'failed')
  ), '{}'::text[]);
END;
$$;

COMMENT ON FUNCTION public.retain_required_hashes(text[]) IS 'Retain-on-supersede (P4e, D-P2-4): of the given content hashes, those a data release has frozen (dr_manifest) and its byte pass has not archived yet (byte_state pending or failed). A deploy copies a live object with such a hash into the archive before overwriting it; every other overwrite needs no copy. Admin or service_role.';

REVOKE ALL ON FUNCTION public.retain_required_hashes(text[]) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.retain_required_hashes(text[]) TO authenticated, service_role;


-- =============================================================================
-- Data releases: publish, withdraw, diff, removal references (P4d)
-- =============================================================================
--   dr_publish(tag, doi, known_issues)
--       ready -> published (or withdrawn -> published again): the policies gate
--       every dr_* read on `published` (dr_visible_tags), so this one flip is
--       what makes a release visible to its programs' readers. The state is
--       re-derived first, so a release whose bytes or files regressed since it
--       read `ready` is refused;
--   dr_withdraw(tag, reason, affects, replaced_by)
--       published -> withdrawn: the row hidden from everyone but admins (its
--       page shows dr_release_notice instead), every row and archive object
--       kept (a DR is never deleted once published);
--   dr_diff(tag, limit)
--       what changed in live since the freeze: spectra whose science (bytes)
--       changed, that left the published set, or that are new; objects whose
--       name, redshift or quality changed or that left the active set; review
--       contradictions raised (or cleared) since the freeze;
--   dr_observation_references(observation)
--       the releases that froze spectra of an observation, with how many of
--       those members still lack archived bytes -- what `deploy remove` (and the
--       grating-delete procedure) consult before deleting live rows and bytes.

-- ---------------------------------------------------------------------------
-- Publishing as a resumable sequence tied to one DOI (dr_deposits).
--   reserve   dr_deposit_begin, then dr_deposit_set(step reserved) with the
--             draft's id and DOI: the release row gets the DOI
--   build     the bundle is built with the DOI and the planned date inside;
--             dr_deposit_set(step built) records its sha256
--   check     dr_publish_checks_set records the gate's checks for that bundle
--   review    the owner approves the record's metadata;
--             dr_deposit_set(step reviewed, record_metadata) saves it
--   deposit   the bundle is uploaded and the record published;
--             dr_deposit_set(step deposited / record_published)
--   activate  dr_publish (the gate reads this record)
-- Every write names facts, not intentions, and an identity (the draft, the
-- DOI) is written once: a re-run reads the record and goes on from the first
-- step that is not done. `campfire dr publish` is the client.
-- ---------------------------------------------------------------------------

-- Start (or read) the publish record of a release. p_provider: zenodo, or
-- none for a release published without a DOI. Returns the record with the
-- collection's series and the umbrella record of the same site.
CREATE OR REPLACE FUNCTION public.dr_deposit_begin(p_tag text, p_provider text, p_sandbox boolean DEFAULT false,
                                                   p_planned_published_at timestamptz DEFAULT NULL)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  r dr_releases%ROWTYPE;
  d dr_deposits%ROWTYPE;
  v_collection text;
  v_sandbox boolean := COALESCE(p_sandbox, false) AND p_provider = 'zenodo';
BEGIN
  PERFORM dr_require_admin();
  IF p_provider IS NULL OR p_provider NOT IN ('zenodo', 'none') THEN
    RAISE EXCEPTION 'p_provider is zenodo or none';
  END IF;
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.state NOT IN ('frozen', 'exporting', 'exported', 'copying', 'ready') THEN
    RAISE EXCEPTION 'release % is %; its publication starts once it is frozen and before it is published', p_tag, r.state;
  END IF;
  v_collection := CASE r.scope WHEN 'nirspec' THEN 'spectroscopy' WHEN 'imaging' THEN 'imaging/' || r.field END;
  IF v_collection IS NULL THEN
    RAISE EXCEPTION 'release % has no scope (it predates the one-scope rule) and belongs to no collection', p_tag;
  END IF;
  -- One release of a collection is deposited at a time: the next version is
  -- made from the series' latest PUBLISHED record, so a release that started
  -- while another's record is still a draft would begin a second series.
  IF p_provider = 'zenodo' AND EXISTS (
       SELECT 1 FROM dr_deposits o
        WHERE o.tag <> p_tag AND o.collection = v_collection AND o.sandbox = v_sandbox AND o.provider = 'zenodo'
          AND o.deposition_id IS NOT NULL AND o.record_published_at IS NULL)
     AND NOT EXISTS (SELECT 1 FROM dr_deposits m WHERE m.tag = p_tag AND m.deposition_id IS NOT NULL) THEN
    RAISE EXCEPTION 'the % series is in the middle of the publication of %; finish it (`campfire dr publish`) or discard its record first',
      v_collection,
      (SELECT string_agg(o.tag, ', ') FROM dr_deposits o
        WHERE o.tag <> p_tag AND o.collection = v_collection AND o.sandbox = v_sandbox AND o.provider = 'zenodo'
          AND o.deposition_id IS NOT NULL AND o.record_published_at IS NULL);
  END IF;
  SELECT * INTO d FROM dr_deposits WHERE tag = p_tag FOR UPDATE;
  IF FOUND THEN
    IF d.provider <> p_provider OR d.sandbox <> v_sandbox THEN
      IF d.deposition_id IS NOT NULL OR d.doi IS NOT NULL THEN
        RAISE EXCEPTION 'release % already has a % deposit (%); a release keeps one DOI. `campfire dr deposit discard %` drops an unpublished one first',
          p_tag, CASE WHEN d.sandbox THEN 'sandbox' ELSE d.provider END, COALESCE(d.doi, d.deposition_id), p_tag;
      END IF;
      UPDATE dr_deposits SET provider = p_provider, sandbox = v_sandbox, updated_at = now() WHERE tag = p_tag
      RETURNING * INTO d;
    END IF;
  ELSE
    INSERT INTO dr_deposits (tag, provider, sandbox, collection, planned_published_at, created_by)
    VALUES (p_tag, p_provider, v_sandbox, v_collection,
            date_trunc('second', COALESCE(p_planned_published_at, now())), auth.uid())
    RETURNING * INTO d;
  END IF;
  RETURN to_jsonb(d) || jsonb_build_object(
    'series', (SELECT to_jsonb(x) FROM dr_deposit_series x WHERE x.collection = d.collection AND x.sandbox = d.sandbox),
    'umbrella', (SELECT to_jsonb(x) FROM dr_deposit_series x WHERE x.collection = 'umbrella' AND x.sandbox = d.sandbox));
END;
$$;

COMMENT ON FUNCTION public.dr_deposit_begin(text, text, boolean, timestamptz) IS 'Start, or read, the publish record of a data release (dr_deposits): provider zenodo (p_sandbox: a rehearsal) or none (published without a DOI). The provider of a record with a draft or a DOI is not changed. Returns the record with its collection''s version series and the umbrella record. Admin only.';

REVOKE ALL ON FUNCTION public.dr_deposit_begin(text, text, boolean, timestamptz) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_deposit_begin(text, text, boolean, timestamptz) TO authenticated, service_role;


-- Record what a step of the publication established. p_patch keys:
-- deposition_id, doi, concept_recid, concept_doi, record_url (written once:
-- a different value is refused, never overwritten), bundle_sha256,
-- files_sha256, planned_published_at (free until the bundle is deposited),
-- record_metadata (the record's metadata as approved: with the step
-- reviewed before the deposit, or metadata_updated once the record is
-- published, also after the release is), and step: reserved | built |
-- reviewed | deposited | record_published | metadata_updated. A bundle built
-- again with other bytes takes its review back.
CREATE OR REPLACE FUNCTION public.dr_deposit_set(p_tag text, p_patch jsonb)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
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
                                 'bundle_sha256', 'files_sha256', 'planned_published_at', 'record_metadata', 'step',
                                 'withdrawal')) THEN
    RAISE EXCEPTION 'unknown key in p_patch';
  END IF;
  IF v_step IS NOT NULL AND v_step NOT IN ('reserved', 'built', 'reviewed', 'deposited', 'record_published',
                                           'metadata_updated', 'withdrawal_marked', 'withdrawal_unmarked') THEN
    RAISE EXCEPTION 'unknown step %', v_step;
  END IF;
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  SELECT * INTO d FROM dr_deposits WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'release % has no publish record (dr_deposit_begin)', p_tag; END IF;
  -- once the release is published only the record's words change (a
  -- published record's metadata stays editable; its files and DOI do not),
  -- among them the marking of a withdrawal
  IF d.activated_at IS NOT NULL
     AND (v_step IS NULL OR v_step NOT IN ('metadata_updated', 'withdrawal_marked', 'withdrawal_unmarked')
          OR EXISTS (SELECT 1 FROM jsonb_object_keys(p_patch) x(key)
                     WHERE x.key NOT IN ('record_metadata', 'step', 'withdrawal'))) THEN
    RAISE EXCEPTION 'release % is published; its publish record is closed', p_tag;
  END IF;
  -- the marking is sent with the record's metadata as it is, never with new words
  IF v_step IN ('withdrawal_marked', 'withdrawal_unmarked') THEN
    IF p_patch ? 'record_metadata' THEN
      RAISE EXCEPTION 'the step % names no record_metadata', v_step;
    END IF;
    IF d.provider <> 'zenodo' OR d.record_published_at IS NULL THEN
      RAISE EXCEPTION 'release % has no published DOI record to mark', p_tag;
    END IF;
    IF v_step = 'withdrawal_marked' AND r.state <> 'withdrawn' THEN
      RAISE EXCEPTION 'release % is %; only the record of a withdrawn release is marked withdrawn', p_tag, r.state;
    END IF;
    IF v_step = 'withdrawal_unmarked' AND r.state = 'withdrawn' THEN
      RAISE EXCEPTION 'release % is withdrawn; its record keeps the marking until it is published again', p_tag;
    END IF;
  END IF;
  -- `withdrawal`: what the record was sent saying of the withdrawal (date,
  -- reason, replacement). Kept beside the mark, so that a record whose words
  -- are out of date (a corrected reason, a replacement since published) is
  -- told from one that is current, without losing that it is marked.
  IF p_patch ? 'withdrawal' THEN
    IF jsonb_typeof(p_patch->'withdrawal') <> 'object' THEN
      RAISE EXCEPTION 'withdrawal must be an object (what the record states of it)';
    END IF;
    IF v_step IS NULL OR v_step NOT IN ('withdrawal_marked', 'metadata_updated') OR r.state <> 'withdrawn' THEN
      RAISE EXCEPTION 'withdrawal goes with the record of a withdrawn release (step withdrawal_marked or metadata_updated)';
    END IF;
  END IF;
  IF v_step = 'withdrawal_marked' AND NOT p_patch ? 'withdrawal' THEN
    RAISE EXCEPTION 'the step withdrawal_marked names what the record states (withdrawal)';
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
         -- the metadata a step sends carries the marking exactly while the release is withdrawn
         withdrawal_marked_at = CASE WHEN v_step = 'withdrawal_marked' THEN now()
                                     WHEN v_step = 'withdrawal_unmarked' THEN NULL
                                     -- an edit of the words sent with the marking says so (`withdrawal`);
                                     -- one sent without it left the record unmarked
                                     WHEN v_step = 'metadata_updated' AND r.state = 'withdrawn' AND p_patch ? 'withdrawal'
                                       THEN COALESCE(x.withdrawal_marked_at, now())
                                     WHEN v_step = 'metadata_updated' THEN NULL
                                     ELSE x.withdrawal_marked_at END,
         withdrawal_sent = CASE WHEN v_step = 'withdrawal_unmarked' THEN NULL
                                WHEN v_step = 'metadata_updated' AND NOT p_patch ? 'withdrawal' THEN NULL
                                WHEN p_patch ? 'withdrawal' THEN p_patch->'withdrawal'
                                ELSE x.withdrawal_sent END,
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
$$;

COMMENT ON FUNCTION public.dr_deposit_set(text, jsonb) IS 'Record what a step of a release''s publication established (dr_deposits): the draft and its DOI (reserved), the bundle built with them (built), the record''s metadata as approved (reviewed), the upload (deposited), the published record with its concept DOI (record_published), an edit of the published record''s metadata (metadata_updated, also after publication), and the record marked withdrawn or no longer (withdrawal_marked / withdrawal_unmarked, after publication; withdrawal_marked_at). Identities are written once and a different value is refused; the bundle and its date are fixed once deposited; the deposit follows the review; the release row gets the DOIs; a published record becomes the latest of its series. Admin only.';

REVOKE ALL ON FUNCTION public.dr_deposit_set(text, jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_deposit_set(text, jsonb) TO authenticated, service_role;


-- The results of the publish gate's checks for the release's current bundle:
-- {<check>: {"ok": bool, "detail": text}}. dr_publish reads them.
CREATE OR REPLACE FUNCTION public.dr_publish_checks_set(p_tag text, p_checks jsonb, p_bundle_sha256 text DEFAULT NULL)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  r dr_releases%ROWTYPE;
  d dr_deposits%ROWTYPE;
  v_passed boolean;
BEGIN
  PERFORM dr_require_admin();
  IF p_checks IS NULL OR jsonb_typeof(p_checks) <> 'object' OR p_checks = '{}'::jsonb THEN
    RAISE EXCEPTION 'p_checks must be an object {<check>: {ok, detail}} with at least one check';
  END IF;
  IF EXISTS (SELECT 1 FROM jsonb_each(p_checks) c
             WHERE jsonb_typeof(c.value) <> 'object' OR jsonb_typeof(c.value->'ok') IS DISTINCT FROM 'boolean') THEN
    RAISE EXCEPTION 'every check is an object with a boolean ok';
  END IF;
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  SELECT * INTO d FROM dr_deposits WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'release % has no publish record (dr_deposit_begin)', p_tag; END IF;
  IF d.activated_at IS NOT NULL THEN
    RAISE EXCEPTION 'release % is published; its publish record is closed', p_tag;
  END IF;
  IF p_bundle_sha256 IS DISTINCT FROM (r.bundle->>'sha256') THEN
    RAISE EXCEPTION 'the checks describe bundle %, the release has %',
      COALESCE(p_bundle_sha256, 'none'), COALESCE(r.bundle->>'sha256', 'none');
  END IF;
  SELECT bool_and((c.value->>'ok')::boolean) INTO v_passed FROM jsonb_each(p_checks) c;
  UPDATE dr_deposits
     SET checks = p_checks, checks_passed = v_passed, checks_bundle_sha256 = p_bundle_sha256,
         checked_at = now(), updated_at = now()
   WHERE tag = p_tag
  RETURNING * INTO d;
  RETURN to_jsonb(d);
END;
$$;

COMMENT ON FUNCTION public.dr_publish_checks_set(text, jsonb, text) IS 'Record the results of the publish checks of a data release for its current bundle ({<check>: {ok, detail}}; p_bundle_sha256 must be the release''s bundle). dr_publish refuses a release whose checks are missing, failed, or older than its freeze or bundle. Admin only.';

REVOKE ALL ON FUNCTION public.dr_publish_checks_set(text, jsonb, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_publish_checks_set(text, jsonb, text) TO authenticated, service_role;


-- Drop the publish record of a release whose DOI record was never published
-- (the draft was discarded, or the release is to be deposited elsewhere).
CREATE OR REPLACE FUNCTION public.dr_deposit_discard(p_tag text)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  d dr_deposits%ROWTYPE;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO d FROM dr_deposits WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RETURN jsonb_build_object('tag', p_tag, 'discarded', false); END IF;
  IF d.record_published_at IS NOT NULL OR d.activated_at IS NOT NULL THEN
    RAISE EXCEPTION 'the DOI record of % is published (%); a published record is never discarded', p_tag, COALESCE(d.doi, '');
  END IF;
  DELETE FROM dr_deposits WHERE tag = p_tag;
  UPDATE dr_releases SET doi = NULL, doi_rehearsal = false, concept_doi = NULL, updated_at = now()
   WHERE tag = p_tag AND d.doi IS NOT NULL AND doi = d.doi AND state NOT IN ('published', 'retired', 'withdrawn');
  RETURN jsonb_build_object('tag', p_tag, 'discarded', true, 'deposition_id', d.deposition_id, 'doi', d.doi,
                            'sandbox', d.sandbox, 'provider', d.provider);
END;
$$;

COMMENT ON FUNCTION public.dr_deposit_discard(text) IS 'Drop the publish record of a data release whose DOI record is not published, and take its reserved DOI off the release. Refused once the record is published. Returns what was dropped (the caller discards the draft at the provider). Admin only.';

REVOKE ALL ON FUNCTION public.dr_deposit_discard(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_deposit_discard(text) TO authenticated, service_role;


-- Record a version series that is not made by publishing a release: the
-- umbrella record every release is part of.
CREATE OR REPLACE FUNCTION public.dr_deposit_series_set(p_collection text, p_sandbox boolean, p_patch jsonb)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  x dr_deposit_series%ROWTYPE;
  v_doi text := NULLIF(btrim(p_patch->>'latest_doi'), '');
BEGIN
  PERFORM dr_require_admin();
  IF p_patch IS NULL OR jsonb_typeof(p_patch) <> 'object' THEN
    RAISE EXCEPTION 'p_patch must be an object';
  END IF;
  IF v_doi IS NOT NULL AND COALESCE(p_sandbox, false) <> (v_doi LIKE '10.5072/%') THEN
    RAISE EXCEPTION '% does not belong to the % site (a sandbox DOI has the prefix 10.5072)', v_doi,
      CASE WHEN p_sandbox THEN 'sandbox' ELSE 'real' END;
  END IF;
  SELECT * INTO x FROM dr_deposit_series WHERE collection = p_collection AND sandbox = COALESCE(p_sandbox, false) FOR UPDATE;
  IF FOUND AND x.concept_recid IS NOT NULL AND NULLIF(btrim(p_patch->>'concept_recid'), '') IS NOT NULL
     AND x.concept_recid <> btrim(p_patch->>'concept_recid') THEN
    RAISE EXCEPTION 'the series % already exists (concept record %); a collection has one series', p_collection, x.concept_recid;
  END IF;
  INSERT INTO dr_deposit_series (collection, sandbox, concept_doi, concept_recid, latest_record_id, latest_doi, latest_tag)
  VALUES (p_collection, COALESCE(p_sandbox, false), NULLIF(btrim(p_patch->>'concept_doi'), ''),
          NULLIF(btrim(p_patch->>'concept_recid'), ''), NULLIF(btrim(p_patch->>'latest_record_id'), ''), v_doi,
          NULLIF(btrim(p_patch->>'latest_tag'), ''))
  ON CONFLICT (collection, sandbox) DO UPDATE
    SET concept_doi = COALESCE(EXCLUDED.concept_doi, dr_deposit_series.concept_doi),
        concept_recid = COALESCE(EXCLUDED.concept_recid, dr_deposit_series.concept_recid),
        latest_record_id = COALESCE(EXCLUDED.latest_record_id, dr_deposit_series.latest_record_id),
        latest_doi = COALESCE(EXCLUDED.latest_doi, dr_deposit_series.latest_doi),
        latest_tag = COALESCE(EXCLUDED.latest_tag, dr_deposit_series.latest_tag),
        updated_at = now()
  RETURNING * INTO x;
  RETURN to_jsonb(x);
END;
$$;

COMMENT ON FUNCTION public.dr_deposit_series_set(text, boolean, jsonb) IS 'Record a version series on the DOI provider that no release publication makes: the umbrella record. A collection keeps one series (a different concept record is refused). Admin only.';

REVOKE ALL ON FUNCTION public.dr_deposit_series_set(text, boolean, jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_deposit_series_set(text, boolean, jsonb) TO authenticated, service_role;


-- Set or correct the DOI of a release that is already out, without
-- withdrawing it (a release published without one gets its DOI later; a
-- mistyped one is corrected). A deposited release's DOI is its record's.
CREATE OR REPLACE FUNCTION public.dr_doi_set(p_tag text, p_doi text, p_concept_doi text DEFAULT NULL)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  r dr_releases%ROWTYPE;
  d dr_deposits%ROWTYPE;
  v_doi text := NULLIF(btrim(p_doi), '');
  v_concept text := NULLIF(btrim(p_concept_doi), '');
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.state NOT IN ('published', 'retired', 'withdrawn') THEN
    RAISE EXCEPTION 'release % is %; before publication its DOI comes from `campfire dr publish`', p_tag, r.state;
  END IF;
  IF v_doi IS NOT NULL AND v_doi !~ '^10\.[0-9]{4,9}/\S+$' THEN
    RAISE EXCEPTION 'not a DOI: % (expected 10.<registrant>/<suffix>)', v_doi;
  END IF;
  IF v_concept IS NOT NULL AND v_concept !~ '^10\.[0-9]{4,9}/\S+$' THEN
    RAISE EXCEPTION 'not a DOI: % (expected 10.<registrant>/<suffix>)', v_concept;
  END IF;
  SELECT * INTO d FROM dr_deposits WHERE tag = p_tag;
  IF FOUND AND d.provider = 'zenodo' AND d.doi IS NOT NULL AND v_doi IS DISTINCT FROM d.doi THEN
    RAISE EXCEPTION 'release % is deposited as %; its DOI is its record''s', p_tag, d.doi;
  END IF;
  UPDATE dr_releases
     SET doi = v_doi, doi_rehearsal = COALESCE(v_doi LIKE '10.5072/%', false),
         concept_doi = CASE WHEN v_doi IS NULL THEN NULL ELSE COALESCE(v_concept, concept_doi) END,
         updated_at = now()
   WHERE tag = p_tag;
  INSERT INTO deploy_events (actor, action, affected_count, metadata)
  VALUES (auth.uid(), 'publish_dr', 0,
          jsonb_build_object('dr_tag', p_tag, 'change', 'doi', 'doi_before', r.doi, 'doi', v_doi,
                             'concept_doi', v_concept));
  RETURN (SELECT to_jsonb(x) - 'snapshot_xmin' FROM dr_releases x WHERE x.tag = p_tag);
END;
$$;

COMMENT ON FUNCTION public.dr_doi_set(text, text, text) IS 'Set, correct or clear the DOI (and concept DOI) of a published, retired or withdrawn data release without withdrawing it; recorded as a publish_dr event with change = doi. A release deposited through dr_deposits keeps its record''s DOI. Admin only.';

REVOKE ALL ON FUNCTION public.dr_doi_set(text, text, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_doi_set(text, text, text) TO authenticated, service_role;


CREATE OR REPLACE FUNCTION public.dr_publish(p_tag text, p_doi text DEFAULT NULL, p_known_issues text DEFAULT NULL, p_rehearsal boolean DEFAULT false)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  r dr_releases%ROWTYPE;
  dep dr_deposits%ROWTYPE;
  v_state text;
  v_when timestamptz := now();
  v_doi text;
  v_failed text;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF p_doi IS NOT NULL AND p_doi !~ '^10\.[0-9]{4,9}/\S+$' THEN
    RAISE EXCEPTION 'not a DOI: % (expected 10.<registrant>/<suffix>)', p_doi;
  END IF;
  IF r.state = 'published' THEN
    RAISE EXCEPTION 'release % is already published', p_tag;
  END IF;
  IF r.state = 'retired' THEN
    RAISE EXCEPTION 'release % is retired; its files are deleted and it is never published again', p_tag;
  END IF;
  -- Serialized with begin_deploy_scope (same lock): a deploy or a removal
  -- holding a live lease may be deleting or replacing what this release
  -- names, and a removal checks the releases only after taking its lease.
  -- Either the removal sees `published` and refuses, or this sees the lease
  -- (Codex on #602).
  PERFORM pg_advisory_xact_lock(hashtext('campfire.dr_freeze'));
  -- Lock the covered scopes' lease rows BEFORE classifying them: a resuming
  -- removal's heartbeat (which does not take the advisory lock) would
  -- otherwise refresh a lease between the live check below and the stale
  -- bump, and keep deleting after the publish. With the row locked its
  -- heartbeat waits, then re-checks its version against the bumped row and
  -- fails (Codex on #602).
  PERFORM 1 FROM deploy_scope_state d
   WHERE d.in_progress_since IS NOT NULL
     AND ((d.scope_type = 'observation'
           AND d.scope_key IN (SELECT DISTINCT s.observation FROM dr_spectra s WHERE s.tag = p_tag))
       OR (d.scope_type = 'field'
           AND d.scope_key IN (SELECT DISTINCT m.field FROM dr_manifest m WHERE m.tag = p_tag AND m.field IS NOT NULL)))
     FOR UPDATE;
  -- only leases on scopes this release covers matter: an unrelated upload
  -- elsewhere cannot touch what the release names (Codex on #602)
  IF EXISTS (SELECT 1 FROM deploy_scope_state d
              WHERE d.in_progress_since IS NOT NULL
                AND COALESCE(d.heartbeat_at, d.in_progress_since) >= now() - deploy_lease_ttl()
                AND ((d.scope_type = 'observation'
                      AND d.scope_key IN (SELECT DISTINCT s.observation FROM dr_spectra s WHERE s.tag = p_tag))
                  OR (d.scope_type = 'field'
                      AND d.scope_key IN (SELECT DISTINCT m.field FROM dr_manifest m WHERE m.tag = p_tag AND m.field IS NOT NULL)
                         ))) THEN
    RAISE EXCEPTION 'a deploy or removal is in progress on a scope % covers (live deploy lease); publish it when that has finished', p_tag;
  END IF;
  -- A STALE lease on a scope this release covers belongs to a process that
  -- stopped heartbeating and could resume: bump its version (the ownership
  -- token heartbeat / claim check) and clear it, so a resumed removal fails its
  -- next lease check instead of deleting what is now published (Codex on #602).
  UPDATE deploy_scope_state d
     SET version = d.version + 1, in_progress_since = NULL, in_progress_by = NULL,
         in_progress_host = NULL, heartbeat_at = NULL, updated_at = now()
   WHERE d.in_progress_since IS NOT NULL
     AND ((d.scope_type = 'observation'
           AND d.scope_key IN (SELECT DISTINCT s.observation FROM dr_spectra s WHERE s.tag = p_tag))
       OR (d.scope_type = 'field'
           AND d.scope_key IN (SELECT DISTINCT m.field FROM dr_manifest m WHERE m.tag = p_tag AND m.field IS NOT NULL)));
  v_doi := COALESCE(p_doi, r.doi);
  IF r.state = 'withdrawn' THEN
    -- published again: it passed the gate when it first went out, and keeps
    -- its date (its bundle carries it) and its DOI. Another DOI here would
    -- replace the one its record and its bundle carry, with none of the
    -- checks dr_doi_set makes.
    IF p_doi IS NOT NULL AND p_doi IS DISTINCT FROM r.doi THEN
      RAISE EXCEPTION 'release % is published again with the DOI it has (%); % is refused (`campfire dr doi` sets a DOI, with its checks)',
        p_tag, COALESCE(r.doi, 'none'), p_doi;
    END IF;
    v_when := COALESCE(r.published_at, now());
  ELSE
    v_state := dr_derive_state(p_tag);
    IF v_state IS DISTINCT FROM 'ready' THEN
      RAISE EXCEPTION 'release % is % (publish needs ready: every export file built and every member archived)', p_tag, v_state;
    END IF;
    -- The publish gate. `campfire dr publish` reserves the DOI, builds the
    -- bundle with it, checks the release and deposits it, recording each step
    -- (dr_deposit_*, dr_publish_checks_set); this refuses a release whose
    -- record is missing, failed or stale. Publishing without a DOI is a
    -- recorded choice (provider none), not the absence of a record.
    SELECT * INTO dep FROM dr_deposits WHERE tag = p_tag FOR UPDATE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'release % has no publish record: `campfire dr publish %` reserves its DOI, checks and deposits it (--no-doi publishes without one)', p_tag, p_tag;
    END IF;
    IF dep.checks_passed IS NOT TRUE THEN
      SELECT string_agg(c.key, ', ' ORDER BY c.key) INTO v_failed
        FROM jsonb_each(COALESCE(dep.checks, '{}'::jsonb)) c WHERE (c.value->>'ok') IS DISTINCT FROM 'true';
      RAISE EXCEPTION 'release % did not pass its publish checks (%)', p_tag, COALESCE(v_failed, 'none recorded');
    END IF;
    IF dep.checked_at IS NULL OR dep.checked_at < r.frozen_at
       OR dep.checks_bundle_sha256 IS DISTINCT FROM (r.bundle->>'sha256') THEN
      RAISE EXCEPTION 'the publish checks of % are older than its freeze or its bundle; run `campfire dr publish %` again', p_tag, p_tag;
    END IF;
    IF dep.provider = 'zenodo' THEN
      IF dep.record_published_at IS NULL OR dep.doi IS NULL THEN
        RAISE EXCEPTION 'the DOI record of % is not published yet; `campfire dr publish %` finishes it', p_tag, p_tag;
      END IF;
      IF dep.bundle_sha256 IS DISTINCT FROM (r.bundle->>'sha256') THEN
        RAISE EXCEPTION 'the bundle of % changed after it was deposited (the deposited one is %)', p_tag, dep.bundle_sha256;
      END IF;
      IF dep.sandbox AND NOT COALESCE(p_rehearsal, false) THEN
        RAISE EXCEPTION 'release % is deposited on the sandbox (%): a rehearsal DOI. Publish it as a rehearsal on purpose (--sandbox), or discard the deposit and deposit it for real', p_tag, dep.doi;
      END IF;
    END IF;
    -- the DOI is the one the bundle was built with
    IF v_doi IS DISTINCT FROM dep.doi THEN
      RAISE EXCEPTION 'release % was checked with DOI %, not %', p_tag, COALESCE(dep.doi, '(none)'), COALESCE(v_doi, '(none)');
    END IF;
    v_when := dep.planned_published_at;
    UPDATE dr_deposits SET activated_at = now(), updated_at = now() WHERE tag = p_tag;
  END IF;
  IF v_doi LIKE '10.5072/%' AND NOT COALESCE(p_rehearsal, false) AND r.state <> 'withdrawn' THEN
    RAISE EXCEPTION '% is a rehearsal DOI (prefix 10.5072); publish with it only as a rehearsal (--sandbox)', v_doi;
  END IF;
  UPDATE dr_releases
     SET state = 'published', published_at = v_when, published_by = auth.uid(),
         doi = v_doi, doi_rehearsal = COALESCE(v_doi LIKE '10.5072/%', false),
         withdrawn_at = NULL, withdrawn_by = NULL,
         withdrawn_reason = NULL, withdrawn_affects = NULL, replaced_by = NULL,
         updated_at = now()
   WHERE tag = p_tag;
  -- known issues are dated errata now (dr_errata); the parameter stays for
  -- clients that still send it
  IF p_known_issues IS NOT NULL AND length(btrim(p_known_issues)) > 0 THEN
    INSERT INTO dr_errata (tag, body) VALUES (p_tag, btrim(p_known_issues));
  END IF;
  -- an index built before publication opens to the public roles now
  PERFORM dr_index_reader_grants(p_tag);
  INSERT INTO deploy_events (actor, action, affected_count, metadata)
  VALUES (auth.uid(), 'publish_dr', COALESCE((r.counts->>'spectra')::int, 0),
          jsonb_build_object('dr_tag', p_tag, 'doi', v_doi, 'state_before', r.state));
  RETURN (SELECT to_jsonb(x) - 'snapshot_xmin' FROM dr_releases x WHERE x.tag = p_tag);
END;
$$;

COMMENT ON FUNCTION public.dr_publish(text, text, text, boolean) IS 'Publish a data release: ready (re-derived) or withdrawn -> published (a withdrawal''s reason, affected text and replacement are cleared); a publish_dr deploy event. A ready release passes the publish gate: its dr_deposits record exists, its recorded checks passed and are no older than its freeze and bundle, and with a DOI record (provider zenodo) the record is published, the bundle is the one deposited and the DOI is the record''s; a sandbox deposit publishes only as a rehearsal (p_rehearsal). published_at is the date the bundle carries. p_known_issues, when given, is recorded as an erratum (dr_errata). Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_publish(text, text, text, boolean) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_publish(text, text, text, boolean) TO authenticated, service_role;


CREATE OR REPLACE FUNCTION public.dr_withdraw(p_tag text, p_reason text, p_affects text DEFAULT NULL, p_replaced_by text DEFAULT NULL)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  r dr_releases%ROWTYPE;
  v_affects text := NULLIF(btrim(p_affects), '');
  v_replaced_by text := NULLIF(btrim(p_replaced_by), '');
BEGIN
  PERFORM dr_require_admin();
  IF p_reason IS NULL OR length(btrim(p_reason)) = 0 THEN
    RAISE EXCEPTION 'a withdrawal needs a reason (it is shown on the release''s page)';
  END IF;
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.state NOT IN ('published', 'withdrawn') THEN
    RAISE EXCEPTION 'release % is % (only a published release is withdrawn; dr purge removes an unpublished one)', p_tag, r.state;
  END IF;
  IF v_replaced_by IS NOT NULL THEN
    IF v_replaced_by = p_tag THEN
      RAISE EXCEPTION 'release % cannot replace itself', p_tag;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM dr_releases x WHERE x.tag = v_replaced_by) THEN
      RAISE EXCEPTION 'no release % (the replacement names an existing release)', v_replaced_by;
    END IF;
  END IF;
  IF r.state = 'withdrawn' THEN
    -- withdrawn already (a run that goes on, or a correction): its date stays;
    -- what is given replaces what it said, what is not given is kept
    UPDATE dr_releases
       SET withdrawn_reason = btrim(p_reason),
           -- not given: kept; given empty: taken off (a replacement named by mistake)
           withdrawn_affects = CASE WHEN p_affects IS NULL THEN withdrawn_affects ELSE v_affects END,
           replaced_by = CASE WHEN p_replaced_by IS NULL THEN replaced_by ELSE v_replaced_by END,
           updated_at = now()
     WHERE tag = p_tag;
    RETURN (SELECT to_jsonb(x) - 'snapshot_xmin' FROM dr_releases x WHERE x.tag = p_tag);
  END IF;
  UPDATE dr_releases
     SET state = 'withdrawn', withdrawn_at = now(), withdrawn_by = auth.uid(),
         withdrawn_reason = btrim(p_reason), withdrawn_affects = v_affects, replaced_by = v_replaced_by,
         updated_at = now()
   WHERE tag = p_tag;
  -- the public roles lose the release's index schema with the release
  PERFORM dr_index_reader_grants(p_tag);
  INSERT INTO deploy_events (actor, action, affected_count, metadata)
  VALUES (auth.uid(), 'withdraw_dr', 0, jsonb_build_object('dr_tag', p_tag, 'reason', btrim(p_reason),
                                                          'replaced_by', v_replaced_by));
  RETURN (SELECT to_jsonb(x) - 'snapshot_xmin' FROM dr_releases x WHERE x.tag = p_tag);
END;
$$;

COMMENT ON FUNCTION public.dr_withdraw(text, text, text, text) IS 'Withdraw a published data release (P4d): published -> withdrawn, its row hidden from non-admins (dr_release_notice tells readers it was withdrawn); rows and archive objects kept; the reason, what is affected and the replacing release (an existing tag) are stored on the row; a withdraw_dr deploy event. On a release withdrawn already it replaces the reason and, when given, the affected text and the replacement, and keeps the date. Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_withdraw(text, text, text, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_withdraw(text, text, text, text) TO authenticated, service_role;


-- What a reader is told about a withdrawn release. Its row stays hidden from
-- non-admins (its counts, page and bundle are not shown), so its page asks
-- this: the release's name and dates, its DOIs, its authors (for the
-- citation), why it was withdrawn, what is affected and the replacement when
-- that release is readable. Nothing else: not its errata. NULL for any
-- other state.
CREATE OR REPLACE FUNCTION public.dr_release_notice(p_tag text)
RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
  SELECT jsonb_build_object(
           'tag', r.tag, 'scope', r.scope, 'field', r.field, 'version_label', r.version_label,
           'published_at', r.published_at, 'withdrawn_at', r.withdrawn_at,
           'doi', r.doi, 'concept_doi', r.concept_doi, 'doi_rehearsal', r.doi_rehearsal,
           'authors', r.authors,
           'withdrawn_reason', r.withdrawn_reason, 'withdrawn_affects', r.withdrawn_affects,
           'replaced_by', (SELECT x.tag FROM dr_releases x
                            WHERE x.tag = r.replaced_by AND x.state IN ('published', 'retired')))
  FROM dr_releases r
  WHERE r.tag = p_tag AND r.state = 'withdrawn';
$$;

COMMENT ON FUNCTION public.dr_release_notice(text) IS 'The public notice of a WITHDRAWN data release: tag, scope, field, version_label, published_at, withdrawn_at, doi, concept_doi, doi_rehearsal, authors, withdrawn_reason, withdrawn_affects, replaced_by (only when that release is published or retired). NULL for any other state or tag. The release''s row stays unreadable to non-admins. Public.';

REVOKE ALL ON FUNCTION public.dr_release_notice(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.dr_release_notice(text) TO anon, authenticated, service_role;


-- dr_releases.known_issues is what the list pages, /api/v1/dr and the client's
-- README still read: it mirrors the errata, newest first, one per line with
-- its date, so a correction recorded as an erratum shows wherever the old
-- text did. Never written by hand.
CREATE OR REPLACE FUNCTION public.dr_errata_mirror()
RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_tag text := COALESCE(NEW.tag, OLD.tag);
BEGIN
  UPDATE dr_releases r
     SET known_issues = (SELECT string_agg(to_char(e.dated, 'YYYY-MM-DD') || ': ' || e.body, E'\n'
                                           ORDER BY e.dated DESC, e.id DESC)
                           FROM dr_errata e WHERE e.tag = v_tag)
   WHERE r.tag = v_tag;
  RETURN NULL;
END;
$$;

COMMENT ON FUNCTION public.dr_errata_mirror() IS 'Trigger on dr_errata: keeps dr_releases.known_issues as the release''s errata in words (date: text, newest first), for the readers that still take that column.';

REVOKE ALL ON FUNCTION public.dr_errata_mirror() FROM PUBLIC, anon, authenticated;


-- `campfire dr erratum add/remove`: dated errata of a release that is out
-- (published, retired or withdrawn). They are shown on its page and are not
-- part of what the release holds.
CREATE OR REPLACE FUNCTION public.dr_erratum_add(p_tag text, p_body text, p_dated date DEFAULT NULL)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  r dr_releases%ROWTYPE;
  e dr_errata%ROWTYPE;
BEGIN
  PERFORM dr_require_admin();
  IF p_body IS NULL OR length(btrim(p_body)) = 0 THEN
    RAISE EXCEPTION 'an erratum needs a text';
  END IF;
  -- FOR UPDATE: the trigger rewrites this row's known_issues from the errata,
  -- so two changes to one release's errata go one after the other (two
  -- shared locks would deadlock there, or mirror a stale list)
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.state NOT IN ('published', 'retired', 'withdrawn') THEN
    RAISE EXCEPTION 'release % is % (errata are added once a release is published)', p_tag, r.state;
  END IF;
  INSERT INTO dr_errata (tag, dated, body)
  VALUES (p_tag, COALESCE(p_dated, (now() AT TIME ZONE 'UTC')::date), btrim(p_body))
  RETURNING * INTO e;
  RETURN to_jsonb(e);
END;
$$;

COMMENT ON FUNCTION public.dr_erratum_add(text, text, date) IS 'Add a dated erratum to a published, retired or withdrawn data release (dr_errata; the date defaults to today, UTC). Returns the row. Admin only.';

REVOKE ALL ON FUNCTION public.dr_erratum_add(text, text, date) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_erratum_add(text, text, date) TO authenticated, service_role;


CREATE OR REPLACE FUNCTION public.dr_erratum_remove(p_id bigint)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  e dr_errata%ROWTYPE;
BEGIN
  PERFORM dr_require_admin();
  -- the release first, as dr_erratum_add does: one change to its errata at a time
  PERFORM 1 FROM dr_releases r WHERE r.tag = (SELECT x.tag FROM dr_errata x WHERE x.id = p_id) FOR UPDATE;
  DELETE FROM dr_errata WHERE id = p_id RETURNING * INTO e;
  IF NOT FOUND THEN RAISE EXCEPTION 'no erratum %', p_id; END IF;
  RETURN to_jsonb(e);
END;
$$;

COMMENT ON FUNCTION public.dr_erratum_remove(bigint) IS 'Remove an erratum of a data release by its id (dr_errata); returns the removed row. Admin only.';

REVOKE ALL ON FUNCTION public.dr_erratum_remove(bigint) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_erratum_remove(bigint) TO authenticated, service_role;


-- `campfire dr retire <tag>`: a published FIELD release gives up its mosaics
-- and exposure maps. Unlike withdraw (something is wrong: hidden, files kept),
-- a retired release stays visible to its readers with its notes, the list of
-- files it contained, its previews, manifests and alignment catalog. The flip
-- alone deletes nothing: it marks those manifest rows byte_state 'retired',
-- which stops them counting as archive references (archive_object_references)
-- and makes the files unavailable to every reader at once (an archived state
-- is copied or stamped); the caller collects what dr_retire_archive_plan
-- lists through the usual three phases, with no tag (a tag would leave the
-- release `purging`). Terminal, and idempotent so an interrupted run resumes.
CREATE OR REPLACE FUNCTION public.dr_retire(p_tag text)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  r dr_releases%ROWTYPE;
  n_files int;
BEGIN
  PERFORM dr_require_admin();
  -- the lock every freeze and every collection claim holds: the reference set
  -- does not change under a claim that is being taken
  PERFORM pg_advisory_xact_lock(hashtext('campfire.dr_freeze'));
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.scope IS DISTINCT FROM 'imaging' THEN
    RAISE EXCEPTION 'release % is not an imaging field release; only a field release is retired', p_tag;
  END IF;
  IF r.state = 'retired' THEN
    RETURN (SELECT to_jsonb(x) - 'snapshot_xmin' FROM dr_releases x WHERE x.tag = p_tag);
  END IF;
  IF r.state <> 'published' THEN
    RAISE EXCEPTION 'release % is % (only a published release is retired; dr purge removes an unpublished one)', p_tag, r.state;
  END IF;
  UPDATE dr_manifest m
     SET byte_state = 'retired', updated_at = now()
   WHERE m.tag = p_tag AND m.product_type = ANY (dr_retired_product_types());
  GET DIAGNOSTICS n_files = ROW_COUNT;
  UPDATE dr_releases
     SET state = 'retired', retired_at = now(), retired_by = auth.uid(), updated_at = now()
   WHERE tag = p_tag;
  INSERT INTO deploy_events (actor, action, field, affected_count, metadata)
  VALUES (auth.uid(), 'retire_dr', r.field, n_files, jsonb_build_object('dr_tag', p_tag));
  RETURN (SELECT to_jsonb(x) - 'snapshot_xmin' FROM dr_releases x WHERE x.tag = p_tag);
END;
$$;

COMMENT ON FUNCTION public.dr_retire(text) IS 'Retire a published imaging field release: published -> retired (terminal; a second call returns the row). The release stays visible; its mosaic and exposure-map rows (dr_retired_product_types) become byte_state retired (unavailable, and no longer archive references), and `campfire dr retire` then collects the objects dr_retire_archive_plan lists. A retire_dr deploy event. Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_retire(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_retire(text) TO authenticated, service_role;


-- `campfire dr retire <tag>`: the facts the retirement guideline weighs (a
-- release is retired once it is a year old, or once two newer versions of
-- its collection are out). The client states them and asks; nothing here
-- refuses on them.
CREATE OR REPLACE FUNCTION public.dr_retire_facts(p_tag text)
RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  r dr_releases%ROWTYPE;
  v_newer text[];
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  -- the newer versions of its collection that went out (a retired one did)
  SELECT COALESCE(array_agg(x.tag ORDER BY x.published_at, x.tag), '{}'::text[]) INTO v_newer
    FROM dr_releases x
   WHERE x.tag <> r.tag AND x.state IN ('published', 'retired')
     AND x.scope IS NOT DISTINCT FROM r.scope
     AND (r.scope IS DISTINCT FROM 'imaging' OR x.field IS NOT DISTINCT FROM r.field)
     -- later; two published in the same instant are ordered by their tag, as on the release pages
     AND r.published_at IS NOT NULL AND (x.published_at, x.tag COLLATE "C") > (r.published_at, r.tag COLLATE "C");
  RETURN jsonb_build_object(
    'tag', r.tag, 'scope', r.scope, 'field', r.field, 'version_label', r.version_label, 'state', r.state,
    'published_at', r.published_at,
    'age_days', CASE WHEN r.published_at IS NULL THEN NULL
                     ELSE floor(extract(epoch FROM now() - r.published_at) / 86400)::int END,
    'year_old', COALESCE(r.published_at <= now() - interval '1 year', false),
    'newer_tags', to_jsonb(v_newer),
    'newer_count', cardinality(v_newer));
END;
$$;

COMMENT ON FUNCTION public.dr_retire_facts(text) IS 'The facts of the retirement guideline for a data release: its published_at, its age in days, whether it is at least a year old (year_old), and the newer published or retired versions of its collection (same scope; same field for imaging) as newer_tags / newer_count. The guideline (a year old, or two newer versions) is a warning stated by `campfire dr retire`; nothing refuses on it. Admin only.';

REVOKE ALL ON FUNCTION public.dr_retire_facts(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_retire_facts(text) TO authenticated, service_role;


-- `campfire dr retire <tag>`, step 2: the archive objects the retired release
-- named and nothing references any more.
CREATE OR REPLACE FUNCTION public.dr_retire_archive_plan(p_tag text, p_after_id bigint DEFAULT 0, p_limit integer DEFAULT 1000)
RETURNS TABLE (
  id bigint, backend text, bucket text, storage_key text, content_hash text,
  size_bytes bigint, stored_size_bytes bigint, product_type text, status text)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  r dr_releases%ROWTYPE;
BEGIN
  PERFORM dr_require_admin();
  IF p_limit IS NULL OR p_limit < 1 OR p_limit > 2000 THEN
    RAISE EXCEPTION 'dr_retire_archive_plan: p_limit must be 1..2000 (got %)', p_limit;
  END IF;
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'no release %', p_tag;
  END IF;
  IF r.state <> 'retired' THEN
    RAISE EXCEPTION 'release % is %, not retired', p_tag, r.state;
  END IF;
  RETURN QUERY
    SELECT so.id, so.backend, so.bucket, so.storage_key, so.content_hash,
           so.size_bytes, so.stored_size_bytes, so.product_type, so.status
    FROM storage_objects so
    WHERE so.root = 'archive' AND so.status IN ('archived', 'collecting')
      AND so.id > COALESCE(p_after_id, 0)
      AND (EXISTS (SELECT 1 FROM dr_manifest m WHERE m.tag = p_tag AND m.byte_state = 'retired'
                     AND m.archive_key = so.storage_key)
           OR EXISTS (SELECT 1 FROM dr_manifest m WHERE m.tag = p_tag AND m.byte_state = 'retired'
                        AND m.storage_key = so.archived_from_key AND m.content_hash = so.content_hash))
      AND (so.status = 'collecting'
           OR archive_object_references(so.storage_key, so.archived_from_key, so.content_hash) = '{}'::text[])
    ORDER BY so.id
    LIMIT p_limit;
END;
$$;

COMMENT ON FUNCTION public.dr_retire_archive_plan(text, bigint, integer) IS 'One keyset page (by id, at most 2000) of the archive objects a RETIRED field release named through its mosaic and exposure-map rows and no release references any more, plus the collecting rows an interrupted run left. `campfire dr retire` runs dr_archive_collect_begin (no tag), deletes the bytes, dr_archive_collect_finish. Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_retire_archive_plan(text, bigint, integer) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_retire_archive_plan(text, bigint, integer) TO authenticated, service_role;


CREATE OR REPLACE FUNCTION public.dr_diff(p_tag text, p_limit integer DEFAULT 20)
RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
SET statement_timeout = '120s'
AS $$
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
$$;

COMMENT ON FUNCTION public.dr_diff(text, integer) IS 'What changed in live since a data release was frozen (P4d): counts and up to p_limit samples per kind -- spectrum_science_changed / spectrum_unpublished / spectrum_gone / spectrum_new, object_gone / object_renamed / object_redshift_changed / object_quality_changed, review_raised / review_cleared. Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_diff(text, integer) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_diff(text, integer) TO authenticated, service_role;


CREATE OR REPLACE FUNCTION public.dr_observation_references(p_observation text)
RETURNS TABLE (tag text, state text, n_spectra bigint, n_members bigint, n_unarchived bigint, blocks boolean)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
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
$$;

COMMENT ON FUNCTION public.dr_observation_references(text) IS 'Releases that froze spectra of an observation (P4d), with their member counts and how many still lack archived bytes; blocks = true when a destructive live change (deploy remove, a grating delete) must be refused: the release is published, or it is unpublished and some of those members are not archived yet. Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_observation_references(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_observation_references(text) TO authenticated, service_role;


-- =============================================================================
-- Data releases: the release page document (P6b-3, D-P6-3)
-- =============================================================================
--   dr_page_set(tag, markdown, assets)
--       stores the markdown shown on /releases/<tag> and registers its figures
--       (already uploaded by `campfire dr page push` under
--       dr/<tag>/page/<sha16>/<name>, content-addressed by the asset's sha256)
--       as dr_manifest rows of component 'page'. The page says what the
--       release is, in words; the data is frozen, the page is not: it can be
--       set from the freeze onwards and edited after publication (an edit
--       then stamps page_updated_at). Refused for a withdrawn release.
--       No page key is ever overwritten: a changed figure gets a
--       new key, and the keys a call retires come back as removed_keys (the
--       CLI deletes exactly those). Page assets live under the immutable
--       dr/<tag>/ prefix, so they enter the manifest already 'copied'
--       (archive_key = storage_key) and the byte pass never touches them;
--       dr_freeze_job keeps them across a re-freeze; dr_purge_release deletes
--       them with the tag.
CREATE OR REPLACE FUNCTION public.dr_page_set(p_tag text, p_markdown text, p_assets jsonb DEFAULT '[]'::jsonb)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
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
$$;

COMMENT ON FUNCTION public.dr_page_set(text, text, jsonb) IS 'Set a data release''s page document (P6b-3): the markdown shown on /releases/<tag> and its figures as dr_manifest rows of component ''page''. Assets are content-addressed, dr/<tag>/page/<first 16 hex of the sha256>/<name>, already uploaded (never overwritten), so they enter as copied. Returns {tag, state, markdown_bytes, assets, removed_keys}: removed_keys are the previous page rows'' keys this call retired, the only keys the CLI may delete. Admin only. From the freeze onwards, also after publication (page_updated_at then records the edit); refused for a withdrawn release.';

REVOKE ALL ON FUNCTION public.dr_page_set(text, text, jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_page_set(text, text, jsonb) TO authenticated, service_role;


-- dr_docs_set(tag, docs): replace the documentation pages a release keeps as
-- its own copy. `docs` is a JSON array of {slug, title, markdown}, in display
-- order. Same states as dr_page_set: from the freeze onwards, also after
-- publication (page_updated_at then records the edit).
CREATE OR REPLACE FUNCTION public.dr_docs_set(p_tag text, p_docs jsonb)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  r dr_releases%ROWTYPE;
  v_doc jsonb;
  n_docs int := 0;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.state = 'withdrawn' THEN
    RAISE EXCEPTION 'release % is withdrawn; its docs are not edited', p_tag;
  END IF;
  IF r.state IN ('draft', 'freezing') THEN
    RAISE EXCEPTION 'release % is %; set its docs once the freeze has landed', p_tag, r.state;
  END IF;
  IF p_docs IS NULL OR jsonb_typeof(p_docs) <> 'array' THEN
    RAISE EXCEPTION 'p_docs must be a JSON array of {slug, title, markdown}';
  END IF;
  IF jsonb_array_length(p_docs) > 20 THEN
    RAISE EXCEPTION 'at most 20 docs pages (got %)', jsonb_array_length(p_docs);
  END IF;
  FOR v_doc IN SELECT * FROM jsonb_array_elements(p_docs) LOOP
    IF jsonb_typeof(v_doc) <> 'object' OR coalesce(v_doc->>'slug', '') !~ '^[a-z0-9][a-z0-9-]{0,63}$' THEN
      RAISE EXCEPTION 'bad docs slug %', left(coalesce(v_doc->>'slug', v_doc::text), 80);
    END IF;
    IF coalesce(v_doc->>'title', '') = '' OR length(v_doc->>'title') > 200 THEN
      RAISE EXCEPTION 'docs page % needs a title of at most 200 characters', v_doc->>'slug';
    END IF;
    IF coalesce(v_doc->>'markdown', '') = '' OR octet_length(v_doc->>'markdown') > 1048576 THEN
      RAISE EXCEPTION 'docs page % needs markdown of at most 1 MB', v_doc->>'slug';
    END IF;
  END LOOP;
  IF (SELECT count(DISTINCT x->>'slug') FROM jsonb_array_elements(p_docs) x) <> jsonb_array_length(p_docs) THEN
    RAISE EXCEPTION 'duplicate docs slugs';
  END IF;

  DELETE FROM dr_docs WHERE tag = p_tag;
  INSERT INTO dr_docs (tag, slug, title, markdown, position)
  SELECT p_tag, x.doc->>'slug', x.doc->>'title', x.doc->>'markdown', (x.ord - 1)::int
  FROM jsonb_array_elements(p_docs) WITH ORDINALITY AS x(doc, ord);
  GET DIAGNOSTICS n_docs = ROW_COUNT;

  UPDATE dr_releases
     SET updated_at = now(),
         page_updated_at = CASE WHEN r.state IN ('published', 'retired') THEN now() ELSE page_updated_at END
   WHERE tag = p_tag;
  INSERT INTO deploy_events (actor, action, affected_count, metadata)
  VALUES (auth.uid(), 'page_dr', n_docs, jsonb_build_object('dr_tag', p_tag, 'docs', n_docs));
  RETURN jsonb_build_object('tag', p_tag, 'state', r.state, 'docs', n_docs);
END;
$$;

COMMENT ON FUNCTION public.dr_docs_set(text, jsonb) IS 'Replace the documentation pages a data release keeps as its own copy: a JSON array of {slug, title, markdown} in display order. Admin only. From the freeze onwards, also after publication (page_updated_at then records the edit); refused for a withdrawn release.';

REVOKE ALL ON FUNCTION public.dr_docs_set(text, jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_docs_set(text, jsonb) TO authenticated, service_role;


-- dr_bundle_set(tag, bundle): record the release bundle `campfire dr bundle`
-- built and uploaded under dr/<tag>/bundle/<sha16>/<name>. Content-addressed
-- like the page figures; the previous bundle's key is returned for the CLI
-- to delete. Allowed whenever the page is (the bundle carries the page, the
-- docs and the citation, which stay editable), so not for a withdrawn release.
-- `tables` records the release's tables as standalone ECSV files (the public
-- programs; what the release page's Download buttons hand out), stored beside
-- the bundle: {<table>: {storage_key, sha256, size_bytes, rows}}.
CREATE OR REPLACE FUNCTION public.dr_bundle_set(p_tag text, p_bundle jsonb)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  r dr_releases%ROWTYPE;
  v_key text := p_bundle->>'storage_key';
  v_hash text := p_bundle->>'sha256';
  v_tables jsonb := COALESCE(p_bundle->'tables', '{}'::jsonb);
  v_old text;
  v_old_tables jsonb;
  t record;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.state IN ('draft', 'freezing', 'withdrawn') THEN
    RAISE EXCEPTION 'release % is %; its bundle is not set', p_tag, r.state;
  END IF;
  -- The bundle a DOI record holds is the one the release serves: once it is
  -- deposited it is not replaced (a page edited later shows on the site; the
  -- deposited bundle keeps the page of its day).
  IF EXISTS (SELECT 1 FROM dr_deposits d
              WHERE d.tag = p_tag AND d.provider = 'zenodo' AND d.deposited_at IS NOT NULL
                AND d.bundle_sha256 IS DISTINCT FROM v_hash) THEN
    RAISE EXCEPTION 'the bundle of % is deposited with its DOI record (%); it is not replaced', p_tag,
      (SELECT d.bundle_sha256 FROM dr_deposits d WHERE d.tag = p_tag);
  END IF;
  IF jsonb_typeof(v_tables) <> 'object' THEN
    RAISE EXCEPTION 'the bundle''s tables must be an object {<table>: {storage_key, ...}}';
  END IF;
  FOR t IN SELECT key, value FROM jsonb_each(v_tables) LOOP
    IF t.value->>'storage_key' IS NULL
       OR t.value->>'storage_key' !~ ('^dr/' || p_tag || '/bundle/[0-9a-f]{16}/[A-Za-z0-9][A-Za-z0-9._-]{0,127}$') THEN
      RAISE EXCEPTION 'table % of the bundle must live at dr/%/bundle/<16 hex>/<name>', t.key, p_tag;
    END IF;
  END LOOP;
  IF p_bundle IS NULL OR jsonb_typeof(p_bundle) <> 'object' THEN
    RAISE EXCEPTION 'p_bundle must be an object {storage_key, sha256, size_bytes}';
  END IF;
  IF v_hash IS NULL OR v_hash !~ '^sha256:[0-9a-f]{64}$' THEN
    RAISE EXCEPTION 'the bundle needs a sha256 content hash';
  END IF;
  IF v_key IS NULL OR v_key !~ ('^dr/' || p_tag || '/bundle/' || left(substr(v_hash, 8), 16) || '/[A-Za-z0-9][A-Za-z0-9._-]{0,127}$') THEN
    RAISE EXCEPTION 'the bundle must live at dr/%/bundle/<first 16 hex of its sha256>/<name>, not %', p_tag, coalesce(v_key, '(null)');
  END IF;
  IF jsonb_typeof(p_bundle->'size_bytes') IS DISTINCT FROM 'number' OR (p_bundle->>'size_bytes')::bigint < 1 THEN
    RAISE EXCEPTION 'the bundle needs a positive size_bytes';
  END IF;
  v_old := r.bundle->>'storage_key';
  SELECT COALESCE(jsonb_agg(o.value->>'storage_key'), '[]'::jsonb) INTO v_old_tables
    FROM jsonb_each(COALESCE(r.bundle->'tables', '{}'::jsonb)) o
   WHERE o.value->>'storage_key' NOT IN (SELECT n.value->>'storage_key' FROM jsonb_each(v_tables) n);
  UPDATE dr_releases
     SET bundle = jsonb_build_object('storage_key', v_key, 'sha256', v_hash,
                                     'size_bytes', (p_bundle->>'size_bytes')::bigint, 'built_at', now(),
                                     'tables', v_tables),
         updated_at = now()
   WHERE tag = p_tag;
  RETURN jsonb_build_object('tag', p_tag, 'storage_key', v_key,
                            'removed_key', CASE WHEN v_old IS DISTINCT FROM v_key THEN v_old END,
                            'removed_tables', v_old_tables);
END;
$$;

COMMENT ON FUNCTION public.dr_bundle_set(text, jsonb) IS 'Record a data release''s bundle (the small archive of its tables, page, docs, citation, file list and download script) after `campfire dr bundle` uploaded it to dr/<tag>/bundle/<sha16>/<name>. Returns the previous bundle''s key (removed_key) for the CLI to delete. Admin only; not for a draft, freezing or withdrawn release.';

REVOKE ALL ON FUNCTION public.dr_bundle_set(text, jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_bundle_set(text, jsonb) TO authenticated, service_role;


-- ---------------------------------------------------------------------------
-- The database index of a release: one schema per spectroscopy release,
-- rel_<tag>, holding the release's own tables as plain rows. It is built from
-- the release's files (the bundle's tables, by `campfire dr index`), never
-- from live or frozen rows, so it can be dropped and rebuilt and nothing in
-- it joins a live table. Three calls build it: dr_index_begin creates the
-- schema and its tables from the columns the files declare, dr_index_load
-- inserts rows, dr_index_seal checks the row counts, adds keys and indexes,
-- rejects every later write with a trigger, hands the schema to
-- campfire_release_owner (no login) and grants SELECT to anon,
-- authenticated and campfire_reader. No row-level rules: a release is public
-- and the same for every reader. The schemas are not in supabase/schemas/
-- (the loader makes them) and are not exposed through PostgREST.
-- check_dr_index.sql is the guard.
-- ---------------------------------------------------------------------------

-- The schema of a release's index: rel_ + the tag, lower case, every other
-- character an underscore (nirspec-v1.0 -> rel_nirspec_v1_0).
CREATE OR REPLACE FUNCTION public.dr_index_schema_name(p_tag text, p_kind text)
RETURNS text
LANGUAGE sql IMMUTABLE
SET search_path = public, pg_temp
AS $$
  SELECT CASE p_kind WHEN 'snapshot' THEN 'snap_' ELSE 'rel_' END
         || btrim(regexp_replace(lower(p_tag), '[^a-z0-9]+', '_', 'g'), '_');
$$;

REVOKE ALL ON FUNCTION public.dr_index_schema_name(text, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_index_schema_name(text, text) TO authenticated, service_role;


-- The trigger of every table of a sealed index schema.
CREATE OR REPLACE FUNCTION public.dr_index_reject_write()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
BEGIN
  RAISE EXCEPTION '%.% belongs to a sealed data release and cannot be changed', TG_TABLE_SCHEMA, TG_TABLE_NAME
    USING ERRCODE = 'read_only_sql_transaction';
END;
$$;

REVOKE ALL ON FUNCTION public.dr_index_reject_write() FROM PUBLIC, anon;


-- Drop the index schemas of a tag (every kind, or one) and their registry
-- rows. Internal: dr_index_drop and dr_purge call it after their own checks.
CREATE OR REPLACE FUNCTION public.dr_index_drop_internal(p_tag text, p_kind text DEFAULT NULL)
RETURNS text[]
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  i record;
  v_dropped text[] := '{}';
BEGIN
  FOR i IN SELECT kind, schema_name FROM dr_index_schemas
           WHERE tag = p_tag AND (p_kind IS NULL OR kind = p_kind) ORDER BY kind FOR UPDATE LOOP
    IF i.schema_name !~ '^(rel|snap)_[a-z0-9_]+$' THEN
      RAISE EXCEPTION 'refusing to drop schema %', i.schema_name;
    END IF;
    EXECUTE format('DROP SCHEMA IF EXISTS %I CASCADE', i.schema_name);
    DELETE FROM dr_index_schemas WHERE tag = p_tag AND kind = i.kind;
    v_dropped := v_dropped || i.schema_name;
  END LOOP;
  RETURN v_dropped;
END;
$$;

REVOKE ALL ON FUNCTION public.dr_index_drop_internal(text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.dr_index_drop_internal(text, text) TO service_role;


-- dr_index_begin(tag, kind, data_model, tables, source): create the schema
-- and its empty tables. `tables` is the files' own declaration, in order:
--   [{name, description, key: [column, ...], rows, sha256,
--     columns: [{name, type, unit, description}, ...],
--     data_models: [...], surfaces: [...],
--     model_columns: [{name, type, unit, description, surfaces, value_labels, bit_labels}, ...]}, ...]
-- with type one of int64, float64, bool, string, timestamp, list or
-- list<string> (a text array), list<int64>, list<float64> (the release SQL
-- types of model.json). The schema also gets model_tables and model_columns,
-- with the columns of catalog.model_tables / catalog.model_columns, filled
-- from the same declaration (the data model of the release's day; a
-- declaration without data_models / surfaces / model_columns, from an older
-- bundle, gives the release's data model, the release surface and its file's
-- columns). A load that stopped halfway is started over; a sealed index is
-- replaced only after dr_index_drop.
CREATE OR REPLACE FUNCTION public.dr_index_begin(p_tag text, p_kind text, p_data_model text, p_tables jsonb, p_source jsonb DEFAULT '{}'::jsonb)
RETURNS text
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
SET statement_timeout = '120s'
AS $$
DECLARE
  r dr_releases%ROWTYPE;
  v_old dr_index_schemas%ROWTYPE;
  v_schema text;
  t jsonb;
  c jsonb;
  v_table text;
  v_cols text;
  v_type text;
  v_seen text[] := '{}';
  v_colnames text[];
  v_comment text;
  v_registry jsonb := '[]'::jsonb;
  v_position integer := 0;
BEGIN
  PERFORM dr_require_admin();
  IF p_kind IS DISTINCT FROM 'release' THEN
    RAISE EXCEPTION 'unknown index kind % (release)', coalesce(p_kind, '(null)');
  END IF;
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.scope IS DISTINCT FROM 'nirspec' THEN
    RAISE EXCEPTION 'release % is an imaging release; it has no index schema', p_tag;
  END IF;
  IF r.state IN ('draft', 'freezing', 'failed', 'withdrawn', 'purging') OR r.bundle IS NULL THEN
    RAISE EXCEPTION 'release % is % and has % bundle; its index is built from the bundle', p_tag, r.state,
      CASE WHEN r.bundle IS NULL THEN 'no' ELSE 'a' END;
  END IF;
  IF p_data_model IS NULL OR p_data_model !~ '^[a-z][a-z0-9-]{0,62}/[0-9]{1,6}$' THEN
    RAISE EXCEPTION 'data model must be <name>/<version>, not %', coalesce(p_data_model, '(null)');
  END IF;
  IF p_tables IS NULL OR jsonb_typeof(p_tables) <> 'array'
     OR jsonb_array_length(p_tables) NOT BETWEEN 1 AND 64 THEN
    RAISE EXCEPTION 'p_tables must be an array of 1 to 64 table declarations';
  END IF;
  IF jsonb_typeof(COALESCE(p_source, '{}'::jsonb)) <> 'object' THEN
    RAISE EXCEPTION 'p_source must be an object';
  END IF;
  v_schema := dr_index_schema_name(p_tag, p_kind);
  IF length(v_schema) > 63 OR v_schema !~ '^rel_[a-z0-9_]+$' THEN
    RAISE EXCEPTION 'the tag % gives no usable schema name (%)', p_tag, v_schema;
  END IF;

  SELECT * INTO v_old FROM dr_index_schemas WHERE tag = p_tag AND kind = p_kind FOR UPDATE;
  IF FOUND AND v_old.state = 'sealed' THEN
    RAISE EXCEPTION 'release % already has a sealed index (schema %); drop it first to rebuild', p_tag, v_old.schema_name;
  END IF;
  IF FOUND THEN
    PERFORM dr_index_drop_internal(p_tag, p_kind);
  END IF;
  IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = v_schema)
     OR EXISTS (SELECT 1 FROM dr_index_schemas WHERE schema_name = v_schema) THEN
    RAISE EXCEPTION 'schema % exists and is not the index of %', v_schema, p_tag;
  END IF;

  EXECUTE format('CREATE SCHEMA %I', v_schema);
  -- the schema's own description of its tables: the columns of catalog.model_tables / model_columns
  EXECUTE format('CREATE TABLE %I.model_tables (table_name text, data_models text[], position integer, description text, '
                 'key text[], surfaces text[])', v_schema);
  EXECUTE format('CREATE TABLE %I.model_columns (table_name text, column_name text, position integer, type text, unit text, '
                 'description text, is_key boolean, surfaces text[], value_labels jsonb, bit_labels jsonb)', v_schema);
  EXECUTE format('COMMENT ON TABLE %I.model_tables IS %L', v_schema,
                 'The tables of this release, with the data model that holds each, its description and key.');
  EXECUTE format('COMMENT ON TABLE %I.model_columns IS %L', v_schema,
                 'The columns of this release''s tables, with type, unit and description (a wide table''s per-band columns as one template row).');
  FOR t IN SELECT value FROM jsonb_array_elements(p_tables) LOOP
    v_table := t->>'name';
    IF v_table IS NULL OR v_table !~ '^[a-z][a-z0-9_]{0,62}$' OR v_table = ANY (v_seen) THEN
      RAISE EXCEPTION 'bad or repeated table name %', coalesce(v_table, '(null)');
    END IF;
    IF v_table IN ('model_tables', 'model_columns') THEN
      RAISE EXCEPTION 'table name % is the schema''s own description of its tables', v_table;
    END IF;
    IF jsonb_typeof(COALESCE(t->'model_columns', '[]'::jsonb)) <> 'array'
       OR jsonb_typeof(COALESCE(t->'data_models', '[]'::jsonb)) <> 'array'
       OR jsonb_typeof(COALESCE(t->'surfaces', '[]'::jsonb)) <> 'array' THEN
      RAISE EXCEPTION 'table %: data_models, surfaces and model_columns must be arrays', v_table;
    END IF;
    v_seen := v_seen || v_table;
    IF jsonb_typeof(t->'columns') IS DISTINCT FROM 'array' OR jsonb_array_length(t->'columns') NOT BETWEEN 1 AND 1500 THEN
      RAISE EXCEPTION 'table % needs 1 to 1500 columns', v_table;
    END IF;
    IF jsonb_typeof(COALESCE(t->'key', '[]'::jsonb)) <> 'array'
       OR (t ? 'rows' AND jsonb_typeof(t->'rows') <> 'number') THEN
      RAISE EXCEPTION 'table %: key must be an array of columns and rows a number', v_table;
    END IF;
    v_cols := '';
    v_colnames := '{}';
    FOR c IN SELECT value FROM jsonb_array_elements(t->'columns') LOOP
      IF c->>'name' IS NULL OR c->>'name' !~ '^[A-Za-z0-9_][A-Za-z0-9_.+-]{0,62}$' OR (c->>'name') = ANY (v_colnames) THEN
        RAISE EXCEPTION 'table %: bad or repeated column name %', v_table, coalesce(c->>'name', '(null)');
      END IF;
      -- the release SQL type of each model type (model.json types.*.release_sql)
      v_type := CASE c->>'type' WHEN 'int64' THEN 'bigint' WHEN 'float64' THEN 'double precision'
                                WHEN 'bool' THEN 'boolean' WHEN 'string' THEN 'text'
                                WHEN 'timestamp' THEN 'timestamp with time zone'
                                WHEN 'list' THEN 'text[]' WHEN 'list<string>' THEN 'text[]'
                                WHEN 'list<int64>' THEN 'bigint[]' WHEN 'list<float64>' THEN 'double precision[]' END;
      IF v_type IS NULL THEN
        RAISE EXCEPTION 'table %, column %: unknown type %', v_table, c->>'name', coalesce(c->>'type', '(null)');
      END IF;
      v_colnames := v_colnames || (c->>'name');
      v_cols := v_cols || CASE WHEN v_cols = '' THEN '' ELSE ', ' END || format('%I %s', c->>'name', v_type);
    END LOOP;
    IF EXISTS (SELECT 1 FROM jsonb_array_elements_text(COALESCE(t->'key', '[]'::jsonb)) k WHERE k <> ALL (v_colnames)) THEN
      RAISE EXCEPTION 'table %: a key column is not a column of the table', v_table;
    END IF;
    EXECUTE format('CREATE TABLE %I.%I (%s)', v_schema, v_table, v_cols);
    IF COALESCE(t->>'description', '') <> '' THEN
      EXECUTE format('COMMENT ON TABLE %I.%I IS %L', v_schema, v_table, t->>'description');
    END IF;
    FOR c IN SELECT value FROM jsonb_array_elements(t->'columns') LOOP
      v_comment := concat_ws(' ', NULLIF(c->>'description', ''),
                             CASE WHEN COALESCE(c->>'unit', '') <> '' THEN '[' || (c->>'unit') || ']' END);
      IF v_comment <> '' THEN
        EXECUTE format('COMMENT ON COLUMN %I.%I.%I IS %L', v_schema, v_table, c->>'name', v_comment);
      END IF;
    END LOOP;
    v_registry := v_registry || jsonb_build_object('name', v_table, 'key', COALESCE(t->'key', '[]'::jsonb),
                                                   'rows', t->'rows', 'sha256', t->'sha256',
                                                   'columns', jsonb_array_length(t->'columns'));
    v_position := v_position + 1;
    EXECUTE format('INSERT INTO %I.model_tables VALUES ($1, $2, $3, $4, $5, $6)', v_schema)
      USING v_table,
            COALESCE((SELECT array_agg(x ORDER BY o) FROM jsonb_array_elements_text(t->'data_models') WITH ORDINALITY AS d(x, o)),
                     ARRAY[p_data_model]),
            v_position, NULLIF(t->>'description', ''),
            COALESCE((SELECT array_agg(x ORDER BY o) FROM jsonb_array_elements_text(t->'key') WITH ORDINALITY AS k(x, o)), '{}'),
            COALESCE((SELECT array_agg(x ORDER BY o) FROM jsonb_array_elements_text(t->'surfaces') WITH ORDINALITY AS u(x, o)),
                     ARRAY['release']);
    EXECUTE format('INSERT INTO %I.model_columns '
                   'SELECT $1, m.value->>''name'', m.o::integer, m.value->>''type'', NULLIF(m.value->>''unit'', ''''), '
                   '       NULLIF(m.value->>''description'', ''''), (m.value->>''name'') = ANY ($2), '
                   '       COALESCE((SELECT array_agg(x ORDER BY n) FROM jsonb_array_elements_text(m.value->''surfaces'') WITH ORDINALITY AS u(x, n)), $3), '
                   '       NULLIF(m.value->''value_labels'', ''null''::jsonb), NULLIF(m.value->''bit_labels'', ''null''::jsonb) '
                   'FROM jsonb_array_elements($4) WITH ORDINALITY AS m(value, o)', v_schema)
      USING v_table,
            COALESCE((SELECT array_agg(x) FROM jsonb_array_elements_text(t->'key') AS k(x)), '{}'),
            COALESCE((SELECT array_agg(x ORDER BY o) FROM jsonb_array_elements_text(t->'surfaces') WITH ORDINALITY AS u(x, o)),
                     ARRAY['release']),
            COALESCE(t->'model_columns', t->'columns');
  END LOOP;
  EXECUTE format('COMMENT ON SCHEMA %I IS %L', v_schema,
                 format('CAMPFIRE data release %s (data model %s): its tables as published. Read-only.', p_tag, p_data_model));

  INSERT INTO dr_index_schemas (tag, kind, schema_name, data_model, state, tables, source)
  VALUES (p_tag, p_kind, v_schema, p_data_model, 'loading', v_registry, COALESCE(p_source, '{}'::jsonb));
  RETURN v_schema;
END;
$$;

COMMENT ON FUNCTION public.dr_index_begin(text, text, text, jsonb, jsonb) IS 'Create the index schema of a data release (rel_<tag>) and its empty tables from the columns the release''s files declare, with model_tables and model_columns (the columns of catalog.model_tables / model_columns) filled from the release''s data-model document. Followed by dr_index_load per batch of rows and dr_index_seal. A load that stopped halfway is started over; a sealed index must be dropped first (dr_index_drop). Admin only; spectroscopy releases with a bundle.';

REVOKE ALL ON FUNCTION public.dr_index_begin(text, text, text, jsonb, jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_index_begin(text, text, text, jsonb, jsonb) TO authenticated, service_role;


-- dr_index_load(tag, kind, table, rows): insert a batch of rows, a JSON array
-- of objects keyed by column name, into a table of an index being loaded.
CREATE OR REPLACE FUNCTION public.dr_index_load(p_tag text, p_kind text, p_table text, p_rows jsonb)
RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
SET statement_timeout = '120s'
AS $$
DECLARE
  i dr_index_schemas%ROWTYPE;
  n integer;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO i FROM dr_index_schemas WHERE tag = p_tag AND kind = p_kind FOR SHARE;
  IF NOT FOUND THEN RAISE EXCEPTION 'release % has no index being loaded (dr_index_begin first)', p_tag; END IF;
  IF i.state <> 'loading' THEN
    RAISE EXCEPTION 'the index of % is %; it takes no more rows', p_tag, i.state;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM jsonb_array_elements(i.tables) t WHERE t->>'name' = p_table) THEN
    RAISE EXCEPTION 'the index of % has no table %', p_tag, coalesce(p_table, '(null)');
  END IF;
  IF p_rows IS NULL OR jsonb_typeof(p_rows) <> 'array' THEN
    RAISE EXCEPTION 'p_rows must be a JSON array of rows';
  END IF;
  EXECUTE format('INSERT INTO %1$I.%2$I SELECT * FROM jsonb_populate_recordset(NULL::%1$I.%2$I, $1)', i.schema_name, p_table)
    USING p_rows;
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END;
$$;

COMMENT ON FUNCTION public.dr_index_load(text, text, text, jsonb) IS 'Insert a batch of rows (a JSON array of objects keyed by column name) into a table of a release index being loaded. Admin only.';

REVOKE ALL ON FUNCTION public.dr_index_load(text, text, text, jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_index_load(text, text, text, jsonb) TO authenticated, service_role;


-- Who may read a release's index schema directly (the public SQL login does;
-- the portal goes through release_query, which checks the release itself):
-- anon, authenticated and campfire_reader while the release is published or
-- retired, nobody otherwise. Called when the index is sealed and whenever the
-- release's state changes (dr_publish, dr_withdraw), so an index built before
-- publication, or one of a withdrawn release, is closed to them.
CREATE OR REPLACE FUNCTION public.dr_index_reader_grants(p_tag text)
RETURNS void
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_schema text;
  v_open boolean;
BEGIN
  SELECT x.schema_name INTO v_schema FROM dr_index_schemas x
   WHERE x.tag = p_tag AND x.kind = 'release' AND x.state = 'sealed';
  IF v_schema IS NULL THEN RETURN; END IF;
  SELECT r.state IN ('published', 'retired') INTO v_open FROM dr_releases r WHERE r.tag = p_tag;
  EXECUTE format('REVOKE ALL ON SCHEMA %I FROM anon, authenticated, campfire_reader', v_schema);
  EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA %I FROM anon, authenticated, campfire_reader', v_schema);
  IF COALESCE(v_open, false) THEN
    EXECUTE format('GRANT USAGE ON SCHEMA %I TO anon, authenticated, campfire_reader', v_schema);
    EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA %I TO anon, authenticated, campfire_reader', v_schema);
  END IF;
END;
$$;

REVOKE ALL ON FUNCTION public.dr_index_reader_grants(text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.dr_index_reader_grants(text) TO service_role;


-- dr_index_seal(tag, kind): finish a load. Every table must hold the number
-- of rows its file declared. Adds each table's key and an index on every
-- column that is another table's key (the joins a reader makes), analyzes,
-- rejects later writes, hands the schema to campfire_release_owner and
-- grants SELECT to the reading roles.
CREATE OR REPLACE FUNCTION public.dr_index_seal(p_tag text, p_kind text)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
SET statement_timeout = '600s'
AS $$
DECLARE
  i dr_index_schemas%ROWTYPE;
  t jsonb;
  v_table text;
  v_key text[];
  v_join text[];
  v_col text;
  n bigint;
  v_counts jsonb := '{}'::jsonb;
BEGIN
  PERFORM dr_require_admin();
  -- a snapshot is sealed by its own function, with row rules; sealed here it
  -- would be the whole frozen catalog with none
  IF p_kind IS DISTINCT FROM 'release' THEN RAISE EXCEPTION 'dr_index_seal seals a release index, not a %', p_kind; END IF;
  SELECT * INTO i FROM dr_index_schemas WHERE tag = p_tag AND kind = p_kind FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'release % has no index being loaded', p_tag; END IF;
  IF i.state <> 'loading' THEN RAISE EXCEPTION 'the index of % is already %', p_tag, i.state; END IF;

  -- the columns readers join on: every column that is (part of) a table's key
  SELECT COALESCE(array_agg(DISTINCT k), '{}') INTO v_join
  FROM jsonb_array_elements(i.tables) x, jsonb_array_elements_text(x->'key') k;

  FOR t IN SELECT value FROM jsonb_array_elements(i.tables) LOOP
    v_table := t->>'name';
    EXECUTE format('SELECT count(*) FROM %I.%I', i.schema_name, v_table) INTO n;
    IF jsonb_typeof(t->'rows') = 'number' AND n <> (t->>'rows')::bigint THEN
      RAISE EXCEPTION 'table % of % holds % rows; its file declares %', v_table, p_tag, n, t->>'rows';
    END IF;
    v_counts := v_counts || jsonb_build_object(v_table, n);
    SELECT COALESCE(array_agg(k ORDER BY ord), '{}') INTO v_key
    FROM jsonb_array_elements_text(t->'key') WITH ORDINALITY AS k(k, ord);
    IF array_length(v_key, 1) > 0 THEN
      EXECUTE format('ALTER TABLE %I.%I ADD PRIMARY KEY (%s)', i.schema_name, v_table,
                     (SELECT string_agg(format('%I', k), ', ' ORDER BY ord) FROM unnest(v_key) WITH ORDINALITY AS k(k, ord)));
    END IF;
    FOR v_col IN
      SELECT a.attname FROM pg_attribute a
      WHERE a.attrelid = format('%I.%I', i.schema_name, v_table)::regclass AND a.attnum > 0 AND NOT a.attisdropped
        AND a.attname = ANY (v_join) AND a.attname IS DISTINCT FROM v_key[1]
      ORDER BY a.attnum
    LOOP
      EXECUTE format('CREATE INDEX ON %I.%I (%I)', i.schema_name, v_table, v_col);
    END LOOP;
    EXECUTE format('ANALYZE %I.%I', i.schema_name, v_table);
    EXECUTE format('CREATE TRIGGER sealed_rows BEFORE INSERT OR UPDATE OR DELETE ON %I.%I FOR EACH STATEMENT EXECUTE FUNCTION public.dr_index_reject_write()', i.schema_name, v_table);
    EXECUTE format('CREATE TRIGGER sealed_truncate BEFORE TRUNCATE ON %I.%I FOR EACH STATEMENT EXECUTE FUNCTION public.dr_index_reject_write()', i.schema_name, v_table);
  END LOOP;
  -- the schema's description of its tables (dr_index_begin), read-only like them
  FOREACH v_table IN ARRAY ARRAY['model_tables', 'model_columns'] LOOP
    IF to_regclass(format('%I.%I', i.schema_name, v_table)) IS NULL THEN CONTINUE; END IF;
    EXECUTE format('ANALYZE %I.%I', i.schema_name, v_table);
    EXECUTE format('CREATE TRIGGER sealed_rows BEFORE INSERT OR UPDATE OR DELETE ON %I.%I FOR EACH STATEMENT EXECUTE FUNCTION public.dr_index_reject_write()', i.schema_name, v_table);
    EXECUTE format('CREATE TRIGGER sealed_truncate BEFORE TRUNCATE ON %I.%I FOR EACH STATEMENT EXECUTE FUNCTION public.dr_index_reject_write()', i.schema_name, v_table);
  END LOOP;

  -- reading roles: SELECT and nothing else, whatever the default privileges
  -- gave. The service role always; the public roles only while the release is
  -- readable (dr_index_reader_grants, below, after the row is sealed).
  EXECUTE format('REVOKE ALL ON SCHEMA %I FROM PUBLIC, anon, authenticated, service_role', i.schema_name);
  EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA %I FROM PUBLIC, anon, authenticated, service_role', i.schema_name);
  EXECUTE format('GRANT USAGE ON SCHEMA %I TO service_role', i.schema_name);
  EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA %I TO service_role', i.schema_name);
  -- the owner: a role nobody logs in as
  EXECUTE format('ALTER SCHEMA %I OWNER TO campfire_release_owner', i.schema_name);
  FOR t IN SELECT value FROM jsonb_array_elements(i.tables) LOOP
    EXECUTE format('ALTER TABLE %I.%I OWNER TO campfire_release_owner', i.schema_name, t->>'name');
  END LOOP;
  FOREACH v_table IN ARRAY ARRAY['model_tables', 'model_columns'] LOOP
    IF to_regclass(format('%I.%I', i.schema_name, v_table)) IS NOT NULL THEN
      EXECUTE format('ALTER TABLE %I.%I OWNER TO campfire_release_owner', i.schema_name, v_table);
    END IF;
  END LOOP;

  UPDATE dr_index_schemas SET state = 'sealed', sealed_at = now() WHERE tag = p_tag AND kind = p_kind;
  PERFORM dr_index_reader_grants(p_tag);
  RETURN jsonb_build_object('tag', p_tag, 'schema', i.schema_name, 'data_model', i.data_model, 'rows', v_counts);
END;
$$;

COMMENT ON FUNCTION public.dr_index_seal(text, text) IS 'Seal the index schema of a data release after its rows are loaded: row counts checked against the files'' declarations, keys and join indexes added, writes rejected by trigger (model_tables and model_columns too), the schema owned by campfire_release_owner, SELECT granted to service_role, and to anon, authenticated and campfire_reader while the release is published or retired (dr_index_reader_grants). Refuses any kind but release. Admin only.';

REVOKE ALL ON FUNCTION public.dr_index_seal(text, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_index_seal(text, text) TO authenticated, service_role;


-- dr_index_drop(tag, kind): drop a release's index schema, sealed or not. The
-- release itself loses nothing: the index is rebuilt from its files.
CREATE OR REPLACE FUNCTION public.dr_index_drop(p_tag text, p_kind text)
RETURNS text[]
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
BEGIN
  PERFORM dr_require_admin();
  IF p_kind IS NULL THEN RAISE EXCEPTION 'p_kind is required'; END IF;
  RETURN dr_index_drop_internal(p_tag, p_kind);
END;
$$;

COMMENT ON FUNCTION public.dr_index_drop(text, text) IS 'Drop the index schema of a data release (to rebuild it from the release''s files). Admin only.';

REVOKE ALL ON FUNCTION public.dr_index_drop(text, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_index_drop(text, text) TO authenticated, service_role;


-- ---------------------------------------------------------------------------
-- The snapshot of a release: snap_<tag>, the whole frozen catalog (public and
-- proprietary programs) as it stood at the freeze, for the accounts that can
-- read proprietary data in it (dr_snapshot_readable: admins and members of a
-- program proprietary at the freeze; nobody else reads any of it).
-- Unlike the release schema it is copied from the frozen rows (dr_*), which
-- hold what no public file does, and it carries row-level rules: each table's
-- policy is the live table's read rule, so a member sees in a snapshot what
-- the live site showed them. The data is frozen, and so is which programs
-- were public: a program public at the freeze is every account's, one
-- proprietary then stays its members' (readable_program_slugs with the
-- programs public at the freeze), even after its embargo ends in the live
-- archive, so an account without membership reads the same snapshot every
-- time; a program made public later reaches everyone through the next
-- release. Membership is decided when the rows are asked for: a member added
-- later sees their program, a removed one does not. Tables keep the live names and the columns
-- of the day, without `tag`. Sealed like a release schema (write triggers,
-- campfire_release_owner), SELECT to authenticated and service_role only:
-- never anon, never campfire_reader. Once the frozen rows are gone a snapshot
-- exists nowhere else, so it has a dump: dr_snapshot_describe and
-- dr_snapshot_dump_page read it out whole for `campfire dr snapshot --dump`,
-- and dr_snapshot_restore_begin / dr_index_load / dr_snapshot_restore_seal
-- put a dump back, under the same rules. check_dr_snapshot.sql is the guard.
-- ---------------------------------------------------------------------------
-- The checks every snapshot write shares: the release, its schema name, and
-- no sealed snapshot in the way (a load that stopped halfway is dropped).
CREATE OR REPLACE FUNCTION public.dr_snapshot_prepare(p_tag text)
RETURNS text
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  r dr_releases%ROWTYPE;
  v_old dr_index_schemas%ROWTYPE;
  v_schema text;
BEGIN
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.scope IS DISTINCT FROM 'nirspec' THEN
    RAISE EXCEPTION 'release % is an imaging release; it has no snapshot', p_tag;
  END IF;
  IF r.state IN ('draft', 'freezing', 'failed', 'withdrawn', 'purging') THEN
    RAISE EXCEPTION 'release % is %; it has no snapshot', p_tag, r.state;
  END IF;
  v_schema := dr_index_schema_name(p_tag, 'snapshot');
  IF length(v_schema) > 63 OR v_schema !~ '^snap_[a-z0-9_]+$' THEN
    RAISE EXCEPTION 'the tag % gives no usable schema name (%)', p_tag, v_schema;
  END IF;
  SELECT * INTO v_old FROM dr_index_schemas WHERE tag = p_tag AND kind = 'snapshot' FOR UPDATE;
  IF FOUND AND v_old.state = 'sealed' THEN
    RAISE EXCEPTION 'release % already has a sealed snapshot (schema %); drop it first to rebuild', p_tag, v_old.schema_name;
  END IF;
  IF FOUND THEN
    PERFORM dr_index_drop_internal(p_tag, 'snapshot');
  END IF;
  IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = v_schema)
     OR EXISTS (SELECT 1 FROM dr_index_schemas WHERE schema_name = v_schema) THEN
    RAISE EXCEPTION 'schema % exists and is not the snapshot of %', v_schema, p_tag;
  END IF;
  EXECUTE format('CREATE SCHEMA %I', v_schema);
  EXECUTE format('COMMENT ON SCHEMA %I IS %L', v_schema,
                 format('CAMPFIRE snapshot %s: the catalog as it stood at the freeze, proprietary programs included. Read-only; rows follow program membership.', p_tag));
  RETURN v_schema;
END;
$$;

REVOKE ALL ON FUNCTION public.dr_snapshot_prepare(text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.dr_snapshot_prepare(text) TO service_role;


-- Seal a snapshot whose tables are filled (copied or restored): row counts
-- against the registry, keys and indexes, the row-level rules, the write
-- triggers, the grants and the owner. Internal.
CREATE OR REPLACE FUNCTION public.dr_snapshot_seal_internal(p_tag text)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
SET statement_timeout = '900s'
AS $$
DECLARE
  i dr_index_schemas%ROWTYPE;
  t jsonb;
  src record;
  v_table text;
  v_key text[];
  v_col text;
  n bigint;
  v_counts jsonb := '{}'::jsonb;
  v_public text[];
  v_body text;
  -- "not a share-link account" and "a program the caller may read"
  c_member text;
  c_slugs text;
  c_admin constant text := '(SELECT public.is_admin())';
BEGIN
  SELECT * INTO i FROM dr_index_schemas WHERE tag = p_tag AND kind = 'snapshot' FOR UPDATE;
  IF NOT FOUND OR i.state <> 'loading' THEN
    RAISE EXCEPTION 'release % has no snapshot being loaded', p_tag;
  END IF;
  -- A snapshot keeps the visibility of its freeze: the programs public then
  -- (dr_public_programs' rule, every frozen spectrum of the program public,
  -- read from the snapshot's own frozen spectra so a snapshot restored from
  -- its dump seals the same) are every account's; a program proprietary then
  -- stays its members' (and admins'), even once the live program is public.
  -- Someone without membership reads the same snapshot every time; a program
  -- made public later reaches everyone through the next release. Membership
  -- is read at the request. The list is written into the policies.
  EXECUTE format('SELECT COALESCE(array_agg(program_slug ORDER BY program_slug), ''{}''::text[])
                    FROM (SELECT program_slug FROM %I.spectra GROUP BY program_slug HAVING bool_and(is_public)) t',
                 i.schema_name) INTO v_public;
  c_slugs := format('(SELECT public.readable_program_slugs(%L::text[]))', v_public);
  -- a snapshot is for the accounts that can read proprietary data in it
  -- (dr_snapshot_readable: admins, members of a program proprietary at the
  -- freeze); every table's rule starts with it, so nothing of a snapshot,
  -- shutters included, is read by anyone else
  c_member := format('((SELECT NOT public.is_link_account()) AND (SELECT public.dr_snapshot_readable(%L)))', p_tag);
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
  -- looked up inside this schema and the programs public at the freeze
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
      ('line_fits', format('%s AND EXISTS (SELECT 1 FROM %I.spectra s WHERE s.spectrum_id = line_fits.spectrum_id)', c_member, i.schema_name)),
      ('lines',     format('%s AND EXISTS (SELECT 1 FROM %I.spectra s WHERE s.spectrum_id = lines.spectrum_id)', c_member, i.schema_name)),
      ('catalog_matches', format('%s AND object_id IS NOT NULL AND EXISTS (SELECT 1 FROM %I.objects o WHERE o.object_id = catalog_matches.object_id)', c_member, i.schema_name)),
      ('photometry', format('%s AND EXISTS (SELECT 1 FROM %I.catalog_matches p WHERE p.match_id = photometry.match_id)', c_member, i.schema_name)),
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
  -- An object's lists, counts and identifiers cover every program of the
  -- freeze: a reader of some of its programs gets them scoped to the spectra
  -- they can read (dr_snapshot_scope_objects, through snapshot_query), never
  -- the stored values. So authenticated may select every column of objects
  -- but these; the scoped values are computed by the snapshot's own copy of
  -- the live catalog's object_scoped_aggregates (the same body, pointed at
  -- this schema's tables).
  EXECUTE format('REVOKE SELECT ON %I.objects FROM authenticated', i.schema_name);
  EXECUTE format('GRANT SELECT (%s) ON %I.objects TO authenticated',
                 (SELECT string_agg(format('%I', a.attname), ', ' ORDER BY a.attnum) FROM pg_attribute a
                   WHERE a.attrelid = format('%I.objects', i.schema_name)::regclass AND a.attnum > 0 AND NOT a.attisdropped
                     AND NOT (a.attname = ANY (public.dr_snapshot_scoped_columns()))),
                 i.schema_name);
  v_body := (SELECT p.prosrc FROM pg_proc p WHERE p.oid = 'public.object_scoped_aggregates(integer, text[], boolean)'::regprocedure);
  IF v_body NOT LIKE '%public.objects o%' OR v_body NOT LIKE '%public.targets t%' OR v_body NOT LIKE '%public.spectra s%' THEN
    RAISE EXCEPTION 'object_scoped_aggregates no longer reads public.objects / targets / spectra: the snapshot''s copy cannot be made';
  END IF;
  v_body := replace(replace(replace(v_body, 'public.objects ', format('%I.objects ', i.schema_name)),
                            'public.targets ', format('%I.targets ', i.schema_name)),
                    'public.spectra ', format('%I.spectra ', i.schema_name));
  EXECUTE format($f$CREATE OR REPLACE FUNCTION %I.object_scoped_aggregates(p_object_id integer, p_program_slugs text[], p_include_unpublished boolean DEFAULT false)
    RETURNS TABLE(programs text[], gratings text[], observations text[], n_targets integer, n_spectra integer,
                  max_snr double precision, max_exposure_time double precision)
    LANGUAGE sql STABLE ROWS 1 AS %L$f$, i.schema_name, v_body);
  EXECUTE format('REVOKE ALL ON FUNCTION %I.object_scoped_aggregates(integer, text[], boolean) FROM PUBLIC', i.schema_name);
  EXECUTE format('ALTER SCHEMA %I OWNER TO campfire_release_owner', i.schema_name);
  FOR t IN SELECT value FROM jsonb_array_elements(i.tables) LOOP
    EXECUTE format('ALTER TABLE %I.%I OWNER TO campfire_release_owner', i.schema_name, t->>'name');
  END LOOP;

  UPDATE dr_index_schemas SET state = 'sealed', sealed_at = now() WHERE tag = p_tag AND kind = 'snapshot';
  RETURN jsonb_build_object('tag', p_tag, 'schema', i.schema_name, 'rows', v_counts);
END;
$$;

REVOKE ALL ON FUNCTION public.dr_snapshot_seal_internal(text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.dr_snapshot_seal_internal(text) TO service_role;


-- dr_snapshot_build(tag): copy the frozen rows of a release into snap_<tag>
-- and seal it.
CREATE OR REPLACE FUNCTION public.dr_snapshot_build(p_tag text)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
SET statement_timeout = '900s'
AS $$
DECLARE
  v_schema text;
  src record;
  v_cols text;
  v_key text[];
  n bigint;
  v_tables jsonb := '[]'::jsonb;
BEGIN
  PERFORM dr_require_admin();
  IF NOT EXISTS (SELECT 1 FROM dr_spectra WHERE tag = p_tag) THEN
    RAISE EXCEPTION 'release % holds no frozen spectra; a snapshot is copied from the frozen rows (or restored from its dump)', p_tag;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM dr_programs WHERE tag = p_tag) THEN
    RAISE EXCEPTION 'release % was frozen before programs, observations and shutters were frozen with it; re-freeze it', p_tag;
  END IF;
  v_schema := dr_snapshot_prepare(p_tag);

  -- the frozen tables, without `tag`
  FOR src IN
    SELECT * FROM (VALUES
      (1, 'dr_objects', 'objects'), (2, 'dr_targets', 'targets'), (3, 'dr_spectra', 'spectra'),
      (4, 'dr_line_fits', 'line_fits'), (5, 'dr_lines', 'lines'),
      (6, 'dr_catalog_matches', 'catalog_matches'), (7, 'dr_photometry', 'photometry'),
      (8, 'dr_manifest', 'manifest'), (9, 'dr_programs', 'programs'), (10, 'dr_observations', 'observations'),
      (11, 'dr_shutters', 'shutters')
    ) AS v(ord, source, name) ORDER BY ord
  LOOP
    SELECT string_agg(format('%I', a.attname), ', ' ORDER BY a.attnum) INTO v_cols
    FROM pg_attribute a
    WHERE a.attrelid = ('public.' || src.source)::regclass AND a.attnum > 0 AND NOT a.attisdropped
      AND NOT (src.source LIKE 'dr\_%' AND a.attname = 'tag');
    EXECUTE format('CREATE TABLE %I.%I AS SELECT %s FROM public.%I t WHERE t.tag = %L', v_schema, src.name, v_cols, src.source, p_tag);
    GET DIAGNOSTICS n = ROW_COUNT;
    -- the source's key, without `tag`
    SELECT COALESCE(array_agg(a.attname::text ORDER BY k.ord), '{}') INTO v_key
    FROM pg_index x
    CROSS JOIN LATERAL unnest(x.indkey) WITH ORDINALITY AS k(attnum, ord)
    JOIN pg_attribute a ON a.attrelid = x.indrelid AND a.attnum = k.attnum
    WHERE x.indrelid = ('public.' || src.source)::regclass AND x.indisprimary
      AND NOT (src.source LIKE 'dr\_%' AND a.attname = 'tag');
    v_tables := v_tables || jsonb_build_object('name', src.name, 'key', to_jsonb(v_key), 'rows', n);
  END LOOP;

  INSERT INTO dr_index_schemas (tag, kind, schema_name, data_model, state, tables, source)
  VALUES (p_tag, 'snapshot', v_schema, 'workspace/1', 'loading', v_tables,
          jsonb_build_object('from', 'frozen rows', 'frozen_at', (SELECT frozen_at FROM dr_releases WHERE tag = p_tag)));
  RETURN dr_snapshot_seal_internal(p_tag);
END;
$$;

COMMENT ON FUNCTION public.dr_snapshot_build(text) IS 'Build the snapshot schema of a spectroscopy release (snap_<tag>): the frozen catalog of every program, copied from the frozen rows, sealed, with each table''s row-level rule the live table''s over the programs public at the freeze (membership as of the request). SELECT to authenticated and service_role only. Dropped with dr_index_drop(tag, ''snapshot''). Admin only.';

REVOKE ALL ON FUNCTION public.dr_snapshot_build(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_snapshot_build(text) TO authenticated, service_role;


-- dr_snapshot_describe(tag): the tables of a sealed snapshot with their keys,
-- row counts and typed columns: the header of its dump.
CREATE OR REPLACE FUNCTION public.dr_snapshot_describe(p_tag text)
RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  i dr_index_schemas%ROWTYPE;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO i FROM dr_index_schemas WHERE tag = p_tag AND kind = 'snapshot';
  IF NOT FOUND OR i.state <> 'sealed' THEN RAISE EXCEPTION 'release % has no sealed snapshot', p_tag; END IF;
  RETURN (
    SELECT jsonb_agg(jsonb_build_object(
             'name', x->>'name', 'key', x->'key', 'rows', x->'rows',
             'columns', (SELECT jsonb_agg(jsonb_build_object('name', a.attname, 'type', format_type(a.atttypid, a.atttypmod)) ORDER BY a.attnum)
                         FROM pg_attribute a
                         WHERE a.attrelid = format('%I.%I', i.schema_name, x->>'name')::regclass AND a.attnum > 0 AND NOT a.attisdropped))
           ORDER BY ord)
    FROM jsonb_array_elements(i.tables) WITH ORDINALITY AS t(x, ord));
END;
$$;

COMMENT ON FUNCTION public.dr_snapshot_describe(text) IS 'The tables of a sealed snapshot (name, key, rows, typed columns): the header of its dump. Admin only.';

REVOKE ALL ON FUNCTION public.dr_snapshot_describe(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_snapshot_describe(text) TO authenticated, service_role;


-- dr_snapshot_dump_page(tag, table, offset, limit): rows of a sealed
-- snapshot table as JSON objects, every program's, in a fixed order (the
-- table never changes, so offset paging is stable).
CREATE OR REPLACE FUNCTION public.dr_snapshot_dump_page(p_tag text, p_table text, p_offset bigint, p_limit integer)
RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
SET statement_timeout = '120s'
AS $$
DECLARE
  i dr_index_schemas%ROWTYPE;
  v_rows jsonb;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO i FROM dr_index_schemas WHERE tag = p_tag AND kind = 'snapshot';
  IF NOT FOUND OR i.state <> 'sealed' THEN RAISE EXCEPTION 'release % has no sealed snapshot', p_tag; END IF;
  IF NOT EXISTS (SELECT 1 FROM jsonb_array_elements(i.tables) t WHERE t->>'name' = p_table) THEN
    RAISE EXCEPTION 'the snapshot of % has no table %', p_tag, coalesce(p_table, '(null)');
  END IF;
  IF p_offset IS NULL OR p_offset < 0 OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 20000 THEN
    RAISE EXCEPTION 'offset must be >= 0 and limit between 1 and 20000';
  END IF;
  EXECUTE format('SELECT COALESCE(jsonb_agg(q.j ORDER BY q.rn), ''[]''::jsonb) FROM (SELECT to_jsonb(t) AS j, row_number() OVER (ORDER BY t.ctid) AS rn FROM %I.%I t ORDER BY t.ctid OFFSET $1 LIMIT $2) q',
                 i.schema_name, p_table)
    INTO v_rows USING p_offset, p_limit;
  RETURN v_rows;
END;
$$;

COMMENT ON FUNCTION public.dr_snapshot_dump_page(text, text, bigint, integer) IS 'A page of rows of a sealed snapshot table as JSON objects, every program''s, for the snapshot''s dump. Admin only.';

REVOKE ALL ON FUNCTION public.dr_snapshot_dump_page(text, text, bigint, integer) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_snapshot_dump_page(text, text, bigint, integer) TO authenticated, service_role;


-- dr_snapshot_dump_set(tag, dump): record where the dump of a sealed snapshot
-- was written: {<table>: {storage_key, sha256, rows}} under dr/<tag>/snapshot/.
CREATE OR REPLACE FUNCTION public.dr_snapshot_dump_set(p_tag text, p_dump jsonb)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  t record;
BEGIN
  PERFORM dr_require_admin();
  IF p_dump IS NULL OR jsonb_typeof(p_dump) <> 'object' THEN
    RAISE EXCEPTION 'p_dump must be an object {<table>: {storage_key, sha256, rows}}';
  END IF;
  FOR t IN SELECT key, value FROM jsonb_each(p_dump) LOOP
    IF t.value->>'storage_key' IS NULL
       OR t.value->>'storage_key' !~ ('^dr/' || p_tag || '/snapshot/[0-9a-f]{16}/[a-z_]{1,63}\.jsonl\.gz$')
       OR t.value->>'sha256' IS NULL OR t.value->>'sha256' !~ '^sha256:[0-9a-f]{64}$' THEN
      RAISE EXCEPTION 'table % of the dump must live at dr/%/snapshot/<16 hex>/<table>.jsonl.gz with a sha256', t.key, p_tag;
    END IF;
  END LOOP;
  UPDATE dr_index_schemas SET source = source || jsonb_build_object('dump', p_dump, 'dumped_at', now())
   WHERE tag = p_tag AND kind = 'snapshot' AND state = 'sealed';
  IF NOT FOUND THEN RAISE EXCEPTION 'release % has no sealed snapshot', p_tag; END IF;
  RETURN p_dump;
END;
$$;

COMMENT ON FUNCTION public.dr_snapshot_dump_set(text, jsonb) IS 'Record the dump files of a sealed snapshot ({<table>: {storage_key, sha256, rows}} under dr/<tag>/snapshot/). Admin only.';

REVOKE ALL ON FUNCTION public.dr_snapshot_dump_set(text, jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_snapshot_dump_set(text, jsonb) TO authenticated, service_role;


-- dr_snapshot_restore_begin(tag, tables, source): create the empty tables of
-- a snapshot from its dump's header (dr_snapshot_describe's output). Rows
-- follow through dr_index_load(tag, 'snapshot', table, rows), then
-- dr_snapshot_restore_seal. Column types must be built-in types.
CREATE OR REPLACE FUNCTION public.dr_snapshot_restore_begin(p_tag text, p_tables jsonb, p_source jsonb DEFAULT '{}'::jsonb)
RETURNS text
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
SET statement_timeout = '120s'
AS $$
DECLARE
  v_schema text;
  t jsonb;
  c jsonb;
  v_cols text;
  v_names text[];
  v_type regtype;
  v_tables jsonb := '[]'::jsonb;
BEGIN
  PERFORM dr_require_admin();
  IF p_tables IS NULL OR jsonb_typeof(p_tables) <> 'array' THEN
    RAISE EXCEPTION 'p_tables must be the array dr_snapshot_describe returns';
  END IF;
  IF (SELECT array_agg(x->>'name' ORDER BY x->>'name') FROM jsonb_array_elements(p_tables) x)
     IS DISTINCT FROM ARRAY['catalog_matches', 'line_fits', 'lines', 'manifest', 'objects', 'observations',
                            'photometry', 'programs', 'shutters', 'spectra', 'targets'] THEN
    RAISE EXCEPTION 'a snapshot holds exactly the eleven catalog tables';
  END IF;
  v_schema := dr_snapshot_prepare(p_tag);
  FOR t IN SELECT value FROM jsonb_array_elements(p_tables) LOOP
    IF jsonb_typeof(t->'columns') IS DISTINCT FROM 'array' OR jsonb_array_length(t->'columns') NOT BETWEEN 1 AND 1500
       OR jsonb_typeof(COALESCE(t->'key', '[]'::jsonb)) <> 'array' THEN
      RAISE EXCEPTION 'table %: columns and key must be arrays', t->>'name';
    END IF;
    v_cols := '';
    v_names := '{}';
    FOR c IN SELECT value FROM jsonb_array_elements(t->'columns') LOOP
      IF c->>'name' IS NULL OR c->>'name' !~ '^[a-z_][a-z0-9_]{0,62}$' OR (c->>'name') = ANY (v_names) THEN
        RAISE EXCEPTION 'table %: bad or repeated column name %', t->>'name', coalesce(c->>'name', '(null)');
      END IF;
      -- a built-in type by its SQL name (integer, text[], timestamp with time zone, ...)
      IF c->>'type' IS NULL OR c->>'type' !~ '^[a-z][a-z0-9 ]{0,40}(\([0-9, ]{1,12}\))?(\[\])?$' THEN
        RAISE EXCEPTION 'table %, column %: bad type %', t->>'name', c->>'name', coalesce(c->>'type', '(null)');
      END IF;
      v_type := to_regtype(c->>'type');
      IF v_type IS NULL OR (SELECT ns.nspname FROM pg_type ty JOIN pg_namespace ns ON ns.oid = ty.typnamespace WHERE ty.oid = v_type) <> 'pg_catalog' THEN
        RAISE EXCEPTION 'table %, column %: % is not a built-in type', t->>'name', c->>'name', c->>'type';
      END IF;
      v_names := v_names || (c->>'name');
      v_cols := v_cols || CASE WHEN v_cols = '' THEN '' ELSE ', ' END || format('%I %s', c->>'name', c->>'type');      -- validated above
    END LOOP;
    IF EXISTS (SELECT 1 FROM jsonb_array_elements_text(COALESCE(t->'key', '[]'::jsonb)) k WHERE k <> ALL (v_names)) THEN
      RAISE EXCEPTION 'table %: a key column is not a column of the table', t->>'name';
    END IF;
    EXECUTE format('CREATE TABLE %I.%I (%s)', v_schema, t->>'name', v_cols);
    v_tables := v_tables || jsonb_build_object('name', t->>'name', 'key', COALESCE(t->'key', '[]'::jsonb), 'rows', t->'rows');
  END LOOP;
  INSERT INTO dr_index_schemas (tag, kind, schema_name, data_model, state, tables, source)
  VALUES (p_tag, 'snapshot', v_schema, 'workspace/1', 'loading', v_tables,
          jsonb_build_object('from', 'dump') || COALESCE(p_source, '{}'::jsonb));
  RETURN v_schema;
END;
$$;

COMMENT ON FUNCTION public.dr_snapshot_restore_begin(text, jsonb, jsonb) IS 'Create the empty tables of a snapshot from its dump''s header, to restore it: rows follow through dr_index_load(tag, ''snapshot'', table, rows), then dr_snapshot_restore_seal. Admin only.';

REVOKE ALL ON FUNCTION public.dr_snapshot_restore_begin(text, jsonb, jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_snapshot_restore_begin(text, jsonb, jsonb) TO authenticated, service_role;


-- dr_snapshot_restore_seal(tag): seal a restored snapshot (row counts
-- against the dump's, then the same keys, rules, triggers and grants).
CREATE OR REPLACE FUNCTION public.dr_snapshot_restore_seal(p_tag text)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
SET statement_timeout = '900s'
AS $$
BEGIN
  PERFORM dr_require_admin();
  RETURN dr_snapshot_seal_internal(p_tag);
END;
$$;

COMMENT ON FUNCTION public.dr_snapshot_restore_seal(text) IS 'Seal a snapshot restored from its dump: row counts checked, keys, row-level rules, write triggers and grants as dr_snapshot_build applies them. Admin only.';

REVOKE ALL ON FUNCTION public.dr_snapshot_restore_seal(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_snapshot_restore_seal(text) TO authenticated, service_role;


-- ---------------------------------------------------------------------------
-- Queries over a release schema (rel_<tag>): the predicate tree of the live
-- catalog (catalog_query_node_sql above), compiled against the release's own
-- tables and columns. The whitelist is read from the schema itself, so a
-- release is filtered by the columns of its day; how its tables join is a
-- property of its data model (release_query_correlations). The schema is
-- always named explicitly (catalog 'rel:<schema>' inside the compiler),
-- never chosen through the search path. release_query is the one entry
-- point, and the only catalog function anon may call: a release is public
-- and the same for every reader, so it runs as its owner and reads nothing
-- but the sealed schema of a release public.releases lists.
-- check_release_query.sql is the guard.
-- ---------------------------------------------------------------------------

-- table -> column -> type for a release or snapshot schema, in the compiler's
-- types, read from the schema's own columns. A release schema (rel_*) is
-- filtered by the columns of its day; its bitmask columns are the data
-- model's (spectra.dq_flags, lines.flags). A snapshot schema (snap_*) holds
-- the live catalog's tables: those take the live whitelist
-- (catalog_query_whitelist) cut to the columns the snapshot has, so the
-- deploy-time aggregates on objects stay out of it for the same reason; its
-- other tables (manifest, programs, observations) are read from their columns.
CREATE OR REPLACE FUNCTION public.release_query_whitelist(p_schema text)
RETURNS jsonb
LANGUAGE sql STABLE
SET search_path = public, pg_temp
AS $$
  WITH own AS (
    SELECT c.relname::text AS tbl,
           jsonb_object_agg(a.attname,
             CASE WHEN (c.relname, a.attname) IN (('spectra', 'dq_flags'), ('lines', 'flags')) THEN 'bits'
                  WHEN a.atttypid IN ('bigint'::regtype, 'integer'::regtype, 'smallint'::regtype) THEN 'int'
                  WHEN a.atttypid IN ('double precision'::regtype, 'real'::regtype, 'numeric'::regtype) THEN 'num'
                  WHEN a.atttypid = 'boolean'::regtype THEN 'bool'
                  WHEN a.atttypid = 'timestamptz'::regtype THEN 'ts'
                  WHEN a.atttypid = 'text[]'::regtype THEN 'text[]'
                  ELSE 'text' END) AS cols
    FROM pg_class c
    JOIN pg_namespace ns ON ns.oid = c.relnamespace
    JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
    WHERE ns.nspname = p_schema AND p_schema ~ '^(rel|snap)_[a-z0-9_]+$' AND c.relkind = 'r'
      -- a snapshot's scoped columns are neither filterable nor sortable (they
      -- would match on programs the reader cannot see): not in the whitelist,
      -- except those the live whitelist names (below), the stored-value
      -- columns (dr_snapshot_stored_columns), filtered and sorted on the
      -- stored value as the live browser does
      AND NOT (p_schema LIKE 'snap\_%' AND c.relname = 'objects' AND a.attname = ANY (public.dr_snapshot_scoped_columns()))
      -- a release schema's description of its own tables is read in SQL, not queried as a table
      AND NOT (p_schema LIKE 'rel\_%' AND c.relname IN ('model_tables', 'model_columns'))
      -- only a schema the registry lists as readable: any signed-in account
      -- can call this, and an unpublished or withdrawn release's schema must
      -- not answer with its tables
      AND public.dr_query_schema_listed(p_schema)
      AND a.atttypid IN ('bigint'::regtype, 'integer'::regtype, 'smallint'::regtype, 'double precision'::regtype,
                         'real'::regtype, 'numeric'::regtype, 'boolean'::regtype, 'timestamptz'::regtype,
                         'text'::regtype, 'text[]'::regtype)
    GROUP BY c.relname
  ),
  live AS (
    SELECT w.key AS tbl, w.value AS cols FROM jsonb_each(public.catalog_query_whitelist()) w
  )
  SELECT COALESCE(jsonb_object_agg(o.tbl,
           CASE WHEN p_schema LIKE 'snap\_%' AND l.tbl IS NOT NULL
                THEN (SELECT COALESCE(jsonb_object_agg(c.key, c.value), '{}'::jsonb)
                      FROM jsonb_each(l.cols) c WHERE o.cols ? c.key OR EXISTS (
                        SELECT 1 FROM pg_attribute a
                        WHERE a.attrelid = format('%I.%I', p_schema, o.tbl)::regclass AND a.attname = c.key
                          AND a.attnum > 0 AND NOT a.attisdropped))
                ELSE o.cols END), '{}'::jsonb)
  FROM own o LEFT JOIN live l ON l.tbl = o.tbl;
$$;

REVOKE ALL ON FUNCTION public.release_query_whitelist(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.release_query_whitelist(text) TO authenticated, service_role;


-- How the tables of a release or snapshot schema join, by (parent, child),
-- for the data model of the schema ({T:name}, {c}, {p} as in
-- catalog_query_correlations). A snapshot (workspace/1) joins as the live
-- catalog does, without the lists (never frozen). A data model this does not
-- know has no exists nodes. SECURITY DEFINER only to read the registry.
CREATE OR REPLACE FUNCTION public.release_query_correlations(p_schema text)
RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
  -- (a schema that is not readable answers as an unknown one: {})
  SELECT CASE (SELECT i.data_model FROM dr_index_schemas i JOIN dr_releases r ON r.tag = i.tag
               WHERE i.schema_name = p_schema AND i.state = 'sealed' AND r.state IN ('published', 'retired'))
    WHEN 'spectroscopy/1' THEN $j${
      "objects": {
        "spectra":         "{T:spectra} {c} WHERE {c}.object_id = {p}.object_id",
        "lines":           "{T:lines} {c} JOIN {T:spectra} {c}_s ON {c}_s.spectrum_id = {c}.spectrum_id WHERE {c}_s.object_id = {p}.object_id",
        "line_fits":       "{T:line_fits} {c} JOIN {T:spectra} {c}_s ON {c}_s.spectrum_id = {c}.spectrum_id WHERE {c}_s.object_id = {p}.object_id",
        "catalog_matches": "{T:catalog_matches} {c} WHERE {c}.object_id = {p}.object_id",
        "photometry":      "{T:photometry} {c} WHERE {c}.object_id = {p}.object_id",
        "photometry_wide": "{T:photometry_wide} {c} WHERE {c}.object_id = {p}.object_id",
        "photometry_pz":   "{T:photometry_pz} {c} WHERE {c}.object_id = {p}.object_id",
        "files":           "{T:files} {c} JOIN {T:spectra} {c}_s ON {c}_s.spectrum_name = {c}.spectrum_name WHERE {c}_s.object_id = {p}.object_id"
      },
      "spectra": {
        "objects":         "{T:objects} {c} WHERE {c}.object_id = {p}.object_id",
        "lines":           "{T:lines} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
        "line_fits":       "{T:line_fits} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
        "catalog_matches": "{T:catalog_matches} {c} WHERE {c}.object_id = {p}.object_id",
        "photometry":      "{T:photometry} {c} WHERE {c}.object_id = {p}.object_id",
        "photometry_wide": "{T:photometry_wide} {c} WHERE {c}.object_id = {p}.object_id",
        "files":           "{T:files} {c} WHERE {c}.spectrum_name = {p}.spectrum_name"
      },
      "lines": {
        "spectra":         "{T:spectra} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
        "line_fits":       "{T:line_fits} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
        "objects":         "{T:objects} {c} JOIN {T:spectra} {c}_s ON {c}_s.object_id = {c}.object_id WHERE {c}_s.spectrum_id = {p}.spectrum_id"
      },
      "line_fits": {
        "spectra":         "{T:spectra} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
        "lines":           "{T:lines} {c} WHERE {c}.spectrum_id = {p}.spectrum_id"
      },
      "catalog_matches": {
        "objects":         "{T:objects} {c} WHERE {c}.object_id = {p}.object_id",
        "photometry":      "{T:photometry} {c} WHERE {c}.match_id = {p}.match_id",
        "photometry_wide": "{T:photometry_wide} {c} WHERE {c}.match_id = {p}.match_id",
        "photometry_pz":   "{T:photometry_pz} {c} WHERE {c}.match_id = {p}.match_id"
      },
      "photometry": {
        "objects":         "{T:objects} {c} WHERE {c}.object_id = {p}.object_id",
        "catalog_matches": "{T:catalog_matches} {c} WHERE {c}.match_id = {p}.match_id",
        "photometry_bands": "{T:photometry_bands} {c} JOIN {T:catalog_matches} {c}_m ON {c}_m.catalog_name = {c}.catalog_name WHERE {c}_m.match_id = {p}.match_id AND {c}.band = {p}.band"
      },
      "photometry_wide": {
        "objects":         "{T:objects} {c} WHERE {c}.object_id = {p}.object_id",
        "catalog_matches": "{T:catalog_matches} {c} WHERE {c}.match_id = {p}.match_id"
      },
      "photometry_bands": {
        "photometry":      "{T:photometry} {c} JOIN {T:catalog_matches} {c}_m ON {c}_m.match_id = {c}.match_id WHERE {c}_m.catalog_name = {p}.catalog_name AND {c}.band = {p}.band"
      },
      "photometry_pz": {
        "objects":         "{T:objects} {c} WHERE {c}.object_id = {p}.object_id",
        "catalog_matches": "{T:catalog_matches} {c} WHERE {c}.match_id = {p}.match_id"
      },
      "files": {
        "spectra":         "{T:spectra} {c} WHERE {c}.spectrum_name = {p}.spectrum_name"
      }
    }$j$::jsonb
    WHEN 'workspace/1' THEN (
      SELECT jsonb_object_agg(e.key, e.value - 'object_list_members')
      FROM jsonb_each(public.catalog_query_correlations()) e
      WHERE e.key <> 'object_list_members')
    ELSE '{}'::jsonb END;
$$;

REVOKE ALL ON FUNCTION public.release_query_correlations(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.release_query_correlations(text) TO authenticated, service_role;


-- Is this the schema of a published release, or the sealed snapshot of one?
-- SECURITY DEFINER only to read the registry.
CREATE OR REPLACE FUNCTION public.dr_query_schema_listed(p_schema text)
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
  SELECT EXISTS (
    SELECT 1 FROM dr_index_schemas i JOIN dr_releases r ON r.tag = i.tag
    WHERE i.schema_name = p_schema AND i.state = 'sealed' AND r.state IN ('published', 'retired'));
$$;

REVOKE ALL ON FUNCTION public.dr_query_schema_listed(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_query_schema_listed(text) TO authenticated, service_role;


-- The ORDER BY expression of a sort over a sealed schema's table (alias r):
-- a column of the table, or the largest / smallest value of a column of a
-- related table among the row's related rows, optionally those with one
-- value of a text column:
--   'redshift'                         r.redshift
--   'max:lines.snr:line=Halpha'        the best Halpha S/N of the row's lines
--   'min:photometry.mag:band=f444w'    its brightest f444w magnitude
--   'max:photometry.f444w_flux/f444w_flux_err'   the largest ratio of two columns
-- The related table joins as an exists node does (release_query_correlations).
-- Returns {expr, column}: column is the table's own column, or NULL for a
-- related value (which a keyset cursor cannot continue: offset paging only).
-- A snapshot's objects sorted by a stored-value column
-- (dr_snapshot_stored_columns) sort by its rank, r.__stored_k, which the
-- caller's FROM joins (dr_schema_from_sql); {stored: column} says so, and
-- column is NULL: offset paging only, so no cursor carries a value.
CREATE OR REPLACE FUNCTION public.dr_schema_sort_sql(p_schema text, p_table text, p_sort text)
RETURNS jsonb
LANGUAGE plpgsql STABLE
SET search_path = public, pg_temp
AS $$
DECLARE
  wl jsonb := public.release_query_whitelist(p_schema);
  m text[];
  v_tmpl text;
BEGIN
  IF p_sort !~ ':' THEN
    IF wl -> p_table ->> p_sort IS NULL OR wl -> p_table ->> p_sort NOT IN ('num', 'int', 'text', 'bool', 'bits', 'ts') THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: %s cannot be sorted by %s', p_table, p_sort);
    END IF;
    IF p_schema LIKE 'snap\_%' AND p_table = 'objects' AND p_sort = ANY (public.dr_snapshot_stored_columns()) THEN
      RETURN jsonb_build_object('expr', 'r.__stored_k', 'column', NULL, 'stored', p_sort);
    END IF;
    RETURN jsonb_build_object('expr', format('r.%I', p_sort), 'column', p_sort);
  END IF;
  m := regexp_match(p_sort, '^(max|min):([a-z_]+)\.([a-z0-9_]+)(?:/([a-z0-9_]+))?(?::([a-z0-9_]+)=(.{1,100}))?$');
  IF m IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: not a sort: %s', left(p_sort, 80));
  END IF;
  IF p_schema LIKE 'snap\_%' AND m[2] = 'objects'
     AND (m[3] = ANY (public.dr_snapshot_scoped_columns()) OR m[4] = ANY (public.dr_snapshot_scoped_columns())) THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: %s cannot be sorted by %s', p_table, p_sort);
  END IF;
  IF wl -> m[2] ->> m[3] IS NULL OR wl -> m[2] ->> m[3] NOT IN ('num', 'int') THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: %s.%s is not a number to sort by', m[2], m[3]);
  END IF;
  IF m[4] IS NOT NULL AND (wl -> m[2] ->> m[4] IS NULL OR wl -> m[2] ->> m[4] NOT IN ('num', 'int')) THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: %s.%s is not a number to divide by', m[2], m[4]);
  END IF;
  IF m[5] IS NOT NULL AND wl -> m[2] ->> m[5] IS DISTINCT FROM 'text' THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: %s.%s is not a text column', m[2], m[5]);
  END IF;
  v_tmpl := public.release_query_correlations(p_schema) -> p_table ->> m[2];
  IF v_tmpl IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: %s has no %s to sort by', p_table, m[2]);
  END IF;
  v_tmpl := replace(replace(v_tmpl, '{c}', 's0'), '{p}', 'r');
  v_tmpl := regexp_replace(v_tmpl, '\{T:([a-z_]+)\}', format('%I', p_schema) || '.\1', 'g');
  RETURN jsonb_build_object(
    'expr', format('(SELECT %s(s0.%I%s) FROM %s%s)', m[1], m[3],
                   CASE WHEN m[4] IS NULL THEN '' ELSE format(' / NULLIF(s0.%I, 0)', m[4]) END, v_tmpl,
                   CASE WHEN m[5] IS NULL THEN '' ELSE format(' AND s0.%I = %L', m[5], m[6]) END),
    'column', NULL);
END;
$$;

REVOKE ALL ON FUNCTION public.dr_schema_sort_sql(text, text, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_schema_sort_sql(text, text, text) TO authenticated, service_role;


-- dr_schema_query: the query both entry points run, over one table of one
-- sealed schema. SECURITY INVOKER: called from release_query it reads as that
-- function's owner (a release has no row rules); called from snapshot_query
-- it reads as the caller, under the snapshot's row rules. Not an entry point:
-- it refuses a schema the registry does not list as sealed.
--   -> {"rows": [{column: value, ...}], "next": cursor or null, "total": n or null}
CREATE OR REPLACE FUNCTION public.dr_schema_query(
  p_schema text, p_table text, p_tree jsonb, p_sort text, p_direction text,
  p_limit integer, p_after jsonb, p_count boolean, p_offset integer
)
RETURNS jsonb
LANGUAGE plpgsql STABLE
SET search_path = public, pg_temp
AS $$
DECLARE
  wl jsonb;
  cols jsonb;
  v_key text[];
  v_keytypes text[];
  v_sort text;
  v_sort_type text;
  v_sort_expr text;
  v_sort_col text;
  v_plan jsonb;
  v_desc boolean := lower(COALESCE(p_direction, 'asc')) = 'desc';
  v_where text := 'true';
  v_page text := 'true';
  v_order text;
  v_keyrow text;
  v_keylit text;
  v_s jsonb;
  v_rows jsonb;
  v_last jsonb;
  v_total bigint;
  v_more boolean;
  v_offset integer := COALESCE(p_offset, 0);
  v_from text;
  i integer;
BEGIN
  IF p_schema IS NULL OR p_schema !~ '^(rel|snap)_[a-z0-9_]+$' OR NOT public.dr_query_schema_listed(p_schema) THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: not a release schema';
  END IF;
  IF lower(COALESCE(p_direction, 'asc')) NOT IN ('asc', 'desc') THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: direction is asc or desc';
  END IF;
  IF p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 1000 THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: limit is between 1 and 1000';
  END IF;
  IF v_offset NOT BETWEEN 0 AND 1000000 THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: offset is between 0 and 1000000';
  END IF;
  wl := public.release_query_whitelist(p_schema);
  cols := wl -> p_table;
  IF p_table IS NULL OR cols IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: no table %s', COALESCE(p_table, '(null)'));
  END IF;

  -- the table's key: the tie-break of every sort
  SELECT array_agg(a.attname::text ORDER BY k.ord), array_agg(cols ->> a.attname ORDER BY k.ord) INTO v_key, v_keytypes
  FROM pg_index x
  CROSS JOIN LATERAL unnest(x.indkey) WITH ORDINALITY AS k(attnum, ord)
  JOIN pg_attribute a ON a.attrelid = x.indrelid AND a.attnum = k.attnum
  WHERE x.indrelid = format('%I.%I', p_schema, p_table)::regclass AND x.indisprimary;
  IF v_key IS NULL OR array_position(v_keytypes, NULL) IS NOT NULL THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: table %s has no key to page by', p_table);
  END IF;
  v_sort := COALESCE(NULLIF(p_sort, ''), v_key[1]);
  v_plan := public.dr_schema_sort_sql(p_schema, p_table, v_sort);
  v_sort_expr := v_plan ->> 'expr';
  v_sort_col := v_plan ->> 'column';      -- NULL: a related table's value
  v_sort_type := cols ->> v_sort_col;

  IF p_tree IS NOT NULL AND p_tree <> 'null'::jsonb THEN
    IF jsonb_typeof(p_tree) <> 'object' OR length(p_tree::text) > 20000 THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: the tree is a JSON object of at most 20 kB';
    END IF;
    v_where := public.catalog_query_node_sql(CASE WHEN p_tree ? 'and' OR p_tree ? 'or' THEN p_tree - 'v' ELSE p_tree END,
                                             p_table, 'r', 'rel:' || p_schema, 0, 1, NULL);
  END IF;

  v_keyrow := (SELECT string_agg(format('r.%I', k), ', ' ORDER BY ord) FROM unnest(v_key) WITH ORDINALITY AS k(k, ord));
  v_order := format('%s %s NULLS LAST, %s', v_sort_expr, CASE WHEN v_desc THEN 'DESC' ELSE 'ASC' END, v_keyrow);

  -- the page after a cursor {"s": <sort value or null>, "k": [key values]}
  IF p_after IS NOT NULL AND p_after <> 'null'::jsonb THEN
    IF v_sort_col IS NULL THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: a sort by a related value pages by offset, not by cursor';
    END IF;
    IF jsonb_typeof(p_after) <> 'object' OR jsonb_typeof(p_after -> 'k') IS DISTINCT FROM 'array'
       OR jsonb_array_length(p_after -> 'k') <> array_length(v_key, 1) THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: not a cursor of this query';
    END IF;
    v_keylit := '';
    FOR i IN 1 .. array_length(v_key, 1) LOOP
      v_keylit := v_keylit || CASE WHEN i > 1 THEN ', ' ELSE '' END
                  || public.catalog_query_literal(p_after -> 'k' -> (i - 1), CASE v_keytypes[i] WHEN 'bits' THEN 'int' ELSE v_keytypes[i] END);
    END LOOP;
    v_s := p_after -> 's';
    IF v_s IS NULL OR jsonb_typeof(v_s) = 'null' THEN
      v_page := format('(r.%I IS NULL AND (%s) > (%s))', v_sort_col, v_keyrow, v_keylit);
    ELSE
      v_page := format('(r.%1$I %2$s %3$s OR (r.%1$I = %3$s AND (%4$s) > (%5$s)) OR r.%1$I IS NULL)',
                       v_sort_col, CASE WHEN v_desc THEN '<' ELSE '>' END,
                       public.catalog_query_literal(v_s, CASE v_sort_type WHEN 'bits' THEN 'int' ELSE v_sort_type END),
                       v_keyrow, v_keylit);
    END IF;
  END IF;

  -- a snapshot's objects: the columns the caller may select (the scoped ones
  -- come back through dr_snapshot_scope_objects, for the page only), and the
  -- rank a stored-value sort orders by (never returned)
  v_from := public.dr_schema_from_sql(p_schema, p_table, v_plan ->> 'stored');
  EXECUTE format(
    'SELECT COALESCE(jsonb_agg(q.j ORDER BY q.n), ''[]''::jsonb) FROM ('
    '  SELECT to_jsonb(r) - ''__stored_k'' AS j, row_number() OVER (ORDER BY %3$s) AS n FROM %1$s r WHERE (%4$s) AND %5$s ORDER BY %3$s LIMIT %6$s OFFSET %7$s) q',
    v_from, NULL, v_order, v_where, v_page, p_limit + 1, v_offset) INTO v_rows;
  IF p_schema LIKE 'snap\_%' AND p_table = 'objects' THEN
    v_rows := public.dr_snapshot_scope_objects(p_schema, v_rows);
  END IF;
  v_more := jsonb_array_length(v_rows) > p_limit;
  IF v_more THEN v_rows := v_rows - p_limit; END IF;
  v_last := v_rows -> (jsonb_array_length(v_rows) - 1);
  IF COALESCE(p_count, false) THEN
    EXECUTE format('SELECT count(*) FROM %I.%I r WHERE (%s)', p_schema, p_table, v_where) INTO v_total;
  END IF;
  RETURN jsonb_build_object(
    'rows', v_rows,
    'next', CASE WHEN v_more AND v_sort_col IS NOT NULL THEN jsonb_build_object('s', v_last -> v_sort_col,
                                                      'k', (SELECT jsonb_agg(v_last -> k ORDER BY ord) FROM unnest(v_key) WITH ORDINALITY AS k(k, ord))) END,
    'total', v_total);
EXCEPTION
  WHEN data_exception THEN
    IF SQLSTATE = '22023' THEN RAISE; END IF;
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: invalid value: ' || SQLERRM;
END;
$$;

REVOKE ALL ON FUNCTION public.dr_schema_query(text, text, jsonb, text, text, integer, jsonb, boolean, integer) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_schema_query(text, text, jsonb, text, text, integer, jsonb, boolean, integer) TO authenticated, service_role;


-- release_query(tag, table, tree, sort, direction, limit, after, count, offset):
-- rows of one table of a published release, filtered by a predicate tree
-- rooted at that table, sorted by one of its columns (missing values last,
-- the table's key breaking ties), keyset-paged ("next" goes back as p_after)
-- or, for the portal's numbered pages, by offset.
-- NULL when the tag is not a published release with a schema; 22023 for
-- anything the release's columns do not allow.
CREATE OR REPLACE FUNCTION public.release_query(
  p_tag text, p_table text, p_tree jsonb DEFAULT NULL,
  p_sort text DEFAULT NULL, p_direction text DEFAULT 'asc',
  p_limit integer DEFAULT 50, p_after jsonb DEFAULT NULL, p_count boolean DEFAULT false,
  p_offset integer DEFAULT 0
)
RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
SET statement_timeout = '8s'
AS $$
DECLARE
  v_schema text;
BEGIN
  SELECT r.schema_name INTO v_schema FROM public.releases r WHERE r.tag = p_tag;
  IF v_schema IS NULL THEN RETURN NULL; END IF;
  RETURN public.dr_schema_query(v_schema, p_table, p_tree, p_sort, p_direction, p_limit, p_after, p_count, p_offset);
END;
$$;

COMMENT ON FUNCTION public.release_query(text, text, jsonb, text, text, integer, jsonb, boolean, integer) IS 'Rows of one table of a published data release ({"rows", "next", "total"}), filtered by a predicate tree over the release''s own tables and columns, sorted by a column of the table (missing values last, the key breaking ties) and keyset-paged ("next" goes back as p_after). Public: a release is the same for every reader. NULL when the tag is not a published release with a schema; 22023 for anything its columns do not allow.';

REVOKE ALL ON FUNCTION public.release_query(text, text, jsonb, text, text, integer, jsonb, boolean, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.release_query(text, text, jsonb, text, text, integer, jsonb, boolean, integer) TO anon, authenticated, service_role;


-- The columns of a snapshot's objects that cover every program of the freeze
-- (the deploy-time aggregates, the spectrum identifiers, the search text): no
-- reader selects them from the table (column privileges, set at the seal);
-- snapshot_query returns them through dr_snapshot_scope_objects.
CREATE OR REPLACE FUNCTION public.dr_snapshot_scoped_columns()
RETURNS text[]
LANGUAGE sql IMMUTABLE
AS $$
  SELECT ARRAY['programs', 'evidence_programs', 'observations', 'gratings', 'n_targets', 'n_spectra',
               'max_snr', 'max_exposure_time', 'redshift_auto_spectrum_id', 'reviewed_spectrum_ids', 'search_text'];
$$;

REVOKE ALL ON FUNCTION public.dr_snapshot_scoped_columns() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_snapshot_scoped_columns() TO authenticated, service_role;

-- The scoped columns a snapshot's objects are filtered and sorted by on the
-- stored value, as the live browser filters and sorts objects
-- (get_filtered_objects_paginated, catalog_query_whitelist): the row still
-- shows the scoped value. The caller never reads the stored value: a filter
-- on one compiles to the set of matching objects (dr_snapshot_stored_match),
-- a sort orders by its rank (dr_snapshot_stored_rank) and pages by offset,
-- with no cursor.
CREATE OR REPLACE FUNCTION public.dr_snapshot_stored_columns()
RETURNS text[]
LANGUAGE sql IMMUTABLE
AS $$
  SELECT ARRAY['max_snr', 'max_exposure_time'];
$$;

REVOKE ALL ON FUNCTION public.dr_snapshot_stored_columns() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_snapshot_stored_columns() TO authenticated, service_role;

-- The row rule of a snapshot's objects for a signed-in caller, as SQL over
-- the table (unaliased): the snapshot's own policies, read from the catalog,
-- so the two functions below, which read past them, select exactly the rows
-- the caller's own query would. 'false' when there is none.
CREATE OR REPLACE FUNCTION public.dr_snapshot_objects_rule(p_schema text)
RETURNS text
LANGUAGE sql STABLE
SET search_path = public, pg_temp
AS $$
  SELECT format('(%s) AND (%s)',
                COALESCE((SELECT string_agg(format('(%s)', p.qual), ' OR ') FROM pg_policies p
                           WHERE p.schemaname = p_schema AND p.tablename = 'objects' AND p.permissive = 'PERMISSIVE'
                             AND p.cmd IN ('SELECT', 'ALL') AND p.roles && ARRAY['authenticated', 'public']::name[]
                             AND p.qual IS NOT NULL), 'false'),
                COALESCE((SELECT string_agg(format('(%s)', p.qual), ' AND ') FROM pg_policies p
                           WHERE p.schemaname = p_schema AND p.tablename = 'objects' AND p.permissive = 'RESTRICTIVE'
                             AND p.cmd IN ('SELECT', 'ALL') AND p.roles && ARRAY['authenticated', 'public']::name[]
                             AND p.qual IS NOT NULL), 'true'));
$$;

REVOKE ALL ON FUNCTION public.dr_snapshot_objects_rule(text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.dr_snapshot_objects_rule(text) TO service_role;

-- The rank of each object the caller reads in a snapshot by the stored value
-- of a stored-value column (1 the smallest, equal values one rank; NULL for
-- no value): what a sort by it orders by. Only the order, which the sorted
-- list shows anyway; never the value. SECURITY DEFINER to read the stored
-- column; the rows are those of the caller's row rule.
CREATE OR REPLACE FUNCTION public.dr_snapshot_stored_rank(p_schema text, p_col text)
RETURNS TABLE(object_id integer, k bigint)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
BEGIN
  IF p_schema IS NULL OR p_schema !~ '^snap_[a-z0-9_]+$' OR NOT public.dr_query_schema_listed(p_schema) THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: not a snapshot schema';
  END IF;
  IF p_col IS NULL OR NOT (p_col = ANY (public.dr_snapshot_stored_columns())) THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: objects cannot be sorted by %s', COALESCE(p_col, '(null)'));
  END IF;
  RETURN QUERY EXECUTE format(
    'SELECT objects.object_id, CASE WHEN objects.%1$I IS NOT NULL THEN dense_rank() OVER (ORDER BY objects.%1$I) END'
    '  FROM %2$I.objects objects WHERE %3$s',
    p_col, p_schema, public.dr_snapshot_objects_rule(p_schema));
END;
$$;

REVOKE ALL ON FUNCTION public.dr_snapshot_stored_rank(text, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_snapshot_stored_rank(text, text) TO authenticated, service_role;

-- The objects the caller reads in a snapshot whose stored value of a
-- stored-value column satisfies one predicate node ({"col", "op", "v"}, as
-- the tree takes it): what a filter on it selects. Only which objects, which
-- the filtered list shows anyway; never the value. SECURITY DEFINER to read
-- the stored column; the rows are those of the caller's row rule.
CREATE OR REPLACE FUNCTION public.dr_snapshot_stored_match(p_schema text, p_node jsonb)
RETURNS integer[]
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_col text := p_node ->> 'col';
  v_out integer[];
BEGIN
  IF p_schema IS NULL OR p_schema !~ '^snap_[a-z0-9_]+$' OR NOT public.dr_query_schema_listed(p_schema) THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: not a snapshot schema';
  END IF;
  IF v_col LIKE 'objects.%' THEN v_col := substr(v_col, 9); END IF;
  IF v_col IS NULL OR NOT (v_col = ANY (public.dr_snapshot_stored_columns())) THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: objects cannot be filtered by %s', COALESCE(v_col, '(null)'));
  END IF;
  -- (alias stored_o: catalog_query_node_sql compiles the predicate itself
  -- there, instead of calling back here)
  EXECUTE format('SELECT COALESCE(array_agg(stored_o.object_id ORDER BY stored_o.object_id), ''{}''::integer[])'
                 '  FROM %I.objects stored_o WHERE (%s) AND %s',
                 p_schema, public.dr_snapshot_objects_rule(p_schema),
                 public.catalog_query_node_sql(jsonb_build_object('col', v_col, 'op', p_node -> 'op', 'v', p_node -> 'v'),
                                               'objects', 'stored_o', 'rel:' || p_schema, 0, 1, NULL))
    INTO v_out;
  RETURN v_out;
END;
$$;

REVOKE ALL ON FUNCTION public.dr_snapshot_stored_match(text, jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_snapshot_stored_match(text, jsonb) TO authenticated, service_role;

-- The FROM of dr_schema_query / dr_schema_neighbors over one table (alias it
-- r): the table, or for a snapshot's objects the columns the caller may
-- select, plus __stored_k, the rank of a stored-value sort, when p_stored
-- names one.
CREATE OR REPLACE FUNCTION public.dr_schema_from_sql(p_schema text, p_table text, p_stored text)
RETURNS text
LANGUAGE plpgsql STABLE
SET search_path = public, pg_temp
AS $$
BEGIN
  IF p_schema NOT LIKE 'snap\_%' OR p_table <> 'objects' THEN
    RETURN format('%I.%I', p_schema, p_table);
  END IF;
  RETURN format('(SELECT %s%s FROM %I.objects o%s)',
                (SELECT string_agg(format('o.%I', a.attname), ', ' ORDER BY a.attnum) FROM pg_attribute a
                  WHERE a.attrelid = format('%I.objects', p_schema)::regclass AND a.attnum > 0 AND NOT a.attisdropped
                    AND NOT (a.attname = ANY (public.dr_snapshot_scoped_columns()))),
                CASE WHEN p_stored IS NULL THEN '' ELSE ', x.k AS __stored_k' END,
                p_schema,
                CASE WHEN p_stored IS NULL THEN ''
                     ELSE format(' LEFT JOIN public.dr_snapshot_stored_rank(%L, %L) x ON x.object_id = o.object_id', p_schema, p_stored) END);
END;
$$;

REVOKE ALL ON FUNCTION public.dr_schema_from_sql(text, text, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_schema_from_sql(text, text, text) TO authenticated, service_role;

-- A page of a snapshot's objects rows (dr_schema_query's, read as the caller
-- without the scoped columns) with those columns as the caller may see them.
-- An admin, or a reader of every program of the object (its programs and the
-- programs of its frozen spectra within readable_program_slugs over the
-- programs public at the freeze), gets the stored values: exactly the stored
-- row. Anyone else gets them scoped to the spectra and targets they can read,
-- as the live portal scopes them: programs, observations, gratings,
-- n_targets, n_spectra, max_snr and max_exposure_time from the snapshot's
-- copy of object_scoped_aggregates (published spectra of the readable
-- programs), evidence_programs cut to the readable programs, the automatic
-- redshift's spectrum only when they can read it, the signed-off set cut to
-- the spectra they can read, and no search text. The inspection values and
-- redshift_auto are the collaboration's and stay as stored. Runs once per
-- page (one statement), never per object scanned. SECURITY DEFINER to read
-- the stored columns; it reads nothing the caller's rows do not name.
CREATE OR REPLACE FUNCTION public.dr_snapshot_scope_objects(p_schema text, p_rows jsonb)
RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_public text[];
  v_slugs text[];
  v_out jsonb;
BEGIN
  IF p_rows IS NULL OR jsonb_array_length(p_rows) = 0 THEN RETURN p_rows; END IF;
  IF p_schema !~ '^snap_[a-z0-9_]+$' OR NOT public.dr_query_schema_listed(p_schema) THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: not a snapshot schema';
  END IF;
  EXECUTE format('SELECT COALESCE(array_agg(program_slug), ''{}''::text[])
                    FROM (SELECT program_slug FROM %I.spectra GROUP BY program_slug HAVING bool_and(is_public)) t', p_schema)
    INTO v_public;
  v_slugs := public.readable_program_slugs(v_public);
  EXECUTE format($q$
    SELECT COALESCE(jsonb_agg(
             r.j || CASE WHEN full_read THEN
                      jsonb_build_object('programs', o.programs, 'evidence_programs', o.evidence_programs,
                        'observations', o.observations, 'gratings', o.gratings, 'n_targets', o.n_targets,
                        'n_spectra', o.n_spectra, 'max_snr', o.max_snr, 'max_exposure_time', o.max_exposure_time,
                        'redshift_auto_spectrum_id', o.redshift_auto_spectrum_id,
                        'reviewed_spectrum_ids', o.reviewed_spectrum_ids, 'search_text', o.search_text)
                    ELSE
                      jsonb_build_object('programs', a.programs,
                        'evidence_programs', ARRAY(SELECT p FROM unnest(o.evidence_programs) p WHERE p = ANY ($1)),
                        'observations', a.observations, 'gratings', a.gratings, 'n_targets', a.n_targets,
                        'n_spectra', a.n_spectra, 'max_snr', a.max_snr, 'max_exposure_time', a.max_exposure_time,
                        'redshift_auto_spectrum_id', CASE WHEN EXISTS (
                            SELECT 1 FROM %1$I.spectra s WHERE s.spectrum_id = o.redshift_auto_spectrum_id
                              AND s.program_slug = ANY ($1) AND s.deploy_status = 'published')
                          THEN o.redshift_auto_spectrum_id END,
                        'reviewed_spectrum_ids', CASE WHEN o.reviewed_spectrum_ids IS NOT NULL THEN ARRAY(
                            SELECT v FROM unnest(o.reviewed_spectrum_ids) v
                             WHERE EXISTS (SELECT 1 FROM %1$I.spectra s WHERE s.spectrum_id = v
                                             AND s.program_slug = ANY ($1) AND s.deploy_status = 'published')
                             ORDER BY v) END,
                        'search_text', NULL)
                    END
             ORDER BY r.n), '[]'::jsonb)
      FROM jsonb_array_elements($2) WITH ORDINALITY AS r(j, n)
      JOIN %1$I.objects o ON o.object_id = (r.j ->> 'object_id')::integer
      CROSS JOIN LATERAL (SELECT (public.is_admin() OR (o.programs <@ $1 AND o.evidence_programs <@ $1)) AS full_read) f
      LEFT JOIN LATERAL %1$I.object_scoped_aggregates(o.object_id, $1, false) a ON NOT f.full_read
    $q$, p_schema) INTO v_out USING v_slugs, p_rows;
  RETURN v_out;
END;
$$;

REVOKE ALL ON FUNCTION public.dr_snapshot_scope_objects(text, jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_snapshot_scope_objects(text, jsonb) TO authenticated, service_role;

-- Whether the caller may read the snapshot of p_tag at all: the one gate of a
-- snapshot. A snapshot is for the accounts that can read proprietary data in
-- it: an admin, or an account that reads (readable_program_slugs over the
-- programs public at the freeze, membership today) at least one program that
-- was proprietary at the freeze. Every other account, a signed-in one with
-- public programs only included, reads nothing of it (the public data is the
-- release itself); a share-link account never does. Both sets are read from
-- the snapshot's own frozen spectra (dr_public_programs' rule), so a snapshot
-- restored from its dump answers the same. Every policy written at the seal
-- calls it (once per query), dr_snapshot_schema calls it (so snapshot_query,
-- snapshot_summary and snapshot_neighbors answer NULL, as for no snapshot),
-- and the portal asks it whether to offer the snapshot (public.releases'
-- has_snapshot only says one is sealed: that view is read signed out and by
-- the public SQL role, which hold no EXECUTE on this). SECURITY DEFINER to
-- read the registry and the snapshot's spectra past their own row rules.
CREATE OR REPLACE FUNCTION public.dr_snapshot_readable(p_tag text)
RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_schema text;
  v_public text[];
  v_proprietary text[];
BEGIN
  SELECT i.schema_name INTO v_schema
  FROM dr_index_schemas i WHERE i.tag = p_tag AND i.kind = 'snapshot' AND i.state = 'sealed';
  IF v_schema IS NULL OR public.is_link_account() THEN
    RETURN false;
  END IF;
  IF public.is_admin() THEN
    RETURN true;
  END IF;
  EXECUTE format('SELECT COALESCE(array_agg(program_slug) FILTER (WHERE pub), ''{}''::text[]),
                         COALESCE(array_agg(program_slug) FILTER (WHERE NOT pub), ''{}''::text[])
                    FROM (SELECT program_slug, bool_and(is_public) AS pub FROM %I.spectra GROUP BY program_slug) t',
                 v_schema) INTO v_public, v_proprietary;
  RETURN public.readable_program_slugs(v_public) && v_proprietary;
END;
$$;

-- authenticated runs it in the snapshot policies and from the portal
REVOKE ALL ON FUNCTION public.dr_snapshot_readable(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_snapshot_readable(text) TO authenticated, service_role;

-- The sealed snapshot schema of a published (or retired) release, or NULL;
-- NULL too for a caller the snapshot is not for (dr_snapshot_readable).
-- SECURITY DEFINER only to read the registry; the name is not a secret
-- (snap_<tag>), and the schema's own row rules decide what a caller reads.
CREATE OR REPLACE FUNCTION public.dr_snapshot_schema(p_tag text)
RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
  SELECT i.schema_name
  FROM dr_index_schemas i
  JOIN dr_releases r ON r.tag = i.tag
  WHERE i.tag = p_tag AND i.kind = 'snapshot' AND i.state = 'sealed' AND r.state IN ('published', 'retired')
    AND public.dr_snapshot_readable(p_tag);
$$;

REVOKE ALL ON FUNCTION public.dr_snapshot_schema(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_snapshot_schema(text) TO authenticated, service_role;


-- snapshot_query: release_query over the release's snapshot (the whole
-- frozen catalog, in the live catalog's tables and columns). SECURITY
-- INVOKER: the snapshot's row rules apply, so each account reads the
-- programs public at the freeze and those it is a member of today.
-- Signed-in accounts only.
CREATE OR REPLACE FUNCTION public.snapshot_query(
  p_tag text, p_table text, p_tree jsonb DEFAULT NULL,
  p_sort text DEFAULT NULL, p_direction text DEFAULT 'asc',
  p_limit integer DEFAULT 50, p_after jsonb DEFAULT NULL, p_count boolean DEFAULT false,
  p_offset integer DEFAULT 0
)
RETURNS jsonb
LANGUAGE plpgsql STABLE
SET search_path = public, pg_temp
SET statement_timeout = '8s'
AS $$
DECLARE
  v_schema text := public.dr_snapshot_schema(p_tag);
BEGIN
  IF v_schema IS NULL THEN RETURN NULL; END IF;
  RETURN public.dr_schema_query(v_schema, p_table, p_tree, p_sort, p_direction, p_limit, p_after, p_count, p_offset);
END;
$$;

COMMENT ON FUNCTION public.snapshot_query(text, text, jsonb, text, text, integer, jsonb, boolean, integer) IS 'release_query over a release''s snapshot: the whole frozen catalog, proprietary programs included, in the live catalog''s tables and columns. Runs as the caller, so each account reads the programs public at the freeze and those it is a member of. NULL for an account the snapshot is not for (dr_snapshot_readable: not an admin nor a member of a program proprietary at the freeze), and when the release has no snapshot.';

REVOKE ALL ON FUNCTION public.snapshot_query(text, text, jsonb, text, text, integer, jsonb, boolean, integer) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.snapshot_query(text, text, jsonb, text, text, integer, jsonb, boolean, integer) TO authenticated, service_role;


-- dr_schema_neighbors: where one row stands in a filtered, sorted table of a
-- sealed schema, and the rows either side of it: the object page's previous
-- / next. `p_name_col` is the column the page addresses rows by (a text
-- column of the table); the order is dr_schema_query's. SECURITY INVOKER,
-- like dr_schema_query, and with the same two entry points.
--   -> {"prev": name or null, "next": name or null, "index": n (1-based), "total": n}
--      or NULL when the row is not among those the tree selects.
CREATE OR REPLACE FUNCTION public.dr_schema_neighbors(
  p_schema text, p_table text, p_tree jsonb, p_sort text, p_direction text, p_name_col text, p_name text
)
RETURNS jsonb
LANGUAGE plpgsql STABLE
SET search_path = public, pg_temp
AS $$
DECLARE
  cols jsonb;
  v_key text[];
  v_sort text;
  v_plan jsonb;
  v_where text := 'true';
  v_order text;
  v_out jsonb;
BEGIN
  IF p_schema IS NULL OR p_schema !~ '^(rel|snap)_[a-z0-9_]+$' OR NOT public.dr_query_schema_listed(p_schema) THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: not a release schema';
  END IF;
  IF lower(COALESCE(p_direction, 'asc')) NOT IN ('asc', 'desc') THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: direction is asc or desc';
  END IF;
  cols := public.release_query_whitelist(p_schema) -> p_table;
  IF p_table IS NULL OR cols IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: no table %s', COALESCE(p_table, '(null)'));
  END IF;
  IF cols ->> p_name_col IS DISTINCT FROM 'text' THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: %s has no name column %s', p_table, COALESCE(p_name_col, '(null)'));
  END IF;
  SELECT array_agg(a.attname::text ORDER BY k.ord) INTO v_key
  FROM pg_index x
  CROSS JOIN LATERAL unnest(x.indkey) WITH ORDINALITY AS k(attnum, ord)
  JOIN pg_attribute a ON a.attrelid = x.indrelid AND a.attnum = k.attnum
  WHERE x.indrelid = format('%I.%I', p_schema, p_table)::regclass AND x.indisprimary;
  IF v_key IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: table %s has no key to page by', p_table);
  END IF;
  v_sort := COALESCE(NULLIF(p_sort, ''), v_key[1]);
  IF p_tree IS NOT NULL AND p_tree <> 'null'::jsonb THEN
    IF jsonb_typeof(p_tree) <> 'object' OR length(p_tree::text) > 20000 THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: the tree is a JSON object of at most 20 kB';
    END IF;
    v_where := public.catalog_query_node_sql(CASE WHEN p_tree ? 'and' OR p_tree ? 'or' THEN p_tree - 'v' ELSE p_tree END,
                                             p_table, 'r', 'rel:' || p_schema, 0, 1, NULL);
  END IF;
  v_plan := public.dr_schema_sort_sql(p_schema, p_table, v_sort);
  v_order := format('%s %s NULLS LAST, %s', v_plan ->> 'expr', CASE WHEN lower(COALESCE(p_direction, 'asc')) = 'desc' THEN 'DESC' ELSE 'ASC' END,
                    (SELECT string_agg(format('r.%I', k), ', ' ORDER BY ord) FROM unnest(v_key) WITH ORDINALITY AS k(k, ord)));
  EXECUTE format(
    'SELECT jsonb_build_object(''prev'', q.prev, ''next'', q.next, ''index'', q.n, ''total'', q.total) FROM ('
    '  SELECT r.%2$I AS name, lag(r.%2$I) OVER w AS prev, lead(r.%2$I) OVER w AS next, row_number() OVER w AS n, count(*) OVER () AS total'
    '  FROM %1$s r WHERE (%3$s) WINDOW w AS (ORDER BY %4$s)) q WHERE q.name = %5$L LIMIT 1',
    public.dr_schema_from_sql(p_schema, p_table, v_plan ->> 'stored'), p_name_col, v_where, v_order, p_name) INTO v_out;
  RETURN v_out;
EXCEPTION
  WHEN data_exception THEN
    IF SQLSTATE = '22023' THEN RAISE; END IF;
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: invalid value: ' || SQLERRM;
END;
$$;

REVOKE ALL ON FUNCTION public.dr_schema_neighbors(text, text, jsonb, text, text, text, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_schema_neighbors(text, text, jsonb, text, text, text, text) TO authenticated, service_role;


-- The object page's previous / next within a published release. Public, like release_query.
CREATE OR REPLACE FUNCTION public.release_neighbors(
  p_tag text, p_table text, p_tree jsonb, p_sort text, p_direction text, p_name_col text, p_name text
)
RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
SET statement_timeout = '8s'
AS $$
DECLARE
  v_schema text;
BEGIN
  SELECT r.schema_name INTO v_schema FROM public.releases r WHERE r.tag = p_tag;
  IF v_schema IS NULL THEN RETURN NULL; END IF;
  RETURN public.dr_schema_neighbors(v_schema, p_table, p_tree, p_sort, p_direction, p_name_col, p_name);
END;
$$;

COMMENT ON FUNCTION public.release_neighbors(text, text, jsonb, text, text, text, text) IS 'Where one row stands in a filtered, sorted table of a published data release, and the rows either side of it ({"prev", "next", "index", "total"}; NULL when the tree does not select it). Public, like release_query.';

REVOKE ALL ON FUNCTION public.release_neighbors(text, text, jsonb, text, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.release_neighbors(text, text, jsonb, text, text, text, text) TO anon, authenticated, service_role;


-- The same within a release's snapshot, as the caller.
CREATE OR REPLACE FUNCTION public.snapshot_neighbors(
  p_tag text, p_table text, p_tree jsonb, p_sort text, p_direction text, p_name_col text, p_name text
)
RETURNS jsonb
LANGUAGE plpgsql STABLE
SET search_path = public, pg_temp
SET statement_timeout = '8s'
AS $$
DECLARE
  v_schema text := public.dr_snapshot_schema(p_tag);
BEGIN
  IF v_schema IS NULL THEN RETURN NULL; END IF;
  RETURN public.dr_schema_neighbors(v_schema, p_table, p_tree, p_sort, p_direction, p_name_col, p_name);
END;
$$;

COMMENT ON FUNCTION public.snapshot_neighbors(text, text, jsonb, text, text, text, text) IS 'release_neighbors over a release''s snapshot, as the caller.';

REVOKE ALL ON FUNCTION public.snapshot_neighbors(text, text, jsonb, text, text, text, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.snapshot_neighbors(text, text, jsonb, text, text, text, text) TO authenticated, service_role;


-- release_summary(tag): what the portal's filter menus and its program and
-- observation pages show of a published release, counted from the release's
-- own tables: {"programs", "observations", "fields", "gratings", "bands",
-- "totals"}. A release that carries a programs / observations table names
-- its programs from it; an older one shows the slugs. One with a pointings
-- table lists each observation's pointings. Public, like
-- release_query. NULL when the tag is not a published release with a schema.
CREATE OR REPLACE FUNCTION public.release_summary(p_tag text)
RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
SET statement_timeout = '8s'
AS $$
DECLARE
  v_schema text;
  v_has_programs boolean;
  v_has_observations boolean;
  v_has_pointings boolean;
  v_out jsonb;
BEGIN
  SELECT r.schema_name INTO v_schema FROM public.releases r WHERE r.tag = p_tag;
  IF v_schema IS NULL THEN RETURN NULL; END IF;
  v_has_programs := to_regclass(format('%I.programs', v_schema)) IS NOT NULL;
  v_has_observations := to_regclass(format('%I.observations', v_schema)) IS NOT NULL;
  v_has_pointings := to_regclass(format('%I.pointings', v_schema)) IS NOT NULL;
  EXECUTE format($q$
    WITH s AS (
      SELECT program_slug, observation, field, grating, target_name, file_size, crds_context, cfpipe_version, jwst_version, reduced_at
      FROM %1$I.spectra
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
          'last_reduced_at', p.last_reduced_at) || %2$s ORDER BY p.program_slug), '[]'::jsonb) FROM prog p %3$s),
      'observations', (SELECT COALESCE(jsonb_agg(jsonb_build_object(
          'observation', o.observation, 'program_slug', o.program_slug, 'field', o.field, 'gratings', o.gratings,
          'target_count', o.target_count, 'spectrum_count', o.spectrum_count, 'total_size_bytes', o.total_size_bytes,
          'crds_context', o.crds_context, 'cfpipe_version', o.cfpipe_version, 'jwst_version', o.jwst_version,
          'reduced_at', o.reduced_at) || %4$s || %7$s ORDER BY o.observation), '[]'::jsonb) FROM obs o %5$s),
      'fields', (SELECT COALESCE(jsonb_agg(DISTINCT s.field), '[]'::jsonb) FROM s),
      'gratings', (SELECT COALESCE(jsonb_agg(DISTINCT s.grating), '[]'::jsonb) FROM s),
      'bands', (SELECT COALESCE(jsonb_agg(left(a.attname, -5) ORDER BY a.attname), '[]'::jsonb)
                FROM pg_attribute a
                WHERE a.attrelid = to_regclass(%6$L) AND a.attnum > 0 AND NOT a.attisdropped AND a.attname LIKE '%%\_flux'),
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
    -- the bands: the per-band flux columns of the wide photometry table
    format('%I.photometry_wide', v_schema),
    -- the pointings of each observation, in the release's own columns (a
    -- release from before the table has none)
    CASE WHEN v_has_pointings
         THEN format('jsonb_build_object(''pointings'', COALESCE((SELECT jsonb_agg(to_jsonb(pt) - ''observation'' ORDER BY pt.pointing_id) FROM %I.pointings pt WHERE pt.observation = o.observation), ''[]''::jsonb))', v_schema)
         ELSE '''{}''::jsonb' END
  ) INTO v_out;
  RETURN v_out;
END;
$$;

COMMENT ON FUNCTION public.release_summary(text) IS 'Programs, observations, fields, gratings, photometry bands and totals of a published data release, counted from the release''s own tables. Public. NULL when the tag is not a published release with a schema.';

REVOKE ALL ON FUNCTION public.release_summary(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.release_summary(text) TO anon, authenticated, service_role;


-- snapshot_summary(tag): release_summary's shape for the release's
-- snapshot, counted under the caller's row rules (SECURITY INVOKER): the
-- programs, observations and counts are the ones this account may read.
CREATE OR REPLACE FUNCTION public.snapshot_summary(p_tag text)
RETURNS jsonb
LANGUAGE plpgsql STABLE
SET search_path = public, pg_temp
SET statement_timeout = '8s'
AS $$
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
$$;

COMMENT ON FUNCTION public.snapshot_summary(text) IS 'release_summary for a release''s snapshot, counted under the caller''s row rules: the programs, observations and counts this account may read. NULL when the release has no snapshot.';

REVOKE ALL ON FUNCTION public.snapshot_summary(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.snapshot_summary(text) TO authenticated, service_role;


-- dr_set_authors(tag, authors): the ordered list a release is cited as, a
-- JSON array of {name}. The freeze seeds it; an admin edits it, at any time
-- (who is credited is not part of the frozen data).
CREATE OR REPLACE FUNCTION public.dr_set_authors(p_tag text, p_authors jsonb)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_clean jsonb;
BEGIN
  PERFORM dr_require_admin();
  IF NOT EXISTS (SELECT 1 FROM dr_releases WHERE tag = p_tag) THEN
    RAISE EXCEPTION 'no release %', p_tag;
  END IF;
  IF p_authors IS NULL OR jsonb_typeof(p_authors) <> 'array' THEN
    RAISE EXCEPTION 'p_authors must be a JSON array of {name, orcid?, affiliation?}';
  END IF;
  IF jsonb_array_length(p_authors) > 200 THEN
    RAISE EXCEPTION 'at most 200 authors (got %)', jsonb_array_length(p_authors);
  END IF;
  IF EXISTS (SELECT 1 FROM jsonb_array_elements(p_authors) x
             WHERE jsonb_typeof(x) <> 'object' OR btrim(coalesce(x->>'name', '')) = '' OR length(x->>'name') > 200) THEN
    RAISE EXCEPTION 'every author is an object {name} with a name of 1 to 200 characters';
  END IF;
  IF EXISTS (SELECT 1 FROM jsonb_array_elements(p_authors) x
             WHERE (btrim(coalesce(x->>'orcid', '')) <> ''
                    AND btrim(x->>'orcid') !~ '^[0-9]{4}-[0-9]{4}-[0-9]{4}-[0-9]{3}[0-9X]$')
                OR length(coalesce(x->>'affiliation', '')) > 300) THEN
    RAISE EXCEPTION 'an author''s orcid is 0000-0000-0000-0000 (the last character may be X) and an affiliation at most 300 characters';
  END IF;
  -- name, and when given the ORCID iD and the affiliation the DOI record carries
  SELECT COALESCE(jsonb_agg(jsonb_strip_nulls(jsonb_build_object(
             'name', btrim(x.a->>'name'),
             'orcid', NULLIF(btrim(coalesce(x.a->>'orcid', '')), ''),
             'affiliation', NULLIF(btrim(coalesce(x.a->>'affiliation', '')), ''))) ORDER BY x.ord), '[]'::jsonb)
    INTO v_clean
    FROM jsonb_array_elements(p_authors) WITH ORDINALITY AS x(a, ord);
  UPDATE dr_releases SET authors = v_clean, updated_at = now() WHERE tag = p_tag;
  RETURN jsonb_build_object('tag', p_tag, 'authors', v_clean);
END;
$$;

COMMENT ON FUNCTION public.dr_set_authors(text, jsonb) IS 'Set the ordered list a data release is cited as: a JSON array of {name}, each optionally with orcid and affiliation (carried to the DOI record). The freeze seeds it from the deployers of the frozen files; an admin edits it at any time. Admin only.';

REVOKE ALL ON FUNCTION public.dr_set_authors(text, jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_set_authors(text, jsonb) TO authenticated, service_role;


-- What changed since the release before it, per component: counts.changes =
-- {"<instrument>/<field>": {"changed": bool, "added": n, "removed": n,
-- "modified": n, "unchanged": n}, ..., "since": "<tag>"}. `campfire dr
-- release` compares the two file lists (content hashes) and records the
-- result here, so a field release's page can say which instruments changed
-- ("MIRI updated, NIRCam unchanged") without reading two manifests. A fact
-- about the frozen data, so it is set before publication only.
CREATE OR REPLACE FUNCTION public.dr_set_changes(p_tag text, p_changes jsonb)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  r dr_releases%ROWTYPE;
  k text;
  v jsonb;
BEGIN
  PERFORM dr_require_admin();
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.state NOT IN ('frozen', 'exporting', 'exported', 'copying', 'ready') THEN
    RAISE EXCEPTION 'release % is %; what changed is recorded between the freeze and publication', p_tag, r.state;
  END IF;
  IF p_changes IS NULL OR jsonb_typeof(p_changes) <> 'object' THEN
    RAISE EXCEPTION 'p_changes must be a JSON object keyed by component';
  END IF;
  FOR k, v IN SELECT * FROM jsonb_each(p_changes) LOOP
    IF k = 'since' THEN
      IF jsonb_typeof(v) <> 'string' OR NOT EXISTS (SELECT 1 FROM dr_releases o WHERE o.tag = v #>> '{}') THEN
        RAISE EXCEPTION 'since must name a release (got %)', v;
      END IF;
    ELSIF NOT (r.components ? k) THEN
      RAISE EXCEPTION '% is not a component of release %', k, p_tag;
    ELSIF jsonb_typeof(v) <> 'object' OR jsonb_typeof(v->'changed') IS DISTINCT FROM 'boolean'
          OR EXISTS (SELECT 1 FROM unnest(ARRAY['added', 'removed', 'modified', 'unchanged']) c
                     WHERE jsonb_typeof(v->c) IS DISTINCT FROM 'number') THEN
      RAISE EXCEPTION 'component %: expected {changed, added, removed, modified, unchanged}', k;
    END IF;
  END LOOP;
  UPDATE dr_releases SET counts = counts || jsonb_build_object('changes', p_changes), updated_at = now()
   WHERE tag = p_tag;
  RETURN jsonb_build_object('tag', p_tag, 'changes', p_changes);
END;
$$;

COMMENT ON FUNCTION public.dr_set_changes(text, jsonb) IS 'Record what changed in a data release since the one before it, per component (counts.changes; see `campfire dr release`). Between the freeze and publication only. Admin or service_role.';

REVOKE ALL ON FUNCTION public.dr_set_changes(text, jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dr_set_changes(text, jsonb) TO authenticated, service_role;


-- ===========================================================================
-- Privilege hardening (P-1): no PUBLIC / anon EXECUTE on any function
-- Postgres grants EXECUTE to PUBLIC on every new function, and the schema's
-- default privileges used to add anon on top; both made every RPC here callable
-- with the public anon key (findings §0.2). Explicit per-function revokes keep the
-- grants to authenticated / service_role that each function declares above.
-- Generated 2026-10-11 from the catalog; add a line here for every new function.
-- ===========================================================================
REVOKE ALL ON FUNCTION public.accessible_program_slugs() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.readable_program_slugs(p_public text[]) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.apply_object_reconciliation(p_field text, p_inserts jsonb, p_revivals jsonb, p_updates jsonb, p_orphan_ids integer[], p_updated_at timestamp with time zone) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.authorize_device_code(p_user_code text, p_user_id uuid) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.bulk_set_target_object_fks(p_pairs jsonb, p_updated_at timestamp with time zone) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.can_comment() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.can_inspect() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.check_device_code_status(p_device_code text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.claim_deploy_scope(p_scope_type text, p_scope_key text, p_expected_version integer, p_actor uuid) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.cleanup_expired_device_codes() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.cleanup_expired_refresh_tokens() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.compute_object_redshift_auto(p_field text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.consume_device_code(p_device_code text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.count_distinct_inspected_objects(p_user_id uuid) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.deny_device_code(p_user_code text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.filter_accessible_storage_keys(p_keys text[], p_program_slugs text[], p_include_unpublished boolean) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.filter_link_storage_keys(p_keys text[], p_program_slugs text[], p_observation text, p_field text, p_include_drafts boolean) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.fitsgl_dataset_is_public(p_field text, p_tiles text[], p_bands text[], p_pixel_scale text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_activity_feed(p_include_comments boolean, p_include_inspections boolean, p_user_ids uuid[], p_include_system boolean, p_field_names text[], p_page integer, p_page_size integer) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_activity_users() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_adjacent_objects(p_current_object_name text, p_program_slugs text[], p_filter_programs text[], p_fields text[], p_gratings text[], p_gratings_mode text, p_observations text[], p_redshift_quality integer[], p_redshift_min double precision, p_redshift_max double precision, p_max_snr_min double precision, p_max_snr_max double precision, p_max_exposure_time_min double precision, p_max_exposure_time_max double precision, p_search text, p_inspected_only boolean, p_needs_review boolean, p_list_ids integer[], p_list_ids_mode text, p_coord_ra double precision, p_coord_dec double precision, p_radius_degrees double precision, p_sort_column text, p_sort_direction text, p_has_photometry boolean, p_photo_z_min double precision, p_photo_z_max double precision, p_comment_search text, p_comment_search_scope text, p_comment_user_id uuid, p_include_unpublished boolean, p_line text, p_line_snr_min double precision, p_line_snr_max double precision, p_line_include_stale boolean, p_band text, p_band_mag_min double precision, p_band_mag_max double precision, p_band_snr_min double precision, p_band_snr_max double precision, p_line_columns jsonb, p_band_columns jsonb, p_object_ids integer[]) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_admin_deploy_events(p_action text, p_observation text, p_field text, p_sort_column text, p_sort_direction text, p_page integer, p_page_size integer) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_admin_deployments(p_status text, p_instrument text, p_sort_column text, p_sort_direction text, p_page integer, p_page_size integer) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_admin_exposure_facets() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_admin_exposure_neighbors(p_current_id integer, p_field text, p_filter text, p_detector text, p_review_status text, p_stage text, p_correction text, p_sort_column text, p_sort_direction text, p_window integer, p_search text, p_instrument text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_admin_exposures(p_field text, p_filter text, p_detector text, p_review_status text, p_stage text, p_correction text, p_sort_column text, p_sort_direction text, p_page integer, p_page_size integer, p_search text, p_instrument text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_admin_storage_facets() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_admin_storage_objects(p_product_type text, p_status text, p_field text, p_observation text, p_backend text, p_sort_column text, p_sort_direction text, p_page integer, p_page_size integer, p_search text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_csv_export_objects(p_program_slugs text[], p_filter_programs text[], p_fields text[], p_gratings text[], p_gratings_mode text, p_redshift_quality integer[], p_redshift_min double precision, p_redshift_max double precision, p_max_snr_min double precision, p_max_snr_max double precision, p_max_exposure_time_min double precision, p_max_exposure_time_max double precision, p_search text, p_inspected_only boolean, p_needs_review boolean, p_list_ids integer[], p_list_ids_mode text, p_coord_ra double precision, p_coord_dec double precision, p_radius_degrees double precision, p_has_photometry boolean, p_photo_z_min double precision, p_photo_z_max double precision, p_comment_search text, p_comment_search_scope text, p_comment_user_id uuid, p_include_unpublished boolean, p_line text, p_line_snr_min double precision, p_line_snr_max double precision, p_line_include_stale boolean, p_band text, p_band_mag_min double precision, p_band_mag_max double precision, p_band_snr_min double precision, p_band_snr_max double precision, p_line_columns jsonb, p_band_columns jsonb, p_object_ids integer[], p_after_object_name text, p_page_size integer) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_csv_export_spectra(p_program_slugs text[], p_filter_programs text[], p_fields text[], p_gratings text[], p_gratings_mode text, p_observations text[], p_redshift_quality integer[], p_redshift_min double precision, p_redshift_max double precision, p_max_snr_min double precision, p_max_snr_max double precision, p_max_exposure_time_min double precision, p_max_exposure_time_max double precision, p_dq_flags_include_any integer, p_dq_flags_include_all integer, p_dq_flags_exclude integer, p_list_ids integer[], p_list_ids_mode text, p_search text, p_inspected_only boolean, p_needs_review boolean, p_has_photometry boolean, p_comment_search text, p_comment_search_scope text, p_comment_user_id uuid, p_coord_ra double precision, p_coord_dec double precision, p_radius_degrees double precision, p_include_unpublished boolean, p_line text, p_line_snr_min double precision, p_line_snr_max double precision, p_line_include_stale boolean, p_band text, p_band_mag_min double precision, p_band_mag_max double precision, p_band_snr_min double precision, p_band_snr_max double precision, p_line_columns jsonb, p_band_columns jsonb, p_spectrum_ids integer[], p_after_id integer, p_page_size integer) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_database_overview(p_include_unpublished boolean) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_deploy_scope_version(p_scope_type text, p_scope_key text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_download_stats(p_days integer) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_field_object_markers(p_field text, p_include_unpublished boolean, p_cursor text, p_page_size integer) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_field_shutters(p_field text, p_cursor integer, p_page_size integer, p_ra_min double precision, p_ra_max double precision, p_dec_min double precision, p_dec_max double precision) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_filtered_object_ids(p_program_slugs text[], p_filter_programs text[], p_fields text[], p_gratings text[], p_gratings_mode text, p_observations text[], p_redshift_quality integer[], p_redshift_min double precision, p_redshift_max double precision, p_max_snr_min double precision, p_max_snr_max double precision, p_max_exposure_time_min double precision, p_max_exposure_time_max double precision, p_search text, p_inspected_only boolean, p_needs_review boolean, p_list_ids integer[], p_list_ids_mode text, p_coord_ra double precision, p_coord_dec double precision, p_radius_degrees double precision, p_has_photometry boolean, p_photo_z_min double precision, p_photo_z_max double precision, p_comment_search text, p_comment_search_scope text, p_comment_user_id uuid, p_sort_column text, p_sort_direction text, p_include_unpublished boolean, p_line text, p_line_snr_min double precision, p_line_snr_max double precision, p_line_include_stale boolean, p_band text, p_band_mag_min double precision, p_band_mag_max double precision, p_band_snr_min double precision, p_band_snr_max double precision, p_line_columns jsonb, p_band_columns jsonb, p_object_ids integer[]) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_filtered_objects_paginated(p_program_slugs text[], p_filter_programs text[], p_fields text[], p_gratings text[], p_gratings_mode text, p_observations text[], p_redshift_quality integer[], p_redshift_min double precision, p_redshift_max double precision, p_max_snr_min double precision, p_max_snr_max double precision, p_max_exposure_time_min double precision, p_max_exposure_time_max double precision, p_search text, p_inspected_only boolean, p_needs_review boolean, p_list_ids integer[], p_list_ids_mode text, p_coord_ra double precision, p_coord_dec double precision, p_radius_degrees double precision, p_has_photometry boolean, p_photo_z_min double precision, p_photo_z_max double precision, p_comment_search text, p_comment_search_scope text, p_comment_user_id uuid, p_sort_column text, p_sort_direction text, p_page integer, p_page_size integer, p_include_unpublished boolean, p_line text, p_line_snr_min double precision, p_line_snr_max double precision, p_line_include_stale boolean, p_band text, p_band_mag_min double precision, p_band_mag_max double precision, p_band_snr_min double precision, p_band_snr_max double precision, p_include_count boolean, p_after_sort_text text, p_after_sort_num double precision, p_after_tiebreak text[], p_viewer_id uuid, p_object_ids integer[], p_line_columns jsonb, p_band_columns jsonb, p_measurements_display_only boolean) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_filtered_spectra_paginated(p_program_slugs text[], p_filter_programs text[], p_fields text[], p_gratings text[], p_gratings_mode text, p_observations text[], p_redshift_quality integer[], p_redshift_min double precision, p_redshift_max double precision, p_max_snr_min double precision, p_max_snr_max double precision, p_max_exposure_time_min double precision, p_max_exposure_time_max double precision, p_dq_flags_include_any integer, p_dq_flags_include_all integer, p_dq_flags_exclude integer, p_list_ids integer[], p_list_ids_mode text, p_search text, p_inspected_only boolean, p_needs_review boolean, p_has_photometry boolean, p_comment_search text, p_comment_search_scope text, p_comment_user_id uuid, p_coord_ra double precision, p_coord_dec double precision, p_radius_degrees double precision, p_sort_column text, p_sort_direction text, p_page integer, p_page_size integer, p_include_thumbnails boolean, p_include_unpublished boolean, p_line text, p_line_snr_min double precision, p_line_snr_max double precision, p_line_include_stale boolean, p_band text, p_band_mag_min double precision, p_band_mag_max double precision, p_band_snr_min double precision, p_band_snr_max double precision, p_include_count boolean, p_after_sort_text text, p_after_sort_num double precision, p_after_tiebreak text[], p_spectrum_ids integer[], p_line_columns jsonb, p_band_columns jsonb, p_measurements_display_only boolean) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_lifecycle_status() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_line_fits_for_sync(p_program_slugs text[], p_updated_since timestamp with time zone, p_limit integer, p_include_unpublished boolean, p_include_counts boolean, p_after_id integer) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_lists_for_sync(p_user_id uuid, p_include_unpublished boolean) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_nearby_shutters(p_ra double precision, p_dec double precision, p_radius_arcsec double precision, p_field text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_nircam_field_summary(p_field text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_nircam_fields() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_objects_for_sync(p_program_slugs text[], p_user_id uuid, p_updated_since timestamp with time zone, p_limit integer, p_include_counts boolean, p_include_unpublished boolean, p_after_object_name text, p_filter_program_slugs text[]) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_objects_near(p_ra double precision, p_dec double precision, p_radius_degrees double precision, p_program_slugs text[], p_limit integer, p_exclude_object_name text, p_include_unpublished boolean) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_observation_manifest(p_obs_name text, p_program_slugs text[], p_include_unpublished boolean) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_observation_stats(p_program_slugs text[], p_include_unpublished boolean) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_observations_overview(p_program_slugs text[], p_include_unpublished boolean) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_photometry_for_sync(p_program_slugs text[], p_updated_since timestamp with time zone, p_limit integer, p_include_unpublished boolean, p_include_counts boolean, p_after_id integer) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_program_stats() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_programs_overview() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_spectra_for_sync(p_program_slugs text[], p_user_id uuid, p_updated_since timestamp with time zone, p_limit integer, p_include_counts boolean, p_include_unpublished boolean, p_after_spectrum_name text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_storage_budget() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_storage_objects_for_sync(p_program_slugs text[], p_updated_since timestamp with time zone, p_limit integer, p_include_counts boolean, p_include_unpublished boolean, p_after_id bigint, p_product_types text[], p_observations text[], p_fields text[]) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_sync_deletions(p_since timestamp with time zone) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.get_user_profile_stats(p_user_id uuid) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.increment_tile_version(p_field text, p_filter text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.is_admin() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.is_group_account() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.is_link_account() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.line_fit_stale_redshift(p_object_version integer, p_object_quality integer, p_object_redshift double precision, p_fit_object_version integer, p_fit_z_quality integer, p_fit_z_used double precision) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.line_fit_stale_spectrum(p_file_hash text, p_science_hash text, p_fit_spectrum_hash text, p_fit_science_hash text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.link_allows_download() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.link_field() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.link_observation() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.link_sees_drafts() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.log_deploy_event(p_action text, p_actor uuid, p_deployment_id integer, p_observation text, p_field text, p_affected_count integer, p_metadata jsonb, p_host text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.member_editable_list_ids() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.object_band_values(p_band text, p_mag_min double precision, p_mag_max double precision, p_snr_min double precision, p_snr_max double precision, p_program_slugs text[], p_include_unpublished boolean) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.object_line_snr(p_object_id integer, p_line text, p_include_stale boolean, p_program_slugs text[], p_include_unpublished boolean) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.object_line_values(p_line text, p_snr_min double precision, p_snr_max double precision, p_include_stale boolean, p_program_slugs text[], p_include_unpublished boolean) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.object_scoped_aggregates(p_object_id integer, p_program_slugs text[], p_include_unpublished boolean) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.objects_matching_band_filter(p_band text, p_mag_min double precision, p_mag_max double precision, p_snr_min double precision, p_snr_max double precision, p_program_slugs text[], p_include_unpublished boolean) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.objects_matching_grating_filter(p_gratings text[], p_gratings_mode text, p_program_slugs text[], p_include_unpublished boolean) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.objects_matching_line_filter(p_line text, p_snr_min double precision, p_snr_max double precision, p_include_stale boolean, p_program_slugs text[], p_include_unpublished boolean) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.objects_matching_observation_filter(p_observations text[], p_program_slugs text[], p_include_unpublished boolean) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.recompute_has_published_spectrum(p_target_names text[], p_field text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.recompute_needs_review(p_object_ids integer[]) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.seed_reviewed_spectra(p_after_id integer, p_limit integer, p_object_ids integer[], p_dry_run boolean) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.recompute_object_search_text(p_object_ids integer[]) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.recompute_target_aggregates(p_target_names text[]) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.redeem_access_code(p_code text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.refresh_all_matviews() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.refresh_filter_options() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.refresh_observations_overview() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.refresh_programs_overview() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.relink_list_members_for_field(p_field text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.relink_photometry_for_field(p_field text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.revoke_all_user_refresh_tokens(p_user_id uuid) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.revoke_refresh_token(p_token_id uuid, p_user_id uuid) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.rotate_refresh_token(p_old_token_hash text, p_new_token_hash text, p_expires_at timestamp with time zone, p_client_ip text, p_user_agent text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.scoped_program_slugs(p_program_slugs text[]) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.set_deployment_status(p_deployment_id integer, p_to text, p_actor uuid, p_host text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.set_spectra_deploy_status(p_spectrum_db_ids integer[], p_to text, p_action text, p_actor uuid, p_deployment_id integer, p_host text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.spectra_matching_line_filter(p_line text, p_snr_min double precision, p_snr_max double precision, p_include_stale boolean) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.sync_photometry_to_objects(p_field text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.sync_snapshot_begin(p_format_version integer) FROM PUBLIC, anon;
-- =============================================================================
-- identify_files: any file is identifiable by its bytes
-- =============================================================================
-- `campfire identify FILE...`: for each file's whole-file sha256 (and science
-- hash when the caller could compute one), everything the archive knows about
-- those bytes, under an EXPLICIT scope (the bearer routes run as the service
-- role, which carries no auth.uid()): p_program_slugs is the caller's
-- accessible_program_slugs(), p_include_unpublished its admin flag (drafts,
-- and releases in any state past their freeze, as on /api/v1/dr/<tag>/files).
--
-- Per input (in input order), a jsonb object:
--   live      the live spectra whose file_hash is the sha256 or whose
--             science_hash is the science hash (match: file | science), each
--             with the live registry row's deployed_at (the bytes' last write),
--             plus every other live product whose registry content_hash is the
--             sha256 (a mosaic, a sidecar), under filter_accessible_storage_keys
--   releases  the release members matching by the frozen file_hash (the live
--             bytes at the freeze), the stamped archive bytes (stamped_hash),
--             the manifest's content_hash, or the science hash; `current` says
--             whether the live spectrum (same spectra.spectrum_id) still carries the
--             frozen science hash, `live_deployed_at` when its bytes last
--             changed; field products (mosaics, no program) are open to every
--             account, as the manifest files are
--   collected the archive tombstones whose key carries the sha256 (archive
--             keys are archive/<sha256 hex>/<relpath>): the bytes were
--             archived once and collected on that date
-- The client phrases the answer (campfire/identify.py); nothing here is a
-- sentence. Hashes are 'sha256:<64 hex>' strings; anything else matches
-- nothing (never an error: a reader hands over whatever it hashed).
-- Service role ONLY: the scope is whatever the caller passes, so an
-- authenticated PostgREST caller could name any program and the admin flag
-- (local Codex on the P5-2 PR); the bearer route is the one caller and it
-- passes the principal's own scope.
CREATE OR REPLACE FUNCTION public.identify_files(
  p_files jsonb,
  p_program_slugs text[],
  p_include_unpublished boolean DEFAULT false
)
RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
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
$$;

COMMENT ON FUNCTION public.identify_files(jsonb, text[], boolean) IS 'What the archive knows about files by their bytes (P5-2, campfire identify): per input {sha256, science_hash}, the live spectra, the release members (with current = the live spectrum still carries the frozen science hash) and the archive tombstones matching, under the caller''s explicit program scope (p_include_unpublished = admin: drafts and every release past its freeze). The client phrases the answer.';

REVOKE ALL ON FUNCTION public.identify_files(jsonb, text[], boolean) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.identify_files(jsonb, text[], boolean) TO service_role;

-- dr_program_roster(tag): the programs of a frozen release (those public at
-- its freeze: a release is public), each with its spectra and the distinct
-- cfpipe versions / CRDS contexts they were reduced with. The same for every
-- caller. SECURITY DEFINER, service_role only: the routes attach it.
DROP FUNCTION IF EXISTS public.dr_program_roster(text, text[]);

CREATE OR REPLACE FUNCTION public.dr_program_roster(p_tag text)
RETURNS jsonb
LANGUAGE sql
STABLE SECURITY DEFINER
SET search_path = public
AS $$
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
$$;

COMMENT ON FUNCTION public.dr_program_roster(text) IS 'The programs of a release (those public at its freeze), each with spectra, cfpipe_versions and crds_contexts: what campfire cite and the release record list. The same for every caller.';

REVOKE ALL ON FUNCTION public.dr_program_roster(text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.dr_program_roster(text) TO service_role;

-- db_stall_status(): is the database stuck on its disk or on locks? Read by
-- the web's status probe (web/lib/server/db-status.ts) behind /api/health and
-- the site-wide degraded banner. A READ on purpose: during the 2026-11-06
-- Jetstream2 volume stall reads were served from cache while every COMMIT
-- waited minutes on the WAL fsync, so a write probe would have hung and held
-- a PostgREST connection per attempt, while this one sees the waiters. Ages
-- are since the statement started (a COMMIT stuck on the flush ages from the
-- COMMIT), counted from 5 s for WAL waits and 30 s for lock waits; the web
-- decides what is degraded. SECURITY DEFINER so the owner's pg_read_all_stats
-- sees every role's wait events; service_role only.
CREATE OR REPLACE FUNCTION public.db_stall_status()
RETURNS jsonb
LANGUAGE sql
STABLE SECURITY DEFINER
SET search_path = pg_catalog
AS $$
  SELECT jsonb_build_object(
           'wal_waiters', count(*) FILTER (WHERE s.wal AND s.age_s >= 5),
           'wal_wait_s', COALESCE(round(max(s.age_s) FILTER (WHERE s.wal)), 0),
           'lock_waiters', count(*) FILTER (WHERE s.lck AND s.age_s >= 30),
           'lock_wait_s', COALESCE(round(max(s.age_s) FILTER (WHERE s.lck)), 0))
  FROM (SELECT extract(epoch FROM now() - a.state_change) AS age_s,
               (a.wait_event_type = 'IO' AND a.wait_event IN ('WalSync', 'WalWrite', 'WalInitSync', 'WalInitWrite'))
                 OR (a.wait_event_type = 'LWLock' AND a.wait_event IN ('WALWrite', 'WALInsert')) AS wal,
               a.wait_event_type = 'Lock' AS lck
        FROM pg_stat_activity a
        WHERE a.state = 'active'
          AND a.backend_type = 'client backend'
          AND a.pid <> pg_backend_pid()) s;
$$;

COMMENT ON FUNCTION public.db_stall_status() IS 'Backends stuck on the WAL flush (>= 5 s) or on a lock (>= 30 s), with the oldest wait of each, for the web status probe behind /api/health and the degraded banner. A read, so it answers while commits hang on a stalled disk.';

REVOKE ALL ON FUNCTION public.db_stall_status() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.db_stall_status() TO service_role;


REVOKE ALL ON FUNCTION public.update_api_key_last_used(key_hash_input text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.validate_api_key(key_hash_input text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.validate_refresh_token(p_token_hash text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.viewable_list_ids() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_visible_tags() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_require_admin() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_cron_unschedule(p_tag text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_parse_components(p_components jsonb) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_freeze_job(p_tag text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_enqueue_freeze(p_tag text, p_components jsonb, p_notes text, p_inline boolean, p_version_label text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_purge_release(p_tag text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_export_begin(p_tag text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_bytes_pending(p_tag text, p_after text, p_limit integer, p_include_failed boolean, p_prefix text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_bytes_mark(p_tag text, p_results jsonb, p_claim uuid) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_archive_claim(p_tag text, p_claim uuid) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_archive_release(p_tag text, p_claim uuid) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_bytes_summary(p_tag text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_publish(p_tag text, p_doi text, p_known_issues text, p_rehearsal boolean) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_withdraw(p_tag text, p_reason text, p_affects text, p_replaced_by text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_diff(p_tag text, p_limit integer) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_observation_references(p_observation text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_page_set(p_tag text, p_markdown text, p_assets jsonb) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_derive_state(p_tag text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_export_invalidate(p_tag text, p_stream text, p_partition text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_export_key(p_tag text, p_stream text, p_partition text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_export_content_key(p_base text, p_sha256 text, p_claim uuid) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_export_status(p_tag text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_export_mark(p_tag text, p_stream text, p_partition text, p_state text, p_sha256 text, p_size_bytes bigint, p_rows integer, p_error text, p_claim uuid) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_export_partitions(p_tag text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.dr_export_rows(p_tag text, p_stream text, p_partition text, p_after text, p_limit integer) FROM PUBLIC, anon;

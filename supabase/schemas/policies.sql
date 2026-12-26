-- =============================================================================
-- CAMPFIRE Supabase Schema: RLS Policies
-- =============================================================================
-- Canonical source of truth for all Row Level Security policies.
-- Do NOT read migration files to understand current signatures or behavior.
--
-- Workflow: edit here → run apply.sh → supabase db diff → commit migration
-- =============================================================================


-- NOTE: RLS helper functions (is_admin, can_comment, accessible_program_slugs)
-- are defined in functions.sql, which is applied before this file.


-- =============================================================================
-- user_profiles
-- =============================================================================

ALTER TABLE user_profiles ENABLE ROW LEVEL SECURITY;

-- All authenticated users can read all profiles (needed for comment author
-- names, inspection tracking "last inspected by", admin user list).
--
-- EXCEPT link accounts, which see only
-- themselves. This is the sharpest edge in the whole share-link feature: a link
-- account is a real authenticated principal, so without this conjunct handing
-- someone a share link would also hand them the name and username of every
-- CAMPFIRE user. It reads its own row so AuthContext can resolve
-- is_link_account and strip the nav.
DROP POLICY IF EXISTS "authenticated_select_profiles" ON user_profiles;
CREATE POLICY "authenticated_select_profiles"
  ON user_profiles FOR SELECT TO authenticated
  USING (
    (SELECT NOT public.is_link_account())
    OR user_id = (SELECT auth.uid())
  );

-- Users can update their own profile (name, preferences). Not a share-link
-- account: its row is the link's, the same for everyone who opens it.
DROP POLICY IF EXISTS "self_update_profile" ON user_profiles;
CREATE POLICY "self_update_profile"
  ON user_profiles FOR UPDATE TO authenticated
  USING (user_id = (SELECT auth.uid()) AND (SELECT NOT public.is_link_account()))
  WITH CHECK (user_id = (SELECT auth.uid()) AND (SELECT NOT public.is_link_account()));

-- Admins can update any profile (is_admin, can_comment toggles).
DROP POLICY IF EXISTS "admin_update_profile" ON user_profiles;
CREATE POLICY "admin_update_profile"
  ON user_profiles FOR UPDATE TO authenticated
  USING ((SELECT public.is_admin()))
  WITH CHECK ((SELECT public.is_admin()));

-- Admins can delete profiles (user management).
DROP POLICY IF EXISTS "admin_delete_profile" ON user_profiles;
CREATE POLICY "admin_delete_profile"
  ON user_profiles FOR DELETE TO authenticated
  USING ((SELECT public.is_admin()));

-- Admins can insert profiles (manual user creation).
DROP POLICY IF EXISTS "admin_insert_profile" ON user_profiles;
CREATE POLICY "admin_insert_profile"
  ON user_profiles FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));


-- =============================================================================
-- user_program_access
-- =============================================================================

ALTER TABLE user_program_access ENABLE ROW LEVEL SECURITY;

-- Users can see their own access grants.
DROP POLICY IF EXISTS "self_select_access" ON user_program_access;
CREATE POLICY "self_select_access"
  ON user_program_access FOR SELECT TO authenticated
  USING (user_id = (SELECT auth.uid()));

-- Admins can see all access grants (user management panel).
DROP POLICY IF EXISTS "admin_select_access" ON user_program_access;
CREATE POLICY "admin_select_access"
  ON user_program_access FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

-- Admins can grant program access.
DROP POLICY IF EXISTS "admin_insert_access" ON user_program_access;
CREATE POLICY "admin_insert_access"
  ON user_program_access FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

-- Admins can revoke program access.
DROP POLICY IF EXISTS "admin_delete_access" ON user_program_access;
CREATE POLICY "admin_delete_access"
  ON user_program_access FOR DELETE TO authenticated
  USING ((SELECT public.is_admin()));


-- =============================================================================
-- programs
-- =============================================================================

ALTER TABLE programs ENABLE ROW LEVEL SECURITY;

-- Public programs visible to all authenticated users.
-- Private programs visible only to users with explicit access.
--
-- Link accounts see only the program their
-- scope belongs to -- accessible_program_slugs() already excludes the is_public
-- union for them, and this policy has to say the same thing directly since it
-- predates that helper and tests is_public inline.
DROP POLICY IF EXISTS "accessible_programs_select" ON programs;
CREATE POLICY "accessible_programs_select"
  ON programs FOR SELECT TO authenticated
  USING (
    CASE WHEN (SELECT public.is_link_account()) THEN
      program_slug = ANY((SELECT public.accessible_program_slugs())::text[])
    ELSE
      is_public = true
      OR programs.program_slug IN (SELECT upa.program_slug FROM user_program_access upa WHERE upa.user_id = (SELECT auth.uid()))
    END
  );

-- Admins can see all programs (including private ones without access).
DROP POLICY IF EXISTS "admin_programs_select" ON programs;
CREATE POLICY "admin_programs_select"
  ON programs FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

-- Admins can insert programs (deploy CLI: sync-programs).
DROP POLICY IF EXISTS "admin_programs_insert" ON programs;
CREATE POLICY "admin_programs_insert"
  ON programs FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

-- Admins can update programs (toggle is_public, edit metadata).
DROP POLICY IF EXISTS "admin_programs_update" ON programs;
CREATE POLICY "admin_programs_update"
  ON programs FOR UPDATE TO authenticated
  USING ((SELECT public.is_admin()))
  WITH CHECK ((SELECT public.is_admin()));


-- =============================================================================
-- fields  (issue #303 — NIRCam field registry)
-- =============================================================================

ALTER TABLE fields ENABLE ROW LEVEL SECURITY;

-- A field is visible once it has at least one published NIRCam mosaic — mirrors
-- the deploy_status gate on mosaics so a field's config (name, filters,
-- tangent point) is not exposed while its data is still draft. Admins see all.
--
-- Link accounts see only their own field's
-- config row, and only when the link may see some mosaic of it -- an
-- include_drafts link can see a field whose data is still entirely in prep,
-- which is exactly the "shared but not published" case.
DROP POLICY IF EXISTS "accessible_fields_select" ON fields;
CREATE POLICY "accessible_fields_select"
  ON fields FOR SELECT TO authenticated
  USING (
    CASE WHEN (SELECT public.is_link_account()) THEN
      field = (SELECT public.link_field())
      AND EXISTS (
        SELECT 1 FROM mosaics ni
        WHERE ni.field = fields.field
          AND (ni.deploy_status = 'published'
               OR (ni.deploy_status = 'draft' AND (SELECT public.link_sees_drafts())))
      )
    ELSE
      EXISTS (
        SELECT 1 FROM mosaics ni
        WHERE ni.field = fields.field AND ni.deploy_status = 'published'
      )
      OR (SELECT public.is_admin())
    END
  );

-- Admins can insert/update fields (deploy CLI: sync-fields + nircam deploy).
DROP POLICY IF EXISTS "admin_fields_insert" ON fields;
CREATE POLICY "admin_fields_insert"
  ON fields FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "admin_fields_update" ON fields;
CREATE POLICY "admin_fields_update"
  ON fields FOR UPDATE TO authenticated
  USING ((SELECT public.is_admin()))
  WITH CHECK ((SELECT public.is_admin()));


-- =============================================================================
-- observations
-- =============================================================================

ALTER TABLE observations ENABLE ROW LEVEL SECURITY;

-- Observations visible if the parent program is accessible.
-- Share links: a link sees only the one
-- observation it was minted for, not its program's siblings.
DROP POLICY IF EXISTS "accessible_observations_select" ON observations;
CREATE POLICY "accessible_observations_select"
  ON observations FOR SELECT TO authenticated
  USING (
    program_slug = ANY((SELECT public.accessible_program_slugs())::text[])
    AND ((SELECT NOT public.is_link_account())
         OR observation = (SELECT public.link_observation()))
  );

-- Admins can insert observations (deploy CLI).
DROP POLICY IF EXISTS "admin_observations_insert" ON observations;
CREATE POLICY "admin_observations_insert"
  ON observations FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

-- Admins can update observations (deploy CLI: last_deployed_at, counts).
DROP POLICY IF EXISTS "admin_observations_update" ON observations;
CREATE POLICY "admin_observations_update"
  ON observations FOR UPDATE TO authenticated
  USING ((SELECT public.is_admin()))
  WITH CHECK ((SELECT public.is_admin()));


-- =============================================================================
-- pointings
-- =============================================================================

ALTER TABLE pointings ENABLE ROW LEVEL SECURITY;

-- A pointing is readable iff its observation is: the EXISTS runs under the
-- caller's own observations RLS (program access, share-link scope). No write
-- policy: only sync_observation_pointings (SECURITY DEFINER) writes the table.
DROP POLICY IF EXISTS "select_pointings_by_observation" ON pointings;
CREATE POLICY "select_pointings_by_observation"
  ON pointings FOR SELECT TO authenticated
  USING (EXISTS (SELECT 1 FROM public.observations o WHERE o.observation = pointings.observation));


-- =============================================================================
-- targets (renamed from objects)
-- =============================================================================

ALTER TABLE targets ENABLE ROW LEVEL SECURITY;

-- Targets visible if their program is accessible.
DROP POLICY IF EXISTS "select_targets_by_access" ON targets;
CREATE POLICY "select_targets_by_access"
  ON targets FOR SELECT TO authenticated
  USING (
    -- Program scope; is_public first as a planner aid (see select_objects_by_access).
    (((SELECT NOT public.is_link_account()) AND is_public)
     OR program_slug = ANY((SELECT public.accessible_program_slugs())::text[]))
    -- B1 (#217): hide targets whose only spectra are unpublished. Covers the
    -- target-derived readers that never join spectra (map markers, sed-plot,
    -- /api/targets/[id], tile-thumbnail). Admins see all.
    AND (has_published_spectrum OR (SELECT public.is_admin())
         OR (SELECT public.link_sees_drafts()))
    -- Share links: narrow from the whole
    -- program to the one shared observation. accessible_program_slugs() already
    -- pinned a link to its scope's program, but a program can hold many
    -- observations and only one of them was shared.
    AND ((SELECT NOT public.is_link_account())
         OR observation = (SELECT public.link_observation()))
  );

-- Users with can_inspect permission can update targets in accessible programs.
DROP POLICY IF EXISTS "update_targets_by_access" ON targets;
CREATE POLICY "update_targets_by_access"
  ON targets FOR UPDATE TO authenticated
  USING (
    program_slug = ANY((SELECT public.accessible_program_slugs())::text[])
    AND (SELECT public.can_inspect())
    -- B1 (#217): a non-admin inspector cannot mutate a target with no published
    -- spectrum (defense-in-depth; can't see it anyway via select policy).
    AND (has_published_spectrum OR (SELECT public.is_admin()))
  );

-- Admins can insert targets (deploy CLI).
DROP POLICY IF EXISTS "admin_targets_insert" ON targets;
CREATE POLICY "admin_targets_insert"
  ON targets FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

-- Admins can update all target fields (deploy CLI: pipeline fields).
DROP POLICY IF EXISTS "admin_targets_update" ON targets;
CREATE POLICY "admin_targets_update"
  ON targets FOR UPDATE TO authenticated
  USING ((SELECT public.is_admin()))
  WITH CHECK ((SELECT public.is_admin()));

-- Admins can delete targets (deploy CLI: remove/un-deploy observation).
DROP POLICY IF EXISTS "admin_targets_delete" ON targets;
CREATE POLICY "admin_targets_delete"
  ON targets FOR DELETE TO authenticated
  USING ((SELECT public.is_admin()));


-- =============================================================================
-- objects
-- =============================================================================

ALTER TABLE objects ENABLE ROW LEVEL SECURITY;

-- Objects visible if any of their member programs are accessible.
-- Uses the programs[] array column (populated at deploy time) to avoid
-- a JOIN to targets on every read.
DROP POLICY IF EXISTS "select_objects_by_access" ON objects;
CREATE POLICY "select_objects_by_access"
  ON objects FOR SELECT TO authenticated
  USING (
    -- Program scope. `is_public` (trigger-maintained: any member program is
    -- public) is tested FIRST so the planner sees a real column's statistics
    -- (~76% true) instead of the opaque InitPlan array, whose default ~1%
    -- selectivity made it pick idx_objects_programs over the filter's own
    -- index (#533: 100x under-estimate, 84 ms -> 9 ms on a redshift scan).
    -- Same row set: for every non-link caller accessible_program_slugs()
    -- contains every public program. Link accounts are scoped to their one
    -- program, so they take only the second disjunct.
    (((SELECT NOT public.is_link_account()) AND is_public)
     OR programs && (SELECT public.accessible_program_slugs()))
    -- B1 (#217): hide objects whose only member spectra are unpublished. Admins
    -- see all. has_published_spectrum is recomputed by reconcile from members.
    AND (has_published_spectrum OR (SELECT public.is_admin())
         OR (SELECT public.link_sees_drafts()))
    -- Soft-deleted objects (is_active = false: orphans left behind when
    -- reconciliation regroups their targets) are an admin-only sight. The RPCs
    -- filter them too; this makes a direct read of the table correct as well
    -- (docs: Catalog Read Model, phase 0). Share links do not see them either.
    AND (is_active OR (SELECT public.is_admin()))
    -- Share links. Array-overlap form: an
    -- object is a cross-observation merge, so it is in scope when the shared
    -- observation is ANY of its members. The object's OTHER members stay hidden
    -- at the target/spectrum level, so a link sees the object as a stub carrying
    -- only its own observation's spectra -- which is the intended behaviour, not
    -- an accident: the colleague sees their reduction of a source, not everyone
    -- else's.
    AND ((SELECT NOT public.is_link_account())
         OR observations && ARRAY[(SELECT public.link_observation())]::text[])
  );

-- Admins can insert objects (deploy CLI: objects rebuild).
DROP POLICY IF EXISTS "admin_objects_insert" ON objects;
CREATE POLICY "admin_objects_insert"
  ON objects FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

-- Admins can update objects (deploy CLI: objects rebuild).
DROP POLICY IF EXISTS "admin_objects_update" ON objects;
CREATE POLICY "admin_objects_update"
  ON objects FOR UPDATE TO authenticated
  USING ((SELECT public.is_admin()))
  WITH CHECK ((SELECT public.is_admin()));

-- Phase A: users with can_inspect permission can update objects whose
-- programs[] overlaps their accessible programs. Mirrors the targets
-- update_targets_by_access policy. Field-level restriction (only allow
-- writing redshift_inspected, redshift_quality, last_inspected_*) is
-- enforced by the `enforce_object_user_update_scope` trigger in
-- triggers.sql — Postgres RLS does not support per-column UPDATE policies.
-- WITH CHECK mirrors USING so a row can't be moved out of the caller's
-- program access.
DROP POLICY IF EXISTS "update_objects_by_access" ON objects;
CREATE POLICY "update_objects_by_access"
  ON objects FOR UPDATE TO authenticated
  USING (
    programs && (SELECT public.accessible_program_slugs())
    AND (SELECT public.can_inspect())
    -- B1 (#217): non-admin inspectors cannot mutate an object with no published
    -- spectrum (defense-in-depth; not visible via select policy either).
    AND (has_published_spectrum OR (SELECT public.is_admin()))
  )
  WITH CHECK (
    programs && (SELECT public.accessible_program_slugs())
    AND (SELECT public.can_inspect())
    AND (has_published_spectrum OR (SELECT public.is_admin()))
  );

-- Admins can delete objects (deploy CLI: objects rebuild wipes before re-insert).
DROP POLICY IF EXISTS "admin_objects_delete" ON objects;
CREATE POLICY "admin_objects_delete"
  ON objects FOR DELETE TO authenticated
  USING ((SELECT public.is_admin()));


-- =============================================================================
-- object_program_aggregates / object_aggregate_mismatches (internal)
-- =============================================================================
-- No write policy: only the SECURITY DEFINER refresh functions write them.

ALTER TABLE object_program_aggregates ENABLE ROW LEVEL SECURITY;

-- A program's contribution is read like the program's targets: the program
-- must be accessible, a share link reads its one observation, and the
-- all-status rows (drafts and revoked spectra counted) are admin-only, as
-- the targets and spectra a non-admin cannot see. No is_public column: the
-- rule reads accessible_program_slugs(), so making a program public changes
-- no row.
DROP POLICY IF EXISTS "select_object_program_aggregates_by_access" ON object_program_aggregates;
CREATE POLICY "select_object_program_aggregates_by_access"
  ON object_program_aggregates FOR SELECT TO authenticated
  USING (
    -- containment, not = ANY: a program test the planner keeps out of the
    -- index condition, so a key lookup is one descent on (object_id, mode)
    -- rather than one per accessible program
    ARRAY[program_slug] <@ (SELECT public.accessible_program_slugs())::text[]
    AND (NOT include_unpublished OR (SELECT public.is_admin()))
    AND ((SELECT NOT public.is_link_account())
         OR observation = (SELECT public.link_observation()))
  );

ALTER TABLE object_aggregate_mismatches ENABLE ROW LEVEL SECURITY;

-- A row names an object id and a mode, nothing of its members; every read
-- joins it to the objects row under that table's policy. A per-row test here
-- (EXISTS on objects) was planned as a scan of the whole catalog per list call.
DROP POLICY IF EXISTS "select_object_aggregate_mismatches_by_access" ON object_aggregate_mismatches;
CREATE POLICY "select_object_aggregate_mismatches_by_access"
  ON object_aggregate_mismatches FOR SELECT TO authenticated
  USING (true);


-- =============================================================================
-- catalog_matches
-- =============================================================================

ALTER TABLE catalog_matches ENABLE ROW LEVEL SECURITY;

-- Photometry visible if the linked object is accessible.
-- The object subquery mirrors select_objects_by_access, including its share-link
-- conjuncts. Re-derived inline rather than
-- inherited, matching how this policy already re-derives the program check.
--
-- Perf T2-A (#504): correlated on the object PRIMARY KEY rather than
-- `object_id IN (SELECT o.object_id ...)`. Under PostgREST's generic plans the IN form
-- hashed every accessible object (~1 100 buffers, 21 ms) to answer a one-row
-- read; the PK probe costs ~4 buffers per photometry row. This is the shape
-- the audit's crossover analysis (~2 400 rows) endorses for a table that is
-- only ever read one object at a time -- it is not the blanket EXISTS rewrite
-- the audit warns against for spectra, which gets a denormalized column instead.
DROP POLICY IF EXISTS "select_catalog_matches_by_access" ON catalog_matches;
CREATE POLICY "select_catalog_matches_by_access"
  ON catalog_matches FOR SELECT TO authenticated
  USING (
    object_id IS NOT NULL AND EXISTS (
      SELECT 1 FROM objects o
      WHERE o.object_id = catalog_matches.object_id
        AND o.programs && (SELECT public.accessible_program_slugs())
        -- B1 (#217): no photometry for objects with no published spectrum.
        AND (o.has_published_spectrum OR (SELECT public.is_admin())
             OR (SELECT public.link_sees_drafts()))
        AND (o.is_active OR (SELECT public.is_admin()))
        AND ((SELECT NOT public.is_link_account())
             OR o.observations && ARRAY[(SELECT public.link_observation())]::text[])
    )
  );

-- Admins can insert photometry (deploy CLI).
DROP POLICY IF EXISTS "admin_catalog_matches_insert" ON catalog_matches;
CREATE POLICY "admin_catalog_matches_insert"
  ON catalog_matches FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

-- Admins can update photometry (deploy CLI).
DROP POLICY IF EXISTS "admin_catalog_matches_update" ON catalog_matches;
CREATE POLICY "admin_catalog_matches_update"
  ON catalog_matches FOR UPDATE TO authenticated
  USING ((SELECT public.is_admin()))
  WITH CHECK ((SELECT public.is_admin()));

-- Admins can delete photometry (deploy CLI).
DROP POLICY IF EXISTS "admin_catalog_matches_delete" ON catalog_matches;
CREATE POLICY "admin_catalog_matches_delete"
  ON catalog_matches FOR DELETE TO authenticated
  USING ((SELECT public.is_admin()));


-- =============================================================================
-- photometry (derived from catalog_matches.photometry; same visibility)
-- =============================================================================
-- Readable iff the parent cross-match row is (one hop, exactly the shape
-- lines uses over line_fits). Rows are written by the
-- sync_photometry trigger (SECURITY DEFINER, so an admin deploy
-- upsert on catalog_matches rebuilds them regardless of these policies);
-- the admin write policies exist only for manual repair.
--
-- The catalog RPCs do NOT read this table through these policies: the
-- two-hop correlated EXISTS chain (this row -> parent cross-match -> object)
-- re-ran for every row of a band's slice and timed the band filter out in
-- production, so object_band_values() (functions.sql) is SECURITY DEFINER
-- and scopes its rows itself: the caller's explicit program slugs plus, for
-- any caller with a user identity, a verbatim copy of the objects policy's
-- predicate inline with one join. This policy still governs direct
-- PostgREST reads of the table.

ALTER TABLE photometry ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "select_photometry_by_parent" ON photometry;
CREATE POLICY "select_photometry_by_parent"
  ON photometry FOR SELECT TO authenticated
  USING (
    EXISTS (
      SELECT 1 FROM public.catalog_matches p
      WHERE p.match_id = photometry.match_id
    )
  );

DROP POLICY IF EXISTS "admin_photometry_insert" ON photometry;
CREATE POLICY "admin_photometry_insert"
  ON photometry FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "admin_photometry_update" ON photometry;
CREATE POLICY "admin_photometry_update"
  ON photometry FOR UPDATE TO authenticated
  USING ((SELECT public.is_admin()))
  WITH CHECK ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "admin_photometry_delete" ON photometry;
CREATE POLICY "admin_photometry_delete"
  ON photometry FOR DELETE TO authenticated
  USING ((SELECT public.is_admin()));


-- =============================================================================
-- object_lists
-- =============================================================================

ALTER TABLE object_lists ENABLE ROW LEVEL SECURITY;

-- Users can see: their own lists + public lists + public_edit lists + lists
-- shared with them (issue #450). viewable_list_ids() (SECURITY DEFINER,
-- functions.sql) is the single authority for that predicate.
--
-- The direct created_by disjunct is NOT redundant with viewable_list_ids()
-- (issue #469): SELECT policies are also enforced on rows returned by
-- INSERT ... RETURNING, and viewable_list_ids() is STABLE, so it runs under
-- the statement's snapshot and cannot see the row being inserted. Without the
-- direct check, createList's insert().select() fails with an RLS violation
-- for every non-admin. Evaluated against the candidate row itself, the
-- disjunct passes for owned rows (and short-circuits the function call).
--
-- Link accounts see no lists at all. A list
-- is a curation artifact of the CAMPFIRE community, not part of a data scope --
-- its name and description would leak collaborators' working notes to an
-- outside viewer. Members are separately gated (select_list_members).
DROP POLICY IF EXISTS "select_lists" ON object_lists;
CREATE POLICY "select_lists"
  ON object_lists FOR SELECT TO authenticated
  USING (
    (SELECT NOT public.is_link_account())
    AND (
      created_by = (SELECT auth.uid())
      OR id IN (SELECT public.viewable_list_ids())
    )
  );

-- Users can create lists (owned by them, non-system, non-group-account).
DROP POLICY IF EXISTS "insert_lists" ON object_lists;
CREATE POLICY "insert_lists"
  ON object_lists FOR INSERT TO authenticated
  WITH CHECK (
    created_by = (SELECT auth.uid())
    AND is_system = false
    AND (SELECT public.can_comment())
    AND NOT (SELECT public.is_group_account())
  );

-- Owners can update their own lists (but not system lists).
DROP POLICY IF EXISTS "update_own_lists" ON object_lists;
CREATE POLICY "update_own_lists"
  ON object_lists FOR UPDATE TO authenticated
  USING (created_by = (SELECT auth.uid()) AND is_system = false)
  WITH CHECK (created_by = (SELECT auth.uid()) AND is_system = false);

-- Owners can delete their own lists (but not system lists).
DROP POLICY IF EXISTS "delete_own_lists" ON object_lists;
CREATE POLICY "delete_own_lists"
  ON object_lists FOR DELETE TO authenticated
  USING (created_by = (SELECT auth.uid()) AND is_system = false);

-- Admins can manage all lists including system lists.
DROP POLICY IF EXISTS "admin_manage_lists" ON object_lists;
CREATE POLICY "admin_manage_lists"
  ON object_lists TO authenticated
  USING ((SELECT public.is_admin()));


-- =============================================================================
-- object_list_members
-- =============================================================================

ALTER TABLE object_list_members ENABLE ROW LEVEL SECURITY;

-- Members visible if:
--   1. The list is visible to the user (owner / public / shared), AND
--   2. The matched object (if any) has at least one accessible program
-- Members with NULL object_id (orphaned) are visible to anyone who can edit
-- the list's members (owner, public_edit, editor-role share) — co-editors
-- need to see orphans; read-only viewers don't.
-- Link accounts see no list members: they
-- see no lists at all (select_lists), and membership would leak which sources
-- CAMPFIRE users have curated together.
DROP POLICY IF EXISTS "select_list_members" ON object_list_members;
CREATE POLICY "select_list_members"
  ON object_list_members FOR SELECT TO authenticated
  USING (
    (SELECT NOT public.is_link_account())
    AND list_id IN (SELECT public.viewable_list_ids())
    AND (
      (object_id IS NULL AND list_id IN (SELECT public.member_editable_list_ids()))
      OR object_id IN (
        SELECT o.object_id FROM objects o
        WHERE o.programs && (SELECT public.accessible_program_slugs())
          -- B1 (#217): list members matched to an unpublished-only object are
          -- hidden from non-admins (the object itself is invisible).
          AND (o.has_published_spectrum OR (SELECT public.is_admin()))
          AND (o.is_active OR (SELECT public.is_admin()))
      )
    )
  );

-- can_comment users can add members to own lists + public_edit lists +
-- editor-role shared lists.
DROP POLICY IF EXISTS "insert_list_members" ON object_list_members;
CREATE POLICY "insert_list_members"
  ON object_list_members FOR INSERT TO authenticated
  WITH CHECK (
    (SELECT public.can_comment())
    AND list_id IN (SELECT public.member_editable_list_ids())
  );

-- can_comment users can update members in member-editable lists: tagging an
-- object re-links the coordinate-only member at its position (audited by
-- track_list_member_relink).
DROP POLICY IF EXISTS "update_list_members" ON object_list_members;
CREATE POLICY "update_list_members"
  ON object_list_members FOR UPDATE TO authenticated
  USING (
    (SELECT public.can_comment())
    AND list_id IN (SELECT public.member_editable_list_ids())
  )
  WITH CHECK (
    (SELECT public.can_comment())
    AND list_id IN (SELECT public.member_editable_list_ids())
  );

-- can_comment users can remove members from member-editable lists.
DROP POLICY IF EXISTS "delete_list_members" ON object_list_members;
CREATE POLICY "delete_list_members"
  ON object_list_members FOR DELETE TO authenticated
  USING (
    (SELECT public.can_comment())
    AND list_id IN (SELECT public.member_editable_list_ids())
  );

-- Admins can manage all list members.
DROP POLICY IF EXISTS "admin_manage_list_members" ON object_list_members;
CREATE POLICY "admin_manage_list_members"
  ON object_list_members TO authenticated
  USING ((SELECT public.is_admin()));


-- =============================================================================
-- list_audit_log
-- =============================================================================

ALTER TABLE list_audit_log ENABLE ROW LEVEL SECURITY;

-- Audit log visible if the parent list is visible (owner / public / shared).
-- Link accounts see no lists (select_lists), so the same conjunct keeps their
-- edit history hidden too -- restated here rather than inherited, matching how
-- every other policy in this file re-derives its access check inline.
DROP POLICY IF EXISTS "select_list_audit" ON list_audit_log;
CREATE POLICY "select_list_audit"
  ON list_audit_log FOR SELECT TO authenticated
  USING (
    (SELECT NOT public.is_link_account())
    AND list_id IN (SELECT public.viewable_list_ids())
  );

-- Admins can see all list audit entries.
DROP POLICY IF EXISTS "admin_select_list_audit" ON list_audit_log;
CREATE POLICY "admin_select_list_audit"
  ON list_audit_log FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));


-- =============================================================================
-- object_list_shares  (tag sharing, issue #450)
-- =============================================================================
-- NOTE: policies here reference object_lists via plain subqueries; that is
-- safe from RLS recursion because the object_lists policies reach shares only
-- through the SECURITY DEFINER helpers (viewable_list_ids et al.), which do
-- not re-enter policy evaluation.

ALTER TABLE object_list_shares ENABLE ROW LEVEL SECURITY;

-- Grantees see their own share rows; list owners see all shares on their lists.
DROP POLICY IF EXISTS "select_list_shares" ON object_list_shares;
CREATE POLICY "select_list_shares"
  ON object_list_shares FOR SELECT TO authenticated
  USING (
    user_id = (SELECT auth.uid())
    OR list_id IN (
      SELECT id FROM object_lists WHERE created_by = (SELECT auth.uid())
    )
  );

-- Only the list owner grants shares, on their own non-system lists. granted_by
-- is stamped with the grantor; self-shares are pointless and disallowed.
DROP POLICY IF EXISTS "insert_list_shares" ON object_list_shares;
CREATE POLICY "insert_list_shares"
  ON object_list_shares FOR INSERT TO authenticated
  WITH CHECK (
    granted_by = (SELECT auth.uid())
    AND user_id <> (SELECT auth.uid())
    AND list_id IN (
      SELECT id FROM object_lists
      WHERE created_by = (SELECT auth.uid()) AND is_system = false
    )
  );

-- Only the list owner changes a share's role.
DROP POLICY IF EXISTS "update_list_shares" ON object_list_shares;
CREATE POLICY "update_list_shares"
  ON object_list_shares FOR UPDATE TO authenticated
  USING (
    list_id IN (
      SELECT id FROM object_lists WHERE created_by = (SELECT auth.uid())
    )
  )
  WITH CHECK (
    list_id IN (
      SELECT id FROM object_lists WHERE created_by = (SELECT auth.uid())
    )
  );

-- The list owner revokes shares; grantees can remove their own share (leave).
DROP POLICY IF EXISTS "delete_list_shares" ON object_list_shares;
CREATE POLICY "delete_list_shares"
  ON object_list_shares FOR DELETE TO authenticated
  USING (
    user_id = (SELECT auth.uid())
    OR list_id IN (
      SELECT id FROM object_lists WHERE created_by = (SELECT auth.uid())
    )
  );

-- Admins can manage all shares.
DROP POLICY IF EXISTS "admin_manage_list_shares" ON object_list_shares;
CREATE POLICY "admin_manage_list_shares"
  ON object_list_shares TO authenticated
  USING ((SELECT public.is_admin()));


-- =============================================================================
-- spectra
-- =============================================================================

ALTER TABLE spectra ENABLE ROW LEVEL SECURITY;

-- Spectra visible if their parent target is in an accessible program.
--
-- Perf T2-A (#504, decision D-A): row-local. program_slug and observation are
-- copies of the parent target's columns (trigger-owned, see triggers.sql §5d),
-- so the program gate is the same `= ANY((SELECT ...))` shape targets and
-- objects use (2-5 buffers) instead of `target_name IN (SELECT ... FROM targets)`,
-- which under PostgREST's generic plans hashed every accessible target
-- (~35 k rows, ~9.7 k buffers on prod) before looking at the row.
-- storage_objects inherits the win: its spectrum branch probes this table.
DROP POLICY IF EXISTS "select_spectra_by_access" ON spectra;
CREATE POLICY "select_spectra_by_access"
  ON spectra FOR SELECT TO authenticated
  USING (
    -- Program scope; is_public first as a planner aid (see select_objects_by_access).
    (((SELECT NOT public.is_link_account()) AND is_public)
     OR program_slug = ANY((SELECT public.accessible_program_slugs())::text[]))
    -- Share links: narrow from the whole
    -- program to the one shared observation. The old targets subquery got this
    -- for free from select_targets_by_access; row-local means restating it.
    AND ((SELECT NOT public.is_link_account())
         OR observation = (SELECT public.link_observation()))
    -- B1 (#217): PRIMARY per-row gate. Only 'published' spectra reach non-admins;
    -- 'draft' and 'revoked' are hidden. This is the sole gate for the user-client
    -- web routes that read spectra directly and never call an RPC (/api/spectrum,
    -- /api/download, /api/redshift-fit, /api/spectrum-thumbnail). Admins see all.
    --
    -- ...and, since share links, an
    -- include_drafts link account -- but only for rows already inside its scope,
    -- which the program + observation conjuncts above enforce. 'revoked' stays
    -- hidden from links too: link_sees_drafts() relaxes the gate to draft,
    -- never past it.
    AND (deploy_status = 'published' OR (SELECT public.is_admin())
         OR (deploy_status = 'draft' AND (SELECT public.link_sees_drafts())))
  );

-- Admins can insert spectra (deploy CLI).
DROP POLICY IF EXISTS "admin_spectra_insert" ON spectra;
CREATE POLICY "admin_spectra_insert"
  ON spectra FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

-- Admins can update spectra (deploy CLI: thumbnails, provenance).
DROP POLICY IF EXISTS "admin_spectra_update" ON spectra;
CREATE POLICY "admin_spectra_update"
  ON spectra FOR UPDATE TO authenticated
  USING ((SELECT public.is_admin()))
  WITH CHECK ((SELECT public.is_admin()));

-- Admins can delete spectra (deploy CLI: remove/un-deploy observation).
DROP POLICY IF EXISTS "admin_spectra_delete" ON spectra;
CREATE POLICY "admin_spectra_delete"
  ON spectra FOR DELETE TO authenticated
  USING ((SELECT public.is_admin()));

-- Users with can_inspect may update spectra whose parent target is in an
-- accessible program. Column scope is restricted to the do-not-use mark (and
-- the trigger-maintained updated_at) by enforce_spectra_user_update_scope
-- in triggers.sql — Postgres RLS does not support per-column UPDATE
-- policies. Mirrors update_objects_by_access.
DROP POLICY IF EXISTS "update_spectra_mark_by_access" ON spectra;
CREATE POLICY "update_spectra_mark_by_access"
  ON spectra FOR UPDATE TO authenticated
  USING (
    (SELECT public.can_inspect())
    -- Perf T2-A (#504): row-local, same as select_spectra_by_access.
    AND program_slug = ANY((SELECT public.accessible_program_slugs())::text[])
    -- B1 (#217): a non-admin inspector cannot mark an unpublished
    -- spectrum (can't see it via the select policy either).
    AND (deploy_status = 'published' OR (SELECT public.is_admin()))
  )
  WITH CHECK (
    (SELECT public.can_inspect())
    AND program_slug = ANY((SELECT public.accessible_program_slugs())::text[])
    AND (deploy_status = 'published' OR (SELECT public.is_admin()))
  );


-- =============================================================================
-- comments
-- =============================================================================

ALTER TABLE comments ENABLE ROW LEVEL SECURITY;

-- Comments visible if their parent target or object is in an accessible program.
-- Link accounts see no comments at all.
-- Unlike photometry, a comment is not part of the data -- it is CAMPFIRE users
-- talking to each other about a source, often candidly and often about sources
-- the link holder can legitimately see. Scoping it to the shared observation
-- would still expose that discussion, so deny outright rather than narrow.
--
-- Perf T2-A (#504): both branches are correlated on the parent PRIMARY KEY
-- (targets.target_id / objects.object_id) instead of `IN (SELECT ... FROM targets/objects)`.
-- The IN form was prod's single most expensive statement: under PostgREST's
-- generic plans it hashed every accessible target (~35 k rows, ~9.7 k buffers,
-- 230 ms mean over 166 k calls = 37 % of all DB time) to answer a read that
-- returns a handful of rows. The PK probe is ~4 buffers per comment. comments
-- is a few hundred rows and is only ever read per target / object / author,
-- so it sits far below the audit's ~2 400-row crossover where a correlated
-- probe stops paying; a denormalized column here would add a sync surface
-- (objects.programs changes at every reconcile, comments are re-pointed by
-- rebuilds) for no measurable gain.
DROP POLICY IF EXISTS "select_comments_by_access" ON comments;
CREATE POLICY "select_comments_by_access"
  ON comments FOR SELECT TO authenticated
  USING (
    (SELECT NOT public.is_link_account())
    AND (is_deleted IS NOT TRUE OR (SELECT public.is_admin()))
    AND (
      -- Target-level comments
      (target_id IS NOT NULL AND EXISTS (
        SELECT 1 FROM targets t
        WHERE t.target_id = comments.target_id
          AND t.program_slug = ANY((SELECT public.accessible_program_slugs())::text[])
          AND (t.has_published_spectrum OR (SELECT public.is_admin()))  -- B1 (#217)
      ))
      OR
      -- Object-level comments
      (target_id IS NULL AND object_id IS NOT NULL AND EXISTS (
        SELECT 1 FROM objects o
        WHERE o.object_id = comments.object_id
          AND o.programs && (SELECT public.accessible_program_slugs())
          AND (o.has_published_spectrum OR (SELECT public.is_admin()))  -- B1 (#217)
          AND (o.is_active OR (SELECT public.is_admin()))
      ))
    )
  );

-- Users with can_comment permission can insert comments on accessible targets or
-- objects, in their own name only: the author is who may delete a comment
-- (set_comment_deleted).
DROP POLICY IF EXISTS "insert_comments_by_access" ON comments;
CREATE POLICY "insert_comments_by_access"
  ON comments FOR INSERT TO authenticated
  WITH CHECK (
    (
      -- Target-level comments
      (target_id IS NOT NULL AND EXISTS (
        SELECT 1 FROM targets t
        WHERE t.target_id = comments.target_id
          AND t.program_slug = ANY((SELECT public.accessible_program_slugs())::text[])
      ))
      OR
      -- Object-level comments
      (target_id IS NULL AND object_id IS NOT NULL AND EXISTS (
        SELECT 1 FROM objects o
        WHERE o.object_id = comments.object_id
          AND o.programs && (SELECT public.accessible_program_slugs())
      ))
    )
    AND (SELECT public.can_comment())
    AND user_id = (SELECT auth.uid())
    AND is_deleted IS NOT TRUE
  );


-- =============================================================================
-- flag_audit_log
-- =============================================================================

ALTER TABLE flag_audit_log ENABLE ROW LEVEL SECURITY;

-- Audit log visible if the parent target/object/spectrum is in an accessible
-- program. Rows now point at exactly one of the three subject columns
-- (enforced by the table check constraint), so we OR across them.
-- Link accounts see no audit history, for
-- the same reason they see no comments: it is a record of CAMPFIRE users'
-- inspection decisions (who changed what quality flag, when), not data about
-- the scope.
DROP POLICY IF EXISTS "select_audit_by_access" ON flag_audit_log;
CREATE POLICY "select_audit_by_access"
  ON flag_audit_log FOR SELECT TO authenticated
  USING (
    (SELECT NOT public.is_link_account())
    AND (
      (target_id IS NOT NULL AND target_id IN (
        SELECT t.target_id FROM targets t
        WHERE t.program_slug = ANY((SELECT public.accessible_program_slugs())::text[])
          AND (t.has_published_spectrum OR (SELECT public.is_admin()))  -- B1 (#217)
      ))
      OR (object_id IS NOT NULL AND object_id IN (
        SELECT o.object_id FROM objects o
        WHERE o.programs && (SELECT public.accessible_program_slugs())
          AND (o.has_published_spectrum OR (SELECT public.is_admin()))  -- B1 (#217)
          AND (o.is_active OR (SELECT public.is_admin()))
      ))
      OR (spectrum_id IS NOT NULL AND spectrum_id IN (
        SELECT s.spectrum_id FROM spectra s
        JOIN targets t ON t.target_name = s.target_name
        WHERE t.program_slug = ANY((SELECT public.accessible_program_slugs())::text[])
          AND (s.deploy_status = 'published' OR (SELECT public.is_admin()))  -- B1 (#217)
      ))
    )
  );

-- Authenticated users can insert audit entries when they have access to the
-- subject. New writes set object_id (object inspection) or spectrum_id
-- (per-spectrum DQ); legacy writes targeting target_id are still permitted
-- so the audit history table can hold pre-Phase-D rows.
DROP POLICY IF EXISTS "insert_audit_by_access" ON flag_audit_log;
CREATE POLICY "insert_audit_by_access"
  ON flag_audit_log FOR INSERT TO authenticated
  WITH CHECK (
    (target_id IS NOT NULL AND target_id IN (
      SELECT t.target_id FROM targets t
      WHERE t.program_slug = ANY((SELECT public.accessible_program_slugs())::text[])
        AND (t.has_published_spectrum OR (SELECT public.is_admin()))  -- B1 (#217)
    ))
    OR (object_id IS NOT NULL AND object_id IN (
      SELECT o.object_id FROM objects o
      WHERE o.programs && (SELECT public.accessible_program_slugs())
        AND (o.has_published_spectrum OR (SELECT public.is_admin()))  -- B1 (#217)
        AND (o.is_active OR (SELECT public.is_admin()))
    ))
    OR (spectrum_id IS NOT NULL AND spectrum_id IN (
      SELECT s.spectrum_id FROM spectra s
      JOIN targets t ON t.target_name = s.target_name
      WHERE t.program_slug = ANY((SELECT public.accessible_program_slugs())::text[])
        AND (s.deploy_status = 'published' OR (SELECT public.is_admin()))  -- B1 (#217)
    ))
  );


-- =============================================================================
-- mosaics
-- =============================================================================

ALTER TABLE mosaics ENABLE ROW LEVEL SECURITY;

-- Published mosaics are public science (a field spans multiple programs, so there
-- is no per-program scope — published => visible to everyone); draft/revoked are
-- admin-only (epic #261, N2). Mirrors the spectra deploy_status gate.
-- Link accounts see only their own field's
-- mosaics, plus that field's drafts when the link opted in. NIRCam carries no
-- program gating at all -- a field spans programs, so accessible_program_slugs()
-- has nothing to say here -- which makes the field name the ONLY thing standing
-- between a link and every published mosaic in the archive.
DROP POLICY IF EXISTS "authenticated_select_mosaics" ON mosaics;
CREATE POLICY "authenticated_select_mosaics"
  ON mosaics FOR SELECT TO authenticated
  USING (
    CASE WHEN (SELECT public.is_link_account()) THEN
      field = (SELECT public.link_field())
      AND (deploy_status = 'published'
           OR (deploy_status = 'draft' AND (SELECT public.link_sees_drafts())))
    ELSE
      deploy_status = 'published' OR (SELECT public.is_admin())
    END
  );

-- Admins write the mosaic index. The NIRCam mosaic deploy (`campfire deploy
-- --field`) runs in login mode through RLS and upserts these rows
-- (_upsert_mosaics = INSERT ... ON CONFLICT DO UPDATE), so BOTH an INSERT
-- and an UPDATE policy are required. Mirrors exposures / fields. Publish
-- and revoke flip deploy_status via the SECURITY DEFINER set_deployment_status
-- RPC, which bypasses RLS and so is unaffected.
DROP POLICY IF EXISTS "admin_insert_mosaics" ON mosaics;
CREATE POLICY "admin_insert_mosaics"
  ON mosaics FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "admin_update_mosaics" ON mosaics;
CREATE POLICY "admin_update_mosaics"
  ON mosaics FOR UPDATE TO authenticated
  USING ((SELECT public.is_admin()))
  WITH CHECK ((SELECT public.is_admin()));


-- =============================================================================
-- exposures (admin-only)
-- =============================================================================

ALTER TABLE exposures ENABLE ROW LEVEL SECURITY;

-- Admins can read all exposures.
DROP POLICY IF EXISTS "admin_select_exposures" ON exposures;
CREATE POLICY "admin_select_exposures"
  ON exposures FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

-- Admins can insert exposures.
DROP POLICY IF EXISTS "admin_insert_exposures" ON exposures;
CREATE POLICY "admin_insert_exposures"
  ON exposures FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

-- Admins can update exposures.
DROP POLICY IF EXISTS "admin_update_exposures" ON exposures;
CREATE POLICY "admin_update_exposures"
  ON exposures FOR UPDATE TO authenticated
  USING ((SELECT public.is_admin()))
  WITH CHECK ((SELECT public.is_admin()));


-- =============================================================================
-- exposure_wcs, wcs_lookup_tables, mosaic_manifests, mosaic_inputs (admin-only; readers use the catalog views).
-- Rows are written once: no update or delete policy.
-- =============================================================================

ALTER TABLE exposure_wcs ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "admin_select_exposure_wcs" ON exposure_wcs;
CREATE POLICY "admin_select_exposure_wcs"
  ON exposure_wcs FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "admin_insert_exposure_wcs" ON exposure_wcs;
CREATE POLICY "admin_insert_exposure_wcs"
  ON exposure_wcs FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

ALTER TABLE wcs_lookup_tables ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "admin_select_wcs_lookup_tables" ON wcs_lookup_tables;
CREATE POLICY "admin_select_wcs_lookup_tables"
  ON wcs_lookup_tables FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "admin_insert_wcs_lookup_tables" ON wcs_lookup_tables;
CREATE POLICY "admin_insert_wcs_lookup_tables"
  ON wcs_lookup_tables FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

ALTER TABLE mosaic_manifests ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "admin_select_mosaic_manifests" ON mosaic_manifests;
CREATE POLICY "admin_select_mosaic_manifests"
  ON mosaic_manifests FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "admin_insert_mosaic_manifests" ON mosaic_manifests;
CREATE POLICY "admin_insert_mosaic_manifests"
  ON mosaic_manifests FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

ALTER TABLE mosaic_inputs ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "admin_select_mosaic_inputs" ON mosaic_inputs;
CREATE POLICY "admin_select_mosaic_inputs"
  ON mosaic_inputs FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "admin_insert_mosaic_inputs" ON mosaic_inputs;
CREATE POLICY "admin_insert_mosaic_inputs"
  ON mosaic_inputs FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));


-- =============================================================================
-- nirspec_rate_exposures (admin-only — NIRSpec rate-mask triage, design §3.2)
-- =============================================================================

ALTER TABLE nirspec_rate_exposures ENABLE ROW LEVEL SECURITY;

-- Admins can read all rate exposures.
DROP POLICY IF EXISTS "admin_select_nirspec_rate_exposures" ON nirspec_rate_exposures;
CREATE POLICY "admin_select_nirspec_rate_exposures"
  ON nirspec_rate_exposures FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

-- Admins can insert rate exposures.
DROP POLICY IF EXISTS "admin_insert_nirspec_rate_exposures" ON nirspec_rate_exposures;
CREATE POLICY "admin_insert_nirspec_rate_exposures"
  ON nirspec_rate_exposures FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

-- Admins can update rate exposures.
DROP POLICY IF EXISTS "admin_update_nirspec_rate_exposures" ON nirspec_rate_exposures;
CREATE POLICY "admin_update_nirspec_rate_exposures"
  ON nirspec_rate_exposures FOR UPDATE TO authenticated
  USING ((SELECT public.is_admin()))
  WITH CHECK ((SELECT public.is_admin()));


-- =============================================================================
-- line_fits (emission-line fluxes; visibility follows the spectrum)
-- =============================================================================
-- A fit is readable iff its parent spectrum is: the EXISTS subquery runs under
-- the caller's own spectra RLS (program access, publish gate, share-link scope),
-- so there is exactly one place those rules live. Writes are the deploy CLI
-- (admins) only.

ALTER TABLE line_fits ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "select_line_fits_by_spectrum" ON line_fits;
CREATE POLICY "select_line_fits_by_spectrum"
  ON line_fits FOR SELECT TO authenticated
  USING (
    EXISTS (
      SELECT 1 FROM public.spectra s
      WHERE s.spectrum_id = line_fits.spectrum_id
    )
  );

DROP POLICY IF EXISTS "admin_insert_line_fits" ON line_fits;
CREATE POLICY "admin_insert_line_fits"
  ON line_fits FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "admin_update_line_fits" ON line_fits;
CREATE POLICY "admin_update_line_fits"
  ON line_fits FOR UPDATE TO authenticated
  USING ((SELECT public.is_admin()))
  WITH CHECK ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "admin_delete_line_fits" ON line_fits;
CREATE POLICY "admin_delete_line_fits"
  ON line_fits FOR DELETE TO authenticated
  USING ((SELECT public.is_admin()));


-- =============================================================================
-- lines (derived from line_fits.lines; same visibility)
-- =============================================================================
-- Readable iff the parent spectrum is (one hop, same rule as the fit row).
-- Rows are written by the sync_lines trigger (SECURITY DEFINER, so an
-- admin deploy upsert on line_fits rebuilds them regardless of these
-- policies); the admin write policies only exist for manual repair.

ALTER TABLE lines ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "select_lines_by_spectrum" ON lines;
CREATE POLICY "select_lines_by_spectrum"
  ON lines FOR SELECT TO authenticated
  USING (
    EXISTS (
      SELECT 1 FROM public.spectra s
      WHERE s.spectrum_id = lines.spectrum_id
    )
  );

DROP POLICY IF EXISTS "admin_insert_lines" ON lines;
CREATE POLICY "admin_insert_lines"
  ON lines FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "admin_update_lines" ON lines;
CREATE POLICY "admin_update_lines"
  ON lines FOR UPDATE TO authenticated
  USING ((SELECT public.is_admin()))
  WITH CHECK ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "admin_delete_lines" ON lines;
CREATE POLICY "admin_delete_lines"
  ON lines FOR DELETE TO authenticated
  USING ((SELECT public.is_admin()));


-- =============================================================================
-- spectrum_exposures (admin-only — NIRSpec intermediates, epic #210 B2)
-- =============================================================================
-- Reduction intermediates, never user-facing science. Admin-only, mirroring
-- exposures. Deploy writes them under service_role (RLS bypassed).

ALTER TABLE spectrum_exposures ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "admin_select_spectrum_exposures" ON spectrum_exposures;
CREATE POLICY "admin_select_spectrum_exposures"
  ON spectrum_exposures FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "admin_insert_spectrum_exposures" ON spectrum_exposures;
CREATE POLICY "admin_insert_spectrum_exposures"
  ON spectrum_exposures FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "admin_update_spectrum_exposures" ON spectrum_exposures;
CREATE POLICY "admin_update_spectrum_exposures"
  ON spectrum_exposures FOR UPDATE TO authenticated
  USING ((SELECT public.is_admin()))
  WITH CHECK ((SELECT public.is_admin()));


-- =============================================================================
-- nirspec_source_review (admin-only — NIRSpec editable flag channel, P6)
-- =============================================================================
-- Reviewer-editable stuck-shutter / bkg-override flags. Admin-only, web-editable
-- (unlike the deploy-only intermediate tables, admins INSERT/UPDATE directly here).

ALTER TABLE nirspec_source_review ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "admin_select_nirspec_source_review" ON nirspec_source_review;
CREATE POLICY "admin_select_nirspec_source_review"
  ON nirspec_source_review FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "admin_insert_nirspec_source_review" ON nirspec_source_review;
CREATE POLICY "admin_insert_nirspec_source_review"
  ON nirspec_source_review FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "admin_update_nirspec_source_review" ON nirspec_source_review;
CREATE POLICY "admin_update_nirspec_source_review"
  ON nirspec_source_review FOR UPDATE TO authenticated
  USING ((SELECT public.is_admin()))
  WITH CHECK ((SELECT public.is_admin()));


-- =============================================================================
-- deploy_events (admin-only — lifecycle audit log, epic #210 B2/B3)
-- =============================================================================
-- Append-only audit log, written only by the lifecycle RPCs (SECURITY DEFINER,
-- service_role) — never a direct client INSERT. Admins read it; no INSERT/UPDATE
-- policy for authenticated, so a non-RPC write attempt is denied (RLS fail-closed).

ALTER TABLE deploy_events ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "admin_select_deploy_events" ON deploy_events;
CREATE POLICY "admin_select_deploy_events"
  ON deploy_events FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));


-- =============================================================================
-- sync_snapshots (service-role only — nightly sync catalog snapshots)
-- =============================================================================
-- Written by the /api/cron/sync-snapshot route and read by /api/v1/sync/snapshot,
-- both under the service role. No policies: RLS on means no row is visible to
-- anon/authenticated even if a grant reappears.

ALTER TABLE sync_snapshots ENABLE ROW LEVEL SECURITY;

-- sync_deletions: same (journal_sync_deletions writes as SECURITY DEFINER,
-- get_sync_deletions reads under the service role).
ALTER TABLE sync_deletions ENABLE ROW LEVEL SECURITY;

-- archive_collections (P4e): written by dr_archive_collect_finish and read by
-- dr_bytes_pending / dr_bytes_mark, all SECURITY DEFINER. No policies.
ALTER TABLE archive_collections ENABLE ROW LEVEL SECURITY;


-- =============================================================================
-- deploy_scope_state (admin-only — multi-reducer concurrency, epic #210 B4)
-- =============================================================================
-- Mutated only by the deploy-scope RPCs (claim / begin / heartbeat /
-- release_deploy_scope — SECURITY DEFINER, service_role/admin). Admin-readable
-- for inspection (the lease columns show in dr_readiness); defense-in-depth RLS.

ALTER TABLE deploy_scope_state ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "admin_select_deploy_scope_state" ON deploy_scope_state;
CREATE POLICY "admin_select_deploy_scope_state"
  ON deploy_scope_state FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));


-- =============================================================================
-- storage_objects (program-scoped reads, epic #210 — the client download layer)
-- =============================================================================
-- The registry is the single file-availability authority. Reads are program-
-- scoped (like targets/observations) so the Python client can mirror it as its
-- one download/availability layer. Writes stay admin-only; deploy backfill/
-- reconcile run under the service role (RLS bypassed). RLS is also the
-- belt-and-suspenders companion to get_storage_objects_for_sync /
-- filter_accessible_storage_keys, which restate this scope for the API path.

ALTER TABLE storage_objects ENABLE ROW LEVEL SECURITY;

-- Perf T2-A (#504, audit DB-17): the former admin_select_storage_objects policy
-- is folded into select_storage_objects_by_access below as its first
-- disjunct. Two permissive SELECT policies on one table are OR-ed by the
-- planner anyway, but each is a separate qual and the admin one forced the
-- program-member branch to be evaluated alongside it on every admin read.
DROP POLICY IF EXISTS "admin_select_storage_objects" ON storage_objects;

-- Admins read everything. Program members can read PUBLISHED, active storage
-- objects in programs they can access. Mirrors the spectra/targets B1 (#217)
-- publish gate without depending on the (often-NULL) observation column:
-- spectrum-family rows simply inherit their parent spectrum's visibility
-- (program access + published); exposure/object-level rows are gated by their
-- deployment (program via its observation + published status). Drafts/revoked
-- and out-of-program rows stay hidden from non-admins. Rows with neither a
-- spectrum_name nor a deployment_id (e.g. backfilled NIRCam) are admin-only until
-- those land.
--
-- Perf T2-A (#504): the spectrum branch reads spectra.program_slug /
-- spectra.observation (trigger-owned copies of the target's columns) instead of
-- joining targets, so the probe is one index lookup on spectra(spectrum_name) and
-- the spectra RLS it runs under is itself row-local now. Before, the nested
-- select_spectra_by_access hashed every accessible target per row (~900
-- buffers for a one-row read on the download / manifest path).
--
-- Share links enter here in two ways.
-- allow_download gates the whole policy: a link minted with downloads off sees
-- catalog rows and plots but cannot presign a single byte, because every
-- download path in the portal and the API runs through storage_objects. Then
-- each branch is narrowed to the link's own scope -- spectrum-family rows by
-- their target's observation, deployment-level rows by the deployment's scope.
--
-- The `d.field IS NOT NULL` shortcut below is load-bearing for the opposite
-- reason it usually is: a published field deployment is public to every
-- CAMPFIRE user precisely because it has no program scope, which means the link
-- narrowing here is the ONLY thing keeping a field link off every other field's
-- FITS.
--
-- Archive rows (data releases P2, root = 'archive'): a retained copy of a
-- NIRSpec final or sidecar is readable by exactly the people who may read
-- the live spectrum it came from -- the row's own program_slug (row-local, set
-- by the retain step from the live row) must be accessible AND that spectrum
-- must currently be published (draft for a link that sees drafts). Link
-- accounts are narrowed on the row's own observation. Only status 'archived'
-- qualifies: a 'collected' row has no bytes behind it. Mosaic freeze copies
-- (no spectrum_name; P4) stay admin-only until the freeze lands its own branch.
-- filter_accessible_storage_keys / filter_link_storage_keys restate this for
-- the API path; supabase/tests/check_archive_authz.sql pins all three.
DROP POLICY IF EXISTS "select_storage_objects_by_access" ON storage_objects;
CREATE POLICY "select_storage_objects_by_access"
  ON storage_objects FOR SELECT TO authenticated
  USING (
    (SELECT public.is_admin())
    OR (
    ((SELECT NOT public.is_link_account())
     OR (SELECT public.link_allows_download()))
    AND (
    (status = 'active'
    AND (
      (storage_objects.spectrum_name IS NOT NULL AND EXISTS (
         SELECT 1 FROM spectra s
         WHERE s.spectrum_name = storage_objects.spectrum_name
           AND (s.deploy_status = 'published'
                OR (s.deploy_status = 'draft' AND (SELECT public.link_sees_drafts())))
           AND s.program_slug = ANY((SELECT public.accessible_program_slugs())::text[])
           AND ((SELECT NOT public.is_link_account())
                OR s.observation = (SELECT public.link_observation()))))
      OR
      (storage_objects.spectrum_name IS NULL AND storage_objects.deployment_id IS NOT NULL AND EXISTS (
         SELECT 1 FROM deployments d
         LEFT JOIN observations o ON o.observation = d.observation
         WHERE d.id = storage_objects.deployment_id
           AND (d.status = 'published'
                OR (d.status = 'draft' AND (SELECT public.link_sees_drafts())))
           AND (
             -- NIRCam field-scoped deploy (epic #261, N1): a field spans multiple
             -- programs, so there is no per-program scope — a published field
             -- deployment is public to everyone. Draft/revoked stay admin-only.
             d.field IS NOT NULL
             OR o.program_slug = ANY((SELECT public.accessible_program_slugs())::text[]))
           AND ((SELECT NOT public.is_link_account())
                OR d.observation = (SELECT public.link_observation())
                OR d.field = (SELECT public.link_field()))))
    ))
    OR
    (storage_objects.root = 'archive' AND status = 'archived'
     AND storage_objects.spectrum_name IS NOT NULL
     AND storage_objects.program_slug = ANY((SELECT public.accessible_program_slugs())::text[])
     AND ((SELECT NOT public.is_link_account())
          OR storage_objects.observation = (SELECT public.link_observation()))
     AND EXISTS (
       SELECT 1 FROM spectra s
       WHERE s.spectrum_name = storage_objects.spectrum_name
         AND (s.deploy_status = 'published'
              OR (s.deploy_status = 'draft' AND (SELECT public.link_sees_drafts())))))
    )
    )
  );

-- Admins can insert storage objects.
DROP POLICY IF EXISTS "admin_insert_storage_objects" ON storage_objects;
CREATE POLICY "admin_insert_storage_objects"
  ON storage_objects FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

-- Admins can update storage objects.
DROP POLICY IF EXISTS "admin_update_storage_objects" ON storage_objects;
CREATE POLICY "admin_update_storage_objects"
  ON storage_objects FOR UPDATE TO authenticated
  USING ((SELECT public.is_admin()))
  WITH CHECK ((SELECT public.is_admin()));


-- =============================================================================
-- flag_definitions
-- =============================================================================

ALTER TABLE flag_definitions ENABLE ROW LEVEL SECURITY;

-- All authenticated users can read (reference data for flag display).
DROP POLICY IF EXISTS "authenticated_select_flags" ON flag_definitions;
CREATE POLICY "authenticated_select_flags"
  ON flag_definitions FOR SELECT TO authenticated
  USING (true);


-- =============================================================================
-- map_layers
-- =============================================================================

ALTER TABLE map_layers ENABLE ROW LEVEL SECURITY;

-- All authenticated users can read map layers.
--
-- A link account sees only its own field's
-- layers. The tiles themselves are served from a public CDN base URL with no
-- auth, so this controls which layers are DISCOVERABLE -- exactly the same
-- protection every other user has, no more and no less. An observation-scoped
-- link gets nothing here: link_field() is NULL for it, and NULL = field is
-- never true.
DROP POLICY IF EXISTS "Authenticated users can read map layers" ON map_layers;
CREATE POLICY "Authenticated users can read map layers"
  ON map_layers FOR SELECT TO authenticated
  USING (
    (SELECT NOT public.is_link_account())
    OR field = (SELECT public.link_field())
  );

-- Admins have full access to map layers (deploy CLI: tile registration).
DROP POLICY IF EXISTS "admin_map_layers_all" ON map_layers;
CREATE POLICY "admin_map_layers_all"
  ON map_layers FOR ALL TO authenticated
  USING ((SELECT public.is_admin()))
  WITH CHECK ((SELECT public.is_admin()));

-- Service role has full access to map layers (backward compat).
DROP POLICY IF EXISTS "Service role has full access to map layers" ON map_layers;
CREATE POLICY "Service role has full access to map layers"
  ON map_layers FOR ALL TO service_role
  USING (true)
  WITH CHECK (true);


-- =============================================================================
-- fitsgl_datasets (epic #337, Phase 3)
-- =============================================================================

ALTER TABLE fitsgl_datasets ENABLE ROW LEVEL SECURITY;

-- Visibility DERIVES from the backing mosaics — the table carries no
-- deploy_status of its own. A dataset is public iff EVERY mosaic (a mosaics row) it
-- was built from (same field, one of its `tiles`, one of its `bands`, at the
-- band's pixel scale, full-field epoch) is published — the pyramid in the public tiles
-- bucket is built from all of them, so a composite mixing published + draft mosaics
-- must stay hidden until they all publish. The all-published check lives in the
-- SECURITY DEFINER fitsgl_dataset_is_public() so it can see the draft rows a
-- non-admin's own RLS would hide (mirrors how the PNG map only shows deliberately-
-- published tiles). Admins see every dataset.
-- Everyone else reads the same rows, signed out and share links included.
-- Deliberately NOT relaxed for
-- include_drafts links -- fitsgl_dataset_is_public() guards a pyramid built from
-- ALL the dataset's backing mosaics, and there is no per-link way to serve a
-- partially-draft pyramid without leaking the draft imagery wholesale.
DROP POLICY IF EXISTS "authenticated_select_fitsgl_datasets" ON fitsgl_datasets;
CREATE POLICY "authenticated_select_fitsgl_datasets"
  ON fitsgl_datasets FOR SELECT TO authenticated
  USING (
    (SELECT public.is_admin())
    OR public.fitsgl_dataset_is_public(field, tiles, bands, pixel_scale, band_scales)
  );

-- Signed out: the published datasets, for the map. The tiles they point to are public.
DROP POLICY IF EXISTS "anon_select_fitsgl_datasets" ON fitsgl_datasets;
CREATE POLICY "anon_select_fitsgl_datasets"
  ON fitsgl_datasets FOR SELECT TO anon
  USING (public.fitsgl_dataset_is_public(field, tiles, bands, pixel_scale, band_scales));

-- Admins have full access (login-mode deploy CLI upserts through RLS).
DROP POLICY IF EXISTS "admin_fitsgl_datasets_all" ON fitsgl_datasets;
CREATE POLICY "admin_fitsgl_datasets_all"
  ON fitsgl_datasets FOR ALL TO authenticated
  USING ((SELECT public.is_admin()))
  WITH CHECK ((SELECT public.is_admin()));

-- Service role has full access (service-role / local deploy mode).
DROP POLICY IF EXISTS "service_role_fitsgl_datasets_all" ON fitsgl_datasets;
CREATE POLICY "service_role_fitsgl_datasets_all"
  ON fitsgl_datasets FOR ALL TO service_role
  USING (true)
  WITH CHECK (true);


-- =============================================================================
-- shutters
-- =============================================================================

ALTER TABLE shutters ENABLE ROW LEVEL SECURITY;

-- All authenticated users can read shutters, EXCEPT those belonging to a target
-- with no published spectrum (B1 #217).
--
-- Perf T2-A (#504, audit DB-V1): row-local. has_published_spectrum is a
-- trigger-owned copy of the shutter's target's flag (triggers.sql §5d), so the
-- gate is a column test instead of the old per-row NOT EXISTS probe into
-- objects, which cost a 5 000-row map page ~30 k buffers for non-admins (8× an
-- admin's). Semantics are the target's, not the object's: shutters.target_name
-- is the target's name, and the old objects join only ever matched the
-- object's namesake target, so a draft re-observation of a published object
-- used to expose its MSA geometry. A shutter with no targets row keeps the
-- default (true) and stays visible, as orphans did before. NOTE: the
-- get_*_shutters RPCs are SECURITY INVOKER, so this policy is their gate;
-- /api/v1/shutters runs under the service role and gates separately.
-- Program-scoping of this table is tracked in #229.
-- No program gate of its own, so the share
-- link scope conjunct is what keeps a NIRSpec link off every other
-- observation's shutter layout.
DROP POLICY IF EXISTS "Authenticated users can view shutters" ON shutters;
CREATE POLICY "Authenticated users can view shutters"
  ON shutters FOR SELECT TO authenticated
  USING (
    (
      (SELECT NOT public.is_link_account())
      OR observation = (SELECT public.link_observation())
    )
    AND (
      has_published_spectrum
      OR (SELECT public.is_admin())
      OR (SELECT public.link_sees_drafts())
    )
  );

-- Admins can insert shutters (deploy CLI).
DROP POLICY IF EXISTS "admin_shutters_insert" ON shutters;
CREATE POLICY "admin_shutters_insert"
  ON shutters FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

-- Admins can delete shutters (deploy CLI: delete-then-insert pattern).
DROP POLICY IF EXISTS "admin_shutters_delete" ON shutters;
CREATE POLICY "admin_shutters_delete"
  ON shutters FOR DELETE TO authenticated
  USING ((SELECT public.is_admin()));


-- =============================================================================
-- deployments
-- =============================================================================

ALTER TABLE deployments ENABLE ROW LEVEL SECURITY;

-- All authenticated users can read the deployment log (transparency).
--
-- A link account sees only deployments of
-- its OWN scope. Narrowed rather than denied outright, deliberately: the
-- provenance a colleague looking at someone else's reduction most needs
-- (cfpipe_version, CRDS context, who deployed it and when) lives on these rows,
-- and the scope metadata block will read them. Without the conjunct, though, a
-- link would expose the full deploy history of every field and observation in
-- the archive.
--
-- Draft deployments stay hidden unless the link opted into drafts -- otherwise
-- the mere existence of an unpublished re-reduction leaks through the log even
-- though none of its data does.
DROP POLICY IF EXISTS "authenticated_select_deployments" ON deployments;
CREATE POLICY "authenticated_select_deployments"
  ON deployments FOR SELECT TO authenticated
  USING (
    (SELECT NOT public.is_link_account())
    OR (
      (
        observation = (SELECT public.link_observation())
        OR field = (SELECT public.link_field())
      )
      AND (status = 'published'
           OR (status = 'draft' AND (SELECT public.link_sees_drafts())))
    )
  );

-- Admins can insert deployment log entries (deploy CLI).
DROP POLICY IF EXISTS "admin_deployments_insert" ON deployments;
CREATE POLICY "admin_deployments_insert"
  ON deployments FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

-- Admins can update a deployment's lifecycle (status/published_at/revoked_at).
-- B2 (#218): the publish/revoke flow flips these via the set_deployment_status
-- RPC (SECURITY DEFINER) under service_role, but the policy lets an admin web
-- session do it too. Defense-in-depth — the RPC is the intended path.
DROP POLICY IF EXISTS "admin_deployments_update" ON deployments;
CREATE POLICY "admin_deployments_update"
  ON deployments FOR UPDATE TO authenticated
  USING ((SELECT public.is_admin()))
  WITH CHECK ((SELECT public.is_admin()));


-- =============================================================================
-- pending_invites
-- =============================================================================

ALTER TABLE pending_invites ENABLE ROW LEVEL SECURITY;

-- Admins can view invites.
DROP POLICY IF EXISTS "admin_select_invites" ON pending_invites;
CREATE POLICY "admin_select_invites"
  ON pending_invites FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

-- Users can read own invite by email.
DROP POLICY IF EXISTS "Users can read own invite by email" ON pending_invites;
CREATE POLICY "Users can read own invite by email"
  ON pending_invites FOR SELECT TO authenticated
  USING (email = (SELECT users.email FROM auth.users WHERE users.id = (SELECT auth.uid()))::text);

-- Admins can create invites.
DROP POLICY IF EXISTS "admin_insert_invites" ON pending_invites;
CREATE POLICY "admin_insert_invites"
  ON pending_invites FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_admin()));

-- Admins can update invites.
DROP POLICY IF EXISTS "admin_update_invites" ON pending_invites;
CREATE POLICY "admin_update_invites"
  ON pending_invites FOR UPDATE TO authenticated
  USING ((SELECT public.is_admin()));

-- Admins can delete invites.
DROP POLICY IF EXISTS "admin_delete_invites" ON pending_invites;
CREATE POLICY "admin_delete_invites"
  ON pending_invites FOR DELETE TO authenticated
  USING ((SELECT public.is_admin()));


-- =============================================================================
-- access_codes
-- =============================================================================

ALTER TABLE access_codes ENABLE ROW LEVEL SECURITY;

-- Admins can manage all access codes (all operations). Codes are secrets:
-- there is deliberately NO broader SELECT policy — redemption goes through the
-- SECURITY DEFINER redeem_access_code() RPC, so non-admins can never enumerate
-- codes (a public "read active codes" policy previously allowed exactly that).
DROP POLICY IF EXISTS "admin_manage_codes" ON access_codes;
CREATE POLICY "admin_manage_codes"
  ON access_codes TO authenticated
  USING ((SELECT public.is_admin()));

-- Users can read codes they have already redeemed (the profile page's
-- redemption history embeds access_codes via code_redemptions). Redeeming
-- required knowing the code, so this reveals nothing new; unredeemed codes
-- stay invisible to non-admins.
DROP POLICY IF EXISTS "Users can read own redeemed codes" ON access_codes;
CREATE POLICY "Users can read own redeemed codes"
  ON access_codes FOR SELECT TO authenticated
  USING (EXISTS (
    SELECT 1 FROM code_redemptions
    WHERE code_redemptions.code_id = access_codes.id
      AND code_redemptions.user_id = (SELECT auth.uid())
  ));


-- =============================================================================
-- code_redemptions
-- =============================================================================

ALTER TABLE code_redemptions ENABLE ROW LEVEL SECURITY;

-- Admins can see all redemptions.
DROP POLICY IF EXISTS "admin_select_redemptions" ON code_redemptions;
CREATE POLICY "admin_select_redemptions"
  ON code_redemptions FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

-- Users can see own redemptions.
DROP POLICY IF EXISTS "Users can see own redemptions" ON code_redemptions;
CREATE POLICY "Users can see own redemptions"
  ON code_redemptions FOR SELECT TO authenticated
  USING (user_id = (SELECT auth.uid()));

-- Users can redeem codes.
DROP POLICY IF EXISTS "Users can redeem codes" ON code_redemptions;
CREATE POLICY "Users can redeem codes"
  ON code_redemptions FOR INSERT TO authenticated
  WITH CHECK (user_id = (SELECT auth.uid()));


-- =============================================================================
-- inspection_access_requests
-- =============================================================================

ALTER TABLE inspection_access_requests ENABLE ROW LEVEL SECURITY;

-- Users can see their own requests; admins can see all.
DROP POLICY IF EXISTS "select_own_inspection_requests" ON inspection_access_requests;
CREATE POLICY "select_own_inspection_requests"
  ON inspection_access_requests FOR SELECT TO authenticated
  USING (user_id = (SELECT auth.uid()) OR (SELECT public.is_admin()));

-- Users can submit a request for themselves.
DROP POLICY IF EXISTS "insert_own_inspection_request" ON inspection_access_requests;
CREATE POLICY "insert_own_inspection_request"
  ON inspection_access_requests FOR INSERT TO authenticated
  WITH CHECK (user_id = (SELECT auth.uid()) AND status = 'pending');

-- Admins can review (update) requests.
DROP POLICY IF EXISTS "admin_update_inspection_requests" ON inspection_access_requests;
CREATE POLICY "admin_update_inspection_requests"
  ON inspection_access_requests FOR UPDATE TO authenticated
  USING ((SELECT public.is_admin()));


-- =============================================================================
-- download_log
-- =============================================================================

ALTER TABLE download_log ENABLE ROW LEVEL SECURITY;

-- Admins can view all downloads.
DROP POLICY IF EXISTS "admin_select_downloads" ON download_log;
CREATE POLICY "admin_select_downloads"
  ON download_log FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

-- Users can view own downloads.
DROP POLICY IF EXISTS "Users can view own downloads" ON download_log;
CREATE POLICY "Users can view own downloads"
  ON download_log FOR SELECT TO authenticated
  USING ((SELECT auth.uid()) = user_id);


-- =============================================================================
-- password_reset_log
-- =============================================================================

ALTER TABLE password_reset_log ENABLE ROW LEVEL SECURITY;

-- Admins can view all reset logs.
DROP POLICY IF EXISTS "admin_select_reset_logs" ON password_reset_log;
CREATE POLICY "admin_select_reset_logs"
  ON password_reset_log FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

-- Users can view own reset logs.
DROP POLICY IF EXISTS "Users can view own reset logs" ON password_reset_log;
CREATE POLICY "Users can view own reset logs"
  ON password_reset_log FOR SELECT TO authenticated
  USING (user_id = (SELECT auth.uid()));


-- =============================================================================
-- device_codes
-- =============================================================================

ALTER TABLE device_codes ENABLE ROW LEVEL SECURITY;

-- Service role has full access (device auth flow managed server-side).
DROP POLICY IF EXISTS "Service role full access" ON device_codes;
CREATE POLICY "Service role full access"
  ON device_codes TO service_role
  USING (true)
  WITH CHECK (true);


-- =============================================================================
-- refresh_tokens
-- =============================================================================

ALTER TABLE refresh_tokens ENABLE ROW LEVEL SECURITY;

-- Service role has full access (token management server-side).
DROP POLICY IF EXISTS "Service role full access" ON refresh_tokens;
CREATE POLICY "Service role full access"
  ON refresh_tokens TO service_role
  USING (true)
  WITH CHECK (true);

-- Users can view own tokens.
DROP POLICY IF EXISTS "Users can view own tokens" ON refresh_tokens;
CREATE POLICY "Users can view own tokens"
  ON refresh_tokens FOR SELECT TO authenticated
  USING ((SELECT auth.uid()) = user_id);

-- Users can update own tokens.
DROP POLICY IF EXISTS "Users can update own tokens" ON refresh_tokens;
CREATE POLICY "Users can update own tokens"
  ON refresh_tokens FOR UPDATE TO authenticated
  USING ((SELECT auth.uid()) = user_id)
  WITH CHECK ((SELECT auth.uid()) = user_id);


-- =============================================================================
-- api_keys
-- =============================================================================

ALTER TABLE api_keys ENABLE ROW LEVEL SECURITY;

-- Users can view own API keys.
DROP POLICY IF EXISTS "Users can view own API keys" ON api_keys;
CREATE POLICY "Users can view own API keys"
  ON api_keys FOR SELECT TO authenticated
  USING ((SELECT auth.uid()) = user_id);

-- Users can create own API keys. Link accounts cannot:
-- an sk_ key is a durable credential that outlives revocation, and the
-- programmatic API refuses link accounts anyway (validateAuth) -- refuse the
-- mint at the source too, mirroring authorize_device_code.
DROP POLICY IF EXISTS "Users can create own API keys" ON api_keys;
CREATE POLICY "Users can create own API keys"
  ON api_keys FOR INSERT TO authenticated
  WITH CHECK (
    (SELECT auth.uid()) = user_id
    AND (SELECT NOT public.is_link_account())
  );

-- Users can update own API keys.
DROP POLICY IF EXISTS "Users can update own API keys" ON api_keys;
CREATE POLICY "Users can update own API keys"
  ON api_keys FOR UPDATE TO authenticated
  USING ((SELECT auth.uid()) = user_id)
  WITH CHECK ((SELECT auth.uid()) = user_id);

-- Users can delete own API keys.
DROP POLICY IF EXISTS "Users can delete own API keys" ON api_keys;
CREATE POLICY "Users can delete own API keys"
  ON api_keys FOR DELETE TO authenticated
  USING ((SELECT auth.uid()) = user_id);


-- =============================================================================
-- share_links
-- =============================================================================

ALTER TABLE share_links ENABLE ROW LEVEL SECURITY;

-- Admin-only, in every direction. A share link is an access grant, so only the
-- operators who mint them can see or change them.
--
-- Note what is deliberately absent: no "link accounts can read their own row"
-- policy. A link account never needs it -- the four link_* helpers in
-- functions.sql are SECURITY DEFINER precisely so they can resolve the caller's
-- scope without the caller being able to read share_links itself. Giving a link
-- account read access here would hand it its own token and, worse, the
-- link_password column.
--
-- The password is additionally withheld from `authenticated` by a column-level
-- REVOKE in tables.sql, so it stays unreadable even for admins -- RLS is
-- row-level and cannot express that on its own.
DROP POLICY IF EXISTS "admin_manage_share_links" ON share_links;
CREATE POLICY "admin_manage_share_links"
  ON share_links TO authenticated
  USING ((SELECT public.is_admin()))
  WITH CHECK ((SELECT public.is_admin()));


-- =============================================================================
-- Data releases
-- =============================================================================
-- A reader sees a DR ∩ the programs they currently hold, through the same
-- accessible_program_slugs() path as live. Rows are visible only under a tag
-- the caller may read (dr_visible_tags(): published, or every state for
-- admins -- so the first production freeze is a shadow run nobody else sees).
-- A share-link account reads what a signed-out visitor does (the anon policies
-- below): a release's page, not its data. Writes go through the SECURITY DEFINER dr_* RPCs;
-- there are no write policies and authenticated holds SELECT alone.

ALTER TABLE dr_releases ENABLE ROW LEVEL SECURITY;
ALTER TABLE dr_spectra ENABLE ROW LEVEL SECURITY;
ALTER TABLE dr_targets ENABLE ROW LEVEL SECURITY;
ALTER TABLE dr_programs ENABLE ROW LEVEL SECURITY;
ALTER TABLE dr_observations ENABLE ROW LEVEL SECURITY;
ALTER TABLE dr_shutters ENABLE ROW LEVEL SECURITY;
ALTER TABLE dr_objects ENABLE ROW LEVEL SECURITY;
ALTER TABLE dr_manifest ENABLE ROW LEVEL SECURITY;
ALTER TABLE dr_line_fits ENABLE ROW LEVEL SECURITY;
ALTER TABLE dr_lines ENABLE ROW LEVEL SECURITY;
ALTER TABLE dr_mosaics ENABLE ROW LEVEL SECURITY;
ALTER TABLE dr_fields ENABLE ROW LEVEL SECURITY;
ALTER TABLE dr_filter_options ENABLE ROW LEVEL SECURITY;
ALTER TABLE dr_docs ENABLE ROW LEVEL SECURITY;
ALTER TABLE dr_errata ENABLE ROW LEVEL SECURITY;
ALTER TABLE dr_exports ENABLE ROW LEVEL SECURITY;
ALTER TABLE dr_release_totals ENABLE ROW LEVEL SECURITY;
ALTER TABLE dr_deposits ENABLE ROW LEVEL SECURITY;
ALTER TABLE dr_deposit_series ENABLE ROW LEVEL SECURITY;
ALTER TABLE dr_index_schemas ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "select_dr_releases" ON dr_releases;
CREATE POLICY "select_dr_releases"
  ON dr_releases FOR SELECT TO authenticated
  USING (tag = ANY((SELECT public.dr_visible_tags())::text[]));

-- Frozen spectroscopy tables: staging for a release's exports, its index
-- schema (rel_<tag>) and its snapshot (snap_<tag>), which are what readers
-- query. Admins only; the functions that build from them run as their owner.
DROP POLICY IF EXISTS "select_dr_spectra" ON dr_spectra;
CREATE POLICY "select_dr_spectra"
  ON dr_spectra FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "select_dr_targets" ON dr_targets;
CREATE POLICY "select_dr_targets"
  ON dr_targets FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "select_dr_programs" ON dr_programs;
CREATE POLICY "select_dr_programs"
  ON dr_programs FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "select_dr_observations" ON dr_observations;
CREATE POLICY "select_dr_observations"
  ON dr_observations FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "select_dr_shutters" ON dr_shutters;
CREATE POLICY "select_dr_shutters"
  ON dr_shutters FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "select_dr_objects" ON dr_objects;
CREATE POLICY "select_dr_objects"
  ON dr_objects FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "select_dr_line_fits" ON dr_line_fits;
CREATE POLICY "select_dr_line_fits"
  ON dr_line_fits FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "select_dr_lines" ON dr_lines;
CREATE POLICY "select_dr_lines"
  ON dr_lines FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "select_dr_filter_options" ON dr_filter_options;
CREATE POLICY "select_dr_filter_options"
  ON dr_filter_options FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

-- The frozen rows a release page reads directly: its file list, an imaging
-- field's mosaics and fields, and its docs. Each is the live table's SELECT
-- predicate plus "the tag is visible" (published to
-- everyone, every state to admins; dr_visible_tags).

-- Program-scoped rows (NIRSpec finals and sidecars) by program_slug, with the
-- programs public at the release's freeze (dr_readable_release_programs: a
-- program proprietary then stays its members' under that tag);
-- field-level rows (mosaics; program_slug IS NULL) are visible to every
-- authenticated account, as published field deployments are live. A share
-- link reads the ones anon_select_dr_manifest shows.
DROP POLICY IF EXISTS "select_dr_manifest" ON dr_manifest;
CREATE POLICY "select_dr_manifest"
  ON dr_manifest FOR SELECT TO authenticated
  USING (
    ((SELECT NOT public.is_link_account())
     OR (spectrum_name IS NULL AND program_slug IS NULL
         AND (component = 'page' OR product_type LIKE '%\_layout' OR (SELECT public.release_data_signed_out()))))
    AND tag = ANY((SELECT public.dr_visible_tags())::text[])
    -- a program row by the visibility of the release's freeze, membership today
    AND (program_slug IS NULL
         OR (tag, program_slug) IN (SELECT r.tag, r.program_slug FROM public.dr_readable_release_programs() r))
  );

-- mosaics: authenticated_select_mosaics, the non-link branch alone (a share
-- link reads these as signed out)
DROP POLICY IF EXISTS "select_dr_mosaics" ON dr_mosaics;
CREATE POLICY "select_dr_mosaics"
  ON dr_mosaics FOR SELECT TO authenticated
  USING (
    ((SELECT NOT public.is_link_account()) OR (SELECT public.release_data_signed_out()))
    AND tag = ANY((SELECT public.dr_visible_tags())::text[])
    AND (deploy_status = 'published' OR (SELECT public.is_admin()))
  );

-- fields: accessible_fields_select (a field with a visible frozen mosaic, or
-- an admin: a NIRSpec-only field frozen through its targets is admin-only,
-- as live)
DROP POLICY IF EXISTS "select_dr_fields" ON dr_fields;
CREATE POLICY "select_dr_fields"
  ON dr_fields FOR SELECT TO authenticated
  USING (
    ((SELECT NOT public.is_link_account()) OR (SELECT public.release_data_signed_out()))
    AND tag = ANY((SELECT public.dr_visible_tags())::text[])
    AND (EXISTS (
           SELECT 1 FROM public.dr_mosaics ni
           WHERE ni.tag = dr_fields.tag AND ni.field = dr_fields.field AND ni.deploy_status = 'published'
         )
         OR (SELECT public.is_admin()))
  );

-- A release's docs read wherever the release row does.
DROP POLICY IF EXISTS "select_dr_docs" ON dr_docs;
CREATE POLICY "select_dr_docs"
  ON dr_docs FOR SELECT TO authenticated
  USING (tag = ANY((SELECT public.dr_visible_tags())::text[]));

-- A release's errata read wherever its docs do (a withdrawn release's are
-- read by admins only: its page does not show them).
DROP POLICY IF EXISTS "select_dr_errata" ON dr_errata;
CREATE POLICY "select_dr_errata"
  ON dr_errata FOR SELECT TO authenticated
  USING (tag = ANY((SELECT public.dr_visible_tags())::text[]));

-- The export ledger is operational state; readers never see storage keys
-- (P4b hands out presigned partitions through its own route).
DROP POLICY IF EXISTS "admin_select_dr_exports" ON dr_exports;
CREATE POLICY "admin_select_dr_exports"
  ON dr_exports FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

-- A freeze's totals cover proprietary programs: admins only.
DROP POLICY IF EXISTS "admin_select_dr_release_totals" ON dr_release_totals;
CREATE POLICY "admin_select_dr_release_totals"
  ON dr_release_totals FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

-- How a release is published (its deposit, the publish checks) is
-- operational state: admins only. The release row carries the DOIs.
DROP POLICY IF EXISTS "admin_select_dr_deposits" ON dr_deposits;
CREATE POLICY "admin_select_dr_deposits"
  ON dr_deposits FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

DROP POLICY IF EXISTS "admin_select_dr_deposit_series" ON dr_deposit_series;
CREATE POLICY "admin_select_dr_deposit_series"
  ON dr_deposit_series FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

-- Index schemas are operational state; readers find them through public.releases.
DROP POLICY IF EXISTS "admin_select_dr_index_schemas" ON dr_index_schemas;
CREATE POLICY "admin_select_dr_index_schemas"
  ON dr_index_schemas FOR SELECT TO authenticated
  USING ((SELECT public.is_admin()));

-- ============================================================================
-- campfire_reader
-- ============================================================================
-- The role POST /api/v1/sql runs a caller's SQL as. It reads the live catalog
-- through the views of schema catalog (catalog.sql, generated from
-- model/model.json), which state their row predicates themselves, and holds
-- no grant or policy on the live catalog tables. check_reader_role.sql is the
-- guard.

-- Releases. The reader and anon (a signed-out visitor of /releases) read the
-- same page of a published or retired release: its row, its docs and its
-- errata. The reader also reads its mosaic index and field rows, and the
-- manifest rows no program owns (page figures, field products); anon reads
-- those only while release_data_signed_out() (the data of a release needs an
-- account), except what the release's pages show: the page document's
-- figures (component 'page') and a field's layout figure. A spectroscopy
-- release's catalog is not read here: it has a schema of its own
-- (rel_<tag>, public.releases names it), built from the release's files and
-- granted whole, with no policy, and read by the portal through
-- release_query (release_data_schema). check_release_account_gate.sql is the
-- guard of anon's rows.
CREATE POLICY "reader_select_dr_releases"
  ON dr_releases FOR SELECT TO campfire_reader, anon
  USING (state IN ('published', 'retired'));

CREATE POLICY "reader_select_dr_docs"
  ON dr_docs FOR SELECT TO campfire_reader, anon
  USING (EXISTS (SELECT 1 FROM public.dr_releases r WHERE r.tag = dr_docs.tag AND r.state IN ('published', 'retired')));

CREATE POLICY "reader_select_dr_errata"
  ON dr_errata FOR SELECT TO campfire_reader, anon
  USING (EXISTS (SELECT 1 FROM public.dr_releases r WHERE r.tag = dr_errata.tag AND r.state IN ('published', 'retired')));

CREATE POLICY "reader_select_dr_manifest"
  ON dr_manifest FOR SELECT TO campfire_reader
  USING (spectrum_name IS NULL AND program_slug IS NULL
         AND EXISTS (SELECT 1 FROM public.dr_releases r WHERE r.tag = dr_manifest.tag AND r.state IN ('published', 'retired')));

CREATE POLICY "anon_select_dr_manifest"
  ON dr_manifest FOR SELECT TO anon
  USING (spectrum_name IS NULL AND program_slug IS NULL
         AND EXISTS (SELECT 1 FROM public.dr_releases r WHERE r.tag = dr_manifest.tag AND r.state IN ('published', 'retired'))
         AND (component = 'page' OR product_type LIKE '%\_layout' OR (SELECT public.release_data_signed_out())));

CREATE POLICY "reader_select_dr_mosaics"
  ON dr_mosaics FOR SELECT TO campfire_reader
  USING (deploy_status = 'published'
         AND EXISTS (SELECT 1 FROM public.dr_releases r WHERE r.tag = dr_mosaics.tag AND r.state IN ('published', 'retired')));

CREATE POLICY "anon_select_dr_mosaics"
  ON dr_mosaics FOR SELECT TO anon
  USING (deploy_status = 'published'
         AND EXISTS (SELECT 1 FROM public.dr_releases r WHERE r.tag = dr_mosaics.tag AND r.state IN ('published', 'retired'))
         AND (SELECT public.release_data_signed_out()));

CREATE POLICY "reader_select_dr_fields"
  ON dr_fields FOR SELECT TO campfire_reader
  USING (EXISTS (SELECT 1 FROM public.dr_releases r WHERE r.tag = dr_fields.tag AND r.state IN ('published', 'retired'))
         AND EXISTS (SELECT 1 FROM public.dr_mosaics ni
                     WHERE ni.tag = dr_fields.tag AND ni.field = dr_fields.field AND ni.deploy_status = 'published'));

CREATE POLICY "anon_select_dr_fields"
  ON dr_fields FOR SELECT TO anon
  USING (EXISTS (SELECT 1 FROM public.dr_releases r WHERE r.tag = dr_fields.tag AND r.state IN ('published', 'retired'))
         AND EXISTS (SELECT 1 FROM public.dr_mosaics ni
                     WHERE ni.tag = dr_fields.tag AND ni.field = dr_fields.field AND ni.deploy_status = 'published')
         AND (SELECT public.release_data_signed_out()));


-- =============================================================================
-- The live catalog needs an internal account (while live_needs_internal())
-- =============================================================================
-- One restrictive policy per live table, ANDed onto its own rules above, which
-- stay as they are. A new live table gets one here; a table any account may
-- read regardless goes into the list of check_live_internal.sql, which reads
-- every table's policies.

CREATE POLICY "live_is_internal" ON programs AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON fields AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON observations AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON pointings AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON targets AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON objects AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON object_program_aggregates AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON object_aggregate_mismatches AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON catalog_matches AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON photometry AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON object_lists AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON object_list_members AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON object_list_shares AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON list_audit_log AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON spectra AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON comments AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON flag_audit_log AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON mosaics AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON line_fits AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON lines AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON shutters AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON storage_objects AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

CREATE POLICY "live_is_internal" ON deployments AS RESTRICTIVE TO authenticated
  USING ((SELECT public.can_read_live()));

-- Everyone reads their own profile; the other accounts' names are live data.
CREATE POLICY "live_is_internal" ON user_profiles AS RESTRICTIVE FOR SELECT TO authenticated
  USING ((SELECT public.can_read_live()) OR user_id = (SELECT auth.uid()));

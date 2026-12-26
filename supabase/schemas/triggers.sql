-- =============================================================================
-- CAMPFIRE Supabase Schema: Triggers
-- =============================================================================
-- Canonical source of truth for all trigger functions and triggers.
-- Do NOT read migration files to understand current signatures or behavior.
--
-- Workflow: edit here → run apply.sh → supabase db diff → commit migration
-- =============================================================================


-- ============================================================
-- TRIGGER FUNCTIONS
-- ============================================================

-- 1. log_object_inspection_changes
--    Logs object-level redshift_quality and redshift_inspected changes into
--    flag_audit_log (subject = object_id) and bumps updated_at. Replaces the
--    targets flavor of log_flag_changes for inspection state.
--    Redshift_inspected is numeric; flag_audit_log.old/new_value are integers,
--    so we scale by 1e6 (matching numeric(10,6) precision) for lossless
--    storage. No downstream consumer reverses the scale — audit rows exist
--    purely to attribute edits (count_distinct_inspected_objects just counts
--    DISTINCT object_id, field_name disambiguates in the UI).
DROP FUNCTION IF EXISTS public.log_object_inspection_changes CASCADE;

CREATE OR REPLACE FUNCTION public.log_object_inspection_changes() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
AS $$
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
$$;


-- 2. bump_object_version
--    Optimistic-locking counter: increments objects.version *only* when
--    user-editable inspection fields change. Aggregate column updates from
--    reconcile_field_objects() (n_targets, programs, max_snr, etc.) do not
--    bump the version, so the deploy pipeline never invalidates an
--    in-progress edit.
DROP FUNCTION IF EXISTS public.bump_object_version CASCADE;

CREATE OR REPLACE FUNCTION public.bump_object_version() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF OLD.redshift_inspected IS DISTINCT FROM NEW.redshift_inspected
       OR OLD.redshift_quality IS DISTINCT FROM NEW.redshift_quality THEN
        NEW.version = OLD.version + 1;
    END IF;
    RETURN NEW;
END;
$$;


-- 3. log_spectrum_mark_changes
--    Logs the do-not-use mark being set or cleared into flag_audit_log
--    (subject = spectrum_id; 1 = marked).
DROP FUNCTION IF EXISTS public.log_spectrum_mark_changes CASCADE;

CREATE OR REPLACE FUNCTION public.log_spectrum_mark_changes() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
AS $$
BEGIN
    IF OLD.do_not_use IS DISTINCT FROM NEW.do_not_use THEN
        INSERT INTO flag_audit_log (spectrum_id, user_id, field_name, old_value, new_value)
        VALUES (NEW.spectrum_id, auth.uid(), 'do_not_use', OLD.do_not_use::int, NEW.do_not_use::int);
    END IF;
    RETURN NEW;
END;
$$;


-- 4. enforce_object_user_update_scope
--    Non-admin users (via `update_objects_by_access` RLS) can legitimately
--    write inspection fields. The RLS policy has no WITH CHECK and no
--    column-level filter, so without this trigger a user with can_inspect
--    can hit PostgREST directly and rewrite anything on objects
--    (programs, is_active, aggregates, etc.). This trigger enforces the
--    column scope at the DB level: anything except the inspection set
--    raises an exception for non-admin callers. Admins and service-role
--    writes (auth.uid() IS NULL) pass through.
DROP FUNCTION IF EXISTS public.enforce_object_user_update_scope CASCADE;

CREATE OR REPLACE FUNCTION public.enforce_object_user_update_scope() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
AS $$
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
$$;


-- 4b. pin_redshift_on_signoff
--     Pins the displayed redshift at the moment an inspector signs off.
--
--     The generated `redshift` column is COALESCE(redshift_inspected, redshift_auto)
--     (when quality != 1). If an inspector commits quality >= 2 without entering
--     a numeric override, the displayed redshift falls through to redshift_auto
--     — which compute_object_redshift_auto() can move under their feet on the
--     next reprocess. This trigger eliminates that "implicit sign-off" failure
--     mode by promoting the current redshift_auto into redshift_inspected at
--     sign-off time, recording inspected_used_auto = true so the UI knows the
--     value wasn't typed.
--
--     Cases handled (only fires on inspector-driven UPDATEs by being scoped to
--     OF redshift_inspected, redshift_quality — reconcile-driven redshift_auto
--     bumps don't trip it):
--       - quality >= 2 AND inspected IS NULL AND auto IS NOT NULL:
--           pin → inspected = auto, used_auto = true
--       - quality >= 2 AND inspected changes to a NEW non-null value:
--           explicit override → used_auto = false
--       - quality < 2 (uninspected or Impossible):
--           drop the pin → inspected = NULL, used_auto = false
--
--     Trigger ordering: PostgreSQL fires BEFORE triggers in alphabetical order,
--     so on UPDATE we get bump → enforce → pin → track. enforce runs before
--     pin can mutate inspected_used_auto, so it correctly rejects direct
--     non-admin writes to the column. track runs after pin, so the audit log
--     captures the final NEW.redshift_inspected value (matches what's stored).
DROP FUNCTION IF EXISTS public.pin_redshift_on_signoff CASCADE;

CREATE OR REPLACE FUNCTION public.pin_redshift_on_signoff() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.redshift_quality >= 2 THEN
        IF NEW.redshift_inspected IS NULL AND NEW.redshift_auto IS NOT NULL THEN
            -- Implicit sign-off: pin to the current auto-fit so reprocessing
            -- can't silently move the displayed redshift.
            NEW.redshift_inspected := NEW.redshift_auto::numeric;
            NEW.inspected_used_auto := true;
        ELSIF TG_OP = 'UPDATE'
              AND NEW.redshift_inspected IS NOT NULL
              AND NEW.redshift_inspected IS DISTINCT FROM OLD.redshift_inspected THEN
            -- Explicit override (newly typed or changed): clear the auto flag.
            NEW.inspected_used_auto := false;
        ELSIF TG_OP = 'INSERT' AND NEW.redshift_inspected IS NOT NULL THEN
            -- Initial insert with an explicit override.
            NEW.inspected_used_auto := false;
        END IF;
    ELSE
        -- quality < 2: object is uninspected or Impossible. Drop the pin so
        -- redshift_inspected reflects "no user override" again. The generated
        -- redshift column handles Impossible (quality=1 → NULL) on its own.
        NEW.redshift_inspected := NULL;
        NEW.inspected_used_auto := false;
    END IF;
    RETURN NEW;
END;
$$;


-- 4c. stamp_inspector
--     objects.last_inspected_by is the inspector's NAME (what the catalog, the
--     sync stream, the exports and a data release show);
--     last_inspected_by_uuid is the account, kept for joins and never handed
--     to a reader. Both are owned here, so no writer has to keep them in step:
--       - a signed-in user changing an inspection field is the inspector,
--         whatever the request says (a client may still send its own id in
--         last_inspected_by; it is overwritten);
--       - a service-role write (imports, the deploy's carry-over of an
--         inspection to a rebuilt object) names the account, and the name is
--         looked up unless the writer supplied one.
DROP FUNCTION IF EXISTS public.stamp_inspector CASCADE;

CREATE OR REPLACE FUNCTION public.stamp_inspector() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND auth.uid() IS NOT NULL THEN
        IF NEW.redshift_inspected IS DISTINCT FROM OLD.redshift_inspected
           OR NEW.redshift_quality IS DISTINCT FROM OLD.redshift_quality
           OR NEW.last_inspected_at IS DISTINCT FROM OLD.last_inspected_at
           OR NEW.last_inspected_by IS DISTINCT FROM OLD.last_inspected_by
           OR NEW.last_inspected_by_uuid IS DISTINCT FROM OLD.last_inspected_by_uuid THEN
            NEW.last_inspected_by_uuid := auth.uid();
            NEW.last_inspected_by := (SELECT COALESCE(p.full_name, p.username)
                                      FROM user_profiles p WHERE p.user_id = auth.uid());
        END IF;
    ELSIF NEW.last_inspected_by_uuid IS NULL THEN
        IF TG_OP = 'UPDATE' AND OLD.last_inspected_by_uuid IS NOT NULL THEN
            NEW.last_inspected_by := NULL;
        END IF;
    ELSIF TG_OP = 'INSERT' THEN
        IF NEW.last_inspected_by IS NULL THEN
            NEW.last_inspected_by := (SELECT COALESCE(p.full_name, p.username)
                                      FROM user_profiles p WHERE p.user_id = NEW.last_inspected_by_uuid);
        END IF;
    ELSIF NEW.last_inspected_by_uuid IS DISTINCT FROM OLD.last_inspected_by_uuid
          AND NEW.last_inspected_by IS NOT DISTINCT FROM OLD.last_inspected_by THEN
        NEW.last_inspected_by := (SELECT COALESCE(p.full_name, p.username)
                                  FROM user_profiles p WHERE p.user_id = NEW.last_inspected_by_uuid);
    END IF;
    RETURN NEW;
END;
$$;


-- 5. bump_spectra_updated_at
--    Sets spectra.updated_at = NOW() on any UPDATE so incremental sync
--    (p_updated_since) can pick up per-spectrum changes regardless of
--    which column was touched.
DROP FUNCTION IF EXISTS public.bump_spectra_updated_at CASCADE;

-- ---------------------------------------------------------------------------
-- sync_line_object / sync_photometry_object  (Catalog Read Model phase 2c)
--     lines and photometry are the source of truth and are written as rows
--     (line_fits_upsert / catalog_matches_upsert, or any INSERT). Their object
--     link is never client-supplied: a BEFORE trigger copies it from the
--     parent, holding FOR SHARE on the rows it reads so a concurrent target
--     regroup, spectrum move or cross-match re-point serializes with the write
--     (the phase 2a rule; see that block below). An explicit object_id is
--     recomputed away, like is_public. SECURITY DEFINER: the parent lookup
--     must not depend on the caller's visibility.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.sync_line_object() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
  NEW.object_id := (SELECT t.object_id
                      FROM public.spectra s
                      JOIN public.targets t ON t.target_name = s.target_name
                     WHERE s.spectrum_id = NEW.spectrum_id
                     FOR SHARE OF s, t);
  RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION public.sync_photometry_object() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
  NEW.object_id := (SELECT m.object_id
                      FROM public.catalog_matches m
                     WHERE m.match_id = NEW.match_id
                     FOR SHARE);
  RETURN NEW;
END;
$$;


CREATE OR REPLACE FUNCTION public.bump_spectra_updated_at() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$;


-- 5b. enforce_spectra_user_update_scope
--     Mirrors enforce_object_user_update_scope for the spectra table. A
--     non-admin inspector (update_spectra_mark_by_access) may change the
--     do-not-use mark and its note, and nothing else, so PostgREST writes
--     can't rewrite fits_path, thumbnails, provenance, etc. The comparison is
--     over the whole row: a new column is closed to them until it is listed
--     here.
DROP FUNCTION IF EXISTS public.enforce_spectra_user_update_scope CASCADE;

CREATE OR REPLACE FUNCTION public.enforce_spectra_user_update_scope() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    -- The mark, its trigger-kept timestamp column, and the generated columns
    -- (not yet computed in a BEFORE trigger; their inputs are compared).
    v_open constant text[] := ARRAY['do_not_use', 'do_not_use_note', 'do_not_use_hash',
                                    'updated_at', 'spectrum_name', 'search_text'];
BEGIN
    -- Service role (no JWT) and admins can write any column.
    IF auth.uid() IS NULL OR public.is_admin() THEN
        RETURN NEW;
    END IF;

    -- do_not_use_hash moves only to the current content: a sign-off confirms
    -- the object's marks as the user (recompute_needs_review_from_objects).
    IF (to_jsonb(OLD) - v_open) IS DISTINCT FROM (to_jsonb(NEW) - v_open)
       OR (OLD.do_not_use_hash IS DISTINCT FROM NEW.do_not_use_hash
           AND NEW.do_not_use_hash IS DISTINCT FROM NEW.science_hash) THEN
        RAISE EXCEPTION 'Non-admin updates to spectra may only change the do-not-use mark'
            USING ERRCODE = '42501';  -- insufficient_privilege
    END IF;

    RETURN NEW;
END;
$$;


-- 5c. stamp_do_not_use
--     Who set the do-not-use mark, when, and the science hash it was set on.
--     Runs after enforce_spectra_user_update_scope (triggers fire by name), so
--     a user never supplies them; a service or admin write that carries its
--     own do_not_use_at keeps it (a mark moved to a renamed observation).
DROP FUNCTION IF EXISTS public.stamp_do_not_use CASCADE;

CREATE OR REPLACE FUNCTION public.stamp_do_not_use() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
    NEW.do_not_use_note := NULLIF(btrim(NEW.do_not_use_note), '');
    IF NOT NEW.do_not_use THEN
        NEW.do_not_use_note := NULL;
        NEW.do_not_use_by := NULL;
        NEW.do_not_use_at := NULL;
        NEW.do_not_use_hash := NULL;
    ELSIF TG_OP = 'INSERT' THEN
        NEW.do_not_use_at := COALESCE(NEW.do_not_use_at, now());
        NEW.do_not_use_hash := COALESCE(NEW.do_not_use_hash, NEW.science_hash);
    ELSIF (NOT OLD.do_not_use OR OLD.do_not_use_note IS DISTINCT FROM NEW.do_not_use_note)
          AND OLD.do_not_use_at IS NOT DISTINCT FROM NEW.do_not_use_at THEN
        NEW.do_not_use_by := (SELECT COALESCE(p.full_name, p.username)
                              FROM user_profiles p WHERE p.user_id = auth.uid());
        NEW.do_not_use_at := now();
        NEW.do_not_use_hash := NEW.science_hash;
    END IF;
    RETURN NEW;
END;
$$;


-- 5c'. set_spectrum_exposure_flags: the two booleans derived from exposures.
DROP FUNCTION IF EXISTS public.set_spectrum_exposure_flags CASCADE;

CREATE OR REPLACE FUNCTION public.set_spectrum_exposure_flags() RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $$
BEGIN
    NEW.has_stuck_shutter := jsonb_path_exists(NEW.exposures, '$[*].stuck[*]');
    NEW.has_bkg_override := jsonb_path_exists(NEW.exposures, '$[*] ? (@.bkg_override == true)');
    RETURN NEW;
END;
$$;


-- 5d. Row-local RLS scope columns (perf T2-A, #504, decision D-A)
--
--     spectra.program_slug / spectra.observation and
--     shutters.has_published_spectrum are copies of parent-target state that
--     let the read policies on those tables test the row itself instead of
--     materializing every accessible target (spectra) or probing objects once
--     per row (shutters). Four triggers own the copies; nothing else writes
--     them, and a client-supplied value is only ever accepted when it already
--     agrees with the parent:
--
--       sync_spectra_target_scope            spectra  BEFORE INSERT / UPDATE OF target_name, program_slug, observation
--       propagate_target_scope_to_spectra    targets  AFTER  UPDATE OF program_slug, observation
--       sync_line_fit_spectrum_scope         line_fits BEFORE INSERT / UPDATE OF spectrum_id, program_slug, observation
--       propagate_spectrum_scope_to_line_fits  spectra AFTER UPDATE OF target_name, program_slug, observation
--       sync_shutter_publication             shutters BEFORE INSERT / UPDATE OF target_name, has_published_spectrum
--       propagate_target_publication_to_shutters  targets AFTER UPDATE OF has_published_spectrum
--
--     line_fits.program_slug gates the line filter, the Line S/N columns and
--     line sync (object_line_values, object_line_columns,
--     get_line_fits_for_sync). It once came from the deploying machine's
--     summary ECSV, and a summary written before the jades_inprep -> jades
--     merge stamped every JADES fit with the retired private slug, hiding
--     them from non-admins (#730). It now follows the spectrum, and through
--     it the target, so a program rename cascades targets -> spectra ->
--     line_fits.
--
--     shutters.target_name is the target's name (both come from the
--     observation's ECSV object_id), so a shutter follows its TARGET's
--     publication state -- the same gate select_targets_by_access applies --
--     and one with no targets row stays visible (fail-closed default true),
--     matching the orphan behaviour of the old NOT EXISTS form.
--
--     SECURITY DEFINER: the BEFORE triggers run for non-admin DQ updates too,
--     and those callers only see targets through RLS. The parent lookup must
--     not depend on the caller's visibility.
--
--     Concurrency (the rule the is_public and phase 2a copies follow): the
--     BEFORE trigger reads the parent target FOR SHARE. A spectrum written
--     while its target's program_slug / observation is being changed would
--     otherwise copy the OLD scope; propagate_target_scope_to_spectra cannot
--     see the uncommitted spectrum; and the copy would commit wrong for good.
--     FOR SHARE conflicts with the row lock that UPDATE holds, so the write
--     waits and copies the committed value, or the UPDATE waits and its AFTER
--     trigger rewrites the row. python/tests/test_target_scope_race.py drives
--     both orderings.
DROP FUNCTION IF EXISTS public.sync_spectra_target_scope CASCADE;

CREATE OR REPLACE FUNCTION public.sync_spectra_target_scope() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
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
$$;

DROP FUNCTION IF EXISTS public.propagate_target_scope_to_spectra CASCADE;

CREATE OR REPLACE FUNCTION public.propagate_target_scope_to_spectra() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
    UPDATE spectra s
       SET program_slug = NEW.program_slug,
           observation  = NEW.observation
     WHERE s.target_name = NEW.target_name
       AND (s.program_slug IS DISTINCT FROM NEW.program_slug
            OR s.observation IS DISTINCT FROM NEW.observation);
    RETURN NULL;
END;
$$;

DROP FUNCTION IF EXISTS public.sync_line_fit_spectrum_scope CASCADE;

CREATE OR REPLACE FUNCTION public.sync_line_fit_spectrum_scope() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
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
$$;

DROP FUNCTION IF EXISTS public.propagate_spectrum_scope_to_line_fits CASCADE;

CREATE OR REPLACE FUNCTION public.propagate_spectrum_scope_to_line_fits() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
    UPDATE line_fits f
       SET program_slug = NEW.program_slug,
           observation  = NEW.observation
     WHERE f.spectrum_id = NEW.spectrum_id
       AND (f.program_slug IS DISTINCT FROM NEW.program_slug
            OR f.observation IS DISTINCT FROM NEW.observation);
    RETURN NULL;
END;
$$;

DROP FUNCTION IF EXISTS public.sync_shutter_publication CASCADE;

CREATE OR REPLACE FUNCTION public.sync_shutter_publication() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
    NEW.has_published_spectrum := COALESCE(
        (SELECT t.has_published_spectrum FROM targets t WHERE t.target_name = NEW.target_name),
        true);
    RETURN NEW;
END;
$$;

DROP FUNCTION IF EXISTS public.propagate_target_publication_to_shutters CASCADE;

CREATE OR REPLACE FUNCTION public.propagate_target_publication_to_shutters() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
    UPDATE shutters s
       SET has_published_spectrum = NEW.has_published_spectrum
     WHERE s.target_name = NEW.target_name
       AND s.has_published_spectrum IS DISTINCT FROM NEW.has_published_spectrum;
    RETURN NULL;
END;
$$;


-- The pointings table follows observations.pointings. The deploy writes that
-- column whole, so the observation's rows are replaced whole.
DROP FUNCTION IF EXISTS public.sync_observation_pointings CASCADE;

CREATE OR REPLACE FUNCTION public.sync_observation_pointings() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
    DELETE FROM pointings WHERE observation = NEW.observation;
    INSERT INTO pointings SELECT * FROM pointings_from_jsonb(NEW.observation, NEW.pointings);
    RETURN NULL;
END;
$$;


-- 5c. handle_new_user
--     Auto-provisions a user_profiles row for OPEN self-registrations.
--
--     Only fires when the signup carried raw_user_meta_data.self_signup = 'true'
--     (set by the /signup page). The admin-invite path (inviteUserByEmail) and
--     seeded/test users do NOT set that flag, so their profiles are still
--     created by the /welcome accept flow and seed.sql respectively — this
--     trigger never clobbers them or interferes with the invite /welcome
--     routing (which keys off profile absence).
--
--     New self-signups get the default role: can_comment = true (may comment
--     and tag), can_inspect = false (must request inspection rights). A unique
--     username is derived from metadata/email and de-duplicated with a numeric
--     suffix. SECURITY DEFINER so it can write user_profiles regardless of the
--     (as yet unconfirmed) caller.
DROP FUNCTION IF EXISTS public.handle_new_user CASCADE;

CREATE OR REPLACE FUNCTION public.handle_new_user() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_base text;
    v_username text;
    v_full_name text;
    v_suffix integer := 0;
BEGIN
    -- Only handle genuine self-service signups.
    IF NEW.raw_user_meta_data->>'self_signup' IS DISTINCT FROM 'true' THEN
        RETURN NEW;
    END IF;

    -- Derive a username candidate from metadata or the email local-part, then
    -- coerce it to satisfy user_profiles_username_check
    -- (^[a-z0-9][a-z0-9._-]{0,38}[a-z0-9]$).
    v_base := lower(coalesce(
        nullif(NEW.raw_user_meta_data->>'username', ''),
        split_part(NEW.email, '@', 1)
    ));
    v_base := regexp_replace(v_base, '[^a-z0-9._-]', '', 'g');
    v_base := regexp_replace(v_base, '^[._-]+', '');
    v_base := regexp_replace(v_base, '[._-]+$', '');
    IF length(v_base) < 2 THEN
        v_base := 'user' || v_base;
    END IF;
    v_base := left(v_base, 38);
    v_base := regexp_replace(v_base, '[._-]+$', '');

    v_full_name := coalesce(nullif(NEW.raw_user_meta_data->>'full_name', ''), v_base);

    -- De-duplicate with a numeric suffix if needed.
    v_username := v_base;
    WHILE EXISTS (SELECT 1 FROM public.user_profiles WHERE username = v_username) LOOP
        v_suffix := v_suffix + 1;
        v_username := left(v_base, 39 - length(v_suffix::text)) || v_suffix::text;
    END LOOP;

    INSERT INTO public.user_profiles (
        user_id, username, full_name,
        is_group_account, can_comment, can_inspect, is_admin
    )
    VALUES (
        NEW.id, v_username, v_full_name,
        false, true, false, false
    )
    ON CONFLICT (user_id) DO NOTHING;

    RETURN NEW;
END;
$$;


-- 6. log_list_membership_change
--    Logs additions and removals from object lists into list_audit_log.
--    The acting user is auth.uid() for a session. list_members_edit (the API
--    path) runs as the service role, where auth.uid() is NULL, and names the
--    user in campfire.list_actor for its transaction instead. A session's own
--    identity always wins, so the setting cannot reattribute a portal edit.
--    Deleting a list removes its members by cascade, after the list row is
--    gone. Its log goes with it, so those removals are not logged (a row for a
--    missing list would fail the foreign key, and the delete with it); the
--    objects are still bumped, which is how a mirror learns they lost the tag.
DROP FUNCTION IF EXISTS public.log_list_membership_change CASCADE;

CREATE OR REPLACE FUNCTION public.log_list_membership_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
AS $$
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
        SELECT OLD.list_id, OLD.object_id, v_user_id, 'remove', OLD.ra, OLD.dec
        WHERE EXISTS (SELECT 1 FROM object_lists WHERE id = OLD.list_id);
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
$$;


-- 7. log_list_member_relink
--    A coordinate-only member (object_id NULL, left by an objects rebuild that
--    lost the match) keeps its position on the list. Tagging the object at
--    that position re-links the row. That is an UPDATE, which the INSERT /
--    DELETE triggers above never see, but for the user it is an 'add' like
--    any other: it gets the same audit row and the same objects.updated_at
--    bump (without the bump no mirror learns of the membership on an
--    incremental sync).
--
--    Only a session's own re-link is a user action:
--      * relink_list_members_for_field (the objects rebuild) re-links in bulk
--        by cross-match. Nobody tagged anything, so it is not audited. It runs
--        in the deploying admin's session by default, so auth.uid() cannot
--        tell it apart: it sets campfire.system_relink around its UPDATE.
--        Any other bulk re-link must do the same.
--      * with no session (service role) there is no user to name; a
--        service-role writer acting for a user keeps its own audit.
DROP FUNCTION IF EXISTS public.log_list_member_relink CASCADE;

CREATE OR REPLACE FUNCTION public.log_list_member_relink() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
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
$$;


-- 8. bump_list_members
--    /sync/objects carries an object's tags: the slugs of the lists its reader
--    can see. A new slug, a list going private or public, and a share of a
--    private list change them on every member without touching a member row,
--    so the members are bumped here, or no incremental sync would return them.
--    A share of a public list shows it to nobody new. Nor does one that goes
--    with its list, whose members the cascade has already bumped.
DROP FUNCTION IF EXISTS public.bump_list_members CASCADE;

CREATE OR REPLACE FUNCTION public.bump_list_members() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_list_id integer;
BEGIN
    IF TG_TABLE_NAME = 'object_lists' THEN
        v_list_id := NEW.id;
    ELSE
        SELECT id INTO v_list_id FROM object_lists
        WHERE id = CASE WHEN TG_OP = 'DELETE' THEN OLD.list_id ELSE NEW.list_id END
          AND visibility = 'private';
    END IF;

    UPDATE objects SET updated_at = NOW()
    WHERE object_id IN (SELECT object_id FROM object_list_members WHERE list_id = v_list_id);

    RETURN NULL;
END;
$$;


-- ============================================================
-- TRIGGERS
-- ============================================================

-- Phase D: drop the old targets-side log/aggregate triggers. Inspection
-- state has moved to objects; targets are stateless provenance now.
DROP TRIGGER IF EXISTS track_flag_changes ON public.targets;
DROP TRIGGER IF EXISTS update_object_best_redshift_trigger ON public.targets;
DROP FUNCTION IF EXISTS public.log_flag_changes CASCADE;
DROP FUNCTION IF EXISTS public.update_object_best_redshift CASCADE;

DROP TRIGGER IF EXISTS update_max_snr_trigger ON public.spectra;
DROP TRIGGER IF EXISTS update_max_exposure_time_trigger ON public.spectra;


-- Object inspection: BEFORE UPDATE so version bump and updated_at land in
-- the same row write. Two triggers because PostgreSQL fires triggers in
-- alphabetical order — `bump_object_version` should run first to set
-- NEW.version, then `track_object_inspection` records the change and bumps
-- updated_at.
DROP TRIGGER IF EXISTS bump_object_version_trigger ON public.objects;
CREATE TRIGGER bump_object_version_trigger
  BEFORE UPDATE OF redshift_inspected, redshift_quality ON public.objects
  FOR EACH ROW EXECUTE FUNCTION public.bump_object_version();

DROP TRIGGER IF EXISTS track_object_inspection_trigger ON public.objects;
CREATE TRIGGER track_object_inspection_trigger
  BEFORE UPDATE OF redshift_quality, redshift_inspected ON public.objects
  FOR EACH ROW EXECUTE FUNCTION public.log_object_inspection_changes();

-- Belt-and-suspenders: the `update_objects_by_access` RLS policy has no
-- WITH CHECK clause, so this trigger enforces the column scope at the
-- row level. Must run AFTER bump_object_version so the version bump
-- from the legitimate inspection write isn't misclassified as a
-- forbidden aggregate change.
DROP TRIGGER IF EXISTS enforce_object_user_update_scope_trigger ON public.objects;
CREATE TRIGGER enforce_object_user_update_scope_trigger
  BEFORE UPDATE ON public.objects
  FOR EACH ROW EXECUTE FUNCTION public.enforce_object_user_update_scope();

-- Pin the displayed redshift at sign-off time. Scoped to inspector-driven
-- columns so reconcile-driven redshift_auto updates don't fire it. Fires
-- alphabetically after enforce_object_user_update_scope so any auto-pinning
-- it does is invisible to the column-scope check (which has already passed).
DROP TRIGGER IF EXISTS pin_redshift_on_signoff_trigger ON public.objects;
CREATE TRIGGER pin_redshift_on_signoff_trigger
  BEFORE INSERT OR UPDATE OF redshift_inspected, redshift_quality ON public.objects
  FOR EACH ROW EXECUTE FUNCTION public.pin_redshift_on_signoff();

DROP TRIGGER IF EXISTS stamp_inspector_trigger ON public.objects;
CREATE TRIGGER stamp_inspector_trigger
  BEFORE INSERT OR UPDATE ON public.objects
  FOR EACH ROW EXECUTE FUNCTION public.stamp_inspector();

-- ---------------------------------------------------------------------------
-- Needs-review
-- ---------------------------------------------------------------------------
-- stamp_reviewed_spectra: at every sign-off (any UPDATE that moves
-- last_inspected_at: the inspect route, "mark as reviewed", admin SQL) record
-- the published member spectrum ids the inspector saw and clear the badge.
-- The database computes the set so no client can write a stale one; the
-- column is not in enforce_object_user_update_scope's list. The trigger is
-- SECURITY DEFINER (it writes a column the user may not), so it narrows the
-- members itself to the programs the signing-off user can access: the set is
-- what that inspector could see, never a proprietary spectrum they could not.
-- A sign-off that leaves members out leaves the object badged for review
-- (recompute_needs_review compares the set with the published members).
DROP FUNCTION IF EXISTS public.stamp_reviewed_spectra CASCADE;

CREATE OR REPLACE FUNCTION public.stamp_reviewed_spectra() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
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
$$;

DROP TRIGGER IF EXISTS stamp_reviewed_spectra_trigger ON public.objects;
CREATE TRIGGER stamp_reviewed_spectra_trigger
  BEFORE UPDATE OF last_inspected_at ON public.objects
  FOR EACH ROW EXECUTE FUNCTION public.stamp_reviewed_spectra();

-- recompute_needs_review_*: statement-level AFTER triggers that hand the
-- touched objects to recompute_needs_review(). Postgres does not allow a
-- column list (UPDATE OF ...) on a trigger with transition tables, so each
-- UPDATE trigger fires on every statement and the function itself narrows to
-- the rows whose relevant columns changed (old vs new joined on the row's key); a
-- statement that touched none of them costs one small join and no recompute.
-- One function per table reads the transition tables its events declare (a
-- transition table the firing event did not declare must not be referenced,
-- hence the TG_OP branches). The recompute's own UPDATE changes only
-- needs_review / updated_at, so the objects trigger it re-fires narrows to
-- nothing and the chain stops there.
DROP FUNCTION IF EXISTS public.recompute_needs_review_from_spectra CASCADE;

CREATE OR REPLACE FUNCTION public.recompute_needs_review_from_spectra() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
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
        -- A publication flip or a re-targeting changes an object's published
        -- member set. A new science hash, or the mark itself, matters on a
        -- spectrum marked do-not-use only.
        v_ids := COALESCE(ARRAY(
            SELECT DISTINCT t.object_id
            FROM old_rows o
            JOIN new_rows n ON n.spectrum_id = o.spectrum_id
            JOIN targets t ON t.target_name IN (o.target_name, n.target_name)
            WHERE t.object_id IS NOT NULL
              AND (o.deploy_status IS DISTINCT FROM n.deploy_status
                   OR o.target_name IS DISTINCT FROM n.target_name
                   OR ((o.do_not_use OR n.do_not_use)
                       AND (o.do_not_use, o.do_not_use_hash, o.science_hash)
                           IS DISTINCT FROM (n.do_not_use, n.do_not_use_hash, n.science_hash)))), '{}'::integer[]);
    END IF;
    PERFORM public.recompute_needs_review(v_ids);
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS recompute_needs_review_spectra_insert ON public.spectra;
CREATE TRIGGER recompute_needs_review_spectra_insert
  AFTER INSERT ON public.spectra REFERENCING NEW TABLE AS new_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.recompute_needs_review_from_spectra();

DROP TRIGGER IF EXISTS recompute_needs_review_spectra_update ON public.spectra;
CREATE TRIGGER recompute_needs_review_spectra_update
  AFTER UPDATE ON public.spectra
  REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.recompute_needs_review_from_spectra();

DROP TRIGGER IF EXISTS recompute_needs_review_spectra_delete ON public.spectra;
CREATE TRIGGER recompute_needs_review_spectra_delete
  AFTER DELETE ON public.spectra REFERENCING OLD TABLE AS old_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.recompute_needs_review_from_spectra();

DROP FUNCTION IF EXISTS public.recompute_needs_review_from_targets CASCADE;

CREATE OR REPLACE FUNCTION public.recompute_needs_review_from_targets() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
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
$$;

DROP TRIGGER IF EXISTS recompute_needs_review_targets_update ON public.targets;
CREATE TRIGGER recompute_needs_review_targets_update
  AFTER UPDATE ON public.targets
  REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.recompute_needs_review_from_targets();

DROP TRIGGER IF EXISTS recompute_needs_review_targets_delete ON public.targets;
CREATE TRIGGER recompute_needs_review_targets_delete
  AFTER DELETE ON public.targets REFERENCING OLD TABLE AS old_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.recompute_needs_review_from_targets();

DROP FUNCTION IF EXISTS public.recompute_needs_review_from_objects CASCADE;

CREATE OR REPLACE FUNCTION public.recompute_needs_review_from_objects() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_signed integer[];
BEGIN
    -- A sign-off confirms the marks on the object's spectra as they are now:
    -- those the user can see, like the reviewed set (stamp_reviewed_spectra).
    v_signed := ARRAY(SELECT n.object_id FROM old_rows o JOIN new_rows n ON n.object_id = o.object_id
                      WHERE n.last_inspected_at IS NOT NULL
                        AND n.last_inspected_at IS DISTINCT FROM o.last_inspected_at);
    IF cardinality(v_signed) > 0 THEN
        UPDATE spectra s SET do_not_use_hash = s.science_hash
        WHERE s.target_name IN (SELECT t.target_name FROM targets t WHERE t.object_id = ANY (v_signed))
          AND s.do_not_use AND s.deploy_status = 'published'
          AND s.do_not_use_hash IS DISTINCT FROM s.science_hash
          AND (auth.uid() IS NULL OR s.program_slug = ANY (public.accessible_program_slugs()));
    END IF;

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
$$;

DROP TRIGGER IF EXISTS recompute_needs_review_objects_update ON public.objects;
CREATE TRIGGER recompute_needs_review_objects_update
  AFTER UPDATE ON public.objects
  REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.recompute_needs_review_from_objects();


-- ---------------------------------------------------------------------------
-- Per-program object aggregates (object_program_aggregates)
-- ---------------------------------------------------------------------------
-- Statement-level AFTER triggers, the needs-review pattern above: each hands
-- the objects a statement touched to refresh_object_program_aggregates (a
-- member changed) or refresh_object_aggregate_mismatches (only the stored
-- columns changed), narrowing UPDATEs to the rows whose relevant columns
-- moved. The refreshes write only their own tables, so nothing re-fires.
DROP FUNCTION IF EXISTS public.refresh_object_program_aggregates_from_targets CASCADE;

CREATE OR REPLACE FUNCTION public.refresh_object_program_aggregates_from_targets() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_ids integer[] := '{}';
BEGIN
    IF TG_OP = 'INSERT' THEN
        v_ids := ARRAY(SELECT DISTINCT n.object_id FROM new_rows n WHERE n.object_id IS NOT NULL);
    ELSIF TG_OP = 'DELETE' THEN
        v_ids := ARRAY(SELECT DISTINCT o.object_id FROM old_rows o WHERE o.object_id IS NOT NULL);
    ELSE
        -- what a target contributes: its object, program, observation, name
        -- (the spectra key) and whether it counts as published. The rows
        -- whose old and new versions differ in those, both versions (so the
        -- losing and the receiving object), as a set difference: hashed,
        -- where joining the two transition tables (no statistics) is planned
        -- as a nested loop that grows with the square of the statement.
        v_ids := ARRAY(
            SELECT DISTINCT x.object_id
            FROM ((SELECT target_id, object_id, program_slug, observation, target_name, has_published_spectrum FROM new_rows
                   EXCEPT
                   SELECT target_id, object_id, program_slug, observation, target_name, has_published_spectrum FROM old_rows)
                  UNION ALL
                  (SELECT target_id, object_id, program_slug, observation, target_name, has_published_spectrum FROM old_rows
                   EXCEPT
                   SELECT target_id, object_id, program_slug, observation, target_name, has_published_spectrum FROM new_rows)) AS x
            WHERE x.object_id IS NOT NULL);
        -- targets given an object (from none or another): wait for, then
        -- block, the spectrum writes of those targets (their trigger read
        -- the old object, or none), so the refresh below sees them
        -- (lock_object_aggregate_targets; the assigning RPCs took these
        -- already, before any write)
        PERFORM public.lock_object_aggregate_targets(ARRAY(
            SELECT x.target_name
            FROM (SELECT target_id, target_name, object_id FROM new_rows WHERE object_id IS NOT NULL
                  EXCEPT
                  SELECT target_id, target_name, object_id FROM old_rows) AS x), false);
    END IF;
    PERFORM public.refresh_object_program_aggregates(v_ids);
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS refresh_object_program_aggregates_targets_insert ON public.targets;
CREATE TRIGGER refresh_object_program_aggregates_targets_insert
  AFTER INSERT ON public.targets REFERENCING NEW TABLE AS new_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.refresh_object_program_aggregates_from_targets();

DROP TRIGGER IF EXISTS refresh_object_program_aggregates_targets_update ON public.targets;
CREATE TRIGGER refresh_object_program_aggregates_targets_update
  AFTER UPDATE ON public.targets
  REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.refresh_object_program_aggregates_from_targets();

DROP TRIGGER IF EXISTS refresh_object_program_aggregates_targets_delete ON public.targets;
CREATE TRIGGER refresh_object_program_aggregates_targets_delete
  AFTER DELETE ON public.targets REFERENCING OLD TABLE AS old_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.refresh_object_program_aggregates_from_targets();

DROP FUNCTION IF EXISTS public.refresh_object_program_aggregates_from_spectra CASCADE;

CREATE OR REPLACE FUNCTION public.refresh_object_program_aggregates_from_spectra() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_names text[] := '{}';
    v_ids integer[] := '{}';
BEGIN
    IF TG_OP = 'INSERT' THEN
        v_names := ARRAY(SELECT DISTINCT n.target_name FROM new_rows n);
    ELSIF TG_OP = 'DELETE' THEN
        v_names := ARRAY(SELECT DISTINCT o.target_name FROM old_rows o);
    ELSE
        -- what a spectrum contributes: its target, publication state,
        -- grating, S/N and exposure time; both versions of a changed row, as
        -- a set difference (see the targets trigger above)
        v_names := ARRAY(
            SELECT DISTINCT x.target_name
            FROM ((SELECT spectrum_id, target_name, deploy_status, grating, signal_to_noise, exposure_time FROM new_rows
                   EXCEPT
                   SELECT spectrum_id, target_name, deploy_status, grating, signal_to_noise, exposure_time FROM old_rows)
                  UNION ALL
                  (SELECT spectrum_id, target_name, deploy_status, grating, signal_to_noise, exposure_time FROM old_rows
                   EXCEPT
                   SELECT spectrum_id, target_name, deploy_status, grating, signal_to_noise, exposure_time FROM new_rows)) AS x);
    END IF;
    -- The objects of those targets, read once the target locks are held (a
    -- statement of its own, so the read sees every assignment of them that
    -- committed first; one still to come waits for this transaction, then
    -- refreshes with its spectra): lock_object_aggregate_targets. The
    -- object locks are then taken once, in ascending order, by the refresh.
    PERFORM public.lock_object_aggregate_targets(v_names, true);
    v_ids := ARRAY(
        SELECT DISTINCT t.object_id FROM unnest(v_names) AS n(target_name)
        JOIN targets t ON t.target_name = n.target_name
        WHERE t.object_id IS NOT NULL);
    PERFORM public.refresh_object_program_aggregates(v_ids);
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS refresh_object_program_aggregates_spectra_insert ON public.spectra;
CREATE TRIGGER refresh_object_program_aggregates_spectra_insert
  AFTER INSERT ON public.spectra REFERENCING NEW TABLE AS new_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.refresh_object_program_aggregates_from_spectra();

DROP TRIGGER IF EXISTS refresh_object_program_aggregates_spectra_update ON public.spectra;
CREATE TRIGGER refresh_object_program_aggregates_spectra_update
  AFTER UPDATE ON public.spectra
  REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.refresh_object_program_aggregates_from_spectra();

DROP TRIGGER IF EXISTS refresh_object_program_aggregates_spectra_delete ON public.spectra;
CREATE TRIGGER refresh_object_program_aggregates_spectra_delete
  AFTER DELETE ON public.spectra REFERENCING OLD TABLE AS old_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.refresh_object_program_aggregates_from_spectra();

-- The stored side of the fast path: an INSERT, or an UPDATE of a stored
-- aggregate column (or object_name, which leads search_text), re-decides the
-- object's mismatch rows. A deleted object's rows go with it (ON DELETE
-- CASCADE).
DROP FUNCTION IF EXISTS public.refresh_object_aggregate_mismatches_from_objects CASCADE;

CREATE OR REPLACE FUNCTION public.refresh_object_aggregate_mismatches_from_objects() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM public.refresh_object_aggregate_mismatches(ARRAY(SELECT n.object_id FROM new_rows n));
    ELSE
        -- the rows whose new version differs in those columns, as a set
        -- difference (see the targets trigger above)
        PERFORM public.refresh_object_aggregate_mismatches(ARRAY(
            SELECT x.object_id
            FROM (SELECT object_id, programs, gratings, observations, n_targets, n_spectra,
                         max_snr, max_exposure_time, search_text, object_name FROM new_rows
                  EXCEPT
                  SELECT object_id, programs, gratings, observations, n_targets, n_spectra,
                         max_snr, max_exposure_time, search_text, object_name FROM old_rows) AS x));
    END IF;
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS refresh_object_aggregate_mismatches_objects_insert ON public.objects;
CREATE TRIGGER refresh_object_aggregate_mismatches_objects_insert
  AFTER INSERT ON public.objects REFERENCING NEW TABLE AS new_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.refresh_object_aggregate_mismatches_from_objects();

DROP TRIGGER IF EXISTS refresh_object_aggregate_mismatches_objects_update ON public.objects;
CREATE TRIGGER refresh_object_aggregate_mismatches_objects_update
  AFTER UPDATE ON public.objects
  REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.refresh_object_aggregate_mismatches_from_objects();


-- The do-not-use mark
DROP TRIGGER IF EXISTS track_spectrum_mark_changes ON public.spectra;
CREATE TRIGGER track_spectrum_mark_changes
  AFTER UPDATE OF do_not_use ON public.spectra
  FOR EACH ROW EXECUTE FUNCTION public.log_spectrum_mark_changes();

DROP TRIGGER IF EXISTS stamp_do_not_use_trigger ON public.spectra;
CREATE TRIGGER stamp_do_not_use_trigger
  BEFORE INSERT OR UPDATE OF do_not_use, do_not_use_note ON public.spectra
  FOR EACH ROW EXECUTE FUNCTION public.stamp_do_not_use();

DROP TRIGGER IF EXISTS set_spectrum_exposure_flags_trigger ON public.spectra;
CREATE TRIGGER set_spectrum_exposure_flags_trigger
  BEFORE INSERT OR UPDATE OF exposures, has_stuck_shutter, has_bkg_override ON public.spectra
  FOR EACH ROW EXECUTE FUNCTION public.set_spectrum_exposure_flags();


-- Keep spectra.updated_at fresh only when user-visible columns change, so
-- incremental sync (get_spectra_for_sync p_updated_since) doesn't force a
-- full re-sync on every pipeline provenance touch (crds_context bumps,
-- cfpipe_version bumps, etc.).  Scope matches what clients actually
-- need to re-fetch for: flags, redshift, SNR, thumbnails, file identity.
-- A real re-reduction also changes file_hash, so refreshed provenance rides
-- along on the next incremental sync without a provenance-only bump.
-- line_fits.updated_at: any UPDATE (a re-fit replaces the whole row)
-- must advance updated_at so get_line_fits_for_sync's incremental cursor sees it.
-- Reuses bump_spectra_updated_at (it only sets NEW.updated_at = NOW()).
DROP TRIGGER IF EXISTS bump_line_fits_updated_at_trigger ON public.line_fits;
CREATE TRIGGER bump_line_fits_updated_at_trigger
  BEFORE UPDATE ON public.line_fits
  FOR EACH ROW EXECUTE FUNCTION public.bump_spectra_updated_at();

-- lines / photometry rows carry their object link, copied from the parent on
-- insert and whenever the parent key or the link itself is written (phase 2c;
-- the row-level counterpart of the relink statement triggers below).
DROP TRIGGER IF EXISTS sync_line_object_trigger ON public.lines;
CREATE TRIGGER sync_line_object_trigger
  BEFORE INSERT OR UPDATE OF spectrum_id, object_id ON public.lines
  FOR EACH ROW EXECUTE FUNCTION public.sync_line_object();

DROP TRIGGER IF EXISTS sync_photometry_object_trigger ON public.photometry;
CREATE TRIGGER sync_photometry_object_trigger
  BEFORE INSERT OR UPDATE OF match_id, object_id ON public.photometry
  FOR EACH ROW EXECUTE FUNCTION public.sync_photometry_object();

DROP TRIGGER IF EXISTS bump_spectra_updated_at_trigger ON public.spectra;
CREATE TRIGGER bump_spectra_updated_at_trigger
  BEFORE UPDATE OF
    do_not_use,
    -- Coverage and exposures: written by deploy and the backfill.
    wave_min,
    wave_max,
    gap_min,
    gap_max,
    extraction,
    exposures,
    redshift_auto,
    signal_to_noise,
    thumbnail_svg_fnu,
    thumbnail_svg_flambda,
    fits_path,
    file_hash,
    -- Science-content hash (P0b, decision D-P0-1): the backfill and every
    -- deploy write it; `campfire identify` reads it from the local mirror, so a
    -- change must enter the incremental delta.
    science_hash,
    -- zfit scalars on the row (perf T2-D2, #508): written by deploy and the
    -- backfill; a sync client showing the fit summary must see them change.
    chi2_min,
    confidence,
    -- Publication state: a publish must enter a non-admin client's incremental
    -- delta (a draft inserted before its sync cursor was otherwise never
    -- seen), and a revoke is what get_spectra_for_sync tombstones.
    deploy_status,
    -- The NIRSpec filter (#683): the backfill of rows that predate the column
    -- must reach every sync mirror.
    filter
  ON public.spectra
  FOR EACH ROW EXECUTE FUNCTION public.bump_spectra_updated_at();

-- spectra.filter (#683): deploy writes it from the summary; any write that
-- leaves it NULL (an older summary without the column, a fixture) takes it
-- from the file name (or the grating's only filter), and so does an update that moves fits_path without
-- changing the filter (a redeploy from an older summary, an admin edit of
-- fits_path), so the column never lags fits_path. A filter the writer changes
-- is kept.
CREATE OR REPLACE FUNCTION public.set_spectrum_filter() RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $$
DECLARE
    v_parsed text;
BEGIN
    IF NEW.filter IS NULL THEN
        -- the file name, else the one filter the grating can take (PRISM
        -- only with CLEAR, G235M/H only with F170LP, G395M/H only with
        -- F290LP); G140M/H take F070LP or F100LP, so they stay NULL and the
        -- write fails NOT NULL rather than guess
        NEW.filter := COALESCE(
            public.spectrum_filter_from_path(NEW.fits_path),
            CASE upper(NEW.grating)
                WHEN 'PRISM' THEN 'CLEAR'
                WHEN 'G235M' THEN 'F170LP' WHEN 'G235H' THEN 'F170LP'
                WHEN 'G395M' THEN 'F290LP' WHEN 'G395H' THEN 'F290LP'
            END);
    ELSIF TG_OP = 'UPDATE'
          AND NEW.fits_path IS DISTINCT FROM OLD.fits_path
          AND NEW.filter IS NOT DISTINCT FROM OLD.filter THEN
        v_parsed := public.spectrum_filter_from_path(NEW.fits_path);
        IF v_parsed IS NOT NULL THEN
            NEW.filter := v_parsed;
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS set_spectrum_filter_trigger ON public.spectra;
CREATE TRIGGER set_spectrum_filter_trigger
  BEFORE INSERT OR UPDATE OF fits_path, filter ON public.spectra
  FOR EACH ROW EXECUTE FUNCTION public.set_spectrum_filter();

-- Belt-and-suspenders for update_spectra_mark_by_access — restricts non-admin
-- writes to the do-not-use mark. See enforce_spectra_user_update_scope.
DROP TRIGGER IF EXISTS enforce_spectra_user_update_scope_trigger ON public.spectra;
CREATE TRIGGER enforce_spectra_user_update_scope_trigger
  BEFORE UPDATE ON public.spectra
  FOR EACH ROW EXECUTE FUNCTION public.enforce_spectra_user_update_scope();


-- Row-local RLS scope columns (perf T2-A, #504). See section 5d above.
-- spectra.program_slug / observation follow the parent target ...
DROP TRIGGER IF EXISTS sync_spectra_target_scope_trigger ON public.spectra;
CREATE TRIGGER sync_spectra_target_scope_trigger
  BEFORE INSERT OR UPDATE OF target_name, program_slug, observation ON public.spectra
  FOR EACH ROW EXECUTE FUNCTION public.sync_spectra_target_scope();

-- ... and cascade when the target itself moves (never in practice; keeps the
-- invariant structural rather than procedural).
DROP TRIGGER IF EXISTS propagate_target_scope_to_spectra_trigger ON public.targets;
CREATE TRIGGER propagate_target_scope_to_spectra_trigger
  AFTER UPDATE OF program_slug, observation ON public.targets
  FOR EACH ROW
  WHEN (OLD.program_slug IS DISTINCT FROM NEW.program_slug
        OR OLD.observation IS DISTINCT FROM NEW.observation)
  EXECUTE FUNCTION public.propagate_target_scope_to_spectra();

-- line_fits.program_slug / observation follow the parent spectrum (#730) ...
DROP TRIGGER IF EXISTS sync_line_fit_spectrum_scope_trigger ON public.line_fits;
CREATE TRIGGER sync_line_fit_spectrum_scope_trigger
  BEFORE INSERT OR UPDATE OF spectrum_id, program_slug, observation ON public.line_fits
  FOR EACH ROW EXECUTE FUNCTION public.sync_line_fit_spectrum_scope();

-- ... and cascade when the spectrum's scope moves: cascaded from the target
-- by propagate_target_scope_to_spectra, or the spectrum moved to another
-- target. target_name is in the event list because a column-specific trigger
-- fires on the UPDATE's SET list only, and a `SET target_name` move changes
-- program_slug / observation inside sync_spectra_target_scope, which an
-- `UPDATE OF program_slug, observation` trigger never sees.
DROP TRIGGER IF EXISTS propagate_spectrum_scope_to_line_fits_trigger ON public.spectra;
CREATE TRIGGER propagate_spectrum_scope_to_line_fits_trigger
  AFTER UPDATE OF target_name, program_slug, observation ON public.spectra
  FOR EACH ROW
  WHEN (OLD.program_slug IS DISTINCT FROM NEW.program_slug
        OR OLD.observation IS DISTINCT FROM NEW.observation)
  EXECUTE FUNCTION public.propagate_spectrum_scope_to_line_fits();

-- shutters.has_published_spectrum follows the target on insert ...
DROP TRIGGER IF EXISTS sync_shutter_publication_trigger ON public.shutters;
CREATE TRIGGER sync_shutter_publication_trigger
  BEFORE INSERT OR UPDATE OF target_name, has_published_spectrum ON public.shutters
  FOR EACH ROW EXECUTE FUNCTION public.sync_shutter_publication();

-- ... and whenever recompute_has_published_spectrum flips the target
-- (publish / revoke / recover / reconcile).
DROP TRIGGER IF EXISTS propagate_target_publication_to_shutters_trigger ON public.targets;
CREATE TRIGGER propagate_target_publication_to_shutters_trigger
  AFTER UPDATE OF has_published_spectrum ON public.targets
  FOR EACH ROW
  WHEN (OLD.has_published_spectrum IS DISTINCT FROM NEW.has_published_spectrum)
  EXECUTE FUNCTION public.propagate_target_publication_to_shutters();

-- pointings rows follow observations.pointings. An unchanged value rewrites
-- nothing, so a repeated deploy keeps the rows as they are.
DROP TRIGGER IF EXISTS sync_observation_pointings_insert ON public.observations;
CREATE TRIGGER sync_observation_pointings_insert
  AFTER INSERT ON public.observations
  FOR EACH ROW
  WHEN (NEW.pointings IS NOT NULL)
  EXECUTE FUNCTION public.sync_observation_pointings();

DROP TRIGGER IF EXISTS sync_observation_pointings_update ON public.observations;
CREATE TRIGGER sync_observation_pointings_update
  AFTER UPDATE OF pointings ON public.observations
  FOR EACH ROW
  WHEN (OLD.pointings IS DISTINCT FROM NEW.pointings)
  EXECUTE FUNCTION public.sync_observation_pointings();


-- List membership audit (unchanged from pre-Phase-D)
DROP TRIGGER IF EXISTS track_list_member_insert ON public.object_list_members;
CREATE TRIGGER track_list_member_insert
  AFTER INSERT ON public.object_list_members
  FOR EACH ROW EXECUTE FUNCTION public.log_list_membership_change();

DROP TRIGGER IF EXISTS track_list_member_delete ON public.object_list_members;
CREATE TRIGGER track_list_member_delete
  AFTER DELETE ON public.object_list_members
  FOR EACH ROW EXECUTE FUNCTION public.log_list_membership_change();

-- A coordinate-only member re-linked to an object (see log_list_member_relink).
-- A row moved from one object to another (a merge) or unlinked (ON DELETE SET
-- NULL) is not an 'add' and does not fire it.
DROP TRIGGER IF EXISTS track_list_member_relink ON public.object_list_members;
CREATE TRIGGER track_list_member_relink
  AFTER UPDATE OF object_id ON public.object_list_members
  FOR EACH ROW
  WHEN (OLD.object_id IS NULL AND NEW.object_id IS NOT NULL)
  EXECUTE FUNCTION public.log_list_member_relink();

-- What changes the tags a reader sees on every member (see bump_list_members).
DROP TRIGGER IF EXISTS bump_list_members_list ON public.object_lists;
CREATE TRIGGER bump_list_members_list
  AFTER UPDATE OF slug, visibility ON public.object_lists
  FOR EACH ROW
  WHEN (OLD.slug IS DISTINCT FROM NEW.slug
        OR (OLD.visibility = 'private') IS DISTINCT FROM (NEW.visibility = 'private'))
  EXECUTE FUNCTION public.bump_list_members();

DROP TRIGGER IF EXISTS bump_list_members_share ON public.object_list_shares;
CREATE TRIGGER bump_list_members_share
  AFTER INSERT OR DELETE ON public.object_list_shares
  FOR EACH ROW EXECUTE FUNCTION public.bump_list_members();


-- Open self-registration: provision a default-role profile on auth.users
-- insert. Gated to self_signup signups inside the function so the admin-invite
-- and seed flows are unaffected.
DROP TRIGGER IF EXISTS on_auth_user_created ON auth.users;
CREATE TRIGGER on_auth_user_created
  AFTER INSERT ON auth.users
  FOR EACH ROW EXECUTE FUNCTION public.handle_new_user();


-- A share link's account keeps the email and password it was made with. Its
-- visitors hold an ordinary session, and /s/<token> signs each of them in with
-- the stored password, so a change through one session would close the link to
-- everyone. Nothing in the app changes them either: a link is revoked and a
-- new one made. Guard: check_share_link_scoping.sql.
CREATE OR REPLACE FUNCTION public.keep_link_account_sign_in() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM user_profiles WHERE user_id = OLD.id AND is_link_account) THEN
        RAISE EXCEPTION 'A share link''s sign-in cannot be changed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS keep_link_account_sign_in_trigger ON auth.users;
CREATE TRIGGER keep_link_account_sign_in_trigger
  BEFORE UPDATE ON auth.users
  FOR EACH ROW
  WHEN (OLD.encrypted_password IS DISTINCT FROM NEW.encrypted_password
        OR OLD.email IS DISTINCT FROM NEW.email
        OR (OLD.email_change IS DISTINCT FROM NEW.email_change AND NEW.email_change <> ''))
  EXECUTE FUNCTION public.keep_link_account_sign_in();


-- Role/privilege columns on user_profiles are admin-set only. RLS's
-- self_update_profile is row-level (user_id = auth.uid()) and cannot withhold
-- columns, and `authenticated` holds table-wide UPDATE, so without this a user
-- could escalate their own row via PostgREST (is_admin = true) -- and a share-
-- link visitor could clear is_link_account, stepping out of every
-- NOT is_link_account() narrowing conjunct in one statement (the readonly CHECK
-- constraint accepts is_link_account = false with anything). Same
-- belt-and-suspenders shape as enforce_object_user_update_scope: service-role
-- writes (auth.uid() IS NULL) and admins pass through.
DROP FUNCTION IF EXISTS public.enforce_profile_role_update_scope CASCADE;

CREATE OR REPLACE FUNCTION public.enforce_profile_role_update_scope() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
AS $$
BEGIN
    IF auth.uid() IS NULL OR public.is_admin() THEN
        RETURN NEW;
    END IF;

    IF OLD.is_admin IS DISTINCT FROM NEW.is_admin
       OR OLD.can_comment IS DISTINCT FROM NEW.can_comment
       OR OLD.can_inspect IS DISTINCT FROM NEW.can_inspect
       OR OLD.is_group_account IS DISTINCT FROM NEW.is_group_account
       OR OLD.is_link_account IS DISTINCT FROM NEW.is_link_account
       -- Depth 1 is the user's own UPDATE. Deeper is grant_makes_internal,
       -- which fires as the user when they redeem an access code.
       OR (OLD.is_internal IS DISTINCT FROM NEW.is_internal AND pg_trigger_depth() = 1) THEN
        RAISE EXCEPTION 'Only admins may change role columns on user_profiles'
            USING ERRCODE = 'insufficient_privilege';
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS enforce_profile_role_update_scope_trigger ON public.user_profiles;
CREATE TRIGGER enforce_profile_role_update_scope_trigger
  BEFORE UPDATE ON public.user_profiles
  FOR EACH ROW EXECUTE FUNCTION public.enforce_profile_role_update_scope();


-- =============================================================================
-- Program grants: proprietary programs only, and each makes its account internal
-- =============================================================================
-- A public program needs no grant, so one is never stored: an insert is
-- skipped (not refused, so a mixed list still grants the rest), and a program
-- that becomes public drops the ones it had. Granting a proprietary program
-- sets user_profiles.is_internal, which stays: neither revoking the grant nor
-- the program becoming public takes it back. Guard: check_live_internal.sql.
CREATE OR REPLACE FUNCTION public.skip_public_program_grant() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
    -- FOR SHARE: a concurrent flip to public waits, then sees this grant
    PERFORM 1 FROM programs WHERE program_slug = NEW.program_slug FOR SHARE;
    IF EXISTS (SELECT 1 FROM programs WHERE program_slug = NEW.program_slug AND is_public) THEN
        RETURN NULL;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS skip_public_program_grant_trigger ON public.user_program_access;
CREATE TRIGGER skip_public_program_grant_trigger
  BEFORE INSERT ON public.user_program_access
  FOR EACH ROW EXECUTE FUNCTION public.skip_public_program_grant();

CREATE OR REPLACE FUNCTION public.grant_makes_internal() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
    UPDATE user_profiles SET is_internal = true WHERE user_id = NEW.user_id AND NOT is_internal;
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS grant_makes_internal_trigger ON public.user_program_access;
CREATE TRIGGER grant_makes_internal_trigger
  AFTER INSERT ON public.user_program_access
  FOR EACH ROW EXECUTE FUNCTION public.grant_makes_internal();

CREATE OR REPLACE FUNCTION public.drop_public_program_grants() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
    DELETE FROM user_program_access WHERE program_slug = NEW.program_slug;
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS drop_public_program_grants_trigger ON public.programs;
CREATE TRIGGER drop_public_program_grants_trigger
  AFTER UPDATE OF is_public ON public.programs
  FOR EACH ROW WHEN (NEW.is_public IS TRUE AND OLD.is_public IS NOT TRUE)
  EXECUTE FUNCTION public.drop_public_program_grants();


-- =============================================================================
-- Inspection rights make an account internal
-- =============================================================================
-- Inspecting is work on the live catalog, so an account that may inspect may
-- read it. The flag stays when the right is taken back, as with a grant.
-- Guard: check_live_internal.sql.
CREATE OR REPLACE FUNCTION public.inspector_is_internal() RETURNS trigger
LANGUAGE plpgsql
SET search_path = public
AS $$
BEGIN
    NEW.is_internal := true;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS inspector_is_internal_trigger ON public.user_profiles;
CREATE TRIGGER inspector_is_internal_trigger
  BEFORE INSERT OR UPDATE OF can_inspect, is_internal ON public.user_profiles
  FOR EACH ROW WHEN (NEW.can_inspect IS TRUE AND NOT NEW.is_internal)
  EXECUTE FUNCTION public.inspector_is_internal();


-- =============================================================================
-- A tag is shared only with an account that can open it
-- =============================================================================
-- Tags are live data, and a share link reads none of them. A trigger, not the
-- insert policy: account_reads_live() is not the granting account's to call.
-- Guard: check_live_internal.sql.
CREATE OR REPLACE FUNCTION public.list_share_needs_reader() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
    IF NOT public.account_reads_live(NEW.user_id)
       OR EXISTS (SELECT 1 FROM user_profiles WHERE user_id = NEW.user_id AND is_link_account) THEN
        RAISE EXCEPTION 'This account cannot open tags'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS list_share_needs_reader_trigger ON public.object_list_shares;
CREATE TRIGGER list_share_needs_reader_trigger
  BEFORE INSERT OR UPDATE OF user_id ON public.object_list_shares
  FOR EACH ROW EXECUTE FUNCTION public.list_share_needs_reader();


-- =============================================================================
-- journal_sync_deletions: hard deletes from the synced tables -> sync_deletions
-- =============================================================================
-- Statement-level with a transition table, so a bulk delete (a photometry
-- supersede, `deploy remove`, a cascade from objects) journals in one INSERT.
-- TG_ARGV: (stream name, key column). SECURITY DEFINER: the deleting role may
-- be an admin session that cannot write the service-role-only journal.
CREATE OR REPLACE FUNCTION public.journal_sync_deletions() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_catalog
AS $$
BEGIN
    EXECUTE format(
        'INSERT INTO public.sync_deletions (stream, row_id) SELECT %L, %I FROM old_rows',
        TG_ARGV[0], TG_ARGV[1]);
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS journal_sync_deletions_trigger ON public.objects;
CREATE TRIGGER journal_sync_deletions_trigger
  AFTER DELETE ON public.objects REFERENCING OLD TABLE AS old_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.journal_sync_deletions('objects', 'object_id');

DROP TRIGGER IF EXISTS journal_sync_deletions_trigger ON public.spectra;
CREATE TRIGGER journal_sync_deletions_trigger
  AFTER DELETE ON public.spectra REFERENCING OLD TABLE AS old_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.journal_sync_deletions('spectra', 'spectrum_id');

DROP TRIGGER IF EXISTS journal_sync_deletions_trigger ON public.storage_objects;
CREATE TRIGGER journal_sync_deletions_trigger
  AFTER DELETE ON public.storage_objects REFERENCING OLD TABLE AS old_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.journal_sync_deletions('storage', 'id');

DROP TRIGGER IF EXISTS journal_sync_deletions_trigger ON public.catalog_matches;
CREATE TRIGGER journal_sync_deletions_trigger
  AFTER DELETE ON public.catalog_matches REFERENCING OLD TABLE AS old_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.journal_sync_deletions('photometry', 'match_id');

DROP TRIGGER IF EXISTS journal_sync_deletions_trigger ON public.line_fits;
CREATE TRIGGER journal_sync_deletions_trigger
  AFTER DELETE ON public.line_fits REFERENCING OLD TABLE AS old_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.journal_sync_deletions('line_fits', 'spectrum_id');

-- ===========================================================================
-- Privilege hardening (P-1): trigger functions are not RPC endpoints
-- Postgres grants EXECUTE to PUBLIC on every new function, and the schema's
-- default privileges used to add anon on top; both made every RPC here callable
-- with the public anon key (findings §0.2). Explicit per-function revokes keep the
-- grants to authenticated / service_role that each function declares above.
-- Generated 2026-10-11 from the catalog; add a line here for every new function.
-- ===========================================================================
REVOKE ALL ON FUNCTION public.bump_object_version() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.bump_spectra_updated_at() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.drop_public_program_grants() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.enforce_object_user_update_scope() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.enforce_profile_role_update_scope() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.enforce_spectra_user_update_scope() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.stamp_do_not_use() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.set_spectrum_exposure_flags() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.grant_makes_internal() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.inspector_is_internal() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.list_share_needs_reader() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.handle_new_user() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.keep_link_account_sign_in() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.journal_sync_deletions() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.log_list_member_relink() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.log_list_membership_change() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.log_object_inspection_changes() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.log_spectrum_mark_changes() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.skip_public_program_grant() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.pin_redshift_on_signoff() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.propagate_target_publication_to_shutters() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.sync_observation_pointings() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.propagate_target_scope_to_spectra() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.sync_photometry_object() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.sync_shutter_publication() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.sync_spectra_target_scope() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.sync_line_object() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.refresh_object_program_aggregates_from_targets() FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.refresh_object_program_aggregates_from_spectra() FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.refresh_object_aggregate_mismatches_from_objects() FROM PUBLIC, anon, authenticated;
-- GoTrue inserts auth.users as supabase_auth_admin; the trigger fires without an
-- EXECUTE check, but keep the grant explicit so the intent is readable.
GRANT EXECUTE ON FUNCTION public.handle_new_user() TO supabase_auth_admin;
GRANT EXECUTE ON FUNCTION public.keep_link_account_sign_in() TO supabase_auth_admin;

-- ---------------------------------------------------------------------------
-- protect_archive_rows (data releases, P2)
--
-- Archive rows (root = 'archive') describe write-once objects: the content-
-- addressed store is the thing a DR and a manifest point at, so the registry
-- must not be able to forget or rewrite one. The permitted changes are the
-- status transitions archived -> collecting (a collection claimed the object:
-- dr_archive_collect_begin, P4e; nothing builds on a collecting row, its
-- bytes are about to go) and archived -> collected (legacy; collected_at
-- assigned by the trigger, never by the caller); every other column is frozen
-- (whole-row comparison, so a new column is frozen by default). The only
-- DELETE is of a collecting row by dr_archive_collect_finish, which sets the
-- transaction-local campfire.archive_collect = on after the bytes are gone;
-- any other delete is refused. collect_claim (the owning run) moves with the
-- status. Live rows are untouched. Bypass (for a genuine
-- mistake) means disabling the trigger as postgres in a migration, on purpose,
-- with a note.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.protect_archive_rows() RETURNS trigger
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    IF OLD.root = 'archive' THEN
      IF OLD.status = 'collecting' AND current_setting('campfire.archive_collect', true) = 'on' THEN
        RETURN OLD;   -- dr_archive_collect_finish, after the bytes went
      END IF;
      RAISE EXCEPTION 'archive registry rows are immutable: cannot delete % (only dr_archive_collect_finish removes a collecting row)', OLD.storage_key
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN OLD;
  END IF;
  IF TG_OP = 'INSERT' THEN
    -- collected_at is assigned by the archived -> collected transition, never
    -- supplied: an archived row starts without one, a row inserted as
    -- collected (a backfill) is stamped now.
    IF NEW.root = 'archive' THEN
      NEW.collected_at := CASE WHEN NEW.status = 'collected' THEN now() ELSE NULL END;
    END IF;
    RETURN NEW;
  END IF;
  -- UPDATE
  IF OLD.root <> 'archive' AND NEW.root = 'archive' THEN
    RAISE EXCEPTION 'a live registry row cannot become an archive row (%); insert the archive row instead', OLD.storage_key
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF OLD.root = 'archive' THEN
    -- The whole row is frozen except the status transition, its timestamp and
    -- the bookkeeping updated_at (bumped by the generic trigger).
    IF (to_jsonb(NEW) - 'status' - 'collected_at' - 'updated_at' - 'collect_claim')
       IS DISTINCT FROM (to_jsonb(OLD) - 'status' - 'collected_at' - 'updated_at' - 'collect_claim')
    THEN
      RAISE EXCEPTION 'archive registry rows are immutable: % may only move archived -> collecting / collected', OLD.storage_key
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status THEN
      IF NOT (OLD.status = 'archived' AND NEW.status IN ('collecting', 'collected')) THEN
        RAISE EXCEPTION 'archive registry row % status may only move archived -> collecting / collected (got % -> %)',
          OLD.storage_key, OLD.status, NEW.status USING ERRCODE = 'integrity_constraint_violation';
      END IF;
      NEW.collected_at := CASE WHEN NEW.status = 'collected' THEN now() ELSE OLD.collected_at END;
    ELSIF NEW.collected_at IS DISTINCT FROM OLD.collected_at THEN
      RAISE EXCEPTION 'archive registry row %: collected_at follows the status transition', OLD.storage_key
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
  END IF;
  RETURN NEW;
END;
$$;
-- P-1 convention: no PUBLIC / anon execute on any function.
REVOKE ALL ON FUNCTION public.protect_archive_rows() FROM PUBLIC, anon;

DROP TRIGGER IF EXISTS protect_archive_rows_trigger ON public.storage_objects;
CREATE TRIGGER protect_archive_rows_trigger
  BEFORE INSERT OR UPDATE OR DELETE ON public.storage_objects
  FOR EACH ROW EXECUTE FUNCTION public.protect_archive_rows();


-- =============================================================================
-- is_public: planner-visible access scope (Catalog Read Model phase 1, #533)
-- =============================================================================
-- objects.is_public (any member program public), targets.is_public and
-- spectra.is_public (the row's program is public) are stored copies of a fact
-- that lives on programs, so the read policies can test a real column with
-- statistics before falling back to the opaque accessible_program_slugs()
-- array. Three triggers keep them exact: a BEFORE trigger on each table when
-- its program reference changes, and an AFTER trigger on programs when a
-- program's is_public flips (rare: `campfire config push --programs`), which
-- rewrites the rows of that program. Nothing else may write these columns:
-- the BEFORE triggers also fire on an explicit write of is_public itself and
-- recompute it, so a value supplied by any writer (PostgREST, a script, a
-- mistaken deploy) is replaced by the truth before the row lands, and the
-- update-scope enforcers reject the attempt for non-admins outright.
-- SECURITY DEFINER: the row writer (an inspector's PostgREST update, the
-- deploy's service-role upsert) need not be able to read programs.
--
-- Concurrency: the row-side triggers read programs FOR SHARE. Without it a
-- row inserted while a program is being made private could commit with the
-- flag computed from the old value (the propagation trigger cannot see an
-- uncommitted row) and stay public for good. FOR SHARE conflicts with the
-- row lock an UPDATE of programs takes, so the two paths serialize: whichever
-- starts first finishes first, and the other reads or rewrites the committed
-- state. A deploy holding object rows while a program flips holds its
-- program rows too, so in the worst case one side deadlocks and is retried;
-- a program flip is a rare admin action. python/tests/test_is_public_race.py
-- is the two-session check.
--
-- Spectra: program_slug is itself derived, by sync_spectra_target_scope
-- (BEFORE INSERT / UPDATE OF target_name, program_slug, observation), from the
-- parent target. An UPDATE OF event matches the statement's SET list, not a
-- column another BEFORE trigger rewrote, so the is_public trigger lists
-- target_name too and relies on firing AFTER the scope trigger: BEFORE ROW
-- triggers run in name order and 'sync_spectra_target_scope_trigger' sorts
-- before 'sync_spectrum_is_public_trigger'. Keep both names.

DROP FUNCTION IF EXISTS public.sync_object_is_public CASCADE;
CREATE OR REPLACE FUNCTION public.sync_object_is_public() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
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
$$;

DROP FUNCTION IF EXISTS public.sync_row_is_public CASCADE;
CREATE OR REPLACE FUNCTION public.sync_row_is_public() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
  NEW.is_public := COALESCE(
    (SELECT p.is_public FROM programs p WHERE p.program_slug = NEW.program_slug FOR SHARE),
    false);
  RETURN NEW;
END;
$$;

DROP FUNCTION IF EXISTS public.propagate_program_is_public CASCADE;
CREATE OR REPLACE FUNCTION public.propagate_program_is_public() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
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
$$;

DROP TRIGGER IF EXISTS sync_object_is_public_trigger ON public.objects;
CREATE TRIGGER sync_object_is_public_trigger
  BEFORE INSERT OR UPDATE OF programs, is_public ON public.objects
  FOR EACH ROW EXECUTE FUNCTION public.sync_object_is_public();

DROP TRIGGER IF EXISTS sync_target_is_public_trigger ON public.targets;
CREATE TRIGGER sync_target_is_public_trigger
  BEFORE INSERT OR UPDATE OF program_slug, is_public ON public.targets
  FOR EACH ROW EXECUTE FUNCTION public.sync_row_is_public();

DROP TRIGGER IF EXISTS sync_spectrum_is_public_trigger ON public.spectra;
CREATE TRIGGER sync_spectrum_is_public_trigger
  BEFORE INSERT OR UPDATE OF target_name, program_slug, is_public ON public.spectra
  FOR EACH ROW EXECUTE FUNCTION public.sync_row_is_public();

DROP TRIGGER IF EXISTS propagate_program_is_public_trigger ON public.programs;
CREATE TRIGGER propagate_program_is_public_trigger
  AFTER INSERT OR UPDATE OF is_public ON public.programs
  FOR EACH ROW EXECUTE FUNCTION public.propagate_program_is_public();


-- =============================================================================
-- Measurement rows addressable by object (Catalog Read Model phase 2a)
-- =============================================================================
-- lines.object_id and photometry.object_id are copies
-- of the object the row belongs to (targets.object_id through the spectrum;
-- catalog_matches.object_id through the cross-match), and
-- line_fits.stale_redshift is the stored value of
-- line_fit_stale_redshift(object, fit). They let the catalog filters and the
-- object page read one indexed table each instead of a three-hop join, and
-- they are exact because every path that can move them is covered:
--   * a line row is written            -> sync_line_object (BEFORE) sets object_id
--   * a band row is written            -> sync_photometry_object (BEFORE) sets object_id
--   * a fit row is written             -> compute_line_fit_stale (BEFORE) sets stale_redshift
--   * a target regroups                -> relink_lines_from_targets (lines + stale)
--   * a spectrum moves to a target     -> relink_lines_from_spectra (lines + stale)
--   * an object is inspected / bumped  -> recompute_line_fit_stale_from_objects
--   * a cross-match is re-matched      -> relink_photometry_from_matches
--   * objects are rebuilt              -> the FKs' ON DELETE SET NULL, then the
--                                         target re-point above
-- An explicit write of stale_redshift is recomputed away by the BEFORE
-- trigger; the two object_id columns are only writable by admins (the
-- tables' insert/update policies) and are rewritten by the relinks.
-- check_measurement_object_links.sql asserts each path and the catalog-wide
-- invariants.
--
-- Concurrency (the is_public pattern, Codex on #652): a fit and its lines
-- written while their object is being inspected, or while their target is
-- being regrouped or their spectrum moved, would copy the OLD object or
-- redshift; the inspection's / regroup's trigger cannot see the uncommitted
-- rows; and the copies would commit wrong for good. The rule, applied to
-- every read in this block that feeds a copy: hold FOR SHARE on the row read
-- (the spectrum, the target, the object; the destination target of a moved
-- spectrum), which conflicts with the row lock the other side's UPDATE holds,
-- so the write waits and reads the committed parent, or the parent change
-- waits and its trigger sees the new rows. The two-session checks are
-- python/tests/test_line_fit_stale_race.py (inspection; target regroup;
-- spectrum move against a regroup of its destination). A deploy refitting
-- existing fits while the same object is inspected can deadlock and is
-- retried; both are rare.

DROP FUNCTION IF EXISTS public.compute_line_fit_stale CASCADE;
CREATE OR REPLACE FUNCTION public.compute_line_fit_stale() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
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
$$;

-- Recompute stale_redshift for a set of spectra (their fits), writing only
-- rows whose value changes. Called by the statement triggers below.
DROP FUNCTION IF EXISTS public.recompute_line_fit_stale CASCADE;
CREATE OR REPLACE FUNCTION public.recompute_line_fit_stale(p_spectrum_ids integer[]) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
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
$$;

DROP FUNCTION IF EXISTS public.relink_lines_from_targets CASCADE;
CREATE OR REPLACE FUNCTION public.relink_lines_from_targets() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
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
$$;

DROP FUNCTION IF EXISTS public.relink_lines_from_spectra CASCADE;
CREATE OR REPLACE FUNCTION public.relink_lines_from_spectra() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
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
$$;

DROP FUNCTION IF EXISTS public.recompute_line_fit_stale_from_objects CASCADE;
CREATE OR REPLACE FUNCTION public.recompute_line_fit_stale_from_objects() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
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
$$;

DROP FUNCTION IF EXISTS public.relink_photometry_from_matches CASCADE;
CREATE OR REPLACE FUNCTION public.relink_photometry_from_matches() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
  UPDATE photometry b SET object_id = NEW.object_id
   WHERE b.match_id = NEW.match_id
     AND b.object_id IS DISTINCT FROM NEW.object_id;
  RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS compute_line_fit_stale_trigger ON public.line_fits;
CREATE TRIGGER compute_line_fit_stale_trigger
  BEFORE INSERT OR UPDATE ON public.line_fits
  FOR EACH ROW EXECUTE FUNCTION public.compute_line_fit_stale();

DROP TRIGGER IF EXISTS relink_lines_from_targets_trigger ON public.targets;
CREATE TRIGGER relink_lines_from_targets_trigger
  AFTER UPDATE ON public.targets
  REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.relink_lines_from_targets();

DROP TRIGGER IF EXISTS relink_lines_from_spectra_trigger ON public.spectra;
CREATE TRIGGER relink_lines_from_spectra_trigger
  AFTER UPDATE ON public.spectra
  REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.relink_lines_from_spectra();

-- Fires on every objects UPDATE (a transition table cannot be combined with
-- UPDATE OF); the function keeps only the rows whose redshift, quality or
-- version changed, which inspection and reconciliation are the writers of.
DROP TRIGGER IF EXISTS recompute_line_fit_stale_from_objects_trigger ON public.objects;
CREATE TRIGGER recompute_line_fit_stale_from_objects_trigger
  AFTER UPDATE ON public.objects
  REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows
  FOR EACH STATEMENT EXECUTE FUNCTION public.recompute_line_fit_stale_from_objects();

DROP TRIGGER IF EXISTS relink_photometry_from_matches_trigger ON public.catalog_matches;
CREATE TRIGGER relink_photometry_from_matches_trigger
  AFTER UPDATE OF object_id ON public.catalog_matches
  FOR EACH ROW EXECUTE FUNCTION public.relink_photometry_from_matches();


-- =============================================================================
-- deployments.instrument
-- =============================================================================
-- A field deployment belongs to one imaging instrument. A writer that predates
-- the column (an older client, the seed) inserts a field row without one; that
-- row is NIRCam's, as every field deployment was before the HST instruments.
-- BEFORE INSERT, so deployments_instrument_check sees the filled value.
CREATE OR REPLACE FUNCTION public.deployments_set_instrument()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = public
AS $$
BEGIN
  IF NEW.field IS NOT NULL AND NEW.instrument IS NULL THEN
    NEW.instrument := 'nircam';
  END IF;
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS deployments_set_instrument_trigger ON public.deployments;
CREATE TRIGGER deployments_set_instrument_trigger
  BEFORE INSERT ON public.deployments
  FOR EACH ROW EXECUTE FUNCTION public.deployments_set_instrument();

-- dr_releases.known_issues mirrors the release's errata (dr_errata_mirror).
DROP TRIGGER IF EXISTS dr_errata_mirror_trigger ON public.dr_errata;
CREATE TRIGGER dr_errata_mirror_trigger
  AFTER INSERT OR UPDATE OR DELETE ON public.dr_errata
  FOR EACH ROW EXECUTE FUNCTION public.dr_errata_mirror();

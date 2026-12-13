-- =============================================================================
-- The snapshot of a release (dr_snapshot_build and its dump / restore), on the
-- seed's DR-seed (two frozen proprietary programs; user@ holds both, viewer@
-- neither) -> schema snap_dr_seed.
-- =============================================================================
--   1. admin only; a spectroscopy release with frozen rows only;
--   2. build copies the eleven catalog tables without `tag` (programs,
--      observations and shutters from the rows frozen with the release,
--      never the live ones), every program's
--      rows, and derives the per-program rows and mismatches of its objects;
--      sealed: owned by campfire_release_owner, every write rejected,
--      SELECT to authenticated and service_role, nothing to anon or the
--      public SQL reader; the programs public and proprietary at the freeze
--      recorded in the registry row;
--   3. each account reads in the snapshot exactly the frozen rows the live
--      tables' read rules give it (restated here, counted as the owner of
--      the frozen tables, which are admin-only), and only when the snapshot
--      is for it: admin and a member everything, an account without the
--      proprietary programs NOTHING (no table, shutters included; the
--      three entry points answer as for no snapshot; dr_snapshot_readable,
--      what the portal asks before it offers the snapshot, false),
--      a share link nothing;
--   4. membership is decided at the request: a member added later sees their
--      program, a removed one loses it;
--   4b. snapshot_query / snapshot_summary (the portal's entry points) answer
--      as the caller: the same rows; the lists and the aggregate arrays on
--      objects are refused; never a signed-out role;
--   4d. an object's lists, counts and identifiers are the reader's: for a
--      member of one of two proprietary programs of a mixed object, the row,
--      the sort by S/N, exposure and the counts, the range filters, the
--      grating, program and observation filters, search, the cursor and
--      the neighbors all follow that member's values; a member of both and
--      an admin get the stored row; an object whose stored columns are not
--      its frozen rows' is read through them by everyone, admins included;
--      the stored columns are not selectable; the per-program rows are read
--      no further than the snapshot's targets rule, and never signed out;
--   4e. a snapshot sealed before its registry row recorded the freeze's
--      visibility is no snapshot, and its objects are refused;
--   4c. visibility is the freeze's: a program proprietary at the freeze and
--      made public since stays its members' (the rows, snapshot_query,
--      snapshot_summary, a mixed object), the snapshot stays closed to an
--      account without it, a member added since reads it, and a program
--      public at the freeze and made proprietary since stays readable by
--      every account the snapshot is for;
--   5. the dump reads every row out (admin only), and a restore from it gives
--      the same rows under the same rules; a bad dump header is refused;
--   6. a sealed snapshot is not rebuilt in place; drop removes it;
--   7. a snapshot records the freeze it was copied from, and a re-freeze of
--      its tag drops it.
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_dr_snapshot.sql
\set ON_ERROR_STOP on
BEGIN;

INSERT INTO dr_releases (tag, state, scope, field, components, version_label, published_at)
VALUES ('DR-zzz-sn-empty', 'published', 'nirspec', NULL, '["nirspec"]', 'v9.7', now()),
       ('zzz-snf-v1', 'published', 'imaging', 'zzz_snf', '["nircam/zzz_snf"]', 'v1', now());

CREATE FUNCTION pg_temp.zzz_as(p_role text, p_uid uuid, p_sql text) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE v text;
BEGIN
  PERFORM set_config('request.jwt.claims', json_build_object('sub', p_uid, 'role', p_role)::text, true);
  EXECUTE format('SET LOCAL ROLE %I', p_role);
  EXECUTE p_sql INTO v;
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  RETURN v;
EXCEPTION WHEN OTHERS THEN
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  RETURN 'ERR: ' || SQLERRM;
END $$;

CREATE FUNCTION pg_temp.zzz_try(p_sql text) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE v text;
BEGIN
  EXECUTE p_sql INTO v;
  RETURN coalesce(v, 'ok');
EXCEPTION WHEN OTHERS THEN
  RETURN 'ERR: ' || SQLERRM;
END $$;

-- What an account counts in the ten catalog tables and the file list: in
-- the snapshot (p_snapshot), or the reference. The reference is the frozen
-- rows of the release counted as the table owner under the live tables' read
-- rules (policies.sql: select_spectra_by_access and its siblings; an object
-- by the programs of its frozen spectra, evidence_programs), stated
-- here on their own and fed with what the account's session answers for
-- "not a share link", "the programs I may read" (with the programs public
-- at the freeze, dr_public_programs, never today's) and "an admin". The frozen
-- spectroscopy tables are admin-only, so no account's own read of them can
-- be the reference.
CREATE FUNCTION pg_temp.zzz_counts(p_uid uuid, p_snapshot boolean) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE
  t text; out text := ''; q text; n bigint;
  v_link boolean; v_admin boolean; v_slugs text[];
  c_spec text; c_obj text; c_match text;
BEGIN
  IF p_snapshot THEN
    FOREACH t IN ARRAY ARRAY['objects', 'targets', 'spectra', 'line_fits', 'lines', 'catalog_matches', 'photometry', 'programs', 'observations', 'shutters', 'manifest'] LOOP
      out := out || ' ' || t || '=' || pg_temp.zzz_as('authenticated', p_uid, format('SELECT count(*)::text FROM snap_dr_seed.%I', t));
    END LOOP;
    RETURN out;
  END IF;
  v_link := pg_temp.zzz_as('authenticated', p_uid, 'SELECT public.is_link_account()::text')::boolean;
  v_admin := pg_temp.zzz_as('authenticated', p_uid, 'SELECT public.is_admin()::text')::boolean;
  v_slugs := ARRAY(SELECT jsonb_array_elements_text(
    pg_temp.zzz_as('authenticated', p_uid, format('SELECT to_jsonb(public.readable_program_slugs(%L::text[]))::text',
                                                  public.dr_public_programs('DR-seed')))::jsonb));
  -- a snapshot is only for an admin or a reader of a program proprietary at
  -- the freeze: for anyone else (a share link included) the reference is
  -- nothing at all, as for "a share link"
  v_link := v_link OR NOT (v_admin OR v_slugs && ARRAY(
    SELECT DISTINCT s.program_slug FROM public.dr_spectra s WHERE s.tag = 'DR-seed'
    EXCEPT SELECT unnest(public.dr_public_programs('DR-seed'))));
  c_spec := format('(NOT %L::boolean AND s.program_slug = ANY(%L::text[]) AND (s.deploy_status = ''published'' OR %L::boolean))', v_link, v_slugs, v_admin);
  c_obj := format('(NOT %L::boolean AND o.evidence_programs && %L::text[] AND (o.has_published_spectrum OR %L::boolean))', v_link, v_slugs, v_admin);
  c_match := format('(NOT %L::boolean AND m.object_id IS NOT NULL AND EXISTS (SELECT 1 FROM public.dr_objects o WHERE o.tag = m.tag AND o.object_id = m.object_id AND %s))', v_link, c_obj);
  FOREACH t IN ARRAY ARRAY['objects', 'targets', 'spectra', 'line_fits', 'lines', 'catalog_matches', 'photometry', 'programs', 'observations', 'shutters'] LOOP
    q := CASE t
      WHEN 'objects' THEN format('SELECT count(*) FROM public.dr_objects o WHERE o.tag = ''DR-seed'' AND %s', c_obj)
      WHEN 'targets' THEN format('SELECT count(*) FROM public.dr_targets x WHERE x.tag = ''DR-seed'' AND NOT %L::boolean AND x.program_slug = ANY(%L::text[]) AND (x.has_published_spectrum OR %L::boolean)', v_link, v_slugs, v_admin)
      WHEN 'spectra' THEN format('SELECT count(*) FROM public.dr_spectra s WHERE s.tag = ''DR-seed'' AND %s', c_spec)
      WHEN 'line_fits' THEN format('SELECT count(*) FROM public.dr_line_fits f WHERE f.tag = ''DR-seed'' AND EXISTS (SELECT 1 FROM public.dr_spectra s WHERE s.tag = f.tag AND s.spectrum_id = f.spectrum_id AND %s)', c_spec)
      WHEN 'lines' THEN format('SELECT count(*) FROM public.dr_lines l WHERE l.tag = ''DR-seed'' AND EXISTS (SELECT 1 FROM public.dr_spectra s WHERE s.tag = l.tag AND s.spectrum_id = l.spectrum_id AND %s)', c_spec)
      WHEN 'catalog_matches' THEN format('SELECT count(*) FROM public.dr_catalog_matches m WHERE m.tag = ''DR-seed'' AND %s', c_match)
      WHEN 'photometry' THEN format('SELECT count(*) FROM public.dr_photometry b WHERE b.tag = ''DR-seed'' AND EXISTS (SELECT 1 FROM public.dr_catalog_matches m WHERE m.tag = b.tag AND m.match_id = b.match_id AND %s)', c_match)
      -- the live rules of programs, observations and shutters (a shutter has no program gate)
      WHEN 'programs' THEN format('SELECT count(*) FROM public.dr_programs g WHERE g.tag = ''DR-seed'' AND NOT %L::boolean AND g.program_slug = ANY(%L::text[])', v_link, v_slugs)
      WHEN 'observations' THEN format('SELECT count(*) FROM public.dr_observations ob WHERE ob.tag = ''DR-seed'' AND NOT %L::boolean AND ob.program_slug = ANY(%L::text[])', v_link, v_slugs)
      WHEN 'shutters' THEN format('SELECT count(*) FROM public.dr_shutters sh WHERE sh.tag = ''DR-seed'' AND NOT %L::boolean AND (sh.has_published_spectrum OR %L::boolean)', v_link, v_admin)
    END;
    EXECUTE q INTO n;      -- as the owner of the frozen tables
    out := out || ' ' || t || '=' || n;
  END LOOP;
  -- the file list by the same rule (dr_manifest's own policy is not limited to
  -- the accounts a snapshot is for)
  EXECUTE format('SELECT count(*) FROM public.dr_manifest m WHERE m.tag = ''DR-seed'' AND NOT %L::boolean AND (m.program_slug IS NULL OR m.program_slug = ANY(%L::text[]))', v_link, v_slugs) INTO n;
  RETURN out || ' manifest=' || n;
END $$;

-- The objects a reader reads in the snapshot, as a JSON array of ids, in the
-- order of the reader's own value of an aggregate (computed here from the
-- targets and spectra the reader reads, under their row rules), missing
-- values last and the key breaking ties, as dr_schema_query orders.
CREATE FUNCTION pg_temp.zzz_order(p_uid uuid, p_measure text, p_desc boolean) RETURNS text
LANGUAGE plpgsql AS $$
BEGIN
  RETURN pg_temp.zzz_as('authenticated', p_uid, format(
    $q$SELECT COALESCE(jsonb_agg(o.object_id ORDER BY v.m %s NULLS LAST, o.object_id), '[]')::text
       FROM snap_dr_seed.objects o
       CROSS JOIN LATERAL (SELECT %s AS m FROM snap_dr_seed.targets t LEFT JOIN snap_dr_seed.spectra s ON s.target_name = t.target_name
                           WHERE t.object_id = o.object_id) v$q$,
    CASE WHEN p_desc THEN 'DESC' ELSE 'ASC' END,
    CASE p_measure WHEN 'max_snr' THEN 'max(s.signal_to_noise)' WHEN 'max_exposure_time' THEN 'max(s.exposure_time)'
                   WHEN 'n_targets' THEN 'count(DISTINCT t.target_name)::double precision'
                   WHEN 'n_spectra' THEN 'count(s.spectrum_id)::double precision' END));
END $$;

-- every table's rows as one hash
CREATE FUNCTION pg_temp.zzz_content() RETURNS text
LANGUAGE plpgsql AS $$
DECLARE t text; h text; out text := '';
BEGIN
  FOR t IN SELECT tablename FROM pg_tables WHERE schemaname = 'snap_dr_seed' ORDER BY tablename LOOP
    EXECUTE format($q$SELECT md5(coalesce(string_agg(x::text, E'\n' ORDER BY x::text), '')) || '/' || count(*) FROM snap_dr_seed.%I x$q$, t) INTO h;
    out := out || ' ' || t || ':' || h;
  END LOOP;
  RETURN out;
END $$;

CREATE TEMP TABLE zzz_dump (name text, page int, rows jsonb);

DO $$
DECLARE
  adm uuid := (SELECT id FROM auth.users WHERE email = 'admin@campfire.dev');
  usr uuid := (SELECT id FROM auth.users WHERE email = 'user@campfire.dev');
  vwr uuid := (SELECT id FROM auth.users WHERE email = 'viewer@campfire.dev');
  lnk uuid := (SELECT user_id FROM user_profiles WHERE is_link_account ORDER BY user_id LIMIT 1);
  priv text[]; got text; t text; n int; n_priv int; before text; describe jsonb; d jsonb; pg int;
  lone_id integer; pub_slug text; pub_frozen text; mixed_id integer;
  abp_id integer; b_spec integer; pub_spec integer; ma uuid := '00000000-0000-0000-0000-00000000dd01';
  ma_row jsonb; usr_row jsonb; adm_row jsonb; stored jsonb;
  ids integer[]; ref integer[]; cur jsonb; b_obs text; i integer; trees text[]; refs text[]; expect text[];
BEGIN
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  -- the proprietary programs frozen in DR-seed that user@ holds and viewer@ does not
  SELECT array_agg(DISTINCT s.program_slug ORDER BY s.program_slug) INTO priv
  FROM dr_spectra s JOIN programs p ON p.program_slug = s.program_slug
  WHERE s.tag = 'DR-seed' AND NOT p.is_public
    AND EXISTS (SELECT 1 FROM user_program_access a WHERE a.user_id = usr AND a.program_slug = s.program_slug)
    AND NOT EXISTS (SELECT 1 FROM user_program_access a WHERE a.user_id = vwr AND a.program_slug = s.program_slug);
  IF priv IS NULL OR lnk IS NULL THEN
    RAISE EXCEPTION 'the seed should freeze a proprietary program user@ holds and viewer@ does not, and carry a share-link account';
  END IF;

  -- 1. who and what
  got := pg_temp.zzz_as('authenticated', usr, $q$SELECT dr_snapshot_build('DR-seed')::text$q$);
  IF got NOT LIKE 'ERR: Access denied%' THEN RAISE EXCEPTION 'a non-admin built a snapshot: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_snapshot_build('zzz-snf-v1')::text$q$);
  IF got NOT LIKE 'ERR:%no frozen spectra%' THEN RAISE EXCEPTION 'an imaging release got a snapshot: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_snapshot_build('DR-zzz-sn-empty')::text$q$);
  IF got NOT LIKE 'ERR:%no frozen spectra%' THEN RAISE EXCEPTION 'a release without frozen rows got a snapshot: %', got; END IF;
  IF has_function_privilege('anon', 'public.dr_snapshot_build(text)', 'EXECUTE')
     OR has_function_privilege('anon', 'public.dr_snapshot_dump_page(text, text, bigint, integer)', 'EXECUTE')
     OR has_function_privilege('authenticated', 'public.dr_snapshot_seal_internal(text)', 'EXECUTE')
     OR has_function_privilege('authenticated', 'public.dr_snapshot_prepare(text)', 'EXECUTE') THEN
    RAISE EXCEPTION 'anon can execute a snapshot function, or authenticated an internal one';
  END IF;
  RAISE NOTICE 'OK 1: admin only; a spectroscopy release with frozen rows only';

  -- an object whose frozen spectra are all of programs viewer@ lacks, while
  -- its live `programs` also named a public program (that program's spectra
  -- of it were unpublished at the freeze, so none is frozen)
  SELECT o.object_id INTO lone_id FROM dr_objects o WHERE o.tag = 'DR-seed' AND o.evidence_programs <@ priv ORDER BY o.object_id LIMIT 1;
  SELECT p.program_slug INTO pub_slug FROM programs p WHERE p.is_public AND NOT (p.program_slug = ANY (priv)) ORDER BY p.program_slug LIMIT 1;
  IF lone_id IS NULL OR pub_slug IS NULL THEN RAISE EXCEPTION 'the seed should freeze an object of proprietary programs alone'; END IF;
  ALTER TABLE dr_objects DISABLE TRIGGER USER;
  UPDATE dr_objects SET programs = programs || pub_slug WHERE tag = 'DR-seed' AND object_id = lone_id;
  ALTER TABLE dr_objects ENABLE TRIGGER USER;

  -- 2. build (after the live records changed: the snapshot is the freeze's);
  -- the seed ships DR-seed's snapshot, so this guard drops it and builds its own
  PERFORM dr_index_drop('DR-seed', 'snapshot');
  -- an object of A (priv[1]), B (priv[2]) and a public program: a frozen
  -- object of A and a public program gains a frozen spectrum of B, and its
  -- stored aggregates and identifiers cover all three (as the deploy-time
  -- builder stores them); its automatic redshift names the B spectrum, its
  -- signed-off set a B and a public spectrum
  SELECT o.object_id INTO abp_id FROM dr_objects o
  WHERE o.tag = 'DR-seed' AND priv[1] = ANY (o.evidence_programs) AND NOT priv[2] = ANY (o.evidence_programs)
    AND EXISTS (SELECT 1 FROM unnest(o.evidence_programs) e WHERE NOT e = ANY (priv))
  ORDER BY o.object_id LIMIT 1;
  SELECT s.spectrum_id INTO pub_spec FROM dr_spectra s JOIN dr_targets t ON t.tag = s.tag AND t.target_name = s.target_name
  WHERE s.tag = 'DR-seed' AND t.object_id = abp_id AND NOT s.program_slug = ANY (priv) ORDER BY s.spectrum_id LIMIT 1;
  IF abp_id IS NULL OR pub_spec IS NULL THEN RAISE EXCEPTION 'the seed should freeze an object of a proprietary and a public program'; END IF;
  b_spec := 999901;
  INSERT INTO dr_targets SELECT (jsonb_populate_record(NULL::dr_targets, to_jsonb(tt) || jsonb_build_object(
      'target_id', 999901, 'target_name', 'zzz_mix_' || priv[2] || '_t', 'object_id', abp_id))).*
    FROM dr_targets tt WHERE tt.tag = 'DR-seed' AND tt.program_slug = priv[2] ORDER BY tt.target_id LIMIT 1;
  INSERT INTO dr_spectra SELECT (jsonb_populate_record(NULL::dr_spectra, to_jsonb(x) || jsonb_build_object(
      'spectrum_id', b_spec, 'spectrum_name', 'zzz_mix_' || priv[2] || '_s', 'target_name', 'zzz_mix_' || priv[2] || '_t',
      'signal_to_noise', 9999.0, 'exposure_time', 99999.0, 'grating', 'G395H', 'deploy_status', 'published', 'is_public', false))).*
    FROM dr_spectra x WHERE x.tag = 'DR-seed' AND x.program_slug = priv[2] ORDER BY x.spectrum_id LIMIT 1;
  UPDATE dr_objects o SET
    programs = (SELECT array_agg(DISTINCT p ORDER BY p) FROM unnest(o.programs || priv[2]) p),
    evidence_programs = (SELECT array_agg(DISTINCT p ORDER BY p) FROM unnest(o.evidence_programs || priv[2]) p),
    observations = (SELECT array_agg(DISTINCT p ORDER BY p) FROM unnest(o.observations || (SELECT tt.observation FROM dr_targets tt WHERE tt.tag = 'DR-seed' AND tt.target_id = 999901)) p),
    gratings = (SELECT array_agg(DISTINCT p ORDER BY p) FROM unnest(o.gratings || 'G395H'::text) p),
    n_targets = o.n_targets + 1, n_spectra = o.n_spectra + 1, max_snr = 9999.0, max_exposure_time = 99999.0,
    redshift_auto_spectrum_id = b_spec, reviewed_spectrum_ids = ARRAY[pub_spec, b_spec]
  WHERE o.tag = 'DR-seed' AND o.object_id = abp_id;
  -- its search blob as the deploy-time builder writes it (names, programs and
  -- observations, B's included), so its stored columns are those of its
  -- frozen members: a reader of every program reads the stored row
  UPDATE dr_objects o SET search_text = public.object_search_text(o.object_name,
      ARRAY(SELECT t.target_name FROM dr_targets t WHERE t.tag = 'DR-seed' AND t.object_id = abp_id ORDER BY t.target_name),
      o.programs, o.observations)
  WHERE o.tag = 'DR-seed' AND o.object_id = abp_id;
  -- a member of A only
  INSERT INTO auth.users (id, email) VALUES (ma, 'zzz-snap-a-only@test.invalid');
  INSERT INTO user_profiles (user_id, username, full_name, is_admin, is_link_account, can_comment, can_inspect)
  VALUES (ma, 'zzz-snap-a-only', 'ZZZ A only', false, false, true, false);
  INSERT INTO user_program_access (user_id, program_slug) VALUES (ma, priv[1]);
  UPDATE public.programs SET description = 'zzz edited after the freeze';
  UPDATE public.observations SET pointings = '[{"zzz": true}]'::jsonb;
  DELETE FROM public.shutters;
  got := pg_temp.zzz_try($q$SELECT dr_snapshot_build('DR-seed')::text$q$);
  IF (got::jsonb)->>'schema' <> 'snap_dr_seed' THEN RAISE EXCEPTION 'build: %', got; END IF;
  -- the eleven catalog tables, the per-program rows and mismatches derived
  -- from them, and the objects as the reader reads them
  IF (SELECT array_agg(tablename::text ORDER BY tablename) FROM pg_tables WHERE schemaname = 'snap_dr_seed')
     <> ARRAY['catalog_matches', 'line_fits', 'lines', 'manifest', 'object_aggregate_mismatches', 'object_program_aggregates',
              'objects', 'observations', 'photometry', 'programs', 'shutters', 'spectra', 'targets']
     OR (SELECT array_agg(viewname::text) FROM pg_views WHERE schemaname = 'snap_dr_seed') <> ARRAY['objects_scoped']
     OR (SELECT array_agg(x->>'name' ORDER BY x->>'name') FROM dr_index_schemas i, jsonb_array_elements(i.tables) x WHERE i.tag = 'DR-seed' AND i.kind = 'snapshot')
        <> ARRAY['catalog_matches', 'line_fits', 'lines', 'manifest', 'objects', 'observations', 'photometry', 'programs', 'shutters', 'spectra', 'targets'] THEN
    RAISE EXCEPTION 'the snapshot does not hold the eleven catalog tables, their derived rows and objects_scoped (the registry, and so the dump, the eleven only)';
  END IF;
  -- the visibility of the freeze, recorded once
  IF (SELECT public_programs FROM dr_index_schemas WHERE tag = 'DR-seed' AND kind = 'snapshot') IS DISTINCT FROM public.dr_public_programs('DR-seed')
     OR (SELECT proprietary_programs FROM dr_index_schemas WHERE tag = 'DR-seed' AND kind = 'snapshot')
        IS DISTINCT FROM ARRAY(SELECT DISTINCT s.program_slug FROM dr_spectra s WHERE s.tag = 'DR-seed'
                               EXCEPT SELECT unnest(public.dr_public_programs('DR-seed')) ORDER BY 1)
     OR EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'snap_dr_seed' AND qual LIKE '%readable_program_slugs%') THEN
    RAISE EXCEPTION 'the registry row does not record the programs public and proprietary at the freeze, or a policy carries its own copy';
  END IF;
  -- programs, observations and shutters are the frozen ones: the live rows
  -- were edited and deleted just before the build (below) and the snapshot
  -- does not show it
  IF (SELECT count(*) FROM snap_dr_seed.programs WHERE description = 'zzz edited after the freeze') <> 0
     OR (SELECT count(*) FROM snap_dr_seed.programs) <> (SELECT count(*) FROM dr_programs WHERE tag = 'DR-seed')
     OR (SELECT count(*) FROM snap_dr_seed.observations WHERE pointings = '[{"zzz": true}]'::jsonb) <> 0
     OR (SELECT count(*) FROM snap_dr_seed.shutters) <> (SELECT count(*) FROM dr_shutters WHERE tag = 'DR-seed')
     OR (SELECT count(*) FROM snap_dr_seed.shutters) = 0
     OR (SELECT count(*) FROM public.shutters) <> 0 THEN
    RAISE EXCEPTION 'the snapshot''s programs, observations or shutters are not the frozen ones';
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'snap_dr_seed' AND column_name = 'tag') THEN
    RAISE EXCEPTION 'a snapshot table kept the tag column';
  END IF;
  FOREACH t IN ARRAY ARRAY['objects', 'targets', 'spectra', 'line_fits', 'lines', 'catalog_matches', 'photometry', 'manifest'] LOOP
    EXECUTE format($q$SELECT (SELECT count(*) FROM snap_dr_seed.%I) - (SELECT count(*) FROM public.%I WHERE tag = 'DR-seed')$q$, t, 'dr_' || t) INTO n;
    IF n <> 0 THEN RAISE EXCEPTION 'snapshot table % differs from the frozen rows by % rows', t, n; END IF;
    -- the same columns as the frozen table, minus tag
    IF (SELECT array_agg(column_name::text || ':' || data_type ORDER BY column_name) FROM information_schema.columns WHERE table_schema = 'snap_dr_seed' AND table_name = t)
       IS DISTINCT FROM (SELECT array_agg(column_name::text || ':' || data_type ORDER BY column_name) FROM information_schema.columns
                         WHERE table_schema = 'public' AND table_name = 'dr_' || t AND column_name <> 'tag') THEN
      RAISE EXCEPTION 'snapshot table % does not carry the frozen table''s columns', t;
    END IF;
  END LOOP;
  SELECT count(*) INTO n_priv FROM snap_dr_seed.spectra WHERE program_slug = ANY (priv);
  IF n_priv = 0 THEN RAISE EXCEPTION 'the snapshot holds no proprietary spectrum'; END IF;
  IF (SELECT count(*) FROM snap_dr_seed.programs) <> (SELECT count(DISTINCT program_slug) FROM dr_spectra WHERE tag = 'DR-seed')
     OR (SELECT count(*) FROM snap_dr_seed.observations) <> (SELECT count(DISTINCT observation) FROM dr_spectra WHERE tag = 'DR-seed') THEN
    RAISE EXCEPTION 'the snapshot''s programs or observations are not those of its spectra';
  END IF;
  IF (SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = 'snap_dr_seed') <> 'campfire_release_owner'
     OR EXISTS (SELECT 1 FROM pg_tables WHERE schemaname = 'snap_dr_seed' AND (tableowner <> 'campfire_release_owner' OR NOT rowsecurity)) THEN
    RAISE EXCEPTION 'a snapshot table is not owned by campfire_release_owner or has no row-level security';
  END IF;
  IF (SELECT count(*) FROM pg_policies WHERE schemaname = 'snap_dr_seed' AND cmd = 'SELECT' AND roles = '{authenticated}') <> 13
     OR EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'snap_dr_seed' AND (cmd <> 'SELECT' OR roles <> '{authenticated}')) THEN
    RAISE EXCEPTION 'each snapshot table should carry one SELECT policy for authenticated';
  END IF;
  FOREACH t IN ARRAY ARRAY['anon', 'campfire_reader'] LOOP
    FOREACH got IN ARRAY ARRAY['spectra', 'objects_scoped', 'object_program_aggregates', 'object_aggregate_mismatches'] LOOP
      IF pg_temp.zzz_as(t, NULL, format('SELECT count(*)::text FROM snap_dr_seed.%I', got)) NOT LIKE 'ERR:%permission denied%' THEN
        RAISE EXCEPTION '% can read the snapshot (%)', t, got;
      END IF;
    END LOOP;
  END LOOP;
  IF (SELECT pg_get_userbyid(c.relowner) FROM pg_class c WHERE c.oid = 'snap_dr_seed.objects_scoped'::regclass) <> 'campfire_release_owner'
     OR NOT EXISTS (SELECT 1 FROM pg_class c WHERE c.oid = 'snap_dr_seed.objects_scoped'::regclass AND 'security_barrier=true' = ANY (c.reloptions)) THEN
    RAISE EXCEPTION 'objects_scoped is not owned by campfire_release_owner, or not a security barrier';
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.role_table_grants g WHERE g.table_schema = 'snap_dr_seed'
             AND (g.grantee NOT IN ('authenticated', 'service_role', 'campfire_release_owner', 'postgres') OR
                  (g.grantee IN ('authenticated', 'service_role') AND g.privilege_type <> 'SELECT'))) THEN
    RAISE EXCEPTION 'the snapshot is granted beyond SELECT to authenticated and service_role';
  END IF;
  FOREACH got IN ARRAY ARRAY['UPDATE snap_dr_seed.objects SET redshift = 1', 'DELETE FROM snap_dr_seed.spectra',
                             'INSERT INTO snap_dr_seed.programs (program_slug) VALUES (''x'')', 'TRUNCATE snap_dr_seed.lines'] LOOP
    IF pg_temp.zzz_try(got) NOT LIKE 'ERR:%sealed data release%' THEN RAISE EXCEPTION 'a sealed snapshot table took: %', got; END IF;
  END LOOP;
  IF pg_temp.zzz_as('authenticated', adm, 'UPDATE snap_dr_seed.objects SET redshift = 1 RETURNING ''wrote''') NOT LIKE 'ERR:%' THEN
    RAISE EXCEPTION 'an admin account can write to the snapshot';
  END IF;
  IF pg_temp.zzz_as('anon', NULL, $q$SELECT count(*)::text FROM public.releases WHERE schema_name LIKE 'snap%'$q$) <> '0' THEN
    RAISE EXCEPTION 'public.releases lists a snapshot schema';
  END IF;
  RAISE NOTICE 'OK 2: eleven tables, every program''s rows (% proprietary spectra), sealed, SELECT to authenticated and service_role only', n_priv;

  -- 3. each account reads the frozen rows the live rules give it
  FOREACH t IN ARRAY ARRAY[adm::text, usr::text, vwr::text, lnk::text] LOOP
    IF pg_temp.zzz_counts(t::uuid, true) <> pg_temp.zzz_counts(t::uuid, false) THEN
      RAISE EXCEPTION 'account % reads % in the snapshot and % in the frozen tables', t, pg_temp.zzz_counts(t::uuid, true), pg_temp.zzz_counts(t::uuid, false);
    END IF;
  END LOOP;
  IF pg_temp.zzz_counts(usr, true) = pg_temp.zzz_counts(vwr, true) THEN RAISE EXCEPTION 'user@ and viewer@ read the same snapshot'; END IF;
  IF pg_temp.zzz_as('authenticated', usr, format('SELECT count(*)::text FROM snap_dr_seed.spectra WHERE program_slug = ANY (%L)', priv)) <> n_priv::text
     OR pg_temp.zzz_as('authenticated', vwr, format('SELECT count(*)::text FROM snap_dr_seed.spectra WHERE program_slug = ANY (%L)', priv)) <> '0'
     OR pg_temp.zzz_as('authenticated', vwr, format('SELECT count(*)::text FROM snap_dr_seed.manifest WHERE program_slug = ANY (%L)', priv)) <> '0'
     OR pg_temp.zzz_as('authenticated', vwr, format('SELECT count(*)::text FROM snap_dr_seed.programs WHERE program_slug = ANY (%L)', priv)) <> '0'
     OR pg_temp.zzz_as('authenticated', vwr, format('SELECT count(*)::text FROM snap_dr_seed.lines l JOIN snap_dr_seed.spectra s ON s.spectrum_id = l.spectrum_id WHERE s.program_slug = ANY (%L)', priv)) <> '0' THEN
    RAISE EXCEPTION 'the proprietary rows are not scoped to their members';
  END IF;
  -- an object is read by the programs of its frozen spectra, not by every
  -- program its live row named
  IF pg_temp.zzz_as('authenticated', vwr, format('SELECT count(*)::text FROM snap_dr_seed.objects WHERE object_id = %s', lone_id)) <> '0'
     OR pg_temp.zzz_as('authenticated', vwr, format('SELECT count(*)::text FROM snap_dr_seed.catalog_matches WHERE object_id = %s', lone_id)) <> '0'
     OR pg_temp.zzz_as('authenticated', usr, format('SELECT count(*)::text FROM snap_dr_seed.objects WHERE object_id = %s', lone_id)) <> '1' THEN
    RAISE EXCEPTION 'an object whose frozen spectra are all proprietary is read through a program with no frozen spectrum of it';
  END IF;
  IF pg_temp.zzz_as('authenticated', lnk, 'SELECT (SELECT count(*) FROM snap_dr_seed.objects) + (SELECT count(*) FROM snap_dr_seed.spectra) + (SELECT count(*) FROM snap_dr_seed.manifest) + (SELECT count(*) FROM snap_dr_seed.programs) + (SELECT count(*) FROM snap_dr_seed.observations)') <> '0' THEN
    RAISE EXCEPTION 'a share-link account reads the snapshot';
  END IF;
  -- an account with public programs only reads nothing of the snapshot (the
  -- owner's rule: a snapshot is for the readers of its proprietary data)
  FOREACH t IN ARRAY ARRAY['objects', 'targets', 'spectra', 'line_fits', 'lines', 'catalog_matches', 'photometry', 'programs', 'observations', 'shutters', 'manifest'] LOOP
    IF pg_temp.zzz_as('authenticated', vwr, format('SELECT count(*)::text FROM snap_dr_seed.%I', t)) <> '0' THEN
      RAISE EXCEPTION 'an account without a proprietary program of the freeze reads snapshot table %', t;
    END IF;
    IF pg_temp.zzz_as('authenticated', usr, format('SELECT count(*)::text FROM snap_dr_seed.%I', t)) = '0' AND t <> 'line_fits' THEN
      RAISE EXCEPTION 'a member reads nothing of snapshot table %', t;
    END IF;
  END LOOP;
  -- what the portal asks before it offers the snapshot (public.releases'
  -- has_snapshot only says one is sealed)
  IF pg_temp.zzz_as('authenticated', vwr, $q$SELECT dr_snapshot_readable('DR-seed')::text$q$) <> 'false'
     OR pg_temp.zzz_as('authenticated', usr, $q$SELECT dr_snapshot_readable('DR-seed')::text$q$) <> 'true'
     OR pg_temp.zzz_as('authenticated', adm, $q$SELECT dr_snapshot_readable('DR-seed')::text$q$) <> 'true'
     OR pg_temp.zzz_as('authenticated', lnk, $q$SELECT dr_snapshot_readable('DR-seed')::text$q$) <> 'false'
     OR pg_temp.zzz_as('anon', NULL, $q$SELECT dr_snapshot_readable('DR-seed')::text$q$) NOT LIKE 'ERR:%permission denied%' THEN
    RAISE EXCEPTION 'dr_snapshot_readable does not say whom the snapshot is for';
  END IF;
  RAISE NOTICE 'OK 3: admin and member read what the live rules show them, an account without the proprietary programs and a share link nothing (programs %)', priv;

  -- 4. access is decided at the request
  INSERT INTO user_program_access (user_id, program_slug) VALUES (vwr, priv[1]);
  got := pg_temp.zzz_as('authenticated', vwr, format('SELECT count(*)::text FROM snap_dr_seed.spectra WHERE program_slug = %L', priv[1]));
  IF got = '0' THEN RAISE EXCEPTION 'a member added after the freeze does not see their program'; END IF;
  DELETE FROM user_program_access WHERE user_id = vwr AND program_slug = priv[1];
  DELETE FROM user_program_access WHERE user_id = usr AND program_slug = priv[1];
  IF pg_temp.zzz_as('authenticated', usr, format('SELECT count(*)::text FROM snap_dr_seed.spectra WHERE program_slug = %L', priv[1])) <> '0' THEN
    RAISE EXCEPTION 'a removed member still sees the program';
  END IF;
  INSERT INTO user_program_access (user_id, program_slug) VALUES (usr, priv[1]);
  RAISE NOTICE 'OK 4: a member added later sees the program, a removed one loses it';

  -- 4b. the portal's entry points: snapshot_query and snapshot_summary run as
  -- the caller, so they answer with what section 3 shows each account
  UPDATE dr_releases SET state = 'published', published_at = COALESCE(published_at, now()) WHERE tag = 'DR-seed';
  IF pg_temp.zzz_as('authenticated', usr, $q$SELECT snapshot_query('DR-seed', 'spectra', NULL, NULL, 'asc', 1, NULL, true) ->> 'total'$q$)
       <> pg_temp.zzz_as('authenticated', usr, 'SELECT count(*)::text FROM snap_dr_seed.spectra')
     -- the snapshot is not for viewer@: answered as for no snapshot
     OR pg_temp.zzz_as('authenticated', vwr, $q$SELECT coalesce(snapshot_query('DR-seed', 'spectra', NULL, NULL, 'asc', 1, NULL, true)::text, 'null')$q$) <> 'null'
     OR pg_temp.zzz_as('authenticated', vwr, $q$SELECT coalesce(snapshot_summary('DR-seed')::text, 'null')$q$) <> 'null'
     OR pg_temp.zzz_as('authenticated', vwr, format($q$SELECT coalesce(snapshot_neighbors('DR-seed', 'spectra', NULL, NULL, 'asc', 'spectrum_name', %L)::text, 'null')$q$,
          (SELECT spectrum_name FROM snap_dr_seed.spectra ORDER BY spectrum_name LIMIT 1))) <> 'null'
     OR pg_temp.zzz_as('authenticated', vwr, $q$SELECT coalesce(dr_snapshot_schema('DR-seed'), 'null')$q$) <> 'null'
     OR pg_temp.zzz_as('authenticated', usr, format($q$SELECT coalesce(snapshot_neighbors('DR-seed', 'spectra', NULL, NULL, 'asc', 'spectrum_name', %L)::text, 'null')$q$,
          (SELECT spectrum_name FROM snap_dr_seed.spectra ORDER BY spectrum_name LIMIT 1))) IN ('null', 'ERR') THEN
    RAISE EXCEPTION 'snapshot_query does not count what the caller reads, or the entry points answer an account the snapshot is not for';
  END IF;
  got := format('{"exists": "spectra", "where": [{"col": "program_slug", "op": "in", "v": %s}]}', to_jsonb(priv));
  IF pg_temp.zzz_as('authenticated', usr, format($q$SELECT snapshot_query('DR-seed', 'objects', %L, 'redshift', 'desc', 5, NULL, true, 1) ->> 'total'$q$, got))::int < 1
     OR pg_temp.zzz_as('authenticated', vwr, format($q$SELECT coalesce(snapshot_query('DR-seed', 'objects', %L, 'redshift', 'desc', 5, NULL, true)::text, 'null')$q$, got)) <> 'null'
     OR pg_temp.zzz_as('authenticated', lnk, $q$SELECT snapshot_query('DR-seed', 'objects', NULL, NULL, 'asc', 5, NULL, true) ->> 'total'$q$) <> '0' THEN
    RAISE EXCEPTION 'snapshot_query shows a proprietary program to an account without it, or hides it from a member';
  END IF;
  IF pg_temp.zzz_as('authenticated', vwr, format($q$SELECT count(*)::text FROM jsonb_array_elements(snapshot_summary('DR-seed') -> 'programs') p WHERE p ->> 'slug' = ANY (%L)$q$, priv)) <> '0'
     OR pg_temp.zzz_as('authenticated', usr, format($q$SELECT count(*)::text FROM jsonb_array_elements(snapshot_summary('DR-seed') -> 'programs') p WHERE p ->> 'slug' = ANY (%L)$q$, priv)) <> array_length(priv, 1)::text
     OR pg_temp.zzz_as('authenticated', usr, $q$SELECT snapshot_summary('DR-seed') -> 'totals' ->> 'n_spectra'$q$)
       <> pg_temp.zzz_as('authenticated', usr, 'SELECT count(*)::text FROM snap_dr_seed.spectra') THEN
    RAISE EXCEPTION 'snapshot_summary does not summarize what the caller reads';
  END IF;
  -- the aggregate arrays on objects are not filterable (as in the live tree:
  -- program, grating and observation filters are exists nodes, 4d), and
  -- lists are not frozen
  FOREACH got IN ARRAY ARRAY[
    $q$SELECT snapshot_query('DR-seed', 'objects', '{"col": "programs", "op": "has", "v": "x"}')::text$q$,
    $q$SELECT snapshot_query('DR-seed', 'objects', '{"exists": "object_list_members"}')::text$q$,
    $q$SELECT dr_schema_query('snap_no_such', 'objects', NULL, NULL, 'asc', 1, NULL, false, 0)::text$q$,
    $q$SELECT dr_schema_query('public', 'objects', NULL, NULL, 'asc', 1, NULL, false, 0)::text$q$]
  LOOP
    IF pg_temp.zzz_as('authenticated', usr, got) NOT LIKE 'ERR:%' THEN RAISE EXCEPTION 'expected a refusal for %', got; END IF;
  END LOOP;
  IF has_function_privilege('anon', 'public.snapshot_query(text, text, jsonb, text, text, integer, jsonb, boolean, integer)', 'EXECUTE')
     OR has_function_privilege('anon', 'public.snapshot_summary(text)', 'EXECUTE')
     OR has_function_privilege('anon', 'public.dr_schema_query(text, text, jsonb, text, text, integer, jsonb, boolean, integer)', 'EXECUTE')
     OR has_function_privilege('campfire_reader', 'public.snapshot_query(text, text, jsonb, text, text, integer, jsonb, boolean, integer)', 'EXECUTE')
     OR pg_temp.zzz_as('authenticated', usr, $q$SELECT coalesce(snapshot_query('DR-zzz-sn-empty', 'objects')::text, 'null')$q$) <> 'null' THEN
    RAISE EXCEPTION 'the snapshot entry points are open to a signed-out role, or answer for a release without a snapshot';
  END IF;
  RAISE NOTICE 'OK 4b: snapshot_query and snapshot_summary answer as the caller; aggregate arrays and lists are refused; signed-in accounts only';

  -- 4c. a release not (or no longer) out: its snapshot is an admin's only.
  -- A member learns nothing of it, through the gate or the tables themselves.
  FOREACH got IN ARRAY ARRAY['ready', 'withdrawn'] LOOP
    UPDATE dr_releases SET state = got WHERE tag = 'DR-seed';
    IF pg_temp.zzz_as('authenticated', usr, $q$SELECT dr_snapshot_readable('DR-seed')::text$q$) <> 'false'
       OR pg_temp.zzz_as('authenticated', usr, $q$SELECT cardinality(dr_snapshot_program_slugs('DR-seed'))::text$q$) <> '0'
       OR pg_temp.zzz_as('authenticated', usr, 'SELECT ((SELECT count(*) FROM snap_dr_seed.spectra) + (SELECT count(*) FROM snap_dr_seed.objects) + (SELECT count(*) FROM snap_dr_seed.manifest))::text') <> '0'
       OR pg_temp.zzz_as('authenticated', adm, $q$SELECT dr_snapshot_readable('DR-seed')::text$q$) <> 'true' THEN
      RAISE EXCEPTION 'a % release''s snapshot is readable by a member, or no longer by an admin', got;
    END IF;
  END LOOP;
  UPDATE dr_releases SET state = 'published' WHERE tag = 'DR-seed';
  RAISE NOTICE 'OK 4c: a ready or withdrawn release''s snapshot is an admin''s only';

  -- 4d. an object's lists, counts and identifiers are the reader's: for the
  -- A+B+public object a member of A only gets them over A and the public
  -- program (no B name anywhere in the row, the B spectrum masked); a member
  -- of both, and an admin, get the stored row; the inspection values and
  -- redshift_auto are the same for all three. No reader selects the stored
  -- columns from the table.
  IF EXISTS (SELECT 1 FROM snap_dr_seed.object_aggregate_mismatches WHERE object_id = abp_id)
     OR NOT EXISTS (SELECT 1 FROM snap_dr_seed.object_aggregate_mismatches WHERE object_id = lone_id) THEN
    RAISE EXCEPTION 'fixture: the A+B+public object should be its frozen rows'' and the lone object (a stored program with no frozen spectrum) not';
  END IF;
  stored := (SELECT to_jsonb(o) FROM snap_dr_seed.objects o WHERE o.object_id = abp_id);
  got := format($q$SELECT snapshot_query('DR-seed', 'objects', '{"col": "object_id", "op": "eq", "v": %s}') -> 'rows' -> 0$q$, abp_id);
  ma_row := pg_temp.zzz_as('authenticated', ma, got)::jsonb;
  usr_row := pg_temp.zzz_as('authenticated', usr, got)::jsonb;
  adm_row := pg_temp.zzz_as('authenticated', adm, got)::jsonb;
  IF usr_row IS DISTINCT FROM stored OR adm_row IS DISTINCT FROM stored THEN
    RAISE EXCEPTION 'a reader of every program of the object, or an admin, does not get the stored row: % / %', usr_row, adm_row;
  END IF;
  IF ma_row::text LIKE '%' || priv[2] || '%' OR ma_row::text LIKE '%999901%' OR ma_row::text LIKE '%99999%' THEN
    RAISE EXCEPTION 'a member of A only reads B in the object''s row: %', ma_row;
  END IF;
  IF NOT ((SELECT array_agg(p ORDER BY p) FROM jsonb_array_elements_text(ma_row -> 'programs') p)
            = (SELECT array_agg(p ORDER BY p) FROM jsonb_array_elements_text(stored -> 'programs') p WHERE p <> priv[2]))
     OR NOT ((SELECT array_agg(p ORDER BY p) FROM jsonb_array_elements_text(ma_row -> 'evidence_programs') p)
            = (SELECT array_agg(p ORDER BY p) FROM jsonb_array_elements_text(stored -> 'evidence_programs') p WHERE p <> priv[2]))
     OR (ma_row ->> 'n_spectra')::int <> (stored ->> 'n_spectra')::int - 1
     OR (ma_row ->> 'n_targets')::int <> (stored ->> 'n_targets')::int - 1
     OR (ma_row ->> 'n_spectra')::text <> pg_temp.zzz_as('authenticated', ma, format(
          'SELECT count(*)::text FROM snap_dr_seed.spectra s JOIN snap_dr_seed.targets x ON x.target_name = s.target_name WHERE x.object_id = %s', abp_id))
     OR ma_row -> 'redshift_auto_spectrum_id' <> 'null'::jsonb
     OR ma_row -> 'reviewed_spectrum_ids' <> jsonb_build_array(pub_spec)
     -- the search blob over what the member reads (names, programs, observations)
     OR ma_row ->> 'search_text' IS DISTINCT FROM public.object_search_text(ma_row ->> 'object_name',
          ARRAY(SELECT jsonb_array_elements_text(pg_temp.zzz_as('authenticated', ma, format(
            'SELECT to_jsonb(array_agg(target_name ORDER BY target_name))::text FROM snap_dr_seed.targets WHERE object_id = %s', abp_id))::jsonb)),
          ARRAY(SELECT jsonb_array_elements_text(ma_row -> 'programs')), ARRAY(SELECT jsonb_array_elements_text(ma_row -> 'observations')))
     OR (ma_row ->> 'max_snr')::float8 >= 9999 THEN
    RAISE EXCEPTION 'a member of A only does not read the object''s aggregates scoped to A and the public program: %', ma_row;
  END IF;
  FOREACH t IN ARRAY ARRAY['redshift', 'redshift_inspected', 'redshift_quality', 'inspected_used_auto', 'last_inspected_at',
                           'last_inspected_by', 'last_inspected_by_uuid', 'redshift_auto'] LOOP
    IF ma_row -> t IS DISTINCT FROM stored -> t OR usr_row -> t IS DISTINCT FROM stored -> t OR adm_row -> t IS DISTINCT FROM stored -> t THEN
      RAISE EXCEPTION 'the stored % is not what every reader reads', t;
    END IF;
  END LOOP;
  -- the table itself: the stored columns are not selectable; the view every
  -- query reads gives the member the same row as the entry point
  FOREACH t IN ARRAY public.dr_snapshot_scoped_columns() LOOP
    IF pg_temp.zzz_as('authenticated', usr, format('SELECT count(%I)::text FROM snap_dr_seed.objects', t)) NOT LIKE 'ERR:%permission denied%' THEN
      RAISE EXCEPTION 'objects.% is selectable from the snapshot table', t;
    END IF;
  END LOOP;
  IF pg_temp.zzz_as('authenticated', ma, 'SELECT count(*)::text FROM (SELECT * FROM snap_dr_seed.objects) x') NOT LIKE 'ERR:%permission denied%'
     OR pg_temp.zzz_as('authenticated', ma, format('SELECT object_name FROM snap_dr_seed.objects WHERE object_id = %s', abp_id)) IS NULL THEN
    RAISE EXCEPTION 'SELECT * on a snapshot''s objects is allowed, or its other columns are not';
  END IF;
  IF pg_temp.zzz_as('authenticated', ma, format('SELECT to_jsonb(o)::text FROM snap_dr_seed.objects_scoped o WHERE o.object_id = %s', abp_id))::jsonb
       IS DISTINCT FROM ma_row
     OR pg_temp.zzz_as('authenticated', ma, 'SELECT count(*)::text FROM snap_dr_seed.objects_scoped')
       <> pg_temp.zzz_as('authenticated', ma, 'SELECT count(object_id)::text FROM snap_dr_seed.objects') THEN
    RAISE EXCEPTION 'objects_scoped does not give the member the row of the entry point, or other rows than the objects rule';
  END IF;
  -- an object whose stored columns are not its frozen rows' (its stored
  -- programs name a program with no frozen spectrum of it) is read through
  -- the rows by every reader, an admin included, as the live list reads it
  got := pg_temp.zzz_as('authenticated', adm, format($q$SELECT snapshot_query('DR-seed', 'objects', '{"col": "object_id", "op": "eq", "v": %s}') -> 'rows' -> 0$q$, lone_id));
  IF got LIKE 'ERR:%' OR (SELECT array_agg(p ORDER BY p) FROM jsonb_array_elements_text(got::jsonb -> 'programs') p)
       IS DISTINCT FROM (SELECT array_agg(p ORDER BY p) FROM snap_dr_seed.objects o, unnest(o.evidence_programs) p WHERE o.object_id = lone_id)
     OR got::jsonb -> 'programs' ? pub_slug THEN
    RAISE EXCEPTION 'an object whose stored columns are not its frozen rows'' is read by its stored columns: %', left(got, 300);
  END IF;

  -- the sorts follow the reader's values: the order of each measure is the
  -- one of the values the reader computes from the targets and spectra they
  -- read (the A+B+public object first by S/N for the member of both, not for
  -- the member of A only)
  FOREACH t IN ARRAY ARRAY['max_snr:desc', 'max_exposure_time:asc', 'n_targets:desc', 'n_spectra:asc', 'max_snr:asc'] LOOP
    FOR i IN 1 .. 2 LOOP
      got := pg_temp.zzz_as('authenticated', CASE i WHEN 1 THEN ma ELSE usr END, format(
        $q$SELECT (SELECT jsonb_agg((r ->> 'object_id')::int ORDER BY k) FROM jsonb_array_elements(snapshot_query('DR-seed', 'objects', NULL, %L, %L, 1000) -> 'rows') WITH ORDINALITY AS x(r, k))::text$q$,
        split_part(t, ':', 1), split_part(t, ':', 2)));
      IF got IS DISTINCT FROM pg_temp.zzz_order(CASE i WHEN 1 THEN ma ELSE usr END, split_part(t, ':', 1), split_part(t, ':', 2) = 'desc') THEN
        RAISE EXCEPTION 'a snapshot''s objects sorted by % do not follow the reader''s own values (%): % / %', t, i, left(got, 200),
          left(pg_temp.zzz_order(CASE i WHEN 1 THEN ma ELSE usr END, split_part(t, ':', 1), split_part(t, ':', 2) = 'desc'), 200);
      END IF;
    END LOOP;
  END LOOP;
  IF (pg_temp.zzz_order(usr, 'max_snr', true)::jsonb ->> 0)::int <> abp_id OR (pg_temp.zzz_order(ma, 'max_snr', true)::jsonb ->> 0)::int = abp_id THEN
    RAISE EXCEPTION 'fixture: the A+B+public object should lead the S/N order of the member of both only';
  END IF;
  -- keyset paging: each cursor carries the member's own value, and the pages
  -- add up to the order
  ids := '{}';
  cur := 'null'::jsonb;
  LOOP
    got := pg_temp.zzz_as('authenticated', ma, format($q$SELECT snapshot_query('DR-seed', 'objects', NULL, 'max_snr', 'desc', 7, %L::jsonb)::text$q$, cur));
    IF got LIKE 'ERR:%' THEN RAISE EXCEPTION 'a cursor page of the S/N sort: %', got; END IF;
    ids := ids || ARRAY(SELECT (r ->> 'object_id')::int FROM jsonb_array_elements(got::jsonb -> 'rows') WITH ORDINALITY AS x(r, k) ORDER BY k);
    cur := got::jsonb -> 'next';
    EXIT WHEN cur IS NULL OR cur = 'null'::jsonb;
    IF cur -> 's' IS DISTINCT FROM got::jsonb -> 'rows' -> -1 -> 'max_snr' OR (cur ->> 's')::float8 >= 9999 THEN
      RAISE EXCEPTION 'a cursor does not carry the member''s own S/N: %', cur;
    END IF;
  END LOOP;
  IF to_jsonb(ids)::text IS DISTINCT FROM pg_temp.zzz_order(ma, 'max_snr', true) THEN
    RAISE EXCEPTION 'the cursor pages of the S/N sort are not the member''s order';
  END IF;
  -- the neighbors follow the same order
  got := pg_temp.zzz_as('authenticated', ma, format($q$SELECT snapshot_neighbors('DR-seed', 'objects', NULL, 'max_snr', 'desc', 'object_name', %L)::text$q$, ma_row ->> 'object_name'));
  IF got LIKE 'ERR:%' OR (got::jsonb ->> 'index')::int
       <> (SELECT k FROM jsonb_array_elements_text(pg_temp.zzz_order(ma, 'max_snr', true)::jsonb) WITH ORDINALITY AS x(v, k) WHERE v::int = abp_id)
     OR (pg_temp.zzz_as('authenticated', usr, format($q$SELECT snapshot_neighbors('DR-seed', 'objects', NULL, 'max_snr', 'desc', 'object_name', %L)::text$q$, ma_row ->> 'object_name'))::jsonb ->> 'index')::int <> 1 THEN
    RAISE EXCEPTION 'snapshot_neighbors does not follow the reader''s S/N order: %', got;
  END IF;
  -- the range filters select on the reader's value, at the root and under an
  -- exists: the stored 9999 / 99999 select the object for the member of both
  -- only, the member's own value selects it for the member
  got := $q$'{"and": [{"col": "max_snr", "op": "gte", "v": 9998}, {"col": "max_exposure_time", "op": "between", "v": [99998, null]}]}'$q$;
  IF pg_temp.zzz_as('authenticated', ma, format($q$SELECT snapshot_query('DR-seed', 'objects', %s, NULL, 'asc', 50, NULL, true) ->> 'total'$q$, got)) <> '0'
     OR pg_temp.zzz_as('authenticated', usr, format($q$SELECT snapshot_query('DR-seed', 'objects', %s, NULL, 'asc', 50, NULL, true)::text$q$, got))::jsonb
          #>> '{rows,0,object_id}' <> abp_id::text
     OR pg_temp.zzz_as('authenticated', usr, format($q$SELECT snapshot_query('DR-seed', 'objects', %s, NULL, 'asc', 50, NULL, true) ->> 'total'$q$, got)) <> '1'
     OR pg_temp.zzz_as('authenticated', ma, format($q$SELECT snapshot_query('DR-seed', 'objects', '{"col": "max_snr", "op": "between", "v": [%s, %s]}', NULL, 'asc', 1000) -> 'rows' @> %L::jsonb$q$,
          ma_row ->> 'max_snr', ma_row ->> 'max_snr', jsonb_build_array(jsonb_build_object('object_id', abp_id)))) <> 'true'
     OR pg_temp.zzz_as('authenticated', ma, $q$SELECT jsonb_array_length(snapshot_query('DR-seed', 'targets', '{"exists": "objects", "where": [{"col": "max_snr", "op": "gte", "v": 9998}]}', NULL, 'asc', 50) -> 'rows')::text$q$) <> '0'
     OR pg_temp.zzz_as('authenticated', usr, format($q$SELECT bool_and((r ->> 'object_id')::int = %s) AND count(*) > 0 FROM jsonb_array_elements(snapshot_query('DR-seed', 'targets', '{"exists": "objects", "where": [{"col": "max_snr", "op": "gte", "v": 9998}]}', NULL, 'asc', 50) -> 'rows') r$q$, abp_id)) <> 'true' THEN
    RAISE EXCEPTION 'a snapshot''s S/N and exposure filters do not select on the reader''s value';
  END IF;
  -- the grating (any, all, none), program and observation filters and the
  -- search are the reader's: each selects the objects whose targets and
  -- spectra the reader reads satisfy it (counted as the reader, a reference
  -- of its own), and the B spectrum, the B program, the B target's
  -- observation and the B target's name select the object for the member of
  -- both, never for the member of A only
  b_obs := (SELECT tt.observation FROM dr_targets tt WHERE tt.tag = 'DR-seed' AND tt.target_id = 999901);
  IF ma_row -> 'gratings' ? 'G395H' OR ma_row -> 'observations' ? b_obs THEN
    RAISE EXCEPTION 'fixture: the member of A should read no G395H spectrum and no target of the B observation of the object';
  END IF;
  trees := ARRAY[
    '{"exists": "spectra", "where": [{"col": "grating", "op": "eq", "v": "G395H"}]}',
    '{"and": [{"exists": "spectra", "where": [{"col": "grating", "op": "eq", "v": "G395H"}]}, {"exists": "spectra", "where": [{"col": "grating", "op": "eq", "v": "PRISM"}]}]}',
    '{"exists": "spectra", "where": [{"col": "grating", "op": "in", "v": ["G395H"]}], "not": true}',
    format('{"exists": "targets", "where": [{"col": "program_slug", "op": "in", "v": [%s]}]}', to_jsonb(priv[2])),
    format('{"exists": "targets", "where": [{"col": "observation", "op": "in", "v": [%s]}]}', to_jsonb(b_obs)),
    '{"col": "search_text", "op": "ilike", "v": "%zzz\\_mix\\_%"}'];
  -- (each reference: the objects, as sorted ids, from what the reader reads)
  refs := ARRAY[
    $q$SELECT t.object_id FROM snap_dr_seed.targets t JOIN snap_dr_seed.spectra s ON s.target_name = t.target_name WHERE s.grating = 'G395H'$q$,
    $q$SELECT t.object_id FROM snap_dr_seed.targets t JOIN snap_dr_seed.spectra s ON s.target_name = t.target_name WHERE s.grating = 'G395H'
       INTERSECT SELECT t.object_id FROM snap_dr_seed.targets t JOIN snap_dr_seed.spectra s ON s.target_name = t.target_name WHERE s.grating = 'PRISM'$q$,
    $q$SELECT o.object_id FROM snap_dr_seed.objects o
       EXCEPT SELECT t.object_id FROM snap_dr_seed.targets t JOIN snap_dr_seed.spectra s ON s.target_name = t.target_name WHERE s.grating = 'G395H'$q$,
    format($q$SELECT t.object_id FROM snap_dr_seed.targets t WHERE t.program_slug = %L$q$, priv[2]),
    format($q$SELECT t.object_id FROM snap_dr_seed.targets t WHERE t.observation = %L$q$, b_obs),
    $q$SELECT t.object_id FROM snap_dr_seed.targets t WHERE t.target_name ILIKE '%zzz\_mix\_%'$q$];
  -- who reads the A+B+public object in the selection ('both': the member of both only, 'a': the member of A only, '': either)
  expect := ARRAY['both', '', 'a', 'both', 'both', 'both'];
  FOR n IN 1 .. array_length(trees, 1) LOOP
    FOR i IN 1 .. 2 LOOP
      ids := ARRAY(SELECT jsonb_array_elements_text(pg_temp.zzz_as('authenticated', CASE i WHEN 1 THEN ma ELSE usr END, format(
        $q$SELECT COALESCE(jsonb_agg((r ->> 'object_id')::int ORDER BY (r ->> 'object_id')::int), '[]')::text FROM jsonb_array_elements(snapshot_query('DR-seed', 'objects', %L, NULL, 'asc', 1000) -> 'rows') r$q$,
        trees[n]))::jsonb)::int);
      ref := ARRAY(SELECT jsonb_array_elements_text(pg_temp.zzz_as('authenticated', CASE i WHEN 1 THEN ma ELSE usr END, format(
        $q$SELECT COALESCE(jsonb_agg(DISTINCT x.object_id ORDER BY x.object_id), '[]')::text FROM (%s) x$q$, refs[n]))::jsonb)::int);
      IF ids IS DISTINCT FROM ref OR (cardinality(ref) = 0 AND i = 2 AND expect[n] <> '')
         OR (expect[n] = 'both' AND (abp_id = ANY (ids)) <> (i = 2))
         OR (expect[n] = 'a' AND (abp_id = ANY (ids)) <> (i = 1)) THEN
        RAISE EXCEPTION 'the filter % does not select on the reader''s values (reader %): % / %', trees[n], i, ids, ref;
      END IF;
    END LOOP;
  END LOOP;
  -- the per-program rows: each account reads those of the programs whose
  -- targets it reads in the snapshot, and nothing of a snapshot not for it;
  -- the mismatches only where the snapshot is for it
  FOREACH t IN ARRAY ARRAY[adm::text, usr::text, vwr::text, lnk::text, ma::text] LOOP
    got := pg_temp.zzz_as('authenticated', t::uuid, 'SELECT COALESCE(to_jsonb(array_agg(DISTINCT program_slug)), ''[]'')::text FROM snap_dr_seed.targets');
    IF pg_temp.zzz_as('authenticated', t::uuid, 'SELECT count(*)::text FROM snap_dr_seed.object_program_aggregates')
         <> (SELECT count(*)::text FROM snap_dr_seed.object_program_aggregates a WHERE a.program_slug IN (SELECT jsonb_array_elements_text(got::jsonb)))
       OR (t::uuid IN (vwr, lnk) AND (pg_temp.zzz_as('authenticated', t::uuid, 'SELECT count(*)::text FROM snap_dr_seed.object_aggregate_mismatches') <> '0'
                                      OR pg_temp.zzz_as('authenticated', t::uuid, $q$SELECT cardinality(public.dr_snapshot_program_slugs('DR-seed'))::text$q$) <> '0'))
       OR (t::uuid = ma AND pg_temp.zzz_as('authenticated', ma, format('SELECT count(*)::text FROM snap_dr_seed.object_program_aggregates WHERE program_slug = %L', priv[2])) <> '0') THEN
      RAISE EXCEPTION 'account % reads per-program rows beyond the snapshot''s targets rule', t;
    END IF;
  END LOOP;
  IF (SELECT count(*) FROM snap_dr_seed.object_program_aggregates WHERE program_slug = priv[2]) = 0
     OR pg_temp.zzz_as('authenticated', usr, 'SELECT count(*)::text FROM snap_dr_seed.object_aggregate_mismatches') = '0' THEN
    RAISE EXCEPTION 'fixture: B should have per-program rows and the snapshot mismatches';
  END IF;
  -- the scoped columns that are lists or identifiers: not filterable, as in the live tree
  FOREACH got IN ARRAY ARRAY[
    $q$SELECT snapshot_query('DR-seed', 'objects', '{"col": "gratings", "op": "has", "v": "G395H"}')::text$q$,
    $q$SELECT snapshot_query('DR-seed', 'objects', '{"col": "redshift_auto_spectrum_id", "op": "eq", "v": 1}')::text$q$,
    $q$SELECT snapshot_query('DR-seed', 'object_program_aggregates')::text$q$]
  LOOP
    IF pg_temp.zzz_as('authenticated', ma, got) NOT LIKE 'ERR:%' THEN RAISE EXCEPTION 'a snapshot''s list column or internal table is queryable: %', got; END IF;
  END LOOP;
  RAISE NOTICE 'OK 4d: a snapshot object''s lists, counts and identifiers are the reader''s, and so are its sorts, filters, search, cursors and neighbors (object %)', abp_id;

  -- 4c. visibility is the freeze's. The embargo of a program proprietary at
  -- the freeze ends in the live archive: in the snapshot it stays its
  -- members' (rows, snapshot_query, snapshot_summary, the objects of it
  -- alone), and an account without it still reads nothing of the snapshot;
  -- a member added since reads it; and a program public at the freeze made
  -- proprietary since stays readable there by everyone the snapshot is for.
  pub_frozen := (public.dr_public_programs('DR-seed'))[1];
  SELECT o.object_id INTO mixed_id FROM snap_dr_seed.objects o
  WHERE o.evidence_programs && priv AND NOT o.evidence_programs <@ priv ORDER BY o.object_id LIMIT 1;
  IF pub_frozen IS NULL OR mixed_id IS NULL THEN RAISE EXCEPTION 'the seed should freeze a public program and an object of public and proprietary programs'; END IF;
  got := pg_temp.zzz_as('authenticated', usr, format('SELECT count(*)::text FROM snap_dr_seed.spectra WHERE program_slug = %L', priv[1]));
  before := pg_temp.zzz_as('authenticated', vwr, format('SELECT count(*)::text FROM snap_dr_seed.objects WHERE object_id = %s', mixed_id));
  UPDATE programs SET is_public = true WHERE program_slug = ANY (priv);      -- every embargo ends
  IF pg_temp.zzz_as('authenticated', vwr, format('SELECT count(*)::text FROM snap_dr_seed.spectra WHERE program_slug = ANY (%L)', priv)) <> '0'
     OR pg_temp.zzz_as('authenticated', vwr, format('SELECT count(*)::text FROM snap_dr_seed.programs WHERE program_slug = ANY (%L)', priv)) <> '0'
     OR pg_temp.zzz_as('authenticated', vwr, format('SELECT count(*)::text FROM snap_dr_seed.manifest WHERE program_slug = ANY (%L)', priv)) <> '0'
     OR pg_temp.zzz_as('authenticated', vwr, format('SELECT count(*)::text FROM snap_dr_seed.objects WHERE object_id = %s', lone_id)) <> '0'
     OR pg_temp.zzz_as('authenticated', vwr, format('SELECT count(*)::text FROM snap_dr_seed.lines l JOIN snap_dr_seed.spectra s ON s.spectrum_id = l.spectrum_id WHERE s.program_slug = ANY (%L)', priv)) <> '0'
     OR pg_temp.zzz_as('authenticated', usr, format('SELECT count(*)::text FROM snap_dr_seed.spectra WHERE program_slug = %L', priv[1])) <> got
     OR pg_temp.zzz_as('anon', NULL, 'SELECT count(*)::text FROM snap_dr_seed.spectra') NOT LIKE 'ERR:%' THEN
    RAISE EXCEPTION 'a program proprietary at the freeze and public since is read in the snapshot by a non-member, or hidden from its member';
  END IF;
  -- and the snapshot is still not for the non-member: nothing of any table, no switch
  FOREACH t IN ARRAY ARRAY['objects', 'targets', 'spectra', 'line_fits', 'lines', 'catalog_matches', 'photometry', 'programs', 'observations', 'shutters', 'manifest'] LOOP
    IF pg_temp.zzz_as('authenticated', vwr, format('SELECT count(*)::text FROM snap_dr_seed.%I', t)) <> '0' THEN
      RAISE EXCEPTION 'with the embargo ended, an account without a proprietary program of the freeze reads snapshot table %', t;
    END IF;
  END LOOP;
  IF pg_temp.zzz_as('authenticated', vwr, $q$SELECT dr_snapshot_readable('DR-seed')::text$q$) <> 'false' THEN
    RAISE EXCEPTION 'with the embargo ended, the snapshot is offered to an account without a proprietary program of the freeze';
  END IF;
  -- a mixed object: not read by the non-member at all (the snapshot is not
  -- for them; before the owner's rule it was read through its public program)
  IF pg_temp.zzz_as('authenticated', vwr, format('SELECT count(*)::text FROM snap_dr_seed.objects WHERE object_id = %s', mixed_id)) <> '0'
     OR before <> '0'
     OR pg_temp.zzz_as('authenticated', usr, format('SELECT count(*)::text FROM snap_dr_seed.objects WHERE object_id = %s', mixed_id)) <> '1'
     OR pg_temp.zzz_as('authenticated', vwr, format('SELECT count(*)::text FROM snap_dr_seed.spectra s JOIN snap_dr_seed.targets t ON t.target_name = s.target_name WHERE t.object_id = %s AND s.program_slug = ANY (%L)', mixed_id, priv)) <> '0'
     OR pg_temp.zzz_as('authenticated', usr, format('SELECT count(*)::text FROM snap_dr_seed.spectra s JOIN snap_dr_seed.targets t ON t.target_name = s.target_name WHERE t.object_id = %s AND s.program_slug = ANY (%L)', mixed_id, priv)) = '0' THEN
    RAISE EXCEPTION 'a mixed object is read by a non-member, or not by its member';
  END IF;
  -- the portal's entry points
  IF pg_temp.zzz_as('authenticated', vwr, format($q$SELECT coalesce(snapshot_query('DR-seed', 'spectra', '{"col": "program_slug", "op": "in", "v": %s}', NULL, 'asc', 1, NULL, true)::text, 'null')$q$, to_jsonb(priv))) <> 'null'
     OR pg_temp.zzz_as('authenticated', vwr, format($q$SELECT coalesce(snapshot_query('DR-seed', 'objects', '{"exists": "spectra", "where": [{"col": "program_slug", "op": "in", "v": %s}]}', NULL, 'asc', 1, NULL, true)::text, 'null')$q$, to_jsonb(priv))) <> 'null'
     OR pg_temp.zzz_as('authenticated', vwr, $q$SELECT coalesce(snapshot_summary('DR-seed')::text, 'null')$q$) <> 'null'
     OR pg_temp.zzz_as('authenticated', usr, format($q$SELECT count(*)::text FROM jsonb_array_elements(snapshot_summary('DR-seed') -> 'programs') p WHERE p ->> 'slug' = ANY (%L)$q$, priv)) <> array_length(priv, 1)::text
     OR pg_temp.zzz_as('authenticated', usr, format($q$SELECT snapshot_query('DR-seed', 'spectra', '{"col": "program_slug", "op": "in", "v": %s}', NULL, 'asc', 1, NULL, true) ->> 'total'$q$, to_jsonb(priv))) <> n_priv::text THEN
    RAISE EXCEPTION 'snapshot_query or snapshot_summary show a program proprietary at the freeze to a non-member once it is public, or hide it from its member';
  END IF;
  FOREACH t IN ARRAY ARRAY[adm::text, usr::text, vwr::text, lnk::text] LOOP
    IF pg_temp.zzz_counts(t::uuid, true) <> pg_temp.zzz_counts(t::uuid, false) THEN
      RAISE EXCEPTION 'with the embargo ended, account % reads % in the snapshot and % in the frozen tables', t,
        pg_temp.zzz_counts(t::uuid, true), pg_temp.zzz_counts(t::uuid, false);
    END IF;
  END LOOP;
  -- a member added after the freeze reads it
  INSERT INTO user_program_access (user_id, program_slug) VALUES (vwr, priv[1]);
  IF pg_temp.zzz_as('authenticated', vwr, format('SELECT count(*)::text FROM snap_dr_seed.spectra WHERE program_slug = %L', priv[1])) <> got THEN
    RAISE EXCEPTION 'a member added after the freeze does not read a program whose embargo ended';
  END IF;
  DELETE FROM user_program_access WHERE user_id = vwr AND program_slug = priv[1];
  UPDATE programs SET is_public = false WHERE program_slug = ANY (priv);
  -- the other way: public at the freeze, proprietary since: still readable
  -- there by everyone the snapshot is for (user@ holds no membership of it),
  -- and still nothing for an account the snapshot is not for
  UPDATE programs SET is_public = false WHERE program_slug = pub_frozen;
  IF EXISTS (SELECT 1 FROM user_program_access WHERE user_id = usr AND program_slug = pub_frozen) THEN
    DELETE FROM user_program_access WHERE user_id = usr AND program_slug = pub_frozen;
  END IF;
  IF pg_temp.zzz_as('authenticated', usr, format('SELECT count(*)::text FROM snap_dr_seed.spectra WHERE program_slug = %L', pub_frozen))
       <> (SELECT count(*)::text FROM snap_dr_seed.spectra WHERE program_slug = pub_frozen)
     OR (SELECT count(*) FROM snap_dr_seed.spectra WHERE program_slug = pub_frozen) = 0
     OR pg_temp.zzz_as('authenticated', usr, format($q$SELECT count(*)::text FROM jsonb_array_elements(snapshot_summary('DR-seed') -> 'programs') p WHERE p ->> 'slug' = %L$q$, pub_frozen)) <> '1'
     OR pg_temp.zzz_as('authenticated', vwr, format('SELECT count(*)::text FROM snap_dr_seed.spectra WHERE program_slug = %L', pub_frozen)) <> '0' THEN
    RAISE EXCEPTION 'a program public at the freeze and proprietary since is hidden in the snapshot from an account it is for, or shown to one it is not for';
  END IF;
  UPDATE programs SET is_public = true WHERE program_slug = pub_frozen;
  RAISE NOTICE 'OK 4c: a snapshot keeps its freeze''s visibility in both directions and stays closed to accounts without its proprietary programs; membership stays live (programs %, mixed object %)', priv, mixed_id;

  -- 4e. a snapshot sealed before its registry row recorded the visibility of
  -- its freeze (and before objects_scoped) is no snapshot: not offered, every
  -- entry point answers as for none, its tables read nothing, admins
  -- included; read past the gate, its objects are refused with a message.
  -- (Tried in a block that is rolled back.)
  BEGIN
    UPDATE dr_index_schemas SET public_programs = NULL, proprietary_programs = NULL WHERE tag = 'DR-seed' AND kind = 'snapshot';
    DROP VIEW snap_dr_seed.objects_scoped;
    FOREACH t IN ARRAY ARRAY[adm::text, usr::text] LOOP
      IF pg_temp.zzz_as('authenticated', t::uuid, $q$SELECT dr_snapshot_readable('DR-seed')::text$q$) <> 'false'
         OR pg_temp.zzz_as('authenticated', t::uuid, $q$SELECT coalesce(snapshot_query('DR-seed', 'objects')::text, 'null')$q$) <> 'null'
         OR pg_temp.zzz_as('authenticated', t::uuid, $q$SELECT coalesce(snapshot_summary('DR-seed')::text, 'null')$q$) <> 'null'
         OR pg_temp.zzz_as('authenticated', t::uuid, 'SELECT (SELECT count(*) FROM snap_dr_seed.spectra) + (SELECT count(*) FROM snap_dr_seed.objects)')::text <> '0' THEN
        RAISE EXCEPTION 'a snapshot sealed before the visibility of its freeze was recorded is read by %', t;
      END IF;
    END LOOP;
    got := pg_temp.zzz_as('authenticated', adm, $q$SELECT dr_schema_query('snap_dr_seed', 'objects', NULL, NULL, 'asc', 1, NULL, false, 0)::text$q$);
    IF got NOT LIKE 'ERR:%proprietary data for this release must be rebuilt%' THEN
      RAISE EXCEPTION 'the objects of a snapshot without objects_scoped are not refused with a message: %', got;
    END IF;
    RAISE EXCEPTION USING ERRCODE = 'ZZ999', MESSAGE = 'zzz roll back';
  EXCEPTION WHEN SQLSTATE 'ZZ999' THEN
    NULL;
  END;
  IF to_regclass('snap_dr_seed.objects_scoped') IS NULL OR pg_temp.zzz_as('authenticated', usr, $q$SELECT dr_snapshot_readable('DR-seed')::text$q$) <> 'true' THEN
    RAISE EXCEPTION 'fixture: the trial of an old snapshot was not rolled back';
  END IF;
  RAISE NOTICE 'OK 4e: a snapshot sealed before the visibility of its freeze was recorded is no snapshot; its objects are refused with a message';


  -- 5. dump and restore
  got := pg_temp.zzz_as('authenticated', usr, $q$SELECT dr_snapshot_describe('DR-seed')::text$q$);
  IF got NOT LIKE 'ERR: Access denied%' THEN RAISE EXCEPTION 'a non-admin described the snapshot: %', left(got, 80); END IF;
  got := pg_temp.zzz_as('authenticated', usr, $q$SELECT dr_snapshot_dump_page('DR-seed', 'spectra', 0, 10)::text$q$);
  IF got NOT LIKE 'ERR: Access denied%' THEN RAISE EXCEPTION 'a non-admin dumped the snapshot: %', left(got, 80); END IF;
  got := pg_temp.zzz_try($q$SELECT dr_snapshot_dump_page('DR-seed', 'pg_class', 0, 10)::text$q$);
  IF got NOT LIKE 'ERR:%no table%' THEN RAISE EXCEPTION 'a dump of an undeclared table: %', left(got, 80); END IF;
  describe := dr_snapshot_describe('DR-seed');
  before := pg_temp.zzz_content();
  FOR d IN SELECT value FROM jsonb_array_elements(describe) LOOP
    pg := 0;
    LOOP
      INSERT INTO zzz_dump VALUES (d->>'name', pg, dr_snapshot_dump_page('DR-seed', d->>'name', pg * 40, 40));
      EXIT WHEN (SELECT jsonb_array_length(rows) FROM zzz_dump WHERE name = d->>'name' AND page = pg) < 40;
      pg := pg + 1;
    END LOOP;
  END LOOP;
  IF (SELECT sum(jsonb_array_length(rows)) FROM zzz_dump WHERE name = 'spectra') <> (SELECT count(*) FROM snap_dr_seed.spectra) THEN
    RAISE EXCEPTION 'the dump of spectra does not hold every row';
  END IF;
  got := pg_temp.zzz_try(format('SELECT dr_snapshot_restore_begin(%L, %L::jsonb)', 'DR-seed', describe));
  IF got NOT LIKE 'ERR:%already has a sealed snapshot%' THEN RAISE EXCEPTION 'a restore over a sealed snapshot: %', got; END IF;
  PERFORM dr_index_drop('DR-seed', 'snapshot');
  got := pg_temp.zzz_try(format('SELECT dr_snapshot_restore_begin(%L, %L::jsonb)', 'DR-seed', describe - 0));
  IF got NOT LIKE 'ERR:%exactly the eleven catalog tables%' THEN RAISE EXCEPTION 'a dump missing a table accepted: %', got; END IF;
  got := pg_temp.zzz_try(format('SELECT dr_snapshot_restore_begin(%L, %L::jsonb)', 'DR-seed',
           jsonb_set(describe, '{0,columns,0,type}', '"integer); DROP TABLE dr_releases; --"')));
  IF got NOT LIKE 'ERR:%bad type%' THEN RAISE EXCEPTION 'a hostile type accepted: %', got; END IF;
  got := pg_temp.zzz_try(format('SELECT dr_snapshot_restore_begin(%L, %L::jsonb)', 'DR-seed',
           jsonb_set(describe, '{0,columns,0,type}', '"spectra"')));
  IF got NOT LIKE 'ERR:%not a built-in type%' THEN RAISE EXCEPTION 'a table''s row type accepted as a column type: %', got; END IF;
  IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'snap_dr_seed') THEN RAISE EXCEPTION 'a refused restore left a schema'; END IF;
  got := pg_temp.zzz_try(format('SELECT dr_snapshot_restore_begin(%L, %L::jsonb)', 'DR-seed', describe));
  IF got <> 'snap_dr_seed' THEN RAISE EXCEPTION 'restore begin: %', got; END IF;
  IF pg_temp.zzz_as('authenticated', adm, 'SELECT count(*)::text FROM snap_dr_seed.spectra') NOT LIKE 'ERR:%' THEN
    RAISE EXCEPTION 'a snapshot being restored is readable';
  END IF;
  FOR d IN SELECT to_jsonb(z) FROM zzz_dump z WHERE NOT (z.name = 'spectra' AND z.page = 0) ORDER BY z.name, z.page LOOP
    PERFORM dr_index_load('DR-seed', 'snapshot', d->>'name', d->'rows');
  END LOOP;
  got := pg_temp.zzz_try($q$SELECT dr_snapshot_restore_seal('DR-seed')::text$q$);
  IF got NOT LIKE 'ERR:%were declared%' THEN RAISE EXCEPTION 'a short restore sealed: %', got; END IF;
  PERFORM dr_index_load('DR-seed', 'snapshot', 'spectra', (SELECT rows FROM zzz_dump WHERE name = 'spectra' AND page = 0));
  PERFORM dr_snapshot_restore_seal('DR-seed');
  IF pg_temp.zzz_content() <> before THEN RAISE EXCEPTION 'the restored snapshot differs from the one dumped'; END IF;
  FOREACH t IN ARRAY ARRAY[adm::text, usr::text, vwr::text, lnk::text] LOOP
    IF pg_temp.zzz_counts(t::uuid, true) <> pg_temp.zzz_counts(t::uuid, false) THEN
      RAISE EXCEPTION 'after the restore account % reads % (frozen tables: %)', t, pg_temp.zzz_counts(t::uuid, true), pg_temp.zzz_counts(t::uuid, false);
    END IF;
  END LOOP;
  IF pg_temp.zzz_try('DELETE FROM snap_dr_seed.spectra') NOT LIKE 'ERR:%sealed data release%'
     OR (SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = 'snap_dr_seed') <> 'campfire_release_owner' THEN
    RAISE EXCEPTION 'the restored snapshot is not sealed';
  END IF;
  got := pg_temp.zzz_try($q$SELECT dr_snapshot_dump_set('DR-seed', '{"spectra": {"storage_key": "public/x", "sha256": "sha256:0"}}')::text$q$);
  IF got NOT LIKE 'ERR:%must live at dr/DR-seed/snapshot/%' THEN RAISE EXCEPTION 'a dump recorded outside dr/<tag>/snapshot/: %', got; END IF;
  PERFORM dr_snapshot_dump_set('DR-seed', jsonb_build_object('spectra', jsonb_build_object(
    'storage_key', 'dr/DR-seed/snapshot/' || repeat('a', 16) || '/spectra.jsonl.gz', 'sha256', 'sha256:' || repeat('a', 64), 'rows', 1)));
  IF (SELECT source->'dump'->'spectra'->>'rows' FROM dr_index_schemas WHERE tag = 'DR-seed' AND kind = 'snapshot') <> '1' THEN
    RAISE EXCEPTION 'the dump is not recorded';
  END IF;
  RAISE NOTICE 'OK 5: the dump reads every row out (admin only); a restore gives the same rows under the same rules; a bad header is refused';

  -- 6. not rebuilt in place; drop
  got := pg_temp.zzz_try($q$SELECT dr_snapshot_build('DR-seed')::text$q$);
  IF got NOT LIKE 'ERR:%already has a sealed snapshot%' THEN RAISE EXCEPTION 'a sealed snapshot was rebuilt in place: %', got; END IF;
  got := pg_temp.zzz_try($q$SELECT dr_index_drop('DR-seed', 'snapshot')::text$q$);
  IF got <> '{snap_dr_seed}' OR EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'snap_dr_seed') THEN
    RAISE EXCEPTION 'drop left the snapshot: %', got;
  END IF;
  RAISE NOTICE 'OK 6: a sealed snapshot is not rebuilt in place; drop removes it';

  -- 7. a re-freeze takes the snapshot of the previous freeze with it: left in
  -- place it would keep serving the earlier rows (a spectrum revoked since
  -- then included) under the same tag
  got := pg_temp.zzz_try($q$SELECT dr_snapshot_build('DR-seed')::text$q$);
  IF got LIKE 'ERR:%' OR NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'snap_dr_seed') THEN
    RAISE EXCEPTION 'fixture: the snapshot did not rebuild: %', got;
  END IF;
  IF (SELECT x.source->>'frozen_at' FROM dr_index_schemas x WHERE x.tag = 'DR-seed' AND x.kind = 'snapshot')::timestamptz
     IS DISTINCT FROM (SELECT frozen_at FROM dr_releases WHERE tag = 'DR-seed') THEN
    RAISE EXCEPTION 'a snapshot should record the freeze it was copied from';
  END IF;
  DELETE FROM dr_exports WHERE tag = 'DR-seed';
  UPDATE dr_manifest SET byte_state = 'pending', archive_key = NULL WHERE tag = 'DR-seed' AND component <> 'page';
  UPDATE dr_releases SET state = 'frozen', published_at = NULL WHERE tag = 'DR-seed';
  got := pg_temp.zzz_try($q$SELECT (dr_enqueue_freeze('DR-seed', (SELECT components FROM dr_releases WHERE tag = 'DR-seed'), NULL, true))->>'state'$q$);
  IF got <> 'frozen' THEN RAISE EXCEPTION 'fixture: the re-freeze did not land: % / %', got, (SELECT error FROM dr_releases WHERE tag = 'DR-seed'); END IF;
  IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'snap_dr_seed')
     OR EXISTS (SELECT 1 FROM dr_index_schemas WHERE tag = 'DR-seed') THEN
    RAISE EXCEPTION 'a re-freeze left the snapshot of the previous freeze';
  END IF;
  IF pg_get_functiondef('public.dr_enqueue_freeze(text,jsonb,text,boolean,text)'::regprocedure) NOT LIKE '%dr_index_drop_internal(p_tag)%' THEN
    RAISE EXCEPTION 'dr_enqueue_freeze no longer drops the schemas built from the previous freeze';
  END IF;
  RAISE NOTICE 'OK 7: a snapshot records its freeze; a re-freeze drops it';
END $$;

ROLLBACK;

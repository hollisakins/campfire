SET lock_timeout = '5s';
SET statement_timeout = '60s';
SET local check_function_bodies = off;

CREATE OR REPLACE FUNCTION public.dr_snapshot_readable (
  p_tag text
)
  RETURNS boolean
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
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
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_readable"(text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_snapshot_schema (
  p_tag text
)
  RETURNS text
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT i.schema_name
  FROM dr_index_schemas i
  JOIN dr_releases r ON r.tag = i.tag
  WHERE i.tag = p_tag AND i.kind = 'snapshot' AND i.state = 'sealed' AND r.state IN ('published', 'retired')
    AND public.dr_snapshot_readable(p_tag);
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
  v_public text[];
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
  EXECUTE format('ALTER SCHEMA %I OWNER TO campfire_release_owner', i.schema_name);
  FOR t IN SELECT value FROM jsonb_array_elements(i.tables) LOOP
    EXECUTE format('ALTER TABLE %I.%I OWNER TO campfire_release_owner', i.schema_name, t->>'name');
  END LOOP;

  UPDATE dr_index_schemas SET state = 'sealed', sealed_at = now() WHERE tag = p_tag AND kind = 'snapshot';
  RETURN jsonb_build_object('tag', p_tag, 'schema', i.schema_name, 'rows', v_counts);
END;
$function$;

COMMENT ON FUNCTION "public"."snapshot_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) IS 'release_query over a release''s snapshot: the whole frozen catalog, proprietary programs included, in the live catalog''s tables and columns. Runs as the caller, so each account reads the programs public at the freeze and those it is a member of. NULL for an account the snapshot is not for (dr_snapshot_readable: not an admin nor a member of a program proprietary at the freeze), and when the release has no snapshot.';

COMMENT ON VIEW "public"."releases" IS 'Public registry of CAMPFIRE data releases: tag, collection (spectroscopy, imaging), field, version, state (published, retired), DOI (this version''s; concept_doi is the DOI of every version of its collection; doi_rehearsal marks a test DOI that does not resolve), and for a spectroscopy release the data model and the schema that holds its tables (SELECT * FROM <schema_name>.objects); has_snapshot says whether the release has a sealed snapshot (the frozen catalog of every program, read only by admins and members of a program proprietary at the freeze: dr_snapshot_readable says whether the caller may).';

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_readable"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_readable"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_readable"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_readable"(text) TO "service_role";

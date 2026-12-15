SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- Public releases and snapshots, on top of the instrument-aware imaging tables.
--  * dr_releases gains scope / field / version_label (one scope per release:
--    the NIRSpec catalog, or one imaging field with every instrument that has
--    published mosaics of it; dr_enqueue_freeze expands imaging/<field> and
--    refuses a partial set), retired_at / retired_by with the `retired` state,
--    authors, page_updated_at and bundle; dr_docs holds a release's own docs.
--  * deployments.changelog (get_admin_deployments returns it beside the
--    instrument).
--  * objects.last_inspected_by is the inspector's name (the account id moved
--    to last_inspected_by_uuid at the top of this migration). Names are
--    filled by scripts/backfill_inspector_names.py after the deploy, not here.
--  * storage_objects accepts each instrument's mosaic manifest and alignment
--    catalog, and archive rows under public/ (the archive's public pool);
--    dr_manifest records delivered checksums and the `retired` byte state.
--  * the public projection and export of a release, its index schema
--    (rel_<tag>, dr_index_*) and snapshot schema (snap_<tag>, dr_snapshot_*),
--    release_query / snapshot_query and their neighbors and summaries.
--  * signed-out reads: anon is granted the release row, its docs, the frozen
--    mosaic index and field rows and the program-less manifest rows of a
--    published or retired release, and may execute release_query,
--    release_neighbors and release_summary. The public SQL reader loses its
--    grants on the frozen catalog tables (it reads rel_<tag> schemas).
--  * the old release read path is removed: the cat_* views, the pre-request
--    hook (dr_request_context, unregistered by the migration before this
--    one), dr_browse_tag, dr_assert_live and cat_program_slugs are dropped,
--    and the catalog functions read the live tables again. The frozen
--    spectroscopy tables (dr_spectra, dr_objects, ...) become admin-only:
--    readers query a release's own schema or its snapshot.
-- Generated from supabase/schemas/ by pg-delta. Hand-written: the three
-- widened CHECKs on large tables (dr_manifest, storage_objects) are dropped
-- and added back NOT VALID next to each other, so their tables are locked for
-- a few quick statements and not for the whole migration; the next migration
-- validates them, in its own transaction. Also hand-written: the column
-- rename at the top and the backfill at the end (neither is declarative).

SET local check_function_bodies = off;

-- Hand-written (a rename is not declarative: pg-delta would drop and re-create
-- the column): objects.last_inspected_by becomes the inspector's name, added
-- below; the account id it held moves to last_inspected_by_uuid.
ALTER TABLE public.objects RENAME COLUMN last_inspected_by TO last_inspected_by_uuid;
ALTER TABLE public.dr_objects RENAME COLUMN last_inspected_by TO last_inspected_by_uuid;

REVOKE ALL ON TABLE "public"."dr_catalog_matches" FROM "campfire_reader";

REVOKE ALL ON TABLE "public"."dr_line_fits" FROM "campfire_reader";

REVOKE ALL ON TABLE "public"."dr_lines" FROM "campfire_reader";

REVOKE ALL ("created_at") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("dec") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("field") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("has_photometry") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("has_published_spectrum") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("id") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("inspected_used_auto") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("is_active") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("is_public") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("last_data_change_at") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("last_inspected_at") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("last_inspected_by_uuid") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("needs_review") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("object_id") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("photo_z_err_hi") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("photo_z_err_lo") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("photo_z") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("ra") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("redshift_auto") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("redshift_inspected") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("redshift_quality") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("redshift") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("reviewed_spectrum_ids") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("staleness_reason") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("tag") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("updated_at") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ("version") ON TABLE "public"."dr_objects" FROM "campfire_reader";

REVOKE ALL ON TABLE "public"."dr_photometry" FROM "campfire_reader";

REVOKE ALL ON TABLE "public"."dr_spectra" FROM "campfire_reader";

REVOKE ALL ON TABLE "public"."dr_targets" FROM "campfire_reader";

REVOKE ALL ("last_inspected_by_uuid") ON TABLE "public"."objects" FROM "campfire_reader";

DROP POLICY "reader_select_dr_catalog_matches" ON "public"."dr_catalog_matches";

DROP POLICY "select_dr_catalog_matches" ON "public"."dr_catalog_matches";

DROP POLICY "reader_select_dr_fields" ON "public"."dr_fields";

DROP POLICY "select_dr_filter_options" ON "public"."dr_filter_options";

DROP POLICY "reader_select_dr_line_fits" ON "public"."dr_line_fits";

DROP POLICY "select_dr_line_fits" ON "public"."dr_line_fits";

DROP POLICY "reader_select_dr_lines" ON "public"."dr_lines";

DROP POLICY "select_dr_lines" ON "public"."dr_lines";

DROP POLICY "reader_select_dr_manifest" ON "public"."dr_manifest";

DROP POLICY "reader_select_dr_mosaics" ON "public"."dr_mosaics";

DROP POLICY "reader_select_dr_objects" ON "public"."dr_objects";

DROP POLICY "select_dr_objects" ON "public"."dr_objects";

DROP POLICY "reader_select_dr_photometry" ON "public"."dr_photometry";

DROP POLICY "select_dr_photometry" ON "public"."dr_photometry";

DROP POLICY "reader_select_dr_releases" ON "public"."dr_releases";

DROP POLICY "reader_select_dr_spectra" ON "public"."dr_spectra";

DROP POLICY "select_dr_spectra" ON "public"."dr_spectra";

DROP POLICY "reader_select_dr_targets" ON "public"."dr_targets";

DROP POLICY "select_dr_targets" ON "public"."dr_targets";

DROP VIEW "public"."cat_catalog_matches";

DROP VIEW "public"."cat_fields";

DROP VIEW "public"."cat_filter_options";

DROP VIEW "public"."cat_line_fits";

DROP VIEW "public"."cat_lines";

DROP VIEW "public"."cat_mosaics";

DROP VIEW "public"."cat_objects";

DROP VIEW "public"."cat_photometry";

DROP VIEW "public"."cat_spectra";

DROP VIEW "public"."cat_targets";

DROP VIEW "reader"."dr_objects";

DROP VIEW "reader"."objects";

ALTER TABLE "public"."deploy_events"
  DROP CONSTRAINT "deploy_events_action_check";

ALTER TABLE "public"."dr_releases"
  DROP CONSTRAINT "dr_releases_state_check";

DROP FUNCTION "public"."cat_program_slugs"();

DROP FUNCTION "public"."dr_assert_live"();

DROP FUNCTION "public"."dr_browse_tag"();

DROP FUNCTION "public"."dr_bytes_pending"(text, text, integer, boolean, text);

DROP FUNCTION "public"."dr_enqueue_freeze"(text, jsonb, text, boolean);

DROP FUNCTION "public"."dr_program_roster"(text, text[]);

DROP FUNCTION "public"."dr_request_context"();

DROP FUNCTION "public"."get_admin_deployments"(text, text, text, text, integer, integer);

CREATE TABLE "public"."dr_docs" (
  "tag"        text                     NOT NULL,
  "slug"       text                     NOT NULL,
  "title"      text                     NOT NULL,
  "markdown"   text                     NOT NULL,
  "position"   integer                  NOT NULL DEFAULT 0,
  "updated_at" timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT "dr_docs_pkey" PRIMARY KEY (TAG, slug),
  CONSTRAINT "dr_docs_slug_check" CHECK ((slug ~ '^[a-z0-9][a-z0-9-]{0,63}$'::text))
);

ALTER TABLE "public"."dr_docs"
  ENABLE ROW LEVEL SECURITY;

CREATE TABLE "public"."dr_index_schemas" (
  "tag"         text                     NOT NULL,
  "kind"        text                     NOT NULL DEFAULT 'release'::text,
  "schema_name" text                     NOT NULL,
  "data_model"  text                     NOT NULL,
  "state"       text                     NOT NULL DEFAULT 'loading'::text,
  "tables"      jsonb                    NOT NULL DEFAULT '[]'::jsonb,
  "source"      jsonb                    NOT NULL DEFAULT '{}'::jsonb,
  "started_at"  timestamp with time zone NOT NULL DEFAULT now(),
  "sealed_at"   timestamp with time zone,
  CONSTRAINT "dr_index_schemas_kind_check" CHECK ((kind = ANY (ARRAY['release'::text, 'snapshot'::text]))),
  CONSTRAINT "dr_index_schemas_pkey" PRIMARY KEY (TAG, kind),
  CONSTRAINT "dr_index_schemas_schema_name_key" UNIQUE (schema_name),
  CONSTRAINT "dr_index_schemas_state_check" CHECK ((state = ANY (ARRAY['loading'::text, 'sealed'::text])))
);

ALTER TABLE "public"."dr_index_schemas"
  ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE "public"."dr_index_schemas" FROM "anon";

ALTER TABLE "public"."deployments"
  ADD COLUMN "changelog" text;

ALTER TABLE "public"."dr_manifest"
  ADD COLUMN "delivered_hash" text;

ALTER TABLE "public"."dr_manifest"
  ADD COLUMN "delivered_size_bytes" bigint;

ALTER TABLE "public"."dr_objects"
  ADD COLUMN "last_inspected_by" text;

ALTER TABLE "public"."dr_releases"
  ADD COLUMN "scope" text;

ALTER TABLE "public"."dr_releases"
  ADD COLUMN "field" text;

ALTER TABLE "public"."dr_releases"
  ADD COLUMN "version_label" text;

ALTER TABLE "public"."dr_releases"
  ADD COLUMN "retired_at" timestamp WITH time zone;

ALTER TABLE "public"."dr_releases"
  ADD COLUMN "retired_by" uuid;

ALTER TABLE "public"."dr_releases"
  ADD COLUMN "authors" jsonb;

ALTER TABLE "public"."dr_releases"
  ADD COLUMN "page_updated_at" timestamp WITH time zone;

ALTER TABLE "public"."dr_releases"
  ADD COLUMN "bundle" jsonb;

ALTER TABLE "public"."objects"
  ADD COLUMN "last_inspected_by" text;

CREATE OR REPLACE FUNCTION public.archive_object_references (
  p_storage_key       text,
  p_archived_from_key text,
  p_content_hash      text
)
  RETURNS text[]
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT COALESCE(array_agg(DISTINCT m.tag ORDER BY m.tag), '{}'::text[])
  FROM dr_manifest m
  WHERE (m.archive_key = p_storage_key
         OR (p_archived_from_key IS NOT NULL AND m.storage_key = p_archived_from_key
             AND m.content_hash = p_content_hash))
    AND m.byte_state <> 'retired';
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
                               content_type, product_type, instrument, observation, field, filter, spectrum_id, program_slug,
                               deployment_id, cfpipe_version, archived_from_key, archived_at, archived_by_deployment,
                               uploaded_by, updated_at)
  VALUES (COALESCE(p_row->>'backend', 'osn'), COALESCE(p_row->>'bucket', 'data'), v_key, 'archive', 'archived',
          p_row->>'content_hash', (p_row->>'size_bytes')::bigint, (p_row->>'stored_size_bytes')::bigint,
          COALESCE(p_row->>'content_type', 'application/octet-stream'), p_row->>'product_type',
          p_row->>'instrument',
          (SELECT o.name FROM observations o WHERE o.name = p_row->>'observation'),
          p_row->>'field', p_row->>'filter',
          p_row->>'spectrum_id', p_row->>'program_slug',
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
BEGIN
  v_pred := public.catalog_tree_sql(p_tree, p_root, p_program_slugs, p_include_unpublished, p_viewer_id);
  v_from := 'public.' || p_root;
  EXECUTE format('SELECT COALESCE(array_agg(r.id), ''{}''::integer[]) FROM %s r WHERE %s', v_from, v_pred) INTO v_ids;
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

CREATE OR REPLACE FUNCTION public.catalog_query_array_literal (
  p_v         jsonb,
  p_elem_type text
)
  RETURNS text
  LANGUAGE plpgsql
  IMMUTABLE
  AS $function$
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
$function$;

CREATE OR REPLACE FUNCTION public.catalog_query_literal (
  p_v    jsonb,
  p_type text
)
  RETURNS text
  LANGUAGE plpgsql
  IMMUTABLE
  AS $function$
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
$function$;

CREATE OR REPLACE FUNCTION public.catalog_query_node_sql (
  p_node    jsonb,
  p_table   text,
  p_alias   text,
  p_catalog text,
  p_depth   integer,
  p_idx     integer,
  p_scope   jsonb   DEFAULT NULL::jsonb
)
  RETURNS text
  LANGUAGE plpgsql
  STABLE
  AS $function$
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
$function$;

CREATE OR REPLACE FUNCTION public.catalog_query_objects (
  p_tree                 jsonb,
  p_program_slugs        text[],
  p_include_unpublished  boolean          DEFAULT false,
  p_search               text             DEFAULT NULL::text,
  p_sort_column          text             DEFAULT 'object_id'::text,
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
  IF NOT (v_sort IN ('object_id', 'field', 'ra', 'dec', 'redshift', 'redshift_quality',
                     'n_targets', 'n_spectra', 'max_snr', 'max_exposure_time', 'photo_z')
          OR (v_sort = 'distance' AND v_coord)
          OR (v_sort = 'line_snr' AND p_line IS NOT NULL)
          OR (v_sort IN ('band_mag', 'band_snr') AND p_band IS NOT NULL)
          OR public.measurement_sort_key(v_sort, p_line_columns, p_band_columns) IS NOT NULL) THEN
    v_sort := 'object_id';
  END IF;
  IF v_coord AND v_sort = 'object_id' AND v_dir = 'asc' THEN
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
  v_sort_is_text := v_sort IN ('object_id', 'field');
  -- the sort key: a fixed expression per whitelisted column, never caller text
  v_key := CASE v_sort
    WHEN 'object_id' THEN 'r.object_id' WHEN 'field' THEN 'r.field'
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
      SELECT r.id, r.object_id, %s AS sort_text, %s AS sort_num
      FROM %s r
      WHERE r.programs && $1
        AND r.is_active = true
        AND ($2 OR r.has_published_spectrum)
        AND ($3 IS NULL OR r.search_text ILIKE '%%' || $3 || '%%')
        AND (NOT $4 OR r.id IN (
          SELECT c.object_id FROM public.comments c
          WHERE c.object_id IS NOT NULL AND c.is_deleted = false
            AND c.content ILIKE '%%' || $5 || '%%'
            AND ($8 = 'everyone' OR ($8 = 'just_me' AND c.user_id = $9))
          UNION
          SELECT t.object_id FROM public.comments c
          JOIN public.targets t ON t.id = c.target_id
          WHERE c.target_id IS NOT NULL AND c.is_deleted = false
            AND c.content ILIKE '%%' || $5 || '%%'
            AND ($8 = 'everyone' OR ($8 = 'just_me' AND c.user_id = $9))))
        AND %s
    ),
    pg AS (
      SELECT s.id, s.object_id, s.sort_text, s.sort_num FROM sel s
      WHERE NOT $10 OR %s
      ORDER BY %s s.object_id ASC
      LIMIT $14 + 1 OFFSET $15
    )
    SELECT (SELECT array_agg(pg.id) FROM pg), (SELECT array_agg(pg.sort_text) FROM pg), (SELECT array_agg(pg.sort_num) FROM pg),
           %s
  $q$,
    CASE WHEN p_include_count THEN 'MATERIALIZED' ELSE 'NOT MATERIALIZED' END,
    CASE WHEN v_sort_is_text THEN v_key ELSE 'NULL::text' END,
    CASE WHEN v_sort_is_text THEN 'NULL::double precision' ELSE v_key END,
    v_from,
    v_pred,
    -- the keyset: strictly after the cursor in (key <dir> NULLS LAST, object_id)
    CASE WHEN v_sort_is_text THEN
      format('(($11 IS NOT NULL AND (s.sort_text %s $11 OR s.sort_text IS NULL)) OR (s.sort_text IS NOT DISTINCT FROM $11 AND s.object_id > $13[1]))',
             CASE WHEN v_dir = 'asc' THEN '>' ELSE '<' END)
    ELSE
      format('(($12 IS NOT NULL AND (s.sort_num %s $12 OR s.sort_num IS NULL)) OR (s.sort_num IS NOT DISTINCT FROM $12 AND s.object_id > $13[1]))',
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
      'id', o.id,
      'object_id', o.object_id,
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
      'staleness_reason', o.staleness_reason,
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
            'target_id', t.target_id, 'program_slug', t.program_slug,
            'observation', t.observation, 'redshift_auto', t.redshift_auto) ORDER BY t.target_id)
         FROM public.targets t
         WHERE t.object_id = o.id
           AND t.program_slug = ANY(p_program_slugs)
           AND (p_include_unpublished OR t.has_published_spectrum)),
        '[]'::jsonb),
      'lists', COALESCE(
        (SELECT jsonb_agg(jsonb_build_object(
            'id', ol.id, 'name', ol.name, 'slug', ol.slug, 'icon', ol.icon, 'color', ol.color) ORDER BY ol.name)
         FROM object_list_members olm
         JOIN object_lists ol ON ol.id = olm.list_id
         WHERE olm.object_id = o.id
           AND (COALESCE((SELECT auth.role()), '') <> 'service_role'
                OR ol.created_by = p_viewer_id
                OR ol.visibility IN ('public_read', 'public_edit')
                OR ol.id IN (SELECT list_id FROM object_list_shares WHERE user_id = p_viewer_id))),
        '[]'::jsonb)
    ) ORDER BY p.ord) FILTER (WHERE p.ord <= v_size), '[]'::jsonb),
    (array_agg(o.object_id) FILTER (WHERE p.ord = v_size))[1]
  INTO v_targets, v_last_object
  FROM unnest(v_page_ids) WITH ORDINALITY AS p(id, ord)
  CROSS JOIN LATERAL (SELECT * FROM public.objects x WHERE x.id = p.id LIMIT 1) o
  LEFT JOIN LATERAL public.object_scoped_aggregates(o.id, p_program_slugs, p_include_unpublished) sa ON true
  -- 'Line S/N': the best S/N over the object's fits of p_line
  LEFT JOIN LATERAL (
    SELECT max(l.snr) AS snr
    FROM public.lines l
    CROSS JOIN LATERAL (
      SELECT f.program_slug, f.stale_redshift
      FROM public.line_fits f WHERE f.spectrum_id = l.spectrum_id LIMIT 1
    ) f
    CROSS JOIN LATERAL (
      SELECT s.deploy_status FROM public.spectra s WHERE s.id = l.spectrum_id LIMIT 1
    ) s
    WHERE p_line IS NOT NULL
      AND l.object_id = o.id AND l.line = p_line AND l.snr IS NOT NULL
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
    WHERE p_band IS NOT NULL AND b.object_id = o.id AND b.band = p_band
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
      JOIN public.lines l ON l.object_id = o.id AND l.line = spec.line
      CROSS JOIN LATERAL (
        SELECT f.program_slug, f.stale_redshift
        FROM public.line_fits f WHERE f.spectrum_id = l.spectrum_id LIMIT 1
      ) f
      CROSS JOIN LATERAL (
        SELECT s.deploy_status FROM public.spectra s WHERE s.id = l.spectrum_id LIMIT 1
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
      JOIN public.photometry b ON b.object_id = o.id AND b.band = spec.band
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
      RETURN format(' AND EXISTS (SELECT 1 FROM %sspectra __s WHERE __s.id = %I.spectrum_id AND %s)', v_t, p_alias, format(v_spec, '__s'));
    WHEN 'photometry', 'catalog_matches' THEN
      RETURN format(' AND EXISTS (SELECT 1 FROM %sobjects __o WHERE __o.id = %I.object_id AND %s)', v_t, p_alias, format(v_obj, '__o'));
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
  p_sort_column          text             DEFAULT 'target_id'::text,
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
  IF NOT (v_sort IN ('target_id', 'spectrum_id', 'field', 'observation', 'program_slug', 'ra', 'dec', 'redshift',
                     'redshift_quality', 'redshift_auto', 'signal_to_noise', 'exposure_time', 'grating')
          OR (v_sort = 'distance' AND v_coord)
          OR (v_sort = 'line_snr' AND p_line IS NOT NULL)
          OR (v_sort IN ('band_mag', 'band_snr') AND p_band IS NOT NULL)
          OR public.measurement_sort_key(v_sort, p_line_columns, p_band_columns) IS NOT NULL) THEN
    v_sort := 'spectrum_id';
  END IF;
  IF v_coord AND v_sort IN ('target_id', 'spectrum_id') AND v_dir = 'asc' THEN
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
  v_sort_is_text := v_sort IN ('target_id', 'spectrum_id', 'field', 'observation', 'program_slug', 'grating');
  -- the sort key: a fixed expression per whitelisted column, never caller text
  v_key := CASE v_sort
    WHEN 'target_id' THEN 't.target_id' WHEN 'spectrum_id' THEN 'r.spectrum_id' WHEN 'field' THEN 't.field'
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
      SELECT r.id, t.target_id, r.grating, r.spectrum_id,
             %s AS sort_text, %s AS sort_num
      FROM %s r
      JOIN public.targets t ON t.target_id = r.target_id
      LEFT JOIN public.objects o ON o.id = t.object_id
      WHERE t.program_slug = ANY($1)
        AND (o.id IS NULL OR o.is_active = true)
        AND ($2 OR r.deploy_status = 'published')
        AND ($3 IS NULL OR r.search_text ILIKE '%%' || $3 || '%%')
        AND (NOT $4 OR t.id IN (
          SELECT c.target_id FROM public.comments c
          WHERE c.target_id IS NOT NULL AND c.is_deleted = false
            AND c.content ILIKE '%%' || $5 || '%%'
            AND ($8 = 'everyone' OR ($8 = 'just_me' AND c.user_id = $9))))
        AND %s
    ),
    pg AS (
      SELECT s.id, s.sort_text, s.sort_num FROM sel s
      WHERE NOT $10 OR %s
      ORDER BY %s s.target_id ASC, s.grating ASC, s.spectrum_id ASC
      LIMIT $14 + 1 OFFSET $15
    )
    SELECT (SELECT array_agg(pg.id) FROM pg), (SELECT array_agg(pg.sort_text) FROM pg), (SELECT array_agg(pg.sort_num) FROM pg),
           %s
  $q$,
    CASE WHEN p_include_count THEN 'MATERIALIZED' ELSE 'NOT MATERIALIZED' END,
    CASE WHEN v_sort_is_text THEN v_key ELSE 'NULL::text' END,
    CASE WHEN v_sort_is_text THEN 'NULL::double precision' ELSE v_key END,
    v_from,
    v_pred,
    -- the keyset: strictly after the cursor in (key <dir> NULLS LAST, target_id, grating, spectrum_id)
    CASE WHEN v_sort_is_text THEN
      format('(($11 IS NOT NULL AND (s.sort_text %s $11 OR s.sort_text IS NULL)) OR (s.sort_text IS NOT DISTINCT FROM $11 AND (s.target_id, s.grating, s.spectrum_id) > ($13[1], $13[2], $13[3])))',
             CASE WHEN v_dir = 'asc' THEN '>' ELSE '<' END)
    ELSE
      format('(($12 IS NOT NULL AND (s.sort_num %s $12 OR s.sort_num IS NULL)) OR (s.sort_num IS NOT DISTINCT FROM $12 AND (s.target_id, s.grating, s.spectrum_id) > ($13[1], $13[2], $13[3])))',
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
      'id', t.id,
      'target_id', t.target_id,
      'parent_object_id', o.object_id,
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
        (SELECT __l.snr FROM public.lines __l WHERE __l.spectrum_id = s.id AND __l.line = p_line) END,
      'band_mag', bv.mag,
      'band_snr', bv.snr,
      'line_columns', CASE WHEN jsonb_typeof(p_line_columns) = 'object' THEN
        (SELECT jsonb_object_agg(__l.line, jsonb_build_object('snr', __l.snr, 'flux', __l.flux))
         FROM jsonb_each(p_line_columns) __spec(line, w)
         JOIN public.lines __l ON __l.spectrum_id = s.id AND __l.line = __spec.line
         JOIN public.line_fits __f ON __f.spectrum_id = s.id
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
        'id', s.id,
        'spectrum_id', s.spectrum_id,
        'target_id', t.target_id,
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
    ARRAY[(array_agg(t.target_id) FILTER (WHERE p.ord = v_size))[1],
          (array_agg(s.grating) FILTER (WHERE p.ord = v_size))[1],
          (array_agg(s.spectrum_id) FILTER (WHERE p.ord = v_size))[1]]
  INTO v_targets, v_tiebreak
  FROM unnest(v_page_ids) WITH ORDINALITY AS p(id, ord)
  CROSS JOIN LATERAL (SELECT * FROM public.spectra x WHERE x.id = p.id LIMIT 1) s
  CROSS JOIN LATERAL (SELECT * FROM public.targets x WHERE x.target_id = s.target_id LIMIT 1) t
  LEFT JOIN LATERAL (SELECT * FROM public.objects x WHERE x.id = t.object_id LIMIT 1) o ON true
  LEFT JOIN public.programs pr ON pr.slug = t.program_slug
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

CREATE OR REPLACE FUNCTION public.catalog_tree_sql (
  p_tree                jsonb,
  p_root                text    DEFAULT 'objects'::text,
  p_program_slugs       text[]  DEFAULT NULL::text[],
  p_include_unpublished boolean DEFAULT false,
  p_viewer_id           uuid    DEFAULT NULL::uuid
)
  RETURNS text
  LANGUAGE plpgsql
  STABLE
  AS $function$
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
$function$;

CREATE OR REPLACE FUNCTION public.dr_archive_collect_begin (
  p_keys  text[],
  p_tag   text   DEFAULT NULL::text,
  p_claim uuid   DEFAULT NULL::uuid
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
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
$function$;

CREATE OR REPLACE FUNCTION public.dr_bundle_set (
  p_tag    text,
  p_bundle jsonb
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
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
$function$;

REVOKE ALL ON FUNCTION "public"."dr_bundle_set"(text, jsonb) FROM PUBLIC, "anon";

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
                                   observation, field, filter, spectrum_id, program_slug, deployment_id,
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
              (SELECT o.name FROM observations o WHERE o.name = e->'registry'->>'observation'),
              m.field, e->'registry'->>'filter', m.spectrum_id, m.program_slug,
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
    spectrum_id          text,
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
         pg.spectrum_id, pg.backend, pg.bucket, pg.content_hash, pg.science_hash,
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

CREATE OR REPLACE FUNCTION public.dr_docs_set (
  p_tag  text,
  p_docs jsonb
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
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
$function$;

REVOKE ALL ON FUNCTION "public"."dr_docs_set"(text, jsonb) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_enqueue_freeze (
  p_tag           text,
  p_components    jsonb,
  p_notes         text    DEFAULT NULL::text,
  p_inline        boolean DEFAULT false,
  p_version_label text    DEFAULT NULL::text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '900s'
  AS $function$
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
    ELSIF r.state IN ('exporting', 'exported', 'copying', 'ready') THEN
      RAISE EXCEPTION 'release % already has exports or archive bytes (state %); purge it first (campfire dr purge %)', p_tag, r.state, p_tag;
    END IF;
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
$function$;

REVOKE ALL ON FUNCTION "public"."dr_enqueue_freeze"(text, jsonb, text, boolean, text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_export_begin (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '120s'
  AS $function$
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
      SELECT 'line_fits', count(*) FROM dr_line_fits f JOIN dr_spectra s ON s.tag = f.tag AND s.id = f.spectrum_id
      WHERE f.tag = p_tag AND s.program_slug = ANY (v_pub)
      UNION ALL
      SELECT 'photometry', count(*) FROM dr_catalog_matches ph
      JOIN dr_objects o ON o.tag = ph.tag AND o.id = ph.object_id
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
             'filters', COALESCE(agg.filters, '{}'::text[]),
             'n_targets', COALESCE(agg.n_targets, 0), 'n_spectra', COALESCE(agg.n_spectra, 0),
             'max_snr', agg.max_snr, 'max_exposure_time', agg.max_exposure_time,
             'photo_z', o.photo_z, 'photo_z_err_lo', o.photo_z_err_lo, 'photo_z_err_hi', o.photo_z_err_hi,
             'has_photometry', o.has_photometry,
             -- the anchor spectrum's id only when it is one of this program's
             -- the automatic redshift's source spectrum, only when it is one of
             -- the file's programs
             'z_source_spectrum_id', CASE WHEN EXISTS (
                 SELECT 1 FROM dr_spectra zs
                 JOIN dr_targets zt ON zt.tag = zs.tag AND zt.target_id = zs.target_id
                 WHERE zs.tag = o.tag AND zt.object_id = o.id
                   AND zs.id = o.z_source_spectrum_id AND zs.program_slug = ANY (v_progs)) THEN o.z_source_spectrum_id END,
             -- The redshift and grade are the collaboration's, as frozen,
             -- whichever spectra they rest on; redshift_source says whether the
             -- file's programs hold the evidence (dr_object_redshift_source).
             'redshift_auto', o.redshift_auto, 'redshift_inspected', o.redshift_inspected,
             'redshift', o.redshift, 'redshift_quality', o.redshift_quality,
             'inspected_used_auto', o.inspected_used_auto,
             'redshift_source', public.dr_object_redshift_source(p_tag, o.id, v_progs),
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
                               JOIN dr_targets rt ON rt.tag = rs.tag AND rt.target_id = rs.target_id
                               WHERE rs.tag = o.tag AND rt.object_id = o.id AND rs.program_slug = ANY (v_progs)
                                 AND rs.id = v))
               ELSE NULL::jsonb END)
    FROM dr_objects o
    LEFT JOIN LATERAL (
      SELECT count(*) AS n_spectra, count(DISTINCT s.target_id) AS n_targets,
             array_agg(DISTINCT s.grating ORDER BY s.grating) AS gratings,
             array_agg(DISTINCT s.filter ORDER BY s.filter) FILTER (WHERE s.filter IS NOT NULL) AS filters,
             array_agg(DISTINCT s.observation ORDER BY s.observation) AS observations,
             max(s.signal_to_noise) AS max_snr, max(s.exposure_time) AS max_exposure_time
      FROM dr_spectra s
      JOIN dr_targets t ON t.tag = s.tag AND t.target_id = s.target_id
      WHERE s.tag = o.tag AND t.object_id = o.id AND s.program_slug = ANY (v_progs)
    ) agg ON true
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
             'z_used', f.z_used, 'z_source', f.z_source, 'z_quality', f.z_quality,
             'z_fit', f.z_fit, 'z_fit_err', f.z_fit_err, 'dv', f.dv, 'dv_err', f.dv_err,
             'sigma_v', f.sigma_v, 'sigma_v_err', f.sigma_v_err, 'kin_source', f.kin_source,
             'n_lines', f.n_lines, 'n_detected', f.n_detected, 'n_broad', f.n_broad,
             'chi2', f.chi2, 'dof', f.dof, 'lines', public.lines_jsonb_of(f.spectrum_id, p_tag), 'fit_version', f.fit_version,
             'cfpipe_version', f.cfpipe_version, 'f_lsf', f.f_lsf,
             'spectrum_hash', f.spectrum_hash, 'spectrum_science_hash', f.spectrum_science_hash,
             'fitted_at', f.fitted_at, 'stale_redshift', f.stale_redshift, 'stale_spectrum', f.stale_spectrum)
    FROM dr_line_fits f
    JOIN dr_spectra s ON s.tag = f.tag AND s.id = f.spectrum_id
    WHERE f.tag = p_tag AND s.program_slug = ANY (v_progs)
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

CREATE OR REPLACE FUNCTION public.dr_field_product_types()
  RETURNS text[]
  LANGUAGE sql
  IMMUTABLE
  SET search_path TO 'public'
  AS $function$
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
  v_mismatch bigint;
  v_xmin bigint;
  v_missing text;
  v_err text;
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
        AND EXISTS (SELECT 1 FROM targets t JOIN spectra s ON s.target_id = t.target_id
                    WHERE t.object_id = o.id AND s.deploy_status = 'published' AND s.is_public);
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
    DELETE FROM dr_filter_options   WHERE tag = p_tag;
    DELETE FROM dr_exports          WHERE tag = p_tag;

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
      SELECT s.id, s.spectrum_id, s.program_slug, s.observation, s.target_id,
             t.field AS target_field, o.id AS obj_id, s.file_hash, s.science_hash,
             s.exposure_time, s.redshift_auto,
             CASE s.grating
               WHEN 'PRISM' THEN 0 WHEN 'G395M' THEN 1 WHEN 'G395H' THEN 2
               WHEN 'G235M' THEN 3 WHEN 'G235H' THEN 4 WHEN 'G140M' THEN 5
               WHEN 'G140H' THEN 6 ELSE 7 END AS prio
      FROM spectra s
      JOIN targets t ON t.target_id = s.target_id
      LEFT JOIN objects o ON o.id = t.object_id AND o.is_active
      WHERE comp.nirspec AND s.deploy_status = 'published'
    ),
    ev AS (
      -- Evidence programs per object: the programs of its published members
      -- (what the exports partition on; the live `programs` array may name a
      -- program whose only member here is a draft).
      SELECT p.obj_id, array_agg(DISTINCT p.program_slug ORDER BY p.program_slug) AS programs
      FROM pub p WHERE p.obj_id IS NOT NULL GROUP BY p.obj_id
    ),
    -- Auto-redshift source: the compute_object_redshift_auto rule, set-based,
    -- for the export's z_source_spectrum_id (the row itself keeps the live
    -- redshift_auto verbatim; disagreements are counted, not corrected).
    m AS (
      SELECT p.obj_id, p.id, p.redshift_auto AS z, p.exposure_time, p.prio
      FROM pub p WHERE p.obj_id IS NOT NULL AND p.redshift_auto IS NOT NULL
    ),
    pz AS (
      SELECT DISTINCT ON (obj_id) obj_id, z AS prism_z FROM m WHERE prio = 0
      ORDER BY obj_id, exposure_time DESC NULLS LAST, id
    ),
    base AS (
      SELECT DISTINCT ON (obj_id) obj_id, id, z FROM m
      ORDER BY obj_id, prio, exposure_time DESC NULLS LAST, id
    ),
    refined AS (
      SELECT DISTINCT ON (m.obj_id) m.obj_id, m.id, m.z
      FROM m JOIN pz ON pz.obj_id = m.obj_id
      WHERE m.prio BETWEEN 1 AND 6 AND abs(m.z - pz.prism_z) / (1.0 + pz.prism_z) < 0.01
      ORDER BY m.obj_id, m.prio, m.exposure_time DESC NULLS LAST, m.id
    ),
    zsrc AS (
      SELECT b.obj_id, COALESCE(rf.id, b.id) AS id, COALESCE(rf.z, b.z) AS z
      FROM base b LEFT JOIN refined rf ON rf.obj_id = b.obj_id
    ),
    mism AS (
      SELECT count(*) AS n
      FROM objects o JOIN ev ON ev.obj_id = o.id LEFT JOIN zsrc ON zsrc.obj_id = o.id
      WHERE o.redshift_auto IS DISTINCT FROM zsrc.z
    ),
    ins_spectra AS (
      INSERT INTO dr_spectra (tag, id, grating, fits_path, signal_to_noise, created_at, updated_at, target_id, thumbnail_svg_fnu, thumbnail_svg_flambda, file_hash, science_hash, file_size, exposure_time, crds_context, jwst_version, cfpipe_version, date_obs, reduced_at, redshift_auto, chi2_min, confidence, dq_flags, deploy_status, program_slug, observation, spectrum_id, search_text, is_public, filter)
      SELECT p_tag, s.id, s.grating, s.fits_path, s.signal_to_noise, s.created_at, s.updated_at, s.target_id, s.thumbnail_svg_fnu, s.thumbnail_svg_flambda, s.file_hash, s.science_hash, s.file_size, s.exposure_time, s.crds_context, s.jwst_version, s.cfpipe_version, s.date_obs, s.reduced_at, s.redshift_auto, s.chi2_min, s.confidence, s.dq_flags, s.deploy_status, s.program_slug, s.observation, s.spectrum_id, s.search_text, s.is_public, s.filter
      FROM spectra s JOIN pub p ON p.id = s.id
      RETURNING 1
    ),
    ins_targets AS (
      INSERT INTO dr_targets (tag, id, target_id, field, ra, dec, redshift_auto, redshift_quality, spectral_features, dq_flags, created_at, updated_at, redshift_inspected, last_inspected_at, last_inspected_by, max_snr, redshift, max_exposure_time, program_slug, observation, object_id, has_published_spectrum, is_public)
      SELECT p_tag, t.id, t.target_id, t.field, t.ra, t.dec, t.redshift_auto, t.redshift_quality, t.spectral_features, t.dq_flags, t.created_at, t.updated_at, t.redshift_inspected, t.last_inspected_at, t.last_inspected_by, t.max_snr, t.redshift, t.max_exposure_time, t.program_slug, t.observation, t.object_id, t.has_published_spectrum, t.is_public
      FROM targets t
      WHERE EXISTS (SELECT 1 FROM pub p WHERE p.target_id = t.target_id)
      RETURNING 1
    ),
    ins_objects AS (
      -- the active objects with a published member; verbatim row + extras
      INSERT INTO dr_objects (tag, id, object_id, field, ra, dec, created_at, n_targets, n_spectra, programs, gratings, observations, max_snr, max_exposure_time, photo_z, photo_z_err_lo, photo_z_err_hi, has_photometry, updated_at, redshift_auto, redshift_inspected, redshift_quality, inspected_used_auto, redshift, last_inspected_at, last_inspected_by_uuid, last_inspected_by, last_data_change_at, staleness_reason, reviewed_spectrum_ids, needs_review, version, is_active, has_published_spectrum, search_text, is_public, evidence_programs, z_source_spectrum_id)
      SELECT p_tag, o.id, o.object_id, o.field, o.ra, o.dec, o.created_at, o.n_targets, o.n_spectra, o.programs, o.gratings, o.observations, o.max_snr, o.max_exposure_time, o.photo_z, o.photo_z_err_lo, o.photo_z_err_hi, o.has_photometry, o.updated_at, o.redshift_auto, o.redshift_inspected, o.redshift_quality, o.inspected_used_auto, o.redshift, o.last_inspected_at, o.last_inspected_by_uuid, o.last_inspected_by, o.last_data_change_at, o.staleness_reason, o.reviewed_spectrum_ids, o.needs_review, o.version, o.is_active, o.has_published_spectrum, o.search_text, o.is_public,
             ev.programs, zsrc.id
      FROM objects o
      JOIN ev ON ev.obj_id = o.id
      LEFT JOIN zsrc ON zsrc.obj_id = o.id
      RETURNING 1
    ),
    ins_lines AS (
      INSERT INTO dr_line_fits (tag, spectrum_id, target_id, grating, program_slug, observation, z_used, z_source, z_quality, object_id, object_version, z_fit, z_fit_err, dv, dv_err, sigma_v, sigma_v_err, kin_source, n_lines, n_detected, n_broad, chi2, dof, fit_version, cfpipe_version, f_lsf, spectrum_hash, spectrum_science_hash, fitted_at, created_at, updated_at, stale_redshift, stale_spectrum)
      SELECT p_tag, f.spectrum_id, f.target_id, f.grating, f.program_slug, f.observation, f.z_used, f.z_source, f.z_quality, f.object_id, f.object_version, f.z_fit, f.z_fit_err, f.dv, f.dv_err, f.sigma_v, f.sigma_v_err, f.kin_source, f.n_lines, f.n_detected, f.n_broad, f.chi2, f.dof, f.fit_version, f.cfpipe_version, f.f_lsf, f.spectrum_hash, f.spectrum_science_hash, f.fitted_at, f.created_at, f.updated_at,
             -- stale_redshift is the live, trigger-maintained column since phase 2a
             -- (copied like every other live column); stale_spectrum is still
             -- evaluated in this snapshot
             f.stale_redshift,
             line_fit_stale_spectrum(p.file_hash, p.science_hash, f.spectrum_hash, f.spectrum_science_hash)
      FROM line_fits f
      JOIN pub p ON p.id = f.spectrum_id
      LEFT JOIN objects o ON o.id = p.obj_id
      RETURNING 1
    ),
    ins_slines AS (
      INSERT INTO dr_lines (tag, spectrum_id, line, component, wave_rest, flux, flux_err, snr, ew_rest, ew_rest_err, flags, blend_into, object_id, label, wave_obs, cont, cont_err, dv, dv_err, sigma_v, sigma_v_err, sigma_lsf_kms, complex, chi2, dof, npix, tied_to, members)
      SELECT p_tag, l.spectrum_id, l.line, l.component, l.wave_rest, l.flux, l.flux_err, l.snr, l.ew_rest, l.ew_rest_err, l.flags, l.blend_into, l.object_id, l.label, l.wave_obs, l.cont, l.cont_err, l.dv, l.dv_err, l.sigma_v, l.sigma_v_err, l.sigma_lsf_kms, l.complex, l.chi2, l.dof, l.npix, l.tied_to, l.members
      FROM lines l JOIN pub p ON p.id = l.spectrum_id
      RETURNING 1
    ),
    phot AS MATERIALIZED (
      -- cross-match rows of the frozen objects in the SELECTED catalogs
      SELECT ph.id
      FROM catalog_matches ph
      JOIN ev ON ev.obj_id = ph.object_id
      WHERE (ph.field || '/' || ph.catalog_name) = ANY (comp.photometry)
    ),
    ins_phot AS (
      INSERT INTO dr_catalog_matches (tag, id, object_id, field, ra, dec, catalog_name, catalog_id, match_distance_arcsec, photo_z, photo_z_err_lo, photo_z_err_hi, has_pz, created_at, updated_at)
      SELECT p_tag, ph.id, ph.object_id, ph.field, ph.ra, ph.dec, ph.catalog_name, ph.catalog_id, ph.match_distance_arcsec, ph.photo_z, ph.photo_z_err_lo, ph.photo_z_err_hi, ph.has_pz, ph.created_at, ph.updated_at
      FROM catalog_matches ph JOIN phot ON phot.id = ph.id
      RETURNING 1
    ),
    ins_bands AS (
      INSERT INTO dr_photometry (tag, match_id, band, flux, flux_err, wav, snr, mag, object_id, wav_min, wav_max)
      SELECT p_tag, b.match_id, b.band, b.flux, b.flux_err, b.wav, b.snr, b.mag, b.object_id, b.wav_min, b.wav_max
      FROM photometry b JOIN phot ON phot.id = b.match_id
      RETURNING 1
    ),
    ins_nircam AS (
      INSERT INTO dr_mosaics (tag, id, field, tile, filter, pixel_scale, extension, epoch, file_path, created_at, file_size, deploy_status, deployment_id, instrument)
      SELECT p_tag, ni.id, ni.field, ni.tile, ni.filter, ni.pixel_scale, ni.extension, ni.epoch, ni.file_path, ni.created_at, ni.file_size, ni.deploy_status, ni.deployment_id, ni.instrument
      FROM mosaics ni
      -- one instrument's mosaics per component: `nircam/<field>` never takes
      -- the field's HST mosaics, which are `acswfc/<field>` / `wfc3ir/<field>`
      WHERE ni.deploy_status = 'published' AND ni.field = ANY (comp.fields)
        AND (ni.instrument || '/' || ni.field) = ANY (comp.imaging)
      RETURNING 1
    ),
    ins_fields AS (
      -- the NIRCam components and the fields of the frozen targets
      INSERT INTO dr_fields (tag, name, display_name, filters, tiles, fiducial_tiles, epochs, programs, jwst_program_ids, file_globs, center_ra, center_dec, config, coverage_area_arcmin2, coverage_area_deg2, expmap_pixel_scale_arcsec, instrument_coverage, latest_deployment_id, created_at, config_hash, config_updated_at, retired_at)
      SELECT p_tag, f.name, f.display_name, f.filters, f.tiles, f.fiducial_tiles, f.epochs, f.programs, f.jwst_program_ids, f.file_globs, f.center_ra, f.center_dec, f.config, f.coverage_area_arcmin2, f.coverage_area_deg2, f.expmap_pixel_scale_arcsec, f.instrument_coverage, f.latest_deployment_id, f.created_at, f.config_hash, f.config_updated_at, f.retired_at
      FROM fields f
      WHERE f.name = ANY (comp.fields)
         OR EXISTS (SELECT 1 FROM pub p WHERE p.target_field = f.name)
      RETURNING 1
    ),
    ins_members AS (
      INSERT INTO dr_manifest (tag, storage_key, component, program_slug, field, product_type,
                              spectrum_id, backend, bucket, content_hash, science_hash, size_bytes,
                              registry_id)
      -- NIRSpec finals + the sidecars registered with a spectrum_id, joined
      -- FROM the published spectra.
      SELECT p_tag, so.storage_key, 'nirspec', p.program_slug, NULL, so.product_type,
             p.spectrum_id, so.backend, so.bucket, so.content_hash, so.science_hash,
             so.size_bytes, so.id
      FROM pub p
      JOIN storage_objects so ON so.spectrum_id = p.spectrum_id
      -- members are the OSN data-bucket rows (where every data product lives
      -- and what the byte pass archives): a legacy R2 twin of the same key is
      -- never picked by plan order (Codex on #599)
      WHERE so.root = 'live' AND so.status = 'active' AND so.backend = 'osn' AND so.bucket = 'data'
        AND so.product_type IN ('nirspec_spec', 'spectrum_json', 'spectrum_1d_json', 'zfit',
                                'nirspec_lines', 'nirspec_lines_json')
      UNION ALL
      -- The zfit / line-fit sidecars deploy registered WITHOUT a spectrum_id
      -- (every zfit, nirspec_lines and nirspec_lines_json row in production on
      -- 2026-10-12): the layout puts them next to the spectrum under the same
      -- base name (<base>_spec.fits -> <base>_zfit.json, _lines.fits,
      -- _lines.json), so derive the key from the spectrum's registry row.
      SELECT p_tag, so.storage_key, 'nirspec', c.program_slug, NULL, so.product_type,
             c.spectrum_id, so.backend, so.bucket, so.content_hash, so.science_hash,
             so.size_bytes, so.id
      FROM (
        SELECT p.spectrum_id, p.program_slug, p.observation,
               regexp_replace(spec.storage_key, '_spec\.fits$', '') || sfx AS key
        FROM pub p
        JOIN storage_objects spec ON spec.spectrum_id = p.spectrum_id
                                 AND spec.product_type = 'nirspec_spec'
                                 AND spec.root = 'live' AND spec.status = 'active'
                                 AND spec.backend = 'osn' AND spec.bucket = 'data'
        CROSS JOIN unnest(ARRAY['_zfit.json', '_lines.fits', '_lines.json']) AS sfx
      ) c
      JOIN storage_objects so ON so.storage_key = c.key
      WHERE so.spectrum_id IS NULL AND so.root = 'live' AND so.status = 'active'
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
           pg_snapshot_xmin(pg_current_snapshot())::text::bigint
      INTO v_n_spectra, v_n_objects, v_n_lines, v_n_phot, v_n_manifest,
           v_n_targets, v_n_slines, v_n_bands, v_n_nircam, v_n_fields, v_mismatch, v_xmin;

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
            JOIN dr_catalog_matches ph ON ph.tag = b.tag AND ph.id = b.match_id
            JOIN dr_objects o ON o.tag = ph.tag AND o.id = ph.object_id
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
    SELECT string_agg(d.spectrum_id, ', ' ORDER BY d.spectrum_id) INTO v_missing
    FROM dr_spectra d
    WHERE d.tag = p_tag
      AND NOT EXISTS (SELECT 1 FROM dr_manifest m
                      WHERE m.tag = p_tag AND m.spectrum_id = d.spectrum_id AND m.product_type = 'nirspec_spec'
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

    UPDATE dr_releases
       SET state = 'frozen',
           frozen_at = now(),
           -- The requester of THIS freeze (a refreeze by another admin is theirs).
           frozen_by = COALESCE(auth.uid(), r.freeze_requested_by, r.created_by),
           freeze_duration_ms = (extract(epoch FROM clock_timestamp() - v_t0) * 1000)::int,
           snapshot_xmin = v_xmin,
           counts = jsonb_build_object(
             'spectra', v_n_spectra, 'objects', v_n_objects, 'line_fits', v_n_lines,
             'photometry', v_n_phot, 'manifest', v_n_manifest,
             'targets', v_n_targets, 'spectrum_lines', v_n_slines, 'photometry_bands', v_n_bands,
             'mosaics', v_n_nircam, 'fields', v_n_fields,
             -- objects whose live redshift_auto is not the in-snapshot anchor's
             -- value (informational; the row keeps the live value)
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
                                                      AND t.component = split_part(t.component, '/', 1) || '/' || f.name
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
             -- program, proprietary ones included, which only their members
             -- can read; the release page shows these.
             'public', (SELECT jsonb_build_object(
                          'programs', cardinality(pp.slugs),
                          'spectra', (SELECT count(*) FROM dr_spectra s WHERE s.tag = p_tag AND s.program_slug = ANY (pp.slugs)),
                          'objects', (SELECT count(*) FROM dr_objects o WHERE o.tag = p_tag AND o.evidence_programs && pp.slugs),
                          'bytes', (SELECT COALESCE(sum(m.size_bytes), 0) FROM dr_manifest m
                                    WHERE m.tag = p_tag AND m.component <> 'page' AND m.program_slug = ANY (pp.slugs)))
                        FROM (SELECT dr_public_programs(p_tag) AS slugs) pp),
             'nirspec_fields', (SELECT count(DISTINCT t.field) FROM dr_spectra s
                                JOIN dr_targets t ON t.tag = s.tag AND t.target_id = s.target_id
                                WHERE s.tag = p_tag)),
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

CREATE OR REPLACE FUNCTION public.dr_index_begin (
  p_tag        text,
  p_kind       text,
  p_data_model text,
  p_tables     jsonb,
  p_source     jsonb DEFAULT '{}'::jsonb
)
  RETURNS text
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '120s'
  AS $function$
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
  FOR t IN SELECT value FROM jsonb_array_elements(p_tables) LOOP
    v_table := t->>'name';
    IF v_table IS NULL OR v_table !~ '^[a-z][a-z0-9_]{0,62}$' OR v_table = ANY (v_seen) THEN
      RAISE EXCEPTION 'bad or repeated table name %', coalesce(v_table, '(null)');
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
      v_type := CASE c->>'type' WHEN 'int64' THEN 'bigint' WHEN 'float64' THEN 'double precision'
                                WHEN 'bool' THEN 'boolean' WHEN 'string' THEN 'text' WHEN 'list' THEN 'text[]' END;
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
  END LOOP;
  EXECUTE format('COMMENT ON SCHEMA %I IS %L', v_schema,
                 format('CAMPFIRE data release %s (data model %s): its tables as published. Read-only.', p_tag, p_data_model));

  INSERT INTO dr_index_schemas (tag, kind, schema_name, data_model, state, tables, source)
  VALUES (p_tag, p_kind, v_schema, p_data_model, 'loading', v_registry, COALESCE(p_source, '{}'::jsonb));
  RETURN v_schema;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_index_begin"(text, text, text, jsonb, jsonb) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_index_drop (
  p_tag  text,
  p_kind text
)
  RETURNS text[]
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
BEGIN
  PERFORM dr_require_admin();
  IF p_kind IS NULL THEN RAISE EXCEPTION 'p_kind is required'; END IF;
  RETURN dr_index_drop_internal(p_tag, p_kind);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_index_drop"(text, text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_index_drop_internal (
  p_tag  text,
  p_kind text DEFAULT NULL::text
)
  RETURNS text[]
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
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
$function$;

REVOKE ALL ON FUNCTION "public"."dr_index_drop_internal"(text, text) FROM PUBLIC, "anon", "authenticated";

CREATE OR REPLACE FUNCTION public.dr_index_load (
  p_tag   text,
  p_kind  text,
  p_table text,
  p_rows  jsonb
)
  RETURNS integer
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '120s'
  AS $function$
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
$function$;

REVOKE ALL ON FUNCTION "public"."dr_index_load"(text, text, text, jsonb) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_index_reader_grants (
  p_tag text
)
  RETURNS void
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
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
$function$;

REVOKE ALL ON FUNCTION "public"."dr_index_reader_grants"(text) FROM PUBLIC, "anon", "authenticated";

CREATE OR REPLACE FUNCTION public.dr_index_reject_write()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SET search_path TO 'public', 'pg_temp'
  AS $function$
BEGIN
  RAISE EXCEPTION '%.% belongs to a sealed data release and cannot be changed', TG_TABLE_SCHEMA, TG_TABLE_NAME
    USING ERRCODE = 'read_only_sql_transaction';
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_index_reject_write"() FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_index_schema_name (
  p_tag  text,
  p_kind text
)
  RETURNS text
  LANGUAGE sql
  IMMUTABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT CASE p_kind WHEN 'snapshot' THEN 'snap_' ELSE 'rel_' END
         || btrim(regexp_replace(lower(p_tag), '[^a-z0-9]+', '_', 'g'), '_');
$function$;

REVOKE ALL ON FUNCTION "public"."dr_index_schema_name"(text, text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_index_seal (
  p_tag  text,
  p_kind text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '600s'
  AS $function$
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

  UPDATE dr_index_schemas SET state = 'sealed', sealed_at = now() WHERE tag = p_tag AND kind = p_kind;
  PERFORM dr_index_reader_grants(p_tag);
  RETURN jsonb_build_object('tag', p_tag, 'schema', i.schema_name, 'data_model', i.data_model, 'rows', v_counts);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_index_seal"(text, text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_member_pool (
  p_program_slug    text,
  p_public_programs text[]
)
  RETURNS text
  LANGUAGE sql
  IMMUTABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT CASE WHEN p_program_slug IS NULL OR p_program_slug = ANY (p_public_programs) THEN 'public' ELSE 'archive' END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_member_pool"(text, text[]) FROM PUBLIC, "anon", "authenticated";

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
  WITH o AS (
    SELECT d.redshift::numeric(10,6) AS z, d.redshift_inspected, d.inspected_used_auto, d.reviewed_spectrum_ids,
           d.z_source_spectrum_id, d.evidence_programs
    FROM dr_objects d WHERE d.tag = p_tag AND d.id = p_object_id
  ),
  m AS (   -- the object's frozen spectra; in_release: of a program the release holds
    SELECT s.id, s.spectrum_id AS name, s.redshift_auto, s.program_slug = ANY (p_programs) AS in_release
    FROM dr_targets t JOIN dr_spectra s ON s.tag = t.tag AND s.target_id = t.target_id
    WHERE t.tag = p_tag AND t.object_id = p_object_id
  ),
  f AS (
    SELECT o.*,
           -- an automatic value: never inspected, or accepted as it was at sign-off
           (o.redshift_inspected IS NULL OR o.inspected_used_auto) AS automatic,
           -- the spectrum that carries exactly this value, the freeze's own choice first
           -- (objects.redshift keeps six decimals; a spectrum's automatic
           -- redshift is compared at that precision)
           (SELECT m.name FROM m WHERE m.in_release AND round(m.redshift_auto::numeric, 6) = o.z
            ORDER BY (m.id = o.z_source_spectrum_id) DESC, m.id LIMIT 1) AS carried_by,
           EXISTS (SELECT 1 FROM m WHERE NOT m.in_release AND round(m.redshift_auto::numeric, 6) = o.z) AS carried_outside,
           EXISTS (SELECT 1 FROM m WHERE m.in_release AND o.z > -1
                     AND abs(m.redshift_auto - o.z::double precision) / (1.0 + o.z::double precision) < 0.01) AS release_agrees,
           CASE WHEN COALESCE(cardinality(o.reviewed_spectrum_ids), 0) > 0
                THEN EXISTS (SELECT 1 FROM unnest(o.reviewed_spectrum_ids) v
                             WHERE NOT EXISTS (SELECT 1 FROM m WHERE m.in_release AND m.id = v))
                ELSE NOT (o.evidence_programs <@ p_programs) END AS outside_in_view
    FROM o
  )
  SELECT CASE
           WHEN f.z IS NULL THEN NULL
           WHEN f.automatic AND f.carried_by IS NOT NULL THEN f.carried_by
           WHEN f.automatic AND f.carried_outside THEN 'external'
           -- never inspected, and no spectrum carries the value
           WHEN f.redshift_inspected IS NULL THEN CASE WHEN f.evidence_programs <@ p_programs THEN NULL ELSE 'external' END
           -- set by an inspector
           WHEN f.outside_in_view AND NOT f.release_agrees THEN 'external'
           ELSE 'manual'
         END
  FROM f;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_object_redshift_source"(text, integer, text[]) FROM PUBLIC, "anon", "authenticated";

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
  INSERT INTO dr_manifest (tag, storage_key, component, program_slug, field, product_type, spectrum_id,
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

CREATE OR REPLACE FUNCTION public.dr_parse_components (
  p_components jsonb,
  OUT          nirspec boolean,
  OUT          fields text[],
  OUT          photometry text[],
  OUT          imaging text[]
)
  RETURNS record
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public'
  AS $function$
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
           'name', (SELECT p.program_name FROM programs p WHERE p.slug = t.program_slug),
           'cfpipe_versions', t.versions, 'crds_contexts', t.contexts)), '{}'::jsonb)
  FROM (SELECT s.program_slug, count(*) AS n,
               COALESCE(jsonb_agg(DISTINCT s.cfpipe_version) FILTER (WHERE s.cfpipe_version IS NOT NULL), '[]'::jsonb) AS versions,
               COALESCE(jsonb_agg(DISTINCT s.crds_context) FILTER (WHERE s.crds_context IS NOT NULL), '[]'::jsonb) AS contexts
        FROM dr_spectra s
        WHERE s.tag = p_tag AND s.program_slug = ANY (dr_public_programs(p_tag))
        GROUP BY s.program_slug) t;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_program_roster"(text) FROM PUBLIC, "anon", "authenticated";

CREATE OR REPLACE FUNCTION public.dr_public_programs (
  p_tag text
)
  RETURNS text[]
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT COALESCE(array_agg(t.program_slug ORDER BY t.program_slug), '{}'::text[])
  FROM (SELECT s.program_slug FROM dr_spectra s WHERE s.tag = p_tag
        GROUP BY s.program_slug HAVING bool_and(s.is_public)) t;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_public_programs"(text) FROM PUBLIC, "anon", "authenticated";

CREATE OR REPLACE FUNCTION public.dr_publish (
  p_tag          text,
  p_doi          text DEFAULT NULL::text,
  p_known_issues text DEFAULT NULL::text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
  v_state text;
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
  IF r.state <> 'withdrawn' THEN
    v_state := dr_derive_state(p_tag);
    IF v_state IS DISTINCT FROM 'ready' THEN
      RAISE EXCEPTION 'release % is % (publish needs ready: every export file built and every member archived)', p_tag, v_state;
    END IF;
  END IF;
  UPDATE dr_releases
     SET state = 'published', published_at = now(), published_by = auth.uid(),
         doi = COALESCE(p_doi, doi), known_issues = COALESCE(p_known_issues, known_issues),
         withdrawn_at = NULL, withdrawn_by = NULL, updated_at = now()
   WHERE tag = p_tag;
  -- an index built before publication opens to the public roles now
  PERFORM dr_index_reader_grants(p_tag);
  INSERT INTO deploy_events (actor, action, affected_count, metadata)
  VALUES (auth.uid(), 'publish_dr', COALESCE((r.counts->>'spectra')::int, 0),
          jsonb_build_object('dr_tag', p_tag, 'doi', COALESCE(p_doi, r.doi), 'state_before', r.state));
  RETURN (SELECT to_jsonb(x) - 'snapshot_xmin' FROM dr_releases x WHERE x.tag = p_tag);
END;
$function$;

CREATE OR REPLACE FUNCTION public.dr_purge_archive_plan (
  p_tag      text,
  p_after_id bigint  DEFAULT 0,
  p_limit    integer DEFAULT 1000
)
  RETURNS TABLE (
    id                bigint,
    backend           text,
    bucket            text,
    storage_key       text,
    content_hash      text,
    size_bytes        bigint,
    stored_size_bytes bigint,
    product_type      text,
    status            text
  )
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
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
$function$;

CREATE OR REPLACE FUNCTION public.dr_purge_release (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '300s'
  AS $function$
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
  DELETE FROM dr_filter_options   WHERE tag = p_tag;
  DELETE FROM dr_exports          WHERE tag = p_tag; GET DIAGNOSTICS n_exports = ROW_COUNT;
  PERFORM dr_index_drop_internal(p_tag);      -- its index schema goes with it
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
$function$;

CREATE OR REPLACE FUNCTION public.dr_query_schema_listed (
  p_schema text
)
  RETURNS boolean
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT EXISTS (
    SELECT 1 FROM dr_index_schemas i JOIN dr_releases r ON r.tag = i.tag
    WHERE i.schema_name = p_schema AND i.state = 'sealed' AND r.state IN ('published', 'retired'));
$function$;

REVOKE ALL ON FUNCTION "public"."dr_query_schema_listed"(text) FROM PUBLIC, "anon";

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
      'counts', r.counts, 'error', r.error)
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
      AND NOT EXISTS (SELECT 1 FROM spectra s WHERE s.spectrum_id = so.spectrum_id)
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

CREATE OR REPLACE FUNCTION public.dr_retire (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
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
$function$;

REVOKE ALL ON FUNCTION "public"."dr_retire"(text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_retire_archive_plan (
  p_tag      text,
  p_after_id bigint  DEFAULT 0,
  p_limit    integer DEFAULT 1000
)
  RETURNS TABLE (
    id                bigint,
    backend           text,
    bucket            text,
    storage_key       text,
    content_hash      text,
    size_bytes        bigint,
    stored_size_bytes bigint,
    product_type      text,
    status            text
  )
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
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
$function$;

REVOKE ALL ON FUNCTION "public"."dr_retire_archive_plan"(text, bigint, integer) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_retired_product_types()
  RETURNS text[]
  LANGUAGE sql
  IMMUTABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  SELECT ARRAY['nircam_mosaic', 'nircam_expmap',
               'miri_mosaic', 'miri_expmap',
               'acswfc_mosaic', 'acswfc_expmap',
               'wfc3ir_mosaic', 'wfc3ir_expmap']::text[];
$function$;

REVOKE ALL ON FUNCTION "public"."dr_retired_product_types"() FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_schema_neighbors (
  p_schema    text,
  p_table     text,
  p_tree      jsonb,
  p_sort      text,
  p_direction text,
  p_name_col  text,
  p_name      text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  cols jsonb;
  v_key text[];
  v_sort text;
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
  v_order := format('%s %s NULLS LAST, %s', public.dr_schema_sort_sql(p_schema, p_table, v_sort) ->> 'expr', CASE WHEN lower(COALESCE(p_direction, 'asc')) = 'desc' THEN 'DESC' ELSE 'ASC' END,
                    (SELECT string_agg(format('r.%I', k), ', ' ORDER BY ord) FROM unnest(v_key) WITH ORDINALITY AS k(k, ord)));
  EXECUTE format(
    'SELECT jsonb_build_object(''prev'', q.prev, ''next'', q.next, ''index'', q.n, ''total'', q.total) FROM ('
    '  SELECT r.%3$I AS name, lag(r.%3$I) OVER w AS prev, lead(r.%3$I) OVER w AS next, row_number() OVER w AS n, count(*) OVER () AS total'
    '  FROM %1$I.%2$I r WHERE (%4$s) WINDOW w AS (ORDER BY %5$s)) q WHERE q.name = %6$L LIMIT 1',
    p_schema, p_table, p_name_col, v_where, v_order, p_name) INTO v_out;
  RETURN v_out;
EXCEPTION
  WHEN data_exception THEN
    IF SQLSTATE = '22023' THEN RAISE; END IF;
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'release_query: invalid value: ' || SQLERRM;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_schema_neighbors"(text, text, jsonb, text, text, text, text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_schema_query (
  p_schema    text,
  p_table     text,
  p_tree      jsonb,
  p_sort      text,
  p_direction text,
  p_limit     integer,
  p_after     jsonb,
  p_count     boolean,
  p_offset    integer
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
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

  EXECUTE format(
    'SELECT COALESCE(jsonb_agg(q.j ORDER BY q.n), ''[]''::jsonb) FROM ('
    '  SELECT to_jsonb(r) AS j, row_number() OVER (ORDER BY %3$s) AS n FROM %1$I.%2$I r WHERE (%4$s) AND %5$s ORDER BY %3$s LIMIT %6$s OFFSET %7$s) q',
    p_schema, p_table, v_order, v_where, v_page, p_limit + 1, v_offset) INTO v_rows;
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
$function$;

REVOKE ALL ON FUNCTION "public"."dr_schema_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_schema_sort_sql (
  p_schema text,
  p_table  text,
  p_sort   text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  wl jsonb := public.release_query_whitelist(p_schema);
  m text[];
  v_tmpl text;
BEGIN
  IF p_sort !~ ':' THEN
    IF wl -> p_table ->> p_sort IS NULL OR wl -> p_table ->> p_sort NOT IN ('num', 'int', 'text', 'bool', 'bits', 'ts') THEN
      RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: %s cannot be sorted by %s', p_table, p_sort);
    END IF;
    RETURN jsonb_build_object('expr', format('r.%I', p_sort), 'column', p_sort);
  END IF;
  m := regexp_match(p_sort, '^(max|min):([a-z_]+)\.([a-z0-9_]+)(?:/([a-z0-9_]+))?(?::([a-z0-9_]+)=(.{1,100}))?$');
  IF m IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('release_query: not a sort: %s', left(p_sort, 80));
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
$function$;

REVOKE ALL ON FUNCTION "public"."dr_schema_sort_sql"(text, text, text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_set_authors (
  p_tag     text,
  p_authors jsonb
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  v_clean jsonb;
BEGIN
  PERFORM dr_require_admin();
  IF NOT EXISTS (SELECT 1 FROM dr_releases WHERE tag = p_tag) THEN
    RAISE EXCEPTION 'no release %', p_tag;
  END IF;
  IF p_authors IS NULL OR jsonb_typeof(p_authors) <> 'array' THEN
    RAISE EXCEPTION 'p_authors must be a JSON array of {name}';
  END IF;
  IF jsonb_array_length(p_authors) > 200 THEN
    RAISE EXCEPTION 'at most 200 authors (got %)', jsonb_array_length(p_authors);
  END IF;
  IF EXISTS (SELECT 1 FROM jsonb_array_elements(p_authors) x
             WHERE jsonb_typeof(x) <> 'object' OR btrim(coalesce(x->>'name', '')) = '' OR length(x->>'name') > 200) THEN
    RAISE EXCEPTION 'every author is an object {name} with a name of 1 to 200 characters';
  END IF;
  SELECT COALESCE(jsonb_agg(jsonb_build_object('name', btrim(x.a->>'name')) ORDER BY x.ord), '[]'::jsonb)
    INTO v_clean
    FROM jsonb_array_elements(p_authors) WITH ORDINALITY AS x(a, ord);
  UPDATE dr_releases SET authors = v_clean, updated_at = now() WHERE tag = p_tag;
  RETURN jsonb_build_object('tag', p_tag, 'authors', v_clean);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_set_authors"(text, jsonb) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_set_changes (
  p_tag     text,
  p_changes jsonb
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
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
$function$;

REVOKE ALL ON FUNCTION "public"."dr_set_changes"(text, jsonb) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_snapshot_build (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '900s'
  AS $function$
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
  v_schema := dr_snapshot_prepare(p_tag);

  -- the frozen tables, without `tag`; programs and observations as they are
  -- today for the programs and observations of the frozen spectra
  FOR src IN
    SELECT * FROM (VALUES
      (1, 'dr_objects', 'objects'), (2, 'dr_targets', 'targets'), (3, 'dr_spectra', 'spectra'),
      (4, 'dr_line_fits', 'line_fits'), (5, 'dr_lines', 'lines'),
      (6, 'dr_catalog_matches', 'catalog_matches'), (7, 'dr_photometry', 'photometry'),
      (8, 'dr_manifest', 'manifest'), (9, 'programs', 'programs'), (10, 'observations', 'observations')
    ) AS v(ord, source, name) ORDER BY ord
  LOOP
    SELECT string_agg(format('%I', a.attname), ', ' ORDER BY a.attnum) INTO v_cols
    FROM pg_attribute a
    WHERE a.attrelid = ('public.' || src.source)::regclass AND a.attnum > 0 AND NOT a.attisdropped
      AND NOT (src.source LIKE 'dr\_%' AND a.attname = 'tag');
    EXECUTE format('CREATE TABLE %I.%I AS SELECT %s FROM public.%I t WHERE %s', v_schema, src.name, v_cols, src.source,
      CASE src.source
        WHEN 'programs' THEN format('t.slug IN (SELECT DISTINCT s.program_slug FROM %I.spectra s)', v_schema)
        WHEN 'observations' THEN format('t.name IN (SELECT DISTINCT s.observation FROM %I.spectra s)', v_schema)
        ELSE format('t.tag = %L', p_tag) END);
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
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_build"(text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_snapshot_describe (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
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
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_describe"(text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_snapshot_dump_page (
  p_tag    text,
  p_table  text,
  p_offset bigint,
  p_limit  integer
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '120s'
  AS $function$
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
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_dump_page"(text, text, bigint, integer) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_snapshot_dump_set (
  p_tag  text,
  p_dump jsonb
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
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
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_dump_set"(text, jsonb) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_snapshot_prepare (
  p_tag text
)
  RETURNS text
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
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
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_prepare"(text) FROM PUBLIC, "anon", "authenticated";

CREATE OR REPLACE FUNCTION public.dr_snapshot_restore_begin (
  p_tag    text,
  p_tables jsonb,
  p_source jsonb DEFAULT '{}'::jsonb
)
  RETURNS text
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '120s'
  AS $function$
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
                            'photometry', 'programs', 'spectra', 'targets'] THEN
    RAISE EXCEPTION 'a snapshot holds exactly the ten catalog tables';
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
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_restore_begin"(text, jsonb, jsonb) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.dr_snapshot_restore_seal (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '900s'
  AS $function$
BEGIN
  PERFORM dr_require_admin();
  RETURN dr_snapshot_seal_internal(p_tag);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_restore_seal"(text) FROM PUBLIC, "anon";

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
  WHERE i.tag = p_tag AND i.kind = 'snapshot' AND i.state = 'sealed' AND r.state IN ('published', 'retired');
$function$;

REVOKE ALL ON FUNCTION "public"."dr_snapshot_schema"(text) FROM PUBLIC, "anon";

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
                            'photometry', 'programs', 'spectra', 'targets'] THEN
    RAISE EXCEPTION 'the snapshot of % does not hold the ten catalog tables', p_tag;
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
        AND a.attname IN ('id', 'object_id', 'target_id', 'spectrum_id', 'match_id', 'program_slug', 'observation', 'storage_key')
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
      ('line_fits', format('EXISTS (SELECT 1 FROM %I.spectra s WHERE s.id = line_fits.spectrum_id)', i.schema_name)),
      ('lines',     format('EXISTS (SELECT 1 FROM %I.spectra s WHERE s.id = lines.spectrum_id)', i.schema_name)),
      ('catalog_matches', format('%s AND object_id IS NOT NULL AND EXISTS (SELECT 1 FROM %I.objects o WHERE o.id = catalog_matches.object_id)', c_member, i.schema_name)),
      ('photometry', format('EXISTS (SELECT 1 FROM %I.catalog_matches p WHERE p.id = photometry.match_id)', i.schema_name)),
      ('programs',  format('%s AND slug = ANY(%s::text[])', c_member, c_slugs)),
      ('observations', format('%s AND program_slug = ANY(%s::text[])', c_member, c_slugs))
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

REVOKE ALL ON FUNCTION "public"."dr_snapshot_seal_internal"(text) FROM PUBLIC, "anon", "authenticated";

CREATE OR REPLACE FUNCTION public.dr_visible_tags()
  RETURNS text[]
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public'
  AS $function$
  SELECT COALESCE(array_agg(r.tag), '{}'::text[])
  FROM dr_releases r
  WHERE r.state IN ('published', 'retired') OR (SELECT public.is_admin());
$function$;

CREATE OR REPLACE FUNCTION public.dr_withdraw (
  p_tag    text,
  p_reason text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
DECLARE
  r dr_releases%ROWTYPE;
BEGIN
  PERFORM dr_require_admin();
  IF p_reason IS NULL OR length(btrim(p_reason)) = 0 THEN
    RAISE EXCEPTION 'a withdrawal needs a reason (it is recorded in known_issues)';
  END IF;
  SELECT * INTO r FROM dr_releases WHERE tag = p_tag FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no release %', p_tag; END IF;
  IF r.state <> 'published' THEN
    RAISE EXCEPTION 'release % is % (only a published release is withdrawn; dr purge removes an unpublished one)', p_tag, r.state;
  END IF;
  UPDATE dr_releases
     SET state = 'withdrawn', withdrawn_at = now(), withdrawn_by = auth.uid(),
         known_issues = concat_ws(E'\n', known_issues,
                                  'Withdrawn ' || to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD') || ': ' || btrim(p_reason)),
         updated_at = now()
   WHERE tag = p_tag;
  -- the public roles lose the release's index schema with the release
  PERFORM dr_index_reader_grants(p_tag);
  INSERT INTO deploy_events (actor, action, affected_count, metadata)
  VALUES (auth.uid(), 'withdraw_dr', 0, jsonb_build_object('dr_tag', p_tag, 'reason', btrim(p_reason)));
  RETURN (SELECT to_jsonb(x) - 'snapshot_xmin' FROM dr_releases x WHERE x.tag = p_tag);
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
    IF OLD.object_id IS DISTINCT FROM NEW.object_id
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
       OR OLD.last_data_change_at IS DISTINCT FROM NEW.last_data_change_at
       OR OLD.staleness_reason IS DISTINCT FROM NEW.staleness_reason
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

CREATE OR REPLACE FUNCTION public.get_adjacent_objects (
  p_current_object_id     text,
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
  p_sort_column           text             DEFAULT 'object_id'::text,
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
    prev_object_id text,
    next_object_id text,
    current_index  bigint,
    total_count    bigint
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
    'object_id', 'field', 'ra', 'dec', 'redshift', 'redshift_quality',
    'n_targets', 'n_spectra', 'max_snr', 'max_exposure_time', 'photo_z'
  ) OR (p_sort_column = 'distance' AND v_coord_search_active)
    OR (p_sort_column = 'line_snr' AND p_line IS NOT NULL)
    OR (p_sort_column IN ('band_mag', 'band_snr') AND p_band IS NOT NULL)
    OR public.measurement_sort_key(p_sort_column, p_line_columns, p_band_columns) IS NOT NULL) THEN
    p_sort_column := 'object_id';
  END IF;
  IF v_coord_search_active AND p_sort_column = 'object_id' AND p_sort_direction = 'asc' THEN
    p_sort_column := 'distance';
    p_sort_direction := 'asc';
  END IF;
  v_sort_is_text := p_sort_column IN ('object_id', 'field');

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
      o.object_id,
      CASE p_sort_column
        WHEN 'object_id' THEN o.object_id WHEN 'field' THEN o.field ELSE NULL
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
    LEFT JOIN public.object_band_values(p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max, p_program_slugs, p_include_unpublished) bv ON bv.object_id = o.id
    -- line values ('Line S/N' column + line_snr sort key): one caller-scoped scan per statement, hash-joined; NULLs when no line filter is active (#619)
    LEFT JOIN public.object_line_values(p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false), p_program_slugs, p_include_unpublished) lv ON lv.object_id = o.id
    LEFT JOIN public.object_line_columns(p_line_columns, COALESCE(p_line_include_stale, false), p_program_slugs, p_include_unpublished) lc ON lc.object_id = o.id
    LEFT JOIN public.object_band_columns(p_band_columns, p_program_slugs, p_include_unpublished) bc ON bc.object_id = o.id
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
            AND o.id = ANY(v_grating_object_ids))
        OR (v_gratings_mode = 'all' AND o.gratings @> p_gratings
            AND o.id = ANY(v_grating_object_ids))
        OR (v_gratings_mode = 'none' AND (NOT o.gratings && p_gratings
            OR NOT (o.id = ANY(v_grating_object_ids))))
      )
      AND (
        NOT v_observation_filter_active
        -- Issue #491: the o.observations && test is an index-backed pre-filter
        -- only (deploy-time aggregate over ALL member targets, unpublished and
        -- inaccessible programs included); the viewer-visible decision is the
        -- hashed = ANY over the once-per-call v_observation_object_ids — see
        -- objects_matching_observation_filter() for the invariants.
        OR (o.observations && p_observations
            AND o.id = ANY(v_observation_object_ids))
      )
      AND (p_redshift_quality IS NULL OR array_length(p_redshift_quality, 1) IS NULL OR o.redshift_quality = ANY(p_redshift_quality))
      AND (p_redshift_min IS NULL OR o.redshift >= p_redshift_min)
      AND (p_redshift_max IS NULL OR o.redshift <= p_redshift_max)
      AND (p_max_snr_min IS NULL OR o.max_snr >= p_max_snr_min)
      AND (p_max_snr_max IS NULL OR o.max_snr <= p_max_snr_max)
      AND (p_max_exposure_time_min IS NULL OR o.max_exposure_time >= p_max_exposure_time_min)
      AND (p_max_exposure_time_max IS NULL OR o.max_exposure_time <= p_max_exposure_time_max)
      AND (p_line IS NULL OR o.id = ANY(v_line_object_ids))
      AND (p_band IS NULL OR o.id = ANY(v_band_object_ids))
      AND (p_object_ids IS NULL OR o.id = ANY(p_object_ids))
      AND (p_search IS NULL OR o.id IN (SELECT __o.id FROM public.objects __o WHERE __o.search_text ILIKE '%' || p_search || '%'))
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
        OR (v_list_ids_mode = 'any' AND o.id IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
        OR (v_list_ids_mode = 'all' AND (
            SELECT COUNT(DISTINCT olm.list_id) FROM object_list_members olm
            WHERE olm.object_id = o.id AND olm.list_id = ANY(p_list_ids)
        ) = (SELECT COUNT(DISTINCT __list_id) FROM unnest(p_list_ids) __list_id))
        OR (v_list_ids_mode = 'none' AND o.id NOT IN (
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
        OR o.id IN (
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
          JOIN public.targets t ON t.id = c.target_id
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
      f.object_id,
      LAG(f.object_id) OVER w AS prev_id,
      LEAD(f.object_id) OVER w AS next_id,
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
      f.object_id ASC
      ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING)
  )
  SELECT r.prev_id, r.next_id, r.rn::BIGINT, r.total::BIGINT
  FROM ranked r
  WHERE r.object_id = p_current_object_id;

  IF NOT FOUND THEN
    RETURN QUERY SELECT NULL::TEXT, NULL::TEXT, 0::BIGINT, 0::BIGINT;
  END IF;
END;
$function$;

CREATE OR REPLACE FUNCTION public.get_admin_deployments (
  p_status         text    DEFAULT NULL::text,
  p_instrument     text    DEFAULT NULL::text,
  p_sort_column    text    DEFAULT 'deployed_at'::text,
  p_sort_direction text    DEFAULT 'desc'::text,
  p_page           integer DEFAULT 1,
  p_page_size      integer DEFAULT 50
)
  RETURNS TABLE (
    id             integer,
    observation    text,
    field          text,
    status         text,
    n_targets      integer,
    n_spectra      integer,
    cfpipe_version text,
    deployed_at    timestamp with time zone,
    published_at   timestamp with time zone,
    revoked_at     timestamp with time zone,
    completed_at   timestamp with time zone,
    total_count    bigint,
    instrument     text,
    changelog      text
  )
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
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
$function$;

REVOKE ALL ON FUNCTION "public"."get_admin_deployments"(text, text, text, text, integer, integer) FROM PUBLIC, "anon";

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
  p_after_object_id       text             DEFAULT NULL::text,
  p_page_size             integer          DEFAULT 5000
)
  RETURNS TABLE (
    object_id           text,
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
    staleness_reason    text,
    needs_review        boolean,
    version             integer,
    n_targets           integer,
    n_spectra           integer,
    programs            text,
    gratings            text,
    max_snr             double precision,
    max_exposure_time   double precision,
    member_target_ids   text,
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
    SELECT o.id, o.object_id, o.field, o.ra, o.dec,
      o.redshift, o.redshift_quality,
      o.redshift_inspected, o.redshift_auto,
      o.last_inspected_at, o.last_inspected_by,
      o.last_data_change_at, o.staleness_reason, o.needs_review, o.version,
      CASE WHEN v_coord_search_active THEN
        2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(o.dec - p_coord_dec) / 2), 2) + COS(RADIANS(p_coord_dec)) * COS(RADIANS(o.dec)) * POWER(SIN(RADIANS(o.ra - p_coord_ra) / 2), 2))))
      ELSE NULL END AS distance,
      o.has_photometry, o.photo_z, o.photo_z_err_lo, o.photo_z_err_hi
    FROM public.objects o
    WHERE o.programs && v_filtered_program_slugs
      AND (p_after_object_id IS NULL OR o.object_id > p_after_object_id)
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
            AND o.id = ANY(v_grating_object_ids))
        OR (v_gratings_mode = 'all' AND o.gratings @> p_gratings
            AND o.id = ANY(v_grating_object_ids))
        OR (v_gratings_mode = 'none' AND (NOT o.gratings && p_gratings
            OR NOT (o.id = ANY(v_grating_object_ids))))
      )
      AND (p_redshift_quality IS NULL OR array_length(p_redshift_quality, 1) IS NULL OR o.redshift_quality = ANY(p_redshift_quality))
      AND (p_redshift_min IS NULL OR o.redshift >= p_redshift_min)
      AND (p_redshift_max IS NULL OR o.redshift <= p_redshift_max)
      AND (p_max_snr_min IS NULL OR o.max_snr >= p_max_snr_min)
      AND (p_max_snr_max IS NULL OR o.max_snr <= p_max_snr_max)
      AND (p_max_exposure_time_min IS NULL OR o.max_exposure_time >= p_max_exposure_time_min)
      AND (p_max_exposure_time_max IS NULL OR o.max_exposure_time <= p_max_exposure_time_max)
      AND (p_line IS NULL OR o.id = ANY(v_line_object_ids))
      AND (p_band IS NULL OR o.id = ANY(v_band_object_ids))
      AND (p_object_ids IS NULL OR o.id = ANY(p_object_ids))
      AND (p_search IS NULL OR o.id IN (SELECT __o.id FROM public.objects __o WHERE __o.search_text ILIKE '%' || p_search || '%'))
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
        OR (v_list_ids_mode = 'any' AND o.id IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
        OR (v_list_ids_mode = 'all' AND (
            SELECT COUNT(DISTINCT olm.list_id) FROM object_list_members olm
            WHERE olm.object_id = o.id AND olm.list_id = ANY(p_list_ids)
        ) = (SELECT COUNT(DISTINCT __list_id) FROM unnest(p_list_ids) __list_id))
        OR (v_list_ids_mode = 'none' AND o.id NOT IN (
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
        OR o.id IN (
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
          JOIN public.targets t ON t.id = c.target_id
          WHERE c.target_id IS NOT NULL
            AND c.is_deleted = false
            AND c.content ILIKE '%' || p_comment_search || '%'
            AND (
              p_comment_search_scope = 'everyone'
              OR (p_comment_search_scope = 'just_me' AND c.user_id = p_comment_user_id)
            )
        )
      )
    ORDER BY o.object_id ASC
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
  SELECT po.object_id, po.field, po.ra, po.dec,
    po.redshift, po.redshift_quality,
    po.redshift_inspected, po.redshift_auto,
    po.last_inspected_at, po.last_inspected_by,
    po.last_data_change_at, po.staleness_reason, po.needs_review, po.version,
    -- Aggregates scoped to accessible (+ filtered) programs so mixed-program
    -- objects don't export proprietary member metadata. See
    -- object_scoped_aggregates().
    sa.n_targets, sa.n_spectra,
    array_to_string(sa.programs, ';') AS programs,
    array_to_string(sa.gratings, ';') AS gratings,
    sa.max_snr, sa.max_exposure_time,
    mt.member_target_ids, po.distance, vl.lists,
    po.has_photometry, po.photo_z, po.photo_z_err_lo, po.photo_z_err_hi,
    phot.photometry,
    lv.snr AS line_snr,
    bv.mag AS band_mag,
    bv.snr AS band_snr,
    lc.line_columns,
    bc.band_columns
  FROM page_objects po
  LEFT JOIN LATERAL public.object_scoped_aggregates(po.id, v_filtered_program_slugs, p_include_unpublished) sa ON true
  LEFT JOIN LATERAL (
    SELECT string_agg(t.target_id, ';' ORDER BY t.target_id) AS member_target_ids
    FROM public.targets t
    WHERE t.object_id = po.id AND t.program_slug = ANY(v_filtered_program_slugs)
  ) mt ON true
  LEFT JOIN LATERAL (
    SELECT string_agg(ol.slug, ';' ORDER BY ol.slug) AS lists
    FROM object_list_members olm
    JOIN object_lists ol ON ol.id = olm.list_id
    WHERE olm.object_id = po.id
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
    FROM (SELECT op.id FROM public.catalog_matches op
          WHERE op.object_id = po.id ORDER BY op.updated_at DESC LIMIT 1) m
    LEFT JOIN public.photometry b ON b.match_id = m.id
    GROUP BY m.id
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
      SELECT s.deploy_status FROM public.spectra s WHERE s.id = l.spectrum_id LIMIT 1
    ) s
    WHERE p_line IS NOT NULL
      AND l.object_id = po.id AND l.line = p_line AND l.snr IS NOT NULL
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
    WHERE p_band IS NOT NULL AND b.object_id = po.id AND b.band = p_band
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
      JOIN public.lines l ON l.object_id = po.id AND l.line = spec.line
      CROSS JOIN LATERAL (
        SELECT f.program_slug, f.stale_redshift
        FROM public.line_fits f WHERE f.spectrum_id = l.spectrum_id LIMIT 1
      ) f
      CROSS JOIN LATERAL (
        SELECT s.deploy_status FROM public.spectra s WHERE s.id = l.spectrum_id LIMIT 1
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
      JOIN public.photometry b ON b.object_id = po.id AND b.band = spec.band
      GROUP BY spec.band, spec.w
      HAVING ((spec.w ->> 'mag_min') IS NULL OR min(b.mag) >= (spec.w ->> 'mag_min')::double precision)
         AND ((spec.w ->> 'mag_max') IS NULL OR min(b.mag) <= (spec.w ->> 'mag_max')::double precision)
         AND ((spec.w ->> 'snr_min') IS NULL OR max(b.snr) >= (spec.w ->> 'snr_min')::double precision)
         AND ((spec.w ->> 'snr_max') IS NULL OR max(b.snr) <= (spec.w ->> 'snr_max')::double precision)
    ) pb
  ) bc ON true
  ORDER BY po.object_id ASC;
END;
$function$;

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
    id                integer,
    spectrum_id       text,
    target_id         text,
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
    SELECT s.id, s.spectrum_id, s.grating, s.filter, s.redshift_auto,
      s.signal_to_noise, s.exposure_time, s.fits_path,
      COALESCE(s.dq_flags, 0) AS dq_flags,
      t.target_id, t.object_id, t.field, t.observation, t.ra, t.dec, t.program_slug,
      o.redshift, o.redshift_quality, o.last_inspected_at, o.last_inspected_by,
      CASE WHEN v_coord_search_active THEN
        2 * DEGREES(ASIN(SQRT(POWER(SIN(RADIANS(t.dec - p_coord_dec) / 2), 2) + COS(RADIANS(p_coord_dec)) * COS(RADIANS(t.dec)) * POWER(SIN(RADIANS(t.ra - p_coord_ra) / 2), 2))))
      ELSE NULL END AS distance
    FROM (
      SELECT s.id, s.spectrum_id, s.target_id, s.grating, s.filter, s.redshift_auto,
             s.signal_to_noise, s.exposure_time, s.fits_path, s.dq_flags, s.deploy_status
      FROM public.spectra s
      WHERE v_drive_ids IS NULL AND (p_after_id IS NULL OR s.id > p_after_id)
      UNION ALL
      SELECT s.id, s.spectrum_id, s.target_id, s.grating, s.filter, s.redshift_auto,
             s.signal_to_noise, s.exposure_time, s.fits_path, s.dq_flags, s.deploy_status
      FROM unnest(v_drive_ids) AS m(id)
      CROSS JOIN LATERAL (
        SELECT s.* FROM public.spectra s WHERE s.id = m.id LIMIT 1
      ) s
      WHERE v_drive_ids IS NOT NULL AND (p_after_id IS NULL OR m.id > p_after_id)
    ) s
    CROSS JOIN LATERAL (
      SELECT t.id, t.target_id, t.object_id, t.field, t.observation, t.ra, t.dec, t.program_slug
      FROM public.targets t WHERE t.target_id = s.target_id LIMIT 1
    ) t
    LEFT JOIN LATERAL (
      SELECT o.id, o.is_active, o.redshift, o.redshift_quality, o.last_inspected_at,
             o.last_inspected_by, o.needs_review, o.has_photometry
      FROM public.objects o WHERE o.id = t.object_id LIMIT 1
    ) o ON true
    WHERE t.program_slug = ANY(v_filtered_program_slugs)
      AND (o.id IS NULL OR o.is_active = true)
      AND (NOT v_grating_filter_active OR s.grating = ANY(p_gratings))
      -- B1: hide unpublished spectra (fail-closed; admin opt-in only).
      AND (p_include_unpublished OR s.deploy_status = 'published')
      AND (p_fields IS NULL OR array_length(p_fields, 1) IS NULL OR t.field = ANY(p_fields))
      AND (p_observations IS NULL OR array_length(p_observations, 1) IS NULL OR t.observation = ANY(p_observations))
      AND (p_redshift_quality IS NULL OR array_length(p_redshift_quality, 1) IS NULL OR o.redshift_quality = ANY(p_redshift_quality))
      AND (p_redshift_min IS NULL OR o.redshift >= p_redshift_min) AND (p_redshift_max IS NULL OR o.redshift <= p_redshift_max)
      AND (p_max_snr_min IS NULL OR s.signal_to_noise >= p_max_snr_min) AND (p_max_snr_max IS NULL OR s.signal_to_noise <= p_max_snr_max)
      AND (p_max_exposure_time_min IS NULL OR s.exposure_time >= p_max_exposure_time_min) AND (p_max_exposure_time_max IS NULL OR s.exposure_time <= p_max_exposure_time_max)
      AND (p_line IS NULL OR s.id = ANY(v_line_spectrum_ids))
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
      AND (p_search IS NULL OR s.id IN (SELECT __s.id FROM public.spectra __s WHERE __s.search_text ILIKE '%' || p_search || '%'))
      AND (p_inspected_only IS NULL OR (p_inspected_only = TRUE AND o.redshift_quality > 0) OR (p_inspected_only = FALSE AND COALESCE(o.redshift_quality, 0) = 0))
      AND (p_needs_review IS NULL
        -- P3: the maintained badge flag (docs/design-needs-review.md), indexed
        OR o.needs_review = p_needs_review)
      AND (p_has_photometry IS NULL OR o.has_photometry = p_has_photometry)
      AND (NOT v_comment_search_active OR t.id IN (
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
    ORDER BY s.id ASC
    LIMIT v_page_size
  )
  -- then the display columns, per page row (see get_csv_export_objects)
  SELECT p.id, p.spectrum_id, p.target_id, p.grating, p.field, p.observation,
    p.ra, p.dec, p.redshift, p.redshift_quality, p.redshift_auto,
    p.signal_to_noise, p.exposure_time, p.fits_path, p.program_slug,
    pr.program_name, p.last_inspected_at, p.last_inspected_by,
    p.distance, p.dq_flags, vl.lists,
    CASE WHEN p_line IS NOT NULL THEN
      (SELECT __l.snr FROM public.lines __l WHERE __l.spectrum_id = p.id AND __l.line = p_line)
    END AS line_snr,
    bv.mag AS band_mag, bv.snr AS band_snr,
    CASE WHEN jsonb_typeof(p_line_columns) = 'object' THEN
      (SELECT jsonb_object_agg(__l.line, jsonb_build_object('snr', __l.snr, 'flux', __l.flux))
       FROM jsonb_each(p_line_columns) __spec(line, w)
       JOIN public.lines __l ON __l.spectrum_id = p.id AND __l.line = __spec.line
       -- the stale gate the object-level columns apply (the fit's stored flag)
       JOIN public.line_fits __f ON __f.spectrum_id = p.id
       WHERE (COALESCE(p_line_include_stale, false) OR NOT __f.stale_redshift)
         AND ((__spec.w ->> 'snr_min') IS NULL OR __l.snr >= (__spec.w ->> 'snr_min')::double precision)
         AND ((__spec.w ->> 'snr_max') IS NULL OR __l.snr <= (__spec.w ->> 'snr_max')::double precision))
    END AS line_columns,
    bc.band_columns,
    p.filter
  FROM page p
  LEFT JOIN programs pr ON pr.slug = p.program_slug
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
  ORDER BY p.id ASC;
END;
$function$;

CREATE OR REPLACE FUNCTION public.get_database_overview (
  p_include_unpublished boolean DEFAULT false
)
  RETURNS TABLE (
    n_programs            bigint,
    n_observations        bigint,
    n_pointings           bigint,
    n_targets             bigint,
    n_spectra             bigint,
    total_size_bytes      bigint,
    latest_deployed_at    timestamp with time zone,
    latest_cfpipe_version text
  )
  LANGUAGE sql
  STABLE
  AS $function$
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
$function$;

CREATE OR REPLACE FUNCTION public.get_field_object_markers (
  p_field               text,
  p_include_unpublished boolean DEFAULT false,
  p_cursor              text    DEFAULT NULL::text,
  p_page_size           integer DEFAULT 5000
)
  RETURNS TABLE (
    object_id         text,
    ra                double precision,
    "dec"             double precision,
    redshift          double precision,
    redshift_quality  integer,
    field             text,
    n_targets         integer,
    n_spectra         integer,
    programs          text[],
    member_target_ids text[]
  )
  LANGUAGE sql
  STABLE
  AS $function$
  -- programs, n_targets, n_spectra and member_target_ids are scoped to the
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
    SELECT o.id, o.object_id, o.ra, o.dec, o.redshift, o.redshift_quality, o.field
    FROM public.objects o
    CROSS JOIN acc
    WHERE o.field = p_field
      AND o.is_active
      AND (p_cursor IS NULL OR o.object_id > p_cursor)
      -- Same membership rule as the old inner JOIN: an object appears only if
      -- it has >= 1 visible member (accessible program; B1: contributing a
      -- published spectrum unless the admin opts in). Applied BEFORE the
      -- LIMIT so a page is never short for a reason other than exhaustion.
      AND EXISTS (
        SELECT 1 FROM public.targets t
        WHERE t.object_id = o.id
          AND t.program_slug = ANY(acc.slugs)
          AND (p_include_unpublished OR t.has_published_spectrum)
      )
    ORDER BY o.object_id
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
    p.object_id,
    p.ra,
    p.dec,
    p.redshift::double precision,
    p.redshift_quality,
    p.field,
    COALESCE(mt.n_targets, 0)                       AS n_targets,
    COALESCE(sp.n_spectra, 0)                       AS n_spectra,
    COALESCE(mt.programs, ARRAY[]::TEXT[])          AS programs,
    COALESCE(mt.member_target_ids, ARRAY[]::TEXT[]) AS member_target_ids
  FROM page p
  CROSS JOIN acc
  LEFT JOIN LATERAL (
    SELECT array_agg(t.target_id ORDER BY t.target_id)                AS member_target_ids,
           array_agg(DISTINCT t.program_slug ORDER BY t.program_slug) AS programs,
           COUNT(*)::int                                              AS n_targets
    FROM public.targets t
    WHERE t.object_id = p.id
      AND t.program_slug = ANY(acc.slugs)
      AND (p_include_unpublished OR t.has_published_spectrum)
  ) mt ON true
  LEFT JOIN LATERAL (
    SELECT COUNT(*)::int AS n_spectra
    FROM public.spectra s
    JOIN public.targets t ON t.target_id = s.target_id
    WHERE t.object_id = p.id
      AND t.program_slug = ANY(acc.slugs)
      AND (p_include_unpublished OR s.deploy_status = 'published')
  ) sp ON true
  ORDER BY p.object_id;
$function$;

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
  p_sort_column           text             DEFAULT 'object_id'::text,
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
    object_id text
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
    'object_id', 'field', 'ra', 'dec', 'redshift', 'redshift_quality',
    'n_targets', 'n_spectra', 'max_snr', 'max_exposure_time', 'photo_z'
  ) OR (p_sort_column = 'distance' AND v_coord_search_active)
    OR (p_sort_column = 'line_snr' AND p_line IS NOT NULL)
    OR (p_sort_column IN ('band_mag', 'band_snr') AND p_band IS NOT NULL)
    OR public.measurement_sort_key(p_sort_column, p_line_columns, p_band_columns) IS NOT NULL) THEN
    p_sort_column := 'object_id';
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
  SELECT o.object_id
  FROM public.objects o
  -- band values (Mag / Band S/N columns + sort keys): one caller-scoped scan per statement, hash-joined; NULLs when no band filter is active
  LEFT JOIN public.object_band_values(p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max, p_program_slugs, p_include_unpublished) bv ON bv.object_id = o.id
  -- line values ('Line S/N' column + line_snr sort key): one caller-scoped scan per statement, hash-joined; NULLs when no line filter is active (#619)
  LEFT JOIN public.object_line_values(p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false), p_program_slugs, p_include_unpublished) lv ON lv.object_id = o.id
  LEFT JOIN public.object_line_columns(p_line_columns, COALESCE(p_line_include_stale, false), p_program_slugs, p_include_unpublished) lc ON lc.object_id = o.id
  LEFT JOIN public.object_band_columns(p_band_columns, p_program_slugs, p_include_unpublished) bc ON bc.object_id = o.id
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
          AND o.id = ANY(v_grating_object_ids))
      OR (v_gratings_mode = 'all' AND o.gratings @> p_gratings
          AND o.id = ANY(v_grating_object_ids))
      OR (v_gratings_mode = 'none' AND (NOT o.gratings && p_gratings
          OR NOT (o.id = ANY(v_grating_object_ids))))
    )
    AND (
      NOT v_observation_filter_active
      -- Issue #491: the o.observations && test is an index-backed pre-filter
      -- only (deploy-time aggregate over ALL member targets, unpublished and
      -- inaccessible programs included); the viewer-visible decision is the
      -- hashed = ANY over the once-per-call v_observation_object_ids — see
      -- objects_matching_observation_filter() for the invariants.
      OR (o.observations && p_observations
          AND o.id = ANY(v_observation_object_ids))
    )
    AND (p_redshift_quality IS NULL OR array_length(p_redshift_quality, 1) IS NULL OR o.redshift_quality = ANY(p_redshift_quality))
    AND (p_redshift_min IS NULL OR o.redshift >= p_redshift_min)
    AND (p_redshift_max IS NULL OR o.redshift <= p_redshift_max)
    AND (p_max_snr_min IS NULL OR o.max_snr >= p_max_snr_min)
    AND (p_max_snr_max IS NULL OR o.max_snr <= p_max_snr_max)
    AND (p_max_exposure_time_min IS NULL OR o.max_exposure_time >= p_max_exposure_time_min)
    AND (p_max_exposure_time_max IS NULL OR o.max_exposure_time <= p_max_exposure_time_max)
    AND (p_line IS NULL OR o.id = ANY(v_line_object_ids))
    AND (p_band IS NULL OR o.id = ANY(v_band_object_ids))
    AND (p_object_ids IS NULL OR o.id = ANY(p_object_ids))
    AND (p_search IS NULL OR o.id IN (SELECT __o.id FROM public.objects __o WHERE __o.search_text ILIKE '%' || p_search || '%'))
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
      OR (v_list_ids_mode = 'any' AND o.id IN (
          SELECT olm.object_id FROM object_list_members olm
          WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
      ))
      OR (v_list_ids_mode = 'all' AND (
          SELECT COUNT(DISTINCT olm.list_id) FROM object_list_members olm
          WHERE olm.object_id = o.id AND olm.list_id = ANY(p_list_ids)
      ) = (SELECT COUNT(DISTINCT __list_id) FROM unnest(p_list_ids) __list_id))
      OR (v_list_ids_mode = 'none' AND o.id NOT IN (
          SELECT olm.object_id FROM object_list_members olm
          WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
      ))
    )
    AND (
      NOT v_comment_search_active
      -- Uncorrelated semijoin; see get_filtered_objects_paginated for rationale.
      OR o.id IN (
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
        JOIN public.targets t ON t.id = c.target_id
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
    CASE WHEN p_sort_column = 'object_id' AND p_sort_direction = 'asc' THEN o.object_id END ASC NULLS LAST,
    CASE WHEN p_sort_column = 'object_id' AND p_sort_direction = 'desc' THEN o.object_id END DESC NULLS LAST,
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
    o.object_id ASC;
END;
$function$;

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
  p_sort_column               text             DEFAULT 'object_id'::text,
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
    'object_id', 'field', 'ra', 'dec', 'redshift', 'redshift_quality',
    'n_targets', 'n_spectra', 'max_snr', 'max_exposure_time', 'photo_z'
  ) OR (p_sort_column = 'distance' AND v_coord_search_active)
    OR (p_sort_column = 'line_snr' AND p_line IS NOT NULL)
    OR (p_sort_column IN ('band_mag', 'band_snr') AND p_band IS NOT NULL)
    OR public.measurement_sort_key(p_sort_column, p_line_columns, p_band_columns) IS NOT NULL) THEN
    p_sort_column := 'object_id';
  END IF;

  IF v_coord_search_active AND p_sort_column = 'object_id' AND p_sort_direction = 'asc' THEN
    p_sort_column := 'distance';
  END IF;

  -- T2-F: cursor slot of the resolved sort column (see the spectra RPC).
  v_sort_is_text := p_sort_column IN ('object_id', 'field');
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
            AND o.id = ANY(v_grating_object_ids))
        OR (v_gratings_mode = 'all' AND o.gratings @> p_gratings
            AND o.id = ANY(v_grating_object_ids))
        OR (v_gratings_mode = 'none' AND (NOT o.gratings && p_gratings
            OR NOT (o.id = ANY(v_grating_object_ids))))
      )
      AND (
        NOT v_observation_filter_active
        -- Issue #491: the o.observations && test is an index-backed pre-filter
        -- only (deploy-time aggregate over ALL member targets, unpublished and
        -- inaccessible programs included); the viewer-visible decision is the
        -- hashed = ANY over the once-per-call v_observation_object_ids — see
        -- objects_matching_observation_filter() for the invariants.
        OR (o.observations && p_observations
            AND o.id = ANY(v_observation_object_ids))
      )
      AND (p_redshift_quality IS NULL OR array_length(p_redshift_quality, 1) IS NULL OR o.redshift_quality = ANY(p_redshift_quality))
      AND (p_redshift_min IS NULL OR o.redshift >= p_redshift_min)
      AND (p_redshift_max IS NULL OR o.redshift <= p_redshift_max)
      AND (p_max_snr_min IS NULL OR o.max_snr >= p_max_snr_min)
      AND (p_max_snr_max IS NULL OR o.max_snr <= p_max_snr_max)
      AND (p_max_exposure_time_min IS NULL OR o.max_exposure_time >= p_max_exposure_time_min)
      AND (p_max_exposure_time_max IS NULL OR o.max_exposure_time <= p_max_exposure_time_max)
      AND (p_line IS NULL OR p_measurements_display_only OR o.id = ANY(v_line_object_ids))
      AND (p_band IS NULL OR p_measurements_display_only OR o.id = ANY(v_band_object_ids))
      AND (p_object_ids IS NULL OR o.id = ANY(p_object_ids))
      AND (p_search IS NULL OR o.id IN (SELECT __o.id FROM public.objects __o WHERE __o.search_text ILIKE '%' || p_search || '%'))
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
        OR (v_list_ids_mode = 'any' AND o.id IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
        OR (v_list_ids_mode = 'all' AND (
            SELECT COUNT(DISTINCT olm.list_id) FROM object_list_members olm
            WHERE olm.object_id = o.id AND olm.list_id = ANY(p_list_ids)
        ) = (SELECT COUNT(DISTINCT __list_id) FROM unnest(p_list_ids) __list_id))
        OR (v_list_ids_mode = 'none' AND o.id NOT IN (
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
        -- mapped through their parent object), then probe o.id IN (...). The old
        -- correlated EXISTS-inside-OR re-ran a per-object targets subquery for
        -- every (object x matching-comment) pair -> 271k subplan executions /
        -- ~870ms here, multi-second on broad terms or cold cache.
        OR o.id IN (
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
          JOIN public.targets t ON t.id = c.target_id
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
      o.id,
      o.object_id,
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
      o.staleness_reason,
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
    LEFT JOIN public.object_band_values(p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max, p_program_slugs, p_include_unpublished) bv ON bv.object_id = o.id
    -- line values ('Line S/N' column + line_snr sort key): one caller-scoped scan per statement, hash-joined; NULLs when no line filter is active (#619)
    LEFT JOIN public.object_line_values(p_line, p_line_snr_min, p_line_snr_max, COALESCE(p_line_include_stale, false), p_program_slugs, p_include_unpublished) lv ON lv.object_id = o.id
    LEFT JOIN public.object_line_columns(p_line_columns, COALESCE(p_line_include_stale, false), p_program_slugs, p_include_unpublished) lc ON lc.object_id = o.id
    LEFT JOIN public.object_band_columns(p_band_columns, p_program_slugs, p_include_unpublished) bc ON bc.object_id = o.id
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
            AND o.id = ANY(v_grating_object_ids))
        OR (v_gratings_mode = 'all' AND o.gratings @> p_gratings
            AND o.id = ANY(v_grating_object_ids))
        OR (v_gratings_mode = 'none' AND (NOT o.gratings && p_gratings
            OR NOT (o.id = ANY(v_grating_object_ids))))
      )
      AND (
        NOT v_observation_filter_active
        -- Issue #491: the o.observations && test is an index-backed pre-filter
        -- only (deploy-time aggregate over ALL member targets, unpublished and
        -- inaccessible programs included); the viewer-visible decision is the
        -- hashed = ANY over the once-per-call v_observation_object_ids — see
        -- objects_matching_observation_filter() for the invariants.
        OR (o.observations && p_observations
            AND o.id = ANY(v_observation_object_ids))
      )
      AND (p_redshift_quality IS NULL OR array_length(p_redshift_quality, 1) IS NULL OR o.redshift_quality = ANY(p_redshift_quality))
      AND (p_redshift_min IS NULL OR o.redshift >= p_redshift_min)
      AND (p_redshift_max IS NULL OR o.redshift <= p_redshift_max)
      AND (p_max_snr_min IS NULL OR o.max_snr >= p_max_snr_min)
      AND (p_max_snr_max IS NULL OR o.max_snr <= p_max_snr_max)
      AND (p_max_exposure_time_min IS NULL OR o.max_exposure_time >= p_max_exposure_time_min)
      AND (p_max_exposure_time_max IS NULL OR o.max_exposure_time <= p_max_exposure_time_max)
      AND (p_line IS NULL OR p_measurements_display_only OR o.id = ANY(v_line_object_ids))
      AND (p_band IS NULL OR p_measurements_display_only OR o.id = ANY(v_band_object_ids))
      AND (p_object_ids IS NULL OR o.id = ANY(p_object_ids))
      AND (p_search IS NULL OR o.id IN (SELECT __o.id FROM public.objects __o WHERE __o.search_text ILIKE '%' || p_search || '%'))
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
        OR (v_list_ids_mode = 'any' AND o.id IN (
            SELECT olm.object_id FROM object_list_members olm
            WHERE olm.list_id = ANY(p_list_ids) AND olm.object_id IS NOT NULL
        ))
        OR (v_list_ids_mode = 'all' AND (
            SELECT COUNT(DISTINCT olm.list_id) FROM object_list_members olm
            WHERE olm.object_id = o.id AND olm.list_id = ANY(p_list_ids)
        ) = (SELECT COUNT(DISTINCT __list_id) FROM unnest(p_list_ids) __list_id))
        OR (v_list_ids_mode = 'none' AND o.id NOT IN (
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
        OR o.id IN (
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
          JOIN public.targets t ON t.id = c.target_id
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
        WHEN 'object_id' THEN c.object_id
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
        -- Keyset predicate — same shape as the spectra RPC, tiebreak object_id.
        OR (
          CASE WHEN v_sort_is_text THEN
            (p_after_sort_text IS NOT NULL AND (
                 (p_sort_direction = 'asc'  AND k.sort_text > p_after_sort_text)
              OR (p_sort_direction = 'desc' AND k.sort_text < p_after_sort_text)
              OR k.sort_text IS NULL))
            OR (k.sort_text IS NOT DISTINCT FROM p_after_sort_text AND k.object_id > p_after_tiebreak[1])
          ELSE
            (p_after_sort_num IS NOT NULL AND (
                 (p_sort_direction = 'asc'  AND k.sort_num > p_after_sort_num)
              OR (p_sort_direction = 'desc' AND k.sort_num < p_after_sort_num)
              OR k.sort_num IS NULL))
            OR (k.sort_num IS NOT DISTINCT FROM p_after_sort_num AND k.object_id > p_after_tiebreak[1])
          END
        )
      ORDER BY
        CASE WHEN p_sort_direction = 'asc'  THEN k.sort_text END ASC  NULLS LAST,
        CASE WHEN p_sort_direction = 'desc' THEN k.sort_text END DESC NULLS LAST,
        CASE WHEN p_sort_direction = 'asc'  THEN k.sort_num  END ASC  NULLS LAST,
        CASE WHEN p_sort_direction = 'desc' THEN k.sort_num  END DESC NULLS LAST,
        k.object_id ASC
      LIMIT p_page_size + 1 OFFSET v_offset
    ) sorted_page
  ),
  cursor_row AS (
    SELECT fo.sort_text, fo.sort_num, fo.object_id
    FROM filtered_objects fo
    WHERE fo.rn = p_page_size
      AND EXISTS (SELECT 1 FROM filtered_objects x WHERE x.rn > p_page_size)
  ),
  with_members AS (
    SELECT
      fo.rn,
      jsonb_build_object(
        'id', fo.id,
        'object_id', fo.object_id,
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
        'staleness_reason', fo.staleness_reason,
        'needs_review', fo.needs_review,
        'version', fo.version,
        'is_active', fo.is_active,
        'photo_z', fo.photo_z,
        'has_photometry', fo.has_photometry,
        'created_at', fo.created_at,
        'distance', fo.distance,
        -- Phase D: member_targets becomes provenance only (target_id, program,
        -- observation). Inspection state lives on the object now; redshift_auto
        -- on targets is retained for transitional UI display until Phase E.
        'member_targets', COALESCE(
          (SELECT jsonb_agg(
            jsonb_build_object(
              'target_id', t.target_id,
              'program_slug', t.program_slug,
              'observation', t.observation,
              'redshift_auto', t.redshift_auto
            ) ORDER BY t.target_id
          )
          FROM public.targets t
          WHERE t.object_id = fo.id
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
          WHERE olm.object_id = fo.id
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
    LEFT JOIN LATERAL public.object_scoped_aggregates(fo.id, p_program_slugs, p_include_unpublished) sa ON true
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
    (SELECT ARRAY[cr.object_id] FROM cursor_row cr)
  FROM with_members wm;
END;
$function$;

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
  p_sort_column               text             DEFAULT 'target_id'::text,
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
    'target_id', 'spectrum_id', 'field', 'observation', 'program_slug', 'ra', 'dec', 'redshift',
    'redshift_quality', 'redshift_auto', 'signal_to_noise', 'exposure_time', 'grating'
  ) OR (p_sort_column = 'distance' AND v_coord_search_active)
    OR (p_sort_column = 'line_snr' AND p_line IS NOT NULL)
    OR (p_sort_column IN ('band_mag', 'band_snr') AND p_band IS NOT NULL)
    OR public.measurement_sort_key(p_sort_column, p_line_columns, p_band_columns) IS NOT NULL) THEN
    p_sort_column := 'spectrum_id';
  END IF;

  IF v_coord_search_active AND p_sort_column IN ('target_id', 'spectrum_id') AND p_sort_direction = 'asc' THEN
    p_sort_column := 'distance';
  END IF;

  -- T2-F: which cursor slot the resolved sort column lives in. Every other
  -- whitelisted column is numeric (double precision, or integer cast to it).
  v_sort_is_text := p_sort_column IN ('target_id', 'spectrum_id', 'field', 'observation', 'program_slug', 'grating');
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
      t.id AS tgt_db_id,
      t.target_id,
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
      o.object_id AS parent_object_id,
      t.max_snr,
      t.max_exposure_time,
      t.created_at,
      t.updated_at,
      s.id AS spectrum_pk,
      s.spectrum_id,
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
        (SELECT __l.snr FROM public.lines __l WHERE __l.spectrum_id = s.id AND __l.line = p_line)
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
         JOIN public.lines __l ON __l.spectrum_id = s.id AND __l.line = __spec.line
         -- the stale gate the object-level columns apply (the fit's stored flag)
         JOIN public.line_fits __f ON __f.spectrum_id = s.id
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
    JOIN public.spectra s ON s.target_id = t.target_id
    LEFT JOIN public.objects o ON o.id = t.object_id
    -- band values (Mag / Band S/N columns + sort keys): one caller-scoped scan per statement, hash-joined; NULLs when no band filter is active
    LEFT JOIN public.object_band_values(p_band, p_band_mag_min, p_band_mag_max, p_band_snr_min, p_band_snr_max, p_program_slugs, p_include_unpublished) bv ON bv.object_id = t.object_id
    LEFT JOIN public.object_band_columns(p_band_columns, p_program_slugs, p_include_unpublished) bc ON bc.object_id = t.object_id
    WHERE
      t.program_slug = ANY(v_filtered_program_slugs)
      -- Hide spectra whose parent object was soft-deleted.
      AND (o.id IS NULL OR o.is_active = true)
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
      AND (p_line IS NULL OR p_measurements_display_only OR s.id = ANY(v_line_spectrum_ids))
      AND (p_band IS NULL OR p_measurements_display_only OR t.object_id = ANY(v_band_object_ids))
      AND (p_spectrum_ids IS NULL OR s.id = ANY(p_spectrum_ids))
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
      AND (p_search IS NULL OR s.id IN (SELECT __s.id FROM public.spectra __s WHERE __s.search_text ILIKE '%' || p_search || '%'))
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
        OR t.id IN (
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
        WHEN 'target_id' THEN df.target_id
        WHEN 'spectrum_id' THEN df.spectrum_id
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
        -- LAST, target_id, grating, spectrum_id) order. With a non-NULL cursor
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
                AND (k.target_id, k.grating, k.spectrum_id) > (p_after_tiebreak[1], p_after_tiebreak[2], p_after_tiebreak[3]))
          ELSE
            (p_after_sort_num IS NOT NULL AND (
                 (p_sort_direction = 'asc'  AND k.sort_num > p_after_sort_num)
              OR (p_sort_direction = 'desc' AND k.sort_num < p_after_sort_num)
              OR k.sort_num IS NULL))
            OR (k.sort_num IS NOT DISTINCT FROM p_after_sort_num
                AND (k.target_id, k.grating, k.spectrum_id) > (p_after_tiebreak[1], p_after_tiebreak[2], p_after_tiebreak[3]))
          END
        )
      -- Exactly one of the four key terms is live for a given call (the other
      -- three are constant NULL); the tail makes the order total. spectrum_id
      -- was added to the tail in T2-F — (target_id, grating) alone is not
      -- unique (one grating can pair with several filters), which a keyset
      -- cursor cannot tolerate.
      ORDER BY
        CASE WHEN p_sort_direction = 'asc'  THEN k.sort_text END ASC  NULLS LAST,
        CASE WHEN p_sort_direction = 'desc' THEN k.sort_text END DESC NULLS LAST,
        CASE WHEN p_sort_direction = 'asc'  THEN k.sort_num  END ASC  NULLS LAST,
        CASE WHEN p_sort_direction = 'desc' THEN k.sort_num  END DESC NULLS LAST,
        k.target_id ASC, k.grating ASC, k.spectrum_id ASC
      LIMIT p_page_size + 1 OFFSET v_offset
    ) sorted_page
  ),
  -- The row the next cursor is built from: the page's last row, and only when
  -- an overflow row proved there is a next page.
  cursor_row AS (
    SELECT pr.sort_text, pr.sort_num, pr.target_id, pr.grating, pr.spectrum_id
    FROM page_rows pr
    WHERE pr.row_num = p_page_size
      AND EXISTS (SELECT 1 FROM page_rows x WHERE x.row_num > p_page_size)
  )
  SELECT
    COALESCE(jsonb_agg(jsonb_build_object(
      'id', r.tgt_db_id,
      'target_id', r.target_id,
      'parent_object_id', r.parent_object_id,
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
        'id', r.spectrum_pk,
        'spectrum_id', r.spectrum_id,
        'target_id', r.target_id,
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
    (SELECT ARRAY[cr.target_id, cr.grating, cr.spectrum_id] FROM cursor_row cr)
  FROM page_rows r
  LEFT JOIN programs pr ON pr.slug = r.program_slug
  -- Thumbnails only for the page, only when asked (constant-false join
  -- condition otherwise, which the planner drops).
  LEFT JOIN public.spectra sth ON p_include_thumbnails AND sth.id = r.spectrum_pk
  -- Drop the has_more overflow row.
  WHERE r.row_num <= p_page_size;
END;
$function$;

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
    SELECT f.spectrum_id, f.target_id, f.grating, f.program_slug, f.observation,
           s.spectrum_id AS spectrum_name, t.field, o.object_id AS current_object_id,
           f.z_used, f.z_source, f.z_quality, f.object_id, f.object_version,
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
           (o.id IS NOT NULL AND public.line_fit_stale_redshift(
              o.version, o.redshift_quality, (o.redshift)::double precision,
              f.object_version, f.z_quality, f.z_used)) AS stale_redshift,
           public.line_fit_stale_spectrum(
              s.file_hash, s.science_hash,
              f.spectrum_hash, f.spectrum_science_hash) AS stale_spectrum
    FROM line_fits f
    JOIN spectra s ON s.id = f.spectrum_id
    LEFT JOIN targets t ON t.target_id = f.target_id
    LEFT JOIN objects o ON o.id = t.object_id
    WHERE f.program_slug = ANY(p_program_slugs)
      -- Hide fits whose parent object was soft-deleted (same guard as
      -- get_spectra_for_sync), so the line catalog never carries a row the
      -- spectra / objects streams hide.
      AND (o.id IS NULL OR o.is_active = true)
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
    JOIN spectra s ON s.id = f.spectrum_id
    LEFT JOIN targets t ON t.target_id = f.target_id
    LEFT JOIN objects o ON o.id = t.object_id
    WHERE p_include_counts
      AND f.program_slug = ANY(p_program_slugs)
      AND (o.id IS NULL OR o.is_active = true)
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
        'target_id', m.target_id,
        'grating', m.grating,
        'program_slug', m.program_slug,
        'observation', m.observation,
        'field', m.field,
        'current_object_id', m.current_object_id,
        'z_used', m.z_used,
        'z_source', m.z_source,
        'z_quality', m.z_quality,
        'object_id', m.object_id,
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
        LEFT JOIN objects o ON o.id = olm.object_id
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
  LEFT JOIN public.fields f ON f.name = ni.field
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
  LEFT JOIN public.fields f ON f.name = ni.field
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
  p_after_object_id      text                     DEFAULT NULL::text,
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
    SELECT o.id, o.object_id, o.field, o.ra, o.dec,
           o.n_targets, o.n_spectra, o.programs, o.gratings,
           o.max_snr, o.max_exposure_time,
           o.redshift, o.redshift_quality,
           o.redshift_inspected, o.redshift_auto,
           o.inspected_used_auto,
           o.last_inspected_at, o.last_inspected_by,
           o.last_data_change_at, o.staleness_reason, o.needs_review,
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
      -- Keyset (#103): seek past the previous page's last object_id. object_id
      -- is UNIQUE, so a strict > needs no (sort_col, id) tiebreaker. Any future
      -- change to this ORDER BY must keep the ordering column UNIQUE (or switch
      -- to a row-value cursor) or keyset will skip/duplicate rows.
      AND (p_after_object_id IS NULL OR o.object_id > p_after_object_id)
      AND (p_filter_program_slugs IS NULL
           OR o.programs && p_filter_program_slugs
           OR o.id IN (
             SELECT olm.object_id
             FROM object_list_members olm
             JOIN object_lists ol ON ol.id = olm.list_id
             WHERE ol.visibility NOT IN ('public_read', 'public_edit')
               AND (ol.created_by = p_user_id
                    OR ol.id IN (SELECT list_id FROM object_list_shares
                                 WHERE user_id = p_user_id))))
    ORDER BY o.object_id
    LIMIT p_limit
  ),
  -- One pass over the page's members (#569 follow-up). Every target of every
  -- page object, flagged with the two scopes the aggregates below need; the
  -- spectra join rides on it. Replaces a per-row LATERAL
  -- object_scoped_aggregates() call (~24 buffer probes per object, ~1.6 s per
  -- 5000-row page on production) plus two separate targets x spectra scans.
  page_members AS MATERIALIZED (
    SELECT t.object_id, t.target_id, t.program_slug,
           -- member_target_ids / spectra payload scope: accessible programs.
           t.program_slug = ANY(p_program_slugs) AS in_programs,
           -- object_scoped_aggregates' recompute scope (its CTE m): accessible
           -- programs AND, B1, a target that contributes a published spectrum.
           (t.program_slug = ANY(p_program_slugs)
            AND (p_include_unpublished OR t.has_published_spectrum)) AS in_scope
    FROM targets t
    WHERE t.object_id IN (SELECT id FROM matched)
  ),
  member_spectra AS MATERIALIZED (
    SELECT pm.object_id, pm.in_programs, pm.in_scope,
           s.id, s.target_id, s.grating, s.filter, s.signal_to_noise, s.exposure_time,
           s.redshift_auto, s.dq_flags, s.deploy_status,
           (p_include_unpublished OR s.deploy_status = 'published') AS visible
    FROM page_members pm
    JOIN spectra s ON s.target_id = pm.target_id
  ),
  member_targets_agg AS (
    SELECT pm.object_id,
           jsonb_agg(pm.target_id ORDER BY pm.target_id) AS target_ids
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
             'id', ms.id,
             'target_id', ms.target_id,
             'grating', ms.grating,
             'filter', ms.filter,
             'signal_to_noise', ms.signal_to_noise,
             'exposure_time', ms.exposure_time,
             'redshift_auto', ms.redshift_auto,
             'dq_flags', ms.dq_flags
           ) ORDER BY ms.target_id, ms.grating) AS spectra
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
    SELECT m.id AS object_id,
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
    LEFT JOIN scope_targets st ON st.object_id = m.id
    LEFT JOIN scope_spectra ss ON ss.object_id = m.id
  ),
  lists_agg AS (
    SELECT olm.object_id,
           jsonb_agg(ol.slug ORDER BY ol.slug) AS list_slugs
    FROM object_list_members olm
    JOIN object_lists ol ON ol.id = olm.list_id
    WHERE olm.object_id IN (SELECT id FROM matched)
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
    SELECT COALESCE(array_agg(o.id ORDER BY o.id), '{}'::INTEGER[]) AS ids
    FROM objects o
    WHERE p_updated_since IS NOT NULL
      AND p_after_object_id IS NULL
      AND o.programs && p_program_slugs
      AND o.updated_at > p_updated_since
      AND NOT (o.is_active AND (p_include_unpublished OR o.has_published_spectrum))
  )
  SELECT
    COALESCE(jsonb_agg(
      jsonb_build_object(
        'id', m.id,
        'object_id', m.object_id,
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
        'staleness_reason', m.staleness_reason,
        'needs_review', m.needs_review,
        'version', m.version,
        'is_active', m.is_active,
        'has_photometry', m.has_photometry,
        'photo_z', m.photo_z,
        'photo_z_err_lo', m.photo_z_err_lo,
        'photo_z_err_hi', m.photo_z_err_hi,
        'created_at', m.created_at,
        'updated_at', m.updated_at,
        'member_target_ids', COALESCE(mt.target_ids, '[]'::jsonb),
        'spectra',           COALESCE(sp.spectra,    '[]'::jsonb),
        'lists',             COALESCE(la.list_slugs, '[]'::jsonb)
      )
      -- Keyset (#103): the client uses the LAST element's object_id as the next
      -- page's cursor, so the page array MUST be in object_id order. matched is
      -- ORDER BY object_id, but the LEFT JOINs below can reorder it, so pin the
      -- aggregate order explicitly.
      ORDER BY m.object_id
    ), '[]'::jsonb),
    COALESCE((SELECT cnt FROM total), 0)::BIGINT,
    COALESCE((SELECT cnt FROM accessible), 0)::BIGINT,
    (SELECT d.ids FROM deleted d)
  FROM matched m
  LEFT JOIN member_targets_agg mt ON mt.object_id = m.id
  LEFT JOIN spectra_agg         sp ON sp.object_id = m.id
  LEFT JOIN lists_agg           la ON la.object_id = m.id
  JOIN scoped_aggs              sa ON sa.object_id = m.id;
END;
$function$;

CREATE OR REPLACE FUNCTION public.get_objects_near (
  p_ra                  double precision,
  p_dec                 double precision,
  p_radius_degrees      double precision,
  p_program_slugs       text[],
  p_limit               integer          DEFAULT 10,
  p_exclude_object_id   text             DEFAULT NULL::text,
  p_include_unpublished boolean          DEFAULT false
)
  RETURNS TABLE (
    id               integer,
    object_id        text,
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
    SELECT o.id, o.object_id, o.field, o.ra, o.dec,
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
      AND (p_exclude_object_id IS NULL OR o.object_id <> p_exclude_object_id)
    ORDER BY distance ASC, o.object_id ASC
    LIMIT LEAST(GREATEST(COALESCE(p_limit, 10), 1), 100)
  )
  SELECT n.id, n.object_id, n.field, n.ra, n.dec, n.redshift, n.redshift_quality,
         COALESCE(sa.gratings, '{}'::TEXT[]) AS gratings,
         COALESCE(sa.n_spectra, 0) AS n_spectra,
         n.distance
  FROM near n
  LEFT JOIN LATERAL public.object_scoped_aggregates(n.id, p_program_slugs, p_include_unpublished) sa ON true
  ORDER BY n.distance ASC, n.object_id ASC;
$function$;

CREATE OR REPLACE FUNCTION public.get_observation_manifest (
  p_obs_name            text,
  p_program_slugs       text[],
  p_include_unpublished boolean DEFAULT false
)
  RETURNS TABLE (
    spectra_id      integer,
    spectrum_id     text,
    target_id       text,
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
  SELECT s.id, s.spectrum_id, s.target_id, s.grating, s.fits_path, s.file_hash, s.file_size,
         s.signal_to_noise, s.cfpipe_version
  FROM public.spectra s
  JOIN public.targets t ON t.target_id = s.target_id
  WHERE t.observation = p_obs_name AND t.program_slug = ANY(p_program_slugs)
    -- B1: fail-closed; admin sync passes p_include_unpublished => true.
    AND (p_include_unpublished OR s.deploy_status = 'published')
  ORDER BY s.spectrum_id;
END;
$function$;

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
      COUNT(DISTINCT t.target_id) AS target_count,
      COUNT(s.id) AS spectrum_count,
      COALESCE(SUM(s.file_size), 0)::bigint AS total_size_bytes
    FROM public.targets t
    JOIN programs p ON p.slug = t.program_slug
    LEFT JOIN public.spectra s ON s.target_id = t.target_id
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
        WHERE sx.target_id = t.target_id AND sx.deploy_status = ANY(v_statuses)))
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
  LEFT JOIN observations o ON o.name = s.observation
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
      COUNT(DISTINCT t.target_id) AS target_count,
      COUNT(s.id) AS spectrum_count,
      COALESCE(SUM(s.file_size), 0)::bigint AS total_size_bytes,
      ARRAY_AGG(DISTINCT s.grating ORDER BY s.grating)
        FILTER (WHERE s.grating IS NOT NULL) AS gratings
    FROM public.targets t
    LEFT JOIN public.spectra s ON s.target_id = t.target_id
      -- Only the statuses this caller is authorized for.
      AND s.deploy_status = ANY(v_statuses)
    WHERE t.program_slug = ANY(v_slugs)
      AND (NOT v_link OR t.observation = (SELECT public.link_observation()))
      -- Targets count on the same terms as their spectra (see
      -- get_observation_stats).
      AND (v_unpublished OR EXISTS (
        SELECT 1 FROM public.spectra sx
        WHERE sx.target_id = t.target_id AND sx.deploy_status = ANY(v_statuses)))
    GROUP BY t.observation, t.program_slug
  )
  SELECT
    o.name AS observation,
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
  JOIN public.programs p ON p.slug = o.program_slug
  LEFT JOIN stats s ON s.observation = o.name AND s.program_slug = o.program_slug
  -- Provenance as in get_observation_stats: the newest full deployment.
  LEFT JOIN LATERAL (
    SELECT d.crds_context, d.cfpipe_version, d.jwst_version,
           d.reduced_at, d.deployed_at,
           up.username AS deployed_by_username,
           up.full_name AS deployed_by_full_name
    FROM public.deployments d
    LEFT JOIN public.user_profiles up ON up.user_id = d.deployed_by
    WHERE d.observation = o.name AND d.source_ids_filter IS NULL
      AND d.status = ANY(v_statuses)
    ORDER BY d.deployed_at DESC
    LIMIT 1
  ) full_dep ON true
  LEFT JOIN LATERAL (
    SELECT COUNT(*)::integer AS n_patches, MAX(d.deployed_at) AS last_patch_at
    FROM public.deployments d
    WHERE d.observation = o.name
      AND d.source_ids_filter IS NOT NULL
      AND d.status = ANY(v_statuses)
      AND (full_dep.deployed_at IS NULL OR d.deployed_at > full_dep.deployed_at)
  ) patches ON true
  WHERE o.program_slug = ANY(v_slugs)
    AND (NOT v_link OR o.name = (SELECT public.link_observation()))
  ORDER BY o.program_slug, o.name;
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
    SELECT op.id, o.object_id, op.field, op.catalog_name, op.catalog_id,
           op.match_distance_arcsec, public.bands_jsonb_of(op.id) AS photometry, op.photo_z,
           op.photo_z_err_lo, op.photo_z_err_hi, op.has_pz,
           op.created_at,
           -- Sync timestamp: the later of the row's own and its object's, so a
           -- row re-sent because the object changed advances the client's
           -- cursor (see get_spectra_for_sync).
           GREATEST(op.updated_at, o.updated_at) AS updated_at
    FROM catalog_matches op
    JOIN objects o ON o.id = op.object_id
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
      -- Keyset (#103): op.id is the PK, so a strict > needs no tiebreaker.
      AND (p_after_id IS NULL OR op.id > p_after_id)
    ORDER BY op.id
    LIMIT p_limit
  ),
  -- Count CTE gated on p_include_counts; when FALSE the planner collapses it to
  -- One-Time Filter: false and skips the scan/join.
  total AS (
    SELECT COUNT(*) AS cnt
    FROM catalog_matches op
    JOIN objects o ON o.id = op.object_id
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
        'id', m.id,
        'object_id', m.object_id,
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
      -- Keyset (#103): page array must be id-ordered (client cursors on the
      -- last element).
      ORDER BY m.id
    ), '[]'::jsonb),
    COALESCE((SELECT cnt FROM total), 0)::BIGINT
  FROM matched m;
END;
$function$;

CREATE OR REPLACE FUNCTION public.get_programs_overview()
  RETURNS TABLE (
    slug            text,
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
  SELECT mv.slug, mv.program_name, mv.pi_name, mv.description, mv.is_public, mv.cycle,
    mv.target_count, mv.gratings, mv.fields, mv.observations, mv.jwst_pids,
    mv.n_observations, mv.last_reduced_at
  FROM public.mv_programs_overview mv
  ORDER BY mv.program_name;
$function$;

CREATE OR REPLACE FUNCTION public.get_spectra_for_sync (
  p_program_slugs       text[],
  p_user_id             uuid                     DEFAULT NULL::uuid,
  p_updated_since       timestamp with time zone DEFAULT NULL::timestamp WITH time zone,
  p_limit               integer                  DEFAULT 1000,
  p_include_counts      boolean                  DEFAULT true,
  p_include_unpublished boolean                  DEFAULT false,
  p_after_spectrum_id   text                     DEFAULT NULL::text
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
    SELECT s.id, s.spectrum_id, s.target_id, o.object_id AS object_id,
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
    JOIN targets t ON t.target_id = s.target_id
    LEFT JOIN objects o ON o.id = t.object_id
    -- Program scope on the row-local column: the keyset walk down
    -- idx_spectra_spectrum_id rejects out-of-scope rows without fetching the
    -- target first (a user with a few programs used to pay a targets lookup
    -- for every spectrum walked past).
    WHERE s.program_slug = ANY(p_program_slugs)
      AND (o.id IS NULL OR o.is_active = true)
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
      -- Keyset (#103): spectrum_id is UNIQUE (idx_spectra_spectrum_id), so a
      -- strict > needs no tiebreaker; keep the ordering column UNIQUE.
      AND (p_after_spectrum_id IS NULL OR s.spectrum_id > p_after_spectrum_id)
    ORDER BY s.spectrum_id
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
                              OR s.target_id IN (
                                SELECT t.target_id
                                FROM targets t
                                JOIN objects o ON o.id = t.object_id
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
        JOIN objects o ON o.id = t.object_id
        WHERE t.target_id = s.target_id
          AND o.is_active = false)
  ),
  -- Tombstones (see get_objects_for_sync): first incremental page only.
  deleted AS (
    SELECT COALESCE(array_agg(x.id ORDER BY x.id), '{}'::INTEGER[]) AS ids
    FROM (
      -- Un-published since the cursor: revoked for everyone, plus a draft an
      -- admin's mirror may carry. set_spectra_deploy_status's write reaches
      -- here because deploy_status is in bump_spectra_updated_at_trigger's
      -- column list.
      SELECT s.id
      FROM spectra s
      WHERE p_updated_since IS NOT NULL
        AND p_after_spectrum_id IS NULL
        AND s.program_slug = ANY(p_program_slugs)
        AND s.updated_at > p_updated_since
        AND NOT (s.deploy_status = 'published'
                 OR (p_include_unpublished AND s.deploy_status = 'draft'))
      UNION
      -- Members of an object soft-deleted since the cursor: the spectrum row
      -- itself did not change, so its own updated_at says nothing.
      SELECT s.id
      FROM spectra s
      JOIN targets t ON t.target_id = s.target_id
      JOIN objects o ON o.id = t.object_id
      WHERE p_updated_since IS NOT NULL
        AND p_after_spectrum_id IS NULL
        AND s.program_slug = ANY(p_program_slugs)
        AND o.is_active = false
        AND o.updated_at > p_updated_since
    ) x
  )
  SELECT
    COALESCE(jsonb_agg(
      jsonb_build_object(
        'id', m.id,
        'spectrum_id', m.spectrum_id,
        'target_id', m.target_id,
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
      -- Keyset (#103): page array must be spectrum_id-ordered (client cursors on
      -- the last element). matched has no post-ORDER joins, but pin it anyway.
      ORDER BY m.spectrum_id
    ), '[]'::jsonb),
    COALESCE((SELECT c.total_cnt FROM counts c), 0)::BIGINT,
    COALESCE((SELECT c.accessible_cnt FROM counts c), 0)::BIGINT,
    (SELECT d.ids FROM deleted d)
  FROM matched m;
END;
$function$;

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
    SELECT so.updated_at, so.spectrum_id
    FROM storage_objects so
    WHERE so.status = 'active'
      AND (p_product_types IS NULL OR so.product_type = ANY(p_product_types))
      AND ((p_observations IS NULL AND p_fields IS NULL)
           OR so.observation = ANY(COALESCE(p_observations, '{}'::TEXT[]))
           OR so.field = ANY(COALESCE(p_fields, '{}'::TEXT[])))
      AND (
        p_include_unpublished
        OR (so.spectrum_id IS NOT NULL AND EXISTS (
              -- Row-local program_slug (perf T2-A, #504): no targets hop, and
              -- idx_spectra_spectrum_id_scope answers it index-only.
              SELECT 1 FROM spectra s
              WHERE s.spectrum_id = so.spectrum_id
                AND s.deploy_status = 'published'
                AND s.program_slug = ANY(p_program_slugs)))
        OR (so.spectrum_id IS NULL AND so.deployment_id IS NOT NULL AND EXISTS (
              SELECT 1 FROM deployments d
              LEFT JOIN observations o ON o.name = d.observation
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
           so.spectrum_id, so.exposure_ref, so.deployment_id, so.cfpipe_version,
           so.created_at, so.updated_at
    FROM storage_objects so
    WHERE so.status = 'active'
      AND (p_product_types IS NULL OR so.product_type = ANY(p_product_types))
      AND ((p_observations IS NULL AND p_fields IS NULL)
           OR so.observation = ANY(COALESCE(p_observations, '{}'::TEXT[]))
           OR so.field = ANY(COALESCE(p_fields, '{}'::TEXT[])))
      AND (
        p_include_unpublished
        OR (so.spectrum_id IS NOT NULL AND EXISTS (
              -- Row-local program_slug (perf T2-A, #504): no targets hop, and
              -- idx_spectra_spectrum_id_scope answers it index-only.
              SELECT 1 FROM spectra s
              WHERE s.spectrum_id = so.spectrum_id
                AND s.deploy_status = 'published'
                AND s.program_slug = ANY(p_program_slugs)))
        OR (so.spectrum_id IS NULL AND so.deployment_id IS NOT NULL AND EXISTS (
              SELECT 1 FROM deployments d
              LEFT JOIN observations o ON o.name = d.observation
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
           OR so.spectrum_id IN (SELECT s2.spectrum_id FROM spectra s2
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
           OR scoped.spectrum_id IN (SELECT s2.spectrum_id FROM spectra s2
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
                        WHERE ob.name = so.observation
                          AND ob.program_slug = ANY(p_program_slugs)))
        AND (p_product_types IS NULL OR so.product_type = ANY(p_product_types))
        AND ((p_observations IS NULL AND p_fields IS NULL)
             OR so.observation = ANY(COALESCE(p_observations, '{}'::TEXT[]))
             OR so.field = ANY(COALESCE(p_fields, '{}'::TEXT[])))
      UNION
      SELECT so.id
      FROM storage_objects so
      JOIN spectra s ON s.spectrum_id = so.spectrum_id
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
        'spectrum_id', m.spectrum_id,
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
  LEFT JOIN spectra s ON s.spectrum_id = m.spectrum_id;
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
      WHEN 'objects' THEN EXISTS (SELECT 1 FROM public.objects o WHERE o.id = d.row_id)
      WHEN 'spectra' THEN EXISTS (SELECT 1 FROM public.spectra s WHERE s.id = d.row_id)
      WHEN 'storage' THEN EXISTS (SELECT 1 FROM public.storage_objects so WHERE so.id = d.row_id)
      WHEN 'photometry' THEN EXISTS (SELECT 1 FROM public.catalog_matches p WHERE p.id = d.row_id)
      WHEN 'line_fits' THEN EXISTS (SELECT 1 FROM public.line_fits f WHERE f.spectrum_id = d.row_id)
    END
  GROUP BY d.stream;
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
             'spectrum_id', s.spectrum_id, 'id', s.id, 'observation', s.observation,
             'program_slug', s.program_slug,
             -- the registry's (canonical) key of the final; fits_path is the legacy scheme
             'storage_key', COALESCE(so.storage_key, s.fits_path),
             'deploy_status', s.deploy_status,
             'file_hash', s.file_hash, 'science_hash', s.science_hash,
             'match', CASE WHEN v_sha IS NOT NULL AND s.file_hash = v_sha THEN 'file' ELSE 'science' END,
             'deployed_at', so.updated_at)
           ORDER BY s.spectrum_id), '[]'::jsonb)
      INTO v_live
      FROM spectra s
      LEFT JOIN LATERAL (SELECT so.storage_key, so.updated_at FROM storage_objects so
                          WHERE so.spectrum_id = s.spectrum_id AND so.product_type = 'nirspec_spec'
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
               'spectrum_id', so.spectrum_id, 'observation', so.observation, 'field', so.field,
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
             m.storage_key, m.program_slug, m.product_type, m.spectrum_id AS spectrum_name,
             m.archive_key, m.byte_state, m.stamped_hash, m.content_hash, m.science_hash,
             ds.id AS spectrum_db_id, ds.science_hash AS frozen_science_hash, ds.file_hash AS frozen_file_hash,
             CASE WHEN v_sha IS NOT NULL AND m.stamped_hash = v_sha THEN 'stamped'
                  -- delivered_hash: the bytes as a release serves them (a
                  -- mosaic is stored gzipped; its content_hash is of the
                  -- image inside), which is what a reader of download.sh hashes
                  WHEN v_sha IS NOT NULL AND (m.content_hash = v_sha OR m.delivered_hash = v_sha OR ds.file_hash = v_sha) THEN 'file'
                  ELSE 'science' END AS match
        FROM visible v
        JOIN dr_manifest m ON m.tag = v.tag
        -- the frozen spectrum row describes the spectrum FILE only: its
        -- sidecars (JSON, zfit, line fit) share the spectrum_id but are other
        -- bytes, matched by their own manifest hashes (local Codex)
        LEFT JOIN dr_spectra ds ON ds.tag = m.tag AND ds.spectrum_id = m.spectrum_id
                                AND m.product_type = 'nirspec_spec'
       WHERE ((v_sha IS NOT NULL AND (m.stamped_hash = v_sha OR m.content_hash = v_sha OR m.delivered_hash = v_sha OR ds.file_hash = v_sha))
              OR (v_sci IS NOT NULL AND (m.science_hash = v_sci OR ds.science_hash = v_sci)))
         AND (m.program_slug IS NULL OR m.program_slug = ANY (p_program_slugs))
    )
    SELECT COALESCE(jsonb_agg(jsonb_build_object(
             'tag', h.tag, 'state', h.state, 'published_at', h.published_at,
             'storage_key', h.storage_key, 'program_slug', h.program_slug,
             'product_type', h.product_type, 'spectrum_id', h.spectrum_name,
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
                                           WHERE ls.spectrum_id = h.spectrum_name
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

CREATE OR REPLACE FUNCTION public.log_deploy_event (
  p_action         text,
  p_actor          uuid    DEFAULT NULL::uuid,
  p_deployment_id  integer DEFAULT NULL::integer,
  p_observation    text    DEFAULT NULL::text,
  p_field          text    DEFAULT NULL::text,
  p_affected_count integer DEFAULT NULL::integer,
  p_metadata       jsonb   DEFAULT NULL::jsonb,
  p_host           text    DEFAULT NULL::text
)
  RETURNS uuid
  LANGUAGE plpgsql
  SECURITY DEFINER
  AS $function$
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
    JOIN public.objects o ON o.id = b.object_id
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
  JOIN public.objects o ON o.id = b.object_id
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
      FROM public.spectra s WHERE s.id = l.spectrum_id LIMIT 1
    ) s
    CROSS JOIN LATERAL (
      SELECT o.programs, o.has_published_spectrum, o.observations, o.is_active
      FROM public.objects o WHERE o.id = l.object_id LIMIT 1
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
    FROM public.spectra s WHERE s.id = l.spectrum_id LIMIT 1
  ) s
  -- phase 2a: the line row carries its object; no target hop, and staleness
  -- is a stored column of the fit, not a join clause between fit and object
  CROSS JOIN LATERAL (
    SELECT o.programs, o.has_published_spectrum, o.observations, o.is_active
    FROM public.objects o WHERE o.id = l.object_id LIMIT 1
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
    WHERE o.id = p_object_id
      AND NOT p_include_unpublished
      AND o.programs <@ p_program_slugs
      AND NOT EXISTS (
        SELECT 1
        FROM public.targets t
        JOIN public.spectra s ON s.target_id = t.target_id
        WHERE t.object_id = p_object_id
          AND s.deploy_status <> 'published'
      )
      AND o.n_spectra = (
        SELECT COUNT(*)::integer
        FROM public.targets t
        JOIN public.spectra s ON s.target_id = t.target_id
        WHERE t.object_id = p_object_id
      )
  ),
  m AS (
    SELECT t.target_id, t.program_slug, t.observation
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
    WHERE s.target_id IN (SELECT target_id FROM m)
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
    JOIN public.spectra s ON s.target_id = t.target_id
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
    JOIN public.spectra s ON s.target_id = t.target_id
    WHERE t.object_id IS NOT NULL
      AND t.program_slug = ANY(p_program_slugs)
      AND (p_include_unpublished OR s.deploy_status = 'published')
      AND s.grating = ANY(p_gratings);
  END IF;
END;
$function$;

CREATE OR REPLACE FUNCTION public.objects_matching_observation_filter (
  p_observations        text[],
  p_program_slugs       text[],
  p_include_unpublished boolean DEFAULT false
)
  RETURNS SETOF integer
  LANGUAGE plpgsql
  STABLE
  SET plan_cache_mode TO 'force_custom_plan'
  AS $function$
BEGIN
  RETURN QUERY
  SELECT DISTINCT t.object_id
  FROM public.targets t
  WHERE t.object_id IS NOT NULL
    AND t.program_slug = ANY(p_program_slugs)
    AND (p_include_unpublished OR t.has_published_spectrum)
    AND t.observation = ANY(p_observations);
END;
$function$;

CREATE OR REPLACE FUNCTION public.release_neighbors (
  p_tag       text,
  p_table     text,
  p_tree      jsonb,
  p_sort      text,
  p_direction text,
  p_name_col  text,
  p_name      text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '8s'
  AS $function$
DECLARE
  v_schema text;
BEGIN
  SELECT r.schema_name INTO v_schema FROM public.releases r WHERE r.tag = p_tag;
  IF v_schema IS NULL THEN RETURN NULL; END IF;
  RETURN public.dr_schema_neighbors(v_schema, p_table, p_tree, p_sort, p_direction, p_name_col, p_name);
END;
$function$;

CREATE OR REPLACE FUNCTION public.release_query (
  p_tag       text,
  p_table     text,
  p_tree      jsonb   DEFAULT NULL::jsonb,
  p_sort      text    DEFAULT NULL::text,
  p_direction text    DEFAULT 'asc'::text,
  p_limit     integer DEFAULT 50,
  p_after     jsonb   DEFAULT NULL::jsonb,
  p_count     boolean DEFAULT false,
  p_offset    integer DEFAULT 0
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '8s'
  AS $function$
DECLARE
  v_schema text;
BEGIN
  SELECT r.schema_name INTO v_schema FROM public.releases r WHERE r.tag = p_tag;
  IF v_schema IS NULL THEN RETURN NULL; END IF;
  RETURN public.dr_schema_query(v_schema, p_table, p_tree, p_sort, p_direction, p_limit, p_after, p_count, p_offset);
END;
$function$;

CREATE OR REPLACE FUNCTION public.release_query_correlations (
  p_schema text
)
  RETURNS jsonb
  LANGUAGE sql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
  -- (a schema that is not readable answers as an unknown one: {})
  SELECT CASE (SELECT i.data_model FROM dr_index_schemas i JOIN dr_releases r ON r.tag = i.tag
               WHERE i.schema_name = p_schema AND i.state = 'sealed' AND r.state IN ('published', 'retired'))
    WHEN 'spectroscopy/1' THEN $j${
      "objects": {
        "spectra":    "{T:spectra} {c} WHERE {c}.object_id = {p}.object_id",
        "lines":      "{T:lines} {c} JOIN {T:spectra} {c}_s ON {c}_s.spectrum_id = {c}.spectrum_id WHERE {c}_s.object_id = {p}.object_id",
        "line_fits":  "{T:line_fits} {c} JOIN {T:spectra} {c}_s ON {c}_s.spectrum_id = {c}.spectrum_id WHERE {c}_s.object_id = {p}.object_id",
        "photometry": "{T:photometry} {c} WHERE {c}.object_id = {p}.object_id",
        "files":      "{T:files} {c} JOIN {T:spectra} {c}_s ON {c}_s.spectrum_name = {c}.spectrum_name WHERE {c}_s.object_id = {p}.object_id"
      },
      "spectra": {
        "objects":    "{T:objects} {c} WHERE {c}.object_id = {p}.object_id",
        "lines":      "{T:lines} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
        "line_fits":  "{T:line_fits} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
        "photometry": "{T:photometry} {c} WHERE {c}.object_id = {p}.object_id",
        "files":      "{T:files} {c} WHERE {c}.spectrum_name = {p}.spectrum_name"
      },
      "lines": {
        "spectra":    "{T:spectra} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
        "line_fits":  "{T:line_fits} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
        "objects":    "{T:objects} {c} JOIN {T:spectra} {c}_s ON {c}_s.object_id = {c}.object_id WHERE {c}_s.spectrum_id = {p}.spectrum_id"
      },
      "line_fits": {
        "spectra":    "{T:spectra} {c} WHERE {c}.spectrum_id = {p}.spectrum_id",
        "lines":      "{T:lines} {c} WHERE {c}.spectrum_id = {p}.spectrum_id"
      },
      "photometry": {
        "objects":    "{T:objects} {c} WHERE {c}.object_id = {p}.object_id"
      },
      "files": {
        "spectra":    "{T:spectra} {c} WHERE {c}.spectrum_name = {p}.spectrum_name"
      }
    }$j$::jsonb
    WHEN 'workspace/1' THEN (
      SELECT jsonb_object_agg(e.key, e.value - 'object_list_members')
      FROM jsonb_each(public.catalog_query_correlations()) e
      WHERE e.key <> 'object_list_members')
    ELSE '{}'::jsonb END;
$function$;

REVOKE ALL ON FUNCTION "public"."release_query_correlations"(text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.release_query_whitelist (
  p_schema text
)
  RETURNS jsonb
  LANGUAGE sql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  AS $function$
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
$function$;

REVOKE ALL ON FUNCTION "public"."release_query_whitelist"(text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.release_summary (
  p_tag text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '8s'
  AS $function$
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
    format('%I.photometry', v_schema),
    -- the pointings of each observation, in the release's own columns (a
    -- release from before the table has none)
    CASE WHEN v_has_pointings
         THEN format('jsonb_build_object(''pointings'', COALESCE((SELECT jsonb_agg(to_jsonb(pt) - ''observation'' ORDER BY pt.pointing_id) FROM %I.pointings pt WHERE pt.observation = o.observation), ''[]''::jsonb))', v_schema)
         ELSE '''{}''::jsonb' END
  ) INTO v_out;
  RETURN v_out;
END;
$function$;

CREATE OR REPLACE FUNCTION public.snapshot_neighbors (
  p_tag       text,
  p_table     text,
  p_tree      jsonb,
  p_sort      text,
  p_direction text,
  p_name_col  text,
  p_name      text
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '8s'
  AS $function$
DECLARE
  v_schema text := public.dr_snapshot_schema(p_tag);
BEGIN
  IF v_schema IS NULL THEN RETURN NULL; END IF;
  RETURN public.dr_schema_neighbors(v_schema, p_table, p_tree, p_sort, p_direction, p_name_col, p_name);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."snapshot_neighbors"(text, text, jsonb, text, text, text, text) FROM PUBLIC, "anon";

CREATE OR REPLACE FUNCTION public.snapshot_query (
  p_tag       text,
  p_table     text,
  p_tree      jsonb   DEFAULT NULL::jsonb,
  p_sort      text    DEFAULT NULL::text,
  p_direction text    DEFAULT 'asc'::text,
  p_limit     integer DEFAULT 50,
  p_after     jsonb   DEFAULT NULL::jsonb,
  p_count     boolean DEFAULT false,
  p_offset    integer DEFAULT 0
)
  RETURNS jsonb
  LANGUAGE plpgsql
  STABLE
  SET search_path TO 'public', 'pg_temp'
  SET statement_timeout TO '8s'
  AS $function$
DECLARE
  v_schema text := public.dr_snapshot_schema(p_tag);
BEGIN
  IF v_schema IS NULL THEN RETURN NULL; END IF;
  RETURN public.dr_schema_query(v_schema, p_table, p_tree, p_sort, p_direction, p_limit, p_after, p_count, p_offset);
END;
$function$;

REVOKE ALL ON FUNCTION "public"."snapshot_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) FROM PUBLIC, "anon";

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
      SELECT sp.program_slug, sp.observation, t.field, sp.grating, sp.target_id, sp.file_size,
             sp.crds_context, sp.cfpipe_version, sp.jwst_version, sp.reduced_at
      FROM %1$I.spectra sp JOIN %1$I.targets t ON t.target_id = sp.target_id
    ),
    obs AS (
      SELECT s.observation, min(s.program_slug) AS program_slug, min(s.field) AS field,
             array_agg(DISTINCT s.grating ORDER BY s.grating) AS gratings,
             count(DISTINCT s.target_id) AS target_count, count(*) AS spectrum_count,
             COALESCE(sum(s.file_size), 0) AS total_size_bytes,
             max(s.crds_context) AS crds_context, max(s.cfpipe_version) AS cfpipe_version,
             max(s.jwst_version) AS jwst_version, max(s.reduced_at) AS reduced_at
      FROM s GROUP BY s.observation
    ),
    prog AS (
      SELECT s.program_slug, count(DISTINCT s.target_id) AS target_count,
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
                               WHERE ot.program_slug = p.program_slug AND ot.name = ANY(p.observations) AND ot.jwst_program_id IS NOT NULL))
          ORDER BY p.program_slug), '[]'::jsonb)
        FROM prog p LEFT JOIN %1$I.programs pt ON pt.slug = p.program_slug),
      'observations', (SELECT COALESCE(jsonb_agg(jsonb_build_object(
          'observation', o.observation, 'program_slug', o.program_slug, 'field', o.field, 'gratings', o.gratings,
          'target_count', o.target_count, 'spectrum_count', o.spectrum_count, 'total_size_bytes', o.total_size_bytes,
          'crds_context', o.crds_context, 'cfpipe_version', o.cfpipe_version, 'jwst_version', o.jwst_version,
          'reduced_at', o.reduced_at, 'jwst_program_id', ot.jwst_program_id, 'pointings', ot.pointings,
          'n_pointings', CASE WHEN jsonb_typeof(ot.pointings) = 'array' THEN jsonb_array_length(ot.pointings) END)
          ORDER BY o.observation), '[]'::jsonb)
        FROM obs o LEFT JOIN %1$I.observations ot ON ot.name = o.observation),
      'fields', (SELECT COALESCE(jsonb_agg(DISTINCT s.field), '[]'::jsonb) FROM s),
      'gratings', (SELECT COALESCE(jsonb_agg(DISTINCT s.grating), '[]'::jsonb) FROM s),
      'bands', (SELECT COALESCE(jsonb_agg(DISTINCT ph.band), '[]'::jsonb) FROM %1$I.photometry ph),
      'totals', jsonb_build_object(
          'n_programs', (SELECT count(*) FROM prog), 'n_observations', (SELECT count(*) FROM obs),
          'n_objects', (SELECT count(*) FROM %1$I.objects),
          'n_targets', (SELECT count(DISTINCT target_id) FROM s), 'n_spectra', (SELECT count(*) FROM s),
          'total_size_bytes', (SELECT COALESCE(sum(file_size), 0) FROM s),
          'latest_cfpipe_version', (SELECT max(cfpipe_version) FROM s))
    )$q$, v_schema) INTO v_out;
  RETURN v_out;
END;
$function$;

REVOKE ALL ON FUNCTION "public"."snapshot_summary"(text) FROM PUBLIC, "anon";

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
    -- is what the old `o.id IS NULL OR NOT stale(...)` form meant)
    AND (p_include_stale OR NOT f.stale_redshift);
$function$;

CREATE OR REPLACE FUNCTION public.stamp_inspector()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path TO 'public', 'pg_temp'
  AS $function$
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
$function$;

REVOKE ALL ON FUNCTION "public"."stamp_inspector"() FROM PUBLIC, "anon";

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
            SELECT array_agg(s.id ORDER BY s.id)
            FROM targets t
            JOIN spectra s ON s.target_id = t.target_id
            WHERE t.object_id = NEW.id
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

ALTER TABLE "public"."deploy_events"
  ADD CONSTRAINT "deploy_events_action_check"
    CHECK
    ((action = ANY (ARRAY['upload'::text, 'publish'::text, 'revoke'::text, 'recover'::text, 'supersede'::text, 'delete'::text, 'config_sync'::text, 'archive'::text,
    'collect'::text, 'freeze'::text, 'publish_dr'::text, 'withdraw_dr'::text, 'page_dr'::text, 'retire_dr'::text])));

ALTER TABLE "public"."deployments"
  ADD CONSTRAINT "deployments_changelog_check" CHECK (((changelog IS NULL) OR ((char_length(changelog) >= 1) AND (char_length(changelog) <= 2000))));

ALTER TABLE "public"."dr_docs"
  ADD CONSTRAINT "dr_docs_tag_fkey" FOREIGN KEY (TAG) REFERENCES public.dr_releases(TAG) ON DELETE CASCADE;

ALTER TABLE "public"."dr_index_schemas"
  ADD CONSTRAINT "dr_index_schemas_tag_fkey" FOREIGN KEY (TAG) REFERENCES public.dr_releases(TAG);

ALTER TABLE "public"."dr_manifest"
  DROP CONSTRAINT "dr_manifest_byte_state_check";

ALTER TABLE "public"."dr_manifest"
  ADD CONSTRAINT "dr_manifest_byte_state_check" CHECK ((byte_state = ANY (ARRAY['pending'::text, 'copied'::text, 'stamped'::text, 'failed'::text, 'retired'::text]))) NOT VALID;

ALTER TABLE "public"."dr_releases"
  ADD CONSTRAINT "dr_releases_scope_check" CHECK (((scope IS NULL) OR ((scope = 'nirspec'::text) AND (field IS NULL)) OR ((scope = 'imaging'::text) AND (field IS NOT NULL))));

ALTER TABLE "public"."dr_releases"
  ADD CONSTRAINT "dr_releases_state_check"
    CHECK
    ((state = ANY (ARRAY['draft'::text, 'freezing'::text, 'frozen'::text, 'failed'::text, 'exporting'::text, 'exported'::text, 'copying'::text, 'ready'::text, 'purging'::text,
    'published'::text, 'withdrawn'::text, 'retired'::text])));

ALTER TABLE "public"."storage_objects"
  DROP CONSTRAINT "storage_objects_product_type_check";

ALTER TABLE "public"."storage_objects"
  ADD CONSTRAINT "storage_objects_product_type_check"
    CHECK
    ((product_type = ANY (ARRAY['nirspec_spec'::text, 'spectrum_json'::text, 'spectrum_1d_json'::text, 'zfit'::text, 'nirspec_lines'::text, 'nirspec_lines_json'::text,
    'nirspec_redshifts'::text,
    'nirspec_spectrum_exposure'::text,
    'nirspec_rate'::text,
    'rgb'::text,
    'sed'::text,
    'nircam_exposure'::text,
    'nircam_exposure_preview'::text,
    'nircam_exposure_full'::text,
    'nircam_mosaic'::text,
    'nircam_rgb'::text,
    'nircam_expmap'::text,
    'nircam_expmap_plot'::text,
    'nircam_mosaic_thumbnail'::text,
    'nircam_mosaic_quicklook'::text,
    'nircam_layout'::text,
    'nircam_mosaic_manifest'::text,
    'nircam_align_catalog'::text,
    'tile'::text,
    'photometry_pz'::text,
    'nirspec_manual_mask'::text,
    'nirspec_stuck_shutters'::text,
    'nirspec_bkg_override'::text,
    'nircam_mask'::text,
    'nircam_astrom_cat'::text,
    'nircam_bad_pixel'::text,
    'nircam_flat'::text,
    'nircam_wisp'::text,
    'miri_exposure'::text,
    'miri_exposure_preview'::text,
    'miri_exposure_full'::text,
    'miri_mosaic'::text,
    'miri_mosaic_thumbnail'::text,
    'miri_mosaic_quicklook'::text,
    'miri_expmap'::text, 'miri_expmap_plot'::text, 'miri_layout'::text, 'miri_mosaic_manifest'::text, 'miri_align_catalog'::text, 'miri_mask'::text, 'miri_superbg'::text]))) NOT VALID;

ALTER TABLE "public"."storage_objects"
  DROP CONSTRAINT "storage_objects_root_status_check";

ALTER TABLE "public"."storage_objects"
  ADD CONSTRAINT "storage_objects_root_status_check"
    CHECK
    ((((root = 'live'::text) AND (status <> ALL (ARRAY['archived'::text, 'collected'::text]))) OR ((root = 'archive'::text) AND (status = ANY (ARRAY['archived'::text,
    'collecting'::text, 'collected'::text])) AND ((storage_key ~~ 'archive/%'::text) OR (storage_key ~~ 'public/%'::text))))) NOT VALID;

CREATE VIEW "public"."releases" AS  SELECT r.tag,
        CASE r.scope
            WHEN 'nirspec'::text THEN 'spectroscopy'::text
            WHEN 'imaging'::text THEN 'imaging'::text
            ELSE NULL::text
        END AS collection,
    r.field,
    r.version_label AS version,
    r.state,
    r.doi,
    r.published_at,
    i.data_model,
    i.schema_name,
    (EXISTS ( SELECT 1
           FROM public.dr_index_schemas s
          WHERE ((s.tag = r.tag) AND (s.kind = 'snapshot'::text) AND (s.state = 'sealed'::text)))) AS has_snapshot
   FROM (public.dr_releases r
     LEFT JOIN public.dr_index_schemas i ON (((i.tag = r.tag) AND (i.kind = 'release'::text) AND (i.state = 'sealed'::text))))
  WHERE (r.state = ANY (ARRAY['published'::text, 'retired'::text]));

CREATE VIEW "reader"."objects" WITH (security_barrier=true) AS  WITH pub AS (
         SELECT COALESCE(array_agg(p.slug), '{}'::text[]) AS slugs
           FROM public.programs p
          WHERE p.is_public
        )
 SELECT o.id,
    o.object_id,
    o.field,
    o.ra,
    o."dec",
    o.created_at,
        CASE
            WHEN a.use_stored THEN o.n_targets
            ELSE a.n_targets
        END AS n_targets,
        CASE
            WHEN a.use_stored THEN o.n_spectra
            ELSE a.n_spectra
        END AS n_spectra,
        CASE
            WHEN a.use_stored THEN o.programs
            ELSE a.programs
        END AS programs,
        CASE
            WHEN a.use_stored THEN o.gratings
            ELSE a.gratings
        END AS gratings,
        CASE
            WHEN a.use_stored THEN o.observations
            ELSE a.observations
        END AS observations,
        CASE
            WHEN a.use_stored THEN o.max_snr
            ELSE a.max_snr
        END AS max_snr,
        CASE
            WHEN a.use_stored THEN o.max_exposure_time
            ELSE a.max_exposure_time
        END AS max_exposure_time,
    o.photo_z,
    o.photo_z_err_lo,
    o.photo_z_err_hi,
    o.has_photometry,
    o.updated_at,
    o.redshift_auto,
    o.redshift_inspected,
    o.redshift_quality,
    o.inspected_used_auto,
    o.redshift,
    o.last_inspected_at,
    o.last_inspected_by,
    o.last_data_change_at,
    o.staleness_reason,
    o.reviewed_spectrum_ids,
    o.needs_review,
    o.version,
    o.is_active,
    o.has_published_spectrum,
        CASE
            WHEN a.use_stored THEN o.search_text
            ELSE a.search_text
        END AS search_text,
    o.is_public
   FROM ((public.objects o
     CROSS JOIN pub)
     CROSS JOIN LATERAL ( WITH m AS (
                 SELECT t.target_id,
                    t.program_slug,
                    t.observation
                   FROM public.targets t
                  WHERE ((t.object_id = o.id) AND t.is_public AND t.has_published_spectrum)
                ), sp AS (
                 SELECT s.grating,
                    s.signal_to_noise,
                    s.exposure_time
                   FROM public.spectra s
                  WHERE ((s.target_id IN ( SELECT m.target_id
                           FROM m)) AND s.is_public AND (s.deploy_status = 'published'::text))
                )
         SELECT ((o.programs <@ pub.slugs) AND (NOT (EXISTS ( SELECT 1
                   FROM public.targets t
                  WHERE ((t.object_id = o.id) AND ((NOT t.is_public) OR (NOT t.has_published_spectrum)))))) AND (NOT (EXISTS ( SELECT 1
                   FROM (public.targets t
                     JOIN public.spectra s ON ((s.target_id = t.target_id)))
                  WHERE ((t.object_id = o.id) AND ((NOT s.is_public) OR (s.deploy_status <> 'published'::text))))))) AS use_stored,
            COALESCE(( SELECT array_agg(DISTINCT m.program_slug ORDER BY m.program_slug) AS array_agg
                   FROM m), '{}'::text[]) AS programs,
            COALESCE(( SELECT array_agg(DISTINCT sp.grating ORDER BY sp.grating) AS array_agg
                   FROM sp
                  WHERE (sp.grating IS NOT NULL)), '{}'::text[]) AS gratings,
            COALESCE(( SELECT array_agg(DISTINCT m.observation ORDER BY m.observation) AS array_agg
                   FROM m
                  WHERE (m.observation IS NOT NULL)), '{}'::text[]) AS observations,
            (( SELECT count(*) AS count
                   FROM m))::integer AS n_targets,
            (( SELECT count(*) AS count
                   FROM sp))::integer AS n_spectra,
            ( SELECT max(sp.signal_to_noise) AS max
                   FROM sp) AS max_snr,
            ( SELECT max(sp.exposure_time) AS max
                   FROM sp) AS max_exposure_time,
            concat_ws(' '::text, o.object_id, ( SELECT string_agg(DISTINCT m.target_id, ' '::text) AS string_agg
                   FROM m), ( SELECT string_agg(DISTINCT m.program_slug, ' '::text) AS string_agg
                   FROM m), ( SELECT string_agg(DISTINCT m.observation, ' '::text) AS string_agg
                   FROM m)) AS search_text) a)
  WHERE (o.is_public AND o.is_active AND o.has_published_spectrum);

CREATE INDEX idx_dr_releases_field_published ON public.dr_releases USING btree (field, published_at)
  WHERE (field IS NOT NULL);

CREATE UNIQUE INDEX idx_dr_releases_scope_version ON public.dr_releases USING btree (scope, COALESCE(field, ''::text), version_label)
  WHERE (version_label IS NOT NULL);

CREATE TRIGGER stamp_inspector_trigger
  BEFORE INSERT OR UPDATE ON public.objects
  FOR EACH ROW
  EXECUTE FUNCTION public.stamp_inspector();

CREATE POLICY "select_dr_catalog_matches" ON "public"."dr_catalog_matches"
  FOR SELECT
  TO "authenticated"
  USING (( SELECT public.is_admin() AS is_admin));

CREATE POLICY "reader_select_dr_docs" ON "public"."dr_docs"
  FOR SELECT
  TO "anon", "campfire_reader"
  USING ((EXISTS ( SELECT 1
   FROM public.dr_releases r
  WHERE ((r.tag = dr_docs.tag) AND (r.state = ANY (ARRAY['published'::text, 'retired'::text]))))));

CREATE POLICY "select_dr_docs" ON "public"."dr_docs"
  FOR SELECT
  TO "authenticated"
  USING ((( SELECT (NOT public.is_link_account())) AND (TAG = ANY (( SELECT public.dr_visible_tags() AS dr_visible_tags)::text[]))));

CREATE POLICY "reader_select_dr_fields" ON "public"."dr_fields"
  FOR SELECT
  TO "anon", "campfire_reader"
  USING (((EXISTS ( SELECT 1
   FROM public.dr_releases r
  WHERE ((r.tag = dr_fields.tag) AND (r.state = ANY (ARRAY['published'::text, 'retired'::text]))))) AND (EXISTS ( SELECT 1
   FROM public.dr_mosaics ni
  WHERE ((ni.tag = dr_fields.tag) AND (ni.field = dr_fields.name) AND (ni.deploy_status = 'published'::text))))));

CREATE POLICY "select_dr_filter_options" ON "public"."dr_filter_options"
  FOR SELECT
  TO "authenticated"
  USING (( SELECT public.is_admin() AS is_admin));

CREATE POLICY "admin_select_dr_index_schemas" ON "public"."dr_index_schemas"
  FOR SELECT
  TO "authenticated"
  USING (( SELECT public.is_admin() AS is_admin));

CREATE POLICY "select_dr_line_fits" ON "public"."dr_line_fits"
  FOR SELECT
  TO "authenticated"
  USING (( SELECT public.is_admin() AS is_admin));

CREATE POLICY "select_dr_lines" ON "public"."dr_lines"
  FOR SELECT
  TO "authenticated"
  USING (( SELECT public.is_admin() AS is_admin));

CREATE POLICY "reader_select_dr_manifest" ON "public"."dr_manifest"
  FOR SELECT
  TO "anon", "campfire_reader"
  USING (((spectrum_id IS NULL) AND (program_slug IS NULL) AND (EXISTS ( SELECT 1
   FROM public.dr_releases r
  WHERE ((r.tag = dr_manifest.tag) AND (r.state = ANY (ARRAY['published'::text, 'retired'::text])))))));

CREATE POLICY "reader_select_dr_mosaics" ON "public"."dr_mosaics"
  FOR SELECT
  TO "anon", "campfire_reader"
  USING (((deploy_status = 'published'::text) AND (EXISTS ( SELECT 1
   FROM public.dr_releases r
  WHERE ((r.tag = dr_mosaics.tag) AND (r.state = ANY (ARRAY['published'::text, 'retired'::text])))))));

CREATE POLICY "select_dr_objects" ON "public"."dr_objects"
  FOR SELECT
  TO "authenticated"
  USING (( SELECT public.is_admin() AS is_admin));

CREATE POLICY "select_dr_photometry" ON "public"."dr_photometry"
  FOR SELECT
  TO "authenticated"
  USING (( SELECT public.is_admin() AS is_admin));

CREATE POLICY "reader_select_dr_releases" ON "public"."dr_releases"
  FOR SELECT
  TO "anon", "campfire_reader"
  USING ((state = ANY (ARRAY['published'::text, 'retired'::text])));

CREATE POLICY "select_dr_spectra" ON "public"."dr_spectra"
  FOR SELECT
  TO "authenticated"
  USING (( SELECT public.is_admin() AS is_admin));

CREATE POLICY "select_dr_targets" ON "public"."dr_targets"
  FOR SELECT
  TO "authenticated"
  USING (( SELECT public.is_admin() AS is_admin));

COMMENT ON FUNCTION "public"."archive_object_references"(text, text, text) IS 'The release tags whose manifest references an archive object (P4e): by archive_key (the byte pass''s copy) or by (storage_key, content_hash) against the object''s archived_from_key / content_hash (a retained copy). A row a retired release gave up (byte_state retired) does not count. Empty = collectable. Internal to archive_collectable / dr_purge_archive_plan / dr_retire_archive_plan / dr_archive_collect_begin.';

COMMENT ON FUNCTION "public"."catalog_match_ids"(text, jsonb, text[], boolean, uuid) IS 'The ids of the objects / spectra / targets a predicate tree selects (Catalog Read Model phase 3), evaluated under the caller''s RLS against the live tables, plus the explicit scope (p_program_slugs / p_include_unpublished / p_viewer_id) a service-role caller must pass. Feeds the list RPCs'' p_object_ids / p_spectrum_ids.';

COMMENT ON FUNCTION "public"."dr_bundle_set"(text, jsonb) IS 'Record a data release''s bundle (the small archive of its tables, page, docs, citation, file list and download script) after `campfire dr bundle` uploaded it to dr/<tag>/bundle/<sha16>/<name>. Returns the previous bundle''s key (removed_key) for the CLI to delete. Admin only; not for a draft, freezing or withdrawn release.';

COMMENT ON FUNCTION "public"."dr_bytes_pending"(text, text, integer, boolean, text) IS 'One keyset page (by storage_key, at most 2000) of a data release''s members still to archive (P4c): pending, plus failed when asked, optionally under one key prefix; per member the source of its frozen bytes (the live key while it still holds them, else the retained archive copy, else NULL), a stamped archive object of the same science from another PUBLISHED (or withdrawn) release to reuse (D-P4-6), the registry metadata for the archive row, the tombstone of its copy target if a collection deleted that key lately (target_collected_at, P4e) and page_at, the server time the page was handed out, which the pass carries into its outcomes so dr_bytes_mark can refuse one whose key a collection deleted after. Admin or service_role.';

COMMENT ON FUNCTION "public"."dr_docs_set"(text, jsonb) IS 'Replace the documentation pages a data release keeps as its own copy: a JSON array of {slug, title, markdown} in display order. Admin only. From the freeze onwards, also after publication (page_updated_at then records the edit); refused for a withdrawn release.';

COMMENT ON FUNCTION "public"."dr_enqueue_freeze"(text, jsonb, text, boolean, text) IS 'Start a data-release freeze (P4a; `campfire dr freeze`). Admin or service_role. Validates the tag and components (one scope per release: nirspec with its photometry, or one imaging field with every instrument that has published mosaics of it; imaging/<field> is expanded to those), refuses while a deploy lease is live or the tag is published, writes the dr_releases row in state freezing with its scope, field and the optional version label, and schedules a one-shot pg_cron job for dr_freeze_job (D-P4-1); runs it inline where pg_cron is absent or when p_inline. Returns the row summary.';

COMMENT ON FUNCTION "public"."dr_export_partitions"(text) IS 'Every (stream, partition) of a data release that has rows, with the export storage key and the row count. One ''public'' file per table for the programs public at the freeze; field-level file lists by component. Admin or service_role.';

COMMENT ON FUNCTION "public"."dr_index_begin"(text, text, text, jsonb, jsonb) IS 'Create the index schema of a data release (rel_<tag>) and its empty tables from the columns the release''s files declare. Followed by dr_index_load per batch of rows and dr_index_seal. A load that stopped halfway is started over; a sealed index must be dropped first (dr_index_drop). Admin only; spectroscopy releases with a bundle.';

COMMENT ON FUNCTION "public"."dr_index_drop"(text, text) IS 'Drop the index schema of a data release (to rebuild it from the release''s files). Admin only.';

COMMENT ON FUNCTION "public"."dr_index_load"(text, text, text, jsonb) IS 'Insert a batch of rows (a JSON array of objects keyed by column name) into a table of a release index being loaded. Admin only.';

COMMENT ON FUNCTION "public"."dr_index_seal"(text, text) IS 'Seal the index schema of a data release after its rows are loaded: row counts checked against the files'' declarations, keys and join indexes added, writes rejected by trigger, the schema owned by campfire_release_owner, SELECT granted to service_role, and to anon, authenticated and campfire_reader while the release is published or retired (dr_index_reader_grants). Refuses any kind but release. Admin only.';

COMMENT ON FUNCTION "public"."dr_member_pool"(text, text[]) IS 'The archive pool (public / archive) of a release member, from its program and the programs public at the freeze. The byte pass writes there and dr_bytes_mark enforces it.';

COMMENT ON FUNCTION "public"."dr_object_redshift_source"(text, integer, text[]) IS 'Where a frozen object''s redshift comes from, for a release holding the given programs: the name of the release spectrum whose automatic redshift it is, ''manual'' (set by an inspector), ''external'' (not traceable to a spectrum in the release), or NULL. Internal to the export functions and the service role.';

COMMENT ON FUNCTION "public"."dr_page_set"(text, text, jsonb) IS 'Set a data release''s page document (P6b-3): the markdown shown on /releases/<tag> and its figures as dr_manifest rows of component ''page''. Assets are content-addressed, dr/<tag>/page/<first 16 hex of the sha256>/<name>, already uploaded (never overwritten), so they enter as copied. Returns {tag, state, markdown_bytes, assets, removed_keys}: removed_keys are the previous page rows'' keys this call retired, the only keys the CLI may delete. Admin only. From the freeze onwards, also after publication (page_updated_at then records the edit); refused for a withdrawn release.';

COMMENT ON FUNCTION "public"."dr_program_roster"(text) IS 'The programs of a release (those public at its freeze), each with spectra, cfpipe_versions and crds_contexts: what campfire cite and the release record list. The same for every caller.';

COMMENT ON FUNCTION "public"."dr_public_programs"(text) IS 'The programs of a data release that were public at its freeze (every frozen spectrum of the program is public): the programs its ''public'' export partition holds. Internal to the export functions and the service role.';

COMMENT ON FUNCTION "public"."dr_retire"(text) IS 'Retire a published imaging field release: published -> retired (terminal; a second call returns the row). The release stays visible; its mosaic and exposure-map rows (dr_retired_product_types) become byte_state retired (unavailable, and no longer archive references), and `campfire dr retire` then collects the objects dr_retire_archive_plan lists. A retire_dr deploy event. Admin or service_role.';

COMMENT ON FUNCTION "public"."dr_retire_archive_plan"(text, bigint, integer) IS 'One keyset page (by id, at most 2000) of the archive objects a RETIRED field release named through its mosaic and exposure-map rows and no release references any more, plus the collecting rows an interrupted run left. `campfire dr retire` runs dr_archive_collect_begin (no tag), deletes the bytes, dr_archive_collect_finish. Admin or service_role.';

COMMENT ON FUNCTION "public"."dr_retired_product_types"() IS 'The product types whose files a retired field release gives up (the mosaics and exposure maps of every instrument); every other member of a retired release stays archived. dr_retire marks those rows byte_state retired, which is what readers and the archive reference rule test.';

COMMENT ON FUNCTION "public"."dr_set_authors"(text, jsonb) IS 'Set the ordered list a data release is cited as: a JSON array of {name}. The freeze seeds it from the deployers of the frozen files; an admin edits it at any time. Admin only.';

COMMENT ON FUNCTION "public"."dr_set_changes"(text, jsonb) IS 'Record what changed in a data release since the one before it, per component (counts.changes; see `campfire dr release`). Between the freeze and publication only. Admin or service_role.';

COMMENT ON FUNCTION "public"."dr_snapshot_build"(text) IS 'Build the snapshot schema of a spectroscopy release (snap_<tag>): the frozen catalog of every program, copied from the frozen rows, sealed, with each table''s row-level rule the live table''s (program membership as of the request). SELECT to authenticated and service_role only. Dropped with dr_index_drop(tag, ''snapshot''). Admin only.';

COMMENT ON FUNCTION "public"."dr_snapshot_describe"(text) IS 'The tables of a sealed snapshot (name, key, rows, typed columns): the header of its dump. Admin only.';

COMMENT ON FUNCTION "public"."dr_snapshot_dump_page"(text, text, bigint, integer) IS 'A page of rows of a sealed snapshot table as JSON objects, every program''s, for the snapshot''s dump. Admin only.';

COMMENT ON FUNCTION "public"."dr_snapshot_dump_set"(text, jsonb) IS 'Record the dump files of a sealed snapshot ({<table>: {storage_key, sha256, rows}} under dr/<tag>/snapshot/). Admin only.';

COMMENT ON FUNCTION "public"."dr_snapshot_restore_begin"(text, jsonb, jsonb) IS 'Create the empty tables of a snapshot from its dump''s header, to restore it: rows follow through dr_index_load(tag, ''snapshot'', table, rows), then dr_snapshot_restore_seal. Admin only.';

COMMENT ON FUNCTION "public"."dr_snapshot_restore_seal"(text) IS 'Seal a snapshot restored from its dump: row counts checked, keys, row-level rules, write triggers and grants as dr_snapshot_build applies them. Admin only.';

COMMENT ON FUNCTION "public"."dr_visible_tags"() IS 'Data-release tags the caller may read: published and retired ones for everyone (link accounts are excluded by the policies themselves), every state for admins. Uncorrelated in the dr_* policies so it is evaluated once per query.';

COMMENT ON FUNCTION "public"."release_neighbors"(text, text, jsonb, text, text, text, text) IS 'Where one row stands in a filtered, sorted table of a published data release, and the rows either side of it ({"prev", "next", "index", "total"}; NULL when the tree does not select it). Public, like release_query.';

COMMENT ON FUNCTION "public"."release_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) IS 'Rows of one table of a published data release ({"rows", "next", "total"}), filtered by a predicate tree over the release''s own tables and columns, sorted by a column of the table (missing values last, the key breaking ties) and keyset-paged ("next" goes back as p_after). Public: a release is the same for every reader. NULL when the tag is not a published release with a schema; 22023 for anything its columns do not allow.';

COMMENT ON FUNCTION "public"."release_summary"(text) IS 'Programs, observations, fields, gratings, photometry bands and totals of a published data release, counted from the release''s own tables. Public. NULL when the tag is not a published release with a schema.';

COMMENT ON FUNCTION "public"."snapshot_neighbors"(text, text, jsonb, text, text, text, text) IS 'release_neighbors over a release''s snapshot, as the caller.';

COMMENT ON FUNCTION "public"."snapshot_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) IS 'release_query over a release''s snapshot: the whole frozen catalog, proprietary programs included, in the live catalog''s tables and columns. Runs as the caller, so each account reads the programs it may read today. NULL when the release has no snapshot.';

COMMENT ON FUNCTION "public"."snapshot_summary"(text) IS 'release_summary for a release''s snapshot, counted under the caller''s row rules: the programs, observations and counts this account may read. NULL when the release has no snapshot.';

COMMENT ON TABLE "public"."dr_docs" IS 'The documentation pages a data release keeps as its own copy (slug, title, markdown), shown under /releases/<tag>/docs/<slug>. Written by dr_docs_set; editable at any time. Readable wherever the release is.';

COMMENT ON TABLE "public"."dr_index_schemas" IS 'Index schemas of data releases: one row per release and kind with the schema name (rel_<tag>), the data model, the load state (loading, sealed) and what it was loaded from. Written only by the dr_index_* functions; admin-only. Readers use the public.releases view.';

COMMENT ON TABLE "public"."dr_manifest" IS 'Storage objects referenced by a data release (one row per live key at the freeze) and the archive copy the byte pass (P4c) makes for each: archive_key, byte_state pending → copied/stamped, stamped_hash; retired = a file a retired field release gave up (the row stays as the record, the file is unavailable). Program-scoped rows carry program_slug; field-level rows (mosaics) carry field.';

COMMENT ON TABLE "public"."dr_releases" IS 'Data releases (P4a): one row per tag with the freeze/export/byte-pass state machine, provenance (who, when, snapshot xmin, counts) and the publication fields. A release has one scope: the NIRSpec catalog (scope nirspec) or one imaging field with all its instruments (scope imaging, field); version_label is the version shown to users. Readable by authenticated non-link accounts once published, by admins always; written only through the dr_* RPCs.';

COMMENT ON VIEW "public"."releases" IS 'Public registry of CAMPFIRE data releases: tag, collection (spectroscopy, imaging), field, version, state (published, retired), DOI, and for a spectroscopy release the data model and the schema that holds its tables (SELECT * FROM <schema_name>.objects); has_snapshot says whether signed-in members can also browse the frozen catalog of every program.';

COMMENT ON VIEW "reader"."objects" IS 'objects for the public SQL reader (campfire_reader): the public, active objects with a published spectrum, their member aggregates computed over public published members only. Same columns as public.objects.';

GRANT EXECUTE ON FUNCTION "public"."dr_bundle_set"(text, jsonb) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_bundle_set"(text, jsonb) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_bundle_set"(text, jsonb) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_bundle_set"(text, jsonb) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_bytes_pending"(text, text, integer, boolean, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_bytes_pending"(text, text, integer, boolean, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_bytes_pending"(text, text, integer, boolean, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_bytes_pending"(text, text, integer, boolean, text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_docs_set"(text, jsonb) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_docs_set"(text, jsonb) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_docs_set"(text, jsonb) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_docs_set"(text, jsonb) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_enqueue_freeze"(text, jsonb, text, boolean, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_enqueue_freeze"(text, jsonb, text, boolean, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_enqueue_freeze"(text, jsonb, text, boolean, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_enqueue_freeze"(text, jsonb, text, boolean, text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_index_begin"(text, text, text, jsonb, jsonb) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_index_begin"(text, text, text, jsonb, jsonb) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_begin"(text, text, text, jsonb, jsonb) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_begin"(text, text, text, jsonb, jsonb) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_index_drop"(text, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_index_drop"(text, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_drop"(text, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_drop"(text, text) TO "service_role";

REVOKE ALL ON FUNCTION "public"."dr_index_drop_internal"(text, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_drop_internal"(text, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_drop_internal"(text, text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_index_load"(text, text, text, jsonb) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_index_load"(text, text, text, jsonb) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_load"(text, text, text, jsonb) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_load"(text, text, text, jsonb) TO "service_role";

REVOKE ALL ON FUNCTION "public"."dr_index_reader_grants"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_reader_grants"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_reader_grants"(text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_index_reject_write"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_index_reject_write"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_reject_write"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_reject_write"() TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_index_schema_name"(text, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_index_schema_name"(text, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_schema_name"(text, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_schema_name"(text, text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_index_seal"(text, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_index_seal"(text, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_seal"(text, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_index_seal"(text, text) TO "service_role";

REVOKE ALL ON FUNCTION "public"."dr_member_pool"(text, text[]) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_member_pool"(text, text[]) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_member_pool"(text, text[]) TO "service_role";

REVOKE ALL ON FUNCTION "public"."dr_object_redshift_source"(text, integer, text[]) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_object_redshift_source"(text, integer, text[]) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_object_redshift_source"(text, integer, text[]) TO "service_role";

REVOKE ALL ON FUNCTION "public"."dr_program_roster"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_program_roster"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_program_roster"(text) TO "service_role";

REVOKE ALL ON FUNCTION "public"."dr_public_programs"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_public_programs"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_public_programs"(text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_query_schema_listed"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_query_schema_listed"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_query_schema_listed"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_query_schema_listed"(text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_retire"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_retire"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_retire"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_retire"(text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_retire_archive_plan"(text, bigint, integer) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_retire_archive_plan"(text, bigint, integer) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_retire_archive_plan"(text, bigint, integer) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_retire_archive_plan"(text, bigint, integer) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_retired_product_types"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_retired_product_types"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_retired_product_types"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_retired_product_types"() TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_schema_neighbors"(text, text, jsonb, text, text, text, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_schema_neighbors"(text, text, jsonb, text, text, text, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_schema_neighbors"(text, text, jsonb, text, text, text, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_schema_neighbors"(text, text, jsonb, text, text, text, text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_schema_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_schema_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_schema_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_schema_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_schema_sort_sql"(text, text, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_schema_sort_sql"(text, text, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_schema_sort_sql"(text, text, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_schema_sort_sql"(text, text, text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_set_authors"(text, jsonb) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_set_authors"(text, jsonb) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_set_authors"(text, jsonb) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_set_authors"(text, jsonb) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_set_changes"(text, jsonb) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_set_changes"(text, jsonb) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_set_changes"(text, jsonb) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_set_changes"(text, jsonb) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_build"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_build"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_build"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_build"(text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_describe"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_describe"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_describe"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_describe"(text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_dump_page"(text, text, bigint, integer) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_dump_page"(text, text, bigint, integer) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_dump_page"(text, text, bigint, integer) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_dump_page"(text, text, bigint, integer) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_dump_set"(text, jsonb) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_dump_set"(text, jsonb) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_dump_set"(text, jsonb) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_dump_set"(text, jsonb) TO "service_role";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_prepare"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_prepare"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_prepare"(text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_restore_begin"(text, jsonb, jsonb) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_restore_begin"(text, jsonb, jsonb) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_restore_begin"(text, jsonb, jsonb) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_restore_begin"(text, jsonb, jsonb) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_restore_seal"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_restore_seal"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_restore_seal"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_restore_seal"(text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_schema"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_schema"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_schema"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_schema"(text) TO "service_role";

REVOKE ALL ON FUNCTION "public"."dr_snapshot_seal_internal"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_seal_internal"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."dr_snapshot_seal_internal"(text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."get_admin_deployments"(text, text, text, text, integer, integer) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."get_admin_deployments"(text, text, text, text, integer, integer) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_admin_deployments"(text, text, text, text, integer, integer) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."get_admin_deployments"(text, text, text, text, integer, integer) TO "service_role";

REVOKE ALL ON FUNCTION "public"."release_neighbors"(text, text, jsonb, text, text, text, text) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION "public"."release_neighbors"(text, text, jsonb, text, text, text, text) TO "anon", "authenticated";

REVOKE ALL ON FUNCTION "public"."release_neighbors"(text, text, jsonb, text, text, text, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."release_neighbors"(text, text, jsonb, text, text, text, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."release_neighbors"(text, text, jsonb, text, text, text, text) TO "service_role";

REVOKE ALL ON FUNCTION "public"."release_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION "public"."release_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) TO "anon", "authenticated";

REVOKE ALL ON FUNCTION "public"."release_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."release_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."release_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."release_query_correlations"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."release_query_correlations"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."release_query_correlations"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."release_query_correlations"(text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."release_query_whitelist"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."release_query_whitelist"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."release_query_whitelist"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."release_query_whitelist"(text) TO "service_role";

REVOKE ALL ON FUNCTION "public"."release_summary"(text) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION "public"."release_summary"(text) TO "anon", "authenticated";

REVOKE ALL ON FUNCTION "public"."release_summary"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."release_summary"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."release_summary"(text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."snapshot_neighbors"(text, text, jsonb, text, text, text, text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."snapshot_neighbors"(text, text, jsonb, text, text, text, text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."snapshot_neighbors"(text, text, jsonb, text, text, text, text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."snapshot_neighbors"(text, text, jsonb, text, text, text, text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."snapshot_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."snapshot_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."snapshot_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."snapshot_query"(text, text, jsonb, text, text, integer, jsonb, boolean, integer) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."snapshot_summary"(text) TO "authenticated";

REVOKE ALL ON FUNCTION "public"."snapshot_summary"(text) FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."snapshot_summary"(text) TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."snapshot_summary"(text) TO "service_role";

GRANT EXECUTE ON FUNCTION "public"."stamp_inspector"() TO "authenticated";

REVOKE ALL ON FUNCTION "public"."stamp_inspector"() FROM "postgres";

GRANT EXECUTE ON FUNCTION "public"."stamp_inspector"() TO "postgres";

GRANT EXECUTE ON FUNCTION "public"."stamp_inspector"() TO "service_role";

REVOKE ALL ON TABLE "public"."dr_docs" FROM "anon";

GRANT SELECT ON TABLE "public"."dr_docs" TO "anon";

REVOKE ALL ON TABLE "public"."dr_docs" FROM "authenticated";

GRANT SELECT ON TABLE "public"."dr_docs" TO "authenticated";

GRANT SELECT ON TABLE "public"."dr_docs" TO "campfire_reader";

REVOKE ALL ON TABLE "public"."dr_docs" FROM "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."dr_docs" TO "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."dr_docs" TO "service_role";

REVOKE ALL ON TABLE "public"."dr_fields" FROM "anon";

GRANT SELECT ON TABLE "public"."dr_fields" TO "anon";

REVOKE ALL ON TABLE "public"."dr_index_schemas" FROM "authenticated";

GRANT SELECT ON TABLE "public"."dr_index_schemas" TO "authenticated";

REVOKE ALL ON TABLE "public"."dr_index_schemas" FROM "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."dr_index_schemas" TO "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."dr_index_schemas" TO "service_role";

REVOKE ALL ON TABLE "public"."dr_manifest" FROM "anon";

GRANT SELECT ON TABLE "public"."dr_manifest" TO "anon";

REVOKE ALL ON TABLE "public"."dr_mosaics" FROM "anon";

GRANT SELECT ON TABLE "public"."dr_mosaics" TO "anon";

REVOKE ALL ON TABLE "public"."dr_releases" FROM "anon";

GRANT SELECT ON TABLE "public"."dr_releases" TO "anon";

REVOKE ALL ("last_inspected_by") ON TABLE "public"."objects" FROM "campfire_reader";

GRANT SELECT ("last_inspected_by") ON TABLE "public"."objects" TO "campfire_reader";

REVOKE ALL ON TABLE "public"."releases" FROM "anon";

GRANT SELECT ON TABLE "public"."releases" TO "anon";

REVOKE ALL ON TABLE "public"."releases" FROM "authenticated";

GRANT SELECT ON TABLE "public"."releases" TO "authenticated";

GRANT SELECT ON TABLE "public"."releases" TO "campfire_reader";

REVOKE ALL ON TABLE "public"."releases" FROM "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."releases" TO "postgres";

GRANT DELETE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."releases" TO "service_role";

GRANT SELECT ON TABLE "reader"."objects" TO "campfire_reader";

-- Rows that predate the one-scope rule (dr_releases holds a handful of rows):
-- derive the scope from the components. A release that mixed scopes keeps
-- scope 'nirspec'; an imaging one gets its field when its components name a
-- single field (one or more <instrument>/<field>), and stays NULL otherwise.
UPDATE public.dr_releases
   SET scope = 'nirspec'
 WHERE scope IS NULL AND components ? 'nirspec';

UPDATE public.dr_releases r
   SET scope = 'imaging', field = f.field
  FROM (SELECT x.tag, min(substr(c, position('/' IN c) + 1)) AS field
          FROM public.dr_releases x, jsonb_array_elements_text(x.components) c
         WHERE x.scope IS NULL
         GROUP BY x.tag
        HAVING bool_and(split_part(c, '/', 1) IN ('nircam', 'miri', 'acswfc', 'wfc3ir') AND position('/' IN c) > 0)
           AND count(DISTINCT substr(c, position('/' IN c) + 1)) = 1) f
 WHERE r.tag = f.tag AND r.scope IS NULL;

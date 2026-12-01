SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- dr_bundle_set also records the release's tables as standalone ECSV files
-- (`tables`: {<table>: {storage_key, sha256, size_bytes, rows}}), stored
-- beside the bundle: what the release page's Download buttons hand out.

SET local check_function_bodies = off;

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

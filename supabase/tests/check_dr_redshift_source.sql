-- =============================================================================
-- What a release publishes for an object, and where its redshift comes from
-- (dr_object_redshift_source, dr_export_rows).
-- =============================================================================
-- A release is public. It publishes the collaboration's redshift and grade as
-- they stood at the freeze, whichever spectra they rest on, and says in
-- redshift_source whether the release holds the evidence:
--   <a spectrum's name>  that release spectrum's automatic redshift
--   'manual'             set by an inspector
--   'external'           not traceable to a spectrum in the release
-- Program lists, totals and the sign-off set cover the release's spectra only.
-- Every line fit of a public program is published.
--
-- The fixtures are built on the frozen rows of the seed's DR-seed inside this
-- transaction: proprietary spectra are attached to public objects (public
-- spectra say z = 2.0, the proprietary one z = 5.0), and each object is given
-- one inspection state.
--   A  typed 3.0, sign-off set all public                        -> manual
--   B  typed 2.005, proprietary in view, a public spectrum agrees -> manual
--   E  typed 5.0, proprietary in view, none agrees               -> external
--   F  Impossible                                                -> no source
--   G  not inspected, automatic 5.0 (the proprietary spectrum's) -> external
--   H  typed 5.0, a sign-off set that does not resolve           -> external
--   J  accepted the automatic 2.0 at sign-off                    -> a spectrum
--   K  accepted the automatic 5.0 at sign-off                    -> external
--   I  public spectra only, sign-off set names a departed spectrum,
--      typed 2.0 (agrees) then 5.0                               -> manual, external
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_dr_redshift_source.sql
-- =============================================================================
BEGIN;

CREATE TEMP TABLE zzz_fx (label text PRIMARY KEY, obj int, pub_ids int[], priv_id int) ON COMMIT DROP;

DO $$
DECLARE
  pub text[]; priv text; n int; bad int;
  c record; r jsonb; src text;
  labels text[] := ARRAY['A', 'B', 'E', 'F', 'G', 'H', 'J', 'K', 'I'];
  objs int[]; tgts text[]; i int;
BEGIN
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  pub := dr_public_programs('DR-seed');
  SELECT string_agg(DISTINCT s.program_slug, ', ') INTO priv FROM dr_spectra s
   WHERE s.tag = 'DR-seed' AND NOT (s.program_slug = ANY (pub));
  IF priv IS NULL THEN RAISE EXCEPTION 'seed: DR-seed has no proprietary program'; END IF;

  SELECT array_agg(x.object_id ORDER BY x.object_id) INTO objs FROM (
    SELECT o.object_id FROM dr_objects o WHERE o.tag = 'DR-seed' AND o.evidence_programs <@ pub ORDER BY 1 LIMIT 9) x;
  SELECT array_agg(x.target_name ORDER BY x.target_name) INTO tgts FROM (
    SELECT t.target_name FROM dr_targets t
    WHERE t.tag = 'DR-seed' AND NOT (t.program_slug = ANY (pub))
      AND EXISTS (SELECT 1 FROM dr_spectra s WHERE s.tag = t.tag AND s.target_name = t.target_name)
    ORDER BY 1 LIMIT 8) x;
  IF COALESCE(cardinality(objs), 0) < 9 OR COALESCE(cardinality(tgts), 0) < 8 THEN
    RAISE EXCEPTION 'seed: need 9 public objects and 8 proprietary targets (%), have % and %', priv, cardinality(objs), cardinality(tgts);
  END IF;

  FOR i IN 1..9 LOOP
    -- attach one proprietary target (and its spectra) to the public object;
    -- the ninth object (I) keeps public spectra only
    IF i <= 8 THEN
      UPDATE dr_targets SET object_id = objs[i] WHERE tag = 'DR-seed' AND target_name = tgts[i];
      UPDATE dr_objects SET evidence_programs = evidence_programs
          || (SELECT t.program_slug FROM dr_targets t WHERE t.tag = 'DR-seed' AND t.target_name = tgts[i])
        WHERE tag = 'DR-seed' AND object_id = objs[i];
    END IF;
    UPDATE dr_spectra s SET redshift_auto = CASE WHEN s.program_slug = ANY (pub) THEN 2.0 ELSE 5.0 END
      FROM dr_targets t WHERE s.tag = 'DR-seed' AND t.tag = s.tag AND t.target_name = s.target_name AND t.object_id = objs[i];
    INSERT INTO zzz_fx
    SELECT labels[i], objs[i],
           array_agg(s.spectrum_id ORDER BY s.spectrum_id) FILTER (WHERE s.program_slug = ANY (pub)),
           min(s.spectrum_id) FILTER (WHERE NOT (s.program_slug = ANY (pub)))
    FROM dr_spectra s JOIN dr_targets t ON t.tag = s.tag AND t.target_name = s.target_name
    WHERE s.tag = 'DR-seed' AND t.object_id = objs[i];
  END LOOP;
  IF EXISTS (SELECT 1 FROM zzz_fx WHERE pub_ids IS NULL OR (priv_id IS NULL) <> (label = 'I')) THEN
    RAISE EXCEPTION 'a fixture object lacks a public or a proprietary spectrum';
  END IF;

  -- the inspection state of each case (redshift is a plain column on the frozen table)
  UPDATE dr_objects o SET
      redshift_quality = v.q, redshift_inspected = v.zi, redshift = v.z, redshift_auto = v.za,
      inspected_used_auto = v.used, last_inspected_at = now(),
      redshift_auto_spectrum_id = CASE WHEN v.za = 5.0 THEN fx.priv_id ELSE fx.pub_ids[1] END,
      reviewed_spectrum_ids = CASE v.label
        WHEN 'A' THEN fx.pub_ids
        WHEN 'B' THEN fx.pub_ids || fx.priv_id
        WHEN 'E' THEN fx.pub_ids || fx.priv_id
        WHEN 'H' THEN ARRAY[2000000000]
        WHEN 'I' THEN fx.pub_ids || 2000000000
        WHEN 'J' THEN fx.pub_ids || fx.priv_id
        WHEN 'K' THEN fx.pub_ids || fx.priv_id
        ELSE NULL END
  FROM zzz_fx fx
  JOIN (VALUES ('A', 4, 3.0, 3.0, 2.0, false), ('B', 4, 2.005, 2.005, 2.0, false), ('E', 4, 5.0, 5.0, 2.0, false),
               ('F', 1, NULL, NULL, 2.0, false), ('G', 0, NULL, 5.0, 5.0, false), ('H', 4, 5.0, 5.0, 2.0, false),
               ('J', 3, 2.0, 2.0, 2.0, true), ('K', 3, 5.0, 5.0, 5.0, true), ('I', 4, 2.0, 2.0, 2.0, false)
       ) AS v(label, q, zi, z, za, used) ON v.label = fx.label
  WHERE o.tag = 'DR-seed' AND o.object_id = fx.obj;

  CREATE TEMP TABLE zzz_rows ON COMMIT DROP AS
    SELECT fx.label, x.row_json AS r
    FROM zzz_fx fx
    JOIN dr_export_rows('DR-seed', 'objects', 'public', NULL, 10000) x ON (x.row_json->>'object_id')::int = fx.obj;
  IF (SELECT count(*) FROM zzz_rows) <> 9 THEN RAISE EXCEPTION 'a fixture object is missing from the public objects'; END IF;

  -- ------------------------------------------------------------------ 1.
  FOR c IN SELECT z.label, z.r, f.pub_ids, f.priv_id FROM zzz_rows z JOIN zzz_fx f USING (label) LOOP
    r := c.r; src := r->>'redshift_source';
    CASE c.label
      WHEN 'A', 'B' THEN IF src IS DISTINCT FROM 'manual' THEN RAISE EXCEPTION 'case %: expected manual, got %', c.label, src; END IF;
      WHEN 'E', 'G', 'H', 'K' THEN IF src IS DISTINCT FROM 'external' THEN RAISE EXCEPTION 'case %: expected external, got %', c.label, src; END IF;
      WHEN 'F' THEN IF src IS NOT NULL THEN RAISE EXCEPTION 'case F (Impossible) has no redshift and no source, got %', src; END IF;
      WHEN 'I' THEN IF src IS DISTINCT FROM 'manual' THEN RAISE EXCEPTION 'case I (departed sign-off spectrum, a release spectrum agrees): expected manual, got %', src; END IF;
      WHEN 'J' THEN
        IF NOT EXISTS (SELECT 1 FROM dr_spectra s WHERE s.tag = 'DR-seed' AND s.spectrum_id = ANY (c.pub_ids) AND s.spectrum_name = src) THEN
          RAISE EXCEPTION 'case J (accepted automatic redshift of a release spectrum): expected its name, got %', src;
        END IF;
    END CASE;
  END LOOP;
  -- a departed sign-off spectrum and no agreeing release spectrum: external
  UPDATE dr_objects o SET redshift_inspected = 5.0, redshift = 5.0 FROM zzz_fx fx WHERE o.tag = 'DR-seed' AND o.object_id = fx.obj AND fx.label = 'I';
  IF dr_object_redshift_source('DR-seed', (SELECT obj FROM zzz_fx WHERE label = 'I'), pub) IS DISTINCT FROM 'external' THEN
    RAISE EXCEPTION 'a typed redshift with a departed sign-off spectrum and no agreeing release spectrum should be external';
  END IF;
  -- an empty sign-off set on a mixed object counts as outside spectra in view
  UPDATE dr_objects o SET reviewed_spectrum_ids = '{}' FROM zzz_fx fx WHERE o.tag = 'DR-seed' AND o.object_id = fx.obj AND fx.label = 'E';
  IF dr_object_redshift_source('DR-seed', (SELECT obj FROM zzz_fx WHERE label = 'E'), pub) IS DISTINCT FROM 'external' THEN
    RAISE EXCEPTION 'an unrecorded sign-off set on a mixed object should not make a redshift manual';
  END IF;
  -- an accepted automatic value that no spectrum carries any more is an
  -- inspector's: manual when a release spectrum agrees, external otherwise
  UPDATE dr_objects o SET redshift_inspected = 2.01, redshift = 2.01 FROM zzz_fx fx WHERE o.tag = 'DR-seed' AND o.object_id = fx.obj AND fx.label = 'J';
  IF dr_object_redshift_source('DR-seed', (SELECT obj FROM zzz_fx WHERE label = 'J'), pub) IS DISTINCT FROM 'manual' THEN
    RAISE EXCEPTION 'an accepted automatic value no spectrum carries, agreeing with a release spectrum, should be manual';
  END IF;
  UPDATE dr_objects o SET redshift_inspected = 7.0, redshift = 7.0 FROM zzz_fx fx WHERE o.tag = 'DR-seed' AND o.object_id = fx.obj AND fx.label = 'J';
  IF dr_object_redshift_source('DR-seed', (SELECT obj FROM zzz_fx WHERE label = 'J'), pub) IS DISTINCT FROM 'external' THEN
    RAISE EXCEPTION 'an accepted automatic value no spectrum carries, with proprietary spectra in view and none agreeing, should be external';
  END IF;
  -- a spectrum's automatic redshift is matched at the six decimals the object keeps
  UPDATE dr_objects o SET redshift_quality = 0, redshift_inspected = NULL, redshift = 2.0, redshift_auto = 2.0000004 FROM zzz_fx fx WHERE o.tag = 'DR-seed' AND o.object_id = fx.obj AND fx.label = 'J';
  UPDATE dr_spectra s SET redshift_auto = 2.0000004 FROM zzz_fx fx WHERE s.tag = 'DR-seed' AND s.spectrum_id = fx.pub_ids[1] AND fx.label = 'J';
  IF dr_object_redshift_source('DR-seed', (SELECT obj FROM zzz_fx WHERE label = 'J'), pub)
       IS DISTINCT FROM (SELECT s.spectrum_name FROM dr_spectra s, zzz_fx fx WHERE s.tag = 'DR-seed' AND s.spectrum_id = fx.pub_ids[1] AND fx.label = 'J') THEN
    RAISE EXCEPTION 'the freeze''s own source spectrum, equal to six decimals, was not named';
  END IF;
  RAISE NOTICE 'OK 1: redshift_source, case by case (proprietary programs: %)', priv;

  -- ------------------------------------------------------------------ 2.
  -- Every object's redshift, grade and inspection are published as frozen.
  SELECT count(*) INTO bad
  FROM dr_export_rows('DR-seed', 'objects', 'public', NULL, 10000) x
  JOIN dr_objects o ON o.tag = 'DR-seed' AND o.object_id = (x.row_json->>'object_id')::int
  WHERE (x.row_json->>'redshift')::numeric IS DISTINCT FROM o.redshift::numeric
     OR (x.row_json->>'redshift_inspected')::numeric IS DISTINCT FROM o.redshift_inspected::numeric
     OR (x.row_json->>'redshift_auto')::float8 IS DISTINCT FROM o.redshift_auto
     OR (x.row_json->>'redshift_quality')::int IS DISTINCT FROM o.redshift_quality
     OR (x.row_json->>'inspected_used_auto')::boolean IS DISTINCT FROM o.inspected_used_auto
     OR (x.row_json->>'needs_review')::boolean IS DISTINCT FROM o.needs_review
     OR x.row_json ? 'redshift_evidence' OR x.row_json ? 'redshift_evidence_spectrum_id';
  IF bad <> 0 THEN RAISE EXCEPTION '% objects are not published with their frozen redshift, grade and inspection', bad; END IF;
  -- Membership is the release's: program lists, counts, the sign-off set and
  -- the automatic redshift's source spectrum name public spectra only.
  SELECT count(*) INTO bad
  FROM dr_export_rows('DR-seed', 'objects', 'public', NULL, 10000) x
  JOIN dr_objects o ON o.tag = 'DR-seed' AND o.object_id = (x.row_json->>'object_id')::int
  CROSS JOIN LATERAL (
    SELECT array_agg(s.spectrum_id) AS ids, count(*) AS n FROM dr_spectra s JOIN dr_targets t ON t.tag = s.tag AND t.target_name = s.target_name
    WHERE s.tag = 'DR-seed' AND t.object_id = o.object_id AND s.program_slug = ANY (pub)) m
  WHERE NOT (ARRAY(SELECT jsonb_array_elements_text(x.row_json->'programs')) <@ pub)
     OR NOT (ARRAY(SELECT jsonb_array_elements_text(x.row_json->'evidence_programs')) <@ pub)
     OR (x.row_json->>'n_spectra')::int <> m.n
     OR (x.row_json->>'redshift_auto_spectrum_id' IS NOT NULL AND NOT ((x.row_json->>'redshift_auto_spectrum_id')::int = ANY (m.ids)))
     OR EXISTS (SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(x.row_json->'reviewed_spectrum_ids') = 'array'
                                                         THEN x.row_json->'reviewed_spectrum_ids' ELSE '[]'::jsonb END) v
                WHERE NOT ((v #>> '{}')::int = ANY (m.ids)));
  IF bad <> 0 THEN RAISE EXCEPTION '% public objects rows name a spectrum or program outside the release', bad; END IF;
  -- redshift_source is 'manual', 'external', empty, or one of the object's
  -- release spectra whose automatic redshift is the published redshift
  SELECT count(*) INTO bad
  FROM dr_export_rows('DR-seed', 'objects', 'public', NULL, 10000) x
  WHERE x.row_json->>'redshift_source' IS NOT NULL AND x.row_json->>'redshift_source' NOT IN ('manual', 'external')
    AND NOT EXISTS (SELECT 1 FROM dr_spectra s JOIN dr_targets t ON t.tag = s.tag AND t.target_name = s.target_name
                    WHERE s.tag = 'DR-seed' AND t.object_id = (x.row_json->>'object_id')::int AND s.program_slug = ANY (pub)
                      AND s.spectrum_name = x.row_json->>'redshift_source'
                      AND round(s.redshift_auto::numeric, 6) = (x.row_json->>'redshift')::numeric);
  IF bad <> 0 THEN RAISE EXCEPTION '% redshift sources name a spectrum that is not in the release or does not carry the redshift', bad; END IF;
  SELECT count(*) INTO bad FROM dr_export_rows('DR-seed', 'objects', 'public', NULL, 10000) x
   WHERE (x.row_json->>'redshift' IS NULL) <> (x.row_json->>'redshift_source' IS NULL);
  IF bad <> 0 THEN RAISE EXCEPTION '% objects have a redshift without a source, or a source without a redshift', bad; END IF;
  RAISE NOTICE 'OK 2: values as frozen, membership public-only, every redshift has a source';

  -- ------------------------------------------------------------------ 3.
  -- Every line fit of a public program is published, with its files.
  IF (SELECT count(*) FROM dr_export_rows('DR-seed', 'line_fits', 'public', NULL, 10000))
       <> (SELECT count(*) FROM dr_line_fits f JOIN dr_spectra s ON s.tag = f.tag AND s.spectrum_id = f.spectrum_id
           WHERE f.tag = 'DR-seed' AND s.program_slug = ANY (pub)) THEN
    RAISE EXCEPTION 'a line fit of a public program is left out';
  END IF;
  IF (SELECT count(*) FROM dr_export_rows('DR-seed', 'manifest', 'public', NULL, 10000))
       <> (SELECT count(*) FROM dr_manifest m WHERE m.tag = 'DR-seed' AND m.component <> 'page' AND m.program_slug = ANY (pub)) THEN
    RAISE EXCEPTION 'a file of a public program is left out';
  END IF;
  IF (SELECT p.n_rows FROM dr_export_partitions('DR-seed') p WHERE p.stream = 'line_fits')
       <> (SELECT count(*) FROM dr_export_rows('DR-seed', 'line_fits', 'public', NULL, 10000)) THEN
    RAISE EXCEPTION 'partition row counts disagree with the exported rows';
  END IF;
  RAISE NOTICE 'OK 3: every line fit and file of a public program is published';

  -- ------------------------------------------------------------------ 4.
  IF has_function_privilege('authenticated', 'public.dr_object_redshift_source(text, integer, text[])', 'EXECUTE')
     OR has_function_privilege('anon', 'public.dr_object_redshift_source(text, integer, text[])', 'EXECUTE') THEN
    RAISE EXCEPTION 'dr_object_redshift_source must be executable by service_role only';
  END IF;
  IF to_regprocedure('public.dr_public_overrides(text)') IS NOT NULL OR to_regprocedure('public.dr_public_omitted_fits(text)') IS NOT NULL THEN
    RAISE EXCEPTION 'the withholding functions are still defined';
  END IF;
  RAISE NOTICE 'OK 4: the helper is internal';
END $$;

ROLLBACK;

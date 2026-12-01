-- =============================================================================
-- The public projection of a release (dr_public_overrides, dr_export_rows).
-- =============================================================================
-- A release is public. An object whose inspection may rest on spectra outside
-- the release is published under the evidence rule; a line fit not made at
-- the redshift the release publishes is left out with its files.
--
-- The fixtures are built on the frozen rows of the seed's DR-seed inside this
-- transaction: proprietary spectra are attached to public objects, and each
-- object is given the inspection state of one case.
--   A  every spectrum in view at sign-off public        -> kept, 'public'
--   B  Secure, a public spectrum agrees                 -> kept, 'corroborated'
--   C  Tentative, a public spectrum agrees              -> kept, 'corroborated'
--   D  Probable, a public spectrum agrees               -> kept, 'corroborated'
--   E  no public spectrum agrees                        -> withheld
--   F  Impossible                                       -> kept
--   G  not inspected                                    -> the automatic redshift
--      of its public spectra, whatever the frozen row said
--   H  a sign-off set that is empty or does not resolve -> not case A
--   I  public spectra only, but the sign-off set names a
--      spectrum that has left the object                -> judged like the rest
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_dr_public_projection.sql
-- =============================================================================
BEGIN;

CREATE TEMP TABLE zzz_fx (label text PRIMARY KEY, obj int, pub_ids int[], priv_id int) ON COMMIT DROP;

DO $$
DECLARE
  pub text[]; priv text; n int; bad int;
  c record; r jsonb; fit_e int; fit_b int;
  lf_before bigint; mf_before bigint;
  labels text[] := ARRAY['E', 'B', 'A', 'C', 'D', 'F', 'G', 'H', 'I'];
  objs int[]; tgts text[]; i int;
BEGIN
  PERFORM set_config('request.jwt.claims', '{"role":"service_role"}', true);
  pub := dr_public_programs('DR-seed');
  SELECT string_agg(DISTINCT s.program_slug, ', ') INTO priv FROM dr_spectra s
   WHERE s.tag = 'DR-seed' AND NOT (s.program_slug = ANY (pub));
  IF priv IS NULL THEN RAISE EXCEPTION 'seed: DR-seed has no proprietary program'; END IF;

  SELECT p.n_rows INTO lf_before FROM dr_export_partitions('DR-seed') p WHERE p.stream = 'line_fits';
  SELECT p.n_rows INTO mf_before FROM dr_export_partitions('DR-seed') p WHERE p.stream = 'manifest';

  -- Public objects to make mixed: the first two own a frozen line fit on a
  -- public spectrum (E and B need one), the rest do not matter.
  SELECT array_agg(x.id ORDER BY x.has_fit DESC, x.id) INTO objs FROM (
    SELECT o.id, EXISTS (SELECT 1 FROM dr_line_fits f
                         JOIN dr_spectra s ON s.tag = f.tag AND s.id = f.spectrum_id
                         JOIN dr_targets t ON t.tag = s.tag AND t.target_id = s.target_id
                         WHERE f.tag = 'DR-seed' AND t.object_id = o.id) AS has_fit
    FROM dr_objects o
    WHERE o.tag = 'DR-seed' AND o.evidence_programs <@ pub
    ORDER BY 2 DESC, 1 LIMIT 9) x;
  SELECT array_agg(x.target_id ORDER BY x.target_id) INTO tgts FROM (
    SELECT t.target_id FROM dr_targets t
    WHERE t.tag = 'DR-seed' AND NOT (t.program_slug = ANY (pub))
      AND EXISTS (SELECT 1 FROM dr_spectra s WHERE s.tag = t.tag AND s.target_id = t.target_id)
    ORDER BY 1 LIMIT 8) x;
  IF COALESCE(cardinality(objs), 0) < 9 OR COALESCE(cardinality(tgts), 0) < 8 THEN
    RAISE EXCEPTION 'seed: need 9 public objects and 8 proprietary targets (%), have % and %', priv, cardinality(objs), cardinality(tgts);
  END IF;

  FOR i IN 1..9 LOOP
    -- attach one proprietary target (and its spectra) to the public object;
    -- the ninth object (I) keeps public spectra only
    IF i <= 8 THEN
      UPDATE dr_targets SET object_id = objs[i] WHERE tag = 'DR-seed' AND target_id = tgts[i];
      UPDATE dr_objects SET evidence_programs = evidence_programs
          || (SELECT t.program_slug FROM dr_targets t WHERE t.tag = 'DR-seed' AND t.target_id = tgts[i])
        WHERE tag = 'DR-seed' AND id = objs[i];
    END IF;
    -- the public spectra say z = 2.0, the proprietary one z = 5.0
    UPDATE dr_spectra s SET redshift_auto = CASE WHEN s.program_slug = ANY (pub) THEN 2.0 ELSE 5.0 END
      FROM dr_targets t WHERE s.tag = 'DR-seed' AND t.tag = s.tag AND t.target_id = s.target_id AND t.object_id = objs[i];
    INSERT INTO zzz_fx
    SELECT labels[i], objs[i],
           array_agg(s.id ORDER BY s.id) FILTER (WHERE s.program_slug = ANY (pub)),
           min(s.id) FILTER (WHERE NOT (s.program_slug = ANY (pub)))
    FROM dr_spectra s JOIN dr_targets t ON t.tag = s.tag AND t.target_id = s.target_id
    WHERE s.tag = 'DR-seed' AND t.object_id = objs[i];
  END LOOP;
  IF EXISTS (SELECT 1 FROM zzz_fx WHERE pub_ids IS NULL OR (priv_id IS NULL) <> (label = 'I')) THEN
    RAISE EXCEPTION 'a fixture object lacks a public or a proprietary spectrum';
  END IF;

  -- the inspection state of each case (redshift is a plain column on the frozen table)
  UPDATE dr_objects o SET
      redshift_quality = v.q, redshift_inspected = v.zi, redshift = v.z, redshift_auto = 5.0,
      inspected_used_auto = false, last_inspected_at = now(), needs_review = true,
      reviewed_spectrum_ids = CASE v.label
        WHEN 'A' THEN fx.pub_ids
        WHEN 'B' THEN fx.pub_ids || fx.priv_id
        WHEN 'E' THEN fx.pub_ids || fx.priv_id
        WHEN 'H' THEN ARRAY[2000000000]
        WHEN 'I' THEN fx.pub_ids || 2000000000
        ELSE NULL END
  FROM zzz_fx fx
  JOIN (VALUES ('A', 4, 3.0, 3.0), ('B', 4, 2.005, 2.005), ('C', 2, 2.0, 2.0), ('D', 3, 2.0, 2.0),
               ('E', 4, 5.0, 5.0), ('F', 1, NULL, NULL), ('G', 0, NULL, 5.0), ('H', 4, 5.0, 5.0),
               ('I', 4, 2.0, 2.0)
       ) AS v(label, q, zi, z) ON v.label = fx.label
  WHERE o.tag = 'DR-seed' AND o.id = fx.obj;

  SELECT f.spectrum_id INTO fit_e FROM dr_line_fits f, zzz_fx fx
   WHERE f.tag = 'DR-seed' AND fx.label = 'E' AND f.spectrum_id = ANY (fx.pub_ids) ORDER BY 1 LIMIT 1;
  SELECT f.spectrum_id INTO fit_b FROM dr_line_fits f, zzz_fx fx
   WHERE f.tag = 'DR-seed' AND fx.label = 'B' AND f.spectrum_id = ANY (fx.pub_ids) ORDER BY 1 LIMIT 1;
  IF fit_e IS NULL OR fit_b IS NULL THEN RAISE EXCEPTION 'seed: DR-seed needs line fits on two public objects'; END IF;
  -- E's fit was made at the withheld redshift, B's at the redshift it keeps
  UPDATE dr_line_fits SET z_quality = 4, z_used = 5.0 WHERE tag = 'DR-seed' AND spectrum_id = fit_e;
  UPDATE dr_line_fits SET z_quality = 4, z_used = 2.005 WHERE tag = 'DR-seed' AND spectrum_id = fit_b;

  CREATE TEMP TABLE zzz_rows ON COMMIT DROP AS
    SELECT fx.label, x.row_json AS r
    FROM zzz_fx fx
    JOIN dr_export_rows('DR-seed', 'objects', 'public', NULL, 10000) x ON (x.row_json->>'id')::int = fx.obj;
  IF (SELECT count(*) FROM zzz_rows) <> 9 THEN RAISE EXCEPTION 'a fixture object is missing from the public objects'; END IF;

  -- ------------------------------------------------------------------ 1.
  FOR c IN SELECT z.label, z.r, f.pub_ids, f.priv_id FROM zzz_rows z JOIN zzz_fx f USING (label) LOOP
    r := c.r;
    -- nothing names the proprietary program or its spectrum, and the
    -- automatic redshift and its anchor are public
    IF NOT (ARRAY(SELECT jsonb_array_elements_text(r->'programs')) <@ pub)
       OR NOT (ARRAY(SELECT jsonb_array_elements_text(r->'evidence_programs')) <@ pub)
       OR (r->>'n_spectra')::int <> cardinality(c.pub_ids)
       OR (r->>'redshift_auto')::float8 <> 2.0
       OR NOT ((r->>'z_source_spectrum_id')::int = ANY (c.pub_ids))
       OR r->'reviewed_spectrum_ids' @> to_jsonb(c.priv_id)
       OR r->>'redshift_evidence_spectrum_id' = c.priv_id::text THEN
      RAISE EXCEPTION 'case %: the public row carries proprietary evidence: %', c.label, r;
    END IF;
    CASE c.label
      WHEN 'A' THEN
        IF (r->>'redshift_inspected')::float8 <> 3.0 OR (r->>'redshift')::float8 <> 3.0 OR (r->>'redshift_quality')::int <> 4
           OR r->>'redshift_evidence' <> 'public' OR r->>'redshift_evidence_spectrum_id' IS NOT NULL THEN
          RAISE EXCEPTION 'case A (sign-off set all public) should be kept as is: %', r;
        END IF;
      WHEN 'B' THEN
        IF (r->>'redshift_inspected')::float8 <> 2.005 OR (r->>'redshift')::float8 <> 2.005 OR (r->>'redshift_quality')::int <> 4
           OR r->>'redshift_evidence' <> 'corroborated'
           OR NOT ((r->>'redshift_evidence_spectrum_id')::int = ANY (c.pub_ids)) THEN
          RAISE EXCEPTION 'case B (Secure, corroborated) should be kept with its grade: %', r;
        END IF;
      WHEN 'C' THEN
        IF (r->>'redshift')::float8 <> 2.0 OR (r->>'redshift_quality')::int <> 2 OR r->>'redshift_evidence' <> 'corroborated' THEN
          RAISE EXCEPTION 'case C (Tentative, corroborated) should be kept with its grade: %', r;
        END IF;
      WHEN 'D' THEN
        IF (r->>'redshift')::float8 <> 2.0 OR (r->>'redshift_quality')::int <> 3 OR r->>'redshift_evidence' <> 'corroborated' THEN
          RAISE EXCEPTION 'case D (Probable, corroborated) should be kept with its grade: %', r;
        END IF;
      WHEN 'E', 'H' THEN
        IF r->>'redshift_inspected' IS NOT NULL OR (r->>'redshift')::float8 <> 2.0 OR (r->>'redshift_quality')::int <> 0
           OR r->>'redshift_evidence' <> 'withheld' OR r->>'redshift_evidence_spectrum_id' IS NOT NULL
           OR r->>'last_inspected_at' IS NOT NULL OR (r->>'needs_review')::boolean THEN
          RAISE EXCEPTION 'case % should be withheld (public automatic redshift, ungraded): %', c.label, r;
        END IF;
      WHEN 'F' THEN
        IF (r->>'redshift_quality')::int <> 1 OR r->>'redshift' IS NOT NULL OR r->>'redshift_inspected' IS NOT NULL
           OR r->>'redshift_evidence' <> 'public' THEN
          RAISE EXCEPTION 'case F (Impossible) should be kept: %', r;
        END IF;
      WHEN 'G' THEN
        IF (r->>'redshift_quality')::int <> 0 OR (r->>'redshift')::float8 <> 2.0 OR r->>'redshift_evidence' IS NOT NULL THEN
          RAISE EXCEPTION 'case G (not inspected) should carry the public automatic redshift: %', r;
        END IF;
      WHEN 'I' THEN
        IF (r->>'redshift')::float8 <> 2.0 OR (r->>'redshift_quality')::int <> 4 OR r->>'redshift_evidence' <> 'corroborated'
           OR r->'reviewed_spectrum_ids' @> '2000000000'::jsonb THEN
          RAISE EXCEPTION 'case I (sign-off set names a departed spectrum) should be corroborated, not public: %', r;
        END IF;
    END CASE;
  END LOOP;
  -- an empty sign-off set is not "all public" either
  UPDATE dr_objects o SET reviewed_spectrum_ids = '{}' FROM zzz_fx fx WHERE o.tag = 'DR-seed' AND o.id = fx.obj AND fx.label = 'H';
  IF (SELECT ov.redshift_evidence FROM dr_public_overrides('DR-seed') ov JOIN zzz_fx fx ON fx.obj = ov.object_id AND fx.label = 'H') <> 'withheld' THEN
    RAISE EXCEPTION 'an empty sign-off set was taken as all public';
  END IF;
  -- ...and when no public spectrum agrees, an object with a departed sign-off
  -- spectrum is withheld like a mixed one
  UPDATE dr_objects o SET redshift_inspected = 5.0, redshift = 5.0 FROM zzz_fx fx WHERE o.tag = 'DR-seed' AND o.id = fx.obj AND fx.label = 'I';
  IF (SELECT ov.redshift_evidence FROM dr_public_overrides('DR-seed') ov JOIN zzz_fx fx ON fx.obj = ov.object_id AND fx.label = 'I') <> 'withheld' THEN
    RAISE EXCEPTION 'a departed sign-off spectrum with no agreeing public spectrum was not withheld';
  END IF;
  -- the automatic redshift is always the value of the public spectrum named as its anchor
  SELECT count(*) INTO bad FROM dr_public_overrides('DR-seed') ov
   WHERE ov.z_source_spectrum_id IS NOT NULL
     AND ov.redshift_auto IS DISTINCT FROM (SELECT s.redshift_auto FROM dr_spectra s WHERE s.tag = 'DR-seed' AND s.id = ov.z_source_spectrum_id);
  IF bad <> 0 THEN RAISE EXCEPTION '% automatic redshifts are not the value of their named anchor', bad; END IF;
  RAISE NOTICE 'OK 1: the evidence rule, case by case (proprietary programs: %)', priv;

  -- ------------------------------------------------------------------ 2.
  -- every object that is not mixed is published as frozen
  SELECT count(*) INTO bad
  FROM dr_export_rows('DR-seed', 'objects', 'public', NULL, 10000) x
  JOIN dr_objects o ON o.tag = 'DR-seed' AND o.id = (x.row_json->>'id')::int
  WHERE o.evidence_programs <@ pub
    AND o.id NOT IN (SELECT ov.object_id FROM dr_public_overrides('DR-seed') ov)
    AND ((x.row_json->>'redshift')::float8 IS DISTINCT FROM o.redshift
      OR (x.row_json->>'redshift_inspected')::float8 IS DISTINCT FROM o.redshift_inspected
      OR (x.row_json->>'redshift_auto')::float8 IS DISTINCT FROM o.redshift_auto
      OR (x.row_json->>'redshift_quality')::int IS DISTINCT FROM o.redshift_quality
      OR (x.row_json->>'z_source_spectrum_id')::int IS DISTINCT FROM o.z_source_spectrum_id
      OR x.row_json->>'redshift_evidence' IS DISTINCT FROM CASE WHEN o.redshift_quality >= 1 THEN 'public' END
      OR x.row_json->>'redshift_evidence_spectrum_id' IS NOT NULL);
  IF bad <> 0 THEN RAISE EXCEPTION '% objects with public spectra only are not published as frozen', bad; END IF;
  -- every mixed object with a public spectrum is judged
  SELECT count(*) INTO n FROM dr_objects o
   WHERE o.tag = 'DR-seed' AND o.evidence_programs && pub AND NOT (o.evidence_programs <@ pub)
     AND o.id NOT IN (SELECT ov.object_id FROM dr_public_overrides('DR-seed') ov);
  IF n <> 0 THEN RAISE EXCEPTION '% mixed objects are published without the evidence rule', n; END IF;
  RAISE NOTICE 'OK 2: objects the rule does not judge are published as frozen';

  -- ------------------------------------------------------------------ 3.
  -- A fit is published only when it was made at the redshift the release
  -- publishes for its object. E's was made at the withheld redshift: out.
  SELECT count(*) INTO n FROM dr_export_rows('DR-seed', 'line_fits', 'public', NULL, 10000) x
   WHERE (x.row_json->>'spectrum_id')::int = fit_e;
  IF n <> 0 THEN RAISE EXCEPTION 'the line fit of a withheld redshift is published'; END IF;
  -- B's was made at the redshift B keeps: in, as it is
  SELECT x.row_json INTO r FROM dr_export_rows('DR-seed', 'line_fits', 'public', NULL, 10000) x
   WHERE (x.row_json->>'spectrum_id')::int = fit_b;
  IF r IS NULL OR (r->>'z_quality')::int <> 4 OR (r->>'z_used')::float8 <> 2.005 THEN
    RAISE EXCEPTION 'the corroborated object''s line fit should stay as it is: %', r;
  END IF;
  -- the file's ZUSED keeps six decimals: a difference below that is the same redshift
  UPDATE dr_line_fits SET z_used = 2.0050004 WHERE tag = 'DR-seed' AND spectrum_id = fit_b;
  IF fit_b IN (SELECT s.spectrum_id FROM dr_public_omitted_fits('DR-seed') s) THEN RAISE EXCEPTION 'a fit at the published redshift to six decimals was left out'; END IF;
  -- a stale fit of a corroborated object, made at an earlier redshift: out
  UPDATE dr_line_fits SET z_used = 5.0 WHERE tag = 'DR-seed' AND spectrum_id = fit_b;
  IF fit_b NOT IN (SELECT s.spectrum_id FROM dr_public_omitted_fits('DR-seed') s) THEN RAISE EXCEPTION 'a stale fit of a judged object, made at another redshift, is published'; END IF;
  UPDATE dr_line_fits SET z_used = 2.005 WHERE tag = 'DR-seed' AND spectrum_id = fit_b;
  -- a fit already made at the public fallback of a withheld object: in
  UPDATE dr_line_fits SET z_used = 2.0 WHERE tag = 'DR-seed' AND spectrum_id = fit_e;
  IF fit_e IN (SELECT s.spectrum_id FROM dr_public_omitted_fits('DR-seed') s) THEN RAISE EXCEPTION 'a fit made at the published fallback redshift was left out'; END IF;
  UPDATE dr_line_fits SET z_used = 5.0 WHERE tag = 'DR-seed' AND spectrum_id = fit_e;
  SELECT count(*) INTO bad FROM dr_export_rows('DR-seed', 'line_fits', 'public', NULL, 10000) x
   WHERE (x.row_json->>'spectrum_id')::int IN (SELECT s.spectrum_id FROM dr_public_omitted_fits('DR-seed') s);
  IF bad <> 0 THEN RAISE EXCEPTION '% omitted line fits are in the public file', bad; END IF;
  SELECT count(*) INTO bad FROM dr_export_rows('DR-seed', 'manifest', 'public', NULL, 10000) x
   WHERE x.row_json->>'product_type' LIKE 'nirspec\_lines%'
     AND x.row_json->>'spectrum_id' IN (SELECT s.spectrum_name FROM dr_public_omitted_fits('DR-seed') s);
  IF bad <> 0 THEN RAISE EXCEPTION '% files of omitted line fits are in the public file list', bad; END IF;
  -- the spectrum itself and its other files stay
  IF NOT EXISTS (SELECT 1 FROM dr_export_rows('DR-seed', 'spectra', 'public', NULL, 10000) x WHERE (x.row_json->>'id')::int = fit_e) THEN
    RAISE EXCEPTION 'the spectrum of an omitted line fit left the release';
  END IF;
  -- the listed row counts are the rows the files hold
  IF (SELECT p.n_rows FROM dr_export_partitions('DR-seed') p WHERE p.stream = 'line_fits')
       <> (SELECT count(*) FROM dr_export_rows('DR-seed', 'line_fits', 'public', NULL, 10000))
     OR (SELECT p.n_rows FROM dr_export_partitions('DR-seed') p WHERE p.stream = 'manifest')
       <> (SELECT count(*) FROM dr_export_rows('DR-seed', 'manifest', 'public', NULL, 10000)) THEN
    RAISE EXCEPTION 'partition row counts disagree with the exported rows';
  END IF;
  IF (SELECT p.n_rows FROM dr_export_partitions('DR-seed') p WHERE p.stream = 'line_fits') >= lf_before
     OR (SELECT p.n_rows FROM dr_export_partitions('DR-seed') p WHERE p.stream = 'manifest') >= mf_before THEN
    RAISE EXCEPTION 'omitting a line fit did not shrink the line-fit table and the file list';
  END IF;
  RAISE NOTICE 'OK 3: line fits follow the published redshift';

  -- ------------------------------------------------------------------ 4.
  IF has_function_privilege('authenticated', 'public.dr_public_overrides(text)', 'EXECUTE')
     OR has_function_privilege('anon', 'public.dr_public_overrides(text)', 'EXECUTE')
     OR has_function_privilege('authenticated', 'public.dr_public_omitted_fits(text)', 'EXECUTE')
     OR has_function_privilege('anon', 'public.dr_public_omitted_fits(text)', 'EXECUTE') THEN
    RAISE EXCEPTION 'the projection helpers must be executable by service_role only';
  END IF;
  RAISE NOTICE 'OK 4: helpers are internal';
END $$;

ROLLBACK;

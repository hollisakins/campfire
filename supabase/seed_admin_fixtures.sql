-- Admin-plane fixtures for local resets.
--
-- seed.sql is regenerated from a production sample (scripts/generate_seed.py)
-- and carries the catalog: programs, observations, fields, objects, spectra,
-- deployments in every lifecycle state, storage rows, a data release. The
-- operator tables the sampler cannot cover are filled here so /admin renders
-- populated locally: the NIRCam exposure-review queue, deploy events, deploy
-- leases, an inspection access request, a sync snapshot and a fresh burst of
-- inspection activity for the 7-day counters. Further down, states the
-- portal shows that the sample lacks: an object that needs review, a map
-- layer, a pending invite and the snapshot of the NIRSpec release.
--
-- Everything derives from the rows seed.sql inserted (listed in
-- supabase/config.toml [db.seed] sql_paths after it), so a seed regeneration
-- never needs to touch this file. Timestamps are now()-relative; identities
-- are the synthetic seed accounts only.

-- --- NIRCam exposure review queue (2 fields x 2 filters x 4 detectors x 8) ---
INSERT INTO public.exposures (field, filter, detector, filename, visit, stage,
                                     review_status, correction, mask_regions, notes,
                                     review_decided_at, date_obs)
SELECT f.field, flt.f, det.d,
       format('jw%s001001_02101_%s_%s_%s_cal.fits',
              lpad((100 + f.rn)::text, 5, '0'), lpad((10000 + n.i)::text, 5, '0'), det.d, flt.f),
       format('visit_%s', 1 + n.i % 4),
       'cal',
       CASE WHEN n.i % 8 IN (0, 1, 2, 3) THEN 'approved'
            WHEN n.i % 8 = 4 THEN 'excluded'
            ELSE 'pending' END,
       CASE WHEN n.i % 8 = 5 THEN 'needed'
            WHEN n.i % 8 = 4 THEN 'done'
            ELSE 'none' END,
       CASE WHEN n.i % 8 = 3
            -- the shape the portal's mask editor writes (MaskRegionsPayload, web/lib/types.ts)
            THEN jsonb_build_object('version', 1, 'polygons', jsonb_build_array(jsonb_build_object(
                   'id', format('seed-%s-%s-%s-%s', f.rn, flt.f, det.d, n.i),
                   'vertices', '[[64, 64], [192, 64], [192, 192]]'::jsonb,
                   'source', 'web', 'label', 'seed fixture'))) END,
       CASE WHEN n.i % 8 = 5 THEN 'seed fixture: cosmic-ray cluster near detector edge' END,
       CASE WHEN n.i % 8 < 5 THEN now() - (n.i % 21) * interval '1 day' - interval '3 hours' END,
       (now() AT TIME ZONE 'utc') - interval '200 days' + (n.i * interval '1 hour')
FROM (SELECT field, row_number() OVER (ORDER BY field) AS rn
      FROM public.fields ORDER BY field LIMIT 2) f
CROSS JOIN (VALUES ('f277w'), ('f444w')) AS flt(f)
CROSS JOIN (VALUES ('nrca1'), ('nrca2'), ('nrcb1'), ('nrcb2')) AS det(d)
CROSS JOIN generate_series(0, 7) AS n(i);

-- --- HST exposure review queue (the first field: ACS/WFC and WFC3/IR) ---
-- The same table, told apart by `instrument`. File names are HST's
-- (<rootname>_flc / _flt, the rootname being ipppssoot), the detector column
-- holds the instrument token, and one exposure in four carries what a deploy
-- seeds from the pipeline's trail finder: a preliminary mask, one polygon
-- labeled "satellite trail", for a reviewer to keep, reshape or delete.
INSERT INTO public.exposures (instrument, field, filter, detector, filename, visit, stage,
                              review_status, correction, mask_regions,
                              image_width, image_height, date_obs)
SELECT inst.token, f.field, inst.filt, inst.token,
       format('%stst0%sa%sq_%s', inst.letter, 1 + n.i / 4, n.i % 4, inst.suffix),
       format('%stst0%s', inst.letter, 1 + n.i / 4),
       'align',
       CASE WHEN n.i % 4 = 0 THEN 'approved' ELSE 'pending' END,
       'none',
       CASE WHEN n.i % 4 = 1 THEN jsonb_build_object(
         'version', 1,
         'polygons', jsonb_build_array(jsonb_build_object(
           'id', format('seed-trail-%s-%s', inst.token, n.i),
           'vertices', jsonb_build_array(
             jsonb_build_array(0.5, 300.0), jsonb_build_array(inst.side + 0.5, 420.0),
             jsonb_build_array(inst.side + 0.5, 450.0), jsonb_build_array(0.5, 330.0)),
           'label', 'satellite trail',
           'source', 'imported',
           'original_frame', 'image',
           'imported_from', format('%stst0%sa%sq_%s.reg', inst.letter, 1 + n.i / 4,
                                   n.i % 4, inst.suffix)))) END,
       inst.side, inst.side,
       (now() AT TIME ZONE 'utc') - interval '900 days' + (n.i * interval '20 minutes')
FROM (SELECT field FROM public.fields ORDER BY field LIMIT 1) f
CROSS JOIN (VALUES ('acswfc', 'j', 'flc', 'f814w', 4096),
                   ('wfc3ir', 'i', 'flt', 'f160w', 1014))
     AS inst(token, letter, suffix, filt, side)
CROSS JOIN generate_series(0, 7) AS n(i);

-- --- Deploy events (audit log derived from the seeded deployments) ----------
INSERT INTO public.deploy_events (actor, action, deployment_id, observation, field, status_to, affected_count, occurred_at)
SELECT '11111111-1111-1111-1111-111111111111', 'upload', d.id, d.observation, d.field, d.status,
       COALESCE(d.n_spectra, d.n_targets), COALESCE(d.deployed_at, now() - interval '30 days')
FROM public.deployments d;

-- Completion markers (the deploy CLI stamps completed_at last): every seeded
-- deployment finished except the newest, so the "incomplete" badge renders.
UPDATE public.deployments d
   SET completed_at = COALESCE(d.deployed_at, now() - interval '30 days') + interval '20 minutes'
 WHERE d.id <> (SELECT max(id) FROM public.deployments);

INSERT INTO public.deploy_events (actor, action, deployment_id, observation, field, status_from, status_to, affected_count, occurred_at)
SELECT '11111111-1111-1111-1111-111111111111', 'publish', d.id, d.observation, d.field, 'draft', 'published',
       COALESCE(d.n_spectra, d.n_targets), COALESCE(d.published_at, d.deployed_at, now() - interval '30 days')
FROM public.deployments d WHERE d.status = 'published';

INSERT INTO public.deploy_events (actor, action, deployment_id, observation, field, status_from, status_to, affected_count, occurred_at)
SELECT '11111111-1111-1111-1111-111111111111', 'revoke', d.id, d.observation, d.field, 'published', 'revoked',
       COALESCE(d.n_spectra, d.n_targets), COALESCE(d.revoked_at, now() - interval '9 days')
FROM public.deployments d WHERE d.status = 'revoked';

INSERT INTO public.deploy_events (actor, action, occurred_at, metadata)
VALUES ('11111111-1111-1111-1111-111111111111', 'config_sync', now() - interval '14 hours',
        '{"kinds": ["observations", "fields"]}'::jsonb);

-- --- Deploy leases: one stalled (heartbeat past deploy_lease_ttl), one finished
-- No *live* lease: dr_freeze / dr_publish refuse while one exists, and the DR
-- guards (check_dr_freeze, check_dr_page, check_dr_publish)
-- freeze the seed. A stalled lease is ignored by them and still exercises the
-- dashboard's "Deploy stalled" strip.
INSERT INTO public.deploy_scope_state (scope_type, scope_key, version, last_actor, last_deploy_at,
                                       in_progress_since, in_progress_by, in_progress_host, heartbeat_at)
SELECT 'field', f.field, 1, '11111111-1111-1111-1111-111111111111', now() - interval '40 days',
       now() - interval '3 hours', '11111111-1111-1111-1111-111111111111', 'laptop', now() - interval '2 hours 50 minutes'
FROM (SELECT field FROM public.fields ORDER BY field LIMIT 1) f
ON CONFLICT (scope_type, scope_key) DO NOTHING;

INSERT INTO public.deploy_scope_state (scope_type, scope_key, version, last_actor, last_deploy_at)
SELECT 'observation', o.observation, 2, '11111111-1111-1111-1111-111111111111', now() - interval '2 days'
FROM (SELECT observation FROM public.observations ORDER BY observation OFFSET 1 LIMIT 1) o
ON CONFLICT (scope_type, scope_key) DO NOTHING;

-- --- Access queue -------------------------------------------------------------
INSERT INTO public.inspection_access_requests (user_id, status, message, created_at)
VALUES ('33333333-3333-3333-3333-333333333333', 'pending',
        'Requesting inspection access to help with the triage backlog.',
        now() - interval '3 days');

INSERT INTO public.inspection_access_requests (user_id, status, message, created_at, reviewed_at, reviewed_by)
VALUES ('22222222-2222-2222-2222-222222222222', 'approved', 'Joining the inspection effort.',
        now() - interval '20 days', now() - interval '19 days', '11111111-1111-1111-1111-111111111111');

-- --- Sync snapshot (the nightly public-catalog build) -------------------------
INSERT INTO public.sync_snapshots (started_at, completed_at, created_at, format_version, public_programs, files, status)
SELECT now() - interval '19 hours' - interval '5 minutes', now() - interval '18 hours' - interval '50 minutes',
       now() - interval '19 hours', 1,
       COALESCE(array_agg(p.program_slug ORDER BY p.program_slug) FILTER (WHERE p.is_public), '{}'::text[]),
       '[]'::jsonb, 'ready'
FROM public.programs p;

-- --- Recent inspection activity ----------------------------------------------
-- The sampled flag_audit_log rows carry production timestamps (months old),
-- so the 7-day counters would read zero; add a fresh burst on seeded objects.
INSERT INTO public.flag_audit_log (object_id, user_id, field_name, old_value, new_value, changed_at)
SELECT o.object_id,
       (ARRAY['11111111-1111-1111-1111-111111111111', '22222222-2222-2222-2222-222222222222'])[1 + o.rn % 2]::uuid,
       'redshift_quality', 0, 1 + o.rn % 4,
       (now() AT TIME ZONE 'utc') - (o.rn % 7) * interval '1 day' - (o.rn * interval '31 minutes')
FROM (SELECT object_id, row_number() OVER (ORDER BY object_id) AS rn
      FROM public.objects WHERE is_active ORDER BY object_id LIMIT 10) o;

INSERT INTO public.comments (object_id, user_id, content, created_at)
SELECT o.object_id, '22222222-2222-2222-2222-222222222222',
       'Seed fixture: line identifications look consistent with the quoted redshift.',
       (now() AT TIME ZONE 'utc') - interval '2 days'
FROM (SELECT object_id FROM public.objects WHERE is_active ORDER BY object_id LIMIT 1) o;

INSERT INTO public.comments (target_id, user_id, content, created_at)
SELECT t.target_id, '11111111-1111-1111-1111-111111111111',
       'Seed fixture: check the continuum slope before sign-off.',
       (now() AT TIME ZONE 'utc') - interval '5 days'
FROM (SELECT target_id FROM public.targets ORDER BY target_id LIMIT 1) t;

-- --- Live changelog (field page) ---------------------------------------------
-- A field with a seeded release gets one deploy that says what changed since:
-- its newest published deployment, stamped as published after the release's
-- freeze so the field page lists the entry under "Changes since v0.1".
UPDATE public.deployments d
   SET changelog = 'Seed fixture: F277W re-reduced with the updated wisp templates.',
       published_at = clock_timestamp() + interval '1 second'
 WHERE d.id = (
   SELECT d2.id
     FROM public.deployments d2
     JOIN public.dr_releases r ON r.scope = 'imaging' AND r.field = d2.field AND r.state = 'published'
    WHERE d2.status = 'published'
    ORDER BY d2.id DESC
    LIMIT 1);

-- --- Mosaic manifests and the alignment catalog (field page) -------------------
-- What each seeded mosaic was built from: a manifest row beside every sci
-- mosaic and one alignment catalog copy per field, under the mosaic's own
-- deployment, so the field page shows the "Manifest" links and the
-- "Astrometric reference" row. Registry rows only (the seed has no bytes).
INSERT INTO public.storage_objects (backend, bucket, storage_key, content_hash, size_bytes, content_type,
                                    product_type, instrument, status, field, filter, deployment_id)
SELECT 'osn', 'data',
       regexp_replace(ni.file_path, '_sci\.fits(\.gz)?$', '_manifest.json'),
       'sha256:' || md5(ni.file_path) || md5('manifest'), 20000, 'application/json',
       'nircam_mosaic_manifest', 'nircam', 'active', ni.field, ni.filter, ni.deployment_id
  FROM public.mosaics ni
 WHERE ni.instrument = 'nircam' AND ni.extension = 'sci' AND ni.deploy_status = 'published' AND ni.deployment_id IS NOT NULL
   AND ni.file_path ~ '_sci\.fits(\.gz)?$'
ON CONFLICT DO NOTHING;

INSERT INTO public.storage_objects (backend, bucket, storage_key, content_hash, size_bytes, content_type,
                                    product_type, instrument, status, field, deployment_id)
SELECT 'osn', 'data', 'data/products/nircam/' || f.field || '/astrom_cat_gaia_' || f.field || '.fits',
       'sha256:' || md5(f.field) || md5('astrom'), 3000000, 'application/fits',
       'nircam_align_catalog', 'nircam', 'active', f.field, f.deployment_id
  FROM (SELECT ni.field, max(ni.deployment_id) AS deployment_id
          FROM public.mosaics ni
         WHERE ni.instrument = 'nircam' AND ni.deploy_status = 'published' AND ni.deployment_id IS NOT NULL
         GROUP BY ni.field) f
ON CONFLICT DO NOTHING;

-- --- A field with two instruments, and three releases of it --------------------
-- The first seeded field gains MIRI: a published MIRI deployment with two
-- mosaics (one of them also listed as an epoch that is the same file), their
-- exposure map, layout plot, manifests and alignment catalog. Then two more
-- releases of the field, frozen by the real freeze like <field>-v0.1:
--   <field>-v0.2  NIRCam with its manifests and alignment catalog, and MIRI
--   <field>-v0.3  MIRI F770W re-reduced, NIRCam untouched
-- so the field page shows two instruments, the release list three versions,
-- and v0.3 says that only MIRI changed. Registry rows only (the seed has no
-- bytes).
DO $$
DECLARE
  f text := (SELECT r.field FROM public.dr_releases r WHERE r.scope = 'imaging' AND r.state = 'published' ORDER BY r.tag LIMIT 1);
  admin uuid := '11111111-1111-1111-1111-111111111111';
  d1 integer; d2 integer; t text; prev text; v text;
  base text;
BEGIN
  IF f IS NULL THEN RAISE EXCEPTION 'seed: no published field release to build on'; END IF;
  base := 'data/products/miri/' || f || '/';

  INSERT INTO public.deployments (field, instrument, status, deployed_by, deployed_at, published_at, completed_at,
                                  cfpipe_version, cal_version, crds_context, changelog)
  VALUES (f, 'miri', 'published', admin, now(), now(), now(), '1.0.5', '1.20.2', 'jwst_1413.pmap',
          'Seed fixture: first MIRI mosaics of the field (F770W, F1000W).')
  RETURNING id INTO d1;

  INSERT INTO public.mosaics (instrument, field, tile, filter, pixel_scale, extension, epoch, file_path, file_size, deploy_status, deployment_id)
  SELECT 'miri', f, 'full', x.filter, '60mas', x.ext, x.epoch,
         base || x.filter || '/mosaic_miri_' || x.filter || '_' || f || '_60mas_full_' || x.ext || '.fits.gz', 180000000, 'published', d1
    FROM (VALUES ('f770w', 'sci', ''), ('f770w', 'wht', ''), ('f1000w', 'sci', ''), ('f1000w', 'wht', ''),
                 -- an epoch that is the full F770W mosaic under another name: the same file
                 ('f770w', 'sci', 'ep01'), ('f770w', 'wht', 'ep01')) x(filter, ext, epoch);

  INSERT INTO public.storage_objects (backend, bucket, storage_key, content_hash, size_bytes, content_type,
                                      product_type, instrument, status, field, filter, deployment_id)
  SELECT DISTINCT 'osn', 'data', m.file_path, 'sha256:' || md5(m.file_path) || md5('miri-v1'), 180000000, 'application/gzip',
         'miri_mosaic', 'miri', 'active', f, m.filter, d1
    FROM public.mosaics m WHERE m.instrument = 'miri' AND m.field = f;

  INSERT INTO public.storage_objects (backend, bucket, storage_key, content_hash, size_bytes, content_type,
                                      product_type, instrument, status, field, filter, deployment_id)
  SELECT 'osn', 'data', base || x.rel, 'sha256:' || md5(base || x.rel) || md5('miri-v1'), x.size, x.ctype,
         x.ptype, 'miri', 'active', f, x.filter, d1
    FROM (VALUES
      ('f770w/mosaic_miri_f770w_' || f || '_60mas_full_manifest.json',  'miri_mosaic_manifest',  'f770w',  20000,   'application/json'),
      ('f1000w/mosaic_miri_f1000w_' || f || '_60mas_full_manifest.json','miri_mosaic_manifest',  'f1000w', 20000,   'application/json'),
      -- the epoch has no file of its own, but a manifest of its own (as a deploy registers it)
      ('f770w/mosaic_miri_f770w_' || f || '_60mas_full_ep01_manifest.json', 'miri_mosaic_manifest', 'f770w', 20000, 'application/json'),
      ('f770w/expmap_' || f || '_f770w.fits',                           'miri_expmap',           'f770w',  4000000, 'application/fits'),
      ('f770w/expmap_' || f || '_f770w.png',                            'miri_expmap_plot',      'f770w',  300000,  'image/png'),
      (f || '_layout.png',                                              'miri_layout',           NULL,     250000,  'image/png'),
      ('astrom_cat_gaia_' || f || '.fits',                              'miri_align_catalog',    NULL,     3000000, 'application/fits')
    ) x(rel, ptype, filter, size, ctype);

  -- MIRI's sky coverage of the field (NIRCam's is in the typed columns)
  UPDATE public.fields
     SET instrument_coverage = COALESCE(instrument_coverage, '{}'::jsonb)
           || jsonb_build_object('miri', jsonb_build_object('area_arcmin2', 21.4, 'area_deg2', 0.00594444, 'pixel_scale_arcsec', 0.5))
   WHERE field = f;

  -- v0.2: both instruments (NIRCam now with the manifests and catalog above)
  FOR v IN SELECT unnest(ARRAY['v0.2', 'v0.3']) LOOP
    t := f || '-' || v;
    prev := f || '-' || CASE v WHEN 'v0.2' THEN 'v0.1' ELSE 'v0.2' END;
    IF v = 'v0.3' THEN
      -- MIRI F770W re-reduced under a new deployment: new bytes for its
      -- mosaics, nothing of NIRCam's touched
      INSERT INTO public.deployments (field, instrument, status, deployed_by, deployed_at, published_at, completed_at,
                                      cfpipe_version, cal_version, crds_context, changelog)
      -- (stamped at the transaction's time, like the freeze below, so the
      -- field page does not list it as a change since v0.3)
      VALUES (f, 'miri', 'published', admin, now(), now(), now(), '1.0.5', '1.20.2', 'jwst_1413.pmap',
              'Seed fixture: F770W re-reduced with the updated super-background.')
      RETURNING id INTO d2;
      UPDATE public.storage_objects so
         SET content_hash = 'sha256:' || md5(so.storage_key) || md5('miri-v2'), deployment_id = d2
       WHERE so.field = f AND so.instrument = 'miri' AND so.filter = 'f770w' AND so.root = 'live'
         AND so.product_type IN ('miri_mosaic', 'miri_mosaic_manifest');
      UPDATE public.mosaics m SET deployment_id = d2
       WHERE m.instrument = 'miri' AND m.field = f AND m.filter = 'f770w';
    END IF;
    INSERT INTO public.dr_releases (tag, state, components, scope, field, version_label, created_by, freeze_started_at, notes)
    VALUES (t, 'freezing',
            (SELECT jsonb_agg(c ORDER BY c) FROM (SELECT DISTINCT instrument || '/' || f AS c FROM public.mosaics
                                                  WHERE field = f AND deploy_status = 'published') x),
            'imaging', f, v, admin, now(),
            CASE v WHEN 'v0.2' THEN 'Seed fixture: the field with NIRCam and MIRI.'
                   ELSE 'Seed fixture: MIRI F770W re-reduced; NIRCam as in v0.2.' END);
    PERFORM public.dr_freeze_job(t);
    IF (SELECT state FROM public.dr_releases WHERE tag = t) <> 'frozen' THEN
      RAISE EXCEPTION 'seed: % freeze failed: %', t, (SELECT error FROM public.dr_releases WHERE tag = t);
    END IF;
    -- what changed since the release before it, per instrument (what
    -- `campfire dr release` records with dr_set_changes): files compared by
    -- content hash; a mosaic manifest alone does not make an instrument changed
    UPDATE public.dr_releases r
       SET counts = r.counts || jsonb_build_object('changes',
             (SELECT jsonb_object_agg(c.component, jsonb_build_object(
                       'changed', (c.added + c.removed + c.modified) > 0,
                       'added', c.added, 'removed', c.removed, 'modified', c.modified, 'unchanged', c.unchanged))
                FROM (SELECT comp.component,
                             count(*) FILTER (WHERE o.storage_key IS NULL AND NOT n.is_manifest) AS added,
                             count(*) FILTER (WHERE n.storage_key IS NULL AND NOT o.is_manifest) AS removed,
                             count(*) FILTER (WHERE n.content_hash <> o.content_hash AND NOT n.is_manifest) AS modified,
                             count(*) FILTER (WHERE n.content_hash = o.content_hash) AS unchanged
                        FROM (SELECT jsonb_array_elements_text(r.components) AS component) comp
                        LEFT JOIN LATERAL (
                          SELECT COALESCE(n.storage_key, o.storage_key) AS k, n.storage_key, n.content_hash, n.is_manifest,
                                 o.storage_key AS o_key, o.content_hash AS o_hash, o.is_manifest AS o_manifest
                            FROM (SELECT m.storage_key, m.content_hash, m.product_type LIKE '%\_mosaic\_manifest' AS is_manifest
                                    FROM public.dr_manifest m WHERE m.tag = t AND m.component = comp.component) n
                            FULL JOIN (SELECT m.storage_key, m.content_hash, m.product_type LIKE '%\_mosaic\_manifest' AS is_manifest
                                         FROM public.dr_manifest m WHERE m.tag = prev AND m.component = comp.component) o
                              ON o.storage_key = n.storage_key) j ON true
                        CROSS JOIN LATERAL (SELECT j.storage_key, j.content_hash, COALESCE(j.is_manifest, false) AS is_manifest) n
                        CROSS JOIN LATERAL (SELECT j.o_key AS storage_key, j.o_hash AS content_hash, COALESCE(j.o_manifest, false) AS is_manifest) o
                       GROUP BY comp.component) c)
             || jsonb_build_object('since', prev))
     WHERE r.tag = t;
    UPDATE public.dr_releases SET state = 'published', published_at = clock_timestamp(), published_by = admin WHERE tag = t;
  END LOOP;

  -- the live changelog entry above stays newer than the latest release
  UPDATE public.deployments d SET published_at = clock_timestamp() + interval '1 second'
   WHERE d.field = f AND d.changelog LIKE 'Seed fixture: F277W re-reduced%';
END $$;

-- --- A withdrawn release, and dated errata -----------------------------------
-- An earlier NIRSpec release, withdrawn: its page is the notice (why, what is
-- affected, the release that replaces it), and its row stays hidden from
-- readers; the erratum it carries is shown to no reader. A record only: nothing was frozen under it, so the
-- DR guards and the rehearsal (which take the published seed releases) never
-- meet it. The field's newest release carries two dated errata; its older
-- versions name their successor.
DO $$
DECLARE
  admin uuid := '11111111-1111-1111-1111-111111111111';
  spec text := (SELECT r.tag FROM public.dr_releases r WHERE r.scope = 'nirspec' AND r.state = 'published' ORDER BY r.tag LIMIT 1);
  latest text := (SELECT r.tag FROM public.dr_releases r WHERE r.scope = 'imaging' AND r.state = 'published'
                   ORDER BY r.published_at DESC, r.tag DESC LIMIT 1);
BEGIN
  IF spec IS NULL OR latest IS NULL THEN RAISE EXCEPTION 'seed: no published releases to build on'; END IF;
  INSERT INTO public.dr_releases (tag, state, components, scope, version_label, created_by, frozen_at, published_at,
                                  published_by, withdrawn_at, withdrawn_by, notes, authors, doi, doi_rehearsal,
                                  withdrawn_reason, withdrawn_affects, replaced_by)
  VALUES ('nirspec-v0.9', 'withdrawn', '["nirspec"]'::jsonb, 'nirspec', 'v0.9', admin,
          now() - interval '62 days', now() - interval '60 days', admin, now() - interval '20 days', admin,
          'Seed fixture: a withdrawn NIRSpec release.', '[{"name": "Admin User"}, {"name": "Regular User"}]'::jsonb,
          -- a rehearsal DOI: shown as one, never linked or cited
          '10.5072/zenodo.909', true,
          'The G395M flux calibration applied a wrong throughput curve.',
          'G395M/F290LP spectra and their line fluxes.', spec);
  INSERT INTO public.dr_errata (tag, dated, body) VALUES
    ('nirspec-v0.9', (now() - interval '40 days')::date, 'Redshifts of three objects in the UDS field were swapped.'),
    (latest, (now() AT TIME ZONE 'UTC')::date, 'Tile B3 of F150W has a satellite trail near its southern edge.'),
    (latest, (now() AT TIME ZONE 'UTC')::date, 'The F770W weight maps are a factor of two too high; the science images are unaffected.');
END $$;

-- --- An object that needs review: signed off before its newest spectrum was published (the triggers derive the badge) ---
-- A proprietary one (user@ sees it, viewer@ does not): a public one would make every NIRSpec freeze refuse.
DO $$
DECLARE
  obj integer;
  seen integer[];
BEGIN
  SELECT o.object_id, (array_agg(s.spectrum_id ORDER BY s.spectrum_id))[1:count(*) - 1] INTO obj, seen
    FROM public.objects o
    JOIN public.targets t ON t.object_id = o.object_id
    JOIN public.spectra s ON s.target_name = t.target_name AND s.deploy_status = 'published'
   WHERE o.is_active AND o.last_inspected_at IS NOT NULL AND o.redshift_quality BETWEEN 1 AND 3
     AND NOT EXISTS (SELECT 1 FROM public.programs p WHERE p.program_slug = ANY (o.programs) AND p.is_public)
   GROUP BY o.object_id HAVING count(*) >= 2
   ORDER BY o.object_id LIMIT 1;
  UPDATE public.objects SET reviewed_spectrum_ids = seen WHERE object_id = obj;
  IF NOT COALESCE((SELECT needs_review FROM public.objects WHERE object_id = obj), false) THEN
    RAISE EXCEPTION 'seed: no object could be put in the needs-review state';
  END IF;
END $$;

-- --- A map layer for the imaging release's field (tiles from `scripts/dr_rehearsal/rehearse.py serve`) ---
INSERT INTO public.map_layers (field, filter, tile_base_url, min_zoom, max_zoom, tile_size, ra_min, ra_max, dec_min, dec_max,
                               wcs_params, image_width, image_height, is_default)
SELECT f.field, 'rgb', 'http://localhost:8792/tiles/' || f.field, 0, 6, 256,
       f.ra - 0.2, f.ra + 0.2, f.dec - 0.2, f.dec + 0.2,
       jsonb_build_object('crpix1', 24000, 'crpix2', 24000, 'crval1', f.ra, 'crval2', f.dec,
                          'cd1_1', -8.3333e-6 / cos(radians(f.dec)), 'cd2_2', 8.3333e-6, 'naxis1', 48000, 'naxis2', 48000),
       48000, 48000, true
  FROM (SELECT t.field, avg(t.ra) AS ra, avg(t.dec) AS dec
          FROM public.targets t
         WHERE t.field = (SELECT r.field FROM public.dr_releases r WHERE r.scope = 'imaging' ORDER BY r.tag LIMIT 1)
         GROUP BY t.field) f;

-- --- A pending invite: invitee@campfire.dev (password123), no profile or grants until /welcome is completed ---
INSERT INTO auth.users (id, instance_id, aud, role, email, encrypted_password, email_confirmed_at, created_at, updated_at,
                        confirmation_token, recovery_token, email_change_token_new, email_change, raw_user_meta_data)
VALUES ('66666666-6666-6666-6666-666666666666', '00000000-0000-0000-0000-000000000000', 'authenticated', 'authenticated',
        'invitee@campfire.dev', extensions.crypt('password123', extensions.gen_salt('bf')), now(), now(), now(),
        '', '', '', '', '{}'::jsonb);
INSERT INTO auth.identities (id, user_id, identity_data, provider, provider_id, last_sign_in_at, created_at, updated_at)
VALUES (gen_random_uuid(), '66666666-6666-6666-6666-666666666666',
        jsonb_build_object('sub', '66666666-6666-6666-6666-666666666666', 'email', 'invitee@campfire.dev'),
        'email', '66666666-6666-6666-6666-666666666666', now(), now(), now());
INSERT INTO public.pending_invites (email, full_name, program_slugs, can_comment, can_inspect, invited_by, created_at)
SELECT 'invitee@campfire.dev', 'Invited User',
       ARRAY[(SELECT program_slug FROM public.programs WHERE NOT is_public ORDER BY program_slug LIMIT 1),
             (SELECT program_slug FROM public.programs WHERE is_public ORDER BY program_slug LIMIT 1)],
       true, false, '11111111-1111-1111-1111-111111111111', now() - interval '1 day';

-- --- The NIRSpec release's snapshot (snap_<tag>), built by the real dr_snapshot_build ---
DO $$
BEGIN
  PERFORM set_config('request.jwt.claims', '{"role": "service_role"}', true);
  PERFORM public.dr_snapshot_build(r.tag) FROM public.dr_releases r WHERE r.scope = 'nirspec' AND r.state = 'published';
  PERFORM set_config('request.jwt.claims', '', true);
END $$;

-- --- ACS exposures with their WCS (catalog.exposures, catalog.wcs_lookup_tables) ---
-- The review queue's ACS rows, as a published deploy of the field leaves them:
-- a file in the registry and the WCS it carries. The 8 pointings step in
-- declination, so a position is in some of them and not in others.
WITH dep AS (
  INSERT INTO public.deployments (field, instrument, status, deployed_by, deployed_at, published_at, completed_at, n_targets)
  VALUES ('a2744', 'acswfc', 'published', '11111111-1111-1111-1111-111111111111', now() - interval '20 days',
          now() - interval '20 days', now() - interval '20 days', 8)
  RETURNING id
), exp AS (
  UPDATE public.exposures SET exposure_time = 500 WHERE instrument = 'acswfc' AND field = 'a2744'
  RETURNING filename, filter
)
INSERT INTO public.storage_objects (backend, bucket, storage_key, content_hash, wcs_hash, size_bytes, content_type,
                                    product_type, instrument, field, filter, deployment_id)
SELECT 'osn', 'data', format('data/products/acswfc/a2744/%s/%s.fits', filter, filename), 'sha256:' || md5(filename) || md5(filename),
       'sha256:' || md5(filename || 'wcs') || md5(filename), 168000000, 'application/fits', 'acswfc_exposure', 'acswfc', 'a2744', filter, dep.id
FROM exp, dep;

INSERT INTO public.wcs_lookup_tables (table_id, naxis1, naxis2, crpix1, crpix2, crval1, crval2, cdelt1, cdelt2, table_values)
VALUES ('sha256:' || md5('seed x') || md5('seed x'), 2, 2, 1, 1, 1, 1, 4095, 2047, '{0.01,0.02,0.01,0.02}'),
       ('sha256:' || md5('seed y') || md5('seed y'), 2, 2, 1, 1, 1, 1, 4095, 2047, '{-0.01,-0.01,0.03,0.03}');

INSERT INTO public.exposure_wcs (instrument, field, filter, filename, wcs_hash, naxis1, naxis2, ctype1, ctype2, crpix1, crpix2,
                                 crval1, crval2, cd1_1, cd1_2, cd2_1, cd2_2, a_order, b_order, sip_a, sip_b, cpdis_tables, footprint)
SELECT 'acswfc', 'a2744', e.filter, e.filename, so.wcs_hash, 4096, 2048, 'RA---TAN-SIP', 'DEC--TAN-SIP', 2048, 1024,
       3.586, c.dec, -1.4e-5, 0, 0, 1.4e-5, 2, 2, '{0,0,2e-6,0,-7e-6,0,8e-6,0,0}', '{0,0,-7e-6,0,6e-6,0,-1e-6,0,0}',
       ARRAY['sha256:' || md5('seed x') || md5('seed x'), 'sha256:' || md5('seed y') || md5('seed y')],
       ARRAY[3.586 + 0.0331, c.dec - 0.0143, 3.586 - 0.0331, c.dec - 0.0143, 3.586 - 0.0331, c.dec + 0.0143, 3.586 + 0.0331, c.dec + 0.0143]
FROM (SELECT filename, filter, row_number() OVER (ORDER BY filename) AS i FROM public.exposures
      WHERE instrument = 'acswfc' AND field = 'a2744') e
JOIN public.storage_objects so ON so.storage_key = format('data/products/acswfc/a2744/%s/%s.fits', e.filter, e.filename),
LATERAL (SELECT -30.40 + 0.005 * (e.i - 1) AS dec) c;

-- --- What each seeded mosaic was built from (catalog.mosaic_inputs) ---
-- Four exposures behind every manifest above, with the WCS each was drizzled
-- with; the last one's was not recorded.
INSERT INTO public.mosaic_manifests (manifest_hash, storage_key, instrument, field, tile, filter, pixel_scale, epoch, pipeline_version)
SELECT DISTINCT ON (so.storage_key) so.content_hash, so.storage_key, m.instrument, m.field, m.tile, m.filter, m.pixel_scale, m.epoch, '0.9.0'
FROM public.storage_objects so
JOIN public.mosaics m ON m.instrument = so.instrument AND m.field = so.field AND m.filter = so.filter AND m.extension = 'sci'
 AND so.storage_key LIKE '%\_' || m.tile || CASE WHEN m.epoch = '' THEN '' ELSE '\_' || m.epoch END || '\_manifest.json'
WHERE so.product_type LIKE '%\_mosaic\_manifest' AND so.root = 'live' AND so.status = 'active'
ORDER BY so.storage_key;

INSERT INTO public.mosaic_inputs (manifest_hash, filename, wcs_hash, visit, detector, date_obs, program_id,
                                  calibration_software_version, calibration_context)
SELECT mm.manifest_hash, format('jw00101001001_02101_0000%s_%s.fits', i, d.detector),
       'sha256:' || md5(mm.filter || i) || md5('wcs'), 'jw00101001001', d.detector, '2024-07-0' || i, '101', '1.20.2', 'jwst_1464.pmap'
FROM public.mosaic_manifests mm, generate_series(1, 4) i,
LATERAL (SELECT CASE mm.instrument WHEN 'miri' THEN 'mirimage' ELSE 'nrcalong' END AS detector) d;

INSERT INTO public.exposure_wcs (instrument, field, filter, filename, wcs_hash, naxis1, naxis2, ctype1, ctype2, crpix1, crpix2,
                                 crval1, crval2, cd1_1, cd1_2, cd2_1, cd2_2, footprint)
SELECT DISTINCT mm.instrument, mm.field, mm.filter, regexp_replace(mi.filename, '\.fits$', ''), mi.wcs_hash, 2048, 2048,
       'RA---TAN', 'DEC--TAN', 1024.5, 1024.5, 3.586, -30.40, -1.75e-5, 0, 0, 1.75e-5,
       ARRAY[3.6067, -30.4179, 3.5653, -30.4179, 3.5653, -30.3821, 3.6067, -30.3821]
FROM public.mosaic_inputs mi JOIN public.mosaic_manifests mm USING (manifest_hash)
WHERE mi.filename NOT LIKE '%\_00004\_%';

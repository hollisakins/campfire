-- =============================================================================
-- Data-release freeze core.
-- =============================================================================
-- Proves, on a fixture with one public and one private program:
--   1. dr_enqueue_freeze validates: bad tag, unknown component, NIRCam field
--      without published mosaics, photometry component without rows, a live
--      deploy lease (refused; a stale lease is not), non-admin refused.
--   2. the freeze writes every frozen table from the published rows only:
--      draft and revoked spectra excluded (and their line fits / members),
--      inactive objects excluded, objects without a published member
--      excluded; the frozen rows are the live rows VERBATIM (P6b: every live
--      column, by name) plus the extras: evidence_programs and
--      redshift_auto_spectrum_id the live one for a mixed object, line-fit staleness
--      computed in-snapshot; targets, line rows, photometry rows, mosaics,
--      fields and the filter options frozen; the exports partition line fits
--      by their spectrum's program; members = finals + sidecars (including
--      the zfit / lines rows registered without a spectrum_name), published
--      mosaics only, no P(z) sidecars; counts and snapshot_xmin recorded; a
--      deploy_events row logged.
--   3. idempotence: re-freezing converges (same rows, no duplicates); a
--      failed attempt lands in state failed with the error text and the next
--      attempt succeeds.
--   4. RLS matrix over every dr_* table: anon denied; while the tag is frozen
--      only admins see rows; once published a user without grants sees the
--      rows the LIVE policies would show them (objects by program overlap),
--      a grantee both, a link account nothing; dr_exports stays admin-only.
--   5. purge: refused for a published tag, allowed before, deletes everything.
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_dr_freeze.sql
-- Everything inside one rolled-back transaction.
\set ON_ERROR_STOP on
BEGIN;

-- ---------------------------------------------------------------------------
-- Fixture
-- ---------------------------------------------------------------------------
INSERT INTO programs (program_slug, program_name, is_public) VALUES
  ('zzz_dr_pub',  'DR Freeze Public Program',  true),
  ('zzz_dr_priv', 'DR Freeze Private Program', false);
INSERT INTO fields (field) VALUES ('zzz_drf'), ('zzz_drf_nomosaic');
INSERT INTO observations (observation, program_slug, jwst_program_id, field) VALUES
  ('zzz_dr_obs_pub',  'zzz_dr_pub',  9401, 'zzz_drf'),
  ('zzz_dr_obs_priv', 'zzz_dr_priv', 9402, 'zzz_drf');

INSERT INTO auth.users (id, email) VALUES
  ('00000000-0000-0000-0000-0000000000d1', 'zzz-dr-admin@test.invalid'),
  ('00000000-0000-0000-0000-0000000000d2', 'zzz-dr-grantee@test.invalid'),
  ('00000000-0000-0000-0000-0000000000d3', 'zzz-dr-nogrant@test.invalid'),
  ('00000000-0000-0000-0000-0000000000d4', 'zzz-dr-link@test.invalid'),
  ('00000000-0000-0000-0000-0000000000d5', 'zzz-dr-admin2@test.invalid');
INSERT INTO user_profiles (user_id, username, full_name, is_admin, is_link_account, can_comment, can_inspect) VALUES
  ('00000000-0000-0000-0000-0000000000d1', 'zzz-dr-admin',   'ZZZ DR Admin',   true,  false, true, true),
  ('00000000-0000-0000-0000-0000000000d2', 'zzz-dr-grantee', 'ZZZ DR Grantee', false, false, true, false),
  ('00000000-0000-0000-0000-0000000000d3', 'zzz-dr-nogrant', 'ZZZ DR NoGrant', false, false, true, false),
  ('00000000-0000-0000-0000-0000000000d4', 'zzz-dr-link',    'ZZZ DR Link',    false, true,  false, false),
  ('00000000-0000-0000-0000-0000000000d5', 'zzz-dr-admin2',  'ZZZ DR Admin 2', true,  false, true, true);
INSERT INTO user_program_access (user_id, program_slug) VALUES
  ('00000000-0000-0000-0000-0000000000d2', 'zzz_dr_priv');
INSERT INTO share_links (token, label, observation, link_user_id, link_password, include_drafts, allow_download, created_by)
VALUES ('zzz_dr_tok', 'dr link', 'zzz_dr_obs_pub', '00000000-0000-0000-0000-0000000000d4', 'x', false, true,
        '00000000-0000-0000-0000-0000000000d1');

-- Objects: PUB (one public member), MIX (public + private members, inspected q3),
-- PRIV (private only), DRAFTONLY (its only member is a draft), INACTIVE.
INSERT INTO objects (object_name, field, ra, dec, programs, observations, has_published_spectrum, is_active,
                     redshift_quality, redshift_inspected, last_inspected_at, version, needs_review) VALUES
  ('ZZZ-DR-PUB',       'zzz_drf', 170.00, 4.00, ARRAY['zzz_dr_pub'],               ARRAY['zzz_dr_obs_pub'],  true,  true,  4, 1.0,  now(), 1, false),
  ('ZZZ-DR-MIX',       'zzz_drf', 170.01, 4.01, ARRAY['zzz_dr_pub','zzz_dr_priv'], ARRAY['zzz_dr_obs_pub','zzz_dr_obs_priv'], true, true, 3, 2.5, now(), 4, true),
  ('ZZZ-DR-PRIV',      'zzz_drf', 170.02, 4.02, ARRAY['zzz_dr_priv'],              ARRAY['zzz_dr_obs_priv'], true,  true,  0, NULL, NULL, 1, false),
  ('ZZZ-DR-DRAFTONLY', 'zzz_drf', 170.03, 4.03, ARRAY['zzz_dr_pub'],               ARRAY['zzz_dr_obs_pub'],  false, true,  0, NULL, NULL, 1, false),
  ('ZZZ-DR-INACTIVE',  'zzz_drf', 170.04, 4.04, ARRAY['zzz_dr_pub'],               ARRAY['zzz_dr_obs_pub'],  true,  false, 0, NULL, NULL, 1, false);

-- (the private target sits in the NIRSpec-only field zzz_drf_nomosaic: frozen
-- through its target, visible to admins alone, as the live fields policy)
INSERT INTO targets (target_name, field, ra, dec, program_slug, observation, object_id, has_published_spectrum)
SELECT v.tid, v.fld, v.ra, 4.0, v.prog, v.obs, o.object_id, v.pub
FROM (VALUES
  ('zzz-dr-t-pub',   'zzz_drf',          170.00, 'zzz_dr_pub',  'zzz_dr_obs_pub',  'ZZZ-DR-PUB',       true),
  ('zzz-dr-t-mixp',  'zzz_drf',          170.01, 'zzz_dr_pub',  'zzz_dr_obs_pub',  'ZZZ-DR-MIX',       true),
  ('zzz-dr-t-mixq',  'zzz_drf',          170.01, 'zzz_dr_priv', 'zzz_dr_obs_priv', 'ZZZ-DR-MIX',       true),
  ('zzz-dr-t-priv',  'zzz_drf_nomosaic', 170.02, 'zzz_dr_priv', 'zzz_dr_obs_priv', 'ZZZ-DR-PRIV',      true),
  ('zzz-dr-t-draft', 'zzz_drf',          170.03, 'zzz_dr_pub',  'zzz_dr_obs_pub',  'ZZZ-DR-DRAFTONLY', false),
  ('zzz-dr-t-inact', 'zzz_drf',          170.04, 'zzz_dr_pub',  'zzz_dr_obs_pub',  'ZZZ-DR-INACTIVE',  true)
) AS v(tid, fld, ra, prog, obs, oid, pub)
JOIN objects o ON o.object_name = v.oid;

-- Slit apertures: one of a target with a published spectrum (frozen with the
-- release), one of the draft-only target (not frozen).
INSERT INTO shutters (shutter_id, field, observation, target_name, source_id, ra, dec, position_angle, shutter_idx, dither_id)
VALUES (990000001, 'zzz_drf', 'zzz_dr_obs_pub', 'zzz-dr-t-pub', 1, 170.00, 4.00, 35, 0, 0),
       (990000002, 'zzz_drf', 'zzz_dr_obs_pub', 'zzz-dr-t-draft', 2, 170.03, 4.03, 35, 0, 0);

-- Spectra. MIX: a PRISM (z=2.50, 1000 s) and a G395M whose auto agrees
-- (2.505) -> the refined grating anchors z_source; a G140M that disagrees.
INSERT INTO spectra (target_name, grating, fits_path, deploy_status, redshift_auto, exposure_time, file_hash, science_hash, filter) VALUES
  ('zzz-dr-t-pub',   'PRISM', '/tmp/zzz_dr_pub_prism_spec.fits',  'published', 1.0,   500,  'sha256:' || repeat('1', 64), 'sha256:' || repeat('a', 64), 'CLEAR'),
  ('zzz-dr-t-pub',   'G395M', '/tmp/zzz_dr_pub_g395m_spec.fits',  'revoked',   1.0,   500,  'sha256:' || repeat('2', 64), 'sha256:' || repeat('b', 64), 'F290LP'),
  ('zzz-dr-t-mixp',  'PRISM', '/tmp/zzz_dr_mixp_prism_spec.fits', 'published', 2.50,  1000, 'sha256:' || repeat('3', 64), 'sha256:' || repeat('c', 64), 'CLEAR'),
  ('zzz-dr-t-mixq',  'G395M', '/tmp/zzz_dr_mixq_g395m_spec.fits', 'published', 2.505, 2000, 'sha256:' || repeat('4', 64), 'sha256:' || repeat('d', 64), 'F290LP'),
  ('zzz-dr-t-mixq',  'G140M', '/tmp/zzz_dr_mixq_g140m_spec.fits', 'published', 3.1,   2000, 'sha256:' || repeat('5', 64), 'sha256:' || repeat('e', 64), 'F100LP'),
  ('zzz-dr-t-priv',  'PRISM', '/tmp/zzz_dr_priv_prism_spec.fits', 'published', 4.0,   500,  'sha256:' || repeat('6', 64), 'sha256:' || repeat('f', 64), 'CLEAR'),
  ('zzz-dr-t-draft', 'PRISM', '/tmp/zzz_dr_draft_prism_spec.fits','draft',     5.0,   500,  'sha256:' || repeat('7', 64), 'sha256:' || repeat('0', 64), 'CLEAR'),
  ('zzz-dr-t-inact', 'PRISM', '/tmp/zzz_dr_inact_prism_spec.fits','published', 6.0,   500,  'sha256:' || repeat('8', 64), 'sha256:' || repeat('9', 64), 'CLEAR');

-- The automatic redshift and the spectrum it is taken from, as
-- compute_object_redshift_auto leaves them (that rule counts every member,
-- whatever its status): MIX rests on its published G395M, PUB on its revoked
-- G395M, which no release holds.
UPDATE objects o SET redshift_auto = s.redshift_auto, redshift_auto_spectrum_id = s.spectrum_id
FROM spectra s
WHERE (o.object_name, s.fits_path) IN (('ZZZ-DR-MIX', '/tmp/zzz_dr_mixq_g395m_spec.fits'),
                                     ('ZZZ-DR-PUB', '/tmp/zzz_dr_pub_g395m_spec.fits'));

-- Registry rows: spec + json + 1d (with spectrum_name) and zfit + lines.json
-- WITHOUT spectrum_name (how deploy registered them), for every spectrum.
INSERT INTO storage_objects (backend, bucket, storage_key, content_hash, science_hash, size_bytes, content_type,
                             product_type, instrument, status, observation, program_slug, spectrum_name)
SELECT 'osn', 'data', 'data/products/nirspec/' || s.observation || '/' || s.spectrum_name || k.sfx,
       -- the final carries the spectrum's file hash (as deploy registers it)
       CASE WHEN k.pt = 'nirspec_spec' THEN s.file_hash
            ELSE 'sha256:' || md5(s.spectrum_name || k.sfx) || md5(k.sfx) END,
       s.science_hash, 1000 + k.i, 'application/octet-stream',
       k.pt, 'nirspec', 'active', s.observation, s.program_slug,
       CASE WHEN k.with_sid THEN s.spectrum_name END
FROM spectra s
JOIN targets t ON t.target_name = s.target_name
CROSS JOIN (VALUES
  ('_spec.fits',    'nirspec_spec',       true,  1),
  ('_spec.json',    'spectrum_json',      true,  2),
  ('_spec_1d.json', 'spectrum_1d_json',   true,  3),
  ('_zfit.json',    'zfit',               false, 4),
  ('_lines.json',   'nirspec_lines_json', false, 5)
) AS k(sfx, pt, with_sid, i)
WHERE t.target_name LIKE 'zzz-dr-t-%';
-- a legacy R2 twin of a spec under the same key, with a provisional etag hash:
-- the member must be the OSN row, deterministically (Codex on #599)
INSERT INTO storage_objects (backend, bucket, storage_key, content_hash, size_bytes, content_type, product_type,
                             instrument, status, observation, program_slug, spectrum_name)
SELECT 'r2', 'data', so.storage_key, 'etag:' || repeat('e', 32), so.size_bytes, so.content_type, so.product_type,
       so.instrument, 'active', so.observation, so.program_slug, so.spectrum_name
FROM storage_objects so JOIN spectra s ON s.spectrum_name = so.spectrum_name
WHERE s.fits_path = '/tmp/zzz_dr_pub_prism_spec.fits' AND so.product_type = 'nirspec_spec' AND so.backend = 'osn';
-- a superseded (retained) copy of a spec that must NOT become a member
INSERT INTO storage_objects (backend, bucket, storage_key, content_hash, size_bytes, content_type, product_type,
                             instrument, status, observation, program_slug, spectrum_name)
SELECT 'osn', 'data', 'data/products/nirspec/zzz_dr_obs_pub/old_' || s.spectrum_name || '_spec.fits',
       'sha256:' || repeat('5', 64), 10, 'application/octet-stream', 'nirspec_spec', 'nirspec', 'superseded',
       s.observation, s.program_slug, s.spectrum_name
FROM spectra s WHERE s.fits_path = '/tmp/zzz_dr_pub_prism_spec.fits';

-- Line fits: PUB's fit at the current object state (q4, z=1.0, version 1: fresh); MIX's fit made
-- at object version 2 (stale_redshift) and against an older spectrum hash
-- (stale_spectrum); the revoked spectrum's fit (must not freeze).
INSERT INTO line_fits (spectrum_id, grating, program_slug, observation, z_used, z_source, z_quality,
                                fit_object_name, object_version, fit_version, spectrum_hash, spectrum_science_hash)
SELECT s.spectrum_id, s.grating, t.program_slug, t.observation,
       CASE WHEN t.target_name = 'zzz-dr-t-mixp' THEN 2.5 ELSE 1.0 END, 'inspected',
       CASE WHEN t.target_name = 'zzz-dr-t-mixp' THEN 3 ELSE 4 END,
       o.object_name,
       CASE WHEN t.target_name = 'zzz-dr-t-mixp' THEN 2 ELSE o.version END,
       'v1',
       CASE WHEN t.target_name = 'zzz-dr-t-mixp' THEN 'sha256:' || repeat('x', 64) ELSE s.file_hash END,
       CASE WHEN t.target_name = 'zzz-dr-t-mixp' THEN 'sha256:' || repeat('0', 64) ELSE s.science_hash END
FROM spectra s JOIN targets t ON t.target_name = s.target_name JOIN objects o ON o.object_id = t.object_id
WHERE s.fits_path IN ('/tmp/zzz_dr_pub_prism_spec.fits', '/tmp/zzz_dr_pub_g395m_spec.fits', '/tmp/zzz_dr_mixp_prism_spec.fits');
-- an attempt to make the PUB fit's denormalized program stale (a metadata
-- correction after the fit, Codex on #599). Since #730 the column follows the
-- spectrum by trigger, so this is overwritten and the fit stays zzz_dr_pub.
UPDATE line_fits f SET program_slug = 'zzz_dr_priv'
  FROM spectra s WHERE s.spectrum_id = f.spectrum_id AND s.fits_path = '/tmp/zzz_dr_pub_prism_spec.fits';

-- Photometry: a row for MIX and one for the inactive object (excluded).
SELECT public.catalog_matches_upsert((
  SELECT jsonb_agg(jsonb_build_object(
           'object_id', o.object_id, 'field', 'zzz_drf', 'ra', o.ra, 'dec', o.dec, 'catalog_name', 'ZZZ CAT v1', 'catalog_id', o.object_name,
           'photometry', '{"flux_unit":"uJy","bands":{"f444w":{"flux":1.5,"flux_err":0.1,"wav":4.4},"f277w":{"flux":-0.2,"flux_err":0.3,"wav":2.77}}}'::jsonb,
           'photo_z', 2.4))
  FROM objects o WHERE o.object_name IN ('ZZZ-DR-MIX', 'ZZZ-DR-INACTIVE')));
-- a newer cross-match of MIX from a catalog the release does NOT select, and the
-- denormalized live object rows pointing at it / at nothing frozen (Codex on #599)
SELECT public.catalog_matches_upsert((
  SELECT jsonb_agg(jsonb_build_object(
           'object_id', o.object_id, 'field', 'zzz_drf', 'ra', o.ra, 'dec', o.dec, 'catalog_name', 'ZZZ CAT v2', 'catalog_id', o.object_name,
           'photometry', '{"bands":{}}'::jsonb, 'photo_z', 9.9, 'updated_at', now() + interval '1 minute'))
  FROM objects o WHERE o.object_name = 'ZZZ-DR-MIX'));
UPDATE objects SET photo_z = 9.9, has_photometry = true WHERE object_name = 'ZZZ-DR-MIX';
UPDATE objects SET photo_z = 7.0, has_photometry = true WHERE object_name = 'ZZZ-DR-PUB';
INSERT INTO storage_objects (backend, bucket, storage_key, content_hash, size_bytes, content_type, product_type, status, field)
VALUES ('osn', 'data', 'data/products/photometry/zzz_drf/pz/zzz_1.json', 'sha256:' || repeat('a1', 32), 50, 'application/json', 'photometry_pz', 'active', 'zzz_drf');

-- NIRCam: two published mosaics + one draft, each with a registry row.
INSERT INTO deployments (id, field, status, published_at) VALUES (990101, 'zzz_drf', 'published', now());
INSERT INTO mosaics (field, tile, filter, pixel_scale, extension, epoch, file_path, deploy_status, deployment_id) VALUES
  ('zzz_drf', 'main', 'f444w', '30mas', 'sci', '', 'data/products/nircam/zzz_drf/f444w/zzz_drf_f444w_sci.fits', 'published', 990101),
  ('zzz_drf', 'main', 'f444w', '30mas', 'wht', '', 'data/products/nircam/zzz_drf/f444w/zzz_drf_f444w_wht.fits', 'published', 990101),
  ('zzz_drf', 'main', 'f277w', '30mas', 'sci', '', 'data/products/nircam/zzz_drf/f277w/zzz_drf_f277w_sci.fits', 'draft', 990101);
INSERT INTO storage_objects (backend, bucket, storage_key, content_hash, size_bytes, content_type, product_type, instrument, status, field, filter, deployment_id)
SELECT 'osn', 'data', ni.file_path, 'sha256:' || md5(ni.file_path) || md5(ni.filter), 5000, 'application/fits', 'nircam_mosaic', 'nircam', 'active', ni.field, ni.filter, 990101
FROM mosaics ni WHERE ni.field = 'zzz_drf';
-- Field-level products (P6b-3): the active rows of the field's PUBLISHED
-- deployment become members (expmap, layout, thumbnail, quick-look); rows of
-- a draft or revoked deployment, with no deployment, revoked rows, and a
-- product of a field outside the release do not (the live storage gate shows
-- field-level rows through deployments.status; a --draft redeploy registers
-- active rows under its draft deployment).
INSERT INTO deployments (id, field, status) VALUES (990102, 'zzz_drf', 'draft'), (990103, 'zzz_drf', 'revoked');
INSERT INTO storage_objects (backend, bucket, storage_key, content_hash, size_bytes, content_type, product_type, instrument, status, field, filter, deployment_id) VALUES
  ('osn', 'data', 'data/products/nircam/zzz_drf/f444w/expmap_zzz_drf_f444w.fits', 'sha256:' || repeat('e1', 32), 700, 'application/fits', 'nircam_expmap', 'nircam', 'active', 'zzz_drf', 'f444w', 990101),
  ('osn', 'data', 'data/products/nircam/zzz_drf/zzz_drf_layout.png', 'sha256:' || repeat('e2', 32), 300, 'image/png', 'nircam_layout', 'nircam', 'active', 'zzz_drf', NULL, 990101),
  ('osn', 'data', 'data/products/nircam/zzz_drf/f444w/zzz_drf_f444w_thumb.png', 'sha256:' || repeat('e5', 32), 100, 'image/png', 'nircam_mosaic_thumbnail', 'nircam', 'active', 'zzz_drf', 'f444w', 990101),
  ('osn', 'data', 'data/products/nircam/zzz_drf/f444w/zzz_drf_f444w_quicklook.png', 'sha256:' || repeat('e6', 32), 400, 'image/png', 'nircam_mosaic_quicklook', 'nircam', 'active', 'zzz_drf', 'f444w', 990101),
  -- what the release was built from: the mosaic's manifest and the field's alignment catalog
  ('osn', 'data', 'data/products/nircam/zzz_drf/f444w/mosaic_zzz_drf_f444w_manifest.json', 'sha256:' || repeat('e9', 32), 90, 'application/json', 'nircam_mosaic_manifest', 'nircam', 'active', 'zzz_drf', 'f444w', 990101),
  ('osn', 'data', 'data/products/nircam/zzz_drf/astrom_cat_gaia_zzz.fits', 'sha256:' || repeat('ea', 32), 800, 'application/fits', 'nircam_align_catalog', 'nircam', 'active', 'zzz_drf', NULL, 990101),
  -- not members:
  ('osn', 'data', 'data/products/nircam/zzz_drf/f277w/mosaic_zzz_drf_f277w_manifest.json', 'sha256:' || repeat('eb', 32), 90, 'application/json', 'nircam_mosaic_manifest', 'nircam', 'active', 'zzz_drf', 'f277w', 990102),
  ('osn', 'data', 'data/products/nircam/zzz_drf/f444w/expmap_zzz_drf_f444w.png', 'sha256:' || repeat('e3', 32), 200, 'image/png', 'nircam_expmap_plot', 'nircam', 'revoked', 'zzz_drf', 'f444w', 990101),
  ('osn', 'data', 'data/products/nircam/zzz_drf/f277w/zzz_drf_f277w_thumb.png', 'sha256:' || repeat('e7', 32), 100, 'image/png', 'nircam_mosaic_thumbnail', 'nircam', 'active', 'zzz_drf', 'f277w', 990102),
  ('osn', 'data', 'data/products/nircam/zzz_drf/f277w/zzz_drf_f277w_quicklook.png', 'sha256:' || repeat('e8', 32), 400, 'image/png', 'nircam_mosaic_quicklook', 'nircam', 'active', 'zzz_drf', 'f277w', 990103),
  ('osn', 'data', 'data/products/nircam/zzz_drf/f277w/expmap_zzz_drf_f277w.fits', 'sha256:' || repeat('e9', 32), 700, 'application/fits', 'nircam_expmap', 'nircam', 'active', 'zzz_drf', 'f277w', NULL),
  ('osn', 'data', 'data/products/nircam/zzz_drf_nomosaic/zzz_drf_nomosaic_layout.png', 'sha256:' || repeat('e4', 32), 300, 'image/png', 'nircam_layout', 'nircam', 'active', 'zzz_drf_nomosaic', NULL, 990101);

-- A helper that runs SQL as a principal (claims + SET LOCAL ROLE).
CREATE FUNCTION pg_temp.zzz_dr_as(p_role text, p_uid uuid, p_sql text) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE v text;
BEGIN
  IF p_uid IS NULL THEN
    PERFORM set_config('request.jwt.claims', json_build_object('role', p_role)::text, true);
  ELSE
    PERFORM set_config('request.jwt.claims', json_build_object('sub', p_uid, 'role', p_role)::text, true);
  END IF;
  EXECUTE format('SET LOCAL ROLE %I', p_role);
  EXECUTE p_sql INTO v;
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '', true);
  RETURN v;
EXCEPTION WHEN OTHERS THEN
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '', true);
  RETURN 'ERR: ' || SQLERRM;
END $$;
GRANT EXECUTE ON FUNCTION pg_temp.zzz_dr_as(text, uuid, text) TO authenticated, anon;

-- ---------------------------------------------------------------------------
-- 1. Validation
-- ---------------------------------------------------------------------------
DO $$
DECLARE
  admin uuid := '00000000-0000-0000-0000-0000000000d1';
  nogrant uuid := '00000000-0000-0000-0000-0000000000d3';
  got text;
BEGIN
  got := pg_temp.zzz_dr_as('authenticated', nogrant, $q$SELECT (public.dr_enqueue_freeze('DR-zzz', '["nirspec"]', NULL, true))::text$q$);
  IF got NOT LIKE 'ERR: Access denied%' THEN RAISE EXCEPTION 'non-admin enqueue should be refused, got %', got; END IF;

  got := pg_temp.zzz_dr_as('authenticated', admin, $q$SELECT (public.dr_enqueue_freeze('bad tag!', '["nirspec"]', NULL, true))::text$q$);
  IF got NOT LIKE 'ERR: invalid tag%' THEN RAISE EXCEPTION 'bad tag should be refused, got %', got; END IF;

  got := pg_temp.zzz_dr_as('authenticated', admin, $q$SELECT (public.dr_enqueue_freeze('DR-zzz', '["miri"]', NULL, true))::text$q$);
  IF got NOT LIKE 'ERR: unknown component%' THEN RAISE EXCEPTION 'unknown component should be refused, got %', got; END IF;

  got := pg_temp.zzz_dr_as('authenticated', admin, $q$SELECT (public.dr_enqueue_freeze('DR-zzz', '["nircam/zzz_drf_nomosaic"]', NULL, true))::text$q$);
  IF got NOT LIKE 'ERR: component nircam/zzz_drf_nomosaic: no published nircam mosaics%' THEN RAISE EXCEPTION 'field without mosaics should be refused, got %', got; END IF;

  got := pg_temp.zzz_dr_as('authenticated', admin, $q$SELECT (public.dr_enqueue_freeze('DR-zzz', '["photometry/zzz_drf/nope"]', NULL, true))::text$q$);
  IF got NOT LIKE 'ERR: component photometry/zzz_drf/nope: no photometry rows%' THEN RAISE EXCEPTION 'photometry without rows should be refused, got %', got; END IF;

  got := pg_temp.zzz_dr_as('authenticated', admin, $q$SELECT (public.dr_enqueue_freeze('DR-zzz', '[]', NULL, true))::text$q$);
  IF got NOT LIKE 'ERR: components must be a non-empty%' THEN RAISE EXCEPTION 'empty components should be refused, got %', got; END IF;

  -- photometry rows hang off the frozen objects: no nirspec, no photometry (Codex on #599)
  got := pg_temp.zzz_dr_as('authenticated', admin, $q$SELECT (public.dr_enqueue_freeze('DR-zzz', '["photometry/zzz_drf/ZZZ CAT v1"]', NULL, true))::text$q$);
  IF got NOT LIKE 'ERR: photometry components need the nirspec component%' THEN RAISE EXCEPTION 'photometry-only freeze should be refused, got %', got; END IF;

  -- one scope per release: the catalog and a field never share a release, and
  -- a NIRCam release is exactly one field
  got := pg_temp.zzz_dr_as('authenticated', admin, $q$SELECT (public.dr_enqueue_freeze('DR-zzz', '["nirspec","nircam/zzz_drf"]', NULL, true))::text$q$);
  IF got NOT LIKE 'ERR: a release has one scope%' THEN RAISE EXCEPTION 'a mixed-scope freeze should be refused, got %', got; END IF;
  got := pg_temp.zzz_dr_as('authenticated', admin, format(
    $q$SELECT (public.dr_enqueue_freeze('DR-zzz', '["nircam/zzz_drf","nircam/%s"]', NULL, true))::text$q$,
    (SELECT ni.field FROM mosaics ni WHERE ni.deploy_status = 'published' AND ni.field <> 'zzz_drf' ORDER BY 1 LIMIT 1)));
  IF got NOT LIKE 'ERR: an imaging release covers exactly one field%' THEN RAISE EXCEPTION 'a two-field freeze should be refused, got %', got; END IF;
  got := pg_temp.zzz_dr_as('authenticated', admin, $q$SELECT (public.dr_enqueue_freeze('DR-zzz', '["nirspec"]', NULL, true, 'not a label'))::text$q$);
  IF got NOT LIKE 'ERR: invalid version label%' THEN RAISE EXCEPTION 'a bad version label should be refused, got %', got; END IF;
  IF EXISTS (SELECT 1 FROM dr_releases WHERE tag = 'DR-zzz') THEN RAISE EXCEPTION 'a refused freeze left a release row'; END IF;

  -- interlock: while a release is `freezing`, a deploy cannot begin (CF409)
  INSERT INTO dr_releases (tag, state, components, freeze_started_at) VALUES ('DR-zzz-lock', 'freezing', '["nirspec"]', now());
  got := pg_temp.zzz_dr_as('authenticated', admin, $q$SELECT (public.begin_deploy_scope('observation', 'zzz_dr_obs_priv', NULL, 'zzz-host', false,
                                                                                      (SELECT m.major FROM public.catalog_model_version() m)))::text$q$);
  IF got NOT LIKE 'ERR: deploy_scope_busy: a data-release freeze is running (DR-zzz-lock)%' THEN RAISE EXCEPTION 'deploy should be refused while freezing, got %', got; END IF;
  -- and one freeze at a time: another tag is refused while it is freezing
  got := pg_temp.zzz_dr_as('authenticated', admin, $q$SELECT (public.dr_enqueue_freeze('DR-zzz', '["nirspec"]', NULL, true))::text$q$);
  IF got NOT LIKE 'ERR: another release is freezing (DR-zzz-lock)%' THEN RAISE EXCEPTION 'a second freeze should be refused, got %', got; END IF;
  DELETE FROM dr_releases WHERE tag = 'DR-zzz-lock';
  -- and a lease taken after the enqueue (the pg_cron delay) fails the job cleanly
  INSERT INTO dr_releases (tag, state, components, freeze_started_at) VALUES ('DR-zzz-late', 'freezing', '["nirspec"]', now());
  INSERT INTO deploy_scope_state (scope_type, scope_key, in_progress_since, heartbeat_at, in_progress_host)
  VALUES ('observation', 'zzz_dr_obs_pub', now(), now(), 'zzz-host');
  PERFORM public.dr_freeze_job('DR-zzz-late');
  IF (SELECT state FROM dr_releases WHERE tag = 'DR-zzz-late') <> 'failed'
     OR (SELECT error FROM dr_releases WHERE tag = 'DR-zzz-late') NOT LIKE 'a deploy started after the freeze was enqueued%' THEN
    RAISE EXCEPTION 'late lease should fail the job: %', (SELECT to_jsonb(r) FROM dr_releases r WHERE tag = 'DR-zzz-late');
  END IF;
  DELETE FROM dr_releases WHERE tag = 'DR-zzz-late';
  DELETE FROM deploy_scope_state WHERE scope_key = 'zzz_dr_obs_pub';

  -- a live deploy lease blocks; a stale one does not
  INSERT INTO deploy_scope_state (scope_type, scope_key, in_progress_since, heartbeat_at, in_progress_host)
  VALUES ('observation', 'zzz_dr_obs_pub', now(), now(), 'zzz-host');
  got := pg_temp.zzz_dr_as('authenticated', admin, $q$SELECT (public.dr_enqueue_freeze('DR-zzz', '["nirspec"]', NULL, true))::text$q$);
  IF got NOT LIKE 'ERR: a deploy is in progress%' THEN RAISE EXCEPTION 'live lease should block the freeze, got %', got; END IF;
  UPDATE deploy_scope_state SET in_progress_since = now() - interval '2 days', heartbeat_at = now() - interval '2 days'
   WHERE scope_key = 'zzz_dr_obs_pub';
  IF EXISTS (SELECT 1 FROM deploy_scope_state WHERE scope_key = 'zzz_dr_obs_pub'
              AND COALESCE(heartbeat_at, in_progress_since) >= now() - deploy_lease_ttl()) THEN
    RAISE EXCEPTION 'fixture: lease should be stale now';
  END IF;
  RAISE NOTICE 'OK 1: validation (non-admin, tag, components, lease)';
END $$;

-- ---------------------------------------------------------------------------
-- 2. The freeze (inline, as the admin)
-- ---------------------------------------------------------------------------
DO $$
DECLARE
  admin uuid := '00000000-0000-0000-0000-0000000000d1';
  got text; r dr_releases%ROWTYPE; rf dr_releases%ROWTYPE; n int; n2 int;
  mix int; pub_id int; z_src int; g395m int;
BEGIN
  -- two releases, one per scope: DR-zzz is the catalog with its photometry,
  -- DR-zzz-f the field zzz_drf
  got := pg_temp.zzz_dr_as('authenticated', admin,
    $q$SELECT (public.dr_enqueue_freeze('DR-zzz', '["nirspec","photometry/zzz_drf/ZZZ CAT v1"]', 'rehearsal', true))->>'state'$q$);
  IF got <> 'frozen' THEN RAISE EXCEPTION 'freeze did not land frozen: %', got; END IF;
  got := pg_temp.zzz_dr_as('authenticated', admin,
    $q$SELECT (public.dr_enqueue_freeze('DR-zzz-f', '["nircam/zzz_drf"]', 'field rehearsal', true, 'v9.9'))->>'state'$q$);
  IF got <> 'frozen' THEN RAISE EXCEPTION 'the field freeze did not land frozen: %', got; END IF;
  SELECT * INTO r FROM dr_releases WHERE tag = 'DR-zzz';
  SELECT * INTO rf FROM dr_releases WHERE tag = 'DR-zzz-f';
  IF (r.scope, r.field, r.version_label) IS DISTINCT FROM ('nirspec', NULL::text, NULL::text)
     OR (rf.scope, rf.field, rf.version_label) IS DISTINCT FROM ('imaging', 'zzz_drf', 'v9.9') THEN
    RAISE EXCEPTION 'scope / field / version label wrong: % / %',
      jsonb_build_object('scope', r.scope, 'field', r.field, 'label', r.version_label),
      jsonb_build_object('scope', rf.scope, 'field', rf.field, 'label', rf.version_label);
  END IF;
  -- a field release holds no catalog rows, and the catalog release no mosaics
  IF EXISTS (SELECT 1 FROM dr_spectra WHERE tag = 'DR-zzz-f') OR EXISTS (SELECT 1 FROM dr_objects WHERE tag = 'DR-zzz-f')
     OR EXISTS (SELECT 1 FROM dr_targets WHERE tag = 'DR-zzz-f') OR EXISTS (SELECT 1 FROM dr_line_fits WHERE tag = 'DR-zzz-f')
     OR EXISTS (SELECT 1 FROM dr_catalog_matches WHERE tag = 'DR-zzz-f')
     OR EXISTS (SELECT 1 FROM dr_manifest WHERE tag = 'DR-zzz-f' AND component <> 'nircam/zzz_drf') THEN
    RAISE EXCEPTION 'the field release carries catalog rows';
  END IF;
  IF EXISTS (SELECT 1 FROM dr_mosaics WHERE tag = 'DR-zzz')
     OR EXISTS (SELECT 1 FROM dr_manifest WHERE tag = 'DR-zzz' AND component LIKE 'nircam/%') THEN
    RAISE EXCEPTION 'the catalog release carries NIRCam rows';
  END IF;
  IF (rf.counts->>'manifest')::int <> (SELECT count(*) FROM dr_manifest WHERE tag = 'DR-zzz-f')
     OR (rf.counts->>'spectra')::int <> 0 THEN
    RAISE EXCEPTION 'the field release''s counts do not match its rows: %', rf.counts;
  END IF;
  -- the same version label cannot be given twice within a scope and field
  got := pg_temp.zzz_dr_as('authenticated', admin,
    $q$SELECT (public.dr_enqueue_freeze('DR-zzz-f2', '["nircam/zzz_drf"]', NULL, true, 'v9.9'))->>'state'$q$);
  IF got NOT LIKE 'ERR:%idx_dr_releases_scope_version%' THEN RAISE EXCEPTION 'a repeated version label should be refused, got %', got; END IF;
  IF r.snapshot_xmin IS NULL OR r.frozen_at IS NULL OR r.freeze_duration_ms IS NULL OR r.created_by <> admin OR r.frozen_by <> admin THEN
    RAISE EXCEPTION 'release row incomplete: %', to_jsonb(r);
  END IF;
  IF r.notes <> 'rehearsal' THEN RAISE EXCEPTION 'notes not stored'; END IF;
  IF (SELECT sum(v::int) FROM jsonb_each_text((SELECT t.counts FROM dr_release_totals t WHERE t.tag = 'DR-zzz')->'manifest_by_type') AS t(k, v)) <> ((SELECT t.counts FROM dr_release_totals t WHERE t.tag = 'DR-zzz')->>'manifest')::int THEN
    RAISE EXCEPTION 'manifest_by_type should add up to members: %', (SELECT t.counts FROM dr_release_totals t WHERE t.tag = 'DR-zzz');
  END IF;
  IF (SELECT sum((v->>'files')::int) FROM jsonb_each((SELECT t.counts FROM dr_release_totals t WHERE t.tag = 'DR-zzz')->'by_component') AS t(k, v)) <> ((SELECT t.counts FROM dr_release_totals t WHERE t.tag = 'DR-zzz')->>'manifest')::int
     OR ((SELECT t.counts FROM dr_release_totals t WHERE t.tag = 'DR-zzz')->'by_component'->'nirspec'->>'bytes')::bigint <> (SELECT sum(size_bytes) FROM dr_manifest WHERE tag = 'DR-zzz' AND component = 'nirspec')
     OR ((SELECT t.counts FROM dr_release_totals t WHERE t.tag = 'DR-zzz')->>'nirspec_programs')::int <> (SELECT count(DISTINCT program_slug) FROM dr_spectra WHERE tag = 'DR-zzz') THEN
    RAISE EXCEPTION 'by_component / nirspec_programs disagree with the frozen tables: %', (SELECT t.counts FROM dr_release_totals t WHERE t.tag = 'DR-zzz');
  END IF;
  -- the freeze records the programs public at it, for the release-file rule
  IF (SELECT t.public_programs FROM dr_release_totals t WHERE t.tag = 'DR-zzz') IS DISTINCT FROM dr_public_programs('DR-zzz')
     OR cardinality(dr_public_programs('DR-zzz')) = 0 THEN
    RAISE EXCEPTION 'the freeze did not record its public programs: %', (SELECT t.public_programs FROM dr_release_totals t WHERE t.tag = 'DR-zzz');
  END IF;

  -- the program roster is not stored on the row; dr_program_roster answers
  -- with the programs public at the freeze, the same for every caller
  IF r.counts ? 'programs' THEN RAISE EXCEPTION 'the program roster must not be stored on dr_releases'; END IF;
  -- The row is read whole by every account, the public SQL login and
  -- signed-out visitors once the release is published: its counts are those
  -- of the programs public at the freeze, never a number that covers a
  -- proprietary one (the totals are in dr_release_totals, for admins).
  DECLARE
    pp text[] := public.dr_public_programs('DR-zzz');
    tot jsonb := (SELECT t.counts FROM dr_release_totals t WHERE t.tag = 'DR-zzz');
    k text;
  BEGIN
    IF 'zzz_dr_priv' = ANY (pp) OR NOT ('zzz_dr_pub' = ANY (pp)) THEN RAISE EXCEPTION 'fixture: public programs %', pp; END IF;
    IF (r.counts->>'spectra')::int <> (SELECT count(*) FROM dr_spectra WHERE tag = 'DR-zzz' AND program_slug = ANY (pp))
       OR (r.counts->>'targets')::int <> (SELECT count(*) FROM dr_targets WHERE tag = 'DR-zzz' AND program_slug = ANY (pp))
       OR (r.counts->>'objects')::int <> (SELECT count(*) FROM dr_objects WHERE tag = 'DR-zzz' AND evidence_programs && pp)
       OR (r.counts->>'line_fits')::int <> (SELECT count(*) FROM dr_line_fits WHERE tag = 'DR-zzz' AND program_slug = ANY (pp))
       OR (r.counts->>'manifest')::int <> (SELECT count(*) FROM dr_manifest WHERE tag = 'DR-zzz' AND program_slug = ANY (pp))
       OR (r.counts->'by_component'->'nirspec'->>'files')::int <> (r.counts->>'manifest')::int
       OR (r.counts->'by_component'->'nirspec'->>'bytes')::bigint <> (SELECT sum(size_bytes) FROM dr_manifest WHERE tag = 'DR-zzz' AND program_slug = ANY (pp))
       OR (SELECT sum(v::int) FROM jsonb_each_text(r.counts->'manifest_by_type') AS t(k, v)) <> (r.counts->>'manifest')::int
       OR (r.counts->>'nirspec_programs')::int <> cardinality(pp)
       OR (r.counts->>'nirspec_fields')::int <> (SELECT count(DISTINCT t.field) FROM dr_spectra sp JOIN dr_targets t ON t.tag = sp.tag AND t.target_name = sp.target_name
                                                 WHERE sp.tag = 'DR-zzz' AND sp.program_slug = ANY (pp))
       -- `fields` too: every frozen field minus nirspec_fields would count the proprietary-only fields
       OR (r.counts->>'fields')::int <> (r.counts->>'nirspec_fields')::int
       OR (r.counts->'public'->>'spectra')::int <> (r.counts->>'spectra')::int
       OR (r.counts->'public'->>'objects')::int <> (r.counts->>'objects')::int
       OR (r.counts->'public'->>'programs')::int <> (r.counts->>'nirspec_programs')::int THEN
      RAISE EXCEPTION 'the row''s counts are not those of the public programs: %', r.counts;
    END IF;
    -- the fixture's private program makes every total larger, so a row that
    -- carried a total would show here
    FOREACH k IN ARRAY ARRAY['spectra', 'targets', 'objects', 'manifest', 'nirspec_programs', 'nirspec_fields'] LOOP
      IF (tot->>k)::int <= (r.counts->>k)::int THEN
        RAISE EXCEPTION 'fixture: total % (%) is not above the public number (%)', k, tot->>k, r.counts->>k;
      END IF;
    END LOOP;
    IF r.counts ?| ARRAY['frozen_programs', 'frozen_observations', 'shutters', 'redshift_auto_mismatch']
       OR NOT (tot ?& ARRAY['frozen_programs', 'frozen_observations', 'shutters', 'redshift_auto_mismatch']) THEN
      RAISE EXCEPTION 'frozen-row diagnostics belong to the totals, not the row: %', r.counts;
    END IF;
    -- the field release has nothing proprietary: its row carries its totals
    IF rf.counts IS DISTINCT FROM (SELECT t.counts FROM dr_release_totals t WHERE t.tag = 'DR-zzz-f') THEN
      RAISE EXCEPTION 'a field release''s counts should be its totals';
    END IF;
    -- the totals are for admins alone
    IF pg_temp.zzz_dr_as('authenticated', '00000000-0000-0000-0000-0000000000d3'::uuid, 'SELECT count(*)::text FROM dr_release_totals') <> '0'
       OR pg_temp.zzz_dr_as('anon', NULL, 'SELECT count(*)::text FROM dr_release_totals') NOT LIKE 'ERR%'
       OR pg_temp.zzz_dr_as('authenticated', admin, $q$SELECT count(*)::text FROM dr_release_totals WHERE tag IN ('DR-zzz', 'DR-zzz-f')$q$) <> '2'
       OR has_table_privilege('campfire_reader', 'public.dr_release_totals', 'SELECT') THEN
      RAISE EXCEPTION 'dr_release_totals is readable by a non-admin';
    END IF;
  END;
  IF NOT (public.dr_program_roster('DR-zzz') ? 'zzz_dr_pub')
     OR public.dr_program_roster('DR-zzz') ? 'zzz_dr_priv'
     OR EXISTS (SELECT 1 FROM jsonb_each(public.dr_program_roster('DR-zzz')) AS e(slug, v)
                WHERE NOT (v->>'is_public')::boolean) THEN
    RAISE EXCEPTION 'the roster should hold the public programs only: %', public.dr_program_roster('DR-zzz');
  END IF;
  IF (SELECT count(*) FROM jsonb_object_keys(public.dr_program_roster('DR-zzz')))
       <> cardinality(public.dr_public_programs('DR-zzz')) THEN
    RAISE EXCEPTION 'roster size disagrees with the public programs';
  END IF;
  IF (public.dr_program_roster('DR-zzz')->'zzz_dr_pub'->>'spectra')::int
       <> (SELECT count(*) FROM dr_spectra WHERE tag = 'DR-zzz' AND program_slug = 'zzz_dr_pub')
     OR jsonb_array_length(public.dr_program_roster('DR-zzz')->'zzz_dr_pub'->'cfpipe_versions')
       <> (SELECT count(DISTINCT cfpipe_version) FROM dr_spectra WHERE tag = 'DR-zzz' AND program_slug = 'zzz_dr_pub' AND cfpipe_version IS NOT NULL)
     OR jsonb_array_length(public.dr_program_roster('DR-zzz')->'zzz_dr_pub'->'crds_contexts')
       <> (SELECT count(DISTINCT crds_context) FROM dr_spectra WHERE tag = 'DR-zzz' AND program_slug = 'zzz_dr_pub' AND crds_context IS NOT NULL) THEN
    RAISE EXCEPTION 'roster entries disagree with the frozen tables: %', public.dr_program_roster('DR-zzz');
  END IF;
  IF has_function_privilege('authenticated', 'public.dr_program_roster(text)', 'EXECUTE')
     OR has_function_privilege('anon', 'public.dr_program_roster(text)', 'EXECUTE')
     OR NOT has_function_privilege('service_role', 'public.dr_program_roster(text)', 'EXECUTE') THEN
    RAISE EXCEPTION 'dr_program_roster must be executable by service_role only';
  END IF;

  -- spectra: the 5 published ones of active objects + the inactive object's
  -- published spectrum is NOT frozen (its object is inactive -> object_id NULL
  -- but the spectrum itself is published: it IS frozen, with object_id NULL).
  SELECT count(*) INTO n FROM dr_spectra WHERE tag = 'DR-zzz' AND fits_path LIKE '/tmp/zzz_dr_%';
  IF n <> 6 THEN RAISE EXCEPTION 'expected 6 frozen spectra (published only), got %', n; END IF;
  IF EXISTS (SELECT 1 FROM dr_spectra WHERE tag = 'DR-zzz' AND fits_path IN ('/tmp/zzz_dr_pub_g395m_spec.fits', '/tmp/zzz_dr_draft_prism_spec.fits')) THEN
    RAISE EXCEPTION 'revoked / draft spectrum frozen';
  END IF;
  -- every frozen spectrum has its frozen target (the live join path), and
  -- the inactive object's target points at an object that is NOT frozen
  IF EXISTS (SELECT 1 FROM dr_spectra d WHERE d.tag = 'DR-zzz' AND d.fits_path LIKE '/tmp/zzz_dr_%'
             AND NOT EXISTS (SELECT 1 FROM dr_targets t WHERE t.tag = d.tag AND t.target_name = d.target_name)) THEN
    RAISE EXCEPTION 'a frozen spectrum has no frozen target';
  END IF;
  SELECT count(*) INTO n FROM dr_targets WHERE tag = 'DR-zzz' AND target_name LIKE 'zzz-dr-t-%';
  IF n <> 5 THEN RAISE EXCEPTION 'expected 5 frozen targets (those with a published spectrum), got %', n; END IF;
  IF EXISTS (SELECT 1 FROM dr_targets d JOIN targets t ON t.target_id = d.target_id WHERE d.tag = 'DR-zzz' AND to_jsonb(d) - 'tag' <> to_jsonb(t)) THEN
    RAISE EXCEPTION 'a frozen target differs from its live row: %',
      (SELECT to_jsonb(d) - 'tag' FROM dr_targets d JOIN targets t ON t.target_id = d.target_id WHERE d.tag = 'DR-zzz' AND to_jsonb(d) - 'tag' <> to_jsonb(t) LIMIT 1);
  END IF;
  SELECT t.object_id INTO n FROM dr_targets t WHERE t.tag = 'DR-zzz' AND t.target_name = 'zzz-dr-t-inact';
  IF n IS NULL OR EXISTS (SELECT 1 FROM dr_objects o WHERE o.tag = 'DR-zzz' AND o.object_id = n) THEN
    RAISE EXCEPTION 'the inactive object must not be frozen (target object_id %)', n;
  END IF;
  IF (SELECT t.field FROM dr_targets t WHERE t.tag = 'DR-zzz' AND t.target_name = 'zzz-dr-t-inact') IS DISTINCT FROM 'zzz_drf' THEN
    RAISE EXCEPTION 'objectless spectrum lost its target field';
  END IF;
  -- the frozen spectrum is the live row, verbatim (every live column)
  IF EXISTS (SELECT 1 FROM dr_spectra d JOIN spectra s ON s.spectrum_id = d.spectrum_id
             WHERE d.tag = 'DR-zzz' AND d.fits_path LIKE '/tmp/zzz_dr_%' AND to_jsonb(d) - 'tag' <> to_jsonb(s)) THEN
    RAISE EXCEPTION 'a frozen spectrum differs from its live row: %',
      (SELECT to_jsonb(d) - 'tag' FROM dr_spectra d JOIN spectra s ON s.spectrum_id = d.spectrum_id
       WHERE d.tag = 'DR-zzz' AND d.fits_path LIKE '/tmp/zzz_dr_%' AND to_jsonb(d) - 'tag' <> to_jsonb(s) LIMIT 1);
  END IF;

  -- objects: PUB, MIX, PRIV; not DRAFTONLY, not INACTIVE
  SELECT count(*) INTO n FROM dr_objects WHERE tag = 'DR-zzz' AND object_name LIKE 'ZZZ-DR-%';
  IF n <> 3 THEN RAISE EXCEPTION 'expected 3 frozen objects, got %', n; END IF;
  IF EXISTS (SELECT 1 FROM dr_objects WHERE tag = 'DR-zzz' AND object_name IN ('ZZZ-DR-DRAFTONLY', 'ZZZ-DR-INACTIVE')) THEN
    RAISE EXCEPTION 'draft-only or inactive object frozen';
  END IF;
  SELECT o.object_id INTO mix FROM objects o WHERE o.object_name = 'ZZZ-DR-MIX';
  IF (SELECT evidence_programs FROM dr_objects WHERE tag = 'DR-zzz' AND object_id = mix) <> ARRAY['zzz_dr_priv', 'zzz_dr_pub'] THEN
    RAISE EXCEPTION 'MIX evidence_programs wrong: %', (SELECT evidence_programs FROM dr_objects WHERE tag = 'DR-zzz' AND object_id = mix);
  END IF;
  SELECT s.spectrum_id INTO g395m FROM spectra s WHERE s.fits_path = '/tmp/zzz_dr_mixq_g395m_spec.fits';
  SELECT redshift_auto_spectrum_id INTO z_src FROM dr_objects WHERE tag = 'DR-zzz' AND object_id = mix;
  IF z_src IS DISTINCT FROM g395m THEN RAISE EXCEPTION 'MIX redshift_auto_spectrum_id should be the live one, its G395M (%), got %', g395m, z_src; END IF;
  IF (SELECT redshift_quality FROM dr_objects WHERE tag = 'DR-zzz' AND object_id = mix) <> 3
     OR (SELECT redshift FROM dr_objects WHERE tag = 'DR-zzz' AND object_id = mix) <> 2.5 THEN
    RAISE EXCEPTION 'MIX inspection state not frozen';
  END IF;
  -- the frozen object is the live row VERBATIM (P6b): aggregates, programs,
  -- photo-z fields, review flags and the auto redshift are the live values
  -- (PUB's live row counts its revoked member, and its automatic redshift
  -- rests on it: recorded, not corrected)
  IF EXISTS (SELECT 1 FROM dr_objects d JOIN objects o ON o.object_id = d.object_id
             WHERE d.tag = 'DR-zzz' AND to_jsonb(d) - 'tag' - 'evidence_programs' <> to_jsonb(o)) THEN
    RAISE EXCEPTION 'a frozen object differs from its live row: %',
      (SELECT to_jsonb(d) - 'tag' FROM dr_objects d JOIN objects o ON o.object_id = d.object_id
       WHERE d.tag = 'DR-zzz' AND to_jsonb(d) - 'tag' - 'evidence_programs' <> to_jsonb(o) LIMIT 1);
  END IF;
  SELECT o.object_id INTO pub_id FROM objects o WHERE o.object_name = 'ZZZ-DR-PUB';
  IF (SELECT (n_spectra, gratings) FROM dr_objects WHERE tag = 'DR-zzz' AND object_id = pub_id)
     IS DISTINCT FROM (SELECT (n_spectra, gratings) FROM objects WHERE object_id = pub_id) THEN
    RAISE EXCEPTION 'PUB frozen aggregates are not the live ones';
  END IF;
  -- an automatic redshift that does not rest on a frozen spectrum of the
  -- object is counted: PUB's (its spectrum is revoked), not MIX's
  IF ((SELECT t.counts FROM dr_release_totals t WHERE t.tag = 'DR-zzz')->>'redshift_auto_mismatch')::int <> 1
     OR 1 <> (
       SELECT count(*) FROM dr_objects d WHERE d.tag = 'DR-zzz' AND d.redshift_auto IS NOT NULL
         AND NOT EXISTS (SELECT 1 FROM dr_spectra s JOIN dr_targets t ON t.tag = s.tag AND t.target_name = s.target_name
                         WHERE s.tag = d.tag AND s.spectrum_id = d.redshift_auto_spectrum_id AND t.object_id = d.object_id
                           AND s.redshift_auto = d.redshift_auto)) THEN
    RAISE EXCEPTION 'redshift_auto_mismatch count wrong: %', (SELECT t.counts FROM dr_release_totals t WHERE t.tag = 'DR-zzz')->>'redshift_auto_mismatch';
  END IF;

  -- line fits: PUB fresh, MIX stale both ways, revoked spectrum's fit absent
  SELECT count(*) INTO n FROM dr_line_fits WHERE tag = 'DR-zzz' AND spectrum_id IN (SELECT spectrum_id FROM spectra WHERE target_name LIKE 'zzz-dr-t-%');
  IF n <> 2 THEN RAISE EXCEPTION 'expected 2 frozen line fits, got %', n; END IF;
  IF (SELECT stale_redshift OR stale_spectrum FROM dr_line_fits WHERE tag = 'DR-zzz' AND spectrum_id IN (SELECT spectrum_id FROM spectra WHERE target_name = 'zzz-dr-t-pub')) THEN
    RAISE EXCEPTION 'PUB line fit should be fresh';
  END IF;
  IF NOT (SELECT stale_redshift AND stale_spectrum FROM dr_line_fits WHERE tag = 'DR-zzz' AND spectrum_id IN (SELECT spectrum_id FROM spectra WHERE target_name = 'zzz-dr-t-mixp')) THEN
    RAISE EXCEPTION 'MIX line fit should be stale on both axes';
  END IF;
  -- the frozen fit carries its spectrum's program: the stale copy planted
  -- above cannot survive the trigger (#730); the EXPORT also partitions by
  -- the spectrum's program (Codex on #599), which still covers releases
  -- frozen before the trigger existed
  IF (SELECT program_slug FROM dr_line_fits WHERE tag = 'DR-zzz' AND spectrum_id IN (SELECT spectrum_id FROM spectra WHERE target_name = 'zzz-dr-t-pub')) <> 'zzz_dr_pub' THEN
    RAISE EXCEPTION 'frozen line fit should carry its spectrum program';
  END IF;
  got := pg_temp.zzz_dr_as('authenticated', admin,
    $q$SELECT string_agg(r.row_json->>'program_slug', ',') FROM public.dr_export_rows('DR-zzz', 'line_fits', 'public', NULL, 10000) r
       WHERE r.row_json->>'target_name' LIKE 'zzz-dr-t-%'$q$);
  IF got <> 'zzz_dr_pub,zzz_dr_pub' THEN RAISE EXCEPTION 'exported fits should carry their spectrum program, got %', got; END IF;
  -- the frozen fit is the live row verbatim (minus the in-snapshot stale_spectrum;
  -- stale_redshift is a live column since phase 2a and is copied like the rest)
  IF EXISTS (SELECT 1 FROM dr_line_fits d JOIN line_fits f ON f.spectrum_id = d.spectrum_id
             WHERE d.tag = 'DR-zzz' AND to_jsonb(d) - 'tag' - 'stale_spectrum' <> to_jsonb(f)) THEN
    RAISE EXCEPTION 'a frozen line fit differs from its live row';
  END IF;
  -- the unnested lines follow their fits (the fixture's fits have none; the
  -- seed's rows are frozen too, since DR-zzz spans the whole catalog) and are
  -- the live rows verbatim
  IF (SELECT count(*) FROM dr_lines WHERE tag = 'DR-zzz')
     <> (SELECT count(*) FROM lines l JOIN dr_line_fits f ON f.tag = 'DR-zzz' AND f.spectrum_id = l.spectrum_id) THEN
    RAISE EXCEPTION 'frozen lines do not match the frozen fits';
  END IF;
  IF (SELECT count(*) FROM dr_lines WHERE tag = 'DR-zzz') = 0 THEN
    RAISE EXCEPTION 'fixture: expected the seed''s lines to be frozen under DR-zzz';
  END IF;
  IF EXISTS (SELECT 1 FROM dr_lines d JOIN lines l ON l.spectrum_id = d.spectrum_id AND l.line = d.line
             WHERE d.tag = 'DR-zzz' AND to_jsonb(d) - 'tag' <> to_jsonb(l)) THEN
    RAISE EXCEPTION 'a frozen line row differs from its live row';
  END IF;

  -- photometry: the SELECTED catalog's row of MIX only (verbatim), its bands
  -- with it; the object row keeps its live photo-z fields
  SELECT count(*) INTO n FROM dr_catalog_matches WHERE tag = 'DR-zzz' AND catalog_name = 'ZZZ CAT v1';
  IF n <> 1 OR (SELECT object_id FROM dr_catalog_matches WHERE tag = 'DR-zzz' AND catalog_name = 'ZZZ CAT v1') <> mix
     OR EXISTS (SELECT 1 FROM dr_catalog_matches WHERE tag = 'DR-zzz' AND catalog_name <> 'ZZZ CAT v1' AND field = 'zzz_drf') THEN
    RAISE EXCEPTION 'photometry freeze wrong (n=%)', n;
  END IF;
  IF EXISTS (SELECT 1 FROM dr_catalog_matches d JOIN catalog_matches p ON p.match_id = d.match_id
             WHERE d.tag = 'DR-zzz' AND d.catalog_name = 'ZZZ CAT v1' AND to_jsonb(d) - 'tag' <> to_jsonb(p)) THEN
    RAISE EXCEPTION 'frozen photometry row differs from live';
  END IF;
  SELECT count(*) INTO n FROM dr_photometry b WHERE b.tag = 'DR-zzz'
     AND b.match_id IN (SELECT match_id FROM dr_catalog_matches WHERE tag = 'DR-zzz');
  IF n <> 2 OR n <> (SELECT count(*) FROM photometry b WHERE b.match_id IN (SELECT match_id FROM dr_catalog_matches WHERE tag = 'DR-zzz')) THEN
    RAISE EXCEPTION 'frozen bands do not match the frozen photometry rows (n=%)', n;
  END IF;
  -- verbatim, including the generated snr / mag values
  IF EXISTS (SELECT 1 FROM dr_photometry d JOIN photometry b ON b.match_id = d.match_id AND b.band = d.band
             WHERE d.tag = 'DR-zzz' AND to_jsonb(d) - 'tag' <> to_jsonb(b)) THEN
    RAISE EXCEPTION 'a frozen band row differs from its live row';
  END IF;
  IF (SELECT (d.photo_z, d.has_photometry) FROM dr_objects d WHERE d.tag = 'DR-zzz' AND d.object_id = mix)
       IS DISTINCT FROM (9.9::double precision, true) THEN
    RAISE EXCEPTION 'frozen object photo-z fields are not the live ones';
  END IF;

  -- NIRCam: the published mosaics' rows, the field row, the filter options
  SELECT count(*) INTO n FROM dr_mosaics WHERE tag = 'DR-zzz-f' AND field = 'zzz_drf';
  IF n <> 2 OR EXISTS (SELECT 1 FROM dr_mosaics WHERE tag = 'DR-zzz-f' AND deploy_status <> 'published') THEN
    RAISE EXCEPTION 'expected the 2 published mosaic rows, got %', n;
  END IF;
  IF EXISTS (SELECT 1 FROM dr_mosaics d JOIN mosaics ni ON ni.mosaic_id = d.mosaic_id WHERE d.tag = 'DR-zzz-f' AND to_jsonb(d) - 'tag' <> to_jsonb(ni)) THEN
    RAISE EXCEPTION 'frozen mosaic row differs from live';
  END IF;
  -- the catalog release freezes the fields of its frozen targets (the
  -- NIRSpec-only one included); the field release freezes its own field only
  IF NOT EXISTS (SELECT 1 FROM dr_fields WHERE tag = 'DR-zzz' AND field = 'zzz_drf')
     OR NOT EXISTS (SELECT 1 FROM dr_fields WHERE tag = 'DR-zzz' AND field = 'zzz_drf_nomosaic') THEN
    RAISE EXCEPTION 'field rows wrong: %', (SELECT array_agg(field) FROM dr_fields WHERE tag = 'DR-zzz' AND field LIKE 'zzz_%');
  END IF;
  IF (SELECT array_agg(field ORDER BY field) FROM dr_fields WHERE tag = 'DR-zzz-f') IS DISTINCT FROM ARRAY['zzz_drf'] THEN
    RAISE EXCEPTION 'the field release should freeze its own field row only: %', (SELECT array_agg(field) FROM dr_fields WHERE tag = 'DR-zzz-f');
  END IF;
  IF EXISTS (SELECT 1 FROM dr_fields d JOIN fields f ON f.field = d.field WHERE d.tag IN ('DR-zzz', 'DR-zzz-f') AND to_jsonb(d) - 'tag' <> to_jsonb(f)) THEN
    RAISE EXCEPTION 'frozen field row differs from live';
  END IF;
  -- the program and observation records and the slit apertures the release
  -- was frozen with: those of the frozen spectra and their targets, verbatim;
  -- nothing for a field release
  IF (SELECT array_agg(program_slug ORDER BY program_slug) FROM dr_programs WHERE tag = 'DR-zzz' AND program_slug LIKE 'zzz\_dr\_%') IS DISTINCT FROM ARRAY['zzz_dr_priv', 'zzz_dr_pub']
     OR (SELECT array_agg(observation ORDER BY observation) FROM dr_observations WHERE tag = 'DR-zzz' AND observation LIKE 'zzz\_dr\_%') IS DISTINCT FROM ARRAY['zzz_dr_obs_priv', 'zzz_dr_obs_pub']
     OR EXISTS (SELECT 1 FROM dr_programs d JOIN programs g ON g.program_slug = d.program_slug WHERE d.tag = 'DR-zzz' AND to_jsonb(d) - 'tag' <> to_jsonb(g))
     OR EXISTS (SELECT 1 FROM dr_observations d JOIN observations ob ON ob.observation = d.observation WHERE d.tag = 'DR-zzz' AND to_jsonb(d) - 'tag' <> to_jsonb(ob)) THEN
    RAISE EXCEPTION 'frozen programs or observations wrong: % / %',
      (SELECT array_agg(program_slug) FROM dr_programs WHERE tag = 'DR-zzz'), (SELECT array_agg(observation) FROM dr_observations WHERE tag = 'DR-zzz');
  END IF;
  -- the published target's shutter, not the draft-only target's
  IF (SELECT array_agg(target_name ORDER BY target_name) FROM dr_shutters WHERE tag = 'DR-zzz' AND target_name LIKE 'zzz-dr-t-%') IS DISTINCT FROM ARRAY['zzz-dr-t-pub']
     OR EXISTS (SELECT 1 FROM dr_shutters d JOIN shutters sh ON sh.shutter_id = d.shutter_id WHERE d.tag = 'DR-zzz' AND to_jsonb(d) - 'tag' <> to_jsonb(sh)) THEN
    RAISE EXCEPTION 'frozen shutters wrong: %', (SELECT array_agg(target_name) FROM dr_shutters WHERE tag = 'DR-zzz');
  END IF;
  IF EXISTS (SELECT 1 FROM dr_programs WHERE tag = 'DR-zzz-f') OR EXISTS (SELECT 1 FROM dr_observations WHERE tag = 'DR-zzz-f')
     OR EXISTS (SELECT 1 FROM dr_shutters WHERE tag = 'DR-zzz-f') THEN
    RAISE EXCEPTION 'a field release froze program, observation or shutter rows';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM dr_filter_options o WHERE o.tag = 'DR-zzz'
                   AND o.fields @> ARRAY['zzz_drf', 'zzz_drf_nomosaic']
                   AND o.gratings @> ARRAY['G140M', 'G395M', 'PRISM']
                   AND o.observations @> ARRAY['zzz_dr_obs_priv', 'zzz_dr_obs_pub']
                   -- the draft-only target's observation is pub too, so it stays; sorted, distinct
                   AND o.fields = (SELECT array_agg(DISTINCT t.field ORDER BY t.field) FROM dr_targets t WHERE t.tag = 'DR-zzz' AND t.has_published_spectrum)) THEN
    RAISE EXCEPTION 'filter options wrong: %', (SELECT to_jsonb(o) FROM dr_filter_options o WHERE tag = 'DR-zzz');
  END IF;

  -- members: 6 spectra x 5 products (zfit + lines via the key rule); the 2
  -- mosaics and the field products are the field release's
  SELECT count(*) INTO n FROM dr_manifest WHERE tag = 'DR-zzz' AND component = 'nirspec' AND storage_key LIKE 'data/products/nirspec/zzz_dr_%';
  IF n <> 30 THEN RAISE EXCEPTION 'expected 30 nirspec members, got %', n; END IF;
  SELECT count(*) INTO n FROM dr_manifest WHERE tag = 'DR-zzz' AND product_type IN ('zfit', 'nirspec_lines_json') AND spectrum_name IS NULL;
  IF n <> 0 THEN RAISE EXCEPTION 'key-derived sidecar members should carry the spectrum_name'; END IF;
  IF EXISTS (SELECT 1 FROM dr_manifest WHERE tag = 'DR-zzz' AND storage_key LIKE '%/old_%') THEN
    RAISE EXCEPTION 'superseded registry row became a member';
  END IF;
  -- every member is an OSN data-bucket row; the R2 twin never wins
  IF EXISTS (SELECT 1 FROM dr_manifest WHERE tag = 'DR-zzz' AND (backend <> 'osn' OR bucket <> 'data' OR content_hash LIKE 'etag:%')) THEN
    RAISE EXCEPTION 'a non-OSN registry row became a member';
  END IF;
  IF EXISTS (SELECT 1 FROM dr_manifest m JOIN spectra s ON s.spectrum_name = m.spectrum_name WHERE m.tag = 'DR-zzz' AND s.deploy_status <> 'published') THEN
    RAISE EXCEPTION 'member of an unpublished spectrum';
  END IF;
  SELECT count(*) INTO n FROM dr_manifest WHERE tag = 'DR-zzz-f' AND component = 'nircam/zzz_drf' AND product_type = 'nircam_mosaic';
  IF n <> 2 THEN RAISE EXCEPTION 'expected 2 mosaic members (published only), got %', n; END IF;
  -- field products (P6b-3): the active expmap + layout, keyed by field, no
  -- program, pending like the mosaics; the revoked render and the other
  -- field's layout are not members
  SELECT count(*) INTO n FROM dr_manifest WHERE tag = 'DR-zzz-f' AND component = 'nircam/zzz_drf'
    AND product_type IN ('nircam_expmap', 'nircam_layout', 'nircam_mosaic_thumbnail', 'nircam_mosaic_quicklook')
    AND program_slug IS NULL AND field = 'zzz_drf' AND spectrum_name IS NULL AND (storage_key LIKE '%f444w%' OR storage_key LIKE '%zzz_drf_layout.png');
  IF n <> 4 THEN RAISE EXCEPTION 'expected the published deployment''s expmap, layout, thumbnail and quick-look as members, got %', n; END IF;
  -- the mosaic manifest and the alignment catalog of the published deployment
  SELECT count(*) INTO n FROM dr_manifest WHERE tag = 'DR-zzz-f' AND component = 'nircam/zzz_drf'
    AND product_type IN ('nircam_mosaic_manifest', 'nircam_align_catalog')
    AND program_slug IS NULL AND field = 'zzz_drf' AND byte_state = 'pending'
    AND (storage_key LIKE '%mosaic_zzz_drf_f444w_manifest.json' OR storage_key LIKE '%astrom_cat_gaia_zzz.fits');
  IF n <> 2 THEN RAISE EXCEPTION 'expected the mosaic manifest and the alignment catalog as members, got %', n; END IF;
  SELECT count(*) INTO n FROM dr_manifest WHERE tag = 'DR-zzz-f' AND component = 'nircam/zzz_drf' AND product_type <> 'nircam_mosaic';
  IF n <> 6 THEN RAISE EXCEPTION 'field products of a draft / revoked / missing deployment, revoked rows or another field became members (% field products)', n; END IF;
  IF EXISTS (SELECT 1 FROM dr_manifest WHERE tag = 'DR-zzz-f' AND (storage_key LIKE '%expmap_zzz_drf_f444w.png' OR storage_key LIKE '%zzz_drf_nomosaic_layout.png'
             OR storage_key LIKE '%f277w%')) THEN
    RAISE EXCEPTION 'a revoked, draft-deployment, revoked-deployment, undeployed or out-of-release field product became a member';
  END IF;
  IF (rf.counts->'by_component'->'nircam/zzz_drf'->>'files')::int <> 8
     OR (rf.counts->'by_component'->'nircam/zzz_drf'->>'mosaics')::int <> 2
     OR ((SELECT t.counts FROM dr_release_totals t WHERE t.tag = 'DR-zzz')->'by_component'->'nirspec') ? 'mosaics' THEN
    RAISE EXCEPTION 'by_component should count 8 files and 2 mosaics for the field, and no mosaics key off nircam: %', (SELECT t.counts FROM dr_release_totals t WHERE t.tag = 'DR-zzz')->'by_component';
  END IF;
  -- P(z) sidecars are key-only products the layout cannot archive: never members (D-P4-5)
  SELECT count(*) INTO n FROM dr_manifest WHERE tag = 'DR-zzz' AND component LIKE 'photometry/%';
  IF n <> 0 THEN RAISE EXCEPTION 'P(z) sidecars must not be members, got %', n; END IF;
  IF EXISTS (SELECT 1 FROM dr_manifest WHERE tag IN ('DR-zzz', 'DR-zzz-f') AND byte_state <> 'pending') THEN
    RAISE EXCEPTION 'members should start pending';
  END IF;

  -- counts + event
  IF ((SELECT t.counts FROM dr_release_totals t WHERE t.tag = 'DR-zzz')->>'manifest')::int <> (SELECT count(*) FROM dr_manifest WHERE tag = 'DR-zzz')
     OR ((SELECT t.counts FROM dr_release_totals t WHERE t.tag = 'DR-zzz')->>'spectra')::int <> (SELECT count(*) FROM dr_spectra WHERE tag = 'DR-zzz') THEN
    RAISE EXCEPTION 'counts do not match the rows: %', (SELECT t.counts FROM dr_release_totals t WHERE t.tag = 'DR-zzz');
  END IF;
  SELECT count(*) INTO n FROM deploy_events WHERE action = 'freeze' AND metadata->>'dr_tag' IN ('DR-zzz', 'DR-zzz-f');
  IF n <> 2 THEN RAISE EXCEPTION 'expected one freeze event per release, got %', n; END IF;

  -- readiness lists it
  got := pg_temp.zzz_dr_as('authenticated', admin, $q$SELECT (SELECT r->>'state' FROM jsonb_array_elements(public.dr_readiness()->'releases') r WHERE r->>'tag' = 'DR-zzz')$q$);
  IF got <> 'frozen' THEN RAISE EXCEPTION 'dr_readiness should list the release, got %', got; END IF;
  RAISE NOTICE 'OK 2: freeze contents';
END $$;

-- ---------------------------------------------------------------------------
-- 3. Idempotence and failure
-- ---------------------------------------------------------------------------
DO $$
DECLARE
  admin uuid := '00000000-0000-0000-0000-0000000000d1';
  got text; before jsonb; after jsonb; n int;
BEGIN
  SELECT counts INTO before FROM dr_releases WHERE tag = 'DR-zzz';
  got := pg_temp.zzz_dr_as('authenticated', admin,
    $q$SELECT (public.dr_enqueue_freeze('DR-zzz', '["nirspec","photometry/zzz_drf/ZZZ CAT v1"]', NULL, true))->>'state'$q$);
  IF got <> 'frozen' THEN RAISE EXCEPTION 're-freeze failed: %', got; END IF;
  SELECT counts INTO after FROM dr_releases WHERE tag = 'DR-zzz';
  IF before <> after THEN RAISE EXCEPTION 're-freeze changed the counts: % -> %', before, after; END IF;
  SELECT count(*) INTO n FROM dr_manifest WHERE tag = 'DR-zzz';
  IF n <> (SELECT (t.counts->>'manifest')::int FROM dr_release_totals t WHERE t.tag = 'DR-zzz') THEN RAISE EXCEPTION 're-freeze left duplicates'; END IF;

  -- a failing freeze: make the parse step raise by pointing the row at a
  -- component that no longer validates, then run the job directly.
  UPDATE dr_releases SET state = 'freezing', components = '["nircam/zzz_drf_nomosaic"]' WHERE tag = 'DR-zzz';
  PERFORM public.dr_freeze_job('DR-zzz');
  IF (SELECT state FROM dr_releases WHERE tag = 'DR-zzz') <> 'failed'
     OR (SELECT error FROM dr_releases WHERE tag = 'DR-zzz') NOT LIKE '%no published nircam mosaics%' THEN
    RAISE EXCEPTION 'failed freeze not recorded: %', (SELECT to_jsonb(r) FROM dr_releases r WHERE tag = 'DR-zzz');
  END IF;
  -- the rows of the failed attempt are gone (the statement never ran) and a
  -- good attempt from the failed state succeeds again
  got := pg_temp.zzz_dr_as('authenticated', admin,
    $q$SELECT (public.dr_enqueue_freeze('DR-zzz', '["nirspec","photometry/zzz_drf/ZZZ CAT v1"]', NULL, true))->>'state'$q$);
  IF got <> 'frozen' THEN RAISE EXCEPTION 'freeze after failure did not succeed: %', got; END IF;
  IF (SELECT error FROM dr_releases WHERE tag = 'DR-zzz') IS NOT NULL THEN RAISE EXCEPTION 'error not cleared'; END IF;

  -- an object with a public spectrum that needs review fails the freeze (a
  -- release publishes the redshift as it stands; it is inspected again first)
  SELECT o.object_id INTO n FROM objects o
  WHERE o.is_active AND NOT o.needs_review
    AND EXISTS (SELECT 1 FROM targets t JOIN spectra sp ON sp.target_name = t.target_name
                WHERE t.object_id = o.object_id AND sp.deploy_status = 'published' AND sp.is_public)
  ORDER BY o.object_id LIMIT 1;
  IF n IS NULL THEN RAISE EXCEPTION 'fixture: no object with a public published spectrum'; END IF;
  ALTER TABLE objects DISABLE TRIGGER USER;
  UPDATE objects SET needs_review = true WHERE object_id = n;
  ALTER TABLE objects ENABLE TRIGGER USER;
  UPDATE dr_releases SET state = 'freezing' WHERE tag = 'DR-zzz';
  PERFORM public.dr_freeze_job('DR-zzz');
  IF (SELECT state FROM dr_releases WHERE tag = 'DR-zzz') <> 'failed'
     OR (SELECT error FROM dr_releases WHERE tag = 'DR-zzz') NOT LIKE '1 object(s) with a public spectrum need review%' THEN
    RAISE EXCEPTION 'a freeze with a needs-review public object must fail: %', (SELECT to_jsonb(r) FROM dr_releases r WHERE tag = 'DR-zzz');
  END IF;
  ALTER TABLE objects DISABLE TRIGGER USER;
  UPDATE objects SET needs_review = false WHERE object_id = n;
  ALTER TABLE objects ENABLE TRIGGER USER;
  got := pg_temp.zzz_dr_as('authenticated', admin,
    $q$SELECT (public.dr_enqueue_freeze('DR-zzz', '["nirspec","photometry/zzz_drf/ZZZ CAT v1"]', NULL, true))->>'state'$q$);
  IF got <> 'frozen' THEN RAISE EXCEPTION 'freeze after the review did not succeed: %', got; END IF;

  -- the job does nothing (and does not raise: the cron job must still get
  -- unscheduled by the commit) on a tag that is not freezing
  PERFORM public.dr_freeze_job('DR-zzz');
  IF (SELECT state FROM dr_releases WHERE tag = 'DR-zzz') <> 'frozen' THEN
    RAISE EXCEPTION 'dr_freeze_job on a frozen tag should leave it frozen';
  END IF;

  -- a published mosaic without an active registry row fails the freeze
  -- instead of being dropped silently (Codex on #599)
  INSERT INTO mosaics (field, tile, filter, pixel_scale, extension, epoch, file_path, deploy_status, deployment_id)
  VALUES ('zzz_drf', 'main', 'f150w', '30mas', 'sci', '', 'data/products/nircam/zzz_drf/f150w/zzz_drf_f150w_sci.fits', 'published', 990101);
  got := pg_temp.zzz_dr_as('authenticated', admin,
    $q$SELECT (public.dr_enqueue_freeze('DR-zzz-mos', '["nircam/zzz_drf"]', NULL, true))->>'state'$q$);
  IF got <> 'failed' OR (SELECT error FROM dr_releases WHERE tag = 'DR-zzz-mos')
       NOT LIKE 'published mosaics without an active registry row%zzz_drf_f150w_sci.fits%' THEN
    RAISE EXCEPTION 'unregistered mosaic should fail the freeze: % / %', got, (SELECT error FROM dr_releases WHERE tag = 'DR-zzz-mos');
  END IF;
  IF EXISTS (SELECT 1 FROM dr_manifest WHERE tag = 'DR-zzz-mos') THEN
    RAISE EXCEPTION 'the failed freeze left members behind';
  END IF;
  DELETE FROM dr_releases WHERE tag = 'DR-zzz-mos';
  DELETE FROM mosaics WHERE file_path = 'data/products/nircam/zzz_drf/f150w/zzz_drf_f150w_sci.fits';

  -- a mosaic `campfire push --field` replaced ahead of its deploy (registry row
  -- re-registered with no deployment) is not frozen under the published image
  -- (Codex on #599)
  UPDATE storage_objects SET deployment_id = NULL, content_hash = 'sha256:' || repeat('7', 64)
   WHERE storage_key = 'data/products/nircam/zzz_drf/f444w/zzz_drf_f444w_sci.fits' AND root = 'live';
  got := pg_temp.zzz_dr_as('authenticated', admin,
    $q$SELECT (public.dr_enqueue_freeze('DR-zzz-push', '["nircam/zzz_drf"]', NULL, true))->>'state'$q$);
  IF got <> 'failed' OR (SELECT error FROM dr_releases WHERE tag = 'DR-zzz-push')
       NOT LIKE 'published mosaics without an active registry row of their deployment%zzz_drf_f444w_sci.fits%' THEN
    RAISE EXCEPTION 'a pushed-but-unpublished mosaic should fail the freeze: % / %', got,
      (SELECT error FROM dr_releases WHERE tag = 'DR-zzz-push');
  END IF;
  UPDATE storage_objects SET deployment_id = 990101,
         content_hash = 'sha256:' || md5(storage_key) || md5('f444w')
   WHERE storage_key = 'data/products/nircam/zzz_drf/f444w/zzz_drf_f444w_sci.fits' AND root = 'live';
  DELETE FROM dr_releases WHERE tag = 'DR-zzz-push';

  -- a legacy image row with no deployment pairs with a pushed row with none:
  -- NULL = NULL proves nothing, so it fails the freeze too (Codex on #599)
  UPDATE mosaics SET deployment_id = NULL
   WHERE file_path = 'data/products/nircam/zzz_drf/f444w/zzz_drf_f444w_sci.fits';
  UPDATE storage_objects SET deployment_id = NULL
   WHERE storage_key = 'data/products/nircam/zzz_drf/f444w/zzz_drf_f444w_sci.fits' AND root = 'live';
  got := pg_temp.zzz_dr_as('authenticated', admin,
    $q$SELECT (public.dr_enqueue_freeze('DR-zzz-null', '["nircam/zzz_drf"]', NULL, true))->>'state'$q$);
  IF got <> 'failed' OR (SELECT error FROM dr_releases WHERE tag = 'DR-zzz-null')
       NOT LIKE 'published mosaics without an active registry row of their deployment%zzz_drf_f444w_sci.fits%' THEN
    RAISE EXCEPTION 'a NULL/NULL deployment pair should fail the freeze: % / %', got,
      (SELECT error FROM dr_releases WHERE tag = 'DR-zzz-null');
  END IF;
  UPDATE mosaics SET deployment_id = 990101
   WHERE file_path = 'data/products/nircam/zzz_drf/f444w/zzz_drf_f444w_sci.fits';
  UPDATE storage_objects SET deployment_id = 990101
   WHERE storage_key = 'data/products/nircam/zzz_drf/f444w/zzz_drf_f444w_sci.fits' AND root = 'live';
  DELETE FROM dr_releases WHERE tag = 'DR-zzz-null';

  -- likewise a published spectrum whose final FITS has no active registry row
  UPDATE storage_objects so SET status = 'revoked'
    FROM spectra s
   WHERE s.fits_path = '/tmp/zzz_dr_mixp_prism_spec.fits' AND so.spectrum_name = s.spectrum_name
     AND so.product_type = 'nirspec_spec' AND so.status = 'active';
  got := pg_temp.zzz_dr_as('authenticated', admin,
    $q$SELECT (public.dr_enqueue_freeze('DR-zzz-spec', '["nirspec"]', NULL, true))->>'state'$q$);
  IF got <> 'failed' OR (SELECT error FROM dr_releases WHERE tag = 'DR-zzz-spec')
       NOT LIKE 'published spectra without an active registered final%' THEN
    RAISE EXCEPTION 'unregistered final should fail the freeze: % / %', got, (SELECT error FROM dr_releases WHERE tag = 'DR-zzz-spec');
  END IF;
  IF EXISTS (SELECT 1 FROM dr_spectra WHERE tag = 'DR-zzz-spec') THEN
    RAISE EXCEPTION 'the failed freeze left spectra behind';
  END IF;
  UPDATE storage_objects so SET status = 'active'
    FROM spectra s
   WHERE s.fits_path = '/tmp/zzz_dr_mixp_prism_spec.fits' AND so.spectrum_name = s.spectrum_name
     AND so.product_type = 'nirspec_spec' AND so.status = 'revoked';
  DELETE FROM dr_releases WHERE tag = 'DR-zzz-spec';

  -- an active final whose hash is not the catalog row's (a --supabase-only
  -- redeploy left the old row) fails too (Codex on #599)
  UPDATE spectra SET file_hash = 'sha256:' || repeat('e', 64) WHERE fits_path = '/tmp/zzz_dr_mixp_prism_spec.fits';
  got := pg_temp.zzz_dr_as('authenticated', admin,
    $q$SELECT (public.dr_enqueue_freeze('DR-zzz-spec', '["nirspec"]', NULL, true))->>'state'$q$);
  IF got <> 'failed' OR (SELECT error FROM dr_releases WHERE tag = 'DR-zzz-spec')
       NOT LIKE 'published spectra without an active registered final of the same file hash%' THEN
    RAISE EXCEPTION 'stale final should fail the freeze: % / %', got, (SELECT error FROM dr_releases WHERE tag = 'DR-zzz-spec');
  END IF;
  UPDATE spectra SET file_hash = 'sha256:' || repeat('3', 64) WHERE fits_path = '/tmp/zzz_dr_mixp_prism_spec.fits';
  DELETE FROM dr_releases WHERE tag = 'DR-zzz-spec';

  -- a selected catalog whose rows are all orphans freezes nothing: refused
  -- rather than listed as an empty component (Codex on #599)
  PERFORM public.catalog_matches_upsert(jsonb_build_array(jsonb_build_object(
    'object_id', NULL, 'field', 'zzz_drf', 'ra', 170.5, 'dec', 4.5, 'catalog_name', 'ZZZ ORPHANS', 'catalog_id', 'orphan-1',
    'photometry', '{"bands":{}}'::jsonb, 'photo_z', 1.1)));
  got := pg_temp.zzz_dr_as('authenticated', admin,
    $q$SELECT (public.dr_enqueue_freeze('DR-zzz-orph', '["nirspec","photometry/zzz_drf/ZZZ ORPHANS"]', NULL, true))->>'state'$q$);
  IF got <> 'failed' OR (SELECT error FROM dr_releases WHERE tag = 'DR-zzz-orph')
       NOT LIKE 'photometry components matching no frozen object%ZZZ ORPHANS%' THEN
    RAISE EXCEPTION 'an all-orphan catalog should fail the freeze: % / %', got, (SELECT error FROM dr_releases WHERE tag = 'DR-zzz-orph');
  END IF;
  DELETE FROM dr_releases WHERE tag = 'DR-zzz-orph';
  DELETE FROM catalog_matches WHERE catalog_name = 'ZZZ ORPHANS';

  -- nirspec selected with nothing published: refused, not an empty release
  -- (Codex on #599). Triggers off so the objects are left exactly as they were.
  CREATE TEMP TABLE zzz_was_pub AS SELECT spectrum_id FROM spectra WHERE deploy_status = 'published';
  SET LOCAL session_replication_role = replica;
  UPDATE spectra SET deploy_status = 'draft' WHERE spectrum_id IN (SELECT spectrum_id FROM zzz_was_pub);
  SET LOCAL session_replication_role = origin;
  got := pg_temp.zzz_dr_as('authenticated', admin,
    $q$SELECT (public.dr_enqueue_freeze('DR-zzz-none', '["nirspec"]', NULL, true))->>'state'$q$);
  SET LOCAL session_replication_role = replica;
  UPDATE spectra SET deploy_status = 'published' WHERE spectrum_id IN (SELECT spectrum_id FROM zzz_was_pub);
  SET LOCAL session_replication_role = origin;
  IF got <> 'failed' OR (SELECT error FROM dr_releases WHERE tag = 'DR-zzz-none')
       NOT LIKE 'the nirspec component froze no spectra%' THEN
    RAISE EXCEPTION 'an empty nirspec freeze should fail: % / %', got, (SELECT error FROM dr_releases WHERE tag = 'DR-zzz-none');
  END IF;
  DELETE FROM dr_releases WHERE tag = 'DR-zzz-none';
  DROP TABLE zzz_was_pub;
  RAISE NOTICE 'OK 3: idempotence + failure path';
END $$;

-- ---------------------------------------------------------------------------
-- 4. RLS matrix
-- ---------------------------------------------------------------------------
DO $$
DECLARE
  admin   uuid := '00000000-0000-0000-0000-0000000000d1';
  grantee uuid := '00000000-0000-0000-0000-0000000000d2';
  nogrant uuid := '00000000-0000-0000-0000-0000000000d3';
  link    uuid := '00000000-0000-0000-0000-0000000000d4';
  surfaces text[][] := ARRAY[
    ['dr_releases',   $q$SELECT count(*)::text FROM dr_releases WHERE tag IN ('DR-zzz', 'DR-zzz-f')$q$],
    ['dr_spectra',       $q$SELECT count(*)::text FROM dr_spectra WHERE tag = 'DR-zzz' AND fits_path LIKE '/tmp/zzz_dr_%'$q$],
    ['dr_targets',       $q$SELECT count(*)::text FROM dr_targets WHERE tag = 'DR-zzz' AND target_name LIKE 'zzz-dr-t-%'$q$],
    ['dr_objects',       $q$SELECT count(*)::text FROM dr_objects WHERE tag = 'DR-zzz' AND object_name LIKE 'ZZZ-DR-%'$q$],
    ['dr_manifest',      $q$SELECT count(*)::text FROM dr_manifest WHERE tag IN ('DR-zzz', 'DR-zzz-f') AND (storage_key LIKE 'data/products/nirspec/zzz_dr_%' OR storage_key LIKE 'data/products/nircam/zzz_drf/%')$q$],
    ['dr_line_fits',     $q$SELECT count(*)::text FROM dr_line_fits WHERE tag = 'DR-zzz' AND fit_object_name LIKE 'ZZZ-DR-%'$q$],
    ['dr_catalog_matches',    $q$SELECT count(*)::text FROM dr_catalog_matches WHERE tag = 'DR-zzz' AND catalog_name = 'ZZZ CAT v1'$q$],
    ['dr_mosaics', $q$SELECT count(*)::text FROM dr_mosaics WHERE tag = 'DR-zzz-f' AND field = 'zzz_drf'$q$],
    ['dr_fields',        $q$SELECT count(*)::text FROM dr_fields WHERE tag IN ('DR-zzz', 'DR-zzz-f') AND field LIKE 'zzz_drf%'$q$],
    ['dr_filter_options',$q$SELECT count(*)::text FROM dr_filter_options WHERE tag = 'DR-zzz'$q$],
    ['dr_exports',       $q$SELECT count(*)::text FROM dr_exports WHERE tag = 'DR-zzz'$q$],
    ['dr_programs',      $q$SELECT count(*)::text FROM dr_programs WHERE tag = 'DR-zzz' AND program_slug LIKE 'zzz\_dr\_%'$q$],
    ['dr_observations',  $q$SELECT count(*)::text FROM dr_observations WHERE tag = 'DR-zzz' AND observation LIKE 'zzz\_dr\_%'$q$],
    ['dr_shutters',      $q$SELECT count(*)::text FROM dr_shutters WHERE tag = 'DR-zzz' AND target_name LIKE 'zzz-dr-t-%'$q$]
  ];
  -- frozen (unpublished): [anon, nogrant, grantee, link, admin]. anon is
  -- granted the release row, the manifest, the mosaic index and the field
  -- record alone (the release pages, signed out): nothing unpublished, then
  -- the program-less rows
  frozen_expected text[][] := ARRAY[
    ['0', '0', '0', '0', '2'],
    ['ERR', '0', '0', '0', '6'],
    ['ERR', '0', '0', '0', '5'],
    ['ERR', '0', '0', '0', '3'],
    ['0', '0', '0', '0', '38'],
    ['ERR', '0', '0', '0', '2'],
    ['ERR', '0', '0', '0', '1'],
    ['0', '0', '0', '0', '2'],
    ['0', '0', '0', '0', '3'],
    ['ERR', '0', '0', '0', '1'],
    ['ERR', '0', '0', '0', '1'],
    ['ERR', '0', '0', '0', '2'],
    ['ERR', '0', '0', '0', '2'],
    ['ERR', '0', '0', '0', '1']
  ];
  -- published: the release row, the file list, an imaging field's mosaics and
  -- field record follow the live rules (public-program rows for nogrant, both
  -- for grantee, link nothing, admin everything). The frozen spectroscopy
  -- rows are staging for the index schema and the snapshot: admins only
  pub_expected text[][] := ARRAY[
    ['2', '2', '2', '0', '2'],
    ['ERR', '0', '0', '0', '6'],     -- spectra
    ['ERR', '0', '0', '0', '5'],     -- targets
    ['ERR', '0', '0', '0', '3'],     -- objects
    -- members: 3 public spectra x 5 = 15 + 2 mosaics + 6 field products = 23 ; grantee all 38
    ['8', '23', '38', '0', '38'],
    ['ERR', '0', '0', '0', '2'],     -- line fits
    ['ERR', '0', '0', '0', '1'],     -- photometry matches
    ['2', '2', '2', '0', '2'],     -- published mosaics: every non-link account
    -- the field with a visible mosaic, in the release that holds the mosaic;
    -- the catalog release's two field rows (no mosaics there) are admin-only
    -- (signed out too: the field record of a published release, for its public page)
    ['1', '1', '1', '0', '3'],
    ['ERR', '0', '0', '0', '1'],     -- filter options
    ['ERR', '0', '0', '0', '1'],     -- exports: admin only
    ['ERR', '0', '0', '0', '2'],     -- programs, observations, shutters: staging too
    ['ERR', '0', '0', '0', '2'],
    ['ERR', '0', '0', '0', '1']
  ];
  i int; got text; who text; uid uuid; role text; j int;
  principals uuid[] := ARRAY[NULL, nogrant, grantee, link, admin];
  names text[] := ARRAY['anon', 'nogrant', 'grantee', 'link', 'admin'];
BEGIN
  INSERT INTO dr_exports (tag, stream, partition, state) VALUES ('DR-zzz', 'spectra', 'zzz_dr_pub', 'pending');

  FOR i IN 1 .. array_length(surfaces, 1) LOOP
    FOR j IN 1 .. 5 LOOP
      role := CASE WHEN j = 1 THEN 'anon' ELSE 'authenticated' END;
      got := pg_temp.zzz_dr_as(role, principals[j], surfaces[i][2]);
      got := CASE WHEN got LIKE 'ERR:%' THEN 'ERR' ELSE got END;
      IF got IS DISTINCT FROM frozen_expected[i][j] THEN
        RAISE EXCEPTION 'MATRIX (frozen) % as %: got % expected %', surfaces[i][1], names[j], got, frozen_expected[i][j];
      END IF;
    END LOOP;
  END LOOP;

  UPDATE dr_releases SET state = 'published', published_at = now() WHERE tag IN ('DR-zzz', 'DR-zzz-f');
  FOR i IN 1 .. array_length(surfaces, 1) LOOP
    FOR j IN 1 .. 5 LOOP
      role := CASE WHEN j = 1 THEN 'anon' ELSE 'authenticated' END;
      got := pg_temp.zzz_dr_as(role, principals[j], surfaces[i][2]);
      got := CASE WHEN got LIKE 'ERR:%' THEN 'ERR' ELSE got END;
      IF got IS DISTINCT FROM pub_expected[i][j] THEN
        RAISE EXCEPTION 'MATRIX (published) % as %: got % expected %', surfaces[i][1], names[j], got, pub_expected[i][j];
      END IF;
    END LOOP;
  END LOOP;

  -- nobody but the RPCs writes: authenticated has no INSERT/UPDATE/DELETE
  got := pg_temp.zzz_dr_as('authenticated', admin, $q$UPDATE dr_releases SET notes = 'x' WHERE tag = 'DR-zzz' RETURNING 'wrote'$q$);
  IF got NOT LIKE 'ERR:%' THEN RAISE EXCEPTION 'authenticated admin could write dr_releases directly'; END IF;
  -- anon cannot call the RPCs
  got := pg_temp.zzz_dr_as('anon', NULL, $q$SELECT (public.dr_enqueue_freeze('DR-anon', '["nirspec"]', NULL, true))::text$q$);
  IF got NOT LIKE 'ERR:%' THEN RAISE EXCEPTION 'anon could call dr_enqueue_freeze'; END IF;
  got := pg_temp.zzz_dr_as('authenticated', nogrant, $q$SELECT public.dr_freeze_job('DR-zzz')::text$q$);
  IF got NOT LIKE 'ERR:%' THEN RAISE EXCEPTION 'authenticated could call dr_freeze_job'; END IF;
  RAISE NOTICE 'OK 4: RLS matrix (frozen: admin only; published: the release row, file list, mosaics and fields by the live rules, link excluded; the frozen spectroscopy rows and exports admin-only; no direct writes)';
END $$;

-- ---------------------------------------------------------------------------
-- 5. Purge
-- ---------------------------------------------------------------------------
DO $$
DECLARE
  admin uuid := '00000000-0000-0000-0000-0000000000d1';
  got text; n int;
BEGIN
  got := pg_temp.zzz_dr_as('authenticated', admin, $q$SELECT (public.dr_purge_release('DR-zzz'))::text$q$);
  IF got NOT LIKE 'ERR: release DR-zzz is published%' THEN RAISE EXCEPTION 'purge of a published tag should be refused, got %', got; END IF;
  got := pg_temp.zzz_dr_as('authenticated', admin, $q$SELECT (public.dr_enqueue_freeze('DR-zzz', '["nirspec"]', NULL, true))::text$q$);
  IF got NOT LIKE 'ERR: release DR-zzz is published%' THEN RAISE EXCEPTION 're-freeze of a published tag should be refused, got %', got; END IF;

  UPDATE dr_releases SET state = 'frozen', published_at = NULL WHERE tag = 'DR-zzz';
  got := pg_temp.zzz_dr_as('authenticated', '00000000-0000-0000-0000-0000000000d3', $q$SELECT (public.dr_purge_release('DR-zzz'))::text$q$);
  IF got NOT LIKE 'ERR: Access denied%' THEN RAISE EXCEPTION 'non-admin purge should be refused, got %', got; END IF;
  SELECT count(*) INTO n FROM dr_manifest WHERE tag = 'DR-zzz';
  got := pg_temp.zzz_dr_as('authenticated', admin, $q$SELECT (public.dr_purge_release('DR-zzz'))->'deleted'->>'manifest'$q$);
  IF got <> n::text THEN RAISE EXCEPTION 'purge should report % members, got %', n, got; END IF;
  SELECT count(*) INTO n FROM (
    SELECT tag FROM dr_releases WHERE tag = 'DR-zzz' UNION ALL SELECT tag FROM dr_spectra WHERE tag = 'DR-zzz'
    UNION ALL SELECT tag FROM dr_objects WHERE tag = 'DR-zzz' UNION ALL SELECT tag FROM dr_manifest WHERE tag = 'DR-zzz'
    UNION ALL SELECT tag FROM dr_line_fits WHERE tag = 'DR-zzz' UNION ALL SELECT tag FROM dr_catalog_matches WHERE tag = 'DR-zzz'
    UNION ALL SELECT tag FROM dr_targets WHERE tag = 'DR-zzz' UNION ALL SELECT tag FROM dr_lines WHERE tag = 'DR-zzz'
    UNION ALL SELECT tag FROM dr_photometry WHERE tag = 'DR-zzz' UNION ALL SELECT tag FROM dr_mosaics WHERE tag = 'DR-zzz'
    UNION ALL SELECT tag FROM dr_fields WHERE tag = 'DR-zzz' UNION ALL SELECT tag FROM dr_filter_options WHERE tag = 'DR-zzz'
    UNION ALL SELECT tag FROM dr_exports WHERE tag = 'DR-zzz'
    UNION ALL SELECT tag FROM dr_programs WHERE tag = 'DR-zzz' UNION ALL SELECT tag FROM dr_observations WHERE tag = 'DR-zzz'
    UNION ALL SELECT tag FROM dr_shutters WHERE tag = 'DR-zzz') x;
  IF n <> 0 THEN RAISE EXCEPTION 'purge left % rows', n; END IF;
  IF (SELECT count(*) FROM deploy_events WHERE action = 'delete' AND metadata->>'dr_tag' = 'DR-zzz' AND (metadata->>'purge')::boolean) <> 1 THEN
    RAISE EXCEPTION 'purge event missing';
  END IF;
  got := pg_temp.zzz_dr_as('authenticated', admin, $q$SELECT (public.dr_purge_release('DR-zzz'))::text$q$);
  IF got NOT LIKE 'ERR: no release%' THEN RAISE EXCEPTION 'purge of a missing tag should say so, got %', got; END IF;

  -- the field release purges the same way, and leaves nothing behind
  UPDATE dr_releases SET state = 'frozen', published_at = NULL WHERE tag = 'DR-zzz-f';
  SELECT count(*) INTO n FROM dr_manifest WHERE tag = 'DR-zzz-f';
  got := pg_temp.zzz_dr_as('authenticated', admin, $q$SELECT (public.dr_purge_release('DR-zzz-f'))->'deleted'->>'manifest'$q$);
  IF got <> n::text OR n = 0 THEN RAISE EXCEPTION 'the field purge should report % members, got %', n, got; END IF;
  SELECT count(*) INTO n FROM (
    SELECT tag FROM dr_releases WHERE tag = 'DR-zzz-f' UNION ALL SELECT tag FROM dr_manifest WHERE tag = 'DR-zzz-f'
    UNION ALL SELECT tag FROM dr_mosaics WHERE tag = 'DR-zzz-f' UNION ALL SELECT tag FROM dr_fields WHERE tag = 'DR-zzz-f'
    UNION ALL SELECT tag FROM dr_filter_options WHERE tag = 'DR-zzz-f' UNION ALL SELECT tag FROM dr_exports WHERE tag = 'DR-zzz-f') x;
  IF n <> 0 THEN RAISE EXCEPTION 'the field purge left % rows', n; END IF;
  RAISE NOTICE 'OK 5: purge';
END $$;

-- ---------------------------------------------------------------------------
-- 6. A refreeze by another admin records that admin (Codex on #599): the
--    pg_cron job runs with no auth uid, so the requester is carried on the row.
-- ---------------------------------------------------------------------------
DO $$
DECLARE
  admin uuid := '00000000-0000-0000-0000-0000000000d1';
  admin2 uuid := '00000000-0000-0000-0000-0000000000d5';
  got text; r dr_releases%ROWTYPE;
BEGIN
  got := pg_temp.zzz_dr_as('authenticated', admin,
    $q$SELECT (public.dr_enqueue_freeze('DR-zzz-who', '["nirspec"]', NULL, true))->>'state'$q$);
  IF got <> 'frozen' THEN RAISE EXCEPTION 'first freeze did not land: %', got; END IF;
  -- the refreeze is enqueued by admin2 for pg_cron; the job then runs without claims
  got := pg_temp.zzz_dr_as('authenticated', admin2,
    $q$SELECT (public.dr_enqueue_freeze('DR-zzz-who', '["nirspec"]', NULL, false))->>'state'$q$);
  IF got NOT IN ('freezing', 'frozen') THEN RAISE EXCEPTION 'refreeze enqueue failed: %', got; END IF;
  -- where pg_cron is absent the enqueue ran it inline as admin2; re-run the job
  -- the way pg_cron does (no claims) either way, so the row is what names admin2
  UPDATE dr_releases SET state = 'freezing', frozen_by = NULL WHERE tag = 'DR-zzz-who';
  DELETE FROM deploy_events WHERE action = 'freeze' AND metadata->>'dr_tag' = 'DR-zzz-who';
  PERFORM set_config('request.jwt.claims', '', true);
  PERFORM public.dr_freeze_job('DR-zzz-who');
  SELECT * INTO r FROM dr_releases WHERE tag = 'DR-zzz-who';
  IF r.state <> 'frozen' OR r.created_by <> admin OR r.freeze_requested_by <> admin2 OR r.frozen_by <> admin2 THEN
    RAISE EXCEPTION 'refreeze provenance wrong: %', to_jsonb(r);
  END IF;
  IF (SELECT array_agg(actor) FROM deploy_events WHERE action = 'freeze' AND metadata->>'dr_tag' = 'DR-zzz-who')
       IS DISTINCT FROM ARRAY[admin2] THEN
    RAISE EXCEPTION 'refreeze audit event should name the requester';
  END IF;
  RAISE NOTICE 'OK 6: refreeze provenance';
END $$;

ROLLBACK;

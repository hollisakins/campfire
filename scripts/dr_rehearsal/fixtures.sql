-- LOCAL ONLY (scripts/dr_rehearsal): what the seed lacks for a byte-backed
-- rehearsal. Run by rehearse.py with -v tiles=<the bucket server's address>.
-- It writes frozen rows with triggers disabled, so it is never applied to a
-- real database (rehearse.py refuses any host but this machine).

-- 1. A seed field release frozen before its mosaic manifests were registered
--    gets them as members, as a real freeze would.
ALTER TABLE dr_manifest DISABLE TRIGGER USER;
INSERT INTO dr_manifest (tag, storage_key, component, program_slug, field, product_type, spectrum_name, backend, bucket,
                         content_hash, science_hash, size_bytes, registry_id)
SELECT r.tag, so.storage_key, so.instrument || '/' || so.field, NULL, so.field, so.product_type, NULL, so.backend, so.bucket,
       so.content_hash, so.science_hash, so.size_bytes, so.id
FROM storage_objects so JOIN dr_releases r ON r.scope = 'imaging' AND r.field = so.field
WHERE so.product_type LIKE '%\_mosaic\_manifest' AND so.root = 'live' AND so.status = 'active'
  AND r.components ? (so.instrument || '/' || so.field)
ON CONFLICT (tag, storage_key) DO NOTHING;
ALTER TABLE dr_manifest ENABLE TRIGGER USER;

-- 2. A map layer per field (tiles from the bucket server), so cutouts render.
INSERT INTO map_layers (id, field, filter, tile_base_url, min_zoom, max_zoom, tile_size, ra_min, ra_max, dec_min, dec_max,
                        wcs_params, image_width, image_height, is_default, tile_version)
SELECT 9000 + row_number() OVER (ORDER BY f.field), f.field, 'rgb', :'tiles' || '/tiles/' || f.field, 0, 6, 256,
       f.ra - 0.2, f.ra + 0.2, f.dec - 0.2, f.dec + 0.2,
       jsonb_build_object('crpix1', 24000, 'crpix2', 24000, 'crval1', f.ra, 'crval2', f.dec,
                          'cd1_1', -8.3333e-6 / cos(radians(f.dec)), 'cd2_2', 8.3333e-6, 'naxis1', 48000, 'naxis2', 48000),
       48000, 48000, true, 1
FROM (SELECT field, avg(ra) AS ra, avg(dec) AS dec FROM targets GROUP BY field) f
WHERE NOT EXISTS (SELECT 1 FROM map_layers m WHERE m.field = f.field);

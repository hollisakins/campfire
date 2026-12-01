-- Release demo data for local development. NOT part of `db reset` and never
-- run in CI: several guards (check_dr_exports, check_dr_bytes, check_dr_page,
-- check_dr_publish) build the export ledger of DR-seed themselves and expect
-- it empty. Apply it by hand after a reset, to look at the release pages with
-- something on them:
--
--   psql "$DB_URL" -f supabase/seed_release_demo.sql
--
-- It adds (1) the export files behind the Download table and (2) an example
-- written page on each seed release. Rows only; the seed has no bytes, so a
-- download link resolves to an object that is not there.

-- --- Export files of the seed releases (the release page's Download table) -----
-- Ledger rows only (the seed has no bytes): one file per table and program for
-- DR-seed, one per photometry catalog, and the file list of the field release,
-- so /releases/<tag> shows its Download table. Sizes are nominal.
INSERT INTO public.dr_exports (tag, stream, partition, storage_key, sha256, size_bytes, rows, state, built_at)
SELECT 'DR-seed', x.stream, x.partition,
       'dr/DR-seed/exports/' || x.stream || '/' || replace(x.partition, '/', '_') || '.jsonl.gz',
       md5(x.stream || x.partition) || md5(x.partition || x.stream), 400 + 220 * x.n, x.n, 'ready', now()
  FROM (
    SELECT 'spectra' AS stream, program_slug AS partition, count(*)::int AS n
      FROM public.dr_spectra WHERE tag = 'DR-seed' GROUP BY program_slug
    UNION ALL
    SELECT 'objects', program_slug, count(DISTINCT target_id)::int
      FROM public.dr_spectra WHERE tag = 'DR-seed' GROUP BY program_slug
    UNION ALL
    SELECT 'manifest', program_slug, (4 * count(*))::int
      FROM public.dr_spectra WHERE tag = 'DR-seed' GROUP BY program_slug
    UNION ALL
    SELECT 'photometry', c, 12
      FROM public.dr_releases r, jsonb_array_elements_text(r.components) AS c
     WHERE r.tag = 'DR-seed' AND c LIKE 'photometry/%'
  ) x
ON CONFLICT DO NOTHING;

INSERT INTO public.dr_exports (tag, stream, partition, storage_key, sha256, size_bytes, rows, state, built_at)
SELECT r.tag, 'manifest', c,
       'dr/' || r.tag || '/exports/manifest/' || replace(c, '/', '_') || '.jsonl.gz',
       md5(r.tag || c) || md5(c || r.tag), 2400,
       (SELECT count(*)::int FROM public.dr_manifest m WHERE m.tag = r.tag), 'ready', now()
  FROM public.dr_releases r, jsonb_array_elements_text(r.components) AS c
 WHERE r.scope = 'nircam' AND r.state = 'published'
ON CONFLICT DO NOTHING;

-- --- Example written pages (placeholder prose; the counts are the seed's own) ---
UPDATE dr_releases SET page_md = $md$
> Example text for the local dev build. The numbers in the first section are the seed release's real contents; the prose is placeholder.

## What is in this release

Mosaics of Abell 2744 in **2 filters** (F200W, F277W) on **1 tile** (`full`) at 30 mas per pixel, covering 148 arcmin². Each mosaic comes as four files: science, error, weight and source mask.

| Filter | Tile | Pixel scale | Files |
|---|---|---|---|
| F200W | full | 30 mas | sci, err, wht, srcmask |
| F277W | full | 30 mas | sci, err, wht, srcmask |

## What changed

This is the first release of the field. Later releases list here what changed since the previous one, starting from the changelog entries of the deploys in between.

## Reduction

- Pipeline `campfire-pipeline` 1.0.3, `jwst` 2.0.1, CRDS context `jwst_1464.pmap`.
- Astrometry tied to Gaia DR3 through the field's reference catalog; visits are tied to each other before combining.
- Background subtracted per mosaic.

The full method is in the [NIRCam reduction docs](/docs/reduction/nircam).

## Known limitations

- Placeholder: residual wisps in F200W near the detector gaps.
- Placeholder: the source mask is conservative around the cluster core.
$md$ WHERE tag = 'a2744-v0.1';

UPDATE dr_releases SET page_md = $md$
> Example text for the local dev build. The counts are the seed release's real contents; the prose is placeholder.

## What is in this release

163 spectra of 101 objects from **31 programs** and 41 observations, with redshifts, quality flags and emission-line fits for the spectra inspected so far.

The largest contributions:

| Program | Spectra |
|---|---|
| GLASS | 15 |
| SPURS | 15 |
| GTO WIDE | 12 |
| C3PO | 10 |
| JADES | 9 |

The full list of programs and observations is on the [metadata page](/nirspec/metadata).

## Photometry

Objects are cross-matched to six photometric catalogs, frozen with the release: UNICORN A2744 v0.91, UNICORN GOODS-S v0.95, UNICORN UDS v0.89, COSMOS v1.2, UNICORN EGS v0.98 and UNICORN GOODS-N v0.95.

## Reduction

Placeholder: one paragraph on the pipeline version, the CRDS context and what is new in the reduction. The full method is in the [NIRSpec reduction docs](/docs/reduction/nirspec).
$md$ WHERE tag = 'DR-seed';

-- Release demo data for local development. NOT part of `db reset` and never
-- run in CI: several guards (check_dr_exports, check_dr_bytes, check_dr_page,
-- check_dr_publish) build the export ledger of DR-seed themselves and expect
-- it empty. Apply it by hand after a reset, to look at the release pages with
-- something on them:
--
--   psql "$DB_URL" -f supabase/seed_release_demo.sql
--
-- It adds (1) the export files behind the Download table, (2) an example
-- written page on each seed release and (3) each release's own copy of the docs. Rows only; the seed has no bytes, so a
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
    SELECT 'objects', program_slug, count(DISTINCT target_name)::int
      FROM public.dr_spectra WHERE tag = 'DR-seed' GROUP BY program_slug
    UNION ALL
    SELECT 'manifest', program_slug, (4 * count(*))::int
      FROM public.dr_spectra WHERE tag = 'DR-seed' GROUP BY program_slug
    UNION ALL
    SELECT 'catalog_matches', c, 12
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

The method as of this release: [NIRCam Pipeline](docs/reduction).

## Known limitations

- Placeholder: residual wisps in F200W near the detector gaps.
- Placeholder: the source mask is conservative around the cluster core.
$md$ WHERE tag = 'a2744-v0.1';

-- The numbers and the program table are computed from the frozen rows, as
-- `campfire dr release` drafts them: the public programs only (the page is
-- public), each linked to the release's own view of the metadata pages.
UPDATE dr_releases r SET page_md = replace(replace(replace(replace(replace(replace($md$
> Example text for the local dev build. The counts are the seed release's real contents; the prose is placeholder.

## What is in this release

__SPECTRA__ spectra of __OBJECTS__ objects from **__PROGRAMS__ programs** and __OBSERVATIONS__ observations, with redshifts, quality flags and emission-line fits for the spectra inspected so far.

The largest contributions:

| Program | JWST program ID | Spectra | Observations |
|---|---|---|---|
__ROWS__

Every program and observation of the release: [metadata](/nirspec/metadata?dr=DR-seed).

## JWST programs

To acknowledge the observations in this release, the JWST program IDs are:

__PIDS__.

## Photometry

Objects are cross-matched to six photometric catalogs, frozen with the release: UNICORN A2744 v0.91, UNICORN GOODS-S v0.95, UNICORN UDS v0.89, COSMOS v1.2, UNICORN EGS v0.98 and UNICORN GOODS-N v0.95.

## Reduction

Placeholder: one paragraph on the pipeline version, the CRDS context and what is new in the reduction. The method as of this release: [reduction](docs/reduction), [files](docs/files), [redshift quality](docs/redshift-quality), [flags](docs/flags).
$md$,
  '__SPECTRA__', (r.counts->'public'->>'spectra')), '__OBJECTS__', (r.counts->'public'->>'objects')),
  '__PROGRAMS__', (r.counts->'public'->>'programs')), '__OBSERVATIONS__', pub.n_observations::text),
  '__ROWS__', pub.table_rows), '__PIDS__', pub.pids)
FROM (
  SELECT sum(p.n_obs) AS n_observations,
         (SELECT string_agg(q.i::text, ', ' ORDER BY q.i) FROM (SELECT DISTINCT o.jwst_program_id AS i
            FROM observations o WHERE o.observation IN (
              SELECT s.observation FROM dr_spectra s WHERE s.tag = 'DR-seed' AND s.program_slug IN (
                SELECT x.program_slug FROM dr_spectra x WHERE x.tag = 'DR-seed'
                GROUP BY x.program_slug HAVING bool_and(x.is_public)))) q) AS pids,
         string_agg(format('| [%s](/nirspec/metadata/programs/%s?dr=DR-seed) | %s | %s | %s |', p.name, p.slug, p.pids, p.n, p.n_obs),
                    E'\n' ORDER BY p.n DESC, p.slug) FILTER (WHERE p.rank <= 5) AS table_rows
  FROM (
    SELECT s.program_slug AS slug, COALESCE(pr.program_name, s.program_slug) AS name, count(*) AS n,
           count(DISTINCT s.observation) AS n_obs,
           (SELECT string_agg(DISTINCT o.jwst_program_id::text, ', ') FROM observations o
             WHERE o.observation = ANY (array_agg(DISTINCT s.observation))) AS pids,
           row_number() OVER (ORDER BY count(*) DESC, s.program_slug) AS rank
    FROM dr_spectra s LEFT JOIN programs pr ON pr.program_slug = s.program_slug
    WHERE s.tag = 'DR-seed'
    GROUP BY s.program_slug, pr.program_name
    HAVING bool_and(s.is_public)
  ) p
) pub
WHERE r.tag = 'DR-seed';

-- --- The docs each seed release keeps as its own copy (dr_docs) ------------------
-- Copies of the site's docs pages, as `campfire dr release` drafts them.
DELETE FROM public.dr_docs WHERE tag IN ('DR-seed', 'a2744-v0.1');
INSERT INTO public.dr_docs (tag, slug, title, markdown, position) VALUES ('DR-seed', 'reduction', 'NIRSpec Pipeline', $doc$# NIRSpec Pipeline

The CAMPFIRE NIRSpec pipeline reduces raw JWST/NIRSpec multi-object spectroscopy (MOS) observations into calibrated 1D spectra with automated redshift estimates. It processes data source-by-source, extracting spectra for every object that falls within a slitlet — not just primary targets. Detailed API documentation will be available soon; this document summarizes the pipeline and key changes relative to the default JWST science calibration pipeline. 

## Pipeline Stages

The reduction proceeds through four stages plus redshift fitting:

| Stage | Input | Output | Description |
|-------|-------|--------|-------------|
| **Stage 1** | `_uncal.fits` | `_rate.fits` | Detector processing + iterative background, 1/f subtraction |
| **Stage 2a** | `_rate.fits` | `_cal.fits` | WCS assignment, flat-fielding, flux/wavelength calibration (per-source extraction) |
| **Stuck shutter masking** | — | — | Manual flagging of disobedient stuck-closed shutters |
| **Stage 2b** | `_cal.fits` | `_cal_bkgsub.fits` | Nodded background subtraction |
| **Stage 3** | `_cal_bkgsub.fits` | `_spec.fits` | Combination, optimal extraction |
| **Redshift fitting** | `_spec.fits` | `_zfit.fits` | Template-based chi-squared redshift fitting |

Each stage can be run independently or chained together. Stages automatically skip sources whose output products already exist unless `--overwrite` is specified.

## Stage 1: Detector Processing & Background Subtraction

Stage 1 converts raw uncalibrated exposures into flux-rate images with clean backgrounds. This starts by running the stock STScI `Detector1Pipeline` on each `_uncal.fits` file, producing `_rate.fits` count-rate images.

### Iterative Background Subtraction

The CAMPFIRE pipeline implements subtraction of a custom multi-component background model to each rate file. This is the most significant departure from the stock pipeline at the detector level. Where the stock JWST pipeline can subtract 1/f noise via the `clean_flicker_noise` step (which can be enabled in the CAMPFIRE pipeline) this step doesn't perform adequately when there are substantial inhomogeneities in the background, i.e. due to the "picture frame" effect. Furthermore, the `mask_science_regions` option in the `clean_flicker_noise` step inadequately masks spectral traces, particularly for medium or high-resolution spectra. 

For the CAMPFIRE reduction pipeline, an iterative background subtraction step is run on each rate file. Each pass (5 by default) subtracts four components in sequence:

1. **Picture-frame template** — The thermal "[picture frame](https://jwst-pipeline.readthedocs.io/en/latest/api/jwst.picture_frame.PictureFrameStep.html)" effect (characteristic pedestal offsets at the detector edges) is subtracted using the picture frame reference file provided by STScI, scaling per detector amp-row (512 pixels).

2. **2D background** — A smooth two-dimensional background is estimated using `photutils.Background2D` with a configurable grid size (default 8x8 pixels), sigma-clipped median statistics, and a `BkgZoomInterpolator`. This captures large-scale spatial variations across the detector.

3. **Column 1/f noise** — The median of each column is subtracted.

4. **Row 1/f noise** — The median of each row is subtracted (note: row 1/f is only applied to PRISM data).

For all background estimation, the spectral traces of real sources are masked using the slitlet WCS solutions (accounting for the trace curvature) so that source flux does not bias the background model. The fixed slit region is also always masked.

After background subtraction, the **variance is rescaled** by comparing the observed pixel-to-pixel scatter with the pipeline's noise model. This corrects for cases where the pipeline over- or under-estimates the read noise contribution.

## Stage 2a: Spec2Pipeline Calibration

Stage 2a runs the STScI `Spec2Pipeline` on each source individually, performing WCS assignment, flat-fielding, pathloss correction, and flux/wavelength calibration.

### Source-by-Source Processing

A key aspect of the CAMPFIRE approach is that Stage 2a processes each source independently. For every rate file and every source, the pipeline:

1. Creates a **source-specific MSA metadata file** filtered to contain only the shutters relevant to that source
2. Builds an association file pointing the Spec2Pipeline to the correct rate file and metafile
3. Runs `Spec2Pipeline` with the following steps disabled: background subtraction (handled in Stage 2b), bar shadow correction, spectral resampling, and 1D extraction (handled in Stage 3)

This produces per-source `_cal.fits` files with WCS, flat-field, pathloss, and photometric calibrations applied. Bar shadow correction is disabled by default.

### Empirical Wavelength Correction

The pipeline optionally applies the **JADES DR4 empirical wavelength zero-point correction** from Scholtz et al. (2025). This correction accounts for a systematic wavelength offset that depends on the source position within the shutter. When enabled (`empirical_wavecorr = true` in configuration), the pipeline augments the CRDS `wavecorr` reference file with the JADES correction and passes it as an override to Spec2Pipeline's `wavecorr` step.

### Unit Correction

There is a bug in the JWST pipeline where the output units are wrong for slitlets that the pipeline thinks don't have a source in them. This can happen when there are stuck closed shutters or if a source is too close to the edge of the slit. The CAMPFIRE pipeline corrects the units and fixes the pathloss correction for these edge cases. 

## Stuck Shutter Masking

Between Stages 2a and 2b, stuck-closed shutters are identified and flagged. The MSA has shutters that occasionally fail to open; these are identified manually by examining 2D spectra. Stuck shutters are recorded per-observation and are flagged as closed in the MSA metafiles before nodded background subtraction.

## Stage 2b: Nodded Background Subtraction

Stage 2b performs nodded background subtraction using the multiple dithered exposures within each observation.

### Nod Subtraction

For each science exposure, the pipeline:

1. Groups exposures into **background groups** by detector and nod pattern
2. **Inverts the pathloss correction** on both science and background exposures (since pathloss depends on source position, which differs between nods)
3. Subtracts the median of the background exposures using JWST's `BackgroundStep`
4. **Re-applies the pathloss correction** to the background-subtracted result

### Exposure Group Support

The pipeline supports observations with 2, 3, or 5 nod positions. For each science exposure, all other exposures in the background group serve as backgrounds. **Background overrides** can be configured per-observation to allow selective nod pairing when certain exposures are compromised.

## Stage 3: Spectral Extraction

Stage 3 stacks exposures and produces the final 1D spectra through optimal extraction.

### Exposure Stacking

The STScI `Spec3Pipeline` is run first to combine the background-subtracted 2D spectra from multiple exposures into a single stacked 2D spectrum (`_s2d.fits`). The pipeline also records an **exposures table** in the output FITS file documenting the contributing exposures, their dither positions, effective exposure times, and stuck shutter lists.

### Optimal Extraction

The CAMPFIRE pipeline replaces JWST's default boxcar extraction with **optimal extraction** (Horne 1986). The extraction proceeds as follows:

1. The stacked 2D spectrum is **collapsed along the wavelength axis** (median) to build a spatial profile of the source
2. The spatial profile is restricted to the extraction aperture, negative values are zeroed, and the profile is **normalized to unit integral**
3. The 1D spectrum is extracted using **inverse-variance weighted** summation:

| Method | Description | Best for |
|--------|-------------|----------|
| **Optimal** | Profile-weighted, inverse-variance weighted | Faint sources, maximizing S/N |
| **3px boxcar** | Uniform weights, +/-1.5 pixel aperture | Compact sources |
| **4px boxcar** | Uniform weights, +/-2.0 pixel aperture | Slightly extended sources |
| **5px boxcar** | Uniform weights, +/-2.5 pixel aperture | Extended sources |

All four extractions are stored in the output `_spec.fits` file. The optimal extraction is the recommended default for most science applications, as it provides the highest signal-to-noise for unresolved or marginally resolved sources.

### Combining multiple dithers

When an observation has multiple exposure groups (e.g., from separate visits/dithers or MSA configurations), the per-group 1D spectra are combined into a single spectrum:

1. Each per-group spectrum is **resampled** onto a common wavelength grid using `spectres` 
2. Spectra are combined with **exposure-time weighting** 
3. Optional **sigma clipping** (default 3-sigma, 5 iterations) rejects outlier pixels when three or more spectra are available

Combining the 1D spectra avoids inaccuracies from combining 2D spectra with different intra-shutter positions. The 2D spectra are still produced, but the 1D is derived by stacking the component 1D spectra, not directly extracted from the 2D. 

## Redshift Fitting

After extraction, the pipeline performs automated redshift fitting using a chi-squared template-fitting approach.

### Fitting Strategy

The fitting uses a **two-stage approach**:

1. **Coarse pass** — The spectrum is fitted against templates on a velocity-spaced redshift grid (e.g., 500 km/s spacing for prism, 100 km/s for medium-resolution gratings) spanning the full redshift range. This identifies the approximate best-fit redshift.

2. **Fine refinement** — A high-resolution grid is constructed in a narrow window (typically +/-3000 km/s) around the coarse best-fit, with much finer velocity spacing (e.g., 30 km/s for prism, 10 km/s for medium-resolution). This refines the redshift to higher precision.

The velocity spacing and refinement parameters are configured per grating to match their spectral resolution.

### Template Library

The fitting uses a comprehensive template library that includes:

**Continuum templates (16 models)** — Stellar population synthesis models generated with `bagpipes`, spanning a range of star-formation histories, ages, metallicities, and dust attenuation laws. The templates use delayed-tau star formation histories with ages from 0.01 Gyr to ~0.95x the age of the universe. 

The templates incorporate **redshift-dependent evolution**: metallicity decreases by a factor of 2 from z=0 to z=10, and dust attenuation peaks around z~2.8 (near the peak of cosmic star formation) following a Gaussian profile.

**Emission line templates (20 lines)** — Rest-frame emission lines including Lyman-alpha, CIV, CIII], [OII], H-beta, [OIII] doublet, H-alpha, [NII] doublet, and others. Several groups of lines are tied together in order to constrain the parameter space (e.g., the H-beta template includes some H-alpha). Lines are placed with sub-pixel precision using linear interpolation.

**Broadline templates (4 models)** — Gaussian emission line profiles for H-alpha and H-beta at two velocity widths (1500 and 3000 km/s), enabling identification of broad-line AGN.

**Blackbody and modified blackbody templates (4 models)** — Planck functions at 500K, 2500K, and 5000K, plus a modified blackbody model. These capture the spectral shapes of dust-dominated or featureless sources that stellar population models may not adequately describe.

### NNLS Fitting

At each trial redshift, the observed spectrum is fitted as a **non-negative linear combination** of templates using the Lawson-Hanson NNLS (non-negative least squares) algorithm. The non-negativity constraint ensures physically meaningful template coefficients (no negative flux contributions).

The fitting operates on **Gram matrices** (A^T A and A^T b) rather than the full template matrix, reducing memory usage and enabling efficient parallelization across redshifts using numba. A small ridge regularization term prevents numerical issues from nearly-collinear templates.

After fitting, a **confidence metric** is computed from the chi-squared curve. The chi-squared values are converted to relative probabilities via p(z) = exp(-(chi2 - chi2_min)), and the confidence is defined as the fraction of total probability within +/-0.03 of the best-fit redshift. Higher confidence indicates a well-constrained, isolated chi-squared minimum; lower confidence suggests multiple competing redshift solutions.

This automated confidence is a starting point — all redshifts are subsequently [visually inspected](/docs/inspection) and assigned human quality ratings.

## Output Products

The pipeline produces two primary output files per source per grating:

### Spectrum File (`_spec.fits`)

| HDU | Name | Contents |
|-----|------|----------|
| 0 | PRIMARY | Header with observation metadata |
| 1 | SPEC1D | 1D spectrum table: wavelength, optimal and boxcar flux/error in f_nu and f_lambda units |
| 2 | SCI | 2D spectrum (flux in microjansky) |
| 3 | ERR | 2D error array |
| 4 | WAVELENGTH | 2D wavelength map |
| 5 | WHT | 2D weight map |
| 6 | PROF1D | Spatial profile weights for each extraction method |
| 7 | EXPOSURES | Per-exposure metadata (filenames, dither info, exposure times) |

### Redshift Fit File (`_zfit.fits`)

| HDU | Name | Contents |
|-----|------|----------|
| 0 | PRIMARY | Header with `ZBEST`, `ZQUAL`, `ZCONF`, `CHI2MIN` |
| 1 | MODEL | Best-fit model spectrum (wavelength, flux) |
| 2 | CHI2 | Chi-squared vs. redshift curve |

## Next Steps

- [Visual Inspection](/docs/inspection) — How reduced spectra are inspected and quality-assessed
- [Data Products](/docs/data-products) — Detailed column definitions and file formats
$doc$, 0);
INSERT INTO public.dr_docs (tag, slug, title, markdown, position) VALUES ('DR-seed', 'files', 'FITS File Reference', $doc$# FITS File Reference

*Documentation coming soon.*

This page will document the structure and contents of CAMPFIRE FITS files.
$doc$, 1);
INSERT INTO public.dr_docs (tag, slug, title, markdown, position) VALUES ('DR-seed', 'redshift-quality', 'Redshift Quality', $doc$# Redshift Quality

The redshift quality rating is the most important field in visual inspection. It indicates your confidence that the redshift measurement is correct, enabling downstream science to appropriately weight or filter the catalog.

## The Five Quality Levels

| Quality | Color | Confidence | When to Use |
|---------|-------|------------|-------------|
| **Not Inspected** | Gray | N/A | Default state, no one has reviewed this object |
| **Impossible** | Red | 0% | Impossible to determine a redshift from available data |
| **Tentative** | Orange | ~50% | Uncertain but feasible |
| **Probable** | Yellow | ~80% | Likely correct, but some doubt remains |
| **Secure** | Green | >95% | Highly confident, multiple features confirm |

## Detailed Guidance

### Not Inspected (Gray)

This is the default state for all objects before visual inspection. You should never explicitly select this (and in fact, you can't); instead, always assign one of the other four levels.

### Impossible (Red)

Use this when you **cannot determine any redshift** from the available data. Common reasons:

- **No spectral features** - Featureless continuum or pure noise
- **Severe contamination** - Another source dominates the extraction
- **Data quality issues** - Chip gaps, stuck shutters, or other problems affecting key wavelengths

> **Note:** "Impossible" means you can't measure a redshift, not that the automated fit is wrong. If you can identify features but they suggest a different redshift, override the value and mark as Tentative or higher.

### Tentative (Orange, ~50% confidence)

Use this when you have **some evidence** for the redshift but significant uncertainty remains, e.g. single emission line, very weak emission features, or an ambiguous spectral break. 

![Example of a tentative spectrum: only has G395M observations, with a single emission line identified as Hα, but spec-z matches photo-z.](/docs/quality-tentative.png)

### Probable (Yellow, ~80% confidence)

Use this when the redshift is **likely correct** but you have some remaining doubt:

- **Single line at high SNR with other supporting evidence** - e.g., broad line, continuum shape, robust photoz
- **Strong break with some confirmation** - Lyman break with weak emission
- **Multiple weak lines** - Several features align but individually marginal
- **Reasonable but not perfect fit** - Need to followup with a more careful interactive spectral fit

![Example of a probable spectrum: multiple low-SNR lines consistent with [OIII] and Hα, though inconsistent with photo-z.](/docs/quality-probable.png)

### Secure (Green, >95% confidence)

Use this when you are **highly confident** in the redshift:

- **Multiple emission lines** - Two or more clearly identified lines at consistent redshift
- **Strong break with confirmation** - Clear Lyman/Balmer break plus emission lines
- **Absorption features match** - Stellar absorption lines at consistent redshift

![Example of a secure spectrum: many high-SNR emission lines](/docs/quality-secure.png)

## Overriding the Automated Redshift

If you identify a different redshift than the automated fit, enter that value in the "Override" field. You'll have to also select a quailty rating. It may be useful to add a comment explaining why you applied a manual override. 

$doc$, 2);
INSERT INTO public.dr_docs (tag, slug, title, markdown, position) VALUES ('DR-seed', 'flags', 'Flags', $doc$# Flags

In addition to redshift quality and spectral features, you can tag objects with classification flags and data quality flags. These help categorize the catalog and document issues.

## Object Type Flags

These flags classify the physical nature of the object. Select all that apply.

### Little Red Dot

Compact, red sources that are candidate high-redshift AGN. Characteristics:

- Very red in rest-frame optical (steep red continuum)
- Compact/unresolved in imaging
- May show broad emission lines
- Typically at z > 4

### Broad Line

Objects showing broad emission lines indicative of AGN activity:

- FWHM > 1000 km/s
- Common in Hα, Hβ, MgII, CIV
- Indicates Type 1 AGN / quasar
- May be combined with "Little Red Dot" if both apply

### Lyα Emitter (LAE)

Galaxies identified primarily by Lyman-alpha emission:

- Strong Lyα emission line
- Often asymmetric line profile
- Usually at z > 2
- May show Lyman break

### Balmer Break Galaxy (BBG)

Galaxies with prominent Balmer break:

- Clear 4000 Å / Balmer break
- Indicates intermediate-age stellar population
- Often at z ~ 1-3
- May show Balmer absorption lines

### [OIII] Emitter

Galaxies with strong [OIII] emission:

- Prominent [OIII] 4959, 5007 Å doublet
- High equivalent width
- Common at z ~ 1-3
- Often indicates high ionization / low metallicity

### Hα Emitter

Galaxies with strong Hα emission:

- Prominent Hα 6563 Å emission
- Star-forming indicator
- May show [NII] companions
- Common at z ~ 0.5-2.5 in NIRSpec

### Quiescent

Galaxies with little or no ongoing star formation:

- Red continuum
- Absorption-dominated spectrum
- Strong 4000 Å break
- No or weak emission lines

### Dusty

Galaxies with significant dust content:

- Very red continuum
- May show silicate absorption
- Attenuated UV/optical emission
- Can obscure emission lines

### Star

Stellar contaminants in the sample:

- Point source in imaging
- Stellar absorption features
- No redshift (z = 0)
- Mark as "Impossible" for redshift quality

## Data Quality Flags

These flags document issues with the data that may affect the reliability of the spectrum or redshift.

### Chip Gap

The spectrum falls in a detector chip gap:

- Missing wavelength coverage
- May lose key emission lines
- Check other gratings for coverage
- Note which features are affected

![Example of chip gap](./images/flag-chip-gap.png)

### Contamination

Another source contaminates the spectrum:

- Flux from nearby object in extraction
- Check the 2D spectrum for contamination
- May affect continuum level or add spurious features
- Common in crowded fields

### Stuck Closed Shutter

A MSA shutter failed to open:

- Missing or significantly reduced flux
- Affects slit let positions
- Check for systematic patterns
- May require re-observation

### Multiple Sources

The extraction includes flux from multiple objects:

- More than one source in the slit
- Blended spectra
- Redshift may be ambiguous
- Check imaging for source positions

### No Detection

No significant flux detected:

- Object not detected in spectrum
- Very faint or outside slit
- Mark as "Impossible" for redshift
- Check acquisition imaging

### Low S/N

Signal-to-noise ratio is insufficient for reliable analysis:

- Features near noise level
- High uncertainty on measurements
- Consider downgrading redshift quality
- May improve with different binning

### Spectral Overlap

Spectra from adjacent slitlets overlap:

- Common in crowded MSA configurations
- Can cause confusion in feature identification
- Check 2D spectrum for overlap
- May affect wavelength calibration

### PRISM Corrupted

Data quality issues specific to PRISM spectrum:

- Bad pixels, artifacts, or reduction issues
- May not affect grating spectra
- Document the nature of the problem
- Check if other gratings are usable

### Grating Corrupted

Data quality issues in one or more grating spectra:

- Bad pixels, artifacts, or reduction issues
- May not affect PRISM
- Specify which grating in comments
- Check other gratings for alternative

## Best Practices

1. **Be thorough** - Flag all relevant issues, not just the most obvious
2. **Check the 2D spectrum** - Many issues are clearer in 2D
3. **Use comments** - Explain unusual or ambiguous situations
4. **Consider impact** - Does this flag affect redshift reliability?
5. **Update as needed** - Return to add flags if you notice issues later

## Combining Quality and Flags

Data quality flags should influence your redshift quality rating:

| Situation | Typical Impact |
|-----------|----------------|
| Minor chip gap | May not affect quality if key lines visible |
| Chip gap on key feature | Downgrade quality or mark Impossible |
| Light contamination | Consider quality downgrade |
| Severe contamination | Mark Impossible |
| Low S/N | Be conservative with quality |
| No detection | Mark Impossible |

Remember: flags document what you observed; quality reflects your confidence in the redshift.
$doc$, 3);
INSERT INTO public.dr_docs (tag, slug, title, markdown, position) VALUES ('a2744-v0.1', 'reduction', 'NIRCam Pipeline', $doc$# NIRCam Pipeline

The CAMPFIRE NIRCam pipeline reduces raw JWST/NIRCam exposures into aligned, background-subtracted mosaics. This page covers the overall reduction procedure, in particular custom steps and components that the CAMPFIRE pipeline adds beyond the standard JWST processing.

[work in progress]

## Phases

The reduction runs in three phases, each one CLI command:

| Phase | Command | What it does |
|-------|---------|--------------|
| **Process** | `cfpipe nircam process` | Everything that runs per-exposure: ramp fitting, flat-fielding, wisp subtraction, 1/f removal, and background subtraction |
| **Align** | `cfpipe nircam align` | Astrometric alignment of every exposure of a filter, over the whole field |
| **Combine** | `cfpipe nircam combine` | Artifact masking, outlier detection, drizzling, and a final mosaic-level background subtraction pass |

Each phase skips work that is already done, so a phase can be re-run if interrupted.

## Astrometric Alignment

CAMPFIRE handles astrometric alignment using external reference catalogs (for absolute astrometry) and cross-consistency between exposures (for relative astrometry). The `align` step is optimized for relative astrometry, while the external reference catalog provides an overall anchor.

The `align` step operates in two stages:

### Stage 1: Each Visit to the Catalog

Alignment first proceeds on a visit-by-visit basis, to ensure optimal relative astrometry across dithers. Sources are detected in every exposure and centroided in a fixed Gaussian window (sigma of 1.5 pixels), so a source is measured the same way in every exposure. Within each visit, the WCS of the exposures are fit to each other on the sources they share (i.e., where there is overlap between dithers).
Then, the visit as a whole is fit to the external reference catalog with a linear transformation.

An exposure that cannot be fit (too few matched sources, or too large a residual) is marked as not aligned and keeps its original WCS. The step warns loudly, as these exposures are left out of mosaics.

### Stage 2: Visits to Each Other

Second, all visits are solved jointly, in one least-squares fit over the whole field. The fit treats the external catalog as an overall reference, and ties overlapping visits to each other based on their shared sources. Each visit takes one linear map (shift, rotation, scale, and shear). NIRCam SW exposures are allowed a small shift, per-detector, on top of the overall visit's map, solved in the same fit.

A visit that shares few sources with the rest of the field is still solved, though its astrometry will be primarily based on the absolute reference catalog.

The joint solve is redone whenever a filter's set of exposures, the catalog, or the configuration changes. An exposure is rewritten only if its solution moved by more than 0.1 mas, so unchanged visits and the mosaics built from them stay as they are.

### Catalogs

Alignment uses one of two catalogs named in the `fields.toml` configuration:

- The **absolute** catalog is an external catalog that fixes the field on the sky (for example Legacy Surveys DR10, or Gaia).
- The **reference** catalog is optional: a denser catalog in the same frame, built from the field's own deepest filters with `cfpipe nircam refcat build`. Extracted sources are far more numerous and more precise than those of an external catalog, which matters for aligning shallower exposures with few detections.

Align uses the reference catalog when the field names one, and the absolute catalog otherwise. The usual sequence for a new field is to align the deep long-wavelength filters to the absolute catalog, build the reference catalog from them, and then align every filter to it from there.

In either catalog, objects with proper motion information (e.g., from Gaia) are propagated to the date of each visit.

### Configuration

The catalogs are given per field in `fields.toml`:

```toml
[myfield.align]
enabled   = true
absolute  = "myfield_ls_dr10_refcat.ecsv"
reference = "myfield_reference.ecsv"
```

Alignment settings live in `config.toml` under `[nircam.align]`. The ones most often changed:

| Setting | Default | Meaning |
|---------|---------|---------|
| `tie_visits` | `true` | Run stage 2. `false` leaves each visit on its own catalog fit |
| `tie.detector_shift` | `"sw"` | Which detectors take their own shift: `"sw"`, `"all"` or `"none"` |
| `tie.min_detector_ties` | `15` | Shared-source ties a detector needs before it takes a shift |
| `tie.tolerance` | `0.1` | Change (mas) below which an exposure is not rewritten |
| `max_residual_arcsec` | `0.1` | Stage 1 residual above which an exposure is marked not aligned |

### What Is Recorded

Each aligned exposure carries its solution in its header (`CFP_ALGN`, with the catalog it was aligned to, and `ALGN*` diagnostic keywords), the WCS it had before alignment, and the table of detections used. The tie writes one table per filter with each visit's map, and one with each detector's shift, beside the field's catalogs.

### Performance

Measured on Abell 2744 (20 filters, eight epochs) by comparing source positions between mosaics of different epochs, as median offsets in 1-arcmin cells:

| Filters | Typical cell offset | 90% of cells below |
|---------|--------------------|--------------------|
| Long-wavelength | 0.7 to 1.1 mas | 2.3 mas |
| Short-wavelength | 0.8 to 1.1 mas | 2.6 mas |
$doc$, 0);

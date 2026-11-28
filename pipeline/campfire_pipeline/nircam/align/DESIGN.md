# NIRCam `align` — coarse-per-pool + gated fine

**Status:** implemented. Opt-in per field, **default off** — a field enables it
in `fields.toml` (`[<field>.align].enabled = true` + `refcat = "<file>.ecsv"`);
otherwise the reduction is byte-for-byte the JHAT path. Lives in
`campfire_pipeline/nircam/align/` (`detect.py`, `footprint.py`, `solve.py`,
`apply.py`), driven from `nircam/orchestrate.py` and enumerated by
`nircam/association.py`.

This document describes the code that exists. It **supersedes** an earlier
"hierarchical joint solve" proposal (Layer 1/2/3, one cross-filter attitude)
that was *not* built — that design is gone; do not re-derive from it.

---

## 1. What it is, and why it replaces `jhat`

`align` is a field-level astrometric step that ties every NIRCam exposure to a
Gaia-tied reference catalog. It replaces the JHAT-based `jhat` step while keeping
what jhat got right — careful matching against a good refcat, a robust rigid fit,
per-detector correction — and fixing where jhat is fragile (SW detectors with few
sources, no footprint clip on the refcat, a soft count-only acceptance).

**What jhat actually does, from reading its source.** jhat's per-detector
correction is a **linear** `rshift` (shift + rotation, no scale skew) computed by
`jwst`'s `TweakRegStep`, followed by a `to_fits_sip` **serialization** of the
already-linear GWCS into FITS SIP keywords. jhat does **not** fit per-detector
distortion — the SIP terms it writes are just the JWST distortion model
re-expressed as a polynomial, not a new fit. So the honest target for `align` is:
reproduce jhat's *linear per-detector fit*, not invent a distortion solve.

**Distortion stays with CRDS/SIAF.** `align` never touches the detector
distortion model; it corrects only the rigid placement (the same thing jhat
corrects). The SIAF distortion rides through `tweakwcs`'s `JWSTWCSCorrector`
untouched, and `apply.py` writes FITS SIP keywords via `jwst`'s
`update_fits_wcsinfo` — the identical `to_fits_sip` serialization jhat produces,
so the on-disk WCS keyword contract is unchanged. This matches the whole JWST
ecosystem (distortion is a calibration product, not a per-exposure fit); jhat's
SIP *serialization* is the only ecosystem-wide idiom `align` deliberately mirrors.

What `align` adds over jhat is a **pooled coarse solve** for robustness: instead
of asking each small SW detector to find its own solution against a field-wide
catalog, it clips the refcat to the frame and fits one rigid transform per module
pool first, then only frees a per-detector fit where the residual demands it.

---

## 2. Where it sits: a phase of its own, one filter at a time

`align` is the phase **between process and combine** (`orchestrate.run_align`;
`cfpipe nircam align`, `run --align`; `run --all` is process, align, combine).
Process never aligns an align-enabled field: `_active_process_steps` drops
`jhat` and adds nothing in its place. Sections 11 and 12 describe the phase;
sections 3 to 5 describe its first stage, the fit of each visit to the catalog.

- **`wcs_shift` is kept**, in process. It still applies manual per-exposure
  offsets for exposures with corrupted pointing metadata, and feeds a good
  input WCS into `align`. `align` supersedes only jhat's *automatic* solve, not
  the manual lever.
- **Per-filter is per-channel for free.** Canonical files are channel-segregated
  by directory — SW filter dirs hold SW detectors, LW dirs hold LW — so running
  `align` on one filter's exposures already yields one channel's detectors. There
  is **no cross-filter reach**: every filter is handled the same way, on its
  own. (The one joint solve over several filters is in `refcat build`,
  section 11.)
- **Always the whole field.** An exposure has one WCS and a visit can straddle
  tiles, so `--tiles` does not apply to align.

One exposure token (`rootname` minus the `_<detector>` suffix,
`association.exposure_key`) still identifies one physical dither across both
channels, but each channel is solved in its own per-filter invocation against the
**same shared refcat** (§7), so SW and LW register to one frame anyway.

---

## 3. Architecture: coarse per pool → group gate → fine ladder

```
per FILTER (one channel), per EXPOSURE (build_exposure_groups)
        │  split_pools: pool_modules=false → module A, module B are SEPARATE pools
        ▼                pool_modules=true  → both modules are one pool
┌──────────────────────────────────────────────────────────────────────┐
│ PER DETECTOR (detect.py)                                               │
│  • SEP segmentation of the SNR map (sci/err, 0-indexed px) — the SAME  │
│    recipe as the refcat build (refcat/extract.py shared core) — with a │
│    per-filter matched-filter fwhm; DQ mask = DO_NOT_USE | SATURATED |  │
│    NO_LIN_CORR; integrated snr_min, calibrated-AB objmag_lim, edge cut.│
└──────────────────────────────────────────────────────────────────────┘
        ▼
┌──────────────────────────────────────────────────────────────────────┐
│ PER POOL (solve.solve_exposure_group)                                  │
│  1. FOOTPRINT-CLIP the field refcat to this pool's detector union +    │
│     border (footprint.py, gnomonic tangent plane).                     │
│  2. COARSE — ONE pooled rigid `rshift`, all the pool's detectors on one │
│     group_id, matched by the JHAT-ported OffsetHistogramMatch          │
│     (histmatch.py): gross 2-D-hist shift (pass 0), then unbounded 1-NN │
│     + offset-histogram consensus; iterated match→fit→rematch to        │
│     converge (later passes peel off roll).                             │
│  3. GROUP GATE — recompute one-to-one (mutual-NN) matches DIRECTLY;    │
│     accept the pool only if ≥ min_matched matches AND they span        │
│     ≥ min_coverage_arcsec of sky; else → NOT_ALIGNED (WCS preserved).  │
│  4. FINE — every detector with ≥ fine_min matches gets a fit down      │
│     the ladder general → rshift → shift → keep-coarse, geometry chosen │
│     by its unique-match count + coverage, ACCEPTED only if it reduces  │
│     the residual.                                                      │
│  5. RESIDUAL GATE — any detector whose final 1-to-1 residual still     │
│     exceeds `max_residual_arcsec` is individually rejected to          │
│     NOT_ALIGNED (backstop: no bad solution may reach a mosaic).        │
└──────────────────────────────────────────────────────────────────────┘
        ▼
   ACCEPTED → write corrected gwcs + CFP_ALGN + WCS_BAK (apply.py)
   REJECTED → CFP_ALGN = NOT_ALIGNED  →  quarantined from combine (§6)
```

### 3.1 Pools and the shared-attitude argument

A **pool** is the set of detectors sharing one coarse rigid fit (`split_pools`).
The default (`pool_modules = false`) makes module A and module B **separate**
pools; `pool_modules = true` pools both into one fit.

The physics that justifies pooling *within* a pool: every detector of one NIRCam
exposure shares one spacecraft attitude — a single (Δx, Δy, roll) — so a rigid
fit is best estimated from **all** of a pool's sources at once. For a rigid fit
the rotation uncertainty scales as

```
σ_θ  ≈  σ_centroid / (√N · R)          (R = spatial spread of matched sources)
```

so a single small SW detector — half a module's linear extent, a handful of
clustered matches — is a badly-conditioned place to fit roll, while the pooled
catalog maximizes both `N` and `R`. That is exactly why the coarse solve pools
and the group gate demands `min_coverage_arcsec` of spread before it trusts a
rotation.

The **A/B split** (the default) trades a little roll leverage — the long A–B
baseline — for isolation: a spurious per-module SIAF offset then cannot
cross-contaminate the other module's solution, and each SW module (a 2×2 mosaic,
~130″) still has enough sources and lever arm to condition its own rotation. A
per-module LW "pool" is a single detector — precisely the jhat-equivalent
single-chip solve. Set `pool_modules = true` to recover the full A–B baseline when
a field wants it.

Mechanically: all of a pool's detectors get one `group_id`, so `tweakwcs`
`align_wcs` fits and applies one rigid transform to them; distinct per-pool
`group_id`s + a static refcat + `expand_refcat=False` keep pools independent.

### 3.2 Coarse solve (`solve._coarse` + `histmatch.OffsetHistogramMatch`)

The coarse matcher is a **faithful port of JHAT's matching algorithm**
(`find_good_refcat_matches` + `histogram_cut`), which is structurally different
from `tweakwcs.XYXYMatch`:

- **Why not XYXYMatch.** `XYXYMatch` *enumerates* candidate pairs
  (`stsci.stimage.xyxymatch`) and sizes its output array by the detection
  count. On real extragalactic catalogs — where detections and refcat rows are
  the same clustered galaxies and the refcat resolves substructure (several
  reference rows within the match tolerance of one detection) — the number of
  reference sources finding a partner exceeds the detection count and the
  matcher dies with `MatchSourceConfusionError`. This killed **39% of COSMOS
  LW exposures** (48/124 in tile A1 f444w) that JHAT solved at 100%.
- **What JHAT does instead.** Pair **every** image source with its single
  nearest reference (unbounded 1-NN — most pairs are wrong *by design*), then
  find the true correspondence by **consensus**: true pairs pile into one
  narrow peak of the pairwise-offset histogram while false pairs scatter
  ~uniformly. Per axis (dx vs y first, then dy vs x — `histocut_order`), a
  rotation-slope scan (`slope_max`, `slope_nsteps`) de-rotates the offsets, the
  Gaussian-smoothed histogram peak is located, survivors of a rough cut around
  the peak (`nfwhm`·FWHM clamped to `[rough_cut_px_min, rough_cut_px_max]`)
  are sigma-clipped (`hist_nsigma`). Nothing is enumerated; nothing can
  overflow. The `*_px` knobs are image pixels (converted per pool via the
  `tweakwcs` `tp_pscale`), so the validated JHAT COSMOS configuration carries
  over verbatim.
- **Pooling is native, and stronger.** The matcher sees the tangent-plane
  catalogs *after* `tweakwcs` concatenates the pool (shared `group_id`), so
  every detector's pairs accumulate into ONE shared offset histogram — more
  detectors mean a taller consensus peak. The port strengthens the pooled
  design rather than trading it away.
- **Gross-shift stage (pass 0 only).** JHAT's 1-NN assumes the WCS error is
  below the local source spacing (true for normal JWST pointing). To keep
  acquisition-failure recovery, pass 0 first locates the gross translation as
  the peak of the 2-D pairwise-offset histogram within `coarse_searchrad` —
  the same idea `XYXYMatch(use2dhist=True)` used for its initial estimate
  (bake-off-validated), but accumulated directly into the histogram so no pair
  list is ever materialized.
- **The gross shift is vetted before it is adopted** (`_vet_gross_shift`,
  `gross_min_keep_frac`, default 0.8). That histogram peak is an argmax over a
  huge search volume, and its risk grows as the fraction of true counterparts
  falls: on a sparse catalog a clustering-scale peak outvotes the true one, and
  **nothing downstream can catch it**, because the wrong peak is internally
  self-consistent — the 1-NN re-pairing happens at the shifted positions,
  `d2d_max` confines the survivors to the false offset, and the fit's `rmse` is
  measured on those same pairs. (EGS F470N: every pool dragged 6–62.9″ off a raw
  WCS that was already good to 24.8 mas, reporting `rmse` 0.0–0.2″; only the
  `max_residual_arcsec` backstop caught it, at the cost of the filter.) So the
  stage is judged on the one thing it exists to do — make the true counterpart
  *be* the nearest neighbour: count image sources with a reference inside the
  consensus rough-cut radius (2.5 px) with and without the candidate shift, and
  adopt it only if it retains `gross_min_keep_frac` of them. The test is
  relative, so no per-filter value exists to forget. What it separates,
  measured on real pools (jobs 871040/871048), is *needs a prior* from *doesn't*:
  the COSMOS acquisition failure scores 209 (2 → 418 tight pairs), while all 16
  mis-locked EGS F470N/F460M pools score 0.019–0.32. Clean, dense COSMOS pools
  scored low too (1248 → 41, 0.033) when the raw proposal was vetted: it is
  only good to ~0.25″, so even a correct proposal lost tight pairs. Declining
  there is a measured no-op (identical WCS, identical 16.4/14.8 mas), but where
  the pointing error exceeds `d2d_max` it is not: the fallback recovers
  nothing, and one coincidental tight pair at the input WCS (closing the
  `n_before == 0` bypass) turned a correct shift into a NOT_ALIGNED pool. So the
  proposal is first **refined** to the median 1-NN offset inside its own ±2-bin
  peak (`_refine_gross_shift`) and the refined shift is vetted: a correct one
  keeps its tight pairs, a false peak refines onto itself and still loses them.
  (The real-pool numbers above predate refinement and have not been
  re-measured.) The threshold therefore decides between ≥ 209 and ≤ 0.32. A
  radius sweep (0.05″–1.0″) gives the same verdict everywhere below ~0.25″;
  above ~0.5″ random pairs refill the annulus and the discriminator dies (F470N
  at 0.5″: 57 → 57). Below `d2d_max`, declining costs only a redundant
  translation prior — the matcher falls back to its `searchrad=None` path, the
  one every iterate pass already runs. `gross_keep_ratio` is recorded on every
  pass and stamped as `ALGNGKR` (with `ALGNGTB` / `ALGNGTA`), on a rejected
  exposure too, so both a silent mis-lock and a declined shift are a header
  grep, not a re-reduction.
- **Both gross-stage counts are of distinct sources (2026-11-13).** A bin of
  the gross histogram holds the number of distinct sources with a pair in it,
  on the side with fewer, and the vet counts the reference sources that have an
  image source inside the tight radius. Both used to count pairs by image
  source, so several detections beside one reference source were several
  votes. JWST 1433 obs 020 F480M against Gaia (13 detected stars, about 730
  detections per pool, raw WCS within 10 mas): 22 detections within 0.3″ of
  one another made the tallest bin, 17.6″ from the truth (62.6″ in the next
  pool), at a peak contrast of 1.0; the vet then scored that shift 13 → 22 and
  adopted it, and all four pools ended `NOT_ALIGNED`. Counted by reference
  source the same shift is 13 → 1. With both counts distinct the histogram
  itself picks the 13 stars (contrast 2.0–3.25), and the four pools solve at
  the default 70″ radius with 12–13 matches, 4–6 mas rms and shifts under
  10 mas. Chance pairs were not the cause: 13 stars against 700 unrelated
  detections with no pile solve correctly with the earlier code
  (`test_sparse_catalog_at_zero_shift_returns_zero_not_a_chance_peak`). On
  dense catalogs the two counts differ by 2–13% and nothing else moves:
  three MACS0647 F200W pools give identical solutions, and four F480M pools
  give the same matches with detector fits identical and the pooled solution
  within 0.1 mas.

Later passes start from the corrected WCS and re-match with the same consensus
matcher minus the gross stage (JHAT's `iterate_with_xyshifts`, generalized:
the re-pairing starts from the *fitted* WCS, not just a median shift); the
rigid `rshift` peels off the roll. The loop stops when a pass moves the WCS by
< 0.01″ (well below a NIRCam pixel) or after `refine_niter` passes. A
matcher/fit crash degrades the pool to NOT_ALIGNED — it never aborts the
worker or the field.

Provenance: pass 0's fit is the gross shift/rot the input WCS was off by (stored
for logging); the converged pass's RMSE is the reported quality.

### 3.3 Group acceptance gate (`solve`, step 3)

`align_wcs` reports `status='SUCCESS'` even for a geometrically wrong fit, so
acceptance never rests on it. The gate **recomputes** matches directly:
`solve._match` transforms each detector's sources through the corrected gwcs and
pairs them to the refcat by **mutual nearest neighbour** (a source and a reference
match only if each is the other's closest, within `match_radius`). The pool is
accepted only if the pooled one-to-one count ≥ `min_matched` **and** the matched
references span ≥ `min_coverage_arcsec` — a rotation you can't condition is a
rotation you don't trust. This is the substantive fix over the old count-only gate
(which could count several detections onto one reference and pass a wrong-θ fit).

### 3.4 Fine per-detector ladder (`solve._choose_fitgeom`, `solve._fine_fit`)

**Every** detector with enough verified matches is refit — jhat fits every
detector, always, and a sub-tolerance systematic SIAF placement error (tens of
mas — over an SW pixel) must not survive just because it is under a threshold;
`tolerance` is a QA/reporting flag (`within_tolerance`), not a gate. Each
detector picks a geometry down the ladder `general → rshift → shift →
keep-coarse`, starting from the `fine_fitgeom` **ceiling** and dropping when it
has too few unique matches for the current geometry, skipping rotating
geometries (`general`, `rshift`) when its own matched sources don't span
`min_coverage_arcsec` (an unconditioned rotation). These ladder floors are the
real guard against noise-chasing: the residual-improvement acceptance below is
nearly tautological (the fit minimizes the very pairs it is judged on), so
`fine_min_shift = 3` — jhat's own `tweakreg.minobj` — is the line below which
the pooled attitude is trusted as the better estimate.
The default ceiling is `rshift` — **exactly what jhat fits per detector**. The
refit consumes the detector's own mutual-NN pairs *as a pre-matched list*: the
row-aligned pair catalogs go to `align_wcs` with `match=None` — precisely
JHAT's `already_matched=True` design (no matcher runs in the fit; the
sigma-clipped fit alone decides) — on a deep-copied corrector so a rejected
trial never touches the shared solution. The chosen geometry is
recorded per detector as the `dof` (`coarse` | `shift` | `rshift` | `general` |
`identity`). No `tweakwcs.XYXYMatch` remains anywhere in `align`.

**Acceptance (`solve._fine_significance`, `fine_min_significance = 3`).** The
new WCS is taken when the shift it applies, measured at the matched sources,
exceeds `fine_min_significance` times the shift's standard error, and the
median residual does not rise by more than a quarter. The standard error is the
per-axis rms of the pairs the fit averaged, after the fit's own clipping
(`solve._averaged_scatter`), over the square root of their number, with a
factor for the geometry's free parameters. Until 2026-11-12 the scatter was
inferred from the median separation, which is the same thing for Gaussian
residuals and too small when part of the pairs scatter a few times more than
the rest (stars that moved since the catalog's epoch): on ACS visits the rms of
the averaged pairs was 1.4 to 3 times that estimate and fits that were noise
scored 3 to 6. With the scatter measured, the real detector offsets of a
pg004 F200W visit score 6 to 14 and noise fits stay near or below 3. The
threshold was 1.4 before that date, a value derived with every detector
carrying a real offset of 3 to 5 mas against about 1 mas of fit noise; raised
to 3 on four checks against independent catalogs in which 3 was equal or
better (measured on the `hst-feasibility` branch, its docs/hst/design.md section 8b). Not rechecked: a field where the real
offsets sit between 1.4 and 3 standard errors, where a bar of 3 leaves them in.

### 3.5 Pooling the exposures of a visit (`pool = "visit"`, opt-in)

Sections 3.1 to 3.4 describe one exposure solved on its own, which is
`pool = "exposure"`. With `pool = "visit"` (`apply.align_visit_pools`,
`orchestrate._visit_tasks`) the exposures of one visit and filter go together:

1. **Tie.** Each exposure, all of its pool's detectors as one body, is fitted
   with one shift and rotation to the detections of the visit's richest
   exposure (`apply._tie_exposures`; the same solver, per-detector stage off).
   This measures the offsets between dithers from hundreds to thousands of
   common sources. The header pointing is only the starting point, as it is for
   a fit to the reference catalog; it is not trusted (measured: one dither of a
   four-dither visit 16 mas from where its header put it relative to the
   others).
2. **Visit fit.** The tied exposures are fitted to the reference catalog as one
   pool: one shift and rotation for all of them.
3. **One fit per detector for the visit.** The same detector in every tied
   exposure shares one fit (`solve._fine_groups_fit`), under the rules of 3.4
   with one difference: the match count is of distinct reference sources, since
   a source matched in four exposures carries the same catalog error four
   times. A detector's offset from the pooled attitude is the same in every
   exposure of a visit (measured to 0.1 to 0.4 mas over four dithers), so it is
   estimated once.

4. **Tie again.** A correction of a detector in its own frame, above all its
   rotation, moves a source by a different amount in each dither (the rotation
   times the dither step), so after step 3 the tie of step 1 is slightly off:
   milliarcseconds when the dithers are 25 arcsec apart. When any shared fit
   was accepted the exposures are tied once more with the corrected detectors
   and steps 2 and 3 are repeated from there.
5. **A fit per detector and exposure, where its shift is significant.** On top
   of the shared fits, every detector of every exposure gets the fit of 3.4
   against the reference catalog (`exposure_fits = true`), accepted detector by
   detector by the same test as every per-detector fit: its shift against the
   shift's own standard error, from all of that detector's matches
   (`fine_min_significance`, or `exposure_min_significance` for these fits
   alone). Recorded per file as `ALGNXFIT` and `ALGNTSIG`. Why it is needed
   at all: agreement between the exposures is not absolute accuracy. Making
   common sources coincide turns a small scale or rotation error of the
   detector geometry into a position error of each exposure, of that error
   times the dither step; a dense catalog ties every detector of every
   exposure down directly and removes it (COSMOS-Web, 25 arcsec dithers,
   against COSMOS2025: 2.8 mas per detector with these fits, 3.8 without). A
   sparse catalog cannot, the shifts are not significant there, and the fits
   are not taken.

**Fallback, always to 3.1 to 3.4.** A visit of one exposure; an exposure that
shares fewer than `tie_min_matched` sources with the others (those are tried
among themselves first, so two separate pointings in one visit become two
groups); a visit whose joint fit fails. A visit with any pending pool is
re-solved as a whole, so its exposures always share one recipe.

**Why.** With a dense NIRCam-derived catalog the two ways agree to a fraction
of a milliarcsecond. With a sparse catalog (a first alignment to Gaia or Legacy
Surveys, 20 to 80 matches per detector) exposures fitted on their own ended 3.5
to 8 mas apart, against 0.5 mas when tied (measured on the `hst-feasibility` branch, its docs/hst/design.md section 8b).

Recorded per file: `ALGNNEXP` (exposures fitted together, 1 = on its own),
`ALGNTIE` (sources shared with the visit's reference exposure) and `ALGNXFIT`
(whether the per-exposure fits of step 5 were kept).

Note on 3.1: `pool_modules = true` is the package default now (both modules of
a channel are one pool); the per-module split is `pool_modules = false`.

---

## 4. Detection (`detect.py`)

`detect_sources` runs **SEP segmentation on the SNR map** (`sci/err`) with a
matched-filter Gaussian kernel — the *same recipe as the refcat build*, via the
shared `refcat/extract.py::sep_extract_sources` core — and returns windowed
`(x, y)` positions (0-indexed detector pixels, the gwcs / `tweakwcs`
convention) plus Kron `flux`/`fluxerr` and **calibrated AB magnitudes**
whenever the frame carries an AB zeropoint (`BUNIT = MJy/sr` + `PIXAR_SR`,
i.e. every jwst cal product): `mag = ZP − 2.5·log10(flux)` with
`ZP = −2.5·log10(PIXAR_SR·1e6/3631)` — the same surface-brightness ×
pixel-area conversion jhat uses. No aperture correction (irrelevant to the
wide mag windows, ill-defined for galaxies). `table.meta['mag_calibrated']`
records which regime a catalog is in; without a zeropoint, `mag` falls back to
the uncalibrated `−2.5·log10(flux)`.

**Centroid (`centroid_sigma`).** By default the position is `sep.winpos` on the
S/N map with a window that follows each source's half-light radius. With
`centroid_sigma > 0` it is a second `sep.winpos` on the science image with a
FIXED Gaussian sigma (detector pixels), started from the adaptive position: the
centroid of the core. The adaptive window weighs in the wings, so on an
asymmetric image its centroid is displaced from the core by an amount that
depends on the source and turns with the detector. On A2744 F444W (2026-11)
stacks of sources and of Gaia stars on single exposures showed an asymmetric
image on module B, and the epoch-pair offsets of the mosaics in 12″ cells went
from 15 mas to 3 mas at the 90th percentile with a 1.5 px window. Off by
default (0): measured on LW broadbands only.

**Why segmentation, not point sources.** The refcat is galaxy-based (SEP
segmentation of a mosaic), and the coarse gross-shift stage histograms *all*
image-side detections against it. A point-source finder (DAOStarFinder, the
original implementation) over a bright extended galaxy returns thousands of
*bright* spurious peaks — star-forming clumps and substructure — that trace
the same galaxy clustering as the refcat, so the 2-D offset histogram grows
clustering-scale peaks that can beat the true (0,0) peak inside
`coarse_searchrad`, dragging a well-pointed exposure tens of arcsec (the
COSMOS A2/A3 f277w misregistration: 13 exposures moved ~25–40″ onto a wrong
clustering peak). Detecting with the refcat's own recipe makes image-side
detections correspond to refcat entries by construction (refcat-match
fraction on the affected exposures: 22–31% → 87–91%; validated in
`scripts/claude/repro_batch.py`, 13/13 bad fixed, 10/10 good unchanged).

- **Per-filter kernel FWHM.** The matched filter should track the PSF core,
  which runs from ~F070W to ~F480M, so one `fwhm` is wrong across an exposure's
  SW+LW channels; `apply.py` keys detection off each member's filter via
  `psf_fwhm_by_filter`, falling back to the scalar `fwhm`.
- **DQ masking, not a magnitude guess.** `DETECT_DQ_BITS = DO_NOT_USE | SATURATED
  | NO_LIN_CORR` are masked before detection — a saturated or nonlinearity-
  uncorrected core corrupts both the position and the flux, and those are
  exactly the bright-star failures a magnitude cut can't catch.
- **Quality cuts:** `snr_min` (integrated `flux/fluxerr`, the refcat's own
  cut), `objmag_lim` (**calibrated AB window**, jhat's COSMOS value
  `[19, 28]`; skipped loudly when the frame has no zeropoint — an AB window on
  instrumental mags would cut everything), and an `edge` reject. No count cap
  on the align path — the full quality-selected catalog reaches the solve.
- **Pair-level brightness agreement** (`delta_mag_lim`, jhat's COSMOS value
  `[-3, 4]`): the matcher can additionally drop 1-NN pairs whose
  `image_mag − refcat_mag` falls outside the window. `tweakwcs` drops
  brightness columns when pooling, so image mags ride the surviving `id`
  column through an id→mag lookup the solve builds from calibrated catalogs.
  Pairs missing either mag are never punished. Off by default: refcat `mag`
  zeropoints are heterogeneous across build backends — enable per field when
  the refcat's photometry is trusted.

---

## 5. Provenance, idempotency, and staleness (`apply.py` + `orchestrate.py`)

**`CFP_ALGN` stamp.** Each accepted detector's primary header gets
`CFP_ALGN = "dof=<geom> res=<median-resid-arcsec> n=<n_matched> rc=<refcat-hash>"`
— per-detector and short enough to fit one 80-char FITS card (the pool-level
coarse shift/rot is logged once per pool, not stamped on every card). A rejected
exposure gets the sentinel `CFP_ALGN = NOT_ALIGNED`, with the rejected attempt's
own scalar diagnostics (`UNDEF` where it measured nothing, never an earlier
solve's values).

**`rc=` refcat hash.** `orchestrate._refcat_hash` is the first 8 hex of the refcat
file's SHA-256 — cheap, computed before the catalog is even loaded. Stamping it on
every solution makes the alignment self-describing about *which* reference produced
it.

**`ALGN_BAK`.** On first apply, the pre-align gwcs is stashed as an
ASDF-in-FITS `ALGN_BAK` image extension. An `--overwrite` re-solve reads *from*
`ALGN_BAK`, so re-running never composes a second correction on top of the first —
the solve is idempotent. align deliberately uses its **own** backup extension
rather than `wcs_shift`'s `WCS_BAK`: `wcs_shift` runs before align and backs up
the pre-*shift* WCS in `WCS_BAK`, so solving from `WCS_BAK` would discard the
manual offset. align solves from the current (post-`wcs_shift`) WCS and leaves
`WCS_BAK` untouched (the gwcs↔ASDF-in-FITS technique is shared with
`steps/wcs_shift.py`). The dependency also runs the other way: whenever
`wcs_shift` rewrites a WCS (a retuned rule re-applied with `--overwrite`, or a
new rule matching an already-aligned exposure), it scrubs `CFP_JHAT`/`CFP_ALGN`
and drops `ALGN_BAK` in the same write — the alignment was solved from the old
WCS, so it must re-solve rather than survive as a stale, trusted-looking stamp.

**Skip / re-solve.** The orchestration skip check (`_pending_pools`) + apply's
`_aligned_ok` treat a detector as done only if it carries a *completed,
non-rejected* `CFP_ALGN` whose `rc=` matches the **current** refcat hash. So on a
normal re-run (no `--overwrite`):

- an already-solved pool against the same refcat is **skipped**;
- a `NOT_ALIGNED` pool is **re-attempted** (the user may have retuned
  `[<field>.align]`) — the loud end-of-run warning (`_warn_not_aligned`) hands
  them the levers;
- a pool solved against a now-changed refcat (rc mismatch) or by an older,
  `rc=`-less generation is **re-solved**.

No `--overwrite` needed to retune params or swap the refcat; already-good work is
left alone.

---

## 6. Combine quarantine (`field.py::_quarantine_not_aligned`)

For an align-enabled field, only exposures carrying a real align solution (a
`dof=…` `CFP_ALGN`) enter the drizzle. Two failure modes are quarantined from the
combine — both would otherwise drizzle with a raw WCS, doubling
sources and defeating CR rejection:

- `CFP_ALGN = NOT_ALIGNED` — align tried and could not tie the exposure; retune
  and re-run, or force it in.
- **no `CFP_ALGN` at all** — align never solved it (never run, run over a
  different filter/tile subset, or the worker died). Because an align-enabled
  field replaces jhat's automatic solve, such an exposure has no automatic
  astrometric correction (at most a manual `wcs_shift` offset).

Quarantine is the single gate into the combine: a quarantined exposure gets no
combine flag file (`nircam/flags.py`), and the combine steps only see exposures
that have one.
Omitting data is never silent (it is surfaced with the fix), and never automatic:
`combine --include-unaligned` is the explicit opt-in to drizzle the raw-WCS
exposures anyway.

---

## 7. Reference catalog (`nircam/refcat/`)

One **shared, Gaia-tied** refcat per field (`[<field>.align].refcat`, a
`campfire-refcat-v1` ECSV in the field's astrometric-catalog dir), resolved once
by `_resolve_align_refcat` — there is no per-filter mapping (with the reference
step, section 11, the reference filters and the other filters use different
catalogs of one frame). This is the mechanism
that makes SW and LW register to the *same* frame: both channels' per-filter
invocations tie to one catalog, so cross-band registration comes for free from the
shared reference rather than from any SW↔LW coupling.

Positions are **proper-motion propagated to the exposure mid-time**
(`apply._propagate_refcat`, `refcat/motion.py`) before the footprint clip, when
the catalog carries the optional `ref_epoch`/`pmra`/`pmdec` columns; a pure-galaxy
(stationary) catalog and rows with non-finite PM are left in place per-row.
Exposure epoch comes from `EXPMID`/`MJD-AVG` or the mean of `EXPSTART`/`EXPEND`;
propagation fails open (align against catalog positions rather than reject).

The **footprint clip** (`footprint.clip_refcat_to_exposure`) restricts the
field-wide catalog (~550k rows for COSMOS) to the pool's detector-union sky polygon
plus a `ref_border_arcmin` margin, in a local gnomonic tangent plane. It is
deliberately a superset — the border doubles as an implicit pointing prior, so it
must exceed the acquisition error to be recovered (default 1.2′ ≥
`coarse_searchrad`). Over-inclusion is harmless (the robust fit rejects extras);
under-inclusion starves the solve. The clip fails open (keeps the full catalog) on
any geometry error — a per-pool worker must never crash the field.

---

## 8. Configuration (`[nircam.align]`)

All knobs live in `config_default.toml`; per-field overrides go in
`fields.toml [<field>.align]`.

| Knob | Default | Controls |
|------|---------|----------|
| `enabled` | `false` | Opt-in; off ⇒ the JHAT path runs unchanged |
| `refcat` | — | Field's Gaia-tied refcat filename (required when enabled; set in `fields.toml`) |
| `pool_modules` | `false` | `false`: coarse fit per module (A, B separate); `true`: pool both modules |
| `coarse_searchrad` | `70.0` | arcsec — gross-shift 2-D-hist radius (≥ max acquisition offset) |
| `refine_niter` | `3` | coarse match→fit→rematch iterations (recovers roll) |
| `d2d_max` | `1.5` | arcsec — drop 1-NN pairs farther than this (post gross shift) |
| `binsize_px` | `0.02` | offset-histogram bin (image px, JHAT value) |
| `gaussian_sigma_px` | `0.2` | histogram smoothing sigma (image px) |
| `rough_cut_px_min` / `_max` | `2.5` / `2.5` | clamp on the rough cut around the peak (px); min = max pins it (COSMOS config) |
| `nfwhm` | `2.5` | rough cut = `nfwhm` × peak FWHM before clamping |
| `hist_nsigma` | `3.0` | sigma-clip of the de-rotated offsets |
| `histocut_order` | `"dxdy"` | cut dx-vs-y first, or `"dydx"` |
| `slope_max` | `10/2048` | rotation-scan half-range, dimensionless (≈ ±0.28°) |
| `slope_nsteps` | `200` | rotation-scan steps |
| `delta_mag_lim` | unset | pair cut: keep `image_mag − refcat_mag` in this AB window (jhat COSMOS: `[-3, 4]`) |
| `objmag_lim` | unset | detection cut: keep this calibrated AB window (jhat COSMOS: `[19, 28]`) |
| `fine_fitgeom` | `"rshift"` | per-detector fine ceiling: `general` \| `rshift` \| `shift` |
| `fine_min_general` | `10` | ≥ this many 1-to-1 matches ⇒ allow `general` |
| `fine_min_rshift` | `4` | ≥ this ⇒ allow `rshift` |
| `fine_min_shift` | `3` | ≥ this ⇒ allow `shift`; below ⇒ keep coarse (= jhat's `minobj`) |
| `fine_min_significance` | `3.0` | a per-detector fit is taken when its shift exceeds this many standard errors (3.4) |
| `exposure_min_significance` | unset | the same bar for the per-exposure fits of 3.5 alone; unset ⇒ `fine_min_significance` |
| `tolerance` | `0.05` | arcsec — QA/reporting only (`within_tolerance` flag); gates nothing |
| `match_radius` | `0.5` | arcsec — 1-to-1 NN radius for residuals + fine match |
| `min_matched` | `6` | per-pool reject-to-NOT_ALIGNED floor (1-to-1 count) |
| `min_coverage_arcsec` | `5.0` | matched sources must span ≥ this (conditions rotation) |
| `ref_border_arcmin` | `1.2` | refcat footprint margin (≥ `coarse_searchrad`); arcmin |
| `max_residual_arcsec` | `0.1` | backstop: reject any detector whose final residual exceeds this |
| `snr_thresh` | `3.0` | per-pixel detection threshold on the SNR map |
| `minarea` | `15` | min connected pixels above `snr_thresh` |
| `deblend_nthresh` | `32` | SEP deblender: number of thresholds |
| `deblend_cont` | `0.001` | SEP deblender: min contrast |
| `snr_min` | `10.0` | drop sources below this integrated flux SNR (`flux/fluxerr`) |
| `fwhm` | `1.5` | fallback matched-filter kernel FWHM (px) |
| `edge` | `8` | drop detections within this many px of a border |
| `psf_fwhm_by_filter` | table | per-filter matched-filter kernel FWHM (F070W→F480M) |

(`nclip=3`, `sigma=3.0` are the σ-clip params passed through to `tweakwcs`.)

---

## 9. Retired vs jhat / tristars

- **jhat's automatic solve.** Replaced by `align` for opted-in fields; jhat's
  linear per-detector `rshift` behavior is reproduced (`fine_fitgeom="rshift"`
  default), its **matching algorithm is ported outright** (`histmatch.py`, §3.2),
  and its `to_fits_sip` GWCS serialization is preserved via
  `update_fits_wcsinfo`.
- **`tweakwcs.XYXYMatch` in the coarse path — retired.** Its pair enumeration
  (`stsci.stimage.xyxymatch`) sizes output by the detection count and dies with
  `MatchSourceConfusionError` on clustered extragalactic catalogs (39% of
  COSMOS LW exposures; JHAT solved 100%). The 2-D-histogram *initial-offset*
  idea it validated in the bake-off survives as the matcher's gross-shift
  stage; the enumeration does not. `XYXYMatch` remains only in the fine
  per-detector refit, where the local refcat is a subset of that detector's
  own one-to-one matches, so the overflow condition (#refs finding a partner >
  #detections) is impossible by construction.
- **The triangle matcher (`tristars`) — retired.** The earlier `align` drafts
  bootstrapped correspondences with a `tristars` triangle/asterism matcher
  (`matcher.py`); the coarse-matcher bake-off (`scripts/align_matcher_bakeoff.py`)
  showed the 2-D-histogram + iterate config recovers offsets to tens of arcsec and
  roll to ~1° at **97–100%** correct in realistic (contaminated) fields, while the
  `stimage` triangle matcher hard-crashes on sparse input. `matcher.py` was
  **deleted**, no code path uses `tristars` anymore, and the `pyproject.toml`
  pin is removed.
- **The rotation-scan wrapper (jhat's approach) — retired.** A brute-force roll
  scan around `XYXYMatch` (bake-off config C, what jhat does) was *worse* and
  ~**17× slower** than the plain 2-D-hist + iterate; the iterated rigid fit
  recovers the ~1° roll on its own.
- **The old "hierarchical joint solve".** The Layer-1/2/3 single cross-filter
  attitude design was never built. Its concurrency race across filters and its
  tile-union gap are moot: a per-filter (= per-channel) step has no cross-filter
  reach.

---

## 10. Open / future work

- **Real-data jhat A/B validation — still to run.** The bake-off that fixed the
  coarse defaults is *synthetic* (tangent-plane catalogs, no gwcs). The
  side-by-side comparison against jhat on real reductions is the remaining
  validation: per-detector RMS to Gaia, SW↔LW registration (do the two channels
  land on the same frame?), and source-doubling in the combined mosaic. Reference
  the intended harness `scripts/nircam_ab_astrometry.py` alongside the existing
  `scripts/align_matcher_bakeoff.py`. Until this is run on a spread of regimes
  (COSMOS/CEERS broad-band pairs, an F070W/F090W field, a crowded stellar field, a
  nebulous star-forming region, a narrow/medium LW pairing, tile-edge and
  missing-detector cases), `align` stays opt-in.
- **Magnitude-cut parity is implemented but default-off.** Detection mags are
  calibrated AB (§4), so jhat's `objmag_lim = [19, 28]` and
  `delta_mag_lim = [-3, 4]` transfer directly — but both default unset:
  DQ saturation masking already guards the bright end, and refcat `mag`
  zeropoints are heterogeneous across build backends. Enable them per field
  (e.g. COSMOS) where the refcat photometry is trusted; the consensus matcher,
  not the mag cuts, is what carries jhat's robustness either way.
- **Per-detector distortion fitting — deliberately not built.** A genuine SIP
  distortion solve (`fit_wcs_from_points(sip_degree=…)`) was considered and
  rejected: jhat doesn't do it (its SIP is a serialization, not a fit, §1), and a
  real distortion fit needs many well-distributed sources per detector — exactly
  what SW chips lack. Distortion stays a CRDS/SIAF calibration product. If
  cross-exposure residuals ever show stable per-detector/A↔B structure, that is a
  *calibration* signal (a SIAF-residual term learned across many dithers), not
  per-exposure freedom to add here.

## 11. The align phase, the two catalogs, and `refcat build`

**Phases.** Process, align, combine. Process is per-exposure calibration and
never aligns. `campfire deploy` should only take exposures whose `CFP_ALGN`
carries the hash of the catalog the config names (not yet enforced there).

**The align phase** (`orchestrate.run_align`), one filter at a time over the
whole field:

1. each visit is fitted to the catalog on its own (sections 3 to 5,
   `_run_align`);
2. with `tie_visits = true` (the default) the filter's visits are tied to each
   other and each takes one linear map (section 12, `_tie_filter`).

`tie_visits = false` stops after stage 1, which is the behaviour before the
tie: every visit keeps its own fit to the catalog.

**Two catalogs** (`orchestrate.align_catalogs`), both files in the field's
astrometric-catalog directory:

- `[<field>.align].absolute` (older name `refcat`): the external catalog
  (Legacy Surveys / Gaia / HSC) that places the field on the sky;
- `[<field>.align].reference`: optional, a denser catalog in the same frame.

Align uses the reference catalog when the config names one, otherwise the
absolute one. A named file that does not exist is an error; there is no
fallback on file presence, so which catalog the exposures are aligned to
follows from the config alone. The difference between the two cases is source
density and position precision, nothing else: the same phase runs.

**Position precision is stated, not measured.** The tie weights a stationary
catalog row by its position error: the row's `pos_err` (mas) when the catalog
has the column, else `[nircam.align.tie].sig_catalog` for the whole catalog
(60 mas, Legacy Surveys). Measured on A2744 F444W (27 visits): changing the
weight by a factor of two moves visits relative to each other by 0.25 mas
typically and 1 mas at worst for a built catalog, and by 0.7 mas typically and
4 to 5 mas at worst for Legacy Surveys.

**Detections are stored and reused.** The `ALGNCAT` table of an aligned
exposure is its detection list (pixel positions, fluxes), with a fingerprint
(`DETFP`) of what it was made from: the stamps of the process steps that set
the pixels, and the detection settings. A later solve reuses it when the
fingerprint matches (`apply._stored_detections`), so re-aligning costs the
fits and one write per exposure, not the detection.

**`cfpipe nircam refcat build`** (`orchestrate.build_reference_catalog`,
`refcat/reference.py`) makes a reference catalog from the field's own deepest
bands, as it has long been done by hand (align the LW bands to an external
catalog, drizzle, extract a catalog from the mosaic, merge, align everything
to that). It is explicit: no phase runs it. The reference filters
(`[nircam.align.build].filters`, used nowhere else) must already be aligned:

1. **Joint solve.** Their visits are tied together across the filters
   (section 12), against the absolute catalog, so the filters share one frame.
   The per-filter tie of the align phase cannot do that: a visit that only
   partly overlaps one band's footprint is misplaced by 2 to 7 mas where it
   does not overlap. The solution is one linear map per visit and filter,
   relative to where the exposures are; it is not written to the exposures.
2. **Internal combine**, on a scratch view of the field (`Field.scratch_view`,
   under `products/nircam_work/<field>/_reference/`): the view has its own
   combine flag files, each carrying its exposure's map, and the drizzle
   applies the map in memory (`flags.read_map`, `tiemap.corrected_wcs`). No
   exposure is written or copied, and nothing the ordinary combine reuses
   comes from here. User masks already on the exposures are honoured.
3. **Extract**, one fiducial tile at a time (every tile when none is
   declared): the reference filters are drizzled, stacked with
   inverse-variance weights (`reference.stack_mosaics`), the sources extracted
   (`refcat/extract.py`) and the tile's mosaics deleted, so a field of many
   tiles needs the disk and memory of one. An interrupted build resumes at the
   next tile.
4. **Merge** the tiles (`reference.merge_tiles`), then with the absolute
   catalog (`reference.merge_with_absolute`).

The build writes `<field>_reference.ecsv` and prints the config line that
names it; it does not edit the config. On the next `align` the catalog hash on
every stamp no longer matches, so every filter, the reference filters
included, is re-solved against it.

**The merge.** Absolute rows with a proper motion (Gaia stars) come first and
keep their catalog position and motion, so `align` still moves them to each
exposure's epoch; a star is saturated or has moved in the mosaics, so an
extracted source within `merge_radius` of one is dropped (`keep_stars`). Then
the extracted sources. Then the absolute rows with no extracted source within
`merge_radius` (mostly outside the mosaics), so a filter that reaches beyond
the reference filters still has something to align to. Each row carries
`pos_err`: `sig_extracted` (5 mas) for the extracted rows, `sig_catalog` for
the absolute rows; stars carry none (the tie uses their proper-motion errors).
The catalog's metadata records the counts and the median offset of the
extracted sources from the absolute rows they replaced.

**Why extract from the mosaics and not use the tie's solved positions.** The
tie holds what one exposure detects above S/N 50: on Abell 2744 it has 94% of
the sources above S/N 300 in the F444W mosaic, 26% of those at S/N 50-100 and
6% at 20-50. The stack of three full-depth mosaics gave 45,008 sources against
21,400.

**Large fields.** The catalog is one catalog for the field. With a supplied
reference catalog there is no build at all and filters can be reduced tile by
tile after a field-wide align. Recommended order: process a whole filter,
align it, combine tile by tile. If more of a filter is processed later, align
re-ties it (section 12) and combine rebuilds the mosaics whose inputs changed
(the manifest records each input's pixels, WCS and combine flags).

---

## 12. Visit tie (`tie.py`), stage 2 of the align phase

Stage 1 fits each visit to the catalog on its own, so two visits agree where
they overlap only as well as the catalog allows. With an absolute catalog
(Legacy Surveys galaxies at ~50 mas per source, a few tens of usable Gaia
stars) that left epoch-to-epoch offsets of 15 mas at the 90th percentile of
12″ cells on Abell 2744 F444W (27 visits over three years, 2026-11). The JWST
detections are good to a few mas each and overlapping visits share hundreds to
thousands of them; the tie uses those.

`tie.tie_field` solves all the visits it is given at once and returns one
linear map per *unit* (a visit in a filter). The align phase gives it one
filter (`_tie_filter`); `refcat build` gives it the reference filters
together.

**How the align phase applies it.**

- *What enters.* Every aligned exposure of the filter that the field has not
  excluded (skip list, reviewer exclusions). An exclusion therefore changes
  the tie; measured on A2744, leaving out the review-excluded exposures moved
  other visits by at most 0.04 mas, and the visit that contained them by 6 mas
  in one case and 0.04 mas in two.
- *Relative to stage 1, always.* A map is relative to the exposure's own
  per-visit fit. The map applied to an exposure is recorded in its header
  (`ALGNTIED`, `ALGNT*`); the next tie reads the detections at their pre-tie
  positions (`tie.read_exposure(untie=True)`, `tiemap.invert_on_sky`), solves
  from there, and compares each visit's new map with the one its exposures
  carry. The same inputs therefore give the same maps. (Tying from the
  already-tied positions does not: each pass moved every visit by a few
  tenths of a mas in a synthetic test, which would rewrite the whole filter
  on every change.)
- *Rewrite only what changed.* A visit is rewritten (`apply.apply_tie_map`)
  when its new map differs from the one it carries by more than
  `[nircam.align.tie].tolerance` (0.1 mas) anywhere on its sources. The others
  stay byte-identical, so their WCS hash, their combine flags and their
  uploaded copies stay valid.
- *When it runs.* Whenever something it depends on changed since the last tie
  of the filter: the set of exposures, the catalog, the tie settings
  (`_tie_fingerprint`, recorded with the unit table in
  `<astrom_cats>/tie/<field>_<filter>_tie_units.ecsv`), or a visit re-fitted
  in stage 1. Nothing is held fixed.
- *How it is written.* `tiemap.corrected_wcs` evaluates the map on a grid of
  the detector and fits the `tweakwcs` correction to those positions (checked
  to 0.01 mas). `ALGN_BAK` keeps the pre-align WCS, so a later stage-1 solve
  starts from the original and clears the map.

**The solve** (x and y independent, sparse normal equations):

| Term | Statement | Weight |
|---|---|---|
| unknowns | a linear map per *unit* (visit × filter; `unit = "module"` adds the module), a position per source, a position per (source, filter) when several filters are tied, a proper-motion error per catalog star | |
| ties | a unit's mean position of a source, moved by the unit's map, is the source's position in that filter | `sig_detection`/√n ⊕ `sig_floor` |
| chromatic | a source's position in a filter is its position | `sig_chromatic` |
| stars | a star detection, moved by the unit's map, is the catalog position **at the unit's epoch** plus the star's proper-motion error × years since the catalog epoch | `sig_star` ⊕ `sig_detection`/√n |
| star prior | a star's proper-motion error is zero | catalog `pmra_err`/`pmdec_err` ⊕ `sig_pm_floor` |
| galaxies | a source with a stationary catalog row is at the catalog position | the row's `pos_err`, else `sig_catalog` |
| prior | a unit's four matrix terms are zero | `sig_linear` per arcmin |

A catalog row is dropped when it is off by more than 2.5 times its error, or,
where the rows scatter by more than they quote, by more than 4 times that
scatter: the quoted error sets the weight of the rows without also deciding
how many of them are used.

Design points, each tied to a requirement:

- **No visit is the reference** and no instrument geometry, dither pattern or
  cross-filter geometry is assumed: every unit has its own six-parameter map
  and the relative frame comes from JWST–JWST ties alone. The catalog places
  the field and holds its low-order shape.
- **Stars at the exposure epoch.** Gaia stars move ~10 mas/yr; a solved
  position for a star would be wrong for every visit but one. They are not
  sources of the solve: each detection is compared with the catalog position
  propagated to that visit's epoch (`refcat/motion.propagate_to_epoch`). The
  per-star proper-motion error is solved, held by the catalog's quoted error, so
  a star seen by ten visits does not count as ten independent measurements of
  the frame. Only unsaturated stars are usable: a saturated core is masked and
  its fragments sit ~0.2″ off, which `star_radius` (0.08″) excludes. On A2744
  F444W that is 39 of 518 Gaia stars, at the faint end, with proper-motion
  errors that amount to 5–10 mas by 2023.
- **Several filters, one frame** (the build's joint solve). The chromatic term
  keeps same-filter ties the stronger ones.
- **Graceful where visits barely overlap.** A unit sharing fewer than
  `min_shared` sources with others is still solved, on its stars, its catalog
  rows and the prior, and is listed as `weak`.
- **Numerics.** Positions enter relative to each source's mean measured
  position. With raw tangent-plane coordinates (10⁶ mas) the normal equations
  lost precision and an isolated visit 30′ from the field centre moved by
  17 mas (`test_weak_unit_is_reported_and_still_placed_by_the_catalog`).
- **One simultaneous solve, not a chain.** Errors do not accumulate from visit
  to visit, and every visit is also held directly by the catalog rows and
  stars it contains. Designed for a large field, tested only on A2744 (about
  28 by 11 arcmin, 27 visits).

**Centroids.** The tie is only as good as the positions. `centroid_sigma`
(section 4) must be set for the tie to reach the numbers above: on A2744 the
narrow centroid, not the tie's map unit, was what brought the epoch-pair cells
from 15 mas to 3 mas.

**Defaults** are the recipe validated on A2744 LW broadbands: `pool = "visit"`,
`visit_fitgeom = "general"`, `visit_fine_fitgeom = "none"`,
`exposure_fits = false`, `centroid_sigma = 1.5`, `tie_visits = true`.

**Open.**

- *Short-wavelength detectors.* One map per visit cannot express offsets
  between the eight SW detectors. The starting point is the shared
  per-detector fit per visit (`visit_fine_fitgeom`), which is off by default;
  to be decided from the first test on SW data. `centroid_sigma` for SW is
  unmeasured.
- *Scale.* The tie has not been run beyond A2744's 27 visits per filter.
- *Reference filters after a build.* They end on the per-filter tie against
  the built catalog, not on the build's joint solve; the difference is
  unmeasured.
- A Dec zero-point shift of about -2.6 mas on A2744 is unexplained.

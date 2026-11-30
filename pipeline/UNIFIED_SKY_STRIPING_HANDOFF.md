# Unified sky + striping step — design handoff

Status: **design, not yet built.** This doc is the plan for merging the per-exposure
`striping` (1/f) and `sky` (pedestal) steps into a single **two-scale per-amp Gaussian-process**
background estimator, and records the architectural decisions that constrain it. 

## 1. What we're fixing

On problem exposures (e.g. `jw03990449001_13201_00001_nrca1`), after the current striping step two
residuals survive:

1. **A different DC pedestal in each amp-row** (the 4 amplifiers sit at slightly different levels).
2. **~100 px banding in the *row* direction**. ~73–88 % of it is
   **common-mode** across the 4 amps, but there is a real **amp-*dependent*** residual — each amp
   bands slightly differently.

Root cause: striping's 1/f GP runs at a **short length scale (ρ≈5 rows)** for fast row-to-row 1/f,
and the box-32 detrend excludes the ~100 px scale entirely. Nothing in the current chain models
the slow, amp-dependent banding and pedestal.

## 2. The architecture: who owns which spatial scale

Background removal is split across **two phases**: exposure-level and mosaic-level.
The new unified striping+sky step lives entirely in the **per-exposure (detector-coordinate)** 
phase and owns only detector-shaped background signal. Large-scale, smooth background stays 
deferred to the mosaic.

| spatial scale | structure | owner |
|---|---|---|
| few rows (ρ≈5) | 1/f readout striping | **unified GP** (short component) |
| tens–~100 rows (ρ≈20) | amp-row banding, incl. amp-*dependent* part | **unified GP** (long component) |
| whole-frame DC | per-amp DC steps **+** frame sky pedestal | **unified GP** (per-amp means, not de-meaned) |
| whole-field, celestial | true 2-D sky gradient / ICL / extended wings | **mosaic `SubtractBackground`** — leave it IN the exposure |

## 3. The two-scale GP

Extends the **existing** per-amp GP (`gp_striping.gp_amprow_offsets`, `celerite2` SHOTerm, Q=1/√2,
self-adapting `kernel_sigma`, `rho` = length scale **in rows**, a frozen hyperparameter). This is
**not greenfield** — striping already has an `estimator='gp'` path; the unified step reconciles with
it rather than replacing it. Two components fit per amp on a source-masked working copy:

- **short**, ρ≈5 rows → fast 1/f (what striping's GP does today);
- **long**, ρ≈20 rows → the slow amp-row banding + per-amp DC. The ρ sweep (8→300) found **ρ≈20 is the
  sweet spot**: removes the amp-dependent banding, and larger ρ doesn't reduce differential banding
  further while it *does* cost more source flux.

Because the fit is **per amp**, the long component captures the amp-*dependent* banding a common row
term cannot. Keep the per-amp offset means (don't globally de-mean) so the per-amp DC and the frame
pedestal are carried — see §5.

## 4. Striping-step `subtract_background` (config key, default on) → **DROP / subsume**

Currently, `striping.py` subtracts a frame pedestal + large-scale 2-D bg from a throwaway
copy (`fitdata`), measures 1/f on the flattened copy, then applies **only** the 1/f patterns to the
real SCI — so the pedestal + large-scale sky are effectively **added back** (never removed from
output).
- `striping.py:450` `fitdata -= pedestal` (fit copy only)
- `striping.py:463-466` `bkgd = fit_sky(bg_input, ...); fitdata -= bkgd` (fit copy only)
- `striping.py:505` `outsci = sci_before - horizontal - vertical` (pedestal + bkgd absent → added back)

**It exists solely because the *median* per-amp-row estimator can't represent a smooth gradient** —
without the pre-flatten, "a smooth gradient can't be represented by per-amp-row constants, so the
striping imprints amp-boundary steps." A GP with a bounded length scale represents smooth structure
**natively**, so the pre-detrend is unnecessary *and actively harmful*: pre-subtracting the
pedestal/large-scale bg from the fit input strips exactly the banding/pedestal signal the long-scale
GP component is meant to fit. **The GP subsumes this detrend** — you get its benefit (no amp-boundary
steps) for free, provided the GP jointly models per-amp DC (§5) and its ρ stays bounded (§2).

## 5. The constraint you must NOT break: inter-exposure sky-matching

**There is no skymatch.** JWST `SkyMatchStep` is disabled everywhere (`resample.py:132`,
`outlier.py:232`) and the orchestrator-level one was deleted as a proven no-op. Inter-exposure sky
matching is owned **entirely** by the **per-exposure DC pedestal** (today: `sky_step`'s scalar)
zeroing each frame to a common level before drizzle.

⇒ **The unified GP must still emit and subtract a per-exposure DC term.** If it's band-limited and
leaves the DC floating (the way `fit_row_term` deliberately does with `highpass=80`), nothing
downstream zeroes the frames, the mosaic can't recover per-frame offsets after combination, and
overlapping exposures enter the drizzle at different sky levels — inflating noise/depth in the
overlaps. Concretely: keep the GP's per-amp offset **means** (don't globally de-mean), so per-amp DC
+ frame pedestal ride along and are subtracted from the output.

So the unified step removes `{1/f, amp-row banding, per-amp DC, frame pedestal}` and **leaves**
`{large-scale sky}` for the mosaic. The background median (pedestal) should be 0 in each exposure 
for skymatch.

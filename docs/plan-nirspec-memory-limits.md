# Plan: per-step memory limits for the NIRSpec pipeline

Written 2026-12-08 on branch `memory-limits`. Temporary, like everything in `docs/`. Scope:
`cfpipe nirspec` only (NIRCam, MIRI and Roman are out of scope, though the shared helper is
designed so they can adopt it later). Status: plan revised 2026-12-08 for the sampling
campaign (§4); the measurement harness is built and smoke-brung-up, no campaign runs yet.

## 1. Where things stand

- One knob today: `--processes/-p` (default 1) is added by `processing_options`
  (`pipeline/campfire_pipeline/nirspec/cli.py:64`), passed as the same `n_processes` to every
  stage of `cfpipe nirspec run` (`cli.py:684`), and taken individually by the `stage1`,
  `stage2a`, `stage2b`, `stage3`, `zfit`, `linefit` and `detect-stuck` commands. It sometimes
  overloads memory; there is no cap.
- Parallelism runs through `common/parallel.py:dispatch` (Linux: forkserver with preloaded
  modules; macOS: spawn with jemalloc). Two exceptions:
  - `linefit_stage.py:587` uses a raw `multiprocessing.Pool`, not `dispatch`;
  - `redshift_fitting.py:722-727` is serial — `-p` there only sets `numba.set_num_threads`
    (the `Pool` import at line 526 is unused).
- There is no memory measurement anywhere in the pipeline (no `psutil`, no `resource`).
- Memory overloads are known history: `parallel.py`'s docstring records the fork-time ENOMEM
  problem that motivated the forkserver start method (commit `7122b573`).
- Config is parametric only; `--overwrite` and `--processes` are CLI-only
  (`pipeline/AGENTS.md`). `-mem` follows the same rule: CLI-only, never in config.

## 2. Decisions taken (owner, 2026-12-08)

| Decision | Detail |
|---|---|
| Budget semantics | Steps run serially inside a call, so **each step gets the full `-mem` budget**; no carry-over between steps. |
| `-p` and `-mem` together | `-p` stays the requested maximum; actual workers per step = `min(-p, budget-derived)`. `-mem` alone changes nothing (`-p` defaults to 1 → serial). |
| zfit | Stays serial. Its memory use is very low and it is **not** part of this upgrade; `-mem` is accepted there for uniformity but inert (logged once when set). |
| Profiles | **Static**, measured and shipped with the package. Adaptive/runtime measurement is future work (§7). |
| Safety margin | Support **both** expressions: a percentage of the budget or a fixed GB headroom, through one option. |
| Oversized task | If one task of a step does not fit the budget: **warn and run serial**. |
| `-mem` surface | Applies to the individual stage commands too, exactly like `-p`. |
| Measurement strategy (2026-12-08) | **Sampled campaign, no full chains** (owner): stage1 = one file per size class; stage2a = one file per grating type; owner supplies full pre-computed stage1+stage2a products afterwards; stage2b/3 measured on a handful of objects per observation. See §4. |

## 3. Steps to budget (every parallel dispatch site in the NIRSpec path)

Stable step IDs, used in profiles and in the log line each step prints:

| Step ID | Call site | Worker |
|---|---|---|
| `stage1.detector1` | `stage1.py:79` | Detector1Pipeline per uncal (`run_stage1_single_uncal`) |
| `stage1.bkgsub` | `stage1.py:110,118` | background subtraction per rate file |
| `stage2a.spec2` | `stage2.py:287` | Spec2Pipeline per rate file (`run_stage2a_single_rate`) — the heaviest step |
| `stage2a.fix_units` | `stage2.py:303` | `fix_units` per canonical |
| `stage2a.resample` | `stage2.py:309` | `resample_single_exposure` (s2d) |
| `stage2a.plots` | `stage2.py:318` | `plot_stage2a_results` per source |
| `stage2a.stuck` | `stage2.py:331` | `detect_stuck_shutters` |
| `stage2b.bkgsub` | `stage2.py:471` | nodded bkgsub per bkg_group (`run_stage2b_single_slitlet`) |
| `stage2b.stamp` | `stage2.py:481` | `stamp_exp_group_single` |
| `stage2b.plots` | `stage2.py:494` | optional bkgsub plots |
| `stage3.spec3` | `stage3.py:173` | Spec3Pipeline + extraction per source/grating |
| `stage3.optext` | `stage3.py:182` | `opt_ext_single_source` |
| `stage3.combine` | `stage3.py:210` | `combine_per_eg_spectra` (only `combine_method='1d'` with >1 exp group) |
| `detect-stuck.*` | `cli.py:388,391,454` | resample, detect, plots (same workers as the stage2a steps) |
| `linefit.fit` | `linefit_stage.py:587` | raw Pool → migrate onto `dispatch`, then budget like the rest |

Out of scope: `summary` (serial), `zfit` (serial, decision above).

## 4. Phases

### Phase 1 — Measurement campaign (revised 2026-12-08: sampling, no full chains)

The harness is built: `pipeline/scripts/measure_nirspec_memory.py` + `campfire_mem_worker.py`
run the real stage functions with `common.parallel.dispatch` replaced by a measuring
dispatcher — every task runs in a fresh forkserver worker (`processes=1`,
`maxtasksperchild=1`, `chunksize=1`) and records that worker's kernel-tracked peak RSS
(VmHWM), so each peak belongs to exactly one task and includes the preload baseline as in
production. One scratch root per observation (`/home/ataylor/campfire-memory-lab/<obs>/`:
`raw` symlinked read-only, `config/`, `reference/`, `cache/` copied, `products/` empty);
the real tree is never written.

The campaign samples instead of running full chains (owner decision):

**Run A — stage1 + stage2a samples (all four observations, parallel roots).**

1. Inventory every uncal of the observation with a read-only header sweep: size, GRATING,
   FILTER, NINTS, NGROUPS (all present in the primary header).
2. Curate the sample, owner-approved before running: the **largest** file per size class
   plus at least one per (grating, filter) combination — 2–4 files per observation. The
   worst-case (largest) file is what the budget cares about; mid sizes feed the scaling fit.
3. Narrow the sample's root-local `config/observations.toml` copy: replace the observation's
   `files` globs with `<uncal-prefix>*` for each chosen file (e.g.
   `jw06368044001_03101_00002_nrs1*`). The trailing `*` lets one pattern serve all three
   discovery globs — uncal (`prefix*_uncal.fits`), rate (`prefix*_rate.fits`) and canonical
   (`prefix*.fits`, filtered by the `_nrs[12]_<source>.fits` regex) — while never matching
   other exposures. Everything else — per-observation stage overrides
   (`extend_g140m_g235m` etc.), programs, fields — stays exactly as in the real
   observations.toml. The real tree is untouched.
4. Run the harness `--stages stage1,stage2a` per root (four staggered background jobs).
   Stage1 measures `stage1.detector1` on the sampled uncals and `stage1.bkgsub` on the rate
   files those runs produce (same size classes, no extra work); stage2a measures
   `stage2a.spec2` on the corresponding rates plus the per-file steps (`fix_units`,
   `resample`, `stamp`, `plots`, `stuck` on the PRISM files) from the same canonicals.
   Output: per-step peaks **and** peak-vs-cube-size scaling data for `stage1.detector1`.
   Expect ~1–2 h per observation, parallel.

**Handoff — owner supplies full pre-computed stage1+stage2a products.** Run B's inputs
need complete canonical sets: stage2b requires full nod pairs per source and stage3
requires stage2b's `CFP_BKG` output, which Run A's single-file samples cannot guarantee.
Requirements on the supplied products (to confirm with owner):

- Generated by the current dev code with the config the measurements use (package defaults,
  CRDS `jwst_1614.pmap`); stage2b/3 gating reads `CFP_*` cards and schema versions, so
  mismatched provenance would trigger re-runs or refusals.
- A full reduction's `products/nirspec/<obs>/` tree for the two Run B observations
  (`capers_egs_p1`, `aurora_gdn`), delivered to a path on this machine that can be copied
  into the roots.
- After delivery: verify ingestion (discovery counts, `CFP_BKG`/`SRCFLUX` cards, schema),
  then restore those two roots' `observations.toml` copies to the full globs (Run B
  discovers whole-observation file sets and filters by source). The spurs_egs/uncover2
  roots stay as they are, unused.

**Run B — stage2b + stage3 on a handful of objects, `capers_egs_p1` + `aurora_gdn` only
(owner decision, 2026-12-08).** The two cover both configuration classes — capers is
PRISM-only, aurora carries `extend_g140m_g235m = true` and spans G140M/G235M — so
spurs_egs (aurora's config) and uncover2 (capers' config) would be redundant.

1. Choose ~5–10 source IDs per observation spanning the grating types, including at least
   a couple with ≥2 exposure groups (otherwise `stage3.combine` never fires: it runs only
   under `combine_method='1d'` with multiple exp groups). Owner-approved.
2. Harness gains a `--source-ids` pass-through (stage2a/2b/3 already accept source lists;
   mirrors `cli.run`). Run `--stages stage2b,stage3 --source-ids ...`, then the
   `--stage3-combine-method 1d --overwrite` pass for `stage3.combine`.
   Output: `stage2b.*` and `stage3.spec3/optext/combine` profiles.

**Run C — optional, later.** `linefit` on Run B's spec files (separate command, raw Pool;
measured when it is migrated onto `dispatch`, or with a dedicated pass).

Still out of scope: `zfit`, `summary` (serial), and the macOS side (profiles are measured on
Linux; macOS inherits the same numbers as a conservative starting point — noted in the
profile file, not solved).

**Status (2026-12-08).** Run A completed (14:31–15:50, four parallel roots): 2,705 task
records across all eight step IDs, zero unmapped. Results: `docs/runA-results.md` (+ `.json`),
the snapshot of `/home/ataylor/campfire-memory-lab/results/` (raw JSONL stays per-root;
`summarize_run.py` re-summarizes whatever stages are present, Run B included).
Headlines: `stage1.detector1` peaks scale with the cube — 8.1 GB on 157–170 MB PRISM uncals,
27.6 GB on aurora's 4.3 GB G235M (roughly a 6 GB baseline plus ~5 GB per GB of uncal);
`stage1.bkgsub` ≤ 1.2 GB; `stage2a.spec2` ≤ 2.1 GB (barely scales); the row-keyed steps
(`fix_units`, `resample`, `stamp`, `stuck`, `plots`) are baseline-weight (≤ 272 MB).
Two notes: `stage2a.stamp`/`stuck` have no spurs/aurora samples (those runs died at the
plots step first) — accepted, both are program-independent baseline-weight steps; and
`plots.py:368-369` crashes on sources with degenerate data (MAD == 0 empties the 10σ mask,
`ZScaleInterval` raises) — 5 sources, out of scope for this work per owner. Run B awaits
the owner's supplied products (scoped to `capers_egs_p1` + `aurora_gdn`, owner decision
2026-12-08).

### Phase 2 — Static profiles

- Run A/B records land as JSONL per root (`<lab>/<obs>/results/<obs>.jsonl`: one record per
  task — step, call, label, input sizes, peak RSS, wall time — plus run/stage metadata). A
  small builder turns them into `campfire_pipeline/data/memory_profiles.json` (package data;
  the file carries its measurement metadata). Per step: `base` (process floor incl. preloads),
  `per_task` (the measured worst-case task peak), optional `scale` factors (from Run A's
  peak-vs-cube-size sweep), and the jwst/stcal pins it was measured under.
- Re-measure when `jwst==3.0.0` / `stcal==1.21.0` pins change (the profile metadata makes a
  stale file visible); no CI guard needed.

### Phase 3 — Resolution helper

New `pipeline/campfire_pipeline/common/` module (name TBD, `memory.py`), zero-dependency:

- Parse `-mem XG` (integer GB; also accept a bare integer as GB) → bytes.
- Parse the margin: `N%` of budget or `NG` headroom — one option, both forms (§2). Proposed
  default: 10% of budget; confirm at implementation.
- `resolve(step, max_p, budget, margin)`:
  `effective = budget − margin`; `n = min(max_p, max(1, floor(effective / per_task)))`;
  if `per_task > effective`, warn once and return 1 (serial).
- A small policy object (max `-p`, budget, margin, profiles) built once in the CLI and passed
  into stage functions as an optional kwarg; `None` policy keeps today's behavior exactly.
  `dispatch`'s signature is unchanged — resolution happens at the orchestration call sites,
  which log the decision, e.g. `stage2a.spec2: 6 workers (16G budget − 10% margin, ~2.4G/task)`.

### Phase 4 — CLI plumbing

- `--memory/-mem` added next to `--processes` in `processing_options`, so `run`, the
  individual stage commands, `detect-stuck` and `linefit` all accept it (§2). CLI-only;
  `cfpipe config` unchanged.
- `run` builds the policy and threads it to every stage; the two Pool/serial exceptions are
  normalized as in §3 (linefit onto `dispatch`; zfit untouched).
- Without `-mem`, behavior is byte-identical to today (parity is a test, §5).

### Phase 5 — Tests, validation, docs

- Unit tests: `-mem` and margin parsing; `resolve` edge cases (budget below one task → warn +
  serial; budget above what `-p` allows → `-p`; unknown step; margin as % and GB).
- Parity test: no `-mem` → resolved worker counts equal `-p` everywhere.
- Manual validation on a real observation with a deliberately tight budget: log shows reduced
  per-step counts, run completes without OOM.
- `pipeline/CHANGELOG.md` entry under Unreleased — Infrastructure (PATCH): worker-count
  selection only, no scientific output change (confirmed by the parity check).
- `pipeline/README.md`: usage lines for `-mem`.

## 5. Order of work

1. **Run A** (needs owner's OK on the sample list): inventory sweep → curated, narrowed
   `observations.toml` copies → four staggered sampling jobs → stage1+stage2a records.
2. **Handoff**: owner supplies full stage1+stage2a products for the two Run B observations;
   verify ingestion; restore those roots' full globs.
3. **Run B** (needs owner's OK on the source list): `--source-ids` pass-through in the
   harness → stage2b+stage3 on the handful → 1d-combine pass.
4. Helper module + unit tests (no behavior change).
5. Profile builder over the JSONL records → `memory_profiles.json`.
6. CLI plumbing: `-mem` parsing, policy threading, per-call-site resolution + logging.
7. linefit's raw Pool → `dispatch` (Run C measurement rides along or follows).
8. Validation runs and parity tests; README + changelog.

Steps 4–8 are implementation and can start before Run B lands; 1–3 produce the numbers.

## 6. Unknowns

- Whether `per_task` varies enough with observation depth (uncal nints/ngroups) that a
  constant underestimates for large ones — Run A's size sweep settles this; the `scale`
  factors exist for it.
- The supplied products' provenance: code version and config they were generated under
  (must match the measurement config, or the gating cards disagree — owner to confirm).
- Whether the parent's growing RSS (stage2a result accumulation) approaches the budget on
  large observations; if so the accounting needs a parent term beyond the measured baseline.
- The margin default (proposed 10%) and whether `-mem` should also accept MB for tight
  budgets — implementation detail, owner's call.

## 7. Future work (not this upgrade)

- **Adaptive limits:** replace the static table with runtime measurement — poll worker RSS
  during a step and throttle/throttle-up mid-step, or self-measure per step on first use. The
  policy object and `resolve` signature are kept so profiles can be swapped for measurements
  without touching call sites.
- Adoption by NIRCam, MIRI and Roman: the helper lives in `common/` and `dispatch` is shared,
  so those instruments opt in step-by-step later.
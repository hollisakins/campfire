# Plan: per-step memory limits for the NIRSpec pipeline

Written 2026-12-08 on branch `memory-limits`. Temporary, like everything in `docs/`. Scope:
`cfpipe nirspec` only (NIRCam, MIRI and Roman are out of scope, though the shared helper is
designed so they can adopt it later). Nothing in this plan has been started.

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

### Phase 1 — Measurement harness

`pipeline/scripts/measure_nirspec_memory.py`:

- Runs one step's worker function at a time against a reference observation, sampling the
  worker's peak RSS (`/proc/<pid>/status` VmHWM polling; stdlib only, no new dependency) plus
  the parent baseline after imports and the forkserver helper's cost.
- Records the parent's own peak during the step (stage2a accumulates results in the parent;
  CRDS prefetch is a serial parent-side spike before dispatch).
- For steps whose memory scales with task size, measures the coefficient: `stage1.detector1`
  against uncal cube size (ngroups × nints, readable from headers) is the known case; check
  the rest against slitlet count and spectrum count.
- Emits the profile file with its measurement metadata: date, host, jwst/stcal pins,
  observation used, platform. Profiles are measured on Linux (production); macOS differs
  (spawn + jemalloc) and gets the same numbers as a conservative starting point — noted in
  the file, not solved.
- Experiments run with `CAMPFIRE_ROOT` pointed at a scratch directory (repo rule); real-data
  observations only under owner supervision. Reference observation(s): to be named by owner
  (want one typical and one large/deep).

### Phase 2 — Static profiles

- `campfire_pipeline/data/memory_profiles.json` (package data, regenerated by the Phase 1
  script; the file carries its measurement metadata). Per step: `base` (process floor incl.
  preloads), `per_task` (peak per worker task), optional `scale` factors, and the
  jwst/stcal pins it was measured under.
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

1. Helper module + unit tests (no behavior change).
2. Measurement script + profile data (needs owner's reference observations).
3. CLI plumbing: `-mem` parsing, policy threading, per-call-site resolution + logging.
4. linefit's raw Pool → `dispatch`.
5. Validation runs and parity tests.
6. README + changelog.

## 6. Unknowns

- Which observations to measure on, and whether `per_task` varies enough with observation
  depth (uncal ngroups/nints) that a constant underestimates for large ones — Phase 1 settles
  this; the `scale` factors exist for it.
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
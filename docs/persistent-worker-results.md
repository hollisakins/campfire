# Persistent-worker check — do long-lived pool workers outgrow `per_task_mb`?

Follow-up to the PR #787 review: the profiles were measured one task per fresh
worker (`maxtasksperchild=1`), but production `dispatch` keeps each pool worker
for the whole call. This run measures the same tasks both ways.

Records: `docs/persistent-worker-results.jsonl` (fresh and persistent runs, one
`run_meta` each). Harness: `measure_nirspec_memory.py --worker-mode persistent`
(commit d5d6f16). Plan: `docs/plan-nirspec-memory-limits.md`.

## Setup

- CAPERS obs 22 (`jw06368022001*`, PRISM, 12 uncals of 0.151 GiB, one MSA
  config), public, package-default config, observation entry `capers_o022`.
- jwst 3.0.0, stcal 1.21.0, CRDS `jwst_1614.pmap`; 4 cores, 16 GB, Python 3.13.
- **Fresh**: every task in a new forkserver worker (the profile method).
  **Persistent**: one worker runs every task of the dispatch call in order;
  before each task it records its RSS (memory carried from earlier tasks) and
  resets VmHWM (`/proc/self/clear_refs`), so each peak is that task's own peak
  in a used worker.
- stage1 complete (12 + 12 tasks each way). stage2a.spec2 paired on the first
  5 rate files (~15 min/task; both runs hit the session's 2 h cap). The two
  runs overlapped in time on the same machine: that changes wall time, not
  per-process peaks.

Sanity check: fresh detector1 peaks (8134–8182 MiB) match the shipped profile's
0.159 GiB points (8179–8189 MiB).

## Results (MiB)

| step | n | worst fresh | worst persistent | carried RSS | shipped `per_task_mb` | behavior |
|---|---|---|---|---|---|---|
| `stage1.detector1` | 12 | 8182 | 8178 | flat ~482 | 27574 | no growth |
| `stage1.bkgsub` | 12 | 1250 | 1335 | ~930, flat after task 3 | 1375 | +7%, plateaus |
| `stage2a.spec2` | 5 | 2090 | 3180 | 727 → 1829, +~275/task | 2116 | **linear growth** |

`stage2a.spec2`, per task in the persistent worker:

| seq | rate file | fresh peak | persistent peak | Δ | RSS after |
|---|---|---|---|---|---|
| 1 | `_03101_00002_nrs1` | 2090 | 2083 | −7 | 727 |
| 2 | `_03101_00002_nrs2` | 2009 | 2332 | +323 | 976 |
| 3 | `_03101_00003_nrs1` | 2060 | 2630 | +570 | 1275 |
| 4 | `_03101_00003_nrs2` | 2034 | 2882 | +848 | 1531 |
| 5 | `_03101_00004_nrs1` | 2082 | 3180 | +1098 | 1829 |

detector1, bkgsub: a used worker's peak tracks the heaviest task it has seen
(a lighter NRS2 detector1 task peaks ~40 MiB higher after an NRS1 one), but
never climbs past it by more than allocator noise. bkgsub's +85 MiB over the
worst fresh peak stays under its shipped `per_task_mb` here; on the observation
that set 1375 it would reach ~1460.

spec2 retains ~275 MiB per rate file and does not plateau over 5 tasks. Each
task runs `Spec2Pipeline` once per source (173 per rate file here), so that is
~1.6 MiB kept per pipeline call; the NIRSpec code has no module-level caches, so the
retention is likely in jwst/stpipe/astropy. Not root-caused.

## What it means for `-mem`

A spec2 worker's peak is about `per_task + 0.27 GiB × (tasks it has run − 1)`,
so the overrun grows with rate files per worker, not with the budget. Example:
`-mem 16G` → 13.6 G effective → 6 spec2 workers at 2.07 G; on 36 rate files
each worker runs 6 tasks and peaks near 3.4 G, ~20 G in total. The same
retention already affects `-p` runs without `-mem`; the budget just does not
model it.

Fixes considered: `maxtasksperchild=1` for the step (applied, below); finding
and releasing the retained objects upstream (would also help serial runs; not
attempted); folding growth into `per_task_mb` (does not work: it depends on
tasks per worker, which the resolver does not know). `stage3.spec3` calls
`Spec3Pipeline` once per source and may retain memory the same way; not
measured.

## Fix: `maxtasksperchild=1` for `stage2a.spec2` — verification

`dispatch(..., maxtasksperchild=1)` replaces each worker after one task and
hands tasks out one at a time (`chunksize=1`; the pool counts a chunk as one
task). Only the stage2a Spec2 call uses it. Records:
`docs/spec2-restart-verification.jsonl` (spec2 task records, every dispatch
record, run metadata, the 24-worker stress results). Harness:
`--worker-mode production` (the real `dispatch` at the stage's `-p`;
`--maxtasksperchild none` forces long-lived workers for the A/B; a sampler
sums the RSS of all pool workers).

**Full stage2a, CAPERS obs 22, `-p 4`, all 173 sources** (12 rate files, 3 per
worker):

| `stage2a.spec2` | restart per rate file | long-lived workers |
|---|---|---|
| dispatch wall | 3581 s | 3577 s |
| summed task wall | 13 895 s | 13 829 s |
| worker pids | 12 | 4 |
| worst worker peak | **2084 MiB** | 2625 MiB |
| worst RSS carried into a task | **85 MiB** | 1021 MiB |
| peak summed RSS of the pool | **7060 MiB** | 8433 MiB |

Wall time is unchanged (0.1%); per-round task times differ by up to ~8%
between the runs, but round 1 (fresh workers in both) already differed by
~6%, so that is run-to-run noise on this machine. Every restarted worker peaks
at the fresh-worker profile (2028–2084 MiB). The other stage2a steps keep
long-lived workers and are unchanged within noise (resample 744 vs 786 s,
plots 68 vs 72 s; same per-worker peaks). The restart run also made a second
12-task spec2 call (100 s): the first full run after the short benchmarks
re-extracted sources for newly detected stuck shutters - run order, not the
restart, and excluded above.

**Short tasks** (6 sources per rate file, `-p 4`, order site/none/none/site):
spec2 dispatch 155 s with restarts vs 128 / 147 s without (the first site run,
229 s, was a cold start). That is ~6 s per restarted task: work a fresh worker
redoes inside the task (jwst lazy imports, per-process CRDS setup), visible on
~50 s tasks and lost in the noise on full ones.

**24 workers** (`docs/spec2-restart-stress24.py`: real `dispatch`, forkserver with the production
preloads, synthetic task = 200 MB transient + 50 MB retained per task, 2 s):

| run | wall | worker pids | worst worker | pool peak |
|---|---|---|---|---|
| 96 leaky tasks, long-lived | 9.3 s | 24 | 484 MB | 11.6 GB |
| 96 leaky tasks, `maxtasksperchild=1` | 9.3 s | 96 | 334 MB | 8.0 GB |
| 480 × 0.2 s no-op, long-lived | 4.1 s | 24 | 83 MB | 2.0 GB |
| 480 × 0.2 s no-op, `maxtasksperchild=1` | 4.4–4.5 s | 480 | 83 MB | 2.0 GB |

At 24-way concurrency the restart keeps every worker at its one-task
footprint, never runs more than 24 workers at once, and costs ~20 ms of worker
time per restart (forking from the preloaded forkserver is cheap).

**Not run here:** real spec2 at `-p 24` (this box has 4 cores and 16 GB; 24
spec2 workers need ~50 GB). On a large machine, with an observation of at
least ~48 rate files so each worker sees several:

    python pipeline/scripts/measure_nirspec_memory.py --root <scratch root> \
        --obs <obs> --stages stage2a --worker-mode production --processes 24 \
        --overwrite --out <root>/results/p24_site.jsonl
    # then the A/B: same command with --maxtasksperchild none --out .../p24_none.jsonl

Compare the `dispatch` records for `stage2a.spec2#call1` (wall,
`aggregate_peak_rss_kb`) and the per-pid maximum of the task `peak_rss_kb`.

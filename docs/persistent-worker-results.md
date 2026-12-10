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

Candidate fixes (not applied; owner's call):

1. `maxtasksperchild=1` for `stage2a.spec2` in `dispatch` (worker restart cost
   is seconds against ~15 min tasks; forkserver preloads keep it cheap). Makes
   the fresh-worker profile exact for the step. Likely also wanted for
   `stage3.spec3` (one `Spec3Pipeline` call per source, not measured here).
2. Find and release the retained objects upstream (a fix that also helps
   serial runs).
3. Folding growth into `per_task_mb` does not work: it depends on tasks per
   worker, which the resolver does not know.

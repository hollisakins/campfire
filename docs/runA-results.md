# Run A results — NIRSpec memory measurement campaign

Generated 2026-12-08T16:09:54-06:00 from the per-root JSONL records of `measure_nirspec_memory.py` (harness commit 933e1574, reduction 1.0.6.dev33+g933e157). Plan: `docs/plan-nirspec-memory-limits.md`.

## Runs

- machine: 24 cores, Linux-7.0.0-43-generic-x86_64-with-glibc2.43, python 3.12.13
- CRDS context `jwst_1614.pmap` at `/home/ataylor/crds_cache/jwst_ops`; package-default config

| obs | stages | files | start | end | exit |
|---|---|---|---|---|---|
| aurora_gdn | stage1,stage2a | 3 | 2026-12-08T14:37:08-06:00 | 2026-12-08T15:50:37-06:00 | 1 |
| capers_egs_p1 | stage1,stage2a | 2 | 2026-12-08T14:31:08-06:00 | 2026-12-08T15:30:32-06:00 | 0 |
| spurs_egs | stage1,stage2a | 3 | 2026-12-08T14:35:08-06:00 | 2026-12-08T15:39:39-06:00 | 1 |
| uncover2 | stage1,stage2a | 2 | 2026-12-08T14:33:08-06:00 | 2026-12-08T15:28:42-06:00 | 0 |

**Totals:** 2705 task records, 8 steps, 0 unmapped, 5 failed.

## Per-step peak RSS (MB)

| step | n | ok | failed | max | mean | median | p95* | wall max/mean (s) | obs |
|---|---|---|---|---|---|---|---|---|---|
| `stage1.bkgsub` | 10 | 10 | 0 | 1,232 | 1,087 | 1,006 | — | 57 / 39 | aurora_g, capers_e, spurs_eg, uncover2 |
| `stage1.detector1` | 10 | 10 | 0 | 27,573 | 11,506 | 9,237 | — | 1,116 / 418 | aurora_g, capers_e, spurs_eg, uncover2 |
| `stage2a.fix_units` | 689 | 689 | 0 | 89 | 86 | 86 | 88 | 0 / 0 | aurora_g, capers_e, spurs_eg, uncover2 |
| `stage2a.plots` | 505 | 500 | 5 | 238 | 180 | 170 | 220 | 2 / 1 | aurora_g, capers_e, spurs_eg, uncover2 |
| `stage2a.resample` | 689 | 689 | 0 | 272 | 249 | 245 | 267 | 9 / 5 | aurora_g, capers_e, spurs_eg, uncover2 |
| `stage2a.spec2` | 14 | 14 | 0 | 2,116 | 1,914 | 1,895 | — | 1,043 / 437 | aurora_g, capers_e, spurs_eg, uncover2 |
| `stage2a.stamp` | 399 | 399 | 0 | 88 | 87 | 88 | 88 | 0 / 0 | capers_e, uncover2 |
| `stage2a.stuck` | 389 | 389 | 0 | 86 | 86 | 86 | 86 | 0 / 0 | capers_e, uncover2 |

\* p95 only for n ≥ 50.

## `stage1.detector1` per file

| obs | file | input MB | peak MB | wall (s) | call |
|---|---|---|---|---|---|
| aurora_gdn | jw01914002001_03101_00001_nrs1_uncal.fits | 1,311 | 12,134 | 544 | stage1.detector1#call1 |
| aurora_gdn | jw01914002001_09101_00002_nrs2_uncal.fits | 4,260 | 27,573 | 1,116 | stage1.detector1#call1 |
| aurora_gdn | jw01914002002_03101_00001_nrs1_uncal.fits | 2,228 | 15,224 | 615 | stage1.detector1#call1 |
| capers_egs_p | jw06368044001_03101_00004_nrs2_uncal.fits | 170 | 8,183 | 95 | stage1.detector1#call1 |
| capers_egs_p | jw06368044001_13101_00003_nrs1_uncal.fits | 170 | 8,182 | 95 | stage1.detector1#call1 |
| spurs_egs | jw09214008001_03103_00001_nrs1_uncal.fits | 1,573 | 10,292 | 623 | stage1.detector1#call1 |
| spurs_egs | jw09214008002_05101_00002_nrs2_uncal.fits | 1,704 | 10,938 | 636 | stage1.detector1#call1 |
| spurs_egs | jw09214008002_07101_00001_nrs2_uncal.fits | 629 | 6,296 | 262 | stage1.detector1#call1 |
| uncover2 | jw02561006001_05101_00002_nrs1_uncal.fits | 157 | 8,104 | 91 | stage1.detector1#call1 |
| uncover2 | jw02561006002_05101_00005_nrs2_uncal.fits | 157 | 8,128 | 101 | stage1.detector1#call1 |

## `stage1.bkgsub` per file

| obs | file | input MB | peak MB | wall (s) | call |
|---|---|---|---|---|---|
| aurora_gdn | jw01914002001_03101_00001_nrs1_rate.fits | 84 | 986 | 33 | stage1.bkgsub#call1 |
| aurora_gdn | jw01914002001_09101_00002_nrs2_rate.fits | 84 | 1,000 | 28 | stage1.bkgsub#call1 |
| aurora_gdn | jw01914002002_03101_00001_nrs1_rate.fits | 84 | 1,000 | 29 | stage1.bkgsub#call1 |
| capers_egs_p | jw06368044001_03101_00004_nrs2_rate.fits | 84 | 1,228 | 54 | stage1.bkgsub#call1 |
| capers_egs_p | jw06368044001_13101_00003_nrs1_rate.fits | 84 | 1,232 | 53 | stage1.bkgsub#call1 |
| spurs_egs | jw09214008001_03103_00001_nrs1_rate.fits | 84 | 1,008 | 32 | stage1.bkgsub#call1 |
| spurs_egs | jw09214008002_05101_00002_nrs2_rate.fits | 84 | 1,004 | 30 | stage1.bkgsub#call1 |
| spurs_egs | jw09214008002_07101_00001_nrs2_rate.fits | 84 | 988 | 30 | stage1.bkgsub#call1 |
| uncover2 | jw02561006001_05101_00002_nrs1_rate.fits | 84 | 1,196 | 49 | stage1.bkgsub#call1 |
| uncover2 | jw02561006002_05101_00005_nrs2_rate.fits | 84 | 1,226 | 57 | stage1.bkgsub#call1 |

## `stage2a.spec2` per file

| obs | file | input MB | peak MB | wall (s) | call |
|---|---|---|---|---|---|
| aurora_gdn | jw01914002001_03101_00001_nrs1_rate.fits | 105 | 1,877 | 351 | stage2a.spec2#call1 |
| aurora_gdn | jw01914002001_09101_00002_nrs2_rate.fits | 105 | 1,884 | 434 | stage2a.spec2#call1 |
| aurora_gdn | jw01914002002_03101_00001_nrs1_rate.fits | 105 | 1,918 | 367 | stage2a.spec2#call1 |
| capers_egs_p | jw06368044001_03101_00004_nrs2_rate.fits | 105 | 2,116 | 1,043 | stage2a.spec2#call1 |
| capers_egs_p | jw06368044001_03101_00004_nrs2_rate.fits | 105 | 1,785 | 31 | stage2a.spec2#call2 |
| capers_egs_p | jw06368044001_13101_00003_nrs1_rate.fits | 105 | 2,072 | 833 | stage2a.spec2#call1 |
| capers_egs_p | jw06368044001_13101_00003_nrs1_rate.fits | 105 | 1,766 | 15 | stage2a.spec2#call2 |
| spurs_egs | jw09214008001_03103_00001_nrs1_rate.fits | 105 | 1,857 | 359 | stage2a.spec2#call1 |
| spurs_egs | jw09214008002_05101_00002_nrs2_rate.fits | 105 | 1,906 | 528 | stage2a.spec2#call1 |
| spurs_egs | jw09214008002_07101_00001_nrs2_rate.fits | 105 | 1,950 | 377 | stage2a.spec2#call1 |
| uncover2 | jw02561006001_05101_00002_nrs1_rate.fits | 105 | 2,042 | 828 | stage2a.spec2#call1 |
| uncover2 | jw02561006001_05101_00002_nrs1_rate.fits | 105 | 1,760 | 16 | stage2a.spec2#call2 |
| uncover2 | jw02561006002_05101_00005_nrs2_rate.fits | 105 | 2,106 | 930 | stage2a.spec2#call1 |
| uncover2 | jw02561006002_05101_00005_nrs2_rate.fits | 105 | 1,760 | 13 | stage2a.spec2#call2 |

## Notes

- **Gap (accepted):** stage2a.stamp and stage2a.stuck have no spurs_egs/aurora_gdn samples: both runs died at stage2a.plots before reaching them. Accepted by the owner — both are baseline-weight steps (~86-88 MB) and program-independent; the PRISM observations supply 399/389 samples.
- **Plots bug (ignored, out of scope):** plots.py:368-369: MAD==0 (degenerate source data) makes the 10-sigma mask empty the array and astropy ZScaleInterval raises IndexError (5 sources: spurs x1, aurora x4). Ignored per owner — out of scope for the memory-limits work.
- **Run B:** Awaiting owner products (rates + stage2a); harness needs a --source-ids pass-through.
- **Raw records:** `<lab>/<obs>/results/<obs>.jsonl`

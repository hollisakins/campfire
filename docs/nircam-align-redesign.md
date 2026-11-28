# NIRCam align redesign: decisions

Working notes for `feat/nircam-visit-tie`. Temporary; not a source of truth.

## Settled (2026-11-25)

**Phases**

- Three phases: process, align, combine. Process never aligns. `run --all` runs all three.
- `campfire deploy` refuses exposures whose alignment stamp does not match the catalogue the config names.
- Exposures that align rejected (`CFP_ALGN = NOT_ALIGNED`) are still deployed as they are, so reviewers can see them. Combine keeps them out of mosaics.

**Align**

- Align ties the visits of a field to each other in every run. That is the improvement over main, where each exposure is fitted to an external catalogue on its own.
- Align ties one filter at a time. Every filter is handled the same way.
- Align is field-wide. `--tiles` does not restrict it.
- When a filter's set of exposures changes, the whole filter is re-tied. There is no mode that holds already-aligned exposures fixed.
- Review exclusions apply to the tie: an excluded exposure is left out of it.
- After a re-tie, an exposure's WCS is rewritten only if its solution changed by more than a small tolerance (about 0.1 mas). Others stay byte-identical. Align logs which visits moved.
- Measured on A2744: leaving out the review-excluded exposures moved other visits by at most 0.04 mas; the visit containing them moved 6 mas in one case and 0.04 mas in two.
- Partial processing is allowed: when more of a filter is processed later, align re-ties under the same tolerance rule. Combine already redoes a mosaic whose inputs changed (manifest: exposure set, pixel hash, WCS hash); the flag files must be part of that check. Recommended order for a large field: process a whole filter, align, combine tile by tile.
- Stored detection lists are reused. A re-solve re-detects only when the exposure's pixels or the detection settings have changed. This makes re-aligning cheap.

- The visit tie is the package default (`tie_visits = true`). Once merged it applies to every field.
- `tie_visits = false` gives main's current behaviour: each visit fitted to the catalogue on its own.

**Catalogues**

- The config names two catalogues: the absolute one and, optionally, the reference one.
- Align uses the reference catalogue if the config names one, otherwise the absolute one. A named file that is missing is an error.
- The precision of catalogue positions is configured, not measured at run time.
- The catalogue format gets an optional per-row position error. A catalogue without it uses one configured value.
- In a built catalogue, absolute rows carry the configured value for the absolute catalogue and extracted JWST rows carry a preset value.
- Measured on A2744 F444W (27 visits): a factor of two in the weight moves visits relative to each other by 0.25 mas typically and 1 mas at worst for the built catalogue; 0.7 mas typically and 4 to 5 mas at worst for Legacy Surveys.

**Reference catalogue build**

- `refcat build` is a separate, explicit command. Nothing triggers it implicitly.
- The joint solve over the reference filters lives only in the build. The reference filter list is used nowhere else.
- The build runs its own align solve for the reference filters.
- The build keeps its WCS solutions in small scratch files. The canonical exposures stay exactly as align left them.
- In a built catalogue a Gaia star keeps its catalogue position and proper motion, and the source extracted at that spot is dropped (`keep_stars = true`).
- The build prints the config line that names the new catalogue; the user adds it. The build does not edit the config.
- The build's WCS solutions can be one small table: a row per visit and filter, applied in memory by the drizzle.

**No full copies of exposures**

- `bad_pixel` and `outlier` write their flags to one small flag file per exposure in the work directory (`products/nircam_work/...`), not to a full copy. Nothing new goes in the products directory.
- The drizzle opens the canonical exposure read-only and combines its data-quality array, its mask extensions and the flag file in memory.
- A flag file records which version of the exposure it was made from and is redone when the exposure changes.
- The build keeps its flag files in its own scratch folder.
- The ordinary combine switches to flag files in this branch too, and the full-copy path is deleted.
- The `jwst` outlier and drizzle engines are retired in this branch. Only the CAMPFIRE engines remain.
- Check required: the ordinary combine gives the same mosaics with flag files as with full copies.

## Decided while building (2026-11-25), for review

- **A tie map is always relative to the per-visit fit.** In a synthetic test, tying from already-tied positions moved every visit by 0.2 mas per pass, which would have rewritten a whole filter on every change. So each exposure records the map it carries, the next tie reads detections at their pre-tie positions, and a visit is rewritten only when its new map differs from the recorded one by more than the tolerance. Same inputs give the same maps.
- **A visit is rewritten as a whole** when any of its exposures' maps changed by more than the tolerance.
- **Catalogue clipping.** A catalogue row is dropped at 2.5 times its error or 4 times the scatter of the rows, whichever is larger. Before, the configured error alone decided how many rows were used.
- **Defaults are the A2744 long-wavelength recipe:** visits pooled, a full linear map per visit, no per-detector fits, no per-exposure fits, centroid window 1.5 px, `tie_visits = true`.
- **Config names:** `[<field>.align] absolute = "..."` (the older `refcat` still works) and `reference = "..."`; tie settings in `[nircam.align.tie]`; build settings in `[nircam.align.build]`.
- **Extracted rows in a built catalogue carry 5 mas** (`sig_extracted`); absolute rows carry `sig_catalog`.
- **Stage 1 runs again when the catalogue changes** (as on main), then the tie. That is two writes per exposure on a catalogue switch.
- **`--overwrite` on a single combine step** resets the flag files only for `bad_pixel`; a forced `outlier` or `resample` redoes its own work.
- **The deploy gate is built** (`check_alignment` in the client's NIRCam deploy): it refuses exposures of an align-enabled field that have no alignment stamp or were aligned to a catalogue the config no longer names.

## Measured on A2744 (2026-11-25, test root, three LW filters, Legacy Surveys as the absolute catalogue)

- **Flag files give the same mosaic.** F277W ep01 (14 exposures, one visit, bad-pixel masking off) rebuilt with flag files is bit-identical to the mosaic made from full copies: science, error and weight planes.
- **Align is fast.** Detection, per-visit fit, tie and rewrite of 1,104 exposures took 5.5 minutes with 8 processes. A second run was a no-op in seconds.
- **The applied maps are what the tie solved.** Re-tying from the pre-tie positions reproduces the map each exposure carries to within 0.05 mas.
- **What the tie does to visit agreement** (scatter of visit-mean positions of shared sources, per axis, no maps fitted): F444W 4.3 mas with per-visit fits only, 1.5 mas after the tie; F277W 5.2 mas to 1.8 mas. The maps applied were 16 to 19 mas typically, up to 40 mas.
- **One pass is not a fixed point, but more passes do not help.** A second pass would move visits by about 2 mas typically (up to 9), a third by 0.3 to 0.6; the agreement on shared sources stays at 1.5 and 1.8 mas. The later passes move visits in directions the shared sources do not constrain (toward the catalogue). One pass from the per-visit fit is kept.
- **Per-filter ties with only the absolute catalogue leave the filters offset from each other.** Against the earlier joint three-filter solution, F356W sits (-2.9, +4.3) mas from it, F444W (+1.1, -0.8), F277W (-0.3, -0.2); visit-to-visit differences from it are 1 to 2 mas typically, up to 10. This is what the build's joint solve and the reference catalogue are for.

- **The reference catalogue build runs end to end.** Two hours with 6 processes, nearly all of it the drizzle of the three filters; 75,700 rows (44,613 extracted, 518 stars, 30,569 absolute rows with no extracted source nearby). Joint tie residual 1.31 mas per axis. Scratch folder 7.4 GB. No canonical exposure was rewritten.
- **Re-aligning to the built catalogue removes the filter offsets.** 4.5 minutes, no exposure rejected. F356W moved (+2.8, -5.1) mas, F444W (-0.4, +1.2), F277W (+0.2, +0.5); visits moved a further 1.5 to 2.6 mas typically, up to 9. A joint three-filter tie from the new positions would shift each filter by under 0.1 mas and each visit by 0.8 mas typically, 2.2 mas at worst. So the reference filters land within about 1 mas of the build's joint solve.
- **The built catalogue must be centroided like the exposures.** The first build centroided the stack with the size-following window while the exposures use a fixed 1.5 px window; a third of the matched catalogue rows then sat more than 12 mas from the exposures and were clipped (median offset 6.5 mas). The build now uses the same fixed window, converted to sky units. Re-extracted from the saved stack: 4 to 6% clipped, median offset about 1.3 mas. After re-aligning, visits moved 0.5 to 0.7 mas typically (2.3 at worst); a joint three-filter tie would now shift visits by 0.4 mas typically, 0.8 at worst (was 0.8 and 2.2); visit agreement 1.1 to 1.3 mas per axis. The test root's catalogue was re-extracted by script, not by a full rebuild.
- **F356W moved about 6 mas** between the Legacy-Surveys-only tie and the built catalogue; the other two filters about 1 mas. That is the offset the per-filter Legacy Surveys ties left between filters. Why F356W's was the largest has not been examined.

- **First short-wavelength test (F200W, whole field, 1,656 exposures, 28 visits).** Processed from raw in 2.4 hours with 24 workers. Align took 5 minutes; no exposure rejected; tie residual of shared sources 1.35 mas per axis, the same as the long-wavelength filters. With one map per visit, a detector's mean offset from its visit (measured against the reference catalogue, error 0.4 mas) is 1.3 mas rms per axis, 4.1 mas at worst, with no pattern fixed to the detectors above 0.9 mas. Adding a shift per detector per visit (`visit_fine_fitgeom = "shift"`) did not help: 1.3 mas rms, 6.1 mas at worst, tie residual 1.46. About 19% of matched catalogue rows are clipped in the F200W tie (4 to 6% for the long-wavelength filters); not examined.

- **Epoch mosaics, F200W and F444W (2026-11-25).** Sources extracted from each epoch mosaic with one fixed window; offsets as medians in 1-arcmin cells with 25 or more sources (cell noise about 0.6 mas). F444W epoch to epoch: cell offsets 1.1 mas typical, 2.2 mas at the 90th percentile, 6.7 worst; whole-overlap offsets under 0.5 mas for nearly every pair. F200W epoch to epoch: 2.0 mas typical, 4.4 at the 90th percentile, 8.5 worst; several epoch pairs are offset as a whole by 2 to 3 mas. F200W against F444W in the same epoch: 2.0 mas typical, 3.9 at the 90th percentile, 10 worst; mean (+0.5, -0.1). Why F200W is twice as loose as F444W is not established. Table in the test root, `compare_old/epochcheck_1.txt`.

- **Where the F200W epoch offsets come from (2026-11-26).** Not from the alignment of the exposures: measured on the exposures' own detections, F200W epoch pairs agree over their whole overlap to 0.2 mas (cells 1.4 mas typical, 2.7 at the 90th percentile). The 2 to 3 mas whole-epoch offsets appear only when the mosaics are centroided in the wide window (95 mas, the long-wavelength one). Re-measured in the window align uses for F200W (47 mas), the same mosaics give whole-overlap offsets of 0.0 to 0.3 mas for most pairs (worst 0.9) and cells of 1.75 mas typical, 3.4 at the 90th percentile. So the centroid of F200W light in a wide window shifts by about 2 mas between epochs relative to the core; a roll-dependent asymmetry of the PSF is the likely reason, not tested. What remains (about 1.5 mas rms per axis at the 1-arcmin scale) is the size of the detector-to-detector offsets measured within a visit. Loosening the catalogue 20-fold in the tie changes the exposure-level epoch agreement only from 1.27 to 1.14 mas rms, so the catalogue weight is not the cause.

- **Process-phase speed on macOS (2026-11-26, separate from the align work).** The background step is 31 of about 70 minutes per 1,240 exposures, and with 24 workers half of each worker's CPU time was kernel time (2.6 s alone, 18.7 s per exposure at 24 at once). Cause: the macOS allocator returns 4 to 8 MB blocks (and many live smaller ones) to the kernel on every free, and that path scales badly across processes. Loading jemalloc (`DYLD_INSERT_LIBRARIES=libjemalloc.dylib`) brings the step from 38 s to 23 s per exposure at 24 at once, output bit-identical on one exposure. `MallocMediumZone=0` and mimalloc did not help. Used for the remaining A2744 filters from a scratch install; not part of the pipeline.

- **All 20 filters, epoch mosaics (2026-11-27).** Epoch-to-epoch cells (typical / 90% / worst, mas): long-wavelength wide filters 0.7 to 1.1 / 1.8 to 2.3 / up to 6.7; F115W, F150W, F200W (47 mas window) 1.6 to 1.8 / 3.4 to 3.8 / up to 6.1; F090W 3.2 / 6.4 / 10.4. Against F444W in the same epoch (95 mas window): long-wavelength medium bands 0.5 to 1.9 typical; F115W 2.7; F090W 3.3; F070W 5.7; F162M 6.4. Mean cross-filter offsets are under 0.6 mas per axis except F070W and F162M (about 1.5). Tables in the test root, `compare_old/epochcheck_all_win095.txt` and `epochcheck_sw_win047.txt`.
- **F162M, F070W and F090W have offsets between detectors that one map per visit cannot express (2026-11-27).** Measured on the exposures. F162M (F150W2 + F162M pupil, four visits): a pattern fixed to the detectors, up to 9 mas, the same in all four visits to 0.7 mas, with a gradient across each detector of 2 to 4 mas. F070W: fixed pattern up to 7 mas plus changes from visit to visit. F090W: fixed pattern up to 4 mas plus visit-to-visit changes of about 2 mas. F115W and redward: fixed pattern under 1 mas. Held-out test without the catalogue (shifts fitted on half the sources shared between visits, visit-against-other-visits cells measured on the other half; rms per axis, as aligned / fixed shift per detector / shift per visit and detector): F162M 3.4 to 4.7 / 2.2 to 2.8 / 1.0 to 1.2; F070W 1.8 to 2.2 / 1.0 to 1.1 / 1.0 to 1.1; F090W 1.6 to 1.7 / 1.2 to 1.3 / 0.8; F115W 1.1 to 1.2 / 1.1 to 1.2 / 0.9 to 1.0; F150W, F200W, F182M 1.0 to 1.1 / 1.0 / 0.6 to 0.9. So a shift per visit and detector, solved from sources shared within the filter, helps every short-wavelength filter and is needed for the three bluest or oddest. The earlier negative result for per-detector shifts on F200W fitted them against the catalogue in the per-visit fit; it does not contradict this. Not implemented.
- **Detector shifts in the tie (2026-11-27).** Implemented: `[nircam.align.tie].detector_shift` (`"sw"` default, `"all"`, `"none"`), `sig_detector` 5 mas, `min_detector_ties` 15. Each short-wavelength detector of a visit takes a shift on top of the visit's map, solved in the same tie. Held out through the pipeline's own solve (half the catalogue-named sources withheld, maps applied to them, visit-against-visits cells; rms per axis, none to sw): F162M 4.3 to 1.4; F070W 2.2 to 0.9; F090W 1.7 to 0.8; F115W 1.3 to 1.0; F140M 1.2 to 1.0; F150W, F200W 1.1 to 0.9; F182M, F210M 0.9 to 0.7 to 0.8. `"all"` on the eleven long-wavelength filters changes the number by -0.16 to +0.02, within noise, so the default is `"sw"`. `sig_detector` 2 leaves 1.5 in F162M (5 gives 1.2); 15 is no better than 5. Table in the test root, `compare_old/diag/tie_eval_4.txt`.
- **Two things found on the way (2026-11-27).** (1) Visits without dithers had no ties: the two-detection rule counted the visit's exposures, so a visit of one exposure per detector, or one per module, lost every source and rested on its own catalogue fit (the "weak" visits of the medium bands, 13 of 26 in F182M). The rule now applies only where a detector was exposed more than once. (2) A saturated star is deblended into several objects whose centroids converge on one peak; eleven identical positions on one F210M exposure were eleven ties and, with detector shifts, pulled that detector 26 mas. Detections of an exposure within 20 mas are now one object, and the detector solve is staged (solve without shifts, then with, starting from ties within three clipping distances).

## Open

- Detector shifts are verified held out on the exposures; the epoch mosaics have not been rebuilt with them. F162M keeps a gradient of 2 to 4 mas across each detector that a shift does not remove.
- The tie at COSMOS scale (about 160 visits over half a square degree) is untested. A full test is not possible on the development machine. Options: a synthetic set of detection lists at that scale, or detection tables exported from existing COSMOS exposures. No resampling needed either way.
- How align knows a filter's tie is current: the catalogue hash alone does not capture a change in the set of exposures. Align records which exposures went into each tie (implementation detail).
- A Dec zero-point shift of about -2.6 mas on A2744 is unexplained.

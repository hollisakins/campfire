# pipeline/ — `campfire-pipeline` (`cfpipe`)

JWST reduction for NIRSpec MSA and IFU spectroscopy (`campfire_pipeline/nirspec/`, the IFU's own stages in `nirspec/ifu/`), NIRCam imaging (`campfire_pipeline/nircam/`) and MIRI imaging (`campfire_pipeline/miri/`), and Roman WFI imaging from Level 2 exposures (`campfire_pipeline/roman/`), with shared code in `common/` and, for the imaging instruments, `imaging/`. The pipeline code runs locally and doesn't talk to the cloud: it reads and writes `$CAMPFIRE_ROOT`. Its products are published separately by the `campfire` CLI (`python/`). Usage, the data-directory layout and the package structure are in `README.md`.

```bash
cfpipe nirspec run --obs <obs_name> --all --processes 4
cfpipe nircam run --field <field_name> --all --processes 4
cfpipe miri run --field <field_name> --all --processes 8
cfpipe romanwfi run --field <field_name> --all --processes 3
cfpipe download --program 6585 --instrument nirspec
cfpipe config > my_config.toml          # export the defaults
pytest pipeline/tests -q
```

For a NIRCam reduction end to end (field setup, alignment catalogs, tiles, inspection, publishing), follow the `nircam-reduction` skill in `.claude/skills/nircam-reduction/`.

## Configuration

- Resolution order: package defaults (`campfire_pipeline/data/config_default.toml`), then the user config (`--config` or `$CAMPFIRE_ROOT/config/config.toml`), then per-observation / per-field overrides (in `config/observations.toml` or `config/fields.toml`).
- Config is parametric only: it controls *how* stages run, not *whether* they run. `--overwrite` and `--processes` are CLI-only.
- Observations are defined in `$CAMPFIRE_ROOT/config/observations.toml` and fields in `fields.toml`. These are synced with the cloud by `campfire config push/pull` (see `python/AGENTS.md`).
- `[environment].CRDS_CONTEXT` in `config_default.toml` is the canonical CRDS context for the release. Changing it is always a **Calibration** change (MINOR).

## Rules

**MIRI reuses NIRCam's align and combine; change them with both in mind.** `cfpipe miri` runs `nircam.orchestrate.run_align` / `run_combine` on a `MiriField`, one filter at a time with settings scaled to the PSF (`miri/orchestrate.py`). Code under `nircam/` that those phases reach must follow `field.instrument` and the field's keyset (`cfp.MIRI`), not assume NIRCam: detector names, array shape, `[nircam.*]` config. MIRI settings are `[miri.*]`, per field `[<field>.miri.<step>]`.

**A step that changes pixels is in its instrument's table of hashed steps** (`config.HASHED_STEPS`). Each such step stamps a hash of its config beside its `CFP_*` card; combine refuses exposures made under another config, and the mosaic manifest records the one config that is then true of every input. A new pixel-affecting step, or one that starts reading another step's section, is added to the table (`_HASH_EXTRA` for the borrowed section); the shared code reads the table, config section and key chain of the field it is given and names no instrument. A process step that works on a whole batch (persistence, MIRI superbg) must not rewrite the members `orchestrate._held_exposures` returns: they were processed under another config and could not be remade, and a new stamp would carry the current hash over pixels later steps already changed. A new resample key is hashed in `imaging/manifest._resample_config_hash` or listed in `RESAMPLE_NON_PIXEL_KEYS`.

**Roman WFI reuses them too, on files that are not JWST datamodels.** `cfpipe romanwfi` runs the same `run_combine` on a `RomanField`; its align is its own (`roman/align.py`: a fit per detector to the catalog's stars). Its canonical exposures are shared by every field (`products/romanwfi/exposures/`), so nothing a field does may be written to them: a field's alignment lives in its tie map table and reaches the drizzle through its flag files. They are working files on scratch, so anything that must outlive a purge is kept beside them under `$CAMPFIRE_ROOT` (the detections, `roman/sources.py`), and only `cfpipe romanwfi align` writes the map table: a job on part of a field takes its maps from `align.maps_for`, which writes nothing. A run is cut into jobs with `--shard K/N` (`imaging/shard.py`): `process` shards share no exposure, and the `combine` shards of a region field are blocks of its cells (`roman/plan.py`), run on `RomanField.block_view`, whose flag files are the block's own, so shards running at once write no file in common. Keep it that way: anything a block writes outside its work directory must belong to one block (a cell's mosaic and manifest do). The combine shards of a field of tiles share its flag files, so they must not write them: they drizzle only, with `prepare_flags(read_only=True)` (`imaging/orchestrate.py:run_combine_shard`). Its canonical file is plain FITS with `CFINSTR = 'romanwfi'` in the primary header, and shared code reaches it through `imaging/exposure.py`: `model_io(path)` for a model class and `update_fits_wcsinfo`, `open_detectors(paths)` for the drizzle and the outlier pass. In code those phases reach, open an exposure through that seam, not with `ImageModel(path)` directly; both return the JWST objects for a JWST file, so NIRCam and MIRI output does not change. Settings are `[romanwfi.*]`, per field `[<field>.romanwfi.<step>]`. Its hashed steps are `config.HASHED_STEPS['romanwfi']`, and a mismatched exposure is made again by `ingest` from its Level 2 file.

**The IFU is a mode of `cfpipe nirspec`, not a branch of the MSA stages.** An observation with `mode = "ifu"` shares stage 1 (`nirspec/stage1.py`, where `mask_slits` masks the slices) and nothing after it: its stage 2 and stage 3 are `nirspec/ifu/stage2.py` and `stage3.py`, and the CLI dispatches on `Observation.mode`. Don't add IFU cases to `nirspec/stage2.py` or `stage3.py`. Settings are `[nirspec.ifu.<stage>]`; for stage 1 that table holds only the differences from `[nirspec.stage1]` (`config.get_stage_config`). An IFU target's `_spec.fits` shares the MSA file's name, primary header and `SPEC1D`, and its `SCI` is the cube, not a 2D slit spectrum (`nirspec/ifu/spectrum.py`). Code that reads `_spec.fits` finds HDUs by name, except `SPEC1D` at index 1, and tells an IFU file by `EXP_TYPE = 'NRS_IFU'` before using `SCI`, `ERR` or `EXPOSURES` as a slit's.

**Tests use the current model.** When a reference table or model is superseded, update the test to the current one and restate what it checks. Don't pin a failing test to the old table.

**Tests that take more than ~5 s are marked `@pytest.mark.slow`.** PR CI deselects them and runs the rest in parallel (`-n auto -m "not slow"`, needs `pytest-xdist`); `.github/workflows/pipeline-full.yml` runs the whole suite on each merge to `dev`. Keep the rest fast (root `AGENTS.md`, "Tests are fast"): evaluate synthetic sources on stamps, not over the whole frame (`tests/_align_gwcs.py::inject_sources`).

**The emission-line fitter runs only at inspected redshifts.** `cfpipe nirspec linefit` is not part of `run --all`:
1. `campfire pull spec --obs X` writes `reference/nirspec/<obs>/redshifts.toml`.
2. `linefit` fits spectra at `[nirspec.line_fitting].min_quality` or better into `<base>_lines.fits`, refitting only when the redshift, quality or spectrum bytes change.
3. `campfire deploy lines --obs X` publishes them.

Fits at the automatic redshift are opt-in end to end (`--allow-auto`). Line names come from `nirspec/linelist.py`. After editing it, run `python scripts/sync_linelist.py` so the web mirror matches. Why the fitter is a separate post-inspection step: the `linefit_stage.py` docstring.

**HST is two instruments in one package.** `acswfc` and `wfc3ir` each have a description (`hst/instrument.py:INSTRUMENTS`), a field class (`hst/field.py`) and a command group, and share the `cfp.HST` key set. A canonical file is one detector: `calibrate` splits an ACS/WFC exposure into `<rootname>_wfc1.fits` and `<rootname>_wfc2.fits` and carries each detector's distortion lookup tables with it (`hst/steps/calibrate.py:write_detectors`); code after it never handles a two-detector file. The file has the layout Roman's canonical file has, so shared code reads it by extension name: `SCI` in MJy/sr, `ERR`, `VAR_RNOISE` / `VAR_POISSON`, a `DQ` in the JWST bit convention, `CFINSTR` in the primary header. What stays HST's is the WCS (FITS keywords with SIP and the `WCSDVARR` / `D2IMARR` lookup tables, read with `astropy.wcs.WCS(header, hdul)`; there is no gwcs) and the calibrated 16-bit `DQ`, kept as `DQ_HST`. An HST tool that needs the calibration program's own units (AstroDrizzle, the trail finder) is given a copy converted back, never the canonical file. HST's CRDS settings never reach the process environment: the context is `[<instrument>.calibrate].crds_context` and is handed to the subprocesses. Run HST code and tests that need its software in an environment made with `python install.py --hst`.

**`data/roman_skycells.json` is generated** from the CRDS Roman sky map by `python scripts/sync_roman_skycells.py` (`--check` verifies the cell-grid derivation in `imaging/skycells.py` against the map). Don't edit it by hand; regenerate it when the pinned sky map changes.

**zfit's template grids are published, not built per machine.** A change that alters a default grid's fingerprint (`_SFHZ_CONTINUUM_PARAMS`, `SFHZ_GRID_VERSION`, `SFHZ_STELLAR_FILE` or a `[nirspec.template_grids.*]` default in `nirspec/templates.py` / `config_default.toml`) needs `python scripts/publish_template_grids.py` in the same PR, then the rewritten `data/template_grids.json` committed; `test_zfit_templates.py` fails until it is. Building needs the bagpipes fork (branch `custom`) with its BPASS grids; bagpipes is deliberately not a dependency. Bump `SFHZ_GRID_VERSION` when changing the build code in a way the fingerprint doesn't see.

## Versioning and releases

The version comes from git tags `pipeline-vX.Y.Z` via `setuptools-scm`. Never edit it by hand. Outputs record it in `CMPFRVER`, and `campfire deploy` asks for confirmation before shipping data from a non-release version.

| Bump | When | Changelog category |
|---|---|---|
| MAJOR | Breaking output format change (FITS schema, summary columns, file naming) | Algorithm |
| MINOR | Any change to pixel or flux values for the same input: CRDS bump, `jwst` upgrade, new calibration default, algorithm change with scientific impact | Calibration / Algorithm |
| PATCH | No change to scientific output: CLI, plots, performance, refactors, tests | Infrastructure |

- A PR touching `pipeline/**` carries one categorized entry under `## Unreleased` in `pipeline/CHANGELOG.md`, covering that PR's pipeline changes (pure refactors included). Write it when the PR is about to open, not after every task; several commits can share one entry. If unsure of the category, pick the closest one and say so in the entry.
- PRs don't bump versions. A version is cut with a release to `main`: `scripts/release-pr.sh --pipeline X.Y.Z` (or `/release --pipeline X.Y.Z`) renames the Unreleased section on a `release/<date>` branch and opens the PR; when it merges, `release-tag.yml` creates the tag and the GitHub Release and publishes `campfire-pipeline` to PyPI. It refuses an empty Unreleased section, a tag that exists or isn't newer than the latest, and a pipeline release whose `campfire-layout` no client release has published (add `--client`: the layout reaches PyPI only with the client).

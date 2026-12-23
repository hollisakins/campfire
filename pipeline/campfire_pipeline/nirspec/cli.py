"""
NIRSpec CLI — Click-based entry point for NIRSpec pipeline.

Usage (via unified CLI):
    cfpipe nirspec stage1   --obs ember_uds_p4 [--processes 4] [--overwrite]
    cfpipe nirspec stage1   --obs ember_uds_p4 ember_uds_p5 -p 4
    cfpipe nirspec stage2a  --obs ember_uds_p4 [--source-ids 12345 67890]
    cfpipe nirspec stage2b  --obs ember_uds_p4 [--source-ids 12345 67890]
    cfpipe nirspec detect-stuck --obs ember_uds_p4 [-p 4]
    cfpipe nirspec stage3   --obs ember_uds_p4 [--source-ids ...]
    cfpipe nirspec zfit     --obs ember_uds_p4 [--source-ids ...] [--overwrite]
    cfpipe nirspec linefit  --obs ember_uds_p4 [--allow-auto]   # needs `campfire pull` first
    cfpipe nirspec summary  --obs ember_uds_p4
    cfpipe nirspec run      --obs ember_uds_p4 --all
    cfpipe nirspec run      --obs ember_uds_p4 --all --grating g395m --filter f290lp
    cfpipe nirspec make-templates [--config config.toml]

Multiple observations are processed serially:
    cfpipe nirspec run --obs ember_uds_p4 ember_uds_p5 ember_uds_p6 --all -p 4

Also available directly as: campfire-nirspec <command>
"""

from campfire_pipeline import _thread_caps  # noqa: F401  (must precede numpy/matplotlib)

import click

from campfire_pipeline.config import load_config, setup_environment, resolve_paths, get_stage_config, resolve_template_grid_paths
from campfire_pipeline.nirspec.observation import Observation
from campfire_pipeline.common.io import log


# ---------------------------------------------------------------------------
# Shared options
# ---------------------------------------------------------------------------

def common_options(f):
    """Decorator that adds --config and --obs options."""
    f = click.option('--config', default=None,
                     help='Path to configuration file.')(f)
    f = click.option('--obs', required=True, multiple=True, type=str,
                     cls=_VariadicOption,
                     help='Observation name(s) from observations.toml.')(f)
    return f


from campfire_pipeline.common.cli import VariadicOption as _VariadicOption


def _parse_source_ids(ctx, param, value):
    """Convert space-separated, comma-separated, or repeated flag values to int tuple."""
    if not value:
        return None
    result = []
    for item in value:
        for part in item.replace(',', ' ').split():
            try:
                result.append(int(part))
            except ValueError:
                raise click.BadParameter(f"'{part}' is not a valid integer.")
    return tuple(result) if result else None


def processing_options(f):
    """Decorator that adds --source-ids, --processes, --overwrite."""
    f = click.option('--source-ids', multiple=True, type=str, default=None,
                     cls=_VariadicOption, callback=_parse_source_ids,
                     help='Source IDs to process, among those observations.toml '
                          'allows (default: all of them).')(f)
    f = click.option('--processes', '-p', default=1, type=int,
                     help='Number of parallel processes.')(f)
    f = click.option('--overwrite', is_flag=True,
                     help='Overwrite existing products.')(f)
    return f


def _parse_names(valid, kind):
    """Click callback factory: split/lower-case names and check them against *valid*."""
    def _callback(ctx, param, value):
        if not value:
            return None
        result = []
        for item in value:
            for part in item.replace(',', ' ').split():
                name = part.strip().lower()
                if name not in valid:
                    raise click.BadParameter(
                        f"'{part}' is not a NIRSpec {kind}; choose from {', '.join(valid)}.")
                if name not in result:
                    result.append(name)
        return tuple(result) or None
    return _callback


def mode_options(f):
    """Decorator that adds --grating / --filter (issue #446)."""
    from campfire_pipeline.nirspec.constants import FILTERS, GRATING_LIMITS
    f = click.option('--filter', 'filters', multiple=True, type=str, default=None,
                     cls=_VariadicOption, callback=_parse_names(FILTERS, 'filter'),
                     help='Process only exposures with these filters (default: all).')(f)
    f = click.option('--grating', 'gratings', multiple=True, type=str, default=None,
                     cls=_VariadicOption, callback=_parse_names(list(GRATING_LIMITS), 'grating'),
                     help='Process only exposures with these gratings (default: all).')(f)
    return f


def _apply_modes(obs, gratings, filters):
    """Restrict *obs* to the --grating/--filter selection; fail if it matches nothing.

    The check runs against the settings actually present (raw uncals, rate
    files, spec products), so `--grating g395h` on a G395M-only observation is
    an error naming what is there rather than a silent no-op run. When nothing
    is on disk yet there is nothing to check against and the selection stands.
    """
    if not (gratings or filters):
        return
    obs.select_modes(gratings=gratings, filters=filters)
    available = obs.available_modes()
    if available and not any(obs.mode_matches(g, f) for g, f in available):
        present = ', '.join(f'{g}/{f}' for g, f in available)
        raise click.UsageError(
            f"{obs.name}: {obs.mode_selection_label()} matches no exposure "
            f"(present: {present}).")
    log(f"{obs.name}: restricted to {obs.mode_selection_label()}")


def _setup(config_path, obs_name):
    """Load config, set up environment, resolve paths, load observation.

    Returns (config, obs, paths) where paths is a dict with
    data_dir, products_dir.
    """
    config = load_config(config_path)
    setup_environment(config)
    paths = resolve_paths(config)
    obs = Observation.load(obs_name)
    obs.setup_workspace_directory(paths['data_dir'], paths['products_dir'], overwrite=False)
    return config, obs, paths


def _require_mode(obs, mode, command):
    """Refuse *command* on an observation of the other mode."""
    if obs.mode != mode:
        other = 'stage2' if obs.mode == 'ifu' else 'stage2a and stage2b'
        raise click.UsageError(
            f"{obs.name} is an {obs.mode.upper()} observation: `{command}` is for "
            f"{mode.upper()} observations (use {other}).")


def _run_ifu_stage2(cfg, obs_obj, processes, overwrite):
    from campfire_pipeline.nirspec.ifu.stage2 import run_stage2
    run_stage2(obs_obj, get_stage_config('stage2', cfg, obs_obj),
               n_processes=processes, overwrite=overwrite)


def _as_list(names):
    """Click tuple (or None) -> list or None, for the stage APIs."""
    return list(names) if names else None


def _resolve_source_ids(source_ids, obs):
    """--source-ids as a list, without the sources that observations.toml
    excludes (`Observation.sources`), or 'all'. Fails if none is left."""
    if obs.sources:
        log(f"{obs.name}: observations.toml limits the sources to reduce ({obs.sources})")
    if not source_ids:
        return 'all'
    excluded = [s for s in source_ids if s not in obs.sources]
    if excluded:
        message = (f"{obs.name}: observations.toml excludes source(s) "
                   f"{', '.join(str(s) for s in excluded)}")
        if len(excluded) == len(source_ids):
            raise click.UsageError(f"{message}; no --source-ids left.")
        log(f"WARNING: {message}; skipping them")
    return [s for s in source_ids if s not in excluded]


# ---------------------------------------------------------------------------
# CLI group
# ---------------------------------------------------------------------------

@click.group()
@click.version_option(package_name='campfire-pipeline')
def main():
    """CAMPFIRE NIRSpec data reduction pipeline."""
    pass


# ---------------------------------------------------------------------------
# Stage commands
# ---------------------------------------------------------------------------

@main.command()
@common_options
@click.option('--processes', '-p', default=1, type=int)
@click.option('--overwrite', is_flag=True)
@mode_options
def stage1(config, obs, processes, overwrite, gratings, filters):
    """Run stage 1: Detector1Pipeline + background subtraction."""
    from campfire_pipeline.nirspec.stage1 import run_stage1

    for obs_name in obs:
        cfg, obs_obj, paths = _setup(config, obs_name)
        _apply_modes(obs_obj, gratings, filters)
        stage_config = get_stage_config('stage1', cfg, obs_obj)
        run_stage1(obs_obj, stage_config, n_processes=processes, overwrite=overwrite)


@main.command()
@common_options
@click.option('--processes', '-p', default=1, type=int)
@click.option('--overwrite', is_flag=True)
@mode_options
def stage2(config, obs, processes, overwrite, gratings, filters):
    """Run IFU stage 2: calibration, masks, per-slice background."""
    for obs_name in obs:
        cfg, obs_obj, paths = _setup(config, obs_name)
        _require_mode(obs_obj, 'ifu', 'stage2')
        _apply_modes(obs_obj, gratings, filters)
        _run_ifu_stage2(cfg, obs_obj, processes, overwrite)


@main.command()
@common_options
@processing_options
@mode_options
def stage2a(config, obs, source_ids, processes, overwrite, gratings, filters):
    """Run stage 2a: WCS assignment + rectification."""
    from campfire_pipeline.nirspec.stage2 import run_stage2a as _run_stage2a

    for obs_name in obs:
        cfg, obs_obj, paths = _setup(config, obs_name)
        _require_mode(obs_obj, 'msa', 'stage2a')
        _apply_modes(obs_obj, gratings, filters)
        stage_config = get_stage_config('stage2', cfg, obs_obj)
        sids = _resolve_source_ids(source_ids, obs_obj)
        _run_stage2a(obs_obj, stage_config, source_ids=sids, n_processes=processes, overwrite=overwrite, cfg=cfg)


@main.command()
@common_options
@processing_options
@mode_options
def stage2b(config, obs, source_ids, processes, overwrite, gratings, filters):
    """Run stage 2b: nodded background subtraction."""
    from campfire_pipeline.nirspec.stage2 import run_stage2b as _run_stage2b

    for obs_name in obs:
        cfg, obs_obj, paths = _setup(config, obs_name)
        _require_mode(obs_obj, 'msa', 'stage2b')
        _apply_modes(obs_obj, gratings, filters)
        stage_config = get_stage_config('stage2', cfg, obs_obj)
        sids = _resolve_source_ids(source_ids, obs_obj)
        _run_stage2b(obs_obj, stage_config, source_ids=sids, n_processes=processes, overwrite=overwrite)


@main.command()
@common_options
@processing_options
@mode_options
def stage3(config, obs, source_ids, processes, overwrite, gratings, filters):
    """Run stage 3: Spec3Pipeline + optimal extraction."""
    from campfire_pipeline.nirspec.stage3 import run_stage3

    for obs_name in obs:
        cfg, obs_obj, paths = _setup(config, obs_name)
        _apply_modes(obs_obj, gratings, filters)
        if obs_obj.mode == 'ifu':
            _run_ifu_stage3(cfg, obs_obj, processes, overwrite)
            continue
        stage_config = get_stage_config('stage3', cfg, obs_obj)
        sids = _resolve_source_ids(source_ids, obs_obj)
        run_stage3(obs_obj, stage_config, cfg, source_ids=sids, n_processes=processes, overwrite=overwrite)


def _run_ifu(cfg, obs_obj, processes, overwrite, do_all=False, do_stage1=False,
             do_stage2=False, do_stage3=False, do_stage2a=False, do_stage2b=False):
    """The reduction stages of `run` for an IFU observation: stage1, stage2,
    stage3. summary, zfit and linefit read its spectrum files like MSA ones."""
    if do_stage2a or do_stage2b:
        _require_mode(obs_obj, 'msa', 'run --stage2a/--stage2b')
    if do_all or do_stage1:
        from campfire_pipeline.nirspec.stage1 import run_stage1
        run_stage1(obs_obj, get_stage_config('stage1', cfg, obs_obj),
                   n_processes=processes, overwrite=overwrite)
    if do_all or do_stage2:
        _run_ifu_stage2(cfg, obs_obj, processes, overwrite)
    if do_all or do_stage3:
        _run_ifu_stage3(cfg, obs_obj, processes, overwrite)


def _run_ifu_stage3(cfg, obs_obj, processes, overwrite):
    from campfire_pipeline.nirspec.ifu.stage3 import run_stage3
    run_stage3(obs_obj, get_stage_config('stage3', cfg, obs_obj),
               n_processes=processes, overwrite=overwrite,
               stage2_config=get_stage_config('stage2', cfg, obs_obj))


def _fit_redshifts(**kwargs):
    """fit_redshifts, with a template grid that can't be built as a clean CLI error."""
    from campfire_pipeline.nirspec.redshift_fitting import fit_redshifts
    from campfire_pipeline.nirspec.templates import TemplateGridError
    try:
        return fit_redshifts(**kwargs)
    except TemplateGridError as e:
        raise click.ClickException(str(e))


@main.command()
@common_options
@processing_options
@mode_options
def zfit(config, obs, source_ids, processes, overwrite, gratings, filters):
    """Run redshift fitting."""
    for obs_name in obs:
        cfg, obs_obj, paths = _setup(config, obs_name)
        _apply_modes(obs_obj, gratings, filters)
        sids = _resolve_source_ids(source_ids, obs_obj)
        sids_list = sids if sids != 'all' else None
        _fit_redshifts(
            obs_name=obs_obj.name,
            config=cfg,
            source_ids=sids_list,
            overwrite=overwrite,
            workspace_dir=obs_obj.workspace_dir,
            n_processes=processes,
            gratings=_as_list(gratings),
            filters=_as_list(filters),
            sources=obs_obj.sources,
        )


@main.command()
@common_options
@processing_options
@click.option('--allow-auto', is_flag=True,
              help='Fall back to the zfit redshift for spectra without a usable '
                   'inspected redshift (QA only; the product is stamped ZSRC=auto '
                   'and `campfire deploy lines` refuses it without --allow-auto-z).')
@mode_options
def linefit(config, obs, source_ids, processes, overwrite, allow_auto, gratings, filters):
    """Fit emission-line fluxes at the inspected redshift.

    Reads reference/nirspec/<obs>/redshifts.toml (materialized by
    `campfire pull spec --obs <obs>` from the portal's inspection state) and fits
    every *_spec.fits whose object meets [nirspec.line_fitting].min_quality,
    writing <base>_lines.fits (+ a QA PDF). Products whose inputs (redshift,
    quality, spectrum bytes) are unchanged are skipped unless --overwrite.

    Needs only the observation name (products and redshifts sit at
    layout-derived paths); observations.toml is optional and supplies
    per-observation [<obs>.line_fitting] overrides when present.
    """
    from campfire_pipeline.nirspec.linefit_stage import resolve_linefit_observation, run_linefit

    for obs_name in obs:
        # Unlike the reduction stages, linefit needs only the observation
        # name: its inputs live at layout-derived paths. observations.toml
        # (config plane) is used when present, for per-observation overrides,
        # and is not required.
        cfg = load_config(config)
        setup_environment(cfg)
        obs_obj = resolve_linefit_observation(obs_name, cfg)
        sids = _resolve_source_ids(source_ids, obs_obj)
        sids_list = sids if sids != 'all' else None
        counts = run_linefit(
            obs_obj, cfg,
            source_ids=sids_list,
            overwrite=overwrite,
            n_processes=processes,
            allow_auto=allow_auto,
            gratings=_as_list(gratings),
            filters=_as_list(filters),
        )
        log(f"linefit {obs_name}: {counts['fit']} fit, {counts['skipped_uptodate']} up to date, "
            f"{counts['skipped_no_z']} without a usable redshift, {counts['failed']} failed")


@main.command('detect-stuck')
@common_options
@click.option('--processes', '-p', default=1, type=int,
              help='Number of parallel processes.')
@click.option('--source-ids', multiple=True, type=str, default=None,
              cls=_VariadicOption, callback=_parse_source_ids,
              help='Source IDs to analyze (default: all).')
@click.option('--overwrite', is_flag=True,
              help='Refresh the auto-detected entries of the analysed sources '
                   '(hand and web entries are kept).')
@mode_options
def detect_stuck(config, obs, processes, source_ids, overwrite, gratings, filters):
    """Run stuck shutter detection on existing s2d files.

    Detects stuck shutters, writes results to the observation's TOML file,
    and generates diagnostic plots.  Does NOT re-run stage2a — use this to
    inspect results before re-running downstream stages manually.

    By default a detection is only added for a source the file has no entry
    for. --overwrite also replaces (or drops, when no longer detected) the
    entries tagged `# auto` of the sources analysed this run; entries a person
    wrote (`# hand`, `# web`, untagged, including an empty `12345 = []`) are
    never touched.

    Typical workflow for an already-completed observation:

    \b
      1. cfpipe nirspec detect-stuck --obs my_obs -p 4
      2. Inspect plots in workspace/stuck_shutters/ and edit TOML if needed
      3. cfpipe nirspec run --obs my_obs --stage2a --stage2b --stage3 \\
             --source-ids <affected IDs> --overwrite -p 4
    """
    import numpy as np
    import toml as _toml
    from astropy.io import fits
    from campfire_pipeline.common.parallel import dispatch
    from campfire_pipeline.nirspec.stage2 import resample_single_exposure
    from campfire_pipeline.nirspec.stuck_shutters import (
        detect_stuck_shutters, merge_stuck_shutters,
        write_stuck_shutters_toml, load_stuck_shutters_tagged,
        read_stuck_shutters, refresh_auto_entries,
        _get_n_shutters,
    )
    from campfire_pipeline.nirspec.plots import plot_stuck_shutter_diagnostics

    for obs_name in obs:
        cfg, obs_obj, paths = _setup(config, obs_name)
        _apply_modes(obs_obj, gratings, filters)
        stage_config = get_stage_config('stage2', cfg, obs_obj)

        # Force detection enabled (the user explicitly asked for it)
        stage_config['detect_stuck_shutters'] = True

        sids = _resolve_source_ids(source_ids, obs_obj)
        files = obs_obj.discover_files(ext='canonical', source_ids=sids)
        files = Observation.group_files(files)
        log(f'Found {len(files)} canonical files for {obs_name}')

        # Guard: detect-stuck must run on calibrated (pre-stage2b) canonicals.
        # resample_single_exposure caches the un-bkgsub S2D_SCI view from the
        # canonical's *live* slit SCI, which stage2b overwrites in place with the
        # background-subtracted frame. Running after stage2b would resample
        # bkgsub'd data and mislabel it S2D_SCI, corrupting stuck-shutter
        # detection. CFP_BKG carries a timestamp once a nod is actually
        # subtracted; the skipped:/excluded: markers leave the live SCI calibrated.
        def _is_subtracted(path):
            v = fits.getheader(path).get('CFP_BKG')
            return bool(v) and not str(v).startswith(('skipped', 'excluded'))
        subtracted = [f['path'] for f in files if _is_subtracted(f['path'])]
        if subtracted:
            log(f'ERROR: {len(subtracted)} canonical(s) for {obs_name} are already '
                f'background-subtracted (CFP_BKG set); detect-stuck must run BEFORE '
                f'stage2b. Re-run stage2a to restore the calibrated frame '
                f'(cfpipe nirspec run --obs {obs_name} --stage2a --overwrite), '
                f'then re-run detect-stuck.')
            continue

        # Ensure s2d files exist (skips if already present)
        dispatch(resample_single_exposure, list(files), n_processes=processes)

        analysed = set()
        detected = detect_stuck_shutters(obs_obj, files, stage_config,
                                         n_processes=processes,
                                         analysed=analysed)

        if overwrite:
            # Refresh the auto entries of the analysed sources (also when nothing
            # is detected any more: a stale auto entry must go). Entries a person
            # wrote are kept; see refresh_auto_entries.
            data, provenance, stats = refresh_auto_entries(
                read_stuck_shutters(obs_obj.stuck_closed_shutters_file),
                detected, analysed)
            write_stuck_shutters_toml(
                data, obs_obj.stuck_closed_shutters_file, obs_obj.name,
                provenance=provenance,
            )
            log(f"Refreshed auto entries: {stats['auto']} detected, "
                f"{stats['auto_dropped']} no longer detected and dropped, "
                f"{stats['kept']} hand/web kept"
                + (f", {stats['blocked']} detection(s) held back by a hand/web entry"
                   if stats['blocked'] else '')
                + (f", {stats['auto_kept']} auto kept (not analysed)"
                   if stats['auto_kept'] else ''))

        if detected:
            if not overwrite:
                # Merge with existing TOML entries (manual entries preserved),
                # carrying each entry's provenance tag (hand/web/auto) through the
                # rewrite: the tags travel with the list on `campfire config push / pull`.
                prior_tags = load_stuck_shutters_tagged(obs_obj.stuck_closed_shutters_file)
                existing = _toml.load(obs_obj.stuck_closed_shutters_file)
                merged, updated = merge_stuck_shutters(existing, detected)
                provenance = {k: tag for k, (_sh, tag) in prior_tags.items()}
                for (root, sid) in updated:
                    provenance[(root, str(sid))] = 'auto'
                write_stuck_shutters_toml(
                    merged, obs_obj.stuck_closed_shutters_file, obs_obj.name,
                    provenance=provenance,
                )

            # Generate diagnostic plots
            for root, sources in detected.items():
                for sid, stuck_list in sources.items():
                    root_files = files[(files['root'] == root) &
                                       (files['source_id'] == sid)]
                    n_shut = _get_n_shutters(root_files)
                    plot_stuck_shutter_diagnostics(
                        files, sid, root, obs_obj.workspace_dir,
                        n_shut, stuck_list, stage_config,
                    )

            # Regenerate nods plots with stuck shutter annotations
            from campfire_pipeline.nirspec.plots import plot_stage2a_results
            stuck_dict = {}
            for row in obs_obj.stuck_closed_shutters:
                r = row['root']
                sid = int(row['source_id'])
                stuck_dict.setdefault(r, {})[sid] = list(row['shutters'])
            affected_sids = sorted(set(
                sid for src in detected.values() for sid in src.keys()
            ))
            plot_inputs = [files[files['source_id'] == sid]
                           for sid in affected_sids]
            plot_inputs = [f for f in plot_inputs if len(f) > 0]
            dispatch(plot_stage2a_results, plot_inputs,
                     n_processes=processes, stuck_shutters=stuck_dict)

            # Print affected source IDs for easy copy-paste
            log(f'\nAffected source IDs ({len(affected_sids)}): '
                f'{" ".join(str(s) for s in affected_sids)}')
            log(f'\nTo re-run downstream stages:')
            log(f'  cfpipe nirspec run --obs {obs_name} '
                f'--stage2a --stage2b --stage3 '
                f'--source-ids {" ".join(str(s) for s in affected_sids)} '
                f'--overwrite -p {processes}')


# ---------------------------------------------------------------------------
# Manual mask subgroup
# ---------------------------------------------------------------------------


@main.group('mask')
def mask_group():
    """Manage manual DQ masks for NIRSpec rate files.

    Polygon regions are stored inline in observations.toml under
    [<obs>.masks] keyed by rate file basename. They are OR'd as
    DO_NOT_USE into the rate file DQ array before stage1 background
    subtraction so masked pixels are excluded from the bkg fit.
    """
    pass


@mask_group.command('apply')
@common_options
def mask_apply(config, obs):
    """Apply manual masks for the given observation(s).

    Restores pre-bkg-sub rate state, ORs DO_NOT_USE into DQ from current
    region strings, re-runs background subtraction, and stamps the
    CFMASKSH header sentinel. Idempotent — skips files whose stamped
    sentinel already matches the current mask.
    """
    from campfire_pipeline.nirspec.masks import apply_to_observation

    for obs_name in obs:
        cfg, obs_obj, paths = _setup(config, obs_name)
        stage1_config = get_stage_config('stage1', cfg, obs_obj)
        apply_to_observation(obs_obj, stage1_config)


@mask_group.command('validate')
@common_options
def mask_validate(config, obs):
    """Parse all mask region strings and report pixel coverage."""
    from campfire_pipeline.nirspec.masks import validate_observation

    for obs_name in obs:
        cfg, obs_obj, paths = _setup(config, obs_name)
        if not obs_obj.manual_masks:
            log(f"{obs_name}: no manual masks defined.")
            continue
        results = validate_observation(obs_obj)
        ok_count = sum(1 for r in results if r['ok'])
        log(f"{obs_name}: {ok_count}/{len(results)} masks valid")
        for r in results:
            if r['ok']:
                log(f"  {r['basename']}: {r['n_pixels']} px")
            else:
                log(f"  {r['basename']}: FAILED — {r['message']}")


@mask_group.command('clear')
@common_options
@click.option('--exposure', 'exposure', default=None,
              help='Single exposure (rate file basename without _rate.fits) to clear. '
                   'If omitted, clears all masks for the observation.')
def mask_clear(config, obs, exposure):
    """Remove a manual mask (.reg) from reference/nirspec/<obs>/masks/.

    Does NOT modify any rate files — run `cfpipe nirspec mask apply` afterwards
    to clear the mask DQ bits and re-run bkg sub.
    """
    from campfire_pipeline.nirspec.masks import write_reference_masks

    for obs_name in obs:
        cfg, obs_obj, paths = _setup(config, obs_name)
        if not obs_obj.manual_masks:
            log(f"{obs_name}: no manual masks defined.")
            continue
        if exposure:
            if exposure not in obs_obj.manual_masks:
                log(f"{obs_name}: no mask for {exposure}; nothing to clear.")
                continue
            write_reference_masks(obs_obj, {exposure: None})
            log(f"{obs_name}: cleared mask for {exposure}")
        else:
            cleared = {k: None for k in obs_obj.manual_masks}
            write_reference_masks(obs_obj, cleared)
            log(f"{obs_name}: cleared {len(cleared)} mask(s)")
        log(f"  run `cfpipe nirspec mask apply --obs {obs_name}` to update rate files.")


@mask_group.command('edit')
@common_options
@click.option('--exposure', 'exposure', default=None,
              help='Edit a single rate file (basename without _rate.fits). '
                   'If omitted, all rate files are loaded sequentially.')
def mask_edit(config, obs, exposure):
    """Open rate file(s) in a matplotlib polygon editor.

    One window per rate file, opened sequentially. Click to place vertices,
    close near the start vertex (or press Enter), drag handles to refine.
    Press ``s`` to save & advance, ``b`` to go back, ``q`` to abort.

    Does NOT auto-apply the new masks — run `cfpipe nirspec mask apply`
    afterwards to update rate files.
    """
    from campfire_pipeline.nirspec.mpl_editor import edit_masks_in_matplotlib

    for obs_name in obs:
        cfg, obs_obj, paths = _setup(config, obs_name)
        edit_masks_in_matplotlib(obs_obj, exposure=exposure)


def _run_summary(cfg, obs_obj):
    """Generate (or regenerate) the observation summary ECSV and shutters ECSV."""
    from pathlib import Path
    from campfire_pipeline.metadata.summary import (
        generate_observation_summary,
        write_effective_config,
        write_summary_ecsv,
    )
    from campfire_pipeline.metadata.shutters import (
        generate_shutters_table,
        write_shutters_ecsv,
    )
    from campfire_pipeline.metadata.pointings import (
        generate_pointings_table,
        write_pointings_ecsv,
    )

    from campfire_pipeline.common.version import get_reduction_version
    version = get_reduction_version()
    consensus_config = cfg.get('nirspec', {}).get('redshift_consensus', {})
    obs_dir = Path(obs_obj.workspace_dir)
    summary_table = generate_observation_summary(obs_obj.name, obs_dir,
                                                  cfpipe_version=version,
                                                  field=obs_obj.field,
                                                  program_slug=obs_obj.program,
                                                  consensus_config=consensus_config,
                                                  sources=obs_obj.sources)
    if len(summary_table) > 0:
        write_summary_ecsv(summary_table, obs_dir, obs_obj.name)
    else:
        log(f"No spectra found for {obs_obj.name}, skipping summary")

    # Write effective config for provenance tracking
    write_effective_config(cfg, obs_dir, obs_obj.name,
                           obs_stage_overrides=obs_obj.stage_overrides)

    # Generate shutters ECSV (for IFU: each target's aperture and the cube's field)
    shutters_table = generate_shutters_table(obs_obj.name, obs_dir, obs_obj.field,
                                             sources=obs_obj.sources)
    if len(shutters_table) > 0:
        write_shutters_ecsv(shutters_table, obs_dir, obs_obj.name)
    else:
        log(f"No shutters generated for {obs_obj.name}")

    if obs_obj.mode == 'ifu':
        # Pointings are MSA quadrant footprints.
        log(f"{obs_obj.name} is an IFU observation: no pointings")
        return

    # Generate pointings ECSV
    pointings_table = generate_pointings_table(obs_obj.name, obs_dir, obs_obj.field)
    if len(pointings_table) > 0:
        write_pointings_ecsv(pointings_table, obs_dir, obs_obj.name)
    else:
        log(f"No pointings generated for {obs_obj.name}")


@main.command()
@common_options
def summary(config, obs):
    """Generate observation summary ECSV."""
    for obs_name in obs:
        cfg, obs_obj, paths = _setup(config, obs_name)
        _run_summary(cfg, obs_obj)


@main.command('clean-version-string', hidden=True)
@common_options
@click.option('--to', 'to', required=True,
              help='Release to stamp, e.g. 1.0.4 (must have a pipeline-vX.Y.Z tag).')
@click.option('--apply', 'apply_', is_flag=True,
              help='Write the changes. Without it, only report what would change.')
def clean_version_string(config, obs, to, apply_):
    """Rewrite +dev/+local CMPFRVER cards to a release, in place (use sparingly).

    For products reduced with an unreleased pipeline whose changes did not
    affect NIRSpec output. Rewrites spec/lines headers, keeps line fits in sync
    with their spectra, and regenerates the summary. See
    ``common/clean_version.py``.
    """
    from campfire_pipeline.common.clean_version import clean_nirspec_obs, format_report

    for obs_name in obs:
        cfg, obs_obj, paths = _setup(config, obs_name)
        try:
            rep = clean_nirspec_obs(obs_obj.workspace_dir, to, dry_run=not apply_)
        except (ValueError, RuntimeError) as e:
            raise click.ClickException(str(e))
        for line in format_report(rep, obs_name):
            click.echo(line)
        if apply_ and rep.n_changed:
            click.echo(f"  re-synced {rep.lines_rehashed} line fit(s) to their spectra")
            _run_summary(cfg, obs_obj)
        elif not apply_ and rep.n_changed:
            click.echo("  (dry run; pass --apply to write)")


# ---------------------------------------------------------------------------
# Compound commands
# ---------------------------------------------------------------------------

@main.command()
@common_options
@processing_options
@click.option('--stage1', 'do_stage1', is_flag=True, help='Run stage 1.')
@click.option('--stage2', 'do_stage2', is_flag=True, help='Run stage 2 (IFU).')
@click.option('--stage2a', 'do_stage2a', is_flag=True, help='Run stage 2a.')
@click.option('--stage2b', 'do_stage2b', is_flag=True, help='Run stage 2b.')
@click.option('--stage3', 'do_stage3', is_flag=True, help='Run stage 3.')
@click.option('--zfit', 'do_zfit', is_flag=True, help='Run redshift fitting.')
@click.option('--summary', 'do_summary', is_flag=True, help='Generate summary.')
@click.option('--linefit', 'do_linefit', is_flag=True,
              help='Fit emission lines at the inspected redshift (not part of --all: '
                   'needs `campfire pull` after inspection).')
@click.option('--all', 'do_all', is_flag=True, help='Run all reduction stages (not linefit).')
@mode_options
def run(config, obs, source_ids, processes, overwrite,
        do_stage1, do_stage2, do_stage2a, do_stage2b, do_stage3, do_zfit, do_summary,
        do_linefit, do_all, gratings, filters):
    """Run multiple pipeline stages in sequence.

    --grating / --filter confine every stage to those settings; the summary
    still covers every product on disk, since deploy reads it whole. The
    sources that observations.toml excludes are left out of every stage and
    of the summary.
    """
    from campfire_pipeline.nirspec.stage1 import run_stage1 as _run_stage1
    from campfire_pipeline.nirspec.stage2 import run_stage2a, run_stage2b
    from campfire_pipeline.nirspec.stage3 import run_stage3 as _run_stage3

    if not any([do_all, do_stage1, do_stage2, do_stage2a, do_stage2b, do_stage3, do_zfit,
                do_summary, do_linefit]):
        raise click.UsageError("Specify at least one stage flag, or use --all.")
    requested = dict(do_stage1=do_stage1, do_stage2=do_stage2, do_stage2a=do_stage2a,
                     do_stage2b=do_stage2b, do_stage3=do_stage3, do_zfit=do_zfit,
                     do_summary=do_summary)

    for obs_name in obs:
        cfg, obs_obj, paths = _setup(config, obs_name)
        _apply_modes(obs_obj, gratings, filters)
        sids = _resolve_source_ids(source_ids, obs_obj)

        do_zfit, do_summary = (do_all or requested[k] for k in ('do_zfit', 'do_summary'))
        if obs_obj.mode == 'ifu':
            _run_ifu(cfg, obs_obj, processes, overwrite, do_all=do_all,
                     **{k: requested[k] for k in ('do_stage1', 'do_stage2', 'do_stage3',
                                                  'do_stage2a', 'do_stage2b')})
            do_stage1 = do_stage2a = do_stage2b = do_stage3 = False
        else:
            if do_stage2:
                _require_mode(obs_obj, 'ifu', 'run --stage2')
            do_stage1, do_stage2a, do_stage2b, do_stage3 = (
                do_all or requested[k] for k in ('do_stage1', 'do_stage2a', 'do_stage2b',
                                                 'do_stage3'))

        if do_stage1:
            sc = get_stage_config('stage1', cfg, obs_obj)
            _run_stage1(obs_obj, sc, n_processes=processes, overwrite=overwrite)

        if do_stage2a:
            sc = get_stage_config('stage2', cfg, obs_obj)
            run_stage2a(obs_obj, sc, source_ids=sids, n_processes=processes, overwrite=overwrite, cfg=cfg)

        if do_stage2b:
            sc = get_stage_config('stage2', cfg, obs_obj)
            run_stage2b(obs_obj, sc, source_ids=sids, n_processes=processes, overwrite=overwrite)

        if do_stage3:
            sc = get_stage_config('stage3', cfg, obs_obj)
            _run_stage3(obs_obj, sc, cfg, source_ids=sids, n_processes=processes, overwrite=overwrite)

        if do_summary:
            _run_summary(cfg, obs_obj)

        if do_zfit:
            sids_list = sids if sids != 'all' else None
            _fit_redshifts(
                obs_name=obs_obj.name,
                config=cfg,
                source_ids=sids_list,
                overwrite=overwrite,
                workspace_dir=obs_obj.workspace_dir,
                n_processes=processes,
                gratings=_as_list(gratings),
                filters=_as_list(filters),
                sources=obs_obj.sources,
            )
            # Re-generate summary with redshift results
            if do_summary:
                _run_summary(cfg, obs_obj)

        if do_linefit:
            from campfire_pipeline.nirspec.linefit_stage import run_linefit
            sids_list = sids if sids != 'all' else None
            run_linefit(obs_obj, cfg, source_ids=sids_list, overwrite=overwrite,
                        n_processes=processes,
                        gratings=_as_list(gratings), filters=_as_list(filters))


# ---------------------------------------------------------------------------
# Utility commands
# ---------------------------------------------------------------------------

@main.command('make-templates')
@click.option('--config', default=None, help='Path to configuration file.')
@click.option('--overwrite', is_flag=True, help='Rebuild grids that are already current.')
def make_templates(config, overwrite):
    """Build the redshift fitter's template grids locally.

    Grids that are missing or stale (built by other code or config) are
    rebuilt; current ones are kept unless --overwrite is given. Building needs
    the bagpipes fork with its BPASS stellar grids. zfit doesn't need this:
    it downloads the published grids it lacks, and builds only those that
    aren't published.
    """
    import os
    from campfire_pipeline.nirspec.templates import (
        TemplateGridError, make_sfhz_template_grid, sfhz_fingerprint, sfhz_grid_spec,
        template_grid_status)

    cfg = load_config(config)
    setup_environment(cfg)

    template_grids_config = resolve_template_grid_paths(cfg)
    if not template_grids_config:
        raise click.ClickException("No [nirspec.template_grids] section found in config")

    for name, grid_config in template_grids_config.items():
        output_file = os.path.abspath(grid_config['file'])
        try:
            spec = sfhz_grid_spec(grid_config)
            _, problem = template_grid_status(output_file, sfhz_fingerprint(spec))
            if problem is None and not overwrite:
                click.echo(f"'{name}' template grid is current: {output_file}")
                continue
            click.echo(f"\n=== Building '{name}' template grid ({problem or 'overwrite'}) ===")
            make_sfhz_template_grid(**spec, output_file=output_file)
        except TemplateGridError as e:
            raise click.ClickException(f"'{name}': {e}")


if __name__ == '__main__':
    main()

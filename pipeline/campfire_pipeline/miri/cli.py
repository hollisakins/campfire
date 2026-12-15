"""
MIRI imaging CLI.

    cfpipe miri process    # per-exposure phase (detector1 -> preview)
    cfpipe miri align      # align phase (fields with [<field>.miri.align].enabled)
    cfpipe miri combine    # ensemble phase (apply_mask -> resample)
    cfpipe miri <step>     # any individual step
    cfpipe miri run --all  # whole pipeline
    cfpipe miri status     # per-exposure CFP_* completion table
    cfpipe miri reset      # clear CFP_* keys / wipe canonical files
    cfpipe miri expmap     # exposure maps + field layout
"""

from campfire_pipeline import _thread_caps  # noqa: F401  (must precede numpy/matplotlib)

import os

import click

from campfire_pipeline.common import cfp as cfp_mod
from campfire_pipeline.common.cli import VariadicOption, resolve_tiles
from campfire_pipeline.common.io import log
from campfire_pipeline.config import load_config, setup_environment
from campfire_pipeline.imaging.cli import (
    common_options, config_check_options, epoch_option, processing_options,
    run_checked as _run_checked, tile_option,
)
from campfire_pipeline.miri.field import MiriField
from campfire_pipeline.miri.orchestrate import (
    CFP_STEPS, STEP_NAMES, run_align, run_combine, run_process, run_step,
)

# Steps that cannot be re-run on their own output: image2 would calibrate
# twice, and bkg's corrections are not stored. `reset --from` refuses them
# (and detector1, which is `--uncal`). superbg stores its template, so it can.
_NOT_RESETTABLE = {'detector1', 'image2', 'bkg'}
_FLAG_FILE_STEPS = {'outlier'}
_LABELS = {'detector1': 'det1', 'image2': 'img2', 'edge': 'edge',
           'superbg': 'sbkg', 'bkg': 'bkg', 'preview': 'prev',
           'align': 'algn', 'apply_mask': 'mask', 'outlier': 'out'}


def _setup(config_path, field_name):
    config = load_config(config_path)
    setup_environment(config)
    try:
        field_obj = MiriField.load(field_name)
    except FileNotFoundError as e:
        raise click.ClickException(
            f"{e}\n\nMIRI reductions need a fields.toml at "
            "$CAMPFIRE_ROOT/config/fields.toml with a [<field>.miri] table.")
    except ValueError as e:
        raise click.ClickException(str(e))
    field_obj.setup_workspace()
    return config, field_obj


def _filters(filters, field_obj):
    return list(filters) if filters else list(field_obj.filters)


@click.group()
@click.version_option(package_name='campfire-pipeline')
def main():
    """CAMPFIRE MIRI imaging reduction pipeline."""


@main.command()
@common_options
@processing_options
@tile_option
def process(config, field, filters, processes, overwrite, tiles):
    """Run the process phase (detector1 -> preview).

    The super-background always uses every exposure of a filter, whatever
    ``--tiles`` says.
    """
    cfg, field_obj = _setup(config, field)
    run_process(field_obj, cfg, filters=_filters(filters, field_obj),
                n_processes=processes, overwrite=overwrite,
                tiles=resolve_tiles(field_obj, tiles))


@main.command()
@common_options
@processing_options
def align(config, field, filters, processes, overwrite):
    """Run the align phase: after process, before combine."""
    cfg, field_obj = _setup(config, field)
    run_align(field_obj, cfg, filters=_filters(filters, field_obj),
              n_processes=processes, overwrite=overwrite)


@main.command()
@common_options
@processing_options
@tile_option
@epoch_option
@click.option('--include-unaligned', is_flag=True,
              help='Include exposures the align phase left NOT_ALIGNED.')
@config_check_options
def combine(config, field, filters, processes, overwrite, tiles, epoch,
            include_unaligned, allow_unhashed, allow_config_mismatch):
    """Run the combine phase (apply_mask -> resample)."""
    cfg, field_obj = _setup(config, field)
    _run_checked(run_combine, field_obj, cfg,
                 filters=_filters(filters, field_obj),
                 n_processes=processes, overwrite=overwrite,
                 tiles=resolve_tiles(field_obj, tiles), epoch=epoch,
                 include_unaligned=include_unaligned,
                 allow_unhashed=allow_unhashed,
                 allow_config_mismatch=allow_config_mismatch)


@main.command()
@common_options
@processing_options
@tile_option
@epoch_option
@click.option('--process', 'do_process', is_flag=True,
              help='Run the process phase.')
@click.option('--align', 'do_align', is_flag=True,
              help='Run the align phase.')
@click.option('--combine', 'do_combine', is_flag=True,
              help='Run the combine phase.')
@click.option('--all', 'do_all', is_flag=True, help='Run all phases.')
@click.option('--include-unaligned', is_flag=True,
              help='Include NOT_ALIGNED exposures in the combine.')
@config_check_options
def run(config, field, filters, processes, overwrite, tiles, epoch,
        do_process, do_align, do_combine, do_all, include_unaligned,
        allow_unhashed, allow_config_mismatch):
    """Run process, align and/or combine in one invocation."""
    if do_all:
        do_process = do_combine = True
    if not (do_process or do_align or do_combine or do_all):
        raise click.UsageError(
            "Specify --process, --align, --combine, or --all.")
    cfg, field_obj = _setup(config, field)
    filter_list = _filters(filters, field_obj)
    tile_list = resolve_tiles(field_obj, tiles)
    from campfire_pipeline.config import get_nircam_step_config
    align_on = get_nircam_step_config('align', cfg, field_obj).get(
        'enabled', False)
    if do_process:
        run_process(field_obj, cfg, filters=filter_list,
                    n_processes=processes, overwrite=overwrite,
                    tiles=tile_list)
    if do_align or (do_all and align_on):
        run_align(field_obj, cfg, filters=filter_list, n_processes=processes,
                  overwrite=overwrite)
    if do_combine:
        _run_checked(run_combine, field_obj, cfg, filters=filter_list,
                     n_processes=processes, overwrite=overwrite,
                     tiles=tile_list, epoch=epoch,
                     include_unaligned=include_unaligned,
                     allow_unhashed=allow_unhashed,
                     allow_config_mismatch=allow_config_mismatch)


def _make_step_command(step_name):
    def _cmd(config, field, filters, processes, overwrite, tiles, epoch,
             **checks):
        cfg, field_obj = _setup(config, field)
        _run_checked(run_step, step_name, field_obj, cfg,
                     filters=_filters(filters, field_obj),
                     n_processes=processes, overwrite=overwrite,
                     tiles=resolve_tiles(field_obj, tiles), epoch=epoch,
                     **checks)
    if step_name == 'resample':
        # a standalone resample writes mosaic manifests, so it takes the
        # combine's config check and its overrides
        _cmd = config_check_options(_cmd)
    for option in (epoch_option, tile_option, processing_options,
                   common_options):
        _cmd = option(_cmd)
    return click.command(name=step_name,
                         help=f"Run the {step_name} step.")(_cmd)


for _name in STEP_NAMES:
    if _name != 'align':
        main.add_command(_make_step_command(_name))


def _steps_of(path, flags_dir):
    """CFP stamps of one exposure: the canonical's, with the combine stamps
    taken from its flag file."""
    from campfire_pipeline.imaging import flags as flags_mod
    steps = cfp_mod.get_steps(path, keyset=cfp_mod.MIRI)
    for k in flags_mod.FLAG_KEYS:
        steps.pop(k, None)
    steps.update(flags_mod.steps(flags_dir, path))
    return steps


@main.command()
@common_options
@click.option('--filters', multiple=True, default=None, cls=VariadicOption,
              help='Filters to check (default: all from field).')
def status(config, field, filters):
    """Show CFP_* completion status for each canonical exposure."""
    cfg, field_obj = _setup(config, field)
    cols = [(n, k) for n, k in CFP_STEPS if k is not None]
    for filt in _filters(filters, field_obj):
        exposures = sorted(field_obj.get_exposure_files(filt))
        if not exposures:
            log(f'{filt}: no canonical exposure files in '
                f'{field_obj.filter_dir(filt)}')
            continue
        flags_dir = field_obj.filter_dir(filt, work=True)
        rows = {os.path.basename(f).removesuffix('.fits'):
                _steps_of(f, flags_dir) for f in exposures}
        width = max(len(r) for r in rows) + 2
        log('')
        log(f'Field: {field_obj.name}  |  Filter: {filt}  |  '
            f'{len(rows)} exposures')
        log('  Legend: + = done, . = not yet, s = skipped (n/a)')
        log(' ' * width + ''.join(_LABELS[n].ljust(5) for n, _ in cols))
        for root, steps in rows.items():
            cells = ''
            for _, key in cols:
                cell = ('.' if key not in steps else
                        's' if str(steps[key]).startswith('skipped') else '+')
                cells += cell.ljust(5)
            log(root.ljust(width) + cells)
        log('')
        for name, key in cols:
            done = sum(1 for s in rows.values() if key in s)
            log(f'  {_LABELS[name]:5s} {done:>3d}/{len(rows)} done')


@main.command()
@common_options
@click.option('--filters', multiple=True, default=None, cls=VariadicOption,
              help='Filters to reset (default: all from field).')
@click.option('--from', 'from_step', default=None,
              type=click.Choice([n for n in STEP_NAMES if n != 'resample']),
              help='Clear CFP_<step> and every later CFP key.')
@click.option('--uncal', is_flag=True,
              help='Delete every canonical exposure file of the filters.')
@click.option('--yes', is_flag=True, help='Skip the confirmation prompt.')
def reset(config, field, filters, from_step, uncal, yes):
    """Reset CFP keys (or wipe canonical files) to re-run from a given step.

    ``--from <step>`` clears the step's stamp and every later one; the data is
    not touched. It is refused for detector1, image2 and bkg, whose effect
    would compound on a re-run (use ``--uncal``). ``--from superbg`` is
    allowed: the step undoes its stored template and flags before it rebuilds.
    """
    if bool(uncal) == bool(from_step):
        raise click.UsageError("Specify exactly one of --uncal, --from <step>.")
    if from_step in _NOT_RESETTABLE:
        raise click.ClickException(
            f"--from {from_step!r} would leave already-changed SCI on disk; "
            f"use --uncal to start over from the raw files.")
    cfg, field_obj = _setup(config, field)
    from campfire_pipeline.imaging import flags as flags_mod
    key = dict(CFP_STEPS).get(from_step)
    on_work = from_step in _FLAG_FILE_STEPS
    affected = []
    for filt in _filters(filters, field_obj):
        flags_dir = field_obj.filter_dir(filt, work=True)
        for f in field_obj.get_exposure_files(filt, work=on_work):
            if uncal or (flags_mod.has_step(flags_dir, f, key) if on_work
                         else cfp_mod.has_step(f, key, keyset=cfp_mod.MIRI)):
                affected.append((f, flags_dir))
    what = ('DELETE' if uncal else f'CLEAR {key}+ on')
    log(f'Reset action: {what} {len(affected)} exposure(s)')
    if not affected:
        log('Nothing to reset.')
        return
    if not yes and not click.confirm('Proceed?'):
        log('Aborted.')
        return
    for path, flags_dir in affected:
        if uncal:
            os.remove(path)
        elif on_work:
            flags_mod.clear_step(flags_dir, path, 'OUT')
        else:
            cfp_mod.clear_from(path, key, keyset=cfp_mod.MIRI)
        log(f'  {"removed" if uncal else "cleared"} {os.path.basename(path)}')


if __name__ == '__main__':
    main()


@main.command()
@common_options
@click.option('--filters', multiple=True, default=None, cls=VariadicOption,
              help='Filters to search (default: all from field).')
@click.option('--max-days', type=float, default=None,
              help='Search window in days (default: [miri.superbg].max_days).')
def auxiliary(config, field, filters, max_days):
    """List archive exposures that could fill the field's super-background.

    For each filter: the visits with fewer than ``min_pool`` of the field's
    own exposures within ``max_days``, and the other full-frame MIRI imaging
    taken inside that window, by observation. Queries MAST; the field's raw
    data must be downloaded. Write the chosen globs into
    ``[<field>.miri].auxiliary`` and download them with ``cfpipe download``.
    """
    from campfire_pipeline.config import get_nircam_step_config
    from campfire_pipeline.miri.auxiliary import report

    cfg, field_obj = _setup(config, field)
    from campfire_pipeline.miri.steps.superbg import filter_config, max_days_of
    import math

    step = get_nircam_step_config('superbg', cfg, field_obj)
    for filt in _filters(filters, field_obj):
        sb = filter_config(step, filt)
        days = max_days if max_days is not None else max_days_of(sb)
        if not math.isfinite(days):
            click.echo(f"{filt}: no time limit on the pool "
                       f"(max_days = 0); give --max-days to search")
            continue
        report(field_obj, [filt], float(days), int(sb.get('min_pool', 12)),
               echo=click.echo)


@main.command()
@common_options
@click.option('--filters', multiple=True, default=None, cls=VariadicOption,
              help='Filters to process (default: all from field).')
@click.option('--stage', type=click.Choice(['uncal', 'canonical']),
              default='canonical', show_default=True,
              help='Source files: uncal (raw quick-look) or canonical '
                   '(processed exposures).')
@click.option('--pixel-scale', type=float, default=0.5, show_default=True,
              help='Output pixel scale in arcsec/pix.')
@click.option('--padding', type=float, default=30.0, show_default=True,
              help='Sky padding around the union footprint, arcsec.')
@click.option('--out-dir', default=None,
              help='Base products dir; per-filter FITS/PDF/PNG land in '
                   '<out-dir>/<filter>/, the field layout + footprints at its '
                   'root (default: {products}/miri/<field>/).')
@click.option('--processes', '-p', default=1, type=int, show_default=True,
              help='Per-filter parallelism (one filter per worker).')
@click.option('--overwrite', is_flag=True,
              help='Rebuild even if the expmap FITS already exists '
                   '(plots + layout are always re-rendered).')
def expmap(config, field, filters, stage, pixel_scale, padding,
           out_dir, processes, overwrite):
    """Build per-filter exposure maps (FITS + light PDF + dark PNG), the field
    layout plot + coverage JSON, and footprint regions.

    NIRCam's command and code (``nircam/expmap.py``), with MIRI's footprint:
    the science pixels of each calibrated exposure (``miri/footprint.py``).
    """
    _, field_obj = _setup(config, field)
    from campfire_pipeline.imaging.expmap import run_expmap
    run_expmap(
        field_obj,
        filters=_filters(filters, field_obj),
        stage=stage,
        pixel_scale=pixel_scale,
        padding=padding,
        out_dir=out_dir,
        n_processes=processes,
        overwrite=overwrite,
    )

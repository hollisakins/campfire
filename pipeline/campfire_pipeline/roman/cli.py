"""
Roman WFI imaging CLI. Level 2 files are downloaded by
``cfpipe download --instrument romanwfi`` (``roman/download.py``).

    cfpipe romanwfi process    # per-exposure phase (ingest -> bkg -> detect -> preview)
    cfpipe romanwfi align      # align phase (fields with [<field>.romanwfi.align].enabled)
    cfpipe romanwfi combine    # ensemble phase (apply_mask -> resample)
    cfpipe romanwfi <step>     # any individual step
    cfpipe romanwfi run --all  # whole pipeline
    cfpipe romanwfi status     # per-exposure CFP_* completion table
    cfpipe romanwfi reset      # clear CFP_* keys / wipe canonical files
"""

from campfire_pipeline import _thread_caps  # noqa: F401  (must precede numpy/matplotlib)

import os

import sys

import click

from campfire_pipeline.common import cfp as cfp_mod
from campfire_pipeline.common.cli import VariadicOption, resolve_tiles
from campfire_pipeline.imaging.shard import parse_shard, shard_option
from campfire_pipeline.common.io import log
from campfire_pipeline.config import load_config, setup_environment
from campfire_pipeline.imaging.cli import (  # noqa: F401
    add_commands, common_options, echo_tile_status, tile_status_options, config_check_options, epoch_option, processing_options,
    run_checked as _run_checked, tile_option,
)
from campfire_pipeline.roman.field import RomanField
from campfire_pipeline.roman.orchestrate import (
    CFP_STEPS, STEP_NAMES, align_enabled, run_align, run_combine,
    run_combine_shard, run_process, run_step,
)

# bkg's corrections are not stored, so it cannot be re-run on its own output;
# `reset --from` refuses it. `reset --from ingest` is `--canonical`.
_NOT_RESETTABLE = {'ingest', 'bkg'}
_FLAG_FILE_STEPS = {'outlier'}
_LABELS = {'ingest': 'ing', 'bkg': 'bkg', 'preview': 'prev', 'align': 'algn',
           'apply_mask': 'mask', 'outlier': 'out'}


def _setup(config_path, field_name):
    config = load_config(config_path)
    setup_environment(config)
    try:
        field_obj = RomanField.load(field_name)
    except FileNotFoundError as e:
        raise click.ClickException(
            f"{e}\n\nRoman reductions need a fields.toml at "
            "$CAMPFIRE_ROOT/config/fields.toml with a [<field>.romanwfi] "
            "table.")
    except ValueError as e:
        raise click.ClickException(str(e))
    field_obj.setup_workspace()
    return config, field_obj


def download_field(field_obj, filters=None, dry_run=False, token=None,
                   workers=4):
    """The ``download`` command: bring the field's Level 2 files up to date
    (``roman/download.download_roman_field``). Returns the number of files
    that failed."""
    import os

    from campfire_pipeline.roman.download import download_roman_field
    return download_roman_field(
        field_obj, os.path.dirname(field_obj.raw_root), filters=filters,
        dry_run=dry_run, token=token, workers=workers)


def _filters(filters, field_obj):
    return list(filters) if filters else list(field_obj.filters)


@click.group()
@click.version_option(package_name='campfire-pipeline')
def main():
    """CAMPFIRE Roman WFI imaging reduction pipeline."""


@main.command()
@common_options
@processing_options
@shard_option
def process(config, field, filters, processes, overwrite, shard):
    """Run the process phase (ingest -> bkg -> detect -> preview).

    ``--shard K/N`` processes every N-th exposure, starting at the K-th.
    """
    cfg, field_obj = _setup(config, field)
    try:
        shard = parse_shard(shard)
    except ValueError as e:
        raise click.UsageError(str(e))
    run_process(field_obj, cfg, filters=_filters(filters, field_obj),
                n_processes=processes, overwrite=overwrite, shard=shard)


@main.command()
@common_options
@click.option('--filters', multiple=True, default=None, cls=VariadicOption,
              help='Filters whose Level 2 files to cover (default: all).')
@click.option('--mag-max', default=None, type=float,
              help='Faintest Gaia G (default: 20.5).')
@click.option('--overwrite', is_flag=True,
              help='Query again, also when the catalog covers the field.')
def refcat(config, field, filters, mag_max, overwrite):
    """Make the field's catalog of Gaia stars, which align fits to. Needs
    the network; run it before align."""
    from campfire_pipeline.config import get_step_config
    from campfire_pipeline.roman import refcat as _refcat
    cfg, field_obj = _setup(config, field)
    try:
        _refcat.build(field_obj,
                      get_step_config('align', cfg, field_obj),
                      filters=_filters(filters, field_obj),
                      mag_max=(_refcat.DEFAULT_MAG_MAX if mag_max is None
                               else mag_max), overwrite=overwrite)
    except ValueError as e:
        raise click.ClickException(str(e))


@main.command()
@common_options
@processing_options
@tile_option
@epoch_option
@click.option('--include-unaligned', is_flag=True,
              help='Include exposures the align phase left NOT_ALIGNED.')
@shard_option
@config_check_options
def combine(config, field, filters, processes, overwrite, tiles, epoch,
            include_unaligned, shard, allow_unhashed, allow_config_mismatch):
    """Run the combine phase (apply_mask -> resample).

    ``--shard K/N`` combines every N-th work unit, starting at the K-th: a
    region field's blocks of sky cells, as ``status --by tile`` lists them,
    each in a work directory of its own; any other field's tiles. The N
    jobs can run at once. A shard stops, naming them, when exposures it
    needs are not processed or aligned.
    """
    cfg, field_obj = _setup(config, field)
    if shard:
        try:
            _run_checked(run_combine_shard, field_obj, cfg,
                         parse_shard(shard),
                         filters=_filters(filters, field_obj),
                         tiles=resolve_tiles(field_obj, tiles), epoch=epoch,
                         n_processes=processes, overwrite=overwrite,
                         include_unaligned=include_unaligned,
                         allow_unhashed=allow_unhashed,
                         allow_config_mismatch=allow_config_mismatch)
        except (RuntimeError, ValueError) as e:
            raise click.ClickException(str(e))
        return
    _run_checked(run_combine, field_obj, cfg,
                 filters=_filters(filters, field_obj),
                 n_processes=processes, overwrite=overwrite,
                 tiles=resolve_tiles(field_obj, tiles), epoch=epoch,
                 include_unaligned=include_unaligned,
                 allow_unhashed=allow_unhashed,
                 allow_config_mismatch=allow_config_mismatch)


# process and combine are above: Roman's process is sharded, and its
# combine's shards are blocks of sky cells.
add_commands(main, sys.modules[__name__], steps=STEP_NAMES,
             commands=('align', 'run'), all_aligns=align_enabled, help={
    'align': "Run the align phase (each exposure fitted to the catalog): "
             "after process, before combine.",
    'run': """Run process, align and/or combine in one invocation.

    ``--all`` includes the align phase only for a field that enables it.
    """,
})


def _steps_of(path, flags_dir):
    """CFP stamps of one exposure: the canonical's, with the combine stamps
    taken from its flag file."""
    from campfire_pipeline.imaging import flags as flags_mod
    steps = cfp_mod.get_steps(path, keyset=cfp_mod.ROMANWFI)
    for k in flags_mod.FLAG_KEYS:
        steps.pop(k, None)
    steps.update(flags_mod.steps(flags_dir, path))
    return steps


def stage_counts(field_obj, filt):
    """Where the field's Level 2 files of one filter stand, stage by stage,
    from records a scratch purge leaves: the Level 2 index, the detections
    files (``roman/sources.py``) and the field's map table."""
    from campfire_pipeline.roman import align as align_mod
    from campfire_pipeline.roman import sources
    l2 = field_obj.get_l2_files(filt)
    names = {os.path.basename(field_obj.exposure_path(f)) for f in l2}
    kept, _ = sources.of_field(field_obj, filt, make=False)
    processed = {n for n, p in kept.items() if p.endswith(sources.SUFFIX)}
    on_disk = {os.path.basename(p) for p in field_obj.get_exposure_files(filt)}
    table = align_mod.read_table(field_obj, filt)
    methods = {}
    if table is not None:
        for row in table:
            if str(row['name']) in names:
                method = (str(row['method']) if 'method' in table.colnames
                          else 'tie')
                methods[method] = methods.get(method, 0) + 1
    return dict(level2=len(names), processed=len(processed),
                on_disk=len(on_disk), aligned=methods,
                not_aligned=len(names) - sum(methods.values()))


def _log_stages(field_obj, filt, counts, aligned=True):
    n = counts['level2']
    log(f'Field: {field_obj.name}  |  Filter: {filt}  |  {n} Level 2 file(s)')
    log(f"  process  {counts['processed']:>6d}/{n} have detections on record; "
        f"{counts['on_disk']} exposure(s) on disk")
    if not aligned:
        log('  align    off: the Level 2 WCS as delivered')
    else:
        fitted = {m: c for m, c in counts['aligned'].items() if m != 'level2'}
        how = ', '.join(f'{c} {m}' for m, c in sorted(fitted.items())) or '0'
        log(f"  align    {sum(fitted.values()):>6d}/{n} fitted ({how}); "
            f"{counts['aligned'].get('level2', 0)} on their Level 2 WCS; "
            f"{counts['not_aligned']} not in the table")


@main.command()
@common_options
@click.option('--filters', multiple=True, default=None, cls=VariadicOption,
              help='Filters to check (default: all from field).')
@click.option('--summary', is_flag=True,
              help='Only the counts per stage, not a line per exposure.')
@click.option('--processes', '-p', default=1, type=int, show_default=True,
              help='Processes that read Level 2 files new to the index '
                   '(after a download).')
@tile_status_options
def status(config, field, filters, summary, processes, by, grid, check, epoch):
    """Show where the field stands: counts per stage, then the CFP_*
    completion status of each canonical exposure on disk; or with
    ``--by tile`` how far each tile's exposures have come."""
    cfg, field_obj = _setup(config, field)
    field_obj.l2_index(processes=processes)
    if by == 'tile':
        echo_tile_status(cfg, field_obj, _filters(filters, field_obj), grid,
                         check, epoch)
        if field_obj.region:
            # the work units of a combine (`combine --shard`), and which
            # still have something to make
            from campfire_pipeline.roman import plan
            click.echo()
            for filt in _filters(filters, field_obj):
                for line in plan.block_report(field_obj, cfg, filt):
                    click.echo(line)
        return
    cols = [(n, k) for n, k in CFP_STEPS if k is not None]
    for filt in _filters(filters, field_obj):
        log('')
        _log_stages(field_obj, filt, stage_counts(field_obj, filt),
                    aligned=align_enabled(field_obj, cfg))
        if summary:
            continue
        exposures = sorted(field_obj.get_exposure_files(filt))
        if not exposures:
            log(f'{filt}: no canonical exposures of the field\'s Level 2 '
                'files on disk (process makes them)')
            continue
        flags_dir = field_obj.filter_dir(filt, work=True)
        rows = {os.path.basename(f).removesuffix('.fits'):
                _steps_of(f, flags_dir) for f in exposures}
        width = max(len(r) for r in rows) + 2
        log('')
        log(f'{len(rows)} exposure(s) on disk')
        log('  Legend: + = done, . = not yet')
        log(' ' * width + ''.join(_LABELS[n].ljust(5) for n, _ in cols))
        for root, steps in rows.items():
            log(root.ljust(width) + ''.join(
                ('+' if key in steps else '.').ljust(5) for _, key in cols))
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
@click.option('--canonical', is_flag=True,
              help='Delete every canonical exposure file of the filters '
                   '(the Level 2 files under raw/ are kept).')
@click.option('--yes', is_flag=True, help='Skip the confirmation prompt.')
def reset(config, field, filters, from_step, canonical, yes):
    """Reset CFP keys (or wipe canonical files) to re-run from a given step.

    ``--from <step>`` clears the step's stamp and every later one; the data is
    not touched. It is refused for ingest and bkg, whose effect would compound
    on a re-run: use ``--canonical`` and ingest again.
    """
    if bool(canonical) == bool(from_step):
        raise click.UsageError(
            "Specify exactly one of --canonical, --from <step>.")
    if from_step in _NOT_RESETTABLE:
        raise click.ClickException(
            f"--from {from_step!r} would leave already-changed SCI on disk; "
            f"use --canonical to start over from the Level 2 files.")
    cfg, field_obj = _setup(config, field)
    from campfire_pipeline.imaging import flags as flags_mod
    key = dict(CFP_STEPS).get(from_step)
    on_work = from_step in _FLAG_FILE_STEPS
    affected = []
    for filt in _filters(filters, field_obj):
        flags_dir = field_obj.filter_dir(filt, work=True)
        for f in field_obj.get_exposure_files(filt, work=on_work):
            if canonical or (
                    flags_mod.has_step(flags_dir, f, key) if on_work
                    else cfp_mod.has_step(f, key, keyset=cfp_mod.ROMANWFI)):
                affected.append((f, flags_dir))
    what = ('DELETE' if canonical else f'CLEAR {key}+ on')
    log(f'Reset action: {what} {len(affected)} exposure(s)')
    if not affected:
        log('Nothing to reset.')
        return
    if not yes and not click.confirm('Proceed?'):
        log('Aborted.')
        return
    for path, flags_dir in affected:
        if canonical:
            os.remove(path)
        elif on_work:
            flags_mod.clear_step(flags_dir, path, 'OUT')
        else:
            cfp_mod.clear_from(path, key, keyset=cfp_mod.ROMANWFI)
        log(f'  {"removed" if canonical else "cleared"} '
            f'{os.path.basename(path)}')


if __name__ == '__main__':
    main()

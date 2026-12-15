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

import click

from campfire_pipeline.common import cfp as cfp_mod
from campfire_pipeline.common.cli import VariadicOption, resolve_tiles
from campfire_pipeline.common.io import log
from campfire_pipeline.config import load_config, setup_environment
from campfire_pipeline.imaging.cli import (
    common_options, config_check_options, epoch_option, processing_options,
    run_checked as _run_checked, tile_option,
)
from campfire_pipeline.roman.field import RomanField
from campfire_pipeline.roman.orchestrate import (
    CFP_STEPS, STEP_NAMES, align_enabled, parse_part, run_align, run_block,
    run_combine, run_process, run_step,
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


def _filters(filters, field_obj):
    return list(filters) if filters else list(field_obj.filters)


@click.group()
@click.version_option(package_name='campfire-pipeline')
def main():
    """CAMPFIRE Roman WFI imaging reduction pipeline."""


@main.command()
@common_options
@processing_options
@tile_option
@click.option('--part', default=None, metavar='K/N',
              help='Only for a run on several nodes; one job needs none. '
                   'Process the K-th of N parts of the exposures: the parts '
                   'share none, so N jobs can run at once, one per node '
                   '(`cfpipe romanwfi plan --process-jobs N` writes them).')
def process(config, field, filters, processes, overwrite, tiles, part):
    """Run the process phase (ingest -> bkg -> detect -> preview)."""
    cfg, field_obj = _setup(config, field)
    try:
        part = parse_part(part)
    except ValueError as e:
        raise click.UsageError(str(e))
    run_process(field_obj, cfg, filters=_filters(filters, field_obj),
                n_processes=processes, overwrite=overwrite,
                tiles=resolve_tiles(field_obj, tiles), part=part)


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
    from campfire_pipeline.config import get_nircam_step_config
    from campfire_pipeline.roman import refcat as _refcat
    cfg, field_obj = _setup(config, field)
    try:
        _refcat.build(field_obj,
                      get_nircam_step_config('align', cfg, field_obj),
                      filters=_filters(filters, field_obj),
                      mag_max=(_refcat.DEFAULT_MAG_MAX if mag_max is None
                               else mag_max), overwrite=overwrite)
    except ValueError as e:
        raise click.ClickException(str(e))


@main.command()
@common_options
@processing_options
def align(config, field, filters, processes, overwrite):
    """Run the align phase (each exposure fitted to the catalog): after
    process, before combine."""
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
@click.option('--block', default=None,
              help='Combine one block of a region field\'s sky cells '
                   '(e.g. x56-59y56-59, as `cfpipe romanwfi plan` names '
                   'them), in a work directory of its own: jobs for '
                   'different blocks can run at once.')
@config_check_options
def combine(config, field, filters, processes, overwrite, tiles, epoch,
            include_unaligned, block, allow_unhashed, allow_config_mismatch):
    """Run the combine phase (apply_mask -> resample)."""
    cfg, field_obj = _setup(config, field)
    if block:
        if tiles or epoch:
            raise click.UsageError('--block takes no --tiles or --epoch.')
        for filt in _filters(filters, field_obj):
            try:
                _run_checked(run_block, field_obj, cfg, filt, block,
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
    """Run process, align and/or combine in one invocation.

    ``--all`` includes the align phase only for a field that enables it.
    """
    if do_all:
        do_process = do_combine = True
    if not (do_process or do_align or do_combine or do_all):
        raise click.UsageError(
            "Specify --process, --align, --combine, or --all.")
    cfg, field_obj = _setup(config, field)
    filter_list = _filters(filters, field_obj)
    tile_list = resolve_tiles(field_obj, tiles)
    if do_process:
        run_process(field_obj, cfg, filters=filter_list,
                    n_processes=processes, overwrite=overwrite,
                    tiles=tile_list)
    if do_align or (do_all and align_enabled(field_obj, cfg)):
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
    return click.command(name=step_name, help=f"Run the {step_name} step.")(_cmd)


for _name in STEP_NAMES:
    if _name != 'align':
        main.add_command(_make_step_command(_name))


def _steps_of(path, flags_dir):
    """CFP stamps of one exposure: the canonical's, with the combine stamps
    taken from its flag file."""
    from campfire_pipeline.imaging import flags as flags_mod
    steps = cfp_mod.get_steps(path, keyset=cfp_mod.ROMANWFI)
    for k in flags_mod.FLAG_KEYS:
        steps.pop(k, None)
    steps.update(flags_mod.steps(flags_dir, path))
    return steps


@main.command()
@common_options
@click.option('--filters', multiple=True, default=None, cls=VariadicOption,
              help='Filters to plan (default: all from field).')
@click.option('--process-jobs', default=1, type=int, show_default=True,
              help='Split the process phase into this many jobs, to run it '
                   'on several nodes at once. The default is one plain '
                   '`process` command.')
@click.option('--processes', '-p', default=1, type=int, show_default=True,
              help='Processes each job runs with (written into the lines); '
                   'also those that read Level 2 files new to the index.')
@click.option('--out', default=None,
              help='Directory for the job lists (default: only print the '
                   'plan).')
@click.option('--all-blocks', 'all_blocks', is_flag=True,
              help='List every block, also those whose cells are all '
                   'current.')
def plan(config, field, filters, process_jobs, processes, out, all_blocks):
    """Cut a region field's run into jobs.

    Prints the field's sky cells with coverage and their blocks, from the
    Level 2 index alone, and the commands of the run in order: process,
    align, then one combine per block. With --out it writes the combine
    commands to `<field>_<filter>_combine.jobs`, one block per line; the
    lines can run at once. Process is one command unless --process-jobs
    splits it for several nodes, into `<field>_<filter>_process.jobs`.

    A block whose cells are all current is left out: each cell's manifest
    records what it was made from (Level 2 files, maps, masks, config), and
    the plan compares that with now, without opening an exposure.
    """
    from campfire_pipeline.roman import plan as plan_mod
    cfg, field_obj = _setup(config, field)
    field_obj.l2_index(processes=processes)
    if not field_obj.region:
        raise click.ClickException(
            f"field '{field_obj.name}' has no region: only a field on a "
            f"projection region of the Roman sky map is cut into sky cells "
            f"and blocks.")
    extra = f' --config {config}' if config else ''
    for filt in _filters(filters, field_obj):
        found = plan_mod.config_blocks(field_obj, cfg, filt)
        n_l2 = len(field_obj.get_l2_files(filt))
        cells = sum(len(b.cells) for b in found)
        current = plan_mod.current_cells(field_obj, cfg, filt)
        empty = plan_mod.empty_cells(field_obj, cfg, filt)
        log(f'Field: {field_obj.name}  |  Filter: {filt}  |  {n_l2} Level 2 '
            f'file(s), {cells} sky cell(s) with coverage ({len(current)} '
            f'current' + (f', {len(empty)} of them empty' if empty else '')
            + f'), {len(found)} block(s)')
        if empty:
            log(f'  Empty (too little usable sky, no files): '
                f'{", ".join(sorted(empty))}')
        todo = []
        for b in found:
            done = sum(1 for c in b.cells if c in current)
            if done == len(b.cells) and not all_blocks:
                log(f'  {b.name}: {len(b.cells)} cell(s), all current')
                continue
            todo.append(b)
            gone = len(plan_mod.missing_exposures(field_obj, b))
            log(f'  {b.name}: {len(b.cells)} cell(s) ({done} current), '
                f'{len(b.inputs)} input(s), {len(b.compared)} exposure(s) '
                f'needed' + (f', {gone} not processed' if gone else ''))
        found = todo
        if not found:
            log('  Every cell is current: nothing to run.')
            continue
        base = f'cfpipe romanwfi {{}} --field {field_obj.name} ' \
               f'--filters {filt}{extra}'
        n = max(1, min(int(process_jobs), n_l2 or 1))
        process = ([f"{base.format('process')} -p {processes}"] if n == 1 else
                   [f"{base.format('process')} -p {processes} --part {k}/{n}"
                    for k in range(1, n + 1)])
        combine = [f"{base.format('combine')} -p {processes} --block "
                   f"{b.name[len(field_obj.region):]}" for b in found]
        paths = {}
        if out:
            os.makedirs(out, exist_ok=True)
            for kind, lines in (('process', process), ('combine', combine)):
                path = os.path.join(
                    out, f'{field_obj.name}_{filt}_{kind}.jobs')
                if kind == 'process' and n == 1:
                    if os.path.exists(path):
                        os.remove(path)      # an earlier, split plan's
                    continue
                paths[kind] = path
                with open(paths[kind], 'w') as fh:
                    fh.write('\n'.join(lines) + '\n')
        log('  The run, in order:')
        if n == 1:
            log(f'    1. {process[0]}')
        else:
            log(f"    1. the {n} lines of "
                f"{paths.get('process', 'the process list (--out writes it)')}"
                f", one per node, at once (they share no exposure)")
        log(f"    2. {base.format('align')} -p {processes}")
        log(f"    3. the {len(combine)} lines of "
            f"{paths.get('combine', 'the combine list (--out writes it)')}, "
            f"at once or in any order (one block each)")
        log('  The download must be complete before step 1, and each step '
            'done before the next.')
        if align_enabled(field_obj, cfg):
            log(f'  Step 2 needs the catalog: `cfpipe romanwfi refcat --field '
                f'{field_obj.name}`, where there is a network connection.')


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
def status(config, field, filters, summary, processes):
    """Show where the field stands: counts per stage, then the CFP_*
    completion status of each canonical exposure on disk."""
    cfg, field_obj = _setup(config, field)
    field_obj.l2_index(processes=processes)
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

"""Command-line options every imaging instrument's commands take
(``cfpipe <instrument> ...``), and the wrapper that turns a combine's config
refusal into a command-line error."""

import click

from campfire_pipeline.common.cli import VariadicOption, resolve_tiles
from campfire_pipeline.common.io import log
from campfire_pipeline.imaging.shard import parse_shard, shard_option


def common_options(f):
    """``--config`` and ``--field``."""
    f = click.option('--config', default=None,
                     help='Path to configuration file.')(f)
    f = click.option('--field', required=True,
                     help='Field name from fields.toml.')(f)
    return f


def processing_options(f):
    """``--filters``, ``-p`` / ``--processes``, ``--overwrite``."""
    f = click.option('--filters', multiple=True, default=None,
                     cls=VariadicOption,
                     help='Filters to process (default: all from field).')(f)
    f = click.option('--processes', '-p', default=1, type=int,
                     help='Number of parallel processes.')(f)
    f = click.option('--overwrite', is_flag=True,
                     help='Overwrite existing products.')(f)
    return f


def tile_option(f):
    """``--tiles``: runtime tile selection.

    A runtime parameter, not a config key, of the combine phase and its
    steps: it chooses which mosaics are built and which exposures the
    combine's steps work on (those overlapping the named tiles, by their
    ``S_REGION`` footprint). It never changes what an exposure is compared
    with, and it is not an option of ``process`` or ``align``, whose steps
    work on the whole selection. Default: the tiles of the field's default
    grid.
    """
    return click.option('--tiles', multiple=True, default=None,
                        cls=VariadicOption,
                        help='Tile name(s) to build (default: the default '
                             "grid's tiles).")(f)


def grid_option(f):
    """``--grid``: build the tiles of a grid other than the field's default
    one. It stands for that grid's tiles, so it scopes a run as ``--tiles``
    with those names does, and cannot be given with it."""
    return click.option('--grid', default=None,
                        help="Build this grid's tiles instead of the "
                             "default grid's (not with --tiles).")(f)


def tile_status_options(f):
    """``--by``, ``--grid``, ``--check`` and ``--epoch`` of a ``status``
    command (``imaging/tilestatus.py``)."""
    f = click.option(
        '--epoch', default=None,
        help="With --by tile: the named epoch's exposures and "
             "mosaics.")(f)
    f = click.option(
        '--check', is_flag=True,
        help='With --by tile: test each built mosaic against the current '
             'exposures and config, and say why a stale one is (slow: '
             'opens every exposure).')(f)
    f = click.option(
        '--grid', default=None,
        help="With --by tile: this grid's tiles instead of the default "
             "grid's.")(f)
    f = click.option(
        '--by', type=click.Choice(['exposure', 'tile']), default='exposure',
        show_default=True,
        help='A line per exposure (the steps each has finished) or per '
             'tile (how far the exposures that touch it have come).')(f)
    return f


def echo_tile_status(cfg, field_obj, filters, grid=None, check=False,
                     epoch=None):
    """Print ``status --by tile`` for one field."""
    from campfire_pipeline.imaging import tilestatus
    try:
        lines = tilestatus.by_tile(field_obj, cfg, grid=grid, filters=filters,
                                   check=check, epoch=epoch)
    except ValueError as e:
        raise click.ClickException(str(e))
    scope = f", epoch '{epoch}'" if epoch else ''
    click.echo(f"{field_obj.name} / {field_obj.instrument}, grid "
               f"'{grid or field_obj.default_grid}'{scope}")
    click.echo()
    if not lines:
        click.echo('No selected exposure touches a tile of this grid.')
        return
    for line in lines:
        click.echo(line)


def epoch_option(f):
    """``--epoch``: runtime epoch selection.

    A runtime parameter, not a config key. Selects one named epoch from
    fields.toml (``[<field>.<instrument>.epochs.<name>]``) — a subset of the field's
    exposures, defined by file globs and/or a date range. It scopes the whole
    combine phase (apply_mask → resample) to that subset, mirroring ``--tiles``,
    and adds the epoch name as a trailing segment on the mosaic filename
    (``mosaic_<instrument>_<filter>_<field>_<scale>_<tile>_<epoch>``). Default: the
    full field (no epoch segment).
    """
    return click.option('--epoch', default=None,
                        help='Epoch name from fields.toml (subset of exposures; '
                             'adds a filename segment). Default: full field.')(f)


def config_check_options(f):
    """``--allow-unhashed`` / ``--allow-config-mismatch``: the overrides for
    the combine config check.

    Combine refuses input exposures whose step config hashes (the ``CFH_*``
    header cards) differ from the current config, and exposures that carry
    none because they were processed before the hashes existed.
    """
    f = click.option('--allow-unhashed', is_flag=True,
                     help='Combine exposures that carry no config hashes '
                          '(processed before they existed).')(f)
    f = click.option('--allow-config-mismatch', is_flag=True,
                     help='Combine exposures processed under a different '
                          'config (default: refuse; `process` reprocesses '
                          'them).')(f)
    return f


def run_checked(fn, *args, **kwargs):
    """Run a combine entry point, turning its config refusal into a CLI error."""
    from campfire_pipeline.imaging.orchestrate import ConfigMismatchError
    try:
        return fn(*args, **kwargs)
    except ConfigMismatchError as e:
        raise click.ClickException(str(e))


# ---------------------------------------------------------------------------
# The commands every imaging instrument has
# ---------------------------------------------------------------------------

_HELP = {
    'process': "Run the process phase.",
    'align': "Run the align phase: after process, before combine.",
    'combine': "Run the combine phase.",
    'run': "Run process, align and/or combine in one invocation.",
}


def add_commands(group, ns, *, steps, commands=('process', 'align', 'combine',
                                                'run'),
                 all_aligns=None, help=None, instrument=None, archive=True):
    """Add the phase commands and one command per step to an instrument's
    command *group*.

    *ns* is the instrument's command-line module. The commands look up in it,
    when they run, ``_setup(config, field)`` (the loaded config and field),
    ``_filters(filters, field)`` and the instrument's ``run_process``,
    ``run_align``, ``run_combine`` and ``run_step``.

    *steps* are the names a single-step command is made for (``align`` is the
    align command). *commands* are the phase commands to make: an instrument
    whose phase takes an option of its own leaves it out and defines the
    command itself. *all_aligns(field, config)* says whether ``run --all``
    includes the align phase (default: always). *help* replaces the help text
    of a command or step, by name. *instrument* is the instrument's
    description, for a package that holds several (default: the package's
    ``INSTRUMENT``). With *archive* off there is no ``download`` and no
    ``discover`` command.
    """
    help = {**_HELP, **(help or {})}

    def download(config, field, filters, dry_run, token, processes):
        import os
        import sys
        _, field_obj = ns._setup(config, field)
        try:
            failed = ns.download_field(
                field_obj, filters=list(filters) if filters else None,
                dry_run=dry_run,
                token=token or os.environ.get('MAST_API_TOKEN'),
                workers=processes)
        except ValueError as e:
            raise click.ClickException(str(e))
        except KeyboardInterrupt:
            click.echo("\n\nInterrupted. Re-run to resume (files on disk "
                       "are skipped).")
            sys.exit(130)
        except Exception as e:      # the archive
            raise click.ClickException(
                f'The download failed ({type(e).__name__}: {e}).')
        if failed:
            sys.exit(1)

    download.__doc__ = (
        "Download the raw files the field selects that are not on disk.\n\n"
        "The programs are the ones the field's `files` name; what is "
        "fetched is what `files` take, less `skip`, in the field's filters.")
    download = click.option(
        '--processes', '-p', type=int, default=4, show_default=True,
        help='Number of parallel download streams.')(download)
    download = click.option(
        '--token', default=None,
        help='MAST API token for proprietary data (default: '
             '$MAST_API_TOKEN).')(download)
    download = click.option(
        '--dry-run', is_flag=True,
        help='List the files without downloading.')(download)
    download = click.option(
        '--filters', multiple=True, default=None, cls=VariadicOption,
        help='Only these filters (default: all from field).')(download)
    if archive:
        group.command('download')(common_options(download))

    def discover(config, field, radius, center):
        from campfire_pipeline.imaging import discover as discover_mod
        _, field_obj = ns._setup(config, field)
        try:
            lines = discover_mod.discover(field_obj, radius_arcmin=radius,
                                          center=center)
        except ValueError as e:
            raise click.ClickException(str(e))
        except Exception as e:      # the archive: slow, or down
            raise click.ClickException(
                f'The archive search failed ({type(e).__name__}: {e}). '
                f'Nothing was recorded; try again later.')
        for line in lines:
            click.echo(line)

    discover.__doc__ = (
        "Report the programs the archive holds on the field.\n\n"
        "A cone search: says which programs the field's `files` take, and "
        "prints the `files` line that would take the rest. Changes "
        "nothing. With no --radius, repeats the last search.")
    discover = click.option(
        '--center', type=float, nargs=2, default=None, metavar='RA DEC',
        help="The cone's center, in degrees (default: the tangent point "
             "of the field's default grid).")(discover)
    discover = click.option(
        '--radius', type=float, default=None,
        help="The cone's radius, in arcminutes.")(discover)
    if archive:
        group.command('discover')(common_options(discover))

    def resolved(config, field, filters, tiles=None, grid=None):
        cfg, field_obj = ns._setup(config, field)
        return (cfg, field_obj, ns._filters(filters, field_obj),
                resolve_tiles(field_obj, tiles, grid))

    def process(config, field, filters, processes, overwrite):
        cfg, field_obj, filter_list, _ = resolved(config, field, filters)
        ns.run_process(field_obj, cfg, filters=filter_list,
                       n_processes=processes, overwrite=overwrite)

    def align(config, field, filters, processes, overwrite):
        cfg, field_obj, filter_list, _ = resolved(config, field, filters)
        ns.run_align(field_obj, cfg, filters=filter_list,
                     n_processes=processes, overwrite=overwrite)

    def combine(config, field, filters, processes, overwrite, tiles, grid,
                epoch, shard, include_unaligned, allow_unhashed,
                allow_config_mismatch):
        cfg, field_obj, filter_list, tile_list = resolved(
            config, field, filters, tiles, grid)
        if shard:
            from campfire_pipeline.imaging import orchestrate as shared
            run_combine_shard = getattr(ns, 'run_combine_shard',
                                        shared.run_combine_shard)
            if include_unaligned:
                raise click.UsageError(
                    '--shard takes no --include-unaligned.')
            try:
                run_checked(run_combine_shard, field_obj, cfg,
                            parse_shard(shard), filters=filter_list,
                            n_processes=processes, overwrite=overwrite,
                            tiles=tile_list, epoch=epoch,
                            step_runner=ns.run_step,
                            allow_unhashed=allow_unhashed,
                            allow_config_mismatch=allow_config_mismatch)
            except (RuntimeError, ValueError) as e:
                raise click.ClickException(str(e))
            return
        run_checked(ns.run_combine, field_obj, cfg, filters=filter_list,
                    n_processes=processes, overwrite=overwrite,
                    tiles=tile_list, epoch=epoch,
                    include_unaligned=include_unaligned,
                    allow_unhashed=allow_unhashed,
                    allow_config_mismatch=allow_config_mismatch)

    def run(config, field, filters, processes, overwrite, tiles, grid,
            epoch, do_process, do_align, do_combine, do_all,
            include_unaligned, allow_unhashed, allow_config_mismatch):
        if do_all:
            do_process = do_combine = True
        if not (do_process or do_align or do_combine):
            raise click.UsageError(
                "Specify --process, --align, --combine, or --all.")
        cfg, field_obj, filter_list, tile_list = resolved(
            config, field, filters, tiles, grid)
        if do_process:
            if tiles or grid:
                log('process: --tiles and --grid do not apply to the process '
                    'phase; processing the whole field')
            ns.run_process(field_obj, cfg, filters=filter_list,
                           n_processes=processes, overwrite=overwrite)
        if do_align or (do_all and (all_aligns is None
                                    or all_aligns(field_obj, cfg))):
            if tiles or grid:
                log('align: --tiles and --grid do not apply to the align phase; '
                    'aligning the whole field')
            ns.run_align(field_obj, cfg, filters=filter_list,
                         n_processes=processes, overwrite=overwrite)
        if do_combine:
            run_checked(ns.run_combine, field_obj, cfg, filters=filter_list,
                        n_processes=processes, overwrite=overwrite,
                        tiles=tile_list, epoch=epoch,
                        include_unaligned=include_unaligned,
                        allow_unhashed=allow_unhashed,
                        allow_config_mismatch=allow_config_mismatch)

    include_unaligned = click.option(
        '--include-unaligned', is_flag=True,
        help='Include exposures the align phase left NOT_ALIGNED in the '
             'combine (default: quarantine them).')
    phases = [
        click.option('--process', 'do_process', is_flag=True,
                     help='Run the process phase (always over the whole '
                          'field: --tiles does not apply).'),
        click.option('--align', 'do_align', is_flag=True,
                     help='Run the align phase (always over the whole field: '
                          '--tiles does not apply).'),
        click.option('--combine', 'do_combine', is_flag=True,
                     help='Run the combine phase.'),
        click.option('--all', 'do_all', is_flag=True,
                     help='Run all phases: process, align (where the field '
                          'has it), combine.'),
    ]
    # Decorators are applied innermost first, so each list is the reverse of
    # the order the options are shown in.
    made = {
        'process': (process, [processing_options, common_options]),
        'align': (align, [processing_options, common_options]),
        'combine': (combine, [config_check_options, include_unaligned,
                              shard_option, epoch_option, grid_option,
                              tile_option,
                              processing_options, common_options]),
        'run': (run, [config_check_options, include_unaligned,
                      *reversed(phases), epoch_option, grid_option,
                      tile_option, processing_options, common_options]),
    }
    for name in commands:
        fn, options = made[name]
        for option in options:
            fn = option(fn)
        group.add_command(click.command(name=name, help=help[name])(fn))

    # --tiles is an option of the combine's steps only
    from importlib import import_module
    if instrument is None:
        instrument = import_module(
            ns.__name__.rsplit('.', 1)[0] + '.instrument').INSTRUMENT
    combine_steps = {s.name for s in instrument.combine}
    for step in steps:
        if step != 'align':
            group.add_command(_step_command(
                ns, step, help.get(step, f"Run the {step} step."),
                tiles_apply=step in combine_steps))


def _step_command(ns, step, help, tiles_apply=True):
    def cmd(config, field, filters, processes, overwrite, epoch, tiles=None,
            grid=None, **checks):
        cfg, field_obj = ns._setup(config, field)
        run_checked(ns.run_step, step, field_obj, cfg,
                    filters=ns._filters(filters, field_obj),
                    n_processes=processes, overwrite=overwrite,
                    tiles=resolve_tiles(field_obj, tiles, grid), epoch=epoch,
                    **checks)
    options = [epoch_option, processing_options, common_options]
    if tiles_apply:
        options.insert(1, tile_option)
    if step == 'resample':
        # a standalone resample writes mosaic manifests, so it takes the
        # combine's config check and its overrides; it also builds mosaics,
        # so it takes --grid
        cmd = config_check_options(cmd)
        options.insert(1, grid_option)
    for option in options:
        cmd = option(cmd)
    return click.command(name=step, help=help)(cmd)

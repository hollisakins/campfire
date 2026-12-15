"""Command-line options every imaging instrument's commands take
(``cfpipe <instrument> ...``), and the wrapper that turns a combine's config
refusal into a command-line error."""

import click

from campfire_pipeline.common.cli import VariadicOption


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

    A runtime parameter, not a config key. On ``process``/``align``/``combine``
    it pre-filters the exposure set to dithers overlapping the named tile(s)
    (gated on the ``S_REGION`` footprint), so a single tile can be reduced
    without processing the whole field; on ``resample`` it additionally scopes
    which mosaics are drizzled. Default: all tiles / all exposures.
    """
    return click.option('--tiles', multiple=True, default=None,
                        cls=VariadicOption,
                        help='Tile name(s) to scope the run to '
                             '(default: all tiles / all exposures).')(f)


def epoch_option(f):
    """``--epoch``: runtime epoch selection.

    A runtime parameter, not a config key. Selects one named epoch from
    fields.toml (``[<field>.epochs.<name>]``) — a subset of the field's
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

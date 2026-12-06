"""
NIRCam CLI — Click entry point for the canonical-exposure pipeline.

Top-level commands:

    cfpipe nircam process    # per-exposure phase (detector1 → jhat)
    cfpipe nircam combine    # ensemble phase    (apply_mask → resample)
    cfpipe nircam <step>     # any individual step
    cfpipe nircam run --all  # whole pipeline
    cfpipe nircam check      # tile-staleness probe
    cfpipe nircam mosaic-exp # backfill per-tile exposure maps (_exp.fits)
    cfpipe nircam status     # per-exposure CFP_* completion table
    cfpipe nircam reset      # clear CFP_* keys / wipe canonical files

Per-step commands are registered programmatically from
``orchestrate.STEP_NAMES`` so the top-level help auto-includes them.
"""

from campfire_pipeline import _thread_caps  # noqa: F401  (must precede numpy/matplotlib)

import os

import click

from campfire_pipeline.config import load_config, setup_environment
from campfire_pipeline.nircam.field import Field
from campfire_pipeline.common.io import log
from campfire_pipeline.common import cfp as cfp_mod
from campfire_pipeline.common.cli import VariadicOption
from campfire_pipeline.nircam.orchestrate import (
    STEP_NAMES, ALL_STEPS, CFP_STEPS, PROCESS_STEPS, COMBINE_STEPS,
    _active_process_steps, run_align, run_process, run_combine, run_step,
)
from campfire_pipeline.nircam.refcat.cli import refcat as refcat_group


# Steps whose mutation is not reversible by re-running on the already-mutated
# data (subtraction or photom that would compound). `cfpipe nircam reset
# --from <step>` refuses these — the user must `--uncal` to redo them
# correctly.
_SCI_MUTATING_STEPS = {
    'jackknife', 'wisp', 'image2', 'bkg',
}

# Combine ensemble steps whose CFP stamp (CFP_BPIX/CFP_OUT) lives in the
# exposure's combine flag file rather than on the frozen canonical — `reset
# --from` must target the flag files for these. apply_mask is excluded: its
# CFP_MASK lives on the canonical.
_COMBINE_WORK_CFP_STEPS = {'bad_pixel', 'outlier'}

# Short labels for the status command's column headers (max 4 chars).
_STEP_LABELS = {
    'detector1':   'det1',
    'jackknife':   'jack',
    'persistence': 'pers',
    'wisp':        'wisp',
    'image2':      'img2',
    'edge':        'edge',
    'bkg':         'bkg',
    'diag_striping': 'strp',
    'wcs_shift':   'shft',
    'preview':     'prev',
    'jhat':        'jhat',
    'align':       'algn',
    'apply_mask':  'mask',
    'spike_mask':  'spke',
    'bad_pixel':   'bpix',
    'outlier':     'out',
}


# ---------------------------------------------------------------------------
# Shared options
# ---------------------------------------------------------------------------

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
    (``mosaic_nircam_<filter>_<field>_<scale>_<tile>_<epoch>``). Default: the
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


def _run_checked(fn, *args, **kwargs):
    """Run a combine entry point, turning its config refusal into a CLI error."""
    from campfire_pipeline.nircam.orchestrate import ConfigMismatchError
    try:
        return fn(*args, **kwargs)
    except ConfigMismatchError as e:
        raise click.ClickException(str(e))


def _setup(config_path, field_name):
    """Load config + environment + field; set up the workspace."""
    config = load_config(config_path)
    setup_environment(config)
    try:
        field_obj = Field.load(field_name)
    except FileNotFoundError as e:
        raise click.ClickException(
            f"{e}\n\n"
            "NIRCam reductions need a fields.toml at "
            "$CAMPFIRE_ROOT/config/fields.toml. "
            "See pipeline/fields.example.toml for the schema."
        )
    except ValueError as e:
        raise click.ClickException(str(e))
    field_obj.setup_workspace()
    return config, field_obj


def _resolve_filters(filters, field_obj):
    if filters:
        return list(filters)
    return list(field_obj.filters)


# ---------------------------------------------------------------------------
# Top-level group
# ---------------------------------------------------------------------------

@click.group()
@click.version_option(package_name='campfire-pipeline')
def main():
    """CAMPFIRE NIRCam imaging reduction pipeline."""
    pass


# ---------------------------------------------------------------------------
# Phase commands
# ---------------------------------------------------------------------------

@main.command('clean-version-string', hidden=True)
@common_options
@click.option('--filters', multiple=True, default=None, cls=VariadicOption,
              help='Filters to clean (default: all from field).')
@click.option('--to', 'to', required=True,
              help='Release to stamp, e.g. 1.0.4 (must have a pipeline-vX.Y.Z tag).')
@click.option('--apply', 'apply_', is_flag=True,
              help='Write the changes. Without it, only report what would change.')
def clean_version_string(config, field, filters, to, apply_):
    """Rewrite +dev/+local CMPFRVER cards to a release, in place (use sparingly).

    For products reduced with an unreleased pipeline whose changes did not
    affect NIRCam output. Rewrites exposure and mosaic headers and mosaic
    manifests. See ``common/clean_version.py``.
    """
    from campfire_pipeline.common.clean_version import clean_nircam_filter_dir, format_report

    cfg, field_obj = _setup(config, field)
    for filt in _resolve_filters(filters, field_obj):
        try:
            rep = clean_nircam_filter_dir(field_obj.filter_dir(filt), to, dry_run=not apply_)
        except (ValueError, RuntimeError) as e:
            raise click.ClickException(str(e))
        for line in format_report(rep, f"{field}/{filt}"):
            click.echo(line)
        if not apply_ and rep.n_changed:
            click.echo("  (dry run; pass --apply to write)")


@main.command()
@common_options
@processing_options
@tile_option
def process(config, field, filters, processes, overwrite, tiles):
    """Run the per-exposure process phase (detector1 → jhat).

    ``--tiles`` restricts the phase to exposures overlapping the named tile(s)
    (detector1 gates on the uncal S_REGION footprint), so a single tile can be
    reduced without processing the whole field.
    """
    cfg, field_obj = _setup(config, field)
    run_process(field_obj, cfg,
                filters=_resolve_filters(filters, field_obj),
                n_processes=processes, overwrite=overwrite,
                tiles=list(tiles) if tiles else None)


@main.command()
@common_options
@processing_options
def align(config, field, filters, processes, overwrite):
    """Run the align phase: after process, before combine.

    For align-enabled fields ([<field>.align].enabled = true). One filter at a
    time, over the whole field: each visit is fitted to the catalog, then the
    filter's visits are tied to each other ([nircam.align].tie_visits, on by
    default). The catalog is [<field>.align].reference when the config names
    one, else [<field>.align].absolute; `cfpipe nircam refcat build` makes a
    reference catalog from the field's own data. Detections are stored with
    the exposures and reused, so re-aligning is cheap. There is no --tiles: an
    exposure has one WCS and a visit can straddle tiles.
    """
    cfg, field_obj = _setup(config, field)
    run_align(field_obj, cfg,
              filters=_resolve_filters(filters, field_obj),
              n_processes=processes, overwrite=overwrite)


@main.command()
@common_options
@processing_options
@tile_option
@epoch_option
@click.option('--include-unaligned', is_flag=True,
              help='Include exposures the align phase left NOT_ALIGNED in the '
                   'combine (default: quarantine them for align-enabled fields).')
@config_check_options
def combine(config, field, filters, processes, overwrite, tiles, epoch,
            include_unaligned, allow_unhashed, allow_config_mismatch):
    """Run the ensemble combine phase (apply_mask → resample).

    ``--epoch`` scopes the whole phase to one named epoch's exposure subset and
    labels the mosaics with the epoch name.
    """
    cfg, field_obj = _setup(config, field)
    _run_checked(run_combine, field_obj, cfg,
                 filters=_resolve_filters(filters, field_obj),
                 n_processes=processes, overwrite=overwrite,
                 tiles=list(tiles) if tiles else None,
                 epoch=epoch,
                 include_unaligned=include_unaligned,
                 allow_unhashed=allow_unhashed,
                 allow_config_mismatch=allow_config_mismatch)


@main.command()
@common_options
@processing_options
@tile_option
@epoch_option
@click.option('--process', 'do_process', is_flag=True,
              help='Run the process phase (per-exposure calibration; it does '
                   'not align an align-enabled field).')
@click.option('--align', 'do_align', is_flag=True,
              help='Run the align phase (fields with [<field>.align].enabled; '
                   'always over the whole field, --tiles does not apply).')
@click.option('--combine', 'do_combine', is_flag=True,
              help='Run the combine phase.')
@click.option('--all', 'do_all', is_flag=True,
              help='Run all phases: process, align, combine.')
@click.option('--include-unaligned', is_flag=True,
              help='Include NOT_ALIGNED exposures in the combine (default: '
                   'quarantine them for align-enabled fields).')
@config_check_options
def run(config, field, filters, processes, overwrite, tiles, epoch,
        do_process, do_align, do_combine, do_all, include_unaligned,
        allow_unhashed, allow_config_mismatch):
    """Run process, align, and/or combine in one invocation.

    Three phases, in that order: process (per-exposure calibration), align
    (align-enabled fields: each filter's visits fitted to the catalog and tied
    to each other) and combine. ``--all`` runs all three. ``--tiles`` applies
    to process and combine; align always works on the whole field. ``--epoch``
    applies only to the combine phase (process and align produce the shared
    canonical exposures every epoch draws from).
    """
    if do_all:
        do_process = do_align = do_combine = True
    if not (do_process or do_align or do_combine):
        raise click.UsageError(
            "Specify --process, --align, --combine, or --all."
        )

    tile_list = list(tiles) if tiles else None

    cfg, field_obj = _setup(config, field)
    filter_list = _resolve_filters(filters, field_obj)

    if do_process:
        run_process(field_obj, cfg, filters=filter_list,
                    n_processes=processes, overwrite=overwrite,
                    tiles=tile_list)
    if do_align:
        if tile_list:
            log('align: --tiles does not apply to the align phase; aligning '
                'the whole field')
        run_align(field_obj, cfg, filters=filter_list,
                  n_processes=processes, overwrite=overwrite)
    if do_combine:
        _run_checked(run_combine, field_obj, cfg, filters=filter_list,
                     n_processes=processes, overwrite=overwrite,
                     tiles=tile_list, epoch=epoch,
                     include_unaligned=include_unaligned,
                     allow_unhashed=allow_unhashed,
                     allow_config_mismatch=allow_config_mismatch)


# ---------------------------------------------------------------------------
# Per-step commands (auto-registered from STEP_NAMES)
# ---------------------------------------------------------------------------

def _make_step_command(step_name):
    """Build a Click command for a single step."""
    @click.command(name=step_name,
                   help=f"Run the {step_name} step.")
    @common_options
    @processing_options
    def _cmd(config, field, filters, processes, overwrite):
        cfg, field_obj = _setup(config, field)
        run_step(step_name, field_obj, cfg,
                 filters=_resolve_filters(filters, field_obj),
                 n_processes=processes, overwrite=overwrite)
    return _cmd


# resample and align carry the extra --tiles option (and align has a bespoke
# help string), so they are registered explicitly above/below rather than
# through the generic _make_step_command.
for _step_name in STEP_NAMES:
    if _step_name in ('resample', 'align'):
        continue
    main.add_command(_make_step_command(_step_name))


@main.command()
@common_options
@processing_options
@tile_option
@epoch_option
@config_check_options
def resample(config, field, filters, processes, overwrite, tiles, epoch,
             allow_unhashed, allow_config_mismatch):
    """Run the resample step.

    ``--epoch`` restricts the drizzle inputs to the named epoch's exposure
    subset and labels the mosaics with the epoch name.
    """
    cfg, field_obj = _setup(config, field)
    _run_checked(run_step, 'resample', field_obj, cfg,
                 filters=_resolve_filters(filters, field_obj),
                 n_processes=processes, overwrite=overwrite,
                 tiles=list(tiles) if tiles else None,
                 epoch=epoch,
                 allow_unhashed=allow_unhashed,
                 allow_config_mismatch=allow_config_mismatch)


# Refcat utilities: `cfpipe nircam refcat {query,extract,merge,compare}`
main.add_command(refcat_group)


# ---------------------------------------------------------------------------
# Per-tile RGB compositor
# ---------------------------------------------------------------------------

@main.command()
@common_options
@click.option('--tiles', multiple=True, default=None, cls=VariadicOption,
              help='Tile name(s) to render (default: all tiles in field).')
@click.option('--pixel-scale', default=None,
              help='Pixel scale label (e.g. "30mas"). '
                   'Defaults to [nircam.resample].pixel_scale.')
@click.option('--preview-max-dim', type=int, default=2048, show_default=True,
              help='Long-axis pixel cap for the downsampled preview PNG.')
@click.option('--processes', '-p', default=1, type=int, show_default=True,
              help='Number of parallel processes (one tile per worker).')
@click.option('--overwrite', is_flag=True,
              help='Re-render even if both output PNGs already exist.')
def rgb(config, field, tiles, pixel_scale, preview_max_dim, processes, overwrite):
    """Generate per-tile RGB PNGs from per-filter mosaics."""
    cfg, field_obj = _setup(config, field)
    if not field_obj.rgb:
        raise click.UsageError(
            f"No [{field}.rgb] block defined in fields.toml. "
            f"See pipeline/fields.example.toml for the schema."
        )
    from campfire_pipeline.nircam.rgb import run_rgb
    run_rgb(
        field_obj, cfg,
        tiles=list(tiles) if tiles else None,
        pixel_scale=pixel_scale,
        preview_max_dim=preview_max_dim,
        n_processes=processes,
        overwrite=overwrite,
    )


# ---------------------------------------------------------------------------
# Exposure maps
# ---------------------------------------------------------------------------

@main.command()
@common_options
@click.option('--filters', multiple=True, default=None, cls=VariadicOption,
              help='Filters to process (default: all from field).')
@click.option('--stage', type=click.Choice(['uncal', 'canonical']),
              default='canonical', show_default=True,
              help='Source files: uncal (raw quick-look) or canonical '
                   '(processed exposures post-jhat).')
@click.option('--pixel-scale', type=float, default=0.5, show_default=True,
              help='Output pixel scale in arcsec/pix.')
@click.option('--padding', type=float, default=30.0, show_default=True,
              help='Sky padding around the union footprint, arcsec.')
@click.option('--out-dir', default=None,
              help='Base products dir; per-filter FITS/PDF/PNG land in '
                   '<out-dir>/<filter>/, the field layout + footprints at its '
                   'root (default: {products}/nircam/<field>/).')
@click.option('--processes', '-p', default=1, type=int, show_default=True,
              help='Per-filter parallelism (one filter per worker).')
@click.option('--overwrite', is_flag=True,
              help='Rebuild even if the expmap FITS already exists '
                   '(plots + layout are always re-rendered).')
def expmap(config, field, filters, stage, pixel_scale, padding,
           out_dir, processes, overwrite):
    """Build per-filter exposure maps (FITS + light PDF + dark PNG), the field
    layout plot + coverage JSON, and footprint regions."""
    _, field_obj = _setup(config, field)
    from campfire_pipeline.nircam.expmap import run_expmap
    run_expmap(
        field_obj,
        filters=_resolve_filters(filters, field_obj),
        stage=stage,
        pixel_scale=pixel_scale,
        padding=padding,
        out_dir=out_dir,
        n_processes=processes,
        overwrite=overwrite,
    )


@main.command(name='mosaic-exp')
@common_options
@processing_options
@tile_option
def mosaic_exp(config, field, filters, processes, overwrite, tiles):
    """Backfill per-tile exposure maps (``<mosaic>_exp.fits``: EXPTIME + NEXP).

    New mosaics get one from ``resample``; this covers mosaics drizzled before
    that. Uses the i2d (or ``_aux``) CON cube + HDRTAB when present, else the
    manifest inputs' detector footprints. Reads only — never modifies a mosaic.
    """
    _, field_obj = _setup(config, field)
    from campfire_pipeline.nircam.mosaic_exp import run_exp_backfill
    run_exp_backfill(
        field_obj,
        _resolve_filters(filters, field_obj),
        tiles=list(tiles) if tiles else None,
        overwrite=overwrite,
        n_processes=processes,
    )


# ---------------------------------------------------------------------------
# Tile-staleness probe (kept from legacy CLI)
# ---------------------------------------------------------------------------

@main.command()
@common_options
@click.option('--filters', multiple=True, default=None, cls=VariadicOption,
              help='Filters to check (default: all from field).')
@tile_option
@epoch_option
def check(config, field, filters, tiles, epoch):
    """Report which mosaic tiles are stale and need re-mosaicking.

    ``--epoch`` reports staleness for the named epoch's mosaics (matching what
    ``combine``/``resample --epoch`` would build) instead of the full field.
    """
    from campfire_pipeline.nircam.manifest import get_stale_tiles
    from campfire_pipeline.config import get_nircam_step_config

    cfg, field_obj = _setup(config, field)
    filter_list = _resolve_filters(filters, field_obj)
    tile_list = list(tiles) if tiles else None

    _report_config_state(cfg, field_obj, filter_list, tile_list, epoch)

    any_stale = False
    for filtname in filter_list:
        # ``get_stale_tiles`` expects a stage_config-shaped dict with a
        # 'resample' sub-block, matching the legacy [nircam.stage3] layout.
        # Wrap the new flat config in that shape so the helper still works.
        resample_cfg = get_nircam_step_config('resample', cfg, field_obj)
        files_to_skip = resample_cfg.get('files_to_skip', [])
        wrapped = {
            'resample': resample_cfg,
            'files_to_skip': files_to_skip,
        }
        results = get_stale_tiles(field_obj, filtname, wrapped, tiles=tile_list,
                                  epoch=epoch)
        if not results:
            log(f'{filtname}: no tiles configured')
            continue

        stale = [r for r in results if r['stale']]
        fresh = [r for r in results if not r['stale']]

        if stale:
            any_stale = True
            for r in stale:
                reasons = '; '.join(r['reasons'])
                log(f'{filtname}/{r["tile"]}: STALE ({r["n_inputs"]} inputs)'
                    f' — {reasons}')
        for r in fresh:
            log(f'{filtname}/{r["tile"]}: up to date '
                f'({r["n_inputs"]} inputs)')

    if not any_stale:
        log('All tiles are up to date.')


def _report_config_state(cfg, field_obj, filter_list, tile_list, epoch):
    """Log, per filter, the exposures whose config hashes differ from the
    current config (``process`` would reprocess them) or that carry none."""
    from campfire_pipeline.common import cfp as _cfp
    from campfire_pipeline.config import hashed_steps, step_config_hashes
    from campfire_pipeline.nircam.orchestrate import _config_state
    from campfire_pipeline.nircam.status import StepStatus

    table = hashed_steps(field_obj)
    chain = _cfp.keyset_for(field_obj).keys
    expected = step_config_hashes(cfg, field_obj)
    keys = list(table.process.values())
    by_key = {v: k for k, v in table.process.items()}
    for filtname in filter_list:
        exposures = field_obj.get_exposure_files(filtname, tiles=tile_list,
                                                 epoch=epoch)
        if not exposures:
            continue
        scanned = StepStatus.scan(exposures, keys=chain)
        n_unhashed, steps, n_mismatched = 0, set(), 0
        for path in exposures:
            bad, none = _config_state(scanned, path, expected, keys, table)
            if bad:
                n_mismatched += 1
                steps.update(by_key[k] for k in bad)
            elif none:
                n_unhashed += 1
        if n_mismatched:
            log(f'{filtname}: {n_mismatched}/{len(exposures)} exposure(s) '
                f'processed under a different config '
                f'({", ".join(sorted(steps))}); `process` reprocesses them')
        if n_unhashed:
            log(f'{filtname}: {n_unhashed}/{len(exposures)} exposure(s) carry '
                f'no config hashes')
        if not (n_mismatched or n_unhashed):
            log(f'{filtname}: {len(exposures)} exposure(s) match the current '
                f'config')


@main.command()
@common_options
@click.option('--filters', multiple=True, default=None, cls=VariadicOption,
              help='Filters to check (default: all from field).')
def status(config, field, filters):
    """Show CFP_* completion status for each canonical exposure."""
    cfg, field_obj = _setup(config, field)
    filter_list = _resolve_filters(filters, field_obj)

    # Steps that stamp a CFP key (resample doesn't — it produces mosaics). Use
    # the field's ACTIVE process steps so an align-enabled field shows the
    # CFP_ALGN column (and jhat-fields show CFP_JHAT) rather than a dead column.
    # Process, then (align-enabled fields) the align phase, then combine.
    from campfire_pipeline.config import get_nircam_step_config
    align_on = get_nircam_step_config('align', cfg, field_obj).get('enabled', False)
    active = (_active_process_steps(cfg, field_obj)
              + ([('align', 'CFP_ALGN')] if align_on else [])
              + COMBINE_STEPS)
    steps_with_cfp = [(n, k) for n, k in active if k is not None]
    col_width = 5

    for filt in filter_list:
        exposures = field_obj.get_exposure_files(filt)
        if not exposures:
            log(f'{filt}: no canonical exposure files in '
                f'{field_obj.filter_dir(filt)}')
            continue

        # Read CFP_* once per exposure. Process stamps + CFP_MASK live on the
        # canonical; the combine ensemble stamps (CFP_BPIX/CFP_OUT) live in the
        # exposure's flag file, so take those from there — otherwise combine
        # steps would always render as "not done".
        from campfire_pipeline.nircam import flags as flags_mod
        flags_dir = field_obj.filter_dir(filt, work=True)
        per_exp = {}
        for f in sorted(exposures):
            rootname = os.path.basename(f).removesuffix('.fits')
            steps = cfp_mod.get_steps(f)
            for k in flags_mod.FLAG_KEYS:
                steps.pop(k, None)
            steps.update(flags_mod.steps(flags_dir, f))
            per_exp[rootname] = steps

        rootname_width = max(len(r) for r in per_exp) + 2
        log('')
        log(f'Field: {field_obj.name}  |  Filter: {filt}  |  '
            f'{len(per_exp)} exposures')
        log(f'  Legend: + = done, . = not yet, s = skipped (n/a)')

        # Header
        header = ' ' * rootname_width
        for name, _ in steps_with_cfp:
            header += _STEP_LABELS[name].ljust(col_width)
        log(header)

        # Per-exposure rows
        for rootname, steps in per_exp.items():
            row = rootname.ljust(rootname_width)
            for _, key in steps_with_cfp:
                if key not in steps:
                    cell = '.'
                else:
                    val = str(steps[key])
                    cell = 's' if val.startswith('skipped') else '+'
                row += cell.ljust(col_width)
            log(row)

        # Per-step summary
        log('')
        for name, key in steps_with_cfp:
            done = sum(1 for steps in per_exp.values() if key in steps)
            skipped = sum(1 for steps in per_exp.values()
                          if key in steps
                          and str(steps[key]).startswith('skipped'))
            done_real = done - skipped
            label = _STEP_LABELS[name]
            line = f'  {label:5s} {done_real:>3d}/{len(per_exp)} done'
            if skipped:
                line += f', {skipped} skipped'
            log(line)


@main.command()
@common_options
@click.option('--filters', multiple=True, default=None, cls=VariadicOption,
              help='Filters to reset (default: all from field).')
@click.option('--from', 'from_step', default=None,
              type=click.Choice(STEP_NAMES),
              help='Clear CFP_<step> + every later CFP key on each exposure '
                   '(the combine flag files for bad_pixel/outlier, the '
                   'canonical otherwise). Refuses SCI-mutating steps.')
@click.option('--uncal', 'uncal', is_flag=True,
              help='Delete every canonical exposure file (and any '
                   '_jump.fits sidecars) for the selected filters.')
@click.option('--yes', is_flag=True,
              help='Skip the confirmation prompt.')
def reset(config, field, filters, from_step, uncal, yes):
    """Reset CFP keys (or wipe canonical files) to re-run from a given step.

    Two modes, mutually exclusive:

      --from <step>   Clear CFP_<step> + every later CFP key on each
                      canonical exposure file. The data on disk is NOT
                      modified — only the provenance keys. The next run of
                      <step> will then process those exposures (since their
                      CFP key is gone). Refused for SCI-mutating steps to
                      avoid accidental double-subtraction; use --uncal for
                      those.

      --uncal         Delete every canonical exposure file (and any
                      *_jump.fits sidecars) for the selected filters.
                      Diagnostics PDFs and reference products
                      (bad_pixel_dir, refcat) are kept. The next run of
                      `cfpipe nircam process` builds them all fresh from
                      the raw uncal files.
    """
    if not (uncal or from_step):
        raise click.UsageError("Specify --uncal or --from <step>.")
    if uncal and from_step:
        raise click.UsageError(
            "--uncal and --from are mutually exclusive."
        )
    if from_step and from_step in _SCI_MUTATING_STEPS:
        raise click.ClickException(
            f"--from {from_step!r} would leave already-mutated SCI/VAR "
            f"data on disk; running {from_step} again would compound the "
            f"effect. Use --uncal to start over from the raw files."
        )

    cfg, field_obj = _setup(config, field)
    filter_list = _resolve_filters(filters, field_obj)

    # Confirmation
    if uncal:
        affected = []
        for filt in filter_list:
            affected.extend(field_obj.get_exposure_files(filt))
        action = (
            f"DELETE {len(affected)} canonical exposure files "
            f"(plus any _jump.fits sidecars) "
            f"across filters {filter_list}"
        )
    else:
        cfp_key = _step_to_cfp_key(from_step)
        # CFP_BPIX / CFP_OUT live in the combine flag files, not on the frozen
        # canonical, so resetting those steps targets the flag files.
        # Resetting a process step or apply_mask clears canonical keys, and the
        # combine re-run cascades automatically (a flag file is reset once its
        # canonical has been rewritten).
        from campfire_pipeline.nircam import flags as flags_mod
        on_work = from_step in _COMBINE_WORK_CFP_STEPS
        affected = []
        for filt in filter_list:
            flags_dir = field_obj.filter_dir(filt, work=True)
            affected.extend(
                f for f in field_obj.get_exposure_files(filt, work=on_work)
                if (flags_mod.has_step(flags_dir, f, cfp_key) if on_work
                    else cfp_mod.has_step(f, cfp_key))
            )
        where = 'flag files' if on_work else 'canonical exposures'
        action = (
            f"CLEAR {cfp_key}+ keys on "
            f"{len(affected)} {where} across filters {filter_list}"
        )

    log(f'Reset action: {action}')
    if not affected:
        log('Nothing to reset.')
        return

    if not yes and not click.confirm('Proceed?'):
        log('Aborted.')
        return

    if uncal:
        for path in affected:
            try:
                os.remove(path)
                log(f'  removed {os.path.basename(path)}')
            except OSError as e:
                log(f'  could not remove {path}: {e}')
            jump = path[:-len('.fits')] + '_jump.fits'
            if os.path.exists(jump):
                try:
                    os.remove(jump)
                except OSError:
                    pass
    else:
        cfp_key = _step_to_cfp_key(from_step)
        for path in affected:
            try:
                if from_step in _COMBINE_WORK_CFP_STEPS:
                    # bad_pixel is followed by outlier, so both go
                    planes = (('BPIX', 'OUT') if from_step == 'bad_pixel'
                              else ('OUT',))
                    flags_dir = field_obj.filter_dir(
                        os.path.basename(os.path.dirname(path)), work=True)
                    for plane in planes:
                        flags_mod.clear_step(flags_dir, path, plane)
                else:
                    cfp_mod.clear_from(path, cfp_key)
                log(f'  cleared {cfp_key}+ on {os.path.basename(path)}')
            except Exception as e:
                log(f'  could not clear keys on {path}: {e}')


def _step_to_cfp_key(step_name):
    """Look up the CFP_* key for a step (raises if it has none, e.g. resample).

    Uses ``CFP_STEPS`` so both ``jhat`` and ``align`` resolve (a field runs one
    or the other; ``reset --from`` on the absent one clears nothing)."""
    for name, key in CFP_STEPS:
        if name == step_name:
            if key is None:
                raise click.ClickException(
                    f"Step {step_name!r} has no CFP key — nothing to clear."
                )
            return key
    raise click.ClickException(f"Unknown step: {step_name!r}")


if __name__ == '__main__':
    main()

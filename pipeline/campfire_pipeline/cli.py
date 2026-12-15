"""
cfpipe — Unified CLI for the CAMPFIRE data reduction pipeline.

Usage:
    cfpipe nirspec stage1  --obs ember_uds_p4 -p 4
    cfpipe nircam  stage1  --field cosmos --filters f444w -p 4
    cfpipe info
    cfpipe config > my_config.toml
    cfpipe download --program 6585 --instrument nirspec
"""

from campfire_pipeline import _thread_caps  # noqa: F401  (must precede numpy/matplotlib)

import os
import sys
from pathlib import Path

import click

from campfire_pipeline.config import load_config, setup_environment, resolve_paths
from campfire_pipeline.common.version import get_reduction_version


# ---------------------------------------------------------------------------
# Top-level group
# ---------------------------------------------------------------------------

def _print_version(ctx, param, value):
    """Eager ``--version`` callback so the git interrogation is lazy.

    ``click.version_option(version=get_reduction_version())`` evaluated the
    version at module import — i.e. on *every* cfpipe invocation — and
    ``get_reduction_version()`` runs four git subprocesses including a
    ``git status`` walk of the pipeline subtree, which on a cluster NFS
    checkout is pure startup latency for commands that never print it.
    Reduction runs still resolve the version when they stamp CMPFRVER.
    """
    if not value or ctx.resilient_parsing:
        return
    click.echo(f'cfpipe, version {get_reduction_version()}')
    ctx.exit()


@click.group()
@click.option('--version', is_flag=True, expose_value=False, is_eager=True,
              callback=_print_version, help='Show the version and exit.')
def main():
    """CAMPFIRE data reduction pipeline."""
    pass


# ---------------------------------------------------------------------------
# Instrument subgroups
# ---------------------------------------------------------------------------

from campfire_pipeline.nirspec.cli import main as nirspec_cli
from campfire_pipeline.nircam.cli import main as nircam_cli
from campfire_pipeline.miri.cli import main as miri_cli
from campfire_pipeline.roman.cli import main as romanwfi_cli

main.add_command(nirspec_cli, 'nirspec')
main.add_command(nircam_cli, 'nircam')
main.add_command(miri_cli, 'miri')
main.add_command(romanwfi_cli, 'romanwfi')


# ---------------------------------------------------------------------------
# config command
# ---------------------------------------------------------------------------

@main.command()
def config():
    """Print the default configuration to stdout."""
    default_path = Path(__file__).parent / 'data' / 'config_default.toml'
    click.echo(default_path.read_text())


# ---------------------------------------------------------------------------
# version command
# ---------------------------------------------------------------------------

@main.command()
def version():
    """Print the version string a reduction would stamp into output headers."""
    click.echo(get_reduction_version())


# ---------------------------------------------------------------------------
# info command
# ---------------------------------------------------------------------------

@main.command()
@click.option('--config', 'config_path', default=None,
              help='Path to configuration file.')
def info(config_path):
    """Show pipeline environment and resolved paths."""
    import campfire_pipeline

    pkg_dir = Path(campfire_pipeline.__file__).parent

    click.echo("CAMPFIRE Pipeline")
    click.echo(f"  Python:         {sys.version.split()[0]}")

    try:
        import jwst
        click.echo(f"  jwst:           {jwst.__version__}")
    except ImportError:
        click.echo("  jwst:           not installed")

    click.echo(f"  Package:        {pkg_dir}")

    campfire_root = os.environ.get('CAMPFIRE_ROOT')
    click.echo()
    click.echo(f"  CAMPFIRE_ROOT:  {campfire_root or '~/campfire (default)'}")

    cfg = load_config(config_path)
    setup_environment(cfg)

    from campfire_pipeline.common.version import get_reduction_version
    version = get_reduction_version()
    click.echo(f"  Pipeline ver:   {version}")

    # CRDS settings
    crds_server = os.environ.get('CRDS_SERVER_URL', '(not set)')
    crds_context = os.environ.get('CRDS_CONTEXT', '(not set)')
    crds_path = os.environ.get('CRDS_PATH', '(not set)')
    click.echo()
    click.echo("  CRDS:")
    click.echo(f"    Server:       {crds_server}")
    click.echo(f"    Context:      {crds_context}")
    click.echo(f"    Cache:        {crds_path}")

    # Resolved paths
    try:
        paths = resolve_paths(cfg)
        click.echo()
        click.echo("  Paths:")
        click.echo(f"    data_dir:     {paths['data_dir']}")
        click.echo(f"    products_dir: {paths['products_dir']}")
    except RuntimeError as e:
        click.echo()
        click.echo(f"  Paths:          {e}")


# ---------------------------------------------------------------------------
# status command: an imaging field, across its instruments
# ---------------------------------------------------------------------------

def _imaging_setups():
    """``{instrument: _setup}`` of the imaging command-line modules."""
    from campfire_pipeline.miri import cli as miri
    from campfire_pipeline.nircam import cli as nircam
    from campfire_pipeline.roman import cli as roman
    return {'nircam': nircam._setup, 'miri': miri._setup,
            'romanwfi': roman._setup}


@main.command()
@click.argument('field')
@click.option('--by', type=click.Choice(['tile']), default='tile',
              show_default=True, help='What each line of the table is.')
@click.option('--grid', default=None,
              help="Show this grid's tiles instead of the default grid's.")
@click.option('--check', is_flag=True,
              help='Also test each built mosaic against the current '
                   'exposures and config, and mark it stale (slow: opens '
                   'every exposure).')
@click.option('--config', default=None, help='Path to configuration file.')
def status(field, by, grid, check, config):
    """Where an imaging field stands, tile by tile, for every instrument
    it has data from.

    Each cell counts the field's selected exposures that touch the tile and
    says how far they have come: not on disk, raw only, to build, built.
    """
    from campfire_pipeline.config import resolve_fields_file
    from campfire_pipeline.imaging import fieldsfile
    from campfire_pipeline.imaging import tilestatus as status_mod
    try:
        sections = fieldsfile.read(resolve_fields_file(None))
    except (FileNotFoundError, ValueError) as e:
        raise click.ClickException(str(e))
    if field not in sections:
        raise click.ClickException(
            f"Field '{field}' not found. Available: {list(sections)}")
    setups = _imaging_setups()
    fields = [setups[name](config, field) for name in setups
              if isinstance(sections[field].get(name), dict)]
    if not fields:
        raise click.ClickException(
            f"Field '{field}' has no instrument table "
            f"({', '.join(setups)}).")
    try:
        lines, nxt = status_mod.by_tile(fields, grid=grid, check=check)
    except ValueError as e:
        raise click.ClickException(str(e))
    grid_name = grid or fields[0][1].default_grid
    click.echo(f"{field}, grid '{grid_name}'")
    click.echo()
    if not lines:
        click.echo("No selected exposure touches a tile of this grid. "
                   "(Nothing downloaded yet? `cfpipe download --field` "
                   "writes the manifests this reads.)")
        return
    for line in lines:
        click.echo(line)
    if nxt:
        click.echo()
        click.echo('Next:')
        for command in nxt:
            click.echo(f'  {command}')


# ---------------------------------------------------------------------------
# download command
# ---------------------------------------------------------------------------

@main.command()
@click.option('--program', type=int, default=None,
              help='JWST or Roman program ID (Roman: or --field).')
@click.option('--field', 'field_name', default=None,
              help='Roman: bring a field of fields.toml up to date: the '
                   'programs its `files` name (or that it has on disk), '
                   'within its region; new and stale files are downloaded.')
@click.option('--discover', is_flag=True,
              help='Roman, with --field: also search the field\'s region on '
                   'MAST and report every program with imaging there (slow).')
@click.option('--download-discovered', is_flag=True,
              help='With --discover: also download the programs found that '
                   'the field\'s `files` globs admit.')
@click.option('--instrument', type=click.Choice(
              ['nirspec', 'nircam', 'miri', 'romanwfi'], case_sensitive=False),
              default='nirspec', help='Instrument (default: nirspec).')
@click.option('--obs-id', 'obs_ids', type=int, multiple=True,
              help='JWST observation number(s); repeat for multiple (e.g. --obs-id 1 --obs-id 2).')
@click.option('--filters', 'filters', multiple=True,
              help='NIRCam, MIRI, Roman WFI: restrict to these filters (repeat for multiple). Ignored for NIRSpec.')
@click.option('--target', 'targets', multiple=True,
              help='Cone-search center: object name (e.g. "M1") or "RA Dec" in '
                   'decimal degrees (e.g. "150.1163 2.2070"). Repeat for multiple.')
@click.option('--skycell-version', type=click.Choice(['1', '2']), default='2',
              show_default=True,
              help='Roman: the sky map version a sky-cell --target is read in. '
                   'The same name is a different cell in the two; archive '
                   'coadds made before romancal 1.2.0 use version 1. Mosaics '
                   'are always made on version 2.')
@click.option('--radius', type=float, default=None,
              help='Cone-search radius (default: 3 arcmin server-side; max: 30 arcmin). '
                   'Requires --target.')
@click.option('--radius-units', type=click.Choice(['arcmin', 'arcsec'],
              case_sensitive=False), default='arcmin', show_default=True,
              help='Units for --radius.')
@click.option('--exp-type', 'exp_types', multiple=True,
              help='Exposure type; repeat for several (default: NIRSpec MSA '
                   'and fixed slit, NIRCam imaging, MIRI imaging).')
@click.option('--msa-only', is_flag=True,
              help='NIRSpec: download only the MSA metadata files, '
                   'skipping the uncal files.')
@click.option('--download-dir', default=None,
              help='Download directory (default: $CAMPFIRE_ROOT/raw, or ~/campfire/raw if unset).')
@click.option('--dry-run', is_flag=True,
              help='List files without downloading.')
@click.option('--token', default=None,
              help='MAST API token for proprietary data. Falls back to $MAST_API_TOKEN env var.')
@click.option('--processes', '-p', type=int, default=4, show_default=True,
              help='Number of parallel download streams.')
@click.option('--backend', type=click.Choice(['tap', 'search'],
              case_sensitive=False), default='tap', show_default=True,
              help='How files are found: "tap" queries the MAST CAOM catalog '
                   'in one request; "search" uses the JWST Search API '
                   '(/search + /list_products), which can take very long '
                   'under load. --target always uses "search".')
def download(program, field_name, discover, download_discovered, instrument,
             obs_ids, filters, targets, skycell_version, radius, radius_units,
             exp_types, msa_only, download_dir, dry_run, token, processes,
             backend):
    """Download raw JWST data, or Roman WFI Level 2 data, from MAST.

    NIRSpec layout: $CAMPFIRE_ROOT/raw/nirspec/{PID}/{filename}
    NIRCam layout:  $CAMPFIRE_ROOT/raw/nircam/{PID}/{filter}/{filename}
                    plus a manifest.ecsv per PID directory.
    MIRI layout:    $CAMPFIRE_ROOT/raw/miri/{PID}/{filter}/{filename}
                    plus a manifest.ecsv per PID directory.
    Roman layout:   $CAMPFIRE_ROOT/raw/romanwfi/{PID}/{filter}/*_cal.asdf
                    plus a manifest.ecsv per PID directory. Found through the
                    Roman mission search; --target/--radius keep the detectors
                    whose footprint touches the cone or sky cell
                    (--skycell-version: which map names the cell). --obs-id,
                    --exp-type and --backend do not apply.

    Auxiliary metafiles (e.g. NIRSpec MSA metadata) are fetched first so
    reduction can begin while uncal files are still downloading. With
    --msa-only, just those metafiles are fetched, leaving the uncal files
    on MAST.
    """
    import requests
    from campfire_pipeline.common.query import (
        MastQueryError, MastTransientError, download_jwst_data,
        normalize_exp_types,
    )

    instrument_upper = instrument.upper()
    if field_name is not None and instrument_upper != 'ROMANWFI':
        raise click.BadParameter('--field applies to Roman WFI only.')
    if (discover or download_discovered) and field_name is None:
        raise click.BadParameter('--discover needs --field.')
    if download_discovered and not discover:
        raise click.BadParameter('--download-discovered needs --discover.')
    if field_name is not None and (program is not None or targets):
        raise click.BadParameter(
            '--field takes its programs and area from fields.toml: give '
            'neither --program nor --target.')
    if field_name is None and program is None:
        raise click.BadParameter('give --program (or, for Roman, --field).')
    if instrument_upper == 'ROMANWFI' and (obs_ids or exp_types):
        raise click.BadParameter(
            '--obs-id and --exp-type do not apply to Roman WFI.')
    if msa_only and instrument_upper != 'NIRSPEC':
        raise click.BadParameter('--msa-only applies to NIRSpec only.')
    if instrument_upper != 'ROMANWFI' and skycell_version != '2':
        raise click.BadParameter(
            '--skycell-version applies to Roman WFI sky-cell targets only.')
    try:
        exp_types = normalize_exp_types(exp_types, instrument_upper)
    except ValueError as e:
        raise click.BadParameter(str(e), param_hint='--exp-type')

    if download_dir is None:
        from campfire_pipeline.config import _get_campfire_root
        download_dir = os.path.join(_get_campfire_root(), 'raw')

    token = token or os.environ.get('MAST_API_TOKEN')

    if filters and instrument_upper not in ('NIRCAM', 'MIRI', 'ROMANWFI'):
        click.echo("Warning: --filters is ignored for NIRSpec.")
        filters = ()

    if processes < 1:
        raise click.BadParameter('--processes must be >= 1')

    radius_units_full = {'arcmin': 'arcminutes', 'arcsec': 'arcseconds'}[
        radius_units.lower()
    ]
    if radius is not None and not targets:
        raise click.BadParameter('--radius requires --target.')
    radius_arcmin = None
    if radius is not None:
        if radius <= 0:
            raise click.BadParameter('--radius must be positive.')
        radius_arcmin = radius if radius_units_full == 'arcminutes' else radius / 60.0
        # the Roman cone is applied here, to the footprints, so has no cap
        if radius_arcmin > 30 and instrument_upper != 'ROMANWFI':
            raise click.BadParameter(
                f'--radius {radius} {radius_units_full} exceeds the MAST '
                f'server-side cap of 30 arcminutes.'
            )

    if field_name is not None:
        from campfire_pipeline.roman.disk_index import DuplicateFileError
        from campfire_pipeline.roman.download import download_roman_field
        from campfire_pipeline.roman.field import RomanField
        try:
            field_obj = RomanField.load(field_name)
            field_obj.setup_workspace()
            failed = download_roman_field(
                field_obj, download_dir,
                filters=list(filters) if filters else None,
                discover_new=discover,
                download_discovered=download_discovered, dry_run=dry_run,
                token=token, workers=processes)
        except (ValueError, DuplicateFileError) as e:
            raise click.ClickException(str(e))
        except (requests.RequestException, RuntimeError) as e:
            raise click.ClickException(f"Roman download failed: {e}")
        except KeyboardInterrupt:
            click.echo("\n\nInterrupted. Re-run to resume (current files "
                       "are skipped).")
            sys.exit(130)
        if failed:
            sys.exit(1)
        return

    if instrument_upper == 'ROMANWFI':
        from campfire_pipeline.roman.download import download_roman_data
        try:
            failed = download_roman_data(
                program, download_dir,
                filters=list(filters) if filters else None,
                targets=list(targets) if targets else None,
                radius_arcmin=radius_arcmin, dry_run=dry_run, token=token,
                workers=processes, skycell_version=int(skycell_version),
            )
        except (requests.RequestException, RuntimeError) as e:
            raise click.ClickException(f"Roman download failed: {e}")
        except KeyboardInterrupt:
            click.echo("\n\nInterrupted. Re-run to resume (existing files "
                       "will be skipped).")
            sys.exit(130)
        if failed:
            sys.exit(1)
        return

    try:
        download_jwst_data(
            program_id=program,
            instrument=instrument_upper,
            exp_type=exp_types,
            download_dir=download_dir,
            dry_run=dry_run,
            obs_ids=list(obs_ids) if obs_ids else None,
            filters=list(filters) if filters else None,
            targets=list(targets) if targets else None,
            radius=radius,
            radius_units=radius_units_full if targets else None,
            token=token,
            workers=processes,
            backend=backend.lower(),
            msa_only=msa_only,
        )
    except requests.HTTPError as e:
        msg = f"MAST API error: {e}"
        if targets:
            msg += (
                "\n\nHint: --target must be a resolvable object name (e.g. "
                '"M1") or a "RA Dec" pair in decimal degrees separated by a '
                'space (e.g. --target "215.0 52.9"). A comma-separated pair '
                "is rejected by MAST's resolver."
            )
        raise click.ClickException(msg)
    except MastTransientError as e:
        # Transient MAST /list_products failures (batches that never stopped
        # timing out, or an empty 200 for filesets that exist) carry their own
        # re-run hint — show it cleanly, not as a traceback. Deliberately not
        # a bare `except RuntimeError`: every other RuntimeError raised
        # anywhere under download_jwst_data is a real bug and keeps its
        # traceback.
        raise click.ClickException(str(e))
    except MastQueryError as e:
        raise click.ClickException(str(e))
    except KeyboardInterrupt:
        click.echo("\n\nInterrupted. Re-run to resume (existing files will be skipped).")
        sys.exit(130)


if __name__ == '__main__':
    main()

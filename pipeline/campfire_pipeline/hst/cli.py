"""
HST imaging CLI, one command group per instrument.

    cfpipe acswfc discover   # what the archive holds on the field
    cfpipe acswfc download   # fetch the raw files the field selects
    cfpipe acswfc expmap     # exposure maps + field layout
    cfpipe acswfc process    # per-exposure phase (calibrate -> crreject -> [persist] -> bkg -> trails -> preview)
    cfpipe acswfc align      # each visit fitted to the field's reference catalog
    cfpipe acswfc combine    # ensemble phase (apply_mask -> outlier -> resample), on the field's tiles
    cfpipe acswfc run --all  # process, align and combine
    cfpipe acswfc <step>     # any individual step
    cfpipe acswfc status     # per-exposure CFP_* completion table
    cfpipe wfc3ir ...        # the same for WFC3/IR
"""

from campfire_pipeline import _thread_caps  # noqa: F401  (must precede numpy/matplotlib)

import os
import types

import click

from campfire_pipeline.common import cfp as cfp_mod
from campfire_pipeline.common.cli import VariadicOption
from campfire_pipeline.common.io import log
from campfire_pipeline.config import load_config, setup_environment
from campfire_pipeline.hst import archive, orchestrate
from campfire_pipeline.hst.field import FIELD_CLASSES
from campfire_pipeline.hst.instrument import INSTRUMENTS
from campfire_pipeline.imaging.instrument import ALIGN_CARD
from campfire_pipeline.imaging.cli import add_commands, common_options

_LABELS = {'calibrate': 'cal', 'crreject': 'cr', 'persist': 'pers', 'bkg': 'bkg', 'trails': 'trl', 'preview': 'prev', 'align': 'algn'}


def _group(token):
    instrument = INSTRUMENTS[token]

    def _setup(config_path, field_name):
        config = load_config(config_path)
        setup_environment(config)
        try:
            field_obj = FIELD_CLASSES[token].load(field_name)
        except FileNotFoundError as e:
            raise click.ClickException(
                f"{e}\n\nHST reductions need a fields.toml at "
                f"$CAMPFIRE_ROOT/config/fields.toml with a [<field>.{token}] "
                f"table.")
        except ValueError as e:
            raise click.ClickException(str(e))
        field_obj.setup_workspace()
        return config, field_obj

    def _filters(filters, field_obj):
        return list(filters) if filters else list(field_obj.filters)

    ns = types.SimpleNamespace(
        __name__=__name__, _setup=_setup, _filters=_filters,
        download_field=archive.download_field,
        run_process=orchestrate.run_process, run_align=orchestrate.run_align,
        run_combine=orchestrate.run_combine,
        run_combine_shard=orchestrate.run_combine_shard,
        run_step=orchestrate.run_step)

    @click.group(name=token)
    @click.version_option(package_name='campfire-pipeline')
    def main():
        pass
    main.help = (f"CAMPFIRE {instrument.name} imaging reduction pipeline "
                 f"(HST).")

    add_commands(main, ns, steps=[s.name for s in instrument.steps],
                 commands=('process', 'align', 'combine', 'run'),
                 instrument=instrument,
                 help={'process': "Run the process phase (calibrate -> crreject -> persist (WFC3/IR) -> bkg -> trails -> preview)."})

    @main.command()
    @common_options
    @click.option('--filters', multiple=True, default=None, cls=VariadicOption,
                  help='Filters to map (default: all from field).')
    @click.option('--pixel-scale', type=float, default=0.5, show_default=True,
                  help='Output pixel scale in arcsec/pix.')
    @click.option('--padding', type=float, default=30.0, show_default=True,
                  help='Sky padding around the union footprint, arcsec.')
    @click.option('--processes', '-p', default=1, type=int, show_default=True,
                  help='Per-filter parallelism (one filter per worker).')
    @click.option('--overwrite', is_flag=True,
                  help='Rebuild even if the expmap FITS already exists '
                       '(plots + layout are always re-rendered).')
    def expmap(config, field, filters, pixel_scale, padding, processes,
               overwrite):
        """Build per-filter exposure maps (FITS + light PDF + depth image for the web), the
        field layout plot + coverage JSON, and footprint regions, from the
        calibrated exposures."""
        _, field_obj = _setup(config, field)
        from campfire_pipeline.imaging.expmap import run_expmap
        run_expmap(field_obj, filters=_filters(filters, field_obj),
                   stage='canonical', pixel_scale=pixel_scale,
                   padding=padding, n_processes=processes,
                   overwrite=overwrite)

    @main.command()
    @common_options
    @click.option('--filters', multiple=True, default=None, cls=VariadicOption,
                  help='Filters to check (default: all from field).')
    def status(config, field, filters):
        """Show CFP_* completion status for each canonical exposure."""
        _, field_obj = _setup(config, field)
        cols = [(n, k) for n, k in instrument.process_cards + [ALIGN_CARD]
                if k is not None]
        for filt in _filters(filters, field_obj):
            exposures = sorted(field_obj.get_exposure_files(filt))
            if not exposures:
                log(f'{filt}: no canonical exposure files in '
                    f'{field_obj.filter_dir(filt)}')
                continue
            rows = {os.path.basename(f).removesuffix('.fits'):
                    cfp_mod.get_steps(f, keyset=cfp_mod.HST) for f in exposures}
            width = max(len(r) for r in rows) + 2
            log('')
            log(f'Field: {field_obj.name}  |  Filter: {filt}  |  '
                f'{len(rows)} detector files')
            log('  Legend: + = done, . = not yet')
            log(' ' * width + ''.join(_LABELS[n].ljust(5) for n, _ in cols))
            for root, steps in rows.items():
                log(root.ljust(width) + ''.join(
                    ('+' if key in steps else '.').ljust(5) for _, key in cols))
    return main


acswfc = _group('acswfc')
wfc3ir = _group('wfc3ir')

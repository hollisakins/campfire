"""Tests for the runtime ``--tiles`` selection on the resample step.

Tile selection migrated from a ``[nircam.resample].tile`` config key to a CLI
flag (``--tiles``), since it is a runtime parameter, not a config parameter.
The flag scopes the resample step only; it is exposed on ``resample``,
``combine``, ``run``, and ``check``, and is absent from the exposure-level
per-step commands.
"""

import tempfile
import types

import pytest
from click.testing import CliRunner

from campfire_pipeline.nircam import cli as nircam_cli
import campfire_pipeline.imaging.steps.resample as resample_mod


# ---------------------------------------------------------------------------
# CLI wiring
# ---------------------------------------------------------------------------

def _help(runner, command):
    return runner.invoke(nircam_cli.main, [command, '--help']).output


def test_resample_registered_exactly_once():
    assert list(nircam_cli.main.commands.keys()).count('resample') == 1


@pytest.mark.parametrize('command', ['resample', 'combine', 'run',
                                     'outlier', 'apply_mask'])
def test_tiles_flag_present(command):
    # the combine and each of its steps scope to tiles (imaging/cli.py)
    assert '--tiles' in _help(CliRunner(), command)


@pytest.mark.parametrize('command', ['process', 'bkg', 'detector1'])
def test_tiles_flag_absent_on_the_process_phase(command):
    # its steps work on the whole selection
    assert 'tiles' not in [
        p.name for p in nircam_cli.main.commands[command].params]


def test_tiles_flag_absent_on_align():
    # an exposure has one WCS and a visit can straddle tiles
    assert 'tiles' not in [p.name for p in nircam_cli.main.commands['align'].params]


def test_a_single_step_command_passes_its_tiles_to_the_step(monkeypatch):
    seen = {}
    field = type('F', (), {'filters': ['f200w'],
                           'resolve_tiles': lambda self, t: t})()
    monkeypatch.setattr(nircam_cli, '_setup', lambda c, f: ({}, field))
    monkeypatch.setattr(nircam_cli, 'run_step',
                        lambda step, *a, **k: seen.update(step=step, **k))
    result = CliRunner().invoke(nircam_cli.main, [
        'outlier', '--field', 'x', '--tiles', 'A1'])
    assert result.exit_code == 0, result.output
    assert seen['step'] == 'outlier' and seen['tiles'] == ['A1']
    assert seen['filters'] == ['f200w'] and seen['epoch'] is None


# ---------------------------------------------------------------------------
# resample_step tile resolution
# ---------------------------------------------------------------------------

def _visited_tiles(tiles_arg, monkeypatch):
    """Return the tiles ``resample_step`` iterates for a given ``tiles`` arg.

    Overlap selection is stubbed to return no files, so each tile logs its
    header line and short-circuits before any WCS/drizzle work.
    """
    captured = []
    monkeypatch.setattr(resample_mod, 'select_overlapping_files',
                        lambda files, poly: [])
    monkeypatch.setattr(resample_mod, 'log', captured.append)

    field = types.SimpleNamespace(
        name='cosmos',
        tiles={'A1': None, 'A2': None, 'B3': None},
        tile_pixel_scale=lambda tile: None,
        filter_dir=lambda f, work=False: tempfile.gettempdir(),
        get_tile_corners=lambda t: [(0, 0), (0, 1), (1, 1), (1, 0)],
    )
    resample_mod.resample_step(
        'f444w', ['exp1.fits'], field, {'pixel_scale': '30mas'},
        'v1.2.3', overwrite=False, tiles=tiles_arg,
    )
    return [m.split(',')[0].removeprefix('resample: tile ')
            for m in captured if m.startswith('resample: tile ')]


def test_tiles_none_resamples_all(monkeypatch):
    assert _visited_tiles(None, monkeypatch) == ['A1', 'A2', 'B3']


def test_tiles_subset(monkeypatch):
    assert _visited_tiles(['A1', 'B3'], monkeypatch) == ['A1', 'B3']


def test_tiles_string_is_normalized(monkeypatch):
    assert _visited_tiles('A2', monkeypatch) == ['A2']

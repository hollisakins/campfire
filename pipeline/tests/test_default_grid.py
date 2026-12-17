"""Which tiles a run builds when none are named: the default grid's, or with
``--grid`` another grid's (``tilingrecord.grid_tiles``)."""

import textwrap

import pytest
from click.testing import CliRunner

import campfire_pipeline.imaging.steps.resample as resample_mod
from campfire_pipeline.imaging import tilingrecord
from campfire_pipeline.nircam import cli as nircam_cli
from campfire_pipeline.nircam.field import Field

_FIELDS = '''
config_version = 2

[cosmos.tiling]
default = "cw"

[cosmos.tiling.cw]
tangent_point = [150.1, 2.1]
rotation = 20

[cosmos.tiling.cw.tiles.A1.30mas]
crpix = [1000.5, 1000.5]
naxis = [2000, 2000]

[cosmos.tiling.cw.tiles.A2.30mas]
crpix = [-800.5, 1000.5]
naxis = [2000, 2000]

[cosmos.tiling.primer]
tangent_point = [150.125, 2.333]

[cosmos.tiling.primer.30mas]
crpix = [9000.5, 7000.5]
naxis = [18000, 14000]

[cosmos.tiling.cos]
scheme = 1
tangent_point = [150.1163, 2.201]
pixel_scale = "30mas"
naxis = [20000, 20000]
overlap = 400

[cosmos.tiling.cells]
skymap = "roman"
region = "149p03"

[cosmos.nircam]
filters = ["f444w"]
files = ["jw01727*"]
'''


def _load(tmp_path, default='cw'):
    path = tmp_path / 'fields.toml'
    path.write_text(textwrap.dedent(_FIELDS).replace(
        'default = "cw"', f'default = "{default}"'))
    f = Field.load('cosmos', fields_file=str(path))
    f.campfire_root = str(tmp_path / 'root')
    return f


# --- the tile set ---------------------------------------------------------------

def test_a_grids_tiles_are_the_ones_it_declares(tmp_path):
    f = _load(tmp_path)
    assert f.grid_tiles() == ['A1', 'A2'] == f.fiducial_tile_set()
    assert f.grid_tiles('primer') == ['primer']
    assert f.grid_tiles('cells') == []
    with pytest.raises(ValueError, match="has no grid 'nope'. Its grids: cw"):
        f.grid_tiles('nope')


def test_a_rule_grids_tiles_are_the_ones_built_before(tmp_path, monkeypatch):
    f = _load(tmp_path, default='cos')
    assert f.grid_tiles() == [] == f.fiducial_tile_set()
    tilingrecord.check(f, ['cosx50y50', 'cosx51y50', 'A1'])
    assert f.grid_tiles() == ['cosx50y50', 'cosx51y50']
    assert f.fiducial_tile_set() == ['cosx50y50', 'cosx51y50']
    assert f.grid_tiles('cw') == ['A1', 'A2']
    # without a workspace the record is read from $CAMPFIRE_ROOT
    f.campfire_root = None
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path / 'elsewhere'))
    assert f.grid_tiles() == []
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path / 'root'))
    assert f.grid_tiles() == ['cosx50y50', 'cosx51y50']


# --- resample -------------------------------------------------------------------

def _visited(field, tiles, monkeypatch, tmp_path):
    said = []
    monkeypatch.setattr(resample_mod, 'select_overlapping_files',
                        lambda files, poly: [])
    monkeypatch.setattr(resample_mod, 'log', said.append)
    monkeypatch.setattr(field, 'filter_dir',
                        lambda f, work=False: str(tmp_path), raising=False)
    resample_mod.resample_step('f444w', ['exp1.fits'], field,
                               {'pixel_scale': '30mas'}, 'v1.2.3',
                               overwrite=False, tiles=tiles)
    return [m.split(',')[0].removeprefix('resample: tile ')
            for m in said if m.startswith('resample: tile ')]


def test_resample_builds_the_default_grid_when_no_tile_is_named(
        tmp_path, monkeypatch):
    f = _load(tmp_path)
    assert _visited(f, None, monkeypatch, tmp_path) == ['A1', 'A2']
    assert _visited(f, ['primer'], monkeypatch, tmp_path) == ['primer']


def test_resample_on_a_rule_grid_needs_tiles_named_once(tmp_path, monkeypatch):
    f = _load(tmp_path, default='cos')
    with pytest.raises(ValueError, match='name the\n?\\s*tiles to build '
                                         r'with --tiles \(e.g. cosx50y50'):
        _visited(f, None, monkeypatch, tmp_path)
    assert _visited(f, ['cosx50y50'], monkeypatch, tmp_path) == ['cosx50y50']
    # a tile with no exposures is not recorded as built
    assert tilingrecord.recorded_tiles(f, 'cos') == []
    # built once, it is the default grid's tile set
    tilingrecord.check(f, ['cosx50y50'])
    assert _visited(f, None, monkeypatch, tmp_path) == ['cosx50y50']


# --- the command line -----------------------------------------------------------

def _invoke(tmp_path, monkeypatch, args, default='cw'):
    seen = {}
    f = _load(tmp_path, default)
    monkeypatch.setattr(nircam_cli, '_setup', lambda c, name: ({}, f))
    monkeypatch.setattr(nircam_cli, 'run_combine',
                        lambda field, cfg, **k: seen.update(k))
    monkeypatch.setattr(nircam_cli, 'run_step',
                        lambda step, field, cfg, **k: seen.update(k))
    result = CliRunner().invoke(nircam_cli.main, args)
    return result, seen, f


@pytest.mark.parametrize('command', [['combine'], ['run', '--combine'],
                                     ['resample']])
def test_grid_names_another_grids_tiles(tmp_path, monkeypatch, command):
    result, seen, _ = _invoke(tmp_path, monkeypatch, [
        *command, '--field', 'cosmos', '--grid', 'primer'])
    assert result.exit_code == 0, result.output
    assert seen['tiles'] == ['primer']


def test_no_grid_and_no_tiles_leaves_the_choice_to_the_step(
        tmp_path, monkeypatch):
    result, seen, _ = _invoke(tmp_path, monkeypatch,
                              ['combine', '--field', 'cosmos'])
    assert result.exit_code == 0, result.output
    assert seen['tiles'] is None


def test_grid_and_tiles_are_not_given_together(tmp_path, monkeypatch):
    result, _, _ = _invoke(tmp_path, monkeypatch, [
        'combine', '--field', 'cosmos', '--grid', 'primer', '--tiles', 'A1'])
    assert result.exit_code == 2
    assert 'both choose the tiles' in result.output


@pytest.mark.parametrize('grid, message', [
    ('cos', 'none of its tiles has been built or is touched'),
    ('cells', 'name the cells to build with --tiles'),
    ('nope', "has no grid 'nope'"),
])
def test_a_grid_with_nothing_to_build_says_what_to_name(
        tmp_path, monkeypatch, grid, message):
    result, _, _ = _invoke(tmp_path, monkeypatch, [
        'combine', '--field', 'cosmos', '--grid', grid])
    assert result.exit_code == 2
    assert message in ' '.join(result.output.split())


def test_grid_is_an_option_of_the_commands_that_build_mosaics():
    def has(command):
        return 'grid' in [p.name for p in
                          nircam_cli.main.commands[command].params]
    assert has('combine') and has('run') and has('resample')
    assert not has('process') and not has('outlier') and not has('align')

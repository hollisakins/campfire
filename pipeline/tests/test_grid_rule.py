"""A grid by rule (``imaging/gridrule.py``), the one-tile grid, and the
whole-pixel check of a grid by list. Config parsing and tile geometry only."""

import textwrap

import numpy as np
import pytest

from campfire_pipeline.imaging import gridrule
from campfire_pipeline.imaging.grid import TileGrid
from campfire_pipeline.nircam.field import Field

_NIRCAM = '''
[cosmos.nircam]
filters = ["f200w", "f444w"]
files = ["jw01727*"]
'''

_RULE = '''
config_version = 2

[cosmos.tiling]
default = "cos"

[cosmos.tiling.cos]
scheme = 1
tangent_point = [150.1, 2.2]
pixel_scale = "30mas"
naxis = [20000, 16000]
overlap = 400

[cosmos.tiling.cw]
tangent_point = [150.1, 2.1]
rotation = 20

[cosmos.tiling.cw.tiles.A1.30mas]
crpix = [1000, 1000]
naxis = [2000, 2000]
''' + _NIRCAM


def _load(tmp_path, body, name='cosmos'):
    path = tmp_path / 'fields.toml'
    path.write_text(textwrap.dedent(body))
    return Field.load(name, fields_file=str(path))


def _grid(field, tile, pixel_scale):
    crpix, crval, shape, rotation = field.get_tile_wcs(tile, pixel_scale)
    return TileGrid(crval=tuple(crval), crpix=tuple(crpix),
                    shape=tuple(shape), rotation=rotation,
                    pixel_scale=int(pixel_scale[:-3]) / 1000)


def _rule_body(**changes):
    body = _RULE
    for key, value in changes.items():
        old = next(line for line in _RULE.splitlines()
                   if line.startswith(f'{key} ='))
        body = body.replace(old, f'{key} = {value}' if value is not None
                            else '')
    return body


# --- the rule -------------------------------------------------------------------

def test_the_central_tile_is_centered_on_the_tangent_point(tmp_path):
    f = _load(tmp_path, _RULE)
    crpix, crval, shape, rotation = f.get_tile_wcs('cosx50y50', '30mas')
    assert crval == [150.1, 2.2] and rotation == 0
    assert shape == [20000, 16000]
    # 0-indexed: the tangent point is the corner shared by the four central
    # pixels
    assert crpix == [9999.5, 7999.5]


def test_a_tile_is_one_step_from_its_neighbor(tmp_path):
    f = _load(tmp_path, _RULE)
    here = f.get_tile_wcs('cosx50y50', '30mas')[0]
    east = f.get_tile_wcs('cosx51y50', '30mas')[0]
    south = f.get_tile_wcs('cosx50y48', '30mas')[0]
    assert [h - e for h, e in zip(here, east)] == [19600, 0]
    assert [h - s for h, s in zip(here, south)] == [0, -2 * 15600]


def test_neighbors_are_windows_of_one_pixel_grid(tmp_path):
    f = _load(tmp_path, _RULE)
    for scale, step in (('30mas', 19600), ('60mas', 9800), ('120mas', 4900)):
        a, b = _grid(f, 'cosx50y50', scale), _grid(f, 'cosx51y50', scale)
        ra, dec = b.pixel_to_world(np.array([0.0, 37.0]), np.array([0.0, 5.0]))
        x, y = a.world_to_pixel(ra, dec)
        np.testing.assert_allclose(x, [step, step + 37], atol=1e-6)
        np.testing.assert_allclose(y, [0, 5], atol=1e-6)


def test_a_coarser_tile_is_an_exact_binning(tmp_path):
    f = _load(tmp_path, _RULE)
    fine = _grid(f, 'cosx52y47', '30mas')
    for scale, n in (('60mas', 2), ('120mas', 4)):
        coarse = _grid(f, 'cosx52y47', scale)
        assert coarse.shape == (20000 // n, 16000 // n)
        # the outer corner of a coarse pixel is the outer corner of an
        # n x n block of fine pixels
        ra, dec = coarse.pixel_to_world(np.array([-0.5, 9.5]),
                                        np.array([-0.5, 3.5]))
        x, y = fine.world_to_pixel(ra, dec)
        np.testing.assert_allclose(x, [-0.5, 10 * n - 0.5], atol=1e-6)
        np.testing.assert_allclose(y, [-0.5, 4 * n - 0.5], atol=1e-6)


def test_a_scale_that_does_not_give_whole_pixels_is_refused(tmp_path):
    f = _load(tmp_path, _RULE)
    f.get_tile_wcs('cosx50y50', '20mas')          # 3 pixels for every 2
    with pytest.raises(ValueError, match='no whole-pixel tiles at 55mas'):
        f.get_tile_wcs('cosx50y50', '55mas')
    with pytest.raises(ValueError, match='no whole-pixel tiles at 45mas'):
        f.get_tile_wcs('cosx50y50', '45mas')


@pytest.mark.parametrize('changes, message', [
    ({'naxis': '[20004, 16000]'}, 'do not nest'),
    ({'overlap': '402'}, 'do not nest'),
    ({'overlap': '20000'}, 'smaller than it'),
    ({'scheme': '2'}, 'knows scheme'),
    ({'pixel_scale': '0.03'}, "must look like 'NNmas'"),
    ({'naxis': '[20000.5, 16000.5]'}, 'whole numbers'),
    ({'overlap': None}, r"needs \['overlap'\]"),
])
def test_a_rule_that_cannot_be_used_is_refused(tmp_path, changes, message):
    with pytest.raises(ValueError, match=message):
        _load(tmp_path, _rule_body(**changes))


def test_a_rule_grid_has_a_plain_name_and_no_tiles_of_its_own(tmp_path):
    with pytest.raises(ValueError, match='letters and digits'):
        _load(tmp_path, _RULE.replace('tiling.cos]', 'tiling.new_cos]')
              .replace('"cos"', '"new_cos"'))
    with pytest.raises(ValueError, match='names its own tiles'):
        _load(tmp_path, _RULE.replace(
            'overlap = 400', 'overlap = 400\n'
            '[cosmos.tiling.cos.tiles.deep.30mas]\n'
            'crpix = [1, 1]\nnaxis = [8, 8]'))


def test_rule_keys_without_a_scheme_say_what_is_missing(tmp_path):
    with pytest.raises(ValueError, match='says `scheme = 1`'):
        _load(tmp_path, _rule_body(scheme=None))


# --- names ----------------------------------------------------------------------

def test_a_rule_tile_exists_when_named(tmp_path):
    f = _load(tmp_path, _RULE)
    assert list(f.tiles) == ['A1']
    assert f.grids['cos']['kind'] == 'rule' and f.grids['cos']['tiles'] == []
    assert f.fiducial_tile_set() == []
    assert f.grid_of('cosx49y51') == 'cos' and f.grid_of('A1') == 'cw'
    assert f.grid_of('cosx49') is None
    assert f.tile_pixel_scale('cosx49y51') is None


def test_tiles_resolve_by_name_and_range(tmp_path):
    f = _load(tmp_path, _RULE)
    assert f.resolve_tiles(['A1', 'cosx50y50', 'cosx49-50y50-51']) == [
        'A1', 'cosx50y50', 'cosx49y50', 'cosx49y51', 'cosx50y51']
    with pytest.raises(ValueError, match='low to high'):
        f.resolve_tiles(['cosx51-49y50'])
    with pytest.raises(ValueError, match=r"a tile of grid 'cos' \(e.g. "
                                         "cosx50y50"):
        f.resolve_tiles(['cosx5y5'])
    with pytest.raises(ValueError, match="a tile of grid 'cos'"):
        f.get_tile_wcs('nope')


def test_a_declared_tile_cannot_take_a_rule_tiles_name(tmp_path):
    with pytest.raises(ValueError, match="the rule of grid 'cos'"):
        _load(tmp_path, _RULE.replace('tiles.A1.30mas', 'tiles.cosx50y50.30mas'))


def test_the_rule_is_what_the_module_says():
    rule = gridrule.parse('f', 'g', {
        'scheme': 1, 'tangent_point': [10, 20], 'pixel_scale': '30mas',
        'naxis': 8000, 'overlap': [0, 800]})
    assert rule.naxis == (8000, 8000) and rule.step == (8000, 7200)
    assert rule.central_tile == 'gx50y50' and rule.rotation == 0
    assert rule.crpix(50, 50) == [4000.5, 4000.5]
    assert rule.crpix(53, 49) == [4000.5 - 3 * 8000, 4000.5 + 7200]
    assert rule.index('gx03y99') == (3, 99)
    assert rule.index('gx03-04y99') is None and rule.index('hx03y99') is None
    assert rule.tile('gx50y50') == {
        'tangent_point': [10, 20], 'rotation': 0,
        '30mas': {'crpix': [4000.5, 4000.5], 'naxis': [8000, 8000]}}
    assert rule.check_scale('60mas') is None
    assert 'half a tile' in rule.check_scale('70mas')


# --- a grid of one tile ---------------------------------------------------------

_SINGLE = '''
config_version = 2

[cosmos.tiling]
default = "primer"

[cosmos.tiling.primer]
tangent_point = [150.125, 2.333]
rotation = -20

[cosmos.tiling.primer.30mas]
crpix = [9000.5, 7000.5]
naxis = [18000, 14000]
''' + _NIRCAM


def test_a_grid_of_one_tile_gives_its_numbers_directly(tmp_path):
    f = _load(tmp_path, _SINGLE)
    assert list(f.tiles) == ['primer'] and f.grid_of('primer') == 'primer'
    assert f.grids['primer']['kind'] == 'single'
    assert f.fiducial_tile_set() == ['primer']
    crpix, crval, shape, rotation = f.get_tile_wcs('primer', '60mas')
    assert crval == [150.125, 2.333] and rotation == -20
    assert shape == [9000, 7000] and crpix == [4499.5, 3499.5]


def test_a_grid_of_one_tile_does_not_also_list_tiles(tmp_path):
    with pytest.raises(ValueError, match='also lists `tiles`'):
        _load(tmp_path, _SINGLE + '''
            [cosmos.tiling.primer.tiles.other.30mas]
            crpix = [1, 1]
            naxis = [8, 8]
            ''')
    with pytest.raises(ValueError, match='needs `crpix` and `naxis`'):
        _load(tmp_path, _SINGLE.replace('naxis = [18000, 14000]', ''))


# --- a grid by list on whole pixels ---------------------------------------------

_LIST = '''
config_version = 2

[cosmos.tiling.cw]
tangent_point = [150.1, 2.1]
rotation = 20

[cosmos.tiling.cw.tiles.A1.30mas]
crpix = [1000, 1000]
naxis = [2000, 2000]

[cosmos.tiling.cw.tiles.A2.30mas]
crpix = [-800, 1000]
naxis = [2000, 2000]

[cosmos.tiling.cw.tiles.A3.30mas]
crpix = [-2601, 1001]
naxis = [2000, 2000]
''' + _NIRCAM


def test_tiles_an_odd_offset_apart_are_off_grid_at_the_coarser_scale(tmp_path):
    f = _load(tmp_path, _LIST)
    assert f.off_grid_tiles('cw', '30mas') == {}
    assert f.off_grid_tiles('cw', '60mas') == {'A3': (-0.5, -0.5)}


def test_the_resample_says_so_once(tmp_path, monkeypatch):
    from campfire_pipeline.imaging.steps import resample
    said = []
    monkeypatch.setattr(resample, 'log', said.append)
    monkeypatch.setattr(resample, '_OFF_GRID_WARNED', set())
    f = _load(tmp_path, _LIST)
    resample._warn_off_grid(f, ['A1', 'A2'], '30mas')
    assert said == []
    resample._warn_off_grid(f, ['A1'], '60mas')
    assert any("grid 'cw' of field 'cosmos' is not one pixel grid at 60mas"
               in line for line in said)
    assert any('A3 (-0.50, -0.50)' in line for line in said)
    n = len(said)
    resample._warn_off_grid(f, ['A2'], '60mas')
    assert len(said) == n

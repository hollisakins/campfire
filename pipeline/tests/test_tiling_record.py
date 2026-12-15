"""The resolved tiling record, ``tiling.toml`` (``imaging/tilingrecord.py``):
what it holds, and when a difference stops a run."""

import os
import textwrap

import pytest
import toml

from campfire_pipeline.imaging import gridrule, tilingrecord
from campfire_pipeline.nircam.field import Field

_FIELDS = '''
config_version = 2

[cosmos.tiling]
default = "cos"

[cosmos.tiling.cos]
scheme = 1
tangent_point = [150.1163, 2.201]
pixel_scale = "30mas"
naxis = [20000, 20000]
overlap = 400

[cosmos.tiling.cw]
tangent_point = [150.1, 2.1]
rotation = 20

[cosmos.tiling.cw.tiles.A1.30mas]
crpix = [1000.5, 1000.5]
naxis = [2000, 2000]

[cosmos.tiling.cw.tiles.A2.30mas]
crpix = [-800.5, 1000.5]
naxis = [2000, 2000]

[cosmos.nircam]
filters = ["f444w"]
files = ["jw01727*"]

[nep.tiling.cells]
skymap = "roman"
region = "261p72"

[nep.nircam]
filters = ["f444w"]
files = ["jw01727*"]
'''


def _load(tmp_path, body=_FIELDS, name='cosmos'):
    path = tmp_path / 'fields.toml'
    path.write_text(textwrap.dedent(body))
    f = Field.load(name, fields_file=str(path))
    f.campfire_root = str(tmp_path / 'root')
    return f


def _record(f):
    return toml.load(tilingrecord.path(f))


def test_the_record_holds_each_grid_and_the_tiles_built(tmp_path):
    f = _load(tmp_path)
    assert tilingrecord.path(f) == str(
        tmp_path / 'root' / 'reference' / 'fields' / 'cosmos' / 'tiling.toml')
    assert not os.path.exists(tilingrecord.path(f))
    tilingrecord.check(f, ['cosx50y50', 'A1'])
    r = _record(f)
    assert r['version'] == 1 and r['default'] == 'cos'
    cos = r['grids']['cos']
    assert {k: v for k, v in cos.items() if k != 'tiles'} == {
        'kind': 'rule', 'scheme': 1, 'tangent_point': [150.1163, 2.201],
        'rotation': 0, 'pixel_scale': '30mas', 'naxis': [20000, 20000],
        'overlap': [400, 400], 'step': [19600, 19600],
        'central_tile': 'cosx50y50'}
    assert cos['tiles'] == {'cosx50y50': {'30mas': {
        'crpix': [10000.5, 10000.5], 'naxis': [20000, 20000]}}}
    cw = r['grids']['cw']
    assert cw['kind'] == 'list' and cw['rotation'] == 20
    assert list(cw['tiles']) == ['A1']
    assert open(tilingrecord.path(f)).readline().startswith('# ')


def test_a_tile_is_added_when_first_built_and_the_file_left_alone_after(tmp_path):
    f = _load(tmp_path)
    tilingrecord.check(f, ['cosx50y50'])
    tilingrecord.check(f, ['cosx51y50', 'cosx50y50'])
    assert tilingrecord.recorded_tiles(f, 'cos') == ['cosx50y50', 'cosx51y50']
    assert tilingrecord.recorded_tiles(f, 'cw') == []
    before = os.stat(tilingrecord.path(f)).st_mtime_ns
    tilingrecord.check(_load(tmp_path), ['cosx51y50', 'cosx50y50'])
    assert os.stat(tilingrecord.path(f)).st_mtime_ns == before
    assert not [n for n in os.listdir(os.path.dirname(tilingrecord.path(f)))
                if n.endswith('.tmp')]


def test_a_changed_rule_grid_stops_the_run(tmp_path):
    f = _load(tmp_path)
    tilingrecord.check(f, ['cosx50y50'])
    before = open(tilingrecord.path(f)).read()
    moved = _load(tmp_path, _FIELDS.replace('overlap = 400', 'overlap = 800'))
    with pytest.raises(tilingrecord.TilingChanged) as e:
        tilingrecord.check(moved, ['cosx51y50'])
    assert "grid 'cos' is not the grid its mosaics were built on" in str(e.value)
    assert 'overlap: [400, 400] recorded, [800, 800] now' in str(e.value)
    assert 'delete [grids.cos]' in str(e.value)
    assert open(tilingrecord.path(f)).read() == before
    # the other grids are not held up
    tilingrecord.check(moved, ['A1'])


def test_a_rule_that_places_a_tile_elsewhere_stops_the_run(tmp_path, monkeypatch):
    f = _load(tmp_path)
    tilingrecord.check(f, ['cosx51y50'])
    monkeypatch.setattr(gridrule.GridRule, 'crpix',
                        lambda self, ix, iy: [1.5, 1.5])
    with pytest.raises(tilingrecord.TilingChanged,
                       match="tile 'cosx51y50' of grid 'cos' no longer "
                             "resolves"):
        tilingrecord.check(f, ['cosx51y50'])


def test_a_grid_by_list_follows_fields_toml_and_says_so(tmp_path, monkeypatch):
    said = []
    monkeypatch.setattr(tilingrecord, 'log', said.append)
    tilingrecord.check(_load(tmp_path), ['A1', 'A2'])
    edited = _load(tmp_path, _FIELDS.replace('naxis = [2000, 2000]',
                                             'naxis = [2400, 2000]', 1))
    tilingrecord.check(edited, ['A1', 'A2'])
    assert _record(edited)['grids']['cw']['tiles']['A1']['30mas']['naxis'] == [
        2400, 2000]
    assert len(said) == 1 and "tile 'A1' changed" in said[0]
    turned = _load(tmp_path, _FIELDS.replace('naxis = [2000, 2000]',
                                             'naxis = [2400, 2000]', 1)
                   .replace('rotation = 20', 'rotation = 25'))
    tilingrecord.check(turned, ['A2'])
    assert _record(turned)['grids']['cw']['rotation'] == 25
    assert "grid 'cw' changed" in said[-1]


def test_a_sky_cell_is_recorded_on_its_regions_grid(tmp_path):
    nep = _load(tmp_path, name='nep')
    tilingrecord.check(nep, ['261p72x68y60'])
    cells = _record(nep)['grids']['cells']
    assert cells['kind'] == 'skymap' and cells['region'] == '261p72'
    assert cells['version'] == 2 and list(cells['tiles']) == ['261p72x68y60']
    assert list(cells['tiles']['261p72x68y60']) == ['55mas']
    # a field with no grid on the region names the grid after it
    cosmos = _load(tmp_path)
    tilingrecord.check(cosmos, ['261p72x68y60'])
    assert _record(cosmos)['grids']['261p72']['kind'] == 'skymap'


def test_a_sky_map_that_moves_a_cell_stops_the_run(tmp_path, monkeypatch):
    from campfire_pipeline.imaging import skycells
    nep = _load(tmp_path, name='nep')
    tilingrecord.check(nep, ['261p72x68y60'])
    real = skycells.skycell_tile

    def moved(name):
        tile = real(name)
        tile['55mas']['crpix'] = [c + 100 for c in tile['55mas']['crpix']]
        return tile
    monkeypatch.setattr(skycells, 'skycell_tile', moved)
    with pytest.raises(tilingrecord.TilingChanged, match='no longer resolves'):
        tilingrecord.check(nep, ['261p72x68y60'])


def test_a_record_of_another_version_is_refused(tmp_path):
    f = _load(tmp_path)
    tilingrecord.check(f, ['A1'])
    p = tilingrecord.path(f)
    open(p, 'w').write(open(p).read().replace('version = 1', 'version = 9'))
    with pytest.raises(ValueError, match='reads version 1'):
        tilingrecord.check(f, ['A1'])


def test_a_field_with_no_grids_keeps_no_record(tmp_path):
    f = Field(name='bare', filters=['f444w'], files=['jw*'],
              tangent_point=(1.0, 2.0),
              tiles={'t': {'30mas': {'crpix': [1, 1], 'naxis': [8, 8]}}})
    f.campfire_root = str(tmp_path / 'root')
    tilingrecord.check(f, ['t'])
    assert not os.path.exists(tmp_path / 'root')


def test_a_field_without_a_workspace_keeps_no_record(tmp_path, monkeypatch):
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path / 'env'))
    f = _load(tmp_path)
    del f.campfire_root
    tilingrecord.check(f, ['A1'])
    assert not os.path.exists(tmp_path / 'env')

"""``fields.toml`` version 2 (``imaging/fieldsfile.py``): the version check, a
field's grids, and what a field object carries of them. Config parsing only."""

import textwrap

import pytest

from campfire_pipeline.imaging import fieldsfile
from campfire_pipeline.nircam.field import Field

_NIRCAM = '''
[cosmos.nircam]
filters = ["f200w", "f444w"]
files = ["jw01727*"]
'''

_TWO_GRIDS = '''
config_version = 2

[cosmos.tiling]
default = "cw"

[cosmos.tiling.cw]
tangent_point = [150.1, 2.1]
rotation = 20

[cosmos.tiling.cw.tiles.A1.30mas]
crpix = [1000, 1000]
naxis = [2000, 2000]

[cosmos.tiling.cw.tiles.B2.30mas]
crpix = [3000, 1000]
naxis = [2000, 2000]

[cosmos.tiling.primer]
tangent_point = [151.5, 2.9]

[cosmos.tiling.primer.tiles.primer.30mas]
crpix = [1000, 1000]
naxis = [2000, 2000]
''' + _NIRCAM


def _write(tmp_path, body):
    path = tmp_path / 'fields.toml'
    path.write_text(textwrap.dedent(body))
    return str(path)


def _load(tmp_path, body, name='cosmos'):
    return Field.load(name, fields_file=_write(tmp_path, body))


# --- the version ----------------------------------------------------------------

def test_a_version_1_file_is_refused_with_how_to_convert_it(tmp_path):
    ff = _write(tmp_path, '''
        [cosmos]
        filters = ["f444w"]
        files = ["jw01727*"]
        tangent_point = [150.0, 2.0]
    ''')
    with pytest.raises(fieldsfile.ConfigVersionError) as err:
        Field.load('cosmos', fields_file=ff)
    message = str(err.value)
    assert 'version 1' in message and 'reads version 2' in message
    assert 'config_version = 2' in message and '.tiling.' in message
    assert '[<field>.nircam]' in message


def test_a_newer_version_asks_for_a_newer_pipeline(tmp_path):
    ff = _write(tmp_path, 'config_version = 3\n' + _NIRCAM)
    with pytest.raises(fieldsfile.ConfigVersionError,
                       match='Update campfire-pipeline'):
        Field.load('cosmos', fields_file=ff)


def test_the_version_is_not_a_field(tmp_path):
    fields = fieldsfile.read(_write(tmp_path, _TWO_GRIDS))
    assert list(fields) == ['cosmos']
    with pytest.raises(ValueError, match='not field tables'):
        fieldsfile.read(_write(tmp_path, 'config_version = 2\nstray = 1\n'))


# --- grids -----------------------------------------------------------------------

def test_a_field_carries_its_grids_and_every_grids_tiles(tmp_path):
    f = _load(tmp_path, _TWO_GRIDS)
    assert f.default_grid == 'cw'
    assert list(f.grids) == ['cw', 'primer']
    assert f.grids['cw']['tiles'] == ['A1', 'B2']
    assert f.grids['cw']['rotation'] == 20 and f.grids['cw']['region'] is None
    assert list(f.tiles) == ['A1', 'B2', 'primer']
    assert f.grid_of('B2') == 'cw' and f.grid_of('primer') == 'primer'
    assert f.grid_of('nope') is None
    # the field's tangent point is its default grid's
    assert f.tangent_point == (150.1, 2.1)


def test_a_tile_is_on_its_grids_tangent_plane(tmp_path):
    f = _load(tmp_path, _TWO_GRIDS)
    _, crval, shape, rotation = f.get_tile_wcs('A1', '30mas')
    assert crval == [150.1, 2.1] and rotation == 20 and shape == [2000, 2000]
    _, crval, _, rotation = f.get_tile_wcs('primer', '30mas')
    assert crval == [151.5, 2.9] and rotation == 0


def test_the_composite_set_is_the_default_grids_tiles(tmp_path):
    f = _load(tmp_path, _TWO_GRIDS)
    assert f.fiducial_tile_set() == ['A1', 'B2']
    other = _load(tmp_path, _TWO_GRIDS.replace('default = "cw"',
                                               'default = "primer"'))
    assert other.fiducial_tile_set() == ['primer']
    assert other.tangent_point == (151.5, 2.9)


def test_one_grid_needs_no_default_and_may_have_no_tiles(tmp_path):
    f = _load(tmp_path, '''
        config_version = 2
        [cosmos.tiling.main]
        tangent_point = [150.0, 2.0]
    ''' + _NIRCAM)
    assert f.default_grid == 'main' and f.tiles == {}
    assert f.fiducial_tile_set() == []


def test_several_grids_need_a_default_that_is_one_of_them(tmp_path):
    with pytest.raises(ValueError, match='name the main one with `default`'):
        _load(tmp_path, _TWO_GRIDS.replace('default = "cw"\n', ''))
    with pytest.raises(ValueError, match="'nope' is not one of its grids"):
        _load(tmp_path, _TWO_GRIDS.replace('"cw"', '"nope"'))


def test_a_tile_name_is_unique_across_a_fields_grids(tmp_path):
    with pytest.raises(ValueError, match="'A1' is in both grid 'cw' and grid"):
        _load(tmp_path, _TWO_GRIDS.replace('primer.tiles.primer', 'primer.tiles.A1'))


def test_a_grid_is_one_tangent_plane(tmp_path):
    body = _TWO_GRIDS.replace(
        '[cosmos.tiling.cw.tiles.A1.30mas]',
        '[cosmos.tiling.cw.tiles.A1]\nrotation = 5\n'
        '[cosmos.tiling.cw.tiles.A1.30mas]')
    with pytest.raises(ValueError, match='a grid is one tangent plane'):
        _load(tmp_path, body)
    with pytest.raises(ValueError, match='needs a `tangent_point`'):
        _load(tmp_path, _TWO_GRIDS.replace('tangent_point = [151.5, 2.9]\n', ''))


def test_a_grid_on_the_roman_sky_map_takes_its_plane_from_the_region(tmp_path):
    from campfire_pipeline.imaging import skycells
    f = _load(tmp_path, '''
        config_version = 2
        [cosmos.tiling.cells]
        skymap = "roman"
        region = "149p03"
    ''' + _NIRCAM)
    assert f.region == '149p03' and f.tiles == {}
    assert f.tangent_point == tuple(skycells.region_tangent_point('149p03'))
    with pytest.raises(ValueError, match='fixes its geometry'):
        _load(tmp_path, '''
            config_version = 2
            [cosmos.tiling.cells]
            skymap = "roman"
            region = "149p03"
            rotation = 20
        ''' + _NIRCAM)
    with pytest.raises(ValueError, match='has a `region` but no `skymap`'):
        _load(tmp_path, '''
            config_version = 2
            [cosmos.tiling.cells]
            region = "149p03"
        ''' + _NIRCAM)


def test_a_field_has_one_region_and_its_other_grids_keep_their_planes(tmp_path):
    f = _load(tmp_path, _TWO_GRIDS + '''
[cosmos.tiling.cells]
skymap = "roman"
region = "149p03"
''')
    assert f.region == '149p03' and f.tangent_point == (150.1, 2.1)
    with pytest.raises(ValueError, match='one projection region'):
        _load(tmp_path, _TWO_GRIDS + '''
[cosmos.tiling.cells]
skymap = "roman"
region = "149p03"
[cosmos.tiling.more]
skymap = "roman"
region = "261p72"
''')


def test_a_field_needs_a_tiling_and_its_instruments_table(tmp_path):
    with pytest.raises(ValueError, match=r'needs a \[cosmos.tiling\] table'):
        _load(tmp_path, 'config_version = 2\n' + _NIRCAM)
    with pytest.raises(ValueError, match=r'no \[cosmos.nircam\] table'):
        _load(tmp_path, '''
            config_version = 2
            [cosmos.tiling.main]
            tangent_point = [150.0, 2.0]
        ''')


@pytest.mark.parametrize('leftover', [
    'filters = ["f444w"]', 'tangent_point = [1, 2]', 'fiducial_tiles = ["A1"]',
    'region = "149p03"', '[cosmos.align]\nenabled = true',
    '[cosmos.A1.30mas]\ncrpix = [1, 1]\nnaxis = [2, 2]'])
def test_a_version_1_key_left_in_the_field_table_is_named(tmp_path, leftover):
    head, tables = ((leftover, '') if not leftover.startswith('[')
                    else ('', leftover))
    body = ('config_version = 2\n[cosmos]\n' + head + '\n'
            '[cosmos.tiling.main]\ntangent_point = [150.0, 2.0]\n'
            + _NIRCAM + tables)
    with pytest.raises(ValueError, match=r'unknown key\(s\)'):
        _load(tmp_path, body)


def test_nircams_keys_are_read_from_its_table(tmp_path):
    f = _load(tmp_path, _TWO_GRIDS + '''
skip = ["jw01727001*"]
[cosmos.nircam.align]
reference = "ref.ecsv"
[cosmos.nircam.epochs.y1]
files = ["jw01727*"]
[cosmos.nircam.rgb.channels]
f444w = [1, 0, 0]
''')
    assert f.filters == ['f200w', 'f444w'] and f.skip == ['jw01727001*']
    assert f.step_overrides == {'align': {'reference': 'ref.ecsv'}}
    assert list(f.epochs) == ['y1']
    assert f.rgb == {'channels': {'f444w': [1, 0, 0]}}


_REGIONS_HEAD = ('config_version = 2\n[cosmos.tiling.main]\n'
                 'tangent_point = [150.0, 2.0]\n' + _NIRCAM)


def test_a_field_names_regions_as_circles_and_polygons(tmp_path):
    body = _REGIONS_HEAD + '''
[[cosmos.regions]]
name = "PRIMER"
center = [150.125, 2.333]
radius_arcmin = 6

[[cosmos.regions]]
name = "CANDELS"
polygon = [[150.06, 2.17], [150.20, 2.17], [150.20, 2.48]]
'''
    _load(tmp_path, body)                         # a field with regions loads
    fc = fieldsfile.read(tmp_path / 'fields.toml')['cosmos']
    assert fieldsfile.regions('cosmos', fc) == [
        {'name': 'PRIMER', 'center': [150.125, 2.333], 'radius_arcmin': 6.0},
        {'name': 'CANDELS',
         'polygon': [[150.06, 2.17], [150.20, 2.17], [150.20, 2.48]]}]
    assert fieldsfile.regions('cosmos', {}) == []


@pytest.mark.parametrize('region, message', [
    ('center = [150.0, 2.0]\nradius_arcmin = 1', 'needs a `name`'),
    ('name = "a"', 'one of the two'),
    ('name = "a"\ncenter = [150.0, 2.0]\nradius_arcmin = 1\n'
     'polygon = [[1, 1], [2, 1], [2, 2]]', 'one of the two'),
    ('name = "a"\ncenter = [150.0, 2.0]', 'positive number'),
    ('name = "a"\ncenter = [150.0, 95.0]\nradius_arcmin = 1', 'in degrees'),
    ('name = "a"\npolygon = [[1, 1], [2, 1]]', 'three or more'),
    ('name = "a"\ncenter = [150.0, 2.0]\nradius = 1', r'unknown key\(s\)'),
])
def test_a_malformed_region_is_refused_when_the_field_loads(tmp_path, region,
                                                            message):
    body = _REGIONS_HEAD + '\n[[cosmos.regions]]\n' + region + '\n'
    with pytest.raises(ValueError, match=message):
        _load(tmp_path, body)


def test_two_regions_of_a_field_cannot_share_a_name(tmp_path):
    one = '\n[[cosmos.regions]]\nname = "a"\ncenter = [150.0, 2.0]\nradius_arcmin = 1\n'
    with pytest.raises(ValueError, match='named twice'):
        _load(tmp_path, _REGIONS_HEAD + one + one)

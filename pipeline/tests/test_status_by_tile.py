"""``cfpipe status <field>``: a field's tiles across its instruments
(``imaging/tilestatus.py``)."""

import json
import os
import textwrap

import numpy as np
import pytest
from astropy.table import Table
from click.testing import CliRunner

from campfire_pipeline import cli as top_cli
from campfire_pipeline.imaging import tilestatus as status
from campfire_pipeline.miri.field import MiriField
from campfire_pipeline.nircam.field import Field

RA0, DEC0 = 150.1163, 2.201

_FIELDS = f'''
config_version = 2

[cosmos.tiling]
default = "cos"

[cosmos.tiling.cos]
scheme = 1
tangent_point = [{RA0}, {DEC0}]
pixel_scale = "30mas"
naxis = [20000, 20000]
overlap = 400

[cosmos.tiling.primer]
tangent_point = [{RA0}, {DEC0}]

[cosmos.tiling.primer.30mas]
crpix = [2000.5, 2000.5]
naxis = [4000, 4000]

[cosmos.nircam]
filters = ["f444w"]
files = ["jw01727*"]

[cosmos.miri]
filters = ["f770w"]
files = ["jw01727*"]
'''


def _square(arcsec_west, half=0.01):
    c = np.cos(np.radians(DEC0))
    ra = RA0 - arcsec_west / 3600 / c
    pts = [(ra - half / c, DEC0 - half), (ra + half / c, DEC0 - half),
           (ra + half / c, DEC0 + half), (ra - half / c, DEC0 + half)]
    return 'POLYGON ICRS ' + ' '.join(f'{a:.8f} {d:.8f}' for a, d in pts)


def _raw(root, instrument, filt, rows):
    """A program's raw directory: *rows* are ``(name, arcsec west, on disk)``."""
    raw = root / 'raw' / instrument / '1727'
    (raw / filt).mkdir(parents=True, exist_ok=True)
    for name, _, on_disk in rows:
        if on_disk:
            (raw / filt / f'{name}_uncal.fits').write_bytes(b'')
    Table(rows=[{'filename': f'{n}_uncal.fits', 'filter': filt,
                 's_region': _square(west), 'date_obs': ''}
                for n, west, _ in rows]).write(
        raw / 'manifest.ecsv', format='ascii.ecsv')


@pytest.fixture
def root(tmp_path, monkeypatch):
    root = tmp_path / 'root'
    (root / 'config').mkdir(parents=True)
    (root / 'config' / 'fields.toml').write_text(textwrap.dedent(_FIELDS))
    monkeypatch.setenv('CAMPFIRE_ROOT', str(root))
    _raw(root, 'nircam', 'f444w', [
        ('jw01727001001_02101_00001_nrcalong', 0, True),      # x50
        ('jw01727001001_02101_00002_nrcalong', 0, True),      # x50
        ('jw01727001001_02101_00003_nrcalong', 600, True),    # x51
        ('jw01727001001_02101_00004_nrcalong', 1200, False),  # x52, absent
    ])
    _raw(root, 'miri', 'f770w', [
        ('jw01727002001_02101_00001_mirimage', 600, True),    # x51
    ])
    return root


def _fields(root):
    out = []
    for cls in (Field, MiriField):
        f = cls.load('cosmos', fields_file=str(root / 'config' / 'fields.toml'))
        f.setup_workspace(str(root))
        out.append(({}, f))
    return out


def _process(field, name):
    path = field.get_exposure_path(name, field.filters[0])
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, 'wb').close()


def _build(field, tile):
    path = status.manifest_path(field, {}, field.filters[0], tile)
    with open(path, 'w') as f:
        json.dump({'inputs': []}, f)


def test_a_cell_says_how_far_a_tiles_exposures_have_come(root):
    (cfg, nircam), (_, miri) = _fields(root)
    s = status.tile_status(nircam, cfg)
    assert {t: str(by['f444w']) for t, by in s.items()} == {
        'cosx50y50': '2 raw only', 'cosx51y50': '1 raw only',
        'cosx52y50': '1 not on disk'}
    _process(nircam, 'jw01727001001_02101_00001_nrcalong')
    _process(nircam, 'jw01727001001_02101_00003_nrcalong')
    _build(nircam, 'cosx51y50')
    s = status.tile_status(nircam, cfg)
    assert {t: str(by['f444w']) for t, by in s.items()} == {
        'cosx50y50': '2 to build', 'cosx51y50': '1 built',
        'cosx52y50': '1 not on disk'}
    assert str(status.tile_status(miri, cfg)['cosx51y50']['f770w']) == (
        '1 raw only')


def test_the_table_has_a_column_per_instrument_and_filter(root):
    fields = _fields(root)
    _process(fields[0][1], 'jw01727001001_02101_00001_nrcalong')
    lines, nxt = status.by_tile(fields)
    assert lines == [
        'tile        nircam f444w    miri f770w',
        'cosx50y50   2 to build      -',
        'cosx51y50   1 raw only      1 raw only',
        'cosx52y50   1 not on disk   -',
    ]
    # the most pressing thing per instrument
    assert nxt == ['cfpipe download --instrument nircam --program 1727',
                   'cfpipe miri process --field cosmos']


def test_another_grid_and_an_unknown_one(root):
    fields = _fields(root)
    lines, nxt = status.by_tile(fields, grid='primer')
    assert lines == ['tile     nircam f444w', 'primer   2 raw only']
    assert nxt == ['cfpipe nircam process --field cosmos']
    # the command to build it names the grid, unless it is the default
    _process(fields[0][1], 'jw01727001001_02101_00001_nrcalong')
    assert status.by_tile(fields, grid='primer')[1] == [
        'cfpipe nircam combine --field cosmos --grid primer']
    assert status.by_tile(fields, grid='cos')[1][0] == (
        'cfpipe download --instrument nircam --program 1727')
    with pytest.raises(ValueError, match="has no grid 'nope'"):
        status.by_tile(_fields(root), grid='nope')


def test_check_marks_a_built_mosaic_stale(root, monkeypatch):
    (cfg, nircam), _ = _fields(root)
    _build(nircam, 'cosx50y50')
    _build(nircam, 'cosx51y50')
    seen = {}

    def stale(field, config, filt, tiles):
        seen['tiles'] = sorted(tiles)
        return {'cosx51y50'}
    monkeypatch.setattr(status, '_stale_tiles', stale)
    s = status.tile_status(nircam, cfg, check=True)
    assert seen['tiles'] == ['cosx50y50', 'cosx51y50']
    assert str(s['cosx50y50']['f444w']) == '2 built'
    assert str(s['cosx51y50']['f444w']) == '1 stale'


def test_the_command_prints_the_table_and_what_to_run(root):
    result = CliRunner().invoke(top_cli.main, ['status', 'cosmos'])
    assert result.exit_code == 0, result.output
    assert "cosmos, grid 'cos'" in result.output
    assert 'cosx51y50   1 raw only      1 raw only' in result.output
    assert 'Next:\n  cfpipe download --instrument nircam --program 1727' in (
        result.output)
    result = CliRunner().invoke(top_cli.main, ['status', 'nowhere'])
    assert result.exit_code == 1 and "'nowhere' not found" in result.output
    result = CliRunner().invoke(top_cli.main,
                                ['status', 'cosmos', '--grid', 'nope'])
    assert result.exit_code == 1 and "has no grid 'nope'" in result.output

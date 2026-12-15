"""The inventory (``imaging/inventory.py``): a field's exposures from the
download manifests, and the tiles of each kind of grid they touch."""

import os
import textwrap

import numpy as np
import pytest
from astropy.io import fits
from astropy.table import Table

from campfire_pipeline.imaging import skycells, tilingrecord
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
tangent_point = [150.1163, 2.201]

[cosmos.tiling.cw.tiles.A1.30mas]
crpix = [2000.5, 2000.5]
naxis = [4000, 4000]

[cosmos.tiling.cw.tiles.A2.30mas]
crpix = [-9000.5, 2000.5]
naxis = [4000, 4000]

[cosmos.tiling.cells]
skymap = "roman"
region = "149p03"

[cosmos.nircam]
filters = ["f444w", "f200w"]
files = ["jw01727*"]
skip = ["jw01727009*"]
'''

RA0, DEC0 = 150.1163, 2.201


def _square(ra, dec, half=0.01):
    """An ``s_region`` square of half-width *half* degrees on the sky."""
    c = np.cos(np.radians(dec))
    pts = [(ra - half / c, dec - half), (ra + half / c, dec - half),
           (ra + half / c, dec + half), (ra - half / c, dec + half)]
    return 'POLYGON ICRS ' + ' '.join(f'{a:.8f} {d:.8f}' for a, d in pts)


def _west(arcsec):
    """RA of a point *arcsec* west of the tangent point."""
    return RA0 - arcsec / 3600 / np.cos(np.radians(DEC0))


# name, filter, s_region, on disk
_ROWS = [
    ('jw01727001001_02101_00001_nrcalong', 'f444w', _square(RA0, DEC0), True),
    # 294" west: across the edge of tiles x50 and x51
    ('jw01727001001_02101_00002_nrcalong', 'f444w',
     _square(_west(294), DEC0), True),
    ('jw01727001001_02101_00001_nrca1', 'f200w', _square(RA0, DEC0), True),
    # listed by the archive, not downloaded
    ('jw01727002001_02101_00001_nrcalong', 'f444w',
     _square(_west(900), DEC0), False),
    # skipped by the field
    ('jw01727009001_02101_00001_nrcalong', 'f444w', _square(RA0, DEC0), True),
    # a filter the field does not reduce
    ('jw01727001001_02101_00001_nrcblong', 'f277w', _square(RA0, DEC0), True),
]


@pytest.fixture
def cosmos(tmp_path):
    root = tmp_path / 'root'
    raw = root / 'raw' / 'nircam' / '1727'
    for name, filt, _, on_disk in _ROWS:
        if on_disk:
            (raw / filt).mkdir(parents=True, exist_ok=True)
            (raw / filt / f'{name}_uncal.fits').write_bytes(b'')
    Table(rows=[{'filename': f'{n}_uncal.fits', 'filter': f, 's_region': s,
                 'date_obs': '2023-01-05'} for n, f, s, _ in _ROWS]).write(
        raw / 'manifest.ecsv', format='ascii.ecsv')
    path = tmp_path / 'fields.toml'
    path.write_text(textwrap.dedent(_FIELDS))
    f = Field.load('cosmos', fields_file=str(path))
    f.setup_workspace(str(root))
    return f


def _names(rows):
    return sorted(r.name.split('_', 1)[0][7:] + r.name[-9:] for r in rows)


def test_a_row_per_exposure_says_selected_and_on_disk(cosmos):
    inv = cosmos.inventory()
    by = {r.name: r for r in inv.rows}
    assert len(by) == len(_ROWS)
    here = by['jw01727001001_02101_00001_nrcalong']
    assert here.selected and here.on_disk and here.filter == 'f444w'
    assert here.program == '1727' and here.date_obs == '2023-01-05'
    assert here.path.endswith('raw/nircam/1727/f444w/'
                              'jw01727001001_02101_00001_nrcalong_uncal.fits')
    absent = by['jw01727002001_02101_00001_nrcalong']
    assert absent.selected and not absent.on_disk and absent.path is None
    assert not by['jw01727009001_02101_00001_nrcalong'].selected
    assert not by['jw01727001001_02101_00001_nrcblong'].selected
    assert len(inv.select()) == 4
    assert len(inv.select(['f444w'])) == 3
    assert len(inv.select(on_disk=True)) == 3
    assert len(inv.select(selected=None)) == 6
    assert cosmos.inventory() is inv and cosmos.inventory(refresh=True) is not inv


def test_a_file_no_manifest_lists_is_read_for_its_footprint(cosmos):
    name = 'jw01727003001_02101_00001_nrcalong'
    path = os.path.join(cosmos.raw_root, '1727', 'f444w', f'{name}_uncal.fits')
    hdu = fits.PrimaryHDU()
    hdu.header['S_REGION'] = _square(_west(294), DEC0)
    hdu.writeto(path)
    row = {r.name: r for r in cosmos.inventory(refresh=True).rows}[name]
    assert row.selected and row.on_disk and row.footprint is not None
    assert cosmos.inventory().tiles_of(row) == ['cosx50y50', 'cosx51y50']


def test_a_manifest_row_with_no_footprint_is_read_from_its_file(cosmos):
    raw = os.path.join(cosmos.raw_root, '1727')
    t = Table.read(os.path.join(raw, 'manifest.ecsv'), format='ascii.ecsv')
    t['s_region'] = [''] * len(t)
    t.write(os.path.join(raw, 'manifest.ecsv'), format='ascii.ecsv',
            overwrite=True)
    name = 'jw01727001001_02101_00002_nrcalong'
    hdu = fits.PrimaryHDU()
    hdu.header['S_REGION'] = _square(_west(294), DEC0)
    hdu.writeto(os.path.join(raw, 'f444w', f'{name}_uncal.fits'),
                overwrite=True)
    inv = cosmos.inventory(refresh=True)
    # the one file with a header footprint; the others have none anywhere
    assert list(inv.coverage()) == ['cosx50y50', 'cosx51y50']
    assert [r.name for r in inv.rows if r.footprint is not None] == [name]


def test_a_rule_grids_tiles_are_the_ones_the_data_touch(cosmos):
    cov = cosmos.inventory().coverage()
    # the exposure not downloaded yet is selected too: 900" west, on the
    # edge of tiles x51 and x52
    assert list(cov) == ['cosx50y50', 'cosx51y50', 'cosx52y50']
    assert {f: len(rows) for f, rows in cov['cosx50y50'].items()} == {
        'f444w': 2, 'f200w': 1}
    assert {f: len(rows) for f, rows in cov['cosx51y50'].items()} == {
        'f444w': 2}
    on_disk = cosmos.inventory().coverage(on_disk=True)
    assert list(on_disk) == ['cosx50y50', 'cosx51y50']
    assert len(on_disk['cosx51y50']['f444w']) == 1
    assert list(cosmos.inventory().coverage(filters=['f200w'])) == ['cosx50y50']


def test_a_listed_grids_tiles_are_tested_by_their_outlines(cosmos):
    cov = cosmos.inventory().coverage('cw')
    # A1 is centered on the tangent point; A2 is 330" west of it
    assert list(cov) == ['A1', 'A2']
    assert len(cov['A1']['f444w']) == 1 and len(cov['A2']['f444w']) == 1
    with pytest.raises(ValueError, match="has no grid 'nope'"):
        cosmos.inventory().coverage('nope')


def test_a_sky_map_grids_tiles_are_its_cells(cosmos, tmp_path):
    w = skycells.skycell_wcs('149p03x40y41')
    ra, dec = w.all_pix2world(2500, 2500, 0)
    raw = os.path.join(cosmos.raw_root, '1727')
    t = Table.read(os.path.join(raw, 'manifest.ecsv'), format='ascii.ecsv')
    t['s_region'] = [_square(float(ra), float(dec), half=0.005)] * len(t)
    t.write(os.path.join(raw, 'manifest.ecsv'), format='ascii.ecsv',
            overwrite=True)
    assert list(cosmos.inventory(refresh=True).coverage('cells')) == [
        '149p03x40y41']


def test_a_run_with_no_tile_named_builds_the_tiles_the_data_touch(cosmos):
    assert cosmos.grid_tiles() == ['cosx50y50', 'cosx51y50']
    assert cosmos.grid_tiles('cw') == ['A1', 'A2']
    # tiles built before come first, and stay when the data no longer touch
    tilingrecord.check(cosmos, ['cosx60y60'])
    assert cosmos.grid_tiles() == ['cosx60y60', 'cosx50y50', 'cosx51y50']


def test_romans_rows_come_from_the_level_2_index(tmp_path, monkeypatch):
    from campfire_pipeline.roman.field import RomanField
    path = tmp_path / 'fields.toml'
    path.write_text(textwrap.dedent('''
        config_version = 2
        [nep.tiling.cells]
        skymap = "roman"
        region = "261p72"
        [nep.romanwfi]
        filters = ["f158"]
        files = ["r01084*"]
        '''))
    f = RomanField.load('nep', fields_file=str(path))
    w = skycells.skycell_wcs('261p72x68y60')
    ra, dec = (float(v) for v in w.all_pix2world(2500, 2500, 0))
    names = ['r0108401001001001001_0001_wfi01_f158',
             'r0108401001001001001_0001_wfi02_f158']
    index = {n: {'path': f'/raw/{n}_cal.asdf',
                 'footprint': _square(ra, dec, half=0.005)} for n in names}
    monkeypatch.setattr(f, 'l2_index', lambda processes=1: index)
    monkeypatch.setattr(f, '_field_l2_files',
                        lambda filt, skip=None, tiles=None:
                        [index[names[0]]['path']])
    rows = f.inventory().rows
    assert [(r.name, r.selected, r.filter, r.program) for r in rows] == [
        (names[0], True, 'f158', '1084'), (names[1], False, 'f158', '1084')]
    assert list(f.inventory().coverage()) == ['261p72x68y60']

"""``cfpipe <instrument> discover`` (``imaging/discover.py``): what the
archive holds near a field, against the field's ``files``."""

import json
import os
import textwrap

import numpy as np
import pytest
from astropy.table import Table
from click.testing import CliRunner

from campfire_pipeline.imaging import discover
from campfire_pipeline.miri import cli as miri_cli
from campfire_pipeline.miri.field import MiriField

RA0, DEC0 = 150.1163, 2.201

_FIELDS = f'''
config_version = 2

[cosmos.tiling.mosaic]
tangent_point = [{RA0}, {DEC0}]

[cosmos.tiling.mosaic.30mas]
crpix = [2000.5, 2000.5]
naxis = [4000, 4000]

[cosmos.miri]
filters = ["f770w"]
files = ["jw01727*"]
skip = ["jw01727002*"]
'''


def _square(ra, dec, half=0.01, frame='ICRS '):
    c = np.cos(np.radians(dec))
    pts = [(ra - half / c, dec - half), (ra + half / c, dec - half),
           (ra + half / c, dec + half), (ra - half / c, dec + half)]
    return f'POLYGON {frame}' + ' '.join(f'{a:.8f} {d:.8f}' for a, d in pts)


@pytest.fixture
def cosmos(tmp_path, monkeypatch):
    root = tmp_path / 'root'
    (root / 'config').mkdir(parents=True)
    (root / 'config' / 'fields.toml').write_text(textwrap.dedent(_FIELDS))
    monkeypatch.setenv('CAMPFIRE_ROOT', str(root))
    raw = root / 'raw' / 'miri' / '1727' / 'f770w'
    raw.mkdir(parents=True)
    name = 'jw01727001001_02101_00001_mirimage'
    (raw / f'{name}_uncal.fits').write_bytes(b'')
    Table(rows=[{'filename': f'{name}_uncal.fits', 'filter': 'f770w',
                 's_region': _square(RA0, DEC0), 'date_obs': ''}]).write(
        raw.parent / 'manifest.ecsv', format='ascii.ecsv')
    f = MiriField.load('cosmos', fields_file=str(root / 'config' / 'fields.toml'))
    f.setup_workspace(str(root))
    return f


def _row(name, program, band, ra, dec=DEC0, mjd=60049.3, kind='image'):
    return {'observationid': name, 'prpid': program, 'enrbandpassname': band,
            'timmin': str(mjd), 'dataproducttype': kind,
            'posboundsstcs': _square(ra, dec, frame='')}


ROWS = [
    _row('jw01727001001_02101_00001_mirimage', '1727', 'F770W', RA0),
    _row('jw01727002001_02101_00001_mirimage', '1727', 'F770W', RA0),
    _row('jw04761001001_02101_00001_mirimage', '4761', 'F1000W', RA0 + 0.05,
         mjd=60400.0),
    _row('jw04761001001_02101_00002_mirimage', '4761', 'F1800W', RA0 + 0.05,
         mjd=60401.0),
    # its target is in the box; its footprint is 0.4 deg from the center
    _row('jw09400001001_02101_00001_mirimage', '9400', 'F770W', RA0 + 0.4),
    # not an image
    _row('jw09401001001_02101_00001_mirimage', '9401', 'F770W', RA0,
         kind='spectrum'),
]


def _tap(rows=ROWS, seen=None):
    def tap(adql):
        if seen is not None:
            seen.append(adql)
        return rows
    return tap


def _search(field, rows=ROWS, seen=None):
    return lambda area: discover.caom_search(field, area,
                                             tap=_tap(rows, seen))


def test_the_cone_is_about_the_tangent_point_by_default(cosmos):
    area = discover.cone(RA0, DEC0, 6.0)
    assert area.what == f'within 6 arcmin of ({RA0:.4f}, {DEC0:.4f})'
    assert area.touches([(RA0 + 0.09, DEC0), (RA0 + 0.12, DEC0),
                         (RA0 + 0.12, DEC0 + 0.01)])
    assert not area.touches([(RA0 + 0.11, DEC0), (RA0 + 0.13, DEC0),
                             (RA0 + 0.13, DEC0 + 0.01)])
    lo, hi, dec_lo, dec_hi = area.box
    assert dec_lo == pytest.approx(DEC0 - 0.1) and hi > RA0 + 0.1 > lo
    # across RA 0
    circle = discover.cone(0.05, 10.0, 12.0)
    assert circle.box[0] < 0 < circle.box[1]
    assert 'o.trgposra >= 359.' in discover.caom_adql('MIRI/IMAGE', circle)


def test_the_jwst_search_tests_footprints_here(cosmos):
    seen = []
    found = _search(cosmos, seen=seen)(discover.cone(RA0, DEC0, 6.0))
    assert [f.name[:13] for f in found] == [
        'jw01727001001', 'jw01727002001', 'jw04761001001', 'jw04761001001']
    assert found[2] == discover.Found(
        name='jw04761001001_02101_00001_mirimage', program='4761',
        filter='f1000w', date='2024-03-31', glob='jw04761*')
    adql, = seen
    assert "o.insname LIKE 'MIRI/IMAGE'" in adql
    assert 'p.calibrationlevel = 1' in adql
    # the server box is the cone's, padded by the target distance
    assert f'o.trgposdec BETWEEN {DEC0 - 0.1 - 0.3:.6f}' in adql


def test_the_report_compares_with_the_globs_and_proposes_a_line(cosmos):
    lines = discover.discover(cosmos, radius_arcmin=6, search=_search(cosmos),
                              today='2026-12-15')
    assert lines == [
        f'cosmos / miri: 2 programs with imaging within 6 arcmin of '
        f'({RA0:.4f}, {DEC0:.4f})',
        '',
        '  program  filters        exposures  first       in config',
        '  1727     f770w          2          2023-04-15  1 of 2',
        '  4761     f1000w f1800w  2          2024-03-31  -',
        '',
        'To include the programs no glob takes:',
        '  files = ["jw01727*", "jw04761*"]',
    ]
    record = json.load(open(discover.record_path(cosmos)))
    assert record == {'miri': {'searched': '2026-12-15',
                               'center': [RA0, DEC0], 'radius': 6.0,
                               'programs': ['1727', '4761']}}
    assert discover.record_path(cosmos).endswith(
        'reference/fields/cosmos/discover.json')


def test_it_needs_no_data_on_disk(cosmos):
    cosmos.files = ['jw09999*']
    cosmos.inventory(refresh=True)
    assert not cosmos.inventory().select()
    lines = discover.discover(cosmos, radius_arcmin=6, search=_search(cosmos))
    assert '  files = ["jw09999*", "jw01727*", "jw04761*"]' in lines


def test_a_bare_discover_repeats_the_last_search_and_marks_what_is_new(cosmos):
    with pytest.raises(ValueError, match='Give a radius in arcminutes'):
        discover.discover(cosmos, search=_search(cosmos))
    first = discover.discover(cosmos, radius_arcmin=6,
                              search=_search(cosmos, ROWS[:2]),
                              today='2026-12-01')
    assert not any('NEW' in line for line in first)
    lines = discover.discover(cosmos, search=_search(cosmos),
                              today='2026-12-15')
    assert lines[0].endswith(f'within 6 arcmin of ({RA0:.4f}, {DEC0:.4f})')
    assert lines[4].endswith('-          NEW')
    assert 'New since the search of 2026-12-01: 4761.' in lines
    # and no longer new the time after
    again = discover.discover(cosmos, search=_search(cosmos),
                              today='2026-12-16')
    assert not any('NEW' in line for line in again)


def test_another_cone_marks_nothing_new_and_becomes_the_last_search(cosmos):
    discover.discover(cosmos, radius_arcmin=6,
                      search=_search(cosmos, ROWS[:2]), today='2026-12-01')
    lines = discover.discover(cosmos, radius_arcmin=3,
                              center=(RA0 + 0.4, DEC0),
                              search=_search(cosmos), today='2026-12-15')
    assert '9400' in lines[3] and 'NEW' not in lines[3]
    assert lines[-1] == (
        f'The last search (2026-12-01) was of another cone (6 arcmin about '
        f'({RA0:.4f}, {DEC0:.4f})), so nothing is marked NEW.')
    record = json.load(open(discover.record_path(cosmos)))['miri']
    assert (record['center'], record['radius']) == ([RA0 + 0.4, DEC0], 3.0)
    # --radius alone goes back to the tangent point
    lines = discover.discover(cosmos, radius_arcmin=6, search=_search(cosmos))
    assert lines[0].endswith(f'within 6 arcmin of ({RA0:.4f}, {DEC0:.4f})')
    nothing = discover.discover(cosmos, radius_arcmin=3, center=(10.0, 10.0),
                                search=_search(cosmos))
    assert nothing[0] == ('cosmos / miri: no imaging within 3 arcmin of '
                          '(10.0000, 10.0000)')


def test_the_command_prints_the_report_and_survives_a_failed_search(
        cosmos, monkeypatch):
    monkeypatch.setattr(MiriField, 'archive_search',
                        lambda self, area: discover.caom_search(
                            self, area, tap=_tap()))
    result = CliRunner().invoke(
        miri_cli.main, ['discover', '--field', 'cosmos', '--radius', '6'])
    assert result.exit_code == 0, result.output
    assert '  files = ["jw01727*", "jw04761*"]' in result.output
    os.remove(discover.record_path(cosmos))
    result = CliRunner().invoke(miri_cli.main, ['discover', '--field', 'cosmos'])
    assert result.exit_code == 1 and '--radius 30' in result.output

    def down(self, area):
        raise TimeoutError('the archive did not answer')
    monkeypatch.setattr(MiriField, 'archive_search', down)
    result = CliRunner().invoke(
        miri_cli.main, ['discover', '--field', 'cosmos', '--radius', '6'])
    assert result.exit_code == 1
    assert 'The archive search failed (TimeoutError' in result.output
    assert not os.path.exists(discover.record_path(cosmos))


def test_romans_search_reads_its_own_catalog():
    from campfire_pipeline.roman import download

    class Client:
        def query_criteria(self, limit, select_cols, **ranges):
            self.ranges = ranges
            return Table(rows=[
                # its centre is outside the 0.02 deg circle; an edge is in
                {'fileSetName': 'r0108401001001001001_0001_wfi01_f158',
                 'optical_element': 'F158', 'exposure_time': 100.0,
                 's_region': _square(RA0 + 0.06, DEC0, half=0.05),
                 'visit_start_time': '2026-10-02T01:00:00',
                 'exposure_type': 'WFI_IMAGE', 'filedate': ''},
                {'fileSetName': 'r0120401001001001001_0001_wfi01_f106',
                 'optical_element': 'F106', 'exposure_time': 100.0,
                 's_region': _square(RA0 + 1.0, DEC0, half=0.05),
                 'visit_start_time': '2026-11-28T01:00:00',
                 'exposure_type': 'WFI_IMAGE', 'filedate': ''}])
    client = Client()
    found = download.search_area(discover.cone(RA0, DEC0, 1.2),
                                 client=client)
    assert found == [discover.Found(
        name='r0108401001001001001_0001_wfi01_f158', program='1084',
        filter='f158', date='2026-10-02', glob='r01084*')]
    # the catalog is searched on detector centres: the box is grown by one
    lo, hi = (float(v) for v in client.ranges['ra'].split('..'))
    assert lo < RA0 - 0.11 and hi > RA0 + 0.11

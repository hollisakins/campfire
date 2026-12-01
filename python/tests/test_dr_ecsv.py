"""A release's tables as ECSV: the columns, and the same text as the web writer."""
import json
from pathlib import Path

import pytest

from campfire import dr_ecsv

WEB_LIB = Path(__file__).resolve().parents[2] / 'web' / 'lib'
pytestmark = pytest.mark.skipif(not WEB_LIB.is_dir(), reason='needs the repository checkout')


def _fixture():
    return json.loads((WEB_LIB / 'dr-ecsv.fixture.json').read_text(encoding='utf-8'))


def test_the_web_mirror_of_the_columns_is_in_step():
    assert (WEB_LIB / 'dr-tables.json').read_text(encoding='utf-8') == dr_ecsv.SCHEMA_PATH.read_text(encoding='utf-8'), \
        'run python scripts/sync_dr_tables.py'


@pytest.mark.parametrize('stream', ['objects', 'spectra', 'line_fits', 'photometry', 'manifest'])
def test_the_text_is_the_one_the_web_writer_is_pinned_to(stream):
    case = _fixture()[stream]
    meta = {'release': 'nirspec-v1.0', 'table': dr_ecsv.table_name(stream)}
    assert dr_ecsv.to_ecsv(stream, case['rows'], meta) == case['ecsv']


def test_numbers_are_written_as_javascript_writes_them():
    f = dr_ecsv.format_number
    assert [f(v) for v in (150.0, 2, 1e-7, 1e-6, 0.00001, 1e21, 1e20, 123456789012345680000.0, -0.5, -0.0, 1.5e-10)] == \
        ['150', '2', '1e-7', '0.000001', '0.00001', '1e+21', '100000000000000000000', '123456789012345680000', '-0.5', '0', '1.5e-10']
    assert [f(float(v)) for v in ('nan', 'inf', '-inf')] == ['nan', 'inf', '-inf']


def test_astropy_reads_it_with_types_units_and_missing_values(tmp_path):
    Table = pytest.importorskip('astropy.table').Table
    for stream, case in _fixture().items():
        path = tmp_path / f'{stream}.ecsv'
        path.write_text(case['ecsv'], encoding='utf-8')
        t = Table.read(path)
        assert len(t) == len(case['rows']) and t.meta['release'] == 'nirspec-v1.0'
    objects = Table.read(tmp_path / 'objects.ecsv')
    assert str(objects['ra'].unit) == 'deg' and objects['id'].dtype.kind == 'i'
    assert objects['programs'][0] == 'glass,ember' and objects['last_inspected_by'][0] == 'a "quoted" name'
    assert objects['n_targets'].mask[1] and objects['field'][1] == '#hash'
    lines = Table.read(tmp_path / 'line_fits.ecsv')
    assert lines['Ha_flux'][0] == 4.2e-20 and lines['Ha_flux'].mask[1] and lines['NeV3426_flags'][0] == 160
    bands = Table.read(tmp_path / 'photometry.ecsv')
    assert bands['flux_unit'][0] == 'uJy' and bands['f444w_flux'][0] == 4.558518 and bands['f444w_flux'].mask[1]

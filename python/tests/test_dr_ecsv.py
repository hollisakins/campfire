"""A release's tables as ECSV: the columns, and the pinned text."""
import json
from pathlib import Path

import pytest

from campfire import dr_ecsv

FIXTURE = Path(__file__).with_name('data') / 'dr_ecsv_fixture.json'


def _fixture():
    return json.loads(FIXTURE.read_text(encoding='utf-8'))


def _rows(table):
    """The rows a table is written from (its stream's; `lines` is built from the line fits)."""
    cases = _fixture()
    return cases[cases[table].get('from', table)]['rows']


@pytest.mark.parametrize('table', ['objects', 'spectra', 'line_fits', 'lines', 'photometry', 'manifest', 'mosaics'])
def test_the_text_is_pinned(table):
    meta = {'release': 'nirspec-v1.0', 'table': dr_ecsv.table_name(table)}
    assert dr_ecsv.to_ecsv(table, _rows(table), meta) == _fixture()[table]['ecsv']


def test_the_emission_lines_are_a_long_table_built_from_the_line_fits():
    assert dr_ecsv.derived_tables('line_fits') == ['lines'] and dr_ecsv.derived_tables('objects') == []
    columns, cells = dr_ecsv.flatten('lines', _rows('lines'))
    names = [c['name'] for c in columns]
    # one row per fit and line, in order of rest wavelength within a fit, a line without one last
    assert [(r[names.index('spectrum_id')], r[names.index('spectrum_name')], r[names.index('line')]) for r in cells] == \
        [('5', 's5', 'NeV3426'), ('5', 's5', 'Ha'), ('6', 's6', 'OIII5007'), ('6', 's6', 'unplaced')]
    # the columns are declared, whatever lines the rows hold
    # spectrum_id is the number in every table; the name is spectrum_name
    assert names[:4] == ['spectrum_id', 'spectrum_name', 'object_name', 'line'] and 'Ha_flux' not in names
    # the fit table no longer carries the lines
    fit_names = [c['name'] for c in dr_ecsv.flatten('line_fits', _rows('line_fits'))[0]]
    assert 'lines' not in fit_names and not any(n.startswith('Ha_') for n in fit_names)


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
        assert t.meta['release'] == 'nirspec-v1.0'
        if 'rows' in case:
            assert len(t) == len(case['rows'])
    objects = Table.read(tmp_path / 'objects.ecsv')
    assert str(objects['ra'].unit) == 'deg' and objects['object_id'].dtype.kind == 'i'
    assert objects['programs'][0] == 'glass,ember' and objects['n_targets'].mask[1] and objects['field'][1] == '#hash'
    # an _id is a number and a _name a name; a column carries its description
    assert objects.colnames[:2] == ['object_id', 'object_name'] and 'filters' in objects.colnames
    # left out: the review badge and the change counter (a release is frozen after review)
    assert not {'needs_review', 'version', 'is_active'} & set(objects.colnames)
    assert objects['redshift_source'].description.startswith('Where the redshift comes from')
    lines = Table.read(tmp_path / 'lines.ecsv')
    assert len(lines) == 4 and str(lines['wave_rest'].unit) == 'Angstrom' and str(lines['flux'].unit) == 'erg / (s cm2)'
    ha = lines[lines['line'] == 'Ha'][0]
    assert ha['flux'] == 4.2e-20 and ha['spectrum_id'] == 5 and ha['spectrum_name'] == 's5' and lines['flux_err'].mask[0]
    assert lines[lines['line'] == 'NeV3426']['flags'][0] == 160
    bands = Table.read(tmp_path / 'photometry.ecsv')
    assert bands['flux_unit'][0] == 'uJy' and bands['f444w_flux'][0] == 4.558518 and bands['f444w_flux'].mask[1]


def test_every_column_is_documented():
    # a release's data model: a description and an explicit unit (null when
    # dimensionless) for every column, a description and a key for every table
    assert dr_ecsv.undocumented() == []


def test_the_data_model_document_lists_every_table_and_column():
    md = dr_ecsv.data_model_markdown('spectroscopy')
    assert md.startswith('# Data model: spectroscopy/1')
    for table in ('objects', 'spectra', 'line_fits', 'lines', 'photometry', 'files'):
        assert f'\n## {table}\n' in md
    assert '| `redshift_source` | string |' in md and '| `flux` | float64 | erg / (s cm2) |' in md
    assert '4 = secure' in md and '`<band>_flux`' in md
    assert dr_ecsv.data_model_of('lines') == 'spectroscopy/1'
    assert dr_ecsv.data_model_markdown('imaging-field').count('\n## ') == 3      # files, mosaics, mosaic_inputs


def test_a_bitmask_lists_its_bits_under_the_table_and_they_are_the_clients():
    """The bits are too long for a column description: the document lists them
    under the table, and the description (the one an ECSV column carries) points there."""
    from campfire.flags import DQFlags, LineFlags
    md = dr_ecsv.data_model_markdown('spectroscopy')
    assert '\n### Bits of `lines.flags`\n' in md and '| 2048 | resolved: ' in md
    assert '\n### Bits of `spectra.dq_flags`\n' in md and '| 256 | grating_corrupted: ' in md
    for table, column, flags in (('lines', 'flags', LineFlags), ('spectra', 'dq_flags', DQFlags)):
        spec = next(c for c in dr_ecsv.schema()[table]['columns'] if c['name'] == column)
        assert {int(k): v.split(':')[0] for k, v in spec['bits'].items()} == {int(f): f.name.lower() for f in flags}
        assert 'docs/data-model.md' in spec['description'] and len(spec['description']) < 120


def test_the_tables_rename_for_readers_and_leave_out_what_a_reader_does_not_need():
    columns, cells = dr_ecsv.flatten('spectra', [{'id': 7, 'spectrum_id': 'obs_prism_7', 'target_id': 'obs_7', 'object_db_id': 3, 'object_id': 'J1', 'fits_path': 'x'}])
    row = dict(zip([c['name'] for c in columns], cells[0]))
    assert (row['spectrum_id'], row['spectrum_name'], row['object_id'], row['object_name']) == ('7', 'obs_prism_7', '3', 'J1')
    assert row['target_name'] == 'obs_7' and 'target_id' not in row
    assert 'fits_path' not in row and 'id' not in row


def test_an_id_is_a_number_and_a_name_a_name_in_every_table():
    # object_id and spectrum_id are numbers wherever they appear, object_name
    # and spectrum_name names; no table has a bare `id` or a `_db_id`
    kinds, names = {}, set()
    for table, spec in dr_ecsv.schema().items():
        for c in spec['columns']:
            names.add(c['name'])
            if c['name'] in ('object_id', 'spectrum_id', 'object_name', 'spectrum_name', 'target_name'):
                kinds.setdefault(c['name'], set()).add(c['type'])
    assert kinds == {'object_id': {'int64'}, 'spectrum_id': {'int64'}, 'object_name': {'string'}, 'spectrum_name': {'string'},
                     'target_name': {'string'}}
    assert 'id' not in names and not any(n.endswith('_db_id') for n in names)


@pytest.mark.parametrize('table', ['objects', 'spectra', 'line_fits', 'lines', 'photometry', 'manifest', 'mosaics'])
def test_the_fits_table_is_the_ecsv_table(table):
    """Same columns, units and values in both formats, and the same bytes for the same rows."""
    import io
    import warnings

    import numpy as np
    from astropy.io import fits
    from astropy.table import Table

    from campfire import dr_fits
    meta = {'release': 'nirspec-v1.0', 'table': dr_ecsv.table_name(table), 'data_model': dr_ecsv.data_model_of(table)}
    data = dr_fits.to_fits(table, _rows(table), meta)
    assert data == dr_fits.to_fits(table, _rows(table), meta) and len(data) % 2880 == 0
    with fits.open(io.BytesIO(data)) as hdul:
        hdul.verify('exception')
        assert hdul[0].header['RELEASE'] == 'nirspec-v1.0' and hdul[0].header['DATAMODL'] == dr_ecsv.data_model_of(table)
        assert hdul[1].name == dr_ecsv.table_name(table).upper()
        header = hdul[1].header
        assert 'DATE' not in hdul[0].header and 'CHECKSUM' not in header
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')          # a missing boolean reads as False, with a warning
        got = Table.read(io.BytesIO(data), hdu=1)
    want = Table.read(dr_ecsv.to_ecsv(table, _rows(table), meta), format='ascii.ecsv')
    assert got.colnames == want.colnames and len(got) == len(want)
    columns, _ = dr_ecsv.table_values(table, _rows(table))
    for i, c in enumerate(columns, start=1):
        a, b = got[c['name']], want[c['name']]
        assert str(a.unit or '') == str(b.unit or '')
        assert header.get(f'TCOMM{i}') == c['description']
        if not len(got):
            continue
        missing = np.ma.getmaskarray(b)
        if c['datatype'] == 'float64':
            assert np.array_equal(np.ma.filled(a.astype(float), np.nan), np.ma.filled(b.astype(float), np.nan), equal_nan=True)
        elif c['datatype'] == 'int64':
            assert np.array_equal(np.ma.getmaskarray(a), missing) and np.array_equal(np.asarray(a)[~missing], np.asarray(b)[~missing])
        elif c['datatype'] == 'bool':
            assert np.array_equal(np.asarray(a)[~missing], np.asarray(b)[~missing])
        else:
            # (astropy's ECSV reader strips a quoted string's outer spaces; the FITS keeps them)
            assert [str(x).strip() for x in np.ma.filled(a, '')] == [str(x).strip() for x in np.ma.filled(b, '')]


def test_a_missing_value_in_fits_is_nan_a_declared_null_or_the_logical_null():
    import io

    from astropy.io import fits

    from campfire import dr_fits
    rows = [{'id': 1, 'object_id': 'a', 'ra': None, 'n_spectra': None, 'inspected_used_auto': None, 'gratings': ['prism', 'g395m']},
            {'id': 2, 'object_id': 'b', 'ra': 1.5, 'n_spectra': 3, 'inspected_used_auto': False, 'gratings': None}]
    with fits.open(io.BytesIO(dr_fits.to_fits('objects', rows)), logical_as_bytes=True) as hdul:
        t, h = hdul[1].data, hdul[1].header
        names = [h[f'TTYPE{i}'] for i in range(1, h['TFIELDS'] + 1)]
        n = names.index('n_spectra') + 1
        assert h[f'TFORM{n}'] == 'K' and h[f'TNULL{n}'] == dr_fits.INT_NULL and list(t['n_spectra']) == [dr_fits.INT_NULL, 3]
        assert t['ra'][0] != t['ra'][0] and t['ra'][1] == 1.5
        assert list(t['inspected_used_auto']) == [b'', b'F']          # the zero byte, as numpy shows it
        assert list(t['gratings']) == ['prism,g395m', ''] and list(t['object_name']) == ['a', 'b']


def test_download_sh_reads_the_first_four_columns_of_the_file_list():
    assert [c['name'] for c in dr_ecsv.schema()['manifest']['columns'][:4]] == ['path', 'url', 'size_bytes', 'sha256']


def test_the_mosaics_table_has_one_row_per_mosaic_with_the_path_of_each_image():
    """Built from the file list: a mosaic's file names the mosaics it is, and
    the files of one instrument, filter, tile, pixel scale and epoch are one
    mosaic, each image's path in its own column."""
    assert dr_ecsv.derived_tables('manifest', 'imaging-field') == ['mosaics']
    assert dr_ecsv.derived_tables('manifest', 'spectroscopy') == [] and dr_ecsv.data_model_of('mosaics') == 'imaging-field/1'
    columns, cells = dr_ecsv.flatten('mosaics', _rows('mosaics'))
    names = [c['name'] for c in columns]
    assert names == ['instrument', 'telescope', 'field', 'tile', 'filter', 'pixel_scale', 'epoch',
                     'sci_path', 'err_path', 'wht_path', 'srcmask_path', 'size_bytes']
    rows = [dict(zip(names, r)) for r in cells]
    assert [(r['filter'], r['epoch']) for r in rows] == [('f444w', ''), ('f444w', 'ep04')]      # a spectrum's files are not mosaics
    stack = rows[0]
    assert stack['sci_path'].endswith('_full_sci.fits.gz') and stack['wht_path'].endswith('_full_wht.fits.gz')
    assert stack['err_path'] == '' and stack['size_bytes'] == str(4200000000 + 1200000000)
    assert rows[1]['sci_path'].endswith('_ep04_sci.fits.gz') and rows[1]['wht_path'] == ''
    assert (stack['instrument'], stack['telescope']) == ('nircam', 'JWST')
    # an empty epoch string is the same missing value
    again = dr_ecsv.flatten('mosaics', [dict(r, mosaics=[dict(m, epoch='' if m.get('epoch') is None else m['epoch'])
                                                         for m in r.get('mosaics') or []]) for r in _rows('mosaics')])
    assert again[1] == cells
    # the file list itself stays the declared columns, with each file's instrument
    file_names = [c['name'] for c in dr_ecsv.flatten('manifest', _rows('manifest'))[0]]
    assert 'mosaics' not in file_names and 'extension' not in file_names and 'instrument' in file_names


def test_an_epoch_that_is_the_full_mosaic_under_another_name_keeps_its_row():
    """One file, two mosaics: the file list has it once, the mosaics table twice."""
    rows = [dict(r, mosaics=[*r['mosaics'], dict(r['mosaics'][0], epoch='ep09')]) if r.get('mosaics') and
            r['mosaics'][0]['epoch'] is None else r for r in _rows('mosaics')]
    columns, cells = dr_ecsv.flatten('mosaics', rows)
    names = [c['name'] for c in columns]
    got = [dict(zip(names, r)) for r in cells]
    assert [r['epoch'] for r in got] == ['', 'ep04', 'ep09']
    assert got[2]['sci_path'] == got[0]['sci_path'] and got[2]['wht_path'] == got[0]['wht_path']
    assert len(dr_ecsv.flatten('manifest', rows)[1]) == len(rows)

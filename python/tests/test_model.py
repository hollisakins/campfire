"""campfire.model: the loader of model.json, its type maps and the row flattening.

The wire rows below are shaped like the current sync and export rows
(get_line_fits_for_sync / get_photometry_for_sync, dr_export_rows, with
lines_jsonb_of / bands_jsonb_of for the nested maps), trimmed to a few keys.
"""
import json
import sqlite3

import pytest

from campfire import model


# ---------------------------------------------------------------- loader

def test_load_is_cached_and_reads_the_package_file():
    assert model.load() is model.load()
    assert model.MODEL_PATH.name == 'model.json'
    assert model.load()['tables']


def test_models_and_versions():
    assert model.models() == {'spectroscopy': 1, 'imaging-field': 1}
    assert model.model_version('spectroscopy') == 1
    assert model.model_tag('imaging-field') == 'imaging-field/1'
    assert model.catalog_version() == (3, 2)
    with pytest.raises(KeyError):
        model.model_version('nope')


def test_tables_of_a_model_in_model_order():
    spec = model.tables('spectroscopy')
    assert spec[:5] == ['objects', 'spectra', 'line_fits', 'lines', 'programs']
    # a release carries no photometry: the photometry tables are the live catalog's alone
    assert not {'catalog_matches', 'photometry', 'photometry_bands', 'photometry_wide', 'photometry_pz'} & set(spec)
    assert model.table_models('photometry') == [] and model.surfaces('photometry') == ['catalog']
    assert model.tables('imaging-field') == ['files', 'mosaics', 'mosaic_inputs', 'wcs_lookup_tables', 'fields']
    assert set(model.tables()) >= set(spec) | set(model.tables('imaging-field'))
    assert model.table_models('files') == ['spectroscopy/1', 'imaging-field/1']
    assert model.model_of_table('mosaics') == 'imaging-field'
    assert model.model_of_table('nope') is None


def test_columns_of_a_table():
    cols = model.columns('objects')
    assert cols[0].name == 'object_id' and cols[0].type == 'int64' and cols[0].key
    assert cols[0].unit is None and cols[0].description
    by = {c.name: c for c in cols}
    assert not by['object_name'].key
    assert by['ra'].unit == 'deg'
    assert by['redshift_auto_spectrum_id'].source == 'redshift_auto_spectrum_id'
    assert by['redshift_auto_spectrum_id'].references == {'table': 'spectra', 'column': 'spectrum_id'}
    assert by['redshift_quality'].values
    assert model.key('lines') == ['spectrum_id', 'line']
    assert model.column('lines', 'flags').bits
    assert model.column_names('photometry') == ['match_id', 'object_id', 'band', 'flux', 'flux_err', 'snr', 'mag']
    with pytest.raises(KeyError):
        model.column('lines', 'nope')


def test_release_from_is_the_source_key():
    by = {c.name: c for c in model.columns('pointings')}
    assert by['ra'].source == 'ra_center'
    assert by['msa_metadata_id'].source == 'msametid'
    assert by['observation'].source == 'observation'


def test_catalog_and_release_only_tables():
    assert model.release_only_tables('spectroscopy') == ['files']
    assert model.release_only_tables('imaging-field') == ['files']
    cat = model.catalog_tables('spectroscopy')
    assert 'objects' in cat and 'photometry' not in cat
    assert {'catalog_matches', 'photometry', 'photometry_bands'} <= set(model.catalog_tables())
    # an object's photometry columns are on the catalog surface only
    assert {'photo_z', 'photo_z_err_lo', 'photo_z_err_hi', 'has_photometry'} <= set(model.column_names('objects', model.CATALOG))
    assert not {'photo_z', 'has_photometry'} & set(model.column_names('objects', model.RELEASE))
    assert set(model.release_tables('spectroscopy')) == set(model.tables('spectroscopy'))
    assert set(cat) | set(model.release_only_tables('spectroscopy')) == set(model.tables('spectroscopy'))


def test_streams_and_builders():
    assert model.stream_tables('line_fits') == ['line_fits', 'lines']
    assert model.stream_tables('catalog_matches') == []
    assert model.stream_tables('manifest', 'imaging-field') == ['files', 'mosaics']
    assert model.stream_of('photometry') is None
    assert model.stream_of('pointings') is None
    assert model.builder_of('shutters') == 'dr_draft.shutter_rows'
    assert model.streams('spectroscopy') == ['objects', 'spectra', 'line_fits', 'manifest']
    assert model.wide_fields('photometry') == []


def test_every_column_type_is_known():
    known = set(model.type_names())
    for t in model.tables():
        for c in model.columns(t):
            assert c.type in known, f'{t}.{c.name}'


# ---------------------------------------------------------------- types

@pytest.mark.parametrize('t,lst,elem', [
    ('int64', False, None), ('string', False, None), ('timestamp', False, None),
    ('list', True, 'string'), ('list<int64>', True, 'int64'), ('list<float64>', True, 'float64'),
    ('list<string>', True, 'string'),
])
def test_list_types(t, lst, elem):
    assert model.is_list(t) is lst
    assert model.element_type(t) == elem


def test_sqlite_types():
    assert {t: model.sqlite_type(t) for t in model.type_names()} == {
        'int64': 'INTEGER', 'float64': 'REAL', 'bool': 'INTEGER', 'string': 'TEXT', 'timestamp': 'TEXT',
        'list': 'TEXT', 'list<int64>': 'TEXT', 'list<float64>': 'TEXT'}


def test_sqlite_values_round_trip_through_sqlite():
    db = sqlite3.connect(':memory:')
    cases = [('list<int64>', [3, 1, 2]), ('list', ['a', 'é']), ('bool', True), ('bool', False),
             ('float64', 1.5), ('int64', 7), ('timestamp', '2026-09-23T23:32:26+00:00'), ('list', None)]
    for i, (t, v) in enumerate(cases):
        db.execute(f'CREATE TABLE t{i} (v {model.sqlite_type(t)})')
        db.execute(f'INSERT INTO t{i} VALUES (?)', (model.sqlite_value(t, v),))
        (back,) = db.execute(f'SELECT v FROM t{i}').fetchone()
        assert model.sqlite_read(t, back) == v
    assert model.sqlite_value('list<int64>', [1, 2]) == '[1,2]'
    assert model.sqlite_value('bool', True) == 1


def test_ecsv_and_fits_types():
    assert model.ecsv_type('int64') == 'int64'
    assert model.ecsv_type('timestamp') == 'string'
    assert model.ecsv_type('list<float64>') == 'string'
    assert [model.fits_format(t) for t in ('int64', 'float64', 'bool', 'string', 'timestamp', 'list')] == \
        ['K', 'D', 'L', 'A', 'A', 'A']
    assert model.release_sql_type('list<int64>') == 'bigint[]'
    assert 'integer' in model.live_sql_types('int64')


# ---------------------------------------------------------------- rows

def _line(wave_rest, flux, **kw):
    return {'label': 'x', 'component': 'narrow', 'wave_rest': wave_rest, 'wave_obs': wave_rest and wave_rest * 6.762e-4,
            'flux': flux, 'flux_err': flux / 3, 'snr': 3.0, 'flags': 32, 'complex': 1, 'chi2': 1.0, 'dof': 10,
            'npix': 12, 'blend_into': None, 'tied_to': None, **kw}


# a sync row (get_line_fits_for_sync), with the keys only that stream carries
SYNC_FIT = {
    'spectrum_id': 24208, 'spectrum_name': 'spurs_a2744_g140m_f100lp_1028', 'target_name': 'spurs_a2744_1028',
    'grating': 'G140M', 'program_slug': 'spurs', 'observation': 'spurs_a2744', 'field': 'a2744',
    'current_object_name': 'J001402.86-302218.7', 'fit_object_name': 'J001417.89-302306.8', 'object_version': 2,
    'z_used': 5.762, 'z_source': 'inspected', 'z_quality': 4, 'n_lines': 3,
    'lines': {'OIII5007': _line(5008.24, 3e-18), 'Hbeta': _line(4862.68, 1e-18),
              'OIII_doublet': _line(None, 4e-18, members=['OIII4959', 'OIII5007'])},
    'fitted_at': '2026-09-23T23:32:26.862025+00:00', 'stale_redshift': True, 'stale_spectrum': False,
    'created_at': '2026-09-24T14:43:11+00:00', 'fit_updated_at': '2026-09-24T14:43:11+00:00',
    'updated_at': '2026-12-11T04:27:08+00:00',
}


def test_line_fits_row_drops_the_nested_lines():
    (row,) = model.model_rows('line_fits', [SYNC_FIT])
    assert list(row) == model.column_names('line_fits')
    assert row['spectrum_id'] == 24208 and row['fit_object_name'] == 'J001417.89-302306.8'
    assert 'lines' not in row and 'object_version' not in row and 'current_object_name' not in row
    assert row['dv'] is None      # a model column the row does not carry


def test_lines_rows_one_per_line_in_wavelength_order():
    rows = model.model_rows('lines', [SYNC_FIT])
    assert [r['line'] for r in rows] == ['Hbeta', 'OIII5007', 'OIII_doublet']     # missing wave_rest last
    assert all(list(r) == model.column_names('lines') for r in rows)
    assert {(r['spectrum_id'], r['spectrum_name'], r['fit_object_name']) for r in rows} == \
        {(24208, 'spurs_a2744_g140m_f100lp_1028', 'J001417.89-302306.8')}
    assert rows[2]['members'] == ['OIII4959', 'OIII5007'] and rows[0]['members'] is None
    assert rows[1]['flux'] == 3e-18 and rows[1]['wave_rest'] == 5008.24
    assert rows[0]['object_id'] is None       # lines.object_id: not carried by the line_fits wire row


def test_a_fit_without_lines_has_no_lines_rows():
    assert model.model_rows('lines', [{**SYNC_FIT, 'lines': {}}, {**SYNC_FIT, 'lines': None}]) == []


def _bands():
    return {'flux_unit': 'uJy', 'bands': {
        'f444w': {'flux': 5.3, 'flux_err': 0.014, 'wav': 4.416, 'wav_min': 3.8, 'wav_max': 5.1},
        'f090w': {'flux': 1.4, 'flux_err': 0.027, 'wav': 0.904, 'wav_min': 0.79, 'wav_max': 1.02},
        'f162m': {'flux': 3.6, 'flux_err': 0.049},      # no pivot wavelength: no wav keys
    }}


# a cross-match row as the sync stream carries it (get_photometry_for_sync,
# with the object's id); the live mirror reads it, a release never does
EXPORT_MATCH = {
    'match_id': 25482, 'object_id': 9001, 'programs': ['primer'], 'field': 'uds',
    'catalog_name': 'UNICORN UDS v0.89', 'catalog_id': '25160', 'ra': 34.35, 'dec': -5.16,
    'match_distance_arcsec': 0.0114, 'photometry': _bands(), 'photo_z': None, 'photo_z_err_lo': None,
    'photo_z_err_hi': None, 'has_pz': False,
}


def test_catalog_matches_row_drops_the_bands():
    (row,) = model.model_rows('catalog_matches', [EXPORT_MATCH])
    assert list(row) == model.column_names('catalog_matches')
    assert row['match_id'] == 25482 and row['object_id'] == 9001 and row['programs'] == ['primer']
    assert 'photometry' not in row and 'flux_unit' not in row


def test_photometry_rows_long_one_per_band():
    rows = model.model_rows('photometry', [EXPORT_MATCH, {**EXPORT_MATCH, 'match_id': 25483, 'photometry': None}])
    assert [r['band'] for r in rows] == ['f090w', 'f444w', 'f162m']     # by wav, missing last
    assert all(list(r) == model.column_names('photometry') for r in rows)
    assert {(r['match_id'], r['object_id']) for r in rows} == {(25482, 9001)}
    assert rows[0]['flux'] == 1.4 and rows[0]['flux_err'] == 0.027
    assert all('wav' not in r and 'flux_unit' not in r for r in rows)


def test_photometry_from_a_sync_row_has_no_object_id():
    sync = {k: v for k, v in EXPORT_MATCH.items() if k not in ('object_id', 'programs', 'ra', 'dec')}
    sync['object_name'] = 'J021724.49-050936.5'
    rows = model.model_rows('photometry', [sync])
    assert len(rows) == 3 and all(r['object_id'] is None for r in rows)


def test_a_wide_table_has_a_column_per_key_and_field():
    # (no table of today's model is wide; the recipe is the model's, so it is tested on its own)
    spec = {'path': ['photometry', 'bands'], 'order_by': None,
            'fields': [{'name': 'flux', 'type': 'float64', 'unit': 'uJy', 'description': 'x'}]}
    t = {**model.table('catalog_matches'), 'release': {'stream': 'x', 'wide': spec}}
    other = {**EXPORT_MATCH, 'match_id': 25483,
             'photometry': {'flux_unit': 'uJy', 'bands': {'f200w': {'flux': 2.0, 'flux_err': 0.1, 'wav': 1.99}}}}
    from unittest import mock
    with mock.patch.object(model, 'table', lambda name: t):
        rows = model.model_rows('w', [EXPORT_MATCH, other])
        bands = model.wide_keys('w', [EXPORT_MATCH, other])
        assert bands == ['f090w', 'f162m', 'f200w', 'f444w']        # order_by is null: by name
        assert list(rows[0])[-4:] == [f'{b}_flux' for b in bands]
        assert rows[0]['f444w_flux'] == 5.3 and rows[0]['f200w_flux'] is None
    assert model.wide_keys('photometry', [EXPORT_MATCH]) == []


def test_unknown_keys_are_the_ones_the_model_does_not_mention():
    assert model.unknown_keys('line_fits', [SYNC_FIT]) == [
        'created_at', 'current_object_name', 'field', 'fit_updated_at', 'updated_at']
    assert model.unknown_keys('lines', model.shape('lines', [SYNC_FIT])) == []


def test_group_builds_mosaics_from_the_file_list():
    files = [
        {'path': 'a/sci.fits', 'size_bytes': 10, 'field': 'uds', 'telescope': 'JWST',
         'mosaics': [{'instrument': 'nircam', 'tile': 'A', 'filter': 'f444w', 'pixel_scale': '30mas',
                      'extension': 'sci', 'epoch': None}]},
        {'path': 'a/err.fits', 'size_bytes': 5, 'field': 'uds', 'telescope': 'JWST',
         'mosaics': [{'instrument': 'nircam', 'tile': 'A', 'filter': 'f444w', 'pixel_scale': '30mas',
                      'extension': 'err', 'epoch': None}]},
        {'path': 'other.json', 'size_bytes': 1},
    ]
    (row,) = model.shape('mosaics', files)
    assert row['sci_path'] == 'a/sci.fits' and row['err_path'] == 'a/err.fits'
    assert row['size_bytes'] == 15 and row['telescope'] == 'JWST'
    (m,) = model.project('mosaics', [row])
    assert list(m) == model.column_names('mosaics') and m['sci_path'] == 'a/sci.fits' and m['wht_path'] is None


def test_project_reads_release_from_keys():
    (p,) = model.model_rows('pointings', [{'observation': 'obs1', 'pointing_id': 1, 'ra_center': 150.1,
                                           'dec_center': 2.2, 'msametid': 7, 'pa_aper': 45.0}])
    assert (p['ra'], p['dec'], p['msa_metadata_id'], p['position_angle']) == (150.1, 2.2, 7, 45.0)
    assert 'ra_center' not in p


def test_model_rows_are_json_and_sqlite_ready():
    rows = model.model_rows('lines', [SYNC_FIT])
    cols = model.columns('lines')
    stored = [[model.sqlite_value(c.type, r[c.name]) for c in cols] for r in rows]
    assert json.loads(stored[2][[c.name for c in cols].index('members')]) == ['OIII4959', 'OIII5007']

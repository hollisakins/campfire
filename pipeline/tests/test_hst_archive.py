"""HST's archive side (``hst/archive.py``): what ``discover`` finds and what
``download --field`` fetches, against a stand-in for the catalog."""

import types

import pytest
from astropy.table import Table

from campfire_pipeline.hst import archive
from campfire_pipeline.imaging import discover


def _polygon(ra, dec, half=0.02):
    return (f'POLYGON {ra - half} {dec - half} {ra + half} {dec - half} '
            f'{ra + half} {dec + half} {ra - half} {dec + half}')


def _row(name, band, ra=150.0, dec=2.0, proposal='14096', kind='image'):
    return {'observationid': name, 'prpid': proposal, 'enrbandpassname': band,
            'timmin': '57311.4', 'timexposure': '453.0',
            'dataproducttype': kind, 'posboundsstcs': _polygon(ra, dec)}


ROWS = [
    _row('jczgn1biq', 'F814W'),
    _row('jczgn1bmq', 'CLEAR1L;F814W'),
    _row('jczgn1b3q', 'F435W'),
    _row('jczgn3aaq', 'F606W;POL0V'),
    _row('jczgn1zzq', 'G800L', kind='spectrum'),
    _row('jbkz01abq', 'F606W', proposal='12166'),
    _row('jbkz02abq', 'F606W', ra=151.5, proposal='12166'),   # elsewhere
]


class Catalog:
    """Answers the three queries the module makes."""

    def __init__(self, rows=ROWS, no_raw=()):
        self.rows, self.no_raw, self.asked = rows, set(no_raw), []

    def __call__(self, adql):
        self.asked.append(adql)
        if 'caomartifact' in adql:
            return [{'observationid': r['observationid'],
                     'productfilename': f"{r['observationid']}_{suffix}.fits",
                     'datauri': f"mast:HST/product/{r['observationid']}_{suffix}.fits",
                     'contentlength': '1000'}
                    for r in self.rows for suffix in ('raw', 'spt_raw')
                    if f"'{r['observationid']}'" in adql
                    and r['observationid'] not in self.no_raw]
        if 'LIKE \'jczg%\'' in adql:
            return [r for r in self.rows
                    if r['observationid'].startswith('jczg')]
        return list(self.rows)


def _field(tmp_path, files=('jczgn1*',), skip=(), filters=('f814w',)):
    return types.SimpleNamespace(
        name='test', instrument='acswfc', files=list(files), skip=list(skip),
        filters=list(filters), file_prefix='j', pid_hint='a hint',
        pids=sorted({g[1:4] for g in files}),
        raw_root=str(tmp_path / 'raw' / 'acswfc'))


def test_the_filter_of_a_catalog_row_is_the_raw_trees():
    assert archive.filter_of({'enrbandpassname': 'CLEAR1L;F814W'}) == 'f814w'
    assert archive.filter_of({'enrbandpassname': 'F160W'}) == 'f160w'
    assert archive.filter_of({'enrbandpassname': 'F606W;POL0V'}) == 'f606w+pol0v'
    assert archive.filter_of({'enrbandpassname': 'CLEAR1L;CLEAR2L'}) == 'clear'


def test_discover_finds_the_images_on_the_cone_by_proposal(tmp_path):
    catalog = Catalog()
    field = _field(tmp_path)
    found = archive.search(field, discover.cone(150.0, 2.0, 3.0), tap=catalog)
    assert "o.collection = 'HST'" in catalog.asked[0]
    assert "o.insname LIKE 'ACS/WFC'" in catalog.asked[0]
    assert 'p.calibrationlevel = 1' in catalog.asked[0]
    # no spectrum, nothing off the cone
    assert [f.name for f in found] == [
        'jbkz01abq', 'jczgn1b3q', 'jczgn1biq', 'jczgn1bmq', 'jczgn3aaq']
    by_name = {f.name: f for f in found}
    assert by_name['jczgn1bmq'].filter == 'f814w'
    assert by_name['jczgn1biq'].program == '14096'
    assert by_name['jczgn1biq'].date == '2015-10-16'
    # the glob that takes an exposure is its visit's: a program can be a
    # survey of many targets
    assert by_name['jbkz01abq'].glob == 'jbkz01*'
    summary = {s['program']: s for s in discover.summarize(field, found)}
    assert summary['12166']['config'] == '-'
    assert summary['12166']['globs'] == ['jbkz01*']
    assert summary['14096']['globs'] == ['jczgn1*', 'jczgn3*']
    lines = discover.report(field, discover.cone(150.0, 2.0, 3.0), found)
    assert '  files = ["jczgn1*", "jbkz01*"]' in lines
    assert summary['14096']['config'] == '3 of 4'


def test_download_fetches_what_the_field_selects_and_is_not_on_disk(tmp_path):
    field = _field(tmp_path, skip=('jczgn1bmq',), filters=('f814w', 'f435w'))
    on_disk = tmp_path / 'raw' / 'acswfc' / 'czg' / 'f435w' / 'jczgn1b3q_raw.fits'
    on_disk.parent.mkdir(parents=True)
    on_disk.write_bytes(b'x' * 1000)
    fetched = []

    def fetch(files, token=None, workers=4, desc=''):
        fetched.extend(files)
        return 0

    catalog = Catalog()
    assert archive.download_field(field, tap=catalog, fetch=fetch) == 0
    assert "LIKE 'jczg%'" in catalog.asked[0]
    # in the field's filters, taken by `files`, not skipped, not on disk
    assert [f['filename'] for f in fetched] == ['jczgn1biq_raw.fits']
    assert fetched[0]['uri'] == 'mast:HST/product/jczgn1biq_raw.fits'
    assert fetched[0]['_path'] == (tmp_path / 'raw' / 'acswfc' / 'czg'
                                   / 'f814w' / 'jczgn1biq_raw.fits')
    manifest = Table.read(tmp_path / 'raw' / 'acswfc' / 'czg' / 'manifest.ecsv',
                          format='ascii.ecsv')
    assert list(manifest['filename']) == ['jczgn1b3q_raw.fits',
                                          'jczgn1biq_raw.fits']
    assert list(manifest['filter']) == ['f435w', 'f814w']
    assert str(manifest['s_region'][0]).startswith('POLYGON ICRS 149.98')
    assert str(manifest['date_obs'][0]).startswith('2015-10-16')

    # a dry run fetches and writes nothing
    fetched.clear()
    field = _field(tmp_path, filters=('f814w',))
    archive.download_field(field, dry_run=True, tap=Catalog(), fetch=fetch)
    assert fetched == []


def test_an_exposure_without_a_raw_file_and_a_field_without_a_program(tmp_path):
    fetched = []
    archive.download_field(
        _field(tmp_path), tap=Catalog(no_raw={'jczgn1biq'}),
        fetch=lambda files, **k: fetched.extend(files) or 0)
    assert [f['filename'] for f in fetched] == ['jczgn1bmq_raw.fits']
    field = _field(tmp_path)
    field.pids = []
    with pytest.raises(ValueError, match='no `files` glob names a program'):
        archive.download_field(field, tap=Catalog())


def test_wfc3ir_asks_for_the_persistence_predictions(tmp_path):
    rows = [_row('iczgn2cbq', 'F160W'), _row('iczgn4qhq', 'F160W')]
    field = _field(tmp_path, files=('iczgn*',), filters=('f160w',))
    field.instrument, field.file_prefix = 'wfc3ir', 'i'
    field.raw_root = str(tmp_path / 'raw' / 'wfc3ir')

    class Ir(Catalog):
        def __call__(self, adql):
            self.asked.append(adql)
            if 'caomartifact' in adql:
                return Catalog.__call__(self, adql)
            return list(self.rows)

    asked = []

    def predictions(by_proposal, raw_root, dry_run=False, log=print):
        asked.append((by_proposal, raw_root, dry_run))
        return {'present': 0, 'fetched': 1,
                'missing': {'iczgn4qhq': 'answered HTTP 403'}}

    failed = archive.download_field(
        field, tap=Ir(rows), fetch=lambda files, **k: 0,
        predictions=predictions)
    # a prediction the archive does not hand over is not a failed download
    assert failed == 0
    assert asked == [({'14096': ['iczgn2cbq', 'iczgn4qhq']},
                      field.raw_root, False)]
    assert "o.insname LIKE 'WFC3/IR'" in archive._where(field)

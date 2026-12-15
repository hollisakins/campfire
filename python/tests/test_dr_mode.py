"""``Campfire(dr=...)`` (P5-1): a release is read from its local store and
never falls back to the live service."""
from __future__ import annotations

import sqlite3
from unittest.mock import patch

import numpy as np
import pytest
from astropy.io import fits

from campfire.client import Campfire
from campfire.db.store import LocalStore
from campfire.dr_store import open_store
from campfire.exceptions import DRModeError

from .release_tree import TAG, FakeServer, pull

SPEC = 'ceers2_prism_clear_80041'
SPEC_KEY = 'data/products/nirspec/ceers2/ceers2_prism_clear_80041_spec.fits'


@pytest.fixture
def release_tree(tmp_path):
    """A pulled release under <root>/dr/<tag>/ (what load_release leaves)."""
    pull(tmp_path, FakeServer(authors=[{'name': 'Ada Lovelace'}]))
    return tmp_path


@pytest.fixture
def no_session():
    """The live session must never be built in release mode."""
    with patch('campfire.client.APISession', side_effect=AssertionError('APISession built in dr mode')) as m:
        yield m


def test_opens_the_release_store_without_credentials(release_tree, no_session):
    cf = Campfire(dr=TAG, data_dir=release_tree)
    assert cf.is_local and cf.dr == TAG
    assert cf.release['doi'] == '10.5281/zenodo.42' and cf.release['tag'] == TAG
    no_session.assert_not_called()


def test_a_release_not_on_this_machine_fails_closed(tmp_path, no_session):
    with pytest.raises(DRModeError, match=f'campfire pull spec --dr {TAG}'):
        Campfire(dr=TAG, data_dir=tmp_path)


def test_a_store_of_another_client_is_rebuilt_offline(release_tree, no_session):
    db = release_tree / 'dr' / TAG / 'meta' / 'campfire.db'
    conn = sqlite3.connect(str(db))
    conn.execute("UPDATE _meta SET value = '0' WHERE key = 'release_store_layout'")
    conn.commit()
    conn.close()
    with patch('requests.Session.request', side_effect=AssertionError('network')), \
            patch('requests.get', side_effect=AssertionError('network')):
        cf = Campfire(dr=TAG, data_dir=release_tree)
        assert len(cf.query_objects()) == 3


def test_a_data_model_the_client_does_not_read_names_both(release_tree, no_session):
    import json
    root = release_tree / 'dr' / TAG
    rj = json.loads((root / 'release.json').read_text())
    rj.update(data_model='spectroscopy/7', install='pip install campfire-jwst==7.0.0')
    (root / 'release.json').write_text(json.dumps(rj))
    with pytest.raises(DRModeError, match=r'data model spectroscopy/7; this client reads .*spectroscopy/1 '
                                          r'\(pip install campfire-jwst==7.0.0\)'):
        Campfire(dr=TAG, data_dir=release_tree)


def test_queries_answer_from_the_store_and_carry_the_channel(release_tree, no_session):
    cf = Campfire(dr=TAG, data_dir=release_tree)
    objs = cf.query_objects(redshift_range=(7, 12))
    assert sorted(objs['object_name']) == ['J123646.96+621656.9', 'J141855.81+524529.1']
    assert objs.meta['channel'] == 'dr' and objs.meta['release'] == TAG
    spec = cf.query_spectra(gratings=['g395h'])
    assert list(spec['spectrum_name']) == ['go1871_g395h_f290lp_1032'] and spec.meta['channel'] == 'dr'
    assert list(spec['spectrum_id']) == [145280]
    obj = cf.get_object('J141855.81+524529.1')
    assert obj.object_name == 'J141855.81+524529.1' and obj.object_id == 48
    assert cf.get_spectrum(SPEC)['fits_path'] == SPEC_KEY
    # a release carries no photometry: an object has none, and a photometry filter is refused
    assert obj.photometry is None
    for query in (cf.query_objects, cf.query_spectra):
        with pytest.raises(DRModeError, match=f'photometry is not part of release {TAG}'):
            query(has_photometry=True)
    with pytest.raises(DRModeError, match='photometry'):
        list(cf.iter_objects(has_photometry=False))
    assert len(cf.query_objects(sort='photo_z')) == len(cf.query_objects())
    empty = cf.query_objects(redshift_range=(20, 30))
    assert len(empty) == 0 and empty.meta['channel'] == 'dr'


def test_live_tables_say_live():
    with patch('campfire.client.APISession') as MockSession:
        MockSession.return_value.base_url = 'https://t/api/v1'
        with patch('campfire.client.APIClient') as MockApi:
            MockApi.return_value.query_objects.return_value = ([], {})
            with pytest.warns(UserWarning):
                cf = Campfire(data_dir='/nonexistent/campfire-root')
            assert cf.dr is None and cf.release is None
            assert cf.query_objects().meta['channel'] == 'live'


def test_lines_drop_stale_fits_by_default_on_a_release(release_tree, no_session):
    cf = Campfire(dr=TAG, data_dir=release_tree)
    # every fit of the golden release is stale (its redshift or its spectrum moved since)
    t = cf.query_lines()
    assert len(t) == 0 and t.meta['channel'] == 'dr'
    both = cf.query_lines(exclude_stale=False)
    assert sorted(both['spectrum_name']) == [SPEC, 'go1871_g235h_f170lp_1032', 'go1871_g395h_f290lp_1032']
    assert 'f_NIV1486' in both.colnames


def test_the_live_client_keeps_stale_fits_by_default(tmp_path):
    (tmp_path / 'meta').mkdir()
    store = LocalStore(tmp_path / 'meta' / 'campfire.db')
    store.upsert_line_fits([
        {'spectrum_id': 1, 'spectrum_name': 's1', 'z_quality': 4, 'lines': {}, 'stale_redshift': True},
    ])
    store.close()
    with patch('campfire.client.APISession') as MockSession:
        MockSession.return_value.base_url = 'https://t/api/v1'
        cf = Campfire(data_dir=tmp_path)
        assert list(cf.query_lines()['spectrum_name']) == ['s1']


@pytest.mark.parametrize('call', [
    lambda cf: cf.query_objects(remote=True),
    lambda cf: cf.query_spectra(remote=True),
    lambda cf: cf.query_objects(q={'and': []}),
    lambda cf: list(cf.iter_spectra(remote=True)),
    lambda cf: cf.sync(),
    lambda cf: cf.download(observations=['ceers2']),
    lambda cf: cf.get_spectrum_data(SPEC),
    lambda cf: cf.get_cutout('J141855.81+524529.1'),
])
def test_every_live_branch_fails_closed(release_tree, no_session, call):
    cf = Campfire(dr=TAG, data_dir=release_tree)
    with pytest.raises(DRModeError):
        call(cf)


def test_imaging_is_refused_even_when_the_shared_cache_holds_the_file(release_tree, no_session, monkeypatch):
    # the cutout cache under the data root is shared with live clients: a
    # release client must refuse before reading it, or live imagery leaks
    monkeypatch.setenv('CAMPFIRE_ROOT', str(release_tree))
    name = 'J141855.81+524529.1'
    cache = release_tree / 'cutouts'
    cache.mkdir()
    (cache / f'{name}_fov5.png').write_bytes(b'live png')
    (cache / f'{name}_fov5_shutters.png').write_bytes(b'live png')
    cf = Campfire(dr=TAG, data_dir=release_tree)
    for call in (lambda: cf.get_cutout(name), lambda: cf.get_shutters(name),
                 lambda: cf.get_fits_cutout('egs', 214.73, 52.76), lambda: cf.get_cutout_figure('egs', 214.73, 52.76),
                 lambda: cf.get_shutters_region(name), lambda: cf.plot_cutout(name)):
        with pytest.raises(DRModeError, match='live products'):
            call()


def test_metadata_comes_from_the_store(release_tree, no_session):
    cf = Campfire(dr=TAG, data_dir=release_tree)
    assert cf.get_fields() == ['a2744', 'egs', 'goods-n']
    assert cf.get_gratings() == ['G235H', 'G395H', 'PRISM']
    assert cf.get_observations() == ['castellano3073_p10', 'ceers2', 'go1871']
    assert list(cf.get_programs()['program_slug']) == ['castellano3073', 'ceers', 'go_1871']
    meta = cf.get_metadata()
    assert meta['doi'] == '10.5281/zenodo.42' and meta['fields'] == ['a2744', 'egs', 'goods-n']
    assert len(cf.get_tags()) == 0


def _write_spectrum_fits(path):
    wave = np.linspace(1.0, 5.0, 10)
    cols = [fits.Column(name='wave', format='D', array=wave),
            fits.Column(name='flux', format='D', array=np.ones(10)),
            fits.Column(name='err', format='D', array=np.ones(10) * 0.1)]
    hdu = fits.BinTableHDU.from_columns(cols, name='SPEC1D')
    fits.HDUList([fits.PrimaryHDU(), hdu]).writeto(path)


def test_open_spectrum_reads_the_release_tree_and_never_the_service(release_tree, no_session):
    cf = Campfire(dr=TAG, data_dir=release_tree)
    with pytest.raises(DRModeError, match=f'campfire pull spec --dr {TAG}'):
        cf.open_spectrum(SPEC)
    # the pull lands the file and records it on the storage row
    root = release_tree / 'dr' / TAG
    rel = 'nirspec/ceers2/ceers2_prism_clear_80041_spec.fits'
    dest = root / 'products' / rel
    dest.parent.mkdir(parents=True)
    _write_spectrum_fits(dest)
    store = open_store(root)
    store.mark_object_synced(SPEC_KEY, rel, store.get_spectrum(SPEC)['file_hash'], 10, 1.0)
    store.close()
    cf = Campfire(dr=TAG, data_dir=release_tree)
    sd = cf.open_spectrum(SPEC)
    assert sd.spectrum_name == SPEC and len(sd.wavelength) == 10

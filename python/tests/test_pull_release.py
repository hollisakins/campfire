"""``campfire pull spec --dr`` and ``campfire dr list`` (P5-2)."""
from __future__ import annotations

from unittest.mock import patch

from click.testing import CliRunner

import campfire.cli as main_cli
from campfire.db.store import LocalStore
from campfire.sync import download_objects


class _PresignApi:
    def __init__(self):
        self.calls = []

    def presign_keys(self, keys, dr=None):
        self.calls.append((list(keys), dr))
        return {}


def test_download_objects_presigns_under_the_release(tmp_path):
    store = LocalStore(tmp_path / 'meta' / 'campfire.db')
    store.upsert_storage_objects([
        {'storage_key': 'spectra/obs/obs_prism_t1_spec.fits', 'content_hash': 'sha256:stamped',
         'product_type': 'nirspec_spec', 'status': 'active', 'observation': 'obs', 'spectrum_name': 'obs_prism_t1'},
    ])
    api = _PresignApi()
    stats = download_objects(api, ['obs'], ['nirspec_spec'], store, tmp_path / 'products', dr='DR-t')
    assert api.calls == [(['spectra/obs/obs_prism_t1_spec.fits'], 'DR-t')]
    assert stats['to_download'] == 1 and stats['unauthorized'] == 1
    store.close()


def test_api_client_presign_carries_the_release_tag():
    from campfire.api.client import APIClient

    class S:
        def __init__(self):
            self.calls = []

        def post(self, path, json=None, timeout=None):
            self.calls.append((path, json))

            class R:
                status_code = 200
                def json(self_inner): return {'urls': {'k': 'u'}}
                def raise_for_status(self_inner): pass
            return R()

    s = S()
    api = APIClient.__new__(APIClient)
    api._session = s
    assert api.presign_keys(['k'], dr='DR2026.1') == {'k': 'u'}
    assert s.calls == [('/storage/presign?dr=DR2026.1', {'keys': ['k']})]
    api.presign_keys(['k'])
    assert s.calls[-1][0] == '/storage/presign'


def test_pull_dr_refuses_non_finals_and_stale():
    runner = CliRunner()
    for args in (['pull', 'spec', '--dr', 'DR-t', '--products', 'spectra,exposures'],
                 ['pull', 'im', '--dr', 'DR-t', '--products', 'exposures']):
        res = runner.invoke(main_cli.cli, args)
        assert res.exit_code == 2 and 'holds its finals' in res.output, (args, res.output)
    res = runner.invoke(main_cli.cli, ['pull', '--stale', 'spec', '--dr', 'DR-t'])
    assert res.exit_code == 2 and 'span every modality' in res.output


def test_pull_dr_loads_the_release_then_lists_it_without_a_selection(tmp_path, monkeypatch):
    from .release_tree import TAG, FakeServer
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    server = FakeServer()
    root = tmp_path / 'dr' / TAG
    with patch('campfire.cli._reader_session', return_value=server) as session, \
            patch('campfire.dr_store._default_fetch', side_effect=server.fetch):
        res = CliRunner().invoke(main_cli.cli, ['pull', 'spec', '--dr', TAG])
        assert res.exit_code == 0, res.output
        assert server.fetches == [server.location] and 'store built from the release bundle' in res.output
        assert f'Release {TAG}: 3 observation(s)' in res.output and 'ceers2' in res.output
        # a dry run of a selection plans against the release store's rows (the finals)
        res = CliRunner().invoke(main_cli.cli, ['pull', 'spec', '--dr', TAG, '--obs', 'go1871', '--dry-run'])
        assert res.exit_code == 0, res.output
        assert 'store up to date (bundle verified)' in res.output
        assert 'would fetch 2 file(s)' in res.output and str(root / 'products') in res.output
        res = CliRunner().invoke(main_cli.cli, ['pull', 'spec', '--dr', TAG, '--obs', 'nope'])
        assert res.exit_code == 1 and f'not in release {TAG}' in res.output
        assert server.fetches == [server.location]
        assert session.call_count == 3


def test_pull_dr_fetches_the_bytes_from_the_release_s_own_addresses(tmp_path, monkeypatch):
    from .release_tree import TAG, FakeServer
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    server = FakeServer()
    got = []

    def fake_download(obj, url, products_dir, session):
        got.append((obj['storage_key'], url, obj['content_hash']))
        return {'storage_key': obj['storage_key'], 'local_path': 'x', 'local_file_hash': obj['content_hash'],
                'local_file_size': 1, 'local_file_mtime': 1.0}

    # signed out, from a server that serves a release's data signed out
    # (release_data_signed_out() open): this session is the reader's without an account
    with patch('campfire.cli._reader_session', return_value=server), \
            patch('campfire.dr_store.SignedOutSession', FakeServer), \
            patch('campfire.dr_store._default_fetch', side_effect=server.fetch), \
            patch('campfire.sync._download_and_verify_key', side_effect=fake_download):
        res = CliRunner().invoke(main_cli.cli, ['pull', 'spec', '--dr', TAG, '--obs', 'ceers2', '--yes'])
        assert res.exit_code == 0, res.output
    key = 'data/products/nirspec/ceers2/ceers2_prism_clear_80041_spec.fits'
    assert [g[0] for g in got] == [key]
    assert got[0][1].startswith('https://download.campfire-jwst.org/public/') and got[0][2].startswith('sha256:')
    assert f'Release {TAG}: 1 file(s) fetched' in res.output
    # no presign, no account: nothing but the files route and the bundle route was asked
    assert all(c.endswith('/files') or '/api/dr/bundle' in c for c in server.calls)


def test_a_machine_without_a_login_reads_releases_signed_out():
    from campfire.dr_store import SignedOutSession
    with patch('campfire.dr_store.has_credentials', return_value=False):
        s = main_cli._reader_session('https://t/api/v1')
        assert isinstance(s, SignedOutSession) and 'Authorization' not in s.session.headers
    with patch('campfire.dr_store.has_credentials', return_value=True), patch('campfire.cli.APISession') as M:
        assert main_cli._reader_session('https://t/api/v1') is M.return_value


def test_dr_list_signed_out_on_a_server_that_wants_a_login(monkeypatch):
    from campfire.dr_store import SignedOutSession
    from campfire.exceptions import AuthenticationError

    class Api:
        def __init__(self, *a, **k):
            pass

        def list_releases(self):
            raise AuthenticationError('Invalid or expired token.')

    with patch('campfire.cli._reader_session', return_value=SignedOutSession(base_url='https://t/api/v1')), \
            patch('campfire.cli.APIClient', Api):
        res = CliRunner().invoke(main_cli.cli, ['dr', 'list'])
        assert res.exit_code == 1
        assert res.output == '✗ Not logged in. Data releases need a CAMPFIRE account.\n  Run: campfire login\n'


class _RefusingServer:
    """A server whose release data needs an account (the default): every
    release route answers a signed-out request with a 401."""
    base_url = 'https://campfire.example/api/v1'

    def __init__(self):
        self.calls = []

    def get(self, path, **kw):
        import requests
        self.calls.append(path)

        class R:
            status_code = 401
            headers = {}

            def json(self):
                return {'error': 'Invalid or missing authentication'}

            def raise_for_status(self):
                raise requests.HTTPError('401', response=self)
        return R()


def test_pull_dr_signed_out_from_a_server_that_wants_an_account(tmp_path, monkeypatch):
    from .release_tree import TAG
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    server = _RefusingServer()
    with patch('campfire.cli._reader_session', return_value=server), \
            patch('campfire.dr_store.SignedOutSession', _RefusingServer), \
            patch('campfire.dr_store._default_fetch', side_effect=AssertionError('no bundle is fetched')):
        res = CliRunner().invoke(main_cli.cli, ['pull', 'spec', '--dr', TAG, '--all', '--yes'])
    assert res.exit_code == 1, res.output
    assert '✗ Not logged in. Data releases need a CAMPFIRE account. Run: campfire login' in res.output
    assert server.calls == [f'/dr/{TAG}/files']
    # nothing written: no release directory at all
    assert not (tmp_path / 'dr').exists()


def test_pull_dr_signed_in_fetches_every_file_presigned(tmp_path, monkeypatch):
    """A release's data needs an account: a signed-in pull asks the
    release-aware presign for every file (the public release's too) and
    fetches the links it gets with no credential, never the public
    addresses (which answer a signed-out request with a 401)."""
    from .release_tree import TAG, FakeServer
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    server = FakeServer()
    got = []

    def fake_download(obj, url, products_dir, session):
        got.append((obj['storage_key'], url, session.headers.get('Authorization')))
        return {'storage_key': obj['storage_key'], 'local_path': 'x', 'local_file_hash': obj['content_hash'],
                'local_file_size': 1, 'local_file_mtime': 1.0}

    with patch('campfire.cli._reader_session', return_value=server), \
            patch('campfire.dr_store._default_fetch', side_effect=server.fetch), \
            patch('campfire.sync._download_and_verify_key', side_effect=fake_download):
        res = CliRunner().invoke(main_cli.cli, ['pull', 'spec', '--dr', TAG, '--obs', 'ceers2', '--yes'])
        assert res.exit_code == 0, res.output
    key = 'data/products/nirspec/ceers2/ceers2_prism_clear_80041_spec.fits'
    assert got == [(key, f'https://osn.example/presigned/{key}', None)]
    assert f'/storage/presign?dr={TAG}' in server.calls
    assert f'Release {TAG}: 1 file(s) fetched' in res.output


def test_a_pulled_release_opens_with_no_credential_and_no_network(tmp_path, monkeypatch):
    from campfire.client import Campfire
    from .release_tree import TAG, pull
    pull(tmp_path)
    monkeypatch.delenv('CAMPFIRE_API_KEY', raising=False)
    with patch('requests.Session.request', side_effect=AssertionError('network')), \
            patch('socket.socket.connect', side_effect=AssertionError('network')), \
            patch('campfire.auth.tokens.TokenManager', side_effect=AssertionError('credentials')):
        cf = Campfire(dr=TAG, data_dir=tmp_path)
        assert len(cf.query_spectra()) == 4
        assert '10.5281/zenodo.42' in cf.cite()


def test_dr_list_prints_the_releases(monkeypatch):
    class Api:
        def __init__(self, *a, **k):
            pass

        def list_releases(self):
            return [{'tag': 'DR2026.1', 'state': 'published', 'frozen_at': '2026-10-01T00:00:00Z',
                     'published_at': '2026-10-05T00:00:00Z', 'counts': {'spectra': 81420}, 'doi': '10.1/x'}]

    with patch('campfire.cli.APISession'), patch('campfire.cli.APIClient', Api):
        res = CliRunner().invoke(main_cli.cli, ['dr', 'list'])
        assert res.exit_code == 0, res.output
        assert 'DR2026.1' in res.output and '2026-10-05' in res.output and '81420' in res.output and '10.1/x' in res.output
        res = CliRunner().invoke(main_cli.cli, ['dr', 'list', '--json'])
        assert '"tag": "DR2026.1"' in res.output


def test_identify_command_prints_one_line_per_file(tmp_path, monkeypatch):
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    f = tmp_path / 'a.bin'
    f.write_bytes(b'abc')

    class Api:
        def __init__(self, *a, **k):
            pass

        def identify_files(self, files):
            return [{'releases': [{'tag': 'DR2026.1', 'current': True, 'byte_state': 'stamped',
                                   'spectrum_name': 'obs_prism_t1'}], 'live': [], 'collected': []}]

    with patch('campfire.cli.APISession'), patch('campfire.cli.APIClient', Api):
        res = CliRunner().invoke(main_cli.cli, ['identify', str(f)])
        assert res.exit_code == 0, res.output
        assert 'a.bin' in res.output and 'in DR2026.1, still current' in res.output and '[obs_prism_t1]' in res.output
        res = CliRunner().invoke(main_cli.cli, ['identify', '--offline', str(f)])
        assert 'the server was not asked' in res.output

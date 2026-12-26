"""An account that reads the data releases gets the newest one wherever it
names none: ``Campfire()``, ``campfire sync``, ``campfire pull``."""
from __future__ import annotations

import warnings
from unittest.mock import patch

import pytest
import requests
from click.testing import CliRunner

import campfire.cli as main_cli
from campfire.client import Campfire
from campfire.db.store import LocalStore
from campfire.exceptions import AuthenticationError, DRModeError, NotFoundError

from .release_tree import TAG, FakeServer, pull

NAME = 'J141855.81+524529.1'


@pytest.fixture
def server(tmp_path, monkeypatch):
    """The server of an account that reads the releases, signed in on this machine."""
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    server = FakeServer()
    server.snapshot = {}
    with patch('campfire.client.APISession', return_value=server), \
            patch('campfire.cli.APISession', return_value=server), \
            patch('campfire.cli._reader_session', return_value=server), \
            patch('campfire.cli._check_client_version'), \
            patch('campfire.dr_store._default_fetch', side_effect=server.fetch):
        yield server


def run(*args):
    return CliRunner().invoke(main_cli.cli, list(args))


def live_db(root):
    return root / 'meta' / 'campfire.db'


def test_campfire_reads_the_newest_release_and_says_which(server, tmp_path, capsys):
    pull(tmp_path, server)
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        cf = Campfire()
    assert cf.dr == TAG and cf.is_local and len(cf.query_objects()) == 3
    assert capsys.readouterr().err == f'Reading data release {TAG}.\n'


def test_before_a_sync_it_says_how_to_get_the_release_and_sync_does(server, tmp_path, capsys):
    cf = Campfire()
    assert cf.dr == TAG and not cf.is_local and 'run cf.sync()' in capsys.readouterr().err
    for call in (cf.query_objects, cf.query_spectra, cf.get_metadata, cf.get_tags, lambda: cf.get_object(NAME)):
        with pytest.raises(DRModeError, match='not on this machine yet'):
            call()
    assert cf.sync() == {'release': TAG, 'stale_count': 0, 'observations': 3, 'objects': 3, 'spectra': 4}
    assert cf.is_local and len(cf.query_objects()) == 3 and cf.get_object(NAME).object_name == NAME
    assert not live_db(tmp_path).exists()


def test_a_newer_release_is_read_once_it_is_synced(server, tmp_path, capsys):
    pull(tmp_path, server)
    server.latest = 'nirspec-v0.2'
    assert Campfire().dr == TAG
    assert 'The newest is nirspec-v0.2' in capsys.readouterr().err


def test_a_withdrawn_release_on_this_machine_gives_way(server, tmp_path):
    pull(tmp_path, server)
    record = tmp_path / 'dr' / 'nirspec-v0.2' / 'release.json'
    record.parent.mkdir()
    record.write_text('{"tag": "nirspec-v0.2", "scope": "nirspec", "published_at": "2027-01-01T00:00:00Z"}')
    assert Campfire().dr == TAG


def test_offline_it_reads_the_release_on_this_machine(server, tmp_path):
    down = patch('campfire.client.APIClient.whoami', side_effect=requests.ConnectionError)
    with down, pytest.warns(UserWarning, match='No local CAMPFIRE catalog'):
        assert Campfire().dr is None
    pull(tmp_path, server)
    with down:
        assert Campfire().dr == TAG
    # a refused login is not a missing connection
    with patch('campfire.client.APIClient.whoami', side_effect=AuthenticationError('expired')), \
            pytest.warns(UserWarning):
        assert Campfire().dr is None


@pytest.mark.parametrize('says', [True, None])
def test_an_account_that_reads_live_does_so_with_a_release_on_disk(server, tmp_path, says):
    pull(tmp_path, server)
    server.reads_live = says          # None: a server from before the field
    with pytest.warns(UserWarning, match='No local CAMPFIRE catalog'):
        assert Campfire().dr is None


def test_a_synced_catalog_is_read_without_asking_the_server(server, tmp_path):
    live_db(tmp_path).parent.mkdir()
    store = LocalStore(live_db(tmp_path))
    store.upsert_objects([{'object_id': 1, 'object_name': 'A', 'field': 'cosmos', 'ra': 1.0, 'dec': 2.0, 'programs': []}])
    store.close()
    assert Campfire().dr is None and server.calls == []


def test_the_empty_tables_of_a_failed_sync_are_not_the_catalog(server, tmp_path):
    live_db(tmp_path).parent.mkdir()
    LocalStore(live_db(tmp_path)).close()
    pull(tmp_path, server)
    assert Campfire().dr == TAG
    server.reads_live = True
    with pytest.warns(UserWarning, match='never synced'):
        assert not Campfire().is_local


def test_sql_runs_on_the_server_and_what_a_release_lacks_is_named(server, tmp_path):
    pull(tmp_path, server)
    answer = {'catalog': TAG, 'columns': [{'name': 'n', 'type': 'bigint'}], 'rows': [[3]], 'truncated': False}
    with patch('campfire.client.APIClient.sql', return_value=answer):
        t = Campfire().sql('SELECT count(*) AS n FROM objects')
    assert t['n'][0] == 3 and t.meta['release'] == TAG
    with pytest.raises(DRModeError, match=r'Use Campfire\(\)\.sql'):
        Campfire(dr=TAG).sql('SELECT 1')
    for cf in (Campfire(), Campfire(dr=TAG)):
        assert cf.get_object('nope') is None and cf.get_spectrum('nope') is None
        with pytest.raises(NotFoundError):
            cf.open_spectrum('nope')
        for call in (lambda: cf.query_objects(tags=['lrd']), lambda: cf.tag_objects('a/b', NAME),
                     lambda: list(cf.iter_spectra(tags=['lrd']))):
            with pytest.raises(DRModeError, match=f'Data release {TAG} has no tags'):
                call()


def test_sync_fetches_the_release_and_no_live_catalog(server, tmp_path):
    res = run('sync')
    assert res.exit_code == 0 and f'Data release {TAG}: 3 objects, 4 spectra' in res.output, res.output
    assert (tmp_path / 'dr' / TAG / 'meta' / 'campfire.db').exists() and not live_db(tmp_path).exists()
    server.latest = None
    assert 'No data release is published yet' in run('sync').output


def test_pull_takes_the_newest_release(server, tmp_path):
    res = run('pull', 'spec', '--obs', 'go1871', '--dry-run')
    assert res.exit_code == 0 and 'would fetch 2 file(s)' in res.output, res.output
    res = run('pull', 'spec', '--obs', 'nope')
    assert res.exit_code == 1 and 'campfire sync' not in res.output
    assert 'Nothing to update' in run('pull', '--stale').output
    assert run('pull', 'spec', '--obs', 'go1871', '--force').exit_code == 2
    assert not live_db(tmp_path).exists()


def test_pull_imaging_takes_each_fields_newest_release(server):
    assert 'No imaging release is published yet' in run('pull', 'im').output
    server.imaging = [
        {'tag': f'{field}-v{n}', 'scope': 'imaging', 'field': field, 'state': state, 'published_at': f'2026-0{n}-01'}
        for field, n, state in (('cosmos', 3, 'published'), ('cosmos', 1, 'published'), ('uds', 2, 'published'),
                                ('uds', 4, 'retired'))]
    out = run('pull', 'im').output
    assert 'cosmos-v3' in out and 'uds-v2' in out and 'cosmos-v1' not in out
    with patch('campfire.cli._pull_release') as pulled:
        assert run('pull', 'im', '--field', 'cosmos', 'uds', '--filters', 'f444w').exit_code == 0
        assert [(c.args[0], c.args[1].fields, c.args[1].filters) for c in pulled.call_args_list] == [
            ('cosmos-v3', ['cosmos'], ['f444w']), ('uds-v2', ['uds'], ['f444w'])]
        res = run('pull', 'im', '--field', 'egs')
        assert res.exit_code == 1 and 'No imaging release of egs; available: cosmos, uds' in res.output


def test_status_names_the_releases_on_this_machine(server, tmp_path):
    answer = server.get('/auth/whoami')
    with patch('campfire.cli.TokenManager'), patch('campfire.cli.requests.get', return_value=answer):
        out = run('status').output
        assert f'Newest data release: {TAG}. Run: campfire sync' in out and 'No local catalog' not in out
        pull(tmp_path, server)
        out = run('status').output
    assert f'{TAG}: 0 file(s) downloaded' in out and 'campfire sync' not in out


def test_a_machine_without_a_deploy_login_pulls_no_annotations(monkeypatch, capsys):
    config = pytest.importorskip('campfire.deploy.config')

    def refuse(_):
        print('Error: You are signed in with an API key.')
        raise SystemExit(1)
    monkeypatch.setattr(config, 'load_config', refuse)
    main_cli._maybe_pull_annotations(['ceers1'], [], False)
    assert capsys.readouterr().out == ''


def test_provenance_points_to_the_citation(server, tmp_path):
    pull(tmp_path, server)
    res = run('provenance', '--program', 'ceers')
    assert res.exit_code == 1 and f'campfire cite {TAG}' in res.output

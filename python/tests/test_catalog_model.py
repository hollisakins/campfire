"""The client's catalog model and the server's client floor.

``check_catalog_model`` compares the server's ``catalog_model`` (``/version``)
with ``CATALOG_MODEL_MAJOR``; ``campfire sync`` runs it before touching the
mirror and records the server's model after a completed sync. A 426 from any
API route raises ``ClientTooOld``, which the CLI prints as one message.
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import click
import pytest
import requests
from click.testing import CliRunner

import campfire.cli as cli_mod
from campfire._version import __version__
from campfire.api.client import APIClient
from campfire.api.session import APISession
from campfire.catalog_model import (
    CATALOG_MODEL_MAJOR,
    CatalogModelMismatch,
    check_catalog_model,
)
from campfire.exceptions import AuthenticationError, CampfireError, ClientTooOld, ReleasesOnly
from campfire.sync import CATALOG_MODEL_META, sync_metadata

from .test_sync_concurrent import _make_fake_api, _make_fake_store


@pytest.fixture(autouse=True)
def _stub_export(monkeypatch):
    monkeypatch.setattr("campfire.db.export.export_catalogs", lambda store, meta_dir: (0, 0))


# ---------------------------------------------------------------------------
# check_catalog_model
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("server", [None, {}, {"minor": 3}, {"major": None}, "garbage"])
def test_a_server_that_does_not_say_passes(server):
    check_catalog_model(server)


def test_the_same_major_passes_whatever_the_minor():
    check_catalog_model({"major": CATALOG_MODEL_MAJOR, "minor": 7})


def test_a_newer_server_says_to_upgrade():
    with pytest.raises(CatalogModelMismatch) as ei:
        check_catalog_model({"major": CATALOG_MODEL_MAJOR + 1, "minor": 0})
    e = ei.value
    assert isinstance(e, CampfireError)
    assert (e.server_major, e.client_major) == (CATALOG_MODEL_MAJOR + 1, CATALOG_MODEL_MAJOR)
    assert "pip install -U campfire-jwst" in str(e)
    assert "git pull && python3 install.py" in str(e)


def test_a_newer_client_says_the_server_is_older(monkeypatch):
    import campfire.catalog_model as cm
    monkeypatch.setattr(cm, "CATALOG_MODEL_MAJOR", 2)
    with pytest.raises(CatalogModelMismatch) as ei:
        cm.check_catalog_model({"major": 1, "minor": 4})
    msg = str(ei.value)
    assert "newer catalog" in msg and "model 1" in msg
    assert "pip install" not in msg


# ---------------------------------------------------------------------------
# 426 -> ClientTooOld
# ---------------------------------------------------------------------------

class _Resp:
    def __init__(self, status_code, body=None, text=""):
        self.status_code = status_code
        self._body = body
        self.text = text

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


@pytest.fixture
def session():
    tm = MagicMock()
    tm.has_credentials.return_value = True
    tm.is_api_key.return_value = True
    tm.get_valid_token.return_value = "key"
    with patch("campfire.api.session.TokenManager", return_value=tm):
        s = APISession(base_url="https://example.invalid/api/v1")
    return s


def test_a_426_raises_client_too_old_with_the_server_details(session):
    body = {"error": "Client too old", "details": "Version 0.4.0 can no longer read the catalog.",
            "minimum_client_version": "0.5.0"}
    session._session.request = MagicMock(return_value=_Resp(426, body))
    with pytest.raises(ClientTooOld) as ei:
        APIClient(session).query_objects()
    e = ei.value
    assert isinstance(e, CampfireError)
    assert e.minimum_client_version == "0.5.0"
    assert e.details == "Version 0.4.0 can no longer read the catalog."
    msg = str(e)
    assert "minimum: v0.5.0" in msg and "can no longer read" in msg
    assert "pip install -U campfire-jwst" in msg and "\n" not in msg


def test_a_426_without_json_still_raises_client_too_old(session):
    session._session.request = MagicMock(return_value=_Resp(426, None, "upgrade"))
    with pytest.raises(ClientTooOld, match="too old"):
        session.get("/objects")


def test_a_releases_only_403_carries_the_servers_message(session):
    body = {"error": "This account reads the data releases.", "code": "releases_only"}
    session._session.request = MagicMock(return_value=_Resp(403, body))
    with pytest.raises(ReleasesOnly, match="^This account reads the data releases.$"):
        APIClient(session).query_objects()
    session._session.request = MagicMock(return_value=_Resp(403, None, "no"))
    with pytest.raises(AuthenticationError, match="Access denied") as ei:
        APIClient(session).query_objects()
    assert not isinstance(ei.value, ReleasesOnly)


def test_other_answers_pass_through_the_session(session):
    session._session.request = MagicMock(return_value=_Resp(404, {}))
    assert session.get("/objects").status_code == 404


def test_requests_send_the_real_version(session):
    assert session.session.headers["User-Agent"] == f"campfire-python/{__version__}"


# ---------------------------------------------------------------------------
# sync_metadata
# ---------------------------------------------------------------------------

def _api(version):
    api = _make_fake_api([], [], [], [], [])
    if isinstance(version, BaseException):
        api.get_version.side_effect = version
    else:
        api.get_version.return_value = version
    return api


def _meta_writes(store):
    return {c.args[0]: c.args[1] for c in store.set_meta.call_args_list
            if c.args[0] in CATALOG_MODEL_META}


def test_a_mismatch_stops_the_sync_before_touching_the_store():
    store = _make_fake_store()
    api = _api({"latest": "1.0.0", "catalog_model": {"major": CATALOG_MODEL_MAJOR + 1, "minor": 0}})
    with pytest.raises(CatalogModelMismatch):
        sync_metadata(api, store, Path("/tmp/meta"), full=True, use_snapshot=False)
    assert store.method_calls == []
    api.fetch_all_objects.assert_not_called()


def test_campfire_sync_checks_the_server_before_rebuilding_the_mirror(tmp_path):
    """A mirror of another schema is rebuilt (emptied) by sync(); a server
    this client cannot sync from must stop it before that."""
    from unittest.mock import patch
    from campfire import Campfire
    cf = Campfire.__new__(Campfire)
    cf._dr, cf._local, cf._meta_dir = None, None, tmp_path / "meta"
    cf._api = _api({"latest": "1.0.0", "catalog_model": {"major": CATALOG_MODEL_MAJOR + 1, "minor": 0}})
    with patch("campfire.db.store.LocalStore.open_or_rebuild") as rebuild:
        with pytest.raises(CatalogModelMismatch):
            cf.sync()
    rebuild.assert_not_called()


@pytest.mark.parametrize("version", [
    requests.ConnectionError("down"),
    {"latest": "1.0.0", "minimum": "1.0.0"},           # an older server: no catalog_model
    MagicMock(),                                        # not a dict at all
])
def test_the_sync_goes_on_when_the_model_is_unknown(version):
    store = _make_fake_store()
    sync_metadata(_api(version), store, Path("/tmp/meta"), full=True, use_snapshot=False)
    store.upsert_objects.assert_called()
    assert _meta_writes(store) == {}


def test_a_426_on_version_stops_the_sync():
    store = _make_fake_store()
    with pytest.raises(ClientTooOld):
        sync_metadata(_api(ClientTooOld("x", "1.0.0")), store, Path("/tmp/meta"), full=True)
    assert store.method_calls == []


def test_the_served_model_is_recorded_after_the_sync():
    store = _make_fake_store()
    api = _api({"catalog_model": {"major": CATALOG_MODEL_MAJOR, "minor": 3}})
    sync_metadata(api, store, Path("/tmp/meta"), full=True, use_snapshot=False)
    assert _meta_writes(store) == {"catalog_model_major": str(CATALOG_MODEL_MAJOR),
                                   "catalog_model_minor": "3"}


def test_an_answer_the_caller_fetched_is_not_fetched_again():
    store = _make_fake_store()
    api = _api({})
    sync_metadata(api, store, Path("/tmp/meta"), full=True, use_snapshot=False,
                  server_version={"catalog_model": {"major": CATALOG_MODEL_MAJOR, "minor": 1}})
    api.get_version.assert_not_called()
    assert _meta_writes(store)["catalog_model_minor"] == "1"
    sync_metadata(api, store, Path("/tmp/meta"), full=True, use_snapshot=False,
                  server_version=None)                 # the caller's fetch failed
    api.get_version.assert_not_called()


def test_the_meta_lands_in_a_real_store(tmp_path):
    from campfire.db.store import LocalStore
    store = LocalStore(tmp_path / "campfire.db")
    try:
        api = _api({"catalog_model": {"major": CATALOG_MODEL_MAJOR, "minor": 2}})
        sync_metadata(api, store, tmp_path / "meta", full=True, use_snapshot=False)
        assert store.get_meta("catalog_model_major") == str(CATALOG_MODEL_MAJOR)
        assert store.get_meta("catalog_model_minor") == "2"
    finally:
        store.close()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

@pytest.fixture
def cli_api(monkeypatch):
    api = MagicMock()
    monkeypatch.setattr(cli_mod, "APISession", lambda base_url=None: MagicMock())
    monkeypatch.setattr(cli_mod, "APIClient", lambda session: api)
    opened = []
    monkeypatch.setattr(cli_mod, "_open_store", lambda: opened.append(1) or MagicMock())
    return api, opened


def test_campfire_sync_refuses_a_mismatch_cleanly(cli_api):
    api, opened = cli_api
    api.get_version.return_value = {"catalog_model": {"major": CATALOG_MODEL_MAJOR + 1, "minor": 0}}
    res = CliRunner().invoke(cli_mod.cli, ["sync", "--base-url", "https://example.invalid/api/v1"])
    assert res.exit_code == 1 and isinstance(res.exception, SystemExit)
    assert "✗ The CAMPFIRE catalog is now at model" in res.output
    assert "Traceback" not in res.output
    assert opened == []


def test_campfire_sync_refuses_a_too_old_client_cleanly(cli_api):
    api, opened = cli_api
    api.get_version.side_effect = ClientTooOld("Upgrade please.", "9.0.0")
    res = CliRunner().invoke(cli_mod.cli, ["sync", "--base-url", "https://example.invalid/api/v1"])
    assert res.exit_code == 1 and isinstance(res.exception, SystemExit)
    assert "too old for this server (minimum: v9.0.0)" in res.output
    assert opened == []


def test_a_pull_stops_for_an_account_that_reads_the_releases_only(monkeypatch):
    # not "Sync failed, continuing with existing catalog data", nor a traceback
    refusal = MagicMock(side_effect=ReleasesOnly("This account reads the data releases."))
    monkeypatch.setattr("campfire.sync.sync_metadata", refusal)
    monkeypatch.setattr(cli_mod, "APISession", MagicMock())
    monkeypatch.setattr(cli_mod, "_open_store", lambda: MagicMock())
    res = CliRunner().invoke(cli_mod.cli, ["pull", "im", "--all", "--base-url", "https://example.invalid/api/v1"])
    assert res.exit_code == 1 and isinstance(res.exception, SystemExit), res.output
    assert res.output.endswith("✗ This account reads the data releases.\n") and "Continuing" not in res.output


def test_a_sync_does_not_fall_back_from_the_snapshot_for_that_account(tmp_path):
    from campfire.sync import _bootstrap_from_snapshot
    api = MagicMock()
    api.get_sync_snapshot.side_effect = ReleasesOnly("This account reads the data releases.")
    with pytest.raises(ReleasesOnly):
        _bootstrap_from_snapshot(api, MagicMock(), tmp_path, "2026-01-01T00:00:00Z", False, False)


def test_any_command_prints_client_too_old_without_a_traceback(monkeypatch):
    @click.command()
    def boom():
        raise ClientTooOld("Upgrade please.", "9.0.0")
    monkeypatch.setitem(cli_mod.cli.commands, "boom", boom)
    res = CliRunner().invoke(cli_mod.cli, ["boom"])
    assert res.exit_code == 1 and isinstance(res.exception, SystemExit)
    assert res.output.startswith("✗ campfire v") and "Upgrade please." in res.output

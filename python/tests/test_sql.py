"""``Campfire.sql`` and ``campfire sql`` over ``POST /api/v1/sql``."""

import json
from unittest.mock import Mock, patch

import numpy as np
import pytest
from click.testing import CliRunner

from campfire import Campfire
from campfire.api.client import APIClient
from campfire.cli import cli
from campfire.exceptions import APIError, AuthenticationError, DRModeError, NotFoundError, ValidationError

ANSWER = {
    "catalog": "live",
    "columns": [
        {"name": "object_id", "type": "bigint"}, {"name": "redshift", "type": "double precision"},
        {"name": "field", "type": "text"}, {"name": "gratings", "type": "text[]"},
        {"name": "ok", "type": "boolean"}, {"name": "object_id", "type": "bigint"},
    ],
    "rows": [[1, 9.5, "uds", ["PRISM", "G395M"], True, 7], ["9007199254740993", None, None, [], None, 8]],
    "truncated": False,
}


def response(status, body):
    r = Mock(status_code=status, text=json.dumps(body))
    r.json.return_value = body
    return r


@pytest.fixture
def session():
    s = Mock(base_url="http://test/api/v1")
    s.post.return_value = response(200, ANSWER)
    return s


@pytest.fixture
def cf(session, tmp_path):
    with patch("campfire.client.APISession", return_value=session), pytest.warns(UserWarning, match="No local"):
        return Campfire(data_dir=tmp_path)


def test_a_query_is_a_table(cf, session):
    t = cf.sql("SELECT 1")
    session.post.assert_called_once_with("/sql", json={"sql": "SELECT 1"}, timeout=60)
    assert t.colnames == ["object_id", "redshift", "field", "gratings", "ok", "object_id_2"]
    assert list(t["object_id"]) == [1, 9007199254740993]
    assert t["redshift"].dtype == float and t["redshift"].mask.tolist() == [False, True]
    assert t["field"].mask.tolist() == [False, True] and t["ok"].mask.tolist() == [False, True]
    assert t["gratings"][0] == ["PRISM", "G395M"] and t["gratings"][1] == []
    assert t.meta == {"truncated": False, "channel": "live"}
    assert np.sum(t["object_id_2"]) == 15


def test_arrays_and_json_stay_python_values_even_when_null(cf, session):
    session.post.return_value = response(200, {
        "catalog": "live", "truncated": False, "rows": [[None, {"a": 1}]],
        "columns": [{"name": "ids", "type": "integer[]"}, {"name": "j", "type": "jsonb"}]})
    t = cf.sql("SELECT 1")
    assert t["ids"].dtype == object and t["ids"][0] is None and t["j"][0] == {"a": 1}


def test_a_release_an_empty_and_a_cut_answer(cf, session):
    session.post.return_value = response(200, {**ANSWER, "catalog": "nirspec-26.12", "rows": []})
    t = cf.sql("SELECT 1")
    assert len(t) == 0 and t["redshift"].dtype == float
    assert t.meta["channel"] == "dr" and t.meta["release"] == "nirspec-26.12"
    session.post.return_value = response(200, {**ANSWER, "truncated": True})
    with pytest.warns(UserWarning, match="more rows than the 2"):
        assert cf.sql("SELECT 1").meta["truncated"]


@pytest.mark.parametrize("status, body, exc, text", [
    (400, {"error": 'column "z" does not exist', "hint": "Perhaps x"}, ValidationError, r'"z" does not exist \(Perhaps x\)'),
    (408, {"error": "The query took longer than 30 seconds."}, ValidationError, "30 seconds"),
    (413, {"error": "The result is larger than 32 MB."}, ValidationError, "32 MB"),
    (429, {"error": "You have 2 queries running"}, APIError, "2 queries"),
    (401, {"error": "x"}, AuthenticationError, "login"),
    (404, {}, NotFoundError, "no SQL endpoint"),
    (500, {"error": "Internal"}, APIError, "500"),
])
def test_the_refusals(session, status, body, exc, text):
    session.post.return_value = response(status, body)
    with pytest.raises(exc, match=text):
        APIClient(session).sql("SELECT 1")


def test_nothing_to_run_and_a_release_client_send_nothing(cf, session):
    with pytest.raises(ValidationError):
        cf.sql("  ")
    cf._dr = "DR1"
    from campfire.client import _NoRemote
    cf._api = _NoRemote("DR1")
    with pytest.raises(DRModeError):
        cf.sql("SELECT 1")
    session.post.assert_not_called()


def run(session, *args, **kwargs):
    with patch("campfire.cli.APISession", return_value=session):
        return CliRunner().invoke(cli, ["sql", *args], **kwargs)


def test_cli_formats(session):
    out = run(session, "SELECT 1")
    assert out.exit_code == 0 and "object_id_2" in out.stdout and "(2 rows)" in out.stderr
    rows = json.loads(run(session, "SELECT 1", "--json").stdout)
    assert rows[0]["gratings"] == ["PRISM", "G395M"] and rows[1]["redshift"] is None and rows[1]["object_id_2"] == 8
    lines = run(session, "SELECT 1", "--csv").stdout.splitlines()
    assert lines[0] == "object_id,redshift,field,gratings,ok,object_id_2"
    assert lines[1] == '1,9.5,uds,"[""PRISM"", ""G395M""]",True,7'
    assert lines[2] == "9007199254740993,,,[],,8"


def test_cli_reads_standard_input_and_fails_plainly(session):
    run(session, "-", input="SELECT 2")
    assert session.post.call_args.kwargs["json"] == {"sql": "SELECT 2"}
    session.post.return_value = response(400, {"error": "syntax error"})
    out = run(session, "nope")
    assert out.exit_code == 1 and "✗ syntax error" in out.stderr and not out.stdout

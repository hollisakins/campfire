"""Tests for coherent deploy auth-mode resolution, Supabase-token refresh, and
the admin gate that runs through the actual write client.

All offline: env/TOML are controlled via monkeypatch/tmp_path, and the login
``TokenManager`` and Supabase client are faked.
"""
import base64
import json
import time
from types import SimpleNamespace

import pytest

from campfire.auth.credentials import StoredCredentials
from campfire.auth.tokens import TokenManager
from campfire.deploy.config import load_config
from campfire.deploy.cli import _gate_admin
from tests.fakes import FakePostgrest

_SUPABASE_ENV = (
    "CAMPFIRE_SUPABASE_URL", "CAMPFIRE_SUPABASE_SERVICE_ROLE_KEY",
    "CAMPFIRE_R2_ACCOUNT_ID", "CAMPFIRE_R2_ACCESS_KEY_ID",
    "CAMPFIRE_R2_SECRET_ACCESS_KEY", "CAMPFIRE_R2_BUCKET_NAME",
)


def _clear_env(monkeypatch):
    monkeypatch.delenv("CAMPFIRE_ROOT", raising=False)
    monkeypatch.delenv("CAMPFIRE_DEPLOY_MODE", raising=False)
    for var in _SUPABASE_ENV:
        monkeypatch.delenv(var, raising=False)
    for var in ("CAMPFIRE_LOCAL_SUPABASE_URL", "CAMPFIRE_LOCAL_SUPABASE_SERVICE_ROLE_KEY",
                "CAMPFIRE_LOCAL_S3_ENDPOINT", "CAMPFIRE_LOCAL_S3_ACCESS_KEY_ID",
                "CAMPFIRE_LOCAL_S3_SECRET_ACCESS_KEY", "CAMPFIRE_LOCAL_S3_REGION"):
        monkeypatch.delenv(var, raising=False)


# --------------------------------------------------------------------------
# Supabase-token refresh keyed on the token's own exp
# --------------------------------------------------------------------------

def _jwt_with_exp(exp):
    payload = base64.urlsafe_b64encode(
        json.dumps({"sub": "u", "exp": exp}).encode()
    ).decode().rstrip("=")
    return f"hdr.{payload}.sig"


def _oauth_tm(supabase_token):
    creds = StoredCredentials(
        type="oauth", access_token="a", refresh_token="r",
        supabase_token=supabase_token, supabase_url="https://x.supabase.co",
        supabase_anon_key="anon", expires_at=None, user_email="e@x",
    )
    return TokenManager("https://api", credentials_manager=SimpleNamespace(load=lambda: creds))


def test_supabase_refresh_true_inside_buffer():
    tm = _oauth_tm(_jwt_with_exp(int(time.time()) + 60))      # expires in 1 min
    assert tm.supabase_token_needs_refresh(buffer_minutes=10) is True


def test_supabase_refresh_false_outside_buffer():
    tm = _oauth_tm(_jwt_with_exp(int(time.time()) + 3600))    # 1 h out
    assert tm.supabase_token_needs_refresh(buffer_minutes=10) is False


def test_supabase_refresh_decode_failure_falls_back():
    # Malformed token -> exp None -> falls back to needs_refresh() (expires_at
    # None -> True) without raising.
    tm = _oauth_tm("not-a-jwt")
    assert tm.supabase_token_needs_refresh() is True


# --------------------------------------------------------------------------
# Auth-mode resolution
# --------------------------------------------------------------------------

class _LoginTM:
    """Fake of a logged-in user's TokenManager."""

    def __init__(self, *args, **kwargs):
        pass

    def is_oauth(self):
        return True

    def get_supabase_token(self, auto_refresh=True):
        return "login.jwt"

    @property
    def _cached_creds(self):
        return SimpleNamespace(
            supabase_url="https://login.supabase.co",
            supabase_anon_key="login-anon",
        )

    def get_user_email(self):
        return "e@x"


def test_env_service_role_key_ignored_without_optin(monkeypatch):
    # Issue #250: a service-role key merely present in the env must NOT flip the
    # mode. With a login session available, the default resolves to login and the
    # ambient service-role key is ignored.
    _clear_env(monkeypatch)
    for var in _SUPABASE_ENV:
        monkeypatch.setenv(var, "x")
    monkeypatch.setenv("CAMPFIRE_SUPABASE_URL", "https://prod.supabase.co")
    monkeypatch.setenv("CAMPFIRE_SUPABASE_SERVICE_ROLE_KEY", "svc-key")
    monkeypatch.setattr("campfire.auth.tokens.TokenManager", _LoginTM)

    config = load_config()
    sb = config["supabase"]
    assert sb["_auth_mode"] == "login"
    assert sb["supabase_token"] == "login.jwt"
    assert "service_role_key" not in sb
    # Storage is still resolved from env, independently of the auth mode.
    assert config["r2"]["access_key_id"] == "x"


def test_explicit_service_role_via_env(monkeypatch):
    _clear_env(monkeypatch)
    for var in _SUPABASE_ENV:
        monkeypatch.setenv(var, "x")
    monkeypatch.setenv("CAMPFIRE_SUPABASE_URL", "https://prod.supabase.co")
    monkeypatch.setenv("CAMPFIRE_SUPABASE_SERVICE_ROLE_KEY", "svc-key")
    monkeypatch.setenv("CAMPFIRE_DEPLOY_MODE", "service-role")
    monkeypatch.setattr("campfire.auth.tokens.TokenManager", _LoginTM)

    sb = load_config()["supabase"]
    assert sb["_auth_mode"] == "service_role"
    assert sb["service_role_key"] == "svc-key"
    assert "supabase_token" not in sb
    assert "_token_manager" not in sb


def test_explicit_service_role_via_kwarg(monkeypatch):
    _clear_env(monkeypatch)
    monkeypatch.setenv("CAMPFIRE_SUPABASE_URL", "https://prod.supabase.co")
    monkeypatch.setenv("CAMPFIRE_SUPABASE_SERVICE_ROLE_KEY", "svc-key")
    monkeypatch.setattr("campfire.auth.tokens.TokenManager", _LoginTM)

    sb = load_config(service_role=True)["supabase"]
    assert sb["_auth_mode"] == "service_role"
    assert sb["service_role_key"] == "svc-key"


def test_service_role_optin_without_creds_errors(monkeypatch):
    # Explicit service-role but no key present -> hard error, never a silent
    # downgrade to anon/login.
    _clear_env(monkeypatch)
    monkeypatch.setattr("campfire.auth.tokens.TokenManager", _LoginTM)
    with pytest.raises(SystemExit):
        load_config(service_role=True)


def test_login_is_default_and_resolves_storage(monkeypatch):
    # Logged in, storage creds present, no explicit mode -> login, and storage is
    # still available for the maintenance/direct paths.
    _clear_env(monkeypatch)
    for var in ("CAMPFIRE_R2_ACCOUNT_ID", "CAMPFIRE_R2_ACCESS_KEY_ID",
                "CAMPFIRE_R2_SECRET_ACCESS_KEY", "CAMPFIRE_R2_BUCKET_NAME"):
        monkeypatch.setenv(var, "x")
    monkeypatch.setattr("campfire.auth.tokens.TokenManager", _LoginTM)

    config = load_config()
    assert config["supabase"]["_auth_mode"] == "login"
    assert config["r2"]["bucket_name"] == "x"


@pytest.mark.parametrize("kind, says", [
    ("api_key", "signed in with an API key"), (None, "Not logged in")])
def test_no_browser_login_says_which_credentials_are_missing(monkeypatch, capsys, kind, says):
    # An API key is a valid sign-in for `campfire status`, sync and pull, so
    # "Not logged in" would send its owner looking in the wrong place (#724).
    class NoBrowserLogin(_LoginTM):
        def is_oauth(self):
            return False

        def is_api_key(self):
            return kind == "api_key"

    _clear_env(monkeypatch)
    monkeypatch.setattr("campfire.auth.tokens.TokenManager", NoBrowserLogin)
    with pytest.raises(SystemExit):
        load_config()
    out = capsys.readouterr().out
    assert says in out and "campfire login" in out
    assert ("campfire login --browser" in out) == (kind == "api_key")


def test_local_mode(monkeypatch):
    _clear_env(monkeypatch)
    sb = load_config(local=True)["supabase"]
    assert sb["_auth_mode"] == "local"
    assert sb["service_role_key"]
    assert "supabase_token" not in sb
    assert "_token_manager" not in sb


def test_local_mode_never_uses_configured_storage(monkeypatch):
    # The deploy config of a deploy machine names production's buckets; local
    # mode must not pick them up.
    _clear_env(monkeypatch)
    for var in ("CAMPFIRE_S3_OSN_ENDPOINT", "CAMPFIRE_S3_OSN_ACCESS_KEY_ID",
                "CAMPFIRE_S3_OSN_SECRET_ACCESS_KEY", "CAMPFIRE_S3_OSN_BUCKET_NAME"):
        monkeypatch.setenv(var, "https://prod.example" if var.endswith("ENDPOINT") else "prod")
    monkeypatch.delenv("CAMPFIRE_LOCAL_S3_ENDPOINT", raising=False)
    config = load_config(local=True)
    assert not {"r2", "r2_osn", "r2_tiles"} & set(config)

    monkeypatch.setenv("CAMPFIRE_LOCAL_S3_ENDPOINT", "http://127.0.0.1:54380/storage/v1/s3/")
    monkeypatch.setenv("CAMPFIRE_LOCAL_S3_ACCESS_KEY_ID", "local-id")
    monkeypatch.setenv("CAMPFIRE_LOCAL_S3_SECRET_ACCESS_KEY", "local-secret")
    config = load_config(local=True)
    for section, bucket in (("r2", "data"), ("r2_osn", "data"), ("r2_tiles", "tiles")):
        assert config[section]["endpoint"] == "http://127.0.0.1:54380/storage/v1/s3"
        assert config[section]["bucket_name"] == bucket
        assert config[section]["access_key_id"] == "local-id"
    assert config["r2_tiles"]["public_url_base"] == "http://127.0.0.1:54380/storage/v1/s3/tiles"


@pytest.mark.parametrize("var, url", [
    ("CAMPFIRE_LOCAL_S3_ENDPOINT", "https://osn.example/storage"),
    ("CAMPFIRE_LOCAL_SUPABASE_URL", "https://api.example"),
])
def test_local_mode_refuses_remote_urls(monkeypatch, var, url):
    _clear_env(monkeypatch)
    monkeypatch.setenv(var, url)
    with pytest.raises(ValueError, match="only talks to this machine"):
        load_config(local=True)


def test_login_overwrites_foreign_toml_url(tmp_path, monkeypatch):
    _clear_env(monkeypatch)
    monkeypatch.setattr("campfire.auth.tokens.TokenManager", _LoginTM)
    toml = tmp_path / "deploy.toml"
    toml.write_text('[supabase]\nurl = "https://foreign.supabase.co"\n')

    sb = load_config(str(toml))["supabase"]
    assert sb["_auth_mode"] == "login"
    assert sb["url"] == "https://login.supabase.co"   # foreign url overwritten
    assert sb["anon_key"] == "login-anon"
    assert sb["supabase_token"] == "login.jwt"
    assert sb["_token_manager"].__class__ is _LoginTM


def test_toml_service_role_ignored_without_optin(tmp_path, monkeypatch):
    # A TOML service_role_key no longer silently wins either (issue #250): with a
    # login session the default mode is login.
    _clear_env(monkeypatch)
    monkeypatch.setattr("campfire.auth.tokens.TokenManager", _LoginTM)
    toml = tmp_path / "deploy.toml"
    toml.write_text(
        '[supabase]\nurl = "https://prod.supabase.co"\n'
        'service_role_key = "svc-key"\n'
    )

    sb = load_config(str(toml))["supabase"]
    assert sb["_auth_mode"] == "login"
    assert "service_role_key" not in sb


def test_toml_service_role_used_with_optin(tmp_path, monkeypatch):
    # The TOML [supabase] block supplies the creds when service-role is explicit.
    _clear_env(monkeypatch)
    monkeypatch.setattr("campfire.auth.tokens.TokenManager", _LoginTM)
    toml = tmp_path / "deploy.toml"
    toml.write_text(
        '[supabase]\nurl = "https://prod.supabase.co"\n'
        'service_role_key = "svc-key"\n'
    )

    sb = load_config(str(toml), service_role=True)["supabase"]
    assert sb["_auth_mode"] == "service_role"
    assert sb["service_role_key"] == "svc-key"
    assert "supabase_token" not in sb


# --------------------------------------------------------------------------
# Admin gate through the write client
# --------------------------------------------------------------------------

def test_gate_skips_service_role_and_local(monkeypatch):
    def _boom(_cfg):
        raise AssertionError("service-role/local must not build a client to gate")
    monkeypatch.setattr("campfire.deploy.supabase.get_supabase_client", _boom)
    _gate_admin({"supabase": {"_auth_mode": "service_role"}})
    _gate_admin({"supabase": {"_auth_mode": "local"}})


def test_gate_passes_for_admin(monkeypatch):
    client = FakePostgrest(rpc_handlers={"is_admin": True})
    monkeypatch.setattr(
        "campfire.deploy.supabase.get_supabase_client", lambda _cfg: client
    )
    _gate_admin({"supabase": {"_auth_mode": "login"}})
    assert client.rpcs == [("is_admin", None)]


def test_gate_blocks_non_admin(monkeypatch):
    client = FakePostgrest(rpc_handlers={"is_admin": False})
    monkeypatch.setattr(
        "campfire.deploy.supabase.get_supabase_client", lambda _cfg: client
    )
    with pytest.raises(SystemExit):
        _gate_admin({"supabase": {
            "_auth_mode": "login",
            "_token_manager": SimpleNamespace(get_user_email=lambda: "e@x"),
        }})


def test_gate_handles_expired_jwt(monkeypatch):
    from postgrest.exceptions import APIError
    err = APIError({"message": "JWT expired", "code": "PGRST303",
                    "hint": None, "details": None})
    client = FakePostgrest()
    client.inject_error(err, rpc="is_admin")
    monkeypatch.setattr(
        "campfire.deploy.supabase.get_supabase_client", lambda _cfg: client
    )
    with pytest.raises(SystemExit):
        _gate_admin({"supabase": {"_auth_mode": "login"}})

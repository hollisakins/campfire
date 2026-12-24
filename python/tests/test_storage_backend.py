"""Tests for the per-purpose S3 storage backend factory and its env resolution.

Covers ``campfire.deploy.backend`` (pure resolution + boto3 client build) and
the ``CAMPFIRE_S3_OSN_*`` / ``CAMPFIRE_S3_TILES_*`` environment resolution in
``campfire.deploy.config``: endpoint / region / path-style are config-only
concerns, data lives on OSN and map tiles on R2.
"""
import pytest

from campfire.deploy import backend
from campfire.deploy.config import load_config


# ---------------------------------------------------------------------------
# resolve_backend — endpoint / region / backend / path-style resolution
# ---------------------------------------------------------------------------

def _data(**overrides) -> dict:
    section = {
        'access_key_id': 'k', 'secret_access_key': 's', 'bucket_name': 'campfire-jwst',
        'endpoint': 'https://osn.example.org',
    }
    section.update(overrides)
    return {'r2_osn': section}


def _tiles(**overrides) -> dict:
    section = {
        'account_id': 'tacct', 'access_key_id': 'k', 'secret_access_key': 's', 'bucket_name': 'tiles',
    }
    section.update(overrides)
    return {'r2_tiles': section}


def test_data_store_resolves_from_its_endpoint():
    b = backend.resolve_backend(_data(endpoint='https://osn.example.org/'), 'osn')
    assert b.endpoint == 'https://osn.example.org'   # trailing slash stripped
    assert b.backend == 'osn'                        # inferred from the non-R2 host
    assert b.bucket == 'campfire-jwst'
    assert b.region == 'auto'
    assert b.force_path_style is False
    assert b.public_url_base is None


def test_tiles_store_derives_the_r2_endpoint_from_the_account_id():
    b = backend.resolve_backend(_tiles(public_url_base='https://tiles.example'), 'tiles')
    assert b.purpose == 'tiles'
    assert b.bucket == 'tiles'
    assert b.endpoint == 'https://tacct.r2.cloudflarestorage.com'
    assert b.region == 'auto'
    assert b.backend == 'r2'
    assert b.public_url_base == 'https://tiles.example'


def test_explicit_endpoint_overrides_account():
    b = backend.resolve_backend(_tiles(endpoint='https://s3.example.org'), 'tiles')
    assert b.endpoint == 'https://s3.example.org'
    assert b.backend == 'osn'


def test_region_and_backend_label_honored():
    b = backend.resolve_backend(_data(region='us-east-1', backend='custom'), 'osn')
    assert b.region == 'us-east-1'
    assert b.backend == 'custom'


@pytest.mark.parametrize('value,expected', [
    ('true', True), ('1', True), ('yes', True), ('on', True), (True, True),
    ('false', False), ('0', False), ('', False), (None, False), (False, False),
])
def test_force_path_style_coercion(value, expected):
    config = _data() if value is None else _data(force_path_style=value)
    assert backend.resolve_backend(config, 'osn').force_path_style is expected


@pytest.mark.parametrize('purpose', ['bogus', 'data'])
def test_unknown_purpose_raises(purpose):
    # 'data' was the R2 data bucket; the data store is 'osn'
    with pytest.raises(ValueError, match='Unknown storage purpose'):
        backend.resolve_backend(_data(), purpose)


def test_missing_section_raises_with_hint():
    with pytest.raises(ValueError, match='No \\[r2_tiles\\].*CAMPFIRE_S3_TILES'):
        backend.resolve_backend(_data(), 'tiles')
    with pytest.raises(ValueError, match='No \\[r2_osn\\].*CAMPFIRE_S3_OSN'):
        backend.resolve_backend(_tiles(), 'osn')


def test_missing_credentials_raises_with_names():
    with pytest.raises(ValueError, match='missing access_key_id, secret_access_key, bucket_name'):
        backend.resolve_backend({'r2_osn': {'endpoint': 'https://osn.example.org'}}, 'osn')


def test_no_endpoint_or_account_raises():
    with pytest.raises(ValueError, match='Cannot resolve S3 endpoint.*CAMPFIRE_S3_OSN_ENDPOINT'):
        backend.resolve_backend(_data(endpoint=None), 'osn')


# ---------------------------------------------------------------------------
# make_s3_client — boto3 client carries the resolved endpoint/region/style
# ---------------------------------------------------------------------------

def test_make_s3_client_applies_endpoint_region_pathstyle():
    pytest.importorskip('boto3')
    b = backend.resolve_backend(_data(region='us-east-1', force_path_style='true'), 'osn')
    client = backend.make_s3_client(b, max_pool_connections=7)
    assert client.meta.endpoint_url == 'https://osn.example.org'
    assert client.meta.region_name == 'us-east-1'
    assert client.meta.config.s3.get('addressing_style') == 'path'
    assert client.meta.config.max_pool_connections == 7


def test_make_client_for_r2_defaults():
    pytest.importorskip('boto3')
    client = backend.make_client_for(_tiles(), 'tiles')
    assert client.meta.endpoint_url == 'https://tacct.r2.cloudflarestorage.com'
    assert client.meta.region_name == 'auto'


# ---------------------------------------------------------------------------
# Environment resolution (config.py)
# ---------------------------------------------------------------------------

_KEYS = ('ACCOUNT_ID', 'ACCESS_KEY_ID', 'SECRET_ACCESS_KEY', 'BUCKET_NAME', 'ENDPOINT', 'REGION',
         'FORCE_PATH_STYLE', 'BACKEND', 'PUBLIC_URL_BASE')
_PREFIXES = ('CAMPFIRE_S3_OSN_', 'CAMPFIRE_S3_TILES_', 'CAMPFIRE_R2_TILES_', 'CAMPFIRE_S3_', 'CAMPFIRE_R2_')


@pytest.fixture
def clean_env(monkeypatch):
    for var in ('CAMPFIRE_ROOT', *(p + k for p in _PREFIXES for k in _KEYS)):
        monkeypatch.delenv(var, raising=False)
    # These tests exercise the direct-storage path, which lives behind the
    # explicit service-role opt-in (issue #250) — a service-role key alone no
    # longer selects that mode.
    monkeypatch.setenv('CAMPFIRE_SUPABASE_URL', 'https://prod.supabase.co')
    monkeypatch.setenv('CAMPFIRE_SUPABASE_SERVICE_ROLE_KEY', 'svc-key')
    monkeypatch.setenv('CAMPFIRE_DEPLOY_MODE', 'service-role')
    return monkeypatch


def _set(mp, prefix, **values):
    for key, value in values.items():
        mp.setenv(prefix + key, value)


def test_data_store_env_resolves(clean_env):
    # endpoint only: no account id needed
    _set(clean_env, 'CAMPFIRE_S3_OSN_', ACCESS_KEY_ID='oak', SECRET_ACCESS_KEY='osk',
         BUCKET_NAME='campfire-jwst', ENDPOINT='https://uaz1.osn.mghpcc.org',
         REGION='us-east-1', FORCE_PATH_STYLE='true')
    config = load_config()
    assert config['supabase']['_auth_mode'] == 'service_role'
    b = backend.resolve_backend(config, 'osn')
    assert b.endpoint == 'https://uaz1.osn.mghpcc.org'
    assert b.region == 'us-east-1'
    assert b.force_path_style is True
    assert b.backend == 'osn'
    assert b.bucket == 'campfire-jwst'


@pytest.mark.parametrize('prefix', ['CAMPFIRE_S3_TILES_', 'CAMPFIRE_R2_TILES_'])
def test_tiles_env_resolves_under_both_names(clean_env, prefix):
    _set(clean_env, prefix, ACCOUNT_ID='tacct', ACCESS_KEY_ID='tak', SECRET_ACCESS_KEY='tsk',
         BUCKET_NAME='tiles')
    assert backend.resolve_backend(load_config(), 'tiles').bucket == 'tiles'


def test_incomplete_sections_are_omitted(clean_env):
    # partial sections -> dropped, never block loading
    _set(clean_env, 'CAMPFIRE_S3_TILES_', ACCOUNT_ID='tacct')
    _set(clean_env, 'CAMPFIRE_S3_OSN_', ACCESS_KEY_ID='oak')
    assert not {'r2_osn', 'r2_tiles'} & set(load_config())


@pytest.mark.parametrize('prefix', ['CAMPFIRE_S3_', 'CAMPFIRE_R2_'])
def test_the_retired_data_settings_are_not_read(clean_env, prefix):
    # A deploy machine may still set the old R2 data bucket's keys: they must
    # neither break loading nor stand in for the data store.
    _set(clean_env, prefix, ACCOUNT_ID='acct', ACCESS_KEY_ID='ak', SECRET_ACCESS_KEY='sk', BUCKET_NAME='data')
    config = load_config()
    assert not {'r2', 'r2_osn', 'r2_tiles'} & set(config)
    with pytest.raises(ValueError, match='CAMPFIRE_S3_OSN'):
        backend.resolve_backend(config, 'osn')

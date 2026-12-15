"""Tests for config path resolution and environment setup."""

import os

import pytest
from pathlib import Path
from unittest import mock

from campfire_pipeline.config import (
    _get_campfire_root,
    resolve_paths,
    setup_environment,
)


class TestGetCampfireRoot:
    def test_returns_env_var_when_set(self):
        with mock.patch.dict(os.environ, {"CAMPFIRE_ROOT": "/custom/root"}):
            assert _get_campfire_root() == "/custom/root"

    def test_defaults_to_home_campfire_when_unset(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            assert _get_campfire_root() == str(Path.home() / "campfire")


class TestResolvePaths:
    def test_all_roots_derived_from_campfire_root(self, tmp_path):
        with mock.patch.dict(os.environ, {"CAMPFIRE_ROOT": str(tmp_path)}, clear=True):
            paths = resolve_paths()
        assert paths == {
            "data_dir": str(tmp_path / "raw"),
            "products_dir": str(tmp_path / "products"),
            "reference_dir": str(tmp_path / "reference"),
        }

    def test_config_paths_override_is_ignored(self, tmp_path):
        # [paths] overrides were removed (issue #212): a stray config value must
        # not relocate any root — everything follows $CAMPFIRE_ROOT.
        cfg = {"paths": {"data_dir": "/custom/raw", "products_dir": "/custom/prod"}}
        with mock.patch.dict(os.environ, {"CAMPFIRE_ROOT": str(tmp_path)}, clear=True):
            paths = resolve_paths(cfg)
        assert paths["data_dir"] == str(tmp_path / "raw")
        assert paths["products_dir"] == str(tmp_path / "products")


class TestSetupEnvironmentCrdsPath:
    def test_respects_existing_crds_path(self):
        config = {"environment": {"CRDS_SERVER_URL": "https://example.com"}}
        with mock.patch.dict(os.environ, {"CRDS_PATH": "/user/crds"}, clear=False):
            setup_environment(config)
            assert os.environ["CRDS_PATH"] == "/user/crds"

    def test_env_crds_path_beats_config(self):
        config = {"environment": {"CRDS_PATH": "/config/crds"}}
        with mock.patch.dict(os.environ, {"CRDS_PATH": "/user/crds"}, clear=False):
            setup_environment(config)
            assert os.environ["CRDS_PATH"] == "/user/crds"

    def test_config_crds_path_overrides_default(self):
        config = {"environment": {"CRDS_PATH": "/config/crds"}}
        with mock.patch.dict(os.environ, {}, clear=True):
            setup_environment(config)
            assert os.environ["CRDS_PATH"] == "/config/crds"

    def test_falls_back_to_campfire_root_cache(self):
        config = {"environment": {}}
        env = {"CAMPFIRE_ROOT": "/my/root"}
        with mock.patch.dict(os.environ, env, clear=True):
            setup_environment(config)
            assert os.environ["CRDS_PATH"] == "/my/root/cache/crds"

    def test_falls_back_to_default_root_cache(self):
        config = {"environment": {}}
        with mock.patch.dict(os.environ, {}, clear=True):
            setup_environment(config)
            expected = os.path.join(str(Path.home() / "campfire"), "cache", "crds")
            assert os.environ["CRDS_PATH"] == expected


def test_pipeline_version_override_rejected(tmp_path):
    from campfire_pipeline.config import load_config
    p = tmp_path / 'config.toml'
    p.write_text('[pipeline]\nversion = "experimental"\n')
    with pytest.raises(ValueError, match='no longer supported'):
        load_config(str(p))

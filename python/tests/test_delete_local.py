"""Unit tests for the B4 (#220) delete-local verified-in-cloud interlock.

Pure-Python with a fake Supabase client + tmp files: asserts plan_delete_local
only marks for deletion local files whose sha256 equals the one on their active
registry row, and never touches files with no registry row. No DB.
"""
import hashlib
import os
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from click.testing import CliRunner

from campfire.deploy import cli as dcli
from campfire.deploy import registry as reg
from campfire.config import products_relpath
from tests.fakes import FakePostgrest


def _client(rows):
    return FakePostgrest(tables={'storage_objects': rows})


OBS = "ember_egs_p1"
SPEC_KEY = f"spectra/{OBS}/{OBS}_prism_clear_12345_spec.fits"
JSON_KEY = f"spectra/{OBS}/{OBS}_prism_clear_12345_spec.json"


def _sha256(b: bytes) -> str:
    return "sha256:" + hashlib.sha256(b).hexdigest()


def _make_local(products_root: Path, key: str, content: bytes) -> Path:
    p = products_root / products_relpath(key)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)
    return p


def test_deletable_only_when_registered_with_sha256(tmp_path):
    body = b"fits-bytes" * 100
    local = _make_local(tmp_path, SPEC_KEY, body)
    rows = [{
        "storage_key": SPEC_KEY, "content_hash": _sha256(body),
        "size_bytes": len(body), "observation": OBS, "bucket": "data", "backend": "osn", "status": "active",
    }]
    plan = reg.plan_delete_local(_client(rows), OBS, tmp_path)
    keys = [k for _, k, _ in plan.deletable]
    assert SPEC_KEY in keys
    assert local.exists()  # planning never deletes


def test_etag_only_hash_is_skipped(tmp_path):
    body = b"x" * 50
    _make_local(tmp_path, SPEC_KEY, body)
    rows = [{
        "storage_key": SPEC_KEY, "content_hash": "etag:deadbeef",
        "size_bytes": len(body), "observation": OBS, "bucket": "data", "backend": "osn", "status": "active",
    }]
    plan = reg.plan_delete_local(_client(rows), OBS, tmp_path)
    assert not plan.deletable
    assert any("provisional" in reason for _, _, reason in plan.skipped)


def test_file_changed_since_its_last_deploy_is_kept(tmp_path):
    # Same key and same size (FITS pads to whole blocks), other content: the
    # cloud holds the older reduction, so this is the only copy of the new one.
    _make_local(tmp_path, SPEC_KEY, b"new-reduction")
    rows = [{
        "storage_key": SPEC_KEY, "content_hash": _sha256(b"old-reduction"),
        "size_bytes": 13, "observation": OBS, "bucket": "data", "backend": "osn", "status": "active",
    }]
    plan = reg.plan_delete_local(_client(rows), OBS, tmp_path)
    assert not plan.deletable
    assert [(k, why) for _, k, why in plan.skipped] == [(SPEC_KEY, reg.DIFFERS_FROM_CLOUD)]


def test_registered_but_absent_local_file(tmp_path):
    # registry row exists, but the local file does not -> 'absent', not deletable
    rows = [{
        "storage_key": JSON_KEY, "content_hash": _sha256(b"z"),
        "size_bytes": 1, "observation": OBS, "bucket": "data", "backend": "osn", "status": "active",
    }]
    plan = reg.plan_delete_local(_client(rows), OBS, tmp_path)
    assert not plan.deletable
    assert JSON_KEY in plan.absent


def test_unregistered_local_file_is_never_a_candidate(tmp_path):
    # A local file exists but has NO registry row -> never touched (not in the set).
    _make_local(tmp_path, SPEC_KEY, b"orphan-local")
    plan = reg.plan_delete_local(_client([]), OBS, tmp_path)
    assert not plan.deletable and not plan.skipped and not plan.absent


NIRCAM_KEY = "data/products/nircam/cosmos/f444w/jw1_nrcalong.fits"


def test_field_scope_selects_nircam_rows(tmp_path):
    # NIRCam exposure: observation IS NULL, field set (#261 N6). Field mode must
    # select it; observation mode for the same name must not.
    body = b"nircam-sci" * 100
    local = _make_local(tmp_path, NIRCAM_KEY, body)
    rows = [{
        "storage_key": NIRCAM_KEY, "content_hash": _sha256(body),
        "size_bytes": len(body), "observation": None, "field": "cosmos",
        "bucket": "data", "backend": "osn", "status": "active",
    }]
    plan = reg.plan_delete_local(_client(rows), None, tmp_path, field="cosmos")
    assert [k for _, k, _ in plan.deletable] == [NIRCAM_KEY]
    assert local.exists()  # planning never deletes
    # observation mode with the field name finds nothing (row has observation NULL)
    plan_obs = reg.plan_delete_local(_client(rows), "cosmos", tmp_path)
    assert not plan_obs.deletable


@pytest.mark.parametrize('scope', ['observation', 'field'])
def test_scope_larger_than_one_server_response_is_read_whole(tmp_path, scope):
    # The server cuts a response at its row cap without saying so (#929).
    def key(i):
        return (SPEC_KEY.replace('12345', str(i)) if scope == 'observation'
                else NIRCAM_KEY.replace('jw1', f'jw{i}'))
    rows = [{"id": i, "storage_key": key(i), "content_hash": _sha256(b"deployed"),
             "observation": None, "field": None, scope: "x",
             "bucket": "data", "backend": "osn", "status": "active"} for i in range(1200)]
    _make_local(tmp_path, key(1199), b"deployed")

    plan = reg.plan_delete_local(FakePostgrest(tables={'storage_objects': rows}, max_rows=1000),
                                 "x" if scope == 'observation' else None, tmp_path,
                                 field="x" if scope == 'field' else None)
    assert [k for _, k, _ in plan.deletable] == [key(1199)]
    assert plan.absent == [key(i) for i in range(1199)]


def test_exposure_with_only_its_variance_changed_is_kept(tmp_path):
    # Not pushed yet, so the new variance is nowhere in the cloud.
    def exposure(var):
        sci = fits.ImageHDU(np.ones((4, 4), dtype='f4'), name='SCI')
        sci.header['CRVAL1'] = 150.0
        return fits.HDUList([
            fits.PrimaryHDU(), sci,
            fits.ImageHDU(np.zeros((4, 4), dtype='i4'), name='DQ'),
            fits.ImageHDU(np.full((4, 4), var, dtype='f4'), name='VAR_RNOISE')])

    local = _make_local(tmp_path, NIRCAM_KEY, b"")
    exposure(1.0).writeto(local, overwrite=True)
    rows = [{
        "storage_key": NIRCAM_KEY, "content_hash": reg.hash_file(local)[0],
        "size_bytes": local.stat().st_size,
        "observation": None, "field": "cosmos", "bucket": "data", "backend": "osn", "status": "active",
    }]
    exposure(2.0).writeto(local, overwrite=True)

    plan = reg.plan_delete_local(_client(rows), None, tmp_path, field="cosmos")
    assert not plan.deletable
    assert [k for _, k, _ in plan.skipped] == [NIRCAM_KEY]


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------

@pytest.fixture
def drop_local(tmp_path, monkeypatch):
    """Run ``drop-local`` on a scratch root holding a deployed spectrum and one
    re-reduced since; returns ``(run, deployed file, changed file)``."""
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    products = tmp_path / 'products'
    changed_key = SPEC_KEY.replace('12345', '67890')
    deployed = _make_local(products, SPEC_KEY, b"deployed")
    changed = _make_local(products, changed_key, b"re-reduced")
    rows = [{"storage_key": key, "content_hash": _sha256(body), "observation": OBS,
             "bucket": "data", "backend": "osn", "status": "active"}
            for key, body in ((SPEC_KEY, b"deployed"), (changed_key, b"first pass"))]
    monkeypatch.setattr(dcli, 'load_config', lambda *a, **k: {})
    monkeypatch.setattr(dcli, '_gate_admin', lambda config: None)
    monkeypatch.setattr(dcli, 'get_supabase_client', lambda config: _client(rows))

    def run(*args):
        res = CliRunner().invoke(dcli.delete_local, ['--obs', OBS, *args])
        assert res.exit_code == 0, res.output
        return res.output
    return run, deployed, changed


def test_dry_run_deletes_nothing(drop_local):
    run, deployed, changed = drop_local
    out = run()
    assert deployed.exists() and changed.exists()
    assert f"would delete {deployed}" in out and str(changed) not in out


@pytest.mark.parametrize('extra', [[], ['--verify']])   # --verify: accepted, no effect
def test_yes_deletes_only_what_the_cloud_holds(drop_local, extra):
    run, deployed, changed = drop_local
    out = run('--yes', *extra)
    assert not deployed.exists()
    assert changed.read_bytes() == b"re-reduced"
    assert "Kept 1 file(s)" in out
    assert f"campfire pull spec --obs {OBS} --products spectra,exposures,rates" in out


def test_file_rewritten_after_it_was_hashed_is_kept(drop_local, monkeypatch):
    run, deployed, _ = drop_local
    hash_files = reg.hash_files_parallel

    def hash_then_rewrite(paths, **kw):
        out = hash_files(paths, **kw)
        deployed.write_bytes(b"new bytes")
        os.utime(deployed, ns=(1, 1))   # a rewrite, whatever the clock's resolution
        return out
    monkeypatch.setattr(reg, 'hash_files_parallel', hash_then_rewrite)
    assert "changed while files were being checked" in run('--yes')
    assert deployed.read_bytes() == b"new bytes"


def test_field_restore_hint_uses_the_current_pull_syntax(tmp_path, monkeypatch):
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    local = _make_local(tmp_path / 'products', NIRCAM_KEY, b"deployed")
    rows = [{"storage_key": NIRCAM_KEY, "content_hash": _sha256(b"deployed"),
             "observation": None, "field": "cosmos", "bucket": "data", "backend": "osn", "status": "active"}]
    monkeypatch.setattr(dcli, 'load_config', lambda *a, **k: {})
    monkeypatch.setattr(dcli, '_gate_admin', lambda config: None)
    monkeypatch.setattr(dcli, 'get_supabase_client', lambda config: _client(rows))
    res = CliRunner().invoke(dcli.delete_local, ['--field', 'cosmos', '--yes'])
    assert res.exit_code == 0, res.output
    assert not local.exists()
    assert ("campfire pull im --field cosmos --products mosaics,exposures,expmaps"
            in res.output)
    assert "--intermediate" not in res.output

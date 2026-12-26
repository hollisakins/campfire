"""scripts/backfill_mosaic_inputs.py: what it records of the mosaics in the cloud."""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from .fakes import FakePostgrest

pytest.importorskip('tqdm')
SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'backfill_mosaic_inputs.py'


@pytest.fixture(scope='module')
def script():
    spec = importlib.util.spec_from_file_location('backfill_mosaic_inputs', SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def run(script, monkeypatch):
    """Three deployed mosaics: one good, one whose file is not the registered
    one, and one whose manifest was recorded without its inputs (a stopped run)."""
    files, stored = {}, []
    for i, tile in enumerate(['A1', 'A2', 'A3']):
        key = f'data/products/nircam/uds/f444w/mosaic_nircam_f444w_uds_30mas_{tile}_manifest.json'
        files[key] = json.dumps({'schema': 2, 'tile': tile, 'pixel_scale': '30mas', 'inputs': [
            {'filename': 'e0.fits', 'wcs_hash': 'sha256:w0'}, {'filename': 'e1.fits', 'wcs_hash': 'sha256:lost'}]}).encode()
        digest = 'sha256:' + hashlib.sha256(files[key]).hexdigest()
        stored.append({'id': i, 'storage_key': key, 'content_hash': 'sha256:other' if tile == 'A2' else digest,
                       'product_type': 'nircam_mosaic_manifest', 'root': 'live', 'status': 'active', 'field': 'uds'})
    db = FakePostgrest(tables={
        'storage_objects': stored, 'mosaic_inputs': [],
        'mosaic_manifests': [{'manifest_hash': stored[2]['content_hash']}],
        'exposure_wcs': [{'instrument': 'nircam', 'field': 'uds', 'filter': 'f444w', 'filename': 'e0', 'wcs_hash': 'sha256:w0'}]})
    monkeypatch.setattr(script, 'load_config', lambda **_: {})
    monkeypatch.setattr(script, 'get_supabase_client', lambda _: db)
    monkeypatch.setattr(script, 'resolve_backend', lambda *_: SimpleNamespace(bucket='data'))
    monkeypatch.setattr(script, 'make_s3_client', lambda *_, **__: SimpleNamespace(
        get_object=lambda Bucket, Key: {'Body': io.BytesIO(files[Key])}))
    return lambda *argv: (script.main([*argv, '--workers', '1']), db)


def test_every_manifest_that_matches_the_registry_is_recorded(run, capsys):
    code, db = run()
    good = [db.tables['storage_objects'][i]['content_hash'] for i in (0, 2)]
    assert sorted(m['manifest_hash'] for m in db.tables['mosaic_manifests']) == sorted(good)
    assert sorted((r['manifest_hash'], r['filename']) for r in db.tables['mosaic_inputs']) == sorted(
        (h, f) for h in good for f in ('e0.fits', 'e1.fits'))
    out = capsys.readouterr().out
    assert code == 1 and '2 manifests, 4 inputs, errors=1; 1 exposure(s) without' in out
    assert 'does not match its registry hash' in out

    run()       # again: nothing is added twice
    assert len(db.tables['mosaic_manifests']) == 2 and len(db.tables['mosaic_inputs']) == 4


def test_a_dry_run_writes_nothing(run):
    code, db = run('--dry-run', '--limit', '1')
    assert code == 0 and db.upserts == []

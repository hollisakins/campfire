"""scripts/backfill_exposure_wcs.py: what it reads from the cloud and what it writes."""
from __future__ import annotations

import importlib.util
import io
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits

from campfire.storage.hashing import _wcs_digest_from_hdul

from .fakes import FakePostgrest
from .test_exposure_wcs import exposure

pytest.importorskip('tqdm')
SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'backfill_exposure_wcs.py'


@pytest.fixture(scope='module')
def script():
    spec = importlib.util.spec_from_file_location('backfill_exposure_wcs', SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _file(lookup=False, **cards):
    hdul = exposure(lookup, **cards)
    hdul[0].header['EFFEXPTM'] = 100.0
    hdul.append(fits.ImageHDU(np.zeros((200, 400), 'f4'), name='ERR'))
    buf = io.BytesIO()
    hdul.writeto(buf)
    return buf.getvalue(), _wcs_digest_from_hdul(hdul)


@pytest.fixture
def run(script, monkeypatch):
    """Five deployed exposures: recorded already, no hash in the registry, with
    lookup tables, a hash that differs, and a file that is gone."""
    files, stored = {}, []
    for i, (inst, filt, kw, registry) in enumerate([
            ('nircam', 'f444w', {}, True), ('nircam', 'f444w', {'CRVAL1': 35.0}, None),
            ('acswfc', 'f814w', {'lookup': True}, True), ('nircam', 'f444w', {'CRVAL1': 36.0}, 'sha256:other'),
            ('miri', 'f770w', {}, True)]):
        key = f'data/products/{inst}/uds/{filt}/e{i}.fits'
        body, digest = _file(**kw)
        if i != 4:
            files[key] = body
        stored.append({'id': i, 'storage_key': key, 'wcs_hash': digest if registry is True else registry,
                       'product_type': f'{inst}_exposure', 'root': 'live', 'status': 'active', 'field': 'uds'})
    db = FakePostgrest(tables={
        'storage_objects': stored, 'wcs_lookup_tables': [],
        'exposures': [{'id': i, 'instrument': s['storage_key'].split('/')[2], 'field': 'uds',
                       'filter': s['storage_key'].split('/')[4], 'filename': f'e{i}'} for i, s in enumerate(stored)],
        'exposure_wcs': [{'instrument': 'nircam', 'field': 'uds', 'filter': 'f444w', 'filename': 'e0',
                          'wcs_hash': stored[0]['wcs_hash']}]})
    read = []

    def get_object(Bucket, Key, Range=None):
        read.append((Key.rsplit('/')[-1], Range))
        if Key not in files:
            raise OSError('NoSuchKey')
        return {'Body': io.BytesIO(files[Key][:script.FIRST_READ] if Range else files[Key])}

    monkeypatch.setattr(script, 'load_config', lambda **_: {})
    monkeypatch.setattr(script, 'get_supabase_client', lambda _: db)
    monkeypatch.setattr(script, 'resolve_backend', lambda *_: SimpleNamespace(bucket='data'))
    monkeypatch.setattr(script, 'make_s3_client', lambda *_, **__: SimpleNamespace(get_object=get_object))
    return lambda *argv: (script.main([*argv, '--workers', '1']), read, db)


def test_what_is_missing_is_read_and_recorded(run, capsys):
    code, read, db = run()
    head = 'bytes=0-65535'
    # only the exposure with lookup tables is read whole
    assert read[:4] == [('e1.fits', head), ('e2.fits', head), ('e2.fits', None), ('e3.fits', head)]
    assert [(r['filename'], r['wcs_hash']) for r in db.tables['exposure_wcs'][1:]] == [
        (f'e{i}', db.tables['storage_objects'][i]['wcs_hash']) for i in (1, 2)]
    assert db.tables['exposure_wcs'][1]['crval1'] == 35.0 and len(db.tables['wcs_lookup_tables']) == 4
    assert [r.get('exposure_time') for r in db.tables['exposures']] == [None, 100.0, 100.0, None, None]
    # the registry's hash is filled in where it had none, and never replaced
    assert [u.patch for u in db.updates if u.table == 'storage_objects'] == [
        {'wcs_hash': db.tables['exposure_wcs'][1]['wcs_hash']}]
    out = capsys.readouterr().out
    assert code == 1 and 'recorded=2, hash differs=1, errors=1' in out and 'NoSuchKey' in out

    # a second run reads only what is still missing
    read.clear()
    run()
    assert {name for name, _ in read} == {'e3.fits', 'e4.fits'}


def test_a_dry_run_writes_nothing(run):
    _, read, db = run('--dry-run', '--limit', '1')
    assert len(read) == 1 and db.updates == [] and db.upserts == []

"""A file ``cfpipe`` rewrites while a push is running (#928).

The real uploader, registration, local mirror and planner, with only the PUT
faked: whenever the file is rewritten, the registry must describe the bytes the
cloud has, the next push must send the new version, and `drop-local` must keep it.
"""
import hashlib
import os
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from campfire_layout import KeyScheme, Scope, storage_key

from campfire.config import products_dir
from campfire.db.store import LocalStore
from campfire.deploy import push, r2, registry
from campfire.deploy.r2 import UploadTask
from campfire.storage.hashing import exposure_identity
from tests.fakes import FakePostgrest

#: How the bytes go up: presigned URLs, or S3 credentials of one's own.
CONFIGS = {
    'login': {},
    'service-role': {'supabase': {'_auth_mode': 'service_role'},
                     'r2_osn': {'endpoint': 'https://osn.invalid', 'access_key_id': 'k',
                                'secret_access_key': 's', 'bucket_name': 'b'}},
}


def _spec(version: str) -> bytes:
    return f'spectrum {version}'.encode()      # same size: only the mtime moves


def _exposure(version: str) -> bytes:
    """An exposure; versions differ in the read-noise variance only."""
    import io
    buf = io.BytesIO()
    fits.HDUList([fits.PrimaryHDU()] + [
        fits.ImageHDU(np.full((4, 4), v, dtype=t), name=n) for n, v, t in
        (('SCI', 1, 'f4'), ('ERR', 1, 'f4'), ('DQ', 0, 'i4'), ('VAR_RNOISE', int(version[1:]), 'f4'))
    ]).writeto(buf)
    return buf.getvalue()


PRODUCTS = {
    'spectrum': (_spec, storage_key('nirspec_spec', Scope(obs='obs1'), 'obs1_prism_clear_1_spec.fits',
                                    scheme=KeyScheme.CANONICAL), {'obs': 'obs1'}),
    'exposure': (_exposure, storage_key('nircam_exposure', Scope(field='cosmos', filt='f444w'),
                                        'jw1_nrcalong.fits', scheme=KeyScheme.CANONICAL),
                 {'field': 'cosmos'}),
}


def _sha(data: bytes) -> str:
    return 'sha256:' + hashlib.sha256(data).hexdigest()


class Archive:
    """One local file, the cloud's copy of its key, the registry and the mirror."""

    def __init__(self, root, monkeypatch, product, mode='login'):
        self.config = CONFIGS[mode]
        monkeypatch.setenv('CAMPFIRE_ROOT', str(root))
        self.body, self.key, self.scope = PRODUCTS[product]
        self.path = products_dir() / Path(self.key).relative_to('data/products')
        self.path.parent.mkdir(parents=True)
        self.task = UploadTask(self.path, self.key, 'application/fits')
        self.cloud: dict[str, bytes] = {}
        self.client = FakePostgrest()
        self.store = LocalStore(root / 'meta' / 'campfire.db')
        self.during_put = lambda: None
        self.clock = 1_700_000_000
        monkeypatch.setattr(r2, 'request_presigned_urls', lambda config, tasks, **kw: {
            t.r2_key: 'https://uaz1.osn.mghpcc.org/' + t.r2_key for t in tasks})
        monkeypatch.setattr(r2, '_upload_to_presigned_url',
                            lambda session, url, path, ctype, **kw: self._put(path))
        monkeypatch.setattr('campfire.deploy.backend.make_s3_client', lambda *a, **kw: None)
        monkeypatch.setattr('campfire.deploy.retain.retain_before_direct_upload', lambda *a, **kw: None)
        monkeypatch.setattr('campfire.deploy.supabase.get_supabase_client', lambda config: None)
        monkeypatch.setattr(r2, 'upload_to_r2',
                            lambda client, bucket, path, *a, **kw: self._put(path))

    def write(self, version):
        self.path.write_bytes(self.body(version))
        self.clock += 10
        os.utime(self.path, (self.clock, self.clock))

    def _put(self, path):
        self.cloud[self.key] = Path(path).read_bytes()
        self.during_put()

    def push(self, *, before=None, during=None, after=None):
        """One push, with the file rewritten as *version* before its upload,
        during it, or between the upload and its registration."""
        self.during_put = (lambda: self.write(during)) if during else (lambda: None)
        plan, _ = push.plan_remote_push(self.client, self.store, [self.task], backend='osn',
                                        progress=False, apply_backfill=True)
        if before:
            self.write(before)
        flusher = push.registration_flusher(self.client, self.store, plan, backend='osn')
        result = r2.upload_files_parallel(self.config, plan.to_upload, backend='osn',
                                          on_success=flusher.add, guard=plan.sending)
        if after:
            self.write(after)
        flusher.flush()
        return result

    @property
    def row(self):
        rows = self.client.rows('storage_objects')
        return rows[0] if rows else None

    def droppable(self):
        plan = registry.plan_delete_local(self.client, self.scope.get('obs'), products_dir(),
                                          field=self.scope.get('field'))
        return [k for _, k, _ in plan.deletable]


@pytest.mark.parametrize('mode', sorted(CONFIGS))
@pytest.mark.parametrize('product', sorted(PRODUCTS))
@pytest.mark.parametrize('deployed', [False, True], ids=['new', 'changed'])
@pytest.mark.parametrize('when', ['before', 'during', 'after'])
def test_rewritten_file_is_sent_by_the_next_push(tmp_path, monkeypatch, capsys,
                                                 product, mode, deployed, when):
    archive = Archive(tmp_path, monkeypatch, product, mode)
    if deployed:
        archive.write('v1')
        assert archive.push()[:2] == (1, 0)
        assert archive.droppable() == [archive.key]
    archive.write('v2')

    ok, failed, messages = archive.push(**{when: 'v3'})

    if when == 'after':                     # v2 went up whole, and is what is registered
        assert (ok, failed) == (1, 0)
        assert archive.row['content_hash'] == _sha(archive.body('v2')) == _sha(archive.cloud[archive.key])
        assert 'push again' in capsys.readouterr().out
    else:                                   # not known to be v2 or v3: not registered
        assert (ok, failed) == (0, 1)
        assert 'rewritten on disk' in messages[0] and 'push again' in messages[0]
        assert (archive.row or {}).get('content_hash') == (_sha(archive.body('v1')) if deployed else None)
    if when == 'before':                    # caught in time: the cloud still has what is registered
        assert archive.cloud.get(archive.key) == (archive.body('v1') if deployed else None)
    assert archive.droppable() == []        # the only copy of v3

    assert archive.push()[:2] == (1, 0)
    assert archive.cloud[archive.key] == archive.path.read_bytes() == archive.body('v3')
    assert archive.row['content_hash'] == _sha(archive.body('v3'))
    assert archive.push() == (0, 0, [])     # and now it is up to date
    assert archive.droppable() == [archive.key]


def test_registered_digests_are_those_of_the_file_sent(tmp_path, monkeypatch):
    archive = Archive(tmp_path, monkeypatch, 'exposure')
    archive.write('v1')
    sent = exposure_identity(archive.path)
    archive.push(after='v2')
    assert (archive.row['sci_dq_hash'], archive.row['wcs_hash'], archive.row['err_hash']) == sent


def test_science_hash_of_a_rewritten_file_is_not_registered(tmp_path, monkeypatch):
    # It is computed from the file on disk at registration: that is v2 by then.
    monkeypatch.setattr(registry, '_science_hash_for', lambda key, path: _sha(path.read_bytes()))
    archive = Archive(tmp_path, monkeypatch, 'spectrum')
    archive.write('v1')
    archive.push(after='v2')
    assert archive.row['science_hash'] is None
    archive.push()
    assert archive.row['science_hash'] == _sha(archive.body('v2'))

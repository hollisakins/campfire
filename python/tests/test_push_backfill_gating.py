"""`plan_remote_push` must not write to the registry unless it is really pushing.

Planning is also what a dry run does: `campfire push --dry-run` and scoped
`campfire status` both call `plan_remote_push` and then return. The legacy
exposure rows' reconciliation produces registry UPDATEs, so it is gated behind an
explicit `apply_backfill` — otherwise a command advertised as a read-only diff
mutates `storage_objects`.
"""
import numpy as np
import pytest
from astropy.io import fits
from campfire_layout import KeyScheme, Scope, storage_key

from postgrest.exceptions import APIError

from campfire.deploy import push as push_mod, registry
from campfire.deploy.r2 import UploadTask
from campfire.storage.hashing import compute_file_hash, exposure_identity
from tests.fakes import FakePostgrest


@pytest.fixture
def legacy_exposure(tmp_path):
    """An exposure + the registry row, older than `err_hash`, that reconciles to it."""
    sci = fits.ImageHDU(np.arange(16, dtype='f4').reshape(4, 4), name='SCI')
    for key, value in {
        'CTYPE1': 'RA---TAN', 'CTYPE2': 'DEC--TAN',
        'CRPIX1': 2.0, 'CRPIX2': 2.0, 'CRVAL1': 150.0, 'CRVAL2': 2.0,
        'CD1_1': -8.6e-6, 'CD2_2': 8.6e-6,
    }.items():
        sci.header[key] = value
    dq = fits.ImageHDU(np.zeros((4, 4), dtype='i4'), name='DQ')
    path = tmp_path / 'jw001_nrca1.fits'
    fits.HDUList([fits.PrimaryHDU(), sci, dq]).writeto(path)

    key = storage_key('nircam_exposure', Scope(field='cosmos', filt='f444w'),
                      path.name, scheme=KeyScheme.CANONICAL)
    task = UploadTask(path, key, 'application/fits')
    sci_dq, wcs, err = exposure_identity(path)
    row = {
        'storage_key': key, 'status': 'active', 'backend': 'osn',
        'content_hash': compute_file_hash(path),   # cloud bytes ARE these bytes
        'sci_dq_hash': sci_dq, 'wcs_hash': wcs, 'err_hash': None,   # ...but no errors recorded
    }
    return task, row, err


def test_planning_alone_does_not_write_to_the_registry(legacy_exposure):
    task, row, err = legacy_exposure
    client = FakePostgrest(tables={'storage_objects': [row]})

    plan, _rows = plan_remote_push_default(client, [task])

    # The reconciliation is still *derived* — a dry run reports it accurately.
    assert plan.unchanged == [task]
    assert plan.backfill == [(task.r2_key, row['content_hash'], {'err_hash': err})]
    assert 'reconciled' in plan.summary()
    # ...but nothing was written.
    assert client.updates == []


def test_backfill_written_only_when_opted_in(legacy_exposure):
    task, row, err = legacy_exposure
    client = FakePostgrest(tables={'storage_objects': [row]})

    push_mod.plan_remote_push(client, None, [task], backend='osn',
                              progress=False, apply_backfill=True)

    assert [u.patch for u in client.updates] == [{'err_hash': err}]
    assert row['err_hash'] == err   # the registry row was reconciled in place


@pytest.mark.parametrize('moved', [{'content_hash': 'sha256:' + '1' * 64},
                                   {'err_hash': 'sha256:' + '2' * 64}])
def test_backfill_leaves_a_row_uploaded_meanwhile_alone(legacy_exposure, moved):
    task, row, err = legacy_exposure
    entry = (task.r2_key, row['content_hash'], {'err_hash': err})
    row.update(moved)                       # another reducer pushed since the plan
    before = dict(row)
    client = FakePostgrest(tables={'storage_objects': [row]})
    assert registry.backfill_exposure_digests(client, [entry]) == 0
    assert row == before


def test_a_server_without_err_hash_can_be_pushed_to(legacy_exposure):
    # A client from `dev` is ahead of the production database until a release.
    task, row, err = legacy_exposure
    del row['err_hash']
    client = FakePostgrest(tables={'storage_objects': [row]})
    message = {'code': '42703', 'message': 'column storage_objects.err_hash does not exist'}
    client.inject_error(APIError(message), table='storage_objects', op='select')

    plan, rows = push_mod.plan_remote_push(client, None, [task], backend='osn',
                                           progress=False, apply_backfill=True)
    assert plan.unchanged == [task] and client.updates == []

    message = {'code': 'PGRST204', 'message': "Could not find the 'err_hash' column"}
    client.inject_error(APIError(message), table='storage_objects', op='upsert')
    new = {**row, 'err_hash': err}
    assert registry.upsert_storage_objects(client, [new]) == 1
    assert 'err_hash' not in client.upserts[-1].data[0]

    # Any other refusal is raised as before.
    client.inject_error(APIError({'code': '42501', 'message': 'err_hash: permission denied'}),
                        table='storage_objects', op='upsert')
    with pytest.raises(APIError):
        registry.upsert_storage_objects(client, [new])


def plan_remote_push_default(client, tasks):
    """Call with the default gating — what a dry run gets."""
    return push_mod.plan_remote_push(client, None, tasks, backend='osn',
                                     progress=False)

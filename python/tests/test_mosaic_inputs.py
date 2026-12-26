"""What a mosaic was built from, as the deploy records it (campfire.deploy.mosaic_inputs)."""
import hashlib
import json

import pytest

from campfire.deploy import mosaic_inputs as mi
from campfire.deploy.r2 import UploadTask

from .fakes import FakePostgrest

KEY = 'data/products/nircam/uds/f444w/mosaic_nircam_f444w_uds_30mas_{}_manifest.json'


def manifest(tile, *inputs, **kw):
    return json.dumps({'instrument': 'nircam', 'field': 'uds', 'filter': 'f444w', 'tile': tile, 'pixel_scale': '30mas',
                       'epoch': '', 'pipeline_version': '1.1.0', 'config': {'x': 1}, **kw, 'inputs': [
                           {'filename': f'{name}.fits', 'wcs_hash': wcs, 'program': '01837', 'detector': 'nrcalong',
                            'file_hash': 'sha256:f', 'mtime_ns': 1} for name, wcs in inputs]}).encode()


def sha(data):
    return f'sha256:{hashlib.sha256(data).hexdigest()}'


@pytest.fixture
def deployed(tmp_path):
    """Two tiles' manifests on disk: the cloud holds tile A's, and an older one of B's."""
    a, b = manifest('A', ('e1', 'sha256:1'), ('e2', 'sha256:2')), manifest('B', ('e1', 'sha256:1'))
    tasks = []
    for tile, data in (('A', a), ('B', b)):
        path = tmp_path / f'{tile}.json'
        path.write_bytes(data)
        tasks.append(UploadTask(local_path=path, r2_key=KEY.format(tile), content_type='application/json'))
    row = {'root': 'live', 'status': 'active'}
    db = FakePostgrest(tables={'storage_objects': [
        {**row, 'id': 1, 'storage_key': KEY.format('A'), 'content_hash': sha(a)},
        {**row, 'id': 2, 'storage_key': KEY.format('B'), 'content_hash': 'sha256:older'}],
        'mosaic_manifests': [], 'mosaic_inputs': [], 'exposure_wcs': [
            {'instrument': 'nircam', 'field': 'uds', 'filter': 'f444w', 'filename': n, 'wcs_hash': h}
            for n, h in (('e1', 'sha256:1'), ('e2', 'sha256:realigned'))]})
    return db, tasks, a


def test_only_the_manifest_the_cloud_holds_is_recorded(deployed):
    db, tasks, a = deployed
    records = mi.record_deployed(db, tasks)
    assert db.tables['mosaic_manifests'] == [{
        'manifest_hash': sha(a), 'storage_key': KEY.format('A'), 'instrument': 'nircam', 'field': 'uds', 'tile': 'A',
        'filter': 'f444w', 'pixel_scale': '30mas', 'epoch': '', 'pipeline_version': '1.1.0'}]
    assert db.tables['mosaic_inputs'][0] == {
        'manifest_hash': sha(a), 'filename': 'e1.fits', 'wcs_hash': 'sha256:1', 'visit': None, 'detector': 'nrcalong',
        'date_obs': None, 'program_id': '01837', 'calibration_software_version': None, 'calibration_context': None}
    # the manifest goes in before the rows that refer to it
    assert [u.table for u in db.upserts] == ['mosaic_manifests', 'mosaic_inputs']
    mi.record_deployed(db, tasks)      # again: nothing new
    assert len(db.tables['mosaic_inputs']) == 2
    # e2 was re-aligned since: its drizzled WCS is lost, and the newer one is not taken for it
    assert mi.without_wcs(db, records) == ['e2.fits']


def test_a_manifest_takes_from_its_key_what_an_older_one_does_not_name():
    data = json.dumps({'tile': 'A', 'pixel_scale': '30mas', 'inputs': [{'filename': 'e1.fits'}]}).encode()
    head, inputs = mi.manifest_rows(KEY.format('A'), data)
    assert (head['instrument'], head['field'], head['filter'], head['epoch']) == ('nircam', 'uds', 'f444w', '')
    assert inputs[0]['wcs_hash'] is None and mi.input_wcs(FakePostgrest(), [(head, inputs)]) == {}
    with pytest.raises(ValueError, match='does not name its tile'):
        mi.manifest_rows(KEY.format('A'), b'{"pixel_scale": "30mas"}')

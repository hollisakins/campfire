"""The release bundle: the one small archive of a release a reader keeps."""
import gzip
import hashlib
import io
import json
import tarfile

import pytest

from campfire import dr_bundle as B

from .fakes import FakePostgrest

TAG = 'nirspec-v1.0'


class FakeS3:
    def __init__(self, objects):
        self.objects, self.puts, self.deletes = dict(objects), [], []

    def get_object(self, Bucket, Key):
        return {'Body': io.BytesIO(self.objects[Key])}

    def put_object(self, Bucket, Key, Body, **kw):
        self.objects[Key] = Body
        self.puts.append(Key)

    def delete_object(self, Bucket, Key):
        self.objects.pop(Key, None)
        self.deletes.append(Key)


def _gz(rows):
    return gzip.compress(('\n'.join(json.dumps(r) for r in rows) + '\n').encode(), mtime=0)


def _fixture(*, bundle=None, ready=True):
    files = {s: _gz([{'id': 1, 'table': s}]) for s in ('objects', 'spectra', 'manifest')}
    s3 = FakeS3({f'dr/{TAG}/exports/{s}/public.jsonl.gz': b for s, b in files.items()})
    s3.objects[f'dr/{TAG}/exports/spectra/ember.jsonl.gz'] = _gz([{'id': 9, 'secret': True}])
    s3.objects[f'dr/{TAG}/page/0123456789abcdef/nz.png'] = b'PNG'
    ledger = [{'tag': TAG, 'stream': s, 'partition': 'public', 'storage_key': f'dr/{TAG}/exports/{s}/public.jsonl.gz',
               'sha256': 'sha256:' + hashlib.sha256(b).hexdigest(), 'rows': 1, 'state': 'ready' if ready else 'building'}
              for s, b in files.items()]
    ledger.append({'tag': TAG, 'stream': 'spectra', 'partition': 'ember', 'state': 'ready', 'rows': 1, 'sha256': None,
                   'storage_key': f'dr/{TAG}/exports/spectra/ember.jsonl.gz'})
    calls = []

    def bundle_set(params):
        calls.append(params)
        return {'tag': TAG, 'storage_key': params['p_bundle']['storage_key'], 'removed_key': (bundle or {}).get('storage_key')}
    release = {'tag': TAG, 'state': 'ready', 'scope': 'nirspec', 'field': None, 'version_label': 'v1.0',
               'components': ['nirspec'], 'counts': {'spectra': 5, 'public': {'spectra': 4, 'programs': 2}},
               'frozen_at': '2026-11-01T00:00:00Z', 'published_at': '2026-11-02T10:00:00Z', 'doi': '10.5281/zenodo.1',
               'authors': [{'name': 'Ada Lovelace'}], 'page_md': '# What is in it\n\n![n(z)](nz.png)', 'dr_format_version': 1,
               'bundle': bundle, 'notes': 'first', 'known_issues': None}
    client = FakePostgrest(tables={
        'dr_releases': [release], 'dr_exports': ledger,
        'dr_docs': [{'tag': TAG, 'slug': 'reduction', 'markdown': '# How', 'position': 0}],
        'dr_manifest': [{'tag': TAG, 'component': 'page', 'storage_key': f'dr/{TAG}/page/0123456789abcdef/nz.png'}],
    }, rpc_handlers={'dr_bundle_set': bundle_set})
    return client, s3, calls


def _members(data):
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as tar:
        return {m.name: tar.extractfile(m).read() for m in tar.getmembers()}


def test_the_bundle_holds_the_public_release_and_nothing_proprietary(tmp_path):
    client, s3, calls = _fixture()
    out = tmp_path / 'b.tar.gz'
    result = B.build_bundle(client, s3, 'data', TAG, out_path=str(out))
    got = _members(out.read_bytes())
    root = f'campfire-{TAG}/'
    assert sorted(got) == sorted(root + n for n in (
        'README.md', 'CITATION.txt', 'CITATION.bib', 'release.json', 'download.sh', 'docs/reduction.md', 'nz.png',
        'docs/data-model.md', 'tables/objects.ecsv', 'tables/spectra.ecsv', 'tables/files.ecsv'))
    # the data model the tables follow travels with them, and each table names it
    assert got[root + 'docs/data-model.md'].startswith(b'# Data model: spectroscopy/1')
    assert b'"data_model":"spectroscopy/1"' in got[root + 'tables/objects.ecsv']
    assert got[root + 'CITATION.txt'] == b'Ada Lovelace (November 2026). CAMPFIRE NIRSpec data release v1.0. doi:10.5281/zenodo.1\n'
    assert got[root + 'README.md'].startswith(b'# What is in it') and got[root + 'nz.png'] == b'PNG'
    assert b'campfire pull spec --all --dr nirspec-v1.0' in got[root + 'download.sh']
    # the client is not on PyPI: the script names the install that works, and is valid shell
    assert b'campfire @ git+https://github.com/hollisakins/campfire.git#subdirectory=python' in got[root + 'download.sh']
    assert b'pip install campfire\n' not in got[root + 'download.sh']
    import subprocess
    assert subprocess.run(['sh', '-n'], input=got[root + 'download.sh']).returncode == 0
    record = json.loads(got[root + 'release.json'])
    assert record['name'] == 'NIRSpec data release v1.0' and record['contents'] == {'spectra': 4, 'programs': 2}
    assert [t['file'] for t in record['tables']] == ['tables/files.ecsv', 'tables/objects.ecsv', 'tables/spectra.ecsv']
    assert record['tables'][1]['rows'] == 1
    # the tables are ECSV, a reader's format, and the proprietary program's file is not in them
    assert got[root + 'tables/objects.ecsv'].startswith(b'# %ECSV 1.0\n')
    assert b'secret' not in b''.join(v for k, v in got.items() if k.endswith('.ecsv'))

    # uploaded under its own hash, and recorded
    sha = hashlib.sha256(out.read_bytes()).hexdigest()
    assert result['storage_key'] == f'dr/{TAG}/bundle/{sha[:16]}/campfire-{TAG}.tar.gz' and result['uploaded']
    assert s3.puts[-1] == result['storage_key'] and calls[0]['p_bundle']['sha256'] == f'sha256:{sha}'
    # each table also on its own, gzipped beside the bundle, and recorded with it
    tables = calls[0]['p_bundle']['tables']
    assert sorted(tables) == ['files', 'objects', 'spectra'] and sorted(s3.puts[:-1]) == sorted(t['storage_key'] for t in tables.values())
    objects = tables['objects']
    assert objects['storage_key'] == f"dr/{TAG}/bundle/{objects['sha256'][7:23]}/{TAG}_objects.ecsv.gz"
    assert gzip.decompress(s3.objects[objects['storage_key']]) == got[root + 'tables/objects.ecsv']


def test_the_bundle_is_deterministic_and_replaces_the_previous_one():
    client, s3, _ = _fixture()
    first = B.build_bundle(client, s3, 'data', TAG)
    # the same release again: the same bytes, the same key
    client2, s3b, calls2 = _fixture(bundle={'storage_key': first['storage_key'], 'tables': first['tables']})
    again = B.build_bundle(client2, s3b, 'data', TAG)
    assert again['storage_key'] == first['storage_key'] and not again['uploaded'] and s3b.puts == [] and calls2 == []
    # an edited page: a new key, and the old object is deleted
    old = f'dr/{TAG}/bundle/aaaaaaaaaaaaaaaa/campfire-{TAG}.tar.gz'
    client3, s3c, _ = _fixture(bundle={'storage_key': old})
    s3c.objects[old] = b'old'
    edited = B.build_bundle(client3, s3c, 'data', TAG)
    assert edited['uploaded'] and edited['removed_key'] == old and s3c.deletes == [old]
    # a bundle recorded before the tables were (no `tables`) is rebuilt, not taken as current
    client4, s3d, calls4 = _fixture(bundle={'storage_key': first['storage_key']})
    assert B.build_bundle(client4, s3d, 'data', TAG)['uploaded'] and len(calls4) == 1


def test_a_field_bundle_holds_the_fields_file_list():
    client, s3, _ = _fixture()
    rel = client.tables['dr_releases'][0]
    rel.update(tag='cosmos-v1.3', scope='nircam', field='cosmos', version_label='v1.3', page_md=None,
               counts={'by_component': {'nircam/cosmos': {'area_arcmin2': 148.4}}})
    key = 'dr/cosmos-v1.3/exports/manifest/nircam_cosmos.jsonl.gz'
    s3.objects[key] = _gz([{'storage_key': 'k'}])
    client.tables['dr_exports'][:] = [{'tag': 'cosmos-v1.3', 'stream': 'manifest', 'partition': 'nircam/cosmos',
                                       'storage_key': key, 'sha256': None, 'rows': 1, 'state': 'ready'}]
    client.tables['dr_docs'][:] = []
    client.tables['dr_manifest'][:] = []
    got = _members(B.assemble(rel, B.collect_members(client, s3, 'data', rel)))
    root = 'campfire-cosmos-v1.3/'
    assert root + 'tables/files.ecsv' in got and root + 'tables/objects.ecsv' not in got
    assert b'campfire pull im --field cosmos --dr cosmos-v1.3' in got[root + 'download.sh']
    assert got[root + 'README.md'] == b'# NIRCam / COSMOS: Release v1.3\n'
    assert json.loads(got[root + 'release.json'])['contents'] == {'area_arcmin2': 148.4}


def test_no_bundle_before_the_export_is_complete():
    client, s3, _ = _fixture(ready=False)
    with pytest.raises(B.BundleError, match='not complete'):
        B.build_bundle(client, s3, 'data', TAG)
    assert s3.puts == []

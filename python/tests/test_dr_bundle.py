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


SPEC = b'a stamped spectrum'
#: the manifest's export rows: a stamped FITS, a sidecar copied as it is, a file not archived yet
MANIFEST = [
    {'storage_key': 'data/products/nirspec/ceers1/ceers1_prism_clear_7_spec.fits', 'component': 'nirspec', 'program_slug': 'ceers',
     'field': None, 'product_type': 'nirspec_spec', 'spectrum_name': 'ceers1_prism_clear_7', 'backend': 'osn', 'bucket': 'data',
     'content_hash': 'sha256:' + 'a' * 64, 'science_hash': 'sha256:' + 'b' * 64, 'size_bytes': len(SPEC), 'byte_state': 'stamped',
     'archive_key': f"public/{hashlib.sha256(SPEC).hexdigest()}/products/nirspec/ceers1/ceers1_prism_clear_7_spec.fits",
     'stamped_hash': 'sha256:' + hashlib.sha256(SPEC).hexdigest()},
    {'storage_key': 'data/products/nirspec/ceers1/ceers1_prism_clear_7_1d.json', 'component': 'nirspec', 'program_slug': 'ceers',
     'field': None, 'product_type': 'spectrum_1d_json', 'spectrum_name': 'ceers1_prism_clear_7', 'backend': 'osn', 'bucket': 'data',
     'content_hash': 'sha256:' + hashlib.sha256(b'{}').hexdigest(), 'science_hash': None, 'size_bytes': 2, 'byte_state': 'copied',
     'archive_key': f"public/{hashlib.sha256(b'{}').hexdigest()}/products/nirspec/ceers1/ceers1_prism_clear_7_1d.json",
     'stamped_hash': None},
    {'storage_key': 'data/products/nirspec/ceers1/ceers1_prism_clear_7_zfit.fits', 'component': 'nirspec', 'program_slug': 'ceers',
     'field': None, 'product_type': 'zfit', 'spectrum_name': 'ceers1_prism_clear_7', 'backend': 'osn', 'bucket': 'data',
     'content_hash': 'sha256:' + 'c' * 64, 'science_hash': None, 'size_bytes': 7, 'byte_state': 'pending',
     'archive_key': None, 'stamped_hash': None},
]


def _gz(rows):
    return gzip.compress(('\n'.join(json.dumps(r) for r in rows) + '\n').encode(), mtime=0)


def _fixture(*, bundle=None, ready=True):
    files = {'objects': _gz([{'object_id': 1, 'object_name': 'J1'}]), 'spectra': _gz([{'spectrum_id': 1, 'spectrum_name': 's1'}])}
    files['manifest'] = _gz(MANIFEST)
    s3 = FakeS3({f'dr/{TAG}/exports/{s}/public.jsonl.gz': b for s, b in files.items()})
    s3.objects[f'dr/{TAG}/exports/spectra/ember.jsonl.gz'] = _gz([{'spectrum_id': 9, 'spectrum_name': 'secret'}])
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
        'README.md', 'CITATION.txt', 'CITATION.bib', 'LICENSE.txt', 'SHA256SUMS', 'release.json', 'download.sh',
        'docs/reduction.md', 'nz.png', 'docs/data-model.md', 'docs/data-model.json',
        'tables/objects.ecsv', 'tables/spectra.ecsv', 'tables/files.ecsv',
        'tables/objects.fits', 'tables/spectra.fits', 'tables/files.fits',
        # who observed what: built from the program and observation records, not an export
        'tables/programs.ecsv', 'tables/observations.ecsv', 'tables/programs.fits', 'tables/observations.fits',
        'tables/pointings.ecsv', 'tables/pointings.fits',
        'tables/shutters.ecsv', 'tables/shutters.fits'))
    # the data model the tables follow travels with them, and each table names it
    assert got[root + 'docs/data-model.md'].startswith(b'# Data model: spectroscopy/1')
    model = json.loads(got[root + 'docs/data-model.json'])
    assert (model['model'], model['version']) == ('spectroscopy', 1) and model['tables']['files']['key'] == ['path']
    assert b'"data_model":"spectroscopy/1"' in got[root + 'tables/objects.ecsv']
    assert got[root + 'CITATION.txt'] == b'Ada Lovelace (November 2026). CAMPFIRE NIRSpec release v1.0. doi:10.5281/zenodo.1\n'
    assert got[root + 'README.md'].startswith(b'# What is in it') and got[root + 'nz.png'] == b'PNG'
    assert b'creativecommons.org/licenses/by/4.0/' in got[root + 'LICENSE.txt']
    # SHA256SUMS covers every other file of the bundle, the file list among them
    sums = dict(reversed(line.split('  ', 1)) for line in got[root + 'SHA256SUMS'].decode().splitlines())
    assert sorted(sums) == sorted(k[len(root):] for k in got if k != root + 'SHA256SUMS')
    assert all(hashlib.sha256(got[root + name]).hexdigest() == sha for name, sha in sums.items())
    # download.sh needs curl alone (no client, no account), and is valid shell
    script = got[root + 'download.sh']
    assert b'curl -fL' in script and b'campfire pull' not in script and b'pip install' not in script
    import subprocess
    assert subprocess.run(['sh', '-n'], input=script).returncode == 0
    record = json.loads(got[root + 'release.json'])
    assert record['name'] == 'NIRSpec release v1.0' and record['contents'] == {'spectra': 4, 'programs': 2}
    # the data model's tables, in its order (a release carries no photometry)
    assert [t['file'] for t in record['tables']] == ['tables/objects.ecsv', 'tables/spectra.ecsv', 'tables/programs.ecsv',
                                                    'tables/observations.ecsv', 'tables/pointings.ecsv', 'tables/shutters.ecsv',
                                                    'tables/files.ecsv']
    assert record['tables'][0]['rows'] == 1 and record['tables'][0]['fits'] == 'tables/objects.fits'
    assert record['tables'][0]['fits_sha256'] == 'sha256:' + hashlib.sha256(got[root + 'tables/objects.fits']).hexdigest()
    assert set(model['tables']['objects']) == {'name', 'description', 'key', 'data_models', 'surfaces', 'columns'}
    assert not [t for t in model['tables'] if 'photometry' in t or t == 'catalog_matches']
    assert not {'photo_z', 'has_photometry'} & {c['name'] for c in model['tables']['objects']['columns']}
    assert b'photo_z' not in got[root + 'tables/objects.ecsv'] and b'photometry' not in got[root + 'LICENSE.txt']
    assert record['license'] == 'CC-BY-4.0' and record['data_model'] == 'spectroscopy/1'
    assert record['files'] == {'count': 3, 'size_bytes': len(SPEC) + 2 + 7, 'download_base': 'https://download.campfire-jwst.org'}
    # the tables are ECSV, a reader's format, and the proprietary program's file is not in them
    assert got[root + 'tables/objects.ecsv'].startswith(b'# %ECSV 1.0\n')
    assert b'secret' not in b''.join(v for k, v in got.items() if k.endswith('.ecsv'))

    # uploaded under its own hash, and recorded
    sha = hashlib.sha256(out.read_bytes()).hexdigest()
    assert result['storage_key'] == f'dr/{TAG}/bundle/{sha[:16]}/campfire-{TAG}.tar.gz' and result['uploaded']
    assert s3.puts[-1] == result['storage_key'] and calls[0]['p_bundle']['sha256'] == f'sha256:{sha}'
    # each table also on its own, gzipped beside the bundle, and recorded with it
    tables = calls[0]['p_bundle']['tables']
    assert sorted(tables) == ['files', 'objects', 'observations', 'pointings', 'programs', 'shutters', 'spectra'] and sorted(s3.puts[:-1]) == sorted(t['storage_key'] for t in tables.values())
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
    rel.update(tag='cosmos-v1.3', scope='imaging', field='cosmos', version_label='v1.3', page_md=None,
               components=['miri/cosmos', 'nircam/cosmos'],
               counts={'by_component': {'nircam/cosmos': {'area_arcmin2': 148.4}, 'miri/cosmos': {'mosaics': 1}}})
    key = 'dr/cosmos-v1.3/exports/manifest/nircam_cosmos.jsonl.gz'
    mosaic = {'storage_key': 'data/products/nircam/cosmos/f444w/mosaic_nircam_f444w_cosmos_30mas_full_sci.fits.gz',
              'component': 'nircam/cosmos', 'field': 'cosmos', 'product_type': 'nircam_mosaic', 'content_hash': 'sha256:' + 'd' * 64,
              'size_bytes': 100, 'byte_state': 'copied', 'archive_key': 'public/' + 'd' * 64 + '/products/nircam/cosmos/f444w/m_sci.fits.gz',
              'delivered_hash': 'sha256:' + 'e' * 64, 'delivered_size_bytes': 40,
              'mosaics': [{'instrument': 'nircam', 'tile': 'full', 'filter': 'f444w', 'pixel_scale': '30mas',
                           'extension': 'sci', 'epoch': None}]}
    # the other instrument of the field: its own export file, the same tables
    key_miri = 'dr/cosmos-v1.3/exports/manifest/miri_cosmos.jsonl.gz'
    miri = {'storage_key': 'data/products/miri/cosmos/f770w/mosaic_miri_f770w_cosmos_60mas_full_sci.fits.gz',
            'component': 'miri/cosmos', 'field': 'cosmos', 'product_type': 'miri_mosaic', 'content_hash': 'sha256:' + 'b' * 64,
            'size_bytes': 80, 'byte_state': 'copied', 'archive_key': 'public/' + 'b' * 64 + '/products/miri/cosmos/f770w/m_sci.fits.gz',
            'delivered_hash': 'sha256:' + 'c' * 64, 'delivered_size_bytes': 30,
            'mosaics': [{'instrument': 'miri', 'tile': 'full', 'filter': 'f770w', 'pixel_scale': '60mas',
                         'extension': 'sci', 'epoch': None}]}
    s3.objects[key_miri] = _gz([miri])
    manifest = json.dumps({'field': 'cosmos', 'filter': 'f444w', 'tile': 'full', 'pixel_scale': '30mas', 'epoch': '',
                           'pipeline_version': '2.3.0', 'inputs': [
                               {'filename': 'jw01727002001_02101_00002_nrcalong_crf.fits', 'visit': 'jw01727002001', 'detector': 'nrcalong',
                                'date_obs': '2023-01-05', 'program': '01727', 'cal_ver': '1.14.0', 'crds_ctx': 'jwst_1210.pmap',
                                'file_hash': 'sha256:' + '1' * 64, 'wcs_hash': 'x', 'size': 9, 'mtime_ns': 1},
                               {'filename': 'jw01727002001_02101_00001_nrcalong_crf.fits', 'visit': 'jw01727002001', 'detector': 'nrcalong'}]}).encode()
    mkey = 'public/' + hashlib.sha256(manifest).hexdigest() + '/products/nircam/cosmos/f444w/mosaic_nircam_f444w_cosmos_30mas_full_manifest.json'
    s3.objects[mkey] = manifest
    mrow = {'storage_key': 'data/products/nircam/cosmos/f444w/mosaic_nircam_f444w_cosmos_30mas_full_manifest.json',
            'component': 'nircam/cosmos', 'field': 'cosmos', 'product_type': 'nircam_mosaic_manifest',
            'content_hash': 'sha256:' + hashlib.sha256(manifest).hexdigest(), 'size_bytes': len(manifest), 'byte_state': 'copied',
            'archive_key': mkey}
    s3.objects[key] = _gz([mosaic, mrow, {'storage_key': 'data/products/nircam/cosmos/cosmos_layout.png', 'component': 'nircam/cosmos',
                                    'field': 'cosmos', 'product_type': 'nircam_layout', 'content_hash': 'sha256:' + 'a' * 64,
                                    'size_bytes': 5, 'byte_state': 'copied', 'archive_key': 'public/' + 'a' * 64 + '/products/nircam/cosmos/cosmos_layout.png'}])
    client.tables['dr_exports'][:] = [{'tag': 'cosmos-v1.3', 'stream': 'manifest', 'partition': 'nircam/cosmos',
                                       'storage_key': key, 'sha256': None, 'rows': 3, 'state': 'ready'},
                                      {'tag': 'cosmos-v1.3', 'stream': 'manifest', 'partition': 'miri/cosmos',
                                       'storage_key': key_miri, 'sha256': None, 'rows': 1, 'state': 'ready'}]
    client.tables['dr_docs'][:] = []
    client.tables['dr_manifest'][:] = []
    client.tables['dr_fields'] = [{'tag': 'cosmos-v1.3', 'field': 'cosmos', 'display_name': 'COSMOS', 'center_ra': 150.1,
                                   'center_dec': 2.2, 'filters': ['f444w', 'f770w'], 'tiles': ['full'], 'epochs': [],
                                   'jwst_program_ids': [1727, 6585], 'coverage_area_arcmin2': 148.4, 'config': {'x': 1}}]
    got = _members(B.assemble(rel, B.collect_members(client, s3, 'data', rel)))
    root = 'campfire-cosmos-v1.3/'
    assert root + 'tables/files.ecsv' in got and root + 'tables/objects.ecsv' not in got
    assert root + 'tables/files.fits' in got and b'"data_model":"imaging-field/1"' in got[root + 'tables/files.ecsv']
    record = json.loads(got[root + 'release.json'])
    assert record['data_model'] == 'imaging-field/1' and record['files'] == {
        'count': 4, 'size_bytes': 75 + len(manifest), 'download_base': 'https://download.campfire-jwst.org'}
    assert record['install'] == 'pip install campfire-jwst==2.0.0'
    # one file list of both instruments, each file naming its own
    files = got[root + 'tables/files.ecsv'].decode().splitlines()
    assert files[-4].startswith('miri/cosmos/f770w/') and ',miri_mosaic,miri,' in files[-4]
    assert ',nircam_layout,nircam,' in files[-3]
    # the mosaics table: one row per mosaic, built from the file list, in both formats
    assert [t['file'] for t in record['tables']] == ['tables/files.ecsv', 'tables/mosaics.ecsv', 'tables/mosaic_inputs.ecsv',
                                                    'tables/fields.ecsv']
    assert record['tables'][1]['rows'] == 2 and record['tables'][2]['rows'] == 2 and record['tables'][3]['rows'] == 1
    # the field as it was frozen with the release: its center under the model's names, its lists as text
    fields = got[root + 'tables/fields.ecsv'].decode().splitlines()
    assert fields[-2:] == ['field,display_name,ra,dec,filters,tiles,epochs,jwst_program_ids,coverage_area_arcmin2',
                           'cosmos,COSMOS,150.1,2.2,"f444w,f770w",full,"","1727,6585",148.4']
    # the exposures behind each mosaic, read from the release's copy of its manifest file
    inputs = got[root + 'tables/mosaic_inputs.ecsv'].decode().splitlines()
    assert inputs[-3].startswith('instrument,field,tile,filter,pixel_scale,epoch,exposure,visit,detector,date_obs,program_id,'
                                 'calibration_software_version,calibration_context,')
    assert inputs[-2] == ('nircam,cosmos,full,f444w,30mas,,jw01727002001_02101_00001_nrcalong_crf.fits,jw01727002001,nrcalong,,,,,2.3.0,'
                          'nircam/cosmos/f444w/mosaic_nircam_f444w_cosmos_30mas_full_manifest.json')
    assert ',2023-01-05,01727,1.14.0,jwst_1210.pmap,2.3.0,' in inputs[-1] and root + 'tables/mosaic_inputs.fits' in got
    # a manifest that is not the frozen bytes, or not archived, stops the bundle
    s3.objects[mkey] = manifest + b' '
    with pytest.raises(B.BundleError, match='does not match'):
        B.collect_members(client, s3, 'data', rel)
    s3.objects[mkey] = manifest
    s3.objects[key] = _gz([dict(mrow, archive_key=None, byte_state='pending')])
    with pytest.raises(B.BundleError, match='is not made'):
        B.collect_members(client, s3, 'data', rel)
    mosaics = got[root + 'tables/mosaics.ecsv'].decode().splitlines()
    assert mosaics[-1] == 'nircam,JWST,cosmos,full,f444w,30mas,,nircam/cosmos/f444w/mosaic_nircam_f444w_cosmos_30mas_full_sci.fits.gz,,,,40'
    assert mosaics[-2] == 'miri,JWST,cosmos,full,f770w,60mas,,miri/cosmos/f770w/mosaic_miri_f770w_cosmos_60mas_full_sci.fits.gz,,,,30'
    assert root + 'tables/mosaics.fits' in got and b'## mosaics' in got[root + 'docs/data-model.md']
    assert b'# Data model: imaging-field/1' in got[root + 'docs/data-model.md']
    # the written page (here, the title alone), then where the data files are and what outlives them
    assert got[root + 'README.md'] == (b'# COSMOS imaging release v1.3\n\n' + B.FILES_NOTE.encode())
    assert b'may be retired' in got[root + 'README.md']
    assert record['contents'] == {'miri/cosmos': {'mosaics': 1}, 'nircam/cosmos': {'area_arcmin2': 148.4}}
    # an instrument of the release without its file list stops the bundle
    client.tables['dr_exports'].pop()
    with pytest.raises(B.BundleError, match='no file list for miri/cosmos'):
        B.collect_members(client, s3, 'data', rel)
    # and so does a release frozen without the field's record
    client.tables['dr_exports'].append({'tag': 'cosmos-v1.3', 'stream': 'manifest', 'partition': 'miri/cosmos',
                                        'storage_key': key_miri, 'sha256': None, 'rows': 1, 'state': 'ready'})
    s3.objects[key] = _gz([mosaic, mrow])
    client.tables['dr_fields'][:] = []
    with pytest.raises(B.BundleError, match='frozen without the record of field cosmos'):
        B.collect_members(client, s3, 'data', rel)


def test_no_bundle_before_the_export_is_complete():
    client, s3, _ = _fixture(ready=False)
    with pytest.raises(B.BundleError, match='not complete'):
        B.build_bundle(client, s3, 'data', TAG)
    assert s3.puts == []


def test_the_file_list_gives_each_file_a_path_an_address_and_the_checksum_it_downloads_with():
    rows = B.file_rows(MANIFEST + [{'storage_key': 'data/products/nircam/cosmos/f444w/m_sci.fits.gz', 'component': 'nircam/cosmos',
                                    'product_type': 'nircam_mosaic', 'content_hash': 'sha256:' + 'd' * 64, 'size_bytes': 10,
                                    'byte_state': 'copied', 'archive_key': 'public/' + 'd' * 64 + '/products/nircam/cosmos/f444w/m_sci.fits.gz'}])
    by = {r['path']: r for r in rows}
    assert [r['path'] for r in rows] == sorted(by)                       # sorted by path, the table's key
    spec = by['nirspec/ceers1/ceers1_prism_clear_7_spec.fits']
    # a stamped FITS downloads as its stamped copy: that copy's address and hash, not the hash as reduced
    assert spec['sha256'] == hashlib.sha256(SPEC).hexdigest() and spec['stamped'] is True
    assert spec['url'] == f"https://download.campfire-jwst.org/public/{spec['sha256']}/products/nirspec/ceers1/ceers1_prism_clear_7_spec.fits"
    side = by['nirspec/ceers1/ceers1_prism_clear_7_1d.json']
    assert side['sha256'] == hashlib.sha256(b'{}').hexdigest() and side['stamped'] is False
    # a copy outside the public pool is not served signed out: no address
    assert B.file_rows([dict(MANIFEST[1], archive_key=MANIFEST[1]['archive_key'].replace('public/', 'archive/', 1))])[0]['url'] is None
    # not archived yet: no address and no checksum
    pending = by['nirspec/ceers1/ceers1_prism_clear_7_zfit.fits']
    assert pending['url'] is None and pending['sha256'] is None
    # a mosaic is stored gzipped and its frozen hash is of the uncompressed image:
    # it is never given as the checksum of the download
    assert by['nircam/cosmos/f444w/m_sci.fits.gz']['sha256'] is None
    recorded = B.file_rows([{**rows[0], 'storage_key': 'data/products/nircam/cosmos/f444w/m_sci.fits.gz',
                             'delivered_hash': 'sha256:' + 'e' * 64, 'delivered_size_bytes': 4}])[0]
    assert recorded['sha256'] == 'e' * 64 and recorded['size_bytes'] == 4
    # a file that is itself a .gz (a gzipped reference catalog) is stored as frozen: its frozen hash is the download's
    cat = B.file_rows([{'storage_key': 'data/products/nircam/cosmos/astrom_cat_0123456789ab_ref.fits.gz', 'component': 'nircam/cosmos',
                        'product_type': 'nircam_align_catalog', 'content_hash': 'sha256:' + 'f' * 64, 'size_bytes': 7,
                        'byte_state': 'copied', 'archive_key': 'public/' + 'f' * 64 + '/products/nircam/cosmos/astrom_cat_0123456789ab_ref.fits.gz'}])[0]
    assert cat['sha256'] == 'f' * 64 and cat['size_bytes'] == 7


def test_download_sh_fetches_verifies_resumes_and_takes_a_subset(tmp_path, monkeypatch):
    """The script against a local HTTP server: every file lands at its path and
    is verified; a second run downloads nothing; a pattern takes a subset; a
    file whose bytes do not match its sha256 is refused."""
    import functools
    import http.server
    import shutil
    import subprocess
    import threading
    if not shutil.which('curl'):
        pytest.skip('curl is not installed')
    served = tmp_path / 'served'
    rows = []
    for r in MANIFEST[:2]:
        body = SPEC if r['byte_state'] == 'stamped' else b'{}'
        target = served / r['archive_key']
        target.parent.mkdir(parents=True)
        target.write_bytes(body)
        rows.append(r)
    wrong = {**MANIFEST[1], 'storage_key': 'data/products/nirspec/ceers2/bad_1d.json',
             'archive_key': MANIFEST[1]['archive_key'], 'content_hash': 'sha256:' + 'f' * 64}
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(served))
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv('CAMPFIRE_DR_DOWNLOAD_BASE', f'http://127.0.0.1:{server.server_address[1]}')
        tree = tmp_path / 'campfire-x'
        (tree / 'tables').mkdir(parents=True)
        release = {'tag': TAG, 'scope': 'nirspec', 'field': None, 'version_label': 'v1.0'}
        (tree / 'download.sh').write_text(B.download_script(release))

        def run(rows, *args):
            from campfire.dr_ecsv import to_ecsv
            (tree / 'tables' / 'files.ecsv').write_text(to_ecsv('files', B.file_rows(rows)))
            return subprocess.run(['sh', str(tree / 'download.sh'), *args], capture_output=True, text=True)

        listed = run(rows, '-n', '*_spec.fits')
        assert listed.stdout.split() == ['nirspec/ceers1/ceers1_prism_clear_7_spec.fits'] and not list(tree.glob('nirspec'))
        subset = run(rows, '*_1d.json')
        assert subset.returncode == 0 and '1 downloaded, 0 already present, 0 failed' in subset.stdout
        first = run(rows)
        assert first.returncode == 0 and '1 downloaded, 1 already present, 0 failed' in first.stdout
        assert (tree / 'nirspec/ceers1/ceers1_prism_clear_7_spec.fits').read_bytes() == SPEC
        assert '0 downloaded, 2 already present, 0 failed' in run(rows).stdout
        bad = run(rows + [wrong])
        assert bad.returncode != 0 and 'sha256 mismatch: nirspec/ceers2/bad_1d.json' in bad.stderr
        assert not (tree / 'nirspec/ceers2').exists() or not list((tree / 'nirspec/ceers2').iterdir())
    finally:
        server.shutdown()


def test_the_file_list_has_the_declared_columns_and_no_storage_detail():
    from campfire import model as M
    from campfire.dr_ecsv import flatten
    exported = dict(MANIFEST[0], delivered_hash='sha256:' + 'e' * 64, delivered_size_bytes=4)
    columns, _ = flatten('files', B.file_rows([exported]))
    assert [c['name'] for c in columns] == M.column_names('files')


def test_an_export_on_a_stream_the_model_does_not_read_is_exported_again():
    """An export with a cross-match stream (a release carries no photometry,
    under either name of the stream) is not read: the bundle asks for a new export."""
    for stream in ('photometry', 'catalog_matches'):
        client, s3, _ = _fixture()
        client.tables['dr_exports'].append({'tag': TAG, 'stream': stream, 'partition': 'public', 'state': 'ready', 'rows': 1,
                                            'sha256': None, 'storage_key': f'dr/{TAG}/exports/{stream}/public.jsonl.gz'})
        with pytest.raises(B.BundleError, match=rf'streams the data model does not read \({stream}\); export it again'):
            B.build_bundle(client, s3, 'data', TAG)


def test_a_wire_key_the_model_does_not_describe_stops_the_bundle():
    client, s3, _ = _fixture()
    s3.objects[f'dr/{TAG}/exports/objects/public.jsonl.gz'] = data = _gz([{'object_id': 1, 'object_name': 'J1', 'new_key': 3}])
    next(r for r in client.tables['dr_exports'] if r['stream'] == 'objects')['sha256'] = 'sha256:' + hashlib.sha256(data).hexdigest()
    with pytest.raises(B.BundleError, match='stream objects .*new_key'):
        B.build_bundle(client, s3, 'data', TAG)

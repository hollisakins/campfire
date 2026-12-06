"""A field release holds every instrument of its field: what `dr release`
checks before the freeze and compares after it, instrument by instrument."""
import io
import json

from campfire import dr as D

from .fakes import FakePostgrest

NC = 'data/products/nircam/cosmos/f444w/mosaic_nircam_f444w_cosmos_30mas_A1'
MI = 'data/products/miri/cosmos/f770w/mosaic_miri_f770w_cosmos_60mas_B2'


def _file(component, product_type, h):
    return {'hash': h, 'component': component, 'product_type': product_type}


def test_the_comparison_is_per_instrument_and_leaves_manifests_out():
    old = {f'{NC}_sci.fits.gz': _file('nircam/cosmos', 'nircam_mosaic', 'a'),
           f'{NC}_manifest.json': _file('nircam/cosmos', 'nircam_mosaic_manifest', 'm1'),
           f'{MI}_sci.fits.gz': _file('miri/cosmos', 'miri_mosaic', 'x'),
           f'{MI}_wht.fits.gz': _file('miri/cosmos', 'miri_mosaic', 'w')}
    new = {f'{NC}_sci.fits.gz': _file('nircam/cosmos', 'nircam_mosaic', 'a'),
           # rebuilt: other bytes (its timestamp), the same mosaic
           f'{NC}_manifest.json': _file('nircam/cosmos', 'nircam_mosaic_manifest', 'm2'),
           f'{MI}_sci.fits.gz': _file('miri/cosmos', 'miri_mosaic', 'y'),
           f'{MI}_err.fits.gz': _file('miri/cosmos', 'miri_mosaic', 'e')}
    changes = D.compare_components(old, new)
    assert list(changes) == ['miri/cosmos', 'nircam/cosmos']
    nircam = {k: v for k, v in changes['nircam/cosmos'].items() if k != 'diff'}
    assert nircam == {'changed': False, 'added': 0, 'removed': 0, 'modified': 0, 'unchanged': 1}
    miri = {k: v for k, v in changes['miri/cosmos'].items() if k != 'diff'}
    assert miri == {'changed': True, 'added': 1, 'removed': 1, 'modified': 1, 'unchanged': 0}
    lines = D.format_component_changes(changes)
    assert lines[0] == '  MIRI: 1 changed, 1 added, 1 removed, 0 unchanged'
    assert lines[-1] == '  NIRCam: unchanged (1 files)'
    # an instrument the field no longer has is a change too; one it gained is all added
    gone = D.compare_components(old, {k: v for k, v in new.items() if v['component'] == 'nircam/cosmos'})
    assert gone['miri/cosmos']['changed'] and gone['miri/cosmos']['removed'] == 2
    gained = D.compare_components({}, new)
    assert all(c['changed'] for c in gained.values()) and gained['nircam/cosmos']['added'] == 1


def test_what_changed_is_recorded_for_the_components_the_release_holds():
    calls = []
    sb = FakePostgrest(rpc_handlers={'dr_set_changes': lambda p: calls.append(p) or {'tag': p['p_tag']}})
    changes = D.compare_components(
        {f'{NC}_sci.fits.gz': _file('nircam/cosmos', 'nircam_mosaic', 'a'),
         'data/products/acswfc/cosmos/f814w/m_sci.fits.gz': _file('acswfc/cosmos', 'acswfc_mosaic', 'h')},
        {f'{NC}_sci.fits.gz': _file('nircam/cosmos', 'nircam_mosaic', 'b')})
    D.set_changes(sb, 'cosmos-v1.3', changes, since='cosmos-v1.2', components=['nircam/cosmos'])
    # a component only the previous release had is not a key the release can carry
    assert calls == [{'p_tag': 'cosmos-v1.3', 'p_changes': {
        'nircam/cosmos': {'changed': True, 'added': 0, 'removed': 0, 'modified': 1, 'unchanged': 0},
        'since': 'cosmos-v1.2'}}]


def test_a_new_alignment_catalog_is_judged_per_instrument():
    cat = 'data/products/{}/cosmos/astrom_cat_gaia_cosmos.fits'
    old = {cat.format('nircam'): _file('nircam/cosmos', 'nircam_align_catalog', 'c1'),
           cat.format('miri'): _file('miri/cosmos', 'miri_align_catalog', 'd1')}
    new = {cat.format('nircam'): _file('nircam/cosmos', 'nircam_align_catalog', 'c1'),
           cat.format('miri'): _file('miri/cosmos', 'miri_align_catalog', 'd2')}
    assert D.realigned_components(old, new) == ['miri/cosmos']
    assert D.realigned_components(old, old) == []
    # an instrument the previous release held no catalog of is not a new frame
    assert D.realigned_components({cat.format('nircam'): old[cat.format('nircam')]}, new) == []
    # the tile definitions of an instrument's own section count as the field's
    a = {'tangent_point': [1, 2], 'miri': {'B2': {'60mas': {'crpix': [1, 1]}}}}
    b = {'tangent_point': [1, 2], 'miri': {'B2': {'60mas': {'crpix': [9, 9]}}}}
    assert D.tiling_of(a) != D.tiling_of(b) and D.tiling_of(a) == D.tiling_of({**a, 'notes': 'x', 'miri': {**a['miri'], 'n': 1}})


def test_release_notes_are_seeded_per_instrument():
    sb = FakePostgrest(tables={'deployments': [
        {'id': 1, 'field': 'cosmos', 'status': 'published', 'instrument': 'nircam', 'changelog': 'old',
         'published_at': '2026-01-01T00:00:00Z'},
        {'id': 2, 'field': 'cosmos', 'status': 'published', 'instrument': 'miri', 'changelog': 'F770W added',
         'published_at': '2026-03-01T00:00:00Z'},
        {'id': 3, 'field': 'cosmos', 'status': 'published', 'instrument': 'nircam', 'changelog': 'new wisps',
         'published_at': '2026-03-02T00:00:00Z'},
        {'id': 4, 'field': 'cosmos', 'status': 'published', 'instrument': 'miri', 'changelog': None,
         'published_at': '2026-03-03T00:00:00Z'},
        {'id': 5, 'field': 'egs', 'status': 'published', 'instrument': 'miri', 'changelog': 'other field',
         'published_at': '2026-03-03T00:00:00Z'}]})
    entries = D.field_changelog_since(sb, 'cosmos', '2026-02-01T00:00:00Z')
    assert [(e['id'], e['instrument']) for e in entries] == [(2, 'miri'), (3, 'nircam')]
    assert D.notes_from_changelog(entries) == 'MIRI: F770W added\nNIRCam: new wisps'
    assert D.notes_from_changelog([{'changelog': 'x', 'instrument': None}]) == 'x'      # a server without the column


def test_an_instrument_with_drafts_only_is_not_in_the_release():
    rows = ([{'id': i, 'field': 'cosmos', 'instrument': 'nircam', 'deploy_status': 'published'} for i in range(3)]
            + [{'id': 10, 'field': 'cosmos', 'instrument': 'nircam', 'deploy_status': 'draft'}]
            + [{'id': 20 + i, 'field': 'cosmos', 'instrument': 'miri', 'deploy_status': 'draft'} for i in range(12)]
            + [{'id': 40, 'field': 'egs', 'instrument': 'acswfc', 'deploy_status': 'draft'}])
    assert D.unreleased_instruments(FakePostgrest(tables={'mosaics': rows}), 'cosmos') == [{'instrument': 'miri', 'drafts': 12}]


class _S3:
    def __init__(self, objects):
        self.objects = objects

    def get_object(self, Bucket, Key):
        return {'Body': io.BytesIO(self.objects[Key])}


def test_every_published_mosaic_needs_a_manifest_that_names_its_inputs():
    def mosaic(i, instrument, filt, tile, epoch=None, status='published', ext='sci'):
        return {'id': i, 'field': 'cosmos', 'instrument': instrument, 'filter': filt, 'tile': tile, 'pixel_scale': '30mas',
                'epoch': epoch, 'extension': ext, 'deploy_status': status}

    def manifest(i, instrument, body, deployment=7, backend='osn'):
        key = f'data/products/{instrument}/cosmos/x/m{i}_manifest.json'
        return ({'id': i, 'field': 'cosmos', 'root': 'live', 'status': 'active', 'storage_key': key,
                 'product_type': f'{instrument}_mosaic_manifest', 'backend': backend, 'bucket': 'data',
                 'deployment_id': deployment}, key, json.dumps(body).encode())

    deployments = [{'id': 7, 'field': 'cosmos', 'status': 'published'}, {'id': 8, 'field': 'cosmos', 'status': 'draft'},
                   {'id': 9, 'field': 'egs', 'status': 'published'}]

    mosaics = [mosaic(1, 'nircam', 'f444w', 'A1'), mosaic(2, 'nircam', 'f444w', 'A1', ext='wht'),
               mosaic(3, 'nircam', 'f444w', 'A1', epoch='ep04'),          # an epoch: its own manifest
               mosaic(4, 'nircam', 'f200w', 'A1'),                        # reduced before manifests named their inputs
               mosaic(5, 'miri', 'f770w', 'B2'),                          # no manifest at all
               mosaic(6, 'miri', 'f1000w', 'B2', status='draft')]         # not published: not in the release
    made = [manifest(1, 'nircam', {'schema': 2, 'instrument': 'nircam', 'tile': 'A1', 'filter': 'f444w', 'pixel_scale': '30mas', 'epoch': ''}),
            manifest(2, 'nircam', {'schema': 2, 'tile': 'A1', 'filter': 'f444w', 'pixel_scale': '30mas', 'epoch': 'ep04',
                                   'alias_of': 'mosaic_nircam_f444w_cosmos_30mas_A1'}),
            manifest(3, 'nircam', {'tile': 'A1', 'filter': 'f200w', 'pixel_scale': '30mas'})]
    sb = FakePostgrest(tables={'mosaics': mosaics, 'storage_objects': [m[0] for m in made], 'deployments': deployments})
    s3 = _S3({m[1]: m[2] for m in made})
    bad = D.mosaics_without_manifest(sb, s3, 'data', 'cosmos')
    assert [(b['instrument'], b['filter'], b['epoch'], b['reason']) for b in bad] == [
        ('miri', 'f770w', None, 'no manifest'), ('nircam', 'f200w', None, 'manifest schema 1')]
    # every mosaic described: the field can be released
    made += [manifest(4, 'nircam', {'schema': 3, 'tile': 'A1', 'filter': 'f200w', 'pixel_scale': '30mas'}),
             manifest(5, 'miri', {'schema': 2, 'instrument': 'miri', 'tile': 'B2', 'filter': 'f770w', 'pixel_scale': '30mas'})]
    sb = FakePostgrest(tables={'mosaics': mosaics, 'storage_objects': [m[0] for m in made], 'deployments': deployments})
    assert D.mosaics_without_manifest(sb, _S3({m[1]: m[2] for m in made}), 'data', 'cosmos') == []
    # only a manifest the freeze takes counts: one pushed without a deploy, under
    # a draft deployment, under another field's deployment or off the data
    # bucket is left out of the release, so it does not describe its mosaic
    miri = {'schema': 2, 'instrument': 'miri', 'tile': 'B2', 'filter': 'f770w', 'pixel_scale': '30mas'}
    for kw in ({'deployment': None}, {'deployment': 8}, {'deployment': 9}, {'backend': 'r2'}):
        rows = made[:-1] + [manifest(5, 'miri', miri, **kw)]
        sb = FakePostgrest(tables={'mosaics': mosaics, 'storage_objects': [m[0] for m in rows], 'deployments': deployments})
        bad = D.mosaics_without_manifest(sb, _S3({m[1]: m[2] for m in rows}), 'data', 'cosmos')
        assert [(b['instrument'], b['filter'], b['reason']) for b in bad] == [
            ('miri', 'f770w', 'its manifest is not part of a published deploy')], kw


def test_a_release_is_named_by_its_field_whatever_instruments_it_holds():
    row = {'tag': 'cosmos-v1.3', 'scope': 'imaging', 'field': 'cosmos', 'version_label': 'v1.3'}
    assert D.release_label(row) == 'COSMOS imaging: Release v1.3' and D.release_label(row, short=True) == 'COSMOS-v1.3'
    assert D.instrument_label('miri') == 'MIRI' and D.instrument_label('acswfc') == 'ACS/WFC'
    assert set(D.IMAGING_INSTRUMENTS) >= set(D.IMAGING.instruments)       # every instrument of the vocabulary is named

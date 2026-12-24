"""The mosaic index holds every imaging instrument.

``mosaics`` (it was ``nircam_images``) carries an ``instrument``, which is part
of a row's identity, and a field deployment carries the instrument it belongs
to. These tests cover the client's side: another instrument's mosaic is
discovered under its own name and layout kinds, indexed with its instrument,
pushed and mirrored like NIRCam's, and named as its own release component. The
second instrument is ``testcam`` (the ``second_instrument`` fixture). The
database's side is supabase/tests/check_mosaics_instrument.sql.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from campfire import sync as sync_mod
from campfire.api.client import SyncStream
from campfire.db.store import FINAL_PRODUCT_TYPES, INTERMEDIATE_PRODUCT_TYPES
from campfire.deploy import nircam as nc
from campfire.deploy import registry as reg
from campfire.deploy.supabase import get_field_deployment_ids, insert_deployment
from campfire.dr import components_from_options
from campfire.modality import client_product_types, exposure_types
from campfire.storage.plan import IDENTITY_SCI_DQ_TYPES
from campfire.sync import _newly_mirrored_types, sync_metadata
from campfire_layout import parse_key
from tests.fakes import FakePostgrest


def _mosaic_on_disk(root, instrument, field, filt, tile, *, scale='30mas',
                    suffixes=('_i2d.fits', '_sci.fits', '_wht.fits'), pngs=True):
    """The files one instrument's combine leaves for one tile; returns the base name."""
    fdir = root / 'products' / instrument / field / filt
    fdir.mkdir(parents=True, exist_ok=True)
    base = f'mosaic_{instrument}_{filt}_{field}_{scale}_{tile}'
    (fdir / f'{base}_manifest.json').write_text(json.dumps({
        'mosaic_name': base, 'field': field, 'filter': filt, 'tile': tile, 'pixel_scale': scale}))
    for sfx in suffixes:
        (fdir / f'{base}{sfx}').write_bytes(b'\x00')
    if pngs:
        (fdir / f'{base}_thumb.png').write_bytes(b'\x89PNG')
        (fdir / f'{base}_quicklook.png').write_bytes(b'\x89PNG')
    return base


# ---------------------------------------------------------------------------
# discovery and layout kinds
# ---------------------------------------------------------------------------

def test_another_instruments_mosaic_is_discovered_under_its_own_name_and_kind(
        tmp_path, second_instrument):
    base = _mosaic_on_disk(tmp_path, second_instrument, 'cosmos', 'f770w', 'A1')
    dirs = {'products': tmp_path / 'products' / second_instrument / 'cosmos'}
    found = nc.discover_mosaics(dirs, 'cosmos', ['f770w'], nc.imaging_profile(second_instrument))

    assert sorted(m['extension'] for m in found) == ['i2d', 'sci', 'wht']
    assert {m['instrument'] for m in found} == {second_instrument}
    sci = next(m for m in found if m['extension'] == 'sci')
    # under the instrument's own tree, keyed by its own mosaic kind
    assert sci['storage_key'] == f'data/products/testcam/cosmos/f770w/{base}_sci.fits.gz'
    # the i2d cube stays on the machine, as NIRCam's does
    deployable = nc.deployable_mosaics(found)
    assert 'i2d' not in {m['extension'] for m in deployable}
    # and the thumbnails are the instrument's kinds, beside the mosaic
    assert sorted(t.r2_key for t in nc.discover_mosaic_thumbnail_tasks(deployable, 'cosmos')) == [
        f'data/products/testcam/cosmos/f770w/{base}_quicklook.png',
        f'data/products/testcam/cosmos/f770w/{base}_thumb.png']


def test_a_mosaic_named_for_another_instrument_is_not_this_instruments(tmp_path,
                                                                      second_instrument):
    """A NIRCam-named manifest sitting in another instrument's directory is not
    deployed as that instrument's."""
    _mosaic_on_disk(tmp_path, 'nircam', 'cosmos', 'f770w', 'A1')
    wrong = tmp_path / 'products' / second_instrument / 'cosmos'
    wrong.parent.mkdir(parents=True)
    (tmp_path / 'products' / 'nircam' / 'cosmos').rename(wrong)
    assert nc.discover_mosaics({'products': wrong}, 'cosmos', ['f770w'],
                               nc.imaging_profile(second_instrument)) == []


def test_nircam_mosaic_discovery_is_what_it_was(tmp_path):
    base = _mosaic_on_disk(tmp_path, 'nircam', 'cosmos', 'f444w', 'A1')
    dirs = {'products': tmp_path / 'products' / 'nircam' / 'cosmos'}
    found = nc.discover_mosaics(dirs, 'cosmos', ['f444w'])        # no profile: NIRCam
    sci = next(m for m in found if m['extension'] == 'sci')
    assert sci['storage_key'] == f'data/products/nircam/cosmos/f444w/{base}_sci.fits.gz'
    assert sci['content_type'] == 'application/gzip'
    assert sci['instrument'] == 'nircam'
    row = reg.row_for_key(sci['storage_key'], backend='osn', content_hash='sha256:' + 'a' * 64,
                          size_bytes=1, content_type='application/gzip')
    assert row['product_type'] == 'nircam_mosaic' and row['instrument'] == 'nircam'
    kinds = {parse_key(t.r2_key).product_type
             for t in nc.discover_mosaic_thumbnail_tasks(found, 'cosmos')}
    assert kinds == {'nircam_mosaic_thumbnail', 'nircam_mosaic_quicklook'}


# ---------------------------------------------------------------------------
# the index rows
# ---------------------------------------------------------------------------

def _row(instrument, **over):
    row = {'instrument': instrument, 'field': 'cosmos', 'tile': 'A1', 'filter': 'f770w',
           'pixel_scale': '30mas', 'extension': 'sci', 'epoch': '',
           'file_path': f'data/products/{instrument}/cosmos/f770w/x_sci.fits.gz',
           'file_size': 10, 'deploy_status': 'published', 'deployment_id': 7}
    row.update(over)
    return row


def test_the_same_slot_under_another_instrument_is_another_row():
    client = FakePostgrest(tables={'mosaics': [_row('nircam', deploy_status='draft', deployment_id=3)]})
    assert nc._upsert_mosaics(client, [_row('miri')]) == 1
    rows = client.rows('mosaics')
    assert sorted(r['instrument'] for r in rows) == ['miri', 'nircam']
    # NIRCam's row of the same field / tile / filter / scale / extension is untouched
    nircam = next(r for r in rows if r['instrument'] == 'nircam')
    assert nircam['deploy_status'] == 'draft' and nircam['deployment_id'] == 3
    assert client.upserts[-1].on_conflict == 'instrument,field,tile,filter,pixel_scale,extension,epoch'

    # a redeploy of the same instrument replaces its own row
    nc._upsert_mosaics(client, [_row('miri', deployment_id=9)])
    own = [r for r in client.rows('mosaics') if r['instrument'] == 'miri']
    assert len(own) == 1 and own[0]['deployment_id'] == 9


def test_a_row_without_its_instrument_is_refused():
    client = FakePostgrest(tables={'mosaics': []})
    row = _row('miri')
    del row['instrument']
    with pytest.raises(ValueError):
        nc._upsert_mosaics(client, [row])
    assert client.rows('mosaics') == []


# ---------------------------------------------------------------------------
# deployments
# ---------------------------------------------------------------------------

def test_a_field_deployment_records_its_instrument():
    client = FakePostgrest(tables={'deployments': []})
    insert_deployment(client, field='cosmos', instrument='miri', status='draft')
    insert_deployment(client, observation='obs1', status='draft')
    rows = client.rows('deployments')
    assert rows[0]['instrument'] == 'miri' and rows[0]['field'] == 'cosmos'
    assert 'instrument' not in rows[1]          # an observation deployment has none
    with pytest.raises(ValueError):
        insert_deployment(client, observation='obs1', instrument='nircam')


def test_publish_and_revoke_can_name_one_instruments_deployments():
    client = FakePostgrest(tables={'deployments': [
        {'id': 1, 'field': 'cosmos', 'instrument': 'nircam'},
        {'id': 2, 'field': 'cosmos', 'instrument': 'miri'},
        {'id': 3, 'field': 'cosmos', 'instrument': 'nircam'},
        {'id': 4, 'field': 'uds', 'instrument': 'miri'},
        {'id': 5, 'observation': 'obs1', 'instrument': None},
    ]})
    assert get_field_deployment_ids(client, 'cosmos') == [3, 2, 1]      # every instrument
    assert get_field_deployment_ids(client, 'cosmos', 'nircam') == [3, 1]
    assert get_field_deployment_ids(client, 'cosmos', 'miri') == [2]
    assert get_field_deployment_ids(client, 'uds', 'nircam') == []


# ---------------------------------------------------------------------------
# push
# ---------------------------------------------------------------------------

def test_a_field_push_covers_every_instrument_on_the_machine(monkeypatch):
    from campfire.deploy import push as push_mod
    seen = []

    def fake(field, config, instrument, **kw):
        seen.append((instrument, kw['dry_run_note'], kw['products']))
        return {'planned': 2, 'pushed': 1, 'failed': 0, 'skipped': 1}

    monkeypatch.setattr(push_mod, '_push_field_instrument', fake)
    monkeypatch.setattr('campfire.deploy.nircam.instruments_on_disk',
                        lambda field: ['nircam', 'miri'])
    total = push_mod.push_field('cosmos', {}, dry_run=True, products=['mosaics'])
    # one after another, the dry-run note once at the end, the counts summed
    assert seen == [('nircam', False, ['mosaics']), ('miri', True, ['mosaics'])]
    assert total == {'planned': 4, 'pushed': 2, 'failed': 0, 'skipped': 2}

    # `push im --instrument` narrows, whatever is on disk
    seen.clear()
    push_mod.push_field('cosmos', {}, instruments=['miri'])
    assert [s[0] for s in seen] == ['miri']

    # a field with nothing on this machine is still asked for as NIRCam's
    seen.clear()
    monkeypatch.setattr('campfire.deploy.nircam.instruments_on_disk', lambda field: [])
    push_mod.push_field('cosmos', {})
    assert [s[0] for s in seen] == ['nircam']


def test_field_mosaic_tiles_are_every_instruments(monkeypatch, tmp_path, second_instrument):
    from campfire.deploy import push as push_mod
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    monkeypatch.setattr(nc, 'scope_mosaics_to_fields_toml',
                        lambda mosaics, field, instrument: mosaics)
    _mosaic_on_disk(tmp_path, 'nircam', 'cosmos', 'f444w', 'A1')
    _mosaic_on_disk(tmp_path, second_instrument, 'cosmos', 'f770w', 'B2')
    assert push_mod.field_mosaic_tiles('cosmos') == {'A1', 'B2'}
    assert push_mod.field_mosaic_tiles('cosmos', instruments=[second_instrument]) == {'B2'}
    assert push_mod.field_mosaic_tiles('cosmos', ['f444w']) == {'A1'}


# ---------------------------------------------------------------------------
# product-type lists come from the vocabulary
# ---------------------------------------------------------------------------

def test_the_product_type_lists_are_what_they_were():
    assert FINAL_PRODUCT_TYPES == ('nirspec_spec', 'nircam_mosaic', 'miri_mosaic',
                                   'acswfc_mosaic', 'wfc3ir_mosaic')
    # a mosaic's manifest and alignment catalog come with it, and are not mirrored
    assert INTERMEDIATE_PRODUCT_TYPES == (
        'nirspec_spectrum_exposure', 'nirspec_rate', 'nircam_mosaic_manifest',
        'nircam_align_catalog', 'nircam_exposure', 'nircam_expmap',
        'miri_mosaic_manifest', 'miri_align_catalog', 'miri_exposure', 'miri_expmap',
        'acswfc_mosaic_manifest', 'acswfc_align_catalog', 'acswfc_exposure', 'acswfc_expmap',
        'wfc3ir_mosaic_manifest', 'wfc3ir_align_catalog', 'wfc3ir_exposure', 'wfc3ir_expmap')
    assert IDENTITY_SCI_DQ_TYPES == {'nircam_exposure', 'miri_exposure',
                                     'acswfc_exposure', 'wfc3ir_exposure'}
    assert reg._EXPOSURE_REF_TYPES == {
        'nirspec_spectrum_exposure', 'nirspec_rate', 'nircam_exposure', 'miri_exposure',
        'acswfc_exposure', 'wfc3ir_exposure'}


def test_a_vocabulary_entry_joins_every_list(second_instrument):
    """The lists are read from ``modality.IMAGING``: an instrument's entry there
    is the only place its products are spelled out."""
    assert client_product_types(final=True) == (
        'nirspec_spec', 'nircam_mosaic', 'miri_mosaic', 'acswfc_mosaic', 'wfc3ir_mosaic',
        'testcam_mosaic')
    assert client_product_types(final=False) == (
        'nirspec_spectrum_exposure', 'nirspec_rate', 'nircam_mosaic_manifest',
        'nircam_align_catalog', 'nircam_exposure', 'nircam_expmap',
        'miri_mosaic_manifest', 'miri_align_catalog', 'miri_exposure', 'miri_expmap',
        'acswfc_mosaic_manifest', 'acswfc_align_catalog', 'acswfc_exposure', 'acswfc_expmap',
        'wfc3ir_mosaic_manifest', 'wfc3ir_align_catalog', 'wfc3ir_exposure', 'wfc3ir_expmap',
        'testcam_exposure', 'testcam_expmap')
    assert exposure_types() == ('nircam_exposure', 'miri_exposure', 'acswfc_exposure',
                                'wfc3ir_exposure', 'testcam_exposure')


# ---------------------------------------------------------------------------
# the local index mirrors a kind that joins the finals
# ---------------------------------------------------------------------------

def _store(meta=None, storage_cursor='2026-01-03T00:00:00Z'):
    store = MagicMock()
    held = {'deletions_applied_through': '2026-01-03T00:00:00Z', **(meta or {})}
    store.get_meta.side_effect = lambda k: held.get(k)
    store.set_meta.side_effect = lambda k, v: held.__setitem__(k, v)
    for name in ('objects', 'spectra', 'photometry', 'line_fits'):
        getattr(store, f'get_max_{name}_updated_at').return_value = '2026-01-01T00:00:00Z'
    store.get_storage_sync_cursor.return_value = storage_cursor
    for name in ('objects', 'spectra', 'storage_objects', 'photometry', 'line_fits'):
        getattr(store, f'upsert_{name}').side_effect = lambda rows: len(rows)
    store.replace_tags.side_effect = lambda data: len(data)
    store.drop_unmirrored_storage_rows.return_value = 0
    store.delete_storage_objects_by_ids.side_effect = lambda ids: {'purged': 0, 'orphaned_files': []}
    store.delete_objects_by_ids.side_effect = lambda ids: 0
    store.delete_spectra_by_ids.side_effect = lambda ids: 0
    store.get_stale_objects.return_value = []
    store.get_synced_observations.return_value = []
    store._conn.execute.return_value.fetchone.return_value = [0]
    return store, held


def _api(storage_calls):
    api = MagicMock()

    def storage(updated_since=None, on_page_complete=None, product_types=None, **_kw):
        storage_calls.append((updated_since, tuple(product_types or ())))
        rows = [{'storage_key': f'k-{t}'} for t in (product_types or ())] if updated_since is None else []
        return SyncStream(rows, len(rows), [])

    empty = lambda updated_since=None, on_page_complete=None, **_kw: SyncStream([], 0, [])  # noqa: E731
    api.fetch_all_storage.side_effect = storage
    for name in ('objects', 'spectra', 'photometry', 'line_fits'):
        getattr(api, f'fetch_all_{name}').side_effect = empty
    api.fetch_tags.return_value = []
    api.get_sync_deletions.return_value = {}
    return api


@pytest.fixture
def _no_export(monkeypatch):
    monkeypatch.setattr('campfire.db.export.export_catalogs', lambda store, meta_dir: (0, 0))


def test_an_index_synced_before_the_set_was_recorded_has_the_newer_mosaics_to_walk():
    store, _held = _store()
    assert _newly_mirrored_types(store) == ['miri_mosaic', 'acswfc_mosaic', 'wfc3ir_mosaic']


def test_an_existing_index_walks_a_newly_mirrored_kind_once(_no_export, monkeypatch):
    """An index synced before another instrument's mosaics were mirrored has a
    storage cursor newer than their registry rows. Its next sync fetches that
    kind whole; the one after does not."""
    mirrored = ('nirspec_spec', 'nircam_mosaic', 'testcam_mosaic')
    monkeypatch.setattr(sync_mod, 'MIRRORED_PRODUCT_TYPES', mirrored)
    store, held = _store()                       # no record of what was mirrored: the old pair
    assert _newly_mirrored_types(store) == ['testcam_mosaic']

    calls = []
    sync_metadata(_api(calls), store, Path('/tmp/meta'), show_progress=False, full=False)
    assert calls[0][0] == '2026-01-03T00:00:00Z'                  # the incremental walk
    assert calls[1] == (None, ('testcam_mosaic',))                # the new kind, whole
    assert len(calls) == 2
    upserted = [c.args[0] for c in store.upsert_storage_objects.call_args_list]
    assert [{'storage_key': 'k-testcam_mosaic'}] in upserted
    assert json.loads(held['mirrored_product_types']) == sorted(mirrored)

    calls.clear()
    sync_metadata(_api(calls), store, Path('/tmp/meta'), show_progress=False, full=False)
    assert len(calls) == 1 and calls[0][0] == '2026-01-03T00:00:00Z'


def test_a_full_sync_needs_no_extra_walk(_no_export):
    store, held = _store(storage_cursor=None)
    calls = []
    sync_metadata(_api(calls), store, Path('/tmp/meta'), show_progress=False, full=True,
                  use_snapshot=False)
    assert calls == [(None, tuple(FINAL_PRODUCT_TYPES))]
    assert json.loads(held['mirrored_product_types']) == sorted(FINAL_PRODUCT_TYPES)


# ---------------------------------------------------------------------------
# release components
# ---------------------------------------------------------------------------

def test_a_field_release_names_its_field_and_never_one_instrument(second_instrument):
    # the server expands imaging/<field> to every instrument with published mosaics
    assert components_from_options(nirspec=False, fields=('cosmos', 'cosmos')) == ['imaging/cosmos']
    for one in ('nircam/cosmos', 'testcam/cosmos'):
        with pytest.raises(ValueError, match='every instrument'):
            components_from_options(nirspec=False, fields=(one,))
    for bad in ('nope/cosmos', 'testcam/', 'testcam/cosmos/x', ''):
        with pytest.raises(ValueError):
            components_from_options(nirspec=False, fields=(bad,))
    with pytest.raises(ValueError, match='one field'):
        components_from_options(nirspec=False, fields=('cosmos', 'egs'))
    with pytest.raises(ValueError, match='one scope'):
        components_from_options(nirspec=True, fields=('cosmos',))

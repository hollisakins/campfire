"""The NIRCam field deploy plan: one plan drives ``--dry-run`` and the live deploy.

Same contract as the NIRSpec plan (test_nirspec_deploy_plan.py): the builder
lists every product, the dry run writes nothing, and the live run uploads, in
one pass, exactly what the plan's registry check said it would. Mosaics used
to be planned and uploaded in a second pass with its own progress bars; they
are now one more file group.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from campfire.deploy import nircam as nc
from campfire.deploy.deploy_plan import render_nircam_plan
from campfire.deploy.r2 import UploadTask
from campfire.storage.plan import PushPlan


def _touch(path: Path, size: int = 10) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'x' * size)
    return path


@pytest.fixture
def fake_field(tmp_path, monkeypatch):
    """Field 'demo', two filters, two exposures each, one tile of mosaics."""
    field = 'demo'
    prod = tmp_path / 'products' / 'nircam' / field
    exposures = {}
    for filt in ('f115w', 'f444w'):
        for i in range(2):
            base = f'jw01_{i}_nrca1_{filt}'
            exposures[(filt, base)] = {
                'path': _touch(prod / filt / f'{base}_cal.fits', 4000),
                'detector': 'nrca1', 'visit': '001', 'date_obs': '2025-01-01',
                'ra_center': 150.0, 'dec_center': 2.0,
                'stage': 'bkg' if i else 'image2',
            }
    mosaics = []
    for filt in ('f115w', 'f444w'):
        for ext in ('sci', 'err'):
            p = _touch(prod / filt / f'mosaic_{filt}_{ext}.fits', 50000)
            mosaics.append({'path': p, 'storage_key': f'nircam/{field}/{filt}/{p.name}.gz',
                            'content_type': 'application/gzip', 'tile': 't1',
                            'filter': filt, 'pixel_scale': '30mas', 'extension': ext,
                            'epoch': '', 'mosaic_name': f'mosaic_{filt}'})

    def key(p):
        return f'nircam/{field}/{p.parent.name}/{p.name}'

    def png_tasks(dirs, fld, filters, profile=None):
        out = []
        for (filt, base) in exposures:
            for kind in ('thumb', 'full'):
                p = _touch(prod / filt / f'{base}_{kind}.png', 200)
                out.append((UploadTask(p, key(p), 'image/png'), base, filt, kind))
        return out

    expmap = _touch(prod / 'expmap_f444w.fits', 1000)
    layout = _touch(prod / 'demo_layout.png', 300)
    stubs = {
        '_resolve_imaging_dirs': lambda i, f: {'products': prod},
        '_discover_filters': lambda d: ['f115w', 'f444w'],
        'discover_exposures': lambda d, f, *a: {k: v for k, v in exposures.items() if k[0] in f},
        'discover_expmap_tasks': lambda d, f, fl, *a: [UploadTask(expmap, key(expmap), 'application/fits')],
        'discover_layout_tasks': lambda d, f, *a: [UploadTask(layout, key(layout), 'image/png')],
        'discover_mosaics': lambda d, f, fl, *a: [m for m in mosaics if m['filter'] in fl],
        'scope_mosaics_to_fields_toml': lambda ms, f, i: ms,
        'build_upload_tasks': png_tasks,
        '_read_full_png_dimensions': lambda p: (2048, 2048),
        'build_fits_upload_tasks': lambda f, exps, *a: [
            UploadTask(v['path'], key(v['path']), 'application/fits') for v in exps.values()],
        'discover_mosaic_thumbnail_tasks': lambda ms, f: [
            UploadTask(_touch(prod / m['filter'] / f"{m['mosaic_name']}_thumb.png"),
                       f"nircam/{f}/{m['filter']}/{m['mosaic_name']}_thumb.png", 'image/png')
            for m in ms if m['extension'] == 'sci'],
        '_read_field_provenance': lambda *a, **k: ('1.0.0', '1.18.0', 'jwst_1614.pmap'),
    }
    for name, fn in stubs.items():
        monkeypatch.setattr(nc, name, fn)
    import campfire.deploy.fields as fields
    monkeypatch.setattr(fields, 'load_fields_toml', lambda: {field: {}})
    return SimpleNamespace(field=field, mosaics=mosaics, exposures=exposures)


def _push(plan, unchanged=lambda k: False):
    p = PushPlan()
    for t in plan.upload_tasks:
        if unchanged(t.r2_key):
            p.unchanged.append(t)
        else:
            p.new.append(t)
            p.to_upload.append(t)
            p.stats[t.r2_key] = (0.0, 123)
    return p


# ---------------------------------------------------------------------------
# Builder + renderer
# ---------------------------------------------------------------------------

def test_plan_lists_every_product_including_mosaics(fake_field):
    plan = nc._build_nircam_plan(fake_field.field, None, draft=False)
    counts = {g.label: len(g.tasks) for g in plan.file_groups}
    assert counts == {
        'Exposures (FITS)': 4,
        'Exposure previews (PNG)': 8,
        'Exposure maps (FITS)': 1,
        'Layout plots': 1,
        'Mosaics (FITS)': 4,
        'Mosaic thumbnails (PNG)': 2,
        'Alignment catalogs': 0,
    }
    # manifests are planned apart from the file groups (sent with their mosaics)
    manifest_keys = {t.r2_key for t, _ in plan.manifest_pairs}
    assert not manifest_keys & {t.r2_key for t in plan.upload_tasks}
    assert all(keys <= plan.mosaic_keys for _, keys in plan.manifest_pairs)
    assert len(plan.records) == 4
    assert all(r['png_path'] and r['full_png_path'] for r in plan.records)
    assert plan.cfpipe_version == '1.0.0'


def test_the_wcs_of_every_exposure_is_planned_and_a_missing_one_is_said(fake_field):
    from campfire.exposure_wcs import ExposureWCS
    infos = list(fake_field.exposures.values())
    for info in infos[1:]:
        info['wcs'] = ('sha256:ab', ExposureWCS({'crval1': 1.0}, {}))
    infos[0]['wcs_error'] = 'ValueError: unsupported projection'
    plan = nc._build_nircam_plan(fake_field.field, None, draft=False)
    assert [r['filename'] for r, _ in plan.wcs_records] == [b for _, b in sorted(fake_field.exposures)][1:]
    assert plan.wcs_records[0][0] == {'instrument': 'nircam', 'field': 'demo', 'filter': 'f115w',
                                      'filename': 'jw01_1_nrca1_f115w', 'wcs_hash': 'sha256:ab', 'crval1': 1.0}
    [warning] = [w for w in plan.warnings if 'without a WCS' in w]
    assert warning.startswith('1 exposure(s)') and 'unsupported projection' in warning


def test_no_mosaics_drops_the_mosaic_groups_and_says_so(fake_field):
    plan = nc._build_nircam_plan(fake_field.field, None, draft=False,
                                 products=['exposures', 'expmaps'])
    assert plan.mosaics == []
    text = render_nircam_plan(plan, dry_run=True)
    assert 'Not in this deploy: mosaics' in text
    assert 'Mosaic index' not in text


def test_mosaics_only_discovers_and_writes_no_exposures(fake_field, monkeypatch):
    monkeypatch.setattr(nc, 'discover_exposures',
                        lambda *a: pytest.fail('exposures discovered'))
    plan = nc._build_nircam_plan(fake_field.field, None, draft=False, products=['mosaics'])
    counts = {g.label: len(g.tasks) for g in plan.file_groups if g.tasks}
    assert counts == {'Mosaics (FITS)': 4, 'Mosaic thumbnails (PNG)': 2}
    assert plan.records == []
    text = render_nircam_plan(plan, dry_run=True)
    assert 'Not in this deploy: exposures, expmaps' in text
    rows = text.split('Catalog → database')[1]
    assert 'Exposures' not in rows and 'Mosaic index' in rows


def test_expmaps_carry_the_layout_plot(fake_field):
    plan = nc._build_nircam_plan(fake_field.field, None, draft=False, products=['expmaps'])
    counts = {g.label: len(g.tasks) for g in plan.file_groups if g.tasks}
    assert counts == {'Exposure maps (FITS)': 1, 'Layout plots': 1}


def test_tile_narrows_mosaics(fake_field):
    for m in fake_field.mosaics:
        if m['filter'] == 'f444w':
            m['tile'] = 't2'
    plan = nc._build_nircam_plan(fake_field.field, None, draft=False, tiles=['t2'])
    assert {m['tile'] for m in plan.mosaics} == {'t2'}
    assert 'Mosaics narrowed to tile(s): t2' in render_nircam_plan(plan, dry_run=True)


def test_a_named_product_with_nothing_on_disk_is_an_error(fake_field, monkeypatch, capsys):
    monkeypatch.setattr(nc, 'discover_expmap_tasks', lambda *a: [])
    monkeypatch.setattr(nc, 'discover_layout_tasks', lambda *a: [])
    with pytest.raises(SystemExit):
        nc._build_nircam_plan(fake_field.field, None, draft=False,
                              products=['mosaics', 'expmaps'], explicit_products=True)
    assert 'nothing on disk for --products expmaps' in capsys.readouterr().out
    # the same selection by default (not named) just deploys what there is
    plan = nc._build_nircam_plan(fake_field.field, None, draft=False,
                                 products=['mosaics', 'expmaps'])
    assert len(plan.mosaics) == 4


def test_unknown_filter_is_a_plan_warning(fake_field):
    plan = nc._build_nircam_plan(fake_field.field, ['f115w', 'f999w'],
                                 draft=False)
    assert plan.filters == ['f115w']
    assert '! No products for filter(s): f999w' in render_nircam_plan(plan, dry_run=True)


def test_render_names_each_count(fake_field):
    plan = nc._build_nircam_plan(fake_field.field, None, draft=False)
    plan.existing_exposures = 3
    plan.push = _push(plan, unchanged=lambda k: 'f115w' in k and k.endswith('.gz'))
    text = render_nircam_plan(plan, dry_run=True)
    assert 'Deploy plan: field demo  (dry run: nothing will be written)' in text
    assert '1 new, 3 updated; review state kept' in text
    assert 'latest stage: ' in text and 'bkg 2' in text and 'image2 2' in text
    # published: every present mosaic is (re-)indexed, unchanged ones included
    mos_row = next(line for line in text.splitlines() if 'Mosaic index' in line)
    assert mos_row.split()[2] == '4'
    mos_files = next(line for line in text.splitlines() if 'Mosaics (FITS)' in line)
    assert mos_files.split()[-2:] == ['2', '2']
    assert 'Field registry' in text and 'fields.toml config + survey area' in text


def test_draft_indexes_only_new_or_changed_mosaics(fake_field):
    plan = nc._build_nircam_plan(fake_field.field, None, draft=True)
    plan.push = _push(plan, unchanged=lambda k: 'f115w' in k and k.endswith('.gz'))
    assert plan.n_mosaic_rows() == 2
    assert 'new/changed only (draft)' in render_nircam_plan(plan, dry_run=True)


# ---------------------------------------------------------------------------
# deploy_nircam: dry run writes nothing; live run executes the plan
# ---------------------------------------------------------------------------

@pytest.fixture
def remote_stubs(monkeypatch):
    import campfire.deploy.push as push
    seen = {'calls': []}

    def fake_plan_remote_push(client, store, tasks, *, backend, progress=True,
                              apply_backfill=False, **kw):
        seen['calls'].append({'n': len(tasks), 'apply_backfill': apply_backfill})
        p = PushPlan()
        for t in tasks:
            if 'layout' in t.r2_key or ('f115w' in t.r2_key and t.r2_key.endswith('.gz')):
                p.unchanged.append(t)
            else:
                p.new.append(t)
                p.to_upload.append(t)
            p.stats[t.r2_key] = (0.0, 999)
        return p, {}
    monkeypatch.setattr(push, 'plan_remote_push', fake_plan_remote_push)
    monkeypatch.setattr(push, 'open_reducer_store', lambda config: None)
    monkeypatch.setattr(nc, '_existing_exposure_keys', lambda client, recs: {('x',)})
    return seen


class _NoWrites:
    def table(self, name):
        raise AssertionError(f"unexpected table access: {name}")


def test_dry_run_prints_the_plan_and_writes_nothing(fake_field, remote_stubs, monkeypatch, capsys):
    monkeypatch.setattr(nc, 'get_supabase_client', lambda c: _NoWrites())
    monkeypatch.setattr(nc, 'upload_files_parallel', lambda *a, **k: pytest.fail('uploaded'))
    monkeypatch.setattr('builtins.input', lambda *a: pytest.fail('prompted'))

    nc.deploy_nircam(fake_field.field, {}, dry_run=True)

    out = capsys.readouterr().out
    assert 'Deploy plan: field demo' in out and 'Mosaics (FITS)' in out
    assert remote_stubs['calls'] == [{'n': 20, 'apply_backfill': False}]


def test_declining_the_prompt_writes_nothing(fake_field, remote_stubs, monkeypatch, capsys):
    monkeypatch.setattr(nc, 'get_supabase_client', lambda c: _NoWrites())
    monkeypatch.setattr('builtins.input', lambda *a: 'n')
    nc.deploy_nircam(fake_field.field, {})
    assert 'Aborted.' in capsys.readouterr().out


@pytest.mark.parametrize('draft, n_failed', [(False, 0), (True, 0), (False, 1)])
def test_live_run_is_one_upload_pass(fake_field, remote_stubs, monkeypatch, capsys,
                                     draft, n_failed):
    import campfire.deploy.fields as fields
    import campfire.deploy.push as push
    import campfire.deploy.registry as reg

    calls, uploads, images, repointed = [], [], [], []
    flushed = {'tree': [], 'mosaic': []}

    class Lease:
        def __init__(self, *a, **k):
            pass

        def begin(self):
            calls.append('lease')

        def heartbeat(self):
            pass

        def claim(self):
            return {}

    def flusher(*a, stored_sizes=None, **k):
        bucket = flushed['mosaic' if stored_sizes is not None else 'tree']
        return SimpleNamespace(add=bucket.append, flush=lambda: None)

    def upload(config, tasks, *, succeeded_out, on_success, **k):
        calls.append('upload')
        uploads.append(list(tasks))
        # with n_failed, the last task (a mosaic thumbnail) fails to land
        for t in tasks[:len(tasks) - n_failed]:
            succeeded_out.add(t.r2_key)
            on_success(t)
        return len(tasks) - n_failed, n_failed, ['boom'] * n_failed

    def note(name, ret=None):
        def fn(*a, **k):
            calls.append(name)
            return ret
        return fn

    monkeypatch.setattr(nc, 'get_supabase_client', lambda c: object())
    monkeypatch.setattr('builtins.input', lambda *a: 'y')
    monkeypatch.setattr(nc, 'get_user_id_from_token', lambda c: 'u1')
    monkeypatch.setattr(nc, 'ScopeLease', Lease)
    monkeypatch.setattr(nc, 'insert_deployment', note('deployment', 700))
    monkeypatch.setattr(push, 'registration_flusher', flusher)
    monkeypatch.setattr(nc, 'upload_files_parallel', upload)
    monkeypatch.setattr(nc, '_upsert_exposures', note('exposures', 1))
    monkeypatch.setattr(nc, '_upsert_mosaics',
                        lambda client, rows: (calls.append('images'), images.extend(rows),
                                              len(rows))[-1])
    monkeypatch.setattr(reg, 'set_active_deployment',
                        lambda client, keys, dep: repointed.extend(keys))
    monkeypatch.setattr(fields, 'upsert_field_on_deploy', note('field_row', True))
    monkeypatch.setattr(nc, 'log_deploy_event', note('audit'))
    monkeypatch.setattr(nc, 'mark_deployment_completed', note('complete'))

    nc.deploy_nircam(fake_field.field, {}, draft=draft)

    assert remote_stubs['calls'] == [{'n': 20, 'apply_backfill': False},
                                     {'n': 20, 'apply_backfill': True}]
    # one upload pass carrying exposures AND mosaics, minus the unchanged
    assert len(uploads) == 1 and len(uploads[0]) == 17
    # completed_at: the last write before the lease claim, and only when every
    # upload landed (mosaics included: they share the one pass)
    if n_failed:
        assert 'complete' not in calls
        return
    assert calls.index('field_row') < calls.index('complete')
    assert len(flushed['mosaic']) == 2 and len(flushed['tree']) == 15
    assert (calls.index('lease') < calls.index('deployment') < calls.index('upload')
            < calls.index('exposures') < calls.index('images') < calls.index('field_row'))
    mosaic_rows = {r['file_path'] for r in images}
    if draft:
        # staging: only the new/changed mosaics, and nothing is re-pointed
        assert mosaic_rows == {m['storage_key'] for m in fake_field.mosaics
                               if m['filter'] == 'f444w'}
        assert all(r['deploy_status'] == 'draft' for r in images)
        assert repointed == []
    else:
        assert len(mosaic_rows) == 4
        assert len(repointed) == 3  # 2 unchanged mosaics + the layout plot
    out = capsys.readouterr().out
    assert 'Deployment #700 opened' in out
    assert 'files:    17 uploaded' in out and '3 already in the cloud' in out
    assert f"{len(images)} mosaic index rows" in out


# ---------------------------------------------------------------------------
# Mosaic manifests: sent after their mosaics, on what actually landed
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('fails', [None, 'mosaic', 'manifest', 'partial-tree'])
def test_manifests_follow_their_mosaics(fake_field, monkeypatch, capsys, fails):
    # 'partial-tree': everything lands, but the cloud holds a mosaic this
    # machine does not (a checkout with every filter and some of the tiles)
    cloud_only = ({'data/products/nircam/demo/f444w/mosaic_nircam_f444w_demo_30mas_t9_sci.fits.gz'}
                  if fails == 'partial-tree' else set())
    if fails == 'partial-tree':
        fails = None
    import json

    import campfire.deploy.fields as fields
    import campfire.deploy.push as push
    import campfire.deploy.registry as reg
    mosaic_fails = fails == 'mosaic'

    # each mosaic base has a manifest on disk, naming the catalog copy in use
    prod = fake_field.mosaics[0]['path'].parent.parent
    _touch(prod / 'astrom_cat_aaaaaaaaaaaa_gaia.fits')
    for m in fake_field.mosaics:
        m['manifest_path'] = m['path'].parent / f"{m['mosaic_name']}_manifest.json"
        m['manifest_path'].write_text(json.dumps({'alignment': {'catalogs': [
            {'name': 'gaia.fits', 'copy': 'astrom_cat_aaaaaaaaaaaa_gaia.fits'}]}}))
    T0, T1 = '2026-11-01T00:00:00+00:00', '2026-11-02T00:00:00+00:00'

    def fake_plan_remote_push(client, store, tasks, **kw):
        # f115w mosaics are unchanged in the cloud, f444w's were rebuilt; every
        # manifest differs from its cloud copy (the rebuild timestamp) and was
        # registered after the mosaics the cloud holds
        p, rows = PushPlan(), {}
        for t in tasks:
            is_manifest = t.r2_key.endswith('_manifest.json')
            if not is_manifest and 'f115w' in t.r2_key and t.r2_key.endswith('.gz'):
                p.unchanged.append(t)
            else:
                p.to_upload.append(t)
            p.stats[t.r2_key] = (0.0, 999)
            if is_manifest or t.r2_key.endswith('.gz'):
                rows[t.r2_key] = {'updated_at': T1 if is_manifest else T0}
        return p, rows

    passes, repointed, calls = [], [], []

    def upload(config, tasks, *, succeeded_out, on_success, **k):
        passes.append([t.r2_key for t in tasks])
        failed = 0
        for t in tasks:
            if (mosaic_fails and t.r2_key.endswith('mosaic_f444w_sci.fits.gz')) or (
                    fails == 'manifest' and t.r2_key.endswith('_manifest.json')):
                failed += 1
                continue
            succeeded_out.add(t.r2_key)
            on_success(t)
        return len(tasks) - failed, failed, ['boom'] * failed

    class Lease:
        def __init__(self, *a, **k):
            pass

        def begin(self):
            pass

        def heartbeat(self):
            pass

        def claim(self):
            return {}

    monkeypatch.setattr(push, 'plan_remote_push', fake_plan_remote_push)
    monkeypatch.setattr(push, 'open_reducer_store', lambda config: None)
    monkeypatch.setattr(push, 'registration_flusher',
                        lambda *a, **k: SimpleNamespace(add=lambda t: None, flush=lambda: None))
    monkeypatch.setattr(nc, '_existing_exposure_keys', lambda client, recs: set())
    monkeypatch.setattr(nc, 'get_supabase_client', lambda c: object())
    monkeypatch.setattr(nc, 'get_user_id_from_token', lambda c: 'u1')
    monkeypatch.setattr(nc, 'ScopeLease', Lease)
    monkeypatch.setattr(nc, 'insert_deployment', lambda *a, **k: 700)
    monkeypatch.setattr(nc, 'upload_files_parallel', upload)
    monkeypatch.setattr(nc, '_upsert_exposures', lambda *a, **k: 0)
    monkeypatch.setattr(nc, '_upsert_mosaics', lambda client, rows: len(rows))
    monkeypatch.setattr(reg, 'set_active_deployment', lambda client, keys, dep: repointed.extend(keys))
    recorded = []
    monkeypatch.setattr(nc.mosaic_inputs, 'record_deployed', lambda client, tasks: (
        recorded.append((len(passes), sorted(t.r2_key for t in tasks))), [])[-1])
    kept_catalogs, catalog_types = [], []
    monkeypatch.setattr(reg, 'cloud_mosaic_keys',
                        lambda client, field, instrument: {m['storage_key'] for m in fake_field.mosaics} | cloud_only)
    monkeypatch.setattr(reg, 'supersede_unused_align_catalogs',
                        lambda client, field, keep, product_type: (
                            catalog_types.append(product_type), kept_catalogs.append(sorted(keep)), 0)[-1])
    monkeypatch.setattr(fields, 'upsert_field_on_deploy', lambda *a: True)
    monkeypatch.setattr(nc, 'log_deploy_event', lambda *a, **k: None)
    monkeypatch.setattr(nc, 'mark_deployment_completed', lambda *a: calls.append('complete'))

    nc.deploy_nircam(fake_field.field, {}, products=['mosaics'], auto_approve=True,
                     no_changelog=True)

    out = capsys.readouterr().out
    assert 'Mosaic manifests: 1 to upload of 2' in out          # the plan says so up front
    manifest = lambda filt: next(  # noqa: E731
        k for k in (t.r2_key for t, _ in nc.discover_mosaic_manifest_tasks(fake_field.mosaics, 'demo'))
        if filt in k)
    # what the mosaics were built from is recorded once the manifests are up (every one is offered:
    # record_deployed keeps those the cloud holds)
    assert recorded == [(len(passes), [manifest('f115w'), manifest('f444w')])]
    # the main pass never carries a manifest
    assert not any(k.endswith('_manifest.json') for k in passes[0])
    if mosaic_fails:
        # the rebuilt mosaic did not fully land: its manifest stays as it is in
        # the cloud and is not moved to the new deployment; the deploy is not complete
        assert len(passes) == 1
        assert manifest('f444w') not in repointed
        assert calls == []
    elif fails == 'manifest':
        # the mosaic landed and its manifest did not: the cloud's manifest
        # describes the mosaic that was replaced, so it is not moved either
        assert passes[1] == [manifest('f444w')]
        assert manifest('f444w') not in repointed
        assert calls == []
    else:
        assert passes[1] == [manifest('f444w')]
        assert manifest('f444w') not in repointed
        assert calls == ['complete']
    # the unchanged mosaic's manifest is held back and follows it to the new deployment
    assert manifest('f115w') in repointed
    # catalog copies the field stopped using are dropped only by a whole-field
    # deploy in which everything landed
    if fails or cloud_only:
        # ... and that carried every mosaic the cloud holds: one this
        # machine lacks (another tile, epoch or filter) may still name the old copy
        assert kept_catalogs == []
    else:
        assert len(kept_catalogs) == 1 and len(kept_catalogs[0]) == 1
        assert kept_catalogs[0][0].endswith('/astrom_cat_aaaaaaaaaaaa_gaia.fits')
        assert catalog_types == ['nircam_align_catalog']          # this instrument's copies only


def test_an_epoch_alias_manifest_travels_with_the_full_mosaic(tmp_path):
    """An epoch alias (#732) has a manifest of its own and no stored file: its
    mosaic keys are the full-field mosaic's, so its manifest is sent when that
    mosaic is, and held when that mosaic is unchanged."""
    import json
    filt_dir = tmp_path / 'f444w'
    filt_dir.mkdir()
    full, alias = 'mosaic_nircam_f444w_demo_30mas_t1', 'mosaic_nircam_f444w_demo_30mas_t1_ep1'
    for base, extra in ((full, {}), (alias, {'epoch': 'ep1', 'alias_of': full})):
        _touch(filt_dir / f'{base}_sci.fits')
        (filt_dir / f'{base}_manifest.json').write_text(json.dumps({
            'mosaic_name': base, 'tile': 't1', 'pixel_scale': '30mas', 'filter': 'f444w',
            'field': 'demo', **extra}))
    mosaics = nc.discover_mosaics({'products': tmp_path}, 'demo', ['f444w'])
    sci = {m['epoch']: m for m in mosaics if m['extension'] == 'sci'}
    assert sci['ep1']['storage_key'] == sci['']['storage_key']       # one stored object
    assert len(nc.mosaic_upload_tasks(mosaics)) == len({m['storage_key'] for m in mosaics})

    pairs = nc.discover_mosaic_manifest_tasks(mosaics, 'demo')
    by_name = {t.r2_key.rsplit('/', 1)[-1]: (t, keys) for t, keys in pairs}
    assert set(by_name) == {f'{full}_manifest.json', f'{alias}_manifest.json'}
    # two manifests, two keys, the same mosaic files behind both
    assert by_name[f'{alias}_manifest.json'][1] == by_name[f'{full}_manifest.json'][1] == {sci['']['storage_key']}

    changed = {t.r2_key for t, _ in pairs}
    T0, T1 = '2026-11-01T00:00:00+00:00', '2026-11-02T00:00:00+00:00'
    manifest_rows = {k: {'updated_at': T1} for k in changed}
    mosaic_rows = {sci['']['storage_key']: {'updated_at': T0}}
    # the full mosaic is uploaded: both manifests go with it
    sent = nc._manifests_to_send(pairs, changed, manifest_rows, mosaic_rows, {sci['']['storage_key']})
    assert {t.r2_key for t in sent} == changed
    # nothing of the mosaic moved: neither manifest is sent on its own timestamp
    assert nc._manifests_to_send(pairs, changed, manifest_rows, mosaic_rows, set()) == []
    # the full mosaic failed to land: neither manifest gets ahead of it
    assert nc._manifests_to_send(pairs, changed, manifest_rows, mosaic_rows, set(),
                                 {sci['']['storage_key']}) == []
    # an alias added later, over a mosaic the cloud already holds: its manifest
    # was never uploaded, so it is sent
    del manifest_rows[by_name[f'{alias}_manifest.json'][0].r2_key]
    sent = nc._manifests_to_send(pairs, changed, manifest_rows, mosaic_rows, set())
    assert [t.r2_key.rsplit('/', 1)[-1] for t in sent] == [f'{alias}_manifest.json']


def test_manifests_and_catalogs_are_keyed_under_their_instrument(tmp_path):
    import json
    filt_dir = tmp_path / 'f770w'
    filt_dir.mkdir()
    base = 'mosaic_miri_f770w_demo_60mas_t1'
    _touch(filt_dir / f'{base}_sci.fits')
    _touch(tmp_path / 'astrom_cat_aaaaaaaaaaaa_ref.fits')
    (filt_dir / f'{base}_manifest.json').write_text(json.dumps({
        'mosaic_name': base, 'tile': 't1', 'pixel_scale': '60mas', 'filter': 'f770w', 'field': 'demo',
        'alignment': {'catalogs': [{'name': 'ref.fits', 'copy': 'astrom_cat_aaaaaaaaaaaa_ref.fits'}]}}))
    miri = nc.imaging_profile('miri')
    mosaics = nc.discover_mosaics({'products': tmp_path}, 'demo', ['f770w'], miri)
    (task, _keys), = nc.discover_mosaic_manifest_tasks(mosaics, 'demo', miri)
    catalog, = nc.discover_align_catalog_tasks({'products': tmp_path}, mosaics, 'demo', miri)
    from campfire_layout import parse_key
    assert parse_key(task.r2_key).product_type == 'miri_mosaic_manifest'
    assert parse_key(catalog.r2_key).product_type == 'miri_align_catalog'


def test_one_changelog_over_several_instruments_goes_where_something_changed(fake_field, monkeypatch):
    recorded = []
    monkeypatch.setattr(nc, 'get_supabase_client', lambda c: object())
    monkeypatch.setattr(nc, '_execute_nircam_plan',
                        lambda plan, client, store, config, **k: recorded.append(k['changelog']))

    def remote(nothing_changes):
        def check(client, plan, store, **k):
            plan.push = PushPlan()
            if not nothing_changes:
                plan.push.to_upload.append(plan.upload_tasks[0])
            plan.manifests_to_send = 0
        return check

    import campfire.deploy.push as push
    monkeypatch.setattr(push, 'open_reducer_store', lambda config: None)
    for nothing_changes, several, expect in [(True, True, None), (False, True, 'new F444W'),
                                             (True, False, 'new F444W')]:
        monkeypatch.setattr(nc, '_check_nircam_plan_remote', remote(nothing_changes))
        nc.deploy_nircam(fake_field.field, {}, auto_approve=True, changelog='new F444W',
                         changelog_if_changed=several)
        assert recorded.pop() == expect


def test_a_narrowed_deploy_is_not_the_whole_field(fake_field):
    assert nc._build_nircam_plan('demo', None, draft=False).whole_field
    assert not nc._build_nircam_plan('demo', ['f444w'], draft=False).whole_field
    assert not nc._build_nircam_plan('demo', None, draft=False, tiles=['t1']).whole_field
    assert not nc._build_nircam_plan('demo', None, draft=False, products=['exposures']).whole_field


def test_unused_alignment_catalog_copies_are_superseded():
    from campfire.deploy.registry import supersede_unused_align_catalogs
    from .fakes import FakePostgrest

    def row(i, key, **kw):
        return {'id': i, 'storage_key': key, 'field': 'demo', 'root': 'live',
                'product_type': 'nircam_align_catalog', 'status': 'active', **kw}

    rows = [row(1, 'nircam/demo/astrom_cat_aaaaaaaaaaaa_gaia.fits'),
            row(2, 'nircam/demo/astrom_cat_bbbbbbbbbbbb_gaia.fits'),
            row(3, 'nircam/other/astrom_cat_cccccccccccc_gaia.fits', field='other'),
            row(4, 'nircam/demo/demo_layout.png', product_type='nircam_layout'),
            # another instrument's copy of the same field is not this deploy's to drop
            row(5, 'miri/demo/astrom_cat_dddddddddddd_ref.fits', product_type='miri_align_catalog')]
    client = FakePostgrest({'storage_objects': rows})
    n = supersede_unused_align_catalogs(client, 'demo', {rows[1]['storage_key']})
    assert n == 1
    assert [r['status'] for r in rows] == ['superseded', 'active', 'active', 'active', 'active']
    assert supersede_unused_align_catalogs(client, 'demo', {rows[1]['storage_key']}) == 0
    assert supersede_unused_align_catalogs(client, 'demo', set(), product_type='miri_align_catalog') == 1
    assert rows[4]['status'] == 'superseded'


def test_a_catalog_copy_an_unarchived_release_froze_stays_active():
    """The byte pass reads a member from its live row; a superseded row is
    no source, so a copy a frozen release has not archived yet is left alone
    (and nothing is superseded when the server cannot say)."""
    from campfire.deploy.registry import supersede_unused_align_catalogs
    from .fakes import FakePostgrest

    def rows():
        return [{'id': i, 'storage_key': f'nircam/demo/astrom_cat_{c * 12}_gaia.fits', 'field': 'demo', 'root': 'live',
                 'product_type': 'nircam_align_catalog', 'status': 'active', 'content_hash': f'sha256:{c * 64}'}
                for i, c in enumerate('abc', start=1)]

    held = rows()
    client = FakePostgrest({'storage_objects': held},
                           rpc_handlers={'retain_required_hashes': lambda p: [h for h in p['p_hashes'] if h == 'sha256:' + 'a' * 64]})
    assert supersede_unused_align_catalogs(client, 'demo', {held[2]['storage_key']}) == 1
    assert [r['status'] for r in held] == ['active', 'superseded', 'active']      # a: frozen, unarchived; c: in use

    held = rows()
    client = FakePostgrest({'storage_objects': held})
    client.inject_error(RuntimeError('admin only'), rpc='retain_required_hashes')
    assert supersede_unused_align_catalogs(client, 'demo', set()) == 0
    assert {r['status'] for r in held} == {'active'}


def test_the_clouds_mosaics_are_listed_by_key_without_the_revoked_ones():
    from campfire.deploy.registry import cloud_mosaic_keys
    from .fakes import FakePostgrest

    def m(i, key, **kw):
        return {'mosaic_id': i, 'instrument': 'nircam', 'field': 'demo', 'file_path': key, 'deploy_status': 'published', **kw}

    client = FakePostgrest({'mosaics': [
        m(1, 'k/t1_sci'), m(2, 'k/t2_sci', deploy_status='draft'), m(3, 'k/t3_sci', deploy_status='revoked'),
        m(4, 'k/t1_sci', epoch='ep01'),                       # an epoch alias: the same stored object
        m(5, 'k/miri', instrument='miri'), m(6, 'k/other', field='other')]})
    assert cloud_mosaic_keys(client, 'demo', 'nircam') == {'k/t1_sci', 'k/t2_sci'}

"""Mosaic manifest schema 2: additive, and enough to describe the reduction.

Schema-1 keys keep their names and meaning, so a manifest written before
schema 2 still loads and is not judged stale.
"""

import json
import os

import numpy as np
from astropy.io import fits

from campfire_pipeline.imaging import manifest as M
from campfire_pipeline.nircam.field import Field

_ROOT = 'jw01727028001_04101_00003_nrcalong'
_NAME = 'mosaic_nircam_f444w_cosmos_30mas_A1'


def _make_field(tmp_path):
    f = Field(name='cosmos', filters=['f444w'], files=['jw01727*'],
              tangent_point=(150.0, 2.0),
              tiles={'A1': {'30mas': {'crpix': [10, 10], 'naxis': [20, 20]}}})
    f.setup_workspace(campfire_root=str(tmp_path))
    return f


def _write_exposure(path, *, cfmask=None, dq_value=0):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    prim = fits.PrimaryHDU()
    prim.header['DATE-OBS'] = '2026-01-02'
    prim.header['PROGRAM'] = '01727'
    prim.header['CAL_VER'] = '2.0.1'
    prim.header['CRDS_CTX'] = 'jwst_1400.pmap'
    hdus = [prim,
            fits.ImageHDU(np.arange(16, dtype=np.float32).reshape(4, 4),
                          name='SCI'),
            fits.ImageHDU(np.full((4, 4), dq_value, np.uint32), name='DQ')]
    if cfmask is not None:
        hdus.append(fits.ImageHDU(cfmask.astype(np.uint8), name='CFMASK'))
    fits.HDUList(hdus).writeto(path, overwrite=True)
    return path


def _inputs(field, *, cfmask=None):
    """A canonical exposure: what the combine reads and the deploy uploads."""
    return _write_exposure(
        os.path.join(field.filter_dir('f444w'), f'{_ROOT}.fits'), cfmask=cfmask)


def _create(field, work, **kw):
    return M.create_manifest(
        _NAME, field, 'f444w', 'A1', '30mas', [work], {'resample': {}},
        reduction_version='9.9.9',
        tile_wcs=((9.0, 9.0), (150.0, 2.0), (20, 20), 0.0), **kw)


def test_schema2_adds_keys_and_keeps_schema1_ones(tmp_path):
    field = _make_field(tmp_path)
    mask = np.zeros((4, 4), bool)
    mask[0, 0] = True
    canon = work = _inputs(field, cfmask=mask)
    provenance = {
        'config': {'bkg': {'n_iterations': 3}},
        'config_hashes': {'CFP_BKG': 'abc', 'CFP_DIAG': None},
        'alignment': {'method': 'align',
                      'catalogs': [{'name': 'gaia.ecsv', 'sha256': 'ff'}]},
        'excluded': {'reviewer': ['jw_x'], 'skip': []},
        'flags': {'allow_unhashed': False},
    }
    m = _create(field, work, provenance=provenance)

    # Schema-1 keys, untouched.
    for key in ('mosaic_name', 'field', 'filter', 'tile', 'pixel_scale',
                'epoch', 'created_at', 'pipeline_version', 'config_hash',
                'inputs', 'processing'):
        assert key in m
    entry = m['inputs'][0]
    assert entry['filename'] == f'{_ROOT}.fits'
    assert entry['file_hash'] == M.compute_file_hash(work)

    assert m['schema'] == 2
    assert m['pipeline_version'] == '9.9.9'
    assert m['software']['campfire_pipeline'] == '9.9.9'
    assert 'numpy' in m['software']['packages']
    assert (entry['program'], entry['cal_ver'], entry['crds_ctx']) == \
        ('01727', '2.0.1', 'jwst_1400.pmap')
    # The identity the deploy uses, which covers the applied mask; file_hash
    # (SCI and DQ only) does not.
    assert entry['canonical_hash'] == M.compute_exposure_identity(canon)
    assert entry['canonical_hash'] != entry['file_hash']
    assert m['config'] == provenance['config']
    assert m['config_hashes'] == provenance['config_hashes']
    assert m['alignment'] == provenance['alignment']
    assert m['excluded'] == provenance['excluded']
    assert m['tile_def']['wcs'] == {'crpix': [9.0, 9.0], 'crval': [150.0, 2.0],
                                    'shape': [20, 20], 'rotation': 0.0}
    assert m['tile_def']['definition'] == field.tiles['A1']
    assert m['identity'].startswith('sha256:')
    json.dumps(m)                                    # plain JSON throughout


def test_exposure_identity_covers_the_applied_mask(tmp_path):
    field = _make_field(tmp_path)
    canon = _inputs(field)
    plain = M.compute_exposure_identity(canon)
    # No mask: byte-identical to the SCI+DQ digest (what the deploy registered
    # before masks existed).
    assert plain == M.compute_file_hash(canon)

    mask = np.zeros((4, 4), bool)
    mask[1, 2] = True
    _write_exposure(canon, cfmask=mask)
    assert M.compute_exposure_identity(canon) != plain


def test_identity_ignores_time_and_versions_but_not_inputs_or_config(tmp_path):
    field = _make_field(tmp_path)
    work = _inputs(field)
    base = _create(field, work, provenance={'config_hashes': {'CFP_BKG': 'a'}})

    later = _create(field, work, provenance={'config_hashes': {'CFP_BKG': 'a'}})
    later['created_at'] = '2099-01-01T00:00:00+00:00'
    later['software'] = {'campfire_pipeline': 'other'}
    later['outputs'] = [{'filename': 'x', 'size': 1}]
    assert M.manifest_identity(later) == base['identity']

    other_cfg = _create(field, work, provenance={'config_hashes': {'CFP_BKG': 'b'}})
    assert other_cfg['identity'] != base['identity']

    mask = np.ones((4, 4), bool)
    _write_exposure(os.path.join(field.filter_dir('f444w'), f'{_ROOT}.fits'),
                    cfmask=mask)
    masked = _create(field, work, provenance={'config_hashes': {'CFP_BKG': 'a'}})
    assert masked['identity'] != base['identity']


def test_schema1_manifest_still_loads_and_is_not_stale(tmp_path):
    field = _make_field(tmp_path)
    work = _inputs(field)
    path = str(tmp_path / f'{_NAME}_manifest.json')
    schema1 = {
        'mosaic_name': _NAME, 'field': 'cosmos', 'filter': 'f444w',
        'tile': 'A1', 'pixel_scale': '30mas', 'epoch': '',
        'created_at': '2026-01-01T00:00:00+00:00', 'pipeline_version': '0.1',
        'config_hash': M._resample_config_hash({}, '30mas'),
        'inputs': [M.input_entry(work)],
        'processing': {},
    }
    with open(path, 'w') as fp:
        json.dump(schema1, fp)

    assert M.load_manifest(path) == schema1
    changed, reasons = M.check_inputs_changed(path, [work])
    assert not changed, reasons
    assert not M.check_config_changed(path, {'resample': {}}, '30mas')
    # Recording outputs never rewrites a manifest that predates schema 2.
    M.record_outputs(path, [work])
    assert 'outputs' not in M.load_manifest(path)


def test_schema2_manifest_passes_the_same_staleness_checks(tmp_path):
    field = _make_field(tmp_path)
    work = _inputs(field)
    path = str(tmp_path / f'{_NAME}_manifest.json')
    M.write_manifest(_create(field, work), path)
    assert not [n for n in os.listdir(str(tmp_path)) if n.endswith('.tmp')]   # atomic write
    changed, _ = M.check_inputs_changed(path, [work])
    assert not changed
    assert not M.check_config_changed(path, {'resample': {}}, '30mas')


def test_record_outputs_lists_what_is_on_disk(tmp_path):
    field = _make_field(tmp_path)
    work = _inputs(field)
    path = str(tmp_path / f'{_NAME}_manifest.json')
    M.write_manifest(_create(field, work), path)
    sci = tmp_path / f'{_NAME}_sci.fits'
    sci.write_bytes(b'12345')
    M.record_outputs(path, [str(sci), str(tmp_path / 'missing.fits')])
    assert M.load_manifest(path)['outputs'] == [
        {'filename': f'{_NAME}_sci.fits', 'size': 5}]


def test_alignment_record_copies_the_catalog_into_the_products_tree(tmp_path, monkeypatch):
    import types
    from campfire_layout import LayoutError, parse_relpath
    from campfire_pipeline.imaging import orchestrate as O

    refcat_dir = tmp_path / 'reference' / 'nircam' / 'cosmos' / 'astrom_cats'
    refcat_dir.mkdir(parents=True)
    (refcat_dir / 'gaia_cosmos.fits').write_bytes(b'catalog v1')
    products = tmp_path / 'products' / 'nircam' / 'cosmos'
    field = types.SimpleNamespace(name='cosmos', refcat_dir=str(refcat_dir),
                                  products_dir=str(products))
    steps = {'align': {'enabled': True, 'refcat': 'gaia_cosmos.fits'}, 'jhat': {}}
    monkeypatch.setattr(O, 'get_step_config', lambda step, config, f: steps[step])

    rec = O.alignment_record(field, {}, 'f444w')
    cat = rec['catalogs'][0]
    assert rec['method'] == 'align' and cat['name'] == 'gaia_cosmos.fits' and cat['role'] == 'absolute'
    sha1 = O.file_sha256(str(refcat_dir / 'gaia_cosmos.fits'))
    assert cat['sha256'] == sha1 and cat['copy'] == f'astrom_cat_{sha1[:12]}_gaia_cosmos.fits'
    copy = products / cat['copy']
    assert copy.read_bytes() == b'catalog v1'
    assert not [n for n in os.listdir(products) if n.endswith('.tmp')]
    # the copy is a product the layout knows, distinct from the reference-tree input
    parsed = parse_relpath('products/nircam/cosmos/' + cat['copy'])
    assert parsed.product_type == 'nircam_align_catalog'

    # an unchanged catalog is not rewritten
    before = os.stat(copy).st_mtime_ns
    O.alignment_record(field, {}, 'f444w')
    assert os.stat(copy).st_mtime_ns == before
    # a catalog edited in place gets its own copy: the one mosaics built
    # earlier name (by this filename, in their manifests) is left as it was
    (refcat_dir / 'gaia_cosmos.fits').write_bytes(b'catalog v2!')
    cat2 = O.alignment_record(field, {}, 'f444w')['catalogs'][0]
    assert cat2['copy'] != cat['copy'] and cat2['sha256'] == O.file_sha256(str(products / cat2['copy']))
    assert (products / cat2['copy']).read_bytes() == b'catalog v2!'
    assert copy.read_bytes() == b'catalog v1'

    # The manifest names the catalog the exposures were aligned to, which is
    # not always the configured one: here they were solved against v1 and the
    # file has since become v2, with align not run again.
    def _aligned(name, rc):
        path = tmp_path / name
        prim = fits.PrimaryHDU()
        prim.header['CFP_ALGN'] = f'dof=shift n=40 rc={rc}'
        prim.writeto(path, overwrite=True)
        return str(path)

    old = _aligned('a.fits', sha1[:8])
    rec = O.alignment_record(field, {}, 'f444w', [old])
    assert rec['catalogs'] == [{'name': 'gaia_cosmos.fits', 'sha256': sha1, 'copy': cat['copy']}]
    # (an older catalog found by its hash has no role: the config no longer says)
    # some re-solved, some not: both catalogs
    new = _aligned('b.fits', cat2['sha256'][:8])
    both = O.alignment_record(field, {}, 'f444w', [old, new])['catalogs']
    assert sorted(c['copy'] for c in both) == sorted([cat['copy'], cat2['copy']])
    # all on the configured catalog: just that one
    assert O.alignment_record(field, {}, 'f444w', [new])['catalogs'] == [cat2]
    # a catalog with no copy left is recorded by its short hash
    gone = O.alignment_record(field, {}, 'f444w', [_aligned('c.fits', 'deadbeef')])
    assert gone['catalogs'] == [{'name': None, 'sha256': None, 'copy': None, 'rc': 'deadbeef'}]
    # temporary names are not products
    for stray in ('products/nircam/cosmos/.' + cat['copy'] + '.tmp',
                  f'products/nircam/cosmos/f444w/.{_NAME}_manifest.json.tmp'):
        try:
            assert parse_relpath(stray) is None
        except LayoutError:
            pass

    # the manifest's record is resolved per mosaic, from that mosaic's inputs
    import campfire_pipeline.config as C
    field.excluded_exposures, field.skip = {}, []
    monkeypatch.setattr(C, 'resolve_imaging_config', lambda config, f: {})
    monkeypatch.setattr(O, 'step_config_hashes', lambda config, f: {})
    per_tile = O.manifest_provenance(field, {}, 'f444w')['alignment']
    assert [c['copy'] for c in per_tile([old])['catalogs']] == [cat['copy']]
    assert [c['copy'] for c in per_tile([new])['catalogs']] == [cat2['copy']]
    # one temporary file per writer, so two combine jobs cannot share it
    seen = []
    real_replace = os.replace
    with monkeypatch.context() as m:
        m.setattr(O.os, 'replace',
                  lambda a, b: (seen.append(os.path.basename(a)), real_replace(a, b)))
        (refcat_dir / 'gaia_cosmos.fits').write_bytes(b'catalog v3!!')
        O._publish_alignment_catalog(field, str(refcat_dir / 'gaia_cosmos.fits'))
    assert seen == [n for n in seen if n.startswith('.') and n.endswith(f'.{os.getpid()}.tmp')] and seen
    (refcat_dir / 'gaia_cosmos.fits').write_bytes(b'catalog v2!')

    # A field with a reference catalog: the exposures are solved against it,
    # and the absolute catalog still places the field. Both are recorded and
    # copied, the solved-against one first. `absolute` is the current name of
    # the `refcat` key.
    (refcat_dir / 'cosmos_reference.ecsv').write_bytes(b'dense catalog')
    steps['align'] = {'enabled': True, 'absolute': 'gaia_cosmos.fits',
                      'reference': 'cosmos_reference.ecsv'}
    ref_sha = O.file_sha256(str(refcat_dir / 'cosmos_reference.ecsv'))
    two = O.alignment_record(field, {}, 'f444w', [_aligned('d.fits', ref_sha[:8])])['catalogs']
    assert [(c['role'], c['name']) for c in two] == [
        ('reference', 'cosmos_reference.ecsv'), ('absolute', 'gaia_cosmos.fits')]
    assert two[0]['copy'] == f'astrom_cat_{ref_sha[:12]}_cosmos_reference.ecsv'
    assert (products / two[0]['copy']).read_bytes() == b'dense catalog'
    assert parse_relpath('products/nircam/cosmos/' + two[0]['copy']).product_type == 'nircam_align_catalog'
    # exposures still solved against the absolute catalog (the reference one
    # was added to the config and align has not run since): that one is named
    # as what they were aligned to, and the absolute catalog is listed once
    stale = O.alignment_record(field, {}, 'f444w', [new])['catalogs']
    assert [c['copy'] for c in stale] == [cat2['copy']]
    steps['align'] = {'enabled': True}
    assert O.alignment_record(field, {}, 'f444w') is None

    # a catalog that is not on disk records no copy
    steps['align'] = {'absolute': 'missing.fits'}
    rec = O.alignment_record(field, {}, 'f444w')
    assert rec['method'] == 'align'
    assert [(c['name'], c['sha256'], c['copy']) for c in rec['catalogs']] == [
        ('missing.fits', None, None)]


def _plain_exposure(path, **cards):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    prim = fits.PrimaryHDU()
    for key, value in cards.items():
        prim.header[key] = value
    fits.HDUList([prim, fits.ImageHDU(np.zeros((4, 4), np.float32), name='SCI'),
                  fits.ImageHDU(np.zeros((4, 4), np.uint32), name='DQ')]).writeto(path)
    return path


def test_an_input_names_its_detector_for_every_instrument(tmp_path):
    # the detector used to be the fourth part of the file name, extension and
    # all ('nrcalong.fits'), and empty for a Roman name, which has three parts
    field = _make_field(tmp_path)
    d = field.filter_dir('f444w')
    jwst = _plain_exposure(os.path.join(d, f'{_ROOT}.fits'))
    headed = _plain_exposure(os.path.join(d, 'jw01727028001_04101_00004_nrcalong.fits'),
                             DETECTOR='NRCALONG')
    roman = _plain_exposure(os.path.join(d, 'r0003201001001001004_0001_wfi07.fits'))
    roman_headed = _plain_exposure(os.path.join(d, 'r0003201001001001004_0002_wfi07.fits'),
                                   DETECTOR='WFI07')
    m = M.create_manifest(_NAME, field, 'f444w', 'A1', '30mas',
                          [jwst, headed, roman, roman_headed], {'resample': {}})
    by_name = {i['filename']: i for i in m['inputs']}
    assert [by_name[os.path.basename(p)]['detector'] for p in (jwst, headed, roman, roman_headed)] \
        == ['nrcalong', 'nrcalong', 'wfi07', 'wfi07']
    assert by_name[os.path.basename(jwst)]['visit'] == 'jw01727028001'
    assert by_name[os.path.basename(roman)]['visit'] == 'r0003201001001001004'


def test_an_hst_input_names_its_chip_visit_and_proposal(tmp_path):
    # an HST header's DETECTOR is the camera, its program card PROPOSID, and
    # its visit the first six characters of the rootname
    field = _make_field(tmp_path)
    d = field.filter_dir('f444w')
    acs = _plain_exposure(os.path.join(d, 'jczgn1biq_wfc2.fits'),
                          TELESCOP='HST', DETECTOR='WFC', PROPOSID=14096)
    ir = _plain_exposure(os.path.join(d, 'iczgn2cbq_ir.fits'),
                         TELESCOP='HST', DETECTOR='IR', PROPOSID=14096)
    m = M.create_manifest(_NAME, field, 'f444w', 'A1', '30mas', [acs, ir],
                          {'resample': {}})
    by_name = {i['filename']: i for i in m['inputs']}
    a, b = by_name['jczgn1biq_wfc2.fits'], by_name['iczgn2cbq_ir.fits']
    assert (a['detector'], a['visit'], a['program']) == ('wfc2', 'jczgn1', '14096')
    assert (b['detector'], b['visit'], b['program']) == ('ir', 'iczgn2', '14096')

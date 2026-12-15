"""Config hashes and mosaic manifests for MIRI: the same machinery as NIRCam's
(``test_nircam_config_hash.py``, ``test_nircam_manifest_schema2.py``), fed
MIRI's table of hashed steps, its ``[miri.*]`` config and its key chain.

MIRI runs NIRCam's align and combine on a ``MiriField``, so the checks in
``nircam/orchestrate.py`` are exercised here with one.

Synthetic FITS only (no jwst / CRDS).
"""

import os

import numpy as np
import pytest
from astropy.io import fits

from campfire_pipeline.common import cfp
from campfire_pipeline.config import (
    HASHED_STEPS, _load_package_defaults, hashed_steps, resolve_imaging_config,
    step_config_hashes,
)
from campfire_pipeline.imaging import manifest as M
from campfire_pipeline.miri.field import MiriField
from campfire_pipeline.miri import orchestrate as miri_orchestrate
from campfire_pipeline.nircam import orchestrate
from campfire_pipeline.nircam.align import borrow
from campfire_pipeline.nircam.status import StepStatus

FIELDS_TOML = """
config_version = 2

[goodss.miri]
filters = ["f770w", "f1000w"]
files = ["jw01207*"]

[goodss.tiling.main]
tangent_point = [53.15, -27.81]

[goodss.miri.align]
enabled = true
reference = "goodss_reference.ecsv"
"""
_ROOT = 'jw01207001001_05101_00001_mirimage'


@pytest.fixture(autouse=True)
def _no_active_hashes():
    cfp.set_config_hashes(None)
    yield
    cfp.set_config_hashes(None)


@pytest.fixture
def config():
    return _load_package_defaults()


@pytest.fixture
def field(tmp_path):
    p = tmp_path / 'fields.toml'
    p.write_text(FIELDS_TOML)
    f = MiriField.load('goodss', str(p))
    f.setup_workspace(str(tmp_path / 'root'))
    return f


def _write_exposure(path, hashes=None, stamps=None, cards=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    prim = fits.PrimaryHDU()
    for key in stamps or ():
        prim.header[key] = '2026-12-05T00:00:00'
    for key, value in (hashes or {}).items():
        prim.header[key] = '2026-12-05T00:00:00'
        prim.header[cfp.hash_key(key)] = value
    for key, value in (cards or {}).items():
        prim.header[key] = value
    fits.HDUList([
        prim,
        fits.ImageHDU(np.zeros((4, 4), np.float32), name='SCI'),
        fits.ImageHDU(np.zeros((4, 4), np.uint32), name='DQ'),
    ]).writeto(path, overwrite=True)
    return path


def _process_hashes(expected):
    return {k: expected[k] for k in HASHED_STEPS['miri'].process.values()}


# --- the table ---------------------------------------------------------------

def test_the_miri_table_is_miris_own_steps_on_its_own_chain(config, field):
    table = hashed_steps(field)
    assert table is HASHED_STEPS['miri']
    assert table.process == {
        'detector1': 'CFP_DET1', 'image2': 'CFP_IMG2', 'edge': 'CFP_EDGE',
        'superbg': 'CFP_SBKG', 'bkg': 'CFP_BKG'}
    assert table.combine == {'outlier': 'CFP_OUT'}
    # the process table is the process chain without the preview and
    # apply_mask (whose input, the .reg, carries its own hash in CFP_MASK)
    assert list(table.process) == [
        name for name, _ in miri_orchestrate.PROCESS_STEPS
        if name not in ('preview', 'apply_mask')]
    # every hashed key is a key of MIRI's chain, and has a [miri.<step>] table
    assert set(table.steps.values()) <= set(cfp.MIRI.keys)
    assert set(table.steps) <= set(config['miri'])
    hashes = step_config_hashes(config, field)
    assert set(hashes) == set(table.steps.values())
    assert all(isinstance(v, str) and len(v) == 12 for v in hashes.values())


def test_hashes_read_the_miri_section_not_nircams(config, field):
    import copy
    before = step_config_hashes(config, field)
    other = copy.deepcopy(config)
    other['nircam']['bkg']['a_key_only_nircam_reads'] = 1
    assert step_config_hashes(other, field) == before
    other['miri']['bkg']['a_key_miri_reads'] = 1
    after = step_config_hashes(other, field)
    assert after['CFP_BKG'] != before['CFP_BKG']
    assert after['CFP_DET1'] == before['CFP_DET1']


def test_the_superbg_hash_covers_the_source_mask_it_runs_with(config, field):
    import copy
    before = step_config_hashes(config, field)
    other = copy.deepcopy(config)
    other['miri']['bkg'].setdefault('mask', {})['a_mask_setting'] = 3
    after = step_config_hashes(other, field)
    assert after['CFP_SBKG'] != before['CFP_SBKG']


def test_the_superbg_hash_covers_the_bkg_step_its_pool_search_runs(config, field):
    # pool = "auto" scores candidate pools through the whole bkg step, so a
    # bkg setting outside its mask changes the templates superbg makes
    import copy
    before = step_config_hashes(config, field)
    other = copy.deepcopy(config)
    other['miri']['bkg'].setdefault('striping', {})['row_window'] = 77
    after = step_config_hashes(other, field)
    assert after['CFP_SBKG'] != before['CFP_SBKG']
    assert after['CFP_BKG'] != before['CFP_BKG']


def test_resolved_config_is_the_miri_one(config, field):
    resolved = resolve_imaging_config(config, field)
    assert 'superbg' in resolved and 'wisp' not in resolved
    assert resolved['align']['reference'] == 'goodss_reference.ecsv'


# --- stamping ------------------------------------------------------------------

def test_format_pairs_miri_cards_with_their_hashes():
    cfp.set_config_hashes({'CFP_SBKG': 'a' * 12, 'CFP_BKG': 'b' * 12})
    out = cfp.format(keyset=cfp.MIRI, CFP_SBKG='donors=8')
    assert out[cfp.hash_key('CFP_SBKG')][0] == 'a' * 12
    # a shared step stamps a MIRI exposure through the default chain
    assert cfp.format(CFP_BKG='x')[cfp.hash_key('CFP_BKG')][0] == 'b' * 12
    assert cfp.get_hashes(fits.Header({'CFH_SBKG': 'a' * 12})) == {'CFP_SBKG': 'a' * 12}
    assert cfp.keyset_for(MiriField) is cfp.MIRI and cfp.keyset_for('nircam') is cfp.NIRCAM


def test_process_activates_miris_hashes(config, field, monkeypatch):
    ran = []
    for name in miri_orchestrate._RUNNERS:
        monkeypatch.setitem(miri_orchestrate._RUNNERS, name,
                            lambda *a, _n=name, **k: ran.append(_n))
    monkeypatch.setattr('campfire_pipeline.nircam.prefetch.prefetch_process_references',
                        lambda *a, **k: None)
    miri_orchestrate.run_process(field, config, filters=['f770w'])
    assert ran == [name for name, _ in miri_orchestrate.PROCESS_STEPS]
    assert cfp.config_hashes() == step_config_hashes(config, field)


# --- combine -------------------------------------------------------------------

def test_combine_accepts_miri_exposures_made_under_the_current_config(config, field):
    expected = step_config_hashes(config, field)
    path = _write_exposure(field.get_exposure_path(_ROOT, 'f770w'),
                           hashes=_process_hashes(expected))
    status = orchestrate._scan_status(field, ['f770w'])
    assert status.keys == cfp.MIRI.keys
    assert status.hash(path, 'CFP_SBKG') == expected['CFP_SBKG']
    orchestrate._check_combine_config(field, ['f770w'], status, expected)


def test_combine_refuses_a_miri_exposure_from_another_config(config, field):
    expected = step_config_hashes(config, field)
    hashes = dict(_process_hashes(expected), CFP_SBKG='0' * 12)
    _write_exposure(field.get_exposure_path(_ROOT, 'f770w'), hashes=hashes)
    status = orchestrate._scan_status(field, ['f770w'])
    with pytest.raises(orchestrate.ConfigMismatchError, match='cfpipe miri process'):
        orchestrate._check_combine_config(field, ['f770w'], status, expected)
    orchestrate._check_combine_config(field, ['f770w'], status, expected,
                                      allow_mismatch=True)


def test_combine_refuses_unhashed_miri_exposures_without_the_override(config, field):
    expected = step_config_hashes(config, field)
    _write_exposure(field.get_exposure_path(_ROOT, 'f770w'),
                    stamps=list(HASHED_STEPS['miri'].process.values()))
    status = orchestrate._scan_status(field, ['f770w'])
    with pytest.raises(orchestrate.ConfigMismatchError, match='--allow-unhashed'):
        orchestrate._check_combine_config(field, ['f770w'], status, expected)
    orchestrate._check_combine_config(field, ['f770w'], status, expected,
                                      allow_unhashed=True)


def test_miri_combine_takes_the_overrides_on_the_command_line():
    from campfire_pipeline.miri.cli import main
    for name in ('combine', 'run', 'resample'):
        options = {o for p in main.commands[name].params for o in p.opts}
        assert {'--allow-unhashed', '--allow-config-mismatch'} <= options, name
    assert '--allow-unhashed' not in {
        o for p in main.commands['outlier'].params for o in p.opts}


def test_process_forgets_a_mismatched_miri_exposure(config, field):
    expected = step_config_hashes(config, field)
    hashes = dict(_process_hashes(expected), CFP_BKG='0' * 12)
    path = _write_exposure(field.get_exposure_path(_ROOT, 'f770w'), hashes=hashes)
    uncal_dir = os.path.join(field.raw_root, '1207', 'f770w')
    os.makedirs(uncal_dir, exist_ok=True)
    fits.PrimaryHDU().writeto(os.path.join(uncal_dir, f'{_ROOT}_uncal.fits'))
    status = miri_orchestrate._scan_status(field, ['f770w'])
    if not field.get_uncal_files('f770w'):
        pytest.skip('uncal discovery needs a real header')
    assert orchestrate._reprocess_mismatched(field, ['f770w'], status, expected) == 1
    assert not status.has(path, 'CFP_DET1')


# --- the manifest ----------------------------------------------------------------

def test_a_miri_manifest_is_schema_2_and_names_its_instrument(config, field):
    path = _write_exposure(
        field.get_exposure_path(_ROOT, 'f770w'),
        cards={'PROGRAM': '01207', 'CAL_VER': '1.20.2',
               'CRDS_CTX': 'jwst_1464.pmap', 'DATE-OBS': '2026-01-02'})
    provenance = orchestrate._manifest_provenance(field, config, 'f770w')
    provenance['alignment'] = None
    m = M.create_manifest(
        'mosaic_miri_f770w_goodss_60mas_t1', field, 'f770w', 't1', '60mas',
        [path], {'resample': {}}, reduction_version='v9', provenance=provenance)
    assert (m['schema'], m['instrument'], m['field']) == (2, 'miri', 'goodss')
    assert 'superbg' in m['config'] and 'wisp' not in m['config']
    assert set(m['config_hashes']) == set(HASHED_STEPS['miri'].steps.values())
    inp = m['inputs'][0]
    assert (inp['program'], inp['cal_ver'], inp['crds_ctx']) == (
        '01207', '1.20.2', 'jwst_1464.pmap')
    assert inp['canonical_hash'].startswith('sha256:')


def test_a_manifest_records_what_the_globs_resolved_to(config, field):
    from campfire_pipeline.imaging import selection
    names = [_ROOT, _ROOT.replace('00001', '00002')]
    paths = [_write_exposure(field.get_exposure_path(n, 'f770w'))
             for n in names]
    provenance = orchestrate._manifest_provenance(field, config, 'f770w')
    provenance['alignment'] = None
    # the mosaic holds one exposure; the selection is the filter's two
    m = M.create_manifest('m', field, 'f770w', 't1', '60mas', paths[:1],
                          {'resample': {}}, provenance=provenance)
    entry = m['selection']
    assert (entry['name'], entry['n']) == ('full', 2)
    assert entry['files'] == list(field.files)
    assert entry['hash'] == selection.digest(sorted(names))
    assert entry['record'] == f"selection_full_{entry['hash'][7:19]}.json"
    assert selection.load(field, 'f770w', entry) == sorted(names)
    # the same exposures give the same record; one more gives another
    again = selection.record(field, 'f770w')
    assert again == entry
    _write_exposure(field.get_exposure_path(
        _ROOT.replace('00001', '00003'), 'f770w'))
    more = selection.record(field, 'f770w')
    assert more['n'] == 3 and more['record'] != entry['record']
    assert selection.load(field, 'f770w', entry) == sorted(names)
    # it is not what makes the mosaic itself: the identity is unchanged
    provenance['selection'] = more
    m2 = M.create_manifest('m', field, 'f770w', 't1', '60mas', paths[:1],
                           {'resample': {}}, provenance=provenance)
    assert m2['identity'] == m['identity']
    # a skipped exposure is not in it
    field.skip = [names[1]]
    assert selection.resolve(field, 'f770w') == [
        names[0], _ROOT.replace('00001', '00003')]


def test_an_input_without_a_reference_context_has_none(config, field):
    path = _write_exposure(field.get_exposure_path(_ROOT, 'f770w'),
                           cards={'PROGRAM': '01207'})
    m = M.create_manifest('m', field, 'f770w', 't1', '60mas', [path],
                          {'resample': {}})
    assert 'crds_ctx' not in m['inputs'][0] and m['inputs'][0]['program'] == '01207'


def test_the_alignment_catalog_copy_is_in_miris_products_tree(config, field):
    os.makedirs(field.refcat_dir, exist_ok=True)
    cat = os.path.join(field.refcat_dir, 'goodss_reference.ecsv')
    with open(cat, 'wb') as f:
        f.write(b'dense catalog')
    rec = orchestrate._alignment_record(field, config, 'f770w')
    copy = rec['catalogs'][0]['copy']
    assert rec['method'] == 'align' and 'borrowed_from' not in rec
    assert os.path.exists(os.path.join(field.products_dir, copy))
    assert f'{os.sep}products{os.sep}miri{os.sep}goodss' in field.products_dir
    from campfire_layout import parse_relpath
    assert parse_relpath(f'products/miri/goodss/{copy}').product_type == 'miri_align_catalog'


def test_a_borrowed_filter_records_its_donors_catalog(config, field, tmp_path):
    import dataclasses
    os.makedirs(field.refcat_dir, exist_ok=True)
    for name, body in (('goodss_reference.ecsv', b'the field catalog'),
                       ('f770w_reference.ecsv', b'the donor catalog')):
        with open(os.path.join(field.refcat_dir, name), 'wb') as f:
            f.write(body)
    donor_sha = orchestrate._file_sha256(
        os.path.join(field.refcat_dir, 'f770w_reference.ecsv'))
    # the donor was solved against its own catalog; the borrower took its map
    _write_exposure(field.get_exposure_path(_ROOT, 'f770w'),
                    cards={'CFP_ALGN': f'dof=4 res=0.01 n=30 rc={donor_sha[:8]}'})
    borrowed = _write_exposure(
        field.get_exposure_path(_ROOT.replace('00001', '00002'), 'f1000w'),
        cards={'CFP_ALGN': f'{borrow.BORROWED_PREFIX}f770w m=abcd1234'})
    overrides = dict(field.step_overrides)
    overrides['align'] = dict(overrides['align'], reference_by_filter={
        'F770W': 'f770w_reference.ecsv'})
    f = dataclasses.replace(field, step_overrides=overrides)
    f.setup_workspace(str(tmp_path / 'root'))
    rec = orchestrate._alignment_record(f, config, 'f1000w', [borrowed])
    assert rec['borrowed_from'] == 'f770w'
    assert [c['name'] for c in rec['catalogs']] == ['f770w_reference.ecsv']
    assert rec['catalogs'][0]['sha256'] == donor_sha
    # a filter solved on its own sources says nothing of the kind
    own = orchestrate._alignment_record(
        f, config, 'f770w', [field.get_exposure_path(_ROOT, 'f770w')])
    assert 'borrowed_from' not in own


def test_status_scan_follows_the_field(field, tmp_path):
    from campfire_pipeline.nircam.field import Field
    n = Field(name='cosmos', filters=['f444w'], files=['jw01727*'],
              tangent_point=(150.0, 2.0), tiles={})
    n.setup_workspace(campfire_root=str(tmp_path / 'n'))
    assert orchestrate._scan_status(n, ['f444w']).keys == cfp.NIRCAM.keys
    assert orchestrate._scan_status(field, ['f770w'], overwrite=True).keys == cfp.MIRI.keys
    assert isinstance(orchestrate._scan_status(field, ['f770w']), StepStatus)


# --- superbg leaves a held exposure alone ----------------------------------------

_ROOT_B = 'jw01207001001_05101_00002_mirimage'


def _superbg_pair(config, field):
    """An exposure that has reached superbg, and a finished one whose superbg
    ran under another config and that the process phase could not remake (no
    uncal on disk, or outside the run's tiles)."""
    expected = step_config_hashes(config, field)
    done = _process_hashes(expected)
    ready = {k: done[k] for k in ('CFP_DET1', 'CFP_IMG2', 'CFP_EDGE')}
    fresh = _write_exposure(field.get_exposure_path(_ROOT, 'f770w'), hashes=ready)
    left = _write_exposure(field.get_exposure_path(_ROOT_B, 'f770w'),
                           hashes=dict(done, CFP_SBKG='0' * 12))
    return expected, fresh, left


def test_superbg_uses_a_held_exposure_as_a_donor_and_does_not_rewrite_it(
        config, field, monkeypatch):
    # superbg is an ensemble over the whole filter and rewrote every member
    # with the current hash: on an exposure bkg had already run on, that put a
    # new template under an old bkg fit and hid the mismatch from combine.
    from campfire_pipeline.miri.steps import superbg as S

    expected, fresh, left = _superbg_pair(config, field)
    cfp.set_config_hashes(expected)
    status = miri_orchestrate._scan_status(field, ['f770w'])
    seen = {}

    def fake(exposures, field, filt, cfg, mask_cfg, n_processes=1, auxiliary=(),
             bkg_config=None, hold=()):
        seen.update(exposures=sorted(exposures), hold=sorted(hold))
        return [p for p in exposures if p not in hold]

    monkeypatch.setattr(S, 'run_superbg', fake)
    miri_orchestrate._run_superbg(field, config, 'f770w', 1, False, status)
    assert seen == {'exposures': sorted([fresh, left]), 'hold': [left]}
    assert status.has(fresh, 'CFP_SBKG')
    assert status.hash(left, 'CFP_SBKG') == '0' * 12
    with pytest.raises(orchestrate.ConfigMismatchError):
        orchestrate._check_combine_config(
            field, ['f770w'], miri_orchestrate._scan_status(field, ['f770w']), expected)

    # only the held exposure is outstanding: nothing to do
    seen.clear()
    miri_orchestrate._run_superbg(field, config, 'f770w', 1, False, status)
    assert seen == {}
    # --overwrite reruns every step from the first, so nothing is held
    miri_orchestrate._run_superbg(
        field, config, 'f770w', 1, True,
        miri_orchestrate._scan_status(field, ['f770w'], overwrite=True))
    assert seen['hold'] == []


def test_run_superbg_writes_nothing_to_a_held_exposure(config, field):
    from campfire_pipeline.miri.steps import superbg as S

    paths = []
    for root in (_ROOT, _ROOT_B):
        path = field.get_exposure_path(root, 'f770w')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        prim = fits.PrimaryHDU()
        prim.header['EXPMID'] = 60000.0
        fits.HDUList([prim,
                      fits.ImageHDU(np.ones((4, 4), np.float32), name='SCI'),
                      fits.ImageHDU(np.ones((4, 4), np.float32), name='ERR'),
                      fits.ImageHDU(np.zeros((4, 4), np.uint32), name='DQ')]).writeto(path)
        paths.append(path)
    before = os.stat(paths[1]).st_mtime_ns
    # two exposures are fewer than min_exposures: the step stamps a skip on
    # each member it writes, and the held one is not one of them
    written = S.run_superbg(paths, field, 'f770w', {'min_exposures': 4}, {}, hold=[paths[1]])
    assert written == [paths[0]]
    assert 'CFP_SBKG' in fits.getheader(paths[0]) and 'CFP_SBKG' not in fits.getheader(paths[1])
    assert os.stat(paths[1]).st_mtime_ns == before

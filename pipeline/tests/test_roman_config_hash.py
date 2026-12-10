"""Config hashes and mosaic manifests for Roman WFI: the same machinery as
NIRCam's and MIRI's (``test_nircam_config_hash.py``,
``test_miri_config_hash.py``), fed Roman's table of hashed steps, its
``[romanwfi.*]`` config and its key chain.

Roman runs NIRCam's align and combine on a ``RomanField``, and its canonical
file is plain FITS whose step cards are written with ``cfp.format``, so the
hash cards ride along on the same path.

Synthetic FITS only (no roman_datamodels / romancal).
"""

import copy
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
from campfire_pipeline.nircam import orchestrate
from campfire_pipeline.roman import exposure as rx
from campfire_pipeline.roman import orchestrate as roman_orchestrate
from campfire_pipeline.roman.field import RomanField

VISIT = 'r0034201001001001001'
FIELDS_TOML = f"""
[deep]
tangent_point = [10.01, -45.28]

[deep.romanwfi]
filters = ["f087", "f158"]
files = ["{VISIT}*"]
"""
_L2 = f'{VISIT}_0001_wfi12_f087_cal.asdf'
_ROOT = rx.canonical_name(_L2).removesuffix('.fits')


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
    f = RomanField.load('deep', str(p))
    f.setup_workspace(str(tmp_path / 'root'))
    return f


def _canonical(field, root=_ROOT, filt='f087'):
    return os.path.join(field.filter_dir(filt), f'{root}.fits')


def _write_exposure(path, hashes=None, stamps=None, cards=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    prim = fits.PrimaryHDU()
    prim.header['CFINSTR'] = 'romanwfi'
    for key in stamps or ():
        prim.header[key] = '2026-12-06T00:00:00'
    for key, value in (hashes or {}).items():
        prim.header[key] = '2026-12-06T00:00:00'
        prim.header[cfp.hash_key(key)] = value
    for key, value in (cards or {}).items():
        prim.header[key] = value
    fits.HDUList([
        prim,
        fits.ImageHDU(np.zeros((4, 4), np.float32), name='SCI'),
        fits.ImageHDU(np.zeros((4, 4), np.uint32), name='DQ'),
    ]).writeto(path, overwrite=True)
    return path


def _write_level2(field, name=_L2, filt='f087'):
    raw = os.path.join(field.raw_root, '342', filt)
    os.makedirs(raw, exist_ok=True)
    path = os.path.join(raw, name)
    open(path, 'w').close()
    return path


def _process_hashes(expected):
    return {k: expected[k] for k in HASHED_STEPS['romanwfi'].process.values()}


# --- the table ---------------------------------------------------------------

def test_the_roman_table_is_romans_own_steps_on_its_own_chain(config, field):
    table = hashed_steps(field)
    assert table is HASHED_STEPS['romanwfi']
    assert table.process == {'ingest': 'CFP_ING', 'bkg': 'CFP_BKG'}
    assert table.combine == {'outlier': 'CFP_OUT'}
    assert table.enabled_default == {}
    # the process table is the process chain without the preview
    assert list(table.process) == [
        name for name, _ in roman_orchestrate.PROCESS_STEPS if name != 'preview']
    # every hashed key is a key of Roman's chain, and has a [romanwfi.<step>] table
    assert set(table.steps.values()) <= set(cfp.ROMANWFI.keys)
    assert set(table.steps) <= set(config['romanwfi'])
    assert cfp.keyset_for(field) is cfp.ROMANWFI and cfp.ROMANWFI.hashed
    hashes = step_config_hashes(config, field)
    assert set(hashes) == set(table.steps.values())
    assert all(isinstance(v, str) and len(v) == 12 for v in hashes.values())


def test_hashes_read_the_roman_section_and_only_its_pixel_keys(config, field):
    before = step_config_hashes(config, field)
    other = copy.deepcopy(config)
    other['nircam']['bkg']['a_key_only_nircam_reads'] = 1
    other['romanwfi'].setdefault('preview', {})['stretch'] = 'asinh'
    other['romanwfi']['bkg']['plot'] = True          # never changes a pixel
    assert step_config_hashes(other, field) == before
    other['romanwfi']['bkg']['striping']['per_amp'] = True
    after = step_config_hashes(other, field)
    assert after['CFP_BKG'] != before['CFP_BKG']
    # ingest has no parameters: its hash moves only if one is ever added
    assert after['CFP_ING'] == before['CFP_ING']
    other['romanwfi']['ingest']['a_future_parameter'] = 1
    assert step_config_hashes(other, field)['CFP_ING'] != before['CFP_ING']


def test_resolved_config_is_the_roman_one(config, field):
    resolved = resolve_imaging_config(config, field)
    assert 'ingest' in resolved and 'bkg' in resolved
    assert 'wisp' not in resolved and 'superbg' not in resolved


# --- stamping ------------------------------------------------------------------

def test_format_pairs_roman_cards_with_their_hashes():
    cfp.set_config_hashes({'CFP_ING': 'a' * 12, 'CFP_BKG': 'b' * 12})
    out = cfp.format(keyset=cfp.ROMANWFI, CFP_ING='photmjsr=0.82')
    assert out[cfp.hash_key('CFP_ING')][0] == 'a' * 12
    out = cfp.format(keyset=cfp.ROMANWFI, CFP_BKG='n_iter=2')
    assert out[cfp.hash_key('CFP_BKG')][0] == 'b' * 12
    # a step with no registered hash stamps its card alone
    assert list(cfp.format(keyset=cfp.ROMANWFI, CFP_PREV='x')) == ['CFP_PREV']


def test_process_activates_romans_hashes(config, field, monkeypatch):
    ran = []
    for name in roman_orchestrate._RUNNERS:
        monkeypatch.setitem(roman_orchestrate._RUNNERS, name,
                            lambda *a, _n=name, **k: ran.append(_n))
    roman_orchestrate.run_process(field, config, filters=['f087'])
    assert ran == [name for name, _ in roman_orchestrate.PROCESS_STEPS]
    assert cfp.config_hashes() == step_config_hashes(config, field)
    cfp.set_config_hashes(None)
    roman_orchestrate.run_step('bkg', field, config, filters=['f087'])
    assert cfp.config_hashes() == step_config_hashes(config, field)


def test_workers_take_the_hashes_with_them():
    assert roman_orchestrate.dispatch is orchestrate.dispatch


# --- reprocessing --------------------------------------------------------------

def test_process_forgets_a_mismatched_exposure_that_has_its_level2_file(
        config, field, monkeypatch):
    from test_roman import _fake_l2_reader
    _fake_l2_reader(monkeypatch)
    expected = step_config_hashes(config, field)
    stale = dict(_process_hashes(expected), CFP_BKG='0' * 12)
    path = _write_exposure(_canonical(field), hashes=stale)
    _write_level2(field)
    status = roman_orchestrate._scan_status(field, ['f087'])
    assert status.has(path, 'CFP_ING')
    roman_orchestrate._activate(field, config, ['f087'], status)
    # ingest sees no card, so it makes the canonical again and bkg runs once
    assert not status.has(path, 'CFP_ING') and not status.has(path, 'CFP_BKG')


def test_a_mismatched_exposure_without_its_level2_file_is_left(config, field):
    expected = step_config_hashes(config, field)
    stale = dict(_process_hashes(expected), CFP_BKG='0' * 12)
    path = _write_exposure(_canonical(field), hashes=stale)
    status = roman_orchestrate._scan_status(field, ['f087'])
    roman_orchestrate._activate(field, config, ['f087'], status)
    assert status.has(path, 'CFP_BKG')      # bkg must not run on it again
    with pytest.raises(orchestrate.ConfigMismatchError):
        orchestrate._check_combine_config(field, ['f087'], status, expected)


def test_current_and_unhashed_exposures_are_not_reprocessed(config, field):
    expected = step_config_hashes(config, field)
    current = _write_exposure(_canonical(field), hashes=_process_hashes(expected))
    other = rx.canonical_name(_L2.replace('_0001_', '_0002_')).removesuffix('.fits')
    unhashed = _write_exposure(_canonical(field, other),
                               stamps=['CFP_ING', 'CFP_BKG'])
    _write_level2(field)
    _write_level2(field, _L2.replace('_0001_', '_0002_'))
    status = roman_orchestrate._scan_status(field, ['f087'])
    roman_orchestrate._activate(field, config, ['f087'], status)
    assert status.has(current, 'CFP_BKG') and status.has(unhashed, 'CFP_BKG')
    # --overwrite reprocesses everything itself, so nothing is queued here
    roman_orchestrate._activate(field, config, ['f087'], status, overwrite=True)


# --- combine -------------------------------------------------------------------

def test_combine_accepts_roman_exposures_made_under_the_current_config(config, field):
    expected = step_config_hashes(config, field)
    path = _write_exposure(_canonical(field), hashes=_process_hashes(expected))
    status = orchestrate._scan_status(field, ['f087'])
    assert status.keys == cfp.ROMANWFI.keys
    assert status.hash(path, 'CFP_BKG') == expected['CFP_BKG']
    orchestrate._check_combine_config(field, ['f087'], status, expected)


def test_combine_refuses_a_roman_exposure_from_another_config(config, field):
    expected = step_config_hashes(config, field)
    _write_exposure(_canonical(field),
                    hashes=dict(_process_hashes(expected), CFP_BKG='0' * 12))
    status = orchestrate._scan_status(field, ['f087'])
    with pytest.raises(orchestrate.ConfigMismatchError,
                       match='cfpipe romanwfi process'):
        orchestrate._check_combine_config(field, ['f087'], status, expected)
    orchestrate._check_combine_config(field, ['f087'], status, expected,
                                      allow_mismatch=True)


def test_combine_refuses_unhashed_roman_exposures_without_the_override(config, field):
    expected = step_config_hashes(config, field)
    _write_exposure(_canonical(field), stamps=['CFP_ING', 'CFP_BKG'])
    status = orchestrate._scan_status(field, ['f087'])
    with pytest.raises(orchestrate.ConfigMismatchError, match='--allow-unhashed'):
        orchestrate._check_combine_config(field, ['f087'], status, expected)
    orchestrate._check_combine_config(field, ['f087'], status, expected,
                                      allow_unhashed=True)


def test_roman_combine_takes_the_overrides_on_the_command_line():
    from campfire_pipeline.roman.cli import main
    for name in ('combine', 'run', 'resample'):
        options = {o for p in main.commands[name].params for o in p.opts}
        assert {'--allow-unhashed', '--allow-config-mismatch'} <= options, name
    for name in ('outlier', 'bkg', 'ingest'):
        options = {o for p in main.commands[name].params for o in p.opts}
        assert '--allow-unhashed' not in options, name
        assert {'--field', '--overwrite'} <= options, name


# --- the manifest ----------------------------------------------------------------

def test_a_roman_manifest_is_schema_2_and_names_its_instrument(config, field):
    path = _write_exposure(_canonical(field),
                           cards={'PROGRAM': '00342', 'CAL_VER': '0.19.1'})
    provenance = orchestrate._manifest_provenance(field, config, 'f087')
    provenance['alignment'] = None
    m = M.create_manifest(
        'mosaic_romanwfi_f087_deep_55mas_t1', field, 'f087', 't1', '55mas',
        [path], {'resample': {}}, reduction_version='v9', provenance=provenance)
    assert (m['schema'], m['instrument'], m['field']) == (2, 'romanwfi', 'deep')
    assert 'ingest' in m['config'] and 'wisp' not in m['config']
    assert set(m['config_hashes']) == set(HASHED_STEPS['romanwfi'].steps.values())
    assert m['inputs'][0]['canonical_hash'].startswith('sha256:')


# --- end to end: the ingest step on a real Level 2 tree ---------------------------

def test_ingest_stamps_its_hash_and_a_changed_config_ingests_again(config, field):
    pytest.importorskip('asdf')
    from test_roman import _write_level2 as write_level2_tree

    raw = os.path.join(field.raw_root, '342', 'f087')
    os.makedirs(raw, exist_ok=True)
    l2 = os.path.join(raw, f'{VISIT}_0002_wfi11_f087_cal.asdf')
    write_level2_tree(l2)
    canonical = _canonical(field, rx.canonical_name(l2).removesuffix('.fits'))
    ran = []
    real = roman_orchestrate._run_ingest

    def only_ingest(*a, **k):
        ran.append('ingest')
        return real(*a, **k)

    def run(cfg):
        cfp.set_config_hashes(None)
        status = roman_orchestrate._scan_status(field, ['f087'])
        roman_orchestrate._activate(field, cfg, ['f087'], status)
        only_ingest(field, cfg, 'f087', 1, False, status)

    run(config)
    expected = step_config_hashes(config, field)
    with fits.open(canonical) as hdul:
        assert hdul[0].header['CFH_ING'] == expected['CFP_ING']
        first = hdul[0].header['CFP_ING']
    assert first

    # same config: the canonical is kept (ingest finds its card and skips)
    mtime = os.path.getmtime(canonical)
    run(config)
    assert os.path.getmtime(canonical) == mtime

    # the bkg step's config changed after it ran: the exposure is made again
    with fits.open(canonical, mode='update') as hdul:
        hdul[0].header['CFP_BKG'] = 'n_iter=2'
        hdul[0].header['CFH_BKG'] = '0' * 12
    run(config)
    with fits.open(canonical) as hdul:
        assert 'CFP_BKG' not in hdul[0].header and 'CFH_BKG' not in hdul[0].header
        assert hdul[0].header['CFH_ING'] == expected['CFP_ING']

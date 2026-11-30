"""NIRCam step config hashes (``CFH_*``) and what acts on them.

Each pixel-affecting step stamps a hash of its config beside its ``CFP_*``
card. Combine refuses inputs whose hashes differ from the current config,
process reprocesses them, and the mosaic manifest records one resolved config
that is therefore true for every input.

Synthetic FITS only (no jwst / CRDS), so the module imports cleanly.
"""

import copy
import os

import numpy as np
import pytest
from astropy.io import fits

from campfire_pipeline.common import cfp
from campfire_pipeline.config import (
    NIRCAM_COMBINE_HASHED, NIRCAM_HASHED_STEPS, NIRCAM_PROCESS_HASHED,
    _load_package_defaults, nircam_config_hashes, resolve_nircam_config,
)
from campfire_pipeline.nircam import flags, orchestrate
from campfire_pipeline.nircam.field import Field
from campfire_pipeline.nircam.status import StepStatus

_ROOT = 'jw01727028001_04101_00003_nrcalong'
_ROOT2 = 'jw01727028001_04101_00004_nrcalong'


@pytest.fixture(autouse=True)
def _no_active_hashes():
    cfp.set_config_hashes(None)
    yield
    cfp.set_config_hashes(None)


@pytest.fixture
def config():
    return _load_package_defaults()


def _make_field(tmp_path, **overrides):
    f = Field(name='cosmos', filters=['f444w'], files=['jw01727*'],
              tangent_point=(150.0, 2.0), tiles={}, step_overrides=overrides)
    f.setup_workspace(campfire_root=str(tmp_path))
    return f


def _write_exposure(path, hashes=None, stamps=None):
    """A minimal canonical exposure carrying step cards and config hashes.

    *hashes* maps CFP key -> hash; *stamps* lists step cards written without a
    hash (an exposure processed before the hashes existed).
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    prim = fits.PrimaryHDU()
    for key in stamps or ():
        prim.header[key] = '2026-07-03T00:00:00'
    for key, value in (hashes or {}).items():
        prim.header[key] = '2026-07-03T00:00:00'
        prim.header[cfp.hash_key(key)] = value
    fits.HDUList([
        prim,
        fits.ImageHDU(np.zeros((4, 4), np.float32), name='SCI'),
        fits.ImageHDU(np.zeros((4, 4), np.uint32), name='DQ'),
    ]).writeto(path, overwrite=True)
    return path


def _stamp_flags(field, path, *, bpix=None, out=None):
    """Record bad_pixel / outlier flags for the exposure at *path* as made under
    the given config hashes (None: the step has not run)."""
    flags_dir = field.filter_dir('f444w', work=True)
    for name, key, value in (('BPIX', 'CFP_BPIX', bpix), ('OUT', 'CFP_OUT', out)):
        if value is not None:
            cfp.set_config_hashes({key: value})
            flags.write_plane(flags_dir, path, name, np.zeros((4, 4), np.uint32), 'done')
    cfp.set_config_hashes(None)


def _flag_header(field, path):
    return flags.read_header(field.filter_dir('f444w', work=True), path)


def _write_uncal(field, rootname):
    d = os.path.join(field.raw_root, '1727', 'f444w')   # unpadded PID
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f'{rootname}_uncal.fits')
    fits.PrimaryHDU().writeto(path, overwrite=True)
    return path


def _process_hashes(expected):
    """The current hashes of the process steps that are switched on."""
    return {k: expected[k] for k in NIRCAM_PROCESS_HASHED.values()
            if expected[k]}


# --- the hash itself --------------------------------------------------------

def test_hashed_steps_cover_every_known_step_or_are_deliberately_left_out(config):
    # A new [nircam.<step>] section must be classified: hashed, or listed here
    # with the reason it is not.
    not_hashed = {
        'wcs_shift', 'jhat', 'align',   # astrometry: WCS hash / align catalog hash
        'preview', 'apply_mask',        # no pixel-affecting config
        'resample',                     # own config_hash in the mosaic manifest
    }
    sections = {k for k, v in config['nircam'].items() if isinstance(v, dict)}
    assert sections == set(NIRCAM_HASHED_STEPS) | not_hashed


def test_hash_keys_are_valid_fits_keywords():
    for key in NIRCAM_HASHED_STEPS.values():
        assert key in cfp.NIRCAM.keys
        assert len(cfp.hash_key(key)) <= 8


def test_plot_key_does_not_move_a_hash(config, tmp_path):
    field = _make_field(tmp_path)
    before = nircam_config_hashes(config, field)
    changed = copy.deepcopy(config)
    for step in ('wisp', 'bkg', 'diag_striping', 'outlier'):
        changed['nircam'][step]['plot'] = not changed['nircam'][step]['plot']
    assert nircam_config_hashes(changed, field) == before


def test_pixel_key_moves_only_its_own_step(config, tmp_path):
    field = _make_field(tmp_path)
    before = nircam_config_hashes(config, field)
    changed = copy.deepcopy(config)
    changed['nircam']['bkg']['mask']['ring_width'] += 1
    after = nircam_config_hashes(changed, field)
    assert after['CFP_BKG'] != before['CFP_BKG']
    assert {k for k in before if before[k] != after[k]} == {'CFP_BKG'}


def test_field_override_moves_the_hash(config, tmp_path):
    plain = nircam_config_hashes(config, _make_field(tmp_path / 'a'))
    overridden = nircam_config_hashes(
        config, _make_field(tmp_path / 'b', wisp={'mask_nsigma': 9}))
    assert overridden['CFP_WISP'] != plain['CFP_WISP']
    assert overridden['CFP_BKG'] == plain['CFP_BKG']


def test_switched_off_step_has_no_expected_hash(config, tmp_path):
    hashes = nircam_config_hashes(config, _make_field(tmp_path / 'a'))
    assert hashes['CFP_JACK']                    # on by default
    assert hashes['CFP_DIAG'] is None            # off by default
    assert hashes['CFP_SPKE'] is None and hashes['CFP_BPIX'] is None
    off = nircam_config_hashes(
        config, _make_field(tmp_path / 'b', jackknife={'enabled': False}))
    assert off['CFP_JACK'] is None


def test_resolved_config_carries_field_overrides(config, tmp_path):
    field = _make_field(tmp_path, bkg={'n_iterations': 7})
    resolved = resolve_nircam_config(config, field)
    assert resolved['bkg']['n_iterations'] == 7
    assert resolved['resample']['pixel_scale'] == \
        config['nircam']['resample']['pixel_scale']


# --- stamping ---------------------------------------------------------------

def test_format_pairs_a_step_card_with_its_registered_hash():
    assert set(cfp.format(CFP_BKG='v')) == {'CFP_BKG'}
    cfp.set_config_hashes({'CFP_BKG': 'abc123', 'CFP_DIAG': None})
    updates = cfp.format(CFP_BKG='v')
    assert updates['CFH_BKG'][0] == 'abc123'
    # A step with no registered hash (not hashed, or switched off) gets none.
    assert set(cfp.format(CFP_PREV='png')) == {'CFP_PREV'}
    assert set(cfp.format(CFP_DIAG='v')) == {'CFP_DIAG'}


def test_format_leaves_the_nirspec_keyset_alone():
    cfp.set_config_hashes({'CFP_BKG': 'abc123'})
    assert set(cfp.format(keyset=cfp.NIRSPEC, CFP_BKG='v')) == {'CFP_BKG'}


def test_clear_from_removes_the_hash_cards_too(tmp_path):
    path = _write_exposure(str(tmp_path / f'{_ROOT}.fits'),
                           hashes={'CFP_DET1': 'a', 'CFP_BKG': 'b'})
    cfp.clear_from(path, 'CFP_BKG')
    hdr = fits.getheader(path, 0)
    assert 'CFP_DET1' in hdr and 'CFH_DET1' in hdr
    assert 'CFP_BKG' not in hdr and 'CFH_BKG' not in hdr


def test_status_reads_marks_and_forgets_hashes(tmp_path):
    path = _write_exposure(str(tmp_path / f'{_ROOT}.fits'),
                           hashes={'CFP_BKG': 'old'}, stamps=('CFP_DET1',))
    status = StepStatus.scan([path])
    assert status.hash(path, 'CFP_BKG') == 'old'
    assert status.hash(path, 'CFP_DET1') is None      # stamped, no hash

    cfp.set_config_hashes({'CFP_WISP': 'new'})
    status.mark(path, 'CFP_WISP')
    assert status.hash(path, 'CFP_WISP') == 'new'

    status.forget(path)
    assert not status.has(path, 'CFP_BKG')
    assert status.hash(path, 'CFP_BKG') is None


# --- process: reprocess what no longer matches ------------------------------

def test_process_forgets_only_mismatched_exposures_with_an_uncal(config, tmp_path):
    field = _make_field(tmp_path)
    expected = nircam_config_hashes(config, field)
    good = _process_hashes(expected)
    stale = dict(good, CFP_BKG='0' * 12)
    d = field.filter_dir('f444w')
    current = _write_exposure(os.path.join(d, f'{_ROOT}.fits'), hashes=good)
    mismatched = _write_exposure(os.path.join(d, f'{_ROOT2}.fits'), hashes=stale)
    no_uncal_root = 'jw01727028001_04101_00005_nrcalong'
    no_uncal = _write_exposure(os.path.join(d, f'{no_uncal_root}.fits'),
                               hashes=stale)
    unhashed_root = 'jw01727028001_04101_00006_nrcalong'
    unhashed = _write_exposure(os.path.join(d, f'{unhashed_root}.fits'),
                               stamps=tuple(good))
    for root in (_ROOT, _ROOT2, unhashed_root):
        _write_uncal(field, root)

    status = StepStatus.scan([current, mismatched, no_uncal, unhashed])
    n = orchestrate._reprocess_mismatched(field, ['f444w'], status, expected)

    assert n == 1
    assert not status.has(mismatched, 'CFP_DET1')     # queued for detector1
    assert status.has(current, 'CFP_DET1')
    # No uncal on disk: left alone, so later steps cannot run twice on it.
    assert status.has(no_uncal, 'CFP_DET1')
    # Predates the hashes: left alone.
    assert status.has(unhashed, 'CFP_DET1')
    # Nothing on disk was touched.
    assert fits.getheader(mismatched, 0)['CFH_BKG'] == '0' * 12


def test_a_step_now_switched_off_is_a_mismatch(config, tmp_path):
    field = _make_field(tmp_path)
    expected = nircam_config_hashes(config, field)
    assert expected['CFP_DIAG'] is None
    hashes = dict(_process_hashes(expected), CFP_DIAG='abcdefabcdef')
    path = _write_exposure(
        os.path.join(field.filter_dir('f444w'), f'{_ROOT}.fits'), hashes=hashes)
    status = StepStatus.scan([path])
    bad, none = orchestrate._config_state(
        status, path, expected, list(NIRCAM_PROCESS_HASHED.values()))
    assert bad == ['CFP_DIAG'] and none == []


def test_a_step_that_has_not_run_is_not_a_mismatch(config, tmp_path):
    field = _make_field(tmp_path)
    expected = nircam_config_hashes(config, field)
    path = _write_exposure(
        os.path.join(field.filter_dir('f444w'), f'{_ROOT}.fits'),
        hashes={'CFP_DET1': expected['CFP_DET1']})
    status = StepStatus.scan([path])
    assert orchestrate._config_state(
        status, path, expected,
        list(NIRCAM_PROCESS_HASHED.values())) == ([], [])


def test_a_step_switched_on_after_the_exposure_went_past_it_is_a_mismatch(config, tmp_path):
    # processed with diag_striping off (no CFP_DIAG), through to the preview;
    # the field then switches it on. Without this the combine check passes and
    # the manifest records a step that never ran.
    off = _make_field(tmp_path)
    done = {k: v for k, v in _process_hashes(nircam_config_hashes(config, off)).items()}
    assert 'CFP_DIAG' not in done
    path = _write_exposure(os.path.join(off.filter_dir('f444w'), f'{_ROOT}.fits'),
                           hashes=done, stamps=['CFP_PREV'])
    on = _make_field(tmp_path, diag_striping={'enabled': True})
    expected = nircam_config_hashes(config, on)
    assert expected['CFP_DIAG']
    keys = list(NIRCAM_PROCESS_HASHED.values())
    assert orchestrate._config_state(StepStatus.scan([path]), path, expected, keys) == (['CFP_DIAG'], [])
    with pytest.raises(orchestrate.ConfigMismatchError, match='different config'):
        _check(on, expected)

    # still mid-process (nothing after the step has run): it will simply run
    mid = _write_exposure(os.path.join(off.filter_dir('f444w'), f'{_ROOT2}.fits'), hashes=done)
    assert orchestrate._config_state(StepStatus.scan([mid]), mid, expected, keys) == ([], [])

    # an exposure from before the hashes existed stays "unhashed", not mismatched
    old = _write_exposure(os.path.join(off.filter_dir('f444w'), f'{_ROOT}.fits'),
                          stamps=['CFP_DET1', 'CFP_BKG', 'CFP_PREV'])
    bad, none = orchestrate._config_state(StepStatus.scan([old]), old, expected, keys)
    assert bad == [] and none


def test_flags_made_with_bad_pixel_off_are_reset_when_it_is_switched_on(config, tmp_path):
    field = _make_field(tmp_path, bad_pixel={'enabled': True})
    expected = nircam_config_hashes(config, field)
    _write_exposure(os.path.join(field.filter_dir('f444w'), f'{_ROOT}.fits'),
                    hashes=_process_hashes(expected))
    (path,) = field.prepare_flags('f444w')
    _stamp_flags(field, path, out=expected['CFP_OUT'])   # outlier ran, bad_pixel never did
    assert orchestrate._stale_flags(field, 'f444w', expected) == {os.path.basename(path)}
    off = dict(expected, CFP_BPIX=None)
    assert orchestrate._stale_flags(field, 'f444w', off) == set()


# --- combine: refuse what does not match ------------------------------------

def _check(field, expected, **kw):
    paths = field.get_exposure_files('f444w')
    orchestrate._check_combine_config(
        field, ['f444w'], StepStatus.scan(paths), expected, **kw)


def test_combine_accepts_matching_exposures(config, tmp_path):
    field = _make_field(tmp_path)
    expected = nircam_config_hashes(config, field)
    _write_exposure(os.path.join(field.filter_dir('f444w'), f'{_ROOT}.fits'),
                    hashes=_process_hashes(expected))
    _check(field, expected)


def test_combine_refuses_a_config_mismatch_unless_overridden(config, tmp_path):
    field = _make_field(tmp_path)
    expected = nircam_config_hashes(config, field)
    _write_exposure(os.path.join(field.filter_dir('f444w'), f'{_ROOT}.fits'),
                    hashes=dict(_process_hashes(expected), CFP_WISP='0' * 12))
    with pytest.raises(orchestrate.ConfigMismatchError, match='different config'):
        _check(field, expected)
    # The unhashed override does not cover a mismatch.
    with pytest.raises(orchestrate.ConfigMismatchError):
        _check(field, expected, allow_unhashed=True)
    _check(field, expected, allow_mismatch=True)


def test_combine_refuses_unhashed_exposures_unless_overridden(config, tmp_path):
    field = _make_field(tmp_path)
    expected = nircam_config_hashes(config, field)
    _write_exposure(os.path.join(field.filter_dir('f444w'), f'{_ROOT}.fits'),
                    stamps=tuple(_process_hashes(expected)))
    with pytest.raises(orchestrate.ConfigMismatchError, match='no config hashes'):
        _check(field, expected)
    with pytest.raises(orchestrate.ConfigMismatchError):
        _check(field, expected, allow_mismatch=True)
    _check(field, expected, allow_unhashed=True)


def test_exposures_combine_would_quarantine_are_not_checked(config, tmp_path):
    # an align-enabled field keeps exposures without a completed alignment out
    # of the mosaic, so their config is not the mosaic's: they must not force
    # an override on a run whose real inputs all match
    field = _make_field(tmp_path)
    expected = nircam_config_hashes(config, field)
    good = dict(_process_hashes(expected))
    stale = dict(good, CFP_BKG='0' * 12)
    d = field.filter_dir('f444w')
    _write_exposure(os.path.join(d, f'{_ROOT}.fits'), hashes=good, stamps=[])
    with fits.open(os.path.join(d, f'{_ROOT}.fits'), mode='update') as hdul:
        hdul[0].header['CFP_ALGN'] = 'dof=shift n=40'
        hdul.flush()
    rejected = _write_exposure(os.path.join(d, f'{_ROOT2}.fits'), hashes=stale)
    with fits.open(rejected, mode='update') as hdul:
        hdul[0].header['CFP_ALGN'] = cfp.NOT_ALIGNED
        hdul.flush()

    _check(field, expected, exclude_not_aligned=True)
    # --include-unaligned puts it back in the mosaic, and in the check
    with pytest.raises(orchestrate.ConfigMismatchError):
        _check(field, expected)


def test_flag_files_record_the_config_hash_of_each_step(config, tmp_path):
    field = _make_field(tmp_path)
    path = _write_exposure(os.path.join(field.filter_dir('f444w'), f'{_ROOT}.fits'))
    field.prepare_flags('f444w')
    _stamp_flags(field, path, bpix='a' * 12, out='b' * 12)
    assert cfp.get_hashes(_flag_header(field, path)) == {'CFP_BPIX': 'a' * 12, 'CFP_OUT': 'b' * 12}
    # bad_pixel again: outlier saw the previous bad pixels, so its stamp and
    # its hash both go
    _stamp_flags(field, path, bpix='c' * 12)
    flags.write_plane(field.filter_dir('f444w', work=True), path, 'BPIX',
                      np.zeros((4, 4), np.uint32), 'done', drop=('OUT',))
    hdr = _flag_header(field, path)
    assert 'CFP_OUT' not in hdr and cfp.hash_key('CFP_OUT') not in hdr
    # written with no hash active (an engine driven directly): no stale card
    assert cfp.hash_key('CFP_BPIX') not in hdr
    assert flags.clear_step(field.filter_dir('f444w', work=True), path, 'BPIX')
    assert 'CFP_BPIX' not in _flag_header(field, path)


def test_flags_from_another_combine_config_are_reset(config, tmp_path):
    field = _make_field(tmp_path, bad_pixel={'enabled': True})
    expected = nircam_config_hashes(config, field)
    assert expected['CFP_BPIX'] and expected['CFP_OUT']
    for root in (_ROOT, _ROOT2):
        _write_exposure(os.path.join(field.filter_dir('f444w'), f'{root}.fits'),
                        hashes=_process_hashes(expected))
    path, path2 = field.prepare_flags('f444w')
    _stamp_flags(field, path, bpix=expected['CFP_BPIX'], out=expected['CFP_OUT'])
    _stamp_flags(field, path2, bpix=expected['CFP_BPIX'], out='f' * 12)   # outlier config moved on

    stale = orchestrate._stale_flags(field, 'f444w', expected)
    assert stale == {os.path.basename(path2)}

    field.prepare_flags('f444w', reset=stale)
    assert 'CFP_OUT' in _flag_header(field, path)        # kept: combine skips it
    hdr2 = _flag_header(field, path2)                     # reset: the steps run again
    assert 'CFP_OUT' not in hdr2 and 'CFH_OUT' not in hdr2 and 'CFP_BPIX' not in hdr2
    assert set(NIRCAM_COMBINE_HASHED.values()) >= {'CFP_BPIX', 'CFP_OUT'}


def _stale_combine_field(config, tmp_path):
    """A field with two exposures admitted to the combine, the second with
    flags made under another outlier config. Returns ``(field, path, path2)``."""
    field = _make_field(tmp_path, bad_pixel={'enabled': True})
    expected = nircam_config_hashes(config, field)
    for root in (_ROOT, _ROOT2):
        _write_exposure(os.path.join(field.filter_dir('f444w'), f'{root}.fits'),
                        hashes=_process_hashes(expected))
    path, path2 = field.prepare_flags('f444w')
    _stamp_flags(field, path, bpix=expected['CFP_BPIX'], out=expected['CFP_OUT'])
    _stamp_flags(field, path2, bpix=expected['CFP_BPIX'], out='f' * 12)
    return field, path, path2


def test_a_standalone_resample_refuses_stale_flags(config, tmp_path, monkeypatch):
    # Resetting a flag file drops its outlier stamp, and a standalone resample
    # does not run outlier again: it would drizzle only the exposures that
    # kept the stamp. So it refuses instead of resetting.
    field, path, path2 = _stale_combine_field(config, tmp_path)
    ran = []
    monkeypatch.setattr(orchestrate, '_run_resample',
                        lambda *a, **kw: ran.append(kw.get('flags')))

    with pytest.raises(orchestrate.ConfigMismatchError, match='cfpipe nircam combine'):
        orchestrate.run_step('resample', field, config, filters=['f444w'])
    assert not ran and 'CFP_OUT' in _flag_header(field, path2)   # nothing was touched

    # the override resamples them as they are, still without resetting
    orchestrate.run_step('resample', field, config, filters=['f444w'],
                         allow_config_mismatch=True)
    assert len(ran) == 1
    assert _flag_header(field, path2)[cfp.hash_key('CFP_OUT')] == 'f' * 12
    assert 'CFP_OUT' in _flag_header(field, path)


def test_stale_flags_follow_the_runs_subset(config, tmp_path, monkeypatch):
    # a combine scoped to an epoch (or tile) reruns bad_pixel / outlier on that
    # subset only. Stale flags outside it must keep their outlier stamp:
    # nothing in this run would put it back, and the next resample of that
    # exposure's own tile would silently leave it out.
    field, path, path2 = _stale_combine_field(config, tmp_path)
    expected = nircam_config_hashes(config, field)
    field.epochs = {'first': {'files': ['jw01727028001_04101_00003'], 'date_range': None}}
    assert orchestrate._stale_flags(field, 'f444w', expected, epoch='first') == set()
    assert orchestrate._stale_flags(field, 'f444w', expected) == {os.path.basename(path2)}

    seen = {}
    for name in ('apply_mask', 'spike_mask', 'bad_pixel', 'outlier'):
        monkeypatch.setitem(orchestrate._RUNNERS, name, lambda *a, **kw: None)
    monkeypatch.setattr(orchestrate, '_run_resample', lambda *a, **kw: seen.update(kw))
    orchestrate.run_combine(field, config, filters=['f444w'], epoch='first')
    assert seen['epoch'] == 'first'
    assert _flag_header(field, path2)[cfp.hash_key('CFP_OUT')] == 'f' * 12   # untouched


def test_mixed_crds_or_jwst_versions_warn_and_do_not_refuse(config, tmp_path, capsys):
    field = _make_field(tmp_path)
    expected = nircam_config_hashes(config, field)
    cards = (('jwst_1400.pmap', '2.0.1'), ('jwst_1412.pmap', '2.0.1'))
    for root, (ctx, ver) in zip((_ROOT, _ROOT2), cards):
        path = _write_exposure(os.path.join(field.filter_dir('f444w'), f'{root}.fits'),
                               hashes=_process_hashes(expected))
        with fits.open(path, mode='update') as hdul:
            hdul[0].header['CRDS_CTX'] = ctx
            hdul[0].header['CAL_VER'] = ver
            hdul.flush()
    _check(field, expected)                       # not refused
    out = capsys.readouterr().out
    assert 'more than one CRDS context: jwst_1400.pmap (1), jwst_1412.pmap (1)' in out
    assert 'jwst version' not in out              # one version: nothing to say


def test_bad_pixel_masks_are_rebuilt_under_a_new_config(tmp_path):
    from campfire_pipeline.nircam.steps import bad_pixel as BP

    field = _make_field(tmp_path)
    os.makedirs(field.bad_pixel_dir, exist_ok=True)
    exposures = []
    for i, root in enumerate((_ROOT, _ROOT2)):
        path = os.path.join(field.filter_dir('f444w'), f'{root}.fits')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        dq = np.zeros((2048, 2048), np.uint32)
        dq[5, 5] = 1 if i == 0 else 0          # DO_NOT_USE in half the exposures
        fits.HDUList([fits.PrimaryHDU(), fits.ImageHDU(dq, name='DQ')]).writeto(path)
        exposures.append(path)
    field.prepare_flags('f444w')               # the gate into the combine
    det = BP._detector_of(exposures[0])
    mask_path = os.path.join(field.bad_pixel_dir, f'fl_pixels_f444w_{det}.fits')

    cfp.set_config_hashes({'CFP_BPIX': 'a' * 12})
    BP.build_bad_pixel_masks('f444w', exposures, field, {'threshold': 0.8})
    assert fits.getdata(mask_path)[5, 5] == 0
    assert fits.getheader(mask_path)[cfp.hash_key('CFP_BPIX')] == 'a' * 12

    # same config: reused, not rebuilt
    before = os.stat(mask_path).st_mtime_ns
    BP.build_bad_pixel_masks('f444w', exposures, field, {'threshold': 0.8})
    assert os.stat(mask_path).st_mtime_ns == before

    # a new threshold is a new hash: the cached masks are not applied under it
    cfp.set_config_hashes({'CFP_BPIX': 'b' * 12})
    BP.build_bad_pixel_masks('f444w', exposures, field, {'threshold': 0.4})
    assert fits.getdata(mask_path)[5, 5] == 1
    assert fits.getheader(mask_path)[cfp.hash_key('CFP_BPIX')] == 'b' * 12

    # masks from before the hash existed are rebuilt once, then reused
    with fits.open(mask_path, mode='update') as hdul:
        del hdul[0].header[cfp.hash_key('CFP_BPIX')]
        hdul[0].data[5, 5] = 0
        hdul.flush()
    BP.build_bad_pixel_masks('f444w', exposures, field, {'threshold': 0.4})
    assert fits.getdata(mask_path)[5, 5] == 1


# --- the hashes reach worker processes --------------------------------------

@pytest.mark.parametrize('n_processes', [1, 2])
def test_dispatch_carries_the_active_hashes_into_workers(n_processes):
    # Workers are spawned (macOS) or come from a forkserver (Linux), so module
    # state set in the parent only reaches them through the pool initializer.
    cfp.set_config_hashes({'CFP_BKG': 'abc123abc123'})
    seen = orchestrate.dispatch(cfp.config_hashes, [(), ()],
                                n_processes=n_processes, use_starmap=True)
    assert seen == [{'CFP_BKG': 'abc123abc123'}] * 2

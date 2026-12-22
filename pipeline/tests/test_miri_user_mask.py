"""User masks (``.reg`` -> ``CFMASK``) in the MIRI process phase.

superbg and bkg fit with the mask as DO_NOT_USE and write DQ without it; a
mask changed after superbg queues its filter for reprocessing, and superbg and
the combine refuse the filter until then.
"""

import os
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits

from campfire_pipeline.miri import masks
from campfire_pipeline.miri import orchestrate as mo
from campfire_pipeline.imaging.status import StepStatus
from campfire_pipeline.common import cfp

DNU = 1
SHAPE = (20, 24)


def _exposure(path, *, cfmask=None, cards=None, dq=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    hdr = fits.Header()
    for k, v in (cards or {}).items():
        hdr[k] = v
    sci = fits.ImageHDU(np.ones(SHAPE, np.float32), name='SCI')
    sci.header['MJD-AVG'] = 60000.0
    hdus = [fits.PrimaryHDU(header=hdr), sci,
            fits.ImageHDU(np.ones(SHAPE, np.float32), name='ERR'),
            fits.ImageHDU(np.zeros(SHAPE, np.uint32) if dq is None else dq,
                          name='DQ')]
    if cfmask is not None:
        hdus.append(fits.ImageHDU(cfmask.astype(np.uint8), name='CFMASK'))
    fits.HDUList(hdus).writeto(path, overwrite=True)
    return path


def _box():
    m = np.zeros(SHAPE, bool)
    m[5:9, 3:12] = True
    return m


def test_with_user_mask_adds_do_not_use_under_cfmask_only(tmp_path):
    dq = np.zeros(SHAPE, np.uint32)
    dq[0, 0] = 4
    p = _exposure(str(tmp_path / 'f2100w' / 'a_mirimage.fits'), cfmask=_box())
    out = masks.with_user_mask(p, dq)
    assert np.all((out[_box()] & DNU) == DNU)
    assert np.all(out[~_box()] == dq[~_box()])
    assert dq[5, 3] == 0                      # the input is not changed
    bare = _exposure(str(tmp_path / 'f2100w' / 'b_mirimage.fits'))
    assert masks.with_user_mask(bare, dq) is dq


def test_superbg_fits_with_the_mask_and_writes_dq_without_it(tmp_path):
    from campfire_pipeline.miri.steps.superbg import _read
    p = _exposure(str(tmp_path / 'f2100w' / 'a_mirimage.fits'), cfmask=_box())
    d = _read(p)
    assert np.all((d['fit_dq'][_box()] & DNU) == DNU)
    assert not np.any(d['dq'] & DNU)          # what superbg writes back


# --- stale masks: reprocess, refuse --------------------------------------------

@pytest.fixture
def setup(tmp_path, monkeypatch):
    """Two exposures of f2100w that superbg has run on, under a stamp from a
    run with no .reg file."""
    prod = tmp_path / 'products'
    paths = [_exposure(str(prod / 'f2100w' / f'jw0589300100{i}_mirimage.fits'),
                       cards={'CFP_EDGE': 'done', 'CFP_SBKG': 'pool=time', 'CFP_BKG': 'done',
                              'CFP_MASK': 'no .reg file'})
             for i in (1, 2)]
    field = SimpleNamespace(
        mask_dir=str(tmp_path / 'masks'),
        get_exposure_files=lambda filt, tiles=None, work=False: list(paths),
        auxiliary_field=lambda: None)
    monkeypatch.setattr(mo._shared, 'uncal_roots', lambda fld, filt, tiles=None: {
        os.path.basename(p).removesuffix('.fits') for p in paths})
    return field, paths


def _draw(field, path, text='image\npolygon(1,1,5,1,5,5)\n'):
    reg = os.path.join(field.mask_dir, 'f2100w',
                       os.path.basename(path).removesuffix('.fits') + '.reg')
    os.makedirs(os.path.dirname(reg), exist_ok=True)
    with open(reg, 'w') as fh:
        fh.write(text)


def test_no_reg_file_is_not_stale(setup):
    field, paths = setup
    status = StepStatus.scan(paths, keys=cfp.MIRI.keys)
    assert mo._stale_masks(field, 'f2100w', status) == []


def test_a_reg_drawn_after_superbg_reprocesses_the_whole_filter(setup):
    field, paths = setup
    _draw(field, paths[0])
    status = StepStatus.scan(paths, keys=cfp.MIRI.keys)
    stale = mo._stale_masks(field, 'f2100w', status)
    assert [f for f, _ in stale] == [paths[0]]
    mo._reprocess_stale_masks(field, ['f2100w'], status)
    # both exposures, not only the masked one: they share pools
    assert not any(status.has(p, 'CFP_SBKG') for p in paths)
    assert mo._stale_masks(field, 'f2100w', status) == []


def test_a_reg_drawn_on_a_rebuildable_filter_is_stamped_in_place(setup,
                                                                  monkeypatch):
    """superbg and bkg kept what they did: nothing is forgotten, apply_mask
    stamps the new mask, and superbg then rebuilds the pools it touches."""
    field, paths = setup
    for p in paths:
        with fits.open(p, mode='update') as h:
            h[0].header['BKGVARF'] = 1.0
            h.append(fits.ImageHDU(np.zeros(SHAPE, np.float32), name='BKGCORR'))
            h.append(fits.ImageHDU(np.zeros(SHAPE, np.uint8), name='SBKGMASK'))
    _draw(field, paths[0])
    status = StepStatus.scan(paths, keys=cfp.MIRI.keys)
    mo._reprocess_stale_masks(field, ['f2100w'], status)
    assert all(status.has(p, 'CFP_SBKG') for p in paths)
    sent = []
    monkeypatch.setattr(mo, 'get_step_config', lambda *a, **k: {})
    monkeypatch.setattr(mo, 'dispatch', lambda fn, todo, **k: sent.extend(todo))
    mo._run_apply_mask(field, {}, 'f2100w', 1, False, status)
    assert sent == [paths[0]]


def test_superbg_and_combine_refuse_a_filter_with_a_changed_mask(setup, monkeypatch):
    field, paths = setup
    _draw(field, paths[1])
    status = StepStatus.scan(paths, keys=cfp.MIRI.keys)
    monkeypatch.setattr(mo._shared, 'held_exposures', lambda *a, **k: [])
    with pytest.raises(mo.MaskChangedError, match='changed after superbg'):
        mo._run_superbg(field, {}, 'f2100w', 1, False, status)
    monkeypatch.setattr(mo, '_scan_status', lambda field, filters, overwrite=False:
                        StepStatus.scan(paths, keys=cfp.MIRI.keys))
    monkeypatch.setattr(mo._shared, 'run_combine', lambda *a, **k: pytest.fail(
        'combine ran on a filter with a changed mask'))
    monkeypatch.setattr(mo, 'get_step_config', lambda *a, **k: {})
    field.filters = ['f2100w']
    with pytest.raises(mo.MaskChangedError):
        mo.run_combine(field, {}, filters=['f2100w'])


def test_apply_mask_runs_in_process_before_superbg():
    names = [n for n, _ in mo.PROCESS_STEPS]
    assert names.index('edge') < names.index('apply_mask') < names.index('superbg')
    assert 'apply_mask' not in [n for n, _ in mo.COMBINE_STEPS]


def test_a_filter_that_cannot_be_rebuilt_is_refused_not_restamped(setup, monkeypatch):
    """An exposure with no uncal on disk cannot be remade: process refuses
    the filter before forgetting anything, and apply_mask does not restamp
    a stale mask past superbg (the stamp would hide the stale pixels)."""
    field, paths = setup
    _draw(field, paths[0])
    monkeypatch.setattr(mo._shared, 'uncal_roots', lambda fld, filt, tiles=None: {
        os.path.basename(paths[1]).removesuffix('.fits')})
    status = StepStatus.scan(paths, keys=cfp.MIRI.keys)
    with pytest.raises(mo.MaskChangedError, match='no uncal'):
        mo._reprocess_stale_masks(field, ['f2100w'], status)
    assert all(status.has(p, 'CFP_SBKG') for p in paths)
    monkeypatch.setattr(mo, 'get_step_config', lambda *a, **k: {})
    monkeypatch.setattr(mo, 'dispatch', lambda *a, **k: pytest.fail(
        'apply_mask restamped a stale mask past superbg'))
    with pytest.raises(mo.MaskChangedError, match='changed after superbg'):
        mo._run_apply_mask(field, {}, 'f2100w', 1, False, status)


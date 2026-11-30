"""Tests for the sky_step background-model ladder (skyfit helpers).

Covers the two detector-shaped rungs added to ``[nircam.sky].method``:
``per_amp_pedestal`` (one scalar per readout amplifier) and ``row``
(per-amplifier pedestal + a full-width band-limited per-row term). The
frame-wide scalar ``pedestal`` rung is unchanged and exercised elsewhere.

Frames are ``(512, 2048)`` so the real ``NIR_AMPS`` column geometry applies
(the amplifiers are 512-column strips; row count is arbitrary).
"""
import numpy as np
import pytest
from astropy.stats import mad_std

from campfire_pipeline.nircam.constants import NIR_AMPS
from campfire_pipeline.nircam.skyfit import (
    fit_amp_pedestals,
    fit_row_term,
    sky_background_model,
)

H, W = 512, 2048
AMP_LEVELS = {'A': 0.05, 'B': 0.02, 'C': -0.03, 'D': 0.01}


def _amp_cols(amp):
    _, _, c0, c1 = NIR_AMPS[amp]['data']
    return c0, c1


def _amp_frame(seed=0, noise=0.01, levels=AMP_LEVELS):
    rng = np.random.default_rng(seed)
    sci = noise * rng.standard_normal((H, W))
    for amp, lv in levels.items():
        c0, c1 = _amp_cols(amp)
        sci[:, c0:c1] += lv
    return sci


def _amp_resid_medians(resid):
    return [float(np.median(resid[:, slice(*_amp_cols(a))])) for a in 'ABCD']


def test_amp_pedestals_recover_planted_levels():
    sci = _amp_frame()
    model, peds = fit_amp_pedestals(sci, np.zeros((H, W), bool))
    for amp, lv in AMP_LEVELS.items():
        assert abs(peds[amp] - lv) < 3e-3, (amp, peds[amp], lv)
    # After removal, per-amp medians agree — the amp-to-amp step is gone.
    assert np.ptp(_amp_resid_medians(sci - model)) < 2e-3


def test_amp_pedestals_robust_to_faint_source():
    """A faint extended source in one amp barely moves its mode-fit pedestal."""
    sci = _amp_frame()
    yy, xx = np.indices((H, W))
    peak = 0.02
    src = peak * np.exp(-((yy - 256) ** 2 + (xx - 768) ** 2) / (2 * 60 ** 2))
    _, peds0 = fit_amp_pedestals(sci, np.zeros((H, W), bool))
    _, peds1 = fit_amp_pedestals(sci + src, np.zeros((H, W), bool))
    # Source sits in amp B (cols 512-1024): pedestal shift << source peak.
    assert abs(peds1['B'] - peds0['B']) < 0.15 * peak
    # Amps with no source are untouched.
    for amp in 'ACD':
        assert abs(peds1[amp] - peds0[amp]) < 1e-3


def test_row_term_removes_shared_banding():
    rng = np.random.default_rng(1)
    rows = np.arange(H)
    banding = 0.02 * np.sin(2 * np.pi * rows / 120)  # ~120px: inside the band
    sci = 0.01 * rng.standard_normal((H, W)) + banding[:, None]
    model, rms = fit_row_term(sci, np.zeros((H, W), bool))
    before = mad_std(np.median(sci, axis=1))
    after = mad_std(np.median(sci - model, axis=1))
    assert after < 0.3 * before
    assert rms > 0.5 * mad_std(banding)  # captured most of the amplitude


def test_row_term_preserves_large_scale():
    """A broad row gradient (>> highpass scale) is left for the mosaic."""
    rows = np.arange(H)
    grad = 0.02 * (rows / H)  # linear ramp over 512 rows
    sci = np.broadcast_to(grad[:, None], (H, W)).copy()
    model, _ = fit_row_term(sci, np.zeros((H, W), bool))
    interior = slice(60, H - 60)
    resid_rowmed = np.median(sci - model, axis=1)
    assert np.ptp(resid_rowmed[interior]) > 0.5 * np.ptp(grad[interior])


def test_row_model_has_no_amp_step():
    """The per-row term is identical across every column, so it cannot
    introduce an amplifier-boundary step."""
    rows = np.arange(H)
    banding = 0.02 * np.sin(2 * np.pi * rows / 100)
    model, _ = fit_row_term(np.broadcast_to(banding[:, None], (H, W)),
                            np.zeros((H, W), bool))
    assert np.allclose(model, model[:, :1])


def test_sky_background_model_row_stacks_pedestal_and_banding():
    sci = _amp_frame()
    rows = np.arange(H)
    banding = 0.015 * np.sin(2 * np.pi * rows / 100)
    sci = sci + banding[:, None]
    mask = np.zeros((H, W), bool)

    ped_only, _ = fit_amp_pedestals(sci, mask)
    row_scatter_ped = mad_std(np.median(sci - ped_only, axis=1))

    model, prov = sky_background_model(sci, mask, 'row')
    resid = sci - model
    # Amp steps removed AND banding reduced relative to pedestal-only.
    assert np.ptp(_amp_resid_medians(resid)) < 3e-3
    assert mad_std(np.median(resid, axis=1)) < 0.4 * row_scatter_ped
    assert prov['method'] == 'row' and 'row_rms' in prov and 'row_band' in prov


def test_sky_background_model_per_amp_matches_helper():
    sci = _amp_frame()
    mask = np.zeros((H, W), bool)
    model, prov = sky_background_model(sci, mask, 'per_amp_pedestal')
    ref, peds = fit_amp_pedestals(sci, mask)
    assert np.array_equal(model, ref)
    assert prov['pedestals'] == peds and 'row_rms' not in prov


def test_sky_background_model_unknown_method_raises():
    with pytest.raises(ValueError, match='unknown sky method'):
        sky_background_model(_amp_frame(), np.zeros((H, W), bool), 'twod')


def test_fit_row_term_bad_band_raises():
    with pytest.raises(ValueError, match='must exceed'):
        fit_row_term(np.zeros((H, W)), np.zeros((H, W), bool),
                     lowpass=80, highpass=3)


def test_fit_row_term_all_masked_returns_zero():
    model, rms = fit_row_term(_amp_frame(), np.ones((H, W), bool))
    assert np.all(model == 0) and rms == 0.0

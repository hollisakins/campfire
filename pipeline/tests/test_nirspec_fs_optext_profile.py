"""Fixed-slit optimal-extraction profile follows the target, not a brighter neighbour.

GO 6954: a z~1 galaxy five times brighter than the z~13.5 target shares the
S200A1 slit ~17 px away. An unbounded fixed-slit profile followed the
neighbour; the contiguous bound keeps the target's own light, wings included.
"""

import numpy as np

from campfire_pipeline.nirspec.extraction import contiguous_source_mask, optext_profile


def _gauss(n, mu, sigma, amp):
    y = np.arange(n)
    return amp * np.exp(-0.5 * ((y - mu) / sigma) ** 2)


def _cut():
    n = 55
    c = _gauss(n, 10, 1.5, 1.0) + _gauss(n, 27, 2.0, 0.2)
    c[18:22] = -0.05          # nod residual between the two sources
    return c


def test_fixed_slit_profile_ignores_brighter_neighbour():
    c = _cut()
    prof = optext_profile(c, 25.5, 28.5, fixed_slit=True)
    assert np.isclose(np.nansum(prof), 1.0)
    assert prof[5:16].sum() == 0              # neighbour excluded
    assert np.argmax(prof) == 27


def test_fixed_slit_profile_keeps_wings_beyond_the_aperture():
    c = _cut()
    mask = contiguous_source_mask(c, 25.5, 28.5)
    on = np.flatnonzero(mask)
    assert on.min() < 26 and on.max() > 27    # wider than the nominal aperture
    assert on.min() >= 22                     # stops at the residual / neighbour


def test_msa_profile_is_the_aperture():
    c = _cut()
    prof = optext_profile(c, 25.5, 28.5)
    assert set(np.flatnonzero(prof)) == {26, 27}   # pixels i with start < i, i + 1 <= end


def test_no_positive_light_falls_back_to_the_aperture():
    c = -np.ones(20)
    mask = contiguous_source_mask(c, 8.5, 11.5)
    assert set(np.flatnonzero(mask)) == {9, 10}


def test_peak_just_outside_the_aperture_is_followed():
    # snake_ls1_ddt: the source peaks a pixel past the nominal aperture.
    n = 55
    c = _gauss(n, 30, 2.5, 1.0)
    c[:22] = -0.2
    c[37:] = -0.2
    mask = contiguous_source_mask(c, 24.5, 29.5)
    on = np.flatnonzero(mask)
    assert 30 in on and on.max() >= 34 and on.min() <= 26

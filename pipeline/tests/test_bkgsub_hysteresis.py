"""Seeded (hysteresis) source detection in the bkg mask tiers.

A single low cut masks every faint structure, including a row stripe; with a
seed threshold a tier keeps only the low-threshold regions that hold a real
source, and ``tier_grow_max_factor`` stops a region that runs off along a
stripe attached to a source.
"""

import numpy as np

from campfire_pipeline.imaging.bkgsub import SubtractBackground


def _image():
    """Unit-rms-free scene (rms passed explicitly): a bright source with
    faint wings, an isolated faint row stripe, and a faint stripe attached to
    a second bright source."""
    img = np.zeros((200, 400))
    yy, xx = np.mgrid[:200, :400]
    img += 5.0 * np.exp(-((yy - 50) ** 2 + (xx - 60) ** 2) / (2 * 3.0 ** 2))   # core
    img += 0.8 * np.exp(-((yy - 50) ** 2 + (xx - 60) ** 2) / (2 * 10.0 ** 2))  # wings
    img[120:123, 100:380] += 0.8                                               # stripe
    img += 5.0 * np.exp(-((yy - 170) ** 2 + (xx - 60) ** 2) / (2 * 3.0 ** 2))
    img[170:172, 60:380] += 0.8                                                # attached stripe
    return img


def _sb(**kw):
    base = dict(tier_kernel_size=[1], tier_npixels=[5], tier_nsigma=[0.5],
                tier_dilate_size=[0])
    base.update(kw)
    return SubtractBackground(**base)


def _tier(sb, img):
    return sb.tier_mask(img, np.zeros(img.shape, bool), 1.0, tiernum=0)


def test_single_low_cut_masks_the_stripe():
    m = _tier(_sb(), _image())
    assert m[121, 300]          # isolated stripe masked
    assert m[50, 68]            # wing masked (0.7: above 0.5, below 2)


def test_seeded_detection_skips_an_isolated_stripe_but_keeps_wings():
    m = _tier(_sb(tier_seed_nsigma=[2.0]), _image())
    assert not m[121, 300]      # no seed on the stripe
    assert m[50, 60] and m[50, 68]   # core and its wing (grown from the seed)


def test_grow_cap_stops_a_stripe_attached_to_a_source():
    img = _image()
    uncapped = _tier(_sb(tier_seed_nsigma=[2.0]), img)
    assert uncapped[171, 350]   # growth runs along the attached stripe
    capped = _tier(_sb(tier_seed_nsigma=[2.0], tier_grow_max_factor=5.0), img)
    assert not capped[171, 350]
    assert capped[170, 60]      # the source's seed stays masked


def test_default_is_unchanged():
    img = _image()
    assert np.array_equal(_tier(_sb(), img), _tier(_sb(tier_seed_nsigma=[]), img))

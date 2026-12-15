"""The shared per-exposure background chain (``imaging/bkg_chain.py``).

The NIRCam step's use of it is covered by ``test_nircam_bkg.py``; these check
the parts an instrument hands in: a pedestal over arbitrary regions, and a
chain run with no readout-pattern term.
"""

import numpy as np

from campfire_pipeline.imaging import bkg_chain
from campfire_pipeline.imaging.bkgsub import SubtractBackground


def _sb():
    return SubtractBackground(ring_radius_in=40, ring_width=4, ring_downsample=4,
                              tier_kernel_size=[9, 5, 2], tier_npixels=[10, 3, 1],
                              tier_nsigma=[1.5, 1.5, 1.5],
                              tier_dilate_size=[15, 11, 9])


def test_region_pedestal_one_level_per_region():
    rng = np.random.default_rng(0)
    data = rng.normal(0.0, 1.0, (200, 300))
    regions = [(slice(0, 200), slice(0, 100)), (slice(0, 200), slice(100, 300))]
    data[regions[0]] += 5.0
    data[regions[1]] -= 3.0
    mask = np.zeros(data.shape, bool)
    data[50:60, 20:40] = 1e4          # a masked source must not move the level
    mask[50:60, 20:40] = True
    ped, levels = bkg_chain.region_pedestal(data, mask, regions)
    assert abs(levels[0] - 5.0) < 0.05 and abs(levels[1] + 3.0) < 0.05
    assert np.all(ped[regions[0]] == levels[0])
    assert np.all(ped[regions[1]] == levels[1])


def test_scale_mask_config_scales_lengths_and_areas():
    cfg = {'ring_radius_in': 80, 'ring_width': 4, 'tier_kernel_size': [25, 5],
           'tier_npixels': [16, 1], 'tier_nsigma': 1.5}
    out = bkg_chain.scale_mask_config(cfg, 0.25)
    assert out['ring_radius_in'] == 20 and out['ring_width'] == 1
    assert out['tier_kernel_size'] == [6, 1]
    assert out['tier_npixels'] == [1, 1]
    assert out['tier_nsigma'] == 1.5
    assert bkg_chain.scale_mask_config(cfg, 1.0) == cfg


def test_run_chain_without_readout_term_removes_region_levels():
    rng = np.random.default_rng(1)
    shape = (256, 256)
    sci = rng.normal(0.0, 1.0, shape)
    regions = [(slice(0, 256), slice(0, 128)), (slice(0, 256), slice(128, 256))]
    sci[regions[0]] += 4.0
    sci[regions[1]] -= 2.0
    err = np.ones(shape, np.float32)
    dq = np.zeros(shape, np.uint32)

    def pedestal(image, mask):
        return bkg_chain.region_pedestal(image, mask, regions)[0]

    comp = {}
    out = bkg_chain.run_chain(
        sci, err, dq, np.zeros(shape, bool), sb=_sb(), sb_det=None, n_iter=2,
        remask=True, pedestal_fn=pedestal, striping_fn=None, subtract_2d=False,
        b2d_order='last', b2d_extra_dilate=0.0, components_out=comp)
    assert np.allclose(out['resid'] + out['correction'], sci)
    for reg in regions:
        assert abs(np.median(out['resid'][reg])) < 0.05
    assert np.allclose(comp['ped'], out['correction'])
    assert out['det_struct'] == 0.0

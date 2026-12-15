"""The per-exposure source mask of the Roman ``bkg`` step.

The tiered detector the other imaging instruments use
(``imaging.bkgsub.SubtractBackground``, mask only), from ``[romanwfi.bkg.mask]``.
Its lengths are written at the 30 mas scale NIRCam's are tuned at and
multiplied by ``pixel_scale_factor``, by default 30 mas over the detector's
110 mas pixel: the footprints to cover are galaxies and the wings of stars,
which have an angular size, not a size in pixels.
"""

import numpy as np

from campfire_pipeline.imaging.bkg_chain import scale_mask_config
from campfire_pipeline.imaging.bkgsub import SubtractBackground
from campfire_pipeline.roman.constants import JWST_DQ, PIXEL_SCALE_ARCSEC

DEFAULT_SCALE_FACTOR = 0.030 / PIXEL_SCALE_ARCSEC


def scale_factor(mask_cfg):
    return float(mask_cfg.get('pixel_scale_factor', DEFAULT_SCALE_FACTOR))


def mask_builder(mask_cfg, extra=None):
    """``(SubtractBackground, factor)`` from ``[romanwfi.bkg.mask]``.
    ``extra`` is merged over the scaled table (the 2-D fit parameters, already
    in pixels)."""
    cfg = {k: v for k, v in mask_cfg.items() if k != 'pixel_scale_factor'}
    f = scale_factor(mask_cfg)
    scaled = scale_mask_config(cfg, f)
    if extra:
        scaled.update(extra)
    return SubtractBackground.from_config(scaled), f


def good_pixels(sci, dq):
    """Pixels a fit may use: finite and not ``DO_NOT_USE``."""
    return np.isfinite(sci) & ((dq & np.uint32(JWST_DQ['DO_NOT_USE'])) == 0)

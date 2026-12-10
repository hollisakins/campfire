"""The per-exposure source mask of the MIRI steps.

``superbg`` and ``bkg`` mask sources with the same tiered detector NIRCam uses
(``imaging.bkgsub.SubtractBackground``, mask only), from one config table,
``[miri.bkg.mask]``. Its lengths are written at the 30 mas scale NIRCam's are
tuned at and scaled per filter by ``pixel_scale_factor``: 0.5 puts them at the
NIRCam long-wavelength detector's footing (a PSF a little over 2 pixels wide,
which is F560W and F770W on MIRI), and the longer filters grow with their PSF.
"""

import numpy as np

from campfire_pipeline.imaging.bkg_chain import scale_mask_config
from campfire_pipeline.imaging.bkgsub import SubtractBackground
from campfire_pipeline.miri.constants import PSF_FWHM_ARCSEC

_REFERENCE_FWHM = PSF_FWHM_ARCSEC['f770w']


def default_scale_factor(filt):
    """0.5 up to F770W, growing with the PSF width beyond it."""
    fwhm = PSF_FWHM_ARCSEC.get(filt.lower(), _REFERENCE_FWHM)
    return 0.5 * max(1.0, fwhm / _REFERENCE_FWHM)


def scale_factor(filt, mask_cfg):
    """The mask length factor of *filt*: ``pixel_scale_factor[filt]`` when the
    config names it, else :func:`default_scale_factor`."""
    table = mask_cfg.get('pixel_scale_factor', {}) or {}
    return float(table.get(filt.lower(), default_scale_factor(filt)))


def mask_builder(filt, mask_cfg, extra=None):
    """``(SubtractBackground, factor)`` for *filt* from ``[miri.bkg.mask]``.

    ``extra`` is merged over the scaled table (the ``bkg`` step adds its 2-D
    fit parameters, already in pixels).
    """
    cfg = {k: v for k, v in mask_cfg.items() if k != 'pixel_scale_factor'}
    f = scale_factor(filt, mask_cfg)
    scaled = scale_mask_config(cfg, f)
    if extra:
        scaled.update(extra)
    return SubtractBackground.from_config(scaled), f


def good_pixels(sci, dq, region):
    """Pixels a fit may use: finite, inside a fitted region, and carrying
    neither ``DO_NOT_USE`` nor ``NON_SCIENCE``."""
    from jwst.datamodels import dqflags
    bad = dqflags.pixel['DO_NOT_USE'] | dqflags.pixel['NON_SCIENCE']
    return np.isfinite(sci) & region & ((dq & bad) == 0)

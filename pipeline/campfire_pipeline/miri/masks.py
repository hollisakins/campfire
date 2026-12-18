"""The per-exposure source mask of the MIRI steps.

``superbg`` and ``bkg`` mask sources with the same tiered detector NIRCam uses
(``imaging.bkgsub.SubtractBackground``, mask only), from one config table,
``[miri.bkg.mask]``. Its lengths are written at the 30 mas scale NIRCam's are
tuned at and scaled per filter by ``pixel_scale_factor``: 0.5 puts them at the
NIRCam long-wavelength detector's footing (a PSF a little over 2 pixels wide,
which is F560W and F770W on MIRI), and the longer filters grow with their PSF.
"""

import os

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


def with_user_mask(path, dq):
    """*dq* with ``DO_NOT_USE`` added where the exposure's user mask
    (``CFMASK``, written by ``apply_mask`` from its ``.reg``) is set.

    ``superbg`` and ``bkg`` fit on this, in memory, as the combine does
    (``imaging.flags.mask_bits``): a masked area (scattered light, a
    satellite trail) enters no template, no visit-mosaic detection and no
    background fit. The DQ on disk is left without the mask, so an edited
    ``.reg`` is honored by rebuilding the frame, not by undoing flags.
    """
    from campfire_pipeline.imaging.flags import mask_bits
    bits = mask_bits(path, fuse_spike=False)
    return dq if bits is None else (dq | bits.astype(dq.dtype))


def reproject_sky_mask(mask_paths, exposure_paths):
    """A sky mask resampled onto each exposure: True where it is masked.

    ``mask_paths`` is one FITS image with a celestial WCS (the first HDU with
    data), nonzero where masked, e.g. a segmentation map or the source mask
    of a deeper mosaic, or a list of them (the tiles of one, see ``cfpipe miri
    srcmask``), masked where any is. Each pixel of an exposure takes the value
    of the mask pixel at its sky position (nearest); outside the masks nothing
    is masked. Returns a bool array ``(n, ny, nx)``.
    """
    from astropy.io import fits
    from astropy.wcs import WCS
    from stdatamodels.jwst.datamodels import ImageModel
    if isinstance(mask_paths, (str, os.PathLike)):
        mask_paths = [mask_paths]
    heads = []
    for path in mask_paths:
        with fits.open(path, memmap=False, lazy_load_hdus=True) as h:
            k = next(i for i, x in enumerate(h) if x.header.get('NAXIS') == 2
                     or x.header.get('ZNAXIS') == 2)
            hdr = h[k].header
            shape = (int(hdr.get('ZNAXIS2', hdr['NAXIS2'])),
                     int(hdr.get('ZNAXIS1', hdr['NAXIS1'])))
            heads.append((path, k, shape, WCS(hdr).celestial))
    skies = {}

    def sky(i):
        # a tile's pixels are read the first time an exposure lands on it
        if i not in skies:
            path, k = heads[i][:2]
            with fits.open(path, memmap=False) as h:
                skies[i] = np.asarray(h[k].data) != 0
        return skies[i]

    out = []
    for p in exposure_paths:
        with ImageModel(p) as m:
            ny, nx = m.data.shape
            iy, ix = np.indices((ny, nx), dtype=np.float64)
            ra, dec = m.meta.wcs(ix, iy)
        m_ = np.zeros((ny, nx), bool)
        for i, (_, _, shape, w) in enumerate(heads):
            # a coarse look first: most tiles do not reach most exposures
            x, y = w.all_world2pix(ra[::16, ::16], dec[::16, ::16], 0)
            pad = 16 * 3
            if not ((x > -pad) & (x < shape[1] + pad)
                    & (y > -pad) & (y < shape[0] + pad)).any():
                continue
            x, y = w.all_world2pix(ra, dec, 0)
            x = np.rint(np.nan_to_num(x, nan=-1)).astype(int)
            y = np.rint(np.nan_to_num(y, nan=-1)).astype(int)
            inside = (x >= 0) & (x < shape[1]) & (y >= 0) & (y < shape[0])
            m_[inside] |= sky(i)[y[inside], x[inside]]
        out.append(m_)
    return np.array(out)

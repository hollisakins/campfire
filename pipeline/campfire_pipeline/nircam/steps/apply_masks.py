"""
apply_masks: record user region-file masks on the canonical exposure.

First step of the combine phase. Reads ``.reg`` files from
``mask_dir/<filter>/<rootname>.reg``, rasterizes each region to a pixel mask
using the exposure WCS, and writes the union as a ``CFMASK`` extension on the
canonical file. The canonical's SCI and DQ are left untouched — the mask is a
per-exposure property recorded *alongside* the science data, not baked into it.

The mask's actual effect on the mosaic (exclusion from outlier detection and
resample, via ``good_bits='~DO_NOT_USE'``) happens later, when the combine
reads the exposure: ``flags.fused_dq`` takes CFMASK into the data-quality array
it uses as ``DO_NOT_USE``, in memory. Keeping the canonical DQ mask-free means (a) the
canonical stays byte-identical to the process output apart from the added
CFMASK extension — so it deploys and re-reviews cleanly — and (b) mask edits
are non-destructive and fully reversible, since CFMASK is rebuilt from scratch
every run.

Because ``apply_masks`` short-circuits when the canonical already carries
``CFP_MASK``, re-run with ``--reset-from apply_masks`` (or ``--overwrite``) to
pick up an edited ``.reg`` file.

If there is no ``.reg`` file for an exposure, the step still stamps
``CFP_MASK = 'no .reg file'`` so the status command can distinguish
"ran-but-n/a" from "not yet run". CFMASK is not created in this case.
"""

import os
import warnings

import numpy as np
from astropy.io import fits

from campfire_pipeline.common.io import log, atomic_save
from campfire_pipeline.common import cfp


def _rasterize_regions(regs, wcs, shape, reg_file=''):
    """Union a list of DS9 regions into a 0/1 ``uint8`` mask of ``shape``.

    Regions already in image/pixel coordinates (``PixelRegion`` — what
    ``campfire deploy pull-masks`` writes, since the web canvas is
    pixel-native) are rasterized directly; only sky regions (legacy
    FK5/ICRS hand-drawn masks) are projected through the exposure ``wcs``
    via ``to_pixel``. Calling ``to_pixel`` on a region that is *already*
    pixel raises ``AttributeError`` — the crash this guards against.

    A region that fails to project, or whose footprint falls entirely off
    the frame (``to_image`` → ``None``), is skipped with a warning rather
    than aborting the whole exposure.
    """
    from regions import PixelRegion

    cfmask = np.zeros(shape, np.uint8)
    for reg in regs:
        try:
            reg_pix = reg if isinstance(reg, PixelRegion) else reg.to_pixel(wcs)
            mask_arr = reg_pix.to_mask(mode='center').to_image(shape)
        except (ValueError, TypeError, AttributeError) as e:
            log(f"Warning: skipping region in {reg_file}: {e}")
            continue
        if mask_arr is None:
            # Region footprint doesn't overlap the frame — nothing to mask.
            continue
        cfmask |= mask_arr.astype(bool).astype(np.uint8)
    return cfmask


def _exposure_fits_wcs(exposure_file):
    """The FITS (TAN-SIP) WCS of a canonical exposure, from its SCI header.

    Only sky regions are projected through it; portal masks are pixel regions.
    ``DataModel.get_fits_wcs()``, used here before, was removed in
    stdatamodels 6 (jwst 3.0), which crashed every exposure with a mask file.
    """
    from astropy.wcs import WCS

    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        return WCS(fits.getheader(exposure_file, 'SCI'))


def apply_masks_step(exposure_file, field, step_config, overwrite=False,
                     status=None):
    """Apply region-file masks to a single canonical exposure.

    Parameters
    ----------
    exposure_file : str
    field : Field
    step_config : dict
        ``[nircam.apply_mask]`` (legacy ``[nircam.stage2.apply_mask]``). No
        tunable keys — the mask is recorded as a CFMASK extension and honored
        via DO_NOT_USE when the combine reads the exposure (``flags.fused_dq``).
    overwrite : bool
    status : StepStatus, optional
        Pre-scanned CFP_* status cache.
    """
    rootname = os.path.basename(exposure_file).removesuffix('.fits')
    filtname = exposure_file.split('/')[-2]

    if cfp.should_skip(exposure_file, 'CFP_MASK', rootname,
                       'apply_masks', status, overwrite):
        return

    reg_file = os.path.join(field.mask_dir, filtname, f'{rootname}.reg')

    if not os.path.exists(reg_file):
        log(f"No mask file for {rootname}; stamping CFP_MASK='no .reg file'")
        from jwst.datamodels import ImageModel
        with ImageModel(exposure_file) as m:
            atomic_save(
                m, exposure_file,
                header_updates=cfp.format(CFP_MASK='no .reg file'),
            )
        return

    log(f"Applying masks from {os.path.basename(reg_file)} to {rootname}")

    from regions import Regions
    from jwst.datamodels import ImageModel

    with ImageModel(exposure_file) as model:
        wcs = _exposure_fits_wcs(exposure_file)
        shape = model.data.shape

        # CFMASK is a plain 0/1 union of the user regions, rebuilt from scratch
        # each run. It records *what* is masked; the DO_NOT_USE fuse (how the
        # mask is honored) happens when the combine reads it, so the canonical
        # SCI/DQ are never touched here.
        regs = Regions.read(reg_file)
        cfmask = _rasterize_regions(regs, wcs, shape, reg_file=reg_file)

        cfmask_hdu = fits.ImageHDU(cfmask, name='CFMASK')
        atomic_save(
            model, exposure_file,
            header_updates=cfp.format(CFP_MASK=None),
            extra_hdus=[cfmask_hdu],
        )
        log(f"Masks applied: {rootname}")

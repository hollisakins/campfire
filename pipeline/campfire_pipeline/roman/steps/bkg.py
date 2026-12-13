"""bkg: readout pattern, sky and variance of one Roman WFI exposure.

Per-exposure step: the shared chain (``imaging/bkg_chain.run_chain``, the loop
NIRCam's and MIRI's ``bkg`` run) with the WFI's amplifier layout and readout
terms (``roman/readout.py``, where the model and the measurements behind it
are). Each iteration, on one source mask rebuilt on the flattened frame:

* a level per amplifier (32);
* the smooth 2-D background (``subtract_2d``, a mesh of ``bkg2d.box_size``
  pixels): the sky, its gradients, scattered light;
* a level per column, and a level per row common to the detector: the 1/f
  banding.

``bkg2d.fit_order = "first"`` fits the smooth model before the row and column
levels, so a gradient is claimed by the model that can follow it and the row
level is left with the banding.

The variances are then put in the form the combine reads them in
(``imaging/exposure.py``): ``VAR_RNOISE`` becomes the **background-limited**
variance, the read noise plus the Poisson noise of the background that was
just subtracted, and ``VAR_POISSON`` keeps what is above it. A WFI exposure
is sky-limited, so this is what an inverse-variance weight and the outlier
test's noise model should be made of; the Level 2 read-noise term alone is a
tenth of it. The background term is scaled by one factor to the measured sky
scatter, as NIRCam's ``VAR_RNOISE`` is, and ``ERR`` is rebuilt from the sum.
Writes ``SRCMASK`` and stamps ``CFP_BKG``.
"""

import os

import numpy as np
from astropy.io import fits

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import atomic_save, log
from campfire_pipeline.imaging import bkg_chain
from campfire_pipeline.roman import masks, readout
from campfire_pipeline.roman.constants import JWST_DQ


def reduce_frame(sci, err, dq, step_config, components_out=None):
    """Run the chain on one detector's arrays.

    Returns ``(correction, srcmask, good, resid, level)``: the image to
    subtract, the final source mask, the fit-eligible pixels, the corrected
    image as the chain holds it (0 where not ``good``), and the mean level
    removed.
    """
    cfg = step_config
    mask_cfg = dict(cfg.get('mask', {}))
    b2d_cfg = cfg.get('bkg2d', {})
    strp_cfg = cfg.get('striping', {})
    ped_cfg = cfg.get('pedestal', {})
    subtract_2d = bool(cfg.get('subtract_2d', True))
    b2d_order = str(b2d_cfg.get('fit_order', 'first'))
    if b2d_order not in ('first', 'last'):
        raise ValueError(
            f"[romanwfi.bkg.bkg2d].fit_order={b2d_order!r} not in "
            f"('first', 'last')")

    extra = {}
    if subtract_2d:
        filter_size = b2d_cfg.get('filter_size', 3)
        extra = dict(
            bg_box_size=int(b2d_cfg.get('box_size', 128)),
            bg_filter_size=(tuple(filter_size)
                            if isinstance(filter_size, list) else filter_size),
            bg_sigma=b2d_cfg.get('sigma', 3.0),
            bg_exclude_percentile=b2d_cfg.get('exclude_percentile', 90),
            bg_reject=bool(b2d_cfg.get('reject', False)),
        )
    sb, f = masks.mask_builder(mask_cfg, extra=extra)

    good = masks.good_pixels(sci, dq)
    dq_fit = ~good
    seed_dq = np.where(good, 0, 1).astype(np.uint32)
    frame = np.where(good, sci, 0.0)
    regions = readout.amp_regions(sci.shape)

    def _pedestal(image, mask):
        return bkg_chain.region_pedestal(
            image, mask, regions, sigma=ped_cfg.get('sigma', 3.0),
            maxiters=int(ped_cfg.get('maxiters', 3)))[0]

    def _striping(meas, fitmask, det_struct):
        return readout.striping(
            meas, fitmask,
            columns=bool(strp_cfg.get('columns', True)),
            rows=bool(strp_cfg.get('rows', True)),
            per_amp=bool(strp_cfg.get('per_amp', False)),
            amp_smooth=int(strp_cfg.get('amp_smooth', 65)),
            row_min_pixels=int(strp_cfg.get('row_min_pixels', 400)),
            column_min_pixels=int(strp_cfg.get('column_min_pixels', 200)))

    striping_on = (bool(strp_cfg.get('columns', True))
                   or bool(strp_cfg.get('rows', True)))
    chain = bkg_chain.run_chain(
        frame, err, seed_dq, dq_fit, sb=sb, sb_det=None,
        n_iter=int(cfg.get('n_iterations', 2)),
        remask=bool(strp_cfg.get('remask_each_iter', True)),
        pedestal_fn=_pedestal,
        striping_fn=_striping if striping_on else None,
        subtract_2d=subtract_2d, b2d_order=b2d_order,
        b2d_extra_dilate=(float(b2d_cfg.get('extra_dilate', 20.0)) * f
                          if subtract_2d else 0.0),
        components_out=components_out)

    correction = chain['correction']
    srcmask = chain['srcmask']
    sky = good & ~srcmask
    level = float(np.mean(correction[sky])) if sky.any() else 0.0
    return (correction, srcmask, good, np.where(good, chain['resid'], 0.0),
            level)


def poisson_coefficient(sci, var_poisson, sky):
    """Poisson variance per unit of signal on the sky pixels (``sky``, a
    boolean image) of a frame that still has its background: the ratio of
    their median variance to their median signal. 0 when it cannot be
    measured.

    The Level 2 Poisson variance is the fitted count rate times a number that
    depends on the gain and the ramp's weights, so it is close to one value
    over a detector (a few percent of scatter on the simulations).
    """
    use = (sky & np.isfinite(sci) & (sci > 0)
           & np.isfinite(var_poisson) & (var_poisson > 0))
    if use.sum() < 100:
        return 0.0
    return float(np.median(var_poisson[use]) / np.median(sci[use]))


def split_background_variance(correction, var_rnoise, var_poisson,
                              coefficient):
    """``(var_background, var_source)``: the read noise plus the Poisson
    variance of the background that is subtracted, and the Poisson variance
    above it.

    The background's term is ``coefficient * correction``, from the smooth
    model and not from the pixel. A pixel's own Level 2 Poisson variance
    follows its measured rate, noise included (their correlation is 0.85 on
    blank sky), and an inverse-variance weight made of it would favour the
    pixels that scattered low.
    """
    var_sky = coefficient * np.clip(np.nan_to_num(correction), 0.0, None)
    var_poisson = np.where(np.isfinite(var_poisson) & (var_poisson > 0),
                           var_poisson, 0.0)
    return var_rnoise + var_sky, np.clip(var_poisson - var_sky, 0.0, None)


def variance_factor(resid, var_background, srcmask, good, var_cfg):
    """Factor that brings ``var_background`` to the measured sky variance
    (``bkg_chain.variance_rescale``), or 1 when it is off or undefined."""
    if not bool(var_cfg.get('rescale', True)) or not (good & ~srcmask).any():
        return 1.0
    factor = bkg_chain.variance_rescale(
        resid, np.where(good, var_background, 0.0), srcmask | ~good,
        int(var_cfg.get('block_size', 7)))
    return float(factor) if np.isfinite(factor) and factor > 0 else 1.0


def bkg_model(model, step_config, components_out=None, detect_config=None):
    """The background step on an open exposure (``roman.exposure.Model``), in
    memory. Returns ``(header updates, extra extensions, level, variance
    factor)`` for the caller to write with the exposure; with
    *detect_config*, the sources detected on the result are among them
    (``detect.py``)."""
    rootname = os.path.basename(model.path).removesuffix('.fits')
    sci0 = model.data.copy()
    correction, srcmask, good, resid, level = reduce_frame(
        sci0, model.err, model.dq, step_config,
        components_out=components_out)
    coefficient = poisson_coefficient(sci0, model.var_poisson,
                                      good & ~srcmask)
    if coefficient == 0:
        log(f"  WARNING: {rootname}: no Poisson variance on the sky "
            f"pixels; VAR_RNOISE keeps the read noise only")
    var_bg, var_src = split_background_variance(
        correction, model.var_rnoise, model.var_poisson, coefficient)
    factor = variance_factor(resid, var_bg, srcmask, good,
                             step_config.get('variance', {}))
    var_bg = factor * var_bg

    out = sci0 - correction
    bad = ~np.isfinite(out)
    out[bad] = 0
    model.dq[bad] |= np.uint32(JWST_DQ['DO_NOT_USE'])
    model.data = out.astype(np.float32)
    model.err = np.sqrt(var_bg + var_src + model.var_flat).astype(
        np.float32)
    model.var_rnoise = var_bg.astype(np.float32)
    model.var_poisson = var_src.astype(np.float32)
    model.sci_header['BKGLEVEL'] = (
        level, '[MJy/sr] mean background subtracted')
    model.primary['VARRSRC'] = (
        'background', 'VAR_RNOISE: read noise + sky, scaled to the sky')

    b2d = step_config.get('bkg2d', {})
    strp = step_config.get('striping', {})
    stamp = (f"n_iter={int(step_config.get('n_iterations', 2))}, "
             f"level={level:.5e}, var_factor={factor:.3f}, "
             f"subtract_2d={bool(step_config.get('subtract_2d', True))}, "
             f"bkg2d_box={int(b2d.get('box_size', 128))}, "
             f"bkg2d_order={b2d.get('fit_order', 'first')}, "
             f"per_amp={bool(strp.get('per_amp', False))}")
    updates = cfp.format(keyset=cfp.ROMANWFI, CFP_BKG=stamp)
    extra = [fits.ImageHDU(srcmask.astype('uint8'), name='SRCMASK')]
    if detect_config is not None:
        from campfire_pipeline.roman.steps.detect import detect
        catalog, cards = detect(model, detect_config)
        updates.update(cards)
        extra.append(catalog)
    return updates, extra, level, factor


def bkg_step(exposure_file, field, step_config, overwrite=False, status=None,
             components_out=None, detect_config=None):
    """Run the background step on one canonical exposure. With
    *detect_config* (``[romanwfi.detect]``), detect the sources on the result
    and store them in the same write (``detect.py``)."""
    from campfire_pipeline.roman.exposure import Model

    rootname = os.path.basename(exposure_file).removesuffix('.fits')
    if cfp.should_skip(exposure_file, 'CFP_BKG', rootname,
                       'bkg', status, overwrite, keyset=cfp.ROMANWFI):
        return

    log(f"Running bkg on {rootname}")
    with Model(exposure_file) as model:
        updates, extra, level, factor = bkg_model(
            model, step_config, components_out=components_out,
            detect_config=detect_config)
        atomic_save(model, exposure_file, header_updates=updates,
                    extra_hdus=extra)
    if detect_config is not None:
        from campfire_pipeline.roman import sources
        sources.sync(field, exposure_file)
    log(f"bkg done (level={level:.5e}, var_factor={factor:.2f}): "
            f"{rootname}")

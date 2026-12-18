"""bkg: per-exposure background of a MIRI exposure, after ``superbg``.

Per-exposure step: the shared chain (``imaging/bkg_chain.run_chain``, the loop
NIRCam's ``bkg`` runs) with MIRI's regions and readout terms. With the
detector pattern gone, what is left in an exposure and differs from the next
is:

* its level, one per region: the imager field and the Lyot field are
  separate apertures and do not share one (the chain's pedestal);
* the smooth 2-D background (``subtract_2d``, a mesh of ``bkg2d.box_size``
  pixels): sky gradients and what cosmic-ray showers leave behind. The mesh
  values are median-filtered over ``bkg2d.filter_size`` cells before they are
  interpolated;
* a level per column and per row (``miri/readout.py``).

The published recipe (SMILES) does these once, in this order, on a
source-masked frame; the chain iterates them with one mask, rebuilt on the
flattened frame. ``bkg2d.fit_order = "first"`` keeps that order: the smooth
model is fit before the row and column medians, so extended flux a row median
would spread along the row is claimed by the model that can follow it.

Pixels outside the two regions are left as they are. The three variance
arrays and ``ERR`` are rescaled by one factor so that their total matches the
measured sky scatter (the pipeline's error model runs 16% low at F2100W and
37% low at F2550W on SMILES). A MIRI exposure is background-limited, its read
noise a small part of the total, so the factor is measured against the total.
``VAR_RNOISE`` is then set to that measured total, as NIRCam's step does: the
drizzle's ``ivm`` weights read ``VAR_RNOISE`` alone, and the read noise's share
of the total varies about 3x between MIRI readouts (A2744 F770W: sky rms 12-35x
sqrt(VAR_RNOISE) by visit), which mis-weighted visits against each other and
let the mosaic background over-mask the visits it underweighted the noise of.
Pixels under the exposure's user mask (``CFMASK``) are left out of every fit,
as in ``superbg``. Writes ``SRCMASK`` and stamps ``CFP_BKG``.

The step can be undone (:func:`undo`), as ``superbg`` can: it keeps the image
it subtracted (``BKGCORR``), the pixels it newly flagged (``BKGDQ``) and its
variance factor (``BKGVARF``). ``superbg`` reads an exposure back to the frame
it first saw, so it can rebuild a visit's templates (and this step then run
again) without remaking the exposure from its uncal file.
"""

import os
from datetime import datetime

import numpy as np
from astropy.io import fits

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import atomic_save, log
from campfire_pipeline.imaging import bkg_chain
from campfire_pipeline.miri import constants, masks, readout


def reduce_frame(sci, err, dq, var_total, filt, subarray, step_config,
                 components_out=None):
    """Run the chain on one frame's arrays.

    Returns ``(correction, srcmask, good, var_factor, level)``: the image to
    subtract (0 outside the fitted regions), the final source mask, the
    fit-eligible pixels, the factor that brings ``var_total`` (the sum of the
    variance arrays) to the measured sky variance, and the mean level removed.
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
            f"[miri.bkg.bkg2d].fit_order={b2d_order!r} not in "
            f"('first', 'last')")

    extra = {}
    if subtract_2d:
        filter_size = b2d_cfg.get('filter_size', 3)
        extra = dict(
            bg_box_size=int(b2d_cfg.get('box_size', 32)),
            bg_filter_size=(tuple(filter_size)
                            if isinstance(filter_size, list) else filter_size),
            bg_sigma=b2d_cfg.get('sigma', 3.0),
            bg_exclude_percentile=b2d_cfg.get('exclude_percentile', 90),
            bg_reject=bool(b2d_cfg.get('reject', False)),
        )
    sb, f = masks.mask_builder(filt, mask_cfg, extra=extra)

    regs = constants.regions(sci.shape, subarray)
    region = constants.region_mask(sci.shape, subarray)
    good = masks.good_pixels(sci, dq, region)
    dq_fit = ~good
    seed_dq = np.where(good, 0, 1).astype(np.uint32)
    frame = np.where(good, sci, 0.0)

    # Rows are measured over the first region (the imager field of a FULL
    # array) and applied to the whole row.
    row_cols = regs[0][1]

    def _pedestal(image, mask):
        return bkg_chain.region_pedestal(
            image, mask, regs, sigma=ped_cfg.get('sigma', 3.0),
            maxiters=int(ped_cfg.get('maxiters', 3)))[0]

    def _striping(meas, fitmask, det_struct):
        return readout.striping(
            meas, fitmask, row_cols=row_cols,
            row_smooth=int(strp_cfg.get('row_smooth', 1)),
            columns=bool(strp_cfg.get('columns', True)),
            rows=bool(strp_cfg.get('rows', True)), regions=regs,
            row_window=int(strp_cfg.get('row_window', 0)),
            column_window=int(strp_cfg.get('column_window', 0)),
            window_shrink=float(strp_cfg.get('window_shrink', 64)))

    chain = bkg_chain.run_chain(
        frame, err, seed_dq, dq_fit, sb=sb, sb_det=None,
        n_iter=int(cfg.get('n_iterations', 3)),
        remask=bool(strp_cfg.get('remask_each_iter', True)),
        pedestal_fn=_pedestal, striping_fn=_striping,
        subtract_2d=subtract_2d, b2d_order=b2d_order,
        b2d_extra_dilate=(float(b2d_cfg.get('extra_dilate', 20.0)) * f
                          if subtract_2d else 0.0),
        components_out=components_out)

    correction = np.where(region, chain['correction'], 0.0)
    srcmask = chain['srcmask']
    sky = good & ~srcmask
    var_cfg = cfg.get('variance', {})
    factor = 1.0
    if bool(var_cfg.get('rescale', True)) and sky.any():
        factor = bkg_chain.variance_rescale(
            np.where(good, chain['resid'], 0.0),
            np.where(good, var_total, 0.0), srcmask | ~good,
            int(var_cfg.get('block_size', 7)))
        if not np.isfinite(factor) or factor <= 0:
            factor = 1.0
    level = float(np.mean(correction[sky])) if sky.any() else 0.0
    return correction, srcmask, good, factor, level


def reversible(header, extnames):
    """Whether :func:`undo` can return this exposure to its frame before the
    step: the step has not run on it, or it kept what it did.

    What the step did is on the frame while ``BKGVARF`` is in the header,
    whatever the stamps say (``reset --from superbg`` clears ``CFP_BKG`` and
    leaves the data); a writer that puts the frame back before the step
    removes it."""
    return ('BKGVARF' in header and 'BKGCORR' in extnames) or (
        'CFP_BKG' not in header)


def undo(hdul):
    """The arrays of an exposure as they were before this step, from an open
    HDU list: ``(sci, err, dq, var)``, ``var`` a dict of the three variance
    arrays. Returns None when the step has not run on it. The frame comes
    back to float32 rounding (``BKGCORR`` is what was subtracted, and the input
    itself where the result was not finite)."""
    if 'BKGVARF' not in hdul[0].header:
        if 'CFP_BKG' in hdul[0].header:
            raise ValueError(
                f"bkg ran on {hdul.filename()} without keeping BKGCORR; it "
                f"can only be remade from its uncal file")
        return None
    if 'BKGCORR' not in hdul:
        raise ValueError(
            f"bkg ran on {hdul.filename()} without keeping BKGCORR; it can only "
            f"be remade from its uncal file")
    from jwst.datamodels import dqflags
    dnu = np.uint32(dqflags.pixel['DO_NOT_USE'])
    factor = float(hdul[0].header['BKGVARF'])
    flagged = hdul['BKGDQ'].data > 0
    sci = (hdul['SCI'].data.astype(np.float32)
           + hdul['BKGCORR'].data.astype(np.float32))
    dq = hdul['DQ'].data.astype(np.uint32)
    dq = np.where(flagged, dq & ~dnu, dq)
    err = (hdul['ERR'].data / np.sqrt(factor)).astype(np.float32)

    def unscale(name):
        a = hdul[name].data.astype(np.float32)
        return np.where(np.isinf(a), 0.0, a / factor).astype(np.float32)
    poisson, flat = unscale('VAR_POISSON'), unscale('VAR_FLAT')
    # VAR_RNOISE carries factor x (the sum of the three)
    rnoise = unscale('VAR_RNOISE') - poisson - flat
    return sci, err, dq, dict(VAR_RNOISE=rnoise, VAR_POISSON=poisson,
                              VAR_FLAT=flat)


def variance_before(hdul):
    """The total variance (``VAR_RNOISE + VAR_POISSON + VAR_FLAT``) of an
    open exposure before this step: the step's ``VAR_RNOISE`` is that total
    times its factor."""
    if 'BKGVARF' not in hdul[0].header:
        return sum(hdul[k].data.astype(np.float32)
                   for k in ('VAR_RNOISE', 'VAR_POISSON', 'VAR_FLAT'))
    v = hdul['VAR_RNOISE'].data.astype(np.float32)
    return np.where(np.isinf(v), 0.0, v / float(hdul[0].header['BKGVARF'])
                    ).astype(np.float32)


def bkg_step(exposure_file, field, step_config, overwrite=False, status=None,
             components_out=None):
    """Run the background step on one canonical exposure."""
    rootname = os.path.basename(exposure_file).removesuffix('.fits')
    if cfp.should_skip(exposure_file, 'CFP_BKG', rootname,
                       'bkg', status, overwrite):
        return

    log(f"Running bkg on {rootname}")
    from jwst.datamodels import ImageModel, dqflags

    with ImageModel(exposure_file) as model:
        sci0 = model.data.copy()
        filt = str(model.meta.instrument.filter).lower()
        subarray = model.meta.subarray.name
        var_total = model.var_rnoise + model.var_poisson + model.var_flat
        # the user mask (CFMASK) is left out of the fit, not written to DQ
        fit_dq = masks.with_user_mask(exposure_file, model.dq)
        correction, srcmask, good, factor, level = reduce_frame(
            sci0, model.err, fit_dq, var_total, filt, subarray,
            step_config, components_out=components_out)

        out = sci0 - correction
        bad = ~np.isfinite(out)
        out[bad] = 0
        dnu = dqflags.pixel['DO_NOT_USE']
        # only the pixels this step newly flags, so undo() clears exactly those
        newly = bad & ((model.dq & dnu) == 0)
        model.dq[bad] = np.bitwise_or(model.dq[bad], dnu)
        model.data = out.astype(sci0.dtype)
        model.meta.background.level = level
        model.meta.background.subtracted = True
        model.meta.background.method = 'local'

        # VAR_RNOISE carries the measured total, as NIRCam's does: the drizzle's
        # ivm weights read VAR_RNOISE alone, and MIRI's read noise is a small
        # part of the total whose share varies ~3x between readouts.
        rnoise_total = factor * var_total
        for name in ('var_rnoise', 'var_poisson', 'var_flat'):
            arr = rnoise_total if name == 'var_rnoise' else factor * getattr(model, name)
            arr[arr == 0] = np.inf
            setattr(model, name, arr)
        model.err = np.sqrt(factor) * model.err

        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        model.add_history_entry(
            f'MIRI bkg (pedestal + rows/columns + 2-D + variance) {now}')
        b2d = step_config.get('bkg2d', {})
        strp = step_config.get('striping', {})
        stamp = (f"n_iter={int(step_config.get('n_iterations', 3))}, "
                 f"level={level:.5e}, var_factor={factor:.3f}, "
                 f"subtract_2d={bool(step_config.get('subtract_2d', True))}, "
                 f"bkg2d_box={int(b2d.get('box_size', 32))}, "
                 f"bkg2d_order={b2d.get('fit_order', 'first')}, "
                 f"row_smooth={int(strp.get('row_smooth', 1))}, "
                 f"row_window={int(strp.get('row_window', 0))}, "
                 f"column_window={int(strp.get('column_window', 0))}, "
                 f"window_shrink={float(strp.get('window_shrink', 64)):g}")
        updates = cfp.format(keyset=cfp.MIRI, CFP_BKG=stamp)
        updates['BKGVARF'] = (float(factor),
                              'campfire: bkg variance factor (see BKGCORR)')
        atomic_save(
            model, exposure_file, header_updates=updates,
            extra_hdus=[fits.ImageHDU(srcmask.astype('uint8'),
                                      name='SRCMASK'),
                        # where the result was not finite (written 0), the
                        # input itself, so undo() gives it back exactly
                        fits.ImageHDU(np.where(bad, sci0, correction)
                                      .astype(np.float32), name='BKGCORR'),
                        fits.ImageHDU(newly.astype('uint8'), name='BKGDQ')])
        log(f"bkg done (level={level:.5e}, var_factor={factor:.2f}): "
            f"{rootname}")

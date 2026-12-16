"""bkg: background and variance of one HST detector file.

Per-exposure step, after the cosmic-ray flags are in: the shared chain
(``imaging/bkg_chain.run_chain``, the loop NIRCam's ``bkg`` runs;
``nircam/steps/bkg.py`` gives the reasons for each stage)::

    for _ in range(n_iterations):
        mask    = source mask, on the residual
        detrend = fit-only coarse 2-D structure model (zero median)
        ped     = level of each amplifier on (residual - detrend)
        b2d     = applied smooth 2-D background (subtract_2d)
        residual -= ped + b2d                        # detrend not subtracted

and the result is subtracted from ``SCI``. A light pattern that belongs to
one exposure (scattered earthlight on a WFC3/IR detector, a gradient across
an ACS chip) is removed here, where it is still one exposure's.

What is HST's own:

* **No readout pattern terms.** calacs removes bias striping and calwf3 uses
  the reference pixels, so the chain runs without the 1/f terms.
* **Amplifiers.** A full-frame ACS/WFC chip is read through two amplifiers,
  one per half of its 4096 columns, and calacs leaves an offset of a few
  tenths of a DN between them (ACS Data Handbook 4.2): one level each
  (``pedestal.scope = "per_amp"``). WFC3/IR is one region.
* **Pixel scale.** The lengths of the mask and the fits are written in
  pixels of 30 mas, as in ``[nircam.bkg]``, and multiplied by
  ``pixel_scale_factor`` = 30 mas / (the detector's pixel).

Variance. ``VAR_RNOISE`` is the variance of a blank-sky pixel, which the
drizzle weights by and the outlier test counts in. ``calibrate`` wrote it
from ``ERR``; here it is fitted to the measured scatter of the unmasked
residual (``bkg_chain.variance_model``: a line in the stated variance where
that varies over the detector, as with a WFC3/IR ramp, and the sigma-clipped
pixel variance where it is one number, as on a CCD). ``ERR`` is rebuilt.

Writes the subtracted ``SCI``; ``BKGLEVEL`` in its header, the mean level
removed over blank pixels (MJy/sr, summed over runs, so the cosmic-ray step
can put the sky back into its copies); ``SRCMASK``; and stamps ``CFP_BKG``.
"""

import os

import numpy as np
from astropy.io import fits

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import atomic_save, log
from campfire_pipeline.hst.native import BKG_KEY
from campfire_pipeline.imaging import bkg_chain
from campfire_pipeline.imaging.bkgsub import SubtractBackground


def amplifier_regions(shape, primary, instrument):
    """``(row slice, column slice)`` of each amplifier's part of a detector:
    the two halves of a full-frame ACS/WFC chip (``CCDAMP = 'ABCD'``), else
    the whole."""
    ny, nx = shape
    amps = str(primary.get('CCDAMP', '')).strip().upper()
    if instrument == 'acswfc' and len(amps) == 4:
        return [(slice(0, ny), slice(0, nx // 2)),
                (slice(0, ny), slice(nx // 2, nx))]
    return [(slice(0, ny), slice(0, nx))]


def _fitters(cfg):
    """The source-mask and applied-fit object, the detrend fitter, and the
    fit sizes in this detector's pixels."""
    f = float(cfg['pixel_scale_factor'])
    mask = bkg_chain.scale_mask_config(dict(cfg['mask']), f)
    subtract_2d = bool(cfg['subtract_2d'])
    b2d = cfg['bkg2d']
    b2d_box = max(1, int(round(b2d['box_size'] * f)))
    if subtract_2d:
        mask.update(
            bg_box_size=b2d_box, bg_filter_size=b2d['filter_size'],
            bg_sigma=b2d['sigma'],
            bg_exclude_percentile=b2d['exclude_percentile'],
            bg_reject=False)
    det = cfg['detrend']
    sb_det, det_box = None, 0
    if bool(det['enabled']):
        det_box = max(1, int(round(det['box_size'] * f)))
        sb_det = SubtractBackground(
            bg_box_size=det_box, bg_filter_size=det['filter_size'],
            bg_sigma=det['sigma'],
            bg_exclude_percentile=det['exclude_percentile'], bg_reject=False)
    return SubtractBackground.from_config(mask), sb_det, {
        'subtract_2d': subtract_2d, 'b2d_box': b2d_box, 'det_box': det_box,
        'b2d_dilate': float(b2d['extra_dilate']) * f}


def reduce_frame(sci, err, dq, regions, cfg, components_out=None):
    """Run the chain on one detector's arrays. Returns a dict: ``correction``
    (what to subtract), ``srcmask``, ``good``, ``resid`` (the conditioned
    residual, for the variance), ``level`` and the fit sizes."""
    good = (np.isfinite(sci) & np.isfinite(err) & (err > 0)
            & ((dq & np.uint32(1)) == 0))
    if good.sum() < 100:
        raise ValueError(f'too few usable pixels ({int(good.sum())})')
    sb, sb_det, sizes = _fitters(cfg)
    ped = cfg['pedestal']
    if ped['scope'] not in ('per_amp', 'frame'):
        raise ValueError(f"bkg.pedestal.scope={ped['scope']!r} is not "
                         f"'per_amp' or 'frame'")
    if ped['scope'] == 'frame':
        regions = [(slice(0, sci.shape[0]), slice(0, sci.shape[1]))]
    def _pedestal(image, mask):
        return bkg_chain.region_pedestal(
            image, mask, regions, sigma=float(ped['sigma']),
            maxiters=int(ped['maxiters']))[0]

    chain = bkg_chain.run_chain(
        np.where(good, sci, 0.0), err, (~good).astype(np.uint32), ~good,
        sb=sb, sb_det=sb_det, n_iter=int(cfg['n_iterations']), remask=True,
        pedestal_fn=_pedestal, striping_fn=None,
        subtract_2d=sizes['subtract_2d'], b2d_order='last',
        b2d_extra_dilate=sizes['b2d_dilate'], components_out=components_out)
    correction, srcmask = chain['correction'], chain['srcmask']
    blank = good & ~srcmask & np.isfinite(correction)
    return {'correction': correction, 'srcmask': srcmask, 'good': good,
            'resid': chain['resid'] - chain['det_struct'],
            'level': float(np.mean(correction[blank])) if blank.any() else 0.0,
            'scope': ped['scope'], **sizes}


def bkg_model(model, cfg, components_out=None):
    """The step on an open exposure (``hst.exposure.Model``), in memory.
    Returns ``(header updates, extra extensions, result)`` for the caller to
    write with it."""
    instrument = str(model.primary['CFINSTR']).strip().lower()
    sci0 = np.asarray(model.data, dtype=np.float64)
    res = reduce_frame(
        sci0, model.err, model.dq,
        amplifier_regions(sci0.shape, model.primary, instrument), cfg,
        components_out=components_out)
    a, b, groups = bkg_chain.variance_model(
        res['resid'], model.var_rnoise, res['srcmask'] | ~res['good'])

    out = sci0 - res['correction']
    bad = ~np.isfinite(out)
    out[bad] = 0
    model.dq[bad] |= np.uint32(1)
    model.data = out.astype(np.float32)
    # a pixel with no stated variance keeps none: it is given no weight
    stated = np.asarray(model.var_rnoise, dtype=np.float64)
    var_bg = np.where(stated > 0, a * stated + b, stated)
    model.var_rnoise = var_bg.astype(np.float32)
    model.err = np.sqrt(var_bg + np.asarray(model.var_poisson, np.float64)
                        ).astype(np.float32)
    total = float(model.sci_header.get(BKG_KEY, 0.0)) + res['level']
    model.sci_header[BKG_KEY] = (total, '[MJy/sr] mean background subtracted')
    res.update(total_level=total, var_a=a, var_b=b, var_groups=groups)

    stamp = (f"n_iter={int(cfg['n_iterations'])}, level={total:.5e}, "
             f"ped_scope={res['scope']}, var_factor={a:.3f}, "
             f"var_add={b:.4e}, "
             f"detrend={'box%d' % res['det_box'] if res['det_box'] else 'off'}"
             f", subtract_2d={res['subtract_2d']}")
    if res['subtract_2d']:
        stamp += (f", bkg2d_box={res['b2d_box']}, "
                  f"bkg2d_dilate={res['b2d_dilate']:.0f}")
    extra = [fits.ImageHDU(res['srcmask'].astype('uint8'), name='SRCMASK')]
    return cfp.format(keyset=cfp.HST, CFP_BKG=stamp), extra, res


def bkg_step(exposure_file, field=None, step_config=None, overwrite=False,
             status=None, components_out=None):
    """Run the background step on one canonical detector file."""
    from campfire_pipeline.hst.exposure import Model

    rootname = os.path.basename(exposure_file).removesuffix('.fits')
    if cfp.should_skip(exposure_file, 'CFP_BKG', rootname, 'bkg', status,
                       overwrite, keyset=cfp.HST):
        return None
    log(f"Running bkg on {rootname}")
    with Model(exposure_file) as model:
        before = np.array(model.data, dtype=np.float32)
        updates, extra, res = bkg_model(model, step_config,
                                        components_out=components_out)
        after = np.array(model.data, dtype=np.float32)
        atomic_save(model, exposure_file, header_updates=updates,
                    extra_hdus=extra)
    log(f"bkg done (level={res['level']:.5e}, "
        f"var_factor={res['var_a']:.2f}, var_add={res['var_b']:.3e}): "
        f"{rootname}")
    if step_config.get('plot', True):
        try:
            from campfire_pipeline.imaging.plots import plot_two
            pdf = os.path.join(os.path.dirname(exposure_file),
                               f'{rootname}_bkg.pdf')
            plot_two(before - np.float32(res['level']), after,
                     title1=f'{rootname}: before (level removed)',
                     title2='after bkg', save_file=pdf, scaling=1)
        except Exception as e:  # plotting must never fail the step
            log(f"bkg plot failed for {rootname}: {e}")
    return res

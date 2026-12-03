"""Super-background numerics for MIRI imaging: no file I/O, no datamodels.

A MIRI exposure carries a detector-fixed additive pattern (dark and reset
residuals, flat-field error times the thermal background) that is far above
the sky noise at long wavelengths and that the calibration references do not
remove. Every published MIRI survey reduction removes it with a
"super-background": the median of the program's own exposures in a filter,
with sources masked, which the dithers and pointings turn into an image of the
detector alone (Alberts et al. 2024 for SMILES, section 4, is the recipe
followed here).

For the exposure being corrected:

1. each donor is masked (sources, bad pixels) and set to zero median;
2. the template is the median of the donors, leaving the exposure itself out
   so its own sources cannot subtract themselves. Donors are the other
   exposures of its *epoch* (:func:`epoch_labels`): the pattern drifts over
   weeks, so exposures taken a month apart do not share one. An epoch with
   fewer than ``min_pool`` exposures borrows every exposure of the filter;
3. optionally a *two-scale* term is added (:func:`two_scale_term`): the fine
   structure of the exposure's own visit. At F2100W and F2550W the pattern
   already differs between visits hours apart (measured on SMILES: an
   all-visits template leaves 1.7-2.4x the ideal pixel noise, the visit's own
   three other dithers 1.0x), but a template of three dithers alone subtracts
   extended sources. Taking only scales below ``highpass`` pixels from the
   visit and everything larger from the epoch keeps the noise gain at under
   3% flux loss for a 2.5" source.

The template is additive: it is subtracted as is, and the exposure's own level
is left for the ``bkg`` step's pedestal.

:func:`warm_pixels` flags pixels that stand out of the template: they are
warm in every exposure, so no outlier rejection across dithers can see them.
"""

import numpy as np
from scipy import ndimage as ndi

from campfire_pipeline.miri._quiet import quiet as _quiet


def robust_rms(x):
    """1.4826 x MAD of the finite values of ``x`` (NaN when there are none)."""
    x = x[np.isfinite(x)]
    if x.size == 0:
        return np.nan
    return float(1.4826 * np.median(np.abs(x - np.median(x))))


def _nanmedian(a):
    with _quiet():
        return np.nanmedian(a, axis=0)


def epoch_labels(mjd, gap_days):
    """Group exposures into epochs: a new one starts after a gap in time.

    Returns an integer label per exposure, in the order given (the exposures
    need not be sorted).
    """
    mjd = np.asarray(mjd, float)
    order = np.argsort(mjd, kind='stable')
    step = np.concatenate([[0], np.cumsum(np.diff(mjd[order]) > gap_days)])
    out = np.empty(len(mjd), int)
    out[order] = step
    return out


def zero_median_stack(sci, usable):
    """``sci`` with unusable pixels set to NaN and each frame's median removed.

    ``usable`` is True on background pixels (good, unmasked, inside a region
    that is fitted). Returns ``(stack, levels)``; a frame with no usable pixel
    is all NaN with level 0.
    """
    z = np.where(usable, sci, np.nan).astype(np.float32)
    levels = np.zeros(len(z), np.float32)
    for i in range(len(z)):
        if usable[i].any():
            levels[i] = np.nanmedian(z[i])
            z[i] -= levels[i]
    return z, levels


def donor_pools(epoch, min_pool):
    """For each exposure, the indices of its donors (itself included).

    The pool is the exposure's epoch; an epoch smaller than ``min_pool``
    borrows every exposure. Returns ``(pools, small)`` where ``small[i]`` says
    the exposure's own epoch was too small.
    """
    epoch = np.asarray(epoch)
    everyone = np.arange(len(epoch))
    pools, small = [], np.zeros(len(epoch), bool)
    for i in everyone:
        pool = np.where(epoch == epoch[i])[0]
        if len(pool) < min_pool:
            small[i] = True
            pool = everyone
        pools.append(pool)
    return pools, small


def leave_one_out_templates(z, pools):
    """Median of each exposure's donors, the exposure itself left out.

    ``z`` is the zero-median masked stack. Returns an ``(n, ny, nx)`` float32
    array, NaN where no donor has a usable pixel.
    """
    out = np.full(z.shape, np.nan, np.float32)
    cache = {}
    for i, pool in enumerate(pools):
        donors = pool[pool != i]
        if len(donors) == 0:
            continue
        key = donors.tobytes()
        if key not in cache:
            cache[key] = _nanmedian(z[donors])
        out[i] = cache[key]
    return out


def stack_template(z, members):
    """Median of ``members`` with none left out: the template kept on disk as
    the record of an epoch, and what :func:`warm_pixels` is run on."""
    return _nanmedian(z[np.asarray(members)])


def remove_row_column_medians(img, use, col_rows=None):
    """``img`` minus its masked column medians, then its masked row medians.

    Used only to condition a residual before it is averaged (the readout
    offsets differ per exposure and would otherwise enter the average as
    noise). ``use`` marks the pixels the medians are taken over; rows and
    columns with none are left alone.
    """
    r = np.where(use, img, np.nan)
    with _quiet():
        cm = np.nan_to_num(np.nanmedian(r, axis=0))
        r = r - cm[None, :]
        rm = np.nan_to_num(np.nanmedian(r, axis=1))
    return img - cm[None, :] - rm[:, None]


def clipped_mean(a, sigma, k=3.0):
    """Mean over axis 0 of the values within ``k * sigma`` of the median."""
    med = _nanmedian(a)
    w = np.isfinite(a) & (np.abs(a - med) < k * sigma)
    cnt = w.sum(axis=0)
    with _quiet():
        return np.where(w, a, 0).sum(axis=0) / np.where(cnt > 0, cnt, np.nan)


def highpass(img, size):
    """``img`` minus a box median of ``size`` pixels; NaN stays NaN."""
    f = np.isfinite(img)
    w = ndi.uniform_filter(f.astype(np.float32), size)
    lo = ndi.uniform_filter(np.where(f, img, 0.0), size) / np.maximum(w, 1e-3)
    lo = ndi.median_filter(np.where(f, img, lo), size)
    return img - lo


def two_scale_term(resid, usable, siblings, size):
    """The fine-scale pattern of a visit, from an exposure's siblings.

    ``resid`` is the stack after the epoch template is subtracted, ``usable``
    the background pixels, ``siblings`` the indices of the other exposures of
    the visit. Each sibling has its row and column medians removed, the
    siblings are averaged with clipping, and scales above ``size`` pixels are
    removed. Returns a float32 image, 0 where no sibling has a usable pixel
    (there the epoch template stands alone).
    """
    siblings = np.asarray(siblings)
    if len(siblings) == 0:
        return np.zeros(resid.shape[1:], np.float32)
    cond = np.empty((len(siblings),) + resid.shape[1:], np.float32)
    for k, j in enumerate(siblings):
        c = remove_row_column_medians(np.nan_to_num(resid[j]), usable[j])
        cond[k] = np.where(usable[j], c, np.nan)
    sigma = np.nanmedian([robust_rms(c) for c in cond])
    if not np.isfinite(sigma) or sigma == 0:
        return np.zeros(resid.shape[1:], np.float32)
    mean = clipped_mean(cond, sigma)
    return np.nan_to_num(highpass(mean, size)).astype(np.float32)


def warm_pixels(template, region, nsigma, size=5):
    """Pixels of ``region`` that stand out of a stack template.

    The template minus its ``size``-pixel median filter isolates single
    pixels; those beyond ``nsigma`` times the robust scatter (either sign) are
    warm (or dead) in every exposure of the stack. Returns a bool image.
    """
    ok = region & np.isfinite(template)
    if not ok.any():
        return np.zeros(template.shape, bool)
    hp = template - ndi.median_filter(np.nan_to_num(template), size)
    sig = robust_rms(hp[ok])
    if not np.isfinite(sig) or sig == 0:
        return np.zeros(template.shape, bool)
    return ok & (np.abs(hp) > nsigma * sig)


def build_templates(sci, usable, mjd, visit, *, gap_days=10.0, min_pool=12,
                    two_scale=False, highpass_size=25):
    """Per-exposure super-background templates for one filter.

    ``sci`` is the ``(n, ny, nx)`` stack, ``usable`` the background pixels of
    each frame (good, source-masked, inside the fitted regions), ``mjd`` and
    ``visit`` one value per exposure. ``two_scale`` adds the visit term for
    every exposure; an exposure whose epoch is smaller than ``min_pool`` gets
    it regardless, since its borrowed template is from another epoch.

    Returns a dict: ``template`` (float32 stack, 0 where there is none),
    ``cover`` (True where the epoch template is defined), ``epoch`` (labels),
    ``small`` (exposure borrowed donors), ``two_scale`` (the visit term was
    added), ``n_donors``, and ``levels`` (the median removed from each frame).
    """
    visit = np.asarray(visit)
    z, levels = zero_median_stack(sci, usable)
    epoch = epoch_labels(mjd, gap_days)
    pools, small = donor_pools(epoch, min_pool)
    base = leave_one_out_templates(z, pools)
    cover = np.isfinite(base)
    template = np.nan_to_num(base)
    used_two = np.zeros(len(z), bool)
    if two_scale or small.any():
        resid = z - template                       # NaN off the usable pixels
        ok = usable & cover
        for i in range(len(z)):
            if not (two_scale or small[i]):
                continue
            sib = np.array([j for j in np.where(visit == visit[i])[0]
                            if j != i], int)
            if len(sib) == 0:
                continue
            template[i] += two_scale_term(resid, ok, sib, highpass_size)
            used_two[i] = True
    return {
        'template': template.astype(np.float32),
        'cover': cover,
        'epoch': epoch,
        'small': small,
        'two_scale': used_two,
        'n_donors': np.array([len(p) - 1 for p in pools]),
        'levels': levels,
    }

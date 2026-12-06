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
   so its own sources cannot subtract themselves. Donors are the exposures
   nearest in time to its visit (:func:`visit_pools`), because the pattern
   changes over days: on PRIMER-COSMOS (F770W, F1800W) two visits up to about
   6 days apart differ no more than two taken the same day, visits 6-10 days
   apart can differ ten times more beside the imager's notch, and visits
   months apart differ 10-30 times more over the whole detector, whatever
   their background levels. A visit with fewer than ``min_pool`` exposures
   inside the limits takes the nearest ``min_pool`` regardless, and nothing
   else is done for it: on the two isolated visits of SMILES, adding the
   two-scale term below to make up for the distant donors left the mosaic
   3-8% noisier there in every filter tested (F560W to F1800W);
3. optionally a *two-scale* term is added (:func:`two_scale_term`): the fine
   structure of the exposure's own visit. At F2100W and F2550W the pattern
   already differs between visits hours apart (measured on SMILES: an
   all-visits template leaves 1.7-2.4x the ideal pixel noise, the visit's own
   three other dithers 1.0x), but a template of three dithers alone subtracts
   extended sources. Taking only scales below ``highpass`` pixels from the
   visit and everything larger from the pool keeps the noise gain at under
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


def visit_pools(mjd, visit, levels, *, max_days=5.0, level_tolerance=None,
                max_pool=48, min_pool=12, auxiliary=None):
    """The donor pool of each visit: the exposures nearest to it in time.

    One pool per visit, so the exposures of a visit share their donors (each
    leaves only itself out). A visit's own exposures always belong to its
    pool. The others are the exposures within ``max_days`` of the visit's mean
    time whose level is within ``level_tolerance`` (a fraction) of the visit's
    median level, nearest first, up to ``max_pool`` in all. ``level_tolerance``
    of None, or a visit whose level is not positive or not known (NaN),
    applies no level limit; an exposure of unknown level passes it. It is off
    by default: within a field the level adds nothing once time is limited,
    and at F560W, where the level varies most (35% across SMILES), a 10%
    tolerance emptied the pool of a visit that had enough exposures in time.

    A pool that comes out smaller than ``min_pool`` is filled with the nearest
    exposures in time whatever their distance or level, and marked short.
    Exposures flagged in ``auxiliary`` (another field's, see
    ``miri/field.py``) never fill it: they are used inside the limits only.
    On SMILES, PRIMER-COSMOS exposures 22-25 days from a visit made a worse
    F1800W template (5-16% more noise in the mosaic) than the field's own
    27-45 days away.

    Returns ``(pools, short)``: ``pools`` maps each visit to the sorted
    indices of its pool, ``short`` maps it to whether the limits were broken.
    """
    mjd = np.asarray(mjd, float)
    visit = np.asarray(visit)
    levels = np.asarray(levels, float)
    aux = (np.zeros(len(mjd), bool) if auxiliary is None
           else np.asarray(auxiliary, bool))
    pools, short = {}, {}
    for v in dict.fromkeys(visit.tolist()):
        own = visit == v
        dt = np.abs(mjd - mjd[own].mean())
        near = dt <= max_days
        lev = np.nanmedian(levels[own]) if np.isfinite(levels[own]).any() \
            else np.nan
        if level_tolerance is not None and lev > 0:
            near &= ~(np.abs(levels - lev) > level_tolerance * lev)
        # own exposures first, then the others by distance in time
        order = np.lexsort((dt, ~own))
        n_own = int(own.sum())
        take = [i for i in order[n_own:] if near[i]]
        pool = list(order[:n_own]) + take[:max(0, max_pool - n_own)]
        # short even when the filter has no more exposures to give: that is
        # the field that needs auxiliary ones
        short[v] = len(pool) < min_pool
        if short[v]:
            have = set(pool)
            fill = [i for i in order if i not in have and not aux[i]]
            pool = pool + fill[:min_pool - len(pool)]
        pools[v] = np.sort(np.array(pool, int))
    return pools, short


def leave_one_out_templates(z, pools):
    """Median of each exposure's donors, the exposure itself left out.

    ``z`` is the zero-median masked stack, ``pools`` the pool of each exposure
    (indices, itself included or not). Returns an ``(n, ny, nx)`` float32
    array, NaN where no donor has a usable pixel.
    """
    out = np.full(z.shape, np.nan, np.float32)
    for i, pool in enumerate(pools):
        donors = pool[pool != i]
        if len(donors):
            out[i] = _nanmedian(z[donors])
    return out


def stack_template(z, members):
    """Median of ``members`` with none left out: the template kept on disk as
    the record of a visit's pool, and what :func:`warm_pixels` is run on."""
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

    ``resid`` is the stack after the pool template is subtracted, ``usable``
    the background pixels, ``siblings`` the indices of the other exposures of
    the visit. Each sibling has its row and column medians removed, the
    siblings are averaged with clipping, and scales above ``size`` pixels are
    removed. Returns a float32 image, 0 where no sibling has a usable pixel
    (there the pool template stands alone).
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


def build_templates(sci, usable, mjd, visit, *, max_days=5.0,
                    level_tolerance=None, max_pool=48, min_pool=12,
                    two_scale=False, highpass_size=25, levels=None,
                    auxiliary=None):
    """Per-exposure super-background templates for one filter.

    ``sci`` is the ``(n, ny, nx)`` stack, ``usable`` the background pixels of
    each frame (good, source-masked, inside the fitted regions), ``mjd`` and
    ``visit`` one value per exposure. Pools are chosen by :func:`visit_pools`
    on ``levels``, the background level of each exposure (NaN where unknown;
    None: no level limit at all). ``two_scale`` adds the visit term for every
    exposure. ``auxiliary`` flags the exposures that are not the field's own.

    Returns a dict: ``template`` (float32 stack, 0 where there is none),
    ``cover`` (True where the pool template is defined), ``pools`` (indices
    per visit), ``short`` (per exposure: the limits were broken to fill the
    pool), ``two_scale`` (the visit term was added), ``n_donors``,
    ``span_days`` (largest distance in time of a donor), ``level_span`` (the
    largest relative level difference of a donor; NaN without a positive
    level) and ``levels`` (the median removed from each frame).
    """
    visit = np.asarray(visit)
    mjd = np.asarray(mjd, float)
    z, removed = zero_median_stack(sci, usable)
    lev = (np.full(len(z), np.nan) if levels is None
           else np.asarray(levels, float))
    pools, short_v = visit_pools(mjd, visit, lev, max_days=max_days,
                                 level_tolerance=level_tolerance,
                                 max_pool=max_pool, min_pool=min_pool,
                                 auxiliary=auxiliary)
    per_exp = [pools[v] for v in visit.tolist()]
    small = np.array([short_v[v] for v in visit.tolist()])
    base = leave_one_out_templates(z, per_exp)
    cover = np.isfinite(base)
    template = np.nan_to_num(base)
    used_two = np.zeros(len(z), bool)
    if two_scale:
        resid = z - template                       # NaN off the usable pixels
        ok = usable & cover
        for i in range(len(z)):
            sib = np.array([j for j in np.where(visit == visit[i])[0]
                            if j != i], int)
            if len(sib) == 0:
                continue
            template[i] += two_scale_term(resid, ok, sib, highpass_size)
            used_two[i] = True
    span = np.zeros(len(z)); lspan = np.full(len(z), np.nan)
    for i, pool in enumerate(per_exp):
        donors = pool[pool != i]
        if len(donors):
            span[i] = np.abs(mjd[donors] - mjd[i]).max()
            if lev[i] > 0:
                lspan[i] = np.abs(lev[donors] - lev[i]).max() / lev[i]
    return {
        'template': template.astype(np.float32),
        'cover': cover,
        'pools': pools,
        'short': small,
        'two_scale': used_two,
        'n_donors': np.array([int((p != i).sum())
                              for i, p in enumerate(per_exp)]),
        'span_days': span,
        'level_span': lspan,
        'levels': removed,
    }

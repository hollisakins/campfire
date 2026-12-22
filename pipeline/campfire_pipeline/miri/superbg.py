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

4. *holes* are interpolated (:func:`fill_holes`). A hole is a pixel no donor
   covers, or one whose template would be noisier than the exposure it is
   subtracted from (:func:`template_noise`). Both come from dithers too small
   to move sources off a pixel: imaging taken alongside MRS spectroscopy
   (Abell 2744, program 7078, F560W: eight 6000 s exposures within 2.5")
   leaves half the imager masked in every exposure of the visit, covered only
   by the few shallow exposures a year away that fill its pool, and the
   median of those put twice the exposure's own pixel noise there, in the
   shape of the source masks. Interpolation carries the template's large
   scales across a hole and none of its pixel-to-pixel pattern, which nothing
   in such a field can supply: the pixel noise of a hole stays that of the
   exposure before subtraction.

5. with ``length_match``, a pool of mixed exposure lengths is corrected to
   each exposure's own (:func:`length_term`). The pattern depends on the
   length of the ramp as well as on time: in CEERS F2100W (program 1345),
   whose visits hold ramps of 20 and of 36 groups, the median of both is
   wrong for either, with opposite signs: concentric arcs over the imager and
   a step down the Lyot field that the source mask then took for a source in
   every 36-group exposure. Splitting the pool by length instead would halve
   the donors, and leave the pixels every same-length exposure masks without
   any.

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
    """``np.nanmedian(a, axis=0)``, by one sort along the axis.

    numpy's ``nanmedian`` over a short axis of many columns falls back to a
    Python loop per column (about 20 s for 48 frames of 1024 x 1032); sorting
    puts the NaNs last, so the median is read off at the middle of each
    column's finite values. Same values (the mean of the two middle ones for
    an even count; NaN where a column has none).
    """
    a = np.asarray(a)
    if not np.issubdtype(a.dtype, np.floating):
        a = a.astype(np.float64)
    s = np.sort(a, axis=0)
    n = np.isfinite(a).sum(axis=0)
    lo = np.take_along_axis(s, np.maximum((n - 1) // 2, 0)[None], axis=0)[0]
    hi = np.take_along_axis(s, np.maximum(n // 2, 0)[None], axis=0)[0]
    with _quiet():
        return np.where(n > 0, (lo + hi) / 2, np.nan).astype(a.dtype)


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


def frame_noise(z):
    """Pixel noise of each frame of a stack: the robust scatter of the
    differences of horizontal neighbors over root two, which large-scale
    structure does not enter. NaN for a frame with no pair of finite pixels."""
    return np.array([robust_rms(f[:, 1:] - f[:, :-1]) / np.sqrt(2.0)
                     for f in z])


def template_noise(z, pools, sigma):
    """Pixel noise of each leave-one-out template, per pixel.

    The median of ``n`` values of noise ``sigma_d`` has noise
    ``1.2533 sqrt(n) / sum(1 / sigma_d)`` (``1.2533 sigma / sqrt(n)`` when
    they are equal): a few shallow donors behind a pixel count for what they
    are worth. ``sigma`` is the noise of each frame (:func:`frame_noise`);
    donors of unknown noise are left out of the sum. Returns an
    ``(n, ny, nx)`` float32 array, inf where no donor has a usable pixel.
    """
    out = np.full(z.shape, np.inf, np.float32)
    for i, pool in enumerate(pools):
        out[i] = _template_noise_one(z, pool[pool != i], sigma)
    return out


def fill_holes(template, known, size, levels=4, min_weight=0.05):
    """``template`` with the pixels outside ``known`` interpolated.

    Each hole takes the Gaussian-weighted mean (sigma ``size`` pixels) of the
    known pixels around it. A pixel too deep inside a hole for that (weight
    of known pixels under ``min_weight``) takes the mean at twice the scale,
    up to ``levels`` doublings. Known pixels are returned untouched. Returns
    ``(filled template, defined)``: ``defined`` is True on known pixels and
    on the holes that were reached.
    """
    known = np.asarray(known, bool)
    out = np.where(known, template, 0.0).astype(np.float32)
    defined = known.copy()
    if known.all() or not known.any():
        return out, defined
    k = known.astype(np.float32)
    v = out.copy()
    for level in range(levels + 1):
        todo = ~defined
        if not todo.any():
            break
        s = float(size) * 2 ** level
        w = ndi.gaussian_filter(k, s, mode='constant')
        m = ndi.gaussian_filter(v, s, mode='constant')
        take = todo & (w >= min_weight)
        out[take] = m[take] / w[take]
        defined |= take
    return out, defined


def exposure_template(z, i, pool, *, sigma=None, hole_fill=0,
                      hole_noise=1.0, region=None):
    """The template of exposure ``i`` from ``pool`` as :func:`build_templates`
    makes it before the visit term: the median of its donors (``pool``
    without ``i``); with ``hole_fill`` on, the pixels with no donor, or (with
    ``hole_noise``) whose template is more than ``hole_noise`` times noisier
    than the exposure (``sigma``, from :func:`frame_noise`), are interpolated
    inside ``region``. Returns ``(template, cover, filled)``: the template is
    0 where there is none."""
    pool = np.asarray(pool)
    donors = pool[pool != i]
    base = (_nanmedian(z[donors]) if len(donors)
            else np.full(z.shape[1:], np.nan, np.float32))
    cover = np.isfinite(base)
    template = np.nan_to_num(base).astype(np.float32)
    filled = np.zeros(cover.shape, bool)
    if hole_fill:
        if hole_noise is not None and sigma is not None:
            lim = hole_noise * (sigma[i] if np.isfinite(sigma[i]) else np.inf)
            cover &= ~(_template_noise_one(z, donors, sigma) > lim)
        inside = (np.ones(cover.shape, bool) if region is None
                  else np.asarray(region, bool))
        t, defined = fill_holes(template, cover, hole_fill)
        filled = defined & ~cover & inside
        template = np.where(cover | filled, t, 0.0).astype(np.float32)
    return template, cover, filled


def mesh_smooth(img, cell, filter_size=3, min_fraction=0.5):
    """The smooth version of ``img`` (NaN where unknown) from a mesh of
    ``cell`` x ``cell`` pixel medians, as a 2D background is made: a cell
    with fewer than ``min_fraction`` finite pixels is empty; the mesh is
    median-filtered over ``filter_size`` cells (empty cells ignored), empty
    cells are filled from their neighbours, and the mesh is interpolated
    bilinearly between cell centres, held flat beyond the outermost centres
    (no extrapolation). All zeros when no cell is filled."""
    cell = int(cell)
    ny, nx = img.shape
    my, mx = -(-ny // cell), -(-nx // cell)
    pad = np.full((my * cell, mx * cell), np.nan, np.float32)
    pad[:ny, :nx] = img
    blocks = pad.reshape(my, cell, mx, cell).transpose(0, 2, 1, 3).reshape(
        my, mx, cell * cell)
    n = np.isfinite(blocks).sum(axis=2)
    with _quiet():
        mesh = np.nanmedian(blocks, axis=2)
    mesh[n < min_fraction * cell * cell] = np.nan
    if not np.isfinite(mesh).any():
        return np.zeros(img.shape, np.float32)
    if filter_size > 1:
        h = filter_size // 2
        p = np.pad(mesh, h, constant_values=np.nan)
        win = np.lib.stride_tricks.sliding_window_view(
            p, (filter_size, filter_size)).reshape(my, mx, -1)
        with _quiet():
            mesh = np.where(np.isfinite(mesh), np.nanmedian(win, axis=2), np.nan)
    while not np.isfinite(mesh).all():
        p = np.pad(mesh, 1, constant_values=np.nan)
        win = np.lib.stride_tricks.sliding_window_view(p, (3, 3)).reshape(
            my, mx, -1)
        with _quiet():
            near = np.nanmean(win, axis=2)
        mesh = np.where(np.isfinite(mesh), mesh, near)
    cy = np.clip((np.arange(ny) + 0.5) / cell - 0.5, 0, my - 1)
    cx = np.clip((np.arange(nx) + 0.5) / cell - 0.5, 0, mx - 1)
    yy, xx = np.meshgrid(cy, cx, indexing='ij')
    return ndi.map_coordinates(mesh.astype(np.float64), [yy, xx], order=1,
                               mode='nearest').astype(np.float32)


def matched_stack(z, members, cell, full_fraction=0.8):
    """The frames ``members`` of ``z`` with each one's smooth deviation from
    the members' median removed: ``z_j - smooth(z_j - median)`` on a mesh of
    ``cell`` pixel cells (:func:`mesh_smooth`). The pattern the frames share stays at
    every scale; what one frame has on its own at large scales (its level and
    gradient against the rest) goes, so a pixel whose donors are a subset of
    the pool (the others masked there) gets the same template as the full set
    would. Without it, a visit with small dithers, whose own exposures all
    mask the same area around a bright source, takes the template there from
    the other visits alone, and their different level left disks of excess
    light around those sources (Abell 2744 F1000W, F1500W). The median
    includes each frame itself, a 1/n share. The deviation is measured only
    where at least ``full`` of the members are unmasked, since the median is
    itself offset where only a subset is, and carried into the rest by the
    smoothing."""
    members = np.asarray(members)
    sub = z[members]
    ref = _nanmedian(sub)
    count = np.isfinite(sub).sum(axis=0)
    full = count >= full_fraction * max(int(count.max()), 1)
    out = np.empty_like(sub)
    for k in range(len(sub)):
        out[k] = sub[k] - mesh_smooth(
            np.where(full, sub[k] - ref, np.nan), cell)
    out[~np.isfinite(sub)] = np.nan
    return out


def fill_from_all(z, template, cover, visit, cell, donor_match=0,
                  targets=None):
    """``template`` (stack) with the pixels where no other exposure of each
    frame's own visit is a donor (all of them masked or bad there) taken from
    the median of every exposure of the other visits, offset to the template
    by the smooth difference between the two where its own visit does cover
    (mesh of ``cell`` pixels, :func:`mesh_smooth`). With ``donor_match``, the
    exposures are first matched to their median (:func:`matched_stack`). A
    visit of one exposure is left as it is: its template already comes from
    other visits. ``targets`` (bool per exposure; None: all) limits it to
    those exposures.

    A visit with small dithers masks the same area around a bright source in
    every exposure. There the template came from the few other visits of its
    pool, the same few frames for every exposure, whose noise and own pattern
    then did not average down in the mosaic: on Abell 2744 F1000W, visit
    4530001001 (8 exposures within ~20 px, its pool's other visit 4 short
    exposures) kept disks of light around its bright sources."""
    visit = np.asarray(visit)
    allz = None
    fin = np.isfinite(z)
    out = template.copy()
    want = (np.ones(len(z), bool) if targets is None
            else np.asarray(targets, bool))
    for v in dict.fromkeys(visit.tolist()):
        own = np.nonzero(visit == v)[0]
        if len(own) < 2 or not want[own].any():
            continue
        t_all = None
        for i in own[want[own]]:
            gap = cover[i] & ~fin[own[own != i]].any(axis=0)
            if not gap.any():
                continue
            if t_all is None:
                if allz is None:
                    allz = (matched_stack(z, np.arange(len(z)), donor_match)
                            if donor_match else z)
                t_all = _nanmedian(allz[visit != v])
            ok = cover[i] & ~gap & np.isfinite(t_all)
            off = mesh_smooth(np.where(ok, template[i] - t_all, np.nan), cell)
            out[i] = np.where(gap & np.isfinite(t_all), t_all + off,
                              template[i])
    return out.astype(np.float32)


# Fewer same-length donors than this say too little about their pattern.
MIN_SAME_LENGTH = 3


def length_term(z, i, pool, lengths, template, cover, size, donor_match=0):
    """What the template of exposure ``i`` lacks for its own ramp length.

    ``lengths`` gives each frame's readout (any label; equal means the same
    pattern). The term is the median of the donors in ``pool`` of ``i``'s
    length minus ``template`` (made from the whole pool), smoothed with a
    Gaussian of ``size`` pixels over the pixels ``cover`` and such a donor
    give, and carried by the smoothing a few pixels into the others. The
    smoothing keeps the pixel noise of the few same-length donors out: the
    template keeps the whole pool's. With ``donor_match`` the donors are
    matched to one another first (:func:`matched_stack`), never to the other
    lengths, whose difference is the thing measured.

    Returns a float32 image, or None where there is nothing to correct (a
    pool of one length) or too little to do it with (fewer than
    ``MIN_SAME_LENGTH`` donors of the length).
    """
    pool = np.asarray(pool)
    donors = pool[pool != i]
    same = np.array([j for j in donors if lengths[j] == lengths[i]], int)
    if len(same) == len(donors) or len(same) < MIN_SAME_LENGTH:
        return None
    frames = (matched_stack(z, np.append(same, i), donor_match)[:-1]
              if donor_match else z[same])
    diff = _nanmedian(frames) - template
    known = np.isfinite(diff) & cover
    w = ndi.gaussian_filter(known.astype(np.float32), size)
    d = ndi.gaussian_filter(np.where(known, diff, 0.0).astype(np.float32),
                            size)
    return np.where(w > 0.05, d / np.maximum(w, 0.05), 0.0).astype(np.float32)


def _template_noise_one(z, donors, sigma):
    """:func:`template_noise` of one donor set."""
    sigma = np.asarray(sigma, float)
    n = np.zeros(z.shape[1:], np.float32)
    w = np.zeros(z.shape[1:], np.float32)
    for d in donors:
        if not (np.isfinite(sigma[d]) and sigma[d] > 0):
            continue
        f = np.isfinite(z[d])
        n += f
        w += f * np.float32(1.0 / sigma[d])
    with _quiet():
        return np.where(w > 0, 1.2533 * np.sqrt(n) / w, np.inf)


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
    cm = np.nan_to_num(_nanmedian(r))
    r = r - cm[None, :]
    rm = np.nan_to_num(_nanmedian(r.T))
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


def two_scale_allowed(pool, i, min_pool):
    """Whether exposure ``i`` with donor pool ``pool`` (indices, ``i`` among
    them or not) takes the visit term: only with at least ``min_pool`` donors.
    The term is the visit's own fine pattern measured on its few siblings, on
    top of a template that is itself noisy when the pool is small: on Abell
    2744 (F2550W, one visit of 4 exposures, 3 donors; F2100W, 11) it left the
    frames 1.3-1.8x the scatter of the difference of two dithers and the
    mosaics 1.12-1.5x noisier than without it, where SMILES (47 donors) is at
    1.19x and needs it."""
    pool = np.asarray(pool)
    return int((pool != i).sum()) >= int(min_pool)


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


_NEIGHBORS = np.array([[1, 1, 1], [1, 0, 1], [1, 1, 1]], bool)


def isolated_pixels(stack, region, nsigma, size=5, sharp=4.0):
    """Warm pixels of a stack made with sources left in.

    A pixel under a source mask in every exposure of a visit never reaches the
    masked stack, so :func:`warm_pixels` cannot see it, and when the hole is
    interpolated nothing removes it either. On the F560W imaging of program
    7078 (Abell 2744) about 200 pixels, hot at that epoch and flagged in every
    other visit and filter of the season, stayed in all eight exposures at 4
    MJy/sr; they outnumbered the real sources in the alignment catalogs and
    the visit failed to align.

    ``stack`` is the median of the same exposures with only bad pixels
    masked. A pixel is flagged when it stands ``nsigma`` out of the stack
    (as in :func:`warm_pixels`) and is more than ``sharp`` times any of its
    eight neighbors, which no source does. Measured on single exposures
    (sources at full strength) of SMILES, PRIMER and Abell 2744 at 5.6 to
    10 microns: the peak pixel of a catalog-matched source is 1.1 to 1.2
    times its brightest neighbor in the median and at most 3.3 times in
    12,000 peaks (none flagged at 4; two at 3), against 23 times in the
    median for the hot pixels of 7078. The price is completeness: a warm
    pixel next to another is never found, and one near the noise only when
    its neighbors happen to be quiet (63% of the isolated 5 sigma ones in
    single F560W exposures of Abell 2744).
    Returns a bool image.
    """
    ok = region & np.isfinite(stack)
    if not ok.any():
        return np.zeros(stack.shape, bool)
    filled = np.nan_to_num(stack)
    hp = np.abs(filled - ndi.median_filter(filled, size))
    sig = robust_rms((filled - ndi.median_filter(filled, size))[ok])
    if not np.isfinite(sig) or sig == 0:
        return np.zeros(stack.shape, bool)
    around = ndi.maximum_filter(hp, footprint=_NEIGHBORS, mode='nearest')
    return ok & (hp > nsigma * sig) & (hp > sharp * around)


def build_templates(sci, usable, mjd, visit, *, max_days=5.0,
                    level_tolerance=None, max_pool=48, min_pool=12,
                    two_scale=False, highpass_size=25, levels=None,
                    auxiliary=None, hole_fill=0, hole_noise=1.0,
                    region=None, pools=None, donor_match=0, fill_pool=0,
                    targets=None, lengths=None, length_match=0):
    """Per-exposure super-background templates for one filter.

    ``sci`` is the ``(n, ny, nx)`` stack, ``usable`` the background pixels of
    each frame (good, source-masked, inside the fitted regions), ``mjd`` and
    ``visit`` one value per exposure. Pools are chosen by :func:`visit_pools`
    on ``levels``, the background level of each exposure (NaN where unknown;
    None: no level limit at all). ``two_scale`` adds the visit term for every
    exposure whose pool gives it at least ``min_pool`` donors
    (:func:`two_scale_allowed`). ``auxiliary`` flags the exposures that are not the field's own.
    ``pools`` (visit -> indices, e.g. from :func:`select_pools`) replaces
    the pools of :func:`visit_pools`; none is then short. ``donor_match``
    (mesh cell, pixels; 0: off) removes each pool member's smooth deviation from the
    pool's median before the donors are combined (:func:`matched_stack`).
    ``fill_pool`` (mesh
    cell, pixels; 0: off) takes the template where none of an exposure's own
    visit is a donor from every other exposure of the filter instead
    (:func:`fill_from_all`). ``targets`` (bool per exposure; None: all)
    limits the templates made to those exposures; the others are donors
    only, and their template is 0 with no cover.

    ``length_match`` (pixels; 0: off) corrects each template to its
    exposure's own ramp length (:func:`length_term`), given in ``lengths``.

    ``hole_fill`` (pixels; 0: off) interpolates the template over its holes at
    that scale (:func:`fill_holes`), inside ``region`` (a bool image; None:
    everywhere). With it on, a pixel whose template is more than
    ``hole_noise`` times noisier than the exposure itself is a hole too
    (None: only pixels with no donor are).

    Returns a dict: ``template`` (float32 stack, 0 where there is none),
    ``cover`` (True where the pool template is the donors' median),
    ``filled`` (True where it is interpolated instead), ``pools`` (indices
    per visit), ``short`` (per exposure: the limits were broken to fill the
    pool), ``two_scale`` (the visit term was added), ``n_donors``,
    ``span_days`` (largest distance in time of a donor), ``level_span`` (the
    largest relative level difference of a donor; NaN without a positive
    level), ``levels`` (the median removed from each frame),
    ``length_matched`` (per exposure: the length term was added) and
    ``fill_used`` (per exposure: part of its template came from
    :func:`fill_from_all`, so from every other visit).
    """
    visit = np.asarray(visit)
    mjd = np.asarray(mjd, float)
    z, removed = zero_median_stack(sci, usable)
    lev = (np.full(len(z), np.nan) if levels is None
           else np.asarray(levels, float))
    if pools is None:
        pools, short_v = visit_pools(mjd, visit, lev, max_days=max_days,
                                     level_tolerance=level_tolerance,
                                     max_pool=max_pool, min_pool=min_pool,
                                     auxiliary=auxiliary)
    else:
        pools = {v: np.sort(np.asarray(pools[v], int)) for v in pools}
        short_v = {v: False for v in pools}
    per_exp = [pools[v] for v in visit.tolist()]
    small = np.array([short_v[v] for v in visit.tolist()])
    sigma = frame_noise(z) if hole_fill and hole_noise is not None else None
    template = np.zeros(z.shape, np.float32)
    cover = np.zeros(z.shape, bool)
    filled = np.zeros(z.shape, bool)
    want = (np.ones(len(z), bool) if targets is None
            else np.asarray(targets, bool))
    if donor_match:
        for v in dict.fromkeys(visit.tolist()):
            if not want[visit == v].any():
                continue
            pool = pools[v]
            zp = matched_stack(z, pool, donor_match)
            sp = None if sigma is None else sigma[pool]
            for i in np.nonzero((visit == v) & want)[0]:
                k = int(np.nonzero(pool == i)[0][0])
                template[i], cover[i], filled[i] = exposure_template(
                    zp, k, np.arange(len(pool)), sigma=sp,
                    hole_fill=hole_fill, hole_noise=hole_noise,
                    region=region)
    else:
        for i in np.nonzero(want)[0]:
            template[i], cover[i], filled[i] = exposure_template(
                z, i, per_exp[i], sigma=sigma, hole_fill=hole_fill,
                hole_noise=hole_noise, region=region)
    fill_used = np.zeros(len(z), bool)
    if fill_pool:
        own = template
        template = fill_from_all(z, template, cover, visit, fill_pool,
                                 donor_match, targets=want)
        fill_used = (template != own).any(axis=(1, 2))
    used_length = np.zeros(len(z), bool)
    if length_match and lengths is not None:
        for i in np.nonzero(want)[0]:
            term = length_term(z, i, per_exp[i], lengths, template[i],
                               cover[i], length_match, donor_match)
            if term is not None:
                template[i] += np.where(cover[i] | filled[i], term, 0.0)
                used_length[i] = True
    used_two = np.zeros(len(z), bool)
    if two_scale:
        resid = z - template                       # NaN off the usable pixels
        ok = usable & cover
        for i in np.nonzero(want)[0]:
            sib = np.array([j for j in np.where(visit == visit[i])[0]
                            if j != i], int)
            if len(sib) == 0 or not two_scale_allowed(per_exp[i], i,
                                                      min_pool):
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
        'filled': filled,
        'pools': pools,
        'short': small,
        'two_scale': used_two,
        'n_donors': np.array([int((p != i).sum())
                              for i, p in enumerate(per_exp)]),
        'span_days': span,
        'level_span': lspan,
        'levels': removed,
        'fill_used': fill_used,
        'length_matched': used_length,
    }


def _blocks(r, block):
    """``block`` x ``block`` sums of a residual image (NaN off the
    background), its extreme pixels and clipped row and column means removed;
    and which blocks are wholly usable. None when too little is usable."""
    ok = np.isfinite(r)
    if ok.sum() < 100:
        return None, None
    s = 1.4826 * np.median(np.abs(r[ok][::5]))
    ok &= np.abs(np.where(ok, r, 0.0)) < 4 * s
    r = np.where(ok, r, 0.0)
    for ax in (1, 0):
        m = r.sum(ax, keepdims=True) / np.maximum(ok.sum(ax, keepdims=True), 1)
        r = np.where(ok, r - m, 0.0)
    ny, nx = (r.shape[0] // block) * block, (r.shape[1] // block) * block
    shape = (ny // block, block, nx // block, block)
    return (r[:ny, :nx].reshape(shape).sum((1, 3)),
            ok[:ny, :nx].reshape(shape).all((1, 3)))


def select_pools(z, visit, mjd, *, tol=0.001, max_pool=96, clip=4.0,
                 block=5, n_threads=1, reference=None, check=None,
                 margin=0.02, confidence=0.975, n_boot=500, targets=None):
    """The donor pool of each visit, chosen by what flattens its exposures.

    For each target visit: start from its own exposures (each left out of
    its own template; a visit of one exposure starts with the nearest other
    visit too), add the other visit that lowers the score most, and after
    each addition drop any chosen visit whose removal lowers it; stop when no
    move lowers the score by more than ``tol`` (relative) or the pool would
    pass ``max_pool`` exposures.

    The score of a pool is the mean over the target's exposures of the mean
    square of ``block`` x ``block`` sums of the residual (exposure minus the
    template of its donors, clipped row and column means removed, which
    the background step takes out anyway), over the blocks that are wholly
    background and not extreme against the template of all exposures, fixed
    once so every pool is scored on the same pixels. During the search the
    template is a per-pixel mean clipped at ``clip`` sigma about the median of
    all exposures, so a candidate is scored by a sum update.

    ``check(pairs)``, when given, scores pools the way success is measured
    (lower is better), e.g. the aperture depth of a visit's mosaic after the
    templates the pipeline subtracts and the background step: ``pairs`` is a
    list of ``(target visit, pool indices)``, all of them at once so that the
    caller can spread the work over its own workers. The search then goes on
    adding visits, past where it stops, until the pool is as large as
    ``reference``'s; where it stopped, each pool of that extension and
    ``reference``'s are checked, and the best is kept only if it beats
    ``reference``'s by more than ``margin`` (relative). When ``check`` gives
    each pool's aperture sums (on the same positions for every pool of a
    visit) rather than a score, the score is their robust scatter
    (:func:`visitmask.scatter`) and the best must beat ``reference``'s by
    ``margin`` at ``confidence``: over ``n_boot`` bootstrap draws of the
    positions, the ratio's ``1 - (1 - confidence) / k`` quantile, for ``k``
    candidates (the best of them was picked), must be below ``1 - margin``.
    The best of several noisy scores is biased low: on
    A2744, own-visit pools a check of ~50 apertures put at 0.92 measured
    1.09 [1.06-1.12].
    The search's own score is per exposure and misses what the check sees,
    such as a small pool leaving most of a template to interpolation.

    ``z`` is the zero-median masked stack (NaN off the background).
    ``reference`` (visit -> indices), e.g. the time pools, is scored too.
    ``targets`` (visits; None: all) limits the search to those visits; the
    others keep ``reference``'s pool (their own exposures without it) and
    have no ``info``.
    Returns ``(pools, info)``: pools as :func:`visit_pools` gives them, and
    per visit ``visits`` (those of the pool; None where the visit could not
    be scored, and then the pool is ``reference``'s), ``search`` and
    ``search_reference`` (the search's score of where it stopped and of
    ``reference``'s, relative to the visit's own exposures) and, with
    ``check``, ``best`` (the best check relative to ``reference``'s), ``kept``
    ("search" or "reference"), ``sure`` (whether the best passed the
    bootstrap test; None where it was not tested) and ``tried`` (how many
    pools were checked).
    """
    from concurrent.futures import ThreadPoolExecutor

    visit = np.asarray(visit)
    mjd = np.asarray(mjd, float)
    rows = np.nonzero(np.isfinite(z).any(axis=(0, 2)))[0]
    cols = np.nonzero(np.isfinite(z).any(axis=(0, 1)))[0]
    if not len(rows):
        raise ValueError("select_pools: no background pixels")
    crop = (slice(rows[0], rows[-1] + 1), slice(cols[0], cols[-1] + 1))
    zc = np.ascontiguousarray(z[(slice(None),) + crop], np.float32)
    med = _nanmedian(zc)
    with _quiet():
        sig = 1.4826 * _nanmedian(np.abs(zc - med))
        sig = np.maximum(sig, 0.5 * np.nanmedian(sig))
        keep = np.isfinite(zc) & (np.abs(zc - med) <= clip * sig)
    zs = np.where(keep, zc, 0.0).astype(np.float32)
    k = keep.astype(np.float32)
    del keep, med, sig
    names = list(dict.fromkeys(visit.tolist()))
    idx = {v: np.nonzero(visit == v)[0] for v in names}
    vsum = {v: zs[idx[v]].sum(0) for v in names}
    vcnt = {v: k[idx[v]].sum(0) for v in names}
    tmid = {v: mjd[idx[v]].mean() for v in names}

    def mean_resid(i, ssum, csum):
        c = csum - k[i]
        with _quiet():
            return zc[i] - np.where(c >= 2, (ssum - zs[i]) / np.maximum(c, 1),
                                    np.nan)

    def score_of(target, resid, blocks):
        vals = []
        for i, b in zip(idx[target], blocks):
            if b is None:
                continue
            rb, full = _blocks(resid(i), block)
            u = (full & b) if rb is not None else None
            vals.append(np.mean(rb[u] ** 2) if u is not None and u.any()
                        else np.inf)
        return float(np.mean(vals)) if vals else np.nan

    def search_score(target, sel, blocks, frames=None):
        if frames is None:
            ssum = sum(vsum[v] for v in sel)
            csum = sum(vcnt[v] for v in sel)
        else:
            ssum, csum = zs[frames].sum(0), k[frames].sum(0)
        return score_of(target, lambda i: mean_resid(i, ssum, csum), blocks)

    ssum_all = sum(vsum.values())
    csum_all = sum(vcnt.values())

    def run(target):
        blocks = []
        for i in idx[target]:
            rb, full = _blocks(mean_resid(i, ssum_all, csum_all), block)
            if rb is None or not full.any():
                blocks.append(None)
                continue
            s = 1.4826 * np.median(np.abs(rb[full]))
            blocks.append(full & (np.abs(rb) < 5 * s))
        others = sorted((v for v in names if v != target),
                        key=lambda v: abs(tmid[v] - tmid[target]))
        sel = [target] + (others[:1] if len(idx[target]) == 1 else [])
        size = sum(len(idx[v]) for v in sel)
        start = cur = search_score(target, sel, blocks)
        if not np.isfinite(start):
            return target, None
        while True:
            cand = [v for v in others if v not in sel
                    and size + len(idx[v]) <= max_pool]
            if not cand:
                break
            s = [search_score(target, sel + [v], blocks) for v in cand]
            j = int(np.argmin(s))
            if not s[j] < cur * (1 - tol):
                break
            sel.append(cand[j]); size += len(idx[cand[j]]); cur = s[j]
            while len(sel) > 2:
                drops = [v for v in sel if v != target]
                s = [search_score(target, [c for c in sel if c != v], blocks)
                     for v in drops]
                j = int(np.argmin(s))
                if not s[j] < cur * (1 - tol):
                    break
                sel.remove(drops[j]); size -= len(idx[drops[j]]); cur = s[j]
        d = {'visits': list(sel), 'search': cur / start,
             'search_reference': np.nan}
        frames = np.sort(np.concatenate([idx[v] for v in sel]))
        if reference is not None:
            d['search_reference'] = search_score(
                target, None, blocks, frames=reference[target]) / start
        cands = [tuple(frames)]
        if check is not None:
            want = len(reference[target]) if reference is not None else size
            ext = list(sel)
            while size < want:
                cand = [v for v in others if v not in ext
                        and size + len(idx[v]) <= max_pool]
                if not cand:
                    break
                s = [search_score(target, ext + [v], blocks) for v in cand]
                ext.append(cand[int(np.argmin(s))])
                size += len(idx[ext[-1]])
                cands.append(tuple(np.sort(np.concatenate(
                    [idx[v] for v in ext]))))
        d['candidates'] = list(dict.fromkeys(cands))
        return target, (frames, d)

    run_on = names if targets is None else [v for v in names if v in targets]
    with ThreadPoolExecutor(max(1, int(n_threads))) as ex:
        results = list(ex.map(run, run_on))
    pools, info = {}, {}
    for v in names:
        if v not in run_on:
            pools[v] = (np.sort(reference[v]) if reference is not None
                        else idx[v])
    for target, res in results:
        if res is None:
            pools[target] = (np.sort(reference[target]) if reference
                             is not None else idx[target])
            info[target] = {'visits': None}
            continue
        pools[target], info[target] = res
    if check is None:
        for d in info.values():
            d.pop('candidates', None)
        return pools, info
    pairs = []
    for target, d in info.items():
        if d['visits'] is None:
            continue
        cands = list(d.pop('candidates'))
        if reference is not None:
            r = tuple(np.sort(reference[target]))
            cands = [c for c in cands if c != r] + [r]
        pairs += [(target, np.array(c)) for c in cands]
    from campfire_pipeline.miri.visitmask import scatter
    raw = check(pairs)
    sums = [np.asarray(r, float) if np.ndim(r) == 1 else None for r in raw]
    scores = [scatter(s) if s is not None else float(r)
              for s, r in zip(sums, raw)]
    rng = np.random.default_rng(0)

    def sure(a, b, n_cand):
        """Whether sums ``a``, the best of ``n_cand`` pools, beat ``b`` by
        ``margin`` at ``confidence`` (Bonferroni over the candidates)."""
        if a is None or b is None or len(a) != len(b):
            return True
        k = rng.integers(0, len(a), (n_boot, len(a)))
        r = [scatter(a[j]) / scatter(b[j]) for j in k]
        q = 1 - (1 - confidence) / max(1, n_cand)
        return np.quantile(r, q) < 1 - margin
    by = {}
    for (target, f), sc, s in zip(pairs, scores, sums):
        by.setdefault(target, []).append((tuple(f), sc, s))
    for target, tried in by.items():
        d = info[target]
        ref_f, ref_s, ref_a = (tried[-1] if reference is not None
                               else (None, np.nan, None))
        others = [t for t in tried if t[0] != ref_f and np.isfinite(t[1])]
        best = min(others, key=lambda t: t[1]) if others else None
        d['tried'] = len(tried)
        d['sure'] = None
        if best is not None and np.isfinite(ref_s) \
                and best[1] < ref_s * (1 - margin):
            d['sure'] = bool(sure(best[2], ref_a, len(others)))
        if best is not None and (not np.isfinite(ref_s) or d['sure']):
            pools[target] = np.array(best[0])
            d.update(kept='search', best=best[1] / ref_s
                     if np.isfinite(ref_s) else np.nan)
        else:
            pools[target] = np.array(ref_f) if ref_f is not None \
                else pools[target]
            d.update(kept='reference', best=(best[1] / ref_s) if best
                     is not None and np.isfinite(ref_s) else np.nan)
        d['visits'] = list(dict.fromkeys(visit[pools[target]].tolist()))
    return pools, info

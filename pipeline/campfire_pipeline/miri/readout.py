"""Per-exposure readout terms of the MIRI imager, for the shared ``bkg`` chain.

After the super-background is subtracted an exposure still carries additive
offsets of its own, from how the detector is read: a level per row (mostly an
even/odd row difference, plus slow drift) and a level per column (the four
interleaved readout channels, plus slow structure). They change from exposure
to exposure, so no template holds them. The published recipe (SMILES) removes
them with a masked median per row and per column; that is what these are.

Rows are measured over the imager field only and applied to the full row, the
Lyot field included: the row is read as one, and the Lyot's few columns would
make a noisier estimate. Columns are measured over every usable pixel of the
column, so the Lyot's columns get their own.
"""

import numpy as np
from scipy import ndimage as ndi

from campfire_pipeline.miri._quiet import quiet as _quiet


def _fill(profile):
    """Linear interpolation across the NaNs of a 1-D profile (0 if all NaN)."""
    f = np.isfinite(profile)
    if f.all():
        return profile
    if f.sum() < 2:
        return np.zeros_like(profile)
    idx = np.arange(len(profile))
    return np.interp(idx, idx[f], profile[f])


def column_term(data, mask, ref_cols=None):
    """Masked median of each column, zero median over ``ref_cols``.

    ``ref_cols`` (a column slice, by default all columns) names the columns
    whose median defines zero, so the term carries no level. A column with no
    unmasked pixel gets 0. Returns a 2-D image.
    """
    r = np.where(mask, np.nan, data)
    with _quiet():
        cm = np.nanmedian(r, axis=0)
    ref = cm[ref_cols] if ref_cols is not None else cm
    ref = ref[np.isfinite(ref)]
    cm = np.nan_to_num(cm - (np.median(ref) if ref.size else 0.0))
    return np.broadcast_to(cm[None, :], data.shape).copy()


def row_term(data, mask, cols=None, smooth=1, min_pixels=20):
    """Masked median of each row over ``cols``, zero median, as a 2-D image.

    A row with fewer than ``min_pixels`` unmasked pixels is interpolated from
    its neighbours. ``smooth`` is the length in rows of a running median
    applied to the profile: 1 (the default, and the published recipe) leaves
    one free level per row; larger values trade residual striping for less
    absorbed source flux.
    """
    sub = data[:, cols] if cols is not None else data
    msub = mask[:, cols] if cols is not None else mask
    r = np.where(msub, np.nan, sub)
    with _quiet():
        rm = np.nanmedian(r, axis=1)
    rm[np.isfinite(r).sum(axis=1) < min_pixels] = np.nan
    rm = _fill(rm)
    smooth = int(smooth)
    if smooth > 1:
        rm = ndi.median_filter(rm, smooth, mode='nearest')
    rm = rm - np.median(rm)
    return np.broadcast_to(rm[:, None], data.shape).copy()


def windowed_term(data, mask, regions, window, axis, shrink=64.0):
    """Leftover row (``axis=1``) or column (``axis=0``) levels that drift
    along the row (column), measured on what the full-length terms left.

    In each region (``(row slice, column slice)`` pairs) separately: the
    masked median of each line over windows of ``window`` pixels whose
    centres are half a window apart, each multiplied by ``n / (n + shrink)``
    (``n`` the line's unmasked pixels in the window), so a level fades
    smoothly to 0, the full-length level, as a mask takes the window, instead
    of resting on the few pixels it leaves. Each window's profile has zero
    median over its lines with data, so the term carries no level. Levels are interpolated linearly
    between window centres and held flat beyond the outermost. Returns a 2-D
    image, 0 outside the regions.
    """
    out = np.zeros(data.shape)
    r = np.where(mask, np.nan, data)
    for rs, cs in regions:
        sub = r[rs, cs]
        if axis == 0:
            sub = sub.T
        n_along = sub.shape[1]
        w = min(int(window), n_along)
        nwin = max(1, int(round(2.0 * n_along / w)) - 1)
        centres = np.linspace(w / 2.0, n_along - w / 2.0, nwin)
        levels = []
        for c in centres:
            a = int(round(c - w / 2.0))
            seg = sub[:, max(0, a):min(n_along, a + w)]
            n = np.isfinite(seg).sum(axis=1)
            with _quiet():
                med = np.nanmedian(seg, axis=1)
            has = n > 0
            if has.any():
                med = med - np.median(med[has])
            levels.append(np.where(has, np.nan_to_num(med) * n / (n + shrink),
                                   0.0))
        levels = np.array(levels)                  # (nwin, n_lines)
        if nwin == 1:
            img = np.broadcast_to(levels[0][:, None], sub.shape)
        else:
            k = np.interp(np.arange(n_along), centres, np.arange(nwin))
            lo = np.floor(k).astype(int)
            hi = np.minimum(lo + 1, nwin - 1)
            f = k - lo
            img = levels[lo].T * (1 - f) + levels[hi].T * f
        out[rs, cs] = img.T if axis == 0 else img
    return out


def striping(data, mask, row_cols=None, row_smooth=1, columns=True, rows=True,
             regions=None, row_window=0, column_window=0, window_shrink=64.0):
    """``(vcol, h)`` for the chain: the column term, then the row term on what
    is left. With ``column_window`` (``row_window``) above 0, the leftover
    levels along each column (row) in windows of that many pixels are added
    to the column (row) term (:func:`windowed_term`, in each of ``regions``,
    shrunk by ``window_shrink``)."""
    vcol = (column_term(data, mask, ref_cols=row_cols) if columns
            else np.zeros(data.shape))
    h = (row_term(data - vcol, mask, cols=row_cols, smooth=row_smooth)
         if rows else np.zeros(data.shape))
    if regions is not None and columns and column_window:
        vcol = vcol + windowed_term(data - vcol - h, mask, regions,
                                    column_window, 0, window_shrink)
    if regions is not None and rows and row_window:
        h = h + windowed_term(data - vcol - h, mask, regions, row_window, 1,
                              window_shrink)
    return vcol, h

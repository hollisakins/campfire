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


def striping(data, mask, row_cols=None, row_smooth=1, columns=True, rows=True):
    """``(vcol, h)`` for the chain: the column term, then the row term on what
    is left."""
    vcol = (column_term(data, mask, ref_cols=row_cols) if columns
            else np.zeros(data.shape))
    h = (row_term(data - vcol, mask, cols=row_cols, smooth=row_smooth)
         if rows else np.zeros(data.shape))
    return vcol, h

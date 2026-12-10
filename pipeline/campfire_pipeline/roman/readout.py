"""Readout pattern of a Roman WFI detector, for the shared ``bkg`` chain.

A WFI detector is an H4RG read through 32 amplifiers, each a strip of 128
columns (124 for the two outer ones once the four reference columns are
trimmed), every strip clocked along the row at the same time. Its correlated
(1/f) read noise therefore shows as horizontal banding, and a Level 2 image
still carries it: ``romancal``'s reference-pixel correction works on the ramp
with the reference pixels only.

Measured on ground-test darks (two consecutive 171 s darks of one detector,
differenced so that the static dark pattern cancels), in units of the white
noise expected of each statistic:

* the median of a full row: 11.6. This is the banding, and it is **common to
  the 32 amplifiers** (their row profiles correlate at 0.8; a single
  amplifier's row median is at 2.4, and at 1.2 once the common profile is
  removed). It is correlated over a few tens of rows (0.88 at one row, 0.49
  at ten, 0.12 at a hundred);
* the median of a column: 4.5, one level per column that changes from
  exposure to exposure;
* a level per amplifier: 7% of the pixel noise.

So the model has three terms, in the order they are measured:

1. a level per amplifier (the chain's pedestal, :func:`amp_regions`);
2. a level per column (:func:`column_term`);
3. a level per row, common to the whole row (:func:`row_term`). A masked
   median over up to 4088 pixels costs each row 1.25 / sqrt(4088) = 2% of a
   pixel's noise, which is why this is one free level per row and not a
   smoothed profile, and why NIRCam's per-amplifier row fit (four amplifiers
   of 512 columns, less in common) is not the model here.

:func:`amp_row_term` is the optional fourth: what is left per amplifier and
row, smoothed along the rows. A single amplifier's row is 128 pixels, so an
unsmoothed level would cost 11% of a pixel's noise for a signal of about the
same size; it is off by default.

All terms are additive and measured on unmasked sky pixels of the image
itself, so they also take out whatever sky a row or a column has in common:
the 2-D background of the chain is fitted with them, not before.
"""

import numpy as np
from scipy import ndimage as ndi

from campfire_pipeline.roman.constants import amp_columns


def amp_regions(shape):
    """``(row slice, column slice)`` of each amplifier, for
    ``bkg_chain.region_pedestal``."""
    return [(slice(None), cols) for cols in amp_columns(shape[1])]


def _masked_median(data, mask, axis):
    """Median of the unmasked pixels along *axis*, and how many there were.
    NaN where there are none."""
    work = np.where(mask, np.nan, data)
    count = np.isfinite(work).sum(axis=axis)
    # nanmedian warns on an all-NaN slice; partition-based and quiet instead
    work.sort(axis=axis)                    # NaNs sort last
    lo = np.take_along_axis(
        work, np.expand_dims(np.maximum((count - 1) // 2, 0), axis), axis)
    hi = np.take_along_axis(
        work, np.expand_dims(np.maximum(count // 2, 0), axis), axis)
    med = 0.5 * (lo + hi).squeeze(axis)
    return np.where(count > 0, med, np.nan), count


def _fill(profile):
    """Linear interpolation across the NaNs of a 1-D profile (0 if too few
    finite values)."""
    f = np.isfinite(profile)
    if f.all():
        return profile
    if f.sum() < 2:
        return np.zeros_like(profile)
    idx = np.arange(len(profile))
    return np.interp(idx, idx[f], profile[f])


def column_term(data, mask, min_pixels=200):
    """One level per column: the masked median of the column, with the median
    of its amplifier's columns taken out (the amplifier's level belongs to the
    pedestal). A column with fewer than ``min_pixels`` unmasked pixels gets 0.
    Returns a read-only 2-D view of the per-column levels (no full-frame copy)."""
    cm, count = _masked_median(data, mask, axis=0)
    cm[count < min_pixels] = np.nan
    for cols in amp_columns(data.shape[1]):
        part = cm[cols]
        ok = np.isfinite(part)
        if ok.any():
            part -= np.median(part[ok])
    cm = np.nan_to_num(cm)
    return np.broadcast_to(cm[None, :], data.shape)


def row_term(data, mask, min_pixels=400):
    """One level per row, common to its 32 amplifiers: the masked median of
    the row, zero median over the rows. A row with fewer than ``min_pixels``
    unmasked pixels is interpolated from its neighbours. Returns a read-only
    2-D view of the per-row levels (no full-frame copy).
    """
    rm, count = _masked_median(data, mask, axis=1)
    rm[count < min_pixels] = np.nan
    rm = _fill(rm)
    rm = rm - np.median(rm)
    return np.broadcast_to(rm[:, None], data.shape)


def amp_row_term(data, mask, smooth=65, min_pixels=30):
    """What each amplifier's rows have left in common, smoothed over
    ``smooth`` rows (a running mean of the per-row masked medians), zero mean
    per amplifier. Returns a 2-D image."""
    out = np.zeros(data.shape)
    smooth = max(1, int(smooth))
    for cols in amp_columns(data.shape[1]):
        rm, count = _masked_median(data[:, cols], mask[:, cols], axis=1)
        rm[count < min_pixels] = np.nan
        rm = _fill(rm)
        if smooth > 1:
            rm = ndi.uniform_filter1d(rm, smooth, mode='nearest')
        out[:, cols] = (rm - rm.mean())[:, None]
    return out


def striping(data, mask, *, columns=True, rows=True, per_amp=False,
             amp_smooth=65, row_min_pixels=400, column_min_pixels=200):
    """``(vcol, h)`` for the chain: the column term, then the row term (and
    the per-amplifier residual) on what is left."""
    vcol = (column_term(data, mask, min_pixels=column_min_pixels) if columns
            else 0.0)
    h = 0.0
    if rows:
        h = row_term(data - vcol, mask, min_pixels=row_min_pixels)
        if per_amp:
            h = h + amp_row_term(data - vcol - h, mask, smooth=amp_smooth)
    return vcol, h

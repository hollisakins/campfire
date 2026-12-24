"""Per-slice background offset of a calibrated IFU frame.

Why it exists. After stage 1 an IFU exposure still carries an additive offset
that differs from slice to slice and from exposure to exposure: about 5 to 7%
of the G395H sky on Abell2744-QSO1a (PID 5015), uncorrelated between the two
detectors and correlated along detector rows. It is detector banding along
the rows the slices lie on, which the unlit pixels cannot measure (too few
per row, and those next to a slice hold scattered light). Left in, each
slice of the cube sits at its own level and the cube shows stripes along the
slices.

What it does. One sky spectrum is built from every slice of the exposure
(the median over pixels in narrow wavelength bins), and the model of each
slice's residual from it has two parts, both functions of (slice, column)
only, so neither can follow a source:

- a **fixed pattern**, the same in every exposure of a disperser and
  detector: the median over the exposures of the residual in narrow column
  bins (``fixed_pattern``);
- the exposure's own offset, measured on what the fixed pattern leaves, as a
  median in wide blocks of columns interpolated along the slice.

Why two parts. Some of the mismatch between slices is fixed on the detector
and sharp along the slice. On the QSO1a prism the eight central slices sit
16% above the common sky spectrum in their bluest 16 columns (0.63 um) and 5%
in the next 16, the next eight slices 9% and 3% below, and all agree within
1% beyond 0.9 um; the pattern follows the slice number, not the position on
the sky. Wide blocks alone measured the average of that edge (3 to 4%) and
the interpolation between blocks spread it over 0.9 to 2 um, where there was
nothing to remove: the central slices, which are the ones through a centred
target, came out 1% of the sky low there and the cube showed a trough along
them. Narrow blocks per exposure would follow the edge but are noisy; the
stack of exposures measures it with all the data.

Offsets that change along a slice, from row to row, are not handled here but
before, in ``rowoffset.py``: this model has one value per slice and column.

Where the blue-edge pattern comes from. The count rates of the sky agree
between slices to about 2% at 0.60 to 0.64 um; the difference appears in the
flat field. The IFU S-flat CRDS assigns to the prism
(``jwst_nirspec_sflat_0214``, from commissioning, in contexts 1584 to 1614) is
0.87 on slices 0 to 7 and 1.07 on slices 8 to 15 below 0.73 um, against
about 1.03 redward of 0.8 um. On uniform sky (zodiacal light on QSO1a, nebular
light in Westerlund 2, PID 6641) the calibrated slices then differ by +18%
and -9%: the flat is wrong there for uniform illumination. Whether it is
also wrong for a point source is not settled (a flux standard dithered over
the slices, SNAP-2 in PID 1128, leans that way but scatters by 8 to 15% per
exposure). The fixed pattern is additive: it corrects the sky, and leaves a
source's flux on slices 0 to 15 below about 0.75 um as the flat makes it.

Sources must be masked first. A source fills a large part of the 3 arcsec
slice it falls on, and its light would be read as that slice's offset: with
no mask the correction removed 12 to 16% of the QSO1a continuum and left
negative trails along the slices. Pixels in ``use`` exclude the source mask
(``sourcemask.py``); a slice with too few unmasked pixels in a block takes
the block's value from its neighbors along the slice.

A target that fills whole slices leaves nothing to measure the offset from.
The step is then switched off (``[nirspec.ifu.stage2].slice_background``).
"""

import numpy as np
from scipy.ndimage import median_filter


def sky_spectrum(sci, lam, use, nbins=400):
    """Median of ``sci[use]`` in *nbins* equal-count wavelength bins.

    Returns ``(centers, values)`` with empty bins dropped.
    """
    l, s = lam[use], sci[use]
    if l.size < nbins:
        raise ValueError(f"only {l.size} usable pixels for the sky spectrum")
    edges = np.quantile(l, np.linspace(0, 1, nbins + 1))
    idx = np.clip(np.digitize(l, edges) - 1, 0, nbins - 1)
    order = np.argsort(idx, kind='stable')
    bounds = np.searchsorted(idx[order], np.arange(nbins + 1))
    values = np.array([np.median(s[order[a:b]]) if b > a else np.nan
                       for a, b in zip(bounds[:-1], bounds[1:])])
    centers = 0.5 * (edges[1:] + edges[:-1])
    good = np.isfinite(values)
    return centers[good], values[good]


def _slice_pixels(slicemap):
    """``{slice index: (rows, columns)}`` of every slice of the frame."""
    return {int(k): np.nonzero(slicemap == k) for k in np.unique(slicemap[slicemap >= 0])}


def sky_residual(sci, lam, slicemap, use, nbins=400):
    """*sci* minus the exposure's sky spectrum, and the pixels that measured it."""
    use = use & np.isfinite(sci) & np.isfinite(lam) & (slicemap >= 0)
    centers, values = sky_spectrum(sci, lam, use, nbins=nbins)
    return sci - np.interp(lam, centers, values), use


def fine_medians(sci, lam, slicemap, use, fine=8, min_pixels_per_column=3, nbins=400):
    """One exposure's residual from its sky spectrum in narrow column bins.

    Returns ``{slice index: values}``, one value per *fine* columns counted
    from the slice's first column, NaN where too few pixels are usable.
    """
    residual, use = sky_residual(sci, lam, slicemap, use, nbins=nbins)
    out = {}
    for k, (yy, xx) in _slice_pixels(slicemap).items():
        good = use[yy, xx]
        b = (xx - xx.min()) // fine
        nbin = b.max() + 1
        r, b = residual[yy, xx][good], b[good]
        order = np.argsort(b, kind='stable')
        bounds = np.searchsorted(b[order], np.arange(nbin + 1))
        out[k] = np.array([np.median(r[order[a:z]]) if z - a >= min_pixels_per_column * fine
                           else np.nan for a, z in zip(bounds[:-1], bounds[1:])])
    return out


def fixed_pattern(medians):
    """The pattern common to the exposures: the median of their ``fine_medians``."""
    import warnings
    pattern = {}
    for k in sorted(set().union(*medians)):
        rows = [m[k] for m in medians if k in m]
        n = min(len(r) for r in rows)
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', RuntimeWarning)  # bins no exposure measured
            pattern[k] = np.nanmedian([r[:n] for r in rows], axis=0)
    return pattern


def pattern_image(pattern, slicemap, fine=8):
    """*pattern* on the detector, interpolated along each slice."""
    image = np.zeros(slicemap.shape, np.float32)
    for k, (yy, xx) in _slice_pixels(slicemap).items():
        values = pattern.get(k)
        if values is None or np.isfinite(values).sum() < 2:
            continue
        xc = xx.min() + fine * (np.arange(len(values)) + 0.5)
        ok = np.isfinite(values)
        image[yy, xx] = np.interp(xx, xc[ok], values[ok])
    return image


def slice_background(sci, lam, slicemap, use, block=64, min_block_pixels=200,
                     min_slice_pixels=5000, nbins=400, fixed=None):
    """The per-slice offset model of one exposure.

    Parameters
    ----------
    sci, lam : 2D arrays
        Calibrated frame and its wavelength map.
    slicemap : 2D int array
        Slice index of each pixel, -1 outside the slices.
    use : 2D bool array
        Pixels that may be used: finite, in a slice, not on a source.
    block : int
        Width in columns of the blocks the exposure's offset is measured in.
    fixed : 2D array, optional
        The fixed pattern on the detector (``pattern_image``). It is part of
        the model, and the exposure's offset is measured after it.

    Returns
    -------
    model : 2D float32 array
        Offset to subtract, zero outside the slices; a slice whose own offset
        could not be measured has the fixed pattern only.
    offsets : dict
        ``{slice index: the exposure's offset per block}``.
    """
    residual, use = sky_residual(sci, lam, slicemap, use, nbins=nbins)
    model = np.zeros(sci.shape, np.float32)
    if fixed is not None:
        model += np.where(slicemap >= 0, fixed, 0).astype(np.float32)
        residual = residual - model
    offsets = {}
    for k, (yy, xx) in _slice_pixels(slicemap).items():
        if yy.size < min_slice_pixels:
            continue
        good = use[yy, xx]
        r = residual[yy, xx]
        x0 = xx.min()
        nblock = (xx.max() - x0) // block + 1
        b = (xx - x0) // block
        d = np.full(nblock, np.nan)
        for i in range(nblock):
            sel = good & (b == i)
            if sel.sum() > min_block_pixels:
                d[i] = np.median(r[sel])
        measured = np.isfinite(d)
        if measured.sum() < 2:
            continue
        xc = x0 + block * (np.arange(nblock) + 0.5)
        d = median_filter(np.interp(xc, xc[measured], d[measured]), 3, mode='nearest')
        model[yy, xx] += np.interp(xx, xc, d).astype(np.float32)
        offsets[int(k)] = d
    return model, offsets

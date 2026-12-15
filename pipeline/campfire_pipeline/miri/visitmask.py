"""Source masks from per-visit mosaics, for the ``superbg`` step.

A single exposure only reveals sources down to its own noise. The exposures of
one visit are dithered views of the same sky at one position angle, so their
mosaic is about twice as deep (four dithers) and shows sources no exposure
does. Each mask pass of ``superbg`` drizzles the residual frames of every
visit onto a north-up grid at the imager's pixel scale, detects sources there
with the ``bkg`` step's mask builder (``[miri.bkg.mask]``, in noise-equalized
units through the drizzle weight), and projects the detections back onto each
exposure through its pixel map. The result is added to the per-exposure masks,
which still catch what only one exposure shows (artifacts of that exposure).

Measured on Abell 2744 F770W (17 visits, 89 exposures) with Gaussian sources
injected into every exposure: of 0.7" sources whose peak is 0.4 and 0.8 times
an exposure's pixel noise, the per-exposure masks caught 17% and 25% (no more
than chance overlap with masked pixels), the two combined 67% and 100%, and
those sources then kept 93% and 98% of their flux inside 2 FWHM against 78%
and 88%. With the mosaic's dilation 0.6x the exposure's
(``[miri.superbg.visit_mask]``) the combined masks cover 36% of the good
pixels against 25%, and the mosaic of all exposures came out 6% deeper in
0.3" apertures (0.0151 against 0.0161 uJy, same positions clear of every
mask). The builder's own dilation masked 49% for the same depth.
"""

import numpy as np

from campfire_pipeline.miri import masks

PIXEL_SCALE = 0.11          # arcsec: the imager's own, so [miri.bkg.mask] applies as tuned


def _tan_wcs(ra, dec, shape):
    from astropy.wcs import WCS
    w = WCS(naxis=2)
    w.wcs.ctype = ['RA---TAN', 'DEC--TAN']
    w.wcs.crval = [ra, dec]
    w.wcs.crpix = [shape[1] / 2 + 0.5, shape[0] / 2 + 0.5]
    w.wcs.cdelt = [-PIXEL_SCALE / 3600, PIXEL_SCALE / 3600]
    return w


def geometry(paths, visit, pad=40):
    """Pixel maps of each exposure onto its visit's grid.

    Returns ``{'pixmap': (n, ny, nx, 2) float32, 'shape': {visit: (ny, nx)}}``;
    ``pixmap[i, y, x]`` is the (x, y) position of pixel (x, y) of exposure
    ``i`` on the grid of its visit. One grid per visit, centered on the
    visit's exposures, north up.
    """
    from stdatamodels.jwst.datamodels import ImageModel
    visit = np.asarray(visit)
    radec = []
    for p in paths:
        with ImageModel(p) as m:
            ny, nx = m.data.shape
            iy, ix = np.indices((ny, nx), dtype=np.float64)
            ra, dec = m.meta.wcs(ix, iy)
        radec.append((np.asarray(ra), np.asarray(dec)))
    pixmap = np.zeros((len(paths), ny, nx, 2), np.float32)
    shapes = {}
    for v in dict.fromkeys(visit.tolist()):
        idx = np.nonzero(visit == v)[0]
        ra0 = float(np.nanmedian(np.concatenate([radec[i][0].ravel()[::97] for i in idx])))
        dec0 = float(np.nanmedian(np.concatenate([radec[i][1].ravel()[::97] for i in idx])))
        w = _tan_wcs(ra0, dec0, (1, 1))
        xy = [np.array(w.all_world2pix(radec[i][0], radec[i][1], 0)) for i in idx]
        # the WCS is NaN off its bounding box (reference columns)
        lo = np.floor(np.nanmin([np.nanmin(q.reshape(2, -1), axis=1)
                                 for q in xy], axis=0)) - pad
        hi = np.ceil(np.nanmax([np.nanmax(q.reshape(2, -1), axis=1)
                                for q in xy], axis=0)) + pad
        shapes[v] = (int(hi[1] - lo[1]), int(hi[0] - lo[0]))
        for k, i in enumerate(idx):
            pixmap[i, ..., 0] = xy[k][0] - lo[0]
            pixmap[i, ..., 1] = xy[k][1] - lo[1]
    return {'pixmap': pixmap, 'shape': shapes}


def _mosaic(frames, weights, pixmaps, shape):
    from drizzle.resample import Drizzle
    d = Drizzle(out_shape=shape, kernel='square', fillval='0')
    for f, w, pm in zip(frames, weights, pixmaps):
        d.add_image(data=np.nan_to_num(f).astype(np.float32), exptime=1.0,
                    pixmap=pm.astype(np.float64), weight_map=w.astype(np.float32),
                    pixfrac=1.0, in_units='cps')
    return d.out_img, d.out_wht


def visit_mask(args):
    """Worker: the source mask of one visit's exposures from their mosaic.

    ``args`` is ``(resid, usable, err, pixmaps, shape, filt, mask_cfg)`` for
    the visit's exposures; returns a bool array like ``resid``.
    """
    resid, usable, err, pixmaps, shape, filt, mask_cfg = args
    weights = np.where(usable & (err > 0), 1.0 / np.maximum(err, 1e-30) ** 2, 0.0)
    img, wht = _mosaic(resid, weights, pixmaps, shape)
    ok = wht > 0
    sb, _ = masks.mask_builder(filt, mask_cfg)
    merr = np.where(ok, 1.0 / np.sqrt(np.where(ok, wht, 1.0)), 0.0).astype(np.float32)
    m, _ = sb.mask_from_arrays(np.where(ok, img, 0.0).astype(np.float32), merr,
                               np.where(ok, 0, 1).astype(np.uint32),
                               wht=wht.astype(np.float32))
    m = np.asarray(m, bool) & ok
    out = np.zeros(resid.shape, bool)
    for k, pm in enumerate(pixmaps):
        x = np.rint(pm[..., 0]).astype(int); y = np.rint(pm[..., 1]).astype(int)
        inside = (x >= 0) & (x < shape[1]) & (y >= 0) & (y < shape[0])
        out[k][inside] = m[y[inside], x[inside]]
    return out


APERTURE_RADIUS = 3         # pixels of the visit grid (0.33")


def _aperture():
    g = np.arange(-APERTURE_RADIUS, APERTURE_RADIUS + 1)
    return np.hypot(*np.meshgrid(g, g)) <= APERTURE_RADIUS + 0.01


def aperture_grid(usable, pixmaps, shape):
    """Centers of touching, non-overlapping apertures on a visit's grid that
    lie wholly on pixels where at least half the visit's median coverage is
    background (``usable``, per exposure). Sources are masked in every
    exposure (the visit mosaic's mask is projected onto each), so this keeps
    them out; asking for background in every exposure instead also drops
    each exposure's own masked and bad pixels, and on a visit of 7 partly
    overlapping exposures left 29 positions where this keeps thousands.
    Returns ``(ys, xs)``."""
    from scipy import ndimage as ndi
    use = np.asarray(usable, bool)
    one = np.ones(use.shape[1:], np.float32)
    _, cov = _mosaic(np.zeros(use.shape, np.float32),
                     np.broadcast_to(one, use.shape), pixmaps, shape)
    _, bg = _mosaic(np.zeros(use.shape, np.float32), use.astype(np.float32),
                    pixmaps, shape)
    clear = bg >= 0.5 * np.median(cov[cov > 0]) - 1e-3
    ap = _aperture()
    clear = ndi.binary_erosion(clear, structure=ap)
    r = APERTURE_RADIUS
    grid = np.zeros(shape, bool)
    grid[r::2 * r + 1, r::2 * r + 1] = True
    return np.nonzero(clear & grid)


def scatter(sums):
    """Robust scatter (1.4826 MAD) of aperture sums; NaN with fewer than 50."""
    sums = np.asarray(sums, float)
    if sums.size < 50:
        return np.nan
    return float(1.4826 * np.median(np.abs(sums - np.median(sums))))


def aperture_scatter(resid, usable, pixmaps, shape, positions, weights=None):
    """:func:`scatter` of :func:`aperture_sums`."""
    return scatter(aperture_sums(resid, usable, pixmaps, shape, positions,
                                 weights))


def aperture_sums(resid, usable, pixmaps, shape, positions, weights=None):
    """Sums of apertures at ``positions`` in the mosaic of a visit's residual
    frames, on ``usable`` with ``weights`` (None: equal). An aperture with
    a pixel that no frame covers is a failed measurement and sums to
    ``inf``: the mosaic is 0 there, which would make a hole look quiet."""
    ys, xs = positions
    w = np.ones(np.shape(resid), np.float32) if weights is None else weights
    img, wht = _mosaic(np.where(usable, resid, 0.0).astype(np.float32),
                       np.where(usable, w, 0.0).astype(np.float32), pixmaps,
                       shape)
    ap = _aperture()
    r = APERTURE_RADIUS
    sums = []
    for y, x in zip(ys, xs):
        cut = (slice(y - r, y + r + 1), slice(x - r, x + r + 1))
        sums.append(img[cut][ap].sum() if (wht[cut][ap] > 0).all()
                    else np.inf)
    return np.array(sums, float)

"""Background of an IFU cube, and the check of its errors.

The background left after stage 2 is one sky spectrum plus a smooth residual
across the field. Both are measured on spaxels off the source mask:

1. **Sky spectrum**: the median over sky spaxels of each channel.
2. **Smooth 2D term**: a low-order polynomial surface fitted to the median
   image of each block of channels (clipped), its coefficients
   median-filtered and interpolated between blocks. On QSO1a (PID 5015) a
   quadratic lowered the scatter of held-out blank apertures from 0.076 to
   0.051 (prism) and from 0.144 to 0.119 (G395H, 4.4 to 5.0 um), and the
   target's flux at r < 0.25 arcsec changed by under 3%.

The stripes along the slices are not handled here: they are detector
banding, removed per exposure in stage 2 (``slicebg.py``).

Errors. The requirement is that ERR matches the scatter of single spaxels
on blank sky; covariance between spaxels and channels is not modeled and is
the user's to handle (an r = 0.25 arcsec aperture's scatter is 1.5 to 1.7
times the quadrature sum on QSO1a). ``error_ratio`` measures scatter / ERR
per channel; the cube records its median and is rescaled only when that is
off by more than a tolerance (it was 0.86 to 1.13 on QSO1a).
"""

import numpy as np
from scipy.ndimage import median_filter


def _terms(order, x, y):
    return np.stack([x ** i * y ** (k - i) for k in range(order + 1) for i in range(k + 1)], -1)


def sky_spectrum(cube, sky):
    """Median of the sky spaxels of each channel."""
    with np.errstate(all='ignore'):
        return np.nanmedian(cube[:, sky], axis=1)


def polynomial_background(cube, sky, order=2, n_blocks=36, min_spaxels=200, clip=3.0):
    """Smooth 2D background model of a sky-subtracted cube.

    Returns a cube-shaped float32 model (zeros if nothing could be fitted,
    or if *order* is negative).
    """
    nz, ny, nx = cube.shape
    model = np.zeros(cube.shape, np.float32)
    if order < 0:
        return model
    yy, xx = np.mgrid[:ny, :nx]
    terms = _terms(order, (xx - nx / 2) / (nx / 2), (yy - ny / 2) / (ny / 2))
    step = max(nz // max(n_blocks, 1), 1)
    n = nz // step
    coeffs = np.full((n, terms.shape[-1]), np.nan)
    centers = (np.arange(n) + 0.5) * step
    for b in range(n):
        with np.errstate(all='ignore'):
            image = np.nanmedian(cube[b * step:(b + 1) * step], axis=0)
        ok = sky & np.isfinite(image)
        if ok.sum() < min_spaxels:
            continue
        A, d = terms[ok], image[ok]
        for _ in range(3):
            c = np.linalg.lstsq(A, d, rcond=None)[0]
            r = d - A @ c
            keep = np.abs(r) < clip * 1.4826 * np.median(np.abs(r)) + 1e-12
            A, d = A[keep], d[keep]
        coeffs[b] = c
    good = np.isfinite(coeffs[:, 0])
    if good.sum() == 0:
        return model
    z = np.arange(nz)
    full = np.array([np.interp(z, centers[good], median_filter(coeffs[good, j], 3, mode='nearest'))
                     for j in range(terms.shape[-1])]).T
    return np.einsum('zj,yxj->zyx', full, terms).astype(np.float32)


def error_ratio(cube, err, sky, min_spaxels=50):
    """Per channel: scatter of the sky spaxels over their median ERR.

    *cube* is background-subtracted. NaN where a channel has too few
    spaxels.
    """
    with np.errstate(all='ignore'):
        values = np.where(np.isfinite(err[:, sky]) & (err[:, sky] > 0), cube[:, sky], np.nan)
        scatter = 1.4826 * np.nanmedian(
            np.abs(values - np.nanmedian(values, axis=1)[:, None]), axis=1)
        ratio = scatter / np.nanmedian(np.where(np.isfinite(values), err[:, sky], np.nan), axis=1)
    ratio[np.isfinite(values).sum(axis=1) < min_spaxels] = np.nan
    return ratio

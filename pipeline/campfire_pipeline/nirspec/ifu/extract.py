"""One spectrum per target from an IFU cube: the sum of the cube over an
aperture on the sky.

Apertures. Each target in ``observations.toml`` is a prior position; its
aperture is a circle (``radius``, arcsec) or an ellipse (``a``, ``b``
semi-axes in arcsec, ``pa`` of ``a`` in degrees east of north), centered on
that position. A target with neither gets the configured default radius
(0.25 arcsec). The cube's WCS is tied to the imaging in stage 2, so the
aperture goes where the target is in the imaging; it is not moved to a peak
in the cube, which would bias faint targets toward noise and pull an
aperture on a companion onto its brighter neighbor.

Weights. A spaxel's weight is the fraction of its area inside the aperture,
from a grid of ``oversample`` x ``oversample`` points per spaxel, so a small
aperture's area does not jump with its position on the grid.

Missing spaxels. A channel where some aperture spaxels have no data (a
rejected outlier, the edge of the footprint) would come out low. The sum
over the spaxels that have data is divided by the fraction of the target's
light they hold, taken from the white-light image of the cube inside the
aperture. A channel where that fraction is below ``min_coverage`` is left
NaN. The fraction is written as ``coverage``.

Errors. The quadrature sum of the weighted ERR, scaled like the flux. The
cube's spaxels are correlated (each detector pixel lands in several), and
that covariance is not included: the error of a sum over many spaxels is
an underestimate, which the user corrects as suits their measurement.

No aperture correction is applied: the flux is what falls in the aperture.
Nor is the spectrum scaled to the imaging, as for MSA spectra: on GS-3073
(PID 1216) the synthetic photometry of an r = 0.25 or 0.5 arcsec aperture is
1.00 to 1.17 times JADES DR5's in the same aperture (F277W to F444W), with
the prism and G395H within 1.5% of each other.
"""

import numpy as np

C_ANGSTROM = 2.99792458e18  # Angstrom / s
MJY_SR_TO_UJY = 1e12        # MJy -> uJy, after multiplying by the spaxel area in sr


def aperture(target, default_radius):
    """``(a, b, pa)``: semi-axes (arcsec) and position angle (deg E of N)."""
    if 'a' in target:
        return float(target['a']), float(target['b']), float(target.get('pa', 0.0))
    r = float(target.get('radius', default_radius))
    return r, r, 0.0


def aperture_weights(wcs, shape, ra, dec, a, b, pa, oversample=8):
    """Fraction of each spaxel of a (ny, nx) celestial grid inside the ellipse.

    The ellipse is centered on (*ra*, *dec*) with semi-axes *a* and *b*
    (arcsec), *a* at position angle *pa* (deg east of north). Offsets are
    measured on the tangent plane at the center, which is exact enough over
    a few arcsec.
    """
    ny, nx = shape
    x0, y0 = wcs.all_world2pix(ra, dec, 0)
    x0, y0 = float(x0), float(y0)
    reach = max(a, b) / (abs(wcs.proj_plane_pixel_scales()[0].value) * 3600) + 2
    xlo, xhi = max(int(np.floor(x0 - reach)), 0), min(int(np.ceil(x0 + reach)) + 1, nx)
    ylo, yhi = max(int(np.floor(y0 - reach)), 0), min(int(np.ceil(y0 + reach)) + 1, ny)
    weights = np.zeros(shape, np.float64)
    if xlo >= xhi or ylo >= yhi:
        return weights
    sub = (np.arange(oversample) + 0.5) / oversample - 0.5
    ys, xs = np.mgrid[ylo:yhi, xlo:xhi]
    full = (yhi - ylo, xhi - xlo, oversample, oversample)
    px = np.broadcast_to(xs[..., None, None] + sub[None, None, None, :], full).ravel()
    py = np.broadcast_to(ys[..., None, None] + sub[None, None, :, None], full).ravel()
    pra, pdec = wcs.all_pix2world(px, py, 0)
    east = ((pra - ra + 180) % 360 - 180) * np.cos(np.radians(dec)) * 3600
    north = (pdec - dec) * 3600
    t = np.radians(pa)
    along = east * np.sin(t) + north * np.cos(t)
    across = east * np.cos(t) - north * np.sin(t)
    inside = (along / a) ** 2 + (across / b) ** 2 <= 1
    frac = inside.reshape(yhi - ylo, xhi - xlo, oversample * oversample).mean(axis=2)
    weights[ylo:yhi, xlo:xhi] = frac
    return weights


def extract_spectrum(sci, err, wave, weights, spaxel_sr, min_coverage=0.8):
    """Sum *sci* (MJy/sr, (nwave, ny, nx)) over *weights*.

    Returns a dict of arrays: ``wave`` (um), ``fnu``, ``fnu_err`` (uJy),
    ``flam``, ``flam_err`` (erg/s/cm2/A) and ``coverage``.
    """
    w = weights
    inside = w > 0
    cube = sci[:, inside]                     # (nwave, n)
    ecube = err[:, inside]
    wi = w[inside]
    valid = np.isfinite(cube) & np.isfinite(ecube)
    with np.errstate(invalid='ignore', all='ignore'):
        white = np.nanmedian(np.where(valid, cube, np.nan), axis=0)
    profile = np.clip(np.nan_to_num(white), 0, None) * wi
    if profile.sum() <= 0:
        profile = wi.copy()                  # no light: the aperture's own area
    total = profile.sum()
    coverage = (valid * profile).sum(axis=1) / total
    flux = (np.where(valid, cube, 0) * wi).sum(axis=1)
    var = (np.where(valid, ecube, 0) * wi) ** 2
    with np.errstate(invalid='ignore', divide='ignore'):
        fnu = flux / coverage * spaxel_sr * MJY_SR_TO_UJY
        fnu_err = np.sqrt(var.sum(axis=1)) / coverage * spaxel_sr * MJY_SR_TO_UJY
    bad = ~(coverage >= min_coverage)
    fnu[bad] = np.nan
    fnu_err[bad] = np.nan
    lam_a = wave * 1e4
    to_flam = 1e-29 * C_ANGSTROM / lam_a ** 2
    return dict(wave=wave, fnu=fnu, fnu_err=fnu_err, flam=fnu * to_flam,
                flam_err=fnu_err * to_flam, coverage=coverage)

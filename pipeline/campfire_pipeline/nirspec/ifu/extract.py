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

The flux is what falls in the aperture. The spectrum file adds a point-source
aperture correction (``apcorr.py``), applied for targets set as point sources.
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


def slit_half_width(a, b, ap_pa, slit_pa):
    """Half the width across a slit at *slit_pa* of an ellipse (semi-axes *a*,
    *b* arcsec, *a* at *ap_pa*): the slit is as wide as the aperture."""
    d = np.radians(ap_pa - slit_pa)
    return float(np.hypot(a * np.sin(d), b * np.cos(d)))


def pseudo_slit_weights(wcs, shape, ra, dec, pa, half_width, oversample=8):
    """Fractional weights of the spaxels of a (ny, nx) grid in the bins of a
    pseudo-slit through (*ra*, *dec*) at position angle *pa* (deg east of
    north), *half_width* arcsec to each side.

    The bins are one spaxel long, the middle one centered on (*ra*, *dec*),
    and run as far as the grid does. Returns ``(pos, weights)``: the bins'
    centers along the slit in arcsec (positive toward *pa*) and an array
    (npos, ny, nx) of the fraction of each spaxel's area in each bin.
    """
    ny, nx = shape
    scale = abs(wcs.proj_plane_pixel_scales()[0].value) * 3600
    sub = (np.arange(oversample) + 0.5) / oversample - 0.5
    ys, xs = np.mgrid[:ny, :nx]
    full = (ny, nx, oversample, oversample)
    px = np.broadcast_to(xs[..., None, None] + sub[None, None, None, :], full).ravel()
    py = np.broadcast_to(ys[..., None, None] + sub[None, None, :, None], full).ravel()
    pra, pdec = wcs.all_pix2world(px, py, 0)
    east = ((pra - ra + 180) % 360 - 180) * np.cos(np.radians(dec)) * 3600
    north = (pdec - dec) * 3600
    t = np.radians(pa)
    along = east * np.sin(t) + north * np.cos(t)
    across = east * np.cos(t) - north * np.sin(t)
    k = np.floor(along / scale + 0.5).astype(int)
    inside = np.abs(across) <= half_width
    k0, k1 = k[inside].min(), k[inside].max()
    pos = np.arange(k0, k1 + 1) * scale
    spaxel = np.repeat(np.arange(ny * nx), oversample * oversample)
    weights = np.zeros((pos.size, ny * nx))
    np.add.at(weights, (k[inside] - k0, spaxel[inside]), 1.0 / oversample ** 2)
    return pos, weights.reshape(pos.size, ny, nx)


def pseudo_slit_spectrum(sci, err, weights, spaxel_sr, min_coverage=0.8):
    """The cube summed into the bins of a pseudo-slit (``pseudo_slit_weights``):
    ``(fnu, fnu_err)``, each (npos, nwave), in uJy per bin.

    As for an aperture (``extract_spectrum``): a bin's sum over the spaxels
    with data is divided by the fraction of the bin's area they cover, and a
    bin covered below *min_coverage* is NaN; errors are the quadrature sum,
    without covariance.
    """
    nw = sci.shape[0]
    w = weights.reshape(weights.shape[0], -1)
    s = sci.reshape(nw, -1)
    e = err.reshape(nw, -1)
    ok = np.isfinite(s) & np.isfinite(e)
    total = w.sum(axis=1)
    covered = w @ ok.T                       # (npos, nwave)
    frac = np.divide(covered, total[:, None], out=np.zeros_like(covered),
                     where=total[:, None] > 0)
    flux = w @ np.where(ok, s, 0.0).T
    var = (w ** 2) @ np.where(ok, e, 0.0).T ** 2
    to_ujy = spaxel_sr * 1e12
    good = frac >= min_coverage
    with np.errstate(invalid='ignore', divide='ignore'):
        fnu = np.where(good, flux / frac, np.nan) * to_ujy
        fnu_err = np.where(good, np.sqrt(var) / frac, np.nan) * to_ujy
    return fnu, fnu_err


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

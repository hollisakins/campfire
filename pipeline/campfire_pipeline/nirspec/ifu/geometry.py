"""Where each detector pixel of an IFU exposure falls on the sky.

Every step that works at the detector but needs a sky position (the source
mask lookup, the outlier model, the quick image used for registration) reads
it from here, so they all use the same slice WCS.
"""

import numpy as np


def detector_sky(model):
    """Slice index, RA, Dec and wavelength of every pixel of an NRS_IFU model.

    Returns ``(slicemap, ra, dec, lam)``, each the shape of the detector.
    ``slicemap`` is -1 and the others NaN outside the 30 slices.
    """
    import gwcs.wcstools
    from jwst.assign_wcs import nirspec

    shape = model.data.shape
    slicemap = np.full(shape, -1, np.int16)
    ra = np.full(shape, np.nan)
    dec = np.full(shape, np.nan)
    lam = np.full(shape, np.nan)
    for k, wcs in enumerate(nirspec.nrs_ifu_wcs(model)):
        x, y = gwcs.wcstools.grid_from_bounding_box(
            wcs.bounding_box, step=(1, 1), center=True)
        r, d, w = wcs(x, y)
        ok = np.isfinite(w)
        yi, xi = y[ok].astype(int), x[ok].astype(int)
        inside = (yi >= 0) & (yi < shape[0]) & (xi >= 0) & (xi < shape[1])
        yi, xi = yi[inside], xi[inside]
        slicemap[yi, xi] = k
        ra[yi, xi] = r[ok][inside]
        dec[yi, xi] = d[ok][inside]
        lam[yi, xi] = w[ok][inside]
    return slicemap, ra, dec, lam


def slice_position_angle(slicemap, ra, dec):
    """Position angle of the slices' long axis on the sky, in degrees east of
    north, in [0, 180).

    Each pixel's offset from the centroid of its own slice runs along the
    slice (3 arcsec) far more than across it (0.1 arcsec), so the principal
    axis of the pooled offsets is the slices' direction, whatever the
    telescope's roll.
    """
    on = slicemap >= 0
    k, r, d = slicemap[on], ra[on], dec[on]
    dec0 = np.deg2rad(np.nanmedian(d))
    east = np.zeros_like(r)
    north = np.zeros_like(d)
    for s in np.unique(k):
        sel = k == s
        east[sel] = (r[sel] - np.mean(r[sel])) * np.cos(dec0)
        north[sel] = d[sel] - np.mean(d[sel])
    cov = np.cov(np.vstack([east, north]))
    w, v = np.linalg.eigh(cov)
    e, n = v[:, np.argmax(w)]
    return float(np.degrees(np.arctan2(e, n)) % 180.0)

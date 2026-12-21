"""Where each detector pixel of an IFU exposure falls on the sky, and
where each spaxel and channel of a cube does.

Every step that works at the detector but needs a sky position (the source
mask lookup, the outlier model, the quick image used for registration) reads
it from here, so they all use the same slice WCS.

A cube's wavelengths are read with ``cube_wave`` and its sky WCS with
``cube_celestial``, never with ``WCS(header)`` alone: a prism cube's
wavelength axis is a table (``CTYPE3 = 'WAVE-TAB'``, values in the
``WCS-TABLE`` extension), and astropy cannot parse even the celestial axes
of such a header without the file it refers to.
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


def cube_wave(hdul, name='SCI'):
    """Wavelength of each channel of the cube in *hdul*, in micron.

    ``cube_build`` writes every cube's wavelengths to ``WCS-TABLE``, which is
    the only description of a non-linear axis; without it the axis is linear
    in the header of extension *name*.
    """
    import astropy.units as u

    header = hdul[name].header
    n = header['NAXIS3']
    unit = u.Unit(header.get('CUNIT3', 'um')).to(u.um)
    if 'WCS-TABLE' in hdul:
        wave = np.asarray(hdul['WCS-TABLE'].data['wavelength'][0], float).ravel()
        if wave.size != n:
            raise ValueError(f"WCS-TABLE has {wave.size} wavelengths for {n} channels")
        return wave * unit
    return (header['CRVAL3'] + (np.arange(n) + 1 - header['CRPIX3']) * header['CDELT3']) * unit


def cube_celestial(hdul, name='SCI'):
    """The celestial WCS of extension *name* of the cube in *hdul*."""
    from astropy.wcs import WCS

    return WCS(hdul[name].header, hdul).celestial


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

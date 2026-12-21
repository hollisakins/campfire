"""The source mask of an IFU observation: an image on the sky that says where
sources are, built before any cube exists.

Why at stage 2. The per-slice background (``slicebg.py``) works on detector
frames and must not see source light, so the mask is needed before the cube.
Each detector pixel has a sky position from the slice WCS, and the mask is
looked up there.

Where sources come from, in order:

1. **Imaging**, when the field has mosaics (``[nirspec.ifu.source_mask]
   .filters``): an inverse-variance stack of them is smoothed, normalized to
   unit clipped rms and thresholded. This finds sources the IFU data are too
   shallow to show and sources at the edge of the field (on QSO1a an edge-on
   galaxy at the corner of the cube that a detection on the cube missed).
2. **The observation's targets** (``observations.toml``): a circle at each
   prior position, whether or not anything is detected there.
3. **The IFU data**, only when there is no imaging: a detection on the quick
   white-light image.

The mask is grown, since the IFU PSF is broader than NIRCam's.

Registration. The IFU WCS is off from the imaging frame by up to a few
tenths of an arcsecond (0.15 arcsec on QSO1a, 0.24 on GS-3073). The imaging
is the astrometric reference: the offset is measured by correlating the
smoothed reddest image with a quick white-light image of the IFU data, over
a grid of shifts, and stage 2 corrects the WCS of every calibrated frame by
it (``stage2.shift_wcs``), so the cube is built in the imaging frame. The
mask, the detections and the targets stay in the imaging frame. The
measured offset (``CFSHFTX``/``Y``) is what remained in the frames the
quick image was made from; ``CFWCSDX``/``Y`` is the total correction the
frames should carry, the earlier one plus that.

When the correlation cannot be trusted (a faint continuum, a crowded
field), the offset can be set by hand instead (``offset``, east and north):
the offset of the IFU WCS from the imaging as the frames come out of the
calibration, e.g. from a line's peak in the cube against the source's
imaging position. It is the total, not an increment: re-running gives the
same correction.

The quick white-light image needs no cube: within a slice a detector row is
one position along the slice, so the median along the row of the
sky-subtracted frame is one sample of the sky at that position, robust to
cosmic rays. The samples of all exposures are averaged on a grid of
``coarse`` arcsec.

The file (``<obs>_srcmask.fits``) holds ``MASK`` (1 = source), ``DETECT``
(the detection image in units of its rms), ``WHITE`` (the IFU image) and
``FOOTPRINT``, all on one north-up grid; stage 3 resamples ``MASK`` into the
cube.
"""

import os

import numpy as np
from astropy.io import fits
from astropy.stats import sigma_clipped_stats
from astropy.wcs import WCS
from scipy import ndimage

from campfire_pipeline.common.io import log

# Approximate half-power wavelength ranges (um) of NIRCam filters, to pick
# the IFU wavelengths compared with an image during registration.
FILTER_RANGES = {
    'f070w': (0.62, 0.78), 'f090w': (0.80, 1.00), 'f115w': (1.01, 1.28),
    'f150w': (1.33, 1.67), 'f200w': (1.76, 2.23), 'f277w': (2.42, 3.13),
    'f356w': (3.14, 3.98), 'f410m': (3.86, 4.30), 'f444w': (3.88, 4.98),
}


def sky_grid(ra, dec, scale, pad):
    """A north-up tangent-plane grid covering the points (*ra*, *dec*).

    *scale* and *pad* are in arcsec. Returns ``(wcs, shape)``.
    """
    ra, dec = np.asarray(ra), np.asarray(dec)
    ra0 = 0.5 * (np.nanmin(ra) + np.nanmax(ra))
    dec0 = 0.5 * (np.nanmin(dec) + np.nanmax(dec))
    half_x = 0.5 * (np.nanmax(ra) - np.nanmin(ra)) * np.cos(np.radians(dec0)) * 3600 + pad
    half_y = 0.5 * (np.nanmax(dec) - np.nanmin(dec)) * 3600 + pad
    nx, ny = (2 * int(np.ceil(half / scale)) for half in (half_x, half_y))
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ['RA---TAN', 'DEC--TAN']
    wcs.wcs.crval = [ra0, dec0]
    wcs.wcs.crpix = [nx / 2 + 0.5, ny / 2 + 0.5]
    wcs.wcs.cdelt = [-scale / 3600, scale / 3600]
    return wcs, (ny, nx)


def row_samples(residual, slicemap, ra, dec, min_pixels=50):
    """One robust sky sample per detector row of each slice.

    *residual* is the sky-subtracted frame with unwanted pixels NaN. Returns
    ``(ra, dec, value)`` arrays.
    """
    out = []
    for k in np.unique(slicemap[slicemap >= 0]):
        rows = np.nonzero((slicemap == k).any(axis=1))[0]
        for y in rows:
            sel = (slicemap[y] == k) & np.isfinite(residual[y])
            if sel.sum() < min_pixels:
                continue
            out.append((np.median(ra[y, sel]), np.median(dec[y, sel]),
                        np.median(residual[y, sel])))
    return np.array(out).T if out else np.empty((3, 0))


def bin_samples(wcs, shape, ra, dec, value):
    """Mean of the samples falling in each pixel of the grid (NaN if none)."""
    x, y = wcs.all_world2pix(ra, dec, 0)
    xi, yi = np.round(x).astype(int), np.round(y).astype(int)
    ok = (xi >= 0) & (xi < shape[1]) & (yi >= 0) & (yi < shape[0]) & np.isfinite(value)
    total = np.zeros(shape)
    count = np.zeros(shape)
    np.add.at(total, (yi[ok], xi[ok]), value[ok])
    np.add.at(count, (yi[ok], xi[ok]), 1)
    with np.errstate(invalid='ignore'):
        return np.where(count > 0, total / np.maximum(count, 1), np.nan)


def normalize(image):
    """*image* minus its clipped median, in units of its clipped rms."""
    _, median, rms = sigma_clipped_stats(image[np.isfinite(image)], sigma=2.5)
    return (image - median) / rms if rms > 0 else image - median


def segment(snr, threshold, npixels):
    """Pixels of connected regions of at least *npixels* above *threshold*."""
    labels, n = ndimage.label(np.nan_to_num(snr, nan=-np.inf) > threshold)
    if n == 0:
        return np.zeros(snr.shape, bool)
    sizes = ndimage.sum(np.ones(snr.shape), labels, np.arange(1, n + 1))
    return np.isin(labels, 1 + np.nonzero(sizes >= npixels)[0])


def grow(mask, pixels):
    """*mask* dilated by a disk of radius *pixels*."""
    r = int(round(pixels))
    if r <= 0:
        return mask
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
    return ndimage.binary_dilation(mask, structure=np.hypot(xx, yy) <= r)


def block_mean(image, factor):
    """*image* averaged in blocks of *factor* pixels (shape must divide)."""
    ny, nx = image.shape
    return image.reshape(ny // factor, factor, nx // factor, factor).mean(axis=(1, 3))


def register(reference, white, factor, max_shift):
    """Shift of *reference* (fine grid) that best matches *white* (coarse).

    The two are on the same sky grid, *white* coarser by *factor*. Shifts of
    up to *max_shift* fine pixels are tried in both axes. Returns
    ``(dy, dx, correlation at zero shift, best correlation)``: the reference
    moved by (dy, dx) fine pixels lines up with the IFU image.
    """
    valid = np.isfinite(white)
    if valid.sum() < 20:
        return 0, 0, np.nan, np.nan
    reference = np.nan_to_num(reference)
    best = (-np.inf, 0, 0)
    zero = np.nan
    for dy in range(-max_shift, max_shift + 1):
        for dx in range(-max_shift, max_shift + 1):
            moved = block_mean(ndimage.shift(reference, (dy, dx), order=0, mode='nearest'), factor)
            c = np.corrcoef(moved[valid], white[valid])[0, 1]
            if dy == 0 and dx == 0:
                zero = c
            if np.isfinite(c) and c > best[0]:
                best = (c, dy, dx)
    return best[1], best[2], zero, best[0]


def read_on_grid(path, wcs, shape):
    """The image in *path* interpolated onto the grid (NaN off the image)."""
    yy, xx = np.mgrid[:shape[0], :shape[1]]
    ra, dec = wcs.all_pix2world(xx, yy, 0)
    with fits.open(path, memmap=True) as hdul:
        hdu = hdul['SCI'] if 'SCI' in hdul else next(h for h in hdul if h.data is not None)
        mx, my = WCS(hdu.header).celestial.all_world2pix(ra, dec, 0)
        ny, nx = hdu.data.shape
        x0, x1 = max(int(np.nanmin(mx)) - 2, 0), min(int(np.nanmax(mx)) + 3, nx)
        y0, y1 = max(int(np.nanmin(my)) - 2, 0), min(int(np.nanmax(my)) + 3, ny)
        if x1 <= x0 or y1 <= y0:
            return np.full(shape, np.nan, np.float32)
        sub = np.array(hdu.data[y0:y1, x0:x1], dtype=np.float32)
    out = ndimage.map_coordinates(np.nan_to_num(sub), [my - y0, mx - x0], order=1,
                                  mode='constant', cval=np.nan)
    covered = ndimage.map_coordinates(np.isfinite(sub).astype(np.float32),
                                      [my - y0, mx - x0], order=1, mode='constant', cval=0)
    return np.where(covered > 0.99, out, np.nan).astype(np.float32)


def detection_image(images, errors, smooth):
    """Inverse-variance stack of *images*, smoothed (pixels) and normalized."""
    num = sum(np.nan_to_num(im / er ** 2) for im, er in zip(images, errors))
    den = sum(np.nan_to_num(1 / er ** 2) for er in errors)
    with np.errstate(invalid='ignore', divide='ignore'):
        stack = np.where(den > 0, num / np.sqrt(den), np.nan)
    covered = np.isfinite(stack)
    det = ndimage.gaussian_filter(np.nan_to_num(stack), smooth)
    return np.where(covered, normalize(np.where(covered, det, np.nan)), np.nan)


def build_source_mask(samples, images, targets, settings, prior=(0.0, 0.0)):
    """Assemble the mask from the IFU samples, the imaging and the targets.

    Parameters
    ----------
    samples : dict
        ``{'ra', 'dec', 'value'}``: row samples of every exposure, and
        ``{'ra_all', 'dec_all'}``: positions of all of them (the footprint),
        whatever their wavelength coverage.
    images : list of (filter, sci path, err path)
        Imaging of the field, possibly empty.
    targets : list of dict
        The observation's targets (``ra``, ``dec``, optional ``mask_radius``).
    settings : dict
        ``[nirspec.ifu.source_mask]``.
    prior : (float, float)
        Correction (arcsec east, north) the frames of *samples* already
        carry; the new offset is added to it.

    Returns an ``astropy.io.fits.HDUList``.
    """
    fine = settings['scale']
    factor = int(round(settings['coarse'] / fine))
    coarse = fine * factor
    wcs, shape = sky_grid(samples['ra_all'], samples['dec_all'], fine, settings['pad'])
    shape = tuple(factor * int(np.ceil(n / factor)) for n in shape)
    cwcs = wcs.deepcopy()
    cwcs.wcs.crpix = (wcs.wcs.crpix - 0.5) / factor + 0.5
    cwcs.wcs.cdelt = wcs.wcs.cdelt * factor
    cshape = (shape[0] // factor, shape[1] // factor)

    white = bin_samples(cwcs, cshape, samples['ra'], samples['dec'], samples['value'])
    foot_c = np.isfinite(bin_samples(cwcs, cshape, samples['ra_all'], samples['dec_all'],
                                     np.ones(len(samples['ra_all']))))
    foot = np.kron(foot_c, np.ones((factor, factor), bool))
    white = np.where(foot_c, white, np.nan)

    offset = settings.get('offset') or ()
    dy = dx = 0
    corr0 = corr = np.nan
    source = 'targets'
    det = np.full(shape, np.nan, np.float32)
    mask = np.zeros(shape, bool)
    if images:
        sci = [read_on_grid(s, wcs, shape) for _, s, _ in images]
        err = [read_on_grid(e, wcs, shape) for _, _, e in images]
        sci = [im - sigma_clipped_stats(im[np.isfinite(im)], sigma=2.5)[1] for im in sci]
        det = detection_image(sci, err, settings['smooth'] / fine)
        mask = segment(det, settings['threshold'], settings['npixels'])
        source = 'imaging'
        if settings['register'] and not offset:
            reference = ndimage.gaussian_filter(np.nan_to_num(sci[-1]),
                                                settings['psf_sigma'] / fine)
            dy, dx, corr0, corr = register(reference, white, factor,
                                           int(round(settings['max_shift'] / fine)))
            if not (np.isfinite(corr) and corr >= settings['min_correlation']):
                log(f"source mask: registration rejected (correlation {corr:.2f} "
                    f"< {settings['min_correlation']}); no shift applied")
                dy = dx = 0
    elif settings['detect_ifu']:
        snr = normalize(white)
        mask = np.kron(segment(snr, settings['threshold'], settings['npixels_ifu']),
                       np.ones((factor, factor), bool))
        det = np.kron(snr, np.ones((factor, factor))).astype(np.float32)
        source = 'ifu'

    if offset:
        # Set against the frames as calibrated: frames that already carry
        # *prior* put a source that much further off.
        east, north = float(offset[0]) + float(prior[0]), float(offset[1]) + float(prior[1])
        log(f"source mask: IFU WCS offset set by hand, {float(offset[0]):+.3f}\" east "
            f"{float(offset[1]):+.3f}\" north")
    else:
        # (dy, dx) moves the imaging onto the IFU data: the IFU WCS puts a
        # source that far from its imaging position, so the frames are
        # corrected by the opposite.
        east, north = -dx * fine, dy * fine

    if source == 'ifu' and (east or north):
        # Detections on the quick image are where the IFU WCS puts them:
        # move them by the correction, into the frame the targets are in.
        move = (-north / fine, east / fine)
        mask = ndimage.shift(mask.astype(np.uint8), move, order=0, cval=0) > 0
        det = ndimage.shift(det, move, order=0, cval=np.nan).astype(np.float32)

    # Targets are prior positions in the imaging frame, like the detections.
    yy, xx = np.mgrid[:shape[0], :shape[1]]
    for t in targets:
        tx, ty = wcs.all_world2pix(t['ra'], t['dec'], 0)
        radius = t.get('mask_radius', settings['target_radius'])
        mask |= np.hypot(xx - tx, yy - ty) <= radius / fine
    mask = grow(mask, settings['grow'] / fine)
    header = wcs.to_header()
    header['CFMSKSRC'] = (source, 'where the detections come from')
    header['CFMSKFLT'] = (','.join(f for f, _, _ in images), 'images stacked for detection')
    header['CFSHFTX'] = (east, '[arcsec] IFU WCS offset from imaging, east')
    header['CFSHFTY'] = (north, '[arcsec] IFU WCS offset from imaging, north')
    header['CFWCSDX'] = (float(prior[0]) - east, '[arcsec] correction to the IFU WCS, east')
    header['CFWCSDY'] = (float(prior[1]) - north, '[arcsec] correction to the IFU WCS, north')
    header['CFSHFTMN'] = (bool(offset), 'offset set by hand, not measured')
    header['CFSHFTC0'] = (float(np.nan_to_num(corr0)), 'correlation with the IFU image, no shift')
    header['CFSHFTC1'] = (float(np.nan_to_num(corr)), 'correlation at the adopted shift')
    header['CFMSKFRC'] = (float(mask[foot].mean()) if foot.any() else 0.0,
                          'fraction of the footprint masked')
    cheader = cwcs.to_header()
    return fits.HDUList([
        fits.PrimaryHDU(header=header),
        fits.ImageHDU(mask.astype(np.uint8), header=header, name='MASK'),
        fits.ImageHDU(det.astype(np.float32), header=header, name='DETECT'),
        fits.ImageHDU(foot.astype(np.uint8), header=header, name='FOOTPRINT'),
        fits.ImageHDU(white.astype(np.float32), header=cheader, name='WHITE'),  # frames' WCS before this correction
    ])


class SourceMask:
    """Lookup of a written source mask at sky positions."""

    def __init__(self, path):
        with fits.open(path) as hdul:
            self.mask = hdul['MASK'].data > 0
            self.wcs = WCS(hdul['MASK'].header)
        self.path = path

    def __call__(self, ra, dec):
        """True where (*ra*, *dec*) falls on a source. NaN positions are False."""
        ra, dec = np.asarray(ra), np.asarray(dec)
        out = np.zeros(ra.shape, bool)
        ok = np.isfinite(ra) & np.isfinite(dec)
        x, y = self.wcs.all_world2pix(ra[ok], dec[ok], 0)
        xi, yi = np.round(x).astype(int), np.round(y).astype(int)
        inside = (xi >= 0) & (xi < self.mask.shape[1]) & (yi >= 0) & (yi < self.mask.shape[0])
        hit = np.zeros(xi.shape, bool)
        hit[inside] = self.mask[yi[inside], xi[inside]]
        out[ok] = hit
        return out


def find_images(field, filters, root, pixel_scale='30mas', tile='full'):
    """``(filter, sci, err)`` for each of *filters* the field has a mosaic of,
    in the order given (the last is the registration reference)."""
    from campfire_layout import Scope, dir_for

    found = []
    for filt in filters:
        folder = dir_for('nircam_mosaic', Scope(field=field, filt=filt), root=root)
        stem = os.path.join(str(folder), f'mosaic_nircam_{filt}_{field}_{pixel_scale}_{tile}')
        if os.path.exists(stem + '_sci.fits') and os.path.exists(stem + '_err.fits'):
            found.append((filt, stem + '_sci.fits', stem + '_err.fits'))
    return found

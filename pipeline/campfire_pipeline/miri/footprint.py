"""The part of a MIRI exposure that sees the sky, for the field exposure maps.

An exposure's ``S_REGION`` is the outline of the whole array, about half
again the area the imaging reduction keeps: it takes in the four-quadrant
coronagraph fields, and inside the imager and Lyot fields the occulting spot,
its support bar and the masked strips along the field edges. The rectangles of
``constants.regions`` leave those in too (a quarter of the Lyot rectangle is
not science). So the footprint is taken pixel by pixel:

    a pixel counts when the calibration does not flag it ``NON_SCIENCE``,
    ``NO_FLAT_FIELD`` or ``REFERENCE_PIXEL``, and it lies inside
    ``constants.regions`` less the margin the ``edge`` step flagged.

Those flags come from the reference files, not from the exposure, so the
footprint does not change as later steps flag cosmic rays, bad pixels or
reviewer masks. The mask is put on the map through the exposure's own WCS:
each map pixel is sampled at a few points, each point looked up on the
detector, and the pixel counts when most of its points land on science pixels.
"""

import re

import numpy as np

from campfire_pipeline.miri import constants

# stdatamodels.jwst.datamodels.dqflags.pixel values
NON_SCIENCE = 2 ** 9
NO_FLAT_FIELD = 2 ** 18
REFERENCE_PIXEL = 2 ** 31
_NOT_SCIENCE = NON_SCIENCE | NO_FLAT_FIELD | REFERENCE_PIXEL

_MAX_OVERSAMPLE = 4


def edge_margin(stamp):
    """``(rows, columns)`` from a ``CFP_EDGE`` stamp; zeros when absent."""
    out = []
    for key in ('rows', 'columns'):
        m = re.search(rf'{key}=(\d+)', str(stamp or ''))
        out.append(int(m.group(1)) if m else 0)
    return tuple(out)


def science_mask(dq, subarray='FULL', rows=0, columns=0):
    """True on the detector pixels that count toward the footprint."""
    from campfire_pipeline.miri.steps.edge import edge_mask
    dq = np.asarray(dq).astype(np.uint32)
    keep = constants.region_mask(dq.shape, subarray)
    keep &= ~edge_mask(dq.shape, subarray, rows, columns)
    keep &= (dq & np.uint32(_NOT_SCIENCE)) == 0
    return keep


def coverage(mask, to_detector, to_sky, grid_wcs, shape):
    """The map pixels of ``grid_wcs`` (array ``shape``) that ``mask`` covers.

    ``to_sky(x, y)`` and ``to_detector(ra, dec)`` are the exposure's WCS in
    zero-indexed detector pixels (``to_detector`` may return NaN off the
    array). Returns a float32 image of 0 and 1.
    """
    from astropy.wcs.utils import proj_plane_pixel_scales

    out = np.zeros(shape, np.float32)
    ny, nx = mask.shape
    # the window of the map the array can reach
    t = np.linspace(0, 1, 16)
    xs = np.concatenate([t * nx, np.full(16, nx), t * nx, np.zeros(16)]) - 0.5
    ys = np.concatenate([np.zeros(16), t * ny, np.full(16, ny), t * ny]) - 0.5
    ra, dec = to_sky(xs, ys)
    gx, gy = grid_wcs.all_world2pix(np.asarray(ra), np.asarray(dec), 0)
    x0 = max(int(np.floor(np.nanmin(gx))) - 1, 0)
    x1 = min(int(np.ceil(np.nanmax(gx))) + 2, shape[1])
    y0 = max(int(np.floor(np.nanmin(gy))) - 1, 0)
    y1 = min(int(np.ceil(np.nanmax(gy))) + 2, shape[0])
    if x1 <= x0 or y1 <= y0:
        return out

    cell = float(np.mean(proj_plane_pixel_scales(grid_wcs))) * 3600.0
    n = int(np.clip(np.ceil(cell / constants.PIXEL_SCALE_ARCSEC),
                    1, _MAX_OVERSAMPLE))
    sub = (np.arange(n) + 0.5) / n - 0.5
    px = (np.arange(x0, x1)[:, None] + sub[None, :]).ravel()
    py = (np.arange(y0, y1)[:, None] + sub[None, :]).ravel()
    PX, PY = np.meshgrid(px, py)
    ra, dec = grid_wcs.all_pix2world(PX.ravel(), PY.ravel(), 0)
    dx, dy = to_detector(ra, dec)
    dx, dy = np.asarray(dx, float), np.asarray(dy, float)
    ok = np.isfinite(dx) & np.isfinite(dy)
    ix = np.rint(np.where(ok, dx, -1)).astype(int)
    iy = np.rint(np.where(ok, dy, -1)).astype(int)
    ok &= (ix >= 0) & (ix < nx) & (iy >= 0) & (iy < ny)
    hit = np.zeros(ok.shape, bool)
    hit[ok] = mask[iy[ok], ix[ok]]
    frac = hit.reshape(y1 - y0, n, x1 - x0, n).mean(axis=(1, 3))
    out[y0:y1, x0:x1] = frac > 0.5
    return out


def exposure_coverage(path, grid_wcs, shape):
    """Footprint of one calibrated exposure on the map, or ``None`` when the
    file has no solved WCS (the caller then falls back to ``S_REGION``)."""
    from astropy.io import fits
    from jwst import datamodels

    with fits.open(path, memmap=False) as hdul:
        if 'ASDF' not in hdul or 'DQ' not in hdul:
            return None
        stamp = hdul[0].header.get('CFP_EDGE')
    with datamodels.open(path) as model:
        wcs = model.meta.wcs
        if wcs is None:
            return None
        rows, columns = edge_margin(stamp)
        mask = science_mask(model.dq, model.meta.subarray.name, rows, columns)

        def to_detector(ra, dec):
            return wcs.invert(ra, dec, with_bounding_box=True)

        def to_sky(x, y):
            return wcs(x, y, with_bounding_box=False)

        return coverage(mask, to_detector, to_sky, grid_wcs, shape)

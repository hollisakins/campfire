"""The full-depth source mask of a filter, for ``superbg``'s ``mask_file``.

``superbg`` finds sources in each exposure and in each visit's mosaic; the
field's finished mosaic is deeper than either and shows faint sources neither
does, whose light then stays in the templates of the exposures around them.
``cfpipe miri srcmask`` copies the source masks of a filter's mosaic tiles
(the ``_srcmask`` the combine writes, nonzero where its background step
masked) into ``<mask_dir>/srcmask/<filter>/``, one compressed file per tile,
for ``mask_file = "srcmask/<filter>/*.fits"``. It is run by hand: the
mosaics' masks must be inspected first, and a new mask file changes the pools
of every exposure it lands on (``superbg`` rebuilds those visits).
"""

import glob
import os

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS

from campfire_pipeline.common.io import log


def tile_masks(field, filt, pixel_scale=None):
    """The ``_srcmask`` files of a filter's mosaic tiles (not epoch aliases),
    of one pixel scale (e.g. ``"60mas"``; None: all)."""
    found = sorted(glob.glob(os.path.join(field.filter_dir(filt),
                                          'mosaic_*_srcmask.fits')))
    return [f for f in found if not os.path.islink(f)
            and (pixel_scale is None or f'_{pixel_scale}_' in
                 os.path.basename(f))]


def build(field, filt, source=None, pixel_scale=None):
    """Write the mask files of ``filt`` from the mosaic tiles of ``source``
    (default: ``filt``). Returns ``(directory, paths written)``; files left
    there from an earlier run whose tile is gone are removed."""
    source = source or filt
    tiles = tile_masks(field, source, pixel_scale)
    if not tiles:
        raise FileNotFoundError(
            f"srcmask: no mosaic source masks for {source} in "
            f"{field.filter_dir(source)}; run the combine first")
    out_dir = os.path.join(field.mask_dir, 'srcmask', filt)
    os.makedirs(out_dir, exist_ok=True)
    written = []
    for tile in tiles:
        with fits.open(tile, memmap=True) as h:
            hdu = next(x for x in h if x.data is not None and x.data.ndim == 2)
            mask = (np.asarray(hdu.data) != 0).astype(np.uint8)
            hdr = WCS(hdu.header).celestial.to_header()
        hdr['SRCFILT'] = (source.upper(), 'filter of the mosaic masked')
        hdr['SRCFILE'] = (os.path.basename(tile)[:68], 'mosaic source mask')
        path = os.path.join(out_dir, os.path.basename(tile))
        tmp = path + '.tmp'
        fits.HDUList([fits.PrimaryHDU(),
                      fits.CompImageHDU(mask, header=hdr, name='MASK',
                                        compression_type='RICE_1')]
                     ).writeto(tmp, overwrite=True)
        os.replace(tmp, path)
        log(f"srcmask {filt}: {os.path.basename(tile)}, "
            f"{mask.mean():.1%} masked")
        written.append(path)
    for old in glob.glob(os.path.join(out_dir, '*_srcmask.fits')):
        if old not in written:
            os.remove(old)
            log(f"srcmask {filt}: removed {os.path.basename(old)} (no tile)")
    return out_dir, written

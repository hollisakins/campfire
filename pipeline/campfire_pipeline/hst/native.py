"""A canonical HST file as the calibration program wrote it, for HST's tools.

The canonical file holds surface brightness and a JWST-convention ``DQ``
(``hst/steps/calibrate.py``). AstroDrizzle's cosmic-ray rejection and the
ACS trail finder are written for calibrated HST files: electrons (or
electrons per second) with their sky, one ``ERR``, the 16-bit ``DQ``.
:func:`write_native` makes such a file from a canonical one, for a step to
run a tool on in its work directory; :func:`set_native_bit` takes a tool's
flags back into the canonical file. The canonical file is never handed to a
tool.

The conversion is the inverse of calibrate's (``SCI / PHOTMJSR``, times the
exposure time for a CCD), so the copy equals the calibration program's
output to float32 rounding. A background the ``bkg`` step has subtracted and
recorded (``BKGLEVEL``, MJy/sr) is added back: the tools' noise models need
the counts with their sky.
"""

import os

import numpy as np
from astropy.io import fits

from campfire_pipeline.hst.constants import CAMERAS
from campfire_pipeline.hst.steps.calibrate import (
    DQ_DO_NOT_USE, NATIVE_DQ, dq_from_native)

BKG_KEY = 'BKGLEVEL'
_TABLES = ('WCSDVARR', 'D2IMARR')


def native_name(canonical, camera):
    """File name of the native copy: the calibration program's suffix after
    the detector's name, which the tools read the file type from."""
    root = os.path.basename(canonical).removesuffix('.fits')
    return f'{root}_{camera.calibrated_suffix}.fits'


def write_native(canonical, out_dir):
    """Write the native copy of *canonical* into *out_dir*; return its path."""
    with fits.open(canonical, memmap=False) as hdul:
        primary = hdul[0].header.copy()
        camera = CAMERAS[str(primary['CFINSTR']).strip().lower()]
        header = hdul['SCI'].header.copy()
        unit = str(header['CFNATIVE'])
        factor = float(header['PHOTMJSR'])
        scale = (1.0 if unit == 'ELECTRONS/S' else float(primary['EXPTIME'])) \
            / factor
        level = float(header.get(BKG_KEY, 0.0))
        sci = (np.asarray(hdul['SCI'].data, dtype=np.float64) + level) * scale
        err = np.asarray(hdul['ERR'].data, dtype=np.float64) * scale
        header['BUNIT'] = unit
        for key in (BKG_KEY, 'S_REGION', 'PHOTMJSR', 'PIXAR_SR', 'PIXAR_A2',
                    'CFNATIVE'):
            header.remove(key, ignore_missing=True)
        new = fits.HDUList([
            fits.PrimaryHDU(header=primary),
            fits.ImageHDU(sci.astype(np.float32), header, name='SCI', ver=1),
            fits.ImageHDU(err.astype(np.float32), name='ERR', ver=1),
            fits.ImageHDU(np.asarray(hdul[NATIVE_DQ].data, dtype=np.int16),
                          name='DQ', ver=1)])
        for hdu in hdul[1:]:
            if hdu.name == 'TIME' or hdu.name in _TABLES:
                new.append(fits.ImageHDU(hdu.data, hdu.header.copy(),
                                         name=hdu.name, ver=hdu.ver))
        new[0].header['NEXTEND'] = len(new) - 1
        out = os.path.join(out_dir, native_name(canonical, camera))
        new.writeto(out, overwrite=True)
    return out


def set_native_bit(canonical, bit, mask, header_updates=None):
    """Set HST ``DQ`` bit *bit* of *canonical* exactly where *mask* is true,
    clearing it elsewhere, and bring the canonical ``DQ`` in line; return the
    number of pixels set. *header_updates* go on the primary header. One
    write, through a temporary file."""
    tmp = f'{canonical.removesuffix(".fits")}.tmp.fits'
    try:
        with fits.open(canonical, memmap=False) as hdul:
            camera = CAMERAS[str(hdul[0].header['CFINSTR']).strip().lower()]
            native = np.asarray(hdul[NATIVE_DQ].data).astype(np.int64)
            mask = np.asarray(mask, dtype=bool)
            if mask.shape != native.shape:
                raise RuntimeError(
                    f'mask shape {mask.shape} does not match '
                    f'{os.path.basename(canonical)} {native.shape}')
            dq = np.asarray(hdul['DQ'].data, dtype=np.uint32)
            # Unusable for a reason the calibrated DQ does not give: flagged
            # with nothing in it to say why, or a sample that is not valid
            # (which a bit cleared here may have been the only word of).
            sci, err = hdul['SCI'].data, hdul['ERR'].data
            other = (((dq & DQ_DO_NOT_USE) != 0) & (
                (native & ~np.int64(camera.tolerated_bits)) == 0)
                | ~np.isfinite(sci) | ~np.isfinite(err) | (err <= 0))
            if 'TIME' in hdul:
                other |= ~(hdul['TIME'].data > 0)
            native = (native & ~np.int64(bit)) | (mask * np.int64(bit))
            hdul[NATIVE_DQ].data = native.astype(np.int16)
            hdul['DQ'].data = dq_from_native(native, camera.tolerated_bits,
                                             other)
            for key, value in (header_updates or {}).items():
                hdul[0].header[key] = value
            hdul.writeto(tmp, overwrite=True)
        os.replace(tmp, canonical)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    return int(mask.sum())

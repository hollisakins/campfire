"""The exposure adapter: the one seam between an instrument and the mosaic code.

The shared drizzle and outlier code needs, per detector chip of an exposure:
calibrated pixels in a defined unit, a variance model, a good-pixel mask, a way
to map pixels to the sky, and a little identity and timing metadata. An
instrument module supplies those by implementing :class:`Detector`; nothing in
``campfire_pipeline.imaging`` then needs to know the instrument's file layout,
DQ bit meanings, WCS representation or units.

One ``Detector`` is one detector chip of one exposure: one Roman WFI detector
file, one NIRCam or MIRI exposure file.

The mosaic drizzle and the outlier pass read every instrument's files through
here. NIRCam's and MIRI's canonical files are JWST datamodels
(``imaging/jwstdetector.py`` is their adapter), and the align code reads them as
such. A file says what it is in its primary header: ``CFINSTR`` names an
instrument registered in :data:`ADAPTERS`, and a file without it is a JWST
datamodel (:func:`adapter_for`). The shared align and combine code is written
against file paths, so the two entry points are path-based:

* :func:`open_detectors` turns a list of paths into chips for the drizzle and the
  outlier pass (``None`` for JWST files, unless asked for with ``jwst=True``);
* :func:`model_io` returns the class the align, mask and preview code opens an
  exposure with, and the function that refreshes its FITS WCS keywords:
  ``jwst.datamodels.ImageModel`` and ``update_fits_wcsinfo`` for a JWST file,
  the adapter's own pair otherwise.

Unit convention handed to the mosaic code: ``sci`` is a **surface brightness**
(MJy/sr), already sky-subtracted if the instrument subtracts sky per exposure,
and scaled with the exposure's own zeropoint. Surface brightness does not change
with the output pixel size, so the drizzle needs no flux rescaling.

Variance convention: three non-negative components in the square of the ``sci``
unit. ``var_rnoise`` is the background-limited term (read noise, sky, dark) and
sets the drizzle weight under ``weight_type='ivm'``; ``var_poisson`` is the
source term; ``var_flat`` the flat-field term. An instrument that has only one
error array splits it. A component may
carry non-finite values where it is undefined; the drizzle masks each component
separately.
"""

from dataclasses import dataclass
from typing import Optional, Protocol, runtime_checkable

import numpy as np


@dataclass
class DetectorArrays:
    """Pixel arrays of one chip, all of the chip's shape ``(ny, nx)``."""
    sci: np.ndarray           # float32 surface brightness
    var_rnoise: np.ndarray    # float32, background-limited variance
    var_poisson: np.ndarray   # float32, source variance
    var_flat: np.ndarray      # float32, flat-field variance
    good: np.ndarray          # bool, True where the pixel may be used


@runtime_checkable
class Detector(Protocol):
    """What the mosaic code needs to know about one chip of one exposure."""

    key: str                  # stable identity, unique within a mosaic's inputs
    path: str                 # file the chip lives in
    instrument: str           # token used in product names, e.g. 'romanwfi'
    filter: str
    exptime: float            # seconds, weights 'exptime' drizzles
    xposure: float            # seconds counted in the exposure-time map
    shape: tuple              # (ny, nx)
    pixel_area_arcsec2: float  # nominal native pixel area

    def load(self) -> DetectorArrays:
        """Read the pixel arrays. Called once per drizzle pass."""

    def pixel_to_world(self, x, y):
        """0-indexed pixel coordinates to ``(ra, dec)`` in degrees, with the
        instrument's full distortion model. Must accept arrays."""

    def provenance(self) -> dict:
        """One row of the mosaic's input table (scalars and short strings)."""

    # Optional, a static method: ``mosaic_header(chips) -> (primary, sci)``,
    # two lists of ``(keyword, value, comment)`` the mosaic writer adds to the
    # primary and the SCI header: the instrument's identity as its archive
    # names it, the times of the inputs, the photometric conversion and the
    # calibration versions (``roman/exposure.RomanDetector.mosaic_header``).
    #
    # Optional attribute ``exposure_id``: chips that share it are one
    # exposure, counted once in a mosaic's exposure time (default: ``path``).


def is_detector(obj) -> bool:
    """True for a :class:`Detector`; False for anything else (a file path)."""
    return (not isinstance(obj, (str, bytes)) and hasattr(obj, 'load')
            and hasattr(obj, 'pixel_to_world'))


def detector_weight(arrays: DetectorArrays, weight_type: str,
                exptime: Optional[float] = None) -> np.ndarray:
    """Per-pixel drizzle weight of a chip, zero wherever the pixel is unusable.

    ``'ivm'``: inverse of ``var_rnoise`` (the background-limited variance).
    Unlike ``stcal.resample.utils.build_driz_weight``, a pixel whose variance is
    non-finite or not positive gets weight 0, not 1: a chip adapter is expected
    to supply a real variance everywhere it marks a pixel good.

    ``'exptime'``: the chip's exposure time for every good pixel.
    """
    good = np.asarray(arrays.good, dtype=bool)
    if weight_type == 'ivm':
        var = np.asarray(arrays.var_rnoise, dtype=np.float32)
        ok = good & np.isfinite(var) & (var > 0)
        weight = np.zeros(var.shape, dtype=np.float32)
        np.divide(1.0, var, out=weight, where=ok)
        return weight
    if weight_type == 'exptime':
        if exptime is None:
            raise ValueError("weight_type='exptime' needs the chip's exptime")
        return np.where(good, np.float32(exptime), np.float32(0)).astype(np.float32)
    raise ValueError(
        f"Unknown weight_type {weight_type!r}; expected 'ivm' or 'exptime'")


# --- which route a canonical file takes --------------------------------------

# CFINSTR token -> module that reads that instrument's canonical files. The
# module provides ``open_detector(path, flags_dir=None, good_bits=...)``, a
# ``Model`` class with the part of the ``ImageModel`` interface the shared
# code uses (``roman/exposure.py`` lists it) and ``update_fits_wcsinfo``.
ADAPTERS = {
    'romanwfi': 'campfire_pipeline.roman.exposure',
    # HST: ``open_detector`` only so far (hst/exposure.py)
    'acswfc': 'campfire_pipeline.hst.exposure',
    'wfc3ir': 'campfire_pipeline.hst.exposure',
}
ADAPTER_KEY = 'CFINSTR'


def adapter_for(path):
    """The adapter module of the canonical file at *path*, or ``None`` for a
    JWST datamodel file (NIRCam, MIRI). Read from the primary header."""
    from astropy.io import fits

    try:
        token = fits.getval(path, ADAPTER_KEY, 0)
    except (KeyError, OSError):
        return None
    module = ADAPTERS.get(str(token).strip().lower())
    if module is None:
        return None
    import importlib
    return importlib.import_module(module)


def open_detectors(paths, flags_dir=None, good_bits='~DO_NOT_USE', jwst=False):
    """Detectors for canonical files *paths*, or ``None`` when they are JWST
    datamodel files and *jwst* is not set; with it they are
    ``imaging/jwstdetector.JwstDetector``. The first file decides: the inputs of one
    drizzle or one outlier pass are one instrument's.

    With ``flags_dir`` a chip is read as the combine sees the exposure
    (``imaging/flags.py``): its good-pixel mask without the masked, bad-pixel
    and outlier pixels of its flag file, and its WCS with the flag file's
    correction, if it carries one.
    """
    paths = list(paths)
    if not paths:
        return None
    adapter = adapter_for(paths[0])
    if adapter is None:
        if not jwst:
            return None
        from campfire_pipeline.imaging import jwstdetector as adapter
    return [adapter.open_detector(p, flags_dir=flags_dir, good_bits=good_bits)
            for p in paths]


def model_io(path):
    """``(Model, update_fits_wcsinfo)`` for the canonical file at *path*.

    For a JWST file these are ``jwst.datamodels.ImageModel`` and
    ``jwst.assign_wcs.util.update_fits_wcsinfo``, exactly what the align code
    imported before this function existed.
    """
    adapter = adapter_for(path)
    if adapter is not None:
        return adapter.Model, adapter.update_fits_wcsinfo
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        from jwst.assign_wcs.util import update_fits_wcsinfo
        from jwst.datamodels import ImageModel
    return ImageModel, update_fits_wcsinfo

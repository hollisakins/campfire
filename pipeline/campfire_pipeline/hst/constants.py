"""What differs between the HST detectors CAMPFIRE reduces.

One :class:`Camera` per detector. ``token`` is the instrument name everywhere
(``acswfc``, ``wfc3ir``: product names, directories, config tables), so that a
filter name two detectors share (F606W on ACS/WFC and WFC3/UVIS, F164N on
WFC3/IR and NIRCam) never collides.

Canonical files. An ACS/WFC exposure is two CCDs in one archive file;
``calibrate`` writes one canonical file per CCD, ``<rootname>_wfc1.fits`` and
``<rootname>_wfc2.fits``, so that every later step and the shared code deal
with one detector per file, as for NIRCam and Roman. A WFC3/IR exposure is
``<rootname>_ir.fits``. ``chips`` maps the archive file's ``EXTVER`` to that
name part (in an ACS file ``[SCI,1]`` is WFC2 and ``[SCI,2]`` is WFC1).

DQ policy. HST data-quality arrays are 16-bit masks whose meanings differ per
detector (ACS Data Handbook table 3.4; WFC3 Data Handbook table 2.7). A pixel
is usable when it has no bit set outside ``tolerated_bits``. The defaults are
strict:

* ACS/WFC tolerates only bit 64 (warm pixel, 0.06-0.14 e-/s, dark-subtracted).
  Hot (16), unstable (32), bad-column (128), saturated (256), sink (1024) and
  cosmic-ray (4096, 8192) pixels are dropped.
* WFC3/IR tolerates bit 16 (stable hot pixel, dark-calibrated since the
  2019 bad-pixel tables) and bit 512 (uncertain flat value: the "blobs"), as
  the archive's drizzled products do. calwf3 corrects the blobs with a
  delta-flat, and few programs dither far enough to step over one; masked,
  they leave holes in a mosaic.
"""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Camera:
    token: str              # instrument name
    instrume: str           # INSTRUME keyword
    detector: str           # DETECTOR keyword
    letter: str             # first character of a rootname
    chips: dict             # EXTVER of the archive file -> canonical name part
    calibrated_suffix: str  # what the calibration program writes
    executable: str         # the calibration program (hstcal)
    reference_var: str      # environment variable of its reference directory
    tolerated_bits: int     # DQ bits that do not make a pixel bad
    native_scale: float     # nominal arcsec / pixel


ACS_WFC = Camera(
    token='acswfc', instrume='ACS', detector='WFC', letter='j',
    chips={1: 'wfc2', 2: 'wfc1'}, calibrated_suffix='flc',
    executable='calacs.e', reference_var='jref',
    tolerated_bits=64, native_scale=0.05,
)

WFC3_IR = Camera(
    token='wfc3ir', instrume='WFC3', detector='IR', letter='i',
    chips={1: 'ir'}, calibrated_suffix='flt',
    executable='calwf3.e', reference_var='iref',
    tolerated_bits=16 | 512, native_scale=0.128,
)

CAMERAS = {c.token: c for c in (ACS_WFC, WFC3_IR)}

# A rootname is ``ipppssoot``: the instrument letter, a three-character
# program code, the visit (two), the exposure. It carries no proposal number,
# so the raw tree is kept by program code (``raw/acswfc/czg/f814w/``): a
# `files` glob then names its directory the way a JWST one does.
ROOTNAME_RE = re.compile(r'^[a-z][a-z0-9]{8}$')


def camera_for(instrume, detector):
    """The :class:`Camera` of a file's ``INSTRUME`` / ``DETECTOR`` keywords.

    Raises ``ValueError`` for anything else (WFC3/UVIS, ACS/HRC, ...): a file
    from one of them must not be reduced with another detector's settings.
    """
    for cam in CAMERAS.values():
        if (cam.instrume, cam.detector) == (str(instrume).upper(),
                                            str(detector).upper()):
            return cam
    raise ValueError(
        f"Unsupported HST detector {instrume}/{detector}; supported: "
        + ', '.join(f'{c.instrume}/{c.detector}' for c in CAMERAS.values()))


def filter_name(header):
    """Lower-case filter of an HST primary header.

    WFC3 has ``FILTER``. ACS has two wheels, ``FILTER1`` and ``FILTER2``, one
    of which holds a ``CLEAR`` element for ordinary imaging; an exposure with
    two real elements (a polarizer and a filter) is reported as both, joined
    by ``+``, so it can never be mistaken for the plain filter.
    """
    if header.get('FILTER'):
        return str(header['FILTER']).strip().lower()
    elements = [str(header.get(k, '')).strip() for k in ('FILTER1', 'FILTER2')]
    real = [e.lower() for e in elements if e and not e.upper().startswith('CLEAR')]
    if not real:
        return 'clear'
    return '+'.join(real)


def rootname_of(path_or_name):
    """The exposure's rootname from a raw or canonical file name."""
    import os
    return os.path.basename(str(path_or_name)).split('_')[0].lower()


def canonical_names(camera, rootname):
    """Canonical file names of one exposure, in the order of ``chips``."""
    return [f'{rootname}_{part}.fits' for part in camera.chips.values()]

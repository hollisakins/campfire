"""MIRI imager constants: filters, PSF widths and the regions of the full array."""

import numpy as np

ALL_FILTERS = [
    'f560w', 'f770w', 'f1000w', 'f1130w', 'f1280w', 'f1500w', 'f1800w',
    'f2100w', 'f2550w',
]

# PSF FWHM in arcsec (JWST User Documentation, MIRI imaging).
PSF_FWHM_ARCSEC = {
    'f560w': 0.207, 'f770w': 0.269, 'f1000w': 0.328, 'f1130w': 0.375,
    'f1280w': 0.420, 'f1500w': 0.488, 'f1800w': 0.591, 'f2100w': 0.674,
    'f2550w': 0.803,
}

PIXEL_SCALE_ARCSEC = 0.11

# The FULL array is 1024 rows x 1032 columns; columns 0-3 and 1028-1031 are
# reference pixels. Two parts of it see the sky through the imaging filters
# and are calibrated for imaging: the imager field, and the Lyot coronagraph
# field at the upper left (SMILES and the other surveys mosaic both; where
# they overlap the Lyot field doubles the exposure time). The three
# four-quadrant-mask fields below the Lyot are flagged NON_SCIENCE.
# Zero-indexed (row slice, column slice).
FULL_SHAPE = (1024, 1032)
IMAGER = (slice(4, 1020), slice(360, 1028))
LYOT = (slice(745, 1020), slice(4, 300))


def regions(shape, subarray='FULL'):
    """The regions of an exposure that carry their own background level.

    A list of ``(row slice, column slice)``: the imager and Lyot fields of a
    FULL-array exposure, or the whole array of a subarray (which lies inside
    the imager field).
    """
    if str(subarray).upper() == 'FULL' and tuple(shape) == FULL_SHAPE:
        return [IMAGER, LYOT]
    return [(slice(0, shape[0]), slice(0, shape[1]))]


def region_mask(shape, subarray='FULL'):
    """True inside any of :func:`regions`."""
    m = np.zeros(shape, bool)
    for rows, cols in regions(shape, subarray):
        m[rows, cols] = True
    return m

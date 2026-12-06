"""Roman WFI constants: filters, detector geometry, PSF widths, DQ bits."""

import numpy as np

# The instrument token: product names, directories, config tables
# (``[romanwfi.<step>]``), the ``CFINSTR`` card of a canonical file.
INSTRUMENT = 'romanwfi'

# Imaging elements of the WFI element wheel (the grism and prism are not
# imaging; DARK is the blank).
ALL_FILTERS = ['f062', 'f087', 'f106', 'f129', 'f146', 'f158', 'f184', 'f213']

# PSF FWHM in arcsec (Roman WFI quick reference, STScI roman-docs): the
# detector under-samples every band shortward of F213.
PSF_FWHM_ARCSEC = {
    'f062': 0.058, 'f087': 0.073, 'f106': 0.087, 'f129': 0.106,
    'f146': 0.105, 'f158': 0.128, 'f184': 0.146, 'f213': 0.169,
}

PIXEL_SCALE_ARCSEC = 0.11

DETECTORS = tuple(f'wfi{n:02d}' for n in range(1, 19))

# An H4RG-10 is 4096 x 4096 with a 4-pixel border of reference pixels; a
# Level 2 image is the 4088 x 4088 inside it.
FULL_SIZE = 4096
REF_BORDER = 4
SCIENCE_SIZE = FULL_SIZE - 2 * REF_BORDER

# Readout: 32 amplifiers, each a strip of 128 columns of the full array, read
# at the same time along the row direction (a 33rd reads the reference
# output). A row is one instant for all of them, so correlated read noise is a
# row pattern shared across the amplifiers plus a smaller part of each
# amplifier's own; each amplifier also has its own offset.
N_AMPS = 32
AMP_WIDTH = FULL_SIZE // N_AMPS


def amp_columns(nx=SCIENCE_SIZE):
    """Column slices of the amplifiers in a science image ``nx`` wide.

    For the trimmed 4088-column image the first and last amplifier are 124
    columns wide and the rest 128. Any other width (a test array) is cut into
    32 equal strips.
    """
    if nx == SCIENCE_SIZE:
        edges = np.clip(np.arange(N_AMPS + 1) * AMP_WIDTH - REF_BORDER, 0, nx)
    else:
        edges = np.linspace(0, nx, N_AMPS + 1).round().astype(int)
    return [slice(int(a), int(b)) for a, b in zip(edges[:-1], edges[1:])]


def amp_index(nx=SCIENCE_SIZE):
    """Amplifier number (0-31) of each column of a science image."""
    out = np.zeros(nx, dtype=np.int16)
    for i, cols in enumerate(amp_columns(nx)):
        out[cols] = i
    return out


# Roman pixel data-quality bits (romancal ``dqflags.pixel``), bit -> name.
ROMAN_DQ = {
    0: 'DO_NOT_USE', 1: 'SATURATED', 2: 'JUMP_DET', 3: 'DROPOUT',
    4: 'GW_AFFECTED_DATA', 5: 'PERSISTENCE', 6: 'AD_FLOOR', 7: 'OUTLIER',
    8: 'UNRELIABLE_ERROR', 9: 'NON_SCIENCE', 10: 'DEAD', 11: 'HOT',
    12: 'WARM', 13: 'LOW_QE', 15: 'TELEGRAPH', 16: 'NONLINEAR',
    17: 'BAD_REF_PIXEL', 18: 'NO_FLAT_FIELD', 19: 'NO_GAIN_VALUE',
    20: 'NO_LIN_CORR', 21: 'NO_SAT_CHECK', 22: 'UNRELIABLE_BIAS',
    23: 'UNRELIABLE_DARK', 24: 'UNRELIABLE_SLOPE', 25: 'UNRELIABLE_FLAT',
    28: 'UNRELIABLE_RESET', 30: 'OTHER_BAD_PIXEL', 31: 'REFERENCE_PIXEL',
}

# The canonical file carries its flags in the JWST convention
# (``jwst.datamodels.dqflags.pixel``), the one the shared align and combine
# code tests: bit values hard-coded there (DO_NOT_USE, SATURATED, NO_LIN_CORR,
# OUTLIER) then mean the same thing for every instrument. The two conventions
# agree on every bit but four: Roman's bit 4 (GW_AFFECTED_DATA) is JWST's
# OUTLIER, Roman's bit 7 (OUTLIER) is JWST's CHARGELOSS, and bits 8 and 28
# (UNRELIABLE_ERROR, UNRELIABLE_RESET) have no JWST counterpart.
_RENAMED = {'GW_AFFECTED_DATA': 'JUMP_DET',
            'UNRELIABLE_ERROR': 'OTHER_BAD_PIXEL',
            'UNRELIABLE_RESET': 'OTHER_BAD_PIXEL'}

# The JWST bit values (``stdatamodels.jwst.datamodels.dqflags.pixel``), written
# out so that this module needs no jwst import. Checked against the package in
# ``tests/test_roman.py``.
JWST_DQ = {
    'DO_NOT_USE': 1 << 0, 'SATURATED': 1 << 1, 'JUMP_DET': 1 << 2,
    'DROPOUT': 1 << 3, 'OUTLIER': 1 << 4, 'PERSISTENCE': 1 << 5,
    'AD_FLOOR': 1 << 6, 'NON_SCIENCE': 1 << 9,
    'DEAD': 1 << 10, 'HOT': 1 << 11, 'WARM': 1 << 12, 'LOW_QE': 1 << 13,
    'TELEGRAPH': 1 << 15, 'NONLINEAR': 1 << 16, 'BAD_REF_PIXEL': 1 << 17,
    'NO_FLAT_FIELD': 1 << 18, 'NO_GAIN_VALUE': 1 << 19,
    'NO_LIN_CORR': 1 << 20, 'NO_SAT_CHECK': 1 << 21,
    'UNRELIABLE_BIAS': 1 << 22, 'UNRELIABLE_DARK': 1 << 23,
    'UNRELIABLE_SLOPE': 1 << 24, 'UNRELIABLE_FLAT': 1 << 25,
    'OTHER_BAD_PIXEL': 1 << 30, 'REFERENCE_PIXEL': 1 << 31,
}


def to_jwst_dq(dq):
    """A Roman pixel-DQ array in the JWST bit convention (``uint32``)."""
    dq = np.asarray(dq, dtype=np.uint32)
    out = np.zeros(dq.shape, dtype=np.uint32)
    for bit, name in ROMAN_DQ.items():
        target = np.uint32(JWST_DQ[_RENAMED.get(name, name)])
        hit = (dq & np.uint32(1 << bit)) != 0
        if hit.any():
            out[hit] |= target
    return out

"""persist: WFC3/IR persistence, flagged.

An IR pixel that was filled close to or beyond full well keeps releasing
charge for hours, so a bright star of an earlier exposure shows up as a faint
ghost in later ones: of the same visit ("internal") or of whatever the
detector looked at before, in any program ("external"). Only the first kind
stays put on the detector while the sky moves with the dithers, and neither
is reliably removed by the outlier pass.

The rule is NIRCam's (``nircam/steps/persistence.py``). A pixel saturated in
one exposure is flagged in the exposures that start within ``time`` seconds
after it. Saturated means the exposure collected at least ``fluence``
electrons there, or calwf3 flagged it as full-well (DQ 256). The earlier
exposures are those of the field on disk, in every filter, since the detector
is one. This sees nothing of what the detector observed before the field's
own exposures, and nothing of a filter that is not reduced.

STScI's per-exposure persistence predictions (the ``wfc3_persist`` archive
area) would cover both; the archive stopped serving them (HTTP 403 on every
path, December 2026), so they are not used.

Flagged pixels get HST ``DQ`` bit 16384 in ``DQ_HST``, which calwf3 does not
use, and with it ``DO_NOT_USE`` in ``DQ`` (``hst/native.set_native_bit``).
``SCI`` is not touched. Runs before ``bkg``, so the background fit leaves
them out; the process phase calibrates every filter before it flags any, so
that the earlier exposures are all there, and an exposure whose flags change
after its background was fitted has ``bkg`` and the later steps run again
(``hst/orchestrate.py``). ``CFP_PERS`` says the number of pixels and
which earlier exposures counted; the step runs again for an exposure when
the set of earlier exposures changes.
"""

import hashlib
import os

import numpy as np
from astropy.io import fits

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import log
from campfire_pipeline.hst import native
from campfire_pipeline.hst.constants import rootname_of
from campfire_pipeline.hst.steps.calibrate import NATIVE_DQ
from campfire_pipeline.imaging.outlier import warn_if_suspect

PERSIST_BIT = 16384
SATURATED_BIT = 256
# How CFP_PERS begins. Kept short: the card holds 80 characters.
IN_FIELD = 'in-field'


def saturated(exposure_file, fluence):
    """Where a canonical exposure filled its pixels: at least *fluence*
    electrons collected, or flagged full-well by calwf3."""
    with fits.open(exposure_file, memmap=False) as hdul:
        header = hdul['SCI'].header
        # surface brightness back to electrons, with the sky bkg removed
        rate = (np.asarray(hdul['SCI'].data, dtype=np.float64)
                + float(header.get(native.BKG_KEY, 0.0))) \
            / float(header['PHOTMJSR'])
        dq = np.asarray(hdul[NATIVE_DQ].data)
        exptime = float(hdul[0].header['EXPTIME'])
    with np.errstate(invalid='ignore'):
        return (rate * exptime >= fluence) | ((dq & SATURATED_BIT) != 0)


def earlier_exposures(exposure_file, candidates, window):
    """The candidates that started before *exposure_file* and no more than
    *window* seconds before it (start to start, as NIRCam's rule counts)."""
    start = float(fits.getval(exposure_file, 'EXPSTART', ext=0))
    found = []
    for other in candidates:
        if os.path.abspath(other) == os.path.abspath(exposure_file):
            continue
        dt = (start - float(fits.getval(other, 'EXPSTART', ext=0))) * 86400.0
        if 0.0 < dt <= window:
            found.append(other)
    return sorted(found)


def _stimuli_tag(earlier):
    names = ','.join(sorted(rootname_of(f) for f in earlier))
    return hashlib.sha256(names.encode()).hexdigest()[:8]


def is_current(exposure_file, earlier):
    """Whether the exposure's flags were made from the earlier exposures
    now on disk."""
    value = cfp.step_value(exposure_file, 'CFP_PERS', keyset=cfp.HST)
    return (value is not None
            and str(value).endswith(f'[{_stimuli_tag(earlier)}]'))


def _write(exposure_file, flag, stamp):
    """Set the persistence bit where *flag*, clearing it elsewhere, and stamp
    ``CFP_PERS`` with ``stamp(lost)``: *lost* is the number of flagged pixels
    that were usable, what the flags take out of the exposure (calwf3 flags
    the same thousand or so pixels full-well in every exposure; they count as
    saturated and were never usable). Returns ``(lost, fraction of the
    usable pixels, whether the flags changed)``."""
    with fits.open(exposure_file, memmap=False) as hdul:
        dq = np.asarray(hdul['DQ'].data)
        already = (np.asarray(hdul[NATIVE_DQ].data) & PERSIST_BIT) != 0
    usable = ((dq & 1) == 0) | already
    lost = int((flag & usable).sum())
    changed = bool((flag != already).any())
    native.set_native_bit(
        exposure_file, PERSIST_BIT, flag,
        header_updates=dict(cfp.format(keyset=cfp.HST, CFP_PERS=stamp(lost))))
    return lost, lost / max(int(usable.sum()), 1), changed


def persist_step(exposure_file, earlier=(), step_config=None,
                 overwrite=False):
    """Flag the persistence of one canonical WFC3/IR exposure from *earlier*,
    the exposures that can have left charge in it. Returns ``(usable pixels
    flagged, whether the flags changed)``, or ``None`` when the flags on the
    file are current and *overwrite* is not set.
    """
    cfg = step_config or {}
    root = rootname_of(exposure_file)
    if not overwrite and is_current(exposure_file, earlier):
        return None
    shape = fits.getdata(exposure_file, 'DQ').shape
    fluence = float(cfg.get('fluence', 70000.0))
    flag = np.zeros(shape, dtype=bool)
    for other in earlier:
        flag |= saturated(other, fluence)
    tag = _stimuli_tag(earlier)
    lost, fraction, changed = _write(
        exposure_file, flag,
        lambda n: f'{IN_FIELD} n={len(earlier)} px={n} [{tag}]')
    log(f'persist: {root} {lost} usable pixels ({100.0 * fraction:.2f}%) '
        f'were saturated in {len(earlier)} earlier exposure(s)')
    warn_if_suspect('persist', os.path.basename(exposure_file), fraction, log)
    return lost, changed


def persist_task(task, step_config=None):
    """One dispatched ``(exposure, earlier exposures)``; the caller has
    already decided it is due."""
    exposure_file, earlier = task
    return persist_step(exposure_file, earlier, step_config=step_config,
                        overwrite=True)

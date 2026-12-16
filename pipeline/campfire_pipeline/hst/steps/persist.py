"""persist: WFC3/IR persistence, flagged.

An IR pixel that was filled close to or beyond full well keeps releasing
charge for hours, so a bright star of an earlier exposure shows up as a faint
ghost in later ones: of the same visit ("internal") or of whatever the
detector looked at before, in any program ("external"). Only the first kind
stays put on the detector while the sky moves with the dithers, and neither
is reliably removed by the outlier pass.

Two sources, in this order for each exposure:

1. **The archive's prediction**, when it is on disk
   (``common/wfc3_persist.py``): STScI's model of what every pixel still
   releases, from every WFC3/IR exposure of the hours before, in any program
   or filter. ``<rootname>_persist.fits`` holds the prediction in electrons
   per second on the exposure's own pixels in its first extension (the
   software that writes it: https://github.com/kslong/Persistence).
   Pixels predicted above ``threshold`` are flagged. The handbook's advice
   is to mask and not subtract (the model removes about 90% of the signal
   and can over- or under-subtract; WFC3 Data Handbook 8.3), with 0.01 e-/s
   as its example level.

2. **The in-field rule**, when there is no prediction: NIRCam's rule
   (``nircam/steps/persistence.py``). A pixel saturated in one exposure is
   flagged in the exposures that start within ``time`` seconds after it.
   Saturated means the exposure collected at least ``fluence`` electrons
   there, or calwf3 flagged it as full-well (DQ 256). The earlier exposures
   are those of the field on disk, in every filter, since the detector is
   one. This sees nothing of what the detector observed before the field's
   own exposures, and nothing of a filter that is not reduced, which is why
   the prediction is preferred.

Flagged pixels get HST ``DQ`` bit 16384 in ``DQ_HST``, which calwf3 does not
use, and with it ``DO_NOT_USE`` in ``DQ`` (``hst/native.set_native_bit``).
``SCI`` is not touched. Runs before ``bkg``, so the background fit leaves
them out; the process phase calibrates every filter before it flags any, so
that the earlier exposures are all there, and an exposure whose flags change
after its background was fitted has ``bkg`` and the later steps run again
(``hst/orchestrate.py``). ``CFP_PERS`` says which source was used, the number of pixels, and
for the in-field rule which earlier exposures counted; the step runs again
for an exposure when its prediction arrives or when the set of earlier
exposures changes.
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
# How CFP_PERS begins, by source. Kept short: the card holds 80 characters.
ARCHIVE = 'archive'
IN_FIELD = 'in-field'


def predicted(product_file, shape):
    """The predicted persistence image (e-/s) of one exposure, checked
    against the exposure's own shape."""
    with fits.open(product_file, memmap=False) as hdul:
        if len(hdul) < 2 or hdul[1].data is None:
            raise ValueError(f'{os.path.basename(product_file)} has no image '
                             f'in its first extension')
        data = np.asarray(hdul[1].data, dtype=np.float64)
    if data.shape != tuple(shape):
        raise ValueError(
            f'{os.path.basename(product_file)} is {data.shape}, the exposure '
            f'{tuple(shape)}: not a prediction for this exposure')
    return data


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


def is_current(exposure_file, product_file, earlier):
    """Whether the exposure's flags are the ones this run would make."""
    value = cfp.step_value(exposure_file, 'CFP_PERS', keyset=cfp.HST)
    if value is None:
        return False
    value = str(value)
    if value.startswith(ARCHIVE):
        return True
    # in-field: redo when the prediction has arrived, or the earlier
    # exposures on disk are not the ones the flags were made from
    has_prediction = product_file is not None and os.path.exists(product_file)
    return not has_prediction and value.endswith(f'[{_stimuli_tag(earlier)}]')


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


def persist_step(exposure_file, product_file, earlier=(), step_config=None,
                 overwrite=False):
    """Flag the persistence of one canonical WFC3/IR exposure.

    *product_file* is the archive's prediction (used when it exists);
    *earlier* the exposures the in-field rule looks at otherwise. Returns
    ``(source, usable pixels flagged, whether the flags changed)``, or
    ``None`` when the flags on the file are current and *overwrite* is not
    set.
    """
    cfg = step_config or {}
    root = rootname_of(exposure_file)
    if not overwrite and is_current(exposure_file, product_file, earlier):
        return None
    shape = fits.getdata(exposure_file, 'DQ').shape

    if product_file is not None and os.path.exists(product_file):
        threshold = float(cfg.get('threshold', 0.01))
        model = predicted(product_file, shape)
        flag = np.isfinite(model) & (model > threshold)
        peak = float(np.nanmax(model)) if np.isfinite(model).any() else 0.0
        lost, fraction, changed = _write(
            exposure_file, flag,
            lambda n: f'{ARCHIVE} >{threshold:g} px={n} max={peak:.3f}')
        log(f'persist: {root} {lost} usable pixels ({100.0 * fraction:.2f}%) '
            f'predicted above {threshold:g} e-/s, largest {peak:.3f} e-/s')
        source = ARCHIVE
    else:
        fluence = float(cfg.get('fluence', 70000.0))
        flag = np.zeros(shape, dtype=bool)
        for other in earlier:
            flag |= saturated(other, fluence)
        tag = _stimuli_tag(earlier)
        lost, fraction, changed = _write(
            exposure_file, flag,
            lambda n: f'{IN_FIELD} n={len(earlier)} px={n} [{tag}]')
        log(f'persist: {root} no archive prediction on disk; in-field rule: '
            f'{lost} usable pixels ({100.0 * fraction:.2f}%) were saturated '
            f'in {len(earlier)} earlier exposure(s)')
        source = IN_FIELD
    warn_if_suspect('persist', os.path.basename(exposure_file), fraction, log)
    return source, lost, changed


def persist_task(task, step_config=None):
    """One dispatched ``(exposure, prediction, earlier exposures)``; the
    caller has already decided it is due."""
    exposure_file, product_file, earlier = task
    return persist_step(exposure_file, product_file, earlier,
                        step_config=step_config, overwrite=True)

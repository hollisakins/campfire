"""
bad_pixel: stack DO_NOT_USE flags across a filter's exposures to derive
a "consistently bad" reference mask.

This step earns its keep only when N is large enough for the empirical
per-pixel DO_NOT_USE rate to add information beyond the CRDS bad-pixel
mask already in cal-file DQ — i.e. the COSMOS-Web-style regime of many
overlapping exposures. With small N (e.g. 8 exposures per filter), a
loose threshold turns transient flags into permanent ones; the step is
therefore **disabled by default** and must be opted in per-field via
``[nircam.bad_pixel].enabled = true``.

Two entry points:

* ``build_bad_pixel_masks`` (ensemble): glob the per-filter canonical
  exposure files, stack the DO_NOT_USE bit of their DQ arrays per
  detector, threshold the per-pixel fraction, and write
  ``fl_pixels_<filter>_<detector>.fits`` reference products into
  ``field.bad_pixel_dir``. This is a per-field reference product, not a
  per-exposure mutation.

* ``bad_pixel_step`` (per-exposure): OR the per-detector bad-pixel mask
  into the canonical DQ as DO_NOT_USE. Stamps ``CFP_BPIX`` with the
  threshold value.

Only the DO_NOT_USE bit is considered when stacking — flags such as
JUMP_DET, SATURATED, and PERSISTENCE are transient and should not
promote a pixel to "permanently bad" through repeated occurrence.
"""

import functools
import os

import numpy as np
import tqdm
from astropy.io import fits

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import log
from campfire_pipeline.nircam.constants import LW_FILTERS, SW_FILTERS


SW_DETECTORS = ['nrca1', 'nrca2', 'nrca3', 'nrca4',
                'nrcb1', 'nrcb2', 'nrcb3', 'nrcb4']
LW_DETECTORS = ['nrcalong', 'nrcblong']
ALL_DETECTORS = LW_DETECTORS + SW_DETECTORS  # LW first so the loop below
                                              # matches 'nrcalong' before
                                              # 'nrca1' on substring fallback


@functools.lru_cache(maxsize=16)
def _load_fl_mask(fl_path):
    """Read a per-detector bad-pixel mask once per worker, read-only.

    The same ``fl_pixels_<filter>_<detector>.fits`` applies to every
    exposure of that detector; without caching each worker re-reads it
    from NFS per exposure. The mask is only ever used as a boolean index,
    so a single read-only array is safe to share. The cache dies with the
    step's worker pool (``dispatch`` builds a fresh Pool per step), so a
    rebuilt reference product is always re-read on the next run.
    """
    mask = fits.getdata(fl_path, memmap=False).astype(bool)
    mask.flags.writeable = False
    return mask


def _detectors_for_filter(filtname):
    if filtname.lower() in SW_FILTERS:
        return SW_DETECTORS
    if filtname.lower() in LW_FILTERS:
        return LW_DETECTORS
    raise ValueError(f"Unknown filter: {filtname}")


def _detector_of(exposure_path):
    """Detector from a canonical ``<rootname>.fits`` path (last token)."""
    base = os.path.basename(exposure_path).removesuffix('.fits')
    return base.rsplit('_', 1)[-1]


def _mask_hash(path):
    """The bad_pixel config hash a mask reference file was built under, or
    None when it carries none (built before the hash existed) or is unreadable."""
    try:
        return fits.getheader(path, 0).get(cfp.hash_key('CFP_BPIX'))
    except OSError:
        return None


def build_bad_pixel_masks(filtname, exposure_files, field, step_config,
                          overwrite=False):
    """Stack DQ arrays from each detector and write bad-pixel reference files.

    Parameters
    ----------
    filtname : str
    exposure_files : list of str
        Canonical exposure paths for this filter.
    field : Field
    step_config : dict
        ``[nircam.bad_pixel]`` block. Reads ``threshold`` (default 0.8 — the
        fraction of stacked exposures at which a pixel must carry the
        DO_NOT_USE bit to be promoted to permanent bad).
    overwrite : bool
    """
    from campfire_pipeline.imaging import flags

    threshold = step_config.get('threshold', 0.8)
    detectors = _detectors_for_filter(filtname)
    flags_dir = field.filter_dir(filtname, work=True)

    target_files = [
        os.path.join(field.bad_pixel_dir, f'fl_pixels_{filtname}_{det}.fits')
        for det in detectors
    ]
    # The masks are the thresholded product, so they are only reusable under
    # the config they were built with: each carries the bad_pixel config hash,
    # and one built under another config (or before the hash existed) is
    # rebuilt. Without that, a changed threshold would reset the flag files
    # and then stamp them with the new hash over the old masks.
    want = cfp.config_hashes().get('CFP_BPIX')
    if not overwrite and all(os.path.exists(f) for f in target_files):
        if want is None or all(_mask_hash(f) == want for f in target_files):
            log(f"Bad pixel masks for {filtname} exist; skipping build")
            return
        log(f"Bad pixel masks for {filtname} were built under a different "
            f"bad_pixel config; rebuilding them")

    log(f"Building bad pixel masks for {filtname} from "
        f"{len(exposure_files)} exposures (threshold={threshold:.2f}, "
        f"DO_NOT_USE only)")

    det_arrays = {det: np.zeros((2048, 2048), dtype=np.float32)
                  for det in detectors}
    det_counts = {det: 0 for det in detectors}
    with tqdm.tqdm(total=len(exposure_files)) as pbar:
        for ef in exposure_files:
            try:
                dq = fits.getdata(ef, extname='DQ', memmap=False)
                # The user and spike masks count as DO_NOT_USE, as the combine
                # sees them; the flags the combine itself adds do not.
                dq = flags.fused_dq(ef, dq, flags_dir, planes=())
            except KeyError:
                log(f"  skipped {os.path.basename(ef)} (no DQ)")
                pbar.update(1)
                continue
            # Only consider DO_NOT_USE (bit 0). Transient bits like
            # JUMP_DET, SATURATED, PERSISTENCE must not contribute.
            flag = (np.asarray(dq).astype(np.int32) & 1).astype(np.float32)
            det = _detector_of(ef)
            if det in det_arrays:
                det_arrays[det] += flag
                det_counts[det] += 1
            pbar.update(1)

    # Raw stacked DQ for inspection (kept for diagnostics/debugging)
    for det in detectors:
        fits.writeto(
            os.path.join(field.bad_pixel_dir,
                         f'stack_dq_{filtname}_{det}.fits'),
            det_arrays[det],
            overwrite=True,
        )

    # Threshold to a 0/1 mask: pixel is "bad" if DO_NOT_USE in
    # >= threshold * n_exposures_for_this_detector. Normalising by the
    # actual count (not np.max) makes the threshold a true exposure
    # fraction independent of how many static defects the detector has.
    for det in detectors:
        arr = det_arrays[det]
        n = det_counts[det]
        if n > 0:
            frac = arr / float(n)
            mask = (frac >= threshold).astype(np.float32)
        else:
            mask = np.zeros_like(arr)
        header = fits.Header()
        if want is not None:
            header[cfp.hash_key('CFP_BPIX')] = (
                want, 'bad_pixel config hash the mask was built under')
        fits.writeto(
            os.path.join(field.bad_pixel_dir,
                         f'fl_pixels_{filtname}_{det}.fits'),
            mask,
            header=header,
            overwrite=True,
        )

    log(f"Bad pixel masks written to {field.bad_pixel_dir}/")


def bad_pixel_step(exposure_file, field, step_config, overwrite=False,
                   status=None):
    """Record the per-detector bad-pixel mask in the exposure's combine flag
    file (``imaging/flags.py``). The canonical exposure is not written."""
    from campfire_pipeline.imaging import flags

    rootname = os.path.basename(exposure_file).removesuffix('.fits')
    filtname = exposure_file.split('/')[-2]
    flags_dir = field.filter_dir(filtname, work=True)

    done = (status.has(exposure_file, 'CFP_BPIX') if status is not None
            else flags.has_step(flags_dir, exposure_file, 'CFP_BPIX'))
    if done and not overwrite:
        log(f"Skipping bad_pixel on {rootname}: CFP_BPIX already set")
        return

    detector = _detector_of(exposure_file)
    if detector not in ALL_DETECTORS:
        log(f"bad_pixel: unknown detector '{detector}' for {rootname}")
        return

    fl_path = os.path.join(
        field.bad_pixel_dir, f'fl_pixels_{filtname}_{detector}.fits',
    )
    if not os.path.exists(fl_path):
        log(f"bad_pixel: {os.path.basename(fl_path)} not found; "
            f"run build_bad_pixel_masks first")
        return

    threshold = step_config.get('threshold', 0.8)
    log(f"Applying bad-pixel mask to {rootname}")

    fl = _load_fl_mask(fl_path)
    # Outlier detection saw the previous bad-pixel flags, so its flags go too.
    flags.write_plane(flags_dir, exposure_file, 'BPIX',
                      fl.astype(np.uint32),          # DO_NOT_USE == 1
                      f'threshold={threshold:.2f}', drop=('OUT',))
    log(f"Bad pixels applied: {rootname}")
